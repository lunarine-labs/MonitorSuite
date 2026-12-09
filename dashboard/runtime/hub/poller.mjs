import { decryptField } from "./crypto.mjs";
import { fetchNav, signWbi } from "./bili-sign.mjs";
import { sendToChannel } from "./dispatch.mjs";

const UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36";
const LIVE_INFO = "https://api.live.bilibili.com/room/v1/Room/get_info";
const DYNAMIC_FEED = "https://api.bilibili.com/x/polymer/web-dynamic/v1/feed/space";

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function jitter(base) {
  return base + Math.floor(Math.random() * Math.min(1500, base));
}

async function biliGet(url, cookie, signal) {
  const response = await fetch(url, {
    headers: {
      "User-Agent": UA,
      Referer: "https://www.bilibili.com/",
      ...(cookie ? { Cookie: cookie } : {}),
    },
    signal,
  });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

// Returns { trustworthy, state, key, title } — trustworthy=false means the read
// failed and callers must carry forward the previous state (no false alerts).
async function checkLive(roomId, cookie, signal) {
  try {
    const payload = await biliGet(`${LIVE_INFO}?room_id=${encodeURIComponent(roomId)}`, cookie, signal);
    if (payload.code !== 0) return { trustworthy: false };
    const data = payload.data || {};
    if (![0, 1, 2, "0", "1", "2"].includes(data.live_status)) return { trustworthy: false };
    const live = Number(data.live_status) === 1;
    return { trustworthy: true, state: live ? "LIVE" : "OFF", title: String(data.title || ""), key: "" };
  } catch {
    return { trustworthy: false };
  }
}

async function checkDynamic(uid, cookie, keys, signal, lastKey = "") {
  try {
    const entries = new Map();
    let offset = "", covered = false, more = false;
    const boundary = /^\d+$/.test(lastKey) ? BigInt(lastKey) : null;
    for (let page = 0; page < (lastKey ? 3 : 1); page++) {
      const params = signWbi({ host_mid: String(uid), timezone_offset: "-480", features: "itemOpusStyle", offset },
        keys.imgKey, keys.subKey);
      const query = Object.entries(params).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");
      const payload = await biliGet(`${DYNAMIC_FEED}?${query}`, cookie, signal);
      if (payload.code !== 0 || !Array.isArray(payload.data?.items)) return { trustworthy: false };
      for (const item of payload.data.items) {
        const key = String(item?.id_str || "");
        if (!/^\d+$/.test(key)) continue;
        if (key === lastKey || (boundary !== null && BigInt(key) <= boundary)) {
          // A pinned old post is not evidence we reached the cursor in the feed.
          const pinned = item.modules?.module_tag?.text === "置顶";
          if (!pinned) covered = true;
          continue;
        }
        const author = item.modules?.module_author?.name || "";
        const title = item.modules?.module_dynamic?.desc?.text || "发布了新动态";
        entries.set(key, { key, title: `${author}：${title}`.slice(0, 120) });
      }
      const nextOffset = String(payload.data.offset || "");
      more = Boolean(payload.data.has_more);
      if (covered || !more || !nextOffset || nextOffset === offset) break;
      offset = nextOffset;
    }
    return { trustworthy: true, entries: [...entries.values()].sort((a,b) => BigInt(a.key) < BigInt(b.key) ? -1 : 1),
      truncated: Boolean(lastKey && !covered && more) };
  } catch {
    return { trustworthy: false };
  }
}

async function mapLimited(items, count, work) {
  let cursor = 0;
  await Promise.all(Array.from({ length: Math.min(count, items.length) }, async () => {
    while (cursor < items.length) await work(items[cursor++]);
  }));
}

export class MultiTenantPoller {
  constructor({ store, intervalMs = 60000, logger = console, send = sendToChannel,
    liveCheck = checkLive, dynamicCheck = checkDynamic, navFetch = fetchNav, wait = sleep } = {}) {
    this.store = store;
    this.intervalMs = intervalMs;
    this.logger = logger;
    this.timer = null;
    this.running = false;
    this.delivering = false;
    this.send = send;
    this.liveCheck = liveCheck;
    this.dynamicCheck = dynamicCheck;
    this.navFetch = navFetch;
    this.wait = wait;
    this.cursors = new Map();
    this.userCursor = 0;
  }

  start() {
    if (this.timer) return;
    this.stopping = false;
    this.timer = setInterval(() => this.tickSafe(), this.intervalMs);
    this.deliveryTimer = setInterval(() => void this.flushDeliveries().catch(error =>
      this.logger.error?.("delivery retry failed:", error.message)), 10000);
    void this.tickSafe();
  }

  async stop() {
    this.stopping = true;
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
    if (this.deliveryTimer) clearInterval(this.deliveryTimer);
    this.deliveryTimer = null;
    await Promise.allSettled([this.tickWork, this.deliveryWork].filter(Boolean));
  }

  async tickSafe() {
    if (this.running) return;
    this.running = true;
    try {
      this.tickWork = this.tick();
      await this.tickWork;
    } catch (error) {
      this.logger.error?.("poller tick failed:", error?.message || error);
    } finally {
      this.running = false;
    }
  }

  userCookie(userId) {
    const row = this.store.getCredential(userId, "bili_cookie");
    if (!row) return "";
    try {
      return decryptField(row.enc_blob);
    } catch {
      return "";
    }
  }

  async tick() {
    await this.flushDeliveries();
    const targets = this.store.allEnabledTargets();
    // Group by user so we reuse one cookie + one nav-key fetch per user.
    const byUser = new Map();
    for (const target of targets) {
      if (!byUser.has(target.user_id)) byUser.set(target.user_id, []);
      byUser.get(target.user_id).push(target);
    }

    const users = [...byUser.entries()];
    const offset = this.userCursor % Math.max(1, users.length);
    const ordered = users.slice(offset).concat(users.slice(0, offset));
    this.userCursor += Math.min(4, users.length);
    const deadline = Date.now() + Math.max(1000, this.intervalMs * .85);
    await mapLimited(ordered, 4, async ([userId, originalList]) => {
      if (this.stopping || Date.now() >= deadline) return;
      const offset = (this.cursors.get(userId) || 0) % originalList.length;
      const list = originalList.slice(offset).concat(originalList.slice(0, offset));
      const cookie = this.userCookie(userId);
      // One nav call per user per tick: doubles as a cookie-health probe and a
      // source of WBI keys for that user's dynamic targets.
      let keys = null;
      if (cookie) {
        try {
          const nav = await this.navFetch(cookie, { signal: AbortSignal.timeout(9000) });
          this.store.setCookieHealth(userId, nav.isLogin ? "ok" : "expired");
          if (nav.imgKey && nav.subKey) keys = { imgKey: nav.imgKey, subKey: nav.subKey };
        } catch {
          // Transient network error: leave previous cookie health untouched.
        }
      }
      for (const target of list) {
        if (this.stopping || Date.now() >= deadline) break;
        this.cursors.set(userId, (originalList.indexOf(target) + 1) % originalList.length);
        const signal = AbortSignal.timeout(9000);
        try {
          if (target.kind === "live") {
            await this.processLive(userId, target, cookie, signal);
          } else if (target.kind === "dynamic") {
            if (keys) await this.processDynamic(userId, target, cookie, keys, signal);
            else this.store.setTargetHealth(userId, target.id, cookie
              ? "未能取得动态签名，等待自动重试" : "缺少B站Cookie，动态检测未运行");
          }
        } catch (error) {
          this.logger.debug?.(`target ${target.id} failed: ${error?.message || error}`);
        }
        await this.wait(jitter(400));
      }
    });
    await this.flushDeliveries();
  }

  async processLive(userId, target, cookie, signal) {
    const result = await this.liveCheck(target.key, cookie, signal);
    this.store.setTargetHealth(userId, target.id, result.trustworthy ? "" : "直播状态请求失败，等待重试");
    if (!result.trustworthy) return;
    this.store.observeTarget(userId, target, { lastState: result.state, lastKey: "" }, "live_start", {
        title: `${target.name || "房间 " + target.key} 开播了`,
        body: result.title || "直播已开始",
        url: `https://live.bilibili.com/${target.key}`,
      });
  }

  async processDynamic(userId, target, cookie, keys, signal) {
    const lastKey = this.store.getState(target.id)?.last_key || "";
    const result = await this.dynamicCheck(target.key, cookie, keys, signal, lastKey);
    this.store.setTargetHealth(userId, target.id, !result.trustworthy ? "动态请求失败，等待重试"
      : result.truncated ? "本轮未覆盖到上次动态，部分旧动态可能未取到" : "");
    if (!result.trustworthy) return;
    const entries = result.entries || (result.key ? [{ key: result.key, title: result.title }] : []);
    this.store.observeDynamics(userId, target, entries.map(entry => ({ key: entry.key, message: {
        title: `${target.name || "UP " + target.key} 有新动态`,
        body: entry.title || "发布了新动态",
        url: `https://space.bilibili.com/${target.key}/dynamic`,
      } })), lastKey);
  }

  async flushDeliveries() {
    if (this.delivering || this.stopping) return;
    this.delivering = true;
    try {
      this.deliveryWork = mapLimited(this.store.pendingDeliveries(), 4, async item => {
      if (this.stopping) return;
      let ok = false;
      let detail = "";
      try {
        const config = JSON.parse(decryptField(item.enc_config));
        const message = JSON.parse(decryptField(item.payload_blob));
        const outcome = await this.send(item.type, config, message);
        ok = outcome.ok;
        detail = outcome.detail;
      } catch (error) {
        detail = error?.message || String(error);
      }
      this.store.finishDelivery(item, ok, detail);
      });
      await this.deliveryWork;
    } finally { this.delivering = false; }
  }
}
