import assert from "node:assert/strict";
import { test } from "node:test";

process.env.HUB_SECRET = "test-secret-key-please-change-0123456789";

const { encryptField, decryptField, hashPassword, verifyPassword, resetMasterKey } = await import(
  "../runtime/hub/crypto.mjs"
);
const { mixinKey, encodeQuery } = await import("../runtime/hub/bili-sign.mjs");
const { validateChannelConfig, assertSafeUrl } = await import("../runtime/hub/dispatch.mjs");
const { HubStore } = await import("../runtime/hub/db.mjs");
const { register, login, userFromRequest, SESSION_COOKIE } = await import("../runtime/hub/auth.mjs");
const { base32Encode, totpCode, verifyTotp, generateTotpSecret } = await import("../runtime/hub/totp.mjs");
const { createHubRuntime } = await import("../runtime/hub-server.mjs");

resetMasterKey();

test("AES-256-GCM field encryption round-trips", () => {
  const secret = "SESSDATA=abc; bili_jct=def";
  const blob = encryptField(secret);
  assert.notEqual(blob, secret);
  assert.equal(decryptField(blob), secret);
});

test("tampered ciphertext fails auth tag", () => {
  const blob = encryptField("hello");
  const bytes = Buffer.from(blob, "base64");
  bytes[bytes.length - 1] ^= 0xff;
  assert.throws(() => decryptField(bytes.toString("base64")));
});

test("password hashing verifies correct and rejects wrong", async () => {
  const stored = await hashPassword("correct horse battery");
  assert.equal(await verifyPassword("correct horse battery", stored), true);
  assert.equal(await verifyPassword("wrong password", stored), false);
});

test("TOTP matches the RFC 6238 SHA-1 test vector and tolerates ±1 step", () => {
  // RFC 6238 Appendix B: secret = ASCII "12345678901234567890", T = 59s
  // → 8-digit 94287082, so the 6-digit code is 287082.
  const secret = base32Encode(Buffer.from("12345678901234567890"));
  assert.equal(totpCode(secret, 59 * 1000), "287082");
  assert.equal(verifyTotp(secret, "287082", 59 * 1000), true);
  // 前后一个时间窗内仍接受（手机与服务器时钟漂移），隔两个窗拒绝。
  assert.equal(verifyTotp(secret, "287082", 89 * 1000), true);
  assert.equal(verifyTotp(secret, "287082", 150 * 1000), false);
  assert.equal(verifyTotp(secret, "000000", 59 * 1000), false);
  assert.equal(verifyTotp(secret, "28708", 59 * 1000), false);
});

test("TOTP-enabled account requires the code at login", async () => {
  const store = new HubStore(":memory:").init();
  const { encryptField: enc } = await import("../runtime/hub/crypto.mjs");
  const secret = generateTotpSecret();
  const { user } = await register(store, "totp@example.com", "password1", { consent: true });
  store.setTotpSecret(user.id, enc(secret));
  store.setTotpEnabled(user.id, true);
  // 缺码：softFail（提示补码，不计入锁定）；错码：硬失败；对码：放行。
  await assert.rejects(login(store, "totp@example.com", "password1"), (error) => error.totpRequired && error.softFail);
  await assert.rejects(login(store, "totp@example.com", "password1", { totpCode: "000000" }), (error) => error.totpRequired && !error.softFail);
  const outcome = await login(store, "totp@example.com", "password1", { totpCode: totpCode(secret) });
  assert.equal(outcome.user.totpEnabled, true);
  store.close();
});

test("WBI mixin key matches the ported bili_sign.py table", () => {
  // Cross-checked against apps/bili-dynamic/bili_sign.py's MIXIN_KEY_ENC_TAB —
  // this locks the JS port to the repo's production signer table. (The value
  // differs from the 64-entry table circulating online; the repo uses its own.)
  const img = "7cd084941338484aae1ad9425b84077c";
  const sub = "4932caff0ff746eab6f01bf08b70ac45";
  const key = mixinKey(img, sub);
  assert.equal(key.length, 32);
  assert.equal(key, "ea1db124af3c7062474693d801fa9bfb");
});

