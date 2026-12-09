"use client";

import {
  AnimatePresence,
  LazyMotion,
  LayoutGroup,
  MotionConfig,
  animate,
  domAnimation,
  m,
  useInView,
  useMotionValue,
  useMotionValueEvent,
  useReducedMotion,
  useScroll,
  useSpring,
  useTransform,
  type MotionValue,
} from "motion/react";
import { useEffect, useMemo, useRef, useState, type RefObject } from "react";
import styles from "./annual-rewind-demo/rewind-demo.module.css";

export type AnnualReportData = {
  year: number;
  status: "draft" | "final";
  coverageStart: string | null;
  coverageEnd: string | null;
  summary: string;
  stats: {
    liveSessions: number;
    totalLiveSeconds: number;
    activeDays: number;
    longestStreak: number;
    longestSession: { sourceName: string; startedAt: string; seconds: number; estimated: boolean } | null;
    busiestMonth: number | null;
    busiestDay: string | null;
    sources: Array<{ sourceId: string; sourceName: string; sessions: number; liveSeconds: number }>;
    dynamicCount: number;
    dynamicActiveDays: number;
    topDynamicAuthor: { name: string; count: number } | null;
  };
  months: Array<{ month: number; sessions: number; liveSeconds: number; dynamics: number }>;
  days: Array<{ date: string; sessions: number; liveSeconds: number; dynamics: number }>;
  highlights: Array<{ id: string; title: string; detail: string; sourceName: string; timestamp: string; url: string }>;
};

import { buildAnnualThankYou } from "./annual-thank-you";
export { buildAnnualThankYou } from "./annual-thank-you";

type RewindSignal = {
  id: string;
  time: string;
  type: string;
  title: string;
  summary: string;
  tone: "pink" | "cyan" | "blue";
};

type RewindMonth = {
  month: number;
  monthText: string;
  label: string;
  sessions: number;
  hours: number;
  dynamics: number;
  title: string;
  caption: string;
  date: string;
  signals: RewindSignal[];
};

const MONTH_LABELS = ["一月", "二月", "三月", "四月", "五月", "六月", "七月", "八月", "九月", "十月", "十一月", "十二月"];

// 每月专属文案：[有开播时的标题, 安静月份的标题]。
// 二次元风味（副本/弹幕/新番/充能），但控制浓度不硬喊梗。
export const MONTH_TITLES: Array<[string, string]> = [
  ["新年副本开荒，首播顺利通关", "一月的直播间还在读盘中…"],
  ["寒冬限定曲目，上线即高能", "二月挂机中，等一次突然的上线"],
  ["春日活动开启，弹幕如约集合", "三月的弹幕池空空，风都在潜水"],
  ["樱花 buff 加成，好感度悄悄上涨", "四月请假条盖章：世界线暂时静止"],
  ["初夏限定回上线，人气值稳稳上扬", "五月的麦克风进入了省电模式"],
  ["期中 Boss 战，上半年的高光时刻", "六月 AFK，蝉鸣代打值班"],
  ["盛夏祭典开幕，弹幕漫过结界", "七月的热闹是别人家的祭典"],
  ["晚风和直播间，是夏日限定的羁绊", "八月掉线，信号去海边度假了"],
  ["秋季新番开播，第一集准时上线", "九月存档空白，等待新剧情解锁"],
  ["十月连轴开播，状态全程在线", "十月的直播间在回味上次的掌声"],
  ["年终冲刺副本，节奏停不下来", "十一月蓄力中，大招还在充能"],
  ["年度最终话，她唱到了最后一幕", "十二月的句号，是留给新年的彩蛋"],
];

function monthOfShanghai(timestamp: string) {
  return Number(new Intl.DateTimeFormat("en-US", { timeZone: "Asia/Shanghai", month: "numeric" }).format(new Date(timestamp)));
}

// 中文按字符折行（Canvas 没有自动换行），超出行数用省略号收尾。
function wrapCanvasText(ctx: CanvasRenderingContext2D, text: string, maxWidth: number, maxLines: number) {
  const lines: string[] = [];
  let line = "";
  for (const ch of Array.from(text)) {
    if (ctx.measureText(line + ch).width > maxWidth && line) {
      lines.push(line);
      line = ch;
      if (lines.length === maxLines) break;
    } else {
      line += ch;
    }
  }
  if (lines.length === maxLines) {
    lines[maxLines - 1] = lines[maxLines - 1].replace(/.$/, "…");
  } else if (line) {
    lines.push(line);
  }
  return lines;
}

