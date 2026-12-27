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

- **Status:** `[UI]` PASS

### Commands & Observed Results
| Scope | Check | Command | Exit Code | Result |
| :--- | :--- | :--- | :--- | :--- |
| `[UI]` | WCAG AA contrast check | `python "C:\Users\harla\.gemini\config\plugins\anti-slop\skills\antislop-human\contrast-check.py"` on `#e2e8f0/#14161d`, `#a1a1aa/#14161d`, `#a5f3fc/#162a35`, `#f4f4f5/#272935` | `0` | **PASS** — `14.66:1`, `7.05:1`, `11.88:1`, `13.13:1` (all PASS normal `4.5:1` and large `3.0:1`) |
| `[UI]` | Frontend lint | `Set-Location d:\Bludai\web-ui; npm run lint` | `0` | **PASS** — `Found 0 warnings and 0 errors.` (`73ms` on `31` files, `104` rules) |
| `[UI]` | Frontend production build | `Set-Location d:\Bludai\web-ui; npm run build` | `0` | **PASS** — `✓ 3720 modules transformed`, `✓ built in 390ms` |
| `[UI]` | Frontend unit tests | `Set-Location d:\Bludai\web-ui; node --test tests/thinkingParser.test.mjs` | `0` | **PASS** — `tests 9, pass 9, fail 0` (`58.20ms`) |
| `[UI]` | Frontend Playwright E2E | `Set-Location d:\Bludai\web-ui; node tests/e2e_phase4.mjs` | `0` | **PASS** — `ALL 10 PLAYWRIGHT E2E SCENARIOS PASSED WITH 0 PAGE/CONSOLE ERRORS!` (`19s`, includes Step 1 Scenario 10 + enhanced Scenarios 2 & 8) |
| `[UI]` | Knowledge graph sync | `Set-Location d:\Bludai; graphify update .` | `0` | **PASS** — `graphify-out/` updated |
| `[UI]` | `.gitignore` & working tree audit | `git status --short; git check-ignore -v backend/.env backend/.bludai_settings.json graphify-out/graph.json web-ui/dist` | `0` | **PASS** — Only intended `web-ui/` files (plus `docs/ui-polish/`) modified; secrets, runtime `.bludai_settings.json`, `graphify-out/`, and `web-ui/dist` confirmed ignored; `0` changes in `backend/` |
| `[UI]` | Live Chrome DevTools visual check | `chrome-devtools` `navigate_page` (`http://localhost:5173/?view=graph`) + `take_screenshot` on topology & Settings `<Select>` popover | `0` | **PASS** — Verified single top-header `Telemetry` toggle, unclipped `Workplace Active` on bottom bar, clean Tier-0 `LeadAgent -> Verifier` dashed edge above 4 evenly spaced worker cards with zero title truncation, and opaque `#14161d` `<Select>` popover in `SettingsModal` |

### Bugs, Edge Cases & Fix Recommendations
- **`[UI]` E2E port collision fixed (`web-ui/tests/e2e_phase4.mjs`):** Running `node tests/e2e_phase4.mjs` while the live FastAPI dev backend was listening on `127.0.0.1:8000` initially failed with `EADDRINUSE`. Fixed in `e2e_phase4.mjs` by adding `listenWithFallback(backend, API_PORT)` and a Playwright `addInitScript` fetch redirect when an alternate ephemeral port is used, keeping the live dev backend untouched.
- **`[UI]` Remaining undefined BoardUI tokens in other base primitives (P2 — tracked for Step 3 / Step 4):** `input.tsx`, `textarea.tsx`, `label.tsx`, `hint-text.tsx`, `switch.tsx`, `switch-card.tsx`, and `badge.tsx` still contain legacy BoardUI utility names (`text-text-primary`, `bg-background-primary-default`, `border-border-button-default`). These are untouched in Step 1 to stay strictly scoped; `switch.tsx` contrast and Settings/Editor controls will be addressed in UI Steps 3 and 4.
- **`[UI]` Untracked `docs/ui-polish/plan_ui_polish.md` note:** `git status --short` shows `?? docs/ui-polish/plan_ui_polish.md` (already untracked prior to UI Step 1). When staging for commit, stage only `web-ui/` + `docs/ui-polish/update_ui_polish.md` + `docs/ui-polish/result_ui_polish.md` (unless the user wants `plan_ui_polish.md` committed too).

---

## Step 2 — Live Model Ping / Connection Test

- **Status:** `[BE]` PASS | `[BE-2]` PASS | `[UI]` PASS

