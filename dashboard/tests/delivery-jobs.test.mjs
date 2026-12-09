import assert from "node:assert/strict";
import test from "node:test";
import { DatabaseSync } from "node:sqlite";
import { mkdtempSync, rmSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { readDeliveryJobs, retryDelivery } from "../runtime/delivery-jobs.mjs";

function fixture() {
  const root = mkdtempSync(path.join(os.tmpdir(), "delivery-jobs-"));
  const file = path.join(root, "outbox.db");
  const db = new DatabaseSync(file);
  db.exec(`CREATE TABLE relay_outbox (event_id TEXT PRIMARY KEY,payload_json TEXT,status TEXT,
    attempts INTEGER,available_at REAL,last_error TEXT,created_at REAL,delivered_at REAL);
    INSERT INTO relay_outbox VALUES ('stopped','{"title":"测试提醒"}','pending',12,50,'https://secret.example/token',10,NULL);
    INSERT INTO relay_outbox VALUES ('sent','{}','delivered',0,0,'',10,11);`);
  return { db, queues: [{ id: "douyin_feishu", name: "抖音飞书", file, maxAttempts: 12 }],
    cleanup: () => { db.close(); rmSync(root, { recursive: true, force: true }); } };
}

test("stopped notices remain visible with sanitized errors; manual retry does not change recipient payload", () => {
  const { db, queues, cleanup } = fixture();
  try {
    const { jobs } = readDeliveryJobs(queues, 100);
    assert.equal(jobs.length, 1);
    assert.equal(jobs[0].manualOnly, true);
    assert.doesNotMatch(jobs[0].error, /secret.example/);
    retryDelivery(queues, { queue: queues[0].id, id: jobs[0].id, attempts: 12, createdAt: 10 }, 100);
    const row = db.prepare("SELECT * FROM relay_outbox WHERE event_id='stopped'").get();
    assert.equal(row.attempts, 0);
    assert.equal(row.available_at, 0);
    assert.equal(row.payload_json, '{"title":"测试提醒"}');
    assert.equal(row.status, "pending");
  } finally { cleanup(); }
});

test("delivered records, stale revisions and arbitrary queue names cannot be retried", () => {
  const { queues, cleanup } = fixture();
  try {
    assert.throws(() => retryDelivery(queues, { queue: queues[0].id, id: "sent", attempts: 0, createdAt: 10 }));
    assert.throws(() => retryDelivery(queues, { queue: queues[0].id, id: "stopped", attempts: 11, createdAt: 10 }));
    assert.throws(() => retryDelivery(queues, { queue: "../../anything", id: "stopped" }));
  } finally { cleanup(); }
});
