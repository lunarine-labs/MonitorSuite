import { RequestError } from "../http-request.mjs";
import { createHmac } from "node:crypto";
import { lookup } from "node:dns/promises";
import { BlockList, isIP } from "node:net";
import { request as httpRequest } from "node:http";
import { request as httpsRequest } from "node:https";

// Compare binary addresses through Node's native CIDR matcher.
// Keep the families separate because Node matches IPv4 against mapped IPv6 ranges.
const blockedV4 = new BlockList();
for (const [address, bits] of [
  ["0.0.0.0", 8], ["10.0.0.0", 8], ["100.64.0.0", 10], ["127.0.0.0", 8],
  ["169.254.0.0", 16], ["172.16.0.0", 12], ["192.0.0.0", 24], ["192.0.2.0", 24],
  ["192.88.99.0", 24], ["192.168.0.0", 16], ["198.18.0.0", 15],
  ["198.51.100.0", 24], ["203.0.113.0", 24], ["224.0.0.0", 3],
]) blockedV4.addSubnet(address, bits, "ipv4");

const globalV6 = new BlockList();
globalV6.addSubnet("2000::", 3, "ipv6");
const blockedV6 = new BlockList();
for (const [address, bits] of [
  ["::", 96], ["::ffff:0:0", 96], ["64:ff9b::", 96], ["64:ff9b:1::", 48],
  ["2001::", 23], ["2001:db8::", 32], ["2002::", 16], ["3fff::", 20],
]) blockedV6.addSubnet(address, bits, "ipv6");

function unsafeAddress(address) {
  const family = isIP(address);
  if (family === 4) return blockedV4.check(address, "ipv4");
  if (family === 6) return !globalV6.check(address, "ipv6") || blockedV6.check(address, "ipv6");
  return true;
}

export function assertSafeUrl(urlStr) {
  const url = new URL(urlStr);
  if (!["https:", "http:"].includes(url.protocol) || url.username || url.password) {
    throw new RequestError("目标地址只允许无内嵌凭据的 HTTP 或 HTTPS");
  }
  const host = url.hostname.replace(/^\[|\]$/g, "").replace(/\.$/, "");
  if (/^(localhost|.*\.local|.*\.internal|.*\.localhost)$/i.test(host)) {
    throw new RequestError("目标地址不允许指向内网或本地");
  }
  if (isIP(host) && unsafeAddress(host)) {
    throw new RequestError("目标地址不允许指向内网或本地");
  }
  return url;
}

// Resolve once and only connect to a vetted address. Keep the URL hostname
// for HTTP Host and TLS certificate verification. Redirects are not followed.
async function guardedPost(target, headers, body, signal) {
  const url = assertSafeUrl(target);
  const host = url.hostname.replace(/^\[|\]$/g, "");
  const literal = isIP(host);
  const addresses = literal ? [{ address: host, family: literal }] : await lookup(host, { all: true });
  if (!addresses.length || addresses.some(({ address }) => unsafeAddress(address))) {
    throw new RequestError("目标地址解析到内网或保留地址，已拒绝");
  }
  const pinned = addresses[0];
  const request = url.protocol === "https:" ? httpsRequest : httpRequest;
  return new Promise((resolve, reject) => {
    const outgoing = request(url, {
      method: "POST",
      headers: { ...headers, "Content-Length": Buffer.byteLength(body) },
      signal,
      agent: false,
      lookup: (_host, options, callback) => {
        if (options.all) callback(null, [pinned]);
        else callback(null, pinned.address, pinned.family);
      },
    }, (response) => {
      const status = response.statusCode;
      response.on("error", reject);
      response.resume();
      resolve({ status, ok: status >= 200 && status < 300 });
    });
    outgoing.once("error", reject);
    outgoing.end(body);
  });
}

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
      throw new RequestError("ntfy 话题只能是 4-64 位字母、数字、下划线或连字符");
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
      throw new RequestError("飞书 Webhook 地址不正确");
    }
    const secret = String(config.secret || "").trim();
    return secret ? { webhook, secret } : { webhook };
  }
  if (type === "twilio") {
    const accountSid = String(config.accountSid || "").trim();
    const authToken = String(config.authToken || "").trim();
    const from = String(config.from || "").trim();
    const to = String(config.to || "").trim();
    if (!/^AC[0-9a-zA-Z]{10,64}$/.test(accountSid)) throw new RequestError("Twilio Account SID 不正确");
    if (authToken.length < 10) throw new RequestError("Twilio Auth Token 不正确");
    if (!/^\+\d{6,15}$/.test(from)) throw new RequestError("Twilio 发送号码需为 E.164 格式，如 +1xxxxxxxxxx");
    if (!/^\+\d{6,15}$/.test(to)) throw new RequestError("接收号码需为 E.164 格式，如 +86xxxxxxxxxxx");
    return { accountSid, authToken, from, to };
  }
  throw new RequestError("不支持的通知渠道类型");
}

function normalizeHttpUrl(value, label, guard = false) {
  let url;
  try {
    url = new URL(String(value || ""));
  } catch {
    throw new RequestError(`${label}不是有效的 URL`);
  }
  if (!["http:", "https:"].includes(url.protocol)) {
    throw new RequestError(`${label}只允许 http/https`);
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
  const response = await guardedPost(target, {
    Title: encodeHeader(message.title),
    Priority: "high",
    "Content-Type": "text/plain; charset=UTF-8",
    ...(message.url ? { Click: message.url } : {}),
  }, String(message.body || ""), signal);
  if (isRedirect(response)) return REDIRECT_REFUSED;
  return { ok: response.ok, detail: `HTTP ${response.status}` };
}

async function sendWebhook(config, message, signal) {
  const response = await guardedPost(config.url, { "Content-Type": "application/json" },
    JSON.stringify({ title: message.title, body: message.body, url: message.url || "" }), signal);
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
