from rich.console import Console

console = Console()

class CommandRegistry:
    def __init__(self):
        self.commands = {}
        
    def register(self, name, description):
        def decorator(func):
            self.commands[f"/{name}"] = {
                "func": func,
                "description": description
            }
            return func
        return decorator

    def handle(self, text, state_ctx):
        parts = text.strip().split(maxsplit=1)
        cmd = parts[0]
        args = parts[1] if len(parts) > 1 else ""
        
        if cmd in self.commands:
            return self.commands[cmd]["func"](args, state_ctx)
        else:
            console.print(f"[bold red]Error:[/] Unknown command '{cmd}'. Type [bold cyan]/help[/] for a list of commands.")
            return True

registry = CommandRegistry()

@registry.register("exit", "Cleanly exit the Bludai CLI.")
def cmd_exit(args, state_ctx):
    console.print("[bold yellow]Goodbye from Bludai Agent CLI![/]")
    return False  # Return False to terminate the chat loop

@registry.register("quit", "Cleanly exit the Bludai CLI (alias for /exit).")
def cmd_quit(args, state_ctx):
    return cmd_exit(args, state_ctx)

@registry.register("help", "Show this help menu.")
def cmd_help(args, state_ctx):
    console.print("\n[bold cyan]=== Bludai Agent CLI Help ===[/]")
    for cmd, info in registry.commands.items():
        console.print(f"  [bold green]{cmd:<15}[/] {info['description']}")
    console.print()
    return True

@registry.register("web", "Launch the Web UI (browser) and background API server.")
def cmd_web(args, state_ctx):
    import os, subprocess, webbrowser
    root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    backend_dir = os.path.join(root_dir, "backend")
    web_ui_dir = os.path.join(root_dir, "web-ui")
    python_exe = os.path.join(backend_dir, ".venv", "Scripts", "python.exe") if os.name == "nt" else os.path.join(backend_dir, ".venv", "bin", "python")
    npm_cmd = "npm.cmd" if os.name == "nt" else "npm"
    create_no_window = 0x08000000 if os.name == "nt" else 0

    console.print("\n[bold green]Starting Backend API in background...[/]")
    subprocess.Popen(
        [python_exe, "-m", "uvicorn", "bludai.api.server:app", "--reload"],
        cwd=backend_dir,
        creationflags=create_no_window
    )
    
    console.print("[bold green]Starting Web UI in background...[/]")
    subprocess.Popen(
        [npm_cmd, "run", "dev"],
        cwd=web_ui_dir,
        creationflags=create_no_window,
        shell=True
    )
    
    console.print("[bold cyan]Opening http://localhost:5173 in your browser...[/]\n")
    webbrowser.open("http://localhost:5173")
    return True

@registry.register("ui", "Alias for /web.")
def cmd_ui(args, state_ctx):
    return cmd_web(args, state_ctx)

@registry.register("reset", "Reset the conversation state and start a new session.")
def cmd_reset(args, state_ctx):
    state_ctx.clear()
    console.print("[bold green]Success:[/] Conversation state has been reset.")
    return True

@registry.register("skills", "List all currently loaded/available skills.")
def cmd_skills(args, state_ctx):
    try:
        from bludai.core.skills_manager import skills_manager
        loaded = skills_manager.list_skills()
        if not loaded:
            console.print("[yellow]No skills loaded. Add skill playbooks to the skills/ directory.[/]")
        else:
            console.print("\n[bold cyan]=== Loaded Skills ===[/]")
            for name, desc in loaded.items():
                console.print(f"  [bold yellow]{name:<15}[/] {desc}")
            console.print()
    except Exception as e:
        console.print(f"[bold red]Error listing skills:[/] {e}")
    return True

@registry.register("save_skill", "Save the current conversation history as a new skill: /save_skill <name>")
def cmd_save_skill(args, state_ctx):
    name = args.strip()
    if not name:
        console.print("[bold red]Error:[/] Please specify a name for the skill, e.g. [bold cyan]/save_skill my_cool_skill[/]")
        return True
    
    # Trigger the extractor logic
    try:
        from bludai.nodes.extractor import extract_and_save_skill
        success, message = extract_and_save_skill(name, state_ctx)
        if success:
            console.print(f"[bold green]Success:[/] {message}")
        else:
            console.print(f"[bold red]Error saving skill:[/] {message}")
    except Exception as e:
        console.print(f"[bold red]Exception saving skill:[/] {e}")
    return True

