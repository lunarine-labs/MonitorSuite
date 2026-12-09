"use client";

import { useCallback, useEffect, useId, useRef, useState } from "react";
import Link from "next/link";
import styles from "./hub.module.css";
import { hubRequest, type HubAdminSurvey, type HubChannel, type HubDelivery, type HubFeedback, type HubSurvey, type HubSurveyQuestion, type HubSurveyResults, type HubTarget, type HubUser } from "./api";

declare global {
  interface Window {
    turnstile?: { render: (el: HTMLElement, opts: Record<string, unknown>) => void };
  }
}

const TURNSTILE_SITEKEY = process.env.NEXT_PUBLIC_TURNSTILE_SITEKEY || "";

type ChannelType = "ntfy" | "webhook" | "feishu" | "twilio";

type HubAdminUser = {
  id: string;
  email: string;
  verified: number;
  music_enabled: number;
  pet_enabled: number;
  access_level: "standard" | "premium";
  created_at: string;
};

type HubInvite = {
  id: string;
  code_prefix: string;
  kind: "access" | "premium";
  max_uses: number;
  uses: number;
  expires_at: string;
  enabled: number;
  created_at: string;
};

const CHANNEL_LABELS: Record<ChannelType, string> = {
  ntfy: "ntfy 推送",
  webhook: "自定义 Webhook",
  feishu: "飞书机器人",
  twilio: "Twilio 短信/电话",
};

// 与主站共用同一套主题体系：循环切换并写回同一个 localStorage key，两边互通。
const THEMES = ["light", "dark", "pink"] as const;
function cycleTheme() {
  const current = (document.documentElement.dataset.theme || "light") as (typeof THEMES)[number];
  const next = THEMES[(THEMES.indexOf(current) + 1) % THEMES.length];
  document.documentElement.dataset.theme = next;
  try { window.localStorage.setItem("monitor-theme", next); } catch {}
}

