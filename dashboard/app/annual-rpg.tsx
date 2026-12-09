"use client";

// 年度回响 · 手账版(正式):FC 说明书 / 冒险者手账风的存档结算画面。
// 数据全部来自真实 AnnualReportData;SAVE FILE 存档位就是年份切换入口。
import { useEffect, useRef, useState, type RefObject } from "react";
import { MONTH_TITLES, type AnnualReportData, buildAnnualThankYou } from "./annual-rewind";
import styles from "./annual-rpg.module.css";

const MONTH_ZH = ["一月", "二月", "三月", "四月", "五月", "六月", "七月", "八月", "九月", "十月", "十一月", "十二月"];

// 进入视野触发 fadeUp 级联入场;root 用弹层内的滚动容器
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

function formatHours(seconds: number) {
  const hours = seconds / 3600;
  return hours >= 10 ? String(Math.round(hours)) : String(Math.round(hours * 10) / 10);
}

export function AnnualRpg({ report, availableYears, onYearChange }: {
  report: AnnualReportData;
  availableYears: number[];
  onYearChange: (year: number) => void;
}) {
  const screenRef = useRef<HTMLDivElement>(null);

  const totalHours = Math.round(report.stats.totalLiveSeconds / 3600);
  const thankYou = buildAnnualThankYou(report);
  const playTime = `${String(totalHours).padStart(2, "0")}:${String(report.stats.liveSessions % 60).padStart(2, "0")}`;

  // 存档位:全部可用年份降序,当前年高亮;点其他年份 = 读取那份存档
  const slots = [...new Set([...availableYears, report.year])].sort((left, right) => right - left).slice(0, 5);

  // 状态条:HP=在播时长(百小时刻度)、MP=动态(30 条刻度)、EXP=场次(30 场刻度),超出封顶
  const hpMax = Math.max(100, Math.ceil(totalHours / 100) * 100);
  const mpMax = Math.max(30, report.stats.dynamicCount);
  const expMax = Math.max(30, report.stats.liveSessions);

  // 任务日志:最活跃三个月为已完成主线,再挑一个安静月做未触发的隐藏任务
  const activeMonths = [...report.months]
    .filter((month) => month.sessions > 0)
    .sort((left, right) => right.liveSeconds - left.liveSeconds)
    .slice(0, 3)
    .sort((left, right) => left.month - right.month);
  const quietMonth = report.months.find((month) => month.sessions === 0 && month.dynamics === 0);
  const quests = [
    ...activeMonths.map((month) => ({
      done: true,
      title: `主线 · ${MONTH_TITLES[month.month - 1][0]}（${MONTH_ZH[month.month - 1]}）`,
      note: `完成 ${month.sessions} 场直播 · 报酬：${formatHours(month.liveSeconds)}h 在播记录`,
    })),
    ...(quietMonth ? [{
      done: false,
      title: `隐藏 · ${MONTH_TITLES[quietMonth.month - 1][1]}（${MONTH_ZH[quietMonth.month - 1]}）`,
      note: "本月挂机，蝉鸣代打值班 · 未触发",
    }] : []),
  ];

  // BOSS 战:最忙月份
  const peak = report.stats.busiestMonth
    ? report.months.find((month) => month.month === report.stats.busiestMonth)
    : null;
  const monthlyAverage = report.months.reduce((sum, month) => sum + month.liveSeconds, 0) / 12;
  const peakRatio = peak && monthlyAverage > 0 ? Math.round((peak.liveSeconds / monthlyAverage) * 10) / 10 : 0;

  // 评级与称号:按真实数据生成,凑不满就少显示
  const rank = report.stats.liveSessions >= 30 ? "S" : report.stats.liveSessions >= 15 ? "A" : report.stats.liveSessions >= 5 ? "B" : "C";
  const titles = [
    ...(report.stats.longestStreak >= 5 ? [{ tag: "RARE", name: "连轴开播", note: `最长连续在线 ${report.stats.longestStreak} 天` }] : []),
    ...(report.stats.liveSessions > 0 ? [{ tag: "SSR", name: "首播顺利通关", note: `全年点亮 ${report.stats.liveSessions} 场` }] : []),
    ...(report.stats.dynamicCount > 0 ? [{ tag: "EPIC", name: "弹幕结界维持者", note: `留下 ${report.stats.dynamicCount} 条动态` }] : []),
  ].slice(0, 3);

  return (
    <div className={styles.embed}>
      <div ref={screenRef} className={styles.screen}>
        {/* 第一幕:SAVE FILE(存档位即年份切换) */}
        <Scene containerRef={screenRef}>
          <p className={`${styles.bootEyebrow} ${styles.fadeUp}`}>MONITOR QUEST · LOAD GAME</p>
          <div className={`${styles.win} ${styles.fadeUp}`}>
            <span className={styles.winTitle}>SAVE FILE</span>
            {slots.map((year) => {
              const active = year === report.year;
              return (
                <button
                  key={year}
                  type="button"
                  className={`${styles.saveSlot} ${active ? styles.slotActive : ""}`}
                  disabled={active}
                  onClick={() => onYearChange(year)}
                >
                  <span className={styles.slotYear}>{year}</span>
                  <small>{active
                    ? `PLAY TIME ${playTime} · ${report.stats.liveSessions} SESSIONS`
                    : "存档可读取 · 点击载入"}</small>
                </button>
              );
            })}
          </div>
          <p className={`${styles.bootHint} ${styles.fadeUp}`}>▼ PRESS SCROLL TO LOAD</p>
        </Scene>

        {/* 第二幕:STATUS */}
        <Scene containerRef={screenRef}>
          <div className={`${styles.win} ${styles.fadeUp}`}>
            <span className={styles.winTitle}>STATUS</span>
            <div className={styles.statusHead}>
              <strong>{thankYou.signature}</strong>
              <span>LV.{report.stats.liveSessions}</span>
            </div>
            <div className={styles.barRow}>
              <label><span>HP · 在播时长</span><b>{totalHours}h / {hpMax}h</b></label>
              <div className={styles.barTrack}><div className={`${styles.barFill} ${styles.hpFill}`} style={{ width: `${Math.max(2, (totalHours / hpMax) * 100)}%` }} /></div>
            </div>
            <div className={styles.barRow}>
              <label><span>MP · 动态灵感</span><b>{report.stats.dynamicCount} / {mpMax}</b></label>
              <div className={styles.barTrack}><div className={`${styles.barFill} ${styles.mpFill}`} style={{ width: `${Math.max(2, (report.stats.dynamicCount / mpMax) * 100)}%` }} /></div>
            </div>
            <div className={styles.barRow}>
              <label><span>EXP · 开播经验</span><b>{report.stats.liveSessions} / {expMax}</b></label>
              <div className={styles.barTrack}><div className={`${styles.barFill} ${styles.expFill}`} style={{ width: `${Math.max(2, (report.stats.liveSessions / expMax) * 100)}%` }} /></div>
            </div>
            <div className={styles.statGrid}>
              <div><span>累计开播</span><b>{report.stats.liveSessions}<i> 场</i></b></div>
              <div><span>最长连续在线</span><b>{report.stats.longestStreak}<i> 天</i></b></div>
              <div><span>最长单场</span><b>{report.stats.longestSession ? formatHours(report.stats.longestSession.seconds) : "0"}<i> 小时</i></b></div>
              <div><span>活跃日</span><b>{report.stats.activeDays}<i> 天</i></b></div>
            </div>
          </div>
        </Scene>

        {/* 第三幕:QUEST LOG */}
        {quests.length > 0 && (
          <Scene containerRef={screenRef}>
            <div className={`${styles.win} ${styles.fadeUp}`}>
              <span className={styles.winTitle}>QUEST LOG · 年度任务日志</span>
              {quests.map((quest) => (
                <div key={quest.title} className={`${styles.quest} ${quest.done ? styles.questDone : ""}`}>
                  <span className={styles.questMark}>{quest.done ? "[CLEAR]" : "[ -- ]"}</span>
                  <p><b>{quest.title}</b><small>{quest.note}</small></p>
                </div>
              ))}
            </div>
          </Scene>
        )}

        {/* 第四幕:BOSS CLEAR(峰值月) */}
        <Scene containerRef={screenRef}>
          <div className={styles.bossWrap}>
            <h2 className={`${styles.bossClear} ${styles.fadeUp}`}>{peak ? "BOSS CLEAR" : "NO ENCOUNTER"}</h2>
            <p className={`${styles.bossSub} ${styles.fadeUp}`}>
              {peak
                ? `${MONTH_ZH[peak.month - 1]} · ${MONTH_TITLES[peak.month - 1][0]}——全年最高能的一场战斗`
                : "这一年还没有遭遇 Boss,冒险仍在路上"}
            </p>
            {peak && (
              <>
                <div className={styles.fadeUp}>
                  <span className={styles.damage}>{formatHours(peak.liveSeconds)}h DMG</span>
                </div>
                <div className={`${styles.bossStats} ${styles.fadeUp}`}>
                  <span>{peak.sessions}<small>场连续出击</small></span>
                  <span>{formatHours(peak.liveSeconds)}h<small>本月总输出</small></span>
                  {peakRatio > 1 && <span>×{peakRatio}<small>超过月均倍率</small></span>}
                </div>
              </>
            )}
          </div>
        </Scene>

        {/* 第五幕:评级与称号 */}
        <Scene containerRef={screenRef}>
          <div className={`${styles.win} ${styles.fadeUp}`}>
            <span className={styles.winTitle}>RESULT · 年度结算</span>
            <div className={styles.rankRow}>
              <div className={styles.rankLetter}>{rank}</div>
              <div className={styles.titleList}>
                {titles.map((title) => (
                  <div key={title.name} className={styles.titleItem}>
                    <em>{title.tag}</em>
                    <b>{title.name}</b>
                    <small>· {title.note}</small>
                  </div>
                ))}
                {!titles.length && (
                  <div className={styles.titleItem}>
                    <em>----</em>
                    <b>称号栏虚位以待</b>
                    <small>· 第一场直播后解锁</small>
                  </div>
                )}
              </div>
            </div>
          </div>
        </Scene>

        {/* 第六幕:制作人留言 */}
        <Scene containerRef={screenRef}>
          <div className={`${styles.win} ${styles.dialog} ${styles.fadeUp}`}>
            <span className={styles.winTitle}>MESSAGE · 制作人留言</span>
            <p>{thankYou.greeting}</p>
            {thankYou.paragraphs.map((paragraph) => <p key={paragraph}>{paragraph}</p>)}
            <span className={styles.dialogNext} aria-hidden="true">▼</span>
            <div className={styles.dialogSig}>— MONITOR QUEST TEAM · {report.year}</div>
          </div>
        </Scene>

        {/* 第七幕:SAVE COMPLETE */}
        <Scene containerRef={screenRef}>
          <div className={styles.endWrap}>
            <h2 className={`${styles.endTitle} ${styles.fadeUp}`}>
              {report.status === "draft" ? "AUTO SAVING…" : "SAVE COMPLETE"}
            </h2>
            <p className={`${styles.endZh} ${styles.fadeUp}`}>
              {report.status === "draft"
                ? "这一年的冒险还在进行,进度会随真实记录自动写入存档。"
                : "这一年的进度已写入存档。新周目,随时可以开始。"}
            </p>
            <div className={styles.fadeUp}>
              <button
                className={styles.endBtn}
                type="button"
                onClick={() => screenRef.current?.scrollTo({ top: 0, behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" })}
              >
                ▶ NEW GAME +
              </button>
            </div>
          </div>
        </Scene>
      </div>
    </div>
  );
}
