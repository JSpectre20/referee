# SPDX-License-Identifier: Apache-2.0
"""The UART timing referee (spike/firmware/uart_referee.s) against an independent oracle.

Traffic: 8N1 frames with random data, idle gaps and a transmitter baud error; the oracle reads the
waveform alone: every run (two consecutive edges of the line) is a rule-0 event ("at least one bit
minus the tolerance"), and every LOW run of at most 1.5 bits is also a rule-1 event ("a one-bit
low run: at most one bit plus the tolerance"; a high run can include idle time of any length). check() as in test_ref_i2c: every PASS / VIOLATION (or
unflagged, unpoisoned CAN'T TELL) must name an oracle event of the same rule and interval that
ended shortly before, and be what the rule gives for it. Edges on whole cycles (model resolution).
"""

import random
import re
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import asm_v1  # noqa: E402
from model_v1 import Model, verdict_rule, QUARTER  # noqa: E402
sys.path.insert(0, str(HERE))
from test_ref_i2c import m_matches, want_verdict  # noqa: E402  (v1 (M): an old edge's one-sided answer)

FW = HERE.parent / "firmware" / "uart_referee.s"
CLOCK = 60e6
BIT = CLOCK / 115200          # 520.83 cycles
RULES = {0: "run >= 1 bit - tol", 1: "one-bit low run <= 1 bit + tol"}
LATENCY = 40
STUCK = 3                      # v1 (T): rule 3, "a low run lasts at most BREAK_MAX", judged at a timeout (tnow)
BREAK_MAX = 20 * BIT           # must match the firmware's .equ BREAK_MAX


def uart_wave(rng, n_frames, err, glitches=0):
    """8N1 frames (LSB first) from a transmitter whose bit is BIT x (1 + err); idle gaps 0-3 bits."""
    lv = [1] * 400
    bit = BIT * (1 + err)
    for _ in range(n_frames):
        byte = rng.randrange(256)
        bits = [0] + [(byte >> i) & 1 for i in range(8)] + [1]
        t0 = len(lv)
        for k, b in enumerate(bits):
            lv += [b] * (round(t0 + (k + 1) * bit) - len(lv))
        lv += [1] * round(rng.choice([0, 0, rng.uniform(0, 3)]) * bit)
    lv += [1] * 400
    for _ in range(glitches):
        c, w = rng.randrange(450, len(lv) - 450), rng.randint(1, 5)
        lv[c:c + w] = [1 - lv[c - 1]] * w
    return lv


def oracle(lv):
    edges = [c for c in range(1, len(lv)) if lv[c] != lv[c - 1]]
    out = []
    for prev, c in zip([None] + edges, edges):
        run = None if prev is None else c - prev
        out.append((0, run, c))
        if run is not None and run <= 1.5 * BIT and lv[c] == 1:  # a low run (inside a frame) of <= 1.5 bits
            out.append((1, run, c))
    return out


def run_referee(lv, src=None, depth=2):  # depth 2 is the design (owner, 18 Nov)
    a = asm_v1.Assembler(CLOCK)
    src = FW.read_text() if src is None else src
    words = a.assemble(re.sub(r"\bjudge (\d+)(?!, flag)", r"judge \1, raw", src))
    img = a.image(words)
    md = Model(words=asm_v1.PROGRAM_WORDS, depth=depth)  # the Referee engine: 128 words (v1.0)
    g = asm_v1.global_image({})
    for i, w in enumerate(g):
        md.write_global(i, w)
    for i, w in enumerate(img):
        md.write_engine(i, w)
    md.set_crc(0, asm_v1.crc16(g))
    md.set_crc(1, asm_v1.crc16(img))
    assert md.run()
    for _ in range(300):
        md.step(lv[0] << 4, 0)
    assert md.state == "running"
    slots = []
    for k, v in enumerate(lv + [lv[-1]] * 200):
        md.step(v << 4, 0)
        x = md.verdict_pop()
        if x is not None:
            slots.append((x, k))
    assert not md.sticky["VERDICT_OVF"]
    verdicts = []
    for (hdr, k), (raw, _) in zip(slots[0::2], slots[1::2]):
        assert hdr >> 8 & 1
        verdicts.append({"b": (hdr >> 4) & 0xF, "m": raw - 0x10000 if raw & 0x8000 else raw,
                         "v": ["INDET", "PASS", "VIOL"][hdr >> 14], "out": k,
                         "poisoned": hdr >> 10 & 1, "flagged": bool(hdr & 0x3808)})
    return a, md, len(words), verdicts


