from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Optional, Tuple

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import JSONResponse

from bludai.core.graph import recompile_graph
from bludai.core.path_sanitizer import InvalidPathError, PathTraversalError, safe_join_and_resolve
from bludai.engine.guardrails import ALLOWED_PROMPT_PLACEHOLDERS, AgentValidationError
from bludai.engine.loader import AgentBundle, AgentLoader, get_agent_loader
from bludai.engine.mcp_client import probe_agent_mcp_servers
from bludai.tools.registry import list_available_tools

router = APIRouter(prefix="/api", tags=["agents"])

_UI_META_KEYS = frozenset({"isNew", "is_system", "_from_bundle"})
_STRUCTURED_SECTIONS = ("ui", "llm", "planning_policy", "guardrails", "capabilities", "context_policy")


def _slugify_id(raw_name: str) -> str:
    candidate = re.sub(r"[^a-z0-9]+", "_", (raw_name or "custom_agent").strip().lower()).strip("_")
    if not candidate or not candidate[0].isalpha():
        candidate = f"agent_{candidate or 'custom'}"
    candidate = candidate[:52]
    if len(candidate) < 2:
        candidate = f"{candidate}_1"
    return candidate


def _unique_slug(loader: AgentLoader, raw_name: str) -> str:
    base = _slugify_id(raw_name)
    agent_id = base
    counter = 1
    while loader.get(agent_id) is not None:
        suffix = f"_{counter}"
        agent_id = f"{base[: 52 - len(suffix)]}{suffix}"
        counter += 1
    return agent_id


def serialize_bundle(bundle: AgentBundle) -> Dict[str, Any]:
    """
    Serialize an AgentBundle with full hybrid `AgentConfig` + `prompt_md` fields
    and backwards-compatible flat aliases (`system_prompt`, `model`, `temperature`, `tools`, `icon`, `color`, `is_system`).
    """
    cfg = bundle.config
    dumped = cfg.model_dump(mode="json")
    return {
        **dumped,
        "prompt_md": bundle.prompt_md,
        "system_prompt": bundle.prompt_md,
        "model": cfg.llm.model,
        "temperature": cfg.llm.temperature,
        "reasoning_effort": cfg.llm.reasoning_effort,
        "fallback_model": cfg.llm.fallback_model,
        "tools": list(cfg.capabilities.allowed_tools),
        "allowed_subagents": list(cfg.capabilities.allowed_subagents),
        "icon": cfg.ui.icon,
        "color": cfg.ui.color,
        "is_system": cfg.is_builtin,
    }


def _validation_error_response(issues: List[Dict[str, Any]], detail: Optional[str] = None) -> JSONResponse:
    summary = detail or f"Agent validation failed with {len(issues)} issue(s)."
    return JSONResponse(
        status_code=422,
        content={
            "valid": False,
            "detail": summary,
            "issues": issues,
        },
    )


def _merge_section(base: Dict[str, Any], section: str, patch: Mapping[str, Any]) -> None:
    existing = base.get(section)
    merged = dict(existing) if isinstance(existing, dict) else {}
    merged.update(patch)
    base[section] = merged