test("encodeQuery sorts keys and encodes spaces as %20", () => {
  assert.equal(encodeQuery({ b: "1", a: "x y" }), "a=x%20y&b=1");
});

test("channel config validation normalizes and rejects", () => {
  assert.deepEqual(validateChannelConfig("ntfy", { topic: "abcd_1", server: "https://ntfy.sh" }), {
    topic: "abcd_1",
    server: "https://ntfy.sh/",
  });
  assert.throws(() => validateChannelConfig("ntfy", { topic: "ab" }));
  assert.throws(() => validateChannelConfig("webhook", { url: "ftp://x" }));
  assert.throws(() => validateChannelConfig("twilio", { accountSid: "bad" }));
});

test("SSRF guard blocks internal targets, allows public ones", () => {
  for (const bad of [
    "http://127.0.0.1/hook",
    "http://localhost:19530/x",
    "http://169.254.169.254/latest/meta-data",
    "http://10.0.0.5/",
    "http://192.168.1.1/",
    "http://172.16.9.9/",
    "http://[::1]/",
    "http://internal.local/",
  ]) {
    assert.throws(() => assertSafeUrl(bad), new RegExp(""), `should block ${bad}`);
  }
  assert.ok(assertSafeUrl("https://ntfy.sh/mytopic"));
  assert.ok(assertSafeUrl("https://example.com/webhook"));
  // Literal private IPs are rejected at channel-config time too.
  assert.throws(() => validateChannelConfig("webhook", { url: "http://169.254.169.254/" }));
  assert.throws(() => validateChannelConfig("ntfy", { topic: "abcd12", server: "http://127.0.0.1" }));
});

test("store enforces per-user isolation", async () => {
  const store = new HubStore(":memory:").init();
  const a = (await register(store, "a@example.com", "password1", { consent: true })).user;
  const b = (await register(store, "b@example.com", "password2", { consent: true })).user;
  store.addTarget(a.id, { kind: "live", key: "111", name: "A room" });
  store.addTarget(b.id, { kind: "live", key: "222", name: "B room" });
  assert.equal(store.listTargets(a.id).length, 1);
  assert.equal(store.listTargets(b.id).length, 1);
  assert.equal(store.listTargets(a.id)[0].key, "111");
  // A cannot delete B's target.
  const aTargetOfB = store.deleteTarget(a.id, store.listTargets(b.id)[0].id);
  assert.equal(aTargetOfB, false);
  assert.equal(store.listTargets(b.id).length, 1);
  store.close();
});

test("auth login + session resolution works, wrong password rejected", async () => {
  const store = new HubStore(":memory:").init();
  await register(store, "user@example.com", "password1", { consent: true });
  await assert.rejects(login(store, "user@example.com", "nope"));
  const { token } = await login(store, "user@example.com", "password1");
  const auth = userFromRequest(store, `${SESSION_COOKIE}=${token}`);
  assert.equal(auth.user.email, "user@example.com");
  assert.equal(auth.user.musicEnabled, false);
  assert.equal(auth.user.petEnabled, false);
  assert.equal(userFromRequest(store, `${SESSION_COOKIE}=deadbeef`), null);
  store.close();
});

