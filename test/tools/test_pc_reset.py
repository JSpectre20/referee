# SPDX-License-Identifier: Apache-2.0
"""Reset must reach the pc in a simulation that starts with every flip-flop at X.

In hardening run 47125009922 (3 December 2026) synthesis had folded the reset of four Player pc bits into
next-pc logic that reads the pc itself: 0 in silicon, but X for ever in the gate-level test. src/engine.v
computes the next pc on a kept net (pc_nxt) and only then applies reset / start (pc_clr), hold and issue.

Until the SRAM program memory this test checked that structure by name (the logic in front of each pc
flip-flop reaches only its pc_nxt bit, pc_clr, its own pc bit and the inputs of `issue`). Since the next pc
also drives the SRAM's address pins, synthesis restructures that logic and the names no longer line up,
although reset still decides every pc bit. So the test now checks the property itself, the way the
gate-level test sees it: it synthesizes an engine and evaluates the logic in front of every pc flip-flop
in three-valued logic (0, 1, X, with Verilog's gate semantics), with rst_n = 0 and EVERY other input and
every flip-flop at X. Each pc bit's next value must be 0. The gate-level test of the hardening run stays
the judge of the real netlist."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

SRC = Path(os.environ.get("PC_RESET_SRC", Path(__file__).resolve().parents[2] / "src"))
X = "x"


def _not(a):
    return X if a == X else 1 - a


def _and(*v):
    return 0 if 0 in v else (X if X in v else 1)


def _or(*v):
    return 1 if 1 in v else (X if X in v else 0)


def _xor(a, b):
    return X if X in (a, b) else a ^ b


def _mux(a, b, s):  # yosys $_MUX_: Y = S ? B : A
    if s == X:
        return a if a == b and a != X else X
    return b if s else a


GATES = {
    "$_BUF_": lambda p: p["A"],
    "$_NOT_": lambda p: _not(p["A"]),
    "$_AND_": lambda p: _and(p["A"], p["B"]),
    "$_NAND_": lambda p: _not(_and(p["A"], p["B"])),
    "$_OR_": lambda p: _or(p["A"], p["B"]),
    "$_NOR_": lambda p: _not(_or(p["A"], p["B"])),
    "$_XOR_": lambda p: _xor(p["A"], p["B"]),
    "$_XNOR_": lambda p: _not(_xor(p["A"], p["B"])),
    "$_ANDNOT_": lambda p: _and(p["A"], _not(p["B"])),
    "$_ORNOT_": lambda p: _or(p["A"], _not(p["B"])),
    "$_MUX_": lambda p: _mux(p["A"], p["B"], p["S"]),
    "$_AOI3_": lambda p: _not(_or(_and(p["A"], p["B"]), p["C"])),
    "$_OAI3_": lambda p: _not(_and(_or(p["A"], p["B"]), p["C"])),
    "$_AOI4_": lambda p: _not(_or(_and(p["A"], p["B"]), _and(p["C"], p["D"]))),
    "$_OAI4_": lambda p: _not(_and(_or(p["A"], p["B"]), _or(p["C"], p["D"]))),
}


def pc_next_in_reset(tmp_path, referee, words):
    """{pc bit: its flip-flop's next value with rst_n = 0 and everything else X}"""
    out = tmp_path / "engine.json"
    files = " ".join(str(f) for f in sorted(SRC.glob("*.v")))
    subprocess.run(["yosys", "-q", "-p",
                    f"read_verilog -sv {files}; chparam -set REFEREE {referee} -set PROG_WORDS {words} engine; "
                    f"synth -flatten -top engine; write_json {out}"], check=True, capture_output=True)
    mod = json.loads(out.read_text())["modules"]["engine"]
    nets = mod["netnames"]
    rst = nets["rst_n"]["bits"][0]
    gate, flop = {}, {}
    for cell in mod["cells"].values():
        con, typ = cell["connections"], cell["type"]
        if typ in GATES:
            gate[con["Y"][0]] = (typ, {p: b[0] for p, b in con.items() if p != "Y"})
        elif "Q" in con:
            flop[con["Q"][0]] = (typ, {p: b[0] for p, b in con.items() if p not in ("Q", "C")})
    memo = {}

    def val(b):
        if isinstance(b, str):  # a constant bit: "0", "1", "x", "z"
            return int(b) if b in ("0", "1") else X
        if b == rst:
            return 0
        if b not in memo:
            memo[b] = X  # a loop through gates only (none expected) stays X
            if b in gate:
                typ, ins = gate[b]
                memo[b] = GATES[typ]({p: val(x) for p, x in ins.items()})
        return memo[b]  # flip-flop outputs, other inputs and blackbox outputs: X

    result = {}
    for i, b in enumerate(nets["pc"]["bits"]):
        typ, ins = flop[b]
        assert typ == "$_DFF_P_", f"pc[{i}] is a {typ}: a plain D flip-flop is expected (reset in the logic)"
        result[i] = val(ins["D"])
    return result


@pytest.mark.skipif(shutil.which("yosys") is None, reason="needs yosys")
@pytest.mark.parametrize("referee, words", [(1, 512), (0, 512), (1, 112), (0, 96)])  # (512: SRAM step 2, a 9-bit pc)
def test_reset_decides_every_pc_bit_from_x(tmp_path, referee, words):
    nxt = pc_next_in_reset(tmp_path, referee, words)
    assert len(nxt) == (words - 1).bit_length()
    assert all(v == 0 for v in nxt.values()), f"pc bits not forced to 0 by reset from X: {nxt}"
