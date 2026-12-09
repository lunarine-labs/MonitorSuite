"use client";

import Link from "next/link";

// MonitorHub 新视觉 demo（/hub-demo）：纯展示、全 mock、不请求任何 API。
// 线上 /hub 保持原样，这里只用来对比确认新设计方向。
import { useState } from "react";
import styles from "./hub-demo.module.css";

const THEMES = ["light", "dark", "pink"] as const;

const MOCK_TARGETS = [
  { id: "t1", kind: "live", key: "1868287", name: "陈栎鑫" },
  { id: "t2", kind: "dynamic", key: "672328094", name: "嘉然今天吃什么" },
];

const MOCK_CHANNELS = [
  { id: "c1", type: "feishu", label: "飞书机器人", created: "2026/07/12" },
  { id: "c2", type: "ntfy", label: "ntfy 推送", created: "2026/07/20" },
];

const MOCK_DELIVERIES = [
  { id: "d1", ok: true, title: "开播提醒 · 陈栎鑫", channel: "飞书机器人", time: "07-26 19:02:11" },
  { id: "d2", ok: true, title: "新动态 · 嘉然今天吃什么", channel: "ntfy 推送", time: "07-26 12:40:03" },
  { id: "d3", ok: false, title: "开播提醒 · 陈栎鑫", channel: "ntfy 推送 · HTTP 502", time: "07-25 21:18:45" },
];

const MOCK_USERS = [
  { id: "u1", email: "member@example.com", music: true, pet: false, level: "premium" },
  { id: "u2", email: "friend@example.com", music: false, pet: false, level: "standard" },
];

