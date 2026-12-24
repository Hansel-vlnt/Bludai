import React, { useState, useEffect, useRef, useCallback } from 'react';
import {
  X,
  Plus,
  Edit2,
  RotateCcw,
  Check,
  AlertTriangle,
  CheckCircle2,
  Lock,
  Trash2,
  FileCode2,
  Copy,
  ShieldAlert,
  RefreshCw,
  ChevronDown,
} from 'lucide-react';
import { Switch as AriaSwitch } from 'react-aria-components';
import ModelSelector from './ModelSelector';
import AgentWorkplaceGraph from './AgentWorkplaceGraph';

const API_BASE = 'http://localhost:8000/api';

const FALLBACK_PLACEHOLDERS = [
  'active_roster',
  'agent_id',
  'agent_name',
  'allowed_subagents',
  'allowed_tools',
  'boundaries',
  'context_artifacts',
  'context_notes',
  'current_datetime',
  'current_plan',
  'default_subagent_budget',
  'expected_output',
  'long_term_facts',
  'max_parallel_subagents',
  'objective',
  'project_rules',
  'semantic_memory',
  'session_artifacts',
  'skills_prompt',
  'sources_block',
  'user_instructions',
  'workspace_name',
  'workspace_path',
];

const FALLBACK_TOOLS = [
  { id: 'read_file', name: 'Read File', category: 'File Operations', privilege: 'read_only', description: 'Read 1-indexed line ranges from files in the active workspace.' },
  { id: 'list_dir', name: 'List Directory', category: 'File Operations', privilege: 'read_only', description: 'List files and subdirectories in the active workspace with noise pruning.' },
  { id: 'create_file', name: 'Create File', category: 'File Operations', privilege: 'execution', description: 'Create new files with designated code content.' },
  { id: 'replace_content', name: 'Edit / Replace File', category: 'File Operations', privilege: 'execution', description: 'Targeted search-and-replace edits in existing files with ambiguity checks.' },
  { id: 'grep_search', name: 'Grep Code Search', category: 'Codebase Search', privilege: 'read_only', description: 'Search workspace files using regular expressions and file globs.' },
  { id: 'semantic_code_search', name: 'Semantic Code Search', category: 'Codebase Search', privilege: 'read_only', description: 'Find components, functions, or files using workspace-scoped vector embeddings.' },
  { id: 'index_project_codebase', name: 'Index Codebase', category: 'Codebase Search', privilege: 'system', description: 'Re-index active workspace files into its scoped ChromaDB vector collection.' },
  { id: 'run_terminal_command', name: 'Terminal Command Execution', category: 'Terminal', privilege: 'execution', description: 'Execute terminal commands, tests, builds, and scripts with approval guards.' },
  { id: 'web_search', name: 'Live Web Search', category: 'Internet Search', privilege: 'read_only', description: 'Search the live web via Tavily, Brave, SearXNG, DuckDuckGo, or Wikipedia.' },
  { id: 'web_fetch', name: 'Fetch Web Page', category: 'Internet Search', privilege: 'read_only', description: 'Fetch and extract readable text from public HTTP(S) pages with SSRF protection.' },
  { id: 'write_artifact', name: 'Write Artifact', category: 'Artifacts', privilege: 'artifact', description: 'Save large notes, tables, or reports to the thread scratchpad.' },
  { id: 'read_artifact', name: 'Read Artifact', category: 'Artifacts', privilege: 'artifact', description: 'Read line ranges from a previously saved thread artifact.' },
  { id: 'list_artifacts', name: 'List Artifacts', category: 'Artifacts', privilege: 'artifact', description: 'List all saved artifacts in the current thread scratchpad.' },
  { id: 'get_current_time', name: 'Current Date & Time', category: 'System', privilege: 'system', description: 'Fetch the current local date, time, and day of the week directly.' },
  { id: 'save_plan', name: 'Save Execution Plan', category: 'Planning', privilege: 'planning', description: 'Create or update a structured multi-step execution plan before delegating work.' },
];

const PRESET_TEMPLATES = [
  {
    id: 'devops_engineer',
    name: 'DevOpsEngineer',
    title: 'Build & Terminal Automation Specialist',
    description: 'Runs builds, executes automated test suites, inspects runtime environments, and reports exact exit codes.',
    execution_mode: 'worker',
    prompt_md: `You are {{agent_name}} operating in workspace {{workspace_name}}.
Your job is to run tests, inspect build outputs, and diagnose failures accurately.

Guidelines:
1. Run terminal commands explicitly requested for the objective: {{objective}}
2. Report exact exit codes, stdout, and stderr without guessing.
3. Save long command logs with \`write_artifact\` and return concise root-cause findings.`,
    allowed_tools: ['list_dir', 'read_file', 'run_terminal_command', 'write_artifact'],
    allowed_subagents: [],
    allow_direct_execution: true,
    require_plan_first: 'never',
    max_delegation_depth: 0,
    icon: 'Terminal',
    color: '#10b981',
  },
  {
    id: 'documentation_writer',
    name: 'DocumentationWriter',
    title: 'Technical Documentation Specialist',
    description: 'Reads codebase implementations and writes structured markdown documentation, API references, and guides.',
    execution_mode: 'worker',
    prompt_md: `You are {{agent_name}} working on {{workspace_name}}.
Inspect the implementation thoroughly before writing documentation.

Guidelines:
1. Verify symbols, file paths, and flags with \`list_dir\`, \`grep_search\`, and \`read_file\`.
2. Update documentation cleanly using \`create_file\`, \`replace_content\`, or \`write_artifact\`.
3. Keep prose direct, accurate, and grounded in actual code.`,
    allowed_tools: ['list_dir', 'grep_search', 'read_file', 'create_file', 'replace_content', 'write_artifact'],
    allowed_subagents: [],
    allow_direct_execution: true,
    require_plan_first: 'never',
    max_delegation_depth: 0,
    icon: 'Code',
    color: '#00E5FF',
  },
  {
    id: 'domain_supervisor',
    name: 'DomainSupervisor',
    title: 'Sub-Supervisor Coordinator',
    description: 'Plans domain-scoped engineering work and delegates isolated tasks to specialist workers.',
    execution_mode: 'supervisor',
    prompt_md: `You are {{agent_name}}, a domain supervisor inside {{workspace_name}}.
Plan focused sub-tasks and delegate execution to your permitted specialists ({{allowed_subagents}}).

Guidelines:
1. Keep delegation scopes clear and non-overlapping.
2. Review worker summaries and artifacts before synthesizing a concise final report.
3. Never fabricate file paths or test results.`,
    allowed_tools: ['read_artifact', 'list_artifacts'],
    allowed_subagents: ['codebase_explorer', 'coder'],
    allow_direct_execution: false,
    require_plan_first: 'adaptive',
    max_delegation_depth: 1,
    icon: 'Cpu',
    color: '#22d3ee',
  },
];

const PRIVILEGE_STYLES = {
  read_only: { label: 'read_only', cls: 'border-white/15 bg-white/[0.05] text-zinc-300' },
  planning: { label: 'planning', cls: 'border-cyan-500/35 bg-cyan-500/10 text-cyan-300' },
  artifact: { label: 'artifact', cls: 'border-teal-500/35 bg-teal-500/10 text-teal-300' },
  execution: { label: 'execution', cls: 'border-amber-500/40 bg-amber-500/10 text-amber-300' },
  system: { label: 'system', cls: 'border-zinc-500/40 bg-zinc-700/30 text-zinc-200' },
};

function slugifyAgentId(raw) {
  let clean = String(raw || '')
    .trim()
    .replace(/([a-z0-9])([A-Z])/g, '$1_$2')
    .replace(/([A-Z]+)([A-Z][a-z])/g, '$1_$2')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '');
  if (!clean) return '';
  if (!/^[a-z]/.test(clean)) clean = `agent_${clean}`;
  clean = clean.slice(0, 52);
  if (clean.length === 1) clean = `${clean}_1`;
  return clean;
}

function normalizeAgentToDraft(agent) {
  const isNew = Boolean(agent?.isNew);
  const rawTemp =
    agent?.llm && 'temperature' in agent.llm
      ? agent.llm.temperature
      : 'temperature' in (agent || {})
        ? agent.temperature
        : null;
  const parsedTemp =
    rawTemp === null || rawTemp === undefined || rawTemp === ''
      ? null
      : Number.isFinite(Number(rawTemp))
        ? Number(rawTemp)
        : null;

  const mode = agent?.execution_mode || 'worker';
  const defaultDepth = mode === 'supervisor' ? 2 : 0;

  return {
    isNew,
    is_builtin: Boolean(agent?.is_builtin ?? agent?.is_system),
    id: agent?.id || '',
    idTouched: !isNew,
    version: agent?.version || '1.0.0',
    name: agent?.name || '',
    title: agent?.title || '',
    description: agent?.description || '',
    execution_mode: mode,
    aliasesText: Array.isArray(agent?.aliases) ? agent.aliases.join(', ') : '',
    enabled: agent?.enabled !== false,
    ui: {
      icon: agent?.ui?.icon || agent?.icon || 'Bot',
      color: agent?.ui?.color || agent?.color || '#00E5FF',
    },
    llm: {
      provider: agent?.llm?.provider || '9router',
      model: agent?.llm?.model ?? agent?.model ?? '',
      temperature: parsedTemp,
      reasoning_effort: agent?.llm?.reasoning_effort ?? agent?.reasoning_effort ?? null,
      fallback_model: agent?.llm?.fallback_model ?? agent?.fallback_model ?? null,
    },
    planning_policy: {
      require_plan_first: agent?.planning_policy?.require_plan_first || (mode === 'supervisor' ? 'adaptive' : 'never'),
      require_human_approval: Boolean(agent?.planning_policy?.require_human_approval),
      max_plan_steps: Number(agent?.planning_policy?.max_plan_steps ?? 6),
    },
    guardrails: {
      max_steps: Number(agent?.guardrails?.max_steps ?? 12),
      max_retries_per_task: Number(agent?.guardrails?.max_retries_per_task ?? 2),
      timeout_seconds: Number(agent?.guardrails?.timeout_seconds ?? 120),
      allow_direct_execution: Boolean(agent?.guardrails?.allow_direct_execution),
      max_delegation_depth: Number(agent?.guardrails?.max_delegation_depth ?? defaultDepth),
    },
    capabilities: {
      allowed_tools: [...(agent?.capabilities?.allowed_tools || agent?.tools || [])],
      allowed_subagents: [...(agent?.capabilities?.allowed_subagents || agent?.allowed_subagents || [])],
    },
    context_policy: {
      pass_full_history: Boolean(agent?.context_policy?.pass_full_history),
      offload_raw_outputs_to_artifacts: agent?.context_policy?.offload_raw_outputs_to_artifacts !== false,
      offload_threshold_chars: Number(agent?.context_policy?.offload_threshold_chars ?? 6000),
    },
    prompt_md: agent?.prompt_md ?? agent?.system_prompt ?? '',
  };
}

