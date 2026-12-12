# SPDX-License-Identifier: Apache-2.0
"""The I2C Fast-mode referees (spike/firmware/i2c_fm_referee*.s) against an independent oracle.

The test generates I2C traffic with every interval drawn at random around its bound, scans the
waveform itself (not the firmware's logic) to list which rule applies to which pair of edges and
what the true interval is, and then checks every verdict the model streams out:
  - a PASS or a VIOLATION must name a (rule, interval) pair the oracle also found, ending at most
    LATENCY cycles before the verdict came out, and must be what the rule gives for that interval;
  - a CAN'T TELL claims nothing. It is counted by its reason: the interval is within the
    measurement uncertainty of the bound (an ordinary, honest answer: "judged"), a timestamp was
    flagged (two edges too close to order, a stale edge: "flagged"), or the referee was poisoned.
Events with no verdict that claims something are "unjudged". That rate, per rule and per traffic
mix, is the coverage figure the spike is after, and the gate is on it.

Edges are on whole clock cycles here (the model's resolution), so a measured interval equals the
true one; sub-cycle soundness is the business of the RTL proofs, not of this test.
"""

import random
import re
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import asm_v1  # noqa: E402
from model_v1 import Model, verdict_rule, m_rule, QUARTER, M_SPAN  # noqa: E402

FWDIR = HERE.parent / "firmware"
# the variants compared: the rules each one judges
VARIANTS = {"i2c_fm_referee_p.s": {0, 1, 3, 4, 5, 6, 7, 8},   # P only: every edge is an event
            "i2c_fm_referee.s": {0, 1, 3, 4, 5, 6, 7, 8, 10}}  # P + K + J: SCL edges, START, STOP
PK = "i2c_fm_referee.s"
CLOCK = 60e6
NS = CLOCK / 1e9  # cycles per ns
RULES = {0: "tSU;DAT", 1: "tHD;DAT", 3: "tLOW", 4: "tHIGH", 5: "tHD;STA",
         6: "tSU;STA", 7: "tSU;STO", 8: "tBUF",
         10: "tHD;STA|tHD;DAT",   # an SDA FALL in the 300 ns window: START or data, both broken (one verdict, both names)
         11: "STOP|tHD;DAT"}      # an SDA RISE in the window: a legal STOP or a negative hold: CAN'T TELL only
RX_FALL, RX_RISE = 10, 11
CANT_TELL_ONLY = {RX_RISE}  # oracle entries a verdict may answer with CAN'T TELL only (never PASS / VIOLATION)


def m_matches(true, m):
    """The verdict's m equals the true interval; or it is an M verdict (m = +-M_SPAN, ISA-V1-DIFF 2.M:
    one end old) and the true interval lies on that side of +-M_SPAN (within u)."""
    if true is None or true == m:
        return True
    return (m == M_SPAN and true >= M_SPAN - 2) or (m == -M_SPAN and true <= 2 - M_SPAN)


def want_verdict(m, bound, true):
    """What the verdict rule gives (M verdicts: the one-sided M rule). An interval older than a
    quarter range, or with no earlier edge, otherwise gives CAN'T TELL (stale)."""
    if abs(m) == M_SPAN and true is not None and true != m:
        return m_rule(m, *bound, 0)
    return verdict_rule(m, *bound, int(true is None or true >= QUARTER))


def rule_matches(entry_rule, b, v):
    """A verdict on bound b may be about an oracle entry of entry_rule: the same rule, or a window
    edge answered CAN'T TELL as a tHD;DAT (bound 1): with slow edges the pads can see a window edge
    after SCL's fall, and the referee then asks tHD;DAT about it at the next SCL rise; its guard
    makes that answer CAN'T TELL (the true hold is negative), and CAN'T TELL claims nothing. The
    mirror case: a data fall with a hold >= 0 that the pads see BEFORE SCL's fall (slow SCL fall) is
    asked as a window fall (bound 10); its guard makes the answer CAN'T TELL."""
    if entry_rule == b:
        return entry_rule not in CANT_TELL_ONLY or v == "INDET"
    return v == "INDET" and ((b == 1 and entry_rule in (RX_FALL, RX_RISE))
            or (b == RX_FALL and entry_rule == 1))
SDA, SCL = 0, 1
LATENCY = 96      # cycles from the edge that ends an interval to its verdict leaving the FIFO, queue empty
                  # (32 until 17 Nov; 48 with the START / STOP and SCL-rise windows of BUS_W cycles; 96
                  # since 18 Nov evening: the holds of 2.F, up to RX_WAIT + SDA_WAIT on a slow-fall bus)
MIN_LEVEL = 4     # cycles: the proofs' minimum level length (ledger A1); shorter intervals cannot be judged
GATE_CYCLES = 5   # the gate: violating intervals of at least this many cycles
REFEREE_WORDS = asm_v1.PROGRAM_WORDS  # the Referee engine: 128 words (v1.0; 112 is the other supported size)


# ------------------------------------------------------------------ traffic generator

def i2c_wave(rng, n_transfers, spread, hd_dat_ns=(300, 800), floor=6, only=None):
    """-> (sda, scl): one level per clock cycle. `spread` scales how far each interval is drawn
    below its Fast-mode minimum (0: always legal; 0.5: down to half the minimum). `hd_dat_ns` is
    the range of the data hold time (SCL fall -> SDA change; 0 is legal in I2C). `floor`: no
    interval is shorter than this many cycles. `only`: a rule number; then only that rule's
    intervals are spread and every other one is legal (with only=None the random draws, and so the
    traffic of every existing seed, are exactly as before)."""
    sda, scl = [1], [1]

    def hold(n):
        for _ in range(int(n)):
            sda.append(sda[-1])
            scl.append(scl[-1])

    def t(min_ns, rule):  # an interval around a minimum bound, in cycles
        sp = spread if only is None or only == rule else 0.0
        return max(floor, round(min_ns * rng.uniform(1 - sp, 1.6) * NS))

    def set_line(which, v):
        (sda if which == SDA else scl)[-1] = v

    hold(200)
    for _ in range(n_transfers):
        hold(1)
        set_line(SDA, 0)                       # START
        hold(t(600, 5))                        # tHD;STA
        bits = [rng.randrange(2) for _ in range(9 * rng.randrange(1, 3))]
        ends = ["stop"] if rng.random() < 0.6 else ["restart", "stop"]
        for seg, end in enumerate(ends):
            for b in (bits if seg == 0 else [rng.randrange(2) for _ in range(9)]) + [end]:
                set_line(SCL, 0)
                low = t(1300, 3)
                hd = min(low - floor, round(rng.uniform(*hd_dat_ns) * NS))  # 0: in the same cycle as SCL's fall
                if only == 0:  # tSU;DAT alone: the data change comes late in the low period
                    hd = max(0, low - t(100, 0))
                hold(hd)
                set_line(SDA, {"stop": 0, "restart": 1}.get(b, b))
                hold(low - hd)
                set_line(SCL, 1)
                if b == "stop":
                    hold(t(600, 7))            # tSU;STO
                    set_line(SDA, 1)
                    hold(min(t(1300, 8), 12000))  # tBUF
                elif b == "restart":
                    hold(t(600, 6))            # tSU;STA
                    set_line(SDA, 0)
                    hold(t(600, 5))            # tHD;STA
                else:
                    hold(t(600, 4))            # tHIGH
    hold(100)
    return sda, scl


# ------------------------------------------------------------------ oracle (from the waveform alone)

RX = round(300e-9 * CLOCK)  # UM10204 receiver rule: 300 ns = 18 cycles at 60 MHz


