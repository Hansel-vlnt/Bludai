import os
import json
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, Any, Optional

SETTINGS_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), ".bludai_settings.json")
ENV_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), ".env")

DEFAULT_SETTINGS: Dict[str, Any] = {
    "nine_router_base_url": "http://localhost:20128/v1",
    "default_model": "ag/gemini-4-hydrogen",
    "subagent_model": "",
    "fallback_model": "",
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


_SENSITIVE_PATTERNS = (
    (re.compile(r"(?i)(authorization\s*:\s*)([^\r\n,;\"']+)"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(bearer\s+)([A-Za-z0-9._\-+/=]+)"), r"\1[REDACTED]"),
    (re.compile(r"(?i)((?:api[_-]?key|x-api-key|token|secret)\s*[:=]\s*['\"]?)([^\s'\",;{}]+)"), r"\1[REDACTED]"),
    (
        re.compile(
            r"\b(?:sk-[A-Za-z0-9_\-]{8,}|tvly-[A-Za-z0-9_\-]{8,}|BSA[A-Za-z0-9_\-]{8,}|AIza[A-Za-z0-9_\-]{12,}|gsk_[A-Za-z0-9_\-]{8,})\b"
        ),
        "[REDACTED]",
    ),
)


def sanitize_error_message(message: Any, secrets: Optional[list] = None, max_len: int = 200) -> str:
    """Collapse whitespace, strip any configured secrets/auth tokens, and cap length."""
    text = re.sub(r"\s+", " ", str(message or "")).strip()
    for secret in secrets or []:
        clean_secret = str(secret or "").strip()
        if len(clean_secret) >= 4:
            text = text.replace(clean_secret, "[REDACTED]")
    for pattern, repl in _SENSITIVE_PATTERNS:
        text = pattern.sub(repl, text)
    if len(text) > max_len:
        text = text[: max_len - 3].rstrip() + "..."
    return text


def normalize_local_url(url: str) -> str:
    """Rewrite http(s)://localhost to 127.0.0.1 to avoid Windows IPv6 ::1 loopback stalls."""
    raw = str(url or "").strip()
    if not raw:
        return raw
    try:
        parsed = urllib.parse.urlsplit(raw)
        if parsed.hostname and parsed.hostname.lower() == "localhost":
            auth = ""
            if parsed.username is not None:
                auth = parsed.username
                if parsed.password is not None:
                    auth += f":{parsed.password}"
                auth += "@"
            port = f":{parsed.port}" if parsed.port is not None else ""
            netloc = f"{auth}127.0.0.1{port}"
            return urllib.parse.urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))
    except ValueError:
        pass
    return raw


def _extract_http_error_detail(raw_body: str) -> str:
    clean = (raw_body or "").strip()
    if not clean:
        return ""
    try:
        parsed = json.loads(clean)
        if isinstance(parsed, dict):
            err = parsed.get("error")
            if isinstance(err, dict):
                msg = err.get("message") or err.get("type") or err.get("code")
                if msg:
                    return str(msg)
            elif isinstance(err, str) and err.strip():
                return err.strip()
            for field in ("detail", "message"):
                val = parsed.get(field)
                if isinstance(val, str) and val.strip():
                    return val.strip()
    except Exception:
        pass
    return clean


_TOOL_PROBE_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "echo_a",
            "description": "Echo a short token for channel A.",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "echo_b",
            "description": "Echo a short token for channel B.",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    },
]


