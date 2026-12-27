import { randomUUID } from "node:crypto";
import { DatabaseSync } from "node:sqlite";
import { spawn } from "node:child_process";
import { appendFile, link, mkdir, readFile, rename, unlink, writeFile } from "node:fs/promises";
import { readFileSync } from "node:fs";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ConfigManager } from "./config-manager.mjs";
import { recordingDetails } from "./recording-details.mjs";
import { deliveryQueues, readDeliveryJobs, retryDelivery, readWatchdogBacklogs } from "./delivery-jobs.mjs";
import { fastCheck, validateSourcePaths } from "./fast-checker.mjs";
import { TimelineStore } from "./event-store.mjs";
import { ActivityStore } from "./activity-store.mjs";
import { activityWindow, biliHistory, cachedHistoryFile, douyinHistory, parseHistoryLines } from "./activity-sources.mjs";
import { AnnualReportStore } from "./annual-report-store.mjs";
import { GameNewsService } from "./game-news.mjs";
import { MovieEasterEggService } from "./movie-easter-egg.mjs";
import { ImportantDateStore } from "./important-date-store.mjs";
import { createLogger } from "./hub/logger.mjs";
import { readRequestBody, RequestError } from "./http-request.mjs";

const runtimeDir = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.dirname(runtimeDir);
const suiteRoot = path.dirname(projectRoot);
const varRoot = path.join(projectRoot, "var");
const suiteVarRoot = path.join(suiteRoot, "var");
const backupRoot = path.join(varRoot, "backups");
const auditPath = path.join(varRoot, "audit", "events.jsonl");
const timelinePath = path.join(varRoot, "timeline.json");
const activityPath = path.join(varRoot, "activity-history.json");
const annualReportRoot = path.join(varRoot, "annual-reports");
const gameNewsSourcesPath = path.join(varRoot, "game-news-sources.json");
const gameNewsCachePath = path.join(varRoot, "game-news-cache.json");
const movieEasterEggCachePath = path.join(varRoot, "movie-easter-egg-cache.json");
const importantDatePath = path.join(varRoot, "important-date-reminders.json");
const notificationAckRequestPath = path.join(varRoot, "notification-ack-request.json");
const monitorControlCommandPath = path.join(suiteVarRoot, "monitor-control-command.json");
const monitorControlStatePath = path.join(suiteVarRoot, "monitor-control-state.json");
const roomMetadataPath = path.join(varRoot, "bili-room-metadata.json");
const checkerPath = path.join(runtimeDir, "check_monitors.ps1");
const restartServicePath = path.join(runtimeDir, "restart-monitor-service.ps1");
const recordingGuardPath = path.join(suiteRoot, "shared", "check-recording-idle.ps1");
const sourceConfig = JSON.parse(
  await readFile(path.join(runtimeDir, "monitor-sources.json"), "utf8"),
);

for (const service of Object.values(sourceConfig.services)) {
  for (const [key, value] of Object.entries(service)) {
    if (!key.endsWith("Path")) continue;
    service[key] = value.startsWith("@appdata/")
      ? path.resolve(process.env.APPDATA || suiteRoot, value.slice("@appdata/".length))
      : path.resolve(suiteRoot, value);
  }
}

const roomMetadataCache = new Map();
let roomMetadataLoaded = false;
const ROOM_METADATA_TTL_MS = 7 * 24 * 60 * 60 * 1000;

const userMetadataPath = path.join(varRoot, "bili-user-metadata.json");
const userMetadataCache = new Map();
let userMetadataLoaded = false;
const USER_METADATA_TTL_MS = 7 * 24 * 60 * 60 * 1000;

async function loadRoomMetadataCache() {
  if (roomMetadataLoaded) return;
  roomMetadataLoaded = true;
  try {
    const saved = JSON.parse(await readFile(roomMetadataPath, "utf8"));
    for (const [roomId, metadata] of Object.entries(saved)) {
      if (metadata?.name) roomMetadataCache.set(String(roomId), metadata);
    }
  } catch {
    // The cache is optional and will be created after the first successful lookup.
  }
}

async function saveRoomMetadataCache() {
  await mkdir(path.dirname(roomMetadataPath), { recursive: true });
  const temporary = `${roomMetadataPath}.${randomUUID()}.tmp`;
  await writeFile(temporary, `${JSON.stringify(Object.fromEntries(roomMetadataCache), null, 2)}\n`, "utf8");
  await rename(temporary, roomMetadataPath);
}

async function fetchBiliJson(url, roomId) {
  const response = await fetch(url, {
    headers: {
      "User-Agent": "Mozilla/5.0",
      Referer: `https://live.bilibili.com/${roomId}`,
    },
    signal: AbortSignal.timeout(8000),
  });
  if (!response.ok) throw new Error(`Bilibili HTTP ${response.status}`);
  const payload = await response.json();
  if (payload.code !== 0) throw new Error(`Bilibili API ${payload.code}`);
  return payload.data;
}

async function resolveBiliRoomMetadata(roomId) {
  await loadRoomMetadataCache();
  const key = String(roomId);
  const cached = roomMetadataCache.get(key);
  if (cached?.name && Date.now() - Date.parse(cached.fetchedAt || 0) < ROOM_METADATA_TTL_MS) return cached;
  try {
    const room = await fetchBiliJson(`https://api.live.bilibili.com/room/v1/Room/get_info?room_id=${encodeURIComponent(key)}`, key);
    const master = await fetchBiliJson(`https://api.live.bilibili.com/live_user/v1/Master/info?uid=${encodeURIComponent(String(room.uid))}`, key);
    const metadata = {
      roomId: key,
      uid: String(room.uid),
      name: String(master.info?.uname || "").trim(),
      avatarUrl: String(master.info?.face || ""),
      fetchedAt: new Date().toISOString(),
    };
    if (!metadata.name) throw new Error("Bilibili anchor name missing");
    roomMetadataCache.set(key, metadata);
    await saveRoomMetadataCache();
    return metadata;
  } catch {
    return cached || null;
  }
}

async function loadUserMetadataCache() {
  if (userMetadataLoaded) return;
  userMetadataLoaded = true;
  try {
    const saved = JSON.parse(await readFile(userMetadataPath, "utf8"));
    for (const [uid, metadata] of Object.entries(saved)) {
      if (metadata?.avatarUrl) userMetadataCache.set(String(uid), metadata);
    }
  } catch {
    // The cache is optional and will be created after the first successful lookup.
  }
}

async function saveUserMetadataCache() {
  await mkdir(path.dirname(userMetadataPath), { recursive: true });
  const temporary = `${userMetadataPath}.${randomUUID()}.tmp`;
  await writeFile(temporary, `${JSON.stringify(Object.fromEntries(userMetadataCache), null, 2)}\n`, "utf8");
  await rename(temporary, userMetadataPath);
}

async function resolveBiliUserMetadata(uid) {
  await loadUserMetadataCache();
  const key = String(uid);
  const cached = userMetadataCache.get(key);
  if (cached?.avatarUrl && Date.now() - Date.parse(cached.fetchedAt || 0) < USER_METADATA_TTL_MS) return cached;
  try {
    const data = await fetchBiliJson(`https://api.bilibili.com/x/web-interface/card?mid=${encodeURIComponent(key)}&photo=false`, key);
    const metadata = {
      uid: key,
      name: String(data.card?.name || "").trim(),
      avatarUrl: String(data.card?.face || ""),
      fetchedAt: new Date().toISOString(),
    };
    if (!metadata.avatarUrl) throw new Error("Bilibili user face missing");
    userMetadataCache.set(key, metadata);
    await saveUserMetadataCache();
    return metadata;
  } catch {
    return cached || null;
  }
}

const ACTION_TTL_MS = 2 * 60 * 1000;
const BODY_LIMIT = 2 * 1024 * 1024;
const ALLOWED_ORIGINS = new Set([
  "http://127.0.0.1:13000",
  "http://localhost:13000",
  "http://[::1]:13000",
]);

function parseJsonOutput(raw) {
  const cleaned = String(raw || "").replace(/^\uFEFF/, "").trim();
  const parsed = JSON.parse(cleaned || "[]");
  return Array.isArray(parsed) ? parsed : parsed.services || [];
}

function runProcess(command, args, timeoutMs = 30000) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, { windowsHide: true });
    const stdout = [];
    const stderr = [];
    const timer = setTimeout(() => child.kill("SIGKILL"), timeoutMs);
    child.stdout.on("data", (chunk) => stdout.push(chunk));
    child.stderr.on("data", (chunk) => stderr.push(chunk));
    child.once("error", (error) => {
      clearTimeout(timer);
      reject(error);
    });
    child.once("close", (code) => {
      clearTimeout(timer);
      resolve({
        code: code ?? -1,
        stdout: Buffer.concat(stdout).toString("utf8"),
        stderr: Buffer.concat(stderr).toString("utf8"),
      });
    });
  });
}

async function writeAudit(filePath, event, details = {}) {
  await mkdir(path.dirname(filePath), { recursive: true });
  const record = { timestamp: new Date().toISOString(), event, ...details };
  await appendFile(filePath, JSON.stringify(record) + "\n", "utf8");
}

function responseHeaders(origin) {
  const headers = {
    "Cache-Control": "no-store",
    "Content-Type": "application/json; charset=utf-8",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
  };
  if (origin && ALLOWED_ORIGINS.has(origin)) {
    headers["Access-Control-Allow-Origin"] = origin;
    headers.Vary = "Origin";
  }
  return headers;
}

