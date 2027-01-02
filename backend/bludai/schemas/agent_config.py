from __future__ import annotations

import ipaddress
import re
import socket
from typing import Any, List, Literal, Optional
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# Max 52 chars so synthesized "delegate_to_<id>" stays within OpenAI's 64-char tool name limit.
AGENT_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,51}$")
MCP_SERVER_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{1,31}$")
ENV_VAR_NAME_RE = re.compile(r"^[A-Z_][A-Z0-9_]{0,127}$")
_BLOCKED_METADATA_HOSTS = frozenset(
    {
        "metadata.google.internal",
        "metadata.goog",
        "metadata",
        "instance-data",
    }
)

ExecutionMode = Literal["supervisor", "worker", "post_processor"]
PlanRequirement = Literal["always", "adaptive", "never"]
ReasoningEffort = Literal["low", "medium", "high"]
MCPTransport = Literal["stdio", "http"]


def _is_disallowed_mcp_ip(ip_str: str, *, allow_loopback: bool) -> bool:
    clean_ip = ip_str.split("%", 1)[0]
    ip = ipaddress.ip_address(clean_ip)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        return True
    if ip.is_loopback:
        return not allow_loopback
    return False


def validate_mcp_http_url(url: str, *, resolve_dns: bool = False) -> str:
    """
    Validate an MCP Streamable HTTP URL:
    - Requires http:// or https:// with a hostname.
    - Blocks cloud metadata endpoints, link-local (169.254.0.0/16, fe80::/10), unspecified, and multicast IPs.
    - Explicitly allows localhost / 127.0.0.1 / [::1] for local MCP servers, while preventing
      non-loopback hostnames from DNS-rebinding to loopback or link-local addresses.
    """
    cleaned = (url or "").strip()
    if not cleaned or any(ch in cleaned for ch in ("\r", "\n", "\x00")):
        raise ValueError("MCP HTTP url must be a valid single-line http(s) URL.")

    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Unsupported MCP URL scheme '{parsed.scheme}'. Only http and https are allowed.")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise ValueError("MCP HTTP url is missing a valid hostname.")

    if hostname in _BLOCKED_METADATA_HOSTS or hostname.endswith(".metadata.google.internal"):
        raise ValueError(f"Blocked cloud metadata hostname in MCP url: '{hostname}'.")

    is_explicit_loopback_host = hostname == "localhost" or hostname.endswith(".localhost")

    try:
        ip_literal = ipaddress.ip_address(hostname.split("%", 1)[0])
    except ValueError:
        ip_literal = None

    if ip_literal is not None:
        if _is_disallowed_mcp_ip(str(ip_literal), allow_loopback=True):
            raise ValueError(f"Blocked disallowed IP address in MCP url: '{hostname}'.")
        return cleaned

    if resolve_dns:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        try:
            addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        except socket.gaierror as err:
            raise ValueError(f"Could not resolve MCP hostname '{hostname}': {err}") from err
        if not addr_infos:
            raise ValueError(f"No IP addresses resolved for MCP hostname '{hostname}'.")
        for info in addr_infos:
            ip_str = info[4][0].split("%", 1)[0]
            if _is_disallowed_mcp_ip(ip_str, allow_loopback=is_explicit_loopback_host):
                raise ValueError(
                    f"Blocked MCP HTTP target: '{hostname}' resolved to disallowed address '{ip_str}'."
                )

    return cleaned


def _dedupe_trimmed(values: List[str]) -> List[str]:
    seen = set()
    out: List[str] = []
    for raw in values:
        item = str(raw).strip()
        if not item:
            raise ValueError("List entries must not be empty or whitespace.")
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


class UIConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    icon: str = Field(default="Bot", min_length=1, max_length=64)
    color: str = Field(default="#00E5FF", min_length=1, max_length=32)

    @field_validator("icon", "color", mode="before")
    @classmethod
    def _strip_text(cls, value: Any) -> str:
        return str(value).strip() if value is not None else ""


class LLMConfig(BaseModel):
    """Per-agent LLM configuration. `temperature` and `reasoning_effort` are nullable by default."""

    model_config = ConfigDict(extra="forbid")

    provider: str = Field(default="9router", min_length=1, max_length=64)
    model: str = Field(default="", max_length=160)
    temperature: Optional[float] = Field(default=None, ge=0.0, le=2.0)
    reasoning_effort: Optional[ReasoningEffort] = None
    fallback_model: Optional[str] = Field(default=None, max_length=160)

    @field_validator("provider", "model", mode="before")
    @classmethod
    def _strip_str(cls, value: Any) -> str:
        return str(value).strip() if value is not None else ""

    @field_validator("reasoning_effort", "fallback_model", mode="before")
    @classmethod
    def _empty_to_none(cls, value: Any) -> Any:
        if value is None:
            return None
        text = str(value).strip()
        return text if text else None


class PlanningPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    require_plan_first: PlanRequirement = "never"
    require_human_approval: bool = False
    max_plan_steps: int = Field(default=6, ge=1, le=20)


class GuardrailsPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_steps: int = Field(default=12, ge=1, le=50)
    max_retries_per_task: int = Field(default=2, ge=0, le=5)
    timeout_seconds: int = Field(default=120, ge=5, le=900)
    allow_direct_execution: bool = False
    max_delegation_depth: int = Field(default=2, ge=0, le=5)


