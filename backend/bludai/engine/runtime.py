from __future__ import annotations

import concurrent.futures
import contextvars
import json
import os
import re
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables.config import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.errors import GraphInterrupt
from langgraph.types import interrupt
from pydantic import ValidationError

from bludai.core.llm_client import get_llm_client, invoke_with_fallback
from bludai.core.models_manager import is_deprecated_model, models_manager
from bludai.core.run_manager import run_manager
from bludai.core.settings_manager import settings_manager
from bludai.core.telemetry import emit_semantic_event
from bludai.core.workspace_manager import workspace_manager
from bludai.engine.context_manager import (
    assemble_task_result,
    compact_messages_if_needed,
    format_task_prompt,
    maybe_offload_output,
)
from bludai.engine.loader import AgentBundle, AgentLoader, get_agent_loader
from bludai.engine.mcp_client import open_mcp_session
from bludai.schemas.agent_config import AgentConfig
from bludai.schemas.contracts import ExecutionPlan, PlanStepContract, TaskPayload, TaskResult, TaskStatus
from bludai.tools.artifact_tools import active_thread_id_ctx
from bludai.tools.handoff_factory import (
    HANDOFF_TOOL_PREFIX,
    build_handoff_tools_for_agent,
    parse_handoff_tool_calls,
)
from bludai.tools.lead_tools import calculate_plan_progress, format_plan_markdown, normalize_plan_steps, save_plan
from bludai.tools.registry import is_execution_tool, resolve_tools


class RuntimePhase(str, Enum):
    IDLE = "IDLE"
    PLANNING = "PLANNING"
    PLAN_VALIDATION = "PLAN_VALIDATION"
    HUMAN_APPROVAL = "HUMAN_APPROVAL"
    EXECUTING = "EXECUTING"
    SYNTHESIZING = "SYNTHESIZING"
    COMPLETED = "COMPLETED"
    FALLBACK = "FALLBACK"


# ponytail: in-memory pause cache prevents repeating prior LLM turns or file edits when resuming a
# mid-loop LangGraph interrupt(). Ceiling: cleared on full process restart, falling back to a clean rerun.
_pause_lock = threading.Lock()
_paused_runtime_state: Dict[Tuple[str, str], Dict[str, Any]] = {}

_FENCE_SPLIT_RE = re.compile(r"(```[\s\S]*?```)")
_THINK_TAG_RE = re.compile(r"<(?:think|thinking)>([\s\S]*?)</(?:think|thinking)>", re.IGNORECASE)
_TOOL_JSON_START_RE = re.compile(
    r'\{\s*"name"\s*:\s*"([a-zA-Z0-9_]+)"\s*,\s*"arguments"\s*:',
    re.DOTALL,
)
_MULTI_BLANK_RE = re.compile(r"\n{3,}")


def content_to_text(content: Any) -> str:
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


def extract_think_blocks(text: str) -> Tuple[str, str]:
    """Strip top-level <think>/<thinking> blocks outside fenced code blocks, returning (cleaned, reasoning)."""
    if not text or "<think" not in text.lower():
        return (text or "").strip(), ""

    thoughts: List[str] = []
    out_parts: List[str] = []
    segments = _FENCE_SPLIT_RE.split(text)

    for idx, seg in enumerate(segments):
        if idx % 2 == 1:
            out_parts.append(seg)
            continue

        def _capture(match: re.Match) -> str:
            inner = match.group(1).strip()
            if inner:
                thoughts.append(inner)
            return ""

        out_parts.append(_THINK_TAG_RE.sub(_capture, seg))

    return "".join(out_parts).strip(), "\n\n".join(thoughts).strip()


def extract_native_reasoning(response: Any) -> str:
    add_kw = getattr(response, "additional_kwargs", None) or {}
    if isinstance(add_kw, dict) and add_kw.get("reasoning_content"):
        return str(add_kw["reasoning_content"]).strip()
    resp_meta = getattr(response, "response_metadata", None) or {}
    if isinstance(resp_meta, dict):
        msg_meta = resp_meta.get("message")
        if isinstance(msg_meta, dict) and msg_meta.get("reasoning_content"):
            return str(msg_meta["reasoning_content"]).strip()
    return ""


def extract_fallback_tool_calls(
    content_str: str,
    allowed_names: Optional[Set[str]] = None,
) -> List[Dict[str, Any]]:
    """Extract XML <tool_call> or strict JSON {"name": ..., "arguments": {...}} calls for open models."""
    if not content_str:
        return []

    tool_calls: List[Dict[str, Any]] = []
    decoder = json.JSONDecoder()

    for idx, match in enumerate(re.finditer(r"<tool_call>\s*([\s\S]*?)\s*</tool_call>", content_str)):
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
                if (
                    isinstance(parsed, dict)
                    and isinstance(parsed.get("name"), str)
                    and isinstance(parsed.get("arguments"), dict)
                ):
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


def sanitize_chat_history(messages: Sequence[BaseMessage]) -> List[BaseMessage]:
    """Maintain strict OpenAI/ChatML tool-call pairing and non-empty message content."""
    sanitized: List[BaseMessage] = []
    idx = 0
    total = len(messages)

    while idx < total:
        msg = messages[idx]
        if isinstance(msg, SystemMessage):
            idx += 1
            continue

        if isinstance(msg, AIMessage) and getattr(msg, "tool_calls", None):
            expected_ids = {tc.get("id") for tc in msg.tool_calls if isinstance(tc, dict) and tc.get("id")}
            following_tools: List[ToolMessage] = []
            j = idx + 1
            while j < total and isinstance(messages[j], ToolMessage):
                following_tools.append(messages[j])
                j += 1

            matched = [tm for tm in following_tools if not expected_ids or tm.tool_call_id in expected_ids]
            matched_ids = {tm.tool_call_id for tm in matched}
            if expected_ids and expected_ids.issubset(matched_ids):
                sanitized.append(msg)
                sanitized.extend(matched)
            else:
                text = content_to_text(msg.content).strip()
                if text:
                    sanitized.append(AIMessage(content=text))
            idx = j
            continue

        if isinstance(msg, ToolMessage):
            idx += 1
            continue

        text = content_to_text(getattr(msg, "content", "")).strip()
        if isinstance(msg, HumanMessage):
            sanitized.append(HumanMessage(content=text or " "))
        elif isinstance(msg, AIMessage):
            sanitized.append(AIMessage(content=text or " "))
        else:
            sanitized.append(msg)
        idx += 1

    return sanitized


