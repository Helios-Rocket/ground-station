"""Simulated radios can be made skippy (drop / outage) to rehearse a bad link."""

import time

from helios_gs.sim.devices import create_sim_device


def ticks(params, seconds=0.6):
    dev = create_sim_device("telebt", {"rate": "100", **params})
    n = [0]
    dev.tick = lambda: n.__setitem__(0, n[0] + 1)
    time.sleep(seconds)
    dev.close()
    return n[0]


def test_drop_loses_a_fraction_of_packets():
    full, half = ticks({}), ticks({"drop": "0.5", "seed": "3"})
    assert full > 40 and 0.3 * full < half < 0.7 * full


def test_outage_silences_the_link():
    assert ticks({"outage": "10:5"}, seconds=0.5) == 0  # first 5 s of every 10 are silent
    assert ticks({"outage": "0.2:0.1"}, seconds=0.6) < 0.75 * ticks({}, seconds=0.6)
