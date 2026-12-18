# Bludai Config-Driven Multi-Agent Engine — Test Results & Fix Recommendations

Tracks real verification runs, edge-case findings, and fix recommendations for each migration step in [plan_agent.md](plan_agent.md).

**Rules for Agents Updating This File:**
- Record **only** real observed outputs from commands actually executed after the final edit of each step.
- Include exact command strings, exit codes, pass/fail/skipped counts, failures, and actionable fix recommendations (P0/P1/P2).
- Never extrapolate or report unrun checks as passing.

---

## Baseline (Pre-Refactor State Before Step 1)

- **Reference Snapshot:** Observed from working tree inspection and prior test records in [docs/testing/update.md](../testing/update.md) (`2026-12-08`) before starting this refactoring:
  - Backend agents currently split across `backend/bludai/core/agent_manager.py` (`DEFAULT_AGENTS`, `LEGACY_V1_DEFAULT_IDS`), `core/models_manager.py` (`CANONICAL_V2_ROLES`, `.bludai_roles.json`), `core/graph.py`, `nodes/{supervisor,worker,verifier}.py`, and `tools/{registry,lead_tools}.py`.
  - No `agents/<id>/` directory, `backend/bludai/schemas/`, or `backend/bludai/engine/` exist yet.
- **Note:** Re-run baseline checks cleanly if any workspace edits landed after `2026-12-08` before starting Step 1.

---

## Step 1 — Schemas, Tool Privilege Registry & Dynamic Handoff Factory

- **Status:** PASS (`2026-12-09`)

### Commands & Observed Results
| Check | Command | Exit Code | Result |
| :--- | :--- | :--- | :--- |
| Schema & Handoff tests | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest tests.test_engine_schemas -v` | `0` | **PASS** — `Ran 11 tests in 0.014s — OK` (`TestAgentConfigSchema`: 4, `TestExecutionContracts`: 2, `TestToolPrivilegeRegistry`: 2, `TestHandoffFactory`: 3) |
| Full backend suite | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest discover -s tests -v` | `0` | **PASS** — `Ran 55 tests in 18.371s — OK` (`44` existing + `11` new Step 1 tests; `0` failures, `0` errors) |
| Eval harness dry-run | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe evals\run_research_evals.py --dry-run` | `0` | **PASS** — `15` prompts validated across `5` categories (`3` each) |
| Graphify update | `cd d:\Bludai; graphify update .` | `0` | **PASS** — AST graph updated cleanly |
| `.gitignore` & status audit | `cd d:\Bludai; git status --short; git check-ignore -v backend/.env backend/.bludai_settings.json backend/.bludai_roles.json backend/.bludai_agents.json backend/eval_results.json web-ui/dist graphify-out` | `0` | **PASS** — Only intended Step 1 files + `docs/agent-engine/` present; all secrets/runtime configs/build outputs ignored |

### Bugs, Edge Cases & Fix Recommendations
- **Edge cases verified & handled proactively in Step 1:**
  - `AGENT_ID_RE` capped at 52 chars (`^[a-z][a-z0-9_]{1,51}$`) so `delegate_to_<id>` never exceeds OpenAI's 64-character function-name limit.
  - `LLMConfig` converts empty strings (`""` / whitespace) on `reasoning_effort` and `fallback_model` to `None` so JSON/UI form blanks never trip `Literal` validation or send empty parameters upstream.
  - `parse_handoff_tool_calls()` accepts legacy `output_format` arg alias mapped to `expected_output` for open-model tolerance while still enforcing strict `allowed_subagents` whitelisting.
- **Note for Step 2 / Step 6 (Low / Info):**
  - `save_plan` is now registered in `ALL_TOOLS` / `TOOL_METADATA` with `"privilege": "planning"` (`15` total registered tools). In Step 2 (`guardrails.py`) and Step 6 (`AgentWorkplaceModal.jsx`), keep `save_plan` badge/privilege display clear so supervisors with `require_plan_first != "never"` receive planning tools only during the `PLANNING` phase rather than relying on manual user selection.
- **No P0/P1/P2 failures observed in Step 1.**

---

## Step 2 — Guardrails, Hybrid Bundle Loader, Legacy Migrator & Default `agents/`

- **Status:** PASS (`2026-12-10`)

### Commands & Observed Results
| Check | Command | Exit Code | Result |
| :--- | :--- | :--- | :--- |
| Loader, Cycle & Validation tests | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest tests.test_engine_loader -v` | `0` | **PASS** — `Ran 7 tests in 0.423s — OK` (`default agents/`, schema/mismatch, privilege guard, self & 3-node DFS cycles, placeholders, atomic save/rollback + delete guard + reset, legacy JSON migration) |
| Full backend suite | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest discover -s tests -v` | `0` | **PASS** — `Ran 62 tests in 14.991s — OK` (`55` prior + `7` new Step 2 tests; `0` failures, `0` errors) |
| Eval harness dry-run | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe evals\run_research_evals.py --dry-run` | `0` | **PASS** — `15` prompts validated across `5` categories (`3` each) |
| Graphify update | `cd d:\Bludai; graphify update .` | `0` | **PASS** — AST graph updated cleanly |
| `.gitignore` & status audit | `cd d:\Bludai; git status --short; git check-ignore -v backend/.env backend/.bludai_settings.json backend/.bludai_roles.json backend/.bludai_agents.json backend/.bludai_agents_migrated.json backend/eval_results.json web-ui/dist graphify-out agents/lead_orchestrator/config.json` | `0` | **PASS** — Only `agents/`, `backend/bludai/engine/`, `backend/tests/test_engine_loader.py`, and `docs/agent-engine/` present; `.bludai_agents_migrated.json` & all secrets/runtime files ignored |

