from typing import List, Dict, Any, Optional
from langchain_core.tools import BaseTool

from bludai.tools.file_tools import create_file, read_file, replace_content, list_dir, grep_search
from bludai.tools.shell_tools import run_terminal_command
from bludai.tools.vector_tools import semantic_code_search, index_project_codebase
from bludai.tools.web_tools import web_search, web_fetch
from bludai.tools.time_tools import get_current_time
from bludai.tools.artifact_tools import write_artifact, read_artifact, list_artifacts

ALL_TOOLS: Dict[str, BaseTool] = {
    "create_file": create_file,
    "read_file": read_file,
    "replace_content": replace_content,
    "list_dir": list_dir,
    "grep_search": grep_search,
    "run_terminal_command": run_terminal_command,
    "semantic_code_search": semantic_code_search,
    "index_project_codebase": index_project_codebase,
    "web_search": web_search,
    "web_fetch": web_fetch,
    "get_current_time": get_current_time,
    "write_artifact": write_artifact,
    "read_artifact": read_artifact,
    "list_artifacts": list_artifacts,
}

TOOL_METADATA: List[Dict[str, Any]] = [
    {
        "id": "read_file",
        "name": "Read File",
        "category": "File Operations",
        "description": "Read 1-indexed line ranges from files in the active workspace.",
        "risk": "low",
    },
    {
        "id": "list_dir",
        "name": "List Directory",
        "category": "File Operations",
        "description": "List files and subdirectories in the active workspace with noise pruning.",
        "risk": "low",
    },
    {
        "id": "create_file",
        "name": "Create File",
        "category": "File Operations",
        "description": "Create new files with designated code content.",
        "risk": "medium",
    },
    {
        "id": "replace_content",
        "name": "Edit / Replace File",
        "category": "File Operations",
        "description": "Precise search-and-replace edits in existing files with ambiguity checks.",
        "risk": "medium",
    },
    {
        "id": "grep_search",
        "name": "Grep Code Search",
        "category": "Codebase Search",
        "description": "Search workspace files using regular expressions and file globs.",
        "risk": "low",
    },
    {
        "id": "semantic_code_search",
        "name": "Semantic Code Search",
        "category": "Codebase Search",
        "description": "Find components, functions, or files using workspace-scoped vector embeddings.",
        "risk": "low",
    },
    {
        "id": "index_project_codebase",
        "name": "Index Codebase",
        "category": "Codebase Search",
        "description": "Re-index active workspace files into its scoped ChromaDB vector collection.",
        "risk": "low",
    },
    {
        "id": "run_terminal_command",
        "name": "Terminal Command Execution",
        "category": "Terminal",
        "description": "Execute terminal commands, tests, builds, and scripts with approval guards.",
        "risk": "high",
    },
    {
        "id": "web_search",
        "name": "Live Web Search",
        "category": "Internet Search",
        "description": "Search the live web via Tavily, Brave, SearXNG, DuckDuckGo, or Wikipedia.",
        "risk": "low",
    },
    {
        "id": "web_fetch",
        "name": "Fetch Web Page",
        "category": "Internet Search",
        "description": "Fetch and extract readable text from public HTTP(S) pages with SSRF protection.",
        "risk": "low",
    },
    {
        "id": "write_artifact",
        "name": "Write Artifact",
        "category": "Artifacts",
        "description": "Save large notes, tables, or reports to the thread's isolated scratchpad.",
        "risk": "low",
    },
    {
        "id": "read_artifact",
        "name": "Read Artifact",
        "category": "Artifacts",
        "description": "Read line ranges from a previously saved thread artifact.",
        "risk": "low",
    },
    {
        "id": "list_artifacts",
        "name": "List Artifacts",
        "category": "Artifacts",
        "description": "List all saved artifacts in the current thread scratchpad.",
        "risk": "low",
    },
    {
        "id": "get_current_time",
        "name": "Current Date & Time",
        "category": "System",
        "description": "Fetch the current local date, time, and day of the week directly without terminal execution.",
        "risk": "low",
    },
]


def get_tool(tool_id: str) -> Optional[BaseTool]:
    """Resolves a tool ID to its callable BaseTool instance."""
    return ALL_TOOLS.get(tool_id)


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