def extract_msg_tokens(response: Any, prompt_chars: int = 0) -> Dict[str, int]:
    inp = 0
    out = 0
    usage = getattr(response, "usage_metadata", None)
    if isinstance(usage, dict) and (usage.get("input_tokens") or usage.get("output_tokens")):
        inp = int(usage.get("input_tokens") or 0)
        out = int(usage.get("output_tokens") or 0)
    elif hasattr(response, "response_metadata") and isinstance(response.response_metadata, dict):
        tu = response.response_metadata.get("token_usage") or {}
        inp = int(tu.get("prompt_tokens") or 0)
        out = int(tu.get("completion_tokens") or 0)

    if inp == 0 and out == 0:
        content_len = len(content_to_text(getattr(response, "content", "")))
        tc_len = sum(len(str(tc)) for tc in (getattr(response, "tool_calls", None) or []))
        inp = max(1, prompt_chars // 4) if prompt_chars else 1
        out = max(1, (content_len + tc_len) // 4)
    return {"input": inp, "output": out, "total": inp + out}


def extract_sources_and_artifacts(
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
        for am in re.findall(r"artifact://[^\s)`]+", out):
            artifacts.append(am)

    return sources, artifacts


def dedupe_sources(sources: List[Dict[str, str]]) -> List[Dict[str, str]]:
    seen = set()
    out: List[Dict[str, str]] = []
    for s in sources:
        key = (s.get("type", ""), s.get("ref", ""))
        if key[1] and key not in seen:
            seen.add(key)
            out.append(s)
    return out


def dedupe_list(items: List[str]) -> List[str]:
    return list(dict.fromkeys(i for i in items if i))


def get_stream_writer_safe() -> Callable[[Any], None]:
    try:
        from langgraph.config import get_stream_writer

        writer = get_stream_writer()
        if callable(writer):
            return writer
    except Exception:
        pass
    return lambda _event: None


def emit_stream(writer: Callable[[Any], None], payload: Dict[str, Any]) -> None:
    try:
        writer(payload)
    except Exception:
        pass


def format_sources_block(sources: List[Dict[str, str]], artifacts: List[str]) -> str:
    """Format tool-verified sources and generated artifacts for citation post-processing."""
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


def resolve_agent_model(
    config: AgentConfig,
    *,
    override_model: Optional[str] = None,
    settings_fn: Optional[Callable[[], Dict[str, Any]]] = None,
) -> str:
    """
    Resolve active model for an AgentConfig:
    1. Explicit runtime override (e.g. UI lead_model or --lead-model)
    2. AgentConfig.llm.model
    3. Settings `subagent_model` (for non-supervisor worker / post_processor roles)
    4. Best active default model from ModelsManager
    """
    explicit = (override_model or "").strip()
    if explicit and not is_deprecated_model(explicit):
        return explicit

    configured = (config.llm.model or "").strip()
    if configured and not is_deprecated_model(configured):
        return configured

    if config.execution_mode != "supervisor":
        get_cfg = settings_fn or settings_manager.get_settings
        sub_default = (get_cfg().get("subagent_model") or "").strip()
        if sub_default and not is_deprecated_model(sub_default):
            return sub_default

    return models_manager.get_best_default_model()


def resolve_fallback_model(
    config: AgentConfig,
    *,
    settings_fn: Optional[Callable[[], Dict[str, Any]]] = None,
) -> Optional[str]:
    """
    Resolve fallback model for an AgentConfig:
    1. AgentConfig.llm.fallback_model (per-agent override)
    2. Global settings `fallback_model`
    3. None
    """
    configured = (config.llm.fallback_model or "").strip()
    if configured and not is_deprecated_model(configured):
        return configured

    get_cfg = settings_fn or settings_manager.get_settings
    global_fb = str((get_cfg() or {}).get("fallback_model") or "").strip()
    if global_fb and not is_deprecated_model(global_fb):
        return global_fb

    return None


@dataclass
class RuntimeOutcome:
    task_result: TaskResult
    phase: RuntimePhase
    phase_history: List[str] = field(default_factory=list)
    plan: List[Dict[str, Any]] = field(default_factory=list)
    messages: List[BaseMessage] = field(default_factory=list)
    final_text: str = ""
    used_model: str = ""
    used_fallback: bool = False
    pending_delegations: List[Tuple[str, TaskPayload]] = field(default_factory=list)
    child_results: List[TaskResult] = field(default_factory=list)
    child_tokens: List[Dict[str, int]] = field(default_factory=list)


class AgentRuntime:
    """
    Unified, config-driven execution engine for all Bludai agents (supervisors, sub-supervisors,
    workers, and post-processors).

    State Machine:
        IDLE -> PLANNING -> PLAN_VALIDATION -> [HUMAN_APPROVAL] -> EXECUTING -> SYNTHESIZING -> COMPLETED | FALLBACK
    """

    def __init__(
        self,
        loader: Optional[AgentLoader] = None,
        *,
        client_factory: Optional[Callable[..., Any]] = None,
        settings_fn: Optional[Callable[[], Dict[str, Any]]] = None,
        emit_event_fn: Optional[Callable[..., Any]] = None,
    ):
        self.loader = loader or get_agent_loader()
        self.client_factory = client_factory
        self._settings_fn = settings_fn or settings_manager.get_settings
        self._emit_event_fn = emit_event_fn or emit_semantic_event

    def _build_roster_summary(self, bundle: AgentBundle) -> str:
        lines: List[str] = []
        for sub_id in bundle.config.capabilities.allowed_subagents:
            sub_bundle = self.loader.get(sub_id)
            if sub_bundle is None or not sub_bundle.config.enabled:
                continue
            sc = sub_bundle.config
            tools_str = ", ".join(sc.capabilities.allowed_tools) or "none"
            lines.append(
                f"- **{sc.name}** (`delegate_to_{sc.id}`, mode={sc.execution_mode}): "
                f"{sc.description or sc.title} [Tools: {tools_str}]"
            )
        return "\n".join(lines) if lines else "- None configured."

    def _render_system_prompt(
        self,
        bundle: AgentBundle,
        *,
        project_path: str,
        project_name: str,
        project_rules: str,
        budget: int,
        plan_steps: Sequence[Dict[str, Any]] = (),
        artifacts: Sequence[str] = (),
        prompt_vars: Optional[Mapping[str, Any]] = None,
        delegation_depth: int = 0,
        effective_max_depth: int = 0,
        extra_tool_names: Optional[Sequence[str]] = None,
    ) -> str:
        settings = self._settings_fn()
        max_parallel = max(1, min(int(settings.get("max_parallel_subagents", 5)), 10))
        default_budget = max(1, int(settings.get("default_subagent_budget", 8)))
        custom_rules = settings_manager.get_system_instructions()

        plan_block = format_plan_markdown(list(plan_steps)) if plan_steps else "None yet"
        artifacts_block = "\n".join(f"- {a}" for a in dict.fromkeys(artifacts)) if artifacts else "None"
        all_tool_names = list(bundle.config.capabilities.allowed_tools)
        for et in extra_tool_names or ():
            if et and et not in all_tool_names:
                all_tool_names.append(et)

        variables: Dict[str, Any] = {
            "current_datetime": datetime.now().strftime("%A, %B %d, %Y %I:%M %p"),
            "workspace_name": project_name,
            "workspace_path": project_path,
            "active_roster": self._build_roster_summary(bundle),
            "current_plan": plan_block,
            "session_artifacts": artifacts_block,
            "semantic_memory": "None",
            "long_term_facts": "None",
            "skills_prompt": "",
            "user_instructions": f"[USER CUSTOM INSTRUCTIONS]\n{custom_rules}" if custom_rules else "",
            "project_rules": f"[PROJECT WORKSPACE RULES]\n{project_rules}" if project_rules else "",
            "max_parallel_subagents": str(max_parallel),
            "default_subagent_budget": str(min(10, default_budget)),
            "allowed_tools": ", ".join(all_tool_names) or "none",
            "allowed_subagents": ", ".join(bundle.config.capabilities.allowed_subagents) or "none",
            "agent_name": bundle.config.name,
            "agent_id": bundle.config.id,
        }
        if prompt_vars:
            variables.update(prompt_vars)

        rendered = bundle.render_prompt(variables)
        rendered = _MULTI_BLANK_RE.sub("\n\n", rendered).strip()

        # Append stable workspace rules before per-assignment dynamic protocol lines for cache stability
        if delegation_depth > 0:
            tail_sections: List[str] = []
            if project_rules and "[PROJECT WORKSPACE RULES]" not in rendered:
                tail_sections.append(f"[PROJECT WORKSPACE RULES]\n{project_rules}")
            protocol_lines = [
                "[RUNTIME OPERATING PROTOCOL]",
                f"- Active Workspace: {project_name} ({project_path})",
                "- Context Compression: Return a concise, cited report; use `write_artifact` for bulky raw data.",
                f"- Tool Call Budget: At most {budget} tool calls for this assignment.",
            ]
            if delegation_depth >= effective_max_depth and bundle.config.capabilities.allowed_subagents:
                protocol_lines.append("- Delegation Depth Limit Reached: Complete this task directly without spawning further subagents.")
            tail_sections.append("\n".join(protocol_lines))
            rendered = rendered + "\n\n" + "\n\n".join(tail_sections)

        return rendered

    def _get_planning_tools(self, bundle: AgentBundle) -> List[BaseTool]:
        """During PLANNING, physically omit all execution and delegation tools; bind ONLY `save_plan`."""
        return [save_plan]

    def _get_execution_tools(
        self,
        bundle: AgentBundle,
        *,
        delegation_depth: int,
        effective_max_depth: int,
        extra_tools: Optional[Sequence[BaseTool]] = None,
    ) -> List[BaseTool]:
        tools: List[BaseTool] = list(resolve_tools(bundle.config.capabilities.allowed_tools))
        existing_names = {t.name for t in tools}

        for et in extra_tools or ():
            if et.name not in existing_names:
                tools.append(et)
                existing_names.add(et.name)

        # Allow updating plan step statuses during execution for planning-enabled agents
        if bundle.config.planning_policy.require_plan_first != "never" and "save_plan" not in existing_names:
            tools.append(save_plan)
            existing_names.add("save_plan")

        # Synthesize delegate_to_<id> tools ONLY when strictly below effective max delegation depth
        if bundle.config.capabilities.allowed_subagents and delegation_depth < effective_max_depth:
            handoff_tools = build_handoff_tools_for_agent(
                bundle.config,
                self.loader.get_config_map(),
                strict=False,
            )
            for ht in handoff_tools:
                if ht.name not in existing_names:
                    tools.append(ht)
                    existing_names.add(ht.name)

        return tools

    def _validate_plan_call(
        self,
        args: Dict[str, Any],
        bundle: AgentBundle,
    ) -> Tuple[Optional[ExecutionPlan], Optional[str]]:
        raw_steps = args.get("steps")
        normalized = normalize_plan_steps(raw_steps)
        if not normalized:
            return None, "Plan validation failed: 'steps' must contain at least 1 non-empty step."

        max_steps = bundle.config.planning_policy.max_plan_steps
        if len(normalized) > max_steps:
            return None, (
                f"Plan validation failed: {len(normalized)} steps exceed planning_policy.max_plan_steps ({max_steps})."
            )

        # Preserve optional depends_on/description from raw step dicts when provided
        contracts: List[PlanStepContract] = []
        raw_list = raw_steps if isinstance(raw_steps, list) else []
        for idx, norm_step in enumerate(normalized):
            raw_item = raw_list[idx] if idx < len(raw_list) and isinstance(raw_list[idx], dict) else {}
            try:
                contracts.append(
                    PlanStepContract(
                        id=norm_step["id"],
                        title=norm_step["title"],
                        status=norm_step["status"],  # type: ignore[arg-type]
                        assigned_role=norm_step.get("assigned_role"),
                        depends_on=list(raw_item.get("depends_on") or []),
                        description=str(raw_item.get("description") or ""),
                    )
                )
            except ValidationError as exc:
                return None, f"Plan validation failed: {exc}"

        try:
            plan = ExecutionPlan(goal=str(args.get("goal") or ""), steps=contracts)
        except ValidationError as exc:
            return None, f"Plan validation failed: {exc}"
        return plan, None

    def _emit_thought(
        self,
        writer: Callable[[Any], None],
        *,
        bundle: AgentBundle,
        run_id: str,
        delegation_depth: int,
        reasoning_text: str,
    ) -> None:
        if not reasoning_text:
            return
        if delegation_depth == 0:
            emit_stream(
                writer,
                {
                    "event": "lead_thought",
                    "node": "lead_agent",
                    "content": reasoning_text,
                },
            )
        else:
            emit_stream(
                writer,
                {
                    "event": "subagent_thought",
                    "subagent_id": run_id,
                    "role": bundle.config.name,
                    "delta": reasoning_text,
                },
            )

    def _invoke_step_llm(
        self,
        *,
        messages: List[BaseMessage],
        bundle: AgentBundle,
        model_id: str,
        temperature: Optional[float],
        tools: List[BaseTool],
        runnable_cache: Optional[Dict[str, Any]] = None,
    ) -> Tuple[Any, str, bool]:
        return invoke_with_fallback(
            messages,
            role=bundle.config.name,
            model_id=model_id,
            fallback_model=resolve_fallback_model(bundle.config, settings_fn=self._settings_fn),
            temperature=temperature,
            reasoning_effort=bundle.config.llm.reasoning_effort,
            timeout=float(bundle.config.guardrails.timeout_seconds),
            max_retries_per_task=bundle.config.guardrails.max_retries_per_task,
            tools=tools if tools else None,
            client_factory=self.client_factory or get_llm_client,
            runnable_cache=runnable_cache,
        )

    def _execute_delegation_batch(
        self,
        dispatches: List[Tuple[str, TaskPayload]],
        *,
        config: Optional[RunnableConfig],
        project_path: str,
        project_name: str,
        project_rules: str,
        thread_id: str,
        inherited_max_depth: int,
    ) -> List[Tuple[str, RuntimeOutcome]]:
        """Execute delegated subagent tasks (sequential for 1 child so interrupts propagate, parallel for 2+)."""
        if len(dispatches) == 1:
            call_id, payload = dispatches[0]
            outcome = self.execute_task(
                payload,
                config=config,
                project_path=project_path,
                project_name=project_name,
                project_rules=project_rules,
                thread_id=thread_id,
                inherited_max_depth=inherited_max_depth,
            )
            return [(call_id, outcome)]

        def _run_child(item: Tuple[str, TaskPayload]) -> Tuple[str, RuntimeOutcome]:
            cid, pl = item
            out = self.execute_task(
                pl,
                config=config,
                project_path=project_path,
                project_name=project_name,
                project_rules=project_rules,
                thread_id=thread_id,
                inherited_max_depth=inherited_max_depth,
            )
            return cid, out

        results_by_idx: Dict[int, Tuple[str, RuntimeOutcome]] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(dispatches)) as pool:
            futures = {}
            for idx, item in enumerate(dispatches):
                ctx = contextvars.copy_context()
                futures[pool.submit(ctx.run, _run_child, item)] = idx
            for fut in concurrent.futures.as_completed(futures):
                idx = futures[fut]
                results_by_idx[idx] = fut.result()

        return [results_by_idx[i] for i in range(len(dispatches))]

    def execute_task(
        self,
        payload: TaskPayload,
        *,
        config: Optional[RunnableConfig] = None,
        project_path: Optional[str] = None,
        project_name: Optional[str] = None,
        project_rules: str = "",
        thread_id: Optional[str] = None,
        inherited_max_depth: Optional[int] = None,
        override_model: Optional[str] = None,
        override_temperature: Optional[float] = None,
    ) -> RuntimeOutcome:
        """Execute an isolated subagent (worker or sub-supervisor) driven strictly by a TaskPayload."""
        bundle = self.loader.resolve(payload.target_agent_id, enabled_only=True)
        cfg_configurable = (config or {}).get("configurable", {}) if isinstance(config, dict) else {}
        resolved_thread = str(thread_id or cfg_configurable.get("thread_id") or "default")

        if bundle is None:
            enabled_names = ", ".join(b.config.name for b in self.loader.list_bundles(enabled_only=True)) or "none"
            err_msg = f"Agent '{payload.target_agent_id}' is unknown or disabled. Enabled agents: {enabled_names}."
            res = assemble_task_result(
                task_id=payload.task_id,
                agent_id=payload.target_agent_id,
                role=payload.target_agent_id,
                objective=payload.objective,
                status="error",
                summary=err_msg,
                error=err_msg,
            )
            emit_stream(
                get_stream_writer_safe(),
                {
                    "event": "subagent_done",
                    "subagent_id": payload.task_id,
                    "role": payload.target_agent_id,
                    "status": "error",
                    "tools_used": 0,
                    "budget": 0,
                    "tokens": res.tokens,
                    "artifacts": [],
                    "sources": [],
                },
            )
            return RuntimeOutcome(
                task_result=res,
                phase=RuntimePhase.FALLBACK,
                phase_history=[RuntimePhase.IDLE.value, RuntimePhase.FALLBACK.value],
                final_text=err_msg,
            )

        user_prompt = format_task_prompt(payload)
        return self.run_agent(
            bundle,
            messages=[HumanMessage(content=user_prompt)],
            config=config,
            thread_id=resolved_thread,
            run_id=payload.task_id,
            objective=payload.objective,
            expected_output=payload.expected_output,
            project_path=project_path,
            project_name=project_name,
            project_rules=project_rules,
            budget=payload.max_tool_calls,
            delegation_depth=payload.delegation_depth,
            inherited_max_depth=inherited_max_depth,
            override_model=override_model,
            override_temperature=override_temperature,
            prompt_vars={
                "objective": payload.objective,
                "boundaries": payload.boundaries,
                "expected_output": payload.expected_output,
                "context_artifacts": ", ".join(payload.context_artifacts) or "None",
                "context_notes": payload.context_notes or "None",
            },
        )

    def run_agent(
        self,
        bundle: AgentBundle,
        *,
        messages: Sequence[BaseMessage],
        config: Optional[RunnableConfig] = None,
        thread_id: Optional[str] = None,
        run_id: Optional[str] = None,
        objective: str = "",
        expected_output: str = "Concise structured summary with exact URLs or file:line citations",
        project_path: Optional[str] = None,
        project_name: Optional[str] = None,
        project_rules: str = "",
        existing_plan: Optional[List[Dict[str, Any]]] = None,
        existing_artifacts: Optional[List[str]] = None,
        budget: Optional[int] = None,
        delegation_depth: int = 0,
        inherited_max_depth: Optional[int] = None,
        override_model: Optional[str] = None,
        override_temperature: Optional[float] = None,
        prompt_vars: Optional[Mapping[str, Any]] = None,
        defer_delegation: bool = False,
    ) -> RuntimeOutcome:
        """
        Execute any configured AgentBundle through the unified state machine:
        IDLE -> PLANNING -> PLAN_VALIDATION -> [HUMAN_APPROVAL] -> EXECUTING -> SYNTHESIZING -> COMPLETED | FALLBACK.
        """
        cfg_configurable = (config or {}).get("configurable", {}) if isinstance(config, dict) else {}
        resolved_thread = str(thread_id or cfg_configurable.get("thread_id") or "default")
        resolved_run_id = str(run_id or f"root_{bundle.id}")
        resolved_path = str(project_path or workspace_manager.get_active_path())
        resolved_name = (
            str(project_name or "").strip()
            or os.path.basename(resolved_path.rstrip("/\\"))
            or resolved_path
        )
        writer = get_stream_writer_safe()
        cancel_event = cfg_configurable.get("cancel_event") or run_manager.get_cancel_event(resolved_thread)

        agent_cfg = bundle.config
        effective_max_depth = (
            min(int(inherited_max_depth), agent_cfg.guardrails.max_delegation_depth)
            if inherited_max_depth is not None
            else agent_cfg.guardrails.max_delegation_depth
        )
        max_steps = agent_cfg.guardrails.max_steps
        tool_budget = max(1, min(int(budget), max_steps)) if budget is not None else max_steps
        max_parallel = max(1, min(int(self._settings_fn().get("max_parallel_subagents", 5)), 10))
        model_id = resolve_agent_model(agent_cfg, override_model=override_model, settings_fn=self._settings_fn)
        # Preserve nullable temperature: explicit override -> agent config -> None (never force 0.2)
        temperature = override_temperature if override_temperature is not None else agent_cfg.llm.temperature

        ws_token = workspace_manager.active_workspace_ctx.set(resolved_path)
        tid_token = active_thread_id_ctx.set(resolved_thread)
        cache_key = (resolved_thread, resolved_run_id)

        phase_history: List[str] = []
        current_phase = RuntimePhase.IDLE

        def _enter(phase: RuntimePhase) -> None:
            nonlocal current_phase
            current_phase = phase
            if not phase_history or phase_history[-1] != phase.value:
                phase_history.append(phase.value)

        _enter(RuntimePhase.IDLE)
        mcp_session = None

        try:
            mcp_session = open_mcp_session(
                agent_cfg.capabilities.mcp_servers,
                thread_id=resolved_thread,
                cancel_event=cancel_event,
            ).connect()
            mcp_tools = list(mcp_session.tools)

            # Check pause cache for LangGraph Command(resume=...) continuation
            with _pause_lock:
                resumed = _paused_runtime_state.pop(cache_key, None)

            if resumed is not None:
                local_messages: List[BaseMessage] = resumed["local_messages"]
                phase_history = list(resumed["phase_history"])
                current_phase = RuntimePhase(phase_history[-1])
                plan_steps: List[Dict[str, Any]] = resumed["plan_steps"]
                tool_calls_used: int = resumed["tool_calls_used"]
                seen_calls: Dict[Tuple[str, str], int] = resumed["seen_calls"]
                sources: List[Dict[str, str]] = resumed["sources"]
                artifacts: List[str] = resumed["artifacts"]
                files_touched: List[str] = list(resumed.get("files_touched") or [])
                unresolved_issues: List[str] = list(resumed.get("unresolved_issues") or [])
                total_tokens: Dict[str, int] = resumed["total_tokens"]
                used_model: str = resumed["used_model"]
                used_fallback: bool = resumed["used_fallback"]
                child_results: List[TaskResult] = resumed["child_results"]
                child_tokens: List[Dict[str, int]] = resumed["child_tokens"]
                resume_stage: Optional[str] = resumed.get("resume_stage")
                pending_approval_payload: Optional[Dict[str, Any]] = resumed.get("approval_payload")
                pending_tool_calls: Optional[List[Dict[str, Any]]] = resumed.get("pending_tool_calls")
                pending_start_idx: int = int(resumed.get("pending_start_idx") or 0)
            else:
                plan_steps = list(existing_plan or [])
                artifacts = list(existing_artifacts or [])
                sys_prompt = self._render_system_prompt(
                    bundle,
                    project_path=resolved_path,
                    project_name=resolved_name,
                    project_rules=project_rules,
                    budget=tool_budget,
                    plan_steps=plan_steps,
                    artifacts=artifacts,
                    prompt_vars=prompt_vars,
                    delegation_depth=delegation_depth,
                    effective_max_depth=effective_max_depth,
                    extra_tool_names=[t.name for t in mcp_tools],
                )
                history = sanitize_chat_history(messages)
                local_messages = [SystemMessage(content=sys_prompt)] + history
                tool_calls_used = 0
                seen_calls = {}
                sources = []
                files_touched = []
                unresolved_issues = []
                total_tokens = {"input": 0, "output": 0, "total": 0}
                used_model = model_id
                used_fallback = False
                child_results = []
                child_tokens = []
                resume_stage = None
                pending_approval_payload = None
                pending_tool_calls = None
                pending_start_idx = 0

                if delegation_depth > 0 and not (cancel_event and cancel_event.is_set()):
                    emit_stream(
                        writer,
                        {
                            "event": "subagent_start",
                            "subagent_id": resolved_run_id,
                            "role": agent_cfg.name,
                            "objective": objective,
                            "budget": tool_budget,
                            "model": model_id,
                        },
                    )

            status: TaskStatus = "completed"
            final_text = ""
            error_text: Optional[str] = None
            pending_delegations: List[Tuple[str, TaskPayload]] = []
            runnable_cache: Dict[str, Any] = {}

            def _save_pause_state(**extra: Any) -> None:
                with _pause_lock:
                    while len(_paused_runtime_state) >= 64:
                        _paused_runtime_state.pop(next(iter(_paused_runtime_state)))
                    _paused_runtime_state[cache_key] = {
                        "local_messages": local_messages,
                        "phase_history": list(phase_history),
                        "plan_steps": plan_steps,
                        "tool_calls_used": tool_calls_used,
                        "seen_calls": seen_calls,
                        "sources": sources,
                        "artifacts": artifacts,
                        "files_touched": files_touched,
                        "unresolved_issues": unresolved_issues,
                        "total_tokens": total_tokens,
                        "used_model": used_model,
                        "used_fallback": used_fallback,
                        "child_results": child_results,
                        "child_tokens": child_tokens,
                        **extra,
                    }

            def _finalize() -> RuntimeOutcome:
                nonlocal final_text
                final_issues = list(unresolved_issues)
                if status == "budget_reached":
                    final_issues.append(f"Tool budget reached ({tool_calls_used}/{tool_budget}) before normal completion.")
                elif error_text:
                    final_issues.append(error_text[:240])
                task_res = assemble_task_result(
                    task_id=resolved_run_id,
                    agent_id=agent_cfg.id,
                    role=agent_cfg.name,
                    objective=objective,
                    status=status,
                    summary=final_text,
                    sources=dedupe_sources(sources),
                    artifacts=dedupe_list(artifacts),
                    files_touched=dedupe_list(files_touched),
                    unresolved_issues=dedupe_list(final_issues)[:8],
                    tool_calls_used=tool_calls_used,
                    tokens=total_tokens,
                    error=error_text,
                    context_policy=agent_cfg.context_policy,
                    thread_id=resolved_thread,
                )
                final_text = task_res.summary

                if delegation_depth > 0:
                    emit_stream(
                        writer,
                        {
                            "event": "subagent_done",
                            "subagent_id": resolved_run_id,
                            "role": agent_cfg.name,
                            "status": task_res.status,
                            "tools_used": task_res.tool_calls_used,
                            "budget": tool_budget,
                            "tokens": task_res.tokens,
                            "artifacts": task_res.artifacts,
                            "sources": [s.model_dump() for s in task_res.sources],
                        },
                    )
                    self._emit_event_fn(
                        thread_id=resolved_thread,
                        event_type="subagent_complete",
                        node=agent_cfg.name,
                        content=task_res.summary[:500],
                        metadata={
                            "subagent_id": resolved_run_id,
                            "status": task_res.status,
                            "tools_used": task_res.tool_calls_used,
                            "tokens": task_res.tokens,
                            "artifacts": task_res.artifacts,
                        },
                    )

                return RuntimeOutcome(
                    task_result=task_res,
                    phase=current_phase,
                    phase_history=phase_history,
                    plan=plan_steps,
                    messages=local_messages[1:],
                    final_text=final_text,
                    used_model=used_model,
                    used_fallback=used_fallback,
                    pending_delegations=pending_delegations,
                    child_results=child_results,
                    child_tokens=child_tokens,
                )

            if cancel_event and cancel_event.is_set():
                status = "cancelled"
                final_text = "Execution cancelled by user."
                emit_stream(writer, {"event": "cancelled", "node": agent_cfg.id})
                _enter(RuntimePhase.COMPLETED)
                return _finalize()

            # ------------------------------------------------------------------
            # PHASE 1: PLANNING -> PLAN_VALIDATION -> [HUMAN_APPROVAL]
            # ------------------------------------------------------------------
            plan_policy = agent_cfg.planning_policy
            if resume_stage == "plan_approval" and pending_approval_payload is not None:
                _enter(RuntimePhase.HUMAN_APPROVAL)
                decision = interrupt(pending_approval_payload)
                approved = decision is True or (isinstance(decision, dict) and bool(decision.get("approved")))
                if not approved:
                    status = "cancelled"
                    final_text = "Execution plan rejected by user."
                    _enter(RuntimePhase.COMPLETED)
                    return _finalize()
                local_messages.append(
                    HumanMessage(content="Plan approved by user. Proceed with execution now.")
                )
            elif (
                resume_stage is None
                and plan_policy.require_plan_first in ("always", "adaptive")
                and not plan_steps
            ):
                _enter(RuntimePhase.PLANNING)
                planning_tools = self._get_planning_tools(bundle)
                planning_tool_names = {t.name for t in planning_tools}
                plan_attempts = 1 + max(0, agent_cfg.guardrails.max_retries_per_task)
                plan_approved = False

                for _attempt in range(plan_attempts):
                    if cancel_event and cancel_event.is_set():
                        status = "cancelled"
                        final_text = "Execution cancelled by user."
                        _enter(RuntimePhase.COMPLETED)
                        return _finalize()

                    prompt_chars = sum(len(content_to_text(getattr(m, "content", ""))) for m in local_messages)
                    try:
                        resp, used_model, step_fb = self._invoke_step_llm(
                            messages=local_messages,
                            bundle=bundle,
                            model_id=model_id,
                            temperature=temperature,
                            tools=planning_tools,
                            runnable_cache=runnable_cache,
                        )
                        used_fallback = used_fallback or step_fb
                    except Exception as err:
                        status = "fallback"
                        error_text = str(err)
                        final_text = f"Agent '{agent_cfg.name}' encountered a model error during planning: {err}"
                        if delegation_depth == 0:
                            emit_stream(writer, {"event": "model_error", "error": str(err), "retryable": True})
                        _enter(RuntimePhase.FALLBACK)
                        return _finalize()

                    toks = extract_msg_tokens(resp, prompt_chars=prompt_chars)
                    total_tokens["input"] += toks["input"]
                    total_tokens["output"] += toks["output"]
                    total_tokens["total"] += toks["total"]

                    raw_content = content_to_text(getattr(resp, "content", "")).strip()
                    clean_content, inline_think = extract_think_blocks(raw_content)
                    native_think = extract_native_reasoning(resp)
                    if native_think and inline_think and inline_think != native_think:
                        reasoning = f"{native_think}\n\n{inline_think}"
                    else:
                        reasoning = native_think or inline_think

                    if reasoning:
                        self._emit_thought(
                            writer,
                            bundle=bundle,
                            run_id=resolved_run_id,
                            delegation_depth=delegation_depth,
                            reasoning_text=reasoning,
                        )

                    t_calls = list(getattr(resp, "tool_calls", None) or [])
                    if not t_calls and ("<tool_call>" in clean_content or '"arguments"' in clean_content):
                        extracted = extract_fallback_tool_calls(clean_content, allowed_names=planning_tool_names)
                        if extracted:
                            t_calls = extracted
                            resp = AIMessage(
                                content=clean_content,
                                tool_calls=t_calls,
                                additional_kwargs=dict(getattr(resp, "additional_kwargs", {}) or {}),
                            )

                    if not t_calls:
                        local_messages.append(AIMessage(content=clean_content))
                        if plan_policy.require_plan_first == "adaptive":
                            # Fast-path 1-turn direct answer with zero tool calls
                            final_text = clean_content or "Completed."
                            status = "completed"
                            _enter(RuntimePhase.COMPLETED)
                            return _finalize()
                        # require_plan_first == "always": nudge LLM to produce an ExecutionPlan
                        local_messages.append(
                            HumanMessage(
                                content="Planning policy requires a structured plan first. Call `save_plan` with 1 or more steps."
                            )
                        )
                        continue

                    local_messages.append(resp)
                    _enter(RuntimePhase.PLAN_VALIDATION)
                    validated_plan: Optional[ExecutionPlan] = None
                    validation_err: Optional[str] = None

                    for tc in t_calls:
                        tc_id = str(tc.get("id") or f"plan_{uuid.uuid4().hex[:6]}")
                        tc_name = str(tc.get("name") or "")
                        tc_args = tc.get("args") if isinstance(tc.get("args"), dict) else {}

                        if tc_name != "save_plan":
                            local_messages.append(
                                ToolMessage(
                                    content=f"Blocked during PLANNING phase: only `save_plan` is permitted before plan validation (got '{tc_name}').",
                                    name=tc_name or "tool",
                                    tool_call_id=tc_id,
                                )
                            )
                            continue

                        validated_plan, validation_err = self._validate_plan_call(tc_args, bundle)
                        if validated_plan is not None:
                            plan_steps = validated_plan.to_state_steps()
                            prog = calculate_plan_progress(plan_steps)
                            emit_stream(
                                writer,
                                {
                                    "event": "plan_updated",
                                    "steps": plan_steps,
                                    "progress": prog,
                                },
                            )
                            local_messages.append(
                                ToolMessage(
                                    content=f"Plan validated ({len(plan_steps)} steps, {prog}% complete):\n{format_plan_markdown(plan_steps)}",
                                    name="save_plan",
                                    tool_call_id=tc_id,
                                )
                            )
                        else:
                            local_messages.append(
                                ToolMessage(
                                    content=validation_err or "Invalid execution plan.",
                                    name="save_plan",
                                    tool_call_id=tc_id,
                                )
                            )

                    if validated_plan is not None:
                        plan_approved = True
                        if plan_policy.require_human_approval:
                            _enter(RuntimePhase.HUMAN_APPROVAL)
                            approval_payload = {
                                "type": "plan_approval",
                                "agent": agent_cfg.name,
                                "agent_id": agent_cfg.id,
                                "goal": validated_plan.goal,
                                "plan": plan_steps,
                                "scope": "plan_approval",
                                "description": f"Approve execution plan for {agent_cfg.name} ({len(plan_steps)} steps)?",
                            }
                            _save_pause_state(
                                resume_stage="plan_approval",
                                approval_payload=approval_payload,
                            )
                            decision = interrupt(approval_payload)
                            approved = decision is True or (
                                isinstance(decision, dict) and bool(decision.get("approved"))
                            )
                            if not approved:
                                status = "cancelled"
                                final_text = "Execution plan rejected by user."
                                _enter(RuntimePhase.COMPLETED)
                                return _finalize()
                            local_messages.append(
                                HumanMessage(content="Plan approved by user. Proceed with execution now.")
                            )
                        break

                    # Invalid plan: return to PLANNING for next retry
                    _enter(RuntimePhase.PLANNING)

                if not plan_approved:
                    status = "fallback"
                    error_text = "Failed to produce a valid ExecutionPlan within retry budget."
                    final_text = f"Agent '{agent_cfg.name}' could not produce a valid execution plan."
                    _enter(RuntimePhase.FALLBACK)
                    return _finalize()

            # ------------------------------------------------------------------
            # PHASE 2: EXECUTING (Action + Delegation tools unlocked)
            # ------------------------------------------------------------------
            _enter(RuntimePhase.EXECUTING)
            exec_tools = self._get_execution_tools(
                bundle,
                delegation_depth=delegation_depth,
                effective_max_depth=effective_max_depth,
                extra_tools=mcp_tools,
            )
            tools_by_name = {t.name: t for t in exec_tools}
            allowed_tool_names = set(tools_by_name.keys())

            def _run_tool_batch(tool_calls: List[Dict[str, Any]], start_idx: int = 0) -> str:
                """
                Execute a batch of tool calls.
                Returns 'ok', 'cancelled', or 'deferred' (when defer_delegation=True yields handoffs).
                """
                nonlocal tool_calls_used, status, plan_steps, pending_delegations

                handoff_calls: List[Dict[str, Any]] = []
                regular_calls: List[Tuple[int, Dict[str, Any]]] = []
                for idx in range(start_idx, len(tool_calls)):
                    tc = tool_calls[idx]
                    t_name = str(tc.get("name") or "")
                    if t_name.startswith(HANDOFF_TOOL_PREFIX):
                        handoff_calls.append(tc)
                    else:
                        regular_calls.append((idx, tc))

                # 1. Execute regular / planning tools in order
                for tc_idx, tc in regular_calls:
                    t_name = str(tc.get("name") or "")
                    t_args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
                    t_id = str(tc.get("id") or f"call_{tc_idx}_{uuid.uuid4().hex[:6]}")

                    if cancel_event and cancel_event.is_set():
                        status = "cancelled"
                        local_messages.append(ToolMessage(content="Cancelled by user.", name=t_name or "tool", tool_call_id=t_id))
                        return "cancelled"

                    if t_name == "save_plan":
                        validated_plan, validation_err = self._validate_plan_call(t_args, bundle)
                        if validated_plan is not None:
                            plan_steps = validated_plan.to_state_steps()
                            prog = calculate_plan_progress(plan_steps)
                            emit_stream(writer, {"event": "plan_updated", "steps": plan_steps, "progress": prog})
                            local_messages.append(
                                ToolMessage(
                                    content=f"Plan updated ({len(plan_steps)} steps, {prog}% complete).",
                                    name="save_plan",
                                    tool_call_id=t_id,
                                )
                            )
                        else:
                            local_messages.append(
                                ToolMessage(content=validation_err or "Invalid plan.", name="save_plan", tool_call_id=t_id)
                            )
                        continue

                    if tool_calls_used >= tool_budget:
                        local_messages.append(
                            ToolMessage(
                                content=f"Tool budget reached ({tool_budget}/{tool_budget}). Synthesize your final answer now.",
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
                            "Broaden or change your query, inspect a different target, or synthesize your findings now."
                        )
                        if delegation_depth > 0:
                            emit_stream(
                                writer,
                                {
                                    "event": "subagent_tool",
                                    "subagent_id": resolved_run_id,
                                    "role": agent_cfg.name,
                                    "tool_call_id": t_id,
                                    "tool": t_name,
                                    "status": "error",
                                    "preview": dup_msg[:200],
                                    "tools_used": tool_calls_used,
                                    "budget": tool_budget,
                                },
                            )
                        local_messages.append(ToolMessage(content=dup_msg, name=t_name or "tool", tool_call_id=t_id))
                        continue

                    if delegation_depth > 0:
                        emit_stream(
                            writer,
                            {
                                "event": "subagent_tool",
                                "subagent_id": resolved_run_id,
                                "role": agent_cfg.name,
                                "tool_call_id": t_id,
                                "tool": t_name,
                                "status": "running",
                                "preview": canonical_args[:160],
                                "tools_used": tool_calls_used,
                                "budget": tool_budget,
                            },
                        )

                    tool_obj = tools_by_name.get(t_name)
                    tool_status = "completed"
                    if tool_obj is None:
                        tool_status = "error"
                        t_output = (
                            f"Permission Denied: Tool '{t_name}' is not permitted for agent '{agent_cfg.name}'. "
                            f"Allowed tools: {', '.join(sorted(allowed_tool_names)) or 'none'}."
                        )
                    else:
                        try:
                            t_output = str(tool_obj.invoke(t_args))
                            if t_output.startswith(("Error:", "Execution Error:", "Permission Denied:")):
                                tool_status = "error"
                        except GraphInterrupt:
                            _save_pause_state(
                                resume_stage="tool_batch",
                                pending_tool_calls=tool_calls,
                                pending_start_idx=tc_idx,
                            )
                            raise
                        except Exception as err:
                            tool_status = "error"
                            t_output = f"Error executing tool {t_name}: {err}"

                    tool_calls_used += 1
                    if is_execution_tool(t_name) and tool_status == "completed":
                        # Workspace state changed on disk; allow fresh re-reads or re-running checks
                        seen_calls.clear()
                        if t_name in ("create_file", "replace_content"):
                            fp_val = str(t_args.get("filepath") or "").strip().replace("\\", "/")
                            if fp_val:
                                files_touched.append(fp_val)
                    else:
                        seen_calls[call_key] = seen_calls.get(call_key, 0) + 1
                        if tool_status == "error":
                            unresolved_issues.append(f"{t_name}: {t_output[:160]}")

                    new_sources, new_artifacts = extract_sources_and_artifacts(t_name, t_args, t_output)
                    sources.extend(new_sources)
                    artifacts.extend(new_artifacts)

                    # Auto-offload oversized raw tool output to thread artifact scratchpad
                    delivered_output, offloaded_uri = maybe_offload_output(
                        t_output,
                        context_policy=agent_cfg.context_policy,
                        thread_id=resolved_thread,
                        label=f"{agent_cfg.id}_{t_name}",
                    )
                    if offloaded_uri:
                        artifacts.append(offloaded_uri)

                    if delegation_depth > 0:
                        emit_stream(
                            writer,
                            {
                                "event": "subagent_tool",
                                "subagent_id": resolved_run_id,
                                "role": agent_cfg.name,
                                "tool_call_id": t_id,
                                "tool": t_name,
                                "status": tool_status,
                                "preview": delivered_output[:240],
                                "tools_used": tool_calls_used,
                                "budget": tool_budget,
                            },
                        )

                    local_messages.append(
                        ToolMessage(content=delivered_output, name=t_name or "tool", tool_call_id=t_id)
                    )

                # 2. Handle dynamic `delegate_to_<id>` handoff calls
                if handoff_calls:
                    if delegation_depth >= effective_max_depth:
                        for idx, tc in enumerate(handoff_calls):
                            t_id = str(tc.get("id") or f"handoff_blocked_{idx}")
                            t_name = str(tc.get("name") or "delegate")
                            local_messages.append(
                                ToolMessage(
                                    content=(
                                        f"Delegation depth limit reached ({delegation_depth}/{effective_max_depth}). "
                                        "Complete this task directly without spawning further subagents."
                                    ),
                                    name=t_name,
                                    tool_call_id=t_id,
                                )
                            )
                        return "ok"

                    default_child_budget = max(1, int(self._settings_fn().get("default_subagent_budget", 8)))
                    try:
                        dispatches = parse_handoff_tool_calls(
                            handoff_calls,
                            parent_agent_id=agent_cfg.id,
                            allowed_subagents=agent_cfg.capabilities.allowed_subagents,
                            delegation_depth=delegation_depth + 1,
                            max_parallel=max_parallel,
                            default_budget=default_child_budget,
                        )
                    except (ValueError, ValidationError) as err:
                        for idx, tc in enumerate(handoff_calls):
                            t_id = str(tc.get("id") or f"handoff_err_{idx}")
                            local_messages.append(
                                ToolMessage(
                                    content=f"Delegation rejected: {err}",
                                    name=str(tc.get("name") or "delegate"),
                                    tool_call_id=t_id,
                                )
                            )
                        return "ok"

                    if defer_delegation:
                        pending_delegations = dispatches
                        return "deferred"

                    child_outcomes = self._execute_delegation_batch(
                        dispatches,
                        config=config,
                        project_path=resolved_path,
                        project_name=resolved_name,
                        project_rules=project_rules,
                        thread_id=resolved_thread,
                        inherited_max_depth=effective_max_depth,
                    )
                    for cid, child_out in child_outcomes:
                        cr = child_out.task_result
                        child_results.append(cr)
                        child_tokens.append(dict(cr.tokens))
                        child_tokens.extend(child_out.child_tokens)
                        sources.extend(s.model_dump() for s in cr.sources)
                        artifacts.extend(cr.artifacts)
                        files_touched.extend(cr.files_touched)
                        unresolved_issues.extend(cr.unresolved_issues)
                        tool_calls_used += 1
                        report_block = (
                            f"[Subagent Report: {cr.role} ({cr.status})]\n"
                            f"{cr.summary}\n"
                            + (f"Files Touched: {', '.join(cr.files_touched)}\n" if cr.files_touched else "")
                            + (f"Artifacts: {', '.join(cr.artifacts)}\n" if cr.artifacts else "")
                            + (f"Unresolved Issues: {'; '.join(cr.unresolved_issues)}\n" if cr.unresolved_issues else "")
                        ).strip()
                        local_messages.append(
                            ToolMessage(
                                content=report_block,
                                name=f"{HANDOFF_TOOL_PREFIX}{cr.agent_id}",
                                tool_call_id=cid,
                            )
                        )

                return "ok"

            if resume_stage == "tool_batch" and pending_tool_calls is not None:
                batch_res = _run_tool_batch(pending_tool_calls, start_idx=pending_start_idx)
                if batch_res == "cancelled":
                    final_text = f"Agent '{agent_cfg.name}' cancelled by user."
                    _enter(RuntimePhase.COMPLETED)
                    return _finalize()
                if batch_res == "deferred":
                    return _finalize()

            max_turns = tool_budget + 2
            turn = 0
            while status != "cancelled" and turn < max_turns:
                turn += 1
                if cancel_event and cancel_event.is_set():
                    status = "cancelled"
                    final_text = f"Agent '{agent_cfg.name}' cancelled by user."
                    break

                if tool_calls_used >= tool_budget:
                    break

                local_messages = compact_messages_if_needed(
                    local_messages,
                    max_chars=agent_cfg.context_policy.compaction_threshold_chars,
                    keep_recent=agent_cfg.context_policy.compaction_keep_recent,
                )
                prompt_chars = sum(len(content_to_text(getattr(m, "content", ""))) for m in local_messages)
                try:
                    resp, used_model, step_fb = self._invoke_step_llm(
                        messages=local_messages,
                        bundle=bundle,
                        model_id=model_id,
                        temperature=temperature,
                        tools=exec_tools,
                        runnable_cache=runnable_cache,
                    )
                    used_fallback = used_fallback or step_fb
                except Exception as err:
                    status = "fallback"
                    error_text = str(err)
                    final_text = f"Agent '{agent_cfg.name}' encountered a model error: {err}"
                    if delegation_depth == 0:
                        emit_stream(writer, {"event": "model_error", "error": str(err), "retryable": True})
                    _enter(RuntimePhase.FALLBACK)
                    return _finalize()

                toks = extract_msg_tokens(resp, prompt_chars=prompt_chars)
                total_tokens["input"] += toks["input"]
                total_tokens["output"] += toks["output"]
                total_tokens["total"] += toks["total"]

                raw_content = content_to_text(getattr(resp, "content", "")).strip()
                clean_content, inline_think = extract_think_blocks(raw_content)
                native_think = extract_native_reasoning(resp)
                if native_think and inline_think and inline_think != native_think:
                    reasoning = f"{native_think}\n\n{inline_think}"
                else:
                    reasoning = native_think or inline_think

                t_calls = list(getattr(resp, "tool_calls", None) or [])
                if not t_calls and exec_tools and ("<tool_call>" in clean_content or '"arguments"' in clean_content):
                    extracted = extract_fallback_tool_calls(clean_content, allowed_names=allowed_tool_names)
                    if extracted:
                        t_calls = extracted
                        resp = AIMessage(
                            content=clean_content,
                            tool_calls=t_calls,
                            additional_kwargs=dict(getattr(resp, "additional_kwargs", {}) or {}),
                        )

                if reasoning:
                    self._emit_thought(
                        writer,
                        bundle=bundle,
                        run_id=resolved_run_id,
                        delegation_depth=delegation_depth,
                        reasoning_text=reasoning,
                    )
                elif t_calls and clean_content and delegation_depth > 0:
                    self._emit_thought(
                        writer,
                        bundle=bundle,
                        run_id=resolved_run_id,
                        delegation_depth=delegation_depth,
                        reasoning_text=clean_content,
                    )

                local_messages.append(resp)

                if not t_calls:
                    _enter(RuntimePhase.SYNTHESIZING)
                    final_text = clean_content or "Completed without additional commentary."
                    status = "completed"
                    _enter(RuntimePhase.COMPLETED)
                    return _finalize()

                batch_res = _run_tool_batch(t_calls, start_idx=0)
                if batch_res == "cancelled":
                    final_text = f"Agent '{agent_cfg.name}' cancelled by user."
                    _enter(RuntimePhase.COMPLETED)
                    return _finalize()
                if batch_res == "deferred":
                    return _finalize()

            # ------------------------------------------------------------------
            # PHASE 3: SYNTHESIZING (Budget wrap-up when loop hits tool_budget)
            # ------------------------------------------------------------------
            if status == "cancelled":
                final_text = final_text or f"Agent '{agent_cfg.name}' cancelled by user."
                _enter(RuntimePhase.COMPLETED)
                return _finalize()

            _enter(RuntimePhase.SYNTHESIZING)
            status = "budget_reached"
            local_messages.append(
                HumanMessage(
                    content=(
                        f"Tool budget reached ({tool_calls_used}/{tool_budget}). Do NOT request further tools. "
                        f"Synthesize all findings gathered so far into a concise final report matching:\n{expected_output}"
                    )
                )
            )
            local_messages = compact_messages_if_needed(
                local_messages,
                max_chars=agent_cfg.context_policy.compaction_threshold_chars,
                keep_recent=agent_cfg.context_policy.compaction_keep_recent,
            )
            prompt_chars = sum(len(content_to_text(getattr(m, "content", ""))) for m in local_messages)
            try:
                wrap_resp, used_model, step_fb = self._invoke_step_llm(
                    messages=local_messages,
                    bundle=bundle,
                    model_id=model_id,
                    temperature=temperature,
                    tools=[],
                    runnable_cache=runnable_cache,
                )
                used_fallback = used_fallback or step_fb
                toks = extract_msg_tokens(wrap_resp, prompt_chars=prompt_chars)
                total_tokens["input"] += toks["input"]
                total_tokens["output"] += toks["output"]
                total_tokens["total"] += toks["total"]
                cleaned_wrap, _ = extract_think_blocks(content_to_text(getattr(wrap_resp, "content", "")).strip())
                final_text = cleaned_wrap or "Budget reached; see cited sources."
                _enter(RuntimePhase.COMPLETED)
            except Exception as err:
                status = "fallback"
                error_text = str(err)
                final_text = f"Budget reached ({tool_calls_used}/{tool_budget}); synthesis failed: {err}"
                _enter(RuntimePhase.FALLBACK)

            return _finalize()
        finally:
            if mcp_session is not None:
                mcp_session.close()
            workspace_manager.active_workspace_ctx.reset(ws_token)
            active_thread_id_ctx.reset(tid_token)

    def _collect_supervisor_memory_vars(
        self,
        messages: Sequence[BaseMessage],
        *,
        store_fn: Optional[Callable[[], Any]] = None,
    ) -> Dict[str, str]:
        from bludai.core.memory import get_store
        from bludai.core.skills_manager import skills_manager

        skills_prompt = skills_manager.get_skill_system_prompt_addition()

        facts = "None"
        try:
            active_store = store_fn() if store_fn is not None else get_store()
            if active_store:
                results = active_store.search(("facts", "user"))
                if results:
                    facts = "\n- ".join([item.value.get("fact", str(item.value)) for item in results])
        except Exception:
            pass

        semantic_memories = "None"
        last_user_text = ""
        for msg in reversed(messages):
            if isinstance(msg, HumanMessage) or getattr(msg, "type", "") == "human":
                last_user_text = content_to_text(msg.content).strip()
                break
        trivial_greetings = {"hi", "hello", "hey", "yo", "ping", "thanks", "thank you", "ok", "okay", "test"}
        if last_user_text and len(last_user_text) >= 12 and last_user_text.lower().rstrip("!.?") not in trivial_greetings:
            try:
                from bludai.core.vector_store import vector_store

                vector_hits = vector_store.search_memory(last_user_text, n_results=3)
                if vector_hits:
                    semantic_memories = "\n- ".join(vector_hits)
            except Exception:
                pass

        return {
            "skills_prompt": skills_prompt,
            "long_term_facts": facts,
            "semantic_memory": semantic_memories,
        }

    def run_supervisor_turn(
        self,
        state: Mapping[str, Any],
        *,
        config: Optional[RunnableConfig] = None,
        store_fn: Optional[Callable[[], Any]] = None,
        settings_fn: Optional[Callable[[], Dict[str, Any]]] = None,
        emit_event_fn: Optional[Callable[..., Any]] = None,
    ) -> Dict[str, Any]:
        """
        Execute one LangGraph Lead Orchestrator turn driven strictly by `agents/lead_orchestrator/`.
        Enforces planning-first tool gating when `planning_policy.require_plan_first == "always"`,
        synthesizes dynamic `delegate_to_<id>` tools, preserves nullable temperature, and emits
        canonical SSE reasoning/error telemetry.
        """
        cfg_configurable = (config or {}).get("configurable", {}) if isinstance(config, dict) else {}
        thread_id = str(cfg_configurable.get("thread_id") or "default")
        writer = get_stream_writer_safe()
        get_cfg = settings_fn or self._settings_fn
        emit_ev = emit_event_fn or self._emit_event_fn

        cancel_event = cfg_configurable.get("cancel_event") or run_manager.get_cancel_event(thread_id)
        if cancel_event and cancel_event.is_set():
            emit_stream(writer, {"event": "cancelled", "node": "lead_agent"})
            return {
                "messages": [AIMessage(content="Execution cancelled by user.", additional_kwargs={"agent": "Supervisor"})],
                "next": "FINISH",
                "final_draft": "Execution cancelled by user.",
                "needs_verification": False,
            }

        bundle = self.loader.get_lead_orchestrator()
        if bundle is None:
            err_msg = "No enabled Lead Orchestrator supervisor bundle is configured in agents/."
            emit_stream(writer, {"event": "model_error", "error": err_msg, "retryable": False})
            return {
                "messages": [AIMessage(content=err_msg, additional_kwargs={"agent": "Supervisor"})],
                "next": "FINISH",
                "final_draft": err_msg,
                "needs_verification": False,
            }

        agent_cfg = bundle.config
        project_path = str(state.get("project_path") or workspace_manager.get_active_path())
        project_name = str(state.get("project_name") or os.path.basename(project_path) or project_path)
        project_rules = str(state.get("project_rules") or workspace_manager.scan_project_rules(project_path) or "")
        existing_plan = list(state.get("plan") or [])
        existing_artifacts = list(state.get("artifacts") or [])
        raw_messages = list(state.get("messages") or [])

        mem_vars = self._collect_supervisor_memory_vars(raw_messages, store_fn=store_fn)
        if not existing_plan and state.get("checklist"):
            mem_vars["current_plan"] = str(state["checklist"])

        # Physical tool gating: when require_plan_first == "always" and no plan exists, bind ONLY save_plan
        planning_only = agent_cfg.planning_policy.require_plan_first == "always" and not existing_plan
        mcp_session = None
        try:
            mcp_tools: List[BaseTool] = []
            if not planning_only and agent_cfg.capabilities.mcp_servers:
                mcp_session = open_mcp_session(
                    agent_cfg.capabilities.mcp_servers,
                    thread_id=thread_id,
                    cancel_event=cancel_event,
                ).connect()
                mcp_tools = list(mcp_session.tools)

            system_prompt = self._render_system_prompt(
                bundle,
                project_path=project_path,
                project_name=project_name,
                project_rules=project_rules,
                budget=agent_cfg.guardrails.max_steps,
                plan_steps=existing_plan,
                artifacts=existing_artifacts,
                prompt_vars=mem_vars,
                delegation_depth=0,
                effective_max_depth=agent_cfg.guardrails.max_delegation_depth,
                extra_tool_names=[t.name for t in mcp_tools],
            )

            if planning_only:
                bound_tools = self._get_planning_tools(bundle)
            else:
                bound_tools = self._get_execution_tools(
                    bundle,
                    delegation_depth=0,
                    effective_max_depth=agent_cfg.guardrails.max_delegation_depth,
                    extra_tools=mcp_tools,
                )
            bound_tool_names = {t.name for t in bound_tools}
            fallback_tool_names = set(bound_tool_names)
            if not planning_only and agent_cfg.capabilities.allowed_subagents:
                fallback_tool_names.add("spawn_subagents")

            lead_model = resolve_agent_model(
                agent_cfg,
                override_model=state.get("lead_model"),
                settings_fn=get_cfg,
            )
            req_temp = state.get("temperature")
            temperature = float(req_temp) if req_temp is not None else agent_cfg.llm.temperature

            history = sanitize_chat_history(raw_messages)
            prompt_messages: List[BaseMessage] = compact_messages_if_needed(
                [SystemMessage(content=system_prompt)] + history,
                max_chars=agent_cfg.context_policy.compaction_threshold_chars,
                keep_recent=agent_cfg.context_policy.compaction_keep_recent,
            )

            max_plan_attempts = 1 + max(0, agent_cfg.guardrails.max_retries_per_task) if planning_only else 1
            response: Any = None
            used_model = lead_model
            content_str = ""
            raw_content_str = ""
            reasoning_text = ""
            tool_calls: List[Dict[str, Any]] = []

            for attempt in range(max_plan_attempts):
                try:
                    response, used_model, _used_fb = self._invoke_step_llm(
                        messages=prompt_messages,
                        bundle=bundle,
                        model_id=lead_model,
                        temperature=temperature,
                        tools=bound_tools,
                    )
                except Exception as err:
                    err_msg = f"Lead Agent encountered a model error: {err}"
                    emit_stream(writer, {"event": "model_error", "error": str(err), "retryable": True})
                    return {
                        "messages": [AIMessage(content=err_msg, additional_kwargs={"agent": agent_cfg.name})],
                        "next": "FINISH",
                        "final_draft": err_msg,
                        "needs_verification": False,
                    }

                raw_content_str = content_to_text(getattr(response, "content", "")).strip()
                content_str, inline_think = extract_think_blocks(raw_content_str)
                native_reasoning = extract_native_reasoning(response)
                if native_reasoning and inline_think and inline_think != native_reasoning:
                    reasoning_text = f"{native_reasoning}\n\n{inline_think}"
                else:
                    reasoning_text = native_reasoning or inline_think

                tool_calls = list(getattr(response, "tool_calls", None) or [])
                if not tool_calls and ("<tool_call>" in content_str or '"arguments"' in content_str):
                    extracted = extract_fallback_tool_calls(content_str, allowed_names=fallback_tool_names)
                    if extracted:
                        tool_calls = extracted

                if planning_only and not tool_calls and attempt < max_plan_attempts - 1:
                    prompt_messages.append(AIMessage(content=content_str))
                    prompt_messages.append(
                        HumanMessage(
                            content="Planning policy requires a structured plan first. Call `save_plan` with 1 or more steps."
                        )
                    )
                    continue
                break
        finally:
            if mcp_session is not None:
                mcp_session.close()

        add_kwargs = dict(getattr(response, "additional_kwargs", {}) or {})
        add_kwargs["agent"] = agent_cfg.name
        if reasoning_text:
            add_kwargs["reasoning_content"] = reasoning_text
            emit_stream(
                writer,
                {
                    "event": "lead_thought",
                    "node": "lead_agent",
                    "content": reasoning_text,
                },
            )

        if content_str != raw_content_str or (tool_calls and not getattr(response, "tool_calls", None)):
            response = AIMessage(
                content=content_str,
                tool_calls=tool_calls,
                additional_kwargs=add_kwargs,
                response_metadata=dict(getattr(response, "response_metadata", {}) or {}),
                usage_metadata=getattr(response, "usage_metadata", None),
            )
        elif hasattr(response, "additional_kwargs") and isinstance(response.additional_kwargs, dict):
            response.additional_kwargs.update(add_kwargs)

        emit_ev(
            thread_id=thread_id,
            event_type="lead_agent_turn",
            node="lead_agent",
            content=content_str[:500],
            metadata={"model": used_model, "tool_calls": [tc.get("name") for tc in tool_calls]},
        )

        if tool_calls:
            return {
                "messages": [response],
                "next": "lead_dispatch",
                "needs_verification": False,
            }

        verify_setting = state.get("verify_citations")
        if verify_setting is None:
            verify_setting = bool(get_cfg().get("verify_citations", True))
        has_sources = len(state.get("collected_sources") or []) > 0
        has_post_processor = self.loader.get_post_processor() is not None
        needs_verification = bool(verify_setting and has_sources and has_post_processor)

        return {
            "messages": [response],
            "next": "FINISH",
            "final_draft": content_str,
            "verify_citations": bool(verify_setting),
            "needs_verification": needs_verification,
        }

    def run_post_processor(
        self,
        state: Mapping[str, Any],
        *,
        config: Optional[RunnableConfig] = None,
        agent_id: str = "citation_verifier",
        emit_event_fn: Optional[Callable[..., Any]] = None,
    ) -> Dict[str, Any]:
        """
        Execute a configured post-processor bundle (default `agents/citation_verifier/`)
        against `final_draft` and `collected_sources`. Fails open on cancellation or LLM errors.
        """
        cfg_configurable = (config or {}).get("configurable", {}) if isinstance(config, dict) else {}
        thread_id = str(cfg_configurable.get("thread_id") or "default")
        writer = get_stream_writer_safe()
        emit_ev = emit_event_fn or self._emit_event_fn

        final_draft = str(state.get("final_draft") or "").strip()
        sources = dedupe_sources(list(state.get("collected_sources") or []))
        artifacts = dedupe_list(list(state.get("artifacts") or []))

        bundle = self.loader.get_post_processor(agent_id)
        if bundle is None or not state.get("verify_citations") or not final_draft or not sources:
            return {"needs_verification": False}

        cancel_event = cfg_configurable.get("cancel_event") or run_manager.get_cancel_event(thread_id)
        if cancel_event and cancel_event.is_set():
            emit_stream(
                writer,
                {
                    "event": "verifier_done",
                    "status": "skipped",
                    "sources_checked": 0,
                    "summary": "Citation verification skipped (execution cancelled).",
                    "tokens": {"input": 0, "output": 0, "total": 0},
                },
            )
            return {"needs_verification": False}

        emit_stream(
            writer,
            {
                "event": "verifier_start",
                "sources_count": len(sources),
            },
        )

        project_path = str(state.get("project_path") or workspace_manager.get_active_path())
        project_name = str(state.get("project_name") or os.path.basename(project_path) or project_path)
        project_rules = str(state.get("project_rules") or "")

        system_prompt = self._render_system_prompt(
            bundle,
            project_path=project_path,
            project_name=project_name,
            project_rules=project_rules,
            budget=bundle.config.guardrails.max_steps,
            artifacts=artifacts,
            delegation_depth=0,
            effective_max_depth=0,
        )
        user_prompt = (
            f"{format_sources_block(sources, artifacts)}\n\n"
            f"[DRAFT ANSWER TO VERIFY]\n{final_draft}"
        )

        verifier_tokens: Dict[str, int] = {"input": 0, "output": 0, "total": 0}
        try:
            model_id = resolve_agent_model(bundle.config, settings_fn=self._settings_fn)
            # Respect nullable temperature from bundle config (never force 0.0 in Python)
            response, _used_model, _used_fb = self._invoke_step_llm(
                messages=[
                    SystemMessage(content=system_prompt),
                    HumanMessage(content=user_prompt),
                ],
                bundle=bundle,
                model_id=model_id,
                temperature=bundle.config.llm.temperature,
                tools=[],
            )
            verifier_tokens = extract_msg_tokens(
                response,
                prompt_chars=len(system_prompt) + len(user_prompt),
            )
            raw_verified = content_to_text(getattr(response, "content", "")).strip()
            verified_text, _ = extract_think_blocks(raw_verified)
            if not verified_text:
                raise ValueError("Verifier model returned empty response.")
        except Exception as err:
            summary = f"Verifier failed open (original draft preserved): {err}"
            emit_stream(
                writer,
                {
                    "event": "verifier_done",
                    "status": "error",
                    "sources_checked": len(sources),
                    "summary": summary,
                    "tokens": dict(verifier_tokens),
                },
            )
            emit_ev(
                thread_id=thread_id,
                event_type="verifier_error",
                node="citation_verifier",
                content=summary,
                metadata={"sources_count": len(sources), "tokens": dict(verifier_tokens)},
            )
            return {"needs_verification": False}

        summary = f"Verified citations against {len(sources)} retrieved source(s)."
        emit_stream(
            writer,
            {
                "event": "verifier_done",
                "status": "completed",
                "sources_checked": len(sources),
                "summary": summary,
                "tokens": dict(verifier_tokens),
            },
        )
        emit_ev(
            thread_id=thread_id,
            event_type="verifier_complete",
            node="citation_verifier",
            content=summary,
            metadata={"sources_checked": len(sources), "tokens": dict(verifier_tokens)},
        )

        verified_msg = AIMessage(
            content=verified_text,
            additional_kwargs={"agent": bundle.config.name, "verified": True},
            response_metadata=dict(getattr(response, "response_metadata", {}) or {}),
            usage_metadata=getattr(response, "usage_metadata", None),
        )

        return {
            "final_draft": verified_text,
            "needs_verification": False,
            "messages": [verified_msg],
        }
