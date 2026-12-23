from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

DEFAULT_CHAT_MODEL = "ag/gemini-4-hydrogen"

PREFERRED_CHAT_MODELS: List[str] = [
    "ag/gemini-4-hydrogen",
    "ag/gemini-4-hydrogen-high",
    "ag/gemini-4-hydrogen-low",
    "ag/claude-sonnet-5-5",
    "oc/mimo-v2.6-flash-free",
    "ag/claude-sonnet-4-6",
]

_DEPRECATED_MODEL_RE = re.compile(r"^ag/gemini-3(?:\.\d+)?(?:-|$)", re.IGNORECASE)

_NON_CHAT_MODEL_RE = re.compile(
    r"(?:^|[/._:-])(?:nvclip|clip|parakeet|asr|stt|tts|whisper|fastpitch|tacotron2?|"
    r"riva-translate|llama-guard|shieldgemma|moderation|rerank(?:er)?|bge|e5|"
    r"dall-e|imagen|flux|minilm)(?:$|[/._:-])|"
    r"embed|nvclip|llama-guard|riva-translate|parakeet",
    re.IGNORECASE,
)

_NON_CHAT_META_TYPES = {
    "embedding",
    "embeddings",
    "audio",
    "tts",
    "stt",
    "asr",
    "moderation",
    "guard",
    "image",
    "rerank",
    "translation",
}


def is_deprecated_model(model_id: Optional[str]) -> bool:
    """Return True if model_id is a known retired shipped default (e.g. ag/gemini-3.8-flash)."""
    clean = str(model_id or "").strip()
    if not clean:
        return False
    return bool(_DEPRECATED_MODEL_RE.match(clean))


def is_chat_model(model_id: str, item_meta: Optional[Dict[str, Any]] = None) -> bool:
    """Filter out non-chat models (embeddings, ASR/STT, TTS, translation-only, guard/moderation, image gen)."""
    clean = str(model_id or "").strip()
    if not clean:
        return False

    if isinstance(item_meta, dict):
        for field in ("type", "mode", "model_type", "task"):
            val = str(item_meta.get(field) or "").strip().lower()
            if val in _NON_CHAT_META_TYPES:
                return False
        caps = item_meta.get("capabilities")
        if isinstance(caps, dict) and caps.get("chat") is False:
            return False

    return not bool(_NON_CHAT_MODEL_RE.search(clean))


def normalize_role_name(role: str, *, loader: Optional[Any] = None) -> str:
    """Resolve an agent ID, display name, or configured alias to its canonical AgentConfig.name."""
    clean = str(role or "").strip()
    if not clean:
        return ""
    try:
        active_loader = loader
        if active_loader is None:
            from bludai.engine.loader import get_agent_loader

            active_loader = get_agent_loader()
        bundle = active_loader.resolve(clean, enabled_only=False)
        if bundle is not None:
            return bundle.config.name
    except Exception:
        pass
    return clean