### Bugs, Edge Cases & Fix Recommendations
- **Edge cases verified & handled proactively in Step 2:**
  - `render_prompt_template()` runs a single-pass regex outside fenced/inline code so literal `{json}` braces never trigger `str.format()` errors and user/memory strings containing `{{workspace_name}}` are never recursively double-interpolated.
  - `save_agent_bundle()` re-reads staged bytes from disk and validates the full workspace DAG before `os.replace`, with automatic backup restoration if the Windows NTFS swap throws an `OSError`.
  - `migrate_legacy_configs()` ignores retired `ag/gemini-3.*` model strings via `is_deprecated_model()`, filters unknown legacy tools via `is_known_tool()`, neutralizes unknown legacy `{{...}}` braces in custom prompts, keeps `llm.temperature=None`, and writes an ignored `.bludai_agents_migrated.json` marker for one-time idempotency.
- **Note for Step 3 / Step 4 (Low / Info):**
  - `agents/lead_orchestrator/prompt.md` uses `{{active_roster}}`, `{{current_plan}}`, `{{session_artifacts}}`, `{{semantic_memory}}`, `{{long_term_facts}}`, `{{skills_prompt}}`, `{{user_instructions}}`, and `{{project_rules}}`. Step 3's `AgentRuntime` should populate those keys cleanly (and collapse extra blank lines when optional sections like `skills_prompt` are empty).
- **No P0/P1/P2 failures observed in Step 2.**

---

## Step 3 — Context Manager, LLM Client & Unified `AgentRuntime`

- **Status:** PASS (`2026-12-11`)

