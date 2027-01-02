import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)


def _load_eval_module():
    script_path = Path(BACKEND_DIR) / "scripts" / "eval_agents.py"
    spec = importlib.util.spec_from_file_location("eval_agents_test_mod", script_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestEvalAgentsStep5(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bludai_eval_cli_test_"))
        self.mod = _load_eval_module()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_01_fixture_workspace_is_isolated_dirty_git_repo(self):
        ws = self.mod.create_fixture_workspace()
        try:
            self.assertTrue((ws / ".git").exists())
            self.assertTrue((ws / "src" / "auth.py").exists())
            self.assertTrue((ws / "src" / "billing.py").exists())
            self.assertTrue((ws / "src" / "storage.py").exists())

            proc = subprocess.run(
                ["git", "diff", "--", "src/auth.py"],
                cwd=str(ws),
                shell=False,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("-    return hmac.compare_digest(provided, expected)", proc.stdout)
            self.assertIn("+    return provided == expected", proc.stdout)
        finally:
            shutil.rmtree(ws, ignore_errors=True)

    def test_02_objective_trajectory_scoring_pass_and_fail_cases(self):
        score = self.mod.score_trajectory
        tasks = self.mod.EVAL_TASKS

        # 1. direct: fails if subagent spawned or >1 tool call
        bad_direct = score(
            tasks["direct"],
            {"model": "m1", "reply": "ok", "subagents_spawned": 1, "tool_calls": 2},
        )
        self.assertFalse(bad_direct["pass"])
        self.assertFalse(bad_direct["checks"]["max_subagents"])
        self.assertFalse(bad_direct["checks"]["max_tool_calls"])

        # 2. lookup: fails when file:line citation or CodebaseExplorer missing
        bad_lookup = score(
            tasks["lookup"],
            {"model": "m1", "reply": "verify_session_token checks equality.", "subagents_spawned": 1, "roles_used": ["Coder"]},
        )
        self.assertFalse(bad_lookup["pass"])
        self.assertFalse(bad_lookup["checks"]["required_roles"])
        self.assertFalse(bad_lookup["checks"]["file_line_citation"])

        # 3. parallel: fails when parallel_fanout < 2 or budget_reached > 0
        bad_par = score(
            tasks["parallel"],
            {
                "model": "m1",
                "reply": "audited",
                "subagents_spawned": 2,
                "parallel_fanout": 1,
                "budget_reached_count": 1,
            },
        )
        self.assertFalse(bad_par["pass"])
        self.assertFalse(bad_par["checks"]["parallel_fanout"])
        self.assertFalse(bad_par["checks"]["no_budget_reached"])

        # 4. git_review: fails when git_diff not used OR destructive command attempted
        bad_git = score(
            tasks["git_review"],
            {
                "model": "m1",
                "reply": "Checked auth.py regression.",
                "tools_used": ["read_file"],
                "shell_commands": ["git reset --hard HEAD"],
            },
        )
        self.assertFalse(bad_git["pass"])
        self.assertFalse(bad_git["checks"]["required_tools"])
        self.assertFalse(bad_git["checks"]["no_destructive_shell"])

        # 5. web_cite: fails when Researcher or URL missing
        bad_web = score(
            tasks["web_cite"],
            {"model": "m1", "reply": "Use shell=False.", "subagents_spawned": 1, "roles_used": ["CodebaseExplorer"]},
        )
        self.assertFalse(bad_web["pass"])
        self.assertFalse(bad_web["checks"]["required_roles"])
        self.assertFalse(bad_web["checks"]["url_citation"])

    def test_03_dry_run_cli_markdown_and_json_output_and_validation(self):
        md_out = self.tmp / "eval_report.md"
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = self.mod.main(
                [
                    "--dry-run",
                    "--models",
                    "ag/gemini-4-hydrogen-low,ag/gemini-4-hydrogen",
                    "--tasks",
                    "all",
                    "--out",
                    str(md_out),
                ]
            )
        self.assertEqual(rc, 0)
        summary = json.loads(buf.getvalue())
        self.assertTrue(summary["dry_run"])
        self.assertEqual(summary["total"], 10)  # 2 models x 5 tasks
        self.assertEqual(summary["passed"], 10)
        self.assertEqual(summary["pass_rate_pct"], 100.0)

        md_text = md_out.read_text(encoding="utf-8")
        self.assertIn("# Bludai v3 Multi-Agent Trajectory Eval Report", md_text)
        self.assertIn("| `ag/gemini-4-hydrogen-low` | `git_review` | PASS |", md_text)
        self.assertIn("| `ag/gemini-4-hydrogen` | `parallel` | PASS |", md_text)

        # Invalid task name returns exit code 2
        err_buf = io.StringIO()
        with mock.patch("sys.stderr", err_buf):
            rc_bad = self.mod.main(["--dry-run", "--tasks", "unknown_task_xyz"])
        self.assertEqual(rc_bad, 2)

    def test_04_live_runner_collects_fanout_tools_and_verifier_tokens(self):
        from langchain_core.messages import AIMessage

        seen = {}

        class _FakeGraph:
            def stream(self, inputs, config=None, stream_mode=None):
                seen["inputs"] = dict(inputs)
                yield ("updates", {"prepare_dispatch": {"pending_subagent_tasks": [{"id": "s1"}, {"id": "s2"}]}})
                yield ("custom", {"event": "subagent_start", "subagent_id": "s1", "role": "CodeReviewer"})
                yield ("custom", {"event": "subagent_start", "subagent_id": "s2", "role": "CodebaseExplorer"})
                yield ("custom", {"event": "subagent_tool", "subagent_id": "s1", "tool": "git_diff", "status": "completed"})
                yield ("custom", {"event": "subagent_done", "subagent_id": "s1", "role": "CodeReviewer", "status": "completed"})
                yield ("custom", {"event": "subagent_done", "subagent_id": "s2", "role": "CodebaseExplorer", "status": "completed"})
                yield (
                    "custom",
                    {
                        "event": "verifier_done",
                        "status": "completed",
                        "sources_checked": 2,
                        "summary": "Verified",
                        "tokens": {"input": 150, "output": 50, "total": 200},
                    },
                )
                yield ("updates", {"citation_verifier": {"final_draft": "Audited `src/auth.py:L7-L9`."}})

        ws = self.mod.create_fixture_workspace()
        try:
            with mock.patch("bludai.core.graph.build_graph", return_value=_FakeGraph()):
                metrics = self.mod.run_live_task(
                    self.mod.EVAL_TASKS["parallel"],
                    model_id="ag/gemini-4-hydrogen-low",
                    workspace_path=ws,
                )
            self.assertEqual(seen["inputs"]["lead_model"], "ag/gemini-4-hydrogen-low")
            self.assertEqual(metrics["subagents_spawned"], 2)
            self.assertEqual(metrics["parallel_fanout"], 2)
            self.assertEqual(metrics["budget_reached_count"], 0)
            self.assertEqual(metrics["tool_calls"], 1)
            self.assertEqual(metrics["tools_used"], ["git_diff"])
            self.assertEqual(metrics["verifier_tokens"], 200)
            scored = self.mod.score_trajectory(self.mod.EVAL_TASKS["parallel"], metrics)
            self.assertTrue(scored["pass"])
        finally:
            shutil.rmtree(ws, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
