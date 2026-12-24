# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Jinja values must never be interpolated into an inline event handler.

Autoescaping does not help here: markupsafe turns ' into &#39;, the browser
decodes the attribute value, and the result is compiled as JavaScript — so a
quote in user-supplied text escapes the string literal. Values belong in data
attributes, which are inert, with the handler wired by addEventListener.
"""
import pathlib
import re

TEMPLATES = pathlib.Path(__file__).resolve().parents[2] / "app" / "templates"

# A whitespace-delimited on<event>="...{{ ... }}..." attribute.
INLINE_HANDLER = re.compile(r'\son[a-z]+\s*=\s*"[^"]*\{\{')


def test_no_jinja_interpolation_in_inline_event_handlers():
    offenders = []
    for path in sorted(TEMPLATES.rglob("*.html")):
        for lineno, line in enumerate(path.read_text().splitlines(), 1):
            if INLINE_HANDLER.search(line):
                offenders.append(f"{path.relative_to(TEMPLATES)}:{lineno}: {line.strip()[:100]}")
    assert not offenders, "Jinja interpolated into an inline handler:\n" + "\n".join(offenders)
