import { DurableObject } from "cloudflare:workers";
import { DASHBOARD_HTML } from "./dashboard";

type EventInput = {
  id?: string;
  recipientId?: string;
  type: string;
  source: string;
  title: string;
  body?: string;
  occurredAt?: string;
  payload?: Record<string, unknown>;
};

type StoredEvent = {
  id: string;
  recipientId: string;
  type: string;
  source: string;
  title: string;
  body: string;
  occurredAt: string;
  receivedAt: string;
  acknowledgedAt: string | null;
  payload: Record<string, unknown>;
};

type WorkerEnv = Env & {
  INGEST_TOKEN: string;
  APP_TOKEN: string;
};

const JSON_HEADERS = {
  "content-type": "application/json; charset=utf-8",
  "cache-control": "no-store",
};

const COMMANDS = {
  pause_all: "暂停全部监控",
  resume_all: "恢复全部监控",
  restart_bili_live: "重启 B站直播监控",
  restart_bili_dynamic: "重启 B站动态监控",
  restart_douyin: "重启抖音录制监控",
} as const;

type CommandAction = keyof typeof COMMANDS;

function json(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), { status, headers: JSON_HEADERS });
}

function bearer(request: Request): string {
  const value = request.headers.get("authorization") ?? "";
  return value.startsWith("Bearer ") ? value.slice(7) : "";
}

async function authorized(request: Request, expected: string): Promise<boolean> {
  const actual = bearer(request);
  if (!actual || !expected) return false;
  const encoder = new TextEncoder();
  const [actualHash, expectedHash] = await Promise.all([
    crypto.subtle.digest("SHA-256", encoder.encode(actual)),
    crypto.subtle.digest("SHA-256", encoder.encode(expected)),
  ]);
  const left = new Uint8Array(actualHash);
  const right = new Uint8Array(expectedHash);
  let difference = 0;
  for (let index = 0; index < left.length; index += 1) difference |= left[index] ^ right[index];
  return difference === 0;
}

function validText(value: unknown, max: number): value is string {
  return typeof value === "string" && value.trim().length > 0 && value.length <= max;
}

function parseIso(value: unknown): string | null {
  if (value === undefined) return new Date().toISOString();
  if (typeof value !== "string" || Number.isNaN(Date.parse(value))) return null;
  return new Date(value).toISOString();
}

function objectValue(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {};
}

function parsedObject(value: unknown): Record<string, unknown> {
  try {
    return objectValue(JSON.parse(String(value ?? "{}")));
  } catch {
    return {};
  }
}

function eventFromRow(row: Record<string, unknown>): StoredEvent {
  return {
    id: String(row.id),
    recipientId: String(row.recipient_id),
    type: String(row.event_type),
    source: String(row.source),
    title: String(row.title),
    body: String(row.body ?? ""),
    occurredAt: String(row.occurred_at),
    receivedAt: String(row.received_at),
    acknowledgedAt: row.acknowledged_at ? String(row.acknowledged_at) : null,
    payload: parsedObject(row.payload_json),
  };
}

function hub(env: WorkerEnv, recipientId: string): DurableObjectStub {
  return env.RECIPIENTS.get(env.RECIPIENTS.idFromName(recipientId));
}

async function broadcast(env: WorkerEnv, recipientId: string, event: StoredEvent, persisted = false): Promise<void> {
  // A disconnected hub can reject fetch before it returns an HTTP response.
  // The event is already durable. Clients must retry with the same event ID.
  try {
    const response = await hub(env, recipientId).fetch("https://hub.internal/broadcast", {
      method: "POST",
      headers: { "content-type": "application/json", ...(persisted ? { "x-persisted-event": event.id } : {}) },
      body: JSON.stringify(event),
    });
    if (response.ok) return;
  } catch {
    // Both failures use the same retryable, non-sensitive response.
  }
  throw new Error("broadcast_unavailable");
}

async function broadcastMessage(env: WorkerEnv, recipientId: string, message: unknown): Promise<void> {
  await hub(env, recipientId).fetch("https://hub.internal/broadcast", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(message),
  });
}

async function broadcastPersistedDeviceEvent(env: WorkerEnv, eventId: string): Promise<void> {
  try {
    const row = await env.DB.prepare("SELECT * FROM events WHERE id = ?").bind(eventId).first();
    if (row) await broadcast(env, String(row.recipient_id), eventFromRow(row));
  } catch (error) {
    // The unread endpoint still has the event. A socket failure must never
    // turn a committed offline/recovery transition into a failed heartbeat.
    console.warn(JSON.stringify({ message: "device_event_broadcast_failed", eventId,
      error: error instanceof Error ? error.name : "unknown" }));
  }
}

