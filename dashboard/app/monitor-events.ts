import { startStateFallback } from "./state-fallback.mjs";

export type NotificationAck = { eventId: string; occurredAt?: string; source?: string };
export type SignalIdentity = { eventId?: string; relayEventId?: string; receivedAt?: string; kind?: string };

export function matchesAck(item: SignalIdentity, ack: NotificationAck) {
  if (item.kind !== "signal" || !ack?.eventId) return false;
  if (ack.eventId !== "*") return item.eventId === ack.eventId || item.relayEventId === ack.eventId;
  return ack.source === "website" && Date.parse(item.receivedAt || "") <= Date.parse(ack.occurredAt || "");
}

export function enqueueNotice<T extends SignalIdentity>(queue: T[], item: T) {
  if (item.eventId && queue.some(other => other.eventId === item.eventId)) return queue;
  const next = [...queue, item];
  // Keep at most five ordinary messages. Signals stay until explicitly acknowledged.
  const ordinary = next.filter(row => row.kind !== "signal");
  if (ordinary.length > 5) next.splice(next.indexOf(ordinary[0]), 1);
  return next;
}

export function storageEstimate(value: unknown) {
  const disk = value as { capture_seconds_left?: number; package_seconds_left?: number } | undefined;
  const capture = disk?.capture_seconds_left;
  const packaging = disk?.package_seconds_left;
  if (typeof capture !== "number" || !Number.isFinite(capture) || capture < 0) return "";
  const minutes = (seconds: number) => seconds < 60 ? "不足 1 分钟" : "约 " + Math.floor(seconds / 60) + " 分钟";
  const reserve = typeof packaging === "number" && Number.isFinite(packaging) && packaging < 1800
    ? (packaging <= 0 ? " · 打包空间不足" : " · 预留打包后可录" + minutes(packaging)) : "";
  return " · 可录" + minutes(capture) + reserve;
}

export function reconcileSignals<T extends SignalIdentity, Row extends { id: string; type: string; sourceId: string }>(
  queue: T[], rows: Row[], snapshot: boolean, toNotice: (value: Row) => T, suppressed: (value: T) => boolean,
) {
  if (snapshot) {
    const ids = new Set(rows.map(row => row.id));
    queue = queue.filter(item => item.kind !== "signal" || ids.has(item.eventId || ""));
  }
  for (const row of rows) {
    const prefix = "status:" + row.sourceId + ":";
    if (row.id.startsWith(prefix) && (row.type === "recovery" || row.type === "warning")) {
      queue = queue.filter(item => item.kind !== "signal" || !item.eventId?.startsWith(prefix));
      if (row.type === "recovery") continue; // Keep recovery in the timeline, silence the resolved alert.
    }
    const notice = toNotice(row);
    if (!suppressed(notice)) queue = enqueueNotice(queue, notice);
  }
  return queue;
}

export function subscribeMonitorEvents<State, Control, Timeline>(url: string, handlers: {
  loadState: (signal: AbortSignal) => Promise<unknown>;
  state: (value: State) => void;
  control: (value: Control) => void;
  timeline: (value: Timeline) => void;
  timelineUpdate: (value: Timeline) => void;
  acknowledge: (ack: NotificationAck) => void;
  snapshot?: (events: Timeline[]) => void;
  connected: (value: boolean) => void;
}) {
  const events = new EventSource(url);
  const fallback = startStateFallback(handlers.loadState);
  let closed = false;
  const listen = <Value>(name: string, receive: (value: Value) => void, invalid?: () => void) => {
    events.addEventListener(name, (event) => {
      if (closed) return;
      try {
        receive(JSON.parse((event as MessageEvent).data) as Value);
      } catch {
        invalid?.();
      }
    });
  };
  listen<State>("state", (state) => {
    handlers.state(state);
    fallback.reset();
    handlers.connected(true);
  }, () => handlers.connected(false));
  listen("control", handlers.control);
  listen("timeline", handlers.timeline);
  listen("timeline-update", handlers.timelineUpdate);
  listen<NotificationAck>("notification-ack", ack => {
    if (typeof ack?.eventId === "string" && ack.eventId) handlers.acknowledge(ack);
  });
  listen<Timeline[]>("notification-snapshot", rows => {
    if (Array.isArray(rows)) handlers.snapshot?.(rows);
  });
  events.onopen = () => { if (!closed) handlers.connected(true); };
  events.onerror = () => { if (!closed) handlers.connected(false); };
  return () => {
    closed = true;
    events.close();
    fallback.stop();
  };
}
