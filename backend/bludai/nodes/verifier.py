from typing import Any, Dict, List, Optional

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.runnables.config import RunnableConfig

from bludai.core.llm_client import get_llm_client
from bludai.core.run_manager import run_manager
from bludai.core.state import AgentState
from bludai.core.telemetry import emit_semantic_event
from bludai.nodes.supervisor import extract_think_blocks
from bludai.nodes.worker import (
    _content_to_text,
    _dedupe_list,
    _dedupe_sources,
    _emit_stream,
    _get_stream_writer_safe,
    _resolve_subagent_model,
)


def _format_sources_block(sources: List[Dict[str, str]], artifacts: List[str]) -> str:
    lines: List[str] = ["[TOOL-VERIFIED SOURCES]"]
    for idx, src in enumerate(sources, start=1):
        s_type = src.get("type", "ref")
        ref = src.get("ref", "")
        title = src.get("title") or ref
        if s_type == "url":
            lines.append(f"{idx}. [URL] {title} — {ref}")
        else:
            lines.append(f"{idx}. [FILE] `{ref}` ({title})")
    if artifacts:
        lines.append("\n[GENERATED ARTIFACTS]")
        for art in artifacts:
            lines.append(f"- `{art}`")
    return "\n".join(lines)


def citation_verifier_node(state: AgentState, config: Optional[RunnableConfig] = None) -> Dict[str, Any]:
    """
    Lightweight Citation & Grounding Verifier (Anthropic CitationAgent pattern).
    Validates the Lead Agent's final draft strictly against tool-retrieved sources
    and fails open on cancellation or LLM errors so answers are never lost.
    """
    cfg_configurable = (config or {}).get("configurable", {}) if isinstance(config, dict) else {}
    thread_id = str(cfg_configurable.get("thread_id") or "default")
    writer = _get_stream_writer_safe()

    final_draft = str(state.get("final_draft") or "").strip()
    sources = _dedupe_sources(list(state.get("collected_sources") or []))
    artifacts = _dedupe_list(list(state.get("artifacts") or []))

    if not state.get("verify_citations") or not final_draft or not sources:
        return {"needs_verification": False}

    cancel_event = cfg_configurable.get("cancel_event") or run_manager.get_cancel_event(thread_id)
    if cancel_event and cancel_event.is_set():
        _emit_stream(
            writer,
            {
                "event": "verifier_done",
                "status": "skipped",
                "sources_checked": 0,
                "summary": "Citation verification skipped (execution cancelled).",
            },
        )
        return {"needs_verification": False}

    _emit_stream(
        writer,
        {
            "event": "verifier_start",
            "sources_count": len(sources),
        },
    )

    system_prompt = (
        "You are Bludai's Citation & Grounding Verifier.\n"
        "Review the Lead Agent's draft answer strictly against the provided tool-verified sources and artifacts.\n\n"
        "Rules:\n"
        "1. Add or verify inline citations matching ONLY the provided sources: use `[Title](url)` for web URLs "
        "and backticked `` `filepath:L10-L20` `` for code files.\n"
        "2. Never invent URLs, file paths, or line numbers not present in the provided source list.\n"
        "3. Flag clearly as `(unverified)` or remove any concrete factual/code claim that contradicts or lacks "
        "backing in the retrieved sources.\n"
        "4. Preserve the draft's structure, technical depth, and code blocks faithfully.\n"
        "5. Ensure a concise `### Sources & Artifacts` footer is included at the end if not already present.\n"
        "6. Output ONLY the verified final answer with no meta-commentary preamble."
    )

    user_prompt = (
        f"{_format_sources_block(sources, artifacts)}\n\n"
        f"[DRAFT ANSWER TO VERIFY]\n{final_draft}"
    )

    try:
        model_id = _resolve_subagent_model({"name": "Verifier"})
        llm = get_llm_client(role="Verifier", model_id=model_id, temperature=0.0)
        response = llm.invoke(
            [
                SystemMessage(content=system_prompt),
                HumanMessage(content=user_prompt),
            ]
        )
        raw_verified = _content_to_text(getattr(response, "content", "")).strip()
        verified_text, _ = extract_think_blocks(raw_verified)
        if not verified_text:
            raise ValueError("Verifier model returned empty response.")
    except Exception as err:
        summary = f"Verifier failed open (original draft preserved): {err}"
        _emit_stream(
            writer,
            {
                "event": "verifier_done",
                "status": "error",
                "sources_checked": len(sources),
                "summary": summary,
            },
        )
        emit_semantic_event(
            thread_id=thread_id,
            event_type="verifier_error",
            node="citation_verifier",
            content=summary,
            metadata={"sources_count": len(sources)},
        )
        return {"needs_verification": False}

    summary = f"Verified citations against {len(sources)} retrieved source(s)."
    _emit_stream(
        writer,
        {
            "event": "verifier_done",
            "status": "completed",
            "sources_checked": len(sources),
            "summary": summary,
        },
    )
    emit_semantic_event(
        thread_id=thread_id,
        event_type="verifier_complete",
        node="citation_verifier",
        content=summary,
        metadata={"sources_checked": len(sources)},
    )

    verified_msg = AIMessage(
        content=verified_text,
        additional_kwargs={"agent": "Verifier", "verified": True},
        response_metadata=dict(getattr(response, "response_metadata", {}) or {}),
        usage_metadata=getattr(response, "usage_metadata", None),
    )

    return {
        "final_draft": verified_text,
        "needs_verification": False,
        "messages": [verified_msg],
    }
