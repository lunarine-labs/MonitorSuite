import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import { checkTwitch, checkDynamic, checkLive, checkDouyin } from "../runtime/fast-checker.mjs";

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

test("platform rate limits are distinct from expired login and clear on a healthy poll", async () => {
  const directory = await mkdtemp(path.join(os.tmpdir(), "dynamic-limit-"));
  try {
    const now = Date.now() / 1000;
    const heartbeatPath = path.join(directory, "hb.txt");
    const pidPath = path.join(directory, "pid.txt");
    const healthPath = path.join(directory, "health.json");
    const service = { heartbeatPath, pidPath, healthPath, staleSeconds: 900, businessStaleSeconds: 1800 };
    await writeFile(heartbeatPath, String(now));
    await writeFile(pidPath, String(process.pid));
    const data = { last_success_fetch_ts: now - 600, fetch_failures: 2, login_state: { ok: true },
      targets: { first: { ok: false, error_type: "risk_control" }, second: null } };
    await writeFile(healthPath, JSON.stringify(data));
    const warn = await checkDynamic(service, now, null);
    assert.equal(warn.status, "WARN");
    assert.match(warn.detail, /平台风控影响 first，登录检查正常/);
    assert.match(warn.detail, /目标抓取失败：second/);
    assert.doesNotMatch(warn.detail, /鉴权失败|扫码/);
    data.targets = { first: { ok: true }, second: { ok: true } };
    await writeFile(healthPath, JSON.stringify({ ...data, fetch_failures: 0 }));
    const healthy = await checkDynamic(service, now, null);
    assert.equal(healthy.status, "OK");
    assert.doesNotMatch(healthy.detail, /风控/);
  } finally { await rm(directory, { recursive: true, force: true }); }
});

test("room omissions and old probes are visible with a fresh heartbeat", async () => {
  const directory = await mkdtemp(path.join(os.tmpdir(), "rooms-"));
  try {
    const now = Date.now() / 1000;
    const heartbeatPath = path.join(directory, "hb.json");
    const data = { pid: process.pid, last_check_ts: now, status: "NOT_LIVE", rooms: [1, 2],
      room_states: { "1": { status: "ROUND", checked_at_ts: now - 720 } } };
    await writeFile(heartbeatPath, JSON.stringify(data));
    const result = await checkLive({ heartbeatPath, staleSeconds: 700 }, now, null);
    assert.equal(result.status, "WARN");
    assert.match(result.detail, /缺少部分直播间状态/);
    assert.match(result.detail, /长时间未更新 1/);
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

test("one stalled room cannot borrow growth from another recording", async () => {
  const dir = await mkdtemp(path.join(os.tmpdir(), "per-room-"));
  try {
    const healthPath = path.join(dir, "health.json");
    const now = Date.now() / 1000;
    const state = { pid: process.pid, last_heartbeat_ts: now, last_monitor_success_ts: now, monitoring_count: 2,
      room_states: { a: { anchor_name: "甲", updated_at: now - 1000 }, b: { recording: true, updated_at: now - 1000 } } };
    const check = async () => {
      await writeFile(healthPath, JSON.stringify(state));
      return checkDouyin({ healthPath, staleSeconds: 60, businessStaleSeconds: 900 }, now);
    };
    assert.match((await check()).detail, /甲/);
    state.room_probes = { a: { last_success_ts: now, failures: 5 }, b: { last_media_ts: now } };
    assert.deepEqual((await check()).metrics.stale_rooms, ["甲"]);
    state.room_probes.a.failures = 0;
    assert.equal((await check()).status, "OK");
    state.room_probes.b.last_media_ts -= 1000;
    assert.equal((await check()).status, "WARN");
  } finally { await rm(dir, { recursive: true, force: true }); }
});
