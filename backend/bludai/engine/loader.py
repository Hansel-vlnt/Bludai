from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Tuple, Union

from pydantic import ValidationError

from bludai.core.path_sanitizer import InvalidPathError, PathTraversalError, safe_join_and_resolve
from bludai.engine.guardrails import (
    ALLOWED_PROMPT_PLACEHOLDERS,
    AgentValidationError,
    ValidationIssue,
    _CODE_SEGMENT_RE,
    _PLACEHOLDER_RE,
    assert_valid_workspace,
    find_referencing_agents,
    validate_workspace_agents,
)
from bludai.schemas.agent_config import AGENT_ID_RE, AgentConfig

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_AGENTS_DIR = Path(os.environ.get("BLUDAI_AGENTS_DIR") or (REPO_ROOT / "agents"))


def render_prompt_template(
    prompt_md: str,
    variables: Optional[Mapping[str, Any]] = None,
    *,
    allowed_placeholders: FrozenSet[str] = ALLOWED_PROMPT_PLACEHOLDERS,
    strict: bool = False,
) -> str:
    """
    Single-pass safe `{{placeholder}}` renderer.
    Preserves fenced code blocks and inline code spans verbatim, ignores literal JSON braces,
    and never recursively re-evaluates interpolated values.
    """
    if not prompt_md:
        return ""
    values = variables or {}
    segments = _CODE_SEGMENT_RE.split(prompt_md)
    rendered_parts: List[str] = []

    for idx, segment in enumerate(segments):
        if idx % 2 == 1:
            rendered_parts.append(segment)
            continue

        def _replace(match: Any) -> str:
            key = match.group(1).strip()
            if key not in allowed_placeholders:
                if strict:
                    raise KeyError(f"Unsupported placeholder '{{{{{key}}}}}'")
                return match.group(0)
            if key not in values:
                if strict:
                    raise KeyError(f"Missing template variable '{key}'")
                return ""
            val = values[key]
            return "" if val is None else str(val)

        rendered_parts.append(_PLACEHOLDER_RE.sub(_replace, segment))

    return "".join(rendered_parts)


@dataclass(frozen=True)
class AgentBundle:
    config: AgentConfig
    prompt_md: str
    bundle_dir: Path
    config_path: Path
    prompt_path: Path

    @property
    def id(self) -> str:
        return self.config.id

    def render_prompt(
        self,
        variables: Optional[Mapping[str, Any]] = None,
        *,
        strict: bool = False,
    ) -> str:
        return render_prompt_template(self.prompt_md, variables, strict=strict)


def _format_pydantic_issues(agent_id: str, exc: ValidationError) -> List[ValidationIssue]:
    issues: List[ValidationIssue] = []
    for err in exc.errors():
        loc = ".".join(str(part) for part in err.get("loc") or ()) or "config"
        issues.append(
            ValidationIssue(
                code="SCHEMA_ERROR",
                field=loc,
                agent_id=agent_id,
                message=str(err.get("msg") or "Invalid schema value."),
            )
        )
    return issues


