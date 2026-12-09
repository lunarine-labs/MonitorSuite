"use client";

import Image from "next/image";
import { CSSProperties, PointerEvent, useEffect, useEffectEvent, useLayoutEffect, useMemo, useRef, useState } from "react";

function bubbleOffset(point: Point, width: number, height: number) {
  return `${point.x > width / 2 ? " align-right" : ""}${point.y < height * 0.34 ? " below" : ""}`;
}

type PetStatus = "OK" | "WARN" | "FAIL";
type PetEventType = "dynamic" | "live_start" | "live_end" | "warning" | "recovery";

export type RobinPetService = {
  id: string;
  name: string;
  status: PetStatus;
  running: boolean;
  detail: string;
  pids?: string;
  heartbeat_age?: number;
  source_latency_ms?: number;
  metrics?: Record<string, unknown>;
};

export type RobinPetEvent = {
  id: string;
  type: PetEventType;
  title: string;
};

export type RobinPetNotice = {
  tone: "ok" | "live" | "error";
  text: string;
  remaining: number;
  kind?: "signal" | "important-date";
  decoration?: "gift" | "letter" | "ticket";
};

export type RobinMovieEgg = {
  id: string;
  releaseDate: string;
  dateLabel: string;
  glyph: "projector";
  clues: string[];
};

type RobinMood = "idle" | "running" | "waiting" | "failed" | "dynamic" | "live" | "complete" | "wave" | "cheer";
type RobinPose = "none" | "stretch" | "twirl" | "scan" | "peek" | "live";
type RobinForm = "celestial" | "orb";
type Quip = { line: string; mood: RobinMood };
type Spark = { id: number; glyph: string; dx: number };
type Point = { x: number; y: number };

const PET_WIDTH = 110;
const PET_HEIGHT = 152;
const EDGE_GAP = 14;

// v2 开关：表情贴片 / 深夜睡眠 / 走路碎步都挂在它下面。
// 改回 false 即整体回退到旧版视觉（立绘本身从未替换）。
const ROBIN_V2 = true;

// 情绪→头顶表情贴片。没有差分立绘，就用漂浮字符补足情绪可读性；
// idle/running/complete 故意留空，安静时不打扰。
const MOOD_EMOTES: Partial<Record<RobinMood, string>> = {
  failed: "❗",
  waiting: "❓",
  cheer: "♥",
  live: "♥",
  wave: "♪",
  dynamic: "♪",
};

// Context-aware dialogue pools. Each tap / ambient beat pulls a random,
// non-repeating line that matches Robin's current mood.
const IDLE_QUIPS: Quip[] = [
  { line: "今晚也替你守着。", mood: "wave" },
  { line: "星轨很安静，适合发会儿呆。", mood: "complete" },
  { line: "三条线都乖乖的，摸摸我也行。", mood: "wave" },
  { line: "呼……又是平安的一刻。", mood: "complete" },
  { line: "我把信号都盯着呢，放心。", mood: "wave" },
  { line: "要不要一起等下一束光？", mood: "idle" },
  { line: "闲着也是闲着，陪我聊两句？", mood: "idle" },
  { line: "我刚绕了一圈，一切照旧。", mood: "complete" },
  { line: "静悄悄的，连心跳都听得见。", mood: "idle" },
  { line: "你专心忙，我负责放哨。", mood: "wave" },
  { line: "今天的信号很温柔。", mood: "complete" },
  { line: "有我在，别紧张。", mood: "wave" },
  { line: "眨眼的功夫，我又巡完一圈。", mood: "complete" },
  { line: "要不要把我拖到某张卡上，我给你念念？", mood: "idle" },
];

const CHEER_QUIPS: Quip[] = [
  { line: "嘿嘿，被你摸到啦～", mood: "cheer" },
  { line: "再多陪我玩一会儿嘛。", mood: "cheer" },
  { line: "你今天对我特别好！", mood: "cheer" },
  { line: "转个圈给你看！", mood: "cheer" },
  { line: "好开心，充满电啦！", mood: "cheer" },
  { line: "最喜欢你了！", mood: "cheer" },
];

const DIZZY_QUIPS: Quip[] = [
  { line: "呜…有点晕，站稳先。", mood: "waiting" },
  { line: "落地成功！", mood: "complete" },
  { line: "新位置，我喜欢。", mood: "wave" },
  { line: "咚——到啦！", mood: "wave" },
];

const DRAG_LINES = ["坐稳咯——", "飞起来！", "带我去哪儿？", "抓紧我！", "嗖——"];

// 夜间躲在猫猫糕里的专属台词（00:00–05:00 盒子形态）。
const NIGHT_QUIPS: Quip[] = [
  { line: "嘘……我在猫猫糕里，守夜也要软乎乎的。", mood: "idle" },
  { line: "猫猫糕警备形态！有动静我马上弹出来。", mood: "wave" },
  { line: "糕里好暖和……放心，眼睛还睁着呢。", mood: "idle" },
  { line: "深夜档就要有深夜档的样子，比如藏在糕里。", mood: "wave" },
  { line: "你也该睡了吧？我在糕里替你值班。", mood: "idle" },
];
const TAP_GLYPHS = ["♥", "✦"];
const CHEER_GLYPHS = ["♥", "✦", "♡", "✧"];

// Page anchors Robin can stroll to. Missing anchors are skipped at runtime.
const LANDMARK_SELECTORS: Record<string, string> = {
  globe: ".signal-globe",
  services: "#services",
  activity: "#activity",
  config: "#configuration",
  backups: "#backups",
  hero: "#overview",
};

function timeQuips(now: Date): string[] {
  const hour = now.getHours();
  const weekend = now.getDay() === 0 || now.getDay() === 6;
  if (hour < 5) return ["都凌晨了，你还不睡？我替你守着。", "夜猫子…要不要喝口水歇会儿。", "这个点最安静，信号也在打盹。"];
  if (hour < 9) return ["清晨的信号最新鲜。", "早呀，伸个懒腰再开工。", "昨晚的记录我都收好啦。"];
  if (hour < 12) return [weekend ? "周末上午，慢慢来。" : "上午好，状态在线。", "要不要看看今天有没有人开播？"];
  if (hour < 14) return ["午饭时间到，记得吃饭。", "中午了，我陪你摸会儿鱼。"];
  if (hour < 18) return ["下午容易困，深呼吸一下。", "阳光正好，信号也乖。"];
  if (hour < 20) return ["傍晚了，热闹时段快来了。", "饭点到，主播们要上线咯。"];
  if (hour < 23) return [weekend ? "周末夜，热闹得很。" : "黄金时段，我盯紧一点。", "晚上人多，我打起精神。"];
  return ["快十二点啦，注意休息。", "夜深了，早点睡吧，我看着。"];
}

