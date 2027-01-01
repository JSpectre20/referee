#!/usr/bin/env python3
"""Power from switching activity: the split, the SRAM share and what the activity covers.

    power_report.py --netlist-json <json> --liberty <lib> --out <dir> [--inputs inputs.json]
                    [--scenario NAME] <power.tcl output dir> [...]

Each directory is one power.tcl run (one corner, one VCD). For each it reports:
  - annotation coverage: of the pins OpenSTA counts in report_activity_annotation,
    how many took their activity from the VCD, how many from defaults or
    propagation, and the unannotated ones (listed, up to 200);
  - totals (internal, switching, leakage) by OpenSTA's groups, and with no VCD (the
    flow's vectorless premise) for comparison;
  - the split by design block (netgraph.assign_blocks: flip-flops by RTL name, the
    SRAM macros, the clock tree, and the combinational logic by the nearest
    flip-flop or macro it feeds: an approximation, stated as such);
  - the SRAM macros' share, and the ten largest instances.
The activity premise (which scenario, how many cycles, which corner) is the
caller's to state; it is written into summary.json as given. Nothing here is
measured on silicon. Exit 0, or 2 on an error (an unreadable report included:
a power number is never produced from a report this script could not read).
"""
import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netgraph import Liberty, Netlist, assign_blocks  # noqa: E402

NUM = r"(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)"


def parse_groups(text):
    rows = {}
    for m in re.finditer(rf"^(\w+)\s+{NUM}\s+{NUM}\s+{NUM}\s+{NUM}\s+{NUM}%?\s*$", text, re.M):
        rows[m.group(1)] = {"internal_W": float(m.group(2)), "switching_W": float(m.group(3)),
                            "leakage_W": float(m.group(4)), "total_W": float(m.group(5))}
    if "Total" not in rows:
        raise ValueError("no Total row in the power report")
    return rows


def parse_instances(text):
    out = {}
    for m in re.finditer(rf"^\s*{NUM}\s+{NUM}\s+{NUM}\s+{NUM}\s+(\S+)\s*$", text, re.M):
        out[m.group(5)] = [float(m.group(i)) for i in range(1, 5)]
    if not out:
        raise ValueError("no instance rows in the per-instance power report")
    return out


def parse_activity(text):
    counts = {}
    for m in re.finditer(r"^\s*([A-Za-z][\w ]*?)\s+(\d+)\s*$", text, re.M):
        counts[m.group(1).strip()] = int(m.group(2))
    unannotated = re.findall(r"^\s*(\S+/\S+|\S+)\s*$", text.split("nannotated", 1)[-1], re.M)[:200] \
        if "nannotated" in text else []
    return counts, unannotated


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--netlist-json", required=True)
    ap.add_argument("--liberty", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--inputs")
    ap.add_argument("--scenario", default="unnamed")
    ap.add_argument("--versions")
    ap.add_argument("dirs", nargs="+")
    a = ap.parse_args(argv[1:])
    import cdc
    nl = Netlist(json.load(open(a.netlist_json)), Liberty(open(a.liberty).read()))
    blocks = assign_blocks(nl, cdc.block)
    summary = {"scenario": a.scenario, "runs": {},
               "characterize_run": {"run_id": os.environ.get("GITHUB_RUN_ID"), "commit": os.environ.get("GITHUB_SHA")},
               "image": os.environ.get("LIBRELANE_IMAGE"),
               "assumptions": [
                   "activity from one VCD window of a gate-level simulation (the scenario named); other windows differ",
                   "timing setup as sta.tcl (reconstructed base.sdc, nominal SPEF); power from the liberty models",
                   "unannotated pins take OpenSTA's default activity; they are counted and listed",
                   "the split of combinational cells by block is an approximation (nearest flip-flop or macro fed)",
                   "no silicon: every number is a prediction of the PDK's models"]}
    md = [f"# Power from switching activity: scenario {a.scenario}\n"]
    for d in a.dirs:
        corner = open(os.path.join(d, "corner.txt")).read().strip() if os.path.exists(os.path.join(d, "corner.txt")) else d
        groups = parse_groups(open(os.path.join(d, "power.rpt")).read())
        vless = parse_groups(open(os.path.join(d, "vectorless.rpt")).read())
        inst = parse_instances(open(os.path.join(d, "power_instances.rpt")).read())
        counts, unann = parse_activity(open(os.path.join(d, "activity.rpt")).read())
        if not (counts.get("vcd") or counts.get("VCD")):
            raise ValueError(f"{d}/activity.rpt: no VCD annotation count read; coverage must be reported, not skipped")
        total = groups["Total"]["total_W"]
        by_block = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])
        missing = 0
        for i, v in inst.items():
            b = blocks.get(i)
            if b is None:
                missing += 1
                b = "not in the netlist JSON"
            for k in range(4):
                by_block[b][k] += v[k]
        sram = sum(v[3] for i, v in inst.items() if nl.kind.get(i) == "sram")
        vcd = counts.get("vcd") or counts.get("VCD")
        allc = sum(counts.values()) or None
        r = {"groups_W": groups, "vectorless_groups_W": vless,
             "by_block_W": {b: dict(zip(("internal", "switching", "leakage", "total"), v))
                            for b, v in sorted(by_block.items(), key=lambda x: -x[1][3])},
             "sram_total_W": sram, "sram_share": sram / total if total else None,
             "instances_reported": len(inst), "instances_not_in_netlist_json": missing,
             "activity_counts": counts,
             "annotation_coverage": (vcd / allc) if vcd is not None and allc else None,
             "unannotated_first_200": unann,
             "top10": sorted(((i, v[3]) for i, v in inst.items()), key=lambda x: -x[1])[:10],
             "block_split_note": "combinational cells are assigned to the nearest flip-flop or macro they feed"}
        summary["runs"][corner] = r
        md.append(f"## {corner}\n")
        md.append(f"Total {total * 1e3:.4f} mW (vectorless: {vless['Total']['total_W'] * 1e3:.4f} mW). "
                  f"SRAM macros {sram * 1e3:.4f} mW ({100 * sram / total:.1f}%). "
                  f"Annotation: {counts} (coverage {r['annotation_coverage']}).\n")
        md.append("| Block | Internal (mW) | Switching (mW) | Leakage (mW) | Total (mW) |")
        md.append("|---|---|---|---|---|")
        for b, v in r["by_block_W"].items():
            md.append(f"| {b} | {v['internal'] * 1e3:.4f} | {v['switching'] * 1e3:.4f} | {v['leakage'] * 1e3:.6f} | {v['total'] * 1e3:.4f} |")
    if a.inputs:
        summary["inputs"] = json.load(open(a.inputs))
    if a.versions:
        summary["tools"] = open(a.versions).read().strip().splitlines()
    os.makedirs(a.out, exist_ok=True)
    json.dump(summary, open(os.path.join(a.out, "power_summary.json"), "w"), indent=1)
    open(os.path.join(a.out, "power.md"), "w").write("\n".join(md) + "\n")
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
