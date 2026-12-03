# SPDX-License-Identifier: Apache-2.0
"""The address copies of the program read ports must really split the load.

src/engine.v keeps one copy of the fetch address per 16-word bank and instruction half, and one copy
of the readback address per bank, so that no register drives every bank's mux. Until 3 December 2026
only the NUMBER of kept flip-flops was checked. They were all there, but Yosys's memory_dff had moved
every bank onto one rebuilt address register: one copy drove ~400 loads, the others none. So this test
synthesizes an engine and counts, for every copy, the cells it drives."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SRC = Path(os.environ.get("FANOUT_SRC", Path(__file__).resolve().parents[2] / "src"))
COPY = re.compile(r"g_r?bank\[\d+\]\.(pc_l|pc_h|pc_q|ra_q)$")


def copy_loads(tmp_path, referee, words):
    """{copy name: loads per bit} in the flat gate-level netlist (generic cells)"""
    out = tmp_path / "engine.json"
    files = " ".join(str(f) for f in sorted(SRC.glob("*.v")))
    script = (f"read_verilog -sv {files}; chparam -set REFEREE {referee} -set PROG_WORDS {words} engine; "
              f"synth -flatten -top engine; write_json {out}")
    subprocess.run(["yosys", "-q", "-p", script], check=True, capture_output=True)
    mod = json.loads(out.read_text())["modules"]["engine"]
    uses = {}
    for cell in mod["cells"].values():
        for port, bits in cell["connections"].items():
            if cell["port_directions"][port] == "input":
                for b in bits:
                    uses[b] = uses.get(b, 0) + 1
    return {n: [uses.get(b, 0) for b in v["bits"]] for n, v in mod["netnames"].items() if COPY.search(n)}


@pytest.mark.skipif(shutil.which("yosys") is None, reason="needs yosys")
@pytest.mark.parametrize("referee, words", [(1, 112), (0, 96)])
def test_every_address_copy_drives_its_own_bank(tmp_path, referee, words):
    loads = copy_loads(tmp_path, referee, words)
    assert len(loads) == 3 * (words // 16), sorted(loads)  # pc_l, pc_h and ra_q per bank
    for name, per_bit in loads.items():
        assert min(per_bit) > 0, f"{name} drives nothing: {per_bit}"
        # one bank is 16 words x 16 bits: at most 8 mux2 x 16 bits on an address bit
        assert max(per_bit) <= 160, f"{name} drives more than its bank: {per_bit}"
