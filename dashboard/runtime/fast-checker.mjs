import { readFile, stat } from "node:fs/promises";

function epochSeconds(value) {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string" && value.trim()) {
    const asNumber = Number(value);
    if (Number.isFinite(asNumber)) return asNumber;
    const parsed = Date.parse(value);
    if (Number.isFinite(parsed)) return parsed / 1000;
  }
  return 0;
}

function ageSeconds(value, nowSeconds) {
  const epoch = epochSeconds(value);
  return epoch > 0 ? Math.max(0, nowSeconds - epoch) : -1;
}

async function readText(filePath) {
  try {
    return await readFile(filePath, "utf8");
  } catch {
    return "";
  }
}

async function readJson(filePath) {
  try {
    return JSON.parse(await readFile(filePath, "utf8"));
  } catch {
    return null;
  }
}

async function fileExists(filePath) {
  if (!filePath) return false;
  try {
    await stat(filePath);
    return true;
  } catch {
    return false;
  }
}

function pidAlive(pid) {
  const value = Number(pid);
  if (!Number.isSafeInteger(value) || value <= 0) return false;
  try {
    process.kill(value, 0);
    return true;
  } catch {
    return false;
  }
}

function worstStatus(a, b) {
  const rank = { OK: 0, WARN: 1, FAIL: 2 };
  return (rank[b] ?? 2) > (rank[a] ?? 2) ? b : a;
}

function verifiedFields(verified) {
  if (!verified) {
    return {
      truth_verified_at: null,
      truth_verification_ms: null,
      repairable: false,
      truth_status: "PENDING",
    };
  }
  return {
    truth_verified_at: verified.verifiedAt,
    truth_verification_ms: verified.durationMs,
    repairable: Boolean(verified.repairable),
    truth_status: verified.status,
  };
}

export async function checkDynamic(service, nowSeconds, verified) {
  const started = performance.now();
  const [heartbeatRaw, health, pidRaw] = await Promise.all([
    readText(service.heartbeatPath),
    readJson(service.healthPath),
    readText(service.pidPath),
  ]);
  const heartbeatAge = ageSeconds(heartbeatRaw.trim(), nowSeconds);
  const pid = Number.parseInt(pidRaw.trim(), 10) || 0;
  const running = pidAlive(pid);
  const notes = [];
  let status = "OK";

  if (!running) {
    status = "FAIL";
    notes.push("主进程未运行");
  }
  if (heartbeatAge < 0) {
    status = worstStatus(status, "WARN");
    notes.push("缺少有效心跳");
  } else if (heartbeatAge > service.staleSeconds) {
    status = "FAIL";
    notes.push(`心跳超过阈值 ${Math.round(heartbeatAge)} 秒`);
  }

  const successAge = ageSeconds(health?.last_success_fetch_ts, nowSeconds);
  const failures = Number(health?.consecutive_all_failed || 0);
  const authFailed = Boolean(health?.auth_failed);
  if (health?.backup_login_error) {
    status = worstStatus(status, "WARN");
    notes.push("暂时无法读取备用登录态，匿名监控继续运行");
  }
  if (health?.auth_refresh?.needs_login) {
    status = worstStatus(status, "WARN");
    notes.push("登录自动续期需要重新扫码授权");
  } else if (["error", "confirm_pending"].includes(health?.auth_refresh?.status)) {
    status = worstStatus(status, "WARN");
    notes.push("登录续期检查或确认待重试；保留当前登录态");
  }
  if (health?.login_state && health.login_state.ok == null) {
    status = worstStatus(status, "WARN");
    notes.push("登录态暂时无法校验（网络或平台限制），不是已确认过期");
  }
  const failedTargets = Object.entries(health?.targets || {}).filter(([, item]) => item?.ok !== true);
  if (failedTargets.length || Number(health?.fetch_failures || 0) > 0) {
    status = worstStatus(status, "WARN");
    const limited = failedTargets.filter(([, item]) => item?.error_type === "risk_control");
    const other = failedTargets.filter(([, item]) => item?.error_type !== "risk_control");
    if (limited.length) {
      const login = health.login_state?.ok === true && !authFailed ? "，登录检查正常" : "";
      notes.push(`平台风控影响 ${limited.map(([mid, item]) => item.name || mid).join("、")}${login}`);
    }
    const failures = Math.max(failedTargets.length, Number(health.fetch_failures || 0)) - limited.length;
    if (failures > 0) notes.push(`目标抓取失败：${other.map(([mid, item]) => item?.name || mid).join("、") || failures + "个"}`);
  }
  if (Number(health?.delivery_pending_count || 0) > 0 && (
    Number(health.delivery_oldest_pending_age_sec || 0) >= Number(health.delivery_backlog_warn_seconds || 900) ||
    Number(health.delivery_max_attempts || 0) >= Number(health.delivery_backlog_warn_attempts || 3))) {
    status = worstStatus(status, "WARN");
    notes.push("通知投递积压超过阈值");
  }
  if (successAge > service.businessStaleSeconds || failures >= 3 || authFailed) {
    status = worstStatus(status, "WARN");
    if (successAge > service.businessStaleSeconds) notes.push("业务抓取成功时间过旧");
    if (failures >= 3) notes.push(`连续全失败 ${failures} 次`);
    if (authFailed) notes.push("Cookie/鉴权失败");
  }
  if (verified?.status === "WARN" && status === "OK") status = "WARN";
  if (verified?.repairable) notes.push("慢速复核发现主进程或看门狗需要修复");

  return {
    id: "bili_dynamic",
    name: service.name,
    status,
    running,
    pids: pid ? String(pid) : "-",
    heartbeat_age: heartbeatAge,
    stale_sec: service.staleSeconds,
    detail: notes.join("；"),
    metrics: {
      targets: Number(health?.watch_count || 0),
      successes: Number(health?.fetch_successes || 0),
      failures: Number(health?.fetch_failures || 0),
      target_states: health?.targets || {},
      last_success_age: successAge,
    },
    source_latency_ms: Math.round(performance.now() - started),
    ...verifiedFields(verified),
  };
}

