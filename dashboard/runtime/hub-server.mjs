import { RequestError, readRequestBody } from "./http-request.mjs";
import { localAssetPath } from "./local-assets.mjs";
import http from "node:http";
import { timingSafeEqual } from "node:crypto";
import { createReadStream } from "node:fs";
import { mkdir, readdir, stat, unlink } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { HubStore } from "./hub/db.mjs";
import { encryptField, decryptField, hashPassword, verifyPassword } from "./hub/crypto.mjs";
import {
  clearCookie,
  login,
  logout,
  normalizeEmail,
  parseCookie,
  register,
  sessionCookie,
  SESSION_COOKIE,
  userFromRequest,
} from "./hub/auth.mjs";
import { CHANNEL_TYPES, validateChannelConfig, sendToChannel } from "./hub/dispatch.mjs";
import { MultiTenantPoller } from "./hub/poller.mjs";
import { verifyTurnstile } from "./hub/turnstile.mjs";
import { generateTotpSecret, otpauthUri, verifyTotp } from "./hub/totp.mjs";
import { createLogger } from "./hub/logger.mjs";

const runtimeDir = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.dirname(runtimeDir);
const DEFAULT_DB = path.join(projectRoot, "var", "hub", "hub.db");
const DEFAULT_LOG = path.join(projectRoot, "var", "hub", "hub.log");
const BODY_LIMIT = 256 * 1024;
const SESSION_CLEANUP_MS = 60 * 60 * 1000;
// These live outside public/ on purpose: anything in public/ is copied into
// dist/client at build time and served by the static layer with no permission
// check, which would let anyone bypass the 403 gate below by requesting the
// bare filename. private-assets/ never enters the build output.
const FEATURE_ASSETS = {
  "/api/me/assets/background-music.flac": {
    file: localAssetPath(projectRoot, "background-music.flac"),
    type: "audio/flac",
    permission: "musicEnabled",
  },
  "/api/me/assets/robin-pet-celestial.png": {
    file: localAssetPath(projectRoot, "robin-pet-celestial.png"),
    type: "image/png",
    permission: "petEnabled",
  },
  "/api/me/assets/robin-pet-avatar.png": {
    file: localAssetPath(projectRoot, "robin-pet-avatar.png"),
    type: "image/png",
    permission: "petEnabled",
  },
  "/api/me/assets/robin-pet-stretch.png": {
    file: localAssetPath(projectRoot, "robin-pet-stretch.png"),
    type: "image/png",
    permission: "petEnabled",
  },
  "/api/me/assets/robin-pet-scan.png": {
    file: localAssetPath(projectRoot, "robin-pet-scan.png"),
    type: "image/png",
    permission: "petEnabled",
  },
  "/api/me/assets/robin-pet-live.png": {
    file: localAssetPath(projectRoot, "robin-pet-live.png"),
    type: "image/png",
    permission: "petEnabled",
  },
  "/api/me/assets/robin-pet-sleep.png": {
    file: localAssetPath(projectRoot, "robin-pet-sleep.png"),
    type: "image/png",
    permission: "petEnabled",
  },
  "/api/me/assets/robin-pet-night.png": {
    file: localAssetPath(projectRoot, "robin-pet-night.png"),
    type: "image/png",
    permission: "petEnabled",
  },
};

function envOrigins() {
  const raw = String(process.env.HUB_ALLOWED_ORIGIN || "").trim();
  if (!raw) return ["http://127.0.0.1:13000", "http://localhost:13000"];
  return raw.split(",").map((item) => item.trim()).filter(Boolean);
}

function envAdminEmails() {
  return String(process.env.HUB_ADMIN_EMAIL || "")
    .split(",")
    .map((item) => normalizeEmail(item))
    .filter(Boolean);
}

// A tiny fixed-window rate limiter for auth endpoints (per IP).
class RateLimiter {
  constructor(max, windowMs) {
    this.max = max;
    this.windowMs = windowMs;
    this.hits = new Map();
  }

  allow(key) {
    const now = Date.now();
    const entry = this.hits.get(key);
    if (!entry || now > entry.reset) {
      this.hits.set(key, { count: 1, reset: now + this.windowMs });
      return true;
    }
    if (entry.count >= this.max) return false;
    entry.count += 1;
    return true;
  }

  // Expired entries are only overwritten on re-visit, never removed — on a
  // public port every scanner IP would otherwise stay resident forever.
  prune(now = Date.now()) {
    for (const [key, entry] of this.hits) {
      if (now > entry.reset) this.hits.delete(key);
    }
  }

  // Check without consuming — used for per-account login lockout where only
  // FAILED attempts should count against the quota.
  peek(key) {
    const entry = this.hits.get(key);
    return !entry || Date.now() > entry.reset || entry.count < this.max;
  }
}

