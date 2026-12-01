# SPDX-License-Identifier: Apache-2.0
"""Slow edges: the waveform the pads see differs from the spec-level waveform (items D and W, the
owner's decisions of 17 and 18 Nov).

Model. The traffic generator of test_ref_i2c gives, per line, the cycle at which each transition
STARTS, i.e. crosses the spec level it crosses first (rise 30%, fall 70%). Each transition then takes
T (its true 30%-70% time, at most the declared one) to cross the other level. I2C measures every
interval between "inner" crossings (an interval's first edge at the level it crosses last, its
second edge at the level it crosses first), so the oracle's spec interval of a rule is
  (end edge start + (T_end if its level is "last" else 0)) - (start edge start + (T_start if ... )).
Classification (data, START, STOP, and the receiver rule's negative hold) follows the start
crossings, as the test_ref_i2c oracle does.
The pads see each edge where it crosses the pad's threshold: per line and direction a level anywhere
in the declared [vil, vih] (0.242-0.606 of the supply, JEDEC LVCMOS33 on 3.3 V: a Schmitt input with
its two thresholds anywhere in that range), on an edge whose shape is exponential (an RC rise, as
declared) or, for a line declared by a scope value, linear or exponential. The pad offset (pad time
- first spec crossing) is found by stepping the waveform (test_v1_core._crossing), not from the
assembler's formulas; it is negative when the threshold is below the spec level the edge crosses
first. Plus a path delay per line in [0, skew]; the model samples that on whole cycles.

check_spec(): every PASS / VIOLATION (or unflagged, unpoisoned CAN'T TELL) must match an oracle
event of the same rule whose PAD interval (the two edges' pad cycles) equals m and which ended
shortly before; a PASS / VIOLATION must then be right about the SPEC interval. The strict checker
(test_ref_i2c_strict.py) maps every verdict's X and Y back to the wave's own edges instead.
"""

import math
import random
import re
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import asm_v1  # noqa: E402
from model_v1 import verdict_rule, QUARTER  # noqa: E402
from test_ref_i2c import (FWDIR, PK, RULES, VARIANTS, LATENCY, NS, i2c_wave, oracle,  # noqa: E402
                          run_referee, unjudgeable_report, rule_matches, m_matches, CANT_TELL_ONLY, RX_FALL, RX_RISE)
from test_v1_core import _crossing  # noqa: E402

SDA, SCL = 0, 1
VIL, VIH = 0.242, 0.606   # the declared pad threshold range (.bus of i2c_fm_referee.s)
SKEW = 5e-9 * 60e6        # the declared skew, cycles
# per rule: (start line, start dir, start level), (end line, end dir, end level); dir None = any
ENDS = {0: ((SDA, None, "last"), (SCL, 1, "first")),   # tSU;DAT
        1: ((SCL, 0, "last"), (SDA, None, "first")),   # tHD;DAT
        3: ((SCL, 0, "last"), (SCL, 1, "first")),      # tLOW
        4: ((SCL, 1, "last"), (SCL, 0, "first")),      # tHIGH
        5: ((SDA, 0, "last"), (SCL, 0, "first")),      # tHD;STA
        6: ((SCL, 1, "last"), (SDA, 0, "first")),      # tSU;STA
        7: ((SCL, 1, "last"), (SDA, 1, "first")),      # tSU;STO
        8: ((SDA, 1, "last"), (SDA, 0, "first")),      # tBUF
        10: ((SCL, 0, "first"), (SDA, 0, "first")),    # tHD;STA|tHD;DAT (an SDA fall in the 300 ns window:
        11: ((SCL, 0, "first"), (SDA, 1, "first"))}    #   from SCL's first crossing, the window's own reference)     # STOP|tHD;DAT (an SDA rise in the window: CAN'T TELL only)


def pad_offset(level, rise, shape, T):
    """Pad crossing of `level` minus the edge's first spec crossing (rise 30%, fall 70%), in the
    units of T, found on the stepped waveform (independent of asm_v1.edge_offsets)."""
    first = 0.3 if rise else 0.7
    return _crossing(level, rise, shape, T) - _crossing(first, rise, shape, T)


