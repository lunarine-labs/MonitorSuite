import assert from "node:assert/strict";
import { mkdtemp, mkdir, readFile, rename, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { createMonitorRuntime } from "../runtime/monitor-server.mjs";

async function post(baseUrl, route, body, origin = "http://localhost:13000") {
  return fetch(baseUrl + route, {
    method: "POST",
    headers: { "Content-Type": "application/json", Origin: origin },
    body: JSON.stringify(body),
  });
}

test("runs config, backup, repair and restart APIs against isolated files", async () => {
  const fixtureRoot = await mkdtemp(path.join(os.tmpdir(), "local-monitor-api-"));
  const dataRoot = path.join(fixtureRoot, "data");
  const configRoot = path.join(fixtureRoot, "config");
  const backupRoot = path.join(fixtureRoot, "backups");
  await Promise.all([
    mkdir(dataRoot, { recursive: true }),
    mkdir(configRoot, { recursive: true }),
  ]);

  const now = Date.now() / 1000;
  const files = {
    dynamicConfig: path.join(configRoot, "dynamic.yaml"),
    dynamicHeartbeat: path.join(dataRoot, "dynamic-heartbeat.txt"),
    dynamicHealth: path.join(dataRoot, "dynamic-health.json"),
    dynamicPid: path.join(dataRoot, "dynamic.pid"),
    liveConfig: path.join(configRoot, "live.json"),
    liveHeartbeat: path.join(dataRoot, "live-heartbeat.json"),
    douyinConfig: path.join(configRoot, "douyin.ini"),
    douyinHealth: path.join(dataRoot, "douyin-health.json"),
    controlCommand: path.join(dataRoot, "monitor-control-command.json"),
    controlState: path.join(dataRoot, "monitor-control-state.json"),
  };

  await Promise.all([
    writeFile(
      files.dynamicConfig,
      'watch_list:\n  - mid: "100"\n    name: Alpha\n    level: L1\n',
      "utf8",
    ),
    writeFile(files.dynamicHeartbeat, String(now), "utf8"),
    writeFile(
      files.dynamicHealth,
      JSON.stringify({
        watch_count: 1,
        fetch_successes: 1,
        fetch_failures: 0,
        last_success_fetch_ts: now,
      }),
      "utf8",
    ),
    writeFile(files.dynamicPid, String(process.pid), "utf8"),
    writeFile(
      files.liveConfig,
      JSON.stringify({ rooms: [111], no_auto_open_rooms: [] }),
      "utf8",
    ),
    writeFile(
      files.liveHeartbeat,
      JSON.stringify({
        last_check_ts: now,
        pid: process.pid,
        status: "NOT_LIVE",
        rooms: [111, 222],
        room_states: {
          111: { status: "NOT_LIVE", active: false, checked_at_ts: now },
          222: { status: "NOT_LIVE", active: false, checked_at_ts: now },
        },
      }),
      "utf8",
    ),
    writeFile(files.douyinConfig, "https://live.douyin.com/222\n", "utf8"),
    writeFile(
      files.douyinHealth,
      JSON.stringify({
        last_heartbeat_ts: now,
        last_monitor_success_ts: now,
        pid: process.pid,
        monitoring_count: 1,
        recording_count: 0,
        disk_free_gb: 100,
        disk_limit_gb: 10,
      }),
      "utf8",
    ),
    writeFile(
      files.controlState,
      JSON.stringify({
        mode: "active",
        commandId: "",
        taskStates: {},
        lastResult: true,
        message: "ready",
        updatedAt: new Date(now * 1000).toISOString(),
      }),
      "utf8",
    ),
  ]);

  const config = {
    api: {
      host: "127.0.0.1",
      port: 0,
      fastPollMs: 60_000,
      truthVerifyMs: 60_000,
    },
    services: {
      bili_dynamic: {
        name: "B站动态",
        kind: "bili-dynamic",
        configPath: files.dynamicConfig,
        heartbeatPath: files.dynamicHeartbeat,
        healthPath: files.dynamicHealth,
        pidPath: files.dynamicPid,
        mainTask: "\\BiliDynamicWatch_MonitorSuiteCommunity",
        watchdogTask: "\\BiliDynamicWatchdog_MonitorSuiteCommunity",
        staleSeconds: 900,
        businessStaleSeconds: 1800,
        requiresRestart: true,
      },
      bili_live: {
        name: "B站直播间",
        kind: "bili-live",
        configPath: files.liveConfig,
        heartbeatPath: files.liveHeartbeat,
        mainTask: "\\BiliLiveMonitor_MonitorSuiteCommunity",
        watchdogTask: "\\BiliLiveMonitor_Watchdog_MonitorSuiteCommunity",
        staleSeconds: 700,
        requiresRestart: true,
      },
      douyin_live: {
        name: "抖音直播",
        kind: "douyin-live",
        configPath: files.douyinConfig,
        healthPath: files.douyinHealth,
        mainTask: "\\DouyinLiveRecorder_MonitorSuiteCommunity",
        watchdogTask: "\\DouyinLiveRecorder_Watchdog_MonitorSuiteCommunity",
        staleSeconds: 180,
        businessStaleSeconds: 900,
        requiresRestart: false,
      },
    },
  };

  const processCalls = [];
  let repaired = false;
  let liveRestartGate = null;
  let lateGuardCode = 0;
  const activeRecordingScopes = new Set();
  const processRunner = async (command, args) => {
    processCalls.push({ command, args: [...args] });
    if (command === "schtasks.exe") {
      return { code: 0, stdout: "SUCCESS", stderr: "" };
    }
    if (command === "powershell.exe") {
      if (args.some((arg) => String(arg).endsWith("check-recording-idle.ps1"))) {
        const scope = String(args[args.indexOf("-Scope") + 1] || "");
        if (activeRecordingScopes.has(scope)) {
          return { code: 3, stdout: "正在录制，普通暂停/重启已取消", stderr: "" };
        }
        return { code: 0, stdout: "当前没有活动录制", stderr: "" };
      }
      if (lateGuardCode && args.some((arg) => String(arg).endsWith("restart-monitor-service.ps1"))) {
        return { code: lateGuardCode, stdout: "", stderr: "private path" };
      }
      if (args.includes("-FixServices")) repaired = true;
      if (
        liveRestartGate &&
        args.includes("-ServiceId") &&
        args.includes("bili_live") &&
        args.some((arg) => String(arg).endsWith("restart-monitor-service.ps1"))
      ) {
        liveRestartGate.started();
        await liveRestartGate.wait;
      }
      const services = [
        {
          id: "bili_dynamic",
          name: "B站动态",
          status: repaired ? "OK" : "WARN",
          running: true,
          pids: String(process.pid),
          heartbeat_age: 0,
          stale_sec: 900,
          detail: repaired ? "" : "测试环境模拟看门狗缺失",
          repairable: !repaired,
        },
        {
          id: "bili_live",
          name: "B站直播间",
          status: "OK",
          running: true,
          pids: String(process.pid),
          heartbeat_age: 0,
          stale_sec: 700,
          detail: "",
          repairable: false,
        },
        {
          id: "douyin_live",
          name: "抖音直播",
          status: "OK",
          running: true,
          pids: String(process.pid),
          heartbeat_age: 0,
          stale_sec: 180,
          detail: "",
          repairable: false,
        },
      ];
      return { code: repaired ? 0 : 1, stdout: JSON.stringify(services), stderr: "" };
    }
    throw new Error("Unexpected process: " + command);
  };

  const auditFile = path.join(fixtureRoot, "audit.jsonl");
  const loggedErrors = [];
  const runtime = createMonitorRuntime({
    config,
    backupDirectory: backupRoot,
    auditFile,
    logger: { error: (...args) => loggedErrors.push(args) },
    checkerFile: path.join(fixtureRoot, "checker.ps1"),
    eventFile: path.join(fixtureRoot, "timeline.json"),
    activityFile: path.join(fixtureRoot, "activity-history.json"),
    annualDirectory: path.join(fixtureRoot, "annual-reports"),
    controlCommandFile: files.controlCommand,
    controlStateFile: files.controlState,
    // 测试环境禁用游戏情报采集，避免真拉 B 站
    gameNewsService: null,
    processRunner,
    dynamicEventReader: async () => [{
      id: "dynamic:test-1",
      type: "dynamic",
      sourceId: "bili_dynamic",
      sourceName: "测试账号",
      title: "测试动态更新",
      detail: "用于验证本地时间线接口",
      timestamp: new Date(now * 1000).toISOString(),
      url: "https://t.bilibili.com/test-1",
    }],
    annualDynamicReader: async () => [{
      id: "dynamic:test-1",
      type: "dynamic",
      sourceId: "bili_dynamic",
      sourceName: "测试账号",
      title: "测试动态更新",
      detail: "用于验证年度报告",
      timestamp: new Date(now * 1000).toISOString(),
      url: "https://t.bilibili.com/test-1",
    }],
    annualDynamicYearsReader: async () => [new Date(now * 1000).getFullYear()],
    nowProvider: () => new Date(now * 1000),
  });

  let baseUrl = "";
  try {
    baseUrl = await runtime.start();
    await new Promise((resolve) => setTimeout(resolve, 20));
    await runtime.pollFast();
    const ack = await post(baseUrl, "/api/notifications/remote-ack", { eventId: "relay-A", source: "app" });
    assert.equal((await ack.json()).eventId, "relay-A");
    assert.equal((await post(baseUrl, "/api/notifications/remote-ack", { eventId: "*" })).status, 400);
    const through = new Date(Date.now() - 5000).toISOString();
    const site = await post(baseUrl, "/api/notifications/acknowledge", { through });
    assert.equal((await site.json()).occurredAt, through);
    await post(baseUrl, "/api/notifications/acknowledge", { through: "2026-01-01T00:00:00.000Z" });
    assert.equal(JSON.parse(await readFile(path.join(fixtureRoot, "notification-ack-request.json"), "utf8")).occurredAt, through);
    const deliveryResponse = await fetch(baseUrl + "/api/delivery");
    assert.equal(deliveryResponse.status, 200);
    const deliveryState = await deliveryResponse.json();
    assert.ok(Array.isArray(deliveryState.jobs));
    assert.ok(Array.isArray(deliveryState.watchdogs));
    const invalidRetry = await post(baseUrl, "/api/delivery/retry", { queue: "../../outside", id: "fake" });
    assert.equal(invalidRetry.status, 400);

    const state = await (await fetch(baseUrl + "/api/state")).json();
    assert.equal(state.services.length, 3);
    assert.equal(state.control.mode, "active");
    assert.equal(
      state.services.find((service) => service.id === "bili_dynamic").repairable,
      true,
    );

    // Settle the startup check before measuring a new explicit verification.
    await runtime.pollTruth();
    const truthCallsBefore = processCalls.filter((call) =>
      call.command === "powershell.exe" && call.args.includes("-Json")
    ).length;
    const verifyResponse = await post(baseUrl, "/api/state/verify", {});
    assert.equal(verifyResponse.status, 200);
    const verifiedState = await verifyResponse.json();
    assert.ok(verifiedState.services.every((service) => service.truth_verified_at));
    const truthCallsAfter = processCalls.filter((call) =>
      call.command === "powershell.exe" && call.args.includes("-Json")
    ).length;
    assert.equal(truthCallsAfter, truthCallsBefore + 1);

    const timeline = await (await fetch(baseUrl + "/api/timeline")).json();
    const dynamicTimelineEvent = timeline.events.find((event) => event.id === "dynamic:test-1");
    assert.ok(dynamicTimelineEvent);
    assert.equal(dynamicTimelineEvent.type, "dynamic");

    await writeFile(
      files.liveHeartbeat,
      JSON.stringify({
        last_check_ts: now,
        pid: process.pid,
        status: "LIVE",
        room_id: 222,
        rooms: [111, 222],
        room_states: {
          111: { status: "ROUND", active: false, checked_at_ts: now },
          222: { status: "LIVE", active: true, checked_at_ts: now },
        },
      }),
      "utf8",
    );
    await runtime.pollFast();
    const liveTimeline = await (await fetch(baseUrl + "/api/timeline")).json();
    assert.ok(liveTimeline.events.some(
      (event) => event.type === "live_start" && event.detail.includes("222"),
    ));

    const pauseResponse = await post(baseUrl, "/api/control", { action: "pause_all_force" });
    assert.equal(pauseResponse.status, 202);
    const pauseResult = await pauseResponse.json();
    assert.equal(pauseResult.control.mode, "pausing");
    const queuedControl = JSON.parse(await readFile(files.controlCommand, "utf8"));
    assert.equal(queuedControl.action, "pause_all_force");

    await writeFile(
      files.controlState,
      JSON.stringify({
        mode: "paused",
        commandId: pauseResult.control.commandId,
        taskStates: {},
        lastResult: true,
        message: "paused",
        updatedAt: new Date().toISOString(),
      }),
      "utf8",
    );
    await runtime.pollFast();
    const pausedControl = await (await fetch(baseUrl + "/api/control")).json();
    assert.equal(pausedControl.mode, "paused");

    const invalidControl = await post(baseUrl, "/api/control", { action: "run_anything" });
    assert.equal(invalidControl.status, 400);

    const annualIndex = await (await fetch(baseUrl + "/api/annual-reports")).json();
    assert.equal(annualIndex.currentYear, new Date(now * 1000).getFullYear());
    const annualReport = await (await fetch(baseUrl + "/api/annual-reports/" + annualIndex.currentYear)).json();
    assert.equal(annualReport.stats.dynamicCount, 1);

    const importedActivity = await post(baseUrl, "/api/activity/import", {
      sessions: [{
        startedAt: new Date((now - 3600) * 1000).toISOString(),
        endedAt: new Date(now * 1000).toISOString(),
        sources: ["B站直播"],
      }],
    });
    assert.equal(importedActivity.status, 200);
    const annualAfterImport = await (await fetch(baseUrl + "/api/annual-reports/" + annualIndex.currentYear)).json();
    assert.equal(annualAfterImport.stats.liveSessions, 1);

    const previewResponse = await post(baseUrl, "/api/config/preview", {
      serviceId: "bili_dynamic",
      action: "add",
      target: { mid: "200", name: "Beta", level: "L2" },
    });
    assert.equal(previewResponse.status, 200);
    const preview = await previewResponse.json();
    const applyResponse = await post(baseUrl, "/api/config/apply", {
      token: preview.token,
    });
    assert.equal(applyResponse.status, 200);
    assert.match(await readFile(files.dynamicConfig, "utf8"), /mid: "200"/);

    const backups = await (await fetch(baseUrl + "/api/backups")).json();
    assert.equal(backups.backups.length, 1);
    const restorePreviewResponse = await post(baseUrl, "/api/backups/preview", {
      backupId: backups.backups[0].id,
    });
    assert.equal(restorePreviewResponse.status, 200);
    const restorePreview = await restorePreviewResponse.json();
    const restoreResponse = await post(baseUrl, "/api/config/apply", {
      token: restorePreview.token,
    });
    assert.equal(restoreResponse.status, 200);
    assert.doesNotMatch(await readFile(files.dynamicConfig, "utf8"), /mid: "200"/);

    const repairPreviewResponse = await post(baseUrl, "/api/actions/preview", {
      serviceId: "bili_dynamic",
      action: "repair",
    });
    assert.equal(repairPreviewResponse.status, 200);
    const repairPreview = await repairPreviewResponse.json();
    const repairResponse = await post(baseUrl, "/api/actions/apply", {
      token: repairPreview.token,
    });
    assert.equal(repairResponse.status, 200);
    assert.equal(repaired, true);
    assert.ok(
      processCalls.some(
        (call) =>
          call.command === "powershell.exe" &&
          call.args.includes("-FixServices") &&
          call.args.includes("bili_dynamic"),
      ),
    );

    const dynamicRestartPreviewResponse = await post(baseUrl, "/api/actions/preview", {
      serviceId: "bili_dynamic",
      action: "restart",
    });
    assert.equal(dynamicRestartPreviewResponse.status, 200);
    const dynamicRestartPreview = await dynamicRestartPreviewResponse.json();
    const dynamicRestartResponse = await post(baseUrl, "/api/actions/apply", {
      token: dynamicRestartPreview.token,
    });
    assert.equal(dynamicRestartResponse.status, 200);
    assert.ok(
      processCalls.some(
        (call) =>
          call.command === "powershell.exe" &&
          call.args.some((arg) => String(arg).endsWith("restart-monitor-service.ps1")) &&
          call.args.includes("-ServiceId") &&
          call.args.includes("bili_dynamic"),
      ),
    );

    const restartPreviewResponse = await post(baseUrl, "/api/actions/preview", {
      serviceId: "bili_live",
      action: "restart",
    });
    assert.equal(restartPreviewResponse.status, 200);
    const restartPreview = await restartPreviewResponse.json();
    const restartResponse = await post(baseUrl, "/api/actions/apply", {
      token: restartPreview.token,
    });
    assert.equal(restartResponse.status, 200);
    assert.ok(
      processCalls.some(
        (call) =>
          call.command === "powershell.exe" &&
          call.args.some((arg) => String(arg).endsWith("restart-monitor-service.ps1")) &&
          call.args.includes("-ServiceId") &&
          call.args.includes("bili_live"),
      ),
    );

    const douyinPreview = await post(baseUrl, "/api/actions/preview", {
      serviceId: "douyin_live", action: "restart",
    });
    const douyinToken = await douyinPreview.json();
    const douyinRestart = await post(baseUrl, "/api/actions/apply", { token: douyinToken.token });
    assert.equal(douyinRestart.status, 200);
    assert.ok(processCalls.some((call) => call.command === "powershell.exe" &&
      call.args.some((arg) => String(arg).endsWith("restart-monitor-service.ps1")) &&
      call.args.includes("douyin_live")));

    for (const [code, expected] of [[73, /录制已开始/], [74, /无法确认录制空闲/]]) {
      lateGuardCode = code;
      const preview = await post(baseUrl, "/api/actions/preview", { serviceId: "bili_live", action: "restart" });
      const reply = await post(baseUrl, "/api/actions/apply", { token: (await preview.json()).token });
      assert.equal(reply.status, 400);
      const { error } = await reply.json();
      assert.match(error, expected);
      assert.doesNotMatch(error, /private path/);
    }
    lateGuardCode = 0;

    const liveRestartCallsBeforeBlock = processCalls.filter(
      (call) => call.args.some((arg) => String(arg).endsWith("restart-monitor-service.ps1")) &&
        call.args.includes("bili_live"),
    ).length;
    activeRecordingScopes.add("bili_live");
    const blockedRestartPreviewResponse = await post(baseUrl, "/api/actions/preview", {
      serviceId: "bili_live",
      action: "restart",
    });
    const blockedRestartPreview = await blockedRestartPreviewResponse.json();
    const blockedRestartResponse = await post(baseUrl, "/api/actions/apply", {
      token: blockedRestartPreview.token,
    });
    assert.equal(blockedRestartResponse.status, 400);
    assert.match((await blockedRestartResponse.json()).error, /正在录制/);
    assert.equal(
      processCalls.filter(
        (call) => call.args.some((arg) => String(arg).endsWith("restart-monitor-service.ps1")) &&
          call.args.includes("bili_live"),
      ).length,
      liveRestartCallsBeforeBlock,
    );
    activeRecordingScopes.delete("bili_live");

    let releaseLiveRestart;
    let markLiveRestartStarted;
    const liveRestartStarted = new Promise((resolve) => { markLiveRestartStarted = resolve; });
    liveRestartGate = {
      started: () => markLiveRestartStarted(),
      wait: new Promise((resolve) => { releaseLiveRestart = resolve; }),
    };
    const joinedPreviewResponses = await Promise.all([
      post(baseUrl, "/api/actions/preview", { serviceId: "bili_live", action: "restart" }),
      post(baseUrl, "/api/actions/preview", { serviceId: "bili_live", action: "restart" }),
    ]);
    const joinedPreviews = await Promise.all(joinedPreviewResponses.map((response) => response.json()));
    const firstJoinedApply = post(baseUrl, "/api/actions/apply", { token: joinedPreviews[0].token });
    await liveRestartStarted;
    const secondJoinedApply = post(baseUrl, "/api/actions/apply", { token: joinedPreviews[1].token });
    await new Promise((resolve) => setTimeout(resolve, 50));
    releaseLiveRestart();
    const [firstJoinedResponse, secondJoinedResponse] = await Promise.all([
      firstJoinedApply,
      secondJoinedApply,
    ]);
    liveRestartGate = null;
    assert.equal(firstJoinedResponse.status, 200);
    assert.equal(secondJoinedResponse.status, 200);
    assert.equal((await secondJoinedResponse.json()).coalesced, true);

    const rejectedOrigin = await post(
      baseUrl,
      "/api/config/preview",
      { serviceId: "bili_live", action: "remove", key: "111" },
      "https://example.com",
    );
    assert.equal(rejectedOrigin.status, 400);

    const diagnostics = await (await fetch(baseUrl + "/api/diagnostics")).json();
    assert.ok(diagnostics.paths.every((row) => row.paths.every((item) => item.exists)));
    assert.ok(diagnostics.tasks.every((row) => row.tasks.every((item) => item.exists)));
    assert.ok(
      processCalls.every(
        (call) =>
          !call.args.some((arg) =>
            ["\\BiliDynamicWatch", "\\BiliDynamicWatchdog", "\\BiliLiveMonitor_Watchdog"].includes(arg),
          ),
      ),
    );

    const events = await fetch(baseUrl + "/api/events");
    assert.match(events.headers.get("content-type"), /text\/event-stream/);
    const reader = events.body.getReader();
    assert.match(Buffer.from((await reader.read()).value).toString(), /retry: 2000/);
    await reader.cancel();

    // Simulate an unavailable audit destination without writing production files.
    await rename(auditFile, auditFile + ".previous");
    await mkdir(auditFile);
    const badJson = await fetch(baseUrl + "/api/config/preview", { method: "POST", body: "{" });
    assert.equal(badJson.status, 400);
    assert.match((await badJson.json()).error, /JSON/);
    assert.ok(loggedErrors.some((args) => args[1] === "request-error"));
    await rename(files.liveConfig, files.liveConfig + ".previous");
    const failedConfig = await post(baseUrl, "/api/config/preview", {
      serviceId: "bili_live", action: "remove", key: "111",
    });
    assert.equal(failedConfig.status, 500);
    assert.doesNotMatch((await failedConfig.json()).error, /ENOENT|live\.json/);
    assert.equal((await fetch(baseUrl + "/api/health")).status, 200);
  } finally {
    await runtime.stop();
    await rm(fixtureRoot, { recursive: true, force: true });
  }
});
