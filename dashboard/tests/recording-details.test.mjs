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
