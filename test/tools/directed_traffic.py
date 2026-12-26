# SPDX-License-Identifier: Apache-2.0
"""Traffic aimed at the answers random traffic seldom reaches (Q-22).

The compiled-contracts lockstep test ran two random waves per contract. For 10 of the 17 contracts some rule
then had fewer than five intervals that the certificate says must get a PASS, or a VIOLATION; four had none at
all (21 December, found in review). More random edges do not help much: those cases need several edges in one
order, at certain distances.

`directed(rng, prog)` makes a third wave, added to the random ones, never instead of them. It appends short
random bursts of edges to a bus of test_contract.py and keeps a burst only if it holds an interval of the kind
still missing. What counts as such an interval is decided by test_contract.py's oracle and by the certificate's
own text (`promised`), before any verdict exists: the chip and its model have no say in it, and the oracle that
later judges the verdicts is not told which edges were directed."""

import copy
import functools
import random

import test_contract as tc

K = 5      # intervals of each certain answer, per rule, over all the waves of a contract
BAND = 3   # intervals of each rule right at its limit, where the answer may be CAN'T TELL
SEED = 103
QUIET = 410  # cycles before a burst: `promised` promises nothing within 400 cycles of a crowd of events


def targets(prog):
    """[(rule, answer)] every rule and answer that the certificate calls certain for some interval, and (rule, "BAND")
    where an interval at the limit gets any answer at all."""
    out = []
    for row in prog.cert["rules"]:
        if row["judged"]:
            out += [(row["rule"], v) for v, span in (("PASS", row["pass_ns"]), ("VIOL", row["violation_ns"])) if span]
            if row["pass_ns"] and row["violation_ns"]:
                out.append((row["rule"], "BAND"))
    return out


def _timed(bus):
    for e in bus.edges:
        e["cyc"] = e["pad"] / bus.period  # (the sampling phase shifts all of them alike)
    return bus


def count(prog, bus):
    """{(rule, answer): how many} over one wave: PASS and VIOL by the certificate's promise. BAND: the interval is
    within one clock cycle of the middle between the two promises, so the chip's uncertainty covers the limit, and
    the promise's other conditions hold. (Without them the program may rightly give no answer at all: beside a
    level too short to trust, PS/2's clock-high rule stayed silent, and no CAN'T TELL was seen.)"""
    facts, got = tc.oracle(prog, _timed(bus)), {}
    for f, want in tc.promised(prog, bus, facts):
        got[(f["r"].name, want)] = got.get((f["r"].name, want), 0) + 1
    for f in tc.answerable(prog, bus, facts):
        mid = middle(prog, f["r"].name)
        if mid is not None and abs(f["S"] - mid) < 1 / tc.F:
            got[(f["r"].name, "BAND")] = got.get((f["r"].name, "BAND"), 0) + 1
    return got


@functools.lru_cache(maxsize=None)
def _spans(prog):
    return {r["rule"]: (r["pass_ns"], r["violation_ns"]) for r in prog.cert["rules"] if r["judged"]}


def middle(prog, rule):
    """Halfway between the two promised ranges (seconds), or None."""
    p, v = _spans(prog)[rule]
    if not p or not v:
        return None
    lo, hi = (v, p) if v[0] < p[0] else (p, v)
    return (lo[1] + hi[0]) / 2e9 if lo[1] is not None else None


def _length(rng, prog, rule, want):
    """An interval (seconds) that would get this answer."""
    if want == "BAND":
        return middle(prog, rule)
    lo, hi = _spans(prog)[rule][0 if want == "PASS" else 1]
    top = hi if hi is not None else max(1.6 * lo, lo + 400)
    return rng.uniform(lo, min(top, max(1.6 * lo, lo + 400))) * 1e-9


