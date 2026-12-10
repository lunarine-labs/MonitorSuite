"use client";

import Link from "next/link";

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
import { useEffect, useMemo, useRef, useState } from "react";
import styles from "../../app/annual-rewind-layout.module.css";

type RewindEvent = {
  id: string;
  time: string;
  type: "B站直播" | "抖音直播" | "B站动态";
  title: string;
  summary: string;
  tone: "pink" | "cyan" | "blue";
};

type RewindMonth = {
  month: string;
  label: string;
  sessions: number;
  hours: number;
  dynamics: number;
  title: string;
  caption: string;
  date: string;
  events: RewindEvent[];
};

const MONTHS: RewindMonth[] = [
  {
    month: "12", label: "十二月", sessions: 3, hours: 9.6, dynamics: 18, date: "12 月 31 日",
    title: "最后一束光还没有散场", caption: "年末的三次开播，把这一年的轨迹轻轻合拢。",
    events: [
      { id: "12-live", time: "20:03", type: "B站直播", title: "示例主播 · 年末夜谈", summary: "从今年最后一场直播开始倒带，房间的灯光持续了两小时四十七分钟。", tone: "pink" },
      { id: "12-post", time: "22:58", type: "B站动态", title: "发布年末视频动态", summary: "在直播结束后十一分钟，动态补上了这一年的最后一句话。", tone: "blue" },
    ],
  },
  {
    month: "11", label: "十一月", sessions: 1, hours: 2.1, dynamics: 11, date: "11 月 19 日",
    title: "安静也是一种抵达", caption: "一次短暂开播，十一条动态，留下恰到好处的呼吸。",
    events: [
      { id: "11-douyin", time: "19:42", type: "抖音直播", title: "示例主播 · 临时开播", summary: "没有预告的短直播，成为十一月唯一一段真实现场。", tone: "cyan" },
      { id: "11-post", time: "21:16", type: "B站动态", title: "深夜随记", summary: "平静月份里的第十一条动态，没有高潮，但仍然值得保存。", tone: "blue" },
    ],
  },
  {
    month: "10", label: "十月", sessions: 4, hours: 14.8, dynamics: 23, date: "10 月 22 日",
    title: "秋天把信号拉得很长", caption: "直播与动态在同一天交叠，成为本月最清晰的一帧。",
    events: [
      { id: "10-live", time: "18:36", type: "B站直播", title: "秋日主题直播", summary: "一次持续四小时的长直播，让十月的轨迹突然拉长。", tone: "pink" },
      { id: "10-post", time: "23:05", type: "B站动态", title: "直播切片更新", summary: "直播结束后发布的视频动态，与当天的现场形成完整闭环。", tone: "blue" },
    ],
  },
  {
    month: "09", label: "九月", sessions: 2, hours: 6.4, dynamics: 15, date: "9 月 14 日",
    title: "九月有一段蓝色回声", caption: "两次开播沿着夜色发生，动态在第二天继续回应。",
    events: [
      { id: "09-douyin", time: "20:18", type: "抖音直播", title: "周末随聊", summary: "抖音轨道在九月第一次亮起，现场延续到深夜。", tone: "cyan" },
      { id: "09-post", time: "10:24", type: "B站动态", title: "翌日直播回顾", summary: "第二天发布的动态，让前一晚的现场继续向前延伸。", tone: "blue" },
    ],
  },
  {
    month: "08", label: "八月", sessions: 6, hours: 21.5, dynamics: 31, date: "8 月 16 日",
    title: "盛夏保持高亮", caption: "六场直播与三十一条动态，让八月成为全年第二热烈的章节。",
    events: [
      { id: "08-live", time: "19:30", type: "B站直播", title: "盛夏特别直播", summary: "两条平台轨道在这一天靠得很近，留下八月最亮的节点。", tone: "pink" },
      { id: "08-douyin", time: "21:05", type: "抖音直播", title: "随心聊天与点歌", summary: "抖音直播接续出现，形成当晚第二段现场。", tone: "cyan" },
    ],
  },
  {
    month: "07", label: "七月", sessions: 8, hours: 32.7, dynamics: 42, date: "7 月 21 日",
    title: "这一年的中心正在发光", caption: "全年最密集的月份。直播、动态与两条平台轨道在这里汇合。",
    events: [
      { id: "07-live", time: "20:03", type: "B站直播", title: "示例主播 · 夏日夜谈", summary: "全年最长的一段连续现场，成为年度回响中最明亮的一帧。", tone: "pink" },
      { id: "07-post", time: "21:14", type: "B站动态", title: "发布一条视频动态", summary: "直播进行中发布的动态，让两个时间信号在同一刻重合。", tone: "blue" },
      { id: "07-douyin", time: "22:47", type: "抖音直播", title: "示例主播 · 直播结束", summary: "抖音轨道在夜里收束，七月的高峰由此完成。", tone: "cyan" },
    ],
  },
  {
    month: "06", label: "六月", sessions: 3, hours: 10.2, dynamics: 20, date: "6 月 8 日",
    title: "夏天从一次开播开始", caption: "晚风出现以前，六月已经留下三段连续的现场。",
    events: [
      { id: "06-live", time: "19:08", type: "B站直播", title: "六月第一场直播", summary: "初夏的第一次信号，持续时间不长，却打开了接下来的密集章节。", tone: "pink" },
      { id: "06-post", time: "22:11", type: "B站动态", title: "开播后的晚风", summary: "当天最后一条动态，为直播留下轻柔的尾声。", tone: "blue" },
    ],
  },
  {
    month: "05", label: "五月", sessions: 2, hours: 5.9, dynamics: 16, date: "5 月 17 日",
    title: "五月在缓慢升温", caption: "没有高潮，但每次更新都把时间向前推了一点。",
    events: [
      { id: "05-douyin", time: "20:26", type: "抖音直播", title: "周五临时直播", summary: "五月的第一场现场来自抖音，像一次没有预告的升温。", tone: "cyan" },
      { id: "05-post", time: "13:02", type: "B站动态", title: "五月日常更新", summary: "普通的日常动态，在年度里成为安静月份的坐标。", tone: "blue" },
    ],
  },
  {
    month: "04", label: "四月", sessions: 1, hours: 3.3, dynamics: 12, date: "4 月 9 日",
    title: "一场很长的春日直播", caption: "本月只有一场，却成为上半年最长的一次停留。",
    events: [
      { id: "04-live", time: "19:42", type: "B站直播", title: "春日长直播", summary: "数量最少并不意味着分量最轻，这一场独自撑起了整个四月。", tone: "pink" },
      { id: "04-post", time: "23:18", type: "B站动态", title: "直播结束后的记录", summary: "一条简短动态，为这次长时间停留补上准确句点。", tone: "blue" },
    ],
  },
  {
    month: "03", label: "三月", sessions: 2, hours: 7.1, dynamics: 19, date: "3 月 18 日",
    title: "春天开始有了形状", caption: "动态先抵达，直播随后亮起，三月因此拥有两层颜色。",
    events: [
      { id: "03-post", time: "12:36", type: "B站动态", title: "春日视频发布", summary: "动态先于直播出现，给三月铺下第一层颜色。", tone: "blue" },
      { id: "03-live", time: "20:12", type: "B站直播", title: "春日夜谈", summary: "当晚的直播让白天的动态从记录变成完整章节。", tone: "pink" },
    ],
  },
  {
    month: "02", label: "二月", sessions: 0, hours: 0, dynamics: 7, date: "2 月 24 日",
    title: "没有开播的月份仍有回声", caption: "七条动态安静经过，没有为了完整而虚构任何现场。",
    events: [
      { id: "02-post-a", time: "10:07", type: "B站动态", title: "二月近况更新", summary: "没有直播信号，真实动态依然构成这个月的全部记录。", tone: "blue" },
      { id: "02-post-b", time: "18:22", type: "B站动态", title: "短视频发布", summary: "安静不是空白，它只是用另一种密度被保存下来。", tone: "blue" },
    ],
  },
  {
    month: "01", label: "一月", sessions: 1, hours: 2.6, dynamics: 9, date: "1 月 6 日",
    title: "第一帧并不知道结局", caption: "从一次普通开播开始，这一年慢慢拥有了自己的时间线。",
    events: [
      { id: "01-live", time: "19:57", type: "B站直播", title: "2026 年第一场直播", summary: "当时它只是一场普通直播，倒带到这里才发现，它是整个故事的起点。", tone: "pink" },
      { id: "01-post", time: "22:46", type: "B站动态", title: "新年第一条动态", summary: "第一场直播结束后，这条动态留下年度时间线的第二个坐标。", tone: "blue" },
    ],
  },
];

