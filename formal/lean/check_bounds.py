# SPDX-License-Identifier: Apache-2.0
"""Ask Lean to check sampled assembler outputs against compileBound."""
from fractions import Fraction
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from spike.asm_v1 import Assembler, AsmError


def literal(x):
    q = Fraction(x)
    return f"({q.numerator}/{q.denominator})"


def cases():
    for ppm, skew in [(0, 0), (50, 3), (5000, 40), (100, 600)]:
        for limit in [0, 101, 1300, 600000]:
            for kind, start, stop in [
                ("min", "A rise first", "B fall last"),
                ("max", "B fall 30", "A rise 70"),
                ("min", "A any any", "B any first"),
            ]:
                a = Assembler(60_000_000)
                src = f""".bus ppm {ppm}, skew {skew}ns, vil 0.24, vih 0.61
.line A, 0, rise rc 2200 1e-10, fall scope 20ns
.line B, 1, rise scope 60ns, fall scope 10ns
.bound 0, {kind}, {limit}ns, {start}, {stop}
nop"""
                try:
                    words = a.assemble(src)
                except AsmError as exc:
                    if "too wide" not in str(exc) and "out of range" not in str(exc):
                        raise
                    expected = "none"
                else:
                    image = a.image(words)
                    first, second = image[a.engine_words:a.engine_words + 2]
                    bits = (first << 4) | (second >> 12)
                    width, mode = second & 1023, (second >> 10) & 3
                    if mode != int(kind == "max"):
                        raise ValueError(src)
                    expected = f"some ({bits}, {width})"
                # Offset ranges are inputs, not outputs verified by this check.
                times = [Fraction(limit * 3, 50), *a.end_range(start),
                         *a.end_range(stop), Fraction(skew * 3, 50)]
                args = " ".join(map(literal, [*(16*x for x in times), Fraction(ppm, 10**6)]))
                yield f"example : compileBound {args} = {expected} := by decide +kernel"


if __name__ == "__main__":
    tests = list(cases())
    rejected = sum("= none" in case for case in tests)
    if not 0 < rejected < len(tests):
        raise ValueError("need both accepted and refused bounds")
    source = "\n".join(["import Referee.Bridge", "open Referee", *tests])
    subprocess.run(["lake", "env", "lean", "--stdin"], cwd=HERE,
                   input=source, text=True, check=True)
    print(f"Checked {len(tests)} cases including {rejected} refusals")
