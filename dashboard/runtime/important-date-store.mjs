import { RequestError } from "./http-request.mjs";
import { createHash } from "node:crypto";
import { mkdir, readFile, rename, writeFile } from "node:fs/promises";
import path from "node:path";

const EVENT_KEYWORDS = [
  "生日", "周年", "纪念日", "纪念", "首播", "初配信", "出道", "开播",
  "比赛", "决赛", "演出", "活动", "见面会", "发售", "上映", "发布会", "发布", "考试",
];

const YEARLY_KEYWORDS = ["生日", "周年", "纪念日", "纪念", "首播", "初配信", "出道"];
const DISABLED_PATTERN = /(?:不用|无需|不要|取消)提醒|仅备注|只备注/;

function hash(value) {
  return createHash("sha256").update(String(value)).digest("hex").slice(0, 20);
}

function chineseNumber(value) {
  const text = String(value || "").trim();
  if (/^\d+$/.test(text)) return Number(text);
  const digits = { 零: 0, 〇: 0, 一: 1, 二: 2, 两: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9 };
  if (text === "十") return 10;
  if (text.includes("十")) {
    const [left, right] = text.split("十");
    return (left ? digits[left] ?? 0 : 1) * 10 + (right ? digits[right] ?? 0 : 0);
  }
  return digits[text] ?? 0;
}

function validDate(year, month, day) {
  const date = new Date(Date.UTC(year, month - 1, day));
  return date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day;
}

function datePartsInShanghai(value) {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(value);
  const take = (type) => Number(parts.find((part) => part.type === type)?.value || 0);
  return { year: take("year"), month: take("month"), day: take("day") };
}

function serial(year, month, day) {
  return Math.floor(Date.UTC(year, month - 1, day) / 86400000);
}

function fromSerial(value) {
  const date = new Date(value * 86400000);
  return {
    year: date.getUTCFullYear(),
    month: date.getUTCMonth() + 1,
    day: date.getUTCDate(),
  };
}

function dateKey(value) {
  return `${value.year}-${String(value.month).padStart(2, "0")}-${String(value.day).padStart(2, "0")}`;
}

function splitClauses(note) {
  return String(note || "")
    .replace(/，(?=\s*(?:\d{4}\s*年\s*)?\d{1,2}\s*月\s*\d{1,2}\s*日?)/g, "；")
    .split(/[；;。\n]+/)
    .map((part) => part.trim())
    .filter(Boolean);
}

function findDate(clause) {
  const chinese = clause.match(/(?:(\d{4})\s*年\s*)?(\d{1,2})\s*月\s*(\d{1,2})\s*日?/);
  if (chinese) {
    return { raw: chinese[0], year: chinese[1] ? Number(chinese[1]) : null, month: Number(chinese[2]), day: Number(chinese[3]) };
  }
  const numeric = clause.match(/(?:(\d{4})[-/.])?(\d{1,2})[-/.](\d{1,2})(?!\d)/);
  if (!numeric) return null;
  return { raw: numeric[0], year: numeric[1] ? Number(numeric[1]) : null, month: Number(numeric[2]), day: Number(numeric[3]) };
}

function reminderLeadDays(clause) {
  if (/提前\s*(?:一|1)\s*周/.test(clause)) return 7;
  const match = clause.match(/提前\s*([零〇一二两三四五六七八九十\d]+)\s*(天|日|周)/);
  if (!match) return 0;
  const amount = Math.min(30, Math.max(0, chineseNumber(match[1])));
  return match[2] === "周" ? amount * 7 : amount;
}

function reminderLabel(clause, rawDate, keyword) {
  const cleaned = clause
    .replace(rawDate, "")
    .replace(/(?:当天|提前\s*[零〇一二两三四五六七八九十\d]+\s*(?:天|日|周))?\s*(?:再)?提醒(?:我|一下)?/g, "")
    .replace(/每年|仅今年|只提醒一次|一次性/g, "")
    .replace(DISABLED_PATTERN, "")
    .replace(/[，,：:\s]+/g, " ")
    .trim()
    .replace(/^(?:是|在|为)\s*/u, "")
    .replace(/(?:是|在|为)$/u, "")
    .trim();
  return (cleaned || keyword || "重要日子").slice(0, 60);
}

export function parseImportantDateNote(note) {
  const rules = [];
  for (const clause of splitClauses(note)) {
    const date = findDate(clause);
    const keyword = EVENT_KEYWORDS.find((item) => clause.includes(item));
    if (!date || !keyword) continue;
    const checkYear = date.year || 2024;
    if (date.month < 1 || date.month > 12 || date.day < 1 || date.day > 31 || !validDate(checkYear, date.month, date.day)) continue;
    const disabled = DISABLED_PATTERN.test(clause);
    const explicitOnce = /仅今年|只提醒一次|一次性/.test(clause);
    const yearly = !explicitOnce && (/每年/.test(clause) || (!date.year && YEARLY_KEYWORDS.some((item) => clause.includes(item))));
    const rule = {
      id: hash(`${clause}|${date.year || "yearly"}|${date.month}|${date.day}`),
      label: reminderLabel(clause, date.raw, keyword),
      sourceText: clause,
      keyword,
      year: date.year,
      month: date.month,
      day: date.day,
      leadDays: reminderLeadDays(clause),
      repeat: yearly ? "yearly" : "once",
      enabled: !disabled,
      decoration: keyword === "生日" ? "gift" : /上映|演出|比赛|活动|见面会/.test(keyword) ? "ticket" : "letter",
    };
    rules.push(rule);
  }
  return rules;
}

