# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Shared SQL predicates over `api_logs`.

A write refused by the transport layer is the product working, not a fault.
`proxy_write_blocked` (app/routes/api_proxy.py) only ever fires on the four
mutating verbs; a 405 on GET is a disabled endpoint, which IS a configuration
error and stays counted.

These live in one place because they are security-relevant and read from more
than one route. Two copies that disagree would quietly report two different
error rates for the same traffic.
"""

_WRITE_VERBS = "('POST','PUT','PATCH','DELETE')"


def sql_refused_write(alias: str = "") -> str:
    """SQL predicate matching a write the transport layer refused."""
    p = f"{alias}." if alias else ""
    return f"{p}status_code = 405 AND {p}method IN {_WRITE_VERBS}"


def sql_error(alias: str = "") -> str:
    """SQL predicate matching a genuine error, refused writes excluded."""
    p = f"{alias}." if alias else ""
    return f"{p}status_code >= 400 AND NOT ({sql_refused_write(alias)})"
