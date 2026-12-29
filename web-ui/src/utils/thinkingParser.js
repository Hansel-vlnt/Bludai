/**
 * Utilities for extracting thinking tags safely without corrupting code blocks,
 * inspecting canonical v2 traces, classifying tools, and parsing legacy thinking logs.
 */

const OPEN_THINK_TAGS = ['<thinking>', '<think>'];
const CLOSE_THINK_TAGS = ['</thinking>', '</think>'];

/**
 * Find the matching closing backtick run of exact length `tickLen` starting at `startIndex`.
 * Follows CommonMark inline code span rules.
 */
function findClosingBackticks(text, startIndex, tickLen) {
  let i = startIndex;
  const len = text.length;
  while (i < len) {
    if (text[i] === '`') {
      let runEnd = i;
      while (runEnd < len && text[runEnd] === '`') runEnd += 1;
      if (runEnd - i === tickLen) {
        return runEnd;
      }
      i = runEnd;
    } else {
      i += 1;
    }
  }
  return -1;
}

/**
 * Checks whether position `i` is at the start of a line (with up to 3 leading spaces)
 * followed by a Markdown fenced code block delimiter (3+ backticks or 3+ tildes).
 */
function matchFenceStart(text, i) {
  if (i > 0 && text[i - 1] !== '\n') return null;
  let pos = i;
  let spaces = 0;
  while (pos < text.length && text[pos] === ' ' && spaces < 3) {
    pos += 1;
    spaces += 1;
  }
  const ch = text[pos];
  if (ch !== '`' && ch !== '~') return null;
  let end = pos;
  while (end < text.length && text[end] === ch) end += 1;
  const count = end - pos;
  if (count < 3) return null;

  // Backtick info strings cannot contain backticks (CommonMark)
  let lineEnd = text.indexOf('\n', end);
  if (lineEnd === -1) lineEnd = text.length;
  const info = text.slice(end, lineEnd);
  if (ch === '`' && info.includes('`')) return null;

  return { char: ch, count, nextPos: lineEnd < text.length ? lineEnd + 1 : lineEnd };
}

function matchFenceClose(text, i, fenceChar, fenceCount) {
  if (i > 0 && text[i - 1] !== '\n') return null;
  let pos = i;
  let spaces = 0;
  while (pos < text.length && text[pos] === ' ' && spaces < 3) {
    pos += 1;
    spaces += 1;
  }
  if (text[pos] !== fenceChar) return null;
  let end = pos;
  while (end < text.length && text[end] === fenceChar) end += 1;
  if (end - pos < fenceCount) return null;

  let lineEnd = text.indexOf('\n', end);
  if (lineEnd === -1) lineEnd = text.length;
  // Closing fence line may only contain optional trailing spaces/CR
  if (text.slice(end, lineEnd).trim() !== '') return null;

  return lineEnd < text.length ? lineEnd + 1 : lineEnd;
}

/**
 * Extract top-level <think>...</think> and <thinking>...</thinking> blocks from `content`
 * while preserving fenced code blocks (```...``` / ~~~...~~~) and inline code spans (`...`)
 * verbatim inside `cleanContent`.
 *
 * @param {string} content
 * @param {string|null} explicitThinking
 * @returns {{ thinking: string | null, cleanContent: string }}
 */
