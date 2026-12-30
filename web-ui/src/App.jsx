import React, { useState, useEffect, useRef, useCallback, lazy, Suspense } from 'react';
import ReactMarkdown from 'react-markdown';
import {
  Send,
  Square,
  Bot,
  User,
  Cpu,
  Users,
  Activity,
  Sparkles,
  AlertCircle,
  RotateCcw,
  X,
  FolderTree,
  FolderGit2,
  Menu,
  Loader2,
} from 'lucide-react';
import Sidebar from './components/Sidebar';
import ProjectSelector from './components/ProjectSelector';
import ModelSelector from './components/ModelSelector';
import ThinkingBlock from './components/ThinkingBlock';
import ThinkingIndicator from './components/ThinkingIndicator';
import TerminalApprovalCard from './components/TerminalApprovalCard';
import TelemetryPanel from './components/TelemetryPanel';
import {
  extractThinking,
  createEmptyLiveTrace,
  liveTraceToCanonicalTrace,
  accumulateSubagentTokens,
  buildCancelledAssistantMessage,
  stripArtifactPrefix,
} from './utils/thinkingParser';
import './index.css';

const WorkspaceTreeDrawer = lazy(() => import('./components/WorkspaceTreeDrawer'));
const SettingsModal = lazy(() => import('./components/SettingsModal'));
const AgentWorkplaceModal = lazy(() => import('./components/AgentWorkplaceModal'));
let agentWorkplaceGraphPromise = null;
let preloadedAgentWorkplaceGraph = null;
const loadAgentWorkplaceGraph = () => {
  if (!agentWorkplaceGraphPromise) {
    agentWorkplaceGraphPromise = import('./components/AgentWorkplaceGraph')
      .then((mod) => {
        preloadedAgentWorkplaceGraph = mod.default;
        return mod;
      })
      .catch((err) => {
        agentWorkplaceGraphPromise = null;
        throw err;
      });
  }
  return agentWorkplaceGraphPromise;
};
const preloadAgentWorkplaceGraph = () => {
  loadAgentWorkplaceGraph().catch(() => {});
};
const LazyAgentWorkplaceGraph = lazy(loadAgentWorkplaceGraph);

const API_BASE = 'http://localhost:8000/api';

function getSafeMarkdownHref(rawHref) {
  if (typeof rawHref !== 'string') return null;
  const trimmed = rawHref.trim();
  if (!trimmed) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
      return { href: parsed.href, external: true };
    }
    if (parsed.protocol === 'mailto:') {
      return { href: parsed.href, external: false };
    }
    return null;
  } catch {
    return null;
  }
}

const MARKDOWN_COMPONENTS = {
  a({ href, children, ...props }) {
    const safe = getSafeMarkdownHref(href);
    if (!safe) {
      return <span className="text-zinc-300">{children}</span>;
    }
    return (
      <a
        {...props}
        href={safe.href}
        target={safe.external ? '_blank' : undefined}
        rel={safe.external ? 'noopener noreferrer' : undefined}
        className="text-cyan-300 hover:text-cyan-200 underline underline-offset-2 decoration-cyan-400/60 hover:decoration-cyan-300 transition-colors focus-visible:outline-2 focus-visible:outline-cyan-400 rounded-xs"
      >
        {children}
      </a>
    );
  },
  pre({ children, ...props }) {
    return (
      <pre
        className="bg-[#161822] border border-white/[0.08] rounded-xl p-3.5 my-2.5 overflow-x-auto text-xs font-mono text-zinc-200 shadow-inner"
        {...props}
      >
        {children}
      </pre>
    );
  },
  code({ className, children, ...props }) {
    const isBlock = Boolean(className?.includes('language-')) || String(children).includes('\n');
    if (isBlock) {
      return (
        <code className={className} {...props}>
          {children}
        </code>
      );
    }
    return (
      <code
        className="font-mono text-[12px] bg-[#161822] text-zinc-200 px-1.5 py-0.5 rounded-md border border-white/[0.08]"
        {...props}
      >
        {children}
      </code>
    );
  },
};

function cloneLiveTrace(trace) {
  const clonedSubs = {};
  for (const [id, sub] of Object.entries(trace.subagents || {})) {
    clonedSubs[id] = {
      ...sub,
      thoughts: [...(sub.thoughts || [])],
      tools: (sub.tools || []).map((t) => ({ ...t })),
      artifacts: [...(sub.artifacts || [])],
      sources: [...(sub.sources || [])],
      tokens: sub.tokens ? { ...sub.tokens } : { input: 0, output: 0, total: 0 },
    };
  }
  return {
    plan: (trace.plan || []).map((s) => ({ ...s })),
    leadThoughts: (trace.leadThoughts || []).map((lt) => ({ ...lt })),
    subagents: clonedSubs,
    subagentOrder: [...(trace.subagentOrder || [])],
    verifier: trace.verifier ? { ...trace.verifier } : null,
  };
}

function countToolsInTrace(trace) {
  if (!trace) return 0;
  if (Array.isArray(trace.subagents)) {
    return trace.subagents.reduce((acc, s) => acc + (Array.isArray(s.tools) ? s.tools.length : (s.tools_used || 0)), 0);
  }
  if (trace.subagents && typeof trace.subagents === 'object') {
    return Object.values(trace.subagents).reduce(
      (acc, s) => acc + (Array.isArray(s?.tools) ? s.tools.length : (s?.toolsUsed || 0)),
      0
    );
  }
  return 0;
}

function dedupeArtifacts(existing = [], incoming = []) {
  const seen = new Set();
  const out = [];
  for (const raw of [...existing, ...incoming]) {
    const clean = stripArtifactPrefix(typeof raw === 'string' ? raw : raw?.uri || raw?.name || '');
    if (!clean || seen.has(clean)) continue;
    seen.add(clean);
    out.push(`artifact://${clean}`);
  }
  return out;
}