def check(a, expected, verdicts):
    table = {b: dict(events=0, judged=0, P=0, V=0, I=0, flagged=0, poisoned=0) for b in RULES}
    bounds = {}
    for b in RULES:
        n_lo, width, is_max = a.bounds[b]
        bounds[b] = (n_lo - ((1 << 20) if n_lo & 0x80000 else 0), width, is_max)
    for b, _, _ in expected:
        table[b]["events"] += 1
    i = 0
    for vd in verdicts:
        b, m, v = vd["b"], vd["m"], vd["v"]
        if b == STUCK:
            continue  # judged at a timeout, not at an edge pair: check_stuck()
        assert b in RULES, f"a verdict on bound {b}, which is no rule"
        row = table[b]
        if vd["poisoned"] or (vd["flagged"] and v == "INDET"):
            assert v == "INDET"
            row["poisoned" if vd["poisoned"] else "flagged"] += 1
            continue
        while i < len(expected) and not (expected[i][0] == b and m_matches(expected[i][1], m)
                                         and 0 < vd["out"] - expected[i][2] <= LATENCY):
            i += 1
        assert i < len(expected), (f"verdict {v} (rule {RULES[b]}, m = {m}, out at cycle {vd['out']}) "
                                   "matches nothing the oracle found: a verdict about the wrong pair of edges")
        true = expected[i][1]
        i += 1
        want = want_verdict(m, bounds[b], true)
        assert v == want, f"rule {RULES[b]}, interval {true} cycles: chip says {v}, the rule gives {want}"
        row["judged"] += 1
        row[{"PASS": "P", "VIOL": "V", "INDET": "I"}[v]] += 1
    return table


def report(title, words, md, table):
    print(f"\n{title}: {words} words, depth {md.depth}, LOST {md.lost}")
    for b, r in table.items():
        print(f"  {RULES[b]:28} events {r['events']:5} judged {r['judged']:5} PASS {r['P']:5} VIOL {r['V']:5} "
              f"INDET {r['I']:4} flagged {r['flagged']:3} poisoned {r['poisoned']:3}")


def low_runs(lv):
    """-> [(fall cycle, rise cycle or None)] of every low run of the waveform."""
    out, start = [], None
    for c in range(1, len(lv)):
        if lv[c] != lv[c - 1]:
            if lv[c] == 0:
                start = c
            elif start is not None:
                out.append((start, c))
                start = None
    if start is not None:
        out.append((start, None))
    return out


def check_stuck(lv, verdicts, early=True):
    """v1 (T), rule 3 ("a low run lasts at most BREAK_MAX"), judged one-sided at a timeout from the
    run's fall to NOW: never PASS; a VIOLATION must lie inside a low run whose TRUE length (to its
    rise, or to the end of the wave) exceeds BREAK_MAX, with m (NOW - fall) = the verdict's distance
    from that fall; and every low run longer than BREAK_MAX + 100 cycles gets one, reported while the
    line is still low (no end edge needed) if `early`. -> (VIOLATIONs, CAN'T TELLs)."""
    runs = low_runs(lv)
    end = len(lv) + 200
    nv = ni = 0
    got = set()
    for vd in verdicts:
        if vd["b"] != STUCK:
            continue
        assert vd["v"] != "PASS", "rule 3 is one-sided: never PASS"
        if vd["v"] == "INDET":
            ni += 1
            continue
        assert not vd["poisoned"]
        if vd["m"] == 8192:  # M (2.M): the fall went stale while the line stayed low: "at least 136 us"
            hit = [(f, r) for f, r in runs if f < vd["out"] and (r is None or r > vd["out"] - LATENCY)]
            assert all((vd["out"] - f) >= 8192 for f, r in hit)
        else:
            hit = [(f, r) for f, r in runs if f < vd["out"] and abs((vd["out"] - f) - vd["m"]) <= LATENCY]
        assert len(hit) == 1, f"a stuck-low VIOLATION (m = {vd['m']}, out {vd['out']}) inside no low run: wrong pair"
        f, r = hit[0]
        true = (r if r is not None else end) - f
        assert true > BREAK_MAX, f"stuck-low VIOLATION on a low run of {true} cycles (limit {BREAK_MAX:.0f})"
        assert f not in got, "one report per low run"
        got.add(f)
        nv += 1
    for f, r in runs:
        if ((r if r is not None else len(lv)) - f) > BREAK_MAX + 100:
            assert f in got, f"a low run of {((r or len(lv)) - f)} cycles from cycle {f} was not reported"
            if early and r is not None:
                out = next(vd["out"] for vd in verdicts if vd["b"] == STUCK and vd["v"] == "VIOL"
                           and abs((vd["out"] - f) - vd["m"]) <= LATENCY)
                assert out < r, "reported only after the end edge"
    return nv, ni


