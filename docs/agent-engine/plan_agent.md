# Bludai Config-Driven Multi-Agent Engine — Architecture & Migration Plan

This document defines the audited architecture and incremental step-by-step migration plan to refactor Bludai from hardcoded role-specific Python modules (`supervisor.py`, `worker.py`, `verifier.py`, `DEFAULT_AGENTS`) into a **Config-Driven Multi-Agent Engine** backed by hybrid `.json` + `.md` agent bundles under `agents/`.

---

## 1. Phase 0 — Codebase Audit Summary

### Reusable Infrastructure (Preserve / Extract)
- **State & Thread Memory:** `backend/bludai/core/state.py` (`AgentState`, `PlanStep`, `SubagentReport`, `_reports_reducer`), `memory.py` (`SqliteSaver`, `SqliteStore`), `session_manager.py`, `workspace_manager.py`, `run_manager.py` (cancel tokens & approval scopes), `skills_manager.py`, `telemetry.py`, `vector_store.py`, `path_sanitizer.py`, `settings_manager.py`.
- **Execution Tools (`backend/bludai/tools/`):** `file_tools.py`, `shell_tools.py` (with LangGraph `interrupt()` HITL), `web_tools.py` (SSRF-guarded), `vector_tools.py`, `artifact_tools.py` (`write_artifact`, `read_artifact`, `list_artifacts` under `~/.bludai_artifacts/<thread_id>/`), `time_tools.py`.
- **Runtime Helpers:** `supervisor.py` (`extract_think_blocks`, `_extract_native_reasoning`, `_sanitize_chat_history`), `worker.py` (`extract_fallback_tool_calls`, `_extract_msg_tokens`, `_extract_sources_and_artifacts`, `_paused_subagent_state` HITL interrupt cache, duplicate-call loop breaker, budget wrap-up synthesis), `verifier.py` (`_format_sources_block`, fail-open behavior), `llm_client.py` (`get_llm_client` already omits `temperature` when `None`).
- **API & UI Surfaces:** `api/server.py` (`_stream_graph_events`, `_TurnTraceBuilder`, `_ThinkStreamSplitter`, SSE event contract), `cli.py` (`invoke_with_interrupts`), `web-ui/src/components/{AgentWorkplaceModal,AgentWorkplaceGraph,SettingsModal,Sidebar,TelemetryPanel}.jsx`.

### Hardcoded Behavior to Eliminate
- `backend/bludai/core/agent_manager.py`:
  - `LEGACY_V1_DEFAULT_IDS`, `ROLE_ALIASES`, and `DEFAULT_AGENTS` (hardcoded prompts, tool lists, and `"temperature": 0.2` / `0.1` inside Python).
  - Monolithic `.bludai_agents.json` persistence with no schema validation, privilege boundary, template check, or DAG cycle check.
- `backend/bludai/core/models_manager.py`:
  - Hardcoded `CANONICAL_V2_ROLES`, `LEGACY_V1_ROLE_MAP`, and duplicate per-role overrides in `.bludai_roles.json`.
- `backend/bludai/nodes/supervisor.py`:
  - Hardcoded `_build_lead_system_prompt()`, hardcoded `lead_tools` binding, forced `0.2` fallback temperature (`L254`), and `role="Supervisor"` lookup.
- `backend/bludai/nodes/worker.py`:
  - Hardcoded worker-only execution (cannot delegate to sub-supervisors), hardcoded `[SUBAGENT OPERATING PROTOCOL]`, separate `_resolve_subagent_model()` precedence (`L242`), unconditional `float(..., 0.2)` (`L400`, which would `TypeError` on `None`), and hardcoded `seen_calls.clear()` check on `"create_file"`/`"replace_content"`.
- `backend/bludai/nodes/verifier.py`:
  - Hardcoded verifier prompt + rules (`L76-L88`), forced `temperature=0.0`, `"Verifier"` lookup absent from `agent_manager`.
- `backend/bludai/core/graph.py`:
  - Fixed 6-node graph assuming max 1 delegation hop (`lead_agent -> prepare_dispatch -> subagent_worker -> collect_reports -> lead_agent`), hardcoded tool switch (`save_plan`, `read_artifact`, `list_artifacts`, `spawn_subagents`).
