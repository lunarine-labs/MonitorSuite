/** Bilibili thumbnails are selected by parsed host and appended to the URL path. */
export function monitorImageUrl(value: string, thumbnail: string): string {
  try {
    const url = new URL(value);
    if ((url.protocol !== "https:" && url.protocol !== "http:") || url.username || url.password) return "";
    if ((url.hostname === "hdslb.com" || url.hostname.endsWith(".hdslb.com")) && !url.pathname.includes("@")) {
      url.pathname += "@" + thumbnail;
      return url.href;
    }
    return value;
  } catch {
    return "";
  }
}
