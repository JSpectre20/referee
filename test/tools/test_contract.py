# SPDX-License-Identifier: Apache-2.0
"""The contract compiler (tools/contract.py) against an oracle that knows only what a rule means.

The traffic is made of real-valued edges: each has its own 30%-70% time (up to the declared one), its
own shape (linear or RC), its own pad delay (within the declared skew); each line has its own pad
threshold, and the clock its own error and phase. The chip's model sees only the pads, sampled once a
clock. The oracle sees the spec-level crossings and applies the definition in tools/contract.py's
docstring (also docs/contracts.md): it shares no code with the compiler but the contract's parser.

Two questions: is any PASS or VIOLATION wrong or about the wrong pair of edges (on random traffic made
to provoke that), and does every answer come that the certificate promises."""

import math
import random
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "spike")]
import asm_v1  # noqa: E402
import contract as C  # noqa: E402
import model_v1  # noqa: E402
from model_v1 import Model  # noqa: E402

CONTRACTS = sorted((ROOT / "contracts").glob("*.yaml"))
NAMES = [p.stem for p in CONTRACTS]
F = 60e6
SEEDS = 12
FUZZ = 60


def compiled(name, edit=None, words=512):
    return C.Program(C.Contract((ROOT / "contracts" / f"{name}.yaml").read_text()), words=words) if edit is None else \
        C.Program(C.Contract(edit((ROOT / "contracts" / f"{name}.yaml").read_text())), words=words)


# ------------------------------------------------------------------------------ the physical bus

class Bus:
    """Edges on real lines -> the levels the chip samples."""

    def __init__(self, rng, prog, wide=0.0, level=2.1):
        """wide: how far the pad thresholds go beyond what the contract declares (a negative control).
        level: the shortest level at the pads, in clock cycles. Below 2, one sample can be all the chip
        sees of it, and then it trusts nothing on that line until the next RUN (flag `missed`)."""
        c = prog.c
        self.rng, self.lines, self.min_level = rng, c.lines, level / F
        vil, vih = float(c.bus["vil"]) - wide, float(c.bus["vih"]) + wide
        a = prog.asmb
        self.thr = {ln: {d: rng.choice([vil, vih, rng.uniform(vil, vih)]) for d in ("rise", "fall")} for ln in c.lines}
        self.T = {ln: {d: float(a.lines[ln][d]) / F for d in ("rise", "fall")} for ln in c.lines}
        self.kinds = {ln: {d: a.lines[ln]["model"][d] for d in ("rise", "fall")} for ln in c.lines}
        self.skew = float(a.bus["skew"]) / F
        self.period = 1 / (F * (1 + rng.choice([-1, 1, 0]) * float(a.bus["ppm"])))
        self.level = {ln: 1 for ln in c.lines}
        self.edges = []  # dicts: line, dir, first, last, 30, 70 (spec crossings), pad (seconds)
        self.busy = {ln: 0.0 for ln in c.lines}  # when the line's last edge is complete

    def edge(self, t, ln):
        """Toggle `ln`; its first spec crossing is at t, or as soon as the edge before it is complete."""
        rng, d = self.rng, "fall" if self.level[ln] else "rise"
        T, kind = self.T[ln][d] * rng.choice([1.0, 1.0, rng.random()]), rng.choice(self.kinds[ln][d])
        tau = T / math.log(7 / 3)

        def at(v):
            if kind == "lin":
                return T * ((v - 0.3) if d == "rise" else (0.7 - v)) / 0.4
            return -tau * math.log(1 - v) if d == "rise" else -tau * math.log(v)
        first, pad = (0.3 if d == "rise" else 0.7), self.thr[ln][d]
        start = min(at(first), at(pad))
        t = max(t, self.busy[ln] + at(first) - start + 1e-12)

        def when(v):
            return t + at(v) - at(first)
        e = {"line": ln, "dir": d, "first": t, "last": when(1 - first), "30": when(0.3), "70": when(0.7),
             "pad": when(pad) + rng.choice([0, self.skew, rng.uniform(0, self.skew)])}
        self.busy[ln] = max(e["last"], e["pad"] + self.min_level)
        self.level[ln] ^= 1
        self.edges.append(e)
        return e

    def samples(self, tail=400):
        """-> the judge channels' level in every clock cycle, and each edge's time in clock cycles."""
        phase = self.rng.random()
        n = int(max(e["pad"] for e in self.edges) / self.period) + tail
        wave = [[1] * n for _ in self.lines]
        for k, ln in enumerate(self.lines):
            mine = [e for e in self.edges if e["line"] == ln]
            assert all(a["pad"] < b["pad"] for a, b in zip(mine, mine[1:]))
            lv, i = 1, 0
            starts = [(max(0, math.ceil(e["pad"] / self.period - phase)), int(e["dir"] == "rise")) for e in mine]
            for c in range(n):
                while i < len(starts) and starts[i][0] <= c:
                    lv = starts[i][1]
                    i += 1
                wave[k][c] = lv
        for e in self.edges:
            e["cyc"] = e["pad"] / self.period - phase
            e["smp"] = max(0, math.ceil(e["cyc"]))  # the first clock cycle that samples the new level
        return wave


# ------------------------------------------------------------------------------ the oracle

