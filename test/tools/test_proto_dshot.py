# SPDX-License-Identifier: Apache-2.0
"""DShot300 on the Player bench: the frames are read back by a decoder written here from the
Betaflight guide (high widths, 16 bits MSB first, the nibble-XOR checksum), sigrok's `pwm` decoder gives
an outside opinion on every duty cycle, and the contract judges the same wire. The decoder shares no
code with the firmware: the firmware's checksum comes from the CRC unit, the decoder's from the formula."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from protocol_bench import Bench, have_sigrok, judged, player, sigrok  # noqa: E402

BIT, T0H, T1H = 200, 75, 150  # 60 MHz cycles: 3.333 us, 1.25 us, 2.5 us
GAP = 1200                    # the firmware's 20 us after the last bit period


def checksum(value):
    """Betaflight's DSHOT guide: crc = (value ^ (value >> 4) ^ (value >> 8)) & 0x0F."""
    return (value ^ (value >> 4) ^ (value >> 8)) & 0x0F


def packet(throttle, telemetry=0):
    value = throttle << 1 | telemetry
    return value << 4 | checksum(value)


def start(equ=None):
    b = Bench()
    b.net("tx", pull=0)
    e = player(b, "dshot_tx.s", {"uio0": "tx"}, {"uio0": "pp"}, equ)
    b.run(1000)
    assert b.started() and b.wave("tx")[-1] == 0
    return b, e


def transmit(frames, equ=None, every=1200, burst=False):
    """frames: (throttle, telemetry) pairs. One host byte per `every` cycles (20 us by default). burst:
    queue every byte at once (the IN FIFO holds two frames), so frames follow each other after the
    firmware's own gap; otherwise the host waits for each frame's OUT byte before the next."""
    b, e = start(equ)
    e.host_every = every
    host = [(v >> 4, (v & 15) << 4) for v in (t << 1 | m for t, m in frames)]
    if burst:
        e.send([x for pair in host for x in pair])
        b.run_until(lambda: len(e.out()) == len(frames), len(frames) * (40 * BIT + 4 * every))
    for pair in ([] if burst else host):
        n = len(e.out())
        e.send(*pair)
        b.run_until(lambda: len(e.out()) > n, 40 * BIT + 4 * every)
    assert e.out() == [0] * len(frames)
    b.run(500)
    return b.wave("tx")[1000:]


def edges(wave):
    return [i for i in range(1, len(wave)) if wave[i] != wave[i - 1]]


def decode(wave):
    """-> [(throttle, telemetry)]; asserts every checksum and the frame shape. A high under the 1.875 us
    midpoint is a zero, over it a one; a low of 5 us or more ends a frame."""
    ts = edges(wave)
    assert wave[0] == 0 and len(ts) % 2 == 0
    frames, bits = [], []
    for k in range(0, len(ts), 2):
        rise, fall = ts[k], ts[k + 1]
        bits.append(int(fall - rise > 112))
        nxt = ts[k + 2] if k + 2 < len(ts) else len(wave)
        if nxt - fall >= 300:
            assert len(bits) == 16, bits
            word = int("".join(map(str, bits)), 2)
            value = word >> 4
            assert word & 15 == checksum(value), f"checksum of {value:#05x}: {word & 15:#x}"
            frames.append((value >> 1, value & 1))
            bits = []
    assert bits == []
    return frames


def check_grid(wave, frames):
    """Every edge on the 200-cycle grid, every high exactly 75 or 150 cycles, at least the gap between."""
    ts = edges(wave)
    assert len(ts) == 32 * len(frames)
    for f, (throttle, telemetry) in enumerate(frames):
        word = packet(throttle, telemetry)
        first = ts[32 * f]
        if f:
            assert first - ts[32 * f - 1] >= GAP
        for k in range(16):
            rise, fall = ts[32 * f + 2 * k: 32 * f + 2 * k + 2]
            assert rise == first + k * BIT
            assert fall - rise == (T1H if word >> (15 - k) & 1 else T0H)


FRAMES = [(0, 0), (48, 0), (1046, 1), (2047, 0), (1, 1), (0x555, 0), (0x2AA, 1)]


def test_frames_on_the_grid_decoded_and_judged():
    w = transmit(FRAMES)
    check_grid(w, FRAMES)
    assert decode(w) == FRAMES
    table = judged("dshot", w)
    # The capture's first rise has no fall before it: its low is CAN'T TELL, nothing else is.
    low = table.pop("low_min")
    assert (low["PASS"], low["VIOL"], low["CANT"]) == (16 * len(FRAMES) - 1, 0, 1), low
    assert all(v["VIOL"] == v["CANT"] == 0 for v in table.values()), table
    assert all(v["PASS"] > 0 for r, v in table.items() if r != "gap_min"), table
    assert table["gap_min"]["PASS"] == len(FRAMES) - 1


