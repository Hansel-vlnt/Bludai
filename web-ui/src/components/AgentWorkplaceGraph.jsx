import React, { useState, useRef, useMemo, useEffect } from 'react';
import TerminalApprovalCard from './TerminalApprovalCard';
import {
  ZoomIn,
  ZoomOut,
  RotateCcw,
  Radio,
  X,
  CheckCircle2,
  XCircle,
  Loader2,
  FileText,
  Cpu,
} from 'lucide-react';
import {
  getToolDisplay,
  shortenModelName,
  stripArtifactPrefix,
} from '../utils/thinkingParser';

const DEFAULT_AGENTS = [
  { id: 'researcher', name: 'Researcher', role: 'search', enabled: true },
  { id: 'codebase_explorer', name: 'CodebaseExplorer', role: 'explore', enabled: true },
  { id: 'coder', name: 'Coder', role: 'code', enabled: true },
  { id: 'code_reviewer', name: 'CodeReviewer', role: 'review', enabled: true },
];

const normalize = (s) => (s || '').toLowerCase().replace(/[^a-z0-9]/g, '');

function getSubagentColors(status) {
  switch (status) {
    case 'running':
      return {
        border: 'border-amber-400/80 bg-[#161824] ring-1 ring-amber-400/35',
        badge: 'border-amber-500/35 bg-amber-500/10 text-amber-300',
        stroke: '#f59e0b',
        label: 'running',
      };
    case 'completed':
      return {
        border: 'border-emerald-500/45 bg-[#12161b]',
        badge: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300',
        stroke: '#10b981',
        label: 'done',
      };
    case 'budget_reached':
      return {
        border: 'border-amber-500/40 bg-[#15161d]',
        badge: 'border-amber-500/30 bg-amber-500/10 text-amber-300',
        stroke: '#d97706',
        label: 'budget limit',
      };
    case 'error':
      return {
        border: 'border-rose-500/50 bg-[#191318]',
        badge: 'border-rose-500/35 bg-rose-500/10 text-rose-300',
        stroke: '#ef4444',
        label: 'error',
      };
    case 'cancelled':
      return {
        border: 'border-zinc-700 bg-[#121319] opacity-80',
        badge: 'border-zinc-600/50 bg-zinc-800/70 text-zinc-400',
        stroke: '#52525b',
        label: 'cancelled',
      };
    default:
      return {
        border: 'border-zinc-800/90 bg-[#121319]',
        badge: 'border-white/10 bg-white/5 text-zinc-300',
        stroke: '#272b38',
        label: status || 'idle',
      };
  }
}