async function recordNotificationAck(env: WorkerEnv, recipientId: string, eventId: string, source: string): Promise<Record<string, string>> {
  const actionId = crypto.randomUUID();
  const occurredAt = new Date().toISOString();
  const [changed] = await env.DB.batch([
    env.DB.prepare(
    `INSERT INTO notification_state (recipient_id, action_id, action, event_id, source, occurred_at)
     SELECT ?, ?, 'acknowledge', ?, ?, ? WHERE ? = '*' OR EXISTS (
       SELECT 1 FROM events WHERE id = ? AND recipient_id = ? AND acknowledged_at IS NULL
     )
     ON CONFLICT(recipient_id) DO UPDATE SET
       action_id = excluded.action_id,
       action = excluded.action,
       event_id = excluded.event_id,
       source = excluded.source,
       occurred_at = excluded.occurred_at`,
    ).bind(recipientId, actionId, eventId, source, occurredAt, eventId, eventId, recipientId),
    env.DB.prepare("UPDATE events SET acknowledged_at = ? WHERE recipient_id = ? AND acknowledged_at IS NULL AND (? = '*' OR id = ?)")
      .bind(occurredAt, recipientId, eventId, eventId),
  ]);
  const message = { type: "notification_ack", actionId, eventId, source, occurredAt };
  if (changed.meta.changes) {
    try { await broadcastMessage(env, recipientId, message); }
    catch { console.warn(JSON.stringify({ message: "notification_ack_broadcast_failed", actionId })); }
  }
  return changed.meta.changes ? message : { eventId, source };
}

async function storeEvent(env: WorkerEnv, input: EventInput): Promise<{ event: StoredEvent; duplicate: boolean }> {
  const recipientId = input.recipientId?.trim() || "owner";
  const occurredAt = parseIso(input.occurredAt);
  if (
    !validText(recipientId, 80) ||
    !validText(input.type, 80) ||
    !validText(input.source, 120) ||
    !validText(input.title, 240) ||
    (input.body !== undefined && (typeof input.body !== "string" || input.body.length > 4000)) ||
    !occurredAt
  ) {
    throw new Error("invalid_event");
  }

  const receivedAt = new Date().toISOString();
  const id = validText(input.id, 160) ? input.id : crypto.randomUUID();
  const payload = objectValue(input.payload);
  const result = await env.DB.prepare(
    `INSERT OR IGNORE INTO events
      (id, recipient_id, event_type, source, title, body, occurred_at, received_at, payload_json)
     VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`,
  ).bind(
    id,
    recipientId,
    input.type.trim(),
    input.source.trim(),
    input.title.trim(),
    input.body?.trim() ?? "",
    occurredAt,
    receivedAt,
    JSON.stringify(payload),
  ).run();
  const row = await env.DB.prepare("SELECT * FROM events WHERE id = ?").bind(id).first();
  if (!row) throw new Error("storage_failed");
  const event = eventFromRow(row);
  const duplicate = result.meta.changes === 0;
  if (!row.broadcast_at) await broadcast(env, event.recipientId, event, true);
  return { event, duplicate };
}

class BodyTooLarge extends Error {}

function invalidInput(error: unknown): Response {
  return error instanceof BodyTooLarge
    ? json({ error: "payload_too_large" }, 413)
    : json({ error: "invalid_json" }, 400);
}

async function readLimitedJson<T = unknown>(request: Request): Promise<T> {
  const limit = 64 * 1024;
  if (Number(request.headers.get("content-length")) > limit) throw new BodyTooLarge();
  const reader = request.body?.getReader();
  if (!reader) throw new SyntaxError("missing JSON");
  const bytes = new Uint8Array(limit);
  let size = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      if (size + value.length > limit) {
        await reader.cancel().catch(() => {});
        throw new BodyTooLarge();
      }
      bytes.set(value, size);
      size += value.length;
    }
  } finally {
    reader.releaseLock();
  }
  return JSON.parse(new TextDecoder().decode(bytes.subarray(0, size))) as T;
}

