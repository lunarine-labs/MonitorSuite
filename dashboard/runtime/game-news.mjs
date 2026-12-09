// 游戏官号情报采集：低频拉取 B 站官方账号动态,按关键词过滤映射成游戏新闻。
// 与个人订阅链路(bili-dynamic 服务)完全隔离:独立源配置、独立缓存,不进时间线与年报。
// 风控配方:仅需 buvid3 设备指纹(借 bili-dynamic 的 data/buvid.json 缓存),实测无需登录态
// 就能拉到官号公开动态——故不候任何账号 SESSDATA,把账号风险彻底摸出去。
import { RequestError } from "./http-request.mjs";
import { readFile, writeFile, mkdir } from "node:fs/promises";
import path from "node:path";
import { fetchNavKeys, signWbi } from "./hub/bili-sign.mjs";

const UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36";
const DYNAMIC_FEED = "https://api.bilibili.com/x/polymer/web-dynamic/v1/feed/space";

// 收录门槛:标题或正文含任一关键词才算"情报"(官号闲聊不进情报线)
export const GAME_NEWS_KEYWORDS = ["版本", "更新", "维护", "公告", "补偿", "活动", "修复", "优化", "前瞻", "联动"];

// 分类优先级:维护 > 活动(含联动) > 版本(含前瞻);对应封面色 graphite/sunset/azure
const CATEGORY_RULES = [
  { category: "maintenance", tone: "graphite", words: ["维护", "停机", "停服"] },
  { category: "event", tone: "sunset", words: ["活动", "限时", "联动", "签到"] },
  { category: "update", tone: "azure", words: ["版本", "更新", "前瞻", "补偿", "修复", "优化", "公告", "上新"] },
];

