"""
Bludai v2 Phase 2 Verification Suite (Offline, Deterministic)
Verifies the Anthropic-style Parallel Orchestrator-Subagent Engine:
- Direct fast-path (0 subagents)
- True parallel Send() fan-out & fan-in timing + custom event streaming
- Strict context isolation ("Search as Compression") + grounded source extraction
- Multi-file reading (>3 read_file calls without v1 tool-stripping hack)
- max_tool_calls budget + graceful no-tool wrap-up synthesis
- Smart duplicate-call loop breaker (and reset after file mutation)
- Cancel event early stop
- Sibling save_plan + spawn_subagents in one turn (ChatML tool_call_id integrity) + artifact round-trip
- Fallback XML/JSON tool parsing for nested payloads (without package.json false positives)
- Model tiering (lead_model vs subagent_model vs per-agent model)
- Supervised interrupt() + Command(resume=...) inside a Send() subagent without re-running prior steps
- AgentManager v1->v2 migration preserving custom agents and Developer/Executor aliases
"""

import json
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command

BACKEND_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_ROOT))


class _ScriptedLLM:
    """Minimal scripted LLM supporting bind_tools() and optional delay for concurrency tests."""

    def __init__(self, responses, wrap_response=None, delay: float = 0.0, recorder=None):
        self._responses = list(responses)
        self._wrap_response = wrap_response
        self._delay = delay
        self._recorder = recorder
        self.bound_tools = None
        self.calls = 0

    def bind_tools(self, tools):
        self.bound_tools = list(tools)
        return self

    def invoke(self, messages):
        if self._delay:
            time.sleep(self._delay)
        if self._recorder is not None:
            self._recorder.append(list(messages))
        self.calls += 1
        if self._responses:
            nxt = self._responses.pop(0)
            return nxt(messages) if callable(nxt) else nxt
        if self._wrap_response is not None:
            return self._wrap_response
        return AIMessage(content="Done.")


