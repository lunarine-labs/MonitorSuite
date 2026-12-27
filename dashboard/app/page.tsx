"use client";
import { apiUrl, requestJson } from "./monitor-api";
import { subscribeMonitorEvents, enqueueNotice, matchesAck, reconcileSignals, storageEstimate, type NotificationAck, type SignalIdentity } from "./monitor-events";
import { signalNotice, useSignalSync } from "./signal-sync";

import { historyDays, liveSessionIdentity, useLiveHistory } from "./live-history";
import {
  FormEvent,
  PointerEvent as ReactPointerEvent,
  ReactNode,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  lazy,
  Suspense,
} from "react";
import Image from "next/image";
import { EmoteText } from "./emote-text";
import { monitorImageUrl } from "./monitor-image-url";
import { RobinPet, RobinPetToggle, type RobinMovieEgg } from "./robin-pet";
import { buildAnnualThankYou } from "./annual-thank-you";
import { WelcomeGate } from "./welcome-gate";
import { DEFAULT_NOTIFICATION_SOUND, RoomSoundStatus, RoomSoundSettings, roomSoundKey, readRoomSound, useRoomNoticeAudio } from "./room-sound";
const AnnualRewind = lazy(() => import("./annual-rewind").then(m => ({ default: m.AnnualRewind })));
const AnnualCrt = lazy(() => import("./annual-crt").then(m => ({ default: m.AnnualCrt })));
const AnnualRpg = lazy(() => import("./annual-rpg").then(m => ({ default: m.AnnualRpg })));
const AnnualFilm = lazy(() => import("./annual-film").then(m => ({ default: m.AnnualFilm })));
import { hubBase, hubRequest } from "./hub/api";

type Status = "OK" | "WARN" | "FAIL";

type ServiceState = {
  id: string;
  name: string;
  status: Status;
  running: boolean;
  pids: string;
  heartbeat_age: number;
  stale_sec: number;
  detail: string;
  repairable: boolean;
  truth_status: string;
  truth_verified_at: string | null;
  truth_verification_ms: number | null;
  source_latency_ms: number;
  metrics: Record<string, unknown>;
};

type ControlMode = "active" | "pausing" | "paused" | "resuming" | "mixed";

type MonitorControlState = {
  mode: ControlMode;
  commandId: string;
  taskStates: Record<string, string>;
  lastResult: boolean | null;
  message: string;
  updatedAt: string;
};

type MonitorState = {
  timestamp: string;
  check_duration_ms: number;
  ok: number;
  warn: number;
  fail: number;
  total: number;
  services: ServiceState[];
  control?: MonitorControlState;
  checker_error?: string;
  refresh?: { fastMs: number; truthMs: number };
};

type Target = {
  key: string;
  title: string;
  subtitle: string;
  data: Record<string, unknown>;
};

type ConfigService = {
  id: string;
  name: string;
  source: string;
  revision: string;
  requiresRestart: boolean;
  recordAll?: boolean;
  targets: Target[];
};

type Backup = {
  id: string;
  createdAt: string;
  serviceId: string;
  operation: string;
  revision: string;
};

type Diagnostics = {
  checkedAt: string;
  paths: Array<{
    serviceId: string;
    paths: Array<{ key: string; path: string; exists: boolean }>;
  }>;
  tasks: Array<{
    serviceId: string;
    tasks: Array<{ role: string; taskName: string; exists: boolean }>;
  }>;
};

type Preview = {
  token: string;
  summary: string;
  serviceId: string;
  requiresRestart?: boolean;
  beforeRevision?: string;
  afterRevision?: string;
  action?: string;
  applyEndpoint: string;
};

type TimelineEventType = "dynamic" | "live_start" | "live_end" | "warning" | "recovery";

type TimelineEvent = {
  id: string;
  relayEventId?: string;
  receivedAt?: string;
  type: TimelineEventType;
  sourceId: string;
  sourceName: string;
  title: string;
  detail: string;
  timestamp: string;
  url?: string;
  // B站表情占位符→官方图标 URL（采集端从 rich_text_nodes 提取），老数据没有此字段
  emotes?: Record<string, string>;
  deliveryTrace?: {
    publishedAt: string | null;
    detectedAt: string | null;
    queuedAt: string | null;
    deliveredAt: string | null;
    detectionSeconds: number | null;
    queueSeconds: number | null;
    deliverySeconds: number | null;
    totalSeconds: number | null;
    status: string;
    attempts: number;
  };
};



type Notice = SignalIdentity & {
  soundKey?: string;
  tone: "ok" | "live" | "error";
  text: string;
  kind?: "signal" | "important-date";
  decoration?: "gift" | "letter" | "ticket";
  action?: () => void;
};

type ImportantDateRulePreview = {
  id: string;
  label: string;
  month: number;
  day: number;
  leadDays: number;
  repeat: "yearly" | "once";
  enabled: boolean;
};

type ImportantDateDue = {
  id: string;
  message: string;
  decoration: "gift" | "letter" | "ticket";
};

type AnnualReportIndex = {
  currentYear: number;
  pendingYear: number | null;
  reports: Array<{
    year: number;
    status: "draft" | "final";
    generatedAt: string;
    coverageStart: string | null;
    pendingNotification: boolean;
  }>;
};

type AnnualReport = {
  year: number;
  status: "draft" | "final";
  generatedAt: string;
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

type GameNewsCategory = "update" | "maintenance" | "event";
type GameNewsPanelStatus = "ready" | "loading" | "empty" | "error" | "upstream-error" | "partial" | "disabled";

type GameNewsItem = {
  id: string;
  sourceId: string;
  sourceName: string;
  category: GameNewsCategory;
  title: string;
  excerpt: string;
  content: string[];
  publishedAt: string;
  coverTone: "azure" | "violet" | "sunset" | "mint" | "rose" | "graphite";
  versionMark: string;
  media: Array<{ type: "image"; url: string; alt: string }>;
  links?: string[];
  url?: string;
  demo: boolean;
};

const GAME_NEWS_LABELS: Record<GameNewsCategory, string> = {
  update: "版本更新",
  maintenance: "维护公告",
  event: "活动情报",
};

const SERVICE_META: Record<string, { short: string; eyebrow: string }> = {
  bili_dynamic: { short: "动", eyebrow: "BILIBILI DYNAMIC" },
  bili_live: { short: "播", eyebrow: "BILIBILI LIVE" },
  douyin_live: { short: "录", eyebrow: "DOUYIN RECORDER" },
  twitch_live: { short: "T", eyebrow: "TWITCH LIVE" },
};

function formatAge(seconds: number | null | undefined) {
  if (seconds == null || seconds < 0 || !Number.isFinite(seconds)) return "无数据";
  if (seconds < 60) return Math.floor(seconds) + " 秒";
  if (seconds < 3600) {
    return Math.floor(seconds / 60) + " 分 " + Math.floor(seconds % 60) + " 秒";
  }
  if (seconds < 86400) return (seconds / 3600).toFixed(1) + " 小时";
  return (seconds / 86400).toFixed(1) + " 天";
}

function formatClock(value?: string | null) {
  if (!value) return "等待首次复核";
  return new Date(value).toLocaleString("zh-CN", {
    hour12: false,
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function metricLabel(service: ServiceState) {
  if (service.id === "douyin_live") {
    // VR/全景等无法录制的直播不计入 recording，但人在播——必须让用户看到。
    const unrecordable = Number(service.metrics.live_unrecordable || 0);
    return "监控 " + String(service.metrics.targets ?? 0) +
      " · 录制 " + String(service.metrics.recording ?? 0) +
      " · 剩余 " + String(service.metrics.disk_free_gb ?? "-") + " GB" +
      (unrecordable > 0 ? " · ⚠ 在播未录 " + unrecordable : "");
  }
  if (service.id === "bili_live") {
    return "房间 " + String(service.metrics.targets ?? 0) +
      " · " + String(service.metrics.source_status ?? "UNKNOWN") + storageEstimate(service.metrics.recording_disk);
  }
  if (service.id === "twitch_live") {
    return "频道 " + String(service.metrics.targets ?? 0) +
      " · 在播 " + String(service.metrics.active ?? 0) +
      " · 录制 " + String(service.metrics.recording ?? 0);
  }
  return "目标 " + String(service.metrics.targets ?? 0) +
    " · 本轮成功 " + String(service.metrics.successes ?? 0);
}

// 统一用上海时区切日：toISOString 的 UTC 口径会把凌晨 0-8 点的场次
// 记到前一天（播到凌晨的场次天天踩）。年报组件已用同一口径，此处对齐。
// en-CA 的日期格式恰好是 YYYY-MM-DD。
const SHANGHAI_DAY = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
});
function shanghaiDay(value: string | Date) {
  const date = value instanceof Date ? value : new Date(value);
  return Number.isFinite(date.getTime()) ? SHANGHAI_DAY.format(date) : "";
}

// 时段分布同样用上海时区取小时，和切日口径一致。h23：0-23，无 24:00。
const SHANGHAI_HOUR = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Shanghai", hour: "2-digit", hourCycle: "h23",
});
function shanghaiHour(value: string | Date) {
  const date = value instanceof Date ? value : new Date(value);
  return Number.isFinite(date.getTime()) ? Number(SHANGHAI_HOUR.format(date)) : -1;
}

function formatEventTime(value: string) {
  const elapsed = Math.max(0, Date.now() - new Date(value).getTime());
  if (elapsed < 60_000) return "刚刚";
  if (elapsed < 3_600_000) return Math.floor(elapsed / 60_000) + " 分钟前";
  if (elapsed < 86_400_000) return Math.floor(elapsed / 3_600_000) + " 小时前";
  return new Date(value).toLocaleString("zh-CN", {
    hour12: false,
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}
function statusText(status: Status) {
  return status === "OK" ? "稳定在线" : status === "WARN" ? "待留意" : "需介入";
}

function emptyState(): MonitorState {
  return {
    timestamp: "",
    check_duration_ms: 0,
    ok: 0,
    warn: 0,
    fail: 0,
    total: 3,
    services: [],
    control: {
      mode: "mixed",
      commandId: "",
      taskStates: {},
      lastResult: null,
      message: "本机控制代理正在同步",
      updatedAt: "",
    },
  };
}

type RecordingSnapshot = {
  enabled: boolean | null;
  rooms: Array<{ name: string; live: boolean; recording: boolean | null; unavailable: boolean }>;
  sessions: Array<{ id: string; name: string; title: string; status: string; packageStatus: string;
    outputMissing?: boolean; error: string; startedAt: string; endedAt: string | null; bytes: number; files: string[]; lastWrite: number | null }>;
};

function RecordingDetails({ serviceId }: { serviceId: string }) {
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<RecordingSnapshot | null>(null);
  const [error, setError] = useState("");
  const [sampledAt, setSampledAt] = useState(0);
  const [growing, setGrowing] = useState<Record<string, boolean>>({});
  const previous = useRef<Record<string, number>>({});
  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;
    const refresh = async () => {
      try {
        const next = await requestJson<RecordingSnapshot>("/api/recordings?service=" + serviceId);
        if (cancelled) return;
        setGrowing(Object.fromEntries(next.sessions.map(row => [row.id,
          previous.current[row.id] !== undefined && row.bytes > previous.current[row.id]])));
        previous.current = Object.fromEntries(next.sessions.map(row => [row.id, row.bytes]));
        setData(next);
        setSampledAt(Date.now());
        setError("");
      } catch (error) {
        if (!cancelled) setError((error as Error).message);
      } finally {
        if (!cancelled) timer = setTimeout(refresh, 5000);
      }
    };
    void refresh();
    return () => { cancelled = true; clearTimeout(timer); previous.current = {}; };
  }, [open, serviceId]);
  const labels: Record<string, string> = { recording: "录制中", processing: "正在收尾",
    partial: "部分录像（缺段）", pending: "等待收尾", interrupted: "中断待处理", failed: "需要处理", completed: "已结束" };
  return <details className="recording-details" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>录制详情<span>{open ? "收起" : "展开"}</span></summary>
    {error && <p className="service-detail" role="status">{error} · 展开期间自动重试</p>}
    {!data && !error && <p className="service-detail">正在读取录制状态…</p>}
    {data && <>
      {data.enabled !== null && <p className="service-detail">{data.enabled ? "自动录制已开启" : "自动录制已关闭，仍会检测开播并通知"}</p>}
      {data.rooms.filter(room => room.live).map((room, index) => <p className="service-detail" key={index}>
        {room.name || "直播间"} · {room.recording ? "正在录制" : room.unavailable ? "开播中，暂时无法获取媒体" : data.enabled === false ? "开播中，录制已关闭" : "开播中，录制状态待核对"}
      </p>)}
      {!data.rooms.some(room => room.live) && <p className="service-detail quiet">当前没有正在直播的房间。</p>}
      {!data.sessions.length && <p className="service-detail quiet">暂无录制会话。</p>}
      {data.sessions.map(row => <article className="recording-session" key={row.id}>
        <div><strong>{row.name}</strong><span>{row.outputMissing ? "成品原位置未找到" : row.packageStatus === "completed" ? "已完成打包" : labels[row.packageStatus || row.status] || "状态待核对"}</span></div>
        <p>{row.title || "未提供直播标题"}</p>
        <small>起录于 {formatClock(row.startedAt)} · {(row.bytes / 1024 / 1024).toFixed(1)} MB</small>
        {row.status === "recording" && <small>{growing[row.id] ? "文件持续增长" : "等待下一次文件增长确认"} · 已经过 {formatAge((sampledAt - Date.parse(row.startedAt)) / 1000)}</small>}
        {row.error && <p className="recording-error">{row.error}</p>}
        {row.files.length ? <details><summary>{row.outputMissing ? "查看仍在原位置的源文件" : "查看文件位置"}（{row.files.length}）</summary>{row.files.map(file => <p className="recording-path" key={file}>{file}</p>)}</details>
          : <small>原位置未找到文件，可能已移动或尚未写入。</small>}
      </article>)}
    </>}
  </details>;
}

