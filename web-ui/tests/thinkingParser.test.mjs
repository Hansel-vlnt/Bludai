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