export default function HubPage() {
  const [booting, setBooting] = useState(true);
  const [me, setMe] = useState<HubUser | null>(null);
  const [hasCookie, setHasCookie] = useState(false);
  const [cookieStatus, setCookieStatus] = useState("");
  const [targets, setTargets] = useState<HubTarget[]>([]);
  const [channels, setChannels] = useState<HubChannel[]>([]);
  const [limits, setLimits] = useState({ maxTargets: 0, maxChannels: 0 });
  const [isAdmin, setIsAdmin] = useState(false);
  const [adminUsers, setAdminUsers] = useState<HubAdminUser[]>([]);
  const [adminInvites, setAdminInvites] = useState<HubInvite[]>([]);
  const [adminFeedback, setAdminFeedback] = useState<HubFeedback[]>([]);
  const [surveys, setSurveys] = useState<HubSurvey[]>([]);
  const [adminSurveys, setAdminSurveys] = useState<HubAdminSurvey[]>([]);
  const [inviteRequired, setInviteRequired] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState("");

  const flash = useCallback((message: string, ok = true) => {
    if (ok) { setNotice(message); setError(""); } else { setError(message); setNotice(""); }
  }, []);

  const loadData = useCallback(async () => {
    const [t, c] = await Promise.all([
      hubRequest<{ targets: HubTarget[] }>("/api/me/targets"),
      hubRequest<{ channels: HubChannel[] }>("/api/me/channels"),
    ]);
    setTargets(t.targets);
    setChannels(c.channels);
  }, []);

  const loadSurveys = useCallback(async () => {
    const data = await hubRequest<{ surveys: HubSurvey[] }>("/api/me/surveys");
    setSurveys(data.surveys);
  }, []);

  const loadAdminSurveys = useCallback(async () => {
    const data = await hubRequest<{ surveys: HubAdminSurvey[] }>("/api/admin/surveys");
    setAdminSurveys(data.surveys);
  }, []);

  const loadAdminUsers = useCallback(async () => {
    const data = await hubRequest<{ users: HubAdminUser[] }>("/api/admin/users");
    setAdminUsers(data.users);
  }, []);

  const loadAdminInvites = useCallback(async () => {
    const data = await hubRequest<{ invites: HubInvite[]; inviteRequired: boolean }>("/api/admin/invites");
    setAdminInvites(data.invites);
    setInviteRequired(Boolean(data.inviteRequired));
  }, []);

  const loadAdminFeedback = useCallback(async () => {
    const data = await hubRequest<{ feedback: HubFeedback[] }>("/api/admin/feedback");
    setAdminFeedback(data.feedback);
  }, []);

  useEffect(() => {
    (async () => {
      try {
        const config = await hubRequest<{ inviteRequired: boolean }>("/api/public/config");
        setInviteRequired(Boolean(config.inviteRequired));
      } catch { /* keep the safe invite-only default */ }
      try {
        const data = await hubRequest<{ user: HubUser; hasCookie: boolean; cookie?: { status: string }; limits?: { maxTargets: number; maxChannels: number }; isAdmin?: boolean }>("/api/me");
        setMe(data.user);
        setIsAdmin(Boolean(data.isAdmin));
        setHasCookie(data.hasCookie);
        setCookieStatus(data.cookie?.status || "");
        if (data.limits) setLimits(data.limits);
        await Promise.all([
          loadData(),
          loadSurveys().catch(() => undefined),
          data.isAdmin ? loadAdminUsers() : Promise.resolve(),
          data.isAdmin ? loadAdminInvites() : Promise.resolve(),
          data.isAdmin ? loadAdminFeedback() : Promise.resolve(),
          data.isAdmin ? loadAdminSurveys() : Promise.resolve(),
        ]);
      } catch {
        setMe(null);
        setIsAdmin(false);
      } finally {
        setBooting(false);
      }
    })();
  }, [loadAdminFeedback, loadAdminInvites, loadAdminSurveys, loadAdminUsers, loadData, loadSurveys]);

  // ---- 权限变更气泡通知：tab 重新聚焦时检测管理员侧的权限变动 ----
  const prevPermsRef = useRef<{ music: boolean; pet: boolean; level: string } | null>(null);
  const meRef = useRef(me);
  useEffect(() => {
    meRef.current = me;
    if (me) prevPermsRef.current = { music: me.musicEnabled, pet: me.petEnabled, level: me.accessLevel };
  }, [me]);

  useEffect(() => {
    const onVisible = async () => {
      if (document.visibilityState !== "visible" || !meRef.current) return;
      try {
        const data = await hubRequest<{ user: HubUser }>("/api/me");
        const u = data.user;
        const prev = prevPermsRef.current;
        if (prev) {
          const changes: string[] = [];
          if (u.musicEnabled !== prev.music) changes.push(u.musicEnabled ? "🎵 背景音乐已为你开启" : "🎵 背景音乐已关闭");
          if (u.petEnabled !== prev.pet) changes.push(u.petEnabled ? "🐦 宠物 Robin 已为你开启" : "🐦 宠物 Robin 已关闭");
          if (u.accessLevel !== prev.level) changes.push(u.accessLevel === "premium" ? "⭐ 已升级为高级用户" : "⭐ 等级已调整为普通用户");
          if (changes.length) flash(changes.join("；"));
        }
        setMe(u);
        prevPermsRef.current = { music: u.musicEnabled, pet: u.petEnabled, level: u.accessLevel };
      } catch { /* session expired or network — silently ignore */ }
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, [flash]);

  if (booting) {
    return <main className={styles.page}><div className={styles.shell}><p className={styles.empty}>加载中…</p></div></main>;
  }

  return (
    <main className={styles.page}>
      <header className={styles.hero}>
        <div className={styles.heroGlow} aria-hidden="true" />
        <div className={styles.heroFade} aria-hidden="true" />
        <div className={styles.heroInner}>
          <div className={styles.heroTools}>
            <Link className={styles.backLink} href="/">返回主站</Link>
            <button className={styles.themeToggle} onClick={cycleTheme}>切换主题</button>
          </div>
          <span>MONITOR HUB</span>
          <h1>开播 / 动态 提醒订阅</h1>
          <p>登录后上传你自己的 B 站 Cookie，添加要盯的主播，配置属于你自己的通知渠道。</p>
        </div>
      </header>
      <div className={styles.shell}>

        {error && <div className={`${styles.notice} ${styles.error}`}>{error}</div>}
        {notice && <div className={`${styles.notice} ${styles.ok}`}>{notice}</div>}

        {!me ? (
          <AuthCard
            inviteRequired={inviteRequired}
            busy={busy}
            setBusy={setBusy}
            onError={(m) => flash(m, false)}
            onAuthed={async (user) => {
              setMe(user);
              try {
                const session = await hubRequest<{ user: HubUser; isAdmin?: boolean }>("/api/me");
                setMe(session.user);
                setIsAdmin(Boolean(session.isAdmin));
                await Promise.all([
                  loadData(),
                  loadSurveys().catch(() => undefined),
                  session.isAdmin ? loadAdminUsers() : Promise.resolve(),
                  session.isAdmin ? loadAdminInvites() : Promise.resolve(),
                  session.isAdmin ? loadAdminFeedback() : Promise.resolve(),
                  session.isAdmin ? loadAdminSurveys() : Promise.resolve(),
                ]);
              } catch { /* empty on first login */ }
              flash("欢迎回来！");
            }}
          />
        ) : (
          <>
            <section className={styles.card}>
              <div className={styles.topbar}>
                <div>
                  <span className={styles.eyebrow}>ACCOUNT</span>
                  <h2>{me.email}</h2>
                  <small>各人只见各人的订阅与渠道</small>
                </div>
                <div className={styles.row}>
                  <button className={styles.ghost} onClick={async () => {
                    await hubRequest("/api/auth/logout", { method: "POST" });
                    setMe(null); setTargets([]); setChannels([]); setIsAdmin(false); setAdminUsers([]); setAdminInvites([]); setSurveys([]); setAdminSurveys([]); flash("已退出登录");
                  }}>退出登录</button>
                  <button className={`${styles.ghost} ${styles.danger}`} onClick={async () => {
                    if (!window.confirm("确定注销账号？你的订阅、渠道与已上传 Cookie 都会被清除。")) return;
                    await hubRequest("/api/me/account", { method: "DELETE" });
                    setMe(null); setTargets([]); setChannels([]); setIsAdmin(false); setAdminUsers([]); setAdminInvites([]); setSurveys([]); setAdminSurveys([]); flash("账号已注销，数据已清除");
                  }}>注销账号</button>
                </div>
              </div>
            </section>

            {isAdmin && (
              <div className={styles.adminWorkspace}>
                <div className={styles.adminWorkspaceHead}>
                  <span>ADMIN CONSOLE</span>
                  <h2>后台管理</h2>
                  <p>控制注册入口与用户专属功能。管理员身份只由服务器环境变量决定，邀请码不会授予管理员权限。</p>
                </div>
                <InviteAdminCard
                  invites={adminInvites}
                  inviteRequired={inviteRequired}
                  busy={busy}
                  setBusy={setBusy}
                  onChange={loadAdminInvites}
                  onError={(message) => flash(message, false)}
                  onNotice={(message) => flash(message)}
                />
                <FeatureApprovalCard
                  users={adminUsers}
                  busy={busy}
                  setBusy={setBusy}
                  onChange={loadAdminUsers}
                  onError={(message) => flash(message, false)}
                  onNotice={(message) => flash(message)}
                />
                <FeedbackAdminCard
                  feedback={adminFeedback}
                  onChange={loadAdminFeedback}
                  onError={(message) => flash(message, false)}
                />
                <SurveyAdminCard
                  surveys={adminSurveys}
                  busy={busy}
                  setBusy={setBusy}
                  onChange={loadAdminSurveys}
                  onError={(message) => flash(message, false)}
                  onNotice={(message) => flash(message)}
                />
                {isLocalHost() && <AiAuditCard />}
                {isLocalHost() && (
                  <ManualActivityCard onNotice={(m) => flash(m)} onError={(m) => flash(m, false)} />
                )}
                {isLocalHost() && (
                  <GameNewsSourcesCard onNotice={(m) => flash(m)} onError={(m) => flash(m, false)} />
                )}
              </div>
            )}

            <CookieCard hasCookie={hasCookie} status={cookieStatus} busy={busy} setBusy={setBusy} onDone={(has, msg) => { setHasCookie(has); setCookieStatus(""); flash(msg); }} onError={(m) => flash(m, false)} />

            <SecurityCard
              user={me}
              busy={busy}
              setBusy={setBusy}
              onChanged={(enabled) => setMe((current) => (current ? { ...current, totpEnabled: enabled } : current))}
              onError={(m) => flash(m, false)}
              onNotice={(m) => flash(m)}
            />

            <PasswordCard
              busy={busy}
              setBusy={setBusy}
              onError={(m) => flash(m, false)}
              onNotice={(m) => flash(m)}
            />

            <TargetCard
              targets={targets}
              limit={limits.maxTargets}
              busy={busy}
              setBusy={setBusy}
              onError={(m) => flash(m, false)}
              onChange={async (msg) => { await loadData(); if (msg) flash(msg); }}
            />

            <ChannelCard
              channels={channels}
              limit={limits.maxChannels}
              busy={busy}
              setBusy={setBusy}
              onError={(m) => flash(m, false)}
              onChange={async (msg) => { await loadData(); if (msg) flash(msg); }}
              onNotice={(m) => flash(m)}
            />

            <DeliveryCard onError={(m) => flash(m, false)} />

            <SurveyCard
              surveys={surveys}
              busy={busy}
              setBusy={setBusy}
              onDone={async () => { await loadSurveys().catch(() => undefined); flash("问卷已提交，谢谢你的反馈！"); }}
              onError={(m) => flash(m, false)}
            />
          </>
        )}

        <ContactCard onError={(m) => flash(m, false)} onNotice={(m) => flash(m)} />
      </div>
    </main>
  );
}

function InviteAdminCard({ invites, inviteRequired, busy, setBusy, onChange, onError, onNotice }: {
  invites: HubInvite[];
  inviteRequired: boolean;
  busy: string;
  setBusy: (value: string) => void;
  onChange: () => Promise<void>;
  onError: (message: string) => void;
  onNotice: (message: string) => void;
}) {
  const [kind, setKind] = useState<"access" | "premium">("access");
  const [maxUses, setMaxUses] = useState("1");
  const [validDays, setValidDays] = useState("30");
  const [createdCode, setCreatedCode] = useState("");
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  const create = async () => {
    setBusy("invite-create");
    try {
      const result = await hubRequest<{ invite: HubInvite & { code: string } }>("/api/admin/invites", {
        method: "POST",
        body: JSON.stringify({ kind, maxUses: Number(maxUses), validDays: Number(validDays) }),
      });
      setCreatedCode(result.invite.code);
      await onChange();
      onNotice("邀请码已生成，明文只显示这一次");
    } catch (error) {
      onError(error instanceof Error ? error.message : "生成失败");
    } finally {
      setBusy("");
    }
  };

  return (
    <section className={`${styles.card} ${styles.adminPanel}`}>
      <div className={styles.approvalHead}>
        <div><span>INVITATION</span><h2>邀请码</h2></div>
        <small>{inviteRequired ? "当前仅限邀请注册" : "当前已开放注册"}</small>
      </div>
      <p className={styles.hint}>准入邀请只允许注册；高级邀请会直接授予最高普通用户等级，并开启音乐和 Robin。</p>
      <div className={styles.inviteComposer}>
        <label><span>用途</span><select value={kind} onChange={(event) => setKind(event.target.value as "access" | "premium")}><option value="access">准入邀请</option><option value="premium">高级邀请</option></select></label>
        <label><span>可用次数</span><input type="number" min="1" max="10000" value={maxUses} onChange={(event) => setMaxUses(event.target.value)} /></label>
        <label><span>有效天数</span><input type="number" min="1" max="3650" value={validDays} onChange={(event) => setValidDays(event.target.value)} /></label>
        <button type="button" className={styles.primary} disabled={busy === "invite-create"} onClick={create}>{busy === "invite-create" ? "生成中…" : "生成邀请码"}</button>
      </div>
      {createdCode && (
        <div className={styles.inviteReveal}>
          <div><small>请现在保存，刷新后不再显示完整邀请码</small><strong>{createdCode}</strong></div>
          <button type="button" onClick={async () => { await navigator.clipboard.writeText(createdCode); onNotice("邀请码已复制"); }}>复制</button>
        </div>
      )}
      <div className={styles.inviteList}>
        {invites.map((invite) => {
          const expired = Boolean(invite.expires_at && new Date(invite.expires_at).getTime() <= now);
          const inactive = !invite.enabled || invite.uses >= invite.max_uses || expired;
          return (
            <div className={styles.inviteRow} key={invite.id}>
              <div className={styles.inviteCode}><strong>{invite.code_prefix}••••••••••••</strong><small>{invite.kind === "premium" ? "高级邀请" : "准入邀请"} · {invite.uses}/{invite.max_uses} 次</small></div>
              <div className={styles.inviteMeta}>
                <span className={inactive ? styles.inviteInactive : ""}>{inactive ? "已失效" : `${new Date(invite.expires_at).toLocaleDateString("zh-CN")} 到期`}</span>
                {!inactive && <button type="button" disabled={busy === `invite-${invite.id}`} onClick={async () => {
                  setBusy(`invite-${invite.id}`);
                  try { await hubRequest(`/api/admin/invites/${invite.id}`, { method: "DELETE" }); await onChange(); onNotice("邀请码已停用"); }
                  catch (error) { onError(error instanceof Error ? error.message : "停用失败"); }
                  finally { setBusy(""); }
                }}>停用</button>}
              </div>
            </div>
          );
        })}
        {!invites.length && <p className={styles.empty}>还没有生成邀请码。</p>}
      </div>
    </section>
  );
}

function FeatureApprovalCard({ users, busy, setBusy, onChange, onError, onNotice }: {
  users: HubAdminUser[];
  busy: string;
  setBusy: (value: string) => void;
  onChange: () => Promise<void>;
  onError: (message: string) => void;
  onNotice: (message: string) => void;
}) {
  const update = async (user: HubAdminUser, feature: "music" | "pet") => {
    const key = `feature-${user.id}-${feature}`;
    setBusy(key);
    const musicEnabled = feature === "music" ? !user.music_enabled : Boolean(user.music_enabled);
    const petEnabled = feature === "pet" ? !user.pet_enabled : Boolean(user.pet_enabled);
    try {
      await hubRequest(`/api/admin/users/${user.id}/features`, {
        method: "POST",
        body: JSON.stringify({ musicEnabled, petEnabled }),
      });
      await onChange();
      onNotice(`${user.email} 的${feature === "music" ? "音乐" : " Robin"}权限已更新`);
    } catch (error) {
      onError(error instanceof Error ? error.message : "审批失败");
    } finally {
      setBusy("");
    }
  };

  return (
    <section className={`${styles.card} ${styles.approvalCard}`}>
      <div className={styles.approvalHead}>
        <div>
          <span>ADMIN ACCESS</span>
          <h2>彩蛋权限审批</h2>
        </div>
        <small>{users.length} 位用户</small>
      </div>
      <p className={styles.hint}>审批后，该用户登录官网时才能看到背景音乐和 Robin；关闭后重新聚焦或刷新页面即失效。</p>
      <div className={styles.approvalList}>
        {users.map((user) => (
          <div className={styles.approvalRow} key={user.id}>
            <div className={styles.approvalIdentity}>
              <strong>{user.email}</strong>
              <small>{user.access_level === "premium" ? "高级用户" : "普通用户"} · {new Date(user.created_at).toLocaleDateString("zh-CN")} 注册</small>
            </div>
            <div className={styles.approvalActions}>
              <button
                type="button"
                aria-pressed={Boolean(user.music_enabled)}
                className={user.music_enabled ? styles.featureAllowed : ""}
                disabled={busy === `feature-${user.id}-music`}
                onClick={() => update(user, "music")}
              >
                <span aria-hidden="true">♪</span>音乐
              </button>
              <button
                type="button"
                aria-pressed={Boolean(user.pet_enabled)}
                className={user.pet_enabled ? styles.featureAllowed : ""}
                disabled={busy === `feature-${user.id}-pet`}
                onClick={() => update(user, "pet")}
              >
                <span aria-hidden="true">R</span>Robin
              </button>
            </div>
          </div>
        ))}
        {!users.length && <p className={styles.empty}>还没有注册用户。</p>}
      </div>
    </section>
  );
}

function AuthCard({ inviteRequired, busy, setBusy, onAuthed, onError }: {
  inviteRequired: boolean;
  busy: string; setBusy: (v: string) => void;
  onAuthed: (user: HubUser) => void; onError: (m: string) => void;
}) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [consent, setConsent] = useState(false);
  const [token, setToken] = useState("");
  const [inviteCode, setInviteCode] = useState("");
  // 部署引导令牌：只在服务器配了 HUB_ADMIN_BOOTSTRAP_TOKEN 且注册管理员邮箱时才需要，普通用户留空。
  const [bootstrapToken, setBootstrapToken] = useState("");
  // 服务端确认密码正确但账号开了两步验证时，展开动态密码输入框。
  const [totpNeeded, setTotpNeeded] = useState(false);
  const [totpCode, setTotpCode] = useState("");

  const submit = async () => {
    setBusy("auth");
    try {
      const isRegister = mode === "register";
      const route = isRegister ? "/api/auth/register" : "/api/auth/login";
      // 登录也携带人机验证 token：管理员邮箱对外可见，登录接口不能裸奔。
      const body = isRegister
        ? { email, password, consent, inviteCode: inviteCode.trim(), turnstileToken: token, adminBootstrapToken: bootstrapToken.trim() }
        : { email, password, turnstileToken: token, totpCode: totpCode.trim() };
      const data = await hubRequest<{ user: HubUser }>(route, {
        method: "POST",
        body: JSON.stringify(body),
      });
      setTotpNeeded(false); setTotpCode("");
      onAuthed(data.user);
    } catch (e) {
      if ((e as { totpRequired?: boolean }).totpRequired) setTotpNeeded(true);
      onError(e instanceof Error ? e.message : "操作失败");
    } finally {
      setBusy("");
    }
  };

  const registerBlocked = mode === "register" && (!consent || (Boolean(TURNSTILE_SITEKEY) && !token));
  const loginBlocked = mode === "login" && Boolean(TURNSTILE_SITEKEY) && !token;

  return (
    <section className={`${styles.card} ${styles.authCard}`}>
      <h2>欢迎回来</h2>
      <p className={styles.hint}>登录后管理你的订阅目标与通知渠道。密码至少 8 位。</p>
      <div className={styles.authTabs}>
        <button className={mode === "login" ? styles.authTabOn : ""} onClick={() => { setMode("login"); setTotpNeeded(false); setTotpCode(""); }}>登录</button>
        <button className={mode === "register" ? styles.authTabOn : ""} onClick={() => { setMode("register"); setTotpNeeded(false); setTotpCode(""); }}>注册</button>
      </div>
      <div className={styles.field}>
        <label htmlFor="hub-auth-email">邮箱</label>
        <input id="hub-auth-email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@example.com" autoComplete="email" />
      </div>
      <div className={styles.field}>
        <label htmlFor="hub-auth-password">密码</label>
        <input id="hub-auth-password" type="password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="至少 8 位" autoComplete={mode === "login" ? "current-password" : "new-password"} />
      </div>
      {mode === "login" && totpNeeded && (
        <div className={styles.field}>
          <label htmlFor="hub-auth-totp">动态密码（手机验证器中的 6 位数字）</label>
          <input id="hub-auth-totp" inputMode="numeric" maxLength={6} value={totpCode} onChange={(e) => setTotpCode(e.target.value.replace(/\D/g, ""))} placeholder="000000" autoComplete="one-time-code" />
        </div>
      )}
      {mode === "login" && TURNSTILE_SITEKEY && <Turnstile sitekey={TURNSTILE_SITEKEY} onToken={setToken} />}
      {mode === "register" && (
        <>
          <div className={styles.field}>
            <label htmlFor="hub-auth-invite">邀请码{inviteRequired ? "" : "（可选）"}</label>
            <input id="hub-auth-invite" value={inviteCode} onChange={(e) => setInviteCode(e.target.value.toUpperCase())} placeholder={inviteRequired ? "当前仅限邀请注册" : "高级邀请码可直接解锁专属功能"} autoComplete="off" />
          </div>
          <div className={styles.field}>
            <label htmlFor="hub-auth-bootstrap">部署引导令牌（仅首次部署注册管理员时需要，普通用户留空）</label>
            <input id="hub-auth-bootstrap" type="password" value={bootstrapToken} onChange={(e) => setBootstrapToken(e.target.value)} placeholder="留空" autoComplete="off" />
          </div>
          {TURNSTILE_SITEKEY && <Turnstile sitekey={TURNSTILE_SITEKEY} onToken={setToken} />}
          <label className={styles.consent}>
            <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
            <span>我已阅读并同意本站的服务条款与隐私声明，并知悉上传的 Cookie 仅用于为我自己检测开播与动态。</span>
          </label>
        </>
      )}
      <div className={styles.row}>
        <button className={styles.primary} disabled={busy === "auth" || registerBlocked || loginBlocked} onClick={submit}>
          {busy === "auth" ? "处理中…" : mode === "login" ? "登录" : "注册"}
        </button>
      </div>
    </section>
  );
}

function Turnstile({ sitekey, onToken }: { sitekey: string; onToken: (token: string) => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const SCRIPT_ID = "cf-turnstile-script";
    const render = () => {
      const el = ref.current;
      if (window.turnstile && el && !el.dataset.rendered) {
        window.turnstile.render(el, { sitekey, callback: (t: string) => onToken(t) });
        el.dataset.rendered = "1";
      }
    };
    if (!document.getElementById(SCRIPT_ID)) {
      const script = document.createElement("script");
      script.id = SCRIPT_ID;
      script.src = "https://challenges.cloudflare.com/turnstile/v0/api.js";
      script.async = true;
      script.defer = true;
      script.onload = render;
      document.head.appendChild(script);
    } else {
      render();
    }
  }, [sitekey, onToken]);
  return <div ref={ref} className={styles.field} />;
}

