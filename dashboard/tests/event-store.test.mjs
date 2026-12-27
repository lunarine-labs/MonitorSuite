import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import { TimelineStore } from "../runtime/event-store.mjs";

test("identical input can commit after a temporary disk error", async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), "timeline-retry-"));
  try {
    const store = await new TimelineStore(path.join(root, "timeline.json")).init();
    const write = store.writeToDisk.bind(store);
    const batch = { events: [{ id: "test" }], observations: { active: true } };
    store.writeToDisk = async () => { throw new Error("disk error"); };
    await assert.rejects(store.apply(batch));
    assert.equal(store.observation("active"), undefined);
    store.writeToDisk = write;
    assert.equal((await store.apply(batch)).added.length, 1);
    assert.equal((await new TimelineStore(store.filePath).init()).list().length, 1);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

test("timeline store updates delivery trace without adding a duplicate event", async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), "timeline-store-"));
  try {
    const store = await new TimelineStore(path.join(root, "timeline.json")).init();
    const pending = {
      id: "dynamic:1",
      type: "dynamic",
      timestamp: "2026-08-09T00:00:00.000Z",
      deliveryTrace: { status: "pending", deliveredAt: null },
    };
    const first = await store.apply({ events: [pending] });
    assert.equal(first.added.length, 1);
    assert.equal(first.updated.length, 0);

    const delivered = {
      ...pending,
      deliveryTrace: { status: "delivered", deliveredAt: "2026-08-09T00:01:00.000Z" },
    };
    const second = await store.apply({ updates: [delivered] });
    assert.equal(second.added.length, 0);
    assert.equal(second.updated.length, 1);
    assert.equal(store.list()[0].deliveryTrace.status, "delivered");
    assert.equal(store.list().length, 1);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

test("only unacknowledged signals replay after restart even if phone won the race", async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), "timeline-ack-"));
  try {
    const store = await new TimelineStore(path.join(root, "timeline.json")).init();
    const live = id => ({ id: "local-" + id, relayEventId: "phone-" + id, type: "live_start" });
    await store.apply({ events: [live("old")] });
    const early = { eventId: "phone-C", source: "app" };
    await store.apply({ ack: early });
    const { signals } = await store.apply({ notify: true, events: [live("A"), live("B"), live("C")] });
    assert.deepEqual(signals.map(x => x.id), ["local-A", "local-B"]);
    await store.apply({ ack: { eventId: "phone-A", source: "app" } });
    const restored = await new TimelineStore(store.filePath).init();
    assert.deepEqual(restored.unread().map(x => x.id), ["local-B"]);
    const through = restored.unread()[0].receivedAt;
    await restored.apply({ ack: { eventId: "*", source: "website", occurredAt: through } });
    assert.deepEqual(restored.unread(), []);
    assert.equal(restored.list().length, 4);
  } finally { await rm(root, { recursive: true, force: true }); }
});

test("recovery retires a stale status but leaves other warnings and live events pending beyond the history window", async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), "timeline-status-"));
  try {
    const store = await new TimelineStore(path.join(root, "timeline.json")).init();
    const status = (sourceId, type) => ({ type, sourceId, id: "status:" + sourceId + ":" + type + ":1", timestamp: "2024" });
    const warning = status("dy", "warning");
    const media = { type: "warning", sourceId: "bl", id: "rec-error", timestamp: "2024" };
    const live = { type: "live_start", sourceId: "bl", id: "start", timestamp: "2024" };
    await store.apply({ notify: true, events: [status("bl", "warning"), warning, media, live] });
    await store.apply({ notify: true, events: [status("bl", "recovery")] });
    assert.equal(store.list().length, 5);
    await store.apply({ events: Array.from({ length: 5000 }, (_, n) => ({ id: "later" + n, timestamp: "2025" })) });
    const restored = await new TimelineStore(store.filePath).init();
    assert.deepEqual(restored.unread().map(row => row.id), [warning.id, media.id, live.id]);
    await restored.apply({ ack: { source: "website", eventId: "*", occurredAt: new Date().toISOString() } });
    assert.equal(restored.list().length, 5000);
    assert.equal(restored.unread().length, 0);
  } finally { await rm(root, { recursive: true, force: true }); }
});