// 分享长图跟随站点主题（html[data-theme]）：深色/浅色/粉色各一套调色板。
type SharePalette = {
  bg: [string, string, string];
  glowA: string;
  glowB: string;
  ink: string;
  inkSoft: string;
  inkFaint: string;
  inkGhost: string;
  card: string;
  cardBorder: string;
  yearFrom: string;
  yearTo: string;
  barFrom: string;
  barTo: string;
  barEmptyFrom: string;
  barEmptyTo: string;
};

const SHARE_PALETTES: Record<"dark" | "light" | "pink", SharePalette> = {
  dark: {
    bg: ["#0b0d17", "#101527", "#161b31"],
    glowA: "rgba(255, 126, 185, 0.20)",
    glowB: "rgba(96, 205, 255, 0.14)",
    ink: "#ffffff",
    inkSoft: "rgba(255, 255, 255, 0.78)",
    inkFaint: "rgba(255, 255, 255, 0.55)",
    inkGhost: "rgba(255, 255, 255, 0.35)",
    card: "rgba(255, 255, 255, 0.05)",
    cardBorder: "rgba(255, 255, 255, 0.09)",
    yearFrom: "#ffffff",
    yearTo: "#8ea2ff",
    barFrom: "#ff9ec6",
    barTo: "#8ea2ff",
    barEmptyFrom: "rgba(255, 255, 255, 0.14)",
    barEmptyTo: "rgba(255, 255, 255, 0.07)",
  },
  light: {
    bg: ["#f8f9fc", "#eef2f9", "#e8edf8"],
    glowA: "rgba(255, 158, 198, 0.30)",
    glowB: "rgba(114, 199, 255, 0.26)",
    ink: "#1d1d1f",
    inkSoft: "rgba(29, 29, 31, 0.78)",
    inkFaint: "rgba(29, 29, 31, 0.55)",
    inkGhost: "rgba(29, 29, 31, 0.35)",
    card: "rgba(255, 255, 255, 0.75)",
    cardBorder: "rgba(29, 29, 31, 0.08)",
    yearFrom: "#1d1d1f",
    yearTo: "#4c7dff",
    barFrom: "#ff8fc0",
    barTo: "#6f8bff",
    barEmptyFrom: "rgba(29, 29, 31, 0.12)",
    barEmptyTo: "rgba(29, 29, 31, 0.05)",
  },
  pink: {
    bg: ["#fff4f9", "#ffe9f2", "#ffdfee"],
    glowA: "rgba(255, 110, 180, 0.30)",
    glowB: "rgba(255, 196, 150, 0.24)",
    ink: "#571b3c",
    inkSoft: "rgba(87, 27, 60, 0.82)",
    inkFaint: "rgba(87, 27, 60, 0.58)",
    inkGhost: "rgba(87, 27, 60, 0.38)",
    card: "rgba(255, 255, 255, 0.65)",
    cardBorder: "rgba(214, 64, 132, 0.14)",
    yearFrom: "#8c2f5d",
    yearTo: "#ff7eb9",
    barFrom: "#ff7eb9",
    barTo: "#ffb27e",
    barEmptyFrom: "rgba(214, 64, 132, 0.14)",
    barEmptyTo: "rgba(214, 64, 132, 0.06)",
  },
};

function currentSharePalette(): SharePalette {
  const theme = document.documentElement.dataset.theme;
  return SHARE_PALETTES[theme === "light" ? "light" : theme === "pink" ? "pink" : "dark"];
}