def _extract_config_and_prompt(
    payload: Mapping[str, Any],
    *,
    loader: AgentLoader,
    existing: Optional[AgentBundle] = None,
    forced_id: Optional[str] = None,
    auto_generate_id: bool = False,
) -> Tuple[Dict[str, Any], str]:
    """
    Normalize either canonical `{config, prompt_md}`, flat hybrid payloads, or legacy UI payloads
    into `(config_dict, prompt_md)` ready for `loader.validate_candidate()` / `save_agent_bundle()`.
    Explicitly preserves `null` values (e.g. `temperature: null`, `reasoning_effort: null`).
    """
    raw = dict(payload or {})

    # 1. Determine prompt_md (canonical `prompt_md` takes precedence over legacy `system_prompt`)
    if "prompt_md" in raw and raw["prompt_md"] is not None:
        prompt_md = str(raw["prompt_md"])
    elif "system_prompt" in raw and raw["system_prompt"] is not None:
        prompt_md = str(raw["system_prompt"])
    elif existing is not None:
        prompt_md = existing.prompt_md
    else:
        prompt_md = ""

    # 2. Canonical `{ "config": {...}, "prompt_md": "..." }` envelope
    if isinstance(raw.get("config"), dict):
        cfg_dict = dict(raw["config"])
        if existing is not None:
            base = existing.config.model_dump(mode="json")
            for key, val in cfg_dict.items():
                if key in _STRUCTURED_SECTIONS and isinstance(val, dict):
                    _merge_section(base, key, val)
                else:
                    base[key] = val
            cfg_dict = base
            cfg_dict["is_builtin"] = existing.config.is_builtin
        else:
            cfg_dict.setdefault("is_builtin", False)

        if forced_id is not None:
            cfg_dict["id"] = forced_id
        elif auto_generate_id and not str(cfg_dict.get("id") or "").strip():
            cfg_dict["id"] = _unique_slug(loader, str(cfg_dict.get("name") or "custom_agent"))
        return cfg_dict, prompt_md

    # 3. Flat / hybrid / partial-update payload
    cfg_dict = existing.config.model_dump(mode="json") if existing is not None else {"is_builtin": False}

    # Apply structured nested sections first when provided
    for section in _STRUCTURED_SECTIONS:
        if isinstance(raw.get(section), dict):
            _merge_section(cfg_dict, section, raw[section])

    # Apply top-level scalar/list config fields
    for top_key in ("id", "version", "name", "title", "description", "execution_mode", "aliases", "enabled"):
        if top_key in raw:
            cfg_dict[top_key] = raw[top_key]

    # Map flat compatibility fields ONLY when the nested section did not explicitly supply them
    llm_patch: Dict[str, Any] = {}
    nested_llm = raw.get("llm") if isinstance(raw.get("llm"), dict) else {}
    for llm_key in ("model", "temperature", "reasoning_effort", "fallback_model"):
        if llm_key in raw and llm_key not in nested_llm:
            val = raw[llm_key]
            llm_patch[llm_key] = None if (llm_key != "model" and val == "") else val
    if llm_patch:
        _merge_section(cfg_dict, "llm", llm_patch)

    ui_patch: Dict[str, Any] = {}
    nested_ui = raw.get("ui") if isinstance(raw.get("ui"), dict) else {}
    for ui_key in ("icon", "color"):
        if ui_key in raw and ui_key not in nested_ui and raw[ui_key] is not None:
            ui_patch[ui_key] = raw[ui_key]
    if ui_patch:
        _merge_section(cfg_dict, "ui", ui_patch)

    cap_patch: Dict[str, Any] = {}
    nested_cap = raw.get("capabilities") if isinstance(raw.get("capabilities"), dict) else {}
    if "tools" in raw and "allowed_tools" not in nested_cap and raw["tools"] is not None:
        cap_patch["allowed_tools"] = list(raw["tools"])
    if "allowed_subagents" in raw and "allowed_subagents" not in nested_cap and raw["allowed_subagents"] is not None:
        cap_patch["allowed_subagents"] = list(raw["allowed_subagents"])
    if "mcp_servers" in raw and "mcp_servers" not in nested_cap and raw["mcp_servers"] is not None:
        cap_patch["mcp_servers"] = list(raw["mcp_servers"])
    if cap_patch:
        _merge_section(cfg_dict, "capabilities", cap_patch)

    # Preserve unrecognized non-legacy keys so Pydantic `extra="forbid"` surfaces schema errors honestly
    known_flat_keys = {
        "config",
        "prompt_md",
        "system_prompt",
        "id",
        "version",
        "name",
        "title",
        "description",
        "execution_mode",
        "aliases",
        "enabled",
        "is_builtin",
        "model",
        "temperature",
        "reasoning_effort",
        "fallback_model",
        "icon",
        "color",
        "tools",
        "allowed_subagents",
        "mcp_servers",
        *_STRUCTURED_SECTIONS,
        *_UI_META_KEYS,
    }
    for key, val in raw.items():
        if key not in known_flat_keys:
            cfg_dict[key] = val

    if existing is not None:
        cfg_dict["is_builtin"] = existing.config.is_builtin
    else:
        cfg_dict["is_builtin"] = False

    if forced_id is not None:
        cfg_dict["id"] = forced_id
    elif auto_generate_id and not str(cfg_dict.get("id") or "").strip():
        cfg_dict["id"] = _unique_slug(loader, str(cfg_dict.get("name") or "custom_agent"))

    return cfg_dict, prompt_md


@router.get("/agents")
def list_agents(enabled_only: bool = False):
    loader = get_agent_loader()
    bundles = loader.list_bundles(enabled_only=enabled_only)
    return {
        "data": [serialize_bundle(b) for b in bundles],
        "allowed_placeholders": sorted(ALLOWED_PROMPT_PLACEHOLDERS),
    }


@router.post("/agents/validate")
def validate_agent(payload: Dict[str, Any] = Body(...)):
    """Dry-run validate a candidate agent config + prompt.md against the full workspace DAG without writing to disk."""
    loader = get_agent_loader()
    raw_id = None
    if isinstance(payload.get("config"), dict):
        raw_id = payload["config"].get("id")
    else:
        raw_id = payload.get("id")
    existing = loader.get(str(raw_id)) if raw_id else None

    cfg_dict, prompt_md = _extract_config_and_prompt(
        payload,
        loader=loader,
        existing=existing,
        auto_generate_id=False,
    )
    candidate, issues = loader.validate_candidate(cfg_dict, prompt_md)
    if issues or candidate is None:
        return _validation_error_response([issue.to_dict() for issue in issues])

    return {
        "valid": True,
        "issues": [],
        "config": candidate.model_dump(mode="json"),
    }