export default function Home() {
  const [state, setState] = useState<MonitorState>(emptyState);
  const [timelineEvents, setTimelineEvents] = useState<TimelineEvent[]>([]);
  const [configs, setConfigs] = useState<Record<string, ConfigService>>({});
  const [backups, setBackups] = useState<Backup[]>([]);
  const [diagnostics, setDiagnostics] = useState<Diagnostics | null>(null);
  const [connected, setConnected] = useState(false);
  const [busy, setBusy] = useState("");
  const [recordAllHolding, setRecordAllHolding] = useState(false);
  const [recordAllOverride, setRecordAllOverride] = useState<boolean | null>(null);
  const recordAllHoldTimerRef = useRef<number | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [pendingRestarts, setPendingRestarts] = useState<Record<string, boolean>>({});
  const [notices, setNotices] = useState<Notice[]>([]);
  const [musicPlaying, setMusicPlaying] = useState(false);
  const [musicError, setMusicError] = useState(false);
  const [disclaimerOpen, setDisclaimerOpen] = useState(false);
  const [vipLetterOpen, setVipLetterOpen] = useState(false);
  const [vipLetterScrolled, setVipLetterScrolled] = useState(false);
  const [gameNewsOpen, setGameNewsOpen] = useState(false);
  // 游戏官号情报：monitor-server 低频采集，前端挂载拉一次 + 10 分钟跟随刷新；
  // 刷新失败时保留旧数据，只有从未成功过才显示失联态。
  const [gameNewsFeed, setGameNewsFeed] = useState<{ status: GameNewsPanelStatus; items: GameNewsItem[] }>({ status: "loading", items: [] });
  const loadGameNews = useCallback(async (refresh = false) => {
    try {
      const data = await requestJson<{ items: GameNewsItem[]; refreshStatus?: string }>(
        refresh ? "/api/game-news/refresh" : "/api/game-news",
        refresh ? { method: "POST" } : undefined,
      );
      const items = Array.isArray(data.items) ? data.items : [];
      const status = data.refreshStatus;
      setGameNewsFeed({
        status: status === "upstream-error" || status === "partial" || status === "disabled"
          ? status : items.length ? "ready" : status === "idle" ? "loading" : "empty",
        items,
      });
    } catch {
      setGameNewsFeed((current) => ({ ...current, status: "error" }));
    }
  }, []);
  useEffect(() => {
    const timer = window.setTimeout(() => { void loadGameNews(); }, 0);
    const interval = window.setInterval(() => { void loadGameNews(); }, 10 * 60 * 1000);
    return () => { window.clearTimeout(timer); window.clearInterval(interval); };
  }, [loadGameNews]);
  const [annualIndex, setAnnualIndex] = useState<AnnualReportIndex | null>(null);
  const [annualReportYear, setAnnualReportYear] = useState<number | null>(null);
  const [petVisible, setPetVisible] = useState(true);
  const [movieEgg, setMovieEgg] = useState<RobinMovieEgg | null>(null);
  const loadMovieEgg = useCallback(async () => {
    try {
      const data = await requestJson<{ ticket: RobinMovieEgg | null }>("/api/movie-easter-egg");
      setMovieEgg(data.ticket || null);
    } catch {
      // 彩蛋失联不影响监控主页；保留当前票根，等下一轮自动重试。
    }
  }, []);
  useEffect(() => {
    const kickoff = window.setTimeout(() => { void loadMovieEgg(); }, 0);
    const interval = window.setInterval(() => { void loadMovieEgg(); }, 30 * 60 * 1000);
    return () => {
      window.clearTimeout(kickoff);
      window.clearInterval(interval);
    };
  }, [loadMovieEgg]);
  // 双击 logo 切版：先让 logo 翻个面，动画收尾再跳转；reduced-motion 直接跳
  const [brandLeaving, setBrandLeaving] = useState(false);
  const switchVersion = useCallback(() => {
    if (brandLeaving) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      window.location.assign("/v2");
      return;
    }
    setBrandLeaving(true);
    window.setTimeout(() => window.location.assign("/v2"), 1560);
  }, [brandLeaving]);
  const [featureAccess, setFeatureAccess] = useState({ musicEnabled: false, petEnabled: false, assetBase: "" });
  const [theme, setTheme] = useState<"dark" | "light" | "pink">("dark");
  const [themeMenuOpen, setThemeMenuOpen] = useState(false);
  const themeMenuRef = useRef<HTMLDivElement>(null);
  const musicRef = useRef<HTMLAudioElement>(null);
  const notificationAudioRef = useRef<HTMLAudioElement>(null);
  const notificationAudioUnlockedRef = useRef(false);
  const [notificationSoundReady, setNotificationSoundReady] = useState(false);
  const noticeQueueRef = useRef<Notice[]>([]);
  const presentedDateRemindersRef = useRef(new Set<string>());
  const prevFeatureRef = useRef<{ musicEnabled: boolean; petEnabled: boolean } | null>(null);
  const [dynamicForm, setDynamicForm] = useState({
    mid: "",
    name: "",
    level: "L1",
    keywords: "",
    exclude: "",
  });
  const [liveForm, setLiveForm] = useState({ roomId: "", noAutoOpen: false, record: false });
  const [douyinUrl, setDouyinUrl] = useState("");
  const [twitchForm, setTwitchForm] = useState({ login: "", displayName: "", record: true, note: "" });

  const loadState = useCallback(async (signal?: AbortSignal) => {
    const next = await requestJson<MonitorState>("/api/state", { signal });
    if (!signal?.aborted) setState(next);
    return next;
  }, []);

  const loadTimeline = useCallback(async () => {
    const next = await requestJson<{ events: TimelineEvent[] }>("/api/timeline");
    setTimelineEvents(next.events);
    return next.events;
  }, []);
  const loadConfig = useCallback(async () => {
    const next = await requestJson<{ services: Record<string, ConfigService> }>("/api/config");
    setConfigs(next.services);
  }, []);

  const loadBackups = useCallback(async () => {
    const next = await requestJson<{ backups: Backup[] }>("/api/backups");
    setBackups(next.backups);
  }, []);

  const loadDiagnostics = useCallback(async (refresh = false) => {
    const next = await requestJson<Diagnostics>(
      refresh ? "/api/diagnostics/refresh" : "/api/diagnostics",
      refresh ? { method: "POST", body: "{}" } : undefined,
    );
    setDiagnostics(next);
  }, []);

  const loadAnnualReports = useCallback(async () => {
    const next = await requestJson<AnnualReportIndex>("/api/annual-reports");
    setAnnualIndex(next);
    return next;
  }, []);

  const setPlaybackReady = useCallback((ready: boolean) => {
    notificationAudioUnlockedRef.current = ready;
    setNotificationSoundReady(ready);
  }, []);
  const syncNoticeSound = useRoomNoticeAudio(notificationAudioRef, noticeQueueRef, .24, setPlaybackReady);

  const showNotice = useCallback((
    tone: "ok" | "live" | "error",
    text: string,
    action?: () => void,
    meta?: Pick<Notice, "kind" | "decoration" | "soundKey">,
  ) => {
    noticeQueueRef.current = enqueueNotice<Notice>(noticeQueueRef.current, { tone, text, action, ...meta });
    setNotices(noticeQueueRef.current);
    void syncNoticeSound();
  }, [syncNoticeSound]);

  useEffect(() => {
    let cancelled = false;
    const loadImportantDates = async () => {
      try {
        const payload = await requestJson<{ due: ImportantDateDue[] }>("/api/important-dates");
        if (cancelled) return;
        for (const reminder of payload.due || []) {
          if (presentedDateRemindersRef.current.has(reminder.id)) continue;
          presentedDateRemindersRef.current.add(reminder.id);
          showNotice("ok", reminder.message, () => {
            void requestJson("/api/important-dates/acknowledge", {
              method: "POST",
              body: JSON.stringify({ id: reminder.id }),
            }).catch(() => {
              presentedDateRemindersRef.current.delete(reminder.id);
            });
          }, { kind: "important-date", decoration: reminder.decoration });
        }
      } catch {
        // A reminder helper must never disturb the monitor dashboard.
      }
    };
    const kickoff = window.setTimeout(() => { void loadImportantDates(); }, 900);
    const interval = window.setInterval(() => { void loadImportantDates(); }, 10 * 60 * 1000);
    const refreshAfterEdit = () => { void loadImportantDates(); };
    window.addEventListener("important-dates-updated", refreshAfterEdit);
    return () => {
      cancelled = true;
      window.clearTimeout(kickoff);
      window.clearInterval(interval);
      window.removeEventListener("important-dates-updated", refreshAfterEdit);
    };
  }, [showNotice]);

  useEffect(() => {
    const audio = notificationAudioRef.current;
    if (!audio) return;
    // Dedicated local launchers may explicitly allow autoplay. Probe once at
    // zero volume: success hides Robin's unlock reminder; ordinary browsers
    // reject it and keep the click-to-unlock fallback visible.
    audio.volume = 0;
    void audio.play().then(() => {
      notificationAudioUnlockedRef.current = true;
      setNotificationSoundReady(true);
      audio.pause();
      audio.currentTime = 0;
      audio.volume = 0.24;
    }).catch(() => {
      notificationAudioUnlockedRef.current = false;
      audio.volume = 0.24;
    });
  }, []);

  const unlockNotificationSound = useCallback(() => {
    if (notificationAudioUnlockedRef.current) {
      setNotificationSoundReady(true);
      void syncNoticeSound();
      return;
    }
    const audio = notificationAudioRef.current;
    if (!audio) return;
    const hasWaitingNotice = noticeQueueRef.current.some((item) => !item.soundKey || readRoomSound(item.soundKey).enabled);
    audio.currentTime = 0;
    audio.volume = hasWaitingNotice ? 0.24 : 0;
    // Robin calls this synchronously from pointerdown, satisfying the browser's
    // user-gesture requirement for media playback.
    void audio.play().then(() => {
      notificationAudioUnlockedRef.current = true;
      setNotificationSoundReady(true);
      if (!hasWaitingNotice) {
        audio.pause();
        audio.currentTime = 0;
        audio.volume = 0.24;
      }
      if (hasWaitingNotice) void syncNoticeSound();
    }).catch(() => {
      notificationAudioUnlockedRef.current = false;
      setNotificationSoundReady(false);
    });
  }, [syncNoticeSound]);

  const dismissNotice = useCallback(() => {
    noticeQueueRef.current = noticeQueueRef.current.slice(1);
    setNotices(noticeQueueRef.current);
    void syncNoticeSound();
    if (noticeQueueRef.current.length > 0) return;
    const audio = notificationAudioRef.current;
    if (!audio) return;
    audio.pause();
    audio.currentTime = 0;
  }, [syncNoticeSound]);

  const clearSignalNotices = useCallback((ack: NotificationAck) => {
    const next = noticeQueueRef.current.filter(item => !matchesAck(item, ack));
    if (next.length === noticeQueueRef.current.length) return;
    noticeQueueRef.current = next;
    setNotices(next);
    void syncNoticeSound();
  }, [syncNoticeSound]);

  const { acknowledge, suppressed, failed: ackFailed } = useSignalSync(clearSignalNotices);
  const receiveSignals = useCallback((rows: TimelineEvent[], snapshot = false) => {
    const queue = reconcileSignals<Notice, TimelineEvent>(noticeQueueRef.current, rows,
      snapshot, signalNotice, suppressed);
    noticeQueueRef.current = queue;
    setNotices(queue);
    void syncNoticeSound();
  }, [suppressed, syncNoticeSound]);

  const handleNoticeClick = useCallback(() => {
    const notice = notices[0];
    const action = notice?.action;
    if (notice?.kind === "signal") {
      acknowledge();
    } else {
      dismissNotice();
    }
    action?.();
  }, [acknowledge, dismissNotice, notices]);

  const acknowledgeAnnualReport = useCallback(async (year: number) => {
    await requestJson(`/api/annual-reports/${year}/acknowledge`, { method: "POST", body: "{}" });
    setAnnualIndex((current) => current ? {
      ...current,
      pendingYear: current.pendingYear === year ? null : current.pendingYear,
      reports: current.reports.map((report) => report.year === year ? { ...report, pendingNotification: false } : report),
    } : current);
  }, []);

  const closeAnnualReport = useCallback(() => setAnnualReportYear(null), []);

  const toggleMusic = useCallback(async () => {
    const audio = musicRef.current;
    if (!audio) return;
    if (!audio.paused) {
      audio.pause();
      setMusicPlaying(false);
      return;
    }
    try {
      audio.volume = 0.14;
      await audio.play();
      setMusicPlaying(true);
      setMusicError(false);
    } catch {
      setMusicPlaying(false);
      setMusicError(true);
    }
  }, []);
  useEffect(() => {
    // The initial HTTP snapshot prevents an empty first paint. SSE then carries
    // low-latency state changes, with a slower HTTP poll as its fallback.
    let cancelled = false;
    const initialLoad = window.setTimeout(() => {
      Promise.all([loadState(), loadTimeline(), loadConfig(), loadBackups(), loadDiagnostics()])
        .then(() => {
          if (cancelled) return;
          setConnected(true);
          void loadAnnualReports().then((annual) => {
            if (cancelled || !annual.pendingYear) return;
            const year = annual.pendingYear;
            showNotice("ok", `${year} 年度回响已生成`, () => {
              setAnnualReportYear(year);
              void acknowledgeAnnualReport(year).catch(() => {});
            });
          }).catch(() => {});
        })
        .catch((error) => {
          if (!cancelled) showNotice("error", error.message);
        });
    }, 0);

    const disconnect = subscribeMonitorEvents<MonitorState, MonitorControlState, TimelineEvent>(apiUrl("/api/events"), {
      loadState,
      state: setState,
      control: (control) => setState((current) => ({ ...current, control })),
      timeline: (next) => {
        setTimelineEvents((current) => [next, ...current.filter((item) => item.id !== next.id)]);
        receiveSignals([next]);
      },
      snapshot: rows => receiveSignals(rows, true),
      timelineUpdate: (next) =>
        setTimelineEvents((current) => current.map((item) => item.id === next.id ? next : item)),
      acknowledge: clearSignalNotices,
      connected: setConnected,
    });

    return () => {
      cancelled = true;
      window.clearTimeout(initialLoad);
      disconnect();
    };
  }, [acknowledgeAnnualReport, clearSignalNotices, receiveSignals, loadAnnualReports, loadBackups, loadConfig, loadDiagnostics, loadState, loadTimeline, showNotice]);

  useEffect(() => {
    const migrationKey = "monitorsuite.live-activity.server-imported.v2";
    if (window.localStorage.getItem(migrationKey)) return;
    const saved = window.localStorage.getItem("monitorsuite.live-activity.v1");
    if (!saved) {
      window.localStorage.setItem(migrationKey, "empty");
      return;
    }
    try {
      const payload = JSON.parse(saved);
      void requestJson("/api/activity/import", {
        method: "POST",
        body: JSON.stringify(payload),
      }).then(() => {
        window.localStorage.setItem(migrationKey, new Date().toISOString());
      }).catch(() => {});
    } catch {
      window.localStorage.setItem(migrationKey, "invalid");
    }
  }, []);

  const togglePet = useCallback(() => {
    setPetVisible((current) => {
      const next = !current;
      try { window.localStorage.setItem("monitorsuite.robin-pet.visible.v1", next ? "1" : "0"); } catch {}
      return next;
    });
  }, []);

  const chooseTheme = useCallback((next: "dark" | "light" | "pink") => {
    setTheme(next);
    document.documentElement.dataset.theme = next;
    try { window.localStorage.setItem("monitor-theme", next); } catch {}
    setThemeMenuOpen(false);
  }, []);

  useEffect(() => {
    const stored = document.documentElement.dataset.theme;
    setTheme(stored === "light" ? "light" : stored === "pink" ? "pink" : "dark");
  }, []);

  useEffect(() => {
    if (!themeMenuOpen) return;
    const onPointer = (event: MouseEvent) => {
      if (!themeMenuRef.current?.contains(event.target as Node)) setThemeMenuOpen(false);
    };
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") setThemeMenuOpen(false); };
    document.addEventListener("mousedown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [themeMenuOpen]);

  useEffect(() => {
    const frame = requestAnimationFrame(() => {
      try { setPetVisible(window.localStorage.getItem("monitorsuite.robin-pet.visible.v1") !== "0"); } catch {}
    });
    return () => cancelAnimationFrame(frame);
  }, []);

  useEffect(() => {
    let active = true;
    const localPreview = ["127.0.0.1", "localhost", "::1"].includes(window.location.hostname);
    if (localPreview) {
      setFeatureAccess({ musicEnabled: true, petEnabled: true, assetBase: "local" });
      return () => { active = false; };
    }
    const refresh = async () => {
      try {
        const data = await hubRequest<{ musicEnabled: boolean; petEnabled: boolean }>("/api/me");
        if (!active) return;
        const prev = prevFeatureRef.current;
        if (prev) {
          const changes: string[] = [];
          if (Boolean(data.musicEnabled) !== prev.musicEnabled) changes.push(data.musicEnabled ? "🎵 背景音乐已为你开启" : "🎵 背景音乐已关闭");
          if (Boolean(data.petEnabled) !== prev.petEnabled) changes.push(data.petEnabled ? "🐦 宠物 Robin 已为你开启" : "🐦 宠物 Robin 已关闭");
          if (changes.length) showNotice("ok", changes.join("；"));
        }
        prevFeatureRef.current = { musicEnabled: Boolean(data.musicEnabled), petEnabled: Boolean(data.petEnabled) };
        setFeatureAccess({
          musicEnabled: Boolean(data.musicEnabled),
          petEnabled: Boolean(data.petEnabled),
          assetBase: hubBase(),
        });
        if (!data.musicEnabled) musicRef.current?.pause();
      } catch {
        if (!active) return;
        musicRef.current?.pause();
        setFeatureAccess({ musicEnabled: false, petEnabled: false, assetBase: "" });
      }
    };
    const onFocus = () => { void refresh(); };
    void refresh();
    window.addEventListener("focus", onFocus);
    const timer = window.setInterval(refresh, 60_000);
    return () => {
      active = false;
      window.removeEventListener("focus", onFocus);
      window.clearInterval(timer);
    };
  }, [showNotice]);

  useEffect(() => {
    if (!vipLetterOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setVipLetterOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [vipLetterOpen]);

  const openPreview = useCallback(
    async (
      previewEndpoint: string,
      applyEndpoint: string,
      payload: Record<string, unknown>,
      busyKey: string,
    ) => {
      // Every config, repair, restart and rollback action shares this first
      // preview step. Nothing is applied until the modal's second confirmation.
      setBusy(busyKey);
      try {
        const result = await requestJson<Omit<Preview, "applyEndpoint">>(
          previewEndpoint,
          { method: "POST", body: JSON.stringify(payload) },
        );
        setPreview({ ...result, applyEndpoint });
      } catch (error) {
        showNotice("error", (error as Error).message);
      } finally {
        setBusy("");
      }
    },
    [showNotice],
  );

  const applyPreview = useCallback(async () => {
    if (!preview) return;
    setBusy("apply-preview");
    try {
      const result = await requestJson<{ summary?: string; requiresRestart?: boolean; serviceId?: string; action?: string }>(
        preview.applyEndpoint,
        { method: "POST", body: JSON.stringify({ token: preview.token }) },
      );
      setPreview(null);
      if (result.serviceId && preview.applyEndpoint === "/api/config/apply") {
        window.dispatchEvent(new Event("important-dates-updated"));
      }
      // A config change only rewrites the file; the monitor process keeps the
      // old watch list until it restarts. Flag the service so its card can offer
      // a one-click restart, and clear the flag once a restart succeeds.
      if (result.serviceId) {
        if (result.action === "restart") {
          setPendingRestarts((current) => {
            if (!current[result.serviceId!]) return current;
            const next = { ...current };
            delete next[result.serviceId!];
            return next;
          });
        } else if (result.requiresRestart) {
          setPendingRestarts((current) => ({ ...current, [result.serviceId!]: true }));
        }
      }
      const suffix = result.action ? "；已完成" : result.requiresRestart ? "；配置已备份，需重启后生效" : "；已生效并完成备份";
      showNotice("ok", (result.summary || preview.summary) + suffix);
      // Applying succeeded. Optional refresh failures must not reclassify it.
      void Promise.allSettled([loadState(), loadTimeline(), loadConfig(), loadBackups(), loadDiagnostics()])
        .then(results => {
          if (results.some(result => result.status === "rejected")) {
            showNotice("error", "操作已成功，部分页面数据暂未刷新，稍后会再次同步。");
          }
        });
    } catch (error) {
      showNotice("error", (error as Error).message);
    } finally {
      setBusy("");
    }
  }, [loadBackups, loadConfig, loadDiagnostics, loadState, loadTimeline, preview, showNotice]);

  const toggleGameNewsFromNavigation = useCallback(() => {
    if (gameNewsOpen) {
      setGameNewsOpen(false);
      return;
    }

    const target = document.getElementById("game-news");
    if (!target) {
      setGameNewsOpen(true);
      return;
    }

    let fallbackTimer = 0;
    const revealAfterScroll = () => {
      window.removeEventListener("scrollend", revealAfterScroll);
      window.clearTimeout(fallbackTimer);
      setGameNewsOpen(true);
    };

    window.addEventListener("scrollend", revealAfterScroll, { once: true });
    target.scrollIntoView({ behavior: "smooth", block: "start" });
    fallbackTimer = window.setTimeout(revealAfterScroll, 720);
  }, [gameNewsOpen]);

  const addDynamic = (event: FormEvent) => {
    event.preventDefault();
    void openPreview(
      "/api/config/preview",
      "/api/config/apply",
      { serviceId: "bili_dynamic", action: "add", target: dynamicForm },
      "add-dynamic",
    );
  };

  const addLive = (event: FormEvent) => {
    event.preventDefault();
    void openPreview(
      "/api/config/preview",
      "/api/config/apply",
      {
        serviceId: "bili_live",
        action: "add",
        target: { roomId: liveForm.roomId, noAutoOpen: liveForm.noAutoOpen, record: liveForm.record },
      },
      "add-live",
    );
  };

  const addDouyin = (event: FormEvent) => {
    event.preventDefault();
    void openPreview(
      "/api/config/preview",
      "/api/config/apply",
      { serviceId: "douyin_live", action: "add", target: { url: douyinUrl } },
      "add-douyin",
    );
  };

  const addTwitch = (event: FormEvent) => {
    event.preventDefault();
    void openPreview(
      "/api/config/preview",
      "/api/config/apply",
      { serviceId: "twitch_live", action: "add", target: twitchForm },
      "add-twitch",
    );
  };

  const recordAllEnabled = recordAllOverride ?? Boolean(configs.bili_live?.recordAll);

  const applyMonitorControl = useCallback(async () => {
    if (busy) return;
    const mode = state.control?.mode || "mixed";
    const action = mode === "active" ? "pause_all_force" : "resume_all";
    setBusy("monitor-control");
    try {
      const result = await requestJson<{ control: MonitorControlState }>("/api/control", {
        method: "POST",
        body: JSON.stringify({ action }),
      });
      setState((current) => ({ ...current, control: result.control }));
    } catch (error) {
      setState((current) => ({
        ...current,
        control: {
          ...(current.control || emptyState().control!),
          mode: "mixed",
          lastResult: false,
          message: (error as Error).message,
          updatedAt: new Date().toISOString(),
        },
      }));
    } finally {
      setBusy("");
    }
  }, [busy, state.control]);

  const verifyMonitorState = useCallback(async () => {
    if (busy) return;
    setBusy("truth-check");
    try {
      const verified = await requestJson<MonitorState>("/api/state/verify", {
        method: "POST",
        body: "{}",
      });
      setState(verified);
      showNotice("ok", "深度复核已完成");
    } catch (error) {
      showNotice("error", (error as Error).message);
    } finally {
      setBusy("");
    }
  }, [busy, showNotice]);

  const applyRecordAll = useCallback(async (enabled: boolean) => {
    if (busy) return;
    setRecordAllOverride(enabled);
    setBusy("record-all");
    try {
      const configPreview = await requestJson<Preview>("/api/config/preview", {
        method: "POST",
        body: JSON.stringify({ serviceId: "bili_live", action: "record-all", enabled }),
      });
      await requestJson<{ ok: boolean }>("/api/config/apply", {
        method: "POST",
        body: JSON.stringify({ token: configPreview.token }),
      });
      await Promise.all([loadConfig(), loadBackups()]);

      const restartPreview = await requestJson<{ token: string }>("/api/actions/preview", {
        method: "POST",
        body: JSON.stringify({ serviceId: "bili_live", action: "restart" }),
      });
      const restarted = await requestJson<{ state?: MonitorState }>("/api/actions/apply", {
        method: "POST",
        body: JSON.stringify({ token: restartPreview.token }),
      });
      if (restarted.state) setState(restarted.state);
      await Promise.all([loadState(), loadConfig(), loadDiagnostics()]);
      showNotice("ok", enabled ? "全部 B站直播已开启整场录制" : "全部 B站直播已取消整场录制");
      setRecordAllOverride(null);
    } catch (error) {
      setRecordAllOverride(null);
      showNotice("error", (error as Error).message);
    } finally {
      setBusy("");
    }
  }, [busy, loadBackups, loadConfig, loadDiagnostics, loadState, showNotice]);

  const cancelRecordAllHold = useCallback(() => {
    if (recordAllHoldTimerRef.current !== null) window.clearTimeout(recordAllHoldTimerRef.current);
    recordAllHoldTimerRef.current = null;
    setRecordAllHolding(false);
  }, []);

  const beginRecordAllHold = useCallback((event: ReactPointerEvent<HTMLDivElement>) => {
    if (busy || (event.pointerType === "mouse" && event.button !== 0)) return;
    cancelRecordAllHold();
    setRecordAllHolding(true);
    const next = !recordAllEnabled;
    recordAllHoldTimerRef.current = window.setTimeout(() => {
      recordAllHoldTimerRef.current = null;
      setRecordAllHolding(false);
      if (typeof navigator !== "undefined" && "vibrate" in navigator) navigator.vibrate(28);
      void applyRecordAll(next);
    }, 850);
  }, [applyRecordAll, busy, cancelRecordAllHold, recordAllEnabled]);

  const diagnosticsOk = useMemo(() => {
    if (!diagnostics) return false;
    return diagnostics.paths.every((service) => service.paths.every((item) => item.exists)) &&
      diagnostics.tasks.every((service) => service.tasks.every((item) => item.exists));
  }, [diagnostics]);
  const monitorControl = state.control || emptyState().control!;
  const monitorPaused = ["paused", "pausing", "resuming"].includes(monitorControl.mode);
  const monitorControlBusy = busy === "monitor-control" || ["pausing", "resuming"].includes(monitorControl.mode);
  const monitorControlLabel = monitorControl.mode === "pausing"
    ? "正在暂停"
    : monitorControl.mode === "resuming"
      ? "正在恢复"
      : monitorControl.mode === "active"
        ? "暂停监控"
        : "恢复监控";

  return (
    <main>
      <WelcomeGate />
      {brandLeaving && (
        <div className="version-farewell" aria-hidden="true">
          <span>Watching over you, tonight &amp; always</span>
        </div>
      )}
      <header className="nav-shell">
        <nav className="nav" aria-label="主导航">
          <a className={"brand" + (brandLeaving ? " brand-leaving" : "")} href="#overview" aria-label="MonitorSuite 返回总览，双击切换到第二版界面" title="双击切换到 V2" onDoubleClick={switchVersion}>
            <span className="brand-mark" aria-hidden="true">
              <Image className="brand-avatar" src="/brand-avatar.webp" alt="" width={52} height={52} priority unoptimized />
            </span>
            <span className="brand-word">MonitorSuite</span>
          </a>
          <div className="nav-links">
            <a href="#overview">总览</a>
            <a
              href="#game-news"
              aria-expanded={gameNewsOpen}
              className={gameNewsOpen ? "news-open" : undefined}
              onClick={(event) => {
                event.preventDefault();
                toggleGameNewsFromNavigation();
              }}
            >
              游戏新闻
            </a>
            <a href="#configuration">添加监控</a>
            <a href="#activity">开播记录</a>
            <a href="#backups">备份</a>
          </div>
          <div className="nav-actions">
            {featureAccess.petEnabled && <RobinPetToggle visible={petVisible} onToggle={togglePet} />}
            {featureAccess.musicEnabled && (
              <button
                className={"music-toggle" + (musicPlaying ? " playing" : musicError ? " error" : "")}
                type="button"
                onClick={toggleMusic}
                aria-pressed={musicPlaying}
                aria-label={musicPlaying ? "关闭背景音乐" : "播放背景音乐"}
                title="知更鸟, HOYO-MiX, Chevy - 在银河中孤独摇摆"
                data-testid="music-toggle"
              >
                <span className="music-glyph" aria-hidden="true">{musicPlaying ? "Ⅱ" : "♪"}</span>
                <span className="music-label">{musicError ? "无法播放" : musicPlaying ? "音乐开启" : "音乐关闭"}</span>
              </button>
            )}
            {(featureAccess.petEnabled || featureAccess.musicEnabled) && <span className="nav-divider" aria-hidden="true" />}
            <div className={"connection " + (connected ? "online" : "offline")} data-testid="connection-status">
              <span className="connection-dot" />
              <span className="connection-label">{connected ? "本机已连接" : "正在重连"}</span>
            </div>
            <button
              type="button"
              className={`monitor-control ${monitorControl.mode}`}
              disabled={monitorControlBusy || !connected}
              onClick={() => { void applyMonitorControl(); }}
              aria-label={`${monitorControlLabel}。暂停会结束正在进行的录制`}
              title={monitorControl.mode === "active"
                ? "一键暂停三套监控；正在录制的文件会被强制结束"
                : monitorControl.message || "恢复三套监控与看门狗"}
              data-testid="monitor-control"
            >
              <span className="monitor-control-glyph" aria-hidden="true" />
              <span className="monitor-control-label">{monitorControlLabel}</span>
            </button>
          </div>
        </nav>
      </header>

      <section className="hero" id="overview">
        <div className="aurora aurora-one" />
        <div className="aurora aurora-two" />
        <div className="aurora aurora-three" />
        <div className="hero-fade" aria-hidden="true" />
        <div className="hero-content">
          <p className="eyebrow">MONITORSUITE · LIVE OPERATIONS</p>
          <h1><span>三套监控</span><span>共振于此</span></h1>
          {/* 按钮组已删：页内跳转与导航栏重复，手动同步与 2s 自动刷新重复 */}
          <div className="freshness-strip" aria-label="数据新鲜度">
            <span><b>{state.check_duration_ms || "—"} ms</b> 读取延迟</span>
            <span><b>2 s</b> 现场刷新</span>
            <span><b>{state.refresh ? `${Math.round(state.refresh.truthMs / 1000)} s` : "—"}</b> 深度复核</span>
          </div>
        </div>
      </section>

      <section className="summary-section" aria-label="总体状态">
        <div
          className={`summary-card summary-primary${recordAllEnabled ? " record-all-enabled" : ""}${recordAllHolding ? " record-all-holding" : ""}${busy === "record-all" ? " record-all-applying" : ""}`}
          role="switch"
          aria-checked={recordAllEnabled}
          aria-label={recordAllEnabled ? "全部 B站直播整场录制已开启，长按关闭" : "长按开启全部 B站直播整场录制"}
          title={recordAllEnabled ? "长按关闭全部直播录制" : "长按开启全部直播录制"}
          tabIndex={0}
          onPointerDown={beginRecordAllHold}
          onPointerUp={cancelRecordAllHold}
          onPointerCancel={cancelRecordAllHold}
          onPointerLeave={cancelRecordAllHold}
          onContextMenu={(event) => event.preventDefault()}
          onKeyDown={(event) => {
            if (event.key !== "Enter" && event.key !== " ") return;
            event.preventDefault();
            void applyRecordAll(!recordAllEnabled);
          }}
        >
          <span className="summary-kicker">NOW</span>
          <strong>
            {state.services.length === 0
              ? "正在接入现场"
              : monitorPaused ? "监控已暂停"
                : state.fail ? "需要介入" : state.warn ? "有信号待关注" : "一切稳定在线"}
          </strong>
          <span>{formatClock(state.timestamp)}</span>
          <span className="summary-hold-feedback" aria-live="polite">
            {busy === "record-all" ? "正在切换录制模式" : recordAllEnabled ? "继续按住以关闭录制" : "继续按住以开启录制"}
          </span>
        </div>
        <div className="summary-card">
          <span className="summary-number ok-text"><AnimatedNumber value={monitorPaused ? 0 : state.ok} /></span>
          <span>稳定在线</span>
        </div>
        <div className="summary-card">
          <span className="summary-number warn-text"><AnimatedNumber value={monitorPaused ? 0 : state.warn} /></span>
          <span>待留意</span>
        </div>
        <div className="summary-card">
          <span className="summary-number fail-text"><AnimatedNumber value={monitorPaused ? 0 : state.fail} /></span>
          <span>需介入</span>
        </div>
      </section>

      <section className="content-section" id="services">
        <div className="section-heading">
          <div>
            <p className="eyebrow">LIVE SIGNALS</p>
            <h2>状态，在刷新之前抵达。</h2>
          </div>
          <p>
            轻量心跳保留现场感，深度复核给出确定答案。快与真，不必二选一。
            <span className="section-heading-actions">
              <button
                type="button"
                className="truth-refresh"
                disabled={Boolean(busy) || !connected}
                onClick={() => { void verifyMonitorState(); }}
                data-testid="verify-monitor-state"
              >
                {busy === "truth-check" ? "复核中…" : "立即深检"}
              </button>
              <button
                type="button"
                className="game-news-inline-trigger"
                aria-expanded={gameNewsOpen}
                onClick={toggleGameNewsFromNavigation}
              >
                <span>情报线</span><b>{gameNewsFeed.status === "loading" ? "…" : gameNewsFeed.items.length}</b><i>{gameNewsOpen ? "收拢" : "展开"}</i>
              </button>
            </span>
          </p>
        </div>

        <div className="service-grid">
          {state.services.map((service) => {
            const meta = SERVICE_META[service.id] || { short: "服", eyebrow: "SERVICE" };
            const truthAge = service.truth_verified_at ? Date.parse(state.timestamp) - Date.parse(service.truth_verified_at) : Infinity;
            const truthStale = !Number.isFinite(truthAge) || truthAge > (state.refresh?.truthMs || 120_000) * 2;
            const percent = service.heartbeat_age < 0
              ? 100
              : Math.min(100, (service.heartbeat_age / service.stale_sec) * 100);
            return (
              <article className={"service-card status-" + (monitorPaused ? "paused" : service.status.toLowerCase())} key={service.id} data-testid={"service-" + service.id}>
                <div className="service-top">
                  <span className={"status-pill " + (monitorPaused ? "paused" : service.status.toLowerCase())}>
                    <span className="status-dot" />
                    {monitorPaused ? "监控已暂停" : statusText(service.status)}
                  </span>
                </div>
                <p className="service-eyebrow">{meta.eyebrow}</p>
                <h3>{service.name}</h3>
                <p className="service-metric">{metricLabel(service)}</p>

                <div className="heartbeat-block">
                  <div>
                    <span>最新心跳</span>
                    <strong>{monitorPaused ? "已暂停" : formatAge(service.heartbeat_age)}</strong>
                  </div>
                  <div className="heartbeat-track" aria-label={"心跳阈值 " + service.stale_sec + " 秒"}>
                    <span style={{ width: percent + "%" }} />
                  </div>
                  <small>阈值 {formatAge(service.stale_sec)} · 读取 {service.source_latency_ms} ms</small>
                </div>

                <dl className="service-facts">
                  <div><dt>进程现场</dt><dd>{monitorPaused ? "主动暂停" : service.running ? "运行中" : "未运行"}</dd></div>
                  <div><dt>PID</dt><dd>{service.pids || "—"}</dd></div>
                  <div><dt>深度复核</dt><dd>{truthStale ? "待重新核对" : formatClock(service.truth_verified_at)}</dd></div>
                </dl>

                <p className={"service-detail " + (service.detail ? "" : "quiet")}>
                  {monitorPaused ? "这是主动暂停，不属于故障。恢复后会重新建立心跳。" : service.detail || (truthStale ? "心跳持续更新；上次深检结果已过期，等待重新核对。" : "现场清晰，业务与看门狗均无异常信号。")}
                </p>

                {["bili_live", "douyin_live"].includes(service.id) && <RecordingDetails serviceId={service.id} />}
                {pendingRestarts[service.id] && (
                  <div className="restart-hint" data-testid={"restart-hint-" + service.id}>
                    <span>配置已更新，需重启后生效</span>
                    <button
                      type="button"
                      className="text-button"
                      disabled={busy === "restart-" + service.id}
                      onClick={() => openPreview(
                        "/api/actions/preview",
                        "/api/actions/apply",
                        { serviceId: service.id, action: "restart" },
                        "restart-" + service.id,
                      )}
                      data-testid={"apply-restart-" + service.id}
                    >
                      立即重启
                    </button>
                  </div>
                )}

                {(service.repairable || service.status !== "OK") && (
                  <div className="card-actions">
                    {service.repairable ? (
                      <button
                        type="button"
                        className="text-button"
                        disabled={busy === "action-" + service.id}
                        onClick={() => openPreview(
                          "/api/actions/preview",
                          "/api/actions/apply",
                          { serviceId: service.id, action: "repair" },
                          "action-" + service.id,
                        )}
                        data-testid={"repair-" + service.id}
                      >
                        预览安全修复
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="text-button subtle"
                        onClick={() => openPreview(
                          "/api/actions/preview",
                          "/api/actions/apply",
                          { serviceId: service.id, action: "restart" },
                          "restart-" + service.id,
                        )}
                        data-testid={"restart-" + service.id}
                      >
                        精确重启
                      </button>
                    )}
                  </div>
                )}
              </article>
            );
          })}
          {!state.services.length && [0, 1, 2].map((item) => (
            <div className="service-card loading-card" key={item} aria-label="状态加载中">
              <span className="loading-line short" />
              <span className="loading-line wide" />
              <span className="loading-line medium" />
            </div>
          ))}
        </div>
      </section>

      <div
        className={"game-news-stage" + (gameNewsOpen ? " open" : "")}
        id="game-news"
        aria-hidden={!gameNewsOpen}
        inert={!gameNewsOpen}
      >
        <div className="game-news-stage-inner">
          <GameNewsPanel status={gameNewsFeed.status} items={gameNewsFeed.items} onRetry={() => { setGameNewsFeed((current) => ({ ...current, status: "loading" })); void loadGameNews(true); }} onCollapse={() => setGameNewsOpen(false)} />
        </div>
      </div>

      <LiveActivity
        state={state}
        events={timelineEvents}
        configs={configs}
        annualIndex={annualIndex}
        onOpenAnnual={setAnnualReportYear}
      />

      {annualReportYear !== null && (
        <AnnualReportExperience
          year={annualReportYear}
          availableYears={annualIndex?.reports.map((report) => report.year) || [annualReportYear]}
          onYearChange={setAnnualReportYear}
          onClose={closeAnnualReport}
        />
      )}

      <section className="content-section config-section" id="configuration">
        <div className="section-heading">
          <div>
            <p className="eyebrow">ADD TO MONITORSUITE</p>
            <h2>把新的信号，接入此刻。</h2>
          </div>
          <p>添加动态 UID、直播间或直播地址。先预览影响，再确认写入；敏感信息始终隐藏，每次改变都有回程。</p>
        </div>

        <div className="config-grid">
          <ConfigPanel
            service={configs.bili_dynamic}
            needsRestart={Boolean(pendingRestarts.bili_dynamic)}
            restarting={busy === "restart-bili_dynamic"}
            onRestart={() => openPreview("/api/actions/preview", "/api/actions/apply", { serviceId: "bili_dynamic", action: "restart" }, "restart-bili_dynamic")}
            form={
              <form className="config-form" onSubmit={addDynamic}>
                <label>UID<input value={dynamicForm.mid} onChange={(event) => setDynamicForm({ ...dynamicForm, mid: event.target.value })} placeholder="填写 B站 UID" inputMode="numeric" required /></label>
                <label>显示名称<input value={dynamicForm.name} onChange={(event) => setDynamicForm({ ...dynamicForm, name: event.target.value })} placeholder="例如 示例主播" required /></label>
                <label>等级<select value={dynamicForm.level} onChange={(event) => setDynamicForm({ ...dynamicForm, level: event.target.value })}><option value="L1">L1</option><option value="L2">L2</option><option value="L3">L3</option></select></label>
                <label className="wide-field">关键词<input value={dynamicForm.keywords} onChange={(event) => setDynamicForm({ ...dynamicForm, keywords: event.target.value })} placeholder="可选，用逗号分隔" /></label>
                <label className="wide-field">排除词<input value={dynamicForm.exclude} onChange={(event) => setDynamicForm({ ...dynamicForm, exclude: event.target.value })} placeholder="可选，用逗号分隔" /></label>
                <button className="add-button" type="submit" disabled={busy === "add-dynamic"} data-testid="add-bili-dynamic">预览接入</button>
              </form>
            }
            onEdit={(key, target) => openPreview("/api/config/preview", "/api/config/apply", { serviceId: "bili_dynamic", action: "update", targetKey: key, target }, "edit-" + key)}
            onRemove={(key) => openPreview("/api/config/preview", "/api/config/apply", { serviceId: "bili_dynamic", action: "remove", targetKey: key }, "remove-" + key)}
          />

          <ConfigPanel
            service={configs.bili_live}
            needsRestart={Boolean(pendingRestarts.bili_live)}
            restarting={busy === "restart-bili_live"}
            onRestart={() => openPreview("/api/actions/preview", "/api/actions/apply", { serviceId: "bili_live", action: "restart" }, "restart-bili_live")}
            form={
              <form className="config-form compact-form" onSubmit={addLive}>
                <label>直播间号<input value={liveForm.roomId} onChange={(event) => setLiveForm({ ...liveForm, roomId: event.target.value })} placeholder="输入房间号" inputMode="numeric" required /></label>
                <label className="toggle-label"><input type="checkbox" checked={liveForm.noAutoOpen} onChange={(event) => setLiveForm({ ...liveForm, noAutoOpen: event.target.checked })} />不自动打开</label>
                <label className="toggle-label"><input type="checkbox" checked={liveForm.record} onChange={(event) => setLiveForm({ ...liveForm, record: event.target.checked })} />整场录制</label>
                <RoomSoundSettings key={liveForm.roomId} soundKey={roomSoundKey("bili_live", liveForm.roomId)} />
                <button className="add-button" type="submit" disabled={busy === "add-live"} data-testid="add-bili-live">预览接入</button>
              </form>
            }
            onEdit={(key, target) => openPreview("/api/config/preview", "/api/config/apply", { serviceId: "bili_live", action: "update", targetKey: key, target }, "edit-" + key)}
            onRemove={(key) => openPreview("/api/config/preview", "/api/config/apply", { serviceId: "bili_live", action: "remove", targetKey: key }, "remove-" + key)}
          />

          <ConfigPanel
            service={configs.douyin_live}
            form={
              <form className="config-form single-form" onSubmit={addDouyin}>
                <label>直播地址<input type="url" value={douyinUrl} onChange={(event) => setDouyinUrl(event.target.value)} placeholder="https://live.douyin.com/…" required /></label>
                <RoomSoundSettings key={douyinUrl} soundKey={roomSoundKey("douyin_live", douyinUrl)} />
                <button className="add-button" type="submit" disabled={busy === "add-douyin"} data-testid="add-douyin-live">预览接入</button>
              </form>
            }
            onEdit={(key, target) => openPreview("/api/config/preview", "/api/config/apply", { serviceId: "douyin_live", action: "update", targetKey: key, target }, "edit-" + key)}
            onRemove={(key) => openPreview("/api/config/preview", "/api/config/apply", { serviceId: "douyin_live", action: "remove", targetKey: key }, "remove-" + key)}
          />

          <ConfigPanel
            service={configs.twitch_live}
            needsRestart={Boolean(pendingRestarts.twitch_live)}
            restarting={busy === "restart-twitch_live"}
            onRestart={() => openPreview("/api/actions/preview", "/api/actions/apply", { serviceId: "twitch_live", action: "restart" }, "restart-twitch_live")}
            form={
              <form className="config-form" onSubmit={addTwitch}>
                <label>Twitch 用户名<input value={twitchForm.login} onChange={(event) => setTwitchForm({ ...twitchForm, login: event.target.value })} placeholder="例如 shroud" required /></label>
                <label>显示名称<input value={twitchForm.displayName} onChange={(event) => setTwitchForm({ ...twitchForm, displayName: event.target.value })} placeholder="可选，启用后自动获取" /></label>
                <label className="toggle-label wide-field"><input type="checkbox" checked={twitchForm.record} onChange={(event) => setTwitchForm({ ...twitchForm, record: event.target.checked })} />开播自动录制</label>
                <label className="wide-field">备注<input value={twitchForm.note} onChange={(event) => setTwitchForm({ ...twitchForm, note: event.target.value })} placeholder="可选，仅在本机显示" /></label>
                <button className="add-button" type="submit" disabled={busy === "add-twitch"}>预览接入</button>
              </form>
            }
            onEdit={(key, target) => openPreview("/api/config/preview", "/api/config/apply", { serviceId: "twitch_live", action: "update", targetKey: key, target }, "edit-" + key)}
            onRemove={(key) => openPreview("/api/config/preview", "/api/config/apply", { serviceId: "twitch_live", action: "remove", targetKey: key }, "remove-" + key)}
          />
        </div>
      </section>

      <section className="content-section backup-section" id="backups">
        <div className="section-heading">
          <div>
            <p className="eyebrow">MEMORY, BUILT IN</p>
            <h2>每一次改变，都有回程。</h2>
          </div>
          <button
            className="secondary-button compact"
            type="button"
            onClick={async () => {
              setBusy("diagnostics");
              try {
                await loadDiagnostics(true);
                showNotice("ok", "路径与计划任务已重新核对");
              } catch (error) {
                showNotice("error", (error as Error).message);
              } finally {
                setBusy("");
              }
            }}
            disabled={busy === "diagnostics"}
            data-testid="refresh-diagnostics"
          >
            核对运行路径
          </button>
        </div>

        <div className="backup-layout">
          <div className="diagnostic-card">
            <div className="diagnostic-head">
              <span className={"large-check " + (diagnosticsOk ? "good" : "attention")}>{diagnosticsOk ? "✓" : "!"}</span>
              <div>
                <h3>{diagnosticsOk ? "路径与任务，均在正确位置" : "有运行路径值得留意"}</h3>
                <p>{diagnostics ? formatClock(diagnostics.checkedAt) : "正在建立本机映射"}</p>
              </div>
            </div>
            <div className="diagnostic-list">
              {diagnostics?.paths.map((service) => (
                <div className="diagnostic-row" key={service.serviceId}>
                  <span>{configs[service.serviceId]?.name || service.serviceId}</span>
                  <span>{service.paths.filter((item) => item.exists).length}/{service.paths.length} 文件</span>
                </div>
              ))}
              {diagnostics?.tasks.map((service) => (
                <div className="diagnostic-row task-row" key={service.serviceId + "-tasks"}>
                  <span>{configs[service.serviceId]?.name || service.serviceId} 任务</span>
                  <span>{service.tasks.filter((item) => item.exists).length}/{service.tasks.length} 已注册</span>
                </div>
              ))}
            </div>
          </div>

          <div className="backup-card">
            <div className="backup-card-head">
              <div><h3>版本回程</h3><p>只在本机 <code>var</code> 目录留存，安静守住每一次改变。</p></div>
              <span>{backups.length}</span>
            </div>
            <div className="backup-list">
              {backups.slice(0, 8).map((backup) => (
                <div className="backup-row" key={backup.id}>
                  <div>
                    <strong>{configs[backup.serviceId]?.name || backup.serviceId}</strong>
                    <span>{backup.operation}</span>
                    <small>{formatClock(backup.createdAt)}</small>
                  </div>
                  <button
                    type="button"
                    onClick={() => openPreview("/api/backups/preview", "/api/config/apply", { backupId: backup.id }, "restore-" + backup.id)}
                    data-testid={"restore-" + backup.id}
                  >
                    预览回程
                  </button>
                </div>
              ))}
              {!backups.length && <p className="empty-copy">你的第一份变更快照，会出现在这里。</p>}
            </div>
          </div>
        </div>
      </section>

      <footer>
        <span>MonitorSuite · Local Monitor Center</span>
        <div className="footer-meta">
          <div className={"theme-picker" + (themeMenuOpen ? " open" : "")} ref={themeMenuRef}>
            {themeMenuOpen && (
              <div className="theme-menu" role="menu" aria-label="选择主题">
                {([["dark", "深色"], ["light", "浅色"], ["pink", "粉色"]] as const).map(([value, label]) => (
                  <button
                    key={value}
                    type="button"
                    role="menuitemradio"
                    aria-checked={theme === value}
                    className={"theme-swatch theme-menu-" + value + (theme === value ? " active" : "")}
                    onClick={() => chooseTheme(value)}
                  >
                    <span className="theme-swatch-preview" aria-hidden="true" />
                    <span className="theme-swatch-name">{label}</span>
                    <svg viewBox="0 0 14 14" aria-hidden="true" className="theme-swatch-check"><path d="M3 7.5 6 10.5 11 4.5" /></svg>
                  </button>
                ))}
              </div>
            )}
            <button
              type="button"
              className={"theme-picker-trigger" + (themeMenuOpen ? " open" : "")}
              onClick={() => setThemeMenuOpen((open) => !open)}
              aria-haspopup="menu"
              aria-expanded={themeMenuOpen}
              data-testid="theme-toggle"
            >
              {theme === "dark" ? "深色" : theme === "light" ? "浅色" : "粉色"}
            </button>
          </div>
          <span>Typography · MiSans</span>
          <button type="button" className="vip-support-trigger" onClick={() => { setVipLetterScrolled(false); setVipLetterOpen(true); }}>
            <span>VIP 支持</span><strong>¥1</strong>
          </button>
          <button type="button" className="disclaimer-button" onClick={() => setDisclaimerOpen(true)}>
            免责与来源
          </button>
        </div>
      </footer>

      <SignalGlobe />

      {vipLetterOpen && (
        <div className="vip-letter-backdrop" role="presentation" onMouseDown={() => setVipLetterOpen(false)}>
          <section className={`vip-letter-scene${vipLetterScrolled ? " letter-scrolled" : ""}`} role="dialog" aria-modal="true" aria-labelledby="vip-letter-title" onMouseDown={(event) => event.stopPropagation()}>
            <button className="vip-letter-close" type="button" onClick={() => setVipLetterOpen(false)} aria-label="收起感谢信">×</button>
            <div className="vip-envelope" aria-hidden="true">
              <div className="vip-envelope-back" />
              <div className="vip-envelope-flap" />
              <div className="vip-envelope-front" />
              <span>¥1</span>
            </div>
            <article className="vip-letter-paper" onScroll={(event) => setVipLetterScrolled(event.currentTarget.scrollTop > 6)}>
              <span className="vip-letter-kicker">A SMALL LETTER · 一块钱的心意</span>
              <h2 id="vip-letter-title">谢谢你愿意点开这里。</h2>
              <p>如果你来到这里时，真的想用一块钱支持这个网站，那么先让我认真说一声谢谢。愿意有这份心，就已经足够了。</p>
              <p>这个网站出现的理由其实很简单：我不想错过自己喜欢的主播开播，也不想让一条期待了很久的动态悄悄划过去。于是几个检测脚本、提醒和记录被一点点拼在一起，只为了在某个普通的晚上，及时接住那盏忽然亮起来的灯。</p>
              <p>它从一开始就是一个很私人的小愿望，所以不需要你付出什么来证明支持。比起把更多的钱留在这里，我更希望你把它留给真正给你带来快乐的主播。等到一次喜欢的直播、一场重要的纪念回，或者只是某个你很想表达心意的瞬间，再把支持送到那个人手里。</p>
              <p>如果这个页面曾让你少错过一次开播，及时看见一条动态，或者只是让等待变得安心一点，那就已经完成了它最想做的事。你愿意来到这里、读完这封信，本身就是很温柔的支持。</p>
              <footer><span>愿每一份喜欢，都能被好好接住。</span><strong>谢谢你。</strong></footer>
              <small>本站不设置实际支付入口 · 请把更多支持留给你喜欢的主播</small>
            </article>
          </section>
        </div>
      )}

      {disclaimerOpen && (
        <div className="legal-backdrop" role="presentation" onMouseDown={() => setDisclaimerOpen(false)}>
          <section className="legal-modal" role="dialog" aria-modal="true" aria-labelledby="legal-title" onMouseDown={(event) => event.stopPropagation()}>
            <div className="legal-head">
              <div>
                <span>SERVICE · PRIVACY NOTICE</span>
                <h2 id="legal-title">免责与来源</h2>
                <small className="legal-updated">最后更新：2026 年 7 月 · 托管于香港服务器</small>
              </div>
              <button type="button" onClick={() => setDisclaimerOpen(false)} aria-label="关闭免责与来源">×</button>
            </div>
            <div className="legal-list">
              <article>
                <small>01 · 自定义音乐</small>
                <h3>只在你的本机播放</h3>
                <p>背景音乐由用户自行选择并保存在本地，仅供个人使用。本站不提供、不上传也不对外分发该音频；相关著作权归原权利人所有。</p>
              </article>
              <article>
                <small>02 · 开源监控</small>
                <h3>尊重原项目与许可证</h3>
                <p>抖音直播监控能力基于第三方开源项目。原始代码、商标及相关权利归项目作者或权利人所有，使用与再分发应遵循原项目许可证。</p>
              </article>
              <article>
                <small>03 · 项目性质</small>
                <h3>个人、非商业的兴趣项目</h3>
                <p>本站是个人出于兴趣搭建、免费提供的工具，不进行任何商业运营、不售卖服务或数据，也不承诺任何服务等级。它随时可能调整、暂停或下线。</p>
              </article>
              <article>
                <small>04 · 数据来源</small>
                <h3>内容来自第三方平台</h3>
                <p>所有直播、动态、观看、游戏时长等信息均来自哔哩哔哩、抖音、Steam、GitHub、网易云音乐等第三方平台的公开接口。本站仅做聚合与展示，不生产、不拥有、不代表这些内容。</p>
              </article>
              <article>
                <small>05 · 无隶属关系</small>
                <h3>与相关平台无任何关联</h3>
                <p>本站与哔哩哔哩、抖音、Steam、GitHub、网易云音乐、飞书、Twilio 等任何平台或公司均无隶属、合作、赞助或授权关系，也未获得其任何形式的背书。</p>
              </article>
              <article>
                <small>06 · 商标与名称</small>
                <h3>权利归各自所有者</h3>
                <p>页面中出现的主播昵称、头像、房间号、平台名称、图标与商标，其权利均归各自所有者。此处引用仅用于识别与展示，不表示任何权属主张。</p>
              </article>
              <article>
                <small>07 · 准确性</small>
                <h3>不保证准确、完整或及时</h3>
                <p>受网络状况、平台接口变动、风控限流等因素影响，展示的状态与数据可能出现延迟、缺失或偏差。本站不对任何信息的准确性、完整性与时效性作出保证。</p>
              </article>
              <article>
                <small>08 · 按现状提供</small>
                <h3>“按现状 / 按可用”提供</h3>
                <p>本站及其全部功能均按“现状（as-is）”和“可用（as-available）”提供，不附带任何明示或默示的担保，包括但不限于适销性、特定用途适用性与不中断运行。</p>
              </article>
              <article>
                <small>09 · 责任限制</small>
                <h3>使用风险由你自行承担</h3>
                <p>在法律允许的最大范围内，对因使用或无法使用本站而导致的任何直接、间接、附带或后果性损失（如错过开播、漏收通知、数据丢失、账号异常等），本站概不负责。</p>
              </article>
              <article>
                <small>10 · 合规使用</small>
                <h3>请遵守法律与平台规则</h3>
                <p>你需自行确保使用行为符合所在地法律法规以及目标平台的用户协议与服务条款。请勿将本站用于侵权、恶意抓取、绕过风控、二次贩卖数据或任何违法违规用途。</p>
              </article>
              <article>
                <small>11 · 访问频率</small>
                <h3>风控风险自负</h3>
                <p>对第三方平台的访问应遵循其频率与反爬限制。因监控、抓取或自动化操作可能带来的账号风控、限流或封禁等风险，由使用者自行承担。</p>
              </article>
              <article>
                <small>12 · 凭据存储</small>
                <h3>上传的凭据会加密保存</h3>
                <p>你上传的 B 站 Cookie，以及选择由服务器代管的通知凭据（如飞书、Twilio），会经 AES-256-GCM 加密后存储在服务器，仅用于代你执行监控与推送，不会明文展示或分享给他人。若你不希望凭据离开本机，可获取源码在本地自建（纯本地模式下凭据以 Windows DPAPI 仅存本机）。</p>
              </article>
              <article>
                <small>13 · 隐私与数据</small>
                <h3>作为托管服务我们存什么</h3>
                <p>作为在线服务，服务器会存储：注册邮箱、登录凭证（密码仅存哈希）、你设置的订阅目标、加密后的 Cookie 与通知凭据，以及推送投递日志。这些数据仅用于提供提醒服务，不对外出售或分享。你可随时删除目标或注销账号以清除相关数据；托管方与网络服务商可能按其政策留存访问日志。</p>
              </article>
              <article>
                <small>14 · 第三方通知</small>
                <h3>提醒渠道为可选外部服务</h3>
                <p>飞书、ntfy、Twilio、Healthchecks 等提醒与叫醒渠道均为可选的第三方服务，是否使用由你决定，并受其各自条款与资费约束。本站不对其可用性、送达或费用负责。</p>
              </article>
              <article>
                <small>15 · 打赏说明</small>
                <h3>不设真实支付入口</h3>
                <p>页面中的“VIP 支持 ¥1”仅为一份心意的表达，本站不设置任何实际支付通道，也不会向你收取费用。比起支持本站，更希望你把心意留给真正喜欢的主播。</p>
              </article>
              <article>
                <small>16 · 统计仅供参考</small>
                <h3>年度回响用于自娱</h3>
                <p>活跃天数、直播时长、年度回响等统计基于本地记录估算，仅供个人参考与自娱，可能与平台官方数据存在出入，不作为任何权威依据。</p>
              </article>
              <article>
                <small>17 · 条款变更</small>
                <h3>可能随时更新</h3>
                <p>本站保留在不另行通知的情况下随时修改本声明与相关功能的权利。修改后的内容自页面更新时起生效，继续使用即视为知悉最新版本。</p>
              </article>
              <article>
                <small>18 · 站点形象</small>
                <h3>视觉形象由用户自定义</h3>
                <p>页面呈现的头像、宠物形象、品牌图标、背景图等全部形象与视觉素材，均由用户自行定义或上传、仅在本机本地呈现，与本站无关。本站不提供、不上传、不分发这些素材；其权利归原作者或权利人所有，若由用户上传则由用户自行确保拥有相应授权。</p>
              </article>
              <article>
                <small>19 · 账号与登录</small>
                <h3>各人只见各人的数据</h3>
                <p>本服务通过邮箱与密码注册登录。登录后你只能查看与管理属于你自己的订阅、通知渠道与凭据，无法访问他人数据。请妥善保管账号与密码，因账号泄露、共享或被盗用导致的后果由你自行承担。</p>
              </article>
              <article>
                <small>20 · 你上传的 Cookie</small>
                <h3>请确认你有权使用</h3>
                <p>上传 B 站 Cookie 即表示你确认拥有该账号的使用权，并自愿授权本服务代你调用相关公开接口进行开播与动态监控。由此可能产生的账号风控、限流或封禁等风险由你自行承担；你可随时在设置中删除 Cookie 以停止。</p>
              </article>
              <article>
                <small>21 · 数据存储与安全</small>
                <h3>尽力保护，但非绝对</h3>
                <p>敏感字段采用 AES-256-GCM 加密，加密主密钥独立于数据库保管。我们会采取合理措施保护你的数据，但没有任何系统能保证绝对安全；对不可抗力或第三方攻击等非本服务所能控制的原因导致的泄露，本服务不承担无限责任。</p>
              </article>
              <article>
                <small>22 · 服务托管地</small>
                <h3>部署在香港服务器</h3>
                <p>本服务部署在香港的服务器，数据在此存储与处理。使用即表示你了解并同意这一安排。若你所在地对数据存储或出境有特殊要求，请勿使用本在线服务，可改为获取源码在本地自建。</p>
              </article>
              <article>
                <small>23 · 注销与删除</small>
                <h3>随时可以清除数据</h3>
                <p>你可随时删除订阅目标、通知渠道与已上传的 Cookie，或直接注销账号。注销后与你相关的数据将被清除；出于备份与排障目的，少量日志可能短暂保留后自动过期。</p>
              </article>
              <article>
                <small>24 · 联系与侵权删除</small>
                <h3>有问题可以联系我们</h3>
                <p>如你认为本服务展示的内容侵犯了你的合法权益，或需要处理与你相关的数据，请通过订阅页（/hub）底部的「联系我们」留言表单与我们联系。我们会在合理时间内核实并作出处理，包括在必要时删除相关内容。</p>
              </article>
              <article>
                <small>25 · 适用法律与争议</small>
                <h3>善意协商解决</h3>
                <p>本声明的解释与适用，以及因使用本服务产生的争议，参照服务器托管地（香港）的相关法律，本着善意友好协商解决。本声明中某一条款被认定无效，不影响其余条款继续有效。</p>
              </article>
              <article>
                <small>26 · 接受条款</small>
                <h3>使用即表示同意</h3>
                <p>当你访问并使用本站时，即表示你已阅读、理解并同意以上全部说明。如你不认同其中任何一条，请立即停止使用本站。</p>
              </article>
            </div>
          </section>
        </div>
      )}

      {preview && (
        <div className="modal-backdrop" role="presentation">
          <section className="confirm-modal" role="dialog" aria-modal="true" aria-labelledby="confirm-title">
            <span className="modal-mark">FINAL</span>
            <h2 id="confirm-title">{preview.summary}</h2>
            <p>
              进入最后确认。写入前会自动留存版本；任务操作只会触达
              <code>monitor-sources.json</code> 中固定的 <code>_MonitorSuiteCommunity</code> 任务。
            </p>
            {preview.requiresRestart && <p className="restart-note">保存后需要精确重启才能生效。</p>}
            <div className="modal-actions">
              <button type="button" className="secondary-button" onClick={() => setPreview(null)} disabled={busy === "apply-preview"} data-testid="cancel-preview">暂不改变</button>
              <button type="button" className="primary-button danger-safe" onClick={applyPreview} disabled={busy === "apply-preview"} data-testid="confirm-preview">
                {busy === "apply-preview" ? "正在执行…" : "确认改变"}
              </button>
            </div>
          </section>
        </div>
      )}

      {featureAccess.musicEnabled && featureAccess.assetBase && (
        <audio
          ref={musicRef}
          src={featureAccess.assetBase === "local" ? "/background-music.flac" : `${featureAccess.assetBase}/api/me/assets/background-music.flac`}
          loop
          preload="metadata"
          onPlay={() => setMusicPlaying(true)}
          onPause={() => setMusicPlaying(false)}
          onError={() => {
            setMusicPlaying(false);
            setMusicError(true);
          }}
        />
      )}
      <audio ref={notificationAudioRef} src={DEFAULT_NOTIFICATION_SOUND} loop preload="none" />
      {!ackFailed && <RoomSoundStatus />}
      {ackFailed && <div className="ack-sync-status" role="status">已停止响铃，确认还没同步，正在重试</div>}
      {featureAccess.petEnabled && featureAccess.assetBase && (
        <RobinPet
          visible={petVisible}
          assetBase={featureAccess.assetBase}
          services={monitorPaused
            ? state.services.map((service) => ({ ...service, status: "WARN" as Status, detail: "监控已暂停" }))
            : state.services}
          connected={connected}
          busy={Boolean(busy)}
          latestEvent={timelineEvents[0] ? {
            id: timelineEvents[0].id,
            type: timelineEvents[0].type,
            title: timelineEvents[0].title,
          } : null}
          notice={notices[0] ? {
            tone: notices[0].tone,
            text: notices[0].text,
            remaining: notices.length,
            kind: notices[0].kind,
            decoration: notices[0].decoration,
          } : null}
          movieEgg={movieEgg}
          soundUnlockNeeded={!notificationSoundReady}
          onSoundUnlock={unlockNotificationSound}
          onNoticeClick={handleNoticeClick}
        />
      )}
      {notices[0] && (!featureAccess.petEnabled || !petVisible) && (
        <button
          className={`toast ${notices[0].tone}${notices[0].kind === "important-date" ? " important-date" : ""}`}
          type="button"
          role="status"
          onClick={handleNoticeClick}
          aria-label={"确认通知：" + notices[0].text}
        >
          <span>{notices[0].text}</span>
          {notices.length > 1 && <small>还有 {notices.length - 1} 条</small>}
        </button>
      )}
    </main>
  );
}

function GameNewsPanel({ status, items, onRetry, onCollapse }: {
  status: GameNewsPanelStatus;
  items: GameNewsItem[];
  onRetry: () => void;
  onCollapse: () => void;
}) {
  const detailCloseRef = useRef<HTMLButtonElement>(null);
  const [selectedNews, setSelectedNews] = useState<GameNewsItem | null>(null);
  const [activeSource, setActiveSource] = useState<string>("all");
  const [lightbox, setLightbox] = useState<string | null>(null);
  // 按游戏来源动态生成 tab：加了几个源就显示几个；源被删时选中态自动退回全部
  const sourceTabs = [...new Map(items.map((item) => [item.sourceId, item.sourceName])).entries()]
    .map(([id, name]) => ({ id, name }));
  const effectiveSource = activeSource !== "all" && !sourceTabs.some((tab) => tab.id === activeSource) ? "all" : activeSource;
  const visibleItems = effectiveSource === "all" ? items : items.filter((item) => item.sourceId === effectiveSource);

  useEffect(() => {
    if (!selectedNews) return;
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const focusTimer = window.setTimeout(() => detailCloseRef.current?.focus(), 0);
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      // 开着灯箱时 Esc 先关灯箱，不穿透到关闭详情
      if (lightbox) setLightbox(null);
      else setSelectedNews(null);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.clearTimeout(focusTimer);
      window.removeEventListener("keydown", onKeyDown);
      previousFocus?.focus();
    };
  }, [selectedNews, lightbox]);

  return (
    <section className="content-section game-news-section">
      <div className="section-heading game-news-heading">
        <div>
          <button className="game-news-fold-trigger" type="button" onClick={onCollapse} aria-label="收起游戏更新情报">
            <span>GAME UPDATE WIRE</span><i>收拢</i>
          </button>
          <h2>更新沿时间轴抵达</h2>
        </div>
        <p>版本更新、维护窗口与活动情报，按发布时间集中抵达。</p>
      </div>

      {items.length > 0 && (
        <div className="game-news-filter" role="tablist" aria-label="按游戏筛选">
          <button
            type="button"
            role="tab"
            aria-selected={effectiveSource === "all"}
            className={effectiveSource === "all" ? "active" : ""}
            onClick={() => setActiveSource("all")}
          >
            全部
          </button>
          {sourceTabs.map((tab) => (
            <button
              type="button"
              role="tab"
              aria-selected={effectiveSource === tab.id}
              className={effectiveSource === tab.id ? "active" : ""}
              onClick={() => setActiveSource(tab.id)}
              key={tab.id}
            >
              {tab.name}
            </button>
          ))}
        </div>
      )}

      {status === "loading" && <p className="game-news-status">情报接收中…</p>}
      {status === "error" && (
        <p className="game-news-status">无法连接本机监控服务，游戏新闻暂时无法刷新。<button type="button" className="game-news-retry" onClick={onRetry}>重试</button></p>
      )}
      {status === "upstream-error" && (
        <p className="game-news-status">暂时无法从 B站获取游戏新闻。{items.length ? "以下显示上次更新的内容。" : ""}<button type="button" className="game-news-retry" onClick={onRetry}>重试</button></p>
      )}
      {status === "partial" && <p className="game-news-status">部分 B站来源暂时无法更新。<button type="button" className="game-news-retry" onClick={onRetry}>重试</button></p>}
      {status === "disabled" && <p className="game-news-status">没有启用的游戏新闻来源。</p>}
      {status === "empty" && <p className="game-news-status">情报线暂时安静——官号最近没有命中关键词的公告。</p>}
      {status === "ready" && !visibleItems.length && <p className="game-news-status">这个游戏暂时没有情报。</p>}

      <div className="game-news-rail" tabIndex={0} aria-label="游戏厂商新闻">
        {visibleItems.map((item) => (
          <button className="game-news-card" type="button" onClick={() => { setLightbox(null); setSelectedNews(item); }} aria-label={"阅读 " + item.title} key={item.id}>
            <span className={"game-news-cover " + item.coverTone}>
              <b>{item.versionMark}</b>
              <i>{GAME_NEWS_LABELS[item.category]}</i>
            </span>
            <span className="game-news-card-body">
              <span className="game-news-meta">
                <b>{item.sourceName}</b>
                <time>{item.publishedAt}</time>
              </span>
              <strong>{item.title}</strong>
              <small>{item.excerpt}</small>
            </span>
          </button>
        ))}
      </div>

      {selectedNews && (
        <div className="game-news-backdrop" role="presentation" onMouseDown={() => setSelectedNews(null)}>
          <section className="game-news-detail" role="dialog" aria-modal="true" aria-labelledby="game-news-detail-title" onMouseDown={(event) => event.stopPropagation()}>
            <div className={"game-news-detail-cover " + selectedNews.coverTone}>
              <span>GAME UPDATE</span>
              <b>{selectedNews.versionMark}</b>
            </div>
            <div className="game-news-detail-content">
              <div className="game-news-detail-head">
                <div>
                  <span>{selectedNews.sourceName} · {GAME_NEWS_LABELS[selectedNews.category]}</span>
                  <h2 id="game-news-detail-title">{selectedNews.title}</h2>
                </div>
                <button ref={detailCloseRef} type="button" onClick={() => setSelectedNews(null)} aria-label="关闭新闻详情">×</button>
              </div>
              <time>{selectedNews.publishedAt}</time>
              <div className="game-news-detail-copy">
                {selectedNews.content.map((paragraph) => <p key={paragraph}>{paragraph}</p>)}
                {selectedNews.media.length > 0 && (
                  <div className="game-news-detail-media">
                    {selectedNews.media.map((media) => (
                      // eslint-disable-next-line @next/next/no-img-element -- B 站图床外链，需 no-referrer 绕防盗链，不走 next/image
                      <img src={media.url + "@640w.webp"} alt={media.alt} loading="lazy" referrerPolicy="no-referrer" key={media.url}
                        className="game-news-thumb" role="button" tabIndex={0} title="点击看大图"
                        onClick={() => setLightbox(media.url)}
                        onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); setLightbox(media.url); } }} />
                    ))}
                  </div>
                )}
                {selectedNews.url && (
                  <a className="game-news-detail-source" href={selectedNews.url} target="_blank" rel="noreferrer">查看原动态 ↗</a>
                )}
                {selectedNews.links && selectedNews.links.length > 0 && (
                  <div className="game-news-detail-links">
                    <span>相关链接</span>
                    {selectedNews.links.map((link) => (
                      <a href={link} target="_blank" rel="noreferrer" key={link}>{new URL(link).hostname.replace(/^www\./, "")} ↗</a>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </section>
          {lightbox && (
            <div className="game-news-lightbox" role="dialog" aria-modal="true" aria-label="图片大图" onMouseDown={(event) => event.stopPropagation()} onClick={() => setLightbox(null)}>
              {/* eslint-disable-next-line @next/next/no-img-element -- 灯箱看原图，同样热链不走 next/image */}
              <img src={lightbox} alt="公告原图" referrerPolicy="no-referrer" onClick={(event) => event.stopPropagation()} />
              <button type="button" className="game-news-lightbox-close" aria-label="关闭大图" onClick={() => setLightbox(null)}>×</button>
            </div>
          )}
        </div>
      )}

    </section>
  );
}
function SignalGlobe() {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const clickCountRef = useRef(0);
  const resetTimerRef = useRef<number | null>(null);
  const [tapProgress, setTapProgress] = useState(0);
  const [sponsorsOpen, setSponsorsOpen] = useState(false);
  const sponsors: Array<{ name: string; note: string }> = [];

  const revealSponsors = () => {
    clickCountRef.current += 1;
    setTapProgress(clickCountRef.current);
    if (resetTimerRef.current !== null) window.clearTimeout(resetTimerRef.current);

    if (clickCountRef.current >= 3) {
      clickCountRef.current = 0;
      setTapProgress(0);
      setSponsorsOpen(true);
      return;
    }

    resetTimerRef.current = window.setTimeout(() => {
      clickCountRef.current = 0;
      setTapProgress(0);
    }, 1300);
  };

  useEffect(() => () => {
    if (resetTimerRef.current !== null) window.clearTimeout(resetTimerRef.current);
  }, []);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const context = canvas.getContext("2d");
    if (!context) return;

    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const landPoints: Array<{ lat: number; lon: number }> = [];
    const hash = (lat: number, lon: number) => Math.abs(Math.sin(lat * 12.9898 + lon * 78.233) * 43758.5453) % 1;
    const inside = (lat: number, lon: number) => {
      const ellipse = (centerLat: number, centerLon: number, latRadius: number, lonRadius: number) =>
        Math.pow((lat - centerLat) / latRadius, 2) + Math.pow((lon - centerLon) / lonRadius, 2) < 1;
      return (
        ellipse(48, -108, 30, 56) ||
        ellipse(12, -69, 35, 23) ||
        ellipse(51, 24, 18, 28) ||
        ellipse(46, 82, 31, 82) ||
        ellipse(8, 20, 39, 34) ||
        ellipse(-25, 134, 19, 30) ||
        ellipse(65, -42, 11, 20)
      );
    };

    for (let lat = -58; lat <= 72; lat += 5) {
      for (let lon = -175; lon <= 180; lon += 5) {
        if (inside(lat, lon) && hash(lat, lon) > 0.22) {
          landPoints.push({ lat: lat + (hash(lon, lat) - 0.5) * 2, lon });
        }
      }
    }

    const nodes = [
      { lat: 22, lon: -112, color: "#6ab7df" },
      { lat: -2, lon: 12, color: "#78cf83" },
      { lat: 35, lon: 68, color: "#e7ad72" },
      { lat: 8, lon: 113, color: "#babac0" },
      { lat: -28, lon: 74, color: "#babac0" },
      { lat: 47, lon: -72, color: "#babac0" },
    ];
    const links = [[0, 1], [0, 2], [1, 2], [1, 4], [2, 3], [0, 5]];
    let width = 0;
    let height = 0;
    let animationFrame = 0;
    let inView = false;

    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      const ratio = Math.min(window.devicePixelRatio || 1, 2);
      width = rect.width;
      height = rect.height;
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(height * ratio);
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
    };

    const observer = new ResizeObserver(resize);
    observer.observe(canvas);
    resize();

    const project = (lat: number, lon: number, yaw: number, radius: number, centerX: number, centerY: number) => {
      const phi = lat * Math.PI / 180;
      const lambda = (lon + yaw) * Math.PI / 180;
      return {
        x: centerX + radius * Math.cos(phi) * Math.sin(lambda),
        y: centerY - radius * Math.sin(phi),
        z: Math.cos(phi) * Math.cos(lambda),
      };
    };

    const drawCurve = (
      points: Array<{ lat: number; lon: number }>,
      yaw: number,
      radius: number,
      centerX: number,
      centerY: number,
    ) => {
      let drawing = false;
      context.beginPath();
      for (const point of points) {
        const projected = project(point.lat, point.lon, yaw, radius, centerX, centerY);
        if (projected.z <= 0) {
          drawing = false;
          continue;
        }
        if (!drawing) context.moveTo(projected.x, projected.y);
        else context.lineTo(projected.x, projected.y);
        drawing = true;
      }
      context.stroke();
    };

    const render = (time: number) => {
      context.clearRect(0, 0, width, height);
      const radius = Math.min(width * 0.34, height * 0.39);
      const centerX = width * 0.5;
      const centerY = height * 0.48;
      const yaw = reducedMotion ? 24 : 24 + time * 0.0026;

      context.save();
      context.strokeStyle = "rgba(88, 89, 94, 0.2)";
      context.lineWidth = 1;
      context.beginPath();
      context.ellipse(centerX, centerY + radius * 0.42, radius * 1.48, radius * 0.28, 0.08, 0, Math.PI * 2);
      context.stroke();

      context.beginPath();
      context.arc(centerX, centerY, radius, 0, Math.PI * 2);
      context.strokeStyle = "rgba(55, 56, 61, 0.58)";
      context.stroke();

      context.strokeStyle = "rgba(88, 89, 94, 0.15)";
      for (const lat of [-45, 0, 45]) {
        drawCurve(Array.from({ length: 73 }, (_, index) => ({ lat, lon: -180 + index * 5 })), yaw, radius, centerX, centerY);
      }
      for (const lon of [-120, -60, 0, 60, 120]) {
        drawCurve(Array.from({ length: 37 }, (_, index) => ({ lat: -90 + index * 5, lon })), yaw, radius, centerX, centerY);
      }

      context.fillStyle = "rgba(66, 67, 72, 0.66)";
      for (const point of landPoints) {
        const projected = project(point.lat, point.lon, yaw, radius, centerX, centerY);
        if (projected.z <= 0.05) continue;
        context.globalAlpha = Math.min(0.72, 0.28 + projected.z * 0.48);
        context.beginPath();
        context.arc(projected.x, projected.y, 1.05, 0, Math.PI * 2);
        context.fill();
      }
      context.globalAlpha = 1;

      const projectedNodes = nodes.map((node) => ({
        ...node,
        ...project(node.lat, node.lon, yaw, radius, centerX, centerY),
      }));

      context.lineWidth = 1;
      for (const [fromIndex, toIndex] of links) {
        const from = projectedNodes[fromIndex];
        const to = projectedNodes[toIndex];
        if (from.z <= 0 || to.z <= 0) continue;
        context.strokeStyle = "rgba(67, 68, 74, 0.52)";
        context.beginPath();
        context.moveTo(from.x, from.y);
        context.lineTo(to.x, to.y);
        context.stroke();

        if (!reducedMotion) {
          const progress = (time * 0.00022 + fromIndex * 0.19) % 1;
          context.fillStyle = "rgba(70, 135, 210, 0.85)";
          context.beginPath();
          context.arc(from.x + (to.x - from.x) * progress, from.y + (to.y - from.y) * progress, 1.7, 0, Math.PI * 2);
          context.fill();
        }
      }

      projectedNodes.forEach((node, index) => {
        if (node.z <= 0) return;
        const pulse = reducedMotion ? 0 : Math.sin(time * 0.003 + index) * 0.8;
        context.fillStyle = node.color;
        context.strokeStyle = "rgba(55, 56, 61, 0.72)";
        context.lineWidth = 1.2;
        context.beginPath();
        context.arc(node.x, node.y, (index < 3 ? 4.8 : 3.2) + pulse * 0.2, 0, Math.PI * 2);
        context.fill();
        context.stroke();
      });

      context.restore();
      if (!reducedMotion && inView && document.visibilityState === "visible") animationFrame = requestAnimationFrame(render);
    };

    const syncAnimation = () => {
      cancelAnimationFrame(animationFrame);
      if (inView && document.visibilityState === "visible") animationFrame = requestAnimationFrame(render);
    };
    const visibilityObserver = new IntersectionObserver(([entry]) => {
      inView = entry.isIntersecting;
      syncAnimation();
    });
    visibilityObserver.observe(canvas);
    document.addEventListener("visibilitychange", syncAnimation);
    return () => {
      observer.disconnect();
      visibilityObserver.disconnect();
      document.removeEventListener("visibilitychange", syncAnimation);
      cancelAnimationFrame(animationFrame);
    };
  }, []);

  return (
    <>
      <figure className="signal-globe">
        <button
          type="button"
          className="signal-globe-trigger"
          onClick={revealSponsors}
          aria-label="连续点击三次查看赞助商列表"
        >
          <canvas ref={canvasRef} aria-hidden="true" />
        </button>
        <figcaption>
          LOCAL SIGNAL ORBIT
          {tapProgress > 0 && (
            <span className="signal-unlock-progress" aria-hidden="true">
              {[1, 2, 3].map((step) => <i className={tapProgress >= step ? "active" : ""} key={step} />)}
            </span>
          )}
        </figcaption>
      </figure>

      {sponsorsOpen && (
        <div className="sponsor-backdrop" role="presentation" onMouseDown={() => setSponsorsOpen(false)}>
          <section className="sponsor-modal" role="dialog" aria-modal="true" aria-labelledby="sponsor-title" onMouseDown={(event) => event.stopPropagation()}>
            <div className="sponsor-head">
              <div>
                <span>ORBIT SUPPORTERS</span>
                <h2 id="sponsor-title">赞助商列表</h2>
              </div>
              <button type="button" onClick={() => setSponsorsOpen(false)} aria-label="关闭赞助商列表">×</button>
            </div>

            <div className="sponsor-list">
              {sponsors.length ? sponsors.map((sponsor, index) => (
                <article key={sponsor.name}>
                  <span>{String(index + 1).padStart(2, "0")}</span>
                  <div><strong>{sponsor.name}</strong><small>{sponsor.note}</small></div>
                </article>
              )) : (
                <div className="sponsor-empty">
                  <div className="sponsor-orbit-dots"><i /><i /><i /></div>
                  <strong>目前暂无公开赞助商</strong>
                  <p>名单将在获得明确署名信息后点亮，不会展示未经确认的名称。</p>
                </div>
              )}
            </div>
          </section>
        </div>
      )}
    </>
  );
}

const ANNUAL_CHAPTERS = ["序章", "直播", "节奏", "动态", "回声", "感谢"];

type AnnualReportMode = "classic" | "rewind" | "crt" | "rpg" | "film";
const ANNUAL_MODES: Array<[AnnualReportMode, string]> = [
  ["classic", "经典"],
  ["rewind", "倒带"],
  ["crt", "磁带"],
  ["rpg", "手账"],
  ["film", "胶片"],
];

function annualDuration(seconds: number) {
  if (seconds < 3600) return Math.round(seconds / 60) + " 分钟";
  return (seconds / 3600).toFixed(seconds >= 36000 ? 0 : 1) + " 小时";
}

function annualCoverage(report: AnnualReport) {
  if (!report.coverageStart) return "尚未收集到可统计的数据";
  const start = new Date(report.coverageStart).toLocaleDateString("zh-CN");
  const end = report.coverageEnd ? new Date(report.coverageEnd).toLocaleDateString("zh-CN") : "今天";
  return `数据覆盖 ${start} 至 ${end}`;
}

function AnimatedNumber({ value, suffix = "" }: { value: number; suffix?: string }) {
  const [display, setDisplay] = useState(0);

  useEffect(() => {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      const reducedFrame = requestAnimationFrame(() => setDisplay(value));
      return () => cancelAnimationFrame(reducedFrame);
    }
    const startedAt = performance.now();
    let frame = 0;
    const draw = (time: number) => {
      const progress = Math.min(1, (time - startedAt) / 900);
      const eased = 1 - Math.pow(1 - progress, 3);
      setDisplay(Math.round(value * eased));
      if (progress < 1) frame = requestAnimationFrame(draw);
    };
    frame = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(frame);
  }, [value]);

  return <>{display.toLocaleString("zh-CN")}{suffix}</>;
}