// 两步验证：手机验证器动态密码（TOTP）的开启/关闭。
function SecurityCard({ user, busy, setBusy, onChanged, onError, onNotice }: {
  user: HubUser; busy: string; setBusy: (v: string) => void;
  onChanged: (enabled: boolean) => void; onError: (m: string) => void; onNotice: (m: string) => void;
}) {
  const [setup, setSetup] = useState<{ secret: string; otpauth: string } | null>(null);
  const [code, setCode] = useState("");
  return (
    <section className={styles.card}>
      <span className={styles.eyebrow}>SECURITY</span>
      <h2>两步验证</h2>
      <p className={styles.hint}>
        {user.totpEnabled
          ? "已开启：登录时除密码外还需输入手机验证器中的 6 位动态密码。"
          : "用手机验证器（Google Authenticator、Microsoft Authenticator、1Password 等）生成动态密码，即使密码泄露账号也进不来。"}
      </p>
      {!user.totpEnabled && !setup && (
        <div className={styles.row}>
          <button className={styles.primary} disabled={busy === "totp"} onClick={async () => {
            setBusy("totp");
            try {
              const data = await hubRequest<{ secret: string; otpauth: string }>("/api/me/totp/setup", { method: "POST" });
              setSetup(data); setCode("");
            } catch (e) { onError(e instanceof Error ? e.message : "生成失败"); } finally { setBusy(""); }
          }}>生成密钥</button>
        </div>
      )}
      {!user.totpEnabled && setup && (
        <>
          <div className={styles.field}>
            <label htmlFor="hub-two-factor-key">在验证器中手动输入这串密钥（或在手机上直接点下方链接）</label>
            <input id="hub-two-factor-key" readOnly value={setup.secret} onFocus={(e) => e.currentTarget.select()} />
          </div>
          <p className={styles.hint}><a href={setup.otpauth}>otpauth 快捷添加链接</a>（在装有验证器的设备上打开）</p>
          <div className={styles.field}>
            <label htmlFor="hub-two-factor-enable">输入验证器显示的 6 位动态密码以确认开启</label>
            <input id="hub-two-factor-enable" inputMode="numeric" maxLength={6} value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} placeholder="000000" />
          </div>
          <div className={styles.row}>
            <button className={styles.primary} disabled={busy === "totp" || code.length !== 6} onClick={async () => {
              setBusy("totp");
              try {
                await hubRequest("/api/me/totp/enable", { method: "POST", body: JSON.stringify({ code }) });
                setSetup(null); setCode(""); onChanged(true); onNotice("两步验证已开启，下次登录生效");
              } catch (e) { onError(e instanceof Error ? e.message : "开启失败"); } finally { setBusy(""); }
            }}>确认开启</button>
            <button className={styles.ghost} onClick={() => { setSetup(null); setCode(""); }}>取消</button>
          </div>
        </>
      )}
      {user.totpEnabled && (
        <>
          <div className={styles.field}>
            <label htmlFor="hub-two-factor-disable">输入当前动态密码以关闭两步验证</label>
            <input id="hub-two-factor-disable" inputMode="numeric" maxLength={6} value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} placeholder="000000" />
          </div>
          <div className={styles.row}>
            <button className={`${styles.ghost} ${styles.danger}`} disabled={busy === "totp" || code.length !== 6} onClick={async () => {
              setBusy("totp");
              try {
                await hubRequest("/api/me/totp/disable", { method: "POST", body: JSON.stringify({ code }) });
                setCode(""); onChanged(false); onNotice("两步验证已关闭");
              } catch (e) { onError(e instanceof Error ? e.message : "关闭失败"); } finally { setBusy(""); }
            }}>关闭两步验证</button>
          </div>
        </>
      )}
    </section>
  );
}

