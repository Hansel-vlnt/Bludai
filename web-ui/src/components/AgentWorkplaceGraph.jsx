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
  ShieldCheck,
  GitBranch,
} from 'lucide-react';
import {
  getToolDisplay,
  shortenModelName,
  stripArtifactPrefix,
} from '../utils/thinkingParser';

const DEFAULT_FALLBACK_AGENTS = [
  {
    id: 'lead_orchestrator',
    name: 'LeadAgent',
    title: 'Lead Orchestrator',
    execution_mode: 'supervisor',
    enabled: true,
    capabilities: {
      allowed_tools: ['read_artifact', 'list_artifacts'],
      allowed_subagents: ['researcher', 'codebase_explorer', 'coder', 'code_reviewer'],
    },
  },
  { id: 'researcher', name: 'Researcher', title: 'Web Research', execution_mode: 'worker', enabled: true, capabilities: { allowed_tools: ['web_search', 'web_fetch'], allowed_subagents: [] } },
  { id: 'codebase_explorer', name: 'CodebaseExplorer', title: 'Codebase Analysis', execution_mode: 'worker', enabled: true, capabilities: { allowed_tools: ['list_dir', 'grep_search', 'read_file'], allowed_subagents: [] } },
  { id: 'coder', name: 'Coder', title: 'Implementation', execution_mode: 'worker', enabled: true, capabilities: { allowed_tools: ['read_file', 'replace_content', 'run_terminal_command'], allowed_subagents: [] } },
  { id: 'code_reviewer', name: 'CodeReviewer', title: 'Code Review', execution_mode: 'worker', enabled: true, capabilities: { allowed_tools: ['grep_search', 'read_file'], allowed_subagents: [] } },
  { id: 'citation_verifier', name: 'Verifier', title: 'Citation Verifier', execution_mode: 'post_processor', enabled: true, capabilities: { allowed_tools: [], allowed_subagents: [] } },
];

const normalize = (s) => (s || '').toLowerCase().replace(/[^a-z0-9]/g, '');

function getAgentMode(agent) {
  if (agent?.execution_mode) return agent.execution_mode;
  const id = String(agent?.id || '').toLowerCase();
  if (id === 'lead_orchestrator' || id === 'supervisor') return 'supervisor';
  if (id === 'citation_verifier' || id === 'verifier') return 'post_processor';
  return 'worker';
}

function getAgentSubagents(agent) {
  if (Array.isArray(agent?.capabilities?.allowed_subagents)) {
    return agent.capabilities.allowed_subagents;
  }
  if (Array.isArray(agent?.allowed_subagents)) {
    return agent.allowed_subagents;
  }
  return [];
}

function getAgentTools(agent) {
  if (Array.isArray(agent?.capabilities?.allowed_tools)) {
    return agent.capabilities.allowed_tools;
  }
  if (Array.isArray(agent?.tools)) {
    return agent.tools;
  }
  return [];
}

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
        badge: 'border-zinc-600/50 bg-zinc-800/70 text-zinc-300',
        stroke: '#52525b',
        label: 'cancelled',
      };
    default:
      return {
        border: 'border-zinc-800/90 bg-[#121319]',
        badge: 'border-white/10 bg-white/5 text-zinc-300',
        stroke: '#334155',
        label: status || 'idle',
      };
  }
}

function getModeStyle(mode) {
  if (mode === 'supervisor') {
    return {
      label: 'supervisor',
      badge: 'border-cyan-500/35 bg-cyan-500/10 text-cyan-300',
      border: 'border-cyan-500/35',
      stroke: '#22d3ee',
    };
  }
  if (mode === 'post_processor') {
    return {
      label: 'post-processor',
      badge: 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300',
      border: 'border-emerald-500/35',
      stroke: '#10b981',
    };
  }
  return {
    label: 'worker',
    badge: 'border-white/15 bg-white/[0.05] text-zinc-300',
    border: 'border-zinc-700/80',
    stroke: '#475569',
  };
}

const HIERARCHY_CARD_WIDTH = 216;
const HIERARCHY_CARD_HEIGHT = 82;
const HIERARCHY_MIN_GAP = 32;
const HIERARCHY_MIN_SPACING = HIERARCHY_CARD_WIDTH + HIERARCHY_MIN_GAP; // 248px (>= cardWidth + 24px)
const HIERARCHY_ROW_GAP = 144;

const LIVE_CARD_WIDTH = 256;
const LIVE_CARD_HEIGHT = 104;
const LIVE_MIN_GAP = 32;
const LIVE_MIN_SPACING = LIVE_CARD_WIDTH + LIVE_MIN_GAP; // 288px (>= cardWidth + 24px)
const LEAD_LIVE_WIDTH = 296;
const LEAD_LIVE_HEIGHT = 108;
const LIVE_ROW_GAP = 176;

/**
 * Compute deterministic hierarchical node coordinates & directed edges from
 * `capabilities.allowed_subagents` and `execution_mode`:
 *   Tier 0: Lead Orchestrator (root supervisor) + Post-Processors to the right of Tier 0
 *   Tier 1..K: Delegated Sub-Supervisors and Workers (BFS/longest-path with cycle guard)
 *   Unassigned workers appear cleanly on the bottom tier without false delegation arrows.
 * Enforces `spacing >= cardWidth + 24px` and computes an auto-fit zoom scale so 5+ workers never overlap or clip.
 */