class AgentLoader:
    """
    Loads, validates, queries, and atomically persists hybrid `agents/<id>/{config.json,prompt.md}` bundles.
    """

    def __init__(
        self,
        agents_dir: Optional[Union[str, Path]] = None,
        *,
        builtin_seed_dir: Optional[Union[str, Path]] = None,
        auto_load: bool = True,
    ):
        self.agents_dir = Path(agents_dir).resolve() if agents_dir else DEFAULT_AGENTS_DIR.resolve()
        self.builtin_seed_dir = Path(builtin_seed_dir).resolve() if builtin_seed_dir else None
        self._lock = threading.RLock()
        self._bundles: Dict[str, AgentBundle] = {}
        self._builtin_snapshots: Dict[str, Tuple[str, str]] = {}
        if auto_load:
            self.load_all()

    def _read_bundle_from_dir(self, bundle_dir: Path) -> Tuple[Optional[AgentBundle], List[ValidationIssue]]:
        folder_id = bundle_dir.name
        issues: List[ValidationIssue] = []

        if not AGENT_ID_RE.match(folder_id):
            issues.append(
                ValidationIssue(
                    code="SCHEMA_ERROR",
                    field="id",
                    agent_id=folder_id,
                    message=f"Agent folder name '{folder_id}' must match {AGENT_ID_RE.pattern}.",
                )
            )
            return None, issues

        config_path = bundle_dir / "config.json"
        prompt_path = bundle_dir / "prompt.md"

        if not config_path.is_file():
            issues.append(
                ValidationIssue(
                    code="MISSING_FILE",
                    field="config.json",
                    agent_id=folder_id,
                    message=f"Missing required config.json in '{bundle_dir}'.",
                )
            )
        if not prompt_path.is_file():
            issues.append(
                ValidationIssue(
                    code="MISSING_FILE",
                    field="prompt.md",
                    agent_id=folder_id,
                    message=f"Missing required prompt.md in '{bundle_dir}'.",
                )
            )
        if issues:
            return None, issues

        try:
            raw_config = json.loads(config_path.read_text(encoding="utf-8"))
        except Exception as err:
            issues.append(
                ValidationIssue(
                    code="SCHEMA_ERROR",
                    field="config.json",
                    agent_id=folder_id,
                    message=f"Failed to parse JSON: {err}",
                )
            )
            return None, issues

        try:
            config = AgentConfig.model_validate(raw_config)
        except ValidationError as exc:
            return None, _format_pydantic_issues(folder_id, exc)

        prompt_md = prompt_path.read_text(encoding="utf-8")
        return (
            AgentBundle(
                config=config,
                prompt_md=prompt_md,
                bundle_dir=bundle_dir,
                config_path=config_path,
                prompt_path=prompt_path,
            ),
            [],
        )

    def load_all(self) -> Dict[str, AgentBundle]:
        """Scan `agents_dir`, validate every bundle and the global delegation DAG, and replace registry state."""
        with self._lock:
            self.agents_dir.mkdir(parents=True, exist_ok=True)
            loaded: Dict[str, AgentBundle] = {}
            parse_issues: List[ValidationIssue] = []

            for entry in sorted(self.agents_dir.iterdir(), key=lambda p: p.name):
                if entry.name.startswith(".") or entry.name.startswith("_"):
                    continue
                if not entry.is_dir():
                    continue
                try:
                    resolved = safe_join_and_resolve(self.agents_dir, entry.name, allow_nonexistent=False)
                except (PathTraversalError, InvalidPathError, ValueError, FileNotFoundError) as err:
                    parse_issues.append(
                        ValidationIssue(
                            code="INVALID_PATH",
                            field="id",
                            agent_id=entry.name,
                            message=str(err),
                        )
                    )
                    continue

                bundle, issues = self._read_bundle_from_dir(resolved)
                if issues:
                    parse_issues.extend(issues)
                elif bundle is not None:
                    loaded[entry.name] = bundle

            if parse_issues:
                raise AgentValidationError(parse_issues)

            validation_map = {aid: (b.config, b.prompt_md) for aid, b in loaded.items()}
            assert_valid_workspace(validation_map)

            self._bundles = loaded
            if not self._builtin_snapshots:
                for aid, b in loaded.items():
                    if b.config.is_builtin:
                        self._builtin_snapshots[aid] = (
                            b.config_path.read_text(encoding="utf-8"),
                            b.prompt_md,
                        )
            return dict(self._bundles)

    def list_bundles(self, *, enabled_only: bool = False) -> List[AgentBundle]:
        mode_rank = {"supervisor": 0, "worker": 1, "post_processor": 2}
        with self._lock:
            items = list(self._bundles.values())
            if enabled_only:
                items = [b for b in items if b.config.enabled]
            items.sort(
                key=lambda b: (
                    mode_rank.get(b.config.execution_mode, 1),
                    0 if b.config.id == "lead_orchestrator" else 1,
                    b.config.name.lower(),
                    b.config.id,
                )
            )
            return items

    def list_configs(self, *, enabled_only: bool = False) -> List[AgentConfig]:
        return [b.config for b in self.list_bundles(enabled_only=enabled_only)]

    def get(self, agent_id: str) -> Optional[AgentBundle]:
        with self._lock:
            return self._bundles.get(agent_id)

    def get_config_map(self) -> Dict[str, AgentConfig]:
        with self._lock:
            return {aid: b.config for aid, b in self._bundles.items()}

    def resolve(self, identifier: str, *, enabled_only: bool = True) -> Optional[AgentBundle]:
        """Resolve an agent bundle by exact id, name, or alias (case-insensitive)."""
        clean = (identifier or "").strip().lower()
        if not clean:
            return None
        bundles = self.list_bundles(enabled_only=enabled_only)

        for b in bundles:
            if b.config.id.lower() == clean:
                return b
        for b in bundles:
            if b.config.name.lower() == clean:
                return b
        for b in bundles:
            if any(alias.lower() == clean for alias in b.config.aliases):
                return b
        return None

    def get_lead_orchestrator(self) -> Optional[AgentBundle]:
        """Return the primary enabled supervisor bundle (`lead_orchestrator` if present, else first supervisor)."""
        with self._lock:
            primary = self._bundles.get("lead_orchestrator")
            if primary and primary.config.enabled:
                return primary
            for b in self._bundles.values():
                if b.config.enabled and b.config.execution_mode == "supervisor":
                    return b
            return None

    def get_post_processor(self, agent_id: str = "citation_verifier") -> Optional[AgentBundle]:
        """Return an enabled post-processor bundle by ID (or first enabled post_processor)."""
        with self._lock:
            exact = self._bundles.get(agent_id)
            if exact and exact.config.enabled:
                return exact
            for b in self._bundles.values():
                if b.config.enabled and b.config.execution_mode == "post_processor":
                    return b
            return None

    def validate_candidate(
        self,
        config_data: Union[AgentConfig, Mapping[str, Any]],
        prompt_md: str,
    ) -> Tuple[Optional[AgentConfig], List[ValidationIssue]]:
        """Dry-run validate a new or updated agent bundle against the full workspace graph."""
        raw_id = (
            config_data.id
            if isinstance(config_data, AgentConfig)
            else str(config_data.get("id") or "<unknown>")
        )
        try:
            candidate = (
                config_data
                if isinstance(config_data, AgentConfig)
                else AgentConfig.model_validate(config_data)
            )
        except ValidationError as exc:
            return None, _format_pydantic_issues(raw_id, exc)

        with self._lock:
            simulated: Dict[str, Tuple[AgentConfig, str]] = {
                aid: (b.config, b.prompt_md) for aid, b in self._bundles.items()
            }
            simulated[candidate.id] = (candidate, prompt_md)

        issues = validate_workspace_agents(simulated)
        return candidate, issues

    def save_agent_bundle(
        self,
        config_data: Union[AgentConfig, Mapping[str, Any]],
        prompt_md: str,
    ) -> AgentBundle:
        """
        Validate a candidate bundle against the entire workspace, write to a staging directory,
        re-validate staged disk bytes, and swap atomically with rollback on failure.
        """
        with self._lock:
            candidate, issues = self.validate_candidate(config_data, prompt_md)
            if issues or candidate is None:
                raise AgentValidationError(issues)

            self.agents_dir.mkdir(parents=True, exist_ok=True)
            try:
                target_dir = safe_join_and_resolve(self.agents_dir, candidate.id, allow_nonexistent=True)
            except (PathTraversalError, InvalidPathError, ValueError) as err:
                raise AgentValidationError(
                    [ValidationIssue(code="INVALID_PATH", field="id", agent_id=candidate.id, message=str(err))]
                ) from err

            nonce = uuid.uuid4().hex[:8]
            staging_dir = self.agents_dir / f".staging_{candidate.id}_{nonce}"
            backup_dir = self.agents_dir / f".backup_{candidate.id}_{nonce}"

            try:
                staging_dir.mkdir(parents=True, exist_ok=False)
                staged_cfg_path = staging_dir / "config.json"
                staged_prompt_path = staging_dir / "prompt.md"

                cfg_text = json.dumps(candidate.model_dump(mode="json"), indent=2) + "\n"
                staged_cfg_path.write_text(cfg_text, encoding="utf-8")
                staged_prompt_path.write_text(prompt_md, encoding="utf-8")

                # Re-read staged files from disk to verify written bytes before swap
                reloaded_cfg = AgentConfig.model_validate(json.loads(staged_cfg_path.read_text(encoding="utf-8")))
                reloaded_prompt = staged_prompt_path.read_text(encoding="utf-8")
                simulated = {aid: (b.config, b.prompt_md) for aid, b in self._bundles.items()}
                simulated[reloaded_cfg.id] = (reloaded_cfg, reloaded_prompt)
                assert_valid_workspace(simulated)

                had_existing = target_dir.exists()
                if had_existing:
                    os.replace(str(target_dir), str(backup_dir))
                try:
                    os.replace(str(staging_dir), str(target_dir))
                except Exception:
                    if had_existing and backup_dir.exists() and not target_dir.exists():
                        os.replace(str(backup_dir), str(target_dir))
                    raise

                if backup_dir.exists():
                    shutil.rmtree(backup_dir, ignore_errors=True)

                bundle = AgentBundle(
                    config=reloaded_cfg,
                    prompt_md=reloaded_prompt,
                    bundle_dir=target_dir,
                    config_path=target_dir / "config.json",
                    prompt_path=target_dir / "prompt.md",
                )
                self._bundles[reloaded_cfg.id] = bundle
                return bundle
            except Exception:
                if staging_dir.exists():
                    shutil.rmtree(staging_dir, ignore_errors=True)
                raise

    def delete_agent_bundle(self, agent_id: str, *, allow_builtin: bool = False) -> None:
        """
        Delete an agent bundle from disk and memory.
        Blocks deletion of built-in agents (unless `allow_builtin=True`) or any agent still referenced
        in another agent's `capabilities.allowed_subagents`.
        """
        with self._lock:
            bundle = self._bundles.get(agent_id)
            if bundle is None:
                raise KeyError(f"Agent '{agent_id}' not found.")

            if bundle.config.is_builtin and not allow_builtin:
                raise AgentValidationError(
                    [
                        ValidationIssue(
                            code="BUILTIN_PROTECTED",
                            field="is_builtin",
                            agent_id=agent_id,
                            message=f"Built-in agent '{agent_id}' cannot be deleted; disable it instead.",
                        )
                    ]
                )

            refs = find_referencing_agents(agent_id, self.get_config_map())
            if refs:
                raise AgentValidationError(
                    [
                        ValidationIssue(
                            code="SUBAGENT_DEPENDENCY",
                            field="capabilities.allowed_subagents",
                            agent_id=agent_id,
                            message=(
                                f"Cannot delete '{agent_id}' because it is referenced in allowed_subagents by: "
                                f"{', '.join(refs)}."
                            ),
                        )
                    ]
                )

            target_dir = safe_join_and_resolve(self.agents_dir, agent_id, allow_nonexistent=True)
            if target_dir.exists():
                shutil.rmtree(target_dir)
            self._bundles.pop(agent_id, None)

    def _collect_builtin_seeds(self) -> Dict[str, Tuple[str, str]]:
        """Locate clean built-in config/prompt payloads from seed dir, git HEAD, or startup snapshot."""
        seeds: Dict[str, Tuple[str, str]] = {}

        if self.builtin_seed_dir and self.builtin_seed_dir.is_dir():
            for entry in sorted(self.builtin_seed_dir.iterdir(), key=lambda p: p.name):
                if entry.name.startswith(".") or not entry.is_dir():
                    continue
                cfg_p = entry / "config.json"
                prm_p = entry / "prompt.md"
                if cfg_p.is_file() and prm_p.is_file():
                    try:
                        cfg = AgentConfig.model_validate(json.loads(cfg_p.read_text(encoding="utf-8")))
                        if cfg.is_builtin:
                            seeds[cfg.id] = (cfg_p.read_text(encoding="utf-8"), prm_p.read_text(encoding="utf-8"))
                    except Exception:
                        continue
            if seeds:
                return seeds

        # If running on the repo's default agents/ dir, try clean git HEAD copies first
        if self.agents_dir == DEFAULT_AGENTS_DIR.resolve():
            candidate_ids = set(self._builtin_snapshots.keys()) | {
                aid for aid, b in self._bundles.items() if b.config.is_builtin
            }
            for aid in sorted(candidate_ids):
                try:
                    cfg_proc = subprocess.run(
                        ["git", "show", f"HEAD:agents/{aid}/config.json"],
                        cwd=str(REPO_ROOT),
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        timeout=5,
                    )
                    prm_proc = subprocess.run(
                        ["git", "show", f"HEAD:agents/{aid}/prompt.md"],
                        cwd=str(REPO_ROOT),
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        timeout=5,
                    )
                    if cfg_proc.returncode == 0 and prm_proc.returncode == 0 and cfg_proc.stdout.strip():
                        seeds[aid] = (cfg_proc.stdout, prm_proc.stdout)
                except Exception:
                    continue
            if seeds:
                return seeds

        return dict(self._builtin_snapshots)

    def reset_builtin_agents(self) -> List[AgentBundle]:
        """
        Restore built-in agent bundles non-destructively while preserving all custom (`is_builtin: false`) agents.
        """
        with self._lock:
            seeds = self._collect_builtin_seeds()
            if not seeds:
                raise RuntimeError("No built-in agent seeds available to restore.")

            # Validate full workspace before writing any restored built-in
            simulated: Dict[str, Tuple[AgentConfig, str]] = {
                aid: (b.config, b.prompt_md)
                for aid, b in self._bundles.items()
                if not b.config.is_builtin
            }
            parsed_seeds: Dict[str, Tuple[AgentConfig, str]] = {}
            for aid, (cfg_text, prm_text) in seeds.items():
                cfg = AgentConfig.model_validate(json.loads(cfg_text))
                parsed_seeds[aid] = (cfg, prm_text)
                simulated[aid] = (cfg, prm_text)

            assert_valid_workspace(simulated)

            for aid, (cfg, prm_text) in parsed_seeds.items():
                self.save_agent_bundle(cfg, prm_text)

            return self.list_bundles()


AgentRegistry = AgentLoader

_default_loader: Optional[AgentLoader] = None
_default_loader_lock = threading.Lock()


def get_agent_loader() -> AgentLoader:
    """Return the process-wide default AgentLoader singleton (lazily initialized)."""
    global _default_loader
    with _default_loader_lock:
        if _default_loader is None:
            _default_loader = AgentLoader()
        return _default_loader
