import { DatabaseSync } from "node:sqlite";
import { mkdirSync } from "node:fs";
import { createHash } from "node:crypto";
import path from "node:path";
import { randomToken, encryptField } from "./crypto.mjs";

const SCHEMA = `
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,
  email TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL,
  verified INTEGER NOT NULL DEFAULT 0,
  consent_at TEXT NOT NULL DEFAULT '',
  music_enabled INTEGER NOT NULL DEFAULT 0,
  pet_enabled INTEGER NOT NULL DEFAULT 0,
  access_level TEXT NOT NULL DEFAULT 'standard',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS invites (
  id TEXT PRIMARY KEY,
  code_hash TEXT UNIQUE NOT NULL,
  code_prefix TEXT NOT NULL,
  kind TEXT NOT NULL,
  max_uses INTEGER NOT NULL DEFAULT 1,
  uses INTEGER NOT NULL DEFAULT 0,
  expires_at TEXT NOT NULL DEFAULT '',
  enabled INTEGER NOT NULL DEFAULT 1,
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at INTEGER NOT NULL,
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS credentials (
  user_id TEXT NOT NULL,
  type TEXT NOT NULL,
  enc_blob TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  cookie_status TEXT NOT NULL DEFAULT '',
  cookie_checked_at TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (user_id, type),
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS targets (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  key TEXT NOT NULL,
  name TEXT NOT NULL DEFAULT '',
  enabled INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  UNIQUE (user_id, kind, key),
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS channels (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  type TEXT NOT NULL,
  enc_config TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS target_state (
  target_id TEXT PRIMARY KEY,
  last_state TEXT NOT NULL DEFAULT '',
  last_key TEXT NOT NULL DEFAULT '',
  last_seen TEXT NOT NULL DEFAULT '',
  FOREIGN KEY (target_id) REFERENCES targets(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS deliveries (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  target_id TEXT,
  channel_id TEXT,
  event TEXT NOT NULL,
  ok INTEGER NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS delivery_outbox (
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL, target_id TEXT NOT NULL,
  channel_id TEXT NOT NULL, event TEXT NOT NULL, payload_blob TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0, available_at INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
  FOREIGN KEY(target_id) REFERENCES targets(id) ON DELETE CASCADE,
  FOREIGN KEY(channel_id) REFERENCES channels(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS feedback (
  id TEXT PRIMARY KEY,
  reply_to TEXT NOT NULL DEFAULT '',
  message TEXT NOT NULL,
  client_ip TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS surveys (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  questions_json TEXT NOT NULL,
  open INTEGER NOT NULL DEFAULT 1,
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS survey_responses (
  id TEXT PRIMARY KEY,
  survey_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  answers_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE (survey_id, user_id),
  FOREIGN KEY (survey_id) REFERENCES surveys(id) ON DELETE CASCADE,
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_targets_user ON targets(user_id);
CREATE INDEX IF NOT EXISTS idx_channels_user ON channels(user_id);
CREATE INDEX IF NOT EXISTS idx_deliveries_user ON deliveries(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_invites_created ON invites(created_at);
CREATE INDEX IF NOT EXISTS idx_survey_responses ON survey_responses(survey_id, created_at);
`;

function inviteHash(code) {
  return createHash("sha256").update(String(code || "").trim().toUpperCase()).digest("hex");
}

export class HubStore {
  constructor(dbPath) {
    this.dbPath = dbPath;
    this.db = null;
  }

  init() {
    if (this.dbPath !== ":memory:") {
      mkdirSync(path.dirname(this.dbPath), { recursive: true });
    }
    this.db = new DatabaseSync(this.dbPath);
    this.db.exec("PRAGMA journal_mode = WAL;");
    this.db.exec("PRAGMA foreign_keys = ON;");
    this.db.exec(SCHEMA);
    this.migrate();
    return this;
  }

