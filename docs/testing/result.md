# Bludai v2 Real End-to-End Test Results & Fix Recommendations

**Environment:** Windows (`d:\Bludai`), Python `.venv`, Node/Vite (`web-ui`), 9Router Gateway (`0.5.128`)

---

## Step 1 — Dependency & Source Updates + Post-Update Regression Baseline

### Updates Applied
- **Global `9router` CLI:** Upgraded from `0.5.75` -> `0.5.128` (`npm install -g 9router@latest`).
- **Local `d:\Bludai\9router` clone:** Saved existing custom NVIDIA commits on branch `backup/nvidia-custom`, synced `master` to `origin/master` (`v0.5.128`, commit `1f3117cd`).
- **Frontend (`web-ui/`):** Updated dependencies via `npm update` (`vite 8.4.1`, `react 19.3.1`, `react-dom 19.3.1`, `react-aria-components 1.23.0`, `lucide-react 1.88.0`, `oxlint 1.97.0`, `playwright 1.65.2`, `tailwindcss 4.3.5`, etc.) and installed Playwright Chromium `v1255`.
- **Backend (`backend/`):** Ran `uv lock --upgrade` and `uv sync` (updated 79 packages including `fastapi 0.165.2`, `langgraph 1.2.25`, `langchain-core 1.9.2`, `langchain-openai 1.8.7`, `openai 3.65.0`, `pydantic 2.14.4`, `uvicorn 0.55.0`).

### Offline Baseline After Updates
- **Backend unit/integration tests (`python -m unittest discover -s tests -v`):** **PASS** (exit code `0`; `test_backend_hardening`, `test_phase1_foundation`, `test_phase2_orchestrator`, `test_phase3_server`).
- **Eval dry-run (`python evals/run_research_evals.py --dry-run`):** **PASS** (`15` prompts validated).
- **Frontend lint (`npm run lint` / `oxlint`):** **PASS** (`0` errors, `15` warnings).
- **Frontend unit tests (`node tests/thinkingParser.test.mjs`):** **PASS** (`9/9` passed).
- **Frontend build (`npm run build`):** **PASS** (`vite v8.4.1`, built in `839ms`).
- **Frontend mocked Playwright E2E (`node tests/e2e_phase4.mjs`):** **PASS** (`6/6` scenarios passed, `0` console/page errors).

### Fix Recommendations Found in Step 1
1. **`oxlint` `1.97.0` warnings (`15` warnings):** `src/components/TelemetryPanel.jsx` (lines 160, 169) and React Fast Refresh warnings (`switch.tsx`, `input.tsx`, `App.jsx`) emit hook/effect warnings (`react(set-state-in-effect)`, `react-hooks(exhaustive-deps)`). Refactor `TelemetryPanel` modal state sync so `setState` isn't called synchronously inside `useEffect`.
2. **Vite `8.4.1` `__dirname` deprecation warning:** `web-ui/vite.config.js` line 15 uses `__dirname`; replace with `import.meta.dirname` to silence future Vite major incompatibility.
3. **Vite bundle chunk size warning (`dist/assets/index-*.js` ~`821 kB`):** Add manual chunking / `React.lazy` split for heavy graph/markdown views (`AgentWorkplaceGraph`, `SettingsModal`).
4. **FastAPI `on_event("startup")` deprecation warning:** `backend/bludai/api/server.py` line 935 triggers `DeprecationWarning` in `fastapi 0.165.2`; migrate to FastAPI `lifespan` context manager.

---
## Step 2 — Live Service Startup (`9Router`, `uvicorn`, `Vite`)

- **9Router (`0.5.128`):** Started on `http://127.0.0.1:20128` -> `77` live models exposed (`ag/*`, `openrouter/*`, `nvidia/*`, `mmf/*`, `oc/*`).
- **FastAPI Backend (`uvicorn`):** Started on `http://127.0.0.1:8000` -> `POST /api/settings/test` returned `status: "success"`, `latency_ms: 3059`, `models_found: 77`.
- **Web UI (`Vite 8.4.1`):** Started on `http://127.0.0.1:5173` -> HTTP `200`.

