import test from 'node:test';
import assert from 'node:assert/strict';
import {
  extractThinking,
  hasTraceContent,
  getToolDisplay,
  shortenModelName,
  stripArtifactPrefix,
  parseLegacyThinkingBlocks,
  liveTraceToCanonicalTrace,
  accumulateSubagentTokens,
  buildCancelledAssistantMessage,
} from '../src/utils/thinkingParser.js';

test('extractThinking strips top-level <think> and <thinking> blocks', () => {
  const input = '<think>First thought</think>\nHello world.\n<thinking>Second thought</thinking>';
  const res = extractThinking(input);
  assert.equal(res.cleanContent, 'Hello world.');
  assert.equal(res.thinking, 'First thought\n\nSecond thought');
});

test('extractThinking preserves <think> inside fenced code blocks', () => {
  const input = [
    '<think>Real hidden reasoning</think>',
    'Here is an example prompt:',
    '```xml',
    '<think>do not strip me</think>',
    '<thinking>keep this too</thinking>',
    '```',
    'And tilde fence:',
    '~~~html',
    '<think>tilde protected</think>',
    '~~~',
  ].join('\n');

  const res = extractThinking(input);
  assert.equal(res.thinking, 'Real hidden reasoning');
  assert.ok(res.cleanContent.includes('<think>do not strip me</think>'));
  assert.ok(res.cleanContent.includes('<thinking>keep this too</thinking>'));
  assert.ok(res.cleanContent.includes('<think>tilde protected</think>'));
  assert.ok(!res.cleanContent.includes('Real hidden reasoning'));
});

test('extractThinking preserves <think> inside inline code spans', () => {
  const input = 'Use `<think>step</think>` or ``<thinking>nested `tick`</thinking>`` in prompts.';
  const res = extractThinking(input);
  assert.equal(res.thinking, null);
  assert.equal(res.cleanContent, input);
});

test('extractThinking handles unclosed trailing <think> outside code', () => {
  const input = 'Partial answer.\n<think>Still reasoning...';
  const res = extractThinking(input);
  assert.equal(res.cleanContent, 'Partial answer.');
  assert.equal(res.thinking, 'Still reasoning...');
});

test('extractThinking merges and deduplicates explicitThinking', () => {
  const res = extractThinking('<think>Plan A</think>\nDone.', 'Plan A');
  assert.equal(res.thinking, 'Plan A');
  assert.equal(res.cleanContent, 'Done.');

  const res2 = extractThinking('<think>Plan B</think>\nDone.', 'Plan A');
  assert.equal(res2.thinking, 'Plan A\n\nPlan B');
});

test('hasTraceContent rejects empty shells and accepts populated fields', () => {
  assert.equal(hasTraceContent(null), false);
  assert.equal(hasTraceContent(undefined), false);
  assert.equal(hasTraceContent({}), false);
  assert.equal(
    hasTraceContent({
      plan: [],
      lead_thoughts: [{ id: 'lt_1', content: '   ' }],
      subagents: [],
      verifier: null,
    }),
    false
  );
  assert.equal(hasTraceContent({ verifier: { status: 'idle' } }), false);

  assert.equal(hasTraceContent({ plan: [{ id: '1', title: 'Step 1', status: 'done' }] }), true);
  assert.equal(hasTraceContent({ lead_thoughts: [{ id: 'lt_1', content: 'Reasoning' }] }), true);
  assert.equal(hasTraceContent({ subagents: [{ subagent_id: 's1', role: 'Researcher' }] }), true);
  assert.equal(hasTraceContent({ verifier: { status: 'completed', sources_checked: 2 } }), true);
});

test('getToolDisplay classifies v2 tools accurately', () => {
  assert.deepEqual(getToolDisplay('grep_search'), { label: 'Code Search', category: 'Code Search', iconKey: 'search' });
  assert.deepEqual(getToolDisplay('semantic_code_search'), { label: 'Semantic Search', category: 'Code Search', iconKey: 'search' });
  assert.deepEqual(getToolDisplay('web_search'), { label: 'Web Search', category: 'Web', iconKey: 'web' });
  assert.deepEqual(getToolDisplay('web_fetch'), { label: 'Web Fetch', category: 'Web', iconKey: 'web' });
  assert.deepEqual(getToolDisplay('list_dir'), { label: 'List Directory', category: 'Directory', iconKey: 'dir' });
  assert.deepEqual(getToolDisplay('read_file'), { label: 'Read File', category: 'File', iconKey: 'file' });
  assert.deepEqual(getToolDisplay('write_artifact'), { label: 'Write Artifact', category: 'Artifact', iconKey: 'artifact' });
  assert.deepEqual(getToolDisplay('spawn_subagents'), { label: 'Spawn Subagents', category: 'Orchestration', iconKey: 'orchestration' });
  assert.deepEqual(getToolDisplay('run_terminal_command'), { label: 'Terminal', category: 'Terminal', iconKey: 'terminal' });
});

test('parseLegacyThinkingBlocks preserves agent badges for both v1 and v2 formats', () => {
  const legacy = [
    '⚡ **Thinking · Researcher**:\nChecking docs.',
    '🧠 **Thinking — CodebaseExplorer**:\nInspecting server.py.',
    '**Tool Output (grep_search)**:\nserver.py:42 match',
  ].join('\n\n---\n\n');

  const blocks = parseLegacyThinkingBlocks(legacy);
  assert.equal(blocks.length, 3);
  assert.deepEqual(blocks[0], { type: 'thought', agent: 'Researcher', content: 'Checking docs.' });
  assert.deepEqual(blocks[1], { type: 'thought', agent: 'CodebaseExplorer', content: 'Inspecting server.py.' });
  assert.deepEqual(blocks[2], { type: 'tool', toolName: 'grep_search', content: 'server.py:42 match' });
});

