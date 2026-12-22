"""SSRF-safe HTTP fetcher and untrusted-content prompt-injection sanitizer."""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import re
import socket
from urllib.parse import urlparse

import httpx

MAX_RESPONSE_BYTES = 5 * 1024 * 1024  # 5 MB safety cap
ALLOWED_SCHEMES = {"http", "https"}

BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "metadata.google.internal",
    "metadata.azure.com",
}

INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions?", re.IGNORECASE),
    re.compile(r"disregard\s+(all\s+)?(previous|prior|system)\s+", re.IGNORECASE),
    re.compile(r"system\s*:\s*", re.IGNORECASE),
    re.compile(r"<\s*/?\s*(system|assistant|tool_call|function_call|untrusted_source)\s*>", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+(a|an)\s+", re.IGNORECASE),
]


class SSRFError(ValueError):
    """Raised when a URL resolves to a forbidden network location."""


def sha256_hex(data: bytes | str) -> str:
    payload = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(payload).hexdigest()


def _is_forbidden_ip(ip_str: str) -> bool:
    ip = ipaddress.ip_address(ip_str)
    return (
        not ip.is_global
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_external_url(url: str, *, resolve_dns: bool = True) -> str:
    """Validate that an external URL is strictly public http(s) and non-SSRF."""
    if "\\" in url or any(c.isspace() or ord(c) < 32 for c in url):
        raise SSRFError("Malformed URL")
    try:
        parsed = urlparse(url)
        port = parsed.port
    except ValueError as exc:
        raise SSRFError("Malformed URL") from exc
    if parsed.username is not None or "%" in parsed.netloc:
        raise SSRFError("Invalid URL authority")
    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        raise SSRFError(f"Blocked URL scheme: {parsed.scheme!r}")
    hostname = (parsed.hostname or "").lower().strip(".")
    if not hostname:
        raise SSRFError("URL missing hostname")
    if hostname in BLOCKED_HOSTNAMES or hostname.endswith((".localhost", ".local", ".internal")):
        raise SSRFError(f"Blocked hostname: {hostname!r}")

    # Direct IP literal check (outside SSRFError catch!)
    ip_obj = None
    try:
        ip_obj = ipaddress.ip_address(hostname)
    except ValueError:
        ip_obj = None
    if ip_obj is not None:
        if _is_forbidden_ip(str(ip_obj)):
            raise SSRFError(f"Blocked IP address: {hostname}")
        return url

    if resolve_dns:
        try:
            infos = socket.getaddrinfo(hostname, port or (443 if parsed.scheme == "https" else 80))
        except (OSError, UnicodeError) as exc:
            raise SSRFError("Hostname resolution failed") from exc
        if not infos:
            raise SSRFError("Hostname has no addresses")
        for info in infos:
            addr = info[4][0]
            if _is_forbidden_ip(addr):
                raise SSRFError(f"Hostname {hostname!r} resolves to forbidden IP {addr}")
    return url


def sanitize_untrusted_text(text: str, *, max_chars: int = 12000) -> str:
    """Strip control characters and neutralize common prompt-injection directives."""
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", text or "")
    for pat in INJECTION_PATTERNS:
        cleaned = pat.sub("[FILTERED_DIRECTIVE]", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:max_chars]


async def safe_fetch_bytes(
    url: str,
    *,
    timeout: float = 12.0,
    max_bytes: int = MAX_RESPONSE_BYTES,
    headers: dict[str, str] | None = None,
) -> tuple[bytes, str]:
    """Fetch a public URL safely with SSRF checks, redirect checks, and size cap."""
    merged_headers = {
        "User-Agent": "BloomLitePersonalTerminal/1.0 (daksh.research@example.com)",
        "Accept": "application/atom+xml,application/xml,application/rss+xml,application/json,*/*",
        **(headers or {}),
    }
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, trust_env=False) as client:
        current = url
        for _ in range(4):
            await asyncio.to_thread(validate_external_url, current)
            async with client.stream("GET", current, headers=merged_headers) as resp:
                if resp.is_redirect:
                    loc = resp.headers.get("location")
                    if not loc:
                        raise SSRFError("Redirect without location header")
                    current = str(resp.url.join(loc))
                    continue
                resp.raise_for_status()
                if int(resp.headers.get("content-length", "0")) > max_bytes:
                    raise ValueError("Response too large")
                body = bytearray()
                async for chunk in resp.aiter_bytes():
                    if len(body) + len(chunk) > max_bytes:
                        raise ValueError("Response exceeded byte limit")
                    body.extend(chunk)
                return bytes(body), current
    raise SSRFError("Too many redirects")