function AnnualReportExperience({
  year,
  availableYears,
  onYearChange,
  onClose,
}: {
  year: number;
  availableYears: number[];
  onYearChange: (year: number) => void;
  onClose: () => void;
}) {
  const [report, setReport] = useState<AnnualReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [chapter, setChapter] = useState(0);
  // 每次打开都从第一个版本看起，不记忆上次切到哪个
  const [mode, setMode] = useState<AnnualReportMode>("classic");
  const closeRef = useRef<HTMLButtonElement>(null);
  const wheelLockedUntilRef = useRef(0);
  const touchStartRef = useRef<number | null>(null);

  useEffect(() => {
    let cancelled = false;
    const resetFrame = requestAnimationFrame(() => {
      setLoading(true);
      setError("");
      setChapter(0);
    });
    void requestJson<AnnualReport>(`/api/annual-reports/${year}`)
      .then((next) => {
        if (!cancelled) setReport(next);
      })
      .catch((nextError) => {
        if (!cancelled) setError(nextError.message);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
      cancelAnimationFrame(resetFrame);
    };
  }, [year]);

  const changeMode = (next: AnnualReportMode) => {
    if (next === mode) return;
    setMode(next);
  };

  useEffect(() => {
    const previousOverflow = document.body.style.overflow;
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    document.body.style.overflow = "hidden";
    const focusTimer = window.setTimeout(() => closeRef.current?.focus(), 0);
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
      else if (event.key === "ArrowRight" || event.key === "ArrowDown" || event.key === " ") {
        if (mode === "classic") {
          event.preventDefault();
          setChapter((current) => Math.min(ANNUAL_CHAPTERS.length - 1, current + 1));
        }
      } else if (event.key === "ArrowLeft" || event.key === "ArrowUp") {
        if (mode === "classic") {
          event.preventDefault();
          setChapter((current) => Math.max(0, current - 1));
        }
      }
    };
    window.addEventListener("keydown", handleKey);
    return () => {
      window.clearTimeout(focusTimer);
      document.body.style.overflow = previousOverflow;
      window.removeEventListener("keydown", handleKey);
      previousFocus?.focus();
    };
  }, [mode, onClose]);

  const moveChapter = (direction: number) => {
    setChapter((current) => Math.max(0, Math.min(ANNUAL_CHAPTERS.length - 1, current + direction)));
  };

  return (
    <div className="annual-report-backdrop" role="presentation">
      <section
        className={`annual-report-shell annual-report-${mode}`}
        role="dialog"
        aria-modal="true"
        aria-labelledby="annual-report-title"
        onWheel={(event) => {
          if (mode !== "classic") return;
          if (Math.abs(event.deltaY) < 28 || Date.now() < wheelLockedUntilRef.current) return;
          wheelLockedUntilRef.current = Date.now() + 720;
          moveChapter(event.deltaY > 0 ? 1 : -1);
        }}
        onTouchStart={(event) => { touchStartRef.current = event.touches[0]?.clientX ?? null; }}
        onTouchEnd={(event) => {
          if (mode !== "classic") return;
          if (touchStartRef.current === null) return;
          const distance = (event.changedTouches[0]?.clientX ?? touchStartRef.current) - touchStartRef.current;
          touchStartRef.current = null;
          if (Math.abs(distance) > 54) moveChapter(distance < 0 ? 1 : -1);
        }}
      >
        <header className="annual-report-nav">
          <div className="annual-report-identity">
            <span id="annual-report-title">MONITORSUITE · YEAR IN REVIEW</span>
            <select value={year} onChange={(event) => onYearChange(Number(event.target.value))} aria-label="选择年度回响">
              {[...new Set(availableYears)].sort((left, right) => right - left).map((availableYear) => (
                <option value={availableYear} key={availableYear}>{availableYear}</option>
              ))}
            </select>
          </div>
          <div className="annual-report-mode" role="tablist" aria-label="年度回响版本">
            <a href={`/annual-story?year=${year}`} style={{ padding: "8px 12px", color: "#66889e", fontSize: 12, whiteSpace: "nowrap" }}>新版预览 ↗</a>
            {ANNUAL_MODES.map(([value, label]) => (
              <button type="button" role="tab" aria-selected={mode === value} className={mode === value ? "active" : ""} onClick={() => changeMode(value)} key={value}>{label}</button>
            ))}
          </div>
          <div className={`annual-report-progress${mode !== "classic" ? " rewind-hidden" : ""}`} aria-label="报告章节">
            {ANNUAL_CHAPTERS.map((label, index) => (
              <button
                type="button"
                className={chapter === index ? "active" : ""}
                onClick={() => setChapter(index)}
                aria-label={`前往${label}`}
                aria-current={chapter === index ? "step" : undefined}
                title={label}
                key={label}
              >
                <span />
              </button>
            ))}
          </div>
          <button ref={closeRef} className="annual-report-close" type="button" onClick={onClose} aria-label="关闭年度回响" title="关闭">×</button>
        </header>

        <div className={`annual-report-stage${mode !== "classic" ? " rewind-stage" : ""}`}>
          {loading && <div className="annual-report-loading"><span /><strong>正在整理 {year} 年的回声</strong></div>}
          {!loading && error && <div className="annual-report-error"><strong>年度回响暂时无法读取</strong><span>{error}</span></div>}
          {!loading && report && mode === "classic" && <AnnualReportChapter report={report} chapter={chapter} />}
          <Suspense fallback={<p className="service-detail" role="status">正在打开年度回响…</p>}>
          {!loading && report && mode === "rewind" && <AnnualRewind report={report} />}
          {!loading && report && mode === "crt" && <AnnualCrt report={report} />}
          {!loading && report && mode === "rpg" && <AnnualRpg report={report} availableYears={availableYears} onYearChange={onYearChange} />}
          {!loading && report && mode === "film" && <AnnualFilm report={report} />}
          </Suspense>
        </div>

        {mode === "classic" && <footer className="annual-report-controls">
          <button type="button" onClick={() => moveChapter(-1)} disabled={chapter === 0} aria-label="上一章节" title="上一章节">←</button>
          <span>{String(chapter + 1).padStart(2, "0")} / {String(ANNUAL_CHAPTERS.length).padStart(2, "0")}</span>
          <button type="button" onClick={() => moveChapter(1)} disabled={chapter === ANNUAL_CHAPTERS.length - 1} aria-label="下一章节" title="下一章节">→</button>
        </footer>}
      </section>
    </div>
  );
}

