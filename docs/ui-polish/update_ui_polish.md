# Bludai UI Polish, Model Ping & Editor Simplification — Update Log

Chronological log of all changes made during [plan_ui_polish.md](plan_ui_polish.md).

**Logging Rule:** The executing agent MUST write all changed files, implementation details, verification snapshots, and commit messages here instead of summarizing changes in chat replies.

---

## Step 1 — Critical Live Bugs & Single Telemetry Toggle

- **Date:** 2026-12-23 (`[UI]`)
- **Status:** `[UI]` Complete, Verified & Pushed
- **Commit:** `[UI]` `Msg ui update`

### Changes Applied
- **`[UI]` `web-ui/src/App.jsx` [MODIFIED]:**
  - Kept ONLY the top-header Telemetry toggle (`data-testid="telemetry-toggle"`, `aria-pressed={showTelemetry}`), displaying a visible `Telemetry` / `Hide Telemetry` label from `md` up with high-contrast cyan active styling (`bg-cyan-500/15 border-cyan-400/40 text-cyan-200`, `focus-visible:outline-cyan-400`).
  - Removed the duplicate Telemetry button from the compact bottom ambient status bar (`data-testid="ambient-status-bar"`) and added `min-w-0` / `shrink-0` guards so `Workplace Active` (`data-testid="workplace-status-label"`) no longer clips.
  - Reordered `{showMobileSidebar}` before `{showSettings}` and `{showWorkplace}` at `z-40` (with Escape key dismissal and dialog semantics aligned with Modern Web Guidance `dialog` / `navigation-drawer` guidance) and routed `setShowSettings`, `setShowWorkplace`, and `handleEditAgent` through wrappers that close `showMobileSidebar` automatically so `<lg` drawer interactions never occlude modals.
  - Updated the Fleet Graph header badge (`data-testid="fleet-graph-status-badge"`) to distinguish active vs completed runs (`N Live Subagent(s)` when `running > 0`, `N Completed Subagent(s)` when `running === 0` and all completed, or `N Subagent(s)` otherwise).
- **`[UI]` `web-ui/src/components/Sidebar.jsx` [MODIFIED]:**
  - Added `type="button"`, `data-testid="sidebar-manage-fleet"`, improved contrast (`text-zinc-300`), and `focus-visible` ring on the `Manage` button next to `ACTIVE FLEET`.
- **`[UI]` `web-ui/src/components/SettingsModal.jsx` & `web-ui/src/components/AgentWorkplaceModal.jsx` [MODIFIED]:**
  - Elevated modal/drawer overlay layers from `z-50` to `z-[60]` so Settings, Workplace Roster, and Agent Editor overlays stack unambiguously above the `z-40` `<lg` navigation drawer.
- **`[UI]` `web-ui/src/components/base/dropdown/menu-styles.ts`, `web-ui/src/components/base/select/select.tsx`, & `web-ui/src/components/base/dropdown/dropdown.tsx` [MODIFIED]:**
  - Replaced undefined BoardUI classes (`bg-background-primary-default`, `border-border-button-default`, `bg-dropdown-item-hover-background`, `hover:bg-background-primary-hover`, `disabled:bg-background-primary-disabled`, `text-text-primary`, `text-text-secondary`, `text-text-tertiary`, `shadow-dropdown`, `rounded-2lg`, `text-body-*`) with explicit opaque dark-theme Tailwind classes (`bg-[#14161d]`, `border-white/[0.12]`, `hover:bg-[#1a1c26]`, `bg-white/[0.1]`, `text-zinc-100`/`text-zinc-200`, `z-[70]`) and trigger-matched popover width (`w-[var(--trigger-width)] min-w-[220px]`), fixing transparent `<Select>` popovers in Settings.