const HIGHLIGHT_IDS = ["12-live", "10-live", "08-douyin", "07-live", "07-post", "04-live", "02-post-a", "01-live"];

function AnimatedNumber({ value, suffix = "" }: { value: number; suffix?: string }) {
  const ref = useRef<HTMLSpanElement>(null);
  const visible = useInView(ref, { once: true, amount: 0.6 });
  const reducedMotion = useReducedMotion();
  const motionValue = useMotionValue(reducedMotion ? value : 0);
  const display = useTransform(motionValue, (current) => `${Math.round(current).toLocaleString("zh-CN")}${suffix}`);

  useEffect(() => {
    if (!visible) return;
    if (reducedMotion) {
      motionValue.set(value);
      return;
    }
    const controls = animate(motionValue, value, { duration: 1.15, ease: [0.2, 0.72, 0.2, 1] });
    return () => controls.stop();
  }, [motionValue, reducedMotion, value, visible]);

  return <m.span ref={ref}>{display}</m.span>;
}

function OpeningSection() {
  return (
    <section className={styles.opening} aria-labelledby="rewind-opening-title">
      <m.div className={styles.openingAura} initial={{ opacity: 0, scale: 1.05 }} animate={{ opacity: 1, scale: 1 }} transition={{ duration: 1.1, ease: [0.2, 0.72, 0.2, 1] }} />
      <div className={styles.openingCopy}>
        <m.span className={styles.eyebrow} initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.14 }}>ANNUAL REWIND · 2026</m.span>
        <h1 id="rewind-opening-title"><m.span initial={{ opacity: 0, x: 32 }} animate={{ opacity: 1, x: 0 }} transition={{ delay: 0.18 }}>这一年</m.span><m.strong initial={{ opacity: 0, x: -46 }} animate={{ opacity: 1, x: 0 }} transition={{ delay: 0.28 }}>从最后一帧开始</m.strong></h1>
        <m.p initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.38 }}>先看见结局，再沿着时间倒回每一次开播与动态。</m.p>
      </div>
      <div className={styles.openingDate} aria-hidden="true"><m.b initial={{ opacity: 0, y: 45 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.18, duration: 0.9 }}>12</m.b><m.span initial={{ opacity: 0, y: -30 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.3, duration: 0.9 }}>31</m.span></div>
      <a className={styles.scrollCue} href="#annual-ending"><span>继续向下倒带</span><i>↓</i></a>
    </section>
  );
}