// 用原生 Canvas 画分享长图：不截屏、不依赖第三方库，滚动驱动的动画布局不会影响成图。
function buildShareImage(report: AnnualReportData): string {
  const width = 1080;
  const height = 1920;
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");
  if (!ctx) return "";
  const FONT = '"MiSans", "PingFang SC", "Microsoft YaHei", system-ui, sans-serif';
  const thankYou = buildAnnualThankYou(report);
  const palette = currentSharePalette();

  const bg = ctx.createLinearGradient(0, 0, 0, height);
  bg.addColorStop(0, palette.bg[0]);
  bg.addColorStop(0.55, palette.bg[1]);
  bg.addColorStop(1, palette.bg[2]);
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, width, height);
  const glowPink = ctx.createRadialGradient(width * 0.8, 300, 0, width * 0.8, 300, 540);
  glowPink.addColorStop(0, palette.glowA);
  glowPink.addColorStop(1, "rgba(255, 126, 185, 0)");
  ctx.fillStyle = glowPink;
  ctx.fillRect(0, 0, width, height);
  const glowCyan = ctx.createRadialGradient(width * 0.14, height * 0.82, 0, width * 0.14, height * 0.82, 560);
  glowCyan.addColorStop(0, palette.glowB);
  glowCyan.addColorStop(1, "rgba(96, 205, 255, 0)");
  ctx.fillStyle = glowCyan;
  ctx.fillRect(0, 0, width, height);

  ctx.textBaseline = "alphabetic";
  ctx.fillStyle = palette.inkFaint;
  ctx.font = `600 30px ${FONT}`;
  ctx.fillText("A N N U A L   R E W I N D · 年度回响", 88, 158);

  const yearGradient = ctx.createLinearGradient(80, 220, 80, 470);
  yearGradient.addColorStop(0, palette.yearFrom);
  yearGradient.addColorStop(1, palette.yearTo);
  ctx.fillStyle = yearGradient;
  ctx.font = `800 250px ${FONT}`;
  ctx.fillText(String(report.year), 76, 428);

  ctx.fillStyle = palette.ink;
  ctx.font = `650 54px ${FONT}`;
  ctx.fillText("这一年，从最后一帧开始", 88, 540);
  ctx.fillStyle = palette.inkFaint;
  ctx.font = `400 32px ${FONT}`;
  wrapCanvasText(ctx, report.summary, width - 176, 2).forEach((line, index) => {
    ctx.fillText(line, 88, 606 + index * 48);
  });

  // 六格核心数据
  const stats: Array<[string, string]> = [
    [String(report.stats.liveSessions), "次开播"],
    [String(Math.round(report.stats.totalLiveSeconds / 3600)), "小时时长"],
    [String(report.stats.activeDays), "天亮起"],
    [String(report.stats.longestStreak), "天最长连播"],
    [String(report.stats.dynamicCount), "条动态"],
    [report.stats.busiestMonth ? report.stats.busiestMonth + " 月" : "静场", "最亮月份"],
  ];
  const cellWidth = (width - 176 - 40) / 3;
  stats.forEach(([value, label], index) => {
    const x = 88 + (index % 3) * (cellWidth + 20);
    const y = 730 + Math.floor(index / 3) * 200;
    ctx.fillStyle = palette.card;
    ctx.beginPath();
    ctx.roundRect(x, y, cellWidth, 176, 22);
    ctx.fill();
    ctx.strokeStyle = palette.cardBorder;
    ctx.stroke();
    ctx.fillStyle = palette.ink;
    ctx.font = `750 62px ${FONT}`;
    ctx.fillText(value, x + 30, y + 92);
    ctx.fillStyle = palette.inkFaint;
    ctx.font = `400 27px ${FONT}`;
    ctx.fillText(label, x + 30, y + 142);
  });

  // 十二个月的开播脉冲
  ctx.fillStyle = palette.inkFaint;
  ctx.font = `600 28px ${FONT}`;
  ctx.fillText("TWELVE CUTS · 十二个月的开播脉冲", 88, 1230);
  const byMonth = new Map(report.months.map((month) => [month.month, month.sessions]));
  const maxSessions = Math.max(1, ...report.months.map((month) => month.sessions));
  const chartLeft = 88;
  const chartBottom = 1470;
  const chartHeight = 170;
  const barGap = 16;
  const barWidth = (width - chartLeft * 2 - barGap * 11) / 12;
  for (let month = 1; month <= 12; month += 1) {
    const sessions = byMonth.get(month) || 0;
    const barHeight = Math.max(8, Math.round((sessions / maxSessions) * chartHeight));
    const x = chartLeft + (month - 1) * (barWidth + barGap);
    const barGradient = ctx.createLinearGradient(0, chartBottom - barHeight, 0, chartBottom);
    barGradient.addColorStop(0, sessions ? palette.barFrom : palette.barEmptyFrom);
    barGradient.addColorStop(1, sessions ? palette.barTo : palette.barEmptyTo);
    ctx.fillStyle = barGradient;
    ctx.beginPath();
    ctx.roundRect(x, chartBottom - barHeight, barWidth, barHeight, 8);
    ctx.fill();
    ctx.fillStyle = palette.inkGhost;
    ctx.font = `400 24px ${FONT}`;
    ctx.textAlign = "center";
    ctx.fillText(String(month), x + barWidth / 2, chartBottom + 40);
    ctx.textAlign = "left";
  }

  // 谢幕信摘录
  ctx.fillStyle = palette.inkFaint;
  ctx.font = `600 28px ${FONT}`;
  ctx.fillText("A LETTER AFTER THE LIGHTS · 谢幕之后", 88, 1590);
  ctx.fillStyle = palette.inkSoft;
  ctx.font = `400 32px ${FONT}`;
  wrapCanvasText(ctx, thankYou.paragraphs[0] || "", width - 176, 3).forEach((line, index) => {
    ctx.fillText(line, 88, 1648 + index * 52);
  });

  ctx.fillStyle = palette.ink;
  ctx.font = `650 34px ${FONT}`;
  ctx.fillText("谢谢你来过 · " + thankYou.signature, 88, 1836);
  ctx.fillStyle = palette.inkGhost;
  ctx.font = `400 24px ${FONT}`;
  ctx.textAlign = "right";
  ctx.fillText("根据本地年度记录生成 · " + (report.status === "draft" ? "记录进行中" : "年度档案已封存"), width - 88, 1836);
  ctx.textAlign = "left";

  return canvas.toDataURL("image/png");
}