- **`[UI]` `web-ui/src/components/AgentWorkplaceGraph.jsx` [MODIFIED]:**
  - Widened hierarchy cards to `w-[216px]` (`HIERARCHY_CARD_WIDTH = 216`, `font-sans` display names) and enforced `HIERARCHY_MIN_SPACING = 248px` (`cardWidth + 32px >= cardWidth + 24px`), eliminating the `158px` vs `w-[178px]` horizontal overlap and preventing truncation on `LeadAgent`, `Verifier`, and `CodebaseExplorer`.
  - Placed post-processor nodes (`Verifier`) cleanly on Tier 0 to the right of Tier-0 supervisors with a horizontal Tier-0 dashed arrow (and outer-right-gutter fallback for cross-tier verification edges) so `LeadAgent -> Verifier` never passes behind worker cards.
  - Added exact virtual bounding-box centering + automatic fit-to-view scaling (`fitZoom`) plus non-passive horizontal wheel / `Shift+wheel` panning and zoom percentage readout so 5+ workers never clip horizontally.
  - Re-architected live `Fleet Graph` mode (`buildLiveTopDownLayout`) to top-down hierarchy (`Lead Orchestrator` Tier 0 -> parallel subagents Tier 1 with directional downward Bezier curves), unclipped `Lead Orchestrator` summary text (`whitespace-normal break-words`, `min-w-[248px] max-w-[360px]`), and updated post-run HUD text from `live parallel trace` / `0 running` to `completed parallel trace` / `N completed`.
- **`[UI]` `web-ui/tests/e2e_phase4.mjs` [MODIFIED]:**
  - Expanded Playwright E2E coverage to 10 scenarios verifying: single top-header Telemetry toggle & unclipped bottom status bar, opaque dark `<Select>` popover (`rgb(20, 22, 29)`) stacking above `SettingsModal`, non-overlapping/unclipped 4-worker and 5-worker hierarchy bounding boxes, zero title truncation (`LeadAgent`, `Verifier`, `CodebaseExplorer`), Tier-0 `LeadAgent -> Verifier` edge clearance above workers, top-down live `Fleet Graph` orientation with unclipped `Lead Orchestrator` summary and `Completed Subagents` post-run badge, and `<lg` (`900×800`) mobile drawer auto-dismissing when opening `Manage` / `Settings`.
  - Added graceful ephemeral port fallback (`listenWithFallback` + `page.addInitScript` fetch rewrite) when `127.0.0.1:8000` is already bound by a running dev backend.
- **`[UI]` Knowledge Graph & Contrast Check:**
  - Verified key dark-theme text/background pairings with WCAG AA contrast checker (`14.66:1`, `7.05:1`, `11.88:1`, `13.13:1` — all PASS >= `4.5:1`) and refreshed `graphify-out/` via `graphify update .`.

