import os
import re
from contextvars import ContextVar
from pathlib import Path
from typing import Optional
from langchain_core.tools import tool

from bludai.core.path_sanitizer import safe_join_and_resolve
from bludai.tools.file_tools import (
    MAX_READ_CHARS,
    MAX_READ_FILE_BYTES,
    format_line_slice,
    is_binary_file,
)

ARTIFACTS_ROOT = os.environ.get(
    "BLUDAI_ARTIFACTS_DIR",
    os.path.join(os.path.expanduser("~"), ".bludai_artifacts"),
)

active_thread_id_ctx: ContextVar[str] = ContextVar("active_thread_id_ctx", default="default")


def _sanitize_thread_id(thread_id: Optional[str]) -> str:
    raw = (thread_id or active_thread_id_ctx.get() or "default").strip()
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", raw)
    if not safe or safe in (".", ".."):
        return "default"
    return safe[:120]


def get_thread_artifacts_dir(thread_id: Optional[str] = None) -> Path:
    """Return the jailed artifact scratchpad directory for the active (or given) thread."""
    root = Path(ARTIFACTS_ROOT)
    root.mkdir(parents=True, exist_ok=True)
    safe_tid = _sanitize_thread_id(thread_id)
    thread_dir = safe_join_and_resolve(root, safe_tid)
    thread_dir.mkdir(parents=True, exist_ok=True)
    return thread_dir


def _clean_artifact_name(filename: str) -> str:
    name = (filename or "").strip()
    if name.startswith("artifact://"):
        name = name[len("artifact://"):]
    return name


@tool
def write_artifact(filename: str, content: str) -> str:
    """
    Saves large notes, research extracts, tables, or reports into the thread's
    isolated scratchpad (~/.bludai_artifacts/<thread_id>/) without touching the git repo.
    Returns an artifact:// reference and byte size.
    """
    try:
        clean_name = _clean_artifact_name(filename)
        if not clean_name or clean_name in (".", ".."):
            return "Error: filename must be a valid relative artifact name (e.g. 'research_notes.md')."

        thread_dir = get_thread_artifacts_dir()
        target = safe_join_and_resolve(thread_dir, clean_name)
        if target == thread_dir:
            return "Error: filename must refer to a file, not the artifacts directory itself."

        target.parent.mkdir(parents=True, exist_ok=True)
        encoded = content.encode("utf-8")
        target.write_bytes(encoded)

        rel_name = target.relative_to(thread_dir).as_posix()
        return f"Saved artifact://{rel_name} ({len(encoded)} bytes)"
    except Exception as e:
        return f"Error writing artifact: {e}"


@tool
def read_artifact(filename: str, start_line: int = 1, end_line: int = 250) -> str:
    """
    Reads 1-indexed lines from a previously saved thread artifact (accepts 'name.md' or 'artifact://name.md').
    """
    try:
        clean_name = _clean_artifact_name(filename)
        if not clean_name:
            return "Error: filename is required."

        thread_dir = get_thread_artifacts_dir()
        target = safe_join_and_resolve(thread_dir, clean_name)
        if not target.exists():
            return f"Error: Artifact not found: artifact://{clean_name}"
        if target.is_dir():
            return f"Error: '{clean_name}' is a directory, not an artifact file."

        file_size = target.stat().st_size
        if file_size > MAX_READ_FILE_BYTES:
            return (
                f"Error: Artifact '{clean_name}' is too large to read directly "
                f"({file_size:,} bytes; limit is {MAX_READ_FILE_BYTES:,} bytes)."
            )
        if is_binary_file(str(target)):
            return f"Error: Artifact '{clean_name}' appears to be binary and cannot be read as text."

        lines = target.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        rel_name = target.relative_to(thread_dir).as_posix()
        return format_line_slice(
            label=f"Artifact: artifact://{rel_name}",
            lines=lines,
            start_line=start_line,
            end_line=end_line,
            max_chars=MAX_READ_CHARS,
            tool_hint="read_artifact",
        )
    except Exception as e:
        return f"Error reading artifact: {e}"


@tool
def list_artifacts() -> str:
    """Lists all artifacts saved in the current thread's scratchpad."""
    try:
        thread_dir = get_thread_artifacts_dir()
        items = []
        for path in sorted(thread_dir.rglob("*")):
            if path.is_file():
                rel = path.relative_to(thread_dir).as_posix()
                size = path.stat().st_size
                items.append(f"- artifact://{rel} ({size} bytes)")
        if not items:
            return "No artifacts saved in this thread yet."
        return f"[Thread Artifacts: {len(items)} file(s)]\n" + "\n".join(items)
    except Exception as e:
        return f"Error listing artifacts: {e}"


artifact_tools = [write_artifact, read_artifact, list_artifacts]
