# SPDX-License-Identifier: Apache-2.0
"""WS2812B on the Player bench, decoded by sigrok and judged from the same wire."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from protocol_bench import ROOT, Bench, capture, contract, have_sigrok, player, sigrok  # noqa: E402


def start(equ=None):
    b = Bench()
    b.net("din", pull=0)
    e = player(b, "ws2812_tx.s", {"uio0": "din"}, {"uio0": "pp"}, equ)
    b.run(1000)  # arm the monitor after RUN has enabled the pad and SET has driven it low
    assert b.started() and b.wave("din")[-1] == 0
    return b, e


def send(b, e, *pixels):
    """Host payload is GRB. Tests and sigrok use conventional RGB integers."""
    n = len(e.out())
    e.send(len(pixels))
    for rgb in pixels:
        e.send((rgb >> 8) & 255, rgb >> 16, rgb & 255)
    b.run_until(lambda: len(e.out()) > n, 30000)
    assert e.out()[-1] == 0


def wire(*frames, equ=None):
    b, e = start(equ)
    e.host_every = 1200  # one host byte per 20 us, one byte on the wire per 10 us
    for frame in frames:
        send(b, e, *frame)
    return b.wave("din")[1000:]


def edges(wave):
    return [i for i in range(1, len(wave)) if wave[i] != wave[i - 1]]


def check_grid(wave, frames):
    """Every edge, including byte and pixel boundaries. There is no rise at the end of the last bit."""
    transitions = edges(wave)
    assert wave[0] == wave[-1] == 0
    assert len(transitions) == 48 * sum(map(len, frames))
    pos = 0
    for frame in frames:
        first = transitions[pos]
        assert first - (transitions[pos - 1] if pos else 0) > 3000
        slot = first
        for rgb in frame:
            red, green, blue = rgb.to_bytes(3, "big")
            for byte in (green, red, blue):
                for shift in reversed(range(8)):
                    rise, fall = transitions[pos:pos + 2]
                    assert rise == slot
                    assert fall - rise == (48 if byte & (1 << shift) else 24)
                    pos += 2
                    slot += 75
    assert len(wave) - transitions[-1] > 3000


def oracle(wave):
    """Outer limits in 60 MHz ticks from the datasheet. Only closed intervals count.
    None of the test gaps is near the 2 us data/reset classifier's uncertainty band.
    """
    ts = edges(wave)
    for a, b in zip(ts, ts[1:]):
        ticks = b - a
        if wave[a]:
            yield "high_min", ticks, ticks >= 15
            yield "high_max", ticks, ticks <= 57
        elif ticks < 120:
            yield "low_min", ticks, ticks >= 18
            yield "low_max", ticks, ticks <= 60
        else:
            yield "reset", ticks, ticks > 3000


def judge(wave):
    prog = contract.Program(contract.Contract((ROOT / "contracts/ws2812.yaml").read_text()))
    rows, lost = capture.judge(prog, [wave])
    expected = list(oracle(wave))
    assert lost == 0 and len(rows) == len(expected)
    for (name, m, result, _), (rule, duration, legal) in zip(rows, expected):
        assert (name, m) == (rule, duration)
        if result != "CANT":
            assert result == ("PASS" if legal else "VIOL"), (name, m, result)
    return [(name, result) for name, _, result, _ in rows if result != "PASS"]


FRAMES = [(0x000000,), (0xFFFFFF, 0x00FF00), (0xFF0000, 0x0000FF), (0x123456, 0xAA55AA)]


def test_nominal_grid_and_every_judgment():
    w = wire(*FRAMES)
    check_grid(w, FRAMES)
    assert judge(w) == []


@pytest.mark.skipif(not have_sigrok(), reason="sigrok-cli unavailable")
def test_independent_rgb_decoder():
    lines = sigrok("rgb_led_ws281x:din=DIN", "rgb_led_ws281x=rgb", {"DIN": wire(*FRAMES)}, every=3)
    assert [line.split(": ")[-1] for line in lines] == [f"#{rgb:06x}" for frame in FRAMES for rgb in frame]


@pytest.mark.parametrize("rule,inside,outside", [
    ("high_min", 13, 12), ("high_max", 60, 61),
    ("low_min", 16, 15), ("low_max", 62, 63), ("reset", 2998, 2997),
])
def test_timing_faults_one_tick_apart(rule, inside, outside):
    # Adjacent ticks on the faulty side of the limit, for these cycle-aligned model edges.
    for duration, verdict in [(inside, "CANT"), (outside, "VIOL")]:
        high, low = (duration, 51) if rule.startswith("high") else (24, duration)
        w = [0] * 200 + [1] * high + [0] * low + [1] * 24 + [0] * 200
        assert judge(w) == [(rule, verdict)]


def test_broken_zero_high_is_caught():
    w = wire((0,), equ={"T0H": 12})
    # The 75-cycle grid stays fixed. Each 12-cycle high leaves a 63-cycle
    # low, except the last one which merges into the final reset.
    high, low = ("high_min", "VIOL"), ("low_max", "VIOL")
    assert judge(w) == [high, low] * 23 + [high]


def test_late_host_discards_the_tail_and_recovers():
    b, e = start()
    e.send(2, 0xFF)  # withhold the other five bytes until the error report
    b.run_until(lambda: e.out(), 12000)
    assert e.out() == [1]
    assert len(edges(b.wave("din")[1000:])) == 16
    t = b.cycle
    e.send([0xFF] * 5)
    send(b, e, 0x123456)
    check_grid(b.wave("din")[t:], [(0x123456,)])


def test_bad_count_consumes_no_pixel():
    b, e = start()
    e.send(0, 3)
    b.run_until(lambda: len(e.out()) == 2, 100)
    assert e.out() == [2, 2] and not any(b.wave("din")[1000:])
