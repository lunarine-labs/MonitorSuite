import { createHmac } from "node:crypto";
import { lookup } from "node:dns/promises";
import { isIP } from "node:net";

// ---- SSRF guard ----
// Users supply arbitrary ntfy/webhook URLs that THIS server will POST to, so we
// must refuse anything pointing at loopback, link-local, private or reserved
// ranges (e.g. cloud metadata at 169.254.169.254). Literal IPs are checked at
// config time; hostnames are additionally resolved and re-checked right before
// each request. (This mitigates but cannot fully close DNS-rebind TOCTOU.)
function v4Private(ip) {
  const p = ip.split(".").map(Number);
  if (p.length !== 4 || p.some((n) => Number.isNaN(n) || n < 0 || n > 255)) return true;
  const [a, b] = p;
  if (a === 0 || a === 10 || a === 127) return true;
  if (a === 169 && b === 254) return true;
  if (a === 172 && b >= 16 && b <= 31) return true;
  if (a === 192 && b === 168) return true;
  if (a === 192 && b === 0) return true;
  if (a === 100 && b >= 64 && b <= 127) return true;
  if (a === 198 && (b === 18 || b === 19)) return true;
  if (a >= 224) return true; // multicast + reserved
  return false;
}

function v6Private(ip) {
  const s = ip.toLowerCase();
  if (s === "::1" || s === "::") return true;
  const mapped = s.match(/::ffff:(\d+\.\d+\.\d+\.\d+)$/);
  if (mapped) return v4Private(mapped[1]);
  if (/^fe[89ab]/.test(s)) return true; // fe80::/10 link-local
  if (/^f[cd]/.test(s)) return true; // fc00::/7 unique-local
  if (s.startsWith("ff")) return true; // multicast
  return false;
}

function ipIsPrivate(ip) {
  const kind = isIP(ip);
  if (kind === 4) return v4Private(ip);
  if (kind === 6) return v6Private(ip);
  return true; // not a parseable IP where one is expected -> unsafe
}

export function assertSafeUrl(urlStr) {
  const url = new URL(urlStr);
  const host = url.hostname.replace(/^\[|\]$/g, "");
  if (/^(localhost|.*\.local|.*\.internal|.*\.localhost)$/i.test(host)) {
    throw new Error("目标地址不允许指向内网或本地");
  }
  if (isIP(host) && ipIsPrivate(host)) {
    throw new Error("目标地址不允许指向内网或本地");
  }
  return url;
}

async function guardResolve(urlStr, signal) {
  const url = assertSafeUrl(urlStr);
  const host = url.hostname.replace(/^\[|\]$/g, "");
  if (!isIP(host)) {
    const results = await lookup(host, { all: true, signal });
    for (const record of results) {
      if (ipIsPrivate(record.address)) throw new Error("目标地址解析到内网，已拒绝");
    }
  }
}

// guardResolve only vets the first hop. Node's fetch defaults to
// redirect:"follow", and redirect targets are never re-checked, so a public host
// answering 302 -> http://169.254.169.254/ would walk straight past the guard
// above. Every outbound call opts into manual redirects and fails on any 3xx.
const REDIRECT_REFUSED = { ok: false, detail: "目标地址发生跳转，已拒绝" };

function isRedirect(response) {
  return response.status >= 300 && response.status < 400;
}

export const CHANNEL_TYPES = ["ntfy", "webhook", "feishu", "twilio"];

// Validate + normalize a channel config coming from the browser. Throws on any
// malformed input so we never persist an unusable channel. Returns the clean
// object that will be JSON-stringified and encrypted at rest.
export function validateChannelConfig(type, raw) {
  const config = raw && typeof raw === "object" ? raw : {};
  if (type === "ntfy") {
    const topic = String(config.topic || "").trim();
    if (!/^[a-zA-Z0-9_-]{4,64}$/.test(topic)) {
      throw new Error("ntfy 话题只能是 4-64 位字母、数字、下划线或连字符");
    }
    const server = normalizeHttpUrl(config.server || "https://ntfy.sh", "ntfy 服务器", true);
    return { topic, server };
  }
  if (type === "webhook") {
    return { url: normalizeHttpUrl(config.url, "Webhook 地址", true) };
  }
  if (type === "feishu") {
    const webhook = normalizeHttpUrl(config.webhook, "飞书 Webhook");
    if (!/^https:\/\/open\.(feishu\.cn|larksuite\.com)\//.test(webhook)) {
      throw new Error("飞书 Webhook 地址不正确");
    }
    const secret = String(config.secret || "").trim();
    return secret ? { webhook, secret } : { webhook };
  }
  if (type === "twilio") {
    const accountSid = String(config.accountSid || "").trim();
    const authToken = String(config.authToken || "").trim();
    const from = String(config.from || "").trim();
    const to = String(config.to || "").trim();
    if (!/^AC[0-9a-zA-Z]{10,64}$/.test(accountSid)) throw new Error("Twilio Account SID 不正确");
    if (authToken.length < 10) throw new Error("Twilio Auth Token 不正确");
    if (!/^\+\d{6,15}$/.test(from)) throw new Error("Twilio 发送号码需为 E.164 格式，如 +1xxxxxxxxxx");
    if (!/^\+\d{6,15}$/.test(to)) throw new Error("接收号码需为 E.164 格式，如 +86xxxxxxxxxxx");
    return { accountSid, authToken, from, to };
  }
  throw new Error("不支持的通知渠道类型");
}

