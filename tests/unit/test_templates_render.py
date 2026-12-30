# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Every template renders, and only one page is still on the old front end.

There was no test that loaded a page. Templates were verified by looking at
them, which caught what was on screen and nothing else: a macro renamed, an
include deleted, a block left unclosed would all have shipped. Jinja compiles
lazily, so a broken template fails at request time, not at import.

These render with a forgiving Undefined, so a missing context variable comes
out empty instead of raising. That is deliberate: the point is to catch
structural breakage — bad extends, missing include, unknown macro — in every
template at once, without standing up a database for it. Logic is covered by
the route tests.
"""
import re
from pathlib import Path
from types import SimpleNamespace

import jinja2
from markupsafe import Markup
import pytest

TEMPLATES = Path(__file__).resolve().parents[2] / "app" / "templates"

# generator/index.html is the one page still styling its body with Tailwind.
# When it is converted this set becomes empty and the assertion below starts
# guarding the whole directory.
STILL_ON_TAILWIND = {"generator/index.html"}

FOREIGN = ["cdn.tailwindcss", "material-symbols", "fonts.googleapis", "Space Grotesk"]


def _names():
    for p in sorted(TEMPLATES.rglob("*.html")):
        rel = p.relative_to(TEMPLATES).as_posix()
        # Partials are exercised through the pages that include them.
        if not p.name.startswith("_"):
            yield rel


ALL = list(_names())


class _Stub(jinja2.ChainableUndefined):
    """An Undefined that survives whatever a template does to a value.

    Templates format numbers ({:,}), loop over rows and take lengths. Plain
    Undefined raises on all three, which would report a broken template when
    the only thing missing is the context this test deliberately does not
    build. Standing in as 0 / empty keeps the test about structure.
    """

    __slots__ = ()

    def __format__(self, spec):
        return format(0, spec) if spec else ""

    def __int__(self):
        return 0

    def __float__(self):
        return 0.0

    def __iter__(self):
        return iter(())

    def __len__(self):
        return 0

    # Templates branch on thresholds ({% if stats.error_rate > 5 %}).
    # Undefined raises on comparison; "not greater" keeps the branch closed.
    def __lt__(self, other):
        return False

    __le__ = __gt__ = __ge__ = __lt__

    # {% for k, v in mapping.items() %} — dict-shaped access on a missing
    # mapping should yield nothing rather than raise.
    def items(self):
        return ()

    def keys(self):
        return ()

    def values(self):
        return ()


@pytest.fixture(scope="module")
def env():
    e = jinja2.Environment(
        loader=jinja2.FileSystemLoader(TEMPLATES),
        undefined=_Stub,
    )
    # url_for is supplied by Starlette at runtime, not by Jinja.
    e.globals["url_for"] = lambda name, path="", **kw: f"/static{path}"

    # tojson refuses an Undefined; templates use it to hand server data to
    # their scripts. Empty list is the honest stand-in for "no rows".
    _tojson = e.filters["tojson"]
    e.filters["tojson"] = lambda v, *a, **kw: (
        Markup("[]") if isinstance(v, jinja2.Undefined) else _tojson(v, *a, **kw)
    )
    return e


def _request():
    """Enough of a Starlette Request for a template to read."""
    return SimpleNamespace(
        query_params={},
        path_params={},
        url=SimpleNamespace(path="/", __str__=lambda self: "/"),
        headers={},
        cookies={},
    )


def test_every_template_was_found():
    # Without this a bad glob would make the parametrised tests vacuous.
    # 16 after the five email templates were deleted; the floor only
    # guards against a glob that silently matches nothing.
    assert len(ALL) >= 15, ALL


@pytest.mark.parametrize("name", ALL)
def test_template_renders(env, name):
    html = env.get_template(name).render(
        request=_request(), user={"username": "t", "is_admin": True}
    )
    assert html.strip(), "rendered empty"
    # An unrendered tag means a block or macro silently failed to resolve.
    assert "{{" not in html and "{%" not in html


@pytest.mark.parametrize("name", ALL)
def test_template_uses_one_front_end(name):
    if name in STILL_ON_TAILWIND:
        pytest.skip("known: body not yet converted")
    text = (TEMPLATES / name).read_text()
    assert [dep for dep in FOREIGN if dep in text] == []


def test_the_tailwind_exception_list_is_accurate():
    """Fails when the last Tailwind page is converted, so the list gets cleaned."""
    for name in STILL_ON_TAILWIND:
        assert (TEMPLATES / name).exists(), f"{name} is gone; drop it from the list"
        assert "generator.css" in (TEMPLATES / name).read_text(), (
            f"{name} no longer uses Tailwind — remove it from STILL_ON_TAILWIND"
        )


@pytest.mark.parametrize("path", sorted(TEMPLATES.rglob("*.html")), ids=lambda p: p.name)
def test_no_page_loads_anything_from_another_site(path):
    """Orbix is self-hosted: every page must work with no internet."""
    text = path.read_text()
    assert re.findall(r'<(?:script|link|img|iframe)[^>]+(?:src|href)="(?:https?:)?//[^"]+', text) == []


def test_every_icon_is_in_the_shipped_font():
    """The icon font holds only the icons listed in generator.css."""
    css = (TEMPLATES.parent / "static" / "generator.css").read_text()
    shipped = set(re.search(r"icon_names=([a-z_,]+) ", css)[1].split(","))
    page = (TEMPLATES / "generator/index.html").read_text() + (TEMPLATES / "_toast.html").read_text()
    used = set(re.findall(r"material-symbols-outlined[^>]*>\s*([a-z_]+)\s*<", page))
    used |= set(re.findall(r"icon\w*\.textContent\s*=\s*'([a-z_]+)'", page))
    assert used and used <= shipped
