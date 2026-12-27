# Bludai Round 2 Fix Plan — Live Test Follow-Ups, Full Model Ping & External Links

Generated from the `2026-12-27` live browser test (`http://localhost:5173`, `850×900` & `1440×900`) and user feedback on `Ping visible (12)` and same-tab external links.

---

## Priority Fix List

### P0 / User-Requested

#### 1. `[UI]` Open External Result Links in a New Tab (`target="_blank" rel="noopener noreferrer"`)
- **Problem:** Clicking any URL link in a Bludai chat response or live stream navigates away in the **same tab**.
- **Root cause:** `MARKDOWN_COMPONENTS` in `web-ui/src/App.jsx` (`L42-L71`) defines custom `pre` and `code` renderers but no `a` renderer. Both completed replies (`L1697`) and live streaming replies (`L1751`) use `MARKDOWN_COMPONENTS`.
- **Fix:**
  - Add an `a({ href, children, ...props })` renderer inside `MARKDOWN_COMPONENTS` (`web-ui/src/App.jsx`):
    - Validate scheme strictly: allow `http:`, `https:`, and `mailto:` (reject `javascript:` / `data:` by rendering plain text or `<span>`).
    - For `http:` / `https:` links, add `target="_blank" rel="noopener noreferrer"` and clean link styling (`text-cyan-300 hover:text-cyan-200 underline underline-offset-2`) with WCAG AA contrast.
  - Double-check no other markdown/link renderer in `web-ui/src/` emits external `<a href>` without `target="_blank" rel="noopener noreferrer"`.
- **Check:** Playwright E2E verifies rendered markdown link `[OWASP](https://owasp.org)` has `target="_blank"` and `rel="noopener noreferrer"`, and unsafe `[bad](javascript:alert(1))` is not clickable.

