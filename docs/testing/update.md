# Bludai v2 Fix Update Log

Tracks applied fixes and verification results step by step based on [result.md](result.md).

---

## Step 1 — Lint, Vite Build, FastAPI Lifespan & `.gitignore` Fixes

**Date:** 2026-12-07
**Status:** Complete, Verified & Pushed (`fix fast api and ui`)

### Fixes Applied

1. **`oxlint 1.97.0` Warnings Reduced (`15` -> `0` warnings, `0` errors):**
   - `web-ui/src/components/base/switch/switch.tsx`: Unexported internal `switchSizes` constant (`react(only-export-components)`).
   - `web-ui/src/components/base/input/text-field-context.ts` (new), `input.tsx`, `textarea.tsx`: Extracted `TextFieldContext` into a dedicated non-component module (`react(only-export-components)`).
   - `web-ui/src/components/TelemetryPanel.jsx`: Derived `selectedArtifactName` and `previewArtifact` loading state without synchronous `setState` inside `useEffect`, leaving `useEffect` strictly for async fetch and `<dialog>` DOM sync (`react(set-state-in-effect)`).
   - `web-ui/src/components/AgentWorkplaceGraph.jsx`: Replaced effect-driven resets of `preferRosterView` and `inspectedSubagentId` with derived state keyed by `liveTrace` (`react(set-state-in-effect)`).
   - `web-ui/src/components/ModelSelector.jsx`: Moved dropdown placement calculation into the toggle click handler and derived `dropUp` placement during render (`react(set-state-in-effect)`).
   - `web-ui/src/components/Sidebar.jsx`: Derived `agents` from `propAgents` when provided instead of copying props into state inside `useEffect` (`react(set-state-in-effect)`).
   - `web-ui/src/components/ProjectSelector.jsx`: Replaced `useMemo` ref array mutation (`list.push(externalTriggerRef)`) with a direct `pointerdown` effect (`react(refs)`) and removed synchronous `setState` inside `useEffect` (`react(set-state-in-effect)`).
   - `web-ui/src/components/WorkspaceTreeDrawer.jsx`: Derived loading state from `loadedTreeKey !== currentTreeKey` and moved async tree loading directly into `useEffect` (`react(set-state-in-effect)`).
   - `web-ui/src/components/AgentWorkplaceModal.jsx`: Removed redundant `initialAgent` sync effect (keyed by `selectedAgent?.id` in `App.jsx`) and moved initial async data fetch directly inside `useEffect` (`react(set-state-in-effect)`).
   - `web-ui/src/components/SettingsModal.jsx`: Inlined initial `/api/models` and `/api/roles` async fetch inside `useEffect` with cancellation guard (`react(set-state-in-effect)`).
   - `web-ui/src/App.jsx`: Memoized initialization fetchers and `loadSession` via `useCallback` with `currentWorkspaceRef`, resolving `react-hooks(exhaustive-deps)`.

2. **Vite `8.4.1` `__dirname` Deprecation Warning Fixed:**
   - `web-ui/vite.config.js`: Replaced `path.resolve(__dirname, './src')` with `path.resolve(import.meta.dirname, './src')`.

3. **Vite Bundle Chunk Size Warning Eliminated (`~821 kB` -> max `218 kB`):**
   - `web-ui/src/App.jsx`: Added `React.lazy` + `<Suspense>` code splitting for `SettingsModal`, `AgentWorkplaceModal`, `AgentWorkplaceGraph`, and `WorkspaceTreeDrawer`.
   - `web-ui/vite.config.js`: Added `build.rolldownOptions.output.codeSplitting.groups` separating `react-vendor`, `aria-vendor`, `markdown-vendor`, and `icons-vendor`.

4. **FastAPI `@app.on_event("startup")` Deprecation Warning Fixed:**
   - `backend/bludai/api/server.py`: Migrated startup skill loading to an `@asynccontextmanager` `lifespan` handler passed to `FastAPI(title="Bludai API", lifespan=lifespan)`.

5. **`.gitignore` Audit & Hardening:**
   - Verified sensitive and runtime files are properly ignored (`backend/.env`, `backend/.bludai_settings.json`, `backend/.bludai_roles.json`, `backend/.bludai_agents.json`, `backend/logs/`, `backend/eval_results.json`, `web-ui/dist/`) while `docs/testing/` remains tracked.
   - Added defensive ignores in `.gitignore` for `*.sqlite`, `*.sqlite3`, `*.db`, `*.db-shm`, `*.db-wal`, `chroma_db/`, `**/chroma_db/`, `playwright-report/`, and `test-results/`.

