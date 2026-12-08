import copy
import json
import os
import re
from typing import Any, Dict, List, Optional

AGENTS_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), ".bludai_agents.json")

LEGACY_V1_DEFAULT_IDS = {"developer", "executor", "code_reviewer", "researcher"}

ROLE_ALIASES = {
    "developer": "Coder",
    "executor": "Coder",
    "explorer": "CodebaseExplorer",
    "reviewer": "CodeReviewer",
}

DEFAULT_AGENTS: List[Dict[str, Any]] = [
    {
        "id": "researcher",
        "name": "Researcher",
        "title": "Web Research & Documentation Specialist",
        "description": "Investigates live web sources, docs, releases, and benchmarks with broad-to-narrow search and returns cited summaries.",
        "system_prompt": (
            "You are the Researcher specialist of the Bludai multi-agent system.\n"
            "Investigate external web sources and technical documentation thoroughly using broad-to-narrow queries.\n\n"
            "Guidelines:\n"
            "1. Start with concise, broad `web_search` queries, then narrow in and inspect high-signal primary sources via `web_fetch`.\n"
            "2. Save lengthy raw extracts, comparisons, or tables with `write_artifact` and reference the `artifact://` path in your summary.\n"
            "3. Every factual claim in your final report must cite its exact URL retrieved during your tool calls.\n"
            "4. Return a compressed, high-signal report strictly matching the requested output format."
        ),
        "model": "",
        "temperature": 0.2,
        "tools": ["web_search", "web_fetch", "write_artifact", "read_artifact"],
        "enabled": True,
        "is_system": True,
        "icon": "Search",
        "color": "#a855f7",
    },
    {
        "id": "codebase_explorer",
        "name": "CodebaseExplorer",
        "title": "Codebase Cartographer & Architecture Tracer",
        "description": "Maps repository structure, traces symbols and data flows read-only, and returns exact file:line evidence.",
        "system_prompt": (
            "You are the CodebaseExplorer specialist of the Bludai multi-agent system.\n"
            "Explore the active project workspace read-only to answer structural, architectural, and implementation questions.\n\n"
            "Guidelines:\n"
            "1. Start broad with `list_dir` and `grep_search` (or `semantic_code_search`), then inspect targeted line ranges with `read_file(filepath, start_line, end_line)`.\n"
            "2. Cite exact workspace-relative `filepath:line` references for every symbol, route, or behavior you report.\n"
            "3. Save bulky inventories or call graphs via `write_artifact` and return a concise, structured summary."
        ),
        "model": "",
        "temperature": 0.1,
        "tools": ["list_dir", "grep_search", "read_file", "semantic_code_search", "write_artifact", "read_artifact"],
        "enabled": True,
        "is_system": True,
        "icon": "FolderSearch",
        "color": "#38bdf8",
    },
    {
        "id": "coder",
        "name": "Coder",
        "title": "Unified Implementation & Verification Engineer",
        "description": "Reads, implements, refactors code, and runs tests/builds in one coherent edit-and-verify loop.",
        "system_prompt": (
            "You are the Coder specialist of the Bludai multi-agent system.\n"
            "Implement code changes cleanly and verify them in the same loop using tests, linters, or compiler checks.\n\n"
            "Guidelines:\n"
            "1. Inspect relevant files first using `list_dir`, `grep_search`, and `read_file` before editing.\n"
            "2. Make minimal, surgical edits using `replace_content` or create new files with `create_file`.\n"
            "3. Verify your edits using `run_terminal_command` (e.g., compile checks, unit tests, or lint).\n"
            "4. Report exact modified file paths, verification command outcomes, and any remaining caveats."
        ),
        "model": "",
        "temperature": 0.2,
        "tools": [
            "list_dir",
            "grep_search",
            "read_file",
            "create_file",
            "replace_content",
            "run_terminal_command",
            "write_artifact",
            "read_artifact",
        ],
        "enabled": True,
        "is_system": True,
        "icon": "Code",
        "color": "#00E5FF",
    },
    {
        "id": "code_reviewer",
        "name": "CodeReviewer",
        "title": "Security, Correctness & Quality Auditor",
        "description": "Audits code read-only for security flaws, edge-case bugs, regressions, and architectural issues with file:line citations.",
        "system_prompt": (
            "You are the CodeReviewer specialist of the Bludai multi-agent system.\n"
            "Perform rigorous read-only security, correctness, and architecture audits.\n\n"
            "Guidelines:\n"
            "1. Use `list_dir`, `grep_search`, and `read_file` to trace real execution paths and trust boundaries.\n"
            "2. Prioritize concrete bugs, security flaws, race conditions, and missing edge-case guards over style nitpicks.\n"
            "3. Report each finding with severity (P0/P1/P2), exact `filepath:line`, reproduction reasoning, and a concrete fix.\n"
            "4. Save lengthy audit matrices via `write_artifact` when helpful and return a concise summary."
        ),
        "model": "",
        "temperature": 0.1,
        "tools": ["list_dir", "grep_search", "read_file", "write_artifact", "read_artifact"],
        "enabled": True,
        "is_system": True,
        "icon": "ShieldCheck",
        "color": "#f59e0b",
    },
]