export function extractThinking(content = '', explicitThinking = null) {
  const explicitStr = typeof explicitThinking === 'string' ? explicitThinking.trim() : '';

  if (!content || typeof content !== 'string') {
    return {
      thinking: explicitStr || null,
      cleanContent: typeof content === 'string' ? content : '',
    };
  }

  const lower = content.toLowerCase();
  const len = content.length;
  const cleanParts = [];
  const extractedThoughts = [];

  let i = 0;
  let inFence = null; // { char, count }

  while (i < len) {
    // 1. Inside a fenced code block: copy verbatim line by line until matching closing fence
    if (inFence) {
      const closeNext = matchFenceClose(content, i, inFence.char, inFence.count);
      if (closeNext !== null) {
        cleanParts.push(content.slice(i, closeNext));
        i = closeNext;
        inFence = null;
        continue;
      }
      const nextNl = content.indexOf('\n', i);
      if (nextNl === -1) {
        cleanParts.push(content.slice(i));
        break;
      }
      cleanParts.push(content.slice(i, nextNl + 1));
      i = nextNl + 1;
      continue;
    }

    // 2. Check for start of a fenced code block at line start
    const fenceStart = matchFenceStart(content, i);
    if (fenceStart) {
      cleanParts.push(content.slice(i, fenceStart.nextPos));
      i = fenceStart.nextPos;
      inFence = { char: fenceStart.char, count: fenceStart.count };
      continue;
    }

    // 3. Check for inline code span (`...`)
    if (content[i] === '`') {
      let runEnd = i;
      while (runEnd < len && content[runEnd] === '`') runEnd += 1;
      const tickLen = runEnd - i;
      const closeEnd = findClosingBackticks(content, runEnd, tickLen);
      if (closeEnd !== -1) {
        cleanParts.push(content.slice(i, closeEnd));
        i = closeEnd;
        continue;
      }
      // Unclosed backtick run: copy literal backticks and keep scanning
      cleanParts.push(content.slice(i, runEnd));
      i = runEnd;
      continue;
    }

    // 4. Check for top-level <think> or <thinking> opening tag
    if (content[i] === '<') {
      let matchedOpen = null;
      for (const tag of OPEN_THINK_TAGS) {
        if (lower.startsWith(tag, i)) {
          matchedOpen = tag;
          break;
        }
      }

      if (matchedOpen) {
        const expectedClose = matchedOpen === '<thinking>' ? '</thinking>' : '</think>';
        const bodyStart = i + matchedOpen.length;

        // Prefer matching close tag, fall back to the alternate close tag if mismatched
        let closeIdx = lower.indexOf(expectedClose, bodyStart);
        let closeTagLen = expectedClose.length;
        if (closeIdx === -1) {
          for (const altClose of CLOSE_THINK_TAGS) {
            const idx = lower.indexOf(altClose, bodyStart);
            if (idx !== -1 && (closeIdx === -1 || idx < closeIdx)) {
              closeIdx = idx;
              closeTagLen = altClose.length;
            }
          }
        }

        if (closeIdx !== -1) {
          const thoughtBody = content.slice(bodyStart, closeIdx).trim();
          if (thoughtBody) extractedThoughts.push(thoughtBody);
          i = closeIdx + closeTagLen;
          continue;
        }

        // Unclosed trailing think tag outside code: capture remainder as thought
        const trailingThought = content.slice(bodyStart).trim();
        if (trailingThought) extractedThoughts.push(trailingThought);
        break;
      }
    }

    cleanParts.push(content[i]);
    i += 1;
  }

  const cleanContent = cleanParts.join('').trim();
  const thoughtParts = [];
  if (explicitStr) thoughtParts.push(explicitStr);
  for (const t of extractedThoughts) {
    if (!thoughtParts.includes(t)) {
      thoughtParts.push(t);
    }
  }

  return {
    thinking: thoughtParts.length > 0 ? thoughtParts.join('\n\n') : null,
    cleanContent,
  };
}

/**
 * Returns true only when a canonical v2 trace (or liveTrace) has actual inspectable content.
 * Prevents empty ThinkingBlock shells on direct fast-path responses.
 */
export function hasTraceContent(trace) {
  if (!trace || typeof trace !== 'object') return false;

  const hasPlan = Array.isArray(trace.plan) && trace.plan.length > 0;

  const leadArr = Array.isArray(trace.lead_thoughts)
    ? trace.lead_thoughts
    : (Array.isArray(trace.leadThoughts) ? trace.leadThoughts : []);
  const hasLeadThoughts = leadArr.some((item) => {
    if (typeof item === 'string') return item.trim().length > 0;
    return Boolean(item && typeof item.content === 'string' && item.content.trim().length > 0);
  });

  let hasSubagents = false;
  if (Array.isArray(trace.subagents)) {
    hasSubagents = trace.subagents.length > 0;
  } else if (Array.isArray(trace.subagentOrder)) {
    hasSubagents = trace.subagentOrder.length > 0;
  } else if (trace.subagents && typeof trace.subagents === 'object') {
    hasSubagents = Object.keys(trace.subagents).length > 0;
  }

  const verifier = trace.verifier;
  const hasVerifier = Boolean(
    verifier &&
    typeof verifier === 'object' &&
    Object.keys(verifier).length > 0 &&
    verifier.status &&
    verifier.status !== 'idle'
  );

  return hasPlan || hasLeadThoughts || hasSubagents || hasVerifier;
}

