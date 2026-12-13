"""
Step 4 Verification Suite — Config-Driven Graph Cutover, Dynamic Handoffs,
Sub-Supervisors, Nullable Temperatures, Unified Managers & Dynamic CLI Commands.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest import mock

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from bludai.core import agent_manager as am_mod
from bludai.core import models_manager as mm_mod
from bludai.core.graph import build_graph
from bludai.engine.loader import DEFAULT_AGENTS_DIR, AgentLoader


class _RecordingLLM:
    def __init__(
        self,
        responses: List[Any],
        *,
        recorder: Optional[List[Dict[str, Any]]] = None,
        role: str = "",
        model_id: str = "",
        temperature: Optional[float] = None,
        bound_tools: Optional[List[str]] = None,
    ):
        self._responses = responses
        self._recorder = recorder if recorder is not None else []
        self.role = role
        self.model_id = model_id
        self.temperature = temperature
        self.bound_tools = list(bound_tools or [])

    def bind_tools(self, tools: List[Any]):
        names = [getattr(t, "name", str(t)) for t in (tools or [])]
        return _RecordingLLM(
            self._responses,
            recorder=self._recorder,
            role=self.role,
            model_id=self.model_id,
            temperature=self.temperature,
            bound_tools=names,
        )

    def invoke(self, messages: List[Any]):
        self._recorder.append(
            {
                "role": self.role,
                "model_id": self.model_id,
                "temperature": self.temperature,
                "bound_tools": list(self.bound_tools),
                "system_prompt": str(getattr(messages[0], "content", "")) if messages else "",
                "message_count": len(messages),
            }
        )
        if not self._responses:
            return AIMessage(content="Done.")
        nxt = self._responses.pop(0)
        return nxt(messages) if callable(nxt) else nxt


class TestStep4GraphCutover(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bludai_s4_cutover_"))
        self.agents_dir = self.tmp / "agents"
        shutil.copytree(DEFAULT_AGENTS_DIR, self.agents_dir)
        self.ws = self.tmp / "workspace"
        self.ws.mkdir(parents=True)
        (self.ws / "alpha.py").write_text("ALPHA = 111\n", encoding="utf-8")
        (self.ws / "beta.py").write_text("BETA = 222\n", encoding="utf-8")
        self.loader = AgentLoader(agents_dir=self.agents_dir, auto_load=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_01_parallel_delegate_to_handoffs_and_nullable_temp_verifier(self):
        """Graph dispatches multiple same-turn delegate_to_* calls via Send() and preserves temperature=None."""
        compiled = build_graph(checkpointer=MemorySaver(), store=InMemoryStore(), loader=self.loader)

        lead_rec: List[Dict[str, Any]] = []
        worker_rec: List[Dict[str, Any]] = []
        verifier_rec: List[Dict[str, Any]] = []

        lead_queue = [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "del_1",
                        "name": "delegate_to_codebase_explorer",
                        "args": {"objective": "Read alpha.py", "max_tool_calls": 4},
                    },
                    {
                        "id": "del_2",
                        "name": "delegate_to_codebase_explorer",
                        "args": {"objective": "Read beta.py", "max_tool_calls": 4},
                    },
                ],
            ),
            AIMessage(content="Draft: ALPHA=111 and BETA=222."),
        ]

        def worker_factory(role=None, model_id=None, temperature=None, **kwargs):
            def _turn(messages):
                task_text = messages[1].content
                fname = "alpha.py" if "alpha.py" in task_text else "beta.py"
                has_tool = any(isinstance(m, ToolMessage) for m in messages)
                if not has_tool:
                    return AIMessage(
                        content="",
                        tool_calls=[{"id": f"rf_{fname}", "name": "read_file", "args": {"filepath": fname}}],
                        usage_metadata={"input_tokens": 20, "output_tokens": 10, "total_tokens": 30},
                    )
                return AIMessage(
                    content=f"Read {fname} cleanly.",
                    usage_metadata={"input_tokens": 25, "output_tokens": 15, "total_tokens": 40},
                )

            return _RecordingLLM(
                [_turn, _turn],
                recorder=worker_rec,
                role=role or "",
                model_id=model_id or "",
                temperature=temperature,
            )

        verifier_queue = [
            AIMessage(
                content="Verified: `alpha.py:L1-L1` has ALPHA=111 and `beta.py:L1-L1` has BETA=222.\n\n### Sources & Artifacts\n- `alpha.py:L1-L1`\n- `beta.py:L1-L1`"
            )
        ]

        custom_events: List[Dict[str, Any]] = []
        with (
            mock.patch(
                "bludai.nodes.supervisor.get_llm_client",
                side_effect=lambda role=None, model_id=None, temperature=None, **kw: _RecordingLLM(
                    lead_queue, recorder=lead_rec, role=role or "", model_id=model_id or "", temperature=temperature
                ),
            ),
            mock.patch("bludai.nodes.worker.get_llm_client", side_effect=worker_factory),
            mock.patch(
                "bludai.nodes.verifier.get_llm_client",
                side_effect=lambda role=None, model_id=None, temperature=None, **kw: _RecordingLLM(
                    verifier_queue, recorder=verifier_rec, role=role or "", model_id=model_id or "", temperature=temperature
                ),
            ),
            mock.patch("bludai.nodes.supervisor.emit_semantic_event"),
            mock.patch("bludai.nodes.worker.emit_semantic_event"),
            mock.patch("bludai.nodes.verifier.emit_semantic_event"),
        ):
            for mode, payload in compiled.stream(
                {
                    "messages": [HumanMessage(content="Compare alpha.py and beta.py")],
                    "project_path": str(self.ws),
                    "project_name": "ws",
                    "verify_citations": True,
                },
                config={"configurable": {"thread_id": "s4_parallel_handoff"}},
                stream_mode=["updates", "custom"],
            ):
                if mode == "custom" and isinstance(payload, dict):
                    custom_events.append(payload)

        state = compiled.get_state({"configurable": {"thread_id": "s4_parallel_handoff"}}).values
        # Nullable temperatures preserved (never forced to 0.2 or 0.0)
        self.assertIsNone(lead_rec[0]["temperature"])
        self.assertIsNone(worker_rec[0]["temperature"])
        self.assertIsNone(verifier_rec[0]["temperature"])

        # Lead bound dynamic delegate_to_* tools from config.json
        self.assertIn("delegate_to_codebase_explorer", lead_rec[0]["bound_tools"])
        self.assertIn("delegate_to_researcher", lead_rec[0]["bound_tools"])

        # Fan-in ToolMessages preserved exact delegate_to_* names & call IDs
        tool_msgs = [m for m in state["messages"] if isinstance(m, ToolMessage)]
        self.assertEqual({m.tool_call_id for m in tool_msgs}, {"del_1", "del_2"})
        self.assertTrue(all(m.name == "delegate_to_codebase_explorer" for m in tool_msgs))

        # Verifier loaded prompt from agents/citation_verifier/prompt.md
        self.assertIn("Citation & Grounding Verifier", verifier_rec[0]["system_prompt"])
        self.assertIn("alpha.py:L1-L1", state["final_draft"])
        self.assertIn("beta.py:L1-L1", state["final_draft"])

        ev_names = [e.get("event") for e in custom_events]
        self.assertEqual(ev_names.count("packet_transfer"), 2)
        self.assertEqual(ev_names.count("subagent_start"), 2)
        self.assertEqual(ev_names.count("subagent_done"), 2)
        self.assertIn("verifier_start", ev_names)
        self.assertIn("verifier_done", ev_names)

    def test_02_custom_sub_supervisor_and_custom_worker_zero_python_edits(self):
        """Adding a custom sub-supervisor + custom worker via AgentLoader works in build_graph() immediately."""
        self.loader.save_agent_bundle(
            {
                "id": "sql_auditor",
                "name": "SQLAuditor",
                "title": "SQL & Schema Auditor",
                "description": "Checks SQL and data files read-only.",
                "execution_mode": "worker",
                "capabilities": {"allowed_tools": ["read_file"], "allowed_subagents": []},
            },
            "You are SQLAuditor. Inspect files carefully.",
        )
        self.loader.save_agent_bundle(
            {
                "id": "audit_sub_lead",
                "name": "AuditSubLead",
                "title": "Audit Sub-Supervisor",
                "description": "Delegates specialized checks to SQLAuditor.",
                "execution_mode": "supervisor",
                "planning_policy": {"require_plan_first": "never"},
                "guardrails": {"max_steps": 6, "max_delegation_depth": 2},
                "capabilities": {"allowed_tools": ["read_artifact"], "allowed_subagents": ["sql_auditor"]},
            },
            "You are AuditSubLead. Delegate reads to sql_auditor.",
        )
        lead = self.loader.get("lead_orchestrator")
        assert lead is not None
        self.loader.save_agent_bundle(
            lead.config.model_copy(
                update={
                    "capabilities": lead.config.capabilities.model_copy(
                        update={"allowed_subagents": ["audit_sub_lead", "sql_auditor"]}
                    )
                }
            ),
            lead.prompt_md,
        )

        compiled = build_graph(checkpointer=MemorySaver(), store=InMemoryStore(), loader=self.loader)

        lead_queue = [
            AIMessage(
                content="",
                tool_calls=[{"id": "sub_sup_1", "name": "delegate_to_audit_sub_lead", "args": {"objective": "Audit alpha.py"}}],
            ),
            AIMessage(content="Lead final: AuditSubLead + SQLAuditor verified ALPHA=111."),
        ]
        role_queues = {
            "AuditSubLead": [
                AIMessage(
                    content="",
                    tool_calls=[{"id": "child_1", "name": "delegate_to_sql_auditor", "args": {"objective": "Read alpha.py"}}],
                    usage_metadata={"input_tokens": 30, "output_tokens": 10, "total_tokens": 40},
                ),
                AIMessage(
                    content="AuditSubLead confirmed SQLAuditor read alpha.py.",
                    usage_metadata={"input_tokens": 40, "output_tokens": 15, "total_tokens": 55},
                ),
            ],
            "SQLAuditor": [
                AIMessage(
                    content="",
                    tool_calls=[{"id": "sql_rf_1", "name": "read_file", "args": {"filepath": "alpha.py"}}],
                    usage_metadata={"input_tokens": 20, "output_tokens": 10, "total_tokens": 30},
                ),
                AIMessage(
                    content="SQLAuditor verified ALPHA = 111 in alpha.py.",
                    usage_metadata={"input_tokens": 25, "output_tokens": 10, "total_tokens": 35},
                ),
            ],
        }
        lead_rec: List[Dict[str, Any]] = []

        with (
            mock.patch(
                "bludai.nodes.supervisor.get_llm_client",
                side_effect=lambda role=None, model_id=None, temperature=None, **kw: _RecordingLLM(
                    lead_queue, recorder=lead_rec, role=role or ""
                ),
            ),
            mock.patch(
                "bludai.nodes.worker.get_llm_client",
                side_effect=lambda role=None, model_id=None, temperature=None, **kw: _RecordingLLM(
                    role_queues[role], role=role or ""
                ),
            ),
            mock.patch("bludai.nodes.supervisor.emit_semantic_event"),
            mock.patch("bludai.nodes.worker.emit_semantic_event"),
        ):
            res = compiled.invoke(
                {
                    "messages": [HumanMessage(content="Audit alpha.py")],
                    "project_path": str(self.ws),
                    "verify_citations": False,
                },
                config={"configurable": {"thread_id": "s4_sub_sup"}},
            )

        self.assertIn("delegate_to_audit_sub_lead", lead_rec[0]["bound_tools"])
        self.assertIn("delegate_to_sql_auditor", lead_rec[0]["bound_tools"])
        self.assertIn("ALPHA=111", res["final_draft"])
        # Nested child source & tokens rolled up into parent AgentState
        self.assertTrue(any("alpha.py" in s["ref"] for s in res["collected_sources"]))
        sub_tok_total = sum(t["total"] for t in res["subagent_tokens"])
        self.assertEqual(sub_tok_total, 40 + 55 + 30 + 35)

    def test_03_lead_plan_first_always_and_human_approval_interrupt(self):
        """require_plan_first='always' withholds delegation tools until plan saved; require_human_approval interrupts."""
        lead = self.loader.get("lead_orchestrator")
        assert lead is not None
        self.loader.save_agent_bundle(
            lead.config.model_copy(
                update={
                    "planning_policy": lead.config.planning_policy.model_copy(
                        update={"require_plan_first": "always", "require_human_approval": True}
                    )
                }
            ),
            lead.prompt_md,
        )
        compiled = build_graph(checkpointer=MemorySaver(), store=InMemoryStore(), loader=self.loader)
        lead_rec: List[Dict[str, Any]] = []
        lead_queue = [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "plan_1",
                        "name": "save_plan",
                        "args": {"steps": [{"id": "s1", "title": "Inspect alpha.py", "status": "in_progress"}]},
                    }
                ],
            ),
            AIMessage(content="Completed after plan approval."),
        ]

        cfg = {"configurable": {"thread_id": "s4_hitl_plan"}}
        with (
            mock.patch(
                "bludai.nodes.supervisor.get_llm_client",
                side_effect=lambda role=None, model_id=None, temperature=None, **kw: _RecordingLLM(
                    lead_queue, recorder=lead_rec, role=role or ""
                ),
            ),
            mock.patch("bludai.nodes.supervisor.emit_semantic_event"),
        ):
            r1 = compiled.invoke(
                {
                    "messages": [HumanMessage(content="Audit workspace")],
                    "project_path": str(self.ws),
                    "verify_citations": False,
                },
                config=cfg,
            )
            self.assertIn("__interrupt__", r1)
            self.assertEqual(r1["__interrupt__"][0].value["type"], "plan_approval")
            # Turn 1 physically bound ONLY save_plan (delegation tools withheld!)
            self.assertEqual(lead_rec[0]["bound_tools"], ["save_plan"])

            r2 = compiled.invoke(Command(resume={"approved": True}), config=cfg)
            self.assertNotIn("__interrupt__", r2)
            self.assertEqual(r2["final_draft"], "Completed after plan approval.")
            # Turn 2 unlocked delegation tools after plan saved & approved
            self.assertIn("delegate_to_codebase_explorer", lead_rec[1]["bound_tools"])

    def test_04_no_hardcoded_constants_and_dynamic_cli_commands(self):
        """Legacy hardcoded defaults are removed; AgentManager, ModelsManager, and CLI commands read AgentLoader."""
        self.assertFalse(hasattr(am_mod, "DEFAULT_AGENTS"))
        self.assertFalse(hasattr(am_mod, "LEGACY_V1_DEFAULT_IDS"))
        self.assertFalse(hasattr(am_mod, "ROLE_ALIASES"))
        self.assertFalse(hasattr(mm_mod, "CANONICAL_V2_ROLES"))
        self.assertFalse(hasattr(mm_mod, "LEGACY_V1_ROLE_MAP"))

        # Custom agent saved to loader is immediately visible in ModelsManager and /models + /ask
        self.loader.save_agent_bundle(
            {
                "id": "doc_writer",
                "name": "DocWriter",
                "title": "Documentation Specialist",
                "description": "Writes clean markdown docs.",
                "execution_mode": "worker",
                "capabilities": {"allowed_tools": ["read_file"], "allowed_subagents": []},
            },
            "You are DocWriter.",
        )
        mm = mm_mod.ModelsManager(loader=self.loader)
        mm.set_model_for_role("DocWriter", "ag/claude-sonnet-5-5")
        self.assertEqual(mm.get_model_for_role("doc_writer"), "ag/claude-sonnet-5-5")
        self.assertEqual(self.loader.get("doc_writer").config.llm.model, "ag/claude-sonnet-5-5")

        from bludai import commands as cmd_mod

        printed: List[str] = []
        fake_llm = _RecordingLLM([AIMessage(content="Docs draft ready.")])
        with (
            mock.patch("bludai.engine.loader.get_agent_loader", return_value=self.loader),
            mock.patch.object(mm_mod, "models_manager", mm),
            mock.patch.object(mm, "get_available_models", return_value=["ag/gemini-4-hydrogen", "ag/claude-sonnet-5-5"]),
            mock.patch.object(mm, "get_best_default_model", return_value="ag/gemini-4-hydrogen"),
            mock.patch.object(cmd_mod.console, "print", side_effect=lambda *a, **kw: printed.append(" ".join(str(x) for x in a))),
            mock.patch("bludai.core.llm_client.get_llm_client", return_value=fake_llm) as mock_client,
        ):
            cmd_mod.cmd_models("", {})
            self.assertTrue(any("DocWriter" in line for line in printed))
            cmd_mod.cmd_ask("DocWriter Write README", {})
            mock_client.assert_called_once()
            self.assertEqual(mock_client.call_args.kwargs["model_id"], "ag/claude-sonnet-5-5")
            self.assertIsNone(mock_client.call_args.kwargs["temperature"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
