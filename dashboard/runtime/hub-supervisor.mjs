import { spawn } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createLogger } from "./hub/logger.mjs";

// Keeps hub-server.mjs alive: restarts it on crash with exponential backoff,
// and resets the backoff once the process has stayed up long enough. Use this
// as the entry point on the server (or wrap it in a Windows scheduled task).
const dir = path.dirname(fileURLToPath(import.meta.url));
const target = path.join(dir, "hub-server.mjs");
const logger = createLogger(path.join(dir, "..", "var", "hub", "supervisor.log"));

const MAX_BACKOFF_MS = 30000;
const STABLE_MS = 60000;

if (!process.env.HUB_SECRET) {
  console.error("拒绝启动：必须设置环境变量 HUB_SECRET（≥ 16 位强随机）。");
  process.exit(1);
}

let restarts = 0;
let stopping = false;
let current = null;

function backoff() {
  return Math.min(MAX_BACKOFF_MS, 1000 * 2 ** Math.min(restarts, 5));
}

function launch() {
  const startedAt = Date.now();
  current = spawn(process.execPath, [target], { stdio: "inherit", env: process.env });
  logger.log(`hub-server started pid=${current.pid}`);

  current.on("exit", (code, signal) => {
    if (stopping) return;
    if (Date.now() - startedAt > STABLE_MS) restarts = 0; // it ran fine; forget past crashes
    const delay = backoff();
    restarts += 1;
    logger.error(`hub-server exited (code=${code} signal=${signal}); restarting in ${delay}ms [#${restarts}]`);
    setTimeout(launch, delay);
  });
  current.on("error", (error) => logger.error("failed to spawn hub-server:", error));
}

launch();

const shutdown = () => {
  stopping = true;
  current?.kill();
  process.exit(0);
};
process.on("SIGINT", shutdown);
process.on("SIGTERM", shutdown);
