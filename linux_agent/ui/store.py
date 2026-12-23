"""SQLite persistence for desktop-UI sessions, events and runtime settings."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT 'New conversation',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    pinned INTEGER NOT NULL DEFAULT 0,
    deleted_at TEXT,
    message_count INTEGER NOT NULL DEFAULT 0,
    last_preview TEXT NOT NULL DEFAULT '',
    last_seq INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS events (
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    type TEXT NOT NULL,
    ts TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (session_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_events_session_seq ON events(session_id, seq);
CREATE INDEX IF NOT EXISTS idx_sessions_updated ON sessions(updated_at DESC);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

SESSION_COLUMNS = (
    "id",
    "title",
    "created_at",
    "updated_at",
    "pinned",
    "deleted_at",
    "message_count",
    "last_preview",
    "last_seq",
)

_UPDATABLE = {"title", "updated_at", "pinned", "deleted_at", "message_count", "last_preview", "last_seq"}


class SessionStore:
    """Small thread-safe SQLite wrapper.

    The UI backend runs on one asyncio loop, but MCP/agent work happens on
    worker threads and tests may share a store, so sqlite access is serialized
    with a re-entrant lock.
    """

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=10)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass

    # ----------------------------------------------------------------- sessions
    def _row(self, row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        data = {key: row[key] for key in SESSION_COLUMNS}
        data["pinned"] = bool(data["pinned"])
        return data

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {', '.join(SESSION_COLUMNS)} FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
        return self._row(row)

    def upsert_session(self, data: dict[str, Any]) -> None:
        values = [
            data["id"],
            data.get("title", "New conversation"),
            data["created_at"],
            data.get("updated_at", data["created_at"]),
            int(bool(data.get("pinned", False))),
            data.get("deleted_at"),
            int(data.get("message_count", 0)),
            data.get("last_preview", ""),
            int(data.get("last_seq", 0)),
        ]
        placeholders = ", ".join("?" for _ in SESSION_COLUMNS)
        updates = ", ".join(
            f"{column} = excluded.{column}" for column in SESSION_COLUMNS if column != "id"
        )
        with self._lock:
            self._conn.execute(
                f"INSERT INTO sessions ({', '.join(SESSION_COLUMNS)}) VALUES ({placeholders}) "
                f"ON CONFLICT(id) DO UPDATE SET {updates}",
                values,
            )
            self._conn.commit()

    def update_session(self, session_id: str, **fields: Any) -> None:
        clean = {key: value for key, value in fields.items() if key in _UPDATABLE}
        if not clean:
            return
        if "pinned" in clean:
            clean["pinned"] = int(bool(clean["pinned"]))
        if "message_count" in clean:
            clean["message_count"] = int(clean["message_count"])
        if "last_seq" in clean:
            clean["last_seq"] = int(clean["last_seq"])
        assignments = ", ".join(f"{key} = ?" for key in clean)
        params = list(clean.values()) + [session_id]
        with self._lock:
            self._conn.execute(f"UPDATE sessions SET {assignments} WHERE id = ?", params)
            self._conn.commit()

    def list_sessions(
        self,
        *,
        include_deleted: bool = False,
        query: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if not include_deleted:
            clauses.append("deleted_at IS NULL")
        needle = (query or "").strip()
        if needle:
            pattern = f"%{needle}%"
            clauses.append(
                "(title LIKE ? COLLATE NOCASE OR last_preview LIKE ? COLLATE NOCASE "
                "OR EXISTS (SELECT 1 FROM events e WHERE e.session_id = sessions.id "
                "AND e.payload LIKE ? COLLATE NOCASE))"
            )
            params.extend([pattern, pattern, pattern])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            f"SELECT {', '.join(SESSION_COLUMNS)} FROM sessions {where} "
            "ORDER BY pinned DESC, updated_at DESC LIMIT ?"
        )
        params.append(max(1, min(int(limit), 2000)))
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [self._row(row) for row in rows if row is not None]

    def soft_delete(self, session_id: str, when: str) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE sessions SET deleted_at = ?, pinned = 0 WHERE id = ? AND deleted_at IS NULL",
                (when, session_id),
            )
            self._conn.commit()
        return cursor.rowcount > 0

    def restore(self, session_id: str) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE sessions SET deleted_at = NULL WHERE id = ? AND deleted_at IS NOT NULL",
                (session_id,),
            )
            self._conn.commit()
        return cursor.rowcount > 0

    def hard_delete(self, session_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
            self._conn.commit()

    # ------------------------------------------------------------------- events
    def append_event(
        self,
        session_id: str,
        event: dict[str, Any],
        *,
        message_count: int | None = None,
        last_preview: str | None = None,
        title: str | None = None,
    ) -> None:
        payload = {
            key: value
            for key, value in event.items()
            if key not in {"seq", "type", "ts"}
        }
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO events (session_id, seq, type, ts, payload) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    session_id,
                    int(event["seq"]),
                    str(event["type"]),
                    str(event["ts"]),
                    json.dumps(payload, ensure_ascii=False, default=str),
                ),
            )
            fields: dict[str, Any] = {
                "updated_at": event["ts"],
                "last_seq": int(event["seq"]),
            }
            if message_count is not None:
                fields["message_count"] = int(message_count)
            if last_preview is not None:
                fields["last_preview"] = last_preview
            if title is not None:
                fields["title"] = title
            assignments = ", ".join(f"{key} = ?" for key in fields)
            self._conn.execute(
                f"UPDATE sessions SET {assignments} WHERE id = ?",
                [*fields.values(), session_id],
            )
            self._conn.commit()

    def _event_from_row(self, row: sqlite3.Row) -> dict[str, Any]:
        payload = json.loads(row["payload"] or "{}")
        return {"seq": int(row["seq"]), "type": row["type"], "ts": row["ts"], **payload}

    def get_events(
        self,
        session_id: str,
        *,
        after: int = 0,
        limit: int | None = None,
        before: int | None = None,
    ) -> list[dict[str, Any]]:
        if before is not None:
            sql = (
                "SELECT seq, type, ts, payload FROM events WHERE session_id = ? AND seq < ? "
                "ORDER BY seq DESC"
            )
            params: list[Any] = [session_id, int(before)]
        else:
            sql = (
                "SELECT seq, type, ts, payload FROM events WHERE session_id = ? AND seq > ? "
                "ORDER BY seq ASC"
            )
            params = [session_id, int(after)]
        if limit is not None:
            sql += " LIMIT ?"
            params.append(max(1, int(limit)))
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        events = [self._event_from_row(row) for row in rows]
        if before is not None:
            events.reverse()
        return events

    def get_latest_events(self, session_id: str, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT seq, type, ts, payload FROM events WHERE session_id = ? "
                "ORDER BY seq DESC LIMIT ?",
                (session_id, max(1, int(limit))),
            ).fetchall()
        return [self._event_from_row(row) for row in reversed(rows)]

    def count_events(self, session_id: str) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS total FROM events WHERE session_id = ?", (session_id,)
            ).fetchone()
        return int(row["total"]) if row else 0

    def min_event_seq(self, session_id: str) -> int | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT MIN(seq) AS oldest FROM events WHERE session_id = ?", (session_id,)
            ).fetchone()
        return int(row["oldest"]) if row and row["oldest"] is not None else None

    def last_user_message(self, session_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT seq, type, ts, payload FROM events "
                "WHERE session_id = ? AND type = 'user_message' ORDER BY seq DESC LIMIT 1",
                (session_id,),
            ).fetchone()
        return self._event_from_row(row) if row else None

    def delete_events_from(self, session_id: str, seq: int) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM events WHERE session_id = ? AND seq >= ?", (session_id, int(seq))
            )
            self._recount_locked(session_id)
            self._conn.commit()

    def delete_events_after(self, session_id: str, seq: int) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM events WHERE session_id = ? AND seq > ?", (session_id, int(seq))
            )
            self._recount_locked(session_id)
            self._conn.commit()

    def _recount_locked(self, session_id: str) -> None:
        rows = self._conn.execute(
            "SELECT type, payload FROM events WHERE session_id = ? ORDER BY seq ASC",
            (session_id,),
        ).fetchall()
        count = 0
        preview = ""
        for row in rows:
            payload = json.loads(row["payload"] or "{}")
            if row["type"] == "user_message":
                count += 1
                preview = str(payload.get("content", ""))
            elif row["type"] == "assistant_message" and payload.get("final", True):
                count += 1
                preview = str(payload.get("content", ""))
        self._conn.execute(
            "UPDATE sessions SET message_count = ?, last_preview = ? WHERE id = ?",
            (count, preview[:140].replace("\n", " "), session_id),
        )

    # ----------------------------------------------------------------- settings
    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except (TypeError, json.JSONDecodeError):
            return default

    def set_setting(self, key: str, value: Any) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value, ensure_ascii=False)),
            )
            self._conn.commit()

    def all_settings(self) -> dict[str, Any]:
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM settings").fetchall()
        result: dict[str, Any] = {}
        for row in rows:
            try:
                result[row["key"]] = json.loads(row["value"])
            except (TypeError, json.JSONDecodeError):
                continue
        return result