function buildHierarchicalTopology(rawAgents, dimensions, pendingInterrupt, activeAgentId, activeAgentProgress, isExecuting) {
  const sourceList = rawAgents && rawAgents.length > 0 ? rawAgents : DEFAULT_FALLBACK_AGENTS;
  const target = normalize(activeAgentId);

  const normalized = sourceList.map((a, idx) => {
    const id = a.id || a.name || `agent_${idx}`;
    const mode = getAgentMode(a);
    const subagents = getAgentSubagents(a);
    const tools = getAgentTools(a);
    const name = a.name || id;
    const isTarget =
      Boolean(target) &&
      target !== 'tools' &&
      (normalize(id) === target ||
        normalize(name) === target ||
        (mode === 'supervisor' && id === 'lead_orchestrator' && target === 'supervisor') ||
        (mode === 'post_processor' && target === 'verifier'));

    return {
      raw: a,
      id,
      name,
      title: a.title || a.role || mode,
      mode,
      enabled: a.enabled !== false,
      subagents,
      tools,
      isVirtual: false,
      isActive: isExecuting && isTarget,
      progress: isExecuting && isTarget ? activeAgentProgress ?? 45 : 0,
    };
  });

  const byId = new Map(normalized.map((n) => [n.id, n]));
  const postProcessors = normalized.filter((n) => n.mode === 'post_processor');
  const graphCandidates = normalized.filter((n) => n.mode !== 'post_processor');

  // Identify incoming edges among non-post-processor nodes
  const incomingCount = new Map(graphCandidates.map((n) => [n.id, 0]));
  for (const node of graphCandidates) {
    for (const childId of node.subagents) {
      if (byId.has(childId) && incomingCount.has(childId)) {
        incomingCount.set(childId, (incomingCount.get(childId) || 0) + 1);
      }
    }
  }

  let rootNode =
    graphCandidates.find((n) => n.id === 'lead_orchestrator') ||
    graphCandidates.find((n) => n.mode === 'supervisor' && (incomingCount.get(n.id) || 0) === 0) ||
    graphCandidates.find((n) => n.mode === 'supervisor') ||
    null;

  // Backwards-compatible virtual root when older mocks return workers only
  if (!rootNode) {
    rootNode = {
      raw: null,
      id: '__virtual_lead__',
      name: 'Lead Orchestrator',
      title: 'Root Supervisor',
      mode: 'supervisor',
      enabled: true,
      subagents: graphCandidates.map((n) => n.id),
      tools: [],
      isVirtual: true,
      isActive: isExecuting && (!target || target === 'supervisor'),
      progress: 0,
    };
  }

  // Assign topological depth via bounded DFS with cycle guard
  const depthMap = new Map();
  depthMap.set(rootNode.id, 0);

  const assignDepth = (parentId, depth, ancestry) => {
    const parent = parentId === rootNode.id ? rootNode : byId.get(parentId);
    if (!parent) return;
    for (const childId of parent.subagents) {
      const child = byId.get(childId);
      if (!child || child.mode === 'post_processor') continue;
      if (ancestry.has(childId)) continue; // Cycle safety
      const nextDepth = depth + 1;
      if (!depthMap.has(childId) || nextDepth > depthMap.get(childId)) {
        depthMap.set(childId, nextDepth);
      }
      const nextAncestry = new Set(ancestry);
      nextAncestry.add(childId);
      assignDepth(childId, nextDepth, nextAncestry);
    }
  };
  assignDepth(rootNode.id, 0, new Set([rootNode.id]));

  // Place any unreachable nodes cleanly (unassigned workers/supervisors)
  const maxReachableDepth = Math.max(1, ...Array.from(depthMap.values()));
  const unassignedIds = new Set();
  for (const node of graphCandidates) {
    if (!depthMap.has(node.id)) {
      unassignedIds.add(node.id);
      depthMap.set(node.id, node.mode === 'supervisor' ? 1 : maxReachableDepth);
    }
  }

  // Group nodes by tier
  const allHierarchyNodes = rootNode.isVirtual ? [rootNode, ...graphCandidates] : [...graphCandidates];
  const tiers = new Map();
  for (const node of allHierarchyNodes) {
    const d = depthMap.get(node.id) ?? 1;
    if (!tiers.has(d)) tiers.set(d, []);
    tiers.get(d).push({ ...node, depth: d, unassigned: unassignedIds.has(node.id) });
  }

  const sortedDepths = Array.from(tiers.keys()).sort((a, b) => a - b);
  const usableTop = 58;
  const usableBottom = dimensions.height - (pendingInterrupt ? 176 : 56);
  const usableHeight = Math.max(200, usableBottom - usableTop);
  const usableWidth = Math.max(260, dimensions.width - 28);

  // Lay out in virtual coordinates centered around x = 0 first
  const virtualNodes = [];
  const virtualById = new Map();

  sortedDepths.forEach((depthKey, rowIdx) => {
    const rowNodes = tiers.get(depthKey);
    const y = rowIdx * HIERARCHY_ROW_GAP;
    const count = rowNodes.length;
    const spacing =
      count > 1
        ? Math.max(HIERARCHY_MIN_SPACING, Math.min(272, (usableWidth - 36) / count))
        : 0;
    const rowWidth = spacing * (count - 1);
    const firstX = -rowWidth / 2;

    rowNodes.forEach((node, idx) => {
      const x = count === 1 ? 0 : firstX + idx * spacing;
      const placed = { ...node, x, y };
      virtualNodes.push(placed);
      virtualById.set(node.id, placed);
    });
  });

  // Place post-processors (e.g., Verifier) on Tier 0 cleanly to the right of root/Tier-0 nodes
  // so the dashed LeadAgent -> Verifier edge stays strictly in Tier-0 whitespace above all workers.
  const rootVirtual = virtualById.get(rootNode.id);
  const tier0Nodes = virtualNodes.filter((n) => n.depth === 0);
  const tier0MaxRight = tier0Nodes.reduce(
    (maxR, n) => Math.max(maxR, n.x + HIERARCHY_CARD_WIDTH / 2),
    HIERARCHY_CARD_WIDTH / 2
  );
  const postBaseY = rootVirtual ? rootVirtual.y : 0;

  postProcessors.forEach((pp, idx) => {
    const x =
      tier0MaxRight +
      72 +
      HIERARCHY_CARD_WIDTH / 2 +
      idx * HIERARCHY_MIN_SPACING;
    const placed = { ...pp, depth: 0, unassigned: false, x, y: postBaseY };
    virtualNodes.push(placed);
    virtualById.set(pp.id, placed);
  });

  // Compute exact content bounding box in virtual coordinates
  const halfW = HIERARCHY_CARD_WIDTH / 2;
  const halfH = HIERARCHY_CARD_HEIGHT / 2;
  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  for (const n of virtualNodes) {
    minX = Math.min(minX, n.x - halfW);
    maxX = Math.max(maxX, n.x + halfW);
    minY = Math.min(minY, n.y - halfH);
    maxY = Math.max(maxY, n.y + halfH);
  }
  if (!Number.isFinite(minX)) {
    minX = -halfW;
    maxX = halfW;
    minY = -halfH;
    maxY = halfH;
  }

  // Reserve extra headroom when a verification edge needs to arc over intervening Tier-0 nodes
  const hasTier0Intervening = postProcessors.length > 1 || tier0Nodes.length > 1;
  const topArcPad = hasTier0Intervening ? 36 : 0;
  const padX = 24;
  const padY = 18;
  const contentWidth = Math.max(HIERARCHY_CARD_WIDTH + padX * 2, maxX - minX + padX * 2);
  const contentHeight = Math.max(HIERARCHY_CARD_HEIGHT + padY * 2, maxY - (minY - topArcPad) + padY * 2);

  const originX = dimensions.width / 2;
  const originY = usableTop + usableHeight / 2;
  const boundsCenterX = (minX + maxX) / 2;
  const boundsCenterY = (minY - topArcPad + maxY) / 2;

  // Translate virtual coordinates into viewport space centered at (originX, originY)
  const positionedNodes = virtualNodes.map((n) => ({
    ...n,
    x: originX + (n.x - boundsCenterX),
    y: originY + (n.y - boundsCenterY),
  }));
  const positionById = new Map(positionedNodes.map((n) => [n.id, n]));
  const rootPlaced = positionById.get(rootNode.id);

  // Auto-fit zoom so 5+ workers never clip on either side while preserving card spacing
  const fitZoom = Math.max(0.45, Math.min(1, usableWidth / contentWidth, usableHeight / contentHeight));
  const maxRightX = positionedNodes.reduce((acc, n) => Math.max(acc, n.x + halfW), originX + halfW);

  // Build directed SVG delegation edges + post-processor verification edges
  const edges = [];
  for (const node of positionedNodes) {
    if (node.mode === 'post_processor') continue;
    for (const childId of node.subagents) {
      const child = positionById.get(childId);
      if (!child || child.id === node.id) continue;
      edges.push({
        id: `${node.id}->${child.id}`,
        kind: 'delegation',
        from: node,
        to: child,
        active: Boolean(isExecuting && (child.isActive || node.isActive)),
        enabled: node.enabled && child.enabled,
      });
    }
  }

  if (rootPlaced) {
    for (const pp of postProcessors) {
      const targetPp = positionById.get(pp.id);
      if (!targetPp) continue;
      const hasIntervening = positionedNodes.some(
        (n) =>
          n.id !== rootPlaced.id &&
          n.id !== targetPp.id &&
          Math.abs(n.y - rootPlaced.y) < HIERARCHY_CARD_HEIGHT &&
          n.x > Math.min(rootPlaced.x, targetPp.x) &&
          n.x < Math.max(rootPlaced.x, targetPp.x)
      );
      edges.push({
        id: `${rootPlaced.id}=>${targetPp.id}`,
        kind: 'verification',
        from: rootPlaced,
        to: targetPp,
        hasIntervening,
        active: Boolean(isExecuting && targetPp.isActive),
        enabled: rootPlaced.enabled && targetPp.enabled,
      });
    }
  }

  return {
    rootNode: rootPlaced,
    nodes: positionedNodes,
    edges,
    fitZoom,
    originX,
    originY,
    maxRightX,
    contentWidth,
    contentHeight,
  };
}