def run_mix(seed, n, err, glitches=0, src=None, depth=2):
    lv = uart_wave(random.Random(seed), n, err, glitches)
    a, md, words, verdicts = run_referee(lv, src, depth)
    nv, ni = check_stuck(lv, verdicts)
    assert nv == 0  # every frame's low runs are at most 9 bits (+ glitches)
    return md, words, check(a, oracle(lv), verdicts)


@pytest.mark.parametrize("err", [0.0, -0.01, 0.01])
def test_legal_baud_no_violation_every_run_judged(err, capsys):
    md, words, table = run_mix(40, 60, err)
    with capsys.disabled():
        report(f"uart_referee.s, baud error {err:+.0%} (tolerance 2%)", words, md, table)
    assert words <= asm_v1.PROGRAM_WORDS and md.lost == 0
    for b, r in table.items():
        assert r["V"] == 0, f"{RULES[b]}: a VIOLATION on legal traffic"
        # the first edge after RUN has no earlier edge (flagged); everything else is answered
        assert r["judged"] + r["flagged"] == r["events"] and r["flagged"] <= 1
    assert table[1]["events"] > 50


@pytest.mark.parametrize("err, rule", [(0.05, 1), (-0.05, 0)])
def test_off_baud_is_caught(err, rule, capsys):
    """A transmitter 5% slow fails the one-bit maximum; 5% fast fails the one-bit minimum."""
    md, words, table = run_mix(41, 60, err)
    with capsys.disabled():
        report(f"uart_referee.s, baud error {err:+.0%} (tolerance 2%)", words, md, table)
    assert table[rule]["V"] > 50


def test_glitchy_traffic_and_fuzz_never_a_wrong_pair():
    rng = random.Random(42)
    for k in range(24):
        run_mix(rng.randrange(1 << 30), 6, rng.uniform(-0.3, 0.3), rng.randint(0, 6), depth=(1, 2, 4)[k % 3])


def test_negative_control_without_j_judges_runs_of_two_bits_as_one():
    """Without J's 1.5-bit test, every run is judged against the one-bit maximum: a two-bit run
    is no one-bit run, and check() must say so."""
    src = FW.read_text()
    bad = src.replace("        jnc  wait\n", "        nop\n")
    assert bad != src
    with pytest.raises(AssertionError, match="wrong pair"):
        run_mix(40, 30, 0.0, src=bad)


# ------------------------------------------------------------------ sparse traffic (M)

def uart_sparse_wave(rng, n_groups, err, gaps_ms=(1.0, 10.0), brk_ms=1.0):
    """Groups of 1-4 frames, 1-10 ms of idle line between groups (the idle high run's start goes
    stale), and one break (the line held low for brk_ms: a low run far longer than a frame)."""
    lv = [1]
    for k in range(n_groups):
        g = uart_wave(rng, rng.randint(1, 4), err)
        lv += g[1:]
        if k == n_groups // 2:
            lv += [0] * round(brk_ms * 1e-3 * CLOCK) + [1] * 2000
        lv += [1] * round(rng.uniform(*gaps_ms) * 1e-3 * CLOCK)
    return lv + [1] * 400


