import { randomUUID } from "node:crypto";
import { mkdir, readFile, readdir, rename } from "node:fs/promises";
import path from "node:path";

const SHANGHAI_OFFSET_MS = 8 * 60 * 60 * 1000;

function shiftedDate(value) {
  return new Date(new Date(value).getTime() + SHANGHAI_OFFSET_MS);
}

function shanghaiYear(value) {
  return shiftedDate(value).getUTCFullYear();
}

function shanghaiDateKey(value) {
  return shiftedDate(value).toISOString().slice(0, 10);
}

function yearBounds(year) {
  return {
    start: Date.UTC(year, 0, 1) - SHANGHAI_OFFSET_MS,
    end: Date.UTC(year + 1, 0, 1) - SHANGHAI_OFFSET_MS,
  };
}

function formatDuration(seconds) {
  if (seconds < 3600) return Math.round(seconds / 60) + " 分钟";
  return (seconds / 3600).toFixed(seconds >= 36000 ? 0 : 1) + " 小时";
}

function longestStreak(days) {
  let longest = 0;
  let current = 0;
  for (const day of days) {
    current = day.liveSeconds > 0 || day.sessions > 0 ? current + 1 : 0;
    longest = Math.max(longest, current);
  }
  return longest;
}

function allocateSession(session, year, daily, monthly, sources, final, now) {
  const bounds = yearBounds(year);
  const rawStart = new Date(session.startedAt).getTime();
  const unknownEnd = !session.endedAt && (session.incomplete || session.round);
  const rawEnd = unknownEnd ? rawStart : new Date(session.endedAt || now).getTime();
  if (!Number.isFinite(rawStart) || !Number.isFinite(rawEnd)) return null;
  const startsInYear = rawStart >= bounds.start && rawStart < bounds.end;
  const overlapStart = Math.max(rawStart, bounds.start);
  const overlapEnd = Math.min(rawEnd, bounds.end);
  if (overlapEnd <= overlapStart && !(unknownEnd && startsInYear)) return null;

  const source = sources.get(session.sourceId) || {
    sourceId: session.sourceId,
    sourceName: session.sourceName,
    sessions: 0,
    liveSeconds: 0,
  };
  if (startsInYear) source.sessions += 1;
  source.liveSeconds += (overlapEnd - overlapStart) / 1000;
  sources.set(session.sourceId, source);

  let cursor = overlapStart;
  while (cursor < overlapEnd) {
    const shifted = shiftedDate(cursor);
    const nextDay = Date.UTC(
      shifted.getUTCFullYear(),
      shifted.getUTCMonth(),
      shifted.getUTCDate() + 1,
    ) - SHANGHAI_OFFSET_MS;
    const segmentEnd = Math.min(overlapEnd, nextDay);
    const key = shanghaiDateKey(cursor);
    const day = daily.get(key);
    day.liveSeconds += (segmentEnd - cursor) / 1000;
    const month = monthly[Number(key.slice(5, 7)) - 1];
    month.liveSeconds += (segmentEnd - cursor) / 1000;
    cursor = segmentEnd;
  }

  if (startsInYear) {
    const key = shanghaiDateKey(rawStart);
    daily.get(key).sessions += 1;
    monthly[Number(key.slice(5, 7)) - 1].sessions += 1;
  }

  return {
    ...session,
    overlapSeconds: (overlapEnd - overlapStart) / 1000,
    estimatedEnd: Boolean(!session.endedAt && final && !unknownEnd),
  };
}

