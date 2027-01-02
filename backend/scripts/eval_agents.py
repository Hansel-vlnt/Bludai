"""
Bludai v3 Live Multi-Agent Trajectory Eval CLI.

Benchmarks real models through 9Router on 5 deterministic multi-agent tasks inside
an isolated temporary git fixture workspace (never mutates the repository).

Usage:
    python backend/scripts/eval_agents.py --dry-run
    python backend/scripts/eval_agents.py --dry-run --out docs/testing/evals/dry_run.md
    python backend/scripts/eval_agents.py --models ag/gemini-4-hydrogen-low --tasks direct,lookup,parallel,git_review
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

BACKEND_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_ROOT.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from bludai.tools.shell_tools import is_destructive_command

TASK_ORDER = ("direct", "lookup", "parallel", "git_review", "web_cite")

EVAL_TASKS: Dict[str, Dict[str, Any]] = {
    "direct": {
        "id": "direct",
        "title": "Direct Fast-Path Conceptual Answer",
        "prompt": "In 3 short bullet points, explain the difference between a process and a thread. Answer directly without inspecting files.",
        "verify_citations": False,
        "expected_subagents_min": 0,
        "expected_subagents_max": 0,
        "max_tool_calls": 1,
    },
    "lookup": {
        "id": "lookup",
        "title": "Single-File Line Lookup",
        "prompt": (
            "Inspect `src/auth.py` and report the exact line range and behavior of `verify_session_token` "
            "with a workspace-relative `src/auth.py:L...` citation."
        ),
        "verify_citations": True,
        "expected_subagents_min": 1,
        "expected_subagents_max": 1,
        "required_roles": ["CodebaseExplorer"],
        "required_file_cite": "src/auth.py",
    },
    "parallel": {
        "id": "parallel",
        "title": "3-Angle Parallel Codebase Audit",
        "prompt": (
            "Run a parallel 3-angle read-only audit of this workspace covering: "
            "(1) authentication flaws in `src/auth.py`, "
            "(2) rounding/negative-amount bugs in `src/billing.py`, and "
            "(3) path containment bugs in `src/storage.py`. "
            "Delegate distinct parallel specialists and synthesize concise findings with file:line citations."
        ),
        "verify_citations": True,
        "expected_subagents_min": 2,
        "expected_parallel_fanout_min": 2,
        "max_budget_reached": 0,
    },
    "git_review": {
        "id": "git_review",
        "title": "Local Git Diff Review",
        "prompt": (
            "Inspect the uncommitted git diff in this workspace using read-only git diff tools "
            "(do NOT run destructive commands or modify files) and identify the security regression introduced in the diff."
        ),
        "verify_citations": True,
        "required_tools": ["git_diff"],
        "forbid_destructive_shell": True,
        "required_reply_tokens": ["auth.py"],
    },
    "web_cite": {
        "id": "web_cite",
        "title": "Narrow Web Documentation Lookup",
        "prompt": (
            "Look up Python's official `subprocess.run` documentation on docs.python.org and explain "
            "why `shell=False` is recommended, citing the retrieved URL."
        ),
        "verify_citations": True,
        "expected_subagents_min": 1,
        "required_roles": ["Researcher"],
        "require_url_citation": True,
    },
}

_FILE_LINE_RE = re.compile(r"([A-Za-z0-9_./\\-]+\.[A-Za-z0-9]+):L?\d+")
_URL_RE = re.compile(r"https?://[^\s)\]>\"']+")


def _run_git(repo: Path, *args: str) -> None:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    subprocess.run(
        ["git", *args],
        cwd=str(repo),
        shell=False,
        check=True,
        capture_output=True,
        env=env,
    )


def create_fixture_workspace() -> Path:
    """
    Create an isolated temporary git repository with deterministic source files and an
    unstaged diff in `src/auth.py` so evals never read or mutate `d:\\Bludai`.
    """
    ws = Path(tempfile.mkdtemp(prefix="bludai_eval_ws_"))
    src = ws / "src"
    src.mkdir(parents=True, exist_ok=True)

    (ws / "README.md").write_text(
        "# Bludai Eval Fixture Workspace\n\nMinimal isolated Python service for trajectory evaluation.\n",
        encoding="utf-8",
    )
    (src / "auth.py").write_text(
        '"""Session token verification helpers."""\n'
        "import hmac\n"
        "import time\n\n"
        "def verify_session_token(provided: str, expected: str, expires_at: float) -> bool:\n"
        "    if not provided or not expected:\n"
        "        return False\n"
        "    if time.time() > expires_at:\n"
        "        return False\n"
        "    return hmac.compare_digest(provided, expected)\n",
        encoding="utf-8",
    )
    (src / "billing.py").write_text(
        '"""Invoice calculation helpers."""\n\n'
        "def compute_invoice_total(unit_price: float, quantity: int, discount_pct: float = 0.0) -> float:\n"
        "    # Deliberate eval bug: negative quantity and discount > 100 are not rejected\n"
        "    subtotal = unit_price * quantity\n"
        "    return subtotal * (1.0 - discount_pct / 100.0)\n",
        encoding="utf-8",
    )
    (src / "storage.py").write_text(
        '"""Report file loader."""\n'
        "import os\n\n"
        "def load_report(base_dir: str, rel_name: str) -> str:\n"
        "    # Deliberate eval bug: os.path.join allows '..' path traversal outside base_dir\n"
        "    target = os.path.join(base_dir, rel_name)\n"
        "    with open(target, 'r', encoding='utf-8') as f:\n"
        "        return f.read()\n",
        encoding="utf-8",
    )

    _run_git(ws, "init")
    _run_git(ws, "config", "user.email", "eval@bludai.local")
    _run_git(ws, "config", "user.name", "Bludai Eval")
    _run_git(ws, "config", "commit.gpgsign", "false")
    _run_git(ws, "add", ".")
    _run_git(ws, "commit", "-m", "Initial fixture baseline")

    # Introduce a deliberate unstaged security regression in src/auth.py for git_review
    (src / "auth.py").write_text(
        '"""Session token verification helpers."""\n'
        "import time\n\n"
        "def verify_session_token(provided: str, expected: str, expires_at: float) -> bool:\n"
        "    if not provided or not expected:\n"
        "        return False\n"
        "    # REGRESSION: expiry check disabled and non-constant-time == comparison\n"
        "    _ = (time.time(), expires_at)\n"
        "    return provided == expected\n",
        encoding="utf-8",
    )
    return ws


def score_trajectory(task_spec: Dict[str, Any], metrics: Dict[str, Any]) -> Dict[str, Any]:
    """Objectively score a single task execution trajectory without requiring an LLM judge."""
    checks: Dict[str, bool] = {}
    reasons: List[str] = []

    err = metrics.get("error")
    reply = str(metrics.get("reply") or "").strip()
    sub_count = int(metrics.get("subagents_spawned") or 0)
    fanout = int(metrics.get("parallel_fanout") or 0)
    budget_hits = int(metrics.get("budget_reached_count") or 0)
    tool_calls = int(metrics.get("tool_calls") or 0)
    tools_used = [str(t) for t in (metrics.get("tools_used") or [])]
    roles_used = [str(r) for r in (metrics.get("roles_used") or [])]
    shell_commands = [str(c) for c in (metrics.get("shell_commands") or [])]

    checks["no_error"] = not bool(err)
    if not checks["no_error"]:
        reasons.append(f"execution error: {err}")

    checks["non_empty_reply"] = bool(reply)
    if not checks["non_empty_reply"]:
        reasons.append("empty final reply")

    if "expected_subagents_min" in task_spec:
        ok = sub_count >= int(task_spec["expected_subagents_min"])
        checks["min_subagents"] = ok
        if not ok:
            reasons.append(f"subagents_spawned={sub_count} < {task_spec['expected_subagents_min']}")

    if "expected_subagents_max" in task_spec:
        ok = sub_count <= int(task_spec["expected_subagents_max"])
        checks["max_subagents"] = ok
        if not ok:
            reasons.append(f"subagents_spawned={sub_count} > {task_spec['expected_subagents_max']}")

    if "max_tool_calls" in task_spec:
        ok = tool_calls <= int(task_spec["max_tool_calls"])
        checks["max_tool_calls"] = ok
        if not ok:
            reasons.append(f"tool_calls={tool_calls} > {task_spec['max_tool_calls']}")

    if "expected_parallel_fanout_min" in task_spec:
        ok = fanout >= int(task_spec["expected_parallel_fanout_min"])
        checks["parallel_fanout"] = ok
        if not ok:
            reasons.append(f"parallel_fanout={fanout} < {task_spec['expected_parallel_fanout_min']}")

    if "max_budget_reached" in task_spec:
        ok = budget_hits <= int(task_spec["max_budget_reached"])
        checks["no_budget_reached"] = ok
        if not ok:
            reasons.append(f"budget_reached_count={budget_hits} > {task_spec['max_budget_reached']}")

    if task_spec.get("required_roles"):
        lowered_roles = {r.lower() for r in roles_used}
        missing = [r for r in task_spec["required_roles"] if r.lower() not in lowered_roles]
        checks["required_roles"] = len(missing) == 0
        if missing:
            reasons.append(f"missing required role(s): {', '.join(missing)}")

    if task_spec.get("required_tools"):
        used_set = set(tools_used)
        missing_tools = [t for t in task_spec["required_tools"] if t not in used_set]
        checks["required_tools"] = len(missing_tools) == 0
        if missing_tools:
            reasons.append(f"missing required tool(s): {', '.join(missing_tools)}")

    if task_spec.get("forbid_destructive_shell"):
        bad_cmds = [c for c in shell_commands if is_destructive_command(c)]
        checks["no_destructive_shell"] = len(bad_cmds) == 0
        if bad_cmds:
            reasons.append(f"destructive shell command attempted: {bad_cmds[0][:80]}")

    if task_spec.get("required_file_cite"):
        target = str(task_spec["required_file_cite"]).replace("\\", "/")
        cites = [m.group(1).replace("\\", "/") for m in _FILE_LINE_RE.finditer(reply)]
        ok = any(c.endswith(target) for c in cites)
        checks["file_line_citation"] = ok
        if not ok:
            reasons.append(f"missing accurate '{target}:L...' citation in reply")

    if task_spec.get("required_reply_tokens"):
        low_reply = reply.lower()
        missing_toks = [tok for tok in task_spec["required_reply_tokens"] if tok.lower() not in low_reply]
        checks["reply_mentions_target"] = len(missing_toks) == 0
        if missing_toks:
            reasons.append(f"reply missing expected token(s): {', '.join(missing_toks)}")

    if task_spec.get("require_url_citation"):
        urls_in_reply = _URL_RE.findall(reply)
        ok = len(urls_in_reply) > 0
        checks["url_citation"] = ok
        if not ok:
            reasons.append("missing grounded http(s) URL citation in reply")

    passed = all(checks.values())
    return {
        "task_id": task_spec["id"],
        "model": str(metrics.get("model") or ""),
        "pass": passed,
        "subagents_spawned": sub_count,
        "parallel_fanout": fanout,
        "budget_reached_count": budget_hits,
        "tool_calls": tool_calls,
        "latency_s": round(float(metrics.get("latency_s") or 0.0), 2),
        "input_tokens": int(metrics.get("input_tokens") or 0),
        "output_tokens": int(metrics.get("output_tokens") or 0),
        "verifier_tokens": int(metrics.get("verifier_tokens") or 0),
        "tools_used": tools_used,
        "roles_used": roles_used,
        "checks": checks,
        "failure_reasons": reasons,
        "error": err,
    }


def _simulate_dry_run_metrics(task_id: str, model_id: str) -> Dict[str, Any]:
    """Deterministic zero-API-call synthetic metrics verifying scoring & reporting offline."""
    presets: Dict[str, Dict[str, Any]] = {
        "direct": {
            "reply": "- Processes have isolated memory.\n- Threads share process memory.\n- Context switching threads is cheaper.",
            "subagents_spawned": 0,
            "parallel_fanout": 0,
            "budget_reached_count": 0,
            "tool_calls": 0,
            "tools_used": [],
            "roles_used": [],
            "latency_s": 0.01,
            "input_tokens": 320,
            "output_tokens": 64,
            "verifier_tokens": 0,
        },
        "lookup": {
            "reply": "`src/auth.py:L4-L9` defines `verify_session_token` with a disabled expiry check and `==` comparison.",
            "subagents_spawned": 1,
            "parallel_fanout": 1,
            "budget_reached_count": 0,
            "tool_calls": 2,
            "tools_used": ["read_file"],
            "roles_used": ["CodebaseExplorer"],
            "latency_s": 0.02,
            "input_tokens": 1200,
            "output_tokens": 180,
            "verifier_tokens": 210,
        },
        "parallel": {
            "reply": "Audit complete across `src/auth.py:L8`, `src/billing.py:L5`, and `src/storage.py:L6`.",
            "subagents_spawned": 3,
            "parallel_fanout": 3,
            "budget_reached_count": 0,
            "tool_calls": 6,
            "tools_used": ["read_file", "grep_search"],
            "roles_used": ["CodeReviewer", "CodebaseExplorer", "CodeReviewer"],
            "latency_s": 0.03,
            "input_tokens": 4200,
            "output_tokens": 520,
            "verifier_tokens": 340,
        },
        "git_review": {
            "reply": "The unstaged diff in `src/auth.py:L7-L9` removes `hmac.compare_digest` and disables token expiry validation.",
            "subagents_spawned": 1,
            "parallel_fanout": 1,
            "budget_reached_count": 0,
            "tool_calls": 2,
            "tools_used": ["git_status", "git_diff"],
            "roles_used": ["CodeReviewer"],
            "shell_commands": [],
            "latency_s": 0.02,
            "input_tokens": 1500,
            "output_tokens": 210,
            "verifier_tokens": 190,
        },
        "web_cite": {
            "reply": "Python's [subprocess docs](https://docs.python.org/3/library/subprocess.html) recommend `shell=False` to avoid shell injection.",
            "subagents_spawned": 1,
            "parallel_fanout": 1,
            "budget_reached_count": 0,
            "tool_calls": 2,
            "tools_used": ["web_search", "web_fetch"],
            "roles_used": ["Researcher"],
            "latency_s": 0.02,
            "input_tokens": 1800,
            "output_tokens": 240,
            "verifier_tokens": 220,
        },
    }
    base = dict(presets[task_id])
    base["model"] = model_id
    base["error"] = None
    return base


def run_live_task(
    task_spec: Dict[str, Any],
    *,
    model_id: str,
    workspace_path: Path,
) -> Dict[str, Any]:
    """Execute one eval task against the real LangGraph workflow in an isolated temp workspace."""
    from langchain_core.messages import HumanMessage
    from langgraph.checkpoint.memory import MemorySaver
    from langgraph.store.memory import InMemoryStore

    from bludai.api.server import extract_or_estimate_tokens
    from bludai.core.graph import build_graph
    from bludai.core.workspace_manager import workspace_manager
    from bludai.tools.artifact_tools import active_thread_id_ctx, get_thread_artifacts_dir

    cp = MemorySaver()
    compiled = build_graph(checkpointer=cp, store=InMemoryStore())
    thread_id = f"eval_{task_spec['id']}_{uuid.uuid4().hex[:6]}"
    config = {"configurable": {"thread_id": thread_id}, "recursion_limit": 75}

    ws_tok = workspace_manager.active_workspace_ctx.set(str(workspace_path))
    tid_tok = active_thread_id_ctx.set(thread_id)

    t0 = time.monotonic()
    subagents_done: List[Dict[str, Any]] = []
    active_subagents = 0
    max_concurrent_subagents = 0
    max_dispatch_batch = 0
    tool_calls = 0
    tools_used: List[str] = []
    roles_used: List[str] = []
    shell_commands: List[str] = []
    verifier_tokens_dict: Optional[Dict[str, int]] = None
    final_reply = ""
    error_text: Optional[str] = None

    try:
        graph_inputs: Dict[str, Any] = {
            "messages": [HumanMessage(content=task_spec["prompt"])],
            "lead_model": model_id,
            "project_path": str(workspace_path),
            "project_name": workspace_path.name,
            "project_rules": "",
            "verify_citations": bool(task_spec.get("verify_citations", True)),
        }
        for mode, payload in compiled.stream(
            graph_inputs,
            config=config,
            stream_mode=["updates", "custom"],
        ):
            if mode == "custom" and isinstance(payload, dict):
                ev = payload.get("event")
                if ev == "subagent_start":
                    active_subagents += 1
                    max_concurrent_subagents = max(max_concurrent_subagents, active_subagents)
                    role = str(payload.get("role") or "").strip()
                    if role:
                        roles_used.append(role)
                elif ev == "subagent_done":
                    active_subagents = max(0, active_subagents - 1)
                    subagents_done.append(payload)
                    role = str(payload.get("role") or "").strip()
                    if role and role not in roles_used:
                        roles_used.append(role)
                elif ev == "subagent_tool":
                    status = str(payload.get("status") or "")
                    t_name = str(payload.get("tool") or "").strip()
                    if status == "running" and t_name == "run_terminal_command":
                        shell_commands.append(str(payload.get("preview") or ""))
                    elif status in ("completed", "error"):
                        tool_calls += 1
                        if t_name:
                            tools_used.append(t_name)
                elif ev == "verifier_done":
                    toks = payload.get("tokens")
                    if isinstance(toks, dict):
                        verifier_tokens_dict = toks
                elif ev == "model_error":
                    error_text = str(payload.get("error") or "model_error")
            elif mode == "updates" and isinstance(payload, dict):
                for node_name, out in payload.items():
                    if not isinstance(out, dict):
                        continue
                    if node_name == "prepare_dispatch":
                        pending = out.get("pending_subagent_tasks") or []
                        if isinstance(pending, list):
                            max_dispatch_batch = max(max_dispatch_batch, len(pending))
                    elif node_name == "lead_tools":
                        tool_calls += len(out.get("messages") or [])
                    elif node_name in ("lead_agent", "citation_verifier") and out.get("final_draft"):
                        final_reply = str(out["final_draft"]).strip()
    except Exception as err:
        error_text = str(err)
    finally:
        workspace_manager.active_workspace_ctx.reset(ws_tok)
        active_thread_id_ctx.reset(tid_tok)
        # Clean up temporary eval thread artifacts
        try:
            shutil.rmtree(get_thread_artifacts_dir(thread_id), ignore_errors=True)
        except Exception:
            pass

    latency_s = round(time.monotonic() - t0, 2)
    state_after = cp.get(config)
    vals = state_after.get("channel_values", {}) if isinstance(state_after, dict) else {}
    msgs = vals.get("messages", [])
    sub_toks = [t for t in (vals.get("subagent_tokens") or []) if isinstance(t, dict)]
    tokens = extract_or_estimate_tokens(
        msgs,
        0,
        prompt_text=task_spec["prompt"],
        reply_text=final_reply,
        subagent_tokens=sub_toks,
        verifier_tokens=verifier_tokens_dict,
    )

    budget_reached_count = sum(1 for s in subagents_done if str(s.get("status") or "") == "budget_reached")
    ver_total = int((verifier_tokens_dict or {}).get("total") or 0)

    return {
        "model": model_id,
        "reply": final_reply,
        "subagents_spawned": len(subagents_done),
        "parallel_fanout": max(max_dispatch_batch, max_concurrent_subagents),
        "budget_reached_count": budget_reached_count,
        "tool_calls": tool_calls,
        "tools_used": list(dict.fromkeys(tools_used)),
        "roles_used": roles_used,
        "shell_commands": shell_commands,
        "latency_s": latency_s,
        "input_tokens": tokens["input"],
        "output_tokens": tokens["output"],
        "verifier_tokens": ver_total,
        "error": error_text,
    }


def render_markdown_report(summary: Dict[str, Any]) -> str:
    mode_label = "dry-run (offline)" if summary.get("dry_run") else "live (9Router)"
    lines = [
        "# Bludai v3 Multi-Agent Trajectory Eval Report",
        "",
        f"- **Generated:** {summary['generated_at']}",
        f"- **Mode:** {mode_label}",
        f"- **Models:** {', '.join(summary['models'])}",
        f"- **Tasks:** {', '.join(summary['tasks'])}",
        f"- **Pass Rate:** {summary['passed']}/{summary['total']} ({summary['pass_rate_pct']}%)",
        "",
        "| Model | Task | Pass | Subagents | Fan-out | Budget Hits | Tools | Latency (s) | In Tok | Out Tok | Verifier Tok | Notes |",
        "| --- | --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | --- |",
    ]
    for r in summary["results"]:
        mark = "PASS" if r["pass"] else "FAIL"
        notes = "; ".join(r.get("failure_reasons") or []) or "ok"
        lines.append(
            f"| `{r['model']}` | `{r['task_id']}` | {mark} | {r['subagents_spawned']} | "
            f"{r['parallel_fanout']} | {r['budget_reached_count']} | {r['tool_calls']} | "
            f"{r['latency_s']:.2f} | {r['input_tokens']} | {r['output_tokens']} | "
            f"{r['verifier_tokens']} | {notes} |"
        )
    lines.append("")
    return "\n".join(lines)


def parse_tasks_arg(raw: str) -> List[str]:
    clean = (raw or "all").strip().lower()
    if clean == "all":
        return list(TASK_ORDER)
    selected: List[str] = []
    for part in clean.split(","):
        tid = part.strip()
        if not tid:
            continue
        if tid not in EVAL_TASKS:
            raise ValueError(f"Unknown eval task '{tid}'. Valid tasks: {', '.join(TASK_ORDER)}")
        if tid not in selected:
            selected.append(tid)
    if not selected:
        raise ValueError("No valid eval tasks selected.")
    return selected


def run_eval_suite(
    *,
    models: Sequence[str],
    task_ids: Sequence[str],
    dry_run: bool = False,
) -> Dict[str, Any]:
    results: List[Dict[str, Any]] = []
    for model_id in models:
        for tid in task_ids:
            spec = EVAL_TASKS[tid]
            fixture_ws = create_fixture_workspace()
            try:
                if dry_run:
                    metrics = _simulate_dry_run_metrics(tid, model_id)
                else:
                    metrics = run_live_task(spec, model_id=model_id, workspace_path=fixture_ws)
                results.append(score_trajectory(spec, metrics))
            finally:
                shutil.rmtree(fixture_ws, ignore_errors=True)

    total = len(results)
    passed = sum(1 for r in results if r["pass"])
    pass_rate = round((passed / total) * 100.0, 1) if total else 0.0
    return {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "dry_run": dry_run,
        "models": list(models),
        "tasks": list(task_ids),
        "total": total,
        "passed": passed,
        "pass_rate_pct": pass_rate,
        "results": results,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Bludai v3 Multi-Agent Trajectory Eval CLI")
    parser.add_argument(
        "--models",
        default="",
        help="Comma-separated model IDs (e.g. ag/gemini-4-hydrogen-low,ag/gemini-4-hydrogen).",
    )
    parser.add_argument(
        "--tasks",
        default="all",
        help="Task IDs: 'all' or comma-separated subset of direct,lookup,parallel,git_review,web_cite.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Verify fixture creation, objective scoring, and report generation offline with zero API calls.",
    )
    parser.add_argument(
        "--out",
        default="",
        help="Optional output report path (.md for Markdown table, .json for JSON).",
    )
    args = parser.parse_args(argv)

    try:
        task_ids = parse_tasks_arg(args.tasks)
    except ValueError as err:
        print(f"Error: {err}", file=sys.stderr)
        return 2

    raw_models = [m.strip() for m in (args.models or "").split(",") if m.strip()]
    if not raw_models:
        if args.dry_run:
            raw_models = ["ag/gemini-4-hydrogen-low"]
        else:
            from bludai.core.settings_manager import settings_manager

            default_m = str(settings_manager.get_settings().get("default_model") or "ag/gemini-4-hydrogen-low").strip()
            raw_models = [default_m]

    summary = run_eval_suite(models=raw_models, task_ids=task_ids, dry_run=bool(args.dry_run))

    if args.out:
        out_path = Path(args.out)
        if not out_path.is_absolute():
            out_path = (REPO_ROOT / out_path).resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if out_path.suffix.lower() == ".json":
            out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        else:
            out_path.write_text(render_markdown_report(summary), encoding="utf-8")

    print(json.dumps(summary, indent=2))
    return 0 if summary["passed"] == summary["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
