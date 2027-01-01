import datetime
import json
import os
import sqlite3
from typing import Any, Dict, List, Optional

DB_PATH = os.path.join(os.path.expanduser("~"), ".bludai_sessions.db")


class SessionManager:
    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path
        self.init_db()

    def init_db(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    thread_id TEXT PRIMARY KEY,
                    title TEXT,
                    mode TEXT,
                    project_path TEXT,
                    updated_at TIMESTAMP
                )
                """
            )
            try:
                conn.execute("ALTER TABLE sessions ADD COLUMN project_path TEXT")
            except Exception:
                pass

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS turn_traces (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    thread_id TEXT NOT NULL,
                    turn_index INTEGER NOT NULL,
                    user_message TEXT,
                    trace_json TEXT,
                    duration REAL,
                    tokens_json TEXT,
                    cancelled INTEGER DEFAULT 0,
                    created_at TIMESTAMP
                )
                """
            )
            try:
                conn.execute("ALTER TABLE turn_traces ADD COLUMN cancelled INTEGER DEFAULT 0")
            except Exception:
                pass
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_turn_traces_thread
                ON turn_traces (thread_id, turn_index, id)
                """
            )

    def create_or_update_session(
        self,
        thread_id: str,
        title: str,
        mode: str,
        project_path: Optional[str] = None,
    ):
        now = datetime.datetime.now().isoformat()
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO sessions (thread_id, title, mode, project_path, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(thread_id) DO UPDATE SET
                    mode=coalesce(excluded.mode, sessions.mode),
                    project_path=coalesce(excluded.project_path, sessions.project_path),
                    updated_at=excluded.updated_at
                """,
                (thread_id, title, mode, project_path, now),
            )

    def update_timestamp(self, thread_id: str):
        now = datetime.datetime.now().isoformat()
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "UPDATE sessions SET updated_at = ? WHERE thread_id = ?",
                (now, thread_id),
            )

    def update_session(
        self,
        thread_id: str,
        mode: Optional[str] = None,
        title: Optional[str] = None,
        project_path: Optional[str] = None,
    ):
        now = datetime.datetime.now().isoformat()
        with sqlite3.connect(self.db_path) as conn:
            updates = []
            params = []
            if mode:
                updates.append("mode = ?")
                params.append(mode)
            if title:
                updates.append("title = ?")
                params.append(title)
            if project_path:
                updates.append("project_path = ?")
                params.append(project_path)
            updates.append("updated_at = ?")
            params.append(now)
            params.append(thread_id)
            conn.execute(f"UPDATE sessions SET {', '.join(updates)} WHERE thread_id = ?", params)

    def get_sessions(self, limit: int = 50) -> List[Dict[str, Any]]:
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute(
                """
                SELECT thread_id, title, mode, project_path, updated_at
                FROM sessions
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (limit,),
            )
            return [dict(row) for row in cur.fetchall()]

    def get_session(self, thread_id: str) -> Optional[Dict[str, Any]]:
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute("SELECT * FROM sessions WHERE thread_id = ?", (thread_id,))
            row = cur.fetchone()
            return dict(row) if row else None

    def save_turn_trace(
        self,
        thread_id: str,
        turn_index: int,
        user_message: str,
        trace: Optional[Dict[str, Any]],
        duration: Optional[float],
        tokens: Optional[Dict[str, Any]],
        cancelled: bool = False,
    ) -> None:
        now = datetime.datetime.now().isoformat()
        trace_json = json.dumps(trace) if trace is not None else None
        tokens_json = json.dumps(tokens) if tokens is not None else None
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "DELETE FROM turn_traces WHERE thread_id = ? AND turn_index = ?",
                (thread_id, int(turn_index)),
            )
            conn.execute(
                """
                INSERT INTO turn_traces (
                    thread_id, turn_index, user_message, trace_json, duration, tokens_json, cancelled, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    thread_id,
                    int(turn_index),
                    user_message,
                    trace_json,
                    float(duration) if duration is not None else None,
                    tokens_json,
                    1 if cancelled else 0,
                    now,
                ),
            )

    def get_turn_traces(self, thread_id: str) -> List[Dict[str, Any]]:
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute(
                """
                SELECT id, thread_id, turn_index, user_message, trace_json, duration, tokens_json, cancelled, created_at
                FROM turn_traces
                WHERE thread_id = ?
                ORDER BY turn_index ASC, id ASC
                """,
                (thread_id,),
            )
            rows = []
            for row in cur.fetchall():
                item = dict(row)
                item["cancelled"] = bool(item.get("cancelled"))
                raw_trace = item.pop("trace_json", None)
                raw_tokens = item.pop("tokens_json", None)
                try:
                    item["trace"] = json.loads(raw_trace) if raw_trace else None
                except Exception:
                    item["trace"] = None
                try:
                    item["tokens"] = json.loads(raw_tokens) if raw_tokens else None
                except Exception:
                    item["tokens"] = None
                rows.append(item)
            return rows

    def delete_session(self, thread_id: str):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DELETE FROM turn_traces WHERE thread_id = ?", (thread_id,))
            conn.execute("DELETE FROM sessions WHERE thread_id = ?", (thread_id,))


session_manager = SessionManager()
