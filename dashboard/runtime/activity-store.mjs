import { DatabaseSync } from "node:sqlite";
import { mkdir, readFile } from "node:fs/promises";
import path from "node:path";
import { overlaps } from "./activity-sources.mjs";

function sourceIdFromLabel(label = "") {
  const value = String(label);
  if (/抖音/i.test(value)) return "douyin_live";
  if (/B站|哔哩|bili/i.test(value)) return "bili_live";
  if (/Twitch/i.test(value)) return "twitch_live";
  return "local_live";
}

function sourceName(id) {
  return { douyin_live: "抖音直播", bili_live: "B站直播", twitch_live: "Twitch直播" }[id] || "本机直播";
}

function iso(value) {
  const timestamp = new Date(value ?? "").getTime();
  return Number.isFinite(timestamp) ? new Date(timestamp).toISOString() : "";
}

function normalize(session) {
  const sourceId = String(session.sourceId || "local_live").split(":")[0];
  return { ...session, sourceId, sourceName: session.sourceName || sourceName(sourceId) };
}

function score(row) {
  return row.evidence ? 3 : row.manual ? 2 : row.importedFrom ? 0 : 1;
}

function sameRoom(left, right) {
  // Legacy/manual rows had no identity. Preserve the old overlap heuristic
  // for those, but never substitute one known room for a different known room.
  return !left.roomKey || !right.roomKey || String(left.roomKey) === String(right.roomKey);
}

function deduplicate(rows) {
  const kept = [];
  rows.sort((a, b) => score(b) - score(a) || a.startedAt.localeCompare(b.startedAt));
  for (const row of rows) {
    const rank = score(row);
    if (rank < 3 && kept.some(other => {
      if (other.sourceId !== row.sourceId || !sameRoom(row, other) || score(other) <= rank) return false;
      return overlaps(row, other, { strict: Boolean(row.manual) });
    })) continue;
    kept.push(row);
  }
  return kept.sort((a, b) => b.startedAt.localeCompare(a.startedAt));
}

export class ActivityStore {
  constructor(legacyPath) {
    this.legacyPath = legacyPath;
    this.filePath = path.join(path.dirname(legacyPath), path.basename(legacyPath, ".json") + ".sqlite");
  }

  async init() {
    await mkdir(path.dirname(this.filePath), { recursive: true });
    this.db = new DatabaseSync(this.filePath);
    this.db.exec(`
      PRAGMA busy_timeout = 5000;
      PRAGMA journal_mode = WAL;
      CREATE TABLE IF NOT EXISTS live_sessions (
        id TEXT PRIMARY KEY, started_at TEXT NOT NULL, ended_at TEXT,
        source_id TEXT NOT NULL, data TEXT NOT NULL, hidden INTEGER NOT NULL DEFAULT 0
      );
      CREATE INDEX IF NOT EXISTS live_sessions_start ON live_sessions(started_at DESC);
      CREATE TABLE IF NOT EXISTS activity_migrations (name TEXT PRIMARY KEY);
    `);
    this.upsert = this.db.prepare(`
      INSERT INTO live_sessions(id, started_at, ended_at, source_id, data) VALUES (?, ?, ?, ?, ?)
      ON CONFLICT(id) DO UPDATE SET ended_at=excluded.ended_at, data=excluded.data
      WHERE (live_sessions.ended_at IS NULL OR excluded.ended_at IS NOT NULL) AND live_sessions.data != excluded.data
    `);
    if (!this.db.prepare("SELECT 1 FROM activity_migrations WHERE name = ?").get("legacy-json")) {
      let legacy = {};
      try { legacy = JSON.parse(await readFile(this.legacyPath, "utf8")); }
      catch (error) { if (error.code !== "ENOENT") throw error; }
      this.transaction(() => {
        for (const row of [...(legacy.sessions || []), ...Object.values(legacy.active || {})]) this.put(row);
        this.db.prepare("INSERT OR IGNORE INTO activity_migrations VALUES (?)").run("legacy-json");
      });
    }
    return this;
  }

  transaction(run) {
    this.db.exec("BEGIN IMMEDIATE");
    try {
      const result = run();
      this.db.exec("COMMIT");
      return result;
    } catch (error) {
      this.db.exec("ROLLBACK");
      throw error;
    }
  }

  put(session) {
    const row = normalize(session);
    const startedAt = iso(row.startedAt);
    const endedAt = row.endedAt ? iso(row.endedAt) : null;
    if (!row.id || !startedAt || (row.endedAt && (!endedAt || endedAt <= startedAt))) return 0;
    return this.upsert.run(row.id, startedAt, endedAt, row.sourceId,
                           JSON.stringify({ ...row, startedAt, endedAt })).changes;
  }