def oracle(sda, scl, rx=RX, idle_scl=True):
    """-> [(rule, true interval in cycles or None when the earlier edge never happened, end cycle)].

    DEFINITIONS (each one changes only how traffic that already breaks the specification is
    classified; legal traffic reads the same under every one of them, except 1b, which makes one
    legal case CAN'T TELL):
    1. The 300 ns window (owner, 18 Nov: option A; revised the same evening after the fifth review's
       STOP finding). OUR definition, not UM10204's rule; motivated by UM10204 Rev. 6 (4 April 2014),
       p. 48, Table 10, note [3]: "A device must internally provide a hold time of at least 300 ns
       for the SDA signal (with respect to the VIH(min) of the SCL signal) to bridge the undefined
       region of the falling edge of SCL." (Rev. 7.0, 1 October 2021, replaced it in the Standard /
       Fast / Fm+ table, Table 11, with note [2]: "Ensure SCL drops below 0.3VDD on falling edge before
       SDA crosses into the indeterminate range of 0.3 VDD to 0.7 VDD."; Hs-mode keeps a receiver-side
       note without a number, Table 13 note [3].) By UM10204's own wording an SDA change while SCL is high is a
       START or a STOP. An SDA change in the same cycle as SCL's fall, or after it, is a data change.
       An SDA change while SCL is high that SCL's fall follows within `rx` cycles (fewer than
       300 ns; "the window") is listed at SCL's fall, before that fall's own rule (that is when a
       referee can know it, and the order it reports in); its interval is SCL's fall -> the SDA edge
       (negative), ending at the SDA edge:
       1a. an SDA FALL: rule 10, "tHD;STA|tHD;DAT": a START (tHD;STA < 300 ns < 600 ns) or a data
           change with a negative hold: both readings are broken, one verdict names both;
       1b. an SDA RISE: rule 11, "STOP|tHD;DAT": a STOP (legal: UM10204 sets no minimum from a STOP
           to the next SCL fall) or a data change with a negative hold: CAN'T TELL is the only
           answer a verdict may give (check() rejects a PASS or VIOLATION on it).
       For every other rule the window edge is a data change (the note's receiver).
       rx = 0: the strict reading (an SDA change while SCL is high is always START / STOP), kept for
       the comparison designs (the P-only variant, the rule slots) that implement it.
    3. tHD;STA ends at the first SCL fall after a START: a START since SCL's last rise whose SDA fall
       is not a data change by definition 1 (the stateless referee reads exactly this from the
       snapshot; the same as "the first SCL fall after a START" on every waveform, since a START
       needs SCL high)."""
    out = []
    last = {("sda", 0): None, ("sda", 1): None, ("scl", 0): None, ("scl", 1): None}  # (line, new level) -> cycle
    sda_any = None
    start_pending, idle = False, True

    def gap(now, then):
        return None if then is None else now - then

    # the cycle of SCL's next fall from each cycle on (for the receiver rule's look-ahead)
    next_fall, nf = [None] * len(scl), None
    for c in range(len(scl) - 1, 0, -1):
        if scl[c - 1] and not scl[c]:
            nf = c
        next_fall[c] = nf
    early = []  # SDA changes while SCL is high that the receiver rule makes data (negative hold)
    for c in range(1, len(sda)):
        ds, dc = sda[c] != sda[c - 1], scl[c] != scl[c - 1]
        assert not (ds and dc and scl[c]), "generator: SDA never changes in the cycle SCL rises"
        n0 = len(out)
        if dc and scl[c]:                                   # SCL rise
            out += [(3, gap(c, last[("scl", 0)])), (0, gap(c, sda_any))]
            if idle_scl:  # "the bus is free" = SDA rose (a STOP) after SCL's last rise: a START
                idle = False  # after a later SCL pulse is a repeated START (tSU;STA), read from the bus
        elif dc:                                            # SCL fall
            out += [(RX_RISE if sda[e] else RX_FALL, e - c, e) for e in early]  # the window edges, known
            early = []                                      # now (a referee reports them at this fall,
            #                                                 before its rule); their interval ENDS at the SDA edge (Y), e
            if start_pending:
                out.append((5, gap(c, last[("sda", 0)])))
                start_pending = False
            else:
                out.append((4, gap(c, last[("scl", 1)])))
            last[("scl", 0)] = c
        rx_data = ds and scl[c] and rx and next_fall[c] is not None and next_fall[c] - c < rx
        if rx_data:                                         # receiver rule: data, hold < 0
            early.append(c)
        elif ds and not scl[c]:                             # SDA changes while SCL is low (or as it falls)
            out.append((1, gap(c, last[("scl", 0)])))        # (tVD;DAT is not judged: see the .s files)
        elif ds and not sda[c]:                             # START
            out.append((8, gap(c, last[("sda", 1)])) if idle else (6, gap(c, last[("scl", 1)])))
            start_pending, idle = True, False
        elif ds:                                            # STOP
            out.append((7, gap(c, last[("scl", 1)])))
            idle, start_pending = True, False
        out[n0:] = [x if len(x) == 3 else (x[0], x[1], c) for x in out[n0:]]  # + the cycle of the edge that ends the interval
        if ds:
            last[("sda", sda[c])] = sda_any = c
        if dc:
            last[("scl", scl[c])] = c
    return out


def oracle_for(fw, sda, scl):
    """The oracle with the definitions each variant implements: the stateless P + K referee the
    receiver rule and "free = a STOP since SCL's last rise"; the P-only comparison design (state kept
    in RC0 / RC1) the strict reading (rx = 0) and "free = a STOP since the last START"."""
    return oracle(sda, scl, rx=RX if fw == PK else 0, idle_scl=fw == PK)


def judge_due(scl, expected):
    """-> per oracle entry, the cycle from which the verdict latency counts: the interval's end, except
    for tHD;DAT, which a referee whose events are SCL edges, START and STOP (P + K) can only judge
    at the next SCL rise (the data edge is not an event). Found from the waveform alone."""
    rises = [c for c in range(1, len(scl)) if scl[c] and not scl[c - 1]]
    due, k = [], 0
    for b, _, end in expected:
        if b not in (1, RX_FALL, RX_RISE):
            due.append(end)
            continue
        while k < len(rises) and rises[k] <= end:
            k += 1
        due.append(rises[k] if k < len(rises) else end)
    return due


# ------------------------------------------------------------------ run the model

def run_referee(sda, scl, fw=PK, depth=2, src=None, model=Model, words=None):  # depth 2 is the design (owner, 18 Nov)
    words_ = words or REFEREE_WORDS
    a = asm_v1.Assembler(CLOCK, words_)
    src = (FWDIR / fw).read_text() if src is None else src
    src = re.sub(r"\bjudge (\d+)", r"judge \1, raw", src)  # stream every verdict with its exact m
    words = a.assemble(src)
    img = a.image(words)
    md = model(words=words_, depth=depth)
    g = asm_v1.global_image({})
    for i, w in enumerate(g):
        md.write_global(i, w)
    for i, w in enumerate(img):
        md.write_engine(i, w)
    md.set_crc(0, asm_v1.crc16(g))
    md.set_crc(1, asm_v1.crc16(img))
    assert md.run()
    idle_in = (1 << (4 + SDA)) | (1 << (4 + SCL))
    for _ in range(max(300, md.check_cycles + 40)):  # RUN check (559 cycles at 512 words), then the bus idles high
        md.step(idle_in, 0)
    assert md.state == "running"
    slots = []  # (slot, index of the wave cycle it was popped in)
    wave = list(zip(sda, scl)) + [(sda[-1], scl[-1])] * 200
    for k, (s, c) in enumerate(wave):
        md.step((s << (4 + SDA)) | (c << (4 + SCL)), 0)
        v = md.verdict_pop()
        if v is not None:
            slots.append((v, k))
    assert not md.sticky["VERDICT_OVF"]
    verdicts = []
    for (hdr, k), (raw, _) in zip(slots[0::2], slots[1::2]):
        assert hdr >> 8 & 1, "every header announces a raw slot"
        m = raw - 0x10000 if raw & 0x8000 else raw
        verdicts.append({"b": (hdr >> 4) & 0xF, "m": m, "v": ["INDET", "PASS", "VIOL"][hdr >> 14], "out": k,
                         "poisoned": hdr >> 10 & 1, "flagged": bool(hdr & 0x3808)})  # FX | FY | TAG | ORD
    return a, md, len(words), verdicts


