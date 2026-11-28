"""SSRF checks for model-supplied media URLs. Pure except for the injected resolver.

The server never fetches these URLs (Meta does), so this validator only refuses links that would
make Meta, or anything downstream, reach a non-public address. Every function here takes the
resolver as a parameter; `system_resolver` is the single production wrapper and is wired by
composition code only. The verdict carries the host, never the full URL, so callers cannot echo
query strings back to the model.
"""

import asyncio
import ipaddress
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Final
from urllib.parse import urlsplit

type Resolver = Callable[[str], Awaitable[list[str]]]
type IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

MAX_URL_CHARS: Final = 2048
DEFAULT_PORTS: Final = (443,)
_NAT64: Final = ipaddress.ip_network("64:ff9b::/96")
_SIX_TO_FOUR: Final = ipaddress.ip_network("2002::/16")


@dataclass(frozen=True)
class UrlVerdict:
    ok: bool
    problem_key: str | None
    host: str | None


def _refuse(key: str, host: str | None = None) -> UrlVerdict:
    return UrlVerdict(ok=False, problem_key=key, host=host)


def _unwrap(ip: IPAddress) -> IPAddress:
    """Reduce IPv4-mapped, NAT64 and 6to4 addresses to the IPv4 they embed."""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return ip.ipv4_mapped
        if ip in _NAT64:
            return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if ip in _SIX_TO_FOUR:
            return ipaddress.IPv4Address((int(ip) >> 80) & 0xFFFFFFFF)
    return ip


def _is_public(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    return _unwrap(ip).is_global


def _literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def check_url_shape(url: str, *, allowed_ports: tuple[int, ...] = DEFAULT_PORTS) -> UrlVerdict:
    """Every check that needs no DNS: length, ASCII, https, no userinfo, host, port, literal IPs."""
    if len(url) > MAX_URL_CHARS:
        return _refuse("publish.url_too_long")
    if not url.isascii():
        return _refuse("publish.url_not_ascii")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return _refuse("publish.url_port")
    if parts.scheme.lower() != "https":
        return _refuse("publish.url_not_https")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return _refuse("publish.url_userinfo")
    host = (parts.hostname or "").rstrip(".")
    if not host:
        return _refuse("publish.url_no_host")
    if (port if port is not None else 443) not in allowed_ports:
        return _refuse("publish.url_port", host)
    if _literal(host) and not _is_public(host):
        return _refuse("publish.url_private_address", host)
    return UrlVerdict(ok=True, problem_key=None, host=host)


async def check_public_url(
    url: str, resolve: Resolver, *, allowed_ports: tuple[int, ...] = DEFAULT_PORTS
) -> UrlVerdict:
    shape = check_url_shape(url, allowed_ports=allowed_ports)
    if not shape.ok or shape.host is None or _literal(shape.host):
        return shape
    host = shape.host
    try:
        addresses = await resolve(host)
    except Exception:
        return _refuse("publish.url_unresolvable", host)
    if not addresses:
        return _refuse("publish.url_unresolvable", host)
    if not all(_is_public(a) for a in addresses):
        return _refuse("publish.url_private_address", host)
    return UrlVerdict(ok=True, problem_key=None, host=host)


def system_resolver() -> Resolver:
    """Production resolver (never used in tests): the running loop's getaddrinfo."""

    async def resolve(host: str) -> list[str]:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None)
        return sorted({str(info[4][0]) for info in infos})

    return resolve