def oracle(prog, bus):
    """Every time a rule applies: {rule, S (seconds, at the spec levels), count (pad cycles), at (the
    event, cycles), need (each condition's own interval), clean inputs for the promise check}."""
    out, last, level = [], {}, {ln: 1 for ln in bus.lines}
    rules = prog.rules
    for e in sorted(bus.edges, key=lambda e: e["first"]):
        before = dict(last)  # the last edges before this one
        level[e["line"]] = int(e["dir"] == "rise")
        for key in ((e["line"], e["dir"]), (e["line"], "any")):
            last[key] = e
        for r in rules:
            if r.at.line != e["line"] or r.at.dir not in ("any", e["dir"]):
                continue
            if any(level[ln] != lv for ln, lv in r.levels):
                continue
            x, y = before.get((r.frm.line, r.frm.dir)), last.get((r.to.line, r.to.dir))
            if x is None or y is None:
                continue
            gaps, pairs, ok = [], [], r.at is r.to or x["first"] <= y["first"]
            for k in r.conds:
                a, b = last.get((k.a.line, k.a.dir)), last.get((k.b.line, k.b.dir))
                if a is None and b is None:
                    ok = False  # (the chip answers CAN'T TELL; a verdict would be about nothing)
                    break
                g = math.inf if a is None else -math.inf if b is None else b[k.b.level] - a[k.a.level]
                lim = float(prog.asmb.cycles(k.time)) / F
                ok &= g >= lim if k.kind == "min" else g <= lim
                gaps.append(g)
                pairs.append((a, b))
            if ok:
                out.append({"r": r, "S": y[r.to.level] - x[r.frm.level], "count": y["cyc"] - x["cyc"], "e": e, "gaps": gaps,
                            "pairs": pairs, "x": x, "y": y})
    return out


def limit(prog, r):
    return float(prog.asmb.cycles(r.time)) / F


# ------------------------------------------------------------------------------ the chip's model

def run(prog, bus, wave, asm=None, depth=2):
    """-> (verdicts [(bound, m, verdict, cycle it came out, (event edges, X's edge, Y's edge))], LOST).
    The edges are read out of the model: which timestamps the JUDGE really used, whatever m is."""
    a = asm_v1.Assembler(F, prog.size)
    words = a.assemble(re.sub(r"judge (\d+)( |$)", r"judge \1, raw\2", asm or prog.asm, flags=re.M))
    img, g = a.image(words), asm_v1.global_image({})
    md = Model(words=prog.size, depth=depth)
    for i, w in enumerate(g):
        md.write_global(i, w)
    for i, w in enumerate(img):
        md.write_engine(i, w)
    md.set_crc(0, asm_v1.crc16(g))
    md.set_crc(1, asm_v1.crc16(img))
    assert md.run()
    for _ in range(prog.size + 120):
        md.step(0xF0, 0)
    assert md.state == "running"
    seen = [[] for _ in wave]  # channel -> [(the cycle the chip reports it in, edge)]
    for k, ln in enumerate(bus.lines):
        at = {e["smp"]: e for e in bus.edges if e["line"] == ln}
        seen[k] = [(n + 2, at[n]) for n in range(1, len(wave[k])) if wave[k][n] != wave[k][n - 1] and n in at]
    slots, judged, snaps = [], [], {}
    unused = 0xF0 & ~sum(1 << (4 + k) for k in range(len(wave)))
    for c in range(len(wave[0])):
        md.step(unused | sum(w[c] << (4 + k) for k, w in enumerate(wave)), 0)
        snaps.update({sn["epoch"]: sn for sn in md.snapq})
        j = md.j_pend
        if j is not None and j["push"] != model_v1.E["push"]["flag"]:
            sn = snaps[md.tag["X"][2]]
            cap = c - ((md.now - 1 - sn["r"]) & 0xFFFF)  # the snapshot's report cycle
            ends = []
            for reg in "XY":
                ch, fall, _ = md.tag[reg][3]
                ends.append(next((e for n, e in reversed(seen[ch]) if n <= cap + 1 and (e["dir"] == "fall") == bool(fall)), None))
            judged.append(([e for ch, _ in sn["trig"] for n, e in seen[ch] if n == cap], *ends))
        v = md.verdict_pop()
        if v is not None:
            slots.append((v, c))
    assert not md.sticky["VERDICT_OVF"] and len(slots) == 2 * len(judged)
    return [((h >> 4) & 0xF, m - 0x10000 if m & 0x8000 else m, ["CANT", "PASS", "VIOL"][h >> 14], c, w)
            for (h, c), (m, _), w in zip(slots[0::2], slots[1::2], judged)], md.lost


# ------------------------------------------------------------------------------ the two questions

def wrong(prog, facts, verdicts):
    """The verdicts that are wrong. With the edges the JUDGE used (run() on the model): the rule must
    apply at that event, to that very pair, and the true interval must say the same. Without them (the
    RTL's verdicts; it runs in lockstep with the model): some true interval of that rule that ended
    shortly before and that m can be about must say the same."""
    by, exact, late = {}, {}, 4 * max(prog.cert["cycles_per_event"].values()) + 130
    for f in facts:
        by.setdefault(prog.idx[f["r"].name], []).append(f)
        exact[(prog.idx[f["r"].name], id(f["e"]))] = f
    bad = []
    for b, m, v, c, *used in verdicts:
        if v == "CANT":
            continue
        r = next(r for r in prog.rules if prog.idx[r.name] == b)
        lim = limit(prog, r)
        if used:
            events, x, y = used[0]
            near = [exact[(b, id(e))] for e in events if (b, id(e)) in exact]
            near = [f for f in near if f["x"] is x and f["y"] is y]
        else:
            near = [f for f in by.get(b, []) if -3 <= c - f["e"]["cyc"] <= late and
                    (abs(f["count"] - m) < 2 or (m == C.M_SPAN and f["count"] > m - 2))]
        if not any((f["S"] < lim if r.kind == "min" else f["S"] > lim) == (v == "VIOL") for f in near):
            bad.append((r.name, m, v, c, [round(f["S"] * 1e9, 1) for f in near]))
    return bad


