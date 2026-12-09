"use client";

// 年度回响 · 胶片版(正式):35mm 私人试映会,片尾职员表滚动谢幕。
// 数据全部来自真实 AnnualReportData;暗场是放映的物理前提,不属于惯性深色。
import { useEffect, useRef, useState, type RefObject } from "react";
import { MONTH_TITLES, type AnnualReportData, buildAnnualThankYou } from "./annual-rewind";
import styles from "./annual-film.module.css";

const MONTH_EN = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"];
const ZH_DIGITS = ["〇", "一", "二", "三", "四", "五", "六", "七", "八", "九"];

// 2026 → 《二〇二六》
function yearToZh(year: number) {
  return String(year).split("").map((digit) => ZH_DIGITS[Number(digit)]).join("");
}

function monthOfShanghai(timestamp: string) {
  return Number(new Intl.DateTimeFormat("en-US", { timeZone: "Asia/Shanghai", month: "numeric" }).format(new Date(timestamp)));
}

function frameTime(timestamp: string) {
  const date = new Date(timestamp);
  const month = MONTH_EN[monthOfShanghai(timestamp) - 1];
  const day = new Intl.DateTimeFormat("en-US", { timeZone: "Asia/Shanghai", day: "2-digit" }).format(date);
  const time = new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", hour: "2-digit", minute: "2-digit", hour12: false }).format(date);
  return `${month} ${day} · ${time}`;
}

// 帧里当片名用：去掉 [tv_大哭] 这类 B 站表情占位符，纯文本更像标题
function frameTitle(title: string) {
  const cleaned = title.replace(/\[[^\[\]]{1,30}\]/g, "").trim();
  return cleaned || title;
}

