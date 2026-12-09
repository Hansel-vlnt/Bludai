import sys
import unittest
from pathlib import Path

from pydantic import ValidationError

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from bludai.schemas import (
    AgentConfig,
    CapabilitiesConfig,
    ExecutionPlan,
    GuardrailsPolicy,
    LLMConfig,
    PlanningPolicy,
    PlanStepContract,
    SourceRef,
    TaskPayload,
    TaskResult,
)
from bludai.tools.handoff_factory import (
    HandoffTaskInput,
    build_handoff_tool,
    build_handoff_tools_for_agent,
    handoff_tool_name,
    parse_handoff_target,
    parse_handoff_tool_calls,
)
from bludai.tools.registry import (
    ALL_TOOLS,
    TOOL_METADATA,
    TOOL_PRIVILEGE_MAP,
    VALID_TOOL_PRIVILEGES,
    get_tool_privilege,
    is_execution_tool,
    is_known_tool,
)


class TestAgentConfigSchema(unittest.TestCase):
    def test_defaults_keep_temperature_and_reasoning_nullable(self):
        cfg = AgentConfig(id="researcher", name="Researcher")
        self.assertEqual(cfg.execution_mode, "worker")
        self.assertEqual(cfg.llm.provider, "9router")
        self.assertEqual(cfg.llm.model, "")
        self.assertIsNone(cfg.llm.temperature)
        self.assertIsNone(cfg.llm.reasoning_effort)
        self.assertIsNone(cfg.llm.fallback_model)
        self.assertEqual(cfg.planning_policy.require_plan_first, "never")
        self.assertFalse(cfg.guardrails.allow_direct_execution)
        self.assertTrue(cfg.enabled)
        self.assertFalse(cfg.is_builtin)

    def test_empty_optional_llm_strings_normalize_to_none(self):
        llm = LLMConfig(model="  ag/gemini-4-hydrogen  ", temperature=None, reasoning_effort="  ", fallback_model="")
        self.assertEqual(llm.model, "ag/gemini-4-hydrogen")
        self.assertIsNone(llm.temperature)
        self.assertIsNone(llm.reasoning_effort)
        self.assertIsNone(llm.fallback_model)

    def test_reference_supervisor_config_validates_and_dedupes(self):
        raw = {
            "id": "lead_orchestrator",
            "version": "1.0.0",
            "name": "LeadAgent",
            "title": "Lead Orchestrator",
            "description": "Plans multi-step workflows and delegates to specialists.",
            "execution_mode": "supervisor",
            "aliases": ["Supervisor", "Supervisor", "Lead"],
            "enabled": True,
            "is_builtin": True,
            "ui": {"icon": "Cpu", "color": "#00E5FF"},
            "llm": {
                "provider": "9router",
                "model": "",
                "temperature": None,
                "reasoning_effort": "high",
                "fallback_model": "ag/gemini-4-hydrogen-low",
            },
            "planning_policy": {
                "require_plan_first": "adaptive",
                "require_human_approval": False,
                "max_plan_steps": 6,
            },
            "guardrails": {
                "max_steps": 12,
                "max_retries_per_task": 2,
                "timeout_seconds": 120,
                "allow_direct_execution": False,
                "max_delegation_depth": 2,
            },
            "capabilities": {
                "allowed_tools": ["read_artifact", "list_artifacts", "read_artifact"],
                "allowed_subagents": ["researcher", "codebase_explorer", "researcher"],
            },
            "context_policy": {
                "pass_full_history": True,
                "offload_raw_outputs_to_artifacts": True,
                "offload_threshold_chars": 6000,
            },
        }
        cfg = AgentConfig.model_validate(raw)
        self.assertEqual(cfg.aliases, ["Supervisor", "Lead"])
        self.assertEqual(cfg.capabilities.allowed_tools, ["read_artifact", "list_artifacts"])
        self.assertEqual(cfg.capabilities.allowed_subagents, ["researcher", "codebase_explorer"])
        self.assertIsNone(cfg.llm.temperature)
        self.assertEqual(cfg.llm.reasoning_effort, "high")
        self.assertEqual(cfg.planning_policy.require_plan_first, "adaptive")

    def test_invalid_fields_and_self_delegation_rejected(self):
        # Bad IDs (uppercase, spaces, traversal, too long for delegate_to_<id>)
        for bad_id in ("LeadAgent", "bad id", "../escape", "a", "a" * 53):
            with self.assertRaises(ValidationError):
                AgentConfig(id=bad_id, name="Test")

        # Unknown typo field forbidden
        with self.assertRaises(ValidationError):
            LLMConfig(temprature=0.5)  # type: ignore[call-arg]

        # Out-of-range temperature and bad reasoning effort
        with self.assertRaises(ValidationError):
            LLMConfig(temperature=2.5)
        with self.assertRaises(ValidationError):
            LLMConfig(temperature=-0.1)
        with self.assertRaises(ValidationError):
            LLMConfig(reasoning_effort="ultra")  # type: ignore[arg-type]

        # Invalid execution_mode & planning policy
        with self.assertRaises(ValidationError):
            AgentConfig(id="bad_mode", name="Bad", execution_mode="admin")  # type: ignore[arg-type]
        with self.assertRaises(ValidationError):
            PlanningPolicy(require_plan_first="sometimes")  # type: ignore[arg-type]
        with self.assertRaises(ValidationError):
            GuardrailsPolicy(timeout_seconds=1)

        # Direct self-delegation rejected
        with self.assertRaises(ValidationError):
            AgentConfig(
                id="sub_sup",
                name="SubSup",
                execution_mode="supervisor",
                capabilities=CapabilitiesConfig(allowed_subagents=["sub_sup"]),
            )

        # Blank tool name rejected
        with self.assertRaises(ValidationError):
            CapabilitiesConfig(allowed_tools=["   "])


