import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from bludai.engine import (
    DEFAULT_AGENTS_DIR,
    AgentLoader,
    AgentValidationError,
    detect_delegation_cycles,
    migrate_legacy_configs,
    render_prompt_template,
    validate_prompt_placeholders,
)
from bludai.schemas import AgentConfig, CapabilitiesConfig, GuardrailsPolicy


def _copy_default_agents(dest: Path) -> Path:
    shutil.copytree(DEFAULT_AGENTS_DIR, dest)
    return dest


class TestEngineLoaderAndGuardrails(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="bludai_engine_s2_"))

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_01_loads_real_default_agents_and_resolves_aliases_and_prompt(self):
        loader = AgentLoader(agents_dir=DEFAULT_AGENTS_DIR, auto_load=True)
        ids = {b.id for b in loader.list_bundles()}
        self.assertEqual(
            ids,
            {
                "lead_orchestrator",
                "researcher",
                "codebase_explorer",
                "coder",
                "code_reviewer",
                "citation_verifier",
            },
        )

        # Every default bundle keeps temperature and reasoning_effort nullable
        for bundle in loader.list_bundles():
            self.assertIsNone(bundle.config.llm.temperature, f"{bundle.id} must default temperature=None")
            self.assertIsNone(bundle.config.llm.reasoning_effort, f"{bundle.id} must default reasoning_effort=None")
            self.assertTrue(bundle.config.is_builtin)

        # Alias & helper lookups
        self.assertEqual(loader.get_lead_orchestrator().id, "lead_orchestrator")
        self.assertEqual(loader.get_post_processor().id, "citation_verifier")
        self.assertEqual(loader.resolve("Supervisor").id, "lead_orchestrator")
        self.assertEqual(loader.resolve("Developer").id, "coder")
        self.assertEqual(loader.resolve("Executor").id, "coder")
        self.assertEqual(loader.resolve("Explorer").id, "codebase_explorer")
        self.assertEqual(loader.resolve("Reviewer").id, "code_reviewer")
        self.assertEqual(loader.resolve("CitationVerifier").id, "citation_verifier")
        self.assertEqual(loader.resolve("Verifier").id, "citation_verifier")

        # Safe single-pass rendering (preserves code spans/fences and does not double-interpolate)
        rendered = render_prompt_template(
            "Workspace: {{workspace_name}}\nLiteral JSON: {\"k\": 1}\nInline: `{{bad_var}}`\n```\n{{also_ignored}}\n```\nNotes: {{context_notes}}",
            {"workspace_name": "Bludai", "context_notes": "Keep {{workspace_name}} literal"},
        )
        self.assertIn("Workspace: Bludai", rendered)
        self.assertIn('Literal JSON: {"k": 1}', rendered)
        self.assertIn("Inline: `{{bad_var}}`", rendered)
        self.assertIn("{{also_ignored}}", rendered)
        self.assertIn("Notes: Keep {{workspace_name}} literal", rendered)

    def test_02_schema_errors_missing_files_and_id_mismatch_fail_fast(self):
        # Missing prompt.md
        bad_dir = self.tmp_dir / "bad_missing"
        (bad_dir / "alpha").mkdir(parents=True)
        (bad_dir / "alpha" / "config.json").write_text(json.dumps({"id": "alpha", "name": "Alpha"}), encoding="utf-8")
        with self.assertRaises(AgentValidationError) as ctx:
            AgentLoader(agents_dir=bad_dir, auto_load=True)
        self.assertTrue(any(i.code == "MISSING_FILE" for i in ctx.exception.issues))

        # Invalid extra field in config.json
        bad_schema_dir = self.tmp_dir / "bad_schema"
        (bad_schema_dir / "beta").mkdir(parents=True)
        (bad_schema_dir / "beta" / "config.json").write_text(
            json.dumps({"id": "beta", "name": "Beta", "unknown_field": 123}),
            encoding="utf-8",
        )
        (bad_schema_dir / "beta" / "prompt.md").write_text("Prompt text", encoding="utf-8")
        with self.assertRaises(AgentValidationError) as ctx2:
            AgentLoader(agents_dir=bad_schema_dir, auto_load=True)
        self.assertTrue(any(i.code == "SCHEMA_ERROR" for i in ctx2.exception.issues))

        # Folder/ID mismatch
        mismatch_dir = self.tmp_dir / "bad_mismatch"
        (mismatch_dir / "folder_a").mkdir(parents=True)
        (mismatch_dir / "folder_a" / "config.json").write_text(
            json.dumps({"id": "folder_b", "name": "Mismatch"}),
            encoding="utf-8",
        )
        (mismatch_dir / "folder_a" / "prompt.md").write_text("Prompt text", encoding="utf-8")
        with self.assertRaises(AgentValidationError) as ctx3:
            AgentLoader(agents_dir=mismatch_dir, auto_load=True)
        self.assertTrue(any(i.code == "ID_MISMATCH" for i in ctx3.exception.issues))

    def test_03_unknown_tools_missing_subagents_and_supervisor_privilege_guard(self):
        ws = _copy_default_agents(self.tmp_dir / "ws_priv")
        loader = AgentLoader(agents_dir=ws, auto_load=True)

        # Unknown tool ID rejected
        _, issues = loader.validate_candidate(
            {
                "id": "custom_bad_tool",
                "name": "BadTool",
                "capabilities": {"allowed_tools": ["nonexistent_tool_xyz"]},
            },
            "You are a helper.",
        )
        self.assertTrue(any(i.code == "UNKNOWN_TOOL" for i in issues))

        # Missing subagent reference rejected
        _, issues2 = loader.validate_candidate(
            {
                "id": "custom_bad_sub",
                "name": "BadSub",
                "execution_mode": "supervisor",
                "capabilities": {"allowed_subagents": ["ghost_worker"]},
            },
            "You are a supervisor.",
        )
        self.assertTrue(any(i.code == "UNKNOWN_SUBAGENT" for i in issues2))

        # Supervisor binding run_terminal_command without allow_direct_execution rejected
        _, issues3 = loader.validate_candidate(
            {
                "id": "sup_exec_denied",
                "name": "SupDenied",
                "execution_mode": "supervisor",
                "guardrails": {"allow_direct_execution": False},
                "capabilities": {"allowed_tools": ["run_terminal_command"]},
            },
            "You are a supervisor.",
        )
        self.assertTrue(any(i.code == "SUPERVISOR_EXECUTION_TOOL" for i in issues3))

        # Same supervisor with allow_direct_execution=True passes
        _, issues4 = loader.validate_candidate(
            {
                "id": "sup_exec_ok",
                "name": "SupAllowed",
                "execution_mode": "supervisor",
                "guardrails": {"allow_direct_execution": True},
                "capabilities": {"allowed_tools": ["run_terminal_command"]},
            },
            "You are a supervisor.",
        )
        self.assertEqual(issues4, [])

        # Post-processor declaring allowed_subagents rejected
        _, issues5 = loader.validate_candidate(
            {
                "id": "post_bad",
                "name": "PostBad",
                "execution_mode": "post_processor",
                "capabilities": {"allowed_subagents": ["researcher"]},
            },
            "Verify output.",
        )
        self.assertTrue(any(i.code == "INVALID_MODE_CAPABILITY" for i in issues5))

    def test_04_self_cycle_and_indirect_cycle_detection(self):
        # Direct self-cycle rejected on candidate validation (SCHEMA_ERROR)
        ws = _copy_default_agents(self.tmp_dir / "ws_cycles")
        loader = AgentLoader(agents_dir=ws, auto_load=True)
        _, self_issues = loader.validate_candidate(
            {
                "id": "self_loop",
                "name": "SelfLoop",
                "execution_mode": "supervisor",
                "capabilities": {"allowed_subagents": ["self_loop"]},
            },
            "Looping agent.",
        )
        self.assertTrue(any(i.code == "SCHEMA_ERROR" for i in self_issues))

        # Indirect 3-node cycle A -> B -> C -> A via DFS
        a = AgentConfig(id="node_a", name="A", execution_mode="supervisor", capabilities=CapabilitiesConfig(allowed_subagents=["node_b"]))
        b = AgentConfig(id="node_b", name="B", execution_mode="supervisor", capabilities=CapabilitiesConfig(allowed_subagents=["node_c"]))
        c = AgentConfig(id="node_c", name="C", execution_mode="supervisor", capabilities=CapabilitiesConfig(allowed_subagents=["node_a"]))
        cycles = detect_delegation_cycles({"node_a": a, "node_b": b, "node_c": c})
        self.assertEqual(len(cycles), 1)
        self.assertEqual(cycles[0], ["node_a", "node_b", "node_c", "node_a"])

        # Saving C to complete A -> B -> C -> A via loader fails with DELEGATION_CYCLE
        loader.save_agent_bundle({"id": "node_c", "name": "C", "execution_mode": "supervisor"}, "Node C prompt.")
        loader.save_agent_bundle(
            {"id": "node_b", "name": "B", "execution_mode": "supervisor", "capabilities": {"allowed_subagents": ["node_c"]}},
            "Node B prompt.",
        )
        loader.save_agent_bundle(
            {"id": "node_a", "name": "A", "execution_mode": "supervisor", "capabilities": {"allowed_subagents": ["node_b"]}},
            "Node A prompt.",
        )
        with self.assertRaises(AgentValidationError) as ctx:
            loader.save_agent_bundle(
                {"id": "node_c", "name": "C", "execution_mode": "supervisor", "capabilities": {"allowed_subagents": ["node_a"]}},
                "Node C prompt.",
            )
        self.assertTrue(any(i.code == "DELEGATION_CYCLE" for i in ctx.exception.issues))

    def test_05_prompt_placeholder_guard_and_code_fence_exemption(self):
        # Unresolved {{bad_var}} outside code blocks fails
        bad_issues = validate_prompt_placeholders("test_agent", "Hello {{workspace_name}} and {{bad_var}}.")
        self.assertEqual(len(bad_issues), 1)
        self.assertEqual(bad_issues[0].code, "INVALID_PLACEHOLDER")
        self.assertIn("bad_var", bad_issues[0].message)

        # {{bad_var}} inside fenced code or inline code passes cleanly
        ok_prompt = "Use {{workspace_name}}.\nExample inline `{{not_a_real_var}}`.\n```jinja\n{{fenced_var}}\n```"
        self.assertEqual(validate_prompt_placeholders("test_agent", ok_prompt), [])

        # Empty prompt rejected
        empty_issues = validate_prompt_placeholders("test_agent", "   \n  ")
        self.assertTrue(any(i.code == "EMPTY_PROMPT" for i in empty_issues))

    def test_06_atomic_save_rollback_delete_guard_and_non_destructive_reset(self):
        ws = _copy_default_agents(self.tmp_dir / "ws_atomic")
        loader = AgentLoader(agents_dir=ws, builtin_seed_dir=DEFAULT_AGENTS_DIR, auto_load=True)

        orig_cfg = (ws / "researcher" / "config.json").read_text(encoding="utf-8")
        orig_prompt = (ws / "researcher" / "prompt.md").read_text(encoding="utf-8")

        # 1. Invalid save leaves original files untouched and leaves no staging dirs
        with self.assertRaises(AgentValidationError):
            loader.save_agent_bundle(
                loader.get("researcher").config,
                "Broken prompt with {{bad_var}}",
            )
        self.assertEqual((ws / "researcher" / "config.json").read_text(encoding="utf-8"), orig_cfg)
        self.assertEqual((ws / "researcher" / "prompt.md").read_text(encoding="utf-8"), orig_prompt)
        leftover_temp = [p.name for p in ws.iterdir() if p.name.startswith(".staging_") or p.name.startswith(".backup_")]
        self.assertEqual(leftover_temp, [])

        # 2. Simulated mid-swap OS error restores backup cleanly
        real_replace = os.replace
        call_count = {"n": 0}

        def _flaky_replace(src, dst):
            call_count["n"] += 1
            if call_count["n"] == 2:
                raise OSError("Simulated disk swap error")
            return real_replace(src, dst)

        with mock.patch("bludai.engine.loader.os.replace", side_effect=_flaky_replace):
            with self.assertRaises(OSError):
                loader.save_agent_bundle(loader.get("researcher").config, "Updated prompt text.")

        self.assertEqual((ws / "researcher" / "config.json").read_text(encoding="utf-8"), orig_cfg)
        self.assertEqual((ws / "researcher" / "prompt.md").read_text(encoding="utf-8"), orig_prompt)

        # 3. Delete guard: built-in protected; referenced custom agent protected until unlinked
        with self.assertRaises(AgentValidationError) as built_ctx:
            loader.delete_agent_bundle("researcher")
        self.assertTrue(any(i.code == "BUILTIN_PROTECTED" for i in built_ctx.exception.issues))

        loader.save_agent_bundle(
            {
                "id": "qa_helper",
                "name": "QAHelper",
                "execution_mode": "worker",
                "is_builtin": False,
                "capabilities": {"allowed_tools": ["read_file"]},
            },
            "You are QAHelper.",
        )
        lead = loader.get("lead_orchestrator")
        lead_with_qa = lead.config.model_copy(
            update={
                "capabilities": lead.config.capabilities.model_copy(
                    update={"allowed_subagents": list(lead.config.capabilities.allowed_subagents) + ["qa_helper"]}
                )
            }
        )
        loader.save_agent_bundle(lead_with_qa, lead.prompt_md)

        with self.assertRaises(AgentValidationError) as dep_ctx:
            loader.delete_agent_bundle("qa_helper")
        self.assertTrue(any(i.code == "SUBAGENT_DEPENDENCY" for i in dep_ctx.exception.issues))

        # 4. Non-destructive reset restores modified built-in while keeping custom qa_helper
        loader.save_agent_bundle(loader.get("researcher").config, "Temporarily modified prompt.")
        self.assertIn("Temporarily modified", loader.get("researcher").prompt_md)
        loader.reset_builtin_agents()
        self.assertEqual(loader.get("researcher").prompt_md, orig_prompt)
        self.assertIsNotNone(loader.get("qa_helper"))
        # After reset, lead_orchestrator no longer references qa_helper so qa_helper can be deleted cleanly
        loader.delete_agent_bundle("qa_helper")
        self.assertIsNone(loader.get("qa_helper"))

    def test_07_legacy_json_migration_is_idempotent_and_skips_deprecated_models(self):
        ws = _copy_default_agents(self.tmp_dir / "ws_migrate")
        legacy_roles = self.tmp_dir / ".bludai_roles.json"
        legacy_agents = self.tmp_dir / ".bludai_agents.json"
        marker = self.tmp_dir / ".migrated.json"

        legacy_roles.write_text(
            json.dumps(
                {
                    "Supervisor": "ag/gemini-4-hydrogen-high",
                    "Researcher": "ag/gemini-3.8-flash",
                    "Verifier": "ag/gemini-4-hydrogen-low",
                }
            ),
            encoding="utf-8",
        )
        legacy_agents.write_text(
            json.dumps(
                [
                    {"id": "coder", "name": "Coder", "model": "ag/claude-sonnet-5-5", "tools": ["read_file"], "enabled": True},
                    {
                        "id": "custom_docs",
                        "name": "DocWriter",
                        "title": "Docs Specialist",
                        "description": "Writes README docs.",
                        "system_prompt": "Write clean docs. Avoid {{legacy_unknown}}.",
                        "model": "ag/gemini-4-hydrogen",
                        "tools": ["read_file", "create_file", "bogus_old_tool"],
                        "enabled": True,
                    },
                ]
            ),
            encoding="utf-8",
        )

        rep1 = migrate_legacy_configs(
            agents_dir=ws,
            legacy_agents_file=legacy_agents,
            legacy_roles_file=legacy_roles,
            marker_file=marker,
        )
        self.assertTrue(rep1.migrated)
        self.assertFalse(rep1.already_migrated)
        self.assertEqual(rep1.updated_models.get("lead_orchestrator"), "ag/gemini-4-hydrogen-high")
        self.assertEqual(rep1.updated_models.get("citation_verifier"), "ag/gemini-4-hydrogen-low")
        self.assertEqual(rep1.updated_models.get("coder"), "ag/claude-sonnet-5-5")
        self.assertNotIn("researcher", rep1.updated_models)
        self.assertEqual(rep1.imported_custom_agents, ["custom_docs"])

        loader = AgentLoader(agents_dir=ws, auto_load=True)
        self.assertEqual(loader.get("lead_orchestrator").config.llm.model, "ag/gemini-4-hydrogen-high")
        self.assertEqual(loader.get("researcher").config.llm.model, "")
        self.assertIn("custom_docs", loader.get("lead_orchestrator").config.capabilities.allowed_subagents)
        custom = loader.get("custom_docs")
        self.assertIsNotNone(custom)
        self.assertFalse(custom.config.is_builtin)
        self.assertIsNone(custom.config.llm.temperature)
        self.assertEqual(custom.config.capabilities.allowed_tools, ["read_file", "create_file"])

        # Second call is a no-op due to marker file
        rep2 = migrate_legacy_configs(
            agents_dir=ws,
            legacy_agents_file=legacy_agents,
            legacy_roles_file=legacy_roles,
            marker_file=marker,
        )
        self.assertTrue(rep2.already_migrated)
        self.assertFalse(rep2.migrated)


if __name__ == "__main__":
    unittest.main(verbosity=2)
