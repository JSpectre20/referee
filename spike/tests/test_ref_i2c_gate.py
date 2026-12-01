# SPDX-License-Identifier: Apache-2.0
"""Coverage of the stateless I2C Fast-mode referee (P + K, option A), measured the way the owner set
on 18 Nov, in place of the single 5% gate. Queue depth 2 (the design), on two declared buses:
  - "fast": edges of 10 ns, skew 2 ns: what the whole-cycle test traffic really is;
  - "slow": the example bus of i2c_fm_referee.s (2.2 kohm x 100 pF rises, 186 ns).
Pad thresholds 0.242-0.606 of the supply on both (JEDEC LVCMOS33). Each report starts with the
assembler's static list of the bounds that cannot be judged on that bus (owner's item 6).

1. Per rule: one rule violated at a time (i2c_wave(only=rule)); target: under 5% of the violating
   intervals of at least 5 cycles unjudged. For tLOW and tHIGH, whose interval IS one level of one
   line, from 6 cycles: the short-level taint (F, owner 17 Nov) flags every level of 5 cycles or less
   by design (found 18 Nov: the whole ~6% unjudged tHIGH was exactly that). A rule the assembler
   lists as unjudgeable on the bus (slow bus: tSU;DAT, every violation inside SCL's rise window) is
   reported, not gated.
2. First violation reported: in transfers with a gross START / STOP violation (an interval under
   half its minimum, or a START / STOP that SCL's fall follows within 300 ns, which the UM10204
   receiver rule makes a data change with a negative hold), the share where that violation itself
   is reported as VIOLATION. Only cases that are truly ambiguous may be CAN'T TELL: inside the band
   around 300 ns (the receiver rule's boundary), or (since 18 Nov, the stateless referee) within the
   verdict rule's own uncertainty of the bound the violation breaks (a negative hold of a cycle or
   two: no measurement can call it a VIOLATION; counted apart, "u"). Target >= 95% on the fast bus.
3. Lost after an ambiguity: JUDGEs poisoned after an ambiguity. The stateless referee skips only the
   ambiguous event's own verdicts, so this is 0 by construction (asserted). Plus the split of the
   old all-mix gate number into its causes.
"""

import os
import random
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import asm_v1  # noqa: E402
import test_ref_i2c as T  # noqa: E402
from model_v1 import Model  # noqa: E402
from model_v1 import verdict_rule  # noqa: E402

PK_SRC = (T.FWDIR / T.PK).read_text()
H = T.RX  # the receiver rule, cycles


def fast_bus(src):
    out = src.replace(".bus  ppm 100, skew 5ns, vil 0.242, vih 0.606", ".bus  ppm 100, skew 2ns, vil 0.242, vih 0.606")
    assert out != src
    out = out.replace(".line SDA, 0, rise rc 2200 100e-12, fall scope 20ns", ".line SDA, 0, rise scope 10ns, fall scope 10ns")
    out = out.replace(".line SCL, 1, rise rc 2200 100e-12, fall scope 20ns", ".line SCL, 1, rise scope 10ns, fall scope 10ns")
    assert out.count("scope 10ns") == 4
    return out


BUSES = {"fast": fast_bus(PK_SRC), "slow": PK_SRC}
if os.environ.get("GATE_TAINT5"):  # for the report only: the 17 Nov fixed 5-cycle taint (no `tshort` lines)
    BUSES = {k: T.no_tshort(v) for k, v in BUSES.items()}
GATE_RULES = (0, 3, 4, 5, 6, 7, 8)


def bus_info(src):
    """-> (assembler, N per bound in cycles, RX_W, band margin M): the 300 ns boundary cannot be
    told within H - M .. H + M cycles (the 2-cycle report uncertainty plus how far an SCL fall and an
    SDA edge can move at the pads)."""
    a = asm_v1.Assembler(60e6)
    a.assemble(src)
    N = {}
    for ln in src.splitlines():
        mm = re.match(r"\s*\.bound\s+(\d+)\s*,\s*(min|max)\s*,\s*([^,;]+)", ln)
        if mm:
            N[int(mm.group(1))] = float(a.cycles(mm.group(3)))
    offs = [a.edge_offsets(ln, d, "first") for ln in a.lines.values() for d in ("rise", "fall")]
    lo_min = min(lo for lo, _ in offs)
    c_hi = a.edge_offsets(a.lines["SCL"], "fall", "first")[1]
    M = 2 + float(c_hi - lo_min + a.bus["skew"])
    return a, N, int(a.names["RX_W"]), M


