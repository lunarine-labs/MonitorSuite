"""Best-effort helpers for saving the live-room cover beside a recording."""

from __future__ import annotations

import mimetypes
import os
import threading
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Optional


_MAX_COVER_BYTES = 20 * 1024 * 1024
_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def first_image_url(value) -> str:
    """Return the first HTTP image URL found in a common nested cover object."""
    if isinstance(value, str):
        return value.strip() if value.strip().startswith(("http://", "https://")) else ""
    if isinstance(value, (list, tuple)):
        for item in value:
            found = first_image_url(item)
            if found:
                return found
        return ""
    if isinstance(value, dict):
        for key in ("url_list", "url", "uri", "origin_url", "download_url"):
            if key in value:
                found = first_image_url(value.get(key))
                if found:
                    return found
        for item in value.values():
            found = first_image_url(item)
            if found:
                return found
    return ""


def _cover_suffix(url: str, content_type: str) -> str:
    media_type = (content_type or "").split(";", 1)[0].strip().lower()
    by_type = {
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/gif": ".gif",
        "image/avif": ".avif",
    }
    if media_type in by_type:
        return by_type[media_type]
    suffix = Path(urllib.parse.urlparse(url).path).suffix.lower()
    if suffix in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif"):
        return ".jpg" if suffix == ".jpeg" else suffix
    guessed = mimetypes.guess_extension(media_type) if media_type else None
    return guessed or ".jpg"


def download_cover(
    url: str,
    destination_base: str | Path,
    *,
    referer: str = "",
    cookie: str = "",
    timeout: float = 15,
) -> Optional[str]:
    """Download one cover atomically. ``destination_base`` has no extension."""
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")):
        return None

    base = Path(destination_base)
    base.parent.mkdir(parents=True, exist_ok=True)
    for suffix in (".jpg", ".png", ".webp", ".gif", ".avif"):
        existing = base.with_suffix(suffix)
        if existing.exists() and existing.stat().st_size > 0:
            return str(existing)

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    }
    if referer:
        headers["Referer"] = referer
    if cookie:
        headers["Cookie"] = cookie
    request = urllib.request.Request(url, headers=headers)
    with _NO_PROXY_OPENER.open(request, timeout=timeout) as response:
        content_type = response.headers.get("Content-Type", "")
        if content_type and not content_type.lower().startswith("image/"):
            return None
        data = response.read(_MAX_COVER_BYTES + 1)
    if not data or len(data) > _MAX_COVER_BYTES:
        return None

    destination = base.with_suffix(_cover_suffix(url, content_type))
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_bytes(data)
    os.replace(temporary, destination)
    return str(destination)


def download_cover_async(
    url: str,
    destination_base: str | Path,
    *,
    referer: str = "",
    cookie: str = "",
    on_complete: Optional[Callable[[Optional[str]], None]] = None,
    on_error: Optional[Callable[[Exception], None]] = None,
) -> Optional[threading.Thread]:
    """Start a daemon cover download and optionally report the saved path."""
    if not (url or "").strip():
        return None

    def worker() -> None:
        try:
            saved = download_cover(url, destination_base, referer=referer, cookie=cookie)
            if on_complete:
                on_complete(saved)
        except Exception as exc:  # Best effort: never interfere with recording.
            if on_error:
                on_error(exc)

    thread = threading.Thread(target=worker, name="recording-cover", daemon=True)
    thread.start()
    return thread
