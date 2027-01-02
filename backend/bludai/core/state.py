import operator
from typing import Annotated, Any, Dict, List, Optional, TypedDict
from langgraph.graph.message import add_messages


def _reports_reducer(existing: Optional[List[Dict[str, Any]]], update: Any) -> List[Dict[str, Any]]:
    """Accumulates parallel SubagentReports and supports clean reset via {'__reset__': True}."""
    if isinstance(update, dict) and update.get("__reset__"):
        return []
    if isinstance(update, list):
        return list(existing or []) + update
    return list(existing or [])


class PlanStep(TypedDict):
    id: str
    title: str
    status: str  # "pending" | "in_progress" | "done" | "blocked"
    assigned_role: Optional[str]


class SubagentReport(TypedDict, total=False):
    subagent_id: str
    role: str
    objective: str
    status: str  # "completed" | "budget_reached" | "cancelled" | "error"
    summary: str
    sources: List[Dict[str, str]]  # [{"type": "url"|"file", "ref": "...", "title": "..."}]
    artifacts: List[str]           # ["artifact://..."]
    files_touched: List[str]
    unresolved_issues: List[str]
    tool_calls_used: int
    tokens: Dict[str, int]


class AgentState(TypedDict, total=False):
    messages: Annotated[list, add_messages]
    plan: List[PlanStep]
    checklist: str
    progress: int
    next: str
    temperature: Optional[float]
    lead_model: Optional[str]
    verify_citations: bool
    project_path: str
    project_name: str
    project_rules: str
    pending_dispatch_call_id: Optional[str]
    pending_dispatch_call_ids: List[str]
    pending_subagent_tasks: List[Dict[str, Any]]
    subagent_reports: Annotated[List[SubagentReport], _reports_reducer]
    collected_sources: Annotated[List[Dict[str, str]], operator.add]
    artifacts: Annotated[List[str], operator.add]
    subagent_tokens: Annotated[List[Dict[str, int]], operator.add]
    final_draft: Optional[str]
    needs_verification: bool