LEVEL_RULES = (3, 4)  # tLOW, tHIGH: the interval is one level


def short_of(a):
    """The bus's short-level taint threshold (the larger of SDA_SHORT and SCL_SHORT, ISA-V1-DIFF 2.F)."""
    return max(int(a.names["SDA_SHORT"]), int(a.names["SCL_SHORT"]))


def run(src, sda, scl, depth=2):
    a, md, words, verdicts = T.run_referee(sda, scl, T.PK, depth, src=src)
    exp = T.oracle(sda, scl)
    res = T.check(a, exp, verdicts, T.VARIANTS[T.PK], latency=T.LATENCY * (2 * depth - 1), due=T.judge_due(scl, exp))
    claimed = {}
    for vd, e in res.matches:
        claimed[e] = vd["v"]
    return md, exp, res, claimed


# ------------------------------------------------------------------ 1. per rule

END_EDGE = {0: ("SCL", "RISE"), 5: ("SCL", "FALL"), 6: ("SDA", "FALL"), 7: ("SDA", "RISE")}  # different-line rules


def per_rule(src, rule, seeds=(501, 502, 503), spread=0.9, floor=5, depth=2):
    """-> (unjudged, total, unjudged by cause). Causes of an unjudged violating interval that are
    truly ambiguous (reported apart from the rest): "band" (tHD;STA inside the 300 ns band: by the
    receiver rule the START may be a data change), "window" (a different-line interval shorter than
    its end edge's close-edge window: the two edges may truly be the other way round), "taint" (an
    end next to a level of SHORT cycles or less, which on this bus may be a runt: 2.F), "first" (the
    first START after RUN: SCL's last rise is stale, so its tHD;STA has no answer)."""
    a, N, _, M = bus_info(src)
    short = short_of(a)
    lo = short + 1 if rule in LEVEL_RULES else 5
    tot = unj = 0
    why = {"band": 0, "window": 0, "taint": 0, "first": 0, "other": 0}
    for seed in seeds:
        sda, scl = T.i2c_wave(random.Random(seed), 30, spread=spread, hd_dat_ns=(0, 800), floor=floor, only=rule)
        md, exp, res, claimed = run(src, sda, scl, depth)
        first5 = next((e for e in exp if e[0] == 5), None)
        for e in exp:
            b, m, _ = e
            if b == rule and m is not None and lo <= m < N[b]:
                tot += 1
                if e in claimed:
                    continue
                unj += 1
                if b == 5 and H - M <= m <= H + M:
                    why["band"] += 1
                elif b in END_EDGE and m <= a.names["_".join(END_EDGE[b]) + "_W"]:
                    why["window"] += 1
                elif (T.short_neighbour({T.SDA: sda, T.SCL: scl}[T.END_LINE[b]], e[2], short)
                      or T.short_neighbour({T.SDA: sda, T.SCL: scl}[T.START_LINE[b]], e[2] - m, short)):
                    why["taint"] += 1  # an end next to a level the taint flags (it may be a runt, 2.F)
                elif e is first5:
                    why["first"] += 1
                else:
                    why["other"] += 1
    return unj, tot, why


