import { createHash } from "node:crypto";

// Ported from apps/bili-dynamic/bili_sign.py. Bilibili's web API requires a
// WBI signature (w_rid + wts) on many endpoints. The mixin table and MD5
// scheme must match the Python implementation exactly.
const MIXIN_KEY_ENC_TAB = [
  46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
  27, 43, 5, 49, 33, 9, 20, 13, 28, 52, 41, 37, 6, 25, 39, 48,
];

const NAV_API = "https://api.bilibili.com/x/web-interface/nav";

function extractKeyFromUrl(url) {
  const path = new URL(url).pathname;
  const file = path.slice(path.lastIndexOf("/") + 1);
  const dot = file.lastIndexOf(".");
  return dot >= 0 ? file.slice(0, dot) : file;
}

function mixinKey(imgKey, subKey) {
  const raw = imgKey + subKey;
  let out = "";
  for (const index of MIXIN_KEY_ENC_TAB) out += raw[index] || "";
  return out.slice(0, 32);
}

// URL-encode a param map the way Python's urlencode(safe="!'()*") does: encode
// everything except those five characters, and use %20 for spaces (not "+").
function encodeQuery(params) {
  return Object.keys(params)
    .sort()
    .map((key) => {
      const value = encodeURIComponent(String(params[key]))
        .replace(/%21/g, "!")
        .replace(/%27/g, "'")
        .replace(/%28/g, "(")
        .replace(/%29/g, ")")
        .replace(/%2A/g, "*");
      return `${key}=${value}`;
    })
    .join("&");
}

export function signWbi(params, imgKey, subKey) {
  const signed = { ...params, wts: String(Math.floor(Date.now() / 1000)) };
  const query = encodeQuery(signed);
  const key = mixinKey(imgKey, subKey);
  signed.w_rid = createHash("md5").update(query + key).digest("hex");
  return signed;
}

export async function fetchNav(cookie, { signal } = {}) {
  const response = await fetch(NAV_API, {
    headers: {
      "User-Agent": "Mozilla/5.0",
      Referer: "https://www.bilibili.com/",
      ...(cookie ? { Cookie: cookie } : {}),
    },
    signal,
  });
  if (!response.ok) throw new Error(`nav HTTP ${response.status}`);
  const data = (await response.json())?.data || {};
  const wbiImg = data.wbi_img || {};
  const imgUrl = wbiImg.img_url || "";
  const subUrl = wbiImg.sub_url || "";
  return {
    isLogin: Boolean(data.isLogin),
    imgKey: imgUrl ? extractKeyFromUrl(imgUrl) : "",
    subKey: subUrl ? extractKeyFromUrl(subUrl) : "",
  };
}

export async function fetchNavKeys(cookie, options) {
  const nav = await fetchNav(cookie, options);
  if (!nav.imgKey || !nav.subKey) throw new Error("无法从 nav 获取 wbi keys");
  return { imgKey: nav.imgKey, subKey: nav.subKey };
}

export { mixinKey, encodeQuery };
