#!/usr/bin/env python3
# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Smoke checks the CI gate runs on every push / PR. No DB, no network, no
secrets — purely structural validation that the codebase hasn't regressed:

  1. app.main imports cleanly (catches typos, missing imports, circular refs)
  2. Every Jinja template compiles (catches `{% raw %}` / syntax breakage)
  3. Every Python module under app/ imports cleanly (catches stale imports)
  4. Migrations are sequentially numbered with no gaps (catches accidental skips)
  5. No obvious committed secrets (very dumb regex — defense in depth, not auth)

Exits 0 on success, non-zero with a clear message on failure.
"""
from __future__ import annotations

import importlib
import re
import sys
import os
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
APP  = ROOT / "app"


def _fail(msg: str) -> None:
    print(f"❌ {msg}", file=sys.stderr)
    sys.exit(1)


def _ok(msg: str) -> None:
    print(f"✓  {msg}")


def check_app_imports() -> None:
    """app.main must import without DB / secret access."""
    # The app reads settings at import; force a sane test config if absent.
    os.environ.setdefault("SESSION_SECRET_KEY", "ci-smoke-key-not-used-anywhere-32+chars-long")
    os.environ.setdefault("DB_ENCRYPTION_KEY",  "ci-smoke-encryption-key-32+chars-long-pad")
    os.environ.setdefault("DB_ENCRYPTION_SALT", "ci-smoke-salt")
    os.environ.setdefault("ENVIRONMENT", "development")
    # Avoid DB connection at import time
    os.environ.setdefault("PLATFORM_DB_HOST", "localhost")
    sys.path.insert(0, str(ROOT))
    try:
        import app.main  # noqa: F401
    except Exception as exc:
        _fail(f"app.main import failed: {type(exc).__name__}: {exc}")
    _ok("app.main imports cleanly")


def check_templates() -> None:
    """Every .html under app/templates compiles as Jinja2."""
    import jinja2

    env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(APP / "templates")))
    templates = list((APP / "templates").rglob("*.html"))
    if not templates:
        _fail("no templates found under app/templates")
    bad = []
    for t in templates:
        rel = t.relative_to(APP / "templates").as_posix()
        try:
            env.get_template(rel)
        except Exception as exc:
            bad.append(f"  {rel}: {type(exc).__name__}: {exc}")
    if bad:
        _fail("Templates failed to compile:\n" + "\n".join(bad))
    _ok(f"{len(templates)} templates compile cleanly")


def check_all_modules_import() -> None:
    """Every .py module under app/ imports without error."""
    bad = []
    count = 0
    for py in APP.rglob("*.py"):
        if py.name == "__init__.py":
            mod = py.parent.relative_to(ROOT).as_posix().replace("/", ".")
        else:
            mod = py.with_suffix("").relative_to(ROOT).as_posix().replace("/", ".")
        if mod.endswith(".__init__"):
            mod = mod[: -len(".__init__")]
        try:
            importlib.import_module(mod)
            count += 1
        except Exception as exc:
            bad.append(f"  {mod}: {type(exc).__name__}: {exc}")
    if bad:
        _fail("Modules failed to import:\n" + "\n".join(bad))
    _ok(f"{count} modules import cleanly")


def check_migrations_sequential() -> None:
    """Migration filenames must be 0NN_*.sql, contiguous, no gaps."""
    migs = sorted((ROOT / "migrations").glob("[0-9][0-9][0-9]_*.sql"))
    nums = [int(m.name[:3]) for m in migs]
    expected = list(range(1, len(migs) + 1))
    if nums != expected:
        missing = sorted(set(expected) - set(nums))
        dupes   = [n for n in nums if nums.count(n) > 1]
        _fail(f"Migration numbering broken. found={nums} missing={missing} dupes={dupes}")
    _ok(f"{len(migs)} migrations are sequentially numbered ({nums[0]:03d} → {nums[-1]:03d})")


def check_no_committed_secrets() -> None:
    """
    Defense-in-depth grep for obvious leaked secrets. Not a substitute for
    auth — just catches the embarrassing ones (live API keys pasted into code).
    """
    # Patterns chosen for high signal / low false-positive rate.
    patterns = [
        (re.compile(r"sk_live_[A-Za-z0-9]{20,}"),       "Stripe live secret key"),
        (re.compile(r"sk_test_[A-Za-z0-9]{20,}"),       "Stripe test secret key"),
        (re.compile(r"AKIA[0-9A-Z]{16}"),               "AWS access key ID"),
        (re.compile(r"ghp_[A-Za-z0-9]{36}"),            "GitHub personal token"),
        (re.compile(r"github_pat_[A-Za-z0-9_]{60,}"),   "GitHub fine-grained PAT"),
        (re.compile(r"xox[abp]-[A-Za-z0-9-]{20,}"),     "Slack token"),
        (re.compile(r"-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----"), "Private key block"),
    ]
    skip_dirs = {".git", "venv", ".venv", "__pycache__", "node_modules", "graphify-out"}
    skip_exts = {".pyc", ".png", ".jpg", ".jpeg", ".svg", ".ico", ".lock", ".db", ".gz"}
    hits = []
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in skip_dirs for part in path.parts):
            continue
        if path.suffix.lower() in skip_exts:
            continue
        # Skip this very file (regex patterns above would self-match)
        if path == Path(__file__):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for pat, label in patterns:
            m = pat.search(text)
            if m:
                hits.append(f"  {path.relative_to(ROOT)}: {label} (matched {m.group(0)[:18]}…)")
                break
    if hits:
        _fail("Possible committed secrets:\n" + "\n".join(hits))
    _ok("no obvious committed secrets")


def main() -> None:
    print("Running CI smoke checks…\n")
    check_migrations_sequential()
    check_no_committed_secrets()
    check_templates()
    check_app_imports()
    check_all_modules_import()
    print("\nAll smoke checks passed ✅")


if __name__ == "__main__":
    main()
