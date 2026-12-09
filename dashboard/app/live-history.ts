import { useEffect, useState } from "react";

export type LiveSession = {
  id: string;
  sourceId: string;
  sourceName: string;
  roomKey?: string | null;
  title?: string;
  url?: string;
  startedAt: string;
  endedAt: string | null;
  incomplete?: boolean;
  round?: boolean;
  manual?: boolean;
};

export function liveSessionIdentity(session: LiveSession, roomNames: Record<string, string>) {
  const source = session.sourceName;
  if (session.sourceId !== "bili_live") return { name: source, source, roomDetail: "" };

  const platform = "B站直播";
  const room = String(session.roomKey || "");
  if (!/^\d+$/.test(room)) {
    return { name: source, source: platform, roomDetail: "房间：未记录\n" };
  }
  const savedName = source.startsWith(platform + " · ") ? source.slice(platform.length + 3).trim() : "";
  const name = savedName || roomNames[room] || "房间 " + room;
  return {
    name, source: platform,
    roomDetail: savedName || roomNames[room] ? name + " · 房间 " + room + "\n" : name + "\n",
  };
}

type LiveHistory = {
  firstDay: string;
  lastDay: string;
  sessions: LiveSession[];
};

export function useLiveHistory(url: string) {
  const [data, setData] = useState<LiveHistory | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const response = await fetch(url, { cache: "no-store", signal: controller.signal });
        if (!response.ok) throw new Error("无法读取开播记录");
        const history = await response.json() as LiveHistory;
        if (controller.signal.aborted) return;
        setData(history);
        setFailed(false);
      } catch {
        if (!controller.signal.aborted) setFailed(true);
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(refresh, 10000);
      }
    }
    void refresh();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [url]);
  return { data, failed };
}

export function historyDays(first: string, last: string, counts: Record<string, number>) {
  const days = [];
  const end = Date.parse(last + "T00:00:00Z");
  for (let ts = Date.parse(first + "T00:00:00Z"); ts <= end; ts += 86400000) {
    const key = new Date(ts).toISOString().slice(0, 10);
    days.push({ key, count: counts[key] || 0 });
  }
  return days;
}
