# Bludai Config-Driven Multi-Agent Engine — Test Results & Fix Recommendations

Tracks real verification runs, edge-case findings, and fix recommendations for each migration step in [plan_agent.md](plan_agent.md).

**Rules for Agents Updating This File:**
- Record **only** real observed outputs from commands actually executed after the final edit of each step.
- Include exact command strings, exit codes, pass/fail/skipped counts, failures, and actionable fix recommendations (P0/P1/P2).
- Never extrapolate or report unrun checks as passing.

---

## Baseline (Pre-Refactor State Before Step 1)

- **Reference Snapshot:** Observed from working tree inspection and prior test records in [docs/testing/update.md](../testing/update.md) (`2026-12-08`) before starting this refactoring:
  - Backend agents currently split across `backend/bludai/core/agent_manager.py` (`DEFAULT_AGENTS`, `LEGACY_V1_DEFAULT_IDS`), `core/models_manager.py` (`CANONICAL_V2_ROLES`, `.bludai_roles.json`), `core/graph.py`, `nodes/{supervisor,worker,verifier}.py`, and `tools/{registry,lead_tools}.py`.
  - No `agents/<id>/` directory, `backend/bludai/schemas/`, or `backend/bludai/engine/` exist yet.
- **Note:** Re-run baseline checks cleanly if any workspace edits landed after `2026-12-08` before starting Step 1.

---

## Step 1 — Schemas, Tool Privilege Registry & Dynamic Handoff Factory

- **Status:** PASS (`2026-12-09`)

### Commands & Observed Results
| Check | Command | Exit Code | Result |
| :--- | :--- | :--- | :--- |
| Schema & Handoff tests | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest tests.test_engine_schemas -v` | `0` | **PASS** — `Ran 11 tests in 0.014s — OK` (`TestAgentConfigSchema`: 4, `TestExecutionContracts`: 2, `TestToolPrivilegeRegistry`: 2, `TestHandoffFactory`: 3) |
| Full backend suite | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe -m unittest discover -s tests -v` | `0` | **PASS** — `Ran 55 tests in 18.371s — OK` (`44` existing + `11` new Step 1 tests; `0` failures, `0` errors) |
| Eval harness dry-run | `cd d:\Bludai\backend; $env:PYTHONIOENCODING="utf-8"; .\.venv\Scripts\python.exe evals\run_research_evals.py --dry-run` | `0` | **PASS** — `15` prompts validated across `5` categories (`3` each) |
| Graphify update | `cd d:\Bludai; graphify update .` | `0` | **PASS** — AST graph updated cleanly |
| `.gitignore` & status audit | `cd d:\Bludai; git status --short; git check-ignore -v backend/.env backend/.bludai_settings.json backend/.bludai_roles.json backend/.bludai_agents.json backend/eval_results.json web-ui/dist graphify-out` | `0` | **PASS** — Only intended Step 1 files + `docs/agent-engine/` present; all secrets/runtime configs/build outputs ignored |

### Bugs, Edge Cases & Fix Recommendations
- **Edge cases verified & handled proactively in Step 1:**
  - `AGENT_ID_RE` capped at 52 chars (`^[a-z][a-z0-9_]{1,51}$`) so `delegate_to_<id>` never exceeds OpenAI's 64-character function-name limit.
  - `LLMConfig` converts empty strings (`""` / whitespace) on `reasoning_effort` and `fallback_model` to `None` so JSON/UI form blanks never trip `Literal` validation or send empty parameters upstream.
  - `parse_handoff_tool_calls()` accepts legacy `output_format` arg alias mapped to `expected_output` for open-model tolerance while still enforcing strict `allowed_subagents` whitelisting.
- **Note for Step 2 / Step 6 (Low / Info):**
  - `save_plan` is now registered in `ALL_TOOLS` / `TOOL_METADATA` with `"privilege": "planning"` (`15` total registered tools). In Step 2 (`guardrails.py`) and Step 6 (`AgentWorkplaceModal.jsx`), keep `save_plan` badge/privilege display clear so supervisors with `require_plan_first != "never"` receive planning tools only during the `PLANNING` phase rather than relying on manual user selection.
- **No P0/P1/P2 failures observed in Step 1.**

---

## Step 2 — Guardrails, Hybrid Bundle Loader, Legacy Migrator & Default `agents/`

- **Status:** Pending

### Commands & Observed Results
| Check | Command | Exit Code | Result |
| :--- | :--- | :--- | :--- |
| Loader, Cycle & Validation tests | *(pending)* | - | - |
| Existing backend suite | `python -m unittest discover -s tests -v` | - | - |

### Bugs, Edge Cases & Fix Recommendations
- *(To be recorded.)*

---

## Step 3 — Context Manager, LLM Client & Unified `AgentRuntime`

- **Status:** Pending

### Commands & Observed Results
| Check | Command | Exit Code | Result |
| :--- | :--- | :--- | :--- |
| Runtime State Machine tests | *(pending)* | - | - |
| Existing backend suite | `python -m unittest discover -s tests -v` | - | - |

### Bugs, Edge Cases & Fix Recommendations
- *(To be recorded.)*

---

## Step 4 — Graph & Node Cutover + Compatibility Shims

- **Status:** Pending

### Commands & Observed Results
| Check | Command | Exit Code | Result |
| :--- | :--- | :--- | :--- |
| Full backend regression | `python -m unittest discover -s tests -v` | - | - |
| Eval harness dry-run | `python evals/run_research_evals.py --dry-run` | - | - |

### Bugs, Edge Cases & Fix Recommendations
- *(To be recorded.)*

---

## Step 5 — Backend-to-UI API Contract (`agents_router.py` & `server.py`)

- **Status:** Pending

### Commands & Observed Results
| Check | Command | Exit Code | Result |
| :--- | :--- | :--- | :--- |
| Server / API tests | `python -m unittest discover -s tests -v` | - | - |

### Bugs, Edge Cases & Fix Recommendations
- *(To be recorded.)*

---

## Step 6 — Web UI Hybrid Agent Editor, Hierarchy Graph & Nullable Temperature

- **Status:** Pending

### Commands & Observed Results
| Check | Command | Exit Code | Result |
| :--- | :--- | :--- | :--- |
| Frontend lint | `npm run lint` | - | - |
| Frontend build | `npm run build` | - | - |
| Frontend unit tests | `node --test tests/thinkingParser.test.mjs` | - | - |
| Frontend E2E tests | `node tests/e2e_phase4.mjs` | - | - |

### Bugs, Edge Cases & Fix Recommendations
- *(To be recorded.)*

---

## Step 7 — Legacy Cleanup, Live Integration Check & Doc/Graph Sync

- **Status:** Pending

### Commands & Observed Results
| Check | Command | Exit Code | Result |
| :--- | :--- | :--- | :--- |
| Full backend suite | `python -m unittest discover -s tests -v` | - | - |
| Frontend full suite | `npm run lint && npm run build && node --test tests/thinkingParser.test.mjs && node tests/e2e_phase4.mjs` | - | - |
| Live 9Router + UI custom-agent E2E | *(pending)* | - | - |
| Graphify update | `graphify update .` | - | - |

### Final Audit & Fix Recommendations
- *(To be recorded.)*
