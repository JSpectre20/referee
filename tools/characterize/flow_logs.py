#!/usr/bin/env python3
"""Cross-checks against the flow's own run directory (build B's GDS_logs, fetched on
the GitHub runner by fetch_gds_logs.sh). Writes DERIVED reports only.

    flow_logs.py --logs <extracted dir> --sta <sta job artifact dir> --structure <structure artifact dir>
                 --art <tt_submission dir> --macro-lef <lef> --stdcell-lef <lef> --liberty <lib> --out <dir>

1. Constraints. The flow's SDC as its sign-off STA held it (the `resolved.sdc`
   report of each corner of the OpenROAD.STAPostPNR step, and final/sdc/*.sdc)
   against ours (sta.tcl's resolved.sdc, written by the same `write_sdc`), per
   corner, after normalisation (comments and blank lines dropped, whitespace
   collapsed, numbers printed to 6 significant digits). Every line found on one
   side only is listed. This is independent of the 1 ps comparison of slacks,
   which stays as it is.
2. The flow's own STA reports: the worst setup and hold path of each corner in
   its max.rpt / min.rpt (start, end, slack) against ours and against metrics.csv.
3. The placement, from the final DEF: exact positions of named instances. Per
   engine, the Manhattan distance from each SRAM signal pin to the cell driving
   it (inputs) or reading it (read data) and, through buffers, to the first logic
   cell; for each judged input pad, the distance from the pin to its first-stage
   flip-flop(s); where the hold-fix delay cells are, by block. And floorplan_def.png.
Exit 0; 2 on an error in the inputs (a section that cannot be computed is
recorded in flow_logs.json, the others still run).
"""
import argparse
import glob
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netgraph import SRAM, Liberty, Netlist, assign_blocks  # noqa: E402
from placement import lef_sizes, parse_lef, place, group_of, FILLERS, DELAY  # noqa: E402
import sta_report  # noqa: E402

NUM = re.compile(r"-?\d+\.\d+(?:[eE][-+]?\d+)?|-?\d+[eE][-+]?\d+")


def norm_sdc(text):
    out = []
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        line = NUM.sub(lambda m: f"{float(m.group(0)):.6g}", re.sub(r"\s+", " ", line))
        out.append(line)
    return out


def diff_sdc(flow, ours):
    fc, oc = Counter(flow), Counter(ours)
    return {"lines_flow": len(flow), "lines_ours": len(ours), "common": sum((fc & oc).values()),
            "only_flow": sorted((fc - oc).elements()), "only_ours": sorted((oc - fc).elements()),
            "identical": fc == oc}


def parse_def(path):
    text = open(path).read()
    units = float(re.search(r"UNITS\s+DISTANCE\s+MICRONS\s+(\d+)", text).group(1))
    comp = {}
    sec = re.search(r"^COMPONENTS\s+\d+\s*;(.*?)^END COMPONENTS", text, re.S | re.M).group(1)
    for m in re.finditer(r"-\s+(\S+)\s+(\S+)(.*?);", sec, re.S):
        pm = re.search(r"\+\s+(?:PLACED|FIXED|COVER)\s+\(\s*(-?\d+)\s+(-?\d+)\s*\)\s+(\S+)", m.group(3))
        if pm:
            comp[m.group(1).replace("\\", "")] = (m.group(2), int(pm.group(1)) / units, int(pm.group(2)) / units,
                                                  pm.group(3))
    return comp


