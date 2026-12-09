"use client";

// 年度回响 · CRT 磁带版(正式):嵌在年度报告弹层里的第三种呈现。
// 概念:这一年是一盘被监控站录下的磁带,报告 = 把磁带倒带回放。
// 数据全部来自真实 AnnualReportData;月度标题复用 MONTH_TITLES 文案。
import { useEffect, useRef, useState, type RefObject } from "react";
import { MONTH_TITLES, type AnnualReportData, buildAnnualThankYou } from "./annual-rewind";
import styles from "./annual-crt.module.css";

const MONTH_ZH = ["一月", "二月", "三月", "四月", "五月", "六月", "七月", "八月", "九月", "十月", "十一月", "十二月"];

function monthOfShanghai(timestamp: string) {
  return Number(new Intl.DateTimeFormat("en-US", { timeZone: "Asia/Shanghai", month: "numeric" }).format(new Date(timestamp)));
}

function timeOfShanghai(timestamp: string) {
  return new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", hour: "2-digit", minute: "2-digit", hour12: false }).format(new Date(timestamp));
}

// 磁带时间码彩蛋:月:场次:小时:动态,格式向 HH:MM:SS:FF 致敬
function tapeTimecode(month: number, sessions: number, hours: number, dynamics: number) {
  const pad = (value: number) => String(Math.min(99, Math.max(0, Math.round(value)))).padStart(2, "0");
  return `TC ${pad(month)}:${pad(sessions)}:${pad(hours)}:${pad(dynamics)}`;
}

// 数字滚动:进入视野后从 0 滚到目标值
function CountUp({ target, started }: { target: number; started: boolean }) {
  const [value, setValue] = useState(0);
  useEffect(() => {
    if (!started) return;
    let raf = 0;
    const t0 = performance.now();
    const duration = 1400;
    const tick = (now: number) => {
      const p = Math.min(1, (now - t0) / duration);
      const eased = 1 - Math.pow(1 - p, 3);
      setValue(Math.round(target * eased));
      if (p < 1) raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [started, target]);
  return <>{value}</>;
}

// 进入视野时触发 fadeUp 级联入场;root 用弹层内的滚动容器。
// onEnter 存进 ref:避免内联回调引用变化导致 observer 被反复销毁重建、回调永远落不地。
function Scene({ children, containerRef, onEnter }: {
  children: React.ReactNode;
  containerRef: RefObject<HTMLDivElement | null>;
  onEnter?: () => void;
}) {
  const ref = useRef<HTMLElement>(null);
  const onEnterRef = useRef(onEnter);
  useEffect(() => {
    onEnterRef.current = onEnter;
  }, [onEnter]);
  const [on, setOn] = useState(false);
  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    const observer = new IntersectionObserver((entries) => {
      if (entries[0].isIntersecting) {
        setOn(true);
        onEnterRef.current?.();
        observer.disconnect();
      }
    }, { root: containerRef.current, threshold: 0.3 });
    observer.observe(node);
    return () => observer.disconnect();
  }, [containerRef]);
  return (
    <section ref={ref} className={`${styles.scene} ${on ? styles.on : ""}`}>
      <div className={styles.sceneInner}>{children}</div>
    </section>
  );
}

// OSD 时间码独立成小组件:滚动高频 setState 只重渲染这一小块,
// 不拖着整棵 Scene/CountUp 树一起重渲染。整卷滚完 = 走完一整天的带。
function OsdTimecode({ screenRef }: { screenRef: RefObject<HTMLDivElement | null> }) {
  const [timecode, setTimecode] = useState("00:00:00");
  useEffect(() => {
    const screen = screenRef.current;
    if (!screen) return;
    const onScroll = () => {
      const max = screen.scrollHeight - screen.clientHeight;
      const p = max > 0 ? Math.min(1, screen.scrollTop / max) : 0;
      const total = Math.round(p * 86399);
      const hh = String(Math.floor(total / 3600)).padStart(2, "0");
      const mm = String(Math.floor((total % 3600) / 60)).padStart(2, "0");
      const ss = String(total % 60).padStart(2, "0");
      setTimecode(`${hh}:${mm}:${ss}`);
    };
    onScroll();
    screen.addEventListener("scroll", onScroll, { passive: true });
    return () => screen.removeEventListener("scroll", onScroll);
  }, [screenRef]);
  return <span>{timecode}</span>;
}

