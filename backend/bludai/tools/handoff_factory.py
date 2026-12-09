from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, ConfigDict, Field, field_validator

from bludai.schemas.agent_config import AGENT_ID_RE, AgentConfig
from bludai.schemas.contracts import TaskPayload

HANDOFF_TOOL_PREFIX = "delegate_to_"


class HandoffTaskInput(BaseModel):
    """Schema bound to every synthesized `delegate_to_<agent_id>` tool."""

    model_config = ConfigDict(extra="ignore")

    objective: str = Field(
        ...,
        min_length=1,
        max_length=4000,
        description="Clear, self-contained task objective for this specialist.",
    )
    boundaries: str = Field(
        default="",
        max_length=2000,
        description="Explicit scope boundaries to avoid overlap with parallel peers.",
    )
    expected_output: str = Field(
        default="Concise structured summary with exact URLs or file:line citations",
        max_length=1000,
        description="Expected structure for the specialist's compressed report.",
    )
    context_artifacts: List[str] = Field(
        default_factory=list,
        description="Optional artifact:// URIs from prior steps the specialist should inspect.",
    )
    context_notes: str = Field(
        default="",
        max_length=4000,
        description="Optional compact background notes (do not paste huge raw files).",
    )
    max_tool_calls: int = Field(
        default=8,
        ge=1,
        le=30,
        description="Tool call budget scaled to subtask complexity (1-30).",
    )

    @field_validator("objective", "boundaries", "expected_output", "context_notes", mode="before")
    @classmethod
    def _strip_text(cls, value: Any) -> str:
        return str(value).strip() if value is not None else ""


def handoff_tool_name(agent_id: str) -> str:
    """Return canonical delegation tool name for a target agent ID."""
    clean = str(agent_id).strip()
    if not AGENT_ID_RE.match(clean):
        raise ValueError(f"Invalid target agent_id for handoff tool: '{agent_id}'")
    return f"{HANDOFF_TOOL_PREFIX}{clean}"


def parse_handoff_target(tool_name: str) -> Optional[str]:
    """Extract target agent ID from a `delegate_to_<id>` tool name, or None if not a handoff tool."""
    if not isinstance(tool_name, str) or not tool_name.startswith(HANDOFF_TOOL_PREFIX):
        return None
    target_id = tool_name[len(HANDOFF_TOOL_PREFIX) :].strip()
    if not target_id or not AGENT_ID_RE.match(target_id):
        return None
    return target_id


def _build_handoff_description(target: AgentConfig) -> str:
    label = f"{target.name} ({target.title})" if target.title else target.name
    desc = target.description or f"Delegate a focused subtask to {label}."
    tools_str = ", ".join(target.capabilities.allowed_tools) if target.capabilities.allowed_tools else "none"
    extra = f" Can also delegate to: {', '.join(target.capabilities.allowed_subagents)}." if target.capabilities.allowed_subagents else ""
    return f"Delegate an isolated task to {label} [id={target.id}, mode={target.execution_mode}]. {desc} Permitted tools: {tools_str}.{extra}"


def build_handoff_tool(target: AgentConfig) -> StructuredTool:
    """Synthesize a `delegate_to_<id>` StructuredTool from a validated target AgentConfig."""
    tool_name = handoff_tool_name(target.id)
    description = _build_handoff_description(target)

    def _placeholder_dispatch(
        objective: str,
        boundaries: str = "",
        expected_output: str = "Concise structured summary with exact URLs or file:line citations",
        context_artifacts: Optional[List[str]] = None,
        context_notes: str = "",
        max_tool_calls: int = 8,
    ) -> str:
        return f"Queued handoff to {target.id}: {objective[:120]}"

    return StructuredTool.from_function(
        func=_placeholder_dispatch,
        name=tool_name,
        description=description,
        args_schema=HandoffTaskInput,
    )


def build_handoff_tools_for_agent(
    agent: AgentConfig,
    registry: Mapping[str, AgentConfig],
    *,
    strict: bool = True,
) -> List[StructuredTool]:
    """Synthesize all `delegate_to_<id>` tools permitted by `agent.capabilities.allowed_subagents`."""
    tools: List[StructuredTool] = []
    for sub_id in agent.capabilities.allowed_subagents:
        target = registry.get(sub_id)
        if target is None:
            if strict:
                raise KeyError(f"Agent '{agent.id}' references unknown subagent '{sub_id}'.")
            continue
        if not target.enabled:
            continue
        tools.append(build_handoff_tool(target))
    return tools


def parse_handoff_tool_calls(
    tool_calls: List[Dict[str, Any]],
    *,
    parent_agent_id: str,
    allowed_subagents: Iterable[str],
    delegation_depth: int = 1,
    max_parallel: Optional[int] = None,
    default_budget: int = 8,
) -> List[Tuple[str, TaskPayload]]:
    """
    Parse one or more same-turn `delegate_to_<id>` tool calls into validated `(tool_call_id, TaskPayload)` pairs.
    Non-handoff tool calls in the list are ignored; unauthorized handoff targets raise ValueError.
    """
    allowed_set = set(allowed_subagents)
    dispatches: List[Tuple[str, TaskPayload]] = []

    for idx, tc in enumerate(tool_calls or [], start=1):
        if not isinstance(tc, dict):
            continue
        name = str(tc.get("name") or "")
        if not name.startswith(HANDOFF_TOOL_PREFIX):
            continue

        target_id = parse_handoff_target(name)
        if not target_id:
            raise ValueError(f"Malformed handoff tool name '{name}'.")
        if target_id not in allowed_set:
            raise ValueError(
                f"Agent '{parent_agent_id}' is not permitted to delegate to '{target_id}'."
            )

        raw_args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
        normalized_args = dict(raw_args)
        # Accept legacy `output_format` alias gracefully from open models
        if "output_format" in normalized_args and "expected_output" not in normalized_args:
            normalized_args["expected_output"] = normalized_args.pop("output_format")
        if "max_tool_calls" not in normalized_args:
            normalized_args["max_tool_calls"] = default_budget

        parsed_input = HandoffTaskInput.model_validate(normalized_args)
        call_id = str(tc.get("id") or f"handoff_{idx}")
        payload = TaskPayload(
            parent_agent_id=parent_agent_id,
            target_agent_id=target_id,
            objective=parsed_input.objective,
            boundaries=parsed_input.boundaries,
            expected_output=parsed_input.expected_output,
            context_artifacts=list(parsed_input.context_artifacts),
            context_notes=parsed_input.context_notes,
            max_tool_calls=parsed_input.max_tool_calls,
            delegation_depth=delegation_depth,
        )
        dispatches.append((call_id, payload))

    if max_parallel is not None and max_parallel >= 1:
        return dispatches[:max_parallel]
    return dispatches
