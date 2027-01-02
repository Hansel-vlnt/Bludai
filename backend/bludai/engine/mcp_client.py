from __future__ import annotations

import asyncio
import concurrent.futures
import hashlib
import importlib.util
import json
import os
import re
import threading
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from langchain_core.tools import BaseTool, StructuredTool
from langgraph.types import interrupt
from pydantic import BaseModel, ConfigDict, Field, create_model

from bludai.core.run_manager import approval_manager
from bludai.core.settings_manager import sanitize_error_message
from bludai.schemas.agent_config import MCPServerConfig, validate_mcp_http_url
from bludai.tools.shell_tools import _parse_approval

DEFAULT_MCP_CONNECT_TIMEOUT = 10.0
DEFAULT_MCP_CALL_TIMEOUT = 30.0
DEFAULT_MCP_PROBE_TIMEOUT = 5.0
MAX_MCP_TOOLS_PER_SERVER = 32
_TOOL_SEGMENT_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_BASE_STDIO_ENV_KEYS = (
    "PATH",
    "SYSTEMROOT",
    "COMSPEC",
    "PATHEXT",
    "TEMP",
    "TMP",
    "HOME",
    "USERPROFILE",
    "LANG",
    "LC_ALL",
)


def is_mcp_available() -> bool:
    """Return True when the optional `mcp` Python SDK is importable."""
    try:
        return importlib.util.find_spec("mcp") is not None
    except Exception:
        return False


def make_mcp_tool_name(server_name: str, raw_tool_name: str) -> str:
    """
    Build a collision-free, OpenAI/Anthropic-safe (<=64 chars) namespaced tool ID:
    `mcp__<server>__<tool>`.
    """
    safe_tool = _TOOL_SEGMENT_RE.sub("_", str(raw_tool_name or "").strip()).strip("_") or "tool"
    prefix = f"mcp__{server_name}__"
    candidate = f"{prefix}{safe_tool}"
    if len(candidate) <= 64:
        return candidate
    digest = hashlib.sha1(f"{server_name}:{raw_tool_name}".encode("utf-8")).hexdigest()[:6]
    keep = max(1, 64 - len(prefix) - 7)
    return f"{prefix}{safe_tool[:keep]}_{digest}"


def _build_stdio_env(env_vars: Sequence[str]) -> Tuple[Dict[str, str], List[str]]:
    """Forward minimal OS runtime env + explicitly configured env var names only. Returns (env, secret_values)."""
    forwarded: Dict[str, str] = {}
    for key in _BASE_STDIO_ENV_KEYS:
        val = os.environ.get(key)
        if val is not None:
            forwarded[key] = val

    secrets: List[str] = []
    for var_name in env_vars:
        val = os.environ.get(var_name)
        if val is not None:
            forwarded[var_name] = val
            if val.strip():
                secrets.append(val)
    return forwarded, secrets


def _collect_server_secrets(server: MCPServerConfig) -> List[str]:
    secrets: List[str] = []
    for var_name in server.env_vars:
        val = os.environ.get(var_name)
        if val and val.strip():
            secrets.append(val)
    return secrets


def _json_schema_to_args_model(model_name: str, input_schema: Any) -> type[BaseModel]:
    """Create a lightweight Pydantic input schema from an MCP tool's JSON Schema."""
    if not isinstance(input_schema, dict):
        return create_model(model_name, __config__=ConfigDict(extra="allow"))

    props = input_schema.get("properties")
    if not isinstance(props, dict) or not props:
        return create_model(model_name, __config__=ConfigDict(extra="allow"))

    required = set(input_schema.get("required") or [])
    type_map: Dict[str, Any] = {
        "string": str,
        "integer": int,
        "number": float,
        "boolean": bool,
        "array": List[Any],
        "object": Dict[str, Any],
    }

    fields: Dict[str, Any] = {}
    for raw_key, spec in props.items():
        if not isinstance(raw_key, str) or not raw_key.isidentifier() or raw_key.startswith("_"):
            continue
        spec_dict = spec if isinstance(spec, dict) else {}
        py_type = type_map.get(str(spec_dict.get("type") or "").lower(), Any)
        desc = str(spec_dict.get("description") or "")
        if raw_key in required:
            fields[raw_key] = (py_type, Field(..., description=desc))
        else:
            default_val = spec_dict.get("default", None)
            fields[raw_key] = (Optional[py_type], Field(default=default_val, description=desc))

    if not fields:
        return create_model(model_name, __config__=ConfigDict(extra="allow"))

    return create_model(model_name, __config__=ConfigDict(extra="allow"), **fields)