export default function AgentWorkplaceGraph({
  agents = [],
  handleToggleEnabled: _handleToggleEnabled,
  handleEditAgent,
  onSelectAgent,
  isExecuting = false,
  activeAgentId = null,
  activeAgentProgress = null,
  peerDelegation = null,
  liveStatus = '',
  liveTrace = null,
  pendingInterrupt = null,
  onRespondInterrupt = null,
  onSelectArtifact = null,
}) {
  const onSelect = onSelectAgent || handleEditAgent;
  const containerRef = useRef(null);

  const [dimensions, setDimensions] = useState({ width: 900, height: 540 });
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [zoom, setZoom] = useState(1);
  const [isDragging, setIsDragging] = useState(false);
  const dragStartRef = useRef({ x: 0, y: 0 });
  const [inspectedSubagentId, setInspectedSubagentId] = useState(null);
  const [preferRosterView, setPreferRosterView] = useState(false);

  const liveSubagents = useMemo(() => {
    const order = Array.isArray(liveTrace?.subagentOrder) ? liveTrace.subagentOrder : [];
    const map = liveTrace?.subagents || {};
    return order.map((id) => map[id]).filter(Boolean);
  }, [liveTrace]);

  const hasLiveSubagents = liveSubagents.length > 0;
  // During execution with active subagents, always display live parallel subagents.
  // After execution finishes, stay on live subagents until user toggles back to Roster or starts a new chat.
  const showLiveSubagentMode = hasLiveSubagents && (isExecuting || !preferRosterView);

  // Reset roster preference whenever a fresh execution launches live subagents
  useEffect(() => {
    if (isExecuting && hasLiveSubagents) {
      setPreferRosterView(false);
    }
  }, [isExecuting, hasLiveSubagents]);

  // Clear inspector if inspected subagent no longer exists or mode changes
  useEffect(() => {
    if (!showLiveSubagentMode) {
      setInspectedSubagentId(null);
      return;
    }
    if (inspectedSubagentId && !liveTrace?.subagents?.[inspectedSubagentId]) {
      setInspectedSubagentId(null);
    }
  }, [showLiveSubagentMode, inspectedSubagentId, liveTrace]);

  // Close inspector popover on Escape
  useEffect(() => {
    if (!inspectedSubagentId) return;
    const onKeyDown = (e) => {
      if (e.key === 'Escape') {
        setInspectedSubagentId(null);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [inspectedSubagentId]);

  // ResizeObserver for responsive graph sizing
  useEffect(() => {
    if (!containerRef.current) return;
    const observer = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const { width, height } = entry.contentRect;
        if (width > 0 && height > 0) {
          setDimensions({ width, height });
        }
      }
    });
    observer.observe(containerRef.current);
    return () => observer.disconnect();
  }, []);

  // Configured workplace specialists (Roster mode)
  const rosterAgentList = useMemo(() => {
    const list = agents && agents.length > 0 ? agents : DEFAULT_AGENTS;
    const target = normalize(activeAgentId);

    return list.map((a, idx) => {
      const id = a.id || a.name || `agent-${idx}`;
      const rawName = (a.name || id).toLowerCase();
      let role = a.role || a.title || 'specialist';

      if (role.toLowerCase().includes('explorer') || id.includes('explorer')) role = 'explore';
      else if (role.toLowerCase().includes('coder') || role.toLowerCase().includes('developer') || id === 'coder') role = 'code';
      else if (role.toLowerCase().includes('terminal') || id === 'executor') role = 'terminal';
      else if (role.toLowerCase().includes('review') || id.includes('reviewer')) role = 'review';
      else if (role.toLowerCase().includes('research') || id === 'researcher') role = 'search';

      const isTarget =
        Boolean(target) &&
        target !== 'supervisor' &&
        target !== 'tools' &&
        (normalize(id) === target || normalize(a.name) === target || normalize(role) === target);

      return {
        ...a,
        id,
        displayName: rawName.startsWith('*') ? rawName.slice(1).trim() : rawName,
        displayRole: role,
        isActive: isExecuting && isTarget,
        progress: isExecuting && isTarget ? activeAgentProgress ?? 45 : 0,
        enabled: a.enabled !== false,
      };
    });
  }, [agents, activeAgentId, activeAgentProgress, isExecuting]);

  const center = useMemo(() => {
    return {
      x: dimensions.width / 2,
      y: dimensions.height / 2 - (pendingInterrupt ? 65 : 12),
    };
  }, [dimensions, pendingInterrupt]);

  // Compute orbital coordinates for either live subagents or configured roster specialists
  const orbitalNodes = useMemo(() => {
    const items = showLiveSubagentMode ? liveSubagents : rosterAgentList;
    const count = items.length;
    if (count === 0) return [];

    const maxRx = Math.max(85, dimensions.width / 2 - 120);
    const rx = Math.min(Math.max(dimensions.width * 0.34, 120), Math.min(maxRx, 300));

    const maxRy = pendingInterrupt
      ? Math.max(55, Math.min(dimensions.height / 2 - 115, 95))
      : Math.max(65, Math.min(dimensions.height / 2 - 85, 165));
    const ry = Math.min(Math.max(dimensions.height * 0.27, 65), maxRy);

    const canonical2Angles = [-Math.PI, 0];
    const canonical3Angles = [-Math.PI / 2, Math.PI / 6, (5 * Math.PI) / 6];
    const canonical4Angles = [-Math.PI * 0.75, -Math.PI * 0.25, Math.PI * 0.25, Math.PI * 0.75];
    const canonical6Angles = [
      -Math.PI * (2 / 3),
      -Math.PI / 3,
      0,
      Math.PI / 3,
      Math.PI * (2 / 3),
      Math.PI,
    ];

    return items.map((item, i) => {
      let angle;
      if (count === 1) angle = -Math.PI / 2;
      else if (count === 2) angle = canonical2Angles[i];
      else if (count === 3) angle = canonical3Angles[i];
      else if (count === 4) angle = canonical4Angles[i];
      else if (count === 6) angle = canonical6Angles[i];
      else angle = -Math.PI * 0.65 + (i * 2 * Math.PI) / count;

      const x = center.x + rx * Math.cos(angle);
      const y = center.y + ry * Math.sin(angle);

      if (showLiveSubagentMode) {
        const tools = Array.isArray(item.tools) ? item.tools : [];
        const runningTool = [...tools].reverse().find((t) => t.status === 'running');
        const latestTool = runningTool || tools[tools.length - 1] || null;
        return {
          kind: 'subagent',
          id: item.subagent_id,
          subagent: item,
          latestTool,
          isRunning: item.status === 'running',
          enabled: true,
          x,
          y,
          angle,
        };
      }

      return {
        kind: 'roster',
        id: item.id,
        agent: item,
        isRunning: item.isActive,
        enabled: item.enabled,
        x,
        y,
        angle,
      };
    });
  }, [showLiveSubagentMode, liveSubagents, rosterAgentList, center, dimensions, pendingInterrupt]);

  // Peer-to-peer vector (only during real live peerDelegation in roster mode)
  const peerDelegationVector = useMemo(() => {
    if (showLiveSubagentMode || orbitalNodes.length < 2) return null;
    if (!isExecuting || !peerDelegation?.from || !peerDelegation?.to) return null;

    const fromTarget = normalize(peerDelegation.from);
    const toTarget = normalize(peerDelegation.to);
    if (!fromTarget || !toTarget || fromTarget === toTarget) return null;

    const findNode = (t) =>
      orbitalNodes.find(
        (n) =>
          normalize(n.id) === t ||
          normalize(n.agent?.displayName) === t ||
          normalize(n.agent?.displayRole) === t
      );
    const fromNode = findNode(fromTarget);
    const toNode = findNode(toTarget);
    if (!fromNode || !toNode || fromNode.id === toNode.id) return null;

    const midX = (fromNode.x + toNode.x) / 2;
    const midY = (fromNode.y + toNode.y) / 2;
    const vx = toNode.x - fromNode.x;
    const vy = toNode.y - fromNode.y;
    const vLen = Math.hypot(vx, vy) || 1;
    let nx = -vy / vLen;
    let ny = vx / vLen;
    if (nx * (midX - center.x) + ny * (midY - center.y) < -0.001) {
      nx = -nx;
      ny = -ny;
    }
    const arcHeight = Math.max(70, Math.min(130, vLen * 0.28));
    return {
      path: `M ${fromNode.x} ${fromNode.y} Q ${midX + nx * arcHeight} ${midY + ny * arcHeight} ${toNode.x} ${toNode.y}`,
    };
  }, [showLiveSubagentMode, orbitalNodes, isExecuting, peerDelegation, center]);

  const runningSubagentCount = liveSubagents.filter((s) => s.status === 'running').length;
  const inspectedSubagent = inspectedSubagentId ? liveTrace?.subagents?.[inspectedSubagentId] || null : null;

  const tickerMessage = useMemo(() => {
    if (isExecuting) {
      const activeSubWithTool = liveSubagents.find((s) => s.tools?.some((t) => t.status === 'running'));
      if (activeSubWithTool) {
        const runningTool = activeSubWithTool.tools.find((t) => t.status === 'running');
        return `[${activeSubWithTool.role}] ${getToolDisplay(runningTool.name).label} (${runningTool.name}) running...`;
      }
      if (liveTrace?.verifier?.status === 'running') {
        return `[verifier] checking ${liveTrace.verifier.sources_count ?? 0} source(s)...`;
      }
      if (liveStatus) return liveStatus;
      if (runningSubagentCount > 0) {
        return `${runningSubagentCount} parallel ${runningSubagentCount === 1 ? 'subagent' : 'subagents'} executing`;
      }
      return 'lead orchestrator coordinating task...';
    }
    if (showLiveSubagentMode) {
      return `last run: ${liveSubagents.length} ${liveSubagents.length === 1 ? 'subagent' : 'subagents'} (click any node to inspect)`;
    }
    return `${rosterAgentList.filter((s) => s.enabled).length} configured specialists ready`;
  }, [isExecuting, liveSubagents, liveTrace, liveStatus, runningSubagentCount, showLiveSubagentMode, rosterAgentList]);

  // Pan & Zoom Handlers
  const handleMouseDown = (e) => {
    if (e.target.closest('button') || e.target.closest('.interactive-node') || e.target.closest('.subagent-inspector')) return;
    setIsDragging(true);
    dragStartRef.current = { x: e.clientX - pan.x, y: e.clientY - pan.y };
  };

  const handleMouseMove = (e) => {
    if (!isDragging) return;
    setPan({ x: e.clientX - dragStartRef.current.x, y: e.clientY - dragStartRef.current.y });
  };

  const handleMouseUp = () => setIsDragging(false);

  const handleTouchStart = (e) => {
    if (
      e.target.closest('button') ||
      e.target.closest('.interactive-node') ||
      e.target.closest('.interactive-approval') ||
      e.target.closest('.subagent-inspector')
    ) {
      return;
    }
    if (e.touches && e.touches.length === 1) {
      setIsDragging(true);
      dragStartRef.current = { x: e.touches[0].clientX - pan.x, y: e.touches[0].clientY - pan.y };
    }
  };

  const handleTouchMove = (e) => {
    if (!isDragging || !e.touches || e.touches.length !== 1) return;
    setPan({ x: e.touches[0].clientX - dragStartRef.current.x, y: e.touches[0].clientY - dragStartRef.current.y });
  };

  const handleTouchEnd = () => setIsDragging(false);

  const handleWheel = (e) => {
    if (e.target.closest('.interactive-approval') || e.target.closest('.subagent-inspector')) return;
    e.preventDefault();
    const zoomFactor = e.deltaY < 0 ? 1.08 : 0.92;
    setZoom((prev) => Math.min(Math.max(prev * zoomFactor, 0.4), 1.8));
  };

  const resetView = () => {
    setPan({ x: 0, y: 0 });
    setZoom(1);
  };

  const handleApprovalResponse = async (approved, options) => {
    if (pendingInterrupt && onRespondInterrupt) {
      await onRespondInterrupt(approved, options);
    }
  };

  return (
    <div
      ref={containerRef}
      data-testid="agent-workplace-graph"
      onMouseDown={handleMouseDown}
      onMouseMove={handleMouseMove}
      onMouseUp={handleMouseUp}
      onMouseLeave={handleMouseUp}
      onTouchStart={handleTouchStart}
      onTouchMove={handleTouchMove}
      onTouchEnd={handleTouchEnd}
      onWheel={handleWheel}
      className="relative w-full h-full min-h-0 bg-[#0c0d12] overflow-hidden select-none cursor-grab active:cursor-grabbing font-mono rounded-xl border border-white/[0.06]"
    >
      {/* Top HUD Controls Strip (production controls only) */}
      <div className="absolute top-3 left-3 right-3 z-40 flex items-center justify-between gap-2 pointer-events-none">
        <div className="flex items-center gap-2 pointer-events-auto bg-[#14161d]/90 border border-white/10 rounded-lg px-2.5 py-1 text-[11px] backdrop-blur text-zinc-300 shrink-0">
          <span className="flex items-center gap-1.5 text-cyan-400 font-mono">
            <Radio size={12} className={isExecuting ? 'animate-pulse text-amber-400 shrink-0' : 'shrink-0'} aria-hidden="true" />
            <span className="hidden sm:inline">{showLiveSubagentMode ? 'live parallel mesh' : 'fleet constellation'}</span>
            <span className="sm:hidden">mesh</span>
          </span>
          <span className="text-zinc-600">|</span>
          <span className="text-zinc-400 font-mono text-[10px] sm:text-[11px]">
            {showLiveSubagentMode
              ? `${runningSubagentCount} running / ${liveSubagents.length} total`
              : `${rosterAgentList.filter((s) => s.enabled).length} specialists`}
          </span>
        </div>

        <div className="flex items-center gap-1.5 pointer-events-auto shrink-0">
          {/* Toggle between Last Run inspection and Configured Roster when idle after a run */}
          {!isExecuting && hasLiveSubagents && (
            <div className="flex items-center bg-[#14161d]/90 border border-white/10 rounded-lg p-0.5 text-[10px]">
              <button
                type="button"
                onClick={() => setPreferRosterView(false)}
                className={`px-2 py-0.5 rounded transition-colors cursor-pointer ${
                  !preferRosterView ? 'bg-white/10 text-zinc-100' : 'text-zinc-400 hover:text-zinc-200'
                }`}
              >
                Last Run ({liveSubagents.length})
              </button>
              <button
                type="button"
                onClick={() => setPreferRosterView(true)}
                className={`px-2 py-0.5 rounded transition-colors cursor-pointer ${
                  preferRosterView ? 'bg-white/10 text-zinc-100' : 'text-zinc-400 hover:text-zinc-200'
                }`}
              >
                Specialists
              </button>
            </div>
          )}

          {/* Zoom & Reset Controls */}
          <div className="flex items-center gap-0.5 bg-[#14161d]/90 border border-white/10 rounded-lg p-0.5 text-zinc-300">
            <button
              type="button"
              onClick={() => setZoom((prev) => Math.min(prev * 1.15, 1.8))}
              className="p-1 hover:text-white hover:bg-white/5 rounded transition-colors cursor-pointer"
              aria-label="Zoom In"
              title="Zoom In"
            >
              <ZoomIn size={12} />
            </button>
            <button
              type="button"
              onClick={() => setZoom((prev) => Math.max(prev * 0.85, 0.4))}
              className="p-1 hover:text-white hover:bg-white/5 rounded transition-colors cursor-pointer"
              aria-label="Zoom Out"
              title="Zoom Out"
            >
              <ZoomOut size={12} />
            </button>
            <button
              type="button"
              onClick={resetView}
              className="px-1.5 py-0.5 text-[10px] hover:text-white hover:bg-white/5 rounded transition-colors cursor-pointer font-mono"
              aria-label="Reset View"
              title="Reset View"
            >
              <RotateCcw size={11} />
            </button>
          </div>
        </div>
      </div>

      {/* Main Pan/Zoom Canvas Viewport */}
      <div
        className="w-full h-full origin-center transition-transform duration-75"
        style={{
          transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})`,
          transformOrigin: `${center.x}px ${center.y}px`,
        }}
      >
        {/* SVG Vector Connections Layer */}
        <svg className="absolute inset-0 w-full h-full pointer-events-none" style={{ overflow: 'visible' }} aria-hidden="true">
          <defs>
            <filter id="packet-glow-cyan" x="-50%" y="-50%" width="200%" height="200%">
              <feGaussianBlur stdDeviation="2.5" result="blur" />
              <feMerge>
                <feMergeNode in="blur" />
                <feMergeNode in="SourceGraphic" />
              </feMerge>
            </filter>
            <filter id="packet-glow-amber" x="-50%" y="-50%" width="200%" height="200%">
              <feGaussianBlur stdDeviation="2.5" result="blur" />
              <feMerge>
                <feMergeNode in="blur" />
                <feMergeNode in="SourceGraphic" />
              </feMerge>
            </filter>
            <marker id="p2p-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
              <path d="M 0 1.5 L 8 5 L 0 8.5 z" fill="#f59e0b" />
            </marker>
          </defs>

          {peerDelegationVector && (
            <g className="peer-vector">
              <path
                d={peerDelegationVector.path}
                fill="none"
                stroke="#eab308"
                strokeWidth="2"
                strokeDasharray="4 4"
                opacity="0.95"
                markerEnd="url(#p2p-arrow)"
              />
              <circle r="3.5" fill="#f59e0b" filter="url(#packet-glow-amber)">
                <animateMotion dur="2.2s" repeatCount="indefinite" path={peerDelegationVector.path} />
              </circle>
            </g>
          )}

          {/* Orchestrator to Orbital Nodes Constellation Vectors */}
          {orbitalNodes.map((node) => {
            const pathOut = `M ${center.x} ${center.y} L ${node.x} ${node.y}`;
            const pathIn = `M ${node.x} ${node.y} L ${center.x} ${center.y}`;
            const isSub = node.kind === 'subagent';
            const colors = isSub ? getSubagentColors(node.subagent.status) : null;
            const hasDataFlow = isExecuting && node.isRunning && node.enabled;

            const strokeColor = isSub
              ? colors.stroke
              : node.isRunning
                ? '#eab308'
                : node.enabled
                  ? '#272b38'
                  : '#181b24';

            return (
              <g key={node.id} className="constellation-edge">
                <path
                  d={pathOut}
                  fill="none"
                  stroke={strokeColor}
                  strokeWidth={node.isRunning ? '2' : '1.5'}
                  strokeDasharray={node.isRunning ? '4 4' : '3 5'}
                  opacity={node.isRunning ? '1' : isSub ? '0.8' : '0.6'}
                  className="transition-all duration-300"
                />

                {hasDataFlow && (
                  <>
                    <circle r="3.5" fill="#fb923c" filter="url(#packet-glow-amber)">
                      <animateMotion dur="1.6s" repeatCount="indefinite" path={pathOut} />
                    </circle>
                    <circle r="2.5" fill="#38bdf8" filter="url(#packet-glow-cyan)" opacity="0.85">
                      <animateMotion dur="2.0s" begin="0.5s" repeatCount="indefinite" path={pathIn} />
                    </circle>
                  </>
                )}

                <circle
                  cx={center.x + 38 * Math.cos(node.angle)}
                  cy={center.y + 24 * Math.sin(node.angle)}
                  r="2"
                  fill={node.isRunning ? '#fb923c' : node.enabled ? '#475569' : '#1e293b'}
                />
              </g>
            );
          })}
        </svg>

        {/* HTML Layer: Center Lead Orchestrator Node */}
        <div
          className="absolute transform -translate-x-1/2 -translate-y-1/2 z-30 select-none"
          style={{ left: `${center.x}px`, top: `${center.y}px` }}
        >
          <div
            className={`bg-[#121319] border ${
              isExecuting
                ? 'border-cyan-400 bg-[#141824] shadow-cyan-500/20 ring-1 ring-cyan-400/40'
                : 'border-zinc-700/70'
            } rounded-xl px-4 py-2.5 shadow-2xl shadow-black/90 flex flex-col items-center gap-0.5 min-w-[175px] text-center transition-all cursor-default`}
          >
            <div className="flex items-center gap-1.5 text-xs font-semibold tracking-wide">
              <span className="text-cyan-400 font-bold text-xs leading-none" aria-hidden="true">◆</span>
              <span className="text-zinc-100 tracking-wide text-xs font-mono">Lead Orchestrator</span>
            </div>

            <div className="text-[11px] text-cyan-400 font-mono font-medium">
              {showLiveSubagentMode
                ? `${liveSubagents.length} parallel ${liveSubagents.length === 1 ? 'lane' : 'lanes'}`
                : `${rosterAgentList.length} specialists`}
            </div>

            <div className="flex items-center gap-1.5 mt-0.5 text-[10px]">
              {isExecuting ? (
                <>
                  <span className="w-1.5 h-1.5 rounded-full bg-cyan-400 animate-pulse" aria-hidden="true" />
                  <span className="tracking-tight text-cyan-300 font-mono">
                    {runningSubagentCount > 0
                      ? `${runningSubagentCount} active`
                      : liveTrace?.verifier?.status === 'running'
                        ? 'verifying citations'
                        : 'coordinating'}
                  </span>
                </>
              ) : (
                <>
                  <span className="w-1.5 h-1.5 rounded-full bg-emerald-400" aria-hidden="true" />
                  <span className="tracking-tight text-zinc-400 font-mono">standby</span>
                </>
              )}
            </div>
          </div>
        </div>

        {/* HTML Layer: Orbital Nodes (Live Parallel Subagents OR Configured Specialists) */}
        {orbitalNodes.map((node) => {
          if (node.kind === 'subagent') {
            const sub = node.subagent;
            const colors = getSubagentColors(sub.status);
            const isSelected = inspectedSubagentId === sub.subagent_id;
            const latestToolDisplay = node.latestTool ? getToolDisplay(node.latestTool.name) : null;

            return (
              <button
                key={sub.subagent_id}
                type="button"
                data-testid={`graph-subagent-node-${sub.subagent_id}`}
                onClick={() =>
                  setInspectedSubagentId((prev) => (prev === sub.subagent_id ? null : sub.subagent_id))
                }
                className="interactive-node absolute transform -translate-x-1/2 -translate-y-1/2 z-30 select-none cursor-pointer group text-left focus-visible:outline-2 focus-visible:outline-cyan-400 rounded-lg"
                style={{ left: `${node.x}px`, top: `${node.y}px` }}
                title={`Inspect ${sub.role}: ${sub.objective || sub.subagent_id}`}
              >
                <div
                  className={`border ${colors.border} ${
                    isSelected ? 'ring-2 ring-cyan-400/70' : ''
                  } rounded-lg px-3 py-2.5 w-[205px] shadow-xl shadow-black/80 transition-all flex flex-col gap-1.5`}
                >
                  {/* Top Row: Role + Status */}
                  <div className="flex items-center justify-between gap-2 min-w-0">
                    <span className="text-xs font-semibold text-zinc-100 truncate">{sub.role}</span>
                    <span
                      className={`inline-flex items-center gap-1 text-[10px] px-1.5 py-0.5 rounded border shrink-0 ${colors.badge}`}
                    >
                      {sub.status === 'running' && (
                        <span className="w-1.5 h-1.5 rounded-full bg-amber-400 animate-pulse" aria-hidden="true" />
                      )}
                      <span>{colors.label}</span>
                    </span>
                  </div>

                  {/* Truncated Objective */}
                  {sub.objective && (
                    <p className="text-[10px] text-zinc-400 truncate leading-snug">{sub.objective}</p>
                  )}

                  {/* Footer: Latest Tool + Tool Budget */}
                  <div className="flex items-center justify-between gap-2 pt-1 border-t border-white/[0.06] text-[10px]">
                    <span className="text-zinc-300 truncate">
                      {latestToolDisplay ? latestToolDisplay.label : shortenModelName(sub.model) || 'reasoning'}
                    </span>
                    <span className="text-zinc-400 tabular-nums shrink-0">
                      {sub.toolsUsed ?? sub.tools?.length ?? 0}/{sub.budget ?? 8}
                    </span>
                  </div>
                </div>
              </button>
            );
          }

          const agent = node.agent;
          return (
            <button
              key={agent.id}
              type="button"
              onClick={() => onSelect?.(agent)}
              className="interactive-node absolute transform -translate-x-1/2 -translate-y-1/2 z-30 select-none cursor-pointer group text-left focus-visible:outline-2 focus-visible:outline-cyan-400 rounded-md"
              style={{ left: `${node.x}px`, top: `${node.y}px` }}
              title={`Configure specialist: ${agent.displayName}`}
            >
              <div className="flex items-center gap-1.5 text-xs font-mono font-medium mb-1 px-1">
                <span className={`font-bold text-sm leading-none ${agent.isActive ? 'text-amber-400 animate-pulse' : 'text-[#ea7a52]'}`} aria-hidden="true">
                  *
                </span>
                <span
                  className={`tracking-tight lowercase font-mono transition-colors ${
                    agent.isActive ? 'text-amber-200 font-semibold' : 'text-zinc-200 group-hover:text-white'
                  }`}
                >
                  {agent.displayName}
                </span>
              </div>

              <div
                className={`bg-[#121319] border ${
                  agent.isActive
                    ? 'border-amber-400 bg-[#161824] shadow-amber-500/20 shadow-xl ring-1 ring-amber-400/40'
                    : agent.enabled
                      ? 'border-zinc-800/90 group-hover:border-zinc-600 group-hover:bg-[#151720]'
                      : 'border-zinc-800/40 opacity-50'
                } rounded-md px-3 py-2 min-w-[145px] max-w-[175px] shadow-lg shadow-black/80 transition-all flex items-center justify-between gap-3`}
              >
                <span className={`text-xs font-mono ${agent.isActive ? 'text-amber-200 font-semibold' : 'text-zinc-300'}`}>
                  {agent.displayRole}
                </span>

                <div className="flex items-center text-xs font-mono shrink-0">
                  {agent.isActive ? (
                    <span className="text-amber-400 flex items-center gap-1 text-[11px] font-bold">
                      <span>{agent.progress}%</span>
                    </span>
                  ) : (
                    <span className="text-zinc-500 text-[10px]">
                      {agent.enabled ? 'idle' : 'disabled'}
                    </span>
                  )}
                </div>
              </div>
            </button>
          );
        })}
      </div>

      {/* Inline Subagent Inspection Popover */}
      {inspectedSubagent && (
        <aside
          data-testid="subagent-inspector-popover"
          aria-label={`Inspect ${inspectedSubagent.role}`}
          className="subagent-inspector absolute top-14 right-3 bottom-12 w-[320px] max-w-[92%] z-50 bg-[#14161d]/95 border border-white/[0.12] rounded-xl shadow-2xl shadow-black/80 backdrop-blur-md flex flex-col overflow-hidden font-sans select-text"
        >
          <div className="px-3.5 py-2.5 border-b border-white/[0.08] flex items-center justify-between gap-2 bg-[#181b24]">
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <span className="text-xs font-semibold text-zinc-100 truncate">{inspectedSubagent.role}</span>
                <span
                  className={`text-[10px] font-mono px-1.5 py-0.5 rounded border ${getSubagentColors(inspectedSubagent.status).badge}`}
                >
                  {inspectedSubagent.status}
                </span>
              </div>
              {inspectedSubagent.model && (
                <div className="text-[10px] font-mono text-zinc-400 truncate mt-0.5">
                  {shortenModelName(inspectedSubagent.model)}
                </div>
              )}
            </div>
            <button
              type="button"
              onClick={() => setInspectedSubagentId(null)}
              aria-label="Close subagent inspector"
              className="p-1 text-zinc-400 hover:text-zinc-100 hover:bg-white/10 rounded-md cursor-pointer shrink-0"
            >
              <X size={14} />
            </button>
          </div>

          <div className="flex-1 overflow-y-auto p-3.5 space-y-3 text-xs custom-scrollbar">
            {/* Objective */}
            {inspectedSubagent.objective && (
              <div className="space-y-1">
                <div className="text-[10px] font-mono uppercase tracking-wider text-zinc-500">Objective</div>
                <p className="text-zinc-300 leading-relaxed">{inspectedSubagent.objective}</p>
              </div>
            )}

            {/* Metrics */}
            <div className="grid grid-cols-2 gap-2">
              <div className="rounded-lg bg-[#0d0e12] border border-white/[0.07] px-2.5 py-2">
                <div className="text-[10px] font-mono text-zinc-500">Tool Budget</div>
                <div className="text-xs font-mono text-zinc-200 mt-0.5">
                  {inspectedSubagent.toolsUsed ?? inspectedSubagent.tools?.length ?? 0} / {inspectedSubagent.budget ?? 8}
                </div>
              </div>
              <div className="rounded-lg bg-[#0d0e12] border border-white/[0.07] px-2.5 py-2">
                <div className="text-[10px] font-mono text-zinc-500 flex items-center gap-1">
                  <Cpu size={10} aria-hidden="true" /> Tokens
                </div>
                <div className="text-xs font-mono text-zinc-200 mt-0.5">
                  {(
                    inspectedSubagent.tokens?.total ||
                    (inspectedSubagent.tokens?.input || 0) + (inspectedSubagent.tokens?.output || 0)
                  ).toLocaleString()}
                </div>
              </div>
            </div>

            {/* Streamed Thoughts */}
            {Array.isArray(inspectedSubagent.thoughts) && inspectedSubagent.thoughts.filter(Boolean).length > 0 && (
              <div className="space-y-1">
                <div className="text-[10px] font-mono uppercase tracking-wider text-zinc-500">Reasoning</div>
                <div className="rounded-lg bg-[#0d0e12] border border-white/[0.07] p-2.5 text-[11px] text-zinc-300 whitespace-pre-wrap max-h-36 overflow-y-auto custom-scrollbar">
                  {inspectedSubagent.thoughts.join('')}
                </div>
              </div>
            )}

            {/* Tools */}
            <div className="space-y-1.5">
              <div className="text-[10px] font-mono uppercase tracking-wider text-zinc-500">
                Tool Invocations ({inspectedSubagent.tools?.length || 0})
              </div>
              {inspectedSubagent.tools?.length > 0 ? (
                <div className="space-y-1">
                  {inspectedSubagent.tools.map((t, idx) => {
                    const disp = getToolDisplay(t.name);
                    return (
                      <div
                        key={t.id || idx}
                        className="rounded-md bg-[#0d0e12] border border-white/[0.07] px-2.5 py-1.5 space-y-1"
                      >
                        <div className="flex items-center justify-between gap-2 text-[11px]">
                          <span className="font-medium text-zinc-200 truncate">{disp.label}</span>
                          <span className="flex items-center gap-1 font-mono text-[10px] shrink-0">
                            {t.status === 'running' ? (
                              <Loader2 size={10} className="animate-spin text-amber-400" aria-hidden="true" />
                            ) : t.status === 'error' ? (
                              <XCircle size={10} className="text-rose-400" aria-hidden="true" />
                            ) : (
                              <CheckCircle2 size={10} className="text-emerald-400" aria-hidden="true" />
                            )}
                            <span
                              className={
                                t.status === 'running'
                                  ? 'text-amber-300'
                                  : t.status === 'error'
                                    ? 'text-rose-300'
                                    : 'text-emerald-300'
                              }
                            >
                              {t.status}
                            </span>
                          </span>
                        </div>
                        {t.preview && (
                          <div className="text-[10px] font-mono text-zinc-400 line-clamp-2 break-words">{t.preview}</div>
                        )}
                      </div>
                    );
                  })}
                </div>
              ) : (
                <p className="text-[11px] text-zinc-500">No tool calls recorded yet.</p>
              )}
            </div>

            {/* Artifacts */}
            {Array.isArray(inspectedSubagent.artifacts) && inspectedSubagent.artifacts.length > 0 && (
              <div className="space-y-1.5">
                <div className="text-[10px] font-mono uppercase tracking-wider text-zinc-500">Artifacts</div>
                <div className="flex flex-wrap gap-1.5">
                  {inspectedSubagent.artifacts.map((art, aIdx) => {
                    const clean = stripArtifactPrefix(art);
                    return onSelectArtifact ? (
                      <button
                        key={`${clean}-${aIdx}`}
                        type="button"
                        onClick={() => onSelectArtifact(clean)}
                        className="inline-flex items-center gap-1 px-2 py-1 rounded-md bg-teal-500/10 border border-teal-500/25 text-teal-300 hover:bg-teal-500/20 text-[11px] font-mono cursor-pointer"
                      >
                        <FileText size={11} aria-hidden="true" />
                        <span>{clean}</span>
                      </button>
                    ) : (
                      <span
                        key={`${clean}-${aIdx}`}
                        className="inline-flex items-center gap-1 px-2 py-1 rounded-md bg-teal-500/10 border border-teal-500/25 text-teal-300 text-[11px] font-mono"
                      >
                        <FileText size={11} aria-hidden="true" />
                        <span>{clean}</span>
                      </span>
                    );
                  })}
                </div>
              </div>
            )}
          </div>
        </aside>
      )}

      {/* Bottom Ticker */}
      {!pendingInterrupt && (
        <div className="absolute bottom-2.5 left-4 right-4 z-20 flex items-center justify-between text-[10px] text-zinc-400 pointer-events-none font-mono gap-3 bg-[#0d0e14]/90 border border-white/[0.08] rounded-md px-3 py-1.5 backdrop-blur-sm">
          <div className="flex items-center gap-2 min-w-0 truncate">
            <span className={`font-bold shrink-0 ${isExecuting ? 'text-amber-400 animate-pulse' : 'text-cyan-400/90'}`}>
              {isExecuting ? 'exec://parallel' : 'fleet://mesh'}
            </span>
            <span className="text-zinc-600 shrink-0">&bull;</span>
            <span className="text-zinc-300 truncate">{tickerMessage}</span>
          </div>
          <div className="text-zinc-400 hidden sm:flex items-center gap-1.5 shrink-0">
            <span
              className={`w-1.5 h-1.5 rounded-full ${isExecuting ? 'bg-amber-400 animate-pulse' : 'bg-emerald-500/80'}`}
              aria-hidden="true"
            />
            <span>{isExecuting ? 'live execution' : 'fleet online'}</span>
          </div>
        </div>
      )}

      {/* Inline Real Permission & Approval Card */}
      {pendingInterrupt && (
        <div className="interactive-approval absolute bottom-2.5 left-1/2 -translate-x-1/2 w-[94%] max-w-[740px] z-50 animate-in fade-in slide-in-from-bottom-2 duration-200">
          <TerminalApprovalCard interruptData={pendingInterrupt} onRespond={handleApprovalResponse} />
        </div>
      )}
    </div>
  );
}