- `backend/bludai/tools/registry.py` vs `lead_tools.py`:
  - Planning/delegation tools split outside `ALL_TOOLS` and lacking execution/privilege classification.

---

## 2. Target Architecture & Hybrid Schema

### Target Monorepo File Layout
```text
d:\Bludai\
├── agents/                                   # Dynamic hybrid agent definitions (Git + UI managed)
│   ├── lead_orchestrator/
│   │   ├── config.json
│   │   └── prompt.md
│   ├── researcher/
│   │   ├── config.json
│   │   └── prompt.md
│   ├── codebase_explorer/
│   │   ├── config.json
│   │   └── prompt.md
│   ├── coder/
│   │   ├── config.json
│   │   └── prompt.md
│   ├── code_reviewer/
│   │   ├── config.json
│   │   └── prompt.md
│   └── citation_verifier/
│       ├── config.json
│       └── prompt.md
└── backend/bludai/
    ├── schemas/
    │   ├── agent_config.py                   # Pydantic v2 AgentConfig, LLMConfig, PlanningPolicy, GuardrailsPolicy, ContextPolicy
    │   └── contracts.py                      # ExecutionPlan, PlanStepContract, TaskPayload, TaskResult
    ├── engine/
    │   ├── runtime.py                        # Unified AgentRuntime (PLANNING -> VALIDATION -> [APPROVAL] -> EXECUTING -> SYNTHESIS)
    │   ├── loader.py                         # Bundle compiler/loader + atomic staging writer
    │   ├── context_manager.py                # Scoped TaskPayload/TaskResult + auto-offloading oversized outputs to artifacts
    │   ├── guardrails.py                     # Cycle detection (DFS), privilege checks, placeholder validator, retry/loop guards
    │   └── migrator.py                       # Isolated one-time importer from legacy .bludai_agents.json / .bludai_roles.json
    ├── tools/
    │   ├── registry.py                       # Static ToolRegistry with privilege metadata
    │   ├── handoff_factory.py                # Dynamic `delegate_to_<id>` synthesis from `allowed_subagents`
    │   └── lead_tools.py                     # Thin Plan schema helpers -> removed/minimal
    └── api/
        └── agents_router.py                  # CRUD + dry-run `/api/agents/validate` + raw files router
```

### Reference `agents/<id>/config.json` Schema (Bludai + 9Router Adapted)
```json
{
  "id": "lead_orchestrator",
  "version": "1.0.0",
  "name": "LeadAgent",
  "title": "Lead Orchestrator",
  "description": "Plans multi-step workflows, delegates isolated tasks to specialists, and synthesizes cited final answers.",
  "execution_mode": "supervisor",
  "aliases": ["Supervisor"],
  "enabled": true,
  "is_builtin": true,
  "ui": { "icon": "Cpu", "color": "#00E5FF" },
  "llm": {
    "provider": "9router",
    "model": "",
    "temperature": null,
    "reasoning_effort": null,
    "fallback_model": null
  },
  "planning_policy": {
    "require_plan_first": "adaptive",
    "require_human_approval": false,
    "max_plan_steps": 6
  },
  "guardrails": {
    "max_steps": 12,
    "max_retries_per_task": 2,
    "timeout_seconds": 120,
    "allow_direct_execution": false,
    "max_delegation_depth": 2
  },
  "capabilities": {
    "allowed_tools": ["read_artifact", "list_artifacts"],
    "allowed_subagents": ["researcher", "codebase_explorer", "coder", "code_reviewer"]
  },
  "context_policy": {
    "pass_full_history": true,
    "offload_raw_outputs_to_artifacts": true,
    "offload_threshold_chars": 6000
  }
}
```

