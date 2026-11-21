import fnmatch
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Callable, List
from langchain_core.tools import tool
from rich.console import Console

from bludai.core.path_sanitizer import is_within_base, safe_join_and_resolve
from bludai.core.workspace_manager import workspace_manager

console = Console()

PRUNE_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    ".cache",
}
SENSITIVE_FILE_GLOBS = (".env", ".env.*", "*.pem", "*.key")
MAX_READ_CHARS = 12000
MAX_READ_FILE_BYTES = 5 * 1024 * 1024  # 5 MB safety limit for read_file
MAX_LIST_ENTRIES = 200


def _enforce_jail(filepath: str) -> str:
    try:
        active_root = workspace_manager.get_active_path()
        abs_path = safe_join_and_resolve(active_root, filepath)
        return str(abs_path)
    except Exception as e:
        raise PermissionError(f"Path traversal blocked: {e}")


def is_sensitive_file(filename: str) -> bool:
    """Return True for credential/secret files excluded from search by default."""
    low = (filename or "").strip().lower()
    return any(fnmatch.fnmatch(low, pat) for pat in SENSITIVE_FILE_GLOBS)


def is_binary_file(filepath: str) -> bool:
    try:
        with open(filepath, "rb") as f:
            return b"\x00" in f.read(4096)
    except OSError:
        return True


def _compile_file_glob(file_glob: str) -> Callable[[str, str], bool]:
    """
    Compile a glob like '*.py', '**/*.py', 'sub/*.py', or 'a/**/*.py' into a
    matcher(rel_from_search, rel_from_root) matching ripgrep's -g semantics.
    """
    g = (file_glob or "").strip().replace("\\", "/")
    if not g or g == "*":
        return lambda _rel_search, _rel_root: True

    if "/" not in g:
        return lambda rel_search, _rel_root: fnmatch.fnmatch(os.path.basename(rel_search), g)

    pattern_str = g.lstrip("/")
    if pattern_str.startswith("./"):
        pattern_str = pattern_str[2:]

    regex_parts: List[str] = ["^"]
    i = 0
    n = len(pattern_str)
    while i < n:
        if pattern_str[i : i + 3] == "**/":
            regex_parts.append("(?:.*/)?")
            i += 3
        elif pattern_str[i : i + 3] == "/**" and i + 3 == n:
            regex_parts.append("(?:/.*)?")
            i += 3
        elif pattern_str[i : i + 2] == "**":
            regex_parts.append(".*")
            i += 2
        elif pattern_str[i] == "*":
            regex_parts.append("[^/]*")
            i += 1
        elif pattern_str[i] == "?":
            regex_parts.append("[^/]")
            i += 1
        else:
            regex_parts.append(re.escape(pattern_str[i]))
            i += 1
    regex_parts.append("$")
    compiled = re.compile("".join(regex_parts))

    def _matches(rel_search: str, rel_root: str) -> bool:
        rs = rel_search.replace("\\", "/").lstrip("./")
        rr = rel_root.replace("\\", "/").lstrip("./")
        return bool(compiled.match(rs) or compiled.match(rr))

    return _matches


def format_line_slice(
    label: str,
    lines: List[str],
    start_line: int = 1,
    end_line: int = 250,
    max_chars: int = MAX_READ_CHARS,
    tool_hint: str = "read_file",
) -> str:
    """Format a 1-indexed line-numbered slice with a hard character safety cap."""
    total_lines = len(lines)
    if total_lines == 0:
        return f"[{label} | Empty file (0 lines)]"

    start = max(1, int(start_line))
    end = max(start, int(end_line))
    if start > total_lines:
        return f"[{label} | Requested start_line={start} exceeds total lines ({total_lines})]"

    requested_end = min(end, total_lines)
    out_lines: List[str] = []
    chars_used = 0
    actual_end = start - 1
    char_capped = False
    next_start = requested_end + 1

    for line_no in range(start, requested_end + 1):
        text = lines[line_no - 1].rstrip("\r\n")
        entry = f"{line_no}: {text}"
        if chars_used + len(entry) + 1 > max_chars:
            if not out_lines:
                # Single line exceeds budget (e.g. minified bundle): return bounded prefix
                out_lines.append(entry[:max_chars] + " ...[line truncated]")
                actual_end = line_no
                next_start = line_no + 1
            else:
                next_start = line_no
            char_capped = True
            break
        out_lines.append(entry)
        chars_used += len(entry) + 1
        actual_end = line_no

    header = f"[{label} | Lines {start}-{actual_end} of {total_lines}]"
    body = "\n".join(out_lines)
    if char_capped:
        if next_start <= total_lines:
            next_end = min(total_lines, next_start + 249)
            footer = (
                f"\n... [Output capped at {max_chars:,} chars. "
                f"Call {tool_hint} with start_line={next_start}, end_line={next_end} to continue.]"
            )
        else:
            footer = (
                f"\n... [Output capped at {max_chars:,} chars on final line {actual_end} of {total_lines}. "
                f"Line exceeds character limit; use grep_search for targeted inspection.]"
            )
        return f"{header}\n{body}{footer}"
    if actual_end < total_lines:
        next_end = min(total_lines, actual_end + 250)
        footer = (
            f"\n... [Showing lines {start}-{actual_end} of {total_lines}. "
            f"Call {tool_hint} with start_line={actual_end + 1}, end_line={next_end} to read more.]"
        )
        return f"{header}\n{body}{footer}"
    return f"{header}\n{body}"