function withDecodedId(raw: string, handle: (id: string) => Promise<Response>): Promise<Response> {
  let id: string;
  try { id = decodeURIComponent(raw); }
  catch { return Promise.resolve(json({ error: "invalid_id" }, 400)); }
  return handle(id);
}

async function ingest(request: Request, env: WorkerEnv): Promise<Response> {
  if (!await authorized(request, env.INGEST_TOKEN)) return json({ error: "unauthorized" }, 401);
  let input: EventInput;
  try {
    input = await readLimitedJson<EventInput>(request);
    const result = await storeEvent(env, input);
    return json({ accepted: true, ...result }, result.duplicate ? 200 : 201);
  } catch (error) {
    const message = error instanceof Error ? error.message : "invalid_json";
    if (error instanceof BodyTooLarge) return invalidInput(error);
    return json({ error: message }, message === "broadcast_unavailable" ? 503 : message === "storage_failed" ? 500 : 400);
  }
}

async function listEvents(request: Request, env: WorkerEnv, url: URL): Promise<Response> {
  if (!await authorized(request, env.APP_TOKEN)) return json({ error: "unauthorized" }, 401);
  const recipientId = url.searchParams.get("recipientId")?.trim() || "owner";
  const unreadOnly = url.searchParams.get("unread") === "1";
  const requestedLimit = Number.parseInt(url.searchParams.get("limit") || "50", 10);
  const limit = Number.isFinite(requestedLimit) ? Math.min(Math.max(requestedLimit, 1), 200) : 50;
  const condition = unreadOnly ? "AND acknowledged_at IS NULL" : "";
  const result = await env.DB.prepare(
    `SELECT * FROM events WHERE recipient_id = ? ${condition} ORDER BY occurred_at DESC LIMIT ?`,
  ).bind(recipientId, limit).all();
  const activeId = url.searchParams.get("activeId");
  const active = activeId && validText(activeId, 160) ? await env.DB.prepare(
    "SELECT acknowledged_at FROM events WHERE recipient_id = ? AND id = ?",
  ).bind(recipientId, activeId).first() : null;
  return json({ events: result.results.map(eventFromRow), activeAcknowledged: Boolean(active?.acknowledged_at) });
}

async function acknowledge(request: Request, env: WorkerEnv, eventId: string): Promise<Response> {
  if (!await authorized(request, env.APP_TOKEN)) return json({ error: "unauthorized" }, 401);
  const acknowledgedAt = new Date().toISOString();
  const event = await env.DB.prepare("SELECT id FROM events WHERE id = ? AND recipient_id = 'owner'").bind(eventId).first();
  if (!event) return json({ error: "not_found" }, 404);
  const sync = await recordNotificationAck(env, "owner", eventId, "app");
  return json({ acknowledged: true, id: eventId, acknowledgedAt, sync });
}

async function notificationAuthorized(request: Request, env: WorkerEnv): Promise<boolean> {
  return await authorized(request, env.APP_TOKEN) || await authorized(request, env.INGEST_TOKEN);
}

async function acknowledgeNotifications(request: Request, env: WorkerEnv): Promise<Response> {
  if (!await notificationAuthorized(request, env)) return json({ error: "unauthorized" }, 401);
  let input: Record<string, unknown>;
  try { input = objectValue(await readLimitedJson(request)); } catch (error) { return invalidInput(error); }
  if (!validText(input.eventId, 160)) return json({ error: "invalid_event_id" }, 400);
  const eventId = input.eventId;
  const source = validText(input.source, 40) ? input.source : "remote";
  if (new URL(request.url).pathname.endsWith("/acknowledge-through")) {
    const timestamp = Date.parse(String(input.through ?? ""));
    if (eventId !== "*" || !Number.isFinite(timestamp) || timestamp > Date.now())
      return json({ error: "invalid_cutoff" }, 400);
    const page = await env.DB.prepare(
      "SELECT id FROM events WHERE recipient_id = 'owner' AND acknowledged_at IS NULL AND received_at <= ? ORDER BY received_at, id LIMIT 21"
    ).bind(new Date(timestamp).toISOString()).all<{ id: string }>();
    // Older phones already understand single-event ACKs. Never broadcast "*" for a bounded action.
    for (const row of page.results.slice(0, 20)) await recordNotificationAck(env, "owner", row.id, source);
    return json({ acknowledged: page.results.length <= 20, remaining: page.results.length > 20 });
  }
  const sync = await recordNotificationAck(env, "owner", eventId, source);
  return json({ acknowledged: true, ...sync });
}