### Key Design Decisions
- **Optional `temperature` (`null` by default) + `reasoning_effort`:** Never force `temperature: 0.2` in code or default configs so 9Router reasoning/effort models (`-low`, `-high`, thinking models) use upstream defaults without HTTP 400 errors. Keep `temperature` and `reasoning_effort` optional per agent.
- **No `DEFAULT_AGENTS` / `LEGACY_V1_DEFAULT_IDS` in Runtime Code:** Shipped agents live as data under `agents/<id>/` (`"is_builtin": true` + `"aliases"` metadata). One-time `.bludai_agents.json` / `.bludai_roles.json` import lives strictly in `engine/migrator.py`.
- **`require_plan_first` Modes (`"always"` | `"adaptive"` | `"never"`):**
  - `"always"`: Physically hides action/delegation tools during `PLANNING`, requiring a validated `ExecutionPlan` before entering `EXECUTING`.
  - `"adaptive"` (default for `lead_orchestrator`): Direct final answers with 0 tool calls complete in 1 turn (`direct_fast_path`); any multi-step task must pass `PLANNING` -> `PLAN_VALIDATION` with action/delegation tools withheld before delegation tools unlock.
  - `"never"`: Skips planning phase (default for atomic workers like `researcher`, `coder`).
- **Parallel Delegation + Sub-Supervisors:** `handoff_factory.py` synthesizes `delegate_to_<id>` per item in `allowed_subagents`. Multiple same-turn `delegate_to_<id>` calls execute concurrently via LangGraph `Send()` (preserving `max_parallel_subagents` concurrency and UI lane streaming). Sub-supervisors run via the exact same `AgentRuntime` up to `max_delegation_depth`.
- **Fail-Fast Validation & Atomic Save:** Both startup loading and `POST /api/agents/validate` + save verify: Pydantic schema, valid `allowed_tools`, existing `allowed_subagents`, DFS DAG cycle detection (`A -> B -> A` rejected), supervisor privilege guard (blocking execution tools unless `allow_direct_execution: true`), and `{{placeholder}}` safety in `prompt.md`. Disk writes stage in temp files, validate the full workspace bundle graph, and swap atomically.

---

## 3. Step-by-Step Execution Roadmap (7 Steps)

### Step 1 — Schemas, Tool Privilege Registry & Dynamic Handoff Factory
- **Files to Create / Edit:**
  - `backend/bludai/schemas/__init__.py`
  - `backend/bludai/schemas/agent_config.py` (`AgentConfig`, `LLMConfig`, `PlanningPolicy`, `GuardrailsPolicy`, `CapabilitiesConfig`, `ContextPolicy`, `UIConfig`)
  - `backend/bludai/schemas/contracts.py` (`ExecutionPlan`, `PlanStepContract`, `TaskPayload`, `TaskResult`)
  - `backend/bludai/tools/registry.py` (add `privilege`: `"read_only" | "planning" | "artifact" | "execution" | "system"` + `TOOL_PRIVILEGE_MAP` + helper `is_execution_tool(tool_id)`)
  - `backend/bludai/tools/handoff_factory.py` (synthesizes `delegate_to_<agent_id>` tools from validated target configs + parses batch dispatch requests)
- **Offline Verification:**
  - Add `backend/tests/test_engine_schemas.py` covering Pydantic defaults (`temperature=None`, `reasoning_effort=None`), invalid fields, `ExecutionPlan`/`TaskPayload`/`TaskResult` contracts, `TOOL_METADATA` privileges, and dynamic `delegate_to_*` schema synthesis.
  - Run `python -m unittest discover -s tests -v`.

### Step 2 — Guardrails, Hybrid Bundle Loader, Legacy Migrator & Default `agents/` Bundles
- **Files to Create:**
  - `backend/bludai/engine/__init__.py`
  - `backend/bludai/engine/guardrails.py` (DFS cycle detector across `allowed_subagents`, unknown tool/subagent validator, `supervisor` privilege check, `prompt.md` safe placeholder validator outside fenced code blocks)
  - `backend/bludai/engine/loader.py` (`AgentRegistry` / `AgentLoader`, safe `{{placeholder}}` renderer, atomic temp-dir staging write + rollback, `delete_agent_bundle` dependency guard, `reset_builtin_agents`)
  - `backend/bludai/engine/migrator.py` (one-time import of legacy `.bludai_agents.json` & `.bludai_roles.json` without hardcoding runtime defaults)
  - `agents/{lead_orchestrator,researcher,codebase_explorer,coder,code_reviewer,citation_verifier}/{config.json,prompt.md}`