### Bugs & Issues Found in Step 2 (Real Live Checks)
1. **CRITICAL — Shipped Default Model `ag/gemini-3.8-flash` Returns HTTP `503` / `404 Not Found` on Live 9Router `0.5.128`:**
   - Direct test `POST http://localhost:20128/v1/chat/completions` with `ag/gemini-3.8-flash` returned HTTP `503` (`[antigravity/gemini-3.8-flash] [404]: Requested entity was not found (reset after 1m 50s)`).
   - Meanwhile live 9Router `ag/gemini-4-hydrogen`, `ag/gemini-4-hydrogen-high`, `ag/gemini-4-hydrogen-low`, `ag/claude-sonnet-5-5`, and `oc/mimo-v2.6-flash-free` all returned HTTP `200 OK` in `3.7s–6.0s`.
   - Yet Bludai defaults to `ag/gemini-3.8-flash` across `settings_manager.py`, `llm_client.py`, `models_manager.py`, `.bludai_settings.json`, `.bludai_roles.json`, and `.bludai_agents.json`.
2. **Non-Chat Models Exposed in Chat Dropdown (`GET /api/models`):**
   - `/api/models` lists `nvidia/nvclip` (embedding), `nvidia/parakeet-ctc-1.1b-asr` (STT), `nvidia/riva-translate-4b-instruct-v2`, and `nvidia/meta/llama-guard-4-12b` as selectable `"Fast"` chat models.
3. **Stale v1 Role Keys in `backend/.bludai_roles.json`:**
   - `/api/models` returned legacy role keys (`Supervisor`, `Developer`, `Executor`) instead of only v2 roles (`LeadAgent`, `Researcher`, `CodebaseExplorer`, `Coder`, `CodeReviewer`, `Verifier`).
4. **Local Config Starts in `execution_mode: "auto"`:**
   - `backend/.bludai_settings.json` on disk was set to `"execution_mode": "auto"`, overriding the `DEFAULT_SETTINGS` `"supervised"` default.

---

## Step 3 — Live Core Multi-Agent & Thinking Process Scenarios (`TS-01` .. `TS-06`)

### Out-of-Box Default Run (Unmodified Config — Reproduced Real Hang)
- **Result (`TS-01` .. `TS-06`):** **FAIL (Real Failure)**
- **`TS-01` (with shipped `ag/gemini-3.8-flash`):** Timed out after `>90s`. Raw SSE probe showed `POST /api/chat/stream` took `2.13s` to emit initial status and then blocked silently for `>25s` (`ReadTimeout`) with zero error event.
- **UI Lockup on `New Orchestration`:** When `TS-01` hung/timed out, clicking `New Orchestration` (`handleNewChat` in `web-ui/src/App.jsx`) switched thread IDs **without** aborting `abortControllerRef.current` or resetting `isTyping`, leaving `textarea` permanently `disabled` across `TS-02`..`TS-06`.
- **Subagent Model Precedence Bug (`worker.py` + `Settings`):** Even after setting `default_model = "ag/gemini-4-hydrogen-high"` and `subagent_model = "ag/gemini-4-hydrogen-low"` via `POST /api/settings`, spawning `CodebaseExplorer` at `7.4s` still hung (`>42.4s ReadTimeout`) because `_resolve_subagent_model()` in `backend/bludai/nodes/worker.py` (line 242) checks `agent.get("model")` (which still held `"ag/gemini-3.8-flash"` in `.bludai_agents.json`) **before** `subagent_model` and `models_manager.roles`.

### Live Verification With Valid Models (`Lead: ag/gemini-4-hydrogen-high`, `Subagent: ag/gemini-4-hydrogen-low` via clearing per-agent overrides)
- **`TS-01` (Direct Fast-Path):** **PASS** (`5.64s`, `0` ThinkingBlock, `4,489 tokens`, `0` error banners).
- **`TS-02` (Single-Subagent Lookup):** **PASS** (`1` subagent lane `CodebaseExplorer`, `ThinkingIndicator` live, collapsed `ThinkingBlock` default `aria-expanded="false"`, `"Thought for 22.66s · 1 subagent · 1 tool"`, `Citation Verifier` ran, accurate `path_sanitizer.py:L69-L134` citations).
- **`TS-03` (Parallel Fan-Out + Live Fleet Graph):** **PASS** (`3` concurrent subagent lanes, live `live-plan-checklist`, `data-tool-status="running"` transitions, live `Fleet Graph` `live parallel mesh` with `3` orbital nodes, clicked node opened `subagent-inspector-popover` showing `gemini-4-hydrogen-low` + objective, `Esc` closed popover, post-run `Last Run (3)` toggle shown, collapsed `ThinkingBlock` `"Thought for 102.59s · 3 subagents · 15 tools"`, `Citation Verifier` ran, synthesized audit table in `56.85s` wait post-check).
  - *Observed Note:* `live-lead-thoughts` (`sawLead: false`) did not render during tool-calling Lead turn when upstream model didn't emit `<think>` or `reasoning_content`.