export function buildAnnualReport({ year, sessions, dynamics, final = false, now = new Date() }) {
  const bounds = yearBounds(year);
  const daily = new Map();
  for (let cursor = bounds.start; cursor < bounds.end;) {
    const key = shanghaiDateKey(cursor);
    daily.set(key, { date: key, sessions: 0, liveSeconds: 0, dynamics: 0 });
    const shifted = shiftedDate(cursor);
    cursor = Date.UTC(shifted.getUTCFullYear(), shifted.getUTCMonth(), shifted.getUTCDate() + 1) - SHANGHAI_OFFSET_MS;
  }
  const monthly = Array.from({ length: 12 }, (_, index) => ({ month: index + 1, sessions: 0, liveSeconds: 0, dynamics: 0 }));
  const sourceMap = new Map();
  const includedSessions = [];
  for (const session of sessions) {
    const included = allocateSession(session, year, daily, monthly, sourceMap, final, now);
    if (included) includedSessions.push(included);
  }

  const includedDynamics = dynamics
    .filter((event) => {
      const time = new Date(event.timestamp).getTime();
      return time >= bounds.start && time < bounds.end;
    })
    .sort((left, right) => String(right.timestamp).localeCompare(String(left.timestamp)));
  const authorCounts = new Map();
  for (const event of includedDynamics) {
    const key = shanghaiDateKey(event.timestamp);
    if (daily.has(key)) daily.get(key).dynamics += 1;
    monthly[Number(key.slice(5, 7)) - 1].dynamics += 1;
    authorCounts.set(event.sourceName, (authorCounts.get(event.sourceName) || 0) + 1);
  }

  const days = [...daily.values()];
  const liveSessions = includedSessions.filter((session) => shanghaiYear(session.startedAt) === year);
  const totalLiveSeconds = includedSessions.reduce((sum, session) => sum + session.overlapSeconds, 0);
  const activeDays = days.filter((day) => day.liveSeconds > 0 || day.sessions > 0).length;
  const longestSession = includedSessions.filter(session => session.overlapSeconds > 0)
    .sort((left, right) => right.overlapSeconds - left.overlapSeconds)[0] || null;
  const busiestMonth = [...monthly].sort((left, right) =>
    (right.sessions + right.dynamics) - (left.sessions + left.dynamics) || right.liveSeconds - left.liveSeconds,
  )[0];
  const busiestDay = [...days].sort((left, right) =>
    (right.sessions + right.dynamics) - (left.sessions + left.dynamics) || right.liveSeconds - left.liveSeconds,
  )[0];
  const topDynamicAuthor = [...authorCounts.entries()].sort((left, right) => right[1] - left[1])[0] || null;
  const coverageCandidates = [
    ...includedSessions.flatMap((session) => [session.startedAt, session.endedAt].filter(Boolean)),
    ...includedDynamics.map((event) => event.timestamp),
  ].sort();
  const generatedAt = new Date(now).toISOString();
  const coverageStart = coverageCandidates[0] || null;
  const coverageEnd = coverageCandidates.at(-1) || null;
  const summary = liveSessions.length || includedDynamics.length
    ? `这一年记录了 ${liveSessions.length} 次开播、${formatDuration(totalLiveSeconds)}直播，以及 ${includedDynamics.length} 条动态。`
    : "这一年仍在等待第一束被记录的信号。";

  return {
    version: 1,
    year,
    status: final ? "final" : "draft",
    generatedAt,
    coverageStart,
    coverageEnd,
    pendingNotification: final,
    acknowledgedAt: null,
    stats: {
      liveSessions: liveSessions.length,
      totalLiveSeconds,
      activeDays,
      longestStreak: longestStreak(days),
      longestSession: longestSession ? {
        sourceName: longestSession.sourceName,
        startedAt: longestSession.startedAt,
        seconds: longestSession.overlapSeconds,
        estimated: longestSession.estimatedEnd,
      } : null,
      busiestMonth: busiestMonth && (busiestMonth.sessions || busiestMonth.dynamics) ? busiestMonth.month : null,
      busiestDay: busiestDay && (busiestDay.sessions || busiestDay.dynamics) ? busiestDay.date : null,
      sources: [...sourceMap.values()].sort((left, right) => right.liveSeconds - left.liveSeconds),
      dynamicCount: includedDynamics.length,
      dynamicActiveDays: new Set(includedDynamics.map((event) => shanghaiDateKey(event.timestamp))).size,
      topDynamicAuthor: topDynamicAuthor ? { name: topDynamicAuthor[0], count: topDynamicAuthor[1] } : null,
    },
    months: monthly,
    days,
    highlights: includedDynamics.slice(0, 3).map((event) => ({
      id: event.id,
      title: event.title,
      detail: event.detail,
      sourceName: event.sourceName,
      timestamp: event.timestamp,
      url: event.url || "",
    })),
    summary,
  };
}

