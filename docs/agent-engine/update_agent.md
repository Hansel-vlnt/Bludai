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

- **Date:** *(pending)*
- **Status:** Pending
- **Commit:** *(awaiting user commit message)*

### Changes Applied
- *(To be written by executing agent before commit/push.)*

### Verification Snapshot
- *(Brief pass/fail summary linking to [result_agent.md](result_agent.md#step-4--graph--node-cutover--compatibility-shims).)*

---

## Step 5 — Backend-to-UI API Contract (`agents_router.py` & `server.py`)

- **Date:** *(pending)*
- **Status:** Pending
- **Commit:** *(awaiting user commit message)*

### Changes Applied
- *(To be written by executing agent before commit/push.)*

### Verification Snapshot
- *(Brief pass/fail summary linking to [result_agent.md](result_agent.md#step-5--backend-to-ui-api-contract-agents_routerpy--serverpy).)*

---

## Step 6 — Web UI Hybrid Agent Editor, Hierarchy Graph & Nullable Temperature

- **Date:** *(pending)*
- **Status:** Pending
- **Commit:** *(awaiting user commit message)*

### Changes Applied
- *(To be written by executing agent before commit/push.)*

### Verification Snapshot
- *(Brief pass/fail summary linking to [result_agent.md](result_agent.md#step-6--web-ui-hybrid-agent-editor-hierarchy-graph--nullable-temperature).)*

---

## Step 7 — Legacy Cleanup, Live Integration Check & Doc/Graph Sync

- **Date:** *(pending)*
- **Status:** Pending
- **Commit:** *(awaiting user commit message)*

### Changes Applied
- *(To be written by executing agent before commit/push.)*

### Verification Snapshot
- *(Brief pass/fail summary linking to [result_agent.md](result_agent.md#step-7--legacy-cleanup-live-integration-check--docgraph-sync).)*