export function createEmptyLiveTrace() {
  return {
    plan: [],
    leadThoughts: [],
    subagents: {},
    subagentOrder: [],
    verifier: null,
  };
}

/**
 * Converts liveTrace state into the canonical persisted trace structure.
 */
export function liveTraceToCanonicalTrace(liveTrace) {
  if (!liveTrace || !hasTraceContent(liveTrace)) return null;
  const subagents = (liveTrace.subagentOrder || [])
    .map((id) => liveTrace.subagents?.[id])
    .filter(Boolean)
    .map((sub) => ({
      subagent_id: sub.subagent_id,
      role: sub.role,
      model: sub.model || '',
      objective: sub.objective || '',
      status: sub.status || 'completed',
      budget: sub.budget || 8,
      tools_used: sub.toolsUsed ?? sub.tools_used ?? 0,
      thoughts: Array.isArray(sub.thoughts) ? sub.thoughts.filter(Boolean) : [],
      tools: Array.isArray(sub.tools)
        ? sub.tools.map((t) => ({
            id: t.id,
            name: t.name,
            status: t.status || 'completed',
            preview: t.preview || '',
          }))
        : [],
      artifacts: Array.isArray(sub.artifacts) ? sub.artifacts : [],
      sources: Array.isArray(sub.sources) ? sub.sources : [],
      tokens: sub.tokens || { input: 0, output: 0, total: 0 },
    }));

  return {
    plan: Array.isArray(liveTrace.plan) ? liveTrace.plan : [],
    lead_thoughts: (liveTrace.leadThoughts || [])
      .filter((lt) => lt?.content?.trim())
      .map((lt, idx) => ({
        id: lt.id || `lt_${idx + 1}`,
        content: lt.content.trim(),
        timestamp: lt.timestamp || Date.now() / 1000,
      })),
    subagents,
    verifier: liveTrace.verifier || null,
  };
}

const CANCEL_PLACEHOLDER_REPLIES = new Set([
  'execution cancelled by user.',
  'execution stopped by user.',
  'task completed.',
]);

function normalizeTokenCounts(raw) {
  if (!raw || typeof raw !== 'object') {
    return { input: 0, output: 0, total: 0 };
  }
  const input = Math.max(0, Number(raw.input) || 0);
  const output = Math.max(0, Number(raw.output) || 0);
  const total = Math.max(0, Number(raw.total) || input + output);
  return { input, output, total: total || input + output };
}

/**
 * Sums accumulated token counts across subagents in either a liveTrace map or canonical trace array.
 */
export function accumulateSubagentTokens(trace) {
  if (!trace || typeof trace !== 'object') {
    return { input: 0, output: 0, total: 0 };
  }
  const subs = Array.isArray(trace.subagents)
    ? trace.subagents
    : trace.subagents && typeof trace.subagents === 'object'
      ? Object.values(trace.subagents)
      : [];
  let input = 0;
  let output = 0;
  let total = 0;
  for (const sub of subs) {
    const t = normalizeTokenCounts(sub?.tokens);
    input += t.input;
    output += t.output;
    total += t.total;
  }
  return { input, output, total: total || input + output };
}

