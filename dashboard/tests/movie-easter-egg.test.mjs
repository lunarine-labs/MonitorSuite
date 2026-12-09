import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import {
  MovieEasterEggService,
  parseDoubanComing,
  selectMovieForDay,
} from "../runtime/movie-easter-egg.mjs";

const fixture = `
<table>
  <tr><th>日期</th><th>片名</th><th>类型</th><th>地区</th><th>想看</th></tr>
  <tr>
    <td>08月04日</td>
    <td><a href="https://movie.douban.com/subject/10001/">星海来信</a></td>
    <td>科幻 / 剧情</td><td>中国大陆</td><td>1,205人想看</td>
  </tr>
  <tr>
    <td>08月04日</td>
    <td><a href="https://movie.douban.com/subject/10002/">另一束光</a></td>
    <td>动画</td><td>日本</td><td>802人想看</td>
  </tr>
</table>`;

test("豆瓣近期上映解析与当天热度筛选", () => {
  const now = new Date("2026-08-04T04:00:00.000Z");
  const movies = parseDoubanComing(fixture, now);
  assert.equal(movies.length, 2);
  assert.equal(movies[0].releaseDate, "2026-08-04");
  assert.equal(movies[0].wishCount, 1205);
  assert.equal(selectMovieForDay(movies, now)?.id, "10001");
});

test("电影条目只解码一层 HTML 实体，越界数字实体不影响其他条目", () => {
  const html = fixture.replace("星海来信", "星海 &amp;quot; &quot; &#1114112;");
  const movies = parseDoubanComing(html, new Date("2026-08-04T04:00:00.000Z"));
  assert.deepEqual(movies.map((movie) => movie.title), ['星海 &quot; " \uFFFD', "另一束光"]);
});

test("票根接口数据不泄露片名", async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), "movie-easter-egg-"));
  try {
    const now = new Date("2026-08-04T04:00:00.000Z");
    const service = new MovieEasterEggService({
      cachePath: path.join(root, "cache.json"),
      nowProvider: () => now,
      fetchImpl: async () => new Response(fixture, { status: 200 }),
    });
    await service.init();
    const payload = service.payload(now);
    assert.equal(payload.ticket?.dateLabel, "8月4日");
    assert.equal(payload.ticket?.glyph, "projector");
    assert.equal(payload.ticket?.clues.length, 3);
    assert.equal("title" in payload.ticket, false);
    assert.equal(JSON.stringify(payload).includes("星海来信"), false);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});
