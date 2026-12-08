import http from 'node:http';
import { spawn } from 'node:child_process';
import assert from 'node:assert/strict';
import { chromium } from 'playwright';

const API_PORT = 8000;
const WEB_PORT = 4173;

// Recorded API calls for assertions
const recorded = {
  streamRequests: [],
  stopRequests: [],
  resumeRequests: [],
  settingsSaves: [],
  artifactRequests: [],
};

// Controllable gates for pausing chunked SSE streams mid-flight
let releaseParallelStream = null;
let parallelStreamStarted = null;
let routerOnline = true;
let errorStreamAttempts = 0;
let currentSettings = {
  nine_router_base_url: 'http://localhost:20128/v1',
  nine_router_api_key: 'sk-...9999',
  tavily_api_key: 'tvl...1234',
  brave_api_key: '',
  // Intentionally differs from SettingsModal initial useState('ag/gemini-4-hydrogen') to guard TS-11
  default_model: 'ag/gemini-4-hydrogen-high',
  subagent_model: 'ag/gemini-4-hydrogen-low',
  default_temperature: 0.5,
  max_tokens: 4096,
  system_instructions: 'Be concise.',
  execution_mode: 'supervised',
  max_steps: 25,
  show_thinking: true,
  theme_accent: 'cyan',
  verify_citations: true,
  max_parallel_subagents: 5,
  default_subagent_budget: 8,
  search_provider: 'auto',
  searxng_url: '',
};

const sampleTrace = {
  plan: [
    { id: 'step_1', title: 'Inspect backend auth routes', status: 'done', assigned_role: 'CodebaseExplorer' },
    { id: 'step_2', title: 'Check OAuth best practices', status: 'done', assigned_role: 'Researcher' },
  ],
  lead_thoughts: [
    { id: 'lt_1', content: 'Dispatching CodebaseExplorer and Researcher in parallel.', timestamp: 1733123456.1 },
  ],
  subagents: [
    {
      subagent_id: 'sub_1',
      role: 'CodebaseExplorer',
      model: 'ag/gemini-4-hydrogen-low',
      objective: 'Locate auth middleware and route guards',
      status: 'completed',
      budget: 8,
      tools_used: 2,
      thoughts: ['Scanning backend/bludai/api/server.py for auth routes.'],
      tools: [
        { id: 'tc_1', name: 'grep_search', status: 'completed', preview: 'server.py:42 auth check' },
        { id: 'tc_2', name: 'read_file', status: 'error', preview: 'File not found: missing.py' },
      ],
      artifacts: ['artifact://audit-report.md'],
      sources: [{ type: 'file', ref: 'server.py:L42', title: 'server.py' }],
      tokens: { input: 240, output: 110, total: 350 },
    },
    {
      subagent_id: 'sub_2',
      role: 'Researcher',
      model: 'ag/gemini-4-hydrogen-low',
      objective: 'Verify RFC 9700 security recommendations',
      status: 'completed',
      budget: 6,
      tools_used: 1,
      thoughts: ['Fetching OAuth security guidance.'],
      tools: [
        { id: 'tc_3', name: 'web_search', status: 'completed', preview: 'RFC 9700 PKCE guidance' },
      ],
      artifacts: [],
      sources: [{ type: 'url', ref: 'https://example.org/rfc9700', title: 'RFC 9700' }],
      tokens: { input: 180, output: 90, total: 270 },
    },
  ],
  verifier: {
    status: 'completed',
    sources_checked: 2,
    summary: 'All 2 references grounded.',
  },
};

function sse(obj) {
  return `data: ${JSON.stringify(obj)}\n\n`;
}

function readJsonBody(req) {
  return new Promise((resolve) => {
    let raw = '';
    req.on('data', (chunk) => {
      raw += chunk;
    });
    req.on('end', () => {
      try {
        resolve(raw ? JSON.parse(raw) : {});
      } catch {
        resolve({});
      }
    });
  });
}