class Result:
    def __init__(self, rules):
        # per rule: events, judged, PASS, VIOL, INDET (near the bound), flagged, poisoned JUDGEs
        self.table = {b: dict(events=0, judged=0, P=0, V=0, I=0, flagged=0, poisoned=0) for b in RULES}
        self.rules = rules
        self.gate = [0, 0]   # violating events of >= GATE_CYCLES cycles (of the rules judged): total, unjudged
        self.limit = [0, 0]  # events with an interval under MIN_LEVEL cycles: total, unjudged
        self.matches = []    # (verdict, oracle entry) for every verdict that claims something

    def unjudged(self):
        ev = sum(self.table[b]["events"] for b in self.rules)
        return ev - sum(self.table[b]["judged"] for b in self.rules), ev


def check(a, expected, verdicts, rules, latency=LATENCY, due=None):
    """Soundness: every PASS / VIOLATION, and every CAN'T TELL that is neither poisoned nor
    flagged, must match the oracle in order. Returns the coverage Result. `due` (judge_due): per
    entry, the cycle the latency window counts from (default: the interval's end)."""
    due = due or [e[2] for e in expected]
    res = Result(rules)
    bounds = {}
    for b in RULES:
        n_lo, width, is_max = a.bounds[b]
        bounds[b] = (n_lo - ((1 << 20) if n_lo & 0x80000 else 0), width, is_max)
    for b, _, _ in expected:
        res.table[b]["events"] += 1
    matched = [False] * len(expected)
    i = 0
    for vd in verdicts:
        b, m, v = vd["b"], vd["m"], vd["v"]
        row = res.table[b]
        if vd["poisoned"] or (vd["flagged"] and v == "INDET"):
            # It claims nothing, and it may be about a pair of edges no rule applies to: that is
            # exactly what the poison and the flags are for.
            assert v == "INDET", f"a poisoned JUDGE answered {v} (rule {RULES[b]}, m = {m})"
            row["poisoned" if vd["poisoned"] else "flagged"] += 1
            continue
        # The oracle entry must be the same rule, the same interval, AND end at most `latency`
        # cycles before the verdict came out: a verdict about the wrong pair of edges cannot
        # match a later event of the same rule by coincidence.
        while i < len(expected) and not (rule_matches(expected[i][0], b, v) and m_matches(expected[i][1], m)
                                         and 0 < vd["out"] - expected[i][2] and vd["out"] - due[i] <= latency):
            i += 1  # an event the chip did not judge
        assert i < len(expected), (f"verdict {v} (rule {RULES[b]}, m = {m}, out at cycle {vd['out']}) "
                                   "matches nothing the oracle found: a verdict about the wrong pair of edges")
        true, e_rule = expected[i][1], expected[i][0]
        matched[i] = True
        res.matches.append((vd, expected[i]))
        i += 1
        want = want_verdict(m, bounds[b], true)
        assert v == want, f"rule {RULES[b]}, interval {true} cycles: chip says {v}, the rule gives {want}"
        assert e_rule not in CANT_TELL_ONLY or v == "INDET", f"{v} on {RULES[e_rule]}: CAN'T TELL only"
        row["judged"] += 1
        row[{"PASS": "P", "VIOL": "V", "INDET": "I"}[v]] += 1
    for (b, true, _), hit in zip(expected, matched):
        if b not in rules or true is None:
            continue
        n_lo, _, is_max = bounds[b]
        if true < MIN_LEVEL:
            res.limit[0] += 1
            res.limit[1] += not hit
        elif true >= GATE_CYCLES and not is_max and true * 16 < n_lo:
            res.gate[0] += 1
            res.gate[1] += not hit
    return res


def unjudgeable_report(a, title):
    """The assembler's static list of the bounds that cannot be judged on the declared bus (owner's
    item 6): printed at the top of the test reports."""
    lines = a.unjudgeable or ["(none: every bound can be judged)"]
    return f"Bounds that cannot be judged by this program on the {title} (assembler, static):\n" + "\n".join("  " + x for x in lines)


_REPORTED = set()


def pct(part, whole):
    return f"{100 * part / whole:.1f}%" if whole else "-"


def report(title, words, md, res, a=None):
    if "top" not in _REPORTED:  # once per session, at the top: the declared bus's static list
        _REPORTED.add("top")
        b = asm_v1.Assembler(CLOCK)
        b.assemble((FWDIR / PK).read_text())
        print("\n" + unjudgeable_report(b, f"bus declared in {PK}"))
    un, ev = res.unjudged()
    print(f"\n{title}: {words} words, queue depth {md.depth}, LOST counter = {md.lost}"
          f"{' (saturated)' if md.lost == 255 else ''}; {un} of {ev} events not judged ({pct(un, ev)}); "
          f"violating intervals >= {GATE_CYCLES} cycles not judged: {res.gate[1]} of {res.gate[0]} ({pct(res.gate[1], res.gate[0])}); "
          f"intervals < {MIN_LEVEL} cycles (below the minimum level, a physical limit): {res.limit[0]}")
    print(f"  {'rule':8} {'events':>7} {'judged':>7} {'unjudged':>9} {'PASS':>6} {'VIOL':>6} {'INDET':>6} {'flagged':>8} {'poisoned':>9}")
    for b, r in res.table.items():
        mark = "" if b in res.rules else "   (not judged by this variant)"
        print(f"  {RULES[b]:8} {r['events']:7} {r['judged']:7} {r['events'] - r['judged']:9} {r['P']:6} {r['V']:6} "
              f"{r['I']:6} {r['flagged']:8} {r['poisoned']:9}{mark}")


def run_mix(seed, n, spread, hd, fw=PK, depth=2, floor=6):
    rng = random.Random(seed)
    sda, scl = i2c_wave(rng, n, spread=spread, hd_dat_ns=hd, floor=floor)
    a, md, words, verdicts = run_referee(sda, scl, fw, depth)
    # a queued event waits for the ones before it: allow for that in the latency window
    exp = oracle_for(fw, sda, scl)
    res = check(a, exp, verdicts, VARIANTS[fw], latency=LATENCY * (2 * depth - 1), due=judge_due(scl, exp))
    return md, words, res


# the events of the first START after RUN that a variant cannot answer (see the legal-traffic test)
FIRST_START = {"i2c_fm_referee_p.s": {8}, PK: {8}}  # PK's first tHD;STA: judged since M (18 Nov evening)

