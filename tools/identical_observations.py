#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Two different SPI pulses with identical observations at 60 MHz."""

import hashlib
import json
from dataclasses import dataclass
from fractions import Fraction

import contract
import experiment_b as demo
import refasm

RESULT = demo.ROOT / "docs/results/identical_observations.json"
GRID = 8
LEAD = bytes([demo.SPARE | demo.CS | demo.MOSI]) * 850 + bytes([demo.SPARE]) * 100
TAIL = bytes([demo.SPARE]) * 100 + bytes([demo.SPARE | demo.CS]) * 220


@dataclass(frozen=True)
class Pulse:
    """Edge offsets in eighths of a clock from the start of each period."""

    rise: int
    fall: int

    @property
    def width_ns(self):
        return Fraction((self.fall - self.rise) * 10**9, GRID * demo.HZ)

    @property
    def truth(self):
        return "pass" if self.width_ns >= demo.MIN_NS else "violation"

    def samples(self):
        # A coincident edge in the phase sweep is applied just AFTER sampling.
        # None of the four named cases has an edge on a sampling tick.
        if not 0 <= self.rise < self.fall < GRID * demo.PERIOD:
            raise ValueError("edges outside one SCK period")
        return bytes(demo.SPARE | (demo.SCK if self.rise < GRID*t <= self.fall else 0)
                     for t in range(1, demo.PERIOD + 1))

    def stream(self):
        return LEAD + self.samples() * demo.PULSES + TAIL


CASES = {"A": Pulse(6, 122), "B": Pulse(2, 126),
         "short": Pulse(2, 74), "long": Pulse(2, 170)}
EXPECTED = {"A": "cant_tell", "B": "cant_tell", "short": "violation", "long": "pass"}


def compile_spi():
    p = contract.Program(contract.Contract(demo.SPI.read_text(), clock_hz=demo.HZ),
                         report="none", words=refasm.program_words(0))
    rule = next(r for r in p.cert["rules"] if r["rule"] == "tCH")
    if not rule["judged"] or rule["kind"] != "min" or rule["limit"] != f"{demo.MIN_NS}ns":
        raise ValueError("expected the SPI tCH minimum")
    return refasm.global_image({}), p.asmb.image(p.words), p.idx["tCH"]


def check_counts(counts, truth, expected):
    demo.check(dict(counts, oracle=truth.upper(), guaranteed=None))
    if counts[expected] != demo.PULSES:
        raise RuntimeError(f"expected {demo.PULSES} {expected} answers, got {counts}")


def high_samples(stream):
    # The binary baseline gets only the framed pin bytes.
    return sum(bool(byte & demo.SCK) for byte in stream) // demo.PULSES


def binary_errors(streams, truths, threshold):
    return sum(("pass" if high_samples(s) >= threshold else "violation") != truth
               for s, truth in zip(streams, truths))


def run():
    config = compile_spi()
    streams = {name: pulse.stream() for name, pulse in CASES.items()}
    pair = [streams["A"], streams["B"]]
    truths = [CASES[name].truth for name in ("A", "B")]
    if pair[0] != pair[1] or truths != ["violation", "pass"]:
        raise RuntimeError("expected identical streams and opposite truths")

    rows = {}
    for name, pulse in CASES.items():
        stream = streams[name]
        high = high_samples(stream)
        if stream != demo.stimulus(high):
            raise RuntimeError(f"{name} differs from the canonical framed stimulus")
        # measure uses a fresh model and rejects a halted engine or FIFO overflow.
        counts = demo.measure(*config, stream)
        check_counts(counts, pulse.truth, EXPECTED[name])
        rows[name] = {"rise_eighths": pulse.rise, "fall_eighths": pulse.fall,
                      "width_ns": str(pulse.width_ns), "truth": pulse.truth,
                      "high_samples": high, "sample_sha256": hashlib.sha256(stream).hexdigest(),
                      "counts": counts, "verdict_overflow": False}

    limit = Fraction(demo.MIN_NS * demo.HZ, 10**9)
    plain = binary_errors(pair, truths, limit)
    best = min(binary_errors(pair, truths, n) for n in range(demo.PERIOD + 2))
    if plain != 1 or best != 1:
        raise RuntimeError("a sample-only threshold cannot distinguish A and B")
    return {"contract": "contracts/spi.yaml", "rule": "tCH", "minimum_ns": demo.MIN_NS,
            "clock_hz": demo.HZ, "period_cycles": demo.PERIOD, "pulses": demo.PULSES,
            "bytes_per_stream": len(pair[0]), "cases": rows,
            "wrong_cases_on_pair": {"plain_counter": plain, "best_fixed_threshold": best}}


def main():
    result = run()
    print("SPI tCH   high ns   truth       samples   PASS  VIOLATION  CAN'T TELL  poisoned  lost")
    for name, row in result["cases"].items():
        c = row["counts"]
        print(f"{name:6} {float(Fraction(row['width_ns'])):10.3f}   {row['truth']:10}"
              f"{row['high_samples']:8} {c['pass']:7} {c['violation']:10} {c['cant_tell']:10}"
              f" {c['poisoned']:9} {c['lost']:5}")
    for method, errors in result["wrong_cases_on_pair"].items():
        print(f"{method} gets {errors} of 2 cases wrong on identical samples")
    RESULT.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