test("per-account lockout blocks the 6th attempt even with the right password", async () => {
  const store = new HubStore(":memory:").init();
  const runtime = createHubRuntime({
    store,
    startPoller: false,
    secureCookies: false,
    allowedOrigins: [],
    inviteRequired: false,
  });
  process.env.HUB_PORT = "19536";
  process.env.HUB_HOST = "127.0.0.1";
  const base = await runtime.start();
  const post = (route, body) => fetch(base + route, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  try {
    await post("/api/auth/register", { email: "lock@example.com", password: "password1", consent: true });
    for (let index = 0; index < 5; index += 1) {
      assert.equal((await post("/api/auth/login", { email: "lock@example.com", password: "wrong-pass" })).status, 400);
    }
    // 公开页面印着管理员邮箱，撞库者知道目标账号 —— 5 次失败后
    // 连正确密码也要被账号级锁定拦下，而不是只靠 IP 限流。
    assert.equal((await post("/api/auth/login", { email: "lock@example.com", password: "password1" })).status, 429);
  } finally {
    await runtime.stop();
  }
});

test("honeypot email gets roasted and feedback lands in the admin list", async () => {
  const store = new HubStore(":memory:").init();
  const runtime = createHubRuntime({
    store,
    startPoller: false,
    secureCookies: false,
    allowedOrigins: [],
    adminEmails: ["admin@example.com"],
    inviteRequired: false,
    honeypotEmail: "bait@example.com",
  });
  process.env.HUB_PORT = "19535";
  process.env.HUB_HOST = "127.0.0.1";
  const base = await runtime.start();
  const post = (route, body, headers = {}) => fetch(base + route, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...headers },
    body: JSON.stringify(body),
  });
  try {
    // 蜜罐邮箱：登录/注册都吃 418，不会真建账号。
    const roastLogin = await post("/api/auth/login", { email: "bait@example.com", password: "whatever1" });
    assert.equal(roastLogin.status, 418);
    assert.match((await roastLogin.json()).error, /鱼饵/);
    assert.equal((await post("/api/auth/register", { email: "bait@example.com", password: "whatever1", consent: true })).status, 418);
    assert.equal(store.userByEmail("bait@example.com"), null);

    // 留言：匿名可提交，管理员能看到并删除。
    assert.equal((await post("/api/feedback", { message: "你好，<测试> & 留言", replyTo: "visitor@example.com" })).status, 200);
    assert.equal((await post("/api/feedback", { message: "短" })).status, 400);
    const admin = await post("/api/auth/register", { email: "admin@example.com", password: "password1", consent: true });
    const cookie = String(admin.headers.get("set-cookie") || "").split(";")[0];
    const feedback = await fetch(base + "/api/admin/feedback", { headers: { Cookie: cookie } });
    assert.match(feedback.headers.get("content-type"), /^application\/json/);
    assert.equal(feedback.headers.get("x-content-type-options"), "nosniff");
    const raw = await feedback.text();
    assert.equal(Number(feedback.headers.get("content-length")), Buffer.byteLength(raw));
    assert.doesNotMatch(raw, /[<>&]/);
    const list = JSON.parse(raw);
    assert.equal(list.feedback[0].message, "你好，<测试> & 留言");
    assert.equal(list.feedback.length, 1);
    assert.equal(list.feedback[0].reply_to, "visitor@example.com");
    const removed = await fetch(base + `/api/admin/feedback/${list.feedback[0].id}`, { method: "DELETE", headers: { Cookie: cookie } });
    assert.equal(removed.status, 200);

    store.listFeedback = () => { throw new Error("internal storage detail"); };
    const unavailable = await fetch(base + "/api/admin/feedback", { headers: { Cookie: cookie } });
    assert.equal(unavailable.status, 500);
    assert.equal(unavailable.headers.get("content-type"), "application/json; charset=utf-8");
    assert.doesNotMatch(await unavailable.text(), /internal storage detail/);
  } finally {
    await runtime.stop();
  }
});

test("Hub rejects malformed and oversized input before handling feedback", async () => {
  const previousPort = process.env.HUB_PORT;
  const runtime = createHubRuntime({
    store: new HubStore(":memory:").init(),
    startPoller: false,
    allowedOrigins: [],
  });
  process.env.HUB_PORT = "0";
  try {
    const base = await runtime.start();
    for (const [body, status] of [['{"incomplete":', 400], ["null", 400], ["x".repeat(262145), 413]]) {
      const invalid = await fetch(base + "/api/feedback", {
        method: "POST", headers: { "Content-Type": "application/json" }, body,
      });
      assert.equal(invalid.status, status);
      assert.doesNotMatch(await invalid.text(), /incomplete|SyntaxError/);
    }
  } finally {
    if (previousPort === undefined) delete process.env.HUB_PORT;
    else process.env.HUB_PORT = previousPort;
    await runtime.stop();
  }
});