# the traffic mixes with violations: (name, seed, transfers, spread, data hold range in ns, shortest interval in cycles)
MIXES = [("intervals down to 70% of their minimum", 21, 60, 0.3, (0, 800), 6),
         ("down to 50%", 12, 60, 0.5, (0, 800), 6),
         ("down to 30%", 22, 60, 0.7, (0, 800), 6),
         ("down to 10%", 23, 60, 0.9, (0, 800), 5),
         ("down to 2% (many intervals under the 4-cycle minimum level)", 24, 60, 0.98, (0, 800), 2)]


# ------------------------------------------------------------------ tests

@pytest.mark.parametrize("fw", VARIANTS)
def test_legal_fast_mode_traffic_every_event_judged_every_verdict_right(fw, capsys):
    md, words, res = run_mix(11, 40, 0.0, (300, 800), fw)
    with capsys.disabled():
        report(f"{fw}: legal traffic (SDA changes 300-800 ns after SCL falls)", words, md, res)
    assert words <= REFEREE_WORDS, f"the Referee engine holds {REFEREE_WORDS} words"
    assert md.lost == 0
    for b, r in res.table.items():
        if b not in VARIANTS[fw]:
            assert r["judged"] == 0
            continue
        # The first START after RUN: its tBUF has no earlier SDA rise (the P-only variant judges it
        # while poisoned: RUN starts poisoned). Its tHD;STA is judged since M (ISA-V1-DIFF 2.M): SCL's
        # last rise is not seen since RUN, so it is certainly before the START.
        first = FIRST_START[fw]
        assert r["judged"] == r["events"] - (1 if b in first else 0), f"{RULES[b]}: events not judged"
        assert r["V"] == 0, f"{RULES[b]}: a VIOLATION on legal traffic"


@pytest.mark.parametrize("hd", [(0, 0), (0, 33), (0, 100), (0, 800)])
def test_legal_traffic_with_data_hold_from_0_ns_never_poisons(hd, capsys):
    """I2C allows a data hold time of 0 ns: SDA may change as SCL falls. To the chip that is an
    SDA edge and an SCL edge too close to order. The program follows the I2C receiver rule
    (UM10204: devices hold SDA internally for 300 ns to bridge SCL's falling edge), so it keeps
    tracking the protocol; the verdict that uses the ambiguous edge may be CAN'T TELL (flagged),
    but nothing after it is poisoned and no legal traffic is called a VIOLATION."""
    md, words, res = run_mix(31, 40, 0.0, hd)
    with capsys.disabled():
        report(f"{PK}: legal traffic, data hold {hd[0]}-{hd[1]} ns", words, md, res)
    assert md.lost == 0
    # The stateless referee says `resync` at every event, so no JUDGE is ever poisoned (RUN starts
    # poisoned, but the first event resyncs before any verdict). The first START after RUN has no
    # earlier SDA rise (tBUF): that event has no answer (its tHD;STA does since M).
    assert sum(r["poisoned"] for r in res.table.values()) == 0
    for b in VARIANTS[PK]:
        r = res.table[b]
        assert r["V"] == 0, f"{RULES[b]}: a VIOLATION on legal traffic"
        assert r["judged"] + r["flagged"] == r["events"] - (1 if b in FIRST_START[PK] else 0), \
            f"{RULES[b]}: an event got no answer"
    # the only rules that can be CAN'T TELL here are the ones that use an SCL fall next to an SDA edge
    assert all(res.table[b]["flagged"] == 0 for b in (0, 3, 6, 7, 8))
    assert res.table[1]["judged"] + res.table[1]["flagged"] == res.table[1]["events"], "tHD;DAT (J): every one answered"


@pytest.mark.parametrize("fw", VARIANTS)
@pytest.mark.parametrize("depth", [1, 2, 4])
def test_traffic_with_violations_never_a_verdict_about_the_wrong_pair_of_edges(fw, depth, capsys):
    """Until 13 Nov this was the spike's known failure: a lost event left the program's state wrong
    and the next SCL fall was judged as tHD;STA on an SDA fall that was not a START. With the
    poison rule, check() finds no PASS or VIOLATION about the wrong pair of edges, for either
    variant, on every mix (data hold from 0 ns, intervals down to 2% of their minimum)."""
    viol = lost = 0
    for name, seed, n, spread, hd, floor in MIXES:
        md, words, res = run_mix(seed, n, spread, hd, fw, depth, floor=floor)
        with capsys.disabled():
            report(f"{fw}: {name}", words, md, res)
        viol += sum(r["V"] for r in res.table.values())
        lost += md.lost
    assert viol > 50, "the traffic must contain violations that are caught"
    if depth == 1:  # depth 1 loses events (the stateless referee skips their verdicts; P only poisons)
        assert lost > 0, "the traffic must make the chip lose events (or the test shows nothing)"


def test_data_edges_soon_after_scl_falls_cost_coverage_only_when_they_are_events(capsys):
    """A device that changes SDA 100-200 ns after SCL falls (many do). With every edge as an event
    (P only) the data edge arrives while the SCL fall is being handled, is lost, and poisons the
    rest of the transfer. With START / STOP / SCL as the only events (P + K) nothing is lost.
    Measured at queue depth 1 (one snapshot, as v0.3): at depth 2 (the design) the queue absorbs the
    data edge and both variants judge everything; K is what makes depth 1 enough on this traffic."""
    cover = {}
    for fw in VARIANTS:
        md, words, res = run_mix(13, 30, 0.0, (100, 200), fw, depth=1)
        with capsys.disabled():
            report(f"{fw}: legal traffic, SDA changes 100-200 ns after SCL falls", words, md, res)
        cover[fw] = (res.table[0]["judged"], res.table[0]["events"], md.lost)
    # (since 18 Nov evening the P + K referee holds each event until its taint is final, 2.F: on the
    # slow bus at depth 1 a few SCL falls right after a held START are lost: coverage, never a wrong verdict)
    assert cover[PK][0] == cover[PK][1] and cover[PK][2] <= 10
    assert cover["i2c_fm_referee_p.s"][0] < cover["i2c_fm_referee_p.s"][1] // 2


class _Wave:
    """Hand-built waveforms, one level per clock cycle."""

    def __init__(self):
        self.sda, self.scl = [1], [1]

    def hold(self, n):
        for _ in range(n):
            self.sda.append(self.sda[-1])
            self.scl.append(self.scl[-1])

    def set(self, sda=None, scl=None):
        if sda is not None:
            self.sda[-1] = sda
        if scl is not None:
            self.scl[-1] = scl

    def bit(self, b, low=100, high=50, hd=20):
        self.set(scl=0); self.hold(hd); self.set(sda=b); self.hold(low - hd); self.set(scl=1); self.hold(high)

    def stop(self):
        self.set(scl=0); self.hold(20); self.set(sda=0); self.hold(80); self.set(scl=1); self.hold(50); self.set(sda=1)


def _start_then_scl_fall_one_cycle_later(w):
    """A START (SDA falls, SCL high) with SCL falling one cycle later: the SDA edge is the trigger,
    the SCL fall is reported in the next cycle (inside the snapshot, ORD). Before the fix of
    17 Nov the program applied the receiver rule (reading it as an SCL fall with a data change
    next to it), never saw the START, kept "bus idle", and judged the later repeated START as
    tBUF PASS: a verdict about the wrong pair of edges, not poisoned."""
    w.set(sda=0); w.hold(50)
    for b in (1, 0, 1):
        w.bit(b)
    w.stop(); w.hold(200)                                  # bus idle, poison cleared by the STOP
    w.set(sda=0); w.hold(1); w.set(scl=0); w.hold(19); w.set(sda=1); w.hold(80); w.set(scl=1); w.hold(50)
    for b in (0, 1, 1):
        w.bit(b)
    w.set(scl=0); w.hold(20); w.set(sda=1); w.hold(80); w.set(scl=1); w.hold(50); w.set(sda=0); w.hold(50)  # repeated START
    for b in (1, 0):
        w.bit(b)
    w.stop()


