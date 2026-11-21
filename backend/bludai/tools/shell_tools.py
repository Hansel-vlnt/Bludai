import re
import subprocess
from typing import Any, Tuple

from langchain_core.tools import tool
from langgraph.types import interrupt
from rich.console import Console

from bludai.core.run_manager import approval_manager
from bludai.core.settings_manager import settings_manager
from bludai.core.workspace_manager import workspace_manager
from bludai.tools.artifact_tools import active_thread_id_ctx

console = Console()

DESTRUCTIVE_PATTERNS = [
    re.compile(r"(?:^|[;&|(\s])(?:rm|ri|del|erase)\s+", re.IGNORECASE),
    re.compile(r"(?:^|[;&|(\s])(?:rmdir|rd)\b", re.IGNORECASE),
    re.compile(r"(?:^|[;&|(\s])remove-item\b", re.IGNORECASE),
    re.compile(r"(?:^|[;&|(\s])format-[a-z0-9_-]+", re.IGNORECASE),
    re.compile(r"(?:^|[;&|(\s])format(?:\.com|\.exe)?(?:\s+/\S+)*\s+[a-z]:", re.IGNORECASE),
    re.compile(r"(?:^|[;&|(\s])kill\s+", re.IGNORECASE),
    re.compile(r"(?:^|[;&|(\s])(?:stop-process|taskkill)\b", re.IGNORECASE),
    re.compile(r"\bgit\s+push\b[^\n;&|]*(?:--force(?:-with-lease)?|\s-f(?:\s|$))", re.IGNORECASE),
    re.compile(r"\bgit\s+reset\b[^\n;&|]*--hard\b", re.IGNORECASE),
    re.compile(r"\bgit\s+clean\b", re.IGNORECASE),
    re.compile(r"\bgit\s+checkout\b[^\n;&|]*\s--(?:\s|$)", re.IGNORECASE),
    re.compile(r"(?i:\bgit\s+branch\b)[^\n;&|]*(?:\s-D(?:\s|$)|(?i:--delete\s+--force|--force\s+--delete))"),
    re.compile(r"(?:^|[;&|(\s])(?:invoke-expression|iex)(?:[\s(]|$)", re.IGNORECASE),
    re.compile(r"\b(?:curl|wget|irm|invoke-webrequest)\b[^|\n]*\|", re.IGNORECASE),
]


def is_destructive_command(command: str) -> bool:
    """Detect destructive Unix or PowerShell commands that require explicit user confirmation."""
    cmd = (command or "").strip()
    if not cmd:
        return False
    return any(p.search(cmd) for p in DESTRUCTIVE_PATTERNS)


def _get_current_thread_id() -> str:
    try:
        from langgraph.config import get_config
        cfg = get_config()
        tid = cfg.get("configurable", {}).get("thread_id")
        if tid:
            return str(tid)
    except Exception:
        pass
    return active_thread_id_ctx.get() or "default"


def _parse_approval(approval: Any) -> Tuple[bool, bool]:
    """Return (is_approved, always_allow) from a LangGraph interrupt resume payload."""
    if isinstance(approval, bool):
        return approval, False
    if isinstance(approval, str):
        low = approval.strip().lower()
        if low in ("always allow", "always_allow", "always", "2"):
            return True, True
        if low in ("approve", "approve once", "yes", "1"):
            return True, False
        return False, False
    if isinstance(approval, dict):
        action = str(approval.get("action") or "").strip().lower()
        always = bool(approval.get("always_allow")) or action in ("always_allow", "always allow")
        if action in ("reject", "deny"):
            return False, False
        approved = bool(approval.get("approved")) or action in ("approve", "approve once", "always_allow", "always allow")
        return approved, always
    return False, False


@tool
def run_terminal_command(command: str) -> str:
    """
    Runs a shell command on the host operating system inside the active workspace directory.
    In supervised mode (default), requires user approval via LangGraph interrupt unless the
    session has approved the scope. In auto mode, destructive Unix/PowerShell commands still
    require explicit approval.
    """
    settings = settings_manager.get_settings()
    execution_mode = settings.get("execution_mode", "supervised")
    cwd = workspace_manager.get_active_path()
    thread_id = _get_current_thread_id()

    try:
        console.print(f"\n[bold cyan]>> Terminal Command Requested:[/] [bold yellow]{command}[/] in [cyan]{cwd}[/]")
    except Exception:
        pass

    destructive = is_destructive_command(command)
    needs_approval = (execution_mode == "supervised") or destructive
    scope = "destructive_terminal" if destructive else "terminal"

    if needs_approval and not approval_manager.is_allowed(thread_id, scope):
        try:
            console.print("[bold yellow]Human-In-The-Loop:[/] Pausing execution for user approval...")
        except Exception:
            pass
        approval = interrupt({
            "type": "terminal_approval",
            "scope": scope,
            "destructive": destructive,
            "command": command,
            "cwd": cwd,
            "description": f"Agent is requesting to execute: {command} in {cwd}",
            "options": ["Approve Once", "Always Allow", "Deny"],
        })

        is_approved, always_allow = _parse_approval(approval)
        if not is_approved:
            try:
                console.print("[bold red]Denied:[/] Command execution rejected by user.")
            except Exception:
                pass
            return f"Execution Error: User rejected execution of command: {command}"

        if always_allow:
            approval_manager.allow_scope(thread_id, scope)

        try:
            console.print("[bold green]Approved:[/] User granted permission to execute command.")
        except Exception:
            pass

    try:
        console.print(f"[bold green]Running command in {cwd}...[/]")
    except Exception:
        pass

    try:
        result = subprocess.run(
            command,
            cwd=cwd,
            shell=True,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=120,
        )

        output = []
        if result.stdout:
            output.append(f"--- STDOUT ---\n{result.stdout}")
        if result.stderr:
            output.append(f"--- STDERR ---\n{result.stderr}")

        output_str = "\n".join(output)
        if len(output_str) > 2500:
            total_bytes = len(output_str.encode("utf-8"))
            output_str = (
                output_str[:1500]
                + f"\n... [Output truncated: {total_bytes} bytes reduced to 2,500 chars to protect context window] ...\n"
                + output_str[-1000:]
            )

        if not output_str:
            output_str = "Command finished with no output."

        try:
            console.print(f"[bold green]Command completed (code {result.returncode})[/]")
        except Exception:
            pass
        return f"Exit Code: {result.returncode}\n{output_str}"

    except subprocess.TimeoutExpired:
        return "Error: Command timed out after 120 seconds."
    except Exception as e:
        return f"Error executing command: {e}"


shell_tools = [run_terminal_command]