def main(argv):
    ap = argparse.ArgumentParser()
    for k in ("logs", "sta", "structure", "art", "macro-lef", "stdcell-lef", "liberty", "out"):
        ap.add_argument("--" + k, required=True)
    a = ap.parse_args(argv[1:])
    os.makedirs(a.out, exist_ok=True)
    res = {"errors": []}
    md = ["# Cross-checks against the flow's own run directory (build B)\n"]

    def section(name, fn):
        try:
            res[name] = fn()
        except Exception as e:
            res["errors"].append(f"{name}: {e!r}")

    # 1. constraints
    def sdc():
        out = {}
        flows = {}
        for f in glob.glob(os.path.join(a.logs, "**", "*-openroad-stapostpnr", "*", "resolved.sdc"), recursive=True):
            flows[os.path.basename(os.path.dirname(f))] = f
        finals = glob.glob(os.path.join(a.logs, "**", "final", "sdc", "*.sdc"), recursive=True)
        if not flows and not finals:
            raise ValueError("no flow SDC found")
        for corner in sorted(set(flows) | {os.path.basename(d) for d in glob.glob(os.path.join(a.sta, "sta", "nom_*"))}):
            ours_f = os.path.join(a.sta, "sta", corner, "resolved.sdc")
            if corner in flows and os.path.exists(ours_f):
                out[corner] = diff_sdc(norm_sdc(open(flows[corner]).read()), norm_sdc(open(ours_f).read()))
            else:
                out[corner] = {"missing": [x for x, p in (("flow", flows.get(corner)), ("ours", ours_f))
                                           if not p or not os.path.exists(p)]}
        for f in finals:
            ours_f = os.path.join(a.sta, "sta", "nom_typ_1p20V_25C", "resolved.sdc")
            if os.path.exists(ours_f):
                out["final/sdc/" + os.path.basename(f)] = diff_sdc(norm_sdc(open(f).read()), norm_sdc(open(ours_f).read()))
        return out

    section("constraints", sdc)

    # 2. the flow's own STA reports
    def flow_sta():
        out = {}
        for d in sorted(glob.glob(os.path.join(a.logs, "**", "*-openroad-stapostpnr", "nom_*"), recursive=True)):
            corner = os.path.basename(d)
            row = {}
            for kind, f in (("setup", "max.rpt"), ("hold", "min.rpt")):
                p = os.path.join(d, f)
                if not os.path.exists(p):
                    continue
                text = open(p).read()
                blocks = text.split("Startpoint: ")
                first = "Startpoint: " + blocks[1] if len(blocks) > 1 else ""
                paths = sta_report.parse_paths(first)
                if paths:
                    row[kind] = {"start": paths[0]["start"], "end": paths[0]["end"], "slack": paths[0]["slack"]}
                ours = os.path.join(a.sta, "sta", corner, "setup.rpt" if kind == "setup" else "hold.rpt")
                if os.path.exists(ours):
                    op = sta_report.parse_paths(open(ours).read())
                    if op:
                        row[kind + "_ours"] = {"start": op[0]["start"], "end": op[0]["end"], "slack": op[0]["slack"]}
            out[corner] = row
        if not out:
            raise ValueError("no flow STA corner directories found")
        return out

    section("flow_sta", flow_sta)

    # 3. placement from the DEF
    def placement_def():
        defs = glob.glob(os.path.join(a.logs, "**", "final", "def", "*.def"), recursive=True)
        if len(defs) != 1:
            raise ValueError(f"{len(defs)} final DEF files")
        comp = parse_def(defs[0])
        sizes = lef_sizes(open(a.stdcell_lef).read())
        mac = parse_lef(open(a.macro_lef).read())
        sizes[SRAM] = mac["size"]
        blk = parse_lef(open(os.path.join(a.art, "tt_um_shreyansh_referee.lef")).read())
        lib = Liberty(open(a.liberty).read())
        nl = Netlist(json.load(open(os.path.join(a.structure, "netlist.json"))), lib)

        def centre(inst):
            t, x, y, o = comp[inst]
            w, h = sizes.get(t, (0, 0))
            if o in ("E", "W", "FE", "FW"):
                w, h = h, w
            return x + w / 2, y + h / 2

        missing = [i for i in nl.cells if i not in comp]
        out = {"def": os.path.basename(defs[0]), "components": len(comp),
               "netlist_instances_not_in_def": len(missing)}
        # SRAM pins
        sram = {}
        for m in sorted(i for i, k in nl.kind.items() if k == "sram"):
            t, mx, my, ori = comp[m]
            w, h = mac["size"]
            con = nl.cells[m][1]
            groups = defaultdict(list)
            for pin, rects in mac["pins"].items():
                bits = con.get(pin.split("[")[0], [])
                idx = int(pin.split("[")[1].rstrip("]")) if "[" in pin else 0
                if not rects or idx >= len(bits) or not isinstance(bits[idx], int) or nl.const_value(bits[idx]) is not None:
                    continue
                px = sum((r[1] + r[3]) / 2 for r in rects) / len(rects)
                py = sum((r[2] + r[4]) / 2 for r in rects) / len(rects)
                x, y = place((px, py), ori, (mx, my), (w, h))
                b = bits[idx]
                fwd = pin.startswith("A_DOUT")
                near, far = None, None
                cur = b
                for _ in range(20):  # through buffers to the first logic cell
                    if fwd:
                        loads = [i for i, _ in nl.loads.get(cur, []) if nl.kind.get(i) not in ("sink", None)]
                        if not loads:
                            break
                        inst = min(loads, key=lambda i: abs(centre(i)[0] - x) + abs(centre(i)[1] - y))
                    else:
                        d = nl.driver.get(cur)
                        if not d or d[0] == "<in>":
                            break
                        inst = d[0]
                    if near is None:
                        near = inst
                    far = inst
                    if nl.kind.get(inst) == "comb" and nl.buffer_like(inst) and (fwd and len(loads) == 1 or not fwd):
                        cur = nl.outputs_of(inst)[0] if fwd else nl.cells[inst][1][lib.cells[nl.cells[inst][0]].inputs[0]][0]
                        continue
                    break
                dist = lambda i: None if i is None else round(abs(centre(i)[0] - x) + abs(centre(i)[1] - y), 1)
                groups[group_of(pin)].append({"pin": pin, "to_first_cell_um": dist(near), "to_logic_um": dist(far)})
            sram[m] = {g: {"pins": len(v),
                           "to_first_cell_um_median": sorted(p["to_first_cell_um"] for p in v if p["to_first_cell_um"] is not None)[len(v) // 2],
                           "to_logic_um_median": sorted(p["to_logic_um"] for p in v if p["to_logic_um"] is not None)[len(v) // 2],
                           "to_logic_um_max": max(p["to_logic_um"] for p in v if p["to_logic_um"] is not None),
                           "pins_detail": v}
                       for g, v in sorted(groups.items()) if v}
        out["sram"] = sram
        # pads to first-stage flops
        pads = json.load(open(os.path.join(a.structure, "cdc", "pads.json")))
        pin_xy = {}
        for p, rects in blk["pins"].items():
            if rects:
                pin_xy[p] = (sum((r[1] + r[3]) / 2 for r in rects) / len(rects), sum((r[2] + r[4]) / 2 for r in rects) / len(rects))
        fs = {}
        for pad, fl in pads.items():
            for f in fl:
                if f["instance"] in comp and pad in pin_xy:
                    cx, cy = centre(f["instance"])
                    fs[f"{pad} -> {f['flop']}"] = {"flop_at_um": [round(cx, 1), round(cy, 1)],
                                                  "manhattan_um": round(abs(cx - pin_xy[pad][0]) + abs(cy - pin_xy[pad][1]), 1)}
        out["first_stage"] = fs
        # hold-fix cells by block and by third of the die
        import cdc
        blocks = assign_blocks(nl, cdc.block)
        dl = [i for i in nl.cells if nl.cells[i][0].startswith(DELAY) and i in comp]
        W = blk["size"][0]
        out["delay_cells"] = {"count": len(dl), "by_block": dict(Counter(blocks.get(i, "?") for i in dl).most_common()),
                              "by_third": dict(Counter(["left", "middle", "right"][min(2, int(3 * centre(i)[0] / W))]
                                                       for i in dl))}
        draw(comp, centre, nl, blocks, dl, fs, pin_xy, blk["size"], mac, os.path.join(a.out, "floorplan_def.png"))
        return out

    section("placement", placement_def)
    json.dump(res, open(os.path.join(a.out, "flow_logs.json"), "w"), indent=1, default=str)
    if "constraints" in res:
        md.append("## Constraints: the flow's SDC against ours (normalised lines)\n")
        md.append("| Corner / file | Identical | Common | Only in the flow's | Only in ours |")
        md.append("|---|---|---|---|---|")
        for k, v in res["constraints"].items():
            if "missing" in v:
                md.append(f"| {k} | missing: {v['missing']} | | | |")
            else:
                md.append(f"| {k} | {'yes' if v['identical'] else 'NO'} | {v['common']} | {len(v['only_flow'])} | {len(v['only_ours'])} |")
        for k, v in res["constraints"].items():
            for side in ("only_flow", "only_ours"):
                for line in v.get(side, [])[:40]:
                    md.append(f"- {k}, {side.replace('_', ' ')}: `{line}`")
    if "flow_sta" in res:
        md.append("\n## The flow's own worst paths against ours\n")
        for k, v in res["flow_sta"].items():
            md.append(f"- {k}: {json.dumps(v)}")
    if "placement" in res:
        p = res["placement"]
        md.append(f"\n## Placement from the final DEF ({p['components']} components)\n")
        md.append("| Macro | Pin group | Pins | Pin to first cell (median, um) | Pin to logic (median / max, um) |")
        md.append("|---|---|---|---|---|")
        for m, g in p["sram"].items():
            for k, v in g.items():
                md.append(f"| {m} | {k} | {v['pins']} | {v['to_first_cell_um_median']} | {v['to_logic_um_median']} / {v['to_logic_um_max']} |")
        md.append("\n| Pad -> first stage | Flop at (um) | Manhattan distance (um) |")
        md.append("|---|---|---|")
        for k, v in sorted(p["first_stage"].items()):
            md.append(f"| {k} | {v['flop_at_um']} | {v['manhattan_um']} |")
        md.append(f"\nHold-fix delay cells: {p['delay_cells']}\n")
    if res["errors"]:
        md.append("\n## Sections that could not be computed\n")
        md += [f"- {e}" for e in res["errors"]]
    open(os.path.join(a.out, "flow_logs.md"), "w").write("\n".join(md) + "\n")
    print(f"flow_logs.py: {len(res['errors'])} sections failed")
    return 0


def draw(comp, centre, nl, blocks, dl, fs, pin_xy, die, mac, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    fig, ax = plt.subplots(figsize=(16, 7.5), dpi=110)
    W, H = die
    cols = {}
    palette = ["#1b9e77", "#d95f02", "#7570b3", "#e7298a", "#66a61e", "#e6ab02", "#a6761d", "#666666"]
    top = [b for b, _ in Counter(blocks.get(i, "?") for i in dl).most_common(7)]
    for k, b in enumerate(top):
        cols[b] = palette[k]
    for b in top + ["other"]:
        pts = [centre(i) for i in dl if (blocks.get(i, "?") if blocks.get(i, "?") in top else "other") == b]
        ax.scatter([p[0] for p in pts], [p[1] for p in pts], s=2, c=cols.get(b, "#bbbbbb"), label=f"delay cells: {b} ({len(pts)})")
    for m in (i for i, k in nl.kind.items() if k == "sram"):
        t, x, y, o = comp[m]
        w, h = mac["size"]
        ax.add_patch(Rectangle((x, y), w, h, fc="#1b9e77", alpha=0.25, ec="#1b9e77"))
        ax.text(x + w / 2, y + h / 2, m, ha="center", fontsize=8)
    for k, v in fs.items():
        if "u_edge" in k or "rx" in k:
            ax.plot(*v["flop_at_um"], marker="*", ms=9, color="k")
            ax.annotate(k.split(" -> ")[1].replace("u_sys.u_edge.", ""), v["flop_at_um"], fontsize=6)
    for p, (x, y) in pin_xy.items():
        if p.startswith(("ui_in", "uio_in")):
            ax.plot([x], [y], marker="v", ms=4, color="#1f78b4", clip_on=False)
    ax.set_xlim(0, W)
    ax.set_ylim(0, H)
    ax.set_aspect("equal")
    ax.legend(fontsize=7, loc="upper center", bbox_to_anchor=(0.5, -0.07), ncol=4, frameon=False)
    ax.set_title("Build B from the final DEF: hold-fix delay cells by block, first-stage flip-flops (stars), input pins (triangles)",
                 fontsize=10)
    fig.subplots_adjust(left=0.04, right=0.99, top=0.94, bottom=0.14)
    fig.savefig(path)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except SystemExit:
        raise
    except BaseException:
        import traceback
        traceback.print_exc()
        sys.exit(2)