def _stop_then_scl_fall_one_cycle_later(w):
    """The same with a STOP: the program never set "bus idle", and judged the next START as
    tSU;STA instead of tBUF."""
    w.set(sda=0); w.hold(50)
    for b in (1, 0, 1):
        w.bit(b)
    w.set(scl=0); w.hold(20); w.set(sda=0); w.hold(80); w.set(scl=1); w.hold(50)
    w.set(sda=1); w.hold(1); w.set(scl=0); w.hold(99); w.set(scl=1); w.hold(200)  # STOP, SCL falls 1 cycle later
    w.set(sda=0); w.hold(50)                                                      # START after an idle bus
    for b in (1, 0):
        w.bit(b)
    w.stop()


@pytest.mark.parametrize("fw", VARIANTS)
@pytest.mark.parametrize("depth", [1, 2, 4])
@pytest.mark.parametrize("build", [_start_then_scl_fall_one_cycle_later, _stop_then_scl_fall_one_cycle_later])
def test_start_or_stop_with_scl_falling_one_cycle_later_never_a_wrong_pair(fw, depth, build):
    """Found by the fourth review (17 Nov): the receiver rule may only be applied when SCL's fall is
    itself the event; when the event is an SDA edge seen while SCL was high, a START or STOP may
    be missing from the program's state, so it must lose track (poison) instead."""
    w = _Wave()
    w.hold(200)
    build(w)
    w.hold(300)
    a, md, words, verdicts = run_referee(w.sda, w.scl, fw, depth)
    exp = oracle_for(fw, w.sda, w.scl)
    check(a, exp, verdicts, VARIANTS[fw], latency=LATENCY * (2 * depth - 1), due=judge_due(w.scl, exp))


def test_snapshot_queue_depth_against_the_gate(capsys):
    """Candidate Q: a queue of snapshots, so an event that arrives while the previous one is being
    handled waits instead of being lost. Measured against the gate: violating intervals of at least
    5 cycles that get no verdict, per mix and in total, for depth 1 (today), 2 and 4."""
    totals = {}
    for depth in (1, 2, 4):
        tot = [0, 0]
        for name, seed, n, spread, hd, floor in MIXES:
            md, words, res = run_mix(seed, n, spread, hd, PK, depth, floor)
            with capsys.disabled():
                report(f"{PK}, depth {depth}: {name}", words, md, res)
            tot[0] += res.gate[0]
            tot[1] += res.gate[1]
        totals[depth] = tot
    with capsys.disabled():
        print("\nGATE (violating intervals of >= 5 cycles with no verdict, all mixes): "
              + "; ".join(f"depth {d}: {t[1]} of {t[0]} = {pct(t[1], t[0])}" for d, t in totals.items()))
    assert totals[2][1] <= totals[1][1] and totals[4][1] <= totals[2][1], "a deeper queue must not lose more"


# ------------------------------------------------------------------ J: tHD;DAT judged at the SCL rise

def _run_src(src, seed=31, n=30, spread=0.0, hd=(0, 800), depth=2):
    """Like run_mix, for a modified P + K source (negative controls)."""
    sda, scl = i2c_wave(random.Random(seed), n, spread=spread, hd_dat_ns=hd)
    a, md, words, verdicts = run_referee(sda, scl, PK, depth, src=src)
    exp = oracle(sda, scl)
    return check(a, exp, verdicts, VARIANTS[PK], latency=LATENCY * (2 * depth - 1), due=judge_due(scl, exp))


def test_negative_control_thd_dat_without_j_judges_low_periods_with_no_data_change():
    """Without J's order test every SCL rise judges tHD;DAT, also when SDA did not change in that
    low period: the pair (SCL fall, an SDA edge before it) is no tHD;DAT, and check() must say so."""
    src = (FWDIR / PK).read_text()
    bad = src.replace("        jna  rise2  ", "        nop          ")
    assert bad != src
    with pytest.raises(AssertionError, match="wrong pair|the rule gives"):
        _run_src(bad)


def test_negative_control_j_flags_read_one_instruction_too_early():
    """C and A of `judge b, flag` are written at the end of the cycle after issue: a branch right
    after the JUDGE reads the previous C (here `tsts 1, trise` = 1) and judges every low period.
    (The SCL rise's `jw` sits between its `judge 9, flag` and the branch; removed here.)"""
    src = (FWDIR / PK).read_text()
    old = ("        judge 9, flag        ; J: did SDA's last edge come after that fall? (C = certainly yes)\n"
           "        jw   r_w             ; an SDA edge close to this rise: their order is not known (C, A not yet)\n")
    assert old in src
    bad = src.replace(old, "        judge 9, flag\n        ;\n")
    assert bad.count("\n") == src.count("\n") and "jw   r_w " not in bad
    with pytest.raises(AssertionError, match="wrong pair|the rule gives"):
        _run_src(bad)


def glitchy(sda, scl, rng, n_glitch):
    """Add n_glitch pulses of 1-5 cycles on random lines at random places."""
    sda, scl = list(sda), list(scl)
    for _ in range(n_glitch):
        line = sda if rng.random() < 0.5 else scl
        c = rng.randrange(250, len(line) - 10)
        w = rng.randint(1, 5)
        for k in range(c, c + w):
            line[k] = 1 - line[c - 1]
    # the oracle's convention: SDA never changes in the cycle SCL rises; move such an SDA edge a cycle on
    for c in range(1, len(sda) - 1):
        if sda[c] != sda[c - 1] and scl[c] and not scl[c - 1]:
            sda[c] = sda[c - 1]
    return sda, scl


@pytest.mark.parametrize("fw", VARIANTS)
def test_i2c_referee_fuzz_random_and_glitchy(fw):
    """Soundness only: random seeds (spread 0-0.98, floor 2-6, data hold 0-800 ns) at depth 1, 2
    and 4, half of them with 1-5 cycle glitches on SDA or SCL. check() raises on any PASS or
    VIOLATION (or unflagged, unpoisoned CAN'T TELL) that is not the oracle's."""
    rng = random.Random(1117)
    for k in range(90):
        depth = (1, 2, 4)[k % 3]
        sda, scl = i2c_wave(random.Random(rng.randrange(1 << 30)), 6, spread=rng.uniform(0, 0.98),
                            hd_dat_ns=rng.choice([(0, 0), (0, 33), (0, 100), (0, 800), (300, 800)]),
                            floor=rng.randint(2, 6))
        if k % 2:
            sda, scl = glitchy(sda, scl, rng, rng.randint(1, 12))
        a, md, words, verdicts = run_referee(sda, scl, fw, depth)
        exp = oracle_for(fw, sda, scl)
        check(a, exp, verdicts, VARIANTS[fw], latency=LATENCY * (2 * depth - 1), due=judge_due(scl, exp))


# ------------------------------------------------------------------ F: short-level taint

START_LINE = {0: SDA, 1: SCL, 3: SCL, 4: SCL, 5: SDA, 6: SCL, 7: SCL, 8: SDA, 10: SCL, 11: SCL}
END_LINE = {0: SCL, 1: SDA, 3: SCL, 4: SCL, 5: SCL, 6: SDA, 7: SDA, 8: SDA, 10: SDA, 11: SDA}


