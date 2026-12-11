import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, TypedDict
from unittest import mock

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from bludai.core import llm_client as lc_mod
from bludai.engine import (
    DEFAULT_AGENTS_DIR,
    AgentLoader,
    AgentRuntime,
    RuntimePhase,
)
from bludai.tools import artifact_tools as art_mod


class _ScriptedLLM:
    """Deterministic scripted LLM that records bound tool names, model params, and invocations."""

    def __init__(
        self,
        responses: List[Any],
        *,
        recorder: Optional[List[Dict[str, Any]]] = None,
        model_id: str = "scripted-model",
        temperature: Optional[float] = None,
        reasoning_effort: Optional[str] = None,
        bound_tools: Optional[List[str]] = None,
    ):
        self._responses = responses
        self._recorder = recorder if recorder is not None else []
        self.model_id = model_id
        self.temperature = temperature
        self.reasoning_effort = reasoning_effort
        self.bound_tools = list(bound_tools or [])

    def bind_tools(self, tools: List[Any]):
        names = [getattr(t, "name", str(t)) for t in (tools or [])]
        return _ScriptedLLM(
            self._responses,
            recorder=self._recorder,
            model_id=self.model_id,
            temperature=self.temperature,
            reasoning_effort=self.reasoning_effort,
            bound_tools=names,
        )

    def invoke(self, messages: List[Any]):
        self._recorder.append(
            {
                "model_id": self.model_id,
                "temperature": self.temperature,
                "reasoning_effort": self.reasoning_effort,
                "bound_tools": list(self.bound_tools),
                "message_count": len(messages),
                "last_message": str(getattr(messages[-1], "content", "")) if messages else "",
            }
        )
        if not self._responses:
            return AIMessage(content="Default scripted completion.")
        nxt = self._responses.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


