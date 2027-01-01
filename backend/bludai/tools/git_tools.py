from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import List, Optional, Tuple

from langchain_core.tools import tool

from bludai.core.path_sanitizer import InvalidPathError, PathTraversalError, safe_join_and_resolve
from bludai.core.workspace_manager import workspace_manager

DEFAULT_GIT_TIMEOUT = 15.0
MAX_GIT_OUTPUT_CHARS = 12000
MAX_GIT_LOG_LIMIT = 25
MAX_GIT_CONTEXT_LINES = 20


def _resolve_git_target(path: str) -> Tuple[Path, str]:
    """
    Resolve `path` strictly within the active workspace jail and return `(workspace_root, rel_pathspec)`.
    Raises PermissionError on traversal, symlink/junction escape, or invalid path.
    """
    active_root = workspace_manager.get_active_path()
    try:
        root_path = Path(active_root).resolve(strict=True)
        resolved = safe_join_and_resolve(root_path, path or ".")
    except (PathTraversalError, InvalidPathError, ValueError, FileNotFoundError) as err:
        raise PermissionError(f"Path traversal blocked: {err}") from err

    rel = resolved.relative_to(root_path).as_posix()
    return root_path, (rel if rel else ".")


def _truncate_git_output(text: str, *, max_chars: Optional[int] = None, guidance: str = "") -> str:
    cap = MAX_GIT_OUTPUT_CHARS if max_chars is None else max_chars
    if len(text) <= cap:
        return text
    cut = text[:cap]
    last_nl = cut.rfind("\n")
    if last_nl > cap // 2:
        cut = cut[:last_nl]
    hint = f" {guidance}" if guidance else ""
    return (
        f"{cut}\n"
        f"... [Output truncated at {cap:,} chars (showing {len(cut):,} of {len(text):,} chars).{hint}]"
    )


def _run_git_readonly(
    args: List[str],
    *,
    cwd: Path,
    timeout: Optional[float] = None,
) -> Tuple[int, str, str]:
    """Execute a read-only git command with shell=False, non-interactive env, and UTF-8 safe decoding."""
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.setdefault("LC_ALL", "C")
    effective_timeout = DEFAULT_GIT_TIMEOUT if timeout is None else timeout

    proc = subprocess.run(
        ["git", "--no-pager", *args],
        cwd=str(cwd),
        shell=False,
        capture_output=True,
        timeout=effective_timeout,
        env=env,
    )
    stdout = (proc.stdout or b"").decode("utf-8", errors="replace")
    stderr = (proc.stderr or b"").decode("utf-8", errors="replace")
    return proc.returncode, stdout, stderr


def _format_git_error(stderr: str) -> str:
    clean = (stderr or "").strip()
    low = clean.lower()
    if "not a git repository" in low:
        return "Error: Active workspace is not a git repository."
    if not clean:
        return "Error: git command failed."
    return f"Error: {clean}"


@tool
def git_status(path: str = ".") -> str:
    """
    Show compact git branch and working-tree status (`git status --short --branch`) jailed to the active workspace.
    Optional `path` scopes status to a relative file or subdirectory inside the workspace.
    """
    try:
        root_path, target_spec = _resolve_git_target(path)
    except PermissionError as err:
        return f"Error: {err}"

    try:
        rc, stdout, stderr = _run_git_readonly(
            ["status", "--short", "--branch", "--", target_spec],
            cwd=root_path,
        )
    except FileNotFoundError:
        return "Error: 'git' executable not found on PATH."
    except subprocess.TimeoutExpired:
        return f"Error: git status timed out after {DEFAULT_GIT_TIMEOUT:.0f}s."
    except Exception as err:
        return f"Error: git status failed: {err}"

    if rc != 0:
        return _format_git_error(stderr)

    cleaned = stdout.rstrip()
    if not cleaned:
        return "(working tree clean)"
    lines = cleaned.splitlines()
    if len(lines) == 1 and lines[0].startswith("## "):
        return f"{lines[0]}\n(working tree clean)"

    return _truncate_git_output(
        cleaned,
        guidance="Pass a narrower 'path' subdirectory to inspect specific changes.",
    )


@tool
def git_diff(path: str = "", staged: bool = False, context_lines: int = 3) -> str:
    """
    Show a bounded unified git diff for the active workspace (read-only; never dumps binary bytes).
    Set `staged=True` to inspect staged changes (`--cached`), `path` to scope to a file/directory,
    and `context_lines` (0-20) to control surrounding diff context.
    """
    try:
        root_path, target_spec = _resolve_git_target(path or ".")
    except PermissionError as err:
        return f"Error: {err}"

    try:
        ctx = max(0, min(int(context_lines), MAX_GIT_CONTEXT_LINES))
    except (TypeError, ValueError):
        ctx = 3

    argv = ["diff", "--no-color", "--no-ext-diff", "--no-textconv", f"-U{ctx}"]
    if staged:
        argv.append("--cached")
    argv.extend(["--", target_spec])

    try:
        rc, stdout, stderr = _run_git_readonly(argv, cwd=root_path)
    except FileNotFoundError:
        return "Error: 'git' executable not found on PATH."
    except subprocess.TimeoutExpired:
        return f"Error: git diff timed out after {DEFAULT_GIT_TIMEOUT:.0f}s."
    except Exception as err:
        return f"Error: git diff failed: {err}"

    if rc != 0:
        return _format_git_error(stderr)

    cleaned = stdout.rstrip()
    if not cleaned:
        return "No staged changes." if staged else "No unstaged changes."

    return _truncate_git_output(
        cleaned,
        guidance="Pass a narrower 'path' (e.g., git_diff(path='relative/file.py')) or lower 'context_lines'.",
    )


@tool
def git_log_recent(limit: int = 10, path: str = "") -> str:
    """
    Show compact recent git commit history (`--oneline --decorate`, capped at 25 commits) jailed to the active workspace.
    Optional `path` filters history to a relative file or subdirectory.
    """
    try:
        root_path, target_spec = _resolve_git_target(path or ".")
    except PermissionError as err:
        return f"Error: {err}"

    try:
        max_count = max(1, min(int(limit), MAX_GIT_LOG_LIMIT))
    except (TypeError, ValueError):
        max_count = 10

    try:
        rc, stdout, stderr = _run_git_readonly(
            ["log", "--no-color", f"--max-count={max_count}", "--oneline", "--decorate", "--", target_spec],
            cwd=root_path,
        )
    except FileNotFoundError:
        return "Error: 'git' executable not found on PATH."
    except subprocess.TimeoutExpired:
        return f"Error: git log timed out after {DEFAULT_GIT_TIMEOUT:.0f}s."
    except Exception as err:
        return f"Error: git log failed: {err}"

    if rc != 0:
        low = (stderr or "").lower()
        if "does not have any commits yet" in low or "unknown revision" in low:
            return "No commits yet in this repository."
        return _format_git_error(stderr)

    cleaned = stdout.rstrip()
    if not cleaned:
        return "No matching commits found."

    return _truncate_git_output(
        cleaned,
        guidance="Reduce 'limit' or pass a specific 'path'.",
    )
