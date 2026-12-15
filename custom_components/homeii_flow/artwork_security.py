"""Safety rules for artwork served by the Engine's artwork proxies.

The item artwork route is reachable without Home Assistant authentication, so
everything it returns is served from the Home Assistant origin. These helpers keep
that response an inert image and keep third-party artwork URLs off the local network.
"""
from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlsplit

# Served with every proxied artwork body: the browser must never sniff it into a
# document, and if it is opened directly (for example an SVG) no script may run.
ARTWORK_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; sandbox",
    "Cross-Origin-Resource-Policy": "same-origin",
}

Resolver = Callable[[str, int], Awaitable[list[Any]]]


def artwork_content_type(raw: str | None) -> str | None:
    """Return the normalized image media type, or None when it is not an image."""
    clean = str(raw or "").split(";", 1)[0].strip().lower()
    if not clean or clean in {"application/octet-stream", "binary/octet-stream"}:
        # Some artwork servers and CDNs send no or a generic type. Served as an image,
        # with nosniff and the CSP, the body can never become a document or script.
        return "image/jpeg"
    if clean.startswith("image/") and len(clean) > len("image/"):
        return clean
    return None


async def _default_resolver(host: str, port: int) -> list[Any]:
    loop = asyncio.get_running_loop()
    return await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)


async def is_public_http_url(url: str, resolver: Resolver | None = None) -> bool:
    """Return whether a URL is http(s) and every address of its host is public."""
    try:
        parts = urlsplit(url)
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        return False
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        return False
    if parts.username or parts.password:
        return False
    try:
        infos = await (resolver or _default_resolver)(parts.hostname, port)
    except (OSError, UnicodeError, ValueError):
        return False
    if not infos:
        return False
    for info in infos:
        try:
            address = ipaddress.ip_address(str(info[4][0]).split("%", 1)[0])
        except (ValueError, IndexError, TypeError):
            return False
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        if not address.is_global:
            return False
    return True
