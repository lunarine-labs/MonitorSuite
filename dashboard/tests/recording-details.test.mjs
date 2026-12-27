import test from "node:test";
import assert from "node:assert/strict";
import { mkdtemp, mkdir, writeFile, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { recordingDetails } from "../runtime/recording-details.mjs";

test("recording details distinguishes disabled capture and resolves finalized files", async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), "recording-details-"));
  try {
    const logs = path.join(root, "logs");
    const config = path.join(root, "config");
    const sessions = path.join(logs, "recording_sessions");
    await Promise.all([mkdir(sessions, { recursive: true }), mkdir(config)]);
    const output = path.join(root, "主播_2026_原题_完整.mp4");
    await Promise.all([
      writeFile(path.join(config, "config.ini"), "只推送通知不录制(是/否) = 是"),
      writeFile(path.join(logs, "health.json"), JSON.stringify({ room_states: { a: { anchor_name: "主播", active: true, recording: false } } })),
      writeFile(output, "media"),
      writeFile(path.join(sessions, "one.json"), JSON.stringify({ id: "one", status: "completed",
        output_pattern: path.join(root, "主播_2026_%03d.ts"), package_requested: true,
        created_at: 100, updated_at: 200 })),
    ]);
    const services = { douyin_live: { healthPath: path.join(logs, "health.json"), configPath: path.join(config, "URL_config.ini") } };
    const data = await recordingDetails(services, "douyin_live");
    assert.equal(data.enabled, false);
    assert.equal(data.rooms[0].live, true);
    assert.equal(data.rooms[0].recording, false);
    assert.deepEqual(data.sessions[0].files, [output]);
    assert.equal(data.sessions[0].bytes, 5);
    await assert.rejects(recordingDetails(services, "../../config"), /不支持/);
  } finally { await rm(root, { recursive: true, force: true }); }
});

test("resolve completed sessions including legacy and repaired labels, separate missing output from raw", async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), "recording-path-"));
  try {
    const folder = path.join(root, "recording_sessions");
    await mkdir(folder);
    const configPath = path.join(root, "config.ini");
    const healthPath = path.join(root, "health.json");
    await writeFile(configPath, "");
    await writeFile(healthPath, "{}");
    const job = { id: "one", status: "completed", output_pattern: path.join(root, "lab_%03d.ts"),
      package_requested: true, created_at: 1, updated_at: 2 };
    const check = async () => {
      await writeFile(path.join(folder, "one.json"), JSON.stringify(job));
      return (await recordingDetails({ douyin_live: { configPath, healthPath } }, "douyin_live")).sessions[0];
    };
    const raw = path.join(root, "lab_000.ts");
    await writeFile(raw, "raw");
    for (const suffix of ["本段已打包_弹幕版", "缺段_可用片段01", "本段已打包.partial"]) {
      await writeFile(path.join(root, "lab_" + suffix + ".mp4"), "skip");
    }
    assert.equal((await check()).outputMissing, true);
    assert.deepEqual((await check()).files, [raw]);
    for (const suffix of ["本段已打包", "异常中断_本段已打包", "本段已打包_尾部恢复_最多裁去5秒"]) {
      const output = path.join(root, "lab_name_" + suffix + ".mp4");
      await writeFile(output, "media");
      assert.deepEqual((await check()).files, [output]);
      await rm(output);
    }
    job.output_path = path.join(root, "renamed.mp4");
    await writeFile(job.output_path, "media");
    await writeFile(path.join(root, "lab_完整.mp4"), "old");
    assert.deepEqual((await check()).files, [job.output_path]);
    await rm(job.output_path);
    assert.equal((await check()).outputMissing, true);
    assert.deepEqual((await check()).files, [raw]);
  } finally { await rm(root, { recursive: true, force: true }); }
});
