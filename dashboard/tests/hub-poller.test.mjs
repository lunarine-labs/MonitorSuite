import assert from "node:assert/strict";
import test from "node:test";
import { HubStore } from "../runtime/hub/db.mjs";
import { MultiTenantPoller } from "../runtime/hub/poller.mjs";
import { encryptField, resetMasterKey } from "../runtime/hub/crypto.mjs";

process.env.HUB_SECRET = "isolated-poller-test-secret-0123456789";
resetMasterKey();
function setup() {
  const store = new HubStore(":memory:").init();
  const user = store.createUser({ email: "poll@example.test", passwordHash: "unused" });
  const target = store.addTarget(user.id, { kind: "live", key: "123", name: "测试" });
  const channel = store.addChannel(user.id, { type: "webhook", encConfig: encryptField("{}") });
  store.setState(target.id, { lastState: "OFF", lastKey: "" });
  return { store, user, target, channel };
}

test("Hub persists edge and per-channel jobs atomically; failed send survives next tick", async () => {
  const { store, user, target } = setup();
  try {
    let sends = 0;
    const poller = new MultiTenantPoller({ store, wait: async () => {},
      liveCheck: async () => ({ trustworthy: true, state: "LIVE", title: "开播" }),
      send: async () => ({ ok: ++sends > 1, detail: "test" }) });
    await poller.tick();
    assert.equal(store.getState(target.id).last_state, "LIVE");
    assert.equal(store.db.prepare("SELECT COUNT(*) n FROM delivery_outbox").get().n, 1);
    store.db.exec("UPDATE delivery_outbox SET available_at=0");
    await poller.tick();
    assert.equal(sends, 2);
    assert.equal(store.db.prepare("SELECT COUNT(*) n FROM delivery_outbox").get().n, 0);
    assert.equal(store.listDeliveries(user.id).filter(x => x.ok).length, 1);
  } finally { store.close(); }
});

test("Hub edge transaction rolls back state if outbox cannot be written", () => {
  const { store, user, target } = setup();
  try {
    store.db.exec("CREATE TRIGGER fail_queue BEFORE INSERT ON delivery_outbox BEGIN SELECT RAISE(ABORT,'test'); END");
    assert.throws(() => store.observeTarget(user.id, target, { lastState: "LIVE" }, "live_start", {}));
    assert.equal(store.getState(target.id).last_state, "OFF");
  } finally { store.close(); }
});

test("Hub cookie-less legacy dynamic targets expose an error and never silently pass", async () => {
  const { store, user } = setup();
  try {
    const target = store.addTarget(user.id, { kind: "dynamic", key: "456", name: "UP" });
    const poller = new MultiTenantPoller({ store, wait: async () => {},
      liveCheck: async () => ({ trustworthy: false }) });
    await poller.tick();
    assert.match(store.listTargets(user.id).find(x => x.id === target.id).poll_error, /Cookie/);
  } finally { store.close(); }
});

test("Hub queues every new dynamic from one poll and advances the cursor atomically", async () => {
  const { store, user } = setup();
  try {
    const target = store.addTarget(user.id, { kind: "dynamic", key: "456", name: "UP" });
    store.setState(target.id, { lastKey: "100" });
    const poller = new MultiTenantPoller({ store, dynamicCheck: async (_uid, _cookie, _keys, _signal, cursor) => ({
      trustworthy: true, entries: cursor === "100" ? [{ key: "101", title: "第一条" }, { key: "102", title: "第二条" }] : [],
    }) });
    store.db.exec("CREATE TRIGGER fail_dynamic BEFORE INSERT ON delivery_outbox BEGIN SELECT RAISE(ABORT,'test'); END");
    await assert.rejects(poller.processDynamic(user.id, target, "", {}, undefined));
    assert.equal(store.getState(target.id).last_key, "100");
    store.db.exec("DROP TRIGGER fail_dynamic");
    await poller.processDynamic(user.id, target, "", {}, undefined);
    await poller.processDynamic(user.id, target, "", {}, undefined);
    assert.equal(store.getState(target.id).last_key, "102");
    assert.equal(store.pendingDeliveries().length, 2);
  } finally { store.close(); }
});

test("Hub channels retry independently without re-sending successful channels", async () => {
  const { store, user, target } = setup();
  try {
    const extra = store.addChannel(user.id, { type: "ntfy", encConfig: encryptField("{}") });
    store.observeTarget(user.id, target, { lastState: "LIVE" }, "live_start", { title: "test" });
    const sent = [];
    const poller = new MultiTenantPoller({ store, send: async type => {
      sent.push(type); return { ok: type === "webhook", detail: "test" };
    } });
    await poller.flushDeliveries();
    assert.equal(store.pendingDeliveries().length, 0); // failed lane is in backoff
    store.db.exec("UPDATE delivery_outbox SET available_at=0");
    await poller.flushDeliveries();
    assert.equal(sent.filter(type => type === "webhook").length, 1);
    assert.equal(store.db.prepare("SELECT channel_id FROM delivery_outbox").get().channel_id, extra.id);
  } finally { store.close(); }
});

test("Hub slow user does not serialize all other users", async () => {
  const { store } = setup();
  let release;
  const slow = new Promise(resolve => { release = resolve; });
  let otherChecked;
  const other = new Promise(resolve => { otherChecked = resolve; });
  const second = store.createUser({ email: "second@example.test", passwordHash: "unused" });
  store.addTarget(second.id, { kind: "live", key: "456" });
  const poller = new MultiTenantPoller({ store, wait: async () => {}, liveCheck: async key => {
    if (key === "123") await slow;
    else otherChecked();
    return { trustworthy: true, state: "OFF" };
  } });
  const tick = poller.tick();
  try {
    await Promise.race([other, new Promise((_, reject) => {
      setTimeout(() => reject(new Error("other user was blocked")), 2000).unref();
    })]);
  } finally { release(); await tick; store.close(); }
});

test("Hub budget exhaustion rotates to remaining targets next tick", async t => {
  const { store, user } = setup();
  store.addTarget(user.id, { kind: "live", key: "789" });
  let clock = Date.now();
  t.mock.method(Date, "now", () => clock);
  const checked = [];
  const poller = new MultiTenantPoller({ store, intervalMs: 1000,
    wait: async () => { clock += 1100; }, liveCheck: async key => {
      checked.push(key); return { trustworthy: true, state: "OFF" };
    } });
  try {
    await poller.tick();
    assert.equal(checked.length, 1);
    await poller.tick();
    assert.equal(new Set(checked).size, 2);
  } finally { store.close(); }
});
