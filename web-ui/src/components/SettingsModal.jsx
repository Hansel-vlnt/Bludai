import React, { useState, useEffect } from 'react';
import {
  X,
  Save,
  Bot,
  Wifi,
  Sliders,
  Palette,
  Eye,
  EyeOff,
  Activity,
  CheckCircle2,
  AlertTriangle,
  Shield,
  Cpu,
  Globe,
} from 'lucide-react';
import { Switch } from '@/components/base/switch/switch';
import { Input } from '@/components/base/input/input';
import { Textarea } from '@/components/base/textarea/textarea';
import { Select, SelectItem } from '@/components/base/select/select';

const API_BASE = 'http://localhost:8000/api';

const THEME_PRESETS = [
  { id: 'cyan', name: 'Terminal Cyan', hex: '#00E5FF', desc: 'Default cyan accent' },
  { id: 'green', name: 'Matrix Green', hex: '#00FF66', desc: 'Classic phosphor green' },
  { id: 'amber', name: 'Amber Gold', hex: '#FFB300', desc: 'Warm terminal amber' },
  { id: 'purple', name: 'Neon Synth', hex: '#BD00FF', desc: 'Violet contrast accent' },
];

const SEARCH_PROVIDERS = [
  { id: 'auto', label: 'Auto (Tavily, Brave, SearXNG fallback)' },
  { id: 'tavily', label: 'Tavily API' },
  { id: 'brave', label: 'Brave Search API' },
  { id: 'searxng', label: 'Self-hosted SearXNG' },
];

const AUTO_SUBAGENT_KEY = '__auto__';
const DEFAULT_ROLE_KEY = '__default__';