test("admin approval gates music and Robin assets per user", async () => {
  const store = new HubStore(":memory:").init();
  const runtime = createHubRuntime({
    store,
    startPoller: false,
    secureCookies: false,
    allowedOrigins: [],
    adminEmails: ["admin@example.com"],
    inviteRequired: false,
  });
  process.env.HUB_PORT = "19537";
  process.env.HUB_HOST = "127.0.0.1";
  const base = await runtime.start();
  const registerAccount = async (email) => {
    const response = await fetch(base + "/api/auth/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password: "password1", consent: true }),
    });
    return {
      payload: await response.json(),
      cookie: String(response.headers.get("set-cookie") || "").split(";")[0],
    };
  };

  try {
    const admin = await registerAccount("admin@example.com");
    const member = await registerAccount("member@example.com");
    const protectedMusic = "/api/me/assets/background-music.flac";
    const protectedPet = "/api/me/assets/robin-pet-celestial.png";

    assert.equal((await fetch(base + protectedMusic)).status, 401);
    assert.equal((await fetch(base + protectedMusic, { headers: { Cookie: member.cookie } })).status, 403);

    const approved = await fetch(base + `/api/admin/users/${member.payload.user.id}/features`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Cookie: admin.cookie },
      body: JSON.stringify({ musicEnabled: true, petEnabled: true }),
    });
    assert.equal(approved.status, 200);

    const me = await fetch(base + "/api/me", { headers: { Cookie: member.cookie } });
    const mePayload = await me.json();
    assert.equal(mePayload.musicEnabled, true);
    assert.equal(mePayload.petEnabled, true);
    assert.equal(mePayload.user.petEnabled, true);

    const music = await fetch(base + protectedMusic, {
      headers: { Cookie: member.cookie, Range: "bytes=0-3" },
    });
    assert.equal(music.status, 206);
    assert.equal((await music.arrayBuffer()).byteLength, 4);
    const pet = await fetch(base + protectedPet, {
      headers: { Cookie: member.cookie, Range: "bytes=0-3" },
    });
    assert.equal(pet.status, 206);
    assert.equal((await pet.arrayBuffer()).byteLength, 4);

    const revoked = await fetch(base + `/api/admin/users/${member.payload.user.id}/features`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Cookie: admin.cookie },
      body: JSON.stringify({ musicEnabled: true, petEnabled: false }),
    });
    assert.equal(revoked.status, 200);
    assert.equal((await fetch(base + protectedPet, { headers: { Cookie: member.cookie } })).status, 403);
  } finally {
    await runtime.stop();
  }
});

test("credentials and channels encrypt at rest", async () => {
  const store = new HubStore(":memory:").init();
  const u = (await register(store, "c@example.com", "password1", { consent: true })).user;
  store.putCredential(u.id, "bili_cookie", encryptField("SESSDATA=xyz"));
  const row = store.getCredential(u.id, "bili_cookie");
  assert.ok(!/SESSDATA/.test(row.enc_blob));
  assert.equal(decryptField(row.enc_blob), "SESSDATA=xyz");
  store.close();
});

test("registration requires consent and records consent_at", async () => {
  const store = new HubStore(":memory:").init();
  await assert.rejects(register(store, "noconsent@example.com", "password1", { consent: false }));
  await assert.rejects(register(store, "noconsent@example.com", "password1"));
  const user = (await register(store, "agree@example.com", "password1", { consent: true })).user;
  const row = store.userById(user.id);
  assert.ok(row.consent_at && row.consent_at.length > 0);
  store.close();
});

test("cookie health can be recorded and read back", async () => {
  const store = new HubStore(":memory:").init();
  const u = (await register(store, "ck@example.com", "password1", { consent: true })).user;
  assert.deepEqual(store.cookieHealth(u.id), { hasCookie: false, status: "", checkedAt: "" });
  store.putCredential(u.id, "bili_cookie", encryptField("SESSDATA=1"));
  store.setCookieHealth(u.id, "expired");
  const health = store.cookieHealth(u.id);
  assert.equal(health.hasCookie, true);
  assert.equal(health.status, "expired");
  assert.ok(health.checkedAt);
  store.close();
});