export async function checkLive(service, nowSeconds, verified) {
  const started = performance.now();
  const heartbeat = await readJson(service.heartbeatPath);
  const heartbeatAge = ageSeconds(heartbeat?.last_check_ts || heartbeat?.last_check, nowSeconds);
  const pid = Number(heartbeat?.pid || 0);
  const running = pidAlive(pid);
  const sourceStatus = String(heartbeat?.status || "UNKNOWN");
  const rooms = Array.isArray(heartbeat?.rooms)
    ? heartbeat.rooms
    : heartbeat?.room_id
      ? [heartbeat.room_id]
      : [];
  const roomStates = heartbeat?.room_states && typeof heartbeat.room_states === "object"
    ? Object.fromEntries(
        Object.entries(heartbeat.room_states).map(([roomId, value]) => [
          String(roomId),
          {
            status: String(value?.status || "UNKNOWN").toUpperCase(),
            active: value?.active === false ? false : value?.active === true ? true : null,
            live_event_id: String(value?.live_event_id || ""),
            recording: Boolean(value?.recording),
            capture_start_pending: Boolean(value?.capture_start_pending),
            checked_at_ts: Number(value?.checked_at_ts || 0) || null,
          },
        ]),
      )
    : null;
  const notes = [];
  let status = "OK";

  if (!running) {
    status = "FAIL";
    notes.push("主进程未运行");
  }
  if (heartbeatAge < 0) {
    status = worstStatus(status, "WARN");
    notes.push("缺少有效心跳");
  } else if (heartbeatAge > service.staleSeconds) {
    status = "FAIL";
    notes.push(`心跳超过阈值 ${Math.round(heartbeatAge)} 秒`);
  }
  if (["RATE_LIMITED", "NETWORK_DOWN", "ERROR"].includes(sourceStatus)) {
    status = worstStatus(status, "WARN");
    notes.push(`业务状态 ${sourceStatus}`);
  }
  if (heartbeat?.recording_disk?.low || heartbeat?.recording_disk?.blocked) {
    status = worstStatus(status, "WARN");
    notes.push(heartbeat.recording_disk.blocked ? "磁盘空间不足，录像暂停" : "剩余空间可能不足以完成录制和打包");
  }
  if (rooms.length && (Object.keys(roomStates || {}).length !== rooms.length || rooms.some(id => !roomStates?.[id]))) {
    status = worstStatus(status, "WARN");
    notes.push("缺少部分直播间状态");
  }
  const badRooms = Object.entries(roomStates || {}).filter(([, room]) =>
    !["LIVE", "NOT_LIVE", "ROUND"].includes(room.status));
  const staleRooms = Object.entries(roomStates || {}).filter(([, room]) =>
    room.checked_at_ts && nowSeconds - room.checked_at_ts > service.staleSeconds);
  if (staleRooms.length) {
    status = worstStatus(status, "WARN");
    notes.push("房间长时间未更新 " + staleRooms.map(([id]) => id).join("、"));
  }
  if (badRooms.length) {
    status = worstStatus(status, "WARN");
    notes.push(`房间检测异常：${badRooms.map(([id, room]) => `${id} ${room.status}`).join("、")}`);
  }
  if (verified?.status === "WARN" && status === "OK") status = "WARN";
  if (verified?.repairable) notes.push("慢速复核发现主进程或看门狗需要修复");

  return {
    id: "bili_live",
    name: service.name,
    status,
    running,
    pids: pid ? String(pid) : "-",
    heartbeat_age: heartbeatAge,
    stale_sec: service.staleSeconds,
    detail: notes.length ? notes.join("；") : `状态 ${sourceStatus}`,
    metrics: {
      targets: rooms.length,
      rooms,
      room_id: Number(heartbeat?.room_id || 0) || null,
      source_status: sourceStatus,
      packaging: Boolean(heartbeat?.packaging),
      media_version: heartbeat?.media_tools?.version || "",
      recording_disk: heartbeat?.recording_disk || null,
      room_states: roomStates,
    },
    source_latency_ms: Math.round(performance.now() - started),
    ...verifiedFields(verified),
  };
}

