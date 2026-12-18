# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
The success/error rates on the analytics page.

Refused writes are excluded from the denominator, not just the numerator.
That is the whole point of the function, so that is what these pin down.
"""
import pytest

from app.routes.analytics import _rates


def test_refusals_leave_the_denominator():
    # 6,844 logged, 574 of them refused writes, 49 real errors.
    # Over real traffic (6,270) that is 0.8%. Over everything it would be
    # 0.7% -- a different number reported for the same traffic.
    error, success = _rates(total=6844, refused=574, errors=49)
    assert error == 0.8
    assert success == 99.2


def test_rates_sum_to_a_hundred():
    error, success = _rates(total=1000, refused=100, errors=90)
    assert error == 10.0
    assert success == 90.0
    assert error + success == 100.0


def test_traffic_that_was_entirely_refused_does_not_divide_by_zero():
    # A user whose only traffic was refused writes. Real: it is what an
    # unconfigured client pointed at Orbix produces on day one.
    assert _rates(total=574, refused=574, errors=0) == (0.0, 0.0)


def test_no_traffic_at_all():
    assert _rates(total=0, refused=0, errors=0) == (0.0, 0.0)


def test_a_clean_window_is_a_hundred_percent():
    assert _rates(total=500, refused=0, errors=0) == (0.0, 100.0)


@pytest.mark.parametrize("total,refused,errors", [
    (100, 0, 100),   # every request failed
    (100, 50, 50),   # every served request failed
])
def test_total_failure_reads_as_zero_percent_success(total, refused, errors):
    error, success = _rates(total, refused, errors)
    assert error == 100.0
    assert success == 0.0
