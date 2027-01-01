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


def _git(repo: Path, *args: str) -> None:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    subprocess.run(
        ["git", *args],
        cwd=str(repo),
        shell=False,
        check=True,
        capture_output=True,
        env=env,
    )


class TestGitToolsStep2(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bludai_git_tools_"))
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        _git(self.repo, "init")
        _git(self.repo, "config", "user.email", "tester@bludai.local")
        _git(self.repo, "config", "user.name", "Bludai Tester")
        _git(self.repo, "config", "commit.gpgsign", "false")

        (self.repo / "src").mkdir()
        (self.repo / "src" / "app.py").write_text("line1\nline2\nline3\nline4\nline5\n", encoding="utf-8")
        (self.repo / "README.md").write_text("# Demo Repo\n", encoding="utf-8")
        (self.repo / "blob.bin").write_bytes(b"\x00\x01\x02\x03BINARY_V1\x00\xff")
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-m", "initial commit")

        from bludai.core.workspace_manager import workspace_manager

        self._ws_token = workspace_manager.active_workspace_ctx.set(str(self.repo))

    def tearDown(self):
        from bludai.core.workspace_manager import workspace_manager

        workspace_manager.active_workspace_ctx.reset(self._ws_token)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_01_clean_and_dirty_status(self):
        from bludai.tools.git_tools import git_status

        clean_out = git_status.invoke({"path": "."})
        self.assertIn("## ", clean_out)
        self.assertIn("(working tree clean)", clean_out)

        (self.repo / "src" / "app.py").write_text("line1\nline2_edited\nline3\nline4\nline5\n", encoding="utf-8")
        (self.repo / "untracked.txt").write_text("hello\n", encoding="utf-8")

        dirty_out = git_status.invoke({"path": "."})
        self.assertIn("src/app.py", dirty_out)
        self.assertIn("untracked.txt", dirty_out)

        scoped_out = git_status.invoke({"path": "src"})
        self.assertIn("src/app.py", scoped_out)
        self.assertNotIn("untracked.txt", scoped_out)

    def test_02_unstaged_staged_scoped_and_binary_diff(self):
        from bludai.tools.git_tools import git_diff

        self.assertEqual(git_diff.invoke({}), "No unstaged changes.")
        self.assertEqual(git_diff.invoke({"staged": True}), "No staged changes.")

        # Unstaged edit in src/app.py + staged edit in README.md + binary modification
        (self.repo / "src" / "app.py").write_text("line1\nline2_dirty\nline3\nline4\nline5\n", encoding="utf-8")
        (self.repo / "README.md").write_text("# Demo Repo\nStaged addition.\n", encoding="utf-8")
        _git(self.repo, "add", "README.md")
        (self.repo / "blob.bin").write_bytes(b"\x00\x04\x05\x06BINARY_V2\x00\xfe")

        unstaged = git_diff.invoke({"staged": False, "context_lines": 1})
        self.assertIn("-line2", unstaged)
        self.assertIn("+line2_dirty", unstaged)
        self.assertNotIn("Staged addition.", unstaged)
        # Never dumps binary payload
        self.assertIn("Binary files", unstaged)
        self.assertNotIn("BINARY_V2", unstaged)

        staged = git_diff.invoke({"staged": True})
        self.assertIn("+Staged addition.", staged)
        self.assertNotIn("+line2_dirty", staged)

        scoped = git_diff.invoke({"path": "src/app.py", "staged": False})
        self.assertIn("src/app.py", scoped)
        self.assertNotIn("blob.bin", scoped)

    def test_03_git_log_recent_and_limit_cap(self):
        from bludai.tools.git_tools import git_log_recent

        for idx in range(1, 5):
            (self.repo / "README.md").write_text(f"# Demo Repo v{idx}\n", encoding="utf-8")
            _git(self.repo, "add", "README.md")
            _git(self.repo, "commit", "-m", f"commit #{idx}")

        out = git_log_recent.invoke({"limit": 3})
        lines = [ln for ln in out.splitlines() if ln.strip()]
        self.assertEqual(len(lines), 3)
        self.assertIn("commit #4", lines[0])

        # Path-filtered log excludes commits that did not touch src/app.py
        scoped = git_log_recent.invoke({"limit": 10, "path": "src/app.py"})
        self.assertIn("initial commit", scoped)
        self.assertNotIn("commit #4", scoped)

        # Excessive limit is safely clamped to <= 25 in argv
        from bludai.tools import git_tools as gt_mod

        real_run = subprocess.run
        seen_argv = []

        def _spy_run(cmd, *args, **kwargs):
            seen_argv.append((cmd, kwargs))
            return real_run(cmd, *args, **kwargs)

        with mock.patch.object(gt_mod.subprocess, "run", side_effect=_spy_run):
            git_log_recent.invoke({"limit": 999})
        self.assertTrue(seen_argv)
        self.assertIn("--max-count=25", seen_argv[0][0])

    def test_04_path_traversal_rejection(self):
        from bludai.tools.git_tools import git_diff, git_log_recent, git_status

        outside = self.tmp / "secret.txt"
        outside.write_text("TOP_SECRET", encoding="utf-8")

        for bad_path in ("../secret.txt", str(outside), "src/../../secret.txt", "bad\x00path", "\\\\server\\share"):
            for fn, kwargs in (
                (git_status, {"path": bad_path}),
                (git_diff, {"path": bad_path}),
                (git_log_recent, {"path": bad_path}),
            ):
                res = fn.invoke(kwargs)
                self.assertTrue(
                    res.startswith("Error: Path traversal blocked"),
                    f"Expected traversal block for {fn.name}({bad_path!r}), got: {res!r}",
                )

    def test_05_non_git_directory_returns_clear_error(self):
        from bludai.core.workspace_manager import workspace_manager
        from bludai.tools.git_tools import git_diff, git_log_recent, git_status

        non_git = self.tmp / "plain_dir"
        non_git.mkdir()
        (non_git / "hello.txt").write_text("hi\n", encoding="utf-8")

        tok = workspace_manager.active_workspace_ctx.set(str(non_git))
        try:
            for res in (git_status.invoke({}), git_diff.invoke({}), git_log_recent.invoke({})):
                self.assertIn("not a git repository", res.lower())
        finally:
            workspace_manager.active_workspace_ctx.reset(tok)

    def test_06_output_truncation_cap_with_guidance(self):
        from bludai.tools import git_tools as gt_mod
        from bludai.tools.git_tools import git_diff

        big_content = "\n".join(f"new_line_{i:04d} = 'value_{i:04d}'" for i in range(600))
        (self.repo / "src" / "app.py").write_text(big_content + "\n", encoding="utf-8")

        with mock.patch.object(gt_mod, "MAX_GIT_OUTPUT_CHARS", 800):
            diff_out = git_diff.invoke({})
        self.assertIn("Output truncated at 800 chars", diff_out)
        self.assertIn("narrower 'path'", diff_out)
        self.assertLess(len(diff_out), 1200)

    def test_07_shell_false_and_option_injection_safety(self):
        from bludai.tools import git_tools as gt_mod
        from bludai.tools.git_tools import git_diff, git_status

        pwn_file = self.repo / "pwned.txt"
        real_run = subprocess.run
        recorded = []

        def _spy_run(cmd, *args, **kwargs):
            recorded.append((list(cmd), dict(kwargs)))
            return real_run(cmd, *args, **kwargs)

        with mock.patch.object(gt_mod.subprocess, "run", side_effect=_spy_run):
            git_diff.invoke({"path": "--output=pwned.txt"})
            git_status.invoke({"path": "foo; echo pwned"})

        self.assertEqual(len(recorded), 2)
        for cmd, kwargs in recorded:
            self.assertIs(kwargs.get("shell"), False)
            self.assertIsInstance(cmd, list)
            self.assertIn("--", cmd)
            # Untrusted pathspec strictly appears after "--"
            dash_idx = cmd.index("--")
            self.assertEqual(dash_idx, len(cmd) - 2)
        self.assertFalse(pwn_file.exists())

    def test_08_registry_metadata_and_builtin_bundle_wiring(self):
        from bludai.engine.loader import DEFAULT_AGENTS_DIR, AgentLoader
        from bludai.tools.registry import ALL_TOOLS, TOOL_METADATA, get_tool_privilege, is_execution_tool

        meta_by_id = {m["id"]: m for m in TOOL_METADATA}
        for tid in ("git_status", "git_diff", "git_log_recent"):
            self.assertIn(tid, ALL_TOOLS)
            self.assertIn(tid, meta_by_id)
            self.assertEqual(get_tool_privilege(tid), "read_only")
            self.assertFalse(is_execution_tool(tid))

        loader = AgentLoader(agents_dir=DEFAULT_AGENTS_DIR, auto_load=True)
        reviewer = loader.get("code_reviewer")
        coder = loader.get("coder")
        lead = loader.get("lead_orchestrator")

        self.assertIsNotNone(reviewer)
        self.assertIsNotNone(coder)
        self.assertIsNotNone(lead)

        self.assertIn("git_status", reviewer.config.capabilities.allowed_tools)
        self.assertIn("git_diff", reviewer.config.capabilities.allowed_tools)
        self.assertIn("git_status", coder.config.capabilities.allowed_tools)
        self.assertIn("git_diff", coder.config.capabilities.allowed_tools)
        self.assertNotIn("git_status", lead.config.capabilities.allowed_tools)
        self.assertNotIn("git_diff", lead.config.capabilities.allowed_tools)


if __name__ == "__main__":
    unittest.main(verbosity=2)