function App() {
  const [currentWorkspace, setCurrentWorkspace] = useState(null);
  const [showExplorer, setShowExplorer] = useState(false);
  const [isProjectSelectorOpen, setIsProjectSelectorOpen] = useState(false);
  const bottomIndicatorRef = useRef(null);
  const [sessions, setSessions] = useState([]);
  const [currentThread, setCurrentThread] = useState(() => {
    return typeof window !== 'undefined' ? new URLSearchParams(window.location.search).get('thread') : null;
  });
  const [mainView, setMainView] = useState(() => {
    return typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('view') === 'graph'
      ? 'graph'
      : 'stream';
  });
  const [messages, setMessages] = useState([]);
  const [inputText, setInputText] = useState('');
  const [isTyping, setIsTyping] = useState(false);
  const [showMobileSidebar, setShowMobileSidebar] = useState(false);
  const [elapsedSeconds, setElapsedSeconds] = useState(0);
  const [liveStatus, setLiveStatus] = useState('');
  const [liveReply, setLiveReply] = useState('');
  const [liveTrace, setLiveTrace] = useState(createEmptyLiveTrace);
  const [sessionPlan, setSessionPlan] = useState([]);
  const [sessionArtifacts, setSessionArtifacts] = useState([]);
  const [sessionSources, setSessionSources] = useState([]);
  const [artifactToPreview, setArtifactToPreview] = useState(null);
  const [showThinking, setShowThinking] = useState(true);
  const [activeAgentId, setActiveAgentId] = useState(null);
  const [activeAgentProgress, setActiveAgentProgress] = useState(null);
  const [peerDelegation, setPeerDelegation] = useState(null);
  const [pendingInterrupt, setPendingInterrupt] = useState(null);
  const [showSettings, setShowSettings] = useState(false);
  const [showWorkplace, setShowWorkplace] = useState(() => {
    return typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('modal') === 'workplace';
  });
  const [selectedAgent, setSelectedAgent] = useState(null);
  const [showTelemetry, setShowTelemetry] = useState(false);
  const [streamError, setStreamError] = useState(null);
  const [lastTokens, setLastTokens] = useState(null);
  const [lastDuration, setLastDuration] = useState(null);
  const [agents, setAgents] = useState([]);
  const [selectedModel, setSelectedModel] = useState('');
  const [temperature, setTemperature] = useState(null);
  const [availableModels, setAvailableModels] = useState([]);
  const [routerStatus, setRouterStatus] = useState('loading');
  const [isRefreshingModels, setIsRefreshingModels] = useState(false);

  const chatRef = useRef(null);
  const inputRef = useRef(null);
  const timerRef = useRef(null);
  const cleanupTimerRef = useRef(null);
  const stopAbortTimerRef = useRef(null);
  const abortControllerRef = useRef(null);
  const activeRunIdRef = useRef(0);
  const activeThreadRef = useRef(currentThread);
  const currentWorkspaceRef = useRef(currentWorkspace);
  const activeRunTraceRef = useRef(createEmptyLiveTrace());
  const activeRunReplyRef = useRef('');

  useEffect(() => {
    activeThreadRef.current = currentThread;
  }, [currentThread]);

  useEffect(() => {
    currentWorkspaceRef.current = currentWorkspace;
  }, [currentWorkspace]);

  useEffect(() => {
    if (typeof window === 'undefined') return undefined;
    if (typeof window.requestIdleCallback === 'function') {
      const idleId = window.requestIdleCallback(() => {
        preloadAgentWorkplaceGraph();
      }, { timeout: 1500 });
      return () => window.cancelIdleCallback?.(idleId);
    }
    const timeoutId = window.setTimeout(() => {
      preloadAgentWorkplaceGraph();
    }, 800);
    return () => window.clearTimeout(timeoutId);
  }, []);

  useEffect(() => {
    const handleGlobalKeyDown = (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'b') {
        e.preventDefault();
        setShowTelemetry((prev) => !prev);
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        inputRef.current?.focus();
      }
    };
    window.addEventListener('keydown', handleGlobalKeyDown);
    return () => window.removeEventListener('keydown', handleGlobalKeyDown);
  }, []);

  const fetchSessions = useCallback(async (signal = undefined) => {
    try {
      const res = await fetch(`${API_BASE}/sessions`, signal ? { signal } : undefined);
      const data = await res.json();
      if (!signal?.aborted && Array.isArray(data)) setSessions(data);
    } catch (err) {
      if (err?.name === 'AbortError' || signal?.aborted) return;
      console.error('Failed to fetch sessions', err);
    }
  }, []);

  const fetchCurrentWorkspace = useCallback(async (signal = undefined) => {
    try {
      const res = await fetch(`${API_BASE}/workspace`, signal ? { signal } : undefined);
      if (res.ok) {
        const data = await res.json();
        if (!signal?.aborted) setCurrentWorkspace(data);
      }
    } catch (err) {
      if (err?.name === 'AbortError' || signal?.aborted) return;
      console.error('Failed to load workspace', err);
    }
  }, []);

  const handleWorkspaceChange = useCallback(async (workspaceDataOrPath) => {
    if (
      typeof workspaceDataOrPath === 'string' ||
      (workspaceDataOrPath && !workspaceDataOrPath.name && workspaceDataOrPath.path)
    ) {
      const targetPath =
        typeof workspaceDataOrPath === 'string' ? workspaceDataOrPath : workspaceDataOrPath.path;
      try {
        const res = await fetch(`${API_BASE}/workspace`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ path: targetPath }),
        });
        if (res.ok) {
          const data = await res.json();
          setCurrentWorkspace(data);
          fetchSessions();
        }
      } catch (err) {
        console.error('Failed to switch workspace', err);
      }
    } else if (workspaceDataOrPath) {
      setCurrentWorkspace(workspaceDataOrPath);
      fetchSessions();
    }
  }, [fetchSessions]);

  const fetchAgents = useCallback(async (signal = undefined) => {
    try {
      const res = await fetch(`${API_BASE}/agents`, signal ? { signal } : undefined);
      const data = await res.json();
      if (!signal?.aborted && data && data.data) setAgents(data.data);
    } catch (err) {
      if (err?.name === 'AbortError' || signal?.aborted) return;
      console.error('Failed to load agents', err);
    }
  }, []);

  const fetchSettings = useCallback(async (signal = undefined) => {
    try {
      const res = await fetch(`${API_BASE}/settings`, signal ? { signal } : undefined);
      const data = await res.json();
      if (signal?.aborted) return;
      if (data.theme_accent) {
        document.documentElement.setAttribute('data-theme', data.theme_accent);
      }
      if (data.default_temperature !== undefined) {
        setTemperature(data.default_temperature === '' ? null : data.default_temperature);
      }
      if (data.default_model) {
        setSelectedModel(data.default_model);
      }
      if (data.show_thinking !== undefined) {
        setShowThinking(Boolean(data.show_thinking));
      }
    } catch (err) {
      if (err?.name === 'AbortError' || signal?.aborted) return;
      console.error('Failed to load settings in App', err);
    }
  }, []);

  const fetchModels = useCallback(async (force = false, signal = undefined) => {
    setIsRefreshingModels(true);
    try {
      const res = await fetch(
        `${API_BASE}/models${force ? '?refresh=true' : ''}`,
        signal ? { signal } : undefined
      );
      if (!res.ok) {
        throw new Error(`Models HTTP ${res.status}`);
      }
      const data = await res.json();
      if (signal?.aborted) return;
      const models = Array.isArray(data?.data) ? data.data : [];
      const isOnline = data?.router_online !== undefined ? Boolean(data.router_online) : models.length > 0;
      if (isOnline && models.length > 0) {
        setAvailableModels(models);
        setRouterStatus('online');
        setSelectedModel((prev) => {
          if (prev && models.find((m) => m.id === prev)) {
            return prev;
          }
          return data.active_model || models[0].id;
        });
      } else {
        setAvailableModels([]);
        setRouterStatus('offline');
        if (data?.active_model) {
          setSelectedModel((prev) => prev || data.active_model);
        }
      }
    } catch (err) {
      if (err?.name === 'AbortError' || signal?.aborted) return;
      console.error('Failed to fetch models', err);
      setAvailableModels([]);
      setRouterStatus('offline');
    } finally {
      if (!signal?.aborted) {
        setIsRefreshingModels(false);
      }
    }
  }, []);

  const cancelActiveStream = useCallback(() => {
    activeRunIdRef.current += 1;
    if (stopAbortTimerRef.current) {
      clearTimeout(stopAbortTimerRef.current);
      stopAbortTimerRef.current = null;
    }
    if (cleanupTimerRef.current) {
      clearTimeout(cleanupTimerRef.current);
      cleanupTimerRef.current = null;
    }
    if (timerRef.current) {
      clearInterval(timerRef.current);
      timerRef.current = null;
    }
    const prevThread = activeThreadRef.current;
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
      if (prevThread) {
        fetch(`${API_BASE}/chat/stop`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ thread_id: prevThread }),
        }).catch(() => {});
      }
    }
    setIsTyping(false);
    setElapsedSeconds(0);
    setLiveReply('');
    setLiveStatus('');
    setActiveAgentId(null);
    setActiveAgentProgress(null);
    setPeerDelegation(null);
  }, []);

  const loadSession = useCallback(async (threadId, autoSwitchWorkspace = true, signal = undefined) => {
    cancelActiveStream();
    setCurrentThread(threadId);
    activeThreadRef.current = threadId;
    setStreamError(null);
    setPendingInterrupt(null);
    setLiveTrace(createEmptyLiveTrace());

    try {
      const res = await fetch(
        `${API_BASE}/sessions/${threadId}/history`,
        signal ? { signal } : undefined
      );
      const data = await res.json();
      if (signal?.aborted) return;
      const loadedMessages = (data.messages || [])
        .filter((m) => m && m.role !== 'system')
        .map((m) => ({
          role: m.role === 'user' ? 'user' : 'assistant',
          content: m.content ?? '',
          trace: m.trace ?? null,
          thinking: m.thinking ?? null,
          duration: m.duration ?? null,
          tokens: m.tokens ?? null,
        }));
      setMessages(loadedMessages);

      setSessionPlan(Array.isArray(data.plan) ? data.plan : []);
      setSessionArtifacts(Array.isArray(data.artifacts) ? data.artifacts : []);
      setSessionSources(Array.isArray(data.sources) ? data.sources : []);

      const activeWorkspacePath = currentWorkspaceRef.current?.path;
      if (autoSwitchWorkspace && data.project_path && activeWorkspacePath) {
        const normData = (data.project_path || '').replace(/\\/g, '/').toLowerCase().replace(/\/+$/, '');
        const normCurrent = (activeWorkspacePath || '').replace(/\\/g, '/').toLowerCase().replace(/\/+$/, '');
        if (normData !== normCurrent) {
          handleWorkspaceChange({ path: data.project_path });
        }
      }

      if (loadedMessages.length > 0) {
        const lastAi = [...loadedMessages].reverse().find((m) => m.role === 'assistant' && (m.tokens || m.duration));
        if (lastAi) {
          setLastTokens(lastAi.tokens || null);
          setLastDuration(lastAi.duration ?? null);
        } else {
          setLastTokens(null);
          setLastDuration(null);
        }
      } else {
        setLastTokens(null);
        setLastDuration(null);
      }
    } catch (err) {
      if (err?.name === 'AbortError' || signal?.aborted) return;
      console.error('Failed to fetch session history', err);
    }
  }, [cancelActiveStream, handleWorkspaceChange]);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;

    const init = async () => {
      await Promise.all([
        fetchCurrentWorkspace(signal),
        fetchSettings(signal),
        fetchModels(false, signal),
        fetchAgents(signal),
        fetchSessions(signal),
      ]);
      if (signal.aborted) return;
      const initialThread =
        typeof window !== 'undefined' ? new URLSearchParams(window.location.search).get('thread') : null;
      if (initialThread) {
        await loadSession(initialThread, true, signal);
      }
    };
    init();

    return () => {
      controller.abort();
      if (stopAbortTimerRef.current) {
        clearTimeout(stopAbortTimerRef.current);
        stopAbortTimerRef.current = null;
      }
      if (timerRef.current) {
        clearInterval(timerRef.current);
        timerRef.current = null;
      }
      if (cleanupTimerRef.current) {
        clearTimeout(cleanupTimerRef.current);
        cleanupTimerRef.current = null;
      }
    };
  }, [fetchCurrentWorkspace, fetchSettings, fetchModels, fetchAgents, fetchSessions, loadSession]);

  useEffect(() => {
    if (chatRef.current) {
      chatRef.current.scrollTop = chatRef.current.scrollHeight;
    }
  }, [messages, isTyping, liveReply]);

  const handleToggleEnabled = async (agent) => {
    try {
      const updated = { ...agent, enabled: !agent.enabled };
      await fetch(`${API_BASE}/agents/${agent.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: updated.enabled }),
      });
      setAgents((prev) => prev.map((a) => (a.id === agent.id ? updated : a)));
    } catch (err) {
      console.error('Toggle agent failed', err);
    }
  };

  const handleEditAgent = (agent) => {
    setShowMobileSidebar(false);
    setSelectedAgent(agent);
    setShowWorkplace(true);
  };

  const handleSetShowSettings = (open) => {
    const next = typeof open === 'function' ? open(showSettings) : Boolean(open);
    if (next) setShowMobileSidebar(false);
    setShowSettings(next);
  };

  const handleSetShowWorkplace = (open) => {
    const next = typeof open === 'function' ? open(showWorkplace) : Boolean(open);
    if (next) setShowMobileSidebar(false);
    setShowWorkplace(next);
  };

  const handleOpenArtifactFromTrace = (cleanName) => {
    setShowTelemetry(true);
    setArtifactToPreview(cleanName);
  };

  const handleNewChat = () => {
    cancelActiveStream();
    const newThread = Math.random().toString(36).substring(2, 15);
    setCurrentThread(newThread);
    activeThreadRef.current = newThread;
    setMessages([]);
    setLiveTrace(createEmptyLiveTrace());
    setSessionPlan([]);
    setSessionArtifacts([]);
    setSessionSources([]);
    setPendingInterrupt(null);
    setLastTokens(null);
    setLastDuration(null);
    setStreamError(null);
    inputRef.current?.focus();
  };

  const handleStopExecution = async () => {
    const tid = activeThreadRef.current;
    setLiveStatus('Stopping...');

    if (abortControllerRef.current && !stopAbortTimerRef.current) {
      // Give the backend a short grace window to flush `cancelled` + `done` (with exact combined tokens)
      // before forcing a local abort on a stalled/unresponsive upstream stream.
      stopAbortTimerRef.current = setTimeout(() => {
        stopAbortTimerRef.current = null;
        if (abortControllerRef.current) {
          abortControllerRef.current.abort();
        }
      }, 350);
    }

    if (tid) {
      try {
        await fetch(`${API_BASE}/chat/stop`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ thread_id: tid }),
        });
      } catch (err) {
        console.warn('Failed to send stop signal:', err);
        if (stopAbortTimerRef.current) {
          clearTimeout(stopAbortTimerRef.current);
          stopAbortTimerRef.current = null;
        }
        if (abortControllerRef.current) {
          abortControllerRef.current.abort();
        }
      }
    } else if (abortControllerRef.current) {
      if (stopAbortTimerRef.current) {
        clearTimeout(stopAbortTimerRef.current);
        stopAbortTimerRef.current = null;
      }
      abortControllerRef.current.abort();
    }
  };

  const finalizeAbortedRun = (startTime) => {
    const dur = parseFloat(((Date.now() - startTime) / 1000).toFixed(1));
    const liveSnapshot = activeRunTraceRef.current;
    if (liveSnapshot?.subagents) {
      for (const sub of Object.values(liveSnapshot.subagents)) {
        if (sub.status === 'running') sub.status = 'cancelled';
        for (const t of sub.tools || []) {
          if (t.status === 'running') t.status = 'cancelled';
        }
      }
      setLiveTrace(cloneLiveTrace(liveSnapshot));
    }
    const cancelledMsg = buildCancelledAssistantMessage({
      partialReply: activeRunReplyRef.current,
      liveTrace: liveSnapshot,
      duration: dur,
    });
    setLastDuration(dur);
    if (cancelledMsg.tokens && (cancelledMsg.tokens.total > 0 || cancelledMsg.tokens.input > 0)) {
      setLastTokens(cancelledMsg.tokens);
    }
    setMessages((prev) => [...prev, cancelledMsg]);
  };

  const handleStreamResponse = async (response, startTime) => {
    const reader = response.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buffer = '';
    let replyContent = '';
    let finalThinking = '';
    let finalTrace; // undefined until `done` arrives (may explicitly be null on direct fast-path)
    let receivedDone = false;
    let wasCancelled = false;
    let calcDuration = null;
    let calcTokens = { input: 0, output: 0, total: 0 };

    const streamTrace = createEmptyLiveTrace();
    activeRunTraceRef.current = streamTrace;
    activeRunReplyRef.current = '';

    const ensureSubagent = (sid, roleFallback = 'Specialist') => {
      const id = sid || `sub_${streamTrace.subagentOrder.length + 1}`;
      if (!streamTrace.subagents[id]) {
        streamTrace.subagentOrder.push(id);
        streamTrace.subagents[id] = {
          subagent_id: id,
          role: roleFallback,
          objective: '',
          budget: 8,
          model: '',
          status: 'running',
          toolsUsed: 0,
          thoughts: [],
          tools: [],
          artifacts: [],
          sources: [],
          tokens: { input: 0, output: 0, total: 0 },
        };
      }
      return streamTrace.subagents[id];
    };

    const syncLiveTrace = () => {
      activeRunTraceRef.current = streamTrace;
      setLiveTrace(cloneLiveTrace(streamTrace));
    };

    const processEvent = (event) => {
      const evType = event.type || event.event;

      if (evType === 'plan_updated') {
        const steps = Array.isArray(event.steps) ? event.steps : [];
        streamTrace.plan = steps;
        setSessionPlan(steps);
        if (typeof event.progress === 'number') {
          setActiveAgentProgress(event.progress);
        }
        setLiveStatus(`Plan updated (${steps.length} ${steps.length === 1 ? 'step' : 'steps'})`);
        syncLiveTrace();
        return null;
      }

      if (evType === 'lead_thought') {
        if (event.delta) {
          const delta = String(event.delta);
          const last = streamTrace.leadThoughts[streamTrace.leadThoughts.length - 1];
          if (last && last.isStreaming) {
            last.content += delta;
          } else {
            streamTrace.leadThoughts.push({
              id: `lt_${streamTrace.leadThoughts.length + 1}`,
              content: delta,
              isStreaming: true,
              timestamp: Date.now() / 1000,
            });
          }
          syncLiveTrace();
        } else if (event.content) {
          const trimmed = String(event.content).trim();
          if (trimmed) {
            const last = streamTrace.leadThoughts[streamTrace.leadThoughts.length - 1];
            if (last && last.isStreaming) {
              const lastTrim = last.content.trim();
              if (!lastTrim || trimmed === lastTrim || trimmed.startsWith(lastTrim) || lastTrim.startsWith(trimmed)) {
                last.content = trimmed;
                last.isStreaming = false;
              } else {
                last.isStreaming = false;
                streamTrace.leadThoughts.push({
                  id: `lt_${streamTrace.leadThoughts.length + 1}`,
                  content: trimmed,
                  isStreaming: false,
                  timestamp: Date.now() / 1000,
                });
              }
            } else if (!last || last.content.trim() !== trimmed) {
              streamTrace.leadThoughts.push({
                id: `lt_${streamTrace.leadThoughts.length + 1}`,
                content: trimmed,
                isStreaming: false,
                timestamp: Date.now() / 1000,
              });
            }
            syncLiveTrace();
          }
        }
        return null;
      }

      if (evType === 'subagent_start') {
        // Close any open streaming lead thought boundary
        const lastLead = streamTrace.leadThoughts[streamTrace.leadThoughts.length - 1];
        if (lastLead) lastLead.isStreaming = false;

        const sid = event.subagent_id || `sub_${streamTrace.subagentOrder.length + 1}`;
        const sub = ensureSubagent(sid, event.role || 'Specialist');
        sub.role = event.role || sub.role;
        sub.objective = event.objective ?? sub.objective;
        sub.budget = event.budget ?? sub.budget;
        sub.model = event.model ?? sub.model;
        sub.status = 'running';

        setActiveAgentId(sub.role);
        setActiveAgentProgress((prev) => Math.max(prev || 20, 35));
        const activeCount = Object.values(streamTrace.subagents).filter((s) => s.status === 'running').length;
        setLiveStatus(
          activeCount > 1
            ? `Running ${activeCount} parallel subagents...`
            : `Running ${sub.role}...`
        );
        syncLiveTrace();
        return null;
      }

      if (evType === 'subagent_thought') {
        const sub = ensureSubagent(event.subagent_id, event.role || 'Specialist');
        if (event.delta) {
          const delta = String(event.delta);
          if (sub.thoughts.length === 0) {
            sub.thoughts.push(delta);
          } else {
            sub.thoughts[sub.thoughts.length - 1] += delta;
          }
          syncLiveTrace();
        } else if (event.content) {
          const text = String(event.content).trim();
          if (text && sub.thoughts[sub.thoughts.length - 1]?.trim() !== text) {
            sub.thoughts.push(text);
            syncLiveTrace();
          }
        }
        return null;
      }

      if (evType === 'subagent_tool') {
        const sub = ensureSubagent(event.subagent_id, event.role || 'Specialist');
        const toolId = event.tool_call_id || `${sub.subagent_id}_${event.tool || 'tool'}_${sub.tools.length}`;
        const normStatus = ['running', 'completed', 'error'].includes(event.status)
          ? event.status
          : event.status === 'done'
            ? 'completed'
            : 'running';

        const existing = sub.tools.find((t) => t.id === toolId);
        if (existing) {
          existing.status = normStatus;
          if (event.tool) existing.name = event.tool;
          if (event.preview !== undefined && event.preview !== '') existing.preview = event.preview;
        } else {
          sub.tools.push({
            id: toolId,
            name: event.tool || 'tool',
            status: normStatus,
            preview: event.preview || '',
          });
        }

        if (typeof event.tools_used === 'number') {
          sub.toolsUsed = event.tools_used;
        } else {
          sub.toolsUsed = sub.tools.length;
        }
        if (typeof event.budget === 'number') {
          sub.budget = event.budget;
        }

        setActiveAgentId(sub.role);
        setActiveAgentProgress((prev) => Math.min(90, Math.max(prev || 45, 50) + 3));
        syncLiveTrace();
        return null;
      }

      if (evType === 'subagent_done') {
        const sub = ensureSubagent(event.subagent_id, event.role || 'Specialist');
        sub.status = event.status || 'completed';
        if (typeof event.tools_used === 'number') sub.toolsUsed = event.tools_used;
        if (typeof event.budget === 'number') sub.budget = event.budget;
        if (event.tokens) {
          sub.tokens = event.tokens;
          const accSubTokens = accumulateSubagentTokens(streamTrace);
          if (accSubTokens.total > 0) {
            setLastTokens(accSubTokens);
          }
        }
        if (Array.isArray(event.artifacts)) {
          sub.artifacts = event.artifacts;
          if (event.artifacts.length > 0) {
            setSessionArtifacts((prev) => dedupeArtifacts(prev, event.artifacts));
          }
        }
        if (Array.isArray(event.sources)) sub.sources = event.sources;

        // Close any still-running tools on this subagent cleanly if subagent finished
        for (const t of sub.tools) {
          if (t.status === 'running') {
            t.status = sub.status === 'error' ? 'error' : 'completed';
          }
        }

        const stillRunning = Object.values(streamTrace.subagents).filter((s) => s.status === 'running').length;
        if (stillRunning === 0) {
          setLiveStatus('Lead Agent synthesizing findings...');
        }
        syncLiveTrace();
        return null;
      }

      if (evType === 'verifier_start') {
        const count = event.sources_count ?? 0;
        streamTrace.verifier = {
          status: 'running',
          sources_count: count,
          sources_checked: count,
          summary: '',
        };
        setLiveStatus(`Verifying citations (${count} sources)...`);
        syncLiveTrace();
        return null;
      }

      if (evType === 'verifier_done') {
        streamTrace.verifier = {
          status: event.status || 'completed',
          sources_checked: event.sources_checked ?? streamTrace.verifier?.sources_count ?? 0,
          summary: event.summary || '',
        };
        syncLiveTrace();
        return null;
      }

      if (evType === 'cancelled') {
        wasCancelled = true;
        setLiveStatus('Execution stopped');
        return null;
      }

      if (evType === 'content') {
        replyContent += event.delta || '';
        activeRunReplyRef.current = replyContent;
        setLiveReply(replyContent);
        return null;
      }

      if (evType === 'reply') {
        replyContent = event.reply ?? replyContent;
        activeRunReplyRef.current = replyContent;
        setLiveReply(replyContent);
        return null;
      }

      if (evType === 'status') {
        if (event.text) setLiveStatus(event.text);
        return null;
      }

      if (evType === 'progress') {
        if (typeof event.progress === 'number') {
          setActiveAgentProgress(event.progress);
        }
        return null;
      }

      if (evType === 'active_agent') {
        if (event.agent && event.agent !== 'tools') {
          setActiveAgentId(event.agent);
        } else if (event.agent === null) {
          setActiveAgentId(null);
        }
        if (event.progress !== undefined && event.progress !== null) {
          setActiveAgentProgress(event.progress);
        }
        return null;
      }

      if (evType === 'interrupt') {
        setPendingInterrupt(event.interrupt);
        const partialTrace = liveTraceToCanonicalTrace(streamTrace);
        const dur = calcDuration || parseFloat(((Date.now() - startTime) / 1000).toFixed(1));
        setMessages((prev) => [
          ...prev,
          {
            role: 'assistant',
            content: replyContent || 'Paused for approval...',
            trace: partialTrace,
            thinking: finalThinking || null,
            duration: dur,
            tokens: calcTokens,
            isInterrupted: true,
          },
        ]);
        return 'interrupt';
      }

      if (evType === 'done') {
        receivedDone = true;
        setActiveAgentProgress(100);
        if (event.cancelled) wasCancelled = true;
        if (event.reply !== undefined && event.reply !== null) {
          if (!wasCancelled || !replyContent.trim()) {
            replyContent = event.reply;
          }
        }
        if (event.trace !== undefined) finalTrace = event.trace;
        if (event.thinking !== undefined) finalThinking = event.thinking;
        if (event.duration !== undefined && event.duration !== null) {
          calcDuration = event.duration;
          setLastDuration(event.duration);
        }
        if (event.tokens) {
          calcTokens = event.tokens;
          if (event.tokens.total || event.tokens.input) {
            setLastTokens(event.tokens);
          }
        }
        if (Array.isArray(event.plan)) setSessionPlan(event.plan);
        if (Array.isArray(event.artifacts)) {
          setSessionArtifacts((prev) => dedupeArtifacts(prev, event.artifacts));
        }
        if (Array.isArray(event.sources)) setSessionSources(event.sources);
        return null;
      }

      if (evType === 'error') {
        throw new Error(event.error || 'Stream error from model');
      }

      // Intentionally ignore legacy `thought` and `tool` events so canonical v2 events are never double-counted.
      return null;
    };

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split('\n\n');
      buffer = parts.pop() || '';

      for (const part of parts) {
        const lines = part.split('\n');
        for (const line of lines) {
          const trimmed = line.trim();
          if (!trimmed.startsWith('data: ')) continue;
          let event;
          try {
            event = JSON.parse(trimmed.slice(6));
          } catch (errParse) {
            console.warn('Parse stream event error:', errParse);
            continue;
          }

          const signal = processEvent(event);
          if (signal === 'interrupt') {
            return { interrupted: true, cancelled: false };
          }
        }
      }
    }

    // Flush any remaining complete data line if the stream closed without trailing \n\n
    if (buffer.trim().startsWith('data: ')) {
      try {
        const event = JSON.parse(buffer.trim().slice(6));
        const signal = processEvent(event);
        if (signal === 'interrupt') {
          return { interrupted: true, cancelled: false };
        }
      } catch {
        // Ignore partial trailing buffer
      }
    }

    const dur = calcDuration ?? parseFloat(((Date.now() - startTime) / 1000).toFixed(1));
    setLastDuration(dur);

    if (wasCancelled) {
      for (const sub of Object.values(streamTrace.subagents)) {
        if (sub.status === 'running') sub.status = 'cancelled';
        for (const t of sub.tools || []) {
          if (t.status === 'running') t.status = 'cancelled';
        }
      }
      syncLiveTrace();

      const cancelledMsg = buildCancelledAssistantMessage({
        partialReply: replyContent,
        liveTrace: streamTrace,
        serverTrace: receivedDone ? finalTrace : null,
        serverThinking: finalThinking,
        serverTokens: calcTokens,
        duration: dur,
      });
      if (cancelledMsg.tokens && (cancelledMsg.tokens.total > 0 || cancelledMsg.tokens.input > 0)) {
        setLastTokens(cancelledMsg.tokens);
      }
      setMessages((prev) => [...prev, cancelledMsg]);
      return { interrupted: false, cancelled: true };
    }

    if (calcTokens && (calcTokens.total || calcTokens.input)) {
      setLastTokens(calcTokens);
    }

    const resolvedTrace = receivedDone ? finalTrace : liveTraceToCanonicalTrace(streamTrace);

    setMessages((prev) => [
      ...prev,
      {
        role: 'assistant',
        content: replyContent || 'Task completed.',
        trace: resolvedTrace || null,
        thinking: finalThinking || null,
        duration: dur,
        tokens: calcTokens,
      },
    ]);
    return { interrupted: false, cancelled: false };
  };

  const handleResumeAction = async (approved, options = {}) => {
    const resumeScope = options?.scope || pendingInterrupt?.scope || null;
    const alwaysAllow = Boolean(options?.alwaysAllow);
    const reason = options?.reason || '';

    if (cleanupTimerRef.current) {
      clearTimeout(cleanupTimerRef.current);
      cleanupTimerRef.current = null;
    }

    setPendingInterrupt(null);
    setIsTyping(true);
    setActiveAgentId('Supervisor');
    setActiveAgentProgress(25);
    setElapsedSeconds(0);
    setLiveStatus('Resuming execution...');
    setLiveReply('');
    setLiveTrace(createEmptyLiveTrace());

    const startTime = Date.now();
    if (timerRef.current) clearInterval(timerRef.current);
    timerRef.current = setInterval(() => {
      setElapsedSeconds((Date.now() - startTime) / 1000);
    }, 100);

    // Remove the temporary interrupted placeholder message
    setMessages((prev) => {
      const next = [...prev];
      if (next.length > 0 && next[next.length - 1].isInterrupted) {
        next.pop();
      }
      return next;
    });

    const runId = ++activeRunIdRef.current;
    const controller = new AbortController();
    abortControllerRef.current = controller;
    let wasInterrupted = false;

    try {
      const response = await fetch(`${API_BASE}/chat/resume`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: controller.signal,
        body: JSON.stringify({
          thread_id: activeThreadRef.current,
          approved,
          always_allow: alwaysAllow,
          scope: resumeScope,
          ...(reason ? { reason } : {}),
        }),
      });

      if (!response.ok || !response.body) {
        throw new Error(`Resume HTTP ${response.status}`);
      }

      const result = await handleStreamResponse(response, startTime);
      if (activeRunIdRef.current !== runId) return;
      wasInterrupted = Boolean(result?.interrupted);
      if (!wasInterrupted) {
        fetchSessions();
      }
    } catch (err) {
      if (activeRunIdRef.current !== runId) return;
      if (err?.name === 'AbortError') {
        finalizeAbortedRun(startTime);
      } else {
        console.error('Resume stream error:', err);
        setMessages((prev) => [
          ...prev,
          {
            role: 'error',
            content: `Error resuming execution: ${err.message || 'Stream interrupted'}.`,
          },
        ]);
      }
    } finally {
      if (activeRunIdRef.current === runId) {
        if (stopAbortTimerRef.current) {
          clearTimeout(stopAbortTimerRef.current);
          stopAbortTimerRef.current = null;
        }
        abortControllerRef.current = null;
        if (!wasInterrupted) {
          if (timerRef.current) {
            clearInterval(timerRef.current);
            timerRef.current = null;
          }
          setIsTyping(false);
          setLiveReply('');
          setActiveAgentProgress(100);
          cleanupTimerRef.current = setTimeout(() => {
            setActiveAgentId(null);
            setPeerDelegation(null);
            setLiveStatus('');
            setElapsedSeconds(0);
            cleanupTimerRef.current = null;
          }, 2500);
        } else {
          if (timerRef.current) {
            clearInterval(timerRef.current);
            timerRef.current = null;
          }
          setIsTyping(false);
          setLiveReply('');
        }
      }
    }
  };

  const sendMessage = async (overridePrompt = null) => {
    const promptToSend = typeof overridePrompt === 'string' ? overridePrompt : inputText;
    if (!promptToSend.trim()) return;

    if (cleanupTimerRef.current) {
      clearTimeout(cleanupTimerRef.current);
      cleanupTimerRef.current = null;
    }

    setStreamError(null);
    const thread_id = currentThread || Math.random().toString(36).substring(2, 15);
    if (!currentThread) setCurrentThread(thread_id);
    activeThreadRef.current = thread_id;

    const newMsg = { role: 'user', content: promptToSend };
    setMessages((prev) => [...prev, newMsg]);
    if (!overridePrompt) {
      setInputText('');
    }
    setIsTyping(true);
    setActiveAgentId('Supervisor');
    setActiveAgentProgress(12);
    setPeerDelegation(null);
    setElapsedSeconds(0);
    setLiveStatus('Analyzing request...');
    setLiveReply('');
    setLiveTrace(createEmptyLiveTrace());

    const startTime = Date.now();
    if (timerRef.current) clearInterval(timerRef.current);
    timerRef.current = setInterval(() => {
      setElapsedSeconds((Date.now() - startTime) / 1000);
    }, 100);

    const runId = ++activeRunIdRef.current;
    const controller = new AbortController();
    abortControllerRef.current = controller;
    let wasInterrupted = false;

    try {
      const response = await fetch(`${API_BASE}/chat/stream`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: controller.signal,
        body: JSON.stringify({
          thread_id,
          message: promptToSend,
          lead_model: selectedModel,
          basic_model: selectedModel,
          temperature,
          project_path: currentWorkspace?.path,
        }),
      });

      if (!response.ok || !response.body) {
        throw new Error(`Stream HTTP ${response.status}`);
      }

      const result = await handleStreamResponse(response, startTime);
      if (activeRunIdRef.current !== runId) return;
      wasInterrupted = Boolean(result?.interrupted);
      if (!wasInterrupted) {
        fetchSessions();
      }
    } catch (err) {
      if (activeRunIdRef.current !== runId) return;
      if (err?.name === 'AbortError') {
        finalizeAbortedRun(startTime);
        fetchSessions();
      } else {
        console.error('Streaming request failed:', err);
        const errText = err.message || 'Stream connection error';
        setStreamError({
          message: errText,
          prompt: promptToSend,
        });
        setMessages((prev) => [
          ...prev,
          {
            role: 'error',
            content: `Streaming interrupted: ${errText}.`,
            retryPrompt: promptToSend,
          },
        ]);
      }
    } finally {
      if (activeRunIdRef.current === runId) {
        if (stopAbortTimerRef.current) {
          clearTimeout(stopAbortTimerRef.current);
          stopAbortTimerRef.current = null;
        }
        abortControllerRef.current = null;
        if (timerRef.current) {
          clearInterval(timerRef.current);
          timerRef.current = null;
        }
        setIsTyping(false);
        setLiveReply('');

        if (!wasInterrupted) {
          setActiveAgentProgress(100);
          cleanupTimerRef.current = setTimeout(() => {
            setActiveAgentId(null);
            setPeerDelegation(null);
            setLiveStatus('');
            setElapsedSeconds(0);
            cleanupTimerRef.current = null;
          }, 2500);
        }
      }
    }
  };

  const handleRetry = (promptToRetry) => {
    setStreamError(null);
    setMessages((prev) => {
      const cleaned = [...prev];
      if (cleaned.length > 0 && cleaned[cleaned.length - 1].role === 'error') {
        cleaned.pop();
      }
      if (
        cleaned.length > 0 &&
        cleaned[cleaned.length - 1].role === 'user' &&
        cleaned[cleaned.length - 1].content === promptToRetry
      ) {
        cleaned.pop();
      }
      return cleaned;
    });
    sendMessage(promptToRetry);
  };

  const handleExit = async () => {
    if (window.confirm('Are you sure you want to shut down the Bludai ecosystem?')) {
      try {
        await fetch(`${API_BASE}/shutdown`, { method: 'POST' });
        document.body.innerHTML =
          '<div style="display:flex;height:100vh;align-items:center;justify-content:center;color:white;font-family:sans-serif;font-size:24px;">Bludai Ecosystem has been shut down. You can close this tab.</div>';
      } catch (err) {
        console.error('Failed to shutdown', err);
      }
    }
  };

  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      if (!isTyping && !pendingInterrupt) {
        sendMessage();
      }
    }
  };

  // Derive total tool invocations for bottom status bar from active trace or last assistant turn
  const lastAssistantWithTrace = [...messages].reverse().find((m) => m.role === 'assistant' && m.trace);
  const totalToolsExecuted =
    liveTrace.subagentOrder.length > 0
      ? countToolsInTrace(liveTrace)
      : countToolsInTrace(lastAssistantWithTrace?.trace);

  useEffect(() => {
    if (!showMobileSidebar) return undefined;
    const handleEsc = (e) => {
      if (e.key === 'Escape') setShowMobileSidebar(false);
    };
    window.addEventListener('keydown', handleEsc);
    return () => window.removeEventListener('keydown', handleEsc);
  }, [showMobileSidebar]);

  return (
    <div className="flex w-full h-full bg-[#0d0e12] text-zinc-200 font-sans overflow-hidden">
      {/* Panel 1: Mobile Sidebar Slide-over Drawer (<lg) — rendered before modals at z-40 */}
      {showMobileSidebar && (
        <div
          data-testid="mobile-sidebar-drawer"
          role="dialog"
          aria-modal="true"
          aria-label="Navigation sidebar"
          className="fixed inset-0 bg-black/60 backdrop-blur-xs z-40 lg:hidden animate-in fade-in duration-150"
          onClick={() => setShowMobileSidebar(false)}
        >
          <div
            className="w-[300px] max-w-[85vw] h-full animate-in slide-in-from-left duration-200"
            onClick={(e) => e.stopPropagation()}
          >
            <Sidebar
              sessions={sessions}
              currentThread={currentThread}
              handleNewChat={() => {
                handleNewChat();
                setShowMobileSidebar(false);
              }}
              loadSession={(id) => {
                loadSession(id);
                setShowMobileSidebar(false);
              }}
              handleExit={handleExit}
              setShowSettings={handleSetShowSettings}
              setShowWorkplace={handleSetShowWorkplace}
              onSelectAgent={handleEditAgent}
              agents={agents}
              refreshSessions={fetchSessions}
              currentWorkspace={currentWorkspace}
              onWorkspaceChange={(ws) => {
                handleWorkspaceChange(ws);
                setShowMobileSidebar(false);
              }}
            />
          </div>
        </div>
      )}

      {showSettings && (
        <Suspense fallback={null}>
          <SettingsModal
            onClose={() => setShowSettings(false)}
            onSettingsUpdated={(updated) => {
              if (updated.theme_accent) {
                document.documentElement.setAttribute('data-theme', updated.theme_accent);
              }
              if (updated.default_temperature !== undefined) {
                setTemperature(updated.default_temperature === '' ? null : updated.default_temperature);
              }
              if (updated.default_model) {
                setSelectedModel(updated.default_model);
              }
              if (updated.show_thinking !== undefined) {
                setShowThinking(Boolean(updated.show_thinking));
              }
              fetchModels(true);
              fetchAgents();
            }}
          />
        </Suspense>
      )}

      {showWorkplace && (
        <Suspense fallback={null}>
          <AgentWorkplaceModal
            key={selectedAgent?.id || 'roster'}
            models={availableModels}
            initialAgent={selectedAgent}
            onClose={() => {
              setShowWorkplace(false);
              setSelectedAgent(null);
              fetchAgents();
            }}
          />
        </Suspense>
      )}

      {/* Panel 1: Desktop Inline Sidebar (lg+) */}
      <div className="hidden lg:flex h-full shrink-0">
        <Sidebar
          sessions={sessions}
          currentThread={currentThread}
          handleNewChat={handleNewChat}
          loadSession={loadSession}
          handleExit={handleExit}
          setShowSettings={handleSetShowSettings}
          setShowWorkplace={handleSetShowWorkplace}
          onSelectAgent={handleEditAgent}
          agents={agents}
          refreshSessions={fetchSessions}
          currentWorkspace={currentWorkspace}
          onWorkspaceChange={handleWorkspaceChange}
        />
      </div>

      {/* Panel 1.5: Collapsible Workspace Tree Drawer */}
      {showExplorer && (
        <Suspense fallback={null}>
          <WorkspaceTreeDrawer
            isOpen={showExplorer}
            onClose={() => setShowExplorer(false)}
            currentWorkspace={currentWorkspace}
            onInsertFile={(filePath) => {
              setInputText((prev) => (prev ? `${prev} @${filePath}` : `@${filePath}`));
              inputRef.current?.focus();
            }}
          />
        </Suspense>
      )}

      {/* Main Workspace: Top Bar + Viewport + Ambient Status Bar */}
      <div className="flex-1 flex flex-col h-full relative bg-[#0d0e12] overflow-hidden min-w-0">
        {/* Workspace Top Bar */}
        <div className="h-[52px] px-3 sm:px-5 flex items-center justify-between border-b border-white/[0.08] bg-[#14161d] shrink-0 gap-2">
          <div className="flex items-center gap-2 sm:gap-3 min-w-0">
            <button
              type="button"
              onClick={() => setShowMobileSidebar(true)}
              className="lg:hidden p-1.5 text-zinc-400 hover:text-zinc-200 hover:bg-white/5 rounded-lg mr-0.5 cursor-pointer shrink-0"
              aria-label="Open Sidebar"
              title="Open Sidebar"
            >
              <Menu size={16} />
            </button>

            <ProjectSelector
              currentWorkspace={currentWorkspace}
              onWorkspaceChange={handleWorkspaceChange}
              isOpen={isProjectSelectorOpen}
              setIsOpen={setIsProjectSelectorOpen}
              externalTriggerRef={bottomIndicatorRef}
            />

            <span className="text-zinc-700 hidden xl:inline shrink-0">/</span>

            <span
              data-testid="topbar-breadcrumb"
              className="text-zinc-200 font-medium hidden xl:flex items-center gap-1.5 min-w-0 max-w-[230px] 2xl:max-w-[300px] text-xs"
            >
              <Cpu size={14} className="text-zinc-400 shrink-0" aria-hidden="true" />
              <span data-testid="topbar-breadcrumb-text" className="truncate">
                {sessions.find((s) => s.thread_id === currentThread)?.title || 'Multi-Agent Workspace'}
              </span>
            </span>

            <button
              type="button"
              onClick={() => setShowExplorer((prev) => !prev)}
              aria-label="Explorer"
              className={`flex items-center gap-1.5 px-2 py-1.5 text-xs font-medium rounded-lg border transition-all cursor-pointer shrink-0 ${
                showExplorer
                  ? 'bg-white/10 border-white/20 text-zinc-100 shadow-sm'
                  : 'bg-white/[0.04] border-white/[0.08] text-zinc-400 hover:text-zinc-200 hover:bg-white/[0.06]'
              }`}
              title="Toggle Workspace File Explorer"
            >
              <FolderTree size={14} className={showExplorer ? 'text-cyan-400' : 'text-zinc-400'} aria-hidden="true" />
              <span className="hidden 2xl:inline">Explorer</span>
            </button>

            <div className="flex items-center p-0.5 bg-[#0d0e12] border border-white/[0.08] rounded-lg shrink-0">
              <button
                type="button"
                onClick={() => setMainView('stream')}
                className={`flex items-center gap-1.5 px-2 sm:px-2.5 py-1 text-xs font-medium rounded-md transition-all cursor-pointer ${
                  mainView === 'stream'
                    ? 'bg-[#1a1c26] text-zinc-100 shadow-sm border border-white/[0.08]'
                    : 'text-zinc-400 hover:text-zinc-200'
                }`}
              >
                <span className="hidden sm:inline">Task </span>Stream
              </button>
              <button
                type="button"
                data-testid="fleet-graph-tab"
                onMouseEnter={preloadAgentWorkplaceGraph}
                onFocus={preloadAgentWorkplaceGraph}
                onClick={() => setMainView('graph')}
                className={`flex items-center gap-1.5 px-2 sm:px-2.5 py-1 text-xs font-medium rounded-md transition-all cursor-pointer ${
                  mainView === 'graph'
                    ? 'bg-[#1a1c26] text-zinc-100 shadow-sm border border-white/[0.08]'
                    : 'text-zinc-400 hover:text-zinc-200'
                }`}
              >
                <span className="hidden sm:inline">Fleet </span>Graph
              </button>
            </div>

            <button
              type="button"
              onClick={() => setShowWorkplace(true)}
              aria-label="Edit Roster"
              className="flex items-center gap-1.5 text-xs font-medium px-2 py-1.5 rounded-lg text-zinc-300 bg-white/[0.04] border border-white/[0.08] hover:bg-white/[0.08] hover:text-zinc-100 cursor-pointer transition-all shrink-0"
              title="Manage dynamic multi-agent roles and tool whitelisting"
            >
              <Users size={13} aria-hidden="true" />
              <span className="hidden 2xl:inline">Edit Roster</span>
            </button>
          </div>

          <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
            <div
              data-testid="router-status-badge"
              data-router-status={routerStatus}
              className="hidden md:flex items-center gap-1.5 text-xs font-medium text-zinc-400 bg-white/[0.04] px-2 py-1.5 border border-white/[0.08] rounded-lg shrink-0 cursor-default"
              title={
                routerStatus === 'loading'
                  ? 'Checking 9Router connection...'
                  : routerStatus === 'online'
                    ? `${availableModels.length} models loaded via 9Router proxy`
                    : '9Router offline or unreachable'
              }
            >
              <span
                className={`w-1.5 h-1.5 rounded-full shrink-0 ${
                  routerStatus === 'online'
                    ? 'bg-emerald-400'
                    : routerStatus === 'loading'
                      ? 'bg-zinc-400 animate-pulse'
                      : 'bg-amber-400'
                }`}
                aria-hidden="true"
              />
              <span className="font-mono text-[11px]">
                {routerStatus === 'loading'
                  ? 'Loading...'
                  : routerStatus === 'online'
                    ? `${availableModels.length} Models`
                    : 'Offline'}
              </span>
            </div>

            <button
              type="button"
              data-testid="telemetry-toggle"
              onClick={() => setShowTelemetry((prev) => !prev)}
              aria-pressed={showTelemetry}
              aria-label={showTelemetry ? 'Hide Telemetry' : 'Telemetry'}
              className={`flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border text-xs font-medium transition-all cursor-pointer shrink-0 focus-visible:outline-2 focus-visible:outline-cyan-400 ${
                showTelemetry
                  ? 'bg-cyan-500/15 border-cyan-400/40 text-cyan-200 shadow-sm'
                  : 'bg-white/[0.04] border-white/[0.08] text-zinc-300 hover:text-zinc-100 hover:bg-white/[0.08]'
              }`}
              title="Toggle Live Telemetry (Ctrl+B)"
            >
              <Activity size={14} className={showTelemetry ? 'text-cyan-400' : 'text-zinc-400'} aria-hidden="true" />
              <span className="hidden md:inline">{showTelemetry ? 'Hide Telemetry' : 'Telemetry'}</span>
            </button>
          </div>
        </div>

        {/* Workspace Body: Center Stream / Graph & Collapsible Telemetry Panel */}
        <div className="flex-1 flex overflow-hidden min-h-0 relative">
          <div className="flex-1 flex flex-col h-full relative bg-[#0d0e12] overflow-hidden min-w-0">
            {mainView === 'graph' ? (
              <div className="flex-1 flex flex-col p-3 sm:p-5 md:p-6 overflow-hidden bg-[#0d0e12]">
                <div className="flex items-center justify-between mb-3 flex-wrap gap-2">
                  <div className="flex items-center gap-2.5">
                    <span className="text-sm font-semibold text-zinc-100 tracking-tight whitespace-nowrap">
                      Interactive Fleet Topology
                    </span>
                    <span
                      data-testid="fleet-graph-status-badge"
                      className="text-[10px] font-mono px-2 py-0.5 rounded-md bg-white/5 text-zinc-300 border border-white/[0.08] whitespace-nowrap"
                    >
                      {liveTrace.subagentOrder.length > 0
                        ? (() => {
                            const totalSubs = liveTrace.subagentOrder.length;
                            const subList = liveTrace.subagentOrder
                              .map((id) => liveTrace.subagents?.[id])
                              .filter(Boolean);
                            const runningSubs = subList.filter((s) => s.status === 'running').length;
                            if (runningSubs > 0) {
                              return `${runningSubs} Live ${runningSubs === 1 ? 'Subagent' : 'Subagents'}`;
                            }
                            const finishedSubs = subList.filter(
                              (s) => s.status === 'completed' || s.status === 'budget_reached'
                            ).length;
                            const budgetSubs = subList.filter((s) => s.status === 'budget_reached').length;
                            if (finishedSubs === totalSubs) {
                              if (budgetSubs > 0) {
                                return `${totalSubs} Completed (${budgetSubs} budget limit)`;
                              }
                              return `${totalSubs} Completed ${totalSubs === 1 ? 'Subagent' : 'Subagents'}`;
                            }
                            return `${totalSubs} ${totalSubs === 1 ? 'Subagent' : 'Subagents'}`;
                          })()
                        : agents.length > 0
                          ? `${agents.filter((a) => a.enabled).length} / ${agents.length} Active Specialists`
                          : '4 / 4 Active Specialists'}
                    </span>
                  </div>
                  <span className="text-xs text-zinc-400 hidden sm:inline">
                    Lead Orchestrator coordinates parallel subagent nodes
                  </span>
                </div>
                <div className="flex-1 overflow-hidden relative">
                  <Suspense fallback={<div className="w-full h-full flex items-center justify-center text-xs text-zinc-500">Loading topology...</div>}>
                    {(() => {
                      const GraphComponent = preloadedAgentWorkplaceGraph || LazyAgentWorkplaceGraph;
                      return (
                        <GraphComponent
                          agents={agents}
                          handleToggleEnabled={handleToggleEnabled}
                          handleEditAgent={handleEditAgent}
                          onSelectAgent={handleEditAgent}
                          isExecuting={isTyping}
                          activeAgentId={activeAgentId}
                          activeAgentProgress={activeAgentProgress}
                          peerDelegation={peerDelegation}
                          liveStatus={liveStatus}
                          liveTrace={liveTrace}
                          pendingInterrupt={pendingInterrupt}
                          onRespondInterrupt={handleResumeAction}
                          onSelectArtifact={handleOpenArtifactFromTrace}
                        />
                      );
                    })()}
                  </Suspense>
                </div>
              </div>
            ) : (
              /* Message Stream */
              <div className="flex-1 overflow-y-auto px-6 py-6 space-y-6 scroll-smooth bg-[#0d0e12]" ref={chatRef}>
                {messages.length === 0 && (
                  <div className="flex flex-col items-center justify-center min-h-[85%] max-w-2xl mx-auto py-8 text-center animate-in fade-in duration-300">
                    <div className="w-11 h-11 rounded-xl bg-[#14161d] border border-white/[0.08] flex items-center justify-center mb-3 shadow-md shadow-black/40">
                      <Cpu size={22} className="text-zinc-200" aria-hidden="true" />
                    </div>
                    <h2 className="text-lg font-semibold text-zinc-100 mb-1">Bludai Multi-Agent Workspace</h2>
                    <p className="text-xs text-zinc-400 max-w-md mb-6">
                      Lead Agent plans complex tasks, dispatches parallel specialists, and verifies citations against workspace files and web sources.
                    </p>

                    {/* Fleet Capabilities Summary */}
                    <div className="w-full bg-[#14161d] border border-white/[0.08] rounded-xl p-4 mb-6 shadow-md shadow-black/40 text-left">
                      <div className="flex items-center justify-between mb-3 pb-2.5 border-b border-white/[0.08]">
                        <span className="text-[11px] font-medium text-zinc-300 uppercase tracking-wider flex items-center gap-1.5">
                          <Sparkles size={13} className="text-zinc-400" aria-hidden="true" /> Active Fleet Capabilities
                        </span>
                        <button
                          type="button"
                          onMouseEnter={preloadAgentWorkplaceGraph}
                          onFocus={preloadAgentWorkplaceGraph}
                          onClick={() => setMainView('graph')}
                          className="text-[11px] text-zinc-400 hover:text-zinc-200 font-medium cursor-pointer transition-colors"
                        >
                          View Live Graph &rarr;
                        </button>
                      </div>
                      <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5">
                        {(agents.length > 0
                          ? agents
                          : [
                              { id: '1', name: 'Researcher', tools: ['web_search', 'web_fetch', 'write_artifact'], color: '#D500F9', enabled: true },
                              { id: '2', name: 'CodebaseExplorer', tools: ['list_dir', 'grep_search', 'read_file'], color: '#00E5FF', enabled: true },
                              { id: '3', name: 'Coder', tools: ['read_file', 'replace_content', 'run_terminal_command'], color: '#00E676', enabled: true },
                              { id: '4', name: 'CodeReviewer', tools: ['grep_search', 'read_file', 'write_artifact'], color: '#FFB300', enabled: true },
                            ]
                        )
                          .filter((a) => a.enabled)
                          .slice(0, 6)
                          .map((a) => {
                            const mode = a.execution_mode || 'worker';
                            const subCount = (a.capabilities?.allowed_subagents || a.allowed_subagents || []).length;
                            const toolCount = (a.capabilities?.allowed_tools || a.tools || []).length;
                            const summary =
                              mode === 'supervisor'
                                ? `${subCount} subagents · ${toolCount} tools`
                                : mode === 'post_processor'
                                  ? 'citation post-processor'
                                  : `${toolCount} tools active`;
                            return (
                              <div
                                key={a.id}
                                className="bg-[#0d0e12]/60 border border-white/[0.08] rounded-lg p-2.5 flex flex-col"
                              >
                                <div className="flex items-center gap-1.5 mb-1 min-w-0">
                                  <span
                                    className="w-1.5 h-1.5 rounded-full shrink-0"
                                    style={{ backgroundColor: a.color || '#a1a1aa' }}
                                    aria-hidden="true"
                                  />
                                  <span className="text-xs font-medium text-zinc-200 truncate">{a.name}</span>
                                </div>
                                <span className="text-[10px] text-zinc-400 truncate font-mono">{summary}</span>
                              </div>
                            );
                          })}
                      </div>
                    </div>

                    {/* Quick-Start Orchestration Prompts */}
                    <div className="w-full text-left">
                      <span className="text-[11px] font-medium text-zinc-400 uppercase tracking-wider mb-2.5 block">
                        Quick-Start Orchestrations
                      </span>
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                        {[
                          {
                            title: 'Audit Codebase Security & Quality',
                            desc: 'Scan repository for security risks, antipatterns, and logic bugs.',
                            prompt:
                              'Perform a security and quality audit on the current codebase. Report critical risks and propose fixes.',
                          },
                          {
                            title: 'Run Test Suite & Diagnose',
                            desc: 'Execute automated tests and provide root-cause diagnostics.',
                            prompt: 'Run the test suite, analyze any failures, and recommend targeted patches.',
                          },
                          {
                            title: 'Research Latest Agent Patterns',
                            desc: 'Search documentation and summarize recommended architectures.',
                            prompt:
                              'Research modern multi-agent supervisor and worker architectural patterns and summarize best practices.',
                          },
                          {
                            title: 'Refactor Component Hierarchy',
                            desc: 'Streamline UI state management and eliminate redundant renders.',
                            prompt:
                              'Inspect the frontend components, identify state redundancies, and propose a cleaner component architecture.',
                          },
                        ].map((item, idx) => (
                          <button
                            key={idx}
                            type="button"
                            onClick={() => setInputText(item.prompt)}
                            className="flex flex-col text-left p-3.5 bg-[#14161d] border border-white/[0.08] hover:border-white/20 rounded-xl transition-all hover:-translate-y-0.5 shadow-sm group cursor-pointer"
                          >
                            <span className="text-xs font-medium text-zinc-200 group-hover:text-zinc-100 transition-colors mb-1">
                              {item.title}
                            </span>
                            <span className="text-[11px] text-zinc-400 leading-snug">{item.desc}</span>
                          </button>
                        ))}
                      </div>
                    </div>
                  </div>
                )}

                {messages
                  .filter((msg) => msg && msg.role !== 'system')
                  .map((msg, i) => {
                    if (msg.role === 'error') {
                      return (
                        <div
                          key={i}
                          className="w-full max-w-3xl my-2 p-3.5 rounded-xl bg-rose-500/10 border border-rose-500/20 text-rose-300 text-xs flex items-center justify-between gap-4 animate-in fade-in"
                        >
                          <div className="flex items-center gap-2.5 min-w-0">
                            <AlertCircle size={16} className="text-rose-400 shrink-0" aria-hidden="true" />
                            <span className="truncate">{msg.content}</span>
                          </div>
                          {msg.retryPrompt && (
                            <button
                              type="button"
                              onClick={() => handleRetry(msg.retryPrompt)}
                              disabled={isTyping}
                              className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-rose-500/20 hover:bg-rose-500/30 text-rose-200 border border-rose-500/30 font-medium transition-colors cursor-pointer shrink-0 disabled:opacity-50"
                            >
                              <RotateCcw size={12} aria-hidden="true" />
                              <span>Retry</span>
                            </button>
                          )}
                        </div>
                      );
                    }

                    const isAi = msg.role !== 'user';
                    const { thinking, cleanContent } = isAi
                      ? extractThinking(msg.content, msg.thinking)
                      : { thinking: null, cleanContent: msg.content };

                    return (
                      <div key={i} className={`flex flex-col gap-1.5 ${msg.role === 'user' ? 'items-end' : 'items-start'}`}>
                        <div className="flex items-center gap-1.5 text-xs font-medium text-zinc-400 px-1">
                          {msg.role === 'user' ? <User size={14} aria-hidden="true" /> : <Bot size={14} aria-hidden="true" />}
                          {msg.role === 'user' ? 'You' : 'Bludai'}
                        </div>
                        <div
                          data-testid={msg.role === 'user' ? 'user-message-bubble' : 'assistant-message-bubble'}
                          className={`max-w-[85%] rounded-2xl px-6 py-4 text-sm leading-relaxed ${
                            msg.role === 'user'
                              ? 'bg-[#1a1c26] border border-white/[0.08] text-zinc-100 shadow-sm'
                              : 'bg-[#14161d] border border-white/[0.08] text-zinc-200 shadow-md shadow-black/30'
                          }`}
                        >
                          {isAi && showThinking && (
                            <ThinkingBlock
                              trace={msg.trace}
                              thinking={thinking}
                              duration={msg.duration}
                              onSelectArtifact={handleOpenArtifactFromTrace}
                            />
                          )}
                          {isAi && msg.cancelled ? (
                            <div
                              role="status"
                              data-testid="stopped-by-user-badge"
                              className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-[#1e202b] border border-zinc-500 text-xs font-medium text-zinc-300"
                            >
                              <Square size={10} className="fill-current text-zinc-400 shrink-0" aria-hidden="true" />
                              <span>Stopped by user</span>
                            </div>
                          ) : (
                            cleanContent && (
                              <div className="markdown-body">
                                <ReactMarkdown components={MARKDOWN_COMPONENTS}>
                                  {cleanContent}
                                </ReactMarkdown>
                              </div>
                            )
                          )}
                          {isAi && (msg.tokens || (msg.duration !== null && msg.duration !== undefined)) && (
                            <div className="mt-3 pt-2.5 border-t border-white/[0.08]">
                              <div
                                data-testid="message-metrics-footer"
                                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-[#161822] text-[11px] text-zinc-400 font-mono border border-white/[0.08]"
                                title={
                                  msg.tokens
                                    ? `Prompt tokens: ${(msg.tokens.input || 0).toLocaleString()} | Completion: ${(msg.tokens.output || 0).toLocaleString()}`
                                    : ''
                                }
                              >
                                <Cpu size={12} className="text-zinc-400" aria-hidden="true" />
                                <span>
                                  {msg.tokens?.total
                                    ? `${msg.tokens.total.toLocaleString()} tokens`
                                    : msg.tokens?.input
                                      ? `${(msg.tokens.input + (msg.tokens.output || 0)).toLocaleString()} tokens`
                                      : msg.cancelled
                                        ? '0 tokens'
                                        : 'Tokens tracked'}
                                </span>
                                {msg.duration !== null && msg.duration !== undefined && (
                                  <span className="text-zinc-400">· {msg.duration}s</span>
                                )}
                              </div>
                            </div>
                          )}
                        </div>
                      </div>
                    );
                  })}

                {isTyping && (
                  <div className="flex flex-col gap-1.5 items-start">
                    <div className="flex items-center gap-1.5 text-xs font-semibold text-zinc-400 px-1">
                      <Bot size={14} aria-hidden="true" /> Bludai
                    </div>
                    <div className="max-w-[85%] rounded-2xl px-5 py-4 text-sm border border-white/[0.08] bg-[#14161d] shadow-lg shadow-black/40 space-y-3">
                      {showThinking ? (
                        <ThinkingIndicator
                          liveTrace={liveTrace}
                          elapsedSeconds={elapsedSeconds}
                          liveStatus={liveStatus}
                        />
                      ) : (
                        <div className="flex items-center gap-2 text-xs text-zinc-400" data-testid="minimal-generating-indicator">
                          <Loader2 size={13} className="animate-spin text-zinc-400" aria-hidden="true" />
                          <span>Generating response...</span>
                        </div>
                      )}
                      {liveReply && (
                        <div className="markdown-body text-zinc-200 pt-1">
                          <ReactMarkdown components={MARKDOWN_COMPONENTS}>
                            {extractThinking(liveReply).cleanContent}
                          </ReactMarkdown>
                        </div>
                      )}
                    </div>
                  </div>
                )}

                {pendingInterrupt && (
                  <TerminalApprovalCard interruptData={pendingInterrupt} onRespond={handleResumeAction} />
                )}
              </div>
            )}

            {/* Error Banner when stream connection fails */}
            {streamError && (
              <div
                data-testid="stream-error-banner"
                className="mx-6 mb-2 p-3 rounded-xl bg-rose-500/10 border border-rose-500/20 text-rose-300 text-xs flex items-center justify-between gap-3 animate-in fade-in"
              >
                <div className="flex items-center gap-2 min-w-0">
                  <AlertCircle size={15} className="text-rose-400 shrink-0" aria-hidden="true" />
                  <span className="truncate">Stream failed: {streamError.message}</span>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <button
                    type="button"
                    data-testid="retry-button"
                    onClick={() => handleRetry(streamError.prompt)}
                    disabled={isTyping}
                    className="flex items-center gap-1.5 px-3 py-1 rounded-md bg-rose-500/20 hover:bg-rose-500/30 text-rose-200 border border-rose-500/30 font-medium transition-colors cursor-pointer disabled:opacity-50 text-[11px]"
                  >
                    <RotateCcw size={12} aria-hidden="true" /> Retry
                  </button>
                  <button
                    type="button"
                    onClick={() => setStreamError(null)}
                    className="p-1 text-rose-400 hover:text-rose-200 rounded hover:bg-rose-500/20 transition-colors cursor-pointer"
                    aria-label="Dismiss error"
                    title="Dismiss"
                  >
                    <X size={13} />
                  </button>
                </div>
              </div>
            )}

            {/* Bottom Input Area */}
            <div className="border-t border-white/[0.08] bg-[#14161d] px-6 pt-3 pb-4 space-y-2.5 shrink-0">
              <div className="flex items-center gap-4 flex-wrap">
                <ModelSelector
                  selectedModel={selectedModel}
                  setSelectedModel={setSelectedModel}
                  availableModels={availableModels}
                  label="Lead Model"
                  dropUp={true}
                  onRefresh={() => fetchModels(true)}
                  isRefreshing={isRefreshingModels}
                />
              </div>

              <div className="flex items-center gap-2 bg-[#0d0e12] border border-white/[0.08] rounded-xl px-4 py-3 focus-within:border-white/20 transition-all">
                <textarea
                  ref={inputRef}
                  id="chat-prompt-input"
                  name="prompt"
                  className="flex-1 bg-transparent border-none outline-none text-zinc-200 text-sm resize-none font-sans placeholder:text-zinc-500"
                  placeholder={
                    pendingInterrupt
                      ? 'Approve or reject terminal command first...'
                      : 'Ask Bludai to coordinate agents... (Ctrl+K)'
                  }
                  value={inputText}
                  onChange={(e) => setInputText(e.target.value)}
                  onKeyDown={handleKeyDown}
                  disabled={!!pendingInterrupt || isTyping}
                  rows={1}
                />
                {isTyping ? (
                  <button
                    type="button"
                    data-testid="stop-button"
                    aria-label="Stop execution"
                    title="Stop execution"
                    onClick={handleStopExecution}
                    className="flex items-center gap-1.5 px-2.5 py-2 text-xs font-medium text-rose-200 bg-rose-500/20 hover:bg-rose-500/30 border border-rose-500/40 rounded-lg cursor-pointer transition-all shadow-sm shrink-0"
                  >
                    <Square size={13} className="fill-current" aria-hidden="true" />
                    <span>Stop</span>
                  </button>
                ) : (
                  <button
                    type="button"
                    data-testid="send-button"
                    aria-label="Send prompt"
                    className="p-2 text-zinc-900 bg-zinc-200 hover:bg-white disabled:opacity-30 disabled:cursor-not-allowed transition-all rounded-lg cursor-pointer shadow-sm shrink-0"
                    onClick={() => sendMessage()}
                    disabled={!inputText.trim() || !!pendingInterrupt}
                    title="Send prompt"
                  >
                    <Send size={15} />
                  </button>
                )}
              </div>
            </div>
          </div>

          {/* Panel 3: Right Live Telemetry & Tool Output (Tier 2, Collapsible) */}
          <TelemetryPanel
            isOpen={showTelemetry}
            onClose={() => setShowTelemetry(false)}
            isTyping={isTyping}
            elapsedSeconds={elapsedSeconds}
            liveStatus={liveStatus}
            liveTrace={liveTrace}
            sessionPlan={sessionPlan}
            sessionArtifacts={sessionArtifacts}
            sessionSources={sessionSources}
            currentThread={currentThread}
            lastTokens={lastTokens}
            lastDuration={lastDuration}
            externalArtifactToPreview={artifactToPreview}
            onClearExternalArtifact={() => setArtifactToPreview(null)}
          />
        </div>

        {/* Tier 1: Ambient Bottom Status Bar (Compact 28px) */}
        <div
          data-testid="ambient-status-bar"
          className="h-[28px] px-4 flex items-center justify-between border-t border-white/[0.08] bg-[#14161d] text-[11px] font-mono text-zinc-400 select-none shrink-0 z-10 gap-3"
        >
          <div className="flex items-center gap-2.5 flex-1 min-w-0 overflow-hidden whitespace-nowrap">
            <button
              ref={bottomIndicatorRef}
              type="button"
              onClick={() => setIsProjectSelectorOpen((prev) => !prev)}
              className="flex items-center gap-1.5 text-zinc-300 hover:text-white transition-colors cursor-pointer px-1.5 py-0.5 rounded hover:bg-white/5 shrink-0"
              title={`Workspace: ${currentWorkspace?.path || 'No Workspace'} (Click to change)`}
            >
              <FolderGit2 size={12} className="text-cyan-400 shrink-0" aria-hidden="true" />
              <span className="truncate max-w-[110px] sm:max-w-[150px] lg:max-w-[200px] font-semibold">
                {currentWorkspace?.name || 'No Workspace'}
              </span>
              {currentWorkspace?.git_branch && (
                <span
                  className={`text-[9px] font-mono px-1 py-0.2 rounded border ${
                    currentWorkspace.git_is_clean !== false
                      ? 'bg-emerald-500/10 text-emerald-400 border-emerald-500/20'
                      : 'bg-amber-500/10 text-amber-400 border-amber-500/20'
                  }`}
                >
                  {currentWorkspace.git_branch}
                </span>
              )}
            </button>
            <span className="text-zinc-600 shrink-0">|</span>
            <span className="flex items-center gap-1 text-zinc-300 min-w-[72px] shrink">
              <span
                data-testid="status-bar-model"
                className="truncate max-w-[140px] sm:max-w-[180px] lg:max-w-[220px]"
                title={selectedModel || 'Default Model'}
              >
                {selectedModel ? selectedModel.split('/').pop() : 'Default Model'}
              </span>
            </span>
            <span className="text-zinc-600 shrink-0">|</span>
            <span data-testid="status-bar-duration" className="shrink-0">
              {elapsedSeconds > 0
                ? `${elapsedSeconds.toFixed(1)}s`
                : lastDuration !== null && lastDuration !== undefined
                  ? `${lastDuration}s`
                  : '0.0s'}
            </span>
            <span className="text-zinc-600 shrink-0">|</span>
            <span data-testid="status-bar-tokens" className="shrink-0">
              {lastTokens?.total
                ? lastTokens.total.toLocaleString()
                : lastTokens?.input
                  ? (lastTokens.input + (lastTokens.output || 0)).toLocaleString()
                  : '0'}{' '}
              tokens
            </span>
            <span className="text-zinc-600 hidden md:inline shrink-0">|</span>
            <span data-testid="status-bar-tools" className="hidden md:inline shrink-0">
              {totalToolsExecuted} tools
            </span>
          </div>

          <span
            data-testid="workplace-status-label"
            title={isTyping ? liveStatus || 'Streaming...' : 'Workplace Active'}
            className="hidden sm:inline text-zinc-300 truncate max-w-[200px] md:max-w-[260px] lg:max-w-[340px]"
          >
            {isTyping ? liveStatus || 'Streaming...' : 'Workplace Active'}
          </span>
        </div>
      </div>
    </div>
  );
}

export default App;