def short_neighbour(wave, c, limit=5):
    """True if the edge at cycle c of `wave` is next to a level of `limit` cycles or less."""
    prev = next((k for k in range(c - 1, 0, -1) if wave[k] != wave[k - 1]), None)
    nxt = next((k for k in range(c + 1, len(wave)) if wave[k] != wave[k - 1]), None)
    return (prev is not None and c - prev <= limit) or (nxt is not None and nxt - c <= limit)


def taint_run(taint, seeds=range(8)):
    """Glitchy traffic (1-5 cycle pulses on SDA or SCL), P + K: -> (claims next to a short level, claims)."""
    old = Model.TAINT
    Model.TAINT = taint
    bad = claims = 0
    try:
        for k in seeds:
            rng = random.Random(900 + k)
            sda, scl = i2c_wave(rng, 10, spread=0.3, hd_dat_ns=(0, 800))
            sda, scl = glitchy(sda, scl, rng, 40)
            a, md, words, verdicts = run_referee(sda, scl, PK, 2)
            exp = oracle(sda, scl)
            res = check(a, exp, verdicts, VARIANTS[PK], latency=LATENCY * 3, due=judge_due(scl, exp))
            for vd, (b, m, end) in res.matches:
                if vd["v"] == "INDET" or m is None:
                    continue
                claims += 1
                w = {SDA: sda, SCL: scl}
                bad += short_neighbour(w[END_LINE[b]], end) or short_neighbour(w[START_LINE[b]], end - m)
    finally:
        Model.TAINT = old
    return bad, claims


def test_short_level_taint_no_claim_next_to_a_level_of_5_cycles_or_less(capsys):
    """Owner's item 6: with 40 glitches of 1-5 cycles per waveform, no PASS or VIOLATION uses a
    timestamp next to a level of 5 cycles or less (as sampled); negative control: without the taint
    some do."""
    bad, claims = taint_run(True)
    bad0, claims0 = taint_run(False)
    with capsys.disabled():
        print(f"\nF: claims next to a level of <= 5 cycles: {bad} of {claims} with the taint, {bad0} of {claims0} without")
    assert bad == 0 and claims > 150
    assert bad0 > 0


def no_tshort(src):
    """The program with its `.tshort` lines removed: every channel keeps the default 5 cycles (17 Nov)."""
    out = re.sub(r"(?m)^\.tshort \d, \w+", "; (default threshold)", src)
    assert out != src and ".tshort" not in out.split(".bound 14")[1]
    return out


def test_short_level_taint_coverage_cost_on_the_mixes(capsys):
    """F's cost on the traffic mixes (depth 2, the declared slow bus): violating intervals of >= 5
    cycles with no verdict, without the taint, with the 17 Nov fixed 5 cycles, and with the threshold
    derived from the .line (20 cycles here, 2.F). The 5-cycle taint costs only on the mixes whose
    levels go down to 5 and 2 cycles; the derived one costs more, monotonically."""
    src = (FWDIR / PK).read_text()
    variants = (("off", False, src), ("5 cycles", True, no_tshort(src)), ("derived", True, src))
    gate = {}
    for lab, taint, s_ in variants:
        old, Model.TAINT = Model.TAINT, taint
        try:
            for name, seed, n, spread, hd, floor in MIXES:
                sda, scl = i2c_wave(random.Random(seed), n, spread=spread, hd_dat_ns=hd, floor=floor)
                a, md, words, verdicts = run_referee(sda, scl, PK, 2, src=s_)
                exp = oracle_for(PK, sda, scl)
                res = check(a, exp, verdicts, VARIANTS[PK], latency=LATENCY * 3, due=judge_due(scl, exp))
                gate[(lab, name)] = res.gate
        finally:
            Model.TAINT = old
    with capsys.disabled():
        print("\nF (short-level taint), slow bus, depth 2: gate per mix (violating >= 5 cycles unjudged)")
        for name, *_ in MIXES:
            print(f"  {name:62} " + "   ".join(f"{lab}: {gate[(lab, name)][1]} of {gate[(lab, name)][0]}" for lab, _, _ in variants))
    for name, *_ in MIXES:
        assert gate[("off", name)][1] <= gate[("5 cycles", name)][1] <= gate[("derived", name)][1], name
    for name, *_ in MIXES[:3]:   # floor 6: no level of 5 cycles or less
        assert gate[("5 cycles", name)] == gate[("off", name)], name


# ------------------------------------------------------------------ W: the SDA event's timing

def test_sda_event_tests_w_only_after_every_window_has_closed():
    """The SDA-event handler's `jw` must run after every window of the snapshot it holds has closed
    (more than RX_WAIT cycles after the edge's report cycle), unless SCL has fallen meanwhile (its
    `waitp` ended on the pin, T = 0: then W is final). The program times the wait from its own
    handling time with `tmon SDA_TMO` (= max(RX_WAIT, BUS_SHORT) - SDA_EV_MIN), which relies on a minimum path length from the
    report to the `tmon`: checked here on every SDA event of the mixes, depths 1, 2, 4, both buses.
    Negative control: two cycles less (SDA_EV_MIN + 2; the source keeps one cycle of margin) breaks it."""
    import test_ref_i2c_gate as G
    from model_v1 import M16

    def ages(src, depth):
        a = asm_v1.Assembler(CLOCK)
        words = a.assemble(src)
        wp = next(k for k, w in enumerate(words) if asm_v1.decode_word(w)[0] == "waitp")
        need = int(a.names["RX_WAIT"]) + 1
        seen = []

        class Probe(Model):
            def _execute(self, now, inp):
                if self.pc == wp + 1 and not (self.wd_stall and s16(now - self.DL) < 0):
                    seen.append((self.T, (now - self.snap["pend"]["r"]) & M16, need))
                return super()._execute(now, inp)

        for name, seed, n, spread, hd, floor in MIXES[1:4]:
            sda, scl = i2c_wave(random.Random(seed), 20, spread=spread, hd_dat_ns=hd, floor=floor)
            run_referee(sda, scl, PK, depth, src=src, model=Probe)
        return seen

    from model_v1 import s16
    for src in G.BUSES.values():
        for depth in (1, 2, 4):
            seen = ages(src, depth)
            assert len(seen) > 50
            assert all(t == 0 or age >= need for t, age, need in seen), [x for x in seen if x[0] and x[1] < x[2]][:5]
            if depth == 1:  # the shortest path is reached: one cycle of margin, as the .s file says
                assert min(age for t, age, _ in seen if t) == seen[0][2] + 1
    bad = G.BUSES["fast"].replace(".equ SDA_EV_MIN 10", ".equ SDA_EV_MIN 12")
    assert bad != G.BUSES["fast"]
    seen = ages(bad, 1)
    assert any(t and age < need for t, age, need in seen)


# ------------------------------------------------------------------ the 300 ns window: STOP vs START (review 5, finding 2)

def _window_wave(kind, gap):
    """review5/stopfall.py, whole cycles: a legal transfer whose last SCL high carries an SDA edge
    (kind "stop": SDA rises, a STOP with tSU;STO 700 ns; kind "start": SDA falls 700 ns after SCL
    rose), then SCL pulled low `gap` cycles later (12 = 200 ns, 15 = 250 ns, 24 = 400 ns), low 2 us,
    high 2 us, then a START (tBUF / tSU;STA met) and a short legal transfer."""
    w = _Wave()
    w.hold(200)
    w.set(sda=0); w.hold(54)                               # START, tHD;STA 900 ns
    for b in (1, 0, 1, 1, 0, 0, 1, 0):
        w.bit(b, low=84, high=42, hd=18)
    w.set(scl=0); w.hold(18); w.set(sda=0 if kind == "stop" else 1); w.hold(66); w.set(scl=1); w.hold(42)
    w.set(sda=1 if kind == "stop" else 0)                   # the window edge: SCL high, SCL falls `gap` later
    w.hold(gap); w.set(scl=0); w.hold(120); w.set(scl=1); w.hold(120)
    if kind == "start":
        w.set(sda=1); w.hold(100)                          # a STOP, tBUF 1.67 us
    w.set(sda=0); w.hold(54)                               # START
    for b in (1, 0, 0, 0, 0, 0, 0, 0, 0):
        w.bit(b, low=84, high=42, hd=18)
    w.stop(); w.hold(300)
    return w