- **Offline Verification:**
  - Add `backend/tests/test_engine_loader.py` testing: full default `agents/` load, schema errors, unknown tool IDs, missing subagent refs, self-cycle and indirect cycle (`A -> B -> C -> A`), supervisor binding `run_terminal_command` without `allow_direct_execution`, unresolved `{{bad_var}}`, atomic rollback on bad save, delete protection when referenced, and legacy JSON migration.

### Step 3 — Context Manager, LLM Client Enhancements & Unified `AgentRuntime`
- **Files to Create / Edit:**
  - `backend/bludai/core/llm_client.py` (preserve `temperature=None`, optional `reasoning_effort` in `model_kwargs`, `invoke_with_fallback` support using `fallback_model` + `max_retries_per_task`)
  - `backend/bludai/engine/context_manager.py` (strict `TaskPayload` builder, `TaskResult` assembler, automatic artifact offloading via `artifact_tools` when tool/output length exceeds `offload_threshold_chars`)
  - `backend/bludai/engine/runtime.py` (unified `AgentRuntime` implementing `IDLE -> PLANNING -> PLAN_VALIDATION -> [HUMAN_APPROVAL] -> EXECUTING -> SYNTHESIZING -> COMPLETED | FALLBACK`, preserving `extract_think_blocks`, `extract_fallback_tool_calls`, duplicate-call loop breaker, `_paused_subagent_state` `GraphInterrupt` cache, cancel tokens, token/source extraction, and existing SSE stream events)
- **Offline Verification:**
  - Add `backend/tests/test_agent_runtime.py` with `_ScriptedLLM`:
    - Verify execution & delegation tools are physically omitted during `PLANNING` and unlocked only after `PLAN_VALIDATION`.
    - Verify `"adaptive"` fast-path 1-turn answer with 0 tool calls.
    - Verify `require_human_approval=True` `interrupt()` + `Command(resume=...)`.
    - Verify multi-level `Lead -> Sub-Supervisor -> Worker` recursion & `max_delegation_depth` cap.
    - Verify fallback model & retry exhaustion transition to `FALLBACK` / `error` status.
    - Verify `offload_raw_outputs_to_artifacts` writes `artifact://` and returns compact summary.

### Step 4 — Graph & Node Cutover + Compatibility Shims
- **Files to Edit:**
  - `backend/bludai/core/graph.py` (wire `lead_agent`, parallel `Send()` dispatch of `delegate_to_*` + `spawn_subagents`, sub-supervisor/worker execution, fan-in `TaskResult` aggregation, and `citation_verifier` post-processor config through `AgentRuntime`)
  - `backend/bludai/core/agent_manager.py` (replace hardcoded `DEFAULT_AGENTS` / `LEGACY_V1_DEFAULT_IDS` with thin compatibility facade delegating to `engine/loader.py`)
  - `backend/bludai/core/models_manager.py` (drop hardcoded `CANONICAL_V2_ROLES` / `LEGACY_V1_ROLE_MAP`; resolve model overrides from `loader` agent configs + `settings_manager` + live `/v1/models`)
  - `backend/bludai/nodes/supervisor.py`, `worker.py`, `verifier.py` (convert to thin compatibility shims over `AgentRuntime` & `loader` so existing tests/imports work cleanly before Step 7 removal)
  - `backend/bludai/commands.py` (`/models` & `/ask` read agents dynamically from `loader`)
- **Offline Verification:**
  - Run **all** existing backend unit/integration tests (`python -m unittest discover -s tests -v`: hardening + Phase 1 + Phase 2 + Phase 3 + new engine tests) and `python evals/run_research_evals.py --dry-run`. Fix any broken assumptions in existing mocked tests only if contracts intentionally evolved, and document every change.

### Step 5 — Backend-to-UI API Contract (`api/agents_router.py` & `api/server.py`)
- **Files to Create / Edit:**
  - `backend/bludai/api/agents_router.py` (`GET /api/agents`, `POST /api/agents/validate`, `POST /api/agents`, `PUT /api/agents/{id}`, `DELETE /api/agents/{id}`, `POST /api/agents/reset`, `GET /api/agents/{id}/files`, `GET /api/tools` with `privilege`)
  - `backend/bludai/api/server.py` (mount `agents_router`; simplify `/api/roles` to read/write unified `AgentConfig.llm.model`; handle `"temperature": null` in `ChatRequest` when unset)