function AnnualEndingSection() {
  const stats = [
    { label: "累计开播", value: 33, suffix: " 次" },
    { label: "累计时长", value: 116, suffix: " 小时" },
    { label: "动态记录", value: 223, suffix: " 条" },
    { label: "最亮月份", value: 7, suffix: " 月" },
  ];
  return (
    <section id="annual-ending" className={styles.ending}>
      <m.div className={styles.endingIntro} initial={{ opacity: 0, y: 35 }} whileInView={{ opacity: 1, y: 0 }} viewport={{ once: true, amount: 0.45 }}>
        <span className={styles.eyebrow}>ENDING FIRST · 先看结局</span>
        <h2>你把普通的日子<br />连成了一条有光的路</h2>
        <p>这不是成绩单。它只负责把散落在一年里的现场，重新放回同一条时间线上。</p>
      </m.div>
      <div className={styles.statLine}>
        {stats.map((stat, index) => <m.div initial={{ opacity: 0, y: 22 }} whileInView={{ opacity: 1, y: 0 }} viewport={{ once: true }} transition={{ delay: index * 0.08 }} key={stat.label}><span>{stat.label}</span><strong><AnimatedNumber value={stat.value} suffix={stat.suffix} /></strong></m.div>)}
      </div>
    </section>
  );
}

