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
    const forwarded = { headers: { "X-Forwarded-For": "192.0.2.1" }, redirect: "manual" };
    for (const route of ["/", "/v2", "/annual-story", "/hub"]) {
      const options = route === "/hub" ? forwarded : {};
      const page = await fetch(baseUrl + route, options);
      assert.equal(page.status, 200, route);
      const html = await page.text();
      if (route === "/") assert.match(html, /<title>MonitorSuite/);
      const assets = new Set(
        [...html.matchAll(/(?:src|href)="(\/_next\/static\/[^"]+)"/g)].map((match) => match[1]),
      );
      for (const extension of [".css", ".js"]) {
        assert.ok([...assets].some((asset) => asset.endsWith(extension)), route + " " + extension);
      }
      for (const assetPath of assets) {
        const response = await fetch(baseUrl + assetPath, { ...options, method: "HEAD" });
        assert.equal(response.status, 200, assetPath);
        assert.match(response.headers.get("content-type"), /text\/(?:css|javascript)/, assetPath);
        assert.match(response.headers.get("cache-control"), /immutable/, assetPath);
        assert.ok(Number(response.headers.get("content-length")) > 0, assetPath);
      }
    }
    for (const route of ["/", "/v2", "/_next/server", "/background-music.flac"]) {
      const response = await fetch(baseUrl + route, forwarded);
      assert.equal(response.status, 302, route);
      assert.equal(response.headers.get("location"), "/hub");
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