### Commands & Observed Results
| Scope | Check | Command | Exit Code | Result |
| :--- | :--- | :--- | :--- | :--- |
| `[BE]` | Full backend unittest suite | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest discover -s tests -v` | `0` | **PASS** — `Ran 76 tests in 11.625s — OK` (`test_15_models_test_endpoint_contract_security_and_medium_tags` included, `0` failures, `0` errors) |
| `[BE]` | Live `POST /api/models/test` & `422` security smoke (`http://127.0.0.1:8000` -> 9Router `:20128`) | Python `urllib.request` probe against running FastAPI (`uvicorn bludai.api.server:app --host 127.0.0.1 --port 8000`) | `0` | **PASS** — `ag/gemini-4-hydrogen`: `HTTP 200`, `{"status": "ok", "latency_ms": 4355, "http_status": 200, "message": "OK (4355ms): pong! How can I help you today?"}`; `ag/nonexistent-model-xyz`: `HTTP 200`, `{"status": "error", "latency_ms": 2754, "http_status": 503, ...}`; `ag/gemini-3.8-flash`: `HTTP 200`, `{"status": "error", "latency_ms": 2321, "http_status": 503, ...}`; `{"model": ""}`: `HTTP 422`; `{"model": "ag/gemini-4-hydrogen", "base_url": "http://169.254.169.254/latest/meta-data"}`: `HTTP 422` (`extra_forbidden`) |
| `[BE]` | Live `GET /api/models` `"Medium"` tag check | Python `urllib.request` `GET http://127.0.0.1:8000/api/models?refresh=true` | `0` | **PASS** — `72` models (`router_online=True`), tag counts: `{'High': 20, 'Medium': 10, 'Fast': 42}`; verified `ag/gemini-4-hydrogen-medium`, `ag/gemini-4-carbon-medium`, `ag/gemini-4-argon-medium`, `ag/gemini-4-neon-medium`, `ag/gemini-3.8-flash-medium`, `ag/gemini-3.7-flash-medium` all tagged `"Medium"` |
| `[BE-2]` | Root-cause loopback latency measurement | Python `socket.getaddrinfo` + `urllib.request.urlopen` on `http://localhost:20128/v1/models` vs `http://127.0.0.1:20128/v1/models` | `0` | **CONFIRMED** — `localhost` resolved `[AF_INET6 '::1', AF_INET '127.0.0.1']` and took `3520ms` (> previous `3.5s` timeout), while `127.0.0.1` took `994ms` |
| `[BE-2]` | Full backend unittest suite (post-hardening) | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest discover -s tests -v` | `0` | **PASS** — `Ran 77 tests in 7.944s — OK` (`test_16_be_hardening_local_url_batch_ping_guardrail_and_fleet_order` included, `0` failures, `0` errors) |
| `[BE-2]` | Live cold-start `GET /api/models`, `POST /api/models/test-batch`, `GET /api/agents` ordering & `422` guardrail smoke | Python `urllib.request` against restarted `uvicorn` on `http://127.0.0.1:8000` (9Router `:20128`) | `0` | **PASS** — Cold `GET /api/models` (no `?refresh=true`): `HTTP 200` (`1070ms`), `total=72`, `router_online=True`, `tags={'High': 20, 'Medium': 10, 'Fast': 42}`; `POST /api/models/test-batch` (`["ag/gemini-4-hydrogen", "ag/gemini-3.8-flash"]`): `HTTP 200` (`1691ms` total: `ag/gemini-4-hydrogen` `ok` `1522ms`, `ag/gemini-3.8-flash` `error` `563ms` `http_status=503`); `GET /api/agents` order: `lead_orchestrator` -> `codebase_explorer`, `coder`, `code_reviewer`, `researcher` -> `citation_verifier`; `POST /api/agents/validate` with `citation_verifier` in `allowed_subagents`: `HTTP 422` (`['INVALID_SUBAGENT_TARGET']`) |
| `[BE-2]` | Knowledge graph sync | `cd d:\Bludai; graphify update .` | `0` | **PASS** — `graphify-out/` refreshed |
| `[BE-2]` | `.gitignore` & working tree audit | `git status --short; git check-ignore -v backend/.env backend/.bludai_settings.json backend/.bludai_roles.json backend/.bludai_agents.json graphify-out/graph.json` | `0` | **PASS** — Only 7 intended `backend/` files (plus `docs/ui-polish/` logs) modified; secrets, runtime `.bludai*`, and `graphify-out/` confirmed ignored; `0` changes in `web-ui/` |
| `[UI]` | WCAG AA badge contrast check | `python "C:\Users\harla\.gemini\config\plugins\anti-slop\skills\antislop-human\contrast-check.py"` on `#6ee7b7/#11241f`, `#fda4af/#29141a`, `#7dd3fc/#132330`, `#fcd34d/#261f12` | `0` | **PASS** — `10.63:1`, `9.18:1`, `9.61:1`, `11.31:1` (all PASS normal `4.5:1` and large `3.0:1`) |
| `[UI]` | Frontend lint | `Set-Location d:\Bludai\web-ui; npm run lint` | `0` | **PASS** — `Found 0 warnings and 0 errors.` (`88ms` on `31` files, `104` rules) |
| `[UI]` | Frontend production build | `Set-Location d:\Bludai\web-ui; npm run build` | `0` | **PASS** — `✓ 3720 modules transformed`, `✓ built in 430ms` |
| `[UI]` | Frontend unit tests | `Set-Location d:\Bludai\web-ui; node --test tests/thinkingParser.test.mjs` | `0` | **PASS** — `tests 9, pass 9, fail 0` (`56.78ms`) |
| `[UI]` | Frontend Playwright E2E | `Set-Location d:\Bludai\web-ui; node tests/e2e_phase4.mjs` | `0` | **PASS** — `ALL 11 PLAYWRIGHT E2E SCENARIOS PASSED WITH 0 PAGE/CONSOLE ERRORS!` (`23s`, includes Step 2 Scenario 11 with mocked `POST /api/models/test`, bounded concurrency `<= 3`, `sessionStorage` persistence, focus tooltip, `ag · Gemini`, and `Medium` tag) |
| `[UI]` | Knowledge graph sync & `.gitignore` audit | `Set-Location d:\Bludai; graphify update .; git status --short; git check-ignore -v backend/.env backend/.bludai_settings.json graphify-out/graph.json web-ui/dist` | `0` | **PASS** — `graphify-out/` refreshed; only `web-ui/src/components/ModelSelector.jsx`, `web-ui/tests/e2e_phase4.mjs` (plus `docs/ui-polish/`) modified; `0` changes in `backend/` |
| `[UI]` | Live Chrome DevTools smoke check (`http://localhost:5173/` -> live `:8000` -> 9Router `:20128`) | `chrome-devtools` `navigate_page` + `evaluate_script` pinging `ag/gemini-4-hydrogen-medium` & `ag/gemini-3.8-flash` + `take_screenshot` | `0` | **PASS** — Dropdown stayed open on Ping; `ag/gemini-4-hydrogen-medium` displayed `ag · Gemini`, `MEDIUM`, and settled to `ok 4608ms`; `ag/gemini-3.8-flash` settled to `err 503` and focusing its badge rendered the floating tooltip (`Probe failed (HTTP 503 · 1661ms) — HTTP 503: [antigravity/gemini-3.8-flash] [404]...`) cleanly above the list without clipping |

