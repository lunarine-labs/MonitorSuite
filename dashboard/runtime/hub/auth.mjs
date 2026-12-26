import { RequestError } from "../http-request.mjs";
import { decryptField, hashPassword, verifyPassword } from "./crypto.mjs";
import { verifyTotp } from "./totp.mjs";

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const SESSION_TTL_MS = 30 * 24 * 60 * 60 * 1000; // 30 days
export const SESSION_COOKIE = "hub_session";

export function normalizeEmail(value) {
  return String(value || "").trim().toLowerCase();
}

function assertCredentials(email, password) {
  const normalized = normalizeEmail(email);
  if (!EMAIL_RE.test(normalized)) throw new RequestError("邮箱格式不正确");
  if (normalized.length > 254) throw new RequestError("邮箱过长");
  const pass = String(password || "");
  if (pass.length < 8) throw new RequestError("密码至少 8 位");
  if (pass.length > 200) throw new RequestError("密码过长");
  return { email: normalized, password: pass };
}

export async function register(store, emailInput, passwordInput, { consent = false, inviteCode = "", inviteRequired = false } = {}) {
  const { email, password } = assertCredentials(emailInput, passwordInput);
  if (!consent) throw new RequestError("请先阅读并同意服务条款与隐私声明");
  if (store.userByEmail(email)) throw new RequestError("该邮箱已注册");
  const invite = inviteCode ? store.validInvite(inviteCode) : null;
  if (inviteCode && !invite) throw new RequestError("邀请码无效、已用尽或已过期");
  if (inviteRequired && !invite) throw new RequestError("当前仅接受邀请码注册");
  const premium = invite?.kind === "premium";
  const user = store.createUser({
    email,
    passwordHash: await hashPassword(password),
    consentAt: new Date().toISOString(),
    accessLevel: premium ? "premium" : "standard",
    musicEnabled: premium,
    petEnabled: premium,
  });
  if (invite && !store.consumeInvite(invite.id)) {
    store.deleteUser(user.id);
    throw new RequestError("邀请码刚刚已被使用完，请更换邀请码");
  }
  const token = store.createSession(user.id, SESSION_TTL_MS);
  return { user: publicUser(user), token };
}

export async function login(store, emailInput, passwordInput, { totpCode = "" } = {}) {
  const email = normalizeEmail(emailInput);
  const user = store.userByEmail(email);
  // Run verify even when the user is missing to keep timing uniform.
  const ok = user
    ? await verifyPassword(passwordInput, user.password_hash)
    : await verifyPassword(passwordInput, "scrypt$00$" + "0".repeat(64));
  if (!user || !ok) throw new RequestError("邮箱或密码不正确");
  // Two-factor: password alone is not enough once the user enabled TOTP.
  if (user.totp_enabled) {
    if (!String(totpCode || "").trim()) {
      const error = new RequestError("请输入验证器中的动态密码", 401);
      error.totpRequired = true;
      // Password was correct — prompting for the code is normal flow, the
      // caller must not count it as a failed attempt for lockout purposes.
      error.softFail = true;
      throw error;
    }
    if (!verifyTotp(decryptField(user.totp_secret), totpCode)) {
      const error = new RequestError("动态密码不正确或已过期");
      error.totpRequired = true;
      throw error;
    }
  }
  const token = store.createSession(user.id, SESSION_TTL_MS);
  return { user: publicUser(user), token };
}

export function logout(store, token) {
  if (token) store.deleteSession(token);
}

export function userFromRequest(store, cookieHeader) {
  const token = parseCookie(cookieHeader)[SESSION_COOKIE];
  const user = store.sessionUser(token);
  return user ? { user: publicUser(user), token } : null;
}

export function publicUser(user) {
  return {
    id: user.id,
    email: user.email,
    verified: Boolean(user.verified),
    musicEnabled: Boolean(user.music_enabled),
    petEnabled: Boolean(user.pet_enabled),
    totpEnabled: Boolean(user.totp_enabled),
    accessLevel: user.access_level === "premium" ? "premium" : "standard",
  };
}

export function parseCookie(header) {
  const out = {};
  for (const part of String(header || "").split(";")) {
    const index = part.indexOf("=");
    if (index < 0) continue;
    const key = part.slice(0, index).trim();
    if (key) out[key] = decodeURIComponent(part.slice(index + 1).trim());
  }
  return out;
}

export function sessionCookie(token, { secure = true } = {}) {
  const attrs = [
    `${SESSION_COOKIE}=${token}`,
    "HttpOnly",
    "SameSite=Lax",
    "Path=/",
    `Max-Age=${Math.floor(SESSION_TTL_MS / 1000)}`,
  ];
  if (secure) attrs.push("Secure");
  return attrs.join("; ");
}

export function clearCookie({ secure = true } = {}) {
  const attrs = [`${SESSION_COOKIE}=`, "HttpOnly", "SameSite=Lax", "Path=/", "Max-Age=0"];
  if (secure) attrs.push("Secure");
  return attrs.join("; ");
}