### Verification Snapshot
- **`[UI]` PASS** — `npm run lint`: `0 errors, 0 warnings` (`73ms`, exit `0`); `npm run build`: `built in 390ms` (exit `0`); `node --test tests/thinkingParser.test.mjs`: `9/9` passed (exit `0`); `node tests/e2e_phase4.mjs`: `10/10` scenarios passed with `0` page/console errors (exit `0`); `graphify update .`: exit `0`; Live Chrome inspection at `http://localhost:5173/?view=graph` confirmed clean non-overlapping graph, unclipped `Workplace Active`, single top-header `Telemetry` toggle, and solid dark `<Select>` popover in Settings. See [result_ui_polish.md](result_ui_polish.md#step-1--critical-live-bugs--single-telemetry-toggle).

---

## Step 2 — Live Model Ping / Connection Test

- **Date:** 2026-12-23 (`[BE]`)
- **Status:** `[BE]` Complete, Verified & Pushed | `[FE]` Pending
- **Commit:** `[BE]` `blud` | `[FE]` *(pending)*

### Changes Applied
- **`[BE]` `backend/bludai/core/settings_manager.py` [MODIFIED]:**
  - Added `sanitize_error_message()` and `_extract_http_error_detail()` to strip configured API keys (`NINE_ROUTER_API_KEY`, `TAVILY_API_KEY`, `BRAVE_API_KEY`), `Authorization:` headers, `Bearer` tokens, `api_key`/`token`/`secret` assignments, and common provider key prefixes (`sk-*`, `tvly-*`, `BSA*`, `AIza*`, `gsk_*`), collapsing whitespace and capping message length (`200` chars).
  - Updated `SettingsManager.test_model_inference(model, base_url=None, api_key=None, timeout=15.0, max_tokens=24)` to probe `/chat/completions` with minimal payload (`{"model": clean_model, "messages": [{"role": "user", "content": "ping"}], "max_tokens": 24}`) and short `15.0s` timeout.
  - Standardized structured output to `{"model", "status": "ok" | "error", "latency_ms": int, "http_status": int | None, "message": str}`, supporting `content`/`reasoning_content`/`reasoning` and SSE chunk responses, catching HTTP 200 wrapped `{"error": ...}` payloads, and recording `latency_ms` + `http_status` across `HTTPError`, `TimeoutError`, `URLError`, and unexpected errors without leaking secrets.
- **`[BE]` `backend/bludai/api/server.py` [MODIFIED]:**
  - Added strict `ModelTestRequest(BaseModel)` with `ConfigDict(extra="forbid")`, trimming `model` (`1..200` chars) and rejecting empty/whitespace/control-character values and extra fields (such as arbitrary `base_url` or `api_key`) with HTTP `422` to prevent open SSRF.
  - Added `POST /api/models/test` (sync FastAPI handler running in threadpool) delegating strictly to `settings_manager.test_model_inference(model=req.model)` using only the configured 9Router base URL and API key, normalizing response keys to the shared contract:
    `{ "model": "<model_id>", "status": "ok" | "error", "latency_ms": <int>, "http_status": <int|null>, "message": "<short safe message>" }`.
  - Fixed `GET /api/models` tag classification heuristic so explicit `-medium` / `_medium` / `/medium` / `medium` models (including `ag/gemini-4-hydrogen-medium`, `ag/gemini-3.8-flash-medium`, `ag/claude-sonnet-5-5-medium`) are labeled `"Medium"` instead of `"Fast"` (`"High"` / `"Medium"` / `"Fast"`).
- **`[BE]` `backend/tests/test_phase3_server.py` [MODIFIED]:**
  - Added `test_15_models_test_endpoint_contract_security_and_medium_tags` covering `POST /api/models/test` (`ok` probe payload/timeout/contract, HTTP `404`, HTTP `503`, `TimeoutError`, HTTP `422` missing/empty/whitespace/control-char model, HTTP `422` SSRF `base_url` & `api_key` rejection with zero outbound calls, HTTP `401` secret/header redaction) and `GET /api/models` `"High"` / `"Medium"` / `"Fast"` tag classification.
- **`[BE]` Knowledge Graph & `.gitignore` Audit:**
  - Ran `graphify update .` (exit `0`).
  - Audited `git status --short` and `git check-ignore -v` confirming `backend/.env`, `backend/.bludai_settings.json`, `backend/.bludai_roles.json`, `backend/.bludai_agents.json`, and `graphify-out/graph.json` remain ignored, with zero changes in `web-ui/`.

### Verification Snapshot
- **`[BE]` PASS** — Backend suite: `76/76` passed (`11.625s`, exit `0`); Live `http://127.0.0.1:8000` (9Router `:20128`) smoke check: `GET /api/models?refresh=true` returned `72` models (`20 High`, `10 Medium`, `42 Fast`), `POST /api/models/test` returned `status: "ok"` (`4355ms`, `http_status: 200`) on `ag/gemini-4-hydrogen`, `status: "error"` (`http_status: 503`) on `ag/nonexistent-model-xyz` (`2754ms`) & `ag/gemini-3.8-flash` (`2321ms`), and HTTP `422` on empty `model` and SSRF `base_url`; `graphify update .`: exit `0`. See [result_ui_polish.md](result_ui_polish.md#step-2--live-model-ping--connection-test).
- **`[FE]`** *(Pending UI Agent.)*

---

## Step 3 — Progressive-Disclosure Agent Editor Simplification

- **Date:** *(pending)*
- **Status:** Pending
- **Commit:** *(awaiting user commit message)*

### Changes Applied
- *(To be written by executing agent before commit/push.)*

### Verification Snapshot
- *(Link to [result_ui_polish.md](result_ui_polish.md#step-3--progressive-disclosure-agent-editor-simplification).)*

---

## Step 4 — Remaining Visual Polish, Fetch Cleanup & Live Final Check

- **Date:** *(pending)*
- **Status:** Pending
- **Commit:** *(awaiting user commit message)*

### Changes Applied
- *(To be written by executing agent before commit/push.)*

### Verification Snapshot
- *(Link to [result_ui_polish.md](result_ui_polish.md#step-4--remaining-visual-polish-fetch-cleanup--live-final-check).)*
