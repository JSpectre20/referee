# SPDX-License-Identifier: Apache-2.0
"""IRIG-G (DC level shift) on the Player bench. The decoder is written here from IRIG Standard 200-04 (6.6 and Table
6-15: which index carries which digit; Table C-1: rise and jitter); sigrok has no IRIG decoder. It shares nothing with
the firmware, which knows only groups of marks. The literal check is the standard's own example, Figure 6-5: day 173,
21:18:42.80, year 03.

A frame is 600,000 clocks. The tests of content run the same program with every length divided by ten (.equ), the
tests of timing run it as it is."""

import sys
from functools import lru_cache
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from protocol_bench import Bench, judged, player  # noqa: E402

US = 60  # clocks per microsecond
FAST = {"CELL": 600, "ZERO": 120, "ONE": 300, "POS": 480}
SETTLED = 1000  # the Player has started and set its pin (a push-pull pin is high for one clock at RUN)

# Table 6-15: index -> (field, weight). Every other data index is an index marker or a control bit.
WEIGHTS = {}
for field, first, weights in [("sec", 1, (1, 2, 4, 8)), ("sec", 6, (10, 20, 40)), ("min", 10, (1, 2, 4, 8)), ("min", 15, (10, 20, 40)),
                              ("hour", 20, (1, 2, 4, 8)), ("hour", 25, (10, 20)), ("day", 30, (1, 2, 4, 8)), ("day", 35, (10, 20, 40, 80)),
                              ("day", 40, (100, 200)), ("tenth", 45, (1, 2, 4, 8)), ("hundredth", 50, (1, 2, 4, 8)),
                              ("year", 60, (1, 2, 4, 8)), ("year", 65, (10, 20, 40, 80))]:
    for k, w in enumerate(weights):
        WEIGHTS[first + k] = (field, w)
INDEX_MARKERS = {5, 14, 18, 24, 27, 28, 34, 42, 43, 44, 54, 55, 56, 57, 58, 64}


def _bcd(value, w):
    unit = 100 if w >= 100 else 10 if w >= 10 else 1
    return value // unit % 10 & w // unit


def host(day=0, hour=0, minute=0, sec=0, tenth=0, hundredth=0, year=0, control=()):
    """The host's 19 bytes for one time (control: the control indices to set, 70..98)."""
    v = {"day": day, "hour": hour, "min": minute, "sec": sec, "tenth": tenth, "hundredth": hundredth, "year": year}
    bits = [int(k in control or (k in WEIGHTS and bool(_bcd(v[WEIGHTS[k][0]], WEIGHTS[k][1])))) for k in range(100)]
    out = [sum(bits[1 + k] << k for k in range(8))]
    for g in range(1, 10):
        out += [sum(bits[10 * g + k] << k for k in range(8)), bits[10 * g + 8] | (g == 9) << 1]
    return out


def marks(wave, start=SETTLED):
    """-> [(rise, length)] of the complete high levels."""
    out, up = [], None
    for c in range(start, len(wave)):
        if wave[c] and not wave[c - 1]:
            up = c
        elif not wave[c] and wave[c - 1] and up is not None:
            out.append((up, c - up))
            up = None
    return out


class BadCode(AssertionError):
    pass


