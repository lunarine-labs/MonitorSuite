import assert from "node:assert/strict";
import test from "node:test";
import { monitorImageUrl } from "../app/monitor-image-url.ts";

test("only Bilibili hosts get a thumbnail suffix and query parameters are preserved", () => {
  const thumbnail = "90w_90h.webp";
  assert.equal(
    monitorImageUrl("https://i0.hdslb.com/face.png?size=@original", thumbnail),
    "https://i0.hdslb.com/face.png@90w_90h.webp?size=@original",
  );
  for (const url of [
    "https://i0.hdslb.com/face.png@64w.webp",
    "https://images.invalid/face.png?upstream=i0.hdslb.com",
    "https://hdslb.com.example/face.png",
  ]) {
    assert.equal(monitorImageUrl(url, thumbnail), url);
  }
  assert.equal(monitorImageUrl("ftp://images.invalid/face.png", thumbnail), "");
  assert.equal(monitorImageUrl("not a URL", thumbnail), "");
});
