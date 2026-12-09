import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { createLocalWebRuntime } from "../runtime/web-server.mjs";

test("serves production HTML together with its hashed client assets", async () => {
  const runtime = createLocalWebRuntime({ port: 0 });
  try {
    const baseUrl = await runtime.start();
    const page = await fetch(baseUrl + "/");
    assert.equal(page.status, 200);
    const html = await page.text();
    assert.match(html, /<title>MonitorSuite/);

    const assetPaths = [
      ...html.matchAll(/(?:src|href)="(\/assets\/[^"]+)"/g),
    ].map((match) => match[1]);
    assert.ok(assetPaths.length >= 2, "rendered page must reference client assets");
    for (const assetPath of new Set(assetPaths)) {
      const response = await fetch(baseUrl + assetPath);
      assert.equal(response.status, 200, assetPath);
      assert.ok(Number(response.headers.get("content-length")) > 0, assetPath);
    }

    // The loopback-only preview server exposes local media for the owner.
    // The production worker blocks these paths and serves approved users via Hub.
    assert.equal((await fetch(baseUrl + "/background-music.flac")).status, 200);
  } finally {
    await runtime.stop();
  }
});

test("revalidates static files and reports readable request errors", async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), "local-monitor-web-"));
  const assetPath = path.join(root, "fixture.txt");
  await writeFile(assetPath, "fixture");
  const errors = [];
  const runtime = createLocalWebRuntime({
    port: 0,
    clientRoot: root,
    workerPath: assetPath,
    logger: { error: (...args) => errors.push(args) },
    worker: { fetch: async (request) => {
      if (new URL(request.url).pathname === "/hub/failure") {
        throw new Error("internal fixture detail");
      }
      return new Response(await request.text());
    } },
  });
  try {
    const url = await runtime.start();
    const asset = await fetch(url + "/fixture.txt");
    const tag = asset.headers.get("etag");
    assert.ok(tag);
    assert.equal(await asset.text(), "fixture");

    const head = await fetch(url + "/fixture.txt", { method: "HEAD" });
    assert.equal(head.headers.get("content-length"), "7");
    assert.equal(head.headers.get("etag"), tag);
    assert.equal((await fetch(url + "/fixture.txt", {
      headers: { "If-None-Match": tag },
    })).status, 304);

    const normal = await fetch(url + "/hub/echo", { method: "POST", body: "ok" });
    assert.equal(await normal.text(), "ok");
    const tooLarge = Buffer.alloc(256 * 1024 + 1, "a");
    const oversized = await fetch(url + "/hub/echo", { method: "POST", body: tooLarge });
    assert.equal(oversized.status, 413);
    const streamed = await fetch(url + "/hub/echo", {
      method: "POST",
      duplex: "half",
      body: new ReadableStream({ start(controller) {
        controller.enqueue(tooLarge.subarray(0, 1024));
        controller.enqueue(tooLarge.subarray(1024));
        controller.close();
      } }),
    });
    assert.equal(streamed.status, 413);

    const broken = await fetch(url + "/hub/failure");
    assert.equal(broken.status, 500);
    assert.doesNotMatch(await broken.text(), /internal fixture detail/);
    assert.match(errors[0][1].message, /internal fixture detail/);
  } finally {
    await runtime.stop();
    await rm(root, { recursive: true, force: true });
  }
});
