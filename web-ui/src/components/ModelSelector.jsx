import React, { useState, useEffect, useRef, useCallback, useMemo, useId } from 'react';
import {
  Cpu,
  RotateCw,
  Check,
  Search,
  Activity,
  Loader2,
  CheckCircle2,
  AlertCircle,
  Square,
} from 'lucide-react';

const API_BASE = 'http://localhost:8000/api';
const PING_CACHE_STORAGE_KEY = 'bludai_model_ping_cache_v1';
const PING_CACHE_TTL_MS = 15 * 60 * 1000;
const BATCH_PING_CONCURRENCY = 3;

// Shared in-memory subscribers so multiple ModelSelector instances stay in sync across modals
const pingCacheSubscribers = new Set();

function readPingCache() {
  if (typeof window === 'undefined' || !window.sessionStorage) return {};
  try {
    const raw = window.sessionStorage.getItem(PING_CACHE_STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object') return {};
    const now = Date.now();
    const fresh = {};
    for (const [modelId, entry] of Object.entries(parsed)) {
      if (
        entry &&
        (entry.status === 'ok' || entry.status === 'error') &&
        typeof entry.checkedAt === 'number' &&
        now - entry.checkedAt < PING_CACHE_TTL_MS
      ) {
        fresh[modelId] = entry;
      }
    }
    return fresh;
  } catch {
    return {};
  }
}

function writePingCacheEntry(modelId, entry) {
  const current = readPingCache();
  const next = { ...current, [modelId]: entry };
  if (typeof window !== 'undefined' && window.sessionStorage) {
    try {
      window.sessionStorage.setItem(PING_CACHE_STORAGE_KEY, JSON.stringify(next));
    } catch {
      // Ignore storage quota errors
    }
  }
  pingCacheSubscribers.forEach((cb) => cb(modelId, entry));
  return next;
}

function formatModelProvider(model) {
  const id = String(model?.id || '');
  const lower = id.toLowerCase();
  const parts = id.split('/').filter(Boolean);
  const prefix = String(model?.provider || (parts.length > 1 ? parts[0] : '')).trim();

  let family = '';
  if (lower.includes('gemini')) family = 'Gemini';
  else if (lower.includes('claude')) family = 'Anthropic';
  else if (lower.includes('gemma')) family = 'Gemma';
  else if (/(^|[/-])(gpt|o1|o3|o4)([/-]|$)/.test(lower)) family = 'OpenAI';
  else if (lower.includes('deepseek')) family = 'DeepSeek';
  else if (lower.includes('llama') || lower.includes('meta/')) family = 'Meta';
  else if (lower.includes('nemotron')) family = 'Nvidia';
  else if (lower.includes('kimi') || lower.includes('moonshot')) family = 'Moonshot';
  else if (lower.includes('minimax')) family = 'MiniMax';
  else if (lower.includes('mimo')) family = 'MiMo';
  else if (lower.includes('qwen')) family = 'Qwen';
  else if (parts.length >= 3) family = parts[1];

  if (prefix && family && prefix.toLowerCase() !== family.toLowerCase()) {
    return `${prefix} · ${family}`;
  }
  return prefix || family || 'LLM';
}

function getTagPresentation(rawTag) {
  const normalized = String(rawTag || 'Fast').trim();
  const lower = normalized.toLowerCase();
  if (lower === 'high') {
    return {
      label: 'High',
      cls: 'border-amber-500/30 bg-amber-500/10 text-amber-300',
    };
  }
  if (lower === 'medium') {
    return {
      label: 'Medium',
      cls: 'border-sky-500/30 bg-sky-500/10 text-sky-300',
    };
  }
  return {
    label: normalized || 'Fast',
    cls: 'border-white/[0.1] bg-white/[0.05] text-zinc-300',
  };
}

function formatPingTooltip(modelId, state) {
  if (!state || state.status === 'idle') {
    return `Not tested yet — click Ping to probe ${modelId}.`;
  }
  if (state.status === 'testing') {
    return `Testing ${modelId} via 9Router...`;
  }
  if (state.status === 'ok') {
    const latency = typeof state.latency_ms === 'number' ? `${Math.round(state.latency_ms)}ms` : 'ok';
    const httpPart = state.http_status ? ` · HTTP ${state.http_status}` : '';
    const detail = state.message ? ` — ${state.message}` : '';
    return `Reachable (${latency}${httpPart})${detail}`;
  }
  const codePart = state.http_status ? `HTTP ${state.http_status}` : 'Error';
  const latencyPart = typeof state.latency_ms === 'number' && state.latency_ms > 0 ? ` · ${Math.round(state.latency_ms)}ms` : '';
  const detail = state.message ? ` — ${state.message}` : '';
  return `Probe failed (${codePart}${latencyPart})${detail}`;
}

const ModelSelector = ({
  selectedModel,
  setSelectedModel,
  availableModels = [],
  label = 'Model',
  onRefresh,
  isRefreshing = false,
  allowDefault = false,
  defaultLabel = 'Default (Workspace Model)',
  dropUp = false,
  isFullWidth = false,
  className = '',
}) => {
  const [showModelMenu, setShowModelMenu] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [computedPlacement, setComputedPlacement] = useState('bottom');
  const [alignRight, setAlignRight] = useState(false);
  const [pingStates, setPingStates] = useState(() => readPingCache());
  const [batchProgress, setBatchProgress] = useState(null); // { done, total } | null
  const [activeTooltip, setActiveTooltip] = useState(null); // { modelId, top, right } | null

  const dropdownRef = useRef(null);
  const menuPanelRef = useRef(null);
  const listScrollRef = useRef(null);
  const tooltipAnchorRef = useRef(null);
  const controllersRef = useRef(new Map()); // modelId -> AbortController
  const batchControllerRef = useRef(null);
  const tooltipCloseTimerRef = useRef(null);
  const tooltipId = useId();

  const menuPlacement = dropUp ? 'top' : computedPlacement;

  // Keep multiple ModelSelector instances synchronized when any selector saves a ping result
  useEffect(() => {
    const onExternalUpdate = (modelId, entry) => {
      setPingStates((prev) => ({ ...prev, [modelId]: entry }));
    };
    pingCacheSubscribers.add(onExternalUpdate);
    return () => {
      pingCacheSubscribers.delete(onExternalUpdate);
    };
  }, []);

  const abortAllPings = useCallback(() => {
    if (batchControllerRef.current) {
      batchControllerRef.current.abort();
      batchControllerRef.current = null;
    }
    if (controllersRef.current.size > 0) {
      for (const ctrl of controllersRef.current.values()) {
        ctrl.abort();
      }
      controllersRef.current.clear();
    }
    setBatchProgress(null);
    setPingStates((prev) => {
      let changed = false;
      const cached = readPingCache();
      const next = { ...prev };
      for (const [id, entry] of Object.entries(prev)) {
        if (entry?.status === 'testing') {
          changed = true;
          if (cached[id]) {
            next[id] = cached[id];
          } else {
            delete next[id];
          }
        }
      }
      return changed ? next : prev;
    });
  }, []);

  const clearTooltip = useCallback(() => {
    if (tooltipCloseTimerRef.current) {
      clearTimeout(tooltipCloseTimerRef.current);
      tooltipCloseTimerRef.current = null;
    }
    tooltipAnchorRef.current = null;
    setActiveTooltip(null);
  }, []);

  const closeMenu = useCallback(() => {
    abortAllPings();
    clearTooltip();
    setShowModelMenu(false);
  }, [abortAllPings, clearTooltip]);

  useEffect(() => {
    return () => {
      abortAllPings();
      if (tooltipCloseTimerRef.current) {
        clearTimeout(tooltipCloseTimerRef.current);
      }
    };
  }, [abortAllPings]);

  useEffect(() => {
    if (!showModelMenu) return undefined;
    const handleClickOutside = (e) => {
      if (dropdownRef.current && !dropdownRef.current.contains(e.target)) {
        closeMenu();
      }
    };
    const handleKeyDown = (e) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        if (activeTooltip) {
          clearTooltip();
          return;
        }
        closeMenu();
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    document.addEventListener('keydown', handleKeyDown, true);
    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
      document.removeEventListener('keydown', handleKeyDown, true);
    };
  }, [showModelMenu, activeTooltip, clearTooltip, closeMenu]);

  const handleToggleMenu = () => {
    if (showModelMenu) {
      closeMenu();
      return;
    }
    setPingStates(readPingCache());
    if (dropdownRef.current) {
      const rect = dropdownRef.current.getBoundingClientRect();
      if (!dropUp) {
        const spaceBelow = window.innerHeight - rect.bottom;
        const spaceAbove = rect.top;
        setComputedPlacement(spaceBelow < 380 && spaceAbove > spaceBelow ? 'top' : 'bottom');
      }
      setAlignRight(rect.left + 448 > window.innerWidth && rect.right > 340);
    }
    setShowModelMenu(true);
  };

  let safeSelected = selectedModel;
  if (!safeSelected && !allowDefault) {
    safeSelected = availableModels.length > 0 ? availableModels[0].id : 'None';
  }

  const displayName = !safeSelected ? defaultLabel : safeSelected.split('/').pop();
  const selectedPingState = safeSelected ? pingStates[safeSelected] : null;

  const filteredModels = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return availableModels || [];
    return (availableModels || []).filter((m) => {
      const name = String(m.name || m.id.split('/').pop()).toLowerCase();
      const providerLabel = formatModelProvider(m).toLowerCase();
      const tag = String(m.tag || '').toLowerCase();
      return (
        name.includes(q) ||
        String(m.id || '').toLowerCase().includes(q) ||
        providerLabel.includes(q) ||
        tag.includes(q)
      );
    });
  }, [availableModels, searchQuery]);

  const pingSingleModel = useCallback(async (modelId, parentSignal = null) => {
    if (!modelId) return null;

    // Cancel any existing probe for the same model
    const prevCtrl = controllersRef.current.get(modelId);
    if (prevCtrl) prevCtrl.abort();

    const controller = new AbortController();
    controllersRef.current.set(modelId, controller);

    const onParentAbort = () => controller.abort();
    if (parentSignal) {
      if (parentSignal.aborted) {
        controller.abort();
      } else {
        parentSignal.addEventListener('abort', onParentAbort, { once: true });
      }
    }

    const previousSettled = readPingCache()[modelId] || null;
    setPingStates((prev) => ({
      ...prev,
      [modelId]: { status: 'testing', latency_ms: 0, http_status: null, message: '' },
    }));

    const startedAt = performance.now();
    try {
      const res = await fetch(`${API_BASE}/models/test`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: controller.signal,
        body: JSON.stringify({ model: modelId }),
      });

      let payload = null;
      try {
        payload = await res.json();
      } catch {
        payload = null;
      }

      if (controller.signal.aborted) return null;

      const elapsed = Math.max(0, Math.round(performance.now() - startedAt));
      const entry =
        res.ok && payload && (payload.status === 'ok' || payload.status === 'error')
          ? {
              status: payload.status,
              latency_ms: typeof payload.latency_ms === 'number' ? Math.round(payload.latency_ms) : elapsed,
              http_status: payload.http_status ?? res.status,
              message: String(payload.message || (payload.status === 'ok' ? 'OK' : 'Probe failed')),
              checkedAt: Date.now(),
            }
          : {
              status: 'error',
              latency_ms: elapsed,
              http_status: payload?.http_status ?? res.status,
              message: String(payload?.detail || payload?.message || `HTTP ${res.status}`),
              checkedAt: Date.now(),
            };

      writePingCacheEntry(modelId, entry);
      setPingStates((prev) => ({ ...prev, [modelId]: entry }));
      return entry;
    } catch (err) {
      if (err?.name === 'AbortError' || controller.signal.aborted) {
        setPingStates((prev) => {
          const next = { ...prev };
          if (previousSettled) {
            next[modelId] = previousSettled;
          } else if (next[modelId]?.status === 'testing') {
            delete next[modelId];
          }
          return next;
        });
        return null;
      }

      const elapsed = Math.max(0, Math.round(performance.now() - startedAt));
      const entry = {
        status: 'error',
        latency_ms: elapsed,
        http_status: null,
        message: err?.message || 'Unable to reach /api/models/test',
        checkedAt: Date.now(),
      };
      writePingCacheEntry(modelId, entry);
      setPingStates((prev) => ({ ...prev, [modelId]: entry }));
      return entry;
    } finally {
      if (parentSignal) {
        parentSignal.removeEventListener('abort', onParentAbort);
      }
      if (controllersRef.current.get(modelId) === controller) {
        controllersRef.current.delete(modelId);
      }
    }
  }, []);

  const untestedFilteredModels = useMemo(
    () =>
      filteredModels.filter((m) => {
        const status = pingStates[m.id]?.status;
        return status !== 'ok' && status !== 'error';
      }),
    [filteredModels, pingStates]
  );

  const handlePingVisible = async (e) => {
    e.stopPropagation();
    clearTooltip();
    if (batchProgress) {
      abortAllPings();
      return;
    }

    const batchTargets =
      untestedFilteredModels.length > 0 ? untestedFilteredModels : filteredModels;
    const targets = batchTargets.map((m) => m.id);
    if (targets.length === 0) return;

    const batchCtrl = new AbortController();
    batchControllerRef.current = batchCtrl;
    setBatchProgress({ done: 0, total: targets.length });

    let cursor = 0;
    let completed = 0;

    const worker = async () => {
      while (!batchCtrl.signal.aborted) {
        const idx = cursor;
        cursor += 1;
        if (idx >= targets.length) break;
        await pingSingleModel(targets[idx], batchCtrl.signal);
        if (batchCtrl.signal.aborted) break;
        completed += 1;
        setBatchProgress((prev) => (prev ? { ...prev, done: completed } : null));
      }
    };

    const workerCount = Math.min(BATCH_PING_CONCURRENCY, targets.length);
    await Promise.all(Array.from({ length: workerCount }, () => worker()));

    if (batchControllerRef.current === batchCtrl) {
      batchControllerRef.current = null;
      setBatchProgress(null);
    }
  };

  const positionTooltipFromAnchor = useCallback((modelId, targetEl) => {
    if (!menuPanelRef.current || !targetEl || !targetEl.isConnected) {
      setActiveTooltip(null);
      return;
    }
    const panelRect = menuPanelRef.current.getBoundingClientRect();
    const badgeRect = targetEl.getBoundingClientRect();
    const listRect = listScrollRef.current?.getBoundingClientRect();
    if (listRect && (badgeRect.bottom < listRect.top || badgeRect.top > listRect.bottom)) {
      setActiveTooltip(null);
      return;
    }
    const preferAbove = badgeRect.top - panelRect.top > 84;
    const top = preferAbove ? badgeRect.top - panelRect.top - 6 : badgeRect.bottom - panelRect.top + 6;
    const right = Math.max(10, panelRect.right - badgeRect.right);
    setActiveTooltip({ modelId, top, right, placeAbove: preferAbove });
  }, []);

  const openBadgeTooltip = (modelId, targetEl) => {
    if (tooltipCloseTimerRef.current) {
      clearTimeout(tooltipCloseTimerRef.current);
      tooltipCloseTimerRef.current = null;
    }
    tooltipAnchorRef.current = targetEl;
    positionTooltipFromAnchor(modelId, targetEl);
    requestAnimationFrame(() => {
      if (tooltipAnchorRef.current === targetEl) {
        positionTooltipFromAnchor(modelId, targetEl);
      }
    });
  };

  const scheduleCloseTooltip = () => {
    if (tooltipCloseTimerRef.current) clearTimeout(tooltipCloseTimerRef.current);
    tooltipCloseTimerRef.current = setTimeout(() => {
      tooltipAnchorRef.current = null;
      setActiveTooltip(null);
      tooltipCloseTimerRef.current = null;
    }, 120);
  };

  const cancelCloseTooltip = () => {
    if (tooltipCloseTimerRef.current) {
      clearTimeout(tooltipCloseTimerRef.current);
      tooltipCloseTimerRef.current = null;
    }
  };

  const activeTooltipText = activeTooltip
    ? formatPingTooltip(activeTooltip.modelId, pingStates[activeTooltip.modelId])
    : '';

  const untestedCount = untestedFilteredModels.length;
  const batchButtonLabel =
    untestedCount === 0
      ? `Re-ping all (${filteredModels.length})`
      : untestedCount < filteredModels.length
        ? `Ping untested (${untestedCount})`
        : `Ping all (${filteredModels.length})`;
  const batchButtonTitle = batchProgress
    ? 'Abort remaining model pings'
    : untestedCount === 0
      ? `Re-ping all ${filteredModels.length} visible ${filteredModels.length === 1 ? 'model' : 'models'} (max ${BATCH_PING_CONCURRENCY} concurrent)`
      : untestedCount < filteredModels.length
        ? `Ping ${untestedCount} untested visible ${untestedCount === 1 ? 'model' : 'models'} (max ${BATCH_PING_CONCURRENCY} concurrent)`
        : `Ping all ${filteredModels.length} visible ${filteredModels.length === 1 ? 'model' : 'models'} (max ${BATCH_PING_CONCURRENCY} concurrent)`;

  return (
    <div className={`relative ${isFullWidth ? 'w-full' : 'inline-block'} ${className}`} ref={dropdownRef}>
      <button
        type="button"
        data-testid="model-selector-trigger"
        aria-haspopup="dialog"
        aria-expanded={showModelMenu}
        className={`flex items-center gap-2 px-3 py-1.5 text-xs font-medium text-zinc-200 bg-[#14161d] border border-white/[0.1] rounded-lg hover:bg-white/[0.06] hover:border-white/25 transition-colors cursor-pointer select-none focus-visible:outline-2 focus-visible:outline-cyan-400 ${
          isFullWidth ? 'w-full justify-between h-[38px]' : ''
        }`}
        onClick={handleToggleMenu}
        title={`Active Model: ${safeSelected}`}
      >
        <div className="flex items-center gap-2 min-w-0">
          <Cpu size={14} className="text-zinc-400 shrink-0" aria-hidden="true" />
          {label ? <span className="text-zinc-400 shrink-0">{label}:</span> : null}
          <strong className="font-semibold text-zinc-100 font-mono text-[11px] truncate">{displayName}</strong>
        </div>
        {selectedPingState?.status === 'ok' && (
          <span
            className="w-1.5 h-1.5 rounded-full bg-emerald-400 shrink-0"
            title={formatPingTooltip(safeSelected, selectedPingState)}
            aria-hidden="true"
          />
        )}
        {selectedPingState?.status === 'error' && (
          <span
            className="w-1.5 h-1.5 rounded-full bg-rose-400 shrink-0"
            title={formatPingTooltip(safeSelected, selectedPingState)}
            aria-hidden="true"
          />
        )}
      </button>

      {showModelMenu && (
        <div
          ref={menuPanelRef}
          data-testid="model-selector-menu"
          className={`absolute ${menuPlacement === 'top' ? 'bottom-full mb-2' : 'top-full mt-2'} ${alignRight ? 'right-0' : 'left-0'} w-[340px] sm:w-[440px] max-w-[calc(100vw-24px)] bg-[#14161d] border border-white/[0.12] rounded-xl shadow-2xl shadow-black/80 z-[70] overflow-visible ring-1 ring-white/5 flex flex-col animate-in fade-in zoom-in-95 duration-100`}
          style={{ maxHeight: 'min(460px, calc(100vh - 140px))' }}
        >
          {/* Header */}
          <div className="flex items-center justify-between gap-2 px-3.5 py-2.5 bg-[#14161d] border-b border-white/[0.08] rounded-t-xl shrink-0">
            <span className="flex items-center gap-2 text-[11px] font-semibold text-zinc-300 uppercase tracking-wider min-w-0">
              <span className="truncate">9Router Models</span>
              <span className="px-1.5 py-0.5 rounded bg-white/5 text-zinc-300 border border-white/[0.1] text-[10px] font-mono shrink-0">
                {availableModels.length}
              </span>
            </span>

            <div className="flex items-center gap-1.5 shrink-0">
              {filteredModels.length > 0 && (
                <button
                  type="button"
                  data-testid="ping-visible-button"
                  onClick={handlePingVisible}
                  className={`inline-flex items-center gap-1.5 px-2 py-1 rounded-md border text-[10px] font-mono font-medium transition-colors cursor-pointer focus-visible:outline-2 focus-visible:outline-cyan-400 ${
                    batchProgress
                      ? 'border-amber-500/40 bg-amber-500/15 text-amber-300 hover:bg-amber-500/25'
                      : 'border-white/[0.12] bg-white/[0.04] text-zinc-200 hover:bg-white/[0.1] hover:text-white'
                  }`}
                  title={batchButtonTitle}
                >
                  {batchProgress ? (
                    <>
                      <Square size={10} className="fill-current" aria-hidden="true" />
                      <span>
                        Stop ({batchProgress.done}/{batchProgress.total})
                      </span>
                    </>
                  ) : (
                    <>
                      <Activity size={11} className="text-cyan-400" aria-hidden="true" />
                      <span>{batchButtonLabel}</span>
                    </>
                  )}
                </button>
              )}

              {onRefresh && (
                <button
                  type="button"
                  className="p-1 text-zinc-400 hover:text-zinc-100 hover:bg-white/10 rounded transition-colors cursor-pointer focus-visible:outline-2 focus-visible:outline-cyan-400"
                  onClick={(e) => {
                    e.stopPropagation();
                    onRefresh();
                  }}
                  disabled={isRefreshing}
                  aria-label="Refresh models from 9Router"
                  title="Refresh models from 9Router"
                >
                  <RotateCw size={12} className={isRefreshing ? 'animate-spin' : ''} aria-hidden="true" />
                </button>
              )}
            </div>
          </div>

          {/* Search bar */}
          <div className="p-2.5 bg-[#14161d] border-b border-white/[0.08] shrink-0">
            <div className="relative flex items-center">
              <Search size={13} className="absolute left-2.5 text-zinc-400 pointer-events-none" aria-hidden="true" />
              <input
                type="text"
                data-testid="model-search-input"
                aria-label="Search models"
                className="w-full bg-[#0d0e12] border border-white/[0.1] text-zinc-100 text-xs px-3 py-1.5 pl-8 rounded-lg outline-none focus:border-cyan-400/60 placeholder:text-zinc-400 font-sans transition-colors"
                placeholder="Search model, provider (ag, openrouter), or tier..."
                value={searchQuery}
                onChange={(e) => {
                  clearTooltip();
                  setSearchQuery(e.target.value);
                }}
                autoFocus
              />
            </div>
          </div>

          {/* Scrollable models list */}
          <div
            ref={listScrollRef}
            className="overflow-y-auto custom-scrollbar divide-y divide-white/[0.07] flex-1 min-h-0"
            style={{ maxHeight: '300px' }}
            onScroll={() => {
              if (activeTooltip && tooltipAnchorRef.current) {
                positionTooltipFromAnchor(activeTooltip.modelId, tooltipAnchorRef.current);
              }
            }}
          >
            {allowDefault && (
              <div
                className={`flex items-center justify-between px-3.5 py-2 transition-colors hover:bg-white/[0.04] ${
                  !safeSelected ? 'bg-white/[0.08] border-l-2 border-cyan-400' : ''
                }`}
              >
                <button
                  type="button"
                  className="flex-1 flex items-center justify-between text-left min-w-0 cursor-pointer focus-visible:outline-2 focus-visible:outline-cyan-400 rounded py-0.5"
                  onClick={() => {
                    setSelectedModel('');
                    setSearchQuery('');
                    closeMenu();
                  }}
                >
                  <div className="flex flex-col gap-0.5 min-w-0">
                    <span className={`text-xs ${!safeSelected ? 'font-semibold text-zinc-100' : 'text-zinc-200'}`}>
                      {defaultLabel}
                    </span>
                    <span className="text-[10px] text-zinc-400 font-mono">System</span>
                  </div>
                  {!safeSelected && <Check size={14} className="text-zinc-200 shrink-0 ml-2" aria-hidden="true" />}
                </button>
              </div>
            )}

            {filteredModels.length > 0 ? (
              filteredModels.map((m) => {
                const isSelected = safeSelected === m.id;
                const providerLabel = formatModelProvider(m);
                const tagInfo = getTagPresentation(m.tag);
                const pingState = pingStates[m.id] || { status: 'idle' };
                const pingStatus = pingState.status || 'idle';
                const tooltipText = formatPingTooltip(m.id, pingState);
                const isTooltipTarget = activeTooltip?.modelId === m.id;

                let statusBadgeCls = 'border-white/[0.08] bg-white/[0.03] text-zinc-400';
                let statusBadgeText = 'idle';
                if (pingStatus === 'testing') {
                  statusBadgeCls = 'border-sky-400/35 bg-sky-500/15 text-sky-300';
                  statusBadgeText = 'testing';
                } else if (pingStatus === 'ok') {
                  statusBadgeCls = 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300';
                  statusBadgeText = `ok ${Math.round(pingState.latency_ms ?? 0)}ms`;
                } else if (pingStatus === 'error') {
                  statusBadgeCls = 'border-rose-500/35 bg-rose-500/15 text-rose-300';
                  statusBadgeText = pingState.http_status ? `err ${pingState.http_status}` : 'err';
                }

                return (
                  <div
                    key={m.id}
                    data-testid={`model-row-${m.id}`}
                    className={`flex items-center justify-between gap-2 px-3 py-2 transition-colors hover:bg-white/[0.04] ${
                      isSelected ? 'bg-white/[0.08] border-l-2 border-cyan-400' : ''
                    }`}
                  >
                    <button
                      type="button"
                      data-testid={`select-model-${m.id}`}
                      className="flex-1 flex flex-col gap-0.5 text-left min-w-0 cursor-pointer focus-visible:outline-2 focus-visible:outline-cyan-400 rounded py-0.5 pr-1"
                      onClick={() => {
                        setSelectedModel(m.id);
                        setSearchQuery('');
                        closeMenu();
                      }}
                      title={m.id}
                    >
                      <span
                        className={`text-xs truncate ${isSelected ? 'font-semibold text-zinc-100' : 'text-zinc-200'}`}
                      >
                        {m.name || m.id.split('/').pop()}
                      </span>
                      <span
                        data-testid={`model-provider-${m.id}`}
                        className="text-[10px] text-zinc-400 font-mono truncate"
                      >
                        {providerLabel}
                      </span>
                    </button>

                    <div className="flex items-center gap-1.5 shrink-0">
                      <span
                        data-testid={`model-tag-${m.id}`}
                        className={`text-[9px] px-1.5 py-0.5 rounded font-mono border uppercase shrink-0 ${tagInfo.cls}`}
                      >
                        {tagInfo.label}
                      </span>

                      <button
                        type="button"
                        data-testid={`ping-status-${m.id}`}
                        data-ping-status={pingStatus}
                        aria-describedby={isTooltipTarget ? tooltipId : undefined}
                        aria-label={`Model ${m.name || m.id} status: ${statusBadgeText}`}
                        title={tooltipText}
                        onClick={(e) => {
                          e.stopPropagation();
                          openBadgeTooltip(m.id, e.currentTarget);
                        }}
                        onMouseEnter={(e) => openBadgeTooltip(m.id, e.currentTarget)}
                        onMouseLeave={scheduleCloseTooltip}
                        onFocus={(e) => openBadgeTooltip(m.id, e.currentTarget)}
                        onBlur={scheduleCloseTooltip}
                        className={`inline-flex items-center gap-1 text-[10px] font-mono tabular-nums px-1.5 py-0.5 rounded border cursor-default focus-visible:outline-2 focus-visible:outline-cyan-400 ${statusBadgeCls}`}
                      >
                        {pingStatus === 'testing' && (
                          <Loader2 size={10} className="animate-spin shrink-0" aria-hidden="true" />
                        )}
                        {pingStatus === 'ok' && (
                          <CheckCircle2 size={10} className="shrink-0" aria-hidden="true" />
                        )}
                        {pingStatus === 'error' && (
                          <AlertCircle size={10} className="shrink-0" aria-hidden="true" />
                        )}
                        <span>{statusBadgeText}</span>
                      </button>

                      <button
                        type="button"
                        data-testid={`ping-model-${m.id}`}
                        disabled={pingStatus === 'testing'}
                        onClick={(e) => {
                          e.stopPropagation();
                          pingSingleModel(m.id);
                        }}
                        aria-label={`Ping ${m.name || m.id}`}
                        title={`Test live inference on ${m.id}`}
                        className="p-1 rounded-md border border-white/[0.1] bg-white/[0.04] text-zinc-300 hover:text-cyan-300 hover:border-cyan-400/40 hover:bg-cyan-500/10 disabled:opacity-50 disabled:cursor-wait transition-colors cursor-pointer focus-visible:outline-2 focus-visible:outline-cyan-400"
                      >
                        {pingStatus === 'testing' ? (
                          <Loader2 size={11} className="animate-spin text-sky-300" aria-hidden="true" />
                        ) : (
                          <Activity size={11} aria-hidden="true" />
                        )}
                      </button>

                      {isSelected && <Check size={13} className="text-cyan-300 shrink-0" aria-hidden="true" />}
                    </div>
                  </div>
                );
              })
            ) : (
              <div className="px-4 py-8 text-center text-xs text-zinc-400">
                {availableModels.length === 0
                  ? 'No models loaded from 9Router. Check router connection or click refresh.'
                  : 'No matching models found. Try clearing your search filter.'}
              </div>
            )}
          </div>

          {/* Footer hint */}
          <div className="px-3.5 py-1.5 bg-[#14161d] border-t border-white/[0.08] rounded-b-xl text-[10px] text-zinc-400 flex items-center justify-between gap-2 shrink-0">
            <span>Click row to select · Ping tests live inference</span>
            <span className="font-mono text-zinc-300 shrink-0">{filteredModels.length} shown</span>
          </div>

          {/* Hover/Focus Tooltip outside scroll container so it is never clipped (WCAG 1.4.13) */}
          {activeTooltip && activeTooltipText && (
            <div
              id={tooltipId}
              role="tooltip"
              data-testid="model-ping-tooltip"
              onMouseEnter={cancelCloseTooltip}
              onMouseLeave={scheduleCloseTooltip}
              style={{
                top: `${activeTooltip.top}px`,
                right: `${activeTooltip.right}px`,
                transform: activeTooltip.placeAbove ? 'translateY(-100%)' : 'none',
              }}
              className="absolute z-[80] max-w-[300px] px-2.5 py-1.5 rounded-lg bg-[#0d0e12] border border-white/20 shadow-xl shadow-black/90 text-[11px] font-mono text-zinc-100 leading-snug break-words"
            >
              {activeTooltipText}
            </div>
          )}
        </div>
      )}
    </div>
  );
};

export default ModelSelector;
