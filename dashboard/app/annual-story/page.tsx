"use client";

import Link from "next/link";

import { useEffect, useState, useSyncExternalStore } from "react";
import { LazyMotion, domAnimation, m, MotionConfig } from "motion/react";
import type { AnnualReportData } from "../annual-rewind";
import styles from "./story.module.css";

const date = (value: string) => new Date(value).toLocaleDateString("zh-CN", { timeZone: "Asia/Shanghai", month: "long", day: "numeric" });
const duration = (seconds: number) => seconds < 3600 ? `${Math.round(seconds / 60)} 分钟` : `${(seconds / 3600).toFixed(1)} 小时`;
const safeUrl = (value: string) => /^https?:\/\//i.test(value) ? value : undefined;

function readUrlYear() {
  const selected = Number(new URLSearchParams(window.location.search).get("year"));
  return Number.isInteger(selected) && selected >= 2000 && selected <= 2100
    ? selected : new Date().getFullYear();
}

function subscribeToYear(callback: () => void) {
  window.addEventListener("popstate", callback);
  return () => window.removeEventListener("popstate", callback);
}

type AnnualResult = { key: string; report?: AnnualReportData; error?: string };

// The preview uses the same read-only API as the dashboard.
export default function AnnualStoryPage() {
  const urlYear = useSyncExternalStore(subscribeToYear, readUrlYear, () => null);
  const [chosenYear, setYear] = useState<number | null>(null);
  const year = chosenYear ?? urlYear;
  const [years, setYears] = useState<number[]>([]);
  const [result, setResult] = useState<AnnualResult | null>(null);
  const [retry, setRetry] = useState(0);
  const [selection, setSelection] = useState<{ key: string; month: number } | null>(null);
  const requestKey = `${year}:${retry}`;
  const report = result?.key === requestKey ? result.report : undefined;
  const error = result?.key === requestKey ? result.error : undefined;
  const month = selection?.key === requestKey ? selection.month : null;

  useEffect(() => {
    if (year === null) return;
    let disposed = false;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 20000);
    const host = location.hostname === "localhost" ? "127.0.0.1" : location.hostname;
    async function read<T>(route: string): Promise<T> {
      const response = await fetch(`http://${host}:19527/api/annual-reports${route}`, { signal: controller.signal, cache: "no-store" });
      if (!response.ok) throw new Error("年度档案暂时无法读取，请确认本地服务在线。");
      return response.json();
    }
    void read<AnnualReportData>(`/${year}`).then((next) => {
      if (!disposed) setResult({ key: requestKey, report: next });
    }).catch((cause) => {
      if (disposed) return;
      setResult({ key: requestKey, error: controller.signal.aborted ? "读取超时，可以重新试一次。" : cause.message });
    });
    void read<{ currentYear: number; reports: { year: number }[] }>("").then((index) => {
      if (!disposed) setYears([...new Set([index.currentYear, ...index.reports.map((item) => item.year)])].sort((a, b) => b - a));
    }).catch(() => {});
    return () => { disposed = true; controller.abort(); clearTimeout(timer); };
  }, [year, requestKey]);
  const selected = report?.months.find((item) => item.month === (month ?? report.stats.busiestMonth));
  const maximum = Math.max(1, ...(report?.months.map((item) => item.sessions + item.dynamics) ?? []));
  const reveal = { initial: { opacity: 0, y: 24 }, whileInView: { opacity: 1, y: 0 }, viewport: { once: true, amount: .15 }, transition: { duration: .65 } };
  return <MotionConfig reducedMotion="user"><LazyMotion features={domAnimation}>
    <main className={styles.page}>
      <header className={styles.nav}>
        <Link href="/" aria-label="返回首页">← <span>MONITORSUITE</span></Link>
        <span className={styles.navTitle}>年度回响 <i> / </i> 新版预览</span>
        <select aria-label="选择报告年份" value={year ?? ""} disabled={year === null} onChange={(e) => { setYear(Number(e.target.value)); setRetry(n => n + 1); }}>
          {[...new Set(year === null ? years : [year, ...years])].sort((a, b) => b - a).map((value) => <option key={value}>{value}</option>)}
        </select>
      </header>
      {error ? <section className={styles.message}><h1>这份回忆，暂时没能打开。</h1><p>{error}</p><button onClick={() => setRetry((n) => n + 1)}>重新读取 ↗</button></section> : !report ? <section className={styles.message} role="status"><span className={styles.kicker}>正在翻开档案</span><h1>把这一年的片段，<br />慢慢放回时间里。</h1></section> : <>
        <section className={styles.cover}>
          <div className={styles.yearArt} aria-hidden="true">{year}<svg viewBox="0 0 1000 180" preserveAspectRatio="none"><path d="M-20 140 C180 180 240 -40 440 70 S710 230 1040 30" /></svg></div>
          <m.div {...reveal} className={styles.coverCopy}>
            <span className={styles.kicker}>年度回响 · {report.status === "draft" ? "这一年，还在继续" : "一份已经收藏的时间"}</span>
            <h1>总有一些声音，<br />让普通的一天<br /><em>值得记住。</em></h1>
            <p>从一次开播，到一条近况。<br />这是 {year} 年，喜欢的主播留下的时间切片。</p>
            <a href="#annual-overview" className={styles.continue}>往下翻，看看这一年 <span>↓</span></a>
          </m.div>
          <div className={styles.coverFoot}><span>MONITORSUITE / ANNUAL ARCHIVE</span><span>{report.coverageStart ? `${date(report.coverageStart)} — ${report.coverageEnd ? date(report.coverageEnd) : "现在"}` : "尚无记录"}</span></div>
        </section>
        <m.section {...reveal} id="annual-overview" className={styles.section}>
          <div className={styles.sectionLabel}><span>01 / 相遇</span><span>不只是几个数字</span></div>
          <div className={styles.overview}>
            <h2>直播间亮起时，<br />故事就有了<br /><em>新的下一句。</em></h2>
            <div><div className={styles.mainNumber}><strong>{report.stats.liveSessions.toLocaleString("zh-CN")}</strong><span>次开播，被留在这一年</span></div><p className={styles.explain}>这些直播累计持续了 {duration(report.stats.totalLiveSeconds)}。时间可能来自不同直播间的合计，不代表你的实际观看时长。</p></div>
          </div>
          <div className={styles.facts}><div><strong>{report.stats.dynamicCount}</strong><span>条动态，分享生活的另一面</span></div><div><strong>{report.stats.activeDays}<small>天</small></strong><span>留下过直播记录</span></div><div><strong>{report.stats.longestStreak}<small>天</small></strong><span>最长连续开播记录</span></div></div>
        </m.section>
        <m.section {...reveal} className={`${styles.section} ${styles.rhythm}`}>
          <div className={styles.sectionLabel}><span>02 / 节奏</span><span>每个月，都有自己的音量</span></div>
          <div className={styles.rhythmHead}><h2>{report.stats.busiestMonth ? <>这一年的高音，<br />落在 <em>{report.stats.busiestMonth} 月。</em></> : <>故事的节奏，<br />还在等待第一拍。</>}</h2><p>有时热闹，有时安静。<br />把开播和动态放在一起，<br />就能看见时间经过的形状。</p></div>
          <div className={styles.chart} aria-label="每月开播与动态数量，点击月份查看详情">{report.months.map((item) => <button key={item.month} aria-pressed={selected?.month === item.month} onClick={() => setSelection({ key: requestKey, month: item.month })} title={`${item.month}月：${item.sessions}次开播，${item.dynamics}条动态`}><span className={styles.barSpace}><i style={{ height: `${Math.max(2, (item.sessions + item.dynamics) / maximum * 100)}%` }} /></span><span>{String(item.month).padStart(2, "0")}</span></button>)}</div>
          <div className={styles.monthDetail} aria-live="polite"><strong>{selected ? `${selected.month} 月` : "月度记录"}</strong><span>{selected ? `${selected.sessions} 次开播 · ${selected.dynamics} 条动态 · 直播 ${duration(selected.liveSeconds)}` : "有记录后，这里会出现每个月的故事。"}</span></div>
        </m.section>
        <m.section {...reveal} className={styles.section}>
          <div className={styles.sectionLabel}><span>03 / 停留</span><span>让数字，有一个具体的名字</span></div>
          <div className={styles.overview}><h2>那些熟悉的声音，<br />都留下了<em>回响。</em></h2><div className={styles.sources}>{report.stats.sources.length ? report.stats.sources.map((source, i) => <div key={source.sourceId}><span>{String(i + 1).padStart(2, "0")}</span><strong>{source.sourceName}</strong><small>{source.sessions} 次开播<br />{duration(source.liveSeconds)}</small></div>) : <p>还没有收集到直播记录，不用急着填满这一页。</p>}</div></div>
          {report.stats.longestSession && <aside className={styles.longest}><span>这一年，最长的一次开播</span><strong>{duration(report.stats.longestSession.seconds)}</strong><p>{report.stats.longestSession.sourceName} · {date(report.stats.longestSession.startedAt)}{report.stats.longestSession.estimated ? " · 时长为估算" : ""}</p></aside>}
        </m.section>
        <m.section {...reveal} className={styles.section}>
          <div className={styles.sectionLabel}><span>04 / 片段</span><span>回忆不该只有统计</span></div>
          <h2>再读一次，<br /><em>当时的那句话。</em></h2>
          <div className={styles.fragments}>{report.highlights.length ? report.highlights.map((item) => <details key={item.id}><summary><time>{date(item.timestamp)}</time><div><span>{item.sourceName}</span><h3>{item.title}</h3></div><b aria-hidden="true">＋</b></summary><div className={styles.fragmentBody}><p>{item.detail || "这条记录没有附带更多文字。"}</p>{safeUrl(item.url) && <a href={safeUrl(item.url)} target="_blank" rel="noreferrer">回到原来的那条动态 ↗</a>}</div></details>) : <p>暂时没有可展示的动态片段。新的记录会在这里留下位置。</p>}</div>
        </m.section>
        <section className={styles.letterSection}>
          <m.div {...reveal} className={styles.letter}><span className={styles.kicker}>写在这一页的最后</span><h2>谢谢那些，<br />愿意分享的日常。</h2><p>开播键按下之前，是屏幕另一边真实的生活。有人准备了很久，也有人只是突然想聊一会儿。那些认真分享的瞬间，让一个普通的直播间，有了值得再来的理由。</p><p>这份记录留不住现场的全部。但一次开播、一条近况、一句当时觉得有意思的话，可以让我们在很久以后想起：原来那段日子，还有这些小事。</p><p>谢谢主播把生活的一部分带到这里，也谢谢每个曾经停下来听的人。不必每场都在，不必为了陪伴而赶路。有空再见，就很好。</p><footer>{report.status === "draft" ? "这一年还没有结束，下一页留给下一次相遇。" : "这一年的记录到这里，下一次相遇，留给新的一年。"}<span>MONITORSUITE · {year}</span></footer></m.div>
        </section>
        <footer className={styles.end}><p>记下喜欢的，<br /><em>然后继续生活。</em></p><Link href="/">回到首页 ↗</Link><small>根据本地已收集记录生成 · 不代表主播全年完整活动{report.coverageStart ? ` · ${date(report.coverageStart)} 起` : ""}</small></footer>
      </>}
    </main>
  </LazyMotion></MotionConfig>;
}