async function notificationState(request: Request, env: WorkerEnv): Promise<Response> {
  if (!await notificationAuthorized(request, env)) return json({ error: "unauthorized" }, 401);
  const row = await env.DB.prepare(
    "SELECT action_id, action, event_id, source, occurred_at FROM notification_state WHERE recipient_id = 'owner'",
  ).first();
  return json({ state: row ? {
    actionId: String(row.action_id),
    action: String(row.action),
    eventId: String(row.event_id),
    source: String(row.source),
    occurredAt: String(row.occurred_at),
  } : null });
}

async function stream(request: Request, env: WorkerEnv, url: URL): Promise<Response> {
  if (!await authorized(request, env.APP_TOKEN)) return json({ error: "unauthorized" }, 401);
  if (request.headers.get("upgrade")?.toLowerCase() !== "websocket") {
    return json({ error: "websocket_required" }, 426);
  }
  const recipientId = url.searchParams.get("recipientId")?.trim() || "owner";
  return hub(env, recipientId).fetch("https://hub.internal/websocket", request);
}

async function heartbeat(request: Request, env: WorkerEnv, deviceId: string): Promise<Response> {
  if (!await authorized(request, env.INGEST_TOKEN)) return json({ error: "unauthorized" }, 401);
  if (!validText(deviceId, 80)) return json({ error: "invalid_device" }, 400);
  let input: Record<string, unknown>;
  try {
    input = objectValue(await readLimitedJson(request));
  } catch (error) {
    return invalidInput(error);
  }
  const recipientId = validText(input.recipientId, 80) ? input.recipientId.trim() : "owner";
  const displayName = validText(input.displayName, 120) ? input.displayName.trim() : deviceId;
  const requestedOffline = Number(input.offlineAfterSeconds ?? 240);
  const offlineAfter = Math.min(Math.max(Number.isFinite(requestedOffline) ? Math.round(requestedOffline) : 240, 90), 3600);
  const payload = objectValue(input.payload);
  const now = new Date().toISOString();
  const recoveryId = `device-recovered:${deviceId}:${now}`;
  const [recovered] = await env.DB.batch([
    env.DB.prepare(
      `INSERT INTO events (id, recipient_id, event_type, source, title, body, occurred_at, received_at, payload_json)
       SELECT ?, ?, 'device_recovered', 'robin-cloud-watch', ?, ?, ?, ?, ? FROM devices
        WHERE id = ? AND offline_alerted_at IS NOT NULL AND last_seen_at <= ?
       ON CONFLICT(id) DO NOTHING`,
    ).bind(recoveryId, recipientId, `${displayName} 已恢复连接`,
      "监控电脑重新向云端报到，脚本状态已恢复同步。", now, now, JSON.stringify({ deviceId }), deviceId, now),
    env.DB.prepare(
    `INSERT INTO devices
      (id, recipient_id, display_name, last_seen_at, last_payload_json, offline_after_seconds,
       offline_alerted_at, created_at, updated_at)
     VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?)
     ON CONFLICT(id) DO UPDATE SET
       recipient_id = excluded.recipient_id,
       display_name = excluded.display_name,
       last_seen_at = excluded.last_seen_at,
       last_payload_json = excluded.last_payload_json,
       offline_after_seconds = excluded.offline_after_seconds,
       offline_alerted_at = NULL,
       updated_at = excluded.updated_at
     WHERE devices.last_seen_at <= excluded.last_seen_at`,
    ).bind(deviceId, recipientId, displayName, now, JSON.stringify(payload), offlineAfter, now, now),
  ]);
  if (recovered.meta.changes) await broadcastPersistedDeviceEvent(env, recoveryId);
  return json({ ok: true, deviceId, receivedAt: now });
}