### Bugs, Edge Cases & Fix Recommendations
- **`[BE-2]` Resolved P2 Windows `localhost` IPv6 (`::1`) timeout:** Confirmed empirically (`3520ms` on `localhost` vs `994ms` on `127.0.0.1`). Fixed via `normalize_local_url()` across all outbound 9Router calls (`settings_manager`, `models_manager`, `llm_client`). Cold `GET /api/models` now resolves in `1070ms` with `72` models on the very first hit, and single/batch model ping latencies dropped by >`2s` (`ag/gemini-4-hydrogen`: `4355ms -> 1522ms`; `ag/gemini-3.8-flash`: `2321ms -> 563ms`).
- **`[BE]` Observed upstream 9Router behavior (informational):** For unavailable/retired models (`ag/nonexistent-model-xyz`, `ag/gemini-3.8-flash`), 9Router returns HTTP `503` wrapping the upstream `[404] NOT_FOUND` error payload. `POST /api/models/test` and `POST /api/models/test-batch` preserve `http_status: 503` and surface the sanitized upstream detail cleanly for UI tooltips.
- **`[BE-2]` Note on running server & UI readiness:** Fresh `uvicorn bludai.api.server:app --host 127.0.0.1 --port 8000` is running with all `[BE]` and `[BE-2]` endpoints live (`POST /api/models/test`, `POST /api/models/test-batch`, canonical `GET /api/agents` ordering, `INVALID_SUBAGENT_TARGET` guardrail, and fast IPv4 loopback). No remaining backend blockers for UI Steps 2–4.
- **`[UI]` Caught & fixed during live Chrome smoke (`ModelSelector.jsx`):** Focusing an offscreen status badge inside the scrollable list caused the browser to scroll the row into view *after* `onFocus`, which initially triggered `onScroll` and cleared `activeTooltip`. Fixed by repositioning the tooltip via `positionTooltipFromAnchor` on `requestAnimationFrame` and `onScroll` (only dismissing if the anchor scrolls out of the scroll container). Re-verified in live Chrome screenshot and full Playwright E2E suite.

