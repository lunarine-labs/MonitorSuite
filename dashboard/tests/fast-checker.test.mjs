import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import { checkTwitch, checkDynamic, checkLive } from "../runtime/fast-checker.mjs";

test("one failing target and delivery backlog cannot hide behind another success", async () => {
  const directory = await mkdtemp(path.join(os.tmpdir(), "partial-health-"));
  try {
    const now = Date.now() / 1000;
    const heartbeatPath = path.join(directory, "hb.txt");
    const pidPath = path.join(directory, "pid.txt");
    const healthPath = path.join(directory, "health.json");
    await writeFile(heartbeatPath, String(now));
    await writeFile(pidPath, String(process.pid));
    await writeFile(healthPath, JSON.stringify({ last_success_fetch_ts: now, watch_count: 2,
      fetch_successes: 1, fetch_failures: 1, targets: { "456": { name: "失败UP", ok: false } },
      delivery_pending_count: 1, delivery_max_attempts: 3 }));
    const result = await checkDynamic({ heartbeatPath, pidPath, healthPath, staleSeconds: 900,
      businessStaleSeconds: 1800 }, now, null);
    assert.equal(result.status, "WARN");
    assert.match(result.detail, /失败UP/);
    assert.match(result.detail, /投递积压/);
  } finally { await rm(directory, { recursive: true, force: true }); }
});

test("healthy aggregate LIVE does not mask lowercase and missing room states", async () => {
  const directory = await mkdtemp(path.join(os.tmpdir(), "room-health-"));
  try {
    const now = Date.now() / 1000;
    const heartbeatPath = path.join(directory, "hb.json");
    await writeFile(heartbeatPath, JSON.stringify({ pid: process.pid, last_check_ts: now, status: "LIVE",
      room_states: { "123": { status: "LIVE", active: true }, "456": { status: "rate_limited" }, "789": null } }));
    const result = await checkLive({ heartbeatPath, staleSeconds: 700 }, now, null);
    assert.equal(result.status, "WARN");
    assert.match(result.detail, /456 RATE_LIMITED/);
    assert.match(result.detail, /789 UNKNOWN/);
    assert.equal(result.metrics.room_states["123"].active, true);
  } finally { await rm(directory, { recursive: true, force: true }); }
});

test("unknown login validation stays visible without claiming expired cookies", async () => {
  const directory = await mkdtemp(path.join(os.tmpdir(), "login-health-"));
  try {
    const now = Date.now() / 1000;
    const heartbeatPath = path.join(directory, "hb.txt"), pidPath = path.join(directory, "pid.txt");
    const healthPath = path.join(directory, "health.json");
    await writeFile(heartbeatPath, String(now));
    await writeFile(pidPath, String(process.pid));
    await writeFile(healthPath, JSON.stringify({ last_success_fetch_ts: now, watch_count: 1,
      fetch_successes: 1, fetch_failures: 0, auth_failed: false,
      login_state: { ok: null, error_type: "request_failed" } }));
    const result = await checkDynamic({ heartbeatPath, pidPath, healthPath, staleSeconds: 900,
      businessStaleSeconds: 1800 }, now, null);
    assert.equal(result.status, "WARN");
    assert.match(result.detail, /暂时无法校验/);
    assert.doesNotMatch(result.detail, /Cookie\/鉴权失败/);
    await writeFile(healthPath, JSON.stringify({ last_success_fetch_ts: now, fetch_successes: 1,
      login_state: { ok: true }, auth_refresh: { status: "needs_login", needs_login: true } }));
    const renewal = await checkDynamic({ heartbeatPath, pidPath, healthPath, staleSeconds: 900,
      businessStaleSeconds: 1800 }, now, null);
    assert.equal(renewal.status, "WARN");
    assert.match(renewal.detail, /续期需要重新扫码/);
  } finally { await rm(directory, { recursive: true, force: true }); }
});

test("Twitch authentication failures remain visible with a fresh process heartbeat", async () => {
  const directory = await mkdtemp(path.join(os.tmpdir(), "monitor-twitch-health-"));
  try {
    const configPath = path.join(directory, "config.json");
    const healthPath = path.join(directory, "health.json");
    const now = Date.now() / 1000;
    await writeFile(configPath, JSON.stringify({ enabled: true }), "utf8");
    await writeFile(healthPath, JSON.stringify({
      configured: true,
      pid: process.pid,
      status: "ERROR",
      last_heartbeat_ts: now,
      last_success_ts: now - 600,
      consecutive_failures: 8,
      auth_failed: true,
      error: "认证失败",
    }), "utf8");
    const result = await checkTwitch({
      name: "Twitch直播",
      configPath,
      healthPath,
      staleSeconds: 180,
      businessStaleSeconds: 240,
    }, now, null);
    assert.equal(result.status, "WARN");
    assert.equal(result.running, true);
    assert.equal(result.metrics.auth_failed, true);
    assert.match(result.detail, /开发者凭据鉴权失败/);
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
});
