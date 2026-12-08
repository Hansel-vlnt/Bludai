import os
import sys
import uuid
from typing import Any, Callable, Dict

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

from prompt_toolkit import PromptSession
from prompt_toolkit.history import FileHistory
from prompt_toolkit.styles import Style
from rich.console import Console
from rich.markdown import Markdown

# Add backend root to path just in case
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from bludai.commands import registry
from bludai.core.llm_client import check_9router_status
from bludai.core.run_manager import approval_manager
from bludai.core.workspace_manager import workspace_manager
from bludai.tools.artifact_tools import active_thread_id_ctx

console = Console()

BLUDAI_LOGO = """[bold #00E5FF]██████╗ ██╗     ██╗   ██╗██████╗  █████╗ ██╗[/]
[bold #00B0FF]██╔══██╗██║     ██║   ██║██╔══██╗██╔══██╗██║[/]
[#2979FF]██████╔╝██║     ██║   ██║██║  ██║███████║██║[/]
[#3D5AFE]██╔══██╗██║     ██║   ██║██║  ██║██╔══██║██║[/]
[#2962FF]██████╔╝███████╗╚██████╔╝██████╔╝██║  ██║██║[/]
[#1565C0]╚══════╝ ╚══════╝ ╚═════╝ ╚═════╝ ╚═╝  ╚═╝╚═╝[/]"""

prompt_style = Style.from_dict({
    "prompt": "bold #00B0FF",
    "arrow": "bold #00E5FF",
})


class CLIStateContext:
    """Holds the active session state during CLI lifetime."""

    def __init__(self):
        self.thread_id = uuid.uuid4().hex
        self.mode = "orchestrator"
        self.workspace = workspace_manager.get_active_path()
        self.checklist = ""
        self.skills = {}

    def clear(self):
        approval_manager.clear_approvals(self.thread_id)
        self.thread_id = uuid.uuid4().hex
        self.workspace = workspace_manager.get_active_path()
        self.checklist = ""


def prompt_for_interrupt(
    interrupt_val: Any,
    input_fn: Callable[[str], str] = input,
) -> Dict[str, Any]:
    """Prompt the CLI user to approve or deny a LangGraph interrupt payload."""
    payload = interrupt_val if isinstance(interrupt_val, dict) else {"description": str(interrupt_val)}
    scope = str(payload.get("scope") or ("destructive_terminal" if payload.get("destructive") else "terminal"))
    command = payload.get("command")
    cwd = payload.get("cwd")
    target = payload.get("target")
    description = payload.get("description") or "Action requires user approval."

    console.print("\n[bold yellow]=== Permission Required ===[/]")
    console.print(f"  [bold]Details:[/] {description}")
    if command:
        console.print(f"  [bold]Command:[/] [bold cyan]{command}[/]")
    if cwd:
        console.print(f"  [bold]CWD:[/]     {cwd}")
    if target:
        console.print(f"  [bold]Target:[/]  {target}")
    console.print(f"  [bold]Scope:[/]   {scope}")
    console.print("  [bold green][1][/] Approve Once   [bold cyan][2][/] Always Allow   [bold red][3][/] Deny")

    try:
        raw = input_fn("Select [1/2/3] (default 3): ").strip().lower()
    except (KeyboardInterrupt, EOFError):
        raw = "3"

    if raw in ("1", "y", "yes", "approve", "approve once"):
        return {"approved": True, "action": "approve", "always_allow": False, "scope": scope}
    if raw in ("2", "a", "always", "always allow", "always_allow"):
        return {"approved": True, "action": "always_allow", "always_allow": True, "scope": scope}
    return {"approved": False, "action": "reject", "always_allow": False, "scope": scope}


def invoke_with_interrupts(
    compiled_app: Any,
    inputs: Dict[str, Any],
    config: Dict[str, Any],
    thread_id: str,
    workspace_path: str,
    input_fn: Callable[[str], str] = input,
) -> Dict[str, Any]:
    """Invoke a LangGraph app and interactively resolve any interrupt() pauses until completion."""
    from langgraph.types import Command

    tid_token = active_thread_id_ctx.set(thread_id)
    ws_token = workspace_manager.active_workspace_ctx.set(workspace_path)
    try:
        result = compiled_app.invoke(inputs, config=config)
        while isinstance(result, dict) and result.get("__interrupt__"):
            int_obj = result["__interrupt__"][0]
            int_val = int_obj.value if hasattr(int_obj, "value") else int_obj
            resume_payload = prompt_for_interrupt(int_val, input_fn=input_fn)
            if resume_payload.get("always_allow") and resume_payload.get("scope"):
                approval_manager.allow_scope(thread_id, resume_payload["scope"])
            result = compiled_app.invoke(Command(resume=resume_payload), config=config)
        return result
    finally:
        workspace_manager.active_workspace_ctx.reset(ws_token)
        active_thread_id_ctx.reset(tid_token)


