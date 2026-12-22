# SPDX-License-Identifier: Apache-2.0
"""MIDI DIN TX at the logic pin, ahead of the current-loop driver."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from protocol_bench import Bench, have_sigrok, judged, player, sigrok  # noqa: E402

BIT = 1920


def transmit(data, equ=None, every=1200):
    b = Bench()
    b.net("tx", pull=1)
    e = player(b, "midi_tx.s", {"uio0": "tx"}, {"uio0": "pp"}, equ)
    e.host_every = every
    b.run(1200)
    e.send(data)
    b.run((len(data) + 1) * max(every, 10 * BIT + 500))
    assert not e.host_in and not e.model.fifo_in
    return b.wave("tx")


def check_bits(wave, expected):
    """Match every cycle, including the stop and idle around each character."""
    i = 0
    for byte in expected:
        i = wave.index(0, i)
        bits = [0] + [(byte >> j) & 1 for j in range(8)] + [1]
        for bit in bits:
            assert wave[i:i+BIT] == [bit] * BIT
            i += BIT
    assert all(wave[i:])


def midi(wave):
    if not have_sigrok():
        pytest.skip("needs sigrok uart and midi")
    lines = sigrok("uart:rx=TX:baudrate=31250,midi", "midi", {"TX": wave}, every=30)
    return [s.split(": ", 1)[1] for s in lines]


def test_running_status_across_clock_and_control_change():
    # A second Note On uses running status. F8 interrupts after its key number.
    data = [0x90, 60, 100, 64, 0xf8, 75, 0xb0, 7, 100, 0x80, 60, 0, 64, 0]
    wave = transmit(data)
    check_bits(wave, data)
    table = judged("midi", wave)
    assert all(v["PASS"] and not v["VIOL"] and not v["CANT"] for v in table.values()), table
    first, clock, second, cc, off1, off2 = midi(wave)
    assert "Channel 1: note on (note = 60 " in first and "velocity = 100" in first
    assert clock == "System Realtime: timing clock"
    assert "note on (note = 64 " in second and "velocity = 75" in second
    assert "control change" in cc and "volume" in cc and "0x64" in cc
    assert "note off (note = 60 " in off1 and "note off (note = 64 " in off2


@pytest.mark.parametrize("every", [1200, 26400])
def test_channel_sixteen_and_late_feeder(every):
    data = [0x9f, 0, 127, 127, 1]
    wave = transmit(data, every=every)
    check_bits(wave, data)
    first, second = midi(wave)
    assert "Channel 16: note on (note = 0 " in first and "velocity = 127" in first
    assert "Channel 16: note on (note = 127 " in second and "velocity = 1)" in second


@pytest.mark.parametrize("width,name,want", [
    (1892, "low_min", "VIOL"), (1901, "low_min", "CANT"), (1920, "low_min", "PASS"),
    (1892, "high_min", "VIOL"), (1901, "high_min", "CANT"), (1920, "high_min", "PASS"),
    (1947, "low_max", "VIOL"), (1939, "low_max", "CANT"), (1920, "low_max", "PASS"),
])
def test_one_cell(width, name, want):
    # Independent physical oracle at nominal clock: invert 31.25 kbaud ±1%.
    limit = BIT * 100 / (101 if name.endswith("_min") else 99)
    violates = width < limit if name.endswith("_min") else width > limit
    if want != "CANT":
        assert violates == (want == "VIOL")
    pulse = [0] * BIT + [1] * width + [0] * BIT if name == "high_min" else [0] * width
    counts = judged("midi", [1] * 100 + pulse + [1] * 100)[name]
    assert counts[want] == 1 and sum(counts[k] for k in ("PASS", "VIOL", "CANT")) == 1


@pytest.mark.parametrize("field,value,rule", [
    ("START", 1860, "low_min"), ("DATA", 1980, "low_max"), ("STOP", 1800, "high_min"),
])
def test_timing_mutants(field, value, rule):
    # 0x55 has one-bit lows and ends low, so its stop is visible before the next byte.
    wave = transmit([0x91, 0x55, 1], {field: value})
    assert judged("midi", wave)[rule]["VIOL"] > 0
