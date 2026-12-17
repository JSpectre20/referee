#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The accuracy sweep: one interval moved across its limit in steps of a tenth of a clock cycle, and
judged four ways from the same samples.

    python3 tools/sweep.py [--trials 200] [--json docs/results/sweep.json]

  Referee    the chip's reference model running a program made by tools/contract.py: PASS, VIOLATION or
             CAN'T TELL
  counter    what a logic analyser script or a simple monitor does: count samples between the two
             edges, compare with the limit: PASS or VIOLATION
  lenient    the same with one tick of tolerance, so that a legal signal is not accused: PASS from one
             count below the limit on
  strict     the opposite: PASS only from one count above the limit on

All four see the same line, sampled by the same clock. The truth is the interval at the spec levels,
which only the sweep knows. Every trial draws the edges' position between clock ticks, their speed (up to
the declared one), the pad's threshold (in the declared range), the pin delay, the clock's error, and for
an edge that falls within the last 5% of a cycle before a sampling tick, whether that tick still sees it.

Is another threshold better? `thresholds` counts, on the same trials, the errors of every two-valued judge
"PASS from `limit + k` counts on": passes that are wrong, and violations that are.

Two buses: `fast` (1 ns edges) shows the sampling alone; `i2c` (a 2.2 kohm pull-up on 100 pF) what slow
edges add. This is a simulation of the model, not a measurement of a chip."""

import argparse
import json
import math
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "spike")]
import asm_v1  # noqa: E402
import contract  # noqa: E402
from model_v1 import Model  # noqa: E402

F = contract.CLOCK
LIMIT = 1300e-9  # I2C Fast-mode tLOW (min), 78 cycles at 60 MHz
BUSES = {"fast": dict(edge="rise: scope 1ns, fall: scope 1ns", skew="1ns", span=5),
         "i2c": dict(edge="rise: rc 2200 100e-12, fall: scope 20ns", skew="5ns", span=20)}
WINDOW = 0.05  # cycles before a tick in which an edge may or may not be caught by it
JUDGES = ("referee", "counter", "lenient", "strict")


def program(bus):
    return contract.Program(contract.Contract(f"""