function dateText(timestamp: string | null, fallback: string) {
  if (!timestamp) return fallback;
  return new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", month: "long", day: "numeric" }).format(new Date(timestamp));
}

function signalTone(sourceName: string): RewindSignal["tone"] {
  if (/抖音|douyin/i.test(sourceName)) return "cyan";
  if (/动态/.test(sourceName)) return "blue";
  return "pink";
}

function buildRewindMonths(report: AnnualReportData): RewindMonth[] {
  const byMonth = new Map(report.months.map((month) => [month.month, month]));
  return Array.from({ length: 12 }, (_, offset) => 12 - offset).map((monthNumber) => {
    const source = byMonth.get(monthNumber) ?? { month: monthNumber, sessions: 0, liveSeconds: 0, dynamics: 0 };
    const monthDays = report.days
      .filter((day) => Number(day.date.slice(5, 7)) === monthNumber)
      .sort((left, right) => (right.sessions + right.dynamics) - (left.sessions + left.dynamics));
    const highlightSignals: RewindSignal[] = report.highlights
      .filter((highlight) => monthOfShanghai(highlight.timestamp) === monthNumber)
      .slice(0, 3)
      .map((highlight) => ({
        id: highlight.id,
        time: new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", hour: "2-digit", minute: "2-digit", hour12: false }).format(new Date(highlight.timestamp)),
        type: highlight.sourceName,
        title: highlight.title,
        summary: highlight.detail,
        tone: signalTone(highlight.sourceName),
      }));
    const signals = [...highlightSignals];
    if (source.sessions > 0 && signals.length < 3) {
      signals.unshift({
        id: `live-summary-${monthNumber}`,
        time: "本月",
        type: "直播汇总",
        title: `${source.sessions} 次开播记录`,
        summary: `本月累计开播 ${source.sessions} 次，共留下 ${(source.liveSeconds / 3600).toFixed(1)} 小时现场。`,
        tone: "pink",
      });
    }
    const hasLive = source.sessions > 0;
    const hasDynamics = source.dynamics > 0;
    const isPeak = report.stats.busiestMonth === monthNumber;
    const [activeTitle, quietTitle] = MONTH_TITLES[monthNumber - 1];
    const title = isPeak
      ? "全年最高能的一幕，就在这里"
      : hasLive
        ? activeTitle
        : hasDynamics
          ? "没开播的日子，动态区还在冒泡"
          : quietTitle;
    const hours = source.liveSeconds / 3600;
    const caption = hasLive
      ? `这个月上线 ${source.sessions} 次、累计 ${hours >= 1 ? hours.toFixed(1) + " 小时" : Math.max(1, Math.round(hours * 60)) + " 分钟"}现场${hasDynamics ? `，外加 ${source.dynamics} 条动态当彩蛋` : ""}，全部收进了这一幕的存档里。`
      : hasDynamics
        ? `直播间的灯没亮，但 ${source.dynamics} 条动态替她留了言——时间线上从不缺她的消息。`
        : "这个月没有采集到活动，页面保留真实的安静——留白也是故事的一部分。";
    return {
      month: monthNumber,
      monthText: String(monthNumber).padStart(2, "0"),
      label: MONTH_LABELS[monthNumber - 1],
      sessions: source.sessions,
      hours: Number((source.liveSeconds / 3600).toFixed(1)),
      dynamics: source.dynamics,
      title,
      caption,
      date: monthDays[0] ? dateText(`${monthDays[0].date}T12:00:00+08:00`, `${monthNumber}月`) : `${monthNumber}月`,
      signals: signals.slice(0, 3),
    };
  });
}