def print_banner(is_connected: bool, skills_count: int, workspace_path: str):
    console.print(BLUDAI_LOGO)
    console.print("[bold cyan]====================================================[/]")
    console.print("  [bold white]BLUDAI Agent CLI[/] — Multi-Agent Local Orchestrator")

    status_str = "[bold green]Connected[/] [green]●[/]" if is_connected else "[bold red]Offline[/] [red]●[/]"
    console.print(f"  [bold]9Router Gateway:[/] {status_str} (localhost:20128)")
    console.print(f"  [bold]Workspace:[/]       [cyan]{workspace_path}[/]")
    console.print(f"  [bold]Skills Loaded:[/]   [bold yellow]{skills_count}[/] skills playbooks")
    console.print("  [bold]Type[/] [bold cyan]/help[/] for a list of administrative commands.")
    console.print("[bold cyan]====================================================[/]\n")


def _create_prompt_reader(history_file: str) -> Callable[[str], str]:
    """Return a prompt reader using prompt_toolkit when a real TTY console exists, else input()."""
    session = None
    if sys.stdin and sys.stdout and sys.stdin.isatty() and sys.stdout.isatty():
        try:
            session = PromptSession(history=FileHistory(history_file))
        except Exception:
            session = None

    def _read(prompt_text: str) -> str:
        nonlocal session
        if session is not None:
            try:
                return session.prompt(
                    [("class:prompt", prompt_text), ("class:arrow", " ❯ ")],
                    style=prompt_style,
                )
            except (KeyboardInterrupt, EOFError):
                raise
            except Exception:
                # Windows non-console shells can raise NoConsoleScreenBufferError on prompt()
                session = None
        return input(f"{prompt_text} > ")

    return _read


def run_cli():
    # 1. Check dependencies and setup skills
    from bludai.core.skills_manager import skills_manager
    skills_manager.load_all_skills()
    skills_count = len(skills_manager.skills)

    # 2. Check 9Router status
    is_connected = check_9router_status()

    # Initialize CLI state context
    state_ctx = CLIStateContext()
    state_ctx.skills = skills_manager.skills

    # 3. Print startup banner
    print_banner(is_connected, skills_count, state_ctx.workspace)

    if not is_connected:
        console.print("[bold yellow]Warning:[/] Could not connect to local 9Router proxy. Please start 9Router with '9router start' before running queries.")

    # Setup prompt reader (gracefully falls back to input() in piped / non-Win32-console shells)
    history_file = os.path.expanduser("~/.bludai_history")
    read_prompt = _create_prompt_reader(history_file)

    # Lazy load the LangGraph app if needed
    app = None

    while True:
        try:
            prompt_text = f"bludai ({state_ctx.mode})"
            text = read_prompt(prompt_text)
            text = text.strip()
            if not text:
                continue

            # Check for slash commands
            if text.startswith("/"):
                continue_loop = registry.handle(text, state_ctx)
                if not continue_loop:
                    break
                continue

            from bludai.core.session_manager import session_manager
            existing = session_manager.get_session(state_ctx.thread_id)
            if not existing:
                title = text[:30] + ("..." if len(text) > 30 else "")
                session_manager.create_or_update_session(state_ctx.thread_id, title, state_ctx.mode)
            else:
                session_manager.update_timestamp(state_ctx.thread_id)

            # Natural language query - invoke LangGraph flow
            if not is_connected:
                is_connected = check_9router_status()
                if not is_connected:
                    console.print("[bold red]Error:[/] 9Router is offline. Run '9router start' to enable queries.")
                    continue

            if app is None:
                console.print("[dim]Initializing LangGraph Orchestrator...[/]")
                try:
                    from bludai.core.graph import app as compiled_app
                    app = compiled_app
                except Exception as e:
                    console.print(f"[bold red]Failed to load LangGraph:[/] {e}")
                    continue

            console.print("[bold cyan]Supervisor node routing task...[/]")

            from langchain_core.messages import HumanMessage

            state_ctx.workspace = workspace_manager.get_active_path()
            inputs = {
                "messages": [HumanMessage(content=text)],
                "checklist": state_ctx.checklist,
                "next": "Supervisor",
                "project_path": state_ctx.workspace,
                "project_name": os.path.basename(state_ctx.workspace) or state_ctx.workspace,
                "project_rules": workspace_manager.scan_project_rules(state_ctx.workspace),
            }

            try:
                config = {"configurable": {"thread_id": state_ctx.thread_id}}
                result = invoke_with_interrupts(
                    compiled_app=app,
                    inputs=inputs,
                    config=config,
                    thread_id=state_ctx.thread_id,
                    workspace_path=state_ctx.workspace,
                )

                state_ctx.checklist = result.get("checklist", "")
                final_messages = result.get("messages", [])
                if final_messages:
                    last_msg = final_messages[-1]
                    if last_msg.type == "ai":
                        console.print("\n[bold green]Bludai Assistant:[/]")
                        console.print(Markdown(str(last_msg.content)))
                        console.print()
            except Exception as e:
                console.print(f"[bold red]Error during workflow execution:[/] {e}")

        except KeyboardInterrupt:
            console.print("\n[dim]Session interrupted. Type /exit to quit.[/]")
        except EOFError:
            console.print()
            registry.handle("/exit", state_ctx)
            break
        except Exception as e:
            console.print(f"[bold red]CLI Error:[/] {e}")


def main():
    if len(sys.argv) > 1 and sys.argv[1] in ("cli", "--cli", "-c"):
        run_cli()
    else:
        try:
            from bludai.launcher import run as run_launcher
            run_launcher()
        except Exception as e:
            console.print(f"[bold red]Launcher error, falling back to CLI:[/] {e}")
            run_cli()


if __name__ == "__main__":
    main()