class TestExecutionContracts(unittest.TestCase):
    def test_execution_plan_validation_progress_and_state_dict(self):
        plan = ExecutionPlan(
            goal="Audit auth routes",
            steps=[
                PlanStepContract(id="s1", title="Inspect server.py", status="done", assigned_role="CodebaseExplorer"),
                PlanStepContract(id="s2", title="Verify findings", status="in_progress", assigned_role="CodeReviewer", depends_on=["s1"]),
            ],
        )
        self.assertEqual(plan.progress(), 50)
        state_steps = plan.to_state_steps()
        self.assertEqual(len(state_steps), 2)
        self.assertEqual(state_steps[0], {"id": "s1", "title": "Inspect server.py", "status": "done", "assigned_role": "CodebaseExplorer"})

        # Empty steps rejected
        with self.assertRaises(ValidationError):
            ExecutionPlan(goal="Empty", steps=[])

        # Duplicate step IDs rejected
        with self.assertRaises(ValidationError):
            ExecutionPlan(
                steps=[
                    PlanStepContract(id="s1", title="First"),
                    PlanStepContract(id="s1", title="Dup"),
                ]
            )

        # Self dependency and unknown dependency rejected
        with self.assertRaises(ValidationError):
            ExecutionPlan(steps=[PlanStepContract(id="s1", title="Loop", depends_on=["s1"])])
        with self.assertRaises(ValidationError):
            ExecutionPlan(steps=[PlanStepContract(id="s1", title="Missing", depends_on=["s99"])])

    def test_task_payload_and_result_conversion(self):
        payload = TaskPayload(
            parent_agent_id="lead_orchestrator",
            target_agent_id="researcher",
            objective="  Find LangGraph Send docs  ",
            context_artifacts=["artifact://a.md", "artifact://a.md", "  "],
            max_tool_calls=6,
            delegation_depth=1,
        )
        self.assertTrue(payload.task_id.startswith("task_"))
        self.assertEqual(payload.objective, "Find LangGraph Send docs")
        self.assertEqual(payload.context_artifacts, ["artifact://a.md"])

        with self.assertRaises(ValidationError):
            TaskPayload(parent_agent_id="lead", target_agent_id="researcher", objective="   ")

        result = TaskResult(
            task_id=payload.task_id,
            agent_id="researcher",
            role="Researcher",
            objective=payload.objective,
            status="completed",
            summary="Found docs.",
            sources=[SourceRef(type="url", ref="https://langchain-ai.github.io/langgraph/", title="LangGraph")],
            artifacts=["artifact://notes.md"],
            tool_calls_used=2,
            tokens={"input": 120, "output": 45},
        )
        self.assertEqual(result.tokens["total"], 165)
        report = result.to_subagent_report()
        self.assertEqual(report["subagent_id"], payload.task_id)
        self.assertEqual(report["role"], "Researcher")
        self.assertEqual(report["sources"][0]["ref"], "https://langchain-ai.github.io/langgraph/")
        self.assertEqual(report["tokens"]["total"], 165)


