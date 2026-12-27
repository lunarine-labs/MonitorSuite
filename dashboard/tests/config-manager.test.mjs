import assert from "node:assert/strict";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import YAML from "yaml";
import { ConfigManager } from "../runtime/config-manager.mjs";

async function fixture(options = {}) {
  const root = await mkdtemp(path.join(os.tmpdir(), "local-monitor-center-"));
  const dynamicPath = path.join(root, "dynamic.yaml");
  const livePath = path.join(root, "live.json");
  const douyinPath = path.join(root, "urls.ini");
  await writeFile(
    dynamicPath,
    "interval: 600\nwatch_list:\n  - mid: \"100\"\n    name: 原目标\n    level: L1\n    keywords: []\n    exclude: []\n",
    "utf8",
  );
  await writeFile(
    livePath,
    JSON.stringify({ rooms: [200], no_auto_open_rooms: [] }, null, 2) + "\n",
    "utf8",
  );
  await writeFile(douyinPath, "https://live.douyin.com/300,主播: 测试\n", "utf8");
  const services = {
    bili_dynamic: {
      name: "B站动态",
      kind: "bili-dynamic",
      configPath: dynamicPath,
      requiresRestart: true,
    },
    bili_live: {
      name: "B站直播间",
      kind: "bili-live",
      configPath: livePath,
      requiresRestart: true,
    },
    douyin_live: {
      name: "抖音直播",
      kind: "douyin-live",
      configPath: douyinPath,
      requiresRestart: false,
    },
  };
  return {
    root,
    paths: { dynamicPath, livePath, douyinPath },
    manager: new ConfigManager({
      services,
      backupRoot: path.join(root, "backups"),
      ...options,
    }),
  };
}

test("concurrent previews from one revision commit at most one change", async () => {
  const item = await fixture();
  try {
    const previews = await Promise.all([51, 52].map(roomId => item.manager.previewChange({
      serviceId: "bili_live", action: "add", target: { roomId }
    })));
    const results = await Promise.allSettled(previews.map(p => item.manager.applyPreview(p.token)));
    assert.equal(results.filter(result => result.status === "fulfilled").length, 1);
    assert.equal((await item.manager.listBackups()).length, 1);
  } finally {
    await rm(item.root, { recursive: true, force: true });
  }
});

test("outside edit while backup is written wins over a stale preview", async () => {
  const item = await fixture();
  try {
    const preview = await item.manager.previewChange({ serviceId: "bili_live", action: "add", target: { roomId: 51 } });
    const original = item.manager.createBackup.bind(item.manager);
    const edit = JSON.stringify({ rooms: [333] });
    item.manager.createBackup = async (...args) => {
      const result = await original(...args);
      await writeFile(item.paths.livePath, edit);
      return result;
    };
    await assert.rejects(item.manager.applyPreview(preview.token), /其他程序修改/);
    assert.equal(await readFile(item.paths.livePath, "utf8"), edit);
  } finally { await rm(item.root, { recursive: true, force: true }); }
});

test("adds targets only after preview and writes a restorable backup", async () => {
  const item = await fixture();
  try {
    const preview = await item.manager.previewChange({
      serviceId: "bili_dynamic",
      action: "add",
      target: {
        mid: "101",
        name: "新目标",
        level: "L2",
        keywords: "开播,活动",
      },
    });
    assert.equal(preview.requiresRestart, true);
    const before = YAML.parse(await readFile(item.paths.dynamicPath, "utf8"));
    assert.equal(before.watch_list.length, 1, "preview must not write");

    const applied = await item.manager.applyPreview(preview.token);
    assert.equal(applied.ok, true);
    const after = YAML.parse(await readFile(item.paths.dynamicPath, "utf8"));
    assert.equal(after.watch_list.length, 2);
    assert.equal(after.watch_list[1].mid, "101");
    assert.deepEqual(after.watch_list[1].keywords, ["开播", "活动"]);

    const backups = await item.manager.listBackups();
    assert.equal(backups.length, 1);
    const restore = await item.manager.previewRestore({ backupId: backups[0].id });
    await item.manager.applyPreview(restore.token);
    const restored = YAML.parse(await readFile(item.paths.dynamicPath, "utf8"));
    assert.equal(restored.watch_list.length, 1);
  } finally {
    await rm(item.root, { recursive: true, force: true });
  }
});