// 改密码：验当前密码后更新，其他已登录设备会被踢下线，当前会话不受影响。
function PasswordCard({ busy, setBusy, onError, onNotice }: {
  busy: string; setBusy: (v: string) => void;
  onError: (m: string) => void; onNotice: (m: string) => void;
}) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const mismatch = confirm.length > 0 && next !== confirm;
  return (
    <section className={styles.card}>
      <span className={styles.eyebrow}>PASSWORD</span>
      <h2>修改密码</h2>
      <p className={styles.hint}>修改后其他已登录设备会自动退出，当前设备保持登录。</p>
      <div className={styles.field}>
        <label htmlFor="hub-change-password-current">当前密码</label>
        <input id="hub-change-password-current" type="password" value={current} onChange={(e) => setCurrent(e.target.value)} autoComplete="current-password" />
      </div>
      <div className={styles.field}>
        <label htmlFor="hub-change-password-new">新密码（至少 8 位）</label>
        <input id="hub-change-password-new" type="password" value={next} onChange={(e) => setNext(e.target.value)} autoComplete="new-password" />
      </div>
      <div className={styles.field}>
        <label htmlFor="hub-change-password-confirm">再输一次新密码</label>
        <input id="hub-change-password-confirm" type="password" value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="new-password" />
        {mismatch && <small style={{ color: "#c0392b" }}>两次输入的新密码不一致</small>}
      </div>
      <div className={styles.row}>
        <button
          className={styles.primary}
          disabled={busy === "password" || !current || next.length < 8 || next !== confirm}
          onClick={async () => {
            setBusy("password");
            try {
              const result = await hubRequest<{ ok: boolean; otherSessionsRemoved: number }>("/api/me/password", {
                method: "POST",
                body: JSON.stringify({ currentPassword: current, newPassword: next }),
              });
              setCurrent(""); setNext(""); setConfirm("");
              onNotice(result.otherSessionsRemoved
                ? `密码已修改，${result.otherSessionsRemoved} 个其他设备的登录已退出`
                : "密码已修改");
            } catch (e) { onError(e instanceof Error ? e.message : "修改失败"); } finally { setBusy(""); }
          }}
        >{busy === "password" ? "修改中…" : "确认修改"}</button>
      </div>
    </section>
  );
}

const DELIVERY_EVENT_LABELS: Record<string, string> = {
  live_start: "开播提醒",
  dynamic_new: "动态提醒",
  test: "测试通知",
};

// 通知记录：每次真实投递（含失败）的历史，用户自查“为什么没收到通知”。
function DeliveryCard({ onError }: { onError: (m: string) => void }) {
  const [rows, setRows] = useState<HubDelivery[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    const data = await hubRequest<{ deliveries: HubDelivery[] }>("/api/me/deliveries?limit=100");
    setRows(data.deliveries);
    setLoaded(true);
  }, []);

  useEffect(() => {
    // 延到下一拍再拉，避免 effect 内同步 setState 触发级联渲染。
    const timer = window.setTimeout(() => { load().catch(() => setLoaded(true)); }, 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  return (
    <section className={styles.card}>
      <div className={styles.topbar}>
        <div>
          <span className={styles.eyebrow}>DELIVERIES</span>
          <h2>通知记录</h2>
          <small>渠道每次发送（含失败）都在这里，保留最近 30 天</small>
        </div>
        <button className={styles.ghost} disabled={refreshing} onClick={async () => {
          setRefreshing(true);
          try { await load(); } catch (e) { onError(e instanceof Error ? e.message : "加载失败"); } finally { setRefreshing(false); }
        }}>{refreshing ? "刷新中…" : "刷新"}</button>
      </div>
      <div className={styles.deliveryList}>
        {rows.map((row) => (
          <div className={styles.deliveryRow} key={row.id}>
            <span className={row.ok ? styles.deliveryOk : styles.deliveryFail}>{row.ok ? "✓ 已送达" : "✕ 失败"}</span>
            <div className={styles.deliveryCopy}>
              <b>
                {DELIVERY_EVENT_LABELS[row.event] || row.event}
                {row.target_name ? ` · ${row.target_name}` : row.target_key ? ` · ${row.target_key}` : ""}
              </b>
              <small>
                {row.channel_type ? CHANNEL_LABELS[row.channel_type] : "渠道已删除"}
                {!row.ok && row.detail ? ` · ${row.detail}` : ""}
              </small>
            </div>
            <time>{new Date(row.created_at).toLocaleString("zh-CN", { hour12: false })}</time>
          </div>
        ))}
        {loaded && !rows.length && <p className={styles.empty}>还没有投递记录。添加渠道后点“测试”或等待一次开播/动态提醒。</p>}
        {!loaded && <p className={styles.empty}>加载中…</p>}
      </div>
    </section>
  );
}

// 公开联系入口：常驻只留一条入口卡，点“留言 / 申诉”弹层，先选来意（二级）再填表单。
// 类别作为前缀拼进留言正文，后端 /api/feedback 零改动。
const CONTACT_CATEGORIES = [
  { name: "权利人申诉", brief: "内容涉及你的权益，需要下线或更正" },
  { name: "问题反馈", brief: "使用问题、建议或其他想说的" },
] as const;

function ContactCard({ onError, onNotice }: { onError: (m: string) => void; onNotice: (m: string) => void }) {
  const [open, setOpen] = useState(false);
  const [category, setCategory] = useState<"" | (typeof CONTACT_CATEGORIES)[number]["name"]>("");
  const [message, setMessage] = useState("");
  const [replyTo, setReplyTo] = useState("");
  const [token, setToken] = useState("");
  const [sending, setSending] = useState(false);
  const [sent, setSent] = useState(false);
  const contactDialog = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    const dialog = contactDialog.current;
    if (open && dialog && !dialog.open) dialog.showModal();
  }, [open]);

  const close = () => {
    contactDialog.current?.close();
    setOpen(false);
    // 发送成功后关闭顺带清空，下次打开是全新表单；未发送的草稿保留。
    if (sent) { setSent(false); setCategory(""); setMessage(""); setReplyTo(""); }
  };

  return (
    <>
      <section className={styles.card}>
        <div className={styles.topbar}>
          <div>
            <span className={styles.eyebrow}>CONTACT</span>
            <h2>联系我们</h2>
            <small>权利人申诉、问题反馈都从这里进，无需登录</small>
          </div>
          <button className={styles.ghost} onClick={() => setOpen(true)}>留言 / 申诉</button>
        </div>
      </section>
      {open && (
        <dialog ref={contactDialog} className={styles.modalOverlay} aria-labelledby="contact-dialog-title"
          onCancel={(event) => { event.preventDefault(); close(); }}
          onClick={(event) => { if (event.target === event.currentTarget) close(); }}>
          <div className={styles.modalDialog}>
            <button className={styles.modalClose} onClick={close} aria-label="关闭">×</button>
            {sent ? (
              <>
                <h2 id="contact-dialog-title">已送达</h2>
                <p className={styles.hint}>留言已送达，我们会尽快处理。涉及侵权的内容将在核实后 24 小时内下线。</p>
                <button className={styles.primary} onClick={close}>好的</button>
              </>
            ) : (
              <>
                <h2 id="contact-dialog-title">联系我们</h2>
                <p className={styles.hint}>先选择来意，再写下详情。无需登录。</p>
                <div className={styles.categoryGrid}>
                  {CONTACT_CATEGORIES.map((item) => (
                    <button key={item.name} className={`${styles.categoryOption} ${category === item.name ? styles.categoryOn : ""}`} aria-pressed={category === item.name} onClick={() => setCategory(item.name)}>
                      <b>{item.name}</b>
                      <small>{item.brief}</small>
                    </button>
                  ))}
                </div>
                {category && (
                  <>
                    <div className={styles.field}>
                      <label htmlFor="hub-contact-message">{category === "权利人申诉" ? "申诉内容" : "反馈内容"}</label>
                      <textarea id="hub-contact-message" rows={4} maxLength={2000} value={message} onChange={(e) => setMessage(e.target.value)}
                        placeholder={category === "权利人申诉" ? "请说明涉及的内容与你的权利主张（至少 5 个字）" : "请描述你遇到的问题或建议（至少 5 个字）"} />
                    </div>
                    <div className={styles.field}>
                      <label htmlFor="hub-contact-email">回复邮箱（可选，需要回复时填写）</label>
                      <input id="hub-contact-email" type="email" value={replyTo} onChange={(e) => setReplyTo(e.target.value)} placeholder="you@example.com" />
                    </div>
                    {TURNSTILE_SITEKEY && <Turnstile sitekey={TURNSTILE_SITEKEY} onToken={setToken} />}
                    <div className={styles.row}>
                      <button
                        className={styles.primary}
                        disabled={sending || message.trim().length < 5 || (Boolean(TURNSTILE_SITEKEY) && !token)}
                        onClick={async () => {
                          setSending(true);
                          try {
                            await hubRequest("/api/feedback", {
                              method: "POST",
                              body: JSON.stringify({ message: `【${category}】${message.trim()}`, replyTo: replyTo.trim(), turnstileToken: token }),
                            });
                            setSent(true); onNotice("留言已送达");
                          } catch (e) { onError(e instanceof Error ? e.message : "发送失败"); } finally { setSending(false); }
                        }}
                      >{sending ? "发送中…" : "发送留言"}</button>
                    </div>
                  </>
                )}
              </>
            )}
          </div>
        </dialog>
      )}
    </>
  );
}

