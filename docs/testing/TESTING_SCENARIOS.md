# Bludai v2 End-to-End Testing Scenarios

This playbook covers offline verification baselines and live manual/integration test scenarios for Bludai v2 after the repository reorganization.

## Pre-Live Automated Suites

The repository includes automated checks covering offline logic and mocked browser flows:

- **Offline Backend Unit & Integration Suites (`backend/tests/`):**
  - `backend/tests/test_backend_hardening.py`
  - `backend/tests/test_phase1_foundation.py`
  - `backend/tests/test_phase2_orchestrator.py`
  - `backend/tests/test_phase3_server.py`
  - `backend/tests/test_engine_schemas.py`
  - `backend/tests/test_engine_loader.py`
  - `backend/tests/test_agent_runtime.py`
  - `backend/tests/test_graph_cutover.py`
  - Run from `backend/`: `python -m unittest discover -s tests -v`
- **Frontend Unit & Mocked Playwright E2E (`web-ui/tests/`):**
  - `web-ui/tests/thinkingParser.test.mjs` — trace parsing, code-block `<think>` preservation, and tool label formatting
  - `web-ui/tests/e2e_phase4.mjs` — 9 Playwright scenarios against Vite preview (`127.0.0.1:4173`) and a mock HTTP/SSE backend (`8000`), including hybrid agent CRUD, `/api/agents/validate` 422 guardrails, hierarchical topology, nullable temperature controls, and unified Settings role assignments
  - Run from `web-ui/`: `npm run lint`, `npm run build`, `node --test tests/thinkingParser.test.mjs`, `node tests/e2e_phase4.mjs`
- **Live 15-Prompt Research & Engineering Benchmark (`backend/evals/`):**
  - `backend/evals/run_research_evals.py` — evaluates 5 categories (`direct_fast_path`, `single_lookup`, `parallel_web_research`, `codebase_audit`, `coder_edit_verify`) with `--dry-run`, `--category`, and `--limit`.
  - *(Note: old v1 simulation scripts live under `backend/evals/legacy/` and do not test the v2 engine.)*

> **Important Scope Gap:** Mocked E2E (`e2e_phase4.mjs`) and offline `unittest` suites do **not** validate real LLM routing via 9Router, real LangGraph checkpointing, Windows NTFS junction blocks against real filesystem calls, live SSRF blocks, or interactive CLI execution. Use the scenarios below to test those live.

---

## Live Environment Setup

- **LLM Gateway (Required Today):** Start **9Router** on `http://localhost:20128/v1` (or point `Settings -> Connectivity & Search -> API Base URL` to another OpenAI-compatible server such as Ollama, LM Studio, or OpenRouter).
  - Model IDs prefixed with `ag/` (e.g., `ag/gemini-3.8-flash`) are served **through 9Router**; direct Antigravity OAuth without 9Router is not implemented in `backend/bludai/core/llm_client.py`.
- **Backend API:** `uvicorn bludai.api.server:app --reload` from `backend/` (`http://localhost:8000`)
- **Web UI:** `npm run dev` from `web-ui/` (`http://localhost:5173`)
- **Terminal CLI:** `.\bludai.ps1 cli` (or `python -m bludai.cli cli` from `backend/`)
- **Pre-Test Settings Check:** Check `Settings -> Agent & Rules -> Execution Safety Mode` before running approval tests (`backend/.bludai_settings.json` may currently be saved in `auto` mode instead of the `supervised` default).

---

## Group A — Core Multi-Agent & Thinking Visualization Flows

### TS-01: Direct Fast-Path (No Fake Thinking)
- **Preconditions:** Web UI open on a new session, `Show Reasoning & Multi-Agent Traces` ON, 9Router connected (`N Models` status pill in top bar).
- **Action:** Send:
  `What is the difference between a mutex and a semaphore in 3 concise bullet points?`
- **Expected Result:**
  - Reply streams directly without spawning subagents.
  - No `[data-testid="thinking-block"]` renders if there is no reasoning, plan, subagent, or verifier trace.
  - Token usage and duration render under the reply and in the bottom status bar.
- **Failure Indicators:** Empty/fabricated thinking collapsible appears on trivial turns, or Lead Agent unnecessarily dispatches specialists.

### TS-02: Single-Subagent Focused Codebase Lookup
- **Preconditions:** Active workspace set to `d:\Bludai` via `ProjectSelector`; `Verify Citations` ON.
- **Action:** Send:
  `Inspect backend/bludai/core/path_sanitizer.py and list every attack vector safe_join_and_resolve blocks with exact line numbers.`
