import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { build } from 'esbuild';
import { Miniflare } from 'miniflare';

test('offline and recovery are durable together with the device state; a retried ACK is idempotent', async () => {
  const bundled = await build({ entryPoints: [fileURLToPath(new URL('../src/index.ts', import.meta.url))],
    bundle: true, external: ['cloudflare:workers'], format: 'esm', write: false });
  const mf = new Miniflare({ workers: [{ config: { name: 'robin-fixture',
    manifest: { mainModule: 'index.mjs', modules: { 'index.mjs': { type: 'esm', contents: bundled.outputFiles[0].text } } },
    compatibilityDate: '2026-08-11',
    exports: { RecipientHub: { type: 'durable-object', storage: 'sqlite' } },
    env: {
      DB: { type: 'd1', id: 'device-event-fixture' },
      RECIPIENTS: { type: 'durable-object', worker: 'robin-fixture', exportName: 'RecipientHub' },
      APP_TOKEN: { type: 'text', value: 'app-fixture' }, INGEST_TOKEN: { type: 'text', value: 'ingest-fixture' },
    },
  } }] });
  try {
    const db = await mf.getD1Database('DB');
    for (const name of ['0001_events', '0002_devices_commands', '0003_notification_state', '0004_event_broadcast']) {
      const sql = await readFile(new URL(`../migrations/${name}.sql`, import.meta.url), 'utf8');
      for (const statement of sql.split(';').map(value => value.trim()).filter(Boolean)) await db.prepare(statement).run();
    }
    const request = (pathname, body, token = 'app-fixture') => mf.dispatchFetch('http://localhost' + pathname, {
      headers: { authorization: `Bearer ${token}`, 'content-type': 'application/json' },
      ...(body ? { method: 'POST', body: JSON.stringify(body) } : {}),
    });
    const heartbeat = () => request('/v1/devices/test-pc/heartbeat', { displayName: 'Test PC' }, 'ingest-fixture');
    assert.equal((await heartbeat()).status, 200);
    await db.prepare("UPDATE devices SET last_seen_at='2020-01-01T00:00:00.000Z'").run();
    const worker = await mf.getWorker();
    await db.prepare("CREATE TRIGGER fail_event BEFORE INSERT ON events BEGIN SELECT RAISE(ABORT,'fixture write failure'); END").run();
    try { await worker.scheduled({ cron: '* * * * *' }); } catch { /* transaction rolled back */ }
    assert.equal((await db.prepare('SELECT * FROM devices').first()).offline_alerted_at, null);
    assert.equal((await db.prepare('SELECT COUNT(*) n FROM events').first()).n, 0);
    await db.prepare('DROP TRIGGER fail_event').run();
    await worker.scheduled({ cron: '* * * * *' });
    await worker.scheduled({ cron: '* * * * *' });
    assert.ok((await db.prepare('SELECT * FROM devices').first()).offline_alerted_at);
    assert.equal((await heartbeat()).status, 200);
    assert.equal((await db.prepare('SELECT * FROM devices').first()).offline_alerted_at, null);
    const { events } = await (await request('/v1/events?unread=1')).json();
    assert.deepEqual(events.map(event => event.type).sort(), ['device_offline', 'device_recovered']);
    const eventId = events[0].id;
    const first = await (await request('/v1/notifications/acknowledge', { eventId, source: 'app' })).json();
    const second = await (await request('/v1/notifications/acknowledge', { eventId, source: 'app' })).json();
    assert.ok(first.actionId);
    assert.equal(second.actionId, undefined);
    const unread = await (await request('/v1/events?unread=1&activeId=' + encodeURIComponent(eventId))).json();
    assert.equal(unread.activeAcknowledged, true);
    assert.equal(unread.events.length, 1);
    const cutoff = "2025-01-01T00:00:00.000Z";
    const ack = () => request("/v1/notifications/acknowledge-through",
      { eventId: "*", source: "website", through: cutoff }, "ingest-fixture");
    assert.equal((await (await ack()).json()).actionId, undefined);
    assert.equal((await (await request("/v1/events?unread=1")).json()).events.length, 1);
    await db.prepare("UPDATE events SET received_at=? WHERE acknowledged_at IS NULL").bind(cutoff).run();
    const later = await request("/v1/events", { id: "later", type: "test", source: "fixture",
      title: "After the cutoff", occurredAt: new Date().toISOString() }, "ingest-fixture");
    assert.ok(later.ok);
    assert.equal((await (await ack()).json()).acknowledged, true);
    const lastAction = await (await request("/v1/notifications/state")).json();
    assert.equal(lastAction.state.eventId, unread.events[0].id);
    assert.equal((await (await ack()).json()).acknowledged, true);
    const remaining = await (await request("/v1/events?unread=1")).json();
    assert.deepEqual(remaining.events.map(event => event.id), ["later"]);
  } finally { await mf.dispose(); }
});


