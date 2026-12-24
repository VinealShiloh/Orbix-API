# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
SSRF host guard for user-supplied DB connection targets.

User submits `host:port` via /connections/add + /connect. Without a filter,
an attacker could probe internal services (`169.254.169.254` metadata,
`10.0.0.0/8` internal DBs) via SQL-handshake error timing / messages.

Policy:
- Reject when the resolved IP is loopback, private (RFC1918), link-local
  (169.254.x — includes cloud metadata endpoints), unique-local IPv6, or
  otherwise not-globally-routable.
- Public hostnames + IPs are allowed.
- Self-hosted operators can flip ORBIX_ALLOW_PRIVATE_DB_HOSTS=true to opt
  out (their VPC-internal DB is exactly the use case they want).

DNS-rebinding note: this is a boot-time gate, not a per-connection re-check.
A determined attacker could TOCTOU by pointing DNS at a public IP for the
add-time check and swapping to a private IP later. Mitigation for v2:
re-resolve inside the driver `connect()` right before the socket open, and
compare against the resolved-at-add-time IP. Not worth v1 complexity — the
95% attack (throwaway signups probing metadata) is blocked by this alone.
"""
from __future__ import annotations

import ipaddress
import socket

from app.core.config import Settings


def _resolve(host: str) -> list[ipaddress._BaseAddress]:
    """Resolve `host` to every IP (A + AAAA). Raises on unknown host."""
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        raise ValueError(f"Could not resolve host {host!r}: {e}") from e
    seen: set[str] = set()
    out: list[ipaddress._BaseAddress] = []
    for info in infos:
        addr = info[4][0]
        if addr in seen:
            continue
        seen.add(addr)
        out.append(ipaddress.ip_address(addr))
    return out


def _is_blocked_ip(ip: ipaddress._BaseAddress) -> bool:
    """
    True when this IP should NOT be dialed from a user-triggered path.
    Covers loopback, private, link-local (incl. 169.254 metadata),
    multicast, reserved, and unspecified. Public unicast → False.
    """
    return (
        ip.is_loopback
        or ip.is_private
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def is_private_host(host: str) -> bool:
    """
    True when every address `host` resolves to is non-public.

    Used to decide whether to require SSL. It is deliberately conservative: a
    host that does not resolve, or that has even one public address, is treated
    as public, so the answer is only ever "yes, private" when that is certain.

    This exists because deciding by hostname spelling does not work. Comparing
    against "localhost", "127.0.0.1" and "::1" called `db`, `192.168.1.50` and
    `postgres.internal` public, which is the normal shape of a self-hosted
    database. See ISSUES.md, 2026-12-18.
    """
    try:
        ips = _resolve(host)
    except ValueError:
        return False
    return bool(ips) and all(_is_blocked_ip(ip) for ip in ips)


def check_db_host(host: str) -> None:
    """
    Raise ValueError if `host` is blocked. No-op when settings opt out.

    Called before opening ANY outbound TCP connection to a user-supplied
    host (create/edit connection, test button, health check).
    """
    if not host or not host.strip():
        raise ValueError("Host is required")
    if Settings().allow_private_db_hosts:
        return
    host = host.strip()
    for ip in _resolve(host):
        if _is_blocked_ip(ip):
            raise ValueError(
                f"Host {host!r} resolves to a non-public address ({ip}). "
                f"Refusing to connect. Set ORBIX_ALLOW_PRIVATE_DB_HOSTS=true "
                f"on self-hosted deployments that need to reach internal DBs."
            )