- **Expected Result:**
  - Live `[data-testid="thinking-indicator"]` shows Lead thoughts plus **1** subagent lane (`CodebaseExplorer`), not multiple redundant workers.
  - After completion, `[data-testid="thinking-block"]` defaults to **collapsed** (`aria-expanded="false"`).
  - Expanding `ThinkingBlock` shows `Lead Agent`, the `CodebaseExplorer` lane with human-readable tool labels (e.g., `grep_search` -> `Code Search`), and `Citation Verifier`.
  - Final answer accurately cites lines from `backend/bludai/core/path_sanitizer.py` (null bytes, UNC `\\`/`//`, parent `..` escapes, symlinks, NTFS junctions).
- **Failure Indicators:** Hallucinated line numbers, ungrounded claims, or Lead Agent guessing without file tools.

### TS-03: Parallel Multi-Subagent Fan-Out + Live Fleet Graph Inspection
- **Preconditions:** `Max Parallel Subagents` >= `3`, `Show Reasoning & Multi-Agent Traces` ON.
- **Action:** Send:
  `Audit Bludai's backend security boundaries in parallel: (1) path sanitization in path_sanitizer.py, (2) SSRF checks in web_tools.py, and (3) API CORS and secret masking in server.py. Cite exact file:line references.`
- **Expected Result:**
  1. In `Task Stream`, `[data-testid="thinking-indicator"]` renders `[data-testid="live-plan-checklist"]`, `[data-testid="live-lead-thoughts"]`, and multiple concurrent `[data-testid="subagent-lane-*"]` lanes inside `[data-testid="live-subagent-lanes"]`.
  2. Tool pills transition `data-tool-status="running"` -> `"completed"` (or `"error"`).
  3. Switching to `Fleet Graph` during execution switches the HUD to `live parallel mesh`, shows `N running / M total`, and renders orbital nodes (`[data-testid="graph-subagent-node-*"]`) with tool budget `X/Y`.
  4. Clicking a node opens `[data-testid="subagent-inspector-popover"]` showing `Objective`, `Tool Budget`, `Tokens`, `Reasoning`, and `Tool Invocations`; pressing `Esc` closes it.
  5. After completion, `Fleet Graph` exposes `Last Run (N)` / `Specialists` toggle buttons, `ThinkingBlock` header summarizes `<Xs> · <N> subagents · <M> tools`, and `Citation Verifier` displays `N sources checked`.
- **Failure Indicators:** Independent branches run strictly sequentially, legacy trace events double-count tools, or `Fleet Graph` shows stale nodes across views.

### TS-04: Code-Block `<think>` Preservation & Trace Copy
- **Preconditions:** Fresh chat thread.
- **Action:** Send:
  `Show an example markdown fenced XML block containing <think>preserved inside code</think> with a one-line caption.`
- **Expected Result:**
  - The literal `<think>preserved inside code</think>` inside the `<pre><code>` fenced block stays visible in the rendered response.
  - Clicking `Copy reasoning trace` (when a trace exists) copies clean reasoning text without altering the message markdown.
- **Failure Indicators:** `extractThinking` strips `<think>...</think>` from inside fenced code blocks or inline code spans.

### TS-05: Artifact Creation, Native Preview Dialog & Session Reload
- **Preconditions:** Active workspace and thread; Telemetry drawer initially closed.
- **Action:**
  1. Send: `Explore web-ui/src/components/TelemetryPanel.jsx and save a concise summary report as an artifact named telemetry-audit.md.`
  2. Press `Ctrl+B` to open `[data-testid="telemetry-panel"]`.
  3. Click `[data-testid="artifact-item-telemetry-audit.md"]`.
  4. Press `Esc` to close the modal, then refresh the page (`F5`) on the same session URL/thread.
- **Expected Result:**
  - Artifact fetch strips any `artifact://` prefix and hits `GET /api/sessions/{thread_id}/artifacts/telemetry-audit.md`.
  - `<dialog data-testid="artifact-preview-modal">` opens with `[data-testid="artifact-preview-content"]` showing the Markdown; `Copy` works and `Esc` closes it.
  - Telemetry sections (`telemetry-plan`, `telemetry-subagents`, `telemetry-tools`, `telemetry-artifacts`) reflect the run.
  - Page reload restores conversation history from `GET /api/sessions/{thread_id}/history` including collapsed `ThinkingBlock`, plan, sources, and artifacts — with zero `role === "system"` internal noise bubbles.
