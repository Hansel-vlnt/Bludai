import React, { useState } from 'react';
import {
  ChevronDown,
  ChevronRight,
  Copy,
  Check,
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
  ShieldCheck,
  XCircle,
  FileText,
} from 'lucide-react';
import {
  hasTraceContent,
  getToolDisplay,
  shortenModelName,
  stripArtifactPrefix,
  parseLegacyThinkingBlocks,
} from '../utils/thinkingParser';

function ToolCategoryIcon({ iconKey, size = 12, className = '' }) {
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

function buildSummaryLabel(trace, duration) {
  const parts = [];
  const durStr = duration !== null && duration !== undefined && duration !== '' ? `${duration}s` : null;

  if (!hasTraceContent(trace)) {
    return durStr ? `Thought for ${durStr}` : 'Thought process';
  }

  const subagents = Array.isArray(trace.subagents) ? trace.subagents : [];
  const plan = Array.isArray(trace.plan) ? trace.plan : [];
  const leadThoughts = Array.isArray(trace.lead_thoughts) ? trace.lead_thoughts : [];
  const totalTools = subagents.reduce((acc, s) => {
    const count = Array.isArray(s.tools) && s.tools.length > 0 ? s.tools.length : (s.tools_used || 0);
    return acc + count;
  }, 0);

  if (subagents.length > 0) {
    parts.push(durStr ? `Thought for ${durStr}` : 'Multi-agent trace');
    parts.push(`${subagents.length} ${subagents.length === 1 ? 'subagent' : 'subagents'}`);
    if (totalTools > 0) {
      parts.push(`${totalTools} ${totalTools === 1 ? 'tool' : 'tools'}`);
    }
  } else if (leadThoughts.length > 0) {
    parts.push(durStr ? `Lead reasoning · ${durStr}` : 'Lead reasoning');
    if (plan.length > 0) {
      parts.push(`${plan.length} ${plan.length === 1 ? 'step' : 'steps'}`);
    }
  } else if (plan.length > 0) {
    parts.push(`Plan · ${plan.length} ${plan.length === 1 ? 'step' : 'steps'}`);
    if (durStr) parts.push(durStr);
  } else if (trace.verifier) {
    parts.push('Citation verification');
    if (durStr) parts.push(durStr);
  }

  return parts.join(' · ') || 'Thought process';
}

function formatTraceForCopy(trace, thinking) {
  if (!hasTraceContent(trace)) return thinking || '';
  const lines = [];
  if (Array.isArray(trace.plan) && trace.plan.length > 0) {
    lines.push('Plan:');
    for (const s of trace.plan) {
      lines.push(`- [${s.status || 'pending'}] ${s.title}${s.assigned_role ? ` (${s.assigned_role})` : ''}`);
    }
  }
  if (Array.isArray(trace.lead_thoughts) && trace.lead_thoughts.length > 0) {
    lines.push('\nLead Agent:');
    for (const lt of trace.lead_thoughts) {
      const txt = typeof lt === 'string' ? lt : lt?.content;
      if (txt?.trim()) lines.push(txt.trim());
    }
  }
  if (Array.isArray(trace.subagents) && trace.subagents.length > 0) {
    for (const sub of trace.subagents) {
      lines.push(`\nSubagent: ${sub.role} (${sub.status || 'completed'})`);
      if (sub.objective) lines.push(`Objective: ${sub.objective}`);
      if (Array.isArray(sub.thoughts) && sub.thoughts.length > 0) {
        lines.push(sub.thoughts.join('\n'));
      }
      if (Array.isArray(sub.tools) && sub.tools.length > 0) {
        for (const t of sub.tools) {
          lines.push(`  Tool: ${t.name} [${t.status}]${t.preview ? ` - ${t.preview}` : ''}`);
        }
      }
    }
  }
  if (trace.verifier) {
    lines.push(`\nVerifier: ${trace.verifier.status} (${trace.verifier.sources_checked ?? 0} sources)`);
  }
  return lines.join('\n').trim();
}

function getStatusPillClass(status) {
  switch (status) {
    case 'completed':
      return 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300';
    case 'budget_reached':
      return 'border-amber-500/30 bg-amber-500/10 text-amber-300';
    case 'error':
      return 'border-rose-500/35 bg-rose-500/10 text-rose-300';
    case 'cancelled':
      return 'border-zinc-600/50 bg-zinc-800/70 text-zinc-400';
    default:
      return 'border-white/10 bg-white/5 text-zinc-300';
  }
}

const ThinkingBlock = ({ trace = null, thinking = null, duration = null, onSelectArtifact = null }) => {
  const [isExpanded, setIsExpanded] = useState(false);
  const [copied, setCopied] = useState(false);

  const hasStructured = hasTraceContent(trace);
  const hasLegacy = Boolean(typeof thinking === 'string' && thinking.trim());

  if (!hasStructured && !hasLegacy) {
    return null;
  }

  const summaryLabel = buildSummaryLabel(hasStructured ? trace : null, duration);

  const handleCopy = (e) => {
    e.stopPropagation();
    const text = formatTraceForCopy(hasStructured ? trace : null, thinking);
    if (navigator?.clipboard?.writeText) {
      navigator.clipboard.writeText(text).catch(() => {});
    }
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  const plan = hasStructured && Array.isArray(trace.plan) ? trace.plan : [];
  const leadThoughts = hasStructured && Array.isArray(trace.lead_thoughts)
    ? trace.lead_thoughts.filter((lt) => (typeof lt === 'string' ? lt.trim() : lt?.content?.trim()))
    : [];
  const subagents = hasStructured && Array.isArray(trace.subagents) ? trace.subagents : [];
  const verifier = hasStructured ? trace.verifier : null;
  const legacyBlocks = !hasStructured && hasLegacy ? parseLegacyThinkingBlocks(thinking) : [];

  return (
    <div
      className="mb-3 rounded-xl bg-[#0f1118] border border-white/[0.08] overflow-hidden"
      data-testid="thinking-block"
    >
      {/* Header Row: separate disclosure button and copy button (no nested interactives) */}
      <div className="flex items-center justify-between gap-2 px-3 py-2 bg-[#11131b]">
        <button
          type="button"
          aria-expanded={isExpanded}
          onClick={() => setIsExpanded((prev) => !prev)}
          className="flex-1 flex items-center gap-2 text-left min-w-0 rounded-md py-0.5 hover:text-zinc-100 focus-visible:outline-2 focus-visible:outline-cyan-400 cursor-pointer"
        >
          {isExpanded ? (
            <ChevronDown size={14} className="text-zinc-400 shrink-0" aria-hidden="true" />
          ) : (
            <ChevronRight size={14} className="text-zinc-400 shrink-0" aria-hidden="true" />
          )}
          <Cpu size={13} className="text-zinc-400 shrink-0" aria-hidden="true" />
          <span className="text-xs font-medium text-zinc-300 truncate">{summaryLabel}</span>
        </button>

        <button
          type="button"
          onClick={handleCopy}
          aria-label={copied ? 'Copied reasoning trace' : 'Copy reasoning trace'}
          title={copied ? 'Copied' : 'Copy trace'}
          className="p-1.5 rounded-md text-zinc-400 hover:text-zinc-100 hover:bg-white/[0.06] focus-visible:outline-2 focus-visible:outline-cyan-400 transition-colors cursor-pointer shrink-0"
        >
          {copied ? <Check size={13} className="text-emerald-400" /> : <Copy size={13} />}
        </button>
      </div>

      {/* Collapsible Content */}
      {isExpanded && (
        <div className="px-3.5 py-3 border-t border-white/[0.06] space-y-3 text-xs">
          {hasStructured ? (
            <>
              {/* 1. Lead Plan */}
              {plan.length > 0 && (
                <div className="rounded-lg bg-[#14161f] border border-white/[0.07] p-2.5 space-y-1.5">
                  <div className="text-[10px] font-mono uppercase tracking-wider text-zinc-400">
                    Execution Plan
                  </div>
                  <ol className="space-y-1">
                    {plan.map((step, idx) => (
                      <li key={step.id || idx} className="flex items-start gap-2">
                        <span className="mt-0.5 shrink-0" aria-hidden="true">
                          {step.status === 'done' ? (
                            <CheckCircle2 size={12} className="text-emerald-400" />
                          ) : step.status === 'blocked' ? (
                            <AlertCircle size={12} className="text-rose-400" />
                          ) : (
                            <Circle size={11} className="text-zinc-500" />
                          )}
                        </span>
                        <span className="flex-1 text-zinc-300 leading-snug">{step.title}</span>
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

              {/* 2. Lead Agent Thoughts */}
              {leadThoughts.length > 0 && (
                <div className="rounded-lg bg-[#14161f] border border-white/[0.07] p-2.5 space-y-1.5">
                  <div className="flex items-center gap-1.5 text-[10px] font-mono uppercase tracking-wider text-cyan-300">
                    <Cpu size={11} aria-hidden="true" />
                    <span>Lead Agent</span>
                  </div>
                  <div className="text-zinc-300 leading-relaxed whitespace-pre-wrap">
                    {leadThoughts
                      .map((lt) => (typeof lt === 'string' ? lt.trim() : lt.content.trim()))
                      .join('\n\n')}
                  </div>
                </div>
              )}

              {/* 3. Subagent Cards */}
              {subagents.length > 0 && (
                <div className="space-y-2.5">
                  {subagents.map((sub, idx) => {
                    const shortModel = shortenModelName(sub.model);
                    const totalTokens =
                      sub.tokens?.total ||
                      ((sub.tokens?.input || 0) + (sub.tokens?.output || 0));
                    const tools = Array.isArray(sub.tools) ? sub.tools : [];
                    const artifacts = Array.isArray(sub.artifacts) ? sub.artifacts : [];
                    const thoughtsText = Array.isArray(sub.thoughts)
                      ? sub.thoughts.filter(Boolean).join('\n')
                      : '';

                    return (
                      <div
                        key={sub.subagent_id || idx}
                        className="rounded-lg bg-[#14161f] border border-white/[0.08] p-3 space-y-2"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2 min-w-0">
                            <span className="font-semibold text-zinc-100">{sub.role || 'Specialist'}</span>
                            {shortModel && (
                              <span
                                className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-white/[0.04] border border-white/[0.06] text-zinc-400"
                                title={sub.model}
                              >
                                {shortModel}
                              </span>
                            )}
                            <span
                              className={`text-[10px] font-mono px-1.5 py-0.5 rounded border ${getStatusPillClass(sub.status)}`}
                            >
                              {sub.status || 'completed'}
                            </span>
                          </div>

                          <div className="flex items-center gap-2 text-[10px] font-mono text-zinc-400">
                            <span>
                              {sub.tools_used ?? tools.length}/{sub.budget ?? 8} tools
                            </span>
                            {totalTokens > 0 && (
                              <span>· {totalTokens.toLocaleString()} tok</span>
                            )}
                          </div>
                        </div>

                        {sub.objective && (
                          <p className="text-[11px] text-zinc-400 leading-snug">{sub.objective}</p>
                        )}

                        {thoughtsText.trim() && (
                          <div className="rounded-md bg-[#0d0e14] border border-white/[0.06] px-2.5 py-2 text-[11px] text-zinc-300 leading-relaxed whitespace-pre-wrap max-h-40 overflow-y-auto custom-scrollbar">
                            {thoughtsText}
                          </div>
                        )}

                        {/* Tool Invocations with Native Disclosure Preview */}
                        {tools.length > 0 && (
                          <div className="space-y-1">
                            {tools.map((tool, tIdx) => {
                              const display = getToolDisplay(tool.name);
                              const isError = tool.status === 'error';
                              const isCancelled = tool.status === 'cancelled';
                              const hasPreview = Boolean(tool.preview && String(tool.preview).trim());

                              if (!hasPreview) {
                                return (
                                  <div
                                    key={tool.id || `${tool.name}-${tIdx}`}
                                    className="flex items-center gap-2 px-2 py-1 rounded-md bg-[#0d0e14] border border-white/[0.06] text-[11px]"
                                  >
                                    {isError ? (
                                      <XCircle size={12} className="text-rose-400 shrink-0" aria-hidden="true" />
                                    ) : isCancelled ? (
                                      <Circle size={11} className="text-zinc-400 shrink-0" aria-hidden="true" />
                                    ) : (
                                      <CheckCircle2 size={12} className="text-emerald-400 shrink-0" aria-hidden="true" />
                                    )}
                                    <ToolCategoryIcon iconKey={display.iconKey} size={12} className="text-zinc-400" />
                                    <span className="font-medium text-zinc-200">{display.label}</span>
                                    <span className="font-mono text-[10px] text-zinc-500">{tool.name}</span>
                                  </div>
                                );
                              }

                              return (
                                <details
                                  key={tool.id || `${tool.name}-${tIdx}`}
                                  className="bludai-disclosure rounded-md bg-[#0d0e14] border border-white/[0.06] overflow-hidden"
                                >
                                  <summary className="flex items-center gap-2 px-2 py-1.5 cursor-pointer hover:bg-white/[0.03] text-[11px]">
                                    <ChevronRight size={11} className="text-zinc-500 shrink-0" aria-hidden="true" />
                                    {isError ? (
                                      <XCircle size={12} className="text-rose-400 shrink-0" aria-hidden="true" />
                                    ) : isCancelled ? (
                                      <Circle size={11} className="text-zinc-400 shrink-0" aria-hidden="true" />
                                    ) : (
                                      <CheckCircle2 size={12} className="text-emerald-400 shrink-0" aria-hidden="true" />
                                    )}
                                    <ToolCategoryIcon iconKey={display.iconKey} size={12} className="text-zinc-400" />
                                    <span className="font-medium text-zinc-200">{display.label}</span>
                                    <span className="font-mono text-[10px] text-zinc-500 truncate">{tool.name}</span>
                                  </summary>
                                  <pre className="px-2.5 py-2 border-t border-white/[0.06] text-[11px] font-mono text-zinc-400 whitespace-pre-wrap break-words max-h-40 overflow-y-auto custom-scrollbar">
                                    {tool.preview}
                                  </pre>
                                </details>
                              );
                            })}
                          </div>
                        )}

                        {/* Subagent Artifacts */}
                        {artifacts.length > 0 && (
                          <div className="flex flex-wrap gap-1.5 pt-1">
                            {artifacts.map((art, aIdx) => {
                              const clean = stripArtifactPrefix(art);
                              if (onSelectArtifact) {
                                return (
                                  <button
                                    key={`${clean}-${aIdx}`}
                                    type="button"
                                    onClick={() => onSelectArtifact(clean)}
                                    className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-teal-500/10 border border-teal-500/25 text-teal-300 hover:bg-teal-500/20 text-[11px] font-mono cursor-pointer transition-colors"
                                  >
                                    <FileText size={11} aria-hidden="true" />
                                    <span>{clean}</span>
                                  </button>
                                );
                              }
                              return (
                                <span
                                  key={`${clean}-${aIdx}`}
                                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-teal-500/10 border border-teal-500/25 text-teal-300 text-[11px] font-mono"
                                >
                                  <FileText size={11} aria-hidden="true" />
                                  <span>{clean}</span>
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

              {/* 4. Verifier Summary */}
              {verifier && verifier.status && verifier.status !== 'idle' && (
                <div className="rounded-lg bg-[#14161f] border border-white/[0.07] px-2.5 py-2 flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <ShieldCheck
                      size={13}
                      className={
                        verifier.status === 'completed'
                          ? 'text-emerald-400'
                          : verifier.status === 'error'
                            ? 'text-rose-400'
                            : 'text-zinc-400'
                      }
                      aria-hidden="true"
                    />
                    <span className="font-medium text-zinc-200">Citation Verifier</span>
                    <span className={`text-[10px] font-mono px-1.5 py-0.5 rounded border ${getStatusPillClass(verifier.status)}`}>
                      {verifier.status}
                    </span>
                  </div>
                  <span className="text-[11px] font-mono text-zinc-400">
                    {verifier.sources_checked ?? 0} sources checked
                  </span>
                  {verifier.summary && (
                    <p className="w-full text-[11px] text-zinc-400">{verifier.summary}</p>
                  )}
                </div>
              )}
            </>
          ) : (
            /* Legacy Pre-v2 Thinking String Fallback */
            <div className="space-y-2.5">
              {legacyBlocks.map((block, idx) => {
                if (block.type === 'tool') {
                  const display = getToolDisplay(block.toolName);
                  return (
                    <details
                      key={idx}
                      className="bludai-disclosure rounded-lg bg-[#14161f] border border-white/[0.07] overflow-hidden"
                    >
                      <summary className="flex items-center gap-2 px-2.5 py-1.5 cursor-pointer hover:bg-white/[0.03] text-[11px]">
                        <ChevronRight size={11} className="text-zinc-500 shrink-0" aria-hidden="true" />
                        <ToolCategoryIcon iconKey={display.iconKey} size={12} className="text-zinc-400" />
                        <span className="font-medium text-zinc-200">{display.label}</span>
                        <span className="font-mono text-[10px] text-zinc-500">{block.toolName}</span>
                      </summary>
                      {block.content && (
                        <pre className="px-2.5 py-2 border-t border-white/[0.06] text-[11px] font-mono text-zinc-400 whitespace-pre-wrap break-words max-h-40 overflow-y-auto custom-scrollbar">
                          {block.content}
                        </pre>
                      )}
                    </details>
                  );
                }

                return (
                  <div key={idx} className="rounded-lg bg-[#14161f] border border-white/[0.07] p-2.5 space-y-1.5">
                    {block.agent && (
                      <div className="inline-flex items-center gap-1 text-[10px] font-mono px-1.5 py-0.5 rounded bg-white/[0.05] border border-white/[0.08] text-cyan-300">
                        {block.agent}
                      </div>
                    )}
                    <div className="text-zinc-300 leading-relaxed whitespace-pre-wrap">
                      {block.content}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}
    </div>
  );
};

export default ThinkingBlock;