class AgentManager:
    def __init__(self):
        self._agents: List[Dict[str, Any]] = self._load_agents()

    def _migrate_v1_agents(self, saved: List[Dict[str, Any]]) -> Optional[List[Dict[str, Any]]]:
        """Upgrade legacy v1 defaults (Developer/Executor) to v2 roster while preserving custom agents."""
        saved_by_id = {a.get("id"): a for a in saved if isinstance(a, dict)}
        has_legacy_split = "developer" in saved_by_id and "executor" in saved_by_id
        has_v2_defaults = "coder" in saved_by_id or "codebase_explorer" in saved_by_id
        if not (has_legacy_split and not has_v2_defaults):
            return None

        migrated_defaults = copy.deepcopy(DEFAULT_AGENTS)
        legacy_model_map = {
            "researcher": saved_by_id.get("researcher", {}).get("model", ""),
            "code_reviewer": saved_by_id.get("code_reviewer", {}).get("model", ""),
            "coder": saved_by_id.get("developer", {}).get("model", ""),
            "codebase_explorer": saved_by_id.get("developer", {}).get("model", ""),
        }
        for agent in migrated_defaults:
            inherited_model = legacy_model_map.get(agent["id"], "")
            if inherited_model and not self._is_stale_default_model(inherited_model):
                agent["model"] = inherited_model

        custom_agents = [
            a for a in saved
            if isinstance(a, dict) and a.get("id") not in LEGACY_V1_DEFAULT_IDS
        ]
        return migrated_defaults + custom_agents

    @staticmethod
    def _is_stale_default_model(model_id: Any) -> bool:
        from bludai.core.models_manager import is_deprecated_model
        return is_deprecated_model(model_id)

    def _heal_deprecated_models(self, agents_list: List[Dict[str, Any]]) -> bool:
        """Clear retired shipped default models (e.g. ag/gemini-3.8-flash) so agents inherit active defaults."""
        changed = False
        for agent in agents_list:
            if isinstance(agent, dict) and self._is_stale_default_model(agent.get("model")):
                agent["model"] = ""
                changed = True
        return changed

    def heal_models_against_live_models(self, available: List[str]) -> bool:
        """Clear stale per-agent model overrides absent from live /v1/models."""
        if not available:
            return False
        avail_set = set(available)
        changed = False
        for agent in self._agents:
            if not isinstance(agent, dict):
                continue
            model_val = (agent.get("model") or "").strip()
            if model_val and (model_val not in avail_set or self._is_stale_default_model(model_val)):
                agent["model"] = ""
                changed = True
        if changed:
            self._save_agents(self._agents)
        return changed

    def _load_agents(self) -> List[Dict[str, Any]]:
        if os.path.exists(AGENTS_FILE):
            try:
                with open(AGENTS_FILE, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                    if isinstance(saved, list) and len(saved) > 0:
                        migrated = self._migrate_v1_agents(saved)
                        if migrated is not None:
                            self._heal_deprecated_models(migrated)
                            self._save_agents(migrated)
                            return migrated
                        if self._heal_deprecated_models(saved):
                            self._save_agents(saved)
                        return saved
            except Exception as e:
                print(f"[AgentManager] Failed to load {AGENTS_FILE}: {e}")

        defaults = copy.deepcopy(DEFAULT_AGENTS)
        self._save_agents(defaults)
        return defaults

    def _save_agents(self, agents_list: List[Dict[str, Any]]):
        try:
            with open(AGENTS_FILE, "w", encoding="utf-8") as f:
                json.dump(agents_list, f, indent=2)
        except Exception as e:
            print(f"[AgentManager] Failed to save {AGENTS_FILE}: {e}")

    def get_all_agents(self) -> List[Dict[str, Any]]:
        """Returns all configured agents."""
        return list(self._agents)

    def get_enabled_agents(self) -> List[Dict[str, Any]]:
        """Returns only active/enabled worker agents."""
        return [a for a in self._agents if a.get("enabled", True)]

    def get_agent(self, agent_id: str) -> Optional[Dict[str, Any]]:
        """Finds an agent by its unique ID."""
        for a in self._agents:
            if a.get("id") == agent_id:
                return a
        return None

    def get_agent_by_name(self, name: str) -> Optional[Dict[str, Any]]:
        """Finds an agent by its display name (case-insensitive)."""
        target = (name or "").strip().lower()
        for a in self._agents:
            if a.get("name", "").strip().lower() == target:
                return a
        return None

    def resolve_agent(self, role_or_id: str) -> Optional[Dict[str, Any]]:
        """Resolve an enabled specialist by name, ID, or legacy alias (e.g. Developer/Executor -> Coder)."""
        raw = (role_or_id or "").strip()
        if not raw:
            return None
        low = raw.lower()
        enabled = self.get_enabled_agents()

        for a in enabled:
            if a.get("name", "").strip().lower() == low or a.get("id", "").strip().lower() == low:
                return a

        alias_target = ROLE_ALIASES.get(low)
        if alias_target:
            for a in enabled:
                if a.get("name", "").strip().lower() == alias_target.lower():
                    return a

        for a in enabled:
            aname = a.get("name", "").strip().lower()
            if aname and (aname in low or low in aname):
                return a

        return None

    def create_agent(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Validates and creates a new custom agent."""
        raw_name = str(data.get("name") or "CustomAgent").strip()
        clean_name = re.sub(r"[^a-zA-Z0-9_]", "", raw_name) or "CustomAgent"
        agent_id = str(data.get("id") or clean_name.lower())

        base_id = agent_id
        counter = 1
        while any(a.get("id") == agent_id for a in self._agents):
            agent_id = f"{base_id}_{counter}"
            counter += 1

        new_agent = {
            "id": agent_id,
            "name": clean_name,
            "title": str(data.get("title") or clean_name),
            "description": str(data.get("description") or f"Specialist handling {clean_name} tasks."),
            "system_prompt": str(data.get("system_prompt") or f"You are the {clean_name} specialist. Follow Lead Agent instructions."),
            "model": str(data.get("model") or ""),
            "temperature": float(data.get("temperature", 0.2)),
            "tools": list(data.get("tools") or ["list_dir", "grep_search", "read_file", "write_artifact", "read_artifact"]),
            "enabled": bool(data.get("enabled", True)),
            "is_system": False,
            "icon": str(data.get("icon") or "Bot"),
            "color": str(data.get("color") or "#38bdf8"),
        }

        self._agents.append(new_agent)
        self._save_agents(self._agents)
        return new_agent

    def update_agent(self, agent_id: str, updates: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Updates fields of an existing agent."""
        for a in self._agents:
            if a.get("id") == agent_id:
                for k in ["title", "description", "system_prompt", "model", "temperature", "tools", "enabled", "icon", "color"]:
                    if k in updates:
                        a[k] = updates[k]
                if not a.get("is_system") and "name" in updates:
                    clean_name = re.sub(r"[^a-zA-Z0-9_]", "", str(updates["name"]))
                    if clean_name:
                        a["name"] = clean_name
                self._save_agents(self._agents)
                return a
        return None

    def delete_agent(self, agent_id: str) -> bool:
        """Deletes a custom agent (prevents deleting core system agents)."""
        for i, a in enumerate(self._agents):
            if a.get("id") == agent_id:
                if a.get("is_system"):
                    a["enabled"] = False
                    self._save_agents(self._agents)
                    return True
                self._agents.pop(i)
                self._save_agents(self._agents)
                return True
        return False

    def reset_to_defaults(self) -> List[Dict[str, Any]]:
        """Restores factory default agents."""
        self._agents = copy.deepcopy(DEFAULT_AGENTS)
        self._save_agents(self._agents)
        return list(self._agents)


agent_manager = AgentManager()
