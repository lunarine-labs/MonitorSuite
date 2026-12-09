// Optional Cloudflare Turnstile verification for public registration/login.
// If HUB_TURNSTILE_SECRET is not set, verification is skipped (dev / local
// self-host). Once the secret is configured, a valid token becomes mandatory.
const VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify";

export function turnstileEnabled() {
  return Boolean(process.env.HUB_TURNSTILE_SECRET);
}

export async function verifyTurnstile(token, remoteIp) {
  if (!turnstileEnabled()) return { ok: true, skipped: true };
  if (!token) return { ok: false, error: "缺少人机验证" };
  try {
    const body = new URLSearchParams({
      secret: String(process.env.HUB_TURNSTILE_SECRET),
      response: String(token),
    });
    if (remoteIp) body.set("remoteip", remoteIp);
    const response = await fetch(VERIFY_URL, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body,
      signal: AbortSignal.timeout(8000),
    });
    const data = await response.json().catch(() => ({}));
    return data.success ? { ok: true } : { ok: false, error: "人机验证未通过" };
  } catch {
    return { ok: false, error: "人机验证服务不可用" };
  }
}
