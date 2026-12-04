import React, { useState, useEffect, useCallback } from 'react';
import { Loader2, AlertTriangle } from 'lucide-react';

export default function TerminalApprovalCard({ interruptData, onRespond, onClose, className = '' }) {
  const [submitting, setSubmitting] = useState(false);
  const [activeKey, setActiveKey] = useState(null);

  const agent =
    interruptData?.agent ||
    interruptData?.worker ||
    (interruptData?.command ? 'Coder' : 'Specialist');

  let action = interruptData?.action;
  if (!action) {
    if (interruptData?.command) {
      action = `run shell command: ${interruptData.command}`;
    } else if (interruptData?.description) {
      action = interruptData.description;
    } else {
      action = 'run privileged terminal operation on workspace';
    }
  }

  // Preserve the canonical backend scope token (e.g. "terminal" or "destructive_terminal")
  const rawScope =
    interruptData?.scope ||
    (interruptData?.destructive ? 'destructive_terminal' : 'terminal');

  const displayScope = interruptData?.cwd
    ? `${rawScope} · cwd: ${interruptData.cwd}`
    : interruptData?.description && interruptData?.command
      ? `${rawScope} · ${interruptData.description}`
      : rawScope;

  const isDestructive = Boolean(interruptData?.destructive);

  const handleAction = useCallback(
    async (option) => {
      if (submitting) return;
      setSubmitting(true);
      setActiveKey(option);

      try {
        if (option === 1) {
          await onRespond?.(true, { alwaysAllow: false, scope: rawScope });
        } else if (option === 2) {
          await onRespond?.(true, { alwaysAllow: true, scope: rawScope });
        } else if (option === 3) {
          await onRespond?.(false, { alwaysAllow: false, scope: rawScope });
        }
      } catch (err) {
        console.error('Approval action error:', err);
      } finally {
        setSubmitting(false);
        setActiveKey(null);
      }
    },
    [onRespond, rawScope, submitting]
  );

  // Global keyboard shortcuts: '1', '2', '3', and 'Escape'
  useEffect(() => {
    const handleKeyDown = (e) => {
      if (
        e.target &&
        (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA' || e.target.isContentEditable)
      ) {
        return;
      }
      if (e.key === '1') {
        e.preventDefault();
        handleAction(1);
      } else if (e.key === '2') {
        e.preventDefault();
        handleAction(2);
      } else if (e.key === '3') {
        e.preventDefault();
        handleAction(3);
      } else if (e.key === 'Escape' && onClose) {
        e.preventDefault();
        onClose();
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [handleAction, onClose]);

  return (
    <div
      data-testid="terminal-approval-card"
      className={`font-mono select-none w-full max-w-[740px] mx-auto transition-all text-xs relative ${className}`}
      role="alertdialog"
      aria-label="Permission Required"
    >
      <div
        className={`relative border ${
          isDestructive ? 'border-rose-500/60' : 'border-zinc-700/90'
        } bg-[#0e1015]/95 shadow-2xl shadow-black/95 rounded-lg`}
      >
        {/* Top TUI Title Notch */}
        <div className="absolute -top-2.5 left-4 flex items-center gap-1.5 bg-[#0c0d12] px-2 text-[11px] select-none">
          <span className="text-zinc-600 font-bold font-mono" aria-hidden="true">┌─</span>
          <span
            className={`font-semibold lowercase tracking-wide font-mono flex items-center gap-1 ${
              isDestructive ? 'text-rose-400' : 'text-amber-400'
            }`}
          >
            {isDestructive && <AlertTriangle size={11} aria-hidden="true" />}
            {isDestructive ? 'destructive permission required' : 'permission required'}
          </span>
          <span className="text-zinc-600 font-bold font-mono" aria-hidden="true">─┐</span>
        </div>

        {onClose && (
          <div className="absolute -top-2.5 right-4 bg-[#0c0d12] px-1.5 text-[10px] select-none">
            <button
              type="button"
              onClick={onClose}
              className="text-zinc-500 hover:text-zinc-300 font-mono transition-colors cursor-pointer"
              title="Dismiss (Esc)"
            >
              [esc]
            </button>
          </div>
        )}

        {/* Inner Content */}
        <div className="px-4 pt-3.5 pb-2.5 space-y-2">
          <div className="space-y-0.5">
            <div className="text-zinc-200 leading-snug break-words text-xs">
              <span className="text-white font-bold tracking-tight">{agent}</span>{' '}
              <span className="text-zinc-300">wants to {action}</span>
            </div>
            <div className="text-[11px] text-zinc-400 leading-snug flex items-baseline gap-2 break-all">
              <span className="text-zinc-500 font-medium shrink-0">scope:</span>
              <span className="text-zinc-300/90">{displayScope}</span>
            </div>
          </div>

          <div className="pt-2 border-t border-zinc-800/80 flex flex-wrap items-center gap-2.5 text-xs">
            <span className="text-amber-400 font-bold select-none text-sm leading-none shrink-0" aria-hidden="true">
              &gt;
            </span>

            <button
              type="button"
              data-testid="approval-yes"
              onClick={() => handleAction(1)}
              disabled={submitting}
              className={`group flex items-center gap-1.5 px-2.5 py-1 rounded bg-[#13151d] border ${
                activeKey === 1
                  ? 'border-amber-400 bg-amber-400/20 text-white'
                  : 'border-zinc-700/80 hover:border-amber-400/80 hover:bg-amber-400/10 text-zinc-200'
              } transition-colors cursor-pointer disabled:opacity-50`}
              title="Shortcut: Press '1'"
            >
              <span className="text-amber-400 font-bold group-hover:text-amber-300">[1]</span>
              <span className="font-medium">Yes</span>
            </button>

            <button
              type="button"
              data-testid="approval-always"
              onClick={() => handleAction(2)}
              disabled={submitting}
              className={`group flex items-center gap-1.5 px-2.5 py-1 rounded bg-[#13151d] border ${
                activeKey === 2
                  ? 'border-cyan-400 bg-cyan-400/20 text-white'
                  : 'border-zinc-700/80 hover:border-cyan-400/80 hover:bg-cyan-400/10 text-zinc-200'
              } transition-colors cursor-pointer disabled:opacity-50`}
              title="Shortcut: Press '2'"
            >
              <span className="text-cyan-400 font-bold group-hover:text-cyan-300">[2]</span>
              <span className="font-medium">Yes, don&apos;t ask again</span>
            </button>

            <button
              type="button"
              data-testid="approval-no"
              onClick={() => handleAction(3)}
              disabled={submitting}
              className={`group flex items-center gap-1.5 px-2.5 py-1 rounded bg-[#13151d] border ${
                activeKey === 3
                  ? 'border-rose-400 bg-rose-400/20 text-white'
                  : 'border-zinc-700/80 hover:border-rose-400/80 hover:bg-rose-500/10 text-zinc-200'
              } transition-colors cursor-pointer disabled:opacity-50`}
              title="Shortcut: Press '3'"
            >
              <span className="text-rose-400 font-bold group-hover:text-rose-300">[3]</span>
              <span className="font-medium">No</span>
            </button>

            {submitting && (
              <span className="text-zinc-400 text-[11px] ml-2 flex items-center gap-1.5">
                <Loader2 size={12} className="animate-spin text-amber-400" aria-hidden="true" />
                <span>processing...</span>
              </span>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
