import { readFile, readdir, stat } from "node:fs/promises";
import path from "node:path";

async function json(file) {
  try { return JSON.parse(await readFile(file, "utf8")); }
  catch (error) { if (error.code === "ENOENT") return null; throw error; }
}

// Read metadata only; never launch ffprobe or walk the recording disk recursively.
export async function recordingDetails(services, id) {
  if (!["douyin_live", "bili_live"].includes(id) || !services[id]) {
    throw new Error("不支持的录制服务");
  }
  const source = services[id];
  const douyin = id === "douyin_live";
  const health = await json(source.healthPath || source.heartbeatPath);
  let enabled = null;
  let folder;
  if (douyin) {
    folder = path.join(path.dirname(source.healthPath), "recording_sessions");
    const ini = await readFile(path.join(path.dirname(source.configPath), "config.ini"), "utf8");
    const match = ini.match(/^只推送通知不录制\(是\/否\)\s*=\s*(是|否)/m);
    enabled = match ? match[1] === "否" : null;
  } else {
    const config = await json(source.configPath);
    folder = config?.record_dir ? path.join(config.record_dir, ".sessions") : null;
  }
  const rooms = Object.values(health?.room_states || {}).map(room => ({
    name: room.anchor_name || "", live: Boolean(room.active),
    recording: typeof room.recording === "boolean" ? room.recording : null,
    unavailable: Boolean(room.unrecordable),
  }));
  const entries = folder ? await readdir(folder).catch(error => {
    if (error.code === "ENOENT") return [];
    throw error;
  }) : [];
  const manifests = await Promise.all(entries.filter(name => name.endsWith(".json")).map(async name => {
    const file = path.join(folder, name);
    return { file, modified: (await stat(file)).mtimeMs };
  }));
  manifests.sort((a, b) => b.modified - a.modified);
  const sessions = await Promise.all(manifests.slice(0, 8).map(async ({ file }) => {
    const job = await json(file);
    if (!job) return null;
    const pattern = job.output_pattern;
    let files = [];
    let sources = [];
    const expectsOutput = douyin ? job.status === "completed" && job.package_requested :
      ["completed", "partial"].includes(job.package?.status);
    if (douyin && pattern) {
      const base = path.basename(pattern);
      const prefix = base.split("%")[0];
      const suffix = path.extname(base);
      const names = await readdir(path.dirname(pattern)).catch(() => []);
      files = names.filter(name => base.includes("%")
        ? name.startsWith(prefix) && name.endsWith(suffix) && /^\d+$/.test(name.slice(prefix.length, -suffix.length))
        : name === base).map(name => path.join(path.dirname(pattern), name));
      // Only a completed session can advertise a finalized MP4.
      if (expectsOutput) {
        sources = files;
        const stem = path.parse(base).name;
        const legacy = names.filter(name => base.includes("%")
          ? name.startsWith(prefix) && /_(?:完整|(?:异常中断_)?本段已打包)(?:_尾部恢复_最多裁去5秒)?\.mp4$/u.test(name)
          : name === stem + ".mp4" || name === stem + "_尾部恢复.mp4");
        files = job.output_path ? [job.output_path] : legacy.map(name => path.join(path.dirname(pattern), name));
      }
    } else {
      sources = (job.segments || []).map(item => item.path).filter(Boolean);
      files = job.package?.output_path ? [job.package.output_path] : expectsOutput ? [] : sources;
    }
    const present = async paths => (await Promise.all(paths.map(async filePath => {
      try {
        const info = await stat(filePath);
        return info.isFile() && info.size > 0 ? { path: filePath, bytes: info.size, modified: info.mtimeMs } : null;
      } catch { return null; }
    }))).filter(Boolean);
    let existing = await present(files);
    const outputMissing = Boolean(expectsOutput && !existing.length);
    if (outputMissing) existing = await present(sources);
    return {
      id: job.id || job.session_id,
      name: job.anchor_name || job.streamer_name || String(job.room_id || "直播"),
      title: job.title || "",
      outputMissing,
      status: !douyin && ["completed", "partial"].includes(job.package?.status) ? job.package.status : job.status,
      packageStatus: douyin ? (job.package_requested ? job.status : "") : job.package?.status || "",
      error: job.last_error || job.package?.error || "",
      startedAt: douyin ? new Date(job.created_at * 1000).toISOString() : job.started_at,
      endedAt: douyin ? (job.status === "recording" ? null : new Date((job.completed_at || job.updated_at) * 1000).toISOString()) : job.ended_at,
      bytes: existing.reduce((sum, item) => sum + item.bytes, 0),
      files: existing.map(item => item.path),
      lastWrite: existing.length ? Math.max(...existing.map(item => item.modified)) : null,
    };
  }));
  return { checkedAt: new Date().toISOString(), enabled, rooms, sessions: sessions.filter(Boolean) };
}