function RewindNumber({ value, suffix = "" }: { value: number; suffix?: string }) {
  const ref = useRef<HTMLSpanElement>(null);
  const visible = useInView(ref, { once: true, amount: 0.6 });
  const reducedMotion = useReducedMotion();
  const progress = useMotionValue(reducedMotion ? value : 0);
  const display = useTransform(progress, (current) => `${Math.round(current).toLocaleString("zh-CN")}${suffix}`);

  useEffect(() => {
    if (!visible) return;
    if (reducedMotion) {
      progress.set(value);
      return;
    }
    const controls = animate(progress, value, { duration: 1.05, ease: [0.2, 0.72, 0.2, 1] });
    return () => controls.stop();
  }, [progress, reducedMotion, value, visible]);

  return <m.span ref={ref}>{display}</m.span>;
}

function RewindMonthScene({ month, exposure }: { month: RewindMonth; exposure: MotionValue<number> }) {
  const reducedMotion = useReducedMotion();
  const memoryOpacity = useTransform(exposure, [0, 0.48, 1], [1, 0.7, 0.22]);
  const memoryY = useTransform(exposure, [0, 1], [0, -24]);
  const factOpacity = useTransform(exposure, [0.18, 0.56, 1], [0, 0.48, 1]);
  const factY = useTransform(exposure, [0.18, 1], [28, 0]);
  const pathLength = useTransform(exposure, [0.1, 0.9], [0, 1]);
  const signalOpacity = useTransform(exposure, [0.55, 0.88], [0, 1]);

  return (
    <m.article className={styles.monthScene} initial={reducedMotion ? false : { opacity: 0, x: 72 }} animate={{ opacity: 1, x: 0 }} exit={reducedMotion ? undefined : { opacity: 0, x: -72 }} transition={{ duration: 0.52, ease: [0.2, 0.72, 0.2, 1] }}>
      <div className={styles.monthCopy}>
        <span>{month.monthText} / 12 · {month.label}</span>
        <h2>{month.title}</h2>
        <m.p style={reducedMotion ? undefined : { opacity: memoryOpacity, y: memoryY }}>{month.caption}</m.p>
        <m.dl style={reducedMotion ? undefined : { opacity: factOpacity, y: factY }}>
          <div><dt>开播</dt><dd>{month.sessions} 次</dd></div>
          <div><dt>时长</dt><dd>{month.hours} 小时</dd></div>
          <div><dt>动态</dt><dd>{month.dynamics} 条</dd></div>
        </m.dl>
      </div>
      <div className={styles.exposureStage}>
        <div className={styles.exposureWash} aria-hidden="true" />
        <div className={styles.ghostMonth} aria-hidden="true">{month.monthText}</div>
        <m.div className={styles.memorySentence} style={reducedMotion ? undefined : { opacity: memoryOpacity, y: memoryY }}>
          <span>MEMORY · {month.date}</span>
          <blockquote>“{month.caption}”</blockquote>
        </m.div>
        <m.div className={styles.factDrawing} style={reducedMotion ? undefined : { opacity: factOpacity }}>
          <svg viewBox="0 0 900 330" preserveAspectRatio="none" role="img" aria-label={`${month.label}数据轨迹`}>
            <m.path d="M20 240 C120 236 166 142 262 154 S380 280 482 202 S628 78 718 132 S814 252 880 82" style={reducedMotion ? undefined : { pathLength }} />
            {month.signals.map((signal, index) => {
              const points = [[180, 151], [482, 202], [718, 132]];
              const point = points[index] || points[2];
              return <m.circle cx={point[0]} cy={point[1]} r="7" style={reducedMotion ? undefined : { opacity: signalOpacity }} key={signal.id} />;
            })}
          </svg>
          <m.div className={styles.factDate} style={reducedMotion ? undefined : { opacity: signalOpacity }}><span>FACT · 事实显影</span><strong>{month.date}</strong><p>{month.sessions ? `${month.sessions} 次直播在这里留下 ${month.hours} 小时的现场。` : `${month.dynamics} 条动态构成了这个月的记录。`}</p></m.div>
          <m.div className={styles.sceneEvents} style={reducedMotion ? undefined : { opacity: signalOpacity }}>{month.signals.map((signal) => <span key={signal.id}><i data-tone={signal.tone} />{signal.time} · {signal.type}</span>)}</m.div>
        </m.div>
        <div className={styles.exposureLegend}><span>记忆</span><i /><span>事实</span></div>
      </div>
    </m.article>
  );
}