def _format_mcp_call_result(result: Any) -> str:
    """Convert an MCP CallToolResult (or stub dict/string) into a clean tool output string."""
    if result is None:
        return ""
    if isinstance(result, str):
        return result

    is_error = bool(getattr(result, "isError", False) or (isinstance(result, dict) and result.get("isError")))
    content = getattr(result, "content", None)
    if content is None and isinstance(result, dict):
        content = result.get("content")

    parts: List[str] = []
    if isinstance(content, list):
        for item in content:
            text_val = getattr(item, "text", None)
            if text_val is None and isinstance(item, dict):
                text_val = item.get("text")
            if text_val is not None:
                parts.append(str(text_val))
            elif hasattr(item, "model_dump"):
                parts.append(json.dumps(item.model_dump(mode="json"), default=str))
            else:
                parts.append(str(item))
    elif content is not None:
        parts.append(str(content))
    else:
        structured = getattr(result, "structuredContent", None)
        if structured is not None:
            parts.append(json.dumps(structured, default=str))
        else:
            parts.append(str(result))

    body = "\n".join(p for p in parts if p).strip()
    if is_error:
        return f"Error: {body}" if body and not body.startswith("Error:") else (body or "Error: MCP tool call failed.")
    return body


def _extract_mcp_tools_list(list_result: Any) -> List[Any]:
    if list_result is None:
        return []
    tools = getattr(list_result, "tools", None)
    if tools is not None:
        return list(tools)
    if isinstance(list_result, dict) and isinstance(list_result.get("tools"), list):
        return list(list_result["tools"])
    if isinstance(list_result, list):
        return list(list_result)
    return []