function sendJson(res, status, value, origin) {
  const body = JSON.stringify(value);
  const headers = responseHeaders(origin);
  if (status === 413) headers.Connection = "close";
  res.writeHead(status, headers);
  res.end(body);
}

async function readBody(req) {
  const body = await readRequestBody(req, BODY_LIMIT);
  if (!body) return {};
  let value;
  try {
    value = JSON.parse(body.toString("utf8"));
  } catch {
    throw new RequestError("请求内容不是有效的 JSON");
  }
  if (!value || typeof value !== "object") throw new RequestError("请求内容必须是 JSON 对象或数组");
  return value;
}

function assertLocalOrigin(req) {
  const host = req.headers.host || "";
  const local = /^(?:localhost|127\.0\.0\.1|\[::1\])(?::[1-9][0-9]{0,4})?$/i;
  if (!local.test(host)) throw new RequestError("请求主机不在本机白名单中");
  const origin = req.headers.origin;
  if (origin && !ALLOWED_ORIGINS.has(origin)) {
    throw new RequestError("请求来源不在本机白名单中");
  }
  return origin;
}

function statusCounts(services) {
  const result = { ok: 0, warn: 0, fail: 0, total: services.length };
  for (const service of services) {
    if (service.status === "OK") result.ok += 1;
    else if (service.status === "WARN") result.warn += 1;
    else result.fail += 1;
  }
  return result;
}