@registry.register("models", "List or set connected models. Usage: /models [refresh | set <Agent|default> <ModelName>]")
def cmd_models(args, state_ctx):
    from bludai.core.models_manager import models_manager
    from bludai.core.settings_manager import settings_manager
    from bludai.engine.loader import get_agent_loader

    parts = args.strip().split()
    if not parts or parts[0] == "refresh":
        force = (len(parts) > 0 and parts[0] == "refresh")
        console.print("\n[bold cyan]=== Connected Models (from 9Router) ===[/]")
        available = models_manager.get_available_models(force_refresh=force)
        default_model = models_manager.get_best_default_model()
        subagent_default = (settings_manager.get_settings().get("subagent_model") or "").strip()
        if available:
            for m in available:
                is_active = (m == default_model)
                suffix = " [bold green](Active Default)[/]" if is_active else ""
                console.print(f"  - [green]{m}[/]{suffix}")
        else:
            console.print("  [yellow]No models found or 9Router not reachable.[/]")

        console.print("\n[bold cyan]=== Configured Agents & Model Assignments ===[/]")
        bundles = get_agent_loader().list_bundles(enabled_only=False)
        for bundle in bundles:
            cfg = bundle.config
            inherited = subagent_default if (cfg.execution_mode != "supervisor" and subagent_default) else default_model
            assigned = cfg.llm.model if cfg.llm.model else f"[dim]{inherited}[/]"
            status_tag = "" if cfg.enabled else " [red](disabled)[/]"
            console.print(f"  [bold yellow]{cfg.name:<20}[/] [dim]({cfg.id}, {cfg.execution_mode})[/] {assigned}{status_tag}")
        console.print()
        return True

    if parts[0] == "set" and len(parts) >= 3:
        target = parts[1]
        model_name = parts[2]

        if target.lower() == "default":
            settings_manager.update_settings({"default_model": model_name})
            console.print(f"[bold green]Success:[/] Default model updated to '{model_name}'.")
        else:
            models_manager.set_model_for_role(target, model_name)
            console.print(f"[bold green]Success:[/] Assigned '{model_name}' to agent '{target}'.")
        return True

    console.print("[bold red]Usage:[/] /models [refresh | set <Agent|default> <ModelName>]")
    return True

@registry.register("ask", "Ask a configured agent directly (bypasses orchestration). Usage: /ask <Agent> <Message>")
def cmd_ask(args, state_ctx):
    parts = args.strip().split(maxsplit=1)
    if len(parts) < 2:
        console.print("[bold red]Usage:[/] /ask <Agent> <Message>")
        return True

    role = parts[0]
    question = parts[1]

    from langchain_core.messages import HumanMessage, SystemMessage
    from bludai.core.llm_client import get_llm_client
    from bludai.engine.loader import get_agent_loader
    from bludai.engine.runtime import resolve_agent_model

    loader = get_agent_loader()
    bundle = loader.resolve(role, enabled_only=False)

    display_name = bundle.config.name if bundle is not None else role
    console.print(f"[dim]Calling {display_name}...[/]")
    try:
        if bundle is not None:
            model_id = resolve_agent_model(bundle.config)
            llm = get_llm_client(
                role=bundle.config.name,
                model_id=model_id,
                temperature=bundle.config.llm.temperature,
                reasoning_effort=bundle.config.llm.reasoning_effort,
            )
            rendered_prompt = bundle.render_prompt(
                {
                    "agent_name": bundle.config.name,
                    "agent_id": bundle.config.id,
                    "allowed_tools": ", ".join(bundle.config.capabilities.allowed_tools) or "none",
                    "allowed_subagents": ", ".join(bundle.config.capabilities.allowed_subagents) or "none",
                }
            ).strip()
            msgs = ([SystemMessage(content=rendered_prompt)] if rendered_prompt else []) + [
                HumanMessage(content=question)
            ]
        else:
            available = ", ".join(b.config.name for b in loader.list_bundles(enabled_only=False))
            console.print(f"[yellow]Note:[/] Agent '{role}' not found in agents/ (available: {available}). Using default model.")
            llm = get_llm_client(role=role)
            msgs = [HumanMessage(content=question)]

        response = llm.invoke(msgs)
        console.print(f"\n[bold magenta][{display_name}]:[/] {response.content}\n")
    except Exception as e:
        console.print(f"[bold red]Error communicating with {display_name}:[/] {e}")

    return True

@registry.register("mode", "View the active platform operation mode.")
def cmd_mode(args, state_ctx):
    console.print("[bold cyan]Platform Mode:[/] Multi-Agent Workplace (All queries are orchestrated via the Supervisor and active Workplace Specialists).")
    return True

@registry.register("history", "View and switch between past chat sessions.")
def cmd_history(args, state_ctx):
    from bludai.core.session_manager import session_manager
    sessions = session_manager.get_sessions(limit=15)
    
    if not sessions:
        console.print("[yellow]No chat history found.[/]")
        return True
        
    from prompt_toolkit.shortcuts import radiolist_dialog
    
    choices = []
    for s in sessions:
        time_str = s['updated_at'][:16].replace("T", " ")
        label = f"[{time_str}] {s['title']} ({s['mode']})"
        choices.append((s['thread_id'], label))
        
    result = radiolist_dialog(
        title="Chat History",
        text="Select a past session to resume (Up/Down arrows, Enter to select):",
        values=choices
    ).run()
    
    if result:
        # User selected a session
        state_ctx.thread_id = result
        session = session_manager.get_session(result)
        if session:
            state_ctx.mode = session['mode']
            console.print(f"[bold green]Restored Session:[/] {session['title']} (Mode: {session['mode']})")
    
    return True

@registry.register("index", "Index project codebase into ChromaDB vector store for semantic code search.")
def cmd_index(args, state_ctx):
    from bludai.core.vector_store import vector_store
    target_path = args.strip() or None
    console.print("[bold cyan]Scanning and generating vector embeddings with ChromaDB...[/]")
    res = vector_store.index_codebase(target_path)
    console.print(f"[bold green]Vector Indexing Complete:[/] Indexed [bold]{res.get('files', 0)}[/] files into [bold]{res.get('chunks', 0)}[/] semantic vector chunks.")
    return True