  // Add columns introduced after a database was first created. Safe to run on
  // every start: it only adds a column when it is missing.
  migrate() {
    const ensureColumn = (table, column, definition) => {
      const cols = this.db.prepare(`PRAGMA table_info(${table})`).all();
      if (!cols.some((c) => c.name === column)) {
        this.db.exec(`ALTER TABLE ${table} ADD COLUMN ${column} ${definition}`);
      }
    };
    ensureColumn("users", "consent_at", "TEXT NOT NULL DEFAULT ''");
    ensureColumn("users", "music_enabled", "INTEGER NOT NULL DEFAULT 0");
    ensureColumn("users", "pet_enabled", "INTEGER NOT NULL DEFAULT 0");
    ensureColumn("users", "access_level", "TEXT NOT NULL DEFAULT 'standard'");
    ensureColumn("users", "totp_secret", "TEXT NOT NULL DEFAULT ''");
    ensureColumn("users", "totp_enabled", "INTEGER NOT NULL DEFAULT 0");
    ensureColumn("credentials", "cookie_status", "TEXT NOT NULL DEFAULT ''");
    ensureColumn("credentials", "cookie_checked_at", "TEXT NOT NULL DEFAULT ''");
    ensureColumn("targets", "poll_error", "TEXT NOT NULL DEFAULT ''");
    ensureColumn("targets", "last_checked_at", "TEXT NOT NULL DEFAULT ''");
  }

  close() {
    this.db?.close();
    this.db = null;
  }

  // ---- users ----
  createUser({ email, passwordHash, consentAt = "", accessLevel = "standard", musicEnabled = false, petEnabled = false }) {
    const id = randomToken(16);
    const createdAt = new Date().toISOString();
    this.db
      .prepare("INSERT INTO users (id, email, password_hash, verified, consent_at, music_enabled, pet_enabled, access_level, created_at) VALUES (?, ?, ?, 0, ?, ?, ?, ?, ?)")
      .run(id, email, passwordHash, consentAt || "", musicEnabled ? 1 : 0, petEnabled ? 1 : 0, accessLevel, createdAt);
    return { id, email, verified: 0, consent_at: consentAt || "", music_enabled: musicEnabled ? 1 : 0, pet_enabled: petEnabled ? 1 : 0, access_level: accessLevel, created_at: createdAt };
  }

  userByEmail(email) {
    return this.db.prepare("SELECT * FROM users WHERE email = ?").get(email) || null;
  }

  userById(id) {
    return this.db.prepare("SELECT * FROM users WHERE id = ?").get(id) || null;
  }

  setPasswordHash(userId, passwordHash) {
    return this.db.prepare("UPDATE users SET password_hash = ? WHERE id = ?").run(passwordHash, userId).changes > 0;
  }

  deleteUser(id) {
    // ON DELETE CASCADE clears sessions/credentials/targets/channels.
    this.db.prepare("DELETE FROM deliveries WHERE user_id = ?").run(id);
    this.db.prepare("DELETE FROM users WHERE id = ?").run(id);
  }

  // ---- admin ----
  listUsers() {
    return this.db
      .prepare("SELECT id, email, verified, music_enabled, pet_enabled, access_level, created_at FROM users ORDER BY created_at DESC")
      .all();
  }

  setFeatureAccess(userId, { musicEnabled, petEnabled }) {
    const info = this.db
      .prepare("UPDATE users SET music_enabled = ?, pet_enabled = ? WHERE id = ?")
      .run(musicEnabled ? 1 : 0, petEnabled ? 1 : 0, userId);
    return info.changes > 0;
  }

  // ---- TOTP two-factor ----
  // Secret is stored encrypted (AES-GCM blob from encryptField); enabled only
  // flips to 1 after the user proves they scanned it with a valid code.
  setTotpSecret(userId, encSecret) {
    return this.db
      .prepare("UPDATE users SET totp_secret = ?, totp_enabled = 0 WHERE id = ?")
      .run(encSecret, userId).changes > 0;
  }

  setTotpEnabled(userId, enabled) {
    const info = enabled
      ? this.db.prepare("UPDATE users SET totp_enabled = 1 WHERE id = ? AND totp_secret != ''").run(userId)
      : this.db.prepare("UPDATE users SET totp_enabled = 0, totp_secret = '' WHERE id = ?").run(userId);
    return info.changes > 0;
  }

  setMusicEnabled(userId, enabled) {
    const user = this.userById(userId);
    return user ? this.setFeatureAccess(userId, { musicEnabled: enabled, petEnabled: Boolean(user.pet_enabled) }) : false;
  }

