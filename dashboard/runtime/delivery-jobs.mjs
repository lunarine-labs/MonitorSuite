import { RequestError } from "./http-request.mjs";
import { DatabaseSync } from "node:sqlite";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";

const safeText = value => String(value || "").replace(/https?:\/\/\S+/gi, "[地址已隐藏]")
  .replace(/(?:Bearer|sessionid|SESSDATA|app_secret)\s*[:= ]\s*\S+/gi, "[凭据已隐藏]").slice(0, 260);

export function deliveryQueues(services, suiteRoot) {
  const queues = [];
  const add = (id, name, file, dynamic = false, maxAttempts = 0) => {
    if (file) queues.push({ id, name, file, dynamic, maxAttempts });
  };
  add("bili_dynamic", "B站动态 · 飞书", services.bili_dynamic?.deliveryPath, true);
  if (services.bili_live?.heartbeatPath) add("bili_live", "B站直播 · 通知",
    path.join(path.dirname(services.bili_live.heartbeatPath), "live_start_alerts.sqlite3"));
  if (services.douyin_live?.healthPath) add("douyin_feishu", "抖音 · 飞书",
    path.join(path.dirname(services.douyin_live.healthPath), "feishu_outbox.sqlite3"), false, 12);
  if (services.douyin_live?.healthPath) add("douyin_live", "抖音 · 开播通知",
    path.join(path.dirname(services.douyin_live.healthPath), "live_start_alerts.sqlite3"));
  if (suiteRoot) add("robin", "Robin · 手机", path.join(suiteRoot, "var", "robin-relay-outbox.sqlite3"));
  return queues;
}

function open(queue, writable = false) {
  if (!existsSync(queue.file)) return null; // Never create an empty production database.
  const db = new DatabaseSync(queue.file, { readOnly: !writable });
  db.exec("PRAGMA busy_timeout=2000");
  return db;
}

export function readDeliveryJobs(queues, now = Date.now() / 1000) {
  const jobs = [], summaries = [];
  for (const queue of queues) {
    let db;
    try {
      db = open(queue);
      if (!db) { summaries.push({ id: queue.id, name: queue.name, pending: 0, available: false }); continue; }
      const table = queue.dynamic ? "delivery_outbox" : "relay_outbox";
      const key = queue.dynamic ? "dynamic_id" : "event_id";
      const stats = db.prepare(`SELECT COUNT(*) pending, MIN(created_at) oldest FROM ${table} WHERE status='pending'`).get();
      const rows = db.prepare(`SELECT * FROM ${table} WHERE status='pending' AND attempts>0 ORDER BY created_at LIMIT 50`).all();
      summaries.push({ id: queue.id, name: queue.name, pending: stats.pending,
        oldestAge: stats.oldest ? Math.max(0, now - stats.oldest) : 0, available: true });
      for (const row of rows) {
        let payload = {};
        try { payload = JSON.parse(row.payload_json); } catch { /* label still identifies the queue */ }
        const manualOnly = queue.maxAttempts > 0 && row.attempts >= queue.maxAttempts;
        jobs.push({ queue: queue.id, queueName: queue.name, id: row[key],
          title: safeText(payload.title || (row.author_name ? `${row.author_name} 的动态` : "通知未送达")),
          error: safeText(row.last_error), attempts: row.attempts, createdAt: row.created_at,
          nextAttempt: row.available_at, manualOnly, canRetry: manualOnly || row.available_at > now });
      }
    } catch {
      summaries.push({ id: queue.id, name: queue.name, pending: null, error: "通知队列暂时无法读取" });
    } finally { db?.close(); }
  }
  return { checkedAt: new Date(now * 1000).toISOString(), summaries, jobs };
}

export function retryDelivery(queues, request, now = Date.now() / 1000) {
  const queue = queues.find(item => item.id === request.queue);
  if (!queue || typeof request.id !== "string" || request.id.length > 500) throw new RequestError("无效的通知记录");
  let db;
  try {
    db = open(queue, true);
    if (!db) throw new RequestError("通知队列不存在");
    const table = queue.dynamic ? "delivery_outbox" : "relay_outbox";
    const key = queue.dynamic ? "dynamic_id" : "event_id";
    db.exec("BEGIN IMMEDIATE");
    const row = db.prepare(`SELECT * FROM ${table} WHERE ${key}=?`).get(request.id);
    if (!row || row.status !== "pending") throw new RequestError("消息已送达或不存在，不会重新发送");
    if (row.attempts !== request.attempts || row.created_at !== request.createdAt) throw new RequestError("记录已更新，请刷新后再操作");
    const manualOnly = queue.maxAttempts > 0 && row.attempts >= queue.maxAttempts;
    if (!manualOnly && row.available_at <= now) {
      db.exec("COMMIT");
      return { ok: true, alreadyScheduled: true, message: "已在自动投递队列，无需重复提交" };
    }
    db.prepare(`UPDATE ${table} SET attempts=0,available_at=0,last_error='' WHERE ${key}=? AND status='pending'`).run(request.id);
    db.exec("COMMIT");
    return { ok: true, message: "已重新排队，通常在60秒内由原监控投递；未改变接收方" };
  } catch (error) {
    if (db) { try { db.exec("ROLLBACK"); } catch {} }
    throw error;
  } finally { db?.close(); }
}

export function readWatchdogBacklogs(files) {
  return files.map(({ id, name, file }) => {
    try {
      const state = JSON.parse(readFileSync(file, "utf8"));
      let overflow = Number(state.alert_overflow_pending || 0);
      const spool = file.replace(/\.json$/, ".overflow.sqlite3");
      if (existsSync(spool)) {
        const db = new DatabaseSync(spool, { readOnly: true });
        try { overflow = db.prepare("SELECT COUNT(*) n FROM alerts").get().n; } finally { db.close(); }
      }
      return { id, name, pending: (state.pending_alerts || []).length, overflow,
        overflowTotal: Number(state.alert_overflow_total || 0) };
    } catch { return { id, name, pending: null, overflow: null, error: "待发告警状态暂时无法读取" }; }
  });
}
