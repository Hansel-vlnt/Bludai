from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from bludai.engine.loader import AgentBundle, AgentLoader, get_agent_loader
from bludai.schemas.agent_config import (
    AGENT_ID_RE,
    AgentConfig,
    CapabilitiesConfig,
    LLMConfig,
    UIConfig,
)
from bludai.tools.registry import is_known_tool


def _slugify_agent_id(raw_id: str, fallback_name: str = "") -> str:
    candidate = re.sub(r"[^a-z0-9]+", "_", (raw_id or fallback_name or "custom_agent").strip().lower()).strip("_")
    if not candidate or not candidate[0].isalpha():
        candidate = f"agent_{candidate or 'custom'}"
    candidate = candidate[:52]
    if len(candidate) < 2:
        candidate = f"{candidate}_1"
    return candidate


def _bundle_to_dict(bundle: AgentBundle) -> Dict[str, Any]:
    """Serialize an AgentBundle into the legacy flat dict shape while exposing hybrid fields."""
    cfg = bundle.config
    return {
        "id": cfg.id,
        "name": cfg.name,
        "title": cfg.title,
        "description": cfg.description,
        "system_prompt": bundle.prompt_md,
        "model": cfg.llm.model,
        "temperature": cfg.llm.temperature,
        "reasoning_effort": cfg.llm.reasoning_effort,
        "fallback_model": cfg.llm.fallback_model,
        "tools": list(cfg.capabilities.allowed_tools),
        "allowed_subagents": list(cfg.capabilities.allowed_subagents),
        "execution_mode": cfg.execution_mode,
        "aliases": list(cfg.aliases),
        "enabled": cfg.enabled,
        "is_system": cfg.is_builtin,
        "is_builtin": cfg.is_builtin,
        "icon": cfg.ui.icon,
        "color": cfg.ui.color,
        "_from_bundle": True,
    }


