export function apiUrl(route: string) {
  if (typeof window === "undefined") return route;
  const host = window.location.hostname === "localhost" ? "127.0.0.1" : window.location.hostname;
  return "http://" + host + ":19527" + route;
}

// The monitor server validates its own origin. Both panels use the same
// timeout and keep write timeouts distinct from confirmed write failures.
export async function requestJson<T>(route: string, init?: RequestInit): Promise<T> {
  const controller = new AbortController();
  const isWrite = Boolean(init?.method && init.method.toUpperCase() !== "GET");
  const timer = window.setTimeout(() => controller.abort(), isWrite ? 150_000 : 20_000);
  try {
    const headers = new Headers(init?.headers);
    if (!headers.has("Content-Type")) headers.set("Content-Type", "application/json");
    const response = await fetch(apiUrl(route), {
      cache: "no-store",
      ...init,
      headers,
      signal: init?.signal ? AbortSignal.any([init.signal, controller.signal]) : controller.signal,
    });
    const payload = await response.json().catch((error: unknown) => {
      if (controller.signal.aborted || init?.signal?.aborted) throw error;
      return {};
    });
    if (!response.ok) throw new Error(payload?.error || "请求失败");
    return payload as T;
  } catch (error) {
    if (controller.signal.aborted) {
      throw new Error(isWrite
        ? "结果确认超时，操作可能仍在执行，请先核对当前状态后再操作。"
        : "数据刷新超时，请稍后重试。");
    }
    throw error;
  } finally {
    window.clearTimeout(timer);
  }
}
