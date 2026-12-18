# Bludai Config-Driven Multi-Agent Engine — Update Log

Chronological log of all changes made during the [plan_agent.md](plan_agent.md) migration.

**Logging Rule:** The coding agent MUST write all implementation details, changed file paths, symbol changes, verification summaries, and commit messages here instead of summarizing changes in chat replies.

---

## Step 1 — Schemas, Tool Privilege Registry & Dynamic Handoff Factory

- **Date:** 2026-12-09
- **Status:** Complete, Verified & Pushed
- **Commit:** `codebase cleaning`

### Changes Applied
- **`backend/bludai/schemas/agent_config.py` [NEW]:**
  - Added strict Pydantic v2 models (`ConfigDict(extra="forbid")`): `UIConfig`, `LLMConfig`, `PlanningPolicy`, `GuardrailsPolicy`, `CapabilitiesConfig`, `ContextPolicy`, and `AgentConfig`.
  - Kept `LLMConfig.temperature` (`Optional[float]`, `0.0..2.0`) and `LLMConfig.reasoning_effort` (`Optional[Literal["low", "medium", "high"]]`) nullable (`None` by default) with empty-string normalization to `None` so 9Router reasoning models never receive forced temperatures.
  - Enforced `AGENT_ID_RE = ^[a-z][a-z0-9_]{1,51}$` (keeps synthesized `delegate_to_<id>` within OpenAI's 64-character tool-name limit), list deduplication preserving order, and direct self-delegation rejection (`id in capabilities.allowed_subagents`).
- **`backend/bludai/schemas/contracts.py` [NEW]:**
  - Added `PlanStepContract`, `ExecutionPlan` (unique step IDs, dependency validation, `progress()`, `to_state_steps()`), `SourceRef`, `TaskPayload` (scoped parent->child handoff contract), and `TaskResult` (normalized token totals + `to_subagent_report()` preserving `AgentState` compatibility).
- **`backend/bludai/schemas/__init__.py` [NEW]:**
  - Re-exported all Step 1 schema and contract types.
- **`backend/bludai/tools/registry.py` [MODIFIED]:**
  - Registered `save_plan` in `ALL_TOOLS` and `TOOL_METADATA` (`"privilege": "planning"`).
  - Classified all 15 registered tools with `"privilege": "read_only" | "planning" | "artifact" | "execution" | "system"` (`create_file`, `replace_content`, `run_terminal_command` -> `"execution"`).
  - Added `ToolPrivilege`, `VALID_TOOL_PRIVILEGES`, `TOOL_PRIVILEGE_MAP`, `get_tool_privilege(tool_id)`, `is_execution_tool(tool_id)`, and `is_known_tool(tool_id)`.
- **`backend/bludai/tools/handoff_factory.py` [NEW]:**
  - Added `HANDOFF_TOOL_PREFIX = "delegate_to_"`, `HandoffTaskInput`, `handoff_tool_name()`, `parse_handoff_target()`, `build_handoff_tool()`, `build_handoff_tools_for_agent()`, and `parse_handoff_tool_calls()` (multi-call parallel dispatch parsing, `allowed_subagents` whitelist enforcement, `output_format` legacy alias handling, and `max_parallel` capping).
- **`backend/tests/test_engine_schemas.py` [NEW]:**
  - Added 11 deterministic offline unit tests covering schema defaults/validation, plan/payload/result contracts, tool privileges, and dynamic `delegate_to_*` synthesis & dispatch parsing.
- **Knowledge Graph & `.gitignore` Audit:**
  - Ran `graphify update .` (exit `0`).
  - Audited `git status --short` and `git check-ignore -v` confirming `.env`, `.bludai_settings.json`, `.bludai_roles.json`, `.bludai_agents.json`, `eval_results.json`, `web-ui/dist`, and `graphify-out/` remain excluded.

### Verification Snapshot
- **PASS** — `test_engine_schemas`: `11/11` passed (`0.014s`); full backend suite: `55/55` passed (`18.371s`); eval `--dry-run`: `15` prompts validated; `graphify update .`: exit `0`. See [result_agent.md](result_agent.md#step-1--schemas-tool-privilege-registry--dynamic-handoff-factory).

---

## Step 2 — Guardrails, Hybrid Bundle Loader, Legacy Migrator & Default `agents/`

- **Date:** 2026-12-10
- **Status:** Complete, Verified & Pushed
- **Commit:** `agent loader`

### Changes Applied
- **`backend/bludai/engine/guardrails.py` [NEW]:**
  - Added structured `ValidationIssue` + `AgentValidationError` (`to_dict_list()` for future FastAPI 422 responses).
  - Added `ALLOWED_PROMPT_PLACEHOLDERS` and `validate_prompt_placeholders()` scanning `prompt.md` outside fenced code blocks (`` ``` `` / `~~~`) and inline code spans (`` `...` ``) to reject empty prompts or unsupported `{{bad_var}}` placeholders.
  - Added `validate_agent_config()` enforcing registered tools (`is_known_tool`), supervisor execution privilege boundaries (`is_execution_tool` blocked unless `guardrails.allow_direct_execution=True`), `post_processor` non-delegation guard, and `allowed_subagents` existence checks.
  - Added 3-color DFS `detect_delegation_cycles()` detecting direct and multi-hop cycles (`A -> B -> C -> A`), `find_referencing_agents()` for delete dependency guards, `validate_workspace_agents()`, and `assert_valid_workspace()`.
- **`backend/bludai/engine/loader.py` [NEW]:**
  - Added `AgentBundle`, `render_prompt_template()` (single-pass safe `{{placeholder}}` renderer preserving code spans/fences and literal JSON braces without recursive interpolation), `AgentLoader` (`AgentRegistry` alias), and lazily-initialized `get_agent_loader()`.
  - Implemented fail-fast directory scanning via `safe_join_and_resolve` (folder-ID match, JSON/Pydantic parsing, global DAG validation), `resolve()` across `id`/`name`/`aliases`, `get_lead_orchestrator()`, `get_post_processor()`, and `validate_candidate()`.
  - Implemented atomic staging writes (`save_agent_bundle`): validates candidate against full workspace, stages `.staging_<id>_<nonce>`, re-parses written bytes from disk, swaps via backup + rollback on `os.replace` failure, and cleans up temp folders.
  - Implemented `delete_agent_bundle()` (protects `is_builtin=True` and any agent referenced by another agent's `allowed_subagents`) and non-destructive `reset_builtin_agents()` (restores built-ins from seed dir / `git show HEAD:agents/...` / startup snapshot while keeping custom agents untouched).
- **`backend/bludai/engine/migrator.py` [NEW]:**
  - Added isolated, one-time idempotent `migrate_legacy_configs()` importing non-deprecated model pins from `.bludai_roles.json` / `.bludai_agents.json` and converting custom legacy specialists into validated `agents/<id>/` bundles without embedding hardcoded defaults in Python.
- **`backend/bludai/engine/__init__.py` [NEW]:**
  - Re-exported guardrail, loader, and migration APIs.
- **Default Hybrid Bundles under `agents/` [NEW — 12 files]:**
  - `agents/lead_orchestrator/{config.json,prompt.md}` (`supervisor`, `require_plan_first: "adaptive"`, `allow_direct_execution: false`, aliases `["Supervisor", "Lead"]`)
  - `agents/researcher/{config.json,prompt.md}` (`worker`, `web_search`/`web_fetch`/`write_artifact`/`read_artifact`)
  - `agents/codebase_explorer/{config.json,prompt.md}` (`worker`, aliases `["Explorer"]`)
  - `agents/coder/{config.json,prompt.md}` (`worker`, `allow_direct_execution: true`, aliases `["Developer", "Executor"]`)
  - `agents/code_reviewer/{config.json,prompt.md}` (`worker`, aliases `["Reviewer"]`)
  - `agents/citation_verifier/{config.json,prompt.md}` (`post_processor`, aliases `["CitationVerifier"]`)
  - All 6 bundles keep `llm.temperature: null` and `llm.reasoning_effort: null` by default.
- **`backend/tests/test_engine_loader.py` [NEW]:**
  - Added 7 comprehensive offline tests covering real `agents/` load, alias resolution, single-pass prompt rendering, schema/missing-file/ID-mismatch errors, unknown tools/subagents, supervisor privilege guard, self & 3-node indirect cycle detection, placeholder/code-fence checks, atomic save + rollback on `os.replace` failure, delete protection, non-destructive built-in reset, and idempotent legacy JSON migration.
- **Knowledge Graph & `.gitignore` Audit:**
  - Ran `graphify update .` (exit `0`).
  - Verified `agents/` is tracked while `.env`, `.bludai_settings.json`, `.bludai_roles.json`, `.bludai_agents.json`, `.bludai_agents_migrated.json`, `eval_results.json`, `web-ui/dist`, and `graphify-out/` are ignored.

### Verification Snapshot
- **PASS** — `test_engine_loader`: `7/7` passed (`0.423s`); full backend suite: `62/62` passed (`14.991s`); eval `--dry-run`: `15` prompts validated; `graphify update .`: exit `0`. See [result_agent.md](result_agent.md#step-2--guardrails-hybrid-bundle-loader-legacy-migrator--default-agents).

---

## Step 3 — Context Manager, LLM Client & Unified `AgentRuntime`

- **Date:** 2026-12-11
- **Status:** Complete, Verified & Pushed
- **Commit:** `update context manager and client`

### Changes Applied
- **`backend/bludai/core/llm_client.py` [MODIFIED]:**
  - Extended `get_llm_client()` with optional keyword-only `reasoning_effort`, `timeout`, and `max_retries` while preserving `temperature=None` (omitted from `ChatOpenAI(**kwargs)` when unset). Passed `reasoning_effort` directly on `ChatOpenAI` (verified warning-free on `langchain-openai 1.8.7`).
  - Added `invoke_with_fallback()` implementing bounded primary retries (`1 + max_retries_per_task`), automatic failover to `fallback_model`, optional tool binding, injectable `client_factory`, and `(response, used_model_id, used_fallback)` return tuple.
- **`backend/bludai/engine/context_manager.py` [NEW]:**
  - Added `build_task_payload()`, `format_task_prompt()`, `maybe_offload_output()` (auto-offloads oversized raw tool outputs or summaries exceeding `offload_threshold_chars` into thread-jailed `artifact://offload_*.md` files via `get_thread_artifacts_dir` + `safe_join_and_resolve` and returns compact preview + URI), and `assemble_task_result()`.
- **`backend/bludai/engine/runtime.py` [NEW]:**
  - Implemented unified `AgentRuntime` (`RuntimePhase`, `RuntimeOutcome`) covering `IDLE -> PLANNING -> PLAN_VALIDATION -> [HUMAN_APPROVAL] -> EXECUTING -> SYNTHESIZING -> COMPLETED | FALLBACK`.
  - Enforced physical tool gating during `PLANNING` (binding strictly `[save_plan]` while omitting execution and `delegate_to_*` tools until `PLAN_VALIDATION` passes), `"adaptive"` 1-turn fast-path answers, `"always"` plan enforcement, and `require_human_approval` LangGraph `interrupt()` + `Command(resume=...)` backed by deterministic `(thread_id, run_id)` `_paused_runtime_state` caching.
  - Supported recursive multi-level `Lead -> Sub-Supervisor -> Worker` delegation via `handoff_factory`, parallel `ThreadPoolExecutor` execution with `contextvars.copy_context()` propagation (plus `defer_delegation=True` hook for Step 4 LangGraph `Send()`), and strict `max_delegation_depth` enforcement (physically omitting `delegate_to_*` at depth limit and blocking fallback calls).
  - Centralized reusable runtime helpers (`extract_think_blocks`, `extract_native_reasoning`, `extract_fallback_tool_calls`, `sanitize_chat_history`, `extract_msg_tokens`, `extract_sources_and_artifacts`, duplicate-call loop breaker using `is_execution_tool()`, cancel tokens, SSE events, and nullable-temperature `resolve_agent_model()`).
- **`backend/bludai/engine/__init__.py` [MODIFIED]:**
  - Re-exported `context_manager` and `runtime` symbols.
- **`backend/tests/test_agent_runtime.py` [NEW]:**
  - Added 7 deterministic offline tests with `_ScriptedLLM` verifying nullable temperature + `reasoning_effort` + `invoke_with_fallback`, `PLANNING` tool omission + `PLAN_VALIDATION` unlock, `"adaptive"` 1-turn fast-path, `require_human_approval` LangGraph `interrupt()` approve/reject resume, 3-level `Lead -> Sub-Supervisor -> Worker` recursion + `max_delegation_depth` cap, fallback recovery + `FALLBACK` exhaustion, and automatic artifact offloading for both raw tool outputs and final summaries.
- **Knowledge Graph & `.gitignore` Audit:**
  - Ran `graphify update .` (exit `0`).
  - Audited `git status --short` and `git check-ignore -v` confirming only Step 3 files are modified/untracked and all secrets/runtime configs/build outputs remain ignored.

### Verification Snapshot
- **PASS** — `test_agent_runtime`: `7/7` passed (`4.376s`); full backend suite: `69/69` passed (`12.955s`); eval `--dry-run`: `15` prompts validated; `graphify update .`: exit `0`. See [result_agent.md](result_agent.md#step-3--context-manager-llm-client--unified-agentruntime).

---

## Step 4 — Graph & Node Cutover + Compatibility Shims

- **Date:** 2026-12-12
- **Status:** Complete, Verified & Pushed
- **Commit:** `graph update`

### Changes Applied
- **`backend/bludai/core/llm_client.py` [MODIFIED]:**
  - Added `_call_client_factory()` using `inspect.signature()` (including `MagicMock.side_effect` inspection) so `invoke_with_fallback()` forwards `reasoning_effort`, `timeout`, and `max_retries` cleanly while staying compatible with legacy 3-argument `(role, model_id, temperature)` client factories.
  - Added optional `runnable_cache` parameter to `invoke_with_fallback()` so healthy primary runnables (`ChatOpenAI` + bound tools) are reused across ReAct turns inside an agent run and evicted automatically on error retries.
- **`backend/bludai/engine/runtime.py` & `backend/bludai/engine/__init__.py` [MODIFIED]:**
  - Added `format_sources_block()`, optional `settings_fn` on `resolve_agent_model()`, and optional `settings_fn`/`emit_event_fn` hooks on `AgentRuntime.__init__()`.
  - Added `AgentRuntime.run_supervisor_turn()` executing one config-driven Lead Orchestrator turn from `agents/lead_orchestrator/{config.json,prompt.md}` with dynamic `delegate_to_<id>` synthesis, `require_plan_first == "always"` physical tool gating (`[save_plan]` only until plan exists), nullable `temperature`, `reasoning_effort`, fallback failover, native/`<think>` reasoning extraction, fallback XML/JSON tool extraction, and `needs_verification` routing against `loader.get_post_processor()`.
  - Added `AgentRuntime.run_post_processor()` executing `agents/citation_verifier/{config.json,prompt.md}` with nullable `temperature` (removing forced `0.0`), `verifier_start`/`verifier_done` SSE telemetry, and fail-open behavior on cancel, empty output, or LLM error.
  - Updated `AgentRuntime.execute_task()` to emit `subagent_done` (`status="error"`) on unknown/disabled targets, avoid emitting `subagent_start` if already cancelled, and cache healthy primary runnables per `run_agent()` invocation.
- **`agents/citation_verifier/config.json` [MODIFIED]:**
  - Set `guardrails.max_retries_per_task` from `1` to `0` so the lightweight fail-open citation post-processor avoids redundant latency retries before failing open (still honoring `fallback_model` when configured).
- **`backend/bludai/core/agent_manager.py` [MODIFIED]:**
  - Removed hardcoded `DEFAULT_AGENTS`, `LEGACY_V1_DEFAULT_IDS`, `ROLE_ALIASES`, and monolithic `.bludai_agents.json` persistence.
  - Converted `AgentManager` into a thin compatibility facade over `engine.loader.AgentLoader` (`get_all_agents`, `get_enabled_agents`, `get_agent`, `get_agent_by_name`, `resolve_agent`, `create_agent`, `update_agent`, `delete_agent`, `reset_to_defaults`, `heal_models_against_live_models`), keeping `temperature` nullable (`None` by default).
- **`backend/bludai/core/models_manager.py` [MODIFIED]:**
  - Dropped hardcoded `CANONICAL_V2_ROLES`, `LEGACY_V1_ROLE_MAP`, and `.bludai_roles.json` persistence.
  - Resolved and persisted per-agent model overrides directly on `agents/<id>/config.json` via `AgentLoader` (`normalize_role_name`, `get_model_for_role`, `set_model_for_role`, `clear_model_for_role`, `get_all_roles`, `_heal_roles_against_live_models`) while keeping `roles` property compatibility and live `/v1/models` filtering/self-healing.
- **`backend/bludai/nodes/supervisor.py`, `worker.py`, `verifier.py` [MODIFIED]:**
  - Replaced hardcoded prompts, temperatures, and duplicate execution loops with thin compatibility shims delegating directly to `AgentRuntime` & `AgentLoader` (re-exporting shared helpers from `engine.runtime` and preserving `get_llm_client`/`agent_manager`/`settings_manager`/`get_store`/`emit_semantic_event` patch points until Step 7 cleanup).
- **`backend/bludai/core/graph.py` [MODIFIED]:**
  - Cut over `lead_agent`, `lead_tools`, `prepare_dispatch`, `subagent_worker`, `collect_reports`, and `citation_verifier` to `AgentLoader` + `AgentRuntime` (with optional `loader` injection on `build_graph()`).
  - Enabled dynamic `delegate_to_<id>` parallel LangGraph `Send()` fan-out alongside legacy `spawn_subagents`, preserving exact tool names (`delegate_to_<id>` or `spawn_subagents`) on fan-in `ToolMessage`s and propagating `delegation_depth` / `inherited_max_depth` so sub-supervisors recurse cleanly.
  - Wired `lead_tools_node` to execute any tool allowed by `lead_orchestrator/config.json`, validate `save_plan` against `ExecutionPlan` & `max_plan_steps`, and enforce `require_human_approval` LangGraph `interrupt()` with early `END` routing on rejection.
- **`backend/bludai/commands.py` [MODIFIED]:**
  - Updated `/models` and `/ask` to read configured agents dynamically from `AgentLoader`, displaying all agents with execution mode / model inheritance and invoking `/ask <Agent>` with the agent's rendered `prompt.md`, resolved model, nullable `temperature`, and `reasoning_effort`.
- **`backend/tests/test_graph_cutover.py` [NEW]:**
  - Added 4 end-to-end Step 4 integration tests covering parallel `delegate_to_*` `Send()` fan-out + nullable-temperature verifier, zero-Python custom sub-supervisor + custom worker recursion with nested source/token rollup, `require_plan_first="always"` + `require_human_approval=True` interrupt/resume, and removal of hardcoded constants + dynamic CLI `/models` & `/ask`.
- **`backend/tests/test_phase2_orchestrator.py` & `backend/tests/test_phase3_server.py` [MODIFIED]:**
  - Updated 4 legacy test blocks (`test_phase2_orchestrator.test_09` and `test_phase3_server.test_10`, `test_11` part 6, `test_12` part 1) that previously patched removed `AGENTS_FILE`/`ROLES_FILE` globals to run the exact same migration, role API, and live-model self-healing assertions against isolated `AgentLoader` + `migrate_legacy_configs()` directories.
- **Knowledge Graph & `.gitignore` Audit:**
  - Ran `graphify update .` (exit `0`).
  - Audited `git status --short` and `git check-ignore -v` confirming only Step 4 files + `docs/agent-engine/` are modified and all secrets/runtime configs/build outputs remain excluded.

### Verification Snapshot
- **PASS** — `test_graph_cutover`: `4/4` passed (`4.371s`); full backend suite: `73/73` passed (`14.183s`); eval `--dry-run`: `15` prompts validated; `graphify update .`: exit `0`. See [result_agent.md](result_agent.md#step-4--graph--node-cutover--compatibility-shims).

---

## Step 5 — Backend-to-UI API Contract (`agents_router.py` & `server.py`)

- **Date:** 2026-12-14
- **Status:** Complete, Verified & Pushed
- **Commit:** `ui update`

### Changes Applied
- **`backend/bludai/api/agents_router.py` [NEW]:**
  - Added dedicated FastAPI `APIRouter(prefix="/api", tags=["agents"])` backed directly by `engine.loader.get_agent_loader()` and `tools.registry.list_available_tools()`:
    - `GET /api/agents` (supports `?enabled_only=true`, returns full hybrid `AgentConfig` + `prompt_md` fields, legacy flat compatibility aliases for pre-Step-6 UI, and `allowed_placeholders`).
    - `POST /api/agents/validate` (dry-run workspace DAG validation returning HTTP `200` on valid candidates or HTTP `422` with structured `{"valid": false, "detail": ..., "issues": [...]}` covering `DELEGATION_CYCLE`, `UNKNOWN_TOOL`, `INVALID_PLACEHOLDER`, `SUPERVISOR_EXECUTION_TOOL`, `SCHEMA_ERROR`, and `UNKNOWN_SUBAGENT` without touching disk).
    - `POST /api/agents` (atomic create with `409 Conflict` duplicate-ID protection, `422` structured errors, nullable `temperature`/`reasoning_effort`, and `recompile_graph()`).
    - `GET /api/agents/{agent_id}` and `GET /api/agents/{agent_id}/files` (returns raw `config.json` & `prompt.md` safely via `safe_join_and_resolve`).
    - `PUT /api/agents/{agent_id}` (atomic partial or full hybrid update preserving explicit `null` clears such as `temperature: null` and `reasoning_effort: null`, keeping built-in flags intact, and leaving disk untouched on `422`).
    - `DELETE /api/agents/{agent_id}` (enforces `BUILTIN_PROTECTED` and `SUBAGENT_DEPENDENCY` guards via HTTP `422`, deletes unreferenced custom bundles cleanly).
    - `POST /api/agents/reset` (non-destructive built-in restoration preserving custom agents).
    - `GET /api/tools` (returns all 15 registered tools with `privilege` metadata).
- **`backend/bludai/api/server.py` [MODIFIED]:**
  - Mounted `agents_router` via `app.include_router(agents_router)` and removed duplicate inline `/api/agents*`, `/api/tools`, `AgentCreateRequest`, and `AgentUpdateRequest`.
  - Switched helper imports directly to `bludai.engine.runtime` (`extract_think_blocks`, `content_to_text`, `dedupe_list`, `dedupe_sources`).
  - Added `@field_validator("temperature", mode="before")` on `ChatRequest` (range `0.0..2.0`, normalizing `null` / empty string `""` cleanly to `None` so unset temperature is never forced).
  - Simplified `GET /api/roles` and `POST /api/roles` to read/write unified `AgentConfig.llm.model` once via `agent_manager`/`models_manager` (covering `lead_orchestrator`/`LeadAgent`, `citation_verifier`/`Verifier`, workers, and custom agents, returning canonical `role` and `agent_id`).
- **`backend/bludai/core/state.py` [MODIFIED]:**
  - Updated `AgentState.temperature` type annotation from `float` to `Optional[float]`.
- **`backend/tests/test_phase3_server.py` [MODIFIED]:**
  - Added `test_13_step5_agents_router_validation_crud_and_files` covering `/api/tools` privileges, `/api/agents` hybrid payload + `allowed_placeholders`, `/api/agents/{id}/files`, `/api/agents/validate` 422 structured errors (unknown tool, bad placeholder, supervisor privilege guard, A->B->A cycle), atomic create/409/PUT temperature-to-null/422 rollback, delete guards (`BUILTIN_PROTECTED` & `SUBAGENT_DEPENDENCY`), and non-destructive `/api/agents/reset`.
  - Added `test_14_step5_roles_sync_nullable_temp_and_sse_resume_parity` covering `/api/roles` sync with `lead_orchestrator` & `citation_verifier`, nullable `"temperature": null` preservation across Lead/Worker/Verifier on `/api/chat/stream`, dynamic `delegate_to_*` SSE parity, and `plan_approval` interrupt + `/api/chat/resume`.
- **Knowledge Graph & `.gitignore` Audit:**
  - Ran `graphify update .` (exit `0`).
  - Audited `git status --short` and `git check-ignore -v` confirming only intended Step 5 files + `docs/agent-engine/` are modified and all secrets/runtime files/build outputs remain excluded.

### Verification Snapshot
- **PASS** — `test_phase3_server`: `14/14` passed (`9.984s`); full backend suite: `75/75` passed (`15.050s`); eval `--dry-run`: `15` prompts validated; `graphify update .`: exit `0`. See [result_agent.md](result_agent.md#step-5--backend-to-ui-api-contract-agents_routerpy--serverpy).

---

## Step 6 — Web UI Hybrid Agent Editor, Hierarchy Graph & Nullable Temperature

- **Date:** 2026-12-15
- **Status:** Complete, Verified & Pushed
- **Commit:** `ui update and graph`

### Changes Applied
- **`web-ui/src/components/AgentWorkplaceModal.jsx` [MODIFIED]:**
  - Replaced the flat legacy specialist editor with a full structured hybrid bundle editor (`normalizeAgentToDraft`, `buildBundlePayload`, `slugifyAgentId`) backing `agents/<id>/{config.json,prompt.md}`:
    - Identity & mode controls: Display Name, CamelCase-aware auto-slugified `id` (editable on create, immutable on edit), Role Title, Aliases, Delegation Directive, `Enabled` switch, and visible 3-option `execution_mode` radio group (`supervisor` | `worker` | `post_processor`).
    - Dynamic delegation multi-select (`capabilities.allowed_subagents`) exposing `delegate_to_<id>` checkboxes for supervisors while preventing circular chains via backend DAG validation.
    - LLM controls: Primary `model`, `fallback_model`, explicit nullable `temperature` toggle (`Use model default (null)` checked by default for new agents and presets; unchecking opens `0.00..2.00` slider + numeric input), and 4-option `reasoning_effort` radio group (`Default (null)` | `low` | `medium` | `high`).
    - Structured `planning_policy` (`require_plan_first`: `always` | `adaptive` | `never`, `require_human_approval`, `max_plan_steps`), `guardrails` (`max_steps`, `max_retries_per_task`, `timeout_seconds`, `max_delegation_depth`, `allow_direct_execution`), and `context_policy` (`pass_full_history`, `offload_raw_outputs_to_artifacts`, `offload_threshold_chars`).
    - Permitted tool cards populated from `GET /api/tools` with functional privilege tags (`read_only`, `planning`, `artifact`, `execution`, `system`), `save_plan` auto-bind indicator, and supervisor privilege locks disabling unchecked `execution` tools unless `allow_direct_execution` is enabled (while flagging any already-bound execution tool for removal or override).
    - Markdown `prompt.md` editor (`resize-y`) with clickable `{{placeholder}}` chips loaded from `GET /api/agents`'s `allowed_placeholders` that insert variables at the textarea cursor position.
    - Read-only `Raw Files` inspector (`GET /api/agents/{id}/files`) displaying `agents/<id>/config.json` and `agents/<id>/prompt.md` with Copy buttons.
    - Live debounced (320ms) + explicit `Validate` + pre-save `POST /api/agents/validate` dry-run displaying structured HTTP `422` `issues` (`[code]`, `field`, `message`) in a focusable `role="alert"` summary (`cancelPendingValidation` aborts pending timers/fetches during submit/delete so stale debounced responses never overwrite save/delete errors).
    - Inline two-step custom agent deletion (`DELETE /api/agents/{id}`) surfacing `422 SUBAGENT_DEPENDENCY` / `BUILTIN_PROTECTED` errors cleanly, built-in protection notice, Escape dismissal, and non-destructive `Reset Built-ins` (`POST /api/agents/reset`) inline confirmation clearly stating custom agents are preserved.
    - Added semantic Configured Agent Bundles directory beneath the topology graph with quick `Enabled` switches and `Edit` buttons, plus explicit loading, error+Retry, and empty states.
- **`web-ui/src/components/AgentWorkplaceGraph.jsx` [MODIFIED]:**
  - Added `buildHierarchicalTopology()` and `buildEdgePath()` to render a deterministic multi-tier hierarchy DAG derived from `execution_mode` and `capabilities.allowed_subagents`: `LeadOrchestrator` (Tier 0) -> Sub-Supervisors -> Workers (with cycle-safe DFS layering and `unlinked` badges for unassigned workers) plus a dedicated `post-processor` verification branch (`CitationVerifier`) with directed SVG arrows.
  - Preserved live parallel trace mode (`showLiveSubagentMode`), live subagent nodes (`graph-subagent-node-*`), animated packet edges during active execution, and Escape-dismissible `subagent-inspector-popover` while upgrading muted labels to WCAG AA contrast (`#a1a1aa` / `text-zinc-400` >= 7.05:1 on `#14161d`).
- **`web-ui/src/components/SettingsModal.jsx` [MODIFIED]:**
  - Upgraded Tab 1 (`Agent & Rules`) to fetch `GET /api/agents` alongside `/api/models` and `/api/roles`, displaying the unified agent model assignment list across supervisors (`LeadAgent`), workers, custom agents, and post-processors (`Verifier`), with accurate `Inherit Lead Default` / `Inherit Subagent Default` labels, mode/disabled indicators, and per-agent temperature visibility.
  - Upgraded Tab 3 (`Defaults & Models`) with a nullable `default_temperature` toggle (`Use agent / model default (null)`) and an explicit `nullable-temperature-note` documenting that `agents/<id>/config.json` defaults `llm.temperature` to `null` for 9Router reasoning/effort model compatibility.
- **`web-ui/src/components/Sidebar.jsx` & `web-ui/src/App.jsx` [MODIFIED]:**
  - Updated `Sidebar.jsx` fleet roster items to semantic keyboard-operable `<button>` elements with compact `SUP` / `POST` mode markers and removed dead `ICON_MAP` / unused icon imports.
  - Updated `App.jsx` initial `temperature` state from `0.5` to `null` (preserving nullable backend defaults unless explicitly set), added `fetchAgents()` inside `SettingsModal`'s `onSettingsUpdated` callback so role-model updates sync immediately, and expanded welcome-screen `Active Fleet Capabilities` to reflect up to 6 enabled agents with mode-accurate summaries.
- **`web-ui/tests/e2e_phase4.mjs` [MODIFIED]:**
  - Upgraded mock backend to the full Step 5 hybrid agent CRUD/validation/files/reset API contract and added Playwright E2E Scenarios 8 and 9 covering hierarchical topology rendering, nullable temperature toggle, supervisor execution-tool lock, placeholder chip insertion, `INVALID_PLACEHOLDER` & `DELEGATION_CYCLE` 422 dry-run banners, Raw Files inspection, `SUBAGENT_DEPENDENCY` delete guard, non-destructive `Reset Built-ins`, Settings unified role list (`LeadAgent` + `Verifier`), and nullable temperature save.
- **Standards, Knowledge Graph & `.gitignore` Audit:**
  - Applied `modern-web-guidance` (`forms`, `accessibility`, `dialog`, `accessible-error-announcement`): visible `<fieldset>`/`<legend>` groups, native radio buttons for 2 to 4 exclusive choices, `spellCheck={false}`/`autoCapitalize="none"`/`autoCorrect="off"` on identifier inputs, keeping submit clickable while shifting keyboard focus to the `role="alert"` validation summary on failure, and semantic roster cards complementing the SVG topology graph.
  - Verified WCAG AA contrast with `antislop-human/contrast-check.py` (replaced `#71717a` `3.74:1` labels with `#a1a1aa` `7.05:1`+ across edited views) and confirmed `0` em dashes (`U+2014`) across all edited UI files.
  - Ran `graphify update .` (exit `0`) and audited `git status` + `git check-ignore -v`.

### Verification Snapshot
- **PASS** — `npm run lint`: `0` warnings, `0` errors (`100ms`); `npm run build`: `0` warnings (`454ms`); `thinkingParser.test.mjs`: `9/9` passed; `e2e_phase4.mjs`: `9/9` Playwright E2E scenarios passed with `0` page/console errors; `graphify update .`: exit `0`. See [result_agent.md](result_agent.md#step-6--web-ui-hybrid-agent-editor-hierarchy-graph--nullable-temperature).

---

## Step 7 — Legacy Cleanup, Live Integration Check & Doc/Graph Sync

- **Date:** 2026-12-18
- **Status:** Complete, Verified & Pushed
- **Commit:** `clean legacy`

### Changes Applied
- **Removed Deprecated Legacy Node Shims [DELETED — 3 files]:**
  - Deleted `backend/bludai/nodes/supervisor.py`, `backend/bludai/nodes/worker.py`, and `backend/bludai/nodes/verifier.py` (preserving `backend/bludai/nodes/extractor.py`, which remains used by CLI `/save_skill`).
- **`backend/bludai/core/graph.py` [MODIFIED]:**
  - Removed all `bludai.nodes.{supervisor,worker,verifier}` imports and wired `lead_agent_node`, `subagent_worker_node`, and `citation_verifier_node` directly onto `AgentRuntime` + `AgentLoader` + `build_task_payload` inside `graph.py`.
- **Migrated Backend Test Mocks Directly to `engine/runtime.py` & `core/graph.py` [MODIFIED — 4 files]:**
  - `backend/tests/test_graph_cutover.py`: replaced `bludai.nodes.{supervisor,worker,verifier}.*` patches with unified `bludai.engine.runtime.get_llm_client` / `emit_semantic_event` patches and added assertions verifying `supervisor.py`, `worker.py`, and `verifier.py` are deleted.
  - `backend/tests/test_phase1_foundation.py`: migrated `test_worker_does_not_double_truncate_read_file` to import `subagent_worker_node` from `bludai.core.graph` using an isolated `AgentLoader` bundle with `offload_raw_outputs_to_artifacts=False`.
  - `backend/tests/test_phase2_orchestrator.py`: migrated all `subagent_worker_node`, `extract_fallback_tool_calls`, `get_llm_client`, `emit_semantic_event`, and `get_store` patches to `bludai.core.graph`, `bludai.engine.runtime`, and `bludai.core.memory`; tested disabled `Researcher` directly via `AgentLoader` and verified all 5 removed node files (`developer.py`, `executor.py`, `supervisor.py`, `worker.py`, `verifier.py`).
  - `backend/tests/test_phase3_server.py`: migrated all `citation_verifier_node` and runtime mock patches to `bludai.core.graph`, `bludai.engine.runtime`, and `bludai.core.memory`; migrated `test_11` model-precedence check directly onto `bludai.engine.runtime.resolve_agent_model(AgentConfig, ...)`.
- **Documentation & Knowledge Graph Sync [MODIFIED — 2 files + graph]:**
  - `README.md`: documented the `agents/<id>/{config.json,prompt.md}` hybrid bundle architecture, dynamic `delegate_to_<id>` handoffs, fail-fast `/api/agents/validate` guardrails, nullable `temperature`/`reasoning_effort`, updated repository layout (`agents/`, `engine/`, `schemas/`, `agents_router.py`, `docs/agent-engine/`), and corrected `node --test tests/thinkingParser.test.mjs`.
  - `docs/testing/TESTING_SCENARIOS.md`: updated Pre-Live Automated Suites (all 8 backend test modules + 9 Playwright E2E scenarios) and upgraded `TS-16` to cover hybrid bundle creation, nullable temperature, `/api/agents/validate` 422 guardrails, live `delegate_to_<id>` delegation with zero Python edits, `SUBAGENT_DEPENDENCY` delete guard, and non-destructive `Reset Built-ins`.
  - Ran `graphify update .` from `d:\Bludai` (exit `0`) so `graphify-out/graph.json` matches the final post-cleanup modules.
- **Live Integration Verification & Cleanup:**
  - Verified live end-to-end execution across running 9Router (`localhost:20128`), FastAPI (`localhost:8000`), and Vite (`localhost:5173`): created `LiveEchoInspector` (`agents/live_echo_inspector/{config.json,prompt.md}`, `llm.temperature: null`) purely in the Web UI, wired it under `lead_orchestrator` via the UI, executed a live multi-agent chat turn where `LeadAgent` delegated via `delegate_to_live_echo_inspector` -> `read_file("README.md")` -> `Citation Verifier` with zero Python edits and zero page/console errors, and cleanly reset/deleted the temporary custom bundle, session, and background processes.

### Verification Snapshot
- **PASS** — Full backend suite: `75/75` passed (`12.085s`); eval `--dry-run`: `15` prompts validated; frontend: `oxlint` `0` warnings/errors, `vite build` `0` warnings, `thinkingParser.test.mjs` `9/9`, Playwright `e2e_phase4.mjs` `9/9`; live 9Router + FastAPI + Vite UI custom-agent delegation smoke test: **PASS** (`17.06s`, `19,746` tokens, `0` errors); `graphify update .`: exit `0`. See [result_agent.md](result_agent.md#step-7--legacy-cleanup-live-integration-check--docgraph-sync).