  list({ includeActive = true, since = "", until = "9999" } = {}) {
    const rows = this.db.prepare(`
      SELECT data, hidden FROM live_sessions WHERE started_at >= ? AND started_at < ?
      AND (? OR ended_at IS NOT NULL)
    `).all(since, until, Number(includeActive)).map(row => ({ ...JSON.parse(row.data), hidden: row.hidden }));
    return deduplicate(rows).filter(row => !row.hidden).map(row => {
      const visible = { ...row };
      delete visible.hidden;
      return visible;
    });
  }

  years() {
    return [...new Set(this.list().map(session =>
      new Date(Date.parse(session.startedAt) + 8 * 3600000).getUTCFullYear()))];
  }

  syncEvidence(rows, { closedBiliRooms = [] } = {}) {
    return this.transaction(() => {
      let changes = 0;
      for (const row of rows) changes += this.put(row);
      // If the B站 process recovered without a closing row, keep the observed
      // start and mark the missing end instead of inventing a duration.
      const active = this.db.prepare(`
        SELECT data FROM live_sessions WHERE source_id='bili_live' AND ended_at IS NULL AND hidden=0
      `).all();
      for (const { data } of active) {
        const row = JSON.parse(data);
        if (!row.incomplete && row.evidence && closedBiliRooms.some(room =>
          room.id === row.roomKey && room.activeId !== row.id)) {
          changes += this.put({ ...row, incomplete: true });
        }
      }
      return changes;
    });
  }

  async observe({ sourceId, sourceName: label, active, timestamp, key = "", title = "", url = "" }) {
    const observedAt = iso(timestamp);
    if (!observedAt || !sourceId) return null;
    const roomKey = key || sourceId;
    return this.transaction(() => {
      const saved = this.db.prepare(`
        SELECT data FROM live_sessions WHERE source_id=? AND ended_at IS NULL AND hidden=0
          AND json_extract(data, '$.roomKey') IS ? AND json_extract(data, '$.evidence') IS NULL
        ORDER BY started_at DESC LIMIT 1
      `).get(sourceId, key || null);
      const current = saved ? JSON.parse(saved.data) : null;
      if (active && !current) {
        const session = { id: roomKey + ":" + observedAt, sourceId, sourceName: label || sourceName(sourceId),
                          roomKey: key || null, title, url, startedAt: observedAt, endedAt: null,
                          estimatedStart: true };
        this.put(session);
        return { type: "start", session };
      }
      if (!active && current && observedAt > current.startedAt) {
        const session = { ...current, endedAt: observedAt, estimatedEnd: true };
        this.put(session);
        return { type: "end", session };
      }
      return null;
    });
  }

  async addManual({ sourceId, startedAt, endedAt } = {}) {
    const source = ["bili_live", "douyin_live", "twitch_live"].includes(sourceId) ? sourceId : "local_live";
    const start = iso(startedAt), end = iso(endedAt);
    if (!start || !end || end <= start) {
      return { ok: false, error: "时间无效：结束时间必须晚于开始时间" };
    }
    return this.transaction(() => {
      const candidate = { id: [source, start, end].join(":"), sourceId: source, startedAt: start,
                          endedAt: end, manual: true };
      if (this.list({ includeActive: false }).some(row => row.sourceId === source && overlaps(candidate, row))) {
        return { ok: false, error: "与已有记录时间重叠" };
      }
      this.put(candidate);
      this.db.prepare("UPDATE live_sessions SET hidden=0 WHERE id=?").run(candidate.id);
      return { ok: true, id: candidate.id };
    });
  }

  async removeSession(id) {
    const result = this.db.prepare("UPDATE live_sessions SET hidden=1 WHERE id=? AND hidden=0").run(id);
    return result.changes ? { ok: true } : { ok: false, error: "记录不存在" };
  }

  async importLegacy(payload = {}) {
    const rows = Array.isArray(payload.sessions) ? payload.sessions.slice(0, 10000) : [];
    return this.transaction(() => {
      let imported = 0;
      for (const row of rows) {
        const startedAt = iso(row?.startedAt), endedAt = iso(row?.endedAt);
        if (!startedAt || !endedAt || endedAt <= startedAt) continue;
        const labels = Array.isArray(row.sources) && row.sources.length ? row.sources : ["本机直播"];
        for (const sourceId of new Set(labels.map(sourceIdFromLabel))) {
          const id = [sourceId, startedAt, endedAt].join(":");
          if (this.db.prepare("SELECT 1 FROM live_sessions WHERE id=?").get(id)) continue;
          imported += this.put({ id, sourceId, startedAt, endedAt, importedFrom: "browser-local-v1" });
        }
      }
      const total = this.db.prepare("SELECT count(*) AS total FROM live_sessions WHERE hidden=0").get().total;
      return { ok: true, imported, total };
    });
  }

  close() { this.db?.close(); }
}
