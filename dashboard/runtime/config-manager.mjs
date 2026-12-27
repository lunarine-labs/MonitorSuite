import { RequestError } from "./http-request.mjs";
import { createHash, randomUUID } from "node:crypto";
import {
  mkdir,
  open,
  readFile,
  readdir,
  rename,
  rm,
  stat,
  unlink,
  writeFile,
} from "node:fs/promises";
import path from "node:path";
import YAML from "yaml";

const PREVIEW_TTL_MS = 5 * 60 * 1000;

function sha256(value) {
  return createHash("sha256").update(value).digest("hex");
}

function lineEndingOf(value) {
  return value.includes("\r\n") ? "\r\n" : "\n";
}

function keepLineEndings(value, newline) {
  return value.replace(/\r?\n/g, newline);
}

function safeId(value) {
  return String(value).replace(/[^a-zA-Z0-9_.-]/g, "-").slice(0, 80);
}

function parseInteger(value, label) {
  const parsed = Number(value);
  if (!Number.isSafeInteger(parsed) || parsed <= 0) {
    throw new RequestError(`${label} 必须是正整数`);
  }
  return parsed;
}

function cleanText(value, label, max = 80) {
  const text = String(value ?? "").trim();
  if (!text) throw new RequestError(`${label}不能为空`);
  if (text.length > max) throw new RequestError(`${label}不能超过 ${max} 个字符`);
  return text;
}

function cleanOptionalText(value, label, max = 1200) {
  const text = String(value ?? "").trim();
  if (text.length > max) throw new RequestError(`${label}不能超过 ${max} 个字符`);
  return text;
}

function cleanStringList(value, label) {
  if (value == null || value === "") return [];
  const list = Array.isArray(value)
    ? value
    : String(value)
        .split(/[，,\n]/)
        .map((item) => item.trim())
        .filter(Boolean);
  if (list.length > 20) throw new RequestError(`${label}最多 20 项`);
  return [...new Set(list.map((item) => cleanText(item, label, 40)))];
}

const DOUYIN_NOTE_PREFIX = "# MONITOR-NOTE ";

function douyinLineId(line) {
  return sha256(normalizedDouyinUrl(line) || String(line).trim()).slice(0, 16);
}

function decodeDouyinNote(value) {
  try { return Buffer.from(String(value || ""), "base64url").toString("utf8"); } catch { return ""; }
}

