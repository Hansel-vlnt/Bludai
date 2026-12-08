import os
import json
import time
import urllib.request
from typing import Dict, Any, Optional

SETTINGS_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), ".bludai_settings.json")
ENV_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), ".env")

DEFAULT_SETTINGS: Dict[str, Any] = {
    "nine_router_base_url": "http://localhost:20128/v1",
    "default_model": "ag/gemini-4-hydrogen",
    "subagent_model": "",
    "default_temperature": 0.5,
    "max_tokens": 4096,
    "system_instructions": "You are Bludai, an elite autonomous AI software engineer and terminal assistant. Provide clean, modular, and robust code. Think step-by-step and maintain clarity. When reasoning through problems, formulating architectures, or planning solutions, wrap your preliminary thought process and internal monologue inside <think>...</think> tags before providing your final response.",
    "execution_mode": "supervised",  # "supervised" or "auto"
    "max_steps": 25,
    "show_thinking": True,
    "theme_accent": "cyan",          # "cyan", "green", "amber", "purple"
    "verify_citations": True,
    "max_parallel_subagents": 5,
    "default_subagent_budget": 8,
    "search_provider": "auto",       # "auto", "tavily", "brave", "searxng"
    "searxng_url": "",
}

from dotenv import load_dotenv


def mask_secret(value: Optional[str]) -> str:
    """Return a non-reversible masked preview of an API key or secret."""
    if not value:
        return ""
    clean = str(value).strip()
    if not clean:
        return ""
    if len(clean) <= 8:
        return "*" * len(clean)
    return f"{clean[:3]}...{clean[-4:]}"


def is_masked_secret(value: Optional[str]) -> bool:
    """Detect whether a client echoed back a previously masked secret string."""
    if not value:
        return False
    clean = str(value).strip()
    return ("..." in clean and len(clean) <= 16) or set(clean) == {"*"}