class SlowBus:
    """Per line and direction: true transition time T (cycles) and the pad offset from the first
    spec crossing (cycles; legacy form: a fraction U of T, i.e. a threshold between the two spec
    levels on a linear edge); per line a path delay (cycles). pad(line, c) -> the cycle the pads
    report the edge that starts at c."""

    def __init__(self, T, U, delay, off=None):
        self.T, self.delay = T, delay
        self.off = off if off is not None else {ln: {v: U[ln][v] * T[ln][v] for v in (0, 1)} for ln in (SDA, SCL)}

    def pad_time(self, line, new_level, c):
        return c + self.off[line][new_level] + self.delay[line]

    def pad_waves(self, sda, scl):
        out = []
        for line, w in ((SDA, sda), (SCL, scl)):  # (linear time: the sparse waves are millions of cycles)
            n, p, prev, lvl = len(w) + 64, [], 0, w[0]
            for c, k in sorted(self.edge_cycles(w, line).items(), key=lambda x: x[1]):
                p.extend([lvl] * (k - prev))
                prev, lvl = k, w[c]
            p.extend([lvl] * (n - prev))
            out.append(p)
        return out

    def edge_cycles(self, w, line):
        """{start cycle: pad cycle} for every edge of one line (the first whole cycle at or after the
        pad crossing; an edge of one line never overtakes the line's previous edge)."""
        res, last = {}, 0
        for c in range(1, len(w)):
            if w[c] != w[c - 1]:
                k = max(last + 1, math.ceil(self.pad_time(line, w[c], c)))
                res[c], last = k, k
        return res


def spec_events(sda, scl, bus):
    """Oracle on the start-crossing waveform (test_ref_i2c.oracle, whose interval is end - start in
    start crossings) -> [(rule, pad interval or None, spec interval or None, end pad cycle, due)],
    in the order a referee whose events are the PAD edges reports them: every event at its own
    pad cycle, except a tHD;DAT (start = SCL's fall F). That one is reported at F, before F's own
    rule, if the pads see its SDA edge before F (the receiver rule's case: a negative pad interval,
    whatever the true hold), else at the next SCL rise the pads see after its SDA edge. (With slow
    edges the pads can put a data change on either side of F, so the oracle's order, by start
    crossings, is not the order of the reports.)"""
    waves = {SDA: sda, SCL: scl}
    pads = {SDA: bus.edge_cycles(sda, SDA), SCL: bus.edge_cycles(scl, SCL)}
    scl_rise_pads = sorted(p for c, p in pads[SCL].items() if scl[c])
    out = []
    for k, (b, m, end) in enumerate(oracle(sda, scl)):
        (sl, _, slev), (el, _, elev) = ENDS[b]
        e_new = waves[el][end]
        e_spec = end + (bus.T[el][e_new] if elev == "last" else 0)
        e_pad = pads[el][end]
        due, key = e_pad, (e_pad, 1, k)
        if b in (1, RX_FALL, RX_RISE):  # (a window edge, too, may reach the pads after SCL's fall)
            due = next((p for p in scl_rise_pads if p > e_pad), e_pad)
            key = (due, 0, k)
            if m is not None and e_pad < pads[SCL][end - m]:
                key = (pads[SCL][end - m], 0, k)
        if m is None:
            out.append((key, (b, None, None, e_pad, due)))
            continue
        start = end - m
        s_new = waves[sl][start]
        s_spec = start + (bus.T[sl][s_new] if slev == "last" else 0)
        out.append((key, (b, e_pad - pads[sl][start], e_spec - s_spec, e_pad, due)))
    return [e for _, e in sorted(out, key=lambda x: x[0])]


def check_spec(a, events, verdicts, rules, latency):
    """-> {"wrong": [...], "table": per-rule counts}. Collects instead of raising, so a negative
    control can count the wrong verdicts."""
    bounds = {}
    for b in RULES:
        n_lo, width, is_max = a.bounds[b]
        bounds[b] = (n_lo - ((1 << 20) if n_lo & 0x80000 else 0), width, is_max)
    table = {b: dict(events=0, judged=0, P=0, V=0, I=0, flagged=0, poisoned=0) for b in RULES}
    for e in events:
        table[e[0]]["events"] += 1
    wrong, i = [], 0
    for vd in verdicts:
        b, m, v = vd["b"], vd["m"], vd["v"]
        if b not in RULES:
            wrong.append(f"a verdict on bound {b}, which is no rule")
            continue
        row = table[b]
        if vd["poisoned"] or (vd["flagged"] and v == "INDET"):
            if v != "INDET":
                wrong.append(f"poisoned {v}")
            row["poisoned" if vd["poisoned"] else "flagged"] += 1
            continue
        j = i
        while j < len(events) and not (rule_matches(events[j][0], b, v) and m_matches(events[j][1], m)
                                       and 0 < vd["out"] - events[j][3] and vd["out"] - events[j][4] <= latency):
            j += 1
        if j == len(events):
            wrong.append(f"verdict {v} (rule {RULES[b]}, m = {m}, out at {vd['out']}): wrong pair of edges")
            continue
        i = j + 1
        spec = events[j][2]
        n_lo, width, is_max = bounds[b]
        if v != "INDET" and events[j][0] in CANT_TELL_ONLY:
            wrong.append(f"{v} on {RULES[events[j][0]]}: CAN'T TELL only")
        elif v != "INDET":
            if spec is None or m >= QUARTER:
                wrong.append(f"rule {RULES[b]}: {v} with no earlier edge")
            else:
                N = ASM_N[b]  # the bound the spec means (n_lo and n_lo + width only bracket it)
                meets = spec >= N if not is_max else spec <= N
                if meets != (v == "PASS"):
                    wrong.append(f"rule {RULES[b]}: chip says {v}, spec interval {spec:.2f} cycles, bound {N:.2f}")
        row["judged"] += 1
        row[{"PASS": "P", "VIOL": "V", "INDET": "I"}[v]] += 1
    return {"wrong": wrong, "table": table}


