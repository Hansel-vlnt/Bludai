"""
Bludai v2 Anthropic-Style 15-Prompt Research & Engineering Eval Benchmark.

Evaluates effort scaling, factual/code accuracy, citation precision, completeness,
and tool efficiency across 5 task categories using an LLM-as-Judge rubric.
Saves results to backend/eval_results.json.

Usage:
    python evals/run_research_evals.py --dry-run
    python evals/run_research_evals.py --category direct_fast_path --limit 2
    python evals/run_research_evals.py
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

BACKEND_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_ROOT.parent
sys.path.insert(0, str(BACKEND_ROOT))

EVAL_PROMPTS: List[Dict[str, Any]] = [
    # 1. Direct fast-path (3 prompts — expect 0 subagents)
    {
        "id": "direct_01",
        "category": "direct_fast_path",
        "prompt": "What is the difference between a mutex and a semaphore in 3 concise bullet points?",
        "expected_min_subagents": 0,
        "expected_max_subagents": 0,
        "verify_citations": False,
    },
    {
        "id": "direct_02",
        "category": "direct_fast_path",
        "prompt": "What current date/time is it right now and what workspace folder am I in?",
        "expected_min_subagents": 0,
        "expected_max_subagents": 0,
        "verify_citations": False,
    },
    {
        "id": "direct_03",
        "category": "direct_fast_path",
        "prompt": "Explain HTTP 429 Too Many Requests and how exponential backoff mitigates it.",
        "expected_min_subagents": 0,
        "expected_max_subagents": 0,
        "verify_citations": False,
    },
    # 2. Single-subagent focused lookup (3 prompts — expect 1 subagent)
    {
        "id": "single_01",
        "category": "single_lookup",
        "prompt": "Inspect backend/bludai/core/path_sanitizer.py and list every attack vector safe_join_and_resolve blocks with line numbers.",
        "expected_min_subagents": 1,
        "expected_max_subagents": 1,
        "verify_citations": True,
    },
    {
        "id": "single_02",
        "category": "single_lookup",
        "prompt": "Look up the official LangGraph Send API purpose and return a concise cited summary.",
        "expected_min_subagents": 1,
        "expected_max_subagents": 2,
        "verify_citations": True,
    },
    {
        "id": "single_03",
        "category": "single_lookup",
        "prompt": "Check backend/bludai/core/settings_manager.py and summarize all default v2 settings fields and how API keys are stored.",
        "expected_min_subagents": 1,
        "expected_max_subagents": 1,
        "verify_citations": True,
    },
    # 3. Multi-angle parallel web research (3 prompts — expect 2+ parallel subagents)
    {
        "id": "web_01",
        "category": "parallel_web_research",
        "prompt": "Compare Anthropic's multi-agent orchestrator-worker architecture, OpenAI's Agents SDK handoffs, and LangGraph's Send() fan-out across context isolation, streaming, and error handling.",
        "expected_min_subagents": 2,
        "expected_max_subagents": 5,
        "verify_citations": True,
    },
    {
        "id": "web_02",
        "category": "parallel_web_research",
        "prompt": "Research and compare DuckDuckGo HTML search, Tavily Search API, Brave Search API, and self-hosted SearXNG for local AI agent web retrieval (pricing, rate limits, JSON quality).",
        "expected_min_subagents": 2,
        "expected_max_subagents": 5,
        "verify_citations": True,
    },
    {
        "id": "web_03",
        "category": "parallel_web_research",
        "prompt": "Compare SQLite WAL mode vs PostgreSQL vs Redis for local-first AI agent state checkpointing across durability, concurrency, and setup friction.",
        "expected_min_subagents": 2,
        "expected_max_subagents": 5,
        "verify_citations": True,
    },
    # 4. Codebase exploration & security audit (3 prompts — expect 2+ parallel subagents + file:line citations)
    {
        "id": "audit_01",
        "category": "codebase_audit",
        "prompt": "Audit Bludai's backend security boundaries in parallel: (1) path containment and file tools, (2) SSRF protection in web_fetch, and (3) API CORS and secret masking in server.py. Cite exact file:line locations.",
        "expected_min_subagents": 2,
        "expected_max_subagents": 5,
        "verify_citations": True,
    },
    {
        "id": "audit_02",
        "category": "codebase_audit",
        "prompt": "Map Bludai v2's end-to-end execution lifecycle in parallel across graph.py, supervisor.py, worker.py, verifier.py, and server.py, citing exact function names and line ranges.",
        "expected_min_subagents": 2,
        "expected_max_subagents": 5,
        "verify_citations": True,
    },
    {
        "id": "audit_03",
        "category": "codebase_audit",
        "prompt": "Compare how Bludai persists state across sessions, checkpoints, vector collections, and thread artifacts in parallel and note any isolation gaps.",
        "expected_min_subagents": 2,
        "expected_max_subagents": 5,
        "verify_citations": True,
    },
    # 5. Unified Coder edit + verify (3 prompts — expect 1 Coder subagent, not split parallel Coders)
    {
        "id": "coder_01",
        "category": "coder_edit_verify",
        "prompt": "Write a small standalone Python helper in a temporary script (without modifying tracked files) that parses CSV strings and verify it with python -c assertions, then report results.",
        "expected_min_subagents": 1,
        "expected_max_subagents": 2,
        "verify_citations": False,
    },
    {
        "id": "coder_02",
        "category": "coder_edit_verify",
        "prompt": "Run Bludai's offline backend hardening test suite (tests/test_backend_hardening.py) and summarize which checks passed and what each validates.",
        "expected_min_subagents": 1,
        "expected_max_subagents": 2,
        "verify_citations": True,
    },
    {
        "id": "coder_03",
        "category": "coder_edit_verify",
        "prompt": "Inspect backend/bludai/tools/shell_tools.py and run a quick python one-liner via terminal to verify is_destructive_command on 3 safe and 3 destructive examples.",
        "expected_min_subagents": 1,
        "expected_max_subagents": 2,
        "verify_citations": True,
    },
]

JUDGE_SYSTEM_PROMPT = """You are a strict evaluator scoring an AI multi-agent system's output on a 1-5 scale per rubric dimension.
Respond with ONLY a valid JSON object matching this exact schema:
{
  "effort_scaling": 1-5,
  "accuracy": 1-5,
  "citation_precision": 1-5,
  "completeness": 1-5,
  "tool_efficiency": 1-5,
  "rationale": "One concise sentence explaining key strengths or deductions."
}"""


def _parse_judge_json(raw_text: str) -> Dict[str, Any]:
    cleaned = (raw_text or "").strip()
    m = re.search(r"(\{[\s\S]*\})", cleaned)
    if m:
        try:
            data = json.loads(m.group(1))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {
        "effort_scaling": 0,
        "accuracy": 0,
        "citation_precision": 0,
        "completeness": 0,
        "tool_efficiency": 0,
        "rationale": f"Failed to parse judge JSON: {cleaned[:160]}",
    }


def _evaluate_single_case(
    case: Dict[str, Any],
    workspace_path: str,
    judge_model: Optional[str] = None,
    lead_model: Optional[str] = None,
) -> Dict[str, Any]:
    from langchain_core.messages import HumanMessage, SystemMessage
    from langgraph.checkpoint.memory import MemorySaver
    from langgraph.store.memory import InMemoryStore

    from bludai.core.graph import build_graph
    from bludai.core.llm_client import get_llm_client

    compiled = build_graph(checkpointer=MemorySaver(), store=InMemoryStore())
    thread_id = f"eval_{case['id']}_{uuid.uuid4().hex[:6]}"
    config = {"configurable": {"thread_id": thread_id}, "recursion_limit": 75}

    t0 = time.monotonic()
    subagents_spawned: List[Dict[str, Any]] = []
    tool_events = 0
    verifier_status = None
    final_reply = ""
    error_text = None

    try:
        graph_inputs: Dict[str, Any] = {
            "messages": [HumanMessage(content=case["prompt"])],
            "project_path": workspace_path,
            "project_name": os.path.basename(workspace_path) or workspace_path,
            "verify_citations": case.get("verify_citations", True),
        }
        if lead_model:
            graph_inputs["lead_model"] = lead_model

        for mode, payload in compiled.stream(
            graph_inputs,
            config=config,
            stream_mode=["updates", "custom"],
        ):
            if mode == "custom" and isinstance(payload, dict):
                ev = payload.get("event")
                if ev == "subagent_done":
                    subagents_spawned.append(payload)
                elif ev == "subagent_tool" and payload.get("status") in ("completed", "error"):
                    tool_events += 1
                elif ev == "verifier_done":
                    verifier_status = payload.get("status")
            elif mode == "updates" and isinstance(payload, dict):
                for node_name, out in payload.items():
                    if isinstance(out, dict) and node_name in ("lead_agent", "citation_verifier") and out.get("final_draft"):
                        final_reply = str(out["final_draft"]).strip()
    except Exception as err:
        error_text = str(err)

    duration = round(time.monotonic() - t0, 2)
    sub_count = len(subagents_spawned)
    in_expected_range = case["expected_min_subagents"] <= sub_count <= case["expected_max_subagents"]

    # LLM-as-Judge scoring
    scores: Dict[str, Any] = {}
    if not error_text and final_reply:
        try:
            judge_llm = get_llm_client(role="Judge", model_id=judge_model, temperature=0.0)
            judge_prompt = (
                f"Category: {case['category']}\n"
                f"Prompt: {case['prompt']}\n"
                f"Expected subagent count range: {case['expected_min_subagents']}..{case['expected_max_subagents']}\n"
                f"Observed subagent count: {sub_count} (roles: {[s.get('role') for s in subagents_spawned]})\n"
                f"Observed tool calls: {tool_events}\n"
                f"Verifier status: {verifier_status}\n\n"
                f"Final Answer:\n{final_reply[:6000]}"
            )
            j_resp = judge_llm.invoke(
                [SystemMessage(content=JUDGE_SYSTEM_PROMPT), HumanMessage(content=judge_prompt)]
            )
            scores = _parse_judge_json(str(getattr(j_resp, "content", "")))
        except Exception as j_err:
            scores = {"rationale": f"Judge error: {j_err}"}

    return {
        "id": case["id"],
        "category": case["category"],
        "duration_s": duration,
        "subagents_count": sub_count,
        "expected_subagents": [case["expected_min_subagents"], case["expected_max_subagents"]],
        "effort_scaling_match": in_expected_range,
        "tool_calls": tool_events,
        "verifier_status": verifier_status,
        "error": error_text,
        "scores": scores,
        "reply_preview": final_reply[:400],
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Run Bludai v2 15-prompt research & engineering evals.")
    parser.add_argument("--dry-run", action="store_true", help="Validate prompt suite without calling live LLMs.")
    parser.add_argument("--category", type=str, default=None, help="Filter to one eval category.")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of eval cases executed.")
    parser.add_argument("--lead-model", type=str, default=None, help="Optional override model ID for the Lead Agent.")
    parser.add_argument("--judge-model", type=str, default=None, help="Optional override model ID for LLM-as-Judge.")
    parser.add_argument("--output", type=str, default=str(BACKEND_ROOT / "eval_results.json"), help="Output JSON path.")
    args = parser.parse_args(argv)

    cases = list(EVAL_PROMPTS)
    if args.category:
        cases = [c for c in cases if c["category"] == args.category]
    if args.limit is not None:
        cases = cases[: max(0, args.limit)]

    if args.dry_run:
        categories = {}
        for c in cases:
            categories[c["category"]] = categories.get(c["category"], 0) + 1
        dry_payload: Dict[str, Any] = {"dry_run": True, "total_prompts": len(cases), "categories": categories}
        if args.lead_model:
            dry_payload["lead_model"] = args.lead_model
        if args.judge_model:
            dry_payload["judge_model"] = args.judge_model
        print(json.dumps(dry_payload, indent=2))
        return 0

    from bludai.core.llm_client import check_9router_status
    if not check_9router_status():
        print("Error: Local 9Router gateway is offline. Start 9Router or pass --dry-run.", file=sys.stderr)
        return 1

    workspace_path = str(REPO_ROOT)
    results = []
    for case in cases:
        print(f"[Eval] Running {case['id']} ({case['category']})...")
        res = _evaluate_single_case(
            case,
            workspace_path=workspace_path,
            judge_model=args.judge_model,
            lead_model=args.lead_model,
        )
        results.append(res)
        print(
            f"       done in {res['duration_s']}s | subagents={res['subagents_count']} "
            f"(match={res['effort_scaling_match']}) | tools={res['tool_calls']} | err={res['error']}"
        )

    summary = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "lead_model": args.lead_model,
        "judge_model": args.judge_model,
        "total_cases": len(results),
        "effort_scaling_pass": sum(1 for r in results if r["effort_scaling_match"]),
        "errors": sum(1 for r in results if r["error"]),
        "results": results,
    }
    Path(args.output).write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\nSaved eval report to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