function cloneCanonicalTraceForCancel(trace) {
  if (!hasTraceContent(trace)) return null;
  const leadThoughts = (Array.isArray(trace.lead_thoughts) ? trace.lead_thoughts : [])
    .map((lt, idx) => {
      const content = typeof lt === 'string' ? lt.trim() : String(lt?.content || '').trim();
      if (!content) return null;
      return {
        id: (typeof lt === 'object' && lt?.id) || `lt_${idx + 1}`,
        content,
        timestamp: (typeof lt === 'object' && lt?.timestamp) || Date.now() / 1000,
      };
    })
    .filter(Boolean);

  const subagents = (Array.isArray(trace.subagents) ? trace.subagents : []).map((sub) => ({
    ...sub,
    status: sub.status === 'running' ? 'cancelled' : sub.status || 'completed',
    thoughts: Array.isArray(sub.thoughts) ? [...sub.thoughts] : [],
    tools: Array.isArray(sub.tools)
      ? sub.tools.map((t) => ({
          ...t,
          status: t.status === 'running' ? 'cancelled' : t.status || 'completed',
        }))
      : [],
    artifacts: Array.isArray(sub.artifacts) ? [...sub.artifacts] : [],
    sources: Array.isArray(sub.sources) ? [...sub.sources] : [],
    tokens: normalizeTokenCounts(sub.tokens),
  }));

  return {
    plan: Array.isArray(trace.plan) ? trace.plan.map((s) => ({ ...s })) : [],
    lead_thoughts: leadThoughts,
    subagents,
    verifier: trace.verifier ? { ...trace.verifier } : null,
  };
}

/**
 * Builds a clean finalized assistant message for a user-stopped/cancelled turn:
 * - Keeps main `content` empty with `cancelled: true` so raw monologue is never exposed as the final reply.
 * - Moves any non-empty partial streamed reasoning/text into the collapsed ThinkingBlock trace.
 * - Preserves accumulated subagent/server token counts and elapsed duration.
 */
export function buildCancelledAssistantMessage({
  partialReply = '',
  liveTrace = null,
  serverTrace = null,
  serverThinking = null,
  serverTokens = null,
  duration = null,
} = {}) {
  let trace = hasTraceContent(serverTrace)
    ? cloneCanonicalTraceForCancel(serverTrace)
    : cloneCanonicalTraceForCancel(liveTraceToCanonicalTrace(liveTrace));

  const trimmedReply = typeof partialReply === 'string' ? partialReply.trim() : '';
  const isPlaceholder = !trimmedReply || CANCEL_PLACEHOLDER_REPLIES.has(trimmedReply.toLowerCase());

  if (!isPlaceholder) {
    const { thinking: inlineThought, cleanContent: partialClean } = extractThinking(trimmedReply, null);
    const partialPieces = [inlineThought, partialClean]
      .map((s) => (typeof s === 'string' ? s.trim() : ''))
      .filter(Boolean);

    if (partialPieces.length > 0) {
      if (!trace) {
        trace = { plan: [], lead_thoughts: [], subagents: [], verifier: null };
      }
      const existing = new Set(trace.lead_thoughts.map((lt) => lt.content.trim()));
      partialPieces.forEach((piece, idx) => {
        if (!existing.has(piece)) {
          existing.add(piece);
          trace.lead_thoughts.push({
            id: `lt_stopped_${idx + 1}`,
            content: piece,
            timestamp: Date.now() / 1000,
          });
        }
      });
    }
  }

  const normalizedServerTokens = normalizeTokenCounts(serverTokens);
  const subTokensFromLive = accumulateSubagentTokens(liveTrace);
  const subTokensFromTrace = accumulateSubagentTokens(trace);
  const bestSubTokens = subTokensFromTrace.total >= subTokensFromLive.total ? subTokensFromTrace : subTokensFromLive;
  const resolvedTokens =
    normalizedServerTokens.total >= bestSubTokens.total ? normalizedServerTokens : bestSubTokens;

  const hasStructured = hasTraceContent(trace);
  const trimmedServerThinking = typeof serverThinking === 'string' ? serverThinking.trim() : '';

  return {
    role: 'assistant',
    content: '',
    cancelled: true,
    trace: hasStructured ? trace : null,
    thinking: !hasStructured && trimmedServerThinking ? trimmedServerThinking : null,
    duration,
    tokens: resolvedTokens,
  };
}

/**
 * Shared tool display classifier used by ThinkingIndicator, ThinkingBlock, and TelemetryPanel.
 */