const SettingsModal = ({ onClose, onSettingsUpdated }) => {
  const [activeTab, setActiveTab] = useState('agent');

  // Secrets: store masked previews separately so untouched fields never clobber backend/.env
  const [apiKey, setApiKey] = useState('');
  const [apiKeyPreview, setApiKeyPreview] = useState('');
  const [apiKeyDirty, setApiKeyDirty] = useState(false);
  const [showKey, setShowKey] = useState(false);

  const [tavilyApiKey, setTavilyApiKey] = useState('');
  const [tavilyKeyPreview, setTavilyKeyPreview] = useState('');
  const [tavilyKeyDirty, setTavilyKeyDirty] = useState(false);
  const [showTavilyKey, setShowTavilyKey] = useState(false);

  const [braveApiKey, setBraveApiKey] = useState('');
  const [braveKeyPreview, setBraveKeyPreview] = useState('');
  const [braveKeyDirty, setBraveKeyDirty] = useState(false);
  const [showBraveKey, setShowBraveKey] = useState(false);

  const [baseUrl, setBaseUrl] = useState('http://localhost:20128/v1');
  const [defaultModel, setDefaultModel] = useState('ag/gemini-4-hydrogen');
  const [subagentModel, setSubagentModel] = useState('');
  const [defaultTemperature, setDefaultTemperature] = useState(null);
  const [maxTokens, setMaxTokens] = useState(4096);
  const [systemInstructions, setSystemInstructions] = useState('');
  const [executionMode, setExecutionMode] = useState('supervised');
  const [maxSteps, setMaxSteps] = useState(25);
  const [showThinking, setShowThinking] = useState(true);
  const [themeAccent, setThemeAccent] = useState('cyan');

  // Phase 3 v2 Orchestration & Search Settings
  const [verifyCitations, setVerifyCitations] = useState(true);
  const [maxParallelSubagents, setMaxParallelSubagents] = useState(5);
  const [defaultSubagentBudget, setDefaultSubagentBudget] = useState(8);
  const [searchProvider, setSearchProvider] = useState('auto');
  const [searxngUrl, setSearxngUrl] = useState('');

  const [isSaving, setIsSaving] = useState(false);
  const [saveStatus, setSaveStatus] = useState('');
  const [testingConnection, setTestingConnection] = useState(false);
  const [testResult, setTestResult] = useState(null);
  const [modelsList, setModelsList] = useState([]);
  const [modelsStatus, setModelsStatus] = useState('loading');
  const [agentsList, setAgentsList] = useState([]);
  const [roleAssignments, setRoleAssignments] = useState({});
  const [dirtyRoles, setDirtyRoles] = useState({});

  // Close modal on Escape
  useEffect(() => {
    const handleKey = (e) => {
      if (e.key === 'Escape') onClose?.();
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [onClose]);

  const fetchModelsAndRoles = async (force = false) => {
    setModelsStatus('loading');
    try {
      const [modelsRes, rolesRes, agentsRes] = await Promise.all([
        fetch(`${API_BASE}/models${force ? '?refresh=true' : ''}`),
        fetch(`${API_BASE}/roles`),
        fetch(`${API_BASE}/agents`),
      ]);
      const modelsData = await modelsRes.json();
      const models = Array.isArray(modelsData?.data) ? modelsData.data : [];
      const isOnline = modelsData?.router_online !== undefined ? Boolean(modelsData.router_online) : models.length > 0;
      setModelsList(isOnline ? models : []);
      setModelsStatus(isOnline && models.length > 0 ? 'online' : 'offline');
      const rolesData = await rolesRes.json();
      if (rolesData) {
        setRoleAssignments(rolesData);
      }
      if (agentsRes.ok) {
        const agentsData = await agentsRes.json();
        if (Array.isArray(agentsData?.data)) {
          setAgentsList(agentsData.data);
        }
      }
    } catch (err) {
      if (err?.name === 'AbortError') return;
      console.error('Failed to fetch models/roles in settings', err);
      setModelsList([]);
      setModelsStatus('offline');
    }
  };

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;

    fetch(`${API_BASE}/settings`, { signal })
      .then((res) => res.json())
      .then((data) => {
        if (signal.aborted) return;
        if (data.nine_router_api_key) {
          setApiKeyPreview(data.nine_router_api_key);
          setApiKey('');
          setApiKeyDirty(false);
        }
        if (data.tavily_api_key) {
          setTavilyKeyPreview(data.tavily_api_key);
          setTavilyApiKey('');
          setTavilyKeyDirty(false);
        }
        if (data.brave_api_key) {
          setBraveKeyPreview(data.brave_api_key);
          setBraveApiKey('');
          setBraveKeyDirty(false);
        }
        if (data.nine_router_base_url) setBaseUrl(data.nine_router_base_url);
        if (data.default_model) setDefaultModel(data.default_model);
        if (data.subagent_model !== undefined) setSubagentModel(data.subagent_model || '');
        if (data.default_temperature !== undefined) {
          setDefaultTemperature(data.default_temperature === null || data.default_temperature === '' ? null : Number(data.default_temperature));
        }
        if (data.max_tokens !== undefined) setMaxTokens(data.max_tokens);
        if (data.system_instructions !== undefined) setSystemInstructions(data.system_instructions);
        if (data.execution_mode) setExecutionMode(data.execution_mode);
        if (data.max_steps !== undefined) setMaxSteps(data.max_steps);
        if (data.show_thinking !== undefined) setShowThinking(Boolean(data.show_thinking));
        if (data.theme_accent) setThemeAccent(data.theme_accent);
        if (data.verify_citations !== undefined) setVerifyCitations(Boolean(data.verify_citations));
        if (data.max_parallel_subagents !== undefined) setMaxParallelSubagents(data.max_parallel_subagents);
        if (data.default_subagent_budget !== undefined) setDefaultSubagentBudget(data.default_subagent_budget);
        if (data.search_provider) setSearchProvider(data.search_provider);
        if (data.searxng_url !== undefined) setSearxngUrl(data.searxng_url || '');
      })
      .catch((err) => {
        if (err?.name === 'AbortError' || signal.aborted) return;
        console.error('Failed to fetch settings', err);
      });

    Promise.all([
      fetch(`${API_BASE}/models`, { signal }),
      fetch(`${API_BASE}/roles`, { signal }),
      fetch(`${API_BASE}/agents`, { signal }),
    ])
      .then(async ([modelsRes, rolesRes, agentsRes]) => {
        const [modelsData, rolesData, agentsData] = await Promise.all([
          modelsRes.json(),
          rolesRes.json(),
          agentsRes.ok ? agentsRes.json() : Promise.resolve({ data: [] }),
        ]);
        if (signal.aborted) return;
        const models = Array.isArray(modelsData?.data) ? modelsData.data : [];
        const isOnline = modelsData?.router_online !== undefined ? Boolean(modelsData.router_online) : models.length > 0;
        setModelsList(isOnline ? models : []);
        setModelsStatus(isOnline && models.length > 0 ? 'online' : 'offline');
        if (rolesData) {
          setRoleAssignments(rolesData);
        }
        if (Array.isArray(agentsData?.data)) {
          setAgentsList(agentsData.data);
        }
      })
      .catch((err) => {
        if (err?.name === 'AbortError' || signal.aborted) return;
        console.error('Failed to fetch models/roles in settings', err);
        setModelsList([]);
        setModelsStatus('offline');
      });

    return () => {
      controller.abort();
    };
  }, []);

  const handleTestConnection = async () => {
    setTestingConnection(true);
    setTestResult(null);
    try {
      const body = { base_url: baseUrl };
      if (apiKeyDirty) {
        body.api_key = apiKey;
      }
      const res = await fetch(`${API_BASE}/settings/test`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      const data = await res.json();
      setTestResult(data);
      if (data.status === 'success') {
        fetchModelsAndRoles(true);
      } else {
        setModelsList([]);
        setModelsStatus('offline');
      }
    } catch {
      setTestResult({ status: 'error', message: 'Backend unreachable or request timed out.' });
    } finally {
      setTestingConnection(false);
    }
  };

  const handleSave = async () => {
    setIsSaving(true);
    setSaveStatus('');
    try {
      const payload = {
        nine_router_base_url: baseUrl,
        default_model: defaultModel,
        subagent_model: subagentModel.trim(),
        default_temperature:
          defaultTemperature === null || defaultTemperature === '' ? null : parseFloat(defaultTemperature),
        max_tokens: parseInt(maxTokens, 10),
        system_instructions: systemInstructions,
        execution_mode: executionMode,
        max_steps: parseInt(maxSteps, 10),
        show_thinking: showThinking,
        theme_accent: themeAccent,
        verify_citations: verifyCitations,
        max_parallel_subagents: Math.max(1, Math.min(10, parseInt(maxParallelSubagents, 10) || 5)),
        default_subagent_budget: Math.max(1, Math.min(30, parseInt(defaultSubagentBudget, 10) || 8)),
        search_provider: searchProvider,
        searxng_url: searxngUrl.trim(),
      };

      // Only send secret fields if explicitly edited by the user
      if (apiKeyDirty) payload.nine_router_api_key = apiKey.trim();
      if (tavilyKeyDirty) payload.tavily_api_key = tavilyApiKey.trim();
      if (braveKeyDirty) payload.brave_api_key = braveApiKey.trim();

      const res = await fetch(`${API_BASE}/settings`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });

      for (const role of Object.keys(dirtyRoles)) {
        const rawModel = roleAssignments[role];
        const modelToSave = !rawModel || rawModel === DEFAULT_ROLE_KEY ? '' : String(rawModel);
        try {
          await fetch(`${API_BASE}/roles`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ role, model_name: modelToSave }),
          });
        } catch (e) {
          console.error(`Failed to update role ${role}`, e);
        }
      }

      if (res.ok) {
        setSaveStatus('Settings saved successfully.');
        if (onSettingsUpdated) {
          onSettingsUpdated(payload);
        }
        setTimeout(() => onClose(), 900);
      } else {
        setSaveStatus('Failed to save settings.');
      }
    } catch {
      setSaveStatus('Error connecting to backend.');
    } finally {
      setIsSaving(false);
    }
  };

  const handleThemeChange = (newTheme) => {
    setThemeAccent(newTheme);
    document.documentElement.setAttribute('data-theme', newTheme);
  };

  return (
    <div
      className="fixed inset-0 bg-black/70 backdrop-blur-sm z-[60] flex items-center justify-center p-4 sm:p-6 animate-in fade-in duration-200"
      role="dialog"
      aria-modal="true"
      aria-labelledby="settings-modal-title"
      data-testid="settings-modal"
    >
      <div className="w-full max-w-5xl h-[85vh] bg-[#14161d] border border-white/[0.08] rounded-2xl shadow-2xl shadow-black/80 flex flex-col overflow-hidden">
        {/* Modal Header */}
        <div className="flex items-center justify-between px-6 py-4 border-b border-white/[0.08] bg-[#14161d]">
          <div className="flex flex-col gap-0.5">
            <h1 id="settings-modal-title" className="text-base font-semibold text-zinc-100 flex items-center gap-2">
              <span className="text-zinc-400 font-mono text-xs">&gt;_</span>
              System &amp; Agent Configuration
            </h1>
            <span className="text-xs text-zinc-400">
              Multi-agent orchestration, search providers, and generation parameters
            </span>
          </div>
          <button
            type="button"
            aria-label="Close settings"
            className="p-1.5 text-zinc-400 hover:text-zinc-200 hover:bg-white/5 rounded-lg transition-colors cursor-pointer"
            onClick={onClose}
          >
            <X size={18} />
          </button>
        </div>

        {/* Modal Content with Tabs */}
        <div className="flex flex-row overflow-hidden flex-1">
          {/* Navigation Sidebar */}
          <nav aria-label="Settings sections" className="w-48 bg-[#14161d] border-r border-white/[0.08] flex flex-col shrink-0 select-none">
            <button
              type="button"
              className={`w-full text-left px-4 py-3 text-xs flex items-center gap-2.5 transition-colors cursor-pointer ${
                activeTab === 'agent'
                  ? 'text-zinc-100 bg-white/[0.06] border-l-2 border-zinc-200 font-medium'
                  : 'text-zinc-400 hover:text-zinc-200 hover:bg-white/[0.02]'
              }`}
              onClick={() => setActiveTab('agent')}
            >
              <Bot size={15} aria-hidden="true" /> Agent &amp; Rules
            </button>
            <button
              type="button"
              className={`w-full text-left px-4 py-3 text-xs flex items-center gap-2.5 transition-colors cursor-pointer ${
                activeTab === 'connectivity'
                  ? 'text-zinc-100 bg-white/[0.06] border-l-2 border-zinc-200 font-medium'
                  : 'text-zinc-400 hover:text-zinc-200 hover:bg-white/[0.02]'
              }`}
              onClick={() => setActiveTab('connectivity')}
            >
              <Wifi size={15} aria-hidden="true" /> Connectivity &amp; Search
            </button>
            <button
              type="button"
              className={`w-full text-left px-4 py-3 text-xs flex items-center gap-2.5 transition-colors cursor-pointer ${
                activeTab === 'generation'
                  ? 'text-zinc-100 bg-white/[0.06] border-l-2 border-zinc-200 font-medium'
                  : 'text-zinc-400 hover:text-zinc-200 hover:bg-white/[0.02]'
              }`}
              onClick={() => setActiveTab('generation')}
            >
              <Sliders size={15} aria-hidden="true" /> Defaults &amp; Models
            </button>
            <button
              type="button"
              className={`w-full text-left px-4 py-3 text-xs flex items-center gap-2.5 transition-colors cursor-pointer ${
                activeTab === 'theme'
                  ? 'text-zinc-100 bg-white/[0.06] border-l-2 border-zinc-200 font-medium'
                  : 'text-zinc-400 hover:text-zinc-200 hover:bg-white/[0.02]'
              }`}
              onClick={() => setActiveTab('theme')}
            >
              <Palette size={15} aria-hidden="true" /> Interface &amp; Theme
            </button>
          </nav>

          {/* Tab Panes */}
          <div className="flex-1 overflow-y-auto p-6 bg-[#0d0e12] custom-scrollbar">
            {/* TAB 1: AGENT & RULES */}
            {activeTab === 'agent' && (
              <div className="space-y-6">
                <div>
                  <h2 className="text-sm font-semibold text-zinc-100 mb-1">Agent System Rules &amp; Parallelism</h2>
                  <p className="text-xs text-zinc-400">
                    Define global instructions, safety gates, parallel subagent limits, and citation verification.
                  </p>
                </div>

                <Textarea
                  label="System Instructions / Custom Persona Rules"
                  hint="Injected directly into the Lead Agent orchestrator prompt."
                  rows={5}
                  value={systemInstructions}
                  onChange={setSystemInstructions}
                  placeholder="E.g., Always use TypeScript, follow functional programming patterns..."
                  inputClassName="font-mono text-xs leading-relaxed"
                />

                <div className="flex flex-wrap items-end gap-4">
                  <div className="space-y-2 flex-1 min-w-[240px]">
                    <span className="text-xs font-medium text-zinc-300 uppercase tracking-wider block">
                      Execution Safety Mode
                    </span>
                    <div className="flex gap-2">
                      <button
                        type="button"
                        aria-pressed={executionMode === 'auto'}
                        className={`px-3.5 py-1.5 text-xs font-medium border rounded-lg flex items-center gap-2 transition-colors cursor-pointer ${
                          executionMode === 'auto'
                            ? 'border-white/20 bg-white/10 text-zinc-100 shadow-sm'
                            : 'border-white/[0.08] bg-[#14161d] text-zinc-400 hover:text-zinc-200 hover:bg-white/[0.04]'
                        }`}
                        onClick={() => setExecutionMode('auto')}
                      >
                        <Cpu size={14} aria-hidden="true" /> Autonomous
                      </button>
                      <button
                        type="button"
                        aria-pressed={executionMode === 'supervised'}
                        className={`px-3.5 py-1.5 text-xs font-medium border rounded-lg flex items-center gap-2 transition-colors cursor-pointer ${
                          executionMode === 'supervised'
                            ? 'border-white/20 bg-white/10 text-zinc-100 shadow-sm'
                            : 'border-white/[0.08] bg-[#14161d] text-zinc-400 hover:text-zinc-200 hover:bg-white/[0.04]'
                        }`}
                        onClick={() => setExecutionMode('supervised')}
                      >
                        <Shield size={14} aria-hidden="true" /> Supervised (Safe)
                      </button>
                    </div>
                  </div>

                  <div className="space-y-2 w-[140px]">
                    <label htmlFor="setting-max-steps" className="text-xs font-medium text-zinc-300 uppercase tracking-wider block">
                      Max Steps
                    </label>
                    <input
                      id="setting-max-steps"
                      type="number"
                      min={5}
                      max={100}
                      value={maxSteps}
                      onChange={(e) => setMaxSteps(e.target.value)}
                      className="w-full bg-[#14161d] border border-white/[0.08] text-zinc-200 px-3 py-1.5 rounded-lg outline-none focus:border-white/30 transition-all text-xs font-mono"
                    />
                  </div>
                </div>

                {/* v2 Orchestration Controls */}
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 pt-4 border-t border-white/[0.08]">
                  <div className="space-y-1.5">
                    <label
                      htmlFor="setting-max-parallel"
                      className="text-xs font-medium text-zinc-300 uppercase tracking-wider block"
                    >
                      Max Parallel Subagents
                    </label>
                    <input
                      id="setting-max-parallel"
                      type="number"
                      min={1}
                      max={10}
                      value={maxParallelSubagents}
                      onChange={(e) => setMaxParallelSubagents(e.target.value)}
                      className="w-full bg-[#14161d] border border-white/[0.08] text-zinc-200 px-3 py-2 rounded-lg outline-none focus:border-white/30 text-xs font-mono"
                    />
                    <p className="text-[11px] text-zinc-500">Maximum specialist lanes dispatched simultaneously per batch (1 to 10).</p>
                  </div>

                  <div className="space-y-1.5">
                    <label
                      htmlFor="setting-subagent-budget"
                      className="text-xs font-medium text-zinc-300 uppercase tracking-wider block"
                    >
                      Default Subagent Budget
                    </label>
                    <input
                      id="setting-subagent-budget"
                      type="number"
                      min={1}
                      max={30}
                      value={defaultSubagentBudget}
                      onChange={(e) => setDefaultSubagentBudget(e.target.value)}
                      className="w-full bg-[#14161d] border border-white/[0.08] text-zinc-200 px-3 py-2 rounded-lg outline-none focus:border-white/30 text-xs font-mono"
                    />
                    <p className="text-[11px] text-zinc-500">Default max tool calls allowed per subagent before synthesis (1 to 30).</p>
                  </div>
                </div>

                <div className="rounded-xl bg-[#14161d] border border-white/[0.08] p-4 flex items-center justify-between gap-4">
                  <div className="space-y-0.5">
                    <div className="text-xs font-semibold text-zinc-200">Verify Citations</div>
                    <p className="text-[11px] text-zinc-400">
                      Run the Citation Verifier after research or codebase synthesis to verify file references and URLs.
                    </p>
                  </div>
                  <Switch
                    data-testid="settings-verify-citations-switch"
                    isSelected={verifyCitations}
                    onChange={setVerifyCitations}
                    aria-label="Verify Citations"
                  />
                </div>

                {/* Unified Role Model Assignments (Lead, Workers, Post-Processors & Custom Agents) */}
                <div className="space-y-2 pt-4 border-t border-white/[0.08]" data-testid="unified-role-assignments">
                  <div className="text-xs font-medium text-zinc-200 uppercase tracking-wider flex items-center justify-between">
                    <span>Unified Agent Model Assignments</span>
                    <span className="text-[10px] px-2 py-0.5 rounded bg-white/5 text-zinc-300 border border-white/[0.08] uppercase font-mono tracking-wider">
                      agents/*/config.json
                    </span>
                  </div>
                  <p className="text-xs text-zinc-400 mt-1 mb-3">
                    Pin specific 9Router models to any configured agent (supervisors, workers, post-processors, or custom bundles).
                  </p>
                  <div className="grid grid-cols-[repeat(auto-fit,minmax(220px,1fr))] gap-3">
                    {(() => {
                      const modeOrder = { supervisor: 0, worker: 1, post_processor: 2 };
                      const byName = new Map();
                      for (const agent of agentsList) {
                        if (!agent?.name) continue;
                        const tempVal =
                          agent.llm && 'temperature' in agent.llm ? agent.llm.temperature : agent.temperature;
                        byName.set(agent.name, {
                          name: agent.name,
                          id: agent.id || agent.name,
                          mode: agent.execution_mode || 'worker',
                          enabled: agent.enabled !== false,
                          temperature: tempVal === undefined ? null : tempVal,
                          model: roleAssignments[agent.name] ?? agent.llm?.model ?? agent.model ?? '',
                        });
                      }
                      for (const [role, model] of Object.entries(roleAssignments || {})) {
                        if (!byName.has(role)) {
                          byName.set(role, {
                            name: role,
                            id: role.toLowerCase(),
                            mode: role === 'LeadAgent' ? 'supervisor' : role === 'Verifier' ? 'post_processor' : 'worker',
                            enabled: true,
                            temperature: null,
                            model: model || '',
                          });
                        }
                      }
                      const entries =
                        byName.size > 0
                          ? Array.from(byName.values()).sort(
                              (a, b) =>
                                (modeOrder[a.mode] ?? 1) - (modeOrder[b.mode] ?? 1) ||
                                a.name.localeCompare(b.name)
                            )
                          : [
                              { name: 'LeadAgent', id: 'lead_orchestrator', mode: 'supervisor', enabled: true, temperature: null, model: '' },
                              { name: 'Researcher', id: 'researcher', mode: 'worker', enabled: true, temperature: null, model: '' },
                              { name: 'CodebaseExplorer', id: 'codebase_explorer', mode: 'worker', enabled: true, temperature: null, model: '' },
                              { name: 'Coder', id: 'coder', mode: 'worker', enabled: true, temperature: null, model: '' },
                              { name: 'CodeReviewer', id: 'code_reviewer', mode: 'worker', enabled: true, temperature: null, model: '' },
                              { name: 'Verifier', id: 'citation_verifier', mode: 'post_processor', enabled: true, temperature: null, model: '' },
                            ];

                      return entries.map((entry) => {
                        const assigned = roleAssignments[entry.name] !== undefined ? roleAssignments[entry.name] : entry.model;
                        const selectedRoleKey = assigned || DEFAULT_ROLE_KEY;
                        const showSavedFallback = Boolean(assigned && !modelsList.some((m) => m.id === assigned));
                        const inheritBase =
                          entry.mode === 'supervisor'
                            ? defaultModel.split('/').pop()
                            : (subagentModel || defaultModel).split('/').pop();
                        const inheritLabel =
                          entry.mode === 'supervisor'
                            ? `Inherit Lead Default (${inheritBase})`
                            : `Inherit Subagent Default (${inheritBase})`;
                        const modeBadgeClass =
                          entry.mode === 'supervisor'
                            ? 'border-cyan-500/35 bg-cyan-500/10 text-cyan-300'
                            : entry.mode === 'post_processor'
                              ? 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300'
                              : 'border-white/15 bg-white/[0.05] text-zinc-300';

                        return (
                          <div
                            key={entry.name}
                            data-testid={`role-assignment-${entry.name}`}
                            className={`bg-[#14161d] p-3 rounded-xl border border-white/[0.08] space-y-2 ${
                              entry.enabled ? '' : 'opacity-65'
                            }`}
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="text-xs font-semibold text-zinc-100 truncate">{entry.name}</span>
                              <div className="flex items-center gap-1 shrink-0">
                                {!entry.enabled && (
                                  <span className="text-[9px] font-mono px-1.5 py-0.5 rounded border border-amber-500/35 bg-amber-500/10 text-amber-300">
                                    off
                                  </span>
                                )}
                                <span className={`text-[9px] font-mono px-1.5 py-0.5 rounded border ${modeBadgeClass}`}>
                                  {entry.mode === 'post_processor' ? 'post-processor' : entry.mode}
                                </span>
                              </div>
                            </div>
                            <Select
                              selectedKey={selectedRoleKey}
                              onSelectionChange={(key) => {
                                const nextVal = key === DEFAULT_ROLE_KEY ? '' : String(key);
                                setRoleAssignments((prev) => ({ ...prev, [entry.name]: nextVal }));
                                setDirtyRoles((prev) => ({ ...prev, [entry.name]: true }));
                              }}
                              aria-label={`${entry.name} Model`}
                              className="w-full"
                              renderValue={(items) => items[0]?.textValue}
                            >
                              <SelectItem key={DEFAULT_ROLE_KEY} id={DEFAULT_ROLE_KEY} textValue={inheritLabel}>
                                {inheritLabel}
                              </SelectItem>
                              {showSavedFallback && (
                                <SelectItem
                                  key={`saved:${assigned}`}
                                  id={assigned}
                                  textValue={`${assigned.split('/').pop()} (saved)`}
                                >
                                  {assigned.split('/').pop()} <span className="text-zinc-400 ml-2">(saved)</span>
                                </SelectItem>
                              )}
                              {modelsList.map((m) => (
                                <SelectItem
                                  key={m.id}
                                  id={m.id}
                                  textValue={`${m.name || m.id.split('/').pop()} (${m.tag || 'Fast'})`}
                                >
                                  {m.name || m.id.split('/').pop()}{' '}
                                  <span className="text-zinc-400 ml-2">({m.tag || 'Fast'})</span>
                                </SelectItem>
                              ))}
                            </Select>
                            <div className="text-[10px] font-mono text-zinc-400">
                              {entry.temperature === null || entry.temperature === undefined
                                ? 'temp: model default (null)'
                                : `temp: ${Number(entry.temperature).toFixed(2)}`}
                            </div>
                          </div>
                        );
                      });
                    })()}
                  </div>
                </div>
              </div>
            )}

            {/* TAB 2: CONNECTIVITY & SEARCH */}
            {activeTab === 'connectivity' && (
              <div className="space-y-6" data-testid="settings-connectivity-pane">
                <div>
                  <h2 className="text-sm font-semibold text-zinc-100 mb-1">Provider &amp; Router Connectivity</h2>
                  <p className="text-xs text-zinc-400">
                    Configure OpenAI-compatible API proxies (9Router, OpenRouter, Ollama, LM Studio).
                  </p>
                </div>

                <Input
                  name="nine_router_base_url"
                  label="API Base URL"
                  hint="Endpoint for OpenAI-compatible services (default: http://localhost:20128/v1)."
                  placeholder="http://localhost:20128/v1"
                  value={baseUrl}
                  onChange={setBaseUrl}
                  inputClassName="font-mono text-xs"
                />

                <div className="space-y-1.5">
                  <div className="flex items-center justify-between">
                    <label
                      htmlFor="setting-router-key"
                      className="text-xs font-medium text-zinc-300 uppercase tracking-wider"
                    >
                      Router API Key / Token
                    </label>
                    {apiKeyPreview && !apiKeyDirty && (
                      <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-emerald-500/10 border border-emerald-500/20 text-emerald-300">
                        Saved: {apiKeyPreview}
                      </span>
                    )}
                  </div>
                  <div className="relative flex items-center">
                    <input
                      id="setting-router-key"
                      name="nine_router_api_key"
                      type={showKey ? 'text' : 'password'}
                      value={apiKey}
                      onChange={(e) => {
                        setApiKey(e.target.value);
                        setApiKeyDirty(true);
                      }}
                      placeholder={
                        apiKeyPreview
                          ? `Leave blank to keep saved key (${apiKeyPreview})`
                          : 'sk-...'
                      }
                      className="w-full bg-[#14161d] border border-white/[0.08] text-zinc-200 px-3 py-2 pr-10 rounded-lg outline-none focus:border-white/30 transition-all text-xs font-mono"
                    />
                    <button
                      type="button"
                      className="absolute right-2 p-1.5 text-zinc-400 hover:text-zinc-200 transition-colors cursor-pointer"
                      onClick={() => setShowKey(!showKey)}
                      aria-label={showKey ? 'Hide router API key' : 'Show router API key'}
                    >
                      {showKey ? <EyeOff size={15} /> : <Eye size={15} />}
                    </button>
                  </div>
                  <p className="text-[11px] text-zinc-400">
                    Saved strictly to backend/.env. Untouched secret fields preserve existing keys.
                  </p>
                </div>

                {/* Connection Ping Box */}
                <div className="flex flex-wrap items-center gap-3">
                  <button
                    type="button"
                    className="flex items-center gap-2 px-3.5 py-1.5 text-xs font-medium border border-white/[0.08] bg-white/[0.04] text-zinc-300 rounded-lg hover:bg-white/[0.08] hover:text-zinc-100 transition-colors cursor-pointer"
                    onClick={handleTestConnection}
                    disabled={testingConnection}
                  >
                    <Activity size={13} className={testingConnection ? 'animate-spin' : ''} aria-hidden="true" />
                    {testingConnection ? 'Probing router...' : 'Test Connection'}
                  </button>

                  {testResult && (
                    <div
                      className={`flex items-center gap-2 px-3 py-1.5 rounded-lg text-xs font-medium ${
                        testResult.status === 'success'
                          ? 'text-emerald-400 bg-emerald-500/10 border border-emerald-500/20'
                          : 'text-rose-400 bg-rose-500/10 border border-rose-500/20'
                      }`}
                    >
                      {testResult.status === 'success' ? (
                        <>
                          <CheckCircle2 size={13} aria-hidden="true" />
                          <span>
                            Latency: {testResult.latency_ms}ms | Models: {testResult.models_found}
                          </span>
                        </>
                      ) : (
                        <>
                          <AlertTriangle size={13} aria-hidden="true" />
                          <span>{testResult.message}</span>
                        </>
                      )}
                    </div>
                  )}
                </div>

                {/* Web Search Providers Section */}
                <div className="pt-5 border-t border-white/[0.08] space-y-4">
                  <div className="flex items-center gap-2">
                    <Globe size={15} className="text-zinc-400" aria-hidden="true" />
                    <div>
                      <h3 className="text-sm font-semibold text-zinc-100">Web Search Providers</h3>
                      <p className="text-xs text-zinc-400">
                        Configure live web search backends used by Researcher subagents.
                      </p>
                    </div>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                    <div className="space-y-1.5">
                      <label
                        id="setting-search-provider-label"
                        className="text-xs font-medium text-zinc-300 uppercase tracking-wider block"
                      >
                        Search Provider
                      </label>
                      <Select
                        id="setting-search-provider"
                        data-testid="setting-search-provider-select"
                        selectedKey={searchProvider}
                        onSelectionChange={(key) => setSearchProvider(String(key))}
                        aria-labelledby="setting-search-provider-label"
                        className="w-full"
                        renderValue={(items) => items[0]?.textValue}
                      >
                        {SEARCH_PROVIDERS.map((p) => (
                          <SelectItem key={p.id} id={p.id} textValue={p.label}>
                            {p.label}
                          </SelectItem>
                        ))}
                      </Select>
                    </div>

                    <div className="space-y-1.5">
                      <label htmlFor="setting-searxng-url" className="text-xs font-medium text-zinc-300 uppercase tracking-wider block">
                        SearXNG URL
                      </label>
                      <input
                        id="setting-searxng-url"
                        type="url"
                        value={searxngUrl}
                        onChange={(e) => setSearxngUrl(e.target.value)}
                        placeholder="http://localhost:8888"
                        className="w-full bg-[#14161d] border border-white/[0.08] text-zinc-200 px-3 py-2 rounded-lg outline-none focus:border-white/30 text-xs font-mono"
                      />
                    </div>
                  </div>

                  {/* Tavily API Key */}
                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between">
                      <label htmlFor="setting-tavily-key" className="text-xs font-medium text-zinc-300 uppercase tracking-wider">
                        Tavily API Key
                      </label>
                      {tavilyKeyPreview && !tavilyKeyDirty && (
                        <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-emerald-500/10 border border-emerald-500/20 text-emerald-300">
                          Saved: {tavilyKeyPreview}
                        </span>
                      )}
                    </div>
                    <div className="relative flex items-center">
                      <input
                        id="setting-tavily-key"
                        type={showTavilyKey ? 'text' : 'password'}
                        value={tavilyApiKey}
                        onChange={(e) => {
                          setTavilyApiKey(e.target.value);
                          setTavilyKeyDirty(true);
                        }}
                        placeholder={
                          tavilyKeyPreview
                            ? `Leave blank to keep saved key (${tavilyKeyPreview})`
                            : 'tvly-...'
                        }
                        className="w-full bg-[#14161d] border border-white/[0.08] text-zinc-200 px-3 py-2 pr-10 rounded-lg outline-none focus:border-white/30 text-xs font-mono"
                      />
                      <button
                        type="button"
                        onClick={() => setShowTavilyKey((prev) => !prev)}
                        aria-label={showTavilyKey ? 'Hide Tavily API key' : 'Show Tavily API key'}
                        className="absolute right-2 p-1.5 text-zinc-400 hover:text-zinc-200 cursor-pointer"
                      >
                        {showTavilyKey ? <EyeOff size={15} /> : <Eye size={15} />}
                      </button>
                    </div>
                  </div>

                  {/* Brave API Key */}
                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between">
                      <label htmlFor="setting-brave-key" className="text-xs font-medium text-zinc-300 uppercase tracking-wider">
                        Brave Search API Key
                      </label>
                      {braveKeyPreview && !braveKeyDirty && (
                        <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-emerald-500/10 border border-emerald-500/20 text-emerald-300">
                          Saved: {braveKeyPreview}
                        </span>
                      )}
                    </div>
                    <div className="relative flex items-center">
                      <input
                        id="setting-brave-key"
                        type={showBraveKey ? 'text' : 'password'}
                        value={braveApiKey}
                        onChange={(e) => {
                          setBraveApiKey(e.target.value);
                          setBraveKeyDirty(true);
                        }}
                        placeholder={
                          braveKeyPreview
                            ? `Leave blank to keep saved key (${braveKeyPreview})`
                            : 'BSA...'
                        }
                        className="w-full bg-[#14161d] border border-white/[0.08] text-zinc-200 px-3 py-2 pr-10 rounded-lg outline-none focus:border-white/30 text-xs font-mono"
                      />
                      <button
                        type="button"
                        onClick={() => setShowBraveKey((prev) => !prev)}
                        aria-label={showBraveKey ? 'Hide Brave API key' : 'Show Brave API key'}
                        className="absolute right-2 p-1.5 text-zinc-400 hover:text-zinc-200 cursor-pointer"
                      >
                        {showBraveKey ? <EyeOff size={15} /> : <Eye size={15} />}
                      </button>
                    </div>
                  </div>
                </div>
              </div>
            )}

            {/* TAB 3: GENERATION DEFAULTS & MODELS */}
            {activeTab === 'generation' && (
              <div className="space-y-6">
                <div>
                  <h2 className="text-sm font-semibold text-zinc-100 mb-1">Model &amp; Generation Defaults</h2>
                  <p className="text-xs text-zinc-400">
                    Configure Lead Agent model, fast Subagent model, completion length, and temperature.
                  </p>
                </div>

                {/* Default Lead Model */}
                <div className="space-y-2">
                  <div className="flex justify-between items-center">
                    <label htmlFor="setting-default-model" className="text-xs font-medium text-zinc-300 uppercase tracking-wider">
                      Default Lead Model
                    </label>
                    <span className="text-[10px] px-2 py-0.5 rounded-full bg-white/5 text-zinc-300 border border-white/[0.08] uppercase font-mono tracking-wider">
                      {modelsStatus === 'loading'
                        ? 'Loading...'
                        : modelsList.length > 0
                          ? `${modelsList.length} Models`
                          : 'Router offline'}
                    </span>
                  </div>

                  {modelsList.length > 0 ? (
                    <Select
                      selectedKey={defaultModel}
                      onSelectionChange={(key) => setDefaultModel(key)}
                      aria-label="Default Lead Model"
                      className="w-full"
                      renderValue={(items) => items[0]?.textValue}
                    >
                      {defaultModel && !modelsList.some((m) => m.id === defaultModel) && (
                        <SelectItem
                          key={`saved:${defaultModel}`}
                          id={defaultModel}
                          textValue={`${defaultModel.split('/').pop()} (saved)`}
                        >
                          {defaultModel.split('/').pop()} <span className="text-zinc-500 ml-2">(saved)</span>
                        </SelectItem>
                      )}
                      {modelsList.map((m) => (
                        <SelectItem
                          key={m.id}
                          id={m.id}
                          textValue={`${m.name || m.id.split('/').pop()} (${m.provider})`}
                        >
                          {m.name || m.id.split('/').pop()}{' '}
                          <span className="text-zinc-500 ml-2">({m.provider})</span>
                        </SelectItem>
                      ))}
                    </Select>
                  ) : (
                    <input
                      id="setting-default-model"
                      type="text"
                      value={defaultModel}
                      onChange={(e) => setDefaultModel(e.target.value)}
                      placeholder="e.g. ag/gemini-4-hydrogen"
                      className="w-full bg-[#14161d] border border-white/[0.08] text-zinc-200 px-3 py-2 rounded-lg outline-none focus:border-white/30 text-xs font-mono"
                    />
                  )}
                  <p className="text-[11px] text-zinc-500">
                    Primary model used by the Lead Agent orchestrator.
                  </p>
                </div>

                {/* Subagent Model (Phase 3 v2) */}
                <div className="space-y-2">
                  <label htmlFor="setting-subagent-model" className="text-xs font-medium text-zinc-300 uppercase tracking-wider block">
                    Subagent Model (Fast Workers &amp; Verifier)
                  </label>

                  {modelsList.length > 0 ? (
                    <Select
                      selectedKey={subagentModel || AUTO_SUBAGENT_KEY}
                      onSelectionChange={(key) => setSubagentModel(key === AUTO_SUBAGENT_KEY ? '' : String(key))}
                      aria-label="Subagent Model"
                      className="w-full"
                      renderValue={(items) => items[0]?.textValue}
                    >
                      <SelectItem key={AUTO_SUBAGENT_KEY} id={AUTO_SUBAGENT_KEY} textValue="Auto (Inherit fast default)">
                        Auto (Inherit fast default)
                      </SelectItem>
                      {subagentModel && !modelsList.some((m) => m.id === subagentModel) && (
                        <SelectItem
                          key={`saved:${subagentModel}`}
                          id={subagentModel}
                          textValue={`${subagentModel.split('/').pop()} (saved)`}
                        >
                          {subagentModel.split('/').pop()} <span className="text-zinc-500 ml-2">(saved)</span>
                        </SelectItem>
                      )}
                      {modelsList.map((m) => (
                        <SelectItem
                          key={m.id}
                          id={m.id}
                          textValue={`${m.name || m.id.split('/').pop()} (${m.provider})`}
                        >
                          {m.name || m.id.split('/').pop()}{' '}
                          <span className="text-zinc-500 ml-2">({m.provider})</span>
                        </SelectItem>
                      ))}
                    </Select>
                  ) : (
                    <input
                      id="setting-subagent-model"
                      type="text"
                      value={subagentModel}
                      onChange={(e) => setSubagentModel(e.target.value)}
                      placeholder="Leave empty for automatic fast model selection"
                      className="w-full bg-[#14161d] border border-white/[0.08] text-zinc-200 px-3 py-2 rounded-lg outline-none focus:border-white/30 text-xs font-mono"
                    />
                  )}
                  <p className="text-[11px] text-zinc-500">
                    Optional faster/cheaper model used for parallel subagent lanes and citation verification.
                  </p>
                </div>

                {/* Temperature (Nullable Override + Agent Bundle Note) */}
                <div className="space-y-3 rounded-xl bg-[#14161d] border border-white/[0.08] p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <label
                      htmlFor="setting-temperature"
                      className="text-xs font-medium text-zinc-200 uppercase tracking-wider"
                    >
                      Default Generation Temperature:{' '}
                      <strong className="font-mono text-zinc-100">
                        {defaultTemperature === null ? 'Model Default (null)' : Number(defaultTemperature).toFixed(2)}
                      </strong>
                    </label>
                    <label className="inline-flex items-center gap-2 text-xs text-zinc-200 cursor-pointer">
                      <input
                        type="checkbox"
                        data-testid="settings-temperature-null-toggle"
                        checked={defaultTemperature === null}
                        onChange={(e) => setDefaultTemperature(e.target.checked ? null : 0.5)}
                        className="accent-cyan-400"
                      />
                      <span>Use agent / model default (null)</span>
                    </label>
                  </div>

                  {defaultTemperature !== null && (
                    <>
                      <input
                        id="setting-temperature"
                        type="range"
                        min="0.0"
                        max="2.0"
                        step="0.05"
                        value={defaultTemperature}
                        onChange={(e) => setDefaultTemperature(parseFloat(e.target.value))}
                        className="w-full h-1.5 bg-zinc-800 rounded-lg appearance-none cursor-pointer accent-zinc-200"
                      />
                      <div className="flex justify-between text-[11px] text-zinc-400">
                        <span>0.0 (Deterministic)</span>
                        <span>0.7 (Balanced)</span>
                        <span>2.0 (Creative)</span>
                      </div>
                    </>
                  )}

                  <p
                    data-testid="nullable-temperature-note"
                    className="text-xs text-zinc-400 leading-relaxed pt-2 border-t border-white/[0.08]"
                  >
                    Agent bundles under <code className="font-mono text-zinc-300">agents/&lt;id&gt;/config.json</code> default{' '}
                    <code className="font-mono text-zinc-300">llm.temperature</code> to <code className="font-mono text-zinc-300">null</code> so 9Router reasoning and effort models use upstream defaults without HTTP 400 errors. Configure per-agent overrides in the Agent Workplace Editor.
                  </p>
                </div>

                {/* Max Completion Tokens */}
                <div className="space-y-2">
                  <span className="text-xs font-medium text-zinc-300 uppercase tracking-wider block">
                    Max Completion Tokens
                  </span>
                  <Select
                    selectedKey={String(maxTokens)}
                    onSelectionChange={(key) => setMaxTokens(Number(key))}
                    aria-label="Max Completion Tokens"
                    className="w-full"
                    renderValue={(items) => items[0]?.textValue}
                  >
                    <SelectItem id="2048" textValue="2,048 Tokens (Compact)">2,048 Tokens (Compact)</SelectItem>
                    <SelectItem id="4096" textValue="4,096 Tokens (Standard)">4,096 Tokens (Standard)</SelectItem>
                    <SelectItem id="8192" textValue="8,192 Tokens (Extended Context)">8,192 Tokens (Extended Context)</SelectItem>
                    <SelectItem id="16384" textValue="16,384 Tokens (Deep Reasoning)">16,384 Tokens (Deep Reasoning)</SelectItem>
                  </Select>
                </div>
              </div>
            )}

            {/* TAB 4: INTERFACE & THEME */}
            {activeTab === 'theme' && (
              <div className="space-y-6">
                <div>
                  <h2 className="text-sm font-semibold text-zinc-100 mb-1">Interface &amp; Reasoning Display</h2>
                  <p className="text-xs text-zinc-400">
                    Customize accent lighting and whether reasoning traces are shown in chat.
                  </p>
                </div>

                <div className="space-y-2">
                  <span className="text-xs font-medium text-zinc-300 uppercase tracking-wider block">
                    Accent Color Theme
                  </span>
                  <div className="grid grid-cols-2 gap-3">
                    {THEME_PRESETS.map((t) => (
                      <button
                        key={t.id}
                        type="button"
                        aria-pressed={themeAccent === t.id}
                        className={`p-3 rounded-xl border cursor-pointer transition-all flex items-center gap-3 text-left ${
                          themeAccent === t.id
                            ? 'border-white/30 bg-white/[0.08] shadow-sm'
                            : 'border-white/[0.08] bg-[#14161d] hover:border-white/20'
                        }`}
                        onClick={() => handleThemeChange(t.id)}
                      >
                        <div
                          className="w-6 h-6 rounded-full shrink-0 ring-2 ring-white/10"
                          style={{ backgroundColor: t.hex }}
                          aria-hidden="true"
                        />
                        <div className="flex flex-col">
                          <span className="text-xs font-semibold text-zinc-200">{t.name}</span>
                          <span className="text-[11px] text-zinc-500">{t.desc}</span>
                        </div>
                        {themeAccent === t.id && <span className="text-zinc-200 ml-auto font-bold">&bull;</span>}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="rounded-xl bg-[#14161d] border border-white/[0.08] p-4 flex items-center justify-between gap-4">
                  <div className="space-y-0.5">
                    <div className="text-xs font-semibold text-zinc-200">Show Reasoning &amp; Multi-Agent Traces</div>
                    <p className="text-[11px] text-zinc-400">
                      Display live thinking lanes and collapsible trace cards inside conversation messages.
                    </p>
                  </div>
                  <Switch
                    data-testid="settings-show-thinking-switch"
                    isSelected={showThinking}
                    onChange={setShowThinking}
                    aria-label="Show Reasoning and Multi-Agent Traces"
                  />
                </div>
              </div>
            )}
          </div>
        </div>

        {/* Modal Status Banner */}
        {saveStatus && (
          <div
            role="status"
            aria-live="polite"
            className={`flex items-center px-6 py-3 text-xs font-medium border-y ${
              saveStatus.includes('success')
                ? 'text-emerald-400 bg-emerald-500/10 border-emerald-500/20'
                : 'text-rose-400 bg-rose-500/10 border-rose-500/20'
            }`}
          >
            {saveStatus}
          </div>
        )}

        {/* Modal Footer */}
        <div className="flex items-center justify-end gap-3 px-6 py-4 border-t border-white/[0.08] bg-[#14161d]">
          <button
            type="button"
            className="px-4 py-2 text-xs font-medium text-zinc-400 hover:text-zinc-200 transition-colors cursor-pointer"
            onClick={onClose}
          >
            Discard
          </button>
          <button
            type="button"
            data-testid="settings-save-button"
            className="flex items-center gap-2 px-5 py-2 text-xs font-semibold text-zinc-900 bg-zinc-200 hover:bg-white rounded-lg shadow-sm transition-all cursor-pointer disabled:opacity-50"
            onClick={handleSave}
            disabled={isSaving}
          >
            <Save size={14} aria-hidden="true" /> {isSaving ? 'Saving...' : 'Save & Apply'}
          </button>
        </div>
      </div>
    </div>
  );
};

export default SettingsModal;
