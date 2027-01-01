import json
import os
import re
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional, Tuple

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.types import Command
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.concurrency import iterate_in_threadpool

# Ensure backend root is in path
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

# Load .env variables
load_dotenv(os.path.join(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")), ".env"))

from bludai.api.agents_router import router as agents_router
from bludai.core.agent_manager import agent_manager
from bludai.core.graph import recompile_graph
from bludai.core.memory import get_checkpointer
from bludai.core.models_manager import models_manager
from bludai.core.path_sanitizer import InvalidPathError, PathTraversalError, safe_join_and_resolve
from bludai.core.run_manager import approval_manager, run_manager
from bludai.core.session_manager import session_manager
from bludai.core.settings_manager import is_masked_secret, mask_secret, sanitize_error_message, settings_manager
from bludai.core.vector_store import vector_store
from bludai.core.workspace_manager import workspace_manager
from bludai.engine.runtime import (
    content_to_text as _content_to_text,
    dedupe_list as _dedupe_list,
    dedupe_sources as _dedupe_sources,
    extract_think_blocks,
)
from bludai.tools.artifact_tools import active_thread_id_ctx, get_thread_artifacts_dir
from bludai.tools.file_tools import MAX_READ_FILE_BYTES, is_binary_file

DEFAULT_CORS_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]
MAX_ATTACHED_FILES = 4
MAX_ATTACHED_CHARS = 8000
_FILE_MENTION_RE = re.compile(r"(?:^|(?<=\s))@([^\s,;\"'`()\[\]{}<>]+)")


def _get_cors_origins() -> List[str]:
    env_val = os.environ.get("BLUDAI_CORS_ORIGINS", "").strip()
    if env_val:
        parsed = [o.strip() for o in env_val.split(",") if o.strip()]
        if parsed:
            return parsed
    return list(DEFAULT_CORS_ORIGINS)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    from bludai.core.skills_manager import skills_manager
    skills_manager.load_all_skills()
    yield


app = FastAPI(title="Bludai API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_get_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(agents_router)


class ChatRequest(BaseModel):
    thread_id: str
    message: str
    mode: str = "role"
    lead_model: Optional[str] = None
    basic_model: Optional[str] = None
    temperature: Optional[float] = Field(default=None, ge=0.0, le=2.0)
    project_path: Optional[str] = None
    verify_citations: Optional[bool] = None

    @field_validator("temperature", mode="before")
    @classmethod
    def _normalize_nullable_temperature(cls, value: Any) -> Optional[float]:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return float(value)


class ResumeRequest(BaseModel):
    thread_id: str
    approved: bool
    reason: Optional[str] = None
    always_allow: bool = False
    scope: Optional[str] = None


class StopRequest(BaseModel):
    thread_id: str


class RoleAssignmentRequest(BaseModel):
    role: str
    model_name: str


class SettingsRequest(BaseModel):
    nine_router_api_key: Optional[str] = None
    nine_router_base_url: Optional[str] = None
    default_model: Optional[str] = None
    subagent_model: Optional[str] = None
    fallback_model: Optional[str] = None
    default_temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    system_instructions: Optional[str] = None
    execution_mode: Optional[str] = None
    max_steps: Optional[int] = None
    show_thinking: Optional[bool] = None
    theme_accent: Optional[str] = None
    verify_citations: Optional[bool] = None
    max_parallel_subagents: Optional[int] = None
    default_subagent_budget: Optional[int] = None
    search_provider: Optional[str] = None
    searxng_url: Optional[str] = None
    tavily_api_key: Optional[str] = None
    brave_api_key: Optional[str] = None


class TestConnectionRequest(BaseModel):
    base_url: Optional[str] = None
    api_key: Optional[str] = None


def _clean_model_id(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("model must be a non-empty string")
    clean = value.strip()
    if not clean:
        raise ValueError("model must not be empty")
    if len(clean) > 200:
        raise ValueError("model must be at most 200 characters")
    if any(ch in clean for ch in ("\r", "\n", "\x00")):
        raise ValueError("model contains invalid characters")
    return clean


class ModelTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str = Field(..., min_length=1, max_length=200)

    @field_validator("model", mode="before")
    @classmethod
    def _validate_model(cls, value: Any) -> str:
        return _clean_model_id(value)


class ModelBatchTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    models: List[str] = Field(..., min_length=1, max_length=10)

    @field_validator("models", mode="before")
    @classmethod
    def _validate_models(cls, value: Any) -> List[str]:
        if not isinstance(value, list) or not value:
            raise ValueError("models must be a non-empty list")
        cleaned: List[str] = []
        seen = set()
        for item in value:
            mid = _clean_model_id(item)
            if mid not in seen:
                seen.add(mid)
                cleaned.append(mid)
        if not cleaned:
            raise ValueError("models must contain at least one valid model id")
        if len(cleaned) > 10:
            raise ValueError("models supports at most 10 models per batch")
        return cleaned


class SessionUpdateRequest(BaseModel):
    title: Optional[str] = None
    mode: Optional[str] = None


class VectorIndexRequest(BaseModel):
    root_dir: Optional[str] = None


class WorkspaceSetRequest(BaseModel):
    path: str


class WorkspaceDeleteRequest(BaseModel):
    path: Optional[str] = None


# ---------------------------------------------------------------------------
# Helpers: Token Accounting, File Mentions, Settings Masking, Trace Assembly
# ---------------------------------------------------------------------------

def _get_recursion_limit() -> int:
    raw = settings_manager.get_settings().get("max_steps", 25)
    try:
        steps = int(raw)
    except (TypeError, ValueError):
        steps = 25
    return max(25, min(steps * 3, 150))


def _attach_masked_secrets(settings_dict: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(settings_dict)
    out["nine_router_api_key"] = mask_secret(settings_manager.get_api_key())
    out["tavily_api_key"] = mask_secret(settings_manager.get_tavily_api_key())
    out["brave_api_key"] = mask_secret(settings_manager.get_brave_api_key())
    return out


def expand_file_mentions(message: str, active_path: str) -> Tuple[str, List[str], List[str]]:
    """
    Safely resolve @relative/path mentions in a user prompt within active_path.
    Returns (expanded_message, attached_rel_paths, warnings).
    """
    if not message or "@" not in message or not active_path:
        return message, [], []

    seen = set()
    attached_blocks: List[str] = []
    attached_paths: List[str] = []
    warnings: List[str] = []

    for match in _FILE_MENTION_RE.finditer(message):
        raw_token = match.group(1).rstrip(".,;:!?")
        if not raw_token or raw_token in seen:
            continue
        seen.add(raw_token)

        looks_like_path = ("/" in raw_token or "\\" in raw_token or "." in raw_token or ":" in raw_token)

        try:
            resolved = safe_join_and_resolve(active_path, raw_token)
        except (PathTraversalError, InvalidPathError, ValueError):
            if looks_like_path:
                warnings.append(f"Ignored disallowed path mention '@{raw_token}'.")
            continue

        if not resolved.exists() or resolved.is_dir():
            if looks_like_path and not resolved.exists():
                warnings.append(f"File not found for mention '@{raw_token}'.")
            continue

        if len(attached_paths) >= MAX_ATTACHED_FILES:
            warnings.append(f"Skipped '@{raw_token}' (max {MAX_ATTACHED_FILES} attached files per message).")
            continue

        try:
            size = resolved.stat().st_size
        except OSError:
            continue

        if size > MAX_READ_FILE_BYTES:
            warnings.append(f"Skipped oversized file '@{raw_token}' ({size:,} bytes).")
            continue
        if is_binary_file(str(resolved)):
            warnings.append(f"Skipped binary file '@{raw_token}'.")
            continue

        try:
            content = resolved.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        rel_path = os.path.relpath(str(resolved), active_path).replace("\\", "/")
        if len(content) > MAX_ATTACHED_CHARS:
            snippet = content[:MAX_ATTACHED_CHARS] + f"\n... [Truncated at {MAX_ATTACHED_CHARS:,} chars]"
        else:
            snippet = content

        attached_paths.append(rel_path)
        attached_blocks.append(f"--- File: {rel_path} ---\n{snippet}")

    if not attached_blocks:
        return message, [], warnings

    expanded = message + "\n\n[Attached File Context]\n" + "\n\n".join(attached_blocks)
    return expanded, attached_paths, warnings


def _normalize_tokens_dict(raw: Any) -> Dict[str, int]:
    if not isinstance(raw, dict):
        return {"input": 0, "output": 0, "total": 0}
    inp = max(0, int(raw.get("input") or 0))
    out = max(0, int(raw.get("output") or 0))
    tot = max(0, int(raw.get("total") or (inp + out)))
    if tot == 0 and (inp > 0 or out > 0):
        tot = inp + out
    return {"input": inp, "output": out, "total": tot}


def extract_or_estimate_tokens(
    messages: List[Any],
    start_idx: int = 0,
    prompt_text: str = "",
    reply_text: str = "",
    subagent_tokens: Optional[List[Dict[str, int]]] = None,
    verifier_tokens: Optional[Dict[str, int]] = None,
) -> Dict[str, int]:
    input_tokens = 0
    output_tokens = 0
    has_verified_msg = False
    verifier_counted_in_messages = False
    for msg in messages[start_idx:]:
        if isinstance(msg, AIMessage):
            is_verified_msg = bool((getattr(msg, "additional_kwargs", None) or {}).get("verified"))
            if is_verified_msg:
                has_verified_msg = True
            usage = getattr(msg, "usage_metadata", None)
            if isinstance(usage, dict) and (usage.get("input_tokens") or usage.get("output_tokens")):
                input_tokens += int(usage.get("input_tokens") or 0)
                output_tokens += int(usage.get("output_tokens") or 0)
                if is_verified_msg:
                    verifier_counted_in_messages = True
            elif hasattr(msg, "response_metadata") and isinstance(msg.response_metadata, dict) and "token_usage" in msg.response_metadata:
                tu = msg.response_metadata["token_usage"] or {}
                t_in = int(tu.get("prompt_tokens") or 0)
                t_out = int(tu.get("completion_tokens") or 0)
                if t_in or t_out:
                    input_tokens += t_in
                    output_tokens += t_out
                    if is_verified_msg:
                        verifier_counted_in_messages = True

    # Fallback to character estimation (~4 chars/token) if provider omits token usage
    used_char_fallback = False
    if (input_tokens + output_tokens) == 0:
        used_char_fallback = True
        p_len = 0
        for msg in messages[:start_idx]:
            p_len += len(str(getattr(msg, "content", "")))
            if getattr(msg, "tool_calls", None):
                p_len += sum(len(str(tc)) for tc in msg.tool_calls)
        if p_len == 0:
            p_len = len(prompt_text)

        r_len = 0
        for msg in messages[start_idx:]:
            r_len += len(str(getattr(msg, "content", "")))
            if getattr(msg, "tool_calls", None):
                r_len += sum(len(str(tc)) for tc in msg.tool_calls)
        if r_len == 0:
            r_len = len(reply_text)

        input_tokens = max(1, p_len // 4)
        output_tokens = max(1, r_len // 4)

    for st in subagent_tokens or []:
        if isinstance(st, dict):
            st_in = int(st.get("input") or 0)
            st_out = int(st.get("output") or 0)
            st_total = int(st.get("total") or 0)
            if st_in == 0 and st_out == 0 and st_total > 0:
                input_tokens += st_total
            else:
                input_tokens += st_in
                output_tokens += st_out

    # Fold verifier tokens only when not already accounted for via verified AIMessage in messages
    if isinstance(verifier_tokens, dict):
        v_norm = _normalize_tokens_dict(verifier_tokens)
        already_accounted = verifier_counted_in_messages or (used_char_fallback and has_verified_msg)
        if v_norm["total"] > 0 and not already_accounted:
            if v_norm["input"] == 0 and v_norm["output"] == 0:
                input_tokens += v_norm["total"]
            else:
                input_tokens += v_norm["input"]
                output_tokens += v_norm["output"]

    return {"input": input_tokens, "output": output_tokens, "total": input_tokens + output_tokens}


class _ThinkStreamSplitter:
    """
    Stateful streaming splitter that routes <think>...</think> and <thinking>...</thinking>
    deltas to 'thought' while preserving fenced code blocks (```...```) and suppressing
    raw <tool_call> XML blocks from leaking into user-facing content.
    """

    _OPEN_TAGS = ("<think>", "<thinking>")
    _CLOSE_TAGS = ("</think>", "</thinking>")

    def __init__(self):
        self.in_think = False
        self.in_fence = False
        self.in_tool_xml = False
        self.buf = ""

    def _next_token_event(self, text: str) -> Optional[Tuple[int, str, int]]:
        low = text.lower()
        candidates: List[Tuple[int, str, int]] = []
        if not self.in_think and not self.in_tool_xml:
            fence_idx = text.find("```")
            if fence_idx != -1:
                candidates.append((fence_idx, "fence", 3))
        if not self.in_fence:
            if self.in_think:
                for tag in self._CLOSE_TAGS:
                    idx = low.find(tag)
                    if idx != -1:
                        candidates.append((idx, "close_think", len(tag)))
            elif self.in_tool_xml:
                idx = low.find("</tool_call>")
                if idx != -1:
                    candidates.append((idx, "close_tool", len("</tool_call>")))
            else:
                for tag in self._OPEN_TAGS:
                    idx = low.find(tag)
                    if idx != -1:
                        candidates.append((idx, "open_think", len(tag)))
                t_idx = low.find("<tool_call>")
                if t_idx != -1:
                    candidates.append((t_idx, "open_tool", len("<tool_call>")))
        if not candidates:
            return None
        candidates.sort(key=lambda item: item[0])
        return candidates[0]

    def _holdback_len(self, text: str) -> int:
        # Hold back trailing characters that could be the prefix of a marker tag
        markers = ["```", "<think>", "<thinking>", "</think>", "</thinking>", "<tool_call>", "</tool_call>"]
        low = text.lower()
        max_hold = 0
        for m in markers:
            limit = min(len(m) - 1, len(low))
            for k in range(limit, 0, -1):
                if low.endswith(m[:k]):
                    max_hold = max(max_hold, k)
                    break
        return max_hold

    def feed(self, chunk: str) -> List[Tuple[str, str]]:
        if not chunk:
            return []
        self.buf += chunk
        out: List[Tuple[str, str]] = []

        while self.buf:
            ev = self._next_token_event(self.buf)
            if ev is not None:
                idx, kind, length = ev
                before = self.buf[:idx]
                if before:
                    if self.in_think:
                        out.append(("thought", before))
                    elif not self.in_tool_xml:
                        out.append(("content", before))
                marker = self.buf[idx : idx + length]
                self.buf = self.buf[idx + length :]
                if kind == "fence":
                    self.in_fence = not self.in_fence
                    out.append(("content", marker))
                elif kind == "open_think":
                    self.in_think = True
                elif kind == "close_think":
                    self.in_think = False
                elif kind == "open_tool":
                    self.in_tool_xml = True
                elif kind == "close_tool":
                    self.in_tool_xml = False
                continue

            hold = self._holdback_len(self.buf)
            emit_part = self.buf[: len(self.buf) - hold] if hold else self.buf
            self.buf = self.buf[len(self.buf) - hold :] if hold else ""
            if emit_part:
                if self.in_think:
                    out.append(("thought", emit_part))
                elif not self.in_tool_xml:
                    out.append(("content", emit_part))
            break

        return out

    def flush(self) -> List[Tuple[str, str]]:
        if not self.buf:
            return []
        rem = self.buf
        self.buf = ""
        if self.in_think:
            return [("thought", rem)]
        if self.in_tool_xml:
            return []
        return [("content", rem)]


class _TurnTraceBuilder:
    """Assembles the canonical structured Thinking Trace for SSE done payload and SQLite persistence."""

    def __init__(self):
        self.plan: List[Dict[str, Any]] = []
        self.lead_thoughts: List[Dict[str, Any]] = []
        self._subagents: Dict[str, Dict[str, Any]] = {}
        self._subagent_order: List[str] = []
        self.verifier: Optional[Dict[str, Any]] = None

    def add_lead_thought(self, content: str) -> None:
        cleaned = (content or "").strip()
        if not cleaned:
            return
        if self.lead_thoughts and self.lead_thoughts[-1]["content"].strip() == cleaned:
            return
        self.lead_thoughts.append(
            {
                "id": f"lt_{len(self.lead_thoughts) + 1}",
                "content": cleaned,
                "timestamp": round(time.time(), 3),
            }
        )

    def _ensure_subagent(self, sid: str, role: str = "Specialist") -> Dict[str, Any]:
        if sid not in self._subagents:
            self._subagent_order.append(sid)
            self._subagents[sid] = {
                "subagent_id": sid,
                "role": role,
                "model": "",
                "objective": "",
                "status": "running",
                "budget": 0,
                "tools_used": 0,
                "thoughts": [],
                "tools": [],
                "artifacts": [],
                "sources": [],
                "tokens": {"input": 0, "output": 0, "total": 0},
            }
        return self._subagents[sid]

    def on_custom_event(self, payload: Dict[str, Any]) -> None:
        if not isinstance(payload, dict):
            return
        ev = payload.get("event")
        if ev == "plan_updated":
            steps = payload.get("steps")
            if isinstance(steps, list):
                self.plan = list(steps)
        elif ev == "lead_thought":
            self.add_lead_thought(str(payload.get("content") or payload.get("delta") or ""))
        elif ev == "subagent_start":
            sid = str(payload.get("subagent_id") or f"sub_{len(self._subagent_order) + 1}")
            sub = self._ensure_subagent(sid, str(payload.get("role") or "Specialist"))
            sub["role"] = str(payload.get("role") or sub["role"])
            sub["model"] = str(payload.get("model") or "")
            sub["objective"] = str(payload.get("objective") or "")
            sub["budget"] = int(payload.get("budget") or 0)
            sub["status"] = "running"
        elif ev == "subagent_thought":
            sid = str(payload.get("subagent_id") or "")
            if sid:
                sub = self._ensure_subagent(sid, str(payload.get("role") or "Specialist"))
                delta = str(payload.get("delta") or payload.get("content") or "").strip()
                if delta:
                    sub["thoughts"].append(delta)
        elif ev == "subagent_tool":
            sid = str(payload.get("subagent_id") or "")
            if sid:
                sub = self._ensure_subagent(sid, str(payload.get("role") or "Specialist"))
                tc_id = str(payload.get("tool_call_id") or f"tool_{len(sub['tools']) + 1}")
                tool_name = str(payload.get("tool") or "tool")
                status = str(payload.get("status") or "running")
                if status not in ("running", "completed", "error"):
                    status = "completed" if status == "done" else "running"
                preview = str(payload.get("preview") or "")
                existing = next((t for t in sub["tools"] if t.get("id") == tc_id), None)
                if existing is not None:
                    existing["status"] = status
                    if preview:
                        existing["preview"] = preview
                else:
                    sub["tools"].append(
                        {
                            "id": tc_id,
                            "name": tool_name,
                            "status": status,
                            "preview": preview,
                        }
                    )
                if payload.get("tools_used") is not None:
                    sub["tools_used"] = int(payload["tools_used"])
                if payload.get("budget") is not None:
                    sub["budget"] = int(payload["budget"])
        elif ev == "subagent_done":
            sid = str(payload.get("subagent_id") or "")
            if sid:
                sub = self._ensure_subagent(sid, str(payload.get("role") or "Specialist"))
                sub["status"] = str(payload.get("status") or "completed")
                if payload.get("tools_used") is not None:
                    sub["tools_used"] = int(payload["tools_used"])
                if payload.get("budget") is not None:
                    sub["budget"] = int(payload["budget"])
                if isinstance(payload.get("tokens"), dict):
                    sub["tokens"] = dict(payload["tokens"])
                if isinstance(payload.get("artifacts"), list):
                    sub["artifacts"] = list(payload["artifacts"])
                if isinstance(payload.get("sources"), list):
                    sub["sources"] = list(payload["sources"])
        elif ev == "verifier_start":
            self.verifier = {
                "status": "running",
                "sources_checked": int(payload.get("sources_count") or 0),
                "summary": "",
                "tokens": {"input": 0, "output": 0, "total": 0},
            }
        elif ev == "verifier_done":
            self.verifier = {
                "status": str(payload.get("status") or "completed"),
                "sources_checked": int(payload.get("sources_checked") or 0),
                "summary": str(payload.get("summary") or ""),
                "tokens": _normalize_tokens_dict(payload.get("tokens")),
            }

    def mark_cancelled(self) -> None:
        for sid in self._subagent_order:
            sub = self._subagents[sid]
            if sub.get("status") == "running":
                sub["status"] = "cancelled"
            for tool in sub.get("tools") or []:
                if isinstance(tool, dict) and tool.get("status") == "running":
                    tool["status"] = "cancelled"
        if isinstance(self.verifier, dict) and self.verifier.get("status") == "running":
            self.verifier["status"] = "skipped"

    def verifier_tokens(self) -> Optional[Dict[str, int]]:
        if isinstance(self.verifier, dict) and isinstance(self.verifier.get("tokens"), dict):
            return _normalize_tokens_dict(self.verifier["tokens"])
        return None

    def accumulated_subagent_tokens(self) -> List[Dict[str, int]]:
        collected: List[Dict[str, int]] = []
        for sid in self._subagent_order:
            tok = self._subagents[sid].get("tokens")
            if isinstance(tok, dict):
                inp = int(tok.get("input") or 0)
                out = int(tok.get("output") or 0)
                tot = int(tok.get("total") or (inp + out))
                if tot > 0 or inp > 0 or out > 0:
                    collected.append({"input": inp, "output": out, "total": tot})
        return collected

    def build(self) -> Optional[Dict[str, Any]]:
        subagents_list = [self._subagents[sid] for sid in self._subagent_order]
        if not self.plan and not self.lead_thoughts and not subagents_list and self.verifier is None:
            return None
        return {
            "plan": list(self.plan),
            "lead_thoughts": list(self.lead_thoughts),
            "subagents": subagents_list,
            "verifier": dict(self.verifier) if self.verifier is not None else None,
        }


def trace_to_legacy_thinking(trace: Optional[Dict[str, Any]]) -> Optional[str]:
    """Render a clean backwards-compatible thinking string from a structured trace, or None if empty."""
    if not trace:
        return None
    blocks: List[str] = []
    for lt in trace.get("lead_thoughts") or []:
        c = str(lt.get("content") or "").strip()
        if c:
            blocks.append(f"⚡ **Thinking · LeadAgent**:\n{c}")
    for sub in trace.get("subagents") or []:
        role = sub.get("role") or "Specialist"
        obj = sub.get("objective") or ""
        status = sub.get("status") or "completed"
        header = f"⚡ **Thinking · {role}** ({status}):"
        body_lines = [f"Objective: {obj}"] if obj else []
        for th in sub.get("thoughts") or []:
            body_lines.append(str(th))
        blocks.append(header + ("\n" + "\n".join(body_lines) if body_lines else ""))
        for tool in sub.get("tools") or []:
            tname = tool.get("name") or "tool"
            preview = str(tool.get("preview") or "")[:200]
            blocks.append(f"🔧 **Tool executed ({tname})**:\n```\n{preview}\n```")
    ver = trace.get("verifier")
    if isinstance(ver, dict) and ver.get("summary"):
        blocks.append(f"⚡ **Thinking · Verifier**:\n{ver['summary']}")
    return "\n\n---\n\n".join(blocks) if blocks else None


def _collect_subagent_tokens(
    channel_values: Dict[str, Any],
    initial_subagent_token_count: int,
    trace_builder: _TurnTraceBuilder,
) -> List[Dict[str, int]]:
    """
    Return accumulated subagent token records for the current turn, falling back to
    custom-event subagent_done totals when cancellation exits before checkpointer commit.
    """
    all_sub_tokens = channel_values.get("subagent_tokens") or []
    state_sub_tokens = [dict(t) for t in all_sub_tokens[initial_subagent_token_count:] if isinstance(t, dict)]
    trace_sub_tokens = trace_builder.accumulated_subagent_tokens()

    def _sum_tokens(items: List[Dict[str, int]]) -> int:
        total = 0
        for item in items:
            inp = int(item.get("input") or 0)
            out = int(item.get("output") or 0)
            total += int(item.get("total") or (inp + out))
        return total

    return trace_sub_tokens if _sum_tokens(trace_sub_tokens) > _sum_tokens(state_sub_tokens) else state_sub_tokens


def _sse_line(payload: Dict[str, Any]) -> str:
    return f"data: {json.dumps(payload)}\n\n"


def _prepare_chat_inputs(
    req: ChatRequest,
    active_path: str,
) -> Tuple[Dict[str, Any], str, List[str]]:
    expanded_msg, attached_paths, warnings = expand_file_mentions(req.message, active_path)
    lead_model = (req.lead_model or req.basic_model or "").strip() or None
    verify_citations = req.verify_citations
    if verify_citations is None:
        verify_citations = bool(settings_manager.get_settings().get("verify_citations", True))

    human_msg = HumanMessage(
        content=expanded_msg,
        additional_kwargs={"raw_user_message": req.message},
    )
    inputs: Dict[str, Any] = {
        "messages": [human_msg],
        "temperature": req.temperature,
        "lead_model": lead_model,
        "verify_citations": verify_citations,
        "project_path": active_path,
        "project_name": os.path.basename(active_path) or active_path,
        "project_rules": workspace_manager.scan_project_rules(active_path),
    }
    if attached_paths:
        inputs["collected_sources"] = [
            {"type": "file", "ref": rel_path, "title": os.path.basename(rel_path) or rel_path}
            for rel_path in attached_paths
        ]
    return inputs, expanded_msg, warnings


def _stream_graph_events(
    *,
    thread_id: str,
    graph_input: Any,
    active_path: str,
    user_message_for_trace: str,
    turn_index: int,
    initial_msg_count: int,
    initial_subagent_token_count: int,
    start_time: float,
    status_banner: str,
    mention_warnings: Optional[List[str]] = None,
):
    """Unified async SSE generator shared by /api/chat/stream and /api/chat/resume."""

    async def generator():
        ws_token = workspace_manager.active_workspace_ctx.set(active_path)
        tid_token = active_thread_id_ctx.set(thread_id)
        cancel_event = run_manager.start_run(thread_id)
        try:
            from bludai.core.graph import app as compiled_app

            config = {
                "configurable": {
                    "thread_id": thread_id,
                    "cancel_event": cancel_event,
                },
                "recursion_limit": _get_recursion_limit(),
            }

            yield _sse_line({"type": "status", "text": status_banner, "agent": "Supervisor"})
            yield _sse_line({"type": "active_agent", "agent": "Supervisor", "progress": 10})

            for warn in mention_warnings or []:
                yield _sse_line({"type": "status", "text": warn, "agent": "Supervisor"})

            trace_builder = _TurnTraceBuilder()
            think_splitter = _ThinkStreamSplitter()
            streamed_reasoning_buf: List[str] = []
            streamed_content_by_node: Dict[str, str] = {}
            final_reply = ""
            was_cancelled = False
            emitted_cancelled_event = False

            ignored_token_nodes = {"lead_tools", "prepare_dispatch", "collect_reports", "subagent_worker"}

            try:
                async for mode, payload in iterate_in_threadpool(
                    compiled_app.stream(
                        graph_input,
                        config=config,
                        stream_mode=["messages", "updates", "custom"],
                    )
                ):
                    if mode == "messages":
                        if cancel_event.is_set():
                            was_cancelled = True
                            break

                        msg_chunk, metadata = payload
                        node_name = (metadata or {}).get("langgraph_node", "")
                        if node_name in ignored_token_nodes or node_name not in ("lead_agent", "citation_verifier"):
                            continue

                        if getattr(msg_chunk, "tool_call_chunks", None) or getattr(msg_chunk, "tool_calls", None):
                            continue

                        add_kw = getattr(msg_chunk, "additional_kwargs", None) or {}
                        resp_meta = getattr(msg_chunk, "response_metadata", None) or {}
                        reasoning_chunk = (
                            add_kw.get("reasoning_content")
                            or (resp_meta.get("message", {}).get("reasoning_content") if isinstance(resp_meta, dict) else None)
                            or ""
                        )
                        if reasoning_chunk:
                            r_str = str(reasoning_chunk)
                            streamed_reasoning_buf.append(r_str)
                            yield _sse_line(
                                {
                                    "type": "lead_thought",
                                    "event": "lead_thought",
                                    "node": node_name,
                                    "delta": r_str,
                                }
                            )
                            yield _sse_line({"type": "thought", "agent": "Supervisor", "delta": r_str})

                        raw_content = getattr(msg_chunk, "content", None)
                        content_chunk = raw_content if isinstance(raw_content, str) else ""
                        if content_chunk:
                            for kind, piece in think_splitter.feed(content_chunk):
                                if not piece:
                                    continue
                                if kind == "thought":
                                    streamed_reasoning_buf.append(piece)
                                    yield _sse_line(
                                        {
                                            "type": "lead_thought",
                                            "event": "lead_thought",
                                            "node": node_name,
                                            "delta": piece,
                                        }
                                    )
                                    yield _sse_line({"type": "thought", "agent": "Supervisor", "delta": piece})
                                elif kind == "content":
                                    streamed_content_by_node[node_name] = streamed_content_by_node.get(node_name, "") + piece
                                    if node_name == "lead_agent":
                                        yield _sse_line({"type": "content", "delta": piece})

                    elif mode == "custom":
                        if not isinstance(payload, dict):
                            continue
                        ev_name = str(payload.get("event") or "")
                        if ev_name == "model_error":
                            yield _sse_line(
                                {
                                    "type": "error",
                                    "error": str(payload.get("error") or "Model execution error"),
                                    "retryable": bool(payload.get("retryable", True)),
                                }
                            )
                            return

                        trace_builder.on_custom_event(payload)

                        # Forward canonical custom event directly
                        forwarded = dict(payload)
                        if ev_name and ev_name != "packet_transfer":
                            forwarded.setdefault("type", ev_name)
                        yield _sse_line(forwarded)

                        # Backwards-compatible fields for existing web-ui until Phase 4
                        if ev_name == "plan_updated":
                            steps = payload.get("steps") or []
                            prog = payload.get("progress", 0)
                            yield _sse_line({"type": "progress", "progress": prog})
                            yield _sse_line(
                                {
                                    "type": "status",
                                    "text": f"Plan updated ({len(steps)} step(s), {prog}% complete)",
                                    "agent": "Supervisor",
                                }
                            )
                        elif ev_name == "lead_thought":
                            content_txt = str(payload.get("content") or payload.get("delta") or "").strip()
                            streamed_joined = "".join(streamed_reasoning_buf).strip()
                            if content_txt and content_txt != streamed_joined:
                                yield _sse_line({"type": "thought", "agent": "Supervisor", "content": content_txt})
                        elif ev_name == "subagent_start":
                            role = str(payload.get("role") or "Specialist")
                            obj = str(payload.get("objective") or "")[:90]
                            yield _sse_line({"type": "active_agent", "agent": role, "progress": 30})
                            yield _sse_line({"type": "status", "text": f"Running {role}: {obj}", "agent": role})
                        elif ev_name == "subagent_thought":
                            role = str(payload.get("role") or "Specialist")
                            delta = str(payload.get("delta") or "")
                            if delta:
                                yield _sse_line({"type": "thought", "agent": role, "delta": delta})
                        elif ev_name == "subagent_tool":
                            role = str(payload.get("role") or "Specialist")
                            t_name = str(payload.get("tool") or "tool")
                            status = str(payload.get("status") or "running")
                            if status not in ("running", "completed", "error"):
                                status = "completed" if status == "done" else "running"
                            yield _sse_line(
                                {
                                    "type": "tool",
                                    "name": t_name,
                                    "status": status,
                                    "agent": role,
                                    "tool_call_id": payload.get("tool_call_id"),
                                    "content": payload.get("preview", ""),
                                }
                            )
                        elif ev_name == "subagent_done":
                            if str(payload.get("status") or "") == "cancelled":
                                was_cancelled = True
                        elif ev_name == "verifier_start":
                            cnt = int(payload.get("sources_count") or 0)
                            yield _sse_line(
                                {
                                    "type": "status",
                                    "text": f"Verifying citations against {cnt} source(s)...",
                                    "agent": "Verifier",
                                }
                            )
                        elif ev_name == "cancelled":
                            was_cancelled = True
                            emitted_cancelled_event = True

                    elif mode == "updates":
                        step = payload
                        if not isinstance(step, dict):
                            continue

                        if "__interrupt__" in step:
                            int_obj = step["__interrupt__"][0]
                            interrupt_val = int_obj.value if hasattr(int_obj, "value") else int_obj
                            yield _sse_line({"type": "interrupt", "interrupt": interrupt_val})
                            return

                        # Flush any remaining buffered characters in think splitter at node boundary
                        for kind, piece in think_splitter.flush():
                            if kind == "thought" and piece.strip():
                                streamed_reasoning_buf.append(piece)
                                yield _sse_line(
                                    {"type": "lead_thought", "event": "lead_thought", "node": "lead_agent", "delta": piece}
                                )
                            elif kind == "content" and piece:
                                streamed_content_by_node["lead_agent"] = streamed_content_by_node.get("lead_agent", "") + piece
                                yield _sse_line({"type": "content", "delta": piece})

                        if streamed_reasoning_buf:
                            trace_builder.add_lead_thought("".join(streamed_reasoning_buf))
                            streamed_reasoning_buf.clear()

                        if cancel_event.is_set():
                            was_cancelled = True

                        for node_name, node_out in step.items():
                            if not isinstance(node_out, dict):
                                continue
                            if node_name == "lead_agent":
                                if node_out.get("next") == "FINISH":
                                    draft = str(node_out.get("final_draft") or "").strip()
                                    if draft:
                                        final_reply = draft
                                        streamed_so_far = streamed_content_by_node.get("lead_agent", "").strip()
                                        if not streamed_so_far:
                                            yield _sse_line({"type": "content", "delta": draft})
                                            streamed_content_by_node["lead_agent"] = draft
                                        elif streamed_so_far != draft:
                                            yield _sse_line({"type": "reply", "reply": draft})
                                            streamed_content_by_node["lead_agent"] = draft
                                else:
                                    # Intermediate tool-calling turn: clear streamed content tracker for final turn
                                    streamed_content_by_node["lead_agent"] = ""
                            elif node_name == "citation_verifier":
                                verified = str(node_out.get("final_draft") or "").strip()
                                if verified:
                                    final_reply = verified
                                    if not streamed_content_by_node.get("lead_agent", "").strip():
                                        yield _sse_line({"type": "content", "delta": verified})
                                        streamed_content_by_node["lead_agent"] = verified
                                    else:
                                        yield _sse_line({"type": "reply", "reply": verified})
            except Exception as stream_err:
                if cancel_event.is_set() or was_cancelled:
                    was_cancelled = True
                else:
                    raise stream_err

            was_cancelled = was_cancelled or cancel_event.is_set()

            for kind, piece in think_splitter.flush():
                if kind == "thought" and piece.strip():
                    streamed_reasoning_buf.append(piece)
            if streamed_reasoning_buf:
                trace_builder.add_lead_thought("".join(streamed_reasoning_buf))
                streamed_reasoning_buf.clear()

            duration = round(time.time() - start_time, 2)
            checkpointer_after = get_checkpointer()
            state_after = checkpointer_after.get({"configurable": {"thread_id": thread_id}})
            channel_values = state_after.get("channel_values", {}) if isinstance(state_after, dict) else {}
            final_messages = channel_values.get("messages", [])
            new_sub_tokens = _collect_subagent_tokens(channel_values, initial_subagent_token_count, trace_builder)

            if not final_reply:
                draft_from_state = str(channel_values.get("final_draft") or "").strip()
                if draft_from_state:
                    final_reply = draft_from_state
                else:
                    for m in reversed(final_messages[initial_msg_count:]):
                        if isinstance(m, AIMessage) and not getattr(m, "tool_calls", None):
                            txt = _content_to_text(m.content).strip()
                            if txt:
                                final_reply = txt
                                break

            tokens = extract_or_estimate_tokens(
                final_messages,
                initial_msg_count,
                prompt_text=user_message_for_trace,
                reply_text=final_reply,
                subagent_tokens=new_sub_tokens,
                verifier_tokens=trace_builder.verifier_tokens(),
            )

            if was_cancelled:
                trace_builder.mark_cancelled()
            trace = trace_builder.build()
            legacy_thinking = trace_to_legacy_thinking(trace)
            plan = channel_values.get("plan") or (trace["plan"] if trace else [])
            artifacts = _dedupe_list(list(channel_values.get("artifacts") or []))
            sources = _dedupe_sources(list(channel_values.get("collected_sources") or []))

            if was_cancelled or final_reply or trace or tokens.get("total", 0) > 0:
                session_manager.save_turn_trace(
                    thread_id=thread_id,
                    turn_index=turn_index,
                    user_message=user_message_for_trace,
                    trace=trace,
                    duration=duration,
                    tokens=tokens,
                    cancelled=was_cancelled,
                )

            if was_cancelled and not emitted_cancelled_event:
                yield _sse_line({"type": "cancelled", "event": "cancelled", "node": "stream"})

            yield _sse_line({"type": "active_agent", "agent": None, "progress": 100})
            yield _sse_line(
                {
                    "type": "done",
                    "cancelled": was_cancelled,
                    "reply": final_reply or ("Execution cancelled by user." if was_cancelled else "Task completed."),
                    "trace": trace,
                    "thinking": legacy_thinking,
                    "duration": duration,
                    "tokens": tokens,
                    "plan": plan,
                    "artifacts": artifacts,
                    "sources": sources,
                }
            )
        except Exception as e:
            yield _sse_line({"type": "error", "error": str(e)})
        finally:
            run_manager.end_run(thread_id, cancel_event)
            workspace_manager.active_workspace_ctx.reset(ws_token)
            active_thread_id_ctx.reset(tid_token)

    return generator()


# ---------------------------------------------------------------------------
# Settings, Sessions, Workspace, Vector, Models, Agents & Tools Endpoints
# ---------------------------------------------------------------------------

@app.get("/api/settings")
def get_settings():
    return _attach_masked_secrets(settings_manager.get_settings())


@app.post("/api/settings")
def update_settings(req: SettingsRequest):
    if req.nine_router_api_key is not None and not is_masked_secret(req.nine_router_api_key):
        settings_manager.set_api_key(req.nine_router_api_key)
    if req.tavily_api_key is not None and not is_masked_secret(req.tavily_api_key):
        settings_manager.set_tavily_api_key(req.tavily_api_key)
    if req.brave_api_key is not None and not is_masked_secret(req.brave_api_key):
        settings_manager.set_brave_api_key(req.brave_api_key)

    data = req.model_dump(exclude_unset=True)
    for secret_field in ("nine_router_api_key", "tavily_api_key", "brave_api_key"):
        data.pop(secret_field, None)

    updated = settings_manager.update_settings(data)
    models_manager.invalidate_cache()
    return {"status": "success", "settings": _attach_masked_secrets(updated)}


@app.post("/api/settings/test")
def test_connection_endpoint(req: TestConnectionRequest):
    api_key = None if (req.api_key is None or is_masked_secret(req.api_key)) else req.api_key
    return settings_manager.test_connection(base_url=req.base_url, api_key=api_key)


@app.get("/api/sessions")
def get_sessions(limit: int = 20):
    return session_manager.get_sessions(limit=limit)


@app.delete("/api/sessions/{thread_id}")
def delete_session_endpoint(thread_id: str):
    session_manager.delete_session(thread_id)
    approval_manager.clear_approvals(thread_id)
    return {"status": "success", "thread_id": thread_id}


@app.patch("/api/sessions/{thread_id}")
def update_session_endpoint(thread_id: str, req: SessionUpdateRequest):
    session_manager.update_session(thread_id, mode=req.mode, title=req.title)
    return {"status": "success", "thread_id": thread_id, "title": req.title}


@app.get("/api/sessions/{thread_id}/artifacts")
def list_session_artifacts(thread_id: str):
    thread_dir = get_thread_artifacts_dir(thread_id)
    items = []
    for path in sorted(thread_dir.rglob("*")):
        if path.is_file():
            rel = path.relative_to(thread_dir).as_posix()
            items.append(
                {
                    "name": rel,
                    "uri": f"artifact://{rel}",
                    "size": path.stat().st_size,
                }
            )
    return {"thread_id": thread_id, "artifacts": items}


@app.get("/api/sessions/{thread_id}/artifacts/{filename:path}")
def get_session_artifact(thread_id: str, filename: str):
    thread_dir = get_thread_artifacts_dir(thread_id)
    clean_name = (filename or "").strip()
    if clean_name.startswith("artifact://"):
        clean_name = clean_name[len("artifact://") :]

    try:
        target = safe_join_and_resolve(thread_dir, clean_name)
    except (PathTraversalError, InvalidPathError, ValueError) as err:
        raise HTTPException(status_code=400, detail=f"Invalid artifact path: {err}")

    if target == thread_dir or not target.exists():
        raise HTTPException(status_code=404, detail=f"Artifact not found: {clean_name}")
    if target.is_dir():
        raise HTTPException(status_code=400, detail=f"Artifact path is a directory: {clean_name}")

    size = target.stat().st_size
    if size > MAX_READ_FILE_BYTES:
        raise HTTPException(status_code=400, detail=f"Artifact exceeds size limit ({size:,} bytes).")
    if is_binary_file(str(target)):
        raise HTTPException(status_code=400, detail="Artifact appears to be binary.")

    rel = target.relative_to(thread_dir).as_posix()
    return {
        "name": rel,
        "uri": f"artifact://{rel}",
        "size": size,
        "content": target.read_text(encoding="utf-8", errors="replace"),
    }


@app.get("/api/vector/stats")
def get_vector_stats():
    return vector_store.get_stats()


@app.post("/api/vector/index")
def index_vector_codebase(req: Optional[VectorIndexRequest] = None):
    root = req.root_dir if req and req.root_dir else None
    return vector_store.index_codebase(root_dir=root)


@app.post("/api/sessions/{thread_id}/clear")
def clear_session(thread_id: str):
    return {"status": "ok"}


@app.get("/api/workspace")
def get_current_workspace():
    return workspace_manager.get_active_workspace()


@app.post("/api/workspace")
def set_current_workspace(req: WorkspaceSetRequest):
    try:
        return workspace_manager.set_active_workspace(req.path)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/workspace/browse-native")
def browse_native_workspace():
    chosen = workspace_manager.open_native_dialog()
    if chosen:
        return workspace_manager.set_active_workspace(chosen)
    active = workspace_manager.get_active_workspace()
    return {"cancelled": True, **active}


@app.get("/api/workspace/browse-dirs")
def browse_dirs(path: Optional[str] = None):
    return workspace_manager.browse_local_directories(path)


@app.get("/api/workspace/recent")
def get_recent_workspaces():
    return workspace_manager.get_recent_workspaces()


@app.delete("/api/workspace/recent")
def delete_recent_workspace(path: Optional[str] = None, req: Optional[WorkspaceDeleteRequest] = None):
    target = path or (req.path if req else None)
    if not target:
        raise HTTPException(status_code=400, detail="Missing workspace path to remove")
    return workspace_manager.remove_recent_workspace(target)


@app.get("/api/workspace/tree")
def get_workspace_tree(subpath: str = ""):
    return workspace_manager.get_directory_tree(subpath=subpath)


@app.get("/api/workspace/file")
def get_workspace_file(path: str):
    try:
        return workspace_manager.read_file_content(path)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/shutdown")
def shutdown():
    import subprocess
    import threading

    def kill_server():
        if os.name == "nt":
            kill_cmd = 'powershell -Command "Get-CimInstance Win32_Process -Filter \\"CommandLine LIKE \'%vite%\'\\" | Invoke-CimMethod -MethodName Terminate"'
            subprocess.run(kill_cmd, shell=True, stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        os._exit(0)

    threading.Timer(1.0, kill_server).start()
    return {"status": "shutting down"}


@app.get("/api/models")
def get_models(refresh: bool = False):
    """Returns available models from 9Router or configured OpenAI proxy with formatted metadata."""
    model_ids = models_manager.get_available_models(force_refresh=refresh)
    router_online = len(model_ids) > 0
    active_default = models_manager.get_best_default_model()

    formatted = []
    for mid in model_ids:
        parts = mid.split("/")
        display_name = parts[-1]
        provider = parts[0] if len(parts) > 1 else "local"

        low_mid = mid.lower()
        if any(w in low_mid for w in ("-xhigh", "-max", "-high")):
            tag = "High"
        elif any(w in low_mid for w in ("-medium", "_medium", "/medium", "medium")):
            tag = "Medium"
        elif any(w in low_mid for w in ("-low", "-lite", "-mini", "-small", "-flash")):
            tag = "Fast"
        elif any(w in low_mid for w in ("pro", "opus", "ultra", "thinking")):
            tag = "High"
        else:
            tag = "Fast"

        formatted.append(
            {
                "id": mid,
                "name": display_name,
                "provider": provider,
                "tag": tag,
                "is_default": (mid == active_default),
            }
        )

    return {
        "data": formatted,
        "active_model": active_default,
        "roles": models_manager.get_all_roles(),
        "total": len(formatted),
        "router_online": router_online,
    }


def _probe_single_model(model: str) -> Dict[str, Any]:
    start_time = time.time()
    raw = settings_manager.test_model_inference(model=model)
    elapsed_ms = int((time.time() - start_time) * 1000)

    raw_status = str(raw.get("status", "")).lower()
    status = "ok" if raw_status in ("ok", "success") else "error"

    raw_latency = raw.get("latency_ms")
    try:
        latency_ms = max(0, int(raw_latency)) if raw_latency is not None else elapsed_ms
    except (TypeError, ValueError):
        latency_ms = elapsed_ms

    raw_http = raw.get("http_status")
    try:
        http_status = int(raw_http) if raw_http is not None else (200 if status == "ok" else None)
    except (TypeError, ValueError):
        http_status = 200 if status == "ok" else None

    known_secrets = [
        settings_manager.get_api_key(),
        settings_manager.get_tavily_api_key(),
        settings_manager.get_brave_api_key(),
    ]
    fallback_msg = f"OK ({latency_ms}ms)" if status == "ok" else "Model inference check failed"
    message = sanitize_error_message(raw.get("message") or fallback_msg, known_secrets) or fallback_msg

    return {
        "model": model,
        "status": status,
        "latency_ms": latency_ms,
        "http_status": http_status,
        "message": message,
    }


@app.post("/api/models/test")
def test_model_endpoint(req: ModelTestRequest):
    """Probe live inference for a single model against the configured 9Router endpoint."""
    return _probe_single_model(req.model)


@app.post("/api/models/test-tools")
def test_model_tools_endpoint(req: ModelTestRequest):
    """Probe native single/parallel tool-calling support for a model against the configured 9Router endpoint."""
    start_time = time.time()
    raw = settings_manager.test_model_tool_calling(model=req.model)
    elapsed_ms = int((time.time() - start_time) * 1000)

    raw_status = str(raw.get("status", "")).lower()
    status = "ok" if raw_status in ("ok", "success") else "error"

    raw_latency = raw.get("latency_ms")
    try:
        latency_ms = max(0, int(raw_latency)) if raw_latency is not None else elapsed_ms
    except (TypeError, ValueError):
        latency_ms = elapsed_ms

    raw_http = raw.get("http_status")
    try:
        http_status = int(raw_http) if raw_http is not None else (200 if status == "ok" else None)
    except (TypeError, ValueError):
        http_status = 200 if status == "ok" else None

    supports_parallel = bool(raw.get("supports_parallel")) if status == "ok" else False
    supports_tools = (bool(raw.get("supports_tools")) or supports_parallel) if status == "ok" else False

    known_secrets = [
        settings_manager.get_api_key(),
        settings_manager.get_tavily_api_key(),
        settings_manager.get_brave_api_key(),
    ]
    fallback_msg = (
        f"Parallel tools OK ({latency_ms}ms)"
        if supports_parallel
        else (f"Single tool OK ({latency_ms}ms)" if supports_tools else (f"No tool calls returned ({latency_ms}ms)" if status == "ok" else "Tool-calling probe failed"))
    )
    message = sanitize_error_message(raw.get("message") or fallback_msg, known_secrets) or fallback_msg

    return {
        "model": req.model,
        "status": status,
        "supports_tools": supports_tools,
        "supports_parallel": supports_parallel,
        "latency_ms": latency_ms,
        "http_status": http_status,
        "message": message,
    }


@app.post("/api/models/test-batch")
def test_models_batch_endpoint(req: ModelBatchTestRequest):
    """Probe up to 10 models with bounded concurrency (max 3 workers) against the configured 9Router endpoint."""
    workers = max(1, min(3, len(req.models)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(_probe_single_model, req.models))
    ok_count = sum(1 for r in results if r["status"] == "ok")
    return {
        "results": results,
        "total": len(results),
        "ok_count": ok_count,
        "error_count": len(results) - ok_count,
    }


@app.get("/api/roles")
def get_roles():
    """Return unified agent display-name -> model-override map straight from `agents/*/config.json`."""
    return {
        a["name"]: (a.get("model") or "").strip()
        for a in agent_manager.get_all_agents()
        if a.get("name")
    }


@app.post("/api/roles")
def set_role_model(req: RoleAssignmentRequest):
    """Update a configured agent's `llm.model` pin directly via unified `AgentLoader` persistence."""
    clean_model = (req.model_name or "").strip()
    target_model = "" if (not clean_model or clean_model == "__default__") else clean_model

    if not target_model:
        models_manager.clear_model_for_role(req.role)
    else:
        models_manager.set_model_for_role(req.role, target_model)

    matched = agent_manager.get_agent_by_name(req.role)
    recompile_graph()
    return {
        "status": "success",
        "role": matched["name"] if matched else req.role,
        "agent_id": matched["id"] if matched else None,
        "model": target_model,
    }


# ---------------------------------------------------------------------------
# History Reconstruction & Chat / Stream / Resume / Stop Endpoints
# ---------------------------------------------------------------------------

def _is_trace_row_cancelled(trace_row: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(trace_row, dict):
        return False
    if trace_row.get("cancelled"):
        return True
    trace_obj = trace_row.get("trace")
    if not isinstance(trace_obj, dict):
        return False
    if trace_obj.get("cancelled"):
        return True
    for sub in trace_obj.get("subagents") or []:
        if isinstance(sub, dict) and sub.get("status") == "cancelled":
            return True
    ver = trace_obj.get("verifier")
    if isinstance(ver, dict) and ver.get("status") == "skipped" and "cancelled" in str(ver.get("summary") or "").lower():
        return True
    return False


def _build_history_item_from_trace(trace_row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not isinstance(trace_row, dict):
        return None
    trace_obj = trace_row.get("trace")
    is_cancelled = _is_trace_row_cancelled(trace_row)
    if not is_cancelled and trace_obj is None:
        return None

    item: Dict[str, Any] = {
        "role": "assistant",
        "content": "",
        "trace": trace_obj,
        "duration": trace_row.get("duration"),
        "tokens": _normalize_tokens_dict(trace_row.get("tokens")),
    }
    if is_cancelled:
        item["cancelled"] = True
    if trace_obj is not None:
        legacy_th = trace_to_legacy_thinking(trace_obj)
        if legacy_th:
            item["thinking"] = legacy_th
    return item


@app.get("/api/sessions/{thread_id}/history")
def get_session_history(thread_id: str):
    checkpointer = get_checkpointer()
    config = {"configurable": {"thread_id": thread_id}}
    state = checkpointer.get(config)
    session = session_manager.get_session(thread_id)
    session_mode = session.get("mode", "role") if session else "role"
    session_title = session.get("title", "") if session else ""
    session_project_path = session.get("project_path") if session else None

    saved_traces = session_manager.get_turn_traces(thread_id)
    traces_by_turn = {int(t["turn_index"]): t for t in saved_traces}

    if not state and not saved_traces:
        return {
            "messages": [],
            "mode": session_mode,
            "title": session_title,
            "project_path": session_project_path,
            "plan": [],
            "artifacts": [],
            "sources": [],
        }

    channel_values = state.get("channel_values", {}) if isinstance(state, dict) else {}
    raw_messages = channel_values.get("messages", [])

    # Group messages cleanly into (user_msg, turn_subsequent_messages) turns
    turns: List[Tuple[HumanMessage, List[Any]]] = []
    for msg in raw_messages:
        if isinstance(msg, HumanMessage):
            # Legacy v1 threads injected "[Supervisor Instruction for ...]:" as HumanMessage — skip those
            raw_text = _content_to_text(msg.content)
            if raw_text.startswith("[Supervisor Instruction for "):
                if turns:
                    turns[-1][1].append(msg)
                continue
            turns.append((msg, []))
        elif turns:
            turns[-1][1].append(msg)

    formatted_msgs: List[Dict[str, Any]] = []
    for turn_idx, (user_msg, turn_items) in enumerate(turns):
        user_add = getattr(user_msg, "additional_kwargs", None) or {}
        display_user = str(user_add.get("raw_user_message") or _content_to_text(user_msg.content))
        formatted_msgs.append({"role": "user", "content": display_user})

        # Select final non-tool-call AIMessage for this turn (prefers Verifier since it's last)
        final_ai: Optional[AIMessage] = None
        for m in reversed(turn_items):
            if isinstance(m, AIMessage) and not getattr(m, "tool_calls", None):
                add_kw = getattr(m, "additional_kwargs", None) or {}
                if add_kw.get("is_thought"):
                    continue
                cleaned_text, _ = extract_think_blocks(_content_to_text(m.content))
                if cleaned_text:
                    final_ai = m
                    break

        trace_row = traces_by_turn.get(turn_idx)
        if final_ai is None:
            restored = _build_history_item_from_trace(trace_row)
            if restored is not None:
                formatted_msgs.append(restored)
            continue

        reply_text, inline_think = extract_think_blocks(_content_to_text(final_ai.content))
        item: Dict[str, Any] = {"role": "assistant", "content": reply_text}

        if trace_row is not None:
            if _is_trace_row_cancelled(trace_row):
                item["cancelled"] = True
            trace_obj = trace_row.get("trace")
            if trace_obj is not None:
                item["trace"] = trace_obj
                legacy_th = trace_to_legacy_thinking(trace_obj)
                if legacy_th:
                    item["thinking"] = legacy_th
            if trace_row.get("duration") is not None:
                item["duration"] = trace_row["duration"]
            if trace_row.get("tokens") is not None:
                item["tokens"] = trace_row["tokens"]
        else:
            # Graceful fallback for pre-v2 threads with no turn_traces rows
            legacy_thoughts: List[str] = []
            for m in turn_items:
                if isinstance(m, AIMessage):
                    add_kw = getattr(m, "additional_kwargs", None) or {}
                    resp_meta = getattr(m, "response_metadata", None) or {}
                    rc = add_kw.get("reasoning_content") or (
                        resp_meta.get("message", {}).get("reasoning_content") if isinstance(resp_meta, dict) else None
                    )
                    if rc:
                        legacy_thoughts.append(str(rc).strip())
                    elif add_kw.get("is_thought") and _content_to_text(m.content).strip():
                        legacy_thoughts.append(_content_to_text(m.content).strip())
            if inline_think and inline_think not in legacy_thoughts:
                legacy_thoughts.append(inline_think)
            if legacy_thoughts:
                item["thinking"] = "\n\n---\n\n".join(legacy_thoughts)

        formatted_msgs.append(item)

    # Restore trailing cancelled/partial turns aborted before checkpointer committed HumanMessage
    for trace_row in saved_traces:
        if int(trace_row["turn_index"]) < len(turns):
            continue
        restored = _build_history_item_from_trace(trace_row)
        if restored is None:
            continue
        user_msg_txt = str(trace_row.get("user_message") or "").strip()
        if user_msg_txt:
            formatted_msgs.append({"role": "user", "content": user_msg_txt})
        formatted_msgs.append(restored)

    return {
        "messages": formatted_msgs,
        "mode": session_mode,
        "title": session_title,
        "project_path": session_project_path,
        "plan": channel_values.get("plan") or [],
        "artifacts": _dedupe_list(list(channel_values.get("artifacts") or [])),
        "sources": _dedupe_sources(list(channel_values.get("collected_sources") or [])),
    }


@app.post("/api/chat")
def chat(req: ChatRequest):
    start_time = time.time()
    active_path = req.project_path or workspace_manager.get_active_path()

    existing = session_manager.get_session(req.thread_id)
    if not existing:
        title = req.message[:30] + ("..." if len(req.message) > 30 else "")
        session_manager.create_or_update_session(req.thread_id, title, "role", project_path=active_path)
    else:
        session_manager.update_session(req.thread_id, mode="role", project_path=active_path)

    checkpointer = get_checkpointer()
    base_cfg = {"configurable": {"thread_id": req.thread_id}}
    prev_state = checkpointer.get(base_cfg)
    prev_vals = prev_state.get("channel_values", {}) if isinstance(prev_state, dict) else {}
    prev_msgs = prev_vals.get("messages", [])
    initial_msg_count = len(prev_msgs)
    initial_sub_tok_count = len(prev_vals.get("subagent_tokens", []))
    turn_index = sum(
        1
        for m in prev_msgs
        if isinstance(m, HumanMessage) and not _content_to_text(m.content).startswith("[Supervisor Instruction for ")
    )

    ws_token = workspace_manager.active_workspace_ctx.set(active_path)
    tid_token = active_thread_id_ctx.set(req.thread_id)
    cancel_event = run_manager.start_run(req.thread_id)

    try:
        from bludai.core.graph import app as compiled_app

        inputs, expanded_msg, _warnings = _prepare_chat_inputs(req, active_path)
        config = {
            "configurable": {
                "thread_id": req.thread_id,
                "cancel_event": cancel_event,
            },
            "recursion_limit": _get_recursion_limit(),
        }

        trace_builder = _TurnTraceBuilder()
        final_reply = ""
        was_cancelled = False

        for mode, payload in compiled_app.stream(
            inputs,
            config=config,
            stream_mode=["updates", "custom"],
        ):
            if mode == "custom" and isinstance(payload, dict):
                trace_builder.on_custom_event(payload)
                ev_name = str(payload.get("event") or "")
                if ev_name == "cancelled" or (ev_name == "subagent_done" and str(payload.get("status") or "") == "cancelled"):
                    was_cancelled = True
            elif mode == "updates" and isinstance(payload, dict):
                if "__interrupt__" in payload:
                    int_obj = payload["__interrupt__"][0]
                    int_val = int_obj.value if hasattr(int_obj, "value") else int_obj
                    return {
                        "reply": "Paused for user approval.",
                        "role": "assistant",
                        "interrupted": True,
                        "interrupt": int_val,
                        "duration": round(time.time() - start_time, 2),
                    }
                for node_name, node_out in payload.items():
                    if not isinstance(node_out, dict):
                        continue
                    if node_name in ("lead_agent", "citation_verifier") and node_out.get("final_draft"):
                        final_reply = str(node_out["final_draft"]).strip()

        was_cancelled = was_cancelled or cancel_event.is_set()
        state_after = checkpointer.get(base_cfg)
        vals_after = state_after.get("channel_values", {}) if isinstance(state_after, dict) else {}
        final_messages = vals_after.get("messages", [])
        new_sub_tokens = _collect_subagent_tokens(vals_after, initial_sub_tok_count, trace_builder)

        if not final_reply:
            for m in reversed(final_messages[initial_msg_count:]):
                if isinstance(m, AIMessage) and not getattr(m, "tool_calls", None):
                    txt, _ = extract_think_blocks(_content_to_text(m.content))
                    if txt:
                        final_reply = txt
                        break

        tokens = extract_or_estimate_tokens(
            final_messages,
            initial_msg_count,
            prompt_text=expanded_msg,
            reply_text=final_reply,
            subagent_tokens=new_sub_tokens,
            verifier_tokens=trace_builder.verifier_tokens(),
        )
        duration = round(time.time() - start_time, 2)
        if was_cancelled:
            trace_builder.mark_cancelled()
        trace = trace_builder.build()
        legacy_thinking = trace_to_legacy_thinking(trace)

        session_manager.save_turn_trace(
            thread_id=req.thread_id,
            turn_index=turn_index,
            user_message=req.message,
            trace=trace,
            duration=duration,
            tokens=tokens,
            cancelled=was_cancelled,
        )

        return {
            "reply": final_reply or ("Execution cancelled by user." if was_cancelled else "Task completed."),
            "role": "assistant",
            "cancelled": was_cancelled,
            "trace": trace,
            "thinking": legacy_thinking,
            "duration": duration,
            "tokens": tokens,
            "plan": vals_after.get("plan") or [],
            "artifacts": _dedupe_list(list(vals_after.get("artifacts") or [])),
            "sources": _dedupe_sources(list(vals_after.get("collected_sources") or [])),
        }
    except Exception as e:
        err_msg = str(e)
        print(f"[Bludai Chat Error]: {err_msg}")
        if "401" in err_msg or "invalid_api_key" in err_msg.lower():
            reply = (
                "❌ **Authentication Error (401 - Invalid API Key)**\n\n"
                "The configured API key was rejected by the provider.\n\n"
                "👉 Please open **Settings**, verify your 9Router / OpenAI API key, and click **Save & Apply**."
            )
        elif "10061" in err_msg or "actively refused" in err_msg.lower() or "connecterror" in err_msg.lower():
            reply = (
                f"⚠️ **Connection Refused (`{settings_manager.get_base_url()}`)**\n\n"
                "Could not connect to the model provider or local 9Router proxy.\n\n"
                "👉 Please make sure 9Router is running (`9router start`) or check your Base URL in **Settings**."
            )
        elif "404" in err_msg or "model_not_found" in err_msg.lower():
            reply = (
                "⚠️ **Model Not Found (404)**\n\n"
                "The requested model is either unavailable or has no active provider credentials in 9Router.\n\n"
                "👉 Please choose an available model or update your Default Model in **Settings**."
            )
        else:
            reply = f"⚠️ **Model Execution Error**:\n\n```\n{err_msg}\n```"
        return {"reply": reply, "role": "assistant", "tokens": {"input": 0, "output": 0, "total": 0}}
    finally:
        run_manager.end_run(req.thread_id, cancel_event)
        workspace_manager.active_workspace_ctx.reset(ws_token)
        active_thread_id_ctx.reset(tid_token)


@app.post("/api/chat/stream")
async def chat_stream(req: ChatRequest):
    start_time = time.time()
    active_path = req.project_path or workspace_manager.get_active_path()

    existing = session_manager.get_session(req.thread_id)
    if not existing:
        title = req.message[:30] + ("..." if len(req.message) > 30 else "")
        session_manager.create_or_update_session(req.thread_id, title, "role", project_path=active_path)
    else:
        session_manager.update_session(req.thread_id, mode="role", project_path=active_path)

    checkpointer = get_checkpointer()
    state = checkpointer.get({"configurable": {"thread_id": req.thread_id}})
    prev_vals = state.get("channel_values", {}) if isinstance(state, dict) else {}
    prev_msgs = prev_vals.get("messages", [])
    initial_msg_count = len(prev_msgs)
    initial_sub_tok_count = len(prev_vals.get("subagent_tokens", []))
    turn_index = sum(
        1
        for m in prev_msgs
        if isinstance(m, HumanMessage) and not _content_to_text(m.content).startswith("[Supervisor Instruction for ")
    )

    inputs, _expanded_msg, mention_warnings = _prepare_chat_inputs(req, active_path)

    return StreamingResponse(
        _stream_graph_events(
            thread_id=req.thread_id,
            graph_input=inputs,
            active_path=active_path,
            user_message_for_trace=req.message,
            turn_index=turn_index,
            initial_msg_count=initial_msg_count,
            initial_subagent_token_count=initial_sub_tok_count,
            start_time=start_time,
            status_banner="Lead Agent analyzing request...",
            mention_warnings=mention_warnings,
        ),
        media_type="text/event-stream",
    )


@app.post("/api/chat/resume")
async def chat_resume(req: ResumeRequest):
    start_time = time.time()
    checkpointer = get_checkpointer()
    state = checkpointer.get({"configurable": {"thread_id": req.thread_id}})
    if not state:
        raise HTTPException(status_code=404, detail="Thread not found or expired.")

    session = session_manager.get_session(req.thread_id)
    prev_vals = state.get("channel_values", {}) if isinstance(state, dict) else {}
    active_path = (
        (session.get("project_path") if session else None)
        or prev_vals.get("project_path")
        or workspace_manager.get_active_path()
    )

    if req.approved and req.always_allow and req.scope:
        approval_manager.allow_scope(req.thread_id, req.scope)

    prev_msgs = prev_vals.get("messages", [])
    human_msgs = [
        m
        for m in prev_msgs
        if isinstance(m, HumanMessage) and not _content_to_text(m.content).startswith("[Supervisor Instruction for ")
    ]
    turn_index = max(0, len(human_msgs) - 1)
    last_user_text = ""
    if human_msgs:
        add_kw = getattr(human_msgs[-1], "additional_kwargs", None) or {}
        last_user_text = str(add_kw.get("raw_user_message") or _content_to_text(human_msgs[-1].content))

    initial_msg_count = len(prev_msgs)
    initial_sub_tok_count = len(prev_vals.get("subagent_tokens", []))

    resume_payload = {
        "approved": req.approved,
        "action": "always_allow" if (req.approved and req.always_allow) else ("approve" if req.approved else "reject"),
        "always_allow": req.always_allow,
        "scope": req.scope,
        "reason": req.reason or "",
    }

    return StreamingResponse(
        _stream_graph_events(
            thread_id=req.thread_id,
            graph_input=Command(resume=resume_payload),
            active_path=active_path,
            user_message_for_trace=last_user_text or "Resumed execution",
            turn_index=turn_index,
            initial_msg_count=initial_msg_count,
            initial_subagent_token_count=initial_sub_tok_count,
            start_time=start_time,
            status_banner="Resuming execution...",
        ),
        media_type="text/event-stream",
    )


@app.post("/api/chat/stop")
def chat_stop(req: StopRequest):
    cancelled = run_manager.cancel_run(req.thread_id)
    return {"status": "cancelled" if cancelled else "idle", "cancelled": cancelled, "thread_id": req.thread_id}