function AnnualReportChapter({ report, chapter }: { report: AnnualReport; chapter: number }) {
  const maxMonthActivity = Math.max(1, ...report.months.map((month) => month.sessions + month.dynamics));
  const maxSourceSeconds = Math.max(1, ...report.stats.sources.map((source) => source.liveSeconds));

  if (chapter === 0) {
    return (
      <article className="annual-chapter annual-cover" key={`cover-${report.year}`}>
        <div className="annual-orbit" aria-hidden="true"><i /><i /><i /><b /><b /><b /></div>
        <div className="annual-cover-copy">
          <span>{report.status === "draft" ? "记录进行中" : "年度档案已封存"}</span>
          <h2><b>{report.year}</b><em>年度回响</em></h2>
          <p>{report.summary}</p>
          <small>{annualCoverage(report)}</small>
        </div>
      </article>
    );
  }

  if (chapter === 1) {
    return (
      <article className="annual-chapter annual-live" key={`live-${report.year}`}>
        <div className="annual-chapter-heading"><span>01 · LIVE PULSE</span><h2><span>这一年</span><span>现场被点亮了多少次</span></h2></div>
        <div className="annual-live-metrics">
          <div><strong><AnimatedNumber value={report.stats.liveSessions} /></strong><span>次开播</span></div>
          <div><strong>{annualDuration(report.stats.totalLiveSeconds)}</strong><span>累计时长</span></div>
          <div><strong><AnimatedNumber value={report.stats.activeDays} suffix=" 天" /></strong><span>活跃日期</span></div>
          <div><strong><AnimatedNumber value={report.stats.longestStreak} suffix=" 天" /></strong><span>最长连续</span></div>
        </div>
        <div className="annual-source-flow">
          {report.stats.sources.map((source) => (
            <div key={source.sourceId}>
              <span>{source.sourceName}</span>
              <i><b style={{ width: `${Math.max(3, source.liveSeconds / maxSourceSeconds * 100)}%` }} /></i>
              <strong>{source.sessions} 次 · {annualDuration(source.liveSeconds)}</strong>
            </div>
          ))}
          {!report.stats.sources.length && <p>等待第一场直播信号抵达。</p>}
        </div>
      </article>
    );
  }

  if (chapter === 2) {
    return (
      <article className="annual-chapter annual-rhythm" key={`rhythm-${report.year}`}>
        <div className="annual-chapter-heading"><span>02 · YEARLY RHYTHM</span><h2><span>时间留下了</span><span>自己的节奏</span></h2></div>
        <div className="annual-month-ribbon">
          {report.months.map((month) => {
            const activity = month.sessions + month.dynamics;
            return (
              <div title={`${month.month}月 · ${month.sessions} 次开播 · ${month.dynamics} 条动态`} key={month.month}>
                <i style={{ height: `${12 + activity / maxMonthActivity * 88}%` }} />
                <span>{month.month}月</span>
              </div>
            );
          })}
        </div>
        <div className="annual-rhythm-notes">
          <p><span>最活跃月份</span><strong>{report.stats.busiestMonth ? `${report.stats.busiestMonth} 月` : "等待点亮"}</strong></p>
          <p><span>最活跃日期</span><strong>{report.stats.busiestDay || "等待点亮"}</strong></p>
          <p><span>最长单场</span><strong>{report.stats.longestSession ? annualDuration(report.stats.longestSession.seconds) : "等待记录"}</strong></p>
        </div>
      </article>
    );
  }

  if (chapter === 3) {
    return (
      <article className="annual-chapter annual-dynamics" key={`dynamic-${report.year}`}>
        <div className="annual-chapter-heading"><span>03 · DYNAMIC CONSTELLATION</span><h2><span>动态在这一年</span><span>连成星图</span></h2></div>
        <div className="annual-dynamic-summary">
          <div><strong><AnimatedNumber value={report.stats.dynamicCount} /></strong><span>条动态</span></div>
          <div><strong><AnimatedNumber value={report.stats.dynamicActiveDays} /></strong><span>个活跃日期</span></div>
          <div><strong>{report.stats.topDynamicAuthor?.name || "等待记录"}</strong><span>主要作者</span></div>
        </div>
        <div className="annual-highlight-list">
          {report.highlights.map((highlight, index) => (
            <a href={highlight.url || undefined} target={highlight.url ? "_blank" : undefined} rel="noreferrer" key={highlight.id}>
              <span>{String(index + 1).padStart(2, "0")}</span>
              <div><strong>{highlight.title}</strong><small>{highlight.sourceName} · {new Date(highlight.timestamp).toLocaleDateString("zh-CN")}</small></div>
              <i>↗</i>
            </a>
          ))}
          {!report.highlights.length && <p>今年的第一条动态会在这里成为星点。</p>}
        </div>
      </article>
    );
  }

  if (chapter === 4) {
    return (
    <article className="annual-chapter annual-finale" key={`finale-${report.year}`}>
      <div className="annual-finale-line" aria-hidden="true"><i /><i /><i /></div>
      <span>04 · THE ECHO REMAINS</span>
      <h2>{report.stats.liveSessions || report.stats.dynamicCount ? "这一年的信号，已经留下回程。" : "安静，也是一种被认真保存的现场。"}</h2>
      <p>{report.summary}</p>
      <small>{annualCoverage(report)} · {report.status === "draft" ? "数据仍会继续更新" : "报告已封存"}</small>
    </article>
    );
  }

  const thankYou = buildAnnualThankYou(report);
  return (
    <article className="annual-chapter annual-letter" key={`letter-${report.year}`}>
      <div className="annual-letter-year" aria-hidden="true">{report.year}</div>
      <div className="annual-letter-copy">
        <span>05 · A LETTER AFTER THE LIGHTS</span>
        <h2>{thankYou.greeting}</h2>
        {thankYou.paragraphs.map((paragraph) => <p key={paragraph}>{paragraph}</p>)}
        <footer><span>谢谢你来过</span><strong>{thankYou.signature}</strong><small>根据本地年度记录生成 · {annualCoverage(report)}</small></footer>
      </div>
    </article>
  );
}