- **`TS-04` (`<think>` Inside Code Fences):** **PASS** (`1.85s`, `<pre><code>` preserved `<think>preserved inside code</think>` verbatim).
- **`TS-05` (Artifacts + Telemetry `Ctrl+B` + Native `<dialog>` + Reload `/history`):** **PASS** (`34.09s`, `artifact-item-telemetry-audit.md` opened native `<dialog>` `artifact-preview-content`, `Esc` closed, `?thread=0vuwp6smd51o` reload restored `ThinkingBlock` collapsed `aria-expanded="false"`).
- **`TS-06` (`@filepath` Mentions, 5 Files Provided):** **PARTIAL / BUG FOUND** (`22.33s`, no 500 error, **however** `Citation Verifier` flagged `@`-mentioned file content as `(unverified)` because `expand_file_mentions()` does not register attached files in `collected_sources`).
- **Browser Console Errors Observed Across Step 3:** `0` `pageerror`s, `0` `>=400` API responses, **4 React 19 console errors**: `"In HTML, <pre> cannot be a descendant of <p>"` / `"<p> cannot contain a nested <pre>"` inside `App.jsx` `ReactMarkdown` `code` renderer.

### Fix Recommendations Found in Step 3
1. **Replace Dead Default Model IDs:** Update `DEFAULT_SETTINGS["default_model"]`, `llm_client.py DEFAULT_MODEL`, `agent_manager.py DEFAULT_AGENTS`, and `models_manager.py preferred_order` away from `ag/gemini-3.8-flash` (e.g., to live `ag/gemini-4-hydrogen` / `ag/gemini-4-hydrogen-high`) and add a startup self-heal check for stale `ag/gemini-3.*` entries inside `.bludai_agents.json` and `.bludai_roles.json`.
2. **Filter Non-Chat Models in `GET /api/models`:** Filter out embedding/STT/TTS/guard models (`nvidia/nvclip`, `parakeet-*`, `riva-translate`, `embed-*`, `fastpitch`, `tacotron2`) using model capabilities/keywords so users cannot accidentally assign non-chat models.
3. **Add Request Timeout & Retry Cap in `get_llm_client()`:** Pass explicit `timeout` (e.g. `45s`–`60s`) and `max_retries=1` (instead of OpenAI SDK's long default retry backoff) in `backend/bludai/core/llm_client.py`, plus emit SSE keepalives/error events cleanly so an upstream `503`/`404` surfaces in seconds instead of hanging for minutes.
4. **Fix `handleNewChat` & `loadSession` UI Lockup (`web-ui/src/App.jsx`):** Call `handleStopExecution()` / abort `abortControllerRef.current`, clear `timerRef.current`, and reset `setIsTyping(false)` inside `handleNewChat()` and `loadSession()` so switching chats never leaves `textarea` permanently disabled.
5. **Fix `_resolve_subagent_model()` Precedence & `SettingsModal` Role Sync:** Decide clear precedence (or clear stale `.bludai_agents.json` `model` values unless intentionally pinned) AND make `SettingsModal` `Specialist Role Models` save to `PUT /api/agents/{id}` (or make `_resolve_subagent_model()` honor `subagent_model` and `models_manager.roles` consistently).
6. **Fix React 19 `<pre>`-inside-`<p>` Hydration Error in `web-ui/src/App.jsx`:** `react-markdown` v10 removed the `inline` prop passed to the custom `components.code({ inline, ... })` handler (line 1509). Check `pre` / `className?.includes('language-')` / multiline `children` instead of `inline` (or override `pre` separately and keep `code` as pure inline `<code>`), eliminating the React 19 console error.
7. **Register `@filepath` Mentions in `collected_sources` (`server.py` + `verifier.py`):** Record expanded `@filepath` attachments as `{"type": "file", "ref": ...}` in `collected_sources` so `Citation Verifier` does not falsely mark Lead summaries of `@`-attached files as `(unverified)`.
8. **Skip Unnecessary `ChromaDB` Query on Trivial Queries (`supervisor.py`):** Notice initial `2.1s` cold delay and `~4k` input tokens on simple fast-path queries; consider skipping/caching `vector_store.search_memory` when collection is empty.

---
## Step 4 — Live Safety, Security, Settings, CLI & Roster (`TS-07` .. `TS-16`)

### Browser & API Control Scenarios
- **`TS-11` (Settings UI & Masked Secrets):** **FAIL (UI Crash) / PASS (Backend API)**
  - **Real UI Crash:** Opening `SettingsModal` whenever `default_model` differs from `"ag/gemini-3.8-flash"` threw 4 uncaught React Aria runtime errors (`"Cannot change the id of an item"`) and **crashed/unmounted the entire React UI**. Root cause: `web-ui/src/components/SettingsModal.jsx` line 475 renders `<SelectItem id={defaultModel}>` without a distinct `key`/sentinel ID, mutating the item's `id` prop as soon as `GET /api/settings` resolves and colliding with `modelsList`.
  - **API Check (`TS-11-API`):** **PASS** — saving `max_parallel_subagents` while echoing `sk-...44eb` preserved the real key in `backend/.env` and `/api/settings/test` succeeded (`77` models).
- **`TS-07` (Supervised Mode Terminal Approval `[1]` / `[2]` / `[3]`):** **PASS** *(mode toggled via `POST /api/settings` due to `SettingsModal` crash)*
  - Step 1 (`python --version`): paused on `[data-testid="terminal-approval-card"]` (`permission required`), disabled `textarea`, keyboard `1` resumed cleanly -> returned `Python 3.14.7`.
  - Step 2 (`git status -s`): paused on card, clicking `[2]` (`approval-always`) resumed cleanly.
  - Step 3 (`python -c "print(424242)"` in same thread): executed automatically **without** re-prompting (`424242`).
  - Step 4 (`python -c "print('should_not_run')"` on fresh thread + `[3]` `approval-no`): interrupted cleanly and reported `Status: Not executed (rejected)` without running.
- **`TS-08` (Autonomous Mode + Destructive Command Guard):** **PASS** *(toggled via API)*
  - Benign `python -c "print('safe_auto_987')"` executed without prompting.
  - Destructive `git reset --hard HEAD` still interrupted with rose-bordered **`destructive permission required`** card (`scope: destructive_terminal`) and stayed blocked on `[3]` Deny.
- **`TS-09` (Mid-Flight Stop Button):** **PASS** — `POST /api/chat/stop` aborted run cleanly with `0` `Stream failed:` error banners and unlocked `textarea`.
- **`TS-10` (`Show Reasoning` Toggle via API):** **PASS** — Setting `show_thinking: false` displayed `minimal-generating-indicator`, `0` `thinking-indicator` lanes, and `0` `thinking-block` elements; restored `show_thinking: true` afterward.
- **`TS-16` (`Edit Roster` Specialist Creation):** **PASS** — Modal displayed all `14` v2 tools from `GET /api/tools` (e.g., `Grep Code Search`, `List Directory`), created `LiveRosterCheck` (`liverostercheck`) with `3` tools via UI, verified via `/api/agents`, and deleted cleanly.
  - *Note:* Live `/api/tools` sends display titles (`Grep Code Search`) rather than raw tool IDs (`grep_search`), whereas mocked `e2e_phase4.mjs` checks raw tool IDs (`grep_search`).

### Real Security, Error Recovery, CLI & Live Eval Checks
- **`TS-12` (Real Windows NTFS Junction, Path Traversal, UNC & Artifact Escape):** **PASS**
  - Created live NTFS junction `_tmp_junc_2` -> external temp directory with canary file: `read_file` & `list_dir` rejected junction access (`Path traversal blocked`), `grep_search` returned `No matches found` (zero leak), `../../Windows/win.ini` & UNC `\\127.0.0.1\...` blocked, `GET /api/sessions/test/artifacts/..%2F..%2Fbackend%2F.env` returned HTTP `400`, missing artifact returned `404`.
- **`TS-13` (Real SSRF Blocking):** **PASS**
  - Blocked `http://127.0.0.1:8000/api/settings`, `http://localhost:20128/v1/models`, `http://169.254.169.254/latest/meta-data/`, `http://[::ffff:127.0.0.1]:8000/`, and `file:///C:/Windows/win.ini`.
  - Live `Researcher` chat returned `Error: Blocked non-public IP address: '127.0.0.1'.` with zero secret exposure.
- **`TS-14` (CORS & Offline Router Error/Retry Recovery):** **PARTIAL (2 UI Bugs Found)**
  - **CORS:** **PASS** — Rejected `Origin: http://evil.example` (OPTIONS `400`, `Access-Control-Allow-Origin: null`); allowed `http://localhost:5173`.
  - **Backend Offline Error & Recovery:** **PASS** — Dead gateway (`127.0.0.1:29999`) returned `error` on `/api/settings/test` (`Connection refused`) and `"Lead Agent encountered a model error: Connection error."` on `/api/chat`; recovered when restored.
  - **Web UI Offline Badge & Retry Button:** **FAIL** — UI still displayed cached model badge (`showsOfflinePill: false`) because `models_manager.get_available_models()` returns stale `_cached_models` when unreachable and `POST /api/settings` doesn't invalidate the model cache. UI also showed **no `Retry` button** (`hasRetryButton: false`) because `supervisor_node` caught the LLM exception and emitted a normal `assistant` reply instead of an SSE `error` event.
- **`TS-15` (CLI Interactive Mode `python -m bludai.cli cli`):** **PARTIAL (Windows Non-Console Crash)**
  - Launching `python -m bludai.cli cli` without an interactive Win32 console buffer crashed immediately in `prompt_toolkit.output.win32.NoConsoleScreenBufferError`.
  - Direct verification of `CLIStateContext`, `/help`, `/models refresh`, `/skills`, `/mode`, `/ask Researcher`, `/reset`, and `prompt_for_interrupt` (`[1] Approve Once`, `[2] Always Allow`, `[3] Deny`) **PASS** once `Supervisor`/`Researcher` roles in `.bludai_roles.json` pointed to live models.
- **Live Eval Harness (`backend/evals/run_research_evals.py --category direct_fast_path --limit 1`):**
  - Hung out-of-the-box because `.bludai_roles.json["Supervisor"]` still pointed to dead `ag/gemini-3.8-flash`.
  - After updating `Supervisor` role to `ag/gemini-4-hydrogen-high` and passing `--judge-model ag/gemini-4-hydrogen`: **PASS** (`5.08s`, `subagents=0 (match=True)`, `0` errors, Judge `5/5` across all 5 dimensions).

---

## Prioritized Fix Recommendations

| Priority | File / Symbol | Observed Bug | Recommended Fix |
| :--- | :--- | :--- | :--- |
| **P0 (Blocker)** | [SettingsModal.jsx](file:///d:/Bludai/web-ui/src/components/SettingsModal.jsx#L475) (`#L475`, `#L753`, `#L801`) | Opening `SettingsModal` crashes entire React app with `"Cannot change the id of an item"` when `default_model` differs from initial `useState`. | Use a fixed sentinel ID (e.g. `"__default__"`) and explicit `key` for the default role option instead of dynamic `id={defaultModel}`, and map `"__default__"` on save/load. |
| **P0 (Blocker)** | [settings_manager.py](file:///d:/Bludai/backend/bludai/core/settings_manager.py#L11-L13), [llm_client.py](file:///d:/Bludai/backend/bludai/core/llm_client.py#L18), [models_manager.py](file:///d:/Bludai/backend/bludai/core/models_manager.py#L136-L143), [agent_manager.py](file:///d:/Bludai/backend/bludai/core/agent_manager.py) | Default model `ag/gemini-3.8-flash` returns HTTP `503` / `404 Not Found` on 9Router `0.5.128`, breaking out-of-box runs, CLI, and `run_research_evals.py`. | Update default/preferred model IDs to live active defaults (e.g., `ag/gemini-4-hydrogen` / `ag/gemini-4-hydrogen-high`), self-heal stale `.bludai_roles.json` / `.bludai_agents.json` entries not present in live `/v1/models`. |
| **P0 (Blocker)** | [worker.py](file:///d:/Bludai/backend/bludai/nodes/worker.py#L242-L253) (`_resolve_subagent_model`) | Non-empty `agent["model"]` in `.bludai_agents.json` ignores `Settings -> Subagent Model` and `Specialist Role Models`. | Prefer explicit `models_manager.roles[name]` -> `agent["model"]` (when intentionally overridden) -> `subagent_model` -> `best_default`, AND auto-clear stale migrated `ag/gemini-3.8-flash` per-agent strings on migration; make `SettingsModal` sync role edits consistently. |
| **P1** | [llm_client.py](file:///d:/Bludai/backend/bludai/core/llm_client.py#L45-L71), [supervisor.py](file:///d:/Bludai/backend/bludai/nodes/supervisor.py#L260-L269) | Dead/503 models hang silently for minutes without SSE heartbeat/error; caught exceptions render as normal `assistant` messages with no `Retry` button. | Set bounded `timeout` and `max_retries=1` in `ChatOpenAI(**kwargs)`; propagate fatal model/connection errors cleanly as SSE `error` (or include `retryable` flag) so the Web UI displays the `Retry` button (`TS-14`). |
| **P1** | [App.jsx](file:///d:/Bludai/web-ui/src/App.jsx#L367-L390) (`handleNewChat`, `loadSession`) | Clicking `New Orchestration` while a turn hangs leaves `isTyping=true` and `textarea` permanently `disabled`. | Abort `abortControllerRef.current`, post `/api/chat/stop`, clear `timerRef.current`, and call `setIsTyping(false)` in `handleNewChat()` and `loadSession()`. |
| **P1** | [App.jsx](file:///d:/Bludai/web-ui/src/App.jsx#L1509) (`ReactMarkdown` `code`) | React 19 logs hydration/nesting errors (`<pre>` inside `<p>`) on turns with inline code because `react-markdown` v10 removed the `inline` prop. | Replace `inline` check with checking parent `pre` / `className?.includes('language-')` / newline check, or customize `pre` separately and render `<code>` cleanly. |
| **P1** | [models_manager.py](file:///d:/Bludai/backend/bludai/core/models_manager.py#L105-L117) | Stale positive model cache hides router `Offline` badge when 9Router disconnects or URL changes; `/api/models` also lists embedding/STT/TTS models. | Invalidate `_cached_models` in `POST /api/settings`, clear stale cache on `force_refresh` or URL change when router is unreachable, and filter non-chat models (`nvclip`, `parakeet`, `embed`, `tts`, `stt`). |
| **P2** | [server.py](file:///d:/Bludai/backend/bludai/api/server.py#L184-L251) (`expand_file_mentions`) | Citation Verifier marks `@filepath` attachment summaries `(unverified)` because attached files aren't added to `collected_sources`. | Append expanded `@filepath` attachments to initial `collected_sources` in `_prepare_chat_inputs`. |
| **P2** | [cli.py](file:///d:/Bludai/backend/bludai/cli.py#L157) | Crashes with `NoConsoleScreenBufferError` when run in piped/non-Win32-console shells; `evals/run_research_evals.py` also lacks `--lead-model`. | Guard `PromptSession` initialization (or fall back cleanly to standard `input()` when no Win32 console buffer / TTY is attached), and add `--lead-model` CLI option to `run_research_evals.py`. |
| **P3** | `web-ui` (`oxlint` & `vite.config.js`), `server.py` | 15 `oxlint` warnings (`TelemetryPanel.jsx` `set-state-in-effect`), Vite `__dirname` deprecation warning, and FastAPI `@app.on_event("startup")` deprecation warning. | Derive modal state without synchronous `setState` in `useEffect`, switch `vite.config.js` to `import.meta.dirname`, and migrate `server.py` startup hook to `lifespan`. |