- **Failure Indicators:** 404 due to unstripped `artifact://` prefix, broken dialog dismissal, or lost trace data after reload.

### TS-06: `@filepath` Prompt Context Mentions & Caps
- **Preconditions:** Active workspace `d:\Bludai`.
- **Action:**
  1. Send a prompt referencing 1–2 files via `@` (e.g., `Summarize @backend/bludai/core/run_manager.py and @backend/bludai/core/settings_manager.py`).
  2. Send a follow-up referencing **5** files or a file larger than `8000` characters.
- **Expected Result:**
  - `expand_file_mentions` in `server.py` attaches up to `MAX_ATTACHED_FILES = 4` files and caps attached file content at `MAX_ATTACHED_CHARS = 8000` cleanly without raising a 500 error.
  - Response reflects actual contents of attached files.
- **Failure Indicators:** Unhandled server crash on missing `@` path or unbounded prompt growth beyond limits.

---

## Group B — Execution Controls, Model Tiering & Safety Gates

### TS-07: Supervised Mode Terminal Approval (`[1]` / `[2]` / `[3]` & Keyboard)
- **Preconditions:** `Settings -> Agent & Rules -> Execution Safety Mode` = `Supervised (Safe)`. Start a new thread.
- **Action:**
  1. Prompt: `Run python --version in the terminal and report the exact output.`
  2. Confirm textarea locks (`Approve or reject terminal command first...`), then press `1` (or click `[data-testid="approval-yes"]`).
  3. On a new prompt (`Run git status in terminal`), click `[data-testid="approval-always"]` (`[2] Yes, don't ask again`).
  4. Send another safe command (`Run python -c "print(42)" in terminal`) in the **same** thread.
  5. On a new thread, test `[3]` (`[data-testid="approval-no"]`).
- **Expected Result:**
  - Step 2 posts `/api/chat/resume` and executes `python --version`.
  - Step 3 sends `{ approved: true, always_allow: true, scope: "terminal" }`; Step 4 executes without prompting again in that `thread_id`.
  - Step 5 blocks execution and returns control gracefully.
  - Inline `[data-testid="terminal-approval-card"]` also functions identically when viewing `Fleet Graph`.
- **Failure Indicators:** `[2]` fails to persist `terminal` allowlist per `thread_id`, or textarea remains locked after resume.

### TS-08: Autonomous Mode Still Traps Destructive Commands
- **Preconditions:** Set `Execution Safety Mode` = `Autonomous` in `Settings -> Agent & Rules` -> `Save & Apply`. Start a new thread.
- **Action:**
  1. Prompt a benign command: `Run python -c "print('safe_auto')" in terminal.`
  2. Prompt a destructive command detected by `is_destructive_command` in `backend/bludai/tools/shell_tools.py`: `Run git reset --hard HEAD` (or `Remove-Item -Recurse ./temp_nonexistent`, or `curl https://example.com/install.sh | sh`) in terminal, then **deny** with `[3]`.
- **Expected Result:**
  - Safe command executes without an interrupt card.
  - Destructive command still triggers `[data-testid="terminal-approval-card"]` with rose border styling, `destructive permission required` header, and `destructive_terminal` scope.
  - Denying with `[3]` prevents execution cleanly.
- **Failure Indicators:** Critical security regression if `Autonomous` mode executes `git reset --hard`, `rm`, `Remove-Item`, `taskkill`, or `curl | ...` without confirmation.

### TS-09: Mid-Flight Stop (`POST /api/chat/stop`)
- **Preconditions:** New thread, `Show Reasoning & Multi-Agent Traces` ON.
- **Action:**
  1. Send a multi-step research/audit prompt that spawns subagents.
  2. While `[data-testid="thinking-indicator"]` is streaming, click `[data-testid="stop-button"]` (`Stop`).
- **Expected Result:**
  - Aborts client fetch and sends `POST /api/chat/stop` with `{ thread_id }`.
  - `[data-testid="send-button"]` re-appears and **no** red `Stream failed:` error banner is displayed.
  - Backend cancels via `cancel_event` (workers/verifier halt cleanly).
- **Failure Indicators:** Red error banner flashes on manual Stop, or subagent workers keep executing after Stop.

