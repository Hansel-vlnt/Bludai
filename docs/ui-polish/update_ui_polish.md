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

- **Date:** 2026-12-23 (`[BE]`, `[BE-2]`, `[UI]`)
- **Status:** `[BE]` Complete, Verified & Pushed (`6b5333b`) | `[BE-2]` Complete, Verified & Pushed | `[UI]` Complete, Verified & Pushed
- **Commit:** `[BE]` `blud` | `[BE-2]` `Be update` | `[UI]` `ui change`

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
- **`[BE-2]` Root-Cause Windows `localhost` IPv6 Stall Fix (`settings_manager.py`, `models_manager.py`, `llm_client.py`) [MODIFIED]:**
  - Measured `socket.getaddrinfo('localhost', 20128)` returning IPv6 `::1` first (`3520ms` > `3.5s` timeout vs `994ms` on `127.0.0.1`), which caused cold `GET /api/models` to transiently return `0` models and added ~`2.2–2.5s` latency to every local router call.
  - Added shared stdlib `normalize_local_url()` in `backend/bludai/core/settings_manager.py` rewriting outbound `http(s)://localhost[:port]` to `127.0.0.1` without mutating stored settings or non-localhost URLs, and applied it across `settings_manager.test_connection()`, `settings_manager.test_model_inference()`, `models_manager.get_available_models()` (timeout `3.5s -> 5.0s`), `llm_client.check_9router_status()` (`2.5s -> 3.5s`), and `llm_client.get_llm_client()`.
- **`[BE-2]` Bounded Parallel Batch Ping (`backend/bludai/api/server.py`) [MODIFIED]:**
  - Extracted shared `_clean_model_id()` and `_probe_single_model()` helpers and added `ModelBatchTestRequest(BaseModel)` (`extra="forbid"`, `1..10` deduplicated model IDs) + `POST /api/models/test-batch` using stdlib `ThreadPoolExecutor(max_workers=min(3, len(models)))`.
  - Contract: Request `{ "models": ["<id1>", ...] }` -> Response `{ "results": [ { "model", "status", "latency_ms", "http_status", "message" }, ... ], "total": <int>, "ok_count": <int>, "error_count": <int> }` preserving input order.
- **`[BE-2]` Backend Guardrail & Canonical Fleet Ordering (`guardrails.py`, `loader.py`) [MODIFIED]:**
  - Added `INVALID_SUBAGENT_TARGET` validation in `backend/bludai/engine/guardrails.py` (`validate_agent_config()` / `validate_workspace_agents()`) rejecting `post_processor` agents (e.g., `citation_verifier`) inside `capabilities.allowed_subagents` with HTTP `422` (matching Step 3 editor filtering at the trust boundary).
  - Updated `AgentLoader.list_bundles()` in `backend/bludai/engine/loader.py` to sort deterministically by role tier (`supervisor` with `lead_orchestrator` first -> `worker`s alphabetically -> `post_processor` last), fixing `GET /api/agents` ordering (`LeadAgent` -> `CodebaseExplorer` -> `Coder` -> `CodeReviewer` -> `Researcher` -> `Verifier`) across Sidebar, Roster, and CLI.
- **`[BE-2]` Tests, Knowledge Graph & `.gitignore` Audit (`backend/tests/test_phase3_server.py`) [MODIFIED]:**
  - Added `test_16_be_hardening_local_url_batch_ping_guardrail_and_fleet_order` covering `normalize_local_url()`, `POST /api/models/test-batch` (validation/dedup/order/SSRF `422`/mixed results), canonical `GET /api/agents` ordering, and `INVALID_SUBAGENT_TARGET` `422` rejection.
  - Ran `graphify update .` (exit `0`) and audited `git status --short` + `git check-ignore -v` (zero `web-ui/` edits, zero secrets/runtime files exposed).
