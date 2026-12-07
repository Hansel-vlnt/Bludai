# Bludai AI Ecosystem

Hierarchical, parallel multi-agent workspace built on **LangGraph**, **FastAPI**, and **React + Vite**, connecting to LLMs via a local **9Router** gateway.

## Repository Structure

```text
Bludai/
├── backend/
│   ├── bludai/             # Core Python package (api, core, nodes, tools, cli, launcher)
│   ├── tests/              # Offline unit & integration test suites
│   ├── evals/              # Benchmark eval runner (run_research_evals.py) & legacy scripts
│   ├── pyproject.toml      # Package metadata and dependencies
│   ├── requirements.txt    # Pinned runtime requirements
│   └── start.bat           # Backend CLI quick-start script
├── web-ui/
│   ├── src/                # React + Vite application (components, utils)
│   ├── public/             # Static assets (favicon.svg)
│   └── tests/              # Parser unit tests & Playwright E2E suite
├── docs/
│   ├── adr/                # Architecture Decision Records (ADR-001)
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
node tests/thinkingParser.test.mjs
node tests/e2e_phase4.mjs
```

## CLI Slash Commands

Run inside `.\bludai.ps1 cli`:
- `/help` — Show available commands
- `/models [refresh | set <Role|default> <ModelName>]` — Inspect or assign models
- `/ask <Role> <Message>` — Query a role directly
- `/skills` / `/save_skill <name>` — Manage reusable skill playbooks
- `/index [path]` — Index codebase into ChromaDB
- `/history` / `/reset` — Resume or clear session state
- `/web` (`/ui`) / `/exit` (`/quit`) — Open Web UI or exit CLI
