"""SQLite-backed durable outbox for Robin Relay notifications."""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path


class RelayOutbox:
    """Persist relay events before network delivery and retry them safely."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS relay_outbox (
                    event_id TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending'
                        CHECK(status IN ('pending', 'delivered')),
                    attempts INTEGER NOT NULL DEFAULT 0,
                    available_at REAL NOT NULL DEFAULT 0,
                    last_error TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    delivered_at REAL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_relay_outbox_pending
                ON relay_outbox(status, available_at, created_at)
                """
            )

    def enqueue(self, event_id: str, payload: dict) -> bool:
        """Store one event once. Returns True only for a newly inserted row."""
        now = time.time()
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO relay_outbox (event_id, payload_json, created_at)
                VALUES (?, ?, ?)
                ON CONFLICT(event_id) DO NOTHING
                """,
                (event_id, json.dumps(payload, ensure_ascii=False, separators=(",", ":")), now),
            )
            return cursor.rowcount > 0

    def due(self, limit: int = 20, max_attempts: int | None = None, *, robin_lane: bool | None = None) -> list[dict]:
        filters = ["status = 'pending'", "available_at <= ?"]
        params = [time.time()]
        if max_attempts is not None:
            filters.append("attempts < ?")
            params.append(max_attempts)
        if robin_lane is not None:
            filters.append("CASE WHEN json_valid(payload_json) THEN "
                           "(lower(json_extract(payload_json, '$.channel')) = 'robin') = ? ELSE 0 END")
            params.append(robin_lane)
        params.append(max(1, int(limit)))
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT event_id, payload_json, attempts FROM relay_outbox WHERE "
                + " AND ".join(filters) + " ORDER BY created_at LIMIT ?", params,
            ).fetchall()
        result = []
        for row in rows:
            try:
                payload = json.loads(row["payload_json"])
            except (TypeError, json.JSONDecodeError):
                payload = {}
            result.append({
                "event_id": row["event_id"],
                "payload": payload,
                "attempts": int(row["attempts"] or 0),
            })
        return result

    def mark_delivered(self, event_id: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE relay_outbox
                SET status = 'delivered', delivered_at = ?, last_error = ''
                WHERE event_id = ?
                """,
                (time.time(), event_id),
            )

    def mark_failed(self, event_id: str, error: object, *, base_delay: int = 15, max_delay: int = 900) -> None:
        now = time.time()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT attempts FROM relay_outbox WHERE event_id = ?",
                (event_id,),
            ).fetchone()
            attempts = int(row["attempts"] if row else 0) + 1
            delay = min(max_delay, base_delay * (2 ** min(attempts - 1, 6)))
            conn.execute(
                """
                UPDATE relay_outbox
                SET attempts = ?, available_at = ?, last_error = ?
                WHERE event_id = ? AND status = 'pending'
                """,
                (attempts, now + delay, str(error)[:500], event_id),
            )

    def pending_count(self) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS count FROM relay_outbox WHERE status = 'pending'"
            ).fetchone()
        return int(row["count"] or 0)

    def get(self, event_id: str) -> dict | None:
        """Return one row for diagnostics and focused tests."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM relay_outbox WHERE event_id = ?",
                (event_id,),
            ).fetchone()
        return dict(row) if row else None

    def prune_delivered(self, keep_days: int = 14) -> None:
        cutoff = time.time() - max(1, int(keep_days)) * 86400
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM relay_outbox WHERE status = 'delivered' AND delivered_at < ?",
                (cutoff,),
            )
