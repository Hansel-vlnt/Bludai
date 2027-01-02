from __future__ import annotations

import uuid
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

PlanStepStatus = Literal["pending", "in_progress", "done", "blocked"]
TaskStatus = Literal["completed", "budget_reached", "cancelled", "fallback", "error"]
SourceType = Literal["url", "file", "artifact"]


class PlanStepContract(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1, max_length=64)
    title: str = Field(..., min_length=1, max_length=300)
    status: PlanStepStatus = "pending"
    assigned_role: Optional[str] = Field(default=None, max_length=64)
    depends_on: List[str] = Field(default_factory=list)
    description: str = Field(default="", max_length=600)

    @field_validator("id", "title", "description", mode="before")
    @classmethod
    def _strip_fields(cls, value: Any) -> str:
        return str(value).strip() if value is not None else ""

    @field_validator("assigned_role", mode="before")
    @classmethod
    def _normalize_role(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        text = str(value).strip()
        return text if text else None

    def to_state_dict(self) -> Dict[str, Any]:
        """Convert to canonical AgentState PlanStep dict for SSE and UI compatibility."""
        return {
            "id": self.id,
            "title": self.title,
            "status": self.status,
            "assigned_role": self.assigned_role,
        }


class ExecutionPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal: str = Field(default="", max_length=1000)
    steps: List[PlanStepContract] = Field(..., min_length=1, max_length=20)

    @field_validator("goal", mode="before")
    @classmethod
    def _strip_goal(cls, value: Any) -> str:
        return str(value).strip() if value is not None else ""

    @model_validator(mode="after")
    def _validate_step_graph(self) -> "ExecutionPlan":
        ids = [s.id for s in self.steps]
        if len(ids) != len(set(ids)):
            raise ValueError("ExecutionPlan step IDs must be unique.")
        valid_ids = set(ids)
        for step in self.steps:
            for dep in step.depends_on:
                if dep == step.id:
                    raise ValueError(f"Plan step '{step.id}' cannot depend on itself.")
                if dep not in valid_ids:
                    raise ValueError(f"Plan step '{step.id}' depends on unknown step '{dep}'.")
        return self

    def to_state_steps(self) -> List[Dict[str, Any]]:
        return [s.to_state_dict() for s in self.steps]

    def progress(self) -> int:
        done_count = sum(1 for s in self.steps if s.status == "done")
        return int((done_count / len(self.steps)) * 100)


class SourceRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: SourceType = "file"
    ref: str = Field(..., min_length=1, max_length=1000)
    title: str = Field(default="", max_length=300)

    @field_validator("ref", "title", mode="before")
    @classmethod
    def _strip_text(cls, value: Any) -> str:
        return str(value).strip() if value is not None else ""


class TaskPayload(BaseModel):
    """Scoped handoff payload sent from a delegating agent to an isolated subagent."""

    model_config = ConfigDict(extra="forbid")

    task_id: str = Field(default_factory=lambda: f"task_{uuid.uuid4().hex[:8]}", min_length=1, max_length=64)
    parent_agent_id: str = Field(..., min_length=1, max_length=64)
    target_agent_id: str = Field(..., min_length=1, max_length=64)
    objective: str = Field(..., min_length=1, max_length=4000)
    boundaries: str = Field(default="", max_length=2000)
    expected_output: str = Field(
        default="Concise structured summary with exact URLs or file:line citations",
        max_length=1000,
    )
    context_artifacts: List[str] = Field(default_factory=list)
    context_notes: str = Field(default="", max_length=4000)
    max_tool_calls: int = Field(default=8, ge=1, le=30)
    delegation_depth: int = Field(default=1, ge=0, le=5)

    @field_validator("task_id", "parent_agent_id", "target_agent_id", "objective", "boundaries", "expected_output", "context_notes", mode="before")
    @classmethod
    def _strip_str(cls, value: Any) -> str:
        return str(value).strip() if value is not None else ""

    @field_validator("context_artifacts")
    @classmethod
    def _clean_artifacts(cls, value: List[str]) -> List[str]:
        return list(dict.fromkeys(str(v).strip() for v in value if str(v).strip()))


class TaskResult(BaseModel):
    """Structured result returned by a subagent execution back to its parent."""

    model_config = ConfigDict(extra="forbid")

    task_id: str = Field(..., min_length=1, max_length=64)
    agent_id: str = Field(..., min_length=1, max_length=64)
    role: str = Field(..., min_length=1, max_length=64)
    objective: str = Field(default="", max_length=4000)
    status: TaskStatus = "completed"
    summary: str = Field(default="")
    sources: List[SourceRef] = Field(default_factory=list)
    artifacts: List[str] = Field(default_factory=list)
    files_touched: List[str] = Field(default_factory=list)
    unresolved_issues: List[str] = Field(default_factory=list)
    tool_calls_used: int = Field(default=0, ge=0)
    tokens: Dict[str, int] = Field(default_factory=lambda: {"input": 0, "output": 0, "total": 0})
    error: Optional[str] = None

    @field_validator("files_touched", "unresolved_issues")
    @classmethod
    def _clean_string_lists(cls, value: List[str]) -> List[str]:
        return list(dict.fromkeys(str(v).strip() for v in value if str(v).strip()))

    @field_validator("tokens")
    @classmethod
    def _normalize_tokens(cls, value: Dict[str, int]) -> Dict[str, int]:
        inp = max(0, int(value.get("input", 0) or 0))
        out = max(0, int(value.get("output", 0) or 0))
        tot = max(0, int(value.get("total", inp + out) or (inp + out)))
        return {"input": inp, "output": out, "total": tot}

    def to_subagent_report(self) -> Dict[str, Any]:
        """Convert to AgentState SubagentReport dict preserving existing trace/UI contracts."""
        report: Dict[str, Any] = {
            "subagent_id": self.task_id,
            "role": self.role,
            "objective": self.objective,
            "status": self.status,
            "summary": self.summary,
            "sources": [s.model_dump() for s in self.sources],
            "artifacts": list(self.artifacts),
            "tool_calls_used": self.tool_calls_used,
            "tokens": dict(self.tokens),
        }
        if self.files_touched:
            report["files_touched"] = list(self.files_touched)
        if self.unresolved_issues:
            report["unresolved_issues"] = list(self.unresolved_issues)
        return report
