import os
import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables.config import RunnableConfig

from bludai.core.agent_manager import agent_manager
from bludai.core.llm_client import get_llm_client
from bludai.core.memory import get_store
from bludai.core.models_manager import models_manager
from bludai.core.run_manager import run_manager
from bludai.core.settings_manager import settings_manager
from bludai.core.skills_manager import skills_manager
from bludai.core.state import AgentState
from bludai.core.telemetry import emit_semantic_event
from bludai.core.workspace_manager import workspace_manager
from bludai.nodes.worker import _content_to_text, _emit_stream, _get_stream_writer_safe, extract_fallback_tool_calls
from bludai.tools.lead_tools import format_plan_markdown, lead_tools

LEAD_TOOL_NAMES = {t.name for t in lead_tools}
_FENCE_SPLIT_RE = re.compile(r"(```[\s\S]*?```)")
_THINK_TAG_RE = re.compile(r"<(?:think|thinking)>([\s\S]*?)</(?:think|thinking)>", re.IGNORECASE)


def extract_think_blocks(text: str) -> Tuple[str, str]:
    """
    Strip top-level <think>...</think> and <thinking>...</thinking> blocks outside
    fenced markdown code blocks, returning (cleaned_text, extracted_reasoning).
    """
    if not text or "<think" not in text.lower():
        return (text or "").strip(), ""

    thoughts: List[str] = []
    out_parts: List[str] = []
    segments = _FENCE_SPLIT_RE.split(text)

    for idx, seg in enumerate(segments):
        if idx % 2 == 1:
            # Inside ```...``` fenced code block: preserve verbatim
            out_parts.append(seg)
            continue

        def _capture(match: re.Match) -> str:
            inner = match.group(1).strip()
            if inner:
                thoughts.append(inner)
            return ""

        out_parts.append(_THINK_TAG_RE.sub(_capture, seg))

    cleaned = "".join(out_parts).strip()
    reasoning = "\n\n".join(thoughts).strip()
    return cleaned, reasoning


def _extract_native_reasoning(response: Any) -> str:
    add_kw = getattr(response, "additional_kwargs", None) or {}
    if isinstance(add_kw, dict) and add_kw.get("reasoning_content"):
        return str(add_kw["reasoning_content"]).strip()
    resp_meta = getattr(response, "response_metadata", None) or {}
    if isinstance(resp_meta, dict):
        msg_meta = resp_meta.get("message")
        if isinstance(msg_meta, dict) and msg_meta.get("reasoning_content"):
            return str(msg_meta["reasoning_content"]).strip()
    return ""


def _resolve_lead_model(state: AgentState) -> str:
    explicit = (state.get("lead_model") or "").strip()
    if explicit:
        return explicit
    for role_key in ("LeadAgent", "Supervisor"):
        assigned = models_manager.roles.get(role_key)
        if assigned:
            return assigned
    return models_manager.get_best_default_model()


def _sanitize_chat_history(raw_messages: List[BaseMessage]) -> List[BaseMessage]:
    """
    Maintain strict ChatML / OpenAI / Anthropic tool-call protocol compliance:
    - Strip any mid-stream SystemMessages
    - Ensure every AIMessage(tool_calls=...) is immediately followed by matching ToolMessages
      for ALL its tool_call_ids (otherwise downgrade the unmatched AIMessage to plain text)
    - Drop any orphaned ToolMessages
    """
    cleaned: List[BaseMessage] = []
    i = 0
    n = len(raw_messages)

    while i < n:
        m = raw_messages[i]
        if isinstance(m, SystemMessage) or isinstance(m, ToolMessage):
            i += 1
            continue

        if isinstance(m, AIMessage) and getattr(m, "tool_calls", None):
            expected_ids = [
                tc.get("id") for tc in m.tool_calls if isinstance(tc, dict) and tc.get("id")
            ]
            expected_set = set(expected_ids)
            matched_tools: List[ToolMessage] = []
            matched_ids: set = set()
            j = i + 1
            while j < n and isinstance(raw_messages[j], ToolMessage):
                tm = raw_messages[j]
                tc_id = getattr(tm, "tool_call_id", None)
                if tc_id in expected_set and tc_id not in matched_ids:
                    matched_tools.append(tm)
                    matched_ids.add(tc_id)
                j += 1

            if expected_set and expected_set == matched_ids:
                cleaned.append(m)
                cleaned.extend(matched_tools)
            else:
                # Incomplete historical tool turn: preserve plain text without dangling tool_calls
                text = _content_to_text(m.content).strip()
                if text:
                    cleaned.append(AIMessage(content=text, additional_kwargs=dict(m.additional_kwargs or {})))
            i = j
            continue

        cleaned.append(m)
        i += 1

    return cleaned


