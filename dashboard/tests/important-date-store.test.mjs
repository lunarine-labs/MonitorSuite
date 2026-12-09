import assert from "node:assert/strict";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { ImportantDateStore, parseImportantDateNote } from "../runtime/important-date-store.mjs";

test("parses free-form dates without changing the original note", () => {
  const note = "周末常播，喜欢深夜杂谈。\n示例主播生日是8月3日，提前两天提醒；10月9日是首播纪念日，每年提醒";
  const rules = parseImportantDateNote(note);
  assert.equal(rules.length, 2);
  assert.deepEqual(rules.map((rule) => ({
    label: rule.label,
    month: rule.month,
    day: rule.day,
    leadDays: rule.leadDays,
    repeat: rule.repeat,
  })), [
    { label: "示例主播生日", month: 8, day: 3, leadDays: 2, repeat: "yearly" },
    { label: "首播纪念日", month: 10, day: 9, leadDays: 0, repeat: "yearly" },
  ]);
  assert.equal(note.includes("喜欢深夜杂谈"), true);
});

test("requires a confident event keyword and respects note-only instructions", () => {
  assert.equal(parseImportantDateNote("8月3日可能有空").length, 0);
  const [disabled] = parseImportantDateNote("8月3日是生日，仅备注，不用提醒");
  assert.equal(disabled.enabled, false);
  const [once] = parseImportantDateNote("2026年8月10日有演出，提前一天提醒");
  assert.equal(once.repeat, "once");
  assert.equal(once.year, 2026);
  assert.equal(once.leadDays, 1);
});

test("returns a due reminder once until it is acknowledged", async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), "important-date-"));
  const filePath = path.join(root, "reminders.json");
  const now = new Date("2026-08-10T02:00:00.000Z");
  const store = new ImportantDateStore({ filePath, nowProvider: () => now });
  await store.init();
  const services = {
    bili_live: {
      targets: [{ key: "123456", title: "示例主播", data: { note: "8月12日是生日，提前两天提醒" } }],
    },
  };
  const first = store.payload(services, now);
  assert.equal(first.due.length, 1);
  assert.match(first.due[0].message, /还有 2 天/);
  await store.acknowledge(first.due[0].id);
  assert.equal(store.payload(services, now).due.length, 0);
  const saved = JSON.parse(await readFile(filePath, "utf8"));
  assert.ok(saved.acknowledged[first.due[0].id]);
  await rm(root, { recursive: true, force: true });
});