// 管理员侧：查看/清理访客留言。
function FeedbackAdminCard({ feedback, onChange, onError }: {
  feedback: HubFeedback[]; onChange: () => Promise<void>; onError: (m: string) => void;
}) {
  return (
    <section className={`${styles.card} ${styles.adminPanel}`}>
      <span className={styles.eyebrow}>FEEDBACK</span>
      <h2>访客留言</h2>
      <p className={styles.hint}>联系表单收到的留言，最多展示最近 100 条。</p>
      {!feedback.length && <p className={styles.empty}>暂无留言</p>}
      {feedback.map((item) => (
        <div key={item.id} className={styles.field}>
          <label>
            {new Date(item.created_at).toLocaleString("zh-CN")}
            {item.reply_to ? ` · 回复：${item.reply_to}` : " · 未留邮箱"}
            {item.client_ip ? ` · ${item.client_ip}` : ""}
          </label>
          <p style={{ margin: "4px 0 8px", whiteSpace: "pre-wrap" }}>{item.message}</p>
          <button className={`${styles.ghost} ${styles.danger}`} onClick={async () => {
            try {
              await hubRequest(`/api/admin/feedback/${item.id}`, { method: "DELETE" });
              await onChange();
            } catch (e) { onError(e instanceof Error ? e.message : "删除失败"); }
          }}>删除</button>
        </div>
      ))}
    </section>
  );
}

// 用户侧问卷：一次只展示一份未填写的，提交后自动轮到下一份；没有待填问卷时整张卡不渲染。
function SurveyCard({ surveys, busy, setBusy, onDone, onError }: {
  surveys: HubSurvey[]; busy: string; setBusy: (v: string) => void;
  onDone: () => Promise<void>; onError: (m: string) => void;
}) {
  const survey = surveys[0];
  if (!survey) return null;
  // key 绑问卷 id：切到下一份时答题状态自动重置。
  return <SurveyForm key={survey.id} survey={survey} pending={surveys.length} busy={busy} setBusy={setBusy} onDone={onDone} onError={onError} />;
}

function SurveyForm({ survey, pending, busy, setBusy, onDone, onError }: {
  survey: HubSurvey; pending: number; busy: string; setBusy: (v: string) => void;
  onDone: () => Promise<void>; onError: (m: string) => void;
}) {
  const [answers, setAnswers] = useState<string[]>(() => survey.questions.map(() => ""));
  const setAnswer = (index: number, value: string) => {
    setAnswers((current) => current.map((item, i) => (i === index ? value : item)));
  };
  const complete = answers.every((value) => value.trim().length > 0);

  return (
    <section className={styles.card}>
      <span className={styles.eyebrow}>SURVEY</span>
      <h2>调查问卷：{survey.title}{pending > 1 ? <small className={styles.count}> 还有 {pending - 1} 份待填</small> : null}</h2>
      <p className={styles.hint}>花一分钟告诉我们使用感受，每份问卷只需填一次。</p>
      {survey.questions.map((question, index) => (
        <div key={index} className={styles.field}>
          <label>{index + 1}. {question.text}</label>
          {question.type === "rating" && (
            <div className={styles.row}>
              {["1", "2", "3", "4", "5"].map((score) => (
                <button key={score} type="button" className={answers[index] === score ? styles.primary : styles.ghost}
                  onClick={() => setAnswer(index, score)}>{score} 分</button>
              ))}
            </div>
          )}
          {question.type === "choice" && (
            <div className={styles.row}>
              {(question.options || []).map((option) => (
                <button key={option} type="button" className={answers[index] === option ? styles.primary : styles.ghost}
                  onClick={() => setAnswer(index, option)}>{option}</button>
              ))}
            </div>
          )}
          {question.type === "text" && (
            <textarea rows={3} maxLength={500} value={answers[index]} placeholder="随便写点什么都行（最多 500 字）"
              onChange={(e) => setAnswer(index, e.target.value)} />
          )}
        </div>
      ))}
      <button className={styles.primary} disabled={busy === "survey" || !complete} onClick={async () => {
        setBusy("survey");
        try {
          await hubRequest(`/api/me/surveys/${survey.id}/response`, {
            method: "POST",
            body: JSON.stringify({ answers: answers.map((value) => value.trim()) }),
          });
          await onDone();
        } catch (e) { onError(e instanceof Error ? e.message : "提交失败"); } finally { setBusy(""); }
      }}>提交问卷</button>
    </section>
  );
}

const QUESTION_TYPE_LABELS: Record<HubSurveyQuestion["type"], string> = {
  rating: "评分（1-5）",
  choice: "单选",
  text: "开放文本",
};

type DraftQuestion = { text: string; type: HubSurveyQuestion["type"]; options: string };

// 管理员侧：出题、开关、手动推送邀请、查看/导出结果。
function SurveyAdminCard({ surveys, busy, setBusy, onChange, onError, onNotice }: {
  surveys: HubAdminSurvey[]; busy: string; setBusy: (v: string) => void;
  onChange: () => Promise<void>; onError: (m: string) => void; onNotice: (m: string) => void;
}) {
  const [title, setTitle] = useState("");
  const [draft, setDraft] = useState<DraftQuestion[]>([{ text: "", type: "rating", options: "" }]);
  const [results, setResults] = useState<Record<string, HubSurveyResults>>({});

  const updateDraft = (index: number, patch: Partial<DraftQuestion>) => {
    setDraft((current) => current.map((item, i) => (i === index ? { ...item, ...patch } : item)));
  };

  const create = async () => {
    setBusy("survey-create");
    try {
      await hubRequest("/api/admin/surveys", {
        method: "POST",
        body: JSON.stringify({
          title: title.trim(),
          questions: draft.map((item) => ({
            text: item.text.trim(),
            type: item.type,
            ...(item.type === "choice" ? { options: item.options.split(/[,，]/).map((o) => o.trim()).filter(Boolean) } : {}),
          })),
        }),
      });
      setTitle("");
      setDraft([{ text: "", type: "rating", options: "" }]);
      await onChange();
      onNotice("问卷已创建，用户登录后即可看到");
    } catch (e) { onError(e instanceof Error ? e.message : "创建失败"); } finally { setBusy(""); }
  };

  const toggleResults = async (id: string) => {
    if (results[id]) {
      setResults((current) => { const next = { ...current }; delete next[id]; return next; });
      return;
    }
    try {
      const data = await hubRequest<HubSurveyResults>(`/api/admin/surveys/${id}/results`);
      setResults((current) => ({ ...current, [id]: data }));
    } catch (e) { onError(e instanceof Error ? e.message : "加载结果失败"); }
  };

  // 导出 CSV：加 BOM 让 Excel 直接认 UTF-8；单元格内的引号翻倍转义。
  const exportCsv = (data: HubSurveyResults) => {
    const cell = (value: string) => `"${String(value).replace(/"/g, '""')}"`;
    const head = ["邮箱", "提交时间", ...data.survey.questions.map((q) => q.text)];
    const lines = [head.map(cell).join(",")];
    for (const row of data.responses) {
      lines.push([row.email, new Date(row.created_at).toLocaleString("zh-CN", { hour12: false }), ...row.answers].map(cell).join(","));
    }
    const blob = new Blob(["\uFEFF" + lines.join("\r\n")], { type: "text/csv;charset=utf-8" });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = `问卷结果-${data.survey.title}.csv`;
    link.click();
    URL.revokeObjectURL(link.href);
  };

  const draftReady = title.trim().length >= 2 && draft.length > 0 && draft.every((item) =>
    item.text.trim().length >= 2 && (item.type !== "choice" || item.options.split(/[,，]/).map((o) => o.trim()).filter(Boolean).length >= 2));

  return (
    <section className={`${styles.card} ${styles.adminPanel}`}>
      <span className={styles.eyebrow}>SURVEYS</span>
      <h2>调查问卷</h2>
      <p className={styles.hint}>出题后用户登录即可填写，一人一份；“推送邀请”会沿未填写用户的通知渠道发一条提醒。</p>

      <div className={styles.field}>
        <label htmlFor="hub-survey-title">问卷标题</label>
        <input id="hub-survey-title" value={title} maxLength={100} onChange={(e) => setTitle(e.target.value)} placeholder="例如：使用体验回访（2026 七月）" />
      </div>
      {draft.map((item, index) => (
        <div key={index} className={styles.field}>
          <label>第 {index + 1} 题</label>
          <div className={styles.row}>
            <select value={item.type} style={{ flex: "0 0 130px" }}
              onChange={(e) => updateDraft(index, { type: e.target.value as HubSurveyQuestion["type"] })}>
              {(Object.keys(QUESTION_TYPE_LABELS) as HubSurveyQuestion["type"][]).map((type) => (
                <option key={type} value={type}>{QUESTION_TYPE_LABELS[type]}</option>
              ))}
            </select>
            <input style={{ flex: "1 1 200px" }} value={item.text} maxLength={200}
              onChange={(e) => updateDraft(index, { text: e.target.value })} placeholder="题干" />
            {draft.length > 1 && (
              <button type="button" className={`${styles.ghost} ${styles.danger}`}
                onClick={() => setDraft((current) => current.filter((_, i) => i !== index))}>删题</button>
            )}
          </div>
          {item.type === "choice" && (
            <input value={item.options} onChange={(e) => updateDraft(index, { options: e.target.value })}
              placeholder="选项用逗号分隔，例如：开播提醒，动态提醒，录播下载" />
          )}
        </div>
      ))}
      <div className={styles.row}>
        <button type="button" className={styles.ghost} disabled={draft.length >= 10}
          onClick={() => setDraft((current) => [...current, { text: "", type: "rating", options: "" }])}>+ 加一题</button>
        <button className={styles.primary} disabled={busy === "survey-create" || !draftReady} onClick={create}>
          {busy === "survey-create" ? "创建中…" : "创建问卷"}
        </button>
      </div>

      <div className={styles.list}>
        {!surveys.length && <p className={styles.empty}>还没有问卷。</p>}
        {surveys.map((survey) => (
          <div key={survey.id}>
            <div className={styles.item}>
              <div>
                <span className={styles.tag}>{survey.open ? "开放中" : "已截止"}</span>
                <b>{survey.title}</b>
                <div><small>{survey.questions.length} 道题 · 已收 {survey.responses} 份 · {new Date(survey.created_at).toLocaleDateString("zh-CN")}</small></div>
              </div>
              <div className={styles.row}>
                {Boolean(survey.open) && (
                  <button className={styles.ghost} disabled={busy === `survey-notify-${survey.id}`} onClick={async () => {
                    if (!window.confirm(`给所有还没填过的用户推送“${survey.title}”的邀请？`)) return;
                    setBusy(`survey-notify-${survey.id}`);
                    try {
                      const outcome = await hubRequest<{ notified: number; failed: number }>(`/api/admin/surveys/${survey.id}/notify`, { method: "POST", body: "{}" });
                      onNotice(`邀请已推送：成功 ${outcome.notified} 条，失败 ${outcome.failed} 条`);
                    } catch (e) { onError(e instanceof Error ? e.message : "推送失败"); } finally { setBusy(""); }
                  }}>{busy === `survey-notify-${survey.id}` ? "推送中…" : "推送邀请"}</button>
                )}
                <button className={styles.ghost} onClick={() => toggleResults(survey.id)}>
                  {results[survey.id] ? "收起结果" : "查看结果"}
                </button>
                <button className={styles.ghost} onClick={async () => {
                  try {
                    await hubRequest(`/api/admin/surveys/${survey.id}/open`, { method: "POST", body: JSON.stringify({ open: !survey.open }) });
                    await onChange();
                  } catch (e) { onError(e instanceof Error ? e.message : "操作失败"); }
                }}>{survey.open ? "截止" : "重新开放"}</button>
                <button className={`${styles.ghost} ${styles.danger}`} onClick={async () => {
                  if (!window.confirm("删除问卷会连同所有答卷一起删除，确定？")) return;
                  try {
                    await hubRequest(`/api/admin/surveys/${survey.id}`, { method: "DELETE" });
                    await onChange();
                    onNotice("问卷已删除");
                  } catch (e) { onError(e instanceof Error ? e.message : "删除失败"); }
                }}>删除</button>
              </div>
            </div>
            {results[survey.id] && (
              <div className={styles.field}>
                {!results[survey.id].responses.length && <p className={styles.empty}>还没有人填写。</p>}
                {results[survey.id].responses.map((row, rowIndex) => (
                  <div key={rowIndex} style={{ margin: "6px 0" }}>
                    <label>{row.email} · {new Date(row.created_at).toLocaleString("zh-CN", { hour12: false })}</label>
                    {results[survey.id].survey.questions.map((question, qIndex) => (
                      <p key={qIndex} style={{ margin: "2px 0", whiteSpace: "pre-wrap" }}>
                        <small>{question.text}：</small>{row.answers[qIndex]}{question.type === "rating" ? " 分" : ""}
                      </p>
                    ))}
                  </div>
                ))}
                {results[survey.id].responses.length > 0 && (
                  <button className={styles.ghost} onClick={() => exportCsv(results[survey.id])}>导出 CSV</button>
                )}
              </div>
            )}
          </div>
        ))}
      </div>
    </section>
  );
}