@tool
def create_file(filepath: str, content: str) -> str:
    """Creates a new file at the specified filepath with the given content."""
    try:
        abs_path = _enforce_jail(filepath)
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)
        with open(abs_path, "w", encoding="utf-8") as f:
            f.write(content)
        try:
            console.print(f"[bold green]File Tool:[/] Created file at [cyan]{abs_path}[/]")
        except Exception:
            pass
        return f"Successfully created file at {filepath}"
    except Exception as e:
        return f"Error creating file: {e}"


@tool
def read_file(filepath: str, start_line: int = 1, end_line: int = 250) -> str:
    """
    Reads 1-indexed numbered lines from a file inside the active workspace.
    Use start_line and end_line to paginate through large files safely.
    """
    try:
        abs_path = _enforce_jail(filepath)
        if not os.path.exists(abs_path):
            return f"Error: File does not exist at {filepath}"
        if os.path.isdir(abs_path):
            return f"Error: '{filepath}' is a directory. Use list_dir instead."

        file_size = os.path.getsize(abs_path)
        if file_size > MAX_READ_FILE_BYTES:
            return (
                f"Error: File '{filepath}' is too large to read directly "
                f"({file_size:,} bytes; limit is {MAX_READ_FILE_BYTES:,} bytes). "
                f"Use grep_search to locate specific lines."
            )
        if is_binary_file(abs_path):
            return f"Error: File '{filepath}' appears to be a binary file and cannot be read as text."

        with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()

        active_root = workspace_manager.get_active_path()
        rel_path = os.path.relpath(abs_path, active_root).replace("\\", "/")
        return format_line_slice(
            label=f"File: {rel_path}",
            lines=lines,
            start_line=start_line,
            end_line=end_line,
            max_chars=MAX_READ_CHARS,
            tool_hint="read_file",
        )
    except Exception as e:
        return f"Error reading file: {e}"


@tool
def replace_content(
    filepath: str,
    old_content: str,
    new_content: str,
    replace_all: bool = False,
) -> str:
    """
    Replaces exact text (old_content) with new_content in a workspace file.
    Errors with match line numbers if multiple occurrences exist unless replace_all=True.
    """
    try:
        if not old_content:
            return "Error: old_content must not be empty."

        abs_path = _enforce_jail(filepath)
        if not os.path.exists(abs_path):
            return f"Error: File does not exist at {filepath}"
        if os.path.isdir(abs_path):
            return f"Error: '{filepath}' is a directory."

        with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()

        occurrences = content.count(old_content)
        if occurrences == 0:
            return "Error: The target text to replace was not found in the file. Make sure of exact whitespace match."

        if occurrences > 1 and not replace_all:
            line_nums = []
            search_idx = 0
            while len(line_nums) < 10:
                pos = content.find(old_content, search_idx)
                if pos == -1:
                    break
                line_nums.append(content.count("\n", 0, pos) + 1)
                search_idx = pos + len(old_content)
            loc_str = ", ".join(str(n) for n in line_nums)
            if occurrences > len(line_nums):
                loc_str += ", ..."
            return (
                f"Error: Found {occurrences} occurrences of old_content in {filepath} "
                f"(lines: {loc_str}). Provide more surrounding context for a unique match "
                f"or pass replace_all=True."
            )

        if replace_all:
            updated_content = content.replace(old_content, new_content)
            replaced_count = occurrences
        else:
            updated_content = content.replace(old_content, new_content, 1)
            replaced_count = 1

        with open(abs_path, "w", encoding="utf-8") as f:
            f.write(updated_content)

        try:
            console.print(f"[bold green]File Tool:[/] Modified file [cyan]{abs_path}[/]")
        except Exception:
            pass
        return f"Successfully updated file {filepath} ({replaced_count} occurrence(s) replaced)"
    except Exception as e:
        return f"Error modifying file: {e}"