export async function checkDouyin(service, nowSeconds, verified) {
  const started = performance.now();
  const health = await readJson(service.healthPath);
  const heartbeatAge = ageSeconds(health?.last_heartbeat_ts, nowSeconds);
  const pid = Number(health?.pid || 0);
  const running = pidAlive(pid);
  const cycleFailures = Number(health?.consecutive_cycle_failures || 0);
  const monitorFailures = Number(health?.consecutive_monitor_failures || 0);
  const monitorAge = ageSeconds(health?.last_monitor_success_ts, nowSeconds);
  const monitoringCount = Number(health?.monitoring_count || 0);
  const diskFree = Number(health?.disk_free_gb ?? -1);
  const diskLimit = Number(health?.disk_limit_gb ?? -1);
  const notes = [];
  let status = "OK";

  if (!running) {
    status = "FAIL";
    notes.push("主进程未运行");
  }
  if (heartbeatAge < 0 || heartbeatAge > service.staleSeconds) {
    status = "FAIL";
    notes.push(heartbeatAge < 0 ? "缺少有效心跳" : `心跳超过阈值 ${Math.round(heartbeatAge)} 秒`);
  }
  if (cycleFailures >= 3 || monitorFailures >= 5) {
    status = worstStatus(status, "WARN");
    notes.push(`循环失败 ${cycleFailures} / 监控失败 ${monitorFailures}`);
  }
  if (monitoringCount > 0 && (monitorAge < 0 || monitorAge > service.businessStaleSeconds)) {
    status = worstStatus(status, "WARN");
    notes.push("直播间检测成功时间过旧");
  }
  const states = health?.room_states || {};
  const probes = health?.room_probes;
  const stale = Object.entries(probes ?? (Object.keys(states).length === monitoringCount ? states : {}))
    .filter(([, item]) => {
      if (!probes && item?.recording) return false;
      const last = probes ? Math.max(...[item?.started_at, item?.last_media_ts, item?.last_success_ts].map(epochSeconds))
        : epochSeconds(item?.updated_at);
      return Boolean(item?.stale) || Number(item?.failures) >= 5 || (probes && last <= 0) || (last > 0 && nowSeconds - last > service.businessStaleSeconds);
    }).map(([key]) => states[key]?.anchor_name || key.slice(0, 8));
  if (stale.length || (probes && Object.keys(probes).length !== monitoringCount)) {
    status = worstStatus(status, "WARN");
    notes.push(stale.length ? "房间检测异常或长时间未更新 " + stale.join("、") : "缺少部分房间的探测状态");
  }
  if (diskFree >= 0 && diskLimit >= 0 && diskFree <= diskLimit) {
    status = worstStatus(status, "WARN");
    notes.push("录制磁盘空间低于安全阈值");
  }
  if (verified?.status === "WARN" && status === "OK") status = "WARN";
  if (verified?.repairable) notes.push("慢速复核发现主进程或看门狗需要修复");

  return {
    id: "douyin_live",
    name: service.name,
    status,
    running,
    pids: pid ? String(pid) : "-",
    heartbeat_age: heartbeatAge,
    stale_sec: service.staleSeconds,
    detail: notes.join("；"),
    metrics: {
      targets: monitoringCount,
      recording: Number(health?.recording_count || 0),
      live_unrecordable: Number(health?.live_unrecordable_count || 0),
      room_states: health?.room_states && typeof health.room_states === "object" ? health.room_states : {},
      media_version: health?.media_tools?.version || "",
      room_probes: probes || {},
      stale_rooms: stale,
      errors: Number(health?.error_count || 0),
      disk_free_gb: diskFree,
      disk_limit_gb: diskLimit,
      last_monitor_age: monitorAge,
    },
    source_latency_ms: Math.round(performance.now() - started),
    ...verifiedFields(verified),
  };
}