  setPetEnabled(userId, enabled) {
    const user = this.userById(userId);
    return user ? this.setFeatureAccess(userId, { musicEnabled: Boolean(user.music_enabled), petEnabled: enabled }) : false;
  }

  // ---- invite codes ----
  createInvite({ kind, maxUses, expiresAt = "", createdBy }) {
    const id = randomToken(12);
    const raw = randomToken(9).toUpperCase();
    const code = `OF-${raw.slice(0, 6)}-${raw.slice(6, 12)}-${raw.slice(12, 18)}`;
    const createdAt = new Date().toISOString();
    this.db
      .prepare("INSERT INTO invites (id, code_hash, code_prefix, kind, max_uses, uses, expires_at, enabled, created_by, created_at) VALUES (?, ?, ?, ?, ?, 0, ?, 1, ?, ?)")
      .run(id, inviteHash(code), code.slice(0, 9), kind, maxUses, expiresAt || "", createdBy, createdAt);
    return {
      id,
      code,
      code_prefix: code.slice(0, 9),
      kind,
      max_uses: maxUses,
      uses: 0,
      expires_at: expiresAt || "",
      enabled: 1,
      created_by: createdBy,
      created_at: createdAt,
    };
  }

  listInvites() {
    return this.db
      .prepare("SELECT id, code_prefix, kind, max_uses, uses, expires_at, enabled, created_by, created_at FROM invites ORDER BY created_at DESC")
      .all();
  }

  validInvite(code) {
    const row = this.db.prepare("SELECT * FROM invites WHERE code_hash = ?").get(inviteHash(code));
    if (!row || !row.enabled || row.uses >= row.max_uses) return null;
    if (row.expires_at && new Date(row.expires_at).getTime() <= Date.now()) return null;
    return row;
  }

  consumeInvite(id) {
    const info = this.db
      .prepare("UPDATE invites SET uses = uses + 1 WHERE id = ? AND enabled = 1 AND uses < max_uses AND (expires_at = '' OR expires_at > ?)")
      .run(id, new Date().toISOString());
    return info.changes > 0;
  }

  disableInvite(id) {
    return this.db.prepare("UPDATE invites SET enabled = 0 WHERE id = ?").run(id).changes > 0;
  }

  // ---- sessions ----
  createSession(userId, ttlMs) {
    const token = randomToken(32);
    const now = new Date();
    this.db
      .prepare("INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)")
      .run(token, userId, now.toISOString(), now.getTime() + ttlMs);
    return token;
  }

  sessionUser(token) {
    if (!token) return null;
    const row = this.db.prepare("SELECT * FROM sessions WHERE token = ?").get(token);
    if (!row) return null;
    if (Number(row.expires_at) < Date.now()) {
      this.deleteSession(token);
      return null;
    }
    return this.userById(row.user_id);
  }

  deleteSession(token) {
    this.db.prepare("DELETE FROM sessions WHERE token = ?").run(token);
  }

  // 改密后踢掉该用户其他设备的会话，保留当前这一个。返回被清除的数量。
  deleteOtherSessions(userId, keepToken) {
    return this.db
      .prepare("DELETE FROM sessions WHERE user_id = ? AND token != ?")
      .run(userId, String(keepToken || "")).changes;
  }

  // Purge sessions that have already expired. Returns the number removed.
  deleteExpiredSessions() {
    return this.db.prepare("DELETE FROM sessions WHERE expires_at < ?").run(Date.now()).changes;
  }

  // ---- credentials (per user, one row per type, e.g. "bili_cookie") ----
  putCredential(userId, type, encBlob) {
    this.db
      .prepare(
        "INSERT INTO credentials (user_id, type, enc_blob, updated_at) VALUES (?, ?, ?, ?) " +
        "ON CONFLICT(user_id, type) DO UPDATE SET enc_blob = excluded.enc_blob, updated_at = excluded.updated_at",
      )
      .run(userId, type, encBlob, new Date().toISOString());
  }

  getCredential(userId, type) {
    return this.db
      .prepare("SELECT * FROM credentials WHERE user_id = ? AND type = ?")
      .get(userId, type) || null;
  }

  deleteCredential(userId, type) {
    this.db.prepare("DELETE FROM credentials WHERE user_id = ? AND type = ?").run(userId, type);
  }