@tool
def list_dir(path: str = ".", max_depth: int = 2) -> str:
    """
    Lists files and subdirectories inside the active workspace up to max_depth.
    Automatically skips noisy folders (.git, node_modules, .venv, __pycache__, dist, build)
    and rejects symlinks or Windows NTFS junctions escaping the workspace.
    """
    try:
        abs_path = _enforce_jail(path)
        if not os.path.exists(abs_path):
            return f"Error: Path does not exist: {path}"
        if not os.path.isdir(abs_path):
            return f"Error: Path is not a directory: {path}"

        depth_limit = max(1, min(int(max_depth), 6))
        active_root = workspace_manager.get_active_path()
        base_root = Path(active_root).resolve(strict=True)
        rel_root = os.path.relpath(abs_path, active_root).replace("\\", "/")
        if rel_root == ".":
            rel_root = os.path.basename(active_root) or "."

        entries: List[str] = []
        total_dirs = 0
        total_files = 0
        truncated = False

        def walk(curr_dir: str, depth: int) -> None:
            nonlocal total_dirs, total_files, truncated
            if depth > depth_limit or truncated:
                return
            try:
                names = os.listdir(curr_dir)
            except OSError:
                return

            dirs = []
            files = []
            for name in names:
                if name in PRUNE_DIRS:
                    continue
                full = os.path.join(curr_dir, name)
                if not is_within_base(full, base_root):
                    continue
                if os.path.isdir(full):
                    dirs.append((name, full))
                else:
                    files.append((name, full))

            dirs.sort(key=lambda pair: pair[0].lower())
            files.sort(key=lambda pair: pair[0].lower())
            indent = "  " * (depth - 1)

            for name, full in dirs:
                if len(entries) >= MAX_LIST_ENTRIES:
                    truncated = True
                    return
                total_dirs += 1
                entries.append(f"{indent}{name}/")
                if depth < depth_limit:
                    walk(full, depth + 1)

            for name, full in files:
                if len(entries) >= MAX_LIST_ENTRIES:
                    truncated = True
                    return
                total_files += 1
                try:
                    size = os.path.getsize(full)
                    size_str = f"{size} B" if size < 1024 else f"{size / 1024:.1f} KB"
                except OSError:
                    size_str = "?"
                entries.append(f"{indent}{name} ({size_str})")

        walk(abs_path, 1)

        if not entries:
            return f"[Directory: {rel_root} | Empty]"

        header = f"[Directory: {rel_root} | max_depth={depth_limit}]"
        note = " (truncated at 200 entries; pass a narrower path or smaller max_depth)" if truncated else ""
        footer = f"[Summary: {len(entries)} entries shown ({total_dirs} dirs, {total_files} files){note}]"
        return f"{header}\n" + "\n".join(entries) + f"\n{footer}"
    except Exception as e:
        return f"Error listing directory: {e}"


