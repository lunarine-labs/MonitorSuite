"use client";

import { useCallback, useEffect, useRef, useState, useSyncExternalStore, type RefObject } from "react";

export const DEFAULT_NOTIFICATION_SOUND = "/notification-sound.mp3";

type SoundPreference = { enabled: boolean; fileName?: string };
const prefix = "monitor-room-sound:";
export function roomSoundKey(service: string, identity: string): string {
  let value = identity.trim();
  try {
    const url = new URL(value);
    value = service === "bili_live" ? url.pathname.split("/").filter(Boolean)[0] || "" : url.origin + url.pathname.replace(/\/$/, "");
  } catch { /* Numeric B站 room IDs are valid identities too. */ }
  return value ? service + ":" + value : "";
}
function roomSoundSnapshot(key: string) {
  try { return localStorage.getItem(prefix + key) || "{}"; }
  catch { return "{}"; }
}

function parseRoomSound(raw: string): SoundPreference {
  try {
    const data = JSON.parse(raw);
    return { enabled: data.enabled !== false, fileName: typeof data.fileName === "string" ? data.fileName : undefined };
  } catch { return { enabled: true }; }
}

export function readRoomSound(key: string) {
  return parseRoomSound(roomSoundSnapshot(key));
}

function subscribeToRoomSound(listener: () => void) {
  window.addEventListener("room-sound-updated", listener);
  window.addEventListener("storage", listener);
  return () => {
    window.removeEventListener("room-sound-updated", listener);
    window.removeEventListener("storage", listener);
  };
}

function soundFile(key: string, file?: File | null): Promise<Blob | undefined> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open("monitor-room-sounds", 1);
    request.onupgradeneeded = () => request.result.createObjectStore("files");
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const db = request.result;
      const tx = db.transaction("files", file === undefined ? "readonly" : "readwrite");
      const store = tx.objectStore("files");
      const operation = file === undefined ? store.get(key) : file === null ? store.delete(key) : store.put(file, key);
      let result: Blob | undefined;
      operation.onsuccess = () => { if (operation.result instanceof Blob) result = operation.result; };
      tx.oncomplete = () => { db.close(); resolve(result); };
      tx.onerror = tx.onabort = () => { db.close(); reject(tx.error || new Error("音频保存失败")); };
    };
  });
}
export const loadRoomSoundFile = (key: string) => soundFile(key);

type SoundNotice = { soundKey?: string };

async function decodable(file: Blob) {
  const audio = new Audio();
  const url = URL.createObjectURL(file);
  try {
    return await new Promise<boolean>(resolve => {
      const timeout = window.setTimeout(() => resolve(false), 10000);
      const done = (ok: boolean) => { window.clearTimeout(timeout); resolve(ok); };
      audio.oncanplay = () => done(true);
      audio.onerror = () => done(false);
      audio.preload = "auto";
      audio.src = url;
    });
  } finally {
    audio.oncanplay = audio.onerror = null;
    audio.removeAttribute("src");
    audio.load();
    URL.revokeObjectURL(url);
  }
}

export function RoomSoundStatus() {
  const [message, setMessage] = useState("");
  useEffect(() => {
    let timer = 0;
    function update(event: Event) {
      setMessage((event as CustomEvent<string>).detail);
      window.clearTimeout(timer);
      timer = window.setTimeout(() => setMessage(""), 7500);
    }
    window.addEventListener("room-sound-warning", update);
    return () => { window.clearTimeout(timer); window.removeEventListener("room-sound-warning", update); };
  }, []);
  return message ? <div className="ack-sync-status" role="status">{message}</div> : null;
}

export function useRoomNoticeAudio(
  audioRef: RefObject<HTMLAudioElement | null>,
  queueRef: RefObject<SoundNotice[]>,
  volume: number,
  onPlayback?: (playing: boolean) => void,
) {
  const requestRef = useRef(0);
  const objectUrlRef = useRef("");
  const selectionRef = useRef<SoundNotice | null>(null);

  const sync = useCallback(async (force = false) => {
    const request = ++requestRef.current;
    const audio = audioRef.current;
    if (!audio) return;
    const notice = queueRef.current.find((item) => !item.soundKey || readRoomSound(item.soundKey).enabled);
    if (!force && notice && notice === selectionRef.current && !audio.paused) return;

    let blob: Blob | undefined;
    if (notice?.soundKey && readRoomSound(notice.soundKey).fileName) {
      try { blob = await loadRoomSoundFile(notice.soundKey); } catch { /* Fall back to the default sound. */ }
    }
    if (request !== requestRef.current) return;

    audio.pause();
    selectionRef.current = notice || null;
    if (objectUrlRef.current) URL.revokeObjectURL(objectUrlRef.current);
    objectUrlRef.current = blob ? URL.createObjectURL(blob) : "";
    const source = objectUrlRef.current || DEFAULT_NOTIFICATION_SOUND;
    if (audio.getAttribute("src") !== source) audio.src = source;
    audio.currentTime = 0;
    if (!notice) return;
    audio.volume = volume;
    try {
      await audio.play();
      if (request === requestRef.current) onPlayback?.(true);
    } catch (error) {
      if (request !== requestRef.current) return;
      const name = (error as Error).name;
      if (blob && name === "NotSupportedError") {
        URL.revokeObjectURL(objectUrlRef.current);
        objectUrlRef.current = "";
        audio.src = DEFAULT_NOTIFICATION_SOUND;
        try {
          await audio.play();
          if (request !== requestRef.current) return;
          onPlayback?.(true);
          window.dispatchEvent(new CustomEvent("room-sound-warning", { detail: "自定义音频无法播放，已使用默认提醒音" }));
          return;
        } catch (fallback) {
          if (request !== requestRef.current) return;
          error = fallback;
        }
      }
      onPlayback?.(false);
      if ((error as Error).name !== "AbortError") {
        const detail = (error as Error).name === "NotAllowedError" ? "请先点击页面，允许播放提醒音" : "提醒音播放失败，请检查音频设置";
        window.dispatchEvent(new CustomEvent("room-sound-warning", { detail }));
      }
    }
  }, [audioRef, queueRef, volume, onPlayback]);

  const cancelPlayback = useCallback(() => {
    ++requestRef.current;
    if (objectUrlRef.current) URL.revokeObjectURL(objectUrlRef.current);
    objectUrlRef.current = "";
    selectionRef.current = null;
  }, []);

  useEffect(() => {
    const update = () => { void sync(true); };
    const audio = audioRef.current;
    window.addEventListener("room-sound-updated", update);
    window.addEventListener("storage", update);
    return () => {
      window.removeEventListener("room-sound-updated", update);
      window.removeEventListener("storage", update);
      cancelPlayback();
      audio?.pause();
    };
  }, [audioRef, cancelPlayback, sync]);

  return sync;
}