function createMockBackend() {
  return http.createServer(async (req, res) => {
    const url = new URL(req.url, `http://localhost:${API_PORT}`);
    res.setHeader('Access-Control-Allow-Origin', '*');
    res.setHeader('Access-Control-Allow-Methods', 'GET, POST, PUT, PATCH, DELETE, OPTIONS');
    res.setHeader('Access-Control-Allow-Headers', 'Content-Type');

    if (req.method === 'OPTIONS') {
      res.writeHead(204);
      res.end();
      return;
    }

    const json = (data, status = 200) => {
      res.writeHead(status, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify(data));
    };

    if (url.pathname === '/api/workspace' && req.method === 'GET') {
      return json({ path: 'd:/Bludai', name: 'Bludai', is_git: true, git_branch: 'main', git_is_clean: true });
    }
    if (url.pathname === '/api/workspace/recent') return json([]);
    if (url.pathname === '/api/settings' && req.method === 'GET') return json(currentSettings);
    if (url.pathname === '/api/settings' && req.method === 'POST') {
      const body = await readJsonBody(req);
      recorded.settingsSaves.push(body);
      currentSettings = { ...currentSettings, ...body };
      if (body.nine_router_base_url !== undefined) {
        routerOnline = !String(body.nine_router_base_url).includes('29999');
      }
      return json({ status: 'success', settings: currentSettings });
    }
    if (url.pathname === '/api/models') {
      const models = routerOnline
        ? [
            { id: 'ag/gemini-4-hydrogen', name: 'gemini-4-hydrogen', provider: 'ag', tag: 'Fast', is_default: currentSettings.default_model === 'ag/gemini-4-hydrogen' },
            { id: 'ag/gemini-4-hydrogen-high', name: 'gemini-4-hydrogen-high', provider: 'ag', tag: 'High', is_default: currentSettings.default_model === 'ag/gemini-4-hydrogen-high' },
            { id: 'ag/gemini-4-hydrogen-low', name: 'gemini-4-hydrogen-low', provider: 'ag', tag: 'Fast', is_default: currentSettings.default_model === 'ag/gemini-4-hydrogen-low' },
          ]
        : [];
      return json({
        data: models,
        active_model: currentSettings.default_model,
        roles: {},
        total: models.length,
        router_online: routerOnline,
      });
    }
    if (url.pathname === '/api/roles') {
      if (req.method === 'POST') return json({ status: 'success' });
      return json({ Researcher: 'ag/gemini-4-hydrogen-low', CodebaseExplorer: 'ag/gemini-4-hydrogen-low' });
    }
    if (url.pathname === '/api/agents' && req.method === 'GET') {
      return json({
        data: [
          { id: 'researcher', name: 'Researcher', role: 'search', tools: ['web_search', 'web_fetch'], enabled: true },
          { id: 'explorer', name: 'CodebaseExplorer', role: 'explore', tools: ['list_dir', 'grep_search', 'read_file'], enabled: true },
          { id: 'coder', name: 'Coder', role: 'code', tools: ['read_file', 'replace_content', 'run_terminal_command'], enabled: true },
          { id: 'reviewer', name: 'CodeReviewer', role: 'review', tools: ['grep_search', 'read_file'], enabled: true },
        ],
      });
    }
    if (url.pathname === '/api/tools') {
      return json({
        data: [
          { id: 'list_dir', name: 'List Directory', category: 'filesystem', description: 'List directory' },
          { id: 'grep_search', name: 'Grep Code Search', category: 'code', description: 'Grep search' },
          { id: 'read_file', name: 'Read File', category: 'filesystem', description: 'Read file' },
          { id: 'web_fetch', name: 'Web Fetch', category: 'network', description: 'Fetch web page' },
          { id: 'write_artifact', name: 'Write Artifact', category: 'artifact', description: 'Write artifact' },
        ],
      });
    }
    if (url.pathname === '/api/sessions' && req.method === 'GET') {
      return json([{ thread_id: 'hist_thread_1', title: 'Persisted Research Session', mode: 'role' }]);
    }

    if (url.pathname === '/api/sessions/hist_thread_1/history') {
      return json({
        messages: [
          { role: 'user', content: 'Show persisted architecture notes' },
          { role: 'system', content: 'INTERNAL_TOOL_NOISE_SHOULD_NOT_RENDER' },
          {
            role: 'assistant',
            content: 'Persisted answer with inline `path_sanitizer.py` and code block:\n```xml\n<think>preserved inside code</think>\n```\nDone.',
            trace: sampleTrace,
            duration: 4.5,
            tokens: { input: 420, output: 200, total: 620 },
          },
        ],
        mode: 'role',
        title: 'Persisted Research Session',
        project_path: 'd:/Bludai',
        plan: sampleTrace.plan,
        artifacts: ['artifact://audit-report.md'],
        sources: [{ type: 'file', ref: 'server.py:L42', title: 'server.py' }],
      });
    }

    if (url.pathname.match(/^\/api\/sessions\/[^/]+\/artifacts\/.+$/)) {
      recorded.artifactRequests.push(url.pathname);
      return json({
        name: 'audit-report.md',
        uri: 'artifact://audit-report.md',
        size: 35,
        content: '# Audit Findings\nAll checks passed.',
      });
    }

    if (url.pathname === '/api/chat/stop' && req.method === 'POST') {
      const body = await readJsonBody(req);
      recorded.stopRequests.push(body);
      return json({ status: 'cancelled', thread_id: body.thread_id });
    }

    if (url.pathname === '/api/chat/resume' && req.method === 'POST') {
      const body = await readJsonBody(req);
      recorded.resumeRequests.push(body);
      res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' });
      res.write(sse({ type: 'content', delta: 'Command approved and executed cleanly.' }));
      res.write(
        sse({
          type: 'done',
          reply: 'Command approved and executed cleanly.',
          trace: null,
          thinking: '',
          duration: 0.8,
          tokens: { input: 50, output: 20, total: 70 },
          plan: [],
          artifacts: [],
          sources: [],
        })
      );
      res.end();
      return;
    }

    if (url.pathname === '/api/chat/stream' && req.method === 'POST') {
      const body = await readJsonBody(req);
      recorded.streamRequests.push(body);
      res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache', Connection: 'keep-alive' });

      const msg = String(body.message || '');

      // Scenario 1: Direct fast-path (no trace, no thinking)
      if (msg.includes('fast path')) {
        res.write(sse({ type: 'content', delta: 'Hello from direct fast-path!' }));
        res.write(
          sse({
            type: 'done',
            reply: 'Hello from direct fast-path!',
            trace: null,
            thinking: '',
            duration: 0.4,
            tokens: { input: 12, output: 8, total: 20 },
            plan: [],
            artifacts: [],
            sources: [],
          })
        );
        res.end();
        return;
      }

      // Scenario 2: Parallel multi-subagent stream with mid-flight pause
      if (msg.includes('parallel')) {
        res.write(
          sse({
            type: 'plan_updated',
            event: 'plan_updated',
            steps: [
              { id: 'step_1', title: 'Inspect backend auth routes', status: 'in_progress', assigned_role: 'CodebaseExplorer' },
              { id: 'step_2', title: 'Check OAuth best practices', status: 'pending', assigned_role: 'Researcher' },
            ],
            progress: 25,
          })
        );
        res.write(sse({ type: 'lead_thought', event: 'lead_thought', node: 'lead_agent', delta: 'Dispatching CodebaseExplorer ' }));
        res.write(sse({ type: 'lead_thought', event: 'lead_thought', node: 'lead_agent', delta: 'and Researcher in parallel.' }));
        // Also send full content + legacy thought to ensure zero duplication
        res.write(sse({ type: 'lead_thought', event: 'lead_thought', node: 'lead_agent', content: 'Dispatching CodebaseExplorer and Researcher in parallel.' }));
        res.write(sse({ type: 'thought', agent: 'Supervisor', content: 'LEGACY_DUPLICATE_SHOULD_NOT_COUNT' }));

        res.write(
          sse({
            type: 'subagent_start',
            event: 'subagent_start',
            subagent_id: 'sub_1',
            role: 'CodebaseExplorer',
            objective: 'Locate auth middleware and route guards',
            budget: 8,
            model: 'ag/gemini-4-hydrogen-low',
          })
        );
        res.write(
          sse({
            type: 'subagent_start',
            event: 'subagent_start',
            subagent_id: 'sub_2',
            role: 'Researcher',
            objective: 'Verify RFC 9700 security recommendations',
            budget: 6,
            model: 'ag/gemini-4-hydrogen-low',
          })
        );
        res.write(sse({ type: 'subagent_thought', event: 'subagent_thought', subagent_id: 'sub_1', role: 'CodebaseExplorer', delta: 'Scanning server.py...' }));
        res.write(
          sse({
            type: 'subagent_tool',
            event: 'subagent_tool',
            subagent_id: 'sub_1',
            role: 'CodebaseExplorer',
            tool: 'grep_search',
            tool_call_id: 'tc_1',
            status: 'running',
            preview: '',
            tools_used: 1,
            budget: 8,
          })
        );
        // Legacy compat tool event (must not double count)
        res.write(sse({ type: 'tool', name: 'grep_search', status: 'running', agent: 'CodebaseExplorer', tool_call_id: 'tc_1' }));
        res.write(
          sse({
            type: 'subagent_tool',
            event: 'subagent_tool',
            subagent_id: 'sub_1',
            role: 'CodebaseExplorer',
            tool: 'read_file',
            tool_call_id: 'tc_2',
            status: 'running',
            preview: '',
            tools_used: 2,
            budget: 8,
          })
        );
        res.write(
          sse({
            type: 'subagent_tool',
            event: 'subagent_tool',
            subagent_id: 'sub_2',
            role: 'Researcher',
            tool: 'web_search',
            tool_call_id: 'tc_3',
            status: 'running',
            preview: '',
            tools_used: 1,
            budget: 6,
          })
        );

        if (parallelStreamStarted) parallelStreamStarted();
        await new Promise((resolve) => {
          releaseParallelStream = resolve;
        });

        // Transition tools -> completed / error
        res.write(
          sse({
            type: 'subagent_tool',
            event: 'subagent_tool',
            subagent_id: 'sub_1',
            role: 'CodebaseExplorer',
            tool: 'grep_search',
            tool_call_id: 'tc_1',
            status: 'completed',
            preview: 'server.py:42 auth check',
            tools_used: 2,
            budget: 8,
          })
        );
        res.write(
          sse({
            type: 'subagent_tool',
            event: 'subagent_tool',
            subagent_id: 'sub_1',
            role: 'CodebaseExplorer',
            tool: 'read_file',
            tool_call_id: 'tc_2',
            status: 'error',
            preview: 'File not found: missing.py',
            tools_used: 2,
            budget: 8,
          })
        );
        res.write(
          sse({
            type: 'subagent_tool',
            event: 'subagent_tool',
            subagent_id: 'sub_2',
            role: 'Researcher',
            tool: 'web_search',
            tool_call_id: 'tc_3',
            status: 'completed',
            preview: 'RFC 9700 PKCE guidance',
            tools_used: 1,
            budget: 6,
          })
        );
        res.write(
          sse({
            type: 'subagent_done',
            event: 'subagent_done',
            subagent_id: 'sub_1',
            role: 'CodebaseExplorer',
            status: 'completed',
            tools_used: 2,
            budget: 8,
            tokens: { input: 240, output: 110, total: 350 },
            artifacts: ['artifact://audit-report.md'],
            sources: [{ type: 'file', ref: 'server.py:L42', title: 'server.py' }],
          })
        );
        res.write(
          sse({
            type: 'subagent_done',
            event: 'subagent_done',
            subagent_id: 'sub_2',
            role: 'Researcher',
            status: 'completed',
            tools_used: 1,
            budget: 6,
            tokens: { input: 180, output: 90, total: 270 },
            artifacts: [],
            sources: [{ type: 'url', ref: 'https://example.org/rfc9700', title: 'RFC 9700' }],
          })
        );
        res.write(sse({ type: 'verifier_start', event: 'verifier_start', sources_count: 2 }));
        res.write(
          sse({
            type: 'verifier_done',
            event: 'verifier_done',
            status: 'completed',
            sources_checked: 2,
            summary: 'All 2 references grounded.',
          })
        );
        res.write(sse({ type: 'content', delta: 'Parallel synthesis complete [server.py:L42].' }));
        res.write(
          sse({
            type: 'done',
            reply: 'Parallel synthesis complete [server.py:L42].',
            trace: sampleTrace,
            thinking: '',
            duration: 3.2,
            tokens: { input: 420, output: 200, total: 620 },
            plan: sampleTrace.plan,
            artifacts: ['artifact://audit-report.md'],
            sources: [{ type: 'file', ref: 'server.py:L42', title: 'server.py' }],
          })
        );
        res.end();
        return;
      }

      // Scenario 5: Long-running stream for Stop button test
      if (msg.includes('long running')) {
        res.write(sse({ type: 'lead_thought', event: 'lead_thought', node: 'lead_agent', delta: 'Working on slow task...' }));
        const keepAlive = setInterval(() => {
          if (!res.writableEnded) {
            res.write(': keepalive\n\n');
          }
        }, 500);
        req.on('close', () => {
          clearInterval(keepAlive);
          if (!res.writableEnded) res.end();
        });
        return;
      }

      // Scenario 6: Terminal approval interrupt
      if (msg.includes('run pytest')) {
        res.write(
          sse({
            type: 'interrupt',
            interrupt: {
              type: 'terminal_approval',
              agent: 'Coder',
              command: 'pytest -q',
              cwd: 'd:/Bludai/backend',
              scope: 'terminal',
              destructive: false,
              description: 'Run test suite in backend',
            },
          })
        );
        res.end();
        return;
      }

      // Scenario 7: Offline / upstream SSE error + Retry recovery
      if (msg.includes('trigger router error')) {
        errorStreamAttempts += 1;
        if (errorStreamAttempts === 1) {
          res.write(sse({ type: 'error', error: 'Connection refused (offline gateway)', retryable: true }));
          res.end();
          return;
        }
        res.write(sse({ type: 'content', delta: 'Recovered after retry!' }));
        res.write(
          sse({
            type: 'done',
            reply: 'Recovered after retry!',
            trace: null,
            thinking: '',
            duration: 0.3,
            tokens: { input: 10, output: 6, total: 16 },
            plan: [],
            artifacts: [],
            sources: [],
          })
        );
        res.end();
        return;
      }

      res.write(sse({ type: 'done', reply: 'OK', trace: null, thinking: '', duration: 0.1, tokens: { input: 5, output: 2, total: 7 } }));
      res.end();
      return;
    }

    return json({ detail: `Not mocked: ${req.method} ${url.pathname}` }, 404);
  });
}