### Verification Results

| Check | Command | Result |
| :--- | :--- | :--- |
| Frontend lint | `cd d:\Bludai\web-ui; npm run lint` | **PASS** — `Found 0 warnings and 0 errors.` (`31` files, `116ms`) |
| Frontend build | `cd d:\Bludai\web-ui; npm run build` | **PASS** — `vite v8.4.1`, `0` warnings, built in `619ms` (`index`: `158.31 kB`, max chunk `react-vendor`: `218.23 kB`, lazy chunks `10–35 kB`) |
| Frontend unit tests | `cd d:\Bludai\web-ui; node --test tests/thinkingParser.test.mjs` | **PASS** — `9/9` passed (`70ms`) |
| Frontend Playwright E2E | `cd d:\Bludai\web-ui; node tests/e2e_phase4.mjs` | **PASS** — `6/6` scenarios passed, `0` page/console errors |
| Backend unit/integration tests | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest discover -s tests -v` | **PASS** — `Ran 41 tests in 6.740s — OK`, `0` FastAPI `DeprecationWarning`s |
| Eval harness dry-run | `cd d:\Bludai\backend; .\.venv\Scripts\python.exe evals\run_research_evals.py --dry-run` | **PASS** — `15` prompts validated across `5` categories |

---

## Step 2 — Active Default Model, Non-Chat Filter, v2 Role Migration & Local Config Fixes

**Date:** 2026-12-08
**Status:** Complete, Verified & Pushed (`fix Live Service Startup`)

### Fixes Applied

1. **Replaced Retired Default Model (`ag/gemini-3.8-flash` -> `ag/gemini-4-hydrogen`) + Auto Self-Healing:**
   - `backend/bludai/core/models_manager.py`: Added `DEFAULT_CHAT_MODEL = "ag/gemini-4-hydrogen"`, updated `PREFERRED_CHAT_MODELS` (`ag/gemini-4-hydrogen`, `ag/gemini-4-hydrogen-high`, `ag/gemini-4-hydrogen-low`, `ag/claude-sonnet-5-5`, `oc/mimo-v2.6-flash-free`, `ag/claude-sonnet-4-6`), added `is_deprecated_model()` (`ag/gemini-3.*`), and added live-model self-healing (`_heal_roles_against_live_models()`, `invalidate_cache()`, base-URL change invalidation).
   - `backend/bludai/core/settings_manager.py`: Updated `DEFAULT_SETTINGS["default_model"]` to `"ag/gemini-4-hydrogen"` and self-healed retired `default_model` / `subagent_model` entries on load.
   - `backend/bludai/core/llm_client.py`: Updated `DEFAULT_MODEL` fallback to `"ag/gemini-4-hydrogen"`.
   - `backend/bludai/core/agent_manager.py`: Added `_heal_deprecated_models()` on load and v1->v2 migration so retired `ag/gemini-3.*` per-agent pins clear to `""` (inheriting active `subagent_model`/`default_model`) while preserving valid custom model overrides.
   - `web-ui/src/components/SettingsModal.jsx` & `web-ui/tests/e2e_phase4.mjs`: Updated fallback/mock model identifiers to `ag/gemini-4-hydrogen` / `ag/gemini-4-hydrogen-low`.

2. **Filtered Non-Chat Models from `GET /api/models` & `ModelsManager`:**
   - `backend/bludai/core/models_manager.py`: Added `is_chat_model(model_id, item_meta)` filtering embeddings, ASR/STT, TTS, translation-only, guard/moderation, and image-gen models (`nvidia/nvclip`, `nvidia/parakeet-ctc-1.1b-asr`, `nvidia/riva-translate-4b-instruct-v2`, `nvidia/meta/llama-guard-4-12b`, `embed`, `fastpitch`, `tacotron2`, etc.) without false positives on chat models.
   - `backend/bludai/api/server.py`: Added `-low` recognition to `/api/models` Fast/High tag classification.

3. **Migrated & Pruned Stale v1 Role Keys (`Supervisor`, `Developer`, `Executor`):**
   - `backend/bludai/core/models_manager.py`: Added `CANONICAL_V2_ROLES`, `LEGACY_V1_ROLE_MAP`, `normalize_role_name()`, and `_migrate_roles()` so legacy v1 role keys and dead `ag/gemini-3.*` entries are automatically migrated/pruned from `.bludai_roles.json` while legacy lookups (`Supervisor` -> `LeadAgent`, `Developer`/`Executor` -> `Coder`) remain compatible.
   - `backend/bludai/commands.py`: Updated `/models` role display list to canonical v2 roles (`LeadAgent`, `Researcher`, `CodebaseExplorer`, `Coder`, `CodeReviewer`, `Verifier`).

4. **Restored Local Config `execution_mode: "supervised"` & Hardened Test Determinism:**
   - Updated local gitignored `backend/.bludai_settings.json` from `"execution_mode": "auto"` to `"supervised"`, and verified self-healing cleared stale local `.bludai_roles.json` (`{}`) and `.bludai_agents.json` (`ag/gemini-3.8-flash` -> `""`).
   - `backend/tests/test_backend_hardening.py`: Explicitly mocked `execution_mode="auto"` in `test_01_tool_output_truncation` so the test passes deterministically under default `"supervised"` settings.
   - `backend/tests/test_phase3_server.py`: Added `test_10_models_filtering_v2_role_migration_and_default_healing` covering non-chat filtering, v1 role migration, live `/v1/models` filtering, and stale-model self-healing across `SettingsManager`, `ModelsManager`, and `AgentManager`.

5. **`.gitignore` Check:**
   - Confirmed modified local runtime files (`backend/.bludai_settings.json`, `backend/.bludai_roles.json`, `backend/.bludai_agents.json`, `backend/.env`) remain ignored and absent from `git status`.

### Verification Results

| Check | Command | Result |
| :--- | :--- | :--- |
| Backend unit/integration tests | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest discover -s tests -v` | **PASS** — `Ran 42 tests in 10.713s — OK` |
| Local config self-heal check | Verified `settings_manager`, `models_manager`, `agent_manager` load | **PASS** — `execution_mode: supervised`, `roles: {}`, all stale `ag/gemini-3.8-flash` agent pins cleared to `""` |
| Frontend lint | `cd d:\Bludai\web-ui; npm run lint` | **PASS** — `Found 0 warnings and 0 errors.` (`31` files) |
| Frontend build | `cd d:\Bludai\web-ui; npm run build` | **PASS** — `vite v8.4.1`, `0` warnings, built in `1.06s` |
| Frontend unit tests | `cd d:\Bludai\web-ui; node --test tests/thinkingParser.test.mjs` | **PASS** — `9/9` passed |
| Frontend Playwright E2E | `cd d:\Bludai\web-ui; node tests/e2e_phase4.mjs` | **PASS** — `6/6` scenarios passed, `0` page/console errors |