test("counts and expired-session cleanup work", async () => {
  const store = new HubStore(":memory:").init();
  const u = (await register(store, "cnt@example.com", "password1", { consent: true })).user;
  store.addTarget(u.id, { kind: "live", key: "1", name: "" });
  store.addTarget(u.id, { kind: "dynamic", key: "2", name: "" });
  assert.equal(store.countTargets(u.id), 2);
  store.addChannel(u.id, { type: "ntfy", encConfig: encryptField("{}") });
  assert.equal(store.countChannels(u.id), 1);
  // An already-expired session is purged; a fresh one survives.
  store.db.prepare("INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)")
    .run("stale", u.id, new Date().toISOString(), Date.now() - 1000);
  const removed = store.deleteExpiredSessions();
  assert.ok(removed >= 1);
  store.close();
});

test("invite-only registration distinguishes access and premium codes", async () => {
  const store = new HubStore(":memory:").init();
  const runtime = createHubRuntime({
    store,
    startPoller: false,
    secureCookies: false,
    allowedOrigins: [],
    adminEmails: ["owner@example.com"],
    inviteRequired: true,
  });
  process.env.HUB_PORT = "19536";
  process.env.HUB_HOST = "127.0.0.1";
  const base = await runtime.start();
  const registerAccount = (email, inviteCode = "") => fetch(base + "/api/auth/register", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password: "password1", consent: true, inviteCode }),
  });

  try {
    const ownerResponse = await registerAccount("owner@example.com");
    assert.equal(ownerResponse.status, 200, "configured admin can bootstrap without an invite");
    const ownerCookie = String(ownerResponse.headers.get("set-cookie") || "").split(";")[0];
    assert.equal((await registerAccount("blocked@example.com")).status, 400);

    const createInvite = async (kind) => {
      const response = await fetch(base + "/api/admin/invites", {
        method: "POST",
        headers: { "Content-Type": "application/json", Cookie: ownerCookie },
        body: JSON.stringify({ kind, maxUses: 1, validDays: 30 }),
      });
      assert.equal(response.status, 200);
      return (await response.json()).invite;
    };

    const accessInvite = await createInvite("access");
    const standardResponse = await registerAccount("standard@example.com", accessInvite.code);
    assert.equal(standardResponse.status, 200);
    const standard = (await standardResponse.json()).user;
    assert.equal(standard.accessLevel, "standard");
    assert.equal(standard.musicEnabled, false);
    assert.equal(standard.petEnabled, false);
    assert.equal((await registerAccount("reused@example.com", accessInvite.code)).status, 400);

    const premiumInvite = await createInvite("premium");
    const premiumResponse = await registerAccount("premium@example.com", premiumInvite.code);
    assert.equal(premiumResponse.status, 200);
    const premium = (await premiumResponse.json()).user;
    assert.equal(premium.accessLevel, "premium");
    assert.equal(premium.musicEnabled, true);
    assert.equal(premium.petEnabled, true);

    const storedInvite = store.db.prepare("SELECT code_hash FROM invites WHERE id = ?").get(premiumInvite.id);
    assert.ok(storedInvite.code_hash);
    assert.equal(storedInvite.code_hash.includes(premiumInvite.code), false);
  } finally {
    await runtime.stop();
  }
});

test("HTTP quota rejects targets beyond the per-account limit", async () => {
  const store = new HubStore(":memory:").init();
  const runtime = createHubRuntime({ store, startPoller: false, secureCookies: false, maxTargets: 2, allowedOrigins: [], inviteRequired: false });
  process.env.HUB_PORT = "19539";
  const base = await runtime.start();
  try {
    const reg = await fetch(base + "/api/auth/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: "quota@example.com", password: "password1", consent: true }),
    });
    const cookie = String(reg.headers.get("set-cookie") || "").split(";")[0];
    const add = (key) => fetch(base + "/api/me/targets", {
      method: "POST",
      headers: { "Content-Type": "application/json", Cookie: cookie },
      body: JSON.stringify({ kind: "live", key, name: "" }),
    });
    assert.equal((await add("1")).status, 200);
    assert.equal((await add("2")).status, 200);
    assert.equal((await add("3")).status, 400); // over the limit of 2
  } finally {
    await runtime.stop();
  }
});

