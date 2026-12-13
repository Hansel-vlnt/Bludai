"""Thin compatibility shim delegating citation verification to `AgentRuntime` & `agents/citation_verifier/`."""
from __future__ import annotations

from typing import Any, Dict, Optional

from langchain_core.runnables.config import RunnableConfig

from bludai.core.llm_client import get_llm_client
from bludai.core.state import AgentState
from bludai.core.telemetry import emit_semantic_event
from bludai.engine.loader import AgentLoader, get_agent_loader
from bludai.engine.runtime import AgentRuntime, format_sources_block as _format_sources_block


def citation_verifier_node(
    state: AgentState,
    config: Optional[RunnableConfig] = None,
    *,
    loader: Optional[AgentLoader] = None,
) -> Dict[str, Any]:
    """Execute the configured `citation_verifier` post-processor bundle via `AgentRuntime`."""
    runtime = AgentRuntime(
        loader=loader or get_agent_loader(),
        client_factory=get_llm_client,
        emit_event_fn=emit_semantic_event,
    )
    return runtime.run_post_processor(
        state,
        config=config,
        agent_id="citation_verifier",
        emit_event_fn=emit_semantic_event,
    )


__all__ = [
    "_format_sources_block",
    "citation_verifier_node",
]
