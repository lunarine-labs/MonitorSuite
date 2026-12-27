import assert from "node:assert/strict";
import test from "node:test";
import { subscribeMonitorEvents, enqueueNotice, matchesAck, reconcileSignals, storageEstimate } from "../app/monitor-events.ts";

test("shares the same event decoding, connection status and cleanup behavior", () => {
  const sources = [];
  globalThis.EventSource = class extends EventTarget {
    constructor(url) { super(); this.url = url; sources.push(this); }
    close() { this.closed = true; }
  };
  const seen = [];
  const handler = (name) => (value) => seen.push([name, value]);
  const stop = subscribeMonitorEvents("/api/events", {
    loadState: async () => {},
    state: handler("state"), control: handler("control"), timeline: handler("timeline"),
    timelineUpdate: handler("update"), acknowledge: handler("ack"), connected: handler("connected"),
  });
  try {
    const [source] = sources;
    assert.equal(source.url, "/api/events");
    source.dispatchEvent(new MessageEvent("state", { data: '{"version":1}' }));
    source.dispatchEvent(new MessageEvent("control", { data: "malformed" }));
    source.dispatchEvent(new MessageEvent("timeline-update", { data: '{"id":"t"}' }));
    source.dispatchEvent(new MessageEvent("notification-ack"));
    source.dispatchEvent(new MessageEvent("notification-ack", { data: '{"source":"app","eventId":"A"}' }));
    source.dispatchEvent(new MessageEvent("state", { data: "malformed" }));
    stop();
    source.dispatchEvent(new MessageEvent("state", { data: '{"version":2}' }));
    assert.equal(source.closed, true);
    assert.deepEqual(seen, [
      ["state", { version: 1 }], ["connected", true], ["update", { id: "t" }],
      ["ack", { source: "app", eventId: "A" }], ["connected", false],
    ]);
  } finally {
    stop();
    delete globalThis.EventSource;
  }
});

test("six signals survive ordinary backlog, single and bounded acknowledgements preserve later rows", () => {
  let queue = [];
  for (let index = 1; index <= 6; index++) {
    const item = { kind: "signal", eventId: "web" + index, relayEventId: "app" + index,
      receivedAt: new Date(index * 1000).toISOString() };
    queue = enqueueNotice(queue, item);
    queue = enqueueNotice(queue, item);
    queue = enqueueNotice(queue, { kind: "ordinary" });
  }
  assert.equal(queue.length, 11);
  const select = ack => queue.filter(row => matchesAck(row, ack)).map(row => row.eventId);
  assert.deepEqual(select({ source: "app", eventId: "app3" }), ["web3"]);
  assert.deepEqual(select({ source: "app", eventId: "*" }), []);
  assert.deepEqual(select({ source: "website", eventId: "*", occurredAt: new Date(2000).toISOString() }), ["web1", "web2"]);
  assert.deepEqual(select({}), []);
});

test("only superseded service warnings leave the visible queue on recovery", () => {
  const active = ["status:bl:WARN:t", "status:dy:WARN:t", "start:bl:123", "error:recording:bl"]
    .map(eventId => ({ kind: "signal", eventId }));
  const recovered = { type: "recovery", id: "status:bl:OK:t", sourceId: "bl" };
  const show = row => ({ kind: "signal", eventId: row.id });
  const next = reconcileSignals(active, [recovered], false, show, () => false);
  assert.deepEqual(next, active.slice(1));
  const live = { type: "live_start", id: "start:bl:123", sourceId: "bl" };
  assert.deepEqual(reconcileSignals(next, [live], true, show, () => false), [active[2]]);
});

test("recording space projection distinguishes capture from packaging and avoids idle estimates", () => {
  assert.equal(storageEstimate({ free_bytes: -1 }), "");
  assert.equal(storageEstimate(null), "");
  assert.match(storageEstimate({ capture_seconds_left: 7200, package_seconds_left: 0 }), /可录约 120 分钟.*打包空间不足/);
  assert.match(storageEstimate({ capture_seconds_left: 7200, package_seconds_left: 48 }), /预留打包后可录不足 1 分钟/);
});