def decode(wave, cell=6000, start=SETTLED):
    """-> [{day, hour, min, sec, tenth, hundredth, year, control, at}] of every frame, from the level alone. Checks: a mark every
    cell (leading edges, at most one clock, 16.7 ns, from their place: Table C-1's 20 ns), three lengths, Pr after P0, a
    position mark at every tenth index and nowhere else, index markers zero, BCD digits below ten and fields in range.
    ONE GRID FOR THE WHOLE CAPTURE, anchored at its first reference mark: a frame that starts late, or a slip of one clock
    per frame that adds up, is refused. A generator that was stopped and started again is a new capture: call decode
    again with `start` in the pause."""
    m = marks(wave, start)
    kind = []
    for at, n in m:
        near = min((20, 50, 80), key=lambda us: abs(n - us * cell // 100))
        if abs(n - near * cell / 100) > cell / 100:
            raise BadCode(f"a mark of {n} clocks at {at}")
        kind.append({20: 0, 50: 1, 80: "P"}[near])
    frames, i = [], 0
    while i < len(m):
        if kind[i] != "P":
            raise BadCode(f"no reference mark at {m[i][0]}")
        if i + 100 > len(m):
            raise BadCode(f"cut frame of {len(m) - i} marks")
        f, t0 = kind[i:i + 100], m[i][0]
        for k in range(100):
            off = m[i + k][0] - (m[0][0] + (i + k) * cell)
            if abs(off) > 1:
                raise BadCode(f"frame {i // 100}, index {k} is {off} clocks off")
            if (f[k] == "P") != (k == 0 or k % 10 == 9):
                raise BadCode(f"index {k} is {f[k]}")
        if any(f[k] for k in INDEX_MARKERS):
            raise BadCode("an index marker is not a zero")
        out = dict.fromkeys(("day", "hour", "min", "sec", "tenth", "hundredth", "year"), 0)
        for k, (field, w) in WEIGHTS.items():
            out[field] += w * f[k]
        for field in out:  # each decade is a decimal digit
            for unit in (1, 10, 100):
                if sum(w // unit for k, (g, w) in WEIGHTS.items() if g == field and f[k] and unit <= w < 10 * unit) > 9:
                    raise BadCode(f"{field}: not a decimal digit")
        if not (1 <= out["day"] <= 366 and out["hour"] < 24 and out["min"] < 60 and out["sec"] <= 60):
            raise BadCode(f"not a time: {out}")
        out["control"] = {k for k in range(70, 99) if f[k] == 1}
        out["at"] = t0
        frames.append(out)
        i += 100
    return frames


def generate(frames, equ=FAST, every=20, tail=1200, outs=None):
    """The Player sends `frames` (lists of host bytes). -> (wave, OUT)"""
    b = Bench()
    b.net("tc", pull=0)
    e = player(b, "irig_g_tx.s", {"uio0": "tc"}, {"uio0": "pp"}, equ)
    e.host_every = every
    b.run(SETTLED)
    e.send(*frames)
    cell = (equ or {}).get("CELL", 6000)
    want = len(frames) if outs is None else outs
    b.run_until(lambda: len(e.out()) >= want, (100 * len(frames) + 20) * cell)
    b.run(tail)
    return b.wave("tc"), e.out()


FIGURE = dict(day=173, hour=21, minute=18, sec=42, tenth=8, hundredth=0, year=3)  # IRIG 200-04, Figure 6-5


@lru_cache(maxsize=None)
def real_time():
    """One frame at the real lengths (the standard's figure), as every timing test uses it."""
    wave, out = generate([host(**FIGURE)], equ=None, every=1200, tail=6000)
    assert out == [0]
    return wave


def test_the_standards_own_example_mark_by_mark_no_decoder():
    """Figure 6-5 written out by hand from Table 6-15: which indices are ones in day 173, 21:18:42.80, year 03."""
    ones = {2, 8,              # seconds 42: 2; 40
            13, 15,            # minutes 18: 8; 10
            20, 26,            # hours 21: 1; 20
            30, 31, 35, 36, 37, 40,  # days 173: 1 + 2; 10 + 20 + 40; 100
            48,                # 0.8 s
            60, 61}            # year 03: 1 + 2
    m = marks(real_time())
    assert len(m) == 100
    for k, (at, n) in enumerate(m):
        us = 80 if k == 0 or k % 10 == 9 else 50 if k in ones else 20
        assert n == us * US, (k, n / US)
        assert at - m[0][0] == k * 100 * US, k  # no jitter at all, against 20 ns allowed


def test_the_decoder_reads_the_example():
    got = decode(real_time())
    assert len(got) == 1
    assert {k: got[0][k] for k in ("day", "hour", "min", "sec", "tenth", "hundredth", "year")} == \
        dict(day=173, hour=21, min=18, sec=42, tenth=8, hundredth=0, year=3)


def test_the_real_code_passes_every_rule():
    t = judged("irig_g", real_time()[SETTLED:])
    assert all(v["VIOL"] == 0 and v["CANT"] == (k == "gap_min") for k, v in t.items()), t  # (no gap before the first mark)
    # 100 marks: 15 ones, 11 position marks (Pr, P1..P9, P0) and 74 zeros
    assert t["zero_max"]["PASS"] == 74 and t["one_min"]["PASS"] == 26 and t["one_max"]["PASS"] == 15, t
    assert t["pos_min"]["PASS"] == 11 and t["pos_max"]["PASS"] == 100 and t["gap_min"]["PASS"] == 99, t


@pytest.mark.parametrize("a", [dict(day=1), dict(day=366, hour=23, minute=59, sec=59, tenth=9, hundredth=9, year=99),
                               dict(day=299, hour=19, minute=47, sec=36, tenth=5, hundredth=7, year=26, control=(70, 78, 98)),
                               dict(day=88, hour=8, minute=8, sec=60, year=88)])
def test_times(a):
    wave, out = generate([host(**a)])
    got = decode(wave, 600)[0]
    want = dict(hour=0, minute=0, sec=0, tenth=0, hundredth=0, year=0, control=()) | a
    assert out == [0] and got["control"] == set(want["control"])
    assert (got["day"], got["hour"], got["min"], got["sec"], got["tenth"], got["hundredth"], got["year"]) == \
        tuple(want[k] for k in ("day", "hour", "minute", "sec", "tenth", "hundredth", "year"))


def test_frames_join_without_a_gap_over_new_year():
    """23:59:59.98, .99 of day 365, then day 1 of the next year: 300 marks on one grid, P0 straight into Pr."""
    f = [host(365, 23, 59, 59, 9, 8, 26), host(365, 23, 59, 59, 9, 9, 26), host(1, year=27)]
    wave, out = generate(f)
    got = decode(wave, 600)
    assert out == [0, 0, 0] and [(g["day"], g["hundredth"], g["year"]) for g in got] == [(365, 8, 26), (365, 9, 26), (1, 0, 27)]
    assert got[1]["at"] - got[0]["at"] == got[2]["at"] - got[1]["at"] == 100 * 600


def shifted(wave, shifts, cell=600):
    """`wave` with n clocks put in (n > 0) or taken out (n < 0) of the gap before mark number j, for (j, n) in shifts."""
    w = list(wave)
    for j, n in sorted(shifts, reverse=True):
        at = marks(w)[j][0]
        w[at + min(n, 0):at] = [0] * max(n, 0)
    return w


@pytest.mark.parametrize("second,third,ok", [(0, 0, True), (1, 0, True), (-1, 0, True), (1, -1, True), (2, 0, False), (-2, 0, False), (20, 0, False),
                                             (0, 2, False), (1, 1, False), (-1, -1, False)])
def test_the_grid_runs_on_over_the_frame_boundary(second, third, ok):
    """Three frames in one capture; the second and the third start some clocks off, and each is right inside. Every index
    counts from the capture's first reference mark, so a shift of more than one clock is refused, also when it is the sum
    of two that are allowed (Codex, C21-5: the decoder used to start a new grid with every frame)."""
    wave, _ = generate([host(1), host(1, hundredth=1), host(1, hundredth=2)])
    w = shifted(wave, [(100, second), (200, third)])
    if ok:
        assert [f["hundredth"] for f in decode(w, 600)] == [0, 1, 2]
    else:
        with pytest.raises(BadCode, match=rf"frame {1 if second not in (0, 1, -1) else 2}, index 0 is {second + third} clocks off"):
            decode(w, 600)


def test_two_clocks_at_the_boundary_at_the_real_rate_are_the_decoders_find():
    """600,002 clocks between two reference marks, 33 ns late (Table C-1: 20 ns). The lengths are all legal, so the Referee
    passes everything: no rule of this contract looks at that grid."""
    one = real_time()
    at = marks(one)[0][0]
    frame = (one[at:] + [0] * 600_000)[:600_000]
    good, late = ([0] * SETTLED + frame + [0] * n + frame + [0] * 1000 for n in (0, 2))
    assert len(decode(good)) == 2
    with pytest.raises(BadCode, match="frame 1, index 0 is 2 clocks off"):
        decode(late)
    t = judged("irig_g", late[SETTLED + 540_000:SETTLED + 660_000])
    assert all(v["VIOL"] == 0 for v in t.values()) and t["gap_min"]["PASS"] > 0, t


def test_a_missing_byte_cuts_the_frame_and_the_next_one_is_whole():
    b = Bench()
    b.net("tc", pull=0)
    e = player(b, "irig_g_tx.s", {"uio0": "tc"}, {"uio0": "pp"}, FAST)
    e.host_every = 20
    b.run(SETTLED)
    e.send(host(**FIGURE)[:6])  # the second group's first byte, and no more
    b.run_until(lambda: e.out() == [1], 60 * 600)
    b.run(1200)
    m = marks(b.wave("tc"))
    assert len(m) == 30 and m[-1][1] == 480 and b.wave("tc")[-1] == 0  # stopped after P3, line low
    with pytest.raises(BadCode, match="cut frame"):
        decode(b.wave("tc"), 600)
    at = len(b.wave("tc"))
    while e.model.out_pop() is not None:
        pass
    b.run(2000)
    # the byte that was left in IN starts a frame of its own: flush IN first, as the program says
    e.send(host(**FIGURE))
    b.run_until(lambda: e.out()[1:2] == [0], 140 * 600)
    assert decode(b.wave("tc"), 600, at)[0]["day"] == 173


@pytest.mark.parametrize("rule,mark,gap,want", [
    ("zero_min", 18.8, 60, "VIOL"), ("zero_min", 19.2, 60, "PASS"), ("zero_min", 19.0, 60, "CANT"),
    ("zero_max", 21.2, 60, "VIOL"), ("zero_max", 20.8, 60, "PASS"), ("zero_max", 21.0, 60, "CANT"),
    ("one_min", 48.8, 50, "VIOL"), ("one_min", 49.2, 50, "PASS"), ("one_min", 49.0, 50, "CANT"),
    ("one_max", 51.2, 50, "VIOL"), ("one_max", 50.8, 50, "PASS"), ("one_max", 51.0, 50, "CANT"),
    ("pos_min", 78.8, 30, "VIOL"), ("pos_min", 79.2, 30, "PASS"), ("pos_min", 79.0, 30, "CANT"),
    ("pos_max", 81.2, 30, "VIOL"), ("pos_max", 80.8, 30, "PASS"), ("pos_max", 81.0, 30, "CANT"),
    ("gap_min", 50, 18.8, "VIOL"), ("gap_min", 50, 19.2, "PASS"), ("gap_min", 50, 19.0, "CANT"),
    ("gap_max", 50, 81.2, "VIOL"), ("gap_max", 50, 80.8, "PASS"), ("gap_max", 50, 81.0, "CANT"),
])
def test_one_length_near_each_limit(rule, mark, gap, want):
    m, g = round(mark * US), round(gap * US)
    wave = [0] * 9000 + [1] * m + [0] * g + [1] * 3000 + [0] * 9000
    got = judged("irig_g", wave)[rule]
    limit = {"zero_min": 19, "zero_max": 21, "one_min": 49, "one_max": 51, "pos_min": 79, "pos_max": 81, "gap_min": 19, "gap_max": 81}[rule]
    length = gap if rule.startswith("gap") else mark
    legal = length >= limit if rule.endswith("min") else length <= limit
    assert got[want] >= 1 and got["VIOL"] == (want == "VIOL"), got
    assert want == "CANT" or legal == (want == "PASS")


@pytest.mark.parametrize("equ,rule", [({"ZERO": 1120}, "zero_min"), ({"ONE": 3080}, "one_max"), ({"POS": 4700}, "pos_min"),
                                      ({"CELL": 6100}, "gap_max")])
def test_a_wrong_constant_is_accused(equ, rule):
    """Planted in the firmware. (One 200-mark run would show the same: the first group is enough.)"""
    b = Bench()
    b.net("tc", pull=0)
    e = player(b, "irig_g_tx.s", {"uio0": "tc"}, {"uio0": "pp"}, equ)
    e.host_every = 1200
    b.run(SETTLED)
    e.send(host(**FIGURE)[:5])
    b.run(12 * 6100)
    assert judged("irig_g", b.wave("tc")[SETTLED:])[rule]["VIOL"] > 0


def test_what_only_the_decoder_sees():
    """A 10 ms code 0.5 % slow, a one where the calendar has none, and a position mark in the wrong place: every length
    is right, so the Referee passes them all. The decoder refuses each."""
    def wave_of(cells, cell=600):
        w = [0] * 1000
        for us in cells:
            w += [1] * (us * cell // 100) + [0] * (cell - us * cell // 100)
        return w + [0] * 600
    good = [80 if k == 0 or k % 10 == 9 else 50 if k in (1, 30) else 20 for k in range(100)]
    assert decode(wave_of(good), 600)[0]["day"] == 1
    swapped = good[:8] + [80, 20] + good[10:]
    marker = good[:5] + [50] + good[6:]
    digit = good[:1] + [50, 50, 50, 50] + good[5:]
    for bad, why in ((swapped, "index 8"), (marker, "index marker"), (digit, "decimal digit")):
        with pytest.raises(BadCode, match=why):
            decode(wave_of(bad), 600)
    with pytest.raises(BadCode, match="clocks off"):
        decode(wave_of(good, 603), 600)
    for cells in (swapped, marker, digit):
        real = wave_of(cells[:30], 6000)
        assert all(v["VIOL"] == 0 for v in judged("irig_g", real).values())
    slow = wave_of(good[:30], 6030)
    assert all(v["VIOL"] == 0 for v in judged("irig_g", slow).values())


def test_starting_the_referee_first_costs_verdicts_not_truth():
    """A push-pull pin is high for one clock at RUN. A Referee that already watches the resting-low line sees a pulse one
    sample long and then answers CAN'T TELL; it never accuses. So: Player first (protocols.yaml)."""
    wave = [0] * 200 + [1] + [0] * 1000 + real_time()[SETTLED:SETTLED + 60000]
    t = judged("irig_g", wave)
    assert all(v["VIOL"] == 0 and v["PASS"] == 0 for v in t.values()), t
