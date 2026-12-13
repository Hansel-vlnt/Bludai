"""Thin compatibility shim delegating subagent execution to `AgentRuntime` & `AgentLoader`."""
from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from langchain_core.messages import HumanMessage
from langchain_core.runnables.config import RunnableConfig

from bludai.core.agent_manager import agent_manager
from bludai.core.llm_client import get_llm_client
from bludai.core.models_manager import is_deprecated_model, models_manager, normalize_role_name
from bludai.core.settings_manager import settings_manager
from bludai.engine.context_manager import build_task_payload, format_task_prompt
from bludai.engine.loader import AgentBundle, AgentLoader, get_agent_loader
from bludai.engine.runtime import (
    AgentRuntime,
    content_to_text as _content_to_text,
    dedupe_list as _dedupe_list,
    dedupe_sources as _dedupe_sources,
    emit_stream as _emit_stream,
    extract_fallback_tool_calls,
    extract_msg_tokens as _extract_msg_tokens,
    extract_sources_and_artifacts as _extract_sources_and_artifacts,
    get_stream_writer_safe as _get_stream_writer_safe,
)
from bludai.schemas.agent_config import (
    AgentConfig,
    CapabilitiesConfig,
    ContextPolicy,
    GuardrailsPolicy,
    LLMConfig,
    PlanningPolicy,
)
from bludai.core.telemetry import emit_semantic_event
from bludai.tools.registry import is_known_tool


def _resolve_subagent_model(agent: Dict[str, Any]) -> str:
    """Resolve model precedence: role override -> agent config model -> settings subagent_model -> best default."""
    agent_name = (agent.get("name") or "").strip()
    if agent_name:
        norm_role = normalize_role_name(agent_name)
        role_map = models_manager.roles
        role_override = (role_map.get(norm_role) or role_map.get(agent_name) or "").strip()
        if role_override and not is_deprecated_model(role_override):
            return role_override

    agent_model = (agent.get("model") or "").strip()
    if agent_model and not is_deprecated_model(agent_model):
        return agent_model

    subagent_default = (settings_manager.get_settings().get("subagent_model") or "").strip()
    if subagent_default and not is_deprecated_model(subagent_default):
        return subagent_default

    return models_manager.get_best_default_model()


def _synthetic_bundle_from_legacy_dict(agent: Dict[str, Any], requested_role: str) -> AgentBundle:
    """Build an ephemeral AgentBundle when a caller/test injects a legacy plain dict via `agent_manager`."""
    raw_id = str(agent.get("id") or requested_role or "specialist").strip().lower()
    safe_id = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in raw_id).strip("_") or "specialist"
    if not safe_id[0].isalpha():
        safe_id = f"agent_{safe_id}"
    if len(safe_id) < 2:
        safe_id = f"{safe_id}_1"
    safe_id = safe_id[:52]

    raw_temp = agent.get("temperature")
    temperature = float(raw_temp) if raw_temp is not None and raw_temp != "" else None
    tools = [str(t).strip() for t in (agent.get("tools") or []) if is_known_tool(str(t).strip())]
    prompt_md = str(agent.get("system_prompt") or f"You are the {agent.get('name') or requested_role} agent.").strip()

    cfg = AgentConfig(
        id=safe_id,
        name=str(agent.get("name") or requested_role).strip() or safe_id,
        title=str(agent.get("title") or "").strip(),
        description=str(agent.get("description") or "").strip(),
        execution_mode=agent.get("execution_mode") or "worker",
        enabled=bool(agent.get("enabled", True)),
        is_builtin=bool(agent.get("is_builtin", False)),
        llm=LLMConfig(
            provider="9router",
            model=str(agent.get("model") or "").strip(),
            temperature=temperature,
            reasoning_effort=agent.get("reasoning_effort"),
            fallback_model=agent.get("fallback_model"),
        ),
        planning_policy=PlanningPolicy(require_plan_first="never"),
        guardrails=GuardrailsPolicy(
            max_steps=max(1, int(agent.get("max_steps") or 15)),
            max_retries_per_task=0,
            allow_direct_execution=True,
            max_delegation_depth=0,
        ),
        capabilities=CapabilitiesConfig(allowed_tools=tools, allowed_subagents=[]),
        context_policy=ContextPolicy(
            pass_full_history=False,
            offload_raw_outputs_to_artifacts=bool(agent.get("offload_raw_outputs_to_artifacts", False)),
        ),
    )
    placeholder_path = Path(".")
    return AgentBundle(
        config=cfg,
        prompt_md=prompt_md,
        bundle_dir=placeholder_path,
        config_path=placeholder_path,
        prompt_path=placeholder_path,
    )


