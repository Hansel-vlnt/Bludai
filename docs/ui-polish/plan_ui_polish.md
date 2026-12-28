# Bludai UI Polish, Model Ping & Agent Editor Simplification Plan

Follow-up plan addressing every bug caught in the `2026-12-23` live browser test, your requested UI changes (single Telemetry toggle, live model ping in `ModelSelector`), and progressive-disclosure simplification of the Agent Editor grounded in industry references.

---

## References Used for Agent Editor Simplification

- **Claude Code Subagents (Minimal Config Schema):** Core fields stay minimal — `name`, `description` (*when to delegate*), `tools`, `model`, and Markdown prompt body — with runtime knobs optional.
  - Ref: [Claude Code Subagents Docs](https://docs.claude.com/en/docs/claude-code/sub-agents)
- **Dify Agent Editor (Dual-Layer Configure vs. Preview):** Surfaces only Identity, Model, Instructions, and Tool attachments upfront; keeps advanced limits and debug logs out of the primary form.
  - Ref: [Dify Agent Docs](https://docs.dify.ai/en/guides/application-orchestrate/agent)
- **n8n AI Agent Node (Collapsible Options / Progressive Disclosure):** Separates essential parameters (`System Message`, `Model`, `Tools`) from collapsible `Advanced Options` (`Max Iterations`, `Fallback Model`, output/context controls).
  - Ref: [n8n AI Agent Node Docs](https://docs.n8n.io/integrations/builtin/cluster-nodes/root-nodes/n8n-nodes-langchain.agent/)
- **AI UX Progressive Disclosure Pattern:** Split configuration into **Level 1–2 (Core Surface: Identity, Model, Prompt, Tools/Delegation)** always visible, and **Level 3 (Engine Room: Planning, Guardrails, Context Policy, Temperature Override, Fallback, Raw Files)** collapsed by default behind an `Advanced` disclosure panel.
  - Ref: [AI UX Design Guide — Progressive Disclosure](https://www.aiuxdesign.guide/)

---

## Step-by-Step Execution Plan (4 Steps)

### Step 1 — Critical Live Bugs & Single Telemetry Toggle
- **Single Telemetry Toggle (`web-ui/src/App.jsx`):**
  - Keep the **top header** Telemetry toggle (`L1377–1387`, give it a clear visible/responsive label or crisp active state) and **remove the duplicate bottom status bar Telemetry button** (`L1840–1845`), which also resolves `Workplace Active` clipping on the bottom bar (`final_step_74.png`).
- **Mobile/Tablet (`<lg`) Sidebar Occluding Modals & `Manage` Button (`web-ui/src/App.jsx`, `web-ui/src/components/Sidebar.jsx`):**
  - Render `{showSettings}` (`L1160`) and `{showWorkplace}` (`L1184`) above `{showMobileSidebar}` (`L1200`, e.g., `z-[60]` or move drawer before modals), AND wrap `setShowSettings`, `setShowWorkplace`, and `onSelectAgent` passed to the mobile `<Sidebar>` so they automatically call `setShowMobileSidebar(false)`.
  - Verify clicking `Manage` next to `ACTIVE FLEET` (`Sidebar.jsx` `L166`) cleanly opens Workplace Roster on both `<lg` and `>=lg` viewports.
- **Transparent Settings Model Dropdown (`web-ui/src/components/base/dropdown/menu-styles.ts`, `select.tsx`, `web-ui/src/index.css`):**
  - Replace undefined BoardUI tokens (`bg-background-primary-default`, `border-border-button-default`, `bg-dropdown-item-hover-background`, `hover:bg-background-primary-hover`, `disabled:bg-background-primary-disabled`, `text-text-tertiary` — confirmed `0` definitions in `index.css`) with concrete dark-theme tokens matching the app (`bg-[#14161d]`, `border-white/[0.12]`, `hover:bg-white/[0.08]`) or define the missing CSS variables in `index.css`.
- **Hierarchy Graph Overlap, Clipping & Live `Fleet Graph` Fixes (`web-ui/src/components/AgentWorkplaceGraph.jsx`):**
  - Fix the `20px` guaranteed horizontal overlap where `maxSpacing` clamps to `158px` (`L289`) while worker cards are fixed `w-[178px]` (`L925`). Enforce `spacing >= cardWidth + 24px` (with horizontal scroll / fit-to-view zoom so 5+ workers never clip on either side), prevent aggressive title truncation (`LeadAgent`, `Verifier`, `CodebaseExplorer`), and route the dashed `LeadAgent -> Verifier` edge cleanly around worker cards instead of behind them.
  - Fix live `Fleet Graph` orientation (match top-down hierarchy `Lead Orchestrator -> Subagents` instead of inverted bottom-up) and change the post-run header badge from `1 Live Subagent` to `1 Completed Subagent` (or `N Subagents`) when `running === 0`.
  - Keep `Lead Orchestrator` summary line unclipped during active execution.
- **Verification:**
  - `npm run lint`, `npm run build`, `node --test tests/thinkingParser.test.mjs`, `node tests/e2e_phase4.mjs` (add assertions for single Telemetry toggle, solid non-transparent `<Select>` popover background, non-overlapping card bounding boxes in `AgentWorkplaceGraph`, and `<lg` Sidebar `Manage` opening modal on top).

---

### Step 2 — Live Model Ping / Connection Test (`POST /api/models/test` + `ModelSelector.jsx`)
- **Backend (`backend/bludai/api/server.py`, `backend/bludai/core/settings_manager.py`):**
  - Expose the existing `settings_manager.test_model_inference(model)` (`settings_manager.py` `L251`) at `POST /api/models/test` with body `{ "model": "<model_id>" }` (optional `base_url` ignored or validated against configured router — do not turn this into an open SSRF proxy!).
  - Return clean structured JSON: `{ "model": "...", "status": "ok" | "error", "latency_ms": int, "http_status": int | null, "message": str }` using a short timeout (`10–15s`) and `max_tokens: 16–32` minimal ping (`"ping"`). Never leak API keys or raw headers.
  - Optionally add a small `POST /api/models/test-batch` or bounded parallel UI ping (max concurrency 3–4) so pinging visible models doesn't overload 9Router.
- **Frontend (`web-ui/src/components/ModelSelector.jsx`):**
  - Add a **Ping / Test** icon button on each model row (calling `e.stopPropagation()` so clicking Ping does **not** select/close the dropdown!) and a compact **"Ping visible"** button in the dropdown header (capped/throttled, cancellable on close, testing only filtered rows, max ~10 at a time or user-clicked batch).
  - Store live test results (`idle` | `testing` | `ok` + `${latency_ms}ms` | `error` + status tooltip) in React state (and optionally `sessionStorage` so results persist briefly across modal opens during a session without stale permanent storage).
  - Fix two small UX glitches spotted in Image 2:
    - Show real upstream prefix/provider cleanly (e.g., `ag · Gemini` instead of hiding `ag/` vs `openrouter/`).
    - Fix `tag` heuristic in `backend/bludai/api/server.py` (`/api/models`) so `-medium` models don't inaccurately read `FAST` (`High` / `Medium` / `Fast`).
  - Handle ping errors visibly inside the row (e.g., green `OK 420ms`, red `404`/`503` badge with concise tooltip message on hover/focus).
- **Verification:**
  - Add backend `TestClient` tests in `backend/tests/test_phase3_server.py` mocking `test_model_inference` for `ok`, HTTP `503`/`404`, missing model `422`, and no-secret-leak checks.
  - Add Playwright E2E test in `web-ui/tests/e2e_phase4.mjs` clicking per-row Ping without closing the dropdown and verifying `OK <ms>` vs `ERR` badges render cleanly.
  - Live smoke check against running `9router` (`localhost:20128`) confirming real working models show `OK` and retired/unavailable models (e.g. `ag/gemini-3.8-flash` if failing) show `ERR`.

---

### Step 3 — Progressive-Disclosure Agent Editor Simplification (`AgentWorkplaceModal.jsx`)
- **Restructure `AgentEditorForm` into 2 clear layers (no skipped section numbers!):**
  - **Core View (always visible — 4 clean unnumbered groups):**
    1. **Identity:** Display Name, Role Description (*when Lead Agent should delegate here*), compact `id` slug pill (auto-slugified, editable on create only), `Enabled` switch.
    2. **Model:** Primary `model` (reusing the upgraded `ModelSelector` with live Ping!), compact `reasoning_effort` selector (`Default` / `Low` / `Medium` / `High`).
    3. **Instructions (`prompt.md`):** Markdown textarea (`resize-y`) + compact clickable `{{placeholder}}` chips.
    4. **Capabilities:** Compact tool toggle cards (tighter layout fixing `Semantic Code Search semantic_code_search` wrapping; keep privilege badges + supervisor execution lock!) + **Delegation Targets (`allowed_subagents`)** shown *only* when `execution_mode === "supervisor"` — **filter out `post_processor` agents (`Verifier`)** so they aren't listed as worker delegation targets.
  - **Collapsed `Advanced Settings` Accordion (closed by default; auto-expand indicator if non-default overrides exist or validation fails inside Advanced!):**
    - `execution_mode` (`supervisor` | `worker` | `post_processor`), Role Title, Aliases
    - `fallback_model` & optional `temperature` override (`Use model default (null)` toggle + slider)
    - `planning_policy` (`require_plan_first`, `require_human_approval`, `max_plan_steps`)
    - `guardrails` (`max_steps`, `max_retries_per_task`, `timeout_seconds`, `max_delegation_depth`, `allow_direct_execution`)
    - `context_policy` (`pass_full_history`, `offload_raw_outputs_to_artifacts`, `offload_threshold_chars`)
    - `Raw Files` read-only viewer (`config.json` & `prompt.md`, with line wrapping / clear horizontal scrollbar cue so lines don't clip silently).
- **Validation & Switch UX Fixes:**
  - Do **NOT** fire automatic `POST /api/agents/validate` on a freshly opened blank `New Specialist` form; run auto-validation only after the user edits a field (`isDirty`) or explicitly clicks `Validate` / `Save` — eliminating the premature red `[EMPTY_PROMPT]` banner before typing.
  - Automatically expand `Advanced Settings` if a validation error targets a field inside `Advanced` (`guardrails.*`, `planning_policy.*`, `context_policy.*`, `llm.fallback_model`, `llm.temperature`, `execution_mode`).
  - Fix Roster subtitle displaying literal markdown backticks (`` `config.json` `` -> styled `<code>` tag or plain text).
  - Strengthen active switch fills across the editor (`bg-emerald-500` or crisp high-contrast active track + white thumb) so ON vs OFF is unmistakable at a glance.
- **Verification:**
  - Verify `npm run lint`, `npm run build`, `node --test tests/thinkingParser.test.mjs`, and expand `e2e_phase4.mjs` covering: collapsed `Advanced` default, zero premature `[EMPTY_PROMPT]` banner on `New Specialist`, `Verifier` excluded from `allowed_subagents`, error auto-expanding `Advanced`, and full create -> validate -> save -> delete round-trip.

---

### Step 4 — Remaining Visual Polish, Fetch Cleanup & Live Final Check
- **SettingsModal Polish (`web-ui/src/components/SettingsModal.jsx`):**
  - Replace unclear hollow-circle toggles (`Verify Citations`, `Show Reasoning & Multi-Agent Traces`) with the same crisp high-contrast switch styling used in the Agent Editor.
  - Normalize label typography across `Connectivity & Search` (`API Base URL` vs `Router API Key / Token` matching uppercase/weight consistently).
- **Sidebar Ordering & Fold Visibility (`web-ui/src/components/Sidebar.jsx`):**
  - Sort `Active Fleet` logically (`supervisor` first -> `worker`s alphabetically -> `post_processor` last) and tighten vertical padding/max-height slightly so all 6 built-in agents are visible without awkward clipping at `1440×900`.
- **Top Bar & Streaming `ThinkingBlock` Polish (`web-ui/src/App.jsx`, `ThinkingIndicator.jsx`):**
  - Give the top-bar workspace/task breadcrumb more breathing room so `Multi-Agent Works...` doesn't prematurely truncate on empty welcome view.
  - Deduplicate `Lead Agent analyzing request...` between the live `ThinkingBlock` header and body while streaming.
- **Initial Mount Aborted Fetch Noise (`web-ui/src/App.jsx`, `Sidebar.jsx`, `SettingsModal.jsx`):**
  - Check React `StrictMode` double-mount effects (`AbortController` cleanup + ignoring intentional `AbortError` instead of triggering offline/error flashes) and avoid showing `Offline` before the first `/api/models` response resolves (`loading` state vs `offline` state!).
- **Final Verification & Graph Sync:**
  - Run full backend suite (`python -m unittest discover -s tests -v`), frontend suite (`npm run lint`, `npm run build`, `node --test tests/thinkingParser.test.mjs`, `node tests/e2e_phase4.mjs`), `graphify update .`, and a brief live browser re-check at `http://localhost:5173` confirming every fix on screen.

---

## Per-Step Execution Protocol (Mandatory Workflow)

For **each** step (`Step 1` .. `Step 4`):
1. Implement **only** the current step cleanly and minimally (follow `.agents/rules`, `ponytail`, `anti-slop`, `modern-web-guidance`, and reuse existing backend helpers like `settings_manager.test_model_inference`).
2. Run **real** verification checks after your final edit for that step (plus `graphify update .` when code changes).
3. Audit `git status` and `.gitignore` before staging so `.env`, `.bludai*`, DBs, logs, and screenshots are never committed.
4. Do **NOT** summarize what your update did in chat. Instead:
   - Write all changed files, implementation details, and verification snapshots into `docs/ui-polish/update_ui_polish.md`.
   - Write exact executed commands, exit codes, real pass/fail counts, discovered issues, and fix recommendations into `docs/ui-polish/result_ui_polish.md`.
5. Stop before committing/pushing and reply in chat ONLY with:
   - `Step <N> ready — checks: <PASS/FAIL>` (plus short blocker note only if something failed)
   - Clickable links to `update_ui_polish.md` and `result_ui_polish.md`
   - Ask the user for the Git commit message.
6. After the user replies with the commit message: write that commit message into the `Commit:` line of `docs/ui-polish/update_ui_polish.md`, stage intended files, `git commit -m "<message>"`, `git push origin main`, confirm push in one line, and wait for the user to start the next step.