def _build_lead_system_prompt(state: AgentState, enabled_agents: List[Dict[str, Any]]) -> str:
    now_str = datetime.now().strftime("%A, %B %d, %Y %H:%M:%S")
    proj_path = state.get("project_path") or workspace_manager.get_active_path()
    proj_name = state.get("project_name") or os.path.basename(proj_path) or proj_path

    roster_lines = []
    for a in enabled_agents:
        a_name = a.get("name", "Specialist")
        a_title = a.get("title", "")
        a_desc = a.get("description", "")
        a_tools = ", ".join(a.get("tools", [])) or "No tools"
        roster_lines.append(f"- `{a_name}` ({a_title}): {a_desc} [Tools: {a_tools}]")
    roster_section = "\n".join(roster_lines) if roster_lines else "- None (answer directly)"

    skills_prompt = skills_manager.get_skill_system_prompt_addition()

    # Long-term memory facts from BaseStore
    facts = "None"
    try:
        store = get_store()
        if store:
            results = store.search(("facts", "user"))
            if results:
                facts = "\n- ".join([item.value.get("fact", str(item.value)) for item in results])
    except Exception:
        pass

    # Semantic long-term memory from ChromaDB (skip trivial short prompts & empty stores)
    semantic_memories = "None"
    last_user_text = ""
    for msg in reversed(state.get("messages", [])):
        if isinstance(msg, HumanMessage) or getattr(msg, "type", "") == "human":
            last_user_text = _content_to_text(msg.content).strip()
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

    custom_rules = settings_manager.get_system_instructions()
    project_rules = state.get("project_rules") or workspace_manager.scan_project_rules(proj_path)

    plan_steps = state.get("plan") or []
    plan_block = format_plan_markdown(plan_steps) if plan_steps else (state.get("checklist") or "None yet")

    artifacts = state.get("artifacts") or []
    artifacts_block = "\n".join(f"- {a}" for a in dict.fromkeys(artifacts)) if artifacts else "None"

    max_parallel = max(1, min(int(settings_manager.get_settings().get("max_parallel_subagents", 5)), 10))
    default_budget = max(1, int(settings_manager.get_settings().get("default_subagent_budget", 8)))

    sections = [
        "You are the Lead Agent (Orchestrator) of Bludai, a local-first parallel multi-agent research and engineering system.",
        f"[SYSTEM CONTEXT]\n- Current Date and Time: {now_str}\n- Active Workspace: {proj_name} ({proj_path})",
        f"[ACTIVE SPECIALIST ROSTER]\n{roster_section}",
        (
            "[EFFORT-SCALING & ORCHESTRATION DIRECTIVES]\n"
            "1. Simple / Direct Queries (greetings, conceptual explanations, current date/time, memory lookups): "
            "Answer directly in 1 turn. Do NOT call `spawn_subagents` or `save_plan`.\n"
            "2. Focused Single-Angle Tasks (look up one doc, inspect one module, or make targeted code edits + run tests): "
            f"Call `spawn_subagents` with 1 focused task (`Coder` for edits + verification; `Researcher` or `CodebaseExplorer` for lookup) "
            f"and a tight `max_tool_calls` budget (typically 5-{min(10, default_budget)}).\n"
            "3. Complex / Comparative / Multi-Angle Tasks (deep web research, architecture reviews, multi-area security/quality/test audits): "
            f"First call `save_plan` with structured steps, then call `spawn_subagents` with 2-{max_parallel} PARALLEL tasks "
            "with explicit non-overlapping `boundaries`, distinct investigative angles, and clear `output_format`.\n"
            "4. Coding Rule: Never split tightly coupled code edits and test verification across multiple parallel `Coder` subagents. "
            "Parallelize read-only exploration (`CodebaseExplorer` / `Researcher` / `CodeReviewer`) first if needed, "
            "then delegate implementation + verification to a single `Coder` subagent.\n"
            "5. Compression & Artifacts: Subagents operate in isolated context windows and return compressed reports plus `artifact://` references. "
            "Instruct subagents to store bulky tables or raw extracts via `write_artifact`; call `read_artifact` only when full detail is required.\n"
            "6. Update `save_plan` as phases finish, synthesize all verified subagent findings into a clear grounded final answer with citations, "
            "and invoke tools via native JSON function calling (`save_plan`, `spawn_subagents`, `read_artifact`, `list_artifacts`)."
        ),
        f"[CURRENT PLAN]\n{plan_block}",
        f"[SESSION ARTIFACTS]\n{artifacts_block}",
        f"[SEMANTIC LONG-TERM MEMORY]\n- {semantic_memories}",
        f"[LONG-TERM FACTS]\n- {facts}",
    ]

    if skills_prompt:
        sections.append(skills_prompt)
    if custom_rules:
        sections.append(f"[USER CUSTOM INSTRUCTIONS]\n{custom_rules}")
    if project_rules:
        sections.append(f"[PROJECT WORKSPACE RULES]\n{project_rules}")

    return "\n\n".join(sections)


