"""Attitude math: conventions, round trips and edge cases (vertical, inverted)."""

import math
import random

import numpy as np
import pytest

from helios_gs.core import attitude as att


def close(a, b, tol=1e-6):
    return all(abs(x - y) < tol for x, y in zip(a, b, strict=True))


def test_identity_is_vertical_on_pad():
    assert close(att.q_rotate(att.IDENTITY, (0, 0, 1)), (0, 0, 1))
    assert att.to_tilt(att.IDENTITY) == (0.0, 0.0, 0.0)


@pytest.mark.parametrize("heading,expect", [(0, (0, 1)), (90, (1, 0)), (180, (0, -1)), (270, (-1, 0))])
def test_tilt_leans_toward_heading(heading, expect):
    nose = att.q_rotate(att.from_tilt(90, heading), (0, 0, 1))
    assert close(nose, (*expect, 0))


def test_round_trip_random():
    rng = random.Random(3)
    for _ in range(2000):
        tilt, hdg, roll = rng.uniform(0.5, 179.5), rng.uniform(0, 360), rng.uniform(-179, 179)
        t2, h2, r2 = att.to_tilt(att.from_tilt(tilt, hdg, roll))
        assert t2 == pytest.approx(tilt, abs=1e-6)
        assert (h2 - hdg + 180) % 360 - 180 == pytest.approx(0, abs=1e-6)
        assert (r2 - roll + 180) % 360 - 180 == pytest.approx(0, abs=1e-6)


def test_vertical_and_inverted_are_finite():
    for q in (att.from_tilt(0, 123, 45), att.from_tilt(180, 0, 10)):
        t, h, r = att.to_tilt(q)
        assert all(math.isfinite(x) for x in (t, h, r))
    assert att.to_tilt(att.from_tilt(0, 0, 45))[2] == pytest.approx(45)


def test_matrix_matches_rotate_and_is_orthonormal():
    q = att.from_tilt(33, 210, -70)
    m = att.q_matrix(q)
    assert np.allclose(m @ m.T, np.eye(3))
    assert np.allclose(m @ [0.2, -1, 3], att.q_rotate(q, (0.2, -1, 3)))


def test_from_vector_and_slerp():
    q = att.from_vector((1, 1, math.sqrt(2)))
    t, h, _ = att.to_tilt(q)
    assert t == pytest.approx(45) and h == pytest.approx(45)
    a, b = att.from_tilt(0, 0), att.from_tilt(90, 90)
    mid = att.to_tilt(att.q_slerp(a, b, 0.5))
    assert mid[0] == pytest.approx(45, abs=1e-6)
    assert att.q_slerp(a, b, 0) == pytest.approx(a) and att.q_normalize((0, 0, 0, 0)) == att.IDENTITY


def test_attitude_message():
    m = att.attitude_message((2, 0, 0, 0), "imu", alt_m=None, rate=5.0)
    assert m["q"] == [1, 0, 0, 0] and m["pitch_deg"] == 90 and m["source"] == "imu"
    assert "alt_m" not in m and m["rate"] == 5.0
