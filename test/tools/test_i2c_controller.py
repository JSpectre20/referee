# SPDX-License-Identifier: Apache-2.0
"""firmware/engine/i2c_controller.s on the reference model, timed from outside: the SCL period (fSCL at
most 400 kHz), and what happens when the host or a target is slow. Both engines, both clocks. The chip
tests (test/test.py) run the same firmware against an EEPROM model through the pins.

Found by an outside review on 19 December: the clock ran at 469 kHz, and a host slower than 273 us
between a command and its byte used up the stretching budget, so a stretched byte got only seven clocks
and was still reported as sent."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import referee_host as host  # noqa: E402
import refmodel  # noqa: E402

SRC = (ROOT / "firmware" / "engine" / "i2c_controller.s").read_text()
SCL, SDA = 4, 8  # uio[2], uio[3]


def boot(e, clock):
    m = refmodel.Model()
    g, img, _ = host.build(SRC, {2: (e + 1, 2), 3: (e + 1, 2)}, clock_hz=clock, engine=e)
    for i, w in enumerate(g):
        assert m.write_global(i, w)
    for i, w in enumerate(img):
        assert m.write_engine(i, w, e)
    assert m.set_crc(0, host.refasm.crc16(g)) and m.set_crc(e + 1, host.refasm.crc16(img))
    assert m.run(e)
    return m


def drive(m, e, sends, cycles, rise_delay=0, stretch=None):
    """Run with open-drain lines pulled up. sends {cycle: IN byte}; rise_delay: cycles SCL takes to come
    up after the chip lets go (a slow bus); stretch (after, n): the first time the chip lets SCL go after
    cycle `after`, a target holds it low n cycles more. -> (cycles of every SCL rise, OUT bytes)."""
    rises, out, prev, left, held = [], [], 1, 0, None
    for c in range(cycles):
        if c in sends:
            assert m.in_push(sends[c], e)
        pins = 0xFF ^ m.pins()[1]
        if not pins & SCL:
            left = rise_delay
        elif left:
            left -= 1
            pins &= ~SCL
        if stretch and held is None and c >= stretch[0] and m.pins()[1] & SCL == 0 and not prev:
            held = c + stretch[1]  # the chip has just let go of a low SCL
        if held is not None and c < held:
            pins &= ~SCL
        if pins & SCL and not prev:
            rises.append(c)
        prev = pins & SCL
        m.step(0xF0, pins)
        b = m.out_pop(e)
        if b is not None:
            out.append(b)
    return rises, out


def one_byte(m, e, gap, first=650):
    return {first: ord("S"), first + 50: ord("X"), first + 50 + gap: 0xA5}


@pytest.mark.parametrize("e", [0, 1])
@pytest.mark.parametrize("clock", [60e6, 40e6])
@pytest.mark.parametrize("rise_delay", [0, 4, 23])
def test_the_clock_is_at_most_400_khz(e, clock, rise_delay):
    m = boot(e, clock)
    seq = [ord("S"), ord("X"), 0xA5, ord("A"), ord("X"), 0xFF, ord("K"), ord("S"), ord("X"), 0x3C, ord("A"), ord("P")]
    sends = {600 + 400 * k: b for k, b in enumerate(seq)}
    rises, out = drive(m, e, sends, 600 + 400 * len(seq) + 40000, rise_delay)
    assert len(out) == 7 and out[-1] == 0 and len(rises) == 29, (out, len(rises))  # 3 bytes, 3 ACKs, STOP done; 3 x 8 + 3 clocks, the repeated START, the STOP
    shortest = min(b - a for a, b in zip(rises, rises[1:])) / clock
    assert shortest >= 2.5e-6, f"{1 / shortest / 1e3:.1f} kHz"


@pytest.mark.parametrize("gap", [50, 1200, 31260, 60000])  # the host's byte after 'X': up to 1 ms late
def test_a_slow_host_does_not_cost_a_clock(gap):
    """A target stretches the first clock of the byte by 2 us. However late the byte came, it gets all
    eight clocks: the budget starts at each clock."""
    m = boot(0, 60e6)
    sends = one_byte(m, 0, gap)
    first = max(sends) + 10
    rises, out = drive(m, 0, sends, first + 4000, stretch=(first, 120))
    assert out == [0xA5] and len([r for r in rises if r > first]) == 8, (gap, out, rises)


def test_a_stuck_clock_stops_the_controller_and_frees_the_bus():
    m = boot(1, 60e6)
    sends = one_byte(m, 1, 50)
    first = max(sends) + 10
    rises, out = drive(m, 1, sends, first + 22000, stretch=(first, 30000))
    assert out == [] and not [r for r in rises if r > first]
    assert m.pins()[1] & (SCL | SDA) == 0, "both lines released"
    assert m.eng[1].state != "running", "halted: the host sees it"


def test_stretching_shorter_than_the_budget_is_waited_for():
    m = boot(1, 60e6)
    sends = one_byte(m, 1, 50)
    first = max(sends) + 10
    rises, out = drive(m, 1, sends, first + 20000, stretch=(first, 15000))
    assert out == [0xA5] and len([r for r in rises if r > first]) == 8