#### 2. `[UI]` Remove Hard `12`-Model Cap on Batch Ping (`Ping visible (12)` -> Ping All Filtered)
- **Problem:** With `71` live models listed (`9ROUTER MODELS 71`), the header button caps batch probing at **`Ping visible (12)`** (`MAX_BATCH_PING_MODELS = 12`).
- **Root cause:** `web-ui/src/components/ModelSelector.jsx` (`L18`, `L389`, `L472`, `L538-L556`) slices `filteredModels.slice(0, MAX_BATCH_PING_MODELS)`.
- **Fix:**
  - Remove the hard `12`-model cap so the header button probes **all** `filteredModels` (or offer `"Ping all (71)"` / `"Ping untested (N)"` so cached `ok`/`err` entries don't get re-probed needlessly).
  - Keep bounded concurrency (`BATCH_PING_CONCURRENCY = 3`) and existing `AbortController` `Stop (done/total)` button (cancel cleanly on dropdown close or Stop click).
  - Keep `sessionStorage` cache (15-min TTL) so partial runs persist across reopen and users can resume/re-test safely.
  - Optional optimization: reuse backend `POST /api/models/test-batch` in chunks of up to `10` models, or keep per-model `POST /api/models/test` queue of concurrency `3` so individual badges update in real time as each finishes (preferred UX).
- **Check:** E2E test with `>12` mocked models confirms button reads `Ping visible (N)` / `Ping all (N)` (no `12` cap), tests all uncached targets with concurrency `<= 3`, and `Stop` cancels cleanly mid-batch.

---

### P1 / Visual & Layout Bugs

#### 3. `[UI]` Bottom Status Bar Crushed by Long `liveStatus` During Execution
- **Problem:** During active multi-agent runs, `liveStatus` pushes the left flex container shut, blanking out the model name (`|  |`) or clipping `gemini-4-hydrogen-low` to `gem…` and `2 tools` to `2 too`.
- **Root cause:** `web-ui/src/App.jsx` (`L1928-L1933`) renders the unbounded `liveStatus` string inside `<span data-testid="workplace-status-label" className="hidden sm:inline text-zinc-300 shrink-0 whitespace-nowrap">`.
- **Fix:**
  - Replace `shrink-0` on `workplace-status-label` with `truncate max-w-[200px] md:max-w-[260px] lg:max-w-[340px]` and add `title={isTyping ? liveStatus || 'Streaming...' : 'Workplace Active'}`.
  - Ensure left-side stats (`workspace`, `model`, `duration`, `tokens`, `tools`) stay readable at `850px` and `1440px` even when `liveStatus` is 100+ chars.
- **Check:** Playwright test checks non-zero unclipped widths for model name and tool counter while a long `status` SSE event is active.

#### 4. `[UI]` Settings `Unified Agent Model Assignments` `<Select>` Popover Separation / Flash
- **Problem:** Browser testing reported underlying card text visibly bleeding through the open Settings `<Select>` list.
- **Root cause:** `web-ui/src/components/base/dropdown/menu-styles.ts` (`L8-L16`) sets `bg-[#14161d]` and `z-[70]` — identical to the `#14161d` card surface behind it — plus uses `data-[entering]:opacity-0` transition (`150ms`).
- **Fix:**
  - Elevate the opaque popover surface to `bg-[#1b1f2a]` with `border-white/[0.16]` (distinct from `#14161d` cards behind it) and `backdrop-blur-none`.
  - Keep solid `opacity: 1` cleanly after enter (shorten transition to `100ms` or drop enter `opacity-0` fade if unneeded).
- **Check:** Playwright/visual screenshot verifies open `<Select>` popover in `SettingsModal` (`Agent & Rules`) has opaque elevated surface (`rgb(27, 31, 42)`) with zero underlying text bleed-through.

#### 5. `[UI]` `Fleet Graph` Subagent Card Truncation, Orchestrator Line Tightness & Post-Run Badge
- **Problem:**
  1. `CodebaseExplorer` truncates to `CodebaseExplo...` next to the `budget limit` badge (`AgentWorkplaceGraph.jsx:1045-1055`).
  2. Long 3-line task strings sit tightly against the bottom border of the `Lead Orchestrator` card.
  3. Post-run header badge reads `3 Subagents` instead of `3 Completed Subagents` when all 3 finished with `status === 'budget_reached'` (`App.jsx:1486-1492`).
- **Fix:**
  - Widen live subagent cards slightly (`w-[224px]` -> `w-[256px]` or compact badge `budget` / put status badge cleanly without squeezing `sub.role` below ~`120px`), and update `LIVE_CARD_WIDTH` spacing constant to match.
  - Add vertical breathing room (`py-3` / `line-clamp-2` + `title`) on the `Lead Orchestrator` live card summary text.
  - In `App.jsx:1486-1492`, treat `status === 'completed' || status === 'budget_reached'` as finished (e.g., show `3 Completed (3 budget limit)` or `3 Completed Subagents` when none are running/errored/cancelled).
- **Check:** Verify `CodebaseExplorer` + `budget limit` render unclipped and post-run header badge clearly indicates completion even after `budget_reached`.

---

### P2 / Backend Tag Heuristic, Subagent Budgets & Polish

#### 6. `[BE]` Fix `/api/models` Tag Heuristic (`-max`, `-low` on Pro/Opus)
- **Problem:** Live `GET /api/models` (`backend/bludai/api/server.py:1158-1168`) returned:
  - `ag/claude-sonnet-5-5-max` -> `[Fast]` (should be `[High]`)
  - `ag/gemini-3.1-pro-low` -> `[High]` (expected `[Fast]` or clear tiering rule)
  - `ag/claude-opus-5-5-low` -> `[High]` (expected `[Fast]` or clear tiering rule)
- **Root cause:** Explicit `-low` is checked *after* `"pro"` / `"opus"`, and `"-max"` isn't matched at all.
- **Fix:**
  - Check explicit effort suffixes first (`-xhigh`, `-max`, `-high` -> `"High"`; `-medium`, `_medium`, `/medium` -> `"Medium"`; `-low`, `-lite`, `-mini`, `-small`, `-flash` -> `"Fast"`), then fall back to family names (`pro`, `opus`, `ultra`, `thinking` -> `"High"`, else `"Fast"`).
  - Add assertions to `backend/tests/test_phase3_server.py` (`test_15_*`) covering `ag/claude-sonnet-5-5-max`, `ag/gemini-3.1-pro-low`, `ag/claude-opus-5-5-low`, and `ag/gemini-4-hydrogen-medium`.

#### 7. `[BE]` / `[Config]` Default Subagent Budget & Free-Model Tooling Note
- **Problem:** On a multi-file parallel audit with `ag/gemini-4-hydrogen-low`, all 3 specialists hit `BUDGET_REACHED` (`5/5`, `6/6`, `5/5`).
- **Root cause:** `agents/lead_orchestrator/prompt.md` directs Lead Agent to set tight `5-{{default_subagent_budget}}` budgets (`default_subagent_budget` = `8` in settings), causing `LeadAgent` to assign `5–6` on multi-file audits.
- **Fix:**
  - Clarify in `agents/lead_orchestrator/prompt.md` (`L14-L16`): use `5` for single-file lookups and full `{{default_subagent_budget}}` (or `8–10`) for multi-file audits / web research + `write_artifact`.
  - Optional note for free/small models: `oc/nemotron-3.5-lightning-free` failed to emit parallel 3-subagent calls and stalled past `183s`; keep `ag/gemini-4-hydrogen` / `ag/gemini-4-hydrogen-low` as recommended defaults (no code change required unless adding a model-capability warning tooltip).

#### 8. `[UI]` Minor Settings Consistency (`Search Provider`) & Dev-Mode Aborted Fetches
- **Problem:**
  - `SettingsModal.jsx` (`L777-L781`) renders `Search Provider` with a native HTML `<select>` arrow while other dropdowns use custom `<Select>`.
  - React `StrictMode` double-mount logs 6 `net::ERR_ABORTED` (`status: 0`) dev-mode requests on initial load before succeeding with `200 OK` (cosmetic in dev only).
- **Fix:**
  - Replace native `<select id="setting-search-provider">` with the shared `<Select>` component so all Settings dropdowns share one visual style.
  - Keep `AbortController` handling as-is (or optionally guard dev-only duplicate mount fetches if noisy in DevTools).

---

## Execution & Tracking Split

- **`[UI]` Scope (`web-ui/` only):** Items `#1`, `#2`, `#3`, `#4`, `#5`, `#8`.
- **`[BE]` Scope (`backend/` + `agents/lead_orchestrator/prompt.md`):** Items `#6`, `#7`.

### Verification Checklist
- **UI:** `cd d:\Bludai\web-ui; npm run lint; npm run build; node --test tests/thinkingParser.test.mjs; node tests/e2e_phase4.mjs`
- **BE:** `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest discover -s tests -v`
- **Graph:** `cd d:\Bludai; graphify update .`
- **Live check:** Verify external link opens new tab (`target="_blank"`), `ModelSelector` pings >12 models with Stop control, bottom status bar stays unclipped during active run, and `GET /api/models` returns accurate `High`/`Medium`/`Fast` tags.

---

## Results & Update Log

*(Executing agents: write changed files, exact command results, and commit message here instead of summarizing in chat.)*

### `[UI]` Changes & Results
- **Date:** *(pending)*
- **Status:** Pending
- **Commit:** *(awaiting user commit message)*
- **Changes Applied:** *(pending)*
- **Verification:** *(pending)*

### `[BE]` Changes & Results
- **Date:** 2026-12-27
- **Status:** Complete, Verified & Pushed
- **Commit:** `fix api`
- **Changes Applied:**
  - **Item #6 — `backend/bludai/api/server.py` (`GET /api/models`, L1158-L1168) [MODIFIED]:**
    - Reordered tag classification to evaluate explicit effort suffixes first: `("-xhigh", "-max", "-high")` -> `"High"`, `("-medium", "_medium", "/medium", "medium")` -> `"Medium"`, `("-low", "-lite", "-mini", "-small", "-flash")` -> `"Fast"`, then fall back to model family tokens `("pro", "opus", "ultra", "thinking")` -> `"High"`, else `"Fast"`.
    - Ensures `-max` variants (e.g., `ag/claude-sonnet-5-5-max`) map to `"High"`, `-low` variants on Pro/Opus families (e.g., `ag/gemini-3.1-pro-low`, `ag/claude-opus-5-5-low`) map to `"Fast"`, and `minimax` models do not falsely match `"-max"`.
  - **Item #6 — `backend/tests/test_phase3_server.py` (`test_15_models_test_endpoint_contract_security_and_medium_tags`) [MODIFIED]:**
    - Extended `GET /api/models` tag assertions to cover `ag/gemini-4-hydrogen-xhigh` (`High`), `ag/claude-sonnet-5-5-max` (`High`), `ag/gemini-3.8-flash-high` (`High`), `ag/gemini-4-hydrogen-medium` (`Medium`), `ag/gemini-3.1-pro-low` (`Fast`), `ag/claude-opus-5-5-low` (`Fast`), and `openrouter/minimax/minimax-m3:free` (`Fast`).
  - **Item #7 — `agents/lead_orchestrator/prompt.md` (L13-L16) [MODIFIED]:**
    - Clarified subagent `max_tool_calls` budget guidance across rules 2 and 3: use `max_tool_calls: 5` for single-file or narrow lookups, and the full `{{default_subagent_budget}}` (or `8-10`) for edits + test verification, multi-file audits, or web research using `write_artifact`.
- **Verification:**
  - **Backend unittest suite (`exit 0`):** `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest discover -s tests -v` -> **PASS** (`Ran 77 tests in 6.906s — OK`, `0` failures, `0` errors; includes updated `test_15` and `test_engine_loader` validating `agents/lead_orchestrator/prompt.md`).
  - **Live 9Router (`:20128`) & `:8000` tag check (`exit 0`):**
    - `GET http://127.0.0.1:8000/api/models` hit pre-existing non-reload `uvicorn` (`PID 28596`, launched without `--reload`), which still served the old in-memory tags (`ag/claude-sonnet-5-5-max: Fast`, `ag/gemini-3.1-pro-low: High`, `ag/claude-opus-5-5-low: High`). **Note:** Restart `uvicorn` (`PID 28596`) on `:8000` to serve the updated `server.py` live.
    - Verified the updated `server.py` directly against the live `9router` (`:20128`) via `TestClient(app).get("/api/models?refresh=true")`: `total=71`, `router_online=True`, `tags={'High': 19, 'Medium': 10, 'Fast': 42}` — `ag/claude-sonnet-5-5-max: High`, `ag/claude-opus-5-5-max: High`, `ag/gemini-3.1-pro-low: Fast`, `ag/claude-opus-5-5-low: Fast`, `ag/gemini-4-hydrogen-medium: Medium`, `ag/gemini-3.8-flash-high: High`, `ag/gemini-3.8-flash-medium: Medium`, `ag/gemini-3.8-flash-low: Fast`, `openrouter/minimax/minimax-m3:free: Fast`.
  - **Knowledge graph sync (`exit 0`):** `cd d:\Bludai; graphify update .` -> **PASS**.
  - **`.gitignore` & working tree audit (`exit 0`):** Only `backend/bludai/api/server.py`, `backend/tests/test_phase3_server.py`, `agents/lead_orchestrator/prompt.md`, and `docs/ui-polish/fix_round2.md` touched (`0` edits in `web-ui/`); `git check-ignore -v` confirmed `backend/.env`, `backend/.bludai_settings.json`, `backend/.bludai_roles.json`, `backend/.bludai_agents.json`, and `graphify-out/graph.json` remain ignored.