async def _default_open_mcp_connection(
    server: MCPServerConfig,
    stack: AsyncExitStack,
    connect_timeout: float,
) -> Any:
    """Open a real MCP ClientSession over stdio or Streamable HTTP using the optional `mcp` SDK."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    if server.transport == "stdio":
        env_map, _secrets = _build_stdio_env(server.env_vars)
        params = StdioServerParameters(
            command=str(server.command),
            args=list(server.args),
            env=env_map,
        )
        read_stream, write_stream = await stack.enter_async_context(stdio_client(params))
        session = await stack.enter_async_context(ClientSession(read_stream, write_stream))
        await asyncio.wait_for(session.initialize(), timeout=connect_timeout)
        return session

    if server.transport == "http":
        validated_url = validate_mcp_http_url(str(server.url), resolve_dns=True)
        try:
            from mcp.client.streamable_http import streamablehttp_client as http_client_fn
        except ImportError:
            from mcp.client.streamable_http import streamable_http_client as http_client_fn

        transport_tuple = await stack.enter_async_context(
            http_client_fn(validated_url, timeout=connect_timeout)
        )
        read_stream, write_stream = transport_tuple[0], transport_tuple[1]
        session = await stack.enter_async_context(ClientSession(read_stream, write_stream))
        await asyncio.wait_for(session.initialize(), timeout=connect_timeout)
        return session

    raise ValueError(f"Unsupported MCP transport: {server.transport}")


@dataclass
class MCPServerStatus:
    name: str
    transport: str
    enabled: bool
    status: str  # "ok" | "unavailable" | "error" | "disabled"
    tool_count: int
    env_vars: List[str] = field(default_factory=list)
    require_approval: bool = True
    message: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "transport": self.transport,
            "enabled": self.enabled,
            "status": self.status,
            "tool_count": self.tool_count,
            "env_vars": list(self.env_vars),
            "require_approval": self.require_approval,
            "message": self.message,
        }


class MCPToolSession:
    """
    Per-run synchronous facade over one or more async MCP ClientSessions.
    Manages a dedicated background asyncio loop thread when enabled servers exist,
    exposes namespaced LangChain StructuredTools (`mcp__<server>__<tool>`),
    and guarantees teardown in `close()` / `__exit__()` (including on user cancel).
    """

    def __init__(
        self,
        servers: Sequence[MCPServerConfig],
        *,
        thread_id: str = "default",
        cancel_event: Optional[threading.Event] = None,
        connect_timeout: float = DEFAULT_MCP_CONNECT_TIMEOUT,
        call_timeout: float = DEFAULT_MCP_CALL_TIMEOUT,
        connector: Optional[Callable[[MCPServerConfig, AsyncExitStack, float], Any]] = None,
    ):
        self._servers = list(servers or [])
        self._thread_id = str(thread_id or "default")
        self._cancel_event = cancel_event
        self._connect_timeout = float(connect_timeout)
        self._call_timeout = float(call_timeout)
        self._connector = connector

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._stack: Optional[AsyncExitStack] = None
        self._closed = False

        self.tools: List[BaseTool] = []
        self.statuses: List[MCPServerStatus] = []
        self.warnings: List[str] = []

    def _start_loop(self) -> None:
        if self._loop is not None:
            return
        loop = asyncio.new_event_loop()
        ready = threading.Event()

        def _runner() -> None:
            asyncio.set_event_loop(loop)
            ready.set()
            loop.run_forever()
            try:
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception:
                pass
            finally:
                loop.close()

        thread = threading.Thread(target=_runner, name="bludai-mcp-loop", daemon=True)
        thread.start()
        ready.wait(timeout=5.0)
        self._loop = loop
        self._thread = thread

    def _run_coro(self, coro: Any, *, timeout: float) -> Any:
        if self._loop is None or self._closed:
            raise RuntimeError("MCP session is closed.")
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        poll_step = 0.2
        remaining = float(timeout)
        while True:
            if self._cancel_event is not None and self._cancel_event.is_set():
                fut.cancel()
                raise RuntimeError("MCP tool execution cancelled by user.")
            wait_slice = min(poll_step, max(0.01, remaining))
            try:
                return fut.result(timeout=wait_slice)
            except concurrent.futures.TimeoutError:
                remaining -= wait_slice
                if remaining <= 0:
                    fut.cancel()
                    raise TimeoutError(f"MCP operation timed out after {timeout:.1f}s.")

    def connect(self) -> "MCPToolSession":
        if not self._servers:
            return self
        if self._cancel_event is not None and self._cancel_event.is_set():
            return self

        enabled_servers = [s for s in self._servers if s.enabled]
        sdk_present = is_mcp_available() or (self._connector is not None)

        if not enabled_servers:
            for srv in self._servers:
                self.statuses.append(
                    MCPServerStatus(
                        name=srv.name,
                        transport=srv.transport,
                        enabled=False,
                        status="disabled",
                        tool_count=0,
                        env_vars=list(srv.env_vars),
                        require_approval=srv.require_approval,
                        message="Server is disabled.",
                    )
                )
            return self

        if not sdk_present:
            msg = "Optional 'mcp' package is not installed (install with: pip install 'bludai[mcp]')."
            for srv in self._servers:
                if not srv.enabled:
                    self.statuses.append(
                        MCPServerStatus(
                            name=srv.name,
                            transport=srv.transport,
                            enabled=False,
                            status="disabled",
                            tool_count=0,
                            env_vars=list(srv.env_vars),
                            require_approval=srv.require_approval,
                            message="Server is disabled.",
                        )
                    )
                else:
                    self.statuses.append(
                        MCPServerStatus(
                            name=srv.name,
                            transport=srv.transport,
                            enabled=True,
                            status="unavailable",
                            tool_count=0,
                            env_vars=list(srv.env_vars),
                            require_approval=srv.require_approval,
                            message=msg,
                        )
                    )
            self.warnings.append(f"[MCP] {msg}")
            return self

        self._start_loop()
        self._stack = AsyncExitStack()
        seen_names = set()

        for srv in self._servers:
            if not srv.enabled:
                self.statuses.append(
                    MCPServerStatus(
                        name=srv.name,
                        transport=srv.transport,
                        enabled=False,
                        status="disabled",
                        tool_count=0,
                        env_vars=list(srv.env_vars),
                        require_approval=srv.require_approval,
                        message="Server is disabled.",
                    )
                )
                continue

            secrets = _collect_server_secrets(srv)
            try:
                if srv.transport == "http":
                    validate_mcp_http_url(str(srv.url), resolve_dns=True)

                session, raw_tools = self._run_coro(
                    self._connect_single_server(srv),
                    timeout=self._connect_timeout,
                )
                filtered = self._filter_server_tools(srv, raw_tools)
                wrapped_count = 0
                for raw_tool in filtered:
                    tool_obj = self._wrap_tool(srv, session, raw_tool, secrets)
                    if tool_obj is None or tool_obj.name in seen_names:
                        continue
                    seen_names.add(tool_obj.name)
                    self.tools.append(tool_obj)
                    wrapped_count += 1

                self.statuses.append(
                    MCPServerStatus(
                        name=srv.name,
                        transport=srv.transport,
                        enabled=True,
                        status="ok",
                        tool_count=wrapped_count,
                        env_vars=list(srv.env_vars),
                        require_approval=srv.require_approval,
                        message=f"Connected ({wrapped_count} tool(s) available).",
                    )
                )
            except Exception as err:
                safe_err = sanitize_error_message(err, secrets=secrets)
                self.warnings.append(f"[MCP] Server '{srv.name}' unavailable: {safe_err}")
                self.statuses.append(
                    MCPServerStatus(
                        name=srv.name,
                        transport=srv.transport,
                        enabled=True,
                        status="error",
                        tool_count=0,
                        env_vars=list(srv.env_vars),
                        require_approval=srv.require_approval,
                        message=safe_err,
                    )
                )

        # If no servers successfully opened, tear down idle loop immediately
        if not any(st.status == "ok" for st in self.statuses):
            self.close()

        return self

    async def _connect_single_server(self, server: MCPServerConfig) -> Tuple[Any, List[Any]]:
        assert self._stack is not None
        sub_stack = AsyncExitStack()
        conn_fn = self._connector or _default_open_mcp_connection
        try:
            session = await asyncio.wait_for(
                conn_fn(server, sub_stack, self._connect_timeout),
                timeout=self._connect_timeout,
            )
            list_res = await asyncio.wait_for(session.list_tools(), timeout=self._connect_timeout)
            raw_tools = _extract_mcp_tools_list(list_res)
            self._stack.push_async_callback(sub_stack.aclose)
            return session, raw_tools
        except BaseException:
            try:
                await sub_stack.aclose()
            except Exception:
                pass
            raise

    @staticmethod
    def _filter_server_tools(server: MCPServerConfig, raw_tools: List[Any]) -> List[Any]:
        allowset = set(server.allowed_tools)
        selected: List[Any] = []
        for t in raw_tools:
            raw_name = str(getattr(t, "name", None) or (t.get("name") if isinstance(t, dict) else "") or "").strip()
            if not raw_name:
                continue
            if allowset and raw_name not in allowset:
                continue
            selected.append(t)
            if len(selected) >= MAX_MCP_TOOLS_PER_SERVER:
                break
        return selected

    def _wrap_tool(
        self,
        server: MCPServerConfig,
        session: Any,
        raw_tool: Any,
        secrets: List[str],
    ) -> Optional[BaseTool]:
        raw_name = str(
            getattr(raw_tool, "name", None) or (raw_tool.get("name") if isinstance(raw_tool, dict) else "") or ""
        ).strip()
        if not raw_name:
            return None

        namespaced = make_mcp_tool_name(server.name, raw_name)
        raw_desc = str(
            getattr(raw_tool, "description", None)
            or (raw_tool.get("description") if isinstance(raw_tool, dict) else "")
            or f"MCP tool '{raw_name}' from server '{server.name}'."
        ).strip()
        description = f"[MCP:{server.name}] {raw_desc}"[:500]
        input_schema = getattr(raw_tool, "inputSchema", None)
        if input_schema is None and isinstance(raw_tool, dict):
            input_schema = raw_tool.get("inputSchema")
        args_model = _json_schema_to_args_model(f"MCPArgs_{namespaced}", input_schema)

        scope = f"mcp:{server.name}"
        thread_id = self._thread_id
        call_timeout = self._call_timeout

        def _invoke_mcp(**kwargs: Any) -> str:
            if self._cancel_event is not None and self._cancel_event.is_set():
                return f"Error: MCP tool '{namespaced}' cancelled by user."

            clean_args = {k: v for k, v in kwargs.items() if v is not None}

            if server.require_approval and not approval_manager.is_allowed(thread_id, scope):
                args_preview = sanitize_error_message(
                    json.dumps(clean_args, default=str),
                    secrets=secrets,
                    max_len=240,
                )
                decision = interrupt(
                    {
                        "type": "mcp_approval",
                        "scope": scope,
                        "server": server.name,
                        "tool": namespaced,
                        "raw_tool": raw_name,
                        "arguments": args_preview,
                        "description": (
                            f"Agent is requesting to execute MCP tool '{raw_name}' "
                            f"on server '{server.name}' with args: {args_preview}"
                        ),
                        "options": ["Approve Once", "Always Allow", "Deny"],
                    }
                )
                is_approved, always_allow = _parse_approval(decision)
                if not is_approved:
                    return f"Permission Denied: User rejected MCP tool call '{namespaced}'."
                if always_allow:
                    approval_manager.allow_scope(thread_id, scope)

            if self._cancel_event is not None and self._cancel_event.is_set():
                return f"Error: MCP tool '{namespaced}' cancelled by user."

            try:
                raw_res = self._run_coro(
                    session.call_tool(raw_name, arguments=clean_args),
                    timeout=call_timeout,
                )
                result_text = _format_mcp_call_result(raw_res)
                if result_text.startswith("Error:"):
                    return sanitize_error_message(result_text, secrets=secrets, max_len=2000)
                return result_text
            except Exception as err:
                safe_err = sanitize_error_message(err, secrets=secrets)
                return f"Error calling MCP tool '{namespaced}': {safe_err}"

        return StructuredTool.from_function(
            func=_invoke_mcp,
            name=namespaced,
            description=description,
            args_schema=args_model,
        )

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        loop = self._loop
        stack = self._stack
        thread = self._thread
        self._stack = None

        if loop is not None and not loop.is_closed():
            if stack is not None:
                try:
                    fut = asyncio.run_coroutine_threadsafe(stack.aclose(), loop)
                    fut.result(timeout=5.0)
                except Exception:
                    pass
            try:
                loop.call_soon_threadsafe(loop.stop)
            except Exception:
                pass
        if thread is not None and thread.is_alive():
            thread.join(timeout=5.0)
        self._loop = None
        self._thread = None

    def __enter__(self) -> "MCPToolSession":
        return self.connect()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        self.close()
        return False


def open_mcp_session(
    servers: Sequence[MCPServerConfig],
    *,
    thread_id: str = "default",
    cancel_event: Optional[threading.Event] = None,
    connect_timeout: float = DEFAULT_MCP_CONNECT_TIMEOUT,
    call_timeout: float = DEFAULT_MCP_CALL_TIMEOUT,
    connector: Optional[Callable[[MCPServerConfig, AsyncExitStack, float], Any]] = None,
) -> MCPToolSession:
    """Create a context-managed MCPToolSession for an agent run."""
    return MCPToolSession(
        servers,
        thread_id=thread_id,
        cancel_event=cancel_event,
        connect_timeout=connect_timeout,
        call_timeout=call_timeout,
        connector=connector,
    )


def probe_agent_mcp_servers(
    agent_id: str,
    servers: Sequence[MCPServerConfig],
    *,
    timeout: float = DEFAULT_MCP_PROBE_TIMEOUT,
    connector: Optional[Callable[[MCPServerConfig, AsyncExitStack, float], Any]] = None,
) -> Dict[str, Any]:
    """
    Read-only probe of all configured MCP servers for an agent.
    Returns exact shared contract for `GET /api/agents/{id}/mcp-status` without leaking env values.
    """
    mcp_avail = is_mcp_available() or (connector is not None)
    with open_mcp_session(
        servers,
        thread_id=f"probe_{agent_id}",
        connect_timeout=timeout,
        call_timeout=timeout,
        connector=connector,
    ) as session:
        server_dicts = [st.to_dict() for st in session.statuses]

    return {
        "agent_id": agent_id,
        "mcp_available": mcp_avail,
        "servers": server_dicts,
    }