def test_per_rule_violations_under_5_percent_unjudged(capsys):
    rows = {}
    static = {}
    for name, src in BUSES.items():
        a = bus_info(src)[0]
        static[name] = {int(x.split()[1]) for x in a.unjudgeable}
        for rule in GATE_RULES:
            rows[(name, rule)] = per_rule(src, rule)
    with capsys.disabled():
        for name, src in BUSES.items():
            print("\n" + T.unjudgeable_report(bus_info(src)[0], f"{name} bus"))
        print("\n1. Per rule (one rule violated, intervals down to 10% of the minimum, floor 5 cycles), depth 2:"
              " violating intervals >= 5 cycles (tLOW, tHIGH: >= 6) unjudged; [of which truly ambiguous: in the"
              " 300 ns band / inside the end edge's window / next to a tainted level / the first START after RUN]; outside those")
        for rule in GATE_RULES:
            cells = []
            for name in BUSES:
                u, t, why = rows[(name, rule)]
                amb = why["band"] + why["window"] + why["taint"] + why["first"]
                cells.append(f"{name}: {u:3} of {t:4} ({T.pct(u, t):>6}) [{why['band']}/{why['window']}/{why['taint']}/{why['first']}]"
                             f" outside {why['other']:3} ({T.pct(why['other'], t)}){' STATIC' if rule in static[name] else ''}")
            print(f"  {T.RULES[rule]:8} " + "   ".join(cells))
    raw = [(k, v[:2]) for k, v in rows.items() if v[1] and v[0] >= 0.05 * v[1] and k[1] not in static[k[0]]]
    outside = [(k, v[2]["other"]) for k, v in rows.items() if v[1] and v[2]["other"] >= 0.05 * v[1] and k[1] not in static[k[0]]]
    with capsys.disabled():
        print(f"  target (< 5% per rule) missed, counting every unjudged interval: {raw or 'none'}")
        print(f"  target missed outside the truly ambiguous cases: {outside or 'none'}")
    assert not outside, outside
    # As measured (19 Nov), counting everything: the fast bus misses only tHD;STA (its 300 ns band),
    # the slow bus tHD;STA (band), tSU;STO (SCL's slow rise: a STOP within 10 cycles of it) and tBUF
    # (a STOP-START level of 20 cycles or less: the derived taint, 2.F).
    assert {k for k, _ in raw} <= {("fast", 5), ("slow", 5), ("slow", 7), ("slow", 8)}, raw
    assert all(rows[("slow", r)][0] == rows[("slow", r)][1] for r in static["slow"])  # unjudgeable indeed


# ------------------------------------------------------------------ 2. first violation reported

def gross_events(exp, N, M):
    """-> per transfer (split at STOP), the first gross START / STOP violation:
    (entry, kind, in_band). kind: the rule, or "rx" (a START / STOP that SCL's fall follows within
    300 ns: by the receiver rule a data change with a negative hold, i.e. tHD;DAT, or tHD;STA if a
    START was intended)."""
    out, seen = [], False
    for e in exp:
        b, m, _ = e
        if b == 7 and seen:
            pass
        if m is None:
            continue
        kind = None
        if b == T.RX_FALL:  # an SDA fall in the 300 ns window: START or data, both broken (an SDA rise
            kind, band = "rx", -m >= H - M  # in the window may be a legal STOP: not a gross violation)
        elif b in (5, 6, 7, 8) and 5 <= m < 0.5 * N[b]:
            kind, band = T.RULES[b], b == 5 and m <= H + M
        if kind and not seen:
            out.append((e, kind, band))
            seen = True
        if b == 7:  # a STOP ends the transfer
            seen = False
    return out


def fall_gap(sda, scl, c):
    """Cycles from an SDA edge at c (SCL high) to SCL's next fall, or None."""
    return next((k - c for k in range(c + 1, len(scl)) if scl[k - 1] and not scl[k]), None)


def bound_of(a, b):
    n_lo, width, is_max = a.bounds[b]
    return n_lo - ((1 << 20) if n_lo & 0x80000 else 0), width, is_max


def resolves(a, b, lo=-64, hi=64):
    """-> (largest m the bound's J answers PASS, smallest m it answers VIOLATION) for a max bound."""
    n = bound_of(a, b)
    return (max(m for m in range(lo, hi) if verdict_rule(m, *n, 0) == "PASS"),
            min(m for m in range(lo, hi) if verdict_rule(m, *n, 0) == "VIOL"))