export async function checkTwitch(service, nowSeconds, verified) {
  const started = performance.now();
  const [config, health] = await Promise.all([readJson(service.configPath), readJson(service.healthPath)]);
  if (!config?.enabled) return null;
  const heartbeatAge = ageSeconds(health?.last_heartbeat_ts, nowSeconds);
  const pid = Number(health?.pid || 0);
  const running = pidAlive(pid);
  const configured = Boolean(health?.configured);
  const sourceStatus = String(health?.status || "UNKNOWN");
  const authFailed = Boolean(health?.auth_failed);
  const consecutiveFailures = Number(health?.consecutive_failures || 0);
  const successAge = ageSeconds(health?.last_success_ts, nowSeconds);
  const notes = [];
  let status = "OK";
  if (!configured) { status = "WARN"; notes.push("Twitch 开发者信息尚未填写完整"); }
  if (!running) { status = "FAIL"; notes.push("主进程未运行"); }
  if (heartbeatAge < 0 || heartbeatAge > service.staleSeconds) {
    status = "FAIL";
    notes.push(heartbeatAge < 0 ? "缺少有效心跳" : `心跳超过阈值 ${Math.round(heartbeatAge)} 秒`);
  }
  if (sourceStatus === "ERROR") { status = worstStatus(status, "WARN"); notes.push(String(health?.error || "官方接口检测异常")); }
  if (authFailed) { status = worstStatus(status, "WARN"); notes.push("Twitch 开发者凭据鉴权失败"); }
  else if (consecutiveFailures >= 5 && (successAge < 0 || successAge > service.businessStaleSeconds)) {
    status = worstStatus(status, "WARN");
    notes.push(`官方接口连续失败 ${consecutiveFailures} 次`);
  }
  if (verified?.status === "WARN" && status === "OK") status = "WARN";
  return {
    id: "twitch_live",
    name: service.name,
    status,
    running,
    pids: pid ? String(pid) : "-",
    heartbeat_age: heartbeatAge,
    stale_sec: service.staleSeconds,
    detail: notes.join("；") || `状态 ${sourceStatus}`,
    metrics: {
      targets: Number(health?.targets || 0),
      active: Number(health?.active_count || 0),
      recording: Number(health?.recording_count || 0),
      source_status: sourceStatus,
      consecutive_failures: consecutiveFailures,
      auth_failed: authFailed,
      channel_states: health?.channel_states || {},
    },
    source_latency_ms: Math.round(performance.now() - started),
    ...verifiedFields(verified),
  };
}

export async function fastCheck(services, truth = {}) {
  const started = performance.now();
  const nowSeconds = Date.now() / 1000;
  const checks = await Promise.all([
    checkDynamic(services.bili_dynamic, nowSeconds, truth.bili_dynamic),
    checkLive(services.bili_live, nowSeconds, truth.bili_live),
    checkDouyin(services.douyin_live, nowSeconds, truth.douyin_live),
    services.twitch_live ? checkTwitch(services.twitch_live, nowSeconds, truth.twitch_live) : null,
  ]);
  return {
    checkedAt: new Date().toISOString(),
    durationMs: Math.round(performance.now() - started),
    services: checks.filter(Boolean),
  };
}

export async function validateSourcePaths(services) {
  const rows = [];
  for (const [serviceId, service] of Object.entries(services)) {
    const paths = ["configPath", "heartbeatPath", "healthPath", "pidPath"]
      .filter((key) => service[key])
      .map(async (key) => ({ key, path: service[key], exists: await fileExists(service[key]) }));
    rows.push({ serviceId, paths: await Promise.all(paths) });
  }
  return rows;
}
