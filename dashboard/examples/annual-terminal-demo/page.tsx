"use client";

import { useEffect, useRef, useState } from "react";
import { AnimatePresence, LazyMotion, domAnimation, m, MotionConfig, useReducedMotion, useScroll, useTransform } from "motion/react";
import s from "./terminal.module.css";

// Visual sample only. No real activity is fabricated or written to the archive.
const months = [14, 2, 8, 6, 3, 9, 22, 30, 23, 12, 8, 15];
const chapters = [{id:"locate",name:"定位记忆"},{id:"signal",name:"信号分析"},{id:"records",name:"片段重建"},{id:"closing",name:"封存回响"}];
const events = [
  { date: "08.21", name: "熟悉的声音，再次上线。", type: "LIVE SESSION / 直播记录", detail: "从一句晚上好开始，让这一晚有了共同的记忆。", time: "02:46:18", label: "单场时长" },
  { date: "09.11", name: "把这一首歌，留在这里。", type: "DYNAMIC / 动态片段", detail: "一条新的投稿，把已经结束的现场又轻轻延长了一点。", time: "21:08", label: "记录时刻" },
  { date: "12.31", name: "下一次见，仍然值得期待。", type: "ARCHIVE / 年末留白", detail: "档案可以暂时合上，那些值得记住的声音不必散场。", time: "365", label: "年度时间坐标" },
];

