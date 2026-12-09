"use client";

// 首访门槛：第一次打开网站时,先读一封使用说明信,再勾选免责要点,才进入主界面。
// 完成状态记在 localStorage,之后不再打扰;两版(/ 与 /v2)共享本组件。
// 免责完整版(19 条)仍在页脚"免责与来源",这里只放要点摘要。
import { useEffect, useState } from "react";
import styles from "./welcome-gate.module.css";

const WELCOME_STORAGE_KEY = "monitorsuite.welcome-gate.v1";

const TERM_POINTS: Array<{ title: string; brief: string }> = [
  { title: "个人兴趣项目", brief: "非商业、免费提供,不承诺服务等级,可能随时调整或下线。" },
  { title: "数据来自第三方平台", brief: "直播与动态等信息来自各平台公开接口,本站仅聚合展示,不保证准确与及时。" },
  { title: "与任何平台无关联", brief: "与哔哩哔哩、抖音等平台无隶属、合作或授权关系;商标与内容权利归各自所有者。" },
  { title: "按现状提供、风险自负", brief: "使用本站造成的任何损失(如漏收通知、账号风控)本站概不负责。" },
  { title: "请合规使用", brief: "遵守所在地法律与平台规则,不用于侵权、恶意抓取或绕过风控。" },
];

export function WelcomeGate() {
  const [step, setStep] = useState<"hidden" | "letter" | "terms">("hidden");
  const [agreed, setAgreed] = useState(false);
  const [leaving, setLeaving] = useState(false);

  // 首次挂载检查:没有完成记录才弹;延到下一拍避免 effect 内同步 setState 触发级联渲染
  useEffect(() => {
    const timer = window.setTimeout(() => {
      try {
        if (!window.localStorage.getItem(WELCOME_STORAGE_KEY)) setStep("letter");
      } catch { /* 隐私模式等拿不到 storage 时不打扰 */ }
    }, 0);
    return () => window.clearTimeout(timer);
  }, []);

  if (step === "hidden") return null;

  const finish = () => {
    try { window.localStorage.setItem(WELCOME_STORAGE_KEY, new Date().toISOString()); } catch {}
    setLeaving(true);
    // 等淡出动画播完再卸载;reduced-motion 下动画为 none,立即结束也无碍
    window.setTimeout(() => setStep("hidden"), 340);
  };

  return (
    <div className={`${styles.backdrop}${leaving ? ` ${styles.leaving}` : ""}`} role="dialog" aria-modal="true" aria-label="网站使用说明">
      {step === "letter" ? (
        <section className={styles.paper} key="letter">
          <span className={styles.eyebrow}>WELCOME · FIRST SIGNAL</span>
          <h2>给第一次来到这里的你</h2>
          <p>这里是一座私人监控站:三套监控在这里共振,替我盯着直播的开与停、动态的来与往,把每一次亮起都记进档案。</p>
          <p>你现在看到的首页会每两秒刷新一次现场;往下滚,能看到各路服务的健康状态、开播记录和年度回响——那是这一年所有信号的存档,有五种打开方式,推荐都试一遍。</p>
          <p>导航栏可以去往各处;右下角能换主题,浅色、深色、粉色各有各的脾气。如果你拿到了邀请,还可以在订阅页配置属于你自己的开播提醒。</p>
          <p>没有什么必须完成的任务。随时上线,随时离开——这里不设强制剧情。</p>
          <div className={styles.signoff}>— 监控站 · 值班中</div>
          <div className={styles.foot}>
            <div className={styles.stepDots} aria-hidden="true"><i data-on="true" /><i /></div>
            <button type="button" className={styles.primary} onClick={() => setStep("terms")}>读完了,下一步</button>
          </div>
        </section>
      ) : (
        <section className={styles.paper} key="terms">
          <span className={styles.eyebrow}>NOTICE · BEFORE ENTERING</span>
          <h2>进门前的几句约定</h2>
          <ul className={styles.terms}>
            {TERM_POINTS.map((term, index) => (
              <li key={term.title}>
                <span className={styles.termMark}>{String(index + 1).padStart(2, "0")}</span>
                <div><b>{term.title}</b> <span>{term.brief}</span></div>
              </li>
            ))}
          </ul>
          <p className={styles.termsNote}>完整版共 19 条,进站后随时可在页脚「免责与来源」查看。</p>
          <label className={styles.consent}>
            <input type="checkbox" checked={agreed} onChange={(event) => setAgreed(event.target.checked)} />
            <span>我已阅读并同意以上约定与完整版《免责与来源》,知悉本站为个人非商业项目。</span>
          </label>
          <div className={styles.foot}>
            <div className={styles.stepDots} aria-hidden="true"><i /><i data-on="true" /></div>
            <button type="button" className={styles.primary} disabled={!agreed} onClick={finish}>进入监控站</button>
          </div>
        </section>
      )}
    </div>
  );
}
