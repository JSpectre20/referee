# SPDX-License-Identifier: Apache-2.0
"""tools/characterize/cdc.py on small synthetic netlists: a clean one passes, and each planted
defect is reported by the check it belongs to (negative controls).

The netlists are generated here with the structure the RTL documents (synchronizers, judge
channel mux, UART RX, reset synchronizer) in a handful of cell types, described by a small
liberty file written here too (the same cell and pin names as the IHP library). Needs Yosys
(netlist_json.sh reads the netlist); skipped without it.
"""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools" / "characterize"

pytestmark = pytest.mark.skipif(shutil.which("yosys") is None, reason="needs yosys")

LIB = """
library (mini) {
  cell (sg13cmos5l_dfrbpq_1) {
    ff (IQ,IQN) { next_state : "D"; clocked_on : "CLK"; clear : "!RESET_B"; }
    pin (CLK) { direction : input; clock : true; }
    pin (D) { direction : input; }
    pin (RESET_B) { direction : input; }
    pin (Q) { direction : output; function : "IQ"; }
  }
  cell (sg13cmos5l_dlhq_1) {
    latch (IQ,IQN) { enable : "GATE"; data_in : "D"; }
    pin (D) { direction : input; }
    pin (GATE) { direction : input; }
    pin (Q) { direction : output; function : "IQ"; }
  }
  cell (sg13cmos5l_tiehi) { pin (L_HI) { direction : output; function : "1"; } }
  cell (sg13cmos5l_tielo) { pin (L_LO) { direction : output; function : "0"; } }
  cell (sg13cmos5l_buf_1) { pin (A) { direction : input; } pin (X) { direction : output; function : "A"; } }
  cell (sg13cmos5l_inv_1) { pin (A) { direction : input; } pin (Y) { direction : output; function : "!A"; } }
  cell (sg13cmos5l_and2_1) { pin (A) { direction : input; } pin (B) { direction : input; }
    pin (X) { direction : output; function : "(A*B)"; } }
  cell (sg13cmos5l_or2_1) { pin (A) { direction : input; } pin (B) { direction : input; }
    pin (X) { direction : output; function : "(A+B)"; } }
  cell (sg13cmos5l_xor2_1) { pin (A) { direction : input; } pin (B) { direction : input; }
    pin (X) { direction : output; function : "(A^B)"; } }
  cell (sg13cmos5l_odd) { pin (A) { direction : input; } pin (Z) { direction : output; } }
  cell (sg13cmos5l_mux2_1) { pin (A0) { direction : input; } pin (A1) { direction : input; }
    pin (S) { direction : input; } pin (X) { direction : output; function : "(!S*A0)+(S*A1)"; } }
}
"""


class Gen:
    """A flat netlist in the form LibreLane writes (escaped RTL names on flip-flop outputs)."""

    def __init__(self):
        self.wires, self.cells, self.n = [], [], 0

    def net(self, name=None):
        if name is None:
            self.n += 1
            name = f"_{self.n:05d}_"
        if name not in self.wires and not re.match(r"(ui_in|uio_in|uo_out|uio_out|uio_oe)\[|(clk|rst_n|ena)$", name):
            self.wires.append(name)
        return name

    def cell(self, typ, **pins):
        self.n += 1
        conn = ", ".join(f".{p}({v})" for p, v in pins.items())
        self.cells.append(f" {typ} _c{self.n}_ ({conn});")

    def g(self, typ, out="X", **ins):
        o = self.net()
        self.cell(typ, **ins, **{out: o})
        return o

    def tie(self, v):
        return self.g("sg13cmos5l_tiehi" if v else "sg13cmos5l_tielo", out="L_HI" if v else "L_LO")

    def ff(self, q, d, clk=None, reset_b=None):
        qn = self.net("\\" + q + " ")
        self.cell("sg13cmos5l_dfrbpq_1", CLK=clk or self.clk, D=d, RESET_B=reset_b or self.tie(1), Q=qn)
        return qn

    def text(self):
        ports = ("module tt_um_shreyansh_referee (clk, ena, rst_n, ui_in, uio_in, uio_oe, uio_out, uo_out);\n"
                 " input clk;\n input ena;\n input rst_n;\n input [7:0] ui_in;\n input [7:0] uio_in;\n"
                 " output [7:0] uio_oe;\n output [7:0] uio_out;\n output [7:0] uo_out;\n")
        return ports + "".join(f" wire {w};\n" for w in self.wires) + "\n".join(self.cells) + "\nendmodule\n"