---

## Step 3 — Progressive-Disclosure Agent Editor Simplification

- **Status:** `[UI]` PASS

### Commands & Observed Results
| Scope | Check | Command | Exit Code | Result |
| :--- | :--- | :--- | :--- | :--- |
| `[UI]` | WCAG AA switch contrast check | `python "C:\Users\harla\.gemini\config\plugins\anti-slop\skills\antislop-human\contrast-check.py"` on `#059669/#14161d`, `#ffffff/#059669`, `#71717a/#14161d`, `#a1a1aa/#27272a` | `0` | **PASS** — `4.79:1`, `3.77:1`, `3.74:1`, `5.81:1` (all PASS WCAG 1.4.11 `>= 3.0:1` non-text contrast) |
| `[UI]` | Frontend lint | `Set-Location d:\Bludai\web-ui; npm run lint` | `0` | **PASS** — `Found 0 warnings and 0 errors.` (`81ms` on `31` files, `104` rules) |
| `[UI]` | Frontend production build | `Set-Location d:\Bludai\web-ui; npm run build` | `0` | **PASS** — `✓ 3720 modules transformed`, `✓ built in 397ms` |
| `[UI]` | Frontend unit tests | `Set-Location d:\Bludai\web-ui; node --test tests/thinkingParser.test.mjs` | `0` | **PASS** — `tests 9, pass 9, fail 0` (`53.99ms`) |
| `[UI]` | Frontend Playwright E2E | `Set-Location d:\Bludai\web-ui; node tests/e2e_phase4.mjs` | `0` | **PASS** — `ALL 11 PLAYWRIGHT E2E SCENARIOS PASSED WITH 0 PAGE/CONSOLE ERRORS!` (`20s`, covers collapsed `Advanced Settings`, zero premature `[EMPTY_PROMPT]` on `New Specialist`, `Verifier` excluded from `allowed_subagents`, error auto-expanding `Advanced Settings`, backtick-free Roster subtitle, high-contrast emerald switch fill, and full create -> validate -> save -> delete cycle) |
| `[UI]` | Knowledge graph sync & `.gitignore` audit | `Set-Location d:\Bludai; graphify update .; git status --short; git check-ignore -v backend/.env backend/.bludai_settings.json graphify-out/graph.json web-ui/dist` | `0` | **PASS** — `graphify-out/` refreshed; only `web-ui/src/components/AgentWorkplaceModal.jsx`, `web-ui/tests/e2e_phase4.mjs` (plus `docs/ui-polish/`) modified; secrets, runtime `.bludai_settings.json`, `graphify-out/`, and `web-ui/dist` confirmed ignored; `0` changes in `backend/` |

### Bugs, Edge Cases & Fix Recommendations
- **`[UI]` Caught during E2E verification (`e2e_phase4.mjs`):** Tailwind CSS v4 outputs `oklch(0.596 0.145 163.225)` for `bg-emerald-600` rather than `rgb(5, 150, 105)`; updated the E2E switch contrast assertion to accept both computed color spaces and re-ran full checks cleanly.
- **`[UI]` Note on local dev servers:** Ports `8000` and `5173` were not listening after the server restart (`Get-NetTCPConnection` returned empty); full headless Chromium verification ran via `vite preview` + local mock API inside `e2e_phase4.mjs`. Live browser visual verification across Steps 1–4 is scheduled in Step 4.

---

## Step 4 — Remaining Visual Polish, Fetch Cleanup & Live Final Check

- **Status:** `[UI]` PASS