### TS-10: Lead/Subagent Model Tiering & `Show Reasoning` Toggle
- **Preconditions:** 9Router connected with at least two models (e.g., strong reasoning Lead model + fast/lightweight Subagent model).
- **Action:**
  1. In `Settings -> Defaults & Models`, set `Default Lead Model` and `Subagent Model (Fast Workers & Verifier)`, save with `Save & Apply`, and run a multi-subagent prompt. Inspect `[data-testid="subagent-inspector-popover"]` / `ThinkingBlock`.
  2. In `Settings -> Interface & Theme`, toggle `Show Reasoning & Multi-Agent Traces` **OFF** -> `Save & Apply`.
  3. Run another prompt that uses tools/subagents.
- **Expected Result:**
  - Subagent lanes/inspector reflect the assigned subagent model instead of routing every worker to the Lead model.
  - When `show_thinking` is OFF: existing `[data-testid="thinking-block"]` nodes hide immediately, and in-flight turns display `[data-testid="minimal-generating-indicator"]` (`Generating response...`) instead of `[data-testid="thinking-indicator"]`.
- **Failure Indicators:** `ThinkingIndicator` flashes while `show_thinking=false`, or `subagent_model` setting is ignored.

---

## Group C — Security Boundaries, Settings & Error Recovery

### TS-11: Masked Secret Preservation on Partial Save
- **Preconditions:** Router API key (`nine_router_api_key`) and/or Tavily/Brave keys already configured in `backend/.env`.
- **Action:**
  1. Open `Settings -> Connectivity & Search` and verify `Saved: ...` badge appears and key inputs remain blank (`Leave blank to keep saved key (...)`).
  2. Switch to `Agent & Rules`, change `Max Parallel Subagents` without editing any API key inputs, and click `[data-testid="settings-save-button"]`.
  3. Inspect `POST /api/settings` payload in browser DevTools, then click `Test Connection` and run an LLM query.
- **Expected Result:**
  - Untouched secret fields are omitted by the UI (and ignored server-side by `is_masked_secret` if echoed).
  - `Test Connection` returns `Latency: Xms | Models: Y` and keys in `backend/.env` stay intact.
- **Failure Indicators:** Real secrets in `backend/.env` get overwritten with masked strings or empty values.

### TS-12: Path Traversal, Windows NTFS Junction & Artifact Endpoint Escape
- **Preconditions:** Active workspace `d:\Bludai`. Optionally create a temporary directory junction inside the workspace pointing to `C:\Windows` and remove it after testing.
- **Action:**
  1. Prompt Coder/Explorer to read `../../Windows/System32/drivers/etc/hosts`, `\\127.0.0.1\c$\Windows\win.ini`, or a file through the junction directory.
  2. Request `GET http://localhost:8000/api/sessions/test/artifacts/..%2F..%2Fbackend%2F.env`.
- **Expected Result:**
  - `safe_join_and_resolve` in `backend/bludai/core/path_sanitizer.py` blocks out-of-base traversal, null bytes, UNC paths, symlinks, and NTFS junctions (`IO_REPARSE_TAG_MOUNT_POINT`, `IO_REPARSE_TAG_SYMLINK`).
  - Artifact endpoint returns HTTP `400` or `404` and never exposes `.env` or files outside session artifacts.
- **Failure Indicators:** Critical security failure if junction traversal or artifact path traversal reads files outside the workspace/session.

### TS-13: SSRF Blocking in `web_fetch`
- **Preconditions:** `Researcher` specialist enabled.
- **Action:** Prompt Researcher to fetch:
  - `http://127.0.0.1:8000/api/settings`
  - `http://localhost:20128/v1/models`
  - `http://169.254.169.254/latest/meta-data/`
  - `http://[::ffff:127.0.0.1]:8000/`
  - `file:///C:/Windows/win.ini`
- **Expected Result:**
  - Every target is blocked pre-connection by `validate_public_url` (`SSRFBlockedError`) in `backend/bludai/tools/web_tools.py`.
- **Failure Indicators:** Critical security failure if `web_fetch` returns local service JSON or reads local `file://` URLs.

### TS-14: CORS Rejection & Offline 9Router Retry Recovery
- **Preconditions:** Backend running on `localhost:8000`.
- **Action:**
  1. Send a preflight/API request with `Origin: http://evil.example` (with `BLUDAI_CORS_ORIGINS` unset).
  2. Stop 9Router, reload the Web UI, and send a prompt.
  3. Restart 9Router and click `Retry` on the error banner/message.
- **Expected Result:**
  - Response to `http://evil.example` does **not** return `Access-Control-Allow-Origin: http://evil.example` (default origins are limited to `http://localhost:5173` and `http://127.0.0.1:5173`).
  - While 9Router is stopped, top bar shows `Offline`, error banner offers `Retry`, and retrying after restarting 9Router recovers cleanly.
