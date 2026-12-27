#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The page's chip against the repository's own simulator: Icarus Verilog, src/*.v and IHP's SRAM model.

    python3 demo/test/icarus.py [scenario ...]     together, in one go
    python3 demo/test/icarus.py all               all of them, six simulators side by side

Runs a full load over the serial port and one or more protocols on the simulated chip of the page (the same C++ as the
WebAssembly), writes down every input pin of every clock cycle from reset on, plays that into Icarus, and compares every
output in every cycle: uo_out, uio_oe, and uio_out wherever the chip drives the pad. (test/test.py runs the chip tests in the same simulator.)"""

import json
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parent
sys.path.insert(0, str(HERE / "tools"))
import scenarios  # noqa: E402
from chip import Chip  # noqa: E402

OUT = HERE / "build"


class Recorded(Chip):
    """Every cycle since reset, kept in pieces (the trace buffer holds half a million)."""

    def __init__(self):
        self.all = []
        super().__init__()

    def ask(self, *b):
        if not self.all:
            self.all = [[]]
            self.L.trace_start(1)
        if self.L.trace_len() > 300_000:
            self.cut()
        return super().ask(*b)

    def cut(self):
        self.L.trace_stop()
        self.all.append(self.trace())
        self.L.trace_start(1)


def record(ids):
    chip = Recorded()
    specs = {s["id"]: s for s in scenarios.specs()}
    for i in ids:
        x = scenarios.Scenario(chip, specs[i])
        chip.L.target(*([1, *specs[i]["target"]] if specs[i].get("target") else [0, 0, 0, 0]))
        do = x.do
        x.do = lambda *a, do=do: chip.cut() if a[0] == "trace" else do(*a)  # (its own trace mark would drop what was recorded)
        x.s = {**x.s, "check": lambda x: None}
        stop = chip.L.trace_stop
        try:
            chip.L.trace_stop = lambda: None
            x.run()
        finally:
            chip.L.trace_stop = stop
    chip.cut()
    return [w for part in chip.all for w in part]


def main(ids):
    t = time.time()
    words = record(ids)
    stim = OUT / f"stim-{ids[0]}.hex"
    stim.write_text("".join(f"{w:08x}\n" for w in words))
    exe = OUT / f"replay-{ids[0]}.vvp"
    rtl = [ROOT / "src" / f"{n}.v" for n in ("project", "uart_rx", "uart_tx", "host_port", "engine_sys", "engine", "edge_ts", "snapshot", "verdict", "pmem")]
    models = [ROOT / "test/models" / n for n in ("RM_IHPSG13_1P_512x16_c2_bm_bist.v", "RM_IHPSG13_1P_core_behavioral_bm_bist.v")]
    subprocess.run(["iverilog", "-g2012", "-DSIM", "-DFUNCTIONAL", "-s", "tb_replay", "-o", exe, HERE / "test/tb_replay.v", *rtl, *models], check=True)
    out = subprocess.run(["vvp", exe, f"+stim={stim}"], capture_output=True, text=True, check=True).stdout
    out = next((x for x in out.splitlines() if "differ" in x), out[-300:])
    ok = out.endswith(" 0 differ") and out.startswith(f"{len(words)} cycles")
    print(f"{' '.join(ids)}: {out} ({time.time() - t:.0f} s){'' if ok else '  FAILED'}")
    return ok


def everything():
    size = {s["id"]: s["expect"]["cycles"] + 250_000 for s in json.loads((OUT / "data.json").read_text())["scenarios"]}
    groups = [[] for _ in range(6)]
    for i in sorted(size, key=size.get, reverse=True):
        min(groups, key=lambda g: sum(size[q] for q in g)).append(i)
    runs = [subprocess.Popen([sys.executable, __file__, *g], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) for g in groups]
    out = [(r.communicate()[0], r.returncode) for r in runs]
    print("".join(o for o, _ in out), end="")
    n = [sum(int(m) for o, _ in out for m in re.findall(rf"(\d+) {w}", o)) for w in ("cycles", "driven pads", "differ")]
    good = all(code == 0 for _, code in out) and n[2] == 0 and len(size) == 25
    print(f"{len(size)} runs, {n[0]:,} cycles, {n[1]:,} driven pads, {n[2]} differ" + ("" if good else "  FAILED"))
    return good


if __name__ == "__main__":
    if sys.argv[1:] == ["all"]:
        sys.exit(not everything())
    sys.exit(not main(sys.argv[1:] or ["uart"]))
