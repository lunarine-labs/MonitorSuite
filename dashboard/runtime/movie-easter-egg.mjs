import { randomUUID } from "node:crypto";
import { mkdir, readFile, rename, writeFile } from "node:fs/promises";
import path from "node:path";

const DOUBAN_COMING_URL = "https://movie.douban.com/coming";
const REFRESH_MS = 12 * 60 * 60 * 1000;

function decodeHtml(value) {
  return String(value || "")
    .replace(/<br\s*\/?\s*>/gi, " ")
    .replace(/<[^>]+>/g, " ")
    .replace(/&(?:nbsp|amp|quot|apos|#\d+);/gi, (entity) => {
      const name = entity.slice(1, -1).toLowerCase();
      switch (name) {
        case "nbsp": return " ";
        case "amp": return "&";
        case "quot": return '"';
        case "apos": return "'";
        default: {
          const code = Number(name.slice(1));
          return code > 0x10ffff || (code >= 0xd800 && code <= 0xdfff)
            ? "\uFFFD"
            : String.fromCodePoint(code);
        }
      }
    })
    .replace(/\s+/g, " ")
    .trim();
}

function shanghaiParts(date) {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(date);
  return Object.fromEntries(parts.map((part) => [part.type, part.value]));
}

function shanghaiDay(date) {
  const { year, month, day } = shanghaiParts(date);
  return `${year}-${month}-${day}`;
}

function normalizeReleaseDate(text, now) {
  const full = String(text).match(/(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日/);
  if (full) return `${full[1]}-${String(full[2]).padStart(2, "0")}-${String(full[3]).padStart(2, "0")}`;
  const short = String(text).match(/(\d{1,2})\s*月\s*(\d{1,2})\s*日/);
  if (!short) return null;
  const current = shanghaiParts(now);
  let year = Number(current.year);
  const month = Number(short[1]);
  const day = Number(short[2]);
  const candidate = Date.UTC(year, month - 1, day);
  const today = Date.UTC(Number(current.year), Number(current.month) - 1, Number(current.day));
  if (candidate < today - 60 * 86400000) year += 1;
  return `${year}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
}

export function parseDoubanComing(html, now = new Date()) {
  const rows = [];
  for (const match of String(html || "").matchAll(/<tr\b[^>]*>([\s\S]*?)<\/tr>/gi)) {
    const row = match[1];
    const cells = [...row.matchAll(/<td\b[^>]*>([\s\S]*?)<\/td>/gi)].map((cell) => decodeHtml(cell[1]));
    if (cells.length < 5) continue;
    const releaseDate = normalizeReleaseDate(cells[0], now);
    const subject = row.match(/\/subject\/(\d+)/i);
    if (!releaseDate || !subject) continue;
    const wishMatch = cells[cells.length - 1].match(/([\d,]+)\s*人?\s*想看/);
    const title = cells[1].replace(/\s*\/\s*.+$/, "").trim();
    if (!title) continue;
    rows.push({
      id: subject[1],
      releaseDate,
      title,
      genres: cells[2].split("/").map((item) => item.trim()).filter(Boolean),
      region: cells[3],
      wishCount: wishMatch ? Number(wishMatch[1].replace(/,/g, "")) : 0,
    });
  }
  return rows;
}

export function buildMovieClues(movie) {
  const genres = new Set(movie?.genres || []);
  let first = "有一卷胶片，正等最后一格亮起来。";
  if (genres.has("科幻")) first = "下一束光，来自还没抵达的时代。";
  else if (genres.has("悬疑") || genres.has("犯罪")) first = "银幕熄灭前，没有人说出完整的真相。";
  else if (genres.has("动画")) first = "画出来的世界，今晚会比现实更早醒来。";
  else if (genres.has("爱情")) first = "有人把没说出口的话，藏进了两个小时的黑暗。";
  else if (genres.has("动作")) first = "灯暗下去以后，心跳会替对白先响起来。";
  else if (genres.has("喜剧")) first = "有人准备在黑暗里，偷偷把笑声点亮。";
  else if (genres.has("剧情")) first = "今晚，有一段人生借走了银幕。";
  return [
    first,
    "今天，某段故事终于离开预告。",
    "如果今晚路过影院，别急着回家。",
  ];
}

export function selectMovieForDay(movies, now = new Date()) {
  const today = shanghaiDay(now);
  return [...(movies || [])]
    .filter((movie) => movie.releaseDate === today)
    .sort((a, b) => (b.wishCount || 0) - (a.wishCount || 0))[0] || null;
}

export class MovieEasterEggService {
  constructor({ cachePath, fetchImpl = fetch, nowProvider = () => new Date(), refreshMs = REFRESH_MS } = {}) {
    this.cachePath = cachePath;
    this.fetchImpl = fetchImpl;
    this.nowProvider = nowProvider;
    this.refreshMs = refreshMs;
    this.timer = null;
    this.refreshing = null;
    this.cache = { fetchedAt: null, source: "douban-coming", movies: [] };
  }

  async init() {
    try {
      const saved = JSON.parse(await readFile(this.cachePath, "utf8"));
      if (Array.isArray(saved?.movies)) this.cache = saved;
    } catch {
      // First run has no cache yet.
    }
    const age = this.cache.fetchedAt ? Date.now() - Date.parse(this.cache.fetchedAt) : Infinity;
    if (age >= this.refreshMs) await this.refresh().catch(() => {});
  }

  start() {
    if (this.timer) return;
    this.timer = setInterval(() => { void this.refresh().catch(() => {}); }, this.refreshMs);
    this.timer.unref?.();
  }

  stop() {
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
  }

  async refresh() {
    if (this.refreshing) return this.refreshing;
    this.refreshing = (async () => {
      const response = await this.fetchImpl(DOUBAN_COMING_URL, {
        headers: {
          "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/138 Safari/537.36",
          "Accept-Language": "zh-CN,zh;q=0.9",
        },
        signal: AbortSignal.timeout(8000),
      });
      if (!response.ok) throw new Error(`Douban HTTP ${response.status}`);
      const movies = parseDoubanComing(await response.text(), this.nowProvider());
      if (!movies.length) throw new Error("Douban coming-soon page returned no movies");
      this.cache = { fetchedAt: new Date().toISOString(), source: "douban-coming", movies };
      await mkdir(path.dirname(this.cachePath), { recursive: true });
      const temporary = `${this.cachePath}.${randomUUID()}.tmp`;
      await writeFile(temporary, `${JSON.stringify(this.cache, null, 2)}\n`, "utf8");
      await rename(temporary, this.cachePath);
      return this.cache;
    })();
    try {
      return await this.refreshing;
    } finally {
      this.refreshing = null;
    }
  }

  payload(now = this.nowProvider()) {
    const movie = selectMovieForDay(this.cache.movies, now);
    return {
      fetchedAt: this.cache.fetchedAt,
      source: this.cache.source,
      ticket: movie ? {
        id: `${movie.id}:${movie.releaseDate}`,
        releaseDate: movie.releaseDate,
        dateLabel: `${Number(movie.releaseDate.slice(5, 7))}月${Number(movie.releaseDate.slice(8, 10))}日`,
        glyph: "projector",
        clues: buildMovieClues(movie),
      } : null,
    };
  }
}
