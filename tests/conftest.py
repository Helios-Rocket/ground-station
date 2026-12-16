"""Shared fixtures: build a GroundStation from an inline config in a temp dir."""

import time

import pytest

from helios_gs.core.app import GroundStation
from helios_gs.core.config import AppConfig
from helios_gs.sim.flight import FlightProfile, reset_shared_profile


@pytest.fixture
def make_station(tmp_path):
    stations = []

    def _make(plugins, sim=None, **station):
        cfg = AppConfig.model_validate(
            {"station": {"recording_dir": str(tmp_path), "status_period": 0.2, **station},
             "plugins": plugins, "sim": sim or {}})
        gs = GroundStation(cfg, session_name="test")
        stations.append(gs)
        return gs

    yield _make
    for gs in stations:
        if gs.started:
            gs.stop()


@pytest.fixture(autouse=True)
def fast_flight():
    """Short flight profile that is already in boost when tests start."""
    reset_shared_profile(FlightProfile(pad_s=0.0, landed_s=1.0, start=time.monotonic() - 1.0))
    yield
    reset_shared_profile(None)


def wait_for(pred, timeout=5.0, interval=0.02):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(interval)
    return False
