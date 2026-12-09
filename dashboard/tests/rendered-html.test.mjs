import assert from "node:assert/strict";
import { access, readFile } from "node:fs/promises";
import test from "node:test";

async function render() {
  const workerUrl = new URL("../dist/server/index.js", import.meta.url);
  workerUrl.searchParams.set("test", String(process.pid) + "-" + Date.now());
  const { default: worker } = await import(workerUrl.href);
  return worker.fetch(
    new Request("http://127.0.0.1:13000/", {
      headers: { accept: "text/html" },
    }),
    {
      ASSETS: {
        fetch: async () => new Response("Not found", { status: 404 }),
      },
    },
    {
      waitUntil() {},
      passThroughOnException() {},
    },
  );
}

test("renders the finished local monitor center", async () => {
  const response = await render();
  assert.equal(response.status, 200);
  assert.match(response.headers.get("content-type") || "", /^text\/html\b/i);
  const html = await response.text();
  assert.match(html, /<html lang="zh-CN"[^>]*data-theme="dark"/);
  assert.match(html, /monitor-theme/);
  assert.match(html, /data-testid="theme-toggle"/);
  assert.match(html, /MonitorSuite｜本机统一监控中心/);
  assert.match(html, /三套监控/);
  assert.match(html, /共振于此/);
  // The music player is permission-gated now: anonymous SSR output must not
  // reference the paid asset at all (it only mounts after featureAccess grants).
  assert.doesNotMatch(html, /background-music\.flac/);
  assert.match(html, /把新的信号，接入此刻/);
  assert.match(html, /每一次改变，都有回程/);
  assert.doesNotMatch(html, /让心跳、进程与看门狗/);
  assert.doesNotMatch(html, /codex-preview|Your site is taking shape|react-loading-skeleton/i);
});

test("keeps the starter preview removed and local state ignored", async () => {
  await assert.rejects(access(new URL("../app/_sites-preview", import.meta.url)));
  const [page, layout, ignore, sources] = await Promise.all([
    readFile(new URL("../app/page.tsx", import.meta.url), "utf8"),
    readFile(new URL("../app/layout.tsx", import.meta.url), "utf8"),
    readFile(new URL("../.gitignore", import.meta.url), "utf8"),
    readFile(new URL("../runtime/monitor-sources.json", import.meta.url), "utf8"),
  ]);
  // hero 的“同步此刻”按钮已按产品决定删除（与 2s 自动刷新重复），断言防回潮
  assert.doesNotMatch(page, /data-testid="refresh-all"/);
  assert.match(page, /data-testid="music-toggle"/);
  assert.match(page, /href="#configuration">添加监控/);
  assert.match(page, /data-testid=\{"repair-" \+ service\.id\}/);
  assert.match(layout, /lang="zh-CN"/);
  assert.match(ignore, /^\/var\/$/m);
  assert.doesNotMatch(sources, /BiliDynamicWatch"(?!_MonitorSuiteCommunity)|BiliLiveMonitor_Watchdog"(?!_MonitorSuiteCommunity)/);
  // Paid assets live outside public/ so the build never publishes them; the
  // local panel gets them from web-server's loopback-only private-assets route.
  await access(new URL("../release-assets/background-music.flac", import.meta.url));
  await assert.rejects(access(new URL("../public/background-music.flac", import.meta.url)));
  assert.match(page, /敏感信息始终隐藏/);
  assert.doesNotMatch(page, /app_secret|cookie_value|webhook_url/i);
});