function occurrencesFor(rule, today) {
  if (rule.repeat === "once") {
    const year = rule.year || today.year;
    return validDate(year, rule.month, rule.day) ? [{ year, month: rule.month, day: rule.day }] : [];
  }
  const candidates = [];
  for (const year of [today.year, today.year + 1]) {
    if (validDate(year, rule.month, rule.day)) candidates.push({ year, month: rule.month, day: rule.day });
  }
  return candidates;
}

function reminderMessage(targetTitle, rule, occurrence, todaySerial) {
  const remaining = serial(occurrence.year, occurrence.month, occurrence.day) - todaySerial;
  if (remaining <= 0) return `今天 · ${targetTitle}的${rule.label}`;
  return `还有 ${remaining} 天 · ${targetTitle}的${rule.label}`;
}

export class ImportantDateStore {
  constructor({ filePath, nowProvider = () => new Date() }) {
    this.filePath = filePath;
    this.nowProvider = nowProvider;
    this.state = { acknowledged: {} };
    this.writeQueue = Promise.resolve();
  }

  async init() {
    await mkdir(path.dirname(this.filePath), { recursive: true });
    try {
      const parsed = JSON.parse(await readFile(this.filePath, "utf8"));
      this.state = { acknowledged: parsed?.acknowledged && typeof parsed.acknowledged === "object" ? parsed.acknowledged : {} };
    } catch (error) {
      if (error?.code !== "ENOENT") throw error;
      await this.persist();
    }
  }

  preview(note) {
    return { rules: parseImportantDateNote(note) };
  }

  payload(services, value = this.nowProvider()) {
    const today = datePartsInShanghai(value);
    const todaySerial = serial(today.year, today.month, today.day);
    const due = [];
    const recognized = [];
    for (const [serviceId, service] of Object.entries(services || {})) {
      for (const target of service?.targets || []) {
        const rules = parseImportantDateNote(target?.data?.note);
        if (rules.length) recognized.push({ serviceId, targetKey: target.key, count: rules.length });
        for (const rule of rules.filter((item) => item.enabled)) {
          for (const occurrence of occurrencesFor(rule, today)) {
            const occurrenceSerial = serial(occurrence.year, occurrence.month, occurrence.day);
            const notifySerial = occurrenceSerial - rule.leadDays;
            if (todaySerial < notifySerial || todaySerial > occurrenceSerial) continue;
            const id = hash(`${serviceId}|${target.key}|${rule.id}|${dateKey(occurrence)}|${rule.leadDays}`);
            if (this.state.acknowledged[id]) continue;
            due.push({
              id,
              serviceId,
              targetKey: String(target.key),
              targetTitle: String(target.data?.streamerName || target.data?.name || target.data?.displayName || target.title || "关注对象"),
              label: rule.label,
              sourceText: rule.sourceText,
              decoration: rule.decoration,
              occurrenceDate: dateKey(occurrence),
              remindDate: dateKey(fromSerial(notifySerial)),
              leadDays: rule.leadDays,
              message: reminderMessage(String(target.data?.streamerName || target.data?.name || target.data?.displayName || target.title || "关注对象"), rule, occurrence, todaySerial),
            });
          }
        }
      }
    }
    due.sort((left, right) => left.occurrenceDate.localeCompare(right.occurrenceDate) || left.targetTitle.localeCompare(right.targetTitle, "zh-CN"));
    return { generatedAt: value.toISOString(), due, recognized };
  }

  async acknowledge(id) {
    const key = String(id || "").trim();
    if (!/^[a-f0-9]{20}$/.test(key)) throw new RequestError("提醒编号无效");
    const timestamp = this.nowProvider().toISOString();
    await this.persist((state) => {
      const entries = Object.entries({ ...state.acknowledged, [key]: timestamp })
        .sort((a, b) => String(b[1]).localeCompare(String(a[1]))).slice(0, 1000);
      return { acknowledged: Object.fromEntries(entries) };
    });
    return { ok: true, id: key };
  }

  async persist(update = (state) => state) {
    const run = async () => {
      const next = update(this.state);
      const temporary = `${this.filePath}.${process.pid}.tmp`;
      await writeFile(temporary, `${JSON.stringify(next, null, 2)}\n`, "utf8");
      await rename(temporary, this.filePath);
      this.state = next;
    };
    this.writeQueue = this.writeQueue.then(run, run);
    return this.writeQueue;
  }
}
