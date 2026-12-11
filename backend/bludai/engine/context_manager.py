from __future__ import annotations

import re
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

from bludai.core.path_sanitizer import safe_join_and_resolve
from bludai.schemas.agent_config import ContextPolicy
from bludai.schemas.contracts import SourceRef, TaskPayload, TaskResult, TaskStatus
from bludai.tools.artifact_tools import get_thread_artifacts_dir

_SAFE_LABEL_RE = re.compile(r"[^a-zA-Z0-9._-]+")


def build_task_payload(
    *,
    parent_agent_id: str,
    target_agent_id: str,
    objective: str,
    boundaries: str = "",
    expected_output: str = "Concise structured summary with exact URLs or file:line citations",
    context_artifacts: Optional[List[str]] = None,
    context_notes: str = "",
    max_tool_calls: int = 8,
    delegation_depth: int = 1,
    task_id: Optional[str] = None,
) -> TaskPayload:
    """Build a strictly scoped TaskPayload preventing raw parent history leaks into isolated subagents."""
    kwargs: Dict[str, Any] = {
        "parent_agent_id": parent_agent_id,
        "target_agent_id": target_agent_id,
        "objective": objective,
        "boundaries": boundaries,
        "expected_output": expected_output,
        "context_artifacts": list(context_artifacts or []),
        "context_notes": (context_notes or "")[:4000],
        "max_tool_calls": max(1, min(int(max_tool_calls), 30)),
        "delegation_depth": max(0, min(int(delegation_depth), 5)),
    }
    if task_id:
        kwargs["task_id"] = task_id
    return TaskPayload(**kwargs)


def format_task_prompt(payload: TaskPayload) -> str:
    """Render a structured, isolated user prompt from a TaskPayload."""
    sections = [f"## Objective\n{payload.objective}"]
    if payload.boundaries:
        sections.append(f"## Scope & Boundaries\n{payload.boundaries}")
    if payload.expected_output:
        sections.append(f"## Expected Output Format\n{payload.expected_output}")
    if payload.context_artifacts:
        art_lines = "\n".join(f"- `{a}`" for a in payload.context_artifacts)
        sections.append(f"## Referenced Artifacts\nInspect with `read_artifact` if full detail is needed:\n{art_lines}")
    if payload.context_notes:
        sections.append(f"## Background Notes\n{payload.context_notes}")
    return "\n\n".join(sections)


def maybe_offload_output(
    text: str,
    *,
    context_policy: ContextPolicy,
    thread_id: Optional[str] = None,
    label: str = "output",
    preview_chars: int = 1000,
) -> Tuple[str, Optional[str]]:
    """
    When `context_policy.offload_raw_outputs_to_artifacts` is enabled and `text` exceeds
    `offload_threshold_chars`, persist the full raw content to the thread's artifact scratchpad
    and return `(compact_summary, "artifact://<filename>")`.
    """
    raw = text or ""
    if not context_policy.offload_raw_outputs_to_artifacts:
        return raw, None
    if len(raw) <= context_policy.offload_threshold_chars:
        return raw, None

    safe_label = _SAFE_LABEL_RE.sub("_", (label or "output").strip()).strip("._-") or "output"
    filename = f"offload_{safe_label[:40]}_{uuid.uuid4().hex[:8]}.md"

    try:
        thread_dir = get_thread_artifacts_dir(thread_id)
        target = safe_join_and_resolve(thread_dir, filename)
        target.parent.mkdir(parents=True, exist_ok=True)
        encoded = raw.encode("utf-8")
        target.write_bytes(encoded)
        rel_name = target.relative_to(thread_dir).as_posix()
        artifact_uri = f"artifact://{rel_name}"
    except Exception:
        # Fail open: return raw text if scratchpad cannot be written
        return raw, None

    head_len = max(200, min(preview_chars, context_policy.offload_threshold_chars // 2))
    preview = raw[:head_len].rstrip()
    compact = (
        f"[Offloaded large {safe_label} ({len(raw):,} chars / {len(encoded):,} bytes) to `{artifact_uri}`]\n"
        f"Preview (first {len(preview):,} chars):\n"
        f"{preview}\n"
        f"...\n"
        f"Use `read_artifact(\"{rel_name}\")` to inspect full contents."
    )
    return compact, artifact_uri


def _coerce_sources(raw_sources: Iterable[Any]) -> List[SourceRef]:
    seen = set()
    out: List[SourceRef] = []
    for item in raw_sources:
        if isinstance(item, SourceRef):
            src = item
        elif isinstance(item, dict):
            ref = str(item.get("ref") or "").strip()
            if not ref:
                continue
            s_type = str(item.get("type") or "file").strip().lower()
            if s_type not in ("url", "file", "artifact"):
                s_type = "file"
            src = SourceRef(
                type=s_type,  # type: ignore[arg-type]
                ref=ref,
                title=str(item.get("title") or ref).strip(),
            )
        else:
            continue

        key = (src.type, src.ref)
        if key not in seen:
            seen.add(key)
            out.append(src)
    return out


def assemble_task_result(
    *,
    task_id: str,
    agent_id: str,
    role: str,
    objective: str,
    status: TaskStatus,
    summary: str,
    sources: Iterable[Any] = (),
    artifacts: Iterable[str] = (),
    tool_calls_used: int = 0,
    tokens: Optional[Dict[str, int]] = None,
    error: Optional[str] = None,
    context_policy: Optional[ContextPolicy] = None,
    thread_id: Optional[str] = None,
) -> TaskResult:
    """
    Assemble a deduplicated, schema-validated TaskResult, automatically offloading oversized
    summaries to thread artifacts when enabled by `context_policy`.
    """
    deduped_artifacts = list(dict.fromkeys(str(a).strip() for a in artifacts if str(a).strip()))
    final_summary = (summary or "").strip()

    if context_policy is not None and final_summary:
        compact_summary, offloaded_uri = maybe_offload_output(
            final_summary,
            context_policy=context_policy,
            thread_id=thread_id,
            label=f"{agent_id}_result",
        )
        if offloaded_uri:
            final_summary = compact_summary
            if offloaded_uri not in deduped_artifacts:
                deduped_artifacts.append(offloaded_uri)

    return TaskResult(
        task_id=task_id,
        agent_id=agent_id,
        role=role,
        objective=objective,
        status=status,
        summary=final_summary,
        sources=_coerce_sources(sources),
        artifacts=deduped_artifacts,
        tool_calls_used=max(0, int(tool_calls_used)),
        tokens=dict(tokens or {"input": 0, "output": 0, "total": 0}),
        error=error,
    )