def fast_src():
    """The referee declared for the "fast" bus of test_ref_i2c_gate (10 ns edges: what whole-cycle
    traffic really is), so J's 300 ns test resolves the window cases below."""
    import test_ref_i2c_gate as G
    return G.BUSES["fast"]


@pytest.mark.parametrize("depth", [1, 2, 4])
@pytest.mark.parametrize("gap", [12, 15, 24])
def test_stop_followed_by_scl_fall_within_300ns_is_never_a_violation(gap, depth):
    """Review 5, finding 2 (stopfall.py): a STOP followed 200 / 250 ns later by SCL's fall is legal by
    UM10204 (no minimum from a STOP to the next SCL fall); the 17-18 Nov program called it a tHD;DAT
    VIOLATION (option A read it as a data change with a negative hold). Now: CAN'T TELL (no verdict
    on it, rule 11 in the oracle), and no VIOLATION anywhere on this legal traffic."""
    w = _window_wave("stop", gap)
    a, md, words, verdicts = run_referee(w.sda, w.scl, PK, depth, src=fast_src())
    exp = oracle_for(PK, w.sda, w.scl)
    assert any(e[0] == RX_RISE for e in exp) == (gap < RX)
    check(a, exp, verdicts, VARIANTS[PK], latency=LATENCY * (2 * depth - 1), due=judge_due(w.scl, exp))
    assert not [vd for vd in verdicts if vd["v"] == "VIOL"], [vd for vd in verdicts if vd["v"] == "VIOL"]


@pytest.mark.parametrize("depth", [1, 2, 4])
@pytest.mark.parametrize("gap", [12, 15])
def test_sda_fall_in_the_window_is_one_violation_naming_both_rules(gap, depth):
    """The twin of the STOP case: an SDA FALL while SCL is high that SCL's fall follows within 300 ns
    is a START by UM10204's wording (then tHD;STA < 300 ns < 600 ns) or a data change with a negative
    hold (the Rev. 6 note's reading): both are broken. Exactly one VIOLATION, on bound 10,
    "tHD;STA|tHD;DAT", with m = -gap (SCL's fall -> the SDA fall); no tHD;DAT (bound 1) VIOLATION."""
    w = _window_wave("start", gap)
    a, md, words, verdicts = run_referee(w.sda, w.scl, PK, depth, src=fast_src())
    exp = oracle_for(PK, w.sda, w.scl)
    assert sum(e[0] == RX_FALL for e in exp) == 1
    check(a, exp, verdicts, VARIANTS[PK], latency=LATENCY * (2 * depth - 1), due=judge_due(w.scl, exp))
    viol = [(vd["b"], vd["m"]) for vd in verdicts if vd["v"] == "VIOL"]
    # (at queue depth 1 the SCL fall `gap` cycles after the held SDA event can be lost: no verdict,
    # never a wrong one; depths 2 and 4 keep it)
    assert viol == ([] if md.lost else [(RX_FALL, -gap)]), viol
    assert md.lost == 0 or depth == 1


def test_negative_control_the_old_window_rule_calls_the_legal_stop_a_violation():
    """The 17-18 Nov reading (every window edge a data change, its negative hold judged on bound 1)
    gives the STOP case a VIOLATION, which check() rejects (rule 11 may only be CAN'T TELL)."""
    src = fast_src()
    old = ("l_win:  tsts 0, level        ; L's direction\n"
           "        jc   l_p             ; a rise: a STOP or data: CAN'T TELL, no verdict on it\n"
           "        tsget Y, 0, fall     ; a fall: X = this fall, Y = L\n"
           "        judge 10             ; \"tHD;STA|tHD;DAT\" (guarded; VIOLATION names both rules)\n")
    assert old in src
    bad = src.replace(old, "l_win:  tsget Y, 0, last\n        judge 1\n        nop\n        nop\n")
    w = _window_wave("stop", 12)
    a, md, words, verdicts = run_referee(w.sda, w.scl, PK, 2, src=bad)
    assert [vd["b"] for vd in verdicts if vd["v"] == "VIOL"] == [1]
    exp = oracle_for(PK, w.sda, w.scl)
    with pytest.raises(AssertionError, match="CAN'T TELL only|wrong pair"):
        check(a, exp, verdicts, VARIANTS[PK], latency=LATENCY * 3, due=judge_due(w.scl, exp))


# ------------------------------------------------------------------ sparse traffic (M: review 5, finding 4)

GAP_MS = (1.0, 10.0)  # transactions 1-10 ms apart (owner, 18 Nov)


def legal_bits_wave(bits, stretch_at=None, stretch_cycles=0, low=84, high=42, hd=18):
    """One legal Fast-mode transfer, whole cycles: START (tHD;STA 700 ns), the bits (a 9th of 0 is an
    ACK), STOP (tSU;STO 700 ns), then idle. `stretch_at`: the index of the bit whose SCL low is
    stretched by `stretch_cycles` (a target holding SCL low)."""
    sda, scl = [1] * 120, [1] * 120

    def hold(n):
        sda.extend([sda[-1]] * n)
        scl.extend([scl[-1]] * n)
    sda[-1] = 0
    hold(42)
    for k, b in enumerate(bits):
        scl[-1] = 0
        hold(hd)
        sda[-1] = b
        hold(low - hd + (stretch_cycles if k == stretch_at else 0))
        scl[-1] = 1
        hold(high)
    scl[-1] = 0
    hold(hd)
    sda[-1] = 0
    hold(low - hd)
    scl[-1] = 1
    hold(42)
    sda[-1] = 1
    hold(120)
    return sda, scl


def zeros_read(nbytes):
    """review5/zeros.py: a read of nbytes 0x00 bytes, every one ACKed: SDA low for nbytes x 9 bits
    (60 bytes: about 1.1 ms, far longer than a quarter of the timestamp range)."""
    return [1, 0, 1, 0, 0, 0, 0, 1, 0] + [0] * (9 * nbytes)


def sparse_i2c_wave(rng, n_transfers, spread=0.0, hd_dat_ns=(300, 800), floor=6, gaps_ms=GAP_MS, extra=()):
    """Transactions `gaps_ms` apart (idle bus between them): each a random transfer of i2c_wave (one
    START ... STOP, with `spread` as there), plus the hand-built legal transfers in `extra` (lists
    of bits for legal_bits_wave, or (bits, stretch_at, stretch_cycles)), in random places."""
    parts = [i2c_wave(rng, 1, spread=spread, hd_dat_ns=hd_dat_ns, floor=floor) for _ in range(n_transfers)]
    for x in extra:
        parts.insert(rng.randrange(len(parts) + 1), legal_bits_wave(*x) if isinstance(x, tuple) else legal_bits_wave(x))
    sda, scl = [1], [1]
    for k, (s, c) in enumerate(parts):
        if k:
            gap = round(rng.uniform(*gaps_ms) * 1e-3 * CLOCK)
            sda.extend([1] * gap)
            scl.extend([1] * gap)
        sda.extend(s[1:])
        scl.extend(c[1:])
    return sda, scl


