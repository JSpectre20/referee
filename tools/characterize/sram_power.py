#!/usr/bin/env python3
"""What one SRAM access costs, from the macro's own liberty files, and what reading
every cycle costs at the chip's clock.

    sram_power.py <clock MHz> <macro .lib> [<macro .lib> ...]

For each liberty file (one corner) it reads the A_CLK pin's internal_power groups
(energy per rising clock edge, by the state of A_MEN / A_WEN / A_REN) and the cell
leakage, and prints, per macro: the energy of a read, of a write, of an idle edge
(enabled, no read or write) and of a disabled edge, and the power of reading on
every cycle at <clock MHz>. The netlist ties A_MEN and A_REN high on both macros
(placement.py, docs/characterization.md), so each macro reads on every clock edge
whatever its engine does. This is a prediction from the liberty model, not a
measurement; the VCD-based power job is the measurement of the whole chip.
Writes JSON to stdout.
"""
import json
import re
import sys


def a_clk_energy(text):
    m = re.search(r"\bpin\s*\(\s*\"?A_CLK\"?\s*\)\s*\{", text)
    if not m:
        raise ValueError("no pin A_CLK")
    depth, i = 1, m.end()
    while depth:
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        i += 1
    body = text[m.end():i]
    out = {}
    for g in re.finditer(r"internal_power\s*\(\s*\)\s*\{\s*when\s*:\s*\"([^\"]+)\"\s*;(.*?)\n\t\}", body, re.S):
        cond = re.sub(r"\s+", "", g.group(1))
        rise = re.search(r"rise_power\s*\(\s*\"?scalar\"?\s*\)\s*\{\s*values\s*\(\s*\"?([-\d.eE]+)", g.group(2))
        fall = re.search(r"fall_power\s*\(\s*\"?scalar\"?\s*\)\s*\{\s*values\s*\(\s*\"?([-\d.eE]+)", g.group(2))
        out[cond] = (float(rise.group(1)) if rise else 0.0) + (float(fall.group(1)) if fall else 0.0)
    if not out:
        raise ValueError("no internal_power groups on A_CLK")
    return out


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 2
    mhz = float(argv[1])
    res = {"clock_MHz": mhz, "premise": "A_MEN and A_REN tied high: one read per clock edge per macro",
           "corners": {}}
    for f in argv[2:]:
        text = open(f).read()
        unit = re.search(r"internal_power\s+unit\s*:\s*\"([^\"]+)\"", text)
        if not unit or not unit.group(1).startswith("1e-12"):
            raise ValueError(f"{f}: internal power unit is not pJ per toggle ({unit and unit.group(1)})")
        e = a_clk_energy(text)
        read = e.get("A_MEN&!A_WEN&A_REN")
        write = e.get("A_MEN&A_WEN&!A_REN")
        idle = e.get("A_MEN&!A_WEN&!A_REN")
        off = e.get("!A_MEN&!A_WEN&!A_REN")
        leak = re.search(r"(?<![\w])cell_leakage_power\s*:\s*([-\d.eE]+)", text)
        lu = re.search(r"leakage_power_unit\s*:\s*\"1(\w+)\"", text)
        scale = {"nW": 1e-9, "uW": 1e-6, "pW": 1e-12, "mW": 1e-3}[lu.group(1)] if lu else None
        res["corners"][f.rsplit("/", 1)[-1]] = {
            "energy_pJ_per_edge": e, "read_pJ": read, "write_pJ": write, "enabled_idle_pJ": idle,
            "disabled_pJ": off, "leakage_W": float(leak.group(1)) * scale if leak and scale else None,
            "reading_every_cycle_mW_per_macro": None if read is None else read * mhz * 1e-6 * 1e3,
            "reading_every_cycle_mW_both_macros": None if read is None else 2 * read * mhz * 1e-6 * 1e3}
    json.dump(res, sys.stdout, indent=1)
    print()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except Exception as e:
        print(f"sram_power.py: error: {e!r}")
        sys.exit(2)