ASM_N = {}  # bound -> N in cycles (from the .bound lines; filled by run())


def bound_times(src):
    a = asm_v1.Assembler(60e6)
    a.assemble(src)
    out = {}
    for ln in src.splitlines():
        mm = re.match(r"\s*\.bound\s+(\d+)\s*,\s*(min|max)\s*,\s*([^,;]+)", ln)
        if mm:
            out[int(mm.group(1))] = float(a.cycles(mm.group(3)))
    return out


def run(src, sda, scl, bus, depth=2, verdicts_out=None):
    ASM_N.clear()
    ASM_N.update(bound_times(src))
    psda, pscl = bus.pad_waves(sda, scl)
    a, md, words, verdicts = run_referee(psda, pscl, PK, depth, src=src)
    if verdicts_out is not None:
        verdicts_out.extend(verdicts)
    res = check_spec(a, spec_events(sda, scl, bus), verdicts, VARIANTS[PK], LATENCY * (2 * depth - 1) + 20)
    return md, words, res


def random_bus(rng, tr, tf, rise_shapes=("exp",), fall_shapes=("lin", "exp")):
    """True transition times up to the declared ones (60-100%, sometimes much faster), per line and
    direction a pad threshold anywhere in the declared [vil, vih] (often at an end of it) and an edge
    shape (the declared rises are RC: exponential; the falls are scope values: linear or exponential),
    delays in [0, skew]."""
    T, off = {}, {}
    for ln in (SDA, SCL):
        T[ln] = {1: tr[ln] * rng.choice([rng.uniform(0.6, 1.0), 1.0, rng.random()]),
                 0: tf[ln] * rng.choice([rng.uniform(0.6, 1.0), 1.0, rng.random()])}
        off[ln] = {}
        for new, shapes in ((1, rise_shapes), (0, fall_shapes)):
            level = rng.choice([VIL, VIH, rng.uniform(VIL, VIH)])
            off[ln][new] = pad_offset(level, new == 1, rng.choice(shapes), T[ln][new])
    return SlowBus(T, None, {ln: rng.uniform(0, SKEW) for ln in (SDA, SCL)}, off=off)


def report(title, words, md, res):
    print(f"\n{title}: {words} words, LOST {md.lost}, {len(res['wrong'])} wrong verdicts")
    for b, r in res["table"].items():
        print(f"  {RULES[b]:8} events {r['events']:5} judged {r['judged']:5} PASS {r['P']:5} VIOL {r['V']:5} "
              f"INDET {r['I']:5} flagged {r['flagged']:4} poisoned {r['poisoned']:4}")


PK_SRC = (FWDIR / PK).read_text()
TR, TF = 0.8473 * 2200 * 100e-12 * 60e6, 20e-9 * 60e6       # the declared bus of i2c_fm_referee.s, cycles


def no_guard(src):
    """The same program with every derived guard removed (g = 0): each .bound keeps idx, kind, time."""
    out = []
    for ln in src.splitlines():
        if ln.lstrip().startswith(".bound"):
            code, _, comment = ln.partition(";")
            ln = ", ".join(code.split(",")[:3]) + ("   ;" + comment if comment else "")
        out.append(ln)
    return "\n".join(out) + "\n"


def test_no_guard_source_has_no_guard(capsys):
    a = asm_v1.Assembler(60e6)
    a.assemble(no_guard(PK_SRC))
    assert not a.guards and all(w <= 1 for _, w, _ in a.bounds[:9])
    b = asm_v1.Assembler(60e6)
    b.assemble(PK_SRC)
    assert set(b.guards) == {0, 1, 3, 4, 5, 6, 7, 8, 10, 12, 13, 14}
    with capsys.disabled():
        print("\n" + unjudgeable_report(b, "declared slow bus"))


SLOW_MIXES = [(61, 0.0), (62, 0.3), (63, 0.5), (64, 0.7)]   # (seed, spread)


def slow_mix(src, seed, spread, tf=TF, hd=(0, 800), floor=14, depth=2):
    rng = random.Random(seed)
    sda, scl = i2c_wave(rng, 30, spread=spread, hd_dat_ns=hd, floor=floor)
    return run(src, sda, scl, random_bus(rng, {SDA: TR, SCL: TR}, {SDA: TF, SCL: tf}), depth)