function mapDynamicRow(row) {
  let parsed = {};
  try {
    parsed = JSON.parse(row.payload_json || "{}");
  } catch {}
  const title = String(parsed.major_title || parsed.desc_text || "发布了新的 B 站动态").trim();
  const description = String(parsed.desc_text || parsed.type_label || "").trim();
  const epoch = Number(parsed._pub_ts || row.created_at || 0);
  const url = String(parsed.url || "");
  const publishedAt = Number(row.published_at || parsed._pub_ts || 0);
  const detectedAt = Number(row.detected_at || parsed._detected_at_ts || 0);
  const queuedAt = Number(row.created_at || 0);
  const deliveredAt = Number(row.delivered_at || 0);
  const isoOrNull = (value) => value > 0 ? new Date(value * 1000).toISOString() : null;
  const elapsedOrNull = (start, end) => start > 0 && end >= start ? Math.max(0, end - start) : null;
  // 采集端从 rich_text_nodes 提取的表情映射（[tv_大哭] -> 官方图标 URL），
  // 透传给前端把占位符渲染成原生表情；老数据没有这个字段，保持缺省空对象。
  const emotes = parsed.emotes && typeof parsed.emotes === "object" && !Array.isArray(parsed.emotes)
    ? Object.fromEntries(
        Object.entries(parsed.emotes)
          .filter(([key, value]) => /^\[.+\]$/.test(String(key)) && /^https:\/\//.test(String(value)))
          .slice(0, 50),
      )
    : {};
  return {
    id: "dynamic:" + row.dynamic_id,
    relayEventId: "bilibili-dynamic:" + row.dynamic_id,
    type: "dynamic",
    sourceId: "bili_dynamic",
    sourceName: String(row.author_name || row.watch_name || "B站动态"),
    title,
    detail: description && description !== title ? description : String(parsed.type_label || "B站动态更新"),
    timestamp: epoch > 0 ? new Date(epoch * 1000).toISOString() : new Date().toISOString(),
    url: /^https:\/\/(?:t\.)?bilibili\.com\//.test(url) ? url : "",
    deliveryTrace: {
      publishedAt: isoOrNull(publishedAt),
      detectedAt: isoOrNull(detectedAt),
      queuedAt: isoOrNull(queuedAt),
      deliveredAt: isoOrNull(deliveredAt),
      detectionSeconds: elapsedOrNull(publishedAt, detectedAt),
      queueSeconds: elapsedOrNull(detectedAt, queuedAt),
      deliverySeconds: elapsedOrNull(queuedAt, deliveredAt),
      totalSeconds: elapsedOrNull(publishedAt, deliveredAt),
      status: String(row.status || "pending"),
      attempts: Math.max(0, Number(row.attempts || 0)),
    },
    ...(Object.keys(emotes).length ? { emotes } : {}),
  };
}

async function writeJsonAtomic(filePath, value) {
  await mkdir(path.dirname(filePath), { recursive: true });
  const temporary = `${filePath}.${randomUUID()}.tmp`;
  await writeFile(temporary, `${JSON.stringify(value, null, 2)}\n`, "utf8");
  await rename(temporary, filePath);
}

function readDynamicTimelineRows(service, limit = 20) {
  if (!service?.deliveryPath) return [];
  let database;
  try {
    database = new DatabaseSync(service.deliveryPath, { readOnly: true });
    const rows = database.prepare(
      "SELECT dynamic_id, watch_name, author_name, published_at, detected_at, created_at, " +
      "delivered_at, status, attempts, payload_json FROM delivery_outbox " +
      "ORDER BY created_at DESC LIMIT ?",
    ).all(Math.max(1, Math.min(Number(limit) || 20, 100)));
    return rows.map(mapDynamicRow);
  } catch {
    return [];
  } finally {
    database?.close();
  }
}

function readDynamicRowsForYear(service, year) {
  if (!service?.deliveryPath) return [];
  const offsetSeconds = 8 * 60 * 60;
  const start = (Date.UTC(year, 0, 1) / 1000) - offsetSeconds;
  const end = (Date.UTC(year + 1, 0, 1) / 1000) - offsetSeconds;
  let database;
  try {
    database = new DatabaseSync(service.deliveryPath, { readOnly: true });
    return database.prepare(
      "SELECT dynamic_id, watch_name, author_name, published_at, detected_at, created_at, " +
      "delivered_at, status, attempts, payload_json FROM delivery_outbox " +
      "WHERE created_at >= ? AND created_at < ? ORDER BY created_at DESC",
    ).all(start, end).map(mapDynamicRow);
  } catch {
    return [];
  } finally {
    database?.close();
  }
}

function readDynamicYears(service) {
  if (!service?.deliveryPath) return [];
  let database;
  try {
    database = new DatabaseSync(service.deliveryPath, { readOnly: true });
    return database.prepare(
      "SELECT DISTINCT CAST(strftime('%Y', created_at, 'unixepoch', '+8 hours') AS INTEGER) AS year " +
      "FROM delivery_outbox ORDER BY year",
    ).all().map((row) => Number(row.year)).filter(Number.isInteger);
  } catch {
    return [];
  } finally {
    database?.close();
  }
}

// 从录播/回放视频标题里解析开播时间。日期与时间分开匹配，兼容：
//   2026.07.25.21.18.06 / 2026-07-25 21:18:06 / 2026年06月17日-23时42分25秒
//   2026年06月13日-【标题】-18时53分42秒（日期和时间中间隔着标题）
function parseTimeFromTitle(title) {
  const text = String(title || "");
  const dm = text.match(/(\d{4})[.\-年/](\d{1,2})[.\-月/](\d{1,2})/);
  if (!dm) return null;
  const rest = text.slice(dm.index + dm[0].length);
  // 中文时分秒优先（最不易误匹配），再到三段式 21.18.06，最后才是 21:30。
  // 三段式要求完整三组数字，避免把标题里的版本号（如「3.4前瞻」）误当时间。
  const tm = rest.match(/(\d{1,2})时(\d{1,2})分(?:(\d{1,2})秒)?/)
    || rest.match(/(\d{1,2})[.:](\d{1,2})[.:](\d{1,2})/)
    || rest.match(/\b(\d{1,2}):(\d{2})\b/);
  const h = tm ? Number(tm[1]) : 0;
  const mi = tm ? Number(tm[2]) : 0;
  const s = tm ? Number(tm[3] || 0) : 0;
  const date = new Date(Number(dm[1]), Number(dm[2]) - 1, Number(dm[3]), h, mi, s);
  return Number.isFinite(date.getTime()) ? date : null;
}

// 拉取 B站视频信息，算出开播/下播时间供补录预填。
// 开播时间以标题里的时间为准（录播标题通常带开播时刻），没有才退化到发布时间。
// 时长用分P累加（data.duration 对多P口径不稳）。仅请求固定的 B站域名，无 SSRF 面。
async function fetchBiliVideoPreview(bvid) {
  try {
    const resp = await fetch(
      `https://api.bilibili.com/x/web-interface/view?bvid=${encodeURIComponent(bvid)}`,
      {
        headers: { "User-Agent": "Mozilla/5.0", Referer: "https://www.bilibili.com" },
        signal: AbortSignal.timeout(10000),
      },
    );
    const json = await resp.json();
    if (json.code !== 0) return { ok: false, error: `B站接口返回：${json.message || json.code}` };
    const data = json.data || {};
    const pages = Array.isArray(data.pages) ? data.pages : [];
    const durationSec = pages.length
      ? pages.reduce((total, page) => total + (Number(page.duration) || 0), 0)
      : Number(data.duration) || 0;
    const parsed = parseTimeFromTitle(data.title);
    const startMs = parsed ? parsed.getTime() : Number(data.pubdate) * 1000;
    return {
      ok: true,
      bvid,
      title: String(data.title || ""),
      owner: String(data.owner?.name || ""),
      parts: pages.length || 1,
      durationSec,
      startedAt: new Date(startMs).toISOString(),
      endedAt: new Date(startMs + durationSec * 1000).toISOString(),
      startFromTitle: Boolean(parsed),
    };
  } catch (error) {
    return { ok: false, error: "请求 B站接口失败：" + (error?.message || "网络错误") };
  }
}

// 解析视频所属合集的全部录播：逐集解析标题时间+时长，相邻/重叠的段
// （同一场直播拆的上下部，间隔 ≤30 分钟）合并成一场。
async function fetchBiliSeasonPreview(bvid) {
  try {
    const resp = await fetch(
      `https://api.bilibili.com/x/web-interface/view?bvid=${encodeURIComponent(bvid)}`,
      {
        headers: { "User-Agent": "Mozilla/5.0", Referer: "https://www.bilibili.com" },
        signal: AbortSignal.timeout(10000),
      },
    );
    const json = await resp.json();
    if (json.code !== 0) return { ok: false, error: `B站接口返回：${json.message || json.code}` };
    const season = json.data?.ugc_season;
    if (!season) return { ok: false, error: "该视频不属于任何合集" };
    const episodes = (season.sections || []).flatMap((section) => section.episodes || []);
    const segments = [];
    const skipped = [];
    for (const ep of episodes) {
      const title = String(ep.title || ep.arc?.title || "");
      const durationSec = Number(ep.arc?.duration) || 0;
      const parsed = parseTimeFromTitle(title);
      if (!parsed || !durationSec) {
        skipped.push({ bvid: ep.bvid, title, reason: parsed ? "无时长" : "标题里没解析到时间" });
        continue;
      }
      segments.push({ start: parsed.getTime(), end: parsed.getTime() + durationSec * 1000, title });
    }
    segments.sort((left, right) => left.start - right.start);
    const merged = [];
    for (const seg of segments) {
      const last = merged[merged.length - 1];
      if (last && seg.start <= last.end + 30 * 60 * 1000) {
        last.end = Math.max(last.end, seg.end);
        last.parts += 1;
      } else {
        merged.push({ start: seg.start, end: seg.end, parts: 1, title: seg.title });
      }
    }
    return {
      ok: true,
      seasonTitle: String(season.title || ""),
      epCount: episodes.length,
      sessions: merged.map((m) => ({
        startedAt: new Date(m.start).toISOString(),
        endedAt: new Date(m.end).toISOString(),
        title: m.title,
        parts: m.parts,
      })),
      skipped,
    };
  } catch (error) {
    return { ok: false, error: "请求 B站接口失败：" + (error?.message || "网络错误") };
  }
}

function readAiDecisions(service, limit = 100) {
  if (!service?.aiDecisionsPath) return { rows: [], stats: {} };
  try {
    const raw = readFileSync(service.aiDecisionsPath, "utf8");
    const lines = raw.split("\n").filter(Boolean);
    if (lines.length < 2) return { rows: [], stats: {} };
    const header = lines[0].split("\t");
    const dataLines = lines.slice(1);
    // Parse rows (newest first)
    const allRows = [];
    for (let i = dataLines.length - 1; i >= 0; i--) {
      const cols = dataLines[i].split("\t");
      if (cols.length < 5) continue;
      const row = {};
      for (let j = 0; j < header.length; j++) row[header[j]] = cols[j] || "";
      allRows.push(row);
    }
    // Stats
    const stats = { total: allRows.length, urgent: 0, normal: 0, skip: 0 };
    for (const row of allRows) {
      const action = (row["AI\u5224\u5b9a"] || "").toLowerCase();
      if (action === "urgent") stats.urgent++;
      else if (action === "skip") stats.skip++;
      else stats.normal++;
    }
    return { rows: allRows.slice(0, limit), stats };
  } catch {
    return { rows: [], stats: {} };
  }
}

export function createMonitorRuntime({
  config = sourceConfig,
  backupDirectory = backupRoot,
  auditFile = auditPath,
  checkerFile = checkerPath,
  eventFile = timelinePath,
  activityFile = activityPath,
  annualDirectory = annualReportRoot,
  processRunner = runProcess,
  dynamicEventReader = null,
  douyinEventReader = undefined,
  annualDynamicReader = null,
  annualDynamicYearsReader = null,
  biliRoomResolver = undefined,
  biliUserResolver = undefined,
  nowProvider = () => new Date(),
  // 游戏官号情报采集：测试传 null 禁用，避免测试环境真拉 B 站
  gameNewsService = undefined,
  movieEasterEggService = undefined,
  importantDateFile = path.join(path.dirname(activityFile), path.basename(importantDatePath)),
  controlCommandFile = undefined,
  controlStateFile = undefined,
  logger = console,
} = {}) {
  const notificationQueues = deliveryQueues(config.services, config === sourceConfig ? suiteRoot : path.dirname(activityFile));
  const watchdogFiles = [];
  if (config.services.bili_live?.heartbeatPath) watchdogFiles.push({ id: "bili_live", name: "B站直播看门狗",
    file: path.join(path.dirname(config.services.bili_live.heartbeatPath), "live_monitor_watchdog_state.json") });
  if (config.services.douyin_live?.healthPath) watchdogFiles.push({ id: "douyin_live", name: "抖音看门狗",
    file: path.join(path.dirname(path.dirname(config.services.douyin_live.healthPath)), "dlr_watchdog_state.json") });
  let deliveryCache = null, deliveryCheckedAt = 0;
  const notifications = (force = false) => {
    if (force || !deliveryCache || Date.now() - deliveryCheckedAt > 30000) {
      deliveryCache = { ...readDeliveryJobs(notificationQueues), watchdogs: readWatchdogBacklogs(watchdogFiles) };
      deliveryCheckedAt = Date.now();
    }
    return deliveryCache;
  };
  const localControlCommandFile = controlCommandFile || (config === sourceConfig
    ? monitorControlCommandPath
    : path.join(path.dirname(activityFile), "monitor-control-command.json"));
  const localControlStateFile = controlStateFile || (config === sourceConfig
    ? monitorControlStatePath
    : path.join(path.dirname(activityFile), "monitor-control-state.json"));
  const configManager = new ConfigManager({
    services: config.services,
    backupRoot: backupDirectory,
    biliRoomResolver: biliRoomResolver === undefined
      ? (config === sourceConfig ? resolveBiliRoomMetadata : null)
      : biliRoomResolver,
    biliUserResolver: biliUserResolver === undefined
      ? (config === sourceConfig ? resolveBiliUserMetadata : null)
      : biliUserResolver,
  });
  async function audit(event, details) {
    try {
      await writeAudit(auditFile, event, details);
    } catch (error) {
      logger.error("审计日志写入失败", event, error);
    }
  }
  const timelineStore = new TimelineStore(eventFile);
  const activityStore = new ActivityStore(activityFile);
  const gameNews = gameNewsService === undefined
    ? new GameNewsService({
      sourcesPath: gameNewsSourcesPath,
      cachePath: gameNewsCachePath,
      biliDynamicConfigPath: config.services.bili_dynamic.configPath,
    })
    : gameNewsService;
  const movieEasterEgg = movieEasterEggService === undefined
    ? (config === sourceConfig
      ? new MovieEasterEggService({ cachePath: movieEasterEggCachePath, nowProvider })
      : null)
    : movieEasterEggService;
  const importantDateStore = new ImportantDateStore({ filePath: importantDateFile, nowProvider });
  const readDynamicEvents = dynamicEventReader ||
    (() => readDynamicTimelineRows(config.services.bili_dynamic, 30));
  const biliFolder = config.services.bili_live?.heartbeatPath
    ? path.dirname(config.services.bili_live.heartbeatPath) : null;
  const readBiliSessions = cachedHistoryFile(biliFolder && path.join(biliFolder, "sessions.jsonl"), parseHistoryLines);
  const readBiliStates = cachedHistoryFile(biliFolder && path.join(biliFolder, "state.json"), JSON.parse);
  const readDouyinEvents = douyinEventReader === undefined
    ? (config.services.douyin_live?.eventsPath
      ? cachedHistoryFile(config.services.douyin_live.eventsPath, parseHistoryLines) : null)
    : douyinEventReader;
  let lastBiliSessions, lastBiliStates, lastDouyinEvents;

  async function syncActivitySources() {
    const [biliSessions, biliStates, douyinEvents] = await Promise.all([
      readBiliSessions(), readBiliStates(), readDouyinEvents?.(),
    ]);
    if (biliSessions !== lastBiliSessions || biliStates !== lastBiliStates) {
      const { rows, rooms } = biliHistory(biliSessions, biliStates);
      activityStore.syncEvidence(rows, { closedBiliRooms: rooms });
      lastBiliSessions = biliSessions;
      lastBiliStates = biliStates;
    }
    if (douyinEvents !== lastDouyinEvents) {
      activityStore.syncEvidence(douyinHistory(douyinEvents));
      lastDouyinEvents = douyinEvents;
    }
  }
  const annualReportStore = new AnnualReportStore({
    directory: annualDirectory,
    activityStore,
    dynamicReader: annualDynamicReader || ((year) => readDynamicRowsForYear(config.services.bili_dynamic, year)),
    dynamicYearsReader: annualDynamicYearsReader || (() => readDynamicYears(config.services.bili_dynamic)),
  });
  const sseClients = new Set();
  const actionPreviews = new Map();
  // One promise per service makes restart/repair idempotent from the browser's
  // point of view. If the user saves another change while a restart is still
  // finishing, the second confirmation joins the existing operation instead
  // of consuming its token and leaving the modal stuck with an expired token.
  const activeServiceActions = new Map();
  let truth = {};
  let cachedState = null;
  let diagnosticsCache = null;
  let fastTimer = null;
  let truthTimer = null;
  let timersStarted = false;
  let fastInFlight = false;
  let truthInFlight = null;
  let lastDynamicScan = 0;
  let lastDouyinScan = 0;
  let lastAnnualCheckDay = "";
  let pendingControl = null;
  const ackFile = config === sourceConfig ? notificationAckRequestPath : path.join(path.dirname(eventFile), "notification-ack-request.json");
  let notificationAckWrite = Promise.resolve();
  let lastControlFingerprint = "";

  function broadcast(event, value) {
    const payload =
      "event: " + event + "\n" +
      "data: " + JSON.stringify(value) + "\n\n";
    for (const client of sseClients) {
      if (client.destroyed || client.writableEnded) continue;
      try {
        client.write(payload);
      } catch (error) {
        client.destroy(error);
      }
    }
  }

  function fallbackControlState(message = "本机控制代理正在同步") {
    return {
      mode: "mixed",
      commandId: "",
      taskStates: {},
      lastResult: null,
      message,
      updatedAt: new Date().toISOString(),
    };
  }

  async function readControlState() {
    let saved;
    try {
      saved = JSON.parse(await readFile(localControlStateFile, "utf8"));
    } catch {
      saved = fallbackControlState();
    }
    const normalized = {
      mode: ["active", "pausing", "paused", "resuming", "mixed"].includes(saved?.mode)
        ? saved.mode
        : "mixed",
      commandId: String(saved?.commandId || ""),
      taskStates: saved?.taskStates && typeof saved.taskStates === "object" ? saved.taskStates : {},
      lastResult: typeof saved?.lastResult === "boolean" ? saved.lastResult : null,
      message: String(saved?.message || ""),
      updatedAt: String(saved?.updatedAt || new Date(0).toISOString()),
    };

    if (pendingControl) {
      if (normalized.commandId === pendingControl.commandId) {
        if (!["pausing", "resuming"].includes(normalized.mode)) pendingControl = null;
        return normalized;
      }
      if (Date.now() - pendingControl.requestedAt < 120_000) return pendingControl.state;
      pendingControl = null;
    }

    const updatedAt = Date.parse(normalized.updatedAt);
    if (!Number.isFinite(updatedAt) || Date.now() - updatedAt > 120_000) {
      return {
        ...normalized,
        mode: "mixed",
        lastResult: false,
        message: "本机控制代理超过两分钟未更新",
      };
    }
    return normalized;
  }

  async function requestControl(action) {
    if (!new Set(["pause_all_force", "resume_all"]).has(action)) {
      throw new RequestError("不支持的监控控制动作");
    }
    const current = await readControlState();
    if (["pausing", "resuming"].includes(current.mode)) {
      throw new RequestError("已有监控控制命令正在执行");
    }
    const targetMode = action === "pause_all_force" ? "paused" : "active";
    if (current.mode === targetMode) {
      return { ok: true, unchanged: true, control: current };
    }

    const commandId = randomUUID();
    const requestedAt = Date.now();
    const command = {
      commandId,
      action,
      source: "website",
      requestedAt: new Date(requestedAt).toISOString(),
    };
    const state = {
      ...current,
      mode: action === "pause_all_force" ? "pausing" : "resuming",
      commandId,
      lastResult: null,
      message: action === "pause_all_force" ? "正在强制暂停三个监控" : "正在恢复三个监控",
      updatedAt: command.requestedAt,
    };
    await mkdir(path.dirname(localControlCommandFile), { recursive: true });
    const temporary = localControlCommandFile + "." + commandId + ".tmp";
    await writeFile(temporary, JSON.stringify(command), "utf8");
    try {
      await link(temporary, localControlCommandFile);
    } catch (error) {
      if (error.code === "EEXIST") throw new RequestError("已有监控控制命令等待执行");
      throw error;
    } finally {
      await unlink(temporary);
    }
    pendingControl = { commandId, requestedAt, state };
    broadcast("control", state);
    await audit("monitor-control-requested", { commandId, action, source: "website" });
    return { ok: true, accepted: true, control: state };
  }

  async function captureTimeline(services, timestamp) {
    await loadRoomMetadataCache();
    const previousBusiness = timelineStore.observation("business") || {};
    const previousStatuses = timelineStore.observation("statuses") || {};
    const nextBusiness = {};
    const nextStatuses = {};
    const candidates = [];
    const timelineUpdates = [];

    for (const service of services) {
      nextStatuses[service.id] = service.status;
      const previousStatus = previousStatuses[service.id];
      if (previousStatus && previousStatus !== service.status) {
        const recovered = service.status === "OK";
        candidates.push({
          id: "status:" + service.id + ":" + service.status + ":" + timestamp,
          type: recovered ? "recovery" : "warning",
          sourceId: service.id,
          sourceName: service.name,
          title: recovered ? service.name + " 已恢复稳定" : service.name + " " + (service.status === "FAIL" ? "需要介入" : "出现提醒"),
          detail: service.detail || (recovered ? "心跳与业务状态已经恢复正常。" : "请查看当前服务卡片中的诊断信息。"),
          timestamp,
          url: "",
        });
      }
    }

    // Business "active" may only flip on a TRUSTWORTHY reading. When a monitor's
    // heartbeat is missing/stale (source_status UNKNOWN, transient network /
    // rate-limit errors, or the service itself is FAIL — e.g. right after a
    // restart), we don't actually know the live state, so we carry forward the
    // last known value. Treating "unknown" as "offline" was firing spurious
    // "下播了" notifications without a matching start.
    const knownLiveStates = ["LIVE", "LIVING", "ONLINE", "NOT_LIVE", "OFFLINE", "ROUND"];
    const biliLive = services.find((service) => service.id === "bili_live");
    const biliStatus = String(biliLive?.metrics?.source_status || "").toUpperCase();
    const previousBili = previousBusiness.bili_live || {};
    const previousRooms = previousBili.rooms || {};
    const biliTrustworthy = Boolean(biliLive) && biliLive.status !== "FAIL" && knownLiveStates.includes(biliStatus);
    const biliOnAir = ["LIVE", "LIVING", "ONLINE"].includes(biliStatus);
    // The heartbeat surfaces one aggregate status + the single room currently on
    // air. We track each monitored room's active state SEPARATELY so every
    // start/end is attributed to the room that actually flipped — no more "A
    // opened but B recorded as closed". On an untrustworthy reading we carry
    // every room's last known state forward.
    const liveRoom = biliTrustworthy && biliOnAir && biliLive?.metrics?.room_id ? String(biliLive.metrics.room_id) : "";
    const reportedRooms = Array.isArray(biliLive?.metrics?.rooms) ? biliLive.metrics.rooms.map(String) : [];
    const reportedRoomStates = biliLive?.metrics?.room_states && typeof biliLive.metrics.room_states === "object"
      ? biliLive.metrics.room_states
      : null;
    const roomKeys = new Set([
      ...Object.keys(previousRooms),
      ...reportedRooms,
      ...Object.keys(reportedRoomStates || {}),
    ]);
    if (liveRoom) roomKeys.add(liveRoom);
    const nextRooms = {};
    for (const room of roomKeys) {
      const perRoom = reportedRoomStates?.[room];
      if (perRoom) {
        const perRoomStatus = String(perRoom.status || "UNKNOWN").toUpperCase();
        const perRoomTrustworthy = Boolean(biliLive)
          && biliLive.status !== "FAIL"
          && knownLiveStates.includes(perRoomStatus);
        nextRooms[room] = {
          relayEventId: perRoomTrustworthy ? perRoom.live_event_id || "" : previousRooms[room]?.relayEventId || "",
          active: perRoomTrustworthy
            ? ["LIVE", "LIVING", "ONLINE"].includes(perRoomStatus)
            : Boolean(previousRooms[room]?.active),
        };
      } else {
        nextRooms[room] = {
          active: biliTrustworthy ? room === liveRoom : Boolean(previousRooms[room]?.active),
        };
      }
    }
    nextBusiness.bili_live = { rooms: nextRooms, active: Object.values(nextRooms).some((room) => room.active) };

    const douyinLive = services.find((service) => service.id === "douyin_live");
    const previousDouyin = previousBusiness.douyin_live || { rooms: {}, active: false };
    const douyinTrustworthy = Boolean(douyinLive) && douyinLive.status !== "FAIL";
    const reportedDouyinRooms = douyinLive?.metrics?.room_states && typeof douyinLive.metrics.room_states === "object"
      ? douyinLive.metrics.room_states
      : {};
    const douyinRooms = {};
    for (const roomKey of new Set([...Object.keys(previousDouyin.rooms || {}), ...Object.keys(reportedDouyinRooms)])) {
      const reported = reportedDouyinRooms[roomKey];
      douyinRooms[roomKey] = reported && douyinTrustworthy
        ? {
            active: Boolean(reported.active),
            recording: Boolean(reported.recording),
            anchorName: String(reported.anchor_name || "抖音主播"),
            title: String(reported.title || ""),
            url: String(reported.url || ""),
          }
        : { ...(previousDouyin.rooms?.[roomKey] || { active: false }) };
    }
    const douyinActiveCount = Object.values(douyinRooms).filter((room) => room.active).length;
    nextBusiness.douyin_live = {
      rooms: douyinRooms,
      active: douyinTrustworthy ? douyinActiveCount > 0 : Boolean(previousDouyin.active),
      detail: douyinTrustworthy ? String(douyinActiveCount) : (previousDouyin.detail || "0"),
    };

    const twitchLive = services.find((service) => service.id === "twitch_live");
    const previousTwitch = previousBusiness.twitch_live || { channels: {}, active: false };
    const twitchTrustworthy = Boolean(twitchLive) && twitchLive.status !== "FAIL";
    const reportedTwitch = twitchLive?.metrics?.channel_states && typeof twitchLive.metrics.channel_states === "object"
      ? twitchLive.metrics.channel_states
      : {};
    const twitchChannels = {};
    for (const login of new Set([...Object.keys(previousTwitch.channels || {}), ...Object.keys(reportedTwitch)])) {
      const reported = reportedTwitch[login];
      twitchChannels[login] = reported && twitchTrustworthy
        ? { active: Boolean(reported.active), displayName: String(reported.display_name || login), title: String(reported.title || "") }
        : { ...(previousTwitch.channels?.[login] || { active: false, displayName: login, title: "" }) };
    }
    nextBusiness.twitch_live = {
      channels: twitchChannels,
      active: Object.values(twitchChannels).some((channel) => channel.active),
    };

    const activityObservations = [
      activityStore.observe({
        sourceId: "twitch_live",
        sourceName: "Twitch直播",
        active: nextBusiness.twitch_live.active,
        timestamp,
      }),
    ];
    if (!biliFolder) {
      activityObservations.push(activityStore.observe({
        sourceId: "bili_live", sourceName: "B站直播", active: nextBusiness.bili_live.active, timestamp,
      }));
    }
    if (!readDouyinEvents) {
      activityObservations.push(activityStore.observe({
        sourceId: "douyin_live",
        sourceName: "抖音直播",
        active: nextBusiness.douyin_live.active,
        timestamp,
      }));
    }
    await Promise.all(activityObservations);

    const emitBusiness = (starting, serviceId, roomId) => {
      const serviceName = serviceId === "bili_live" ? "B站直播" : serviceId === "twitch_live" ? "Twitch直播" : "抖音直播";
      const anchorName = roomId ? (roomMetadataCache.get(String(roomId))?.name || "") : "";
      const title = anchorName
        ? anchorName + (starting ? " 开播了" : " 下播了")
        : serviceName + (starting ? "已开始" : "已结束");
      const detail = serviceId === "bili_live" && roomId
        ? (anchorName ? serviceName + " · 房间 " + roomId : "监控房间 " + roomId)
        : starting ? "检测到录制或直播状态进入活动中。" : "活动信号已经恢复为空闲状态。";
      candidates.push({
        id: "business:" + serviceId + (roomId ? ":" + roomId : "") + ":" + (starting ? "start" : "end") + ":" + timestamp,
        type: starting ? "live_start" : "live_end",
        sourceId: serviceId,
        sourceName: serviceName,
        title,
        detail,
        timestamp,
        relayEventId: serviceId !== "bili_live" ? "" : starting ? nextRooms[roomId]?.relayEventId || ""
          : previousRooms[roomId]?.relayEventId ? previousRooms[roomId].relayEventId + ":end" : "",
        url: serviceId === "bili_live" && roomId ? "https://live.bilibili.com/" + roomId : "",
      });
    };

    // B站：逐房间对比，谁翻转就记谁（避免张冠李戴）。
    for (const [room, current] of Object.entries(nextBusiness.bili_live.rooms)) {
      const previous = previousRooms[room];
      if (!previous || previous.active === current.active) continue;
      emitBusiness(current.active, "bili_live", room);
    }
    // 旧版无事件账本时保留聚合兼容逻辑；新版使用录制器逐房间事件。
    if (!readDouyinEvents && previousBusiness.douyin_live && previousBusiness.douyin_live.active !== nextBusiness.douyin_live.active) {
      emitBusiness(nextBusiness.douyin_live.active, "douyin_live", "");
    }
    for (const [login, current] of Object.entries(nextBusiness.twitch_live.channels)) {
      const previous = previousTwitch.channels?.[login];
      if (!previous || previous.active === current.active) continue;
      const displayName = current.displayName || login;
      candidates.push({
        id: "business:twitch_live:" + login + ":" + (current.active ? "start" : "end") + ":" + timestamp,
        type: current.active ? "live_start" : "live_end",
        sourceId: "twitch_live",
        sourceName: "Twitch直播",
        title: displayName + (current.active ? " 开播了" : " 下播了"),
        detail: current.active ? (current.title || "Twitch 直播已开始") : "本场 Twitch 直播已经结束",
        timestamp,
        url: "https://www.twitch.tv/" + login,
      });
    }

    const observations = { business: nextBusiness, statuses: nextStatuses };
    if (readDouyinEvents && Date.now() - lastDouyinScan >= 1500) {
      lastDouyinScan = Date.now();
      const rows = (lastDouyinEvents || []).filter(event => event?.id && event?.timestamp && event?.type).slice(-1000);
      const previousIds = timelineStore.observation("douyinEventIds");
      const known = new Set(Array.isArray(previousIds) ? previousIds : []);
      const unseen = rows.filter((event) => !known.has(event.id));
      for (const event of unseen.sort((left, right) => String(left.timestamp).localeCompare(String(right.timestamp)))) {
        candidates.push(event);
      }
      observations.douyinEventIds = rows.map((event) => event.id).slice(-1000);
    }
    if (Date.now() - lastDynamicScan >= 5000) {
      lastDynamicScan = Date.now();
      const rows = await readDynamicEvents();
      const previousIds = timelineStore.observation("dynamicIds");
      const known = new Set(Array.isArray(previousIds) ? previousIds : []);
      const unseen = Array.isArray(previousIds)
        ? rows.filter((event) => !known.has(event.id))
        : rows.slice(0, 10);
      candidates.push(...unseen);
      if (Array.isArray(previousIds)) {
        timelineUpdates.push(...rows.filter((event) => known.has(event.id)));
      }
      observations.dynamicIds = rows.map((event) => event.id).slice(0, 100);
    }

    const { added, signals, updated } = await timelineStore.apply({
      notify: Boolean(timelineStore.observation("business")),
      events: candidates,
      updates: timelineUpdates,
      observations,
    });
    for (const event of signals) broadcast("timeline", event);
    for (const event of updated) broadcast("timeline-update", event);
    const annualCheckDay = String(timestamp).slice(0, 10);
    if (annualCheckDay && annualCheckDay !== lastAnnualCheckDay) {
      lastAnnualCheckDay = annualCheckDay;
      await annualReportStore.maybeFinalize(new Date(timestamp));
    }
    return added;
  }
  async function pollFast() {
    if (fastInFlight) return cachedState;
    fastInFlight = true;
    try {
      const [checked, control] = await Promise.all([
        fastCheck(config.services, truth),
        readControlState(),
      ]);
      const delivery = notifications();
      for (const job of delivery.jobs.filter(job => job.manualOnly || Date.now() / 1000 - job.createdAt > 900)) {
        const id = job.queue === "douyin_feishu" ? "douyin_live" : job.queue;
        const service = checked.services.find(item => item.id === id);
        if (service && service.status === "OK") {
          service.status = "WARN";
          service.detail = [service.detail, "通知投递失败，请查看页面底部待处理通知"].filter(Boolean).join("；");
        }
      }
      cachedState = {
        timestamp: checked.checkedAt,
        refresh: { fastMs: config.api.fastPollMs, truthMs: config.api.truthVerifyMs },
        check_duration_ms: checked.durationMs,
        ...statusCounts(checked.services),
        services: checked.services,
        control,
      };
      try {
        await syncActivitySources();
      } catch (error) {
        await audit("activity-source-error", { message: error.message });
      }
      if (!["paused", "pausing", "resuming"].includes(control.mode)) {
        try {
          await captureTimeline(checked.services, checked.checkedAt);
        } catch (error) {
          await audit("timeline-capture-error", { message: error.message });
        }
      }
      const controlFingerprint = JSON.stringify(control);
      if (controlFingerprint !== lastControlFingerprint) {
        lastControlFingerprint = controlFingerprint;
        broadcast("control", control);
      }
      broadcast("state", cachedState);
      return cachedState;
    } catch (error) {
      await audit("fast-check-error", { message: error.message });
      if (cachedState) {
        cachedState = {
          ...cachedState,
          checker_error: error.message,
          timestamp: new Date().toISOString(),
        };
        broadcast("state", cachedState);
      }
      return cachedState;
    } finally {
      fastInFlight = false;
    }
  }

  async function runTruthCheck(extraArgs = [], timeoutMs = 30000) {
    const started = performance.now();
    const result = await processRunner(
      "powershell.exe",
      [
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        checkerFile,
        "-Json",
        "-NoPause",
        ...extraArgs,
      ],
      timeoutMs,
    );
    const services = parseJsonOutput(result.stdout);
    if (!services.length) {
      throw new Error(result.stderr.trim() || "真实性复核没有返回服务数据");
    }
    return {
      services,
      durationMs: Math.round(performance.now() - started),
      raw: result.stdout,
    };
  }

  async function pollTruth({ strict = false } = {}) {
    if (!truthInFlight) {
      const work = (async () => {
        try {
          const checked = await runTruthCheck();
          const verifiedAt = new Date().toISOString();
          truth = Object.fromEntries(
            checked.services.map((service) => [
              service.id,
              {
                status: service.status,
                repairable: service.repairable,
                detail: service.detail,
                verifiedAt,
                durationMs: checked.durationMs,
              },
            ]),
          );
          await pollFast();
          return truth;
        } catch (error) {
          await audit("truth-check-error", { message: error.message });
          throw error;
        }
      })();
      truthInFlight = work;
      const clear = () => {
        if (truthInFlight === work) truthInFlight = null;
      };
      work.then(clear, clear);
    }
    try {
      return await truthInFlight;
    } catch (error) {
      if (strict) throw error;
      return truth;
    }
  }

  function fastPollDelay() {
    const observed = Math.max(Number(config.api.fastPollMs) || 2000, 250);
    const idle = Math.max(Number(config.api.idleFastPollMs) || 10000, observed);
    return sseClients.size > 0 ? observed : idle;
  }

  function scheduleFastPoll() {
    if (!timersStarted) return;
    if (fastTimer) clearTimeout(fastTimer);
    fastTimer = setTimeout(async () => {
      try {
        await pollFast();
      } finally {
        scheduleFastPoll();
      }
    }, fastPollDelay());
  }

  async function refreshDiagnostics() {
    const visibleServices = Object.fromEntries(
      Object.entries(config.services).filter(([, service]) => !service.hidden),
    );
    const paths = await validateSourcePaths(visibleServices);
    const taskRows = [];
    for (const [serviceId, service] of Object.entries(visibleServices)) {
      const tasks = [];
      for (const [role, taskName] of [
        ["main", service.mainTask],
        ["watchdog", service.watchdogTask],
      ]) {
        try {
          const result = await processRunner(
            "schtasks.exe",
            ["/Query", "/TN", taskName],
            10000,
          );
          tasks.push({ role, taskName, exists: result.code === 0 });
        } catch {
          tasks.push({ role, taskName, exists: false });
        }
      }
      taskRows.push({ serviceId, tasks });
    }
    diagnosticsCache = {
      checkedAt: new Date().toISOString(),
      paths,
      tasks: taskRows,
    };
    return diagnosticsCache;
  }

  function previewAction({ serviceId, action }) {
    const service = config.services[serviceId];
    if (!service) throw new RequestError("未知的监控服务");
    if (!["repair", "restart"].includes(action)) {
      throw new RequestError("不支持的操作");
    }
    const current = cachedState?.services?.find((item) => item.id === serviceId);
    if (action === "repair" && !current?.repairable) {
      throw new RequestError("当前服务没有可安全修复的缺失进程或看门狗");
    }
    const token = randomUUID();
    const preview = {
      token,
      serviceId,
      action,
      taskName: service.mainTask,
      summary:
        action === "repair"
          ? "调用现有安全修复逻辑：" + service.name
          : "依次重置主任务与看门狗，并等待新的有效心跳（不会触碰已禁用旧任务）",
      expiresAt: Date.now() + ACTION_TTL_MS,
    };
    actionPreviews.set(token, preview);
    return {
      ...preview,
      expiresAt: new Date(preview.expiresAt).toISOString(),
    };
  }

  async function pollTruthWhileObserved() {
    // A full truth check starts Windows PowerShell and inspects scheduled tasks.
    // It is useful while somebody is looking at the dashboard, but waking that
    // process on every configured deep-check interval with no UI creates frametime and
    // memory spikes. The lightweight heartbeat/timeline poll remains active so
    // live history and notifications are still captured in the background.
    if (sseClients.size === 0) return truth;
    return pollTruth();
  }

  async function waitForServiceRecovery(serviceId, timeoutMs = 35000) {
    const deadline = Date.now() + timeoutMs;
    let current = null;
    do {
      const state = await pollFast();
      current = state?.services?.find((item) => item.id === serviceId) || null;
      const heartbeatFresh = Number(current?.heartbeat_age) >= 0 &&
        Number(current?.heartbeat_age) <= Math.min(15, Number(current?.stale_sec) || 15);
      if (
        current?.running &&
        heartbeatFresh &&
        current.truth_status !== "FAIL" &&
        !current.repairable
      ) {
        return current;
      }
      await new Promise((resolve) => setTimeout(resolve, 1500));
    } while (Date.now() < deadline);
    throw new Error(
      current?.detail || "恢复命令已执行，但新进程没有在 35 秒内写入有效心跳",
    );
  }

  async function runAction(preview) {
    const service = config.services[preview.serviceId];
      await audit("action-start", {
        serviceId: preview.serviceId,
        action: preview.action,
        taskName: preview.taskName,
      });

      const guardScope = {
        bili_live: "bili_live",
        douyin_live: "douyin_live",
      }[preview.serviceId];
      if (guardScope && preview.action === "restart") {
        const checked = await processRunner(
          "powershell.exe",
          [
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            recordingGuardPath,
            "-Scope",
            guardScope,
          ],
          15000,
        );
        if (checked.code !== 0) {
          const reason = (checked.stdout || checked.stderr || "无法确认当前录制状态").trim();
          await audit("action-blocked-recording", {
            serviceId: preview.serviceId,
            action: preview.action,
            reason,
          });
          throw new RequestError(reason);
        }
      }

      if (preview.action === "repair") {
        // The copied checker only starts missing main/watchdog processes. It
        // intentionally refuses to hide network/authentication warnings.
        const repaired = await runTruthCheck(
          ["-FixServices", preview.serviceId],
          120000,
        );
        const repairedService = repaired.services.find(
          (item) => item.id === preview.serviceId,
        );
        if (!repairedService?.running || repairedService.repairable) {
          throw new Error(
            repairedService?.detail || "修复命令已执行，但服务尚未恢复",
          );
        }
      } else if (["bili_dynamic", "bili_live", "douyin_live"].includes(preview.serviceId)) {
        const restarted = await processRunner(
          "powershell.exe",
          [
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            restartServicePath,
            "-ServiceId",
            preview.serviceId,
          ],
          90000,
        );
        if ([73, 74].includes(restarted.code)) {
          const reason = restarted.code === 73
            ? "录制已开始，已取消重启"
            : "无法确认录制空闲，已取消重启";
          await audit("action-blocked-recording", { serviceId: preview.serviceId, action: preview.action, reason });
          throw new RequestError(reason);
        }
        if (restarted.code !== 0) {
          throw new Error("重启失败，请检查本机任务和监控日志");
        }
      } else {
        // Only an allowlisted _MonitorSuiteCommunity task can reach this branch. Arbitrary
        // task names and command lines are never accepted from the browser.
        await processRunner(
          "schtasks.exe",
          ["/End", "/TN", service.mainTask],
          15000,
        );
        await processRunner(
          "schtasks.exe",
          ["/End", "/TN", service.watchdogTask],
          15000,
        );
        await new Promise((resolve) => setTimeout(resolve, 1200));
        const watchdogStarted = await processRunner(
          "schtasks.exe",
          ["/Run", "/TN", service.watchdogTask],
          15000,
        );
        if (watchdogStarted.code !== 0) {
          throw new Error(watchdogStarted.stderr.trim() || "看门狗任务启动失败");
        }
        await new Promise((resolve) => setTimeout(resolve, 500));
        const mainStarted = await processRunner(
          "schtasks.exe",
          ["/Run", "/TN", service.mainTask],
          15000,
        );
        if (mainStarted.code !== 0) {
          throw new Error(mainStarted.stderr.trim() || "主任务启动失败");
        }
      }
      await pollTruth();
      const recoveredService = await waitForServiceRecovery(preview.serviceId);
      await audit("action-complete", {
        serviceId: preview.serviceId,
        action: preview.action,
        status: recoveredService.status,
        heartbeatAge: recoveredService.heartbeat_age,
      });
      return {
        ok: true,
        serviceId: preview.serviceId,
        action: preview.action,
        state: cachedState,
      };
  }

  async function applyAction(token) {
    const preview = actionPreviews.get(token);
    if (!preview || preview.expiresAt < Date.now()) {
      actionPreviews.delete(token);
      throw new RequestError("操作确认已过期");
    }

    const existing = activeServiceActions.get(preview.serviceId);
    if (existing) {
      if (existing.action !== preview.action ||
          existing.taskName !== preview.taskName) {
        throw new RequestError("该服务正在执行另一项操作，请完成后刷新");
      }
      actionPreviews.delete(token);
      const result = await existing.operation;
      return { ...result, coalesced: true };
    }

    actionPreviews.delete(token);
    const operation = runAction(preview);
    activeServiceActions.set(preview.serviceId, {
      operation, action: preview.action, taskName: preview.taskName,
    });
    try {
      return await operation;
    } finally {
      if (activeServiceActions.get(preview.serviceId)?.operation === operation) {
        activeServiceActions.delete(preview.serviceId);
      }
    }
  }

  async function handler(req, res) {
    const origin = req.headers.origin;
    if (!timersStarted) return sendJson(res, 503, { error: "监控面板正在启动，请稍后重试" }, origin);
    if (req.method === "OPTIONS") {
      if (origin && !ALLOWED_ORIGINS.has(origin)) {
        return sendJson(res, 403, { error: "来源不允许" });
      }
      const headers = responseHeaders(origin);
      headers["Access-Control-Allow-Headers"] = "Content-Type";
      headers["Access-Control-Allow-Methods"] = "GET,POST,OPTIONS";
      res.writeHead(204, headers);
      return res.end();
    }

    try {
      assertLocalOrigin(req);
      const url = new URL(req.url || "/", "http://127.0.0.1");

      if (req.method === "GET" && url.pathname === "/api/health") {
        return sendJson(
          res,
          200,
          {
            ok: true,
            name: "LocalMonitorCenter",
            timestamp: new Date().toISOString(),
          },
          origin,
        );
      }
      if (req.method === "GET" && url.pathname === "/api/recordings") {
        const serviceId = url.searchParams.get("service");
        if (!["douyin_live", "bili_live"].includes(serviceId)) return sendJson(res, 400, { error: "不支持的录制服务" }, origin);
        return sendJson(res, 200, await recordingDetails(config.services, serviceId), origin);
      }
      if (req.method === "GET" && url.pathname === "/api/state") {
        return sendJson(
          res,
          200,
          cachedState || {
            ok: 0,
            warn: 0,
            fail: 0,
            total: 0,
            services: [],
          },
          origin,
        );
      }
      if (req.method === "GET" && url.pathname === "/api/delivery") {
        return sendJson(res, 200, notifications(true), origin);
      }
      if (req.method === "POST" && url.pathname === "/api/delivery/retry") {
        const result = retryDelivery(notificationQueues, await readBody(req));
        deliveryCheckedAt = 0;
        await audit("delivery-retry", { ok: true });
        return sendJson(res, 200, result, origin);
      }
      if (req.method === "POST" && url.pathname === "/api/state/refresh") {
        await pollFast();
        return sendJson(res, 200, cachedState, origin);
      }
      if (req.method === "POST" && url.pathname === "/api/state/verify") {
        await pollTruth({ strict: true });
        return sendJson(res, 200, cachedState, origin);
      }
      if (req.method === "GET" && url.pathname === "/api/control") {
        return sendJson(res, 200, await readControlState(), origin);
      }
      if (req.method === "POST" && url.pathname === "/api/control") {
        const body = await readBody(req);
        return sendJson(res, 202, await requestControl(String(body?.action || "")), origin);
      }
      if (req.method === "GET" && url.pathname === "/api/timeline") {
        const limitValue = url.searchParams.get("limit");
        const limit = limitValue === null ? undefined : Math.max(1, Number(limitValue) || 1);
        const type = String(url.searchParams.get("type") || "");
        return sendJson(
          res,
          200,
          {
            events: timelineStore.list({ limit, type }),
            generatedAt: new Date().toISOString(),
          },
          origin,
        );
      }
      if (req.method === "POST" && url.pathname === "/api/notifications/acknowledge") {
        const body = await readBody(req);
        const requested = body?.through === undefined ? Date.now() : Date.parse(body.through);
        if (!Number.isFinite(requested) || requested <= 0) throw new RequestError("确认时间无效");
        const action = {
          actionId: randomUUID(), action: "acknowledge", eventId: "*", source: "website",
          occurredAt: new Date(Math.min(Date.now(), requested)).toISOString(),
        };
        const write = async () => {
          // Neither an old tab nor a delayed client retry may roll the cloud cutoff back.
          if ((timelineStore.observation("signals")?.through || 0) >= Date.parse(action.occurredAt)) return;
          await writeJsonAtomic(ackFile, action);
          await timelineStore.apply({ ack: action });
        };
        notificationAckWrite = notificationAckWrite.then(write, write);
        await notificationAckWrite;
        broadcast("notification-ack", action);
        return sendJson(res, 200, { ok: true, ...action }, origin);
      }
      if (req.method === "POST" && url.pathname === "/api/notifications/remote-ack") {
        const body = await readBody(req);
        const eventId = typeof body?.eventId === "string" ? body.eventId.trim() : "";
        if (!eventId || eventId === "*" || eventId.length > 160) throw new RequestError("缺少有效的单条通知编号");
        const action = {
          actionId: String(body?.actionId || randomUUID()), eventId, action: "acknowledge",
          source: body?.source === "app" ? "app" : "remote",
          occurredAt: String(body?.occurredAt || new Date().toISOString()),
        };
        await timelineStore.apply({ ack: action });
        broadcast("notification-ack", action);
        return sendJson(res, 200, { ok: true, ...action }, origin);
      }
      if (req.method === "GET" && url.pathname === "/api/ai-decisions") {
        const limit = Math.min(200, Math.max(1, Number(url.searchParams.get("limit")) || 100));
        const decisions = readAiDecisions(config.services.bili_dynamic, limit);
        return sendJson(res, 200, decisions, origin);
      }
      if (req.method === "GET" && url.pathname === "/api/movie-easter-egg") {
        return sendJson(
          res,
          200,
          movieEasterEgg ? movieEasterEgg.payload(nowProvider()) : { fetchedAt: null, source: null, ticket: null },
          origin,
        );
      }
      if (req.method === "POST" && url.pathname === "/api/important-dates/preview") {
        const body = await readBody(req);
        return sendJson(res, 200, importantDateStore.preview(String(body?.note || "")), origin);
      }
      if (req.method === "GET" && url.pathname === "/api/important-dates") {
        return sendJson(res, 200, importantDateStore.payload(await configManager.listTargets(), nowProvider()), origin);
      }
      if (req.method === "POST" && url.pathname === "/api/important-dates/acknowledge") {
        const body = await readBody(req);
        const result = await importantDateStore.acknowledge(body?.id);
        await audit("important-date-acknowledged", { id: result.id });
        return sendJson(res, 200, result, origin);
      }
      // ---- 游戏官号情报：阅读 / 手动刷新 / 源管理（本服务只绑 127.0.0.1，天然本机特权） ----
      if (url.pathname.startsWith("/api/game-news") && !gameNews) {
        return sendJson(res, 503, { error: "游戏情报采集未启用" }, origin);
      }
      if (req.method === "GET" && url.pathname === "/api/game-news") {
        return sendJson(res, 200, gameNewsPayload(), origin);
      }
      if (req.method === "POST" && url.pathname === "/api/game-news/refresh") {
        await gameNews.refresh();
        await audit("game-news-refreshed", { items: gameNews.cache.items.length });
        return sendJson(res, 200, gameNewsPayload(), origin);
      }
      if (url.pathname === "/api/game-news/sources") {
        if (req.method === "GET") {
          return sendJson(res, 200, { sources: await gameNews.listSources() }, origin);
        }
        if (req.method === "POST") {
          const body = await readBody(req);
          const sources = await gameNews.saveSources(body?.sources);
          await audit("game-news-sources-updated", { count: sources.length });
          // 源变更后立刻重拉一轮，前台不等下个周期
          void gameNews.refresh().catch(() => {});
          return sendJson(res, 200, { sources }, origin);
        }
      }
      if (req.method === "GET" && url.pathname === "/api/annual-reports") {
        return sendJson(res, 200, await annualReportStore.list(nowProvider()), origin);
      }
      const annualReportMatch = /^\/api\/annual-reports\/([0-9]{4})$/.exec(url.pathname);
      if (req.method === "GET" && annualReportMatch) {
        const report = await annualReportStore.get(Number(annualReportMatch[1]), nowProvider());
        return report
          ? sendJson(res, 200, report, origin)
          : sendJson(res, 404, { error: "该年份还没有年度报告" }, origin);
      }
      const annualAcknowledgeMatch = /^\/api\/annual-reports\/([0-9]{4})\/acknowledge$/.exec(url.pathname);
      if (req.method === "POST" && annualAcknowledgeMatch) {
        const report = await annualReportStore.acknowledge(Number(annualAcknowledgeMatch[1]));
        return report
          ? sendJson(res, 200, { ok: true, year: report.year, acknowledgedAt: report.acknowledgedAt }, origin)
          : sendJson(res, 404, { error: "该年份还没有可确认的年度报告" }, origin);
      }
      if (req.method === "POST" && url.pathname === "/api/activity/import") {
        return sendJson(res, 200, await activityStore.importLegacy(await readBody(req)), origin);
      }
      if (req.method === "GET" && url.pathname === "/api/bili-video") {
        const input = String(url.searchParams.get("q") || "");
        const bvMatch = input.match(/BV[0-9A-Za-z]{8,12}/);
        if (!bvMatch) return sendJson(res, 400, { ok: false, error: "链接里没有找到 BV 号" }, origin);
        const preview = await fetchBiliVideoPreview(bvMatch[0]);
        return sendJson(res, preview.ok ? 200 : 502, preview, origin);
      }
      if (req.method === "GET" && url.pathname === "/api/bili-season") {
        const input = String(url.searchParams.get("q") || "");
        const bvMatch = input.match(/BV[0-9A-Za-z]{8,12}/);
        if (!bvMatch) return sendJson(res, 400, { ok: false, error: "链接里没有找到 BV 号" }, origin);
        const preview = await fetchBiliSeasonPreview(bvMatch[0]);
        return sendJson(res, preview.ok ? 200 : 502, preview, origin);
      }
      if (req.method === "POST" && url.pathname === "/api/activity/manual-batch") {
        const body = await readBody(req);
        const rows = Array.isArray(body?.sessions) ? body.sessions.slice(0, 200) : [];
        let added = 0;
        const skippedRows = [];
        for (const row of rows) {
          const result = await activityStore.addManual({
            sourceId: String(body?.sourceId || "bili_live"),
            startedAt: row?.startedAt,
            endedAt: row?.endedAt,
          });
          if (result.ok) added += 1;
          else skippedRows.push({ startedAt: row?.startedAt, error: result.error });
        }
        await audit("activity-manual-batch", { added, skipped: skippedRows.length });
        return sendJson(res, 200, { ok: true, added, skipped: skippedRows.length, skippedRows }, origin);
      }
      if (req.method === "GET" && url.pathname === "/api/activity/history") {
        const range = activityWindow(nowProvider());
        return sendJson(res, 200, { ...range, sessions: activityStore.list(range) }, origin);
      }
      if (req.method === "GET" && url.pathname === "/api/activity/sessions") {
        const limit = Math.min(100, Math.max(1, Number(url.searchParams.get("limit")) || 20));
        return sendJson(res, 200, { sessions: activityStore.list().slice(0, limit) }, origin);
      }
      if (req.method === "POST" && url.pathname === "/api/activity/manual") {
        const result = await activityStore.addManual(await readBody(req) || {});
        await audit("activity-manual-add", result);
        return sendJson(res, result.ok ? 200 : 400, result, origin);
      }
      if (req.method === "POST" && url.pathname === "/api/activity/delete") {
        const body = await readBody(req);
        const result = await activityStore.removeSession(String(body?.id || ""));
        await audit("activity-manual-delete", { id: String(body?.id || ""), ...result });
        return sendJson(res, result.ok ? 200 : 404, result, origin);
      }
      if (req.method === "GET" && url.pathname === "/api/events") {
        const removeClient = () => {
          if (sseClients.delete(res)) scheduleFastPoll();
        };
        res.once("close", removeClient);
        res.once("error", () => {
          removeClient();
          res.destroy();
        });
        const headers = responseHeaders(origin);
        headers["Content-Type"] = "text/event-stream; charset=utf-8";
        headers.Connection = "keep-alive";
        res.writeHead(200, headers);
        res.write("retry: 2000\n\n");
        if (cachedState) {
          res.write(
            "event: state\ndata: " + JSON.stringify(cachedState) + "\n\n",
          );
        }
        const control = await readControlState();
        if (res.destroyed || res.writableEnded) return;
        res.write("event: control\ndata: " + JSON.stringify(control) + "\n\n");
        res.write("event: notification-snapshot\ndata: " + JSON.stringify(timelineStore.unread()) + "\n\n");
        const firstVisibleClient = sseClients.size === 0;
        sseClients.add(res);
        scheduleFastPoll();
        if (firstVisibleClient) void pollTruth();
        return;
      }
      if (req.method === "GET" && url.pathname === "/api/config") {
        return sendJson(
          res,
          200,
          { services: await configManager.listTargets() },
          origin,
        );
      }
      if (req.method === "POST" && url.pathname === "/api/config/preview") {
        const preview = await configManager.previewChange(await readBody(req));
        return sendJson(res, 200, preview, origin);
      }
      if (req.method === "POST" && url.pathname === "/api/config/apply") {
        const body = await readBody(req);
        const applied = await configManager.applyPreview(
          String(body.token || ""),
        );
        await audit("config-applied", applied);
        await pollFast();
        return sendJson(res, 200, applied, origin);
      }
      if (req.method === "GET" && url.pathname === "/api/backups") {
        return sendJson(
          res,
          200,
          { backups: await configManager.listBackups() },
          origin,
        );
      }
      if (req.method === "POST" && url.pathname === "/api/backups/preview") {
        const preview = await configManager.previewRestore(await readBody(req));
        return sendJson(res, 200, preview, origin);
      }
      if (req.method === "POST" && url.pathname === "/api/actions/preview") {
        return sendJson(
          res,
          200,
          previewAction(await readBody(req)),
          origin,
        );
      }
      if (req.method === "POST" && url.pathname === "/api/actions/apply") {
        const body = await readBody(req);
        return sendJson(
          res,
          200,
          await applyAction(String(body.token || "")),
          origin,
        );
      }
      if (req.method === "GET" && url.pathname === "/api/diagnostics") {
        return sendJson(
          res,
          200,
          diagnosticsCache || (await refreshDiagnostics()),
          origin,
        );
      }
      if (
        req.method === "POST" &&
        url.pathname === "/api/diagnostics/refresh"
      ) {
        return sendJson(res, 200, await refreshDiagnostics(), origin);
      }
      return sendJson(res, 404, { error: "接口不存在" }, origin);
    } catch (error) {
      await audit("request-error", {
        method: req.method,
        url: req.url,
        message: error.message,
      });
      if (res.destroyed || res.writableEnded) return;
      if (res.headersSent) return res.destroy();
      const expected = error instanceof RequestError;
      return sendJson(res, expected ? error.status : 500, {
        error: expected ? error.message : "本机 API 处理失败，请查看 Dashboard 日志",
      }, origin);
    }
  }

  const server = http.createServer(handler);

  // 情报时间的人话格式：今天/昨天带时刻，更早用月日加时刻
  function formatNewsTime(publishedTs) {
    const date = new Date(publishedTs * 1000);
    const clock = date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false });
    const today = new Date();
    const dayKey = (value) => value.toLocaleDateString("zh-CN");
    if (dayKey(date) === dayKey(today)) return `今天 ${clock}`;
    const yesterday = new Date(today.getTime() - 86400000);
    if (dayKey(date) === dayKey(yesterday)) return `昨天 ${clock}`;
    return `${date.getMonth() + 1}月${date.getDate()}日 ${clock}`;
  }

  function gameNewsPayload() {
    return {
      refreshStatus: gameNews.refreshStatus,
      fetchedAt: gameNews.cache.fetchedAt,
      items: gameNews.cache.items.map((item) => ({ ...item, publishedAt: formatNewsTime(item.publishedTs) })),
    };
  }

  async function start() {
    // Reserve the port before touching the live stores, polling or running a pending action.
    await new Promise((resolve, reject) => {
      const onError = error => { server.removeListener("listening", onListen); reject(error); };
      const onListen = () => { server.removeListener("error", onError); resolve(); };
      server.once("error", onError);
      server.once("listening", onListen);
      server.listen(config.api.port, config.api.host);
    });
    try {
      await mkdir(backupDirectory, { recursive: true });
      await Promise.all([
        timelineStore.init(),
        activityStore.init(),
        annualReportStore.init(),
        gameNews ? gameNews.init() : Promise.resolve(),
        movieEasterEgg ? movieEasterEgg.init() : Promise.resolve(),
        importantDateStore.init(),
      ]);
      await Promise.all([pollFast(), refreshDiagnostics()]);
    } catch (error) {
      await new Promise(resolve => server.close(resolve));
      activityStore.close();
      throw error;
    }
    void pollTruth();
    timersStarted = true;
    scheduleFastPoll();
    truthTimer = setInterval(() => { void pollTruthWhileObserved(); }, config.api.truthVerifyMs);
    gameNews?.start();
    movieEasterEgg?.start();
    const address = server.address();
    const listeningPort =
      address && typeof address === "object" ? address.port : config.api.port;
    return "http://" + config.api.host + ":" + listeningPort;
  }

  async function stop() {
    timersStarted = false;
    if (fastTimer) clearTimeout(fastTimer);
    if (truthTimer) clearInterval(truthTimer);
    gameNews?.stop();
    movieEasterEgg?.stop();
    for (const client of sseClients) client.end();
    await new Promise((resolve) => server.close(resolve));
    while (fastInFlight) await new Promise(resolve => setTimeout(resolve, 10));
    await Promise.allSettled([...activeServiceActions.values()].map(entry => entry.operation));
    activityStore.close();
  }

  return {
    server,
    start,
    stop,
    pollFast,
    pollTruth,
    refreshDiagnostics,
    configManager,
    activityStore,
    annualReportStore,
    movieEasterEgg,
    importantDateStore,
  };
}

if (
  process.argv[1] &&
  path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)
) {
  // launcher 用 Hidden 启动，stdout 直接丢弃——复用 hub 的 createLogger 落盘，
  // 出事时 var/monitor-server.log 里有迹可查（自带 10MB 滚动）。
  const logger = createLogger(path.join(varRoot, "monitor-server.log"));
  process.on("uncaughtException", (error) => {
    logger.error("uncaught exception:", error);
    // 给异步 appendFile 留一拍落盘时间再退出，避免崩溃现场丢日志。
    setTimeout(() => process.exit(1), 300);
  });
  process.on("unhandledRejection", (reason) => {
    logger.error("unhandled rejection:", reason instanceof Error ? reason : String(reason));
    setTimeout(() => process.exit(1), 300);
  });
  const runtime = createMonitorRuntime({ logger });
  runtime
    .start()
    .then((url) => logger.log("LocalMonitorCenter API ready at " + url))
    .catch((error) => {
      logger.error("startup failed:", error);
      process.exitCode = 1;
    });
  const shutdown = async () => {
    logger.log("shutting down (signal)");
    await runtime.stop();
    process.exit(0);
  };
  process.on("SIGINT", shutdown);
  process.on("SIGTERM", shutdown);
}