M2_DEFS = """  (i)   VIOLATION + the strict 300 ns band: the first gross START / STOP violation of the transfer is
        reported as VIOLATION, or it is an SDA fall in the window (rule 10) with -m >= H - M, or a
        tHD;STA with m <= H + M (H = 300 ns in cycles, M = 2 cycles + how far the declared bus lets an
        SCL fall and an SDA edge move at the pads);
  (ii)  (i) + the 18 Nov band extension: a START / STOP whose OWN next SCL fall is within H - M .. H + M
        (whether it is a START / STOP at all is inside the band);
  (iii) (ii) + "u" BY THE PROOF: the two edges of the violation are within the proved ordering window
        (the snapshot lemma: edges reported 0-1 cycles apart are ORD; with whole-cycle edges, a true
        interval of |m| <= 1 cycle): no instrument sampling at this clock can order them;
        BY CONSTRUCTION (iii) = (ii) for every START / STOP rule entry (6, 7, 8 and tHD;STA: gross_events
        lists them with m >= 5 cycles): only kind "rx" (an SDA fall in the window, m <= -1) can count,
        and only with m = -1 (review 7, claim 5);
  (iii') (ii) + "u" BY THE VERDICT RULE (the 18 Nov definition, kept for comparison): CAN'T TELL is what
        the verdict rule gives for that interval and bound (u = 2 cycles + the bound's guard band)."""


def first_violation(src, depth=2):
    """-> (rows, M, J12 band): per mix (name, transfers, VIOL, strict band, band extension, u by the
    proof, u by the verdict rule (beyond the proof's), missed [(entry, kind, cause)])."""
    a, N, _, M = bus_info(src)
    p12, v12 = resolves(a, 12)
    rows = []
    for name, seed, n, spread, hd, floor in T.MIXES:
        sda, scl = T.i2c_wave(random.Random(seed), n, spread=spread, hd_dat_ns=hd, floor=floor)
        md, exp, res, claimed = run(src, sda, scl, depth)
        cnt = dict(V=0, band=0, ext=0, u=0, ur=0)
        missed = []
        g = gross_events(exp, N, M)
        for e, kind, band in g:
            b, m, end = e
            ext = False
            if b in (6, 7, 8):  # a START / STOP whose own SCL fall is in the 300 ns band cannot be classified
                f = fall_gap(sda, scl, end)
                ext = not band and f is not None and H - M <= f <= H + M
            u = not band and not ext and kind == "rx" and -1 <= m <= 1          # the proof's ordering window
            ur = not band and not ext and not u and verdict_rule(m, *bound_of(a, b), 0) == "INDET"
            if claimed.get(e) == "VIOL":
                cnt["V"] += 1
            elif band:
                cnt["band"] += 1
            elif ext:
                cnt["ext"] += 1
            elif u:
                cnt["u"] += 1
            else:
                if ur:
                    cnt["ur"] += 1
                if kind == "rx" and p12 < -m < v12:
                    cause = "inside bound 12's guard band"
                elif ur:
                    cause = "inside the verdict rule's u + guard"
                elif b in END_EDGE and m <= a.names["_".join(END_EDGE[b]) + "_W"]:
                    cause = "inside the end edge's window"
                else:
                    cause = "other (queue full / a second data change / order not resolvable)"
                missed.append((e, kind, cause))
        rows.append((name, len(g), cnt, missed))
    return rows, M, (p12, v12)