### Commands & Observed Results
| Scope | Check | Command | Exit Code | Result |
| :--- | :--- | :--- | :--- | :--- |
| `[UI]` | WCAG AA contrast check | `python "C:\Users\harla\.gemini\config\plugins\anti-slop\skills\antislop-human\contrast-check.py"` on `#d4d4d8/#0d0e12`, `#a1a1aa/#0d0e12`, `#a1a1aa/#14161d`, `#d4d4d8/#1f222d`, `#22d3ee/#14161d` | `0` | **PASS** — `13.05:1`, `7.53:1`, `7.05:1`, `10.72:1`, `10.00:1` (all PASS WCAG AA normal `4.5:1` and non-text `3.0:1`) |
| `[UI]` | Full backend unittest suite (read-only verification) | `Set-Location d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest discover -s tests -v` | `0` | **PASS** — `Ran 77 tests in 11.197s — OK` (`0` failures, `0` errors; `backend/` untouched) |
| `[UI]` | Frontend lint | `Set-Location d:\Bludai\web-ui; npm run lint` | `0` | **PASS** — `Found 0 warnings and 0 errors.` (`110ms` on `31` files, `104` rules) |
| `[UI]` | Frontend production build | `Set-Location d:\Bludai\web-ui; npm run build` | `0` | **PASS** — `✓ 3720 modules transformed`, `✓ built in 536ms` |
| `[UI]` | Frontend unit tests | `Set-Location d:\Bludai\web-ui; node --test tests/thinkingParser.test.mjs` | `0` | **PASS** — `tests 9, pass 9, fail 0` (`74.88ms`) |
| `[UI]` | Frontend Playwright E2E | `Set-Location d:\Bludai\web-ui; node tests/e2e_phase4.mjs` | `0` | **PASS** — `ALL 12 PLAYWRIGHT E2E SCENARIOS PASSED WITH 0 PAGE/CONSOLE ERRORS!` (`28s`, includes Step 4 Scenario 12 covering Settings switches & uniform labels, sorted 6-agent Sidebar fold visibility, unclipped `Multi-Agent Workspace` breadcrumb, deduplicated `Lead Agent analyzing request...`, and `loading -> online` router badge) |
| `[UI]` | Knowledge graph sync | `Set-Location d:\Bludai; graphify update .` | `0` | **PASS** — `graphify-out/` refreshed |
| `[UI]` | `.gitignore` & working tree audit | `Set-Location d:\Bludai; git status --short; git check-ignore -v backend/.env backend/.bludai_settings.json graphify-out/graph.json web-ui/dist` | `0` | **PASS** — Only 10 intended `web-ui/` files (plus `docs/ui-polish/` logs) modified; secrets, runtime `.bludai_settings.json`, `graphify-out/`, and `web-ui/dist` confirmed ignored; `0` changes in `backend/` |
| `[UI]` | Vite dev (`React.StrictMode`) & visual screenshot inspection | Playwright Chromium at `1440×900` against `vite` dev server (`StrictMode` active) + local mock API, inspecting workspace & Settings tabs (`Agent & Rules`, `Connectivity & Search`, `Interface & Theme`) | `0` | **PASS** — `strictModeInitialStatus: "loading"`, `sawOfflineDuringLoad: false`, `0` console/page errors; visually verified sorted 6-agent `Active Fleet` fitting cleanly above fold, unclipped `Multi-Agent Workspace` breadcrumb, uniform uppercase `Connectivity & Search` labels, and crisp high-contrast emerald switches |

### Final Notes & Fix Recommendations
- **`[UI]` Caught & fixed during Step 4 E2E authoring (`e2e_phase4.mjs`):** (1) `SwitchTrack` uses `transition-colors duration-200`, so asserting computed `backgroundColor` immediately after click caught an intermediate `oklab(...)` transition color; updated Scenario 12a to wait for the settled OFF (`rgb(31, 34, 45)`) and ON emerald states. (2) Scenario 12d initially read `[data-testid="thinking-indicator"]` before the browser processed the streamed SSE `status` chunk (`Analyzing request...`); updated to wait for `Lead Agent analyzing request...` inside `thinking-indicator-status-row` before verifying single-occurrence count `=== 1`.
- **`[UI]` Note on live dev ports during Step 4:** Local ports `8000`, `5173`, and `20128` were not running during this session (`Get-NetTCPConnection` returned empty); visual and `React.StrictMode` double-mount verification ran cleanly via `vite` dev server + Playwright Chromium at `1440×900` (with screenshots saved strictly outside the repo in scratch artifacts).
- **`[UI]` Optional post-plan polish (P3):** Unused BoardUI primitives `web-ui/src/components/base/switch/switch-card.tsx` and `web-ui/src/components/base/badges/badge.tsx` (zero active imports in `web-ui/src/`) still contain legacy tokens; either delete them or update them if adopted later. Also `docs/ui-polish/plan_ui_polish.md` remains untracked (`??`) and is excluded from staging unless requested.
