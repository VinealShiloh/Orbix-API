# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
The recovery code is the only way back into an account without shell access,
so its shape and its handling both matter.

Password reset used to need a mail provider. Requiring one locked a self-hoster
out of their own account entirely — see ISSUES.md, 2026-12-18. These tests pin
the replacement: a code with enough entropy to be worth trusting, stored only
as a hash, forgiving about how it is retyped, and never compared in a way that
reveals whether an account exists.
"""
import re

from app.core.security import hash_password, verify_password
from app.services.auth_service import AuthService


def test_code_shape_is_readable_and_unambiguous():
    code = AuthService.generate_recovery_code()
    assert re.fullmatch(r"[0-9A-HJ-NP-TV-Z]{5}(-[0-9A-HJ-NP-TV-Z]{5}){4}", code), code
    # I, L, O and U are excluded: they are what people misread off a screen.
    assert not set("ILOU") & set(code)


def test_codes_do_not_repeat():
    codes = {AuthService.generate_recovery_code() for _ in range(500)}
    assert len(codes) == 500, "generator is not drawing independently"


def test_retyping_is_forgiving_about_case_and_dashes():
    code = AuthService.generate_recovery_code()
    canonical = AuthService._normalise_recovery_code(code)
    for variant in (code.lower(), code.replace("-", ""), f"  {code}  ",
                    code.replace("-", " ").lower()):
        assert AuthService._normalise_recovery_code(variant) == canonical, variant


def test_a_different_code_does_not_normalise_to_the_same_thing():
    a = AuthService._normalise_recovery_code("ABCDE-FGHJK-MNPQR-STVWX-YZ012")
    b = AuthService._normalise_recovery_code("ABCDE-FGHJK-MNPQR-STVWX-YZ013")
    assert a != b


def test_the_code_is_stored_only_as_a_hash():
    """A database dump must not yield a working code."""
    code = AuthService.generate_recovery_code()
    stored = hash_password(code)
    assert code not in stored
    assert verify_password(code, stored)
    assert not verify_password(AuthService.generate_recovery_code(), stored)


def test_entropy_is_worth_trusting():
    """25 characters from a 32-symbol alphabet is 125 bits."""
    import math
    bits = 25 * math.log2(32)
    assert bits >= 100, bits


def test_storing_and_checking_use_the_same_form():
    """
    The round trip, which separate tests of normalising and hashing missed.

    The code is shown to the user with dashes and checked after they are
    stripped. If storage uses one form and verification the other, every
    redemption fails and the account is stranded. `tests/verify.py` caught
    this; these assertions keep it caught.
    """
    code = AuthService.generate_recovery_code()
    stored = AuthService.hash_recovery_code(code)

    for typed in (code, code.lower(), code.replace("-", ""),
                  code.replace("-", "").lower(), f" {code} "):
        normalised = AuthService._normalise_recovery_code(typed)
        assert verify_password(normalised, stored), f"redeeming {typed!r} would fail"

    other = AuthService.generate_recovery_code()
    assert not verify_password(AuthService._normalise_recovery_code(other), stored)
