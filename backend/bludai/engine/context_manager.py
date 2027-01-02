from __future__ import annotations

import json
import re
import uuid
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage

from bludai.core.path_sanitizer import safe_join_and_resolve
from bludai.schemas.agent_config import ContextPolicy
from bludai.schemas.contracts import SourceRef, TaskPayload, TaskResult, TaskStatus
from bludai.tools.artifact_tools import get_thread_artifacts_dir

_SAFE_LABEL_RE = re.compile(r"[^a-zA-Z0-9._-]+")
_ARTIFACT_URI_RE = re.compile(r"artifact://[^\s`'\"<>)\],]+")
_FILE_HEADER_RE = re.compile(r"\[File:\s*([^|\]]+?)\s*\|")
_FILE_LINE_CITE_RE = re.compile(r"`([A-Za-z0-9_./\\-]+\.[A-Za-z0-9]+(?::L\d+(?:-L?\d+)?)?)`")
_FILE_ARG_KEYS = ("filepath", "path", "file_path", "target_file")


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


def _msg_content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, dict) and "text" in item:
                parts.append(str(item["text"]))
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts)
    return str(content) if content is not None else ""


def _measure_messages_chars(messages: Sequence[BaseMessage]) -> int:
    total = 0
    for msg in messages:
        total += len(_msg_content_text(getattr(msg, "content", "")))
        t_calls = getattr(msg, "tool_calls", None)
        if t_calls:
            try:
                total += len(json.dumps(t_calls, default=str))
            except Exception:
                total += sum(len(str(tc)) for tc in t_calls)
    return total


def _group_atomic_message_units(messages: Sequence[BaseMessage]) -> List[List[BaseMessage]]:
    """
    Group non-system messages into atomic units so compaction NEVER splits an
    `AIMessage(tool_calls=...)` away from its paired `ToolMessage` responses.
    """
    units: List[List[BaseMessage]] = []
    idx = 0
    n = len(messages)
    while idx < n:
        msg = messages[idx]
        if isinstance(msg, AIMessage) and getattr(msg, "tool_calls", None):
            block: List[BaseMessage] = [msg]
            j = idx + 1
            while j < n and isinstance(messages[j], ToolMessage):
                block.append(messages[j])
                j += 1
            units.append(block)
            idx = j
            continue
        if isinstance(msg, ToolMessage):
            # Attach stray ToolMessage to previous unit if possible so it never starts a tail alone
            if units:
                units[-1].append(msg)
            idx += 1
            continue
        units.append([msg])
        idx += 1
    return units


def _extract_artifacts_and_files(messages: Sequence[BaseMessage]) -> Tuple[List[str], List[str]]:
    artifacts: List[str] = []
    files: List[str] = []
    seen_a = set()
    seen_f = set()

    def _add_artifact(uri: str) -> None:
        clean = uri.rstrip(".,;:!?")
        if clean and clean not in seen_a:
            seen_a.add(clean)
            artifacts.append(clean)

    def _add_file(fp: str) -> None:
        clean = fp.strip().replace("\\", "/")
        if clean and clean not in (".", "./") and clean not in seen_f:
            seen_f.add(clean)
            files.append(clean)

    for msg in messages:
        txt = _msg_content_text(getattr(msg, "content", ""))
        if txt:
            for uri in _ARTIFACT_URI_RE.findall(txt):
                _add_artifact(uri)
            for m in _FILE_HEADER_RE.finditer(txt):
                _add_file(m.group(1))
            for m in _FILE_LINE_CITE_RE.finditer(txt):
                ref = m.group(1)
                if not ref.startswith("artifact://"):
                    _add_file(ref)

        for tc in getattr(msg, "tool_calls", None) or []:
            if not isinstance(tc, dict):
                continue
            args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
            for key in _FILE_ARG_KEYS:
                val = args.get(key)
                if isinstance(val, str) and val.strip():
                    _add_file(val)
            for val in args.values():
                if isinstance(val, str):
                    for uri in _ARTIFACT_URI_RE.findall(val):
                        _add_artifact(uri)

    return artifacts, files