test("an unconfirmed event broadcast is retried and request boundaries hold", async () => {
  const bundled = await build({ entryPoints: [fileURLToPath(new URL('../src/index.ts', import.meta.url))],
    bundle: true, external: ['cloudflare:workers'], format: 'esm', write: false });
  const code = bundled.outputFiles[0].text + `
    export class FixtureHub extends RecipientHub {
      async fetch(request) {
        if (request.headers.get('x-persisted-event') === 'disconnected' &&
            !(await this.ctx.storage.get('disconnected-once'))) {
          await this.ctx.storage.put('disconnected-once', true);
          throw new Error('fixture disconnected');
        }
        if (request.headers.get('x-persisted-event') &&
            !(await this.ctx.storage.get('failed-once'))) {
          await this.ctx.storage.put('failed-once', true);
          return new Response('fixture transient failure', { status: 503 });
        }
        return super.fetch(request);
      }
    }
  `;
  const mf = new Miniflare({ workers: [{ config: { name: 'robin-retry-fixture',
    manifest: { mainModule: 'index.mjs', modules: { 'index.mjs': { type: 'esm', contents: code } } },
    compatibilityDate: '2026-08-11',
    exports: { FixtureHub: { type: 'durable-object', storage: 'sqlite' } },
    env: {
      DB: { type: 'd1', id: 'retry-event-fixture' },
      RECIPIENTS: { type: 'durable-object', worker: 'robin-retry-fixture', exportName: 'FixtureHub' },
      APP_TOKEN: { type: 'text', value: 'app-fixture' }, INGEST_TOKEN: { type: 'text', value: 'ingest-fixture' },
    },
  } }] });
  try {
    const db = await mf.getD1Database('DB');
    for (const name of ['0001_events', '0002_devices_commands', '0003_notification_state', '0004_event_broadcast']) {
      const sql = await readFile(new URL(`../migrations/${name}.sql`, import.meta.url), 'utf8');
      for (const statement of sql.split(';').map(value => value.trim()).filter(Boolean)) await db.prepare(statement).run();
    }
    const post = (pathname, input) => mf.dispatchFetch('http://localhost' + pathname, {
      method: 'POST', body: JSON.stringify(input),
      headers: { authorization: 'Bearer ingest-fixture', 'content-type': 'application/json' },
    });
    const event = { id: 'retry-fixture', type: 'test', source: 'fixture',
      title: 'Retry', occurredAt: new Date().toISOString() };
    const unavailable = await post('/v1/events', event);
    assert.equal(unavailable.status, 503);
    assert.deepEqual(await unavailable.json(), { error: 'broadcast_unavailable' });
    assert.equal((await db.prepare('SELECT broadcast_at FROM events').first()).broadcast_at, null);
    assert.equal((await post('/v1/events', event)).status, 200);
    const delivered = (await db.prepare('SELECT broadcast_at FROM events').first()).broadcast_at;
    assert.ok(delivered);
    assert.equal((await post('/v1/events', event)).status, 200);
    assert.equal((await db.prepare('SELECT broadcast_at FROM events').first()).broadcast_at, delivered);
    const disconnected = { ...event, id: 'disconnected' };
    const interrupted = await post('/v1/events', disconnected);
    assert.equal(interrupted.status, 503);
    assert.deepEqual(await interrupted.json(), { error: 'broadcast_unavailable' });
    const retry = await post('/v1/events', disconnected);
    assert.equal(retry.status, 200);
    assert.ok((await retry.json()).duplicate);
    const stored = await db.prepare("SELECT broadcast_at FROM events WHERE id = 'disconnected'").all();
    assert.equal(stored.results.length, 1);
    assert.ok(stored.results[0].broadcast_at);

    assert.equal((await post('/v1/events', { ...event, payload: { x: 'x'.repeat(65536) } })).status, 413);
    assert.equal((await post('/v1/devices/%ZZ/heartbeat', {})).status, 400);
  } finally { await mf.dispose(); }
});