def test_slow_rc_edges_declared_guard_sound_and_guard_zero_wrong(capsys):
    """RC rises of 186 ns (2.2 kohm, 100 pF) on both lines: the pads see each rise anywhere in the
    declared threshold range, so every interval reads up to 13-23 cycles longer than I2C's. With the
    guard derived from the .bus declaration no verdict is wrong; with g = 0 (same program) there are."""
    wrong = {"declared": 0, "g = 0": 0}
    for seed, spread in SLOW_MIXES:
        for name, src in (("declared", PK_SRC), ("g = 0", no_guard(PK_SRC))):
            md, words, res = slow_mix(src, seed, spread)
            wrong[name] += len(res["wrong"])
            with capsys.disabled():
                report(f"slow RC edges, spread {spread}, guard {name}", words, md, res)
                for w in res["wrong"][:3]:
                    print("    " + w)
    assert wrong["declared"] == 0
    assert wrong["g = 0"] > 20


# ------------------------------------------------------------------ slow SCL fall: the windows

SLOW_FALL_SRC = PK_SRC.replace(".line SCL, 1, rise rc 2200 100e-12, fall scope 20ns",
                               ".line SCL, 1, rise rc 2200 100e-12, fall scope 250ns")
TF_SLOW = 250e-9 * 60e6   # 15 cycles


def without_window(src):
    """The program with the slow-edge windows removed: flag W is never tested (the SDA event's
    `jw next` and the SCL rise's `jw r_w`)."""
    out = src.replace("        jw   next            ; close to an SCL edge", "        nop                  ; close to an SCL edge")
    out = out.replace("        jw   r_w ", "        nop      ")
    assert out.count("nop") == src.count("nop") + 2 and "jw " not in out.split(".bound 14")[1]
    return out


def without_rise_window(src):
    """Only the SCL rise's W test removed (tSU;DAT / tHD;DAT judged with an SDA edge close to it)."""
    out = src.replace("        jw   r_w ", "        nop      ")
    assert out.count("nop") == src.count("nop") + 1
    return out


def test_slow_fall_declared_and_used():
    """The windows the assembler derives for the 250 ns SCL fall, against an independent computation
    on the stepped waveforms: a pad pair "a then b" can truly be "b then a" only if the pad gap is
    below p_b,hi - p_a,lo + skew (p: pad offset from the first spec crossing over the threshold range
    and the edge shapes, with 0 included: a real edge may be faster than declared); window =
    ceil(that) + 1. RX_W = ceil(300 ns + p_SCLfall,hi - p_lo + skew) + 1."""
    assert SLOW_FALL_SRC != PK_SRC
    a = asm_v1.Assembler(60e6)
    a.assemble(SLOW_FALL_SRC)
    T = {(SDA, 1): TR, (SCL, 1): TR, (SDA, 0): TF, (SCL, 0): TF_SLOW}
    shapes = {1: ("exp",), 0: ("lin", "exp")}
    offs = {}
    for (ln, new), t in T.items():
        vals = [pad_offset(v, new == 1, s, t) for v in (VIL, VIH) for s in shapes[new]] + [0.0]
        offs[(ln, new)] = (min(vals), max(vals))
    lo_min = min(lo for lo, _ in offs.values())
    want = {f"{nm}_{d}_W": math.ceil(offs[(ln, new)][1] - lo_min + SKEW) + 1
            for nm, ln in (("SDA", SDA), ("SCL", SCL)) for d, new in (("RISE", 1), ("FALL", 0))}
    for k, v in want.items():
        assert a.names[k] == v, (k, a.names[k], v)
    assert a.names["BUS_W"] == max(want.values())
    assert a.names["RX_W"] == math.ceil(18 + offs[(SCL, 0)][1] - lo_min + SKEW) + 1
    assert a.names["RX_WAIT"] == max(a.names["RX_W"], a.names["BUS_W"])
    assert a.names["SCL_FALL_W"] > 17   # wider than the old 30%-70% rule gave (17): the threshold range


def test_rx_refuses_a_bus_too_slow_for_the_receiver_rule():
    """Condition 2 of option A: the assembler refuses a bus on which an SDA edge the pads see after
    SCL's fall could have started 300 ns or more before it (then it would be a START / STOP by the
    rule, and the referee would read it as data)."""
    slow_sda = PK_SRC.replace(".line SDA, 0, rise rc 2200 100e-12, fall scope 20ns",
                              ".line SDA, 0, rise rc 6800 100e-12, fall scope 20ns")
    with pytest.raises(asm_v1.AsmError, match="too slow"):
        asm_v1.Assembler(60e6).assemble(slow_sda)