// 进入视野触发 fadeUp 级联入场;onEnter 存 ref 防 observer 反复重建(磁带版踩过的坑)
function Scene({ children, containerRef }: {
  children: React.ReactNode;
  containerRef: RefObject<HTMLDivElement | null>;
}) {
  const ref = useRef<HTMLElement>(null);
  const [on, setOn] = useState(false);
  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    const observer = new IntersectionObserver((entries) => {
      if (entries[0].isIntersecting) {
        setOn(true);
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

export function AnnualFilm({ report }: { report: AnnualReportData }) {
  const screenRef = useRef<HTMLDivElement>(null);

  const totalHours = Math.round(report.stats.totalLiveSeconds / 3600);
  const thankYou = buildAnnualThankYou(report);

  // 两卷胶片:最活跃月 + 最安静月(有动态但无直播优先,其次全空月)
  const peakMonth = report.stats.busiestMonth
    ? report.months.find((month) => month.month === report.stats.busiestMonth)
    : null;
  const quietMonth =
    report.months.find((month) => month.sessions === 0 && month.dynamics > 0)
    || report.months.find((month) => month.sessions === 0);

  // 每卷的画面帧:取当月动态高光,不足三格补空白帧
  const framesOf = (month: number) => report.highlights
    .filter((highlight) => monthOfShanghai(highlight.timestamp) === month)
    .slice(0, 3);

  const reels = [
    ...(peakMonth ? [{
      month: peakMonth.month,
      title: `第${ZH_DIGITS[peakMonth.month] || peakMonth.month}卷 · ${MONTH_TITLES[peakMonth.month - 1][0]}`,
      caption: `全年曝光最足的一卷:${peakMonth.sessions} 场连续放映,胶片几乎没有停转。`,
      frames: framesOf(peakMonth.month),
      quietNote: "画面之外,放映从未中断",
    }] : []),
    ...(quietMonth ? [{
      month: quietMonth.month,
      title: `第${ZH_DIGITS[quietMonth.month] || quietMonth.month}卷 · ${MONTH_TITLES[quietMonth.month - 1][1]}`,
      caption: "这一卷大多是空白帧——安静也是影片的一部分。",
      frames: framesOf(quietMonth.month),
      quietNote: "蝉鸣代打值班",
    }] : []),
  ];

  const credits = [
    { role: "Starring · 主演", name: thankYou.signature },
    { role: "Lighting · 灯光", name: "弹幕" },
    { role: "Sound · 录音", name: "监控站" },
    { role: "Editor · 剪辑", name: "时间线" },
    { role: "Script · 编剧", name: `${report.stats.liveSessions} 场即兴现场` },
    { role: "Set Design · 美术", name: "深夜的直播间" },
    { role: "Continuity · 场记", name: "活动历史存档" },
    { role: "Special Thanks · 特别鸣谢", name: "曾在弹幕那头停留过的你" },
  ];

  const coverage = report.coverageStart
    ? `${new Date(report.coverageStart).toLocaleDateString("zh-CN")} — ${report.status === "draft" ? "记录进行中" : new Date(report.coverageEnd || `${report.year}-12-31`).toLocaleDateString("zh-CN")}`
    : `${report.year} — ${report.status === "draft" ? "记录进行中" : "已杀青"}`;

  return (
    <div className={styles.embed}>
      <div ref={screenRef} className={styles.screen}>
        {/* 第一幕:片头倒计时 */}
        <Scene containerRef={screenRef}>
          <div className={styles.countWrap}>
            <p className={`${styles.presents} ${styles.fadeUp}`}>A MonitorSuite Presentation</p>
            <div className={`${styles.countCircle} ${styles.fadeUp}`}>
              <div className={styles.countSweep} aria-hidden="true" />
              <span className={styles.countNum}>8</span>
            </div>
            <h1 className={`${styles.countTitle} ${styles.fadeUp}`}>《{yearToZh(report.year)}》</h1>
            <p className={`${styles.countSub} ${styles.fadeUp}`}>一部时长 {totalHours} 小时的年度纪录片 · 全一卷</p>
          </div>
        </Scene>

        {/* 第二幕:场记板 */}
        <Scene containerRef={screenRef}>
          <div className={`${styles.clapper} ${styles.fadeUp}`}>
            <div className={styles.clapperStripes} aria-hidden="true" />
            <div className={styles.clapperBody}>
              <div className={styles.clapperRow}><span>PRODUCTION</span><b>年度回响 · {report.year}</b></div>
              <div className={styles.clapperRow}><span>SCENE</span><b>上映 {report.stats.liveSessions} 场</b></div>
              <div className={styles.clapperRow}><span>TAKE</span><b>连映最长 {report.stats.longestStreak} 天</b></div>
              <div className={styles.clapperRow}><span>DATE</span><b>{coverage}</b></div>
            </div>
          </div>
        </Scene>

        {/* 月份胶片卷 */}
        {reels.map((reel) => (
          <Scene containerRef={screenRef} key={reel.month}>
            <h2 className={`${styles.stripTitle} ${styles.fadeUp}`}>{reel.title}</h2>
            <p className={`${styles.stripCaption} ${styles.fadeUp}`}>{reel.caption}</p>
            <div className={`${styles.filmstrip} ${styles.fadeUp}`}>
              {reel.frames.map((highlight) => (
                <div key={highlight.id} className={styles.frame}>
                  <div>
                    <b>{frameTitle(highlight.title)}</b>
                    <small>{highlight.sourceName}</small>
                    <time>{frameTime(highlight.timestamp)}</time>
                  </div>
                </div>
              ))}
              {Array.from({ length: Math.max(0, 3 - reel.frames.length) }).map((_, index) => (
                <div key={`blank-${index}`} className={`${styles.frame} ${styles.frameQuiet}`}>
                  <div>
                    <b>（空白帧）</b>
                    <small>{reel.quietNote}</small>
                    <time>{MONTH_EN[reel.month - 1]} — · --:--</time>
                  </div>
                </div>
              ))}
            </div>
          </Scene>
        ))}

        {/* 排片数据 */}
        <Scene containerRef={screenRef}>
          <div className={`${styles.billboard} ${styles.fadeUp}`}>
            <div><b>{report.stats.liveSessions}<i> 场</i></b><small>年度上映场次</small></div>
            <div><b>{totalHours}<i> 小时</i></b><small>总片长 · 灯亮着的全部时间</small></div>
            <div><b>{report.stats.longestStreak}<i> 天</i></b><small>最长连映纪录</small></div>
            <div><b>{report.stats.busiestMonth ?? "--"}<i> 月</i></b><small>年度票房冠军月</small></div>
          </div>
        </Scene>

        {/* 片尾职员表 */}
        <Scene containerRef={screenRef}>
          <div className={`${styles.creditsStage} ${styles.fadeUp}`}>
            <div className={styles.creditsRoll}>
              {credits.map((credit) => (
                <div key={credit.role}>
                  <p className={styles.creditRole}>{credit.role}</p>
                  <p className={styles.creditName}>{credit.name}</p>
                </div>
              ))}
              <p className={styles.creditLine}>{thankYou.paragraphs[1]}</p>
              <div className={styles.theEnd}>The End</div>
            </div>
          </div>
        </Scene>

        {/* 散场 */}
        <Scene containerRef={screenRef}>
          <div className={styles.exitWrap}>
            <h2 className={`${styles.exitTitle} ${styles.fadeUp}`}>House Lights Up</h2>
            <p className={`${styles.exitZh} ${styles.fadeUp}`}>
              {report.status === "draft" ? "中场休息。放映机还热着,下一段正在装卷。" : "散场了。片库里,下一部正在装卷。"}
            </p>
            <div className={styles.fadeUp}>
              <button
                className={styles.exitBtn}
                type="button"
                onClick={() => screenRef.current?.scrollTo({ top: 0, behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" })}
              >
                Replay
              </button>
            </div>
          </div>
        </Scene>
      </div>

      <div className={`${styles.perfs} ${styles.perfLeft}`} aria-hidden="true" />
      <div className={`${styles.perfs} ${styles.perfRight}`} aria-hidden="true" />
      <div className={styles.grain} aria-hidden="true" />
    </div>
  );
}
