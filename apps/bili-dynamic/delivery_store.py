"""SQLite-backed delivery outbox for reliable notification retries."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path


class DeliveryStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        return conn

    def _init_schema(self):
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS delivery_outbox (
                    dynamic_id TEXT PRIMARY KEY,
                    watch_name TEXT NOT NULL,
                    author_name TEXT NOT NULL,
                    priority TEXT NOT NULL CHECK(priority IN ('urgent', 'normal')),
                    payload_json TEXT NOT NULL,
                    published_at REAL,
                    detected_at REAL,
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
            # Existing installations are migrated in place. Nullable columns keep
            # old rows honest: historical detection time must not be fabricated.
            columns = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(delivery_outbox)").fetchall()
            }
            if "published_at" not in columns:
                conn.execute("ALTER TABLE delivery_outbox ADD COLUMN published_at REAL")
            if "detected_at" not in columns:
                conn.execute("ALTER TABLE delivery_outbox ADD COLUMN detected_at REAL")
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_outbox_pending
                ON delivery_outbox(status, priority, available_at, created_at)
                """
            )

    def enqueue(self, watch_name, author_name, priority, parsed_items, force=False):
        """Durably enqueue items. Returns IDs known to be stored in the outbox."""
        now = time.time()
        stored = []
        with self._connect() as conn:
            for parsed in parsed_items:
                dynamic_id = str(parsed.get("id_str") or "")
                if not dynamic_id:
                    continue
                values = (
                    dynamic_id,
                    watch_name or "",
                    author_name or "",
                    priority,
                    json.dumps(parsed, ensure_ascii=False, separators=(",", ":")),
                    float(parsed["_pub_ts"]) if parsed.get("_pub_ts") else None,
                    float(parsed["_detected_at_ts"]) if parsed.get("_detected_at_ts") else None,
                    now,
                )
                if force:
                    conn.execute(
                        """
                        INSERT INTO delivery_outbox (
                            dynamic_id, watch_name, author_name, priority,
                            payload_json, published_at, detected_at, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(dynamic_id) DO UPDATE SET
                            watch_name = excluded.watch_name,
                            author_name = excluded.author_name,
                            priority = excluded.priority,
                            payload_json = excluded.payload_json,
                            published_at = excluded.published_at,
                            detected_at = excluded.detected_at,
                            status = 'pending', attempts = 0, available_at = 0,
                            last_error = '', created_at = excluded.created_at,
                            delivered_at = NULL
                        """,
                        values,
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO delivery_outbox (
                            dynamic_id, watch_name, author_name, priority,
                            payload_json, published_at, detected_at, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(dynamic_id) DO NOTHING
                        """,
                        values,
                    )
                row = conn.execute(
                    "SELECT dynamic_id FROM delivery_outbox WHERE dynamic_id = ?",
                    (dynamic_id,),
                ).fetchone()
                if row:
                    stored.append(dynamic_id)
        return stored

    def pending(self, priorities=None, limit=500):
        priorities = tuple(priorities or ("urgent", "normal"))
        placeholders = ",".join("?" for _ in priorities)
        query = f"""
            SELECT * FROM delivery_outbox
            WHERE status = 'pending'
              AND priority IN ({placeholders})
              AND available_at <= ?
            ORDER BY CASE priority WHEN 'urgent' THEN 0 ELSE 1 END, created_at
            LIMIT ?
        """
        with self._connect() as conn:
            rows = conn.execute(query, (*priorities, time.time(), int(limit))).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            try:
                item["parsed"] = json.loads(item.pop("payload_json"))
            except (TypeError, json.JSONDecodeError):
                item["parsed"] = {}
            result.append(item)
        return result

    def mark_delivered(self, dynamic_ids):
        ids = [str(x) for x in dynamic_ids if x]
        if not ids:
            return
        placeholders = ",".join("?" for _ in ids)
        with self._connect() as conn:
            conn.execute(
                f"""
                UPDATE delivery_outbox
                SET status = 'delivered', delivered_at = ?, last_error = ''
                WHERE dynamic_id IN ({placeholders})
                """,
                (time.time(), *ids),
            )

    def mark_failed(self, dynamic_ids, error, base_delay=30, max_delay=3600):
        ids = [str(x) for x in dynamic_ids if x]
        if not ids:
            return
        error_text = str(error)[:500]
        now = time.time()
        with self._connect() as conn:
            for dynamic_id in ids:
                row = conn.execute(
                    "SELECT attempts FROM delivery_outbox WHERE dynamic_id = ?",
                    (dynamic_id,),
                ).fetchone()
                attempts = int(row["attempts"] if row else 0) + 1
                delay = min(float(base_delay) * (2 ** (attempts - 1)), float(max_delay))
                conn.execute(
                    """
                    UPDATE delivery_outbox
                    SET attempts = ?, available_at = ?, last_error = ?
                    WHERE dynamic_id = ? AND status = 'pending'
                    """,
                    (attempts, now + delay, error_text, dynamic_id),
                )

    def count_pending(self):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS count FROM delivery_outbox WHERE status = 'pending'"
            ).fetchone()
        return int(row["count"])

    def health_snapshot(self, now=None):
        """Return queue health without mutating delivery state."""
        now = float(time.time() if now is None else now)
        with self._connect() as conn:
            pending = conn.execute(
                """
                SELECT COUNT(*) AS count,
                       MIN(created_at) AS oldest_created_at,
                       MAX(attempts) AS max_attempts,
                       SUM(CASE WHEN available_at <= ? THEN 1 ELSE 0 END) AS due_count
                FROM delivery_outbox
                WHERE status = 'pending'
                """,
                (now,),
            ).fetchone()
            delivered = conn.execute(
                "SELECT MAX(delivered_at) AS last_success FROM delivery_outbox WHERE status = 'delivered'"
            ).fetchone()

        oldest_created_at = pending["oldest_created_at"]
        return {
            "delivery_pending_count": int(pending["count"] or 0),
            "delivery_due_count": int(pending["due_count"] or 0),
            "delivery_oldest_pending_age_sec": (
                max(0, int(now - float(oldest_created_at))) if oldest_created_at is not None else 0
            ),
            "delivery_max_attempts": int(pending["max_attempts"] or 0),
            "last_delivery_success_ts": float(delivered["last_success"] or 0),
        }

    def verify_writable(self):
        """Verify database integrity and write-lock availability without changing rows."""
        with self._connect() as conn:
            integrity = conn.execute("PRAGMA quick_check").fetchone()[0]
            if integrity != "ok":
                raise RuntimeError(f"delivery.db quick_check={integrity}")
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE delivery_outbox SET last_error = last_error WHERE 0")
            conn.rollback()
        return True

    def prune_delivered(self, keep_days=30):
        cutoff = time.time() - max(int(keep_days), 1) * 86400
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM delivery_outbox WHERE status = 'delivered' AND delivered_at < ?",
                (cutoff,),
            )