class TestToolPrivilegeRegistry(unittest.TestCase):
    def test_every_tool_has_metadata_and_valid_privilege(self):
        meta_by_id = {m["id"]: m for m in TOOL_METADATA}
        self.assertEqual(set(ALL_TOOLS.keys()), set(meta_by_id.keys()))
        self.assertEqual(set(TOOL_PRIVILEGE_MAP.keys()), set(ALL_TOOLS.keys()))

        for tid, priv in TOOL_PRIVILEGE_MAP.items():
            self.assertIn(priv, VALID_TOOL_PRIVILEGES, f"Invalid privilege on tool '{tid}': {priv}")
            self.assertTrue(is_known_tool(tid))

        self.assertFalse(is_known_tool("does_not_exist"))

    def test_execution_and_privilege_helpers(self):
        for exec_tool in ("run_terminal_command", "create_file", "replace_content"):
            self.assertTrue(is_execution_tool(exec_tool), f"{exec_tool} must be classified as execution")
            self.assertEqual(get_tool_privilege(exec_tool), "execution")

        for ro_tool in ("read_file", "list_dir", "grep_search", "semantic_code_search", "web_search", "web_fetch"):
            self.assertFalse(is_execution_tool(ro_tool))
            self.assertEqual(get_tool_privilege(ro_tool), "read_only")

        for art_tool in ("write_artifact", "read_artifact", "list_artifacts"):
            self.assertFalse(is_execution_tool(art_tool))
            self.assertEqual(get_tool_privilege(art_tool), "artifact")

        self.assertEqual(get_tool_privilege("save_plan"), "planning")
        self.assertFalse(is_execution_tool("save_plan"))
        self.assertEqual(get_tool_privilege("get_current_time"), "system")
        self.assertEqual(get_tool_privilege("index_project_codebase"), "system")
        self.assertIsNone(get_tool_privilege("unknown_tool"))