- **Offline Verification:**
  - Expand `backend/tests/test_phase3_server.py` with `TestClient` checks covering `/api/agents/validate` (422 structured errors on cycle, bad tool, unresolved template placeholder, supervisor privilege guard), atomic save/delete rollback, `/api/roles` sync with `lead_orchestrator` & `citation_verifier`, and SSE streaming parity on `/api/chat/stream` + `/api/chat/resume`.

### Step 6 — Web UI Hybrid Agent Editor, Hierarchy Graph & Nullable Temperature Controls
- **Files to Edit:**
  - `web-ui/src/components/AgentWorkplaceModal.jsx` (structured editor covering `execution_mode`, `allowed_subagents` multi-select, `planning_policy`, `guardrails`, `context_policy`, optional/nullable `temperature` toggle + `reasoning_effort`, `fallback_model`, Markdown `prompt.md` editor with allowed `{{placeholder}}` chips, real-time `/api/agents/validate` dry-run error display, tool privilege badges/locks for supervisors, delete custom agent button, non-destructive Reset Built-ins UX)
  - `web-ui/src/components/AgentWorkplaceGraph.jsx` (render hierarchical topology from `allowed_subagents` including `LeadOrchestrator`, Sub-Supervisors, Workers, and `CitationVerifier`, plus live parallel trace visualization)
  - `web-ui/src/components/SettingsModal.jsx` (unified role assignment list matching enabled/all agents including `LeadAgent` and `CitationVerifier`, nullable temperature note)
  - `web-ui/tests/e2e_phase4.mjs` (add Playwright scenarios verifying hybrid agent create/validate/cycle-error/save)
- **Verification:**
  - Run `npm run lint` (`0` warnings/errors), `npm run build` (`0` warnings), `node --test tests/thinkingParser.test.mjs`, and `node tests/e2e_phase4.mjs` in `web-ui/`.

### Step 7 — Legacy Module Cleanup, Live Integration Check & Doc/Graph Sync
- **Files to Remove / Clean Up:**
  - Remove deprecated `backend/bludai/nodes/{supervisor,worker,verifier}.py` (or migrate any remaining utilities) and obsolete test mocks pointing directly to removed internal helpers; update `backend/tests/` to target `engine/runtime.py` & `engine/loader.py`.
  - Verify `docs/testing/TESTING_SCENARIOS.md` & `README.md` reflect `agents/<id>/{config.json,prompt.md}` architecture.
  - Run `graphify update .` from `d:\Bludai` so `graphify-out/graph.json` matches the new engine modules.
- **Verification:**
  - Run full backend `unittest` suite, eval `--dry-run`, frontend `lint` + `build` + `thinkingParser.test.mjs` + `e2e_phase4.mjs`, and live smoke checks against running 9Router (`localhost:20128`) + FastAPI (`localhost:8000`) + Vite (`localhost:5173`) verifying custom UI-created agent creation & delegation with zero Python edits.

---

## 4. Per-Step Execution Protocol (Mandatory Workflow)

For **each** step (`Step 1` .. `Step 7`):
1. Implement **only** the current step minimally and cleanly (respecting `AGENTS.md` / ponytail rules and `anti-slop`).
2. Run all relevant checks for the step (plus `graphify update .` when code files changed).
3. Audit `git status` & `.gitignore` to ensure zero secrets (`.env`), runtime configs (`.bludai*`), DBs, logs, or temporary files are staged.
4. Write:
   - What was changed, exact file paths, verification command results, and commit metadata into `docs/agent-engine/update_agent.md`.
   - Detailed test output, pass/fail counts, discovered edge cases, and fix recommendations into `docs/agent-engine/result_agent.md`.
5. **Chat Output Rule:** Do **NOT** print a summary of what the update did in chat. Output only `<Step N complete — checks PASS/FAIL>`, any blocking questions (if any), and **ask the user for the Git commit message**.
6. Once the user gives the commit message, update the commit message label in `docs/agent-engine/update_agent.md`, stage intended files, commit, push to `origin/main`, and pause or proceed per user instruction.
