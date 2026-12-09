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

  apply(batch = {}) {
    const run = () => this.commit(batch);
    this.pendingSave = this.pendingSave.then(run, run);
    return this.pendingSave;
  }

  async commit({ events = [], updates = [], observations = {} }) {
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
        .sort((left, right) => String(right.timestamp).localeCompare(String(left.timestamp)))
        .slice(0, 5000);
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

    for (const [key, value] of Object.entries(observations)) {
      if (sameValue(next.observations[key], value)) continue;
      next.observations[key] = value;
      changed = true;
    }

    if (changed) {
      await this.writeToDisk(next);
      this.data = next;
    }
    return { added, updated };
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
