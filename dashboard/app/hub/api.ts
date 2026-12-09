"use client";

// Base URL of the MonitorHub API. In production set NEXT_PUBLIC_HUB_API to the
// public HTTPS endpoint (e.g. https://api.example.hk). During local dev it
// falls back to the hub server on 127.0.0.1:19530.
export function hubBase(): string {
  const configured = process.env.NEXT_PUBLIC_HUB_API;
  if (configured) return configured.replace(/\/+$/, "");
  if (typeof window !== "undefined") {
    const host = window.location.hostname === "localhost" ? "127.0.0.1" : window.location.hostname;
    const proto = window.location.protocol; // http: or https:
    return `${proto}//${host}:19530`;
  }
  return "";
}

export async function hubRequest<T>(route: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(hubBase() + route, {
      credentials: "include",
      cache: "no-store",
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...(init?.headers || {}),
      },
    });
  } catch {
    // 网络层失败时浏览器抛原生英文（Failed to fetch），统一换成中文提示
    throw new Error("无法连接服务，请稍后再试");
  }
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error((payload as { error?: string }).error || "请求失败") as Error & { totpRequired?: boolean };
    // 登录接口用这个标记告知"密码正确但还需要动态密码"，前端据此展开输入框。
    error.totpRequired = Boolean((payload as { totpRequired?: boolean }).totpRequired);
    throw error;
  }
  return payload as T;
}

export interface HubUser {
  id: string;
  email: string;
  verified: boolean;
  musicEnabled: boolean;
  petEnabled: boolean;
  totpEnabled: boolean;
  accessLevel: "standard" | "premium";
}

export interface HubTarget {
  id: string;
  kind: "live" | "dynamic";
  key: string;
  name: string;
  enabled: number;
}

export interface HubChannel {
  id: string;
  type: "ntfy" | "webhook" | "feishu" | "twilio";
  enabled: number;
  created_at: string;
}

export interface HubFeedback {
  id: string;
  reply_to: string;
  message: string;
  client_ip: string;
  created_at: string;
}

// 调查问卷：题目存为结构化数组，rating 是 1-5 评分，choice 附带选项。
export interface HubSurveyQuestion {
  text: string;
  type: "rating" | "choice" | "text";
  options?: string[];
}

export interface HubSurvey {
  id: string;
  title: string;
  questions: HubSurveyQuestion[];
  created_at: string;
}

export interface HubAdminSurvey extends HubSurvey {
  open: number;
  responses: number;
}

export interface HubSurveyResults {
  survey: { id: string; title: string; questions: HubSurveyQuestion[]; open: number };
  responses: { email: string; answers: string[]; created_at: string }[];
}

// 通知投递历史：渠道/目标被删后关联字段为 null，记录本身仍保留。
export interface HubDelivery {
  id: string;
  event: "live_start" | "dynamic_new" | "test" | string;
  ok: number;
  detail: string;
  created_at: string;
  channel_type: HubChannel["type"] | null;
  target_kind: "live" | "dynamic" | null;
  target_name: string | null;
  target_key: string | null;
}