test('shortenModelName, stripArtifactPrefix, and liveTraceToCanonicalTrace helpers', () => {
  assert.equal(shortenModelName('ag/gemini-3.8-flash'), 'gemini-3.8-flash');
  assert.equal(stripArtifactPrefix('artifact://audit/report.md'), 'audit/report.md');
  assert.equal(stripArtifactPrefix('report.md'), 'report.md');

  const canonical = liveTraceToCanonicalTrace({
    plan: [{ id: 'p1', title: 'Inspect', status: 'done' }],
    leadThoughts: [{ id: 'lt_1', content: 'Checking repo', isStreaming: false }],
    subagentOrder: ['s1'],
    subagents: {
      s1: {
        subagent_id: 's1',
        role: 'CodebaseExplorer',
        model: 'ag/gemini-3.8-flash',
        objective: 'Find endpoints',
        status: 'completed',
        budget: 8,
        toolsUsed: 1,
        thoughts: ['Scanning files'],
        tools: [{ id: 'tc1', name: 'grep_search', status: 'completed', preview: 'server.py:10' }],
        artifacts: ['artifact://map.md'],
        sources: [],
        tokens: { input: 100, output: 50, total: 150 },
      },
    },
    verifier: { status: 'completed', sources_checked: 1, summary: 'Verified' },
  });

  assert.equal(canonical.subagents.length, 1);
  assert.equal(canonical.subagents[0].tools_used, 1);
  assert.equal(canonical.lead_thoughts[0].content, 'Checking repo');
});

test('accumulateSubagentTokens sums liveTrace map and canonical trace array accurately', () => {
  assert.deepEqual(accumulateSubagentTokens(null), { input: 0, output: 0, total: 0 });
  assert.deepEqual(
    accumulateSubagentTokens({
      subagents: {
        s1: { tokens: { input: 400, output: 120, total: 520 } },
        s2: { tokens: { input: 300, output: 80 } },
      },
    }),
    { input: 700, output: 200, total: 900 }
  );
  assert.deepEqual(
    accumulateSubagentTokens({
      subagents: [{ tokens: { input: 100, output: 50, total: 150 } }],
    }),
    { input: 100, output: 50, total: 150 }
  );
});

test('buildCancelledAssistantMessage tucks partial monologue into trace and preserves tokens', () => {
  // 1. Stalled abort with raw monologue + completed subagent + running subagent
  const aborted = buildCancelledAssistantMessage({
    partialReply: '<think>Internal thought</think>\nWait let me inspect more files before answering...',
    liveTrace: {
      plan: [],
      leadThoughts: [],
      subagentOrder: ['s1', 's2'],
      subagents: {
        s1: {
          subagent_id: 's1',
          role: 'CodebaseExplorer',
          status: 'completed',
          toolsUsed: 1,
          tools: [{ id: 't1', name: 'read_file', status: 'completed', preview: 'ok' }],
          tokens: { input: 500, output: 140, total: 640 },
        },
        s2: {
          subagent_id: 's2',
          role: 'Researcher',
          status: 'running',
          toolsUsed: 1,
          tools: [{ id: 't2', name: 'web_search', status: 'running', preview: '' }],
          tokens: { input: 0, output: 0, total: 0 },
        },
      },
      verifier: null,
    },
    duration: 1.4,
  });

  assert.equal(aborted.cancelled, true);
  assert.equal(aborted.content, '');
  assert.equal(aborted.duration, 1.4);
  assert.deepEqual(aborted.tokens, { input: 500, output: 140, total: 640 });
  assert.equal(aborted.trace.subagents[1].status, 'cancelled');
  assert.equal(aborted.trace.subagents[1].tools[0].status, 'cancelled');
  assert.equal(aborted.trace.lead_thoughts.length, 2);
  assert.equal(aborted.trace.lead_thoughts[0].content, 'Internal thought');
  assert.equal(aborted.trace.lead_thoughts[1].content, 'Wait let me inspect more files before answering...');

  // 2. Server-cancelled done event with generic placeholder does NOT pollute lead_thoughts
  const serverDone = buildCancelledAssistantMessage({
    partialReply: 'Execution cancelled by user.',
    serverTrace: {
      plan: [],
      lead_thoughts: [{ id: 'lt_1', content: 'Delegating check.' }],
      subagents: [{ subagent_id: 's1', role: 'CodebaseExplorer', status: 'completed', tokens: { input: 900, output: 130, total: 1030 } }],
      verifier: null,
    },
    serverThinking: '⚡ **Thinking · LeadAgent**: Delegating check.',
    serverTokens: { input: 1020, output: 175, total: 1195 },
    duration: 1.9,
  });
  assert.equal(serverDone.cancelled, true);
  assert.equal(serverDone.content, '');
  assert.equal(serverDone.thinking, null);
  assert.equal(serverDone.trace.lead_thoughts.length, 1);
  assert.deepEqual(serverDone.tokens, { input: 1020, output: 175, total: 1195 });

  // 3. Immediate empty stop produces no empty ThinkingBlock trace
  const emptyStop = buildCancelledAssistantMessage({ partialReply: '', duration: 0.3 });
  assert.equal(emptyStop.cancelled, true);
  assert.equal(emptyStop.content, '');
  assert.equal(emptyStop.trace, null);
  assert.equal(emptyStop.thinking, null);
  assert.deepEqual(emptyStop.tokens, { input: 0, output: 0, total: 0 });
});