export class AnnualReportStore {
  constructor({ directory, activityStore, dynamicReader, dynamicYearsReader = async () => [] }) {
    this.directory = directory;
    this.activityStore = activityStore;
    this.dynamicReader = dynamicReader;
    this.dynamicYearsReader = dynamicYearsReader;
  }

  async init() {
    await mkdir(this.directory, { recursive: true });
    return this;
  }

  filePath(year) {
    return path.join(this.directory, `${year}.json`);
  }

  async readFinal(year) {
    try {
      return JSON.parse(await readFile(this.filePath(year), "utf8"));
    } catch {
      return null;
    }
  }

  async build(year, { final = false, now = new Date() } = {}) {
    return buildAnnualReport({
      year,
      sessions: this.activityStore.list(),
      dynamics: await this.dynamicReader(year),
      final,
      now,
    });
  }

  async writeFinal(report) {
    const destination = this.filePath(report.year);
    // 年度档案是封存数据：随机临时名防并发交叉写，datasync 防断电后 rename
    // 先落盘而内容没落盘（与 event/activity store 的写盘范式对齐）。
    const temporary = `${destination}.${randomUUID()}.tmp`;
    const { open } = await import("node:fs/promises");
    const handle = await open(temporary, "w");
    await handle.writeFile(JSON.stringify(report, null, 2), "utf8");
    await handle.datasync();
    await handle.close();
    await rename(temporary, destination);
    return report;
  }

  async maybeFinalize(now = new Date()) {
    const shanghaiNow = shiftedDate(now);
    const currentYear = shanghaiNow.getUTCFullYear();
    if (
      shanghaiNow.getUTCMonth() === 0 &&
      shanghaiNow.getUTCDate() === 1 &&
      shanghaiNow.getUTCHours() === 0 &&
      shanghaiNow.getUTCMinutes() < 5
    ) {
      return [];
    }
    const activityYears = this.activityStore.years();
    const dynamicYears = await this.dynamicYearsReader();
    const candidates = [...new Set([currentYear - 1, ...activityYears, ...dynamicYears])]
      .filter((year) => Number.isInteger(year) && year < currentYear)
      .sort();
    const finalized = [];
    for (const year of candidates) {
      if (await this.readFinal(year)) continue;
      const report = await this.build(year, { final: true, now: new Date(yearBounds(year).end) });
      if (!report.coverageStart) continue;
      finalized.push(await this.writeFinal(report));
    }
    return finalized;
  }

  async get(year, now = new Date()) {
    const currentYear = shanghaiYear(now);
    if (year > currentYear || year < 2000) return null;
    if (year < currentYear) return this.readFinal(year);
    return this.build(year, { final: false, now });
  }

  async list(now = new Date()) {
    await this.maybeFinalize(now);
    const currentYear = shanghaiYear(now);
    const files = await readdir(this.directory).catch(() => []);
    const finalYears = files
      .map((name) => Number(/^([0-9]{4})\.json$/.exec(name)?.[1]))
      .filter(Boolean);
    const years = [...new Set([currentYear, ...finalYears])].sort((left, right) => right - left);
    const reports = [];
    for (const year of years) {
      const report = await this.get(year, now);
      if (!report) continue;
      reports.push({
        year,
        status: report.status,
        generatedAt: report.generatedAt,
        coverageStart: report.coverageStart,
        pendingNotification: Boolean(report.pendingNotification),
      });
    }
    return {
      currentYear,
      reports,
      pendingYear: reports.find((report) => report.pendingNotification)?.year || null,
    };
  }

  async acknowledge(year) {
    const report = await this.readFinal(year);
    if (!report) return null;
    if (!report.pendingNotification && report.acknowledgedAt) return report;
    const next = {
      ...report,
      pendingNotification: false,
      acknowledgedAt: new Date().toISOString(),
    };
    return this.writeFinal(next);
  }
}