function buildBundlePayload(draft) {
  const aliases = String(draft.aliasesText || '')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);

  return {
    config: {
      id: String(draft.id || '').trim(),
      version: String(draft.version || '1.0.0').trim() || '1.0.0',
      name: String(draft.name || '').trim(),
      title: String(draft.title || '').trim(),
      description: String(draft.description || '').trim(),
      execution_mode: draft.execution_mode,
      aliases,
      enabled: Boolean(draft.enabled),
      is_builtin: Boolean(draft.is_builtin),
      ui: {
        icon: draft.ui?.icon || 'Bot',
        color: draft.ui?.color || '#00E5FF',
      },
      llm: {
        provider: draft.llm?.provider || '9router',
        model: String(draft.llm?.model || '').trim(),
        temperature: draft.llm?.temperature === null || draft.llm?.temperature === '' ? null : Number(draft.llm.temperature),
        reasoning_effort: draft.llm?.reasoning_effort || null,
        fallback_model: draft.llm?.fallback_model ? String(draft.llm.fallback_model).trim() : null,
      },
      planning_policy: {
        require_plan_first: draft.planning_policy?.require_plan_first || 'never',
        require_human_approval: Boolean(draft.planning_policy?.require_human_approval),
        max_plan_steps: Number.isNaN(parseInt(draft.planning_policy?.max_plan_steps, 10))
          ? 6
          : parseInt(draft.planning_policy?.max_plan_steps, 10),
      },
      guardrails: {
        max_steps: Number.isNaN(parseInt(draft.guardrails?.max_steps, 10))
          ? 12
          : parseInt(draft.guardrails?.max_steps, 10),
        max_retries_per_task: Number.isNaN(parseInt(draft.guardrails?.max_retries_per_task, 10))
          ? 2
          : parseInt(draft.guardrails?.max_retries_per_task, 10),
        timeout_seconds: Number.isNaN(parseInt(draft.guardrails?.timeout_seconds, 10))
          ? 120
          : parseInt(draft.guardrails?.timeout_seconds, 10),
        allow_direct_execution: Boolean(draft.guardrails?.allow_direct_execution),
        max_delegation_depth: Number.isNaN(parseInt(draft.guardrails?.max_delegation_depth, 10))
          ? 0
          : parseInt(draft.guardrails?.max_delegation_depth, 10),
      },
      capabilities: {
        allowed_tools: [...(draft.capabilities?.allowed_tools || [])],
        allowed_subagents: [...(draft.capabilities?.allowed_subagents || [])],
      },
      context_policy: {
        pass_full_history: Boolean(draft.context_policy?.pass_full_history),
        offload_raw_outputs_to_artifacts: Boolean(draft.context_policy?.offload_raw_outputs_to_artifacts),
        offload_threshold_chars: Number.isNaN(parseInt(draft.context_policy?.offload_threshold_chars, 10))
          ? 6000
          : parseInt(draft.context_policy?.offload_threshold_chars, 10),
      },
    },
    prompt_md: draft.prompt_md || '',
  };
}

const ADVANCED_ERROR_FIELD_PREFIXES = [
  'guardrails',
  'planning_policy',
  'context_policy',
  'llm.fallback_model',
  'llm.temperature',
  'execution_mode',
  'title',
  'aliases',
];

const ADVANCED_ERROR_CODES = new Set([
  'SUPERVISOR_EXECUTION_TOOL',
  'INVALID_TEMPERATURE',
  'INVALID_GUARDRAILS',
]);

function hasAdvancedValidationError(issues = []) {
  return issues.some((issue) => {
    const field = String(issue?.field || '').toLowerCase();
    const code = String(issue?.code || '').toUpperCase();
    if (ADVANCED_ERROR_CODES.has(code)) return true;
    return ADVANCED_ERROR_FIELD_PREFIXES.some(
      (prefix) => field === prefix || field.startsWith(`${prefix}.`)
    );
  });
}

function countAdvancedOverrides(draft) {
  let count = 0;
  if (draft.llm?.fallback_model) count += 1;
  if (draft.llm?.temperature !== null && draft.llm?.temperature !== undefined) count += 1;
  if (draft.planning_policy?.require_human_approval) count += 1;
  if (draft.guardrails?.allow_direct_execution) count += 1;
  if (Number(draft.guardrails?.max_steps) !== 12) count += 1;
  if (Number(draft.guardrails?.timeout_seconds) !== 120) count += 1;
  if (Number(draft.guardrails?.max_retries_per_task) !== 2) count += 1;
  if (draft.context_policy?.pass_full_history) count += 1;
  if (!draft.context_policy?.offload_raw_outputs_to_artifacts) count += 1;
  return count;
}

function Toggle({ isChecked, onChange, label, isDisabled = false, testId }) {
  return (
    <AriaSwitch
      isSelected={isChecked}
      onChange={onChange}
      isDisabled={isDisabled}
      aria-label={label}
      data-testid={testId}
      className={`group inline-flex items-center select-none focus:outline-none ${
        isDisabled ? 'cursor-not-allowed opacity-45' : 'cursor-pointer'
      }`}
    >
      {({ isSelected, isFocusVisible }) => (
        <span
          data-checked={isSelected ? 'true' : 'false'}
          className={`relative inline-flex h-5 w-9 shrink-0 items-center rounded-full border transition-colors duration-150 ease-in-out ${
            isFocusVisible ? 'ring-2 ring-cyan-400 ring-offset-1 ring-offset-[#14161d]' : ''
          } ${
            isSelected
              ? 'bg-emerald-600 border-emerald-400/80'
              : 'bg-[#1f222d] border-zinc-500'
          }`}
        >
          <span
            className={`pointer-events-none inline-block h-3.5 w-3.5 transform rounded-full shadow-sm transition duration-150 ease-in-out ${
              isSelected ? 'translate-x-[18px] bg-white' : 'translate-x-[2px] bg-zinc-300'
            }`}
          />
        </span>
      )}
    </AriaSwitch>
  );
}