@pytest.mark.parametrize("depth", [1, 2, 4])
def test_sparse_uart_traffic_sound_and_every_run_answered(depth, capsys):
    """M: frames in groups 1-10 ms apart and a 1 ms break. Every run is answered (the idle runs and
    the break with the one-sided M answer: at least 8,192 cycles, so "at least one bit" PASS, and
    J says "not at most 1.5 bits"); before M the idle and break runs were not."""
    lv = uart_sparse_wave(random.Random(77), 5, 0.0)
    a, md, words, verdicts = run_referee(lv, depth=depth)
    table = check(a, oracle(lv), verdicts)
    nv, ni = check_stuck(lv, verdicts)
    with capsys.disabled():
        report(f"uart_referee.s, depth {depth}: sparse (groups 1-10 ms apart, a 1 ms break)", words, md, table)
        print(f"  stuck low (rule 3, tnow): VIOLATION {nv}, CAN'T TELL {ni}")
    assert md.lost == 0
    assert nv == 1  # v1 (T): the 1 ms break is longer than BREAK_MAX: reported while the line is low
    for b, r in table.items():
        assert r["V"] == 0
        assert r["judged"] + r["flagged"] == r["events"] and r["flagged"] <= 1
    assert sum(1 for vd in verdicts if abs(vd["m"]) == 8192) >= 5  # the M answers


# ------------------------------------------------------------------ v1 (T): a stuck line, judged at a timeout

def stuck_wave(rng, lows_bits, err=0.0):
    """Frames, then for each entry of lows_bits a low run of that many bits (a break, or a line held
    low: None = held low to the end of the wave), with frames between."""
    lv = uart_wave(rng, 3, err)
    for nb in lows_bits:
        if nb is None:
            return lv + [0] * round(1.5e-3 * CLOCK)
        lv += [0] * round(nb * BIT) + [1] * round(2 * BIT)
        lv += uart_wave(rng, 2, err)[1:]
    return lv


@pytest.mark.parametrize("depth", [1, 2, 4])
def test_tnow_stuck_low_is_reported_without_waiting_for_the_end_edge(depth, capsys):
    """v1 (T), Part B gate program 2: a line held low longer than BREAK_MAX (20 bits, 174 us at
    115200) is reported as rule 3 VIOLATION about 174 us after its fall, while it is still low (a 1 ms
    break, a 250 us break, and a line stuck low to the end); legal breaks of 10, 13 and 19 bits get no
    verdict on rule 3; the frames around them are judged as before."""
    lv = stuck_wave(random.Random(5 + depth), [10, 13, 19, 1e-3 * CLOCK / BIT, 250e-6 * CLOCK / BIT, None])
    a, md, words, verdicts = run_referee(lv, depth=depth)
    nv, ni = check_stuck(lv, verdicts)
    table = check(a, oracle(lv), verdicts)
    with capsys.disabled():
        print(f"\nuart_referee.s stuck-low (tnow), depth {depth}: {words} words; rule 3 VIOLATION {nv}, CAN'T TELL {ni}")
    assert nv == 3 and ni == 0
    for b, r in table.items():
        assert r["V"] == 0


def test_tnow_negative_control_without_the_level_test_and_the_liveness_check():
    """The program checks that RX is still low (`tstp 12`) before `tnow`; the hardware checks again that
    the fall is still RX's latest edge at JUDGE issue. Without the program's test a timeout after the
    line rose judges an ended (legal) run: the hardware check makes that CAN'T TELL (sound); with the
    hardware check off as well (Model.NOW_LIVE = False) it is a VIOLATION on a legal break, and
    check_stuck() must say so."""
    src = FW.read_text()
    bad = src.replace("        jc   hold ", "        nop      ")
    assert bad != src
    lv = stuck_wave(random.Random(9), [19])
    a, md, words, verdicts = run_referee(lv, src=bad)
    nv, ni = check_stuck(lv, verdicts)
    assert nv == 0 and ni >= 1  # sound: the hardware refuses NOW once the run has ended
    old, Model.NOW_LIVE = Model.NOW_LIVE, False
    try:
        a, md, words, verdicts = run_referee(lv, src=bad)
        with pytest.raises(AssertionError, match="stuck-low VIOLATION on a low run"):
            check_stuck(lv, verdicts)
    finally:
        Model.NOW_LIVE = old