### Commands & Observed Results
| Check | Command | Exit Code | Result |
| :--- | :--- | :--- | :--- |
| Runtime State Machine tests | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest tests.test_agent_runtime -v` | `0` | **PASS** — `Ran 7 tests in 4.376s — OK` (`llm_client` nullable temp/effort/fallback, `PLANNING` tool gating, `"adaptive"` fast-path, LangGraph `require_human_approval` interrupt/resume, 3-level `Lead -> Sub-Supervisor -> Worker` + depth cap, fallback failover + `FALLBACK` exhaustion, auto artifact offloading) |
| Full backend suite | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest discover -s tests -v` | `0` | **PASS** — `Ran 69 tests in 12.955s — OK` (`62` prior + `7` new Step 3 tests; `0` failures, `0` errors) |
| Eval harness dry-run | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe evals\run_research_evals.py --dry-run` | `0` | **PASS** — `15` prompts validated across `5` categories (`3` each) |
| Graphify update | `cd d:\Bludai; graphify update .` | `0` | **PASS** — AST graph updated cleanly |
| `.gitignore` & status audit | `cd d:\Bludai; git status --short; git check-ignore -v backend/.env backend/.bludai_settings.json backend/.bludai_roles.json backend/.bludai_agents.json backend/.bludai_agents_migrated.json backend/eval_results.json web-ui/dist graphify-out` | `0` | **PASS** — Only intended Step 3 files present; all secrets/runtime configs/build outputs ignored |

### Bugs, Edge Cases & Fix Recommendations
- **Edge cases verified & handled proactively in Step 3:**
  - Verified against `langchain-openai 1.8.7` that passing `reasoning_effort` inside `model_kwargs` emits a `UserWarning` and drops the parameter; passing `reasoning_effort` directly on `ChatOpenAI(**kwargs)` is warning-free and preserves `reasoning_effort` cleanly.
  - Used deterministic default `run_id = f"root_{bundle.id}"` (or `payload.task_id`) as the `_paused_runtime_state` cache key so LangGraph `Command(resume=...)` re-entry hits the cached pause state without repeating the planning LLM turn or duplicating side effects.
  - Replaced hardcoded `"create_file"` / `"replace_content"` loop-breaker resets with `is_execution_tool(t_name)` from `tools/registry.py`.
- **Note for Step 4 (Low / Info):**
  - `AgentRuntime.run_agent(..., defer_delegation=True)` already exposes `pending_delegations: List[Tuple[str, TaskPayload]]`, allowing Step 4's `graph.py` to keep top-level parallel LangGraph `Send()` fan-out while letting nested sub-supervisors run recursively inside `AgentRuntime.execute_task()`.
- **No P0/P1/P2 failures observed in Step 3.**

---

## Step 4 — Graph & Node Cutover + Compatibility Shims

- **Status:** PASS (`2026-12-12`)

### Commands & Observed Results
| Check | Command | Exit Code | Result |
| :--- | :--- | :--- | :--- |
| Step 4 Graph Cutover tests | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest tests.test_graph_cutover -v` | `0` | **PASS** — `Ran 4 tests in 4.371s — OK` (`parallel delegate_to_* + nullable temp verifier`, `custom sub-supervisor + worker zero-Python recursion`, `require_plan_first='always' + plan_approval interrupt/resume`, `no hardcoded constants + dynamic /models & /ask`) |
| Full backend regression | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest discover -s tests -v` | `0` | **PASS** — `Ran 73 tests in 14.183s — OK` (`69` prior + `4` new Step 4 tests; `0` failures, `0` errors) |
| Eval harness dry-run | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe evals\run_research_evals.py --dry-run` | `0` | **PASS** — `15` prompts validated across `5` categories (`3` each) |
| Graphify update | `cd d:\Bludai; graphify update .` | `0` | **PASS** — AST graph updated cleanly |
| `.gitignore` & status audit | `cd d:\Bludai; git status --short; git check-ignore -v backend/.env backend/.bludai_settings.json backend/.bludai_roles.json backend/.bludai_agents.json backend/.bludai_agents_migrated.json backend/eval_results.json web-ui/dist graphify-out` | `0` | **PASS** — Only intended Step 4 files + `docs/agent-engine/` modified; `.env`, `.bludai*`, `eval_results.json`, `web-ui/dist`, and `graphify-out/` remain excluded |

