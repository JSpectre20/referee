# SPDX-License-Identifier: Apache-2.0
"""Reset must reach the pc in a simulation that starts with every flip-flop at X.

In hardening run 47125009922 (3 December 2026) synthesis had folded the reset of four Player pc bits into
next-pc logic that reads the pc itself: 0 in silicon, but X for ever in the gate-level test. src/engine.v
now computes the next pc on a kept net (pc_nxt) and only then applies reset / start (pc_clr), hold and
issue. Synthesis stops at a kept net, so the logic in front of a pc flip-flop must reach nothing but its
own pc_nxt bit, pc_clr, its own pc bit and the inputs of `issue`. This test synthesizes an engine and
checks exactly that; the gate-level test of the hardening run stays the judge of the real netlist."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SRC = Path(os.environ.get("PC_RESET_SRC", Path(__file__).resolve().parents[2] / "src"))
PC_REG = re.compile(r"^(pc|pc_sel|g_bank\[\d+\]\.pc_[lh])$")
ISSUE_INPUTS = {"running", "wd_stall", "now", "DL"}


def pc_cones(tmp_path, referee, words):
    """{(register, bit): the named signals its D input depends on, up to flip-flops and the kept nets}"""
    out = tmp_path / "engine.json"
    files = " ".join(str(f) for f in sorted(SRC.glob("*.v")))
    subprocess.run(["yosys", "-q", "-p",
                    f"read_verilog -sv {files}; chparam -set REFEREE {referee} -set PROG_WORDS {words} engine; "
                    f"synth -flatten -top engine; write_json {out}"], check=True, capture_output=True)
    mod = json.loads(out.read_text())["modules"]["engine"]
    nets = mod["netnames"]
    driver, flop_d = {}, {}
    for cell in mod["cells"].values():
        dirs, con = cell["port_directions"], cell["connections"]
        if "Q" in con:
            flop_d[con["Q"][0]] = [b for p, bits in con.items() if dirs[p] == "input" and p != "C" for b in bits]
        else:
            for p, bits in con.items():
                if dirs[p] == "output":
                    driver[bits[0]] = [b for q, i in con.items() if dirs[q] == "input" for b in i]
    cut = {b: f"{n}[{i}]" for n in ("pc_nxt", "pc_clr") if n in nets for i, b in enumerate(nets[n]["bits"])}
    name = {}
    for n, v in sorted(nets.items(), key=lambda nv: nv[0].count(".")):  # the engine's own names first
        if not v.get("hide_name"):
            for i, b in enumerate(v["bits"]):
                name.setdefault(b, f"{n}[{i}]")
    cones = {}
    for n, v in nets.items():
        if PC_REG.match(n):
            for i, b in enumerate(v["bits"]):
                seen, todo, leaves = set(), list(flop_d[b]), set()
                while todo:
                    x = todo.pop()
                    if x in seen or isinstance(x, str):  # (a str is a constant)
                        continue
                    seen.add(x)
                    if x in cut:
                        leaves.add(cut[x])
                    elif x in driver:
                        todo += driver[x]
                    else:
                        leaves.add(name.get(x, f"net{x}"))
                cones[n, i] = leaves
    return cones


@pytest.mark.skipif(shutil.which("yosys") is None, reason="needs yosys")
@pytest.mark.parametrize("referee, words", [(1, 112), (0, 96)])
def test_reset_is_the_last_step_in_front_of_every_pc_flop(tmp_path, referee, words):
    cones = pc_cones(tmp_path, referee, words)
    assert len(cones) == 7 + 3 + 8 * (words // 16), sorted(cones)  # pc, pc_sel, two 4-bit copies per bank
    for (reg, i), leaves in cones.items():
        bit = i + 4 if reg == "pc_sel" else i
        own = {f"pc_nxt[{bit}]", "pc_clr[0]"}
        rest = {x for x in leaves - own if x.rsplit("[", 1)[0] not in ISSUE_INPUTS}
        assert own <= leaves, f"{reg}[{i}] does not go through pc_nxt and pc_clr: {sorted(leaves)[:8]}"
        # what is left is the hold path: this bit of the pc
        assert rest <= {f"pc[{bit}]"}, f"{reg}[{i}] also depends on {sorted(rest - {f'pc[{bit}]'})[:8]}"
