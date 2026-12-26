import { localAssetPath } from "./local-assets.mjs";
import { access, appendFile, readFile, stat } from "node:fs/promises";
import { createReadStream } from "node:fs";
import http from "node:http";
import path from "node:path";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createLogger } from "./hub/logger.mjs";
import { readRequestBody, RequestError } from "./http-request.mjs";

const runtimeDir = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.dirname(runtimeDir);
const defaultClientRoot = path.join(projectRoot, "dist", "client");
const defaultWorkerPath = path.join(projectRoot, "dist", "server", "index.js");
const BODY_LIMIT = 256 * 1024;

const MIME_TYPES = new Map([
  [".css", "text/css; charset=utf-8"],
  [".html", "text/html; charset=utf-8"],
  [".js", "text/javascript; charset=utf-8"],
  [".jpg", "image/jpeg"],
  [".json", "application/json; charset=utf-8"],
  [".flac", "audio/flac"],
  [".mp3", "audio/mpeg"],
  [".png", "image/png"],
  [".svg", "image/svg+xml"],
  [".ttf", "font/ttf"],
  [".webp", "image/webp"],
  [".woff", "font/woff"],
  [".woff2", "font/woff2"],
]);

function inside(root, candidate) {
  return candidate === root || candidate.startsWith(root + path.sep);
}

// This server binds loopback, but a reverse proxy in front of it would forward
// every route — including `/`, whose panel drives monitor-server (19527: no auth,
// edits configs, restarts scheduled tasks). Off-machine requests may only reach
// the /hub subscription page and the assets it needs.
const PUBLIC_PREFIXES = ["/hub", "/assets/", "/_vinext/", "/_next/static/"];
const PUBLIC_EXACT = new Set(["/favicon.svg", "/brand-avatar.png", "/brand-avatar.webp", "/og.jpg", "/og.png"]);

// Permission-gated assets moved out of public/ so the build never publishes
// them (public/ is copied verbatim into dist/client and served with no auth).
// The local panel still references them by bare path, so serve them here for
// loopback requests only — proxied traffic already gets 302-ed above because
// these paths are not in the public allow-list.
const PRIVATE_ASSETS = new Map([
  ["/background-music.flac", "background-music.flac"],
  ["/robin-pet-celestial.png", "robin-pet-celestial.png"],
  ["/robin-pet-avatar.png", "robin-pet-avatar.png"],
  ["/robin-pet-stretch.png", "robin-pet-stretch.png"],
  ["/robin-pet-scan.png", "robin-pet-scan.png"],
  ["/robin-pet-live.png", "robin-pet-live.png"],
  ["/robin-pet-sleep.png", "robin-pet-sleep.png"],
  ["/robin-pet-night.png", "robin-pet-night.png"],
]);

// ---- 蜜罐：假管理后台 ----
// /admin 是扫描器必探的路径。真后台在 /hub（登录 + 管理员邮箱判定），
// 这里摆一个逗猫用的假登录页：页里埋的邮箱是鱼饵（与 HUB_HONEYPOT_EMAIL
// 一致，拿它去撞真接口会被 hub 直接开喷），提交表单则当场挨骂。
// 鱼饵地址本身就是公开的，所以直接内置默认值，不依赖 .env。
const HONEYPOT_BAIT_EMAIL = String(process.env.HUB_HONEYPOT_EMAIL || "admin-bait@example.invalid").trim();
const FAKE_ADMIN_PAGE = `<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="robots" content="noindex">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>系统管理后台 · 登录</title>
<!-- admin contact: ${HONEYPOT_BAIT_EMAIL} -->
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0b0e14;color:#dbe2ef;font:14px/1.6 system-ui,sans-serif}
form{width:min(320px,90vw);padding:32px 28px;border:1px solid #1e2635;border-radius:12px;background:#101623}
h1{font-size:18px;margin:0 0 4px}p{margin:0 0 20px;color:#7c8798;font-size:12px}
label{display:block;font-size:12px;color:#9aa5b5;margin:12px 0 4px}
input{width:100%;box-sizing:border-box;padding:9px 10px;border:1px solid #273147;border-radius:8px;background:#0b101c;color:#dbe2ef}
button{width:100%;margin-top:20px;padding:10px;border:0;border-radius:8px;background:#3b6df0;color:#fff;font-weight:600;cursor:pointer}</style>
</head><body><form method="post" action="/admin/login">
<h1>管理后台</h1><p>运维专用入口 · 如需帐号请联系 ${HONEYPOT_BAIT_EMAIL}</p>
<label>管理员邮箱</label><input name="email" type="email" autocomplete="off">
<label>密码</label><input name="password" type="password" autocomplete="off">
<button type="submit">登录</button></form></body></html>`;
const FAKE_ADMIN_ROAST = `<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="robots" content="noindex">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>418</title>
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0b0e14;color:#dbe2ef;font:15px/1.8 system-ui,sans-serif;text-align:center}
h1{font-size:56px;margin:0}p{color:#9aa5b5;max-width:32em;padding:0 16px}</style>
</head><body><div><h1>🎣 418</h1>
<p>恭喜，你找到的是一个专门钓扫描器的假后台。<br>
邮箱是饵，表单是饵，连这个页面都是饵——你刚才输的那串密码倒是真的，真白输了。<br>
本次访问的 IP、UA 与时间已记录在案。回去多练几年再来。</p></div></body></html>`;