class ModelsManager:
    """
    Manages live 9Router model discovery, default model self-healing, and per-agent model pins.
    Per-agent model assignments are stored directly in `agents/<id>/config.json` via `AgentLoader`.
    """

    def __init__(self, loader: Optional[Any] = None):
        self._loader = loader
        self._extra_roles: Dict[str, str] = {}
        self._roles_override: Optional[Dict[str, str]] = None
        self._cached_models: List[str] = []
        self._cached_base_url: str = ""
        self._cache_timestamp: float = 0.0
        self._failure_timestamp: float = 0.0
        self.cache_ttl: float = 30.0
        self.failure_ttl: float = 10.0

    def _get_loader(self):
        if self._loader is not None:
            return self._loader
        from bludai.engine.loader import get_agent_loader

        return get_agent_loader()

    @property
    def roles(self) -> Dict[str, str]:
        """Compatibility view returning non-empty role -> model overrides across loaded agent bundles."""
        if self._roles_override is not None:
            return self._roles_override
        return self.get_all_roles()

    @roles.setter
    def roles(self, value: Optional[Dict[str, str]]) -> None:
        self._roles_override = dict(value) if value is not None else None

    @roles.deleter
    def roles(self) -> None:
        self._roles_override = None

    def _heal_roles_against_live_models(self, available: List[str]) -> bool:
        """Clear stale or deprecated per-agent model pins absent from live /v1/models."""
        if not available:
            return False
        avail_set = set(available)
        changed = False

        try:
            loader = self._get_loader()
            for bundle in loader.list_bundles(enabled_only=False):
                model_val = (bundle.config.llm.model or "").strip()
                if model_val and (model_val not in avail_set or is_deprecated_model(model_val)):
                    updated_cfg = bundle.config.model_copy(
                        update={"llm": bundle.config.llm.model_copy(update={"model": ""})}
                    )
                    loader.save_agent_bundle(updated_cfg, bundle.prompt_md)
                    changed = True
        except Exception:
            pass

        cleaned_extra = {
            r: m for r, m in self._extra_roles.items() if m in avail_set and not is_deprecated_model(m)
        }
        if cleaned_extra != self._extra_roles:
            self._extra_roles = cleaned_extra
            changed = True

        return changed

    def invalidate_cache(self) -> None:
        """Clear cached model list and failure backoff (e.g. when router settings change)."""
        self._cached_models = []
        self._cache_timestamp = 0.0
        self._failure_timestamp = 0.0

    def get_model_for_role(self, role: str) -> str:
        """Return the assigned model for an agent/role, or fall back to best default model."""
        clean = (role or "").strip()
        if not clean:
            return self.get_best_default_model()

        if self._roles_override is not None:
            norm = normalize_role_name(clean, loader=self._loader)
            assigned = self._roles_override.get(norm) or self._roles_override.get(clean)
            if assigned and not is_deprecated_model(assigned):
                return assigned

        try:
            bundle = self._get_loader().resolve(clean, enabled_only=False)
            if bundle is not None:
                model_val = (bundle.config.llm.model or "").strip()
                if model_val and not is_deprecated_model(model_val):
                    return model_val
        except Exception:
            pass

        extra = (self._extra_roles.get(clean) or "").strip()
        if extra and not is_deprecated_model(extra):
            return extra

        return self.get_best_default_model()

    def set_model_for_role(self, role: str, model_name: str) -> None:
        """Persist a model override on the matching `agents/<id>/config.json` bundle (or clear on default)."""
        clean_role = (role or "").strip()
        if not clean_role:
            return
        clean_model = (model_name or "").strip()
        target_model = "" if (not clean_model or clean_model == "__default__") else clean_model

        loader = self._get_loader()
        bundle = loader.resolve(clean_role, enabled_only=False)
        if bundle is not None:
            if bundle.config.llm.model != target_model:
                updated_cfg = bundle.config.model_copy(
                    update={"llm": bundle.config.llm.model_copy(update={"model": target_model})}
                )
                loader.save_agent_bundle(updated_cfg, bundle.prompt_md)
            return

        if not target_model:
            self._extra_roles.pop(clean_role, None)
        else:
            self._extra_roles[clean_role] = target_model

    def clear_model_for_role(self, role: str) -> None:
        """Clear any explicit model override so the agent inherits subagent/default model."""
        self.set_model_for_role(role, "")

    def get_all_roles(self) -> Dict[str, str]:
        """Return active explicit role -> model overrides across all loaded agent bundles."""
        if self._roles_override is not None:
            return dict(self._roles_override)

        result: Dict[str, str] = {}
        try:
            for bundle in self._get_loader().list_bundles(enabled_only=False):
                model_val = (bundle.config.llm.model or "").strip()
                if model_val and not is_deprecated_model(model_val):
                    result[bundle.config.name] = model_val
        except Exception:
            pass

        for role, model_val in self._extra_roles.items():
            if model_val and not is_deprecated_model(model_val) and role not in result:
                result[role] = model_val
        return result

    def get_available_models(self, force_refresh: bool = False) -> List[str]:
        """Query 9Router / configured proxy for available chat-capable models with caching."""
        from bludai.core.settings_manager import normalize_local_url, settings_manager

        base_url = normalize_local_url(settings_manager.get_base_url().rstrip("/"))
        if self._cached_base_url and self._cached_base_url != base_url:
            self.invalidate_cache()
        self._cached_base_url = base_url

        now = time.time()
        if not force_refresh:
            if self._cached_models and (now - self._cache_timestamp < self.cache_ttl):
                return list(self._cached_models)
            if self._failure_timestamp and (now - self._failure_timestamp < self.failure_ttl):
                return []

        url = f"{base_url}/models"
        api_key = settings_manager.get_api_key()

        try:
            req = urllib.request.Request(
                url,
                method="GET",
                headers={
                    "User-Agent": "Bludai-Client/1.0",
                    "Accept": "application/json",
                },
            )
            if api_key:
                req.add_header("Authorization", f"Bearer {api_key}")

            with urllib.request.urlopen(req, timeout=5.0) as response:
                if response.status == 200:
                    data = json.loads(response.read().decode("utf-8"))
                    raw_items: List[Any] = []

                    if isinstance(data, dict) and isinstance(data.get("data"), list):
                        raw_items = data["data"]
                    elif isinstance(data, list):
                        raw_items = data
                    elif isinstance(data, dict) and isinstance(data.get("models"), list):
                        raw_items = data["models"]

                    models: List[str] = []
                    seen = set()
                    for item in raw_items:
                        if isinstance(item, dict) and "id" in item:
                            mid = str(item["id"]).strip()
                            meta = item
                        elif isinstance(item, str):
                            mid = item.strip()
                            meta = None
                        else:
                            continue

                        if mid and mid not in seen and is_chat_model(mid, meta):
                            seen.add(mid)
                            models.append(mid)

                    if models:
                        self._cached_models = models
                        self._cache_timestamp = now
                        self._failure_timestamp = 0.0
                        self._heal_roles_against_live_models(models)
                        try:
                            from bludai.core.agent_manager import agent_manager

                            agent_manager.heal_models_against_live_models(models)
                        except Exception:
                            pass
                        return list(models)
        except Exception as e:
            print(f"[ModelsManager] Could not fetch models from {url}: {e}")

        self._cached_models = []
        self._cache_timestamp = 0.0
        self._failure_timestamp = now
        return []

    def get_best_default_model(self) -> str:
        """
        Return the best active chat model identifier.
        Validates configured default against live models; if invalid or deprecated,
        automatically selects the premier available model and synchronizes settings.
        """
        from bludai.core.settings_manager import settings_manager

        configured = (settings_manager.get_settings().get("default_model") or "").strip()
        available = self.get_available_models()

        if configured and not is_deprecated_model(configured) and configured in available:
            return configured

        if available:
            chosen = None
            for p in PREFERRED_CHAT_MODELS:
                if p in available:
                    chosen = p
                    break
            if not chosen:
                chosen = available[0]

            if chosen != configured:
                settings_manager.update_settings({"default_model": chosen})
            return chosen

        if configured and not is_deprecated_model(configured):
            return configured
        return DEFAULT_CHAT_MODEL


models_manager = ModelsManager()