def test_slow_scl_fall_data_change_never_read_as_start_or_stop(capsys):
    """Owner's item 5. Data changes with a 0-100 ns hold after SCL starts to fall (legal: receivers
    bridge SCL's falling edge), SCL's fall seen by the pads up to 250 ns later. Without the windows the
    referee reads some data changes as START or STOP (wrong pairs, shown); with them it never does:
    the SDA event is skipped, and SCL's fall reads the data change by the receiver rule (a tHD;DAT
    answer with a negative pad interval: CAN'T TELL, never PASS: the true hold is >= 0)."""
    wrong = {"window": 0, "no window": 0}
    neg = 0
    for seed in (71, 72, 73, 74):
        for name, src in (("window", SLOW_FALL_SRC), ("no window", without_window(SLOW_FALL_SRC))):
            vds = []
            rng = random.Random(seed)
            sda, scl = i2c_wave(rng, 30, spread=0.3, hd_dat_ns=(0, 100), floor=18)
            md, words, res = run(src, sda, scl, random_bus(rng, {SDA: TR, SCL: TR}, {SDA: TF, SCL: TF_SLOW}),
                                 verdicts_out=vds)
            wrong[name] += len(res["wrong"])
            if name == "window":
                neg += sum(1 for vd in vds if vd["b"] in (1, RX_FALL) and vd["m"] < 0 and not vd["flagged"] and not vd["poisoned"])
            with capsys.disabled():
                report(f"slow SCL fall (250 ns), data hold 0-100 ns, seed {seed}, {name}", words, md, res)
                for w in res["wrong"][:3]:
                    print("    " + w)
    with capsys.disabled():
        print(f"\n  data changes the pads saw before SCL's fall, answered at the fall by the receiver rule: {neg}")
    assert wrong["window"] == 0
    assert wrong["no window"] > 0
    assert neg > 0, "the receiver rule must have had something to do"


def test_window_coverage_cost_on_the_traffic_mixes(capsys):
    """What declaring slow edges costs on test_ref_i2c's mixes (whole-cycle edges), depth 2, without
    F: the same program assembled for the declared slow bus (186 ns RC rises: windows of up to 10
    cycles, RX_W 22) and for a fast bus (10 ns edges: windows of 2, RX_W 20). Both are sound on this
    traffic (check() raises on any wrong pair); removing the windows altogether is not (the SDA
    event's W also carries the receiver rule: an SDA edge that SCL's fall follows within RX_W is not
    a START / STOP)."""
    import test_ref_i2c as T
    import test_ref_i2c_gate as G
    from model_v1 import Model
    old_taint, Model.TAINT = Model.TAINT, False   # the windows' own cost (F's: test_ref_i2c's F test)
    try:
        rows, tot = _window_cost(T, (("slow", PK_SRC), ("fast", G.fast_bus(PK_SRC))))
    finally:
        Model.TAINT = old_taint
    names = {}
    for lab, src in (("slow", PK_SRC), ("fast", G.fast_bus(PK_SRC))):
        a = asm_v1.Assembler(60e6)
        a.assemble(src)
        names[lab] = ", ".join(f"{k} {int(a.names[k])}" for k in ("SDA_RISE_W", "SDA_FALL_W", "SCL_RISE_W", "RX_W"))
    with capsys.disabled():
        print(f"\nslow-edge windows, depth 2, without F: events not judged; gate (violating >= 5 cycles not judged)\n"
              f"  declared slow bus: {names['slow']}\n  fast bus: {names['fast']}")
        for name, row in rows + [("all mixes", [tuple(tot["slow"]), tuple(tot["fast"])])]:
            (u1, e1, g1, G1), (u2, e2, g2, G2) = row
            print(f"  {name:62} slow: {u1:4} of {e1:5}, gate {g1} of {G1}   fast: {u2:4} of {e2:5}, gate {g2} of {G2}")
    w, wo = tot["slow"], tot["fast"]
    assert w[2] >= wo[2], "the slow bus's wider windows cannot judge more"
    assert w[2] <= 0.10 * w[3], "the windows' cost on the mixes stays under 10% (measured: see the print)"
    with pytest.raises(AssertionError, match="wrong pair"):
        _window_cost(T, (("no window", without_window(G.fast_bus(PK_SRC))),))


def _window_cost(T, variants):
    rows, tot = [], {}
    for name, seed, n, spread, hd, floor in T.MIXES:
        sda, scl = T.i2c_wave(random.Random(seed), n, spread=spread, hd_dat_ns=hd, floor=floor)
        exp = T.oracle(sda, scl)
        row = []
        for lab, src in variants:
            a, md, words, verdicts = T.run_referee(sda, scl, PK, 2, src=src)
            res = T.check(a, exp, verdicts, VARIANTS[PK], latency=LATENCY * 3, due=T.judge_due(scl, exp))
            un, ev = res.unjudged()
            row.append((un, ev, res.gate[1], res.gate[0]))
            t = tot.setdefault(lab, [0, 0, 0, 0])
            tot[lab] = [t[0] + un, t[1] + ev, t[2] + res.gate[1], t[3] + res.gate[0]]
        rows.append((name, row))
    return rows, tot


