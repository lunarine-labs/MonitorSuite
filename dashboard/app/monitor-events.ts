import { startStateFallback } from "./state-fallback.mjs";

export function subscribeMonitorEvents<State, Control, Timeline>(url: string, handlers: {
  loadState: (signal: AbortSignal) => Promise<unknown>;
  state: (value: State) => void;
  control: (value: Control) => void;
  timeline: (value: Timeline) => void;
  timelineUpdate: (value: Timeline) => void;
  acknowledge: () => void;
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
  events.addEventListener("notification-ack", () => { if (!closed) handlers.acknowledge(); });
  events.onopen = () => { if (!closed) handlers.connected(true); };
  events.onerror = () => { if (!closed) handlers.connected(false); };
  return () => {
    closed = true;
    events.close();
    fallback.stop();
  };
}
