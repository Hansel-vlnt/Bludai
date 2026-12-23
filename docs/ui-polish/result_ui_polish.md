# Bludai UI Polish, Model Ping & Editor Simplification — Results Log

Tracks real verification outputs, edge-case findings, and fix recommendations for [plan_ui_polish.md](plan_ui_polish.md).

**Rules:**
- Record **only** real outputs from commands/browser checks actually executed after the final edit of each step.
- Never fabricate or extrapolate unrun checks.

---

## Baseline Issues Observed (`2026-12-23` Live Browser Audit at `http://localhost:5173`)

- **Duplicate Telemetry toggle:** Present in both top header (`App.jsx:1377-1387`) and bottom status bar (`App.jsx:1840-1845`); bottom button collides with `Workplace Active` (`final_step_74.png`).
- **Mobile/tablet `<lg` drawer `z-50` occlusion:** `App.jsx` renders `{showSettings}` (`L1160`) and `{showWorkplace}` (`L1184`) before `{showMobileSidebar}` (`L1200`), all at `z-50`, and doesn't close the drawer when opening modals; `Manage` (`Sidebar.jsx:166`) opened the modal hidden behind the drawer.
- **Transparent Settings `<Select>` popover:** `menu-styles.ts:10` and `select.tsx:107` reference undefined BoardUI CSS classes (`bg-background-primary-default`, `border-border-button-default`, `bg-dropdown-item-hover-background`, `0` matches in `web-ui/src/index.css`).
- **Hierarchy graph overlap:** `AgentWorkplaceGraph.jsx:289` allows `158px` spacing while cards at `L925` are `w-[178px]` (`20px` guaranteed overlap); 5+ workers overflow horizontally; dashed `LeadAgent -> Verifier` edge passes behind cards; live `Fleet Graph` draws bottom-up and retains `1 Live Subagent` after completion.
- **Premature `[EMPTY_PROMPT]` 422 on `New Specialist`:** Auto-validation fires on blank form immediately.
- **No per-model ping/health check in `ModelSelector.jsx`:** 9Router lists `72` chat models including `ag/gemini-3.8-flash*` and `ag/gemini-3.7-flash*` whose upstream availability varies; `settings_manager.test_model_inference()` exists in backend (`L251`) but has no `/api/models/test` HTTP endpoint or UI ping control.
- **Overwhelming Agent Editor layout:** All schema sections render expanded linearly with skipped numbering (`1.` -> `3.`) in worker mode, `Verifier` (`post_processor`) appears inside `LeadAgent`'s `allowed_subagents`, raw JSON lines clip, and switches have weak active-state contrast.
- **Minor polish:** Literal backticks in Roster subtitle, `Semantic Code Search semantic_code_search` wrapping, mixed label styles in Settings `Connectivity & Search`, `Active Fleet` sidebar order putting `Verifier` above `LeadAgent`, duplicated `Lead Agent analyzing request...` while streaming, and initial `StrictMode` aborted fetch flash.

---

## Step 1 — Critical Live Bugs & Single Telemetry Toggle

- **Status:** Pending

### Commands & Observed Results
| Check | Command | Exit Code | Result |
| :--- | :--- | :--- | :--- |
| Frontend lint | `npm run lint` | - | - |
| Frontend build | `npm run build` | - | - |
| Frontend unit tests | `node --test tests/thinkingParser.test.mjs` | - | - |
| Frontend E2E | `node tests/e2e_phase4.mjs` | - | - |

### Bugs, Edge Cases & Fix Recommendations
- *(To be recorded by executing agent.)*

---

## Step 2 — Live Model Ping / Connection Test

- **Status:** `[BE]` PASS | `[FE]` Pending