  // Records whether a stored cookie still authenticates, for user-facing feedback.
  setCookieHealth(userId, status) {
    this.db
      .prepare("UPDATE credentials SET cookie_status = ?, cookie_checked_at = ? WHERE user_id = ? AND type = 'bili_cookie'")
      .run(status, new Date().toISOString(), userId);
  }

  cookieHealth(userId) {
    const row = this.db
      .prepare("SELECT cookie_status, cookie_checked_at FROM credentials WHERE user_id = ? AND type = 'bili_cookie'")
      .get(userId);
    if (!row) return { hasCookie: false, status: "", checkedAt: "" };
    return { hasCookie: true, status: row.cookie_status || "", checkedAt: row.cookie_checked_at || "" };
  }

  // ---- targets ----
  listTargets(userId) {
    return this.db
      .prepare("SELECT * FROM targets WHERE user_id = ? ORDER BY created_at DESC")
      .all(userId);
  }

  setTargetHealth(userId, targetId, error) {
    this.db.prepare("UPDATE targets SET poll_error=?, last_checked_at=? WHERE id=? AND user_id=?")
      .run(String(error || "").slice(0, 300), new Date().toISOString(), targetId, userId);
  }

  observeTarget(userId, target, state, event, message) {
    // 边沿状态与待发事件同一事务提交；外部网络不参与数据库事务。
    this.db.exec("BEGIN IMMEDIATE");
    try {
      if (!this.db.prepare("SELECT 1 FROM targets WHERE id=? AND user_id=? AND enabled=1").get(target.id, userId)) {
        this.db.exec("ROLLBACK");
        return;
      }
      const old = this.getState(target.id);
      const changed = event === "live_start"
        ? old?.last_state && old.last_state !== "LIVE" && state.lastState === "LIVE"
        : old?.last_key && old.last_key !== state.lastKey;
      this.setState(target.id, state);
      if (changed) {
        for (const channel of this.enabledChannels(userId)) {
          this.db.prepare("INSERT INTO delivery_outbox (id,user_id,target_id,channel_id,event,payload_blob,created_at) VALUES (?,?,?,?,?,?,?)")
            .run(randomToken(16), userId, target.id, channel.id, event,
              encryptField(JSON.stringify(message)), new Date().toISOString());
        }
      }
      this.db.exec("COMMIT");
    } catch (error) {
      this.db.exec("ROLLBACK");
      throw error;
    }
  }

  pendingDeliveries(limit = 100) {
    return this.db.prepare(`SELECT o.*, c.type, c.enc_config FROM delivery_outbox o
      JOIN channels c ON c.id=o.channel_id AND c.user_id=o.user_id AND c.enabled=1
      JOIN targets t ON t.id=o.target_id AND t.user_id=o.user_id AND t.enabled=1
      WHERE o.available_at<=? ORDER BY o.available_at,o.created_at LIMIT ?`).all(Date.now(), limit);
  }

  observeDynamics(userId, target, entries, expectedKey) {
    if (!entries.length) return;
    this.db.exec("BEGIN IMMEDIATE");
    try {
      const current = this.getState(target.id)?.last_key || "";
      if (current === expectedKey && this.db.prepare(
        "SELECT 1 FROM targets WHERE id=? AND user_id=? AND enabled=1",
      ).get(target.id, userId)) {
        const newest = entries.at(-1).key;
        if (current) {
          const channels = this.enabledChannels(userId);
          const queue = this.db.prepare("INSERT INTO delivery_outbox (id,user_id,target_id,channel_id,event,payload_blob,created_at) VALUES (?,?,?,?,'dynamic_new',?,?)");
          for (const { key, message } of entries) {
            if (key === current) continue;
            for (const channel of channels) {
              queue.run(randomToken(16), userId, target.id, channel.id,
                encryptField(JSON.stringify(message)), new Date().toISOString());
            }
          }
        }
        this.setState(target.id, { lastState: "", lastKey: newest });
      }
      this.db.exec("COMMIT");
    } catch (error) {
      this.db.exec("ROLLBACK");
      throw error;
    }
  }

