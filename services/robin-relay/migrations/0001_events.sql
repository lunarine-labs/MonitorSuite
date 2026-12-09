CREATE TABLE IF NOT EXISTS events (
  id TEXT PRIMARY KEY,
  recipient_id TEXT NOT NULL,
  event_type TEXT NOT NULL,
  source TEXT NOT NULL,
  title TEXT NOT NULL,
  body TEXT NOT NULL DEFAULT '',
  occurred_at TEXT NOT NULL,
  received_at TEXT NOT NULL,
  acknowledged_at TEXT,
  payload_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_events_recipient_time
  ON events(recipient_id, occurred_at DESC);

CREATE INDEX IF NOT EXISTS idx_events_unread
  ON events(recipient_id, acknowledged_at, occurred_at DESC);
