CREATE TABLE IF NOT EXISTS notification_state (
  recipient_id TEXT PRIMARY KEY,
  action_id TEXT NOT NULL,
  action TEXT NOT NULL,
  event_id TEXT NOT NULL,
  source TEXT NOT NULL,
  occurred_at TEXT NOT NULL
);
