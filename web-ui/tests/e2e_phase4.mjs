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
  agentCreates: [],
  agentUpdates: [],
  agentDeletes: [],
  agentValidations: [],
  agentResets: 0,
  modelTests: [],
  modelToolTests: [],
  peakConcurrentModelTests: 0,
};
let activeModelTests = 0;

const ALLOWED_PLACEHOLDERS = [
  'active_roster',
  'agent_id',
  'agent_name',
  'allowed_subagents',
  'allowed_tools',
  'objective',
  'sources_block',
  'workspace_name',
  'workspace_path',
];

const MOCK_TOOLS = [
  { id: 'list_dir', name: 'List Directory', category: 'File Operations', privilege: 'read_only', description: 'List directory' },
  { id: 'grep_search', name: 'Grep Code Search', category: 'Codebase Search', privilege: 'read_only', description: 'Grep search' },
  { id: 'read_file', name: 'Read File', category: 'File Operations', privilege: 'read_only', description: 'Read file' },
  { id: 'create_file', name: 'Create File', category: 'File Operations', privilege: 'execution', description: 'Create file' },
  { id: 'replace_content', name: 'Edit / Replace File', category: 'File Operations', privilege: 'execution', description: 'Replace content' },
  { id: 'run_terminal_command', name: 'Terminal Command Execution', category: 'Terminal', privilege: 'execution', description: 'Run shell commands' },
  { id: 'web_search', name: 'Live Web Search', category: 'Internet Search', privilege: 'read_only', description: 'Web search' },
  { id: 'web_fetch', name: 'Fetch Web Page', category: 'Internet Search', privilege: 'read_only', description: 'Fetch web page' },
  { id: 'write_artifact', name: 'Write Artifact', category: 'Artifacts', privilege: 'artifact', description: 'Write artifact' },
  { id: 'read_artifact', name: 'Read Artifact', category: 'Artifacts', privilege: 'artifact', description: 'Read artifact' },
  { id: 'list_artifacts', name: 'List Artifacts', category: 'Artifacts', privilege: 'artifact', description: 'List artifacts' },
  { id: 'save_plan', name: 'Save Execution Plan', category: 'Planning', privilege: 'planning', description: 'Save plan' },
];

const EXECUTION_TOOL_IDS = new Set(MOCK_TOOLS.filter((t) => t.privilege === 'execution').map((t) => t.id));
const KNOWN_TOOL_IDS = new Set(MOCK_TOOLS.map((t) => t.id));

function makeAgentBundle(cfg, promptMd) {
  return {
    ...cfg,
    prompt_md: promptMd,
    system_prompt: promptMd,
    model: cfg.llm.model,
    temperature: cfg.llm.temperature,
    reasoning_effort: cfg.llm.reasoning_effort,
    fallback_model: cfg.llm.fallback_model,
    tools: [...cfg.capabilities.allowed_tools],
    allowed_subagents: [...cfg.capabilities.allowed_subagents],
    icon: cfg.ui.icon,
    color: cfg.ui.color,
    is_system: cfg.is_builtin,
  };
}

function createInitialMockAgents() {
  return [
    makeAgentBundle(
      {
        id: 'lead_orchestrator',
        version: '1.0.0',
        name: 'LeadAgent',
        title: 'Lead Orchestrator',
        description: 'Plans workflows and delegates to specialists.',
        execution_mode: 'supervisor',
        aliases: ['Supervisor'],
        enabled: true,
        is_builtin: true,
        ui: { icon: 'Cpu', color: '#00E5FF' },
        llm: { provider: '9router', model: '', temperature: null, reasoning_effort: null, fallback_model: null },
        planning_policy: { require_plan_first: 'adaptive', require_human_approval: false, max_plan_steps: 6 },
        guardrails: { max_steps: 12, max_retries_per_task: 2, timeout_seconds: 120, allow_direct_execution: false, max_delegation_depth: 2 },
        capabilities: { allowed_tools: ['read_artifact', 'list_artifacts'], allowed_subagents: ['researcher', 'codebase_explorer', 'coder', 'code_reviewer'] },
        context_policy: { pass_full_history: true, offload_raw_outputs_to_artifacts: true, offload_threshold_chars: 6000 },
      },
      'You are LeadAgent inside {{workspace_name}}.'
    ),
    makeAgentBundle(
      {
        id: 'researcher',
        version: '1.0.0',
        name: 'Researcher',
        title: 'Web Research Specialist',
        description: 'Web research specialist.',
        execution_mode: 'worker',
        aliases: [],
        enabled: true,
        is_builtin: true,
        ui: { icon: 'Search', color: '#D500F9' },
        llm: { provider: '9router', model: 'ag/gemini-4-hydrogen-low', temperature: null, reasoning_effort: null, fallback_model: null },
        planning_policy: { require_plan_first: 'never', require_human_approval: false, max_plan_steps: 6 },
        guardrails: { max_steps: 10, max_retries_per_task: 2, timeout_seconds: 120, allow_direct_execution: false, max_delegation_depth: 0 },
        capabilities: { allowed_tools: ['web_search', 'web_fetch', 'write_artifact'], allowed_subagents: [] },
        context_policy: { pass_full_history: false, offload_raw_outputs_to_artifacts: true, offload_threshold_chars: 6000 },
      },
      'You are Researcher for {{objective}}.'
    ),
    makeAgentBundle(
      {
        id: 'codebase_explorer',
        version: '1.0.0',
        name: 'CodebaseExplorer',
        title: 'Codebase Analysis Specialist',
        description: 'Inspects workspace files.',
        execution_mode: 'worker',
        aliases: ['Explorer'],
        enabled: true,
        is_builtin: true,
        ui: { icon: 'Search', color: '#00E5FF' },
        llm: { provider: '9router', model: 'ag/gemini-4-hydrogen-low', temperature: null, reasoning_effort: null, fallback_model: null },
        planning_policy: { require_plan_first: 'never', require_human_approval: false, max_plan_steps: 6 },
        guardrails: { max_steps: 10, max_retries_per_task: 2, timeout_seconds: 120, allow_direct_execution: false, max_delegation_depth: 0 },
        capabilities: { allowed_tools: ['list_dir', 'grep_search', 'read_file'], allowed_subagents: [] },
        context_policy: { pass_full_history: false, offload_raw_outputs_to_artifacts: true, offload_threshold_chars: 6000 },
      },
      'You are CodebaseExplorer inside {{workspace_name}}.'
    ),
    makeAgentBundle(
      {
        id: 'coder',
        version: '1.0.0',
        name: 'Coder',
        title: 'Implementation Engineer',
        description: 'Edits code and runs verification tests.',
        execution_mode: 'worker',
        aliases: [],
        enabled: true,
        is_builtin: true,
        ui: { icon: 'Code', color: '#00E676' },
        llm: { provider: '9router', model: '', temperature: null, reasoning_effort: null, fallback_model: null },
        planning_policy: { require_plan_first: 'never', require_human_approval: false, max_plan_steps: 6 },
        guardrails: { max_steps: 15, max_retries_per_task: 2, timeout_seconds: 180, allow_direct_execution: true, max_delegation_depth: 0 },
        capabilities: { allowed_tools: ['read_file', 'replace_content', 'run_terminal_command'], allowed_subagents: [] },
        context_policy: { pass_full_history: false, offload_raw_outputs_to_artifacts: true, offload_threshold_chars: 6000 },
      },
      'You are Coder inside {{workspace_name}}.'
    ),
    makeAgentBundle(
      {
        id: 'code_reviewer',
        version: '1.0.0',
        name: 'CodeReviewer',
        title: 'Quality & Security Reviewer',
        description: 'Reviews diffs and code quality.',
        execution_mode: 'worker',
        aliases: [],
        enabled: true,
        is_builtin: true,
        ui: { icon: 'ShieldCheck', color: '#FFB300' },
        llm: { provider: '9router', model: '', temperature: null, reasoning_effort: null, fallback_model: null },
        planning_policy: { require_plan_first: 'never', require_human_approval: false, max_plan_steps: 6 },
        guardrails: { max_steps: 10, max_retries_per_task: 2, timeout_seconds: 120, allow_direct_execution: false, max_delegation_depth: 0 },
        capabilities: { allowed_tools: ['grep_search', 'read_file'], allowed_subagents: [] },
        context_policy: { pass_full_history: false, offload_raw_outputs_to_artifacts: true, offload_threshold_chars: 6000 },
      },
      'You are CodeReviewer inside {{workspace_name}}.'
    ),
    makeAgentBundle(
      {
        id: 'citation_verifier',
        version: '1.0.0',
        name: 'Verifier',
        title: 'Citation & Grounding Verifier',
        description: 'Verifies draft answers against tool sources.',
        execution_mode: 'post_processor',
        aliases: ['CitationVerifier'],
        enabled: true,
        is_builtin: true,
        ui: { icon: 'CheckCircle2', color: '#10b981' },
        llm: { provider: '9router', model: '', temperature: null, reasoning_effort: null, fallback_model: null },
        planning_policy: { require_plan_first: 'never', require_human_approval: false, max_plan_steps: 1 },
        guardrails: { max_steps: 2, max_retries_per_task: 0, timeout_seconds: 60, allow_direct_execution: false, max_delegation_depth: 0 },
        capabilities: { allowed_tools: [], allowed_subagents: [] },
        context_policy: { pass_full_history: false, offload_raw_outputs_to_artifacts: false, offload_threshold_chars: 6000 },
      },
      'Verify citations strictly against {{sources_block}}.'
    ),
  ];
}

let mockAgents = createInitialMockAgents();

function validateMockCandidate(payload, existingId = null) {
  const cfg = payload?.config ? { ...payload.config } : { ...payload };
  const promptMd = payload?.prompt_md ?? payload?.system_prompt ?? '';
  const id = String(existingId || cfg.id || '').trim();
  const issues = [];

  if (!/^[a-z][a-z0-9_]{1,51}$/.test(id)) {
    issues.push({ code: 'SCHEMA_ERROR', field: 'id', agent_id: id, message: `Invalid agent id '${id}'.` });
  }
  if (!String(cfg.name || '').trim()) {
    issues.push({ code: 'SCHEMA_ERROR', field: 'name', agent_id: id, message: 'Agent name is required.' });
  }
  if (!String(promptMd || '').trim()) {
    issues.push({ code: 'EMPTY_PROMPT', field: 'prompt_md', agent_id: id, message: 'Agent prompt.md must not be empty.' });
  }

  // Check placeholders outside code fences/spans
  const stripped = String(promptMd).replace(/(```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]+`)/g, '');
  const phRegex = /\{\{\s*([^{}]+?)\s*\}\}/g;
  let m;
  while ((m = phRegex.exec(stripped)) !== null) {
    const token = m[1].trim();
    if (!ALLOWED_PLACEHOLDERS.includes(token)) {
      issues.push({
        code: 'INVALID_PLACEHOLDER',
        field: 'prompt_md',
        agent_id: id,
        message: `Unsupported prompt placeholder '{{${token}}}'.`,
      });
    }
  }

  const tools = cfg.capabilities?.allowed_tools || cfg.tools || [];
  const subagents = cfg.capabilities?.allowed_subagents || cfg.allowed_subagents || [];
  const mode = cfg.execution_mode || 'worker';
  const allowDirect = Boolean(cfg.guardrails?.allow_direct_execution);

  const maxStepsVal = cfg.guardrails?.max_steps;
  if (typeof maxStepsVal === 'number' && (maxStepsVal < 1 || maxStepsVal > 50)) {
    issues.push({
      code: 'INVALID_GUARDRAILS',
      field: 'guardrails.max_steps',
      agent_id: id,
      message: `max_steps must be between 1 and 50 (got ${maxStepsVal}).`,
    });
  }
  const tempVal = cfg.llm?.temperature;
  if (tempVal !== null && tempVal !== undefined && (Number(tempVal) < 0 || Number(tempVal) > 2)) {
    issues.push({
      code: 'INVALID_TEMPERATURE',
      field: 'llm.temperature',
      agent_id: id,
      message: `temperature must be between 0 and 2 (got ${tempVal}).`,
    });
  }

  for (const sid of subagents) {
    const targetAgent = mockAgents.find((a) => a.id === sid);
    if (targetAgent && targetAgent.execution_mode === 'post_processor') {
      issues.push({
        code: 'INVALID_SUBAGENT_TARGET',
        field: 'capabilities.allowed_subagents',
        agent_id: id,
        message: `Post-processor '${sid}' cannot be assigned as a worker delegation target.`,
      });
    }
  }

  for (const tid of tools) {
    if (!KNOWN_TOOL_IDS.has(tid)) {
      issues.push({ code: 'UNKNOWN_TOOL', field: 'capabilities.allowed_tools', agent_id: id, message: `Unknown tool '${tid}'.` });
    } else if (mode === 'supervisor' && !allowDirect && EXECUTION_TOOL_IDS.has(tid)) {
      issues.push({
        code: 'SUPERVISOR_EXECUTION_TOOL',
        field: 'capabilities.allowed_tools',
        agent_id: id,
        message: `Supervisor '${id}' cannot bind execution tool '${tid}' unless allow_direct_execution is true.`,
      });
    }
  }

  // Cycle detection across candidate workspace graph
  const graph = new Map();
  for (const a of mockAgents) {
    graph.set(a.id, [...(a.capabilities?.allowed_subagents || [])]);
  }
  if (id) {
    graph.set(id, [...subagents]);
  }
  const color = new Map();
  for (const k of graph.keys()) color.set(k, 0);
  const stack = [];
  const dfs = (node) => {
    color.set(node, 1);
    stack.push(node);
    for (const nxt of graph.get(node) || []) {
      if (!graph.has(nxt)) continue;
      if (color.get(nxt) === 1) {
        const idx = stack.indexOf(nxt);
        const chain = [...stack.slice(idx), nxt].join(' -> ');
        issues.push({
          code: 'DELEGATION_CYCLE',
          field: 'capabilities.allowed_subagents',
          agent_id: stack[idx],
          message: `Circular delegation cycle detected: ${chain}.`,
        });
      } else if (color.get(nxt) === 0) {
        dfs(nxt);
      }
    }
    stack.pop();
    color.set(node, 2);
  };
  for (const k of [...graph.keys()].sort()) {
    if (color.get(k) === 0) dfs(k);
  }

  return { issues, normalizedConfig: { ...cfg, id }, promptMd };
}