function terrain(x: number, z: number) {
  const a = Math.exp(-((x - 17) ** 2 / 65 + (z - 10) ** 2 / 17)) * 132;
  const b = Math.exp(-((x - 9) ** 2 / 15 + (z - 6) ** 2 / 23)) * 64;
  const c = Math.exp(-((x - 26) ** 2 / 14 + (z - 14) ** 2 / 11)) * 72;
  return a + b + c + Math.sin(x * 1.15 + z * .8) * Math.sin(z * .9) * 5;
}
function point(x: number, z: number, flat = false) {
  return [470 + (x - z) * 14, 194 + (x + z) * 7 - (flat ? 0 : terrain(x, z))];
}
function path(points: number[][]) { return points.map((p, i) => `${i ? "L" : "M"}${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(" "); }

function Terrain() {
  return <svg className={s.terrain} viewBox="0 0 1000 610" role="img" aria-label="演示用立体档案地形，不代表真实地理位置">
    <defs><linearGradient id="ground" x2="0" y2="1"><stop stopColor="#c7cdd0" stopOpacity=".14"/><stop offset="1" stopColor="#68747a" stopOpacity=".02"/></linearGradient><linearGradient id="ridge" x2="0" y2="1"><stop stopColor="#f2f4ec" stopOpacity=".85"/><stop offset="1" stopColor="#d7dfdf" stopOpacity=".12"/></linearGradient></defs>
    <path d={path([point(-5,-5,true),point(37,-5,true),point(37,25,true),point(-5,25,true),point(-5,-5,true)])} fill="url(#ground)" stroke="#a5b1b3" strokeOpacity=".2"/>
    {Array.from({length:25},(_,z)=><path key={`base${z}`} d={path([point(-5,z,true),point(37,z,true)])} stroke="#a2b1b8" strokeOpacity=".075" fill="none"/>)}
    {Array.from({length:42},(_,x)=><path key={`baseX${x}`} d={path([point(x-5,-5,true),point(x-5,25,true)])} stroke="#a2b1b8" strokeOpacity=".075" fill="none"/>)}
    <g className={s.mesh}>
      {Array.from({length:49},(_,i)=>{const z=i/2;return <path key={`z${i}`} d={path(Array.from({length:65},(_,j)=>point(j/2,z)))} fill="none" stroke="url(#ridge)" strokeWidth={i%2? .45:.8}/>;})}
      {Array.from({length:65},(_,i)=>{const x=i/2;return <path key={`x${i}`} d={path(Array.from({length:49},(_,j)=>point(x,j/2)))} fill="none" stroke="#dde4df" strokeOpacity=".22" strokeWidth=".55"/>;})}
      {Array.from({length:17},(_,x)=>Array.from({length:13},(_,z)=>{const p=point(x*2,z*2);return <circle key={`${x}-${z}`} cx={p[0]} cy={p[1]} r="1" fill="#eef1e5" opacity=".45"/>;}))}
    </g>
    <g className={s.pin}><path d="M568 167v-63h80" fill="none" stroke="#dce580" strokeWidth="1"/><rect x="564" y="161" width="8" height="8" fill="#e5ee92"/><rect x="646" y="94" width="131" height="23" fill="#e5ee92"/><text x="655" y="110" fontSize="11" fontFamily="monospace" fill="#1b2022">PEAK / AUGUST</text><text x="655" y="133" fontSize="10" fontFamily="monospace" fill="#b1babc">30 SIGNALS DETECTED</text></g>
    <g fill="none" stroke="#d1d8d5" strokeOpacity=".5"><path d="M326 301h-95v38M729 431h98v-34"/><circle cx="326" cy="301" r="4"/><circle cx="729" cy="431" r="4"/></g>
    <g fill="#929d9f" fontFamily="monospace" fontSize="10"><text x="200" y="358">FIRST CONTACT</text><text x="773" y="387">ARCHIVE NODE 12</text><text x="403" y="526">TIME × ACTIVITY / CONCEPT VISUALIZATION</text></g>
  </svg>;
}

export default function TerminalDemo() {
  const stage = useRef<HTMLDivElement>(null);
  const [selected, select] = useState(0);
  const [chapter, setChapter] = useState(0);
  const [travel, setTravel] = useState<number | null>(null);
  const [opening, setOpening] = useState(false);
  const reduced = useReducedMotion();
  const transitionLock = useRef(false);
  useEffect(() => {
    let frame = 0;
    const update = () => { cancelAnimationFrame(frame); frame = requestAnimationFrame(() => {
      let current = 0;
      chapters.forEach((entry, index) => { if ((document.getElementById(entry.id)?.getBoundingClientRect().top ?? Infinity) < innerHeight * .45) current = index; });
      setChapter(current);
    }); };
    update(); window.addEventListener("scroll", update, {passive:true});
    return () => { cancelAnimationFrame(frame); window.removeEventListener("scroll",update); };
  }, []);
  const go = (next:number) => {
    if (transitionLock.current || next < 0 || next >= chapters.length) return;
    if (reduced) {document.getElementById(chapters[next].id)?.scrollIntoView();return;}
    transitionLock.current = true; setOpening(false); setTravel(next);
  };
  const openDestination = () => {
    if (travel === null || opening) return;
    document.getElementById(chapters[travel].id)?.scrollIntoView({behavior:"instant"});
    setChapter(travel); setOpening(true);
  };
  const { scrollYProgress } = useScroll({ target: stage, offset: ["start start", "end end"] });
  const scale = useTransform(scrollYProgress, [0,.7,1], [1,1.2,1.4]);
  const y = useTransform(scrollYProgress,[0,1],[0,-65]);
  const opacity = useTransform(scrollYProgress,[0,.7,1],[1,1,.25]);
  const rotate = useTransform(scrollYProgress,[0,1],[0,-9]);
  const titleX = useTransform(scrollYProgress,[0,.8],[0,-100]);
  const titleOpacity = useTransform(scrollYProgress,[0,.65],[1,0]);
  const item = events[selected];
  return <MotionConfig reducedMotion="user"><LazyMotion features={domAnimation}><main className={s.page}>
    <header className={s.nav}><a href="/annual-story">↖ MONITORSUITE<span> / ARCHIVE SYSTEM</span></a><span className={s.demo}>视觉实验 · 演示数据</span><a href="#records">打开档案 ↗</a></header>
    <nav className={s.chapterControl} aria-label="章节翻页"><button onClick={()=>go(chapter-1)} disabled={chapter===0 || travel!==null} aria-label="上一页">←</button><span><b>{String(chapter+1).padStart(2,"0")}</b> / 04 <i>{chapters[chapter].name}</i></span><button onClick={()=>go(chapter+1)} disabled={chapter===3 || travel!==null} aria-label="下一页">→</button></nav>
    <AnimatePresence>{travel!==null && <m.div className={s.shutter} aria-hidden="true" key="transition">
      {[0,1,2,3,4].map((i)=><m.div className={s.shutterBlade} key={i} initial={{scaleX:0}} animate={{scaleX:opening?0:1}} style={{transformOrigin:opening?"right":"left"}} transition={{duration:.42,delay:i*.055,ease:[.76,0,.24,1]}} onAnimationComplete={i===4?()=>{if(opening){setTravel(null);transitionLock.current=false;}else openDestination();}:undefined}/>)}
      <m.div className={s.transitLabel} initial={{opacity:0,y:12}} animate={{opacity:opening?0:1,y:0}} transition={{duration:.2,delay:opening?0:.16}}><span>ARCHIVE / {String(travel+1).padStart(2,"0")}</span><strong>{chapters[travel].name}</strong><i/></m.div>
    </m.div>}</AnimatePresence>
    <div id="locate" ref={stage} className={s.introTrack}>
      <section className={s.stage}>
        <div className={s.topline}><span><i/> ANNUAL SIGNAL RECONSTRUCTION</span><span>VOL. 026 / CN</span></div>
        <m.div className={s.title} style={reduced?{}:{x:titleX,opacity:titleOpacity}}><m.div initial={{opacity:0,x:-25}} animate={{opacity:1,x:0}} transition={{duration:.7}}><span className={s.tag}>年度记忆 / 检索完成</span><h1>把回响<br/>留在<em>坐标里。</em></h1><p>每一次亮起的直播间，<br/>都是这一年留下的定位点。</p></m.div></m.div>
        <m.div className={s.map} style={reduced?{}:{scale,y,opacity,rotate}}><Terrain/></m.div>
        <div className={s.bigYear} aria-hidden="true">2026</div>
        <div className={s.vertical}>TEMPORAL MAPPING — MEMORY IS NOT LOST</div>
        <div className={s.axis} aria-hidden="true">{Array.from({length:35},(_,i)=><i key={i} style={{height:i%5?5:13}}/>)}</div>
        <div className={s.bottomline}><span>01 — 定位记忆</span><a href="#signal" onClick={(e)=>{e.preventDefault();go(1);}}>展开信号 ↓</a><span>DATASET / DEMO-001</span></div>
      </section>
    </div>
    <m.section id="signal" className={s.signal} initial={{clipPath:"inset(0 12% 0 12%)",opacity:.3}} whileInView={{clipPath:"inset(0 0% 0 0%)",opacity:1}} viewport={{amount:.12}} transition={{duration:.8,ease:[.2,.8,.2,1]}}>
      <div className={s.sectionTop}><span>02 / SIGNAL ANALYSIS</span><span>年度信号分析</span><b>＋</b></div>
      <div className={s.signalHead}><h2>不是背景噪声。<br/><em>是记得的那些现场。</em></h2><p>十二个月的开播信号<br/>在这里，连接成一条时间轨迹。</p></div>
      <div className={s.metrics}><div><span>LIVE CONNECTIONS</span><strong>152<small>次</small></strong><p>年度开播 / 演示</p></div><div><span>ACCUMULATED TIME</span><strong>286.4<small>h</small></strong><p>累计直播时长 / 演示</p></div><div className={s.metricNote}><span>ARCHIVE NOTE / 001</span><p>数据保存的是发生过的事。<br/>而你记得的，<br/>也许只是某一句晚安。</p></div></div>
      <div className={s.timeline}>{months.map((n,i)=><m.div key={i} initial={{opacity:.2,scaleY:.05}} whileInView={{opacity:1,scaleY:1}} viewport={{once:true}} transition={{duration:.6,delay:i*.04}}><span>{String(n).padStart(2,"0")}</span><i style={{height:30+n*4}}/><small>{String(i+1).padStart(2,"0")}</small></m.div>)}</div>
      <footer className={s.chartFoot}><span>JAN — DEC / 2026</span><span><i/> 开播次数 · 样例数据，不计入真实年度统计</span></footer>
    </m.section>
    <m.section id="records" className={s.records} initial={{opacity:.2,y:65}} whileInView={{opacity:1,y:0}} viewport={{amount:.12}} transition={{duration:.7}}>
      <div className={s.sectionTop}><span>03 / MEMORY RETRIEVAL</span><span>片段重建</span><b>＋</b></div>
      <div className={s.recordGrid}><div className={s.recordList}><h2>正在读取<br/><em>熟悉的瞬间。</em></h2>{events.map((event,i)=><button key={event.date} onClick={()=>select(i)} aria-pressed={i===selected}><span>{event.date}</span><strong>{event.name}</strong><b>↗</b></button>)}</div>
      <AnimatePresence mode="wait"><m.article key={selected} className={s.file} initial={{opacity:0,x:35,clipPath:"inset(0 0 100% 0)"}} animate={{opacity:1,x:0,clipPath:"inset(0 0 0% 0)"}} exit={{opacity:0,x:-25,transition:{duration:.18}}} transition={{duration:.5,ease:[.2,.8,.2,1]}}><header><span>RECORD / {String(selected+1).padStart(3,"0")}</span><span>● 已解码</span></header><div className={s.fileArt} aria-hidden="true"><div/><div/><div/><span>{item.date}</span><i/></div><span className={s.fileType}>{item.type}</span><h3>{item.name}</h3><p>{item.detail}</p><footer><strong>{item.time}</strong><span>{item.label}<br/>视觉演示片段</span></footer></m.article></AnimatePresence></div>
    </m.section>
    <footer id="closing" className={s.end}><span>END OF PREVIEW / 视觉方向样片</span><h2>信号会结束。<br/><em>回忆不会。</em></h2><p>灵感参考：终末地式工业 HUD、地形扫描与档案检索。<br/>本页为独立网页演示，非游戏官方页面，未替换正式年度报告。</p><a href="/annual-story">返回另一版预览 ↗</a></footer>
  </main></LazyMotion></MotionConfig>;
}