function douyinNoteComments(lines) {
  const notes = new Map();
  for (const line of lines) {
    const match = String(line).trim().match(/^#\s*MONITOR-NOTE\s+([a-f0-9]{16})\s+([A-Za-z0-9_-]+)$/i);
    if (match) notes.set(match[1].toLowerCase(), decodeDouyinNote(match[2]));
  }
  return notes;
}

function formatDouyinNoteComment(targetKey, note) {
  return note ? `${DOUYIN_NOTE_PREFIX}${targetKey} ${Buffer.from(note, "utf8").toString("base64url")}` : "";
}

function splitDouyinLine(line) {
  // The existing recorder accepts optional human notes after a comma, for
  // example `https://live.douyin.com/123,主播: 某某`.
  const match = String(line).trim().match(/^(https?:\/\/[^,\s]+)(?:\s*,\s*(.*))?$/i);
  return match
    ? { urlText: match[1], note: match[2] || "" }
    : { urlText: String(line).trim(), note: "" };
}

function douyinAnnotations(note) {
  const result = { streamerName: "", note: "" };
  for (const segment of String(note || "").split(/[，,]/).map((item) => item.trim()).filter(Boolean)) {
    const streamer = segment.match(/^主播[:：]\s*(.+)$/);
    const remark = segment.match(/^备注[:：]\s*(.+)$/);
    if (streamer) result.streamerName = streamer[1].trim();
    else if (remark) result.note = remark[1].trim();
  }
  return result;
}

function formatDouyinLine(urlText, streamerName) {
  const annotations = [];
  if (streamerName) annotations.push(`主播: ${streamerName}`);
  return `${urlText}${annotations.length ? `,${annotations.join(",")}` : ""}`;
}

function normalizedDouyinUrl(line) {
  try {
    return new URL(splitDouyinLine(line).urlText).href;
  } catch {
    return "";
  }
}

function summarizeUrl(line) {
  try {
    const { urlText, note } = splitDouyinLine(line);
    const url = new URL(urlText);
    let location = `${url.pathname || "/"}${url.search}`;
    try {
      location = decodeURIComponent(location);
    } catch {
      // A malformed percent escape should not make the whole config unreadable.
    }
    return {
      title: url.hostname.replace(/^www\./, ""),
      subtitle: `${location}${note ? ` · ${note}` : ""}`.slice(0, 120),
    };
  } catch {
    return { title: "直播地址", subtitle: line.slice(0, 120) };
  }
}

export class ConfigManager {
  constructor({ services, backupRoot, now = () => new Date(), biliRoomResolver = null, biliUserResolver = null }) {
    this.services = services;
    this.backupRoot = backupRoot;
    this.now = now;
    this.biliRoomResolver = biliRoomResolver;
    this.biliUserResolver = biliUserResolver;
    this.previews = new Map();
    this.writing = new Set();
  }

  service(serviceId) {
    const service = this.services[serviceId];
    if (!service) throw new RequestError("未知的监控服务");
    return service;
  }

  async readSource(serviceId) {
    const service = this.service(serviceId);
    const content = await readFile(service.configPath, "utf8");
    return { service, content, hash: sha256(content) };
  }

  async listTargets() {
    const entries = await Promise.all(
      Object.keys(this.services).map(async (serviceId) => {
        const { service, content, hash } = await this.readSource(serviceId);
        let targets = this.parseTargets(service, content);
        if (service.kind === "bili-dynamic" && this.biliUserResolver) {
          targets = await Promise.all(targets.map(async (target) => {
            try {
              const metadata = await this.biliUserResolver(target.data.mid);
              if (!metadata?.avatarUrl) return target;
              return { ...target, data: { ...target.data, avatarUrl: metadata.avatarUrl } };
            } catch {
              return target;
            }
          }));
        }
        if (service.kind === "bili-live" && this.biliRoomResolver) {
          targets = await Promise.all(targets.map(async (target) => {
            try {
              const metadata = await this.biliRoomResolver(target.data.roomId);
              if (!metadata?.name) return target;
              return {
                ...target,
                title: metadata.name,
                data: {
                  ...target.data,
                  streamerName: metadata.name,
                  avatarUrl: metadata.avatarUrl || "",
                },
              };
            } catch {
              return target;
            }
          }));
        }
        return [
          serviceId,
          {
            id: serviceId,
            name: service.name,
            source: service.configPath,
            revision: hash.slice(0, 12),
            requiresRestart: Boolean(service.requiresRestart),
            recordAll: service.kind === "bili-live"
              ? Boolean((JSON.parse(content) ?? {}).record_all_rooms)
              : undefined,
            targets,
          },
        ];
      }),
    );
    return Object.fromEntries(entries);
  }

  parseTargets(service, content) {
    if (service.kind === "bili-dynamic") {
      const config = YAML.parse(content) ?? {};
      return (config.watch_list ?? []).map((target) => ({
        key: String(target.mid),
        title: String(target.name || target.mid),
        subtitle: `UID ${target.mid} · ${target.level || "L1"}`,
        data: {
          mid: String(target.mid),
          name: String(target.name || ""),
          level: String(target.level || "L1"),
          keywords: Array.isArray(target.keywords) ? target.keywords : [],
          exclude: Array.isArray(target.exclude) ? target.exclude : [],
          note: String(target.note || ""),
        },
      }));
    }

    if (service.kind === "bili-live") {
      const config = JSON.parse(content);
      const noAutoOpen = new Set((config.no_auto_open_rooms ?? []).map(Number));
      const recordRooms = new Set((config.record_rooms ?? []).map(Number));
      const excluded = new Set((config.record_excluded_rooms ?? []).map(Number));
      const records = (room) => config.record_all_rooms ? !excluded.has(Number(room)) : recordRooms.has(Number(room));
      const roomNotes = config.room_notes ?? {};
      return (config.rooms ?? []).map((room) => ({
        key: String(room),
        title: `直播间 ${room}`,
        subtitle: (noAutoOpen.has(Number(room)) ? "监控 · 不自动打开" : "监控 · 跟随全局打开设置") + (records(room) ? " · 录制中" : ""),
        data: { roomId: Number(room), noAutoOpen: noAutoOpen.has(Number(room)), record: records(room), note: String(roomNotes[String(room)] || "") },
      }));
    }

    if (service.kind === "twitch-live") {
      const config = JSON.parse(content);
      return (config.channels ?? []).map((channel) => {
        const value = typeof channel === "string" ? { login: channel } : channel;
        const login = String(value.login || "").toLowerCase();
        const title = String(value.display_name || login || "Twitch 主播");
        return {
          key: login,
          title,
          subtitle: `Twitch直播 · twitch.tv/${login}` + (value.record === false ? " · 不录制" : " · 开播自动录制"),
          data: {
            login,
            displayName: String(value.display_name || ""),
            record: value.record !== false,
            note: String(value.note || ""),
          },
        };
      }).filter((target) => target.key);
    }

    const lines = content.split(/\r?\n/);
    const savedNotes = douyinNoteComments(lines);
    return lines
      .map((line) => line.trim())
      .filter((line) => line && !line.startsWith("#") && !line.startsWith(";"))
      .map((line) => {
        const { urlText, note } = splitDouyinLine(line);
        const annotations = douyinAnnotations(note);
        const summary = summarizeUrl(line);
        return {
          key: douyinLineId(line),
          title: summary.title,
          subtitle: summary.subtitle,
          data: { url: urlText, streamerName: annotations.streamerName, note: savedNotes.get(douyinLineId(line)) || annotations.note },
        };
      });
  }

  mutate(service, content, request) {
    const action = request.action;
    if (!["add", "remove", "update", "record-all"].includes(action)) {
      throw new RequestError("只允许添加、调整或移除监控目标");
    }
    if (action === "record-all" && service.kind !== "bili-live") {
      throw new RequestError("全局录制开关只适用于 B站直播间");
    }

    if (service.kind === "bili-dynamic") {
      const newline = lineEndingOf(content);
      const document = YAML.parseDocument(content);
      if (document.errors.length) throw new Error("动态监控 YAML 配置无法解析");
      let list = document.get("watch_list", true);
      if (!list) {
        document.set("watch_list", []);
        list = document.get("watch_list", true);
      }
      if (!Array.isArray(list.items)) throw new Error("watch_list 不是有效列表");

      if (action === "add") {
        const mid = cleanText(request.target?.mid, "UID", 20);
        if (!/^\d+$/.test(mid)) throw new RequestError("UID 只能包含数字");
        const current = this.parseTargets(service, content);
        if (current.some((target) => target.key === mid)) throw new RequestError("该 UID 已存在");
        const level = cleanText(request.target?.level || "L1", "等级", 10).toUpperCase();
        if (!["L1", "L2", "L3"].includes(level)) {
          throw new RequestError("等级只允许 L1、L2 或 L3");
        }
        const target = {
          mid,
          name: cleanText(request.target?.name, "名称", 40),
          level,
          keywords: cleanStringList(request.target?.keywords, "关键词"),
          exclude: cleanStringList(request.target?.exclude, "排除词"),
          note: cleanOptionalText(request.target?.note, "备注"),
        };
        list.add(document.createNode(target));
        return {
          content: keepLineEndings(document.toString({ lineWidth: 0 }), newline),
          summary: `添加动态监控：${target.name}（UID ${mid}）`,
        };
      }

      if (action === "update") {
        const key = cleanText(request.targetKey, "目标", 30);
        const item = list.items.find((entry) => String(entry?.get?.("mid") ?? "") === key);
        if (!item) throw new RequestError("未找到要调整的 UID");
        const level = cleanText(request.target?.level || "L1", "等级", 10).toUpperCase();
        if (!["L1", "L2", "L3"].includes(level)) throw new RequestError("等级只允许 L1、L2 或 L3");
        item.set("name", cleanText(request.target?.name, "名称", 40));
        item.set("level", level);
        item.set("keywords", cleanStringList(request.target?.keywords, "关键词"));
        item.set("exclude", cleanStringList(request.target?.exclude, "排除词"));
        const note = cleanOptionalText(request.target?.note, "备注");
        if (note) item.set("note", note); else item.delete("note");
        return {
          content: keepLineEndings(document.toString({ lineWidth: 0 }), newline),
          summary: `调整动态监控：${request.target.name}（UID ${key}）`,
        };
      }

      const key = cleanText(request.targetKey, "目标", 30);
      const index = list.items.findIndex((item) => String(item?.get?.("mid") ?? "") === key);
      if (index < 0) throw new RequestError("未找到要移除的 UID");
      list.items.splice(index, 1);
      return {
        content: keepLineEndings(document.toString({ lineWidth: 0 }), newline),
        summary: `移除动态监控 UID ${key}`,
      };
    }

    if (service.kind === "bili-live") {
      const newline = lineEndingOf(content);
      const config = JSON.parse(content);
      const rooms = (config.rooms ?? []).map(Number);
      const noAutoOpen = new Set((config.no_auto_open_rooms ?? []).map(Number));
      const recordRooms = new Set((config.record_rooms ?? []).map(Number));
      const roomNotes = { ...(config.room_notes ?? {}) };

      if (action === "record-all") {
        const enabled = Boolean(request.enabled);
        config.record_all_rooms = enabled;
        delete config.record_excluded_rooms;
        config.record_rooms = enabled ? [...rooms] : [];
        return {
          content: keepLineEndings(`${JSON.stringify(config, null, 2)}\n`, newline),
          summary: enabled ? "开启全部 B站直播整场录制" : "关闭全部 B站直播整场录制",
        };
      }

      if (action === "add") {
        const roomId = parseInteger(request.target?.roomId, "直播间号");
        if (rooms.includes(roomId)) throw new RequestError("该直播间已经存在");
        rooms.push(roomId);
        if (request.target?.noAutoOpen) noAutoOpen.add(roomId);
        if (config.record_all_rooms || request.target?.record) recordRooms.add(roomId);
        const note = cleanOptionalText(request.target?.note, "备注");
        if (note) roomNotes[String(roomId)] = note;
        config.rooms = rooms;
        config.no_auto_open_rooms = [...noAutoOpen];
        config.record_rooms = [...recordRooms];
        config.room_notes = roomNotes;
        return {
          content: keepLineEndings(`${JSON.stringify(config, null, 2)}\n`, newline),
          summary: `添加 B站直播间 ${roomId}` + (config.record_all_rooms || request.target?.record ? "（整场录制）" : ""),
        };
      }

      if (action === "update") {
        const roomId = parseInteger(request.targetKey, "直播间号");
        if (!rooms.includes(roomId)) throw new RequestError("未找到要调整的直播间");
        if (request.target?.noAutoOpen) noAutoOpen.add(roomId); else noAutoOpen.delete(roomId);
        if (config.record_all_rooms) {
          const excluded = new Set((config.record_excluded_rooms ?? []).map(Number));
          if (request.target?.record) excluded.delete(roomId); else excluded.add(roomId);
          config.record_excluded_rooms = [...excluded];
        }
        if (request.target?.record) recordRooms.add(roomId); else recordRooms.delete(roomId);
        const note = cleanOptionalText(request.target?.note, "备注");
        if (note) roomNotes[String(roomId)] = note; else delete roomNotes[String(roomId)];
        config.no_auto_open_rooms = [...noAutoOpen];
        config.record_rooms = [...recordRooms];
        config.room_notes = roomNotes;
        return {
          content: keepLineEndings(`${JSON.stringify(config, null, 2)}\n`, newline),
          summary: `调整 B站直播间 ${roomId}` + (request.target?.record ? "（整场录制）" : ""),
        };
      }

      const roomId = parseInteger(request.targetKey, "直播间号");
      if (!rooms.includes(roomId)) throw new RequestError("未找到要移除的直播间");
      config.rooms = rooms.filter((room) => room !== roomId);
      if (Array.isArray(config.record_excluded_rooms))
        config.record_excluded_rooms = config.record_excluded_rooms.filter((room) => Number(room) !== roomId);
      config.no_auto_open_rooms = [...noAutoOpen].filter((room) => room !== roomId);
      config.record_rooms = [...recordRooms].filter((room) => room !== roomId);
      delete roomNotes[String(roomId)];
      config.room_notes = roomNotes;
      return {
        content: keepLineEndings(`${JSON.stringify(config, null, 2)}\n`, newline),
        summary: `移除 B站直播间 ${roomId}`,
      };
    }

    if (service.kind === "twitch-live") {
      const newline = lineEndingOf(content);
      const config = JSON.parse(content);
      const channels = Array.isArray(config.channels) ? config.channels.map((item) => typeof item === "string" ? { login: item } : { ...item }) : [];
      const cleanLogin = (value) => {
        const login = cleanText(value, "Twitch 用户名", 25).toLowerCase().replace(/^@/, "");
        if (!/^[a-z0-9_]+$/.test(login)) throw new RequestError("Twitch 用户名只能包含字母、数字和下划线");
        return login;
      };
      if (action === "record-all") throw new RequestError("Twitch 暂不支持全局录制开关");
      if (action === "add") {
        const login = cleanLogin(request.target?.login);
        if (channels.some((item) => String(item.login || "").toLowerCase() === login)) throw new RequestError("该 Twitch 主播已经存在");
        channels.push({
          login,
          display_name: cleanOptionalText(request.target?.displayName, "显示名称", 40),
          record: request.target?.record !== false,
          note: cleanOptionalText(request.target?.note, "备注", 1200),
        });
        config.channels = channels;
        return {
          content: keepLineEndings(`${JSON.stringify(config, null, 2)}\n`, newline),
          summary: `添加 Twitch 主播：${login}`,
        };
      }
      const targetKey = cleanLogin(request.targetKey);
      const index = channels.findIndex((item) => String(item.login || "").toLowerCase() === targetKey);
      if (index < 0) throw new RequestError("未找到要调整的 Twitch 主播");
      if (action === "update") {
        channels[index] = {
          ...channels[index],
          display_name: cleanOptionalText(request.target?.displayName, "显示名称", 40),
          record: request.target?.record !== false,
          note: cleanOptionalText(request.target?.note, "备注", 1200),
        };
        config.channels = channels;
        return {
          content: keepLineEndings(`${JSON.stringify(config, null, 2)}\n`, newline),
          summary: `调整 Twitch 主播：${targetKey}`,
        };
      }
      config.channels = channels.filter((_, itemIndex) => itemIndex !== index);
      return {
        content: keepLineEndings(`${JSON.stringify(config, null, 2)}\n`, newline),
        summary: `移除 Twitch 主播：${targetKey}`,
      };
    }

    const newline = lineEndingOf(content);
    const lines = content.split(/\r?\n/);
    if (action === "add") {
      const rawUrl = cleanText(request.target?.url, "直播地址", 2048);
      const { urlText, note: rawAnnotations } = splitDouyinLine(rawUrl);
      const pastedAnnotations = douyinAnnotations(rawAnnotations);
      let url;
      try {
        url = new URL(urlText);
      } catch {
        throw new RequestError("直播地址不是有效 URL");
      }
      if (!["http:", "https:"].includes(url.protocol)) throw new RequestError("只允许 http/https 地址");
      const host = url.hostname.toLowerCase();
      if (host !== "douyin.com" && !host.endsWith(".douyin.com")) {
        throw new RequestError("这里只允许抖音域名的直播地址");
      }
      const streamerName = cleanOptionalText(request.target?.streamerName || pastedAnnotations.streamerName, "主播名称", 40);
      const note = cleanOptionalText(request.target?.note || pastedAnnotations.note, "备注", 1200);
      const normalized = formatDouyinLine(url.href, streamerName);
      const targetKey = douyinLineId(normalized);
      const noteComment = formatDouyinNoteComment(targetKey, note);
      const active = lines.map((line) => line.trim()).filter((line) => line && !line.startsWith("#") && !line.startsWith(";"));
      if (active.some((line) => normalizedDouyinUrl(line) === url.href)) {
        throw new RequestError("该直播地址已经存在");
      }
      const prefix = content && !content.endsWith("\n") && !content.endsWith("\r\n") ? newline : "";
      return {
        content: `${content}${prefix}${normalized}${newline}${noteComment ? `${noteComment}${newline}` : ""}`,
        summary: `添加抖音录制地址：${url.hostname}`,
      };
    }

    if (action === "update") {
      const targetKey = cleanText(request.targetKey, "目标", 32);
      const rawUrl = cleanText(request.target?.url, "直播地址", 2048);
      let url;
      try { url = new URL(rawUrl); } catch { throw new RequestError("直播地址不是有效 URL"); }
      if (!["http:", "https:"].includes(url.protocol)) throw new RequestError("只允许 http/https 地址");
      const host = url.hostname.toLowerCase();
      if (host !== "douyin.com" && !host.endsWith(".douyin.com")) throw new RequestError("这里只允许抖音域名的直播地址");
      const streamerName = cleanOptionalText(request.target?.streamerName, "主播名称", 40);
      const note = cleanOptionalText(request.target?.note, "备注", 1200);
      let updated = false;
      const nextLines = [];
      for (const line of lines) {
        const noteMatch = line.trim().match(/^#\s*MONITOR-NOTE\s+([a-f0-9]{16})\s+/i);
        if (noteMatch?.[1]?.toLowerCase() === targetKey.toLowerCase()) continue;
        if (!updated && line.trim() && !line.trim().startsWith("#") && douyinLineId(line.trim()) === targetKey) {
          updated = true;
          const targetLine = formatDouyinLine(url.href, streamerName);
          nextLines.push(targetLine);
          const noteComment = formatDouyinNoteComment(douyinLineId(targetLine), note);
          if (noteComment) nextLines.push(noteComment);
          continue;
        }
        nextLines.push(line);
      }
      if (!updated) throw new RequestError("未找到要调整的录制地址");
      return {
        content: keepLineEndings(nextLines.join("\n").replace(/\n*$/, "\n"), newline),
        summary: `调整抖音直播：${streamerName || url.hostname}`,
      };
    }

    const targetKey = cleanText(request.targetKey, "目标", 32);
    let removed = "";
    const nextLines = lines.filter((line) => {
      const noteMatch = line.trim().match(/^#\s*MONITOR-NOTE\s+([a-f0-9]{16})\s+/i);
      if (noteMatch?.[1]?.toLowerCase() === targetKey.toLowerCase()) return false;
      if (!removed && line.trim() && !line.trim().startsWith("#") && douyinLineId(line.trim()) === targetKey) {
        removed = line.trim();
        return false;
      }
      return true;
    });
    if (!removed) throw new RequestError("未找到要移除的录制地址");
    return {
      content: keepLineEndings(nextLines.join("\n").replace(/\n*$/, "\n"), newline),
      summary: `移除抖音录制地址：${summarizeUrl(removed).title}`,
    };
  }

  async previewChange(request) {
    const { service, content, hash } = await this.readSource(request.serviceId);
    const changed = this.mutate(service, content, request);
    if (changed.content === content) throw new RequestError("配置没有发生变化");
    const token = randomUUID();
    const preview = {
      type: "config-change",
      token,
      serviceId: request.serviceId,
      summary: changed.summary,
      beforeHash: hash,
      afterHash: sha256(changed.content),
      afterContent: changed.content,
      sourcePath: service.configPath,
      requiresRestart: Boolean(service.requiresRestart),
      expiresAt: Date.now() + PREVIEW_TTL_MS,
    };
    this.previews.set(token, preview);
    return this.publicPreview(preview);
  }

  async previewRestore({ backupId }) {
    const backup = await this.readBackup(backupId);
    const { service, content, hash } = await this.readSource(backup.manifest.serviceId);
    if (path.resolve(service.configPath) !== path.resolve(backup.manifest.sourcePath)) {
      throw new RequestError("备份来源与当前白名单路径不一致");
    }
    const token = randomUUID();
    const preview = {
      type: "restore",
      token,
      serviceId: backup.manifest.serviceId,
      summary: `回滚到备份 ${backupId}`,
      beforeHash: hash,
      afterHash: sha256(backup.content),
      afterContent: backup.content,
      sourcePath: service.configPath,
      requiresRestart: Boolean(service.requiresRestart),
      expiresAt: Date.now() + PREVIEW_TTL_MS,
    };
    if (content === backup.content) throw new RequestError("当前配置已经与该备份一致");
    this.previews.set(token, preview);
    return this.publicPreview(preview);
  }

  publicPreview(preview) {
    return {
      token: preview.token,
      type: preview.type,
      serviceId: preview.serviceId,
      summary: preview.summary,
      beforeRevision: preview.beforeHash.slice(0, 12),
      afterRevision: preview.afterHash.slice(0, 12),
      requiresRestart: preview.requiresRestart,
      expiresAt: new Date(preview.expiresAt).toISOString(),
    };
  }

  async applyPreview(token) {
    const preview = this.previews.get(token);
    this.previews.delete(token);
    if (!preview || preview.expiresAt < Date.now()) throw new RequestError("确认已过期，请重新预览");
    if (this.writing.has(preview.sourcePath)) throw new RequestError("配置正在保存，请刷新后重新操作");
    this.writing.add(preview.sourcePath);
    try {
      return await this.writePreview(preview);
    } finally {
      this.writing.delete(preview.sourcePath);
    }
  }

  async writePreview(preview) {
    const current = await readFile(preview.sourcePath, "utf8");
    if (sha256(current) !== preview.beforeHash) {
      throw new RequestError("配置已被其他程序修改，请刷新后重新操作");
    }
    const backup = await this.createBackup({
      serviceId: preview.serviceId,
      sourcePath: preview.sourcePath,
      content: current,
      operation: preview.summary,
      beforeHash: preview.beforeHash,
      afterHash: preview.afterHash,
    });
    await this.atomicWrite(preview.sourcePath, preview.afterContent, preview.beforeHash);
    return {
      ok: true,
      serviceId: preview.serviceId,
      summary: preview.summary,
      revision: preview.afterHash.slice(0, 12),
      backupId: backup.id,
      requiresRestart: preview.requiresRestart,
    };
  }

  async atomicWrite(targetPath, content, expectedHash) {
    const directory = path.dirname(targetPath);
    const temporary = path.join(directory, `.${path.basename(targetPath)}.${randomUUID()}.tmp`);
    let mode;
    try {
      mode = (await stat(targetPath)).mode;
    } catch {
      mode = undefined;
    }
    const handle = await open(temporary, "wx", mode);
    try {
      try {
        await handle.writeFile(content, "utf8");
      } finally {
        await handle.close();
      }
      if (expectedHash && sha256(await readFile(targetPath, "utf8")) !== expectedHash) {
        throw new RequestError("配置在备份期间已被其他程序修改，请刷新后重新操作");
      }
      // rename() replaces a regular file on Windows and keeps readers from
      // observing a partially-written JSON/YAML/INI document.
      await rename(temporary, targetPath);
    } catch (error) {
      await unlink(temporary).catch(() => {});
      throw error;
    }
  }

  async createBackup({ serviceId, sourcePath, content, operation, beforeHash, afterHash }) {
    const stamp = this.now().toISOString().replace(/[:.]/g, "-");
    const id = `${stamp}-${safeId(serviceId)}-${randomUUID().slice(0, 8)}`;
    const directory = path.join(this.backupRoot, "config", id);
    await mkdir(directory, { recursive: true });
    const originalName = `original${path.extname(sourcePath) || ".txt"}`;
    const originalPath = path.join(directory, originalName);
    await writeFile(originalPath, content, "utf8");
    const manifest = {
      id,
      createdAt: this.now().toISOString(),
      serviceId,
      sourcePath,
      originalName,
      operation,
      beforeHash,
      afterHash,
    };
    await writeFile(path.join(directory, "manifest.json"), `${JSON.stringify(manifest, null, 2)}\n`, "utf8");
    await this.pruneBackups(serviceId, sourcePath).catch(() => {
      // The completed snapshot remains usable after a cleanup failure.
    });
    return manifest;
  }

  async pruneBackups(serviceId, sourcePath) {
    const root = path.join(this.backupRoot, "config");
    const entries = await readdir(root, { withFileTypes: true });
    const snapshots = [];
    for (const entry of entries) {
      if (!entry.isDirectory() || !/^\d{4}-\d{2}-\d{2}T[0-9-]+Z-[a-zA-Z0-9_.-]+-[0-9a-f]{8}$/.test(entry.name)) continue;
      const directory = path.join(root, entry.name);
      try {
        const data = JSON.parse(await readFile(path.join(directory, "manifest.json"), "utf8"));
        if (data.id === entry.name && data.serviceId === serviceId && data.sourcePath === sourcePath) {
          snapshots.push({ directory, date: data.createdAt, id: entry.name });
        }
      } catch {
        // Ignore folders that are not completed application snapshots.
      }
    }
    snapshots.sort((a, b) => b.date.localeCompare(a.date) || b.id.localeCompare(a.id));
    for (const snapshot of snapshots.slice(10)) await rm(snapshot.directory, { recursive: true });
  }

  async listBackups() {
    const root = path.join(this.backupRoot, "config");
    await mkdir(root, { recursive: true });
    const directories = await readdir(root, { withFileTypes: true });
    const backups = [];
    for (const directory of directories) {
      if (!directory.isDirectory()) continue;
      try {
        const raw = await readFile(path.join(root, directory.name, "manifest.json"), "utf8");
        const manifest = JSON.parse(raw);
        backups.push({
          id: manifest.id,
          createdAt: manifest.createdAt,
          serviceId: manifest.serviceId,
          operation: manifest.operation,
          revision: String(manifest.beforeHash || "").slice(0, 12),
        });
      } catch {
        // A half-copied or user-created folder is ignored rather than exposed
        // as a restorable backup.
      }
    }
    return backups.sort((a, b) => b.createdAt.localeCompare(a.createdAt));
  }

  async readBackup(backupId) {
    const id = String(backupId || "");
    if (
      safeId(id) !== id ||
      !/^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}$/.test(id) ||
      id.includes("..")
    ) {
      throw new RequestError("备份编号无效");
    }
    const root = path.resolve(this.backupRoot, "config");
    const directory = path.resolve(root, id);
    if (path.dirname(directory) !== root) throw new RequestError("备份编号无效");
    const manifest = JSON.parse(await readFile(path.join(directory, "manifest.json"), "utf8"));
    const originalName = String(manifest.originalName || "");
    if (!originalName || path.basename(originalName) !== originalName) {
      throw new Error("备份清单中的文件名无效");
    }
    const content = await readFile(path.join(directory, originalName), "utf8");
    return { manifest, content };
  }
}

export { douyinLineId, sha256 };
