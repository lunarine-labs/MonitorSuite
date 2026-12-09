import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { ActivityStore } from "../runtime/activity-store.mjs";
import { AnnualReportStore, buildAnnualReport } from "../runtime/annual-report-store.mjs";

test("builds annual totals in Asia/Shanghai and splits a cross-year session", () => {
  const session = {
    id: "cross-year",
    sourceId: "bili_live",
    sourceName: "B站直播",
    startedAt: "2026-12-31T15:30:00.000Z",
    endedAt: "2026-12-31T16:30:00.000Z",
  };
  const dynamics = [{
    id: "dynamic:1",
    sourceName: "示例主播",
    title: "年度动态",
    detail: "投稿视频",
    timestamp: "2026-07-16T12:40:37.000Z",
    url: "https://t.bilibili.com/1",
  }];

  const report2026 = buildAnnualReport({ year: 2026, sessions: [session], dynamics, final: true, now: "2027-01-01T00:00:00.000Z" });
  assert.equal(report2026.stats.liveSessions, 1);
  assert.equal(report2026.stats.totalLiveSeconds, 1800);
  assert.equal(report2026.stats.dynamicCount, 1);
  assert.equal(report2026.stats.activeDays, 1);

  const report2027 = buildAnnualReport({ year: 2027, sessions: [session], dynamics: [], final: false, now: "2027-01-02T00:00:00.000Z" });
  assert.equal(report2027.stats.liveSessions, 0);
  assert.equal(report2027.stats.totalLiveSeconds, 1800);
});

test("counts a verified start without treating later round playback as live time", () => {
  const report = buildAnnualReport({ year: 2026, dynamics: [], now: "2026-11-25T00:00:00Z",
    sessions: [{ id: "round", sourceId: "bili_live", sourceName: "B站直播",
      startedAt: "2026-07-31T12:03:00Z", endedAt: null, round: true }] });
  assert.equal(report.stats.liveSessions, 1);
  assert.equal(report.stats.totalLiveSeconds, 0);
  assert.equal(report.stats.longestSession, null);
});

test("imports legacy sessions once and persists a single annual notification", async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), "annual-report-"));
  let activityStore;
  try {
    activityStore = await new ActivityStore(path.join(root, "activity.json")).init();
    const legacy = {
      sessions: [{
        startedAt: "2026-06-01T02:00:00.000Z",
        endedAt: "2026-06-01T03:15:00.000Z",
        sources: ["B站直播"],
      }],
    };
    const firstImport = await activityStore.importLegacy(legacy);
    const secondImport = await activityStore.importLegacy(legacy);
    assert.equal(firstImport.imported, 1);
    assert.equal(secondImport.imported, 0);

    const reports = await new AnnualReportStore({
      directory: path.join(root, "annual"),
      activityStore,
      dynamicReader: async () => [],
      dynamicYearsReader: async () => [],
    }).init();
    const finalized = await reports.maybeFinalize(new Date("2027-01-02T00:00:00.000Z"));
    assert.equal(finalized.length, 1);
    assert.equal(finalized[0].year, 2026);
    assert.equal(finalized[0].pendingNotification, true);

    await reports.acknowledge(2026);
    const index = await reports.list(new Date("2027-01-02T00:00:00.000Z"));
    assert.equal(index.pendingYear, null);
    assert.equal(index.reports.find((report) => report.year === 2026).pendingNotification, false);
  } finally {
    activityStore?.close();
    await rm(root, { recursive: true, force: true });
  }
});