// Festival easter eggs. Solar holidays keyed by MM-DD; lunar-based ones keyed
// by their Gregorian date (2026–2028). Out-of-range years simply fall back.
function holidayQuips(now: Date): string[] | null {
  const md = `${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
  const ymd = `${now.getFullYear()}-${md}`;
  const solar: Record<string, string[]> = {
    "01-01": ["新年好！新的一年也一起守着。", "元旦快乐，先许个愿吧。"],
    "02-14": ["情人节快乐～今天也最喜欢你。", "陪着你就是我的浪漫。"],
    "03-08": ["女神节快乐！", "今天要对自己好一点。"],
    "04-01": ["愚人节…我才没有偷偷调皮呢（才怪）。", "别信我，也别不信我，嘿嘿。"],
    "05-01": ["劳动节，也给自己放个假。", "辛苦啦，喝口水歇会儿。"],
    "06-01": ["儿童节快乐！永远保持童心～", "今天我们都是小朋友。"],
    "10-01": ["国庆快乐！", "假期愉快，我继续放哨。"],
    "10-31": ["万圣节到，不给糖就捣蛋！", "嘘——今晚我扮小幽灵。"],
    "12-24": ["平安夜，愿你被温柔包围。", "今晚有铃铛声吗？"],
    "12-25": ["圣诞快乐！给你留了颗星星。", "叮叮当～礼物是我的陪伴。"],
    "12-31": ["跨年夜，陪你倒数。", "今年辛苦啦，明年继续。"],
  };
  const lunar: Record<string, string[]> = {
    "2026-02-17": ["春节快乐！新年大吉～", "恭喜发财，红包拿来！"],
    "2026-03-03": ["元宵节快乐，记得吃汤圆。", "花灯亮起来，团团圆圆。"],
    "2026-06-19": ["端午安康，粽子甜咸我都爱。", "赛龙舟啦——"],
    "2026-08-19": ["七夕快乐～今天格外想陪着你。", "抬头看看，有没有鹊桥。"],
    "2026-09-25": ["中秋团圆，月亮很圆哦。", "分你一块月饼。"],
    "2027-02-06": ["春节快乐！新年大吉～", "恭喜发财，红包拿来！"],
    "2027-09-15": ["中秋团圆，月亮很圆哦。", "分你一块月饼。"],
    "2028-01-26": ["春节快乐！新年大吉～", "恭喜发财，红包拿来！"],
    "2028-10-03": ["中秋团圆，月亮很圆哦。", "分你一块月饼。"],
  };
  return lunar[ymd] || solar[md] || null;
}

function pickQuip(pool: Quip[], lastRef: { current: number }): Quip {
  if (pool.length <= 1) return pool[0];
  let idx = Math.floor(Math.random() * pool.length);
  if (idx === lastRef.current) idx = (idx + 1) % pool.length;
  lastRef.current = idx;
  return pool[idx];
}

function pickString(pool: string[]): string {
  return pool[Math.floor(Math.random() * pool.length)];
}

function isLive(value: unknown): boolean {
  return ["LIVE", "LIVING", "ONLINE"].includes(String(value || "").toUpperCase());
}

// innerWidth 含滚动条宽度，用 clientWidth 才不会把宅在右缘的宠物压到滚动条上。
function viewportWidth() {
  if (typeof window === "undefined") return 0;
  return document.documentElement.clientWidth || window.innerWidth;
}

function clampX(value: number) {
  if (typeof window === "undefined") return value;
  return Math.max(EDGE_GAP, Math.min(value, viewportWidth() - PET_WIDTH - EDGE_GAP));
}

function clampY(value: number) {
  if (typeof window === "undefined") return value;
  return Math.max(EDGE_GAP, Math.min(value, window.innerHeight - PET_HEIGHT - EDGE_GAP));
}

function homePosition(): Point {
  if (typeof window === "undefined") return { x: 0, y: 0 };
  return {
    x: clampX(viewportWidth() - PET_WIDTH - EDGE_GAP),
    y: clampY(window.innerHeight - PET_HEIGHT - EDGE_GAP),
  };
}

export function RobinPetToggle({ visible, onToggle }: { visible: boolean; onToggle: () => void }) {
  return (
    <button
      className={"pet-toggle" + (visible ? " active" : "")}
      type="button"
      onClick={onToggle}
      aria-pressed={visible}
      aria-label={visible ? "隐藏 Robin 宠物" : "显示 Robin 宠物"}
      title={visible ? "隐藏 Robin" : "唤回 Robin"}
      data-testid="robin-pet-toggle"
    >
      <span className="pet-toggle-orbit" aria-hidden="true">
        <svg viewBox="0 0 32 32" focusable="false">
          <path className="pet-orbit-back" d="M5.4 18.5C7.6 12.6 14.2 8.4 21 9.2c4.9.6 7.2 3.1 5.5 5.8" />
          <circle className="pet-orbit-body" cx="16" cy="16" r="5.1" />
          <path className="pet-orbit-front" d="M26.5 15c-2 3.9-7.8 7.3-14.4 7.6-4.8.2-7.7-1.5-6.7-4.1" />
          <path className="pet-orbit-glint" d="M13.9 13.7c.8-.7 1.8-1.1 2.9-1.1" />
          <circle className="pet-toggle-star" cx="25.7" cy="7.2" r="1.15" />
        </svg>
      </span>
      <i aria-hidden="true" />
    </button>
  );
}

export function RobinPet({
  visible,
  assetBase,
  services,
  connected,
  busy,
  latestEvent,
  notice,
  movieEgg = null,
  soundUnlockNeeded = false,
  onSoundUnlock,
  onNoticeClick,
}: {
  visible: boolean;
  assetBase: string;
  services: RobinPetService[];
  connected: boolean;
  busy: boolean;
  latestEvent: RobinPetEvent | null;
  notice: RobinPetNotice | null;
  movieEgg?: RobinMovieEgg | null;
  soundUnlockNeeded?: boolean;
  onSoundUnlock?: () => void;
  onNoticeClick: () => void;
}) {
  const rootRef = useRef<HTMLDivElement>(null);
  const dragRef = useRef<{ pointerId: number; startX: number; startY: number; originX: number; originY: number; moved: boolean } | null>(null);
  const posRef = useRef<Point>({ x: 0, y: 0 });
  const previousEventRef = useRef<string | null>(null);
  const reactionTimerRef = useRef<number | null>(null);
  const interactionTimerRef = useRef<number | null>(null);
  const homeTimerRef = useRef<number | null>(null);
  const walkTimerRef = useRef<number | null>(null);
  const poseTimerRef = useRef<number | null>(null);
  const longPressTimerRef = useRef<number | null>(null);
  const longPressTriggeredRef = useRef(false);
  const movieClueRef = useRef(0);

  // Refs mirroring live state so the once-mounted loops read fresh values.
  const baseMoodRef = useRef<RobinMood>("idle");
  const noticeRef = useRef<RobinPetNotice | null>(null);
  const draggingRef = useRef(false);
  const visibleRef = useRef(visible);
  const reactionRef = useRef<RobinMood | null>(null);
  const prefersReducedRef = useRef(false);
  const lastInteractRef = useRef(0);
  const sleepingRef = useRef(false);
  // 唤醒那一下的 pointerup 不应再触发普通点击台词，用这个旗子吞掉。
  const justWokeRef = useRef(false);
  const servicesRef = useRef<RobinPetService[]>(services);
  const connectedRef = useRef(connected);

  const lastAmbientRef = useRef(-1);
  const lastTapRef = useRef(-1);
  const lastCheerRef = useRef(-1);
  const lastDizzyRef = useRef(-1);
  const lastLandmarkRef = useRef(-1);
  const lastNightQuipRef = useRef(-1);
  const nightRef = useRef(false);
  const tapTimesRef = useRef<number[]>([]);
  const sparkIdRef = useRef(0);

  const [pos, setPos] = useState<Point>({ x: 0, y: 0 });
  const [travelMs, setTravelMs] = useState(0);
  const [facing, setFacing] = useState<"left" | "right">("left");
  const [dragging, setDragging] = useState(false);
  const [dragBubble, setDragBubble] = useState("");
  const [interactionLine, setInteractionLine] = useState("");
  const [reaction, setReaction] = useState<RobinMood | null>(null);
  const [sparks, setSparks] = useState<Spark[]>([]);
  const [sleeping, setSleeping] = useState(false);
  const [walking, setWalking] = useState(false);
  const [pose, setPose] = useState<RobinPose>("none");
  const [form, setForm] = useState<RobinForm>("celestial");
  // 午夜到凌晨五点：站姿换成“躲盒子”夜间形态（和睡眠窗口同一口径）。
  const [night, setNight] = useState(false);
  const [movieTicketSeen, setMovieTicketSeen] = useState(false);

  const counts = useMemo(() => ({
    ok: services.filter((service) => service.status === "OK").length,
    warn: services.filter((service) => service.status === "WARN").length,
    fail: services.filter((service) => service.status === "FAIL").length,
  }), [services]);

  const baseMood: RobinMood = !connected || counts.fail > 0
    ? "failed"
    : busy
      ? "running"
      : counts.warn > 0
        ? "waiting"
        : "idle";
  const mood = reaction || baseMood;

  useLayoutEffect(() => {
    baseMoodRef.current = baseMood;
    noticeRef.current = notice;
    draggingRef.current = dragging;
    visibleRef.current = visible;
    reactionRef.current = reaction;
    servicesRef.current = services;
    connectedRef.current = connected;
    sleepingRef.current = sleeping;
  }, [baseMood, notice, dragging, visible, reaction, services, connected, sleeping]);

  useEffect(() => {
    movieClueRef.current = 0;
    const sync = window.setTimeout(() => {
      if (!movieEgg?.id) {
        setMovieTicketSeen(false);
        return;
      }
      try {
        setMovieTicketSeen(window.localStorage.getItem(`monitorsuite.robin.movie-ticket.${movieEgg.id}`) === "seen");
      } catch {
        setMovieTicketSeen(false);
      }
    }, 0);
    return () => window.clearTimeout(sync);
  }, [movieEgg?.id]);

  const isDesktop = () => typeof window !== "undefined" && window.innerWidth > 640;

  // ---- Live "reading" helpers: turn real monitor data into speech. --------
  const describeService = (service: RobinPetService): Quip => {
    const metrics = service.metrics || {};
    const mood: RobinMood = service.status === "FAIL" ? "failed" : service.status === "WARN" ? "waiting" : "wave";
    const facts: string[] = [];
    if (service.id === "bili_live") {
      facts.push(`${service.name}：盯着 ${Number(metrics.targets ?? 0)} 个房间，${isLive(metrics.source_status) ? "现在有人正在直播！" : "暂时没人开播。"}`);
    } else if (service.id === "douyin_live") {
      facts.push(`${service.name}：${Number(metrics.targets ?? 0)} 个目标，正在录 ${Number(metrics.recording ?? 0)} 路，磁盘还剩 ${metrics.disk_free_gb ?? "?"}GB。`);
    } else {
      facts.push(`${service.name}：${Number(metrics.targets ?? 0)} 个目标，本轮成功 ${Number(metrics.successes ?? 0)} 次。`);
    }
    const word = service.status === "OK" ? "稳稳的" : service.status === "WARN" ? "有点小情绪" : "掉线了";
    facts.push(`它现在${word}，进程${service.running ? "活着" : "没在跑"}${service.pids ? `（PID ${service.pids}）` : ""}。`);
    if (typeof service.heartbeat_age === "number") {
      facts.push(`心跳 ${Math.round(service.heartbeat_age)} 秒前，${service.heartbeat_age < 60 ? "精神着呢。" : "有点久没动静，我戳戳它。"}`);
    }
    if (typeof service.source_latency_ms === "number" && service.source_latency_ms > 0) {
      facts.push(`读取延迟约 ${Math.round(service.source_latency_ms)} 毫秒。`);
    }
    return { line: facts[Math.floor(Math.random() * facts.length)], mood };
  };

  const describeSection = (key: string): Quip => {
    const list = servicesRef.current;
    const ok = list.filter((service) => service.status === "OK").length;
    const warn = list.filter((service) => service.status === "WARN").length;
    const fail = list.filter((service) => service.status === "FAIL").length;
    const running = list.filter((service) => service.running).length;
    if (key === "services") {
      return { line: `这几张卡：${ok} 个稳、${warn} 个待留意、${fail} 个需介入。`, mood: fail ? "failed" : warn ? "waiting" : "wave" };
    }
    if (key === "activity") {
      const active = list.flatMap((service) => {
        const metrics = service.metrics || {};
        if (service.id === "bili_live") return isLive(metrics.source_status) ? ["B站直播"] : [];
        if (service.id === "douyin_live") return Number(metrics.recording || 0) > 0 ? ["抖音直播"] : [];
        return [];
      });
      return { line: active.length ? `${active.join("、")}正在活动中，我都记在这儿。` : "最近的开播记录都存在这一格格里。", mood: "wave" };
    }
    if (key === "config") {
      const targets = list.reduce((sum, service) => sum + Number((service.metrics || {}).targets || 0), 0);
      return { line: `一共盯着 ${targets} 个目标，要加要改都在这里。`, mood: "idle" };
    }
    if (key === "backups") {
      return { line: "备份都好好收在这儿，随时能回程。", mood: "complete" };
    }
    if (key === "globe") {
      return { line: "信号地球仪，把三条线都汇到这颗星球上。", mood: "wave" };
    }
    return { line: `${running}/${list.length} 个进程在岗，${connectedRef.current ? "本机连着呢。" : "咦，本机好像断了。"}`, mood: connectedRef.current ? "complete" : "failed" };
  };

  // Standing on a specific monitored target row → talk about THAT streamer.
  const describeTarget = (row: HTMLElement): Quip => {
    const name = (row.querySelector("strong")?.textContent || "这位主播").trim();
    const sub = (row.querySelector("small")?.textContent || "").trim();
    const roomMatch = sub.match(/房间号?\s*([0-9]+)/);
    const room = roomMatch ? roomMatch[1] : "";
    const platform = sub.includes("抖音") ? "抖音" : sub.includes("B站") || sub.includes("哔") ? "B站" : "";
    const bili = servicesRef.current.find((item) => item.id === "bili_live");
    const douyin = servicesRef.current.find((item) => item.id === "douyin_live");
    const liveNow = platform === "抖音"
      ? Number((douyin?.metrics || {}).recording || 0) > 0
      : isLive((bili?.metrics || {}).source_status);
    const pool: string[] = [
      `${name}${platform ? `（${platform}）` : ""}，我帮你盯着呢${room ? `，房间 ${room}` : ""}。`,
      liveNow ? `${name} 好像正热闹着，要不要去看看？` : `${name} 这会儿还没开播，我先候着。`,
      `${name} 一上线我立刻记一笔，绝不漏掉。`,
      room ? `房间 ${room} 是 ${name}，我认得这个号。` : `${name}，交给我看守就好。`,
      `说到 ${name}，我可是熟得很，${liveNow ? "现在正盯着直播间呢！" : "随时待命。"}`,
    ];
    return { line: pool[Math.floor(Math.random() * pool.length)], mood: liveNow ? "cheer" : "wave" };
  };

  // Standing on an activity record row → recall that specific event.
  const describeRecord = (row: HTMLElement): Quip => {
    const title = (row.querySelector("strong")?.textContent || "这条记录").trim();
    const detail = (row.querySelector("small")?.textContent || "").trim();
    const mark = (row.querySelector(".activity-record-mark")?.textContent || "").trim();
    const kind = mark === "开" ? "开播" : mark === "止" ? "下播" : mark === "动" ? "动态" : "";
    const pool: string[] = [
      `这条是「${title}」${kind ? `的${kind}` : ""}${detail ? `：${detail}` : ""}。`,
      kind === "开播"
        ? `${title} 那会儿开播，是我第一时间抓到的！`
        : kind === "下播"
          ? `${title} 后来下播了，这场辛苦啦。`
          : `${title}，我都记在这儿了。`,
      `${title}${kind ? ` 的${kind}` : ""}，翻记录随时能看到。`,
    ];
    return { line: pool[Math.floor(Math.random() * pool.length)], mood: kind === "开播" ? "cheer" : "wave" };
  };

  const processQuip = (): string => {
    const list = servicesRef.current;
    const running = list.filter((service) => service.running).length;
    const named = list.filter((service) => service.pids).map((service) => `${service.name} PID ${service.pids}`);
    const options = [
      `${running}/${list.length} 个监控进程都在跑。`,
      named.length ? `进程点名：${named.slice(0, 2).join("，")}…都在。` : "进程都在岗，我数过了。",
      connectedRef.current ? "本机连接正常，心跳稳稳的。" : "咦，本机好像断开了，检查下？",
    ];
    return pickString(options);
  };

  const speak = (quip: Quip, holdMs: number, lineMs: number) => {
    setInteractionLine(quip.line);
    setReaction(quip.mood);
    if (reactionTimerRef.current !== null) window.clearTimeout(reactionTimerRef.current);
    reactionTimerRef.current = window.setTimeout(() => setReaction(null), holdMs);
    if (interactionTimerRef.current !== null) window.clearTimeout(interactionTimerRef.current);
    interactionTimerRef.current = window.setTimeout(() => setInteractionLine(""), lineMs);
  };

  const spawnSparks = (count: number, glyphs: string[]) => {
    if (prefersReducedRef.current) return;
    const items: Spark[] = Array.from({ length: count }, () => ({
      id: sparkIdRef.current++,
      glyph: glyphs[Math.floor(Math.random() * glyphs.length)],
      dx: Math.round((Math.random() - 0.5) * 48),
    }));
    setSparks((current) => [...current, ...items]);
    const ids = new Set(items.map((item) => item.id));
    window.setTimeout(() => setSparks((current) => current.filter((spark) => !ids.has(spark.id))), 1000);
  };

  const performPose = (next: Exclude<RobinPose, "none">, duration = 1800) => {
    if (prefersReducedRef.current || draggingRef.current) return;
    setPose(next);
    if (poseTimerRef.current !== null) window.clearTimeout(poseTimerRef.current);
    poseTimerRef.current = window.setTimeout(() => setPose("none"), duration);
  };

  const revealMovieClue = () => {
    if (!movieEgg) return;
    lastInteractRef.current = Date.now();
    const clues = movieEgg.clues.length ? movieEgg.clues : ["今晚，有一束光在等人发现。"];
    const index = Math.min(movieClueRef.current, clues.length - 1);
    const finalClue = index >= clues.length - 1;
    speak({ line: clues[index], mood: finalClue ? "cheer" : "wave" }, 2600, 4300);
    performPose(index === 0 ? "peek" : finalClue ? "twirl" : "scan", finalClue ? 1500 : 2100);
    spawnSparks(finalClue ? 4 : 2, finalClue ? CHEER_GLYPHS : ["✦", "✧"]);
    if (finalClue) {
      try {
        window.localStorage.setItem(`monitorsuite.robin.movie-ticket.${movieEgg.id}`, "seen");
      } catch {
        // Private browsing may deny storage; the ticket still works for this visit.
      }
      setMovieTicketSeen(true);
    } else {
      movieClueRef.current = index + 1;
    }
  };

  // Glide to an absolute viewport point; speed scales gently with distance.
  const travelTo = (x: number, y: number, ms?: number) => {
    const current = posRef.current;
    const nextX = clampX(x);
    const nextY = clampY(y);
    const duration = ms ?? Math.min(3200, Math.max(900, Math.hypot(nextX - current.x, nextY - current.y) * 4));
    if (Math.abs(nextX - current.x) > 6) setFacing(nextX >= current.x ? "right" : "left");
    setTravelMs(duration);
    posRef.current = { x: nextX, y: nextY };
    setPos({ x: nextX, y: nextY });
    // 位移期间挂 walking 类，让碎步颠步代替滑行（v2）。
    if (ROBIN_V2 && duration > 0 && !prefersReducedRef.current) {
      setWalking(true);
      if (walkTimerRef.current !== null) window.clearTimeout(walkTimerRef.current);
      walkTimerRef.current = window.setTimeout(() => setWalking(false), duration);
    }
  };

  const scheduleHome = (delay: number) => {
    if (homeTimerRef.current !== null) window.clearTimeout(homeTimerRef.current);
    homeTimerRef.current = window.setTimeout(() => {
      const home = homePosition();
      travelTo(home.x, home.y, 1500);
    }, delay);
  };

  const walkToElement = (selector: string, quip: Quip, holdMs: number) => {
    if (!isDesktop()) {
      speak(quip, Math.round(holdMs * 0.5), Math.round(holdMs * 0.6));
      return;
    }
    const element = document.querySelector(selector);
    if (!element) {
      speak(quip, 1800, 3000);
      return;
    }
    const rect = element.getBoundingClientRect();
    travelTo(rect.left + rect.width / 2 - PET_WIDTH / 2, rect.top - PET_HEIGHT * 0.55);
    speak(quip, holdMs, holdMs + 600);
    scheduleHome(holdMs);
  };

  const visitLandmark = (key: string, holdMs = 4600) => {
    walkToElement(LANDMARK_SELECTORS[key], describeSection(key), holdMs);
  };

  const visitService = (service: RobinPetService, holdMs = 5400) => {
    walkToElement(`[data-testid="service-${service.id}"]`, describeService(service), holdMs);
  };

  // Walk to a concrete DOM node (used for live streamer rows we locate at runtime).
  const walkToNode = (element: HTMLElement, quip: Quip, holdMs: number) => {
    if (!isDesktop()) {
      speak(quip, Math.round(holdMs * 0.5), Math.round(holdMs * 0.6));
      return;
    }
    const rect = element.getBoundingClientRect();
    travelTo(rect.left + rect.width / 2 - PET_WIDTH / 2, rect.top - PET_HEIGHT * 0.55);
    speak(quip, holdMs, holdMs + 600);
    scheduleHome(holdMs);
  };

  // Rows whose room number matches a currently-live source → someone is on air.
  const liveTargetRows = (): HTMLElement[] => {
    if (!isDesktop() || typeof document === "undefined") return [];
    const rooms: string[] = [];
    const bili = servicesRef.current.find((item) => item.id === "bili_live");
    if (bili && isLive((bili.metrics || {}).source_status)) {
      const room = String((bili.metrics || {}).room_id || "");
      if (room && room !== "0") rooms.push(room);
    }
    if (!rooms.length) return [];
    const rows = Array.from(document.querySelectorAll(".target-row")) as HTMLElement[];
    return rows.filter((row) => rooms.some((room) => (row.textContent || "").includes(room)));
  };

  // Proactively trot over to a live streamer and cheer. Returns false if none.
  const visitLiveStreamer = (): boolean => {
    const rows = liveTargetRows();
    if (!rows.length) return false;
    const row = rows[Math.floor(Math.random() * rows.length)];
    const name = (row.querySelector("strong")?.textContent || "有主播").trim();
    const cheer = [
      `${name} 开播啦，我第一个跑来报喜！`,
      `快看，${name} 正在直播！`,
      `${name} 上线了，我陪你一起追～`,
    ];
    walkToNode(row, { line: cheer[Math.floor(Math.random() * cheer.length)], mood: "cheer" }, 4600);
    // 报喜当然要配应援姿势（夜间也会从猫猫糕里弹出来）。
    performPose("live", 2600);
    spawnSparks(4, CHEER_GLYPHS);
    return true;
  };

  // Read whatever card / section Robin was just dropped on.
  const inspectUnderPet = (): Quip | null => {
    if (typeof document === "undefined" || !document.elementsFromPoint) return null;
    const cx = posRef.current.x + PET_WIDTH / 2;
    const cy = posRef.current.y + PET_HEIGHT / 2;
    const stack = document.elementsFromPoint(cx, cy) as HTMLElement[];
    const hit = stack.find((element) => !element.closest(".robin-pet-shell"));
    if (!hit) return null;
    const card = hit.closest("[data-testid^='service-']");
    if (card) {
      const id = (card.getAttribute("data-testid") || "").replace("service-", "");
      const service = servicesRef.current.find((item) => item.id === id);
      if (service) return describeService(service);
    }
    const targetRow = hit.closest(".target-row");
    if (targetRow) return describeTarget(targetRow as HTMLElement);
    const recordRow = hit.closest(".activity-record-item");
    if (recordRow) return describeRecord(recordRow as HTMLElement);
    const section = hit.closest("#services, #activity, #configuration, #backups, #overview");
    if (section) return describeSection(section.id);
    if (hit.closest(".signal-globe")) return describeSection("globe");
    return null;
  };

  useEffect(() => {
    const media = window.matchMedia("(prefers-reduced-motion: reduce)");
    prefersReducedRef.current = media.matches;
    const onChange = () => { prefersReducedRef.current = media.matches; };
    media.addEventListener?.("change", onChange);
    return () => media.removeEventListener?.("change", onChange);
  }, []);

  // 差分立绘每张约 1MB，按需加载会让第一次摆姿势时图还没到、
  // 白白错过 2 秒展示窗口，挂载稳定后预热一遍。
  useEffect(() => {
    const sources = ["stretch", "scan", "live", "sleep", "night"].map((name) =>
      assetBase === "local" ? `/robin-pet-${name}.png` : `${assetBase}/api/me/assets/robin-pet-${name}.png`);
    const timer = window.setTimeout(() => {
      for (const src of sources) {
        const img = new window.Image();
        img.decoding = "async";
        img.src = src;
      }
    }, 3000);
    return () => window.clearTimeout(timer);
  }, [assetBase]);

  // Entrance: appear at the left edge and stroll right into the home corner.
  useEffect(() => {
    const home = homePosition();
    const start = { x: EDGE_GAP, y: home.y };
    lastInteractRef.current = Date.now();
    let raf2 = 0;
    const raf1 = requestAnimationFrame(() => {
      setTravelMs(0);
      posRef.current = start;
      setPos(start);
      raf2 = requestAnimationFrame(() => {
        setFacing("right");
        setTravelMs(1600);
        posRef.current = home;
        setPos(home);
      });
    });
    const handleResize = () => {
      setTravelMs(0);
      const clamped = { x: clampX(posRef.current.x), y: clampY(posRef.current.y) };
      posRef.current = clamped;
      setPos(clamped);
    };
    window.addEventListener("resize", handleResize);
    return () => {
      cancelAnimationFrame(raf1);
      cancelAnimationFrame(raf2);
      window.removeEventListener("resize", handleResize);
    };
  }, []);

  // Announce fresh events using the current monitor state.
  const announceEvent = useEffectEvent((event: NonNullable<typeof latestEvent>) => {
    // 新事件抵达时先醒过来再跑去播报。
    if (ROBIN_V2 && sleepingRef.current) setSleeping(false);

    if (event.type === "warning") {
      performPose("scan", 2400);
      const bad = servicesRef.current.find((service) => service.status === "FAIL")
        || servicesRef.current.find((service) => service.status === "WARN");
      if (bad) visitService(bad, 5600); else visitLandmark("services", 5200);
    } else if (event.type === "live_start") {
      performPose("live", 2300);
      const bili = servicesRef.current.find((service) => service.id === "bili_live" && isLive((service.metrics || {}).source_status));
      if (bili) visitService(bili, 5200); else visitLandmark("globe", 5200);
      spawnSparks(3, CHEER_GLYPHS);
    } else if (event.type === "dynamic") {
      performPose("peek", 2100);
      visitLandmark("activity", 5000);
      spawnSparks(2, TAP_GLYPHS);
    } else {
      visitLandmark("hero", 4600);
      spawnSparks(3, CHEER_GLYPHS);
    }
  });

  useEffect(() => {
    if (!latestEvent || previousEventRef.current === latestEvent.id) return;
    const isFirst = previousEventRef.current === null;
    previousEventRef.current = latestEvent.id;
    if (!isFirst) announceEvent(latestEvent);
  }, [latestEvent]);

  // Greet once shortly after arriving, tuned to the local time of day.
  useEffect(() => {
    const timer = window.setTimeout(() => {
      if (!visibleRef.current || noticeRef.current) return;
      const festival = holidayQuips(new Date());
      setInteractionLine(pickString(festival || timeQuips(new Date())));
      setReaction(festival ? "cheer" : "wave");
      if (festival) spawnSparks(4, CHEER_GLYPHS);
      if (reactionTimerRef.current !== null) window.clearTimeout(reactionTimerRef.current);
      reactionTimerRef.current = window.setTimeout(() => setReaction(null), 2200);
      if (interactionTimerRef.current !== null) window.clearTimeout(interactionTimerRef.current);
      interactionTimerRef.current = window.setTimeout(() => setInteractionLine(""), 3600);
    }, 1400);
    return () => window.clearTimeout(timer);
  }, []);

  // Ambient actions can read the latest state without restarting the roam timer.
  const roam = useEffectEvent(() => {
    const canAct = !prefersReducedRef.current
      && visibleRef.current
      && document.visibilityState === "visible"
      && baseMoodRef.current === "idle"
      && reactionRef.current === null
      && !noticeRef.current
      && !draggingRef.current
      && !sleepingRef.current
      && Date.now() - lastInteractRef.current > 8000;
    if (canAct) {
      const festival = holidayQuips(new Date());
      const roll = Math.random();
      const keys = Object.keys(LANDMARK_SELECTORS).filter((key) => document.querySelector(LANDMARK_SELECTORS[key]));
      if (!festival && ROBIN_V2 && nightRef.current && roll < 0.22) {
        // 夜里不伸懒腰不扫星轨，窝在糕里小声嘀咕。
        speak(pickQuip(NIGHT_QUIPS, lastNightQuipRef), 2800, 3600);
      } else if (!festival && roll < 0.1) {
        performPose("stretch", 2300);
        speak({ line: "站久啦，伸个懒腰再继续守。", mood: "idle" }, 2200, 3000);
      } else if (!festival && roll < 0.18) {
        performPose("scan", 2500);
        speak({ line: "让我再扫一遍星轨。", mood: "running" }, 2400, 3100);
      } else if (festival && roll < 0.4) {
        speak({ line: pickString(festival), mood: "cheer" }, 3200, 4000);
        spawnSparks(4, CHEER_GLYPHS);
      } else if (isDesktop() && roll < 0.4 && visitLiveStreamer()) {
        // Reported a currently-live streamer — handled inside visitLiveStreamer.
      } else if (isDesktop() && keys.length && roll < 0.62) {
        let idx = Math.floor(Math.random() * keys.length);
        if (idx === lastLandmarkRef.current) idx = (idx + 1) % keys.length;
        lastLandmarkRef.current = idx;
        visitLandmark(keys[idx], 4200);
      } else if (roll < 0.8) {
        speak({ line: pickString(timeQuips(new Date())), mood: "idle" }, 3000, 3800);
      } else if (roll < 0.9) {
        speak({ line: processQuip(), mood: "wave" }, 3000, 3800);
      } else {
        speak(pickQuip(IDLE_QUIPS, lastAmbientRef), 3000, 3600);
      }
    }
  });

  useEffect(() => {
    let timer = 0;
    const schedule = () => {
      timer = window.setTimeout(() => {
        roam();
        schedule();
      }, 20000 + Math.random() * 18000);
    };
    schedule();
    return () => window.clearTimeout(timer);
  }, []);

  // 过了午夜（00:00–05:00，新的一天）且超过 3 分钟没人理、也没事发生 → 打盹；
  // 23 点那会儿还是黄金时段，她得醒着监播。
  // 相反，睡着时一旦出现故障/告警立刻自醒（叫醒信号不能漏）。
  useEffect(() => {
    if (!ROBIN_V2) return;
    const timer = window.setInterval(() => {
      if (sleepingRef.current) {
        if (baseMoodRef.current !== "idle" || noticeRef.current) setSleeping(false);
        return;
      }
      const hour = new Date().getHours();
      const night = hour < 5;
      const calm = baseMoodRef.current === "idle"
        && reactionRef.current === null
        && !noticeRef.current
        && !draggingRef.current
        && Date.now() - lastInteractRef.current > 180000;
      if (night && calm && visibleRef.current) {
        setSleeping(true);
        setInteractionLine("");
      }
    }, 30000);
    return () => window.clearInterval(timer);
  }, []);

  // 通知抵达也要叫醒（铃声在响，她不能还在睡）。
  useEffect(() => {
    if (ROBIN_V2 && notice && sleepingRef.current) setSleeping(false);
  }, [notice]);

  // 夜间形态开关：每分钟对一次钟，00:00–04:59 为真。
  // setTimeout(0) 是为了首次同步不直接在 effect 里 setState（lint 规则）；
  // 跨点那一刻顺带说一句进/出猫猫糕的台词（首次同步不说）。
  useEffect(() => {
    if (!ROBIN_V2) return;
    let initialized = false;
    const sync = () => {
      const value = new Date().getHours() < 5;
      const changed = nightRef.current !== value;
      nightRef.current = value;
      setNight(value);
      if (!initialized) {
        initialized = true;
        return;
      }
      if (!changed || !visibleRef.current || sleepingRef.current || noticeRef.current || draggingRef.current) return;
      if (value) {
        speak({ line: "过十二点啦……我钻进猫猫糕里继续守。", mood: "wave" }, 2600, 3800);
      } else {
        performPose("stretch", 2400);
        speak({ line: "五点啦，从猫猫糕里钻出来透透气！", mood: "cheer" }, 2600, 3800);
      }
    };
    const kickoff = window.setTimeout(sync, 0);
    const timer = window.setInterval(sync, 60000);
    return () => {
      window.clearTimeout(kickoff);
      window.clearInterval(timer);
    };
  }, []);

  useEffect(() => () => {
    if (reactionTimerRef.current !== null) window.clearTimeout(reactionTimerRef.current);
    if (interactionTimerRef.current !== null) window.clearTimeout(interactionTimerRef.current);
    if (homeTimerRef.current !== null) window.clearTimeout(homeTimerRef.current);
    if (walkTimerRef.current !== null) window.clearTimeout(walkTimerRef.current);
    if (poseTimerRef.current !== null) window.clearTimeout(poseTimerRef.current);
    if (longPressTimerRef.current !== null) window.clearTimeout(longPressTimerRef.current);
  }, []);

  const handlePointerDown = (event: PointerEvent<HTMLButtonElement>) => {
    if (event.pointerType === "mouse" && event.button !== 0) return;
    onSoundUnlock?.();
    if (ROBIN_V2 && sleepingRef.current) {
      setSleeping(false);
      justWokeRef.current = true;
      lastInteractRef.current = Date.now();
      speak({ line: "唔……谁呀……哦，是你呀。", mood: "wave" }, 1800, 3000);
    }
    if (homeTimerRef.current !== null) window.clearTimeout(homeTimerRef.current);
    dragRef.current = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      originX: pos.x,
      originY: pos.y,
      moved: false,
    };
    longPressTriggeredRef.current = false;
    if (longPressTimerRef.current !== null) window.clearTimeout(longPressTimerRef.current);
    longPressTimerRef.current = window.setTimeout(() => {
      longPressTriggeredRef.current = true;
      const nextForm: RobinForm = form === "celestial" ? "orb" : "celestial";
      setForm(nextForm);
      performPose("twirl", 1200);
      spawnSparks(nextForm === "orb" ? 3 : 4, CHEER_GLYPHS);
      speak(
        nextForm === "orb"
          ? { line: "收拢星羽，切到轻巧的星核形态。", mood: "wave" }
          : { line: "星羽展开，我回来啦。", mood: "cheer" },
        2200,
        3300,
      );
    }, 680);
    event.currentTarget.setPointerCapture(event.pointerId);
  };

  const handlePointerMove = (event: PointerEvent<HTMLButtonElement>) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== event.pointerId || !isDesktop()) return;
    const deltaX = event.clientX - drag.startX;
    const deltaY = event.clientY - drag.startY;
    if (Math.hypot(deltaX, deltaY) > 4 && !drag.moved) {
      drag.moved = true;
      if (longPressTimerRef.current !== null) window.clearTimeout(longPressTimerRef.current);
      setInteractionLine(pickString(DRAG_LINES));
    }
    if (!drag.moved) return;
    setDragging(true);
    if (Math.abs(deltaX) > 6) setFacing(deltaX >= 0 ? "right" : "left");
    const next = { x: clampX(drag.originX + deltaX), y: clampY(drag.originY + deltaY) };
    posRef.current = next;
    if (ROBIN_V2 && rootRef.current) {
      // Keep pointer moves on the DOM fast path; React owns separate position variables.
      rootRef.current.style.setProperty("--robin-drag-x", `${next.x}px`);
      rootRef.current.style.setProperty("--robin-drag-y", `${next.y}px`);
      setDragBubble(bubbleOffset(next, window.innerWidth, window.innerHeight));
    } else {
      setPos(next);
    }
  };

  const handlePointerUp = (event: PointerEvent<HTMLButtonElement>) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    dragRef.current = null;
    if (longPressTimerRef.current !== null) window.clearTimeout(longPressTimerRef.current);
    setDragging(false);
    if (ROBIN_V2) setPos(posRef.current);
    event.currentTarget.releasePointerCapture(event.pointerId);
    lastInteractRef.current = Date.now();

    if (drag.moved) {
      // Dropped after a drag — read whatever card it landed on, else get dizzy.
      const found = inspectUnderPet();
      if (found) speak(found, 5200, 5800);
      else speak(pickQuip(DIZZY_QUIPS, lastDizzyRef), 1400, 2200);
      justWokeRef.current = false;
      return;
    }

    // 刚被点醒的那一下只说梦话，不叠加普通点击台词。
    if (justWokeRef.current) {
      justWokeRef.current = false;
      return;
    }

    if (longPressTriggeredRef.current) {
      longPressTriggeredRef.current = false;
      return;
    }

    // Rapid taps within 1.5s build a "petting" combo that unlocks a cheer.
    const now = Date.now();
    tapTimesRef.current = [...tapTimesRef.current.filter((time) => now - time < 1500), now];
    if (tapTimesRef.current.length >= 3) {
      tapTimesRef.current = [];
      spawnSparks(5, CHEER_GLYPHS);
      speak(pickQuip(CHEER_QUIPS, lastCheerRef), 1600, 2600);
      return;
    }

    spawnSparks(1, TAP_GLYPHS);
    // A single tap reads out a quick status summary, or a mood-matched quip.
    // 夜里戳猫猫糕，四成概率回夜间专属台词。
    const summary = describeSection("hero");
    const nightTap = ROBIN_V2 && nightRef.current && Math.random() < 0.4;
    speak(
      counts.fail > 0 || counts.warn > 0
        ? describeSection("services")
        : nightTap
          ? pickQuip(NIGHT_QUIPS, lastNightQuipRef)
          : Math.random() < 0.5 ? summary : pickQuip(IDLE_QUIPS, lastTapRef),
      1800,
      3000,
    );
  };

  if (!visible) return null;

  const directDrag = ROBIN_V2 && dragging;
  const shellStyle = {
    "--robin-x": directDrag ? `var(--robin-drag-x, ${pos.x}px)` : `${pos.x}px`,
    "--robin-y": directDrag ? `var(--robin-drag-y, ${pos.y}px)` : `${pos.y}px`,
    "--robin-travel": `${dragging ? 0 : travelMs}ms`,
  } as CSSProperties;

  const viewportWidth = typeof window === "undefined" ? 1280 : window.innerWidth;
  const viewportHeight = typeof window === "undefined" ? 800 : window.innerHeight;
  const offset = directDrag ? dragBubble : bubbleOffset(pos, viewportWidth, viewportHeight);
  const bubbleClass = (base: string) => base + offset;
  const showMovieTicket = Boolean(movieEgg && !movieTicketSeen && !notice && !interactionLine && !soundUnlockNeeded);

  const emote = ROBIN_V2 ? (sleeping ? "💤" : MOOD_EMOTES[mood]) : undefined;
  // 优先级：睡着 > 临时姿势 > 夜间躲盒子 > 白天站姿。
  const activePoseAsset = sleeping
    ? "sleep"
    : pose === "stretch" || pose === "scan" || pose === "live"
      ? pose
      : ROBIN_V2 && night
        ? "night"
        : null;
  const activePoseSrc = activePoseAsset
    ? assetBase === "local"
      ? `/robin-pet-${activePoseAsset}.png`
      : `${assetBase}/api/me/assets/robin-pet-${activePoseAsset}.png`
    : "";

  return (
    <div
      ref={rootRef}
      className={`robin-pet-shell mood-${mood} form-${form} pose-${pose}${activePoseAsset ? " has-pose" : ""}${dragging ? " dragging" : ""}${ROBIN_V2 && sleeping ? " sleeping" : ""}${ROBIN_V2 && walking && !dragging ? " walking" : ""}`}
      style={shellStyle}
      data-testid="robin-pet"
    >
      {notice && (
        <button
          className={bubbleClass(`robin-pet-notice ${notice.tone}${notice.kind === "important-date" ? ` important-date ${notice.decoration || "letter"}` : ""}`)}
          type="button"
          role="status"
          onClick={onNoticeClick}
          aria-label={`确认通知：${notice.text}`}
        >
          {notice.kind === "important-date" && <span className="robin-date-token" aria-hidden="true"><i /></span>}
          <span className="robin-notice-kicker">{notice.kind === "important-date" ? "A NOTE FOR TODAY" : notice.tone === "error" ? "SIGNAL ALERT" : notice.tone === "live" ? "LIVE SIGNAL" : "NEW SIGNAL"}</span>
          <strong>{notice.text}</strong>
          {notice.remaining > 1 && <small>确认后还有 {notice.remaining - 1} 条</small>}
        </button>
      )}
      {!notice && soundUnlockNeeded && (
        <div className={bubbleClass("robin-pet-sound-lock")} role="status">
          <span aria-hidden="true">♪</span>
          <strong>点我一下</strong>
          <small>唤醒下一次提示音</small>
        </div>
      )}
      {showMovieTicket && movieEgg && (
        <button
          className={bubbleClass("robin-movie-ticket")}
          type="button"
          onClick={revealMovieClue}
          aria-label={`发现一张 ${movieEgg.dateLabel} 的未署名电影票根，点击查看线索`}
        >
          <svg viewBox="0 0 28 28" aria-hidden="true">
            <circle cx="9" cy="9" r="4.2" />
            <circle cx="18.4" cy="8.1" r="3.2" />
            <path d="M5.5 14.2h15.8v8.3H5.5zM21.3 16.5l5-2.5v8.7l-5-2.5" />
          </svg>
          <span>{movieEgg.dateLabel}</span>
          <i aria-hidden="true" />
        </button>
      )}
      {!notice && !soundUnlockNeeded && interactionLine && (
        <div className={bubbleClass("robin-pet-whisper")} role="status">
          {interactionLine}
        </div>
      )}
      {sparks.length > 0 && (
        <div className="robin-pet-sparks" aria-hidden="true">
          {sparks.map((spark) => (
            <span
              key={spark.id}
              className="robin-pet-spark"
              style={{ "--spark-dx": `${spark.dx}px` } as CSSProperties}
            >
              {spark.glyph}
            </span>
          ))}
        </div>
      )}
      <button
        className="robin-pet-hitbox"
        type="button"
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerCancel={() => {
          dragRef.current = null;
          if (longPressTimerRef.current !== null) window.clearTimeout(longPressTimerRef.current);
          longPressTriggeredRef.current = false;
          setDragging(false);
        }}
        aria-label="Robin。点击互动，连点撸一撸，长按切换形态，拖到卡片上可读取内容。"
      >
        {emote && (
          <span
            key={sleeping ? "sleep" : mood}
            className={"robin-pet-emote" + (sleeping ? " sleep" : "")}
            aria-hidden="true"
          >
            {emote}
          </span>
        )}
        <span className={`robin-pet-facing facing-${facing}`}>
          <span className="robin-pet-figure">
            <Image
              className="robin-pet-celestial"
              src={assetBase === "local" ? "/robin-pet-celestial.png" : `${assetBase}/api/me/assets/robin-pet-celestial.png`}
              alt=""
              width={1024}
              height={1536}
              priority
              unoptimized
              draggable={false}
            />
            {activePoseAsset && (
              <Image
                key={activePoseAsset}
                className={`robin-pet-pose robin-pet-pose-${activePoseAsset}`}
                src={activePoseSrc}
                alt=""
                width={1024}
                height={1024}
                unoptimized
                draggable={false}
              />
            )}
            <span className="robin-pet-orb" aria-hidden="true">
              <span className="robin-pet-orb-ring ring-a" />
              <span className="robin-pet-orb-ring ring-b" />
              <Image
                className="robin-pet-avatar"
                src={assetBase === "local" ? "/robin-pet-avatar.png" : `${assetBase}/api/me/assets/robin-pet-avatar.png`}
                alt=""
                width={512}
                height={512}
                unoptimized
                draggable={false}
              />
              <i className="robin-pet-orb-star" />
            </span>
          </span>
        </span>
        <span className="robin-pet-signal" aria-hidden="true" />
      </button>
    </div>
  );
}