function RewindMonthStory({ months, activeMonth, onActiveMonth, containerRef }: { months: RewindMonth[]; activeMonth: number; onActiveMonth: (index: number) => void; containerRef: RefObject<HTMLDivElement | null> }) {
  const storyRef = useRef<HTMLElement>(null);
  const reducedMotion = useReducedMotion();
  const staticExposure = useMotionValue(1);
  const { scrollYProgress } = useScroll({ container: containerRef, target: storyRef, offset: ["start start", "end end"] });
  const rawExposure = useTransform(scrollYProgress, (value) => {
    if (value >= 0.999) return 1;
    const scaled = value * months.length;
    const local = scaled - Math.floor(scaled);
    return Math.max(0, Math.min(1, (local - 0.12) / 0.78));
  });
  const exposure = useSpring(rawExposure, { stiffness: 110, damping: 28, mass: 0.34 });

  useMotionValueEvent(scrollYProgress, "change", (value) => {
    const next = Math.min(months.length - 1, Math.floor(value * months.length));
    if (next !== activeMonth) onActiveMonth(next);
  });

  return (
    <section ref={storyRef} className={`${styles.monthStory} ${styles.embedStory}`} data-rewind-story aria-label="十二个月倒带故事">
      <div className={styles.storySticky}>
        <div className={styles.storyLabel}><span>TWELVE CUTS</span><strong>滚动，时间会自己向回走</strong></div>
        <AnimatePresence mode="sync" initial={false}>
          <RewindMonthScene month={months[activeMonth]} exposure={reducedMotion ? staticExposure : exposure} key={months[activeMonth].month} />
        </AnimatePresence>
        <div className={styles.storyCounter} aria-live="polite"><span>{String(activeMonth + 1).padStart(2, "0")}</span><i>/</i><span>12</span></div>
      </div>
      <div className={styles.monthSteps} aria-hidden="true">{months.map((month) => <div key={month.month} />)}</div>
    </section>
  );
}

function RewindHighlights({ report }: { report: AnnualReportData }) {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  return (
    <section className={styles.eventCuts}>
      <div className={styles.eventHeading}><span className={styles.eyebrow}>EVENT CUTS · 事件剪辑</span><h2>被时间留下的真实片段</h2><p>这里仅展示已经保存的动态高光。点击记录，会在原位置展开完整内容。</p></div>
      {report.highlights.length ? <LayoutGroup><div className={styles.eventList}>
        {report.highlights.slice(0, 8).map((highlight, index) => {
          const open = selectedId === highlight.id;
          return <m.article className={`${styles.eventItem}${open ? ` ${styles.eventOpen}` : ""}`} layout layoutId={`annual-rewind-${highlight.id}`} transition={{ layout: { duration: 0.42, ease: [0.2, 0.72, 0.2, 1] } }} key={highlight.id}>
            <button type="button" onClick={() => setSelectedId(open ? null : highlight.id)} aria-expanded={open}>
              <span>{String(index + 1).padStart(2, "0")}</span><i data-tone={signalTone(highlight.sourceName)} /><div><small>{dateText(highlight.timestamp, "")} · {highlight.sourceName}</small><strong>{highlight.title}</strong></div><em>{open ? "收起" : "阅读"} ↗</em>
            </button>
            <AnimatePresence initial={false}>{open && <m.div className={styles.eventDetail} initial={{ opacity: 0, y: -12 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -8 }} transition={{ duration: 0.28 }}><p>{highlight.detail}</p><dl><div><dt>日期</dt><dd>{new Date(highlight.timestamp).toLocaleString("zh-CN")}</dd></div><div><dt>来源</dt><dd>{highlight.sourceName}</dd></div><div><dt>保存状态</dt><dd>已记录</dd></div></dl>{highlight.url && <a className={styles.eventSource} href={highlight.url} target="_blank" rel="noreferrer">查看原动态 ↗</a>}</m.div>}</AnimatePresence>
          </m.article>;
        })}
      </div></LayoutGroup> : <div className={styles.emptyEvents}><strong>这一页暂时保持安静</strong><p>真实动态到达后，会在这里成为可展开的年度片段。</p></div>}
    </section>
  );
}