function fakeAdminResponse(req, res, pathname) {
  if (pathname !== "/admin" && pathname !== "/admin/" && pathname !== "/admin/login") return false;
  const ip = String(req.headers["x-forwarded-for"] || req.socket?.remoteAddress || "");
  // 同时落盘：启动器拉起的进程没有重定向 stdout，console 日志会丢。
  const record = (kind) => {
    const line = `${new Date().toISOString()} ${kind} ip=${ip} ua=${req.headers["user-agent"] || ""}\n`;
    console.log(`[honeypot] ${line.trim()}`);
    appendFile(path.join(projectRoot, "var", "honeypot.log"), line).catch(() => {});
  };
  if (req.method === "POST") {
    // 不读也不存提交的凭据（可能是别处泄露的真密码），只记访问指纹。
    req.resume();
    record("fake-admin-login-attempt");
    res.writeHead(418, { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" });
    res.end(FAKE_ADMIN_ROAST);
    return true;
  }
  record("fake-admin-page-view");
  res.writeHead(200, { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" });
  res.end(req.method === "HEAD" ? undefined : FAKE_ADMIN_PAGE);
  return true;
}

function isProxied(req) {
  const headers = req.headers;
  if (headers["x-forwarded-for"] || headers["x-real-ip"] || headers["x-forwarded-host"]) return true;
  const hostname = String(headers.host || "").replace(/:\d+$/, "").toLowerCase();
  return Boolean(hostname) && !["127.0.0.1", "localhost", "::1", "[::1]"].includes(hostname);
}

function publicAllows(pathname) {
  if (PUBLIC_EXACT.has(pathname)) return true;
  return PUBLIC_PREFIXES.some(
    (prefix) => pathname === prefix || pathname.startsWith(prefix.endsWith("/") ? prefix : `${prefix}/`),
  );
}

function cachePolicy(filePath) {
  // Scope immutable caching to fingerprinted paths inside the client tree.
  const relative = filePath.split(path.sep).join("/");
  return relative.startsWith("assets/") || relative.startsWith("_next/static/")
    ? "public, max-age=31536000, immutable"
    : "no-cache";
}

async function staticResponse(request, clientRoot) {
  if (request.method !== "GET" && request.method !== "HEAD") return null;
  const url = new URL(request.url);
  let relative;
  try {
    relative = decodeURIComponent(url.pathname).replace(/^[/\\]+/, "");
  } catch {
    return new Response("Bad path", { status: 400 });
  }
  if (!relative) return null;

  const root = path.resolve(clientRoot);
  const candidate = path.resolve(root, relative);
  if (!inside(root, candidate)) return new Response("Forbidden", { status: 403 });

  try {
    const info = await stat(candidate);
    if (!info.isFile()) return null;
    const tag = `"${info.size}-${info.mtimeMs}"`;
    const headers = { "Cache-Control": cachePolicy(path.relative(root, candidate)), ETag: "W/" + tag };
    const validators = request.headers.get("if-none-match")?.split(",") || [];
    if (validators.some((value) => ["*", tag].includes(value.trim().replace(/^W\//, "")))) {
      return new Response(null, { status: 304, headers });
    }
    headers["Content-Length"] = String(info.size);
    headers["Content-Type"] = MIME_TYPES.get(path.extname(candidate).toLowerCase()) || "application/octet-stream";
    headers["X-Content-Type-Options"] = "nosniff";
    const body = request.method === "HEAD" ? null : Readable.toWeb(createReadStream(candidate));
    return new Response(body, { headers });
  } catch (error) {
    if (error?.code === "ENOENT") return null;
    throw error;
  }
}

async function toFetchRequest(req, host, port) {
  const headers = new Headers();
  for (const [key, value] of Object.entries(req.headers)) {
    if (Array.isArray(value)) value.forEach((item) => headers.append(key, item));
    else if (value != null) headers.set(key, value);
  }

  const body = req.method === "GET" || req.method === "HEAD"
    ? undefined
    : await readRequestBody(req, BODY_LIMIT);
  return new Request(
    "http://" + host + ":" + port + (req.url || "/"),
    { method: req.method, headers, body },
  );
}

async function sendNodeResponse(res, response, headOnly = false) {
  const headers = {};
  response.headers.forEach((value, key) => {
    headers[key] = value;
  });
  res.writeHead(response.status, headers);
  if (headOnly || !response.body) {
    if (response.body) await response.body.cancel();
    return res.end();
  }
  await pipeline(Readable.fromWeb(response.body), res);
}

export function createLocalWebRuntime({
  host = "127.0.0.1",
  port = 13000,
  clientRoot = defaultClientRoot,
  workerPath = defaultWorkerPath,
  worker = null,
  logger = console,
} = {}) {
  let appWorker = worker;

  const server = http.createServer(async (req, res) => {
    try {
      const listening = server.address();
      const listeningPort =
        listening && typeof listening === "object" ? listening.port : port;

      // URL normalization collapses `..`, so `/hub/../` cannot slip through.
      const pathname = new URL(req.url || "/", "http://127.0.0.1").pathname;
      // 蜜罐在 302 白名单之前：公网扫描器访问 /admin 要吃到假页而不是跳转。
      if (fakeAdminResponse(req, res, pathname)) return undefined;
      if (isProxied(req) && !publicAllows(pathname)) {
        res.writeHead(302, { Location: "/hub", "Cache-Control": "no-store" });
        return res.end();
      }
      if (pathname === "/og.png" && (req.method === "GET" || req.method === "HEAD")) {
        res.writeHead(302, { Location: "/og.jpg", "Cache-Control": "no-cache" });
        return res.end();
      }

      const privateName = PRIVATE_ASSETS.get(pathname);
      if (privateName && !isProxied(req)) {
        const body = await readFile(localAssetPath(projectRoot, privateName));
        res.writeHead(200, {
          "Cache-Control": "no-cache",
          "Content-Length": String(body.length),
          "Content-Type": MIME_TYPES.get(path.extname(privateName).toLowerCase()) ||
            "application/octet-stream",
          "X-Content-Type-Options": "nosniff",
        });
        return res.end(req.method === "HEAD" ? undefined : body);
      }

      const request = await toFetchRequest(req, host, listeningPort);
      const asset = await staticResponse(request, clientRoot);
      if (asset) {
        return await sendNodeResponse(res, asset, req.method === "HEAD");
      }

      if (!appWorker) {
        await access(workerPath);
        const imported = await import(pathToFileURL(workerPath).href);
        appWorker = imported.default;
      }
      const assets = {
        fetch: async (assetRequest) =>
          (await staticResponse(assetRequest, clientRoot)) ||
          new Response("Not found", { status: 404 }),
      };
      // Vinext's Node build exports a request handler. Older bundles expose fetch().
      const response = typeof appWorker === "function"
        ? await appWorker(request)
        : await appWorker.fetch(
            request,
            { ASSETS: assets },
            { waitUntil() {}, passThroughOnException() {} },
          );
      return await sendNodeResponse(res, response, req.method === "HEAD");
    } catch (error) {
      const expected = error instanceof RequestError;
      if (!expected && !res.destroyed) logger.error("Dashboard 请求处理失败", error);
      if (res.destroyed || res.writableEnded) return;
      if (res.headersSent) return res.destroy();
      const headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Cache-Control": "no-store",
      };
      if (expected && error.status === 413) headers.Connection = "close";
      res.writeHead(expected ? error.status : 500, headers);
      res.end(JSON.stringify({ error: expected ? error.message : "Dashboard 请求处理失败" }));
    }
  });

  async function start() {
    await Promise.all([access(clientRoot), access(workerPath)]);
    await new Promise((resolve, reject) => {
      server.once("error", reject);
      server.listen(port, host, resolve);
    });
    const address = server.address();
    const listeningPort =
      address && typeof address === "object" ? address.port : port;
    return "http://" + host + ":" + listeningPort;
  }

  async function stop() {
    if (!server.listening) return;
    await new Promise((resolve) => server.close(resolve));
  }

  return { server, start, stop };
}

if (
  process.argv[1] &&
  path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)
) {
  // 同 monitor-server：Hidden 启动下 stdout 丢弃，日志落盘才有迹可查。
  const logger = createLogger(path.join(projectRoot, "var", "web-server.log"));
  process.on("uncaughtException", (error) => {
    logger.error("uncaught exception:", error);
    setTimeout(() => process.exit(1), 300);
  });
  process.on("unhandledRejection", (reason) => {
    logger.error("unhandled rejection:", reason instanceof Error ? reason : String(reason));
    setTimeout(() => process.exit(1), 300);
  });
  const runtime = createLocalWebRuntime({ logger });
  runtime
    .start()
    .then((url) => logger.log("LocalMonitorCenter UI ready at " + url))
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
