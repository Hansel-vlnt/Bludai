# Bludai UI Polish, Model Ping & Editor Simplification — Update Log

Chronological log of all changes made during [plan_ui_polish.md](plan_ui_polish.md).

**Logging Rule:** The executing agent MUST write all changed files, implementation details, verification snapshots, and commit messages here instead of summarizing changes in chat replies.

---

## Step 1 — Critical Live Bugs & Single Telemetry Toggle

- **Date:** *(pending)*
- **Status:** Pending
- **Commit:** *(awaiting user commit message)*

### Changes Applied
- *(To be written by executing agent before commit/push.)*

### Verification Snapshot
- *(Link to [result_ui_polish.md](result_ui_polish.md#step-1--critical-live-bugs--single-telemetry-toggle).)*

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