def _build_deterministic_digest(
    older_units: Sequence[Sequence[BaseMessage]],
    *,
    artifacts: Sequence[str],
    files: Sequence[str],
    max_digest_chars: int,
) -> str:
    lines: List[str] = [
        "[Compacted Earlier Conversation Context — older tool outputs and turns condensed to stay within context budget]"
    ]

    # Preserve initial user objective/prompt snippet prominently
    first_human_text = ""
    for unit in older_units:
        for m in unit:
            if isinstance(m, HumanMessage):
                first_human_text = _msg_content_text(m.content).strip()
                break
        if first_human_text:
            break
    if first_human_text:
        snippet = re.sub(r"\s+", " ", first_human_text)[:420]
        lines.append(f"Initial Request / Objective: {snippet}")

    summary_lines: List[str] = []
    for unit in older_units:
        lead_msg = unit[0]
        if isinstance(lead_msg, HumanMessage):
            txt = re.sub(r"\s+", " ", _msg_content_text(lead_msg.content)).strip()
            if txt and txt != first_human_text:
                summary_lines.append(f"- User: {txt[:220]}")
        elif isinstance(lead_msg, AIMessage) and getattr(lead_msg, "tool_calls", None):
            results_by_id = {
                getattr(tm, "tool_call_id", ""): _msg_content_text(tm.content)
                for tm in unit[1:]
                if isinstance(tm, ToolMessage)
            }
            step_parts: List[str] = []
            for tc in lead_msg.tool_calls or []:
                if not isinstance(tc, dict):
                    continue
                t_name = str(tc.get("name") or "tool")
                t_args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
                arg_hint = ""
                for k in ("filepath", "path", "query", "objective", "command", "url", "filename"):
                    if t_args.get(k):
                        arg_hint = f"{k}={str(t_args[k])[:60]}"
                        break
                res_txt = re.sub(r"\s+", " ", results_by_id.get(str(tc.get("id") or ""), "")).strip()
                res_hint = res_txt[:110] if res_txt else "ok"
                step_parts.append(f"{t_name}({arg_hint}) -> {res_hint}")
            if step_parts:
                summary_lines.append("- Tool Step: " + "; ".join(step_parts[:4]))
        elif isinstance(lead_msg, AIMessage):
            txt = re.sub(r"\s+", " ", _msg_content_text(lead_msg.content)).strip()
            if txt:
                summary_lines.append(f"- Assistant: {txt[:220]}")

    # Reserve room for mandatory artifact & file lists so artifact:// URIs are NEVER dropped
    tail_sections: List[str] = []
    if artifacts:
        tail_sections.append("Preserved Artifacts:\n" + "\n".join(f"- `{u}`" for u in artifacts))
    if files:
        tail_sections.append("Files Referenced / Touched:\n" + "\n".join(f"- `{f}`" for f in files[:30]))
    tail_block = "\n\n".join(tail_sections)

    body_budget = max(400, max_digest_chars - len("\n".join(lines)) - len(tail_block) - 40)
    kept_summary: List[str] = []
    used = 0
    for sl in summary_lines:
        if used + len(sl) + 1 > body_budget:
            kept_summary.append(f"- ... ({len(summary_lines) - len(kept_summary)} additional earlier step(s) condensed)")
            break
        kept_summary.append(sl)
        used += len(sl) + 1

    if kept_summary:
        lines.append("Earlier Steps:\n" + "\n".join(kept_summary))
    if tail_block:
        lines.append(tail_block)
    return "\n\n".join(lines)


def compact_messages_if_needed(
    messages: Sequence[BaseMessage],
    *,
    max_chars: int = 48000,
    keep_recent: int = 6,
    summarizer: Optional[Callable[[List[BaseMessage]], str]] = None,
) -> List[BaseMessage]:
    """
    Rolling context compaction for long worker loops and multi-turn supervisor threads.
    - Leaves leading `SystemMessage`s untouched (preserving prompt cache prefixes).
    - No-op when non-system message history is within `max_chars`.
    - Collapses older atomic units into a compact digest while keeping at least `keep_recent`
      trailing messages verbatim and NEVER breaking `AIMessage(tool_calls)` -> `ToolMessage` pairing.
    - Preserves all `artifact://` URIs and touched/referenced file paths from collapsed turns.
    """
    msg_list = list(messages or [])
    if not msg_list:
        return msg_list

    split_sys = 0
    while split_sys < len(msg_list) and isinstance(msg_list[split_sys], SystemMessage):
        split_sys += 1

    system_msgs = msg_list[:split_sys]
    non_system = msg_list[split_sys:]

    if not non_system or _measure_messages_chars(non_system) <= max(500, int(max_chars)):
        return msg_list

    units = _group_atomic_message_units(non_system)
    if len(units) <= 1:
        return msg_list

    target_recent = max(1, int(keep_recent))
    recent_units: List[List[BaseMessage]] = []
    recent_count = 0
    split_unit_idx = len(units)
    for idx in range(len(units) - 1, -1, -1):
        recent_units.append(units[idx])
        recent_count += len(units[idx])
        split_unit_idx = idx
        if recent_count >= target_recent:
            break
    recent_units.reverse()

    older_units = units[:split_unit_idx]
    if not older_units:
        return msg_list

    older_flat = [m for unit in older_units for m in unit]
    recent_flat = [m for unit in recent_units for m in unit]

    artifacts, files = _extract_artifacts_and_files(older_flat)
    max_digest_chars = min(6000, max(1200, int(max_chars) // 4))

    digest_text = ""
    if callable(summarizer):
        try:
            custom_summary = str(summarizer(older_flat) or "").strip()
            if custom_summary:
                digest_text = f"[Compacted Earlier Conversation Context]\n{custom_summary}"
                missing_arts = [u for u in artifacts if u not in digest_text]
                if missing_arts:
                    digest_text += "\n\nPreserved Artifacts:\n" + "\n".join(f"- `{u}`" for u in missing_arts)
                missing_files = [f for f in files[:20] if f not in digest_text]
                if missing_files:
                    digest_text += "\n\nFiles Referenced / Touched:\n" + "\n".join(f"- `{f}`" for f in missing_files)
        except Exception:
            digest_text = ""

    if not digest_text:
        digest_text = _build_deterministic_digest(
            older_units,
            artifacts=artifacts,
            files=files,
            max_digest_chars=max_digest_chars,
        )

    # Maintain strict user/assistant alternation across OpenAI, Anthropic, and Gemini APIs:
    # - Always lead non-system history with HumanMessage(digest_text)
    # - If the verbatim recent tail also begins with HumanMessage, bridge with a compact AIMessage
    bridge: List[BaseMessage] = [HumanMessage(content=digest_text)]
    if recent_flat and isinstance(recent_flat[0], HumanMessage):
        bridge.append(AIMessage(content="Understood. Continuing with the compacted context."))

    return system_msgs + bridge + recent_flat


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
    files_touched: Iterable[str] = (),
    unresolved_issues: Iterable[str] = (),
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
    deduped_files = list(dict.fromkeys(str(f).strip() for f in files_touched if str(f).strip()))
    deduped_issues = list(dict.fromkeys(str(i).strip() for i in unresolved_issues if str(i).strip()))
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
        files_touched=deduped_files,
        unresolved_issues=deduped_issues,
        tool_calls_used=max(0, int(tool_calls_used)),
        tokens=dict(tokens or {"input": 0, "output": 0, "total": 0}),
        error=error,
    )
