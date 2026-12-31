# SPDX-License-Identifier: Apache-2.0
"""Cross-check the final packed image at the default catalog operating point."""
from fractions import Fraction as Q
from functools import cache
import subprocess
import sys

from source_bounds import check_source
from check_bounds import HERE, literal

ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from contract import Contract, Program


@cache
def log_interval(x):
    """Rational enclosure of log(x) via 2 atanh((x-1)/(x+1))."""
    if x <= 0:
        raise ValueError(x)
    z = (x-1)/(x+1)
    # Bound the tail by replacing every remaining denominator by the first.
    n = 40
    value = 2 * sum(z**i / i for i in range(1, 2*n, 2))
    err = 2 * abs(z)**(2*n+1) / ((2*n+1)*(1-z*z))
    return value-err, value+err


def cycles(text, hz):
    scale = {"ns": 10**9, "us": 10**6, "ms": 1000}
    return Q(text[:-2]) * hz / scale[text[-2:]]


def check_endpoint(c, spec, hull):
    """Independently enclose the ideal full-slew offsets, including zero."""
    line, direction, level = spec.split()
    hz = Q(c.clock)
    low, high = hull
    if not low <= 0 <= high:
        raise ValueError(f"{spec} excludes fast edges")
    for edge in (["rise", "fall"] if direction == "any" else [direction]):
        shape, *params = c.edges[line][edge].split()
        if shape == "scope":
            duration = cycles(params[0], hz)
        elif shape == "rc":
            tau = Q(params[0]) * Q(params[1]) * hz
            duration = tau * Q(8473, 10000)
        else:
            raise ValueError(shape)
        # Reflect falling voltage, so both edges increase in this coordinate.
        levels = {"first": [30], "last": [70], "any": [30, 70],
                  "30": [30 if edge == "rise" else 70],
                  "70": [70 if edge == "rise" else 30]}
        for percent in levels[level]:
            ref = Q(percent, 100)
            for field in ("vil", "vih"):
                v = Q(str(c.bus[field]))
                if edge == "fall":
                    v = 1-v
                logs = log_interval((1-ref)/(1-v))
                endpoints = [duration*x/y for x in logs for y in log_interval(Q(7, 3))]
                if shape == "scope":
                    endpoints.append(duration*(v-ref)*Q(5, 2))
                else:
                    endpoints.extend(tau*x for x in logs)
                if min(endpoints) < low or max(endpoints) > high:
                    raise ValueError(f"{c.name} {spec} {edge} {field}: hull too small")


def certificate(p, i, image):
    a, c = p.asmb, p.c
    kind, n, start, stop = a.bound_ends[i]
    sl, sh = a.end_range(start)
    el, eh = a.end_range(stop)
    check_endpoint(c, start, (sl, sh))
    check_endpoint(c, stop, (el, eh))
    sk = cycles(c.bus["skew"], Q(c.clock))
    ppm = Q(str(c.bus["ppm"])) / 10**6
    if not 0 <= ppm < 1 or sk < 0:
        raise ValueError("outside proof assumptions")
    # Compute the extremal clock-adjusted thresholds directly, without derive_guard.
    corners = [n] + [(n+16*d)*(1+eps) for d in (el-sh-sk, eh-sl+sk)
                     for eps in (-ppm, ppm)]
    lo = min(corners) // 1
    hi = -((-max(corners)) // 1)
    width = hi-lo
    if not -524288 <= lo < 524288 or not 0 <= width <= 1023:
        raise ValueError("unrepresentable bound accepted")
    expected = [(lo >> 4) & 65535, (lo & 15)*4096 + (kind == "max")*1024 + width]
    j = p.size + i*2
    if image[j:j+2] != expected:
        raise ArithmeticError(f"{c.name} slot {i}: {image[j:j+2]} != {expected}")
    args = " ".join(map(literal, [n, 16*sl, 16*sh, 16*el, 16*eh, 16*sk, ppm]))
    return f"example : compileBound {args} = some ({lo % 1048576}, {width}) := by decide +kernel"


def main():
    files = sorted((ROOT / "contracts").glob("*.yaml"))
    tests, conditions, mutations = [], 0, 0
    for path in files:
        p = Program(Contract(path.read_text()))
        if p.refused:
            raise ValueError(f"{path}: catalog rules refused: {p.refused}")
        check_source(path.read_text(), p)
        a = p.asmb
        image = a.image(p.words)
        if set(a.bound_ends) != set(range(len(p.rules)+len(p.cond_idx))):
            raise ValueError(f"{path}: missing or extra derived bounds")
        conditions += len(p.cond_idx)
        for i in sorted(a.bound_ends):
            tests.append(certificate(p, i, image))
            j = p.size + 2*i
            top, low = image[j:j+2]
            width = low & 1023
            changes = [(top, low ^ 1024)]  # min/max
            if width:
                changes.append((top, low-1))  # high inward
                bits = ((top << 4) | (low >> 12)) + 1
                changes.append(((bits >> 4) & 65535,
                                ((bits & 15) << 12) | ((low-1) & 4095)))  # low inward
            for change in changes:
                mutant = image.copy()
                mutant[j:j+2] = change
                try:
                    certificate(p, i, mutant)
                except ArithmeticError:
                    mutations += 1
                else:
                    raise ValueError(f"undetected field mutation at {i}")
    if not tests or not mutations:
        raise ValueError("empty certificate or mutation run")
    source = "\n".join(["import Referee.Bridge", "open Referee", *tests])
    subprocess.run(["lake", "env", "lean", "--stdin"], cwd=HERE,
                   input=source, text=True, check=True)
    print(f"{len(files)} contracts, {len(tests)} bounds ({conditions} conditions), "
          f"{mutations} field mutations rejected")


if __name__ == "__main__":
    main()