def answerable(prog, bus, facts):
    """The facts for which the certificate's conditions hold: no event near them can be lost, every `needs` is met, no
    edge involved has a level beside it that is too short to trust, no other line's edge is too close. Whether an
    answer is then certain depends on the length of the interval alone (`promised`)."""
    cert = {r["rule"]: r for r in prog.cert["rules"]}
    ev = sorted(e["cyc"] for e in bus.edges if (e["line"], e["dir"]) in prog.armed)
    space = prog.cert["event_cycles"] + 3  # (3: what edge shapes and sampling can take off a gap)
    # an event may be lost when three come closer than this. That costs the events near it before and after: a loss
    # poisons, and the verdict on an event may still be on its way when a later one is lost (at most two handlers)
    crowded = [z for x, z in zip(ev, ev[2:]) if z - x < 2 * space]
    per = {ln: [e for e in bus.edges if e["line"] == ln] for ln in bus.lines}
    long_ns = max(prog.cert["short_ns"].values())
    out = []

    for f in facts:
        r, e = f["r"], f["e"]
        row, c = cert[r.name], e["cyc"]
        if any(c - 400 < z < c + 2 * space for z in crowded):
            continue
        needs = [re.search(r"(least|most) ([\d.e+-]+) ns", n).groups() for n in row["needs"]]
        if any((g * 1e9 < float(n)) if w == "least" else (g * 1e9 > float(n)) for (w, n), g in zip(needs, f["gaps"])):
            continue
        if any(g is None for pair in f["pairs"] for g in pair) or \
                any(c - max(a["cyc"], b["cyc"]) > C.M_SPAN - 8 for a, b in f["pairs"]):
            continue
        short = False
        for g in [f["x"], f["y"], e] + [g for pair in f["pairs"] for g in pair]:
            es = per[g["line"]]
            k = next(i for i, q in enumerate(es) if q is g)
            for p, q in zip(es[max(0, k - 1):k + 1], es[max(1, k):k + 2]):
                short |= q["pad"] - p["pad"] < long_ns * 1e-9
        if row["clear_ns"]:
            short |= any(abs(q["first"] - e["first"]) < row["clear_ns"] * 1e-9 and not (r.at is r.to and q is f["x"])
                         for ln, es in per.items() if ln != e["line"] for q in es)
        if not short:
            out.append(f)
    return out


def promised(prog, bus, facts):
    """The facts the certificate promises an answer for, with the answer: only what its text says."""
    cert, out = {r["rule"]: r for r in prog.cert["rules"]}, []

    def span(x, s):
        return x is not None and x[0] <= s * 1e9 and (x[1] is None or s * 1e9 <= x[1])
    for f in answerable(prog, bus, facts):
        row = cert[f["r"].name]
        want = "PASS" if span(row["pass_ns"], f["S"]) else "VIOL" if span(row["violation_ns"], f["S"]) else None
        if want is not None:
            out.append((f, want))
    return out


def missing(prog, bus, facts, verdicts):
    """Match each promise to a distinct result, in trigger order within its bound.

    Snapshots are served in order. Taking the first compatible result leaves the
    longest possible suffix for later promises. The model also gives us the
    trigger and both endpoints, so require their identities when available.
    """
    late = 4 * max(prog.cert["cycles_per_event"].values()) + 130
    by_bound, cursor, bad, n = {}, {}, [], {}
    for b, *result in verdicts:
        by_bound.setdefault(b, []).append(result)
    for f, want in sorted(promised(prog, bus, facts), key=lambda pair: pair[0]["e"]["cyc"]):
        b = prog.idx[f["r"].name]
        results = by_bound.get(b, [])
        failure = (f["r"].name, f["S"] * 1e9, want, f["e"]["cyc"])
        for i in range(cursor.get(b, 0), len(results)):
            m, v, c, *used = results[i]
            if c > f["e"]["cyc"] + late:
                bad.append(failure)
                break
            if v != want or c < f["e"]["cyc"] - 3:
                continue
            if abs(f["count"] - m) >= 2 and not (m == C.M_SPAN and f["count"] > m - 2):
                continue
            if used:
                events, x, y = used[0]
                if x is not f["x"] or y is not f["y"] or not any(e is f["e"] for e in events):
                    continue
            cursor[b] = i + 1
            key = f["r"].name, want
            n[key] = n.get(key, 0) + 1
            break
        else:
            bad.append(failure)
    return bad, n


def traffic(rng, prog, n, wide=0.0, calm=0.5, level=2.1):
    """Random edges on every line. Most gaps are drawn around the contract's own limits; `calm` of the
    traffic leaves room between events, the rest crowds edges together to provoke wrong pairs."""
    bus = Bus(rng, prog, wide, level)
    lims = [limit(prog, r) for r in prog.c.rules]
    t, ln = 8e-6, rng.choice(bus.lines)
    while len(bus.edges) < n:
        easy, last = rng.random() < calm, False
        for _ in range(rng.randrange(4, 20)):
            lo = 45 / F if easy else 0
            gap = rng.choice([rng.choice(lims) * rng.uniform(0.1, 1.9), rng.uniform(0, 30) / F, rng.uniform(40, 120) / F])
            last = easy and not last and rng.random() < 0.5  # a close pair, then room again
            t = bus.edge(t + (gap if last else max(gap, 2 * lo)), ln)["first"]
            if rng.random() < 0.7 or len(bus.lines) == 1:
                ln = rng.choice(bus.lines)
        if rng.random() < 0.02:
            t += rng.uniform(100e-6, 600e-6)  # long enough for stale timestamps
    return bus


