"""Bounded hot queue plus a durable, coalescing overflow spool.

No credentials are stored here. The watchdog retains its current sender and
backoff. Entries are retired only after delivery or explicit recovery of the same fault.
"""
import sqlite3
import time
from pathlib import Path
from contextlib import contextmanager


@contextmanager
def _connect(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            conn.execute("CREATE TABLE IF NOT EXISTS alerts (key TEXT PRIMARY KEY, text TEXT NOT NULL, "
                         "created_at REAL NOT NULL, occurrences INTEGER NOT NULL DEFAULT 1)")
            yield conn
    finally:
        conn.close()


def stage_alert(state, text, key, path, limit=20):
    pending = state.setdefault('pending_alerts', [])
    for item in pending:
        if item.get('key') == key:
            item['occurrences'] = int(item.get('occurrences', 1)) + 1
            return
    now = time.time()
    if len(pending) < limit:
        pending.append(dict(key=key, text=text, created_at=now, attempts=0,
                            next_attempt=now, occurrences=1))
        return
    with _connect(path) as conn:
        conn.execute("INSERT INTO alerts (key,text,created_at) VALUES (?,?,?) "
                     "ON CONFLICT(key) DO UPDATE SET text=excluded.text, occurrences=occurrences+1",
                     (key, text, now))
        state['alert_overflow_pending'] = conn.execute('SELECT COUNT(*) FROM alerts').fetchone()[0]
    state['alert_overflow_total'] = int(state.get('alert_overflow_total', 0)) + 1
    state['last_alert_overflow_at'] = now


def refill_alerts(state, path, save, limit=20):
    if not Path(path).exists():
        return
    pending = state.setdefault('pending_alerts', [])
    if len(pending) >= limit:
        return
    old = list(pending)
    keys = {item.get('key') for item in pending}
    acknowledged = state.get('last_alert_keys') or {}
    with _connect(path) as conn:
        consumed = []
        for row in conn.execute('SELECT * FROM alerts ORDER BY created_at LIMIT ?', (limit,)):
            key = row['key']
            # Crash after JSON save but before spool removal must not create a
            # second pending item, including when that first item was delivered.
            if key in keys or float(acknowledged.get(key, 0)) >= row['created_at']:
                consumed.append(key)
            elif len(pending) < limit:
                pending.append(dict(row, attempts=0, next_attempt=0))
                keys.add(key)
                consumed.append(key)
        if consumed and not save(state):
            state['pending_alerts'] = old
            return
        conn.executemany('DELETE FROM alerts WHERE key=?', [(key,) for key in consumed])
        state['alert_overflow_pending'] = conn.execute('SELECT COUNT(*) FROM alerts').fetchone()[0]
    if consumed:
        save(state)


def discard_alerts(state, keys, path, save) -> int:
    """Remove obsolete pending/overflow alerts whose fault condition has already cleared."""
    targets = {str(k) for k in keys if k}
    if not targets:
        return 0
    pending = state.setdefault('pending_alerts', [])
    kept = [item for item in pending if str(item.get('key') or '') not in targets]
    removed = len(pending) - len(kept)
    overflow_removed = 0
    if Path(path).exists():
        with _connect(path) as conn:
            placeholders = ','.join('?' for _ in targets)
            cur = conn.execute(f'DELETE FROM alerts WHERE key IN ({placeholders})', tuple(targets))
            overflow_removed = max(0, cur.rowcount)
            state['alert_overflow_pending'] = conn.execute('SELECT COUNT(*) FROM alerts').fetchone()[0]
    if removed or overflow_removed:
        state['pending_alerts'] = kept
        save(state)
    return removed + overflow_removed
