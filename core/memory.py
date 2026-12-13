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

                CREATE TABLE IF NOT EXISTS architecture_knowledge (
                    key TEXT PRIMARY KEY,
                    category TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    related_modules TEXT NOT NULL DEFAULT '[]',
                    source_fingerprint TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_arch_category
                    ON architecture_knowledge (category, updated_at);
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

    def set_preferences_batch(self, items: list[tuple[str, Any]]) -> None:
        """Store multiple JSON-encoded preferences in a single SQLite commit."""
        if not items:
            return
        now = _utc_now()
        rows = [(key, json.dumps(value), now) for key, value in items]
        with self._lock:
            self._conn.executemany(
                """
                INSERT INTO preferences (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                rows,
            )
            self._conn.commit()

    def set_architecture_entry(
        self,
        key: str,
        category: str,
        title: str,
        content: str,
        related_modules: list[str] | None = None,
        source_fingerprint: str = "",
    ) -> None:
        """Persist an architectural knowledge record separate from chat history."""
        modules_json = json.dumps(list(related_modules or []))
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO architecture_knowledge (
                    key, category, title, content, related_modules, source_fingerprint, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    category = excluded.category,
                    title = excluded.title,
                    content = excluded.content,
                    related_modules = excluded.related_modules,
                    source_fingerprint = excluded.source_fingerprint,
                    updated_at = excluded.updated_at
                """,
                (
                    key.strip(),
                    category.strip().lower(),
                    title.strip()[:240],
                    content.strip()[:12000],
                    modules_json,
                    source_fingerprint.strip(),
                    _utc_now(),
                ),
            )
            self._conn.commit()

    def get_architecture_entry(self, key: str) -> dict[str, Any] | None:
        """Retrieve a single architectural knowledge entry by key."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT key, category, title, content, related_modules, source_fingerprint, updated_at
                FROM architecture_knowledge WHERE key = ?
                """,
                (key.strip(),),
            ).fetchone()
        if row is None:
            return None
        item = dict(row)
        try:
            item["related_modules"] = json.loads(item.get("related_modules") or "[]")
        except json.JSONDecodeError:
            item["related_modules"] = []
        return item

    def search_architecture_entries(
        self,
        query: str = "",
        category: str = "",
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        """Query architectural knowledge entries by keyword and optional category."""
        cat = category.strip().lower()
        needle = query.strip().casefold()
        with self._lock:
            if cat:
                rows = self._conn.execute(
                    """
                    SELECT key, category, title, content, related_modules, source_fingerprint, updated_at
                    FROM architecture_knowledge
                    WHERE category = ?
                    ORDER BY updated_at DESC
                    """,
                    (cat,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT key, category, title, content, related_modules, source_fingerprint, updated_at
                    FROM architecture_knowledge
                    ORDER BY updated_at DESC
                    """
                ).fetchall()
        results: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                mods = json.loads(item.get("related_modules") or "[]")
            except json.JSONDecodeError:
                mods = []
            item["related_modules"] = mods
            if needle:
                hay = f"{item['key']} {item['category']} {item['title']} {item['content']} {' '.join(mods)}".casefold()
                if needle not in hay:
                    continue
            results.append(item)
            if len(results) >= max(1, min(100, int(limit))):
                break
        return results

    def delete_architecture_entry(self, key: str) -> bool:
        """Delete an architectural knowledge entry by key."""
        with self._lock:
            cur = self._conn.execute("DELETE FROM architecture_knowledge WHERE key = ?", (key.strip(),))
            self._conn.commit()
            return cur.rowcount > 0

    def close(self) -> None:
        """Close the SQLite connection."""
        with self._lock:
            self._conn.close()