async function createCommand(request: Request, env: WorkerEnv): Promise<Response> {
  if (!await authorized(request, env.APP_TOKEN)) return json({ error: "unauthorized" }, 401);
  let input: Record<string, unknown>;
  try {
    input = objectValue(await readLimitedJson(request));
  } catch (error) {
    return invalidInput(error);
  }
  const deviceId = validText(input.deviceId, 80) ? input.deviceId.trim() : "monitor-pc";
  const action = validText(input.action, 80) ? input.action.trim() : "";
  if (!(action in COMMANDS)) return json({ error: "unsupported_action" }, 400);
  const device = await env.DB.prepare("SELECT id FROM devices WHERE id = ?").bind(deviceId).first();
  if (!device) return json({ error: "device_not_found" }, 404);
  const id = crypto.randomUUID();
  const now = new Date();
  const expiresAt = new Date(now.getTime() + 10 * 60 * 1000).toISOString();
  await env.DB.prepare(
    `INSERT INTO commands
      (id, recipient_id, device_id, action, status, requested_at, expires_at, payload_json)
     VALUES (?, 'owner', ?, ?, 'pending', ?, ?, ?)`,
  ).bind(id, deviceId, action, now.toISOString(), expiresAt, JSON.stringify(objectValue(input.payload))).run();
  return json({ accepted: true, command: { id, deviceId, action, actionLabel: COMMANDS[action as CommandAction], status: "pending", requestedAt: now.toISOString(), expiresAt } }, 201);
}

async function pendingCommands(request: Request, env: WorkerEnv, url: URL): Promise<Response> {
  if (!await authorized(request, env.INGEST_TOKEN)) return json({ error: "unauthorized" }, 401);
  const deviceId = url.searchParams.get("deviceId")?.trim() || "monitor-pc";
  await expireStaleCommands(env);
  const result = await env.DB.prepare(
    `SELECT id, device_id, action, requested_at, expires_at, payload_json
       FROM commands WHERE device_id = ? AND status = 'pending'
       ORDER BY requested_at ASC LIMIT 10`,
  ).bind(deviceId).all();
  return json({ commands: result.results.map((row) => ({
    id: String(row.id),
    deviceId: String(row.device_id),
    action: String(row.action),
    requestedAt: String(row.requested_at),
    expiresAt: String(row.expires_at),
    payload: parsedObject(row.payload_json),
  })) });
}

async function expireStaleCommands(env: WorkerEnv): Promise<void> {
  const now = new Date().toISOString();
  await env.DB.prepare(
    `UPDATE commands
       SET status = 'expired',
           completed_at = COALESCE(completed_at, ?),
           result_text = CASE
             WHEN status = 'claimed' AND COALESCE(result_text, '') = ''
               THEN '电脑已领取指令，但未在有效期内返回执行结果'
             ELSE result_text
           END
     WHERE status IN ('pending', 'claimed') AND expires_at <= ?`,
  ).bind(now, now).run();
}

async function claimCommand(request: Request, env: WorkerEnv, commandId: string): Promise<Response> {
  if (!await authorized(request, env.INGEST_TOKEN)) return json({ error: "unauthorized" }, 401);
  const now = new Date().toISOString();
  const result = await env.DB.prepare(
    "UPDATE commands SET status = 'claimed', claimed_at = ? WHERE id = ? AND status = 'pending' AND expires_at > ?",
  ).bind(now, commandId, now).run();
  if (result.meta.changes === 0) return json({ error: "not_claimable" }, 409);
  return json({ claimed: true, id: commandId, claimedAt: now });
}

async function completeCommand(request: Request, env: WorkerEnv, commandId: string): Promise<Response> {
  if (!await authorized(request, env.INGEST_TOKEN)) return json({ error: "unauthorized" }, 401);
  let input: Record<string, unknown>;
  try {
    input = objectValue(await readLimitedJson(request));
  } catch (error) {
    return invalidInput(error);
  }
  const success = input.success === true;
  const message = typeof input.message === "string" ? input.message.slice(0, 1000) : "";
  const now = new Date().toISOString();
  const result = await env.DB.prepare(
    `UPDATE commands SET status = ?, result_text = ?, completed_at = ?
      WHERE id = ? AND status = 'claimed'`,
  ).bind(success ? "succeeded" : "failed", message, now, commandId).run();
  if (result.meta.changes === 0) {
    const row = await env.DB.prepare("SELECT status, result_text FROM commands WHERE id = ?").bind(commandId).first();
    if (!row || row.status === "expired") return json({ expired: true, id: commandId });
    if (row.status === (success ? "succeeded" : "failed") && row.result_text === message)
      return json({ completed: true, id: commandId, success });
    return json({ error: "not_claimed" }, 409);
  }
  return json({ completed: true, id: commandId, success, completedAt: now });
}