class SettingsManager:
    def __init__(self):
        if os.path.exists(ENV_FILE):
            load_dotenv(ENV_FILE, override=True)
        self.settings: Dict[str, Any] = self._load_settings()
        self.sync_env()

    def _load_settings(self) -> Dict[str, Any]:
        settings = dict(DEFAULT_SETTINGS)

        # Load from .bludai_settings.json if available (UI & model preferences only)
        healed = False
        if os.path.exists(SETTINGS_FILE):
            try:
                with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                    # Safety check: ensure no API keys are ever read from JSON
                    saved = {
                        k: v for k, v in saved.items()
                        if not k.endswith("api_key") and k != "api_key"
                    }
                    settings.update(saved)
            except Exception as e:
                print(f"[SettingsManager] Failed to load settings from {SETTINGS_FILE}: {e}")

            from bludai.core.models_manager import DEFAULT_CHAT_MODEL, is_deprecated_model

            if is_deprecated_model(settings.get("default_model")):
                settings["default_model"] = DEFAULT_CHAT_MODEL
                healed = True
            if is_deprecated_model(settings.get("subagent_model")):
                settings["subagent_model"] = ""
                healed = True

        if healed:
            self.settings = settings
            self.save_settings()

        return settings

    def save_settings(self) -> bool:
        try:
            # Strictly ensure no secrets exist in the saved dictionary
            safe_settings = {
                k: v for k, v in self.settings.items() 
                if not k.endswith("api_key") and k != "api_key"
            }
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(safe_settings, f, indent=2)
            self.sync_env()
            return True
        except Exception as e:
            print(f"[SettingsManager] Failed to save settings: {e}")
            return False

    def sync_env(self):
        """Ensures base URL and non-secret env vars are synchronized without altering API keys."""
        base_url = self.settings.get("nine_router_base_url", "http://localhost:20128/v1").strip()
        if base_url:
            os.environ["NINE_ROUTER_BASE_URL"] = base_url

        # Check if NINE_ROUTER_BASE_URL is in .env; if missing or changed, update it safely
        if os.path.exists(ENV_FILE):
            lines = []
            found_url = False
            with open(ENV_FILE, "r", encoding="utf-8") as f:
                for line in f:
                    if line.startswith("NINE_ROUTER_BASE_URL="):
                        lines.append(f'NINE_ROUTER_BASE_URL="{base_url}"\n')
                        found_url = True
                    else:
                        lines.append(line)
            if not found_url:
                lines.append(f'NINE_ROUTER_BASE_URL="{base_url}"\n')
            with open(ENV_FILE, "w", encoding="utf-8") as f:
                f.writelines(lines)

    def get_settings(self) -> Dict[str, Any]:
        return dict(self.settings)

    def update_settings(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        for k, v in updates.items():
            if k in DEFAULT_SETTINGS and not k.endswith("api_key"):
                self.settings[k] = v
        self.save_settings()
        return dict(self.settings)

    def _get_env_secret(self, *env_vars: str) -> str:
        """Reads a secret strictly from environment or backend/.env file."""
        if os.path.exists(ENV_FILE):
            load_dotenv(ENV_FILE, override=True)
        for var in env_vars:
            val = os.environ.get(var)
            if val:
                return val
        return ""

    def _set_env_secrets(self, pairs: Dict[str, str]) -> None:
        """Writes one or more secrets strictly to backend/.env and process environment."""
        cleaned: Dict[str, str] = {}
        for key, raw_val in pairs.items():
            val = str(raw_val).replace("\r", "").replace("\n", "").strip()
            cleaned[key] = val
            os.environ[key] = val

        lines = []
        found = set()
        if os.path.exists(ENV_FILE):
            with open(ENV_FILE, "r", encoding="utf-8") as f:
                for line in f:
                    matched_key = next((k for k in cleaned if line.startswith(f"{k}=")), None)
                    if matched_key is not None:
                        lines.append(f'{matched_key}="{cleaned[matched_key]}"\n')
                        found.add(matched_key)
                    else:
                        lines.append(line)

        for key, val in cleaned.items():
            if key not in found:
                lines.append(f'{key}="{val}"\n')

        with open(ENV_FILE, "w", encoding="utf-8") as f:
            f.writelines(lines)

    def get_api_key(self) -> str:
        """Reads 9Router API key strictly from environment or backend/.env file."""
        return self._get_env_secret("NINE_ROUTER_API_KEY", "OPENAI_API_KEY")

    def set_api_key(self, api_key: str):
        """Writes 9Router API key strictly to backend/.env file and updates process environment."""
        self._set_env_secrets({"NINE_ROUTER_API_KEY": api_key, "OPENAI_API_KEY": api_key})

    def get_tavily_api_key(self) -> str:
        """Reads optional TAVILY_API_KEY strictly from environment or backend/.env."""
        return self._get_env_secret("TAVILY_API_KEY")

    def set_tavily_api_key(self, api_key: str):
        """Writes optional TAVILY_API_KEY strictly to backend/.env."""
        self._set_env_secrets({"TAVILY_API_KEY": api_key})

    def get_brave_api_key(self) -> str:
        """Reads optional BRAVE_API_KEY strictly from environment or backend/.env."""
        return self._get_env_secret("BRAVE_API_KEY")

    def set_brave_api_key(self, api_key: str):
        """Writes optional BRAVE_API_KEY strictly to backend/.env."""
        self._set_env_secrets({"BRAVE_API_KEY": api_key})

    @staticmethod
    def mask_secret(value: Optional[str]) -> str:
        return mask_secret(value)

    def get_base_url(self) -> str:
        return self.settings.get("nine_router_base_url") or os.environ.get("NINE_ROUTER_BASE_URL", "http://localhost:20128/v1")

    def get_system_instructions(self) -> str:
        return self.settings.get("system_instructions", "").strip()

    def test_connection(self, base_url: Optional[str] = None, api_key: Optional[str] = None) -> Dict[str, Any]:
        target_url = (base_url or self.get_base_url()).rstrip("/") + "/models"
        key = api_key if api_key is not None else self.get_api_key()

        req = urllib.request.Request(target_url, method="GET")
        if key:
            req.add_header("Authorization", f"Bearer {key}")

        start_time = time.time()
        try:
            with urllib.request.urlopen(req, timeout=4.0) as response:
                latency_ms = int((time.time() - start_time) * 1000)
                if response.status == 200:
                    data = json.loads(response.read().decode("utf-8"))
                    models_count = len(data.get("data", []))
                    return {
                        "status": "success",
                        "latency_ms": latency_ms,
                        "models_found": models_count,
                        "message": f"Connected ({latency_ms}ms, {models_count} models found)"
                    }
                else:
                    return {
                        "status": "error",
                        "message": f"HTTP {response.status}: {response.reason}"
                    }
        except urllib.error.HTTPError as e:
            return {
                "status": "error",
                "message": f"HTTP Error {e.code}: {e.reason}"
            }
        except urllib.error.URLError as e:
            return {
                "status": "error",
                "message": f"Connection refused: {e.reason}"
            }
        except Exception as e:
            return {
                "status": "error",
                "message": str(e)
            }


    def test_model_inference(self, model: str, base_url: Optional[str] = None, api_key: Optional[str] = None) -> Dict[str, Any]:
        """Tests the actual connection by making a minimal chat completion request."""
        target_url = (base_url or self.get_base_url()).rstrip("/") + "/chat/completions"
        key = api_key if api_key is not None else self.get_api_key()

        payload = json.dumps({
            "model": model,
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 100
        }).encode('utf-8')

        req = urllib.request.Request(target_url, data=payload, method="POST")
        req.add_header("Content-Type", "application/json")
        if key:
            req.add_header("Authorization", f"Bearer {key}")

        start_time = time.time()
        try:
            with urllib.request.urlopen(req, timeout=20.0) as response:
                latency_ms = int((time.time() - start_time) * 1000)
                if response.status == 200:
                    raw_body = response.read().decode("utf-8")
                    clean_body = raw_body.replace("data: [DONE]", "").strip()
                    try:
                        data = json.loads(clean_body)
                        msg = data.get("choices", [{}])[0].get("message", {})
                        answer = msg.get("content") or msg.get("reasoning") or ""
                    except json.JSONDecodeError:
                        import re
                        matches = re.findall(r'"(?:content|reasoning)"\s*:\s*"([^"]*)"', clean_body)
                        if matches:
                            answer = "".join(matches).replace("\\n", "\n")
                        else:
                            lines_answers = []
                            for line in clean_body.splitlines():
                                line_str = line.strip()
                                if line_str.startswith("data:"):
                                    line_str = line_str[5:].strip()
                                if line_str and line_str != "[DONE]":
                                    try:
                                        chunk = json.loads(line_str)
                                        delta = (
                                            chunk.get("choices", [{}])[0].get("delta", {}).get("content") or
                                            chunk.get("choices", [{}])[0].get("delta", {}).get("reasoning") or
                                            chunk.get("choices", [{}])[0].get("message", {}).get("content")
                                        )
                                        if delta:
                                            lines_answers.append(delta)
                                    except Exception:
                                        pass
                            answer = "".join(lines_answers) if lines_answers else ("Raw: " + clean_body[:50])
                        
                    return {
                        "status": "success",
                        "latency_ms": latency_ms,
                        "message": f"Inference OK! ({latency_ms}ms) Response: {str(answer).strip()}"
                    }
                else:
                    return {
                        "status": "error",
                        "message": f"HTTP {response.status}: {response.reason}"
                    }
        except urllib.error.HTTPError as e:
            err_body = e.read().decode('utf-8', errors='ignore')
            return {
                "status": "error",
                "message": f"HTTP Error {e.code}: {e.reason} - {err_body}"
            }
        except Exception as e:
            return {
                "status": "error",
                "message": str(e)
            }

settings_manager = SettingsManager()

