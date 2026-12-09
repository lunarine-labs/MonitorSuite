import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { ActivityStore } from "../runtime/activity-store.mjs";
import { activityWindow, biliHistory, douyinHistory } from "../runtime/activity-sources.mjs";

test("migrates history, keeps both overlapping rooms, and replays without counting duplicates", async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), "live-history-"));
  const legacy = path.join(root, "activity.json");
  let store;
  try {
    const start = "2026-11-22T14:00:00.000Z", end = "2026-11-22T15:00:00.000Z";
    const sourceId = "bili_live";
    await writeFile(legacy, JSON.stringify({ sessions: [
      { id: "previous-site-poll", sourceId, startedAt: start, endedAt: end },
      { id: "simultaneous-third-room", sourceId, roomKey: "103", startedAt: start, endedAt: end },
      { id: "supplement", sourceId, startedAt: "2026-01-02T12:00:00Z", endedAt: "2026-01-02T13:00:00Z", manual: true },
      { id: "archived", sourceId, startedAt: "2025-02-12T13:00:00Z", endedAt: "2025-02-12T14:00:00Z" },
    ] }));
    store = await new ActivityStore(legacy).init();
    const entries = [101, 102].map(room_id => ({
      room_id, start_ts: Date.parse(start) / 1000, end_ts: Date.parse(end) / 1000,
    }));
    const active = biliHistory([], { rooms: { 101: {
      first_check_done: true, last_live_state: true, live_since: entries[0].start_ts,
    } } });
    store.syncEvidence(active.rows, { closedBiliRooms: active.rooms });
    assert.equal(store.list().find(row => row.roomKey === "101").endedAt, null);
    const { rows } = biliHistory(entries);
    store.syncEvidence(rows);
    store.syncEvidence(rows);
    assert.deepEqual(new Set(store.list().map(row => row.roomKey || row.id)),
                     new Set(["101", "102", "103", "supplement", "archived"]));
    store.close();
    store = undefined;
    store = await new ActivityStore(legacy).init();
    const range = activityWindow("2026-11-25T08:00:00+08:00");
    assert.equal(range.firstDay, "2025-11-26");
    assert.equal(range.lastDay, "2026-11-25");
    assert.equal(store.list(range).length, 4);
    assert.equal(store.list().find(row => row.roomKey === "101").endedAt, end);
    assert.equal(store.list().length, 5);
  } finally {
    store?.close();
    await rm(root, { recursive: true, force: true });
  }
});

test("replays independent Douyin room transitions from the script ledger", () => {
  const event = (id, roomKey, type, hour) => ({
    id, roomKey, type, timestamp: "2026-11-22T" + hour + ":00:00+08:00",
  });
  const start = event("a", "x", "live_start", "20");
  const rows = douyinHistory([
    event("c", "y", "live_start", "21"), event("b", "x", "live_end", "22"), start, start,
  ]);
  assert.equal(rows.length, 2);
  assert.equal(rows.find(row => row.roomKey === "douyin_live:x").endedAt, "2026-11-22T14:00:00.000Z");
  assert.equal(rows.find(row => row.roomKey === "douyin_live:y").endedAt, null);
});