function deviceFromRow(row: Record<string, unknown>, nowMs: number) {
  const payload = parsedObject(row.last_payload_json);
  const lastSeenAt = String(row.last_seen_at);
  const offlineAfterSeconds = Number(row.offline_after_seconds || 240);
  const online = nowMs - Date.parse(lastSeenAt) <= offlineAfterSeconds * 1000;
  return {
    id: String(row.id),
    displayName: String(row.display_name),
    lastSeenAt,
    offlineAfterSeconds,
    online,
    summary: typeof payload.summary === "string" ? payload.summary : "",
    payload,
  };
}

async function status(request: Request, env: WorkerEnv): Promise<Response> {
  if (!await authorized(request, env.APP_TOKEN)) return json({ error: "unauthorized" }, 401);
  const [devices, events, commands] = await Promise.all([
    env.DB.prepare("SELECT * FROM devices WHERE recipient_id = 'owner' ORDER BY last_seen_at DESC").all(),
    env.DB.prepare("SELECT * FROM events WHERE recipient_id = 'owner' ORDER BY occurred_at DESC LIMIT 50").all(),
    env.DB.prepare("SELECT * FROM commands WHERE recipient_id = 'owner' ORDER BY requested_at DESC LIMIT 20").all(),
  ]);
  const nowMs = Date.now();
  return json({
    generatedAt: new Date(nowMs).toISOString(),
    devices: devices.results.map((row) => deviceFromRow(row, nowMs)),
    events: events.results.map(eventFromRow),
    commands: commands.results.map((row) => {
      const action = String(row.action) as CommandAction;
      const statusValue = String(row.status);
      const statusLabels: Record<string, string> = { pending: "等待电脑领取", claimed: "正在执行", succeeded: "执行成功", failed: "执行失败", expired: "已过期" };
      return {
        id: String(row.id),
        deviceId: String(row.device_id),
        action,
        actionLabel: COMMANDS[action] ?? action,
        status: statusValue,
        statusLabel: statusLabels[statusValue] ?? statusValue,
        requestedAt: String(row.requested_at),
        completedAt: row.completed_at ? String(row.completed_at) : null,
        resultText: String(row.result_text ?? ""),
      };
    }),
  });
}

async function scanOfflineDevices(env: WorkerEnv): Promise<void> {
  const result = await env.DB.prepare(
    "SELECT * FROM devices WHERE offline_alerted_at IS NULL",
  ).all();
  const now = new Date();
  for (const row of result.results) {
    const lastSeenAt = String(row.last_seen_at);
    const offlineAfterSeconds = Number(row.offline_after_seconds || 240);
    if (now.getTime() - Date.parse(lastSeenAt) <= offlineAfterSeconds * 1000) continue;
    const alertedAt = now.toISOString();
    const displayName = String(row.display_name);
    const deviceId = String(row.id);
    const eventId = `device-offline:${deviceId}:${lastSeenAt}`;
    const body = `云端已经超过 ${offlineAfterSeconds} 秒没有收到心跳。可能是电脑关机、断网，或监控代理停止运行。最后在线：${lastSeenAt}`;
    const [inserted] = await env.DB.batch([
      env.DB.prepare(
        `INSERT INTO events (id, recipient_id, event_type, source, title, body, occurred_at, received_at, payload_json)
         SELECT ?, recipient_id, 'device_offline', 'robin-cloud-watch', ?, ?, ?, ?, ? FROM devices
          WHERE id = ? AND last_seen_at = ? AND offline_alerted_at IS NULL
         ON CONFLICT(id) DO NOTHING`,
      ).bind(eventId, `${displayName} 已失去联系`, body, alertedAt, alertedAt,
        JSON.stringify({ deviceId, lastSeenAt, offlineAfterSeconds }), deviceId, lastSeenAt),
      env.DB.prepare(
        `UPDATE devices SET offline_alerted_at = ?, updated_at = ?
          WHERE id = ? AND last_seen_at = ? AND offline_alerted_at IS NULL`,
      ).bind(alertedAt, alertedAt, deviceId, lastSeenAt),
    ]);
    if (inserted.meta.changes) await broadcastPersistedDeviceEvent(env, eventId);
  }
}

function dashboard(): Response {
  return new Response(DASHBOARD_HTML, {
    headers: {
      "content-type": "text/html; charset=utf-8",
      "cache-control": "no-store",
      "content-security-policy": "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'",
      "x-content-type-options": "nosniff",
      "referrer-policy": "no-referrer",
    },
  });
}