### Bugs, Edge Cases & Fix Recommendations
- **Real issues caught on first test run and fixed cleanly in Step 4:**
  1. **`MagicMock(side_effect=fn)` signature inspection in `llm_client._call_client_factory()`:** `inspect.signature(MagicMock)` reports `(*args, **kwargs)` even when `side_effect` only accepts `(role, model_id, temperature)`, causing `TypeError: unexpected keyword argument 'reasoning_effort'` on 4 existing Phase 2/3 tests. Fixed by unwrapping callable `getattr(factory, "side_effect", None)` before `inspect.signature()`.
  2. **Per-turn `bind_tools()` recreation inside `AgentRuntime` ReAct loops:** Re-instantiating `ChatOpenAI` and calling `bind_tools()` on every turn inside `run_agent()` wasted connection pools and broke stateful `FakeLLM.bind_tools()` mocks (`test_phase1_foundation.test_worker_does_not_double_truncate_read_file`). Fixed by adding `runnable_cache` to `invoke_with_fallback()` (reusing healthy primary runnables across turns within a run while evicting on any error so retries still rebuild fresh clients).
  3. **Fail-open post-processor retry policy:** Set `agents/citation_verifier/config.json` `guardrails.max_retries_per_task` from `1` to `0` so the lightweight verifier fails open immediately without doubling latency (still allowing `fallback_model` failover if configured).
  4. **Evolved legacy test mocks updated (documented explicitly per Step 4 spec):** `test_phase2_orchestrator.test_09` and `test_phase3_server.test_10`, `test_11` (part 6), and `test_12` (part 1) previously monkeypatched removed `AGENTS_FILE`/`ROLES_FILE` globals; updated them to test the exact same v1->v2 migration, `/api/roles` sync, and live-model self-healing invariants against isolated `AgentLoader` + `migrate_legacy_configs()` temp directories.
- **Note for Step 5 (Low / Info):**
  - `AgentManager.get_all_agents()` now returns all loaded bundles from `agents/` (including `lead_orchestrator` and `citation_verifier`) and exposes hybrid fields alongside legacy keys. In Step 5, `api/agents_router.py` will expose full `AgentConfig` + `prompt_md` CRUD and `/api/agents/validate` with structured 422 issues, and `api/server.py` will simplify `/api/roles` to delegate directly to `AgentLoader` / `ModelsManager`.
  - Local repo workspace has legacy `backend/.bludai_agents.json` containing 3 custom agents (`sitearchitect`, `stylistengineer`, `scriptmaster`); `AgentManager` intentionally does NOT auto-run `migrate_legacy_configs()` on Python module import so tests and imports never mutate tracked `agents/` files unexpectedly.
- **No P0/P1/P2 failures observed in Step 4.**

---

## Step 5 — Backend-to-UI API Contract (`agents_router.py` & `server.py`)

- **Status:** PASS (`2026-12-14`)

