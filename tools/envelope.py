#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Show a timing contract's operating envelope, optionally recompiling other bus settings.

    python3 tools/envelope.py contracts/spi.yaml --edge-ns 10 --split
    python3 tools/envelope.py contracts/uart.yaml --bit-rate 57600
    python3 tools/envelope.py --catalog --json > docs/results/envelope.json

The compiler owns all interval and execution bounds. The gaps between certain intervals
are *unpromised*, not a prediction of the verdict at any particular sampling phase.
"""

import argparse
import json
from copy import copy
from decimal import Decimal, InvalidOperation
from pathlib import Path

import contract as C

ROOT = Path(__file__).resolve().parents[1]


def gaps(row):
    """Complement of the certificate's closed spans on nonnegative time, in ns.

    Finite endpoints are excluded. A missing lower endpoint includes zero.
    A missing upper endpoint means unbounded. Refused rules have no verdict path.
    """
    spans = sorted(s for s in (row["pass_ns"], row["violation_ns"]) if s is not None)
    result, prev = [], None
    for lo, hi in spans:
        if lo > (prev or 0):
            result.append([prev, lo])
        if hi is None:
            return result
        prev = hi
    return result + [[prev, None]]


def envelope(prog):
    """Keep the compiler fields intact. Add only presentation and resource accounting."""
    cert = prog.cert
    rows = []
    for rule, row in zip(prog.c.rules, cert["rules"], strict=True):
        entry = dict(row, start=rule.frm.end(), end=rule.to.end(),
                     while_levels=[f"{ln} {'high' if lv else 'low'}" for ln, lv in rule.levels],
                     when=[k.text for k in rule.conds])
        if row["judged"]:
            entry["unpromised_ns"] = gaps(row)
        elif "beyond the chip's range" in row["why"]:
            entry["beyond_range"] = True
        rows.append(entry)
    result = dict(cert, rules=rows, edges=prog.c.edges, const=prog.c.const,
                  guard_cycles=C.U, stale_cycles=C.FRESH, stale_lower_cycles=C.M_SPAN,
                  condition_age_cycles=C.M_SPAN - 8, bound_capacity=C.asm_v1.BOUNDS,
                  min_pad_ns=prog.ns(4.5),
                  free_words={str(size): size - cert["words"] for size in (512, 112)})
    if "event_cycles" in cert:
        result["three_event_cycles"] = 2 * cert["event_cycles"]
    return result


def scenarios(text, *, clock_ppm=None, skew_ns=None, edge_ns=None, bit_rate=None, split=False):
    """Recompile every case, keeping the line order and all original conditions on a split."""
    def compile_case(case):
        try:
            return envelope(C.Program(case))
        except C.ContractError as exc:
            # Even an over-budget contract can have useful single-rule passes.
            if not split:
                raise
            return {"compile_error": str(exc)}

    c = C.Contract(text)
    reports = {"original": compile_case(c)}
    if any(x is not None for x in (clock_ppm, skew_ns, edge_ns, bit_rate)):
        c = C.Contract(text)
        if clock_ppm is not None:
            c.bus["ppm"] = clock_ppm
        if skew_ns is not None:
            c.bus["skew"] = f"{skew_ns}ns"
        if edge_ns is not None:
            c.edges = {ln: dict.fromkeys(("rise", "fall"), f"scope {edge_ns}ns") for ln in c.lines}
        if bit_rate is not None:
            if "BIT" not in c.const:
                raise C.ContractError("--bit-rate requires a BIT constant in the contract")
            c.const["BIT"] = f"1s/{bit_rate}"
        reports["modified"] = compile_case(c)
    if split:
        for rule in c.rules:
            part = copy(c)
            part.rules = [rule]
            reports[f"separate pass: {rule.name}"] = compile_case(part)
    return reports


def catalog():
    return {p.stem: scenarios(p.read_text())["original"]
            for p in sorted((ROOT / "contracts").glob("*.yaml"))}


def certain(span, possible):
    if not possible:
        return "impossible"
    if span is None:
        return "possible, never guaranteed"
    lo, hi = span
    return f"certain from {lo} ns" if hi is None else f"certain in [{lo}, {hi}] ns"


def gap_text(lo, hi):
    if lo is None:
        return "all nonnegative times" if hi is None else f"[0, {hi})"
    return f"({lo}, {hi if hi is not None else 'infinity'})"


def render(c):
    if "compile_error" in c:
        return "  Cannot compile this pass: " + c["compile_error"]
    free = ", ".join(f"{n} free of {size}" if n >= 0 else f"{-n} over {size}"
                     for size, n in c["free_words"].items())
    bus = ", ".join(f"{k}={v}" for k, v in c["bus"].items())
    out = [f"Source contract: {c['contract']}", f"  {c['clock_hz']} Hz, {bus}",
           f"  {c['words']} words ({free}), {c['bounds_used']}/{c['bound_capacity']} bounds"]
    for ln, edges in c["edges"].items():
        out.append(f"  CH{c['lines'][ln]} {ln}: rise {edges['rise']}, fall {edges['fall']}")
    if c["const"]:
        out.append("  constants " + ", ".join(f"{k}={v}" for k, v in c["const"].items()))
    for r in c["rules"]:
        out.append(f"\n  {r['rule']}  {r['start']} -> {r['end']}  {r['kind']} {r['limit']}  at {r['at']}")
        if not r["judged"]:
            tag = "beyond_range" if r.get("beyond_range") else "not judged"
            out.append(f"    {tag}: {r['why']}")
            continue
        if r["while_levels"]:
            out.append("    while " + ", ".join(r["while_levels"]))
        out.extend(f"    when {k}" for k in r["when"])
        out.append("    PASS " + certain(r["pass_ns"], r["can_pass"]))
        out.append("    VIOLATION " + certain(r["violation_ns"], r["can_violate"]))
        bands = ", ".join(gap_text(*g) for g in r["unpromised_ns"])
        if bands:
            out.append(f"    No guarantee (CAN'T TELL or a skip possible), ns: {bands}")
        if r["short_why"]:
            out.append(f"    Short intervals: {r['short_why']}")
        out.extend(f"    needs {need}" for need in r["needs"])
        if r["clear_ns"] is not None:
            out.append(f"    needs other lines clear within {r['clear_ns']} ns of {r['at']}")
    if "event_cycles" not in c:
        return "\n".join(out + ["  No active rule. The program halts."])
    out += [
        "\n  Conditional on the declared bus. Thresholds rounded to 0.1 ns. Possible does not mean certain.",
        f"  Guard {c['guard_cycles']} clocks. Pad levels at least {c['min_pad_ns']} ns. A single-sample",
        "  pulse can silence a line until RUN. All named edges must occur since RUN for a guarantee.",
        f"  Adjacent levels must exceed {max(c['short_ns'].values())} ns. For each condition the later edge",
        f"  must be at most {c['condition_age_cycles']} clocks old. Respect each rule's conditions and clearance.",
        f"  Stale at {c['stale_cycles']} clocks ({c['stale_cycles'] * 1e6 / c['clock_hz']:.2f} us nominal).",
        f"  A stale-to-fresh comparison may still establish a lower bound of {c['stale_lower_cycles']} clocks.",
        "  Idle alone never fires a rule. No stuck-level watchdog.",
        f"  Worst service {c['event_cycles']} clocks/event ({c['event_ns']} ns nominal). Two queue slots.",
        f"  Equal spacing of >= {c['event_cycles']} sampled clocks suffices. More generally, no LOST if",
        f"  every sliding triple of armed events spans >= {c['three_event_cycles']} sampled clocks.",
        "  A closer pair is allowed. Outside this promise check LOST (255 saturates) and VERDICT_OVF separately.",
        "  Handler costs in clocks: " + ", ".join(f"{k} {v}" for k, v in c["cycles_per_event"].items())]
    for s in c["speed"]:
        result = "keeps up" if s["keeps_up"] else "loss possible in a sustained burst"
        out.append(f"  {s['line']} alone at its limits: {s['limit_ns']} ns per high + low, "
                   f"needs {s['needs_ns']} ns, {result}")
    return "\n".join(out)


def nonnegative(value):
    try:
        x = Decimal(value)
    except InvalidOperation:
        raise argparse.ArgumentTypeError("expected a number") from None
    if not x.is_finite() or x < 0 or abs(x.adjusted()) > 12:
        raise argparse.ArgumentTypeError("use zero or a physical value between 1e-12 and 1e12")
    return format(x, "f")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("contract", nargs="?", type=Path)
    ap.add_argument("--catalog", action="store_true", help="all shipped contracts, original settings only")
    ap.add_argument("--clock-ppm", type=nonnegative, help="absolute clock tolerance in ppm")
    ap.add_argument("--skew-ns", type=nonnegative, help="maximum inter-pin skew")
    ap.add_argument("--edge-ns", type=nonnegative, help="replace all rise/fall declarations by scope times")
    ap.add_argument("--bit-rate", type=int, help="replace an existing BIT constant with 1 s / RATE")
    ap.add_argument("--split", action="store_true", help="also compile each rule alone with the selected bus")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    opts = {k: getattr(args, k) for k in ("clock_ppm", "skew_ns", "edge_ns", "bit_rate", "split")}
    if args.clock_ppm is not None and Decimal(args.clock_ppm) >= 1_000_000:
        ap.error("clock tolerance must be below 1000000 ppm")
    if args.bit_rate is not None and args.bit_rate <= 0:
        ap.error("bit rate must be positive")
    if args.catalog and (args.contract or any(opts.values())):
        ap.error("--catalog cannot be combined with a path or scenario options")
    if not args.catalog and not args.contract:
        ap.error("supply a contract or --catalog")
    try:
        reports = catalog() if args.catalog else scenarios(args.contract.read_text(), **opts)
    except (OSError, C.ContractError, ValueError, ArithmeticError) as e:
        ap.error(str(e))
    if args.json:
        print(json.dumps(reports, indent=2))
    else:
        for name, report in reports.items():
            print(f"[{name}]\n{render(report)}")
    if any("compile_error" in r for r in reports.values()):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
