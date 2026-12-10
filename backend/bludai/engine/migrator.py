from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from bludai.core.models_manager import is_deprecated_model
from bludai.engine.guardrails import AgentValidationError, validate_prompt_placeholders
from bludai.engine.loader import DEFAULT_AGENTS_DIR, AgentLoader
from bludai.schemas.agent_config import AGENT_ID_RE, AgentConfig, CapabilitiesConfig, LLMConfig, UIConfig
from bludai.tools.registry import is_known_tool

BACKEND_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LEGACY_AGENTS_FILE = BACKEND_ROOT / ".bludai_agents.json"
DEFAULT_LEGACY_ROLES_FILE = BACKEND_ROOT / ".bludai_roles.json"
DEFAULT_MIGRATION_MARKER = BACKEND_ROOT / ".bludai_agents_migrated.json"

# Isolated one-time legacy v1 role/agent name mappings (kept strictly out of runtime code).
_LEGACY_V1_SPLIT_IDS = frozenset({"developer", "executor"})
_LEGACY_ROLE_TO_BUNDLE_ID = {
    "supervisor": "lead_orchestrator",
    "leadagent": "lead_orchestrator",
    "lead": "lead_orchestrator",
    "developer": "coder",
    "executor": "coder",
    "coder": "coder",
    "researcher": "researcher",
    "codebaseexplorer": "codebase_explorer",
    "explorer": "codebase_explorer",
    "codereviewer": "code_reviewer",
    "reviewer": "code_reviewer",
    "verifier": "citation_verifier",
    "citationverifier": "citation_verifier",
}


@dataclass
class MigrationReport:
    migrated: bool = False
    already_migrated: bool = False
    updated_models: Dict[str, str] = field(default_factory=dict)
    imported_custom_agents: List[str] = field(default_factory=list)
    skipped_items: List[str] = field(default_factory=list)
    marker_path: Optional[str] = None


def _slugify_agent_id(raw_id: str, fallback_name: str = "") -> str:
    candidate = re.sub(r"[^a-z0-9]+", "_", (raw_id or fallback_name or "custom_agent").strip().lower()).strip("_")
    if not candidate or not candidate[0].isalpha():
        candidate = f"agent_{candidate or 'custom'}"
    candidate = candidate[:52]
    if len(candidate) < 2:
        candidate = f"{candidate}_1"
    return candidate


def _resolve_target_bundle_id(loader: AgentLoader, raw_key: str) -> Optional[str]:
    clean = (raw_key or "").strip()
    if not clean:
        return None
    bundle = loader.resolve(clean, enabled_only=False)
    if bundle is not None:
        return bundle.id
    mapped = _LEGACY_ROLE_TO_BUNDLE_ID.get(clean.lower())
    if mapped and loader.get(mapped) is not None:
        return mapped
    return None