@router.post("/agents/reset")
def reset_builtin_agents():
    """Restore built-in agent bundles non-destructively while keeping custom agents untouched."""
    loader = get_agent_loader()
    try:
        bundles = loader.reset_builtin_agents()
    except AgentValidationError as err:
        return _validation_error_response(err.to_dict_list(), detail=str(err))
    except Exception as err:
        raise HTTPException(status_code=500, detail=str(err))
    recompile_graph()
    return {
        "status": "success",
        "data": [serialize_bundle(b) for b in bundles],
    }


@router.post("/agents")
def create_agent(payload: Dict[str, Any] = Body(...)):
    """Validate and atomically create a new custom agent bundle under `agents/<id>/`."""
    loader = get_agent_loader()
    cfg_dict, prompt_md = _extract_config_and_prompt(
        payload,
        loader=loader,
        existing=None,
        auto_generate_id=True,
    )
    target_id = str(cfg_dict.get("id") or "").strip()
    if target_id and loader.get(target_id) is not None:
        raise HTTPException(status_code=409, detail=f"Agent '{target_id}' already exists.")

    try:
        saved = loader.save_agent_bundle(cfg_dict, prompt_md)
    except AgentValidationError as err:
        return _validation_error_response(err.to_dict_list(), detail=str(err))

    recompile_graph()
    return {"status": "success", "data": serialize_bundle(saved)}


@router.get("/agents/{agent_id}")
def get_agent(agent_id: str):
    loader = get_agent_loader()
    bundle = loader.get(agent_id)
    if bundle is None:
        raise HTTPException(status_code=404, detail=f"Agent '{agent_id}' not found.")
    return {"data": serialize_bundle(bundle)}


@router.get("/agents/{agent_id}/mcp-status")
def get_agent_mcp_status(agent_id: str):
    """Read-only probe of configured MCP servers for an agent (never leaks env var values or secrets)."""
    loader = get_agent_loader()
    bundle = loader.get(agent_id)
    if bundle is None:
        raise HTTPException(status_code=404, detail=f"Agent '{agent_id}' not found.")
    return probe_agent_mcp_servers(bundle.id, bundle.config.capabilities.mcp_servers)


@router.get("/agents/{agent_id}/files")
def get_agent_files(agent_id: str):
    """Return raw `config.json` and `prompt.md` text for a configured agent bundle."""
    loader = get_agent_loader()
    bundle = loader.get(agent_id)
    if bundle is None:
        raise HTTPException(status_code=404, detail=f"Agent '{agent_id}' not found.")

    try:
        cfg_path = safe_join_and_resolve(bundle.bundle_dir, "config.json", allow_nonexistent=False)
        prm_path = safe_join_and_resolve(bundle.bundle_dir, "prompt.md", allow_nonexistent=False)
    except (PathTraversalError, InvalidPathError, ValueError, FileNotFoundError) as err:
        raise HTTPException(status_code=400, detail=f"Unable to read bundle files: {err}")

    return {
        "id": bundle.id,
        "config_path": f"agents/{bundle.id}/config.json",
        "prompt_path": f"agents/{bundle.id}/prompt.md",
        "config_json": cfg_path.read_text(encoding="utf-8"),
        "prompt_md": prm_path.read_text(encoding="utf-8"),
    }


@router.put("/agents/{agent_id}")
def update_agent(agent_id: str, payload: Dict[str, Any] = Body(...)):
    """Validate and atomically update an existing agent bundle (supports partial updates and `temperature: null`)."""
    loader = get_agent_loader()
    existing = loader.get(agent_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Agent '{agent_id}' not found.")

    cfg_dict, prompt_md = _extract_config_and_prompt(
        payload,
        loader=loader,
        existing=existing,
        forced_id=agent_id,
        auto_generate_id=False,
    )
    try:
        saved = loader.save_agent_bundle(cfg_dict, prompt_md)
    except AgentValidationError as err:
        return _validation_error_response(err.to_dict_list(), detail=str(err))

    recompile_graph()
    return {"status": "success", "data": serialize_bundle(saved)}


@router.delete("/agents/{agent_id}")
def delete_agent(agent_id: str):
    """Delete a custom agent bundle; blocks built-ins and agents still referenced in `allowed_subagents`."""
    loader = get_agent_loader()
    if loader.get(agent_id) is None:
        raise HTTPException(status_code=404, detail=f"Agent '{agent_id}' not found.")

    try:
        loader.delete_agent_bundle(agent_id)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Agent '{agent_id}' not found.")
    except AgentValidationError as err:
        return _validation_error_response(err.to_dict_list(), detail=str(err))

    recompile_graph()
    return {"status": "success", "id": agent_id}


@router.get("/tools")
def get_available_tools():
    """Return metadata for all registered tools including `privilege` classification."""
    return {"data": list_available_tools()}