def _grep_with_rg(
    pattern: str,
    abs_path: str,
    active_root: str,
    base_root: Path,
    file_glob: str,
    max_results: int,
) -> tuple[bool, List[str], bool]:
    rg_bin = shutil.which("rg")
    if not rg_bin:
        return False, [], False

    cmd = [
        rg_bin,
        "-n",
        "-H",
        "--no-heading",
        "--color=never",
        "--no-messages",
        "--max-columns=300",
    ]
    for pruned in sorted(PRUNE_DIRS):
        cmd.extend(["-g", f"!{pruned}/**", "-g", f"!{pruned}"])
    for secret_glob in SENSITIVE_FILE_GLOBS:
        cmd.extend(["-g", f"!{secret_glob}"])
    if file_glob and file_glob != "*":
        cmd.extend(["-g", file_glob])
    cmd.extend(["--", pattern, abs_path])

    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=15,
        )
    except Exception:
        return False, [], False

    if res.returncode not in (0, 1):
        return False, [], False

    matches: List[str] = []
    truncated = False
    for raw_line in res.stdout.splitlines():
        if not raw_line:
            continue
        # On Windows abs_path contains drive colon (e.g. D:\foo\bar.py:12:text)
        m = re.match(r"^(.+?):(\d+):(.*)$", raw_line)
        if not m:
            continue
        fpath, line_no, text = m.group(1), m.group(2), m.group(3)
        if is_sensitive_file(os.path.basename(fpath)) or not is_within_base(fpath, base_root):
            continue
        try:
            rel = os.path.relpath(fpath, active_root).replace("\\", "/")
        except ValueError:
            continue
        if len(matches) >= max_results:
            truncated = True
            break
        matches.append(f"{rel}:{line_no}: {text[:300]}")

    return True, matches, truncated


@tool
def grep_search(
    pattern: str,
    path: str = ".",
    file_glob: str = "*",
    max_results: int = 50,
) -> str:
    """
    Searches workspace files for lines matching a regular expression pattern.
    Returns matches as 'filepath:line_number: line_text', skipping binary files,
    sensitive secret files (.env*, *.pem, *.key), build directories, and symlinks/junctions.
    """
    try:
        if not pattern:
            return "Error: pattern must not be empty."

        abs_path = _enforce_jail(path)
        if not os.path.exists(abs_path):
            return f"Error: Path does not exist: {path}"

        try:
            regex = re.compile(pattern)
        except re.error as err:
            return f"Error: Invalid regular expression '{pattern}': {err}"

        limit = max(1, min(int(max_results), 200))
        active_root = workspace_manager.get_active_path()
        base_root = Path(active_root).resolve(strict=True)

        if os.path.isfile(abs_path) and is_sensitive_file(os.path.basename(abs_path)):
            return f"No matches found for pattern '{pattern}' in '{path}' (sensitive secret files are excluded by default)."

        used_rg, matches, truncated = _grep_with_rg(pattern, abs_path, active_root, base_root, file_glob, limit)

        if not used_rg:
            matches = []
            truncated = False
            glob_matches = _compile_file_glob(file_glob)

            def scan_file(fpath: str) -> None:
                nonlocal truncated
                if truncated:
                    return
                fname = os.path.basename(fpath)
                if is_sensitive_file(fname) or not is_within_base(fpath, base_root):
                    return
                if is_binary_file(fpath):
                    return
                rel = os.path.relpath(fpath, active_root).replace("\\", "/")
                try:
                    with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                        for line_no, line in enumerate(f, start=1):
                            if regex.search(line):
                                if len(matches) >= limit:
                                    truncated = True
                                    return
                                matches.append(f"{rel}:{line_no}: {line.rstrip()[:300]}")
                except OSError:
                    return

            if os.path.isfile(abs_path):
                rel_root = os.path.relpath(abs_path, active_root).replace("\\", "/")
                if glob_matches(os.path.basename(abs_path), rel_root):
                    scan_file(abs_path)
            else:
                for root, dirs, files in os.walk(abs_path):
                    dirs[:] = sorted(
                        d for d in dirs
                        if d not in PRUNE_DIRS and is_within_base(os.path.join(root, d), base_root)
                    )
                    for fname in sorted(files):
                        if is_sensitive_file(fname):
                            continue
                        fpath = os.path.join(root, fname)
                        rel_search = os.path.relpath(fpath, abs_path).replace("\\", "/")
                        rel_root = os.path.relpath(fpath, active_root).replace("\\", "/")
                        if not glob_matches(rel_search, rel_root):
                            continue
                        scan_file(fpath)
                        if truncated:
                            break
                    if truncated:
                        break

        if not matches:
            return f"No matches found for pattern '{pattern}' in '{path}' (glob='{file_glob}')."

        trunc_note = f" (capped at {limit}; narrow path or pattern for more)" if truncated else ""
        header = f"[Grep: '{pattern}' in '{path}' | {len(matches)} match(es){trunc_note}]"
        return f"{header}\n" + "\n".join(matches)
    except Exception as e:
        return f"Error running grep_search: {e}"


file_tools = [create_file, read_file, replace_content, list_dir, grep_search]