- **`[UI]` `web-ui/src/components/ModelSelector.jsx` [MODIFIED]:**
  - Integrated live model probing against `POST http://localhost:8000/api/models/test` (`{ "model": "<model_id>" }`) with per-row Ping buttons (`data-testid="ping-model-<id>"`, separate from the model selection `<button>` plus `e.stopPropagation()` so clicking Ping never selects a model or closes the dropdown).
  - Added a throttled header `"Ping visible"` / `"Stop (done/total)"` control (`data-testid="ping-visible-button"`) scoped strictly to filtered visible rows (capped at `12` per batch, max concurrency `3`), with `AbortController` cancellation on dropdown close, unmount, or explicit Stop that restores prior settled cache entries without error flashes.
  - Added `idle`, `testing`, `ok <ms>`, and `err <http_status>` status badges (`data-testid="ping-status-<id>"`) persisted in React state + `sessionStorage` (`bludai_model_ping_cache_v1`, 15-minute TTL) and synchronized across `ModelSelector` instances, paired with a WCAG 1.4.13 hoverable/focusable/Escape-dismissible `role="tooltip"` + `aria-describedby` overlay rendered outside the scroll box (shaped by Modern Web Guidance `tooltip` practices) that repositions on focus-scroll so offscreen rows retain their tooltip.
  - Added `formatModelProvider()` to display real upstream prefixes (`ag · Gemini`, `ag · Anthropic`, `openrouter · Nvidia`, `oc · DeepSeek`, etc.) and distinct WCAG-AA-verified styling for `High`, `Medium`, and `Fast` tier tags (`data-testid="model-tag-<id>"`), plus right-edge horizontal flip detection (`alignRight`) for narrow modal columns.
- **`[UI]` `web-ui/tests/e2e_phase4.mjs` [MODIFIED]:**
  - Added mocked `POST /api/models/test` (with concurrency peak tracking) and `ag/gemini-4-hydrogen-medium` (`Medium`) + `ag/gemini-3.8-flash` (`503`) entries to `/api/models`, and added Scenario 11 testing `ag · Gemini` prefix, `Medium` tag, `idle -> ok 420ms` / `err 503` per-row Ping without closing/selecting, focus tooltip + layered Escape dismiss, filtered `"Ping visible"`, concurrency `<= 3`, `sessionStorage` reopen persistence, and row selection.
- **`[UI]` Knowledge Graph & Contrast Check:**
  - Verified WCAG AA contrast for all new badge pairings (`10.63:1`, `9.18:1`, `9.61:1`, `11.31:1` — all PASS >= `4.5:1`) and refreshed `graphify-out/` via `graphify update .`.

