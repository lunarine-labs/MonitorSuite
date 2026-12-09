import assert from "node:assert/strict";
import test from "node:test";
import { apiUrl, requestJson } from "../app/monitor-api.ts";

test("uses the monitor API address and preserves caller headers and errors", async (t) => {
  const windows = { location: { hostname: "localhost" }, setTimeout, clearTimeout };
  t.mock.method(globalThis, "fetch", async (url, init) => {
    assert.equal(url, "http://127.0.0.1:19527/api/example");
    assert.equal(init.headers.get("X-Example"), "fixture");
    return Response.json({ error: "本地 API 的错误" }, { status: 409 });
  });
  globalThis.window = windows;
  try {
    assert.equal(apiUrl("/api/state"), "http://127.0.0.1:19527/api/state");
    await assert.rejects(requestJson("/api/example", { headers: new Headers({ "X-Example": "fixture" }) }),
      /本地 API 的错误/);
  } finally {
    delete globalThis.window;
  }
});

test("a slow write response body is a timeout and is never retried", async (t) => {
  let timerDelay;
  globalThis.window = {
    location: { hostname: "127.0.0.1" },
    setTimeout(callback, delay) {
      timerDelay = delay;
      return setTimeout(callback, 0);
    },
    clearTimeout,
  };
  const fetchCall = t.mock.method(globalThis, "fetch", async (_url, init) => ({
    ok: true,
    json: () => new Promise((_, reject) => {
      init.signal.addEventListener("abort", () => reject(init.signal.reason), { once: true });
    }),
  }));
  try {
    await assert.rejects(requestJson("/api/write", { method: "POST" }), /操作可能仍在执行/);
    assert.equal(timerDelay, 150_000);
    assert.equal(fetchCall.mock.callCount(), 1);
  } finally {
    delete globalThis.window;
  }
});
