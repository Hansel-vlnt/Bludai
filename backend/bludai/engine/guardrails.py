from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import FrozenSet, List, Mapping, Optional, Set, Tuple

from bludai.schemas.agent_config import AgentConfig
from bludai.tools.registry import is_execution_tool, is_known_tool

ALLOWED_PROMPT_PLACEHOLDERS: FrozenSet[str] = frozenset(
    {
        "current_datetime",
        "workspace_name",
        "workspace_path",
        "active_roster",
        "current_plan",
        "session_artifacts",
        "semantic_memory",
        "long_term_facts",
        "skills_prompt",
        "user_instructions",
        "project_rules",
        "max_parallel_subagents",
        "default_subagent_budget",
        "allowed_tools",
        "allowed_subagents",
        "agent_name",
        "agent_id",
        "objective",
        "boundaries",
        "expected_output",
        "context_artifacts",
        "context_notes",
        "sources_block",
    }
)

_CODE_SEGMENT_RE = re.compile(r"(```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]+`)")
_PLACEHOLDER_RE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
_VALID_VAR_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    field: str
    agent_id: str
    message: str

    def to_dict(self) -> dict:
        return asdict(self)


class AgentValidationError(ValueError):
    """Raised when one or more agent bundle validation guardrails fail."""

    def __init__(self, issues: List[ValidationIssue]):
        self.issues = list(issues)
        summary = "; ".join(f"[{i.code}] {i.agent_id}.{i.field}: {i.message}" for i in self.issues)
        super().__init__(summary or "Agent validation failed.")

    def to_dict_list(self) -> List[dict]:
        return [i.to_dict() for i in self.issues]


def validate_prompt_placeholders(
    agent_id: str,
    prompt_md: str,
    *,
    allowed_placeholders: FrozenSet[str] = ALLOWED_PROMPT_PLACEHOLDERS,
) -> List[ValidationIssue]:
    """
    Validate `{{placeholder}}` tokens in `prompt.md` outside fenced code blocks and inline code spans.
    Rejects unknown or malformed placeholders so broken templates fail fast before execution.
    """
    issues: List[ValidationIssue] = []
    if not prompt_md or not prompt_md.strip():
        issues.append(
            ValidationIssue(
                code="EMPTY_PROMPT",
                field="prompt_md",
                agent_id=agent_id,
                message="Agent prompt.md must not be empty.",
            )
        )
        return issues

    seen_bad: Set[str] = set()
    segments = _CODE_SEGMENT_RE.split(prompt_md)
    for idx, segment in enumerate(segments):
        # Odd indices are fenced code blocks or inline code spans: preserve verbatim.
        if idx % 2 == 1:
            continue
        for match in _PLACEHOLDER_RE.finditer(segment):
            raw_token = match.group(1).strip()
            if raw_token in seen_bad:
                continue
            if not _VALID_VAR_NAME_RE.match(raw_token) or raw_token not in allowed_placeholders:
                seen_bad.add(raw_token)
                issues.append(
                    ValidationIssue(
                        code="INVALID_PLACEHOLDER",
                        field="prompt_md",
                        agent_id=agent_id,
                        message=(
                            f"Unsupported prompt placeholder '{{{{{raw_token}}}}}'. "
                            f"Allowed variables: {', '.join(sorted(allowed_placeholders))}."
                        ),
                    )
                )
    return issues


def validate_agent_config(
    config: AgentConfig,
    prompt_md: str,
    *,
    all_agent_ids: Optional[Set[str]] = None,
    all_agent_modes: Optional[Mapping[str, str]] = None,
    allowed_placeholders: FrozenSet[str] = ALLOWED_PROMPT_PLACEHOLDERS,
) -> List[ValidationIssue]:
    """Validate a single agent's tool registry membership, privilege rules, subagent refs, and prompt."""
    issues: List[ValidationIssue] = []

    # 1. Tool membership & supervisor privilege boundary
    for tool_id in config.capabilities.allowed_tools:
        if not is_known_tool(tool_id):
            issues.append(
                ValidationIssue(
                    code="UNKNOWN_TOOL",
                    field="capabilities.allowed_tools",
                    agent_id=config.id,
                    message=f"Unknown tool '{tool_id}' is not registered in the tool registry.",
                )
            )
            continue

        if (
            config.execution_mode == "supervisor"
            and not config.guardrails.allow_direct_execution
            and is_execution_tool(tool_id)
        ):
            issues.append(
                ValidationIssue(
                    code="SUPERVISOR_EXECUTION_TOOL",
                    field="capabilities.allowed_tools",
                    agent_id=config.id,
                    message=(
                        f"Supervisor agent '{config.id}' cannot bind execution tool '{tool_id}' "
                        "unless guardrails.allow_direct_execution is true."
                    ),
                )
            )

    # 2. Mode capability rules
    if config.execution_mode == "post_processor" and config.capabilities.allowed_subagents:
        issues.append(
            ValidationIssue(
                code="INVALID_MODE_CAPABILITY",
                field="capabilities.allowed_subagents",
                agent_id=config.id,
                message="Post-processor agents cannot declare allowed_subagents.",
            )
        )

    # 3. Subagent existence & target-mode checks against workspace set
    if all_agent_ids is not None:
        for sub_id in config.capabilities.allowed_subagents:
            if sub_id not in all_agent_ids:
                issues.append(
                    ValidationIssue(
                        code="UNKNOWN_SUBAGENT",
                        field="capabilities.allowed_subagents",
                        agent_id=config.id,
                        message=f"Referenced subagent '{sub_id}' does not exist in the agent registry.",
                    )
                )
            elif all_agent_modes and all_agent_modes.get(sub_id) == "post_processor":
                issues.append(
                    ValidationIssue(
                        code="INVALID_SUBAGENT_TARGET",
                        field="capabilities.allowed_subagents",
                        agent_id=config.id,
                        message=(
                            f"Cannot delegate to post-processor agent '{sub_id}'; "
                            "post-processors run automatically after the lead turn."
                        ),
                    )
                )

    # 4. Safe prompt placeholders
    issues.extend(
        validate_prompt_placeholders(
            config.id,
            prompt_md,
            allowed_placeholders=allowed_placeholders,
        )
    )
    return issues


