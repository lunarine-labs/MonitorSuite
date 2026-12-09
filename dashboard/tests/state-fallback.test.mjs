import assert from "node:assert/strict";
import test from "node:test";
import { startStateFallback } from "../app/state-fallback.mjs";

test("pushes postpone HTTP fallback and cancel outdated reads", (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const requests = [];
  const fallback = startStateFallback(async (signal) => { requests.push(signal); });

  for (let push = 0; push < 8; push += 1) {
    t.mock.timers.tick(2_000);
    fallback.reset();
  }
  assert.equal(requests.length, 0);

  t.mock.timers.tick(10_000);
  assert.equal(requests.length, 1);
  assert.equal(requests[0].aborted, false);
  fallback.reset();
  assert.equal(requests[0].aborted, true);

  t.mock.timers.tick(10_000);
  fallback.stop();
  assert.equal(requests[1].aborted, true);
  t.mock.timers.tick(60_000);
  assert.equal(requests.length, 2);
});
