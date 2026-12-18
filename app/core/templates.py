# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The one Jinja environment the whole app renders through.

Every route module used to build its own ``Jinja2Templates`` — ten of them,
all pointing at the same directory. That is ten Environments and ten template
caches, and, more to the point, ten places a global would have to be
registered. ``asset_v`` was registered on one of them, so nine modules
rendered an empty cache-busting stamp.

Import ``templates`` from here instead of constructing one.
"""
import logging
from pathlib import Path

from fastapi.templating import Jinja2Templates

log = logging.getLogger("orbixapi")

# Anchored to this file, not the working directory, so it resolves the same
# whether the app is started from the repo root, from /app in the container,
# or by a test runner from anywhere.
_ROOT = Path(__file__).resolve().parents[2]
_STATIC = _ROOT / "app" / "static"

templates = Jinja2Templates(directory=str(_ROOT / "app" / "templates"))


def _asset_version() -> str:
    """Cache-busting stamp for the stylesheet, taken from its own mtime.

    Static files are served with an ETag but no max-age, so a browser holding
    orbix.css keeps showing it after an upgrade until someone hard-reloads.
    Invisible in development, ugly in the field: pull a new Orbix, get the
    old styling. Stamping the URL makes a changed file a different URL.

    Read once at import — the file cannot change under a running container.
    """
    try:
        return str(int((_STATIC / "orbix.css").stat().st_mtime))
    except OSError:
        # A missing stylesheet is a packaging fault, not a reason to refuse
        # to boot: pages still render, and the log says why they look bare.
        log.warning("[static] orbix.css not found; asset URLs will be unversioned")
        return "0"


templates.env.globals["asset_v"] = _asset_version()
