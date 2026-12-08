import json
import re
import threading
import uuid
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables.config import RunnableConfig
from langgraph.errors import GraphInterrupt

from bludai.core.agent_manager import agent_manager
from bludai.core.llm_client import get_llm_client
from bludai.core.models_manager import models_manager
from bludai.core.run_manager import run_manager
from bludai.core.settings_manager import settings_manager
from bludai.core.state import SubagentReport
from bludai.core.telemetry import emit_semantic_event
from bludai.core.workspace_manager import workspace_manager
from bludai.tools.artifact_tools import active_thread_id_ctx
from bludai.tools.registry import resolve_tools

# ponytail: in-memory pause cache avoids duplicate LLM turns/edits when resuming a mid-loop
# LangGraph interrupt(). Ceiling: lost on full process restart, falling back to re-running the subagent.
_pause_lock = threading.Lock()
_paused_subagent_state: Dict[Tuple[str, str], Dict[str, Any]] = {}

_TOOL_JSON_START_RE = re.compile(
    r'\{\s*"name"\s*:\s*"([a-zA-Z0-9_]+)"\s*,\s*"arguments"\s*:',
    re.DOTALL,
)


def _content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and "text" in item:
                parts.append(str(item["text"]))
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts)
    return str(content) if content is not None else ""


def extract_fallback_tool_calls(
    content_str: str,
    allowed_names: Optional[Set[str]] = None,
) -> List[Dict[str, Any]]:
    """
    Extracts tool calls emitted as <tool_call> XML blocks or strict
    {"name": "...", "arguments": {...}} JSON objects by models lacking native tool calling.
    Uses JSONDecoder.raw_decode so nested tool payloads (e.g. spawn_subagents) parse cleanly.
    """
    if not content_str:
        return []

    tool_calls: List[Dict[str, Any]] = []
    decoder = json.JSONDecoder()

    # 1. XML style: <tool_call>...</tool_call>
    xml_matches = re.finditer(r"<tool_call>\s*([\s\S]*?)\s*</tool_call>", content_str)
    for idx, match in enumerate(xml_matches):
        inner = match.group(1).strip()
        tool_name = ""
        args: Dict[str, Any] = {}

        if inner.startswith("{"):
            try:
                parsed, _ = decoder.raw_decode(inner)
                if isinstance(parsed, dict) and isinstance(parsed.get("name"), str):
                    tool_name = parsed["name"].strip()
                    raw_args = parsed.get("arguments", parsed.get("args", {}))
                    if isinstance(raw_args, dict):
                        args = raw_args
            except Exception:
                pass
        else:
            name_match = re.match(r"^([a-zA-Z0-9_]+)\s*([\s\S]*)$", inner)
            if name_match:
                tool_name = name_match.group(1).strip()
                body = name_match.group(2).strip()
                if body.startswith("{"):
                    try:
                        parsed, _ = decoder.raw_decode(body)
                        if isinstance(parsed, dict):
                            args = parsed
                    except Exception:
                        pass
                if not args:
                    kv_matches = re.findall(
                        r"<arg_key>\s*(.*?)\s*</arg_key>\s*<arg_value>\s*([\s\S]*?)\s*</arg_value>",
                        body,
                    )
                    for k, v in kv_matches:
                        val = v.strip()
                        try:
                            args[k.strip()] = json.loads(val)
                        except Exception:
                            args[k.strip()] = val

        if tool_name and (allowed_names is None or tool_name in allowed_names):
            tool_calls.append(
                {
                    "name": tool_name,
                    "args": args,
                    "id": f"call_xml_{idx}_{uuid.uuid4().hex[:8]}",
                    "type": "tool_call",
                }
            )

    # 2. Strict JSON style: {"name": "<tool>", "arguments": {...}}
    if not tool_calls:
        pos = 0
        idx = 0
        while pos < len(content_str):
            m = _TOOL_JSON_START_RE.search(content_str, pos)
            if not m:
                break
            try:
                parsed, end_idx = decoder.raw_decode(content_str, m.start())
                pos = max(end_idx, m.end())
                if isinstance(parsed, dict) and isinstance(parsed.get("name"), str) and isinstance(parsed.get("arguments"), dict):
                    tool_name = parsed["name"].strip()
                    if allowed_names is None or tool_name in allowed_names:
                        tool_calls.append(
                            {
                                "name": tool_name,
                                "args": parsed["arguments"],
                                "id": f"call_json_{idx}_{uuid.uuid4().hex[:8]}",
                                "type": "tool_call",
                            }
                        )
                        idx += 1
            except Exception:
                pos = m.end()

    return tool_calls


