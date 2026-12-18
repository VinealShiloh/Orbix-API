#!/usr/bin/env python3
# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
scripts/seed-staging.py — populate a staging DB with known test users.

Without seed data "staging" is just an empty DB you can't exercise. This
gives every staging deploy a predictable login surface so the smoke
script (and you, manually) can hit real flows immediately.

Idempotent: re-running is safe. Existing users by email are left alone.

Safety:
  - Refuses to run when ENVIRONMENT=production (hard fail).
  - Requires --yes-i-am-not-prod as a second safety belt (in case
    ENVIRONMENT is misconfigured on the target).

Usage (Railway sets these as env vars already; this is the shape):
  ENVIRONMENT=staging \\
  PLATFORM_DB_HOST=<staging-pg-host> \\
  PLATFORM_DB_PORT=5432 \\
  PLATFORM_DB_NAME=<staging-db-name> \\
  PLATFORM_DB_USER=<staging-db-user> \\
  PLATFORM_DB_PASSWORD=<staging-db-password> \\
  python scripts/seed-staging.py --yes-i-am-not-prod
"""
import argparse
import sys
from pathlib import Path

# Make project root importable when invoked from anywhere (Railway shell,
# CI, local). Mirrors what tests/conftest.py does.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import text

from app.core.config import settings
from app.core.engine import get_platform_engine
from app.core.security import hash_password


# Single known password for all seeded accounts. Printed at the end so the
# smoke script + a human operator can use it. NEVER use this password shape
# in production — the value is fine to commit because it only works against
# DBs explicitly seeded by this script (which refuses prod).
SEED_PASSWORD = "StagingTest1!"

SEED_USERS = [
    {
        "username":       "staging_admin",
        "email":          "admin@orbix.staging",
        "full_name":      "Staging Admin",
        "is_admin":       True,
        "email_verified": True,
    },
    {
        "username":       "staging_user",
        "email":          "user@orbix.staging",
        "full_name":      "Staging User",
        "is_admin":       False,
        "email_verified": True,
    },
    {
        "username":       "staging_unverified",
        "email":          "unverified@orbix.staging",
        "full_name":      "Staging Unverified",
        "is_admin":       False,
        "email_verified": False,
    },
]


def _refuse_if_production():
    if settings.is_production():
        print("REFUSED: ENVIRONMENT=production. This script is for staging only.",
              file=sys.stderr)
        sys.exit(2)


def _seed_user(conn, user: dict, password_hash: str) -> str:
    """
    Insert the user if missing. Returns one of: 'created', 'exists'.
    """
    existing = conn.execute(
        text("SELECT id FROM users WHERE email = :email"),
        {"email": user["email"]},
    ).fetchone()
    if existing:
        return "exists"

    conn.execute(
        text("""
            INSERT INTO users (
                username, email, password_hash, full_name,
                is_active, is_admin, email_verified
            )
            VALUES (
                :username, :email, :password_hash, :full_name,
                true, :is_admin, :email_verified
            )
        """),
        {
            "username":       user["username"],
            "email":          user["email"],
            "password_hash":  password_hash,
            "full_name":      user["full_name"],
            "is_admin":       user["is_admin"],
            "email_verified": user["email_verified"],
        },
    )
    return "created"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--yes-i-am-not-prod",
        action="store_true",
        help="Second safety check. Required even when ENVIRONMENT != production.",
    )
    args = ap.parse_args()

    _refuse_if_production()

    if not args.yes_i_am_not_prod:
        print("REFUSED: --yes-i-am-not-prod flag is required.", file=sys.stderr)
        sys.exit(2)

    print(f"→ seeding into ENVIRONMENT={settings.environment!r}")
    print(f"→ DB: {settings.platform_db_host or '(from DATABASE_URL)'}")

    # Hash the seed password ONCE — all three users share it.
    pw_hash = hash_password(SEED_PASSWORD)

    engine = get_platform_engine()
    summary = []
    with engine.begin() as conn:
        for user in SEED_USERS:
            status = _seed_user(conn, user, pw_hash)
            summary.append((user["email"], status))

    print()
    print("Seed result:")
    for email, status in summary:
        marker = "+" if status == "created" else "·"
        print(f"  {marker} {email:35s} {status}")

    print()
    print("Login credentials for ALL seeded users:")
    print(f"  password: {SEED_PASSWORD}")
    print()
    print("Smoke-test logins:")
    print(f"  https://<staging-host>/auth/login")
    print(f"    → admin@orbix.staging      (is_admin=true,  verified)")
    print(f"    → user@orbix.staging       (regular,        verified)")
    print(f"    → unverified@orbix.staging (should NOT be able to log in)")


if __name__ == "__main__":
    main()