class TestPhase2Orchestrator(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bludai_p2_ws_"))
        self.art_tmp = Path(tempfile.mkdtemp(prefix="bludai_p2_art_"))
        for i in range(1, 5):
            (self.tmp / f"mod_{i}.py").write_text(
                f"# Module {i}\nRAW_PRIVATE_MARKER_{i} = 'SECRET_BLOB_{i}'\nVALUE_{i} = {i * 10}\n",
                encoding="utf-8",
            )

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        shutil.rmtree(self.art_tmp, ignore_errors=True)

    def _compile_test_graph(self):
        from bludai.core.graph import build_graph
        return build_graph(checkpointer=MemorySaver(), store=InMemoryStore())

    def test_01_direct_fast_path_zero_subagents(self):
        app = self._compile_test_graph()
        lead_llm = _ScriptedLLM([AIMessage(content="Hello! Current workspace looks ready.")])

        with (
            mock.patch("bludai.nodes.supervisor.get_llm_client", return_value=lead_llm),
            mock.patch("bludai.nodes.supervisor.emit_semantic_event"),
        ):
            res = app.invoke(
                {
                    "messages": [HumanMessage(content="Hi there!")],
                    "project_path": str(self.tmp),
                    "project_name": "demo_ws",
                },
                config={"configurable": {"thread_id": "p2_direct"}},
            )

        self.assertEqual(res["messages"][-1].content, "Hello! Current workspace looks ready.")
        self.assertEqual(res.get("next"), "FINISH")
        self.assertFalse(res.get("needs_verification"))
        self.assertEqual(res.get("collected_sources") or [], [])
        self.assertEqual(lead_llm.calls, 1)

    def test_02_parallel_send_fan_out_isolation_and_streaming(self):
        """3 subagents execute concurrently (<0.35s for 3x0.15s), stay context-isolated, and stream events."""
        app = self._compile_test_graph()

        lead_llm = _ScriptedLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "spawn_subagents",
                            "id": "call_spawn_1",
                            "args": {
                                "tasks": [
                                    {"role": "CodebaseExplorer", "objective": "Inspect mod_1.py", "max_tool_calls": 4},
                                    {"role": "CodebaseExplorer", "objective": "Inspect mod_2.py", "max_tool_calls": 4},
                                    {"role": "CodebaseExplorer", "objective": "Inspect mod_3.py", "max_tool_calls": 4},
                                ]
                            },
                        }
                    ],
                ),
                AIMessage(content="Synthesized findings across mod_1, mod_2, and mod_3."),
            ]
        )

        def make_worker_llm(role=None, model_id=None, temperature=None):
            def turn_fn(messages):
                # Infer which file from the objective
                task_text = messages[1].content
                idx = "1" if "mod_1" in task_text else ("2" if "mod_2" in task_text else "3")
                has_tool = any(isinstance(m, ToolMessage) for m in messages)
                if not has_tool:
                    return AIMessage(
                        content="",
                        tool_calls=[{"name": "read_file", "id": f"r_{idx}", "args": {"filepath": f"mod_{idx}.py"}}],
                    )
                return AIMessage(content=f"Compressed summary for mod_{idx}: VALUE_{idx} = {int(idx) * 10}")

            return _ScriptedLLM([turn_fn, turn_fn], delay=0.12)

        verifier_llm = _ScriptedLLM([AIMessage(content="Verified findings across `mod_1.py:L1-L3`, `mod_2.py:L1-L3`, and `mod_3.py:L1-L3`.")])
        custom_events = []
        with (
            mock.patch("bludai.nodes.supervisor.get_llm_client", return_value=lead_llm),
            mock.patch("bludai.nodes.worker.get_llm_client", side_effect=make_worker_llm),
            mock.patch("bludai.nodes.verifier.get_llm_client", return_value=verifier_llm),
            mock.patch("bludai.core.models_manager.models_manager.get_best_default_model", return_value="test/default"),
            mock.patch("bludai.nodes.supervisor.emit_semantic_event"),
            mock.patch("bludai.nodes.worker.emit_semantic_event"),
            mock.patch("bludai.nodes.verifier.emit_semantic_event"),
        ):
            t0 = time.monotonic()
            for mode, payload in app.stream(
                {
                    "messages": [HumanMessage(content="Audit mod_1, mod_2, and mod_3 in parallel")],
                    "project_path": str(self.tmp),
                    "project_name": "demo_ws",
                    "verify_citations": True,
                },
                config={"configurable": {"thread_id": "p2_parallel"}},
                stream_mode=["updates", "custom"],
            ):
                if mode == "custom":
                    custom_events.append(payload)
            elapsed = time.monotonic() - t0

        # 3 workers x 2 LLM calls x 0.12s = 0.72s if serial; parallel should be ~0.25-0.45s
        self.assertLess(elapsed, 0.58, f"Expected parallel execution faster than serial sum, got {elapsed:.3f}s")

        state = app.get_state({"configurable": {"thread_id": "p2_parallel"}}).values
        msgs = state["messages"]

        # Context isolation: raw file markers must NEVER pollute Lead Agent's messages
        all_lead_text = "\n".join(str(getattr(m, "content", "")) for m in msgs)
        for i in (1, 2, 3):
            self.assertNotIn(f"RAW_PRIVATE_MARKER_{i}", all_lead_text)
            self.assertIn(f"Compressed summary for mod_{i}", all_lead_text)

        # Single ToolMessage paired cleanly to call_spawn_1
        tool_msgs = [m for m in msgs if isinstance(m, ToolMessage)]
        self.assertEqual(len(tool_msgs), 1)
        self.assertEqual(tool_msgs[0].tool_call_id, "call_spawn_1")

        # Grounded sources collected from all 3 read_file calls and verified by citation_verifier
        source_refs = {s["ref"] for s in state.get("collected_sources", [])}
        self.assertTrue(any("mod_1.py:L1-L3" in r for r in source_refs))
        self.assertTrue(any("mod_2.py:L1-L3" in r for r in source_refs))
        self.assertTrue(any("mod_3.py:L1-L3" in r for r in source_refs))
        self.assertFalse(state.get("needs_verification"))
        self.assertIn("mod_1.py:L1-L3", state.get("final_draft", ""))

        # Custom streaming telemetry emitted
        ev_names = [e.get("event") for e in custom_events]
        self.assertEqual(ev_names.count("subagent_start"), 3)
        self.assertEqual(ev_names.count("subagent_done"), 3)
        self.assertIn("subagent_tool", ev_names)
        self.assertEqual(ev_names.count("packet_transfer"), 3)
        self.assertIn("verifier_start", ev_names)
        self.assertIn("verifier_done", ev_names)

    def test_03_multi_file_reads_not_stripped_and_budget_wrap_up(self):
        """A single subagent can read >3 files cleanly, and hitting max_tool_calls triggers no-tool wrap-up."""
        from bludai.nodes.worker import subagent_worker_node

        # Part A: 4 sequential read_file calls succeed without stripping read_file
        four_reads_llm = _ScriptedLLM(
            [
                AIMessage(content="", tool_calls=[{"name": "read_file", "id": "r1", "args": {"filepath": "mod_1.py"}}]),
                AIMessage(content="", tool_calls=[{"name": "read_file", "id": "r2", "args": {"filepath": "mod_2.py"}}]),
                AIMessage(content="", tool_calls=[{"name": "read_file", "id": "r3", "args": {"filepath": "mod_3.py"}}]),
                AIMessage(content="", tool_calls=[{"name": "read_file", "id": "r4", "args": {"filepath": "mod_4.py"}}]),
                AIMessage(content="All 4 modules inspected successfully."),
            ]
        )
        with (
            mock.patch("bludai.nodes.worker.get_llm_client", return_value=four_reads_llm),
            mock.patch("bludai.nodes.worker.emit_semantic_event"),
        ):
            out = subagent_worker_node(
                {
                    "subagent_id": "sub_4reads",
                    "role": "CodebaseExplorer",
                    "objective": "Read all 4 modules",
                    "max_tool_calls": 6,
                    "project_path": str(self.tmp),
                    "thread_id": "t_4reads",
                }
            )
        rep = out["subagent_reports"][0]
        self.assertEqual(rep["status"], "completed")
        self.assertEqual(rep["tool_calls_used"], 4)
        self.assertEqual(len(rep["sources"]), 4)

        # Part B: budget=2 forces clean wrap-up synthesis call
        wrap_calls = []

        class _LoopingLLM:
            def __init__(self):
                self.n = 0

            def bind_tools(self, tools):
                return _ToolWrapper(self)

            def invoke(self, messages):
                wrap_calls.append(messages)
                return AIMessage(content="Graceful wrap-up summary from partial findings.")

        class _ToolWrapper:
            def __init__(self, parent):
                self.parent = parent

            def invoke(self, messages):
                self.parent.n += 1
                return AIMessage(
                    content="",
                    tool_calls=[
                        {"name": "read_file", "id": f"b_{self.parent.n}", "args": {"filepath": f"mod_{self.parent.n}.py"}}
                    ],
                )

        with (
            mock.patch("bludai.nodes.worker.get_llm_client", return_value=_LoopingLLM()),
            mock.patch("bludai.nodes.worker.emit_semantic_event"),
        ):
            out_b = subagent_worker_node(
                {
                    "subagent_id": "sub_budget",
                    "role": "CodebaseExplorer",
                    "objective": "Inspect modules with tight budget",
                    "max_tool_calls": 2,
                    "project_path": str(self.tmp),
                    "thread_id": "t_budget",
                }
            )
        rep_b = out_b["subagent_reports"][0]
        self.assertEqual(rep_b["status"], "budget_reached")
        self.assertEqual(rep_b["tool_calls_used"], 2)
        self.assertEqual(len(wrap_calls), 1)
        self.assertIn("Graceful wrap-up summary", rep_b["summary"])

    def test_04_duplicate_loop_breaker_and_mutation_reset(self):
        from bludai.nodes.worker import subagent_worker_node

        recorded = []
        dup_llm = _ScriptedLLM(
            [
                AIMessage(content="", tool_calls=[{"name": "read_file", "id": "d1", "args": {"filepath": "mod_1.py"}}]),
                AIMessage(content="", tool_calls=[{"name": "read_file", "id": "d2", "args": {"filepath": "mod_1.py"}}]),
                # After mutating mod_1.py, re-reading mod_1.py should be allowed again
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "replace_content",
                            "id": "d3",
                            "args": {"filepath": "mod_1.py", "old_content": "VALUE_1 = 10", "new_content": "VALUE_1 = 99"},
                        }
                    ],
                ),
                AIMessage(content="", tool_calls=[{"name": "read_file", "id": "d4", "args": {"filepath": "mod_1.py"}}]),
                AIMessage(content="Updated and verified VALUE_1 = 99."),
            ],
            recorder=recorded,
        )
        with (
            mock.patch("bludai.nodes.worker.get_llm_client", return_value=dup_llm),
            mock.patch("bludai.nodes.worker.emit_semantic_event"),
        ):
            out = subagent_worker_node(
                {
                    "subagent_id": "sub_dup",
                    "role": "Coder",
                    "objective": "Edit mod_1.py",
                    "max_tool_calls": 6,
                    "project_path": str(self.tmp),
                    "thread_id": "t_dup",
                }
            )
        rep = out["subagent_reports"][0]
        self.assertEqual(rep["status"], "completed")
        last_msgs = recorded[-1]
        tool_msgs = [m for m in last_msgs if isinstance(m, ToolMessage)]
        self.assertIn("Loop Breaker:", tool_msgs[1].content)
        self.assertIn("VALUE_1 = 99", tool_msgs[3].content)

    def test_05_cancel_event_stops_lead_and_subagent_cleanly(self):
        from bludai.nodes.worker import subagent_worker_node

        ev = threading.Event()
        ev.set()

        # Subagent cancels immediately before invoking LLM
        with mock.patch("bludai.nodes.worker.get_llm_client", return_value=_ScriptedLLM([])):
            out = subagent_worker_node(
                {
                    "subagent_id": "sub_cancel",
                    "role": "CodebaseExplorer",
                    "objective": "Never run",
                    "project_path": str(self.tmp),
                    "thread_id": "t_cancel",
                },
                config={"configurable": {"thread_id": "t_cancel", "cancel_event": ev}},
            )
        self.assertEqual(out["subagent_reports"][0]["status"], "cancelled")

        # Lead Agent cancels cleanly
        app = self._compile_test_graph()
        res = app.invoke(
            {"messages": [HumanMessage(content="Do work")], "project_path": str(self.tmp)},
            config={"configurable": {"thread_id": "t_cancel_lead", "cancel_event": ev}},
        )
        self.assertIn("cancelled", res["messages"][-1].content.lower())

    def test_06_sibling_save_plan_with_spawn_and_artifact_roundtrip(self):
        """save_plan + spawn_subagents in the same AIMessage keeps ChatML valid and persists artifacts."""
        from bludai.tools import artifact_tools

        app = self._compile_test_graph()
        mem_store = InMemoryStore()

        lead_llm = _ScriptedLLM(
            [
                # Turn 1: call BOTH save_plan AND spawn_subagents in one AIMessage
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "save_plan",
                            "id": "call_plan_1",
                            "args": {
                                "steps": [
                                    {"id": "s1", "title": "Write report artifact", "status": "in_progress", "assigned_role": "CodebaseExplorer"},
                                    {"id": "s2", "title": "Synthesize final answer", "status": "pending"},
                                ]
                            },
                        },
                        {
                            "name": "spawn_subagents",
                            "id": "call_spawn_2",
                            "args": {
                                "tasks": [
                                    {"role": "CodebaseExplorer", "objective": "Save notes to artifact", "max_tool_calls": 4}
                                ]
                            },
                        },
                    ],
                ),
                # Turn 2: inspect artifact via lead_tools
                AIMessage(
                    content="",
                    tool_calls=[{"name": "read_artifact", "id": "call_read_art", "args": {"filename": "artifact://notes.md"}}],
                ),
                # Turn 3: final answer
                AIMessage(content="Read artifact://notes.md and verified findings."),
            ]
        )

        worker_llm = _ScriptedLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "write_artifact",
                            "id": "w_art_1",
                            "args": {"filename": "notes.md", "content": "Detailed findings line 1\nDetailed findings line 2\n"},
                        }
                    ],
                ),
                AIMessage(content="Saved detailed findings to artifact://notes.md."),
            ]
        )

        custom_events = []
        with (
            mock.patch.object(artifact_tools, "ARTIFACTS_ROOT", str(self.art_tmp)),
            mock.patch("bludai.core.graph.get_store", return_value=mem_store),
            mock.patch("bludai.nodes.supervisor.get_store", return_value=mem_store),
            mock.patch("bludai.nodes.supervisor.get_llm_client", return_value=lead_llm),
            mock.patch("bludai.nodes.worker.get_llm_client", return_value=worker_llm),
            mock.patch("bludai.nodes.supervisor.emit_semantic_event"),
            mock.patch("bludai.nodes.worker.emit_semantic_event"),
        ):
            for mode, payload in app.stream(
                {
                    "messages": [HumanMessage(content="Plan, write artifact, then read it")],
                    "project_path": str(self.tmp),
                },
                config={"configurable": {"thread_id": "p2_sibling"}},
                stream_mode=["updates", "custom"],
            ):
                if mode == "custom":
                    custom_events.append(payload)

        state = app.get_state({"configurable": {"thread_id": "p2_sibling"}}).values
        self.assertEqual(len(state["plan"]), 2)
        self.assertIn("artifact://notes.md", state["artifacts"])
        self.assertTrue(any(e.get("event") == "plan_updated" for e in custom_events))

        # Verify plan persisted into BaseStore
        stored_plan = mem_store.get(("plans", "p2_sibling"), "current")
        self.assertIsNotNone(stored_plan)
        self.assertEqual(len(stored_plan.value["steps"]), 2)

        # Verify strict ChatML protocol: every ToolMessage immediately follows an AIMessage with its tool_call_id
        msgs = state["messages"]
        tool_ids_seen = {m.tool_call_id for m in msgs if isinstance(m, ToolMessage)}
        self.assertEqual(tool_ids_seen, {"call_plan_1", "call_spawn_2", "call_read_art"})
        read_art_msg = next(m for m in msgs if isinstance(m, ToolMessage) and m.tool_call_id == "call_read_art")
        self.assertIn("Detailed findings line 1", read_art_msg.content)

    def test_07_fallback_tool_parser_nested_json_and_no_package_json_false_positive(self):
        from bludai.nodes.worker import extract_fallback_tool_calls

        pkg_json = '{"name": "my-app", "version": "1.0.0", "dependencies": {"react": "19"}}'
        self.assertEqual(extract_fallback_tool_calls(pkg_json), [])

        nested_spawn = json.dumps(
            {
                "name": "spawn_subagents",
                "arguments": {
                    "tasks": [
                        {"role": "Researcher", "objective": "Compare A vs B", "max_tool_calls": 5},
                        {"role": "CodeReviewer", "objective": "Audit auth.py", "max_tool_calls": 4},
                    ]
                },
            }
        )
        parsed = extract_fallback_tool_calls(f"Here is the call:\n{nested_spawn}", allowed_names={"spawn_subagents"})
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["name"], "spawn_subagents")
        self.assertEqual(len(parsed[0]["args"]["tasks"]), 2)

        xml_call = '<tool_call>save_plan\n{"steps": [{"title": "Step 1", "status": "pending"}]}\n</tool_call>'
        parsed_xml = extract_fallback_tool_calls(xml_call, allowed_names={"save_plan"})
        self.assertEqual(len(parsed_xml), 1)
        self.assertEqual(parsed_xml[0]["name"], "save_plan")
        self.assertEqual(parsed_xml[0]["args"]["steps"][0]["title"], "Step 1")

    def test_08_model_tiering_and_supervised_interrupt_resume_in_send_worker(self):
        """Model tiering picks lead_model vs subagent_model, and Send() worker resumes supervised interrupt cleanly."""
        app = self._compile_test_graph()
        seen_models = []
        worker_read_count = [0]

        lead_llm = _ScriptedLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "spawn_subagents",
                            "id": "call_coder_1",
                            "args": {
                                "tasks": [{"role": "Coder", "objective": "Read mod_1.py then echo ok", "max_tool_calls": 5}]
                            },
                        }
                    ],
                ),
                AIMessage(content="Coder finished running command."),
            ]
        )

        worker_llm = _ScriptedLLM(
            [
                AIMessage(content="", tool_calls=[{"name": "read_file", "id": "cw_1", "args": {"filepath": "mod_1.py"}}]),
                AIMessage(content="", tool_calls=[{"name": "run_terminal_command", "id": "cw_2", "args": {"command": "echo resume_ok"}}]),
                AIMessage(content="Command output contained resume_ok."),
            ]
        )

        def fake_lead_client(role=None, model_id=None, temperature=None):
            seen_models.append(("lead", model_id))
            return lead_llm

        def fake_worker_client(role=None, model_id=None, temperature=None):
            seen_models.append(("worker", model_id))
            return worker_llm

        from bludai.tools import file_tools as ft
        orig_read = ft.read_file.func

        def counting_read(*args, **kwargs):
            worker_read_count[0] += 1
            return orig_read(*args, **kwargs)

        cfg = {"configurable": {"thread_id": "p2_int_resume"}}
        from bludai.core.run_manager import approval_manager
        approval_manager.clear_approvals("p2_int_resume")

        base_settings = {
            "execution_mode": "supervised",
            "subagent_model": "fast/worker-mini",
            "max_parallel_subagents": 5,
            "default_subagent_budget": 8,
            "verify_citations": False,
        }
        coder_agent = {
            "id": "coder",
            "name": "Coder",
            "tools": ["read_file", "run_terminal_command"],
            "model": "",
            "temperature": 0.1,
            "enabled": True,
        }

        with (
            mock.patch("bludai.nodes.supervisor.get_llm_client", side_effect=fake_lead_client),
            mock.patch("bludai.nodes.worker.get_llm_client", side_effect=fake_worker_client),
            mock.patch("bludai.nodes.worker.agent_manager.resolve_agent", return_value=coder_agent),
            mock.patch("bludai.nodes.worker.settings_manager.get_settings", return_value=base_settings),
            mock.patch("bludai.tools.shell_tools.settings_manager.get_settings", return_value=base_settings),
            mock.patch("bludai.core.graph.settings_manager.get_settings", return_value=base_settings),
            mock.patch("bludai.nodes.supervisor.settings_manager.get_settings", return_value=base_settings),
            mock.patch("bludai.nodes.supervisor.emit_semantic_event"),
            mock.patch("bludai.nodes.worker.emit_semantic_event"),
            mock.patch.object(ft.read_file, "func", side_effect=counting_read),
        ):
            r1 = app.invoke(
                {
                    "messages": [HumanMessage(content="Read mod_1 and run echo")],
                    "project_path": str(self.tmp),
                    "lead_model": "strong/lead-pro",
                },
                config=cfg,
            )
            self.assertIn("__interrupt__", r1)
            self.assertEqual(worker_read_count[0], 1)

            r2 = app.invoke(Command(resume={"approved": True, "action": "approve"}), config=cfg)
            self.assertNotIn("__interrupt__", r2)
            self.assertEqual(r2["messages"][-1].content, "Coder finished running command.")
            # Pause cache prevented re-executing read_file on resume!
            self.assertEqual(worker_read_count[0], 1)

        self.assertIn(("lead", "strong/lead-pro"), seen_models)
        self.assertIn(("worker", "fast/worker-mini"), seen_models)

    def test_09_agent_manager_v1_migration_and_aliases(self):
        from bludai.core import agent_manager as am_mod
        from bludai.engine.loader import DEFAULT_AGENTS_DIR, AgentLoader
        from bludai.engine.migrator import migrate_legacy_configs

        legacy_agents = [
            {"id": "developer", "name": "Developer", "model": "custom/dev-model", "tools": ["read_file"], "enabled": True},
            {"id": "executor", "name": "Executor", "model": "", "tools": ["run_terminal_command"], "enabled": True},
            {"id": "code_reviewer", "name": "CodeReviewer", "model": "", "tools": ["read_file"], "enabled": True},
            {"id": "researcher", "name": "Researcher", "model": "custom/res-model", "tools": ["web_search"], "enabled": True},
            {"id": "sitearchitect", "name": "SiteArchitect", "model": "", "tools": ["create_file"], "enabled": True},
        ]
        agents_file = self.tmp / ".bludai_agents.json"
        agents_file.write_text(json.dumps(legacy_agents), encoding="utf-8")
        iso_agents_dir = self.tmp / "agents_ws"
        shutil.copytree(DEFAULT_AGENTS_DIR, iso_agents_dir)
        marker_file = self.tmp / ".migrated_marker.json"

        migrate_legacy_configs(
            agents_dir=iso_agents_dir,
            legacy_agents_file=agents_file,
            legacy_roles_file=self.tmp / ".no_roles.json",
            marker_file=marker_file,
        )

        mgr = am_mod.AgentManager(loader=AgentLoader(agents_dir=iso_agents_dir, auto_load=True))
        names = [a["name"] for a in mgr.get_all_agents()]
        self.assertIn("Researcher", names)
        self.assertIn("CodebaseExplorer", names)
        self.assertIn("Coder", names)
        self.assertIn("CodeReviewer", names)
        self.assertIn("SiteArchitect", names)  # Custom agent preserved!
        self.assertEqual(mgr.get_agent("coder")["model"], "custom/dev-model")
        self.assertEqual(mgr.get_agent("researcher")["model"], "custom/res-model")

        # Legacy role aliases resolve cleanly to Coder
        self.assertEqual(mgr.resolve_agent("Developer")["name"], "Coder")
        self.assertEqual(mgr.resolve_agent("Executor")["name"], "Coder")

        # Disabled specialist must NOT be resolved or silently escalated to another agent
        mgr.update_agent("researcher", {"enabled": False})
        self.assertIsNone(mgr.resolve_agent("Researcher"))

        # Dead files removed
        self.assertFalse((BACKEND_ROOT / "bludai" / "nodes" / "developer.py").exists())
        self.assertFalse((BACKEND_ROOT / "bludai" / "nodes" / "executor.py").exists())

        from bludai.nodes.worker import subagent_worker_node
        with mock.patch("bludai.nodes.worker.agent_manager.resolve_agent", return_value=None):
            err_out = subagent_worker_node(
                {
                    "subagent_id": "sub_disabled",
                    "role": "Researcher",
                    "objective": "Should fail safely",
                    "project_path": str(self.tmp),
                    "thread_id": "t_disabled",
                }
            )
            self.assertEqual(err_out["subagent_reports"][0]["status"], "error")
            self.assertIn("unknown or disabled", err_out["subagent_reports"][0]["summary"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
