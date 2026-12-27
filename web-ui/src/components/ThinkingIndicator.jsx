import React, { useState } from 'react';
import {
  ChevronDown,
  ChevronRight,
  Cpu,
  Globe,
  Search,
  FolderTree,
  FileCode,
  Layers,
  GitBranch,
  Terminal,
  Wrench,
  CheckCircle2,
  Circle,
  AlertCircle,
  Loader2,
  ShieldCheck,
  XCircle,
} from 'lucide-react';
import { getToolDisplay, shortenModelName } from '../utils/thinkingParser';

function ToolCategoryIcon({ iconKey, size = 11, className = '' }) {
  const props = { size, className: `shrink-0 ${className}`, 'aria-hidden': true };
  switch (iconKey) {
    case 'web':
      return <Globe {...props} />;
    case 'search':
      return <Search {...props} />;
    case 'dir':
      return <FolderTree {...props} />;
    case 'file':
      return <FileCode {...props} />;
    case 'artifact':
      return <Layers {...props} />;
    case 'orchestration':
      return <GitBranch {...props} />;
    case 'terminal':
      return <Terminal {...props} />;
    default:
      return <Wrench {...props} />;
  }
}

function getSubagentStatusBadge(status) {
  switch (status) {
    case 'running':
      return {
        label: 'running',
        classes: 'border-amber-500/35 bg-amber-500/10 text-amber-300',
        dot: 'bg-amber-400 animate-pulse',
      };
    case 'completed':
      return {
        label: 'done',
        classes: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300',
        dot: null,
      };
    case 'budget_reached':
      return {
        label: 'budget limit',
        classes: 'border-amber-500/30 bg-amber-500/10 text-amber-300',
        dot: null,
      };
    case 'cancelled':
      return {
        label: 'cancelled',
        classes: 'border-zinc-600/50 bg-zinc-800/70 text-zinc-400',
        dot: null,
      };
    case 'error':
      return {
        label: 'error',
        classes: 'border-rose-500/35 bg-rose-500/10 text-rose-300',
        dot: null,
      };
    default:
      return {
        label: status || 'active',
        classes: 'border-white/10 bg-white/5 text-zinc-300',
        dot: null,
      };
  }
}

function getToolBadgeClasses(status) {
  if (status === 'completed') {
    return 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300';
  }
  if (status === 'error') {
    return 'border-rose-500/35 bg-rose-500/10 text-rose-300';
  }
  return 'border-amber-500/35 bg-amber-500/10 text-amber-300';
}