export function AnnualCrt({ report }: { report: AnnualReportData }) {
  const screenRef = useRef<HTMLDivElement>(null);
  const [statsOn, setStatsOn] = useState(false);

  const totalHours = Math.round(report.stats.totalLiveSeconds / 3600);
  const thankYou = buildAnnualThankYou(report);

  // 月份磁带段:有信号的月份按时间倒序(倒带),最多 4 段
  const tapeMonths = [...report.months]
    .filter((month) => month.sessions > 0 || month.dynamics > 0)
    .sort((left, right) => right.month - left.month)
    .slice(0, 4)
    .map((month) => {
      const hours = month.liveSeconds / 3600;
      const hasLive = month.sessions > 0;
      const events = report.highlights
        .filter((highlight) => monthOfShanghai(highlight.timestamp) === month.month)
        .slice(0, 2);
      return {
        month: month.month,
        title: `${MONTH_ZH[month.month - 1]} · ${MONTH_TITLES[month.month - 1][hasLive ? 0 : 1]}`,
        timecode: tapeTimecode(month.month, month.sessions, hours, month.dynamics),
        caption: hasLive
          ? `这段磁带录下了 ${month.sessions} 场直播和 ${month.dynamics} 条动态,回放时还能听到当时的热闹。`
          : `这段磁带几乎是空的,只有 ${month.dynamics} 条动态在沙沙作响。`,
        stats: [
          { value: String(month.sessions), label: "场直播" },
          { value: `${hours >= 10 ? Math.round(hours) : Math.round(hours * 10) / 10}h`, label: "在播时长" },
          { value: String(month.dynamics), label: "条动态" },
        ],
        events,
      };
    });

  // 波形:12 个月热度(直播秒数为主,全年无直播时退回动态数)
  const useDynamics = report.months.every((month) => month.liveSeconds === 0);
  const waveMax = Math.max(1, ...report.months.map((month) => (useDynamics ? month.dynamics : month.liveSeconds)));
  const peakMonth = report.stats.busiestMonth;

  return (
    <div className={styles.embed}>
      <div ref={screenRef} className={styles.screen}>
        {/* 第一幕:插带开机 */}
        <Scene containerRef={screenRef}>
          <div className={styles.fadeUp}>
            <p className={styles.bootSub}>
              MONITOR ARCHIVE · {report.status === "draft" ? "SIDE A · REC" : "SIDE B · SEALED"}
            </p>
          </div>
          <h1 className={`${styles.bootTitle} ${styles.fadeUp}`}>REWIND<br />{report.year}</h1>
          <p className={`${styles.bootZh} ${styles.fadeUp}`}>这一年被完整录了下来。现在,倒带。</p>
          <p className={`${styles.bootHint} ${styles.fadeUp}`}>▼ SCROLL TO PLAY</p>
        </Scene>

        {/* 第二幕:年度信号总量 */}
        <Scene containerRef={screenRef} onEnter={() => setStatsOn(true)}>
          <span className={`${styles.osdTag} ${styles.fadeUp}`}>CH-01 · 年度信号总量</span>
          <div className={`${styles.bigGrid} ${styles.fadeUp}`}>
            <div className={styles.bigStat}>
              <b><CountUp target={report.stats.liveSessions} started={statsOn} /></b>
              <small>场直播 · 灯亮起的次数</small>
            </div>
            <div className={`${styles.bigStat} ${styles.tonePink}`}>
              <b><CountUp target={totalHours} started={statsOn} /><i>h</i></b>
              <small>累计在播 · 磁带转过的长度</small>
            </div>
            <div className={`${styles.bigStat} ${styles.toneCyan}`}>
              <b><CountUp target={report.stats.dynamicCount} started={statsOn} /></b>
              <small>条动态 · 没开播时的心跳</small>
            </div>
            <div className={`${styles.bigStat} ${styles.toneAmber}`}>
              <b><CountUp target={report.stats.longestStreak} started={statsOn} /><i>天</i></b>
              <small>最长连续在线 · 世界线未中断</small>
            </div>
          </div>
        </Scene>

        {/* 月份磁带段(倒带顺序) */}
        {tapeMonths.map((month, index) => (
          <Scene containerRef={screenRef} key={month.month}>
            <span className={`${styles.osdTag} ${styles.fadeUp}`}>CH-{String(index + 2).padStart(2, "0")} · 磁带片段</span>
            <div className={`${styles.tapeHead} ${styles.fadeUp}`}>
              <h2>{month.title}</h2>
              <span className={styles.timecode}>{month.timecode}</span>
            </div>
            <p className={`${styles.tapeCaption} ${styles.fadeUp}`}>{month.caption}</p>
            <div className={`${styles.tapeStats} ${styles.fadeUp}`}>
              {month.stats.map((stat) => (
                <span key={stat.label}>{stat.value}<small>{stat.label}</small></span>
              ))}
            </div>
            {month.events.length > 0 && (
              <div className={styles.fadeUp}>
                {month.events.map((event, eventIndex) => (
                  <div key={event.id} className={`${styles.subtitleLine} ${eventIndex % 2 ? styles.lineCyan : styles.linePink}`}>
                    <time>{timeOfShanghai(event.timestamp)}</time>
                    <p><b>{event.sourceName} · {event.title}</b>　{event.detail}</p>
                  </div>
                ))}
              </div>
            )}
          </Scene>
        ))}

        {/* 峰值幕:全年波形 */}
        <Scene containerRef={screenRef}>
          <span className={`${styles.osdTag} ${styles.fadeUp}`}>CH-{String(tapeMonths.length + 2).padStart(2, "0")} · 信号峰值</span>
          <div className={`${styles.tracking} ${styles.fadeUp}`}>
            <div className={styles.tapeHead}>
              <h2>{peakMonth ? `${MONTH_ZH[peakMonth - 1]},信号冲破了刻度` : "这一年,信号还很轻"}</h2>
              <span className={styles.timecode}>{peakMonth ? `PEAK ${String(peakMonth).padStart(2, "0")}` : "PEAK --"}</span>
            </div>
            <p className={styles.tapeCaption}>
              {peakMonth
                ? "全年最高能的一段就录在这里——磁头都在发烫。"
                : "十二格磁带都还安静,等下一段信号把刻度顶起来。"}
            </p>
          </div>
          <div className={`${styles.waveRow} ${styles.fadeUp}`} aria-hidden="true">
            {report.months.map((month) => {
              const value = useDynamics ? month.dynamics : month.liveSeconds;
              return (
                <div
                  key={month.month}
                  className={styles.waveBar}
                  data-peak={peakMonth === month.month}
                  style={{ height: `${Math.max(2, (value / waveMax) * 100)}%` }}
                />
              );
            })}
          </div>
          <div className={`${styles.waveLabels} ${styles.fadeUp}`} aria-hidden="true">
            {report.months.map((month) => <span key={month.month}>{month.month}</span>)}
          </div>
        </Scene>

        {/* 感谢信:琥珀终端 */}
        <Scene containerRef={screenRef}>
          <span className={`${styles.osdTag} ${styles.fadeUp}`}>CH-{String(tapeMonths.length + 3).padStart(2, "0")} · 随带附言</span>
          <div className={`${styles.letter} ${styles.fadeUp}`}>
            <h3>{thankYou.greeting}</h3>
            {thankYou.paragraphs.map((paragraph, index) => (
              <p key={paragraph}>
                {paragraph}
                {index === thankYou.paragraphs.length - 1 && <span className={styles.caret} aria-hidden="true" />}
              </p>
            ))}
            <div className={styles.letterSig}>— {thankYou.signature} · ARCHIVE-{report.year}</div>
          </div>
        </Scene>

        {/* 片尾 */}
        <Scene containerRef={screenRef}>
          <h2 className={`${styles.ejectTitle} ${styles.fadeUp}`}>TAPE END</h2>
          <p className={`${styles.ejectZh} ${styles.fadeUp}`}>
            {report.status === "draft"
              ? "这盘带子还在录。故事没停——磁头正等着下一段信号。"
              : "磁带播完了。故事没有——它只是换了一盘继续录。"}
          </p>
          <div className={styles.fadeUp}>
            <button
              className={styles.replayBtn}
              type="button"
              onClick={() => screenRef.current?.scrollTo({ top: 0, behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" })}
            >
              ◀◀ REWIND AGAIN
            </button>
          </div>
        </Scene>
      </div>

      <div className={styles.scanlines} aria-hidden="true" />
      <div className={styles.vignette} aria-hidden="true" />
      <div className={styles.flicker} aria-hidden="true" />
      <div className={styles.bezel} aria-hidden="true" />

      <div className={styles.osdBar}>
        <span className={styles.recDot}>{report.status === "draft" ? "REC" : "REW"}</span>
        <div className={styles.osdRight}>
          <OsdTimecode screenRef={screenRef} />
          <span>ARCHIVE-{report.year}</span>
        </div>
      </div>
    </div>
  );
}
