#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Experiment B: same SPI program, period and payload, three tCH outcomes.

Run python3 tools/experiment_b.py to regenerate docs/results/experiment_b.json.
The stimulus is an ideal digital trace on the reference model. The certificate
allows for variations in the bus, clock and sampling phase absent in this run.
"""

import json
from pathlib import Path

import contract
import refasm
import refmodel

ROOT = Path(__file__).resolve().parents[1]
SPI = ROOT / "contracts" / "spi.yaml"
RESULT = ROOT / "docs" / "results" / "experiment_b.json"
HZ = 60_000_000
PERIOD = 42
PULSES = 128
MIN_NS = 250
CS, SCK, MOSI, SPARE = 0x10, 0x20, 0x40, 0x80  # ui_in[7:4], CS on bit 4


def stimulus(high):
    """One ui_in byte per cycle. Allow time for RUN and for the last verdict."""
    if not 0 < high < PERIOD:
        raise ValueError("SCK needs both a high and a low phase")
    idle = bytes([SPARE | CS | MOSI]) * 850
    low = bytes([SPARE])
    clock = bytes([SPARE | SCK]) * high + low * (PERIOD - high)
    return idle + low * 100 + clock * PULSES + low * 100 + bytes([SPARE | CS]) * 220


def oracle(trace):
    """Recover the true high time from selected SCK edges, independent of the
    compiler and model. Every pulse in a row must have the same truth value,
    so even one contradictory decision is visible in the aggregate counters.
    """
    rises, falls = [], []
    for t in range(1, len(trace)):
        if (trace[t - 1] ^ trace[t]) & SCK:
            if trace[t] & CS:
                raise ValueError("SCK changed outside the frame")
            (rises if trace[t] & SCK else falls).append(t)
    if len(rises) != PULSES or len(falls) != PULSES or any(
            b - a != PERIOD for a, b in zip(rises, rises[1:])):
        raise ValueError("unexpected SCK count or period")
    high = falls[0] - rises[0]
    if high <= 0 or any(b - a != high for a, b in zip(rises, falls)):
        raise ValueError("inconsistent high widths")
    # Equality satisfies the minimum. Avoid rounding nanoseconds at the limit.
    return high, "PASS" if high * 1_000_000_000 >= MIN_NS * HZ else "VIOLATION"


def measure(glob, image, slot, trace):
    m = refmodel.Model()
    for bank, words, write in [(0, glob, m.write_global), (1, image, m.write_engine)]:
        for addr, word in enumerate(words):
            if not write(addr, word):
                raise RuntimeError(f"write refused at bank {bank}, address {addr}")
        if not m.set_crc(bank, refasm.crc16(words)):
            raise RuntimeError(f"CRC refused for bank {bank}")
    if not m.run():
        raise RuntimeError("RUN refused")
    for pins in trace:
        m.step(pins, 0)
    if m.ref.state != "running" or m.ref.sticky["VERDICT_OVF"]:
        raise RuntimeError("Referee stopped or verdict FIFO overflowed")
    m.stats_latch(slot)
    return {"pass": m.stats_read(0), "cant_tell": m.stats_read(2),
            "violation": m.stats_read(1), "poisoned": m.stats_read(5), "lost": m.ref.lost}


def guaranteed(ns, rule):
    """Interval part of the certificate, conditional on its bus and event assumptions."""
    for outcome in ("pass", "violation"):
        span = rule[outcome + "_ns"]
        if span and span[0] <= ns and (span[1] is None or ns <= span[1]):
            return outcome.upper()
    return None


def check(row):
    wrong = "violation" if row["oracle"] == "PASS" else "pass"
    if row[wrong]:
        raise RuntimeError(f"wrong decisive verdict: {row}")
    if row["lost"] or row["poisoned"] or row["pass"] + row["cant_tell"] + row["violation"] != PULSES:
        raise RuntimeError(f"incomplete or tainted run: {row}")
    if row["guaranteed"] and row[row["guaranteed"].lower()] != PULSES:
        raise RuntimeError(f"certificate region missed: {row}")


def sweep():
    # Compile once and use exactly the same image for each fresh RUN. Read
    # counters only, so FIFO drain bandwidth cannot change the experiment.
    program = contract.Program(contract.Contract(SPI.read_text(), clock_hz=HZ),
                               report="none", words=refasm.program_words(0))
    cert = program.cert
    rule = next(r for r in cert["rules"] if r["rule"] == "tCH")
    if rule["kind"] != "min" or rule["limit"] != f"{MIN_NS}ns" or not rule["judged"]:
        raise ValueError("expected the SPI tCH minimum of 250 ns")
    # The generic three-event spacing test is conservative for alternating
    # edges. Starting empty, even a queued fall finishes before the next
    # rise if max(high, rise cost) + fall cost fits in one period.
    costs = cert["cycles_per_event"]
    glob, image = refasm.global_image({}), program.asmb.image(program.words)
    rows = []
    for requested in range(8, 23):
        trace = stimulus(requested)
        high, truth = oracle(trace)
        if high != requested:
            raise ValueError("stimulus does not match requested duty cycle")
        if max(high, costs["SCK rise"]) + costs["SCK fall"] > PERIOD:
            raise RuntimeError("cannot establish that each rise/fall pair clears in one period")
        ns = high * 1e9 / HZ
        row = {"high_cycles": high, "low_cycles": PERIOD - high,
               "high_ns": round(ns, 3), "low_ns": round((PERIOD - high) * 1e9 / HZ, 3),
               "oracle": truth, "guaranteed": guaranteed(ns, rule),
               **measure(glob, image, program.idx["tCH"], trace)}
        check(row)
        rows.append(row)
    return {"contract": "contracts/spi.yaml", "rule": "tCH", "minimum_ns": MIN_NS,
            "clock_hz": HZ, "period_cycles": PERIOD, "pulses": PULSES, "mosi": 0,
            "report": "none", "certificate": {
                "pass_ns": rule["pass_ns"], "violation_ns": rule["violation_ns"],
                "clear_ns": rule["clear_ns"], "short_ns": cert["short_ns"],
                "bus": cert["bus"], "cycles_per_event": costs, "words": cert["words"]},
            "rows": rows}


def main():
    result = sweep()
    cert = result["certificate"]
    lo, hi = cert["violation_ns"]
    print(f"SPI tCH >= {MIN_NS} ns | {PULSES} pulses | {PERIOD} clocks per period at {HZ / 1e6:g} MHz")
    print(f"Certificate under declared conditions: VIOLATION {lo}..{hi} ns, PASS >= {cert['pass_ns'][0]} ns")
    print("A dash means no guaranteed decision. Counts apply to tCH only. LOST covers all triggers.")
    print(" high/low   high ns    low ns   PASS  CAN'T TELL  VIOLATION  LOST  poisoned  oracle     guaranteed")
    for r in result["rows"]:
        print(f"  {r['high_cycles']:2}/{r['low_cycles']:<2}   {r['high_ns']:9.3f} {r['low_ns']:9.3f}"
              f" {r['pass']:6} {r['cant_tell']:10} {r['violation']:10} {r['lost']:5} {r['poisoned']:9}"
              f"  {r['oracle']:<10} {r['guaranteed'] or '-'}")
    RESULT.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