function AgentWorkplaceModal({ onClose, models = [], initialAgent = null }) {
  const [agents, setAgents] = useState([]);
  const [availableTools, setAvailableTools] = useState([]);
  const [allowedPlaceholders, setAllowedPlaceholders] = useState(FALLBACK_PLACEHOLDERS);
  const [isLoading, setIsLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [editingAgent, setEditingAgent] = useState(initialAgent);
  const [statusMessage, setStatusMessage] = useState('');
  const [confirmingReset, setConfirmingReset] = useState(false);
  const [isResetting, setIsResetting] = useState(false);

  const [reloadTick, setReloadTick] = useState(0);

  useEffect(() => {
    let cancelled = false;
    Promise.all([fetch(`${API_BASE}/agents`), fetch(`${API_BASE}/tools`)])
      .then(async ([agentsRes, toolsRes]) => {
        if (!agentsRes.ok) {
          throw new Error(`Failed to fetch agents (HTTP ${agentsRes.status}).`);
        }
        const [agentsJson, toolsJson] = await Promise.all([
          agentsRes.json(),
          toolsRes.ok ? toolsRes.json() : Promise.resolve({ data: [] }),
        ]);
        if (cancelled) return;
        if (Array.isArray(agentsJson?.data)) {
          setAgents(agentsJson.data);
        }
        if (Array.isArray(agentsJson?.allowed_placeholders) && agentsJson.allowed_placeholders.length > 0) {
          setAllowedPlaceholders(agentsJson.allowed_placeholders);
        }
        if (Array.isArray(toolsJson?.data) && toolsJson.data.length > 0) {
          setAvailableTools(toolsJson.data);
        }
      })
      .catch((err) => {
        console.error('Failed to load workplace data', err);
        if (!cancelled) {
          setLoadError(err?.message || 'Unable to load agent bundles from backend.');
        }
      })
      .finally(() => {
        if (!cancelled) setIsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [reloadTick]);

  const handleRetryLoad = () => {
    setIsLoading(true);
    setLoadError('');
    setReloadTick((t) => t + 1);
  };

  // Escape dismissal on roster modal (drawer handles its own Escape)
  useEffect(() => {
    if (editingAgent) return undefined;
    const onKeyDown = (e) => {
      if (e.key === 'Escape') {
        if (confirmingReset) {
          setConfirmingReset(false);
        } else {
          onClose?.();
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [editingAgent, confirmingReset, onClose]);

  const showNotice = (msg) => {
    setStatusMessage(msg);
    setTimeout(() => {
      setStatusMessage((curr) => (curr === msg ? '' : curr));
    }, 3200);
  };

  const handleToggleEnabled = async (agent) => {
    const nextEnabled = !agent.enabled;
    try {
      const res = await fetch(`${API_BASE}/agents/${agent.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: nextEnabled }),
      });
      if (!res.ok) return;
      const json = await res.json();
      setAgents((prev) =>
        prev.map((a) => (a.id === agent.id ? json?.data || { ...a, enabled: nextEnabled } : a))
      );
    } catch (err) {
      console.error('Toggle agent failed', err);
    }
  };

  const handleConfirmResetBuiltins = async () => {
    setIsResetting(true);
    try {
      const res = await fetch(`${API_BASE}/agents/reset`, { method: 'POST' });
      const data = await res.json();
      if (res.ok && Array.isArray(data?.data)) {
        setAgents(data.data);
        setConfirmingReset(false);
        showNotice('Built-in agents restored. Custom agents were preserved.');
      } else {
        setLoadError(data?.detail || 'Failed to restore built-in agents.');
      }
    } catch (err) {
      console.error('Reset built-ins failed', err);
      setLoadError('Backend unreachable while restoring built-in agents.');
    } finally {
      setIsResetting(false);
    }
  };

  const handleSavedBundle = (savedAgent, isNew) => {
    setAgents((prev) => {
      if (isNew || !prev.some((a) => a.id === savedAgent.id)) {
        return [...prev, savedAgent];
      }
      return prev.map((a) => (a.id === savedAgent.id ? savedAgent : a));
    });
    if (initialAgent) {
      onClose?.();
    } else {
      setEditingAgent(null);
      showNotice(isNew ? `Created agent bundle '${savedAgent.id}'.` : `Saved agent bundle '${savedAgent.id}'.`);
    }
  };

  const handleDeletedBundle = (deletedId) => {
    setAgents((prev) => prev.filter((a) => a.id !== deletedId));
    if (initialAgent) {
      onClose?.();
    } else {
      setEditingAgent(null);
      showNotice(`Deleted custom agent '${deletedId}'.`);
    }
  };

  const startCreateNew = () => {
    setConfirmingReset(false);
    setEditingAgent({
      isNew: true,
      is_builtin: false,
      id: '',
      name: '',
      title: '',
      description: '',
      execution_mode: 'worker',
      enabled: true,
      llm: {
        provider: '9router',
        model: '',
        temperature: null,
        reasoning_effort: null,
        fallback_model: null,
      },
      planning_policy: {
        require_plan_first: 'never',
        require_human_approval: false,
        max_plan_steps: 6,
      },
      guardrails: {
        max_steps: 12,
        max_retries_per_task: 2,
        timeout_seconds: 120,
        allow_direct_execution: false,
        max_delegation_depth: 0,
      },
      capabilities: {
        allowed_tools: ['list_dir', 'grep_search', 'read_file'],
        allowed_subagents: [],
      },
      context_policy: {
        pass_full_history: false,
        offload_raw_outputs_to_artifacts: true,
        offload_threshold_chars: 6000,
      },
      prompt_md: '',
      ui: { icon: 'Bot', color: '#00E5FF' },
    });
  };

  const activeCount = agents.filter((a) => a.enabled).length;
  const supervisorCount = agents.filter((a) => (a.execution_mode || 'worker') === 'supervisor').length;
  const workerCount = agents.filter((a) => (a.execution_mode || 'worker') === 'worker').length;
  const postCount = agents.filter((a) => a.execution_mode === 'post_processor').length;

  // Dedicated right-side hybrid Agent Bundle Editor Drawer
  if (editingAgent) {
    const handleCloseDrawer = () => {
      if (initialAgent) {
        onClose?.();
      } else {
        setEditingAgent(null);
      }
    };

    return (
      <div
        className="fixed inset-0 bg-black/75 z-[60] flex justify-end animate-in fade-in duration-150"
        onClick={handleCloseDrawer}
        role="dialog"
        aria-modal="true"
        aria-labelledby="agent-editor-title"
        data-testid="agent-editor-drawer"
      >
        <div
          className="w-full max-w-3xl h-full bg-[#14161d] border-l border-white/[0.1] shadow-2xl shadow-black/80 flex flex-col overflow-hidden animate-in slide-in-from-right duration-200"
          onClick={(e) => e.stopPropagation()}
        >
          <AgentEditorForm
            key={editingAgent.isNew ? 'new-agent' : editingAgent.id}
            initialData={editingAgent}
            allAgents={agents}
            availableTools={availableTools.length > 0 ? availableTools : FALLBACK_TOOLS}
            allowedPlaceholders={allowedPlaceholders}
            models={models}
            onSaved={handleSavedBundle}
            onDeleted={handleDeletedBundle}
            onCancel={handleCloseDrawer}
          />
        </div>
      </div>
    );
  }

  // Full Workplace Roster & Hierarchy Topology Modal
  return (
    <div
      className="fixed inset-0 bg-black/75 z-[60] flex items-center justify-center p-3 sm:p-6 animate-in fade-in duration-150"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-labelledby="workplace-modal-title"
      data-testid="agent-workplace-modal"
    >
      <div
        className="w-full max-w-6xl h-[90vh] max-h-[880px] bg-[#14161d] border border-white/[0.1] rounded-2xl shadow-2xl shadow-black/80 flex flex-col overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Modal Header */}
        <div className="flex items-center justify-between px-6 py-3.5 border-b border-white/[0.08] bg-[#14161d] shrink-0">
          <div className="flex flex-col gap-0.5">
            <h1 id="workplace-modal-title" className="text-sm font-semibold text-zinc-100 flex items-center gap-2">
              <span className="text-zinc-400 font-mono text-xs" aria-hidden="true">&gt;_</span>
              Multi-Agent Workplace Roster
            </h1>
            <span className="text-xs text-zinc-400">
              {activeCount} / {agents.length} enabled ({supervisorCount} supervisor, {workerCount} worker, {postCount} post-processor)
            </span>
          </div>
          <button
            type="button"
            aria-label="Close"
            className="p-1.5 text-zinc-400 hover:text-zinc-100 hover:bg-white/10 rounded-lg transition-colors cursor-pointer focus-visible:outline-2 focus-visible:outline-cyan-400"
            onClick={onClose}
          >
            <X size={16} />
          </button>
        </div>

        {statusMessage && (
          <div
            role="status"
            aria-live="polite"
            className="flex items-center gap-2 px-6 py-2.5 bg-emerald-500/10 border-b border-emerald-500/25 text-emerald-300 text-xs font-medium shrink-0"
          >
            <Check size={14} aria-hidden="true" /> {statusMessage}
          </div>
        )}

        {confirmingReset && (
          <div
            role="alert"
            data-testid="reset-builtins-confirm"
            className="flex flex-wrap items-center justify-between gap-3 px-6 py-3 bg-amber-500/10 border-b border-amber-500/30 text-amber-200 text-xs shrink-0"
          >
            <div className="flex items-center gap-2">
              <AlertTriangle size={14} className="text-amber-400 shrink-0" aria-hidden="true" />
              <span>Restore built-in agent bundles to factory defaults? Custom agents will be preserved.</span>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setConfirmingReset(false)}
                disabled={isResetting}
                className="px-3 py-1.5 text-xs font-medium text-zinc-200 bg-[#14161d] border border-white/15 rounded-lg hover:bg-white/10 cursor-pointer focus-visible:outline-2 focus-visible:outline-cyan-400"
              >
                Cancel
              </button>
              <button
                type="button"
                data-testid="confirm-reset-builtins-button"
                onClick={handleConfirmResetBuiltins}
                disabled={isResetting}
                className="px-3 py-1.5 text-xs font-semibold text-zinc-900 bg-amber-300 hover:bg-amber-200 rounded-lg cursor-pointer disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-cyan-400"
              >
                {isResetting ? 'Restoring...' : 'Confirm Reset Built-ins'}
              </button>
            </div>
          </div>
        )}

        {/* Body: Topology Graph + Semantic Agent Directory */}
        <div className="flex-1 overflow-y-auto overflow-x-hidden custom-scrollbar bg-[#0d0e12] p-5 sm:p-6 space-y-5">
          <div className="flex flex-col sm:flex-row flex-wrap items-start sm:items-center justify-between gap-3 pb-4 border-b border-white/[0.08]">
            <p className="text-xs text-zinc-400" data-testid="roster-subtitle">
              Select any node in the hierarchy graph or list below to inspect{' '}
              <code className="font-mono text-[11px] text-zinc-200 bg-white/[0.06] px-1.5 py-0.5 rounded border border-white/[0.08]">
                config.json
              </code>
              ,{' '}
              <code className="font-mono text-[11px] text-zinc-200 bg-white/[0.06] px-1.5 py-0.5 rounded border border-white/[0.08]">
                prompt.md
              </code>
              , delegation targets, and guardrails.
            </p>
            <div className="flex items-center gap-2 flex-wrap">
              <button
                type="button"
                data-testid="reset-builtins-button"
                className="flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-zinc-200 bg-white/[0.05] border border-white/15 rounded-lg hover:bg-white/10 transition-colors cursor-pointer focus-visible:outline-2 focus-visible:outline-cyan-400"
                onClick={() => setConfirmingReset(true)}
                title="Restore built-in agents without deleting custom bundles"
              >
                <RotateCcw size={13} aria-hidden="true" /> Reset Built-ins
              </button>
              <button
                type="button"
                data-testid="new-agent-button"
                className="flex items-center gap-1.5 px-3.5 py-1.5 text-xs font-semibold text-zinc-900 bg-zinc-200 hover:bg-white rounded-lg transition-colors cursor-pointer focus-visible:outline-2 focus-visible:outline-cyan-400"
                onClick={startCreateNew}
              >
                <Plus size={14} strokeWidth={2} aria-hidden="true" /> New Specialist
              </button>
            </div>
          </div>

          {isLoading ? (
            <div className="py-20 text-center text-zinc-400 flex flex-col items-center gap-3 text-xs">
              <div className="w-6 h-6 border-2 border-t-zinc-200 border-white/15 rounded-full animate-spin" aria-hidden="true" />
              <span>Loading agent bundles and tool registry...</span>
            </div>
          ) : loadError ? (
            <div role="alert" className="rounded-xl border border-rose-500/35 bg-rose-500/10 p-5 flex items-center justify-between gap-4 text-xs text-rose-200">
              <div className="flex items-center gap-2.5">
                <AlertTriangle size={16} className="text-rose-400 shrink-0" aria-hidden="true" />
                <span>{loadError}</span>
              </div>
              <button
                type="button"
                onClick={handleRetryLoad}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-rose-500/20 border border-rose-500/35 text-rose-100 hover:bg-rose-500/30 cursor-pointer"
              >
                <RefreshCw size={12} aria-hidden="true" /> Retry
              </button>
            </div>
          ) : agents.length === 0 ? (
            <div className="py-16 text-center rounded-xl border border-white/[0.08] bg-[#14161d] space-y-3">
              <p className="text-xs text-zinc-300">No agent bundles found in the workspace.</p>
              <button
                type="button"
                onClick={startCreateNew}
                className="inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs font-semibold text-zinc-900 bg-zinc-200 hover:bg-white rounded-lg cursor-pointer"
              >
                <Plus size={14} aria-hidden="true" /> Create New Specialist
              </button>
            </div>
          ) : (
            <>
              {/* Interactive Hierarchical Topology Graph */}
              <div className="h-[400px] sm:h-[440px] w-full">
                <AgentWorkplaceGraph
                  agents={agents}
                  handleToggleEnabled={handleToggleEnabled}
                  handleEditAgent={setEditingAgent}
                  onSelectAgent={setEditingAgent}
                />
              </div>

              {/* Accessible Semantic Roster Directory */}
              <section aria-labelledby="agent-directory-heading" className="space-y-2.5">
                <h2 id="agent-directory-heading" className="text-xs font-semibold text-zinc-300 uppercase tracking-wider">
                  Configured Agent Bundles ({agents.length})
                </h2>
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
                  {agents.map((agent) => {
                    const mode = agent.execution_mode || 'worker';
                    const subCount = (agent.capabilities?.allowed_subagents || agent.allowed_subagents || []).length;
                    const toolCount = (agent.capabilities?.allowed_tools || agent.tools || []).length;
                    const tempVal =
                      agent.llm && 'temperature' in agent.llm ? agent.llm.temperature : agent.temperature;
                    const isBuiltin = Boolean(agent.is_builtin ?? agent.is_system);

                    return (
                      <div
                        key={agent.id}
                        data-testid={`roster-card-${agent.id}`}
                        className={`rounded-xl border p-3.5 flex flex-col justify-between gap-3 transition-colors ${
                          agent.enabled
                            ? 'bg-[#14161d] border-white/[0.09]'
                            : 'bg-[#111218] border-white/[0.05] opacity-65'
                        }`}
                      >
                        <div className="space-y-1.5">
                          <div className="flex items-start justify-between gap-2">
                            <div className="min-w-0">
                              <div className="flex items-center gap-1.5 flex-wrap">
                                <span className="text-xs font-semibold text-zinc-100 truncate">{agent.name}</span>
                                <span className="text-[10px] font-mono px-1.5 py-0.5 rounded border border-white/15 bg-white/[0.05] text-zinc-300">
                                  {mode}
                                </span>
                                {isBuiltin && (
                                  <span className="text-[10px] font-mono px-1.5 py-0.5 rounded border border-white/10 text-zinc-400">
                                    built-in
                                  </span>
                                )}
                              </div>
                              <div className="text-[11px] font-mono text-zinc-400 truncate mt-0.5">{agent.id}</div>
                            </div>
                            <Toggle
                              isChecked={agent.enabled !== false}
                              onChange={() => handleToggleEnabled(agent)}
                              label={`Enable ${agent.name}`}
                            />
                          </div>
                          {agent.title && <p className="text-xs text-zinc-300 line-clamp-1">{agent.title}</p>}
                        </div>

                        <div className="flex items-center justify-between gap-2 pt-2 border-t border-white/[0.08] text-[11px] font-mono text-zinc-400">
                          <span className="truncate">
                            {mode === 'supervisor' ? `${subCount} sub / ${toolCount} tools` : `${toolCount} tools`} ·{' '}
                            {tempVal === null || tempVal === undefined ? 'temp: default' : `temp: ${Number(tempVal).toFixed(2)}`}
                          </span>
                          <button
                            type="button"
                            data-testid={`edit-agent-${agent.id}`}
                            onClick={() => setEditingAgent(agent)}
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-xs font-sans font-medium text-zinc-200 bg-white/[0.06] hover:bg-white/15 border border-white/10 cursor-pointer shrink-0 focus-visible:outline-2 focus-visible:outline-cyan-400"
                          >
                            <Edit2 size={11} aria-hidden="true" /> Edit
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </section>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

function AgentEditorForm({
  initialData,
  allAgents,
  availableTools,
  allowedPlaceholders,
  models,
  onSaved,
  onDeleted,
  onCancel,
}) {
  const [draft, setDraft] = useState(() => normalizeAgentToDraft(initialData));
  const [hasEdited, setHasEdited] = useState(false);
  const [promptTouched, setPromptTouched] = useState(() => !initialData?.isNew);
  const [validationRequested, setValidationRequested] = useState(false);
  const [validationState, setValidationState] = useState({ status: 'idle', issues: [], detail: '' });
  const [isSaving, setIsSaving] = useState(false);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [isDeleting, setIsDeleting] = useState(false);

  const [showAdvanced, setShowAdvanced] = useState(false);
  const [showRawFiles, setShowRawFiles] = useState(false);
  const [wrapRawFiles, setWrapRawFiles] = useState(true);
  const [rawFiles, setRawFiles] = useState(null);
  const [rawFilesLoading, setRawFilesLoading] = useState(false);
  const [rawFilesError, setRawFilesError] = useState('');
  const [copiedFile, setCopiedFile] = useState('');

  const promptRef = useRef(null);
  const errorSummaryRef = useRef(null);
  const validateAbortRef = useRef(null);
  const validateTimerRef = useRef(null);

  const cancelPendingValidation = useCallback(() => {
    if (validateTimerRef.current) {
      clearTimeout(validateTimerRef.current);
      validateTimerRef.current = null;
    }
    if (validateAbortRef.current) {
      validateAbortRef.current.abort();
      validateAbortRef.current = null;
    }
  }, []);

  const updateDraft = useCallback((updater) => {
    setHasEdited(true);
    setDraft((prev) => (typeof updater === 'function' ? updater(prev) : updater));
  }, []);

  // Escape dismissal for editor drawer
  useEffect(() => {
    const onKeyDown = (e) => {
      if (e.key === 'Escape') {
        if (confirmingDelete) {
          setConfirmingDelete(false);
        } else {
          onCancel?.();
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [confirmingDelete, onCancel]);

  const runDryRunValidation = useCallback(async (currentDraft, focusOnError = false) => {
    cancelPendingValidation();
    const controller = new AbortController();
    validateAbortRef.current = controller;

    setValidationState((prev) => ({ ...prev, status: 'checking' }));
    const payload = buildBundlePayload(currentDraft);

    try {
      const res = await fetch(`${API_BASE}/agents/validate`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: controller.signal,
        body: JSON.stringify(payload),
      });
      const json = await res.json();
      if (res.ok && json?.valid !== false) {
        setValidationState({ status: 'valid', issues: [], detail: '' });
        return { valid: true, issues: [] };
      }
      const issues = Array.isArray(json?.issues)
        ? json.issues
        : [{ code: 'VALIDATION_ERROR', field: 'config', agent_id: payload.config.id, message: json?.detail || 'Validation failed.' }];
      if (hasAdvancedValidationError(issues)) {
        setShowAdvanced(true);
      }
      setValidationState({
        status: 'invalid',
        issues,
        detail: json?.detail || `Validation failed with ${issues.length} issue(s).`,
      });
      if (focusOnError) {
        setTimeout(() => errorSummaryRef.current?.focus(), 20);
      }
      return { valid: false, issues };
    } catch (err) {
      if (err?.name === 'AbortError') return null;
      setValidationState({
        status: 'invalid',
        issues: [{ code: 'NETWORK_ERROR', field: 'api', agent_id: payload.config.id, message: 'Unable to reach /api/agents/validate.' }],
        detail: 'Unable to reach validation endpoint.',
      });
      return { valid: false, issues: [] };
    }
  }, [cancelPendingValidation]);

  // Debounced live dry-run validation after user edits.
  // Never auto-validate a freshly opened blank New Specialist form before prompt is touched or Validate/Save is clicked.
  useEffect(() => {
    if (!hasEdited) return undefined;
    if (draft.isNew && !promptTouched && !validationRequested && !String(draft.prompt_md || '').trim()) {
      return undefined;
    }
    validateTimerRef.current = setTimeout(() => {
      validateTimerRef.current = null;
      runDryRunValidation(draft, false);
    }, 320);
    return () => {
      if (validateTimerRef.current) {
        clearTimeout(validateTimerRef.current);
        validateTimerRef.current = null;
      }
    };
  }, [draft, hasEdited, promptTouched, validationRequested, runDryRunValidation]);

  useEffect(() => {
    return () => {
      cancelPendingValidation();
    };
  }, [cancelPendingValidation]);

  const handleOpenRawFiles = async () => {
    if (showRawFiles) {
      setShowRawFiles(false);
      return;
    }
    setShowRawFiles(true);
    if (rawFiles || draft.isNew) return;
    setRawFilesLoading(true);
    setRawFilesError('');
    try {
      const res = await fetch(`${API_BASE}/agents/${encodeURIComponent(draft.id)}/files`);
      const json = await res.json();
      if (!res.ok) {
        throw new Error(json?.detail || `HTTP ${res.status}`);
      }
      setRawFiles(json);
    } catch (err) {
      setRawFilesError(err?.message || 'Unable to load raw bundle files.');
    } finally {
      setRawFilesLoading(false);
    }
  };

  const handleCopyText = async (key, text) => {
    try {
      await navigator.clipboard.writeText(text || '');
      setCopiedFile(key);
      setTimeout(() => setCopiedFile(''), 1600);
    } catch {
      // Clipboard API unavailable
    }
  };

  const applyTemplate = (tmpl) => {
    setPromptTouched(true);
    updateDraft((prev) => ({
      ...prev,
      id: prev.isNew ? tmpl.id : prev.id,
      idTouched: prev.isNew ? true : prev.idTouched,
      name: tmpl.name,
      title: tmpl.title,
      description: tmpl.description,
      execution_mode: tmpl.execution_mode,
      prompt_md: tmpl.prompt_md,
      ui: { icon: tmpl.icon, color: tmpl.color },
      llm: { ...prev.llm, temperature: null, reasoning_effort: null },
      planning_policy: { ...prev.planning_policy, require_plan_first: tmpl.require_plan_first },
      guardrails: {
        ...prev.guardrails,
        allow_direct_execution: tmpl.allow_direct_execution,
        max_delegation_depth: tmpl.max_delegation_depth,
      },
      capabilities: {
        allowed_tools: [...tmpl.allowed_tools],
        allowed_subagents: [...tmpl.allowed_subagents].filter((sid) => sid !== (prev.isNew ? tmpl.id : prev.id)),
      },
    }));
  };

  const handleModeChange = (nextMode) => {
    updateDraft((prev) => {
      const nextSubagents = nextMode === 'post_processor' ? [] : prev.capabilities.allowed_subagents;
      const nextDepth =
        nextMode === 'supervisor'
          ? Math.max(1, prev.guardrails.max_delegation_depth || 0)
          : nextMode === 'post_processor'
            ? 0
            : prev.guardrails.max_delegation_depth;
      const nextPlan =
        nextMode === 'post_processor'
          ? 'never'
          : nextMode === 'supervisor' && prev.planning_policy.require_plan_first === 'never'
            ? 'adaptive'
            : prev.planning_policy.require_plan_first;
      return {
        ...prev,
        execution_mode: nextMode,
        planning_policy: { ...prev.planning_policy, require_plan_first: nextPlan },
        guardrails: { ...prev.guardrails, max_delegation_depth: nextDepth },
        capabilities: { ...prev.capabilities, allowed_subagents: nextSubagents },
      };
    });
  };

  const toggleTool = (toolId) => {
    updateDraft((prev) => {
      const current = prev.capabilities.allowed_tools;
      const next = current.includes(toolId)
        ? current.filter((t) => t !== toolId)
        : [...current, toolId];
      return {
        ...prev,
        capabilities: { ...prev.capabilities, allowed_tools: next },
      };
    });
  };

  const toggleSubagent = (subId) => {
    updateDraft((prev) => {
      const current = prev.capabilities.allowed_subagents;
      const next = current.includes(subId)
        ? current.filter((id) => id !== subId)
        : [...current, subId];
      return {
        ...prev,
        capabilities: { ...prev.capabilities, allowed_subagents: next },
      };
    });
  };

  const insertPlaceholder = (varName) => {
    setPromptTouched(true);
    const token = `{{${varName}}}`;
    const el = promptRef.current;
    if (el && typeof el.selectionStart === 'number') {
      const start = el.selectionStart;
      const end = el.selectionEnd ?? start;
      const current = draft.prompt_md || '';
      const next = `${current.slice(0, start)}${token}${current.slice(end)}`;
      updateDraft((prev) => ({ ...prev, prompt_md: next }));
      requestAnimationFrame(() => {
        el.focus();
        const cursor = start + token.length;
        el.setSelectionRange(cursor, cursor);
      });
      return;
    }
    updateDraft((prev) => ({
      ...prev,
      prompt_md: prev.prompt_md ? `${prev.prompt_md} ${token}` : token,
    }));
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    cancelPendingValidation();
    setHasEdited(true);
    setPromptTouched(true);
    setValidationRequested(true);
    setIsSaving(true);

    const payload = buildBundlePayload(draft);
    try {
      const endpoint = draft.isNew
        ? `${API_BASE}/agents`
        : `${API_BASE}/agents/${encodeURIComponent(draft.id)}`;
      const method = draft.isNew ? 'POST' : 'PUT';

      const res = await fetch(endpoint, {
        method,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const json = await res.json();

      if (!res.ok) {
        const issues = Array.isArray(json?.issues)
          ? json.issues
          : [
              {
                code: res.status === 409 ? 'DUPLICATE_ID' : 'SAVE_ERROR',
                field: res.status === 409 ? 'id' : 'config',
                agent_id: payload.config.id,
                message: json?.detail || `Save failed (HTTP ${res.status}).`,
              },
            ];
        if (hasAdvancedValidationError(issues)) {
          setShowAdvanced(true);
        }
        setValidationState({
          status: 'invalid',
          issues,
          detail: json?.detail || `Save rejected with ${issues.length} issue(s).`,
        });
        setTimeout(() => errorSummaryRef.current?.focus(), 20);
        return;
      }

      if (json?.data) {
        setValidationState({ status: 'valid', issues: [], detail: '' });
        onSaved(json.data, draft.isNew);
      }
    } catch (err) {
      console.error('Save failed', err);
      setValidationState({
        status: 'invalid',
        issues: [{ code: 'NETWORK_ERROR', field: 'api', agent_id: payload.config.id, message: 'Backend unreachable while saving agent bundle.' }],
        detail: 'Error connecting to backend.',
      });
      setTimeout(() => errorSummaryRef.current?.focus(), 20);
    } finally {
      setIsSaving(false);
    }
  };

  const handleConfirmDelete = async () => {
    cancelPendingValidation();
    setValidationState({ status: 'idle', issues: [], detail: '' });
    setIsDeleting(true);
    try {
      const res = await fetch(`${API_BASE}/agents/${encodeURIComponent(draft.id)}`, {
        method: 'DELETE',
      });
      const json = await res.json();
      if (!res.ok) {
        const issues = Array.isArray(json?.issues)
          ? json.issues
          : [{ code: 'DELETE_BLOCKED', field: 'id', agent_id: draft.id, message: json?.detail || 'Unable to delete agent.' }];
        setValidationState({
          status: 'invalid',
          issues,
          detail: json?.detail || 'Delete blocked by workspace guardrails.',
        });
        setConfirmingDelete(false);
        setTimeout(() => errorSummaryRef.current?.focus(), 20);
        return;
      }
      onDeleted(draft.id);
    } catch {
      setValidationState({
        status: 'invalid',
        issues: [{ code: 'NETWORK_ERROR', field: 'api', agent_id: draft.id, message: 'Backend unreachable while deleting agent.' }],
        detail: 'Error connecting to backend.',
      });
      setConfirmingDelete(false);
    } finally {
      setIsDeleting(false);
    }
  };

  // Merge registered tools with any unknown tools already present in config so they remain visible and removable
  const allTools = [...availableTools];
  draft.capabilities.allowed_tools.forEach((toolId) => {
    if (!allTools.some((t) => t.id === toolId)) {
      allTools.push({
        id: toolId,
        name: toolId,
        category: 'Unknown',
        privilege: 'system',
        description: 'Not present in static tool registry (will fail validation until removed).',
      });
    }
  });

  // Filter out self AND post_processor agents (e.g., Verifier) from worker delegation targets
  const delegateCandidates = allAgents.filter(
    (a) => a.id !== draft.id && (a.execution_mode || 'worker') !== 'post_processor'
  );
  const isSupervisorRestricted =
    draft.execution_mode === 'supervisor' && !draft.guardrails.allow_direct_execution;
  const usesDefaultTemperature = draft.llm.temperature === null;
  const advancedOverrideCount = countAdvancedOverrides(draft);
  const advancedHasError =
    validationState.status === 'invalid' && hasAdvancedValidationError(validationState.issues);
  const modeDisplayLabel =
    draft.execution_mode === 'post_processor' ? 'post-processor' : draft.execution_mode;

  return (
    <form className="flex-1 flex flex-col min-h-0 overflow-hidden" onSubmit={handleSubmit} noValidate>
      {/* Top Bar */}
      <div className="min-h-[54px] px-5 py-2.5 flex items-center justify-between gap-3 border-b border-white/[0.08] bg-[#14161d] shrink-0">
        <div className="flex items-center gap-2.5 min-w-0">
          {draft.isNew ? (
            <Plus size={16} className="text-zinc-300 shrink-0" aria-hidden="true" />
          ) : (
            <Edit2 size={15} className="text-zinc-300 shrink-0" aria-hidden="true" />
          )}
          <div className="flex flex-col min-w-0">
            <h1 id="agent-editor-title" className="text-xs font-semibold text-zinc-100 truncate">
              {draft.isNew ? 'Create New Specialist' : `Agent Bundle: ${draft.name || draft.id}`}
            </h1>
            <span className="text-[11px] font-mono text-zinc-400 truncate">
              agents/{draft.id || '<bundle_id>'}/{'{config.json, prompt.md}'}
            </span>
          </div>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          <span className="text-[10px] font-mono px-2 py-0.5 rounded border border-white/15 bg-white/[0.05] text-zinc-300">
            {modeDisplayLabel}
          </span>
          <button
            type="button"
            onClick={onCancel}
            className="p-1.5 text-zinc-400 hover:text-zinc-100 hover:bg-white/10 rounded-lg transition-colors cursor-pointer focus-visible:outline-2 focus-visible:outline-cyan-400"
            title="Close Inspector"
            aria-label="Close"
          >
            <X size={16} />
          </button>
        </div>
      </div>

      {/* Live Validation Summary Banner */}
      {validationState.status === 'invalid' && validationState.issues.length > 0 && (
        <div
          ref={errorSummaryRef}
          tabIndex={-1}
          role="alert"
          aria-live="assertive"
          data-testid="agent-validation-banner"
          className="px-5 py-3 bg-rose-500/10 border-b border-rose-500/35 text-rose-200 text-xs space-y-1.5 shrink-0 focus:outline-2 focus:outline-rose-400"
        >
          <div className="flex items-center gap-2 font-semibold text-rose-200">
            <ShieldAlert size={14} className="text-rose-400 shrink-0" aria-hidden="true" />
            <span>Validation failed ({validationState.issues.length} {validationState.issues.length === 1 ? 'issue' : 'issues'})</span>
          </div>
          <ul className="space-y-1 pl-5 list-disc">
            {validationState.issues.map((issue, idx) => (
              <li key={`${issue.code}-${issue.field}-${idx}`} className="leading-snug">
                <span className="font-mono text-[11px] text-rose-300 font-semibold">[{issue.code}]</span>{' '}
                {issue.field ? <span className="font-mono text-[11px] text-rose-200">{issue.field}: </span> : null}
                <span>{issue.message}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {validationState.status === 'valid' && hasEdited && (
        <div
          role="status"
          aria-live="polite"
          data-testid="agent-validation-ok"
          className="px-5 py-2 bg-emerald-500/10 border-b border-emerald-500/25 text-emerald-300 text-xs flex items-center gap-2 shrink-0"
        >
          <CheckCircle2 size={13} aria-hidden="true" />
          <span>Schema, privileges, placeholders, and delegation DAG passed dry-run validation.</span>
        </div>
      )}

      {/* Main Scrollable Progressive-Disclosure Editor */}
      <div className="flex-1 min-h-0 overflow-y-auto overflow-x-hidden p-5 sm:p-6 custom-scrollbar bg-[#0d0e12] space-y-6">
        {/* Starter Templates (only on create) */}
        {draft.isNew && (
          <div className="flex flex-wrap items-center justify-between gap-2 pb-4 border-b border-white/[0.08]">
            <span className="text-xs text-zinc-300">Start from scratch or load a starter template:</span>
            <div className="flex items-center flex-wrap gap-1.5">
              {PRESET_TEMPLATES.map((tmpl) => (
                <button
                  key={tmpl.id}
                  type="button"
                  className="px-2.5 py-1 text-xs font-medium text-zinc-200 border border-white/15 bg-white/[0.05] hover:bg-white/10 rounded-md transition-colors cursor-pointer focus-visible:outline-2 focus-visible:outline-cyan-400"
                  onClick={() => applyTemplate(tmpl)}
                >
                  + {tmpl.name}
                </button>
              ))}
            </div>
          </div>
        )}

        {/* CORE GROUP 1: Identity */}
        <fieldset className="space-y-4">
          <legend className="text-xs font-semibold text-zinc-200 uppercase tracking-wider">
            Identity
          </legend>

          <div className="grid grid-cols-1 md:grid-cols-[1fr_auto] gap-3 items-end">
            <div className="space-y-1.5">
              <label htmlFor="agent-name" className="text-xs font-medium text-zinc-200 block">
                Display Name <span className="text-rose-400" aria-hidden="true">*</span>
              </label>
              <input
                id="agent-name"
                name="name"
                type="text"
                required
                value={draft.name}
                onChange={(e) => {
                  const nextName = e.target.value;
                  updateDraft((prev) => ({
                    ...prev,
                    name: nextName,
                    id: prev.isNew && !prev.idTouched ? slugifyAgentId(nextName) : prev.id,
                  }));
                }}
                placeholder="e.g. SecurityAuditor"
                className="w-full bg-[#14161d] border border-white/15 rounded-lg px-3 py-2 text-xs text-zinc-100 font-mono focus-visible:outline-2 focus-visible:outline-cyan-400"
              />
            </div>

            <div className="flex items-center justify-between md:justify-end gap-3 rounded-lg bg-[#14161d] border border-white/[0.1] px-3 py-1.5 h-[34px]">
              <span className="text-xs font-medium text-zinc-200">Enabled</span>
              <Toggle
                testId="agent-enabled-toggle"
                isChecked={draft.enabled}
                onChange={(val) => updateDraft((prev) => ({ ...prev, enabled: val }))}
                label="Agent Enabled"
              />
            </div>
          </div>

          {/* Compact Slug ID Pill */}
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <label htmlFor="agent-id" className="text-[11px] font-medium text-zinc-400 shrink-0">
              Slug ID
            </label>
            <div
              className={`inline-flex items-center gap-1 rounded-md border px-2 py-1 font-mono text-[11px] max-w-full ${
                draft.isNew
                  ? 'bg-[#14161d] border-white/15 text-zinc-100 focus-within:border-cyan-400/60'
                  : 'bg-[#11131a] border-white/[0.08] text-zinc-300'
              }`}
            >
              <span className="text-zinc-500 select-none">agents/</span>
              <input
                id="agent-id"
                name="id"
                type="text"
                required
                readOnly={!draft.isNew}
                spellCheck={false}
                autoCapitalize="none"
                autoCorrect="off"
                value={draft.id}
                onChange={(e) =>
                  updateDraft((prev) => ({
                    ...prev,
                    id: e.target.value.toLowerCase(),
                    idTouched: true,
                  }))
                }
                placeholder="security_auditor"
                className={`bg-transparent outline-none font-mono text-[11px] w-44 max-w-[55vw] ${
                  draft.isNew ? 'text-zinc-100 placeholder:text-zinc-500' : 'text-zinc-300 cursor-not-allowed'
                }`}
              />
              <span className="text-zinc-500 select-none">/</span>
            </div>
            <span className="text-[11px] text-zinc-400">
              {draft.isNew ? 'Auto-slugified (editable on create).' : 'Immutable folder ID.'}
            </span>
          </div>

          {/* Role Description */}
          <div className="space-y-1.5">
            <label htmlFor="agent-description" className="text-xs font-medium text-zinc-200 block">
              Role Description
            </label>
            <input
              id="agent-description"
              name="description"
              type="text"
              value={draft.description}
              onChange={(e) => updateDraft((prev) => ({ ...prev, description: e.target.value }))}
              placeholder="When Lead Agent should delegate tasks to this specialist..."
              className="w-full bg-[#14161d] border border-white/15 rounded-lg px-3 py-2 text-xs text-zinc-100 focus-visible:outline-2 focus-visible:outline-cyan-400"
            />
            <p className="text-[11px] text-zinc-400">
              Exposed in <code className="font-mono text-zinc-300">delegate_to_{draft.id || '<id>'}</code> so supervisors know when to invoke this agent.
            </p>
          </div>
        </fieldset>

        {/* CORE GROUP 2: Model */}
        <fieldset className="space-y-3.5 pt-5 border-t border-white/[0.08]">
          <legend className="text-xs font-semibold text-zinc-200 uppercase tracking-wider">
            Model
          </legend>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 items-start">
            <div className="space-y-1.5">
              <span className="text-xs font-medium text-zinc-200 block">Primary Model</span>
              <ModelSelector
                selectedModel={draft.llm.model}
                setSelectedModel={(val) =>
                  updateDraft((prev) => ({ ...prev, llm: { ...prev.llm, model: val } }))
                }
                availableModels={models}
                label="Model"
                allowDefault={true}
                defaultLabel="Inherit Default Model"
                isFullWidth={true}
              />
            </div>

            <div className="space-y-1.5">
              <span className="text-xs font-medium text-zinc-200 block">Reasoning Effort</span>
              <div
                className="grid grid-cols-4 gap-1 p-1 bg-[#14161d] border border-white/[0.1] rounded-lg h-[38px]"
                role="radiogroup"
                aria-label="Reasoning Effort"
              >
                {[
                  { id: '', label: 'Default' },
                  { id: 'low', label: 'Low' },
                  { id: 'medium', label: 'Medium' },
                  { id: 'high', label: 'High' },
                ].map((opt) => {
                  const currentVal = draft.llm.reasoning_effort || '';
                  const selected = currentVal === opt.id;
                  return (
                    <label
                      key={opt.id || 'default'}
                      className={`flex items-center justify-center rounded-md text-[11px] font-medium cursor-pointer transition-colors ${
                        selected
                          ? 'bg-white/12 text-white border border-cyan-400/50'
                          : 'text-zinc-400 hover:text-zinc-200 hover:bg-white/[0.04] border border-transparent'
                      }`}
                    >
                      <input
                        type="radio"
                        name="reasoning_effort"
                        value={opt.id}
                        checked={selected}
                        onChange={() =>
                          updateDraft((prev) => ({
                            ...prev,
                            llm: { ...prev.llm, reasoning_effort: opt.id || null },
                          }))
                        }
                        className="sr-only"
                      />
                      <span>{opt.label}</span>
                    </label>
                  );
                })}
              </div>
            </div>
          </div>
        </fieldset>

        {/* CORE GROUP 3: Instructions (prompt.md) */}
        <fieldset className="space-y-3 pt-5 border-t border-white/[0.08]">
          <legend className="text-xs font-semibold text-zinc-200 uppercase tracking-wider">
            Instructions (<span className="font-mono normal-case">prompt.md</span>)
          </legend>

          <div className="space-y-1.5">
            <label htmlFor="agent-prompt-md" className="text-xs font-medium text-zinc-200 block">
              Prompt Markdown <span className="text-rose-400" aria-hidden="true">*</span>
            </label>
            <textarea
              id="agent-prompt-md"
              ref={promptRef}
              data-testid="agent-prompt-textarea"
              required
              rows={8}
              value={draft.prompt_md}
              onChange={(e) => {
                setPromptTouched(true);
                updateDraft((prev) => ({ ...prev, prompt_md: e.target.value }));
              }}
              placeholder="Write clear role instructions in Markdown. Use {{workspace_name}}, {{objective}}, etc."
              className="w-full min-h-[150px] resize-y bg-[#14161d] border border-white/15 rounded-lg p-3 text-xs font-mono text-zinc-100 leading-relaxed focus-visible:outline-2 focus-visible:outline-cyan-400"
            />
          </div>

          <div className="space-y-1.5">
            <div className="text-[11px] text-zinc-400">
              Insert supported <code className="font-mono text-zinc-300">{'{{placeholder}}'}</code> variables at cursor:
            </div>
            <div className="flex flex-wrap gap-1.5" data-testid="placeholder-chips">
              {allowedPlaceholders.map((ph) => (
                <button
                  key={ph}
                  type="button"
                  onClick={() => insertPlaceholder(ph)}
                  className="px-2 py-0.5 text-[11px] font-mono rounded-md border border-white/15 bg-[#14161d] text-cyan-300 hover:bg-white/10 hover:border-cyan-400/40 transition-colors cursor-pointer focus-visible:outline-2 focus-visible:outline-cyan-400"
                >
                  {`{{${ph}}}`}
                </button>
              ))}
            </div>
          </div>
        </fieldset>

        {/* CORE GROUP 4: Capabilities (Tools + Supervisor Delegation Targets) */}
        <fieldset className="space-y-4 pt-5 border-t border-white/[0.08]">
          <legend className="text-xs font-semibold text-zinc-200 uppercase tracking-wider">
            Capabilities
          </legend>

          <div className="space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-medium text-zinc-200">
                Permitted Tools ({draft.capabilities.allowed_tools.length})
              </span>
              {isSupervisorRestricted && (
                <span className="text-[11px] text-amber-300 font-mono">
                  Execution tools locked (enable in Advanced Guardrails)
                </span>
              )}
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              {allTools.map((t) => {
                const isChecked = draft.capabilities.allowed_tools.includes(t.id);
                const privilege = t.privilege || 'read_only';
                const privStyle = PRIVILEGE_STYLES[privilege] || PRIVILEGE_STYLES.read_only;
                const isExecution = privilege === 'execution';
                const isLockedForSupervisor = isSupervisorRestricted && isExecution && !isChecked;
                const isBlockedButChecked = isSupervisorRestricted && isExecution && isChecked;
                const isAutoPlanningTool =
                  t.id === 'save_plan' && draft.planning_policy.require_plan_first !== 'never';

                return (
                  <div
                    key={t.id}
                    data-testid={`tool-card-${t.id}`}
                    data-privilege={privilege}
                    className={`flex flex-col gap-1.5 p-3 w-full rounded-xl border transition-colors ${
                      isBlockedButChecked
                        ? 'border-rose-500/50 bg-rose-500/10'
                        : isLockedForSupervisor
                          ? 'border-white/[0.06] bg-[#11131a] opacity-65'
                          : isChecked
                            ? 'border-emerald-500/35 bg-white/[0.05]'
                            : 'border-white/[0.08] bg-[#14161d] hover:border-white/20'
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2.5">
                      <div className="min-w-0 flex-1 space-y-0.5">
                        <div className="flex items-center gap-1.5 min-w-0">
                          <span className="text-xs font-semibold text-zinc-100 truncate">{t.name}</span>
                          <span
                            className={`text-[9px] px-1.5 py-0.5 rounded font-mono border shrink-0 ${privStyle.cls}`}
                          >
                            {privStyle.label}
                          </span>
                        </div>
                        {t.id && t.id !== t.name && (
                          <div className="text-[10px] font-mono text-zinc-400 truncate">{t.id}</div>
                        )}
                      </div>
                      <div className="shrink-0 pt-0.5">
                        <Toggle
                          isChecked={isChecked}
                          isDisabled={isLockedForSupervisor}
                          onChange={() => {
                            if (!isLockedForSupervisor) toggleTool(t.id);
                          }}
                          label={`Toggle ${t.name}`}
                        />
                      </div>
                    </div>

                    <p className="text-[11px] text-zinc-400 leading-snug line-clamp-2">{t.description}</p>

                    {isLockedForSupervisor && (
                      <div className="inline-flex items-center gap-1 text-[11px] text-amber-300 font-medium">
                        <Lock size={11} className="shrink-0" aria-hidden="true" />
                        <span>Locked for supervisor (enable direct execution)</span>
                      </div>
                    )}
                    {isBlockedButChecked && (
                      <div className="inline-flex items-center gap-1 text-[11px] text-rose-300 font-medium">
                        <AlertTriangle size={11} className="shrink-0" aria-hidden="true" />
                        <span>Blocked by supervisor guardrail (uncheck or enable direct execution)</span>
                      </div>
                    )}
                    {isAutoPlanningTool && (
                      <div className="text-[11px] text-cyan-300">
                        Auto-bound during planning phase when require_plan_first is active.
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>

          {/* Delegation Targets (Supervisors ONLY — post_processor agents like Verifier excluded) */}
          {draft.execution_mode === 'supervisor' && (
            <div className="space-y-2.5 pt-4 border-t border-white/[0.08]" data-testid="delegation-targets-section">
              <div className="space-y-0.5">
                <div className="text-xs font-medium text-zinc-200">
                  Delegation Targets ({draft.capabilities.allowed_subagents.length})
                </div>
                <p className="text-[11px] text-zinc-400">
                  Checked specialists synthesize <code className="font-mono text-zinc-300">delegate_to_&lt;id&gt;</code> handoff tools. Post-processors run automatically after synthesis and are excluded.
                </p>
              </div>

              {delegateCandidates.length === 0 ? (
                <p className="text-xs text-zinc-400 italic">No worker or sub-supervisor agents available to delegate to.</p>
              ) : (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                  {delegateCandidates.map((cand) => {
                    const checked = draft.capabilities.allowed_subagents.includes(cand.id);
                    const candMode = cand.execution_mode || 'worker';
                    return (
                      <label
                        key={cand.id}
                        data-testid={`subagent-option-${cand.id}`}
                        className={`flex items-start gap-2.5 p-2.5 rounded-xl border cursor-pointer transition-colors ${
                          checked
                            ? 'bg-white/[0.07] border-cyan-400/50 text-zinc-100'
                            : 'bg-[#14161d] border-white/[0.08] text-zinc-300 hover:border-white/20'
                        }`}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleSubagent(cand.id)}
                          className="mt-0.5 accent-cyan-400"
                        />
                        <span className="min-w-0 flex-1">
                          <span className="flex items-center gap-1.5 flex-wrap">
                            <span className="text-xs font-semibold truncate">{cand.name}</span>
                            <span className="text-[10px] font-mono px-1.5 py-0.5 rounded border border-white/15 bg-white/[0.05] text-zinc-300">
                              {candMode}
                            </span>
                            {!cand.enabled && (
                              <span className="text-[10px] font-mono text-amber-300">disabled</span>
                            )}
                          </span>
                          <span className="block text-[11px] font-mono text-zinc-400 truncate mt-0.5">
                            delegate_to_{cand.id}
                          </span>
                        </span>
                      </label>
                    );
                  })}
                </div>
              )}
            </div>
          )}
        </fieldset>

        {/* LAYER 2: Collapsed-by-default Advanced Settings Accordion */}
        <details
          data-testid="advanced-settings-accordion"
          open={showAdvanced}
          className="bludai-disclosure rounded-xl border border-white/[0.1] bg-[#12141c]"
        >
          <summary
            data-testid="advanced-settings-toggle"
            onClick={(e) => {
              e.preventDefault();
              setShowAdvanced((prev) => !prev);
            }}
            className="flex items-center justify-between gap-3 px-4 py-3 cursor-pointer select-none rounded-xl hover:bg-white/[0.03] transition-colors focus-visible:outline-2 focus-visible:outline-cyan-400"
          >
            <div className="flex items-center gap-2 min-w-0">
              <ChevronDown
                size={15}
                className={`text-zinc-400 shrink-0 transition-transform duration-150 ${
                  showAdvanced ? 'rotate-0' : '-rotate-90'
                }`}
                aria-hidden="true"
              />
              <div className="min-w-0">
                <span className="text-xs font-semibold text-zinc-100 block">Advanced Settings</span>
                <span className="text-[11px] text-zinc-400 block truncate">
                  Execution mode, role title, aliases, fallback model, temperature, guardrails, context &amp; raw files
                </span>
              </div>
            </div>

            <div className="flex items-center gap-1.5 shrink-0">
              {advancedHasError && (
                <span
                  data-testid="advanced-error-badge"
                  className="text-[10px] font-mono px-1.5 py-0.5 rounded border border-rose-500/40 bg-rose-500/15 text-rose-300"
                >
                  Needs attention
                </span>
              )}
              {advancedOverrideCount > 0 && (
                <span
                  data-testid="advanced-overrides-badge"
                  className="text-[10px] font-mono px-1.5 py-0.5 rounded border border-cyan-500/30 bg-cyan-500/10 text-cyan-300"
                >
                  {advancedOverrideCount} custom
                </span>
              )}
            </div>
          </summary>

          <div className="px-4 pb-4 pt-3 border-t border-white/[0.08] space-y-5">
            {/* Execution Mode, Role Title & Aliases */}
            <div className="space-y-3">
              <div className="space-y-2">
                <span className="text-xs font-medium text-zinc-200 block">Execution Mode</span>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5" role="radiogroup" aria-label="Execution Mode">
                  {[
                    { id: 'supervisor', label: 'Supervisor', desc: 'Plans and delegates to allowed subagents.' },
                    { id: 'worker', label: 'Worker', desc: 'Executes scoped tool tasks for a supervisor.' },
                    { id: 'post_processor', label: 'Post-Processor', desc: 'Verifies or formats final draft outputs.' },
                  ].map((opt) => {
                    const selected = draft.execution_mode === opt.id;
                    return (
                      <label
                        key={opt.id}
                        data-testid={`execution-mode-${opt.id}`}
                        className={`flex items-start gap-2.5 p-2.5 rounded-xl border cursor-pointer transition-colors ${
                          selected
                            ? 'bg-white/[0.08] border-cyan-400/60 text-zinc-100'
                            : 'bg-[#14161d] border-white/[0.08] text-zinc-300 hover:border-white/20'
                        }`}
                      >
                        <input
                          type="radio"
                          name="execution_mode"
                          value={opt.id}
                          checked={selected}
                          onChange={() => handleModeChange(opt.id)}
                          className="mt-0.5 accent-cyan-400"
                        />
                        <span className="flex flex-col gap-0.5">
                          <span className="text-xs font-semibold">{opt.label}</span>
                          <span className="text-[11px] text-zinc-400 leading-snug">{opt.desc}</span>
                        </span>
                      </label>
                    );
                  })}
                </div>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                <div className="space-y-1.5 md:col-span-2">
                  <label htmlFor="agent-title" className="text-xs font-medium text-zinc-200 block">
                    Role Title
                  </label>
                  <input
                    id="agent-title"
                    name="title"
                    type="text"
                    value={draft.title}
                    onChange={(e) => updateDraft((prev) => ({ ...prev, title: e.target.value }))}
                    placeholder="e.g. Security & Vulnerability Auditor"
                    className="w-full bg-[#14161d] border border-white/15 rounded-lg px-3 py-2 text-xs text-zinc-100 focus-visible:outline-2 focus-visible:outline-cyan-400"
                  />
                </div>

                <div className="space-y-1.5">
                  <label htmlFor="agent-aliases" className="text-xs font-medium text-zinc-200 block">
                    Aliases (comma-separated)
                  </label>
                  <input
                    id="agent-aliases"
                    name="aliases"
                    type="text"
                    spellCheck={false}
                    autoCapitalize="none"
                    autoCorrect="off"
                    value={draft.aliasesText}
                    onChange={(e) => updateDraft((prev) => ({ ...prev, aliasesText: e.target.value }))}
                    placeholder="e.g. Auditor, SecBot"
                    className="w-full bg-[#14161d] border border-white/15 rounded-lg px-3 py-2 text-xs text-zinc-100 font-mono focus-visible:outline-2 focus-visible:outline-cyan-400"
                  />
                </div>
              </div>
            </div>

            {/* Fallback Model & Nullable Temperature Override */}
            <div className="space-y-3 pt-4 border-t border-white/[0.08]">
              <div className="space-y-1.5">
                <span className="text-xs font-medium text-zinc-200 block">Fallback Model</span>
                <ModelSelector
                  selectedModel={draft.llm.fallback_model || ''}
                  setSelectedModel={(val) =>
                    updateDraft((prev) => ({
                      ...prev,
                      llm: { ...prev.llm, fallback_model: val ? val : null },
                    }))
                  }
                  availableModels={models}
                  label="Fallback"
                  allowDefault={true}
                  defaultLabel="None (no fallback)"
                  isFullWidth={true}
                />
              </div>

              <div className="rounded-xl bg-[#14161d] border border-white/[0.09] p-3.5 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <div className="text-xs font-medium text-zinc-200">Temperature Override</div>
                    <p className="text-[11px] text-zinc-400">
                      Leave at model default (null) for reasoning models to prevent upstream HTTP 400 errors.
                    </p>
                  </div>
                  <label className="inline-flex items-center gap-2 text-xs text-zinc-200 cursor-pointer">
                    <input
                      type="checkbox"
                      data-testid="temperature-null-toggle"
                      checked={usesDefaultTemperature}
                      onChange={(e) => {
                        const useNull = e.target.checked;
                        updateDraft((prev) => ({
                          ...prev,
                          llm: { ...prev.llm, temperature: useNull ? null : 0.2 },
                        }));
                      }}
                      className="accent-cyan-400"
                    />
                    <span>Use model default (null)</span>
                  </label>
                </div>

                {!usesDefaultTemperature && (
                  <div className="flex items-center gap-3 pt-2 border-t border-white/[0.08]">
                    <input
                      type="range"
                      min={0.0}
                      max={2.0}
                      step={0.05}
                      aria-label="Temperature override slider"
                      value={Number(draft.llm.temperature)}
                      onChange={(e) =>
                        updateDraft((prev) => ({
                          ...prev,
                          llm: { ...prev.llm, temperature: parseFloat(e.target.value) },
                        }))
                      }
                      className="flex-1 h-1.5 bg-zinc-800 rounded-lg appearance-none cursor-pointer accent-zinc-200"
                    />
                    <input
                      type="number"
                      data-testid="temperature-override-input"
                      aria-label="Temperature override value"
                      min={0.0}
                      max={2.0}
                      step={0.05}
                      value={draft.llm.temperature}
                      onChange={(e) => {
                        const raw = e.target.value;
                        if (raw === '') {
                          updateDraft((prev) => ({ ...prev, llm: { ...prev.llm, temperature: null } }));
                          return;
                        }
                        const num = parseFloat(raw);
                        if (!Number.isNaN(num)) {
                          updateDraft((prev) => ({ ...prev, llm: { ...prev.llm, temperature: num } }));
                        }
                      }}
                      className="w-20 bg-[#0d0e12] border border-white/15 rounded-lg px-2.5 py-1 text-xs font-mono text-zinc-100 focus-visible:outline-2 focus-visible:outline-cyan-400"
                    />
                  </div>
                )}
              </div>
            </div>

            {/* Planning Policy */}
            <div className="rounded-xl bg-[#14161d] border border-white/[0.09] p-3.5 space-y-3">
              <div className="text-xs font-semibold text-zinc-200">Planning Policy</div>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2" role="radiogroup" aria-label="Require Plan First">
                {[
                  { id: 'always', label: 'Always', desc: 'Require save_plan before tools unlock.' },
                  { id: 'adaptive', label: 'Adaptive', desc: '1-turn fast path or structured plan.' },
                  { id: 'never', label: 'Never', desc: 'Skip planning phase (workers).' },
                ].map((opt) => {
                  const selected = draft.planning_policy.require_plan_first === opt.id;
                  return (
                    <label
                      key={opt.id}
                      className={`flex items-start gap-2 p-2.5 rounded-lg border cursor-pointer text-xs ${
                        selected
                          ? 'bg-white/[0.08] border-cyan-400/60 text-zinc-100'
                          : 'bg-[#0d0e12] border-white/[0.08] text-zinc-300 hover:border-white/20'
                      }`}
                    >
                      <input
                        type="radio"
                        name="require_plan_first"
                        value={opt.id}
                        checked={selected}
                        onChange={() =>
                          updateDraft((prev) => ({
                            ...prev,
                            planning_policy: { ...prev.planning_policy, require_plan_first: opt.id },
                          }))
                        }
                        className="mt-0.5 accent-cyan-400"
                      />
                      <span>
                        <span className="font-semibold block">{opt.label}</span>
                        <span className="text-[11px] text-zinc-400">{opt.desc}</span>
                      </span>
                    </label>
                  );
                })}
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-2 border-t border-white/[0.08] items-center">
                <label className="inline-flex items-center gap-2 text-xs text-zinc-200 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={draft.planning_policy.require_human_approval}
                    onChange={(e) =>
                      updateDraft((prev) => ({
                        ...prev,
                        planning_policy: { ...prev.planning_policy, require_human_approval: e.target.checked },
                      }))
                    }
                    className="accent-cyan-400"
                  />
                  <span>Require human approval before plan execution</span>
                </label>

                <div className="flex items-center justify-between gap-3">
                  <label htmlFor="policy-max-plan-steps" className="text-xs text-zinc-300">
                    Max Plan Steps (1 to 20)
                  </label>
                  <input
                    id="policy-max-plan-steps"
                    type="number"
                    min={1}
                    max={20}
                    value={draft.planning_policy.max_plan_steps}
                    onChange={(e) =>
                      updateDraft((prev) => ({
                        ...prev,
                        planning_policy: { ...prev.planning_policy, max_plan_steps: e.target.value },
                      }))
                    }
                    className="w-20 bg-[#0d0e12] border border-white/15 rounded-lg px-2.5 py-1 text-xs font-mono text-zinc-100 focus-visible:outline-2 focus-visible:outline-cyan-400"
                  />
                </div>
              </div>
            </div>

            {/* Guardrails */}
            <div className="rounded-xl bg-[#14161d] border border-white/[0.09] p-3.5 space-y-3">
              <div className="text-xs font-semibold text-zinc-200">Guardrails</div>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                <div className="space-y-1">
                  <label htmlFor="guard-max-steps" className="text-[11px] text-zinc-300 block">
                    Max Steps (1-50)
                  </label>
                  <input
                    id="guard-max-steps"
                    type="number"
                    min={1}
                    max={50}
                    value={draft.guardrails.max_steps}
                    onChange={(e) =>
                      updateDraft((prev) => ({
                        ...prev,
                        guardrails: { ...prev.guardrails, max_steps: e.target.value },
                      }))
                    }
                    className="w-full bg-[#0d0e12] border border-white/15 rounded-lg px-2.5 py-1.5 text-xs font-mono text-zinc-100 focus-visible:outline-2 focus-visible:outline-cyan-400"
                  />
                </div>
                <div className="space-y-1">
                  <label htmlFor="guard-max-retries" className="text-[11px] text-zinc-300 block">
                    Max Retries (0-5)
                  </label>
                  <input
                    id="guard-max-retries"
                    type="number"
                    min={0}
                    max={5}
                    value={draft.guardrails.max_retries_per_task}
                    onChange={(e) =>
                      updateDraft((prev) => ({
                        ...prev,
                        guardrails: { ...prev.guardrails, max_retries_per_task: e.target.value },
                      }))
                    }
                    className="w-full bg-[#0d0e12] border border-white/15 rounded-lg px-2.5 py-1.5 text-xs font-mono text-zinc-100 focus-visible:outline-2 focus-visible:outline-cyan-400"
                  />
                </div>
                <div className="space-y-1">
                  <label htmlFor="guard-timeout" className="text-[11px] text-zinc-300 block">
                    Timeout (s, 5-900)
                  </label>
                  <input
                    id="guard-timeout"
                    type="number"
                    min={5}
                    max={900}
                    value={draft.guardrails.timeout_seconds}
                    onChange={(e) =>
                      updateDraft((prev) => ({
                        ...prev,
                        guardrails: { ...prev.guardrails, timeout_seconds: e.target.value },
                      }))
                    }
                    className="w-full bg-[#0d0e12] border border-white/15 rounded-lg px-2.5 py-1.5 text-xs font-mono text-zinc-100 focus-visible:outline-2 focus-visible:outline-cyan-400"
                  />
                </div>
                <div className="space-y-1">
                  <label htmlFor="guard-depth" className="text-[11px] text-zinc-300 block">
                    Max Depth (0-5)
                  </label>
                  <input
                    id="guard-depth"
                    type="number"
                    min={0}
                    max={5}
                    value={draft.guardrails.max_delegation_depth}
                    onChange={(e) =>
                      updateDraft((prev) => ({
                        ...prev,
                        guardrails: { ...prev.guardrails, max_delegation_depth: e.target.value },
                      }))
                    }
                    className="w-full bg-[#0d0e12] border border-white/15 rounded-lg px-2.5 py-1.5 text-xs font-mono text-zinc-100 focus-visible:outline-2 focus-visible:outline-cyan-400"
                  />
                </div>
              </div>

              <label className="inline-flex items-start gap-2 pt-2 border-t border-white/[0.08] text-xs text-zinc-200 cursor-pointer">
                <input
                  type="checkbox"
                  data-testid="allow-direct-execution-toggle"
                  checked={draft.guardrails.allow_direct_execution}
                  onChange={(e) =>
                    updateDraft((prev) => ({
                      ...prev,
                      guardrails: { ...prev.guardrails, allow_direct_execution: e.target.checked },
                    }))
                  }
                  className="mt-0.5 accent-amber-400"
                />
                <span>
                  <span className="font-medium block">Allow direct execution tools</span>
                  <span className="text-[11px] text-zinc-400">
                    Required for supervisors to bind mutating or shell tools (create_file, replace_content, run_terminal_command).
                  </span>
                </span>
              </label>
            </div>

            {/* Context Policy */}
            <div className="rounded-xl bg-[#14161d] border border-white/[0.09] p-3.5 space-y-3">
              <div className="text-xs font-semibold text-zinc-200">Context Policy</div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <label className="inline-flex items-center gap-2 text-xs text-zinc-200 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={draft.context_policy.pass_full_history}
                    onChange={(e) =>
                      updateDraft((prev) => ({
                        ...prev,
                        context_policy: { ...prev.context_policy, pass_full_history: e.target.checked },
                      }))
                    }
                    className="accent-cyan-400"
                  />
                  <span>Pass full conversation history</span>
                </label>
                <label className="inline-flex items-center gap-2 text-xs text-zinc-200 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={draft.context_policy.offload_raw_outputs_to_artifacts}
                    onChange={(e) =>
                      updateDraft((prev) => ({
                        ...prev,
                        context_policy: { ...prev.context_policy, offload_raw_outputs_to_artifacts: e.target.checked },
                      }))
                    }
                    className="accent-cyan-400"
                  />
                  <span>Offload oversized outputs to artifacts</span>
                </label>
              </div>
              {draft.context_policy.offload_raw_outputs_to_artifacts && (
                <div className="flex items-center justify-between gap-3 pt-2 border-t border-white/[0.08]">
                  <label htmlFor="ctx-offload-chars" className="text-xs text-zinc-300">
                    Offload Threshold (chars, 500 to 100000)
                  </label>
                  <input
                    id="ctx-offload-chars"
                    type="number"
                    min={500}
                    max={100000}
                    step={500}
                    value={draft.context_policy.offload_threshold_chars}
                    onChange={(e) =>
                      updateDraft((prev) => ({
                        ...prev,
                        context_policy: { ...prev.context_policy, offload_threshold_chars: e.target.value },
                      }))
                    }
                    className="w-28 bg-[#0d0e12] border border-white/15 rounded-lg px-2.5 py-1 text-xs font-mono text-zinc-100 focus-visible:outline-2 focus-visible:outline-cyan-400"
                  />
                </div>
              )}
            </div>

            {/* Raw Files Read-Only Inspector (existing saved bundles) */}
            {!draft.isNew && (
              <div className="rounded-xl bg-[#14161d] border border-white/[0.09] p-3.5 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="text-xs font-semibold text-zinc-200">Raw Bundle Files</div>
                    <p className="text-[11px] text-zinc-400">
                      Read-only snapshot of on-disk <code className="font-mono text-zinc-300">config.json</code> and{' '}
                      <code className="font-mono text-zinc-300">prompt.md</code>.
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    {showRawFiles && (
                      <button
                        type="button"
                        onClick={() => setWrapRawFiles((prev) => !prev)}
                        aria-pressed={wrapRawFiles}
                        className="px-2 py-1 text-[11px] font-mono rounded-md border border-white/15 bg-white/[0.04] text-zinc-300 hover:text-white hover:bg-white/10 cursor-pointer focus-visible:outline-2 focus-visible:outline-cyan-400"
                      >
                        {wrapRawFiles ? 'Wrap: ON' : 'Wrap: OFF (Scroll)'}
                      </button>
                    )}
                    <button
                      type="button"
                      data-testid="toggle-raw-files-button"
                      onClick={handleOpenRawFiles}
                      aria-expanded={showRawFiles}
                      className={`inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-medium rounded-lg border transition-colors cursor-pointer focus-visible:outline-2 focus-visible:outline-cyan-400 ${
                        showRawFiles
                          ? 'bg-white/10 border-white/25 text-zinc-100'
                          : 'bg-white/[0.04] border-white/15 text-zinc-200 hover:bg-white/10'
                      }`}
                    >
                      <FileCode2 size={13} aria-hidden="true" />
                      <span>{showRawFiles ? 'Hide Raw Files' : 'Inspect Raw Files'}</span>
                    </button>
                  </div>
                </div>

                {showRawFiles && (
                  <div className="space-y-4 pt-2 border-t border-white/[0.08]">
                    {rawFilesLoading ? (
                      <div className="py-6 text-center text-xs text-zinc-400">Loading raw bundle files...</div>
                    ) : rawFilesError ? (
                      <div role="alert" className="rounded-lg border border-rose-500/35 bg-rose-500/10 p-3 text-xs text-rose-200">
                        {rawFilesError}
                      </div>
                    ) : rawFiles ? (
                      <>
                        <div className="space-y-1.5">
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-[11px] font-mono font-semibold text-zinc-200 truncate">
                              {rawFiles.config_path}
                            </span>
                            <button
                              type="button"
                              onClick={() => handleCopyText('config', rawFiles.config_json)}
                              className="inline-flex items-center gap-1 px-2 py-1 text-[11px] rounded-md border border-white/15 bg-white/[0.05] text-zinc-200 hover:bg-white/10 cursor-pointer shrink-0"
                            >
                              {copiedFile === 'config' ? <Check size={11} /> : <Copy size={11} />}
                              <span>{copiedFile === 'config' ? 'Copied' : 'Copy JSON'}</span>
                            </button>
                          </div>
                          <pre
                            data-testid="raw-config-json"
                            className={`rounded-lg border border-white/10 bg-[#0d0e12] p-3.5 text-xs font-mono text-zinc-200 max-h-64 overflow-y-auto overflow-x-auto custom-scrollbar leading-relaxed ${
                              wrapRawFiles ? 'whitespace-pre-wrap break-words' : 'whitespace-pre'
                            }`}
                          >
                            {rawFiles.config_json}
                          </pre>
                        </div>

                        <div className="space-y-1.5">
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-[11px] font-mono font-semibold text-zinc-200 truncate">
                              {rawFiles.prompt_path}
                            </span>
                            <button
                              type="button"
                              onClick={() => handleCopyText('prompt', rawFiles.prompt_md)}
                              className="inline-flex items-center gap-1 px-2 py-1 text-[11px] rounded-md border border-white/15 bg-white/[0.05] text-zinc-200 hover:bg-white/10 cursor-pointer shrink-0"
                            >
                              {copiedFile === 'prompt' ? <Check size={11} /> : <Copy size={11} />}
                              <span>{copiedFile === 'prompt' ? 'Copied' : 'Copy Markdown'}</span>
                            </button>
                          </div>
                          <pre
                            data-testid="raw-prompt-md"
                            className={`rounded-lg border border-white/10 bg-[#0d0e12] p-3.5 text-xs font-mono text-zinc-200 max-h-64 overflow-y-auto overflow-x-auto custom-scrollbar leading-relaxed ${
                              wrapRawFiles ? 'whitespace-pre-wrap break-words' : 'whitespace-pre'
                            }`}
                          >
                            {rawFiles.prompt_md}
                          </pre>
                        </div>
                      </>
                    ) : null}
                  </div>
                )}
              </div>
            )}
          </div>
        </details>
      </div>

      {/* Footer Actions */}
      <div className="px-5 py-3.5 border-t border-white/[0.08] bg-[#14161d] flex flex-wrap items-center justify-between gap-3 shrink-0">
        <div className="flex items-center gap-2">
          {!draft.isNew && !draft.is_builtin && !confirmingDelete && (
            <button
              type="button"
              data-testid="delete-agent-button"
              onClick={() => setConfirmingDelete(true)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-rose-300 bg-rose-500/10 border border-rose-500/30 hover:bg-rose-500/20 rounded-lg transition-colors cursor-pointer focus-visible:outline-2 focus-visible:outline-rose-400"
            >
              <Trash2 size={13} aria-hidden="true" /> Delete Agent
            </button>
          )}

          {!draft.isNew && !draft.is_builtin && confirmingDelete && (
            <div className="flex items-center gap-2" data-testid="delete-agent-confirm">
              <span className="text-xs text-rose-300 font-medium">Delete agents/{draft.id}/?</span>
              <button
                type="button"
                onClick={() => setConfirmingDelete(false)}
                disabled={isDeleting}
                className="px-2.5 py-1 text-xs text-zinc-200 bg-white/[0.06] border border-white/15 rounded-md hover:bg-white/10 cursor-pointer"
              >
                Keep
              </button>
              <button
                type="button"
                data-testid="confirm-delete-agent-button"
                onClick={handleConfirmDelete}
                disabled={isDeleting}
                className="px-2.5 py-1 text-xs font-semibold text-white bg-rose-600 hover:bg-rose-500 rounded-md cursor-pointer disabled:opacity-50"
              >
                {isDeleting ? 'Deleting...' : 'Confirm Delete'}
              </button>
            </div>
          )}

          {!draft.isNew && draft.is_builtin && (
            <span className="text-[11px] text-zinc-400">
              Built-in bundle (protected from deletion; toggle Enabled to disable).
            </span>
          )}
        </div>

        <div className="flex items-center gap-2.5">
          <button
            type="button"
            data-testid="validate-agent-button"
            onClick={() => {
              setHasEdited(true);
              setPromptTouched(true);
              setValidationRequested(true);
              runDryRunValidation(draft, true);
            }}
            className="px-3 py-1.5 text-xs font-medium text-zinc-200 bg-white/[0.05] border border-white/15 hover:bg-white/10 rounded-lg transition-colors cursor-pointer focus-visible:outline-2 focus-visible:outline-cyan-400"
          >
            {validationState.status === 'checking' ? 'Validating...' : 'Validate'}
          </button>
          <button
            type="button"
            className="px-3 py-1.5 text-xs font-medium text-zinc-300 hover:text-zinc-100 transition-colors cursor-pointer focus-visible:outline-2 focus-visible:outline-cyan-400 rounded-lg"
            onClick={onCancel}
          >
            Cancel
          </button>
          <button
            type="submit"
            data-testid="save-agent-button"
            disabled={isSaving}
            className="flex items-center gap-1.5 px-4 py-2 text-xs font-semibold text-zinc-900 bg-zinc-200 hover:bg-white rounded-lg transition-colors cursor-pointer disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-cyan-400"
          >
            <Check size={14} strokeWidth={2} aria-hidden="true" />
            {isSaving ? 'Saving...' : 'Save Specialist'}
          </button>
        </div>
      </div>
    </form>
  );
}

export default AgentWorkplaceModal;