### Commands & Observed Results
| Check | Command | Exit Code | Result |
| :--- | :--- | :--- | :--- |
| Server / API tests (`test_phase3_server`) | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest tests.test_phase3_server -v` | `0` | **PASS** — `Ran 14 tests in 9.984s — OK` (`12` prior + `2` new Step 5 tests covering `/api/agents*`, `/api/tools`, `/api/roles`, nullable `temperature`, and SSE stream/resume parity) |
| Full backend regression | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest discover -s tests -v` | `0` | **PASS** — `Ran 75 tests in 15.050s — OK` (`73` prior + `2` new Step 5 tests; `0` failures, `0` errors) |
| Eval harness dry-run | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe evals\run_research_evals.py --dry-run` | `0` | **PASS** — `15` prompts validated across `5` categories (`3` each) |
| Graphify update | `cd d:\Bludai; graphify update .` | `0` | **PASS** — AST graph updated cleanly |
| `.gitignore` & status audit | `cd d:\Bludai; git status --short; git check-ignore -v backend/.env backend/.bludai_settings.json backend/.bludai_roles.json backend/.bludai_agents.json backend/.bludai_agents_migrated.json backend/eval_results.json web-ui/dist graphify-out` | `0` | **PASS** — Only intended Step 5 files (`agents_router.py`, `server.py`, `state.py`, `test_phase3_server.py`) + `docs/agent-engine/` modified; all secrets/runtime configs/build outputs excluded |

### Bugs, Edge Cases & Fix Recommendations
- **Edge cases verified & handled proactively in Step 5:**
  - Static routes `POST /api/agents/validate` and `POST /api/agents/reset` are declared ahead of `GET/PUT/DELETE /api/agents/{agent_id}` so FastAPI never misroutes static subpaths into `{agent_id}`.
  - Payload normalization supports canonical `{config, prompt_md}`, flat hybrid payloads, and legacy pre-Step-6 UI payloads (including partial `PUT` toggles like `{"enabled": false}`), while explicitly preserving `null` values (`temperature: null`, `reasoning_effort: null`, `fallback_model: null`) so users can clear overrides back to upstream defaults.
  - `GET /api/agents` returns both structured `AgentConfig` sections (`llm`, `planning_policy`, `guardrails`, `capabilities`, `context_policy`, `ui`), `prompt_md`, `allowed_placeholders`, and flat legacy aliases (`system_prompt`, `tools`, `model`, `temperature`, `icon`, `color`, `is_system`) so the existing Web UI continues functioning cleanly until Step 6 upgrades it.
- **Note for Step 6 (Low / Info):**
  - `AgentWorkplaceModal.jsx` can now consume `GET /api/agents` (`data` + `allowed_placeholders`), `GET /api/tools` (`privilege`), `GET /api/agents/{id}/files`, real-time `POST /api/agents/validate` (`422` structured `issues`), `POST/PUT/DELETE /api/agents`, and non-destructive `POST /api/agents/reset` directly.
  - `SettingsModal.jsx` receives `LeadAgent` and `Verifier` automatically from `GET /api/roles` alongside all workers and custom agents.
- **No P0/P1/P2 failures observed in Step 5.**

---

## Step 6 — Web UI Hybrid Agent Editor, Hierarchy Graph & Nullable Temperature

- **Status:** PASS (`2026-12-15`)

### Commands & Observed Results
| Check | Command | Exit Code | Result |
| :--- | :--- | :--- | :--- |
| Frontend lint | `Set-Location d:\Bludai\web-ui; npm run lint` | `0` | **PASS** — `oxlint`: `Found 0 warnings and 0 errors` (`100ms` across `31` files, `104` rules) |
| Frontend production build | `Set-Location d:\Bludai\web-ui; npm run build` | `0` | **PASS** — `vite v8.4.1`: `3720 modules transformed`, `0` warnings (`built in 454ms`; `AgentWorkplaceGraph` `28.07 kB`, `AgentWorkplaceModal` `61.22 kB`, `SettingsModal` `75.80 kB`) |
| Frontend unit tests | `Set-Location d:\Bludai\web-ui; node --test tests/thinkingParser.test.mjs` | `0` | **PASS** — `9/9` passed (`65.85ms`, `0` failures) |
| Frontend Playwright E2E | `Set-Location d:\Bludai\web-ui; node tests/e2e_phase4.mjs` | `0` | **PASS** — `ALL 9 PLAYWRIGHT E2E SCENARIOS PASSED WITH 0 PAGE/CONSOLE ERRORS!` (Scenarios `1..7` existing + Scenario `8` hybrid editor/validate/cycle/nullable temp/raw files/delete guard/non-destructive reset/hierarchy graph + Scenario `9` Settings unified roles & nullable temp note) |
| Contrast & copy hygiene audit | `contrast-check.py` (11 color pairs) + UTF-8 em-dash scan across 5 edited UI files | `0` | **PASS** — All edited foreground/background pairings >= `7.05:1` (`#71717a` `3.74:1` avoided); `EM_DASH_HITS=0` |
| Graphify update | `Set-Location d:\Bludai; graphify update .` | `0` | **PASS** — AST graph updated cleanly |
| `.gitignore` & status audit | `Set-Location d:\Bludai; git status --short; git check-ignore -v backend/.env backend/.bludai_settings.json backend/.bludai_roles.json backend/.bludai_agents.json backend/.bludai_agents_migrated.json backend/eval_results.json web-ui/dist graphify-out` | `0` | **PASS** — Only the 6 intended Step 6 `web-ui/` files + `docs/agent-engine/` modified; all secrets, runtime configs, `eval_results.json`, `web-ui/dist`, and `graphify-out/` remain excluded |