---

## Step 3 — Timeouts, Chat Switch Recovery, Model Precedence, Markdown Nesting, `@filepath` Grounding & Lazy ChromaDB Fixes

**Date:** 2026-12-08
**Status:** Complete, Verified & Pushed (`fix Multi-Agent & Thinking Process`)

### Fixes Applied

1. **Bounded LLM Timeout, Retry Cap & Clean SSE Error Surfacing:**
   - `backend/bludai/core/llm_client.py`: Added bounded `timeout` (`BLUDAI_LLM_TIMEOUT`, default `60.0s`) and `max_retries` (`BLUDAI_LLM_MAX_RETRIES`, default `1`) to `ChatOpenAI(**kwargs)` so upstream `503`/`404`/connection errors fail fast instead of hanging in backoff loops.
   - `backend/bludai/nodes/supervisor.py` & `backend/bludai/api/server.py`: Emitted structured `model_error` stream events on fatal Lead Agent LLM exceptions and forwarded them as SSE `{"type": "error", "retryable": true}` events on `/api/chat/stream` (while keeping sync `/api/chat` graceful).

2. **Fixed `handleNewChat` & `loadSession` UI Lockup (`web-ui/src/App.jsx`):**
   - Added `activeRunIdRef` and `cancelActiveStream()` helper invoked by both `handleNewChat()` and `loadSession()` to abort `abortControllerRef.current`, post `/api/chat/stop` for the previous thread, clear active timers, reset `isTyping` to `false` (immediately unlocking `textarea`), and ignore stale updates from aborted prior runs.