function normalizeHttpUrl(value, label, guard = false) {
  let url;
  try {
    url = new URL(String(value || ""));
  } catch {
    throw new Error(`${label}不是有效的 URL`);
  }
  if (!["http:", "https:"].includes(url.protocol)) {
    throw new Error(`${label}只允许 http/https`);
  }
  if (guard) assertSafeUrl(url.href);
  return url.href;
}

// message: { title, body, url }
export async function sendToChannel(type, config, message) {
  const timeout = AbortSignal.timeout(10000);
  if (type === "ntfy") return sendNtfy(config, message, timeout);
  if (type === "webhook") return sendWebhook(config, message, timeout);
  if (type === "feishu") return sendFeishu(config, message, timeout);
  if (type === "twilio") return sendTwilio(config, message, timeout);
  return { ok: false, detail: "未知渠道类型" };
}

async function sendNtfy(config, message, signal) {
  const base = String(config.server || "https://ntfy.sh").replace(/\/+$/, "");
  const target = `${base}/${config.topic}`;
  await guardResolve(target, signal);
  const response = await fetch(target, {
    method: "POST",
    headers: {
      Title: encodeHeader(message.title),
      Priority: "high",
      ...(message.url ? { Click: message.url } : {}),
    },
    body: String(message.body || ""),
    signal,
    redirect: "manual",
  });
  if (isRedirect(response)) return REDIRECT_REFUSED;
  return { ok: response.ok, detail: `HTTP ${response.status}` };
}

async function sendWebhook(config, message, signal) {
  await guardResolve(config.url, signal);
  const response = await fetch(config.url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title: message.title, body: message.body, url: message.url || "" }),
    signal,
    redirect: "manual",
  });
  if (isRedirect(response)) return REDIRECT_REFUSED;
  return { ok: response.ok, detail: `HTTP ${response.status}` };
}

async function sendFeishu(config, message, signal) {
  const payload = { msg_type: "text", content: { text: `${message.title}\n${message.body}${message.url ? `\n${message.url}` : ""}` } };
  if (config.secret) {
    const timestamp = Math.floor(Date.now() / 1000);
    const sign = createHmac("sha256", `${timestamp}\n${config.secret}`).update("").digest("base64");
    payload.timestamp = String(timestamp);
    payload.sign = sign;
  }
  const response = await fetch(config.webhook, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal,
    redirect: "manual",
  });
  if (isRedirect(response)) return REDIRECT_REFUSED;
  const data = await response.json().catch(() => ({}));
  const ok = response.ok && ((data?.code ?? data?.StatusCode) === 0);
  return { ok, detail: data?.msg || data?.StatusMessage || `HTTP ${response.status}` };
}

async function sendTwilio(config, message, signal) {
  const body = new URLSearchParams({
    From: config.from,
    To: config.to,
    Body: `${message.title} ${message.body}`.slice(0, 480),
  });
  const auth = Buffer.from(`${config.accountSid}:${config.authToken}`).toString("base64");
  const response = await fetch(
    `https://api.twilio.com/2010-04-01/Accounts/${config.accountSid}/Messages.json`,
    {
      method: "POST",
      headers: { Authorization: `Basic ${auth}`, "Content-Type": "application/x-www-form-urlencoded" },
      body,
      signal,
      redirect: "manual",
    },
  );
  if (isRedirect(response)) return REDIRECT_REFUSED;
  const data = await response.json().catch(() => ({}));
  return { ok: response.ok, detail: data.message || `HTTP ${response.status}` };
}

// HTTP header values must be latin1-safe; ntfy reads a UTF-8 title only when
// RFC 2047 encoded, so fall back to encoding non-ASCII titles.
function encodeHeader(value) {
  const text = String(value || "");
  if (/^[\x00-\x7F]*$/.test(text)) return text;
  return `=?UTF-8?B?${Buffer.from(text, "utf8").toString("base64")}?=`;
}