def migrate_legacy_configs(
    agents_dir: Optional[Union[str, Path]] = None,
    *,
    legacy_agents_file: Optional[Union[str, Path]] = None,
    legacy_roles_file: Optional[Union[str, Path]] = None,
    marker_file: Optional[Union[str, Path]] = None,
    force: bool = False,
) -> MigrationReport:
    """
    One-time idempotent importer from legacy `.bludai_agents.json` and `.bludai_roles.json`
    into hybrid `agents/<id>/{config.json,prompt.md}` bundles.
    Never embeds hardcoded agent defaults; operates strictly on existing bundles in `agents_dir`.
    """
    target_dir = Path(agents_dir).resolve() if agents_dir else DEFAULT_AGENTS_DIR.resolve()
    agents_json = Path(legacy_agents_file) if legacy_agents_file else DEFAULT_LEGACY_AGENTS_FILE
    roles_json = Path(legacy_roles_file) if legacy_roles_file else DEFAULT_LEGACY_ROLES_FILE
    marker = Path(marker_file) if marker_file else DEFAULT_MIGRATION_MARKER

    report = MigrationReport(marker_path=str(marker))
    if marker.exists() and not force:
        report.already_migrated = True
        return report

    if not agents_json.is_file() and not roles_json.is_file():
        return report

    loader = AgentLoader(agents_dir=target_dir, auto_load=True)
    changed = False

    # 1. Import per-role model pins from legacy .bludai_roles.json
    if roles_json.is_file():
        try:
            raw_roles = json.loads(roles_json.read_text(encoding="utf-8"))
        except Exception as err:
            raw_roles = {}
            report.skipped_items.append(f"roles_json parse error: {err}")

        if isinstance(raw_roles, dict):
            for role_key, model_val in raw_roles.items():
                model_str = str(model_val or "").strip()
                if not model_str or is_deprecated_model(model_str):
                    if model_str:
                        report.skipped_items.append(f"role:{role_key} deprecated model '{model_str}'")
                    continue
                target_id = _resolve_target_bundle_id(loader, str(role_key))
                if not target_id:
                    report.skipped_items.append(f"role:{role_key} unknown target")
                    continue
                bundle = loader.get(target_id)
                if bundle and not bundle.config.llm.model:
                    updated_cfg = bundle.config.model_copy(
                        update={"llm": bundle.config.llm.model_copy(update={"model": model_str})}
                    )
                    loader.save_agent_bundle(updated_cfg, bundle.prompt_md)
                    report.updated_models[target_id] = model_str
                    changed = True

    # 2. Import overrides & custom specialists from legacy .bludai_agents.json
    newly_imported_workers: List[str] = []
    if agents_json.is_file():
        try:
            raw_agents = json.loads(agents_json.read_text(encoding="utf-8"))
        except Exception as err:
            raw_agents = []
            report.skipped_items.append(f"agents_json parse error: {err}")

        if isinstance(raw_agents, list):
            for entry in raw_agents:
                if not isinstance(entry, dict):
                    continue
                raw_id = str(entry.get("id") or "").strip()
                raw_name = str(entry.get("name") or "").strip()
                model_str = str(entry.get("model") or "").strip()
                valid_model = "" if (not model_str or is_deprecated_model(model_str)) else model_str

                # Check if this legacy record maps to an existing shipped bundle
                existing_id = _resolve_target_bundle_id(loader, raw_id) or _resolve_target_bundle_id(loader, raw_name)
                if existing_id:
                    bundle = loader.get(existing_id)
                    if bundle is None:
                        continue
                    updates: Dict[str, Any] = {}
                    if valid_model and not bundle.config.llm.model:
                        updates["llm"] = bundle.config.llm.model_copy(update={"model": valid_model})
                        report.updated_models[existing_id] = valid_model
                    # Preserve explicit enabled=False only for exact ID matches (not v1 developer/executor aliases)
                    if raw_id.lower() == existing_id and "enabled" in entry and bool(entry["enabled"]) != bundle.config.enabled:
                        updates["enabled"] = bool(entry["enabled"])
                    if updates:
                        loader.save_agent_bundle(bundle.config.model_copy(update=updates), bundle.prompt_md)
                        changed = True
                    continue

                if raw_id.lower() in _LEGACY_V1_SPLIT_IDS:
                    continue

                # Custom user specialist: convert into a validated hybrid bundle
                slug = _slugify_agent_id(raw_id, raw_name)
                if not AGENT_ID_RE.match(slug) or loader.get(slug) is not None:
                    report.skipped_items.append(f"custom:{raw_id or raw_name} id conflict or invalid")
                    continue

                raw_tools = entry.get("tools") if isinstance(entry.get("tools"), list) else []
                clean_tools = [str(t).strip() for t in raw_tools if is_known_tool(str(t).strip())]
                prompt_text = str(entry.get("system_prompt") or "").strip() or (
                    f"You are {raw_name or slug}, a specialist agent in Bludai."
                )
                if validate_prompt_placeholders(slug, prompt_text):
                    # Neutralize unknown legacy braces only when migrating untrusted legacy text
                    prompt_text = prompt_text.replace("{{", "{ {").replace("}}", "} }")

                custom_cfg = AgentConfig(
                    id=slug,
                    name=raw_name or slug,
                    title=str(entry.get("title") or "").strip(),
                    description=str(entry.get("description") or "").strip(),
                    execution_mode="worker",
                    enabled=bool(entry.get("enabled", True)),
                    is_builtin=False,
                    ui=UIConfig(
                        icon=str(entry.get("icon") or "Bot").strip() or "Bot",
                        color=str(entry.get("color") or "#00E5FF").strip() or "#00E5FF",
                    ),
                    llm=LLMConfig(
                        provider="9router",
                        model=valid_model,
                        temperature=None,
                        reasoning_effort=None,
                        fallback_model=None,
                    ),
                    capabilities=CapabilitiesConfig(allowed_tools=clean_tools, allowed_subagents=[]),
                )
                try:
                    loader.save_agent_bundle(custom_cfg, prompt_text)
                    report.imported_custom_agents.append(slug)
                    if custom_cfg.enabled:
                        newly_imported_workers.append(slug)
                    changed = True
                except AgentValidationError as err:
                    report.skipped_items.append(f"custom:{slug} validation error: {err}")

    # Attach newly migrated enabled custom workers to lead_orchestrator so they remain delegatable
    if newly_imported_workers:
        lead = loader.get("lead_orchestrator")
        if lead is not None:
            merged_subs = list(dict.fromkeys(list(lead.config.capabilities.allowed_subagents) + newly_imported_workers))
            updated_lead = lead.config.model_copy(
                update={
                    "capabilities": lead.config.capabilities.model_copy(
                        update={"allowed_subagents": merged_subs}
                    )
                }
            )
            loader.save_agent_bundle(updated_lead, lead.prompt_md)

    report.migrated = changed
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(
        json.dumps(
            {
                "migrated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "updated_models": report.updated_models,
                "imported_custom_agents": report.imported_custom_agents,
                "skipped_items": report.skipped_items,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return report
