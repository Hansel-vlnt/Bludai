import os
import re
import uuid
from typing import Any, Dict, List, Optional, Tuple, Union

from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.runnables.config import RunnableConfig
from langgraph.graph import END, StateGraph
from langgraph.types import Send

from bludai.core.memory import get_checkpointer, get_store
from bludai.core.settings_manager import settings_manager
from bludai.core.state import AgentState, SubagentReport
from bludai.core.workspace_manager import workspace_manager
from bludai.nodes.supervisor import supervisor_node
from bludai.nodes.verifier import citation_verifier_node
from bludai.nodes.worker import _emit_stream, _get_stream_writer_safe, subagent_worker_node
from bludai.tools.artifact_tools import active_thread_id_ctx, list_artifacts, read_artifact
from bludai.tools.lead_tools import (
    calculate_plan_progress,
    format_plan_markdown,
    normalize_plan_steps,
)

_cached_app = None


def _find_latest_ai_tool_message(messages: List[Any]) -> Optional[AIMessage]:
    for m in reversed(messages or []):
        if isinstance(m, AIMessage) and getattr(m, "tool_calls", None):
            return m
    return None


def _execute_single_lead_tool(
    tc: Dict[str, Any],
    thread_id: str,
    writer: Any,
    store: Any = None,
) -> Tuple[ToolMessage, Dict[str, Any]]:
    """Execute one non-dispatch Lead Agent tool call (save_plan, read_artifact, list_artifacts)."""
    t_name = str(tc.get("name") or "")
    t_args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
    t_id = str(tc.get("id") or f"lead_tc_{uuid.uuid4().hex[:8]}")
    state_updates: Dict[str, Any] = {}

    if t_name == "save_plan":
        steps = normalize_plan_steps(t_args.get("steps", []))
        progress = calculate_plan_progress(steps)
        checklist = format_plan_markdown(steps)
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

        _emit_stream(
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

    tid_token = active_thread_id_ctx.set(thread_id)
    try:
        if t_name == "read_artifact":
            out = str(read_artifact.invoke(t_args))
            return ToolMessage(content=out, name="read_artifact", tool_call_id=t_id), state_updates
        if t_name == "list_artifacts":
            out = str(list_artifacts.invoke(t_args))
            return ToolMessage(content=out, name="list_artifacts", tool_call_id=t_id), state_updates
    except Exception as err:
        return ToolMessage(content=f"Error executing lead tool '{t_name}': {err}", name=t_name or "tool", tool_call_id=t_id), state_updates
    finally:
        active_thread_id_ctx.reset(tid_token)

    return (
        ToolMessage(
            content=(
                f"Error: Unknown Lead Agent tool '{t_name}'. "
                f"Available Lead tools: save_plan, spawn_subagents, read_artifact, list_artifacts."
            ),
            name=t_name or "tool",
            tool_call_id=t_id,
        ),
        state_updates,
    )


def lead_tools_node(state: AgentState, config: Optional[RunnableConfig] = None) -> Dict[str, Any]:
    """Executes non-dispatch Lead Agent tools (`save_plan`, `read_artifact`, `list_artifacts`)."""
    cfg_configurable = (config or {}).get("configurable", {}) if isinstance(config, dict) else {}
    thread_id = str(cfg_configurable.get("thread_id") or "default")
    writer = _get_stream_writer_safe()

    last_ai = _find_latest_ai_tool_message(state.get("messages", []))
    if not last_ai:
        return {"messages": []}

    tool_messages: List[ToolMessage] = []
    state_updates: Dict[str, Any] = {}
    for tc in last_ai.tool_calls:
        tm, patch = _execute_single_lead_tool(tc, thread_id=thread_id, writer=writer)
        tool_messages.append(tm)
        state_updates.update(patch)

    return {"messages": tool_messages, **state_updates}


def prepare_dispatch_node(state: AgentState, config: Optional[RunnableConfig] = None) -> Dict[str, Any]:
    """
    Validates `spawn_subagents` tool calls, executes any sibling Lead tools invoked in the
    same turn (e.g. `save_plan`), caps concurrency against `max_parallel_subagents`, and
    prepares isolated task payloads for parallel LangGraph `Send()` fan-out.
    """
    cfg_configurable = (config or {}).get("configurable", {}) if isinstance(config, dict) else {}
    thread_id = str(cfg_configurable.get("thread_id") or "default")
    writer = _get_stream_writer_safe()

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

    sibling_messages: List[ToolMessage] = []
    state_updates: Dict[str, Any] = {}
    dispatch_call_ids: List[str] = []
    pending_tasks: List[Dict[str, Any]] = []
    batch_nonce = uuid.uuid4().hex[:6]
    task_counter = 0

    for tc in last_ai.tool_calls:
        t_name = str(tc.get("name") or "")
        t_args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
        t_id = str(tc.get("id") or f"spawn_tc_{uuid.uuid4().hex[:8]}")

        if t_name != "spawn_subagents":
            tm, patch = _execute_single_lead_tool(tc, thread_id=thread_id, writer=writer)
            sibling_messages.append(tm)
            state_updates.update(patch)
            continue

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
                "dispatch_call_id": t_id,
                "role": role,
                "objective": objective,
                "boundaries": boundaries,
                "output_format": output_format,
                "max_tool_calls": req_budget,
                "project_path": project_path,
                "project_name": project_name,
                "project_rules": project_rules,
                "temperature": temperature,
                "thread_id": thread_id,
            }
            pending_tasks.append(task_payload)
            valid_for_call += 1

            _emit_stream(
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

    result: Dict[str, Any] = {
        "messages": sibling_messages,
        "pending_dispatch_call_id": dispatch_call_ids[0] if dispatch_call_ids else None,
        "pending_dispatch_call_ids": dispatch_call_ids,
        "pending_subagent_tasks": pending_tasks,
        "subagent_reports": {"__reset__": True},
        **state_updates,
    }
    return result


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

        rep_artifacts = rep.get("artifacts") or []
        if rep_artifacts:
            lines.append("\n**Artifacts:** " + ", ".join(rep_artifacts))

        rep_sources = rep.get("sources") or []
        if rep_sources:
            src_lines = [f"- [{s.get('type', 'ref')}] {s.get('ref', '')}" for s in rep_sources[:20]]
            lines.append("\n**Tool-Verified Sources:**\n" + "\n".join(src_lines))

        blocks.append("\n".join(lines))

    return "\n\n---\n\n".join(blocks)


def collect_reports_node(state: AgentState, config: Optional[RunnableConfig] = None) -> Dict[str, Any]:
    """
    Fan-in node: aggregates all parallel SubagentReports into ToolMessage(s) matching
    the Lead Agent's `spawn_subagents` tool_call_id(s), then resets transient batch state.
    """
    reports = sorted(
        list(state.get("subagent_reports") or []),
        key=lambda r: str(r.get("subagent_id") or ""),
    )
    tasks_by_sub_id = {
        t.get("subagent_id"): t.get("dispatch_call_id")
        for t in (state.get("pending_subagent_tasks") or [])
        if isinstance(t, dict)
    }

    call_ids = list(state.get("pending_dispatch_call_ids") or [])
    if not call_ids and state.get("pending_dispatch_call_id"):
        call_ids = [str(state["pending_dispatch_call_id"])]

    tool_messages: List[ToolMessage] = []
    if len(call_ids) <= 1:
        cid = call_ids[0] if call_ids else f"spawn_fanin_{uuid.uuid4().hex[:8]}"
        tool_messages.append(
            ToolMessage(
                content=_format_reports_for_lead(reports),
                name="spawn_subagents",
                tool_call_id=cid,
            )
        )
    else:
        for cid in call_ids:
            grouped = [r for r in reports if tasks_by_sub_id.get(r.get("subagent_id")) == cid]
            tool_messages.append(
                ToolMessage(
                    content=_format_reports_for_lead(grouped),
                    name="spawn_subagents",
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
        if any(tc.get("name") == "spawn_subagents" for tc in last.tool_calls if isinstance(tc, dict)):
            return "prepare_dispatch"
        return "lead_tools"
    if state.get("needs_verification"):
        return "citation_verifier"
    return END


def route_dispatch(state: AgentState) -> Union[List[Send], str]:
    tasks = state.get("pending_subagent_tasks") or []
    if not tasks:
        return "lead_agent"
    return [Send("subagent_worker", task) for task in tasks]


def build_graph(checkpointer: Any = None, store: Any = None):
    """
    Compiles the Bludai v2 6-node parallel Orchestrator-Subagent StateGraph:
      lead_agent -> (lead_tools | prepare_dispatch -> Send(subagent_worker)* -> collect_reports | citation_verifier -> END | END)
    Active specialists are resolved live from `agent_manager` at runtime without needing recompilation.
    """
    workflow = StateGraph(AgentState)
    workflow.add_node("lead_agent", supervisor_node)
    workflow.add_node("lead_tools", lead_tools_node)
    workflow.add_node("prepare_dispatch", prepare_dispatch_node)
    workflow.add_node("subagent_worker", subagent_worker_node)
    workflow.add_node("collect_reports", collect_reports_node)
    workflow.add_node("citation_verifier", citation_verifier_node)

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
    workflow.add_edge("lead_tools", "lead_agent")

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
    """Recompiles and refreshes the cached graph instance."""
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
