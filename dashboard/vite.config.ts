import vinext from "vinext";
import { defineConfig } from "vite";
import hostingConfig from "./.openai/hosting.json" with { type: "json" };
import { sites } from "./build/sites-vite-plugin.ts";

const SITE_CREATOR_PLACEHOLDER_DATABASE_ID =
  "00000000-0000-4000-8000-000000000000";

const { d1, r2 }: { d1: string | null; r2: string | null } = hostingConfig;

// macOS Seatbelt blocks FSEvents, so Codex previews need polling for HMR.
const isCodexSeatbeltSandbox = process.env.CODEX_SANDBOX === "seatbelt";

const localBindings = {
  ...(d1 ? {
    [d1]: {
      type: "d1" as const,
      name: "local-monitor-center-d1",
      id: SITE_CREATOR_PLACEHOLDER_DATABASE_ID,
    },
  } : {}),
  ...(r2 ? {
    [r2]: { type: "r2" as const, name: "local-monitor-center-r2" },
  } : {}),
};

export default defineConfig(async ({ mode }) => {
  // The Windows server loads a Node bundle. Worker output imports
  // cloudflare: modules that Node cannot load and lives outside dist/.
  const server = isCodexSeatbeltSandbox
    ? { watch: { useFsEvents: false, usePolling: true } }
    : undefined;
  if (mode !== "worker") {
    // Server chunks can otherwise include every route name, exceeding the
    // Windows path limit during staging or installation in a nested folder.
    const serverBuild = {
      rolldownOptions: { output: { chunkFileNames: "_next/static/[hash].js" } },
    };
    return {
      server,
      environments: { rsc: { build: serverBuild }, ssr: { build: serverBuild } },
      plugins: [vinext(), sites()],
    };
  }
  // Keep Wrangler and Miniflare state project-local. These are non-secret tool
  // settings; application environment belongs in ignored `.env*` files.
  process.env.WRANGLER_WRITE_LOGS ??= "false";
  process.env.WRANGLER_LOG_PATH ??= ".wrangler/logs";
  process.env.MINIFLARE_REGISTRY_PATH ??= ".wrangler/registry";

  // Wrangler snapshots its log path while the Cloudflare plugin is imported.
  const { cloudflare } = await import("@cloudflare/vite-plugin");

  return {
    server,
    plugins: [
      vinext(),
      sites(),
      cloudflare({
        viteEnvironment: { name: "rsc", childEnvironments: ["ssr"] },
        config: (config) => ({
          ...config,
          worker: {
            ...config.worker,
            entrypoint: "./worker/index.ts",
            compatibilityFlags: ["nodejs_compat"],
            env: { ...config.worker.env, ...localBindings },
          },
        }),
      }),
    ],
  };
});