# ------------------------------------------------------------------ slow SDA rise: negative setup time

def _negative_setup_wave():
    """A data rise that starts 4 cycles before SCL starts to rise (a gross tSU;DAT violation: data
    still changing at the clock edge). With an 11-cycle SDA rise the pads see it 7 cycles AFTER the
    SCL rise: an SDA edge while SCL is high, i.e. a STOP to the chip."""
    import test_ref_i2c as T
    w = T._Wave()
    w.hold(200)
    w.set(sda=0); w.hold(50)
    for b in (1, 0, 1, 0):
        w.bit(b, low=100, high=50, hd=20)
    w.set(scl=0); w.hold(96); w.set(sda=1); w.hold(4); w.set(scl=1); w.hold(50)
    for b in (0, 1):
        w.bit(b, low=100, high=50, hd=20)
    w.stop(); w.hold(300)
    bus = SlowBus({SDA: {1: 11.0, 0: 1.2}, SCL: {1: 11.0, 0: 1.2}}, {SDA: {1: 1.0, 0: 0.5}, SCL: {1: 0.0, 0: 0.5}},
                  {SDA: 0.0, SCL: 0.0})
    return w.sda, w.scl, bus


def test_slow_sda_rise_with_negative_setup_never_read_as_stop():
    """Found while building the slow-edge model (17 Nov): the mirror image of the slow SCL fall.
    Flag W at the SCL rise (an SDA edge within SDA_RISE_W after it) skips tSU;DAT and tHD;DAT, and
    at the SDA event (SCL's rise within the SDA edge's own window before it) skips the STOP."""
    sda, scl, bus = _negative_setup_wave()
    _, _, res = run(PK_SRC, sda, scl, bus)
    assert res["wrong"] == []
    _, _, res = run(without_rise_window(PK_SRC), sda, scl, bus)
    assert any("wrong pair" in w for w in res["wrong"]), res["wrong"]


def test_slow_edges_fuzz(capsys):
    """Soundness only, slow-edge model: random traffic (spread 0-0.98, floor 6-18, data hold
    0-800 ns), random true transition times, thresholds anywhere in the declared range, edge shapes
    and delays; half with the 250 ns SCL fall declared; depths 1, 2, 4. No verdict may be wrong about
    the spec-level waveform."""
    rng = random.Random(1118)
    n_wrong = claims = 0
    for k in range(60):
        slow = k % 2
        src, tf = (SLOW_FALL_SRC, TF_SLOW) if slow else (PK_SRC, TF)
        floor = rng.randint(6, 18) if not slow else rng.randint(17, 20)
        seed = rng.randrange(1 << 30)
        sub = random.Random(seed)
        sda, scl = i2c_wave(sub, 8, spread=rng.uniform(0, 0.98),
                            hd_dat_ns=rng.choice([(0, 0), (0, 100), (0, 800), (300, 800)]), floor=floor)
        md, words, res = run(src, sda, scl, random_bus(sub, {SDA: TR, SCL: TR}, {SDA: TF, SCL: tf}), (1, 2, 4)[k % 3])
        n_wrong += len(res["wrong"])
        claims += sum(r["judged"] for r in res["table"].values())
        with capsys.disabled():
            for w in res["wrong"][:3]:
                print(f"\n  seed {seed} slow {slow} floor {floor}: {w}")
    assert n_wrong == 0
    assert claims > 1000


# ------------------------------------------------------------------ the second review's holes (18 Nov), as regression tests
# The reviewer's directed cases (H1-H5), rebuilt here. Each must give no wrong verdict at depths 1, 2
# and 4, under check_spec and under the strict checker (every verdict mapped back to its two edges).

def _h1(tsu):
    """H1: a repeated START whose SDA fall starts `tsu` cycles after SCL starts rising; SCL's pads see
    the slow rise late, so the START reaches the pads before the rise (read as data before)."""
    import test_ref_i2c as T
    w = T._Wave(); w.hold(200)
    w.set(sda=0); w.hold(50)
    for b in (1, 0, 1, 0):
        w.bit(b, low=100, high=50, hd=20)
    w.set(scl=0); w.hold(20); w.set(sda=1); w.hold(80); w.set(scl=1); w.hold(tsu); w.set(sda=0); w.hold(50)
    for b in (0, 1, 1):
        w.bit(b, low=100, high=50, hd=20)
    w.stop(); w.hold(300)
    w.set(sda=0); w.hold(50)
    for b in (1, 0):
        w.bit(b, low=100, high=50, hd=20)
    w.set(scl=0); w.hold(20); w.set(sda=1); w.hold(80); w.set(scl=1); w.hold(50); w.set(sda=0); w.hold(50)
    for b in (1, 0):
        w.bit(b, low=100, high=50, hd=20)
    w.stop(); w.hold(300)
    bus = SlowBus({SDA: {1: 11.0, 0: 1.2}, SCL: {1: 11.0, 0: 1.2}}, {SDA: {1: 0.5, 0: 0.0}, SCL: {1: 1.0, 0: 0.5}},
                  {SDA: 0.0, SCL: 0.0})
    return PK_SRC, w.sda, w.scl, bus