STRETCH = round(300e-6 * CLOCK)  # a 300 us clock stretch (review5/zeros.py)
SPARSE_MIXES = [  # (name, seed, transfers, spread, data hold ns, floor, extra legal transfers)
    ("sparse legal", 41, 4, 0.0, (0, 800), 6, ()),
    ("sparse legal, a 60-byte read of 0x00", 42, 2, 0.0, (300, 800), 6, (zeros_read(60),)),
    ("sparse legal, a 300 us clock stretch", 43, 2, 0.0, (300, 800), 6, ((zeros_read(4), 20, STRETCH),)),
    ("sparse, intervals down to 10%", 44, 4, 0.9, (0, 800), 5, ()),
]


def first_starts(sda, scl, exp):
    """The tHD;STA events (rule 5) of the first START after an idle bus of at least a quarter of the
    timestamp range (and the first after RUN)."""
    out, last_edge = [], -QUARTER
    for b, m, end in exp:
        if b == 5 and m is not None:
            start = end - m
            prev = max((c for c in range(max(1, start - QUARTER), start) if sda[c] != sda[c - 1] or scl[c] != scl[c - 1]),
                       default=None)
            if prev is None:
                out.append((b, m, end))
    return out


def run_sparse(name, seed, n, spread, hd, floor, extra, depth=2, src=None, m_on=True):
    old, Model.MODEL_M = Model.MODEL_M, m_on
    try:
        sda, scl = sparse_i2c_wave(random.Random(seed), n, spread=spread, hd_dat_ns=hd, floor=floor, extra=extra)
        a, md, words, verdicts = run_referee(sda, scl, PK, depth, src=src)
    finally:
        Model.MODEL_M = old
    exp = oracle_for(PK, sda, scl)
    res = check(a, exp, verdicts, VARIANTS[PK], latency=LATENCY * (2 * depth - 1), due=judge_due(scl, exp))
    claimed = {e for _, e in res.matches}
    fs = first_starts(sda, scl, exp)
    return md, words, res, (sum(e in claimed for e in fs), len(fs))


@pytest.mark.parametrize("depth", [1, 2, 4])
def test_sparse_traffic_sound_and_legal_traffic_fully_judged(depth, capsys):
    """M (ISA-V1-DIFF 2.M): sparse traffic, transactions 1-10 ms apart (timestamps go stale between
    them), a 60-byte read of 0x00 (SDA constant for 1.1 ms) and a 300 us clock stretch. check()
    raises on any wrong verdict; on the legal mixes every event is answered, the first START of each
    transaction included (before M: tHIGH / tSU;DAT after a long constant SDA, the tLOW of the
    stretch and every first tHD;STA were not)."""
    for mix in SPARSE_MIXES:
        md, words, res, (fs_ok, fs_n) = run_sparse(*mix, depth=depth)
        with capsys.disabled():
            report(f"{PK}, depth {depth}: {mix[0]}", words, md, res)
            print(f"  first START after an idle bus: tHD;STA answered {fs_ok} of {fs_n}")
        if mix[3] == 0.0 and depth > 1:  # (depth 1 loses a few events to the holds of 2.F: coverage only)
            assert md.lost == 0 and fs_ok == fs_n
            for b in VARIANTS[PK]:
                r = res.table[b]
                assert r["V"] == 0, f"{RULES[b]}: a VIOLATION on legal traffic"
                # every event answered; the tBUF of a START after an idle bus of more than a quarter
                # range has a stale STOP and a stale SCL rise: which of tBUF / tSU;STA cannot be
                # ordered (both old): that one is not answered (and the very first START has no STOP)
                lim = r["events"] - (sum(1 for e in res.matches) * 0 + (fs_n if b == 8 else 0))
                assert r["judged"] + r["flagged"] >= lim, f"{RULES[b]}: an event got no answer ({mix[0]})"


# ------------------------------------------------------------------ F: the holds (no JUDGE inside "the level so far")

def test_no_judge_uses_an_edge_younger_than_its_short_level_threshold():
    """2.F: a timestamp that is still its channel's latest edge is tainted while the level after it is
    SHORT cycles old or less ("the level so far"). Such a JUDGE is CAN'T TELL (sound), so the holds are
    for coverage: the referee holds every event (RISE_WAIT, FALL_WAIT, SDA_TMO, from BUS_SHORT and its
    shortest paths) so that no JUDGE, flag or reported, issues that early: checked on every JUDGE of
    the mixes, both declared buses, depths 1, 2, 4. Negative control: without the SCL holds (RISE_WAIT,
    FALL_WAIT 0) the slow bus has such JUDGEs."""
    import test_ref_i2c_gate as G

    def early(src, depth):
        bad = []

        class Probe(Model):
            def _judge(self, f):
                for reg in ("X", "Y"):
                    t = self.tag[reg][3]
                    if t is not None:
                        ch, kind, val = t
                        hist = self.levels[ch]
                        if hist and hist[-1][1] == kind and (hist[-1][0] & 0xFFFF) == val \
                                and self.abs_now - hist[-1][0] <= self.short[ch]:
                            bad.append((reg, ch, self.abs_now - hist[-1][0], self.short[ch]))
                return super()._judge(f)

        n = 0
        for name, seed, n_, spread, hd, floor in MIXES[1:4]:
            sda, scl = i2c_wave(random.Random(seed), 15, spread=spread, hd_dat_ns=hd, floor=floor)
            run_referee(sda, scl, PK, depth, src=src, model=Probe)
            n += 1
        return bad

    for src in G.BUSES.values():
        for depth in (1, 2, 4):
            assert early(src, depth) == []
    bad = G.BUSES["slow"]
    for k in ("RISE_WAIT", "FALL_WAIT"):
        bad = re.sub(rf"\.equ {k} .*", f".equ {k} 0", bad)
    assert early(bad, 2)


@pytest.mark.parametrize("size", [112, 128])
def test_referee_memory_112_and_128_words_image_format_5(size):
    """Task 8 (18 Nov evening): the Referee is 112 or 128 words (the synthesis estimate decides); the
    model, the assembler and image format 5 (review 9: + 6 TWIN / SHORT words) support both. The I2C
    referee (96 words) runs on either and gives the same verdicts; its image is size + 39 words (8-bit
    host addressing) and the RUN check takes 8 + that many cycles. A program over the size is refused."""
    sda, scl = i2c_wave(random.Random(31), 10, spread=0.5, hd_dat_ns=(0, 800))
    a, md, words, verdicts = run_referee(sda, scl, PK, 2, words=size)
    assert len(a.image(asm_v1.Assembler(CLOCK, size).assemble((FWDIR / PK).read_text()))) == size + 39
    assert md.check_cycles == 8 + size + 39 and words <= size
    exp = oracle_for(PK, sda, scl)
    check(a, exp, verdicts, VARIANTS[PK], latency=LATENCY * 3, due=judge_due(scl, exp))
    a2, md2, words2, verdicts2 = run_referee(sda, scl, PK, 2, words=128 if size == 112 else 112)
    assert [(v["b"], v["v"], v["m"]) for v in verdicts] == [(v["b"], v["v"], v["m"]) for v in verdicts2]
    with pytest.raises(asm_v1.AsmError, match="engine holds"):
        asm_v1.Assembler(CLOCK, 64).assemble((FWDIR / PK).read_text())