def test_first_gross_start_stop_violation_is_reported(capsys):
    """Measurement 2, three numbers with exact definitions (owner, 18 Nov evening; M2_DEFS), recorded
    as measured (a regression shows), not asserted against the 95% target."""
    out = {(name, d): first_violation(src, d) for name, src in BUSES.items() for d in (2, 4)}
    tot = {}
    with capsys.disabled():
        print("\n2. First gross START / STOP violation per transfer (a START / STOP rule under half its minimum, or an"
              " SDA fall in the 300 ns window), reported or truly ambiguous. Definitions:\n" + M2_DEFS)
        for (name, d), (rows, M, (p12, v12)) in out.items():
            print(f"  {name} bus, depth {d}: measurement band {H - M:.1f} .. {H + M:.1f} cycles; bound 12 (J) resolves"
                  f" m <= {p12} (certainly < 300 ns) and m >= {v12} (certainly >= 300 ns): its band {p12 + 1} .. {v12 - 1}")
            t = dict(g=0, V=0, band=0, ext=0, u=0, ur=0)
            causes = {}
            for mix, g, cnt, missed in rows:
                t["g"] += g
                for k in cnt:
                    t[k] += cnt[k]
                for e, kind, cause in missed:
                    causes[cause] = causes.get(cause, 0) + 1
            g = t["g"]
            i, ii, iii = t["V"] + t["band"], t["V"] + t["band"] + t["ext"], t["V"] + t["band"] + t["ext"] + t["u"]
            iii_r = ii + t["u"] + t["ur"]
            tot[(name, d)] = (i, ii, iii, iii_r, g)
            print(f"    transfers {g}: VIOLATION {t['V']}, strict band {t['band']}, extension {t['ext']}, u (proof) {t['u']},"
                  f" u (verdict rule, beyond the proof) {t['ur']}")
            print(f"    (i) {T.pct(i, g)}   (ii) {T.pct(ii, g)}   (iii) {T.pct(iii, g)}   (iii') {T.pct(iii_r, g)}"
                  f"   missed by cause: {causes}")
            print("    (iii) = (ii) by construction for every START / STOP entry (they enter with m >= 5); "
                  "only an rx (window) entry with m = -1 could differ")
    # As measured (19 Nov, see ISA-V1-DIFF section 3): recorded, so a regression shows.
    for key, (i, ii, iii, iii_r, g) in tot.items():
        assert g == 108 and i <= ii <= iii <= iii_r, key
        assert iii >= MEASURED_M2[key], (key, iii, MEASURED_M2[key])
    assert tot[("fast", 4)][2] >= tot[("fast", 2)][2] and tot[("slow", 4)][2] >= tot[("slow", 2)][2]


# (iii) as measured on 19 Nov (of 108 transfers each): fast 94.4% / 97.2%, slow 51.9% / 51.9%
# ((i) 89.8 / 92.6, 43.5 / 43.5; (ii) = (iii): no gross violation lies inside the proof's ordering
# window; (iii') 96.3 / 99.1, 56.5 / 56.5). Recorded, so a regression shows; not a target.
MEASURED_M2 = {("fast", 2): 102, ("fast", 4): 105, ("slow", 2): 56, ("slow", 4): 56}


# ------------------------------------------------------------------ 3. lost after an ambiguity; the split

class LossProbe(Model):
    """The model, recording the wave cycle of every trigger lost because the queue was full."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.lost_at = []

    def step(self, ui_in, uio_in):
        n = self.lost
        super().step(ui_in, uio_in)
        if self.lost > n:  # a capture (2 cycles after the report, LAT after the wave cycle) found no slot
            self.lost_at.append(self.abs_now - 1 - 2 - 300 - 2)


def split(src, depth=2):
    """The old gate (violating intervals >= 5 cycles unjudged, all rules, all mixes) by cause, and
    the poisoned JUDGEs (lost after an ambiguity). Causes, in this order: the event that would have
    judged it was lost (queue full; within 2 cycles of a lost trigger); its classification needs an
    SDA edge inside the 300 ns band before SCL's fall (a START / STOP whose next SCL fall is in the
    band; for tHIGH / tHD;STA an SDA edge since SCL's last rise in the band before this fall); other."""
    a, N, rx_w, M = bus_info(src)
    cause = {"event lost (queue full)": 0, "in the 300 ns band": 0, "other": 0}
    gate = [0, 0]
    poisoned = 0
    for name, seed, n, spread, hd, floor in T.MIXES:
        sda, scl = T.i2c_wave(random.Random(seed), n, spread=spread, hd_dat_ns=hd, floor=floor)
        a2, md, words, verdicts = T.run_referee(sda, scl, T.PK, depth, src=src, model=LossProbe)
        exp = T.oracle(sda, scl)
        due = T.judge_due(scl, exp)
        res = T.check(a2, exp, verdicts, T.VARIANTS[T.PK], latency=T.LATENCY * (2 * depth - 1), due=due)
        claimed = {e for _, e in res.matches}
        gate = [gate[0] + res.gate[0], gate[1] + res.gate[1]]
        poisoned += sum(r["poisoned"] for r in res.table.values())  # (RUN starts poisoned: the first event resyncs)
        lost = md.lost_at
        for e, d in zip(exp, due):
            b, m, end = e
            if b not in T.VARIANTS[T.PK] or m is None:
                continue
            n_lo = a.bounds[b][0] - ((1 << 20) if a.bounds[b][0] & 0x80000 else 0)
            if not (m >= T.GATE_CYCLES and not a.bounds[b][2] and m * 16 < n_lo) or e in claimed:
                continue
            if any(abs(c - d) <= 2 for c in lost):
                cause["event lost (queue full)"] += 1
                continue
            band = False
            if b in (6, 7, 8):
                f = fall_gap(sda, scl, end)
                band = f is not None and H - M <= f <= H + M
            elif b in (4, 5):
                r = next((k for k in range(end - 1, 0, -1) if scl[k] and not scl[k - 1]), 1)
                band = any(sda[c] != sda[c - 1] and H - M <= end - c <= H + M for c in range(r, end))
            cause["in the 300 ns band" if band else "other"] += 1
    return gate, cause, poisoned


