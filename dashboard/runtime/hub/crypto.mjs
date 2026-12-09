import {
  createCipheriv,
  createDecipheriv,
  randomBytes,
  scrypt as scryptCallback,
  scryptSync,
  timingSafeEqual,
} from "node:crypto";
import { promisify } from "node:util";

const scrypt = promisify(scryptCallback);

// The master key is derived once from HUB_SECRET. We keep the derivation
// deterministic (fixed salt) so the same secret always yields the same key
// across restarts — otherwise every restart would orphan all stored blobs.
const KEY_DERIVATION_SALT = "monitorsuite-hub-field-key-v1";
let cachedKey = null;

export function masterKey() {
  if (cachedKey) return cachedKey;
  const secret = String(process.env.HUB_SECRET || "").trim();
  if (secret.length < 16) {
    throw new Error(
      "HUB_SECRET 未设置或过短：请提供至少 16 位的强随机字符串作为加密主密钥",
    );
  }
  cachedKey = scryptSync(secret, KEY_DERIVATION_SALT, 32);
  return cachedKey;
}

// Reset the cached key. Only used by tests that swap HUB_SECRET at runtime.
export function resetMasterKey() {
  cachedKey = null;
}

// AES-256-GCM field encryption. Output layout (base64): iv(12) | tag(16) | ct.
export function encryptField(plaintext) {
  const key = masterKey();
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", key, iv);
  const ciphertext = Buffer.concat([
    cipher.update(String(plaintext), "utf8"),
    cipher.final(),
  ]);
  const tag = cipher.getAuthTag();
  return Buffer.concat([iv, tag, ciphertext]).toString("base64");
}

export function decryptField(blob) {
  const key = masterKey();
  const raw = Buffer.from(String(blob), "base64");
  if (raw.length < 28) throw new Error("加密数据损坏");
  const iv = raw.subarray(0, 12);
  const tag = raw.subarray(12, 28);
  const ciphertext = raw.subarray(28);
  const decipher = createDecipheriv("aes-256-gcm", key, iv);
  decipher.setAuthTag(tag);
  return Buffer.concat([decipher.update(ciphertext), decipher.final()]).toString("utf8");
}

// Password hashing: scrypt with a per-password random salt. Stored as
// "scrypt$<saltHex>$<hashHex>". Verification is constant-time.
// N=65536 (OWASP minimum for interactive logins), r=8, p=1.
// Async on purpose: a single derivation costs ~100-300ms of CPU. The sync
// variant blocks the event loop for that long, so concurrent logins on the
// public port queue behind each other and become a cheap CPU-DoS vector.
// (masterKey above stays sync — it runs once at boot.)
const SCRYPT_OPTS = { N: 65536, r: 8, p: 1, maxmem: 128 * 65536 * 8 + 64 * 1024 * 1024 };

export async function hashPassword(password) {
  const salt = randomBytes(16);
  const derived = await scrypt(String(password), salt, 32, SCRYPT_OPTS);
  return `scrypt$${salt.toString("hex")}$${derived.toString("hex")}`;
}

export async function verifyPassword(password, stored) {
  const parts = String(stored || "").split("$");
  if (parts.length !== 3 || parts[0] !== "scrypt") return false;
  const salt = Buffer.from(parts[1], "hex");
  const expected = Buffer.from(parts[2], "hex");
  if (salt.length === 0 || expected.length !== 32) return false;
  // Use same opts for new hashes; older hashes with default N=16384 still verify
  // because scrypt output only depends on (password, salt, keylen, opts).
  // If the stored hash was made with lower N, the derived bytes will differ
  // from expected -> login fails -> user must reset. For a fresh deployment
  // this is a non-issue since all hashes are new.
  const derived = await scrypt(String(password), salt, 32, SCRYPT_OPTS);
  return timingSafeEqual(derived, expected);
}

export function randomToken(bytes = 32) {
  return randomBytes(bytes).toString("hex");
}