def test_back_to_back_frames_keep_the_firmware_gap():
    w = transmit(FRAMES, burst=True)
    check_grid(w, FRAMES)
    ts = edges(w)
    gaps = [ts[32 * f] - ts[32 * f - 1] for f in range(1, len(FRAMES))]
    assert min(gaps) - (BIT - T1H) <= GAP + 2 * BIT, gaps  # the host kept up: no long waits
    assert decode(w) == FRAMES
    table = judged("dshot", w)
    assert all(v["VIOL"] == 0 for v in table.values()) and table["gap_min"]["PASS"] == len(FRAMES) - 1, table


def test_late_host_only_lengthens_the_gap():
    frames = [(1000, 0), (1001, 1), (1002, 0)]
    w = transmit(frames, every=6000)  # 100 us per host byte
    check_grid(w, frames)
    assert decode(w) == frames


@pytest.mark.skipif(not have_sigrok(), reason="sigrok-cli unavailable")
def test_independent_duty_cycles():
    frames = [(0x555, 0), (1046, 1)]
    w = transmit(frames)
    lines = sigrok("pwm:data=TX", "pwm=duty-cycle", {"TX": w}, every=5)
    duties = [float(line.split(": ")[-1].rstrip("%")) for line in lines]
    # sigrok measures rise to rise: inside a frame every period is 3.333 us, so duties are exactly
    # 37.5 % and 75 %; the last bit of a frame is measured against the next frame (a long period).
    want = []
    for throttle, telemetry in frames:
        word = packet(throttle, telemetry)
        want += [75.0 if word >> (15 - k) & 1 else 37.5 for k in range(15)] + [None]
    want = want[:-1]
    assert len(duties) == len(want)
    for got, expect in zip(duties, want):
        if expect is not None:
            assert abs(got - expect) < 0.5, (got, expect)


# Each rule near its limit, against an oracle written from the fixture profile (nominal +-10 % highs,
# period +-3 %), at the nominal clock. Inside the certificate's PASS / VIOLATION regions the verdict
# must be that one; between them CAN'T TELL is allowed.
LIMITS = {
    "high_min": ("high", "min", 1125.0), "zero_high_max": ("high", "max", 1375.0),
    "one_high_min": ("high", "min", 2250.0), "high_max": ("high", "max", 2750.0),
    "low_min": ("low", "min", 1e9 / 300000 * 0.97 - 2750.0),
    "zero_low_max": ("low", "max", 1e9 / 300000 * 1.03 - 1125.0),
    "gap_min": ("low", "min", 10000.0),
}


@pytest.mark.parametrize("rule,cycles,want", [
    ("high_min", 60, "VIOL"), ("high_min", 75, "PASS"),
    ("zero_high_max", 90, "VIOL"), ("zero_high_max", 75, "PASS"),
    ("one_high_min", 125, "VIOL"), ("one_high_min", 150, "PASS"),
    ("high_max", 172, "VIOL"), ("high_max", 150, "PASS"),
    ("low_min", 22, "VIOL"), ("low_min", 50, "PASS"),
    ("zero_low_max", 146, "VIOL"), ("zero_low_max", 125, "PASS"),
    ("gap_min", 590, "VIOL"), ("gap_min", 700, "PASS"),
])
def test_one_level_near_each_limit(rule, cycles, want):
    level, kind, limit = LIMITS[rule]
    ns = cycles * 1e9 / 60e6
    assert (ns < limit if kind == "min" else ns > limit) == (want == "VIOL")
    if level == "high":
        w = [0] * 2000 + [1] * cycles + [0] * 2000
    else:
        w = [0] * 2000 + [1] * 75 + [0] * cycles + [1] * 75 + [0] * 2000
    counts = judged("dshot", w)[rule]
    assert counts[want] >= 1 and counts["VIOL" if want == "PASS" else "PASS"] == 0, counts


@pytest.mark.parametrize("equ,rule", [
    ({"T0H": 60}, "high_min"), ({"T1H": 170}, "high_max"), ({"BIT": 170}, "low_min"),
    ({"GAP": 400}, "gap_min"), ({"T0H": 90}, "zero_high_max"),
])
def test_timing_mutants(equ, rule):
    w = transmit([(0x555, 0), (0x2AA, 1), (2047, 0)], equ, burst=True)
    assert judged("dshot", w)[rule]["VIOL"] > 0


def test_checksum_mutant_is_caught_by_the_decoder_not_the_referee():
    """A wrong polynomial keeps every timing: the Referee passes it (it judges levels, not content) and
    the decoder refuses the checksum."""
    w = transmit([(1046, 1), (0x555, 0)], {"POLYHI": 0x30})
    table = judged("dshot", w)
    assert all(v["VIOL"] == 0 for v in table.values()), table
    with pytest.raises(AssertionError, match="checksum"):
        decode(w)