name: sweep
bus: {{ppm: 100, skew: {bus['skew']}, vil: 0.242, vih: 0.606}}
lines: {{A: {{{bus['edge']}}}}}
rules: {{t: {{from: A fall, to: A rise, min: {LIMIT * 1e9:g}ns}}}}
"""))


def trials(rng, prog, intervals):
    """-> (the sampled line, [the counter's count]) for low levels of the given true lengths (seconds)."""
    a = prog.asmb
    vil, vih, skew, ppm = (float(a.bus[k]) for k in ("vil", "vih", "skew", "ppm"))
    starts, t, level_ticks, counts = [], 60.0, [], []
    for s in intervals:
        period = 1 + rng.uniform(-ppm, ppm)  # a clock tick, in nominal cycles
        pads = []
        for d, spec in (("fall", 0.3), ("rise", 0.3)):  # (a low level: complete at 30%, over at 30%)
            T, kind = float(a.lines["A"][d]) * rng.random(), rng.choice(a.lines["A"]["model"][d])
            tau = T / math.log(7 / 3)

            def at(v):
                if kind == "lin":
                    return T * ((v - 0.3) if d == "rise" else (0.7 - v)) / 0.4
                return -tau * math.log(1 - v) if d == "rise" else -tau * math.log(v)
            pads.append(at(rng.uniform(vil, vih)) - at(spec) + rng.uniform(0, skew))
        t += rng.random()
        ticks = []
        for pad in (t + pads[0] / period, t + (s * F + pads[1]) / period):
            n = math.ceil(pad)
            if n - pad < WINDOW and rng.random() < 0.5:
                n += 1  # caught by the next tick only
            ticks.append(n)
        level_ticks.append(ticks)
        counts.append(ticks[1] - ticks[0])
        t = ticks[1] + 130.0
    wave, lv, k = [], 1, 0
    flat = [n for pair in level_ticks for n in pair]
    for c in range(int(t) + 200):
        while k < len(flat) and flat[k] <= c:
            lv, k = 1 - lv, k + 1
        wave.append(lv)
    return wave, counts


def referee(prog, wave):
    img, g = prog.asmb.image(prog.words), asm_v1.global_image({})
    md = Model(words=prog.size, depth=2)
    for i, w in enumerate(g):
        md.write_global(i, w)
    for i, w in enumerate(img):
        md.write_engine(i, w)
    md.set_crc(0, asm_v1.crc16(g))
    md.set_crc(1, asm_v1.crc16(img))
    assert md.run()
    for _ in range(prog.size + 120):
        md.step(0xF0, 0)
    out = []
    for lv in wave:
        md.step(0xE0 | lv << 4, 0)
        v = md.verdict_pop()
        if v is not None:
            out.append(["CANT", "PASS", "VIOL"][v >> 14])
    return out


def sweep(name, n, seed=1, step=0.1):
    """-> rows {x: true interval - limit (cycles), judge: [right, wrong, can't tell]}"""
    bus, rng, rows = BUSES[name], random.Random(seed), []
    prog = program(bus)
    limit = LIMIT * F
    half = round(bus["span"] / step)
    thresholds = {k: [0, 0] for k in range(-4, 15)}
    for k in range(-half, half + 1):
        x = (k + 0.5) * step  # (never exactly on the limit)
        wave, counts = trials(rng, prog, [(limit + x) / F] * n)
        said = {"referee": referee(prog, wave), "counter": ["PASS" if m >= limit else "VIOL" for m in counts],
                "lenient": ["PASS" if m >= limit - 1 else "VIOL" for m in counts],
                "strict": ["PASS" if m >= limit + 1 else "VIOL" for m in counts]}
        truth = "PASS" if x > 0 else "VIOL"
        for off, errors in thresholds.items():
            if x < 0:
                errors[0] += sum(m >= limit + off for m in counts)
            else:
                errors[1] += sum(m < limit + off for m in counts)
        row = {"x": round(x, 3)}
        for j, vs in said.items():
            assert len(vs) == n, (j, len(vs))
            row[j] = [sum(v == truth for v in vs), sum(v not in (truth, "CANT") for v in vs), sum(v == "CANT" for v in vs)]
        rows.append(row)
    return {"bus": name, "limit_ns": LIMIT * 1e9, "limit_cycles": limit, "trials": n, "rows": rows,
            "thresholds": [[k, *e] for k, e in thresholds.items()],
            "certificate": prog.cert["rules"][0]}


def summary(res):
    out = {}
    for j in JUDGES:
        wrong = [r["x"] for r in res["rows"] if r[j][1]]
        cant = [r["x"] for r in res["rows"] if r[j][2]]
        out[j] = {"trials": res["trials"] * len(res["rows"]), "wrong": sum(r[j][1] for r in res["rows"]),
                  "wrong_from_to": [min(wrong), max(wrong)] if wrong else None,
                  "cant_tell": sum(r[j][2] for r in res["rows"]), "cant_from_to": [min(cant), max(cant)] if cant else None}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--trials", type=int, default=200, help="per step")
    ap.add_argument("--json", type=Path)
    args = ap.parse_args(argv)
    results = []
    for name in BUSES:
        res = sweep(name, args.trials)
        res["summary"] = summary(res)
        results.append(res)
        print(f"{name}: limit {res['limit_ns']:g} ns = {res['limit_cycles']:g} cycles, {res['trials']} trials per step of 0.1 cycle")
        for j, s in res["summary"].items():
            at = f", between {s['wrong_from_to'][0]:+.2f} and {s['wrong_from_to'][1]:+.2f} cycles from the limit" if s["wrong"] else ""
            ct = f"; CAN'T TELL {s['cant_tell']}, between {s['cant_from_to'][0]:+.2f} and {s['cant_from_to'][1]:+.2f}" if s["cant_tell"] else ""
            print(f"  {j:10} {s['wrong']} wrong of {s['trials']}{at}{ct}")
        k, p, v = min(res["thresholds"], key=lambda t: t[1] + t[2])
        print(f"  the best threshold of all, limit {k:+d}: {p + v} wrong ({p} passes, {v} violations)")
        k, _, v = next(t for t in res["thresholds"] if t[1] == 0)
        print(f"  the first one that never passes a violation, limit {k:+d}: {v} good intervals rejected")
    if args.json:
        args.json.write_text(json.dumps(results, indent=None, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
