# Bludai AI Ecosystem

Config-driven hierarchical multi-agent workspace built on **LangGraph**, **FastAPI**, and **React + Vite**, connecting to LLMs via a local **9Router** gateway.

## Architecture Overview

Agents are defined as hybrid Git- and UI-managed bundles under `agents/<id>/`:

- **`agents/<id>/config.json`** — Strict Pydantic v2 schema (`AgentConfig`) controlling `execution_mode` (`supervisor` | `worker` | `post_processor`), `llm` (`model`, nullable `temperature`, nullable `reasoning_effort`, `fallback_model`), `planning_policy` (`require_plan_first`: `always` | `adaptive` | `never`, `require_human_approval`, `max_plan_steps`), `guardrails` (`max_steps`, `max_retries_per_task`, `timeout_seconds`, `allow_direct_execution`, `max_delegation_depth`), `capabilities` (`allowed_tools`, `allowed_subagents`), and `context_policy` (`pass_full_history`, `offload_raw_outputs_to_artifacts`, `offload_threshold_chars`).
- **`agents/<id>/prompt.md`** — Markdown system prompt rendered through single-pass safe `{{placeholder}}` interpolation (validated outside code fences/spans).
- **Dynamic Handoffs & Multi-Tier Recursion** — Supervisors automatically receive synthesized `delegate_to_<id>` tools for each entry in `capabilities.allowed_subagents`. Multiple same-turn handoffs fan out concurrently via LangGraph `Send()`, and sub-supervisors recurse through the unified `AgentRuntime` up to `max_delegation_depth`.
- **Fail-Fast Guardrails & Atomic Saves** — Startup loading and `POST /api/agents/validate` enforce tool membership, supervisor execution-tool privilege boundaries, safe prompt placeholders, and 3-color DFS DAG cycle detection (`A -> B -> A` rejected) before staging atomic disk swaps.
- **Nullable Temperature by Default** — All built-in bundles keep `llm.temperature: null` and `llm.reasoning_effort: null` so 9Router reasoning and effort models use upstream defaults without HTTP 400 errors.

## Repository Structure

```text
Bludai/
├── agents/                 # Hybrid config.json + prompt.md agent bundles (Git + UI managed)
│   ├── lead_orchestrator/  # Root supervisor (LeadAgent)
│   ├── researcher/         # Web search & page fetch specialist
│   ├── codebase_explorer/  # Read-only codebase analysis specialist
│   ├── coder/              # Implementation & terminal verification specialist
│   ├── code_reviewer/      # Security & quality review specialist
│   └── citation_verifier/  # Fail-open citation grounding post-processor (Verifier)
├── backend/
│   ├── bludai/
│   │   ├── api/            # FastAPI server (server.py) & hybrid agent CRUD/validate router (agents_router.py)
│   │   ├── core/           # LangGraph StateGraph (graph.py), state, memory, llm_client, managers, security
│   │   ├── engine/         # Unified AgentRuntime, AgentLoader, guardrails, context_manager, legacy migrator
│   │   ├── schemas/        # Pydantic v2 AgentConfig & ExecutionPlan/TaskPayload/TaskResult contracts
│   │   ├── tools/          # Static ToolRegistry (with privilege metadata), handoff_factory, file/shell/web/artifact tools
│   │   ├── nodes/          # Skill extraction utility (extractor.py)
│   │   ├── cli.py          # Interactive terminal CLI
│   │   └── commands.py     # Dynamic /models, /ask, /skills, /index, /history, /reset commands
│   ├── tests/              # Offline unit & integration test suites (schemas, loader, runtime, graph, server, security)
│   ├── evals/              # Benchmark eval runner (run_research_evals.py) & legacy scripts
│   ├── pyproject.toml      # Package metadata and dependencies
│   ├── requirements.txt    # Pinned runtime requirements
│   └── start.bat           # Backend CLI quick-start script
├── web-ui/
│   ├── src/                # React + Vite application (hybrid AgentWorkplaceModal, hierarchical AgentWorkplaceGraph, SettingsModal)
│   ├── public/             # Static assets (favicon.svg)
│   └── tests/              # Parser unit tests & Playwright E2E suite (e2e_phase4.mjs)
├── docs/
│   ├── adr/                # Architecture Decision Records (ADR-001)
│   ├── agent-engine/       # Refactor plan, chronological update log, and test results
│   └── testing/            # End-to-end testing scenario playbook (TESTING_SCENARIOS.md)
├── skills/                 # Custom SKILL.md agent playbooks
├── bludai.bat              # Windows Command Prompt launcher
├── bludai.ps1              # PowerShell launcher
└── README.md
```

*Local/untracked workspace folders (ignored by Git):*
- `docs/notes/`, `docs/references/`, `docs/screenshots/` — working notes, external references, and UI captures
- `examples/` — generated demo sites and scratch outputs
- `9router/` — local 9Router repository clone (if present)
- `graphify-out/` — local AST knowledge graph output

## Running Bludai

1. **Start 9Router** on port `20128`:
   ```bash
   9router start
   ```
2. **Launch Web UI & API** (or interactive launcher):
   ```powershell
   .\bludai.ps1 start
   ```
   Or launch the Terminal CLI directly:
   ```powershell
   .\bludai.ps1 cli
   ```

## Testing & Verification

### Backend (`backend/`)
```powershell
python -m unittest discover -s tests -v
python evals/run_research_evals.py --dry-run
```

### Frontend (`web-ui/`)
```powershell
npm run lint
npm run build
node --test tests/thinkingParser.test.mjs
node tests/e2e_phase4.mjs
```

## CLI Slash Commands

Run inside `.\bludai.ps1 cli`:
- `/help` — Show available commands
- `/models [refresh | set <Agent|default> <ModelName>]` — Inspect or assign models across configured `agents/` bundles
- `/ask <Agent> <Message>` — Query any configured agent directly using its `prompt.md` and `config.json`
- `/skills` / `/save_skill <name>` — Manage reusable skill playbooks
- `/index [path]` — Index codebase into ChromaDB
- `/history` / `/reset` — Resume or clear session state
- `/web` (`/ui`) / `/exit` (`/quit`) — Open Web UI or exit CLI
