"""SSRF protection utilities for Readout.

Enforces:
- http/https schemes only
- DNS resolution and blocking of private, loopback, link-local, multicast,
  reserved, unspecified, and IPv4-mapped IPv6 addresses
- Per-hop re-validation on every HTTP redirect (allow_redirects=False)
- Optional streaming response size cap
"""
from __future__ import annotations

import ipaddress
import socket
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urljoin, urlparse

import requests

DEFAULT_MAX_REDIRECTS = 5
REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})


class SSRFBlockedError(ValueError):
    """Raised when a URL is rejected by SSRF validation."""


def _is_ip_blocked(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True if an IP address (or IPv4-mapped IPv6 address) is non-public/blocked."""
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        if _is_ip_blocked(ip_obj.ipv4_mapped):
            return True
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def validate_url_ssrf_sync(url: str) -> Tuple[bool, str]:
    """Validate URL scheme, host, and all DNS-resolved IP addresses against SSRF."""
    if not url or not isinstance(url, str):
        return False, "URL が空です"

    parsed = urlparse(url.strip())
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        return False, "http/https 以外のスキームは許可されていません"

    hostname = parsed.hostname
    if not hostname:
        return False, "ホスト名が不正です"

    port = parsed.port or (443 if scheme == "https" else 80)

    # Check literal IP address first
    try:
        literal_ip = ipaddress.ip_address(hostname)
        if _is_ip_blocked(literal_ip):
            return False, "プライベートまたは予約済み IP アドレスへのアクセスはブロックされました"
        return True, ""
    except ValueError:
        pass

    # Resolve DNS and validate ALL returned IP addresses
    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return False, "ホスト名を名前解決できませんでした"
    except Exception as exc:
        return False, f"名前解決エラー: {exc}"

    if not infos:
        return False, "ホスト名の IP アドレスを取得できませんでした"

    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        ip_str = sockaddr[0]
        if "%" in ip_str:
            ip_str = ip_str.split("%", 1)[0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError:
            return False, "不正な IP アドレスが解決されました"
        if _is_ip_blocked(ip_obj):
            return False, "プライベートまたは予約済み IP アドレスへのアクセスはブロックされました"

    return True, ""


def assert_safe_url(url: str) -> str:
    """Validate URL against SSRF and raise SSRFBlockedError if blocked."""
    clean = (url or "").strip()
    allowed, reason = validate_url_ssrf_sync(clean)
    if not allowed:
        raise SSRFBlockedError(reason)
    return clean


def safe_fetch_url(
    url: str,
    *,
    method: str = "GET",
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 15.0,
    max_redirects: int = DEFAULT_MAX_REDIRECTS,
    max_bytes: Optional[int] = None,
) -> requests.Response:
    """Perform an HTTP request with per-hop SSRF validation and optional response size cap."""
    current_url = (url or "").strip()
    req_method = (method or "GET").upper()

    for hop in range(max_redirects + 1):
        assert_safe_url(current_url)

        use_stream = bool(max_bytes is not None and req_method != "HEAD")
        resp = requests.request(
            req_method,
            current_url,
            headers=headers,
            timeout=timeout,
            allow_redirects=False,
            stream=use_stream,
        )

        if resp.status_code in REDIRECT_STATUS_CODES:
            location = resp.headers.get("location")
            resp.close()
            if not location:
                raise ValueError(f"リダイレクト先が指定されていません（HTTP {resp.status_code}）")
            if hop >= max_redirects:
                raise ValueError(f"リダイレクト回数が上限（{max_redirects}回）を超えました")
            current_url = urljoin(current_url, location)
            continue

        if use_stream and max_bytes is not None:
            content_length = resp.headers.get("content-length")
            if content_length:
                try:
                    if int(content_length) > max_bytes:
                        resp.close()
                        raise ValueError(f"レスポンスサイズが上限（{max_bytes // (1024 * 1024)}MB）を超えています")
                except ValueError as exc:
                    if "上限" in str(exc):
                        raise
            buf = bytearray()
            try:
                for chunk in resp.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    if len(buf) + len(chunk) > max_bytes:
                        raise ValueError(f"レスポンスサイズが上限（{max_bytes // (1024 * 1024)}MB）を超えています")
                    buf.extend(chunk)
            finally:
                resp.close()
            resp._content = bytes(buf)
            resp._content_consumed = True

        return resp

    raise ValueError(f"リダイレクト回数が上限（{max_redirects}回）を超えました")
