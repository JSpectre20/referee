#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Judge a logic analyser's recording of a real bus with a contract.

    python3 tools/capture.py contracts/i2c_fast.yaml recording.sr SDA=SDA SCL=SCL

Reads a sigrok session file (.sr), replays its edges to the chip's reference model, which runs the
program made from the contract, and prints how many intervals of each rule got PASS, VIOLATION and
CAN'T TELL. The last column is what a plain counter would report on the same edges: every interval that
measures short (or long) is a violation.

WHAT A RECORDING CAN SAY. The analyser samples too: an edge lies anywhere in the sample before it shows,
so every interval is known to one sample only (125 ns at 8 MHz). That sample goes into the contract's
guard band (its `skew`), next to the chip's own uncertainty. A coarse recording therefore gets more
CAN'T TELL, not more verdicts. The times are those at the analyser's input threshold: how fast the real
edges were, and what the levels were, a digital recording does not say. Rise and fall times of the
contract's bus are left out for that reason.

Gaps longer than 300 us are shortened to 300 us (for the chip both are "long ago": its range is 273 us),
and only the first --cycles clock cycles are judged: the model takes about a minute for two million."""

import argparse
import configparser
import re
import sys
import zipfile
from fractions import Fraction
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "spike")]
import asm_v1  # noqa: E402
import contract  # noqa: E402
from model_v1 import Model  # noqa: E402

F = contract.CLOCK
LONG = Fraction(300, 10**6)
STALE = 270e-6  # (the longest limit that can be judged; also what keeps the shortened gaps harmless)
UNIT = {"": 1, "k": 1e3, "M": 1e6, "G": 1e9}


class CaptureError(Exception):
    pass


def load(path, want):
    """-> (sample rate, {contract line: [(time in seconds, level)]}): each line's level at the start and
    every change after it. want: {contract line: the recording's channel name}. Times are exact fractions:
    32 samples at 8 MHz are 4000 ns, not a hair less (with floats a plain counter saw 239 cycles in some of
    them, not 240, and called them violations)."""
    with zipfile.ZipFile(path) as z:
        meta = configparser.ConfigParser(strict=False, interpolation=None)
        meta.read_string(z.read("metadata").decode())
        dev = meta["device 1"]
        m = re.match(r"([\d.]+)\s*([kMG]?)Hz", dev.get("samplerate", ""))
        if not m:
            raise CaptureError("no sample rate in the recording")
        rate, unit = float(m[1]) * UNIT[m[2]], int(dev.get("unitsize", "1"))
        names = {dev[k]: int(k[5:]) - 1 for k in dev if re.fullmatch(r"probe\d+", k)}
        parts = [i.filename for i in z.infolist() if re.match(r"logic-1(-\d+)?$", i.filename)]
        raw = b"".join(z.read(p) for p in sorted(parts, key=lambda s: int((re.findall(r"\d+$", s) or [0])[0])))
    out = {}
    for line, name in want.items():
        if name not in names:
            raise CaptureError(f"no channel {name!r} in the recording; it has {', '.join(names)}")
        byte, bit = divmod(names[name], 8)
        bits = raw[byte::unit].translate(bytes(i >> bit & 1 for i in range(256)))
        edges, k = [], 0
        while k != -1 and k < len(bits):
            edges.append((Fraction(k, round(rate)), bits[k]))
            k = bits.find(1 - bits[k], k)
        out[line] = edges
    return rate, out


def program(path, rate, const=None):
    """The contract at `path`, for a recording at `rate` samples per second."""
    d = yaml.safe_load(Path(path).read_text())
    skew = re.fullmatch(r"([\d.]+)ns", str(d["bus"]["skew"]))
    if not skew:
        raise CaptureError("the contract's skew must be given in ns")
    d["bus"]["skew"] = f"{float(skew[1]) + 1e9 / rate:.3f}ns"
    d["lines"] = {ln: {"rise": "scope 1ns", "fall": "scope 1ns"} for ln in d["lines"]}
    d["bus"].pop("tsp", None)
    d["const"] = {**(d.get("const") or {}), **(const or {})}
    if rate < 2e6:
        raise CaptureError(f"{rate / 1e6:g} MHz: one sample of this recording is {1e9 / rate:.0f} ns, too coarse to judge")
    prog = contract.Program(contract.Contract(yaml.safe_dump(d, sort_keys=False)))
    for r in prog.c.rules:
        if prog.asmb.cycles(r.time) > STALE * F:
            raise CaptureError(f"rule {r.name}: limits above {STALE * 1e6:.0f} us cannot be judged on a recording")
    return prog


def replay(lines, cycles):
    """Edges in seconds -> ([[(time in cycles, level)] per line], length): long gaps shortened, cut at
    `cycles` (and the last partial gap dropped)."""
    times = sorted({t for es in lines.values() for t, _ in es})
    new, at = {}, Fraction(20, 10**6)
    for prev, t in zip([times[0]] + times, times):
        at += min(t - prev, LONG)
        new[t] = at * int(F)
    out = [[(new[t], lv) for t, lv in es if new[t] < cycles] for es in lines.values()]
    return out, min(cycles, int(at * int(F))) + 400


def waves(lines, n):
    out = []
    for es in lines:
        w, k, lv = bytearray(n), 0, es[0][1]
        starts = [(int(t) + 1, v) for t, v in es]
        for c in range(n):
            while k < len(starts) and starts[k][0] <= c:
                lv, k = starts[k][1], k + 1
            w[c] = lv
        out.append(w)
    return out


def judge(prog, wave):
    """-> ([(rule, measured cycles, verdict, cycle it came out)], events lost)"""
    a = asm_v1.Assembler(F, prog.size)  # (the same program, with every JUDGE also reporting what it measured)
    img, g = a.image(a.assemble(re.sub(r"judge (\d+)( |$)", r"judge \1, raw\2", prog.asm, flags=re.M))), asm_v1.global_image({})
    md = Model(words=prog.size, depth=2)
    for i, w in enumerate(g):
        md.write_global(i, w)
    for i, w in enumerate(img):
        md.write_engine(i, w)
    md.set_crc(0, asm_v1.crc16(g))
    md.set_crc(1, asm_v1.crc16(img))
    assert md.run()
    used = sum(1 << (4 + k) for k in range(len(wave)))
    idle = 0xF0 & ~used | sum(w[0] << (4 + k) for k, w in enumerate(wave))
    for _ in range(prog.size + 120):
        md.step(idle, 0)
    name, out, head = {i: n for n, i in prog.idx.items()}, [], None
    for c in range(len(wave[0])):
        md.step(0xF0 & ~used | sum(w[c] << (4 + k) for k, w in enumerate(wave)), 0)
        v = md.verdict_pop()
        if v is not None and head is None:
            head = v
        elif v is not None:
            out.append((name[head >> 4 & 15], v - 0x10000 if v & 0x8000 else v, ["CANT", "PASS", "VIOL"][head >> 14], c))
            head = None
    assert not md.sticky["VERDICT_OVF"]
    return out, md.lost


def table(prog, verdicts):
    """-> {rule: {PASS, VIOL, CANT, counter}}; counter: the violations a plain counter would report."""
    out = {r.name: dict(PASS=0, VIOL=0, CANT=0, counter=0) for r in prog.rules}
    for r in prog.rules:
        limit = prog.asmb.cycles(r.time)
        for n, m, v, _ in verdicts:
            if n == r.name:
                out[n][v] += 1
                # (m = 2^13: "at least that long", not a measurement; m = 0 with CAN'T TELL: no interval)
                out[n]["counter"] += m not in (0, contract.M_SPAN) and (m < limit if r.kind == "min" else m > limit)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("contract", type=Path)
    ap.add_argument("recording", type=Path)
    ap.add_argument("lines", nargs="+", help="LINE=CHANNEL: the contract's line and the recording's channel name")
    ap.add_argument("--cycles", type=int, default=1_000_000, help="how much to judge, in 60 MHz clock cycles")
    ap.add_argument("--const", action="append", default=[], help="NAME=VALUE: a constant of the contract (BIT=1s/57600)")
    args = ap.parse_args(argv)
    try:
        want = dict(p.split("=", 1) for p in args.lines)
        rate, lines = load(args.recording, want)
        prog = program(args.contract, rate, dict(p.split("=", 1) for p in args.const))
        if list(lines) != prog.c.lines:
            raise CaptureError(f"give every line of the contract, in its order: {' '.join(prog.c.lines)}")
        edges, n = replay(lines, args.cycles)
        verdicts, lost = judge(prog, waves(edges, n))
    except (CaptureError, contract.ContractError) as e:
        sys.exit(f"{args.recording}: {e}")
    print(f"{args.recording.name}: {rate / 1e6:g} MHz (every time is known to {1e9 / rate:.4g} ns), {n / F * 1e3:.1f} ms judged, "
          f"{prog.c.name}")
    counts = table(prog, verdicts)
    for r in prog.c.rules:
        if r.name in counts:
            k = counts[r.name]
            print(f"  {r.name:8} {r.kind} {r.time:>8}   PASS {k['PASS']:6}   VIOLATION {k['VIOL']:5}   CAN'T TELL {k['CANT']:5}"
                  f"   (a plain counter: {k['counter']} violations)")
        else:
            print(f"  {r.name:8} {r.kind} {r.time:>8}   not judged: {prog.refused[r.name]}")
    if lost:
        print(f"  {lost}{' or more' if lost == 255 else ''} events came too fast and were lost (not judged)")


if __name__ == "__main__":
    main()