function buildEdgePath(edge, maxRightX) {
  const { from, to, kind, hasIntervening } = edge;
  const halfW = HIERARCHY_CARD_WIDTH / 2;
  const halfH = HIERARCHY_CARD_HEIGHT / 2;

  if (kind === 'verification') {
    // Same-tier (Tier 0) horizontal route strictly above all worker tiers
    if (Math.abs(from.y - to.y) < 4) {
      if (hasIntervening) {
        const startX = from.x;
        const startY = from.y - halfH;
        const endX = to.x;
        const endY = to.y - halfH;
        const midX = (startX + endX) / 2;
        const arcY = startY - 46;
        return `M ${startX} ${startY} Q ${midX} ${arcY} ${endX} ${endY}`;
      }
      const startX = from.x + halfW;
      const startY = from.y;
      const endX = to.x - halfW;
      const endY = to.y;
      return `M ${startX} ${startY} L ${endX} ${endY}`;
    }
    // Cross-tier fallback: route around the right outer gutter so the line never crosses behind worker cards
    const startX = from.x + halfW;
    const startY = from.y;
    const endX = to.x + halfW;
    const endY = to.y;
    const gutterX = Math.max(maxRightX, Math.max(startX, endX)) + 36;
    return `M ${startX} ${startY} C ${gutterX} ${startY}, ${gutterX} ${endY}, ${endX} ${endY}`;
  }

  const startX = from.x;
  const startY = from.y + halfH;
  const endX = to.x;
  const endY = to.y - halfH;
  const midY = (startY + endY) / 2;
  return `M ${startX} ${startY} C ${startX} ${midY}, ${endX} ${midY}, ${endX} ${endY}`;
}

/**
 * Compute top-down live parallel execution layout:
 *   Tier 0 (top): Lead Orchestrator
 *   Tier 1 (bottom): Parallel Subagent lanes with spacing >= cardWidth + 24px + auto-fit zoom
 */
