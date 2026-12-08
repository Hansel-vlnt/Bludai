import json
import os
import re
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

# Default roles mapping file in backend directory
ROLES_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), ".bludai_roles.json")

DEFAULT_CHAT_MODEL = "ag/gemini-4-hydrogen"

PREFERRED_CHAT_MODELS: List[str] = [
    "ag/gemini-4-hydrogen",
    "ag/gemini-4-hydrogen-high",
    "ag/gemini-4-hydrogen-low",
    "ag/claude-sonnet-5-5",
    "oc/mimo-v2.6-flash-free",
    "ag/claude-sonnet-4-6",
]

CANONICAL_V2_ROLES = (
    "LeadAgent",
    "Researcher",
    "CodebaseExplorer",
    "Coder",
    "CodeReviewer",
    "Verifier",
)

LEGACY_V1_ROLE_MAP: Dict[str, str] = {
    "Supervisor": "LeadAgent",
    "Developer": "Coder",
    "Executor": "Coder",
    "Extractor": "Researcher",
}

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


def normalize_role_name(role: str) -> str:
    """Map legacy v1 role names (Supervisor/Developer/Executor/Extractor) to canonical v2 role names."""
    clean = str(role or "").strip()
    return LEGACY_V1_ROLE_MAP.get(clean, clean)


class ModelsManager:
    def __init__(self):
        self.roles: Dict[str, str] = self._load_roles()
        self._cached_models: List[str] = []
        self._cached_base_url: str = ""
        self._cache_timestamp: float = 0.0
        self._failure_timestamp: float = 0.0
        self.cache_ttl: float = 30.0  # Cache for 30 seconds
        self.failure_ttl: float = 10.0  # Brief negative cache when gateway is offline

    def _migrate_roles(self, raw_roles: Dict[str, Any]) -> tuple[Dict[str, str], bool]:
        """Migrate legacy v1 role keys to canonical v2 roles and prune deprecated dead models."""
        migrated: Dict[str, str] = {}
        changed = False

        # First pass: keep non-legacy keys with non-deprecated models
        for key, val in raw_roles.items():
            if not isinstance(key, str) or not isinstance(val, str):
                changed = True
                continue
            model_val = val.strip()
            if key in LEGACY_V1_ROLE_MAP:
                changed = True
                continue
            if not model_val or is_deprecated_model(model_val):
                changed = True
                continue
            migrated[key] = model_val

        # Second pass: migrate valid non-deprecated legacy keys when target v2 key is unset
        for legacy_key, v2_key in LEGACY_V1_ROLE_MAP.items():
            if legacy_key not in raw_roles:
                continue
            model_val = str(raw_roles.get(legacy_key) or "").strip()
            if model_val and not is_deprecated_model(model_val) and v2_key not in migrated:
                migrated[v2_key] = model_val

        return migrated, changed

    def _load_roles(self) -> Dict[str, str]:
        if os.path.exists(ROLES_FILE):
            try:
                with open(ROLES_FILE, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    migrated, changed = self._migrate_roles(raw)
                    if changed:
                        self.roles = migrated
                        self._save_roles()
                    return migrated
            except Exception as e:
                print(f"[ModelsManager] Failed to load roles from {ROLES_FILE}: {e}")
                return {}
        return {}

    def _save_roles(self):
        try:
            with open(ROLES_FILE, "w", encoding="utf-8") as f:
                json.dump(self.roles, f, indent=4)
        except Exception as e:
            print(f"[ModelsManager] Error saving roles: {e}")

    def _heal_roles_against_live_models(self, available: List[str]) -> None:
        """Remove stale role overrides pointing to models absent from live /v1/models."""
        if not available or not self.roles:
            return
        avail_set = set(available)
        cleaned = {
            role: model
            for role, model in self.roles.items()
            if model in avail_set and not is_deprecated_model(model)
        }
        if cleaned != self.roles:
            self.roles = cleaned
            self._save_roles()

    def invalidate_cache(self) -> None:
        """Clear cached model list and failure backoff (e.g. when router settings change)."""
        self._cached_models = []
        self._cache_timestamp = 0.0
        self._failure_timestamp = 0.0

    def get_model_for_role(self, role: str) -> str:
        """Returns the assigned model for a role, or falls back to best default model."""
        norm_role = normalize_role_name(role)
        assigned = self.roles.get(norm_role) or self.roles.get(role)
        if assigned and not is_deprecated_model(assigned):
            return assigned
        return self.get_best_default_model()

    def set_model_for_role(self, role: str, model_name: str):
        """Assigns a model to a canonical role (mapping legacy v1 role names to v2)."""
        norm_role = normalize_role_name(role)
        clean_model = (model_name or "").strip()
        if role in LEGACY_V1_ROLE_MAP and role in self.roles:
            self.roles.pop(role, None)
        if not clean_model or clean_model == "__default__":
            if norm_role in self.roles:
                self.roles.pop(norm_role, None)
            self._save_roles()
            return
        self.roles[norm_role] = clean_model
        self._save_roles()

    def clear_model_for_role(self, role: str):
        """Clears any explicit role model override so the role inherits subagent/default model."""
        norm_role = normalize_role_name(role)
        changed = False
        for key in {role, norm_role}:
            if key in self.roles:
                self.roles.pop(key, None)
                changed = True
        if changed:
            self._save_roles()

    def get_all_roles(self) -> Dict[str, str]:
        return dict(self.roles)

    def get_available_models(self, force_refresh: bool = False) -> List[str]:
        """Queries 9Router / configured proxy for available chat-capable models with caching."""
        from bludai.core.settings_manager import settings_manager

        base_url = settings_manager.get_base_url().rstrip("/")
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

            with urllib.request.urlopen(req, timeout=3.5) as response:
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
        Returns the best active chat model identifier.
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
