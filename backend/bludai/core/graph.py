from __future__ import annotations

import functools
import os
import re
import uuid
from typing import Any, Dict, List, Optional, Tuple, Union

from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.runnables.config import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.errors import GraphInterrupt
from langgraph.graph import END, StateGraph
from langgraph.types import Send, interrupt
from pydantic import ValidationError

from bludai.core.memory import get_checkpointer, get_store
from bludai.core.run_manager import run_manager
from bludai.core.settings_manager import settings_manager
from bludai.core.state import AgentState, SubagentReport
from bludai.core.workspace_manager import workspace_manager
from bludai.engine.context_manager import build_task_payload, maybe_offload_output
from bludai.engine.loader import AgentBundle, AgentLoader, get_agent_loader
from bludai.engine.mcp_client import open_mcp_session
from bludai.engine.runtime import AgentRuntime, emit_stream, get_stream_writer_safe
from bludai.schemas.contracts import ExecutionPlan, PlanStepContract
from bludai.tools.artifact_tools import active_thread_id_ctx
from bludai.tools.handoff_factory import HANDOFF_TOOL_PREFIX, parse_handoff_tool_calls
from bludai.tools.lead_tools import (
    calculate_plan_progress,
    format_plan_markdown,
    normalize_plan_steps,
)
from bludai.tools.registry import resolve_tools

_cached_app = None


def _is_dispatch_tool_name(name: str) -> bool:
    return name == "spawn_subagents" or name.startswith(HANDOFF_TOOL_PREFIX)


def _find_latest_ai_tool_message(messages: List[Any]) -> Optional[AIMessage]:
    for m in reversed(messages or []):
        if isinstance(m, AIMessage) and getattr(m, "tool_calls", None):
            return m
    return None


