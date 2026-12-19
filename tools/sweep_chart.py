#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""docs/results/sweep.json (tools/sweep.py) -> docs/results/sweep.svg: for each judge and bus, the share of
right, wrong and CAN'T TELL answers over the distance of the true interval from the limit.

    python3 tools/sweep_chart.py docs/results/sweep.json docs/results/sweep.svg"""

import json
import sys
from pathlib import Path

INK, INK2, GRID, SURFACE = "#191919", "#666666", "#e7e7e7", "#ffffff"
FILL = {"right": "#e7e7e7", "cant": "#2a78d6", "wrong": "#dc3c3d"}
NAMES = {"referee": ("Referee", "three answers"), "counter": ("Counter", "PASS from the limit on"),
         "lenient": ("Lenient counter", "PASS from one tick below"), "strict": ("Strict counter", "PASS from one tick above")}
BUS = {"fast": "Fast edges (1 ns): sampling alone", "i2c": "I2C edges (2.2 kohm, 100 pF)"}
W, LEFT, TOP, PW, PH, GAPX, GAPY = 900, 170, 132, 335, 74, 30, 30
FONT = "font-family=\"system-ui, -apple-system, 'Segoe UI', sans-serif\""


def panel(res, judge, x0, y0):
    rows, n = res["rows"], res["trials"]
    step = rows[1]["x"] - rows[0]["x"]
    lo, hi = rows[0]["x"] - step / 2, rows[-1]["x"] + step / 2

    def px(x):
        return x0 + (x - lo) / (hi - lo) * PW
    out = [f'<rect x="{x0}" y="{y0}" width="{PW}" height="{PH}" fill="{FILL["right"]}"/>']
    base = [0.0] * len(rows)
    for what, k in (("wrong", 1), ("cant", 2)):  # stacked from the bottom; what is left is right
        top = [b + r[judge][k] / n for b, r in zip(base, rows)]
        if any(t > b for t, b in zip(top, base)):
            pts = []
            for r, t in zip(rows, top):
                pts += [(px(r["x"] - step / 2), t), (px(r["x"] + step / 2), t)]
            for r, b in zip(reversed(rows), reversed(base)):
                pts += [(px(r["x"] + step / 2), b), (px(r["x"] - step / 2), b)]
            d = " ".join(f"{x:.1f},{y0 + PH * (1 - v):.1f}" for x, v in pts)
            out.append(f'<polygon points="{d}" fill="{FILL[what]}"/>')
        base = top
    out.append(f'<line x1="{px(0):.1f}" x2="{px(0):.1f}" y1="{y0 - 4}" y2="{y0 + PH + 4}" stroke="{INK}" stroke-width="1"/>')
    s = res["summary"][judge]
    text = f"{s['wrong']:,} wrong" + (f", {s['cant_tell']:,} can't tell" if s["cant_tell"] else "") + f" of {s['trials']:,}"
    out.append(f'<text x="{x0}" y="{y0 - 8}" font-size="12" fill="{INK}">{text}</text>')
    return out, px


def main(src, dst):
    results = json.loads(Path(src).read_text())
    height = TOP + 4 * (PH + GAPY) + 46
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {height}" width="{W}" height="{height}" role="img" {FONT} '
           'aria-label="Share of right, wrong and cannot-tell answers near the limit, for the Referee and three counters, on two buses">',
           f'<rect width="{W}" height="{height}" fill="{SURFACE}"/>',
           f'<text x="20" y="30" font-size="17" font-weight="600" fill="{INK}">Near the limit every yes / no judge is sometimes wrong. The Referee says it can\'t tell.</text>',
           f'<text x="20" y="50" font-size="12.5" fill="{INK2}">Simulated: a {results[0]["limit_ns"]:g} ns minimum, the true interval moved across it in steps of 0.1 clock cycle, '
           f'{results[0]["trials"]} random trials each</text>']
    x = 20
    for what, label in (("right", "right"), ("cant", "CAN'T TELL"), ("wrong", "wrong")):
        out += [f'<rect x="{x}" y="64" width="12" height="12" rx="2" fill="{FILL[what]}"/>',
                f'<text x="{x + 18}" y="74.5" font-size="12.5" fill="{INK2}">{label}</text>']
        x += 40 + 8 * len(label)
    for col, res in enumerate(results):
        x0 = LEFT + col * (PW + GAPX)
        out.append(f'<text x="{x0}" y="{TOP - 28}" font-size="13" font-weight="600" fill="{INK}">{BUS[res["bus"]]}</text>')
        for row, judge in enumerate(NAMES):
            y0 = TOP + row * (PH + GAPY)
            marks, px = panel(res, judge, x0, y0)
            out += marks
            if col == 0:
                name, how = NAMES[judge]
                out += [f'<text x="20" y="{y0 + 30}" font-size="13" font-weight="600" fill="{INK}">{name}</text>',
                        f'<text x="20" y="{y0 + 47}" font-size="11" fill="{INK2}">{how}</text>']
        y = TOP + 4 * (PH + GAPY) - GAPY + 18
        edge = res["rows"][-1]["x"]
        for t in range(-20, 21, 1 if edge < 6 else 5):
            if abs(t) <= edge + 0.1:
                label = "limit" if t == 0 else f"{t:+d}".replace("-", "−")
                out.append(f'<text x="{px(t):.1f}" y="{y}" font-size="11" text-anchor="middle" fill="{INK2}">{label}</text>')
        out.append(f'<text x="{x0 + PW / 2}" y="{y + 19}" font-size="11.5" text-anchor="middle" fill="{INK2}">'
                   "true interval minus the limit, in clock cycles (16.7 ns)</text>")
    Path(dst).write_text("\n".join(out + ["</svg>"]) + "\n")


if __name__ == "__main__":
    main(*sys.argv[1:])
