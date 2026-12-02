from typing import Any, Dict, List, Literal, Optional
from langchain_core.tools import tool
from pydantic import BaseModel, Field

from bludai.core.state import PlanStep
from bludai.tools.artifact_tools import list_artifacts, read_artifact

VALID_STEP_STATUSES = {"pending", "in_progress", "done", "blocked"}


class PlanStepInput(BaseModel):
    id: Optional[str] = Field(default=None, description="Short stable step identifier (e.g. 'step_1').")
    title: str = Field(description="Concise imperative description of the step.")
    status: Literal["pending", "in_progress", "done", "blocked"] = Field(
        default="pending",
        description="Current execution status of this step.",
    )
    assigned_role: Optional[str] = Field(
        default=None,
        description="Optional specialist name assigned to this step.",
    )


class SubagentTaskInput(BaseModel):
    role: str = Field(
        description="Specialist name from active roster (e.g. Researcher, CodebaseExplorer, Coder, CodeReviewer)."
    )
    objective: str = Field(description="Clear, self-contained task objective.")
    boundaries: str = Field(
        default="",
        description="Explicit scope boundaries to avoid overlap with parallel peers.",
    )
    output_format: str = Field(
        default="Concise structured summary with exact URLs or file:line citations",
        description="Expected structure for the subagent's compressed report.",
    )
    max_tool_calls: int = Field(
        default=8,
        ge=1,
        le=20,
        description="Tool call budget scaled to subtask complexity (1-20).",
    )


def normalize_plan_steps(raw_steps: Any) -> List[PlanStep]:
    """Validate and normalize raw step dicts or PlanStepInput models into canonical PlanSteps."""
    if not isinstance(raw_steps, list):
        return []
    normalized: List[PlanStep] = []
    for idx, item in enumerate(raw_steps, start=1):
        if isinstance(item, PlanStepInput):
            data = item.model_dump()
        elif isinstance(item, dict):
            data = dict(item)
        elif isinstance(item, str):
            data = {"title": item}
        else:
            continue

        title = str(data.get("title") or "").strip()
        if not title:
            continue
        raw_status = str(data.get("status") or "pending").strip().lower()
        status = raw_status if raw_status in VALID_STEP_STATUSES else "pending"
        step_id = str(data.get("id") or f"step_{idx}").strip() or f"step_{idx}"
        role = data.get("assigned_role")
        assigned_role = str(role).strip() if role else None
        normalized.append(
            {
                "id": step_id,
                "title": title,
                "status": status,
                "assigned_role": assigned_role,
            }
        )
    return normalized


def calculate_plan_progress(steps: List[PlanStep]) -> int:
    """Return integer completion percentage (0-100) for a structured plan."""
    if not steps:
        return 0
    done_count = sum(1 for s in steps if s.get("status") == "done")
    return int((done_count / len(steps)) * 100)


def format_plan_markdown(steps: List[PlanStep]) -> str:
    """Render structured plan steps as a concise markdown checklist."""
    lines: List[str] = []
    for step in steps:
        status = step.get("status", "pending")
        mark = "x" if status == "done" else ("-" if status == "in_progress" else ("!" if status == "blocked" else " "))
        role_suffix = f" ({step['assigned_role']})" if step.get("assigned_role") else ""
        lines.append(f"- [{mark}] {step['title']}{role_suffix}")
    return "\n".join(lines)


@tool
def save_plan(steps: List[PlanStepInput]) -> str:
    """
    Create or update the structured multi-step execution plan for complex tasks.
    Persists plan progress to graph state and long-term store so long runs stay grounded.
    """
    normalized = normalize_plan_steps(steps)
    progress = calculate_plan_progress(normalized)
    if not normalized:
        return "Plan cleared (0 steps)."
    return f"Plan saved ({len(normalized)} steps, {progress}% complete):\n{format_plan_markdown(normalized)}"


@tool
def spawn_subagents(tasks: List[SubagentTaskInput]) -> str:
    """
    Dispatch 1 to N independent subagent tasks concurrently in isolated context windows.
    Each subagent executes its own multi-step tool loop and returns a compressed, cited report.
    """
    return f"Dispatched {len(tasks)} subagent task(s)."


lead_tools = [save_plan, spawn_subagents, read_artifact, list_artifacts]