def trial(prog, seed, n=500, asm=None, wide=0.0, level=2.1):
    rng = random.Random(seed)
    bus = traffic(rng, prog, n, wide, level=level)
    wave = bus.samples()
    facts = oracle(prog, bus)
    verdicts, lost = run(prog, bus, wave, asm)
    return bus, facts, verdicts, lost


@pytest.mark.parametrize("name", NAMES)
def test_no_verdict_is_wrong_and_every_promise_is_kept(name):
    prog, kept, said = compiled(name), {}, {}
    for seed in range(SEEDS):
        bus, facts, verdicts, _ = trial(prog, seed)
        assert wrong(prog, facts, verdicts) == []
        bad, n = missing(prog, bus, facts, verdicts)
        assert bad == [], bad[:5]
        for k, v in n.items():
            kept[k] = kept.get(k, 0) + v
        for _, _, v, *_ in verdicts:
            said[v] = said.get(v, 0) + 1
    print(f"\n{name}: {said}; promised and given: {kept}")
    # the promise check is worth something only if it was made, for both answers of every rule
    for row in prog.cert["rules"]:
        for key, v in (("pass_ns", "PASS"), ("violation_ns", "VIOL")):
            assert row[key] is None or kept.get((row["rule"], v), 0) >= 3, (row["rule"], v, kept)


def test_a_later_usb_pass_cannot_also_pay_for_a_missing_one():
    """USB seed 101 has two 90-cycle k_min PASSes inside the same latency window."""
    prog = compiled("usb_ls")
    bus, facts, verdicts, _ = trial(prog, 101, n=300)
    i = next(i for i, (b, m, v, t, _) in enumerate(verdicts)
             if (b, m, v, t) == (prog.idx["k_min"], 90, "PASS", 1450))
    for width in (4, 5):  # RTL observations, and model observations with exact events
        trace = [v[:width] for v in verdicts]
        bad, counts = missing(prog, bus, facts, trace)
        assert not bad
        reduced = trace[:i] + trace[i + 1:]
        assert not wrong(prog, facts, reduced)
        lost, after = missing(prog, bus, facts, reduced)
        assert len(lost) == 1 and lost[0][0] == "k_min" and lost[0][2] == "PASS"
        assert after["k_min", "PASS"] == counts["k_min", "PASS"] - 1


def test_usb_deleting_all_reusable_results_exposes_35_missing_promises():
    """Reproduce the original deletion experiment. The old checker could reuse
    a nearby result for as many promises as its latency window allowed."""
    prog = compiled("usb_ls")
    bus, facts, verdicts, _ = trial(prog, 101, n=300)
    late = 4 * max(prog.cert["cycles_per_event"].values()) + 130
    candidates = []
    for f, want in promised(prog, bus, facts):
        candidates.append({i for i, (b, m, v, c, _) in enumerate(verdicts)
                           if b == prog.idx[f["r"].name] and v == want and -3 <= c - f["e"]["cyc"] <= late
                           and (abs(f["count"] - m) < 2 or m == C.M_SPAN)})
    keep = set(range(len(verdicts)))
    for i in reversed(range(len(verdicts))):
        if verdicts[i][2] != "CANT" and all(options & keep != {i} for options in candidates):
            keep.remove(i)
    assert (len(verdicts), len(keep), len(candidates)) == (548, 355, 337)
    assert all(options & keep for options in candidates)
    for width in (4, 5):
        trace = [v[:width] for i, v in enumerate(verdicts) if i in keep]
        assert not wrong(prog, facts, trace)
        lost, counts = missing(prog, bus, facts, trace)
        assert len(lost) == 35 and sum(counts.values()) == 302


def test_a_lost_event_can_cost_the_verdict_before_it_but_never_make_it_wrong():
    """SPI: one clock high of 140 ns, then three more edges too close together, so that one is lost. Depending on
    where the program's own waiting loop is, the verdict on that clock high comes out before the loss is known
    (VIOLATION) or right after (CAN'T TELL, poisoned): the program issues REL one instruction before its last
    JUDGE. Never PASS. Found by the directed traffic of Q-22 on the RTL; the certificate says it."""
    prog, F_NS, seen = compiled("spi"), F / 1e9, set()
    tch, high = prog.idx["tCH"], round(140 * F_NS)
    cs, sck = prog.c.ch("CS"), prog.c.ch("SCK")

    def wave(shift, crowd):
        runs = [(1, 0, 200 + shift), (0, 0, 60), (0, 1, high), (0, 0, 9)]
        runs += [(0, 1, 5), (0, 0, 5), (0, 1, 400)] if crowd else [(0, 0, 400)]
        out = [[1] * sum(n for *_, n in runs) for _ in prog.c.lines]
        for ch, k in ((cs, 0), (sck, 1)):
            out[ch] = [lv for r in runs for lv in [r[k]] * r[2]]
        return out

    class Edges:  # (run() maps verdicts to edges only for its other callers)
        lines, edges = prog.c.lines, []
    for shift in range(24):
        for crowd in (False, True):
            verdicts, lost = run(prog, Edges, wave(shift, crowd))
            first = next(v for b, m, v, *_ in verdicts if b == tch)
            assert first == "VIOL" if not crowd else first in ("VIOL", "CANT") and lost, (shift, crowd, first)
            seen.add((crowd, first))
    assert (True, "CANT") in seen and "may also turn the verdict just before it into CAN'T TELL" in prog.text()