export default function HubDemoPage() {
  const [authTab, setAuthTab] = useState<"login" | "register">("login");
  const [rating, setRating] = useState("");
  const [choice, setChoice] = useState("");
  const [approvals, setApprovals] = useState<Record<string, { music: boolean; pet: boolean }>>({
    u1: { music: true, pet: false },
    u2: { music: false, pet: false },
  });

  const cycleTheme = () => {
    const current = (document.documentElement.dataset.theme || "light") as (typeof THEMES)[number];
    const next = THEMES[(THEMES.indexOf(current) + 1) % THEMES.length];
    document.documentElement.dataset.theme = next;
    try { window.localStorage.setItem("monitor-theme", next); } catch {}
  };

  return (
    <main className={styles.page}>
      <header className={styles.hero}>
        <div className={styles.heroGlow} aria-hidden="true" />
        <div className={styles.heroFade} aria-hidden="true" />
        <div className={styles.heroInner}>
          <div className={styles.heroTools}>
            <a className={styles.backLink} href="/hub">线上 /hub</a>
            <Link className={styles.backLink} href="/">返回主站</Link>
            <button className={styles.themeToggle} onClick={cycleTheme}>切换主题</button>
          </div>
          <span>MONITORHUB · 订阅控制台</span>
          <h1>开播与动态，替你盯着</h1>
          <p>各人只见各人的订阅与渠道。凭据加密存储，通知沿你自己的渠道送达。</p>
        </div>
      </header>

      <div className={styles.shell}>
        <div className={styles.demoBanner}>
          <b>DEMO</b>
          <span>这是新视觉演示页，数据全部为演示样例，不发出任何请求；线上 /hub 未做改动。切主题看三套配色适配。</span>
        </div>

        {/* ---- 登录卡形态 ---- */}
        <p className={styles.sectionLabel}>未登录 · 认证卡</p>
        <section className={`${styles.card} ${styles.authCard}`}>
          <div className={styles.authAvatar}>🐦</div>
          <h2>欢迎回来</h2>
          <p className={styles.hint}>登录后管理你的订阅目标与通知渠道</p>
          <div className={styles.authTabs}>
            <button className={authTab === "login" ? styles.authTabOn : ""} onClick={() => setAuthTab("login")}>登录</button>
            <button className={authTab === "register" ? styles.authTabOn : ""} onClick={() => setAuthTab("register")}>注册</button>
          </div>
          <div className={styles.field}>
            <label>邮箱</label>
            <input placeholder="you@example.com" readOnly />
          </div>
          <div className={styles.field}>
            <label>密码</label>
            <input type="password" placeholder="至少 8 位" readOnly />
          </div>
          {authTab === "register" && (
            <div className={styles.field}>
              <label>邀请码</label>
              <input placeholder="XXXX-XXXX" readOnly />
            </div>
          )}
          <button className={styles.primary} disabled>{authTab === "login" ? "登录（演示）" : "注册（演示）"}</button>
        </section>

        {/* ---- 登录后：账号条 ---- */}
        <p className={styles.sectionLabel}>登录后 · 用户区</p>
        <section className={styles.card}>
          <div className={styles.topbar}>
            <div>
              <span className={styles.eyebrow}>ACCOUNT</span>
              <h2>member@example.com</h2>
              <small>各人只见各人的订阅与渠道</small>
            </div>
            <div className={styles.row}>
              <button className={styles.ghost}>退出登录</button>
              <button className={`${styles.ghost} ${styles.danger}`}>注销账号</button>
            </div>
          </div>
        </section>

        {/* ---- 订阅目标 ---- */}
        <section className={styles.card}>
          <span className={styles.eyebrow}>TARGETS</span>
          <h2>我的订阅目标<small className={styles.count}> 已用 2/30</small></h2>
          <p className={styles.hint}>添加要盯的主播：直播填房间号，动态填 UID。</p>
          <div className={styles.row}>
            <div className={styles.field} style={{ flex: "0 0 130px" }}>
              <label>类型</label>
              <select defaultValue="live"><option value="live">开播</option><option value="dynamic">动态</option></select>
            </div>
            <div className={styles.field} style={{ flex: "1 1 140px" }}>
              <label>房间号</label>
              <input placeholder="纯数字" readOnly />
            </div>
            <div className={styles.field} style={{ flex: "1 1 140px" }}>
              <label>备注名（可选）</label>
              <input placeholder="主播名" readOnly />
            </div>
          </div>
          <button className={styles.primary} disabled>添加</button>
          <div className={styles.list}>
            {MOCK_TARGETS.map((t) => (
              <div key={t.id} className={styles.item}>
                <div>
                  <span className={styles.tag}>{t.kind === "live" ? "开播" : "动态"}</span>
                  <b>{t.name}</b>
                  <div><small>{t.kind === "live" ? `房间号 ${t.key}` : `UID ${t.key}`}</small></div>
                </div>
                <button className={`${styles.ghost} ${styles.danger}`}>删除</button>
              </div>
            ))}
          </div>
        </section>

        {/* ---- 通知渠道 + 投递记录 ---- */}
        <section className={styles.card}>
          <span className={styles.eyebrow}>CHANNELS</span>
          <h2>通知渠道<small className={styles.count}> 已用 2/10</small></h2>
          <p className={styles.hint}>开播或有新动态时，沿这些渠道推给你。</p>
          <div className={styles.list}>
            {MOCK_CHANNELS.map((c) => (
              <div key={c.id} className={styles.item}>
                <div>
                  <span className={styles.tag}>{c.label}</span>
                  <small>添加于 {c.created}</small>
                </div>
                <div className={styles.row}>
                  <button className={styles.ghost}>测试</button>
                  <button className={`${styles.ghost} ${styles.danger}`}>删除</button>
                </div>
              </div>
            ))}
          </div>
        </section>

        <section className={styles.card}>
          <span className={styles.eyebrow}>DELIVERIES</span>
          <h2>通知记录</h2>
          <p className={styles.hint}>渠道每次发送（含失败）都在这里，保留最近 30 天。</p>
          <div className={styles.deliveryList}>
            {MOCK_DELIVERIES.map((d) => (
              <div key={d.id} className={styles.deliveryRow}>
                <span className={d.ok ? styles.pillOk : styles.pillFail}>{d.ok ? "✓ 已送达" : "✕ 失败"}</span>
                <div className={styles.deliveryCopy}>
                  <b>{d.title}</b>
                  <small>{d.channel}</small>
                </div>
                <time>{d.time}</time>
              </div>
            ))}
          </div>
        </section>

        {/* ---- 问卷填写卡 ---- */}
        <section className={styles.card}>
          <span className={styles.eyebrow}>SURVEY</span>
          <h2>调查问卷：使用体验回访</h2>
          <p className={styles.hint}>花一分钟告诉我们使用感受，每份问卷只需填一次。</p>
          <div className={styles.field}>
            <label>1. 整体满意度打几分？</label>
            <div className={styles.row}>
              {["1", "2", "3", "4", "5"].map((score) => (
                <button key={score} className={`${styles.ghost} ${rating === score ? styles.ghostActive : ""}`}
                  onClick={() => setRating(score)}>{score} 分</button>
              ))}
            </div>
          </div>
          <div className={styles.field}>
            <label>2. 最常用哪个功能？</label>
            <div className={styles.row}>
              {["开播提醒", "动态提醒"].map((option) => (
                <button key={option} className={`${styles.ghost} ${choice === option ? styles.ghostActive : ""}`}
                  onClick={() => setChoice(option)}>{option}</button>
              ))}
            </div>
          </div>
          <div className={styles.field}>
            <label>3. 还想要什么功能？</label>
            <textarea rows={3} placeholder="随便写点什么都行（最多 500 字）" readOnly />
          </div>
          <button className={styles.primary} disabled={!rating || !choice}>提交问卷（演示）</button>
        </section>

        {/* ---- 管理区 ---- */}
        <p className={styles.sectionLabel}>管理员 · 后台管理区</p>
        <div className={styles.adminGrid}>
          <div className={styles.adminHead}>
            <span>ADMIN CONSOLE</span>
            <h2>后台管理</h2>
            <p>控制注册入口与用户专属功能。管理员身份只由服务器环境变量决定，邀请码不会授予管理员权限。</p>
          </div>

          <section className={`${styles.card} ${styles.adminPanel}`}>
            <span className={styles.eyebrow}>INVITATION</span>
            <h2>邀请码</h2>
            <p className={styles.hint}>准入邀请只允许注册；高级邀请直接授予最高普通用户等级。</p>
            <div className={styles.row}>
              <div className={styles.field} style={{ flex: "1 1 130px" }}>
                <label>类型</label>
                <select defaultValue="access"><option value="access">准入</option><option value="premium">高级</option></select>
              </div>
              <div className={styles.field} style={{ flex: "0 0 96px" }}>
                <label>次数</label>
                <input defaultValue="1" readOnly />
              </div>
              <div className={styles.field} style={{ flex: "0 0 96px" }}>
                <label>有效天数</label>
                <input defaultValue="30" readOnly />
              </div>
            </div>
            <button className={styles.primary} disabled>生成邀请码</button>
            <div className={styles.inviteReveal}>
              <div>
                <small>明文只显示这一次</small>
                <strong>HXK2-9Q4M-DEMO-CODE</strong>
              </div>
              <button className={styles.ghost}>复制</button>
            </div>
          </section>

          <section className={`${styles.card} ${styles.adminPanel}`}>
            <span className={styles.eyebrow}>FEATURES</span>
            <h2>用户功能审批</h2>
            <p className={styles.hint}>音乐与 Robin 逐用户开关，改动即时生效。</p>
            {MOCK_USERS.map((user) => (
              <div key={user.id} className={styles.approvalRow}>
                <div className={styles.approvalIdentity}>
                  <strong>{user.email}</strong>
                  <small>{user.level === "premium" ? "高级用户" : "普通用户"} · 2026/07 注册</small>
                </div>
                <div className={styles.approvalActions}>
                  <button
                    className={`${styles.chip} ${approvals[user.id]?.music ? styles.chipOn : ""}`}
                    onClick={() => setApprovals((s) => ({ ...s, [user.id]: { ...s[user.id], music: !s[user.id].music } }))}
                  >音乐 {approvals[user.id]?.music ? "已开" : "关闭"}</button>
                  <button
                    className={`${styles.chip} ${approvals[user.id]?.pet ? styles.chipOn : ""}`}
                    onClick={() => setApprovals((s) => ({ ...s, [user.id]: { ...s[user.id], pet: !s[user.id].pet } }))}
                  >Robin {approvals[user.id]?.pet ? "已开" : "关闭"}</button>
                </div>
              </div>
            ))}
          </section>

          <section className={`${styles.card} ${styles.adminPanel}`}>
            <span className={styles.eyebrow}>SURVEYS</span>
            <h2>调查问卷</h2>
            <p className={styles.hint}>出题后用户登录即可填写，一人一份；推送邀请沿未填写用户的通知渠道发提醒。</p>
            <div className={styles.list}>
              <div className={styles.item}>
                <div>
                  <span className={styles.tag}>开放中</span>
                  <b>使用体验回访</b>
                  <div><small>3 道题 · 已收 5 份 · 2026/07/26</small></div>
                </div>
                <div className={styles.row}>
                  <button className={styles.ghost}>推送邀请</button>
                  <button className={styles.ghost}>查看结果</button>
                  <button className={`${styles.ghost} ${styles.danger}`}>删除</button>
                </div>
              </div>
              <div className={styles.item}>
                <div>
                  <span className={`${styles.tag} ${styles.tagMuted}`}>已截止</span>
                  <b>六月功能票选</b>
                  <div><small>2 道题 · 已收 9 份 · 2026/06/30</small></div>
                </div>
                <div className={styles.row}>
                  <button className={styles.ghost}>重新开放</button>
                  <button className={styles.ghost}>导出 CSV</button>
                </div>
              </div>
            </div>
          </section>

          <section className={`${styles.card} ${styles.adminPanel}`}>
            <span className={styles.eyebrow}>FEEDBACK</span>
            <h2>访客留言</h2>
            <p className={styles.hint}>联系表单收到的留言，最多展示最近 100 条。</p>
            <div className={styles.list}>
              <div className={styles.item}>
                <div>
                  <b>希望支持抖音的开播提醒！</b>
                  <div><small>2026/07/24 · visitor@example.com</small></div>
                </div>
                <button className={`${styles.ghost} ${styles.danger}`}>删除</button>
              </div>
            </div>
          </section>
        </div>
      </div>
    </main>
  );
}
