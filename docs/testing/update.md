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
