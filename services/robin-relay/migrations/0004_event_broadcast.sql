ALTER TABLE events ADD COLUMN broadcast_at TEXT;
UPDATE events SET broadcast_at = received_at;