3. **Fixed `_resolve_subagent_model()` Precedence & `SettingsModal` Role Sync:**
   - `backend/bludai/nodes/worker.py`: Updated `_resolve_subagent_model()` precedence to explicit `models_manager.roles` override -> explicit `agent["model"]` -> `settings["subagent_model"]` -> `models_manager.get_best_default_model()` (ignoring retired `ag/gemini-3.*` strings).
   - `backend/bludai/core/models_manager.py` & `backend/bludai/api/server.py`: Added `clear_model_for_role()`, updated `GET /api/roles` to return `""` when no explicit override is set (preventing implicit pinning to `default_model`), and updated `POST /api/roles` to clear both role and agent model overrides on `""` or `"__default__"`.
   - `web-ui/src/components/SettingsModal.jsx`: Switched the default specialist role option to fixed sentinel `id="__default__"` (`DEFAULT_ROLE_KEY`) with explicit item keys (`saved:<id>`) and tracked `dirtyRoles` so saving Settings only updates explicitly changed roles without overwriting untouched specialists (also eliminating the React Aria `"Cannot change the id of an item"` item-ID mutation).

4. **Fixed React 19 `<pre>`-Inside-`<p>` Markdown Nesting Error (`web-ui/src/App.jsx`):**
   - Replaced the deprecated `react-markdown` v10 `code({ inline, ... })` wrapper with shared `MARKDOWN_COMPONENTS` (`pre` styled separately + pure inline/block `code` renderer) for both completed messages and live streaming previews.

5. **Registered `@filepath` Attachments in `collected_sources` (`backend/bludai/api/server.py`):**
   - Updated `_prepare_chat_inputs()` to record every resolved `@filepath` mention in `inputs["collected_sources"]` (`{"type": "file", "ref": rel_path, "title": basename}`) so `Citation Verifier` treats attached files as grounded evidence instead of marking them `(unverified)`.

6. **Skipped Unnecessary ChromaDB Initialization & Queries on Empty/Trivial Prompts:**
   - `backend/bludai/core/vector_store.py`: Converted ChromaDB `client`, `embed_fn`, and `memory_coll` to lazy properties, skipped booting ChromaDB when no `chroma.sqlite3` exists yet, and cached `_memory_count_cache` (invalidated on `add_memory()`).
   - `backend/bludai/nodes/supervisor.py`: Skipped `vector_store.search_memory()` on trivial short prompts/greetings (`len < 12` or single-word greetings).

7. **Regression Tests & `.gitignore` Check:**
   - `backend/tests/test_phase3_server.py`: Added `test_11_step3_timeout_precedence_mentions_sources_and_lazy_vector_store`.
   - `web-ui/tests/e2e_phase4.mjs`: Added assertions verifying zero `.markdown-body p pre` nesting and clean `New Orchestration` abort/unlock during a hanging stream.
   - Verified `.gitignore` continues excluding all local runtime configs, `.env`, logs, SQLite DBs, and build output.

### Verification Results