### Verification Snapshot
- **`[BE]` PASS (`6b5333b`)** — Backend suite: `76/76` passed (`11.625s`, exit `0`); live `POST /api/models/test` and `GET /api/models?refresh=true` verified.
- **`[BE-2]` PASS** — Backend suite: `77/77` passed (`7.944s`, exit `0`); live cold `GET /api/models` (no `?refresh=true`) returned `HTTP 200` in `1070ms` with `72` models (`20 High`, `10 Medium`, `42 Fast`); live `POST /api/models/test-batch` (`["ag/gemini-4-hydrogen", "ag/gemini-3.8-flash"]`) completed in `1691ms` (`ok_count=1` `1522ms`, `error_count=1` `563ms` `http_status=503`); live `GET /api/agents` returned canonical supervisor -> workers -> post_processor order; live `POST /api/agents/validate` rejected `citation_verifier` subagent target with `HTTP 422` (`INVALID_SUBAGENT_TARGET`); `graphify update .`: exit `0`. See [result_ui_polish.md](result_ui_polish.md#step-2--live-model-ping--connection-test).
- **`[UI]` PASS** — `npm run lint`: `0 errors, 0 warnings` (`88ms`, exit `0`); `npm run build`: `built in 430ms` (exit `0`); `node --test tests/thinkingParser.test.mjs`: `9/9` passed (exit `0`); `node tests/e2e_phase4.mjs`: `11/11` scenarios passed with `0` page/console errors (`23s`, exit `0`); `graphify update .`: exit `0`; Live Chrome DevTools verification against running `9Router` (`http://localhost:5173/` -> `http://localhost:8000/api/models/test`) confirmed `ag/gemini-4-hydrogen-medium` (`ag · Gemini`, `MEDIUM`, `ok 4608ms`) and `ag/gemini-3.8-flash` (`err 503` with unclipped focus tooltip). See [result_ui_polish.md](result_ui_polish.md#step-2--live-model-ping--connection-test).

---

## Step 3 — Progressive-Disclosure Agent Editor Simplification

- **Date:** 2026-12-24 (`[UI]`)
- **Status:** `[UI]` Complete, Verified & Pushed
- **Commit:** `[UI]` `Msg ui update`

### Changes Applied
- **`[UI]` `web-ui/src/components/AgentWorkplaceModal.jsx` [MODIFIED]:**
  - Restructured `AgentEditorForm` into two progressive-disclosure layers following Claude Code / Dify / n8n conventions with zero section numbering (eliminating skipped numbers in worker mode):
    - **Always-Visible Core (4 unnumbered groups):**
      - **Identity:** `Display Name`, inline `Enabled` switch (`data-testid="agent-enabled-toggle"`), compact `agents/<id>/` slug pill (auto-slugified, editable on create only), and `Role Description`.
      - **Model:** Primary `ModelSelector` (with live Ping from Step 2) and compact 4-option `Reasoning Effort` segmented selector (`Default`, `Low`, `Medium`, `High`).
      - **Instructions (`prompt.md`):** Resizable Markdown `<textarea>` + clickable `{{placeholder}}` insertion chips.
      - **Capabilities:** Compact tool toggle cards putting `t.name` + privilege badge on row 1 and monospace `t.id` on its own subline (fixing `Semantic Code Search semantic_code_search` wrapping while keeping supervisor execution locks) + `Delegation Targets` (`data-testid="delegation-targets-section"`) rendered strictly when `execution_mode === "supervisor"` and filtering out `post_processor` agents (`Verifier` / `citation_verifier`).
    - **Collapsed-by-Default `Advanced Settings` Accordion (`data-testid="advanced-settings-accordion"`):**
      - Built with native `<details className="bludai-disclosure">` and left-aligned rotating `ChevronDown` marker next to the summary label (aligned with Modern Web Guidance `accordion` practices), displaying custom-override count (`data-testid="advanced-overrides-badge"`) and error badge (`data-testid="advanced-error-badge"`).
      - Houses `execution_mode`, `Role Title`, `Aliases`, `Fallback Model`, nullable `temperature` override, `planning_policy`, `guardrails`, `context_policy`, and inline `Raw Files` viewer (`config.json` & `prompt.md` with `Wrap: ON` / `Wrap: OFF (Scroll)` toggle and `custom-scrollbar` so long lines never clip silently).
  - Added `hasAdvancedValidationError()` so validation or save failures targeting any advanced field (`guardrails.*`, `planning_policy.*`, `context_policy.*`, `llm.fallback_model`, `llm.temperature`, `execution_mode`, `title`, `aliases`, or `SUPERVISOR_EXECUTION_TOOL`) automatically expand `Advanced Settings`, and stopped silently clamping numeric guardrail inputs in `buildBundlePayload` so out-of-range values validate cleanly.
  - Stopped premature auto `POST /api/agents/validate` on freshly opened blank `New Specialist` forms (and while typing identity before touching `prompt.md`), firing validation only once the prompt is touched, a template is applied, an existing agent is edited, or `Validate`/`Save` is clicked.
  - Replaced literal backticks in the Roster subtitle (`data-testid="roster-subtitle"`) with styled inline `<code>` badges for `config.json` and `prompt.md`.
  - Upgraded `Toggle` switches across Roster cards and the Agent Editor to high-contrast emerald ON fills (`bg-emerald-600 border-emerald-400/80` + crisp white thumb) and visible OFF borders (`bg-[#1f222d] border-zinc-500` + `bg-zinc-300` thumb).
- **`[UI]` `web-ui/tests/e2e_phase4.mjs` [MODIFIED]:**
  - Expanded mock `validateMockCandidate` (`INVALID_GUARDRAILS`, `INVALID_TEMPERATURE`, `INVALID_SUBAGENT_TARGET`) and Scenario 8 asserting: backtick-free Roster subtitle with `<code>` tags, zero auto-validate / zero premature `[EMPTY_PROMPT]` on `New Specialist`, collapsed-by-default `Advanced Settings`, high-contrast emerald switch fill, `Verifier` excluded from supervisor `allowed_subagents`, out-of-range `guardrails.max_steps` auto-expanding collapsed `Advanced Settings`, Raw Files inspection inside `Advanced Settings`, and full create -> validate -> save -> delete round-trip.
- **`[UI]` Knowledge Graph & Contrast Check:**
  - Verified WCAG AA non-text contrast for `Toggle` ON/OFF states (`#059669` on `#14161d` = `4.79:1`, `#ffffff` on `#059669` = `3.77:1`, `#71717a` border on `#14161d` = `3.74:1`, `#a1a1aa` on `#27272a` = `5.81:1` — all PASS >= `3.0:1`) and refreshed `graphify-out/` via `graphify update .`.

### Verification Snapshot
- **`[UI]` PASS** — `npm run lint`: `0 errors, 0 warnings` (`81ms`, exit `0`); `npm run build`: `built in 397ms` (exit `0`); `node --test tests/thinkingParser.test.mjs`: `9/9` passed (exit `0`); `node tests/e2e_phase4.mjs`: `11/11` scenarios passed with `0` page/console errors (`20s`, exit `0`); `graphify update .`: exit `0`. See [result_ui_polish.md](result_ui_polish.md#step-3--progressive-disclosure-agent-editor-simplification).

---

## Step 4 — Remaining Visual Polish, Fetch Cleanup & Live Final Check

- **Date:** 2026-12-27 (`[UI]`)
- **Status:** `[UI]` Complete, Verified & Pushed
- **Commit:** `[UI]` `msg ui update`

### Changes Applied
- **`[UI]` `web-ui/src/components/base/switch/switch.tsx`, `input/label.tsx`, `input/hint-text.tsx`, `input/input.tsx`, & `textarea/textarea.tsx` [MODIFIED]:**
  - Replaced undefined BoardUI token classes (`from-accent-500`, `bg-background-tertiary-default`, `from-switch-on-chip-start`, `text-body-medium`, `text-text-primary`, `rounded-2lg`, `ring-border-focus-ring`) directly in the shared form primitives so `SettingsModal` toggles and fields inherit cohesive dark-theme styles without per-caller overrides (informed by Modern Web Guidance `switch`, `forms`, and `accessibility` practices).
  - Upgraded `SwitchTrack` to match the WCAG-AA-verified Agent Editor switch (`bg-emerald-600 border-emerald-400/80` + crisp white thumb ON, `bg-[#1f222d] border-zinc-500` + `bg-zinc-300` thumb OFF, `ring-cyan-400` focus-visible ring, `data-checked="true"|"false"`), eliminating the hollow-circle switch artifact on `Verify Citations` and `Show Reasoning & Multi-Agent Traces`.
  - Unified `Label` (`text-xs font-medium text-zinc-300 uppercase tracking-wider`), `HintText` (`text-[11px] text-zinc-400`), `InputBase`, and `TextareaBase` (`bg-[#14161d] border border-white/[0.08] text-zinc-200`) so `API Base URL` and `System Instructions` match neighboring fields across Settings.
- **`[UI]` `web-ui/src/components/SettingsModal.jsx` [MODIFIED]:**
  - Added `AbortController` cleanup across all initial mount fetches (`/api/settings`, `/api/models`, `/api/roles`, `/api/agents`), silently ignoring `AbortError` / `signal.aborted`, and introduced `modelsStatus` (`'loading' | 'online' | 'offline'`) so `Defaults & Models` shows `Loading...` instead of flashing `Router offline` before `/api/models` settles.
  - Added `data-testid` hooks (`settings-verify-citations-switch`, `settings-show-thinking-switch`, `settings-connectivity-pane`), normalized Tab 1 header scale (`text-sm font-semibold text-zinc-100` / `text-xs text-zinc-400`), and aligned `Connectivity & Search` input/hint spacing and `name` attributes.
- **`[UI]` `web-ui/src/components/Sidebar.jsx` [MODIFIED]:**
  - Added deterministic `sortedAgents` ordering (`supervisor` with `lead_orchestrator` first -> `worker`s alphabetically -> `post_processor` last) as defense-in-depth alongside backend sorting.
  - Tightened fleet card vertical padding (`px-2.5 py-1`, `text-[10px] leading-tight`) and raised the fleet list cap from `max-h-48` to `max-h-[268px]` (`data-testid="sidebar-active-fleet-list"`, `data-testid="sidebar-agent-<id>"`) so all 6 built-in agents fit cleanly above the fold at `1440×900` with zero scrollbar clipping.
  - Replaced manual `cancelled` flag with `AbortController` cleanup on the fallback `/api/agents` fetch.
- **`[UI]` `web-ui/src/components/ThinkingIndicator.jsx` [MODIFIED]:**
  - Deduplicated `Lead Agent analyzing request...` (and any initial status text) during streaming by rendering a single non-collapsible status header row (`data-testid="thinking-indicator-status-row"`) while `!hasDetails` instead of repeating `liveStatus` inside an empty expanded body, and guarded `headerStatus` against repeating an identical single `leadThoughts` entry once structured events arrive.
- **`[UI]` `web-ui/src/App.jsx` [MODIFIED]:**
  - Added `routerStatus` (`'loading' | 'online' | 'offline'`) driving `router-status-badge` (`data-router-status`, neutral `Loading...` -> `N Models` / `Offline`) so initial load never flashes `Offline` prematurely.
  - Added `AbortController` cancellation across initial parallel mount fetches (`fetchCurrentWorkspace`, `fetchSettings`, `fetchModels`, `fetchAgents`, `fetchSessions`, and initial `loadSession`), silently ignoring intentional `AbortError` on React `StrictMode` unmount/remount.
  - Widened top-bar breadcrumb container (`data-testid="topbar-breadcrumb"`, `max-w-[230px] 2xl:max-w-[300px]`) so `Multi-Agent Workspace` displays unclipped at `1440×900`, and added `id="chat-prompt-input" name="prompt"` to the main chat `<textarea>`.
- **`[UI]` `web-ui/tests/e2e_phase4.mjs` [MODIFIED]:**
  - Restored temporary `ExtraWorker` cleanup at the end of Scenario 10c and added Scenario 12 verifying: `SettingsModal` high-contrast ON/OFF switches + uniform 12px uppercase `Connectivity & Search` labels, canonical 6-agent `Sidebar` ordering fitting cleanly above the fold at `1440×900`, unclipped `Multi-Agent Workspace` breadcrumb, single-occurrence `Lead Agent analyzing request...` during SSE status-only streaming, and delayed initial `/api/models` showing `loading` (never `Offline`) before transitioning cleanly to `online` (`5 Models`) with `0` console/page errors.
- **`[UI]` Knowledge Graph, Contrast & StrictMode Visual Verification:**
  - Verified new dark-theme text/control contrast pairings via WCAG AA contrast checker (`13.05:1`, `7.53:1`, `7.05:1`, `10.72:1`, `10.00:1` — all PASS), verified `0` console/page errors and `loading -> online` transition in Vite dev mode (`React.StrictMode` active) with visual screenshot review at `1440×900`, and refreshed `graphify-out/` via `graphify update .`.

### Verification Snapshot
- **`[UI]` PASS** — Backend suite (read-only): `77/77` passed (`11.197s`, exit `0`); `npm run lint`: `0 errors, 0 warnings` (`110ms`, exit `0`); `npm run build`: `built in 536ms` (exit `0`); `node --test tests/thinkingParser.test.mjs`: `9/9` passed (exit `0`); `node tests/e2e_phase4.mjs`: `12/12` scenarios passed with `0` page/console errors (`28s`, exit `0`); Vite dev (`StrictMode`) headless Chromium visual inspection at `1440×900`: `0` console/page errors, `loading -> online` verified; `graphify update .`: exit `0`. See [result_ui_polish.md](result_ui_polish.md#step-4--remaining-visual-polish-fetch-cleanup--live-final-check).
