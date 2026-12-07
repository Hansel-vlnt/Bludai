import React, { useState, useEffect, useRef, useMemo } from 'react';
import {
  Activity,
  Wrench,
  Cpu,
  Timer,
  CheckCircle,
  CheckCircle2,
  Circle,
  AlertCircle,
  Loader2,
  Terminal,
  X,
  FileText,
  Layers,
  ListChecks,
  Copy,
  Check,
  Users,
} from 'lucide-react';
import {
  getToolDisplay,
  shortenModelName,
  stripArtifactPrefix,
} from '../utils/thinkingParser';

const API_BASE = 'http://localhost:8000/api';

function encodeArtifactPath(cleanName) {
  return cleanName
    .split('/')
    .map((seg) => encodeURIComponent(seg))
    .join('/');
}

const TelemetryPanel = ({
  isOpen,
  onClose,
  isTyping,
  elapsedSeconds,
  liveStatus,
  liveTrace = null,
  sessionPlan = [],
  sessionArtifacts = [],
  sessionSources = [],
  currentThread = null,
  lastTokens = null,
  lastDuration = null,
  externalArtifactToPreview = null,
  onClearExternalArtifact = null,
}) => {
  const [localSelectedArtifact, setLocalSelectedArtifact] = useState(null);
  const [loadedArtifact, setLoadedArtifact] = useState(null); // { key, name, error, content, size, uri }
  const [copiedArtifact, setCopiedArtifact] = useState(false);
  const dialogRef = useRef(null);

  const selectedArtifactName = useMemo(() => {
    if (!isOpen) return null;
    const raw = externalArtifactToPreview || localSelectedArtifact;
    return raw ? stripArtifactPrefix(raw) : null;
  }, [isOpen, externalArtifactToPreview, localSelectedArtifact]);

  const artifactRequestKey = selectedArtifactName ? `${currentThread || ''}::${selectedArtifactName}` : null;

  const previewArtifact = useMemo(() => {
    if (!selectedArtifactName) return null;
    if (!currentThread) {
      return {
        name: selectedArtifactName,
        loading: false,
        error: 'No active session thread selected.',
        content: '',
        size: 0,
        uri: `artifact://${selectedArtifactName}`,
      };
    }
    if (loadedArtifact && loadedArtifact.key === artifactRequestKey) {
      return {
        name: loadedArtifact.name,
        loading: false,
        error: loadedArtifact.error,
        content: loadedArtifact.content,
        size: loadedArtifact.size,
        uri: loadedArtifact.uri,
      };
    }
    return {
      name: selectedArtifactName,
      loading: true,
      error: null,
      content: '',
      size: 0,
      uri: `artifact://${selectedArtifactName}`,
    };
  }, [selectedArtifactName, currentThread, loadedArtifact, artifactRequestKey]);

  const plan = useMemo(() => {
    if (Array.isArray(liveTrace?.plan) && liveTrace.plan.length > 0) return liveTrace.plan;
    return Array.isArray(sessionPlan) ? sessionPlan : [];
  }, [liveTrace, sessionPlan]);

  const subagents = useMemo(() => {
    const order = Array.isArray(liveTrace?.subagentOrder) ? liveTrace.subagentOrder : [];
    const map = liveTrace?.subagents || {};
    return order.map((id) => map[id]).filter(Boolean);
  }, [liveTrace]);

  const toolCalls = useMemo(() => {
    const list = [];
    for (const sub of subagents) {
      for (const tool of sub.tools || []) {
        list.push({
          ...tool,
          role: sub.role || 'Specialist',
          subagent_id: sub.subagent_id,
        });
      }
    }
    return list;
  }, [subagents]);

  const artifacts = useMemo(() => {
    const seen = new Set();
    const merged = [];
    const addRaw = (raw) => {
      const clean = stripArtifactPrefix(typeof raw === 'string' ? raw : raw?.uri || raw?.name || '');
      if (!clean || seen.has(clean)) return;
      seen.add(clean);
      merged.push(clean);
    };
    for (const a of sessionArtifacts || []) addRaw(a);
    for (const sub of subagents) {
      for (const a of sub.artifacts || []) addRaw(a);
    }
    return merged;
  }, [sessionArtifacts, subagents]);

  const openArtifactPreview = (rawName) => {
    const cleanName = stripArtifactPrefix(rawName);
    if (!cleanName) return;
    setCopiedArtifact(false);
    setLocalSelectedArtifact(cleanName);
  };

  // Fetch selected artifact asynchronously without synchronous setState inside useEffect
  useEffect(() => {
    if (!selectedArtifactName || !currentThread) return undefined;
    let cancelled = false;
    const reqKey = artifactRequestKey;
    const url = `${API_BASE}/sessions/${encodeURIComponent(currentThread)}/artifacts/${encodeArtifactPath(selectedArtifactName)}`;

    fetch(url)
      .then(async (res) => {
        if (!res.ok) {
          let detail = `HTTP ${res.status}`;
          try {
            const errJson = await res.json();
            if (errJson?.detail) detail = errJson.detail;
          } catch {
            // Ignore non-JSON error body
          }
          throw new Error(detail);
        }
        return res.json();
      })
      .then((data) => {
        if (cancelled) return;
        setLoadedArtifact({
          key: reqKey,
          name: data.name || selectedArtifactName,
          error: null,
          content: data.content ?? '',
          size: data.size ?? (data.content ? data.content.length : 0),
          uri: data.uri || `artifact://${selectedArtifactName}`,
        });
      })
      .catch((err) => {
        if (cancelled) return;
        setLoadedArtifact({
          key: reqKey,
          name: selectedArtifactName,
          error: err.message || 'Failed to load artifact.',
          content: '',
          size: 0,
          uri: `artifact://${selectedArtifactName}`,
        });
      });

    return () => {
      cancelled = true;
    };
  }, [selectedArtifactName, currentThread, artifactRequestKey]);

  // Synchronize native <dialog> modal state using showModal() (DOM-only side effect)
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (previewArtifact) {
      if (!dialog.open) {
        dialog.showModal();
      }
    } else if (dialog.open) {
      dialog.close();
    }
  }, [previewArtifact]);

  // Light-dismiss fallback for browsers without native <dialog closedby="any">
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog || 'closedBy' in HTMLDialogElement.prototype) return undefined;

    const isOutside = (e) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    let pressedOutside = false;
    const onDown = (e) => {
      pressedOutside = isOutside(e);
    };
    const onUp = (e) => {
      if (pressedOutside && isOutside(e)) {
        dialog.close();
      }
    };
    dialog.addEventListener('pointerdown', onDown);
    dialog.addEventListener('pointerup', onUp);
    return () => {
      dialog.removeEventListener('pointerdown', onDown);
      dialog.removeEventListener('pointerup', onUp);
    };
  }, [previewArtifact]);

  const handleClosePreview = () => {
    if (dialogRef.current) {
      dialogRef.current.returnValue = '';
      if (dialogRef.current.open) {
        dialogRef.current.close();
      }
    }
    setLocalSelectedArtifact(null);
    setCopiedArtifact(false);
    onClearExternalArtifact?.();
  };

  const handleClosePanel = () => {
    setLocalSelectedArtifact(null);
    setCopiedArtifact(false);
    onClearExternalArtifact?.();
    onClose?.();
  };

  const handleCopyArtifact = () => {
    if (!previewArtifact?.content) return;
    if (navigator?.clipboard?.writeText) {
      navigator.clipboard.writeText(previewArtifact.content).catch(() => {});
    }
    setCopiedArtifact(true);
    setTimeout(() => setCopiedArtifact(false), 1800);
  };

  if (!isOpen) return null;

  const runningToolCount = toolCalls.filter((t) => t.status === 'running').length;

  return (
    <>
      {/* Mobile/Tablet Backdrop when in overlay mode (<xl) */}
      <div
        className="absolute inset-0 bg-black/50 backdrop-blur-xs z-30 xl:hidden animate-in fade-in duration-150"
        onClick={handleClosePanel}
      />

      <aside
        aria-label="Live Telemetry"
        data-testid="telemetry-panel"
        className="absolute inset-y-0 right-0 z-40 w-[350px] max-w-[88vw] xl:relative xl:inset-auto xl:z-20 h-full bg-[#14161d] border-l border-white/[0.08] flex flex-col shrink-0 overflow-hidden shadow-2xl xl:shadow-none animate-in slide-in-from-right duration-200"
      >
        {/* Panel Header */}
        <div className="h-[52px] px-4 flex items-center justify-between border-b border-white/[0.08] bg-[#14161d] shrink-0">
          <div className="flex items-center gap-2">
            <Activity size={14} className="text-zinc-400" aria-hidden="true" />
            <span className="text-xs font-semibold text-zinc-200 uppercase tracking-wider">Live Telemetry</span>
          </div>
          <div className="flex items-center gap-2">
            <span
              className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md text-[10px] font-mono border ${
                isTyping
                  ? 'bg-amber-500/10 text-amber-300 border-amber-500/25'
                  : 'bg-white/5 text-zinc-400 border-white/[0.08]'
              }`}
            >
              <span
                className={`w-1.5 h-1.5 rounded-full ${isTyping ? 'bg-amber-400 animate-pulse' : 'bg-zinc-500'}`}
                aria-hidden="true"
              />
              {isTyping ? 'Streaming' : 'Idle'}
            </span>
            {onClose && (
              <button
                type="button"
                onClick={handleClosePanel}
                aria-label="Close telemetry panel"
                className="p-1 text-zinc-400 hover:text-zinc-200 hover:bg-white/5 rounded-md transition-colors cursor-pointer"
                title="Close telemetry panel"
              >
                <X size={14} />
              </button>
            )}
          </div>
        </div>

        {/* Content Body */}
        <div className="flex-1 overflow-y-auto divide-y divide-white/[0.08] custom-scrollbar">
          {/* 1. Execution Status */}
          <div className="p-4 space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-1.5 text-[11px] font-medium text-zinc-400 uppercase tracking-wider">
                <Timer size={13} className="text-zinc-500" aria-hidden="true" />
                <span>Orchestration Status</span>
              </div>
              <span className="text-[11px] font-mono tabular-nums text-zinc-300 bg-white/5 px-2 py-0.5 rounded border border-white/[0.08]">
                {elapsedSeconds > 0 ? `${elapsedSeconds.toFixed(1)}s` : lastDuration ? `${lastDuration}s` : '0.0s'}
              </span>
            </div>

            <div className="flex items-center gap-3 bg-[#0d0e12]/60 border border-white/[0.08] rounded-lg p-3">
              {isTyping ? (
                <Loader2 size={16} className="text-amber-400 animate-spin shrink-0" aria-hidden="true" />
              ) : (
                <CheckCircle size={16} className="text-emerald-400 shrink-0" aria-hidden="true" />
              )}
              <div className="flex flex-col min-w-0">
                <span className="text-xs font-medium text-zinc-200 truncate">
                  {isTyping ? liveStatus || 'Processing task...' : 'Workflow ready'}
                </span>
                <span className="text-[11px] text-zinc-400 truncate">
                  {isTyping
                    ? subagents.length > 0
                      ? `${subagents.filter((s) => s.status === 'running').length} active of ${subagents.length} subagents`
                      : 'Lead Agent coordinating execution'
                    : 'Standing by for next prompt'}
                </span>
              </div>
            </div>
          </div>

          {/* 2. Active Plan Checklist */}
          <div className="p-4 space-y-2.5" data-testid="telemetry-plan">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-1.5 text-[11px] font-medium text-zinc-400 uppercase tracking-wider">
                <ListChecks size={13} className="text-zinc-500" aria-hidden="true" />
                <span>Active Plan ({plan.length})</span>
              </div>
              {plan.length > 0 && (
                <span className="text-[10px] font-mono text-zinc-400">
                  {plan.filter((s) => s.status === 'done').length}/{plan.length} done
                </span>
              )}
            </div>

            {plan.length === 0 ? (
              <p className="text-[11px] text-zinc-500 bg-[#0d0e12]/60 border border-white/[0.08] rounded-lg px-3 py-2.5">
                No active plan yet. Complex multi-step requests generate an execution checklist here.
              </p>
            ) : (
              <ol className="space-y-1.5">
                {plan.map((step, idx) => (
                  <li
                    key={step.id || idx}
                    className="flex items-start gap-2 bg-[#0d0e12]/60 border border-white/[0.08] rounded-lg px-2.5 py-2 text-xs"
                  >
                    <span className="mt-0.5 shrink-0" aria-hidden="true">
                      {step.status === 'done' ? (
                        <CheckCircle2 size={12} className="text-emerald-400" />
                      ) : step.status === 'in_progress' ? (
                        <Loader2 size={12} className="text-amber-400 animate-spin" />
                      ) : step.status === 'blocked' ? (
                        <AlertCircle size={12} className="text-rose-400" />
                      ) : (
                        <Circle size={11} className="text-zinc-600" />
                      )}
                    </span>
                    <div className="min-w-0 flex-1">
                      <span
                        className={`block leading-snug ${
                          step.status === 'done'
                            ? 'text-zinc-400 line-through decoration-zinc-600'
                            : 'text-zinc-200'
                        }`}
                      >
                        {step.title}
                      </span>
                      {step.assigned_role && (
                        <span className="text-[10px] font-mono text-zinc-500">{step.assigned_role}</span>
                      )}
                    </div>
                  </li>
                ))}
              </ol>
            )}
          </div>

          {/* 3. Parallel Subagents Live Rows */}
          <div className="p-4 space-y-2.5" data-testid="telemetry-subagents">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-1.5 text-[11px] font-medium text-zinc-400 uppercase tracking-wider">
                <Users size={13} className="text-zinc-500" aria-hidden="true" />
                <span>Parallel Subagents ({subagents.length})</span>
              </div>
            </div>

            {subagents.length === 0 ? (
              <p className="text-[11px] text-zinc-500 bg-[#0d0e12]/60 border border-white/[0.08] rounded-lg px-3 py-2.5">
                No subagents spawned in the current run.
              </p>
            ) : (
              <div className="space-y-1.5">
                {subagents.map((sub) => {
                  const totalTok =
                    sub.tokens?.total || (sub.tokens?.input || 0) + (sub.tokens?.output || 0);
                  const statusClass =
                    sub.status === 'running'
                      ? 'bg-amber-500/10 text-amber-300 border-amber-500/25'
                      : sub.status === 'completed'
                        ? 'bg-emerald-500/10 text-emerald-300 border-emerald-500/25'
                        : sub.status === 'error'
                          ? 'bg-rose-500/10 text-rose-300 border-rose-500/25'
                          : 'bg-white/5 text-zinc-400 border-white/[0.08]';

                  return (
                    <div
                      key={sub.subagent_id}
                      className="bg-[#0d0e12]/60 border border-white/[0.08] rounded-lg px-2.5 py-2 space-y-1"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-medium text-zinc-200 truncate">{sub.role}</span>
                        <span className={`text-[9px] font-mono uppercase px-1.5 py-0.5 rounded border shrink-0 ${statusClass}`}>
                          {sub.status || 'running'}
                        </span>
                      </div>
                      <div className="flex items-center justify-between text-[10px] font-mono text-zinc-400">
                        <span>
                          {sub.toolsUsed ?? sub.tools?.length ?? 0}/{sub.budget ?? 8} tools
                        </span>
                        <span>
                          {totalTok > 0 ? `${totalTok.toLocaleString()} tok` : shortenModelName(sub.model) || 'pending'}
                        </span>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* 4. Tool Invocations Stream */}
          <div className="p-4 space-y-2.5" data-testid="telemetry-tools">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-1.5 text-[11px] font-medium text-zinc-400 uppercase tracking-wider">
                <Wrench size={13} className="text-zinc-500" aria-hidden="true" />
                <span>Tool Invocations ({toolCalls.length})</span>
              </div>
              {runningToolCount > 0 && (
                <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-amber-500/10 text-amber-300 border border-amber-500/25">
                  {runningToolCount} running
                </span>
              )}
            </div>

            {toolCalls.length === 0 ? (
              <div className="bg-[#0d0e12]/60 border border-white/[0.08] rounded-lg p-3 text-center">
                <Terminal size={18} className="mx-auto text-zinc-600 mb-1.5" aria-hidden="true" />
                <p className="text-xs text-zinc-400 font-medium">No tool calls recorded</p>
                <p className="text-[10px] text-zinc-500 mt-0.5">Search, file, and shell invocations stream here</p>
              </div>
            ) : (
              <div className="space-y-1.5">
                {toolCalls.map((t, idx) => {
                  const display = getToolDisplay(t.name);
                  const status = t.status || 'running';
                  const statusClasses =
                    status === 'running'
                      ? 'bg-amber-500/10 text-amber-300 border-amber-500/25'
                      : status === 'completed'
                        ? 'bg-emerald-500/10 text-emerald-300 border-emerald-500/25'
                        : 'bg-rose-500/10 text-rose-300 border-rose-500/25';

                  return (
                    <div
                      key={t.id || `${t.name}-${idx}`}
                      data-tool-id={t.id}
                      data-tool-status={status}
                      className="flex items-center justify-between gap-2 bg-[#0d0e12]/60 border border-white/[0.08] rounded-lg px-2.5 py-2"
                      title={t.preview ? `${t.name}: ${t.preview}` : t.name}
                    >
                      <div className="min-w-0">
                        <div className="text-xs font-medium text-zinc-200 truncate">{display.label}</div>
                        <div className="text-[10px] font-mono text-zinc-500 truncate">
                          {t.role} · {t.name}
                        </div>
                      </div>
                      <span
                        className={`inline-flex items-center gap-1 text-[9px] font-mono uppercase px-1.5 py-0.5 rounded border shrink-0 ${statusClasses}`}
                      >
                        {status === 'running' && (
                          <span className="w-1.5 h-1.5 rounded-full bg-amber-400 animate-pulse" aria-hidden="true" />
                        )}
                        <span>{status}</span>
                      </span>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* 5. Generated Artifacts */}
          <div className="p-4 space-y-2.5" data-testid="telemetry-artifacts">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-1.5 text-[11px] font-medium text-zinc-400 uppercase tracking-wider">
                <Layers size={13} className="text-zinc-500" aria-hidden="true" />
                <span>Generated Artifacts ({artifacts.length})</span>
              </div>
            </div>

            {artifacts.length === 0 ? (
              <p className="text-[11px] text-zinc-500 bg-[#0d0e12]/60 border border-white/[0.08] rounded-lg px-3 py-2.5">
                No artifacts saved for this session yet.
              </p>
            ) : (
              <div className="space-y-1.5">
                {artifacts.map((cleanName) => (
                  <button
                    key={cleanName}
                    type="button"
                    data-testid={`artifact-item-${cleanName}`}
                    onClick={() => openArtifactPreview(cleanName)}
                    className="w-full flex items-center justify-between gap-2 bg-[#0d0e12]/60 hover:bg-white/[0.05] border border-white/[0.08] hover:border-teal-500/35 rounded-lg px-2.5 py-2 text-left transition-colors cursor-pointer"
                  >
                    <span className="flex items-center gap-2 min-w-0">
                      <FileText size={13} className="text-teal-400 shrink-0" aria-hidden="true" />
                      <span className="text-xs font-mono text-zinc-200 truncate">{cleanName}</span>
                    </span>
                    <span className="text-[10px] font-mono text-zinc-500 shrink-0">Preview</span>
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* 6. Resource & Token Telemetry */}
          <div className="p-4 space-y-3">
            <div className="flex items-center gap-1.5 text-[11px] font-medium text-zinc-400 uppercase tracking-wider">
              <Cpu size={13} className="text-zinc-500" aria-hidden="true" />
              <span>Resource &amp; Token Telemetry</span>
            </div>

            <div className="grid grid-cols-3 gap-2">
              <div className="bg-[#0d0e12]/60 border border-white/[0.08] rounded-lg p-2 text-center">
                <span className="text-[10px] text-zinc-400 uppercase block">Input</span>
                <span className="text-xs font-mono font-medium text-zinc-200 mt-0.5 block">
                  {lastTokens?.input ? lastTokens.input.toLocaleString() : '0'}
                </span>
              </div>
              <div className="bg-[#0d0e12]/60 border border-white/[0.08] rounded-lg p-2 text-center">
                <span className="text-[10px] text-zinc-400 uppercase block">Output</span>
                <span className="text-xs font-mono font-medium text-zinc-200 mt-0.5 block">
                  {lastTokens?.output ? lastTokens.output.toLocaleString() : '0'}
                </span>
              </div>
              <div className="bg-[#0d0e12]/60 border border-white/[0.08] rounded-lg p-2 text-center">
                <span className="text-[10px] text-zinc-400 uppercase block">Total</span>
                <span className="text-xs font-mono font-medium text-zinc-200 mt-0.5 block">
                  {lastTokens?.total ? lastTokens.total.toLocaleString() : '0'}
                </span>
              </div>
            </div>

            {sessionSources.length > 0 && (
              <div className="pt-1 flex items-center justify-between text-[11px] text-zinc-400">
                <span>Collected Sources:</span>
                <span className="font-mono text-zinc-300">{sessionSources.length}</span>
              </div>
            )}

            <div className="pt-1 flex items-center justify-between text-[11px] text-zinc-400 min-w-0">
              <span>Gateway Proxy:</span>
              <span className="font-mono text-zinc-300">9Router (20128)</span>
            </div>
          </div>
        </div>
      </aside>

      {/* Native <dialog> Artifact Preview Modal */}
      <dialog
        ref={dialogRef}
        closedby="any"
        aria-labelledby="artifact-preview-title"
        data-testid="artifact-preview-modal"
        onClose={() => {
          if (dialogRef.current) dialogRef.current.returnValue = '';
          setLocalSelectedArtifact(null);
          setCopiedArtifact(false);
          onClearExternalArtifact?.();
        }}
        className="m-auto w-[min(780px,92vw)] max-h-[82vh] p-0 bg-[#14161d] text-zinc-200 border border-white/[0.12] rounded-2xl shadow-2xl shadow-black/90 overflow-hidden open:flex flex-col"
      >
        {previewArtifact && (
          <>
            <div className="px-5 py-3.5 border-b border-white/[0.08] flex items-center justify-between gap-3 bg-[#171a23]">
              <div className="min-w-0">
                <h1
                  id="artifact-preview-title"
                  className="text-sm font-semibold text-zinc-100 font-mono truncate flex items-center gap-2"
                >
                  <FileText size={15} className="text-teal-400 shrink-0" aria-hidden="true" />
                  <span className="truncate">{previewArtifact.name}</span>
                </h1>
                <div className="text-[11px] font-mono text-zinc-400 mt-0.5">
                  {previewArtifact.uri}
                  {previewArtifact.size > 0 && ` · ${previewArtifact.size.toLocaleString()} bytes`}
                </div>
              </div>

              <div className="flex items-center gap-1.5 shrink-0">
                {!previewArtifact.loading && !previewArtifact.error && (
                  <button
                    type="button"
                    onClick={handleCopyArtifact}
                    aria-label={copiedArtifact ? 'Copied artifact content' : 'Copy artifact content'}
                    className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-white/[0.05] hover:bg-white/[0.1] border border-white/[0.08] text-xs text-zinc-200 cursor-pointer"
                  >
                    {copiedArtifact ? (
                      <>
                        <Check size={13} className="text-emerald-400" aria-hidden="true" />
                        <span>Copied</span>
                      </>
                    ) : (
                      <>
                        <Copy size={13} aria-hidden="true" />
                        <span>Copy</span>
                      </>
                    )}
                  </button>
                )}
                <button
                  type="button"
                  onClick={handleClosePreview}
                  aria-label="Close artifact preview"
                  autoFocus
                  className="p-1.5 text-zinc-400 hover:text-zinc-100 hover:bg-white/10 rounded-lg cursor-pointer"
                >
                  <X size={16} />
                </button>
              </div>
            </div>

            <div className="flex-1 overflow-y-auto p-5 bg-[#0d0e12] custom-scrollbar">
              {previewArtifact.loading ? (
                <div className="flex items-center justify-center gap-2 py-12 text-xs text-zinc-400">
                  <Loader2 size={16} className="animate-spin text-teal-400" aria-hidden="true" />
                  <span>Loading artifact content...</span>
                </div>
              ) : previewArtifact.error ? (
                <div className="rounded-xl bg-rose-500/10 border border-rose-500/25 p-4 text-xs text-rose-300 flex items-start gap-2.5">
                  <AlertCircle size={15} className="text-rose-400 shrink-0 mt-0.5" aria-hidden="true" />
                  <div>
                    <div className="font-semibold text-rose-200 mb-1">Unable to load artifact</div>
                    <p>{previewArtifact.error}</p>
                  </div>
                </div>
              ) : (
                <pre
                  data-testid="artifact-preview-content"
                  className="text-xs font-mono text-zinc-200 whitespace-pre-wrap break-words leading-relaxed"
                >
                  {previewArtifact.content || '(Empty artifact)'}
                </pre>
              )}
            </div>
          </>
        )}
      </dialog>
    </>
  );
};

export default TelemetryPanel;
