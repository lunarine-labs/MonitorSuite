import assert from "node:assert/strict";
import { test } from "node:test";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { extractTitle, extractVersionMark, mapDynamicItem, cleanParagraph, extractLinks, GAME_NEWS_KEYWORDS, GameNewsService } from "../runtime/game-news.mjs";

const SOURCE = { mid: "1636034895", name: "绝区零", enabled: true };

function makeItem(text, { ts = 1753600000, id = "9988776655" } = {}) {
  return {
    id_str: id,
    modules: {
      module_author: { name: "绝区零", pub_ts: ts },
      module_dynamic: { major: { opus: { summary: { text } } } },
    },
  };
}

test("game-news keeps cached items on an upstream HTML error and marks a successful empty feed", async (t) => {
  const root = await mkdtemp(path.join(tmpdir(), "monitorsuite-news-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const cachePath = path.join(root, "cache.json");
  const cached = { fetchedAt: "2026-12-01T00:00:00.000Z", items: [{ id: "saved" }] };
  await writeFile(cachePath, JSON.stringify(cached));
  const service = await new GameNewsService({
    sourcesPath: path.join(root, "sources.json"),
    biliDynamicConfigPath: path.join(root, "config.yaml"),
    cachePath,
    logger: { warn() {} },
  }).init();
  let refused = true;
  t.mock.method(globalThis, "fetch", async (url) => {
    if (String(url).includes("/nav")) {
      const key = "a".repeat(32);
      return Response.json({ data: { wbi_img: { img_url: `https://example.invalid/${key}.png`, sub_url: `https://example.invalid/${key}.png` } } });
    }
    return refused ? new Response("<html>denied</html>", { status: 412 }) : Response.json({ code: 0, data: { items: [] } });
  });
  assert.deepEqual(await service.refresh(), cached);
  assert.equal(service.refreshStatus, "upstream-error");
  refused = false;
  assert.deepEqual((await service.refresh()).items, []);
  assert.equal(service.refreshStatus, "ready");
});

test("game-news: 标题剥掉话题标签与抽奖前缀", () => {
  assert.equal(
    extractTitle("互动抽奖  #绝区零##漫长的告别#  《绝区零》3.1版本前瞻特别节目预告"),
    "《绝区零》3.1版本前瞻特别节目预告",
  );
  assert.equal(extractTitle("#绝区零#\n「恰浪花逐夏而至」活动说明"), "「恰浪花逐夏而至」活动说明");
});

test("game-news: 版本标记优先取版本号,退回日期", () => {
  assert.equal(extractVersionMark("3.1版本更新说明", 1753600000), "3.1");
  assert.equal(extractVersionMark("v2.0 平衡性调整", 1753600000), "2.0");
  const dated = extractVersionMark("夏日活动开启公告", Date.parse("2026-07-27T12:00:00+08:00") / 1000);
  assert.equal(dated, "7.27");
});

test("game-news: 分类优先级 维护 > 活动 > 版本", () => {
  const maintenance = mapDynamicItem(makeItem("3.1版本停机维护公告,预计维护五小时"), SOURCE);
  assert.equal(maintenance.category, "maintenance");
  assert.equal(maintenance.coverTone, "graphite");

  const event = mapDynamicItem(makeItem("「街角联动」限时活动开启"), SOURCE);
  assert.equal(event.category, "event");
  assert.equal(event.coverTone, "sunset");

  const update = mapDynamicItem(makeItem("3.1版本前瞻特别节目内容速递"), SOURCE);
  assert.equal(update.category, "update");
  assert.equal(update.coverTone, "azure");
  assert.equal(update.versionMark, "3.1");
});

test("game-news: 不含关键词的闲聊动态被丢弃", () => {
  assert.equal(mapDynamicItem(makeItem("今天天气不错,来张街景随手拍"), SOURCE), null);
  assert.equal(mapDynamicItem({ modules: {} }, SOURCE), null);
});

test("game-news: 关键词表包含用户指定的前瞻与联动", () => {
  for (const word of ["前瞻", "联动", "活动", "版本", "维护"]) {
    assert.ok(GAME_NEWS_KEYWORDS.includes(word), `缺少关键词 ${word}`);
  }
});

test("game-news: 产出结构完整且链接指向动态页", () => {
  const item = mapDynamicItem(makeItem("3.1版本「丽都城募」活动说明\n\n活动期间可以提升城募等级换取奖励。"), SOURCE);
  assert.equal(item.sourceName, "绝区零");
  assert.equal(item.url, "https://t.bilibili.com/9988776655");
  assert.ok(item.content.length >= 1);
  assert.ok(item.excerpt.length > 0);
  assert.equal(item.demo, false);
});

test("game-news: 配图 http 升级 https，opus.title 优先于正文抠题", () => {
  const raw = makeItem("#绝区零# 3.1版本活动说明正文");
  raw.modules.module_dynamic.major.opus.title = "「恰浪花逐夏而至」活动说明";
  raw.modules.module_dynamic.major.opus.pics = [
    { url: "http://i0.hdslb.com/bfs/new_dyn/abc123.jpg", width: 1920, height: 1080 },
    { url: "https://evil.example.com/x.jpg" },
  ];
  const item = mapDynamicItem(raw, SOURCE);
  assert.equal(item.title, "「恰浪花逐夏而至」活动说明");
  assert.equal(item.media.length, 1);
  assert.equal(item.media[0].url, "https://i0.hdslb.com/bfs/new_dyn/abc123.jpg");
});

test("game-news: 正文段落清洗掉话题、URL、装饰符", () => {
  assert.equal(cleanParagraph("#绝区零# ▼ 二周年版本将于7月29日上线 https://www.biligame.com/detail/?id=108434"), "二周年版本将于7月29日上线");
  assert.equal(cleanParagraph("── 欢迎来到罗斯凯利法！ ──"), "欢迎来到罗斯凯利法！");
  assert.equal(cleanParagraph("#只有话题#"), "");
});

test("game-news: 链接抽取去重并剔尾部标点", () => {
  const links = extractLinks("下载：https://www.biligame.com/detail/?id=108434。 同一个 https://www.biligame.com/detail/?id=108434 另一个 https://x.com/a");
  assert.equal(links.length, 2);
  assert.equal(links[0], "https://www.biligame.com/detail/?id=108434");
});

test("game-news: 映射后 content 不含 URL、links 单独收集", () => {
  const raw = makeItem("3.1版本活动说明\n\n登录领取奖励 https://www.biligame.com/detail/?id=108434");
  const item = mapDynamicItem(raw, SOURCE);
  assert.ok(item.content.every((p) => !p.includes("http")), "content 不应残留 URL");
  assert.deepEqual(item.links, ["https://www.biligame.com/detail/?id=108434"]);
});
