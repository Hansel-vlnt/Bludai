import asyncio
import os
import shutil
import sys
import tempfile
import threading
import unittest
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command
from pydantic import ValidationError


@dataclass
class _StubMCPTool:
    name: str
    description: str
    inputSchema: Dict[str, Any]


@dataclass
class _StubTextContent:
    text: str


@dataclass
class _StubCallResult:
    content: List[Any]
    isError: bool = False


class _StubMCPSession:
    def __init__(self, tools: List[_StubMCPTool], handler=None):
        self._tools = tools
        self._handler = handler
        self.calls: List[tuple] = []

    async def list_tools(self):
        return type("ListToolsResult", (), {"tools": self._tools})()

    async def call_tool(self, name: str, arguments: Dict[str, Any] | None = None):
        self.calls.append((name, dict(arguments or {})))
        if self._handler:
            res = self._handler(name, dict(arguments or {}))
            if asyncio.iscoroutine(res):
                return await res
            return res
        return _StubCallResult(content=[_StubTextContent(text=f"ok:{name}:{arguments}")])


class _ScriptedLLM:
    def __init__(self, responses):
        self._responses = list(responses)
        self.bound_tool_names: List[List[str]] = []

    def bind_tools(self, tools):
        self.bound_tool_names.append([getattr(t, "name", str(t)) for t in (tools or [])])
        return self

    def invoke(self, _messages):
        if not self._responses:
            return AIMessage(content="done")
        return self._responses.pop(0)