async function waitForHttp(url, timeoutMs = 15000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const r = await fetch(url);
      if (r.ok) return;
    } catch {
      // retry
    }
    await new Promise((r) => setTimeout(r, 200));
  }
  throw new Error(`Timed out waiting for ${url}`);
}

async function main() {
  const backend = createMockBackend();
  await new Promise((resolve) => backend.listen(API_PORT, '127.0.0.1', resolve));

  const viteProc = spawn(process.execPath, ['node_modules/vite/bin/vite.js', 'preview', '--port', String(WEB_PORT), '--strictPort', '--host', '127.0.0.1'], {
    cwd: process.cwd(),
    stdio: 'pipe',
  });

  let browser;
  const pageErrors = [];
  const consoleErrors = [];
  let allowExpectedStreamErrorLog = false;

  try {
    await waitForHttp(`http://127.0.0.1:${WEB_PORT}/`);
    browser = await chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });

    page.on('pageerror', (err) => pageErrors.push(err.message));
    page.on('console', (msg) => {
      if (msg.type() === 'error') {
        const txt = msg.text();
        if (allowExpectedStreamErrorLog && txt.includes('Streaming request failed:')) return;
        consoleErrors.push(txt);
      }
    });

    await page.goto(`http://127.0.0.1:${WEB_PORT}/`, { waitUntil: 'networkidle' });

    // --- Scenario 1: Direct fast-path (no fake ThinkingBlock) ---
    await page.fill('textarea', 'Hello fast path');
    await page.click('[data-testid="send-button"]');
    await page.waitForSelector('text=Hello from direct fast-path!');
    assert.equal(await page.locator('[data-testid="thinking-block"]').count(), 0, 'Direct fast-path must NOT render ThinkingBlock');
    assert.equal(recorded.streamRequests[0].lead_model, 'ag/gemini-4-hydrogen-high', 'Stream request must send active lead_model');
    assert.ok((await page.locator('[data-testid="router-status-badge"]').textContent()).includes('3 Models'), 'Online router badge must show live model count');
    console.log('PASS [1/7]: Direct fast-path renders without fake ThinkingBlock and sends lead_model');

    // --- Scenario 2: Parallel multi-subagent stream + Constellation Graph + Telemetry + Artifact Preview ---
    const startedPromise = new Promise((resolve) => {
      parallelStreamStarted = resolve;
    });
    await page.fill('textarea', 'Run parallel analysis');
    await page.click('[data-testid="send-button"]');
    await startedPromise;

    // Verify live ThinkingIndicator parallel lanes & tool statuses while in-flight
    await page.waitForSelector('[data-testid="thinking-indicator"]');
    await page.waitForSelector('[data-testid="subagent-lane-sub_1"]');
    await page.waitForSelector('[data-testid="subagent-lane-sub_2"]');

    const grepToolPill = page.locator('[data-tool-id="tc_1"]');
    assert.equal(await grepToolPill.getAttribute('data-tool-status'), 'running');
    assert.ok((await grepToolPill.textContent()).includes('Code Search'), 'grep_search must render as Code Search');

    // Check Fleet Graph renders live parallel subagents and has zero mock buttons
    await page.getByRole('button', { name: /Fleet Graph/i }).click();
    await page.waitForSelector('[data-testid="graph-subagent-node-sub_1"]');
    await page.waitForSelector('[data-testid="graph-subagent-node-sub_2"]');
    assert.equal(await page.locator('button:has-text("p2p vector")').count(), 0, 'p2p vector mock button must be removed');
    assert.equal(await page.locator('button:has-text("test approval")').count(), 0, 'test approval mock button must be removed');

    // Inspect live subagent popover + Escape dismiss
    await page.click('[data-testid="graph-subagent-node-sub_1"]');
    await page.waitForSelector('[data-testid="subagent-inspector-popover"]');
    assert.ok((await page.locator('[data-testid="subagent-inspector-popover"]').textContent()).includes('Locate auth middleware'));
    await page.keyboard.press('Escape');
    await page.waitForSelector('[data-testid="subagent-inspector-popover"]', { state: 'detached' });

    // Switch back to Task Stream and complete the parallel stream
    await page.getByRole('button', { name: /Task Stream/i }).click();
    releaseParallelStream();

    await page.waitForSelector('text=Parallel synthesis complete [server.py:L42].');
    const thinkingBlock = page.locator('[data-testid="thinking-block"]').first();
    await thinkingBlock.waitFor();

    // Default collapsed with informative summary header
    const toggleBtn = thinkingBlock.locator('button[aria-expanded]').first();
    assert.equal(await toggleBtn.getAttribute('aria-expanded'), 'false', 'ThinkingBlock must be collapsed by default');
    const summaryText = await toggleBtn.textContent();
    assert.ok(summaryText.includes('3.2s') && summaryText.includes('2 subagents') && summaryText.includes('3 tools'), `Unexpected summary: ${summaryText}`);

    // Expand ThinkingBlock and verify full attribution
    await toggleBtn.click();
    assert.equal(await toggleBtn.getAttribute('aria-expanded'), 'true');
    const blockText = await thinkingBlock.textContent();
    assert.ok(blockText.includes('Lead Agent'));
    assert.ok(blockText.includes('CodebaseExplorer'));
    assert.ok(blockText.includes('Researcher'));
    assert.ok(blockText.includes('Code Search'));
    assert.ok(blockText.includes('Citation Verifier'));
    assert.ok(blockText.includes('2 sources checked'));
    assert.ok(!blockText.includes('LEGACY_DUPLICATE_SHOULD_NOT_COUNT'), 'Legacy thought events must not duplicate canonical trace');

    // Open TelemetryPanel and preview generated artifact via native <dialog>
    await page.keyboard.press('Control+b');
    await page.waitForSelector('[data-testid="telemetry-panel"]');
    assert.ok((await page.locator('[data-testid="telemetry-plan"]').textContent()).includes('Inspect backend auth routes'));
    assert.ok((await page.locator('[data-testid="telemetry-subagents"]').textContent()).includes('CodebaseExplorer'));
    await page.click('[data-testid="artifact-item-audit-report.md"]');
    await page.waitForSelector('[data-testid="artifact-preview-content"]');
    const artContent = await page.locator('[data-testid="artifact-preview-content"]').textContent();
    assert.ok(artContent.includes('# Audit Findings'), `Unexpected artifact content: ${artContent}`);
    assert.ok(recorded.artifactRequests.some((p) => p.endsWith('/artifacts/audit-report.md')), 'Artifact request must strip artifact:// prefix');
    await page.keyboard.press('Escape');
    await page.waitForSelector('[data-testid="artifact-preview-content"]', { state: 'detached' });
    // Close TelemetryPanel
    await page.keyboard.press('Control+b');
    console.log('PASS [2/7]: Parallel lanes, Constellation Graph live nodes/popover, collapsed ThinkingBlock, Telemetry & Artifact Preview modal');

    // --- Scenario 3: Reload session restores ThinkingBlock from /history & filters system role ---
    await page.goto(`http://127.0.0.1:${WEB_PORT}/?thread=hist_thread_1`, { waitUntil: 'networkidle' });
    await page.waitForSelector('text=Persisted answer with inline');
    const bodyText = await page.locator('body').textContent();
    assert.ok(!bodyText.includes('INTERNAL_TOOL_NOISE_SHOULD_NOT_RENDER'), 'Legacy system messages must not render');
    assert.ok(bodyText.includes('<think>preserved inside code</think>'), 'Code-block <think> tags must stay preserved');
    assert.equal(await page.locator('.markdown-body p pre').count(), 0, 'Inline code must never nest <pre> inside <p>');
    const histBlock = page.locator('[data-testid="thinking-block"]').first();
    await histBlock.waitFor();
    assert.equal(await histBlock.locator('button[aria-expanded]').first().getAttribute('aria-expanded'), 'false');
    console.log('PASS [3/7]: Session reload restores ThinkingBlock from /history, preserves code <think>, avoids <pre>-in-<p>, and filters system bubbles');

    // --- Scenario 4: Settings v2 fields + masked secret preservation + show_thinking = false ---
    await page.locator('button[title="Settings"], button:has-text("Settings")').first().click();
    await page.waitForSelector('[data-testid="settings-modal"]');
    // Verify Agent tab v2 fields
    await page.waitForSelector('#setting-max-parallel');
    await page.waitForSelector('#setting-subagent-budget');
    // Verify Connectivity tab search provider & masked secret badges
    await page.getByRole('button', { name: /Connectivity & Search/i }).click();
    await page.waitForSelector('#setting-search-provider');
    await page.waitForSelector('#setting-searxng-url');
    await page.waitForSelector('#setting-tavily-key');
    await page.waitForSelector('#setting-brave-key');
    // Verify Generation tab subagent_model
    await page.getByRole('button', { name: /Defaults & Models/i }).click();
    assert.ok((await page.locator('[data-testid="settings-modal"]').textContent()).includes('Subagent Model'));
    // Toggle show_thinking OFF on Theme tab and Save (click the visible React Aria Switch label)
    await page.getByRole('button', { name: /Interface & Theme/i }).click();
    await page.locator('label:has(input[aria-label="Show Reasoning and Multi-Agent Traces"])').click();
    await page.click('[data-testid="settings-save-button"]');
    await page.waitForSelector('[data-testid="settings-modal"]', { state: 'detached', timeout: 5000 });

    const savedPayload = recorded.settingsSaves[recorded.settingsSaves.length - 1];
    assert.equal(savedPayload.show_thinking, false, 'show_thinking=false must be saved');
    assert.equal(savedPayload.nine_router_api_key, undefined, 'Untouched masked nine_router_api_key must NOT be sent');
    assert.equal(savedPayload.tavily_api_key, undefined, 'Untouched masked tavily_api_key must NOT be sent');
    // ThinkingBlock must now be hidden
    assert.equal(await page.locator('[data-testid="thinking-block"]').count(), 0, 'ThinkingBlock must hide when show_thinking=false');
    console.log('PASS [4/7]: Settings v2 fields, masked secret preservation, and show_thinking=false hides ThinkingBlock');

    // --- Scenario 5: Stop button aborts stream, sends POST /api/chat/stop, and hides ThinkingIndicator when show_thinking=false ---
    await page.fill('textarea', 'Start long running task');
    await page.click('[data-testid="send-button"]');
    await page.waitForSelector('[data-testid="stop-button"]');
    assert.equal(await page.locator('[data-testid="thinking-indicator"]').count(), 0, 'ThinkingIndicator must hide when show_thinking=false');
    await page.waitForSelector('[data-testid="minimal-generating-indicator"]');
    await page.click('[data-testid="stop-button"]');
    await page.waitForSelector('[data-testid="send-button"]');
    assert.ok(recorded.stopRequests.length >= 1, 'Stop button must POST /api/chat/stop');
    assert.equal(recorded.stopRequests[0].thread_id, 'hist_thread_1');
    assert.equal(await page.locator('text=Stream failed:').count(), 0, 'Abort must not trigger red error banner');

    // Verify clicking New Orchestration while a request hangs aborts cleanly and unlocks textarea
    await page.fill('textarea', 'Start long running task 2');
    await page.click('[data-testid="send-button"]');
    await page.waitForSelector('[data-testid="stop-button"]');
    await page.getByRole('button', { name: /New Orchestration/i }).click();
    await page.waitForSelector('[data-testid="send-button"]');
    assert.equal(await page.locator('textarea').isDisabled(), false, 'New Orchestration must unlock textarea immediately');
    assert.equal(await page.locator('text=Execution stopped by user.').count(), 0, 'Aborted prior run must not bleed into new chat');
    console.log('PASS [5/7]: Stop button and New Orchestration abort cleanly, post /api/chat/stop, unlock textarea, and hide ThinkingIndicator');

    // --- Scenario 6: Interrupt approval [2] Yes, don't ask again sends always_allow + scope ---
    await page.fill('textarea', 'Please run pytest now');
    await page.click('[data-testid="send-button"]');
    await page.waitForSelector('[data-testid="terminal-approval-card"]');
    await page.click('[data-testid="approval-always"]');
    await page.waitForSelector('text=Command approved and executed cleanly.');
    assert.equal(recorded.resumeRequests.length, 1);
    assert.deepEqual(
      {
        approved: recorded.resumeRequests[0].approved,
        always_allow: recorded.resumeRequests[0].always_allow,
        scope: recorded.resumeRequests[0].scope,
      },
      { approved: true, always_allow: true, scope: 'terminal' }
    );

    // Bonus: Check Edit Roster modal shows both display title and raw v2 tool IDs
    await page.getByRole('button', { name: /Edit Roster/i }).click();
    await page.waitForSelector('text=New Specialist');
    await page.click('button:has-text("New Specialist")');
    const modalContent = await page.locator('body').textContent();
    assert.ok(
      modalContent.includes('Grep Code Search') && modalContent.includes('grep_search') && modalContent.includes('list_dir'),
      'Workplace modal must expose both display titles and v2 tool IDs'
    );
    await page.click('button:has-text("Cancel")');
    await page.keyboard.press('Escape');
    await page.locator('button[aria-label="Close"], button:has(svg.lucide-x)').first().click().catch(() => {});
    console.log('PASS [6/7]: [2] Yes, dont ask again sends always_allow+scope to /api/chat/resume, and Workplace Modal exposes v2 tools');

    // --- Scenario 7: Offline Router Badge & SSE Error Retry Recovery (TS-14) ---
    // Point settings to unreachable port -> top-bar badge must switch to Offline
    await page.locator('button[title="Settings"], button:has-text("Settings")').first().click();
    await page.waitForSelector('[data-testid="settings-modal"]');
    await page.getByRole('button', { name: /Connectivity & Search/i }).click();
    const baseUrlInput = page.locator('[data-testid="settings-modal"] input[placeholder="http://localhost:20128/v1"]');
    await baseUrlInput.fill('http://127.0.0.1:29999/v1');
    await page.click('[data-testid="settings-save-button"]');
    await page.waitForSelector('[data-testid="settings-modal"]', { state: 'detached', timeout: 5000 });

    await page.waitForFunction(
      () => document.querySelector('[data-testid="router-status-badge"]')?.textContent?.includes('Offline'),
      { timeout: 5000 }
    );

    // Send prompt -> SSE error event must render Retry button, clicking Retry recovers cleanly
    allowExpectedStreamErrorLog = true;
    await page.fill('textarea', 'Please trigger router error');
    await page.click('[data-testid="send-button"]');
    await page.waitForSelector('[data-testid="stream-error-banner"]');
    await page.waitForSelector('[data-testid="retry-button"]');
    allowExpectedStreamErrorLog = false;

    await page.click('[data-testid="retry-button"]');
    await page.waitForSelector('text=Recovered after retry!');
    assert.equal(await page.locator('[data-testid="stream-error-banner"]').count(), 0, 'Error banner must clear after successful retry');
    console.log('PASS [7/7]: Offline router badge switches to Offline immediately and SSE error renders clickable Retry button');

    assert.deepEqual(pageErrors, [], `Unexpected page errors: ${pageErrors.join('; ')}`);
    assert.deepEqual(consoleErrors, [], `Unexpected console errors: ${consoleErrors.join('; ')}`);
    console.log('ALL 7 PLAYWRIGHT E2E SCENARIOS PASSED WITH 0 PAGE/CONSOLE ERRORS!');
  } finally {
    if (browser) await browser.close();
    if (typeof backend.closeAllConnections === 'function') {
      backend.closeAllConnections();
    }
    backend.close();
    if (viteProc && !viteProc.killed) {
      if (process.platform === 'win32') {
        await new Promise((resolve) => {
          const killer = spawn('taskkill', ['/pid', String(viteProc.pid), '/f', '/t'], { stdio: 'ignore' });
          killer.on('exit', resolve);
          killer.on('error', resolve);
        });
      } else {
        viteProc.kill('SIGTERM');
      }
    }
  }
}

main()
  .then(() => process.exit(0))
  .catch((err) => {
    console.error('E2E FAILED:', err);
    process.exit(1);
  });