export function getToolDisplay(toolName = '') {
  const name = String(toolName || '').trim();
  const low = name.toLowerCase();

  if (low === 'web_search' || low === 'web_fetch') {
    return {
      label: low === 'web_fetch' ? 'Web Fetch' : 'Web Search',
      category: 'Web',
      iconKey: 'web',
    };
  }
  if (low === 'grep_search' || low === 'semantic_code_search' || low === 'semantic_search') {
    return {
      label: low === 'grep_search' ? 'Code Search' : 'Semantic Search',
      category: 'Code Search',
      iconKey: 'search',
    };
  }
  if (low === 'list_dir' || low === 'list_directory') {
    return {
      label: 'List Directory',
      category: 'Directory',
      iconKey: 'dir',
    };
  }
  if (
    low === 'read_file' ||
    low === 'create_file' ||
    low === 'replace_content' ||
    low === 'write_file' ||
    low === 'edit_file'
  ) {
    const labels = {
      read_file: 'Read File',
      create_file: 'Create File',
      replace_content: 'Edit File',
      write_file: 'Write File',
      edit_file: 'Edit File',
    };
    return {
      label: labels[low] || 'File',
      category: 'File',
      iconKey: 'file',
    };
  }
  if (low === 'write_artifact' || low === 'read_artifact' || low === 'list_artifacts') {
    const labels = {
      write_artifact: 'Write Artifact',
      read_artifact: 'Read Artifact',
      list_artifacts: 'List Artifacts',
    };
    return {
      label: labels[low] || 'Artifact',
      category: 'Artifact',
      iconKey: 'artifact',
    };
  }
  if (low === 'save_plan' || low === 'spawn_subagents') {
    return {
      label: low === 'save_plan' ? 'Save Plan' : 'Spawn Subagents',
      category: 'Orchestration',
      iconKey: 'orchestration',
    };
  }
  if (low === 'run_terminal_command' || low === 'run_command' || low === 'terminal') {
    return {
      label: 'Terminal',
      category: 'Terminal',
      iconKey: 'terminal',
    };
  }

  return {
    label: name || 'Tool',
    category: 'Tool',
    iconKey: 'tool',
  };
}

export function shortenModelName(model) {
  if (!model || typeof model !== 'string') return '';
  const parts = model.split('/');
  return parts[parts.length - 1] || model;
}

export function stripArtifactPrefix(uriOrName = '') {
  const s = String(uriOrName || '').trim();
  return s.startsWith('artifact://') ? s.slice('artifact://'.length) : s;
}

/**
 * Parses legacy pre-v2 thinking strings while preserving agent badges from both
 * `⚡ **Thinking · <Agent>**:` and `🧠 **Thinking — <Agent>**:` headers.
 */
export function parseLegacyThinkingBlocks(thinking) {
  if (!thinking || typeof thinking !== 'string' || !thinking.trim()) return [];
  const rawBlocks = thinking.split(/\n\s*---\s*\n/);
  const parsed = [];

  for (const rawBlock of rawBlocks) {
    const trimmed = rawBlock.trim();
    if (!trimmed) continue;

    // Matches: ⚡ **Thinking · Agent**: or 🧠 **Thinking — Agent**: (or hyphen/en-dash)
    const thinkingMatch = trimmed.match(/^(?:⚡|🧠)\s*\*\*Thinking\s*[·—–-]\s*([^*]+?)\*\*\s*:?\s*([\s\S]*)/);
    if (thinkingMatch) {
      const agent = thinkingMatch[1].trim();
      const body = thinkingMatch[2].trim();
      if (body) {
        parsed.push({ type: 'thought', agent, content: body });
      }
      continue;
    }

    const toolMatch = trimmed.match(/^(?:🔧\s*)?\*\*Tool(?:\s+Output)?\s*(?:\(([^)]+)\)|:\s*([^\n]+))\*\*\s*:?\s*([\s\S]*)/i);
    if (toolMatch) {
      const toolName = (toolMatch[1] || toolMatch[2] || 'tool').trim();
      const body = (toolMatch[3] || '').trim();
      parsed.push({ type: 'tool', toolName, content: body });
      continue;
    }

    parsed.push({ type: 'thought', agent: null, content: trimmed });
  }

  return parsed;
}