test("hub HTTP server: register, add target + channel, isolate, logout", async () => {
  const store = new HubStore(":memory:").init();
  const runtime = createHubRuntime({
    store,
    startPoller: false,
    secureCookies: false,
    allowedOrigins: ["http://127.0.0.1:13000"],
    inviteRequired: false,
  });
  process.env.HUB_PORT = "19538";
  process.env.HUB_HOST = "127.0.0.1";
  const base = await runtime.start();
  try {
    const reg = await fetch(base + "/api/auth/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: "http@example.com", password: "password1", consent: true }),
    });
    assert.equal(reg.status, 200);
    const cookie = String(reg.headers.get("set-cookie") || "").split(";")[0];
    assert.match(cookie, /hub_session=/);

    const missingCookieTarget = await fetch(base + "/api/me/targets", {
      method: "POST", headers: { "Content-Type": "application/json", Cookie: cookie },
      body: JSON.stringify({ kind: "dynamic", key: "456", name: "UP" }),
    });
    assert.equal(missingCookieTarget.status, 400);
    assert.match((await missingCookieTarget.json()).error, /Cookie/);

    const addTarget = await fetch(base + "/api/me/targets", {
      method: "POST",
      headers: { "Content-Type": "application/json", Cookie: cookie },
      body: JSON.stringify({ kind: "live", key: "12345", name: "someone" }),
    });
    assert.equal(addTarget.status, 200);

    const addChannel = await fetch(base + "/api/me/channels", {
      method: "POST",
      headers: { "Content-Type": "application/json", Cookie: cookie },
      body: JSON.stringify({ type: "ntfy", config: { topic: "my_topic_123" } }),
    });
    assert.equal(addChannel.status, 200);

    const list = await fetch(base + "/api/me/targets", { headers: { Cookie: cookie } });
    const listJson = await list.json();
    assert.equal(listJson.targets.length, 1);

    // No cookie -> unauthorized.
    const anon = await fetch(base + "/api/me/targets");
    assert.equal(anon.status, 401);

    const logout = await fetch(base + "/api/auth/logout", { method: "POST", headers: { Cookie: cookie } });
    assert.equal(logout.status, 200);
  } finally {
    await runtime.stop();
  }
});

test("password change verifies the old password and kicks other sessions", async () => {
  const store = new HubStore(":memory:").init();
  const runtime = createHubRuntime({
    store,
    startPoller: false,
    secureCookies: false,
    allowedOrigins: [],
    inviteRequired: false,
  });
  process.env.HUB_PORT = "19540";
  process.env.HUB_HOST = "127.0.0.1";
  const base = await runtime.start();
  const post = (route, body, cookie = "") => fetch(base + route, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...(cookie ? { Cookie: cookie } : {}) },
    body: JSON.stringify(body),
  });
  try {
    const reg = await post("/api/auth/register", { email: "pw@example.com", password: "password1", consent: true });
    const primary = String(reg.headers.get("set-cookie") || "").split(";")[0];
    const second = await post("/api/auth/login", { email: "pw@example.com", password: "password1" });
    const other = String(second.headers.get("set-cookie") || "").split(";")[0];

    // 未登录 401；旧密错 400；新密太短 400。
    assert.equal((await post("/api/me/password", { currentPassword: "password1", newPassword: "password2" })).status, 401);
    assert.equal((await post("/api/me/password", { currentPassword: "nope", newPassword: "password2" }, primary)).status, 400);
    assert.equal((await post("/api/me/password", { currentPassword: "password1", newPassword: "short" }, primary)).status, 400);

    const changed = await post("/api/me/password", { currentPassword: "password1", newPassword: "password2" }, primary);
    assert.equal(changed.status, 200);
    assert.equal((await changed.json()).otherSessionsRemoved, 1);

    // 当前会话仍有效，另一个设备的会话被踢下线。
    assert.equal((await fetch(base + "/api/me", { headers: { Cookie: primary } })).status, 200);
    assert.equal((await fetch(base + "/api/me", { headers: { Cookie: other } })).status, 401);

    // 新密码登录成功，旧密码失效。
    assert.equal((await post("/api/auth/login", { email: "pw@example.com", password: "password2" })).status, 200);
    assert.equal((await post("/api/auth/login", { email: "pw@example.com", password: "password1" })).status, 400);
  } finally {
    await runtime.stop();
  }
});

