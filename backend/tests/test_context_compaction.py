import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import List

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage


def _assert_valid_chatml_sequence(tc: unittest.TestCase, messages: List[BaseMessage]) -> None:
    """Verify strict OpenAI/Anthropic/Gemini invariants: leading system, user-first, intact tool pairs."""
    idx = 0
    while idx < len(messages) and isinstance(messages[idx], SystemMessage):
        idx += 1
    non_sys = messages[idx:]
    tc.assertTrue(non_sys, "Expected non-empty non-system messages")
    tc.assertIsInstance(non_sys[0], HumanMessage, "First non-system message must be HumanMessage")

    i = 0
    while i < len(non_sys):
        msg = non_sys[i]
        tc.assertNotIsInstance(msg, SystemMessage, "Unexpected SystemMessage after conversation start")
        tc.assertNotIsInstance(msg, ToolMessage, f"Orphaned ToolMessage at index {i}")
        if isinstance(msg, AIMessage) and getattr(msg, "tool_calls", None):
            expected_ids = {c["id"] for c in msg.tool_calls}
            j = i + 1
            seen_ids = set()
            while j < len(non_sys) and isinstance(non_sys[j], ToolMessage):
                seen_ids.add(non_sys[j].tool_call_id)
                j += 1
            tc.assertTrue(
                expected_ids.issubset(seen_ids),
                f"Broken tool pair at index {i}: expected {expected_ids}, saw {seen_ids}",
            )
            i = j
            continue
        if isinstance(msg, HumanMessage) and i + 1 < len(non_sys):
            tc.assertNotIsInstance(
                non_sys[i + 1],
                HumanMessage,
                f"Consecutive HumanMessages at index {i}..{i + 1} break strict alternation",
            )
        i += 1