class TestAgentRuntimeStep3(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="bludai_runtime_s3_"))
        self.agents_dir = self.tmp_dir / "agents"
        shutil.copytree(DEFAULT_AGENTS_DIR, self.agents_dir)
        self.workspace_dir = self.tmp_dir / "workspace"
        self.workspace_dir.mkdir(parents=True)
        (self.workspace_dir / "sample.py").write_text("line1 = 'alpha'\nline2 = 'beta'\nline3 = 'gamma'\n", encoding="utf-8")
        self.artifacts_dir = self.tmp_dir / "artifacts"
        self.artifacts_dir.mkdir(parents=True)
        self.loader = AgentLoader(agents_dir=self.agents_dir, auto_load=True)

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_01_llm_client_nullable_temperature_reasoning_effort_and_fallback(self):
        captured: List[Dict[str, Any]] = []

        def _fake_chat_openai(**kwargs):
            captured.append(kwargs)
            return mock.MagicMock()

        with mock.patch.object(lc_mod, "ChatOpenAI", side_effect=_fake_chat_openai):
            lc_mod.get_llm_client(
                role="LeadAgent",
                model_id="ag/gemini-4-hydrogen-high",
                temperature=None,
                reasoning_effort="high",
            )
            lc_mod.get_llm_client(
                role="Coder",
                model_id="ag/gemini-4-hydrogen",
                temperature=0.3,
                reasoning_effort=None,
            )

        self.assertNotIn("temperature", captured[0])
        self.assertEqual(captured[0]["reasoning_effort"], "high")
        self.assertEqual(captured[1]["temperature"], 0.3)
        self.assertNotIn("reasoning_effort", captured[1])

        # invoke_with_fallback retries primary (1 + max_retries_per_task), then succeeds on fallback_model
        calls: List[str] = []

        def _factory(role=None, model_id=None, **kwargs):
            calls.append(model_id)
            if model_id == "primary-down":
                return _ScriptedLLM([RuntimeError("503 primary down")], model_id=model_id)
            return _ScriptedLLM([AIMessage(content="Fallback succeeded")], model_id=model_id)

        resp, used_model, used_fb = lc_mod.invoke_with_fallback(
            [HumanMessage(content="hi")],
            role="Researcher",
            model_id="primary-down",
            fallback_model="fallback-ok",
            max_retries_per_task=1,
            client_factory=_factory,
        )
        self.assertEqual(calls, ["primary-down", "primary-down", "fallback-ok"])
        self.assertEqual(used_model, "fallback-ok")
        self.assertTrue(used_fb)
        self.assertEqual(resp.content, "Fallback succeeded")

    def test_02_planning_phase_omits_execution_and_delegation_tools_until_plan_validated(self):
        lead = self.loader.get("lead_orchestrator")
        strict_cfg = lead.config.model_copy(
            update={
                "planning_policy": lead.config.planning_policy.model_copy(
                    update={"require_plan_first": "always", "require_human_approval": False}
                )
            }
        )
        strict_bundle = self.loader.save_agent_bundle(strict_cfg, lead.prompt_md)

        recorder: List[Dict[str, Any]] = []
        queue = [
            # Turn 1 (PLANNING): invalid empty plan -> stays in PLANNING
            AIMessage(
                content="",
                tool_calls=[{"id": "tc_bad_plan", "name": "save_plan", "args": {"steps": []}}],
            ),
            # Turn 2 (PLANNING retry): valid plan -> PLAN_VALIDATION -> EXECUTING
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "tc_plan",
                        "name": "save_plan",
                        "args": {
                            "goal": "Inspect repository",
                            "steps": [
                                {"id": "s1", "title": "Inspect sample.py", "status": "in_progress", "assigned_role": "CodebaseExplorer"},
                                {"id": "s2", "title": "Summarize findings", "status": "pending"},
                            ],
                        },
                    }
                ],
            ),
            # Turn 3 (EXECUTING): tools are now unlocked; finishes directly
            AIMessage(content="Execution phase completed after plan validation."),
        ]

        def _factory(role=None, model_id=None, temperature=None, reasoning_effort=None, **kwargs):
            return _ScriptedLLM(
                queue,
                recorder=recorder,
                model_id=model_id or "lead",
                temperature=temperature,
                reasoning_effort=reasoning_effort,
            )

        runtime = AgentRuntime(loader=self.loader, client_factory=_factory)
        outcome = runtime.run_agent(
            strict_bundle,
            messages=[HumanMessage(content="Audit the workspace")],
            thread_id="t_plan_gate",
            project_path=str(self.workspace_dir),
        )

        self.assertEqual(outcome.phase, RuntimePhase.COMPLETED)
        self.assertEqual(outcome.final_text, "Execution phase completed after plan validation.")
        self.assertEqual(len(outcome.plan), 2)
        self.assertEqual(len(recorder), 3)

        # Turns 1 & 2 (PLANNING): ONLY save_plan is bound — no delegation or execution tools!
        self.assertEqual(recorder[0]["bound_tools"], ["save_plan"])
        self.assertEqual(recorder[1]["bound_tools"], ["save_plan"])
        # Turn 3 (EXECUTING): delegation and artifact tools are unlocked!
        self.assertIn("delegate_to_researcher", recorder[2]["bound_tools"])
        self.assertIn("delegate_to_codebase_explorer", recorder[2]["bound_tools"])
        self.assertIn("read_artifact", recorder[2]["bound_tools"])
        self.assertIn("PLANNING", outcome.phase_history)
        self.assertIn("PLAN_VALIDATION", outcome.phase_history)
        self.assertIn("EXECUTING", outcome.phase_history)

    def test_03_adaptive_fast_path_answers_in_one_turn_with_zero_tool_calls(self):
        lead = self.loader.get("lead_orchestrator")
        recorder: List[Dict[str, Any]] = []
        queue = [AIMessage(content="<think>Direct factual answer.</think>A mutex locks a single owner.")]

        def _factory(role=None, model_id=None, temperature=None, reasoning_effort=None, **kwargs):
            return _ScriptedLLM(
                queue,
                recorder=recorder,
                model_id=model_id or "lead",
                temperature=temperature,
                reasoning_effort=reasoning_effort,
            )

        runtime = AgentRuntime(loader=self.loader, client_factory=_factory)
        outcome = runtime.run_agent(
            lead,
            messages=[HumanMessage(content="What is a mutex?")],
            thread_id="t_fast",
            project_path=str(self.workspace_dir),
        )

        self.assertEqual(len(recorder), 1)
        self.assertEqual(recorder[0]["bound_tools"], ["save_plan"])
        self.assertIsNone(recorder[0]["temperature"])
        self.assertEqual(outcome.phase, RuntimePhase.COMPLETED)
        self.assertEqual(outcome.phase_history, ["IDLE", "PLANNING", "COMPLETED"])
        self.assertEqual(outcome.final_text, "A mutex locks a single owner.")
        self.assertNotIn("<think>", outcome.final_text)

    def test_04_require_human_approval_interrupts_and_resumes_in_langgraph(self):
        lead = self.loader.get("lead_orchestrator")
        hitl_cfg = lead.config.model_copy(
            update={
                "planning_policy": lead.config.planning_policy.model_copy(
                    update={"require_plan_first": "always", "require_human_approval": True}
                )
            }
        )
        hitl_bundle = self.loader.save_agent_bundle(hitl_cfg, lead.prompt_md)

        class _GState(TypedDict, total=False):
            prompt: str
            reply: str
            status: str
            phase_history: List[str]

        # Test A: Approve plan -> resumes without repeating planning LLM turn
        recorder_ok: List[Dict[str, Any]] = []
        queue_ok = [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "tc_p1",
                        "name": "save_plan",
                        "args": {"goal": "Deploy check", "steps": [{"id": "s1", "title": "Check tests"}]},
                    }
                ],
            ),
            AIMessage(content="Executed after human approval."),
        ]

        def _factory_ok(role=None, model_id=None, **kwargs):
            return _ScriptedLLM(queue_ok, recorder=recorder_ok, model_id=model_id or "lead")

        rt_ok = AgentRuntime(loader=self.loader, client_factory=_factory_ok)

        def _node_ok(state: _GState, config=None):
            out = rt_ok.run_agent(
                hitl_bundle,
                messages=[HumanMessage(content=state["prompt"])],
                config=config,
                project_path=str(self.workspace_dir),
            )
            return {"reply": out.final_text, "status": out.task_result.status, "phase_history": out.phase_history}

        g1 = StateGraph(_GState)
        g1.add_node("run", _node_ok)
        g1.add_edge(START, "run")
        g1.add_edge("run", END)
        app1 = g1.compile(checkpointer=MemorySaver())

        cfg1 = {"configurable": {"thread_id": "t_hitl_approve"}}
        res_paused = app1.invoke({"prompt": "Run audited plan"}, config=cfg1)
        self.assertIn("__interrupt__", res_paused)
        int_val = res_paused["__interrupt__"][0].value
        self.assertEqual(int_val["type"], "plan_approval")
        self.assertEqual(len(int_val["plan"]), 1)
        self.assertEqual(len(recorder_ok), 1)

        res_done = app1.invoke(Command(resume={"approved": True}), config=cfg1)
        self.assertNotIn("__interrupt__", res_done)
        self.assertEqual(res_done["reply"], "Executed after human approval.")
        self.assertEqual(res_done["status"], "completed")
        self.assertIn("HUMAN_APPROVAL", res_done["phase_history"])
        self.assertIn("EXECUTING", res_done["phase_history"])
        # Exactly 2 LLM calls total (1 planning + 1 executing; planning was NOT repeated on resume)
        self.assertEqual(len(recorder_ok), 2)

        # Test B: Reject plan -> cancels without invoking executing LLM
        recorder_rej: List[Dict[str, Any]] = []
        queue_rej = [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "tc_p2",
                        "name": "save_plan",
                        "args": {"goal": "Risky op", "steps": [{"id": "s1", "title": "Do risky thing"}]},
                    }
                ],
            ),
            AIMessage(content="SHOULD_NOT_RUN"),
        ]
        rt_rej = AgentRuntime(
            loader=self.loader,
            client_factory=lambda role=None, model_id=None, **kw: _ScriptedLLM(queue_rej, recorder=recorder_rej),
        )

        def _node_rej(state: _GState, config=None):
            out = rt_rej.run_agent(
                hitl_bundle,
                messages=[HumanMessage(content=state["prompt"])],
                config=config,
                project_path=str(self.workspace_dir),
            )
            return {"reply": out.final_text, "status": out.task_result.status}

        g2 = StateGraph(_GState)
        g2.add_node("run", _node_rej)
        g2.add_edge(START, "run")
        g2.add_edge("run", END)
        app2 = g2.compile(checkpointer=MemorySaver())
        cfg2 = {"configurable": {"thread_id": "t_hitl_reject"}}
        res_p2 = app2.invoke({"prompt": "Do risky op"}, config=cfg2)
        self.assertIn("__interrupt__", res_p2)
        res_cancel = app2.invoke(Command(resume={"approved": False}), config=cfg2)
        self.assertEqual(res_cancel["status"], "cancelled")
        self.assertIn("rejected", res_cancel["reply"].lower())
        self.assertEqual(len(recorder_rej), 1)

    def test_05_multilevel_lead_sub_supervisor_worker_and_depth_cap(self):
        # Create a mid-tier sub-supervisor delegating to codebase_explorer
        self.loader.save_agent_bundle(
            {
                "id": "audit_sub_sup",
                "name": "AuditLead",
                "title": "Code Audit Sub-Supervisor",
                "description": "Coordinates codebase inspection workers.",
                "execution_mode": "supervisor",
                "planning_policy": {"require_plan_first": "never"},
                "guardrails": {"max_steps": 6, "max_delegation_depth": 2},
                "capabilities": {"allowed_tools": ["read_artifact"], "allowed_subagents": ["codebase_explorer"]},
            },
            "You are AuditLead, a sub-supervisor delegating code reads.",
        )
        lead = self.loader.get("lead_orchestrator")
        lead_cfg = lead.config.model_copy(
            update={
                "planning_policy": lead.config.planning_policy.model_copy(update={"require_plan_first": "never"}),
                "guardrails": lead.config.guardrails.model_copy(update={"max_delegation_depth": 2}),
                "capabilities": lead.config.capabilities.model_copy(
                    update={"allowed_subagents": ["audit_sub_sup", "codebase_explorer"]}
                ),
            }
        )
        lead_bundle = self.loader.save_agent_bundle(lead_cfg, lead.prompt_md)

        # Case A: max_delegation_depth=2 -> Lead (0) -> AuditLead (1) -> CodebaseExplorer (2) succeeds
        role_queues = {
            "LeadAgent": [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "tc_lead_1",
                            "name": "delegate_to_audit_sub_sup",
                            "args": {"objective": "Inspect sample.py via explorer"},
                        }
                    ],
                ),
                AIMessage(content="Final synthesized report: sample.py defines line1='alpha'."),
            ],
            "AuditLead": [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "tc_sub_1",
                            "name": "delegate_to_codebase_explorer",
                            "args": {"objective": "Read sample.py lines 1-3"},
                        }
                    ],
                ),
                AIMessage(content="AuditLead summary: confirmed alpha/beta/gamma in sample.py."),
            ],
            "CodebaseExplorer": [
                AIMessage(
                    content="",
                    tool_calls=[
                        {"id": "tc_read_1", "name": "read_file", "args": {"filepath": "sample.py", "start_line": 1, "end_line": 3}}
                    ],
                ),
                AIMessage(content="Read sample.py:L1-L3 -> alpha, beta, gamma."),
            ],
        }
        recorders: Dict[str, List[Dict[str, Any]]] = {k: [] for k in role_queues}

        def _factory(role=None, model_id=None, **kwargs):
            return _ScriptedLLM(role_queues[role], recorder=recorders[role], model_id=model_id or role)

        runtime = AgentRuntime(loader=self.loader, client_factory=_factory)
        outcome = runtime.run_agent(
            lead_bundle,
            messages=[HumanMessage(content="Audit sample.py")],
            thread_id="t_multilevel",
            project_path=str(self.workspace_dir),
        )

        self.assertEqual(outcome.phase, RuntimePhase.COMPLETED)
        self.assertIn("alpha", outcome.final_text)
        self.assertIn("delegate_to_codebase_explorer", recorders["AuditLead"][0]["bound_tools"])
        self.assertEqual(len(recorders["CodebaseExplorer"]), 2)
        source_refs = [s.ref for s in outcome.task_result.sources]
        self.assertTrue(any("sample.py" in ref for ref in source_refs), f"Expected sample.py citation, got {source_refs}")

        # Case B: max_delegation_depth=1 -> AuditLead at depth=1 must NOT get delegate_to_codebase_explorer
        capped_cfg = lead_cfg.model_copy(
            update={"guardrails": lead_cfg.guardrails.model_copy(update={"max_delegation_depth": 1})}
        )
        capped_bundle = self.loader.save_agent_bundle(capped_cfg, lead.prompt_md)

        capped_queues = {
            "LeadAgent": [
                AIMessage(
                    content="",
                    tool_calls=[
                        {"id": "tc_cap_1", "name": "delegate_to_audit_sub_sup", "args": {"objective": "Inspect directly"}}
                    ],
                ),
                AIMessage(content="Done under depth cap."),
            ],
            "AuditLead": [
                # Even if AuditLead forces a tool call despite omitted binding, runtime blocks it cleanly
                AIMessage(
                    content="",
                    tool_calls=[
                        {"id": "tc_blocked", "name": "delegate_to_codebase_explorer", "args": {"objective": "Should block"}}
                    ],
                ),
                AIMessage(content="Handled directly after depth cap notice."),
            ],
        }
        capped_recorders: Dict[str, List[Dict[str, Any]]] = {"LeadAgent": [], "AuditLead": []}
        rt_cap = AgentRuntime(
            loader=self.loader,
            client_factory=lambda role=None, model_id=None, **kw: _ScriptedLLM(
                capped_queues[role], recorder=capped_recorders[role], model_id=model_id or role
            ),
        )
        cap_out = rt_cap.run_agent(
            capped_bundle,
            messages=[HumanMessage(content="Test depth cap")],
            thread_id="t_depth_cap",
            project_path=str(self.workspace_dir),
        )
        self.assertEqual(cap_out.phase, RuntimePhase.COMPLETED)
        self.assertNotIn("delegate_to_codebase_explorer", capped_recorders["AuditLead"][0]["bound_tools"])
        self.assertIn("Delegation depth limit reached", capped_recorders["AuditLead"][1]["last_message"])

    def test_06_fallback_model_and_retry_exhaustion_transition_to_fallback(self):
        explorer = self.loader.get("codebase_explorer")
        fb_cfg = explorer.config.model_copy(
            update={
                "llm": explorer.config.llm.model_copy(
                    update={"model": "ag/primary-flaky", "fallback_model": "ag/fallback-fast"}
                ),
                "guardrails": explorer.config.guardrails.model_copy(update={"max_retries_per_task": 1}),
            }
        )
        fb_bundle = self.loader.save_agent_bundle(fb_cfg, explorer.prompt_md)

        # Case A: Primary fails twice -> fallback succeeds
        seen_models: List[str] = []

        def _factory_recover(role=None, model_id=None, **kwargs):
            seen_models.append(model_id)
            if model_id == "ag/primary-flaky":
                return _ScriptedLLM([RuntimeError("503 primary unavailable")], model_id=model_id)
            return _ScriptedLLM([AIMessage(content="Recovered on fallback model.")], model_id=model_id)

        rt_rec = AgentRuntime(loader=self.loader, client_factory=_factory_recover)
        out_rec = rt_rec.run_agent(
            fb_bundle,
            messages=[HumanMessage(content="Inspect")],
            thread_id="t_fb_ok",
            project_path=str(self.workspace_dir),
        )
        self.assertEqual(seen_models, ["ag/primary-flaky", "ag/primary-flaky", "ag/fallback-fast"])
        self.assertEqual(out_rec.phase, RuntimePhase.COMPLETED)
        self.assertTrue(out_rec.used_fallback)
        self.assertEqual(out_rec.used_model, "ag/fallback-fast")
        self.assertEqual(out_rec.final_text, "Recovered on fallback model.")

        # Case B: Both primary and fallback fail -> transitions to FALLBACK phase & status
        def _factory_all_fail(role=None, model_id=None, **kwargs):
            return _ScriptedLLM([RuntimeError(f"503 {model_id} offline")], model_id=model_id)

        rt_fail = AgentRuntime(loader=self.loader, client_factory=_factory_all_fail)
        out_fail = rt_fail.run_agent(
            fb_bundle,
            messages=[HumanMessage(content="Inspect")],
            thread_id="t_fb_fail",
            project_path=str(self.workspace_dir),
        )
        self.assertEqual(out_fail.phase, RuntimePhase.FALLBACK)
        self.assertEqual(out_fail.task_result.status, "fallback")
        self.assertIn("503", out_fail.task_result.error or "")

    def test_07_offload_raw_outputs_to_artifacts_writes_artifact_and_compact_summary(self):
        big_file = self.workspace_dir / "huge.txt"
        big_file.write_text("HEADER\n" + ("payload-line-0123456789\n" * 120), encoding="utf-8")

        explorer = self.loader.get("codebase_explorer")
        offload_cfg = explorer.config.model_copy(
            update={
                "context_policy": explorer.config.context_policy.model_copy(
                    update={
                        "offload_raw_outputs_to_artifacts": True,
                        "offload_threshold_chars": 500,
                    }
                )
            }
        )
        offload_bundle = self.loader.save_agent_bundle(offload_cfg, explorer.prompt_md)

        recorder: List[Dict[str, Any]] = []
        huge_summary = "SUMMARY_START: " + ("detailed finding " * 80)
        queue = [
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "tc_big", "name": "read_file", "args": {"filepath": "huge.txt", "start_line": 1, "end_line": 150}}
                ],
            ),
            AIMessage(content=huge_summary),
        ]

        with mock.patch.object(art_mod, "ARTIFACTS_ROOT", str(self.artifacts_dir)):
            rt = AgentRuntime(
                loader=self.loader,
                client_factory=lambda role=None, model_id=None, **kw: _ScriptedLLM(queue, recorder=recorder),
            )
            outcome = rt.run_agent(
                offload_bundle,
                messages=[HumanMessage(content="Read huge.txt")],
                thread_id="t_offload",
                project_path=str(self.workspace_dir),
            )

            # 1. Oversized tool output was offloaded before reaching turn 2 LLM prompt
            self.assertIn("artifact://offload_", recorder[1]["last_message"])
            self.assertLess(len(recorder[1]["last_message"]), 1500)

            # 2. Oversized final summary was also offloaded by assemble_task_result
            self.assertIn("artifact://offload_", outcome.final_text)
            self.assertGreaterEqual(len(outcome.task_result.artifacts), 2)

            # 3. Verify artifact files actually exist on disk with full raw text
            saved_files = list((self.artifacts_dir / "t_offload").glob("offload_*.md"))
            self.assertGreaterEqual(len(saved_files), 2)
            combined_disk_text = "\n".join(p.read_text(encoding="utf-8") for p in saved_files)
            self.assertIn("payload-line-0123456789", combined_disk_text)
            self.assertIn("SUMMARY_START:", combined_disk_text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
