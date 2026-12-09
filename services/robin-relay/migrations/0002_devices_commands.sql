CREATE TABLE IF NOT EXISTS devices (
  id TEXT PRIMARY KEY,
  recipient_id TEXT NOT NULL,
  display_name TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  last_payload_json TEXT NOT NULL DEFAULT '{}',
  offline_after_seconds INTEGER NOT NULL DEFAULT 180,
  offline_alerted_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_devices_recipient_seen
  ON devices(recipient_id, last_seen_at DESC);

CREATE TABLE IF NOT EXISTS commands (
  id TEXT PRIMARY KEY,
  recipient_id TEXT NOT NULL,
  device_id TEXT NOT NULL,
  action TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  requested_at TEXT NOT NULL,
  claimed_at TEXT,
  completed_at TEXT,
  expires_at TEXT NOT NULL,
  result_text TEXT NOT NULL DEFAULT '',
  payload_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_commands_device_status
  ON commands(device_id, status, requested_at ASC);

CREATE INDEX IF NOT EXISTS idx_commands_recipient_time
  ON commands(recipient_id, requested_at DESC);