function MonthScene({ month, exposure }: { month: RewindMonth; exposure: MotionValue<number> }) {
  const reducedMotion = useReducedMotion();
  const memoryOpacity = useTransform(exposure, [0, 0.48, 1], [1, 0.7, 0.22]);
  const memoryY = useTransform(exposure, [0, 1], [0, -24]);
  const factOpacity = useTransform(exposure, [0.18, 0.56, 1], [0, 0.48, 1]);
  const factY = useTransform(exposure, [0.18, 1], [28, 0]);
  const pathLength = useTransform(exposure, [0.1, 0.9], [0, 1]);
  const eventOpacity = useTransform(exposure, [0.55, 0.88], [0, 1]);

  return (
    <m.article className={styles.monthScene} initial={reducedMotion ? false : { opacity: 0, x: 72 }} animate={{ opacity: 1, x: 0 }} exit={reducedMotion ? undefined : { opacity: 0, x: -72 }} transition={{ duration: 0.52, ease: [0.2, 0.72, 0.2, 1] }}>
      <div className={styles.monthCopy}>
        <span>{month.month} / 12 · {month.label}</span>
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
        <div className={styles.ghostMonth} aria-hidden="true">{month.month}</div>
        <m.div className={styles.memorySentence} style={reducedMotion ? undefined : { opacity: memoryOpacity, y: memoryY }}>
          <span>MEMORY · {month.date}</span>
          <blockquote>“{month.caption}”</blockquote>
        </m.div>
        <m.div className={styles.factDrawing} style={reducedMotion ? undefined : { opacity: factOpacity }}>
          <svg viewBox="0 0 900 330" preserveAspectRatio="none" role="img" aria-label={`${month.label}事件时间轨迹`}>
            <m.path d="M20 240 C120 236 166 142 262 154 S380 280 482 202 S628 78 718 132 S814 252 880 82" style={reducedMotion ? undefined : { pathLength }} />
            {month.events.map((event, index) => {
              const points = [[180, 151], [482, 202], [718, 132]];
              const point = points[index] || points[2];
              return <m.circle cx={point[0]} cy={point[1]} r="7" style={reducedMotion ? undefined : { opacity: eventOpacity }} key={event.id} />;
            })}
          </svg>
          <m.div className={styles.factDate} style={reducedMotion ? undefined : { opacity: eventOpacity }}><span>FACT · 事实显影</span><strong>{month.date}</strong><p>{month.sessions ? `${month.sessions} 次直播在这里留下 ${month.hours} 小时的现场。` : "本月没有直播，七条动态仍然构成完整记录。"}</p></m.div>
          <m.div className={styles.sceneEvents} style={reducedMotion ? undefined : { opacity: eventOpacity }}>{month.events.map((event) => <span key={event.id}><i data-tone={event.tone} />{event.time} · {event.type}</span>)}</m.div>
        </m.div>
        <div className={styles.exposureLegend}><span>记忆</span><i /><span>事实</span></div>
      </div>
    </m.article>
  );
}

function MonthStory({ activeMonth, onActiveMonth }: { activeMonth: number; onActiveMonth: (index: number) => void }) {
  const storyRef = useRef<HTMLElement>(null);
  const reducedMotion = useReducedMotion();
  const staticExposure = useMotionValue(1);
  const { scrollYProgress } = useScroll({ target: storyRef, offset: ["start start", "end end"] });
  const rawExposure = useTransform(scrollYProgress, (value) => {
    if (value >= 0.999) return 1;
    const scaled = value * MONTHS.length;
    const local = scaled - Math.floor(scaled);
    return Math.max(0, Math.min(1, (local - 0.12) / 0.78));
  });
  const exposure = useSpring(rawExposure, { stiffness: 110, damping: 28, mass: 0.34 });

  useMotionValueEvent(scrollYProgress, "change", (value) => {
    const next = Math.min(MONTHS.length - 1, Math.floor(value * MONTHS.length));
    if (next !== activeMonth) onActiveMonth(next);
  });

  return (
    <section ref={storyRef} className={styles.monthStory} aria-label="十二个月倒带故事">
      <div className={styles.storySticky}>
        <div className={styles.storyLabel}><span>TWELVE CUTS</span><strong>滚动，时间会自己向回走</strong></div>
        <AnimatePresence mode="sync" initial={false}>
          <MonthScene month={MONTHS[activeMonth]} exposure={reducedMotion ? staticExposure : exposure} key={MONTHS[activeMonth].month} />
        </AnimatePresence>
        <div className={styles.storyCounter} aria-live="polite"><span>{String(activeMonth + 1).padStart(2, "0")}</span><i>/</i><span>12</span></div>
      </div>
      <div className={styles.monthSteps} aria-hidden="true">{MONTHS.map((month) => <div key={month.month} />)}</div>
    </section>
  );
}