| Check | Command | Result |
| :--- | :--- | :--- |
| Backend unit/integration tests | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest discover -s tests -v` | **PASS** — `Ran 43 tests in 10.226s — OK` |
| Frontend lint | `cd d:\Bludai\web-ui; npm run lint` | **PASS** — `Found 0 warnings and 0 errors.` (`31` files) |
| Frontend build | `cd d:\Bludai\web-ui; npm run build` | **PASS** — `vite v8.4.1`, `0` warnings, built in `591ms` |
| Frontend unit tests | `cd d:\Bludai\web-ui; node --test tests/thinkingParser.test.mjs` | **PASS** — `9/9` passed (`71ms`) |
| Frontend Playwright E2E | `cd d:\Bludai\web-ui; node tests/e2e_phase4.mjs` | **PASS** — `6/6` scenarios passed, `0` page/console errors |


---

## Step 4 — Offline Router Badge & Cache Invalidation, `SettingsModal` Crash Regression, Windows CLI Non-Console Fallback, Eval `--lead-model` & Roster Tool IDs

**Date:** 2026-12-08
**Status:** Complete, Verified & Pushed (`fix Live Safety, Security, Settings, CLI & Roster`)

### Fixes Applied

1. **Offline Router Cache Invalidation & Honest `router_online` Reporting (`TS-14`):**
   - `backend/bludai/core/models_manager.py`: Cleared stale `_cached_models` and `_cache_timestamp` whenever a live `/models` fetch fails or returns empty models, and returned `[]` during negative-cache backoff instead of serving stale cached models.
   - `backend/bludai/api/server.py`: Called `models_manager.invalidate_cache()` inside `POST /api/settings` so router URL/key updates immediately bust cached models; updated `GET /api/models` to return `"router_online": bool(model_ids)` and stopped fabricating a fake `[active_default]` entry in `data` when the gateway is offline (preserving `active_model` separately).
   - `web-ui/src/App.jsx`: Updated `fetchModels()` to check `res.ok`, honor `data.router_online`, and clear `availableModels` to `[]` when unreachable; called `fetchModels(true)` on `SettingsModal` save; changed the top-bar router status badge from `hidden 2xl:flex` to `hidden md:flex` (`data-testid="router-status-badge"`) so `Offline` / model count status is visible on standard desktop viewports; added `data-testid="stream-error-banner"` and `data-testid="retry-button"` on the SSE error recovery banner.
   - `web-ui/src/components/SettingsModal.jsx`: Honored `router_online === false` by clearing `modelsList` to `[]` (falling back to the text model input cleanly), refreshed models with `?refresh=true` on successful `Test Connection`, and cleared stale `modelsList` on connection error.

2. **`SettingsModal` React Aria Item-ID Crash Regression Verification (`TS-11`):**
   - Verified the fixed sentinel `DEFAULT_ROLE_KEY = "__default__"` and keyed saved fallbacks (`key="saved:..."`) across all `SettingsModal` dropdowns under a mismatched `default_model` (`ag/gemini-4-hydrogen-high` vs initial `useState('ag/gemini-4-hydrogen')`) with zero React Aria runtime errors in Chromium E2E.

3. **Windows Non-Console CLI Fallback (`TS-15`):**
   - `backend/bludai/cli.py`: Added `_create_prompt_reader(history_file)` so `PromptSession` is only instantiated when `stdin`/`stdout` are interactive TTYs and wraps both creation and `session.prompt()` in exception handling, falling back cleanly to `input()` instead of crashing with `NoConsoleScreenBufferError` in piped or non-Win32-console shells.

4. **Eval Harness `--lead-model` CLI Flag:**
   - `backend/evals/run_research_evals.py`: Added `--lead-model` CLI option forwarded into `_evaluate_single_case()` (`graph_inputs["lead_model"]`), `--dry-run` JSON output, and saved eval summary metadata.

5. **Roster Editor Dual Display Title & Raw Tool ID (`TS-16`):**
   - `web-ui/src/components/AgentWorkplaceModal.jsx`: Displayed canonical tool `id` in monospace alongside display `name` when they differ (e.g., `Grep Code Search` + `grep_search`).

6. **Live-Model Self-Healing for `.bludai_agents.json` (Prioritized Fix Audit Closure):**
   - `backend/bludai/core/agent_manager.py` & `backend/bludai/core/models_manager.py`: Added `AgentManager.heal_models_against_live_models(available)` invoked by `ModelsManager.get_available_models()` whenever live `/v1/models` resolves so stale per-agent model overrides absent from live `/v1/models` automatically clear to `""` while preserving valid live pins.

7. **Regression Tests & `.gitignore` Check:**
   - `backend/tests/test_phase3_server.py`: Added `test_12_step4_offline_cache_invalidation_cli_fallback_and_eval_lead_model` (including live-model `.bludai_agents.json` self-healing verification).
   - `web-ui/tests/e2e_phase4.mjs`: Expanded suite to `7/7` scenarios covering mismatched `default_model` in `SettingsModal` (`TS-11`), live `Offline` router badge update + SSE error clickable `Retry` recovery (`TS-14`), and Roster modal display-title + tool-ID rendering (`TS-16`).
   - Verified `.gitignore` excludes `backend/.env`, `backend/.bludai_settings.json`, `backend/.bludai_roles.json`, `backend/.bludai_agents.json`, `backend/eval_results.json`, and `web-ui/dist/` with zero secret or runtime artifacts in `git status`.

### Verification Results

| Check | Command | Result |
| :--- | :--- | :--- |
| Backend unit/integration tests | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest discover -s tests -v` | **PASS** — `Ran 44 tests in 14.782s — OK` |
| CLI non-console smoke test | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; "/exit" \| .\.venv\Scripts\python.exe -m bludai.cli cli` | **PASS** — exited cleanly (`code 0`), fallback prompt used without `NoConsoleScreenBufferError` |
| Eval harness `--lead-model` dry-run | `cd d:\Bludai\backend; .\.venv\Scripts\python.exe evals\run_research_evals.py --dry-run --lead-model ag/gemini-4-hydrogen-high` | **PASS** — exited `0`, `15` prompts validated with `lead_model` metadata |
| Frontend lint | `cd d:\Bludai\web-ui; npm run lint` | **PASS** — `Found 0 warnings and 0 errors.` (`31` files, `106ms`) |
| Frontend build | `cd d:\Bludai\web-ui; npm run build` | **PASS** — `vite v8.4.1`, `0` warnings, built in `577ms` |
| Frontend unit tests | `cd d:\Bludai\web-ui; node --test tests/thinkingParser.test.mjs` | **PASS** — `9/9` passed (`70ms`) |
| Frontend Playwright E2E | `cd d:\Bludai\web-ui; node tests/e2e_phase4.mjs` | **PASS** — `7/7` scenarios passed, `0` page/console errors |

---

## Prioritized Fix Recommendations Audit (`result.md`)

All `10/10` items from [result.md](result.md#L117-L130) were re-audited against the codebase:

| Priority | File / Symbol | Status | Resolved In |
| :--- | :--- | :--- | :--- |
| **P0 (Blocker)** | `SettingsModal.jsx` (`SelectItem` dynamic `id` crash) | **DONE & VERIFIED** (`DEFAULT_ROLE_KEY="__default__"`, keyed saved fallbacks, tested with mismatched `default_model` in `e2e_phase4.mjs`) | Step 3 + Step 4 |
| **P0 (Blocker)** | `settings_manager.py`, `llm_client.py`, `models_manager.py`, `agent_manager.py` (dead `ag/gemini-3.8-flash` defaults + live self-heal) | **DONE & VERIFIED** (`ag/gemini-4-hydrogen` defaults, live `/v1/models` self-heal for both `.bludai_roles.json` and `.bludai_agents.json`) | Step 2 + Step 4 |
| **P0 (Blocker)** | `worker.py` (`_resolve_subagent_model`) + `SettingsModal` role sync | **DONE & VERIFIED** (explicit role override -> agent override -> `subagent_model` -> default; `dirtyRoles` sync + `/api/roles` clear) | Step 3 |
| **P1** | `llm_client.py`, `supervisor.py`, `server.py` (timeouts, retry cap, SSE error + UI `Retry`) | **DONE & VERIFIED** (`timeout=60s`, `max_retries=1`, `model_error` -> SSE `error` `retryable: true` -> clickable `Retry` button) | Step 3 + Step 4 |
| **P1** | `App.jsx` (`handleNewChat`, `loadSession` UI lockup) | **DONE & VERIFIED** (`cancelActiveStream()` aborts fetch, posts `/api/chat/stop`, clears timers, unlocks `textarea`) | Step 3 |
| **P1** | `App.jsx` (`ReactMarkdown` `<pre>` inside `<p>`) | **DONE & VERIFIED** (shared `MARKDOWN_COMPONENTS` separating `pre` and `code`, `0` console errors, `.markdown-body p pre` count `0`) | Step 3 |
| **P1** | `models_manager.py`, `server.py`, `App.jsx` (offline cache invalidation, `Offline` badge, non-chat filter) | **DONE & VERIFIED** (`POST /api/settings` invalidates cache, unreachable `/models` clears cache & reports `router_online: false`, UI shows `Offline`, non-chat models filtered) | Step 2 + Step 4 |
| **P2** | `server.py` (`expand_file_mentions` -> `collected_sources`) | **DONE & VERIFIED** (`_prepare_chat_inputs()` registers resolved `@filepath` mentions in `collected_sources`) | Step 3 |
| **P2** | `cli.py` (Windows non-console fallback) + `evals/run_research_evals.py` (`--lead-model`) | **DONE & VERIFIED** (`_create_prompt_reader()` falls back cleanly to `input()`; `--lead-model` forwarded to graph state & dry-run) | Step 4 |
| **P3** | `web-ui` (`oxlint`, `vite.config.js`), `server.py` (`lifespan`) | **DONE & VERIFIED** (`0` `oxlint` warnings, `import.meta.dirname`, Rolldown chunks + `React.lazy`, FastAPI `lifespan`) | Step 1 |
