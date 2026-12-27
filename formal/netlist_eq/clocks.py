#!/usr/bin/env python3
"""Structural check of the netlist's clocks and asynchronous resets.

The equivalence proof (run.sh) turns every flip-flop into a register of one
implicit clock, so it cannot see a flip-flop clocked by anything but the chip's
clock, or an asynchronous reset that is not tied off. This check closes that
gap on the netlist itself, after Yosys has read it with the cells' liberty
functions, flattened it and folded constants (buffers and tie cells gone):

  - every cell other than a plain logic gate ($_AND_, $_OR_, $_XOR_, $_NOT_
    and the like) is a positive-edge D flip-flop ($_DFF_P_, or $_DFF_P??_
    with an asynchronous reset or set) or one of the SRAM macros; anything else
    (a latch, a negative edge, an enable or synchronous-reset flip-flop type,
    a memory) is reported;
  - its clock is the top-level port clk;
  - its asynchronous reset / set, if it has one, is the constant that keeps it
    inactive;
  - each SRAM macro's A_CLK is clk;
  - the number of flip-flops equals the number of instances, in the netlist
    text, of every sequential cell of the library (cells with an ff, latch or
    statetable group in the liberty file): nothing was dropped or added on the
    way.

    clocks.py <ff.json> <netlist.v> <stdcell.lib>
        exit 0 if all hold, 1 if not (the reasons, then '<n> problems'), 2 on
        any error (a crash included: never 1)
<ff.json> is written by run.sh: every cell of the flattened netlist except the
plain logic gates and the $scopeinfo cells flatten leaves (names only),
and the wire clk (write_json -selected).
"""
import json
import re
import sys

SRAM = "RM_IHPSG13_1P_512x16_c2_bm_bist"


def sequential_cells(lib):
    """Names of the library's cells that hold state (ff / latch / statetable)."""
    names = set()
    parts = re.split(r"\n\s*cell\s*\(\s*\"?([\w]+)\"?\s*\)", lib)
    for name, body in zip(parts[1::2], parts[2::2]):
        if re.search(r"\b(ff|ff_bank|latch|latch_bank|statetable)\s*\(", body):
            names.add(name)
    return names


def short(name):
    """The netlist instance behind a Yosys-internal cell name, where there is one."""
    m = re.search(r"\\?([^\\.$]+)\.\$", name)
    return m.group(1) if m else name


def main():
    if len(sys.argv) != 4:
        print(__doc__)
        return 2
    with open(sys.argv[1]) as f:
        mods = json.load(f)["modules"]
    with open(sys.argv[2]) as f:
        text = f.read()
    with open(sys.argv[3]) as f:
        seq = sequential_cells(f.read())
    if not seq:
        print("clocks.py: no sequential cells found in the liberty file")
        return 2
    m = mods.get("tt_um_shreyansh_referee")
    if m is None or "clk" not in m["netnames"]:
        print("clocks.py: no top module or no clk in the dump")
        return 2
    clk = m["netnames"]["clk"]["bits"]
    bad, flops, srams = [], 0, 0
    for name, cell in m["cells"].items():
        t, con = cell["type"], cell["connections"]
        if t == SRAM:
            srams += 1
            if con.get("A_CLK") != clk:
                bad.append(f"{name}: SRAM A_CLK is {con.get('A_CLK')}, not clk {clk}")
            continue
        k = re.fullmatch(r"\$_DFF_P(?:([PN])([01]))?_", t)
        if not k:
            bad.append(f"{short(name)}: cell of type {t} (only positive-edge D flip-flops, SRAM macros and logic gates are allowed)")
            continue
        flops += 1
        if con.get("C") != clk:
            bad.append(f"{short(name)}: clocked by {con.get('C')}, not clk {clk}")
        if k.group(1):
            inactive = "0" if k.group(1) == "P" else "1"
            if con.get("R") != [inactive]:
                bad.append(f"{short(name)}: asynchronous reset/set is {con.get('R')}, not the constant {inactive}")
    insts = re.findall(r"^\s*(sg13cmos5l_\w+)\s+\S+\s*\(", text, re.M)
    in_text = sum(1 for c in insts if c in seq)
    if flops != in_text:
        bad.append(f"{flops} flip-flops after reading, {in_text} sequential library cells in the netlist")
    if srams != 2:
        bad.append(f"{srams} SRAM macros, expected 2")
    for b in bad[:20]:
        print("  " + b)
    if len(bad) > 20:
        print(f"  ... and {len(bad) - 20} more")
    print(f"{flops} flip-flops, {srams} SRAM macros, {len(bad)} problems")
    return 1 if bad else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException:  # a crash is an error (2), never a finding (1)
        import traceback
        traceback.print_exc()
        sys.exit(2)
