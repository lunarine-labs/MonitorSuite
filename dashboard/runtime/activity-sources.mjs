import { readFile, stat } from "node:fs/promises";

const time = value => Date.parse(value || "");
const epochIso = value => typeof value === "number" && Number.isFinite(value)
  ? new Date(value * 1000).toISOString() : "";

export function overlaps(left, right, { strict = false } = {}) {
  const a = time(left.startedAt), b = time(right.startedAt);
  const aEnd = time(left.endedAt), bEnd = time(right.endedAt);
  if (!Number.isFinite(a) || !Number.isFinite(b)) return false;
  if (!Number.isFinite(aEnd) || !Number.isFinite(bEnd)) return Math.abs(a - b) <= 120000;
  const common = Math.min(aEnd, bEnd) - Math.max(a, b);
  if (common <= 0) return false;
  if (strict) return Math.abs(a - b) <= 300000 && Math.abs(aEnd - bEnd) <= 300000;
  return common >= Math.min(aEnd - a, bEnd - b) / 2;
}

export function cachedHistoryFile(file, parse) {
  if (!file) return async () => null;
  let lastStamp, lastResult;
  return async () => {
    try {
      const info = await stat(file);
      const stamp = [info.ino, info.size, info.mtimeMs].join(":");
      if (stamp !== lastStamp) {
        const result = parse(await readFile(file, "utf8"));
        lastStamp = stamp;
        lastResult = result;
      }
      return lastResult;
    } catch (error) {
      if (error.code === "ENOENT") return null;
      throw error;
    }
  };
}

export function parseHistoryLines(text) {
  return text.replace(/^\uFEFF/, "").split(/\r?\n/).filter(Boolean).flatMap(line => {
    try { return [JSON.parse(line)]; } catch { return []; }
  });
}

function biliSession(roomKey, startedAt, title, endedAt = null, anchor = "") {
  return {
    id: ["bili-room", roomKey, startedAt].join(":"),
    sourceId: "bili_live", sourceName: anchor ? "B站直播 · " + anchor : "B站直播",
    roomKey, title: title || "", url: "https://live.bilibili.com/" + roomKey,
    startedAt, endedAt, evidence: "bili-monitor",
  };
}

export function biliHistory(entries, state) {
  const rooms = [], rows = [];
  for (const [room, item] of Object.entries(state?.rooms || {})) {
    if (!item?.first_check_done || item.was_rate_limited) continue;
    const start = epochIso(item.live_since || item.live_since_before_round);
    const active = Boolean(start && (item.last_live_state || item.live_since_before_round));
    const session = active ? biliSession(room, start, item.last_title, null, item.last_streamer_name) : null;
    if (session) rows.push(item.last_live_state ? session : { ...session, round: true });
    rooms.push({ id: room, activeId: session?.id });
  }
  for (const entry of entries || []) {
    const room = String(entry?.room_id || "");
    const start = epochIso(entry?.start_ts), end = epochIso(entry?.end_ts);
    if (!/^\d+$/.test(room) || !start || !end || end <= start) continue;
    rows.push(biliSession(room, start, entry.title, end, state?.rooms?.[room]?.last_streamer_name));
  }
  return { rows, rooms };
}

export function douyinHistory(events) {
  const pending = new Map(), seen = new Set(), result = [];
  const ordered = (events || []).filter(event => event?.id && time(event.timestamp) >= 0)
    .sort((a, b) => time(a.timestamp) - time(b.timestamp));
  for (const event of ordered) {
    if (seen.has(event.id)) continue;
    seen.add(event.id);
    const room = event.roomKey || event.anchorName || event.url;
    if (!room) continue;
    const stamp = new Date(event.timestamp).toISOString();
    const current = pending.get(room);
    if (event.type === "live_start") {
      if (current) result.push({ ...current, incomplete: true });
      pending.set(room, {
        id: "douyin-event:" + event.id, sourceId: "douyin_live", sourceName: event.sourceName || "抖音直播",
        roomKey: "douyin_live:" + room, title: event.detail || "", url: event.url || "",
        startedAt: stamp, endedAt: null, evidence: "douyin-monitor",
      });
    } else if (event.type === "live_end" && current && current.startedAt < stamp) {
      result.push({ ...current, endedAt: stamp });
      pending.delete(room);
    }
  }
  return [...result, ...pending.values()];
}

export function activityWindow(now) {
  const day = new Date(new Date(now).getTime() + 8 * 3600000).toISOString().slice(0, 10);
  const end = new Date(day + "T00:00:00Z");
  end.setUTCDate(end.getUTCDate() + 1);
  const start = new Date(end);
  const dayOfMonth = start.getUTCDate();
  start.setUTCFullYear(start.getUTCFullYear() - 1);
  if (start.getUTCDate() !== dayOfMonth) start.setUTCDate(0);
  const shift = date => new Date(date.getTime() - 8 * 3600000).toISOString();
  return { firstDay: start.toISOString().slice(0, 10), lastDay: day, since: shift(start), until: shift(end) };
}
