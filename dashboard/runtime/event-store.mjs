import { randomUUID } from "node:crypto";
import { mkdir, readFile, rename } from "node:fs/promises";
import path from "node:path";

function sameValue(left, right) {
  return JSON.stringify(left) === JSON.stringify(right);
}

export class TimelineStore {
  constructor(filePath) {
    this.filePath = filePath;
    this.data = { version: 1, events: [], observations: {} };
    this.pendingSave = Promise.resolve();
  }

  async init() {
    try {
      const parsed = JSON.parse(await readFile(this.filePath, "utf8"));
      this.data = {
        version: 1,
        events: Array.isArray(parsed.events) ? parsed.events : [],
        observations: parsed.observations && typeof parsed.observations === "object"
          ? parsed.observations
          : {},
      };
    } catch {
      this.data = { version: 1, events: [], observations: {} };
    }
    return this;
  }

  list({ limit, type = "" } = {}) {
    const rows = type
      ? this.data.events.filter((event) => event.type === type)
      : this.data.events;
    if (limit === undefined || limit === null || limit === "") return rows;
    const safeLimit = Math.max(1, Number(limit) || 1);
    return rows.slice(0, safeLimit);
  }

  observation(key) {
    return this.data.observations[key];
  }

  unread() {
    // Entries that predate this feature stay in history and never ring on upgrade.
    const indexed = new Map(this.data.events.map(event => [event.id, event]));
    return (this.observation("signals")?.pending || []).flatMap(([id, receivedAt]) => {
      const event = indexed.get(id);
      return event ? [{ ...event, receivedAt }] : [];
    });
  }

  apply(batch = {}) {
    const run = () => this.commit(batch);
    this.pendingSave = this.pendingSave.then(run, run);
    return this.pendingSave;
  }

  async commit({ events = [], updates = [], observations = {}, notify = false, ack = null }) {
    const next = { ...this.data, events: [...this.data.events], observations: { ...this.data.observations } };
    const existing = new Set(next.events.map((event) => event.id));
    const added = [];
    for (const event of events) {
      if (!event?.id || existing.has(event.id)) continue;
      existing.add(event.id);
      added.push(event);
    }

    let changed = added.length > 0;
    if (added.length) {
      next.events = [...added, ...next.events]
        .sort((left, right) => String(right.timestamp).localeCompare(String(left.timestamp)));
    }

    const updated = [];
    if (updates.length) {
      const indexes = new Map(next.events.map((event, index) => [event.id, index]));
      for (const event of updates) {
        const index = indexes.get(event?.id);
        if (index === undefined || sameValue(next.events[index], event)) continue;
        next.events[index] = event;
        updated.push(event);
        changed = true;
      }
      if (updated.length) {
        next.events.sort((left, right) => String(right.timestamp).localeCompare(String(left.timestamp)));
      }
    }

    const signals = [];
    if ((notify && added.length) || ack) {
      const prior = this.observation("signals") || {};
      const now = Date.now();
      const receivedAt = new Date(Math.max(now, (prior.through || 0) + 1)).toISOString();
      const recent = new Map((prior.recent || []).filter(([, at]) => now - at < 86400000));
      let through = prior.through || 0;
      if (ack?.source === "website" && ack.eventId === "*") {
        const cutoff = Date.parse(ack.occurredAt);
        if (Number.isFinite(cutoff)) through = Math.max(through, Math.min(now, cutoff));
      } else if (ack?.eventId && ack.eventId !== "*") {
        // The phone can acknowledge before the desktop's next poll.
        if (!recent.has(ack.eventId)) recent.set(ack.eventId, now);
      }
      const indexed = new Map(next.events.map(event => [event.id, event]));
      const readable = (event, at) => event && Date.parse(at) > through &&
        !recent.has(event.id) && !(event.relayEventId && recent.has(event.relayEventId));
      const statusChanges = new Set(added.filter(row =>
        (row.type === "recovery" || row.type === "warning") && row.id.startsWith("status:" + row.sourceId + ":")
      ).map(row => row.sourceId));
      const pending = (prior.pending || []).filter(([id, at]) => {
        const previous = indexed.get(id);
        return readable(previous, at) && !(previous.type === "warning" &&
          id.startsWith("status:" + previous.sourceId + ":") && statusChanges.has(previous.sourceId));
      });
      if (notify) {
        for (const event of added) {
          if (!readable(event, receivedAt)) continue;
          if (["live_start", "live_end", "dynamic", "warning"].includes(event.type)) {
            pending.push([event.id, receivedAt]);
          }
          signals.push({ ...event, receivedAt });
        }
      }
      observations = { ...observations, signals: { pending, through, recent: [...recent].slice(-2000) } };
    }

    for (const [key, value] of Object.entries(observations)) {
      if (sameValue(next.observations[key], value)) continue;
      next.observations[key] = value;
      changed = true;
    }

    if (changed) {
      if (next.events.length > 5000) {
        const pinned = new Set((next.observations.signals?.pending || []).map(([id]) => id));
        next.events = next.events.filter((row, index) => index < 5000 || pinned.has(row.id));
      }
      await this.writeToDisk(next);
      this.data = next;
    }
    return { added, updated, signals };
  }

  save() {
    const run = () => this.writeToDisk(this.data);
    this.pendingSave = this.pendingSave.then(run, run);
    return this.pendingSave;
  }

  async writeToDisk(data = this.data) {
    await mkdir(path.dirname(this.filePath), { recursive: true });
    const temporaryPath = `${this.filePath}.${randomUUID()}.tmp`;
    const { open } = await import("node:fs/promises");
    const handle = await open(temporaryPath, "w");
    try {
      await handle.writeFile(JSON.stringify(data, null, 2), "utf8");
      await handle.datasync();
    } finally {
      await handle.close();
    }
    await rename(temporaryPath, this.filePath);
  }
}