class AgentManager:
    """
    Thin compatibility facade over `engine.loader.AgentLoader`.
    All agent definitions live in `agents/<id>/{config.json,prompt.md}` with zero hardcoded defaults.
    """

    def __init__(
        self,
        loader: Optional[AgentLoader] = None,
        *,
        agents_dir: Optional[Union[str, Path]] = None,
        builtin_seed_dir: Optional[Union[str, Path]] = None,
    ):
        if loader is not None:
            self._loader: Optional[AgentLoader] = loader
        elif agents_dir is not None:
            self._loader = AgentLoader(
                agents_dir=agents_dir,
                builtin_seed_dir=builtin_seed_dir,
                auto_load=True,
            )
        else:
            self._loader = None

    @property
    def loader(self) -> AgentLoader:
        if self._loader is None:
            return get_agent_loader()
        return self._loader

    def reload(self) -> List[Dict[str, Any]]:
        self.loader.load_all()
        return self.get_all_agents()

    def get_all_agents(self) -> List[Dict[str, Any]]:
        """Return all configured agents from `agents/`."""
        return [_bundle_to_dict(b) for b in self.loader.list_bundles(enabled_only=False)]

    def get_enabled_agents(self, *, workers_only: bool = False) -> List[Dict[str, Any]]:
        """Return enabled agents (optionally filtered to worker execution_mode)."""
        bundles = self.loader.list_bundles(enabled_only=True)
        if workers_only:
            bundles = [b for b in bundles if b.config.execution_mode == "worker"]
        return [_bundle_to_dict(b) for b in bundles]

    def get_agent(self, agent_id: str) -> Optional[Dict[str, Any]]:
        """Find an agent by its exact ID."""
        bundle = self.loader.get(agent_id)
        return _bundle_to_dict(bundle) if bundle is not None else None

    def get_agent_by_name(self, name: str) -> Optional[Dict[str, Any]]:
        """Find an agent by display name, ID, or alias (case-insensitive, including disabled)."""
        bundle = self.loader.resolve(name, enabled_only=False)
        return _bundle_to_dict(bundle) if bundle is not None else None

    def resolve_agent(self, role_or_id: str) -> Optional[Dict[str, Any]]:
        """Resolve an enabled agent by ID, name, or configured alias (e.g. Developer/Executor -> Coder)."""
        bundle = self.loader.resolve(role_or_id, enabled_only=True)
        return _bundle_to_dict(bundle) if bundle is not None else None

    def heal_models_against_live_models(self, available: List[str]) -> bool:
        """Clear stale or deprecated per-agent model overrides absent from live /v1/models."""
        if not available:
            return False
        from bludai.core.models_manager import is_deprecated_model

        avail_set = set(available)
        changed = False
        for bundle in self.loader.list_bundles(enabled_only=False):
            model_val = (bundle.config.llm.model or "").strip()
            if model_val and (model_val not in avail_set or is_deprecated_model(model_val)):
                updated_cfg = bundle.config.model_copy(
                    update={"llm": bundle.config.llm.model_copy(update={"model": ""})}
                )
                self.loader.save_agent_bundle(updated_cfg, bundle.prompt_md)
                changed = True
        return changed

    def create_agent(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Validate and persist a new custom agent bundle under `agents/<id>/`."""
        raw_name = str(data.get("name") or "CustomAgent").strip()
        clean_name = re.sub(r"[^a-zA-Z0-9_ -]", "", raw_name).strip() or "CustomAgent"
        base_id = _slugify_agent_id(str(data.get("id") or ""), clean_name)

        agent_id = base_id
        counter = 1
        while self.loader.get(agent_id) is not None:
            suffix = f"_{counter}"
            agent_id = f"{base_id[: 52 - len(suffix)]}{suffix}"
            counter += 1

        if not AGENT_ID_RE.match(agent_id):
            raise ValueError(f"Derived agent id '{agent_id}' is invalid.")

        raw_tools = data.get("tools")
        if raw_tools is None:
            tools_list = ["list_dir", "grep_search", "read_file", "write_artifact", "read_artifact"]
        else:
            tools_list = [str(t).strip() for t in raw_tools if is_known_tool(str(t).strip())]

        raw_temp = data.get("temperature")
        temperature = float(raw_temp) if raw_temp is not None and raw_temp != "" else None

        prompt_md = str(
            data.get("system_prompt")
            or f"You are {clean_name}, a specialist agent in Bludai. Follow task instructions carefully."
        ).strip()

        cfg = AgentConfig(
            id=agent_id,
            name=clean_name,
            title=str(data.get("title") or clean_name).strip(),
            description=str(data.get("description") or f"Specialist handling {clean_name} tasks.").strip(),
            execution_mode=data.get("execution_mode") or "worker",
            aliases=list(data.get("aliases") or []),
            enabled=bool(data.get("enabled", True)),
            is_builtin=False,
            ui=UIConfig(
                icon=str(data.get("icon") or "Bot").strip() or "Bot",
                color=str(data.get("color") or "#38bdf8").strip() or "#38bdf8",
            ),
            llm=LLMConfig(
                provider="9router",
                model=str(data.get("model") or "").strip(),
                temperature=temperature,
                reasoning_effort=data.get("reasoning_effort"),
                fallback_model=data.get("fallback_model"),
            ),
            capabilities=CapabilitiesConfig(
                allowed_tools=tools_list,
                allowed_subagents=list(data.get("allowed_subagents") or []),
            ),
        )
        saved = self.loader.save_agent_bundle(cfg, prompt_md)
        return _bundle_to_dict(saved)

    def update_agent(self, agent_id: str, updates: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Update an existing agent bundle and persist atomically."""
        bundle = self.loader.get(agent_id)
        if bundle is None:
            return None

        cfg = bundle.config
        cfg_updates: Dict[str, Any] = {}
        llm_updates: Dict[str, Any] = {}
        ui_updates: Dict[str, Any] = {}
        cap_updates: Dict[str, Any] = {}

        if "title" in updates:
            cfg_updates["title"] = str(updates["title"] or "").strip()
        if "description" in updates:
            cfg_updates["description"] = str(updates["description"] or "").strip()
        if "enabled" in updates:
            cfg_updates["enabled"] = bool(updates["enabled"])
        if "execution_mode" in updates and updates["execution_mode"] is not None:
            cfg_updates["execution_mode"] = updates["execution_mode"]
        if not cfg.is_builtin and "name" in updates:
            clean_name = re.sub(r"[^a-zA-Z0-9_ -]", "", str(updates["name"] or "")).strip()
            if clean_name:
                cfg_updates["name"] = clean_name

        if "model" in updates:
            llm_updates["model"] = str(updates["model"] or "").strip()
        if "temperature" in updates:
            raw_t = updates["temperature"]
            llm_updates["temperature"] = float(raw_t) if raw_t is not None and raw_t != "" else None
        if "reasoning_effort" in updates:
            llm_updates["reasoning_effort"] = updates["reasoning_effort"]
        if "fallback_model" in updates:
            llm_updates["fallback_model"] = updates["fallback_model"]
        if llm_updates:
            cfg_updates["llm"] = cfg.llm.model_copy(update=llm_updates)

        if "icon" in updates and updates["icon"]:
            ui_updates["icon"] = str(updates["icon"]).strip()
        if "color" in updates and updates["color"]:
            ui_updates["color"] = str(updates["color"]).strip()
        if ui_updates:
            cfg_updates["ui"] = cfg.ui.model_copy(update=ui_updates)

        if "tools" in updates and updates["tools"] is not None:
            cap_updates["allowed_tools"] = [str(t).strip() for t in updates["tools"] if str(t).strip()]
        if "allowed_subagents" in updates and updates["allowed_subagents"] is not None:
            cap_updates["allowed_subagents"] = [str(s).strip() for s in updates["allowed_subagents"] if str(s).strip()]
        if cap_updates:
            cfg_updates["capabilities"] = cfg.capabilities.model_copy(update=cap_updates)

        new_cfg = cfg.model_copy(update=cfg_updates) if cfg_updates else cfg
        new_prompt = str(updates["system_prompt"]) if "system_prompt" in updates and updates["system_prompt"] is not None else bundle.prompt_md
        saved = self.loader.save_agent_bundle(new_cfg, new_prompt)
        return _bundle_to_dict(saved)

    def delete_agent(self, agent_id: str) -> bool:
        """Delete a custom agent bundle, or disable a built-in bundle cleanly."""
        bundle = self.loader.get(agent_id)
        if bundle is None:
            return False
        if bundle.config.is_builtin:
            self.update_agent(agent_id, {"enabled": False})
            return True
        self.loader.delete_agent_bundle(agent_id)
        return True

    def reset_to_defaults(self) -> List[Dict[str, Any]]:
        """Restore built-in agent bundles non-destructively (preserving custom agents)."""
        self.loader.reset_builtin_agents()
        return self.get_all_agents()


agent_manager = AgentManager()
