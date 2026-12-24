# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Set an account's password from the host shell.

The fallback for when the recovery code is lost. Reset over HTTP needs the
code; this needs shell access to the machine Orbix runs on — and whoever has
that already has the database and the key that decrypts the stored connection
credentials, so it grants nothing new.

    python -m app.reset_password
    python -m app.reset_password --email you@example.com

Inside Docker:

    docker compose exec app python -m app.reset_password

The password is read with getpass, so it is never echoed and never lands in
the shell history. A new recovery code is printed once, and every existing
session for the account is ended.
"""
from __future__ import annotations

import argparse
import getpass
import sys


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.reset_password",
        description="Set an Orbix account's password from the host shell.",
    )
    parser.add_argument("--email", help="Account email. Prompted for if omitted.")
    args = parser.parse_args()

    # Imported here so --help works even when the database is unreachable.
    from app.core.security import validate_password_strength
    from app.services.auth_service import AuthService

    email = args.email or input("Account email: ").strip()
    if not email:
        print("No email given.", file=sys.stderr)
        return 2

    password = getpass.getpass("New password: ")
    if password != getpass.getpass("Repeat it: "):
        print("The two passwords do not match.", file=sys.stderr)
        return 2

    ok, policy_error = validate_password_strength(password)
    if not ok:
        print(policy_error, file=sys.stderr)
        return 2

    try:
        ok, error, recovery_code = AuthService.set_password_directly(email, password)
    except Exception as e:
        print(f"Could not reach the database: {type(e).__name__}: {e}", file=sys.stderr)
        return 1

    if not ok:
        print(error, file=sys.stderr)
        return 1

    print(f"\nPassword set for {email}. Every session for this account was ended.")
    print("\nNew recovery code — this is the only time it is shown:\n")
    print(f"    {recovery_code}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