// Controllable gates for pausing chunked SSE streams mid-flight
let releaseParallelStream = null;
let parallelStreamStarted = null;
let releaseAnalyzingStream = null;
let analyzingStreamStarted = null;
let releaseBudgetStream = null;
let budgetStreamStarted = null;
let stalledCancelStreamStarted = null;
let serverCancelStreamStarted = null;
let triggerServerCancel = null;
let modelsResponseDelayMs = 0;
let useExpandedModels = false;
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
    if (url.pathname === '/api/models/test' && req.method === 'POST') {
      const body = await readJsonBody(req);
      const modelId = String(body?.model || '').trim();
      if (!modelId) {
        return json({ detail: 'model is required' }, 422);
      }
      recorded.modelTests.push(modelId);
      activeModelTests += 1;
      recorded.peakConcurrentModelTests = Math.max(recorded.peakConcurrentModelTests, activeModelTests);

      let aborted = false;
      req.on('close', () => {
        if (!res.writableEnded) aborted = true;
      });
      await new Promise((r) => setTimeout(r, 70));
      activeModelTests = Math.max(0, activeModelTests - 1);
      if (aborted || res.writableEnded) return;

      if (modelId === 'ag/gemini-3.8-flash') {
        return json({
          model: modelId,
          status: 'error',
          latency_ms: 310,
          http_status: 503,
          message: 'HTTP 503: upstream model not found',
        });
      }
      if (modelId === 'ag/gemini-4-hydrogen-medium') {
        return json({
          model: modelId,
          status: 'ok',
          latency_ms: 420,
          http_status: 200,
          message: 'OK (420ms): pong',
        });
      }
      return json({
        model: modelId,
        status: 'ok',
        latency_ms: 185,
        http_status: 200,
        message: 'OK (185ms): pong',
      });
    }
    if (url.pathname === '/api/models/test-tools' && req.method === 'POST') {
      const body = await readJsonBody(req);
      const modelId = String(body?.model || '').trim();
      if (!modelId) {
        return json({ detail: 'model is required' }, 422);
      }
      recorded.modelToolTests.push(modelId);

      let aborted = false;
      req.on('close', () => {
        if (!res.writableEnded) aborted = true;
      });
      await new Promise((r) => setTimeout(r, 50));
      if (aborted || res.writableEnded) return;

      if (modelId === 'ag/gemini-4-hydrogen-low') {
        return json({
          model: modelId,
          status: 'ok',
          supports_tools: true,
          supports_parallel: true,
          latency_ms: 410,
          http_status: 200,
          message: 'Parallel tools OK (410ms): echo_a, echo_b',
        });
      }
      if (modelId === 'ag/gemini-4-hydrogen-medium') {
        return json({
          model: modelId,
          status: 'ok',
          supports_tools: true,
          supports_parallel: false,
          latency_ms: 520,
          http_status: 200,
          message: 'Single tool call OK (520ms): echo_a',
        });
      }
      if (modelId === 'ag/gemini-4-hydrogen') {
        return json({
          model: modelId,
          status: 'ok',
          supports_tools: false,
          supports_parallel: false,
          latency_ms: 340,
          http_status: 200,
          message: 'Model returned plain text without calling tools (340ms)',
        });
      }
      if (modelId === 'ag/gemini-3.8-flash') {
        return json({
          model: modelId,
          status: 'error',
          supports_tools: false,
          supports_parallel: false,
          latency_ms: 290,
          http_status: 503,
          message: 'HTTP 503: upstream model not found',
        });
      }
      return json({
        model: modelId,
        status: 'ok',
        supports_tools: true,
        supports_parallel: true,
        latency_ms: 300,
        http_status: 200,
        message: 'Parallel tools OK (300ms): echo_a, echo_b',
      });
    }
    if (url.pathname === '/api/models') {
      if (modelsResponseDelayMs > 0) {
        let aborted = false;
        req.on('close', () => {
          if (!res.writableEnded) aborted = true;
        });
        await new Promise((r) => setTimeout(r, modelsResponseDelayMs));
        if (aborted || res.writableEnded) return;
      }
      const baseModels = [
        { id: 'ag/gemini-4-hydrogen', name: 'gemini-4-hydrogen', provider: 'ag', tag: 'Fast', is_default: currentSettings.default_model === 'ag/gemini-4-hydrogen' },
        { id: 'ag/gemini-4-hydrogen-high', name: 'gemini-4-hydrogen-high', provider: 'ag', tag: 'High', is_default: currentSettings.default_model === 'ag/gemini-4-hydrogen-high' },
        { id: 'ag/gemini-4-hydrogen-medium', name: 'gemini-4-hydrogen-medium', provider: 'ag', tag: 'Medium', is_default: currentSettings.default_model === 'ag/gemini-4-hydrogen-medium' },
        { id: 'ag/gemini-4-hydrogen-low', name: 'gemini-4-hydrogen-low', provider: 'ag', tag: 'Fast', is_default: currentSettings.default_model === 'ag/gemini-4-hydrogen-low' },
        { id: 'ag/gemini-3.8-flash', name: 'gemini-3.8-flash', provider: 'ag', tag: 'Fast', is_default: currentSettings.default_model === 'ag/gemini-3.8-flash' },
      ];
      const extraModels = useExpandedModels
        ? Array.from({ length: 10 }, (_, idx) => ({
            id: `openrouter/extra-model-${idx + 1}`,
            name: `extra-model-${idx + 1}`,
            provider: 'openrouter',
            tag: idx % 3 === 0 ? 'High' : idx % 3 === 1 ? 'Medium' : 'Fast',
            is_default: false,
          }))
        : [];
      const models = routerOnline ? [...baseModels, ...extraModels] : [];
      return json({
        data: models,
        active_model: currentSettings.default_model,
        roles: {},
        total: models.length,
        router_online: routerOnline,
      });
    }
    if (url.pathname === '/api/roles') {
      if (req.method === 'POST') {
        const body = await readJsonBody(req);
        mockAgents = mockAgents.map((a) =>
          a.name === body.role || a.id === body.role
            ? makeAgentBundle({ ...a, llm: { ...a.llm, model: body.model_name || '' } }, a.prompt_md)
            : a
        );
        return json({ status: 'success', role: body.role, model: body.model_name || '' });
      }
      const rolesMap = {};
      for (const a of mockAgents) {
        rolesMap[a.name] = a.llm?.model || '';
      }
      return json(rolesMap);
    }
    if (url.pathname === '/api/agents' && req.method === 'GET') {
      return json({
        data: mockAgents,
        allowed_placeholders: ALLOWED_PLACEHOLDERS,
      });
    }
    if (url.pathname === '/api/agents/validate' && req.method === 'POST') {
      const body = await readJsonBody(req);
      recorded.agentValidations.push(body);
      const { issues, normalizedConfig } = validateMockCandidate(body);
      if (issues.length > 0) {
        return json({ valid: false, detail: `Validation failed with ${issues.length} issue(s).`, issues }, 422);
      }
      return json({ valid: true, issues: [], config: normalizedConfig });
    }
    if (url.pathname === '/api/agents/reset' && req.method === 'POST') {
      recorded.agentResets += 1;
      const customAgents = mockAgents.filter((a) => !a.is_builtin);
      mockAgents = [...createInitialMockAgents(), ...customAgents];
      return json({ status: 'success', data: mockAgents });
    }
    if (url.pathname === '/api/agents' && req.method === 'POST') {
      const body = await readJsonBody(req);
      const { issues, normalizedConfig, promptMd } = validateMockCandidate(body);
      if (issues.length > 0) {
        return json({ valid: false, detail: `Validation failed with ${issues.length} issue(s).`, issues }, 422);
      }
      if (mockAgents.some((a) => a.id === normalizedConfig.id)) {
        return json({ detail: `Agent '${normalizedConfig.id}' already exists.` }, 409);
      }
      const saved = makeAgentBundle({ ...normalizedConfig, is_builtin: false }, promptMd);
      mockAgents = [...mockAgents, saved];
      recorded.agentCreates.push(saved);
      return json({ status: 'success', data: saved });
    }
    if (url.pathname.match(/^\/api\/agents\/[^/]+\/files$/) && req.method === 'GET') {
      const aid = decodeURIComponent(url.pathname.split('/')[3]);
      const found = mockAgents.find((a) => a.id === aid);
      if (!found) return json({ detail: `Agent '${aid}' not found.` }, 404);
      const cfgOnly = {
        id: found.id,
        name: found.name,
        execution_mode: found.execution_mode,
        llm: found.llm,
        capabilities: found.capabilities,
      };
      return json({
        id: found.id,
        config_path: `agents/${found.id}/config.json`,
        prompt_path: `agents/${found.id}/prompt.md`,
        config_json: JSON.stringify(cfgOnly, null, 2),
        prompt_md: found.prompt_md,
      });
    }
    if (url.pathname.match(/^\/api\/agents\/[^/]+$/) && req.method === 'PUT') {
      const aid = decodeURIComponent(url.pathname.split('/')[3]);
      const existing = mockAgents.find((a) => a.id === aid);
      if (!existing) return json({ detail: `Agent '${aid}' not found.` }, 404);
      const body = await readJsonBody(req);
      if (!body.config && Object.keys(body).length === 1 && 'enabled' in body) {
        const updated = { ...existing, enabled: Boolean(body.enabled) };
        mockAgents = mockAgents.map((a) => (a.id === aid ? updated : a));
        recorded.agentUpdates.push(updated);
        return json({ status: 'success', data: updated });
      }
      const { issues, normalizedConfig, promptMd } = validateMockCandidate(body, aid);
      if (issues.length > 0) {
        return json({ valid: false, detail: `Validation failed with ${issues.length} issue(s).`, issues }, 422);
      }
      const saved = makeAgentBundle({ ...normalizedConfig, is_builtin: existing.is_builtin }, promptMd);
      mockAgents = mockAgents.map((a) => (a.id === aid ? saved : a));
      recorded.agentUpdates.push(saved);
      return json({ status: 'success', data: saved });
    }
    if (url.pathname.match(/^\/api\/agents\/[^/]+$/) && req.method === 'DELETE') {
      const aid = decodeURIComponent(url.pathname.split('/')[3]);
      const existing = mockAgents.find((a) => a.id === aid);
      if (!existing) return json({ detail: `Agent '${aid}' not found.` }, 404);
      if (existing.is_builtin) {
        return json(
          {
            valid: false,
            detail: `Built-in agent '${aid}' cannot be deleted.`,
            issues: [{ code: 'BUILTIN_PROTECTED', field: 'id', agent_id: aid, message: `Built-in agent '${aid}' cannot be deleted.` }],
          },
          422
        );
      }
      const refs = mockAgents.filter((a) => a.id !== aid && (a.capabilities?.allowed_subagents || []).includes(aid)).map((a) => a.id);
      if (refs.length > 0) {
        return json(
          {
            valid: false,
            detail: `Cannot delete '${aid}': still referenced by ${refs.join(', ')}.`,
            issues: [{ code: 'SUBAGENT_DEPENDENCY', field: 'capabilities.allowed_subagents', agent_id: aid, message: `Still referenced by: ${refs.join(', ')}.` }],
          },
          422
        );
      }
      mockAgents = mockAgents.filter((a) => a.id !== aid);
      recorded.agentDeletes.push(aid);
      return json({ status: 'success', id: aid });
    }
    if (url.pathname === '/api/tools') {
      return json({ data: MOCK_TOOLS });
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
      if (triggerServerCancel) {
        const fn = triggerServerCancel;
        triggerServerCancel = null;
        fn();
      }
      return json({ status: 'cancelled', cancelled: true, thread_id: body.thread_id });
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

      // Scenario 12: Status-only analyzing phase before structured events arrive
      if (msg.includes('analyzing status check')) {
        res.write(sse({ type: 'status', text: 'Lead Agent analyzing request...' }));
        if (analyzingStreamStarted) analyzingStreamStarted();
        await new Promise((resolve) => {
          releaseAnalyzingStream = resolve;
        });
        res.write(sse({ type: 'content', delta: 'Analysis finished cleanly.' }));
        res.write(
          sse({
            type: 'done',
            reply: 'Analysis finished cleanly.',
            trace: null,
            thinking: '',
            duration: 0.5,
            tokens: { input: 15, output: 10, total: 25 },
            plan: [],
            artifacts: [],
            sources: [],
          })
        );
        res.end();
        return;
      }

      // Scenario 13a: Markdown external link + unsafe scheme sanitization
      if (msg.includes('external links check')) {
        const reply =
          'Read [OWASP Guide](https://owasp.org), email [Security](mailto:sec@example.org), and ignore [UnsafeJS](javascript:alert(1)) or [UnsafeData](data:text/html,<h1>x</h1>).';
        res.write(sse({ type: 'content', delta: reply }));
        res.write(
          sse({
            type: 'done',
            reply,
            trace: null,
            thinking: '',
            duration: 0.3,
            tokens: { input: 20, output: 18, total: 38 },
            plan: [],
            artifacts: [],
            sources: [],
          })
        );
        res.end();
        return;
      }

      // Scenario 13b: Long liveStatus + 3 parallel subagents finishing with budget_reached
      if (msg.includes('budget limit long status check')) {
        const longBanner =
          'Lead Agent coordinating 3 parallel deep-audit subagents across authentication, routing, and persistence layers...';
        res.write(sse({ type: 'status', text: longBanner }));
        res.write(
          sse({
            type: 'subagent_start',
            subagent_id: 'sub_b1',
            role: 'CodebaseExplorer',
            objective: 'Inspect authentication and routing modules across backend',
            budget: 5,
            model: 'ag/gemini-4-hydrogen-low',
          })
        );
        res.write(
          sse({
            type: 'subagent_start',
            subagent_id: 'sub_b2',
            role: 'CodeReviewer',
            objective: 'Review middleware guards and error boundaries',
            budget: 5,
            model: 'ag/gemini-4-hydrogen-low',
          })
        );
        res.write(
          sse({
            type: 'subagent_start',
            subagent_id: 'sub_b3',
            role: 'Researcher',
            objective: 'Verify external framework recommendations',
            budget: 5,
            model: 'ag/gemini-4-hydrogen-low',
          })
        );
        res.write(
          sse({
            type: 'subagent_tool',
            subagent_id: 'sub_b1',
            role: 'CodebaseExplorer',
            tool: 'grep_search',
            tool_call_id: 'tc_b1',
            status: 'completed',
            tools_used: 5,
            budget: 5,
          })
        );
        res.write(sse({ type: 'status', text: longBanner }));
        if (budgetStreamStarted) budgetStreamStarted();
        await new Promise((resolve) => {
          releaseBudgetStream = resolve;
        });

        for (const [sid, role] of [
          ['sub_b1', 'CodebaseExplorer'],
          ['sub_b2', 'CodeReviewer'],
          ['sub_b3', 'Researcher'],
        ]) {
          res.write(
            sse({
              type: 'subagent_done',
              subagent_id: sid,
              role,
              status: 'budget_reached',
              tools_used: 5,
              budget: 5,
              tokens: { input: 120, output: 60, total: 180 },
            })
          );
        }
        const budgetTrace = {
          plan: [],
          lead_thoughts: [],
          subagents: [
            { subagent_id: 'sub_b1', role: 'CodebaseExplorer', model: 'ag/gemini-4-hydrogen-low', objective: 'Inspect auth', status: 'budget_reached', budget: 5, tools_used: 5, tools: [] },
            { subagent_id: 'sub_b2', role: 'CodeReviewer', model: 'ag/gemini-4-hydrogen-low', objective: 'Review guards', status: 'budget_reached', budget: 5, tools_used: 5, tools: [] },
            { subagent_id: 'sub_b3', role: 'Researcher', model: 'ag/gemini-4-hydrogen-low', objective: 'Verify recs', status: 'budget_reached', budget: 5, tools_used: 5, tools: [] },
          ],
          verifier: null,
        };
        res.write(sse({ type: 'content', delta: 'Budget audit synthesized cleanly.' }));
        res.write(
          sse({
            type: 'done',
            reply: 'Budget audit synthesized cleanly.',
            trace: budgetTrace,
            thinking: '',
            duration: 2.1,
            tokens: { input: 360, output: 180, total: 540 },
            plan: [],
            artifacts: [],
            sources: [],
          })
        );
        res.end();
        return;
      }

      // Scenario 14a: Stalled slow model streaming raw monologue after completed subagent (client abort path)
      if (msg.includes('stalled monologue stop check')) {
        res.write(
          sse({
            type: 'subagent_start',
            subagent_id: 'sub_s1',
            role: 'CodebaseExplorer',
            objective: 'Inspect auth routes',
            budget: 8,
            model: 'ag/gemini-4-hydrogen-low',
          })
        );
        res.write(
          sse({
            type: 'subagent_done',
            subagent_id: 'sub_s1',
            role: 'CodebaseExplorer',
            status: 'completed',
            tools_used: 2,
            budget: 8,
            tokens: { input: 500, output: 140, total: 640 },
          })
        );
        res.write(
          sse({
            type: 'content',
            delta: 'INTERNAL_MONOLOGUE_WAIT_CHECKING_FILES: maybe I should inspect another route before answering...',
          })
        );
        if (stalledCancelStreamStarted) stalledCancelStreamStarted();
        const keepAlive = setInterval(() => {
          if (!res.writableEnded) res.write(': keepalive\n\n');
        }, 500);
        req.on('close', () => {
          clearInterval(keepAlive);
          if (!res.writableEnded) res.end();
        });
        return;
      }

      // Scenario 14b: Responsive BE Step 2 cancel contract (`cancelled: true` + combined tokens on /api/chat/stop)
      if (msg.includes('server cancel tokens check')) {
        res.write(
          sse({
            type: 'subagent_start',
            subagent_id: 'sub_c1',
            role: 'Researcher',
            objective: 'Check API docs',
            budget: 8,
            model: 'ag/gemini-4-hydrogen-low',
          })
        );
        res.write(
          sse({
            type: 'subagent_done',
            subagent_id: 'sub_c1',
            role: 'Researcher',
            status: 'completed',
            tools_used: 1,
            budget: 8,
            tokens: { input: 700, output: 200, total: 900 },
          })
        );
        res.write(sse({ type: 'content', delta: 'PARTIAL_STREAM_DRAFT_BEFORE_SERVER_CANCEL' }));
        const cancelPromise = new Promise((resolve) => {
          triggerServerCancel = resolve;
        });
        if (serverCancelStreamStarted) serverCancelStreamStarted();
        await cancelPromise;
        if (!res.writableEnded) {
          res.write(sse({ type: 'cancelled', event: 'cancelled', node: 'stream' }));
          res.write(
            sse({
              type: 'done',
              cancelled: true,
              reply: 'Execution cancelled by user.',
              trace: {
                plan: [],
                lead_thoughts: [{ id: 'lt_c1', content: 'Delegating doc lookup.' }],
                subagents: [
                  {
                    subagent_id: 'sub_c1',
                    role: 'Researcher',
                    model: 'ag/gemini-4-hydrogen-low',
                    objective: 'Check API docs',
                    status: 'completed',
                    budget: 8,
                    tools_used: 1,
                    tools: [],
                    tokens: { input: 700, output: 200, total: 900 },
                  },
                ],
                verifier: null,
              },
              thinking: '⚡ **Thinking · LeadAgent**: Delegating doc lookup.',
              duration: 1.7,
              tokens: { input: 1020, output: 175, total: 1195 },
              plan: [],
              artifacts: [],
              sources: [],
            })
          );
          res.end();
        }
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

function listenWithFallback(server, preferredPort) {
  return new Promise((resolve, reject) => {
    const onError = (err) => {
      if (err && err.code === 'EADDRINUSE' && preferredPort !== 0) {
        server.removeListener('error', onError);
        server.listen(0, '127.0.0.1', () => {
          resolve(server.address().port);
        });
        return;
      }
      reject(err);
    };
    server.once('error', onError);
    server.listen(preferredPort, '127.0.0.1', () => {
      server.removeListener('error', onError);
      resolve(server.address().port);
    });
  });
}

async function main() {
  const backend = createMockBackend();
  const actualApiPort = await listenWithFallback(backend, API_PORT);

  const viteProc = spawn(process.execPath, ['node_modules/vite/bin/vite.js', 'preview', '--port', String(WEB_PORT), '--strictPort', '--host', '127.0.0.1'], {
    cwd: process.cwd(),
    stdio: 'pipe',
  });

  let browser;
  const pageErrors = [];
  const consoleErrors = [];
  let allowExpectedStreamErrorLog = false;
  let allowExpected422Log = false;

  try {
    await waitForHttp(`http://127.0.0.1:${WEB_PORT}/`);
    browser = await chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });

    if (actualApiPort !== API_PORT) {
      await page.addInitScript((mockPort) => {
        const origFetch = window.fetch.bind(window);
        window.fetch = (input, init) => {
          if (typeof input === 'string' && input.startsWith('http://localhost:8000/')) {
            return origFetch(input.replace('http://localhost:8000/', `http://127.0.0.1:${mockPort}/`), init);
          }
          if (input instanceof Request && input.url.startsWith('http://localhost:8000/')) {
            return origFetch(new Request(input.url.replace('http://localhost:8000/', `http://127.0.0.1:${mockPort}/`), input), init);
          }
          return origFetch(input, init);
        };
      }, actualApiPort);
    }

    page.on('pageerror', (err) => pageErrors.push(err.message));
    page.on('console', (msg) => {
      if (msg.type() === 'error') {
        const txt = msg.text();
        if (allowExpectedStreamErrorLog && txt.includes('Streaming request failed:')) return;
        if (allowExpected422Log && txt.includes('status of 422 (Unprocessable Entity)')) return;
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
    assert.ok((await page.locator('[data-testid="router-status-badge"]').textContent()).includes('5 Models'), 'Online router badge must show live model count');
    console.log('PASS [1/15]: Direct fast-path renders without fake ThinkingBlock and sends lead_model');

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

    // Check Fleet Graph renders live parallel subagents top-down with unclipped Lead summary and zero mock buttons
    await page.getByRole('button', { name: /Fleet Graph/i }).click();
    await page.waitForSelector('[data-testid="graph-lead-node"]');
    await page.waitForSelector('[data-testid="graph-subagent-node-sub_1"]');
    await page.waitForSelector('[data-testid="graph-subagent-node-sub_2"]');
    assert.equal(await page.locator('button:has-text("p2p vector")').count(), 0, 'p2p vector mock button must be removed');
    assert.equal(await page.locator('button:has-text("test approval")').count(), 0, 'test approval mock button must be removed');
    const liveBadgeText = await page.locator('[data-testid="fleet-graph-status-badge"]').textContent();
    assert.ok(liveBadgeText.includes('2 Live Subagents'), `Expected '2 Live Subagents' while running, got: ${liveBadgeText}`);

    const liveGeom = await page.evaluate(() => {
      const lead = document.querySelector('[data-testid="graph-lead-node"]')?.getBoundingClientRect();
      const s1 = document.querySelector('[data-testid="graph-subagent-node-sub_1"]')?.getBoundingClientRect();
      const s2 = document.querySelector('[data-testid="graph-subagent-node-sub_2"]')?.getBoundingClientRect();
      const summary = document.querySelector('[data-testid="graph-lead-summary"]');
      return {
        lead,
        s1,
        s2,
        summaryClipped: summary ? summary.scrollWidth > summary.clientWidth + 2 || summary.scrollHeight > summary.clientHeight + 2 : true,
      };
    });
    assert.ok(liveGeom.lead && liveGeom.s1 && liveGeom.s2, 'Live lead and subagent nodes must have bounding boxes');
    assert.ok(liveGeom.lead.bottom <= liveGeom.s1.top + 2 && liveGeom.lead.bottom <= liveGeom.s2.top + 2, 'Live Fleet Graph must be oriented top-down (Lead above Subagents)');
    assert.ok(liveGeom.s1.right + 16 <= liveGeom.s2.left || liveGeom.s2.right + 16 <= liveGeom.s1.left, 'Live subagent nodes must not overlap horizontally');
    assert.equal(liveGeom.summaryClipped, false, 'Lead Orchestrator summary text must not clip during execution');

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

    // Verify post-run Fleet Graph header badge changes from Live Subagent(s) to Completed Subagents when running === 0
    await page.getByRole('button', { name: /Fleet Graph/i }).click();
    const postRunBadgeText = await page.locator('[data-testid="fleet-graph-status-badge"]').textContent();
    assert.ok(
      postRunBadgeText.includes('2 Completed Subagents') && !postRunBadgeText.includes('Live Subagent'),
      `Expected post-run badge to read '2 Completed Subagents', got: ${postRunBadgeText}`
    );
    await page.getByRole('button', { name: /Task Stream/i }).click();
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
    console.log('PASS [2/15]: Parallel lanes, Constellation Graph live nodes/popover, collapsed ThinkingBlock, Telemetry & Artifact Preview modal');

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
    console.log('PASS [3/15]: Session reload restores ThinkingBlock from /history, preserves code <think>, avoids <pre>-in-<p>, and filters system bubbles');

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
    console.log('PASS [4/15]: Settings v2 fields, masked secret preservation, and show_thinking=false hides ThinkingBlock');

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
    assert.equal(await page.locator('[data-testid="stopped-by-user-badge"]').count(), 1, 'Stopped turn must display muted Stopped by user badge');
    assert.equal(await page.locator('text=Stream failed:').count(), 0, 'Abort must not trigger red error banner');

    // Verify clicking New Orchestration while a request hangs aborts cleanly and unlocks textarea
    await page.fill('textarea', 'Start long running task 2');
    await page.click('[data-testid="send-button"]');
    await page.waitForSelector('[data-testid="stop-button"]');
    await page.getByRole('button', { name: /New Orchestration/i }).click();
    await page.waitForSelector('[data-testid="send-button"]');
    assert.equal(await page.locator('textarea').isDisabled(), false, 'New Orchestration must unlock textarea immediately');
    assert.equal(await page.locator('text=Execution stopped by user.').count(), 0, 'Aborted prior run must not bleed into new chat');
    assert.equal(await page.locator('[data-testid="stopped-by-user-badge"]').count(), 0, 'Aborted prior run badge must not bleed into new chat');
    console.log('PASS [5/15]: Stop button and New Orchestration abort cleanly, post /api/chat/stop, unlock textarea, and hide ThinkingIndicator');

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
    await page.waitForSelector('[data-testid="agent-workplace-modal"]');
    await page.keyboard.press('Escape');
    await page.waitForSelector('[data-testid="agent-workplace-modal"]', { state: 'detached' });
    console.log('PASS [6/15]: [2] Yes, dont ask again sends always_allow+scope to /api/chat/resume, and Workplace Modal exposes v2 tools');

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
    console.log('PASS [7/15]: Offline router badge switches to Offline immediately and SSE error renders clickable Retry button');

    // --- Scenario 8: Step 6 Hybrid Agent Editor, Hierarchy Graph, Nullable Temp, Validation (Placeholder + Cycle), Raw Files, Delete Guard & Reset Built-ins ---
    await page.getByRole('button', { name: /Edit Roster/i }).click();
    await page.waitForSelector('[data-testid="agent-workplace-modal"]');

    // Verify hierarchical topology renders LeadOrchestrator, Workers, and CitationVerifier cleanly without overlap, truncation, or worker-crossing verification edge
    await page.waitForSelector('[data-testid="graph-agent-node-lead_orchestrator"]');
    await page.waitForSelector('[data-testid="graph-agent-node-researcher"]');
    await page.waitForSelector('[data-testid="graph-agent-node-citation_verifier"]');

    const hierarchyAudit = await page.evaluate(() => {
      const container = document.querySelector('[data-testid="agent-workplace-graph"]')?.getBoundingClientRect();
      const nodeEls = Array.from(document.querySelectorAll('[data-testid^="graph-agent-node-"]'));
      const boxes = nodeEls.map((el) => ({
        id: el.getAttribute('data-testid').replace('graph-agent-node-', ''),
        rect: el.getBoundingClientRect(),
      }));
      const overlaps = [];
      for (let i = 0; i < boxes.length; i++) {
        for (let j = i + 1; j < boxes.length; j++) {
          const a = boxes[i].rect;
          const b = boxes[j].rect;
          const horizOverlap = a.right > b.left + 1 && b.right > a.left + 1;
          const vertOverlap = a.bottom > b.top + 1 && b.bottom > a.top + 1;
          if (horizOverlap && vertOverlap) {
            overlaps.push(`${boxes[i].id} <-> ${boxes[j].id}`);
          }
        }
      }
      const clippedNodes = container
        ? boxes
            .filter((b) => b.rect.left < container.left - 1 || b.rect.right > container.right + 1)
            .map((b) => b.id)
        : ['missing-container'];
      const checkNames = ['lead_orchestrator', 'citation_verifier', 'codebase_explorer'];
      const truncatedNames = checkNames.filter((id) => {
        const el = document.querySelector(`[data-testid="graph-agent-name-${id}"]`);
        return !el || el.scrollWidth > el.clientWidth + 1;
      });
      const workerIds = ['researcher', 'codebase_explorer', 'coder', 'code_reviewer'];
      const workerBoxes = boxes.filter((b) => workerIds.includes(b.id)).sort((a, b) => a.rect.left - b.rect.left);
      const minWorkerGap = workerBoxes.reduce((minG, cur, idx) => {
        if (idx === 0) return minG;
        return Math.min(minG, cur.rect.left - workerBoxes[idx - 1].rect.right);
      }, Infinity);
      const verifyEdgeRect = document.querySelector('[data-edge-kind="verification"] path')?.getBoundingClientRect();
      const minWorkerTop = Math.min(...workerBoxes.map((b) => b.rect.top));
      return {
        overlaps,
        clippedNodes,
        truncatedNames,
        minWorkerGap,
        verifyEdgeAboveWorkers: Boolean(verifyEdgeRect && verifyEdgeRect.bottom < minWorkerTop),
      };
    });
    assert.deepEqual(hierarchyAudit.overlaps, [], `Hierarchy nodes overlapped: ${hierarchyAudit.overlaps.join(', ')}`);
    assert.deepEqual(hierarchyAudit.clippedNodes, [], `Hierarchy nodes clipped horizontally: ${hierarchyAudit.clippedNodes.join(', ')}`);
    assert.deepEqual(hierarchyAudit.truncatedNames, [], `Hierarchy node names truncated: ${hierarchyAudit.truncatedNames.join(', ')}`);
    assert.ok(hierarchyAudit.minWorkerGap >= 20, `Worker horizontal gap too small: ${hierarchyAudit.minWorkerGap}px`);
    assert.equal(hierarchyAudit.verifyEdgeAboveWorkers, true, 'Dashed LeadAgent -> Verifier edge must route cleanly above worker cards');

    // Verify Roster subtitle uses styled <code> tags with zero literal backticks
    const rosterSubtitleText = await page.locator('[data-testid="roster-subtitle"]').textContent();
    assert.ok(!rosterSubtitleText.includes('`'), `Roster subtitle must not contain literal backticks, got: ${rosterSubtitleText}`);
    assert.ok(
      (await page.locator('[data-testid="roster-subtitle"] code').count()) >= 2,
      'Roster subtitle must render config.json and prompt.md inside <code> elements'
    );

    // Create a new custom sub-supervisor — verify zero premature validation & collapsed Advanced Settings by default
    const validationsBeforeOpen = recorded.agentValidations.length;
    await page.click('[data-testid="new-agent-button"]');
    await page.waitForSelector('[data-testid="agent-editor-drawer"]');
    await page.waitForTimeout(450);
    assert.equal(
      recorded.agentValidations.length,
      validationsBeforeOpen,
      'Opening blank New Specialist form must NOT auto-fire POST /api/agents/validate'
    );
    assert.equal(
      await page.locator('[data-testid="agent-validation-banner"]').count(),
      0,
      'Blank New Specialist form must NOT display premature [EMPTY_PROMPT] banner'
    );
    assert.equal(
      await page.locator('[data-testid="advanced-settings-accordion"]').evaluate((el) => el.open),
      false,
      'Advanced Settings accordion must be collapsed by default'
    );
    // Verify high-contrast ON switch fill on Enabled toggle (Tailwind v4 outputs oklch for bg-emerald-600)
    const enabledTrackBg = await page.locator('[data-testid="agent-enabled-toggle"] [data-checked="true"]').evaluate((el) => window.getComputedStyle(el).backgroundColor);
    assert.ok(
      enabledTrackBg === 'rgb(5, 150, 105)' || enabledTrackBg.startsWith('oklch(0.596'),
      `Active boolean switch must use high-contrast emerald fill, got: ${enabledTrackBg}`
    );

    // Fill Display Name before typing prompt -> STILL must not flash premature [EMPTY_PROMPT]
    await page.fill('#agent-name', 'SubLead');
    assert.equal(await page.locator('#agent-id').inputValue(), 'sub_lead', 'Bundle ID must auto-slugify from Display Name');
    await page.waitForTimeout(420);
    assert.equal(
      await page.locator('[data-testid="agent-validation-banner"]').count(),
      0,
      'Typing Display Name before reaching prompt.md must not flash premature [EMPTY_PROMPT]'
    );
    // Worker mode must NOT display Delegation Targets section
    assert.equal(await page.locator('[data-testid="delegation-targets-section"]').count(), 0, 'Worker mode must hide Delegation Targets');

    // Expand Advanced Settings -> verify nullable temperature toggle & switch mode to supervisor
    await page.click('[data-testid="advanced-settings-toggle"]');
    assert.equal(
      await page.locator('[data-testid="advanced-settings-accordion"]').evaluate((el) => el.open),
      true,
      'Clicking Advanced Settings toggle must expand accordion'
    );
    const tempNullToggle = page.locator('[data-testid="temperature-null-toggle"]');
    assert.equal(await tempNullToggle.isChecked(), true, 'New agent must default to nullable temperature (null)');
    assert.equal(await page.locator('[data-testid="temperature-override-input"]').count(), 0);
    await tempNullToggle.uncheck();
    await page.waitForSelector('[data-testid="temperature-override-input"]');
    await tempNullToggle.check();
    assert.equal(await page.locator('[data-testid="temperature-override-input"]').count(), 0);

    await page.click('[data-testid="execution-mode-supervisor"]');
    await page.waitForSelector('[data-testid="delegation-targets-section"]');
    assert.equal(
      await page.locator('[data-testid="subagent-option-citation_verifier"]').count(),
      0,
      'Verifier (post_processor) must be excluded from supervisor allowed_subagents'
    );
    const termCardText = await page.locator('[data-testid="tool-card-run_terminal_command"]').textContent();
    assert.ok(termCardText.includes('execution') && termCardText.includes('Locked for supervisor'), 'Supervisor must lock execution tools when direct execution is disabled');

    // Verify validation error on an Advanced field auto-expands Advanced Settings when collapsed
    allowExpected422Log = true;
    await page.fill('#guard-max-steps', '999');
    await page.click('[data-testid="advanced-settings-toggle"]');
    assert.equal(
      await page.locator('[data-testid="advanced-settings-accordion"]').evaluate((el) => el.open),
      false,
      'Advanced Settings must collapse cleanly before testing error auto-expand'
    );
    await page.locator('[data-testid="placeholder-chips"] button:has-text("{{workspace_name}}")').click();
    const promptArea = page.locator('[data-testid="agent-prompt-textarea"]');
    const currentPrompt = await promptArea.inputValue();
    assert.ok(currentPrompt.includes('{{workspace_name}}'), 'Clicking placeholder chip must insert {{workspace_name}}');
    await page.click('[data-testid="validate-agent-button"]');
    await page.waitForSelector('[data-testid="agent-validation-banner"]');
    assert.ok(
      (await page.locator('[data-testid="agent-validation-banner"]').textContent()).includes('INVALID_GUARDRAILS'),
      'Out-of-range guardrails.max_steps must surface INVALID_GUARDRAILS'
    );
    assert.equal(
      await page.locator('[data-testid="advanced-settings-accordion"]').evaluate((el) => el.open),
      true,
      'Validation error on an Advanced field must auto-expand Advanced Settings'
    );
    await page.waitForSelector('[data-testid="advanced-error-badge"]');
    await page.fill('#guard-max-steps', '12');

    // Inject invalid placeholder -> verify /api/agents/validate 422 display
    await promptArea.fill('Delegate cleanly in {{workspace_name}} using {{bad_placeholder}}.');
    await page.click('[data-testid="validate-agent-button"]');
    await page.waitForSelector('[data-testid="agent-validation-banner"]');
    assert.ok(
      (await page.locator('[data-testid="agent-validation-banner"]').textContent()).includes('INVALID_PLACEHOLDER'),
      'Validation banner must surface INVALID_PLACEHOLDER from /api/agents/validate'
    );
    allowExpected422Log = false;

    // Fix prompt, assign worker `researcher`, and save cleanly with temperature: null
    await promptArea.fill('Delegate cleanly in {{workspace_name}}.');
    await page.click('[data-testid="subagent-option-researcher"]');
    await page.click('[data-testid="save-agent-button"]');
    await page.waitForSelector('[data-testid="agent-workplace-modal"]');
    assert.equal(recorded.agentCreates.length, 1, 'New custom agent must POST to /api/agents');
    assert.equal(recorded.agentCreates[0].llm.temperature, null, 'Saved custom agent must preserve temperature: null');
    await page.waitForSelector('[data-testid="graph-agent-node-sub_lead"]');

    // Wire lead_orchestrator -> sub_lead, then attempt sub_lead -> lead_orchestrator to trigger DELEGATION_CYCLE 422
    await page.click('[data-testid="edit-agent-lead_orchestrator"]');
    await page.waitForSelector('[data-testid="agent-editor-drawer"]');
    assert.equal(
      await page.locator('[data-testid="subagent-option-citation_verifier"]').count(),
      0,
      'LeadAgent delegation targets must also exclude Verifier (post_processor)'
    );
    await page.click('[data-testid="subagent-option-sub_lead"]');
    await page.click('[data-testid="save-agent-button"]');
    await page.waitForSelector('[data-testid="agent-workplace-modal"]');

    await page.click('[data-testid="edit-agent-sub_lead"]');
    await page.waitForSelector('[data-testid="agent-editor-drawer"]');
    allowExpected422Log = true;
    await page.click('[data-testid="subagent-option-lead_orchestrator"]');
    await page.click('[data-testid="validate-agent-button"]');
    await page.waitForSelector('[data-testid="agent-validation-banner"]');
    assert.ok(
      (await page.locator('[data-testid="agent-validation-banner"]').textContent()).includes('DELEGATION_CYCLE'),
      'Circular subagent link must display DELEGATION_CYCLE error'
    );
    allowExpected422Log = false;
    // Uncheck cycle target, open Advanced Settings -> inspect Raw Files, test delete dependency block
    await page.click('[data-testid="subagent-option-lead_orchestrator"]');
    await page.click('[data-testid="advanced-settings-toggle"]');
    await page.click('[data-testid="toggle-raw-files-button"]');
    await page.waitForSelector('[data-testid="raw-config-json"]');
    assert.ok((await page.locator('[data-testid="raw-config-json"]').textContent()).includes('"sub_lead"'));
    await page.click('[data-testid="toggle-raw-files-button"]');

    // Attempt delete while lead_orchestrator references sub_lead -> must show SUBAGENT_DEPENDENCY
    allowExpected422Log = true;
    await page.click('[data-testid="delete-agent-button"]');
    await page.click('[data-testid="confirm-delete-agent-button"]');
    await page.locator('[data-testid="agent-validation-banner"]', { hasText: 'SUBAGENT_DEPENDENCY' }).waitFor();
    allowExpected422Log = false;

    // Close drawer, test non-destructive Reset Built-ins (restores lead_orchestrator while keeping sub_lead), then delete sub_lead
    await page.keyboard.press('Escape');
    await page.waitForSelector('[data-testid="agent-workplace-modal"]');
    await page.click('[data-testid="reset-builtins-button"]');
    await page.waitForSelector('[data-testid="reset-builtins-confirm"]');
    assert.ok(
      (await page.locator('[data-testid="reset-builtins-confirm"]').textContent()).includes('Custom agents will be preserved'),
      'Reset Built-ins confirmation must clearly state custom agents are preserved'
    );
    await page.click('[data-testid="confirm-reset-builtins-button"]');
    await page.waitForSelector('[data-testid="roster-card-sub_lead"]');
    assert.equal(recorded.agentResets, 1);

    // Now delete unreferenced custom agent sub_lead
    await page.click('[data-testid="edit-agent-sub_lead"]');
    await page.click('[data-testid="delete-agent-button"]');
    await page.click('[data-testid="confirm-delete-agent-button"]');
    await page.waitForSelector('[data-testid="agent-workplace-modal"]');
    assert.equal(await page.locator('[data-testid="roster-card-sub_lead"]').count(), 0);
    assert.deepEqual(recorded.agentDeletes, ['sub_lead']);
    await page.keyboard.press('Escape');
    await page.waitForSelector('[data-testid="agent-workplace-modal"]', { state: 'detached' });
    console.log('PASS [8/15]: Hybrid editor create/validate (placeholder + cycle)/nullable temp/raw files/dependency delete guard/non-destructive reset + hierarchy graph');

    // --- Scenario 9: SettingsModal Unified Role Assignments (LeadAgent + Verifier + Workers) & Nullable Temperature Note ---
    await page.locator('button[title="Settings"], button:has-text("Settings")').first().click();
    await page.waitForSelector('[data-testid="settings-modal"]');
    await page.waitForSelector('[data-testid="unified-role-assignments"]');
    await page.waitForSelector('[data-testid="role-assignment-LeadAgent"]');
    await page.waitForSelector('[data-testid="role-assignment-Verifier"]');
    await page.waitForSelector('[data-testid="role-assignment-Researcher"]');

    await page.getByRole('button', { name: /Defaults & Models/i }).click();
    await page.waitForSelector('[data-testid="nullable-temperature-note"]');
    assert.ok(
      (await page.locator('[data-testid="nullable-temperature-note"]').textContent()).includes('llm.temperature'),
      'Defaults & Models tab must display nullable temperature note'
    );
    const settingsNullTemp = page.locator('[data-testid="settings-temperature-null-toggle"]');
    if (!(await settingsNullTemp.isChecked())) {
      await settingsNullTemp.check();
    }
    await page.click('[data-testid="settings-save-button"]');
    await page.waitForSelector('[data-testid="settings-modal"]', { state: 'detached', timeout: 5000 });
    const lastSettingsSave = recorded.settingsSaves[recorded.settingsSaves.length - 1];
    assert.equal(lastSettingsSave.default_temperature, null, 'Nullable temperature toggle in Settings must save default_temperature: null');
    console.log('PASS [9/15]: SettingsModal unified role assignments (LeadAgent + Verifier + Workers) and nullable temperature toggle/note');

    // --- Scenario 10 (UI Step 1): Single Telemetry toggle, solid dark Select popover, 5-worker graph fit-to-view, and <lg drawer Manage modal stacking ---
    // 10a. Single Telemetry toggle in top header only + unclipped Workplace Active on bottom status bar
    assert.equal(await page.locator('[data-testid="telemetry-toggle"]').count(), 1, 'Top header must render exactly one Telemetry toggle');
    assert.equal(
      await page.locator('[data-testid="ambient-status-bar"] button:has-text("Telemetry")').count(),
      0,
      'Bottom ambient status bar must NOT render a duplicate Telemetry button'
    );
    const statusBarCheck = await page.evaluate(() => {
      const bar = document.querySelector('[data-testid="ambient-status-bar"]')?.getBoundingClientRect();
      const label = document.querySelector('[data-testid="workplace-status-label"]')?.getBoundingClientRect();
      return {
        bar,
        label,
        fits: Boolean(bar && label && label.right <= bar.right + 1 && label.width > 50),
      };
    });
    assert.equal(statusBarCheck.fits, true, 'Workplace Active status label must fit unclipped inside bottom status bar');
    await page.click('[data-testid="telemetry-toggle"]');
    await page.waitForSelector('[data-testid="telemetry-panel"]');
    assert.equal(await page.locator('[data-testid="telemetry-toggle"]').getAttribute('aria-pressed'), 'true');
    await page.click('[data-testid="telemetry-toggle"]');
    await page.waitForSelector('[data-testid="telemetry-panel"]', { state: 'detached' });

    // 10b. Restore router online and verify Settings <Select> popover has solid opaque dark background (not transparent)
    await page.locator('button[title="Settings"], button:has-text("Settings")').first().click();
    await page.waitForSelector('[data-testid="settings-modal"]');
    await page.getByRole('button', { name: /Connectivity & Search/i }).click();
    await page.locator('[data-testid="settings-modal"] input[placeholder="http://localhost:20128/v1"]').fill('http://localhost:20128/v1');
    await page.click('[data-testid="settings-save-button"]');
    await page.waitForSelector('[data-testid="settings-modal"]', { state: 'detached', timeout: 5000 });
    await page.waitForFunction(
      () => document.querySelector('[data-testid="router-status-badge"]')?.textContent?.includes('5 Models'),
      { timeout: 5000 }
    );

    await page.locator('button[title="Settings"], button:has-text("Settings")').first().click();
    await page.waitForSelector('[data-testid="settings-modal"]');
    await page.getByRole('button', { name: /Defaults & Models/i }).click();
    await page.getByRole('button', { name: /Default Lead Model/i }).click();
    await page.waitForSelector('[role="listbox"]');
    const popoverStyle = await page.evaluate(() => {
      const listbox = document.querySelector('[role="listbox"]');
      const popover = listbox?.closest('.react-aria-Popover') || listbox?.parentElement;
      if (!popover) return null;
      const cs = window.getComputedStyle(popover);
      const rect = popover.getBoundingClientRect();
      const topEl = document.elementFromPoint(rect.left + rect.width / 2, rect.top + 16);
      return {
        bg: cs.backgroundColor,
        opacity: cs.opacity,
        zIndex: cs.zIndex,
        onTop: Boolean(topEl && popover.contains(topEl)),
      };
    });
    assert.ok(popoverStyle, 'Select popover must mount when Default Lead Model is clicked');
    assert.equal(popoverStyle.bg, 'rgb(27, 31, 42)', `Select popover must use elevated opaque dark surface (#1b1f2a), got: ${popoverStyle.bg}`);
    assert.equal(popoverStyle.opacity, '1', `Select popover must render fully opaque, got: ${popoverStyle.opacity}`);
    assert.equal(popoverStyle.onTop, true, 'Select popover must render on top of SettingsModal');
    await page.keyboard.press('Escape');
    await page.keyboard.press('Escape');
    await page.waitForSelector('[data-testid="settings-modal"]', { state: 'detached' });

    // 10c. Verify 5 workers on Tier 1 fit inside graph container with zero overlap and zero clipping
    await page.getByRole('button', { name: /Edit Roster/i }).click();
    await page.waitForSelector('[data-testid="agent-workplace-modal"]');
    await page.click('[data-testid="new-agent-button"]');
    await page.waitForSelector('[data-testid="agent-editor-drawer"]');
    await page.fill('#agent-name', 'ExtraWorker');
    await page.locator('[data-testid="agent-prompt-textarea"]').fill('Assist inside {{workspace_name}}.');
    await page.click('[data-testid="save-agent-button"]');
    await page.waitForSelector('[data-testid="agent-workplace-modal"]');
    await page.click('[data-testid="edit-agent-lead_orchestrator"]');
    await page.waitForSelector('[data-testid="agent-editor-drawer"]');
    await page.click('[data-testid="subagent-option-extra_worker"]');
    await page.click('[data-testid="save-agent-button"]');
    await page.waitForSelector('[data-testid="agent-workplace-modal"]');
    await page.waitForSelector('[data-testid="graph-agent-node-extra_worker"]');

    const fiveWorkerAudit = await page.evaluate(() => {
      const container = document.querySelector('[data-testid="agent-workplace-graph"]')?.getBoundingClientRect();
      const nodeEls = Array.from(document.querySelectorAll('[data-testid^="graph-agent-node-"]'));
      const boxes = nodeEls.map((el) => ({
        id: el.getAttribute('data-testid').replace('graph-agent-node-', ''),
        rect: el.getBoundingClientRect(),
      }));
      const overlaps = [];
      for (let i = 0; i < boxes.length; i++) {
        for (let j = i + 1; j < boxes.length; j++) {
          const a = boxes[i].rect;
          const b = boxes[j].rect;
          if (a.right > b.left + 1 && b.right > a.left + 1 && a.bottom > b.top + 1 && b.bottom > a.top + 1) {
            overlaps.push(`${boxes[i].id} <-> ${boxes[j].id}`);
          }
        }
      }
      const clipped = container
        ? boxes
            .filter((b) => b.rect.left < container.left - 1 || b.rect.right > container.right + 1)
            .map((b) => b.id)
        : ['missing-container'];
      return { count: boxes.length, overlaps, clipped };
    });
    assert.ok(fiveWorkerAudit.count >= 7, `Expected >= 7 nodes with 5th worker added, got ${fiveWorkerAudit.count}`);
    assert.deepEqual(fiveWorkerAudit.overlaps, [], `5-worker hierarchy overlapped: ${fiveWorkerAudit.overlaps.join(', ')}`);
    assert.deepEqual(fiveWorkerAudit.clipped, [], `5-worker hierarchy clipped horizontally: ${fiveWorkerAudit.clipped.join(', ')}`);

    // Clean up temporary ExtraWorker so built-in 6-agent fleet is restored for subsequent scenarios
    await page.click('[data-testid="edit-agent-lead_orchestrator"]');
    await page.waitForSelector('[data-testid="agent-editor-drawer"]');
    await page.click('[data-testid="subagent-option-extra_worker"]');
    await page.click('[data-testid="save-agent-button"]');
    await page.waitForSelector('[data-testid="agent-workplace-modal"]');
    await page.click('[data-testid="edit-agent-extra_worker"]');
    await page.waitForSelector('[data-testid="agent-editor-drawer"]');
    await page.click('[data-testid="delete-agent-button"]');
    await page.click('[data-testid="confirm-delete-agent-button"]');
    await page.waitForSelector('[data-testid="agent-workplace-modal"]');
    await page.keyboard.press('Escape');
    await page.waitForSelector('[data-testid="agent-workplace-modal"]', { state: 'detached' });

    // 10d. Verify <lg mobile/tablet drawer closes cleanly and never occludes Manage -> Workplace or Settings modal
    await page.setViewportSize({ width: 900, height: 800 });
    await page.getByRole('button', { name: 'Open Sidebar' }).click();
    await page.waitForSelector('[data-testid="mobile-sidebar-drawer"]');
    await page.locator('[data-testid="mobile-sidebar-drawer"] [data-testid="sidebar-manage-fleet"]').click();
    await page.waitForSelector('[data-testid="mobile-sidebar-drawer"]', { state: 'detached' });
    await page.waitForSelector('[data-testid="agent-workplace-modal"]');
    const workplaceOnTop = await page.evaluate(() => {
      const modal = document.querySelector('[data-testid="agent-workplace-modal"]');
      const hit = document.elementFromPoint(window.innerWidth / 2, window.innerHeight / 2);
      return Boolean(modal && hit && modal.contains(hit));
    });
    assert.equal(workplaceOnTop, true, 'Workplace modal opened from <lg sidebar Manage must appear on top');
    await page.keyboard.press('Escape');
    await page.waitForSelector('[data-testid="agent-workplace-modal"]', { state: 'detached' });

    await page.getByRole('button', { name: 'Open Sidebar' }).click();
    await page.waitForSelector('[data-testid="mobile-sidebar-drawer"]');
    await page.locator('[data-testid="mobile-sidebar-drawer"] button:has-text("Settings")').click();
    await page.waitForSelector('[data-testid="mobile-sidebar-drawer"]', { state: 'detached' });
    await page.waitForSelector('[data-testid="settings-modal"]');
    const settingsOnTop = await page.evaluate(() => {
      const modal = document.querySelector('[data-testid="settings-modal"]');
      const hit = document.elementFromPoint(window.innerWidth / 2, window.innerHeight / 2);
      return Boolean(modal && hit && modal.contains(hit));
    });
    assert.equal(settingsOnTop, true, 'Settings modal opened from <lg sidebar must appear on top');
    await page.keyboard.press('Escape');
    await page.waitForSelector('[data-testid="settings-modal"]', { state: 'detached' });
    await page.setViewportSize({ width: 1440, height: 900 });
    console.log('PASS [10/15]: Single Telemetry toggle, opaque dark Select popover, 5-worker graph fit-to-view, and <lg drawer modal stacking');

    // --- Scenario 11 (UI Step 2): ModelSelector live Ping UI, upstream prefix, Medium tag, tooltip, throttled Ping visible, and sessionStorage persistence ---
    await page.locator('[data-testid="model-selector-trigger"]').first().click();
    await page.waitForSelector('[data-testid="model-selector-menu"]');

    // Upstream prefix ("ag · Gemini") & Medium tag rendering
    const medProvider = await page.locator('[data-testid="model-provider-ag/gemini-4-hydrogen-medium"]').textContent();
    assert.equal(medProvider.trim(), 'ag · Gemini', `Expected upstream prefix 'ag · Gemini', got: ${medProvider}`);
    const medTag = await page.locator('[data-testid="model-tag-ag/gemini-4-hydrogen-medium"]').textContent();
    assert.equal(medTag.trim(), 'Medium', `Expected 'Medium' tag, got: ${medTag}`);
    assert.equal(
      await page.locator('[data-testid="ping-status-ag/gemini-4-hydrogen-medium"]').getAttribute('data-ping-status'),
      'idle',
      'Untested model row must start in idle state'
    );

    const initialTriggerText = await page.locator('[data-testid="model-selector-trigger"]').first().textContent();

    // Per-row Ping (ok) must NOT select model or close dropdown
    await page.click('[data-testid="ping-model-ag/gemini-4-hydrogen-medium"]');
    await page.waitForSelector('[data-testid="ping-status-ag/gemini-4-hydrogen-medium"][data-ping-status="ok"]');
    assert.equal(await page.locator('[data-testid="model-selector-menu"]').isVisible(), true, 'Clicking per-row Ping must NOT close dropdown');
    assert.equal(
      await page.locator('[data-testid="model-selector-trigger"]').first().textContent(),
      initialTriggerText,
      'Clicking per-row Ping must NOT change selected model'
    );
    const okBadgeText = await page.locator('[data-testid="ping-status-ag/gemini-4-hydrogen-medium"]').textContent();
    assert.ok(okBadgeText.includes('ok 420ms'), `Expected 'ok 420ms' badge, got: ${okBadgeText}`);

    // Per-row Ping (error HTTP 503) + keyboard focus tooltip + Escape dismisses tooltip before menu
    await page.click('[data-testid="ping-model-ag/gemini-3.8-flash"]');
    await page.waitForSelector('[data-testid="ping-status-ag/gemini-3.8-flash"][data-ping-status="error"]');
    const errBadgeText = await page.locator('[data-testid="ping-status-ag/gemini-3.8-flash"]').textContent();
    assert.ok(errBadgeText.includes('err 503'), `Expected 'err 503' badge, got: ${errBadgeText}`);
    await page.locator('[data-testid="ping-status-ag/gemini-3.8-flash"]').focus();
    await page.waitForSelector('[data-testid="model-ping-tooltip"]');
    const tooltipText = await page.locator('[data-testid="model-ping-tooltip"]').textContent();
    assert.ok(tooltipText.includes('HTTP 503') && tooltipText.includes('upstream model not found'), `Unexpected tooltip: ${tooltipText}`);
    await page.keyboard.press('Escape');
    await page.waitForSelector('[data-testid="model-ping-tooltip"]', { state: 'detached' });
    assert.equal(await page.locator('[data-testid="model-selector-menu"]').isVisible(), true, 'First Escape must dismiss tooltip without closing dropdown');

    // Filtered "Ping visible" scopes probes strictly to filtered rows
    const testsBeforeFilterPing = recorded.modelTests.length;
    await page.fill('[data-testid="model-search-input"]', 'hydrogen-high');
    assert.equal(await page.locator('[data-testid^="model-row-"]').count(), 1, 'Search filter must narrow visible rows to 1');
    await page.click('[data-testid="ping-visible-button"]');
    await page.waitForSelector('[data-testid="ping-status-ag/gemini-4-hydrogen-high"][data-ping-status="ok"]');
    const filteredPingSlice = recorded.modelTests.slice(testsBeforeFilterPing);
    assert.deepEqual(filteredPingSlice, ['ag/gemini-4-hydrogen-high'], 'Ping visible must test ONLY currently filtered visible models');

    // Clear filter and run throttled "Ping visible" across all 5 models -> enforce concurrency <= 3
    await page.fill('[data-testid="model-search-input"]', '');
    await page.click('[data-testid="ping-visible-button"]');
    await page.waitForSelector('[data-testid="ping-status-ag/gemini-4-hydrogen-low"][data-ping-status="ok"]');
    await page.waitForSelector('[data-testid="ping-status-ag/gemini-4-hydrogen"][data-ping-status="ok"]');
    assert.ok(
      recorded.peakConcurrentModelTests >= 2 && recorded.peakConcurrentModelTests <= 3,
      `Throttled Ping visible concurrency must be bounded (<= 3), observed peak: ${recorded.peakConcurrentModelTests}`
    );

    // Close dropdown and reopen -> sessionStorage cache preserves settled ping statuses without extra requests
    const countBeforeReopen = recorded.modelTests.length;
    await page.keyboard.press('Escape');
    await page.waitForSelector('[data-testid="model-selector-menu"]', { state: 'detached' });
    await page.locator('[data-testid="model-selector-trigger"]').first().click();
    await page.waitForSelector('[data-testid="model-selector-menu"]');
    assert.equal(
      await page.locator('[data-testid="ping-status-ag/gemini-4-hydrogen-medium"]').getAttribute('data-ping-status'),
      'ok',
      'Cached ok ping status must persist across dropdown reopens'
    );
    assert.equal(
      await page.locator('[data-testid="ping-status-ag/gemini-3.8-flash"]').getAttribute('data-ping-status'),
      'error',
      'Cached error ping status must persist across dropdown reopens'
    );
    assert.equal(recorded.modelTests.length, countBeforeReopen, 'Reopening dropdown must read cached ping status without re-probing');

    // Selecting row selects model and closes menu cleanly
    await page.click('[data-testid="select-model-ag/gemini-4-hydrogen-medium"]');
    await page.waitForSelector('[data-testid="model-selector-menu"]', { state: 'detached' });
    assert.ok(
      (await page.locator('[data-testid="model-selector-trigger"]').first().textContent()).includes('gemini-4-hydrogen-medium'),
      'Clicking model row must update active selected model'
    );
    console.log('PASS [11/15]: ModelSelector live Ping UI, upstream prefix, Medium tag, focus tooltip, throttled Ping visible, and sessionStorage persistence');

    // --- Scenario 12 (UI Step 4): Settings switches & labels, Sidebar ordering & fold visibility, top-bar breadcrumb, deduplicated analyzing status, and loading vs offline router state ---
    // 12a. SettingsModal high-contrast switches + consistent Connectivity & Search label styles
    await page.locator('button[title="Settings"], button:has-text("Settings")').first().click();
    await page.waitForSelector('[data-testid="settings-modal"]');

    const verifyTrackOnBg = await page
      .locator('[data-testid="settings-verify-citations-switch"] [data-checked="true"]')
      .evaluate((el) => window.getComputedStyle(el).backgroundColor);
    assert.ok(
      verifyTrackOnBg === 'rgb(5, 150, 105)' || verifyTrackOnBg.startsWith('oklch(0.596'),
      `Verify Citations ON switch must use high-contrast emerald fill, got: ${verifyTrackOnBg}`
    );
    await page.locator('[data-testid="settings-verify-citations-switch"]').click();
    await page.waitForFunction(() => {
      const el = document.querySelector('[data-testid="settings-verify-citations-switch"] [data-checked="false"]');
      return el && window.getComputedStyle(el).backgroundColor === 'rgb(31, 34, 45)';
    }, { timeout: 2000 });
    await page.locator('[data-testid="settings-verify-citations-switch"]').click();
    await page.waitForFunction(() => {
      const el = document.querySelector('[data-testid="settings-verify-citations-switch"] [data-checked="true"]');
      const bg = el ? window.getComputedStyle(el).backgroundColor : '';
      return bg === 'rgb(5, 150, 105)' || bg.startsWith('oklch(0.596');
    }, { timeout: 2000 });

    // Check uniform uppercase/size/weight labels across Connectivity & Search
    await page.getByRole('button', { name: /Connectivity & Search/i }).click();
    await page.waitForSelector('[data-testid="settings-connectivity-pane"]');
    const connectivityLabels = await page.evaluate(() => {
      const pane = document.querySelector('[data-testid="settings-connectivity-pane"]');
      const labels = Array.from(pane.querySelectorAll('label')).filter(
        (el) => !el.closest('[aria-hidden="true"]')
      );
      return labels.map((el) => {
        const cs = window.getComputedStyle(el);
        return {
          text: el.textContent.trim(),
          textTransform: cs.textTransform,
          fontSize: cs.fontSize,
          fontWeight: cs.fontWeight,
        };
      });
    });
    assert.ok(connectivityLabels.length >= 6, `Expected >= 6 labels in Connectivity & Search, got ${connectivityLabels.length}`);
    for (const lbl of connectivityLabels) {
      assert.equal(lbl.textTransform, 'uppercase', `Label '${lbl.text}' must be uppercase`);
      assert.equal(lbl.fontSize, '12px', `Label '${lbl.text}' must be 12px`);
      assert.equal(lbl.fontWeight, '500', `Label '${lbl.text}' must have font-weight 500`);
    }

    // Re-enable show_thinking on Interface & Theme tab via high-contrast Switch
    await page.getByRole('button', { name: /Interface & Theme/i }).click();
    await page.locator('[data-testid="settings-show-thinking-switch"]').click();
    await page.waitForFunction(() => {
      const el = document.querySelector('[data-testid="settings-show-thinking-switch"] [data-checked="true"]');
      const bg = el ? window.getComputedStyle(el).backgroundColor : '';
      return bg === 'rgb(5, 150, 105)' || bg.startsWith('oklch(0.596');
    }, { timeout: 2000 });
    await page.click('[data-testid="settings-save-button"]');
    await page.waitForSelector('[data-testid="settings-modal"]', { state: 'detached', timeout: 5000 });

    // 12b. Sidebar Active Fleet canonical order (supervisor -> workers A-Z -> post_processor) & all 6 visible at 1440x900
    const sidebarFleetAudit = await page.evaluate(() => {
      const list = document.querySelector('[data-testid="sidebar-active-fleet-list"]');
      const items = Array.from(list.querySelectorAll('[data-testid^="sidebar-agent-"]'));
      return {
        ids: items.map((el) => el.getAttribute('data-testid').replace('sidebar-agent-', '')),
        scrollHeight: list.scrollHeight,
        clientHeight: list.clientHeight,
        allInsideViewport: items.every((el) => el.getBoundingClientRect().bottom <= window.innerHeight),
      };
    });
    assert.deepEqual(
      sidebarFleetAudit.ids,
      ['lead_orchestrator', 'codebase_explorer', 'coder', 'code_reviewer', 'researcher', 'citation_verifier'],
      `Sidebar Active Fleet must sort supervisor -> workers A-Z -> post_processor, got: ${sidebarFleetAudit.ids.join(', ')}`
    );
    assert.ok(
      sidebarFleetAudit.scrollHeight <= sidebarFleetAudit.clientHeight + 2,
      `All 6 Active Fleet agents must fit without scroll clipping (scrollHeight=${sidebarFleetAudit.scrollHeight}, clientHeight=${sidebarFleetAudit.clientHeight})`
    );
    assert.equal(sidebarFleetAudit.allInsideViewport, true, 'All 6 Active Fleet agents must remain above the fold at 1440x900');

    // 12c. Top-bar breadcrumb renders "Multi-Agent Workspace" unclipped on empty welcome view
    await page.getByRole('button', { name: /New Orchestration/i }).click();
    const breadcrumbAudit = await page.evaluate(() => {
      const el = document.querySelector('[data-testid="topbar-breadcrumb-text"]');
      return el
        ? { text: el.textContent.trim(), scrollWidth: el.scrollWidth, clientWidth: el.clientWidth }
        : null;
    });
    assert.ok(breadcrumbAudit, 'Top-bar breadcrumb must render at 1440x900');
    assert.equal(breadcrumbAudit.text, 'Multi-Agent Workspace');
    assert.ok(
      breadcrumbAudit.scrollWidth <= breadcrumbAudit.clientWidth + 1,
      `Top-bar breadcrumb must not truncate 'Multi-Agent Workspace' (scrollWidth=${breadcrumbAudit.scrollWidth}, clientWidth=${breadcrumbAudit.clientWidth})`
    );

    // 12d. Deduplicate "Lead Agent analyzing request..." while streaming before structured trace events arrive
    const analyzingStartedPromise = new Promise((resolve) => {
      analyzingStreamStarted = resolve;
    });
    await page.fill('textarea', 'Run analyzing status check');
    await page.click('[data-testid="send-button"]');
    await analyzingStartedPromise;
    await page.locator('[data-testid="thinking-indicator-status-row"]', { hasText: 'Lead Agent analyzing request...' }).waitFor();
    const indicatorText = await page.locator('[data-testid="thinking-indicator"]').textContent();
    const matches = indicatorText.match(/Lead Agent analyzing request\.\.\./g) || [];
    assert.equal(
      matches.length,
      1,
      `Expected 'Lead Agent analyzing request...' exactly once in ThinkingIndicator, got ${matches.length} in: ${indicatorText}`
    );
    releaseAnalyzingStream();
    await page.waitForSelector('text=Analysis finished cleanly.');

    // 12e. Fresh mount shows neutral 'loading' state (never premature 'Offline') while /api/models is in-flight, and aborts cleanly on unmount
    modelsResponseDelayMs = 280;
    const freshPage = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    const freshPageErrors = [];
    const freshConsoleErrors = [];
    freshPage.on('pageerror', (err) => freshPageErrors.push(err.message));
    freshPage.on('console', (msg) => {
      if (msg.type() === 'error') freshConsoleErrors.push(msg.text());
    });
    if (actualApiPort !== API_PORT) {
      await freshPage.addInitScript((mockPort) => {
        const origFetch = window.fetch.bind(window);
        window.fetch = (input, init) => {
          if (typeof input === 'string' && input.startsWith('http://localhost:8000/')) {
            return origFetch(input.replace('http://localhost:8000/', `http://127.0.0.1:${mockPort}/`), init);
          }
          if (input instanceof Request && input.url.startsWith('http://localhost:8000/')) {
            return origFetch(new Request(input.url.replace('http://localhost:8000/', `http://127.0.0.1:${mockPort}/`), input), init);
          }
          return origFetch(input, init);
        };
      }, actualApiPort);
    }
    await freshPage.goto(`http://127.0.0.1:${WEB_PORT}/`, { waitUntil: 'domcontentloaded' });
    await freshPage.waitForSelector('[data-testid="router-status-badge"]');
    const initialRouterBadge = await freshPage.evaluate(() => {
      const el = document.querySelector('[data-testid="router-status-badge"]');
      return { status: el?.getAttribute('data-router-status'), text: el?.textContent?.trim() };
    });
    assert.equal(
      initialRouterBadge.status,
      'loading',
      `Router badge must start in 'loading' state while /api/models is pending, got: ${JSON.stringify(initialRouterBadge)}`
    );
    assert.ok(!initialRouterBadge.text.includes('Offline'), `Router badge must NOT flash Offline while loading, got: ${initialRouterBadge.text}`);
    await freshPage.waitForSelector('[data-testid="router-status-badge"][data-router-status="online"]');
    assert.ok((await freshPage.locator('[data-testid="router-status-badge"]').textContent()).includes('5 Models'));
    await freshPage.close();
    modelsResponseDelayMs = 0;
    assert.deepEqual(freshPageErrors, [], `Fresh mount page errors: ${freshPageErrors.join('; ')}`);
    assert.deepEqual(freshConsoleErrors, [], `Fresh mount console errors: ${freshConsoleErrors.join('; ')}`);
    console.log('PASS [12/15]: Settings high-contrast switches & uniform labels, sorted 6-agent Sidebar fit, unclipped breadcrumb, deduplicated analyzing status, and clean loading->online router badge');

    // --- Scenario 13 (UI Round 2): External links, >12 model batch ping + Stop, unclipped status bar, elevated Select, budget_reached badge, unclipped CodebaseExplorer, Search Provider Select ---
    // 13a. External markdown links open in new tab & unsafe schemes render as non-clickable text
    await page.fill('textarea', 'Run external links check');
    await page.click('[data-testid="send-button"]');
    await page.waitForSelector('text=OWASP Guide');
    const owaspLink = page.locator('.markdown-body a', { hasText: 'OWASP Guide' });
    assert.equal(await owaspLink.count(), 1, 'Safe https link must render as <a>');
    assert.equal(await owaspLink.getAttribute('href'), 'https://owasp.org/');
    assert.equal(await owaspLink.getAttribute('target'), '_blank', 'External link must set target="_blank"');
    assert.equal(await owaspLink.getAttribute('rel'), 'noopener noreferrer', 'External link must set rel="noopener noreferrer"');
    const mailLink = page.locator('.markdown-body a', { hasText: 'Security' });
    assert.equal(await mailLink.getAttribute('href'), 'mailto:sec@example.org');
    assert.equal(await mailLink.getAttribute('target'), null, 'mailto link should not force _blank');
    assert.equal(await page.locator('.markdown-body a', { hasText: 'UnsafeJS' }).count(), 0, 'javascript: link must NOT render as clickable <a>');
    assert.equal(await page.locator('.markdown-body a', { hasText: 'UnsafeData' }).count(), 0, 'data: link must NOT render as clickable <a>');
    assert.ok((await page.locator('.markdown-body').last().textContent()).includes('UnsafeJS'), 'Blocked link label should still render safely as plain text');

    // 13b. Batch ping >12 models (no 12 cap) + Stop mid-batch + resume untested + concurrency <= 3
    useExpandedModels = true;
    await page.evaluate(() => window.sessionStorage.removeItem('bludai_model_ping_cache_v1'));
    await page.locator('[data-testid="model-selector-trigger"]').first().click();
    await page.waitForSelector('[data-testid="model-selector-menu"]');
    await page.click('[aria-label="Refresh models from 9Router"]');
    await page.locator('[data-testid="ping-visible-button"]', { hasText: 'Ping all (15)' }).waitFor();

    recorded.peakConcurrentModelTests = 0;
    const testsBefore15 = recorded.modelTests.length;
    await page.click('[data-testid="ping-visible-button"]');
    await page.locator('[data-testid="ping-visible-button"]', { hasText: /Stop \(\d+\/15\)/ }).waitFor();
    await page.waitForTimeout(160);
    await page.click('[data-testid="ping-visible-button"]'); // Stop mid-batch
    await page.locator('[data-testid="ping-visible-button"]', { hasText: /Ping untested \(\d+\)/ }).waitFor();
    const afterStopLabel = await page.locator('[data-testid="ping-visible-button"]').textContent();
    const remainingMatch = afterStopLabel.match(/Ping untested \((\d+)\)/);
    assert.ok(remainingMatch && Number(remainingMatch[1]) > 0 && Number(remainingMatch[1]) < 15, `Expected partial remaining count after Stop, got: ${afterStopLabel}`);

    // Resume remaining untested models -> completes all 15 with concurrency <= 3
    await page.click('[data-testid="ping-visible-button"]');
    await page.locator('[data-testid="ping-visible-button"]', { hasText: 'Re-ping all (15)' }).waitFor({ timeout: 10000 });
    assert.ok(
      recorded.peakConcurrentModelTests >= 2 && recorded.peakConcurrentModelTests <= 3,
      `>12 batch ping concurrency must stay <= 3, got peak: ${recorded.peakConcurrentModelTests}`
    );
    assert.ok(
      recorded.modelTests.length - testsBefore15 >= 15,
      `Expected >= 15 model probes across full batch, got ${recorded.modelTests.length - testsBefore15}`
    );
    await page.keyboard.press('Escape');
    await page.waitForSelector('[data-testid="model-selector-menu"]', { state: 'detached' });
    useExpandedModels = false;

    // 13c. Unclipped bottom status bar during long liveStatus (850px & 1440px) + budget_reached completion badge + unclipped CodebaseExplorer card
    const budgetStartedPromise = new Promise((resolve) => {
      budgetStreamStarted = resolve;
    });
    await page.fill('textarea', 'Run budget limit long status check');
    await page.click('[data-testid="send-button"]');
    await budgetStartedPromise;
    await page.waitForSelector('[data-testid="workplace-status-label"][title*="deep-audit"]');

    for (const width of [850, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      const barAudit = await page.evaluate(() => {
        const bar = document.querySelector('[data-testid="ambient-status-bar"]')?.getBoundingClientRect();
        const model = document.querySelector('[data-testid="status-bar-model"]')?.getBoundingClientRect();
        const tools = document.querySelector('[data-testid="status-bar-tools"]')?.getBoundingClientRect();
        const status = document.querySelector('[data-testid="workplace-status-label"]');
        const statusRect = status?.getBoundingClientRect();
        return {
          bar,
          modelWidth: model?.width || 0,
          toolsWidth: tools?.width || 0,
          toolsFits: Boolean(bar && tools && tools.right <= bar.right + 1 && tools.width >= 35),
          statusFits: Boolean(bar && statusRect && statusRect.right <= bar.right + 1),
          statusTitle: status?.getAttribute('title') || '',
        };
      });
      assert.ok(barAudit.modelWidth >= 60, `Status bar model blanked/crushed at ${width}px (width=${barAudit.modelWidth})`);
      assert.equal(barAudit.toolsFits, true, `Status bar tools clipped at ${width}px (width=${barAudit.toolsWidth})`);
      assert.equal(barAudit.statusFits, true, `Status label overflowed status bar at ${width}px`);
      assert.ok(barAudit.statusTitle.includes('deep-audit'), 'Status label must expose full liveStatus via title attribute');
    }

    releaseBudgetStream();
    await page.waitForSelector('text=Budget audit synthesized cleanly.');

    // Switch to Fleet Graph and verify budget_reached completion badge, unclipped CodebaseExplorer, and Lead summary title
    await page.getByRole('button', { name: /Fleet Graph/i }).click();
    await page.waitForSelector('[data-testid="graph-subagent-node-sub_b1"]');
    const budgetHeaderBadge = (await page.locator('[data-testid="fleet-graph-status-badge"]').textContent()).trim();
    assert.equal(budgetHeaderBadge, '3 Completed (3 budget limit)', `Unexpected budget_reached header badge: ${budgetHeaderBadge}`);
    const budgetHudCount = (await page.locator('[data-testid="graph-hud-count"]').textContent()).trim();
    assert.equal(budgetHudCount, '3 completed (3 budget limit)', `Unexpected budget_reached HUD count: ${budgetHudCount}`);

    const liveCardAudit = await page.evaluate(() => {
      const roleEl = document.querySelector('[data-testid="graph-subagent-role-sub_b1"]');
      const leadSummary = document.querySelector('[data-testid="graph-lead-summary"]');
      const nodes = ['sub_b1', 'sub_b2', 'sub_b3'].map((id) =>
        document.querySelector(`[data-testid="graph-subagent-node-${id}"]`)?.getBoundingClientRect()
      );
      const sorted = nodes.filter(Boolean).sort((a, b) => a.left - b.left);
      const overlaps = sorted.some((rect, idx) => idx > 0 && sorted[idx - 1].right > rect.left + 1);
      return {
        roleText: roleEl?.textContent?.trim(),
        roleClipped: !roleEl || roleEl.scrollWidth > roleEl.clientWidth + 1,
        leadTitle: leadSummary?.getAttribute('title') || '',
        overlaps,
      };
    });
    assert.equal(liveCardAudit.roleText, 'CodebaseExplorer');
    assert.equal(liveCardAudit.roleClipped, false, 'CodebaseExplorer title must NOT truncate beside budget limit badge');
    assert.equal(liveCardAudit.overlaps, false, '3 live subagent cards must not overlap horizontally');
    assert.ok(liveCardAudit.leadTitle.length > 0, 'Lead Orchestrator summary must include title tooltip');
    await page.getByRole('button', { name: /Task Stream/i }).click();

    // 13d. Elevated Select popover on Settings Agent & Rules + shared <Select> for Search Provider on Connectivity & Search
    await page.locator('button[title="Settings"], button:has-text("Settings")').first().click();
    await page.waitForSelector('[data-testid="settings-modal"]');
    await page.locator('[data-testid="role-assignment-LeadAgent"] button').first().click();
    await page.waitForSelector('[role="listbox"]');
    const rolePopover = await page.evaluate(() => {
      const listbox = document.querySelector('[role="listbox"]');
      const popover = listbox?.closest('.react-aria-Popover') || listbox?.parentElement;
      if (!popover) return null;
      const cs = window.getComputedStyle(popover);
      const rect = popover.getBoundingClientRect();
      const topEl = document.elementFromPoint(rect.left + rect.width / 2, rect.top + 16);
      return { bg: cs.backgroundColor, opacity: cs.opacity, onTop: Boolean(topEl && popover.contains(topEl)) };
    });
    assert.equal(rolePopover?.bg, 'rgb(27, 31, 42)', `Role assignment Select popover must use #1b1f2a, got: ${rolePopover?.bg}`);
    assert.equal(rolePopover?.opacity, '1', `Role assignment Select popover must be fully opaque, got: ${rolePopover?.opacity}`);
    assert.equal(rolePopover?.onTop, true, 'Role assignment Select popover must sit on top of cards');
    await page.keyboard.press('Escape');

    await page.getByRole('button', { name: /Connectivity & Search/i }).click();
    await page.waitForSelector('[data-testid="setting-search-provider-select"]');
    const searchTrigger = page.locator('[data-testid="setting-search-provider-select"] button').first();
    await searchTrigger.click();
    await page.waitForSelector('[role="listbox"]');
    await page.locator('[role="option"]', { hasText: 'Tavily API' }).click();
    assert.ok((await searchTrigger.textContent()).includes('Tavily API'), 'Search Provider custom Select must update trigger text');
    await page.click('[data-testid="settings-save-button"]');
    await page.waitForSelector('[data-testid="settings-modal"]', { state: 'detached', timeout: 5000 });
    assert.equal(
      recorded.settingsSaves[recorded.settingsSaves.length - 1].search_provider,
      'tavily',
      'Saving Search Provider via custom <Select> must send search_provider="tavily"'
    );
    console.log('PASS [13/15]: External links target=_blank/scheme guard, >12 batch ping + Stop, unclipped status bar, elevated Select, budget_reached completion badge, unclipped CodebaseExplorer, and Search Provider Select');

    // --- Scenario 14 (UI Round 3 Step 1): Clean Cancelled-Turn UX on Stop (stalled local abort + BE Step 2 cancelled:true tokens) ---
    await page.getByRole('button', { name: /New Orchestration/i }).click();

    // 14a. Stalled slow model streaming raw monologue after completed subagent -> Stop tucks monologue into collapsed ThinkingBlock & preserves 640 tokens + elapsed time
    const stalledPromise = new Promise((resolve) => {
      stalledCancelStreamStarted = resolve;
    });
    await page.fill('textarea', 'Run stalled monologue stop check');
    await page.click('[data-testid="send-button"]');
    await stalledPromise;
    await page.waitForSelector('[data-testid="stop-button"]');
    await page.waitForSelector('text=INTERNAL_MONOLOGUE_WAIT_CHECKING_FILES');
    await page.click('[data-testid="stop-button"]');
    await page.waitForSelector('[data-testid="send-button"]');
    assert.equal(await page.locator('[data-testid="stream-error-banner"]').count(), 0, 'Stop must not show error banner');

    const stalledBubble = page.locator('[data-testid="assistant-message-bubble"]').last();
    await stalledBubble.locator('[data-testid="stopped-by-user-badge"]').waitFor();
    assert.equal(
      (await stalledBubble.locator('[data-testid="stopped-by-user-badge"]').textContent()).trim(),
      'Stopped by user',
      'Cancelled bubble must display muted Stopped by user badge'
    );
    assert.equal(
      await stalledBubble.locator('.markdown-body').count(),
      0,
      'Raw internal monologue must NOT remain as main answer body after Stop'
    );
    const stalledBubbleCollapsedText = await stalledBubble.textContent();
    assert.ok(
      !stalledBubbleCollapsedText.includes('INTERNAL_MONOLOGUE_WAIT_CHECKING_FILES'),
      'Raw internal monologue must stay collapsed inside ThinkingBlock by default'
    );

    const stalledThinking = stalledBubble.locator('[data-testid="thinking-block"]');
    await stalledThinking.waitFor();
    assert.equal(
      await stalledThinking.locator('button[aria-expanded]').first().getAttribute('aria-expanded'),
      'false',
      'Cancelled turn ThinkingBlock must default to collapsed'
    );
    await stalledThinking.locator('button[aria-expanded]').first().click();
    const expandedStalledThinking = await stalledThinking.textContent();
    assert.ok(
      expandedStalledThinking.includes('INTERNAL_MONOLOGUE_WAIT_CHECKING_FILES'),
      'Partial streamed monologue must be preserved inside expanded ThinkingBlock'
    );
    assert.ok(
      expandedStalledThinking.includes('CodebaseExplorer'),
      'Completed subagent trace must remain preserved inside ThinkingBlock after Stop'
    );

    const stalledFooterText = await stalledBubble.locator('[data-testid="message-metrics-footer"]').textContent();
    assert.ok(stalledFooterText.includes('640 tokens'), `Expected accumulated 640 subagent tokens in footer, got: ${stalledFooterText}`);
    assert.ok(/·\s*\d+(\.\d+)?s/.test(stalledFooterText), `Expected elapsed duration in footer, got: ${stalledFooterText}`);
    assert.ok(
      (await page.locator('[data-testid="status-bar-tokens"]').textContent()).includes('640 tokens'),
      'Bottom ambient status bar must retain accumulated 640 subagent tokens after Stop'
    );

    // 14b. Responsive BE Step 2 cancel contract (`cancelled: true` + combined 1,195 tokens + 1.7s)
    const serverCancelPromise = new Promise((resolve) => {
      serverCancelStreamStarted = resolve;
    });
    await page.fill('textarea', 'Run server cancel tokens check');
    await page.click('[data-testid="send-button"]');
    await serverCancelPromise;
    await page.waitForSelector('text=PARTIAL_STREAM_DRAFT_BEFORE_SERVER_CANCEL');
    await page.click('[data-testid="stop-button"]');
    await page.waitForSelector('[data-testid="send-button"]');

    const serverCancelledBubble = page.locator('[data-testid="assistant-message-bubble"]').last();
    await serverCancelledBubble.locator('[data-testid="stopped-by-user-badge"]').waitFor();
    assert.equal(await serverCancelledBubble.locator('.markdown-body').count(), 0, 'Server-cancelled bubble must not expose partial monologue as main answer');
    const serverBubbleCollapsedText = await serverCancelledBubble.textContent();
    assert.ok(
      !serverBubbleCollapsedText.includes('PARTIAL_STREAM_DRAFT_BEFORE_SERVER_CANCEL') &&
      !serverBubbleCollapsedText.includes('Execution cancelled by user.'),
      'Server-cancelled bubble must hide partial stream inside collapsed ThinkingBlock and not show raw placeholder text'
    );
    await serverCancelledBubble.locator('[data-testid="thinking-block"] button[aria-expanded]').first().click();
    const expandedServerThinking = await serverCancelledBubble.locator('[data-testid="thinking-block"]').textContent();
    assert.ok(
      expandedServerThinking.includes('PARTIAL_STREAM_DRAFT_BEFORE_SERVER_CANCEL'),
      'Partial streamed text before server cancel must be captured inside ThinkingBlock'
    );
    assert.ok(
      expandedServerThinking.includes('Delegating doc lookup.'),
      'Server trace lead thoughts must be preserved inside ThinkingBlock'
    );
    const serverFooterText = await serverCancelledBubble.locator('[data-testid="message-metrics-footer"]').textContent();
    assert.ok(
      serverFooterText.includes('1,195 tokens') && serverFooterText.includes('1.7s'),
      `Expected combined 1,195 tokens and 1.7s in footer, got: ${serverFooterText}`
    );
    assert.ok(
      (await page.locator('[data-testid="status-bar-tokens"]').textContent()).includes('1,195 tokens'),
      'Bottom ambient status bar must retain combined 1,195 tokens from server cancel done event'
    );
    console.log('PASS [14/15]: Stop UX shows muted Stopped by user badge, tucks partial monologue into collapsed ThinkingBlock, and preserves accumulated tokens + elapsed duration across both local abort and server cancelled:true flows');

    // --- Scenario 15 (UI Round 3 Step 2): AgentWorkplaceGraph idle + hover preload & ModelSelector "Tools" probe UI ---
    // 15a. Fresh page preloads AgentWorkplaceGraph chunk on idle before Fleet Graph click, preventing Loading topology... flash
    const idlePage = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    const idlePageErrors = [];
    const idleConsoleErrors = [];
    const idleGraphChunks = [];
    idlePage.on('pageerror', (err) => idlePageErrors.push(err.message));
    idlePage.on('console', (msg) => {
      if (msg.type() === 'error') idleConsoleErrors.push(msg.text());
    });
    idlePage.on('response', (resp) => {
      if (/AgentWorkplaceGraph.*\.js/i.test(resp.url()) && resp.status() === 200) {
        idleGraphChunks.push(resp.url());
      }
    });
    if (actualApiPort !== API_PORT) {
      await idlePage.addInitScript((mockPort) => {
        const origFetch = window.fetch.bind(window);
        window.fetch = (input, init) => {
          if (typeof input === 'string' && input.startsWith('http://localhost:8000/')) {
            return origFetch(input.replace('http://localhost:8000/', `http://127.0.0.1:${mockPort}/`), init);
          }
          if (input instanceof Request && input.url.startsWith('http://localhost:8000/')) {
            return origFetch(new Request(input.url.replace('http://localhost:8000/', `http://127.0.0.1:${mockPort}/`), input), init);
          }
          return origFetch(input, init);
        };
      }, actualApiPort);
    }
    await idlePage.goto(`http://127.0.0.1:${WEB_PORT}/`, { waitUntil: 'networkidle' });
    await idlePage.waitForFunction(
      () => performance.getEntriesByType('resource').some((r) => /AgentWorkplaceGraph.*\.js/i.test(r.name)),
      { timeout: 5000 }
    );
    assert.ok(idleGraphChunks.length >= 1, 'AgentWorkplaceGraph chunk must preload on idle before clicking Fleet Graph');

    await idlePage.evaluate(() => {
      window.__sawLoadingTopology = false;
      const obs = new MutationObserver(() => {
        if (document.body.textContent?.includes('Loading topology...')) {
          window.__sawLoadingTopology = true;
        }
      });
      obs.observe(document.body, { childList: true, subtree: true, characterData: true });
      window.__topologyObs = obs;
    });
    await idlePage.click('[data-testid="fleet-graph-tab"]');
    await idlePage.waitForSelector('[data-testid="agent-workplace-graph"]');
    const sawFallback = await idlePage.evaluate(() => {
      window.__topologyObs?.disconnect();
      return Boolean(window.__sawLoadingTopology);
    });
    assert.equal(sawFallback, false, 'Preloaded Fleet Graph tab must switch immediately without flashing Loading topology...');
    await idlePage.close();
    assert.deepEqual(idlePageErrors, [], `Idle preload page errors: ${idlePageErrors.join('; ')}`);
    assert.deepEqual(idleConsoleErrors, [], `Idle preload console errors: ${idleConsoleErrors.join('; ')}`);

    // 15b. Hover/focus on Fleet Graph tab triggers preload even if idle callback hasn't fired yet
    const hoverPage = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    const hoverGraphChunks = [];
    hoverPage.on('response', (resp) => {
      if (/AgentWorkplaceGraph.*\.js/i.test(resp.url()) && resp.status() === 200) {
        hoverGraphChunks.push(resp.url());
      }
    });
    await hoverPage.addInitScript(() => {
      // Defer requestIdleCallback so we verify onMouseEnter/onFocus explicitly triggers preload
      window.requestIdleCallback = () => 99999;
      window.cancelIdleCallback = () => {};
    });
    if (actualApiPort !== API_PORT) {
      await hoverPage.addInitScript((mockPort) => {
        const origFetch = window.fetch.bind(window);
        window.fetch = (input, init) => {
          if (typeof input === 'string' && input.startsWith('http://localhost:8000/')) {
            return origFetch(input.replace('http://localhost:8000/', `http://127.0.0.1:${mockPort}/`), init);
          }
          if (input instanceof Request && input.url.startsWith('http://localhost:8000/')) {
            return origFetch(new Request(input.url.replace('http://localhost:8000/', `http://127.0.0.1:${mockPort}/`), input), init);
          }
          return origFetch(input, init);
        };
      }, actualApiPort);
    }
    await hoverPage.goto(`http://127.0.0.1:${WEB_PORT}/`, { waitUntil: 'networkidle' });
    assert.equal(hoverGraphChunks.length, 0, 'With idle callback deferred, graph chunk should not load before hover/focus');
    await hoverPage.hover('[data-testid="fleet-graph-tab"]');
    await hoverPage.waitForFunction(
      () => performance.getEntriesByType('resource').some((r) => /AgentWorkplaceGraph.*\.js/i.test(r.name)),
      { timeout: 5000 }
    );
    assert.ok(hoverGraphChunks.length >= 1, 'Hovering Fleet Graph tab must trigger AgentWorkplaceGraph chunk preload');
    await hoverPage.close();

    // 15c. ModelSelector secondary "Tools" probe button renders parallel / tools / no tools / err badges without closing dropdown, with tooltip & sessionStorage cache
    await page.evaluate(() => window.sessionStorage.removeItem('bludai_model_tools_cache_v1'));
    await page.locator('[data-testid="model-selector-trigger"]').first().click();
    await page.waitForSelector('[data-testid="model-selector-menu"]');

    const triggerBeforeTools = await page.locator('[data-testid="model-selector-trigger"]').first().textContent();
    const pingsBeforeTools = recorded.modelTests.length;

    // Parallel tool calling -> 'parallel' badge
    await page.click('[data-testid="test-tools-model-ag/gemini-4-hydrogen-low"]');
    await page.waitForSelector('[data-testid="tools-status-ag/gemini-4-hydrogen-low"][data-tools-status="parallel"]');
    assert.equal(
      (await page.locator('[data-testid="tools-status-ag/gemini-4-hydrogen-low"]').textContent()).trim(),
      'parallel',
      'Parallel-capable model must display parallel badge'
    );
    assert.equal(await page.locator('[data-testid="model-selector-menu"]').isVisible(), true, 'Clicking Tools probe must NOT close ModelSelector');
    assert.equal(
      await page.locator('[data-testid="model-selector-trigger"]').first().textContent(),
      triggerBeforeTools,
      'Clicking Tools probe must NOT change selected model'
    );

    // Single tool calling -> 'tools' badge
    await page.click('[data-testid="test-tools-model-ag/gemini-4-hydrogen-medium"]');
    await page.waitForSelector('[data-testid="tools-status-ag/gemini-4-hydrogen-medium"][data-tools-status="tools"]');
    assert.equal(
      (await page.locator('[data-testid="tools-status-ag/gemini-4-hydrogen-medium"]').textContent()).trim(),
      'tools',
      'Single-tool model must display tools badge'
    );

    // Plain-text-only model -> 'no tools' badge
    await page.click('[data-testid="test-tools-model-ag/gemini-4-hydrogen"]');
    await page.waitForSelector('[data-testid="tools-status-ag/gemini-4-hydrogen"][data-tools-status="no_tools"]');
    assert.equal(
      (await page.locator('[data-testid="tools-status-ag/gemini-4-hydrogen"]').textContent()).trim(),
      'no tools',
      'Plain-text model must display no tools badge'
    );

    // Failing model -> 'err' badge
    await page.click('[data-testid="test-tools-model-ag/gemini-3.8-flash"]');
    await page.waitForSelector('[data-testid="tools-status-ag/gemini-3.8-flash"][data-tools-status="error"]');
    assert.equal(
      (await page.locator('[data-testid="tools-status-ag/gemini-3.8-flash"]').textContent()).trim(),
      'err',
      'Error tool probe must display err badge'
    );

    // Normal Ping endpoint must remain untouched when clicking Tools probes
    assert.equal(recorded.modelTests.length, pingsBeforeTools, 'Tools probe must call /api/models/test-tools only, not /api/models/test');
    assert.equal(recorded.modelToolTests.length, 4, 'Expected 4 calls to POST /api/models/test-tools');

    // Focus tools badge -> WCAG 1.4.13 tooltip opens & Escape dismisses tooltip before menu
    await page.locator('[data-testid="tools-status-ag/gemini-4-hydrogen-low"]').focus();
    await page.waitForSelector('[data-testid="model-ping-tooltip"]');
    const toolsTipText = await page.locator('[data-testid="model-ping-tooltip"]').textContent();
    assert.ok(
      toolsTipText.includes('Parallel tool calling supported') && toolsTipText.includes('echo_a, echo_b'),
      `Unexpected Tools badge tooltip: ${toolsTipText}`
    );
    await page.keyboard.press('Escape');
    await page.waitForSelector('[data-testid="model-ping-tooltip"]', { state: 'detached' });
    assert.equal(await page.locator('[data-testid="model-selector-menu"]').isVisible(), true, 'First Escape must dismiss tools tooltip without closing menu');

    // Close & reopen dropdown -> sessionStorage cache preserves tools badges with zero extra requests
    const toolCallsBeforeReopen = recorded.modelToolTests.length;
    await page.keyboard.press('Escape');
    await page.waitForSelector('[data-testid="model-selector-menu"]', { state: 'detached' });
    await page.locator('[data-testid="model-selector-trigger"]').first().click();
    await page.waitForSelector('[data-testid="model-selector-menu"]');
    assert.equal(
      await page.locator('[data-testid="tools-status-ag/gemini-4-hydrogen-low"]').getAttribute('data-tools-status'),
      'parallel',
      'Cached parallel tools status must persist across dropdown reopens'
    );
    assert.equal(
      await page.locator('[data-testid="tools-status-ag/gemini-4-hydrogen-medium"]').getAttribute('data-tools-status'),
      'tools',
      'Cached tools status must persist across dropdown reopens'
    );
    assert.equal(
      await page.locator('[data-testid="tools-status-ag/gemini-4-hydrogen"]').getAttribute('data-tools-status'),
      'no_tools',
      'Cached no_tools status must persist across dropdown reopens'
    );
    assert.equal(
      await page.locator('[data-testid="tools-status-ag/gemini-3.8-flash"]').getAttribute('data-tools-status'),
      'error',
      'Cached error tools status must persist across dropdown reopens'
    );
    assert.equal(recorded.modelToolTests.length, toolCallsBeforeReopen, 'Reopening dropdown must read tools cache without re-probing');
    await page.keyboard.press('Escape');
    await page.waitForSelector('[data-testid="model-selector-menu"]', { state: 'detached' });
    console.log('PASS [15/15]: AgentWorkplaceGraph preloads on idle & hover without Loading topology flash, and ModelSelector Tools probe renders parallel/tools/no tools/err badges with tooltip & sessionStorage persistence without closing dropdown');

    assert.deepEqual(pageErrors, [], `Unexpected page errors: ${pageErrors.join('; ')}`);
    assert.deepEqual(consoleErrors, [], `Unexpected console errors: ${consoleErrors.join('; ')}`);
    console.log('ALL 15 PLAYWRIGHT E2E SCENARIOS PASSED WITH 0 PAGE/CONSOLE ERRORS!');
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