  finishDelivery(item, ok, detail) {
    this.db.exec("BEGIN IMMEDIATE");
    try {
      this.logDelivery({ userId: item.user_id, targetId: item.target_id, channelId: item.channel_id,
        event: item.event, ok, detail });
      if (ok) this.db.prepare("DELETE FROM delivery_outbox WHERE id=?").run(item.id);
      else this.db.prepare("UPDATE delivery_outbox SET attempts=attempts+1, available_at=? WHERE id=?")
        .run(Date.now() + Math.min(3600000, 10000 * 2 ** Math.min(item.attempts, 9)), item.id);
      this.db.exec("COMMIT");
    } catch (error) {
      this.db.exec("ROLLBACK");
      throw error;
    }
  }

  countTargets(userId) {
    return this.db.prepare("SELECT COUNT(*) AS n FROM targets WHERE user_id = ?").get(userId).n;
  }

  addTarget(userId, { kind, key, name }) {
    const id = randomToken(12);
    this.db
      .prepare("INSERT INTO targets (id, user_id, kind, key, name, enabled, created_at) VALUES (?, ?, ?, ?, ?, 1, ?)")
      .run(id, userId, kind, key, name || "", new Date().toISOString());
    return this.db.prepare("SELECT * FROM targets WHERE id = ?").get(id);
  }

  deleteTarget(userId, targetId) {
    const info = this.db
      .prepare("DELETE FROM targets WHERE id = ? AND user_id = ?")
      .run(targetId, userId);
    return info.changes > 0;
  }

  // ---- channels ----
  listChannels(userId) {
    return this.db
      .prepare("SELECT id, user_id, type, enabled, created_at FROM channels WHERE user_id = ? ORDER BY created_at DESC")
      .all(userId);
  }

  channelById(userId, channelId) {
    return this.db
      .prepare("SELECT * FROM channels WHERE id = ? AND user_id = ?")
      .get(channelId, userId) || null;
  }

  countChannels(userId) {
    return this.db.prepare("SELECT COUNT(*) AS n FROM channels WHERE user_id = ?").get(userId).n;
  }

  addChannel(userId, { type, encConfig }) {
    const id = randomToken(12);
    this.db
      .prepare("INSERT INTO channels (id, user_id, type, enc_config, enabled, created_at) VALUES (?, ?, ?, ?, 1, ?)")
      .run(id, userId, type, encConfig, new Date().toISOString());
    return this.db.prepare("SELECT id, user_id, type, enabled, created_at FROM channels WHERE id = ?").get(id);
  }

  deleteChannel(userId, channelId) {
    const info = this.db
      .prepare("DELETE FROM channels WHERE id = ? AND user_id = ?")
      .run(channelId, userId);
    return info.changes > 0;
  }

  enabledChannels(userId) {
    return this.db
      .prepare("SELECT * FROM channels WHERE user_id = ? AND enabled = 1")
      .all(userId);
  }

  // ---- target_state (poller edge detection) ----
  getState(targetId) {
    return this.db.prepare("SELECT * FROM target_state WHERE target_id = ?").get(targetId) || null;
  }

  setState(targetId, { lastState, lastKey }) {
    this.db
      .prepare(
        "INSERT INTO target_state (target_id, last_state, last_key, last_seen) VALUES (?, ?, ?, ?) " +
        "ON CONFLICT(target_id) DO UPDATE SET last_state = excluded.last_state, last_key = excluded.last_key, last_seen = excluded.last_seen",
      )
      .run(targetId, lastState || "", lastKey || "", new Date().toISOString());
  }

  // Every enabled target joined with its owner id, for the poller.
  allEnabledTargets() {
    return this.db
      .prepare("SELECT * FROM targets WHERE enabled = 1 ORDER BY user_id")
      .all();
  }

  logDelivery({ userId, targetId, channelId, event, ok, detail }) {
    this.db
      .prepare("INSERT INTO deliveries (id, user_id, target_id, channel_id, event, ok, detail, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)")
      .run(randomToken(10), userId, targetId || null, channelId || null, event, ok ? 1 : 0, String(detail || "").slice(0, 500), new Date().toISOString());
  }

  // 用户自查通知投递历史。LEFT JOIN：渠道/目标已删除时记录仍保留，只是关联列为空。
  listDeliveries(userId, limit = 50) {
    return this.db
      .prepare(
        "SELECT d.id, d.target_id, d.channel_id, d.event, d.ok, d.detail, d.created_at, " +
        "c.type AS channel_type, t.kind AS target_kind, t.name AS target_name, t.key AS target_key " +
        "FROM deliveries d " +
        "LEFT JOIN channels c ON c.id = d.channel_id " +
        "LEFT JOIN targets t ON t.id = d.target_id " +
        "WHERE d.user_id = ? ORDER BY d.created_at DESC LIMIT ?",
      )
      .all(userId, limit);
  }