### Bugs, Edge Cases & Fix Recommendations
- **Real issues caught during Step 6 verification and fixed before completion:**
  1. **`oxlint` `react(set-state-in-effect)` warning in `AgentWorkplaceModal.jsx`:** Initial `loadWorkplaceData()` helper invoked `setIsLoading(true)` synchronously inside `useEffect`. Refactored initial load into a cancellable `Promise.all` effect driven by a `reloadTick` counter while moving `setIsLoading(true)` into the explicit `handleRetryLoad` click handler (`0` lint warnings).
  2. **CamelCase auto-slugification in `slugifyAgentId()`:** Initial regex only lowercased before replacing separators, turning `"SubLead"` into `"sublead"` instead of `"sub_lead"`. Added CamelCase boundary splitting prior to `.toLowerCase()` so `"SubLead"` -> `"sub_lead"` and `"SecurityAuditor"` -> `"security_auditor"`.
  3. **Debounced validation race condition against `DELETE` / `POST` / `PUT` errors in `AgentEditorForm`:** Changing a field and clicking `Delete` or `Save` within 320ms allowed a pending debounced `/api/agents/validate` call to resolve after the mutation's HTTP `422` response (`SUBAGENT_DEPENDENCY`) and overwrite `validationState` back to `valid`. Fixed via `cancelPendingValidation()` clearing both `validateTimerRef` and `validateAbortRef` on submit, delete, manual validate, and unmount, plus clearing stale validation state prior to `DELETE`.
  4. **WCAG AA contrast failure on `#71717a` (`text-zinc-500`) over `#14161d`:** `contrast-check.py` measured `3.74:1` (FAIL for normal text). Upgraded readable labels/hints in edited components to `text-zinc-400` (`#a1a1aa`, `7.05:1` PASS) or brighter.
- **Note for Step 7 (Low / Info):**
  - `web-ui/tests/e2e_phase4.mjs` validates the frontend against a deterministic mock API implementing the Step 5 contract; Step 7 will execute the live end-to-end check against running 9Router (`localhost:20128`) + FastAPI (`localhost:8000`) + Vite (`localhost:5173`) verifying custom UI-created agent persistence and delegation with zero Python edits.
- **No P0/P1/P2 failures observed in Step 6.**

---

## Step 7 — Legacy Cleanup, Live Integration Check & Doc/Graph Sync

- **Status:** PASS (`2026-12-18`)