test("enriches Bilibili live rooms with resolved streamer names", async () => {
  const item = await fixture({
    biliRoomResolver: async (roomId) => ({ name: `主播 ${roomId}`, avatarUrl: "https://example.test/avatar.jpg" }),
  });
  try {
    const listed = await item.manager.listTargets();
    assert.equal(listed.bili_live.targets[0].title, "主播 200");
    assert.equal(listed.bili_live.targets[0].data.streamerName, "主播 200");
  } finally {
    await rm(item.root, { recursive: true, force: true });
  }
});

test("updates target settings and persists local notes", async () => {
  const item = await fixture();
  try {
    const dynamicPreview = await item.manager.previewChange({
      serviceId: "bili_dynamic",
      action: "update",
      targetKey: "100",
      target: { name: "新名称", level: "L3", keywords: "活动", exclude: "转发", note: "重点关注" },
    });
    await item.manager.applyPreview(dynamicPreview.token);
    const dynamic = YAML.parse(await readFile(item.paths.dynamicPath, "utf8"));
    assert.equal(dynamic.watch_list[0].note, "重点关注");
    assert.equal(dynamic.watch_list[0].level, "L3");

    const livePreview = await item.manager.previewChange({
      serviceId: "bili_live",
      action: "update",
      targetKey: "200",
      target: { noAutoOpen: true, note: "周末常播" },
    });
    await item.manager.applyPreview(livePreview.token);
    const live = JSON.parse(await readFile(item.paths.livePath, "utf8"));
    assert.deepEqual(live.no_auto_open_rooms, [200]);
    assert.equal(live.room_notes["200"], "周末常播");

    const listedBefore = await item.manager.listTargets();
    const douyinTarget = listedBefore.douyin_live.targets[0];
    const douyinPreview = await item.manager.previewChange({
      serviceId: "douyin_live",
      action: "update",
      targetKey: douyinTarget.key,
      target: { url: "https://live.douyin.com/300", streamerName: "测试主播", note: "晚间关注，喜欢杂谈\n8月12日是生日，提前两天提醒" },
    });
    await item.manager.applyPreview(douyinPreview.token);
    const listedAfter = await item.manager.listTargets();
    assert.equal(listedAfter.douyin_live.targets[0].data.streamerName, "测试主播");
    assert.equal(listedAfter.douyin_live.targets[0].data.note, "晚间关注，喜欢杂谈\n8月12日是生日，提前两天提醒");
    const douyinConfig = await readFile(item.paths.douyinPath, "utf8");
    assert.match(douyinConfig, /^https:\/\/live\.douyin\.com\/300\/?\s*,主播: 测试主播$/m);
    assert.match(douyinConfig, /^# MONITOR-NOTE [a-f0-9]{16} [A-Za-z0-9_-]+$/m);
  } finally {
    await rm(item.root, { recursive: true, force: true });
  }
});

test("toggles bili-live per-room full recording via update action and exposes it", async () => {
  const item = await fixture();
  try {
    const listedBefore = await item.manager.listTargets();
    assert.equal(listedBefore.bili_live.targets[0].data.record, false);

    const preview = await item.manager.previewChange({
      serviceId: "bili_live",
      action: "update",
      targetKey: "200",
      target: { record: true },
    });
    assert.equal(preview.requiresRestart, true);
    const before = JSON.parse(await readFile(item.paths.livePath, "utf8"));
    assert.deepEqual(before.record_rooms ?? [], []);

    await item.manager.applyPreview(preview.token);
    const after = JSON.parse(await readFile(item.paths.livePath, "utf8"));
    assert.deepEqual(after.record_rooms, [200]);

    const listedAfter = await item.manager.listTargets();
    assert.equal(listedAfter.bili_live.targets[0].data.record, true);
  } finally {
    await rm(item.root, { recursive: true, force: true });
  }
});

test("toggles global bili-live recording and defaults new rooms to recording", async () => {
  const item = await fixture();
  try {
    const enable = await item.manager.previewChange({
      serviceId: "bili_live",
      action: "record-all",
      enabled: true,
    });
    await item.manager.applyPreview(enable.token);
    let config = JSON.parse(await readFile(item.paths.livePath, "utf8"));
    assert.equal(config.record_all_rooms, true);
    assert.deepEqual(config.record_rooms, [200]);
    let listed = await item.manager.listTargets();
    assert.equal(listed.bili_live.recordAll, true);
    assert.equal(listed.bili_live.targets[0].data.record, true);

    const add = await item.manager.previewChange({
      serviceId: "bili_live",
      action: "add",
      target: { roomId: 201 },
    });
    await item.manager.applyPreview(add.token);
    config = JSON.parse(await readFile(item.paths.livePath, "utf8"));
    assert.deepEqual(config.record_rooms, [200, 201]);

    const disable = await item.manager.previewChange({
      serviceId: "bili_live",
      action: "record-all",
      enabled: false,
    });
    await item.manager.applyPreview(disable.token);
    config = JSON.parse(await readFile(item.paths.livePath, "utf8"));
    assert.equal(config.record_all_rooms, false);
    assert.deepEqual(config.record_rooms, []);
    listed = await item.manager.listTargets();
    assert.equal(listed.bili_live.recordAll, false);
  } finally {
    await rm(item.root, { recursive: true, force: true });
  }
});

test("supports live rooms and douyin URLs without exposing arbitrary files", async () => {
  const item = await fixture();
  try {
    const livePreview = await item.manager.previewChange({
      serviceId: "bili_live",
      action: "add",
      target: { roomId: "201", noAutoOpen: true },
    });
    await item.manager.applyPreview(livePreview.token);
    const live = JSON.parse(await readFile(item.paths.livePath, "utf8"));
    assert.deepEqual(live.rooms, [200, 201]);
    assert.deepEqual(live.no_auto_open_rooms, [201]);

    const douyinPreview = await item.manager.previewChange({
      serviceId: "douyin_live",
      action: "add",
      target: { url: "https://live.douyin.com/301" },
    });
    assert.equal(douyinPreview.requiresRestart, false);
    await item.manager.applyPreview(douyinPreview.token);
    const urls = await readFile(item.paths.douyinPath, "utf8");
    assert.match(urls, /live\.douyin\.com\/301/);

    const listed = await item.manager.listTargets();
    assert.match(listed.douyin_live.targets[0].subtitle, /主播: 测试/);

    await assert.rejects(
      item.manager.previewChange({
        serviceId: "douyin_live",
        action: "add",
        target: { url: "https://live.douyin.com/300" },
      }),
      /已经存在/,
    );
    await assert.rejects(
      item.manager.previewChange({
        serviceId: "douyin_live",
        action: "add",
        target: { url: "https://example.com/not-douyin" },
      }),
      /只允许抖音域名/,
    );
    await assert.rejects(
      item.manager.previewChange({
        serviceId: "bili_dynamic",
        action: "add",
        target: { mid: "102", name: "坏等级", level: "admin" },
      }),
      /等级只允许/,
    );
    await assert.rejects(
      item.manager.previewRestore({ backupId: ".." }),
      /备份编号无效/,
    );

    await assert.rejects(
      item.manager.previewChange({
        serviceId: "../../Windows",
        action: "remove",
        targetKey: "anything",
      }),
      /未知的监控服务/,
    );
  } finally {
    await rm(item.root, { recursive: true, force: true });
  }
});

test("rejects stale previews instead of overwriting external edits", async () => {
  const item = await fixture();
  try {
    const preview = await item.manager.previewChange({
      serviceId: "bili_live",
      action: "add",
      target: { roomId: "202" },
    });
    await writeFile(
      item.paths.livePath,
      JSON.stringify({ rooms: [200, 999], no_auto_open_rooms: [] }, null, 2) + "\n",
      "utf8",
    );
    await assert.rejects(
      item.manager.applyPreview(preview.token),
      /已被其他程序修改/,
    );
  } finally {
    await rm(item.root, { recursive: true, force: true });
  }
});


test("keeps the most recent ten automatic snapshots for a config file", async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), "snapshot-retention-"));
  try {
    let tick = 0;
    const manager = new ConfigManager({ backupRoot: root, services: {},
      now: () => new Date(Date.UTC(2026, 0, 1, 0, 0, tick++)) });
    for (let index = 0; index < 12; index++) {
      await manager.createBackup({ serviceId: "fixture", sourcePath: path.join(root, "config.json"),
        content: String(index), operation: "edit", beforeHash: "", afterHash: "" });
    }
    const backups = await manager.listBackups();
    assert.equal(backups.length, 10);
    assert.equal((await manager.readBackup(backups[0].id)).content, "11");
    assert.equal((await manager.readBackup(backups.at(-1).id)).content, "2");
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});