def directed(rng, prog, have=None, k=K, tries=20_000):
    """-> (bus, what is still missing: {target: how many}). `have`: the counts other waves give already."""
    bus = tc.Bus(rng, prog, level=4.5)
    bus.busy = {ln: 8e-6 for ln in bus.lines}
    have = dict(have or {})
    rules = {r.name: r for r in prog.rules}
    times = [float(prog.asmb.cycles(c.time)) / tc.F for r in prog.rules for c in r.conds]
    space = (prog.cert["event_cycles"] + 8) / tc.F
    missing = {}

    def tail():
        """The last edges, back to two of every line that has them: enough for the levels and the last edge of each kind."""
        left = {ln: 2 for ln in bus.lines}
        for i in range(len(bus.edges) - 1, -1, -1):
            left[bus.edges[i]["line"]] -= 1
            if all(n <= 0 for n in left.values()):
                return bus.edges[i:]
        return bus.edges
    for rule, want in targets(prog):
        need, r = BAND if want == "BAND" else k, rules[rule]
        names = sorted({e.line for e in (r.frm, r.to, r.at)} | {ln for ln, _ in r.levels} | {e.line for c in r.conds for e in (c.a, c.b)})
        for _ in range(tries):
            if have.get((rule, want), 0) >= need:
                break
            trial = copy.copy(bus)
            before = tail()
            trial.edges, trial.level, trial.busy = [dict(e) for e in before], dict(bus.level), dict(bus.busy)
            old = count(prog, trial) if trial.edges else {}
            t = max(trial.busy.values()) + max(2.2 * space, QUIET / tc.F)
            for _ in range(rng.randrange(1, 9)):
                e = trial.edge(t, rng.choice(names))
                gap = rng.choice([_length(rng, prog, rule, want)] * 3 + [space * rng.uniform(1, 2.5)] * 2 + [x * rng.uniform(1.05, 2) for x in times])
                t = e["last" if rng.random() < 0.7 else "first"] + gap
            new = count(prog, trial)
            if new.get((rule, want), 0) <= old.get((rule, want), 0):
                continue
            bus.edges += trial.edges[len(before):]
            bus.level, bus.busy = trial.level, trial.busy
            for key in new:
                have[key] = have.get(key, 0) + max(0, new[key] - old.get(key, 0))
        if have.get((rule, want), 0) < need:
            missing[(rule, want)] = need - have.get((rule, want), 0)
    return bus, missing


# (contract, rule) -> (levels before, edges in order, the last gap being the measured interval). For a CAN'T TELL that needs
# several edges in one order and is about one clock wide.
SCRIPTS = {("qspi", "tSLCH"): ({"CS": 1, "CLK": 1}, ("CLK", "CS", "CLK"))}

# (contract, rule) -> (levels before, edges in order, seconds between them). For a rule whose interval runs from the
# first edge to the last across the ones between, so that no single random gap lands it at its limit: DYNAMIXEL's
# `reply` runs from the rise into the stop bit, across DIR's fall, to the reply's first fall.
ACROSS = {("dynamixel", "reply"): ({"BUS": 0, "DIR": 1}, ("BUS", "DIR", "BUS"), 8e-6)}


def scripted(name, prog, bus):
    """Append, for each SCRIPTS entry, 12 bursts whose measured interval steps through the 4 clocks around 3 clocks;
    for each ACROSS entry, 16 bursts whose interval steps through the 4 clocks around the middle of its band."""
    gap = 2.2 * (prog.cert["event_cycles"] + 8) / tc.F
    for (c, _), (before, order) in SCRIPTS.items():
        if c != name:
            continue
        t = max(bus.busy.values()) + QUIET / tc.F
        for k in range(12):
            for ln, lv in before.items():
                if bus.level[ln] != lv:
                    t = bus.edge(t, ln)["last"] + gap
            t += QUIET / tc.F
            for ln in order[:-1]:
                e = bus.edge(t, ln)
                t = e["last"] + gap
            t = bus.edge(e["first"] + (1 + 4 * k / 11) / tc.F, order[-1])["last"] + gap
    for (c, rule), (before, order, sep) in ACROSS.items():
        if c != name:
            continue
        mid = middle(prog, rule)
        t = max(bus.busy.values()) + QUIET / tc.F
        for k in range(16):  # the last edge steps through the 4 clocks around the middle of the rule's band
            for ln, lv in before.items():
                if bus.level[ln] != lv:
                    t = bus.edge(t, ln)["last"] + gap
            t += QUIET / tc.F
            first = bus.edge(t, order[0])
            t = first["last"] + sep
            for ln in order[1:-1]:
                t = bus.edge(t, ln)["last"] + sep
            t = bus.edge(first["first"] + mid + (-2 + 4 * k / 15) / tc.F, order[-1])["last"] + gap


def waves(name, seeds, edges, words=512):
    """The buses of one contract, in the order the lockstep test runs them: the random ones, then the directed one
    if anything is missing. -> (prog, [bus], {target: count over all of them}). Fresh copies each time: sampling a
    bus draws its phase from its own random numbers."""
    prog, buses, total = _waves(name, tuple(seeds), edges, words)
    return prog, copy.deepcopy(buses, {id(prog): prog}), dict(total)


@functools.lru_cache(maxsize=None)
def _waves(name, seeds, edges, words):
    prog = tc.compiled(name, words=words)
    buses = [tc.traffic(random.Random(s), prog, edges) for s in seeds]
    total = {}
    for b in buses:
        for key, n in count(prog, b).items():
            total[key] = total.get(key, 0) + n
    extra, _ = directed(random.Random(SEED), prog, total)
    scripted(name, prog, extra)
    if extra.edges:
        buses.append(extra)
        for key, n in count(prog, extra).items():
            total[key] = total.get(key, 0) + n
    return prog, buses, total