### Commands & Observed Results
| Check | Command | Exit Code | Result |
| :--- | :--- | :--- | :--- |
| Residual legacy import scan | `Get-ChildItem -Path backend -Recurse -Include *.py \| Select-String -Pattern "bludai\.nodes\.(supervisor\|worker\|verifier)\|from \.\.nodes\.(supervisor\|worker\|verifier)"` | `0` | **PASS** — `0` residual references; `backend/bludai/nodes/` retains only `extractor.py` |
| Full backend suite | `Set-Location d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest discover -s tests -v` | `0` | **PASS** — `Ran 75 tests in 12.085s — OK` (`0` failures, `0` errors across all 8 test modules) |
| Eval harness dry-run | `Set-Location d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe evals\run_research_evals.py --dry-run` | `0` | **PASS** — `15` prompts validated across `5` categories (`3` each) |
| Frontend full suite | `Set-Location d:\Bludai\web-ui; npm run lint; npm run build; node --test tests/thinkingParser.test.mjs; node tests/e2e_phase4.mjs` | `0` | **PASS** — `oxlint`: `0` warnings / `0` errors (`122ms`); `vite build`: `0` warnings (`788ms`, `3720` modules); `thinkingParser.test.mjs`: `9/9` (`72.6ms`); `e2e_phase4.mjs`: `9/9` Playwright E2E scenarios passed with `0` page/console errors |
| Graphify update | `Set-Location d:\Bludai; graphify update .` | `0` | **PASS** — AST knowledge graph synchronized after deleting `nodes/{supervisor,worker,verifier}.py` |
| Live 9Router + FastAPI + Vite UI custom-agent E2E | `Set-Location d:\Bludai\web-ui; node ".../scratch/live_step7_smoke.mjs"` (starts live `9router --no-browser --skip-update --port 20128`, `uvicorn bludai.api.server:app --port 8000`, `vite --port 5173`, drives Chromium at `http://localhost:5173/`) | `0` | **PASS** — 9Router loaded `76` raw models (`72` chat models exposed, `active_model=ag/gemini-4-hydrogen-high`); UI badge displayed `"72 Models"`; created `LiveEchoInspector` (`agents/live_echo_inspector/{config.json,prompt.md}`, `temperature: null`) purely in UI; wired under `lead_orchestrator`; live chat turn delegated to `sub_1_live_echo_inspector_6bba59` via `delegate_to_live_echo_inspector`, invoked `read_file` on `README.md:L1-L5`, returned `# Bludai AI Ecosystem` + `LIVE_CUSTOM_AGENT_OK` with Citation Verifier footer (`17.06s`, `19,746` total tokens, `0` page/console errors); restored built-ins, deleted temp bundle & session, and stopped all processes cleanly |
| `.gitignore` & status audit | `Set-Location d:\Bludai; git status --short; git check-ignore -v backend/.env backend/.bludai_settings.json backend/.bludai_roles.json backend/.bludai_agents.json backend/.bludai_agents_migrated.json backend/eval_results.json web-ui/dist graphify-out` | `0` | **PASS** — Only intended Step 7 cleanup/doc files modified (`README.md`, `docs/testing/TESTING_SCENARIOS.md`, `backend/bludai/core/graph.py`, deleted `nodes/{supervisor,worker,verifier}.py`, 4 test files, and `docs/agent-engine/`); `agents/` clean (`6` built-in bundles); all secrets/runtime configs/build outputs/graphify-out excluded |

### Final Audit & Fix Recommendations
- **Real issues caught & fixed during Step 7:**
  1. **Store patch target after removing `nodes/supervisor.py`:** `AgentRuntime._gather_lead_context()` imports `get_store` lazily from `bludai.core.memory` rather than binding a top-level attribute on `bludai.engine.runtime`. Updated `test_phase2_orchestrator.test_06` and `test_phase3_server.test_06` to patch `bludai.core.memory.get_store` alongside `bludai.core.graph.get_store` (`75/75` passed).
- **Low-priority follow-up observations (P2 / non-blocking):**
  1. **Windows CRLF normalization on `POST /api/agents/reset`:** When `reset_builtin_agents()` falls back to `git show HEAD:agents/<id>/<file>`, Git emits LF bytes, which can show CRLF-only `M` diffs in `git status` on Windows checkouts with `core.autocrlf=true` (zero semantic diff). Adding a `.gitattributes` rule (`agents/** text eol=lf`) or preserving OS newline style in `loader.py` would prevent noisy line-ending diffs on Windows after invoking Reset Built-ins.
  2. **Legacy local runtime file (`backend/.bludai_agents.json`):** Remains safely gitignored on disk; users who want to import legacy custom v1 agents (`sitearchitect`, `stylistengineer`, `scriptmaster`) into `agents/` can run `bludai.engine.migrator.migrate_legacy_configs()` explicitly.
- **Migration Complete:** All 7 steps of [plan_agent.md](plan_agent.md) verified PASS with zero P0/P1 failures.
