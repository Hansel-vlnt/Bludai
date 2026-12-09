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

- **Date:** *(pending)*
- **Status:** Pending
- **Commit:** *(awaiting user commit message)*

### Changes Applied
- *(To be written by executing agent before commit/push.)*

### Verification Snapshot
- *(Brief pass/fail summary linking to [result_agent.md](result_agent.md#step-2--guardrails-hybrid-bundle-loader-legacy-migrator--default-agents).)*

---

## Step 3 — Context Manager, LLM Client & Unified `AgentRuntime`

- **Date:** *(pending)*
- **Status:** Pending
- **Commit:** *(awaiting user commit message)*

### Changes Applied
- *(To be written by executing agent before commit/push.)*

### Verification Snapshot
- *(Brief pass/fail summary linking to [result_agent.md](result_agent.md#step-3--context-manager-llm-client--unified-agentruntime).)*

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