test("delivery history returns only the caller's records with channel info", async () => {
  const store = new HubStore(":memory:").init();
  const runtime = createHubRuntime({
    store,
    startPoller: false,
    secureCookies: false,
    allowedOrigins: [],
    inviteRequired: false,
  });
  process.env.HUB_PORT = "19541";
  process.env.HUB_HOST = "127.0.0.1";
  const base = await runtime.start();
  const registerAccount = async (email) => {
    const response = await fetch(base + "/api/auth/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password: "password1", consent: true }),
    });
    return {
      payload: await response.json(),
      cookie: String(response.headers.get("set-cookie") || "").split(";")[0],
    };
  };
  try {
    const alice = await registerAccount("alice@example.com");
    const bob = await registerAccount("bob@example.com");
    const channel = store.addChannel(alice.payload.user.id, { type: "ntfy", encConfig: encryptField("{}") });
    store.logDelivery({ userId: alice.payload.user.id, channelId: channel.id, event: "live_start", ok: true, detail: "" });
    store.logDelivery({ userId: alice.payload.user.id, channelId: channel.id, event: "dynamic_new", ok: false, detail: "HTTP 500" });
    store.logDelivery({ userId: bob.payload.user.id, channelId: null, event: "test", ok: true, detail: "" });

    assert.equal((await fetch(base + "/api/me/deliveries")).status, 401);
    const mine = await (await fetch(base + "/api/me/deliveries", { headers: { Cookie: alice.cookie } })).json();
    assert.equal(mine.deliveries.length, 2);
    assert.ok(mine.deliveries.every((row) => row.channel_type === "ntfy"));
    const failed = mine.deliveries.find((row) => !row.ok);
    assert.equal(failed.event, "dynamic_new");
    assert.equal(failed.detail, "HTTP 500");
    const theirs = await (await fetch(base + "/api/me/deliveries", { headers: { Cookie: bob.cookie } })).json();
    assert.equal(theirs.deliveries.length, 1);
    assert.equal(theirs.deliveries[0].channel_type, null);
  } finally {
    await runtime.stop();
  }
});