### Commands & Observed Results
| Scope | Check | Command | Exit Code | Result |
| :--- | :--- | :--- | :--- | :--- |
| `[BE]` | Full backend unittest suite | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest discover -s tests -v` | `0` | **PASS** — `Ran 76 tests in 11.625s — OK` (`test_15_models_test_endpoint_contract_security_and_medium_tags` included, `0` failures, `0` errors) |
| `[BE]` | Live `POST /api/models/test` & `422` security smoke (`http://127.0.0.1:8000` -> 9Router `:20128`) | Python `urllib.request` probe against running FastAPI (`uvicorn bludai.api.server:app --host 127.0.0.1 --port 8000`) | `0` | **PASS** — `ag/gemini-4-hydrogen`: `HTTP 200`, `{"status": "ok", "latency_ms": 4355, "http_status": 200, "message": "OK (4355ms): pong! How can I help you today?"}`; `ag/nonexistent-model-xyz`: `HTTP 200`, `{"status": "error", "latency_ms": 2754, "http_status": 503, ...}`; `ag/gemini-3.8-flash`: `HTTP 200`, `{"status": "error", "latency_ms": 2321, "http_status": 503, ...}`; `{"model": ""}`: `HTTP 422`; `{"model": "ag/gemini-4-hydrogen", "base_url": "http://169.254.169.254/latest/meta-data"}`: `HTTP 422` (`extra_forbidden`) |
| `[BE]` | Live `GET /api/models` `"Medium"` tag check | Python `urllib.request` `GET http://127.0.0.1:8000/api/models?refresh=true` | `0` | **PASS** — `72` models (`router_online=True`), tag counts: `{'High': 20, 'Medium': 10, 'Fast': 42}`; verified `ag/gemini-4-hydrogen-medium`, `ag/gemini-4-carbon-medium`, `ag/gemini-4-argon-medium`, `ag/gemini-4-neon-medium`, `ag/gemini-3.8-flash-medium`, `ag/gemini-3.7-flash-medium` all tagged `"Medium"` |
| `[BE]` | Knowledge graph sync | `cd d:\Bludai; graphify update .` | `0` | **PASS** — `graphify-out/` refreshed |
| `[BE]` | `.gitignore` & working tree audit | `git status --short; git check-ignore -v backend/.env backend/.bludai_settings.json backend/.bludai_roles.json backend/.bludai_agents.json graphify-out/graph.json` | `0` | **PASS** — Only `backend/bludai/api/server.py`, `backend/bludai/core/settings_manager.py`, `backend/tests/test_phase3_server.py` (plus `docs/ui-polish/`) modified; secrets, runtime `.bludai*`, and `graphify-out/` confirmed ignored; `0` changes in `web-ui/` |
| `[FE]` | Frontend lint/build/unit/E2E | *(pending UI Agent)* | - | - |

### Bugs, Edge Cases & Fix Recommendations
- **`[BE]` Observed during live smoke (P2 — existing `models_manager.py`, out of Step 2 scope):** Immediately after restarting uvicorn, the first `GET /api/models` logged `[ModelsManager] Could not fetch models from http://localhost:20128/v1/models: timed out` and returned `total=0`, while `GET /api/models?refresh=true` immediately succeeded with `72` models. Likely caused on Windows by `localhost` resolving IPv6 `::1` first against a short `urllib` timeout before falling back to `127.0.0.1`. **Recommendation:** In a follow-up cleanup, either default `nine_router_base_url` to `http://127.0.0.1:20128/v1` or give `models_manager` a slightly higher timeout / IPv4 fallback so cold first loads never transiently return `0` models.
- **`[BE]` Observed upstream 9Router behavior (informational):** For unavailable/retired models (`ag/nonexistent-model-xyz`, `ag/gemini-3.8-flash`), 9Router returns HTTP `503` wrapping the upstream `[404] NOT_FOUND` error payload. `POST /api/models/test` preserves `http_status: 503` and surfaces the sanitized upstream detail cleanly for UI tooltips.
- **`[BE]` Note on running server:** Replaced the pre-existing non-reload uvicorn process (`PID 18624`) on `127.0.0.1:8000` with a fresh `uvicorn bludai.api.server:app --host 127.0.0.1 --port 8000` instance so live `POST /api/models/test` and `"Medium"` tags are active on `:8000`.

---

## Step 3 — Progressive-Disclosure Agent Editor Simplification

- **Status:** Pending

### Commands & Observed Results
| Check | Command | Exit Code | Result |
| :--- | :--- | :--- | :--- |
| Frontend lint | `npm run lint` | - | - |
| Frontend build | `npm run build` | - | - |
| Frontend unit tests | `node --test tests/thinkingParser.test.mjs` | - | - |
| Frontend E2E | `node tests/e2e_phase4.mjs` | - | - |

### Bugs, Edge Cases & Fix Recommendations
- *(To be recorded by executing agent.)*

---

## Step 4 — Remaining Visual Polish, Fetch Cleanup & Live Final Check

- **Status:** Pending

### Commands & Observed Results
| Check | Command | Exit Code | Result |
| :--- | :--- | :--- | :--- |
| Full backend suite | `python -m unittest discover -s tests -v` | - | - |
| Full frontend suite | `npm run lint; npm run build; node --test tests/thinkingParser.test.mjs; node tests/e2e_phase4.mjs` | - | - |
| Live browser verification | *(pending)* | - | - |
| Graphify update | `graphify update .` | - | - |

### Final Notes & Fix Recommendations
- *(To be recorded by executing agent.)*
