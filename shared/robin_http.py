"""Small dependency-free HTTP client used by the Robin integrations.

Keeping requests in-process avoids spawning ``curl.exe`` (and a transient
console host) every few seconds on Windows.  HTTPS over the local SOCKS5
listener is implemented directly so the existing v2rayN routing is preserved.
"""

from __future__ import annotations

import http.client
import json
import socket
import ssl
import struct
from typing import Any
from urllib.parse import urlsplit


def _https_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


def _recv_exact(stream: socket.socket, size: int) -> bytes:
    chunks: list[bytes] = []
    remaining = size
    while remaining:
        chunk = stream.recv(remaining)
        if not chunk:
            raise ConnectionError("SOCKS5 proxy closed the connection")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _connect_socks5(
    proxy_host: str,
    proxy_port: int,
    target_host: str,
    target_port: int,
    timeout: float,
) -> socket.socket:
    stream = socket.create_connection((proxy_host, proxy_port), timeout=timeout)
    try:
        stream.sendall(b"\x05\x01\x00")
        if _recv_exact(stream, 2) != b"\x05\x00":
            raise ConnectionError("SOCKS5 proxy does not allow anonymous access")

        encoded_host = target_host.encode("idna")
        if len(encoded_host) > 255:
            raise ValueError("target host is too long for SOCKS5")
        stream.sendall(
            b"\x05\x01\x00\x03"
            + bytes((len(encoded_host),))
            + encoded_host
            + struct.pack("!H", target_port)
        )

        version, reply, _reserved, address_type = _recv_exact(stream, 4)
        if version != 5 or reply != 0:
            raise ConnectionError(f"SOCKS5 connect failed with reply {reply}")
        if address_type == 1:
            _recv_exact(stream, 4)
        elif address_type == 3:
            _recv_exact(stream, _recv_exact(stream, 1)[0])
        elif address_type == 4:
            _recv_exact(stream, 16)
        else:
            raise ConnectionError(f"SOCKS5 returned unknown address type {address_type}")
        _recv_exact(stream, 2)
        return stream
    except Exception:
        stream.close()
        raise


def request_json(
    method: str,
    url: str,
    *,
    token: str = "",
    body: dict[str, Any] | None = None,
    socks_proxy: tuple[str, int] | None = None,
    timeout: float = 20,
) -> dict[str, Any]:
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError(f"unsupported URL: {url}")

    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    payload = None if body is None else json.dumps(
        body, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    headers = {"Accept": "application/json", "Connection": "close"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"

    connection: http.client.HTTPConnection
    raw_stream: socket.socket | None = None
    try:
        if socks_proxy:
            raw_stream = _connect_socks5(
                socks_proxy[0], socks_proxy[1], parsed.hostname, port, timeout
            )
            if parsed.scheme == "https":
                raw_stream = _https_context().wrap_socket(
                    raw_stream, server_hostname=parsed.hostname
                )
            connection = http.client.HTTPConnection(parsed.hostname, port, timeout=timeout)
            connection.sock = raw_stream
        elif parsed.scheme == "https":
            connection = http.client.HTTPSConnection(parsed.hostname, port, timeout=timeout, context=_https_context())
        else:
            connection = http.client.HTTPConnection(parsed.hostname, port, timeout=timeout)

        connection.request(method.upper(), path, body=payload, headers=headers)
        response = connection.getresponse()
        response_body = response.read()
        if not 200 <= response.status < 300:
            message = response_body.decode("utf-8", errors="replace")[-500:]
            raise RuntimeError(f"HTTP {response.status}: {message}")
        if not response_body:
            return {}
        value = json.loads(response_body.decode("utf-8"))
        return value if isinstance(value, dict) else {"value": value}
    finally:
        if "connection" in locals():
            connection.close()
        elif raw_stream is not None:
            raw_stream.close()