test("surveys: admin creates, user answers once, results stay admin-only", async () => {
  const store = new HubStore(":memory:").init();
  const runtime = createHubRuntime({
    store,
    startPoller: false,
    secureCookies: false,
    allowedOrigins: [],
    adminEmails: ["admin@example.com"],
    inviteRequired: false,
  });
  process.env.HUB_PORT = "19539";
  process.env.HUB_HOST = "127.0.0.1";
  const base = await runtime.start();
  const registerAccount = async (email) => {
    const response = await fetch(base + "/api/auth/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password: "password1", consent: true }),
    });
    return {
      payload: await response.json(),
      cookie: String(response.headers.get("set-cookie") || "").split(";")[0],
    };
  };

  try {
    const admin = await registerAccount("admin@example.com");
    const member = await registerAccount("member@example.com");

    // 普通用户不能出题；管理员出题成功，题目校验生效。
    assert.equal((await fetch(base + "/api/admin/surveys", {
      method: "POST",
      headers: { "Content-Type": "application/json", Cookie: member.cookie },
      body: JSON.stringify({ title: "偷偷出题", questions: [{ text: "??", type: "text" }] }),
    })).status, 403);
    assert.equal((await fetch(base + "/api/admin/surveys", {
      method: "POST",
      headers: { "Content-Type": "application/json", Cookie: admin.cookie },
      body: JSON.stringify({ title: "坏题目", questions: [{ text: "选一个", type: "choice", options: ["只有一个"] }] }),
    })).status, 400);
    const created = await (await fetch(base + "/api/admin/surveys", {
      method: "POST",
      headers: { "Content-Type": "application/json", Cookie: admin.cookie },
      body: JSON.stringify({
        title: "使用体验回访",
        questions: [
          { text: "整体满意度打几分？", type: "rating" },
          { text: "最常用哪个功能？", type: "choice", options: ["开播提醒", "动态提醒"] },
          { text: "还想要什么功能？", type: "text" },
        ],
      }),
    })).json();
    const surveyId = created.survey.id;

    // 用户能看到开放问卷；乱填被打回；正确提交后列表清空且不能重复提交。
    const visible = await (await fetch(base + "/api/me/surveys", { headers: { Cookie: member.cookie } })).json();
    assert.equal(visible.surveys.length, 1);
    assert.equal(visible.surveys[0].questions.length, 3);
    assert.equal((await fetch(base + `/api/me/surveys/${surveyId}/response`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Cookie: member.cookie },
      body: JSON.stringify({ answers: ["9", "开播提醒", "语音提醒"] }),
    })).status, 400);
    assert.equal((await fetch(base + `/api/me/surveys/${surveyId}/response`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Cookie: member.cookie },
      body: JSON.stringify({ answers: ["5", "开播提醒", "希望支持语音提醒"] }),
    })).status, 200);
    const after = await (await fetch(base + "/api/me/surveys", { headers: { Cookie: member.cookie } })).json();
    assert.equal(after.surveys.length, 0);
    const dup = await fetch(base + `/api/me/surveys/${surveyId}/response`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Cookie: member.cookie },
      body: JSON.stringify({ answers: ["4", "动态提醒", "重复提交"] }),
    });
    assert.equal(dup.status, 400);
    assert.match((await dup.json()).error, /已经填过/);

    // 结果只有管理员能看；回答与邮箱对得上。
    assert.equal((await fetch(base + `/api/admin/surveys/${surveyId}/results`, { headers: { Cookie: member.cookie } })).status, 403);
    const results = await (await fetch(base + `/api/admin/surveys/${surveyId}/results`, { headers: { Cookie: admin.cookie } })).json();
    assert.equal(results.responses.length, 1);
    assert.equal(results.responses[0].email, "member@example.com");
    assert.deepEqual(results.responses[0].answers, ["5", "开播提醒", "希望支持语音提醒"]);

    // 截止后用户既看不到也交不了；推送接口对截止问卷返回 404。
    await fetch(base + `/api/admin/surveys/${surveyId}/open`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Cookie: admin.cookie },
      body: JSON.stringify({ open: false }),
    });
    const closed = await (await fetch(base + "/api/me/surveys", { headers: { Cookie: admin.cookie } })).json();
    assert.equal(closed.surveys.length, 0);
    assert.equal((await fetch(base + `/api/admin/surveys/${surveyId}/notify`, {
      method: "POST", headers: { "Content-Type": "application/json", Cookie: admin.cookie }, body: "{}",
    })).status, 404);

    // 没配渠道时推送开放问卷：成功返回但通知数为 0。
    await fetch(base + `/api/admin/surveys/${surveyId}/open`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Cookie: admin.cookie },
      body: JSON.stringify({ open: true }),
    });
    const notify = await (await fetch(base + `/api/admin/surveys/${surveyId}/notify`, {
      method: "POST", headers: { "Content-Type": "application/json", Cookie: admin.cookie }, body: "{}",
    })).json();
    assert.equal(notify.notified, 0);

    // 删除问卷级联清掉答卷。
    assert.equal((await fetch(base + `/api/admin/surveys/${surveyId}`, { method: "DELETE", headers: { Cookie: admin.cookie } })).status, 200);
    assert.equal(store.listSurveyResponses(surveyId).length, 0);
  } finally {
    await runtime.stop();
  }
});


test("notification destination policy rejects reserved and transition IPv6 addresses", () => {
  for (const host of ["[::]", "[::1]", "[::ffff:7f00:1]", "[64:ff9b::]", "[2002::]",
    "[fc00::]", "[fe80::1]", "[ff01::1]", "[2001:db8::1]", "[3fff::1]"]) {
    assert.throws(() => assertSafeUrl(`http://${host}/`), /不允许/);
  }
  assert.equal(assertSafeUrl("https://[2606:4700:4700::1111]/").protocol, "https:");
});


test("notification destination policy allows public IPv4 and blocks IPv4-mapped IPv6", () => {
  for (const host of ["1.1.1.1", "93.184.216.34"]) {
    assert.equal(assertSafeUrl(`https://${host}/`).hostname, host);
  }
  for (const host of ["[::ffff:1.1.1.1]", "[::ffff:127.0.0.1]"]) {
    assert.throws(() => assertSafeUrl(`https://${host}/`), /不允许/);
  }
});