class MCPServerConfig(BaseModel):
    """Strict MCP server attachment config (`stdio` or Streamable `http`), secrets by env-var name only."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=2, max_length=32)
    transport: MCPTransport
    command: Optional[str] = Field(default=None, max_length=256)
    args: List[str] = Field(default_factory=list, max_length=64)
    url: Optional[str] = Field(default=None, max_length=512)
    env_vars: List[str] = Field(default_factory=list, max_length=32)
    enabled: bool = True
    allowed_tools: List[str] = Field(default_factory=list)
    require_approval: bool = True

    @field_validator("name", mode="before")
    @classmethod
    def _validate_name(cls, value: Any) -> str:
        text = str(value).strip() if value is not None else ""
        if not MCP_SERVER_NAME_RE.match(text) or "__" in text:
            raise ValueError(
                f"Invalid MCP server name '{text}': must match {MCP_SERVER_NAME_RE.pattern} and omit '__'."
            )
        return text

    @field_validator("command", "url", mode="before")
    @classmethod
    def _empty_optional_to_none(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        text = str(value).strip()
        return text if text else None

    @field_validator("args")
    @classmethod
    def _validate_args(cls, value: List[str]) -> List[str]:
        cleaned: List[str] = []
        for raw in value:
            item = str(raw)
            if "\x00" in item:
                raise ValueError("MCP server args must not contain null bytes.")
            cleaned.append(item)
        return cleaned

    @field_validator("env_vars")
    @classmethod
    def _validate_env_vars(cls, value: List[str]) -> List[str]:
        cleaned = _dedupe_trimmed(value)
        for var_name in cleaned:
            if "=" in var_name or not ENV_VAR_NAME_RE.match(var_name):
                raise ValueError(
                    f"Invalid env_vars entry '{var_name}': specify host env var names only "
                    "(uppercase letters, digits, underscores; never inline KEY=VALUE secrets)."
                )
        return cleaned

    @field_validator("allowed_tools")
    @classmethod
    def _clean_allowed_tools(cls, value: List[str]) -> List[str]:
        return _dedupe_trimmed(value)

    @model_validator(mode="after")
    def _validate_transport_fields(self) -> "MCPServerConfig":
        if self.transport == "stdio":
            if not self.command:
                raise ValueError("MCP stdio server requires a non-empty 'command'.")
            if any(ch in self.command for ch in ("\r", "\n", "\x00")):
                raise ValueError("MCP stdio 'command' contains invalid control characters.")
            if self.url is not None:
                raise ValueError("MCP stdio server must not set 'url'.")
        elif self.transport == "http":
            if not self.url:
                raise ValueError("MCP http server requires a non-empty 'url'.")
            self.url = validate_mcp_http_url(self.url, resolve_dns=False)
            if self.command is not None or self.args:
                raise ValueError("MCP http server must not set 'command' or 'args'.")
        return self


class CapabilitiesConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allowed_tools: List[str] = Field(default_factory=list)
    allowed_subagents: List[str] = Field(default_factory=list)
    mcp_servers: List[MCPServerConfig] = Field(default_factory=list)

    @field_validator("allowed_tools")
    @classmethod
    def _clean_tools(cls, value: List[str]) -> List[str]:
        return _dedupe_trimmed(value)

    @field_validator("allowed_subagents")
    @classmethod
    def _clean_subagents(cls, value: List[str]) -> List[str]:
        cleaned = _dedupe_trimmed(value)
        for sub_id in cleaned:
            if not AGENT_ID_RE.match(sub_id):
                raise ValueError(
                    f"Invalid subagent id '{sub_id}': must match {AGENT_ID_RE.pattern}"
                )
        return cleaned

    @field_validator("mcp_servers")
    @classmethod
    def _unique_mcp_server_names(cls, value: List[MCPServerConfig]) -> List[MCPServerConfig]:
        seen = set()
        for srv in value:
            if srv.name in seen:
                raise ValueError(f"Duplicate MCP server name '{srv.name}' in capabilities.mcp_servers.")
            seen.add(srv.name)
        return value


class ContextPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pass_full_history: bool = False
    offload_raw_outputs_to_artifacts: bool = True
    offload_threshold_chars: int = Field(default=6000, ge=500, le=100000)
    compaction_threshold_chars: int = Field(default=48000, ge=2000, le=400000)
    compaction_keep_recent: int = Field(default=6, ge=2, le=50)


class AgentConfig(BaseModel):
    """Canonical schema for `agents/<id>/config.json` bundles."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=2, max_length=52)
    version: str = Field(default="1.0.0", min_length=1, max_length=32)
    name: str = Field(..., min_length=1, max_length=64)
    title: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=600)
    execution_mode: ExecutionMode = "worker"
    aliases: List[str] = Field(default_factory=list)
    enabled: bool = True
    is_builtin: bool = False
    ui: UIConfig = Field(default_factory=UIConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    planning_policy: PlanningPolicy = Field(default_factory=PlanningPolicy)
    guardrails: GuardrailsPolicy = Field(default_factory=GuardrailsPolicy)
    capabilities: CapabilitiesConfig = Field(default_factory=CapabilitiesConfig)
    context_policy: ContextPolicy = Field(default_factory=ContextPolicy)

    @field_validator("id", mode="before")
    @classmethod
    def _validate_id(cls, value: Any) -> str:
        text = str(value).strip() if value is not None else ""
        if not AGENT_ID_RE.match(text):
            raise ValueError(
                f"Invalid agent id '{text}': must be lowercase snake_case matching {AGENT_ID_RE.pattern}"
            )
        return text

    @field_validator("version", "name", "title", "description", mode="before")
    @classmethod
    def _strip_meta(cls, value: Any) -> str:
        return str(value).strip() if value is not None else ""

    @field_validator("aliases")
    @classmethod
    def _clean_aliases(cls, value: List[str]) -> List[str]:
        return _dedupe_trimmed(value)

    @model_validator(mode="after")
    def _reject_self_delegation(self) -> "AgentConfig":
        if self.id in self.capabilities.allowed_subagents:
            raise ValueError(f"Agent '{self.id}' cannot reference itself in capabilities.allowed_subagents.")
        return self
