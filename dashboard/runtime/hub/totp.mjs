// RFC 6238 TOTP (time-based one-time password), zero dependencies.
// Compatible with Google Authenticator / Microsoft Authenticator / 1Password:
// SHA-1, 6 digits, 30-second step — the de-facto defaults every app assumes.
import { createHmac, randomBytes, timingSafeEqual } from "node:crypto";

const BASE32_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
const STEP_SECONDS = 30;
const DIGITS = 6;

// Authenticator apps only accept base32 secrets (RFC 4648, no padding).
export function base32Encode(buffer) {
  let bits = 0;
  let value = 0;
  let output = "";
  for (const byte of buffer) {
    value = (value << 8) | byte;
    bits += 8;
    while (bits >= 5) {
      output += BASE32_ALPHABET[(value >>> (bits - 5)) & 31];
      bits -= 5;
    }
  }
  if (bits > 0) output += BASE32_ALPHABET[(value << (5 - bits)) & 31];
  return output;
}

export function base32Decode(text) {
  const clean = String(text || "").toUpperCase().replace(/[\s=]/g, "");
  let bits = 0;
  let value = 0;
  const bytes = [];
  for (const char of clean) {
    const index = BASE32_ALPHABET.indexOf(char);
    if (index === -1) throw new Error("无效的 base32 字符");
    value = (value << 5) | index;
    bits += 5;
    if (bits >= 8) {
      bytes.push((value >>> (bits - 8)) & 0xff);
      bits -= 8;
    }
  }
  return Buffer.from(bytes);
}

export function generateTotpSecret() {
  // 20 random bytes = 160-bit secret, the RFC 4226 recommended size.
  return base32Encode(randomBytes(20));
}

// HOTP core (RFC 4226): HMAC-SHA1 over the big-endian counter, then
// dynamic truncation to a 31-bit integer, modulo 10^digits.
function hotp(secretBuffer, counter) {
  const message = Buffer.alloc(8);
  message.writeBigUInt64BE(BigInt(counter));
  const digest = createHmac("sha1", secretBuffer).update(message).digest();
  const offset = digest[digest.length - 1] & 0x0f;
  const code = ((digest[offset] & 0x7f) << 24)
    | (digest[offset + 1] << 16)
    | (digest[offset + 2] << 8)
    | digest[offset + 3];
  return String(code % 10 ** DIGITS).padStart(DIGITS, "0");
}

export function totpCode(secretBase32, timestampMs = Date.now()) {
  const counter = Math.floor(timestampMs / 1000 / STEP_SECONDS);
  return hotp(base32Decode(secretBase32), counter);
}

// Accept the previous/current/next 30s window (±1 step) to absorb clock
// drift between the phone and the server. Comparison is constant-time.
export function verifyTotp(secretBase32, code, timestampMs = Date.now()) {
  const input = String(code || "").trim();
  if (!/^\d{6}$/.test(input)) return false;
  const inputBuffer = Buffer.from(input);
  const counter = Math.floor(timestampMs / 1000 / STEP_SECONDS);
  let secretBuffer;
  try {
    secretBuffer = base32Decode(secretBase32);
  } catch {
    return false;
  }
  for (const drift of [-1, 0, 1]) {
    const expected = Buffer.from(hotp(secretBuffer, counter + drift));
    if (expected.length === inputBuffer.length && timingSafeEqual(expected, inputBuffer)) return true;
  }
  return false;
}

// otpauth:// URI — tapping it on a phone (or pasting into an authenticator)
// registers the account without typing the secret by hand.
export function otpauthUri(secretBase32, accountLabel, issuer = "MonitorHub") {
  const label = encodeURIComponent(`${issuer}:${accountLabel}`);
  return `otpauth://totp/${label}?secret=${secretBase32}&issuer=${encodeURIComponent(issuer)}&algorithm=SHA1&digits=${DIGITS}&period=${STEP_SECONDS}`;
}
