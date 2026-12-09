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
