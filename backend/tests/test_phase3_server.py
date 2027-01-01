"""
Bludai v2 Phase 3 Verification Suite (Offline, Deterministic)
Uses FastAPI TestClient + scripted LLMs + isolated temporary SQLite DB, Checkpointer,
Artifacts dir, and Settings/Env files so host state is never mutated.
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

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.store.memory import InMemoryStore

BACKEND_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_ROOT))


class _ScriptedLLM:
    def __init__(self, responses, delay: float = 0.0):
        self._responses = list(responses)
        self._delay = delay
        self.calls = 0

    def bind_tools(self, _tools):
        return self

    def invoke(self, messages):
        if self._delay:
            time.sleep(self._delay)
        self.calls += 1
        if not self._responses:
            return AIMessage(content="Done.")
        nxt = self._responses.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt(messages) if callable(nxt) else nxt


def _parse_sse_events(body_text: str):
    events = []
    for block in body_text.split("\n\n"):
        for line in block.splitlines():
            s = line.strip()
            if s.startswith("data: "):
                events.append(json.loads(s[6:]))
    return events


class TestPhase3ServerAndVerifier(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bludai_p3_"))
        self.ws = self.tmp / "workspace"
        self.art_dir = self.tmp / "artifacts"
        self.ws.mkdir()
        self.art_dir.mkdir()
        (self.ws / "notes.py").write_text("SECRET_WORK_TOKEN = 'alpha_42'\ndef greet():\n    return 'hi'\n", encoding="utf-8")
        (self.ws / "other.py").write_text("BETA_VAL = 99\n", encoding="utf-8")
        (self.ws / "raw.bin").write_bytes(b"\x00\x01\x02BINARY")

        from bludai.core.session_manager import SessionManager
        self.session_mgr = SessionManager(db_path=str(self.tmp / "sessions.db"))
        self.checkpointer = MemorySaver()
        self.store = InMemoryStore()

        from bludai.api.server import app
        self.client = TestClient(app)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _compile_graph(self):
        from bludai.core.graph import build_graph
        return build_graph(checkpointer=self.checkpointer, store=self.store)

    def test_01_cors_allows_localhost_and_rejects_evil_origin(self):
        ok_resp = self.client.options(
            "/api/settings",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
            },
        )
        self.assertEqual(ok_resp.headers.get("access-control-allow-origin"), "http://localhost:5173")

        bad_resp = self.client.options(
            "/api/settings",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "GET",
            },
        )
        self.assertNotIn("access-control-allow-origin", bad_resp.headers)

        bad_get = self.client.get("/api/settings", headers={"Origin": "https://evil.example"})
        self.assertNotIn("access-control-allow-origin", bad_get.headers)

    def test_02_settings_masks_secrets_and_preserves_env_on_masked_echo(self):
        from bludai.core import settings_manager as sm_mod

        fake_env = self.tmp / ".env"
        fake_json = self.tmp / ".bludai_settings.json"
        fake_env.write_text(
            'NINE_ROUTER_API_KEY="sk-real-9router-secret-1234"\n'
            'OPENAI_API_KEY="sk-real-9router-secret-1234"\n'
            'TAVILY_API_KEY="tvly-real-tavily-secret-5678"\n'
            'BRAVE_API_KEY="BSA-real-brave-secret-9012"\n',
            encoding="utf-8",
        )

        with (
            mock.patch.object(sm_mod, "ENV_FILE", str(fake_env)),
            mock.patch.object(sm_mod, "SETTINGS_FILE", str(fake_json)),
            mock.patch.dict("os.environ", {}, clear=False),
        ):
            iso_sm = sm_mod.SettingsManager()
            with mock.patch("bludai.api.server.settings_manager", iso_sm):
                r_get = self.client.get("/api/settings")
                self.assertEqual(r_get.status_code, 200)
                data = r_get.json()
                self.assertEqual(data["nine_router_api_key"], "sk-...1234")
                self.assertEqual(data["tavily_api_key"], "tvl...5678")
                self.assertEqual(data["brave_api_key"], "BSA...9012")
                self.assertNotIn("secret", data["nine_router_api_key"])

                # Echo masked secrets back while updating v2 settings -> real keys must remain intact!
                r_post = self.client.post(
                    "/api/settings",
                    json={
                        "nine_router_api_key": data["nine_router_api_key"],
                        "tavily_api_key": data["tavily_api_key"],
                        "brave_api_key": data["brave_api_key"],
                        "subagent_model": "fast/mini-v2",
                        "verify_citations": False,
                        "max_parallel_subagents": 4,
                        "default_subagent_budget": 6,
                        "search_provider": "tavily",
                        "searxng_url": "http://searx.local",
                    },
                )
                self.assertEqual(r_post.status_code, 200)
                updated = r_post.json()["settings"]
                self.assertEqual(updated["subagent_model"], "fast/mini-v2")
                self.assertEqual(updated["verify_citations"], False)
                self.assertEqual(updated["max_parallel_subagents"], 4)
                self.assertEqual(updated["nine_router_api_key"], "sk-...1234")

                # Underlying .env secrets untouched
                self.assertEqual(iso_sm.get_api_key(), "sk-real-9router-secret-1234")
                self.assertEqual(iso_sm.get_tavily_api_key(), "tvly-real-tavily-secret-5678")
                self.assertEqual(iso_sm.get_brave_api_key(), "BSA-real-brave-secret-9012")

                # Settings JSON must never contain any API key
                saved_json = json.loads(fake_json.read_text(encoding="utf-8"))
                self.assertNotIn("nine_router_api_key", saved_json)
                self.assertNotIn("tavily_api_key", saved_json)
                self.assertNotIn("brave_api_key", saved_json)

    def test_03_file_mention_expansion_and_traversal_blocking(self):
        from bludai.api.server import expand_file_mentions

        expanded, attached, warnings = expand_file_mentions(
            "Check @notes.py and ignore @../../etc/passwd and @raw.bin and email user@example.com",
            str(self.ws),
        )
        self.assertEqual(attached, ["notes.py"])
        self.assertIn("[Attached File Context]", expanded)
        self.assertIn("SECRET_WORK_TOKEN = 'alpha_42'", expanded)
        self.assertNotIn("BINARY", expanded)
        self.assertTrue(any("../../etc/passwd" in w for w in warnings))
        self.assertTrue(any("raw.bin" in w for w in warnings))

    def test_04_think_stream_splitter_handles_split_tags_and_code_fences(self):
        from bludai.api.server import _ThinkStreamSplitter

        splitter = _ThinkStreamSplitter()
        chunks = [
            "<thi",
            "nk>Step 1 reasoning",
            "</thi",
            "nk>Answer with ```xml\n<think>keep inside fence</think>\n``` end",
            "<tool_call>hidden_xml</tool_call>!",
        ]
        thoughts, content = [], []
        for ch in chunks:
            for kind, piece in splitter.feed(ch):
                if kind == "thought":
                    thoughts.append(piece)
                else:
                    content.append(piece)
        for kind, piece in splitter.flush():
            if kind == "thought":
                thoughts.append(piece)
            else:
                content.append(piece)

        self.assertEqual("".join(thoughts), "Step 1 reasoning")
        final_c = "".join(content)
        self.assertIn("```xml\n<think>keep inside fence</think>\n```", final_c)
        self.assertNotIn("hidden_xml", final_c)
        self.assertTrue(final_c.endswith("!"))

    def test_05_stream_direct_fast_path_emits_no_fake_thinking(self):
        compiled = self._compile_graph()
        lead_llm = _ScriptedLLM(
            [AIMessage(content="2 + 2 = 4.", usage_metadata={"input_tokens": 20, "output_tokens": 8, "total_tokens": 28})]
        )

        with (
            mock.patch("bludai.core.graph.app", compiled),
            mock.patch("bludai.api.server.get_checkpointer", return_value=self.checkpointer),
            mock.patch("bludai.api.server.session_manager", self.session_mgr),
            mock.patch("bludai.engine.runtime.get_llm_client", return_value=lead_llm),
            mock.patch("bludai.engine.runtime.emit_semantic_event"),
        ):
            resp = self.client.post(
                "/api/chat/stream",
                json={
                    "thread_id": "p3_direct",
                    "message": "What is 2+2?",
                    "project_path": str(self.ws),
                    "verify_citations": True,
                },
            )
            self.assertEqual(resp.status_code, 200)
            events = _parse_sse_events(resp.text)

            done_ev = next(e for e in events if e.get("type") == "done")
            self.assertEqual(done_ev["reply"], "2 + 2 = 4.")
            self.assertIsNone(done_ev["trace"])
            self.assertIsNone(done_ev["thinking"])
            self.assertEqual(done_ev["tokens"]["total"], 28)

            # History reload also has clean turn with no fake thinking
            hist = self.client.get("/api/sessions/p3_direct/history").json()
            self.assertEqual(len(hist["messages"]), 2)
            self.assertEqual(hist["messages"][0], {"role": "user", "content": "What is 2+2?"})
            self.assertEqual(hist["messages"][1]["content"], "2 + 2 = 4.")
            self.assertNotIn("thinking", hist["messages"][1])
            self.assertNotIn("trace", hist["messages"][1])
            self.assertEqual(hist["messages"][1]["tokens"]["total"], 28)

    def test_06_stream_parallel_subagents_verifier_tokens_and_history_reload(self):
        from bludai.tools import artifact_tools

        compiled = self._compile_graph()
        lead_llm = _ScriptedLLM(
            [
                AIMessage(
                    content="<think>Decomposing into two parallel reads after saving a plan.</think>",
                    tool_calls=[
                        {
                            "name": "save_plan",
                            "id": "call_plan",
                            "args": {
                                "steps": [
                                    {"id": "s1", "title": "Inspect notes.py and other.py", "status": "in_progress", "assigned_role": "CodebaseExplorer"},
                                    {"id": "s2", "title": "Synthesize findings", "status": "pending"},
                                ]
                            },
                        },
                        {
                            "name": "spawn_subagents",
                            "id": "call_spawn",
                            "args": {
                                "tasks": [
                                    {"role": "CodebaseExplorer", "objective": "Read notes.py twice and save artifact", "max_tool_calls": 5},
                                    {"role": "CodebaseExplorer", "objective": "Read other.py", "max_tool_calls": 4},
                                ]
                            },
                        },
                    ],
                    usage_metadata={"input_tokens": 100, "output_tokens": 40, "total_tokens": 140},
                ),
                AIMessage(
                    content="<think>Both subagents returned clean results.</think>Draft answer: alpha_42 and BETA_VAL=99.",
                    usage_metadata={"input_tokens": 200, "output_tokens": 50, "total_tokens": 250},
                ),
            ]
        )

        def make_worker_llm(role=None, model_id=None, temperature=None):
            def turn(messages):
                obj = messages[1].content
                tool_count = sum(1 for m in messages if isinstance(m, ToolMessage))
                if "notes.py" in obj:
                    if tool_count == 0:
                        return AIMessage(
                            content="Reading lines 1-2 of notes.py",
                            tool_calls=[{"name": "read_file", "id": "rf_1", "args": {"filepath": "notes.py", "start_line": 1, "end_line": 2}}],
                            usage_metadata={"input_tokens": 50, "output_tokens": 20, "total_tokens": 70},
                        )
                    if tool_count == 1:
                        return AIMessage(
                            content="Reading line 3 of notes.py",
                            tool_calls=[{"name": "read_file", "id": "rf_2", "args": {"filepath": "notes.py", "start_line": 3, "end_line": 3}}],
                            usage_metadata={"input_tokens": 60, "output_tokens": 20, "total_tokens": 80},
                        )
                    if tool_count == 2:
                        return AIMessage(
                            content="",
                            tool_calls=[{"name": "write_artifact", "id": "wa_1", "args": {"filename": "audit.md", "content": "Notes summary"}}],
                            usage_metadata={"input_tokens": 70, "output_tokens": 20, "total_tokens": 90},
                        )
                    return AIMessage(
                        content="notes.py defines SECRET_WORK_TOKEN='alpha_42' and greet().",
                        usage_metadata={"input_tokens": 80, "output_tokens": 30, "total_tokens": 110},
                    )
                else:
                    if tool_count == 0:
                        return AIMessage(
                            content="",
                            tool_calls=[{"name": "read_file", "id": "rf_other", "args": {"filepath": "other.py"}}],
                            usage_metadata={"input_tokens": 40, "output_tokens": 15, "total_tokens": 55},
                        )
                    return AIMessage(
                        content="other.py defines BETA_VAL = 99.",
                        usage_metadata={"input_tokens": 50, "output_tokens": 20, "total_tokens": 70},
                    )

            return _ScriptedLLM([turn, turn, turn, turn])

        verifier_llm = _ScriptedLLM(
            [
                AIMessage(
                    content="Verified answer: `notes.py:L1-L2` has `alpha_42` and `other.py:L1-L1` has `BETA_VAL=99`.\n\n### Sources & Artifacts\n- `notes.py:L1-L2`\n- `other.py:L1-L1`\n- `artifact://audit.md`",
                    usage_metadata={"input_tokens": 120, "output_tokens": 60, "total_tokens": 180},
                )
            ]
        )

        def _p3_dispatch(role=None, model_id=None, temperature=None, **kw):
            if role == "LeadAgent":
                return lead_llm
            if role == "Verifier":
                return verifier_llm
            return make_worker_llm(role=role, model_id=model_id, temperature=temperature)

        with (
            mock.patch.object(artifact_tools, "ARTIFACTS_ROOT", str(self.art_dir)),
            mock.patch("bludai.core.graph.app", compiled),
            mock.patch("bludai.core.graph.get_store", return_value=self.store),
            mock.patch("bludai.core.memory.get_store", return_value=self.store),
            mock.patch("bludai.api.server.get_checkpointer", return_value=self.checkpointer),
            mock.patch("bludai.api.server.session_manager", self.session_mgr),
            mock.patch("bludai.engine.runtime.get_llm_client", side_effect=_p3_dispatch),
            mock.patch("bludai.engine.runtime.emit_semantic_event"),
        ):
            resp = self.client.post(
                "/api/chat/stream",
                json={
                    "thread_id": "p3_parallel",
                    "message": "Audit @notes.py and other.py",
                    "project_path": str(self.ws),
                    "verify_citations": True,
                },
            )
            self.assertEqual(resp.status_code, 200)
            events = _parse_sse_events(resp.text)

            ev_names = [e.get("event") or e.get("type") for e in events]
            self.assertIn("plan_updated", ev_names)
            self.assertIn("lead_thought", ev_names)
            self.assertEqual(ev_names.count("subagent_start"), 2)
            self.assertEqual(ev_names.count("subagent_done"), 2)
            self.assertIn("verifier_start", ev_names)
            self.assertIn("verifier_done", ev_names)
            self.assertIn("content", ev_names)

            # Verify repeated read_file calls emitted distinct tool_call_ids and standardized statuses
            sub_tool_evs = [e for e in events if e.get("event") == "subagent_tool"]
            read_ids = {e.get("tool_call_id") for e in sub_tool_evs if e.get("tool") == "read_file"}
            self.assertGreaterEqual(len(read_ids), 3)
            for e in sub_tool_evs:
                self.assertIn(e.get("status"), ("running", "completed", "error"))

            done_ev = next(e for e in events if e.get("type") == "done")
            self.assertIn("notes.py:L1-L2", done_ev["reply"])
            self.assertNotIn("<think>", done_ev["reply"])
            self.assertIn("artifact://audit.md", done_ev["artifacts"])

            trace = done_ev["trace"]
            self.assertIsNotNone(trace)
            self.assertEqual(len(trace["plan"]), 2)
            self.assertGreaterEqual(len(trace["lead_thoughts"]), 1)
            self.assertEqual(len(trace["subagents"]), 2)
            self.assertEqual(trace["verifier"]["status"], "completed")
            # Subagent with 2 read_file + 1 write_artifact kept all 3 distinct tool entries!
            notes_sub = next(s for s in trace["subagents"] if "notes.py" in s["objective"])
            self.assertEqual(len(notes_sub["tools"]), 3)
            self.assertEqual({t["id"] for t in notes_sub["tools"]}, {"rf_1", "rf_2", "wa_1"})

            # Combined Lead (140+250) + Verifier (180) + Subagents (70+80+90+110 + 55+70 = 475) = 1045 total tokens
            self.assertEqual(done_ev["tokens"]["total"], 1045)

            # History reload restores trace/duration/tokens, omits ToolMessages, shows raw user text
            hist = self.client.get("/api/sessions/p3_parallel/history").json()
            self.assertEqual(len(hist["messages"]), 2)
            self.assertEqual(hist["messages"][0]["content"], "Audit @notes.py and other.py")
            self.assertNotIn("[Attached File Context]", hist["messages"][0]["content"])
            self.assertEqual(hist["messages"][1]["role"], "assistant")
            self.assertEqual(hist["messages"][1]["content"], done_ev["reply"])
            self.assertEqual(hist["messages"][1]["tokens"]["total"], 1045)
            self.assertIsNotNone(hist["messages"][1]["duration"])
            self.assertEqual(len(hist["messages"][1]["trace"]["subagents"]), 2)

            # Artifacts listing, reading, and traversal protection
            art_list = self.client.get("/api/sessions/p3_parallel/artifacts").json()
            self.assertEqual([a["name"] for a in art_list["artifacts"]], ["audit.md"])
            art_read = self.client.get("/api/sessions/p3_parallel/artifacts/audit.md").json()
            self.assertEqual(art_read["content"], "Notes summary")
            art_bad = self.client.get("/api/sessions/p3_parallel/artifacts/%2e%2e%2fescape.txt")
            self.assertEqual(art_bad.status_code, 400)

            # Deleting session cascades turn_traces cleanup
            self.client.delete("/api/sessions/p3_parallel")
            self.assertEqual(self.session_mgr.get_turn_traces("p3_parallel"), [])

    def test_07_citation_verifier_fails_open_on_llm_error(self):
        from bludai.core.graph import citation_verifier_node

        failing_llm = _ScriptedLLM([RuntimeError("Gateway timeout")])
        with (
            mock.patch("bludai.engine.runtime.get_llm_client", return_value=failing_llm),
            mock.patch("bludai.engine.runtime.emit_semantic_event"),
        ):
            res = citation_verifier_node(
                {
                    "verify_citations": True,
                    "final_draft": "Original important answer.",
                    "collected_sources": [{"type": "file", "ref": "notes.py:L1-L3", "title": "notes.py"}],
                    "artifacts": [],
                },
                config={"configurable": {"thread_id": "t_failopen"}},
            )
        # Fail open: no replacement message overwriting original draft, needs_verification cleared
        self.assertEqual(res, {"needs_verification": False})

    def test_08_chat_stop_cancels_active_run_and_resume_persists_always_allow(self):
        from bludai.core.run_manager import approval_manager, run_manager

        # Part A: POST /api/chat/stop cancels an active run in flight
        ev = run_manager.start_run("p3_stop_thread")
        try:
            self.assertFalse(ev.is_set())
            r_stop = self.client.post("/api/chat/stop", json={"thread_id": "p3_stop_thread"})
            self.assertEqual(r_stop.status_code, 200)
            self.assertEqual(r_stop.json()["status"], "cancelled")
            self.assertTrue(ev.is_set())
        finally:
            run_manager.end_run("p3_stop_thread", ev)

        r_idle = self.client.post("/api/chat/stop", json={"thread_id": "p3_never_started"})
        self.assertEqual(r_idle.json()["status"], "idle")

        # Part B: /api/chat/resume persists always_allow so subsequent command executes without interrupting
        compiled = self._compile_graph()
        approval_manager.clear_approvals("p3_resume_thread")

        lead_llm = _ScriptedLLM(
            [
                # Turn 1
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "spawn_subagents",
                            "id": "sp_cmd_1",
                            "args": {"tasks": [{"role": "Coder", "objective": "Run echo one", "max_tool_calls": 3}]},
                        }
                    ],
                ),
                AIMessage(content="Ran first command."),
                # Turn 2
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "spawn_subagents",
                            "id": "sp_cmd_2",
                            "args": {"tasks": [{"role": "Coder", "objective": "Run echo two", "max_tool_calls": 3}]},
                        }
                    ],
                ),
                AIMessage(content="Ran second command without re-prompting."),
            ]
        )

        executed_commands = []

        def make_coder_llm(role=None, model_id=None, temperature=None):
            def turn(messages):
                has_tool = any(isinstance(m, ToolMessage) for m in messages)
                obj = messages[1].content
                word = "first_cmd_ok" if "echo one" in obj.lower() else "second_cmd_ok"
                if not has_tool:
                    executed_commands.append(word)
                    return AIMessage(
                        content="",
                        tool_calls=[{"name": "run_terminal_command", "id": f"sh_{word}", "args": {"command": f"echo {word}"}}],
                    )
                return AIMessage(content=f"Executed echo {word}.")

            return _ScriptedLLM([turn, turn])

        base_settings = {
            "execution_mode": "supervised",
            "subagent_model": "fast/test",
            "max_parallel_subagents": 5,
            "default_subagent_budget": 8,
            "verify_citations": False,
            "max_steps": 25,
        }
        def _resume_dispatch(role=None, model_id=None, temperature=None, **kw):
            if role == "LeadAgent":
                return lead_llm
            return make_coder_llm(role=role, model_id=model_id, temperature=temperature)

        with (
            mock.patch("bludai.core.graph.app", compiled),
            mock.patch("bludai.api.server.get_checkpointer", return_value=self.checkpointer),
            mock.patch("bludai.api.server.session_manager", self.session_mgr),
            mock.patch("bludai.engine.runtime.get_llm_client", side_effect=_resume_dispatch),
            mock.patch("bludai.tools.shell_tools.settings_manager.get_settings", return_value=base_settings),
            mock.patch("bludai.engine.runtime.settings_manager.get_settings", return_value=base_settings),
            mock.patch("bludai.core.graph.settings_manager.get_settings", return_value=base_settings),
            mock.patch("bludai.engine.runtime.emit_semantic_event"),
        ):
            # Turn 1 pauses on supervised terminal interrupt
            r1 = self.client.post(
                "/api/chat/stream",
                json={"thread_id": "p3_resume_thread", "message": "Echo one", "project_path": str(self.ws), "verify_citations": False},
            )
            evs1 = _parse_sse_events(r1.text)
            int_ev = next((e for e in evs1 if e.get("type") == "interrupt"), None)
            self.assertIsNotNone(int_ev)
            self.assertEqual(int_ev["interrupt"]["scope"], "terminal")

            # Resume with always_allow=True
            r_res = self.client.post(
                "/api/chat/resume",
                json={"thread_id": "p3_resume_thread", "approved": True, "always_allow": True, "scope": "terminal"},
            )
            evs_res = _parse_sse_events(r_res.text)
            done_res = next(e for e in evs_res if e.get("type") == "done")
            self.assertEqual(done_res["reply"], "Ran first command.")
            self.assertTrue(approval_manager.is_allowed("p3_resume_thread", "terminal"))

            # Turn 2 executes terminal command WITHOUT interrupting again!
            r2 = self.client.post(
                "/api/chat/stream",
                json={"thread_id": "p3_resume_thread", "message": "Echo two", "project_path": str(self.ws), "verify_citations": False},
            )
            evs2 = _parse_sse_events(r2.text)
            self.assertFalse(any(e.get("type") == "interrupt" for e in evs2))
            done2 = next(e for e in evs2 if e.get("type") == "done")
            self.assertEqual(done2["reply"], "Ran second command without re-prompting.")
            self.assertEqual(executed_commands, ["first_cmd_ok", "second_cmd_ok"])

        approval_manager.clear_approvals("p3_resume_thread")

    def test_09_sync_chat_endpoint_v2_and_trace_persistence(self):
        compiled = self._compile_graph()
        lead_llm = _ScriptedLLM(
            [AIMessage(content="<think>Quick check</think>Sync reply ok.", usage_metadata={"input_tokens": 12, "output_tokens": 6, "total_tokens": 18})]
        )

        with (
            mock.patch("bludai.core.graph.app", compiled),
            mock.patch("bludai.api.server.get_checkpointer", return_value=self.checkpointer),
            mock.patch("bludai.api.server.session_manager", self.session_mgr),
            mock.patch("bludai.engine.runtime.get_llm_client", return_value=lead_llm),
            mock.patch("bludai.engine.runtime.emit_semantic_event"),
        ):
            r = self.client.post(
                "/api/chat",
                json={"thread_id": "p3_sync", "message": "Hello sync", "project_path": str(self.ws), "verify_citations": False},
            )
            self.assertEqual(r.status_code, 200)
            body = r.json()
            self.assertEqual(body["reply"], "Sync reply ok.")
            self.assertIsNotNone(body["trace"])
            self.assertEqual(body["trace"]["lead_thoughts"][0]["content"], "Quick check")
            self.assertEqual(body["tokens"]["total"], 18)

            saved = self.session_mgr.get_turn_traces("p3_sync")
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0]["trace"]["lead_thoughts"][0]["content"], "Quick check")

    def test_10_models_filtering_v2_role_migration_and_default_healing(self):
        """Step 2: Filter non-chat models, migrate v1 roles, and self-heal retired ag/gemini-3.8-flash."""
        from bludai.core import agent_manager as am_mod
        from bludai.core import models_manager as mm_mod
        from bludai.core import settings_manager as sm_mod

        # 1. Non-chat filter rejects embedding/ASR/STT/TTS/translation/guard models without false positives
        self.assertFalse(mm_mod.is_chat_model("nvidia/nvclip"))
        self.assertFalse(mm_mod.is_chat_model("nvidia/parakeet-ctc-1.1b-asr"))
        self.assertFalse(mm_mod.is_chat_model("nvidia/riva-translate-4b-instruct-v2"))
        self.assertFalse(mm_mod.is_chat_model("nvidia/meta/llama-guard-4-12b"))
        self.assertFalse(mm_mod.is_chat_model("openai/text-embedding-3-large"))
        self.assertFalse(mm_mod.is_chat_model("nvidia/fastpitch-hifigan"))
        self.assertFalse(mm_mod.is_chat_model("nvidia/tacotron2"))
        self.assertTrue(mm_mod.is_chat_model("ag/gemini-4-hydrogen"))
        self.assertTrue(mm_mod.is_chat_model("ag/gemini-4-hydrogen-high"))
        self.assertTrue(mm_mod.is_chat_model("ag/claude-sonnet-5-5"))
        self.assertTrue(mm_mod.is_chat_model("oc/mimo-v2.6-flash-free"))
        self.assertTrue(mm_mod.is_chat_model("openrouter/eclipse-chat-7b"))

        # 2. v1 role migration prunes Supervisor/Developer/Executor & dead ag/gemini-3.8-flash entries
        from bludai.engine.loader import DEFAULT_AGENTS_DIR, AgentLoader
        from bludai.engine.migrator import migrate_legacy_configs

        roles_file = self.tmp / ".bludai_roles.json"
        roles_file.write_text(
            json.dumps(
                {
                    "Supervisor": "ag/gemini-4-hydrogen-high",
                    "Developer": "ag/gemini-3.8-flash",
                    "Executor": "ag/gemini-3.8-flash",
                    "Researcher": "ag/gemini-3.8-flash",
                    "CodeReviewer": "ag/claude-sonnet-5-5",
                }
            ),
            encoding="utf-8",
        )
        iso_agents_1 = self.tmp / "agents_test10_roles"
        shutil.copytree(DEFAULT_AGENTS_DIR, iso_agents_1)
        migrate_legacy_configs(
            agents_dir=iso_agents_1,
            legacy_agents_file=self.tmp / ".missing_agents.json",
            legacy_roles_file=roles_file,
            marker_file=self.tmp / ".marker_roles.json",
        )
        loader_1 = AgentLoader(agents_dir=iso_agents_1, auto_load=True)
        mm = mm_mod.ModelsManager(loader=loader_1)
        roles = mm.get_all_roles()
        self.assertNotIn("Supervisor", roles)
        self.assertNotIn("Developer", roles)
        self.assertNotIn("Executor", roles)
        self.assertEqual(roles.get("LeadAgent"), "ag/gemini-4-hydrogen-high")
        self.assertEqual(roles.get("CodeReviewer"), "ag/claude-sonnet-5-5")
        self.assertNotIn("Researcher", roles)  # Retired ag/gemini-3.8-flash pruned
        self.assertEqual(mm.get_model_for_role("Supervisor"), "ag/gemini-4-hydrogen-high")

        # Live /v1/models fetch filters non-chat models and selects active preferred default
        fake_payload = {
            "data": [
                {"id": "nvidia/nvclip"},
                {"id": "nvidia/parakeet-ctc-1.1b-asr"},
                {"id": "nvidia/riva-translate-4b-instruct-v2"},
                {"id": "nvidia/meta/llama-guard-4-12b"},
                {"id": "ag/gemini-4-hydrogen"},
                {"id": "ag/gemini-4-hydrogen-high"},
                {"id": "ag/claude-sonnet-5-5"},
            ]
        }

        class _FakeResp:
            status = 200

            def read(self):
                return json.dumps(fake_payload).encode("utf-8")

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        with mock.patch("urllib.request.urlopen", return_value=_FakeResp()):
            live_models = mm.get_available_models(force_refresh=True)
            self.assertEqual(
                live_models,
                ["ag/gemini-4-hydrogen", "ag/gemini-4-hydrogen-high", "ag/claude-sonnet-5-5"],
            )

        # 3. SettingsManager self-heals retired default_model / subagent_model on load
        settings_file = self.tmp / ".bludai_settings.json"
        settings_file.write_text(
            json.dumps({"default_model": "ag/gemini-3.8-flash", "subagent_model": "ag/gemini-3.8-flash"}),
            encoding="utf-8",
        )
        with (
            mock.patch.object(sm_mod, "SETTINGS_FILE", str(settings_file)),
            mock.patch.object(sm_mod, "ENV_FILE", str(self.tmp / ".env")),
        ):
            sm = sm_mod.SettingsManager()
            self.assertEqual(sm.get_settings()["default_model"], mm_mod.DEFAULT_CHAT_MODEL)
            self.assertEqual(sm.get_settings()["subagent_model"], "")

        # 4. AgentManager + migrator clear retired ag/gemini-3.8-flash overrides while preserving valid custom models
        agents_file = self.tmp / ".bludai_agents.json"
        agents_file.write_text(
            json.dumps(
                [
                    {"id": "researcher", "name": "Researcher", "model": "ag/gemini-3.8-flash", "tools": ["web_search"], "enabled": True},
                    {"id": "coder", "name": "Coder", "model": "ag/claude-sonnet-5-5", "tools": ["read_file"], "enabled": True},
                ]
            ),
            encoding="utf-8",
        )
        iso_agents_2 = self.tmp / "agents_test10_agents"
        shutil.copytree(DEFAULT_AGENTS_DIR, iso_agents_2)
        migrate_legacy_configs(
            agents_dir=iso_agents_2,
            legacy_agents_file=agents_file,
            legacy_roles_file=self.tmp / ".missing_roles2.json",
            marker_file=self.tmp / ".marker_agents2.json",
        )
        am = am_mod.AgentManager(loader=AgentLoader(agents_dir=iso_agents_2, auto_load=True))
        self.assertEqual(am.get_agent("researcher")["model"], "")
        self.assertEqual(am.get_agent("coder")["model"], "ag/claude-sonnet-5-5")

    def test_11_step3_timeout_precedence_mentions_sources_and_lazy_vector_store(self):
        """Step 3: LLM timeout/retries, subagent precedence, role sync, @filepath sources, lazy ChromaDB, SSE model_error."""
        from bludai.api import server as srv
        from bludai.core import llm_client as lc_mod
        from bludai.core import models_manager as mm_mod
        from bludai.core import vector_store as vs_mod
        from bludai.engine.runtime import resolve_agent_model
        from bludai.schemas.agent_config import AgentConfig, LLMConfig

        # 1. get_llm_client passes explicit timeout & max_retries
        captured_kwargs = {}

        def fake_chat_openai(**kwargs):
            captured_kwargs.update(kwargs)
            return mock.MagicMock()

        with mock.patch.object(lc_mod, "ChatOpenAI", side_effect=fake_chat_openai):
            lc_mod.get_llm_client(role="LeadAgent", model_id="ag/gemini-4-hydrogen")
        self.assertGreater(captured_kwargs["timeout"], 0)
        self.assertLessEqual(captured_kwargs["max_retries"], 2)

        # 2. resolve_agent_model precedence: explicit override -> agent.llm.model (ignoring deprecated) -> subagent_model -> best_default
        with (
            mock.patch.object(mm_mod.models_manager, "get_best_default_model", return_value="ag/gemini-4-hydrogen"),
        ):
            cfg_fn = lambda: {"subagent_model": "ag/gemini-4-hydrogen-low"}
            res_cfg = AgentConfig(id="researcher", name="Researcher", llm=LLMConfig(model="ag/gemini-4-hydrogen-high"))
            self.assertEqual(
                resolve_agent_model(res_cfg, override_model="ag/claude-sonnet-5-5", settings_fn=cfg_fn),
                "ag/claude-sonnet-5-5",
            )
            self.assertEqual(
                resolve_agent_model(res_cfg, settings_fn=cfg_fn),
                "ag/gemini-4-hydrogen-high",
            )
            dep_cfg = AgentConfig(id="coder", name="Coder", llm=LLMConfig(model="ag/gemini-3.8-flash"))
            self.assertEqual(
                resolve_agent_model(dep_cfg, settings_fn=cfg_fn),
                "ag/gemini-4-hydrogen-low",
            )
            empty_cfg = AgentConfig(id="coder", name="Coder", llm=LLMConfig(model=""))
            self.assertEqual(
                resolve_agent_model(empty_cfg, settings_fn=cfg_fn),
                "ag/gemini-4-hydrogen-low",
            )

        # 3. _prepare_chat_inputs registers expanded @filepath attachments in collected_sources
        (self.ws / "sample.py").write_text("def answer():\n    return 42\n", encoding="utf-8")
        req = srv.ChatRequest(thread_id="t_mentions", message="Check @sample.py please")
        inputs, expanded, warnings = srv._prepare_chat_inputs(req, str(self.ws))
        self.assertEqual(warnings, [])
        self.assertIn("return 42", expanded)
        self.assertEqual(
            inputs.get("collected_sources"),
            [{"type": "file", "ref": "sample.py", "title": "sample.py"}],
        )

        # 4. VectorStoreManager skips ChromaDB init on empty persist_dir
        empty_vec_dir = self.tmp / "empty_vectors"
        vm = vs_mod.VectorStoreManager(persist_dir=str(empty_vec_dir))
        self.assertEqual(vm.search_memory("hello world query"), [])
        self.assertIsNone(vm._client)

        # 5. Fatal model error in supervisor_node surfaces as SSE error event on /api/chat/stream
        compiled = self._compile_graph()

        class _FailingLLM:
            def bind_tools(self, tools):
                return self

            def invoke(self, messages):
                raise RuntimeError("Upstream 503 Service Unavailable")

        with (
            mock.patch("bludai.core.graph.app", compiled),
            mock.patch("bludai.api.server.get_checkpointer", return_value=self.checkpointer),
            mock.patch("bludai.api.server.session_manager", self.session_mgr),
            mock.patch("bludai.engine.runtime.get_llm_client", return_value=_FailingLLM()),
            mock.patch("bludai.engine.runtime.emit_semantic_event"),
        ):
            r = self.client.post(
                "/api/chat/stream",
                json={"thread_id": "p3_err", "message": "Trigger error", "project_path": str(self.ws), "verify_citations": False},
            )
            self.assertEqual(r.status_code, 200)
            events = _parse_sse_events(r.text)
            err_events = [e for e in events if e.get("type") == "error"]
            self.assertEqual(len(err_events), 1)
            self.assertIn("503", err_events[0]["error"])
            self.assertTrue(err_events[0].get("retryable"))

        # 6. GET /api/roles returns "" for unpinned agents and POST /api/roles clears on "" / "__default__"
        from bludai.core import agent_manager as am_mod
        from bludai.core import models_manager as mm_mod
        from bludai.engine.loader import DEFAULT_AGENTS_DIR, AgentLoader

        iso_roles_dir = self.tmp / "agents_roles_api"
        shutil.copytree(DEFAULT_AGENTS_DIR / "researcher", iso_roles_dir / "researcher")
        roles_loader = AgentLoader(agents_dir=iso_roles_dir, auto_load=True)
        tmp_am = am_mod.AgentManager(loader=roles_loader)
        tmp_mm = mm_mod.ModelsManager(loader=roles_loader)
        with (
            mock.patch.object(srv, "agent_manager", tmp_am),
            mock.patch.object(srv, "models_manager", tmp_mm),
            mock.patch.object(srv, "recompile_graph"),
        ):
            self.assertEqual(self.client.get("/api/roles").json(), {"Researcher": ""})
            self.client.post("/api/roles", json={"role": "Researcher", "model_name": "ag/claude-sonnet-5-5"})
            self.assertEqual(self.client.get("/api/roles").json(), {"Researcher": "ag/claude-sonnet-5-5"})
            self.client.post("/api/roles", json={"role": "Researcher", "model_name": "__default__"})
            self.assertEqual(self.client.get("/api/roles").json(), {"Researcher": ""})

    def test_12_step4_offline_cache_invalidation_cli_fallback_and_eval_lead_model(self):
        """Step 4: POST /api/settings invalidates model cache, offline router reports router_online=False, CLI falls back without Win32 console, evals accept --lead-model."""
        import io
        from bludai.api import server as srv
        from bludai.core import models_manager as mm_mod
        from bludai.core import settings_manager as sm_mod

        settings_file = self.tmp / ".step4_settings.json"
        env_file = self.tmp / ".step4.env"

        class _FakeHTTPResp:
            status = 200

            def __init__(self, payload: dict):
                self._raw = json.dumps(payload).encode("utf-8")

            def read(self) -> bytes:
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        # 1. Offline router cache invalidation & honest router_online=False
        from bludai.core import agent_manager as am_mod
        from bludai.engine.loader import DEFAULT_AGENTS_DIR, AgentLoader

        iso_step4_agents = self.tmp / "agents_step4_heal"
        shutil.copytree(DEFAULT_AGENTS_DIR, iso_step4_agents)
        step4_loader = AgentLoader(agents_dir=iso_step4_agents, auto_load=True)

        with (
            mock.patch.object(sm_mod, "SETTINGS_FILE", str(settings_file)),
            mock.patch.object(sm_mod, "ENV_FILE", str(env_file)),
        ):
            tmp_sm = sm_mod.SettingsManager()
            tmp_mm = mm_mod.ModelsManager(loader=step4_loader)
            with (
                mock.patch.object(srv, "settings_manager", tmp_sm),
                mock.patch.object(sm_mod, "settings_manager", tmp_sm),
                mock.patch.object(srv, "models_manager", tmp_mm),
                mock.patch.object(mm_mod, "models_manager", tmp_mm),
            ):
                with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResp({"data": [{"id": "ag/gemini-4-hydrogen"}]})):
                    r_on = self.client.get("/api/models?refresh=true")
                    self.assertEqual(r_on.status_code, 200)
                    body_on = r_on.json()
                    self.assertTrue(body_on["router_online"])
                    self.assertEqual(body_on["total"], 1)
                    self.assertEqual(len(tmp_mm._cached_models), 1)

                # Updating router URL via POST /api/settings must invalidate cached models immediately
                r_set = self.client.post("/api/settings", json={"nine_router_base_url": "http://127.0.0.1:29999/v1"})
                self.assertEqual(r_set.status_code, 200)
                self.assertEqual(tmp_mm._cached_models, [])

                # Unreachable gateway must return empty data + router_online=False (no fake model count)
                with mock.patch("urllib.request.urlopen", side_effect=ConnectionRefusedError("refused")):
                    r_off = self.client.get("/api/models")
                    self.assertEqual(r_off.status_code, 200)
                    body_off = r_off.json()
                    self.assertFalse(body_off["router_online"])
                    self.assertEqual(body_off["total"], 0)
                    self.assertEqual(body_off["data"], [])
                    self.assertEqual(body_off["active_model"], "ag/gemini-4-hydrogen")

                # Re-populating cache then force-refreshing while offline must clear stale cache
                tmp_mm._cached_models = ["ag/gemini-4-hydrogen"]
                tmp_mm._cache_timestamp = 1e18
                with mock.patch("urllib.request.urlopen", side_effect=ConnectionRefusedError("refused")):
                    self.assertEqual(tmp_mm.get_available_models(force_refresh=True), [])
                    self.assertEqual(tmp_mm._cached_models, [])

                # Stale agent config model pins absent from live /v1/models self-heal to ""
                tmp_am = am_mod.AgentManager(loader=step4_loader)
                tmp_am.update_agent("researcher", {"model": "retired/missing-model"})
                tmp_am.update_agent("coder", {"model": "ag/gemini-4-hydrogen"})
                with (
                    mock.patch.object(am_mod, "agent_manager", tmp_am),
                    mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResp({"data": [{"id": "ag/gemini-4-hydrogen"}]})),
                ):
                    tmp_mm.get_available_models(force_refresh=True)
                self.assertEqual(tmp_am.get_agent("researcher")["model"], "")
                self.assertEqual(tmp_am.get_agent("coder")["model"], "ag/gemini-4-hydrogen")

        # 2. CLI _create_prompt_reader gracefully falls back to input() without Win32 console
        from bludai import cli as cli_mod

        class _NoConsoleErr(Exception):
            pass

        with (
            mock.patch.object(cli_mod, "PromptSession", side_effect=_NoConsoleErr("No Windows console found")),
            mock.patch("builtins.input", return_value="/exit") as mock_in,
        ):
            reader = cli_mod._create_prompt_reader(str(self.tmp / ".cli_hist"))
            self.assertEqual(reader("bludai (orchestrator)"), "/exit")
            mock_in.assert_called_once()

        class _BrokenPromptSession:
            def prompt(self, *args, **kwargs):
                raise _NoConsoleErr("NoConsoleScreenBufferError")

        fake_tty = mock.MagicMock()
        fake_tty.isatty.return_value = True
        with (
            mock.patch.object(cli_mod.sys, "stdin", fake_tty),
            mock.patch.object(cli_mod.sys, "stdout", fake_tty),
            mock.patch.object(cli_mod, "PromptSession", return_value=_BrokenPromptSession()),
            mock.patch("builtins.input", return_value="/help") as mock_in2,
        ):
            reader2 = cli_mod._create_prompt_reader(str(self.tmp / ".cli_hist2"))
            self.assertEqual(reader2("bludai (orchestrator)"), "/help")
            mock_in2.assert_called_once()

        # 3. Eval harness accepts --lead-model in CLI and forwards lead_model into graph inputs
        import importlib.util

        eval_path = Path(__file__).resolve().parents[1] / "evals" / "run_research_evals.py"
        spec = importlib.util.spec_from_file_location("run_research_evals_test", eval_path)
        eval_mod = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(eval_mod)

        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = eval_mod.main(
                ["--dry-run", "--category", "direct_fast_path", "--limit", "1", "--lead-model", "ag/gemini-4-hydrogen-high"]
            )
        self.assertEqual(rc, 0)
        dry_out = json.loads(buf.getvalue())
        self.assertEqual(dry_out["total_prompts"], 1)
        self.assertEqual(dry_out["lead_model"], "ag/gemini-4-hydrogen-high")

        seen_inputs = {}

        class _FakeGraph:
            def stream(self, inputs, config=None, stream_mode=None):
                seen_inputs.update(inputs)
                yield ("updates", {"lead_agent": {"final_draft": "ok"}})

        with (
            mock.patch("bludai.core.graph.build_graph", return_value=_FakeGraph()),
            mock.patch("bludai.core.llm_client.get_llm_client", side_effect=RuntimeError("skip judge")),
        ):
            res = eval_mod._evaluate_single_case(
                eval_mod.EVAL_PROMPTS[0],
                workspace_path=str(self.ws),
                lead_model="ag/gemini-4-hydrogen-high",
            )
            self.assertEqual(seen_inputs.get("lead_model"), "ag/gemini-4-hydrogen-high")
            self.assertEqual(res["reply_preview"], "ok")

    def test_13_step5_agents_router_validation_crud_and_files(self):
        """Step 5: /api/tools privilege, /api/agents/validate 422 issues, atomic CRUD/rollback, delete guards & raw files."""
        from bludai.api import agents_router as ar_mod
        from bludai.engine.loader import DEFAULT_AGENTS_DIR, AgentLoader

        iso_agents_dir = self.tmp / "step5_agents"
        shutil.copytree(DEFAULT_AGENTS_DIR, iso_agents_dir)
        iso_loader = AgentLoader(agents_dir=iso_agents_dir, builtin_seed_dir=DEFAULT_AGENTS_DIR, auto_load=True)

        with (
            mock.patch.object(ar_mod, "get_agent_loader", return_value=iso_loader),
            mock.patch.object(ar_mod, "recompile_graph"),
        ):
            # 1. GET /api/tools includes privilege classification for every tool
            r_tools = self.client.get("/api/tools")
            self.assertEqual(r_tools.status_code, 200)
            tools_data = r_tools.json()["data"]
            self.assertGreaterEqual(len(tools_data), 15)
            by_id = {t["id"]: t for t in tools_data}
            self.assertEqual(by_id["run_terminal_command"]["privilege"], "execution")
            self.assertEqual(by_id["read_file"]["privilege"], "read_only")
            self.assertEqual(by_id["save_plan"]["privilege"], "planning")

            # 2. GET /api/agents returns hybrid fields + allowed_placeholders + nullable temperature
            r_list = self.client.get("/api/agents")
            self.assertEqual(r_list.status_code, 200)
            list_body = r_list.json()
            self.assertIn("workspace_name", list_body["allowed_placeholders"])
            agents_by_id = {a["id"]: a for a in list_body["data"]}
            self.assertIn("lead_orchestrator", agents_by_id)
            self.assertIn("citation_verifier", agents_by_id)
            self.assertIsNone(agents_by_id["lead_orchestrator"]["llm"]["temperature"])
            self.assertIsNone(agents_by_id["lead_orchestrator"]["temperature"])

            # 3. GET /api/agents/{id}/files reads raw config.json & prompt.md
            r_files = self.client.get("/api/agents/lead_orchestrator/files")
            self.assertEqual(r_files.status_code, 200)
            files_body = r_files.json()
            self.assertEqual(files_body["config_path"], "agents/lead_orchestrator/config.json")
            self.assertIn('"execution_mode": "supervisor"', files_body["config_json"])
            self.assertIn("{{active_roster}}", files_body["prompt_md"])
            self.assertEqual(self.client.get("/api/agents/does_not_exist/files").status_code, 404)

            # 4. POST /api/agents/validate returns structured 422 on bad tool, bad placeholder, supervisor privilege, and cycle
            r_bad_tool = self.client.post(
                "/api/agents/validate",
                json={
                    "config": {
                        "id": "bad_tool_agent",
                        "name": "BadTool",
                        "execution_mode": "worker",
                        "capabilities": {"allowed_tools": ["nonexistent_tool"], "allowed_subagents": []},
                    },
                    "prompt_md": "You are BadTool.",
                },
            )
            self.assertEqual(r_bad_tool.status_code, 422)
            self.assertFalse(r_bad_tool.json()["valid"])
            self.assertIn("UNKNOWN_TOOL", {i["code"] for i in r_bad_tool.json()["issues"]})
            self.assertIsNone(iso_loader.get("bad_tool_agent"))  # Dry-run never writes!

            r_bad_tpl = self.client.post(
                "/api/agents/validate",
                json={
                    "config": {
                        "id": "bad_tpl_agent",
                        "name": "BadTpl",
                        "execution_mode": "worker",
                        "capabilities": {"allowed_tools": ["read_file"], "allowed_subagents": []},
                    },
                    "prompt_md": "Prompt with {{unknown_var_xyz}} placeholder.",
                },
            )
            self.assertEqual(r_bad_tpl.status_code, 422)
            self.assertIn("INVALID_PLACEHOLDER", {i["code"] for i in r_bad_tpl.json()["issues"]})

            r_bad_priv = self.client.post(
                "/api/agents/validate",
                json={
                    "config": {
                        "id": "unsafe_sup",
                        "name": "UnsafeSup",
                        "execution_mode": "supervisor",
                        "guardrails": {"allow_direct_execution": False},
                        "capabilities": {"allowed_tools": ["run_terminal_command"], "allowed_subagents": ["researcher"]},
                    },
                    "prompt_md": "You are UnsafeSup.",
                },
            )
            self.assertEqual(r_bad_priv.status_code, 422)
            self.assertIn("SUPERVISOR_EXECUTION_TOOL", {i["code"] for i in r_bad_priv.json()["issues"]})

            # Create two custom sub-supervisors and verify cycle A -> B -> A is rejected with 422 DELEGATION_CYCLE
            r_sup_a = self.client.post(
                "/api/agents",
                json={
                    "config": {
                        "id": "cycle_a",
                        "name": "CycleA",
                        "execution_mode": "supervisor",
                        "capabilities": {"allowed_tools": ["read_artifact"], "allowed_subagents": ["researcher"]},
                    },
                    "prompt_md": "You are CycleA.",
                },
            )
            self.assertEqual(r_sup_a.status_code, 200)
            self.assertIsNone(r_sup_a.json()["data"]["llm"]["temperature"])
            # Duplicate ID rejected with 409 Conflict
            self.assertEqual(
                self.client.post(
                    "/api/agents",
                    json={"config": {"id": "cycle_a", "name": "CycleA"}, "prompt_md": "Duplicate"},
                ).status_code,
                409,
            )

            r_sup_b = self.client.post(
                "/api/agents",
                json={
                    "config": {
                        "id": "cycle_b",
                        "name": "CycleB",
                        "execution_mode": "supervisor",
                        "capabilities": {"allowed_tools": ["read_artifact"], "allowed_subagents": ["cycle_a"]},
                    },
                    "prompt_md": "You are CycleB.",
                },
            )
            self.assertEqual(r_sup_b.status_code, 200)

            r_cycle = self.client.post(
                "/api/agents/validate",
                json={
                    "config": {
                        "id": "cycle_a",
                        "name": "CycleA",
                        "execution_mode": "supervisor",
                        "capabilities": {"allowed_tools": ["read_artifact"], "allowed_subagents": ["cycle_b"]},
                    },
                    "prompt_md": "You are CycleA.",
                },
            )
            self.assertEqual(r_cycle.status_code, 422)
            self.assertIn("DELEGATION_CYCLE", {i["code"] for i in r_cycle.json()["issues"]})

            # 5. Atomic PUT supports temperature -> 0.4 -> null and leaves disk untouched on 422
            r_set_temp = self.client.put("/api/agents/cycle_a", json={"llm": {"temperature": 0.4, "reasoning_effort": "low"}})
            self.assertEqual(r_set_temp.status_code, 200)
            self.assertEqual(r_set_temp.json()["data"]["llm"]["temperature"], 0.4)
            self.assertEqual(r_set_temp.json()["data"]["llm"]["reasoning_effort"], "low")

            r_clear_temp = self.client.put("/api/agents/cycle_a", json={"temperature": None, "reasoning_effort": None})
            self.assertEqual(r_clear_temp.status_code, 200)
            self.assertIsNone(r_clear_temp.json()["data"]["llm"]["temperature"])
            self.assertIsNone(r_clear_temp.json()["data"]["llm"]["reasoning_effort"])

            r_bad_put = self.client.put("/api/agents/cycle_a", json={"prompt_md": "Broken {{not_allowed}}"})
            self.assertEqual(r_bad_put.status_code, 422)
            self.assertEqual(iso_loader.get("cycle_a").prompt_md, "You are CycleA.")

            # 6. DELETE blocks built-ins & referenced subagents (422), allows deletion once unreferenced
            r_del_builtin = self.client.delete("/api/agents/researcher")
            self.assertEqual(r_del_builtin.status_code, 422)
            self.assertIn("BUILTIN_PROTECTED", {i["code"] for i in r_del_builtin.json()["issues"]})

            r_del_dep = self.client.delete("/api/agents/cycle_a")
            self.assertEqual(r_del_dep.status_code, 422)
            self.assertIn("SUBAGENT_DEPENDENCY", {i["code"] for i in r_del_dep.json()["issues"]})

            self.assertEqual(self.client.delete("/api/agents/cycle_b").status_code, 200)
            self.assertEqual(self.client.delete("/api/agents/cycle_a").status_code, 200)
            self.assertIsNone(iso_loader.get("cycle_a"))

            # 7. Non-destructive POST /api/agents/reset restores modified built-in while keeping custom agents
            self.client.post(
                "/api/agents",
                json={"config": {"id": "keep_me", "name": "KeepMe", "execution_mode": "worker"}, "prompt_md": "Custom."},
            )
            self.client.put("/api/agents/researcher", json={"title": "Edited Title"})
            self.assertEqual(iso_loader.get("researcher").config.title, "Edited Title")

            r_reset = self.client.post("/api/agents/reset")
            self.assertEqual(r_reset.status_code, 200)
            self.assertNotEqual(iso_loader.get("researcher").config.title, "Edited Title")
            self.assertIsNotNone(iso_loader.get("keep_me"))

    def test_14_step5_roles_sync_nullable_temp_and_sse_resume_parity(self):
        """Step 5: /api/roles syncs lead_orchestrator & citation_verifier; ChatRequest keeps temperature=None; SSE stream+resume parity."""
        from bludai.api import server as srv
        from bludai.core import agent_manager as am_mod
        from bludai.core import models_manager as mm_mod
        from bludai.core.graph import build_graph
        from bludai.engine.loader import DEFAULT_AGENTS_DIR, AgentLoader

        iso_dir = self.tmp / "step5_roles_stream"
        shutil.copytree(DEFAULT_AGENTS_DIR, iso_dir)
        iso_loader = AgentLoader(agents_dir=iso_dir, auto_load=True)
        iso_am = am_mod.AgentManager(loader=iso_loader)
        iso_mm = mm_mod.ModelsManager(loader=iso_loader)

        # 1. /api/roles reads & writes unified AgentConfig.llm.model for lead_orchestrator & citation_verifier
        with (
            mock.patch.object(srv, "agent_manager", iso_am),
            mock.patch.object(srv, "models_manager", iso_mm),
            mock.patch.object(srv, "recompile_graph"),
        ):
            r_roles = self.client.get("/api/roles")
            self.assertEqual(r_roles.status_code, 200)
            roles_map = r_roles.json()
            self.assertIn("LeadAgent", roles_map)
            self.assertIn("Verifier", roles_map)

            r_set_lead = self.client.post("/api/roles", json={"role": "lead_orchestrator", "model_name": "ag/gemini-4-hydrogen-high"})
            self.assertEqual(r_set_lead.status_code, 200)
            self.assertEqual(r_set_lead.json()["role"], "LeadAgent")
            self.assertEqual(iso_loader.get("lead_orchestrator").config.llm.model, "ag/gemini-4-hydrogen-high")

            r_set_ver = self.client.post("/api/roles", json={"role": "citation_verifier", "model_name": "ag/gemini-4-hydrogen-low"})
            self.assertEqual(r_set_ver.status_code, 200)
            self.assertEqual(r_set_ver.json()["role"], "Verifier")
            self.assertEqual(iso_loader.get("citation_verifier").config.llm.model, "ag/gemini-4-hydrogen-low")

            updated_roles = self.client.get("/api/roles").json()
            self.assertEqual(updated_roles["LeadAgent"], "ag/gemini-4-hydrogen-high")
            self.assertEqual(updated_roles["Verifier"], "ag/gemini-4-hydrogen-low")

            # Reset via __default__
            self.client.post("/api/roles", json={"role": "LeadAgent", "model_name": "__default__"})
            self.assertEqual(iso_loader.get("lead_orchestrator").config.llm.model, "")

        # 2. Nullable temperature on ChatRequest + dynamic delegate_to_* SSE stream + plan_approval /api/chat/resume parity
        lead_bundle = iso_loader.get("lead_orchestrator")
        iso_loader.save_agent_bundle(
            lead_bundle.config.model_copy(
                update={
                    "planning_policy": lead_bundle.config.planning_policy.model_copy(
                        update={"require_plan_first": "always", "require_human_approval": True}
                    )
                }
            ),
            lead_bundle.prompt_md,
        )
        compiled = build_graph(checkpointer=self.checkpointer, store=self.store, loader=iso_loader)

        seen_temps = []
        lead_llm = _ScriptedLLM(
            [
                AIMessage(
                    content="<think>Creating an approval-gated plan.</think>",
                    tool_calls=[
                        {
                            "id": "p5_plan",
                            "name": "save_plan",
                            "args": {"steps": [{"id": "s1", "title": "Inspect notes.py", "status": "in_progress"}]},
                        }
                    ],
                ),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "p5_del",
                            "name": "delegate_to_codebase_explorer",
                            "args": {"objective": "Read notes.py", "max_tool_calls": 3},
                        }
                    ],
                ),
                AIMessage(content="Final answer: notes.py defines greet()."),
            ]
        )
        worker_llm = _ScriptedLLM(
            [
                AIMessage(content="", tool_calls=[{"id": "p5_rf", "name": "read_file", "args": {"filepath": "notes.py"}}]),
                AIMessage(content="Found greet() in notes.py."),
            ]
        )
        verifier_llm = _ScriptedLLM([AIMessage(content="Verified: `notes.py:L1-L3` defines `greet()`.")])

        def _capture_lead(role=None, model_id=None, temperature=None, **kwargs):
            seen_temps.append(("lead", temperature))
            return lead_llm

        def _capture_worker(role=None, model_id=None, temperature=None, **kwargs):
            seen_temps.append(("worker", temperature))
            return worker_llm

        def _capture_verifier(role=None, model_id=None, temperature=None, **kwargs):
            seen_temps.append(("verifier", temperature))
            return verifier_llm

        def _capture_any(role=None, model_id=None, temperature=None, **kwargs):
            if role == "LeadAgent":
                return _capture_lead(role=role, model_id=model_id, temperature=temperature, **kwargs)
            if role == "Verifier":
                return _capture_verifier(role=role, model_id=model_id, temperature=temperature, **kwargs)
            return _capture_worker(role=role, model_id=model_id, temperature=temperature, **kwargs)

        with (
            mock.patch("bludai.core.graph.app", compiled),
            mock.patch("bludai.api.server.get_checkpointer", return_value=self.checkpointer),
            mock.patch("bludai.api.server.session_manager", self.session_mgr),
            mock.patch("bludai.engine.runtime.get_llm_client", side_effect=_capture_any),
            mock.patch("bludai.engine.runtime.emit_semantic_event"),
        ):
            r_stream = self.client.post(
                "/api/chat/stream",
                json={
                    "thread_id": "p5_stream_hitl",
                    "message": "Inspect notes.py with approval",
                    "temperature": None,
                    "project_path": str(self.ws),
                    "verify_citations": True,
                },
            )
            self.assertEqual(r_stream.status_code, 200)
            evs1 = _parse_sse_events(r_stream.text)
            int_ev = next((e for e in evs1 if e.get("type") == "interrupt"), None)
            self.assertIsNotNone(int_ev)
            self.assertEqual(int_ev["interrupt"]["type"], "plan_approval")

            r_res = self.client.post(
                "/api/chat/resume",
                json={"thread_id": "p5_stream_hitl", "approved": True, "scope": "plan_approval"},
            )
            self.assertEqual(r_res.status_code, 200)
            evs2 = _parse_sse_events(r_res.text)
            ev_names = [e.get("event") or e.get("type") for e in evs2]
            self.assertIn("plan_updated", ev_names)
            self.assertIn("packet_transfer", ev_names)
            self.assertIn("subagent_start", ev_names)
            self.assertIn("subagent_tool", ev_names)
            self.assertIn("subagent_done", ev_names)
            self.assertIn("verifier_start", ev_names)
            self.assertIn("verifier_done", ev_names)
            done_ev = next(e for e in evs2 if e.get("type") == "done")
            self.assertIn("notes.py:L1-L3", done_ev["reply"])

        # Temperature stayed None across lead, worker, and verifier (never forced to 0.2 or 0.0)
        self.assertTrue(len(seen_temps) >= 3)
        self.assertTrue(all(t is None for _, t in seen_temps), f"Expected all nullable temps, got {seen_temps}")

    def test_15_models_test_endpoint_contract_security_and_medium_tags(self):
        """UI Polish Step 2 [BE]: POST /api/models/test contract/SSRF/secret-redaction & GET /api/models Medium tags."""
        import io
        import urllib.error
        from bludai.api import server as srv
        from bludai.core import settings_manager as sm_mod

        fake_env = self.tmp / ".env.models_test"
        fake_json = self.tmp / ".bludai_settings.models_test.json"
        fake_env.write_text(
            'NINE_ROUTER_API_KEY="sk-super-secret-9router-key-9999"\n'
            'OPENAI_API_KEY="sk-super-secret-9router-key-9999"\n'
            'TAVILY_API_KEY="custom-local-secret-7777"\n',
            encoding="utf-8",
        )
        fake_json.write_text(
            json.dumps({"nine_router_base_url": "http://127.0.0.1:20128/v1"}),
            encoding="utf-8",
        )

        with (
            mock.patch.object(sm_mod, "ENV_FILE", str(fake_env)),
            mock.patch.object(sm_mod, "SETTINGS_FILE", str(fake_json)),
            mock.patch.dict("os.environ", {}, clear=False),
        ):
            iso_sm = sm_mod.SettingsManager()
            with mock.patch.object(srv, "settings_manager", iso_sm):
                # 1. 422 on missing, empty, whitespace, control-char, or SSRF extra fields (base_url/api_key)
                with mock.patch("urllib.request.urlopen") as mock_open:
                    for bad_payload in (
                        {},
                        {"model": ""},
                        {"model": "   "},
                        {"model": "bad\nmodel"},
                        {"model": "ag/gemini-4-hydrogen", "base_url": "http://169.254.169.254/latest/meta-data"},
                        {"model": "ag/gemini-4-hydrogen", "api_key": "sk-injected-secret-0000"},
                    ):
                        r_bad = self.client.post("/api/models/test", json=bad_payload)
                        self.assertEqual(r_bad.status_code, 422, f"Expected 422 for {bad_payload}, got {r_bad.status_code}")
                    mock_open.assert_not_called()

                # 2. Successful ping probe: verifies configured URL, minimal payload, short timeout, exact JSON contract
                seen_req = {}

                class _FakeOkResp:
                    status = 200

                    def read(self):
                        return json.dumps(
                            {"choices": [{"message": {"content": "pong"}}]}
                        ).encode("utf-8")

                    def __enter__(self):
                        return self

                    def __exit__(self, *args):
                        return False

                def _fake_urlopen_ok(req, timeout=None):
                    seen_req["url"] = req.full_url
                    seen_req["body"] = json.loads(req.data.decode("utf-8"))
                    seen_req["timeout"] = timeout
                    return _FakeOkResp()

                with mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen_ok):
                    r_ok = self.client.post("/api/models/test", json={"model": "  ag/gemini-4-hydrogen-medium  "})
                self.assertEqual(r_ok.status_code, 200)
                ok_data = r_ok.json()
                self.assertEqual(set(ok_data.keys()), {"model", "status", "latency_ms", "http_status", "message"})
                self.assertEqual(ok_data["model"], "ag/gemini-4-hydrogen-medium")
                self.assertEqual(ok_data["status"], "ok")
                self.assertIsInstance(ok_data["latency_ms"], int)
                self.assertGreaterEqual(ok_data["latency_ms"], 0)
                self.assertEqual(ok_data["http_status"], 200)
                self.assertIn("pong", ok_data["message"])
                self.assertEqual(seen_req["url"], "http://127.0.0.1:20128/v1/chat/completions")
                self.assertEqual(seen_req["body"]["messages"], [{"role": "user", "content": "ping"}])
                self.assertGreaterEqual(seen_req["body"]["max_tokens"], 16)
                self.assertLessEqual(seen_req["body"]["max_tokens"], 32)
                self.assertGreaterEqual(seen_req["timeout"], 12.0)
                self.assertLessEqual(seen_req["timeout"], 15.0)

                # 3. HTTP 404 & HTTP 503 upstream failures map cleanly with http_status & latency_ms
                err_404 = urllib.error.HTTPError(
                    url="http://127.0.0.1:20128/v1/chat/completions",
                    code=404,
                    msg="Not Found",
                    hdrs=None,
                    fp=io.BytesIO(json.dumps({"error": {"message": "Model not found: ag/missing"}}).encode("utf-8")),
                )
                with mock.patch("urllib.request.urlopen", side_effect=err_404):
                    r_404 = self.client.post("/api/models/test", json={"model": "ag/missing"})
                self.assertEqual(r_404.status_code, 200)
                d_404 = r_404.json()
                self.assertEqual(d_404["status"], "error")
                self.assertEqual(d_404["http_status"], 404)
                self.assertIsInstance(d_404["latency_ms"], int)
                self.assertIn("Model not found", d_404["message"])

                err_503 = urllib.error.HTTPError(
                    url="http://127.0.0.1:20128/v1/chat/completions",
                    code=503,
                    msg="Service Unavailable",
                    hdrs=None,
                    fp=io.BytesIO(b'{"error":{"message":"Upstream provider overloaded"}}'),
                )
                with mock.patch("urllib.request.urlopen", side_effect=err_503):
                    r_503 = self.client.post("/api/models/test", json={"model": "ag/overloaded"})
                self.assertEqual(r_503.status_code, 200)
                d_503 = r_503.json()
                self.assertEqual(d_503["status"], "error")
                self.assertEqual(d_503["http_status"], 503)
                self.assertIn("Upstream provider overloaded", d_503["message"])

                # 4. Timeout returns http_status=None and safe message
                with mock.patch("urllib.request.urlopen", side_effect=TimeoutError("timed out")):
                    r_to = self.client.post("/api/models/test", json={"model": "ag/slow-model"})
                self.assertEqual(r_to.status_code, 200)
                d_to = r_to.json()
                self.assertEqual(d_to["status"], "error")
                self.assertIsNone(d_to["http_status"])
                self.assertIn("timed out", d_to["message"].lower())

                # 5. Secret redaction: API keys, Bearer tokens, and Authorization headers never leak
                leaking_body = (
                    '{"error":{"message":"Auth failed for Authorization: Bearer sk-super-secret-9router-key-9999 '
                    'and api_key=custom-local-secret-7777 and sk-third-party-leak-88888"}}'
                ).encode("utf-8")
                err_401 = urllib.error.HTTPError(
                    url="http://127.0.0.1:20128/v1/chat/completions",
                    code=401,
                    msg="Unauthorized",
                    hdrs=None,
                    fp=io.BytesIO(leaking_body),
                )
                with mock.patch("urllib.request.urlopen", side_effect=err_401):
                    r_401 = self.client.post("/api/models/test", json={"model": "ag/gemini-4-hydrogen"})
                self.assertEqual(r_401.status_code, 200)
                d_401 = r_401.json()
                self.assertEqual(d_401["status"], "error")
                self.assertEqual(d_401["http_status"], 401)
                self.assertNotIn("sk-super-secret-9router-key-9999", r_401.text)
                self.assertNotIn("custom-local-secret-7777", r_401.text)
                self.assertNotIn("sk-third-party-leak-88888", r_401.text)
                self.assertIn("[REDACTED]", d_401["message"])

        # 6. GET /api/models tag classification: High / Medium / Fast (explicit effort suffixes before family fallbacks)
        sample_models = [
            "ag/gemini-4-hydrogen-xhigh",
            "ag/gemini-4-hydrogen-high",
            "ag/claude-sonnet-5-5-max",
            "ag/gemini-3.8-flash-high",
            "ag/gemini-2.5-pro",
            "ag/claude-opus-4-6",
            "ag/gemini-4-hydrogen-medium",
            "ag/gemini-3-flash-medium",
            "ag/gemini-2.5-pro-medium",
            "openai/o3_medium",
            "ag/gemini-4-hydrogen-low",
            "ag/gemini-3.1-pro-low",
            "ag/claude-opus-5-5-low",
            "ag/gemini-3.8-flash",
            "openai/gpt-4o-mini",
            "openrouter/minimax/minimax-m3:free",
            "ag/gemini-4-hydrogen",
        ]
        with (
            mock.patch.object(srv.models_manager, "get_available_models", return_value=sample_models),
            mock.patch.object(srv.models_manager, "get_best_default_model", return_value="ag/gemini-4-hydrogen"),
            mock.patch.object(srv.models_manager, "get_all_roles", return_value={}),
        ):
            r_models = self.client.get("/api/models")
        self.assertEqual(r_models.status_code, 200)
        tags_by_id = {m["id"]: m["tag"] for m in r_models.json()["data"]}
        self.assertEqual(
            tags_by_id,
            {
                "ag/gemini-4-hydrogen-xhigh": "High",
                "ag/gemini-4-hydrogen-high": "High",
                "ag/claude-sonnet-5-5-max": "High",
                "ag/gemini-3.8-flash-high": "High",
                "ag/gemini-2.5-pro": "High",
                "ag/claude-opus-4-6": "High",
                "ag/gemini-4-hydrogen-medium": "Medium",
                "ag/gemini-3-flash-medium": "Medium",
                "ag/gemini-2.5-pro-medium": "Medium",
                "openai/o3_medium": "Medium",
                "ag/gemini-4-hydrogen-low": "Fast",
                "ag/gemini-3.1-pro-low": "Fast",
                "ag/claude-opus-5-5-low": "Fast",
                "ag/gemini-3.8-flash": "Fast",
                "openai/gpt-4o-mini": "Fast",
                "openrouter/minimax/minimax-m3:free": "Fast",
                "ag/gemini-4-hydrogen": "Fast",
            },
        )

    def test_16_be_hardening_local_url_batch_ping_guardrail_and_fleet_order(self):
        """BE Hardening: normalize_local_url, POST /api/models/test-batch, post_processor target guard, canonical fleet order."""
        from bludai.api import agents_router as ar_mod
        from bludai.api import server as srv
        from bludai.core import models_manager as mm_mod
        from bludai.core import settings_manager as sm_mod
        from bludai.engine.loader import DEFAULT_AGENTS_DIR, AgentLoader

        # 1. normalize_local_url rewrites localhost -> 127.0.0.1 without altering remote URLs or stored settings
        self.assertEqual(sm_mod.normalize_local_url("http://localhost:20128/v1"), "http://127.0.0.1:20128/v1")
        self.assertEqual(
            sm_mod.normalize_local_url("https://LOCALHOST:8443/api?x=1"),
            "https://127.0.0.1:8443/api?x=1",
        )
        self.assertEqual(sm_mod.normalize_local_url("http://127.0.0.1:20128/v1"), "http://127.0.0.1:20128/v1")
        self.assertEqual(sm_mod.normalize_local_url("https://api.openai.com/v1"), "https://api.openai.com/v1")

        seen_urls = []

        class _FakeModelsResp:
            status = 200

            def read(self):
                return json.dumps({"data": [{"id": "ag/gemini-4-hydrogen"}]}).encode("utf-8")

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def _capture_urlopen(req, timeout=None):
            seen_urls.append(req.full_url)
            return _FakeModelsResp()

        fake_env = self.tmp / ".env.localurl"
        fake_json = self.tmp / ".bludai_settings.localurl.json"
        fake_env.write_text('NINE_ROUTER_API_KEY="sk-local-test-1234"\n', encoding="utf-8")
        fake_json.write_text(json.dumps({"nine_router_base_url": "http://localhost:20128/v1"}), encoding="utf-8")
        with (
            mock.patch.object(sm_mod, "ENV_FILE", str(fake_env)),
            mock.patch.object(sm_mod, "SETTINGS_FILE", str(fake_json)),
            mock.patch.dict("os.environ", {}, clear=False),
        ):
            iso_sm = sm_mod.SettingsManager()
            self.assertEqual(iso_sm.get_settings()["nine_router_base_url"], "http://localhost:20128/v1")
            with (
                mock.patch.object(sm_mod, "settings_manager", iso_sm),
                mock.patch("urllib.request.urlopen", side_effect=_capture_urlopen),
            ):
                mm = mm_mod.ModelsManager()
                models = mm.get_available_models(force_refresh=True)
                self.assertEqual(models, ["ag/gemini-4-hydrogen"])
                self.assertEqual(seen_urls[-1], "http://127.0.0.1:20128/v1/models")

        # 2. POST /api/models/test-batch: validation, deduplication, order preservation, mixed results, SSRF 422
        with mock.patch.object(srv.settings_manager, "test_model_inference") as mock_probe:
            for bad_payload in (
                {},
                {"models": []},
                {"models": [""]},
                {"models": [f"m/{i}" for i in range(11)]},
                {"models": ["ag/gemini-4-hydrogen"], "base_url": "http://169.254.169.254/latest/meta-data"},
            ):
                r_bad = self.client.post("/api/models/test-batch", json=bad_payload)
                self.assertEqual(r_bad.status_code, 422, f"Expected 422 for {bad_payload}, got {r_bad.status_code}")
            mock_probe.assert_not_called()

        def _fake_probe(model: str):
            if model == "ag/broken":
                return {"model": model, "status": "error", "latency_ms": 40, "http_status": 503, "message": "HTTP 503: down"}
            return {"model": model, "status": "ok", "latency_ms": 120, "http_status": 200, "message": "OK (120ms): pong"}

        with mock.patch.object(srv.settings_manager, "test_model_inference", side_effect=_fake_probe):
            r_batch = self.client.post(
                "/api/models/test-batch",
                json={"models": ["ag/gemini-4-hydrogen", "ag/broken", "ag/gemini-4-hydrogen"]},
            )
        self.assertEqual(r_batch.status_code, 200)
        bdata = r_batch.json()
        self.assertEqual(bdata["total"], 2)
        self.assertEqual(bdata["ok_count"], 1)
        self.assertEqual(bdata["error_count"], 1)
        self.assertEqual([r["model"] for r in bdata["results"]], ["ag/gemini-4-hydrogen", "ag/broken"])
        self.assertEqual([r["status"] for r in bdata["results"]], ["ok", "error"])
        self.assertEqual(bdata["results"][1]["http_status"], 503)

        # 3 & 4. Canonical fleet ordering & INVALID_SUBAGENT_TARGET rejecting post_processor delegation targets
        iso_dir = self.tmp / "agents_be_hardening"
        shutil.copytree(DEFAULT_AGENTS_DIR, iso_dir)
        iso_loader = AgentLoader(agents_dir=iso_dir, auto_load=True)
        with mock.patch.object(ar_mod, "get_agent_loader", return_value=iso_loader):
            r_agents = self.client.get("/api/agents")
            self.assertEqual(r_agents.status_code, 200)
            ordered = r_agents.json()["data"]
            self.assertEqual(ordered[0]["id"], "lead_orchestrator")
            self.assertEqual(ordered[0]["execution_mode"], "supervisor")
            self.assertEqual(ordered[-1]["id"], "citation_verifier")
            self.assertEqual(ordered[-1]["execution_mode"], "post_processor")
            worker_names = [a["name"] for a in ordered[1:-1]]
            self.assertEqual(worker_names, sorted(worker_names, key=str.lower))

            r_bad_target = self.client.post(
                "/api/agents/validate",
                json={
                    "config": {
                        "id": "lead_orchestrator",
                        "name": "LeadAgent",
                        "execution_mode": "supervisor",
                        "capabilities": {
                            "allowed_tools": ["read_artifact"],
                            "allowed_subagents": ["researcher", "citation_verifier"],
                        },
                    },
                    "prompt_md": "You are LeadAgent.",
                },
            )
            self.assertEqual(r_bad_target.status_code, 422)
            self.assertIn("INVALID_SUBAGENT_TARGET", {i["code"] for i in r_bad_target.json()["issues"]})

    def test_17_cancelled_stream_sets_cancelled_flag_and_preserves_subagent_tokens(self):
        """Round 3 BE Step 2: Cancelled SSE stream emits done.cancelled=True and preserves accumulated subagent tokens."""
        from bludai.core.run_manager import run_manager

        compiled = self._compile_graph()
        thread_id = "p3_cancel_preserve_tokens"

        lead_llm = _ScriptedLLM(
            [
                AIMessage(
                    content="<think>Delegating notes.py inspection.</think>",
                    tool_calls=[
                        {
                            "id": "c_del_1",
                            "name": "delegate_to_codebase_explorer",
                            "args": {"objective": "Read notes.py", "max_tool_calls": 3},
                        }
                    ],
                    usage_metadata={"input_tokens": 120, "output_tokens": 45, "total_tokens": 165},
                ),
                # Should never run because cancel_run triggers before turn 2
                AIMessage(content="Should not reach final synthesis."),
            ]
        )

        def _worker_turn_2(_messages):
            # Simulate user calling POST /api/chat/stop right as specialist completes, before LeadAgent turn 2
            stop_resp = self.client.post("/api/chat/stop", json={"thread_id": thread_id})
            self.assertEqual(stop_resp.status_code, 200)
            self.assertEqual(stop_resp.json()["status"], "cancelled")
            self.assertTrue(stop_resp.json()["cancelled"])
            return AIMessage(
                content="Read notes.py: greet() returns hi.",
                usage_metadata={"input_tokens": 500, "output_tokens": 80, "total_tokens": 580},
            )

        worker_llm = _ScriptedLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[{"id": "c_rf_1", "name": "read_file", "args": {"filepath": "notes.py"}}],
                    usage_metadata={"input_tokens": 400, "output_tokens": 50, "total_tokens": 450},
                ),
                _worker_turn_2,
            ]
        )

        def _pick_llm(role=None, **_kwargs):
            return lead_llm if role == "LeadAgent" else worker_llm

        with (
            mock.patch("bludai.core.graph.app", compiled),
            mock.patch("bludai.api.server.get_checkpointer", return_value=self.checkpointer),
            mock.patch("bludai.api.server.session_manager", self.session_mgr),
            mock.patch("bludai.engine.runtime.get_llm_client", side_effect=_pick_llm),
            mock.patch("bludai.engine.runtime.emit_semantic_event"),
        ):
            resp = self.client.post(
                "/api/chat/stream",
                json={
                    "thread_id": thread_id,
                    "message": "Inspect notes.py",
                    "project_path": str(self.ws),
                    "verify_citations": False,
                },
            )
            self.assertEqual(resp.status_code, 200)
            events = _parse_sse_events(resp.text)

            self.assertTrue(any((e.get("event") or e.get("type")) == "cancelled" for e in events))
            done_ev = next(e for e in events if e.get("type") == "done")
            self.assertTrue(done_ev["cancelled"])
            # Lead turn 1 (120/45) + subagent turns (400+500=900 / 50+80=130) => 1020 / 175 / 1195
            self.assertEqual(done_ev["tokens"], {"input": 1020, "output": 175, "total": 1195})
            self.assertEqual(done_ev["trace"]["subagents"][0]["tokens"]["total"], 1030)

            saved = self.session_mgr.get_turn_traces(thread_id)
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0]["tokens"]["total"], 1195)

        # Part B: Mid-superstep abort before checkpointer commits subagent_tokens still preserves custom-event tokens
        abort_thread = "p3_cancel_uncommitted_subagent"

        class _AbortingCompiledApp:
            def stream(self, _inputs, config=None, stream_mode=None):
                yield (
                    "custom",
                    {
                        "event": "subagent_start",
                        "subagent_id": "sub_1_researcher",
                        "role": "Researcher",
                        "objective": "Lookup docs",
                        "budget": 8,
                    },
                )
                yield (
                    "custom",
                    {
                        "event": "subagent_done",
                        "subagent_id": "sub_1_researcher",
                        "role": "Researcher",
                        "status": "completed",
                        "tools_used": 2,
                        "budget": 8,
                        "tokens": {"input": 700, "output": 250, "total": 950},
                    },
                )
                run_manager.cancel_run(abort_thread)
                raise RuntimeError("socket closed during cancel")

        with (
            mock.patch("bludai.core.graph.app", _AbortingCompiledApp()),
            mock.patch("bludai.api.server.get_checkpointer", return_value=self.checkpointer),
            mock.patch("bludai.api.server.session_manager", self.session_mgr),
        ):
            r_abort = self.client.post(
                "/api/chat/stream",
                json={
                    "thread_id": abort_thread,
                    "message": "Research something",
                    "project_path": str(self.ws),
                    "verify_citations": False,
                },
            )
            self.assertEqual(r_abort.status_code, 200)
            abort_evs = _parse_sse_events(r_abort.text)
            self.assertFalse(any(e.get("type") == "error" for e in abort_evs))
            self.assertTrue(any((e.get("event") or e.get("type")) == "cancelled" for e in abort_evs))
            done_abort = next(e for e in abort_evs if e.get("type") == "done")
            self.assertTrue(done_abort["cancelled"])
            self.assertGreaterEqual(done_abort["tokens"]["input"], 700)
            self.assertGreaterEqual(done_abort["tokens"]["output"], 250)
            self.assertGreaterEqual(done_abort["tokens"]["total"], 950)

    def test_18_models_test_tools_endpoint_parallel_single_plain_and_security(self):
        """Round 3 BE Step 3: POST /api/models/test-tools (parallel, single, plain-text, 422, SSRF, secret redaction)."""
        import io
        import urllib.error
        from bludai.api import server as srv
        from bludai.core import settings_manager as sm_mod

        fake_env = self.tmp / ".env.tools_probe"
        fake_json = self.tmp / ".bludai_settings.tools_probe.json"
        fake_env.write_text(
            'NINE_ROUTER_API_KEY="sk-tools-secret-999999"\n'
            'OPENAI_API_KEY="sk-tools-secret-999999"\n'
            'BRAVE_API_KEY="BSA-brave-secret-111111"\n',
            encoding="utf-8",
        )
        fake_json.write_text(
            json.dumps({"nine_router_base_url": "http://localhost:20128/v1"}),
            encoding="utf-8",
        )

        class _FakeResp:
            def __init__(self, body_bytes: bytes, status: int = 200):
                self._body = body_bytes
                self.status = status

            def read(self):
                return self._body

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        expected_keys = {
            "model",
            "status",
            "supports_tools",
            "supports_parallel",
            "latency_ms",
            "http_status",
            "message",
        }

        with (
            mock.patch.object(sm_mod, "ENV_FILE", str(fake_env)),
            mock.patch.object(sm_mod, "SETTINGS_FILE", str(fake_json)),
            mock.patch.dict("os.environ", {}, clear=False),
        ):
            iso_sm = sm_mod.SettingsManager()
            with mock.patch.object(srv, "settings_manager", iso_sm):
                # 1. 422 validation & SSRF rejection (zero outbound calls)
                with mock.patch("urllib.request.urlopen") as mock_open:
                    for bad in (
                        {},
                        {"model": ""},
                        {"model": "   "},
                        {"model": "bad\nmodel"},
                        {"model": "ag/gemini-4-hydrogen", "base_url": "http://169.254.169.254/latest/meta-data"},
                        {"model": "ag/gemini-4-hydrogen", "api_key": "sk-injected"},
                    ):
                        r_bad = self.client.post("/api/models/test-tools", json=bad)
                        self.assertEqual(r_bad.status_code, 422, f"Expected 422 for {bad}, got {r_bad.status_code}")
                    mock_open.assert_not_called()

                # 2. Parallel tool calls (echo_a + echo_b)
                seen_req = {}
                parallel_body = json.dumps(
                    {
                        "choices": [
                            {
                                "message": {
                                    "role": "assistant",
                                    "content": None,
                                    "tool_calls": [
                                        {"id": "c1", "type": "function", "function": {"name": "echo_a", "arguments": '{"text":"alpha"}'}},
                                        {"id": "c2", "type": "function", "function": {"name": "echo_b", "arguments": '{"text":"beta"}'}},
                                    ],
                                }
                            }
                        ]
                    }
                ).encode("utf-8")

                def _open_parallel(req, timeout=None):
                    seen_req["url"] = req.full_url
                    seen_req["body"] = json.loads(req.data.decode("utf-8"))
                    seen_req["timeout"] = timeout
                    return _FakeResp(parallel_body)

                with mock.patch("urllib.request.urlopen", side_effect=_open_parallel):
                    r_par = self.client.post("/api/models/test-tools", json={"model": "ag/gemini-4-hydrogen-low"})
                self.assertEqual(r_par.status_code, 200)
                d_par = r_par.json()
                self.assertEqual(set(d_par.keys()), expected_keys)
                self.assertEqual(d_par["status"], "ok")
                self.assertTrue(d_par["supports_tools"])
                self.assertTrue(d_par["supports_parallel"])
                self.assertEqual(d_par["http_status"], 200)
                self.assertIsInstance(d_par["latency_ms"], int)
                self.assertEqual(seen_req["url"], "http://127.0.0.1:20128/v1/chat/completions")
                sent_tool_names = [t["function"]["name"] for t in seen_req["body"]["tools"]]
                self.assertEqual(sent_tool_names, ["echo_a", "echo_b"])

                # 3. Single tool call only (echo_a)
                single_body = json.dumps(
                    {
                        "choices": [
                            {
                                "message": {
                                    "role": "assistant",
                                    "content": "",
                                    "tool_calls": [
                                        {"id": "c1", "type": "function", "function": {"name": "echo_a", "arguments": '{"text":"alpha"}'}},
                                    ],
                                }
                            }
                        ]
                    }
                ).encode("utf-8")
                with mock.patch("urllib.request.urlopen", return_value=_FakeResp(single_body)):
                    r_one = self.client.post("/api/models/test-tools", json={"model": "oc/single-tool"})
                self.assertEqual(r_one.status_code, 200)
                d_one = r_one.json()
                self.assertEqual(d_one["status"], "ok")
                self.assertTrue(d_one["supports_tools"])
                self.assertFalse(d_one["supports_parallel"])
                self.assertEqual(d_one["http_status"], 200)

                # 4. Plain-text-only model (0 tool calls)
                plain_body = json.dumps(
                    {"choices": [{"message": {"role": "assistant", "content": "alpha and beta"}}]}
                ).encode("utf-8")
                with mock.patch("urllib.request.urlopen", return_value=_FakeResp(plain_body)):
                    r_plain = self.client.post("/api/models/test-tools", json={"model": "oc/plain-only"})
                self.assertEqual(r_plain.status_code, 200)
                d_plain = r_plain.json()
                self.assertEqual(d_plain["status"], "ok")
                self.assertFalse(d_plain["supports_tools"])
                self.assertFalse(d_plain["supports_parallel"])
                self.assertEqual(d_plain["http_status"], 200)

                # 5. SSE chunked parallel tool calls fallback
                sse_body = (
                    'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"s1","function":{"name":"echo_a","arguments":""}}]}}]}\n'
                    'data: {"choices":[{"delta":{"tool_calls":[{"index":1,"id":"s2","function":{"name":"echo_b","arguments":""}}]}}]}\n'
                    "data: [DONE]\n"
                ).encode("utf-8")
                with mock.patch("urllib.request.urlopen", return_value=_FakeResp(sse_body)):
                    r_sse = self.client.post("/api/models/test-tools", json={"model": "ag/sse-parallel"})
                self.assertEqual(r_sse.status_code, 200)
                self.assertTrue(r_sse.json()["supports_tools"])
                self.assertTrue(r_sse.json()["supports_parallel"])

                # 6. Upstream HTTP 401/503 error never leaks API keys / Authorization headers
                leaking_401 = urllib.error.HTTPError(
                    url="http://127.0.0.1:20128/v1/chat/completions",
                    code=401,
                    msg="Unauthorized",
                    hdrs=None,
                    fp=io.BytesIO(
                        b'{"error":{"message":"Rejected Authorization: Bearer sk-tools-secret-999999 with BSA-brave-secret-111111"}}'
                    ),
                )
                with mock.patch("urllib.request.urlopen", side_effect=leaking_401):
                    r_err = self.client.post("/api/models/test-tools", json={"model": "ag/gemini-4-hydrogen"})
                self.assertEqual(r_err.status_code, 200)
                d_err = r_err.json()
                self.assertEqual(d_err["status"], "error")
                self.assertFalse(d_err["supports_tools"])
                self.assertFalse(d_err["supports_parallel"])
                self.assertEqual(d_err["http_status"], 401)
                self.assertNotIn("sk-tools-secret-999999", r_err.text)
                self.assertNotIn("BSA-brave-secret-111111", r_err.text)
                self.assertIn("[REDACTED]", d_err["message"])

    def test_19_v3_step1_cancelled_history_verifier_tokens_and_global_fallback(self):
        """v3 Step 1: cancelled history reload, verifier_done tokens without double-counting, and global fallback_model."""
        from bludai.api import server as srv
        from bludai.core import settings_manager as sm_mod
        from bludai.core.graph import build_graph
        from bludai.core.run_manager import run_manager
        from bludai.engine.loader import DEFAULT_AGENTS_DIR, AgentLoader
        from bludai.engine.runtime import AgentRuntime, resolve_fallback_model

        compiled = build_graph(checkpointer=self.checkpointer, store=self.store)

        # --- Part A: Cancelled turn reload preserves cancelled=True, trace, duration, tokens ---
        cancel_thread = "v3_s1_cancel_reload"
        lead_call_count = 0

        class _CancelAfterSubagentLead:
            def bind_tools(self, _tools):
                return self

            def invoke(self, _messages):
                nonlocal lead_call_count
                lead_call_count += 1
                if lead_call_count == 1:
                    return AIMessage(
                        content="<think>Delegating to inspect notes.py</think>",
                        tool_calls=[
                            {
                                "id": "v3_s1_del",
                                "name": "delegate_to_codebase_explorer",
                                "args": {"objective": "Inspect notes.py", "max_tool_calls": 3},
                            }
                        ],
                        usage_metadata={"input_tokens": 120, "output_tokens": 45, "total_tokens": 165},
                    )
                run_manager.cancel_run(cancel_thread)
                return AIMessage(content="Should not leak after stop")

        worker_llm = _ScriptedLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[{"id": "v3_s1_rf", "name": "read_file", "args": {"filepath": "notes.py"}}],
                    usage_metadata={"input_tokens": 400, "output_tokens": 50, "total_tokens": 450},
                ),
                AIMessage(
                    content="notes.py defines greet().",
                    usage_metadata={"input_tokens": 500, "output_tokens": 80, "total_tokens": 580},
                ),
            ]
        )
        lead_cancel_llm = _CancelAfterSubagentLead()

        def _pick_cancel_llm(role=None, model_id=None, temperature=None, **kwargs):
            return lead_cancel_llm if role == "LeadAgent" else worker_llm

        with (
            mock.patch("bludai.core.graph.app", compiled),
            mock.patch("bludai.api.server.get_checkpointer", return_value=self.checkpointer),
            mock.patch("bludai.api.server.session_manager", self.session_mgr),
            mock.patch("bludai.engine.runtime.get_llm_client", side_effect=_pick_cancel_llm),
            mock.patch("bludai.engine.runtime.emit_semantic_event"),
        ):
            r_stream = self.client.post(
                "/api/chat/stream",
                json={
                    "thread_id": cancel_thread,
                    "message": "Inspect notes.py",
                    "project_path": str(self.ws),
                    "verify_citations": False,
                },
            )
            self.assertEqual(r_stream.status_code, 200)

            r_hist = self.client.get(f"/api/sessions/{cancel_thread}/history")
            self.assertEqual(r_hist.status_code, 200)
            hist_msgs = r_hist.json()["messages"]
            self.assertEqual(len(hist_msgs), 2)
            self.assertEqual(hist_msgs[0], {"role": "user", "content": "Inspect notes.py"})
            reloaded = hist_msgs[1]
            self.assertEqual(reloaded["role"], "assistant")
            self.assertEqual(reloaded["content"], "")
            self.assertIs(reloaded["cancelled"], True)
            self.assertIsInstance(reloaded["trace"], dict)
            self.assertEqual(len(reloaded["trace"]["subagents"]), 1)
            self.assertIsInstance(reloaded["duration"], (int, float))
            self.assertEqual(reloaded["tokens"], {"input": 1020, "output": 175, "total": 1195})

        # --- Part B: Non-cancelled errors are NEVER mislabeled as cancelled=True; legacy cancelled rows still restore ---
        non_cancel_thread = "v3_s1_non_cancel_err"
        self.session_mgr.create_or_update_session(non_cancel_thread, "Err Test", "role", project_path=str(self.ws))
        # Seed checkpointer state with 2 user turns and NO final_ai on either turn
        fake_state = {
            "channel_values": {
                "messages": [
                    HumanMessage(content="Turn 0 errored with partial trace"),
                    HumanMessage(content="Turn 1 errored empty"),
                    HumanMessage(content="Turn 2 legacy cancelled subagent"),
                ],
                "plan": [],
                "artifacts": [],
                "collected_sources": [],
            }
        }
        self.session_mgr.save_turn_trace(
            thread_id=non_cancel_thread,
            turn_index=0,
            user_message="Turn 0 errored with partial trace",
            trace={
                "plan": [],
                "lead_thoughts": [],
                "subagents": [{"subagent_id": "s1", "role": "Coder", "status": "error"}],
                "verifier": None,
            },
            duration=1.2,
            tokens={"input": 50, "output": 10, "total": 60},
            cancelled=False,
        )
        self.session_mgr.save_turn_trace(
            thread_id=non_cancel_thread,
            turn_index=1,
            user_message="Turn 1 errored empty",
            trace=None,
            duration=0.3,
            tokens={"input": 0, "output": 0, "total": 0},
            cancelled=False,
        )
        # Legacy DB row with cancelled=False column but subagent status="cancelled"
        self.session_mgr.save_turn_trace(
            thread_id=non_cancel_thread,
            turn_index=2,
            user_message="Turn 2 legacy cancelled subagent",
            trace={
                "plan": [],
                "lead_thoughts": [],
                "subagents": [{"subagent_id": "s2", "role": "Researcher", "status": "cancelled"}],
                "verifier": None,
            },
            duration=2.5,
            tokens={"input": 300, "output": 40, "total": 340},
            cancelled=False,
        )

        class _StaticCP:
            def get(self, _cfg):
                return fake_state

        with (
            mock.patch("bludai.api.server.get_checkpointer", return_value=_StaticCP()),
            mock.patch("bludai.api.server.session_manager", self.session_mgr),
        ):
            r_nc = self.client.get(f"/api/sessions/{non_cancel_thread}/history")
            self.assertEqual(r_nc.status_code, 200)
            nc_msgs = r_nc.json()["messages"]
            # Turn 0: user + partial assistant (NOT cancelled)
            self.assertEqual(nc_msgs[0]["role"], "user")
            self.assertEqual(nc_msgs[1]["role"], "assistant")
            self.assertNotIn("cancelled", nc_msgs[1])
            self.assertEqual(nc_msgs[1]["tokens"], {"input": 50, "output": 10, "total": 60})
            # Turn 1: user only (empty non-cancelled error skipped)
            self.assertEqual(nc_msgs[2], {"role": "user", "content": "Turn 1 errored empty"})
            # Turn 2: user + legacy cancelled assistant (cancelled=True derived from trace)
            self.assertEqual(nc_msgs[3], {"role": "user", "content": "Turn 2 legacy cancelled subagent"})
            self.assertEqual(nc_msgs[4]["role"], "assistant")
            self.assertEqual(nc_msgs[4]["content"], "")
            self.assertIs(nc_msgs[4]["cancelled"], True)
            self.assertEqual(nc_msgs[4]["tokens"], {"input": 300, "output": 40, "total": 340})

        # --- Part C: Verifier tokens in verifier_done & trace.verifier without double-counting ---
        ver_thread = "v3_s1_verifier_tokens"
        lead_ver_llm = _ScriptedLLM(
            [
                AIMessage(
                    content="<think>Need to inspect notes.py</think>",
                    tool_calls=[
                        {
                            "id": "v3_ver_del",
                            "name": "delegate_to_codebase_explorer",
                            "args": {"objective": "Read notes.py", "max_tool_calls": 3},
                        }
                    ],
                    usage_metadata={"input_tokens": 100, "output_tokens": 40, "total_tokens": 140},
                ),
                AIMessage(
                    content="notes.py defines greet().",
                    usage_metadata={"input_tokens": 150, "output_tokens": 50, "total_tokens": 200},
                ),
            ]
        )
        worker_ver_llm = _ScriptedLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[{"id": "v3_ver_rf", "name": "read_file", "args": {"filepath": "notes.py"}}],
                    usage_metadata={"input_tokens": 200, "output_tokens": 30, "total_tokens": 230},
                ),
                AIMessage(
                    content="Found greet() at notes.py:L1-L3.",
                    usage_metadata={"input_tokens": 100, "output_tokens": 30, "total_tokens": 130},
                ),
            ]
        )
        verifier_ok_llm = _ScriptedLLM(
            [
                AIMessage(
                    content="Verified: `notes.py:L1-L3` defines `greet()`.",
                    usage_metadata={"input_tokens": 200, "output_tokens": 70, "total_tokens": 270},
                )
            ]
        )

        def _pick_ver_llm(role=None, model_id=None, temperature=None, **kwargs):
            if role == "LeadAgent":
                return lead_ver_llm
            if role == "Verifier":
                return verifier_ok_llm
            return worker_ver_llm

        with (
            mock.patch("bludai.core.graph.app", compiled),
            mock.patch("bludai.api.server.get_checkpointer", return_value=self.checkpointer),
            mock.patch("bludai.api.server.session_manager", self.session_mgr),
            mock.patch("bludai.engine.runtime.get_llm_client", side_effect=_pick_ver_llm),
            mock.patch("bludai.engine.runtime.emit_semantic_event"),
        ):
            r_ver = self.client.post(
                "/api/chat/stream",
                json={
                    "thread_id": ver_thread,
                    "message": "Check greet in notes.py",
                    "project_path": str(self.ws),
                    "verify_citations": True,
                },
            )
            self.assertEqual(r_ver.status_code, 200)
            ver_evs = _parse_sse_events(r_ver.text)
            vd_ev = next(e for e in ver_evs if (e.get("event") or e.get("type")) == "verifier_done")
            self.assertEqual(vd_ev["status"], "completed")
            self.assertEqual(vd_ev["tokens"], {"input": 200, "output": 70, "total": 270})

            done_ver = next(e for e in ver_evs if e.get("type") == "done")
            self.assertEqual(
                done_ver["trace"]["verifier"]["tokens"],
                {"input": 200, "output": 70, "total": 270},
            )
            # Lead (100+150 / 40+50) + Worker (200+100 / 30+30) + Verifier (200 / 70) => 750 / 220 / 970 (no double count!)
            self.assertEqual(done_ver["tokens"], {"input": 750, "output": 220, "total": 970})

            r_vhist = self.client.get(f"/api/sessions/{ver_thread}/history")
            self.assertEqual(r_vhist.status_code, 200)
            v_assistant = r_vhist.json()["messages"][1]
            self.assertEqual(
                v_assistant["trace"]["verifier"]["tokens"],
                {"input": 200, "output": 70, "total": 270},
            )
            self.assertEqual(v_assistant["tokens"], {"input": 750, "output": 220, "total": 970})

        # Part C2: Verifier fail-open (empty response with usage_metadata) still emits error + tokens and folds once
        ver_err_thread = "v3_s1_verifier_err_tokens"
        lead_ver_err_llm = _ScriptedLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "v3_verr_del",
                            "name": "delegate_to_codebase_explorer",
                            "args": {"objective": "Read notes.py", "max_tool_calls": 3},
                        }
                    ],
                    usage_metadata={"input_tokens": 100, "output_tokens": 20, "total_tokens": 120},
                ),
                AIMessage(
                    content="Draft reply from Lead.",
                    usage_metadata={"input_tokens": 120, "output_tokens": 30, "total_tokens": 150},
                ),
            ]
        )
        worker_ver_err_llm = _ScriptedLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[{"id": "v3_verr_rf", "name": "read_file", "args": {"filepath": "notes.py"}}],
                    usage_metadata={"input_tokens": 80, "output_tokens": 10, "total_tokens": 90},
                ),
                AIMessage(
                    content="notes.py read ok.",
                    usage_metadata={"input_tokens": 60, "output_tokens": 10, "total_tokens": 70},
                ),
            ]
        )
        verifier_empty_llm = _ScriptedLLM(
            [AIMessage(content="", usage_metadata={"input_tokens": 180, "output_tokens": 5, "total_tokens": 185})]
        )

        def _pick_ver_err_llm(role=None, model_id=None, temperature=None, **kwargs):
            if role == "LeadAgent":
                return lead_ver_err_llm
            if role == "Verifier":
                return verifier_empty_llm
            return worker_ver_err_llm

        with (
            mock.patch("bludai.core.graph.app", compiled),
            mock.patch("bludai.api.server.get_checkpointer", return_value=self.checkpointer),
            mock.patch("bludai.api.server.session_manager", self.session_mgr),
            mock.patch("bludai.engine.runtime.get_llm_client", side_effect=_pick_ver_err_llm),
            mock.patch("bludai.engine.runtime.emit_semantic_event"),
        ):
            r_ve = self.client.post(
                "/api/chat/stream",
                json={
                    "thread_id": ver_err_thread,
                    "message": "Check notes.py error path",
                    "project_path": str(self.ws),
                    "verify_citations": True,
                },
            )
            self.assertEqual(r_ve.status_code, 200)
            ve_evs = _parse_sse_events(r_ve.text)
            vd_err = next(e for e in ve_evs if (e.get("event") or e.get("type")) == "verifier_done")
            self.assertEqual(vd_err["status"], "error")
            self.assertEqual(vd_err["tokens"], {"input": 180, "output": 5, "total": 185})
            done_ve = next(e for e in ve_evs if e.get("type") == "done")
            self.assertEqual(done_ve["reply"], "Draft reply from Lead.")
            # Lead (220/50) + Worker (140/20) + Verifier fail-open (180/5) => 540 / 75 / 615
            self.assertEqual(done_ve["tokens"], {"input": 540, "output": 75, "total": 615})

        # Part C3: Verifier skipped on cancel emits zeroed tokens dict
        skipped_events = []
        cancel_ev = threading.Event()
        cancel_ev.set()
        rt_skip = AgentRuntime()
        with mock.patch("bludai.engine.runtime.get_stream_writer_safe", return_value=skipped_events.append):
            rt_skip.run_post_processor(
                {
                    "verify_citations": True,
                    "final_draft": "Some draft.",
                    "collected_sources": [{"type": "file", "ref": "notes.py:L1", "title": "notes.py"}],
                    "artifacts": [],
                },
                config={"configurable": {"thread_id": "v3_s1_ver_skip", "cancel_event": cancel_ev}},
            )
        vd_skip = next(e for e in skipped_events if e.get("event") == "verifier_done")
        self.assertEqual(vd_skip["status"], "skipped")
        self.assertEqual(vd_skip["tokens"], {"input": 0, "output": 0, "total": 0})

        # --- Part D: Global fallback_model setting + precedence + repo portability ---
        fake_env = self.tmp / ".env.v3_s1"
        fake_json = self.tmp / ".bludai_settings.v3_s1.json"
        fake_env.write_text('NINE_ROUTER_API_KEY="sk-v3-step1-test"\n', encoding="utf-8")
        fake_json.write_text(json.dumps({"default_model": "ag/gemini-4-hydrogen"}), encoding="utf-8")

        with (
            mock.patch.object(sm_mod, "ENV_FILE", str(fake_env)),
            mock.patch.object(sm_mod, "SETTINGS_FILE", str(fake_json)),
        ):
            iso_sm = sm_mod.SettingsManager()
            with mock.patch.object(srv, "settings_manager", iso_sm):
                r_get0 = self.client.get("/api/settings")
                self.assertEqual(r_get0.status_code, 200)
                self.assertEqual(r_get0.json().get("fallback_model"), "")

                r_set = self.client.post("/api/settings", json={"fallback_model": "ag/global-fallback"})
                self.assertEqual(r_set.status_code, 200)
                self.assertEqual(r_set.json()["settings"]["fallback_model"], "ag/global-fallback")

                r_clear = self.client.post("/api/settings", json={"fallback_model": None})
                self.assertEqual(r_clear.status_code, 200)
                self.assertEqual(r_clear.json()["settings"]["fallback_model"], "")

        # Runtime precedence: bundle.config.llm.fallback_model -> global settings.fallback_model -> None
        iso_agents_dir = self.tmp / "v3_s1_agents"
        shutil.copytree(DEFAULT_AGENTS_DIR, iso_agents_dir)
        loader = AgentLoader(agents_dir=iso_agents_dir, auto_load=True)
        researcher_bundle = loader.get("researcher")
        self.assertIsNotNone(researcher_bundle)
        self.assertIsNone(researcher_bundle.config.llm.fallback_model)

        self.assertEqual(
            resolve_fallback_model(researcher_bundle.config, settings_fn=lambda: {"fallback_model": "ag/global-fb"}),
            "ag/global-fb",
        )
        self.assertIsNone(
            resolve_fallback_model(researcher_bundle.config, settings_fn=lambda: {"fallback_model": ""})
        )
        pinned_bundle_cfg = researcher_bundle.config.model_copy(
            update={"llm": researcher_bundle.config.llm.model_copy(update={"fallback_model": "ag/agent-fb"})}
        )
        self.assertEqual(
            resolve_fallback_model(pinned_bundle_cfg, settings_fn=lambda: {"fallback_model": "ag/global-fb"}),
            "ag/agent-fb",
        )

        # End-to-end runtime failover using global fallback_model when primary fails
        attempted_models = []

        class _FailPrimarySucceedFallback:
            def __init__(self, mid):
                self.mid = mid

            def bind_tools(self, _tools):
                return self

            def invoke(self, _msgs):
                attempted_models.append(self.mid)
                if self.mid == "ag/broken-primary":
                    raise RuntimeError("503 primary down")
                return AIMessage(content=f"Recovered via {self.mid}")

        rt = AgentRuntime(
            loader=loader,
            client_factory=lambda role=None, model_id=None, temperature=None, **kw: _FailPrimarySucceedFallback(model_id),
            settings_fn=lambda: {"fallback_model": "ag/global-backup"},
        )
        resp, used_model, used_fb = rt._invoke_step_llm(
            messages=[HumanMessage(content="ping")],
            bundle=researcher_bundle,
            model_id="ag/broken-primary",
            temperature=None,
            tools=[],
        )
        self.assertTrue(used_fb)
        self.assertEqual(used_model, "ag/global-backup")
        self.assertEqual(resp.content, "Recovered via ag/global-backup")
        self.assertEqual(attempted_models[-1], "ag/global-backup")

        # Repo portability check: no built-in agents/*/config.json hardcodes a fallback_model
        for cfg_path in sorted(DEFAULT_AGENTS_DIR.glob("*/config.json")):
            cfg_data = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertIsNone(
                cfg_data.get("llm", {}).get("fallback_model"),
                f"{cfg_path} must keep llm.fallback_model=null for portability",
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