function EventCuts({ selectedId, onSelected }: { selectedId: string | null; onSelected: (id: string | null) => void }) {
  const highlights = useMemo(() => MONTHS.flatMap((month) => month.events.map((event) => ({ ...event, month: month.label, date: month.date }))).filter((event) => HIGHLIGHT_IDS.includes(event.id)), []);
  return (
    <section id="event-cuts" className={styles.eventCuts}>
      <div className={styles.eventHeading}><span className={styles.eyebrow}>EVENT CUTS · 事件剪辑</span><h2>被时间选中的八个片段</h2><p>点击任何一条记录，它会在原来的位置展开，不会打断你正在阅读的时间线。</p></div>
      <LayoutGroup>
        <div className={styles.eventList}>
          {highlights.map((event, index) => {
            const open = selectedId === event.id;
            return (
              <m.article className={`${styles.eventItem}${open ? ` ${styles.eventOpen}` : ""}`} layout layoutId={`event-${event.id}`} transition={{ layout: { duration: 0.42, ease: [0.2, 0.72, 0.2, 1] } }} key={event.id}>
                <button type="button" onClick={() => onSelected(open ? null : event.id)} aria-expanded={open}>
                  <span>{String(index + 1).padStart(2, "0")}</span><i data-tone={event.tone} /><div><small>{event.month} · {event.time} · {event.type}</small><strong>{event.title}</strong></div><em>{open ? "收起" : "阅读"} ↗</em>
                </button>
                <AnimatePresence initial={false}>
                  {open && <m.div className={styles.eventDetail} initial={{ opacity: 0, y: -12 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -8 }} transition={{ duration: 0.28 }}><p>{event.summary}</p><dl><div><dt>日期</dt><dd>{event.date}</dd></div><div><dt>来源</dt><dd>{event.type}</dd></div><div><dt>保存状态</dt><dd>已记录</dd></div></dl><blockquote>这一帧不是为了证明什么，只是提醒你：它确实发生过。</blockquote></m.div>}
                </AnimatePresence>
              </m.article>
            );
          })}
        </div>
      </LayoutGroup>
    </section>
  );
}

function FinaleSection() {
  return (
    <section className={styles.finale}>
      <div className={styles.finaleDate} aria-hidden="true">01</div>
      <m.div initial={{ opacity: 0, y: 30 }} whileInView={{ opacity: 1, y: 0 }} viewport={{ once: true, amount: 0.45 }}>
        <span className={styles.eyebrow}>THE FIRST FRAME · 1 月 6 日</span>
        <h2>倒带结束<br />故事从这里重新开始</h2>
        <p>当时它只是一场普通开播。现在回头看，它已经成为这一整年最早亮起的信号。</p>
        <nav><a href="#top">重新倒带 ↑</a><Link href="/">返回监控中心 →</Link></nav>
      </m.div>
    </section>
  );
}

export default function AnnualRewindDemoPage() {
  const [activeMonth, setActiveMonth] = useState(0);
  const [selectedEvent, setSelectedEvent] = useState<string | null>(null);

  const scrollToMonth = (index: number) => {
    const story = document.getElementById("month-story");
    if (!story) return;
    const max = story.offsetHeight - window.innerHeight;
    const top = story.offsetTop + (max * index) / (MONTHS.length - 1);
    window.scrollTo({ top, behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  };

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setSelectedEvent(null);
        return;
      }
      if (event.key === "ArrowRight" || event.key === "ArrowDown") {
        const next = Math.min(MONTHS.length - 1, activeMonth + 1);
        if (next !== activeMonth) { event.preventDefault(); scrollToMonth(next); }
      }
      if (event.key === "ArrowLeft" || event.key === "ArrowUp") {
        const next = Math.max(0, activeMonth - 1);
        if (next !== activeMonth) { event.preventDefault(); scrollToMonth(next); }
      }
      if (event.key === "Enter" && !selectedEvent) {
        const eventId = MONTHS[activeMonth].events[0]?.id;
        if (!eventId) return;
        setSelectedEvent(eventId);
        requestAnimationFrame(() => document.getElementById("event-cuts")?.scrollIntoView({ behavior: "smooth", block: "start" }));
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [activeMonth, selectedEvent]);

  return (
    <LazyMotion features={domAnimation} strict>
      <MotionConfig reducedMotion="user">
        <main id="top" className={styles.page}>
          <header className={styles.nav}>
            <Link className={styles.identity} href="/"><span className={styles.brandMark}>R</span><span><b>MONITORSUITE</b><small>YEAR IN REVIEW</small></span></Link>
            <div className={styles.modes} aria-label="年度回响版本"><span>经典</span><strong>记忆倒带</strong></div>
            <Link className={styles.close} href="/" aria-label="返回监控中心"><svg viewBox="0 0 20 20" aria-hidden="true"><path d="M5 5l10 10M15 5L5 15" /></svg></Link>
          </header>
          <OpeningSection />
          <AnnualEndingSection />
          <div id="month-story"><MonthStory activeMonth={activeMonth} onActiveMonth={setActiveMonth} /></div>
          <EventCuts selectedId={selectedEvent} onSelected={setSelectedEvent} />
          <FinaleSection />
        </main>
      </MotionConfig>
    </LazyMotion>
  );
}