@pytest.mark.parametrize("name", NAMES)
def test_the_speed_promise(name):
    """Any three events in a row in 2 x event_cycles: none lost, whatever the kinds and however close
    two of them are. Twice as fast, some are: the number is the program's, not a formality."""
    prog = compiled(name)
    span = 2 * prog.cert["event_cycles"]

    def lost(three, seed):
        # Every three edges in a row span at least `three` cycles (each edge is placed at least `three`
        # after the one two before it), with pairs as close as 4 cycles: the certificate's own condition,
        # for every sliding triple, not only for the pairs the gaps were drawn for.
        rng = random.Random(seed)
        bus, times = Bus(rng, prog), [8e-6 - three / F, 8e-6 - three / F]
        for _ in range(400):
            gap = rng.choice([4, 6, three // 3, three // 2 - 1, three])
            t = max(times[-1] + gap / F, times[-2] + three / F)
            lines = [ln for ln in bus.lines if (ln, "fall" if bus.level[ln] else "rise") in prog.armed]
            bus.edge(t, rng.choice(lines or bus.lines))
            times.append(t)
        return run(prog, bus, bus.samples())[1]
    assert [lost(span + 3, s) for s in range(8)] == [0] * 8  # (3: what edge shapes and sampling can take off)
    assert sum(lost(span // 2, s) for s in range(8)) > 0


def test_a_pulse_one_sample_long_silences_the_line_and_is_never_misjudged():
    """Levels down to just over one clock cycle (the proof starts at 4.5). Shorter still, a pulse can fall
    between two samples, and the chip measures across it: outside the declaration, as the text says."""
    prog, silent = compiled("uart"), 0
    for seed in range(SEEDS // 2):
        _, facts, verdicts, _ = trial(prog, seed, level=1.05)
        assert wrong(prog, facts, verdicts) == []
        silent += all(v[2] == "CANT" for v in verdicts[-50:])
    assert silent > 0


# ------------------------------------------------------------------------------ contracts nobody wrote

def made(lines, rules, bus="{ppm: 100, skew: 5ns, vil: 0.242, vih: 0.606}", edge="scope 5ns"):
    return C.Program(C.Contract(f"name: t\nbus: {bus}\nlines: {{" + ", ".join(f"{ln}: {{rise: {edge}, fall: {edge}}}" for ln in lines) +
                                "}\nrules:\n" + "\n".join(f"  r{k}: {r}" for k, r in enumerate(rules))))


def random_contract(rng):
    """Two to four lines, one to four rules, with everything a rule may have."""
    lines = "ABCD"[:rng.choice([2, 3, 3, 4])]

    def edge(level=False):
        return f"{rng.choice(lines)} {rng.choice(['rise', 'fall', 'any'])}" + (rng.choice(["", "", "", " first", " last", " 30", " 70"]) if level else "")
    rules = []
    for _ in range(rng.choice([1, 2, 2, 3, 3, 4])):
        frm, to = edge(True), edge(True)
        at = edge() if rng.random() < 0.25 else None
        rule = f"from: {frm}, to: {to}" + (f", at: {at}" if at else "") + f", {rng.choice(['min', 'min', 'max'])}: {rng.choice([100, 200, 400, 700, 1500])}ns"
        others = [ln for ln in lines if ln != (at or to)[0]]
        held = rng.sample(others, min(len(others), rng.choice([0, 0, 1, 1, 2])))
        if held:
            rule += ", while: [" + ", ".join(f"{ln} {rng.choice(['low', 'high'])}" for ln in held) + "]"
        conds = []
        for _ in range(rng.choice([0, 0, 1, 1, 2, 3])):
            a, b = edge(), edge()
            if a != b:
                conds.append(f"{a} before {b}" if rng.random() < 0.6 else f"{a} -> {b} at {rng.choice(['least', 'most'])} {rng.choice([0, 150, 300, 600])}ns")
        rules.append("{" + rule + (", when: [" + ", ".join(conds) + "]" if conds else "") + "}")
    bus = f"{{ppm: {rng.choice([100, 20000])}, skew: {rng.choice([0, 5, 20])}ns, vil: {rng.choice([0.242, 0.3, 0.4])}, vih: {rng.choice([0.606, 0.7, 0.5])}}}"
    return lines, rules, bus, rng.choice(["scope 5ns", "scope 5ns", "scope 40ns", "rc 1000 100e-12"])


def test_random_contracts_are_never_wrong_and_keep_their_promises():
    said, kept, judged = {}, 0, 0
    for k in range(FUZZ):
        given = random_contract(random.Random(k))
        prog = made(*given)
        if not prog.rules:
            continue
        judged += 1
        for seed in range(2):
            bus, facts, verdicts, _ = trial(prog, seed, n=250, level=4.5)
            assert wrong(prog, facts, verdicts) == [], (k, given)
            bad, n = missing(prog, bus, facts, verdicts)
            assert bad == [], (k, given, bad[:3])
            kept += sum(n.values())
            for _, _, v, *_ in verdicts:
                said[v] = said.get(v, 0) + 1
    print(f"\n{judged} random contracts: {said}; {kept} promises kept")
    assert judged > FUZZ / 2 and kept > 10 * judged


def test_an_interval_from_an_edge_to_itself_is_refused():
    """The independent review's H1: `from` could be the event's own timestamp, and m always 0."""
    for rule in ("{from: A fall, to: A any, min: 400ns}", "{from: A rise, to: B fall, at: A rise, min: 400ns}",
                 "{from: A rise, to: B any, at: A any, min: 400ns}"):
        row = made("AB", [rule]).cert["rules"][0]
        assert not row["judged"] and "that very edge" in row["why"], rule


def test_a_level_is_checked_on_every_path():
    """The review's H2: r0 can leave before it has looked at C, and r1 took C's level for checked."""
    hold = 'while: [B low, C low]'
    for rules, bus in ((["{from: A rise, to: A fall, min: 400ns, %s}" % hold, "{from: A rise, to: A fall, min: 400ns, while: C high}"], 5),
                       (["{from: A rise, to: A fall, min: 400ns, %s}" % hold, "{from: A rise, to: A fall, min: 400ns, while: C low}",
                         "{from: C rise, to: C fall, min: 400ns}"], 16)):
        prog = made("ABC", rules, bus="{ppm: 100, skew: %dns, vil: 0.242, vih: 0.606}" % bus)
        for seed in range(12):
            rng = random.Random(seed)
            bus, t = Bus(rng, prog, level=4.5), 8e-6
            for _ in range(250):  # an edge of C within a cycle of most of A's
                t = bus.edge(t + rng.uniform(60, 120) / F, rng.choice("AAAB"))["first"]
                if rng.random() < 0.7:
                    bus.edge(t + rng.uniform(-1.2, 1.2) / F, "C")
            verdicts, _ = run(prog, bus, bus.samples())
            assert wrong(prog, oracle(prog, bus), verdicts) == []


def test_a_hold_rule_looked_at_later_does_not_accuse_legal_traffic():
    """The review's M3: data that changes only while the clock is low has a long hold, but at SCK's fall
    its last change is BEFORE SCK's rise: no interval, and no verdict."""
    prog = made("AB", ["{from: A rise, to: B any, at: A fall, min: 50ns}"])
    rng = random.Random(1)
    bus, t, said = Bus(rng, prog), 8e-6, []
    for k in range(200):
        t = bus.edge(t + 1e-6, "A")["first"]
        if not bus.level["A"]:
            bus.edge(t + 200e-9, "B")
    verdicts, _ = run(prog, bus, bus.samples())
    assert verdicts == [] and oracle(prog, bus) == []


# ------------------------------------------------------------------------------ negative controls

def count_wrong(name, change=None, seeds=12, **kw):
    prog = compiled(name)
    asm = change(prog.asm) if change else None
    assert change is None or asm != prog.asm
    n = 0
    for seed in range(seeds):
        _, facts, verdicts, _ = trial(prog, seed, asm=asm, **kw)
        n += len(wrong(prog, facts, verdicts))
    return n


def test_the_oracle_catches_a_program_that_cuts_a_corner():
    """Take one safeguard out of the generated program: verdicts must go wrong, and the oracle see it."""
    no_w = count_wrong("i2c_fast", lambda s: s.replace("jw   next", "nop"))
    no_cond = count_wrong("spi", lambda s: re.sub(r"jnc  next", "nop", s))
    no_guard = count_wrong("i2c_fast", lambda s: re.sub(r"(\.bound \d+, \w+, [^,]+), .*", r"\1", s))
    no_taint = count_wrong("i2c_fast", lambda s: re.sub(r"(\.tshort \d), \w+", r"\1, 0", s), level=0.5)
    print(f"\nwrong verdicts: without flag W {no_w}, without a condition {no_cond}, without guard bands {no_guard}, "
          f"without the taint {no_taint}")
    assert min(no_w, no_cond, no_guard) > 0


def test_the_declaration_matters():
    """Pads that switch outside the declared threshold range: wrong verdicts are possible."""
    assert count_wrong("i2c_fast", wide=0.2) > 0


# ------------------------------------------------------------------------------ against the hand-written referees

def spike(name):
    sys.path.insert(0, str(ROOT / "spike" / "tests"))
    import importlib
    return importlib.import_module(name)


def counts(table):
    return {k: sum(r[k] for r in table.values()) for k in ("events", "P", "V", "I")}


def test_the_compiled_spi_referee_passes_the_hand_written_ones_test():
    """spike/tests/test_ref_spi.py's own traffic (mode 0), oracle and check, on both programs."""
    t, prog = spike("test_ref_spi"), compiled("spi")
    number = {prog.idx[name]: b for b, name in t.RULES.items()}  # our bound -> that test's rule number
    total = {}
    for seed in range(6):
        wave = t.spi_wave(random.Random(seed), 40, 0, 0.6, floor=10)
        expected = t.oracle(*wave)
        for who, src in (("hand", None), ("compiled", prog.asm)):
            a, md, _, verdicts = t.run_referee(*wave, src=src)
            if src:
                verdicts = [dict(v, b=number[v["b"]]) for v in verdicts]
                a.bounds = [a.bounds[prog.idx[t.RULES[b]]] if b in t.RULES else (0, 0, 0) for b in range(16)]
            for k, v in counts(t.check(a, expected, verdicts, latency=80)).items():
                total[(who, k)] = total.get((who, k), 0) + v
    print("\nSPI:", total)
    assert total[("compiled", "V")] > 50 and total[("compiled", "P")] > 500


def test_the_compiled_uart_referee_passes_the_hand_written_ones_test():
    t, prog = spike("test_ref_uart"), compiled("uart")
    assert prog.idx == {"run_min": 0, "bit_max": 1}  # the hand-written program's numbers
    total = {}
    for seed, err in enumerate((0.0, -0.04, 0.04)):
        lv = t.uart_wave(random.Random(seed), 60, err)
        for who, src in (("hand", None), ("compiled", prog.asm)):
            a, _, _, verdicts = t.run_referee(lv, src=src)
            for k, v in counts(t.check(a, t.oracle(lv), verdicts)).items():
                total[(who, k)] = total.get((who, k), 0) + v
    print("\nUART:", total)
    assert total[("compiled", "V")] > 50 and total[("compiled", "P")] > 100


# ------------------------------------------------------------------------------ the front end

BASE = """
name: t
bus: {ppm: 100, skew: 5ns, vil: 0.242, vih: 0.606}
lines: {A: {rise: scope 5ns, fall: scope 5ns}, B: {rise: scope 5ns, fall: scope 5ns}}
rules:
"""


def build(*rules):
    return C.Program(C.Contract(BASE + "\n".join(f"  r{k}: {r}" for k, r in enumerate(rules))))


def test_what_the_chip_cannot_judge_is_refused_with_a_reason():
    p = build("{from: A rise, to: A rise, min: 1us}", "{from: A fall, to: A rise, max: 300us}", "{from: A rise, to: A fall, min: 1us}")
    rows = {r["rule"]: r for r in p.cert["rules"]}
    assert not rows["r0"]["judged"] and "one timestamp per line and direction" in rows["r0"]["why"]
    assert not rows["r1"]["judged"] and "range" in rows["r1"]["why"]
    assert rows["r2"]["judged"] and "judge 1" not in p.asm
    assert "NOT JUDGED" in p.text()
    tight = build("{from: A any, to: B rise, min: 30ns}").cert["rules"][0]
    assert tight["judged"] and not tight["can_violate"] and tight["can_pass"], "it can confirm, not accuse"


@pytest.mark.parametrize("rule, what", [
    ("{from: A rise, to: B rise}", "min / max"), ("{from: A rise, to: B rise, min: 1us, max: 2us}", "min / max"),
    ("{from: C rise, to: B rise, min: 1us}", "LINE one of"), ("{from: A up, to: B rise, min: 1us}", "LINE rise"),
    ("{from: A rise, to: B rise, min: 1us, while: B low}", "OTHER_LINE"), ("{from: A rise, to: B rise, min: 1us, when: [A first]}", "when"),
    ("{from: A rise, to: B rise, min: 1us, wen: 3}", "rule r0"), ("{from: A rise, to: B rise, min: 1 parsec}", "parsec"), ("{from: A rise, to: B rise, min: 1us}\n  r0: {}", "defined twice"),
    ("{from: A rise, to: B rise, min: 1us, when: [B fall -> A rise at least 200us]}", "a condition's limit"),
])
def test_a_bad_rule_is_an_error_that_names_it(rule, what):
    with pytest.raises(C.ContractError, match=re.escape(what)):
        build(rule)


UNITS = """name: units
{const}bus: {{ppm: 100, skew: {skew}, tsp: {tsp}, vil: 0.242, vih: 0.606}}
lines:
  A: {{rise: scope {edge}, fall: scope 5ns}}
  B: {{rise: scope 5ns, fall: rc 1000 20e-12}}
rules:
  r: {{from: A fall, to: B rise, min: {limit}{when}}}
"""


def units(limit="250ns", const="", skew="5ns", tsp="0ns", edge="5ns", when=""):
    return C.Contract(UNITS.format(limit=limit, const=const and f"const: {{{const}}}\n", skew=skew, tsp=tsp, edge=edge,
                                   when=when and f", when: ['{when}']"))


@pytest.mark.parametrize("change, what", [
    ({"limit": "_time_", "const": "_time_: 250"}, "reserved"),
    ({"limit": "_time_*250"}, "reserved"),
    ({"limit": "250"}, "write 250ns"), ({"limit": "0"}, "no unit"), ({"limit": "5/2"}, "no unit"), ({"limit": "250cycles"}, "not a time"),
    ({"limit": "100ns + 5"}, "adds a time and a number"), ({"limit": "250ns*250ns"}, "not a time"), ({"limit": "250ns/5ns"}, "no unit"),
    ({"limit": "TB", "const": "TB: 250"}, "no unit"), ({"limit": "TB*TB", "const": "TB: 250ns"}, "not a time"),
    ({"limit": "NOPE*2"}, "unknown name"), ({"when": "B fall -> A fall at least 250"}, "write 250ns"),
    ({"skew": "5"}, "bus skew"), ({"tsp": "50"}, "bus tsp"), ({"edge": "5"}, "line A, rise"),
])
def test_a_time_without_a_unit_is_refused(change, what):
    """A bare number used to be clock cycles: `min: 250` was 4,167 ns, not 250 ns, without a word."""
    with pytest.raises(C.ContractError, match=re.escape(what)):
        units(**change)


@pytest.mark.parametrize("change", [
    {}, {"limit": "0.25us"}, {"limit": "100ns + 150ns"}, {"limit": "2*TB - 10ns", "const": "TB: 130ns"},
    {"limit": "TB*93/100", "const": "TA: 100ns, TB: TA*3"}, {"limit": "250ns*(TB/TC)", "const": "TB: 4ns, TC: 4ns"},
    {"limit": "250ns*K", "const": "K: 1"}, {"when": "B fall -> A fall at least 250ns"},
])
def test_expressions_of_times_still_work(change):
    assert units(**change).rules[0].time == change.get("limit", "250ns")


def test_two_rules_no_interval_can_meet_are_a_warning():
    lo, hi = "{from: A fall, to: B rise, min: 900ns%s}", "{from: A fall, to: B rise, max: 300ns%s}"
    p = build(lo % "", hi % "")
    (w,) = p.cert["warnings"]
    assert "r0" in w and "r1" in w and "WARNING: " + w in p.text()
    assert all(r["judged"] for r in p.cert["rules"]), "a warning, not a refusal"
    for a, b in (("", ", when: [B fall before A fall]"), (", while: B low", ""), ("", ", at: A rise")):  # other cases: both may be right
        if "while" in a:
            lo2, hi2 = "{from: A fall, to: A rise, min: 900ns%s}" % a, "{from: A fall, to: A rise, max: 300ns}"
            assert build(lo2, hi2).cert["warnings"] == []
        else:
            assert build(lo % a, hi % b).cert["warnings"] == []
    assert build(hi % "", "{from: A fall, to: B rise, min: 300ns}").cert["warnings"] == [], "exactly 300 ns meets both"
    assert build(lo % "", "{from: A fall, to: B rise 70, max: 300ns}").cert["warnings"] == [], "another level is another interval"
    assert all(compiled(n).cert["warnings"] == [] for n in NAMES)


def test_rules_that_can_never_accuse_are_named_first():
    never = {n: compiled(n).cert["never_violation"] for n in NAMES}
    assert {n: v for n, v in never.items() if v} == {
        "i2c_fast": ["tSUDAT"], "spi": ["tSU"], "smbus": ["tHDDAT"],
        # nanosecond limits at 60 MHz: these can only confirm (the contracts say so)
        "hdlc": ["tTRXh", "tTRXl"],
        "qspi": ["tCLH", "tCLL", "tSLCH", "tCHSH", "tSHSL", "tDVCH_A", "tDVCH_B", "tCHDX_A", "tCHDX_B"]}
    assert "NEVER A VIOLATION: tSUDAT (min 100ns): on this bus" in compiled("i2c_fast").text()
    assert "an interval is never shorter than that" in compiled("smbus").text()
    assert "NEVER A VIOLATION: r0 (min 1us), not judged at all" in build("{from: A rise, to: A rise, min: 1us}").text()


def test_the_examples_fit_the_chip_and_its_assembler():
    for name in NAMES:
        p = compiled(name)
        assert len(p.words) <= 128 and p.cert["bounds_used"] <= 16 and not p.asmb.inserted


def test_only_rules_for_every_level_promise_the_speed():
    """"It keeps up" rests only on rules without `when` or `while`: CAN's idle rule (long levels only),
    and conditional rules in general, say nothing about the fastest legal traffic. Conditional rules can
    still show that the program does NOT keep up (SPI's clock while CS is low). Review of 19 December."""
    assert not compiled("can_500k").cert.get("speed")
    spi = {v["line"]: v for v in compiled("spi").cert["speed"]}
    assert spi["SCK"]["limit_ns"] == 500 and not spi["SCK"]["keeps_up"]
    uart = {v["line"]: v for v in compiled("uart").cert["speed"]}
    assert uart["RX"]["keeps_up"]
    base = ("name: probe\nbus: {ppm: 100, skew: 5ns, vil: 0.242, vih: 0.606}\nlines:\n  A: {rise: scope 5ns, fall: scope 5ns}\n"
            "  B: {rise: scope 5ns, fall: scope 5ns}\nrules:\n  lo: {from: A fall, to: A rise, min: 100ns}\n"
            "  hi: {from: A rise, to: A fall, min: 100ns}\n")
    for extra in ("when: [B rise -> B fall at least 1us]", "when: [B rise before A rise]", "while: B high",
                  "when: [A rise -> A fall at least 6us]"):
        p = C.Program(C.Contract(base + f"  hi2: {{from: A rise, to: A fall, min: 5us, {extra}}}\n"))
        for v in p.cert.get("speed", []):
            assert v["line"] != "A" or v["limit_ns"] <= 200, (extra, v)  # never the 5 us of the conditional rule


@pytest.mark.parametrize("size", [112, 512])
@pytest.mark.parametrize("distance", [66, 70, 77, 78, 81])
def test_gates_same_registers_different_electrical_limits(size, distance):
    """B any and B rise read the same stamp here, but B fall can be much slower."""
    text = """
name: repeated condition
bus: {ppm: 100, skew: 5ns, vil: 0.242, vih: 0.606}
lines:
  A: {rise: scope 5ns, fall: scope 5ns}
  B: {rise: scope 5ns, fall: scope 200ns}
rules:
  outer: {from: A rise, to: B rise, min: 500ns, when: [A rise -> B any at least 1us]}
  inner: {from: A rise, to: B rise, max: 900ns, when: [A rise -> B rise at least 1us]}
"""
    prog = C.Program(C.Contract(text), words=size)
    bus = Bus(random.Random(1), prog)
    bus.period = 1/F
    for ln, n in [("A", 80), ("B", 160), ("A", 300), ("B", 300+distance)]:
        t = n/F
        bus.edges.append({"line": ln, "dir": "fall" if n < 300 else "rise",
                          "first": t, "last": t, "30": t, "70": t, "pad": t})
    wave = bus.samples()
    facts = oracle(prog, bus)
    assert ("inner", "VIOL") in [(f["r"].name, v) for f, v in promised(prog, bus, facts)]
    answers, lost = run(prog, bus, wave)
    assert lost == 0
    assert missing(prog, bus, facts, answers)[0] == []
    assert wrong(prog, facts, answers) == []
    assert (1, distance, "VIOL") in [v[:3] for v in answers]