def test_lost_after_an_ambiguity_and_the_split_of_the_old_gate(capsys):
    """Stateless: nothing is poisoned after an ambiguity (0 by construction); the old gate's
    unjudged intervals split by cause (see split())."""
    out = {name: split(src) for name, src in BUSES.items()}
    with capsys.disabled():
        print("\n3. Lost after an ambiguity (poisoned JUDGEs, all mixes) and the old gate split by cause:")
        for name, (gate, cause, poisoned) in out.items():
            print(f"  {name} bus: old gate {gate[1]} of {gate[0]} ({T.pct(gate[1], gate[0])}); poisoned JUDGEs {poisoned}")
            for k, v in cause.items():
                print(f"    {k:34} {v:5} ({T.pct(v, gate[1])} of the unjudged)")
    for gate, cause, poisoned in out.values():
        assert sum(cause.values()) == gate[1]
        assert poisoned == 0, "a stateless referee poisons nothing"


# ------------------------------------------------------------------ M on sparse traffic: before / after

def sparse_measure(src, m_on, depth=2):
    """-> {mix: (unjudged, events, first-START tHD;STA answered, first STARTs, per-rule unjudged)} on
    test_ref_i2c.SPARSE_MIXES. "Unjudged" = an oracle event with no verdict that claims something
    (PASS, VIOLATION, or an unflagged CAN'T TELL near the bound)."""
    out = {}
    for mix in T.SPARSE_MIXES:
        md, words, res, (fs_ok, fs_n) = T.run_sparse(*mix, depth=depth, src=src, m_on=m_on)
        un, ev = res.unjudged()
        per = {T.RULES[b]: r["events"] - r["judged"] for b, r in res.table.items() if b in res.rules and r["events"] - r["judged"]}
        out[mix[0]] = (un, ev, fs_ok, fs_n, per)
    return out


def test_m_sparse_traffic_first_start_and_legal_coverage_before_after(capsys):
    """Owner, 18 Nov: report the first-START tHD;STA coverage on sparse traffic and the unjudged share
    of legal sparse traffic, BEFORE M (the same program, the model with M off: a stale timestamp is
    a blank) and AFTER, on both declared buses, depth 2."""
    rows = {(bus, m): sparse_measure(src, m) for bus, src in BUSES.items() for m in (False, True)}
    with capsys.disabled():
        print("\nM on sparse traffic (transactions 1-10 ms apart), depth 2: events unjudged / first-START tHD;STA answered")
        for bus in BUSES:
            for name in rows[(bus, False)]:
                b, a = rows[(bus, False)][name], rows[(bus, True)][name]
                print(f"  {bus:4} {name:40} before: {b[0]:4} of {b[1]:5} ({T.pct(b[0], b[1]):>6}) unjudged, first START "
                      f"{b[2]} of {b[3]} {b[4]}")
                print(f"  {'':4} {'':40} after:  {a[0]:4} of {a[1]:5} ({T.pct(a[0], a[1]):>6}) unjudged, first START "
                      f"{a[2]} of {a[3]} {a[4]}")
    for bus in BUSES:
        for name, (un, ev, fs_ok, fs_n, per) in rows[(bus, True)].items():
            assert fs_ok == fs_n, (bus, name)
            if "legal" in name:  # only the tBUF of a START after > 273 us of idle is left (both edges old)
                assert set(per) <= {"tBUF"}, (bus, name, per)
        assert all(rows[(bus, False)][n][2] == 0 for n in rows[(bus, False)]), "before M no first START is judged"