def _h2(gap):
    """H2: on the 250 ns SCL fall bus, an SDA pulse (fall, then rise `gap` cycles later) just after SCL
    starts to fall: both edges reach the pads before SCL's fall (two SDA events in one window)."""
    import test_ref_i2c as T
    w = T._Wave(); w.hold(200)
    w.set(sda=0); w.hold(50)
    for b in (1, 0, 1):
        w.bit(b, low=100, high=80, hd=20)
    w.set(scl=0); w.hold(1); w.set(sda=0); w.hold(gap); w.set(sda=1); w.hold(99 - gap); w.set(scl=1); w.hold(50)
    for b in (0, 1):
        w.bit(b, low=100, high=50, hd=20)
    w.stop(); w.hold(300)
    w.set(sda=0); w.hold(50)
    for b in (1, 0):
        w.bit(b, low=100, high=50, hd=20)
    w.stop(); w.hold(300)
    bus = SlowBus({SDA: {1: 11.0, 0: 1.2}, SCL: {1: 11.0, 0: 15.0}}, {SDA: {1: 0.0, 0: 0.0}, SCL: {1: 0.5, 0: 1.0}},
                  {SDA: 0.0, SCL: 0.0})
    return SLOW_FALL_SRC, w.sda, w.scl, bus


def _h3(lowglitch, setup):
    """H3: an SCL low glitch (high 2 cycles, low `lowglitch`), then SDA rising `setup` cycles before
    SCL's rise with a slow rise (short-level taint on the timestamps the program classifies by)."""
    import test_ref_i2c as T
    w = T._Wave(); w.hold(200)
    w.set(sda=0); w.hold(50)
    for b in (1, 0, 1, 0):
        w.bit(b, low=100, high=50, hd=20)
    w.set(scl=0); w.hold(80); w.set(scl=1); w.hold(2); w.set(scl=0)
    if lowglitch > setup:
        w.hold(lowglitch - setup)
    w.set(sda=1); w.hold(setup); w.set(scl=1); w.hold(50)
    for b in (0, 1, 1):
        w.bit(b, low=100, high=50, hd=20)
    w.set(scl=0); w.hold(20); w.set(sda=1); w.hold(80); w.set(scl=1); w.hold(50); w.set(sda=0); w.hold(50)
    for b in (1, 0):
        w.bit(b, low=100, high=50, hd=20)
    w.stop(); w.hold(300)
    bus = SlowBus({SDA: {1: 11.0, 0: 1.2}, SCL: {1: 11.0, 0: 1.2}}, {SDA: {1: 1.0, 0: 0.0}, SCL: {1: 0.0, 0: 0.0}},
                  {SDA: 0.0, SCL: 0.0})
    return PK_SRC, w.sda, w.scl, bus


def _h4(early):
    """H4: a data rise that starts `early` cycles before SCL starts to fall (with SCL high): an SDA
    rise in the 300 ns window (our definition, test_ref_i2c.oracle 1b): a STOP or a data change with
    a negative hold, so CAN'T TELL only; its slow rise reaches the pads after SCL's fall."""
    import test_ref_i2c as T
    w = T._Wave(); w.hold(200)
    w.set(sda=0); w.hold(50)
    for b in (1, 0, 1, 0):
        w.bit(b, low=100, high=50, hd=20)
    w.hold(10); w.set(sda=1); w.hold(early); w.set(scl=0); w.hold(80); w.set(scl=1); w.hold(50)
    for b in (0, 1):
        w.bit(b, low=100, high=50, hd=20)
    w.set(scl=0); w.hold(20); w.set(sda=1); w.hold(80); w.set(scl=1); w.hold(80); w.set(sda=0); w.hold(50)
    for b in (1, 0):
        w.bit(b, low=100, high=50, hd=20)
    w.stop(); w.hold(300)
    bus = SlowBus({SDA: {1: 11.0, 0: 1.2}, SCL: {1: 11.0, 0: 1.2}}, {SDA: {1: 1.0, 0: 0.0}, SCL: {1: 0.5, 0: 0.0}},
                  {SDA: 0.0, SCL: 0.0})
    return PK_SRC, w.sda, w.scl, bus


