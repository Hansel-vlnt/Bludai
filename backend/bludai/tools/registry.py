from typing import List, Dict, Any, Literal, Optional
from langchain_core.tools import BaseTool

from bludai.tools.file_tools import create_file, read_file, replace_content, list_dir, grep_search
from bludai.tools.git_tools import git_diff, git_log_recent, git_status
from bludai.tools.shell_tools import run_terminal_command
from bludai.tools.vector_tools import semantic_code_search, index_project_codebase
from bludai.tools.web_tools import web_search, web_fetch
from bludai.tools.time_tools import get_current_time
from bludai.tools.artifact_tools import write_artifact, read_artifact, list_artifacts
from bludai.tools.lead_tools import save_plan

ToolPrivilege = Literal["read_only", "planning", "artifact", "execution", "system"]
VALID_TOOL_PRIVILEGES = frozenset({"read_only", "planning", "artifact", "execution", "system"})

ALL_TOOLS: Dict[str, BaseTool] = {
    "create_file": create_file,
    "read_file": read_file,
    "replace_content": replace_content,
    "list_dir": list_dir,
    "grep_search": grep_search,
    "git_status": git_status,
    "git_diff": git_diff,
    "git_log_recent": git_log_recent,
    "run_terminal_command": run_terminal_command,
    "semantic_code_search": semantic_code_search,
    "index_project_codebase": index_project_codebase,
    "web_search": web_search,
    "web_fetch": web_fetch,
    "get_current_time": get_current_time,
    "write_artifact": write_artifact,
    "read_artifact": read_artifact,
    "list_artifacts": list_artifacts,
    "save_plan": save_plan,
}

TOOL_METADATA: List[Dict[str, Any]] = [
    {
        "id": "read_file",
        "name": "Read File",
        "category": "File Operations",
        "description": "Read 1-indexed line ranges from files in the active workspace.",
        "risk": "low",
        "privilege": "read_only",
    },
    {
        "id": "list_dir",
        "name": "List Directory",
        "category": "File Operations",
        "description": "List files and subdirectories in the active workspace with noise pruning.",
        "risk": "low",
        "privilege": "read_only",
    },
    {
        "id": "create_file",
        "name": "Create File",
        "category": "File Operations",
        "description": "Create new files with designated code content.",
        "risk": "medium",
        "privilege": "execution",
    },
    {
        "id": "replace_content",
        "name": "Edit / Replace File",
        "category": "File Operations",
        "description": "Precise search-and-replace edits in existing files with ambiguity checks.",
        "risk": "medium",
        "privilege": "execution",
    },
    {
        "id": "grep_search",
        "name": "Grep Code Search",
        "category": "Codebase Search",
        "description": "Search workspace files using regular expressions and file globs.",
        "risk": "low",
        "privilege": "read_only",
    },
    {
        "id": "git_status",
        "name": "Git Status",
        "category": "Git",
        "description": "Show compact branch and working-tree status jailed to the active workspace.",
        "risk": "low",
        "privilege": "read_only",
    },
    {
        "id": "git_diff",
        "name": "Git Diff",
        "category": "Git",
        "description": "Inspect bounded unstaged or staged unified diffs in the active workspace without dumping binaries.",
        "risk": "low",
        "privilege": "read_only",
    },
    {
        "id": "git_log_recent",
        "name": "Git Recent Log",
        "category": "Git",
        "description": "Inspect recent oneline commit history (up to 25 commits) scoped to the active workspace.",
        "risk": "low",
        "privilege": "read_only",
    },
    {
        "id": "semantic_code_search",
        "name": "Semantic Code Search",
        "category": "Codebase Search",
        "description": "Find components, functions, or files using workspace-scoped vector embeddings.",
        "risk": "low",
        "privilege": "read_only",
    },
    {
        "id": "index_project_codebase",
        "name": "Index Codebase",
        "category": "Codebase Search",
        "description": "Re-index active workspace files into its scoped ChromaDB vector collection.",
        "risk": "low",
        "privilege": "system",
    },
    {
        "id": "run_terminal_command",
        "name": "Terminal Command Execution",
        "category": "Terminal",
        "description": "Execute terminal commands, tests, builds, and scripts with approval guards.",
        "risk": "high",
        "privilege": "execution",
    },
    {
        "id": "web_search",
        "name": "Live Web Search",
        "category": "Internet Search",
        "description": "Search the live web via Tavily, Brave, SearXNG, DuckDuckGo, or Wikipedia.",
        "risk": "low",
        "privilege": "read_only",
    },
    {
        "id": "web_fetch",
        "name": "Fetch Web Page",
        "category": "Internet Search",
        "description": "Fetch and extract readable text from public HTTP(S) pages with SSRF protection.",
        "risk": "low",
        "privilege": "read_only",
    },
    {
        "id": "write_artifact",
        "name": "Write Artifact",
        "category": "Artifacts",
        "description": "Save large notes, tables, or reports to the thread's isolated scratchpad.",
        "risk": "low",
        "privilege": "artifact",
    },
    {
        "id": "read_artifact",
        "name": "Read Artifact",
        "category": "Artifacts",
        "description": "Read line ranges from a previously saved thread artifact.",
        "risk": "low",
        "privilege": "artifact",
    },
    {
        "id": "list_artifacts",
        "name": "List Artifacts",
        "category": "Artifacts",
        "description": "List all saved artifacts in the current thread scratchpad.",
        "risk": "low",
        "privilege": "artifact",
    },
    {
        "id": "get_current_time",
        "name": "Current Date & Time",
        "category": "System",
        "description": "Fetch the current local date, time, and day of the week directly without terminal execution.",
        "risk": "low",
        "privilege": "system",
    },
    {
        "id": "save_plan",
        "name": "Save Execution Plan",
        "category": "Planning",
        "description": "Create or update a structured multi-step execution plan before delegating work.",
        "risk": "low",
        "privilege": "planning",
    },
]

TOOL_PRIVILEGE_MAP: Dict[str, str] = {m["id"]: m["privilege"] for m in TOOL_METADATA}


def get_tool(tool_id: str) -> Optional[BaseTool]:
    """Resolves a tool ID to its callable BaseTool instance."""
    return ALL_TOOLS.get(tool_id)


def get_tool_privilege(tool_id: str) -> Optional[str]:
    """Returns the privilege level of a registered tool ID, or None if unknown."""
    return TOOL_PRIVILEGE_MAP.get(tool_id)


def is_execution_tool(tool_id: str) -> bool:
    """Returns True when a tool mutates workspace state or executes shell commands."""
    return TOOL_PRIVILEGE_MAP.get(tool_id) == "execution"


def is_known_tool(tool_id: str) -> bool:
    """Returns True when tool_id is present in the static tool registry."""
    return tool_id in ALL_TOOLS


def resolve_tools(tool_ids: List[str]) -> List[BaseTool]:
    """Resolves a list of tool IDs into a list of executable BaseTool instances."""
    resolved = []
    for tid in tool_ids:
        t = ALL_TOOLS.get(tid)
        if t:
            resolved.append(t)
    return resolved


def list_available_tools() -> List[Dict[str, Any]]:
    """Returns metadata for all registered tools."""
    return list(TOOL_METADATA)
