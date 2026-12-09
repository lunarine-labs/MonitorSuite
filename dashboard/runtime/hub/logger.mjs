import { appendFile, mkdir, rename, stat as fsStat } from "node:fs/promises";
import path from "node:path";

const MAX_LOG_SIZE = 10 * 1024 * 1024; // 10 MB
let rotating = false;

async function rotateIfNeeded(logPath) {
  if (rotating) return;
  try {
    const info = await fsStat(logPath);
    if (info.size < MAX_LOG_SIZE) return;
    rotating = true;
    await rename(logPath, logPath.replace(/\.log$/, ".1.log")).catch(() => {});
  } catch { /* file may not exist yet */ } finally {
    rotating = false;
  }
}

// Minimal append-only logger: mirrors to console and to a log file so a public
// deployment keeps a durable trail of errors and lifecycle events.
export function createLogger(logPath) {
  let ready = logPath ? ensureDir(logPath) : Promise.resolve();

  function write(level, args) {
    const line = `${new Date().toISOString()} [${level}] ${args
      .map((a) => (a instanceof Error ? a.stack || a.message : typeof a === "string" ? a : JSON.stringify(a)))
      .join(" ")}`;
    if (level === "error") console.error(line);
    else if (level === "debug") console.debug(line);
    else console.log(line);
    if (logPath) {
      ready = ready
        .then(() => rotateIfNeeded(logPath))
        .then(() => appendFile(logPath, line + "\n"))
        .catch(() => {});
    }
  }

  return {
    log: (...a) => write("info", a),
    error: (...a) => write("error", a),
    debug: (...a) => write("debug", a),
  };
}

async function ensureDir(logPath) {
  try {
    await mkdir(path.dirname(logPath), { recursive: true });
  } catch {
    /* ignore */
  }
}
