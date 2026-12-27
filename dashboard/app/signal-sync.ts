"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { requestJson } from "./monitor-api";
import { matchesAck, type NotificationAck, type SignalIdentity } from "./monitor-events";
import { roomSoundKey } from "./room-sound";

const key = "monitor-notification-pending-through";
function readCutoff() {
  try {
    const value = localStorage.getItem(key) || "";
    return Number.isFinite(Date.parse(value)) && Date.parse(value) <= Date.now() ? value : "";
  } catch { return ""; }
}
function website(occurredAt: string): NotificationAck {
  return { eventId: "*", source: "website", occurredAt };
}

type Signal = { id: string; relayEventId?: string; receivedAt?: string; sourceId: string;
  type: string; title: string; sourceName: string; detail?: string; url?: string };

export function signalNotice(event: Signal) {
  return {
    tone: event.type === "warning" ? "error" as const : event.type === "live_start" ? "live" as const : "ok" as const,
    text: event.type === "warning" ? event.sourceName + "：" + (event.detail || "监控状态异常") : event.title,
    kind: "signal" as const,
    eventId: event.id, relayEventId: event.relayEventId,
    receivedAt: event.receivedAt || new Date().toISOString(),
    soundKey: event.type === "live_start" || event.type === "live_end"
      ? roomSoundKey(event.sourceId, event.url || "") : undefined,
  };
}

export function useSignalSync(onAck: (action: NotificationAck) => void) {
  const pending = useRef("");
  const [revision, setRevision] = useState(0);
  const [failed, setFailed] = useState(false);
  const acknowledge = useCallback(() => {
    const through = new Date().toISOString();
    pending.current = through;
    try { localStorage.setItem(key, through); } catch { /* Retry in memory if storage is disabled. */ }
    onAck(website(through));
    setRevision(n => n + 1);
  }, [onAck]);

  const suppressed = useCallback((row: SignalIdentity) =>
    Boolean(pending.current && matchesAck(row, website(pending.current))), []);

  useEffect(() => {
    let closed = false;
    let timer = 0;
    let delay = 3000;
    const stored = readCutoff();
    if (stored > pending.current) pending.current = stored;
    const through = pending.current;
    if (!through) return;
    const send = async () => {
      try {
        const reply = await requestJson<{ ok?: boolean }>("/api/notifications/acknowledge", {
          method: "POST", body: JSON.stringify({ through }), signal: AbortSignal.timeout(10000),
        });
        if (!reply.ok) throw new Error("未收到确认回执");
        if (closed || pending.current !== through) return;
        try { if (readCutoff() === through) localStorage.removeItem(key); } catch { /* Idempotent cutoff. */ }
        pending.current = "";
        setFailed(false);
      } catch {
        if (closed || pending.current !== through) return;
        setFailed(true);
        timer = window.setTimeout(send, delay);
        delay = Math.min(60000, delay * 2);
      }
    };
    void send();
    return () => { closed = true; window.clearTimeout(timer); };
  }, [revision]);

  return { acknowledge, suppressed, failed };
}