const ThinkingIndicator = ({ liveTrace = null, elapsedSeconds = 0, liveStatus = '' }) => {
  const [isExpanded, setIsExpanded] = useState(true);

  const plan = Array.isArray(liveTrace?.plan) ? liveTrace.plan : [];
  const leadThoughts = Array.isArray(liveTrace?.leadThoughts)
    ? liveTrace.leadThoughts.filter((lt) => lt?.content?.trim())
    : [];
  const subagentOrder = Array.isArray(liveTrace?.subagentOrder) ? liveTrace.subagentOrder : [];
  const subagentsMap = liveTrace?.subagents || {};
  const subagents = subagentOrder.map((id) => subagentsMap[id]).filter(Boolean);
  const verifier = liveTrace?.verifier || null;

  const runningSubagents = subagents.filter((s) => s.status === 'running').length;
  const rawHeaderStatus =
    liveStatus ||
    (verifier?.status === 'running'
      ? 'Verifying citations...'
      : runningSubagents > 0
        ? `Running ${runningSubagents} parallel ${runningSubagents === 1 ? 'subagent' : 'subagents'}...`
        : 'Lead Agent reasoning...');

  const leadThoughtMatchesHeader =
    leadThoughts.length === 1 &&
    leadThoughts[0].content.trim().toLowerCase() === rawHeaderStatus.trim().toLowerCase();
  const headerStatus = leadThoughtMatchesHeader ? 'Lead Agent reasoning...' : rawHeaderStatus;

  const hasDetails =
    plan.length > 0 ||
    leadThoughts.length > 0 ||
    subagents.length > 0 ||
    Boolean(verifier && verifier.status && verifier.status !== 'idle');

  return (
    <div
      className="w-full min-w-[280px] sm:min-w-[380px] rounded-xl bg-[#0f1118] border border-white/[0.08] overflow-hidden"
      data-testid="thinking-indicator"
    >
      {/* Disclosure Header (renders as non-collapsible status row until structured trace arrives) */}
      {hasDetails ? (
        <button
          type="button"
          aria-expanded={isExpanded}
          onClick={() => setIsExpanded((prev) => !prev)}
          className="w-full flex items-center justify-between gap-3 px-3.5 py-2.5 text-left hover:bg-white/[0.03] focus-visible:outline-2 focus-visible:outline-cyan-400 focus-visible:-outline-offset-2 transition-colors cursor-pointer"
        >
          <div className="flex items-center gap-2 min-w-0">
            {isExpanded ? (
              <ChevronDown size={14} className="text-zinc-400 shrink-0" aria-hidden="true" />
            ) : (
              <ChevronRight size={14} className="text-zinc-400 shrink-0" aria-hidden="true" />
            )}
            <Loader2 size={13} className="text-amber-400 animate-spin shrink-0" aria-hidden="true" />
            <span className="text-xs font-medium text-zinc-200 truncate">{headerStatus}</span>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            {subagents.length > 0 && (
              <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-white/[0.05] text-zinc-300 border border-white/[0.08]">
                {subagents.length} {subagents.length === 1 ? 'agent' : 'agents'}
              </span>
            )}
            <span className="text-[11px] font-mono tabular-nums text-zinc-400">
              {Number(elapsedSeconds || 0).toFixed(1)}s
            </span>
          </div>
        </button>
      ) : (
        <div
          data-testid="thinking-indicator-status-row"
          className="w-full flex items-center justify-between gap-3 px-3.5 py-2.5"
        >
          <div className="flex items-center gap-2 min-w-0">
            <Loader2 size={13} className="text-amber-400 animate-spin shrink-0" aria-hidden="true" />
            <span className="text-xs font-medium text-zinc-200 truncate">{headerStatus}</span>
          </div>
          <span className="text-[11px] font-mono tabular-nums text-zinc-400 shrink-0">
            {Number(elapsedSeconds || 0).toFixed(1)}s
          </span>
        </div>
      )}

      {/* Expanded Live Trace Body — rendered only when structured trace details exist */}
      {isExpanded && hasDetails && (
        <div className="px-3.5 pb-3.5 pt-2 border-t border-white/[0.06] space-y-3">
          {/* 1. Active Plan Checklist */}
          {plan.length > 0 && (
            <div className="rounded-lg bg-[#14161f] border border-white/[0.07] p-2.5 space-y-1.5" data-testid="live-plan-checklist">
              <div className="flex items-center justify-between text-[10px] font-mono uppercase tracking-wider text-zinc-400">
                <span>Active Plan</span>
                <span>
                  {plan.filter((s) => s.status === 'done').length}/{plan.length} done
                </span>
              </div>
              <ol className="space-y-1">
                {plan.map((step, idx) => (
                  <li key={step.id || idx} className="flex items-start gap-2 text-xs">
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
                    <span
                      className={`flex-1 leading-snug ${
                        step.status === 'done'
                          ? 'text-zinc-400 line-through decoration-zinc-600'
                          : step.status === 'in_progress'
                            ? 'text-zinc-100 font-medium'
                            : step.status === 'blocked'
                              ? 'text-rose-300'
                              : 'text-zinc-400'
                      }`}
                    >
                      {step.title}
                    </span>
                    {step.assigned_role && (
                      <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-white/[0.04] border border-white/[0.07] text-zinc-400 shrink-0">
                        {step.assigned_role}
                      </span>
                    )}
                  </li>
                ))}
              </ol>
            </div>
          )}

          {/* 2. Lead Agent Reasoning */}
          {leadThoughts.length > 0 && (
            <div className="rounded-lg bg-[#14161f] border border-white/[0.07] p-2.5 space-y-1.5" data-testid="live-lead-thoughts">
              <div className="flex items-center gap-1.5 text-[10px] font-mono uppercase tracking-wider text-cyan-300">
                <Cpu size={11} aria-hidden="true" />
                <span>Lead Agent</span>
              </div>
              <div className="text-xs text-zinc-300 leading-relaxed whitespace-pre-wrap max-h-40 overflow-y-auto custom-scrollbar pr-1">
                {leadThoughts.map((lt) => lt.content.trim()).join('\n\n')}
              </div>
            </div>
          )}

          {/* 3. Parallel Subagent Lanes */}
          {subagents.length > 0 && (
            <div
              className={`grid gap-2.5 ${subagents.length > 1 ? 'grid-cols-1 md:grid-cols-2' : 'grid-cols-1'}`}
              data-testid="live-subagent-lanes"
            >
              {subagents.map((sub) => {
                const badge = getSubagentStatusBadge(sub.status);
                const shortModel = shortenModelName(sub.model);
                const tools = Array.isArray(sub.tools) ? sub.tools : [];
                const thoughtsText = Array.isArray(sub.thoughts)
                  ? sub.thoughts.filter(Boolean).join('')
                  : '';

                return (
                  <div
                    key={sub.subagent_id}
                    data-testid={`subagent-lane-${sub.subagent_id}`}
                    className="rounded-lg bg-[#14161f] border border-white/[0.08] p-2.5 flex flex-col gap-2 min-w-0"
                  >
                    {/* Subagent Header */}
                    <div className="flex items-center justify-between gap-2 min-w-0">
                      <div className="flex items-center gap-1.5 min-w-0">
                        <span className="text-[11px] font-semibold text-zinc-100 truncate">
                          {sub.role || 'Specialist'}
                        </span>
                        {shortModel && (
                          <span
                            className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-white/[0.04] text-zinc-400 border border-white/[0.06] truncate max-w-[120px]"
                            title={sub.model}
                          >
                            {shortModel}
                          </span>
                        )}
                      </div>

                      <div className="flex items-center gap-1.5 shrink-0">
                        <span className="text-[10px] font-mono tabular-nums text-zinc-400">
                          {sub.toolsUsed ?? 0}/{sub.budget ?? 8}
                        </span>
                        <span
                          className={`inline-flex items-center gap-1 text-[10px] font-mono px-1.5 py-0.5 rounded border ${badge.classes}`}
                        >
                          {badge.dot && <span className={`w-1.5 h-1.5 rounded-full ${badge.dot}`} aria-hidden="true" />}
                          <span>{badge.label}</span>
                        </span>
                      </div>
                    </div>

                    {/* Objective */}
                    {sub.objective && (
                      <p className="text-[11px] text-zinc-400 truncate" title={sub.objective}>
                        {sub.objective}
                      </p>
                    )}

                    {/* Streamed Subagent Thoughts */}
                    {thoughtsText.trim() && (
                      <div className="rounded-md bg-[#0d0e14] border border-white/[0.06] px-2.5 py-2 space-y-1">
                        <div className="text-[10px] font-mono text-zinc-500">
                          {sub.role || 'Specialist'} reasoning
                        </div>
                        <div className="text-[11px] text-zinc-300 leading-relaxed whitespace-pre-wrap max-h-28 overflow-y-auto custom-scrollbar">
                          {thoughtsText}
                        </div>
                      </div>
                    )}

                    {/* Tool Call Pills (keyed by tool_call_id) */}
                    {tools.length > 0 && (
                      <div className="flex flex-wrap gap-1.5">
                        {tools.map((tool, idx) => {
                          const display = getToolDisplay(tool.name);
                          const status = tool.status || 'running';
                          return (
                            <span
                              key={tool.id || `${tool.name}-${idx}`}
                              data-tool-id={tool.id}
                              data-tool-name={tool.name}
                              data-tool-status={status}
                              title={tool.preview ? `${tool.name}: ${tool.preview}` : tool.name}
                              className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md border text-[11px] font-mono ${getToolBadgeClasses(status)}`}
                            >
                              {status === 'running' ? (
                                <span className="w-1.5 h-1.5 rounded-full bg-amber-400 animate-pulse shrink-0" aria-hidden="true" />
                              ) : status === 'completed' ? (
                                <CheckCircle2 size={11} className="text-emerald-400 shrink-0" aria-hidden="true" />
                              ) : (
                                <XCircle size={11} className="text-rose-400 shrink-0" aria-hidden="true" />
                              )}
                              <ToolCategoryIcon iconKey={display.iconKey} size={11} />
                              <span className="truncate max-w-[140px]">{display.label}</span>
                            </span>
                          );
                        })}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}

          {/* 4. Citation Verifier Banner */}
          {verifier && verifier.status && verifier.status !== 'idle' && (
            <div
              data-testid="live-verifier-banner"
              className={`flex items-center justify-between gap-2 px-2.5 py-2 rounded-lg border text-xs ${
                verifier.status === 'running'
                  ? 'border-amber-500/30 bg-amber-500/10 text-amber-200'
                  : verifier.status === 'completed'
                    ? 'border-emerald-500/25 bg-emerald-500/10 text-emerald-200'
                    : verifier.status === 'error'
                      ? 'border-rose-500/30 bg-rose-500/10 text-rose-200'
                      : 'border-white/[0.08] bg-white/[0.03] text-zinc-400'
              }`}
            >
              <div className="flex items-center gap-2 min-w-0">
                {verifier.status === 'running' ? (
                  <Loader2 size={13} className="animate-spin text-amber-400 shrink-0" aria-hidden="true" />
                ) : (
                  <ShieldCheck size={13} className="shrink-0" aria-hidden="true" />
                )}
                <span className="truncate">
                  {verifier.status === 'running'
                    ? `Verifying citations (${verifier.sources_count ?? verifier.sources_checked ?? 0} sources)...`
                    : verifier.status === 'completed'
                      ? `Citations verified (${verifier.sources_checked ?? 0} sources checked)`
                      : verifier.status === 'skipped'
                        ? 'Citation verification skipped'
                        : 'Citation verification error'}
                </span>
              </div>
              {verifier.summary && (
                <span className="text-[11px] opacity-80 truncate max-w-[200px]">{verifier.summary}</span>
              )}
            </div>
          )}

        </div>
      )}
    </div>
  );
};

export default ThinkingIndicator;