function LiveActivity({
  state,
  events,
  configs,
  annualIndex,
  onOpenAnnual,
}: {
  state: MonitorState;
  events: TimelineEvent[];
  configs: Record<string, ConfigService>;
  annualIndex: AnnualReportIndex | null;
  onOpenAnnual: (year: number) => void;
}) {
  const { data: history, failed: historyFailed } = useLiveHistory(apiUrl("/api/activity/history"));
  const [activityView, setActivityView] = useState<"daily" | "weekly" | "total" | "hours" | "overview">("daily");
  const [historyOpen, setHistoryOpen] = useState(false);
  const [historyFilter, setHistoryFilter] = useState({ service: "all", type: "all", keyword: "" });
  const [selectedActivityEvent, setSelectedActivityEvent] = useState<TimelineEvent | null>(null);
  const [dayDetail, setDayDetail] = useState<{ label: string; events: TimelineEvent[] } | null>(null);
  // Older Bilibili sessions often store only the room ID.
  const nameByRoom = useMemo(() => {
    const map: Record<string, string> = {};
    (configs?.bili_live?.targets || []).forEach((target) => {
      const name = String(target.data?.streamerName || target.title || "").trim();
      if (name) map[String(target.key)] = name;
    });
    return map;
  }, [configs]);

  // 全局累积表情字典：新事件带来的映射也能让老事件里的同名占位符恢复成表情
  const emoteDict = useMemo(() => {
    const dict: Record<string, string> = {};
    for (const event of events) {
      if (event.emotes) Object.assign(dict, event.emotes);
    }
    return dict;
  }, [events]);

  const combinedDays = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const session of history?.sessions || []) {
      const key = shanghaiDay(session.startedAt);
      counts[key] = (counts[key] || 0) + 1;
    }
    return counts;
  }, [history]);

  useEffect(() => {
    const handleKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      if (selectedActivityEvent) setSelectedActivityEvent(null);
      else if (historyOpen) setHistoryOpen(false);
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [historyOpen, selectedActivityEvent]);

  const sessions = history?.sessions || [];
  const active = sessions.filter((session) => !session.endedAt && !session.incomplete && !session.round);
  const activeSources = [...new Set(active.map((session) => liveSessionIdentity(session, nameByRoom).name))];
  const activeCount = active.length;
  const heatDays = useMemo(() => historyDays(history?.firstDay || "", history?.lastDay || "", combinedDays),
    [history?.firstDay, history?.lastDay, combinedDays]);
  const weeks = Math.ceil(heatDays.length / 7);
  const months = useMemo(() => [...new Set(heatDays.map((day) => day.key.slice(0, 7)))], [heatDays]);
  const activityCells = useMemo(() => {
    if (activityView === "weekly") {
      return Array.from({ length: weeks }, (_, week) => {
        const days = heatDays.slice(week * 7, week * 7 + 7);
        const count = days.reduce((sum, day) => sum + day.count, 0);
        const first = days[0]?.key || "";
        const last = days[days.length - 1]?.key || "";
        return { key: "week-" + week, count, tooltip: first + " 至 " + last + " · " + count + " 次开播" };
      });
    }

    if (activityView === "total") {
      return months.map((prefix) => {
        const count = Object.entries(combinedDays).reduce((sum, [day, value]) => day.startsWith(prefix) ? sum + value : sum, 0);
        return { key: prefix, count, tooltip: prefix.replace("-", "年") + "月 · " + count + " 次开播" };
      });
    }

    return heatDays.map((day) => ({
      ...day,
      tooltip: day.key.replace(/^(\d{4})-(\d{2})-(\d{2})$/, "$1年$2月$3日") + " · " + day.count + " 次开播",
    }));
  }, [activityView, heatDays, combinedDays, months, weeks]);
  const historyEvents = [
    ...events.filter((event) => event.type === "dynamic"),
    ...sessions.flatMap<TimelineEvent>((item) => {
      const { name, source, roomDetail } = liveSessionIdentity(item, nameByRoom);
      const description = item.title ? item.title + "\n" : "";
      const start = new Date(item.startedAt).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai" });
      const end = item.endedAt
        ? new Date(item.endedAt).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai" })
        : item.round ? "已转为轮播" : item.incomplete ? "未记录到下播时间" : "进行中";
      const event = {
        id: item.id, sourceId: item.sourceId, sourceName: source, url: item.url || "",
        detail: roomDetail + description + "开始：" + start + "\n结束：" + end,
      };
      const opening: TimelineEvent = {
        ...event, type: "live_start", title: name + " 开播" + (item.manual ? "（补录）" : ""),
        timestamp: item.startedAt,
      };
      return item.endedAt ? [opening, {
        ...event, id: item.id + ":end", type: "live_end", title: name + " 下播", timestamp: item.endedAt,
      }] : [opening];
    }),
  ].sort((a, b) => Date.parse(b.timestamp) - Date.parse(a.timestamp));
  // 历史弹窗的筛选：服务下拉项从实际出现过的事件里收集，不写死。
  const historyServices = historyEvents.reduce<Array<{ id: string; name: string }>>((list, event) => {
    if (!list.some((item) => item.id === event.sourceId)) list.push({ id: event.sourceId, name: event.sourceName || event.sourceId });
    return list;
  }, []);
  const historyKeyword = historyFilter.keyword.trim().toLowerCase();
  const filteredHistoryEvents = historyEvents.filter((event) => {
    if (historyFilter.service !== "all" && event.sourceId !== historyFilter.service) return false;
    if (historyFilter.type !== "all" && event.type !== historyFilter.type) return false;
    if (historyKeyword && !(event.title + "\n" + event.detail + "\n" + event.sourceName).toLowerCase().includes(historyKeyword)) return false;
    return true;
  });
  // 导出当前筛选结果为 CSV（带 BOM，Excel 直接打开不乱码）。
  const exportHistoryCsv = () => {
    const rows = [
      ["时间", "类型", "服务", "标题", "详情", "链接", "发布时间", "发现时间", "入队时间", "飞书送达时间", "发现延迟(秒)", "处理入队(秒)", "飞书投递(秒)", "总耗时(秒)"],
      ...filteredHistoryEvents.map((event) => [
        new Date(event.timestamp).toLocaleString("zh-CN", { hour12: false }),
        activityTypeLabel(event.type),
        event.sourceName,
        event.title,
        event.detail,
        event.url || "",
        event.deliveryTrace?.publishedAt || "",
        event.deliveryTrace?.detectedAt || "",
        event.deliveryTrace?.queuedAt || "",
        event.deliveryTrace?.deliveredAt || "",
        event.deliveryTrace?.detectionSeconds ?? "",
        event.deliveryTrace?.queueSeconds ?? "",
        event.deliveryTrace?.deliverySeconds ?? "",
        event.deliveryTrace?.totalSeconds ?? "",
      ]),
    ];
    const csv = "\uFEFF" + rows.map((row) => row.map((cell) => '"' + String(cell).replace(/"/g, '""') + '"').join(",")).join("\r\n");
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
    link.download = "事件时间线-" + shanghaiDay(new Date()).replace(/-/g, "") + ".csv";
    link.click();
    URL.revokeObjectURL(link.href);
  };
  const recentEvents = historyEvents.slice(0, 3);
  const hasActiveActivity = activeCount > 0;
  const recordedEventCount = historyEvents.length;
  const totalSeconds = sessions.reduce((sum, item) => sum + Math.max(0, (Date.parse(item.endedAt || ((item.incomplete || item.round) ? item.startedAt : state.timestamp || new Date().toISOString())) - Date.parse(item.startedAt)) / 1000), 0);
  let currentStreak = 0;
  for (let index = heatDays.length - 1; index >= 0 && heatDays[index].count; index -= 1) currentStreak += 1;
  let longestStreak = 0;
  let rolling = 0;
  heatDays.forEach((day) => { rolling = day.count ? rolling + 1 : 0; longestStreak = Math.max(longestStreak, rolling); });
  const duration = totalSeconds < 3600 ? Math.round(totalSeconds / 60) + " 分钟" : (totalSeconds / 3600).toFixed(1) + " 小时";
  // 24 小时时段分布：每场按开播起始时刻（上海时区）落进对应柱子，回答“她几点最爱开播”。
  const hourCounts = Array.from({ length: 24 }, () => 0);
  sessions.forEach((item) => {
    const hour = shanghaiHour(item.startedAt);
    if (hour >= 0 && hour < 24) hourCounts[hour] += 1;
  });
  const maxHourCount = Math.max(...hourCounts);
  const peakHour = maxHourCount > 0 ? hourCounts.indexOf(maxHourCount) : -1;

  // Double-clicking a heatmap cell drills into that day/week/month's actual events.
  const openCellDetail = (cell: { key: string; count: number; tooltip: string }) => {
    let matched: TimelineEvent[] = [];
    if (activityView === "daily") {
      matched = historyEvents.filter((event) => shanghaiDay(event.timestamp || "") === cell.key);
    } else if (activityView === "total") {
      matched = historyEvents.filter((event) => shanghaiDay(event.timestamp || "").slice(0, 7) === cell.key);
    } else if (activityView === "weekly") {
      const week = Number(cell.key.replace("week-", ""));
      const daySet = new Set(heatDays.slice(week * 7, week * 7 + 7).map((day) => day.key));
      matched = historyEvents.filter((event) => daySet.has(shanghaiDay(event.timestamp || "")));
    }
    setDayDetail({ label: cell.tooltip, events: matched });
  };

  return (
    <section className="content-section activity-section" id="activity">
      <div className="activity-profile">
        <div>
          <h2>开播记录</h2>
        </div>
        <button
          className="annual-report-entry"
          type="button"
          onClick={() => onOpenAnnual(annualIndex?.currentYear || new Date().getFullYear())}
        >
          <span>YEAR IN REVIEW</span>
          <strong>年度回响 · {annualIndex?.currentYear || new Date().getFullYear()}</strong>
          <i>{annualIndex ? "进入年度档案" : "正在整理"}</i>
        </button>
      </div>
      <div className="activity-heatmap-card">
        <div className="activity-card-head">
          <div>
            <span className="activity-map-eyebrow">ACTIVITY MAP</span>
            <strong>{activityView === "overview" ? "开播数据概览" : activityView === "hours" ? "24 小时开播时段" : "年度开播脉冲"}</strong>
            <span>{activityView === "overview" ? "四项核心数据汇总" : activityView === "hours" ? "每一场按开播时刻落进 24 根柱子" : activeCount > 0 ? activeSources.join(" · ") + (activeCount > 1 ? ` · ${activeCount} 路正在开播` : " 正在开播") : "每日开播信号会在这里逐格点亮"}</span>
          </div>
          <div className="activity-tabs" role="tablist" aria-label="开播记录范围">
            <button type="button" className={activityView === "daily" ? "active" : ""} onClick={() => setActivityView("daily")}>每日</button>
            <button type="button" className={activityView === "weekly" ? "active" : ""} onClick={() => setActivityView("weekly")}>每周</button>
            <button type="button" className={activityView === "total" ? "active" : ""} onClick={() => setActivityView("total")}>累计</button>
            <button type="button" className={activityView === "hours" ? "active" : ""} onClick={() => setActivityView("hours")}>时段</button>
            <button type="button" className={activityView === "overview" ? "active" : ""} onClick={() => setActivityView("overview")}>概览</button>
          </div>
        </div>
        {!history && <p className="heatmap-caption" role="status">{historyFailed ? "开播记录暂时无法读取，正在重试" : "正在读取近一年的开播记录…"}</p>}
        {historyFailed && history && <p className="heatmap-caption" role="status">更新失败，当前显示上次读取的记录</p>}
        <div className={"heatmap-scroll" + (activityView === "overview" || activityView === "hours" ? " overview" : "")}>
          {activityView === "overview" ? (
            <div className="activity-overview-grid">
              <div><strong>{sessions.length}</strong><span>累计开播</span></div>
              <div><strong>{duration}</strong><span>累计时长</span></div>
              <div><strong>{currentStreak} 天</strong><span>当前连续</span></div>
              <div><strong>{longestStreak} 天</strong><span>最长连续</span></div>
            </div>
          ) : activityView === "hours" ? (
            <>
              <div className="hour-chart" role="img" aria-label="24 小时开播时段分布">
                {hourCounts.map((count, hour) => (
                  <div className="hour-col" key={hour}>
                    <div className="hour-track">
                      <span
                        className={"hour-bar" + (count > 0 && count === maxHourCount ? " peak" : "")}
                        style={{ height: maxHourCount ? Math.max(4, Math.round((count / maxHourCount) * 100)) + "%" : "4%" }}
                        data-tooltip={hour + ":00 – " + hour + ":59 · " + count + " 次开播"}
                        tabIndex={0}
                      />
                    </div>
                    <small>{hour % 3 === 0 ? hour : ""}</small>
                  </div>
                ))}
              </div>
              <p className="heatmap-caption">
                {peakHour >= 0
                  ? "按开播起始时刻统计（上海时区）· 她最爱在 " + peakHour + " 点开播，已有 " + maxHourCount + " 次"
                  : "还没有可统计的开播场次，第一场结束后这里会亮起来"}
              </p>
            </>
          ) : (
            <>
              <div className={"heatmap heatmap-" + activityView} style={{ gridTemplateColumns: weeks ? "repeat(" + (activityView === "total" ? months.length : weeks) + ", minmax(0, 1fr))" : undefined }}>
                {activityCells.map((cell, index) => {
                  const column = activityView === "daily" ? Math.floor(index / 7) : index;
                  const columnCount = activityView === "daily" || activityView === "weekly" ? weeks : months.length;
                  const edgeClass = column < 4 ? " edge-start" : column >= columnCount - 4 ? " edge-end" : "";
                  return (
                  <span
                    className={"heat-cell level-" + Math.min(4, cell.count) + edgeClass}
                    key={cell.key}
                    data-tooltip={cell.tooltip}
                    tabIndex={0}
                    role="button"
                    onDoubleClick={() => openCellDetail(cell)}
                    onKeyDown={(event) => { if (event.key === "Enter") openCellDetail(cell); }}
                  />
                  );
                })}
              </div>
              {activityView === "daily" && weeks > 0 && <div className="heatmap-months" style={{ gridTemplateColumns: "repeat(" + weeks + ", 1fr)" }}>
                {heatDays.flatMap((day, index) => {
                  if (!day.key.endsWith("-01")) return [];
                  return [<span key={day.key} style={{ gridColumn: (Math.floor(index / 7) + 1) + " / span 1", whiteSpace: "nowrap" }}>{Number(day.key.slice(5, 7))}月</span>];
                })}
              </div>}
              {activityView === "weekly" && <p className="heatmap-caption">最近一年 · 每格最多 7 天</p>}
              {activityView === "total" && months.length > 0 && <div className="heatmap-months" style={{ gridTemplateColumns: "repeat(" + months.length + ", 1fr)" }}>
                {months.map((month) => <span key={month}>{Number(month.slice(5))}月</span>)}
              </div>}
            </>
          )}
        </div>
      </div>
      <div className="activity-insights">
        <div className={"activity-insight-state" + (hasActiveActivity ? " active" : "")}>
          <p className="eyebrow">ACTIVITY INSIGHT</p>
          <h3>{hasActiveActivity ? "现场正在躁动" : "现场保持安静"}</h3>
          <span>{hasActiveActivity && activeSources.length ? activeSources.join(" · ") + (activeCount > 1 ? ` · ${activeCount} 路正在进行` : " 正在进行") + " · " : ""}{recordedEventCount} 个事件已记录在本机。</span>
        </div>
        <div
          className="activity-record-list activity-record-stream"
          onDoubleClick={(event) => {
            if ((event.target as HTMLElement).closest("button")) return;
            setHistoryOpen(true);
          }}
          onKeyDown={(event) => {
            if ((event.key === "Enter" || event.key === " ") && !(event.target as HTMLElement).closest("button")) {
              event.preventDefault();
              setHistoryOpen(true);
            }
          }}
          role="button"
          tabIndex={0}
          title="双击空白处查看全部历史"
        >
          <div className="activity-record-head"><span>EVENT HISTORY</span><strong>最近活动</strong></div>
          {recentEvents.map((event) => <ActivityRecordRow event={event} key={event.id} onSelect={setSelectedActivityEvent} nameByRoom={nameByRoom} emotes={emoteDict} />)}
          {!historyEvents.length && <p className="activity-record-empty">第一条开播或动态记录会显示在这里。</p>}
        </div>
      </div>

      {historyOpen && (
        <div className="activity-dialog-backdrop" role="presentation" onMouseDown={() => setHistoryOpen(false)}>
          <section className="activity-history-modal has-filter" role="dialog" aria-modal="true" aria-labelledby="activity-history-title" onMouseDown={(event) => event.stopPropagation()}>
            <div className="activity-dialog-head">
              <div><span>EVENT HISTORY</span><h2 id="activity-history-title">全部动态与开播记录</h2></div>
              <button type="button" onClick={() => setHistoryOpen(false)} aria-label="关闭全部历史">×</button>
            </div>
            <div className="activity-filter-bar">
              <select
                value={historyFilter.service}
                onChange={(event) => setHistoryFilter((current) => ({ ...current, service: event.target.value }))}
                aria-label="按服务筛选"
              >
                <option value="all">全部服务</option>
                {historyServices.map((service) => <option key={service.id} value={service.id}>{service.name}</option>)}
              </select>
              <select
                value={historyFilter.type}
                onChange={(event) => setHistoryFilter((current) => ({ ...current, type: event.target.value }))}
                aria-label="按类型筛选"
              >
                <option value="all">全部类型</option>
                <option value="live_start">开始直播</option>
                <option value="live_end">结束直播</option>
                <option value="dynamic">动态</option>
              </select>
              <input
                type="search"
                value={historyFilter.keyword}
                onChange={(event) => setHistoryFilter((current) => ({ ...current, keyword: event.target.value }))}
                placeholder="搜标题 / 内容关键字…"
                aria-label="关键字筛选"
              />
              <span className="activity-filter-count">{filteredHistoryEvents.length} 条</span>
              <button type="button" className="activity-filter-export" onClick={exportHistoryCsv} disabled={!filteredHistoryEvents.length}>导出 CSV</button>
            </div>
            <div className="activity-history-list">
              {filteredHistoryEvents.map((event) => <ActivityRecordRow event={event} key={event.id} onSelect={setSelectedActivityEvent} nameByRoom={nameByRoom} emotes={emoteDict} />)}
              {!historyEvents.length && <p className="activity-record-empty">还没有可显示的历史事件。</p>}
              {historyEvents.length > 0 && !filteredHistoryEvents.length && <p className="activity-record-empty">没有匹配当前筛选条件的事件。</p>}
            </div>
          </section>
        </div>
      )}

      {dayDetail && (
        <div className="activity-dialog-backdrop" role="presentation" onMouseDown={() => setDayDetail(null)}>
          <section className="activity-history-modal" role="dialog" aria-modal="true" aria-labelledby="day-detail-title" onMouseDown={(event) => event.stopPropagation()}>
            <div className="activity-dialog-head">
              <div><span>DAY DETAIL</span><h2 id="day-detail-title">{dayDetail.label}</h2></div>
              <button type="button" onClick={() => setDayDetail(null)} aria-label="关闭当天明细">×</button>
            </div>
            <div className="activity-history-list">
              {dayDetail.events.map((event) => <ActivityRecordRow event={event} key={event.id} onSelect={setSelectedActivityEvent} nameByRoom={nameByRoom} emotes={emoteDict} />)}
              {!dayDetail.events.length && <p className="activity-record-empty">这一天没有更详细的记录。</p>}
            </div>
          </section>
        </div>
      )}

      {selectedActivityEvent && (
        <div className="activity-dialog-backdrop activity-event-backdrop" role="presentation" onMouseDown={() => setSelectedActivityEvent(null)}>
          <section className="activity-event-modal" role="dialog" aria-modal="true" aria-labelledby="activity-event-title" onMouseDown={(event) => event.stopPropagation()}>
            <div className="activity-dialog-head">
              <div><span>{activityTypeLabel(selectedActivityEvent.type)} · {selectedActivityEvent.sourceName}</span><h2 id="activity-event-title"><EmoteText text={selectedActivityEvent.title} emotes={{ ...emoteDict, ...selectedActivityEvent.emotes }} /></h2></div>
              <button type="button" onClick={() => setSelectedActivityEvent(null)} aria-label="关闭事件详情">×</button>
            </div>
            <time className="activity-event-time">{new Date(selectedActivityEvent.timestamp).toLocaleString("zh-CN")}</time>
            <p className="activity-event-copy">{selectedActivityEvent.detail ? <EmoteText text={selectedActivityEvent.detail} emotes={{ ...emoteDict, ...selectedActivityEvent.emotes }} /> : "该事件没有附加说明。"}</p>
            {selectedActivityEvent.type === "dynamic" && selectedActivityEvent.deliveryTrace && <DeliveryTracePanel trace={selectedActivityEvent.deliveryTrace} />}
            {selectedActivityEvent.url && <a className="activity-event-link" href={selectedActivityEvent.url} target="_blank" rel="noreferrer">打开原内容 ↗</a>}
          </section>
        </div>
      )}
    </section>
  );
}

function activityTypeLabel(type: TimelineEventType) {
  if (type === "dynamic") return "动态";
  if (type === "live_start") return "开始直播";
  if (type === "live_end") return "结束直播";
  return "事件";
}

function firstGlyph(text: string): string {
  const trimmed = String(text || "").trim();
  if (!trimmed) return "";
  const ch = Array.from(trimmed)[0];
  return /[a-z]/i.test(ch) ? ch.toUpperCase() : ch;
}

// The activity badge used to show 开/止/动 for every row, so multiple streamers
// looked identical. Derive a per-source initial instead: prefer the anchor name
// (from the title / dynamic author), then fall back to the room-number's first
// digit. The badge colour still encodes start / end / dynamic.
function recordInitial(event: TimelineEvent, nameByRoom?: Record<string, string>): string {
  const nameMatch = String(event.title || "").match(/^(.+?)\s*(?:开播了|下播了)$/);
  if (nameMatch?.[1]) return firstGlyph(nameMatch[1]);
  const roomMatch = (String(event.detail || "") + " " + String(event.title || "")).match(/房间\s*(\d+)/);
  if (roomMatch && nameByRoom?.[roomMatch[1]]) return firstGlyph(nameByRoom[roomMatch[1]]);
  const generic = ["B站直播", "抖音直播", "B站动态"];
  if (event.type === "dynamic" && event.sourceName && !generic.includes(event.sourceName)) {
    return firstGlyph(event.sourceName);
  }
  if (roomMatch) return roomMatch[1][0];
  return firstGlyph(event.sourceName || event.title) || "•";
}

function ActivityRecordRow({ event, onSelect, nameByRoom, emotes }: { event: TimelineEvent; onSelect: (event: TimelineEvent) => void; nameByRoom?: Record<string, string>; emotes?: Record<string, string> }) {
  return (
    <button
      className="activity-record-item activity-record-button"
      type="button"
      onClick={() => onSelect(event)}
      onDoubleClick={(clickEvent) => clickEvent.stopPropagation()}
      title="查看完整记录"
    >
      <span className={"activity-record-mark " + event.type} aria-label={activityTypeLabel(event.type)}>{recordInitial(event, nameByRoom)}</span>
      <span className="activity-record-copy"><strong><EmoteText text={event.title} emotes={{ ...emotes, ...event.emotes }} /></strong><small>{event.detail ? <EmoteText text={event.detail} emotes={{ ...emotes, ...event.emotes }} /> : event.sourceName}</small></span>
      <time>{formatEventTime(event.timestamp)}</time>
    </button>
  );
}

function formatLatency(seconds: number | null): string {
  if (seconds === null || !Number.isFinite(seconds)) return "未记录";
  const rounded = Math.max(0, Math.round(seconds));
  if (rounded < 60) return rounded + " 秒";
  if (rounded < 3600) return Math.floor(rounded / 60) + " 分 " + (rounded % 60) + " 秒";
  return Math.floor(rounded / 3600) + " 小时 " + Math.floor((rounded % 3600) / 60) + " 分";
}

function traceClock(value: string | null): string {
  if (!value) return "未记录";
  return new Date(value).toLocaleTimeString("zh-CN", { hour12: false });
}

function DeliveryTracePanel({ trace }: { trace: NonNullable<TimelineEvent["deliveryTrace"]> }) {
  const stages = [
    { label: "动态发布", time: trace.publishedAt, elapsed: null },
    { label: "脚本发现", time: trace.detectedAt, elapsed: trace.detectionSeconds },
    { label: "进入队列", time: trace.queuedAt, elapsed: trace.queueSeconds },
    { label: trace.deliveredAt ? "飞书送达" : "等待送达", time: trace.deliveredAt, elapsed: trace.deliverySeconds },
  ];
  return (
    <section className="activity-delivery-trace" aria-label="动态通知投递轨迹">
      <div className="activity-delivery-head">
        <span>DELIVERY TRACE</span>
        <strong>{trace.deliveredAt ? "链路已完成" : "通知仍在队列中"}</strong>
      </div>
      <div className="activity-delivery-stages">
        {stages.map((stage, index) => (
          <div className="activity-delivery-stage" key={stage.label}>
            <i aria-hidden="true" />
            <small>{stage.label}</small>
            <strong>{traceClock(stage.time)}</strong>
            <em>{index === 0 ? "起点" : "+ " + formatLatency(stage.elapsed)}</em>
          </div>
        ))}
      </div>
      <p>总耗时 {formatLatency(trace.totalSeconds)}{trace.attempts ? ` · 重试 ${trace.attempts} 次` : ""}</p>
    </section>
  );
}
function PlatformMark({ serviceId }: { serviceId?: string }) {
  if (serviceId === "twitch_live") {
    return <span className="platform-mark twitch" aria-hidden="true"><strong>T</strong></span>;
  }
  if (serviceId === "douyin_live") {
    return (
      <span className="platform-mark douyin" aria-hidden="true">
        <svg viewBox="0 0 24 24">
          <path d="M14.5 5.2v9.2a3.8 3.8 0 1 1-2.4-3.5V3.8c1.2 2.5 3 4 5.7 4.3" />
        </svg>
      </span>
    );
  }

  return (
    <span className="platform-mark bilibili" aria-hidden="true">
      <svg viewBox="0 0 24 24">
        <path d="m8 4 4 3 4-3" />
        <rect x="3.5" y="7" width="17" height="12.5" rx="3.2" />
        <path d="M8.5 12v2.4M15.5 12v2.4" />
      </svg>
    </span>
  );
}

function configTargetView(serviceId: string, target: Target) {
  const note = String(target.data.note || "").trim();
  const noteSummary = note ? note.replace(/\s+/g, " ").slice(0, 28) + (note.replace(/\s+/g, " ").length > 28 ? "…" : "") : "";
  if (serviceId === "bili_dynamic") {
    const uid = String(target.data.mid || target.key);
    const level = String(target.data.level || "");
    const title = String(target.data.name || target.title || "未命名用户");
    return {
      mark: title.slice(0, 1),
      title,
      subtitle: "B站动态 · UID " + uid + (level ? " · " + level : "") + (noteSummary ? " · " + noteSummary : ""),
    };
  }

  if (serviceId === "bili_live") {
    const roomId = String(target.data.roomId || target.key);
    const noAutoOpen = Boolean(target.data.noAutoOpen);
    const title = String(target.data.streamerName || "直播间 " + roomId);
    return {
      mark: title.slice(0, 1),
      title,
      subtitle: "B站直播 · 房间号 " + roomId + " · " + (noAutoOpen ? "不自动打开" : "跟随全局打开设置") + (noteSummary ? " · " + noteSummary : ""),
    };
  }

  if (serviceId === "twitch_live") {
    const login = String(target.data.login || target.key);
    const title = String(target.data.displayName || target.title || login);
    return {
      mark: "T",
      title,
      subtitle: "Twitch直播 · @" + login + (target.data.record === false ? " · 不录制" : " · 开播自动录制") + (noteSummary ? " · " + noteSummary : ""),
    };
  }

  const raw = String(target.data.url || "");
  const roomId = raw.match(/live\.douyin\.com\/([^,\s/?]+)/)?.[1] || "";
  const streamer = String(target.data.streamerName || raw.match(/主播[:：]\s*([^,]+)/)?.[1]?.trim() || "");
  const title = streamer || "主播";
  return {
    mark: title.slice(0, 1),
    title,
    subtitle: "抖音直播" + (roomId ? " · 房间号 " + roomId : " · " + target.title) + (noteSummary ? " · " + noteSummary : ""),
  };
}
function ConfigPanel({
  service,
  form,
  onEdit,
  onRemove,
  needsRestart = false,
  restarting = false,
  onRestart,
}: {
  service?: ConfigService;
  form: ReactNode;
  onEdit: (key: string, target: Record<string, unknown>) => void;
  onRemove: (key: string) => void;
  needsRestart?: boolean;
  restarting?: boolean;
  onRestart?: () => void;
}) {
  const [editorOpen, setEditorOpen] = useState(false);
  const [selectedTarget, setSelectedTarget] = useState<Target | null>(null);
  const editorTitleId = "config-editor-" + (service?.id || "loading");

  return (
    <>
      <article className={`config-panel${service?.id === "twitch_live" ? " twitch-config-panel" : ""}`}>
        <div className="config-panel-head">
          <div>
            <PlatformMark serviceId={service?.id} />
            <div className="config-title-copy">
              <h3>{service?.name || "加载中…"}</h3>
              <span className="config-target-total">{service?.targets.length ?? 0} 个目标</span>
            </div>
          </div>
        </div>
        {needsRestart && (
          <div className="restart-hint" data-testid={"panel-restart-" + (service?.id || "")}>
            <span>配置已更新，需重启后生效</span>
            <button type="button" className="text-button" disabled={restarting} onClick={onRestart}>立即重启</button>
          </div>
        )}
        <div className="target-list">
          {service?.targets.map((target) => {
            const view = configTargetView(service.id, target);
            return (
              <button className="target-row target-row-open" type="button" onClick={() => setSelectedTarget(target)} key={target.key}>
                <span className="target-avatar">{view.mark}</span>
                <div><strong>{view.title}</strong><small>{view.subtitle}</small></div>
                <span className="target-row-arrow" aria-hidden="true">›</span>
              </button>
            );
          })}
          {service && !service.targets.length && <p className="empty-copy">当前没有监控目标。</p>}
        </div>
        <button className="config-launch-button" type="button" onClick={() => setEditorOpen(true)} disabled={!service}>
          添加新监控
        </button>
      </article>

      {editorOpen && (
        <div className="config-editor-backdrop" role="presentation" onMouseDown={() => setEditorOpen(false)}>
          <section className="config-editor-modal" role="dialog" aria-modal="true" aria-labelledby={editorTitleId} onMouseDown={(event) => event.stopPropagation()}>
            <div className="config-editor-head">
              <div>
                <span>ADD NEW MONITOR</span>
                <h2 id={editorTitleId}>{service?.name || "添加监控"}</h2>
              </div>
              <button type="button" onClick={() => setEditorOpen(false)} aria-label="关闭填写面板">×</button>
            </div>
            <p className="config-editor-copy">填写目标信息后先预览影响，再由你确认接入。</p>
            {form}
            {service?.requiresRestart && <p className="config-footnote">保存后需由你确认重启；页面不会主动中断正在运行的进程。</p>}
          </section>
        </div>
      )}

      {service && selectedTarget && (
        <TargetEditPanel
          service={service}
          target={selectedTarget}
          onClose={() => setSelectedTarget(null)}
          onSave={(target) => { setSelectedTarget(null); onEdit(selectedTarget.key, target); }}
          onRemove={() => { const key = selectedTarget.key; setSelectedTarget(null); onRemove(key); }}
        />
      )}
    </>
  );
}

function TargetEditPanel({
  service,
  target,
  onClose,
  onSave,
  onRemove,
}: {
  service: ConfigService;
  target: Target;
  onClose: () => void;
  onSave: (target: Record<string, unknown>) => void;
  onRemove: () => void;
}) {
  const view = configTargetView(service.id, target);
  const avatarUrl = monitorImageUrl(String(target.data.avatarUrl || ""), "144w_144h_1c_1s.webp");
  const [name, setName] = useState(String(target.data.name || view.title));
  const [level, setLevel] = useState(String(target.data.level || "L1"));
  const [keywords, setKeywords] = useState(Array.isArray(target.data.keywords) ? target.data.keywords.join("，") : String(target.data.keywords || ""));
  const [exclude, setExclude] = useState(Array.isArray(target.data.exclude) ? target.data.exclude.join("，") : String(target.data.exclude || ""));
  const [noAutoOpen, setNoAutoOpen] = useState(Boolean(target.data.noAutoOpen));
  const [record, setRecord] = useState(Boolean(target.data.record));
  const [url, setUrl] = useState(String(target.data.url || ""));
  const [streamerName, setStreamerName] = useState(String(target.data.streamerName || view.title));
  const [displayName, setDisplayName] = useState(String(target.data.displayName || view.title));
  const [note, setNote] = useState(String(target.data.note || ""));
  const [noteRules, setNoteRules] = useState<ImportantDateRulePreview[]>([]);

  useEffect(() => {
    let cancelled = false;
    const timer = window.setTimeout(() => {
      void requestJson<{ rules: ImportantDateRulePreview[] }>("/api/important-dates/preview", {
        method: "POST",
        body: JSON.stringify({ note }),
      }).then((payload) => {
        if (!cancelled) setNoteRules(payload.rules || []);
      }).catch(() => {
        if (!cancelled) setNoteRules([]);
      });
    }, 240);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [note]);

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (service.id === "bili_dynamic") onSave({ name, level, keywords, exclude, note });
    else if (service.id === "bili_live") onSave({ noAutoOpen, record, note });
    else if (service.id === "twitch_live") onSave({ displayName, record, note });
    else onSave({ url, streamerName, note });
  };

  return (
    <div className="config-editor-backdrop" role="presentation" onMouseDown={onClose}>
      <section className="config-editor-modal target-edit-modal" role="dialog" aria-modal="true" aria-labelledby="target-edit-title" onMouseDown={(event) => event.stopPropagation()}>
        <div className="config-editor-head">
          <div className="target-edit-heading">
            {avatarUrl && (
              <Image
                unoptimized
                width={44}
                height={44}
                className="target-edit-avatar"
                src={avatarUrl}
                alt={view.title}
                referrerPolicy="no-referrer"
                loading="lazy"
                onError={(event) => { event.currentTarget.style.display = "none"; }}
              />
            )}
            <div><span>MONITOR SETTINGS</span><h2 id="target-edit-title">{view.title}</h2></div>
          </div>
          <button type="button" onClick={onClose} aria-label="关闭目标设置">×</button>
        </div>
        <p className="config-editor-copy">调整该目标的监控设置和本地备注。保存前仍会进入预览确认。</p>
        <form className="config-form target-edit-form" onSubmit={submit}>
          {service.id === "bili_dynamic" && <>
            <label>UID<input value={String(target.data.mid || target.key)} readOnly /></label>
            <label>显示名称<input value={name} onChange={(event) => setName(event.target.value)} required /></label>
            <label>等级<select value={level} onChange={(event) => setLevel(event.target.value)}><option value="L1">L1</option><option value="L2">L2</option><option value="L3">L3</option></select></label>
            <label className="wide-field">关键词<input value={keywords} onChange={(event) => setKeywords(event.target.value)} placeholder="可选，用逗号分隔" /></label>
            <label className="wide-field">排除词<input value={exclude} onChange={(event) => setExclude(event.target.value)} placeholder="可选，用逗号分隔" /></label>
          </>}
          {service.id === "bili_live" && <>
            <label>直播间号<input value={String(target.data.roomId || target.key)} readOnly /></label>
            <label>主播名称<input value={view.title} readOnly /></label>
            <label className="toggle-label wide-field"><input type="checkbox" checked={noAutoOpen} onChange={(event) => setNoAutoOpen(event.target.checked)} />不自动打开直播间</label>
            <label className="toggle-label wide-field"><input type="checkbox" checked={record} onChange={(event) => setRecord(event.target.checked)} />整场录制（开播自动录制，需重启生效）</label>
          </>}
          {service.id === "douyin_live" && <>
            <label className="wide-field">直播地址<input type="url" value={url} onChange={(event) => setUrl(event.target.value)} required /></label>
            <label className="wide-field">主播名称<input value={streamerName} onChange={(event) => setStreamerName(event.target.value)} placeholder="例如 示例主播" /></label>
          </>}
          {service.id === "twitch_live" && <>
            <label>Twitch 用户名<input value={String(target.data.login || target.key)} readOnly /></label>
            <label>显示名称<input value={displayName} onChange={(event) => setDisplayName(event.target.value)} placeholder="可选" /></label>
            <label className="toggle-label wide-field"><input type="checkbox" checked={record} onChange={(event) => setRecord(event.target.checked)} />开播自动录制</label>
          </>}
          {(service.id === "bili_live" || service.id === "douyin_live") && <RoomSoundSettings
            soundKey={roomSoundKey(service.id, service.id === "bili_live"
              ? String(target.data.roomId || target.key) : String(target.data.url || ""))}
          />}
          <label className="wide-field note-board-field">
            <span className="note-board-title">备注板<small>想写什么都可以，明确日期会在本机变成提醒</small></span>
            <textarea
              className="note-board-input"
              value={note}
              onChange={(event) => setNote(event.target.value)}
              placeholder={'例如：周末常播，喜欢深夜杂谈。\n生日是8月3日，提前两天提醒；10月9日是首播纪念日，每年提醒。'}
              maxLength={1200}
            />
            {noteRules.filter((rule) => rule.enabled).length > 0 && (
              <span className="note-board-recognition" role="status">
                <i aria-hidden="true" />
                已识别 {noteRules.filter((rule) => rule.enabled).length} 个提醒
              </span>
            )}
          </label>
          <div className="target-edit-actions wide-field">
            <button className="target-remove-button" type="button" onClick={onRemove}>移除监控</button>
            <button className="add-button" type="submit">预览保存</button>
          </div>
        </form>
        {service.requiresRestart && <p className="config-footnote">设置保存后需要由你确认重启才会生效。</p>}
      </section>
    </div>
  );
}
