"use client";

import Image from "next/image";
import { useState } from "react";
import { monitorImageUrl } from "./monitor-image-url";

function EmoteIcon({ src, label }: { src: string; label: string }) {
  const [failed, setFailed] = useState(false);
  if (failed) return label;
  return <Image className="bili-emote" src={src} alt={label} title={label}
    width={22} height={22} unoptimized loading="lazy" referrerPolicy="no-referrer"
    onError={() => setFailed(true)} />;
}

export function EmoteText({ text, emotes }: { text: string; emotes?: Record<string, string> }) {
  const source = String(text || "");
  if (!source.includes("[")) return <>{source}</>;
  const parts = source.split(/(\[[^\[\]]{1,30}\])/);
  return <>{parts.map((part, index) => {
    const value = part.startsWith("[") ? emotes?.[part] : undefined;
    const src = value && monitorImageUrl(value, "96w_96h.webp");
    return src ? <EmoteIcon key={index + ":" + part + ":" + src} src={src} label={part} /> : part || null;
  })}</>;
}