function CookieCard({ hasCookie, status, busy, setBusy, onDone, onError }: {
  hasCookie: boolean; status: string; busy: string; setBusy: (v: string) => void;
  onDone: (has: boolean, msg: string) => void; onError: (m: string) => void;
}) {
  const [value, setValue] = useState("");
  return (
    <section className={styles.card}>
      <span className={styles.eyebrow}>CREDENTIALS</span>
      <h2>我的 B 站 Cookie</h2>
      {hasCookie && status === "expired" && (
        <div className={`${styles.notice} ${styles.error}`}>你的 Cookie 似乎已失效，检测可能已停止，请重新上传。</div>
      )}
      <p className={styles.hint}>
        用于代你调用 B 站接口检测开播与动态。凭据经 AES-256-GCM 加密后存储，不会明文展示。当前状态：{!hasCookie ? "未设置" : status === "expired" ? "已失效" : status === "ok" ? "有效" : "已保存（待检测）"}。
      </p>
      <div className={styles.field}>
        <label htmlFor="hub-bili-cookie">Cookie 字符串（SESSDATA=...; bili_jct=...; ...）</label>
        <input id="hub-bili-cookie" type="password" value={value} onChange={(e) => setValue(e.target.value)} placeholder="粘贴完整 Cookie" />
      </div>
      <div className={styles.row}>
        <button className={styles.primary} disabled={busy === "cookie" || value.trim().length < 10} onClick={async () => {
          setBusy("cookie");
          try {
            await hubRequest("/api/me/cookie", { method: "PUT", body: JSON.stringify({ cookie: value.trim() }) });
            setValue(""); onDone(true, "Cookie 已加密保存");
          } catch (e) { onError(e instanceof Error ? e.message : "保存失败"); } finally { setBusy(""); }
        }}>保存 Cookie</button>
        {hasCookie && (
          <button className={`${styles.ghost} ${styles.danger}`} disabled={busy === "cookie"} onClick={async () => {
            setBusy("cookie");
            try {
              await hubRequest("/api/me/cookie", { method: "DELETE" });
              onDone(false, "Cookie 已删除");
            } catch (e) { onError(e instanceof Error ? e.message : "删除失败"); } finally { setBusy(""); }
          }}>删除 Cookie</button>
        )}
      </div>
    </section>
  );
}

function TargetCard({ targets, limit, busy, setBusy, onChange, onError }: {
  targets: HubTarget[]; limit: number; busy: string; setBusy: (v: string) => void;
  onChange: (msg?: string) => void; onError: (m: string) => void;
}) {
  const [kind, setKind] = useState<"live" | "dynamic">("live");
  const [key, setKey] = useState("");
  const [name, setName] = useState("");
  const atLimit = limit > 0 && targets.length >= limit;

  return (
    <section className={styles.card}>
      <span className={styles.eyebrow}>TARGETS</span>
      <h2>我的订阅目标{limit ? <small className={styles.count}> 已用 {targets.length}/{limit}</small> : null}</h2>
      <p className={styles.hint}>{atLimit ? "已达订阅上限，删除部分目标后可继续添加。" : "添加要盯的主播：直播填房间号，动态填 UID。"}</p>
      <div className={styles.row}>
        <div className={styles.field} style={{ flex: "0 0 130px" }}>
          <label htmlFor="hub-target-type">类型</label>
          <select id="hub-target-type" value={kind} onChange={(e) => setKind(e.target.value as "live" | "dynamic")}>
            <option value="live">开播</option>
            <option value="dynamic">动态</option>
          </select>
        </div>
        <div className={styles.field} style={{ flex: "1 1 140px" }}>
          <label htmlFor="hub-target-key">{kind === "live" ? "房间号" : "UID"}</label>
          <input id="hub-target-key" value={key} onChange={(e) => setKey(e.target.value)} placeholder="纯数字" inputMode="numeric" />
        </div>
        <div className={styles.field} style={{ flex: "1 1 140px" }}>
          <label htmlFor="hub-target-name">备注名（可选）</label>
          <input id="hub-target-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="主播名" />
        </div>
      </div>
      <button className={styles.primary} disabled={busy === "target" || atLimit || !/^\d+$/.test(key.trim())} onClick={async () => {
        setBusy("target");
        try {
          await hubRequest("/api/me/targets", { method: "POST", body: JSON.stringify({ kind, key: key.trim(), name: name.trim() }) });
          setKey(""); setName(""); onChange("已添加订阅");
        } catch (e) { onError(e instanceof Error ? e.message : "添加失败"); } finally { setBusy(""); }
      }}>添加</button>

      <div className={styles.list}>
        {!targets.length && <p className={styles.empty}>还没有订阅目标。</p>}
        {targets.map((t) => (
          <div key={t.id} className={styles.item}>
            <div>
              <span className={styles.tag}>{t.kind === "live" ? "开播" : "动态"}</span>
              <b>{t.name || (t.kind === "live" ? `房间 ${t.key}` : `UID ${t.key}`)}</b>
              <div><small>{t.kind === "live" ? `房间号 ${t.key}` : `UID ${t.key}`}</small></div>
            </div>
            <button className={`${styles.ghost} ${styles.danger}`} onClick={async () => {
              try { await hubRequest(`/api/me/targets/${t.id}`, { method: "DELETE" }); onChange("已删除"); }
              catch (e) { onError(e instanceof Error ? e.message : "删除失败"); }
            }}>删除</button>
          </div>
        ))}
      </div>
    </section>
  );
}

