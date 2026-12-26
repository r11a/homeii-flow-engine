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
from contextlib import asynccontextmanager
from typing import Any
from aiohttp import ClientSession, DummyCookieJar, TCPConnector
from aiohttp.abc import AbstractResolver
from aiohttp.helpers import is_ip_address
from yarl import URL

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


def _public_ip(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped:
            address = address.ipv4_mapped
        elif address.sixtofour or address.teredo or address.scope_id:
            return False
    return address.is_global and not address.is_multicast and not address.is_reserved


def public_url(url: str) -> URL | None:
    """Validate the same parsed URL aiohttp will send, including literal hosts."""
    try:
        target = URL(url)
        host = target.raw_host
        if target.scheme not in {"http", "https"} or not host or not target.port:
            return None
        if target.raw_user is not None or target.raw_password is not None or "%" in host:
            return None
        # aiohttp skips its resolver for IP literals.
        if is_ip_address(host) and not _public_ip(host):
            return None
        return target
    except (ValueError, UnicodeError):
        return None


@asynccontextmanager
async def artwork_response(session, url, timeout, headers, *, external):
    """Allow only bounded Cover Art Archive mirror hops through the public client."""
    mirror = (
        external and url.scheme == "https" and url.raw_host == "archive.org"
        and url.port == 443 and url.path.startswith("/download/mbid-")
        and url.name.startswith("mbid-")
    )
    # Release each response before opening the next, with one total time budget.
    async with asyncio.timeout(timeout.total):
        for hop in range(3):
            async with session.get(
                url, timeout=timeout, headers=headers, allow_redirects=False
            ) as response:
                if (not mirror or hop == 2
                        or response.status not in (301, 302, 303, 307, 308)):
                    yield response
                    return
                next_url = public_url(response.headers.get("Location", ""))
                if (next_url is None or next_url.scheme != "https" or next_url.port != 443
                        or not next_url.raw_host.endswith(".archive.org")
                        or next_url.name != url.name):
                    yield response
                    return
                url = next_url


async def _default_resolver(host: str, port: int) -> list[Any]:
    return await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)


async def _addresses(host: str, port: int, resolver: Resolver) -> list[Any]:
    infos = await resolver(host, port)
    if not infos or any(not _public_ip(info[4][0]) for info in infos):
        raise OSError("Artwork address rejected")
    return infos


class PublicArtworkResolver(AbstractResolver):
    """Return only checked numeric destinations to the connector, preserving TLS/SNI."""

    def __init__(self, resolver: Resolver = _default_resolver) -> None:
        self._lookup = resolver

    async def resolve(self, host: str, port: int = 0, family: int = socket.AF_UNSPEC) -> list[dict[str, Any]]:
        infos = await _addresses(host, port, self._lookup)
        return [
            {"hostname": host, "host": addr[0], "port": port, "family": af,
             "proto": proto, "flags": socket.AI_NUMERICHOST | socket.AI_NUMERICSERV}
            for af, _, proto, _, addr in infos if family in (socket.AF_UNSPEC, af)
        ]

    async def close(self) -> None:
        pass


def public_session() -> ClientSession:
    """Isolate public images from HA cookies, connectors, proxy settings and auth."""
    connector = TCPConnector(resolver=PublicArtworkResolver(), family=socket.AF_UNSPEC,
                             limit=12, limit_per_host=6, ttl_dns_cache=60)
    return ClientSession(connector=connector, cookie_jar=DummyCookieJar(), trust_env=False,
                         auto_decompress=False, headers={"Accept-Encoding": "identity"})


def same_origin(url: str, bases: list[str]) -> bool:
    try:
        target = URL(url)
        if target.raw_user is not None or target.raw_password is not None:
            return False
        return any(target.origin() == URL(base).origin() for base in bases if base)
    except (ValueError, UnicodeError):
        return False


def raster_type(body: bytes) -> str | None:
    """Serve only recognized inert artwork formats, even for generic MIME types."""
    if body.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if body.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if body.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return "image/webp"
    if body[4:12] in (b"ftypavif", b"ftypavis"):
        return "image/avif"
    if body.startswith(b"\x00\x00\x01\x00"):
        return "image/x-icon"
    if body.startswith(b"BM"):
        return "image/bmp"
    return None
