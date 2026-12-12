"""SQLite persistent memory for conversations, user preferences, and shortcuts."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.paths import ensure_user_data_dirs, get_db_path


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class MemoryStore:
    """Thread-safe SQLite store for Ultron's conversation history, preferences, and shortcuts."""

    def __init__(self, db_path: Path | None = None) -> None:
        ensure_user_data_dirs()
        self.db_path = db_path or get_db_path()
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_conversations_session
                    ON conversations (session_id, id);

                CREATE TABLE IF NOT EXISTS preferences (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS shortcuts (
                    name TEXT PRIMARY KEY,
                    command TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )
            self._conn.commit()

    def add_message(self, role: str, content: str, session_id: str = "default") -> int:
        """Append a chat message to persistent history and return its row id."""
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO conversations (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                (session_id, role, content, _utc_now()),
            )
            self._conn.commit()
            return int(cur.lastrowid or 0)

    def get_recent_messages(
        self, limit: int = 20, session_id: str = "default"
    ) -> list[dict[str, str]]:
        """Return up to `limit` most recent messages in chronological order."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT role, content, created_at
                FROM conversations
                WHERE session_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (session_id, limit),
            ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def clear_history(self, session_id: str = "default") -> None:
        """Delete stored conversation history for a session."""
        with self._lock:
            self._conn.execute("DELETE FROM conversations WHERE session_id = ?", (session_id,))
            self._conn.commit()

    def set_preference(self, key: str, value: Any) -> None:
        """Store a JSON-encoded user preference."""
        encoded = json.dumps(value)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO preferences (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (key, encoded, _utc_now()),
            )
            self._conn.commit()

    def get_preference(self, key: str, default: Any = None) -> Any:
        """Retrieve a user preference by key, decoding JSON if possible."""
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM preferences WHERE key = ?",
                (key,),
            ).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except json.JSONDecodeError:
            return row["value"]

    def delete_preference(self, key: str) -> bool:
        """Delete one named preference, returning whether it existed."""
        with self._lock:
            cur = self._conn.execute("DELETE FROM preferences WHERE key = ?", (key,))
            self._conn.commit()
            return cur.rowcount > 0

    def get_all_preferences(self) -> dict[str, Any]:
        """Return all stored preferences as a dictionary."""
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM preferences").fetchall()
        result: dict[str, Any] = {}
        for row in rows:
            try:
                result[row["key"]] = json.loads(row["value"])
            except json.JSONDecodeError:
                result[row["key"]] = row["value"]
        return result

    def add_shortcut(self, name: str, command: str, description: str = "") -> None:
        """Save or update a named user shortcut command."""
        key = name.strip().lower()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO shortcuts (name, command, description, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    command = excluded.command,
                    description = excluded.description,
                    created_at = excluded.created_at
                """,
                (key, command.strip(), description.strip(), _utc_now()),
            )
            self._conn.commit()

    def get_shortcut(self, name: str) -> dict[str, str] | None:
        """Fetch a saved shortcut by name."""
        with self._lock:
            row = self._conn.execute(
                "SELECT name, command, description, created_at FROM shortcuts WHERE name = ?",
                (name.strip().lower(),),
            ).fetchone()
        return dict(row) if row else None

    def list_shortcuts(self) -> list[dict[str, str]]:
        """List all saved custom shortcuts."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT name, command, description, created_at FROM shortcuts ORDER BY name ASC"
            ).fetchall()
        return [dict(row) for row in rows]

    def remove_shortcut(self, name: str) -> bool:
        """Remove a shortcut by name, returning True if a row was deleted."""
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM shortcuts WHERE name = ?",
                (name.strip().lower(),),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def close(self) -> None:
        """Close the SQLite connection."""
        with self._lock:
            self._conn.close()