// 从动态文本里提标题:去掉开头成串的 #话题# 与"互动抽奖"前缀,取第一行有效文字
export function extractTitle(text) {
  const lines = String(text || "").split(/\r?\n/);
  for (const line of lines) {
    const cleaned = line.replace(/#[^#]{1,30}#/g, "").replace(/互动抽奖/g, "").trim();
    if (cleaned.length >= 4) return cleaned.slice(0, 60);
  }
  return String(text || "").replace(/#[^#]{1,30}#/g, "").trim().slice(0, 60);
}

// 清洗正文段落:剔 #话题#、裸 URL、分隔装饰符(▼ ── ◆ 等)、多余空白。
// 返回空串表示这段洗完没内容了,上层丢弃。
export function cleanParagraph(block) {
  return String(block || "")
    .replace(/https?:\/\/[^\s]+/g, "")            // 抽掉 URL(单独收集到 links)
    .replace(/#[^#]{1,30}#/g, "")                 // 去 #话题#
    .replace(/互动抽奖/g, "")                      // 去抽奖前缀
    .replace(/[\u25bc\u25b2\u25c6\u25c7\u2605\u2606]+/g, "") // 去 ▼▲◆◇★☆ 装饰符
    .replace(/─{2,}/g, " ")                       // ── 长分隔线→空格
    .replace(/\s{2,}/g, " ")                       // 多余空白折一个
    .trim();
}

// 从全文抽出 https 链接(去重),详情页做成“相关链接”按钮
export function extractLinks(text) {
  const found = String(text || "").match(/https?:\/\/[^\s]+/g) || [];
  return [...new Set(found.map((url) => url.replace(/[。，；、]+$/, "")))].slice(0, 4);
}

// 版本标记:标题/正文提版本号(3.1),提不到用发布日期(7.28)
export function extractVersionMark(text, publishedTs) {
  const version = String(text || "").match(/(\d+\.\d+)\s*版本|版本\s*(\d+\.\d+)|[vV](\d+\.\d+)/);
  const plain = version?.[1] || version?.[2] || version?.[3];
  if (plain) return plain;
  const date = new Date(publishedTs * 1000);
  return `${date.getMonth() + 1}.${date.getDate()}`;
}

// 单条动态 → 新闻条目;不含关键词返回 null(丢弃)
export function mapDynamicItem(item, source) {
  const modules = item?.modules || {};
  const text = String(
    modules.module_dynamic?.major?.opus?.summary?.text
    || modules.module_dynamic?.desc?.text
    || "",
  );
  if (!text) return null;
  if (!GAME_NEWS_KEYWORDS.some((word) => text.includes(word))) return null;

  const rule = CATEGORY_RULES.find((candidate) => candidate.words.some((word) => text.includes(word)))
    || CATEGORY_RULES[CATEGORY_RULES.length - 1];
  const publishedTs = Number(modules.module_author?.pub_ts || 0);
  // 标题优先用 opus.title（官号公告的正式标题），没有才从正文里抠
  const opusTitle = String(modules.module_dynamic?.major?.opus?.title || "").trim();
  const title = opusTitle.slice(0, 60) || extractTitle(text);
  const paragraphs = text
    .split(/\n{2,}/)
    .map((block) => cleanParagraph(block.replace(/\n/g, " ")))
    .filter((block) => block.length >= 2);
  const links = extractLinks(text);
  const pics = modules.module_dynamic?.major?.opus?.pics
    || modules.module_dynamic?.major?.draw?.items
    || [];
  // B 站图床返回的是 http:// 地址，升级成 https 后再校验域名
  const media = pics
    .map((pic) => String(pic?.url || pic?.src || "").replace(/^http:\/\//, "https://"))
    .filter((url) => /^https:\/\/[^\s]*hdslb\.com\//.test(url))
    .slice(0, 6)
    .map((url) => ({ type: "image", url, alt: title }));

  return {
    id: String(item.id_str || ""),
    sourceId: source.mid,
    sourceName: source.name,
    category: rule.category,
    title,
    excerpt: paragraphs.join(" ").replace(title, "").trim().slice(0, 80) || title,
    content: paragraphs.slice(0, 12),
    links,
    publishedTs,
    coverTone: rule.tone,
    versionMark: extractVersionMark(text, publishedTs),
    media,
    url: item.id_str ? `https://t.bilibili.com/${item.id_str}` : undefined,
    demo: false,
  };
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

// 只借 bili-dynamic 的 buvid3 设备指纹(来自 data/buvid.json 缓存)；
// 不用 SESSDATA——公开动态无需登录态,实测 buvid3 单独即可过风控,账号不沾。
async function loadBiliCookie(biliDynamicConfigPath) {
  try {
    const buvidPath = path.join(path.dirname(biliDynamicConfigPath), "data", "buvid.json");
    const buvid = JSON.parse(await readFile(buvidPath, "utf8"));
    if (buvid?.buvid3) return `buvid3=${buvid.buvid3}`;
  } catch { /* 无缓存时裸拉,fetchNav 会重新拿一个 buvid,失败由上层降级 */ }
  return "";
}

async function fetchSourceFeed(source, cookie, keys) {
  const params = signWbi(
    { host_mid: String(source.mid), timezone_offset: "-480", features: "itemOpusStyle" },
    keys.imgKey,
    keys.subKey,
  );
  const query = Object.entries(params).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");
  const response = await fetch(`${DYNAMIC_FEED}?${query}`, {
    headers: { "User-Agent": UA, Referer: "https://www.bilibili.com/", ...(cookie ? { Cookie: cookie } : {}) },
    signal: AbortSignal.timeout(12000),
  });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  if (!response.headers.get("content-type")?.includes("application/json")) {
    throw new Error("响应格式不是 JSON");
  }
  const payload = await response.json().catch(() => { throw new Error("JSON 响应解析失败"); });
  if (payload.code !== 0) throw new Error(`bili code ${payload.code}`);
  const items = payload.data?.items;
  if (items == null) return [];
  if (!Array.isArray(items)) throw new Error("动态列表格式异常");
  return items;
}

export class GameNewsService {
  constructor({ sourcesPath, cachePath, biliDynamicConfigPath, intervalMs = 30 * 60 * 1000, logger = console }) {
    this.sourcesPath = sourcesPath;
    this.cachePath = cachePath;
    this.biliDynamicConfigPath = biliDynamicConfigPath;
    this.intervalMs = intervalMs;
    this.logger = logger;
    this.timer = null;
    this.bootTimer = null;
    this.refreshing = null;
    this.cache = { fetchedAt: null, items: [] };
    this.refreshStatus = "idle";
  }

  async init() {
    try {
      this.cache = JSON.parse(await readFile(this.cachePath, "utf8"));
    } catch { /* 首跑无缓存 */ }
    return this;
  }

  async listSources() {
    try {
      const saved = JSON.parse(await readFile(this.sourcesPath, "utf8"));
      if (Array.isArray(saved?.sources)) return saved.sources;
    } catch { /* 落默认 */ }
    return [{ mid: "1636034895", name: "绝区零", enabled: true }];
  }

  // 全量替换源列表(hub 管理卡使用);校验后落盘
  async saveSources(rawSources) {
    const sources = (Array.isArray(rawSources) ? rawSources : []).slice(0, 10).map((source) => {
      const mid = String(source?.mid || "").trim();
      const name = String(source?.name || "").trim().slice(0, 30);
      if (!/^\d{1,20}$/.test(mid)) throw new RequestError("UID 只能是数字");
      if (!name) throw new RequestError("来源名称不能为空");
      return { mid, name, enabled: Boolean(source?.enabled) };
    });
    await mkdir(path.dirname(this.sourcesPath), { recursive: true });
    await writeFile(this.sourcesPath, JSON.stringify({ sources }, null, 2), "utf8");
    return sources;
  }

  // 拉全部启用源;任一源失败只记日志,整体失败(拿不到任何新数据)时保留旧缓存
  async refresh() {
    if (this.refreshing) return this.refreshing;
    this.refreshing = (async () => {
      const sources = (await this.listSources()).filter((source) => source.enabled);
      if (!sources.length) {
        this.refreshStatus = "disabled";
        this.cache = { fetchedAt: new Date().toISOString(), items: [] };
        await this.persist();
        return this.cache;
      }
      const cookie = await loadBiliCookie(this.biliDynamicConfigPath);
      let keys;
      try {
        keys = await fetchNavKeys(cookie, { signal: AbortSignal.timeout(12000) });
      } catch {
        this.refreshStatus = "upstream-error";
        this.logger.warn?.("game-news: 未取得 B站动态接口所需的公开参数");
        return this.cache;
      }
      const items = [];
      let successfulSources = 0;
      for (const source of sources) {
        try {
          const feed = await fetchSourceFeed(source, cookie, keys);
          successfulSources += 1;
          for (const raw of feed) {
            const mapped = mapDynamicItem(raw, source);
            if (mapped) items.push(mapped);
          }
        } catch (error) {
          this.logger.warn?.(`game-news: 拉取 ${source.name}(${source.mid}) 失败:`, error?.message || error);
        }
        if (sources.length > 1) await sleep(2000 + Math.floor(Math.random() * 1000));
      }
      if (successfulSources === 0) {
        this.refreshStatus = "upstream-error";
        return this.cache;
      }
      this.refreshStatus = successfulSources === sources.length ? "ready" : "partial";
      items.sort((left, right) => right.publishedTs - left.publishedTs);
      this.cache = { fetchedAt: new Date().toISOString(), items: items.slice(0, 30) };
      await this.persist();
      this.logger.log?.(`game-news: 已更新 ${this.cache.items.length} 条情报`);
      return this.cache;
    })().finally(() => { this.refreshing = null; });
    return this.refreshing;
  }

  async persist() {
    try {
      await mkdir(path.dirname(this.cachePath), { recursive: true });
      await writeFile(this.cachePath, JSON.stringify(this.cache, null, 2), "utf8");
    } catch (error) {
      this.logger.warn?.("game-news: 缓存写入失败:", error?.message || error);
    }
  }

  start() {
    if (this.timer) return;
    // unref：采集定时器不阻止进程退出（测试/关机时不被拖住）
    this.timer = setInterval(() => { this.refresh().catch(() => {}); }, this.intervalMs);
    this.timer.unref?.();
    // 启动 20 秒后首拉：错开服务启动高峰
    this.bootTimer = setTimeout(() => { this.refresh().catch(() => {}); }, 20000);
    this.bootTimer.unref?.();
  }

  stop() {
    if (this.timer) clearInterval(this.timer);
    if (this.bootTimer) clearTimeout(this.bootTimer);
    this.timer = null;
    this.bootTimer = null;
  }
}
