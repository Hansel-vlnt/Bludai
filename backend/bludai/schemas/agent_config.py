from __future__ import annotations

import re
from typing import Any, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# Max 52 chars so synthesized "delegate_to_<id>" stays within OpenAI's 64-char tool name limit.
AGENT_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,51}$")

ExecutionMode = Literal["supervisor", "worker", "post_processor"]
PlanRequirement = Literal["always", "adaptive", "never"]
ReasoningEffort = Literal["low", "medium", "high"]


def _dedupe_trimmed(values: List[str]) -> List[str]:
    seen = set()
    out: List[str] = []
    for raw in values:
        item = str(raw).strip()
        if not item:
            raise ValueError("List entries must not be empty or whitespace.")
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


class UIConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    icon: str = Field(default="Bot", min_length=1, max_length=64)
    color: str = Field(default="#00E5FF", min_length=1, max_length=32)

    @field_validator("icon", "color", mode="before")
    @classmethod
    def _strip_text(cls, value: Any) -> str:
        return str(value).strip() if value is not None else ""


class LLMConfig(BaseModel):
    """Per-agent LLM configuration. `temperature` and `reasoning_effort` are nullable by default."""

    model_config = ConfigDict(extra="forbid")

    provider: str = Field(default="9router", min_length=1, max_length=64)
    model: str = Field(default="", max_length=160)
    temperature: Optional[float] = Field(default=None, ge=0.0, le=2.0)
    reasoning_effort: Optional[ReasoningEffort] = None
    fallback_model: Optional[str] = Field(default=None, max_length=160)

    @field_validator("provider", "model", mode="before")
    @classmethod
    def _strip_str(cls, value: Any) -> str:
        return str(value).strip() if value is not None else ""

    @field_validator("reasoning_effort", "fallback_model", mode="before")
    @classmethod
    def _empty_to_none(cls, value: Any) -> Any:
        if value is None:
            return None
        text = str(value).strip()
        return text if text else None


class PlanningPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    require_plan_first: PlanRequirement = "never"
    require_human_approval: bool = False
    max_plan_steps: int = Field(default=6, ge=1, le=20)


class GuardrailsPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_steps: int = Field(default=12, ge=1, le=50)
    max_retries_per_task: int = Field(default=2, ge=0, le=5)
    timeout_seconds: int = Field(default=120, ge=5, le=900)
    allow_direct_execution: bool = False
    max_delegation_depth: int = Field(default=2, ge=0, le=5)


class CapabilitiesConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allowed_tools: List[str] = Field(default_factory=list)
    allowed_subagents: List[str] = Field(default_factory=list)

    @field_validator("allowed_tools")
    @classmethod
    def _clean_tools(cls, value: List[str]) -> List[str]:
        return _dedupe_trimmed(value)

    @field_validator("allowed_subagents")
    @classmethod
    def _clean_subagents(cls, value: List[str]) -> List[str]:
        cleaned = _dedupe_trimmed(value)
        for sub_id in cleaned:
            if not AGENT_ID_RE.match(sub_id):
                raise ValueError(
                    f"Invalid subagent id '{sub_id}': must match {AGENT_ID_RE.pattern}"
                )
        return cleaned


class ContextPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pass_full_history: bool = False
    offload_raw_outputs_to_artifacts: bool = True
    offload_threshold_chars: int = Field(default=6000, ge=500, le=100000)


class AgentConfig(BaseModel):
    """Canonical schema for `agents/<id>/config.json` bundles."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=2, max_length=52)
    version: str = Field(default="1.0.0", min_length=1, max_length=32)
    name: str = Field(..., min_length=1, max_length=64)
    title: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=600)
    execution_mode: ExecutionMode = "worker"
    aliases: List[str] = Field(default_factory=list)
    enabled: bool = True
    is_builtin: bool = False
    ui: UIConfig = Field(default_factory=UIConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    planning_policy: PlanningPolicy = Field(default_factory=PlanningPolicy)
    guardrails: GuardrailsPolicy = Field(default_factory=GuardrailsPolicy)
    capabilities: CapabilitiesConfig = Field(default_factory=CapabilitiesConfig)
    context_policy: ContextPolicy = Field(default_factory=ContextPolicy)

    @field_validator("id", mode="before")
    @classmethod
    def _validate_id(cls, value: Any) -> str:
        text = str(value).strip() if value is not None else ""
        if not AGENT_ID_RE.match(text):
            raise ValueError(
                f"Invalid agent id '{text}': must be lowercase snake_case matching {AGENT_ID_RE.pattern}"
            )
        return text

    @field_validator("version", "name", "title", "description", mode="before")
    @classmethod
    def _strip_meta(cls, value: Any) -> str:
        return str(value).strip() if value is not None else ""

    @field_validator("aliases")
    @classmethod
    def _clean_aliases(cls, value: List[str]) -> List[str]:
        return _dedupe_trimmed(value)

    @model_validator(mode="after")
    def _reject_self_delegation(self) -> "AgentConfig":
        if self.id in self.capabilities.allowed_subagents:
            raise ValueError(f"Agent '{self.id}' cannot reference itself in capabilities.allowed_subagents.")
        return self