class TestHandoffFactory(unittest.TestCase):
    def setUp(self):
        self.researcher = AgentConfig(
            id="researcher",
            name="Researcher",
            title="Web Research Specialist",
            description="Finds live web citations.",
            execution_mode="worker",
            capabilities=CapabilitiesConfig(allowed_tools=["web_search", "web_fetch"]),
        )
        self.explorer = AgentConfig(
            id="codebase_explorer",
            name="CodebaseExplorer",
            title="Code Inspector",
            description="Reads workspace files.",
            execution_mode="worker",
            capabilities=CapabilitiesConfig(allowed_tools=["list_dir", "grep_search", "read_file"]),
        )
        self.disabled_agent = AgentConfig(
            id="disabled_helper",
            name="DisabledHelper",
            enabled=False,
        )
        self.lead = AgentConfig(
            id="lead_orchestrator",
            name="LeadAgent",
            execution_mode="supervisor",
            capabilities=CapabilitiesConfig(
                allowed_tools=["read_artifact", "list_artifacts"],
                allowed_subagents=["researcher", "codebase_explorer", "disabled_helper"],
            ),
        )
        self.registry = {
            self.lead.id: self.lead,
            self.researcher.id: self.researcher,
            self.explorer.id: self.explorer,
            self.disabled_agent.id: self.disabled_agent,
        }

    def test_handoff_naming_and_target_parsing(self):
        self.assertEqual(handoff_tool_name("researcher"), "delegate_to_researcher")
        self.assertEqual(parse_handoff_target("delegate_to_codebase_explorer"), "codebase_explorer")
        self.assertIsNone(parse_handoff_target("read_file"))
        self.assertIsNone(parse_handoff_target("delegate_to_"))
        self.assertIsNone(parse_handoff_target("delegate_to_Invalid-ID"))
        with self.assertRaises(ValueError):
            handoff_tool_name("../bad")

    def test_build_handoff_tools_skips_disabled_and_checks_unknown(self):
        single = build_handoff_tool(self.researcher)
        self.assertEqual(single.name, "delegate_to_researcher")
        self.assertIs(single.args_schema, HandoffTaskInput)
        self.assertIn("Researcher", single.description)
        self.assertIn("web_search", single.description)
        self.assertIn("Queued handoff to researcher", single.invoke({"objective": "Check RFC 9700"}))

        tools = build_handoff_tools_for_agent(self.lead, self.registry)
        self.assertEqual([t.name for t in tools], ["delegate_to_researcher", "delegate_to_codebase_explorer"])

        bad_lead = AgentConfig(
            id="bad_lead",
            name="BadLead",
            execution_mode="supervisor",
            capabilities=CapabilitiesConfig(allowed_subagents=["missing_agent"]),
        )
        with self.assertRaises(KeyError):
            build_handoff_tools_for_agent(bad_lead, self.registry, strict=True)
        self.assertEqual(build_handoff_tools_for_agent(bad_lead, self.registry, strict=False), [])

    def test_parse_parallel_handoff_calls_enforces_whitelist_and_cap(self):
        calls = [
            {"id": "tc_read", "name": "read_artifact", "args": {"name": "x.md"}},
            {
                "id": "tc_1",
                "name": "delegate_to_researcher",
                "args": {
                    "objective": "Research OAuth PKCE",
                    "boundaries": "Only RFC 9700",
                    "output_format": "Bullet summary",
                    "max_tool_calls": 5,
                },
            },
            {
                "id": "tc_2",
                "name": "delegate_to_codebase_explorer",
                "args": {
                    "objective": "Inspect server.py",
                    "context_artifacts": ["artifact://plan.md"],
                },
            },
        ]
        dispatches = parse_handoff_tool_calls(
            calls,
            parent_agent_id="lead_orchestrator",
            allowed_subagents=["researcher", "codebase_explorer"],
            delegation_depth=1,
            default_budget=7,
        )
        self.assertEqual(len(dispatches), 2)
        cid1, p1 = dispatches[0]
        cid2, p2 = dispatches[1]
        self.assertEqual(cid1, "tc_1")
        self.assertEqual(p1.target_agent_id, "researcher")
        self.assertEqual(p1.expected_output, "Bullet summary")
        self.assertEqual(p1.max_tool_calls, 5)
        self.assertEqual(cid2, "tc_2")
        self.assertEqual(p2.target_agent_id, "codebase_explorer")
        self.assertEqual(p2.max_tool_calls, 7)
        self.assertEqual(p2.context_artifacts, ["artifact://plan.md"])

        # max_parallel cap slices cleanly
        capped = parse_handoff_tool_calls(
            calls,
            parent_agent_id="lead_orchestrator",
            allowed_subagents=["researcher", "codebase_explorer"],
            max_parallel=1,
        )
        self.assertEqual(len(capped), 1)

        # Unauthorized subagent raises ValueError
        with self.assertRaises(ValueError):
            parse_handoff_tool_calls(
                [{"id": "tc_bad", "name": "delegate_to_coder", "args": {"objective": "Edit code"}}],
                parent_agent_id="lead_orchestrator",
                allowed_subagents=["researcher"],
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
