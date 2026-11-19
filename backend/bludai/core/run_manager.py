import threading
from typing import Dict, Optional, Set


class RunManager:
    """Thread-safe in-memory coordinator for per-session cancel tokens and approval scopes."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cancel_events: Dict[str, threading.Event] = {}
        self._approved_scopes: Dict[str, Set[str]] = {}

    # --- Approval allowlist (per thread_id) ---

    def allow_scope(self, thread_id: str, scope: str) -> None:
        if not thread_id or not scope:
            return
        with self._lock:
            self._approved_scopes.setdefault(thread_id, set()).add(scope)

    def is_allowed(self, thread_id: str, scope: str) -> bool:
        if not thread_id or not scope:
            return False
        with self._lock:
            return scope in self._approved_scopes.get(thread_id, ())

    def clear_approvals(self, thread_id: str) -> None:
        with self._lock:
            self._approved_scopes.pop(thread_id, None)

    # --- Active run cancellation ---

    def start_run(self, thread_id: str) -> threading.Event:
        event = threading.Event()
        with self._lock:
            prev = self._cancel_events.get(thread_id)
            if prev is not None:
                prev.set()
            self._cancel_events[thread_id] = event
        return event

    def cancel_run(self, thread_id: str) -> bool:
        with self._lock:
            event = self._cancel_events.get(thread_id)
            if event is None:
                return False
            event.set()
            return True

    def get_cancel_event(self, thread_id: str) -> Optional[threading.Event]:
        with self._lock:
            return self._cancel_events.get(thread_id)

    def end_run(self, thread_id: str, event: Optional[threading.Event] = None) -> None:
        with self._lock:
            current = self._cancel_events.get(thread_id)
            if current is not None and (event is None or current is event):
                self._cancel_events.pop(thread_id, None)


run_manager = RunManager()
approval_manager = run_manager