def _validate_plan_for_bundle(
    raw_steps: Any,
    goal: str,
    lead_bundle: Optional[AgentBundle],
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    steps = normalize_plan_steps(raw_steps)
    if not steps:
        return [], None

    if lead_bundle is None:
        return steps, None

    max_steps = lead_bundle.config.planning_policy.max_plan_steps
    if len(steps) > max_steps:
        return [], (
            f"Error: Plan has {len(steps)} steps, exceeding planning_policy.max_plan_steps ({max_steps})."
        )

    raw_list = raw_steps if isinstance(raw_steps, list) else []
    contracts: List[PlanStepContract] = []
    for idx, norm in enumerate(steps):
        raw_item = raw_list[idx] if idx < len(raw_list) and isinstance(raw_list[idx], dict) else {}
        try:
            contracts.append(
                PlanStepContract(
                    id=norm["id"],
                    title=norm["title"],
                    status=norm["status"],  # type: ignore[arg-type]
                    assigned_role=norm.get("assigned_role"),
                    depends_on=list(raw_item.get("depends_on") or []),
                    description=str(raw_item.get("description") or ""),
                )
            )
        except ValidationError as exc:
            return [], f"Error: Invalid plan step: {exc}"

    try:
        plan = ExecutionPlan(goal=goal, steps=contracts)
    except ValidationError as exc:
        return [], f"Error: Invalid execution plan: {exc}"
    return plan.to_state_steps(), None


def _execute_single_lead_tool(
    tc: Dict[str, Any],
    thread_id: str,
    writer: Any,
    *,
    store: Any = None,
    lead_bundle: Optional[AgentBundle] = None,
    project_path: Optional[str] = None,
    extra_tools: Optional[Dict[str, BaseTool]] = None,
) -> Tuple[ToolMessage, Dict[str, Any]]:
    """Execute one non-dispatch Lead Orchestrator tool (`save_plan` or any configured `allowed_tools`)."""
    t_name = str(tc.get("name") or "")
    t_args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
    t_id = str(tc.get("id") or f"lead_tc_{uuid.uuid4().hex[:8]}")
    state_updates: Dict[str, Any] = {}

    if t_name == "save_plan":
        goal = str(t_args.get("goal") or "")
        steps, err = _validate_plan_for_bundle(t_args.get("steps", []), goal, lead_bundle)
        if err:
            return ToolMessage(content=err, name="save_plan", tool_call_id=t_id), state_updates

        progress = calculate_plan_progress(steps)
        checklist = format_plan_markdown(steps)

        if lead_bundle is not None and lead_bundle.config.planning_policy.require_human_approval and steps:
            decision = interrupt(
                {
                    "type": "plan_approval",
                    "agent": lead_bundle.config.name,
                    "agent_id": lead_bundle.id,
                    "goal": goal,
                    "plan": steps,
                    "scope": "plan_approval",
                    "description": f"Approve execution plan for {lead_bundle.config.name} ({len(steps)} steps)?",
                }
            )
            approved = decision is True or (isinstance(decision, dict) and bool(decision.get("approved")))
            if not approved:
                state_updates["next"] = "FINISH"
                state_updates["final_draft"] = "Execution plan rejected by user."
                state_updates["needs_verification"] = False
                return (
                    ToolMessage(content="Execution plan rejected by user.", name="save_plan", tool_call_id=t_id),
                    state_updates,
                )

        state_updates["plan"] = steps
        state_updates["progress"] = progress
        state_updates["checklist"] = checklist

        try:
            active_store = store if store is not None else get_store()
            if active_store is not None:
                active_store.put(
                    ("plans", thread_id),
                    "current",
                    {"steps": steps, "progress": progress, "checklist": checklist},
                )
        except Exception:
            pass

        emit_stream(
            writer,
            {
                "event": "plan_updated",
                "steps": steps,
                "progress": progress,
                "checklist": checklist,
            },
        )
        msg_text = (
            f"Plan saved ({len(steps)} step(s), {progress}% complete):\n{checklist}"
            if steps
            else "Plan cleared (0 steps)."
        )
        return ToolMessage(content=msg_text, name="save_plan", tool_call_id=t_id), state_updates

    allowed_ids = (
        list(lead_bundle.config.capabilities.allowed_tools)
        if lead_bundle is not None
        else ["read_artifact", "list_artifacts"]
    )
    tools_by_name: Dict[str, BaseTool] = {t.name: t for t in resolve_tools(allowed_ids)}
    for k, v in (extra_tools or {}).items():
        tools_by_name.setdefault(k, v)
    tool_obj = tools_by_name.get(t_name)

    if tool_obj is None:
        avail_names = ", ".join(sorted({"save_plan", *tools_by_name.keys()}))
        return (
            ToolMessage(
                content=f"Error: Tool '{t_name}' is not permitted for Lead Agent. Available Lead tools: {avail_names}.",
                name=t_name or "tool",
                tool_call_id=t_id,
            ),
            state_updates,
        )

    tid_token = active_thread_id_ctx.set(thread_id)
    ws_token = workspace_manager.active_workspace_ctx.set(project_path or workspace_manager.get_active_path())
    try:
        out = str(tool_obj.invoke(t_args))
        if lead_bundle is not None and t_name.startswith("mcp__"):
            out, offloaded_uri = maybe_offload_output(
                out,
                context_policy=lead_bundle.config.context_policy,
                thread_id=thread_id,
                label=f"{lead_bundle.id}_{t_name}",
            )
            if offloaded_uri:
                state_updates["artifacts"] = [offloaded_uri]
        return ToolMessage(content=out, name=t_name, tool_call_id=t_id), state_updates
    except GraphInterrupt:
        raise
    except Exception as err:
        return (
            ToolMessage(content=f"Error executing lead tool '{t_name}': {err}", name=t_name, tool_call_id=t_id),
            state_updates,
        )
    finally:
        workspace_manager.active_workspace_ctx.reset(ws_token)
        active_thread_id_ctx.reset(tid_token)


def _open_lead_mcp_tools(
    lead_bundle: Optional[AgentBundle],
    tool_calls: List[Dict[str, Any]],
    *,
    thread_id: str,
    cancel_event: Any,
):
    needs_mcp = bool(
        lead_bundle is not None
        and lead_bundle.config.capabilities.mcp_servers
        and any(str(tc.get("name") or "").startswith("mcp__") for tc in tool_calls if isinstance(tc, dict))
    )
    servers = lead_bundle.config.capabilities.mcp_servers if needs_mcp and lead_bundle is not None else []
    return open_mcp_session(servers, thread_id=thread_id, cancel_event=cancel_event)


def lead_tools_node(
    state: AgentState,
    config: Optional[RunnableConfig] = None,
    *,
    loader: Optional[AgentLoader] = None,
) -> Dict[str, Any]:
    """Execute non-dispatch Lead Agent tools (`save_plan` and configured `allowed_tools`)."""
    cfg_configurable = (config or {}).get("configurable", {}) if isinstance(config, dict) else {}
    thread_id = str(cfg_configurable.get("thread_id") or "default")
    cancel_event = cfg_configurable.get("cancel_event") or run_manager.get_cancel_event(thread_id)
    writer = get_stream_writer_safe()
    active_loader = loader or get_agent_loader()
    lead_bundle = active_loader.get_lead_orchestrator()
    project_path = state.get("project_path") or workspace_manager.get_active_path()

    last_ai = _find_latest_ai_tool_message(state.get("messages", []))
    if not last_ai:
        return {"messages": []}

    tool_messages: List[Any] = []
    state_updates: Dict[str, Any] = {}
    collected_artifacts: List[str] = []
    with _open_lead_mcp_tools(lead_bundle, last_ai.tool_calls, thread_id=thread_id, cancel_event=cancel_event) as mcp_sess:
        extra_map = {t.name: t for t in mcp_sess.tools}
        for tc in last_ai.tool_calls:
            tm, patch = _execute_single_lead_tool(
                tc,
                thread_id=thread_id,
                writer=writer,
                lead_bundle=lead_bundle,
                project_path=project_path,
                extra_tools=extra_map,
            )
            tool_messages.append(tm)
            if patch.get("artifacts"):
                collected_artifacts.extend(patch.pop("artifacts"))
            state_updates.update(patch)
    if collected_artifacts:
        state_updates["artifacts"] = collected_artifacts

    if state_updates.get("next") == "FINISH" and state_updates.get("final_draft"):
        lead_name = lead_bundle.config.name if lead_bundle else "LeadAgent"
        tool_messages.append(
            AIMessage(content=str(state_updates["final_draft"]), additional_kwargs={"agent": lead_name})
        )

    return {"messages": tool_messages, **state_updates}


def prepare_dispatch_node(
    state: AgentState,
    config: Optional[RunnableConfig] = None,
    *,
    loader: Optional[AgentLoader] = None,
) -> Dict[str, Any]:
    """
    Validate dynamic `delegate_to_<id>` and legacy `spawn_subagents` calls, execute any sibling
    Lead tools invoked in the same turn (e.g. `save_plan`), cap concurrency against
    `max_parallel_subagents`, and prepare isolated payloads for concurrent LangGraph `Send()`.
    """
    cfg_configurable = (config or {}).get("configurable", {}) if isinstance(config, dict) else {}
    thread_id = str(cfg_configurable.get("thread_id") or "default")
    cancel_event = cfg_configurable.get("cancel_event") or run_manager.get_cancel_event(thread_id)
    writer = get_stream_writer_safe()
    active_loader = loader or get_agent_loader()
    lead_bundle = active_loader.get_lead_orchestrator()

    last_ai = _find_latest_ai_tool_message(state.get("messages", []))
    if not last_ai:
        return {
            "pending_dispatch_call_id": None,
            "pending_dispatch_call_ids": [],
            "pending_subagent_tasks": [],
        }

    settings = settings_manager.get_settings()
    max_parallel = max(1, min(int(settings.get("max_parallel_subagents", 5)), 10))
    default_budget = max(1, int(settings.get("default_subagent_budget", 8)))

    project_path = state.get("project_path") or workspace_manager.get_active_path()
    project_name = state.get("project_name") or os.path.basename(project_path) or project_path
    project_rules = state.get("project_rules") or workspace_manager.scan_project_rules(project_path)
    temperature = state.get("temperature")

    lead_id = lead_bundle.id if lead_bundle is not None else "lead_orchestrator"
    allowed_subagents = list(lead_bundle.config.capabilities.allowed_subagents) if lead_bundle is not None else []
    lead_max_depth = lead_bundle.config.guardrails.max_delegation_depth if lead_bundle is not None else 2

    sibling_messages: List[ToolMessage] = []
    state_updates: Dict[str, Any] = {}
    collected_artifacts: List[str] = []
    dispatch_call_ids: List[str] = []
    pending_tasks: List[Dict[str, Any]] = []
    batch_nonce = uuid.uuid4().hex[:6]
    task_counter = 0

    with _open_lead_mcp_tools(lead_bundle, last_ai.tool_calls, thread_id=thread_id, cancel_event=cancel_event) as mcp_sess:
        extra_map = {t.name: t for t in mcp_sess.tools}
        for tc in last_ai.tool_calls:
            t_name = str(tc.get("name") or "")
            t_args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
            t_id = str(tc.get("id") or f"dispatch_tc_{uuid.uuid4().hex[:8]}")

            if not _is_dispatch_tool_name(t_name):
                tm, patch = _execute_single_lead_tool(
                    tc,
                    thread_id=thread_id,
                    writer=writer,
                    lead_bundle=lead_bundle,
                    project_path=project_path,
                    extra_tools=extra_map,
                )
                sibling_messages.append(tm)
                if patch.get("artifacts"):
                    collected_artifacts.extend(patch.pop("artifacts"))
                state_updates.update(patch)
                continue

            # Path A: Config-driven dynamic `delegate_to_<agent_id>` handoff call
            if t_name.startswith(HANDOFF_TOOL_PREFIX):
                remaining = max_parallel - len(pending_tasks)
                if remaining <= 0:
                    sibling_messages.append(
                        ToolMessage(
                            content=f"Error: `max_parallel_subagents={max_parallel}` limit reached; skipped `{t_name}`.",
                            name=t_name,
                            tool_call_id=t_id,
                        )
                    )
                    continue

                try:
                    parsed = parse_handoff_tool_calls(
                        [tc],
                        parent_agent_id=lead_id,
                        allowed_subagents=allowed_subagents,
                        delegation_depth=1,
                        max_parallel=remaining,
                        default_budget=default_budget,
                    )
                except (ValueError, ValidationError) as err:
                    sibling_messages.append(
                        ToolMessage(
                            content=f"Delegation rejected: {err}",
                            name=t_name,
                            tool_call_id=t_id,
                        )
                    )
                    continue

                if not parsed:
                    sibling_messages.append(
                        ToolMessage(
                            content=f"Error: No valid task payload parsed for `{t_name}`.",
                            name=t_name,
                            tool_call_id=t_id,
                        )
                    )
                    continue

                _cid, payload = parsed[0]
                task_counter += 1
                target_bundle = active_loader.resolve(payload.target_agent_id, enabled_only=True)
                role_label = target_bundle.config.name if target_bundle is not None else payload.target_agent_id
                subagent_id = f"sub_{task_counter}_{payload.target_agent_id}_{batch_nonce}"

                task_payload = {
                    "subagent_id": subagent_id,
                    "task_id": subagent_id,
                    "dispatch_call_id": t_id,
                    "dispatch_tool_name": t_name,
                    "parent_agent_id": lead_id,
                    "target_agent_id": payload.target_agent_id,
                    "role": role_label,
                    "objective": payload.objective,
                    "boundaries": payload.boundaries,
                    "output_format": payload.expected_output,
                    "expected_output": payload.expected_output,
                    "context_artifacts": list(payload.context_artifacts),
                    "context_notes": payload.context_notes,
                    "max_tool_calls": payload.max_tool_calls,
                    "delegation_depth": payload.delegation_depth,
                    "inherited_max_depth": lead_max_depth,
                    "project_path": project_path,
                    "project_name": project_name,
                    "project_rules": project_rules,
                    "temperature": temperature,
                    "thread_id": thread_id,
                }
                pending_tasks.append(task_payload)
                dispatch_call_ids.append(t_id)

                emit_stream(
                    writer,
                    {
                        "event": "packet_transfer",
                        "from": "orchestrator",
                        "to": role_label,
                        "type": "delegation",
                        "subagent_id": subagent_id,
                        "payload_summary": payload.objective[:120],
                    },
                )
                continue

            # Path B: Legacy `spawn_subagents` batch call (preserved for backwards compatibility)
            raw_tasks = t_args.get("tasks")
            if not isinstance(raw_tasks, list) or len(raw_tasks) == 0:
                sibling_messages.append(
                    ToolMessage(
                        content="Error: `spawn_subagents` requires a non-empty `tasks` list.",
                        name="spawn_subagents",
                        tool_call_id=t_id,
                    )
                )
                continue

            valid_for_call = 0
            for raw_task in raw_tasks:
                if len(pending_tasks) >= max_parallel:
                    break
                if not isinstance(raw_task, dict):
                    continue
                objective = str(raw_task.get("objective") or "").strip()
                if not objective:
                    continue
                role = str(raw_task.get("role") or "CodebaseExplorer").strip() or "CodebaseExplorer"
                boundaries = str(raw_task.get("boundaries") or "").strip()
                output_format = str(
                    raw_task.get("output_format")
                    or raw_task.get("expected_output")
                    or "Concise structured summary with exact URLs or file:line citations"
                ).strip()
                try:
                    req_budget = int(raw_task.get("max_tool_calls") or default_budget)
                except (TypeError, ValueError):
                    req_budget = default_budget
                req_budget = max(1, min(req_budget, 20))

                task_counter += 1
                slug = re.sub(r"[^a-z0-9]+", "_", role.lower()).strip("_") or "agent"
                subagent_id = f"sub_{task_counter}_{slug}_{batch_nonce}"

                task_payload = {
                    "subagent_id": subagent_id,
                    "task_id": subagent_id,
                    "dispatch_call_id": t_id,
                    "dispatch_tool_name": "spawn_subagents",
                    "parent_agent_id": lead_id,
                    "target_agent_id": role,
                    "role": role,
                    "objective": objective,
                    "boundaries": boundaries,
                    "output_format": output_format,
                    "expected_output": output_format,
                    "context_artifacts": list(raw_task.get("context_artifacts") or []),
                    "context_notes": str(raw_task.get("context_notes") or ""),
                    "max_tool_calls": req_budget,
                    "delegation_depth": 1,
                    "inherited_max_depth": lead_max_depth,
                    "project_path": project_path,
                    "project_name": project_name,
                    "project_rules": project_rules,
                    "temperature": temperature,
                    "thread_id": thread_id,
                }
                pending_tasks.append(task_payload)
                valid_for_call += 1

                emit_stream(
                    writer,
                    {
                        "event": "packet_transfer",
                        "from": "orchestrator",
                        "to": role,
                        "type": "delegation",
                        "subagent_id": subagent_id,
                        "payload_summary": objective[:120],
                    },
                )

            if valid_for_call > 0:
                dispatch_call_ids.append(t_id)
            else:
                sibling_messages.append(
                    ToolMessage(
                        content=(
                            f"Error: No valid tasks dispatched for `spawn_subagents` "
                            f"(either missing `objective` or `max_parallel_subagents={max_parallel}` limit reached)."
                        ),
                        name="spawn_subagents",
                        tool_call_id=t_id,
                    )
                )

    if collected_artifacts:
        state_updates["artifacts"] = collected_artifacts

    return {
        "messages": sibling_messages,
        "pending_dispatch_call_id": dispatch_call_ids[0] if dispatch_call_ids else None,
        "pending_dispatch_call_ids": dispatch_call_ids,
        "pending_subagent_tasks": pending_tasks,
        "subagent_reports": {"__reset__": True},
        **state_updates,
    }


def _format_reports_for_lead(reports: List[SubagentReport]) -> str:
    if not reports:
        return "No subagent reports were returned."

    blocks: List[str] = [f"## Subagent Reports ({len(reports)} completed)"]
    for rep in reports:
        tokens = rep.get("tokens") or {}
        tok_total = tokens.get("total", 0)
        header = (
            f"### [{rep.get('subagent_id', 'sub')}] {rep.get('role', 'Specialist')} "
            f"({rep.get('status', 'completed')} | {rep.get('tool_calls_used', 0)} tool calls | ~{tok_total} tokens)"
        )
        lines = [header, f"**Objective:** {rep.get('objective', '')}", "", str(rep.get("summary") or "").strip()]

        rep_files = rep.get("files_touched") or []
        if rep_files:
            lines.append("\n**Files Touched:** " + ", ".join(f"`{f}`" for f in rep_files))

        rep_artifacts = rep.get("artifacts") or []
        if rep_artifacts:
            lines.append("\n**Artifacts:** " + ", ".join(rep_artifacts))

        rep_issues = rep.get("unresolved_issues") or []
        if rep_issues:
            lines.append("\n**Unresolved Issues:**\n" + "\n".join(f"- {iss}" for iss in rep_issues[:8]))

        rep_sources = rep.get("sources") or []
        if rep_sources:
            src_lines = [f"- [{s.get('type', 'ref')}] {s.get('ref', '')}" for s in rep_sources[:20]]
            lines.append("\n**Tool-Verified Sources:**\n" + "\n".join(src_lines))

        blocks.append("\n".join(lines))

    return "\n\n---\n\n".join(blocks)


def collect_reports_node(state: AgentState, config: Optional[RunnableConfig] = None) -> Dict[str, Any]:
    """
    Fan-in node: aggregates parallel TaskResult/SubagentReport outputs into ToolMessage(s)
    paired with each `delegate_to_<id>` or `spawn_subagents` tool_call_id and exact tool name.
    """
    reports = sorted(
        list(state.get("subagent_reports") or []),
        key=lambda r: str(r.get("subagent_id") or ""),
    )
    pending_tasks = [t for t in (state.get("pending_subagent_tasks") or []) if isinstance(t, dict)]
    tasks_by_sub_id = {t.get("subagent_id"): t.get("dispatch_call_id") for t in pending_tasks}
    tool_name_by_call_id: Dict[str, str] = {}
    for t in pending_tasks:
        cid = t.get("dispatch_call_id")
        if cid and cid not in tool_name_by_call_id:
            tool_name_by_call_id[str(cid)] = str(t.get("dispatch_tool_name") or "spawn_subagents")

    call_ids = list(state.get("pending_dispatch_call_ids") or [])
    if not call_ids and state.get("pending_dispatch_call_id"):
        call_ids = [str(state["pending_dispatch_call_id"])]

    tool_messages: List[ToolMessage] = []
    if len(call_ids) <= 1:
        cid = call_ids[0] if call_ids else f"dispatch_fanin_{uuid.uuid4().hex[:8]}"
        tool_name = tool_name_by_call_id.get(cid, "spawn_subagents")
        tool_messages.append(
            ToolMessage(
                content=_format_reports_for_lead(reports),
                name=tool_name,
                tool_call_id=cid,
            )
        )
    else:
        for cid in call_ids:
            grouped = [r for r in reports if tasks_by_sub_id.get(r.get("subagent_id")) == cid]
            tool_name = tool_name_by_call_id.get(cid, "spawn_subagents")
            tool_messages.append(
                ToolMessage(
                    content=_format_reports_for_lead(grouped),
                    name=tool_name,
                    tool_call_id=cid,
                )
            )

    return {
        "messages": tool_messages,
        "subagent_reports": {"__reset__": True},
        "pending_dispatch_call_id": None,
        "pending_dispatch_call_ids": [],
        "pending_subagent_tasks": [],
    }


def route_lead_agent(state: AgentState) -> str:
    messages = state.get("messages") or []
    if not messages:
        return END
    last = messages[-1]
    if isinstance(last, AIMessage) and getattr(last, "tool_calls", None):
        if any(
            _is_dispatch_tool_name(str(tc.get("name") or ""))
            for tc in last.tool_calls
            if isinstance(tc, dict)
        ):
            return "prepare_dispatch"
        return "lead_tools"
    if state.get("needs_verification"):
        return "citation_verifier"
    return END


def route_lead_tools(state: AgentState) -> str:
    if state.get("next") == "FINISH":
        return END
    return "lead_agent"


def route_dispatch(state: AgentState) -> Union[List[Send], str]:
    tasks = state.get("pending_subagent_tasks") or []
    if not tasks:
        return "lead_agent"
    return [Send("subagent_worker", task) for task in tasks]


def lead_agent_node(
    state: AgentState,
    config: Optional[RunnableConfig] = None,
    *,
    loader: Optional[AgentLoader] = None,
) -> Dict[str, Any]:
    """Execute one config-driven Lead Orchestrator turn directly via `AgentRuntime`."""
    runtime = AgentRuntime(loader=loader or get_agent_loader())
    return runtime.run_supervisor_turn(state, config=config)


def subagent_worker_node(
    task_input: Dict[str, Any],
    config: Optional[RunnableConfig] = None,
    *,
    loader: Optional[AgentLoader] = None,
) -> Dict[str, Any]:
    """Execute one isolated subagent (worker or sub-supervisor) directly via `AgentRuntime`."""
    cfg_configurable = (config or {}).get("configurable", {}) if isinstance(config, dict) else {}
    thread_id = str(task_input.get("thread_id") or cfg_configurable.get("thread_id") or "default")
    subagent_id = str(task_input.get("subagent_id") or task_input.get("task_id") or f"sub_{uuid.uuid4().hex[:8]}")
    target_ref = str(task_input.get("target_agent_id") or task_input.get("role") or "codebase_explorer").strip()
    parent_id = str(task_input.get("parent_agent_id") or "lead_orchestrator").strip()
    objective = str(task_input.get("objective") or "").strip() or "Complete assigned task."
    boundaries = str(task_input.get("boundaries") or "").strip()
    expected_output = str(
        task_input.get("expected_output")
        or task_input.get("output_format")
        or "Concise structured summary with exact URLs or file:line citations"
    ).strip()

    settings = settings_manager.get_settings()
    settings_cap = max(1, int(settings.get("default_subagent_budget", 8)))
    try:
        requested_budget = int(task_input.get("max_tool_calls") or settings_cap)
    except (TypeError, ValueError):
        requested_budget = settings_cap
    budget = max(1, min(requested_budget, settings_cap))

    delegation_depth = max(1, int(task_input.get("delegation_depth") or 1))
    inherited_max_depth = task_input.get("inherited_max_depth")
    if inherited_max_depth is not None:
        inherited_max_depth = int(inherited_max_depth)

    payload = build_task_payload(
        task_id=subagent_id,
        parent_agent_id=parent_id,
        target_agent_id=target_ref,
        objective=objective,
        boundaries=boundaries,
        expected_output=expected_output,
        context_artifacts=list(task_input.get("context_artifacts") or []),
        context_notes=str(task_input.get("context_notes") or ""),
        max_tool_calls=budget,
        delegation_depth=delegation_depth,
    )

    runtime = AgentRuntime(loader=loader or get_agent_loader())
    outcome = runtime.execute_task(
        payload,
        config=config,
        project_path=task_input.get("project_path"),
        project_name=task_input.get("project_name"),
        project_rules=str(task_input.get("project_rules") or ""),
        thread_id=thread_id,
        inherited_max_depth=inherited_max_depth,
        override_temperature=task_input.get("temperature"),
    )
    return {
        "subagent_reports": [outcome.task_result.to_subagent_report()],
        "collected_sources": [s.model_dump() for s in outcome.task_result.sources],
        "artifacts": list(outcome.task_result.artifacts),
        "subagent_tokens": [dict(outcome.task_result.tokens)] + list(outcome.child_tokens),
    }


def citation_verifier_node(
    state: AgentState,
    config: Optional[RunnableConfig] = None,
    *,
    loader: Optional[AgentLoader] = None,
) -> Dict[str, Any]:
    """Execute the configured `citation_verifier` post-processor directly via `AgentRuntime`."""
    runtime = AgentRuntime(loader=loader or get_agent_loader())
    return runtime.run_post_processor(
        state,
        config=config,
        agent_id="citation_verifier",
    )


def build_graph(
    checkpointer: Any = None,
    store: Any = None,
    *,
    loader: Optional[AgentLoader] = None,
):
    """
    Compile the config-driven parallel Orchestrator-Subagent StateGraph:
      lead_agent -> (lead_tools | prepare_dispatch -> Send(subagent_worker)* -> collect_reports | citation_verifier -> END | END)
    Active agents, sub-supervisors, tools, and prompts are resolved live from `AgentLoader` (`agents/`).
    """
    lead_fn = functools.partial(lead_agent_node, loader=loader) if loader is not None else lead_agent_node
    tools_fn = functools.partial(lead_tools_node, loader=loader) if loader is not None else lead_tools_node
    dispatch_fn = functools.partial(prepare_dispatch_node, loader=loader) if loader is not None else prepare_dispatch_node
    worker_fn = functools.partial(subagent_worker_node, loader=loader) if loader is not None else subagent_worker_node
    verifier_fn = functools.partial(citation_verifier_node, loader=loader) if loader is not None else citation_verifier_node

    workflow = StateGraph(AgentState)
    workflow.add_node("lead_agent", lead_fn)
    workflow.add_node("lead_tools", tools_fn)
    workflow.add_node("prepare_dispatch", dispatch_fn)
    workflow.add_node("subagent_worker", worker_fn)
    workflow.add_node("collect_reports", collect_reports_node)
    workflow.add_node("citation_verifier", verifier_fn)

    workflow.set_entry_point("lead_agent")

    workflow.add_conditional_edges(
        "lead_agent",
        route_lead_agent,
        {
            "lead_tools": "lead_tools",
            "prepare_dispatch": "prepare_dispatch",
            "citation_verifier": "citation_verifier",
            END: END,
        },
    )
    workflow.add_conditional_edges(
        "lead_tools",
        route_lead_tools,
        {
            "lead_agent": "lead_agent",
            END: END,
        },
    )

    workflow.add_conditional_edges(
        "prepare_dispatch",
        route_dispatch,
        ["subagent_worker", "lead_agent"],
    )
    workflow.add_edge("subagent_worker", "collect_reports")
    workflow.add_edge("collect_reports", "lead_agent")
    workflow.add_edge("citation_verifier", END)

    return workflow.compile(
        checkpointer=checkpointer if checkpointer is not None else get_checkpointer(),
        store=store if store is not None else get_store(),
    )


def get_graph():
    global _cached_app
    if _cached_app is None:
        _cached_app = build_graph()
    return _cached_app


def recompile_graph():
    """Recompile and refresh the cached graph instance."""
    global _cached_app
    _cached_app = build_graph()
    return _cached_app


class DynamicGraphProxy:
    """Proxy object ensuring callers always execute against the latest compiled graph."""

    def __getattr__(self, name):
        return getattr(get_graph(), name)

    def invoke(self, *args, **kwargs):
        return get_graph().invoke(*args, **kwargs)

    def stream(self, *args, **kwargs):
        return get_graph().stream(*args, **kwargs)

    def astream(self, *args, **kwargs):
        return get_graph().astream(*args, **kwargs)


app = DynamicGraphProxy()
