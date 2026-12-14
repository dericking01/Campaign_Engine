"""Client address resolution that cannot be spoofed by request headers.

X-Real-IP / X-Forwarded-For are honoured only when the direct peer (the TCP
connection) is inside settings.trusted_proxy_cidrs - i.e. the request really
came through our own nginx, which overwrites X-Real-IP with $remote_addr.
Anything else gets the peer address. With the default (empty) setting no
header is trusted at all; deployments behind nginx set TRUSTED_PROXY_CIDRS to
the nginx container's network (see .env.example).
"""

from __future__ import annotations

import ipaddress
from functools import lru_cache

from fastapi import Request

from app.core.config import get_settings


@lru_cache(maxsize=8)
def _networks(raw: str) -> tuple:
    nets = []
    for part in raw.split(","):
        part = part.strip()
        if part:
            nets.append(ipaddress.ip_network(part, strict=False))
    return tuple(nets)


def _in(addr: str | None, nets: tuple) -> bool:
    if not addr or not nets:
        return False
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    return any(ip in n for n in nets)


def _valid(addr: str | None) -> str | None:
    if not addr:
        return None
    addr = addr.strip()
    try:
        ipaddress.ip_address(addr)
    except ValueError:
        return None
    return addr


def client_ip(request: Request) -> str | None:
    peer = request.client.host if request.client else None
    nets = _networks(get_settings().trusted_proxy_cidrs)
    if not _in(peer, nets):
        return peer
    real = _valid(request.headers.get("x-real-ip"))
    if real:
        return real
    # rightmost X-Forwarded-For entry that is not one of our own proxies
    raw_xff = request.headers.get("x-forwarded-for") or ""
    xff = [p.strip() for p in raw_xff.split(",") if p.strip()]
    for hop in reversed(xff):
        if not _in(hop, nets):
            return _valid(hop) or peer
    return peer