def detect_delegation_cycles(agents: Mapping[str, AgentConfig]) -> List[List[str]]:
    """
    Detect all directed cycles across `capabilities.allowed_subagents` using 3-color DFS.
    Returns deterministic cycle paths such as ['a', 'b', 'c', 'a'].
    """
    WHITE, GRAY, BLACK = 0, 1, 2
    color: dict[str, int] = {aid: WHITE for aid in agents}
    path: List[str] = []
    cycles: List[List[str]] = []
    seen_canonical: Set[Tuple[str, ...]] = set()

    def _dfs(node: str) -> None:
        color[node] = GRAY
        path.append(node)

        cfg = agents.get(node)
        neighbors = list(cfg.capabilities.allowed_subagents) if cfg else []
        for nxt in neighbors:
            if nxt not in agents:
                continue
            if color[nxt] == GRAY:
                start_idx = path.index(nxt)
                cycle = path[start_idx:] + [nxt]
                core = cycle[:-1]
                # Canonicalize rotation so duplicate cycle reports are suppressed
                min_pos = core.index(min(core))
                canonical = tuple(core[min_pos:] + core[:min_pos])
                if canonical not in seen_canonical:
                    seen_canonical.add(canonical)
                    cycles.append(cycle)
            elif color[nxt] == WHITE:
                _dfs(nxt)

        path.pop()
        color[node] = BLACK

    for aid in sorted(agents.keys()):
        if color[aid] == WHITE:
            _dfs(aid)

    return cycles


def find_referencing_agents(target_id: str, agents: Mapping[str, AgentConfig]) -> List[str]:
    """Return sorted IDs of all agents that delegate to `target_id`."""
    return sorted(
        aid
        for aid, cfg in agents.items()
        if aid != target_id and target_id in cfg.capabilities.allowed_subagents
    )


def validate_workspace_agents(
    bundles: Mapping[str, Tuple[AgentConfig, str]],
    *,
    allowed_placeholders: FrozenSet[str] = ALLOWED_PROMPT_PLACEHOLDERS,
) -> List[ValidationIssue]:
    """Validate every agent bundle and verify the global delegation graph is an acyclic DAG."""
    issues: List[ValidationIssue] = []
    all_ids = set(bundles.keys())
    all_modes = {aid: cfg.execution_mode for aid, (cfg, _) in bundles.items()}

    for aid in sorted(all_ids):
        cfg, prompt_md = bundles[aid]
        if cfg.id != aid:
            issues.append(
                ValidationIssue(
                    code="ID_MISMATCH",
                    field="id",
                    agent_id=aid,
                    message=f"Bundle directory '{aid}' does not match config.json id '{cfg.id}'.",
                )
            )
        issues.extend(
            validate_agent_config(
                cfg,
                prompt_md,
                all_agent_ids=all_ids,
                all_agent_modes=all_modes,
                allowed_placeholders=allowed_placeholders,
            )
        )

    configs_only = {aid: cfg for aid, (cfg, _) in bundles.items()}
    for cycle in detect_delegation_cycles(configs_only):
        chain = " -> ".join(cycle)
        issues.append(
            ValidationIssue(
                code="DELEGATION_CYCLE",
                field="capabilities.allowed_subagents",
                agent_id=cycle[0],
                message=f"Circular delegation cycle detected: {chain}.",
            )
        )

    return issues


def assert_valid_workspace(
    bundles: Mapping[str, Tuple[AgentConfig, str]],
    *,
    allowed_placeholders: FrozenSet[str] = ALLOWED_PROMPT_PLACEHOLDERS,
) -> None:
    """Raise AgentValidationError if any workspace bundle or delegation guardrail fails."""
    issues = validate_workspace_agents(bundles, allowed_placeholders=allowed_placeholders)
    if issues:
        raise AgentValidationError(issues)