class TestMCPClientStep3(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bludai_mcp_s3_"))
        self.ws = self.tmp / "workspace"
        self.ws.mkdir()
        (self.ws / "notes.txt").write_text("hello mcp\n", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_01_schema_validation_url_ssrf_and_existing_bundles(self):
        from bludai.engine.loader import DEFAULT_AGENTS_DIR, AgentLoader
        from bludai.schemas.agent_config import (
            AgentConfig,
            CapabilitiesConfig,
            MCPServerConfig,
            validate_mcp_http_url,
        )

        # Valid stdio & http configs matching exact Shared Contract #5 keys
        stdio_srv = MCPServerConfig(
            name="github",
            transport="stdio",
            command="npx",
            args=["-y", "@modelcontextprotocol/server-github"],
            env_vars=["GITHUB_TOKEN", "GITHUB_TOKEN"],
            enabled=True,
            allowed_tools=["search_issues"],
            require_approval=True,
        )
        dumped = stdio_srv.model_dump(mode="json")
        self.assertEqual(
            set(dumped.keys()),
            {
                "name",
                "transport",
                "command",
                "args",
                "url",
                "env_vars",
                "enabled",
                "allowed_tools",
                "require_approval",
            },
        )
        self.assertEqual(stdio_srv.env_vars, ["GITHUB_TOKEN"])

        # Explicit loopback allowed for local MCP HTTP servers
        for ok_url in (
            "http://127.0.0.1:8080/mcp",
            "http://localhost:3000/mcp",
            "http://[::1]:8080/mcp",
            "https://mcp.example.com/v1/mcp",
        ):
            http_srv = MCPServerConfig(name="local_docs", transport="http", url=ok_url)
            self.assertEqual(http_srv.url, ok_url)

        # extra="forbid" rejects unknown keys
        with self.assertRaises(ValidationError):
            MCPServerConfig(name="bad_extra", transport="stdio", command="echo", secret="nope")

        # Rejects bad server names, double underscores, inline secrets in env_vars, mismatched transport fields
        for bad_kwargs in (
            {"name": "BadName", "transport": "stdio", "command": "echo"},
            {"name": "bad__name", "transport": "stdio", "command": "echo"},
            {"name": "a", "transport": "stdio", "command": "echo"},
            {"name": "gh", "transport": "stdio", "command": "echo", "env_vars": ["GITHUB_TOKEN=ghp_secret"]},
            {"name": "gh", "transport": "stdio", "command": "echo", "env_vars": ["sk-inline-secret"]},
            {"name": "gh", "transport": "stdio", "command": None},
            {"name": "gh", "transport": "stdio", "command": "echo", "url": "http://127.0.0.1:9000"},
            {"name": "gh", "transport": "http", "url": None},
            {"name": "gh", "transport": "http", "url": "http://127.0.0.1:9000", "command": "echo"},
            {"name": "gh", "transport": "http", "url": "http://127.0.0.1:9000", "args": ["--foo"]},
        ):
            with self.assertRaises(ValidationError, msg=f"Expected rejection for {bad_kwargs}"):
                MCPServerConfig(**bad_kwargs)

        # Rejects cloud metadata, link-local, unspecified, multicast, non-http schemes
        for bad_url in (
            "http://169.254.169.254/latest/meta-data/",
            "http://169.254.10.20/mcp",
            "http://[fe80::1]:8080/mcp",
            "http://[::ffff:169.254.169.254]/mcp",
            "http://metadata.google.internal/computeMetadata/v1/",
            "http://0.0.0.0:8080/mcp",
            "http://224.0.0.1:8080/mcp",
            "file:///etc/passwd",
        ):
            with self.assertRaises(ValidationError, msg=f"Expected URL rejection for {bad_url}"):
                MCPServerConfig(name="ssrf_srv", transport="http", url=bad_url)

        # DNS rebinding: external hostname resolving to metadata or loopback is blocked when resolve_dns=True
        with mock.patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("169.254.169.254", 80))]):
            with self.assertRaises(ValueError):
                validate_mcp_http_url("http://rebind.example/mcp", resolve_dns=True)
        with mock.patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("127.0.0.1", 80))]):
            with self.assertRaises(ValueError):
                validate_mcp_http_url("http://rebind.example/mcp", resolve_dns=True)
        with mock.patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("127.0.0.1", 8080))]):
            self.assertEqual(
                validate_mcp_http_url("http://localhost:8080/mcp", resolve_dns=True),
                "http://localhost:8080/mcp",
            )

        # Duplicate MCP server names rejected on CapabilitiesConfig
        with self.assertRaises(ValidationError):
            CapabilitiesConfig(
                mcp_servers=[
                    MCPServerConfig(name="docs", transport="stdio", command="echo"),
                    MCPServerConfig(name="docs", transport="http", url="http://127.0.0.1:8080/mcp"),
                ]
            )

        # All existing built-in agents load cleanly with default mcp_servers=[]
        loader = AgentLoader(agents_dir=DEFAULT_AGENTS_DIR, auto_load=True)
        for bundle in loader.list_bundles():
            self.assertIsInstance(bundle.config, AgentConfig)
            self.assertEqual(bundle.config.capabilities.mcp_servers, [])

    def test_02_namespacing_filtering_graceful_degradation_and_cleanup_on_cancel(self):
        from bludai.engine import mcp_client as mc
        from bludai.schemas.agent_config import MCPServerConfig

        # 1. Missing optional `mcp` SDK degrades gracefully with status="unavailable"
        srv_enabled = MCPServerConfig(name="docs", transport="stdio", command="fake-mcp", enabled=True)
        srv_disabled = MCPServerConfig(name="off_srv", transport="http", url="http://127.0.0.1:9001/mcp", enabled=False)

        with mock.patch.object(mc, "is_mcp_available", return_value=False):
            with mc.open_mcp_session([srv_enabled, srv_disabled]) as sess:
                self.assertEqual(sess.tools, [])
                by_name = {s.name: s for s in sess.statuses}
                self.assertEqual(by_name["docs"].status, "unavailable")
                self.assertEqual(by_name["docs"].tool_count, 0)
                self.assertEqual(by_name["off_srv"].status, "disabled")

        # 2. Namespacing (<=64 chars), allowlist, partial-failure resilience, secret redaction, and close cleanup
        closed_servers: List[str] = []
        long_raw_name = "very_long_tool_name_" + ("x" * 60)
        self.assertLessEqual(len(mc.make_mcp_tool_name("docs", long_raw_name)), 64)
        self.assertEqual(mc.make_mcp_tool_name("docs", "search.pages"), "mcp__docs__search_pages")

        stub_good = _StubMCPSession(
            tools=[
                _StubMCPTool(
                    name="fetch",
                    description="Fetch doc snippet",
                    inputSchema={
                        "type": "object",
                        "properties": {"query": {"type": "string", "description": "Query term"}},
                        "required": ["query"],
                    },
                ),
                _StubMCPTool(name="ignored_tool", description="Should be filtered out", inputSchema={"type": "object"}),
            ],
            handler=lambda n, a: _StubCallResult(content=[_StubTextContent(text=f"fetched:{a.get('query')}")]),
        )

        async def _connector(server: MCPServerConfig, stack, _timeout: float):
            if server.name == "broken":
                raise RuntimeError("Auth failed with token=SUPER_SECRET_MCP_999")
            stack.push_async_callback(_mark_closed, server.name)
            return stub_good

        async def _mark_closed(name: str):
            closed_servers.append(name)

        srv_broken = MCPServerConfig(
            name="broken",
            transport="stdio",
            command="broken-bin",
            env_vars=["MY_MCP_SECRET"],
            enabled=True,
        )
        srv_good = MCPServerConfig(
            name="docs",
            transport="stdio",
            command="docs-bin",
            allowed_tools=["fetch"],
            require_approval=False,
            enabled=True,
        )

        with mock.patch.dict(os.environ, {"MY_MCP_SECRET": "SUPER_SECRET_MCP_999"}):
            with mc.open_mcp_session([srv_broken, srv_good], connector=_connector) as sess:
                by_name = {s.name: s for s in sess.statuses}
                self.assertEqual(by_name["broken"].status, "error")
                self.assertNotIn("SUPER_SECRET_MCP_999", by_name["broken"].message)
                self.assertIn("[REDACTED]", by_name["broken"].message)

                self.assertEqual(by_name["docs"].status, "ok")
                self.assertEqual(by_name["docs"].tool_count, 1)
                self.assertEqual([t.name for t in sess.tools], ["mcp__docs__fetch"])

                res = sess.tools[0].invoke({"query": "langgraph"})
                self.assertEqual(res, "fetched:langgraph")

        # Cleanup callback ran when session closed
        self.assertEqual(closed_servers, ["docs"])

        # 3. Cancellation mid-call aborts cleanly and tears down the session
        closed_on_cancel: List[str] = []
        cancel_ev = threading.Event()

        async def _slow_handler(_name, _args):
            await asyncio.sleep(5.0)
            return _StubCallResult(content=[_StubTextContent(text="never")])

        stub_slow = _StubMCPSession(
            tools=[_StubMCPTool(name="slow_op", description="Slow call", inputSchema={"type": "object"})],
            handler=_slow_handler,
        )

        async def _slow_connector(server, stack, _timeout):
            async def _on_close():
                closed_on_cancel.append(server.name)

            stack.push_async_callback(_on_close)
            return stub_slow

        srv_slow = MCPServerConfig(name="slow", transport="stdio", command="slow-bin", require_approval=False)
        timer = threading.Timer(0.15, cancel_ev.set)
        timer.start()
        try:
            with mc.open_mcp_session(
                [srv_slow],
                cancel_event=cancel_ev,
                call_timeout=5.0,
                connector=_slow_connector,
            ) as sess:
                out = sess.tools[0].invoke({})
                self.assertIn("cancelled", out.lower())
        finally:
            timer.cancel()

        self.assertEqual(closed_on_cancel, ["slow"])

    def test_03_runtime_offloading_and_approval_gating_interrupt_resume(self):
        from bludai.core.graph import build_graph
        from bludai.core.run_manager import approval_manager
        from bludai.engine import mcp_client as mc
        from bludai.engine.loader import DEFAULT_AGENTS_DIR, AgentLoader
        from bludai.engine.runtime import AgentRuntime
        from bludai.schemas.agent_config import MCPServerConfig
        from bludai.schemas.contracts import TaskPayload
        from bludai.tools.artifact_tools import get_thread_artifacts_dir

        iso_dir = self.tmp / "mcp_agents"
        shutil.copytree(DEFAULT_AGENTS_DIR, iso_dir)
        loader = AgentLoader(agents_dir=iso_dir, auto_load=True)

        # Attach an approval-gated MCP server to researcher
        res_bundle = loader.get("researcher")
        mcp_srv = MCPServerConfig(
            name="ext_docs",
            transport="stdio",
            command="fake-docs",
            require_approval=True,
            enabled=True,
        )
        loader.save_agent_bundle(
            res_bundle.config.model_copy(
                update={
                    "capabilities": res_bundle.config.capabilities.model_copy(update={"mcp_servers": [mcp_srv]}),
                    "context_policy": res_bundle.config.context_policy.model_copy(
                        update={"offload_threshold_chars": 500, "offload_raw_outputs_to_artifacts": True}
                    ),
                }
            ),
            res_bundle.prompt_md,
        )

        huge_payload = "DOC_LINE_" + ("A" * 1200)
        stub_session = _StubMCPSession(
            tools=[
                _StubMCPTool(
                    name="query_docs",
                    description="Search external docs",
                    inputSchema={"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]},
                )
            ],
            handler=lambda _n, _a: _StubCallResult(content=[_StubTextContent(text=huge_payload)]),
        )
        closed_count = 0

        async def _stub_connector(_server, stack, _timeout):
            async def _on_close():
                nonlocal closed_count
                closed_count += 1

            stack.push_async_callback(_on_close)
            return stub_session

        def _patched_open(servers, **kwargs):
            return mc.MCPToolSession(servers, connector=_stub_connector, **kwargs)

        # Full LangGraph interrupt + resume flow for approval-gated MCP tool call on worker
        cp = MemorySaver()
        compiled = build_graph(checkpointer=cp, loader=loader)
        thread_id = "mcp_approval_thread"
        approval_manager.clear_approvals(thread_id)

        lead_llm = _ScriptedLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_del_res",
                            "name": "delegate_to_researcher",
                            "args": {"objective": "Query external docs", "max_tool_calls": 4},
                        }
                    ],
                ),
                AIMessage(content="External docs query succeeded."),
            ]
        )
        worker_llm = _ScriptedLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[{"id": "call_mcp_1", "name": "mcp__ext_docs__query_docs", "args": {"q": "mcp"}}],
                ),
                AIMessage(
                    content="",
                    tool_calls=[{"id": "call_mcp_2", "name": "mcp__ext_docs__query_docs", "args": {"q": "second"}}],
                ),
                AIMessage(content="Both MCP calls completed and offloaded."),
            ]
        )

        def _pick_llm(role=None, **_kw):
            return lead_llm if role == "LeadAgent" else worker_llm

        cfg = {"configurable": {"thread_id": thread_id}}
        with (
            mock.patch("bludai.engine.runtime.open_mcp_session", side_effect=_patched_open),
            mock.patch("bludai.engine.runtime.get_llm_client", side_effect=_pick_llm),
            mock.patch("bludai.engine.runtime.emit_semantic_event"),
        ):
            # Step 1: Pauses for approval on first MCP tool call
            events_1 = list(
                compiled.stream(
                    {
                        "messages": [HumanMessage(content="Fetch MCP docs")],
                        "project_path": str(self.ws),
                        "project_name": "workspace",
                        "project_rules": "",
                        "verify_citations": False,
                    },
                    config=cfg,
                    stream_mode="updates",
                )
            )
            int_step = next((ev for ev in events_1 if "__interrupt__" in ev), None)
            self.assertIsNotNone(int_step, f"Expected MCP approval interrupt, got: {events_1}")
            int_payload = int_step["__interrupt__"][0].value
            self.assertEqual(int_payload["type"], "mcp_approval")
            self.assertEqual(int_payload["scope"], "mcp:ext_docs")
            self.assertEqual(int_payload["tool"], "mcp__ext_docs__query_docs")
            self.assertEqual(len(stub_session.calls), 0)  # Not executed before approval!

            # Step 2: Approve with always_allow=True -> executes call 1 AND call 2 without re-interrupting
            events_2 = list(
                compiled.stream(
                    Command(resume={"approved": True, "always_allow": True, "action": "always_allow"}),
                    config=cfg,
                    stream_mode="updates",
                )
            )
            self.assertFalse(any("__interrupt__" in ev for ev in events_2))
            self.assertEqual(len(stub_session.calls), 2)
            self.assertTrue(approval_manager.is_allowed(thread_id, "mcp:ext_docs"))

            # Oversized MCP output was offloaded to thread artifact scratchpad
            state_after = cp.get(cfg)["channel_values"]
            artifacts = state_after.get("artifacts") or []
            offloaded = [a for a in artifacts if a.startswith("artifact://")]
            self.assertTrue(offloaded)
            art_dir = get_thread_artifacts_dir(thread_id)
            art_file = art_dir / offloaded[0][len("artifact://") :]
            self.assertTrue(art_file.exists())
            self.assertIn("DOC_LINE_", art_file.read_text(encoding="utf-8"))
            shutil.rmtree(art_dir, ignore_errors=True)

        # Every opened MCP session was cleanly closed (on interrupt + on completion)
        self.assertGreaterEqual(closed_count, 2)
        approval_manager.clear_approvals(thread_id)

        # Direct AgentRuntime test: deny path blocks call cleanly
        deny_tid = "mcp_deny_thread"
        approval_manager.clear_approvals(deny_tid)
        rt = AgentRuntime(loader=loader, client_factory=lambda **_kw: _ScriptedLLM([]))
        self.assertIsNotNone(rt)
        with mock.patch("bludai.engine.mcp_client.interrupt", return_value={"approved": False, "action": "reject"}):
            with _patched_open([mcp_srv], thread_id=deny_tid) as s_deny:
                deny_out = s_deny.tools[0].invoke({"q": "blocked"})
                self.assertIn("Permission Denied", deny_out)
                self.assertEqual(len(stub_session.calls), 2)  # Unchanged

    def test_04_api_mcp_status_endpoint_contract_and_no_secret_leak(self):
        from bludai.api import agents_router as ar_mod
        from bludai.api.server import app as fastapi_app
        from bludai.engine import mcp_client as mc
        from bludai.engine.loader import DEFAULT_AGENTS_DIR, AgentLoader
        from bludai.schemas.agent_config import MCPServerConfig

        iso_dir = self.tmp / "api_mcp_agents"
        shutil.copytree(DEFAULT_AGENTS_DIR, iso_dir)
        iso_loader = AgentLoader(agents_dir=iso_dir, auto_load=True)

        client = TestClient(fastapi_app)
        expected_server_keys = {
            "name",
            "transport",
            "enabled",
            "status",
            "tool_count",
            "env_vars",
            "require_approval",
            "message",
        }

        with (
            mock.patch.object(ar_mod, "get_agent_loader", return_value=iso_loader),
            mock.patch.object(ar_mod, "recompile_graph"),
        ):
            # 404 on unknown agent
            self.assertEqual(client.get("/api/agents/nonexistent_agent/mcp-status").status_code, 404)

            # Save MCP servers onto researcher via PUT /api/agents/{id}
            r_put = client.put(
                "/api/agents/researcher",
                json={
                    "capabilities": {
                        "mcp_servers": [
                            {
                                "name": "docs_ok",
                                "transport": "stdio",
                                "command": "docs-mcp",
                                "args": ["--readonly"],
                                "env_vars": ["DOCS_API_SECRET"],
                                "enabled": True,
                                "allowed_tools": [],
                                "require_approval": True,
                            },
                            {
                                "name": "local_http_off",
                                "transport": "http",
                                "url": "http://127.0.0.1:8787/mcp",
                                "enabled": False,
                                "require_approval": False,
                            },
                        ]
                    }
                },
            )
            self.assertEqual(r_put.status_code, 200)
            self.assertEqual(len(r_put.json()["data"]["capabilities"]["mcp_servers"]), 2)

            # 1. When mcp package is unavailable
            with (
                mock.patch.dict(os.environ, {"DOCS_API_SECRET": "TOP_SECRET_VALUE_XYZ"}),
                mock.patch.object(mc, "is_mcp_available", return_value=False),
            ):
                r_unavail = client.get("/api/agents/researcher/mcp-status")
            self.assertEqual(r_unavail.status_code, 200)
            body_u = r_unavail.json()
            self.assertEqual(body_u["agent_id"], "researcher")
            self.assertIs(body_u["mcp_available"], False)
            self.assertEqual(len(body_u["servers"]), 2)
            for s in body_u["servers"]:
                self.assertEqual(set(s.keys()), expected_server_keys)
            by_name_u = {s["name"]: s for s in body_u["servers"]}
            self.assertEqual(by_name_u["docs_ok"]["status"], "unavailable")
            self.assertEqual(by_name_u["docs_ok"]["env_vars"], ["DOCS_API_SECRET"])
            self.assertEqual(by_name_u["local_http_off"]["status"], "disabled")
            self.assertNotIn("TOP_SECRET_VALUE_XYZ", r_unavail.text)

            # 2. When connected via stub connector
            stub_sess = _StubMCPSession(
                tools=[
                    _StubMCPTool(name="t1", description="Tool 1", inputSchema={"type": "object"}),
                    _StubMCPTool(name="t2", description="Tool 2", inputSchema={"type": "object"}),
                ]
            )

            async def _ok_connector(_srv: MCPServerConfig, _stack, _timeout: float):
                return stub_sess

            def _probe_with_stub(agent_id, servers, **kw):
                return mc.probe_agent_mcp_servers(agent_id, servers, connector=_ok_connector, **kw)

            with (
                mock.patch.dict(os.environ, {"DOCS_API_SECRET": "TOP_SECRET_VALUE_XYZ"}),
                mock.patch.object(ar_mod, "probe_agent_mcp_servers", side_effect=_probe_with_stub),
            ):
                r_ok = client.get("/api/agents/researcher/mcp-status")
            self.assertEqual(r_ok.status_code, 200)
            body_ok = r_ok.json()
            self.assertEqual(body_ok["agent_id"], "researcher")
            self.assertIs(body_ok["mcp_available"], True)
            by_name_ok = {s["name"]: s for s in body_ok["servers"]}
            self.assertEqual(by_name_ok["docs_ok"]["status"], "ok")
            self.assertEqual(by_name_ok["docs_ok"]["tool_count"], 2)
            self.assertEqual(by_name_ok["docs_ok"]["env_vars"], ["DOCS_API_SECRET"])
            self.assertIs(by_name_ok["docs_ok"]["require_approval"], True)
            self.assertEqual(by_name_ok["local_http_off"]["status"], "disabled")
            self.assertNotIn("TOP_SECRET_VALUE_XYZ", r_ok.text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