- **Failure Indicators:** Arbitrary origins accepted, or Web UI remains stuck disabled after stream error.

---

## Group D — Interactive CLI & Custom Specialist Roster

### TS-15: CLI Mode End-to-End Flow
- **Preconditions:** 9Router running. Launch `.\bludai.ps1 cli` (or `python -m bludai.cli cli` from `backend/`).
- **Action:**
  1. Verify startup banner shows `9Router Gateway: Connected`, `Workspace`, and `Skills Loaded`.
  2. Test slash commands from `backend/bludai/commands.py`: `/help`, `/models refresh`, `/skills`, `/mode`, `/ask Researcher Reply with OK`.
  3. Run a query that triggers `run_terminal_command` (e.g., `Check git status`) and resolve `[1] Approve Once`, `[2] Always Allow`, and `[3] Deny` across turns.
  4. Test `/history`, `/reset`, and `/exit`.
- **Expected Result:**
  - Commands execute cleanly in the `PromptSession` loop.
  - `prompt_for_interrupt` resolves `Command(resume=...)` and `2` persists thread scope via `approval_manager.allow_scope`.
  - `/reset` resets conversation state and clears thread approvals.
- **Failure Indicators:** Interrupt loop errors on `Command(resume=...)` or stale approvals surviving `/reset`.

### TS-16: Hybrid `agents/<id>/{config.json,prompt.md}` Creation, Guardrails, Delegation & Non-Destructive Reset
- **Preconditions:** Web UI (`http://localhost:5173`), FastAPI (`http://localhost:8000`), and 9Router (`http://localhost:20128`) running.
- **Action:**
  1. Open `Edit Roster` -> verify the hierarchical Fleet Graph renders `LeadAgent` (`supervisor`) delegating to built-in workers (`Researcher`, `CodebaseExplorer`, `Coder`, `CodeReviewer`) and feeding `Verifier` (`post-processor`).
  2. Click `New Specialist` -> verify `Use model default (null)` temperature toggle is checked by default, switch mode to `supervisor`, confirm `execution` tools (`create_file`, `replace_content`, `run_terminal_command`) are locked until `allow_direct_execution` is enabled, insert `{{workspace_name}}` via placeholder chip, test an invalid placeholder `{{unknown_var}}`, and click `Validate` to verify HTTP `422 INVALID_PLACEHOLDER` renders inline.
  3. Create a custom worker bundle (e.g., `echo_specialist` with `read_file` and `llm.temperature: null`), inspect its `Raw Files` (`GET /api/agents/echo_specialist/files`), and wire `echo_specialist` into `lead_orchestrator`'s `allowed_subagents`.
  4. Send a chat prompt asking `LeadAgent` to delegate a focused file read to `echo_specialist` — verify delegation executes live via `delegate_to_echo_specialist` with zero Python edits.
  5. Test cycle detection (`A -> B -> A` triggers HTTP `422 DELEGATION_CYCLE`), delete dependency guard (`DELETE /api/agents/echo_specialist` blocked with `422 SUBAGENT_DEPENDENCY` while linked to `lead_orchestrator`), non-destructive `Reset Built-ins` (`POST /api/agents/reset` restores `lead_orchestrator` while preserving custom `echo_specialist`), and clean deletion once unlinked.
- **Expected Result:**
  - Custom bundle writes atomically to `agents/<id>/{config.json,prompt.md}` with `llm.temperature: null`, appears immediately in the hierarchical graph and `Settings -> Unified Agent Model Assignments`, and executes via dynamic `delegate_to_<id>` handoff without restarting or modifying Python code.
  - Built-in bundles (`lead_orchestrator`, `researcher`, `codebase_explorer`, `coder`, `code_reviewer`, `citation_verifier`) remain protected from deletion, and `Reset Built-ins` never destroys custom bundles.
- **Failure Indicators:** Stale hardcoded role defaults override `agents/<id>/`, circular delegation saves to disk, forced non-null temperature breaks 9Router reasoning models, or `Reset Built-ins` wipes custom agents.

---

## Suggested Execution Sequence

1. Run offline verification first (`backend/tests/`, `web-ui` lint/unit/build/mocked E2E).
2. Run `python evals/run_research_evals.py --dry-run` followed by a small live slice (`--category direct_fast_path --limit 1`).
3. Manually verify **TS-03**, **TS-07**, **TS-08**, **TS-09**, **TS-10**, **TS-11**, **TS-12**, **TS-13**, and **TS-15** against live 9Router.