  // Remove delivery records older than `days` days. Returns count deleted.
  purgeOldDeliveries(days = 30) {
    const cutoff = new Date(Date.now() - days * 86400000).toISOString();
    return this.db.prepare("DELETE FROM deliveries WHERE created_at < ?").run(cutoff).changes;
  }

  // ---- feedback (public contact form, read from the admin console) ----
  addFeedback({ replyTo, message, clientIp }) {
    const id = randomToken(10);
    this.db
      .prepare("INSERT INTO feedback (id, reply_to, message, client_ip, created_at) VALUES (?, ?, ?, ?, ?)")
      .run(id, String(replyTo || "").slice(0, 254), String(message || "").slice(0, 2000), String(clientIp || ""), new Date().toISOString());
    return id;
  }

  listFeedback(limit = 100) {
    return this.db
      .prepare("SELECT * FROM feedback ORDER BY created_at DESC LIMIT ?")
      .all(Math.max(1, Math.min(500, limit)));
  }

  deleteFeedback(id) {
    return this.db.prepare("DELETE FROM feedback WHERE id = ?").run(id).changes > 0;
  }

  // ---- surveys (管理员出题，登录用户填写，一人一份) ----
  createSurvey({ title, questionsJson, createdBy }) {
    const id = randomToken(12);
    this.db
      .prepare("INSERT INTO surveys (id, title, questions_json, open, created_by, created_at) VALUES (?, ?, ?, 1, ?, ?)")
      .run(id, title, questionsJson, createdBy, new Date().toISOString());
    return this.db.prepare("SELECT * FROM surveys WHERE id = ?").get(id);
  }

  surveyById(id) {
    return this.db.prepare("SELECT * FROM surveys WHERE id = ?").get(id) || null;
  }

  // 管理员视角：全部问卷 + 已收回答数
  listSurveys() {
    return this.db
      .prepare(
        "SELECT s.*, (SELECT COUNT(*) FROM survey_responses r WHERE r.survey_id = s.id) AS responses " +
        "FROM surveys s ORDER BY s.created_at DESC",
      )
      .all();
  }

  // 用户视角：开放中且自己还没填过的问卷
  listOpenSurveysFor(userId) {
    return this.db
      .prepare(
        "SELECT s.id, s.title, s.questions_json, s.created_at FROM surveys s " +
        "WHERE s.open = 1 AND NOT EXISTS (SELECT 1 FROM survey_responses r WHERE r.survey_id = s.id AND r.user_id = ?) " +
        "ORDER BY s.created_at DESC",
      )
      .all(userId);
  }

  setSurveyOpen(id, open) {
    return this.db.prepare("UPDATE surveys SET open = ? WHERE id = ?").run(open ? 1 : 0, id).changes > 0;
  }

  deleteSurvey(id) {
    return this.db.prepare("DELETE FROM surveys WHERE id = ?").run(id).changes > 0;
  }

  addSurveyResponse(surveyId, userId, answersJson) {
    this.db
      .prepare("INSERT INTO survey_responses (id, survey_id, user_id, answers_json, created_at) VALUES (?, ?, ?, ?, ?)")
      .run(randomToken(10), surveyId, userId, answersJson, new Date().toISOString());
  }

  listSurveyResponses(surveyId) {
    return this.db
      .prepare(
        "SELECT r.answers_json, r.created_at, u.email FROM survey_responses r " +
        "LEFT JOIN users u ON u.id = r.user_id WHERE r.survey_id = ? ORDER BY r.created_at",
      )
      .all(surveyId);
  }

  // WAL mode keeps most recent data in the -wal file, so copying hub.db alone
  // yields a stale snapshot. VACUUM INTO checkpoints and writes a compact,
  // consistent copy to the destination (which must not already exist).
  backupTo(destinationPath) {
    this.db.exec(`VACUUM INTO '${String(destinationPath).replace(/'/g, "''")}'`);
  }
}
