#!/usr/bin/env python3
"""Where the hold-fix delay cells are in the logic, and what they protect.

    holdfix.py <netlist.json> <stdcell.lib> <stdcell.lef> <out dir>

The flow's timing repair inserts delay cells (sg13cmos5l_dlygate*) on paths whose
hold slack is short at the fast corner. For each delay cell this follows the
logic backward to the flip-flops, macros or pads that launch through it and
forward to the flip-flops, macros or pads it feeds, in one combinational stage,
and classifies it by that pair ("register -> register", "SRAM read data ->
register", "pad -> register", ...) and by the design block it serves
(netgraph.assign_blocks). Area comes from the standard-cell LEF. It also counts
the delay cells in a row on one net chain (a chain of n cells on a path is one
repair of about n cell delays).

This is the structural half of "why are 16% of the cell area hold fixes": which
paths they sit on. The timing half (the hold slack those paths would have
without them, the clock skew that causes it) needs the STA (sta.tcl's hold
reports at the fast corner) and is joined in docs/characterization.md when the
STA has run. Writes holdfix.json and holdfix.md. Exit 0, or 2 on an error.
"""
import json
import os
import re
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netgraph import Liberty, Netlist, assign_blocks  # noqa: E402
from placement import lef_sizes  # noqa: E402

DELAY = "sg13cmos5l_dlygate"


def kind_of(nl, end):
    inst, port = end
    if inst == "<in>":
        return "pad"
    if inst == "<out>":
        return "output pad"
    k = nl.kind.get(inst)
    if k == "sram":
        return "SRAM read data" if port.startswith("A_DOUT") else "SRAM input"
    if k == "ff":
        return "register"
    return k or "?"


def main(argv):
    if len(argv) != 5:
        print(__doc__)
        return 2
    import cdc
    lib = Liberty(open(argv[2]).read())
    nl = Netlist(json.load(open(argv[1])), lib)
    sizes = lef_sizes(open(argv[3]).read())
    blocks = assign_blocks(nl, cdc.block)
    delays = [i for i in nl.cells if nl.cells[i][0].startswith(DELAY)]
    area = lambda i: sizes[nl.cells[i][0]][0] * sizes[nl.cells[i][0]][1]
    std_area = sum(sizes[t][0] * sizes[t][1] for t, *_ in nl.cells.values() if t in sizes
                   and not t.startswith(("sg13cmos5l_fill", "sg13cmos5l_decap")))
    classes, by_block, types = Counter(), Counter(), Counter()
    class_area = Counter()
    per_end = defaultdict(int)
    one_to_one = 0
    for d in delays:
        t = nl.cells[d][0]
        types[t] += 1
        src, _ = nl.cone(nl.cells[d][1][lib.cells[t].inputs[0]][0])
        ends, _ = nl.forward(nl.outputs_of(d))
        skinds = sorted({kind_of(nl, s) if s[0] != "const" else "constant" for s in src})
        ekinds = sorted({kind_of(nl, e) for e in ends if nl.kind.get(e[0]) != "sink"})
        c = f"{' + '.join(skinds)} -> {' + '.join(ekinds)}"
        classes[c] += 1
        class_area[c] += area(d)
        by_block[blocks.get(d, "?")] += 1
        for e in ends:
            if nl.kind.get(e[0]) == "ff":
                per_end[e[0]] += 1
        real_ends = [e for e in ends if nl.kind.get(e[0]) != "sink"]
        one_to_one += len({i for i, _ in src}) == 1 and len(real_ends) == 1
    # chains: a delay cell whose only load is another delay cell
    chain_len = Counter()
    for d in delays:
        drv = nl.driver.get(nl.cells[d][1][lib.cells[nl.cells[d][0]].inputs[0]][0])
        if drv and drv[0] in nl.cells and nl.cells[drv[0]][0].startswith(DELAY):
            continue  # not the head of a chain
        n, cur = 1, d
        while True:
            loads = [i for i, _ in nl.loads.get(nl.outputs_of(cur)[0], []) if nl.kind.get(i) != "sink"]
            if len(loads) == 1 and loads[0] in nl.cells and nl.cells[loads[0]][0].startswith(DELAY):
                n += 1
                cur = loads[0]
            else:
                break
        chain_len[n] += 1
    total_area = sum(area(d) for d in delays)
    endc = Counter(per_end.values())
    out = {"delay_cells": len(delays), "types": dict(types), "area_um2": total_area,
           "stdcell_area_um2_without_fill": std_area, "share_of_stdcell_area": total_area / std_area,
           "by_path_class": {k: {"cells": v, "area_um2": class_area[k]} for k, v in classes.most_common()},
           "by_block": dict(by_block.most_common()),
           "chains_by_length": dict(sorted(chain_len.items())),
           "registers_protected": len(per_end),
           "one_source_one_endpoint": one_to_one,
           "registers_by_delay_cells_in_their_fan_in": dict(sorted(endc.items())),
           "note": "structure only; the hold slack these paths would have without the cells needs the STA"}
    os.makedirs(argv[4], exist_ok=True)
    json.dump(out, open(os.path.join(argv[4], "holdfix.json"), "w"), indent=1)
    L = ["# Hold-fix delay cells: which paths they are on\n",
         f"{len(delays)} delay cells, {total_area:,.0f} um^2 = {100 * total_area / std_area:.1f}% of the standard-cell "
         f"area without fillers ({std_area:,.0f} um^2). Types: {dict(types)}.\n",
         "| Launched by -> captured by | Cells | Area (um^2) |", "|---|---|---|"]
    for k, v in classes.most_common():
        L.append(f"| {k} | {v} | {class_area[k]:,.0f} |")
    L.append(f"\nBy block: {dict(by_block.most_common())}.\n")
    L.append(f"Chains (delay cells in a row): {dict(sorted(chain_len.items()))} (length: count).\n")
    L.append(f"Registers with a delay cell in their one-stage fan-in: {len(per_end)}. Delay cells between exactly "
             f"one launching and one capturing pin: {one_to_one} (a single short path each).\n")
    open(os.path.join(argv[4], "holdfix.md"), "w").write("\n".join(L) + "\n")
    print(f"{len(delays)} delay cells, {100 * total_area / std_area:.1f}% of the standard-cell area")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except SystemExit:
        raise
    except BaseException:
        import traceback
        traceback.print_exc()
        sys.exit(2)
