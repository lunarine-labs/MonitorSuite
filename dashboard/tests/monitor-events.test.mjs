import assert from "node:assert/strict";
import test from "node:test";
import { subscribeMonitorEvents } from "../app/monitor-events.ts";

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
  const [source] = sources;
  try {
    assert.equal(source.url, "/api/events");
    source.dispatchEvent(new MessageEvent("state", { data: '{"version":1}' }));
    source.dispatchEvent(new MessageEvent("control", { data: "malformed" }));
    source.dispatchEvent(new MessageEvent("timeline-update", { data: '{"id":"t"}' }));
    source.dispatchEvent(new MessageEvent("notification-ack"));
    source.dispatchEvent(new MessageEvent("state", { data: "malformed" }));
    stop();
    source.dispatchEvent(new MessageEvent("state", { data: '{"version":2}' }));
    assert.equal(source.closed, true);
    assert.deepEqual(seen, [
      ["state", { version: 1 }], ["connected", true], ["update", { id: "t" }],
      ["ack", undefined], ["connected", false],
    ]);
  } finally {
    stop();
    delete globalThis.EventSource;
  }
});
