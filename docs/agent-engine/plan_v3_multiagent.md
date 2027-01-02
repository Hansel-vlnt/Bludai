# Bludai v3 Multi-Agent Engine Roadmap

Focused 5-step upgrade plan closing the real architectural gaps identified against current multi-agent engineering practices (`2026-12-31` audit), scoped to Bludai's local-first single-machine design ([ADR-001](file:///d:/Bludai/docs/adr/ADR-001-A2A-Deprioritization.md): A2A, Docker micro-VMs, and full OpenTelemetry stacks remain intentionally out of scope).

---

## Step 1 — Reliability Quick Wins: Cancelled History, `Verifier` Tokens & Fallback Model (`[BE]` + `[UI]`)

### Why
- Live testing caught three small gaps in code that already exists:
  1. In session `xzie44dmrs`, stopping mid-run persisted `turn_traces` (`server.py:995`) yet `GET /api/sessions/{thread_id}/history` hit `if final_ai is None: continue` (`server.py:1460-1461`) and dropped the stopped assistant bubble on reload.
  2. `verifier_done` (`server.py:583-588`) records `status`, `sources_checked`, and `summary`, leaving `Verifier` token usage invisible in the UI.
  3. `fallback_model` retry is already wired in [`llm_client.py`](file:///d:/Bludai/backend/bludai/core/llm_client.py#L183-L189), but all 6 `agents/*/config.json` files set `"fallback_model": null` and there is no global fallback setting.

### Changes
1. **Backend — Restore cancelled turns on session reload (`backend/bludai/api/server.py`):**
   - Near `L1460-L1477`, when `final_ai is None`, check `trace_row = traces_by_turn.get(turn_idx)`. If a saved trace exists (cancelled run or partial subagent run), emit `{"role": "assistant", "content": "", "cancelled": True, "trace": trace_obj, "thinking": ..., "duration": ..., "tokens": ...}` instead of skipping the turn.
   - Persist `"cancelled": True` inside `turn_traces` (or derive cleanly from subagent/verifier/flag metadata) so non-cancelled empty errors are not mislabeled as user-stopped.
2. **Backend — Itemize `Verifier` token usage (`backend/bludai/api/server.py`, `backend/bludai/engine/runtime.py`):**
   - Emit `tokens: {"input": ..., "output": ..., "total": ...}` in `verifier_done` (`runtime.py:1881`, `1938`, `1957`) and store it inside `self.verifier` (`server.py:583-588`).
   - Fold `verifier` tokens into any turn-level token check without double-counting (verify against `ignored_token_nodes` at `server.py:762`).
3. **Backend — Global `fallback_model` setting (`backend/bludai/core/settings_manager.py`, `backend/bludai/engine/runtime.py`):**
   - Add optional `fallback_model: ""` in user settings (`.bludai_settings.json`, NOT hardcoded in repo `agents/*/config.json` so fresh installs stay portable).
   - Resolve fallback order in `runtime.py:650-655`: `bundle.config.llm.fallback_model` -> global `settings.fallback_model` -> `None`.
4. **Frontend — Surface `Verifier` tokens & fallback setting (`web-ui/src/components/ThinkingBlock.jsx`, `web-ui/src/components/SettingsModal.jsx`):**
   - Show concise `<N> tok` next to `Verifier` inside `ThinkingBlock` when `trace.verifier?.tokens?.total > 0`.
   - Add optional `Fallback Model` selector in Settings -> `Defaults & Models` reusing existing `<ModelSelector>` (nullable / clearable).
   - Ensure reloaded `msg.cancelled` messages render the existing `"Stopped by user"` badge cleanly.

### Shared Contracts
- Reloaded cancelled turn item from `GET /api/sessions/{thread_id}/history`:
  `{ "role": "assistant", "content": "", "cancelled": true, "trace": {...}, "duration": <float|null>, "tokens": {"input": int, "output": int, "total": int} }`
- `trace.verifier`:
  `{ "status": "completed"|"error"|..., "sources_checked": int, "summary": str, "tokens": {"input": int, "output": int, "total": int} }`

### Verification
- Backend: `TestClient` test covering cancelled turn reload preserving `cancelled: true` + `trace` + `tokens`, `verifier_done` token recording without double-counting, and global `fallback_model` inheritance (`cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest discover -s tests -v`).
- Frontend: `npm run lint; npm run build; node --test tests/thinkingParser.test.mjs; node tests/e2e_phase4.mjs`.
- `cd d:\Bludai; graphify update .`.

---

## Step 2 — Native Git / Diff Tools & Structured Patching (`[BE]` + Agent Configs)

### Why
- [`backend/bludai/tools/registry.py`](file:///d:/Bludai/backend/bludai/tools/registry.py#L15-L31) exposes only `create_file`, `read_file`, `replace_content`, `list_dir`, `grep_search`, and `run_terminal_command`.
- `CodeReviewer` and `Coder` have to burn shell calls (or skip diffs entirely) just to see what changed in the repo. Adding read-only git tools cuts wasted tool calls and improves review precision without adding approval friction.

### Changes
1. **New `backend/bludai/tools/git_tools.py`:**
   - `git_status(path: str = ".")` — `read_only`, runs `git status --short --branch` jailed to active workspace with a strict timeout and output cap.
   - `git_diff(path: str = "", staged: bool = False, context_lines: int = 3)` — `read_only`, returns bounded unified diff (truncating cleanly with guidance when large; never dumps binaries).
   - `git_log_recent(limit: int = 10, path: str = "")` — `read_only`, compact `oneline` commit history (`--max-count <= 25`).
   - All subprocess calls: `shell=False`, explicit argv list (no command injection), UTF-8 safe decode, clear error message if workspace is not a git repo.
2. **Optional multi-edit safety (`file_tools.py`):**
   - Add `multi_replace` or `apply_patch`? Prefer a minimal `delete_file` (with `execution` privilege + workspace jail + existing approval guard) only if actually needed; start with `git_status`, `git_diff`, and `git_log_recent` first per `ponytail` unless `Coder` shows friction.
3. **Register tools (`backend/bludai/tools/registry.py`):**
   - Add to `ALL_TOOLS` and `TOOL_METADATA` (`privilege: "read_only"`).
4. **Update built-in bundles:**
   - Add `"git_status"`, `"git_diff"` to `agents/code_reviewer/config.json` and `agents/coder/config.json`, plus brief usage hints in their `prompt.md`.
   - Keep `agents/lead_orchestrator/config.json` minimal (Lead delegates reviews/diffs rather than bloating its context).

### Verification
- Unit tests in `backend/tests/test_git_tools.py` using a temp git repo: clean status, dirty diff, staged diff, path-traversal rejection, non-git directory message, truncation cap, and `shell=False` safety.
- Full backend unittest suite + `graphify update .`.

---

## Step 3 — MCP Client Support (Stdio & Streamable HTTP) (`[BE]` + `[UI]`)

### Why
- Today every tool is hardcoded Python in `registry.py` (`0` MCP files). Supporting Model Context Protocol lets users attach GitHub, Postgres, Playwright, docs, or custom local tool servers purely through config — the standard modern multi-agent integration layer.

### Changes
1. **Dependencies (`backend/pyproject.toml`):**
   - Add optional dependency group `[project.optional-dependencies] mcp = ["mcp>=1.0.0"]` (keep core startup working even if `mcp` is not installed).
2. **Strict schema (`backend/bludai/schemas/agent_config.py`):**
   - Add `MCPServerConfig` (`extra="forbid"`):
     - `name: str` (slug, unique within agent)
     - `transport: Literal["stdio", "http"]`
     - `command: Optional[str]` / `args: List[str]` (for `stdio`)
     - `url: Optional[str]` (for `http`, validated)
     - `env_vars: List[str]` (env var **names** forwarded from host process — never store raw secrets in `config.json`!)
     - `enabled: bool = True`
     - `allowed_tools: List[str]` (optional allowlist; empty = expose server tools capped to sane limit)
     - `require_approval: bool = True` (safe default for external side-effecting MCP tools)
   - Add `mcp_servers: List[MCPServerConfig] = Field(default_factory=list)` under `CapabilitiesConfig` (default empty so all existing configs remain 100% valid).
3. **Minimal adapter (`backend/bludai/engine/mcp_client.py`):**
   - Discover tools from enabled servers per run with explicit connect/list timeout, namespace tool IDs as `mcp__<server>__<tool>` to avoid collisions with built-in tools, wrap calls into LangChain `StructuredTool`s, and close sessions cleanly in `finally` (including on user cancellation).
   - Graceful degradation: if `mcp` package is missing or one server fails to connect, log a sanitized warning and keep the agent running with its remaining tools.
   - URL safety: block cloud metadata / link-local IPs on `http` servers; allow explicit `127.0.0.1` / `localhost` for local MCP servers.
4. **Runtime wiring (`backend/bludai/engine/runtime.py`, `backend/bludai/api/agents_router.py`):**
   - Merge resolved MCP tools into worker/supervisor tool lists, apply existing `offload_threshold_chars` offloading, and gate `require_approval=True` MCP tool calls through the same `interrupt()` approval path used by `run_terminal_command`.
   - Expose read-only `GET /api/agents/{id}/mcp-status` (or include dry-run probe status) without leaking env var values.
5. **UI (`web-ui/src/components/AgentWorkplaceModal.jsx`):**
   - Inside the progressive-disclosure Advanced section, show attached `mcp_servers` (name, transport, enabled toggle, tool count/status badge, read-only env var names).

### Verification
- Backend unit tests using a tiny mock stdio/fake MCP server stub verifying: config validation (`extra="forbid"`, rejects inline secrets/bad names), `mcp__server__tool` namespacing, graceful degradation when `mcp` is unavailable or server crashes, session cleanup on cancel, and approval gating.
- Frontend `lint`, `build`, Playwright check rendering MCP section inside Advanced tab without overflowing mobile layout.
- Live smoke check against one real local stdio MCP server (or documented check if optional extra is not installed).

---

## Step 4 — Rolling Context Compaction & Cache-Stable Prompt Layout (`[BE]`)

### Why
- In the Round 3 live run, **92%** of tokens were input (`91,565` in vs `7,842` out). Bludai offloads huge single tool outputs (`offload_threshold_chars: 6000`), but has no rolling compaction for long multi-turn threads or multi-step `Coder` loops, and places dynamic fields (`{{current_datetime}}`) right at the top of [`agents/lead_orchestrator/prompt.md`](file:///d:/Bludai/agents/lead_orchestrator/prompt.md#L4-L8) — busting provider prompt caches on every turn!

### Changes
1. **Cache-stable prompt ordering (`agents/*/prompt.md`, `backend/bludai/engine/runtime.py`):**
   - Move static instructions, orchestration directives, and stable tool guidelines to the **top** of the rendered system prompt (token 0 onward).
   - Move dynamic per-turn sections (`{{current_datetime}}`, `{{current_plan}}`, `{{session_artifacts}}`, `{{semantic_memory}}`, `{{long_term_facts}}`) to the **bottom** (tail block). No vendor-specific `cache_control` hacks required first — prefix stability works across OpenAI, Anthropic, and Gemini through `9Router`.
2. **Rolling compaction helper (`backend/bludai/engine/context_manager.py`):**
   - Add a pure helper `compact_messages_if_needed(messages, max_chars=..., keep_recent=6, summarizer=None)`:
     - Measures approximate char/token size of non-system message history.
     - When above threshold (configurable via `ContextPolicy` with sane defaults so `extra="forbid"` stays valid), collapses older tool results / resolved turns into a concise deterministic digest (or optional LLM recap if enabled) preserving exact `artifact://` references, file paths, and latest `keep_recent` messages verbatim.
     - Runs at two safe points: before each worker LLM turn inside `runtime.py` (long edit-test loops) and before Lead synthesis / next user turn in long chats.
3. **Structured handoff fields (lightweight, optional in `contracts.py`):**
   - Keep `TaskResult.summary` intact for backwards compatibility, and add optional `files_touched: List[str] = Field(default_factory=list)` and `unresolved_issues: List[str] = Field(default_factory=list)` (or extract deterministically from tool calls like `create_file`/`replace_content`!) so `LeadAgent` never loses touched files during compaction.

### Verification
- Unit tests in `backend/tests/test_context_compaction.py`: verifies static prefix stays byte-identical across changing timestamps/plans, compaction triggers only past threshold, preserves `keep_recent` messages and `artifact://` URIs, handles tool-call/tool-message pairs without breaking message ordering (critical for OpenAI/Anthropic APIs!), and keeps `TaskResult` backward-compatible.
- Live 3-specialist check comparing Round 3 (`91,565` in / `7,842` out) vs Step 4 input tokens.

---

## Step 5 — Live Trajectory Eval CLI & Parallel `Coder` Worktree Spec (`[BE]`)

### Why
- Bludai has 79 mocked unit/API tests, yet zero automated way to benchmark real models through `9Router` on multi-agent behavior (parallel fan-out, tool choice, budget use, citation accuracy, latency, token cost) when changing prompts or swapping models.

### Changes
1. **New `backend/scripts/eval_agents.py` (stdlib + existing backend deps, zero new framework):**
   - CLI options: `--models ag/gemini-4-hydrogen-low,...`, `--tasks all|direct,lookup,parallel,git_review,web_cite`, `--dry-run`, `--out docs/testing/evals/<timestamp>.md` (or JSON stdout).
   - Runs 5 deterministic tasks against the live configured `9Router` (inside a temporary copied fixture workspace so evals never mutate `d:\Bludai`!):
     1. `direct`: simple conceptual question -> expects `0` subagents, `<= 1` tool call.
     2. `lookup`: single-file line lookup -> expects `1` `CodebaseExplorer` call, accurate file:line citation.
     3. `parallel`: 3-angle audit -> expects `>= 2` parallel specialists, `0` `budget_reached`.
     4. `git_review`: inspect diff in temp git repo -> expects `git_diff` tool used, no destructive command.
     5. `web_cite`: narrow doc lookup -> expects `Researcher` + grounded URL citation.
   - Scores each run objectively: `pass`, `subagents_spawned`, `parallel_fanout`, `budget_reached_count`, `tool_calls`, `latency_s`, `input_tokens`, `output_tokens`, `verifier_tokens`.
2. **Parallel `Coder` Worktree Design Note (doc-only unless explicitly needed later):**
   - Only build actual `git worktree` isolation if you routinely run 2+ `Coder` agents editing separate modules simultaneously. Once Step 2 (`git_status`/`git_diff`) and Step 5 evals exist, add a short section documenting the clean design (`branch per task_id` -> `diff review` -> `merge/discard`).
3. **Note on durable parallel interrupts (follow-up backlog):**
   - Current [`runtime.py:58`](file:///d:/Bludai/backend/bludai/engine/runtime.py#L58) and [`runtime.py:675`](file:///d:/Bludai/backend/bludai/engine/runtime.py#L675) keep resume state in memory and propagate interrupts only for 1 sequential child. Track a follow-up step once Steps 1–5 are verified to persist pending approval payloads in SQLite and serialize approval queues across 2+ parallel children.

### Verification
- Run `python backend/scripts/eval_agents.py --dry-run` (verifies scoring/report generation offline with zero API calls).
- Run live eval against `ag/gemini-4-hydrogen-low` (`--tasks direct,lookup,parallel,git_review`) once `9Router` is running and save the baseline report.

---

## Per-Step Execution Rules

1. Execute **strictly one step at a time** (`Step 1` -> `Step 2` -> `Step 3` -> `Step 4` -> `Step 5`).
2. Follow `.agents/rules`, `ponytail` (minimum diff, reuse existing helpers, no speculative abstractions), `anti-slop`, `antislop-human`, and `modern-web-guidance`.
3. Never commit secrets (`.env`, `.bludai_settings.json`, `.bludai_roles.json`, `.bludai_agents.json`, DBs, logs, `graphify-out/`, `web-ui/dist/`).
4. Run **real** verification commands after edits and update `graphify-out/` via `graphify update .`.
5. Do **NOT** summarize changes in chat — write changed files, exact verification outputs, and commit message under `Results & Update Log` below.
6. Reply in chat ONLY with `v3 Step <N> ready — checks: <PASS/FAIL>`, link to `docs/agent-engine/plan_v3_multiagent.md`, and ask the user for the commit message before committing and pushing to `origin/main`.

---

## Results & Update Log

### Step 1 — Reliability Quick Wins (`Cancelled History`, `Verifier Tokens`, `Fallback Model`)
- **Status:** `[BE]` Committed & Pushed (`[UI]` Pending)
- **[BE] Commit:** `fallback update`
- **[BE] Changed Files:**
  - `backend/bludai/core/session_manager.py`: Added `cancelled INTEGER DEFAULT 0` column + safe `ALTER TABLE` migration on `turn_traces`, optional `cancelled: bool = False` param on `save_turn_trace()`, and boolean `cancelled` field on `get_turn_traces()`.
  - `backend/bludai/core/settings_manager.py`: Added `"fallback_model": ""` to `DEFAULT_SETTINGS`, deprecated-model self-healing on load, and `None`/whitespace normalization to `""` on `update_settings()` for `subagent_model` and `fallback_model`.
  - `backend/bludai/engine/runtime.py`: Added `resolve_fallback_model()` (`bundle.config.llm.fallback_model` -> global `settings.fallback_model` -> `None`) wired into `AgentRuntime._invoke_step_llm()`, fixed `extract_msg_tokens()` empty `usage_metadata` dict fallback to `token_usage`, and emitted `"tokens": {"input", "output", "total"}` in all `verifier_done` events (`skipped`, `error`, `completed`) and verifier telemetry metadata.
  - `backend/bludai/api/server.py`: Added `fallback_model: Optional[str] = None` to `SettingsRequest`; added `_normalize_tokens_dict()`, `_is_trace_row_cancelled()`, `_build_history_item_from_trace()`, `_TurnTraceBuilder.mark_cancelled()`, and `_TurnTraceBuilder.verifier_tokens()`; recorded `tokens` on `trace.verifier`; updated `extract_or_estimate_tokens()` to fold verifier tokens without double-counting when `verified` `AIMessage` usage or char fallback already accounted for them; passed `cancelled=was_cancelled` to `save_turn_trace()` in both `_stream_graph_events()` and sync `POST /api/chat`; updated `GET /api/sessions/{thread_id}/history` to restore cancelled turns (`role="assistant", content="", cancelled=True, trace, duration, tokens`) and trailing pre-checkpoint cancelled turns while never mislabeling non-cancelled errors.
  - `backend/tests/test_phase3_server.py`: Added `test_19_v3_step1_cancelled_history_verifier_tokens_and_global_fallback` covering cancelled history reload, non-cancelled error separation, legacy cancelled trace derivation, `verifier_done` tokens (`completed`, `error` fail-open, `skipped`) with zero double-counting, global `fallback_model` settings & precedence, and repo `agents/*/config.json` portability (`fallback_model: null`).
- **[BE] Verification:**
  - `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest discover -s tests -v`: **PASS** (`Ran 80 tests in 8.280s — OK`, `exit 0`).
  - `cd d:\Bludai; graphify update .`: **PASS** (`exit 0`).
  - `git status -s` / `git check-ignore -v`: Clean backend-only diff (`backend/bludai/api/server.py`, `backend/bludai/core/session_manager.py`, `backend/bludai/core/settings_manager.py`, `backend/bludai/engine/runtime.py`, `backend/tests/test_phase3_server.py`, `docs/agent-engine/plan_v3_multiagent.md`); `.env`, `.bludai_settings.json`, `.bludai_roles.json`, `.bludai_agents.json`, `graphify-out/`, and `web-ui/dist/` confirmed gitignored; `web-ui/` untouched.

### Step 2 — Native Git / Diff Tools
- **Status:** `[BE]` Committed & Pushed
- **[BE] Commit:** `Git update`
- **[BE] Changed Files:**
  - `backend/bludai/tools/git_tools.py` [NEW]: Added read-only `git_status`, `git_diff`, and `git_log_recent` tools jailed via `safe_join_and_resolve` to the active workspace, executing `git --no-pager` with `shell=False`, `--` pathspec separator, `--no-ext-diff`/`--no-textconv` binary/hook safety, `GIT_TERMINAL_PROMPT=0`, 15s timeout, 12,000-char output truncation with narrowing guidance, `--max-count` capped at 25, and clear non-git workspace errors.
  - `backend/bludai/tools/registry.py`: Registered `git_status`, `git_diff`, and `git_log_recent` in `ALL_TOOLS` and `TOOL_METADATA` (`privilege: "read_only"`, category `"Git"`).
  - `agents/code_reviewer/config.json` & `agents/code_reviewer/prompt.md`: Wired `git_status` and `git_diff` into `allowed_tools` with concise diff-first review guidance.
  - `agents/coder/config.json` & `agents/coder/prompt.md`: Wired `git_status` and `git_diff` into `allowed_tools` with edit-review verification guidance (`agents/lead_orchestrator/config.json` kept minimal).
  - `backend/tests/test_git_tools.py` [NEW]: Added 8 unit tests covering clean/dirty/scoped status, unstaged/staged/scoped/binary diffs, log history + `--max-count=25` cap, path-traversal blocking, non-git workspace errors, truncation cap + guidance, `shell=False` + `--output=...` option-injection safety, and registry/bundle wiring.
- **[BE] Verification:**
  - `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest discover -s tests -v`: **PASS** (`Ran 88 tests in 10.317s — OK`, `exit 0`).
  - `cd d:\Bludai; graphify update .`: **PASS** (`exit 0`).
  - `git status -s` / `git check-ignore -v`: Scoped strictly to `backend/bludai/tools/{git_tools.py,registry.py}`, `backend/tests/test_git_tools.py`, `agents/{code_reviewer,coder}/{config.json,prompt.md}`, and `docs/agent-engine/plan_v3_multiagent.md`; secrets, `.bludai*`, `graphify-out/`, and `web-ui/dist/` gitignored; `web-ui/` untouched.

### Step 3 — MCP Client Support
- **Status:** `[BE]` Committed & Pushed (`[UI]` Pending)
- **[BE] Commit:** `mcp support`
- **[BE] Changed Files:**
  - `backend/pyproject.toml`: Added optional dependency group `[project.optional-dependencies] mcp = ["mcp>=1.0.0"]` while keeping core startup working without `mcp` installed.
  - `backend/bludai/schemas/agent_config.py`: Added `validate_mcp_http_url()` (blocking cloud metadata, link-local `169.254.0.0/16` & `fe80::/10`, unspecified, multicast, and external DNS rebinding while explicitly allowing `127.0.0.1` / `::1` / `localhost`), strict `MCPServerConfig` (`extra="forbid"`, slug name without `__`, env-var-name-only `env_vars` rejecting inline `KEY=VALUE` secrets, transport-specific field guards), and `capabilities.mcp_servers` (default empty, unique names per agent).
  - `backend/bludai/engine/mcp_client.py` [NEW]: Added `is_mcp_available()`, `make_mcp_tool_name()` (`mcp__<server>__<tool>`, `<=64` chars), `MCPToolSession` / `open_mcp_session()` (per-run background asyncio loop + `AsyncExitStack`, stdio & Streamable HTTP connectors, connect/call timeouts, `MAX_MCP_TOOLS_PER_SERVER=32`, allowlist filtering, `require_approval` gating via LangGraph `interrupt()` + `approval_manager` scope `mcp:<server>`, secret redaction on errors, graceful degradation when `mcp` is missing or a server crashes, guaranteed cleanup on exit/cancel/interrupt), and `probe_agent_mcp_servers()`.
  - `backend/bludai/engine/runtime.py` & `backend/bludai/core/graph.py`: Merged per-run MCP tools into worker & supervisor execution tool lists (and `{{allowed_tools}}`), applied existing `maybe_offload_output()` (`offload_threshold_chars`), preserved `GraphInterrupt` propagation on Lead tools, and closed MCP sessions in `finally`.
  - `backend/bludai/api/agents_router.py`: Added read-only `GET /api/agents/{agent_id}/mcp-status` matching the exact shared status contract without leaking env var values/secrets; supported `capabilities.mcp_servers` (and flat `mcp_servers`) in `_extract_config_and_prompt()`.
  - `backend/tests/test_mcp_client.py` [NEW]: Added 4 comprehensive test groups covering `MCPServerConfig` schema/SSRF/DNS-rebinding validation, `mcp__<server>__<tool>` namespacing & allowlisting, missing-`mcp` graceful degradation, partial-failure resilience + secret redaction, mid-call cancel cleanup, LangGraph `interrupt`/`Command(resume)` approval gating + `always_allow` + artifact offloading, and `GET /api/agents/{id}/mcp-status` contract.
- **[BE] Verification:**
  - `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest discover -s tests -v`: **PASS** (`Ran 92 tests in 10.648s — OK`, `exit 0`).
  - Optional `mcp` package check in `backend/.venv`: `mcp_installed=False` — graceful degradation verified with `mcp` absent; stdio/HTTP protocol wrapping, offloading, cancellation teardown, and HITL approval verified via deterministic async stub sessions (live local stdio MCP server smoke check deferred until optional `pip install -e ".[mcp]"` is installed).
  - `cd d:\Bludai; graphify update .`: **PASS** (`exit 0`).
  - `git status -s` / `git check-ignore -v`: Scoped strictly to `backend/pyproject.toml`, `backend/bludai/{schemas/agent_config.py,engine/mcp_client.py,engine/runtime.py,core/graph.py,api/agents_router.py}`, `backend/tests/test_mcp_client.py`, and `docs/agent-engine/plan_v3_multiagent.md`; secrets, `.bludai*`, `graphify-out/`, and `web-ui/dist/` gitignored; `web-ui/` untouched.

### Step 4 — Rolling Context Compaction & Cache-Stable Prompt Layout
- **Status:** `[BE]` Committed & Pushed
- **[BE] Commit:** `context Compact and cache`
- **[BE] Changed Files:**
  - `agents/lead_orchestrator/prompt.md`: Reordered prompt so static identity, `[EFFORT-SCALING & ORCHESTRATION DIRECTIVES]`, `[ACTIVE SPECIALIST ROSTER]`, skills, user/project rules, and `[WORKSPACE]` sit at token 0 onward, moving dynamic per-turn sections (`[TURN CONTEXT]` / `{{current_datetime}}`, `[CURRENT PLAN]`, `[SESSION ARTIFACTS]`, `[SEMANTIC LONG-TERM MEMORY]`, `[LONG-TERM FACTS]`) to the tail block for prefix cache stability.
  - `backend/bludai/schemas/agent_config.py`: Added optional `compaction_threshold_chars` (default `48000`) and `compaction_keep_recent` (default `6`) to `ContextPolicy` (keeping all existing `agents/*/config.json` valid under `extra="forbid"`).
  - `backend/bludai/schemas/contracts.py` & `backend/bludai/core/state.py`: Added optional `files_touched: List[str]` and `unresolved_issues: List[str]` to `TaskResult` (deduped, backwards-compatible default `[]`, surfaced in `to_subagent_report()` when populated) and updated `SubagentReport` TypedDict.
  - `backend/bludai/engine/context_manager.py`: Added `compact_messages_if_needed(messages, max_chars=48000, keep_recent=6, summarizer=None)` keeping leading `SystemMessage`s untouched, grouping `(AIMessage(tool_calls), ToolMessage*)` as atomic units so tool pairs never break, enforcing strict user/assistant alternation across OpenAI/Anthropic/Gemini APIs, preserving all `artifact://` URIs and referenced/touched file paths in the digest (including fail-open custom `summarizer`), and forwarding `files_touched`/`unresolved_issues` in `assemble_task_result()`.
  - `backend/bludai/engine/runtime.py` & `backend/bludai/core/graph.py`: Ordered worker runtime tail (`[PROJECT WORKSPACE RULES]` before per-assignment budget) for prefix stability; wired `compact_messages_if_needed()` before worker LLM turns (and wrap-up) and before Lead synthesis turns without mutating checkpointer history; tracked `files_touched` (`create_file`/`replace_content`) and `unresolved_issues` deterministically in `execute_task()` and surfaced them in `_format_reports_for_lead()`.
  - `backend/tests/test_context_compaction.py` [NEW]: Added 3 test groups verifying byte-identical static prompt prefix across dynamic turns and worker budgets, threshold no-op vs compaction, `artifact://` URI & file-path retention, atomic tool-call/tool-message pairing + strict alternation, custom summarizer fail-open, `TaskResult` backwards compatibility, and live runtime compaction + `files_touched` / `unresolved_issues` capture.
- **[BE] Verification:**
  - `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest discover -s tests -v`: **PASS** (`Ran 95 tests in 10.452s — OK`, `exit 0`).
  - `cd d:\Bludai; graphify update .`: **PASS** (`exit 0`).
  - Live 9Router 3-specialist token comparison: deferred until live `9Router :20128` is running (can be measured directly via Step 5 eval CLI).
  - `git status -s` / `git check-ignore -v`: Scoped strictly to `agents/lead_orchestrator/prompt.md`, `backend/bludai/{core/graph.py,core/state.py,engine/context_manager.py,engine/runtime.py,schemas/agent_config.py,schemas/contracts.py}`, `backend/tests/test_context_compaction.py`, and `docs/agent-engine/plan_v3_multiagent.md`; secrets, `.bludai*`, `graphify-out/`, and `web-ui/dist/` gitignored; `web-ui/` untouched.

### Step 5 — Live Trajectory Eval CLI & Worktree Spec
- **Status:** `[BE]` Committed & Pushed
- **[BE] Commit:** `update workspace`
- **[BE] Changed Files:**
  - `backend/scripts/eval_agents.py` [NEW]: Standalone trajectory eval CLI (`--models`, `--tasks`, `--dry-run`, `--out`) using stdlib + existing backend deps only; creates and tears down an isolated temporary git fixture workspace (`src/auth.py` with an unstaged security regression, `src/billing.py`, `src/storage.py`) so evals never mutate `d:\Bludai`; evaluates 5 deterministic tasks (`direct`, `lookup`, `parallel`, `git_review`, `web_cite`) with objective scoring (`pass`, `subagents_spawned`, `parallel_fanout`, `budget_reached_count`, `tool_calls`, `latency_s`, `input_tokens`, `output_tokens`, `verifier_tokens`) and Markdown/JSON report output.
  - `backend/tests/test_eval_agents.py` [NEW]: Added 4 unit tests covering isolated dirty git fixture creation, objective trajectory scoring pass/fail boundaries across all 5 tasks (including destructive shell detection), `--dry-run` CLI + Markdown report rendering + invalid task exit code `2`, and mocked live runner collection of `parallel_fanout`, `tools_used`, and `verifier_tokens`.
- **[BE] Verification:**
  - `cd d:\Bludai; $env:PYTHONIOENCODING="utf-8"; .\backend\.venv\Scripts\python.exe backend\scripts\eval_agents.py --dry-run`: **PASS** (`5/5` tasks passed, `100.0%`, `DRYRUN_EXIT=0`, zero API calls).
  - `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest discover -s tests -v`: **PASS** (`Ran 99 tests in 15.230s — OK`, `UNITTEST_EXIT=0`).
  - `cd d:\Bludai; graphify update .`: **PASS** (`GRAPHIFY_EXIT=0`).
  - Live `9Router :20128` check: `PORT_20128_LISTENING=False` — skipped live eval per Rule 7 (ready to run `.\backend\.venv\Scripts\python.exe backend\scripts\eval_agents.py --models ag/gemini-4-hydrogen-low --tasks direct,lookup,parallel,git_review --out docs/testing/evals/<timestamp>.md` once `9Router` is started).
  - `git status -s` / `git check-ignore -v`: Scoped strictly to `backend/scripts/eval_agents.py`, `backend/tests/test_eval_agents.py`, and `docs/agent-engine/plan_v3_multiagent.md`; secrets, `.bludai*`, `graphify-out/`, and `web-ui/dist/` gitignored; `web-ui/` untouched.

---

## Design Notes & Follow-Up Backlog (Doc-Only)

### Parallel `Coder` Git Worktree Isolation (Deferred Until Needed)
- **Trigger to build:** Only implement if workflows routinely dispatch 2+ concurrent `Coder` agents modifying disjoint modules simultaneously (currently Lead enforces 1 `Coder` per edit+verify loop).
- **Clean lifecycle:**
  1. **Provision:** Before dispatching a `Coder` task `task_id`, create a detached/branch worktree via `git worktree add -b bludai/task-<task_id> <temp_worktree_dir> HEAD` (`shell=False`) and bind `workspace_manager.active_workspace_ctx` to `<temp_worktree_dir>` for that child only.
  2. **Diff review:** Upon completion, capture `git diff HEAD --stat` and unified diff via `git_tools` (Step 2) and attach them as an `artifact://` report + `TaskResult.files_touched`.
  3. **Merge or discard:** Present the reviewed diff to the user (or Lead verification gate) to fast-forward/cherry-pick onto the base branch (`git merge --no-ff` / `git apply`), then always clean up via `git worktree remove --force <temp_worktree_dir>` and `git branch -D bludai/task-<task_id>` in `finally`.

### Durable Parallel Interrupts (Follow-Up Backlog)
- **Current limitation:** [`runtime.py:58`](file:///d:/Bludai/backend/bludai/engine/runtime.py#L58) stores `_paused_runtime_state` in memory (lost on backend restart) and [`runtime.py:675`](file:///d:/Bludai/backend/bludai/engine/runtime.py#L675) propagates `GraphInterrupt` only for 1 sequential child.
- **Planned follow-up:** Persist pending approval requests (`thread_id`, `task_id`, `resume_stage`, serialized messages/payload) in a `pending_approvals` table inside `~/.bludai_sessions.db` and serialize approval prompts from 2+ parallel children through a per-thread approval queue before resuming each paused child cleanly.