export function AnnualRewind({ report }: { report: AnnualReportData }) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const [activeMonth, setActiveMonth] = useState(0);
  const [shareUrl, setShareUrl] = useState<string | null>(null);
  const [canShareFile, setCanShareFile] = useState(false);
  const months = useMemo(() => buildRewindMonths(report), [report]);
  const endingDate = dateText(report.coverageEnd, "12月31日");
  const startingDate = dateText(report.coverageStart, "这一年的第一天");
  const thankYou = buildAnnualThankYou(report);

  const openShare = () => {
    const url = buildShareImage(report);
    if (!url) return;
    setShareUrl(url);
    // Web Share API 支持带文件才显示“分享”按钮（桌面 Chrome/Edge 与移动端）。
    setCanShareFile(typeof navigator.canShare === "function"
      && navigator.canShare({ files: [new File([], "probe.png", { type: "image/png" })] }));
  };

  const downloadShare = () => {
    if (!shareUrl) return;
    const link = document.createElement("a");
    link.href = shareUrl;
    link.download = `年度回响-${report.year}.png`;
    link.click();
  };

  const shareImage = async () => {
    if (!shareUrl) return;
    try {
      const blob = await (await fetch(shareUrl)).blob();
      const file = new File([blob], `年度回响-${report.year}.png`, { type: "image/png" });
      await navigator.share({ files: [file], title: `年度回响 · ${report.year}` });
    } catch { /* 用户取消分享或系统不支持，不打断 */ }
  };

  const scrollToMonth = (index: number) => {
    const container = scrollRef.current;
    const story = container?.querySelector<HTMLElement>("[data-rewind-story]");
    if (!container || !story) return;
    const max = story.offsetHeight - container.clientHeight;
    container.scrollTo({ top: story.offsetTop + (max * index) / 11, behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  };

  return (
    <LazyMotion features={domAnimation} strict>
      <MotionConfig reducedMotion="user">
        <div ref={scrollRef} className={`${styles.embed} annual-rewind-scroll`} tabIndex={0} onKeyDown={(event) => {
          if (event.key === "ArrowRight" || event.key === "ArrowDown") {
            event.preventDefault();
            scrollToMonth(Math.min(11, activeMonth + 1));
          } else if (event.key === "ArrowLeft" || event.key === "ArrowUp") {
            event.preventDefault();
            scrollToMonth(Math.max(0, activeMonth - 1));
          }
        }}>
          <section className={styles.opening}>
            <m.div className={styles.openingAura} initial={{ opacity: 0, scale: 1.05 }} animate={{ opacity: 1, scale: 1 }} transition={{ duration: 1.1, ease: [0.2, 0.72, 0.2, 1] }} />
            <div className={styles.openingCopy}><m.span className={styles.eyebrow} initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }}>ANNUAL REWIND · {report.year}</m.span><h1><m.span initial={{ opacity: 0, x: 32 }} animate={{ opacity: 1, x: 0 }}>这一年</m.span><m.strong initial={{ opacity: 0, x: -46 }} animate={{ opacity: 1, x: 0 }}>从最后一帧开始</m.strong></h1><m.p initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }}>{report.summary}</m.p></div>
            <div className={styles.openingDate} aria-hidden="true"><b>{String(new Date(report.coverageEnd || `${report.year}-12-31`).getMonth() + 1).padStart(2, "0")}</b><span>{String(new Date(report.coverageEnd || `${report.year}-12-31`).getDate()).padStart(2, "0")}</span></div>
            <button className={styles.scrollCueButton} type="button" onClick={() => scrollRef.current?.querySelector<HTMLElement>("[data-rewind-ending]")?.scrollIntoView({ behavior: "smooth", block: "start" })}><span>继续向下倒带</span><i>↓</i></button>
          </section>
          <section className={styles.ending} data-rewind-ending>
            <m.div className={styles.endingIntro} initial={{ opacity: 0, y: 35 }} whileInView={{ opacity: 1, y: 0 }} viewport={{ once: true, amount: 0.45 }}><span className={styles.eyebrow}>ENDING FIRST · 先看结局</span><h2>散落的现场<br />在这里重新连成时间</h2><p>{report.status === "draft" ? "演出仍在继续，页面会随真实记录更新。" : "这一年的数据已经封存，每次回来都会停在同一个结局。"}</p></m.div>
            <div className={styles.statLine}><div><span>累计开播</span><strong><RewindNumber value={report.stats.liveSessions} suffix=" 次" /></strong></div><div><span>累计时长</span><strong><RewindNumber value={Math.round(report.stats.totalLiveSeconds / 3600)} suffix=" 小时" /></strong></div><div><span>动态记录</span><strong><RewindNumber value={report.stats.dynamicCount} suffix=" 条" /></strong></div><div><span>最亮月份</span><strong>{report.stats.busiestMonth ? `${report.stats.busiestMonth} 月` : "静场"}</strong></div></div>
          </section>
          <RewindMonthStory months={months} activeMonth={activeMonth} onActiveMonth={setActiveMonth} containerRef={scrollRef} />
          <RewindHighlights report={report} />
          <section className={styles.thankLetter}>
            <div className={styles.letterYear} aria-hidden="true">{report.year}</div>
            <m.div className={styles.letterCopy} initial={{ opacity: 0, y: 34 }} whileInView={{ opacity: 1, y: 0 }} viewport={{ once: true, amount: 0.38 }}>
              <span className={styles.eyebrow}>A LETTER AFTER THE LIGHTS · 谢幕之后</span>
              <h2>{thankYou.greeting}</h2>
              {thankYou.paragraphs.map((paragraph) => <p key={paragraph}>{paragraph}</p>)}
              <footer><span>谢谢你来过</span><strong>{thankYou.signature}</strong><small>根据本地年度记录生成</small></footer>
            </m.div>
          </section>
          <section className={styles.finale}><div className={styles.finaleDate} aria-hidden="true">01</div><m.div initial={{ opacity: 0, y: 30 }} whileInView={{ opacity: 1, y: 0 }} viewport={{ once: true, amount: 0.45 }}><span className={styles.eyebrow}>THE FIRST FRAME · {startingDate}</span><h2>倒带结束<br />故事从这里重新开始</h2><p>{report.summary}</p><nav><button type="button" onClick={() => scrollRef.current?.scrollTo({ top: 0, behavior: "smooth" })}>重新倒带 ↑</button><button type="button" onClick={openShare}>导出长图 ⤓</button><span>{endingDate} · {report.status === "draft" ? "记录进行中" : "年度档案已封存"}</span></nav></m.div></section>
          {shareUrl && (
            <div className={styles.shareOverlay} role="presentation" onMouseDown={() => setShareUrl(null)}>
              <div className={styles.shareDialog} role="dialog" aria-modal="true" aria-label="年度回响分享长图" onMouseDown={(event) => event.stopPropagation()}>
                <div className={styles.shareHead}>
                  <div><span>SHARE CARD</span><strong>年度回响 · {report.year} 长图</strong></div>
                  <button type="button" onClick={() => setShareUrl(null)} aria-label="关闭分享预览">×</button>
                </div>
                <div className={styles.sharePreview}>
                  {/* eslint-disable-next-line @next/next/no-img-element -- canvas 生成的 data URL，无需 next/image 优化 */}
                  <img src={shareUrl} alt={`年度回响 ${report.year} 分享长图`} />
                </div>
                <div className={styles.shareActions}>
                  <button type="button" onClick={downloadShare}>保存长图 ⤓</button>
                  {canShareFile && <button type="button" onClick={shareImage}>分享给好友 ↗</button>}
                  <small>长图在本机生成，不会上传到任何服务器。</small>
                </div>
              </div>
            </div>
          )}
        </div>
      </MotionConfig>
    </LazyMotion>
  );
}