def supervisor_node(state: AgentState, config: Optional[RunnableConfig] = None) -> Dict[str, Any]:
    """
    Anthropic-style Lead Agent orchestrator.
    Uses native tool calling (`save_plan`, `spawn_subagents`, `read_artifact`, `list_artifacts`)
    with effort scaling and an XML/JSON fallback parser for open models.
    """
    cfg_configurable = (config or {}).get("configurable", {}) if isinstance(config, dict) else {}
    thread_id = str(cfg_configurable.get("thread_id") or "default")
    writer = _get_stream_writer_safe()

    cancel_event = cfg_configurable.get("cancel_event") or run_manager.get_cancel_event(thread_id)
    if cancel_event and cancel_event.is_set():
        _emit_stream(writer, {"event": "cancelled", "node": "lead_agent"})
        return {
            "messages": [AIMessage(content="Execution cancelled by user.", additional_kwargs={"agent": "Supervisor"})],
            "next": "FINISH",
            "final_draft": "Execution cancelled by user.",
            "needs_verification": False,
        }

    enabled_agents = agent_manager.get_enabled_agents()
    system_prompt = _build_lead_system_prompt(state, enabled_agents)

    lead_model = _resolve_lead_model(state)
    temperature = state.get("temperature")
    llm = get_llm_client(
        role="Supervisor",
        model_id=lead_model,
        temperature=0.2 if temperature is None else float(temperature),
    )
    llm_with_tools = llm.bind_tools(lead_tools)

    history = _sanitize_chat_history(list(state.get("messages") or []))
    messages: List[BaseMessage] = [SystemMessage(content=system_prompt)] + history

    try:
        response = llm_with_tools.invoke(messages)
    except Exception as err:
        err_msg = f"Lead Agent encountered a model error: {err}"
        _emit_stream(writer, {"event": "model_error", "error": str(err), "retryable": True})
        return {
            "messages": [AIMessage(content=err_msg, additional_kwargs={"agent": "Supervisor"})],
            "next": "FINISH",
            "final_draft": err_msg,
            "needs_verification": False,
        }

    raw_content_str = _content_to_text(getattr(response, "content", "")).strip()
    content_str, inline_think = extract_think_blocks(raw_content_str)
    native_reasoning = _extract_native_reasoning(response)

    reasoning_parts: List[str] = []
    if native_reasoning:
        reasoning_parts.append(native_reasoning)
    if inline_think and inline_think != native_reasoning:
        reasoning_parts.append(inline_think)
    reasoning_text = "\n\n".join(reasoning_parts).strip()

    tool_calls = list(getattr(response, "tool_calls", None) or [])

    if not tool_calls and ("<tool_call>" in content_str or '"arguments"' in content_str):
        extracted = extract_fallback_tool_calls(content_str, allowed_names=LEAD_TOOL_NAMES)
        if extracted:
            tool_calls = extracted

    add_kwargs = dict(getattr(response, "additional_kwargs", {}) or {})
    add_kwargs["agent"] = "Supervisor"
    if reasoning_text:
        add_kwargs["reasoning_content"] = reasoning_text
        _emit_stream(
            writer,
            {
                "event": "lead_thought",
                "node": "lead_agent",
                "content": reasoning_text,
            },
        )

    # Rebuild clean AIMessage if tags were stripped or fallback tool calls were extracted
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

    emit_semantic_event(
        thread_id=thread_id,
        event_type="lead_agent_turn",
        node="lead_agent",
        content=content_str[:500],
        metadata={"model": lead_model, "tool_calls": [tc.get("name") for tc in tool_calls]},
    )

    if tool_calls:
        return {
            "messages": [response],
            "next": "lead_dispatch",
            "needs_verification": False,
        }

    # Final draft / direct answer path
    verify_setting = state.get("verify_citations")
    if verify_setting is None:
        verify_setting = bool(settings_manager.get_settings().get("verify_citations", True))
    has_sources = len(state.get("collected_sources") or []) > 0
    needs_verification = bool(verify_setting and has_sources)

    return {
        "messages": [response],
        "next": "FINISH",
        "final_draft": content_str,
        "verify_citations": bool(verify_setting),
        "needs_verification": needs_verification,
    }


lead_agent_node = supervisor_node