export function RoomSoundSettings({ soundKey }: { soundKey: string }) {
  return <RoomSoundEditor key={soundKey} soundKey={soundKey} />;
}

function RoomSoundEditor({ soundKey }: { soundKey: string }) {
  const preference = parseRoomSound(useSyncExternalStore(
    subscribeToRoomSound, () => roomSoundSnapshot(soundKey), () => "{}",
  ));
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const preview = useRef<HTMLAudioElement | null>(null);
  const previewUrl = useRef("");
  const previewRequest = useRef(0);
  const stop = useCallback(() => {
    ++previewRequest.current;
    preview.current?.pause();
    preview.current = null;
    if (previewUrl.current) URL.revokeObjectURL(previewUrl.current);
    previewUrl.current = "";
  }, []);
  useEffect(() => stop, [stop]);
  const save = (next: SoundPreference) => {
    localStorage.setItem(prefix + soundKey, JSON.stringify(next));
    setMessage("已保存，仅当前浏览器生效");
    window.dispatchEvent(new Event("room-sound-updated"));
  };
  const chooseFile = async (file?: File) => {
    if (!file) return;
    if (file.size > 50 * 1024 * 1024 || !(file.type.startsWith("audio/") || /\.(mp3|m4a|wav|ogg|flac|aac|opus)$/i.test(file.name))) {
      setMessage("请选择不超过50MB的音频文件"); return;
    }
    setBusy(true); stop();
    try {
      if (!file.size || !await decodable(file)) {
        setMessage("无法解码这个音频文件，请尝试 MP3 或 WAV 格式");
        return;
      }
      await soundFile(soundKey, file);
      save({ ...preference, fileName: file.name });
    }
    catch { setMessage("保存失败，请检查浏览器存储空间或隐私设置"); }
    finally { setBusy(false); }
  };
  return <fieldset className="room-sound-settings wide-field" disabled={!soundKey || busy}>
    <label className="toggle-label"><input type="checkbox" checked={preference.enabled} onChange={(event) => {
      try { save({ ...preference, enabled: event.target.checked }); stop(); }
      catch { setMessage("浏览器无法保存设置，请检查隐私设置"); }
    }} />直播通知播放音乐</label>
    <p>关闭音乐仍会正常通知。音频只保存在当前浏览器，不上传。</p>
    {preference.enabled && <>
      <label>提醒音乐<input type="file" accept="audio/*,.flac,.m4a,.opus" onChange={(event) => { void chooseFile(event.target.files?.[0]); event.target.value = ""; }} /></label>
      <small>{preference.fileName || "使用默认提醒音"}</small>
      <div className="room-sound-actions">
        <button type="button" onClick={async () => {
          stop();
          const request = previewRequest.current;
          try {
            const blob = preference.fileName ? await soundFile(soundKey) : undefined;
            if (request !== previewRequest.current) return;
            previewUrl.current = blob ? URL.createObjectURL(blob) : "";
            const audio = new Audio(previewUrl.current || DEFAULT_NOTIFICATION_SOUND);
            preview.current = audio; audio.volume = .24;
            audio.onended = stop;
            await audio.play();
          } catch { setMessage("无法播放这个文件，请尝试MP3或WAV格式"); stop(); }
        }}>试听</button>
        <button type="button" onClick={stop}>停止试听</button>
        {preference.fileName && <button type="button" onClick={async () => {
          stop(); setBusy(true);
          try { save({ enabled: preference.enabled }); await soundFile(soundKey, null); }
          catch { setMessage("恢复默认失败，请重试"); }
          finally { setBusy(false); }
        }}>恢复默认</button>}
      </div>
    </>}
    <small role="status">{!soundKey ? "先填写直播间，再设置音乐" : message || "此处独立保存、立即生效；不影响飞书或手机提醒"}</small>
  </fieldset>;
}