def _extract_tool_call_names(clean_body: str) -> list:
    """Extract structured tool call names from a JSON or SSE chat-completion body."""
    names: list = []

    def _collect_from_list(tc_list: Any) -> None:
        if not isinstance(tc_list, list):
            return
        for tc in tc_list:
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function")
            if isinstance(fn, dict) and fn.get("name"):
                names.append(str(fn["name"]).strip())
            elif tc.get("name"):
                names.append(str(tc["name"]).strip())

    try:
        data = json.loads(clean_body)
        if isinstance(data, dict):
            choices = data.get("choices")
            if isinstance(choices, list) and choices and isinstance(choices[0], dict):
                msg = choices[0].get("message") or {}
                if isinstance(msg, dict):
                    _collect_from_list(msg.get("tool_calls"))
                    if not names and isinstance(msg.get("function_call"), dict) and msg["function_call"].get("name"):
                        names.append(str(msg["function_call"]["name"]).strip())
        return [n for n in names if n]
    except json.JSONDecodeError:
        pass

    # SSE chunk fallback: collect tool call names keyed by call index or id
    by_slot: Dict[Any, str] = {}
    for line in clean_body.splitlines():
        line_str = line.strip()
        if line_str.startswith("data:"):
            line_str = line_str[5:].strip()
        if not line_str or line_str == "[DONE]":
            continue
        try:
            chunk = json.loads(line_str)
        except Exception:
            continue
        choices = chunk.get("choices") if isinstance(chunk, dict) else None
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            continue
        c0 = choices[0]
        for container in (c0.get("delta") or {}, c0.get("message") or {}):
            if not isinstance(container, dict):
                continue
            tc_list = container.get("tool_calls")
            if isinstance(tc_list, list):
                for pos, tc in enumerate(tc_list):
                    if not isinstance(tc, dict):
                        continue
                    slot = tc.get("index") if tc.get("index") is not None else (tc.get("id") or pos)
                    fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                    t_name = str(fn.get("name") or tc.get("name") or "").strip()
                    if t_name:
                        by_slot[slot] = t_name
    return [v for _, v in sorted(by_slot.items(), key=lambda kv: str(kv[0])) if v]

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
            if is_deprecated_model(settings.get("fallback_model")):
                settings["fallback_model"] = ""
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
                if k in ("subagent_model", "fallback_model"):
                    v = str(v or "").strip()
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
        target_url = normalize_local_url((base_url or self.get_base_url()).rstrip("/")) + "/models"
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


    def _post_chat_completion(
        self,
        payload_obj: Dict[str, Any],
        *,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout: float = 15.0,
    ) -> tuple:
        """
        Send a raw POST /chat/completions request using normalized loopback URL and return
        (clean_body, http_status, latency_ms, error_message, known_secrets).
        """
        target_url = normalize_local_url((base_url or self.get_base_url()).rstrip("/")) + "/chat/completions"
        key = api_key if api_key is not None else self.get_api_key()
        known_secrets = [key, self.get_api_key(), self.get_tavily_api_key(), self.get_brave_api_key()]

        payload = json.dumps(payload_obj).encode("utf-8")
        req = urllib.request.Request(target_url, data=payload, method="POST")
        req.add_header("Content-Type", "application/json")
        if key:
            req.add_header("Authorization", f"Bearer {key}")

        start_time = time.time()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                latency_ms = int((time.time() - start_time) * 1000)
                http_status = int(getattr(response, "status", 200) or 200)
                if http_status != 200:
                    reason = getattr(response, "reason", "Unexpected status")
                    return (
                        "",
                        http_status,
                        latency_ms,
                        sanitize_error_message(f"HTTP {http_status}: {reason}", known_secrets),
                        known_secrets,
                    )
                raw_body = response.read().decode("utf-8", errors="replace")
                clean_body = raw_body.replace("data: [DONE]", "").strip()
                try:
                    parsed = json.loads(clean_body)
                    if isinstance(parsed, dict) and parsed.get("error"):
                        err_obj = parsed["error"]
                        err_detail = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                        err_code = (
                            err_obj.get("code")
                            if isinstance(err_obj, dict) and isinstance(err_obj.get("code"), int)
                            else http_status
                        )
                        return (
                            clean_body,
                            err_code,
                            latency_ms,
                            sanitize_error_message(err_detail or "Upstream error", known_secrets),
                            known_secrets,
                        )
                except json.JSONDecodeError:
                    pass
                return clean_body, http_status, latency_ms, None, known_secrets
        except urllib.error.HTTPError as e:
            latency_ms = int((time.time() - start_time) * 1000)
            try:
                err_body = e.read().decode("utf-8", errors="ignore")
            except Exception:
                err_body = ""
            detail = _extract_http_error_detail(err_body)
            raw_msg = f"HTTP {e.code}: {detail}" if detail else f"HTTP {e.code}: {e.reason}"
            return "", int(e.code), latency_ms, sanitize_error_message(raw_msg, known_secrets), known_secrets
        except (TimeoutError, socket.timeout):
            latency_ms = int((time.time() - start_time) * 1000)
            return "", None, latency_ms, f"Request timed out after {int(timeout)}s", known_secrets
        except urllib.error.URLError as e:
            latency_ms = int((time.time() - start_time) * 1000)
            reason = getattr(e, "reason", e)
            if isinstance(reason, (TimeoutError, socket.timeout)) or "timed out" in str(reason).lower():
                raw_msg = f"Request timed out after {int(timeout)}s"
            else:
                raw_msg = f"Connection failed: {reason}"
            return "", None, latency_ms, sanitize_error_message(raw_msg, known_secrets), known_secrets
        except Exception as e:
            latency_ms = int((time.time() - start_time) * 1000)
            return "", None, latency_ms, sanitize_error_message(str(e) or "Inference check failed", known_secrets), known_secrets

    def test_model_inference(
        self,
        model: str,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout: float = 15.0,
        max_tokens: int = 24,
    ) -> Dict[str, Any]:
        """Tests live model inference with a minimal chat completion ping."""
        clean_model = str(model or "").strip()
        clean_body, http_status, latency_ms, err_msg, known_secrets = self._post_chat_completion(
            {
                "model": clean_model,
                "messages": [{"role": "user", "content": "ping"}],
                "max_tokens": max_tokens,
            },
            base_url=base_url,
            api_key=api_key,
            timeout=timeout,
        )
        if err_msg is not None:
            return {
                "model": clean_model,
                "status": "error",
                "latency_ms": latency_ms,
                "http_status": http_status,
                "message": err_msg,
            }

        answer = ""
        try:
            data = json.loads(clean_body)
            choices = data.get("choices") if isinstance(data, dict) else None
            msg = (
                choices[0].get("message", {})
                if isinstance(choices, list) and choices and isinstance(choices[0], dict)
                else {}
            )
            answer = msg.get("content") or msg.get("reasoning_content") or msg.get("reasoning") or ""
        except json.JSONDecodeError:
            lines_answers = []
            for line in clean_body.splitlines():
                line_str = line.strip()
                if line_str.startswith("data:"):
                    line_str = line_str[5:].strip()
                if line_str and line_str != "[DONE]":
                    try:
                        chunk = json.loads(line_str)
                        c0 = (chunk.get("choices") or [{}])[0]
                        delta_obj = c0.get("delta") or {}
                        msg_obj = c0.get("message") or {}
                        delta = (
                            delta_obj.get("content")
                            or delta_obj.get("reasoning_content")
                            or delta_obj.get("reasoning")
                            or msg_obj.get("content")
                            or msg_obj.get("reasoning_content")
                        )
                        if delta:
                            lines_answers.append(str(delta))
                    except Exception:
                        pass
            if lines_answers:
                answer = "".join(lines_answers)
            else:
                matches = re.findall(r'"(?:content|reasoning_content|reasoning)"\s*:\s*"([^"]*)"', clean_body)
                answer = "".join(matches).replace("\\n", " ") if matches else ""

        snippet = sanitize_error_message(answer, known_secrets, max_len=80)
        msg_text = f"OK ({latency_ms}ms): {snippet}" if snippet else f"OK ({latency_ms}ms)"
        return {
            "model": clean_model,
            "status": "ok",
            "latency_ms": latency_ms,
            "http_status": http_status,
            "message": msg_text,
        }

    def test_model_tool_calling(
        self,
        model: str,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout: float = 20.0,
        max_tokens: int = 256,
    ) -> Dict[str, Any]:
        """Probe whether a model emits single or parallel native tool calls using two trivial echo tools."""
        clean_model = str(model or "").strip()
        clean_body, http_status, latency_ms, err_msg, known_secrets = self._post_chat_completion(
            {
                "model": clean_model,
                "messages": [
                    {
                        "role": "user",
                        "content": (
                            "Call BOTH tools `echo_a` (text='alpha') and `echo_b` (text='beta') "
                            "in parallel in this single response. Do not answer with plain text."
                        ),
                    }
                ],
                "tools": _TOOL_PROBE_TOOLS,
                "tool_choice": "auto",
                "max_tokens": max_tokens,
            },
            base_url=base_url,
            api_key=api_key,
            timeout=timeout,
        )
        if err_msg is not None:
            return {
                "model": clean_model,
                "status": "error",
                "supports_tools": False,
                "supports_parallel": False,
                "latency_ms": latency_ms,
                "http_status": http_status,
                "message": err_msg,
            }

        called_names = _extract_tool_call_names(clean_body)
        supports_tools = len(called_names) >= 1
        supports_parallel = len(called_names) >= 2

        if supports_parallel:
            msg_text = f"Parallel tools OK ({latency_ms}ms): {', '.join(called_names[:4])}"
        elif supports_tools:
            msg_text = f"Single tool OK ({latency_ms}ms): {called_names[0]}"
        else:
            msg_text = f"No tool calls returned ({latency_ms}ms)"

        return {
            "model": clean_model,
            "status": "ok",
            "supports_tools": supports_tools,
            "supports_parallel": supports_parallel,
            "latency_ms": latency_ms,
            "http_status": http_status,
            "message": sanitize_error_message(msg_text, known_secrets),
        }

settings_manager = SettingsManager()

