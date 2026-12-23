import inspect
import json
import os
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple
from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from rich.console import Console

# Load environment variables from backend/.env if it exists
load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), ".env"))

console = Console()

from bludai.core.settings_manager import normalize_local_url, settings_manager
from bludai.core.models_manager import models_manager

DEFAULT_9ROUTER_URL = "http://localhost:20128/v1"
DEFAULT_MODEL = os.environ.get("BLUDAI_MODEL", "ag/gemini-4-hydrogen")
DEFAULT_LLM_TIMEOUT = float(os.environ.get("BLUDAI_LLM_TIMEOUT", "60"))
DEFAULT_LLM_MAX_RETRIES = int(os.environ.get("BLUDAI_LLM_MAX_RETRIES", "1"))


def check_9router_status(url: str = None) -> bool:
    """Checks if the 9Router proxy is up and responding, using dynamic settings and auth if available."""
    try:
        base_url = normalize_local_url((url or settings_manager.get_base_url()).rstrip("/"))
        models_url = f"{base_url}/models"
        api_key = settings_manager.get_api_key()

        req = urllib.request.Request(
            models_url,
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
                return True
    except Exception:
        pass
    return False


def get_llm_client(
    role: Optional[str] = None,
    model_id: Optional[str] = None,
    temperature: Optional[float] = None,
    *,
    reasoning_effort: Optional[str] = None,
    timeout: Optional[float] = None,
    max_retries: Optional[int] = None,
):
    """
    Returns a ChatOpenAI instance configured for the local 9Router proxy
    or any custom OpenAI-compatible endpoint configured in Settings.
    Omits `temperature` when `None` so reasoning/effort models use upstream defaults.
    """
    if model_id:
        model_name = model_id
    elif role:
        model_name = models_manager.get_model_for_role(role)
    else:
        model_name = models_manager.get_best_default_model()

    api_key = settings_manager.get_api_key() or "dummy-9router-token"
    base_url = normalize_local_url(settings_manager.get_base_url())
    max_tokens = settings_manager.get_settings().get("max_tokens", 4096)

    kwargs: dict[str, Any] = {
        "model": model_name,
        "openai_api_key": api_key,
        "openai_api_base": base_url,
        "max_tokens": max_tokens,
        "timeout": float(timeout) if timeout is not None else DEFAULT_LLM_TIMEOUT,
        "max_retries": int(max_retries) if max_retries is not None else DEFAULT_LLM_MAX_RETRIES,
    }
    if temperature is not None:
        kwargs["temperature"] = temperature
    clean_effort = (reasoning_effort or "").strip() if isinstance(reasoning_effort, str) else ""
    if clean_effort:
        kwargs["reasoning_effort"] = clean_effort

    print(f"\n    [SYSTEM] Instantiating LLM for '{role or 'unknown'}' using model: {model_name}")
    return ChatOpenAI(**kwargs)


def _call_client_factory(
    factory: Callable[..., Any],
    *,
    role: Optional[str],
    model_id: str,
    temperature: Optional[float],
    reasoning_effort: Optional[str],
    timeout: Optional[float],
    max_retries: int,
) -> Any:
    """Invoke a client_factory, passing extended kwargs only when accepted by its signature."""
    kwargs: Dict[str, Any] = {
        "role": role,
        "model_id": model_id,
        "temperature": temperature,
    }
    optional: Dict[str, Any] = {
        "reasoning_effort": reasoning_effort,
        "timeout": timeout,
        "max_retries": max_retries,
    }
    inspect_target = getattr(factory, "side_effect", None)
    if not callable(inspect_target):
        inspect_target = factory
    try:
        sig = inspect.signature(inspect_target)
        has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
        for key, val in optional.items():
            if has_var_kw or key in sig.parameters:
                kwargs[key] = val
    except (TypeError, ValueError):
        kwargs.update(optional)
    return factory(**kwargs)


def invoke_with_fallback(
    messages: List[Any],
    *,
    role: Optional[str] = None,
    model_id: Optional[str] = None,
    fallback_model: Optional[str] = None,
    temperature: Optional[float] = None,
    reasoning_effort: Optional[str] = None,
    timeout: Optional[float] = None,
    max_retries_per_task: int = 1,
    tools: Optional[List[Any]] = None,
    client_factory: Optional[Callable[..., Any]] = None,
    runnable_cache: Optional[Dict[str, Any]] = None,
) -> Tuple[Any, str, bool]:
    """
    Invoke an LLM with bounded task-level retries and optional fallback model failover.
    Returns `(response, used_model_id, used_fallback)`.
    When `runnable_cache` is supplied, healthy primary runnables are reused across turns
    and discarded automatically on any error so retries build a fresh client.
    """
    factory = client_factory or get_llm_client
    primary_model = (model_id or "").strip() or (
        models_manager.get_model_for_role(role) if role else models_manager.get_best_default_model()
    )
    attempts = 1 + max(0, int(max_retries_per_task))
    last_err: Optional[Exception] = None
    cache_key = f"{primary_model}|{','.join(getattr(t, 'name', str(t)) for t in (tools or []))}"

    def _build_runnable(target_model: str) -> Any:
        llm = _call_client_factory(
            factory,
            role=role,
            model_id=target_model,
            temperature=temperature,
            reasoning_effort=reasoning_effort,
            timeout=timeout,
            max_retries=0,
        )
        return llm.bind_tools(tools) if tools else llm

    for attempt in range(attempts):
        try:
            if attempt == 0 and runnable_cache is not None and cache_key in runnable_cache:
                runnable = runnable_cache[cache_key]
            else:
                runnable = _build_runnable(primary_model)
            result = runnable.invoke(messages)
            if runnable_cache is not None:
                runnable_cache[cache_key] = runnable
            return result, primary_model, False
        except Exception as err:
            if runnable_cache is not None:
                runnable_cache.pop(cache_key, None)
            last_err = err

    clean_fallback = (fallback_model or "").strip()
    if clean_fallback and clean_fallback != primary_model:
        try:
            runnable = _build_runnable(clean_fallback)
            return runnable.invoke(messages), clean_fallback, True
        except Exception as fb_err:
            last_err = fb_err

    if last_err is not None:
        raise last_err
    raise RuntimeError(f"LLM invocation failed for role '{role or 'unknown'}'.")