function buildLiveTopDownLayout(liveSubagents, dimensions, pendingInterrupt) {
  const usableTop = 58;
  const usableBottom = dimensions.height - (pendingInterrupt ? 176 : 56);
  const usableHeight = Math.max(220, usableBottom - usableTop);
  const usableWidth = Math.max(260, dimensions.width - 28);
  const originX = dimensions.width / 2;
  const originY = usableTop + usableHeight / 2;

  const count = liveSubagents.length;
  const spacing =
    count > 1
      ? Math.max(LIVE_MIN_SPACING, Math.min(312, (usableWidth - 36) / count))
      : 0;
  const rowWidth = spacing * (count - 1);
  const firstX = -rowWidth / 2;

  const leadVirtual = { x: 0, y: 0 };
  const subVirtuals = liveSubagents.map((item, i) => {
    const tools = Array.isArray(item.tools) ? item.tools : [];
    const runningTool = [...tools].reverse().find((t) => t.status === 'running');
    const latestTool = runningTool || tools[tools.length - 1] || null;
    return {
      id: item.subagent_id,
      subagent: item,
      latestTool,
      isRunning: item.status === 'running',
      x: count === 1 ? 0 : firstX + i * spacing,
      y: LIVE_ROW_GAP,
    };
  });

  const minX = Math.min(
    leadVirtual.x - LEAD_LIVE_WIDTH / 2,
    ...subVirtuals.map((n) => n.x - LIVE_CARD_WIDTH / 2)
  );
  const maxX = Math.max(
    leadVirtual.x + LEAD_LIVE_WIDTH / 2,
    ...subVirtuals.map((n) => n.x + LIVE_CARD_WIDTH / 2)
  );
  const minY = leadVirtual.y - LEAD_LIVE_HEIGHT / 2;
  const maxY = count > 0 ? LIVE_ROW_GAP + LIVE_CARD_HEIGHT / 2 : leadVirtual.y + LEAD_LIVE_HEIGHT / 2;

  const padX = 24;
  const padY = 18;
  const contentWidth = Math.max(LEAD_LIVE_WIDTH + padX * 2, maxX - minX + padX * 2);
  const contentHeight = Math.max(LEAD_LIVE_HEIGHT + padY * 2, maxY - minY + padY * 2);

  const boundsCenterX = (minX + maxX) / 2;
  const boundsCenterY = (minY + maxY) / 2;

  const leadNode = {
    x: originX + (leadVirtual.x - boundsCenterX),
    y: originY + (leadVirtual.y - boundsCenterY),
  };

  const nodes = subVirtuals.map((n) => ({
    ...n,
    x: originX + (n.x - boundsCenterX),
    y: originY + (n.y - boundsCenterY),
  }));

  const fitZoom = Math.max(0.45, Math.min(1, usableWidth / contentWidth, usableHeight / contentHeight));

  return {
    leadNode,
    nodes,
    fitZoom,
    originX,
    originY,
    contentWidth,
    contentHeight,
  };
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

  const [dimensions, setDimensions] = useState({ width: 900, height: 520 });
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [zoom, setZoom] = useState(1);
  const [isDragging, setIsDragging] = useState(false);
  const dragStartRef = useRef({ x: 0, y: 0 });
  const [inspectedSubagentId, setInspectedSubagentId] = useState(null);
  const [rosterDismissedTrace, setRosterDismissedTrace] = useState(null);

  const liveSubagents = useMemo(() => {
    const order = Array.isArray(liveTrace?.subagentOrder) ? liveTrace.subagentOrder : [];
    const map = liveTrace?.subagents || {};
    return order.map((id) => map[id]).filter(Boolean);
  }, [liveTrace]);

  const hasLiveSubagents = liveSubagents.length > 0;
  const preferRosterView = !isExecuting && rosterDismissedTrace === liveTrace;
  const showLiveSubagentMode = hasLiveSubagents && (isExecuting || !preferRosterView);
  const activeInspectedSubagentId =
    showLiveSubagentMode && inspectedSubagentId && liveTrace?.subagents?.[inspectedSubagentId]
      ? inspectedSubagentId
      : null;

  // Close inspector popover on Escape
  useEffect(() => {
    if (!activeInspectedSubagentId) return;
    const onKeyDown = (e) => {
      if (e.key === 'Escape') {
        setInspectedSubagentId(null);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [activeInspectedSubagentId]);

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

  // Hierarchical topology (Roster mode)
  const hierarchy = useMemo(
    () =>
      buildHierarchicalTopology(
        agents,
        dimensions,
        pendingInterrupt,
        activeAgentId,
        activeAgentProgress,
        isExecuting
      ),
    [agents, dimensions, pendingInterrupt, activeAgentId, activeAgentProgress, isExecuting]
  );

  // Top-down live execution layout (Lead Orchestrator -> Subagents)
  const liveLayout = useMemo(
    () => buildLiveTopDownLayout(liveSubagents, dimensions, pendingInterrupt),
    [liveSubagents, dimensions, pendingInterrupt]
  );

  const activeFitZoom = showLiveSubagentMode ? liveLayout.fitZoom : hierarchy.fitZoom;
  const effectiveZoom = activeFitZoom * zoom;
  const transformOriginX = showLiveSubagentMode ? liveLayout.originX : hierarchy.originX;
  const transformOriginY = showLiveSubagentMode ? liveLayout.originY : hierarchy.originY;

  // Non-passive wheel handler for smooth zoom & horizontal trackpad/Shift+wheel scrolling
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return undefined;
    const onWheel = (e) => {
      if (e.target.closest('.interactive-approval') || e.target.closest('.subagent-inspector')) return;
      e.preventDefault();
      if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
        const dx = Math.abs(e.deltaX) > 0 ? e.deltaX : e.deltaY;
        setPan((prev) => ({ ...prev, x: prev.x - dx }));
        return;
      }
      const zoomFactor = e.deltaY < 0 ? 1.08 : 0.92;
      setZoom((prev) => Math.min(Math.max(prev * zoomFactor, 0.45), 2.2));
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, []);

  // Peer-to-peer arc during live execution in hierarchy mode
  const peerDelegationVector = useMemo(() => {
    if (showLiveSubagentMode || !isExecuting || !peerDelegation?.from || !peerDelegation?.to) return null;
    const fromTarget = normalize(peerDelegation.from);
    const toTarget = normalize(peerDelegation.to);
    if (!fromTarget || !toTarget || fromTarget === toTarget) return null;

    const findNode = (t) =>
      hierarchy.nodes.find((n) => normalize(n.id) === t || normalize(n.name) === t);
    const fromNode = findNode(fromTarget);
    const toNode = findNode(toTarget);
    if (!fromNode || !toNode || fromNode.id === toNode.id) return null;

    const midX = (fromNode.x + toNode.x) / 2;
    const midY = (fromNode.y + toNode.y) / 2 - 44;
    return { path: `M ${fromNode.x} ${fromNode.y} Q ${midX} ${midY} ${toNode.x} ${toNode.y}` };
  }, [showLiveSubagentMode, isExecuting, peerDelegation, hierarchy.nodes]);

  const runningSubagentCount = liveSubagents.filter((s) => s.status === 'running').length;
  const finishedSubagentCount = liveSubagents.filter(
    (s) => s.status === 'completed' || s.status === 'budget_reached'
  ).length;
  const budgetSubagentCount = liveSubagents.filter((s) => s.status === 'budget_reached').length;
  const inspectedSubagent = activeInspectedSubagentId ? liveTrace?.subagents?.[activeInspectedSubagentId] || null : null;
  const realRosterNodes = hierarchy.nodes.filter((n) => !n.isVirtual);
  const enabledCount = realRosterNodes.filter((n) => n.enabled).length;
  const delegationEdgeCount = hierarchy.edges.filter((e) => e.kind === 'delegation').length;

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
    return `${enabledCount} enabled agents, ${delegationEdgeCount} delegation links (click any node to edit)`;
  }, [isExecuting, liveSubagents, liveTrace, liveStatus, runningSubagentCount, showLiveSubagentMode, enabledCount, delegationEdgeCount]);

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
      className="relative w-full h-full min-h-[360px] bg-[#0c0d12] overflow-hidden select-none cursor-grab active:cursor-grabbing font-mono rounded-xl border border-white/[0.08]"
    >
      {/* Top HUD Controls Strip */}
      <div className="absolute top-3 left-3 right-3 z-40 flex items-center justify-between gap-2 pointer-events-none">
        <div className="flex items-center gap-2 pointer-events-auto bg-[#14161d] border border-white/10 rounded-lg px-2.5 py-1 text-[11px] text-zinc-200 shrink-0">
          <span className="flex items-center gap-1.5 text-cyan-400 font-mono">
            {showLiveSubagentMode ? (
              <Radio size={12} className={isExecuting ? 'animate-pulse text-amber-400 shrink-0' : 'shrink-0'} aria-hidden="true" />
            ) : (
              <GitBranch size={12} className="shrink-0" aria-hidden="true" />
            )}
            <span className="hidden sm:inline">
              {showLiveSubagentMode
                ? runningSubagentCount > 0 || isExecuting
                  ? 'live parallel trace'
                  : 'completed parallel trace'
                : 'agent hierarchy'}
            </span>
            <span className="sm:hidden">{showLiveSubagentMode ? 'trace' : 'dag'}</span>
          </span>
          <span className="text-zinc-600" aria-hidden="true">|</span>
          <span className="text-zinc-400 font-mono text-[10px] sm:text-[11px]" data-testid="graph-hud-count">
            {showLiveSubagentMode
              ? runningSubagentCount > 0
                ? `${runningSubagentCount} running / ${liveSubagents.length} total`
                : finishedSubagentCount === liveSubagents.length
                  ? budgetSubagentCount > 0
                    ? `${liveSubagents.length} completed (${budgetSubagentCount} budget limit)`
                    : `${liveSubagents.length} completed`
                  : `${liveSubagents.length} ${liveSubagents.length === 1 ? 'subagent' : 'subagents'}`
              : `${enabledCount}/${realRosterNodes.length} enabled`}
          </span>
        </div>

        <div className="flex items-center gap-1.5 pointer-events-auto shrink-0">
          {!isExecuting && hasLiveSubagents && (
            <div className="flex items-center bg-[#14161d] border border-white/10 rounded-lg p-0.5 text-[10px]">
              <button
                type="button"
                onClick={() => setRosterDismissedTrace(null)}
                className={`px-2 py-0.5 rounded transition-colors cursor-pointer focus-visible:outline-2 focus-visible:outline-cyan-400 ${
                  !preferRosterView ? 'bg-white/10 text-zinc-100' : 'text-zinc-400 hover:text-zinc-200'
                }`}
              >
                Last Run ({liveSubagents.length})
              </button>
              <button
                type="button"
                onClick={() => setRosterDismissedTrace(liveTrace)}
                className={`px-2 py-0.5 rounded transition-colors cursor-pointer focus-visible:outline-2 focus-visible:outline-cyan-400 ${
                  preferRosterView ? 'bg-white/10 text-zinc-100' : 'text-zinc-400 hover:text-zinc-200'
                }`}
              >
                Topology
              </button>
            </div>
          )}

          {/* Zoom & Fit Controls */}
          <div className="flex items-center gap-0.5 bg-[#14161d] border border-white/10 rounded-lg p-0.5 text-zinc-300">
            <button
              type="button"
              onClick={() => setZoom((prev) => Math.min(prev * 1.15, 2.2))}
              className="p-1 hover:text-white hover:bg-white/5 rounded transition-colors cursor-pointer focus-visible:outline-2 focus-visible:outline-cyan-400"
              aria-label="Zoom In"
              title="Zoom In"
            >
              <ZoomIn size={12} />
            </button>
            <button
              type="button"
              onClick={() => setZoom((prev) => Math.max(prev * 0.85, 0.45))}
              className="p-1 hover:text-white hover:bg-white/5 rounded transition-colors cursor-pointer focus-visible:outline-2 focus-visible:outline-cyan-400"
              aria-label="Zoom Out"
              title="Zoom Out"
            >
              <ZoomOut size={12} />
            </button>
            <button
              type="button"
              onClick={resetView}
              className="px-1.5 py-0.5 text-[10px] hover:text-white hover:bg-white/5 rounded transition-colors cursor-pointer font-mono inline-flex items-center gap-1 focus-visible:outline-2 focus-visible:outline-cyan-400"
              aria-label="Reset View"
              title="Fit to View"
            >
              <RotateCcw size={11} />
              <span className="hidden sm:inline">{Math.round(effectiveZoom * 100)}%</span>
            </button>
          </div>
        </div>
      </div>

      {/* Main Pan/Zoom Canvas Viewport */}
      <div
        className="w-full h-full origin-center transition-transform duration-75"
        style={{
          transform: `translate(${pan.x}px, ${pan.y}px) scale(${effectiveZoom})`,
          transformOrigin: `${transformOriginX}px ${transformOriginY}px`,
        }}
      >
        {/* SVG Edges Layer */}
        <svg className="absolute inset-0 w-full h-full pointer-events-none" style={{ overflow: 'visible' }} aria-hidden="true">
          <defs>
            <marker id="delegation-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto">
              <path d="M 0 1.5 L 8 5 L 0 8.5 z" fill="#64748b" />
            </marker>
            <marker id="delegation-arrow-active" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto">
              <path d="M 0 1.5 L 8 5 L 0 8.5 z" fill="#f59e0b" />
            </marker>
            <marker id="verify-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto">
              <path d="M 0 1.5 L 8 5 L 0 8.5 z" fill="#10b981" />
            </marker>
          </defs>

          {showLiveSubagentMode ? (
            <>
              {liveLayout.nodes.map((node) => {
                const startX = liveLayout.leadNode.x;
                const startY = liveLayout.leadNode.y + LEAD_LIVE_HEIGHT / 2;
                const endX = node.x;
                const endY = node.y - LIVE_CARD_HEIGHT / 2;
                const midY = (startY + endY) / 2;
                const pathOut = `M ${startX} ${startY} C ${startX} ${midY}, ${endX} ${midY}, ${endX} ${endY}`;
                const pathIn = `M ${endX} ${endY} C ${endX} ${midY}, ${startX} ${midY}, ${startX} ${startY}`;
                const colors = getSubagentColors(node.subagent.status);
                const hasDataFlow = isExecuting && node.isRunning;

                return (
                  <g key={node.id} className="constellation-edge">
                    <path
                      d={pathOut}
                      fill="none"
                      stroke={colors.stroke}
                      strokeWidth={node.isRunning ? '2' : '1.5'}
                      strokeDasharray={node.isRunning ? '4 4' : '3 5'}
                      opacity={node.isRunning ? '1' : '0.85'}
                      markerEnd={node.isRunning ? 'url(#delegation-arrow-active)' : node.subagent.status === 'completed' ? 'url(#verify-arrow)' : 'url(#delegation-arrow)'}
                    />
                    {hasDataFlow && (
                      <>
                        <circle r="3.5" fill="#fb923c">
                          <animateMotion dur="1.6s" repeatCount="indefinite" path={pathOut} />
                        </circle>
                        <circle r="2.5" fill="#38bdf8" opacity="0.9">
                          <animateMotion dur="2.0s" begin="0.5s" repeatCount="indefinite" path={pathIn} />
                        </circle>
                      </>
                    )}
                  </g>
                );
              })}
            </>
          ) : (
            <>
              {peerDelegationVector && (
                <g className="peer-vector">
                  <path
                    d={peerDelegationVector.path}
                    fill="none"
                    stroke="#eab308"
                    strokeWidth="2"
                    strokeDasharray="4 4"
                    opacity="0.95"
                    markerEnd="url(#delegation-arrow-active)"
                  />
                  <circle r="3.5" fill="#f59e0b">
                    <animateMotion dur="2.2s" repeatCount="indefinite" path={peerDelegationVector.path} />
                  </circle>
                </g>
              )}

              {hierarchy.edges.map((edge) => {
                const pathD = buildEdgePath(edge, hierarchy.maxRightX);
                const isVerify = edge.kind === 'verification';
                const strokeColor = edge.active
                  ? '#f59e0b'
                  : isVerify
                    ? '#10b981'
                    : edge.enabled
                      ? '#475569'
                      : '#272b38';
                const markerEnd = edge.active
                  ? 'url(#delegation-arrow-active)'
                  : isVerify
                    ? 'url(#verify-arrow)'
                    : 'url(#delegation-arrow)';

                return (
                  <g key={edge.id} data-edge={edge.id} data-edge-kind={edge.kind}>
                    <path
                      d={pathD}
                      fill="none"
                      stroke={strokeColor}
                      strokeWidth={edge.active ? '2' : '1.5'}
                      strokeDasharray={isVerify ? '5 4' : edge.active ? '4 4' : undefined}
                      opacity={edge.enabled ? '0.9' : '0.4'}
                      markerEnd={markerEnd}
                    />
                    {edge.active && (
                      <circle r="3" fill="#f59e0b">
                        <animateMotion dur="1.6s" repeatCount="indefinite" path={pathD} />
                      </circle>
                    )}
                  </g>
                );
              })}
            </>
          )}
        </svg>

        {/* HTML Nodes Layer */}
        {showLiveSubagentMode ? (
          <>
            {/* Top-Tier Lead Orchestrator Node in Live Mode */}
            {(() => {
              const leadSummaryText = isExecuting
                ? liveStatus
                  ? liveStatus
                  : runningSubagentCount > 0
                    ? `${runningSubagentCount} active`
                    : liveTrace?.verifier?.status === 'running'
                      ? 'verifying citations'
                      : 'coordinating'
                : liveTrace?.verifier?.status === 'completed'
                  ? 'citations verified'
                  : 'completed';
              return (
                <div
                  data-testid="graph-lead-node"
                  className="absolute transform -translate-x-1/2 -translate-y-1/2 z-30 select-none"
                  style={{ left: `${liveLayout.leadNode.x}px`, top: `${liveLayout.leadNode.y}px` }}
                >
                  <div
                    className={`bg-[#121319] border ${
                      isExecuting ? 'border-cyan-400 bg-[#141824] ring-1 ring-cyan-400/35' : 'border-zinc-700/80'
                    } rounded-xl px-4 py-3 shadow-xl shadow-black/80 flex flex-col items-center gap-1.5 min-w-[256px] max-w-[360px] text-center`}
                  >
                    <div className="flex items-center gap-1.5 text-xs font-semibold tracking-wide whitespace-nowrap">
                      <span className="text-cyan-400 font-bold text-xs leading-none" aria-hidden="true">
                        &#9670;
                      </span>
                      <span className="text-zinc-100 text-xs font-mono">Lead Orchestrator</span>
                    </div>
                    <div className="text-[11px] text-cyan-400 font-mono font-medium whitespace-nowrap">
                      {liveSubagents.length} parallel {liveSubagents.length === 1 ? 'lane' : 'lanes'}
                    </div>
                    <div
                      data-testid="graph-lead-summary"
                      title={leadSummaryText}
                      className="flex items-start justify-center gap-1.5 w-full px-1 text-[10px] leading-snug"
                    >
                      <span
                        className={`w-1.5 h-1.5 mt-1 rounded-full shrink-0 ${
                          isExecuting ? 'bg-cyan-400 animate-pulse' : 'bg-emerald-400'
                        }`}
                        aria-hidden="true"
                      />
                      <span
                        className={`${isExecuting ? 'text-cyan-200' : 'text-zinc-300'} font-mono line-clamp-2 break-words`}
                      >
                        {leadSummaryText}
                      </span>
                    </div>
                  </div>
                </div>
              );
            })()}

            {/* Bottom-Tier Live Parallel Subagent Nodes */}
            {liveLayout.nodes.map((node) => {
              const sub = node.subagent;
              const colors = getSubagentColors(sub.status);
              const isSelected = activeInspectedSubagentId === sub.subagent_id;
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
                    } rounded-lg px-3 py-2.5 w-[256px] shadow-xl shadow-black/80 transition-colors flex flex-col gap-1.5`}
                  >
                    <div className="flex items-center justify-between gap-2 min-w-0">
                      <span
                        data-testid={`graph-subagent-role-${sub.subagent_id}`}
                        className="text-xs font-sans font-semibold text-zinc-100 truncate"
                      >
                        {sub.role}
                      </span>
                      <span
                        className={`inline-flex items-center gap-1 text-[10px] font-mono px-1.5 py-0.5 rounded border shrink-0 whitespace-nowrap ${colors.badge}`}
                      >
                        {sub.status === 'running' && (
                          <span className="w-1.5 h-1.5 rounded-full bg-amber-400 animate-pulse" aria-hidden="true" />
                        )}
                        <span>{colors.label}</span>
                      </span>
                    </div>

                    {sub.objective && (
                      <p className="text-[10px] font-sans text-zinc-300 line-clamp-2 leading-snug">{sub.objective}</p>
                    )}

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
            })}
          </>
        ) : (
          /* Hierarchical Agent Topology Nodes (Lead -> Sub-Supervisors -> Workers + Verifier) */
          hierarchy.nodes.map((node) => {
            const modeStyle = getModeStyle(node.mode);
            const isClickable = !node.isVirtual && Boolean(onSelect);
            const cardBorder = node.isActive
              ? 'border-amber-400 bg-[#161824] ring-1 ring-amber-400/35'
              : node.enabled
                ? `${modeStyle.border} bg-[#121319] group-hover:border-zinc-400 group-hover:bg-[#161923]`
                : 'border-zinc-800/70 bg-[#101117] opacity-55';

            const content = (
              <div
                className={`border ${cardBorder} rounded-lg px-3 py-2.5 w-[216px] shadow-lg shadow-black/70 transition-colors flex flex-col gap-1`}
              >
                <div className="flex items-center justify-between gap-1.5 min-w-0">
                  <span className="text-xs font-sans font-semibold text-zinc-100 flex items-center gap-1.5 min-w-0">
                    {node.mode === 'post_processor' ? (
                      <ShieldCheck size={12} className="text-emerald-400 shrink-0" aria-hidden="true" />
                    ) : node.mode === 'supervisor' ? (
                      <Cpu size={12} className="text-cyan-400 shrink-0" aria-hidden="true" />
                    ) : null}
                    <span data-testid={`graph-agent-name-${node.id}`} className="truncate">
                      {node.name}
                    </span>
                  </span>
                  <span className={`text-[9px] font-mono px-1.5 py-0.5 rounded border shrink-0 ${modeStyle.badge}`}>
                    {modeStyle.label}
                  </span>
                </div>

                <div className="text-[10px] text-zinc-400 truncate font-sans">{node.title}</div>

                <div className="flex items-center justify-between gap-2 pt-1 border-t border-white/[0.06] text-[10px]">
                  <span className="text-zinc-300 truncate">
                    {node.mode === 'supervisor'
                      ? `${node.subagents.length} sub / ${node.tools.length} tools`
                      : node.mode === 'post_processor'
                        ? 'citation gate'
                        : `${node.tools.length} ${node.tools.length === 1 ? 'tool' : 'tools'}`}
                  </span>
                  <span
                    className={`shrink-0 ${
                      node.isActive
                        ? 'text-amber-300 font-semibold'
                        : !node.enabled
                          ? 'text-zinc-400'
                          : node.unassigned
                            ? 'text-amber-300'
                            : 'text-emerald-400'
                    }`}
                  >
                    {node.isActive
                      ? `${node.progress}%`
                      : !node.enabled
                        ? 'off'
                        : node.unassigned
                          ? 'unlinked'
                          : 'ready'}
                  </span>
                </div>
              </div>
            );

            if (!isClickable) {
              return (
                <div
                  key={node.id}
                  data-testid={`graph-agent-node-${node.id}`}
                  className="absolute transform -translate-x-1/2 -translate-y-1/2 z-30 select-none"
                  style={{ left: `${node.x}px`, top: `${node.y}px` }}
                >
                  {content}
                </div>
              );
            }

            return (
              <button
                key={node.id}
                type="button"
                data-testid={`graph-agent-node-${node.id}`}
                onClick={() => onSelect(node.raw)}
                className="interactive-node absolute transform -translate-x-1/2 -translate-y-1/2 z-30 select-none cursor-pointer group text-left focus-visible:outline-2 focus-visible:outline-cyan-400 rounded-lg"
                style={{ left: `${node.x}px`, top: `${node.y}px` }}
                title={`Configure ${node.name} (${node.mode})`}
              >
                {content}
              </button>
            );
          })
        )}
      </div>

      {/* Inline Subagent Inspection Popover */}
      {inspectedSubagent && (
        <aside
          data-testid="subagent-inspector-popover"
          aria-label={`Inspect ${inspectedSubagent.role}`}
          className="subagent-inspector absolute top-14 right-3 bottom-12 w-[320px] max-w-[92%] z-50 bg-[#14161d] border border-white/[0.12] rounded-xl shadow-2xl shadow-black/80 flex flex-col overflow-hidden font-sans select-text"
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
              className="p-1 text-zinc-400 hover:text-zinc-100 hover:bg-white/10 rounded-md cursor-pointer shrink-0 focus-visible:outline-2 focus-visible:outline-cyan-400"
            >
              <X size={14} />
            </button>
          </div>

          <div className="flex-1 overflow-y-auto p-3.5 space-y-3 text-xs custom-scrollbar">
            {inspectedSubagent.objective && (
              <div className="space-y-1">
                <div className="text-[10px] font-mono uppercase tracking-wider text-zinc-400">Objective</div>
                <p className="text-zinc-200 leading-relaxed">{inspectedSubagent.objective}</p>
              </div>
            )}

            <div className="grid grid-cols-2 gap-2">
              <div className="rounded-lg bg-[#0d0e12] border border-white/[0.07] px-2.5 py-2">
                <div className="text-[10px] font-mono text-zinc-400">Tool Budget</div>
                <div className="text-xs font-mono text-zinc-200 mt-0.5">
                  {inspectedSubagent.toolsUsed ?? inspectedSubagent.tools?.length ?? 0} / {inspectedSubagent.budget ?? 8}
                </div>
              </div>
              <div className="rounded-lg bg-[#0d0e12] border border-white/[0.07] px-2.5 py-2">
                <div className="text-[10px] font-mono text-zinc-400 flex items-center gap-1">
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

            {Array.isArray(inspectedSubagent.thoughts) && inspectedSubagent.thoughts.filter(Boolean).length > 0 && (
              <div className="space-y-1">
                <div className="text-[10px] font-mono uppercase tracking-wider text-zinc-400">Reasoning</div>
                <div className="rounded-lg bg-[#0d0e12] border border-white/[0.07] p-2.5 text-[11px] text-zinc-200 whitespace-pre-wrap max-h-36 overflow-y-auto custom-scrollbar">
                  {inspectedSubagent.thoughts.join('')}
                </div>
              </div>
            )}

            <div className="space-y-1.5">
              <div className="text-[10px] font-mono uppercase tracking-wider text-zinc-400">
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
                <p className="text-[11px] text-zinc-400">No tool calls recorded yet.</p>
              )}
            </div>

            {Array.isArray(inspectedSubagent.artifacts) && inspectedSubagent.artifacts.length > 0 && (
              <div className="space-y-1.5">
                <div className="text-[10px] font-mono uppercase tracking-wider text-zinc-400">Artifacts</div>
                <div className="flex flex-wrap gap-1.5">
                  {inspectedSubagent.artifacts.map((art, aIdx) => {
                    const clean = stripArtifactPrefix(art);
                    return onSelectArtifact ? (
                      <button
                        key={`${clean}-${aIdx}`}
                        type="button"
                        onClick={() => onSelectArtifact(clean)}
                        className="inline-flex items-center gap-1 px-2 py-1 rounded-md bg-teal-500/10 border border-teal-500/25 text-teal-300 hover:bg-teal-500/20 text-[11px] font-mono cursor-pointer focus-visible:outline-2 focus-visible:outline-cyan-400"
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
        <div className="absolute bottom-2.5 left-4 right-4 z-20 flex items-center justify-between text-[10px] text-zinc-400 pointer-events-none font-mono gap-3 bg-[#0d0e14]/95 border border-white/[0.08] rounded-md px-3 py-1.5">
          <div className="flex items-center gap-2 min-w-0 truncate">
            <span className={`font-bold shrink-0 ${isExecuting ? 'text-amber-400' : 'text-cyan-400'}`}>
              {isExecuting ? 'exec://parallel' : 'agents://dag'}
            </span>
            <span className="text-zinc-600 shrink-0">&bull;</span>
            <span className="text-zinc-200 truncate">{tickerMessage}</span>
          </div>
          <div className="text-zinc-400 hidden sm:flex items-center gap-1.5 shrink-0">
            <span
              className={`w-1.5 h-1.5 rounded-full ${isExecuting ? 'bg-amber-400 animate-pulse' : 'bg-emerald-400'}`}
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