export function createHubRuntime({
  store = new HubStore(process.env.HUB_DB || DEFAULT_DB),
  allowedOrigins = envOrigins(),
  secureCookies = process.env.HUB_INSECURE_COOKIES !== "1",
  poller,
  startPoller = process.env.HUB_ENABLE_POLLER !== "0",
  pollIntervalMs = Number(process.env.HUB_POLL_MS || 60000),
  trustProxy = process.env.HUB_TRUST_PROXY === "1",
  logger = createLogger(process.env.HUB_LOG || DEFAULT_LOG),
  maxTargets = Number(process.env.HUB_MAX_TARGETS || 30),
  maxChannels = Number(process.env.HUB_MAX_CHANNELS || 10),
  adminEmails = envAdminEmails(),
  adminBootstrapToken = String(process.env.HUB_ADMIN_BOOTSTRAP_TOKEN || "").trim(),
  inviteRequired = process.env.HUB_INVITE_REQUIRED !== "0",
  // Honeypot bait: this address is planted on public pages / the fake admin
  // page. No real user owns it — anyone submitting it copied the bait.
  // The bait is public by design, so it ships with a built-in default and
  // works without .env (override via HUB_HONEYPOT_EMAIL if it ever changes).
  honeypotEmail = normalizeEmail(process.env.HUB_HONEYPOT_EMAIL || "admin-bait@example.invalid"),
} = {}) {
  store.init();
  const activePoller = poller || new MultiTenantPoller({ store, intervalMs: pollIntervalMs, logger });
  const authLimiter = new RateLimiter(10, 10 * 60 * 1000);
  const testLimiter = new RateLimiter(5, 5 * 60 * 1000);
  // Per-account lockout: the admin email is printed on the public disclaimer
  // page, so attackers know exactly which account to brute-force. IP limits
  // alone don't help against distributed guessing — count failures per email.
  const loginFailLimiter = new RateLimiter(5, 15 * 60 * 1000);
  const feedbackLimiter = new RateLimiter(3, 60 * 60 * 1000);
  const originSet = new Set(allowedOrigins);
  const adminSet = new Set(adminEmails.map((email) => email.toLowerCase()));
  let cleanupTimer = null;

  // hub.db runs in WAL mode, so most data lives in the -wal file and a plain
  // copy of hub.db is NOT a valid backup. VACUUM INTO writes a checkpointed,
  // consistent snapshot in one statement. Daily, keep the last 7.
  const backupDir = path.join(path.dirname(process.env.HUB_DB || DEFAULT_DB), "backups");
  let lastBackupAt = 0;
  async function maybeBackupDb() {
    if (typeof store.backupTo !== "function") return;
    if (Date.now() - lastBackupAt < 24 * 60 * 60 * 1000) return;
    lastBackupAt = Date.now();
    const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-");
    await mkdir(backupDir, { recursive: true });
    store.backupTo(path.join(backupDir, `hub-${stamp}.db`));
    const names = (await readdir(backupDir)).filter((name) => /^hub-.*\.db$/.test(name)).sort();
    while (names.length > 7) {
      await unlink(path.join(backupDir, names.shift())).catch(() => {});
    }
    logger.log("hub.db backup written:", `hub-${stamp}.db`);
  }

  function corsHeaders(origin) {
    const headers = {
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
    };
    if (origin && originSet.has(origin)) {
      headers["Access-Control-Allow-Origin"] = origin;
      headers["Access-Control-Allow-Credentials"] = "true";
      headers.Vary = "Origin";
    }
    return headers;
  }

  function send(res, status, value, origin, extraHeaders = {}) {
    // Serialize before committing headers so a serialization failure can still
    // use the generic error response. Keep metadata independent of caller headers.
    const json = JSON.stringify(value).replace(/[<>&\u2028\u2029]/g, (char) =>
      "\\u" + char.charCodeAt(0).toString(16).padStart(4, "0"));
    const body = Buffer.from(json, "utf8");
    for (const [key, header] of Object.entries({ ...corsHeaders(origin), ...extraHeaders })) {
      res.setHeader(key, header);
    }
    res.statusCode = status;
    res.setHeader("Content-Type", "application/json; charset=utf-8");
    res.setHeader("Content-Length", body.length);
    res.end(body);
  }

  async function sendFeatureAsset(req, res, asset, origin) {
    const info = await stat(asset.file);
    const range = String(req.headers.range || "");
    const shared = {
      ...corsHeaders(origin),
      "Accept-Ranges": "bytes",
      "Cache-Control": "private, no-store",
      "Content-Type": asset.type,
      Vary: "Cookie, Origin",
    };

    if (range) {
      const match = /^bytes=(\d*)-(\d*)$/.exec(range);
      if (!match) {
        res.writeHead(416, { ...shared, "Content-Range": `bytes */${info.size}` });
        return res.end();
      }
      const start = match[1] ? Number(match[1]) : 0;
      const end = match[2] ? Math.min(Number(match[2]), info.size - 1) : info.size - 1;
      if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) || start < 0 || end < start || start >= info.size) {
        res.writeHead(416, { ...shared, "Content-Range": `bytes */${info.size}` });
        return res.end();
      }
      res.writeHead(206, {
        ...shared,
        "Content-Length": String(end - start + 1),
        "Content-Range": `bytes ${start}-${end}/${info.size}`,
      });
      return createReadStream(asset.file, { start, end }).pipe(res);
    }

    res.writeHead(200, { ...shared, "Content-Length": String(info.size) });
    if (req.method === "HEAD") return res.end();
    return createReadStream(asset.file).pipe(res);
  }

  async function readBody(req) {
    const raw = await readRequestBody(req, BODY_LIMIT);
    if (!raw) return {};
    try {
      const body = JSON.parse(raw.toString("utf8"));
      if (body && typeof body === "object" && !Array.isArray(body)) return body;
    } catch (error) {
      if (!(error instanceof SyntaxError)) throw error;
    }
    throw new RequestError("请提交有效的 JSON 对象");
  }

  function clientIp(req) {
    // Behind a trusted reverse proxy (Cloudflare/Caddy/Nginx) the socket address
    // is the proxy, so per-IP limits are meaningless unless we read the
    // forwarded client IP. Only trust it when HUB_TRUST_PROXY=1.
    if (trustProxy) {
      const forwarded = String(req.headers["x-forwarded-for"] || "").split(",")[0].trim();
      if (forwarded) return forwarded;
    }
    return String(req.socket.remoteAddress || "unknown");
  }

  function requireUser(req) {
    const auth = userFromRequest(store, req.headers.cookie);
    if (!auth) {
      throw new RequestError("请先登录", 401);
    }
    return auth;
  }

  function isAdmin(user) {
    return Boolean(user && adminSet.has(String(user.email || "").toLowerCase()));
  }

  function tokenMatches(supplied, expected) {
    const a = Buffer.from(String(supplied || ""), "utf8");
    const b = Buffer.from(expected, "utf8");
    return a.length === b.length && timingSafeEqual(a, b);
  }

  function requireAdmin(req) {
    const auth = requireUser(req);
    if (!isAdmin(auth.user)) {
      throw new RequestError("无权限", 403);
    }
    return auth;
  }

  function validateTarget(body) {
    const kind = String(body.kind || "");
    if (!["live", "dynamic"].includes(kind)) throw new RequestError("类型只能是 live 或 dynamic");
    const key = String(body.key || "").trim();
    if (!/^\d{1,20}$/.test(key)) throw new RequestError(kind === "live" ? "房间号只能是数字" : "UID 只能是数字");
    const name = String(body.name || "").trim().slice(0, 60);
    return { kind, key, name };
  }

  // 问卷题目校验：三种题型（rating 1-5 评分 / choice 单选 / text 开放文本），
  // 数量、长度全部在服务端限死，不信任前端。
  function validateSurvey(body) {
    const title = String(body.title || "").trim();
    if (title.length < 2 || title.length > 100) throw new RequestError("问卷标题需为 2-100 字");
    const raw = Array.isArray(body.questions) ? body.questions : [];
    if (raw.length < 1 || raw.length > 10) throw new RequestError("题目数量需为 1-10 道");
    const questions = raw.map((item) => {
      const text = String(item?.text || "").trim();
      if (text.length < 2 || text.length > 200) throw new RequestError("每道题题干需为 2-200 字");
      const type = String(item?.type || "");
      if (!["rating", "choice", "text"].includes(type)) throw new RequestError("题型只能是 rating/choice/text");
      if (type !== "choice") return { text, type };
      const options = (Array.isArray(item?.options) ? item.options : [])
        .map((option) => String(option || "").trim())
        .filter(Boolean);
      if (options.length < 2 || options.length > 8) throw new RequestError("单选题需要 2-8 个选项");
      if (options.some((option) => option.length > 50)) throw new RequestError("选项文字最多 50 字");
      return { text, type, options };
    });
    return { title, questions };
  }

  // 校验一份答卷是否和题目对得上
  function validateSurveyAnswers(questions, rawAnswers) {
    const answers = Array.isArray(rawAnswers) ? rawAnswers : [];
    if (answers.length !== questions.length) throw new RequestError("请回答全部题目");
    return questions.map((question, index) => {
      const value = String(answers[index] ?? "").trim();
      if (question.type === "rating") {
        if (!/^[1-5]$/.test(value)) throw new RequestError(`第 ${index + 1} 题请选 1-5 分`);
        return value;
      }
      if (question.type === "choice") {
        if (!question.options.includes(value)) throw new RequestError(`第 ${index + 1} 题请选择一个选项`);
        return value;
      }
      if (!value) throw new RequestError(`第 ${index + 1} 题还没填写`);
      if (value.length > 500) throw new RequestError(`第 ${index + 1} 题最多 500 字`);
      return value;
    });
  }

  // 踩到蜜罐邮箱的一律抽这句——418，我是个茶壶。
  function honeypotTripped(req, res, origin, emailKey) {
    if (!honeypotEmail || emailKey !== honeypotEmail) return false;
    logger.log("honeypot email tripped:", clientIp(req), req.headers["user-agent"] || "");
    send(res, 418, {
      error: "哟，这个邮箱是专门钓你这种人的鱼饵，你还真咬啊？本次访问的 IP 与指纹已记录在案，回去多练几年再来。🎣",
    }, origin);
    return true;
  }

  async function handler(req, res) {
    const origin = req.headers.origin;
    if (req.method === "OPTIONS") {
      const headers = corsHeaders(origin);
      headers["Access-Control-Allow-Headers"] = "Content-Type, Range";
      headers["Access-Control-Allow-Methods"] = "GET,POST,PUT,DELETE,OPTIONS";
      res.writeHead(204, headers);
      return res.end();
    }
    if (origin && !originSet.has(origin)) {
      return send(res, 403, { error: "来源不允许" }, origin);
    }

    try {
      const url = new URL(req.url || "/", "http://127.0.0.1");
      const pathName = url.pathname;

      if (req.method === "GET" && pathName === "/api/health") {
        return send(res, 200, { ok: true, name: "MonitorHub", timestamp: new Date().toISOString() }, origin);
      }
      if (req.method === "GET" && pathName === "/api/public/config") {
        return send(res, 200, { inviteRequired }, origin);
      }

      // ---- auth ----
      if (req.method === "POST" && pathName === "/api/auth/register") {
        if (!authLimiter.allow(clientIp(req))) return send(res, 429, { error: "请求过于频繁，请稍后再试" }, origin);
        const body = await readBody(req);
        if (honeypotTripped(req, res, origin, normalizeEmail(body.email))) return undefined;
        const captcha = await verifyTurnstile(body.turnstileToken, clientIp(req));
        if (!captcha.ok) return send(res, 400, { error: captcha.error }, origin);
        const registeringAdmin = adminSet.has(normalizeEmail(body.email));
        // Admin is decided purely by matching HUB_ADMIN_EMAIL, and admin signups
        // skip the invite gate — so on an empty database whoever registers that
        // address first becomes admin. Setting HUB_ADMIN_BOOTSTRAP_TOKEN closes
        // that window on a freshly deployed server.
        if (registeringAdmin && adminBootstrapToken
          && !tokenMatches(body.adminBootstrapToken, adminBootstrapToken)) {
          return send(res, 403, { error: "管理员注册需要正确的引导令牌" }, origin);
        }
        const { user, token } = await register(store, body.email, body.password, {
          consent: Boolean(body.consent),
          inviteCode: body.inviteCode,
          inviteRequired: inviteRequired && !registeringAdmin,
        });
        logger.log("user registered:", user.id);
        return send(res, 200, { user }, origin, { "Set-Cookie": sessionCookie(token, { secure: secureCookies }) });
      }
      if (req.method === "POST" && pathName === "/api/auth/login") {
        if (!authLimiter.allow(clientIp(req))) return send(res, 429, { error: "请求过于频繁，请稍后再试" }, origin);
        const body = await readBody(req);
        const emailKey = normalizeEmail(body.email);
        if (honeypotTripped(req, res, origin, emailKey)) return undefined;
        // Turnstile guards login too (when configured) — registration-only
        // verification left the login endpoint open to scripted credential
        // stuffing against the publicly known admin email.
        const captcha = await verifyTurnstile(body.turnstileToken, clientIp(req));
        if (!captcha.ok) return send(res, 400, { error: captcha.error }, origin);
        if (!loginFailLimiter.peek(emailKey)) {
          return send(res, 429, { error: "该账号尝试过于频繁，请 15 分钟后再试" }, origin);
        }
        let outcome;
        try {
          outcome = await login(store, body.email, body.password, { totpCode: body.totpCode });
        } catch (error) {
          // "密码对但还缺动态密码"是正常交互，不计入锁定配额。
          if (!error.softFail) loginFailLimiter.allow(emailKey);
          if (error instanceof RequestError && error.totpRequired) {
            return send(res, error.status, { error: error.publicMessage, totpRequired: true }, origin);
          }
          throw error;
        }
        return send(res, 200, { user: outcome.user }, origin, { "Set-Cookie": sessionCookie(outcome.token, { secure: secureCookies }) });
      }
      if (req.method === "POST" && pathName === "/api/auth/logout") {
        const token = parseCookie(req.headers.cookie)[SESSION_COOKIE];
        logout(store, token);
        return send(res, 200, { ok: true }, origin, { "Set-Cookie": clearCookie({ secure: secureCookies }) });
      }
      if (req.method === "GET" && pathName === "/api/me") {
        const { user } = requireUser(req);
        const health = store.cookieHealth(user.id);
        return send(res, 200, {
          user,
          hasCookie: health.hasCookie,
          cookie: health,
          limits: { maxTargets, maxChannels },
          musicEnabled: user.musicEnabled,
          petEnabled: user.petEnabled,
          isAdmin: isAdmin(user),
        }, origin);
      }

      const featureAsset = FEATURE_ASSETS[pathName];
      if ((req.method === "GET" || req.method === "HEAD") && featureAsset) {
        const { user } = requireUser(req);
        if (!user[featureAsset.permission]) {
          throw new RequestError("该功能尚未获得管理员批准", 403);
        }
        return await sendFeatureAsset(req, res, featureAsset, origin);
      }

      // ---- cookie ----
      if (pathName === "/api/me/cookie") {
        const { user } = requireUser(req);
        if (req.method === "PUT") {
          const body = await readBody(req);
          const cookie = String(body.cookie || "").trim();
          if (cookie.length < 10 || cookie.length > 8192) throw new RequestError("Cookie 长度不合法");
          store.putCredential(user.id, "bili_cookie", encryptField(cookie));
          return send(res, 200, { ok: true, hasCookie: true }, origin);
        }
        if (req.method === "DELETE") {
          store.deleteCredential(user.id, "bili_cookie");
          return send(res, 200, { ok: true, hasCookie: false }, origin);
        }
      }

      // ---- targets ----
      if (pathName === "/api/me/targets") {
        const { user } = requireUser(req);
        if (req.method === "GET") {
          return send(res, 200, { targets: store.listTargets(user.id) }, origin);
        }
        if (req.method === "POST") {
          if (store.countTargets(user.id) >= maxTargets) throw new RequestError(`订阅目标已达上限（${maxTargets} 个）`);
          const target = validateTarget(await readBody(req));
          if (target.kind === "dynamic" && !store.getCredential(user.id, "bili_cookie")) {
            throw new RequestError("请先配置B站Cookie，再添加动态目标；未配置时无法检测动态");
          }
          try {
            const row = store.addTarget(user.id, target);
            return send(res, 200, { target: row }, origin);
          } catch (error) {
            if (String(error.message).includes("UNIQUE")) throw new RequestError("该目标已存在");
            throw error;
          }
        }
      }
      const targetMatch = /^\/api\/me\/targets\/([a-f0-9]{1,32})$/.exec(pathName);
      if (req.method === "DELETE" && targetMatch) {
        const { user } = requireUser(req);
        const ok = store.deleteTarget(user.id, targetMatch[1]);
        return send(res, ok ? 200 : 404, ok ? { ok: true } : { error: "未找到该目标" }, origin);
      }

      // ---- channels ----
      if (pathName === "/api/me/channels") {
        const { user } = requireUser(req);
        if (req.method === "GET") {
          return send(res, 200, { channels: store.listChannels(user.id), types: CHANNEL_TYPES }, origin);
        }
        if (req.method === "POST") {
          if (store.countChannels(user.id) >= maxChannels) throw new RequestError(`通知渠道已达上限（${maxChannels} 个）`);
          const body = await readBody(req);
          const type = String(body.type || "");
          if (!CHANNEL_TYPES.includes(type)) throw new RequestError("不支持的通知渠道类型");
          const config = validateChannelConfig(type, body.config);
          const row = store.addChannel(user.id, { type, encConfig: encryptField(JSON.stringify(config)) });
          return send(res, 200, { channel: row }, origin);
        }
      }
      const channelMatch = /^\/api\/me\/channels\/([a-f0-9]{1,32})$/.exec(pathName);
      if (req.method === "DELETE" && channelMatch) {
        const { user } = requireUser(req);
        const ok = store.deleteChannel(user.id, channelMatch[1]);
        return send(res, ok ? 200 : 404, ok ? { ok: true } : { error: "未找到该渠道" }, origin);
      }
      const testMatch = /^\/api\/me\/channels\/([a-f0-9]{1,32})\/test$/.exec(pathName);
      if (req.method === "POST" && testMatch) {
        const { user } = requireUser(req);
        if (!testLimiter.allow(user.id)) return send(res, 429, { error: "测试过于频繁，请稍后再试" }, origin);
        const channel = store.channelById(user.id, testMatch[1]);
        if (!channel) return send(res, 404, { error: "未找到该渠道" }, origin);
        const config = JSON.parse(decryptField(channel.enc_config));
        const outcome = await sendToChannel(channel.type, config, {
          title: "测试通知",
          body: "这是一条来自开播提醒服务的测试消息。",
          url: "",
        });
        store.logDelivery({ userId: user.id, channelId: channel.id, event: "test", ok: outcome.ok, detail: outcome.detail });
        return send(res, outcome.ok ? 200 : 502, { ok: outcome.ok, detail: outcome.detail }, origin);
      }

      // ---- account ----
      // 改密码：验旧密 → 存新哈希 → 踢掉其他设备会话（当前会话保留）。
      if (req.method === "POST" && pathName === "/api/me/password") {
        const { user, token } = requireUser(req);
        if (!authLimiter.allow(clientIp(req))) return send(res, 429, { error: "请求过于频繁，请稍后再试" }, origin);
        const body = await readBody(req);
        const row = store.userById(user.id);
        if (!row || !(await verifyPassword(String(body.currentPassword || ""), row.password_hash))) {
          return send(res, 400, { error: "当前密码不正确" }, origin);
        }
        const nextPassword = String(body.newPassword || "");
        if (nextPassword.length < 8) throw new RequestError("新密码至少 8 位");
        if (nextPassword.length > 200) throw new RequestError("新密码过长");
        if (nextPassword === String(body.currentPassword || "")) throw new RequestError("新密码不能与当前密码相同");
        store.setPasswordHash(user.id, await hashPassword(nextPassword));
        const removed = store.deleteOtherSessions(user.id, token);
        logger.log("password changed for user:", user.id);
        return send(res, 200, { ok: true, otherSessionsRemoved: removed }, origin);
      }
      // 通知投递历史：渠道每次真实发送（含失败）的记录，只保留最近 30 天。
      if (req.method === "GET" && pathName === "/api/me/deliveries") {
        const { user } = requireUser(req);
        const limit = Math.min(200, Math.max(1, Number(url.searchParams.get("limit")) || 50));
        return send(res, 200, { deliveries: store.listDeliveries(user.id, limit), retentionDays: 30 }, origin);
      }
      if (req.method === "DELETE" && pathName === "/api/me/account") {
        const { user } = requireUser(req);
        store.deleteUser(user.id);
        return send(res, 200, { ok: true }, origin, { "Set-Cookie": clearCookie({ secure: secureCookies }) });
      }

      // ---- TOTP two-factor (手机验证器动态密码) ----
      if (req.method === "POST" && pathName === "/api/me/totp/setup") {
        const { user } = requireUser(req);
        if (user.totpEnabled) throw new RequestError("动态密码已启用，如需重置请先关闭");
        const secret = generateTotpSecret();
        store.setTotpSecret(user.id, encryptField(secret));
        // secret 只在这一次响应里以明文返回，落库的是加密块。
        return send(res, 200, { secret, otpauth: otpauthUri(secret, user.email) }, origin);
      }
      if (req.method === "POST" && pathName === "/api/me/totp/enable") {
        const { user } = requireUser(req);
        const body = await readBody(req);
        const row = store.userById(user.id);
        if (!row?.totp_secret) throw new RequestError("请先生成密钥并在验证器中添加");
        if (!verifyTotp(decryptField(row.totp_secret), body.code)) throw new RequestError("动态密码不正确，请确认验证器已扫描最新密钥");
        store.setTotpEnabled(user.id, true);
        logger.log("totp enabled for user:", user.id);
        return send(res, 200, { ok: true, totpEnabled: true }, origin);
      }
      if (req.method === "POST" && pathName === "/api/me/totp/disable") {
        const { user } = requireUser(req);
        const body = await readBody(req);
        const row = store.userById(user.id);
        // 关闭也要验一次动态密码：防止会话被盗后被人默默解除两步验证。
        if (row?.totp_enabled && !verifyTotp(decryptField(row.totp_secret), body.code)) {
          throw new RequestError("动态密码不正确，无法关闭两步验证");
        }
        store.setTotpEnabled(user.id, false);
        logger.log("totp disabled for user:", user.id);
        return send(res, 200, { ok: true, totpEnabled: false }, origin);
      }

      // ---- feedback (公开联系表单，不需要登录) ----
      if (req.method === "POST" && pathName === "/api/feedback") {
        if (!feedbackLimiter.allow(clientIp(req))) return send(res, 429, { error: "留言过于频繁，请稍后再试" }, origin);
        const body = await readBody(req);
        const captcha = await verifyTurnstile(body.turnstileToken, clientIp(req));
        if (!captcha.ok) return send(res, 400, { error: captcha.error }, origin);
        const message = String(body.message || "").trim();
        if (message.length < 5) throw new RequestError("留言内容至少 5 个字");
        if (message.length > 2000) throw new RequestError("留言内容过长（最多 2000 字）");
        const replyTo = String(body.replyTo || "").trim().slice(0, 254);
        store.addFeedback({ replyTo, message, clientIp: clientIp(req) });
        logger.log("feedback received from:", clientIp(req));
        return send(res, 200, { ok: true }, origin);
      }
      if (req.method === "GET" && pathName === "/api/admin/feedback") {
        requireAdmin(req);
        return send(res, 200, { feedback: store.listFeedback(100) }, origin);
      }
      const feedbackMatch = /^\/api\/admin\/feedback\/([a-f0-9]{1,32})$/.exec(pathName);
      if (req.method === "DELETE" && feedbackMatch) {
        requireAdmin(req);
        const ok = store.deleteFeedback(feedbackMatch[1]);
        return send(res, ok ? 200 : 404, ok ? { ok: true } : { error: "未找到该留言" }, origin);
      }

      // ---- admin (only HUB_ADMIN_EMAIL accounts) ----
      if (pathName === "/api/admin/invites") {
        const { user } = requireAdmin(req);
        if (req.method === "GET") {
          return send(res, 200, { invites: store.listInvites(), inviteRequired }, origin);
        }
        if (req.method === "POST") {
          const body = await readBody(req);
          const kind = String(body.kind || "");
          if (!["access", "premium"].includes(kind)) throw new RequestError("邀请码类型不正确");
          const maxUses = Number(body.maxUses || 1);
          const validDays = Number(body.validDays || 30);
          if (!Number.isInteger(maxUses) || maxUses < 1 || maxUses > 10000) throw new RequestError("使用次数需为 1 到 10000");
          if (!Number.isInteger(validDays) || validDays < 1 || validDays > 3650) throw new RequestError("有效天数需为 1 到 3650");
          const expiresAt = new Date(Date.now() + validDays * 86400000).toISOString();
          const invite = store.createInvite({ kind, maxUses, expiresAt, createdBy: user.id });
          return send(res, 200, { invite }, origin);
        }
      }
      const inviteMatch = /^\/api\/admin\/invites\/([a-f0-9]{1,64})$/.exec(pathName);
      if (req.method === "DELETE" && inviteMatch) {
        requireAdmin(req);
        const ok = store.disableInvite(inviteMatch[1]);
        return send(res, ok ? 200 : 404, ok ? { ok: true } : { error: "未找到邀请码" }, origin);
      }
      if (req.method === "GET" && pathName === "/api/admin/users") {
        requireAdmin(req);
        return send(res, 200, { users: store.listUsers() }, origin);
      }
      const musicMatch = /^\/api\/admin\/users\/([a-f0-9]{1,64})\/music$/.exec(pathName);
      if (req.method === "POST" && musicMatch) {
        requireAdmin(req);
        const body = await readBody(req);
        const ok = store.setMusicEnabled(musicMatch[1], Boolean(body.enabled));
        return send(res, ok ? 200 : 404, ok ? { ok: true } : { error: "未找到该用户" }, origin);
      }
      const petMatch = /^\/api\/admin\/users\/([a-f0-9]{1,64})\/pet$/.exec(pathName);
      if (req.method === "POST" && petMatch) {
        requireAdmin(req);
        const body = await readBody(req);
        const ok = store.setPetEnabled(petMatch[1], Boolean(body.enabled));
        return send(res, ok ? 200 : 404, ok ? { ok: true } : { error: "未找到该用户" }, origin);
      }
      const featuresMatch = /^\/api\/admin\/users\/([a-f0-9]{1,64})\/features$/.exec(pathName);
      if (req.method === "POST" && featuresMatch) {
        requireAdmin(req);
        const body = await readBody(req);
        const ok = store.setFeatureAccess(featuresMatch[1], {
          musicEnabled: Boolean(body.musicEnabled),
          petEnabled: Boolean(body.petEnabled),
        });
        return send(res, ok ? 200 : 404, ok ? { ok: true } : { error: "未找到该用户" }, origin);
      }

      // ---- surveys：用户侧（登录后可见未填写的开放问卷，一人一份） ----
      if (req.method === "GET" && pathName === "/api/me/surveys") {
        const { user } = requireUser(req);
        const surveys = store.listOpenSurveysFor(user.id).map((row) => ({
          id: row.id,
          title: row.title,
          questions: JSON.parse(row.questions_json),
          created_at: row.created_at,
        }));
        return send(res, 200, { surveys }, origin);
      }
      const surveyResponseMatch = /^\/api\/me\/surveys\/([a-f0-9]{1,32})\/response$/.exec(pathName);
      if (req.method === "POST" && surveyResponseMatch) {
        const { user } = requireUser(req);
        const survey = store.surveyById(surveyResponseMatch[1]);
        if (!survey || !survey.open) return send(res, 404, { error: "问卷不存在或已截止" }, origin);
        const body = await readBody(req);
        const answers = validateSurveyAnswers(JSON.parse(survey.questions_json), body.answers);
        try {
          store.addSurveyResponse(survey.id, user.id, JSON.stringify(answers));
        } catch (error) {
          if (String(error.message).includes("UNIQUE")) throw new RequestError("你已经填过这份问卷了，谢谢！");
          throw error;
        }
        logger.log("survey response received:", survey.id, user.id);
        return send(res, 200, { ok: true }, origin);
      }

      // ---- surveys：管理侧（出题/开关/删除/看结果/手动推送） ----
      if (pathName === "/api/admin/surveys") {
        const { user } = requireAdmin(req);
        if (req.method === "GET") {
          const surveys = store.listSurveys().map((row) => ({
            ...row,
            questions: JSON.parse(row.questions_json),
            questions_json: undefined,
          }));
          return send(res, 200, { surveys }, origin);
        }
        if (req.method === "POST") {
          const { title, questions } = validateSurvey(await readBody(req));
          const row = store.createSurvey({ title, questionsJson: JSON.stringify(questions), createdBy: user.id });
          return send(res, 200, { survey: { ...row, questions, questions_json: undefined } }, origin);
        }
      }
      const surveyOpenMatch = /^\/api\/admin\/surveys\/([a-f0-9]{1,32})\/open$/.exec(pathName);
      if (req.method === "POST" && surveyOpenMatch) {
        requireAdmin(req);
        const body = await readBody(req);
        const ok = store.setSurveyOpen(surveyOpenMatch[1], Boolean(body.open));
        return send(res, ok ? 200 : 404, ok ? { ok: true } : { error: "未找到该问卷" }, origin);
      }
      const surveyResultsMatch = /^\/api\/admin\/surveys\/([a-f0-9]{1,32})\/results$/.exec(pathName);
      if (req.method === "GET" && surveyResultsMatch) {
        requireAdmin(req);
        const survey = store.surveyById(surveyResultsMatch[1]);
        if (!survey) return send(res, 404, { error: "未找到该问卷" }, origin);
        const responses = store.listSurveyResponses(survey.id).map((row) => ({
          email: row.email || "(账号已注销)",
          answers: JSON.parse(row.answers_json),
          created_at: row.created_at,
        }));
        return send(res, 200, {
          survey: { id: survey.id, title: survey.title, questions: JSON.parse(survey.questions_json), open: survey.open },
          responses,
        }, origin);
      }
      // 手动推送：给每个“还没填过”的用户，沿其已启用渠道发一条邀请；
      // 发送结果逐条进 deliveries，用户自己也能在投递历史里看到。
      const surveyNotifyMatch = /^\/api\/admin\/surveys\/([a-f0-9]{1,32})\/notify$/.exec(pathName);
      if (req.method === "POST" && surveyNotifyMatch) {
        requireAdmin(req);
        const survey = store.surveyById(surveyNotifyMatch[1]);
        if (!survey || !survey.open) return send(res, 404, { error: "问卷不存在或已截止" }, origin);
        const surveyUrl = (origin && originSet.has(origin) ? origin : allowedOrigins[0] || "") + "/hub";
        const message = {
          title: `邀你填一份小问卷：${survey.title}`,
          body: "花一分钟告诉我们使用感受，登录后在页面里就能看到。",
          url: surveyUrl,
        };
        const answered = new Set(store.listSurveyResponses(survey.id).map((row) => row.email));
        let notified = 0;
        let failed = 0;
        for (const target of store.listUsers()) {
          if (answered.has(target.email)) continue;
          for (const channel of store.enabledChannels(target.id)) {
            let ok = false;
            let detail = "";
            try {
              const config = JSON.parse(decryptField(channel.enc_config));
              const outcome = await sendToChannel(channel.type, config, message);
              ok = outcome.ok;
              detail = outcome.detail;
            } catch (error) {
              detail = error?.message || String(error);
            }
            store.logDelivery({ userId: target.id, channelId: channel.id, event: "survey_invite", ok, detail });
            if (ok) notified += 1;
            else failed += 1;
          }
        }
        logger.log("survey notify:", survey.id, "ok", notified, "failed", failed);
        return send(res, 200, { ok: true, notified, failed }, origin);
      }
      const surveyDeleteMatch = /^\/api\/admin\/surveys\/([a-f0-9]{1,32})$/.exec(pathName);
      if (req.method === "DELETE" && surveyDeleteMatch) {
        requireAdmin(req);
        const ok = store.deleteSurvey(surveyDeleteMatch[1]);
        return send(res, ok ? 200 : 404, ok ? { ok: true } : { error: "未找到该问卷" }, origin);
      }

      return send(res, 404, { error: "接口不存在" }, origin);
    } catch (error) {
      if (error instanceof RequestError) {
        return send(res, error.status, { error: error.publicMessage }, origin,
          error.status === 413 ? { Connection: "close" } : {});
      }
      logger.error("Hub request failed", error?.name || "Error");
      return send(res, 500, { error: "服务暂时不可用，请稍后重试" }, origin);
    }
  }

  const server = http.createServer(handler);

  async function start() {
    const host = process.env.HUB_HOST || "127.0.0.1";
    const port = Number(process.env.HUB_PORT || 19530);
    await new Promise((resolve, reject) => {
      server.once("error", reject);
      server.listen(port, host, resolve);
    });
    cleanupTimer = setInterval(async () => {
      try {
        const removed = store.deleteExpiredSessions();
        if (removed) logger.debug(`cleaned ${removed} expired sessions`);
        const purged = store.purgeOldDeliveries(30);
        if (purged) logger.debug(`purged ${purged} deliveries older than 30 days`);
        authLimiter.prune();
        testLimiter.prune();
        loginFailLimiter.prune();
        feedbackLimiter.prune();
        await maybeBackupDb();
      } catch (error) {
        logger.error("session cleanup failed:", error);
      }
    }, SESSION_CLEANUP_MS);
    cleanupTimer.unref?.();
    if (startPoller) activePoller.start();
    const listeningPort = server.address().port;
    logger.log(`MonitorHub API listening on ${host}:${listeningPort}`);
    return `http://${host}:${listeningPort}`;
  }

  async function stop() {
    if (cleanupTimer) clearInterval(cleanupTimer);
    cleanupTimer = null;
    await activePoller.stop();
    await new Promise((resolve) => server.close(resolve));
    store.close();
  }

  return { server, start, stop, store, poller: activePoller, logger };
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  if (!process.env.HUB_SECRET) {
    console.error("拒绝启动：必须设置环境变量 HUB_SECRET（≥ 16 位强随机）。");
    process.exit(1);
  }
  const runtime = createHubRuntime();
  const { logger } = runtime;
  runtime
    .start()
    .catch((error) => {
      console.error(error);
      process.exitCode = 1;
    });
  process.on("uncaughtException", (error) => {
    // Log-and-continue left the process alive in a broken state, and the
    // supervisor only restarts on exit — so a crashed hub never came back.
    // Exit and let hub-supervisor relaunch us with backoff.
    logger.error("uncaughtException:", error);
    process.exit(1);
  });
  process.on("unhandledRejection", (error) => logger.error("unhandledRejection:", error));
  const shutdown = async () => {
    await runtime.stop();
    process.exit(0);
  };
  process.on("SIGINT", shutdown);
  process.on("SIGTERM", shutdown);
}