def _get_stream_writer_safe() -> Callable[[Any], None]:
    try:
        from langgraph.config import get_stream_writer
        writer = get_stream_writer()
        if callable(writer):
            return writer
    except Exception:
        pass
    return lambda _event: None


def _emit_stream(writer: Callable[[Any], None], payload: Dict[str, Any]) -> None:
    try:
        writer(payload)
    except Exception:
        pass


def _extract_msg_tokens(response: Any, prompt_chars: int = 0) -> Dict[str, int]:
    inp = 0
    out = 0
    usage = getattr(response, "usage_metadata", None)
    if isinstance(usage, dict):
        inp = int(usage.get("input_tokens") or 0)
        out = int(usage.get("output_tokens") or 0)
    elif hasattr(response, "response_metadata") and isinstance(response.response_metadata, dict):
        tu = response.response_metadata.get("token_usage") or {}
        inp = int(tu.get("prompt_tokens") or 0)
        out = int(tu.get("completion_tokens") or 0)

    if inp == 0 and out == 0:
        content_len = len(_content_to_text(getattr(response, "content", "")))
        tc_len = sum(len(str(tc)) for tc in (getattr(response, "tool_calls", None) or []))
        inp = max(1, prompt_chars // 4) if prompt_chars else 1
        out = max(1, (content_len + tc_len) // 4)
    return {"input": inp, "output": out, "total": inp + out}


def _extract_sources_and_artifacts(
    tool_name: str,
    tool_args: Dict[str, Any],
    tool_output: str,
) -> Tuple[List[Dict[str, str]], List[str]]:
    sources: List[Dict[str, str]] = []
    artifacts: List[str] = []
    out = tool_output or ""

    if tool_name == "read_file" and not out.startswith("Error:"):
        m = re.match(r"^\[File:\s*(.+?)\s*\|\s*Lines\s*(\d+)-(\d+)\s+of\s+\d+\]", out)
        if m:
            fp, s_line, e_line = m.group(1).strip(), m.group(2), m.group(3)
            sources.append({"type": "file", "ref": f"{fp}:L{s_line}-L{e_line}", "title": fp})
        elif tool_args.get("filepath"):
            fp = str(tool_args["filepath"]).replace("\\", "/")
            sources.append({"type": "file", "ref": fp, "title": fp})

    elif tool_name == "grep_search" and out.startswith("[Grep:"):
        seen_grep = set()
        for line in out.splitlines()[1:]:
            m = re.match(r"^([^:\s][^:\n]*):(\d+):", line)
            if m:
                fp, ln = m.group(1).strip(), m.group(2)
                key = (fp, ln)
                if key not in seen_grep:
                    seen_grep.add(key)
                    sources.append({"type": "file", "ref": f"{fp}:L{ln}", "title": fp})
                if len(seen_grep) >= 10:
                    break

    elif tool_name == "semantic_code_search" and "=== File:" in out:
        for m in re.finditer(r"=== File:\s*(.+?)\s*\(Lines\s*(\d+)-(\d+)\)", out):
            fp, s_line, e_line = m.group(1).strip(), m.group(2), m.group(3)
            sources.append({"type": "file", "ref": f"{fp}:L{s_line}-L{e_line}", "title": fp})

    elif tool_name == "web_fetch" and not out.startswith("Error:"):
        title_m = re.search(r"^Title:\s*(.+)$", out, re.MULTILINE)
        url_m = re.search(r"^URL:\s*(https?://\S+)$", out, re.MULTILINE)
        url = url_m.group(1).strip() if url_m else str(tool_args.get("url") or "").strip()
        title = title_m.group(1).strip() if title_m else url
        if url:
            sources.append({"type": "url", "ref": url, "title": title})

    elif tool_name == "web_search" and "Link:" in out:
        last_title = ""
        for line in out.splitlines():
            tm = re.match(r"^\*\*\[\d+\]\s*(.+?)\*\*$", line.strip())
            if tm:
                last_title = tm.group(1).strip()
            lm = re.match(r"^Link:\s*(https?://\S+)$", line.strip())
            if lm:
                url = lm.group(1).strip()
                sources.append({"type": "url", "ref": url, "title": last_title or url})

    elif tool_name == "write_artifact" and not out.startswith("Error:"):
        for am in re.findall(r"artifact://[^\s)]+", out):
            artifacts.append(am)

    return sources, artifacts


def _resolve_subagent_model(agent: Dict[str, Any]) -> str:
    from bludai.core.models_manager import is_deprecated_model, normalize_role_name

    agent_name = (agent.get("name") or "").strip()
    if agent_name:
        norm_role = normalize_role_name(agent_name)
        role_override = (models_manager.roles.get(norm_role) or models_manager.roles.get(agent_name) or "").strip()
        if role_override and not is_deprecated_model(role_override):
            return role_override

    agent_model = (agent.get("model") or "").strip()
    if agent_model and not is_deprecated_model(agent_model):
        return agent_model

    subagent_default = (settings_manager.get_settings().get("subagent_model") or "").strip()
    if subagent_default and not is_deprecated_model(subagent_default):
        return subagent_default

    return models_manager.get_best_default_model()


def _build_subagent_system_prompt(
    agent: Dict[str, Any],
    budget: int,
    project_name: str,
    project_path: str,
    project_rules: str,
) -> str:
    base_prompt = (agent.get("system_prompt") or f"You are the {agent.get('name', 'Specialist')} agent.").strip()
    parts = [
        base_prompt,
        (
            "\n[SUBAGENT OPERATING PROTOCOL]\n"
            f"- Active Workspace: {project_name} ({project_path})\n"
            f"- Tool Call Budget: You have at most {budget} tool calls for this assignment. Spend them wisely.\n"
            "- Broad-to-Narrow Search: Start with broad discovery (`list_dir`, concise `web_search` or `grep_search`) "
            "before inspecting specific line ranges (`read_file`) or full pages (`web_fetch`).\n"
            "- Context Compression & Artifacts: Your private tool trace is NOT shown to the Lead Agent. "
            "Save bulky extracts, tables, or logs with `write_artifact` and return a concise, structured report "
            "with exact URLs or `filepath:line` citations.\n"
            "- Tool Format: Use native JSON function calling whenever invoking tools; never output raw `<tool_call>` XML."
        ),
    ]
    if project_rules:
        parts.append(f"\n[PROJECT WORKSPACE RULES]\n{project_rules}")
    return "\n".join(parts)


def _build_subagent_task_prompt(objective: str, boundaries: str, output_format: str) -> str:
    lines = [f"## Objective\n{objective.strip()}"]
    if boundaries and boundaries.strip():
        lines.append(f"## Scope & Boundaries\n{boundaries.strip()}")
    if output_format and output_format.strip():
        lines.append(f"## Expected Output Format\n{output_format.strip()}")
    return "\n\n".join(lines)


def _dedupe_sources(sources: List[Dict[str, str]]) -> List[Dict[str, str]]:
    seen = set()
    out = []
    for s in sources:
        key = (s.get("type", ""), s.get("ref", ""))
        if key[1] and key not in seen:
            seen.add(key)
            out.append(s)
    return out


def _dedupe_list(items: List[str]) -> List[str]:
    seen = set()
    out = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def subagent_worker_node(task_input: Dict[str, Any], config: Optional[RunnableConfig] = None) -> Dict[str, Any]:
    """
    Executes one isolated specialist subagent inside a private ReAct context window.
    Designed to run concurrently via LangGraph Send() fan-out and return only a
    compressed SubagentReport + grounded sources + artifact refs to the parent graph.
    """
    cfg_configurable = (config or {}).get("configurable", {}) if isinstance(config, dict) else {}
    thread_id = str(task_input.get("thread_id") or cfg_configurable.get("thread_id") or "default")
    subagent_id = str(task_input.get("subagent_id") or f"sub_{uuid.uuid4().hex[:8]}")
    requested_role = str(task_input.get("role") or "CodebaseExplorer").strip()
    objective = str(task_input.get("objective") or "").strip()
    boundaries = str(task_input.get("boundaries") or "").strip()
    output_format = str(
        task_input.get("output_format")
        or "Concise structured summary with exact URLs or file:line citations"
    ).strip()

    project_path = str(task_input.get("project_path") or workspace_manager.get_active_path())
    project_name = str(task_input.get("project_name") or "") or (project_path.rstrip("/\\").split("/")[-1].split("\\")[-1] or project_path)
    project_rules = str(task_input.get("project_rules") or "")

    writer = _get_stream_writer_safe()
    cancel_event = cfg_configurable.get("cancel_event") or run_manager.get_cancel_event(thread_id)

    # Propagate workspace and thread context safely into this concurrent worker thread
    ws_token = workspace_manager.active_workspace_ctx.set(project_path)
    tid_token = active_thread_id_ctx.set(thread_id)
    cache_key = (thread_id, subagent_id)

    try:
        agent = agent_manager.resolve_agent(requested_role)
        if not agent:
            enabled_names = ", ".join(a.get("name", "") for a in agent_manager.get_enabled_agents()) or "none"
            report: SubagentReport = {
                "subagent_id": subagent_id,
                "role": requested_role,
                "objective": objective,
                "status": "error",
                "summary": (
                    f"Specialist '{requested_role}' is unknown or disabled. "
                    f"Enabled specialists: {enabled_names}."
                ),
                "sources": [],
                "artifacts": [],
                "tool_calls_used": 0,
                "tokens": {"input": 0, "output": 0, "total": 0},
            }
            _emit_stream(
                writer,
                {
                    "event": "subagent_done",
                    "subagent_id": subagent_id,
                    "role": requested_role,
                    "status": "error",
                    "tools_used": 0,
                    "budget": 0,
                    "tokens": report["tokens"],
                    "artifacts": [],
                    "sources": [],
                },
            )
            return {
                "subagent_reports": [report],
                "collected_sources": [],
                "artifacts": [],
                "subagent_tokens": [report["tokens"]],
            }

        role_name = str(agent.get("name") or requested_role)
        settings = settings_manager.get_settings()
        settings_cap = max(1, int(settings.get("default_subagent_budget", 8)))
        requested_budget = int(task_input.get("max_tool_calls") or settings_cap)
        budget = max(1, min(requested_budget, settings_cap))

        tool_ids = list(agent.get("tools") or [])
        bound_tools = resolve_tools(tool_ids)
        tools_by_name = {t.name: t for t in bound_tools}
        allowed_tool_names = set(tools_by_name.keys())

        model_id = _resolve_subagent_model(agent)
        agent_temp = float(agent.get("temperature", task_input.get("temperature") if task_input.get("temperature") is not None else 0.2))
        llm = get_llm_client(role=role_name, model_id=model_id, temperature=agent_temp)
        llm_with_tools = llm.bind_tools(bound_tools) if bound_tools else llm

        # Check if resuming from a mid-loop GraphInterrupt (e.g. supervised run_terminal_command)
        with _pause_lock:
            resumed_state = _paused_subagent_state.pop(cache_key, None)

        if resumed_state is not None:
            local_messages = resumed_state["local_messages"]
            tool_calls_used = resumed_state["tool_calls_used"]
            seen_calls = resumed_state["seen_calls"]
            sources = resumed_state["sources"]
            artifacts = resumed_state["artifacts"]
            total_tokens = resumed_state["total_tokens"]
            pending_tool_calls = resumed_state["pending_tool_calls"]
            pending_start_idx = resumed_state["pending_start_idx"]
        else:
            sys_prompt = _build_subagent_system_prompt(agent, budget, project_name, project_path, project_rules)
            task_prompt = _build_subagent_task_prompt(objective, boundaries, output_format)
            local_messages = [
                SystemMessage(content=sys_prompt),
                HumanMessage(content=task_prompt),
            ]
            tool_calls_used = 0
            seen_calls: Dict[Tuple[str, str], int] = {}
            sources: List[Dict[str, str]] = []
            artifacts: List[str] = []
            total_tokens = {"input": 0, "output": 0, "total": 0}
            pending_tool_calls = None
            pending_start_idx = 0

            _emit_stream(
                writer,
                {
                    "event": "subagent_start",
                    "subagent_id": subagent_id,
                    "role": role_name,
                    "objective": objective,
                    "budget": budget,
                    "model": model_id,
                },
            )

        status = "completed"
        final_summary = ""

        def _execute_tool_batch(tool_calls: List[Dict[str, Any]], start_idx: int = 0) -> bool:
            """Execute a batch of tool calls, appending matching ToolMessages. Returns False if cancelled."""
            nonlocal tool_calls_used, status
            for tc_idx in range(start_idx, len(tool_calls)):
                tc = tool_calls[tc_idx]
                t_name = str(tc.get("name") or "")
                t_args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
                t_id = str(tc.get("id") or f"call_{tc_idx}_{uuid.uuid4().hex[:6]}")

                if cancel_event and cancel_event.is_set():
                    status = "cancelled"
                    local_messages.append(
                        ToolMessage(content="Cancelled by user.", name=t_name or "tool", tool_call_id=t_id)
                    )
                    return False

                if tool_calls_used >= budget:
                    local_messages.append(
                        ToolMessage(
                            content=f"Tool budget reached ({budget}/{budget}). Synthesize your final report now.",
                            name=t_name or "tool",
                            tool_call_id=t_id,
                        )
                    )
                    continue

                canonical_args = json.dumps(t_args, sort_keys=True, default=str)
                call_key = (t_name, canonical_args)
                if seen_calls.get(call_key, 0) >= 1:
                    tool_calls_used += 1
                    dup_msg = (
                        f"Loop Breaker: You already called `{t_name}` with identical arguments ({canonical_args[:160]}). "
                        f"Do NOT repeat the same call. Broaden or change your query, inspect a different target, "
                        f"or synthesize your findings now."
                    )
                    _emit_stream(
                        writer,
                        {
                            "event": "subagent_tool",
                            "subagent_id": subagent_id,
                            "role": role_name,
                            "tool_call_id": t_id,
                            "tool": t_name,
                            "status": "error",
                            "preview": dup_msg[:200],
                            "tools_used": tool_calls_used,
                            "budget": budget,
                        },
                    )
                    local_messages.append(ToolMessage(content=dup_msg, name=t_name or "tool", tool_call_id=t_id))
                    continue

                _emit_stream(
                    writer,
                    {
                        "event": "subagent_tool",
                        "subagent_id": subagent_id,
                        "role": role_name,
                        "tool_call_id": t_id,
                        "tool": t_name,
                        "status": "running",
                        "preview": canonical_args[:160],
                        "tools_used": tool_calls_used,
                        "budget": budget,
                    },
                )

                tool_obj = tools_by_name.get(t_name)
                tool_status = "completed"
                if tool_obj is None:
                    tool_status = "error"
                    t_output = (
                        f"Permission Denied: Tool '{t_name}' is not assigned to specialist '{role_name}'. "
                        f"Allowed tools: {', '.join(sorted(allowed_tool_names)) or 'none'}."
                    )
                else:
                    try:
                        t_output = str(tool_obj.invoke(t_args))
                        if t_output.startswith(("Error:", "Execution Error:", "Permission Denied:")):
                            tool_status = "error"
                    except GraphInterrupt:
                        with _pause_lock:
                            while len(_paused_subagent_state) >= 64:
                                _paused_subagent_state.pop(next(iter(_paused_subagent_state)))
                            _paused_subagent_state[cache_key] = {
                                "local_messages": local_messages,
                                "tool_calls_used": tool_calls_used,
                                "seen_calls": seen_calls,
                                "sources": sources,
                                "artifacts": artifacts,
                                "total_tokens": total_tokens,
                                "pending_tool_calls": tool_calls,
                                "pending_start_idx": tc_idx,
                            }
                        raise
                    except Exception as err:
                        tool_status = "error"
                        t_output = f"Error executing tool {t_name}: {err}"

                tool_calls_used += 1
                if t_name in ("create_file", "replace_content") and tool_status == "completed":
                    # File state changed on disk; allow subsequent re-reads or re-running tests
                    seen_calls.clear()
                else:
                    seen_calls[call_key] = seen_calls.get(call_key, 0) + 1

                new_sources, new_artifacts = _extract_sources_and_artifacts(t_name, t_args, t_output)
                sources.extend(new_sources)
                artifacts.extend(new_artifacts)

                _emit_stream(
                    writer,
                    {
                        "event": "subagent_tool",
                        "subagent_id": subagent_id,
                        "role": role_name,
                        "tool_call_id": t_id,
                        "tool": t_name,
                        "status": tool_status,
                        "preview": t_output[:240],
                        "tools_used": tool_calls_used,
                        "budget": budget,
                    },
                )
                local_messages.append(ToolMessage(content=t_output, name=t_name or "tool", tool_call_id=t_id))

                emit_semantic_event(
                    thread_id=thread_id,
                    event_type="subagent_tool_execution",
                    node=role_name,
                    content=t_output[:500],
                    metadata={
                        "subagent_id": subagent_id,
                        "tool_name": t_name,
                        "args": t_args,
                        "status": tool_status,
                    },
                )
            return True

        # If resumed from an interrupted tool call, finish that batch first
        if pending_tool_calls is not None:
            _execute_tool_batch(pending_tool_calls, start_idx=pending_start_idx)

        # Private ReAct loop
        max_llm_turns = budget + 2
        turn = 0
        while status != "cancelled" and turn < max_llm_turns:
            turn += 1
            if cancel_event and cancel_event.is_set():
                status = "cancelled"
                break

            if tool_calls_used >= budget:
                break

            prompt_chars = sum(len(_content_to_text(getattr(m, "content", ""))) for m in local_messages)
            try:
                response = llm_with_tools.invoke(local_messages)
            except Exception as err:
                status = "error"
                final_summary = f"Subagent '{role_name}' failed during LLM invocation: {err}"
                break

            toks = _extract_msg_tokens(response, prompt_chars=prompt_chars)
            total_tokens["input"] += toks["input"]
            total_tokens["output"] += toks["output"]
            total_tokens["total"] += toks["total"]

            content_str = _content_to_text(getattr(response, "content", "")).strip()
            tool_calls = list(getattr(response, "tool_calls", None) or [])
            if not tool_calls and bound_tools and ("<tool_call>" in content_str or '"arguments"' in content_str):
                extracted = extract_fallback_tool_calls(content_str, allowed_names=allowed_tool_names)
                if extracted:
                    tool_calls = extracted
                    response = AIMessage(
                        content=content_str,
                        tool_calls=extracted,
                        additional_kwargs=dict(getattr(response, "additional_kwargs", {}) or {}),
                    )

            reasoning = (
                (getattr(response, "additional_kwargs", {}) or {}).get("reasoning_content")
                or ((getattr(response, "response_metadata", {}) or {}).get("message", {}).get("reasoning_content"))
                or ""
            )
            if reasoning:
                _emit_stream(
                    writer,
                    {
                        "event": "subagent_thought",
                        "subagent_id": subagent_id,
                        "role": role_name,
                        "delta": str(reasoning),
                    },
                )
            elif tool_calls and content_str:
                _emit_stream(
                    writer,
                    {
                        "event": "subagent_thought",
                        "subagent_id": subagent_id,
                        "role": role_name,
                        "delta": content_str,
                    },
                )

            local_messages.append(response)

            if not tool_calls:
                final_summary = content_str or "Completed without additional commentary."
                status = "completed"
                break

            ok = _execute_tool_batch(tool_calls, start_idx=0)
            if not ok:
                break

        # Graceful budget wrap-up: one final no-tool synthesis call if budget ran out before summary
        if status == "cancelled":
            final_summary = final_summary or f"Subagent '{role_name}' cancelled by user after {tool_calls_used}/{budget} tool call(s)."
        elif not final_summary and status != "error":
            status = "budget_reached"
            if cancel_event and cancel_event.is_set():
                status = "cancelled"
                final_summary = f"Subagent '{role_name}' cancelled before final synthesis."
            else:
                local_messages.append(
                    HumanMessage(
                        content=(
                            f"Tool budget reached ({tool_calls_used}/{budget}). "
                            f"Do NOT request further tools. Synthesize all findings gathered so far into a concise, "
                            f"high-signal final report matching:\n{output_format}\n"
                            f"Include exact URLs, `filepath:line` citations, and any `artifact://` references."
                        )
                    )
                )
                prompt_chars = sum(len(_content_to_text(getattr(m, "content", ""))) for m in local_messages)
                try:
                    wrap_resp = llm.invoke(local_messages)
                    toks = _extract_msg_tokens(wrap_resp, prompt_chars=prompt_chars)
                    total_tokens["input"] += toks["input"]
                    total_tokens["output"] += toks["output"]
                    total_tokens["total"] += toks["total"]
                    final_summary = _content_to_text(getattr(wrap_resp, "content", "")).strip() or "Budget reached; see cited sources."
                except Exception as err:
                    final_summary = f"Budget reached ({tool_calls_used}/{budget}); synthesis call failed: {err}"

        deduped_sources = _dedupe_sources(sources)
        deduped_artifacts = _dedupe_list(artifacts)

        report = {
            "subagent_id": subagent_id,
            "role": role_name,
            "objective": objective,
            "status": status,
            "summary": final_summary,
            "sources": deduped_sources,
            "artifacts": deduped_artifacts,
            "tool_calls_used": tool_calls_used,
            "tokens": total_tokens,
        }

        _emit_stream(
            writer,
            {
                "event": "subagent_done",
                "subagent_id": subagent_id,
                "role": role_name,
                "status": status,
                "tools_used": tool_calls_used,
                "budget": budget,
                "tokens": total_tokens,
                "artifacts": deduped_artifacts,
                "sources": deduped_sources,
            },
        )

        emit_semantic_event(
            thread_id=thread_id,
            event_type="subagent_complete",
            node=role_name,
            content=final_summary[:500],
            metadata={
                "subagent_id": subagent_id,
                "status": status,
                "tools_used": tool_calls_used,
                "tokens": total_tokens,
                "artifacts": deduped_artifacts,
            },
        )

        return {
            "subagent_reports": [report],
            "collected_sources": deduped_sources,
            "artifacts": deduped_artifacts,
            "subagent_tokens": [total_tokens],
        }
    finally:
        workspace_manager.active_workspace_ctx.reset(ws_token)
        active_thread_id_ctx.reset(tid_token)