def design(plant=None):
    """The documented structure; `plant` adds one defect."""
    g = Gen()
    g.clk = g.g("sg13cmos5l_buf_1", A="clk")
    rst_m = g.ff("rst_m", "rst_n")
    rst_s = g.ff("rst_s", rst_m)
    nrst = g.g("sg13cmos5l_inv_1", out="Y", A=rst_s)
    sync2 = []
    for i in range(12):
        pad = f"uio_in[{i}]" if i < 8 else f"ui_in[{i - 8}]"
        s1 = g.ff(f"u_sys.sync1[{i}]", g.tie(0) if plant == "missing_first_stage" and i == 5
                  else g.g("sg13cmos5l_and2_1", A=pad, B=rst_s))
        sync2.append(g.ff(f"u_sys.sync2[{i}]", g.g("sg13cmos5l_and2_1", A=s1, B=rst_s)))
    lvl = []
    for p in range(4):
        src = [g.ff(f"u_sys.g_mux[{p}].src[{b}]", g.tie(0)) for b in range(4)]
        if plant == "select_from_pad" and p == 0:
            src[0] = "ui_in[0]"
        # 8-way mux over uio_in[(s - 1) % 8], s = src[2:0], then src == 0 picks ui_in[4+p]
        layer = [f"uio_in[{(s - 1) % 8}]" for s in range(8)]
        if plant == "swapped_mux" and p == 0:
            layer[1], layer[2] = layer[2], layer[1]
        for b in range(3):
            layer = [g.g("sg13cmos5l_mux2_1", A0=layer[2 * k], A1=layer[2 * k + 1], S=src[b])
                     for k in range(len(layer) // 2)]
        anyb = g.g("sg13cmos5l_or2_1", A=g.g("sg13cmos5l_or2_1", A=src[0], B=src[1]),
                   B=g.g("sg13cmos5l_or2_1", A=src[2], B=src[3]))
        zero = g.g("sg13cmos5l_inv_1", out="Y", A=anyb)
        ch = g.g("sg13cmos5l_mux2_1", A0=layer[0], A1=f"ui_in[{4 + p}]", S=zero)
        if plant == "hazard" and p == 0:  # logically the same, but uio_in[5] can glitch it
            ch = g.g("sg13cmos5l_xor2_1", A=g.g("sg13cmos5l_xor2_1", A=ch, B="uio_in[5]"), B="uio_in[5]")
        d1 = g.g("sg13cmos5l_and2_1", A=ch, B=rst_s)
        s1 = g.ff(f"u_sys.u_edge.s1[{p}]", d1)
        if plant == "duplicate_s1" and p == 1:
            g.cell("sg13cmos5l_dfrbpq_1", CLK=g.clk, D=d1, RESET_B=g.tie(1), Q=g.net())
        s2 = g.ff(f"u_sys.et_level[{p}]", g.g("sg13cmos5l_and2_1", A=s1, B=rst_s))
        g.ff(f"u_sys.et_level3[{p}]", g.g("sg13cmos5l_and2_1", A=s2, B=rst_s))
        g.ff(f"missed[{p}]", g.g("sg13cmos5l_and2_1", A=g.g("sg13cmos5l_xor2_1", A=s1, B=s2), B=rst_s))
        lvl.append(s2)
    rx1 = g.ff("u_rx.s1", g.g("sg13cmos5l_or2_1", A="ui_in[3]", B=nrst))
    rx2 = g.ff("u_rx.s2", g.g("sg13cmos5l_or2_1", A=rx1, B=nrst))
    # an engine reads its inputs through a mux: engine input 0 and judge channel 0 meet (documented)
    sel = g.ff("u_sys.u_eng0.ir[0]", g.tie(0))
    g.ff("u_sys.u_eng0.pc[0]", g.g("sg13cmos5l_mux2_1", A0=sync2[0], A1=lvl[0], S=sel))
    g.ff("u_sys.u_eng0.g_snap.u_snap.ent[0]", g.g("sg13cmos5l_mux2_1", A0=lvl[0], A1=lvl[1], S=sel))
    for k in range(8):
        for port in ("uo_out", "uio_out", "uio_oe"):
            src = "ui_in[2]" if plant == "pad_to_output" and (port, k) == ("uo_out", 0) else g.tie(0)
            g.cell("sg13cmos5l_buf_1", A=src, X=f"{port}[{k}]")
    if plant == "pad_as_clock":
        g.ff("u_sys.u_eng0.clkd", sel, clk="ui_in[1]")
    if plant == "inverted_clock":
        g.ff("u_sys.u_eng0.negedge", sel, clk=g.g("sg13cmos5l_inv_1", out="Y", A=g.clk))
    if plant == "unknown_cell":
        g.cell("sg13cmos5l_odd", A=sel, Z=g.net())
    if plant == "extra_first_stage":
        g.ff("u_sys.u_eng0.foo", g.g("sg13cmos5l_buf_1", A="ui_in[1]"))
    if plant == "latch":
        g.cell("sg13cmos5l_dlhq_1", D=sync2[3], GATE=sel, Q=g.net())
    if plant == "extra_reader":
        g.ff("u_sys.u_eng0.bar", g.g("sg13cmos5l_and2_1", A="\\u_sys.sync1[2] ", B=rst_s))
    if plant == "gated_clock":
        g.ff("u_sys.u_eng0.baz", sel, clk=g.g("sg13cmos5l_and2_1", A=g.clk, B=sel))
    if plant == "async_reset":
        g.ff("u_sys.u_eng0.qux", sel, reset_b=sel)
    if plant == "uart_reconverge":
        g.ff("u_host.mix", g.g("sg13cmos5l_and2_1", A=rx2, B=sync2[11]))
    return g.text()


def run(tmp_path, plant):
    (tmp_path / "mini.lib").write_text(LIB)
    (tmp_path / "net.v").write_text(design(plant))
    subprocess.run([str(TOOLS / "netlist_json.sh"), str(tmp_path / "net.v"), str(tmp_path / "mini.lib"),
                    str(tmp_path / "net.json")], check=True)
    r = subprocess.run([sys.executable, str(TOOLS / "cdc.py"), str(tmp_path / "net.json"), str(tmp_path / "mini.lib"),
                        str(tmp_path / "out")], capture_output=True, text=True)
    assert r.returncode in (0, 1), r.stdout + r.stderr
    found = json.loads((tmp_path / "out" / "cdc.json").read_text())["findings"]
    return r.returncode, found


def test_clean(tmp_path):
    rc, found = run(tmp_path, None)
    assert (rc, found) == (0, [])
    out = json.loads((tmp_path / "out" / "cdc.json").read_text())
    assert out["pads"]["uio_in[3]"]["first_stage"] == ["u_sys.sync1[3]"] + [f"u_sys.u_edge.s1[{p}]" for p in range(4)]
    assert out["first_stage"]["u_sys.u_edge.s1[2]"]["ternary_cases"] == 33
    assert out["chains"]["u_sys.u_edge.s1[1]"] == ["u_sys.u_edge.s1[1]", "u_sys.u_edge.s2[1]", "u_sys.u_edge.s3[1]"]
    met = {(q["a"], q["b"]): q["status"] for q in out["reconvergence"]["uio_in[0]"] if q["meeting_pins"]}
    assert met == {("u_sys.sync1[0]", "u_sys.u_edge.s1[0]"): "documented",
                   ("u_sys.u_edge.s1[0]", "u_sys.u_edge.s1[1]"): "within the proof's model"}


@pytest.mark.parametrize("plant, check, text", [
    ("extra_first_stage", "pads", "ui_in[1] reaches the D input of u_sys.u_eng0.foo"),
    ("latch", "cells", "of kind 'latch'"),
    ("extra_reader", "readers", "u_sys.sync1[2] is read by u_sys.u_eng0.bar"),
    ("gated_clock", "clock", "a gated or generated clock"),
    ("async_reset", "resets", "asynchronous clear"),
    ("select_from_pad", "first stage", "u_sys.u_edge.s1[0]: D depends on ui_in[0]"),
    ("hazard", "first stage", "u_sys.u_edge.s1[0]: select"),
    ("uart_reconverge", "reconvergence", "and the RTL does not document it"),
    ("pad_to_output", "pads", "ui_in[2] reaches output uo_out[0] combinationally"),
    ("pad_as_clock", "pads", "(clock pin)"),
    ("pad_as_clock", "clock", "driven by the pad ui_in[1], not clk"),
    ("swapped_mux", "first stage", "u_sys.u_edge.s1[0]: select"),
    ("missing_first_stage", "pads", "the documented first-stage flop u_sys.sync1[5] is missing"),
    ("duplicate_s1", "pads", "which is not a documented first-stage flop"),
    ("inverted_clock", "clock", "clocked on the falling edge"),
    ("unknown_cell", "cells", "of kind 'unknown'"),
])
def test_planted(tmp_path, plant, check, text):
    rc, found = run(tmp_path, plant)
    assert rc == 1
    assert any(f["check"] == check and text in f["text"] for f in found), found