function ChannelCard({ channels, limit, busy, setBusy, onChange, onError, onNotice }: {
  channels: HubChannel[]; limit: number; busy: string; setBusy: (v: string) => void;
  onChange: (msg?: string) => void; onError: (m: string) => void; onNotice: (m: string) => void;
}) {
  const [type, setType] = useState<ChannelType>("ntfy");
  const [config, setConfig] = useState<Record<string, string>>({});
  const set = (field: string, val: string) => setConfig((prev) => ({ ...prev, [field]: val }));
  const atLimit = limit > 0 && channels.length >= limit;

  const add = async () => {
    setBusy("channel");
    try {
      await hubRequest("/api/me/channels", { method: "POST", body: JSON.stringify({ type, config }) });
      setConfig({}); onChange("已添加通知渠道");
    } catch (e) { onError(e instanceof Error ? e.message : "添加失败"); } finally { setBusy(""); }
  };

  return (
    <section className={styles.card}>
      <span className={styles.eyebrow}>CHANNELS</span>
      <h2>我的通知渠道{limit ? <small className={styles.count}> 已用 {channels.length}/{limit}</small> : null}</h2>
      <p className={styles.hint}>{atLimit ? "已达渠道上限，删除部分渠道后可继续添加。" : "可自带 ntfy / Webhook（凭据不离开你的服务），也可代管飞书 / Twilio（加密存储）。"}</p>
      <div className={styles.field}>
        <label htmlFor="hub-channel-type">渠道类型</label>
        <select id="hub-channel-type" value={type} onChange={(e) => { setType(e.target.value as ChannelType); setConfig({}); }}>
          {(Object.keys(CHANNEL_LABELS) as ChannelType[]).map((t) => (
            <option key={t} value={t}>{CHANNEL_LABELS[t]}</option>
          ))}
        </select>
      </div>

      {type === "ntfy" && (
        <>
          <ConfigField label="ntfy 话题（topic）" value={config.topic || ""} onChange={(v) => set("topic", v)} placeholder="4-64 位字母数字" />
          <ConfigField label="ntfy 服务器（可选）" value={config.server || ""} onChange={(v) => set("server", v)} placeholder="https://ntfy.sh" />
        </>
      )}
      {type === "webhook" && (
        <ConfigField label="Webhook 地址" value={config.url || ""} onChange={(v) => set("url", v)} placeholder="https://…" />
      )}
      {type === "feishu" && (
        <>
          <ConfigField label="飞书 Webhook" value={config.webhook || ""} onChange={(v) => set("webhook", v)} placeholder="https://open.feishu.cn/…" />
          <ConfigField label="签名密钥（可选）" value={config.secret || ""} onChange={(v) => set("secret", v)} secret />
        </>
      )}
      {type === "twilio" && (
        <>
          <ConfigField label="Account SID" value={config.accountSid || ""} onChange={(v) => set("accountSid", v)} placeholder="AC…" />
          <ConfigField label="Auth Token" value={config.authToken || ""} onChange={(v) => set("authToken", v)} secret />
          <ConfigField label="发送号码" value={config.from || ""} onChange={(v) => set("from", v)} placeholder="+1xxxxxxxxxx" />
          <ConfigField label="接收号码" value={config.to || ""} onChange={(v) => set("to", v)} placeholder="+86xxxxxxxxxxx" />
        </>
      )}

      <button className={styles.primary} disabled={busy === "channel" || atLimit} onClick={add}>添加渠道</button>

      <div className={styles.list}>
        {!channels.length && <p className={styles.empty}>还没有通知渠道。</p>}
        {channels.map((c) => (
          <div key={c.id} className={styles.item}>
            <div>
              <span className={styles.tag}>{CHANNEL_LABELS[c.type]}</span>
              <small>添加于 {new Date(c.created_at).toLocaleDateString("zh-CN")}</small>
            </div>
            <div className={styles.row}>
              <button className={styles.ghost} onClick={async () => {
                try {
                  const r = await hubRequest<{ ok: boolean; detail: string }>(`/api/me/channels/${c.id}/test`, { method: "POST" });
                  if (r.ok) onNotice("测试通知已发送"); else onError(`测试失败：${r.detail}`);
                } catch (e) { onError(e instanceof Error ? e.message : "测试失败"); }
              }}>测试</button>
              <button className={`${styles.ghost} ${styles.danger}`} onClick={async () => {
                try { await hubRequest(`/api/me/channels/${c.id}`, { method: "DELETE" }); onChange("已删除渠道"); }
                catch (e) { onError(e instanceof Error ? e.message : "删除失败"); }
              }}>删除</button>
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}

function ConfigField({ label, value, onChange, placeholder, secret }: {
  label: string; value: string; onChange: (v: string) => void; placeholder?: string; secret?: boolean;
}) {
  const inputId = useId();
  return (
    <div className={styles.field}>
      <label htmlFor={inputId}>{label}</label>
      <input id={inputId} type={secret ? "password" : "text"} value={value} onChange={(e) => onChange(e.target.value)} placeholder={placeholder} />
    </div>
  );
}

// ---- AI 审核记录卡片 ----
type AiDecisionRow = Record<string, string>;
type AiDecisionData = { rows: AiDecisionRow[]; stats: { total: number; urgent: number; normal: number; skip: number } };

function monitorApiUrl(route: string) {
  if (typeof window === "undefined") return route;
  const host = window.location.hostname === "localhost" ? "127.0.0.1" : window.location.hostname;
  return `http://${host}:19527${route}`;
}

// ---- 游戏官号情报源管理（仅本机）：增删启停 B 站官号 UID，手动触发采集 ----
type GameNewsSourceRow = { mid: string; name: string; enabled: boolean };

function GameNewsSourcesCard({ onNotice, onError }: {
  onNotice: (message: string) => void;
  onError: (message: string) => void;
}) {
  const [sources, setSources] = useState<GameNewsSourceRow[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [newMid, setNewMid] = useState("");
  const [newName, setNewName] = useState("");
  const [busy, setBusy] = useState("");

  const load = useCallback(async () => {
    try {
      const res = await fetch(monitorApiUrl("/api/game-news/sources"));
      if (res.ok) setSources((await res.json()).sources || []);
    } catch { /* 监控服务离线时保持空列表 */ }
    setLoaded(true);
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => { void load(); }, 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  const save = async (next: GameNewsSourceRow[], notice: string) => {
    setBusy("save");
    try {
      const res = await fetch(monitorApiUrl("/api/game-news/sources"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sources: next }),
      });
      const result = await res.json();
      if (!res.ok) throw new Error(result.error || "保存失败");
      setSources(result.sources);
      onNotice(notice);
    } catch (e) {
      onError(e instanceof Error ? e.message : "无法连接监控服务（19527）");
    } finally { setBusy(""); }
  };

  return (
    <section className={`${styles.card} ${styles.adminPanel}`}>
      <span className={styles.eyebrow}>GAME WIRE</span>
      <h2>游戏情报源</h2>
      <p className={styles.hint}>盯哪些游戏官号的 B 站动态；命中关键词的公告会进主站“更新沿时间轴抵达”。每 30 分钟自动采集一次。</p>
      <div className={styles.row}>
        <div className={styles.field} style={{ flex: "1 1 140px" }}>
          <label htmlFor="hub-game-news-uid">官号 UID</label>
          <input id="hub-game-news-uid" value={newMid} onChange={(e) => setNewMid(e.target.value)} placeholder="纯数字" inputMode="numeric" />
        </div>
        <div className={styles.field} style={{ flex: "1 1 140px" }}>
          <label htmlFor="hub-game-news-name">游戏名</label>
          <input id="hub-game-news-name" value={newName} onChange={(e) => setNewName(e.target.value)} placeholder="例如：绝区零" />
        </div>
      </div>
      <div className={styles.row}>
        <button
          className={styles.primary}
          disabled={busy !== "" || !/^\d+$/.test(newMid.trim()) || !newName.trim()}
          onClick={async () => {
            await save([...sources, { mid: newMid.trim(), name: newName.trim(), enabled: true }], "情报源已添加，正在采集");
            setNewMid(""); setNewName("");
          }}
        >添加源</button>
        <button className={styles.ghost} disabled={busy !== ""} onClick={async () => {
          setBusy("refresh");
          try {
            const res = await fetch(monitorApiUrl("/api/game-news/refresh"), { method: "POST" });
            const result = await res.json();
            if (!res.ok) throw new Error(result.error || "刷新失败");
            onNotice(`情报已刷新：当前 ${result.items?.length ?? 0} 条`);
          } catch (e) {
            onError(e instanceof Error ? e.message : "无法连接监控服务（19527）");
          } finally { setBusy(""); }
        }}>{busy === "refresh" ? "采集中…" : "立即采集一轮"}</button>
      </div>
      <div className={styles.list}>
        {loaded && !sources.length && <p className={styles.empty}>还没有情报源。</p>}
        {!loaded && <p className={styles.empty}>加载中…</p>}
        {sources.map((source, index) => (
          <div key={source.mid} className={styles.item}>
            <div>
              <span className={styles.tag}>{source.enabled ? "采集中" : "已停用"}</span>
              <b>{source.name}</b>
              <div><small>UID {source.mid}</small></div>
            </div>
            <div className={styles.row}>
              <button className={styles.ghost} disabled={busy !== ""} onClick={() => {
                const next = sources.map((row, i) => (i === index ? { ...row, enabled: !row.enabled } : row));
                void save(next, source.enabled ? "已停用该源" : "已启用该源");
              }}>{source.enabled ? "停用" : "启用"}</button>
              <button className={`${styles.ghost} ${styles.danger}`} disabled={busy !== ""} onClick={() => {
                if (!window.confirm(`移除情报源“${source.name}”？`)) return;
                void save(sources.filter((_, i) => i !== index), "情报源已移除");
              }}>移除</button>
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}

// monitor-server (19527) is bound to loopback and never proxied, so the cards
// that call it only work when /hub is opened on the machine itself. Rendering
// them on the public site would just show "无法连接监控服务" on every button.
function isLocalHost() {
  if (typeof window === "undefined") return false;
  return ["127.0.0.1", "localhost", "::1", "[::1]"].includes(window.location.hostname);
}

// ---- 开播记录手动补录卡片 ----
type ActivitySession = {
  id: string;
  sourceId: string;
  sourceName: string;
  startedAt: string;
  endedAt: string | null;
  manual?: boolean;
};

const SOURCE_OPTIONS = [
  { value: "bili_live", label: "B站直播" },
  { value: "douyin_live", label: "抖音直播" },
  { value: "local_live", label: "本机直播" },
];

function formatSessionTime(value: string | null) {
  if (!value) return "进行中";
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return "-";
  return date.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

function ManualActivityCard({ onNotice, onError }: {
  onNotice: (message: string) => void;
  onError: (message: string) => void;
}) {
  const [sessions, setSessions] = useState<ActivitySession[]>([]);
  const [sourceId, setSourceId] = useState("bili_live");
  const [startAt, setStartAt] = useState("");
  const [endAt, setEndAt] = useState("");
  const [saving, setSaving] = useState(false);
  const [videoUrl, setVideoUrl] = useState("");
  const [parsing, setParsing] = useState(false);
  const [parseHint, setParseHint] = useState("");
  const [seasonPreview, setSeasonPreview] = useState<{
    seasonTitle: string;
    epCount: number;
    sessions: Array<{ startedAt: string; endedAt: string; title: string; parts: number }>;
    skipped: Array<{ title: string; reason: string }>;
  } | null>(null);
  const [importing, setImporting] = useState(false);

  const load = useCallback((signal?: AbortSignal) =>
    fetch(monitorApiUrl("/api/activity/sessions?limit=15"), { signal })
      .then(async res => {
        if (!res.ok) return;
        const data = await res.json();
        if (!signal?.aborted) setSessions(data.sessions || []);
      }).catch(() => {}), []);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  // 把 ISO 时间转成 datetime-local 控件要的本地时间字符串
  const toLocalInput = (iso: string) => {
    const d = new Date(iso);
    if (!Number.isFinite(d.getTime())) return "";
    const pad = (n: number) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  };

  const parseVideo = async () => {
    if (!videoUrl.trim()) { onError("先粘贴 B站录播/回放视频链接"); return; }
    setParsing(true);
    setParseHint("");
    try {
      const res = await fetch(monitorApiUrl("/api/bili-video?q=" + encodeURIComponent(videoUrl.trim())));
      const result = await res.json();
      if (result.ok) {
        setSourceId("bili_live");
        setStartAt(toLocalInput(result.startedAt));
        setEndAt(toLocalInput(result.endedAt));
        const hours = (result.durationSec / 3600).toFixed(1);
        setParseHint(
          `已解析「${result.title}」：时长 ${hours} 小时（${result.parts}P），开播时间${result.startFromTitle ? "来自标题" : "取自发布时间（标题里没解析到，请核对）"}，确认无误后点补录`,
        );
      } else {
        onError(result.error || "解析失败");
      }
    } catch {
      onError("无法连接监控服务（19527）");
    } finally {
      setParsing(false);
    }
  };

  const parseSeason = async () => {
    if (!videoUrl.trim()) { onError("先粘贴合集里任一个视频的链接"); return; }
    setParsing(true);
    setParseHint("");
    setSeasonPreview(null);
    try {
      const res = await fetch(monitorApiUrl("/api/bili-season?q=" + encodeURIComponent(videoUrl.trim())));
      const result = await res.json();
      if (result.ok) {
        setSeasonPreview(result);
      } else {
        onError(result.error || "合集解析失败");
      }
    } catch {
      onError("无法连接监控服务（19527）");
    } finally {
      setParsing(false);
    }
  };

  const importSeason = async () => {
    if (!seasonPreview?.sessions.length) return;
    setImporting(true);
    try {
      const res = await fetch(monitorApiUrl("/api/activity/manual-batch"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sourceId: "bili_live", sessions: seasonPreview.sessions }),
      });
      const result = await res.json();
      if (result.ok) {
        onNotice(`合集导入完成：新增 ${result.added} 场，跳过 ${result.skipped} 场（重复/重叠）`);
        setSeasonPreview(null);
        await load();
      } else {
        onError("导入失败");
      }
    } catch {
      onError("无法连接监控服务（19527）");
    } finally {
      setImporting(false);
    }
  };

  const submit = async () => {
    if (!startAt || !endAt) { onError("请选择开始和结束时间"); return; }
    setSaving(true);
    try {
      const res = await fetch(monitorApiUrl("/api/activity/manual"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sourceId, startedAt: new Date(startAt).toISOString(), endedAt: new Date(endAt).toISOString() }),
      });
      const result = await res.json();
      if (result.ok) {
        onNotice("开播记录已补录");
        setStartAt(""); setEndAt("");
        await load();
      } else {
        onError(result.error || "补录失败");
      }
    } catch {
      onError("无法连接监控服务（19527）");
    } finally {
      setSaving(false);
    }
  };

  const remove = async (id: string) => {
    try {
      const res = await fetch(monitorApiUrl("/api/activity/delete"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id }),
      });
      const result = await res.json();
      if (result.ok) { onNotice("记录已删除"); await load(); }
      else onError(result.error || "删除失败");
    } catch {
      onError("无法连接监控服务（19527）");
    }
  };

  return (
    <section className={`${styles.card} ${styles.auditCard}`}>
      <h2>开播数据补录</h2>
      <p className={styles.hint}>
        监控挂掉漏记的场次在这里手动补上，也可粘贴 B站录播链接或合集自动解析，都会计入活动历史与年度回响。
      </p>
      <div className={styles.videoParseRow}>
        <input
          type="text"
          value={videoUrl}
          onChange={(e) => setVideoUrl(e.target.value)}
          placeholder="粘贴 B站录播/回放视频链接或 BV 号，自动算开播下播时间"
        />
        <button type="button" disabled={parsing} onClick={parseVideo}>{parsing ? "解析中…" : "解析链接"}</button>
        <button type="button" disabled={parsing} onClick={parseSeason}>{parsing ? "解析中…" : "解析整个合集"}</button>
      </div>
      {parseHint && <p className={styles.parseHint}>{parseHint}</p>}
      {seasonPreview && (
        <div className={styles.parseHint}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
            <span>
              合集「{seasonPreview.seasonTitle}」：{seasonPreview.epCount} 个视频 → 合并为 {seasonPreview.sessions.length} 场直播
              {seasonPreview.skipped.length > 0 && `，${seasonPreview.skipped.length} 个无法解析已跳过`}
            </span>
            <button
              type="button"
              disabled={importing || !seasonPreview.sessions.length}
              onClick={importSeason}
              style={{ flexShrink: 0, height: 28, padding: "0 14px", border: "none", borderRadius: 6, background: "#0071e3", color: "#fff", fontSize: 12, cursor: "pointer" }}
            >
              {importing ? "导入中…" : "全部导入"}
            </button>
          </div>
          <div style={{ maxHeight: 180, overflowY: "auto", marginTop: 8, display: "grid", gap: 3 }}>
            {seasonPreview.sessions.map((s, i) => (
              <div key={i} style={{ fontSize: 11, color: "#4a5568" }}>
                {formatSessionTime(s.startedAt)} → {formatSessionTime(s.endedAt)}
                {s.parts > 1 ? `（${s.parts} 段合并）` : ""} · {s.title.slice(0, 40)}
              </div>
            ))}
          </div>
        </div>
      )}
      <div className={styles.manualForm}>
        <label>
          平台
          <select value={sourceId} onChange={(e) => setSourceId(e.target.value)}>
            {SOURCE_OPTIONS.map((opt) => <option key={opt.value} value={opt.value}>{opt.label}</option>)}
          </select>
        </label>
        <label>
          开始时间
          <input type="datetime-local" value={startAt} onChange={(e) => setStartAt(e.target.value)} />
        </label>
        <label>
          结束时间
          <input type="datetime-local" value={endAt} onChange={(e) => setEndAt(e.target.value)} />
        </label>
        <button type="button" disabled={saving} onClick={submit}>{saving ? "提交中…" : "补录"}</button>
      </div>
      {sessions.length > 0 && (
        <div className={styles.auditList} style={{ marginTop: 14, maxWidth: 660 }}>
          {sessions.map((s) => (
            <div key={s.id} className={styles.auditRow} style={{ gridTemplateColumns: "110px auto auto 1fr" }}>
              <span className={styles.auditUp}>{s.sourceName}{s.manual ? " · 补" : ""}</span>
              <span className={styles.auditTime}>{formatSessionTime(s.startedAt)}</span>
              <span className={styles.auditTime}>→ {formatSessionTime(s.endedAt)}</span>
              <button type="button" className={styles.manualDelete} style={{ justifySelf: "end" }} onClick={() => remove(s.id)}>删除</button>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

function AiAuditCard() {
  const [data, setData] = useState<AiDecisionData | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    (async () => {
      try {
        const res = await fetch(monitorApiUrl("/api/ai-decisions?limit=100"));
        if (res.ok) setData(await res.json());
      } catch { /* ignore */ }
      setLoading(false);
    })();
  }, []);

  const stats = data?.stats;
  const rows = data?.rows || [];

  const badgeClass = (action: string) => {
    const a = action.toLowerCase();
    if (a === "urgent") return styles.badgeUrgent;
    if (a === "skip") return styles.badgeSkip;
    return styles.badgeNormal;
  };

  return (
    <section className={`${styles.card} ${styles.auditCard}`}>
      <h2>AI 审核记录</h2>
      <p style={{ margin: "4px 0 0", fontSize: 12, color: "#7b8089" }}>
        动态监控 AI 判定历史（urgent = 立即推送，normal = 正常推送，skip = 不推送）
      </p>
      {loading && <p className={styles.auditEmpty}>加载中…</p>}
      {!loading && stats && (
        <div className={styles.auditStats}>
          <span>全部 {stats.total}</span>
          <span className={styles.statUrgent}>urgent {stats.urgent}</span>
          <span className={styles.statNormal}>normal {stats.normal}</span>
          <span className={styles.statSkip}>skip {stats.skip}</span>
        </div>
      )}
      {!loading && rows.length === 0 && <p className={styles.auditEmpty}>暂无 AI 审核记录</p>}
      {!loading && rows.length > 0 && (
        <div className={styles.auditList}>
          {rows.map((row, i) => (
            <div key={i} className={styles.auditRow}>
              <span className={styles.auditTime}>{row["时间"] || "-"}</span>
              <span className={styles.auditUp} title={row["UP名"]}>{row["UP名"] || "-"}</span>
              <span className={`${styles.auditBadge} ${badgeClass(row["AI判定"] || "")}`}>
                {row["AI判定"] || "-"}
              </span>
              <span className={styles.auditSummary} title={row["摘要"] || row["正文预览"] || ""}>
                {row["摘要"] || row["正文预览"] || "—"}
              </span>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