export default {
  async fetch(request: Request, env: WorkerEnv): Promise<Response> {
    const url = new URL(request.url);
    if (request.method === "GET" && url.pathname === "/health") {
      return json({ ok: true, service: "robin-relay", time: new Date().toISOString() });
    }
    if (request.method === "GET" && (url.pathname === "/" || url.pathname === "/dashboard")) return dashboard();
    if (request.method === "POST" && url.pathname === "/v1/events") return ingest(request, env);
    if (request.method === "GET" && url.pathname === "/v1/events") return listEvents(request, env, url);
    if (request.method === "GET" && url.pathname === "/v1/stream") return stream(request, env, url);
    if (request.method === "GET" && url.pathname === "/v1/status") return status(request, env);
    if (request.method === "GET" && url.pathname === "/v1/notifications/state") return notificationState(request, env);
    if (request.method === "POST" && ["/v1/notifications/acknowledge", "/v1/notifications/acknowledge-through"].includes(url.pathname)) return acknowledgeNotifications(request, env);
    if (request.method === "POST" && url.pathname === "/v1/commands") return createCommand(request, env);
    if (request.method === "GET" && url.pathname === "/v1/commands/pending") return pendingCommands(request, env, url);

    const heartbeatMatch = url.pathname.match(/^\/v1\/devices\/([^/]+)\/heartbeat$/);
    if (request.method === "POST" && heartbeatMatch) {
      return withDecodedId(heartbeatMatch[1], (id) => heartbeat(request, env, id));
    }
    const ackMatch = url.pathname.match(/^\/v1\/events\/([^/]+)\/ack$/);
    if (request.method === "POST" && ackMatch) {
      return withDecodedId(ackMatch[1], (id) => acknowledge(request, env, id));
    }
    const claimMatch = url.pathname.match(/^\/v1\/commands\/([^/]+)\/claim$/);
    if (request.method === "POST" && claimMatch) {
      return withDecodedId(claimMatch[1], (id) => claimCommand(request, env, id));
    }
    const completeMatch = url.pathname.match(/^\/v1\/commands\/([^/]+)\/complete$/);
    if (request.method === "POST" && completeMatch) {
      return withDecodedId(completeMatch[1], (id) => completeCommand(request, env, id));
    }
    return json({ error: "not_found" }, 404);
  },

  async scheduled(_controller: ScheduledController, env: WorkerEnv, ctx: ExecutionContext): Promise<void> {
    ctx.waitUntil(Promise.all([
      scanOfflineDevices(env),
      expireStaleCommands(env),
    ]).then(() => undefined));
  },
} satisfies ExportedHandler<WorkerEnv>;

export class RecipientHub extends DurableObject<WorkerEnv> {
  async fetch(request: Request): Promise<Response> {
    const url = new URL(request.url);
    if (url.pathname === "/websocket") {
      const pair = new WebSocketPair();
      const [client, server] = Object.values(pair);
      this.ctx.acceptWebSocket(server);
      server.send(JSON.stringify({ type: "connected", at: new Date().toISOString() }));
      return new Response(null, { status: 101, webSocket: client });
    }
    if (url.pathname === "/broadcast" && request.method === "POST") {
      const body = await request.text();
      const eventId = request.headers.get("x-persisted-event");
      const deliver = () => {
        let delivered = 0;
        for (const socket of this.ctx.getWebSockets()) {
          try {
            socket.send(body);
            delivered += 1;
          } catch {
            socket.close(1011, "delivery failed");
          }
        }
        return json({ delivered });
      };
      if (!eventId) return deliver();
      return this.ctx.blockConcurrencyWhile(async () => {
        const row = await this.env.DB.prepare("SELECT broadcast_at FROM events WHERE id = ?").bind(eventId).first();
        if (!row) return json({ error: "event_missing" }, 404);
        if (row.broadcast_at) return json({ duplicate: true });
        const response = deliver();
        await this.env.DB.prepare("UPDATE events SET broadcast_at = ? WHERE id = ?")
          .bind(new Date().toISOString(), eventId).run();
        return response;
      });
    }
    return json({ error: "not_found" }, 404);
  }

  async webSocketMessage(socket: WebSocket, message: string | ArrayBuffer): Promise<void> {
    if (typeof message === "string" && message === "ping") socket.send("pong");
  }

  async webSocketClose(socket: WebSocket, code: number, reason: string): Promise<void> {
    socket.close(code, reason);
  }

  async webSocketError(socket: WebSocket): Promise<void> {
    socket.close(1011, "websocket error");
  }
}
