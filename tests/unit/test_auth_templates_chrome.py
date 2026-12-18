# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The pre-login screens use the app's own chrome, not a second design system.

Before this, the nine auth pages and the marketing site each carried their own
<head>: Tailwind from a CDN, Space Grotesk and Material Symbols from Google
Fonts, and a brand mark that was the stock icon named "api" rather than the
Orbix mark. A signed-out visitor loaded a different typeface, a different
icon set and a different logo from the one they saw a second after signing in.

These assertions are cheap and they are the thing that actually regresses:
one page copied from an old one brings the whole second system back with it.
"""
from pathlib import Path

import pytest

AUTH_DIR = Path(__file__).resolve().parents[2] / "app" / "templates" / "auth"
AUTH_PAGES = sorted(AUTH_DIR.glob("*.html"))

# Every external front-end dependency the auth pages used to pull in.
FOREIGN = ["material-symbols", "cdn.tailwindcss", "fonts.googleapis", "Space Grotesk"]


def test_auth_pages_exist():
    # Guards the glob: an empty list would make every test below vacuous.
    # 5 since the recovery-code sprint: login, signup, signup_closed,
    # forgot_password, recovery_code. The verify/reset email pages were deleted.
    assert len(AUTH_PAGES) == 5, [p.name for p in AUTH_PAGES]


@pytest.mark.parametrize("page", AUTH_PAGES, ids=lambda p: p.name)
def test_auth_page_extends_shared_chrome(page):
    assert '{% extends "_auth_base.html" %}' in page.read_text()


@pytest.mark.parametrize("page", AUTH_PAGES, ids=lambda p: p.name)
def test_auth_page_pulls_in_no_foreign_design_system(page):
    text = page.read_text()
    assert [dep for dep in FOREIGN if dep in text] == []


@pytest.mark.parametrize("page", AUTH_PAGES, ids=lambda p: p.name)
def test_auth_page_does_not_hand_roll_the_brand_mark(page):
    # The mark comes from the _mark.html macro, so a change to it is one edit.
    text = page.read_text()
    assert 'aria-label="Orbix"' not in text, "inline mark; use brand.orbix_mark()"
