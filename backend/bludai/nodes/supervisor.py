"""Thin compatibility shim delegating Lead Orchestrator turns to `AgentRuntime` & `AgentLoader`."""
from __future__ import annotations

from typing import Any, Dict, Optional

from langchain_core.runnables.config import RunnableConfig

from bludai.core.llm_client import get_llm_client
from bludai.core.memory import get_store
from bludai.core.settings_manager import settings_manager
from bludai.core.state import AgentState
from bludai.core.telemetry import emit_semantic_event
from bludai.engine.loader import AgentLoader, get_agent_loader
from bludai.engine.runtime import (
    AgentRuntime,
    extract_native_reasoning as _extract_native_reasoning,
    extract_think_blocks,
    resolve_agent_model,
    sanitize_chat_history as _sanitize_chat_history,
)


def _resolve_lead_model(state: AgentState, *, loader: Optional[AgentLoader] = None) -> str:
    active_loader = loader or get_agent_loader()
    bundle = active_loader.get_lead_orchestrator()
    if bundle is not None:
        return resolve_agent_model(
            bundle.config,
            override_model=state.get("lead_model"),
            settings_fn=settings_manager.get_settings,
        )
    explicit = (state.get("lead_model") or "").strip()
    if explicit:
        return explicit
    from bludai.core.models_manager import models_manager

    return models_manager.get_best_default_model()


def supervisor_node(
    state: AgentState,
    config: Optional[RunnableConfig] = None,
    *,
    loader: Optional[AgentLoader] = None,
) -> Dict[str, Any]:
    """Execute one config-driven Lead Orchestrator turn via `AgentRuntime`."""
    runtime = AgentRuntime(
        loader=loader or get_agent_loader(),
        client_factory=get_llm_client,
        settings_fn=settings_manager.get_settings,
        emit_event_fn=emit_semantic_event,
    )
    return runtime.run_supervisor_turn(
        state,
        config=config,
        store_fn=get_store,
        settings_fn=settings_manager.get_settings,
        emit_event_fn=emit_semantic_event,
    )


lead_agent_node = supervisor_node

__all__ = [
    "_extract_native_reasoning",
    "_resolve_lead_model",
    "_sanitize_chat_history",
    "extract_think_blocks",
    "lead_agent_node",
    "supervisor_node",
]