def subagent_worker_node(
    task_input: Dict[str, Any],
    config: Optional[RunnableConfig] = None,
    *,
    loader: Optional[AgentLoader] = None,
) -> Dict[str, Any]:
    """
    Execute one isolated subagent (worker or sub-supervisor) via `AgentRuntime`.
    Designed for concurrent LangGraph `Send()` fan-out and recursive sub-supervisor execution.
    """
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

    active_loader = loader or get_agent_loader()
    runtime = AgentRuntime(
        loader=active_loader,
        client_factory=get_llm_client,
        settings_fn=settings_manager.get_settings,
        emit_event_fn=emit_semantic_event,
    )

    project_path = task_input.get("project_path")
    project_name = task_input.get("project_name")
    project_rules = str(task_input.get("project_rules") or "")
    override_temp = task_input.get("temperature")

    # Preserve compatibility when tests monkeypatch `bludai.nodes.worker.agent_manager.resolve_agent`
    if loader is None:
        resolved_dict = agent_manager.resolve_agent(target_ref)
        if resolved_dict is None:
            enabled_names = ", ".join(a.get("name", "") for a in agent_manager.get_enabled_agents()) or "none"
            err_msg = f"Specialist '{target_ref}' is unknown or disabled. Enabled specialists: {enabled_names}."
            zero_tokens = {"input": 0, "output": 0, "total": 0}
            _emit_stream(
                _get_stream_writer_safe(),
                {
                    "event": "subagent_done",
                    "subagent_id": subagent_id,
                    "role": target_ref,
                    "status": "error",
                    "tools_used": 0,
                    "budget": 0,
                    "tokens": zero_tokens,
                    "artifacts": [],
                    "sources": [],
                },
            )
            return {
                "subagent_reports": [
                    {
                        "subagent_id": subagent_id,
                        "role": target_ref,
                        "objective": objective,
                        "status": "error",
                        "summary": err_msg,
                        "sources": [],
                        "artifacts": [],
                        "tool_calls_used": 0,
                        "tokens": zero_tokens,
                    }
                ],
                "collected_sources": [],
                "artifacts": [],
                "subagent_tokens": [zero_tokens],
            }

        if not resolved_dict.get("_from_bundle"):
            synthetic = _synthetic_bundle_from_legacy_dict(resolved_dict, target_ref)
            outcome = runtime.run_agent(
                synthetic,
                messages=[HumanMessage(content=format_task_prompt(payload))],
                config=config,
                thread_id=thread_id,
                run_id=payload.task_id,
                objective=payload.objective,
                expected_output=payload.expected_output,
                project_path=project_path,
                project_name=project_name,
                project_rules=project_rules,
                budget=budget,
                delegation_depth=delegation_depth,
                inherited_max_depth=inherited_max_depth,
                override_temperature=override_temp,
            )
            return {
                "subagent_reports": [outcome.task_result.to_subagent_report()],
                "collected_sources": [s.model_dump() for s in outcome.task_result.sources],
                "artifacts": list(outcome.task_result.artifacts),
                "subagent_tokens": [dict(outcome.task_result.tokens)] + list(outcome.child_tokens),
            }

    outcome = runtime.execute_task(
        payload,
        config=config,
        project_path=project_path,
        project_name=project_name,
        project_rules=project_rules,
        thread_id=thread_id,
        inherited_max_depth=inherited_max_depth,
        override_temperature=override_temp,
    )
    return {
        "subagent_reports": [outcome.task_result.to_subagent_report()],
        "collected_sources": [s.model_dump() for s in outcome.task_result.sources],
        "artifacts": list(outcome.task_result.artifacts),
        "subagent_tokens": [dict(outcome.task_result.tokens)] + list(outcome.child_tokens),
    }


__all__ = [
    "_content_to_text",
    "_dedupe_list",
    "_dedupe_sources",
    "_emit_stream",
    "_extract_msg_tokens",
    "_extract_sources_and_artifacts",
    "_get_stream_writer_safe",
    "_resolve_subagent_model",
    "extract_fallback_tool_calls",
    "subagent_worker_node",
]