def _h5(early, high):
    """H5: a data rise `early` cycles before SCL's rise (slow: the pads see it after the rise), then a
    short SCL high of `high` cycles and a data fall: the close edge is not a trigger edge."""
    import test_ref_i2c as T
    w = T._Wave(); w.hold(200)
    w.set(sda=0); w.hold(50)
    for b in (1, 0, 1, 0):
        w.bit(b, low=100, high=50, hd=20)
    w.set(scl=0); w.hold(98 - early); w.set(sda=1); w.hold(early); w.set(scl=1); w.hold(high); w.set(scl=0)
    w.hold(20); w.set(sda=0); w.hold(80); w.set(scl=1); w.hold(50)
    for b in (0, 1):
        w.bit(b, low=100, high=50, hd=20)
    w.stop(); w.hold(300)
    bus = SlowBus({SDA: {1: 11.0, 0: 1.2}, SCL: {1: 11.0, 0: 1.2}}, {SDA: {1: 1.0, 0: 0.0}, SCL: {1: 0.0, 0: 0.0}},
                  {SDA: 0.0, SCL: 0.0})
    return PK_SRC, w.sda, w.scl, bus


H_CASES = ([("H1", _h1, (t,)) for t in (2, 3, 4, 5, 6, 8)]
           + [("H2", _h2, (g,)) for g in (6, 7, 8, 10, 12)]
           + [("H3", _h3, c) for c in ((5, 4), (4, 4), (5, 2), (8, 4))]
           + [("H4", _h4, (e,)) for e in (1, 2, 4, 8)]
           + [("H5", _h5, c) for c in ((1, 6), (1, 8), (1, 10), (3, 6), (3, 8), (3, 10))])


@pytest.mark.parametrize("depth", [1, 2, 4])
@pytest.mark.parametrize("name, build, args", H_CASES, ids=[f"{n}{a}" for n, _, a in H_CASES])
def test_second_review_directed_cases_never_wrong(name, build, args, depth):
    import test_ref_i2c_strict as S
    src, sda, scl, bus = build(*args)
    _, _, res = run(src, sda, scl, bus, depth)
    assert res["wrong"] == [], (name, args, res["wrong"][:3])
    probs, _ = S.strict_run(src, sda, scl, bus, depth)
    assert probs == [], (name, args, probs[:3])


@pytest.mark.parametrize("early", [1, 2, 4, 8])
def test_h4_is_a_window_rise_cant_tell_only(early):
    """The H4 data rise is an SDA rise in the 300 ns window (test_ref_i2c.oracle 1b, revised 18 Nov
    evening): a legal STOP or a data change with a negative hold, so CAN'T TELL is the only answer
    (an oracle rule-11 event at SCL's fall), never a plain STOP (no tSU;STO event there); the
    referee gives it no PASS and no VIOLATION."""
    src, sda, scl, bus = _h4(early)
    rise = next(c for c in range(260, len(sda)) if sda[c] and not sda[c - 1] and scl[c])
    exp = oracle(sda, scl)
    assert not any(b == 7 and e == rise for b, _, e in exp), "read as a STOP"
    assert (RX_RISE, -early, rise) in exp, "not a window rise"
    vds = []
    _, _, res = run(src, sda, scl, bus, 2, verdicts_out=vds)
    assert res["wrong"] == []
    ev = next(e for e in spec_events(sda, scl, bus) if e[0] == RX_RISE)
    assert not any(vd["b"] in (1, RX_FALL) and vd["m"] == ev[1] and vd["v"] != "INDET" for vd in vds)


@pytest.mark.parametrize("depth", [1, 2, 4])
def test_slow_edges_sparse_traffic(depth, capsys):
    """M on the slow-edge model: test_ref_i2c's sparse mixes (transactions 1-10 ms apart, a 60-byte
    read of 0x00, a 300 us clock stretch, a violating mix) through random slow buses: no wrong
    verdict about the spec-level waveform."""
    import test_ref_i2c as T
    wrong = 0
    for name, seed, n, spread, hd, floor, extra in T.SPARSE_MIXES:
        rng = random.Random(seed + 1000 * depth)
        sda, scl = T.sparse_i2c_wave(rng, n, spread=spread, hd_dat_ns=hd, floor=max(floor, 14), extra=extra)
        md, words, res = run(PK_SRC, sda, scl, random_bus(rng, {SDA: TR, SCL: TR}, {SDA: TF, SCL: TF}), depth)
        wrong += len(res["wrong"])
        with capsys.disabled():
            report(f"slow edges, depth {depth}: {name}", words, md, res)
            for w in res["wrong"][:3]:
                print("    " + w)
    assert wrong == 0