class TestContextCompactionStep4(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bludai_compact_s4_"))
        self.ws = self.tmp / "workspace"
        self.ws.mkdir()
        (self.ws / "app.py").write_text("def main():\n    return 'v1'\n", encoding="utf-8")
        (self.ws / "big.txt").write_text(("LOG_ENTRY_DATA " * 250) + "\n", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_01_cache_stable_prompt_prefix_across_dynamic_turns(self):
        from bludai.engine.loader import DEFAULT_AGENTS_DIR, AgentLoader
        from bludai.engine.runtime import AgentRuntime

        loader = AgentLoader(agents_dir=DEFAULT_AGENTS_DIR, auto_load=True)
        rt = AgentRuntime(loader=loader)
        lead = loader.get_lead_orchestrator()
        self.assertIsNotNone(lead)

        p1 = rt._render_system_prompt(
            lead,
            project_path=str(self.ws),
            project_name="workspace",
            project_rules="Always write unit tests.",
            budget=12,
            plan_steps=[{"id": "s1", "title": "Inspect code", "status": "in_progress"}],
            artifacts=["artifact://notes_1.md"],
            prompt_vars={
                "current_datetime": "Monday, January 01, 2027 09:00 AM",
                "semantic_memory": "Earlier auth note A",
                "long_term_facts": "User prefers concise answers",
            },
        )
        p2 = rt._render_system_prompt(
            lead,
            project_path=str(self.ws),
            project_name="workspace",
            project_rules="Always write unit tests.",
            budget=12,
            plan_steps=[
                {"id": "s1", "title": "Inspect code", "status": "done"},
                {"id": "s2", "title": "Fix bug", "status": "in_progress"},
            ],
            artifacts=["artifact://notes_1.md", "artifact://audit_2.md"],
            prompt_vars={
                "current_datetime": "Tuesday, January 02, 2027 05:30 PM",
                "semantic_memory": "Completely different memory B",
                "long_term_facts": "Updated fact set C",
            },
        )

        # Static prefix up through [TURN CONTEXT] must be byte-identical
        marker = "[TURN CONTEXT]"
        self.assertIn(marker, p1)
        self.assertIn(marker, p2)
        prefix1 = p1.split(marker, 1)[0]
        prefix2 = p2.split(marker, 1)[0]
        self.assertEqual(prefix1, prefix2)
        self.assertGreater(len(prefix1), 1000)

        # Directives, roster, rules, and workspace precede dynamic turn sections
        self.assertLess(p1.index("[EFFORT-SCALING & ORCHESTRATION DIRECTIVES]"), p1.index("[TURN CONTEXT]"))
        self.assertLess(p1.index("[ACTIVE SPECIALIST ROSTER]"), p1.index("[TURN CONTEXT]"))
        self.assertLess(p1.index("[WORKSPACE]"), p1.index("[TURN CONTEXT]"))
        self.assertLess(p1.index("[TURN CONTEXT]"), p1.index("[CURRENT PLAN]"))
        self.assertLess(p1.index("[CURRENT PLAN]"), p1.index("[SESSION ARTIFACTS]"))

        # Worker prompt prefix stays byte-identical across different per-assignment budgets
        coder = loader.get("coder")
        w1 = rt._render_system_prompt(
            coder,
            project_path=str(self.ws),
            project_name="workspace",
            project_rules="Keep diffs minimal.",
            budget=5,
            delegation_depth=1,
            effective_max_depth=2,
        )
        w2 = rt._render_system_prompt(
            coder,
            project_path=str(self.ws),
            project_name="workspace",
            project_rules="Keep diffs minimal.",
            budget=10,
            delegation_depth=1,
            effective_max_depth=2,
        )
        b_marker = "- Tool Call Budget:"
        self.assertEqual(w1.split(b_marker, 1)[0], w2.split(b_marker, 1)[0])

    def test_02_compaction_threshold_artifacts_and_tool_pair_integrity(self):
        from bludai.engine.context_manager import compact_messages_if_needed

        sys_msg = SystemMessage(content="STATIC SYSTEM PROMPT")

        # 1. Below threshold -> no-op (exact sequence preserved)
        short_msgs = [
            sys_msg,
            HumanMessage(content="Hello"),
            AIMessage(content="Hi there!"),
        ]
        res_short = compact_messages_if_needed(short_msgs, max_chars=4000, keep_recent=4)
        self.assertEqual(res_short, short_msgs)

        # 2. Above threshold in a worker tool loop with multi-tool calls -> preserves atomic pairs & artifact:// URIs
        long_msgs: List[BaseMessage] = [
            sys_msg,
            HumanMessage(content="## Objective\nAudit auth.py and save report."),
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "tc_1", "name": "read_file", "args": {"filepath": "auth.py"}},
                    {"id": "tc_2", "name": "write_artifact", "args": {"filename": "audit_1.md"}},
                ],
            ),
            ToolMessage(content="[File: auth.py | Lines 1-50 of 50]\n" + ("X" * 1600), name="read_file", tool_call_id="tc_1"),
            ToolMessage(content="Saved to artifact://audit_1.md (1,600 bytes)", name="write_artifact", tool_call_id="tc_2"),
            AIMessage(
                content="",
                tool_calls=[{"id": "tc_3", "name": "read_file", "args": {"filepath": "routes.py"}}],
            ),
            ToolMessage(
                content="[Offloaded large read_file to `artifact://offload_routes_99.md`]\n" + ("Y" * 1600),
                name="read_file",
                tool_call_id="tc_3",
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "tc_4", "name": "grep_search", "args": {"pattern": "token"}},
                    {"id": "tc_5", "name": "read_file", "args": {"filepath": "middleware.py"}},
                ],
            ),
            ToolMessage(content="middleware.py:12: verify_token()", name="grep_search", tool_call_id="tc_4"),
            ToolMessage(content="[File: middleware.py | Lines 1-20 of 20]\ndef verify_token(): pass", name="read_file", tool_call_id="tc_5"),
        ]

        # keep_recent=2 lands INSIDE the final 3-message atomic block (AI + 2 ToolMessages):
        # compaction MUST keep the full 3-message block intact!
        compacted = compact_messages_if_needed(long_msgs, max_chars=2000, keep_recent=2)
        self.assertIs(compacted[0], sys_msg)
        self.assertLess(len(compacted), len(long_msgs))
        _assert_valid_chatml_sequence(self, compacted)

        digest = compacted[1].content
        self.assertIn("Audit auth.py", digest)
        self.assertIn("artifact://audit_1.md", digest)
        self.assertIn("artifact://offload_routes_99.md", digest)
        self.assertIn("auth.py", digest)
        self.assertIn("routes.py", digest)

        # Last 3 verbatim messages (AIMessage(tc_4, tc_5) + both ToolMessages) intact
        self.assertEqual(compacted[-3:], long_msgs[-3:])

        # 3. Multi-turn chat where recent tail starts with HumanMessage -> inserts bridge AIMessage for alternation
        chat_msgs: List[BaseMessage] = [
            sys_msg,
            HumanMessage(content="Turn 1: " + ("A" * 1400)),
            AIMessage(content="Reply 1 mentioning artifact://turn1_notes.md " + ("B" * 1400)),
            HumanMessage(content="Turn 2: latest question"),
            AIMessage(content="Reply 2: latest answer"),
        ]
        compacted_chat = compact_messages_if_needed(chat_msgs, max_chars=1500, keep_recent=2)
        _assert_valid_chatml_sequence(self, compacted_chat)
        self.assertIn("artifact://turn1_notes.md", compacted_chat[1].content)
        self.assertEqual(compacted_chat[-2:], chat_msgs[-2:])

        # 4. Custom summarizer callback still preserves missing artifact:// URIs, and fails open on exception
        compacted_custom = compact_messages_if_needed(
            long_msgs,
            max_chars=2000,
            keep_recent=2,
            summarizer=lambda _older: "Custom short recap without URIs.",
        )
        self.assertIn("Custom short recap without URIs.", compacted_custom[1].content)
        self.assertIn("artifact://audit_1.md", compacted_custom[1].content)
        self.assertIn("artifact://offload_routes_99.md", compacted_custom[1].content)

        compacted_failopen = compact_messages_if_needed(
            long_msgs,
            max_chars=2000,
            keep_recent=2,
            summarizer=lambda _older: (_ for _ in ()).throw(RuntimeError("summarizer offline")),
        )
        self.assertIn("artifact://audit_1.md", compacted_failopen[1].content)
        _assert_valid_chatml_sequence(self, compacted_failopen)

    def test_03_task_result_backcompat_and_runtime_compaction_files_touched(self):
        from bludai.engine.loader import DEFAULT_AGENTS_DIR, AgentLoader
        from bludai.engine.runtime import AgentRuntime
        from bludai.schemas.contracts import TaskPayload, TaskResult

        # 1. TaskResult remains backward-compatible when optional fields are omitted
        legacy_res = TaskResult(
            task_id="t_legacy",
            agent_id="coder",
            role="Coder",
            summary="Done.",
        )
        self.assertEqual(legacy_res.files_touched, [])
        self.assertEqual(legacy_res.unresolved_issues, [])
        legacy_rep = legacy_res.to_subagent_report()
        self.assertNotIn("files_touched", legacy_rep)
        self.assertNotIn("unresolved_issues", legacy_rep)

        # Populated fields dedupe cleanly and appear in to_subagent_report()
        rich_res = TaskResult(
            task_id="t_rich",
            agent_id="coder",
            role="Coder",
            summary="Edited app.py.",
            files_touched=["app.py", "app.py", "new_mod.py"],
            unresolved_issues=["lint warning on line 4"],
        )
        self.assertEqual(rich_res.files_touched, ["app.py", "new_mod.py"])
        rich_rep = rich_res.to_subagent_report()
        self.assertEqual(rich_rep["files_touched"], ["app.py", "new_mod.py"])
        self.assertEqual(rich_rep["unresolved_issues"], ["lint warning on line 4"])

        # 2. End-to-end runtime worker loop triggers compaction + deterministically records files_touched & issues
        iso_dir = self.tmp / "s4_agents"
        shutil.copytree(DEFAULT_AGENTS_DIR, iso_dir)
        loader = AgentLoader(agents_dir=iso_dir, auto_load=True)
        coder_bundle = loader.get("coder")
        loader.save_agent_bundle(
            coder_bundle.config.model_copy(
                update={
                    "context_policy": coder_bundle.config.context_policy.model_copy(
                        update={
                            "compaction_threshold_chars": 2000,
                            "compaction_keep_recent": 2,
                            "offload_raw_outputs_to_artifacts": False,
                        }
                    )
                }
            ),
            coder_bundle.prompt_md,
        )

        seen_invocations: List[List[BaseMessage]] = []
        scripted = [
            AIMessage(content="", tool_calls=[{"id": "c1", "name": "read_file", "args": {"filepath": "big.txt"}}]),
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "c2", "name": "create_file", "args": {"filepath": "new_mod.py", "content": "x = 1\n"}},
                    {
                        "id": "c3",
                        "name": "replace_content",
                        "args": {"filepath": "app.py", "old_content": "return 'v1'", "new_content": "return 'v2'"},
                    },
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[{"id": "c4", "name": "read_file", "args": {"filepath": "does_not_exist.py"}}],
            ),
            AIMessage(content="Updated app.py and created new_mod.py."),
        ]

        class _RecordingLLM:
            def bind_tools(self, _tools):
                return self

            def invoke(self, msgs):
                seen_invocations.append(list(msgs))
                return scripted.pop(0)

        rt = AgentRuntime(loader=loader, client_factory=lambda **_kw: _RecordingLLM())
        payload = TaskPayload(
            task_id="sub_s4_coder",
            parent_agent_id="lead_orchestrator",
            target_agent_id="coder",
            objective="Read big.txt, create new_mod.py, update app.py.",
            max_tool_calls=6,
            delegation_depth=1,
        )
        outcome = rt.execute_task(
            payload,
            project_path=str(self.ws),
            project_name="workspace",
            thread_id="s4_compact_thread",
        )

        self.assertEqual(outcome.task_result.status, "completed")
        self.assertEqual(outcome.task_result.files_touched, ["new_mod.py", "app.py"])
        self.assertTrue(any("does_not_exist.py" in iss or "read_file" in iss for iss in outcome.task_result.unresolved_issues))

        # Verify compaction fired after big.txt (>2000 chars) and every invocation obeyed ChatML ordering
        self.assertEqual(len(seen_invocations), 4)
        for inv_msgs in seen_invocations:
            _assert_valid_chatml_sequence(self, inv_msgs)
        self.assertTrue(
            any(
                isinstance(m, HumanMessage) and "[Compacted Earlier Conversation Context" in str(m.content)
                for inv in seen_invocations[1:]
                for m in inv
            ),
            "Expected rolling compaction to trigger on worker loop exceeding 2000 chars",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
