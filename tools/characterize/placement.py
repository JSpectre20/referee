#!/usr/bin/env python3
"""Where the SRAM macros and the standard cells are in the hardened layout.

    placement.py --art <tt_submission dir> --macro-lef <macro .lef> --netlist-json <json>
                 --out <dir> [--no-gds] [--no-spef]

Reads only the submission artifact (GDS, block LEF, resolved.json, nominal SPEF),
the macro's LEF and the netlist JSON from netlist_json.sh. Writes placement.json,
placement.md and floorplan.png in <dir>.

What it measures:
  macros     each instance's position and orientation (resolved.json), size (macro
             LEF), the halo the flow was given, the side each pin group faces, and a
             cross-check of the GDS: the macro's placed outline in the GDS must equal
             the one computed from resolved.json and the LEF.
  cells      every standard cell's outline from the GDS: cell area by kind, logic
             cells inside a macro halo (there should be none), the density of logic
             around each macro, and where the hold-fix delay cells are.
  pins       the block's pins (block LEF): side and position, and their distance to
             each macro.
  wires      the SRAM pins' nets and the nets between the macros and the flip-flops
             that feed their address and read their data: an equivalent wire length
             per net, from the net's extracted capacitance in the nominal SPEF divided
             by the per-micron capacitance of the routing layers (Metal2 to Metal4,
             from resolved.json's LAYERS_RC: a range, not a routed length; coupling
             capacitance is included in the SPEF total, so the figure is an upper
             estimate).
What it cannot give: the position of a named instance. The GDS holds cell
placements without instance names and the artifact has no DEF, so a cell in the
GDS cannot be tied to a netlist instance; distances to named logic are therefore
wire-length estimates from the SPEF, not coordinates.
"""
import argparse
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netgraph import SRAM, Liberty, Netlist  # noqa: E402,F401

FILLERS = ("sg13cmos5l_fill_", "sg13cmos5l_decap_")
DELAY = "sg13cmos5l_dlygate"
PIN_COLOURS = {"read data": "#7570b3", "address": "#e7298a", "write data": "#1b9e77", "clock": "#e6ab02",
               "control": "#666666", "bit mask": "#a6761d"}
PIN_GROUPS = [("A_DOUT", "read data"), ("A_DIN", "write data"), ("A_ADDR", "address"), ("A_BM", "bit mask"),
              ("A_CLK", "clock"), ("A_MEN", "control"), ("A_WEN", "control"), ("A_REN", "control"),
              ("A_DLY", "control"), ("A_BIST", "BIST (tied off)")]


def group_of(pin):
    for pre, g in PIN_GROUPS:
        if pin.startswith(pre):
            return g
    return "other"


# ---------------------------------------------------------------------------- LEF
def parse_lef(text):
    """{'size': (w, h), 'pins': {name: [(layer, x0, y0, x1, y1)]}} of the first MACRO."""
    m = re.search(r"\bSIZE\s+([\d.]+)\s+BY\s+([\d.]+)", text)
    size = (float(m.group(1)), float(m.group(2)))
    pins = {}
    for pm in re.finditer(r"^\s*PIN\s+(\S+)(.*?)^\s*END\s+\1\s*$", text, re.M | re.S):
        rects, layer = [], None
        for line in pm.group(2).splitlines():
            lm = re.match(r"\s*LAYER\s+(\S+)", line)
            if lm:
                layer = lm.group(1)
            rm = re.match(r"\s*RECT\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)", line)
            if rm:
                rects.append((layer, *map(float, rm.groups())))
        pins[pm.group(1)] = rects
    return {"size": size, "pins": pins}


def place(pt, orient, loc, size):
    """A macro-local point to die coordinates (DEF orientation, loc = lower-left of the placed outline)."""
    x, y = pt
    w, h = size
    t = {"N": (x, y), "S": (w - x, h - y), "FN": (w - x, y), "FS": (x, h - y),
         "E": (y, w - x), "W": (h - y, x), "FE": (y, x), "FW": (h - y, w - x)}[orient]
    return loc[0] + t[0], loc[1] + t[1]


def side(x, y, box, tol=1.0):
    x0, y0, x1, y1 = box
    d = {"bottom": abs(y - y0), "top": abs(y - y1), "left": abs(x - x0), "right": abs(x - x1)}
    s = min(d, key=d.get)
    return s if d[s] <= tol else "inside"


def rect_dist(a, b):
    dx = max(b[0] - a[2], a[0] - b[2], 0)
    dy = max(b[1] - a[3], a[1] - b[3], 0)
    return math.hypot(dx, dy)


# ---------------------------------------------------------------------------- GDS
def lef_sizes(text):
    """{macro name: (w, h)} of every MACRO in a LEF file (the placement outline, ORIGIN 0 0)."""
    return {m.group(1): (float(m.group(2)), float(m.group(3)))
            for m in re.finditer(r"^MACRO\s+(\S+)\s.*?^\s*SIZE\s+([\d.]+)\s+BY\s+([\d.]+)", text, re.M | re.S)}


def gds_cells(path, top, sizes):
    """Every placed cell of the top cell: (name, x0, y0, x1, y1), the LEF outline (from
    `sizes`) put through the reference's transform. Vias are skipped. A cell with no
    LEF size is an error: the GDS bounding box overhangs the placement outline."""
    import gdstk  # only for this step
    lib = gdstk.read_gds(path)
    tops = [c for c in lib.top_level() if c.name == top]
    if not tops:
        raise RuntimeError(f"no top cell {top} in {path}")
    out, gdsbox = [], {c.name: c.bounding_box() for c in lib.cells}
    for r in tops[0].references:
        n = r.cell_name
        if n.startswith(("VIA", "via")):
            continue
        if n not in sizes:
            raise RuntimeError(f"cell {n} is placed in the GDS but has no LEF size")
        w, h = sizes[n]
        tp = []
        for x, y in ((0, 0), (w, 0), (0, h), (w, h)):
            if r.x_reflection:
                y = -y
            c, s = round(math.cos(r.rotation)), round(math.sin(r.rotation))
            tp.append((x * c - y * s + r.origin[0], x * s + y * c + r.origin[1]))
        xs, ys = [p[0] for p in tp], [p[1] for p in tp]
        out.append((n, min(xs), min(ys), max(xs), max(ys)))
    return out, tops[0].bounding_box(), gdsbox


# ---------------------------------------------------------------------------- SPEF
def spef_caps(path):
    """{net name: total capacitance in pF} from a SPEF (names unescaped)."""
    names, caps = {}, {}
    unit = 1.0
    with open(path) as f:
        section = None
        for line in f:
            if line.startswith("*C_UNIT"):
                p = line.split()
                unit = float(p[1]) * {"PF": 1.0, "FF": 1e-3}[p[2].upper()]
            elif line.startswith("*NAME_MAP"):
                section = "map"
            elif line.startswith("*PORTS") or line.startswith("*D_NET"):
                section = None
            if section == "map" and line.startswith("*") and not line.startswith("*NAME_MAP"):
                k, v = line.split(None, 1)
                names[k] = v.strip().replace("\\", "")
            if line.startswith("*D_NET"):
                _, k, c = line.split()[:3]
                caps[names.get(k, k)] = float(c) * unit
    return caps


# ---------------------------------------------------------------------------- main
def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--art", required=True, help="the unzipped tt_submission directory")
    ap.add_argument("--macro-lef", required=True)
    ap.add_argument("--netlist-json")
    ap.add_argument("--liberty", help="stdcell liberty (pin directions), needed with --netlist-json")
    ap.add_argument("--stdcell-lef", help="the PDK's standard-cell LEF (cell outlines), needed for the GDS step")
    ap.add_argument("--out", required=True)
    ap.add_argument("--no-gds", action="store_true")
    ap.add_argument("--no-spef", action="store_true")
    a = ap.parse_args(argv[1:])
    os.makedirs(a.out, exist_ok=True)
    art = a.art
    top = "tt_um_shreyansh_referee"
    cfg = json.load(open(os.path.join(art, "resolved.json")))
    blk = parse_lef(open(os.path.join(art, f"{top}.lef")).read())
    mac = parse_lef(open(a.macro_lef).read())
    die = (0.0, 0.0, *blk["size"])
    res = {"die_um": blk["size"], "core_util_metric": None, "macros": {}, "block_pins": {}, "findings": []}
    halo = (cfg.get("FP_MACRO_HORIZONTAL_HALO"), cfg.get("FP_MACRO_VERTICAL_HALO"))
    insts = cfg["MACROS"][SRAM]["instances"]
    mboxes = {}
    for name, p in sorted(insts.items()):
        loc, ori = p["location"], p["orientation"]
        w, h = mac["size"]
        box = (loc[0], loc[1], loc[0] + (h if ori in "E W FE FW".split() else w),
               loc[1] + (w if ori in "E W FE FW".split() else h))
        mboxes[name] = box
        groups = defaultdict(lambda: {"pins": 0, "sides": Counter(), "x": [], "y": []})
        for pin, rects in mac["pins"].items():
            if not rects or pin.startswith(("VDD", "VSS")):
                continue
            xs = [(r[1] + r[3]) / 2 for r in rects]
            ys = [(r[2] + r[4]) / 2 for r in rects]
            x, y = place((sum(xs) / len(xs), sum(ys) / len(ys)), ori, loc, mac["size"])
            g = groups[group_of(pin)]
            g["pins"] += 1
            g["sides"][side(x, y, box)] += 1
            g["x"].append(x)
            g["y"].append(y)
        res["macros"][name] = {
            "location_um": loc, "orientation": ori, "size_um": mac["size"], "outline_um": box,
            "halo_um": {"horizontal": halo[0], "vertical": halo[1]},
            "distance_to_die_edge_um": {"left": box[0] - die[0], "bottom": box[1] - die[1],
                                        "right": die[2] - box[2], "top": die[3] - box[3]},
            "pin_groups": {k: {"pins": v["pins"], "sides": dict(v["sides"]),
                               "x_range_um": [round(min(v["x"]), 2), round(max(v["x"]), 2)],
                               "y_range_um": [round(min(v["y"]), 2), round(max(v["y"]), 2)],
                               "x_um": [round(x, 2) for x in sorted(v["x"])]}
                           for k, v in sorted(groups.items())}}
    # block pins
    for pin, rects in blk["pins"].items():
        if not rects:
            continue
        x = sum((r[1] + r[3]) / 2 for r in rects) / len(rects)
        y = sum((r[2] + r[4]) / 2 for r in rects) / len(rects)
        res["block_pins"][pin] = {"x_um": round(x, 2), "y_um": round(y, 2), "side": side(x, y, die, tol=2.0),
                                  "layer": rects[0][0],
                                  "distance_to_macro_um": {m: round(rect_dist((x, y, x, y), b), 1) for m, b in mboxes.items()}}
    # GDS
    cells = []
    if not a.no_gds:
        sizes = lef_sizes(open(a.stdcell_lef).read())
        sizes[SRAM] = mac["size"]
        cells, gbox, gdsbox = gds_cells(os.path.join(art, f"{top}.gds"), top, sizes)
        res["gds_bbox_um"] = gbox
        (mx0, my0), (mx1, my1) = gdsbox[SRAM]
        res["macro_gds_extent_vs_lef_um"] = {"gds_cell_bbox": [mx0, my0, mx1, my1], "lef_size": mac["size"]}
        mg = [c for c in cells if c[0] == SRAM]
        got = sorted((round(c[1], 3), round(c[2], 3), round(c[3], 3), round(c[4], 3)) for c in mg)
        want = sorted(tuple(round(v, 3) for v in b) for b in mboxes.values())
        res["gds_macro_outlines_um"] = got
        if got != want:
            res["findings"].append(f"the macros' outlines in the GDS {got} differ from resolved.json + LEF {want}")
        std = [c for c in cells if c[0] != SRAM]
        area = Counter()
        for n, x0, y0, x1, y1 in std:
            k = "filler/decap" if n.startswith(FILLERS) else "delay (hold fix)" if n.startswith(DELAY) else \
                "flip-flop" if "dfrbp" in n else "antenna diode" if "antenna" in n else \
                "tie" if "tie" in n else "buffer" if "_buf_" in n else "logic"
            area[k] += (x1 - x0) * (y1 - y0)
        res["stdcell_area_um2_by_kind"] = {k: round(v) for k, v in area.most_common()}
        res["stdcell_count"] = len(std)
        # logic inside a halo; density and delay cells near each macro
        near = {}
        for m, b in mboxes.items():
            hb = (b[0] - halo[0], b[1] - halo[1], b[2] + halo[0], b[3] + halo[1])
            inside = Counter(n for n, x0, y0, x1, y1 in std
                             if x0 < hb[2] and x1 > hb[0] and y0 < hb[3] and y1 > hb[1])
            logic_in = {n: v for n, v in inside.items() if not n.startswith(FILLERS)}
            if logic_in:
                res["findings"].append(f"{m}: {sum(logic_in.values())} non-filler cells inside the halo: {logic_in}")
            ring = {}
            for d in (25, 50, 100):
                rb = (b[0] - d, b[1] - d, b[2] + d, b[3] + d)
                sel = [c for c in std if not c[0].startswith(FILLERS)
                       and c[1] < rb[2] and c[3] > rb[0] and c[2] < rb[3] and c[4] > rb[1]]
                ring[f"within_{d}um"] = {"cells": len(sel), "flip_flops": sum("dfrbp" in c[0] for c in sel),
                                         "delay_cells": sum(c[0].startswith(DELAY) for c in sel)}
            near[m] = {"cells_in_halo_by_type": dict(inside), "around": ring}
        res["around_macros"] = near
        # delay cells by horizontal thirds of the die
        w = die[2]
        thirds = Counter()
        for n, x0, y0, x1, y1 in std:
            if n.startswith(DELAY):
                thirds[["left", "middle", "right"][min(2, int(3 * (x0 + x1) / 2 / w))]] += 1
        res["delay_cells_by_third"] = dict(thirds)
    # SPEF wire estimates
    if not a.no_spef and a.netlist_json:
        lib = Liberty(open(a.liberty).read())
        nl = Netlist(json.load(open(a.netlist_json)), lib)
        caps = spef_caps(os.path.join(art, f"{top}.nom.spef"))
        rc = cfg["LAYERS_RC"]["*"]
        per_um = [rc[l]["cap"] for l in ("Metal2", "Metal3", "Metal4")]  # pF/um
        cmin, cmax = min(per_um), max(per_um)

        def cap_of(b):
            for _, n in nl.names.get(b, []):
                if n in caps:
                    return caps[n]
            return caps.get(nl.port_of.get(b, ""), None)

        wires = {}

        def chain(b, forward):
            """From a macro pin's net through buffers / inverters only, to the first other cell(s):
            (total capacitance, buffers passed, what ends the chain, driver names passed)."""
            total, bufs, names = 0.0, 0, []
            while True:
                total += cap_of(b) or 0.0
                if forward:
                    loads = [(i, p) for i, p in nl.loads.get(b, []) if nl.kind.get(i) != "sink"]
                    if len(loads) == 1 and nl.kind.get(loads[0][0]) == "comb" and nl.buffer_like(loads[0][0]):
                        bufs += 1
                        names.append(loads[0][0])
                        b = nl.outputs_of(loads[0][0])[0]
                        continue
                    ends = [nl.kind.get(i) or i for i, _ in loads]
                    return total, bufs, f"{len(loads)} loads ({dict(Counter(ends))})", names
                d = nl.driver.get(b)
                if d and d[0] != "<in>" and nl.kind.get(d[0]) == "comb" and nl.buffer_like(d[0]) \
                        and len([x for x in nl.loads.get(b, []) if nl.kind.get(x[0]) != "sink"]) == 1:
                    bufs += 1
                    names.append(d[0])
                    t = nl.cells[d[0]][0]
                    b = nl.cells[d[0]][1][lib.cells[t].inputs[0]][0]
                    continue
                k = "pad" if d and d[0] == "<in>" else (nl.kind.get(d[0]) if d else "undriven")
                return total, bufs, f"driven by {k}" + (f" {nl.cells[d[0]][0]}" if d and d[0] in nl.cells else ""), names

        for m in sorted(mboxes):
            con = nl.cells[m][1]
            groups = {}
            for pin, bits in sorted(con.items()):
                g = group_of(pin)
                for b in bits:
                    if not isinstance(b, int) or nl.const_value(b) is not None:
                        groups.setdefault(g, {"tied": 0, "nets": []})["tied"] += 1
                        continue
                    fwd = pin == "A_DOUT"
                    c0 = cap_of(b)
                    tot, nb, end, names = chain(b, fwd)
                    d = nl.driver.get(b)
                    groups.setdefault(g, {"tied": 0, "nets": []})["nets"].append({
                        "pin": f"{pin}[{bits.index(b)}]" if len(bits) > 1 else pin,
                        "pin_net_pF": c0, "pin_net_um": None if c0 is None else [round(c0 / cmax, 1), round(c0 / cmin, 1)],
                        "driver": None if fwd or not d else re.sub(r"\d+$", "N", d[0]) + " " + nl.cells.get(d[0], ("",))[0],
                        "chain_buffers": nb, "chain_um": [round(tot / cmax, 1), round(tot / cmin, 1)], "chain_end": end})
            summ = {}
            for g, v in groups.items():
                nets = v["nets"]
                if not nets:
                    summ[g] = {"tied_off_bits": v["tied"], "nets": 0}
                    continue
                pl = sorted(x["pin_net_um"][0] for x in nets if x["pin_net_um"])
                ch = sorted(x["chain_um"][0] for x in nets)
                summ[g] = {"tied_off_bits": v["tied"], "nets": len(nets),
                           "pin_net_um_at_max_cap": [pl[0], pl[len(pl) // 2], pl[-1]] if pl else None,
                           "to_logic_um_at_max_cap": [ch[0], ch[len(ch) // 2], ch[-1]],
                           "drivers": dict(Counter(x["driver"] for x in nets if x["driver"])),
                           "chain_ends": dict(Counter(x["chain_end"] for x in nets))}
            # flip-flops one combinational stage from the macro (read data) and to it (address)
            ends, _ = nl.forward([b for b in con.get("A_DOUT", []) if isinstance(b, int)])
            rd = Counter(re.sub(r"\[\d+\]", "[*]", nl.flop_name(i)) for i, _ in ends if nl.kind.get(i) == "ff")
            src = set()
            for b in con.get("A_ADDR", []):
                if isinstance(b, int):
                    s, _ = nl.cone(b)
                    src |= {i for i, _ in s if nl.kind.get(i) == "ff"}
            ad = Counter(re.sub(r"\[\d+\]", "[*]", nl.flop_name(i)) for i in src)
            wires[m] = {"pin_groups": summ, "nets": groups,
                        "flops_reading_data_one_stage": {"count": sum(rd.values()), "by_name": dict(rd.most_common())},
                        "flops_feeding_address_one_stage": {"count": sum(ad.values()), "by_name": dict(ad.most_common())}}
        res["wires"] = wires
        res["wire_estimate"] = {"per_um_pF": {"min": cmin, "max": cmax},
                                "method": "SPEF total net capacitance / per-um capacitance of Metal2..Metal4 (LAYERS_RC); "
                                          "lengths given as [at the highest, at the lowest per-um capacitance]"}
    json.dump(res, open(os.path.join(a.out, "placement.json"), "w"), indent=1, default=list)
    if cells:
        draw(res, cells, mboxes, halo, die, os.path.join(a.out, "floorplan.png"))
    write_md(res, os.path.join(a.out, "placement.md"))
    for f in res["findings"]:
        print("  " + f)
    print(f"{len(mboxes)} macros, {res.get('stdcell_count', 0)} standard cells, {len(res['findings'])} findings")
    return 1 if res["findings"] else 0


def draw(res, cells, mboxes, halo, die, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    import numpy as np
    W, H = die[2], die[3]
    bin_um = 10.0
    nx, ny = int(math.ceil(W / bin_um)), int(math.ceil(H / bin_um))
    dens = np.zeros((ny, nx))
    dx, dy = [], []
    for n, x0, y0, x1, y1 in cells:
        if n.startswith(FILLERS) or n.startswith("RM_"):
            continue
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        i, j = min(ny - 1, int(cy / bin_um)), min(nx - 1, int(cx / bin_um))
        dens[i, j] += (x1 - x0) * (y1 - y0)
        if n.startswith(DELAY):
            dx.append(cx)
            dy.append(cy)
    dens /= bin_um * bin_um
    fig = plt.figure(figsize=(16, 9.6), dpi=110)
    gs = fig.add_gridspec(2, 2, height_ratios=[7.2, 1.6], hspace=0.35, wspace=0.08)
    ax = fig.add_subplot(gs[0, :])
    zooms = [fig.add_subplot(gs[1, k]) for k in range(2)]
    im = ax.imshow(dens, origin="lower", extent=(0, W, 0, H), cmap="Greys", vmin=0, vmax=1.2, alpha=0.7,
                   interpolation="nearest")
    ax.scatter(dx, dy, s=2.5, c="#d95f02", alpha=0.6, linewidths=0, label=f"hold-fix delay cells ({len(dx)})")
    for m, b in mboxes.items():
        ax.add_patch(Rectangle((b[0] - halo[0], b[1] - halo[1]), b[2] - b[0] + 2 * halo[0], b[3] - b[1] + 2 * halo[1],
                               fill=False, ls="--", lw=0.8, ec="#1b9e77"))
        ax.add_patch(Rectangle((b[0], b[1]), b[2] - b[0], b[3] - b[1], fc="#1b9e77", alpha=0.35, ec="#1b9e77", lw=1.2))
        eng = "engine 0 (Referee)" if "eng0" in m else "engine 1 (Player)"
        ax.text((b[0] + b[2]) / 2, (b[1] + b[3]) / 2, f"SRAM 512x16\n{eng}\n{m}\n{res['macros'][m]['orientation']}, "
                f"{b[2] - b[0]:.1f} x {b[3] - b[1]:.1f} um", ha="center", va="center", fontsize=8)
        order = ["read data", "address", "write data", "clock", "control", "bit mask"]
        z = zooms[sorted(mboxes).index(m)]
        for g, v in res["macros"][m]["pin_groups"].items():
            if g not in order:
                continue
            y = order.index(g)
            z.vlines(v["x_um"], y - 0.35, y + 0.35, lw=1.2, color=PIN_COLOURS[g])
        z.set_yticks(range(len(order)), order, fontsize=7)
        z.set_xlim(b[0], b[2])
        z.set_ylim(-0.8, len(order) - 0.2)
        z.tick_params(axis="x", labelsize=7)
        z.set_title(f"{m}: signal pins along its top edge (y = {b[3]:.2f} um), x in um", fontsize=8)
    handles = []
    for g, c in PIN_COLOURS.items():
        handles.append(plt.Line2D([], [], color=c, lw=2.5, label=f"macro pins: {g}"))
    for pin, p in res["block_pins"].items():
        if p["side"] == "top":
            col = "#1f78b4" if pin.startswith(("ui_in", "uio_in", "rst_n", "clk", "ena")) else "#a6cee3"
            ax.plot([p["x_um"]], [H - 3], marker="v", ms=4, color=col, clip_on=False)
    handles.append(plt.Line2D([], [], color="#1f78b4", marker="v", ls="", label="block input pins (top edge)"))
    handles.append(plt.Line2D([], [], color="#d95f02", marker=".", ls="", label=f"hold-fix delay cells ({len(dx)})"))
    if "wires" in res:
        lines = []
        for m, w in res["wires"].items():
            g = w["pin_groups"]
            lines.append(f"{'engine 0' if 'eng0' in m else 'engine 1'}: address pin nets {g['address']['pin_net_um_at_max_cap'][1]} um, "
                         f"address pin to logic {g['address']['to_logic_um_at_max_cap'][1]} um, "
                         f"read data pin to logic {g['read data']['to_logic_um_at_max_cap'][1]} um (medians)")
        ax.text(0.5, 0.985, "equivalent wire lengths from the SPEF: " + "; ".join(lines), transform=ax.transAxes,
                ha="center", va="top", fontsize=7, bbox=dict(fc="white", ec="none", alpha=0.8))
    ax.legend(handles=handles, loc="upper center", bbox_to_anchor=(0.5, -0.08), ncol=4, fontsize=8, frameon=False)
    ax.set_xlim(0, W)
    ax.set_ylim(0, H)
    ax.set_aspect("equal")
    ax.set_xlabel("x (um)")
    ax.set_ylabel("y (um)")
    ax.set_title("Referee, build B: floorplan from the submitted GDS (grey: logic cell area per 10 um bin; "
                 "green: SRAM macros and their 10 um halo)", fontsize=10)
    cb = fig.colorbar(im, ax=ax, fraction=0.015, pad=0.01)
    cb.set_label("logic cell area / bin area", fontsize=8)
    fig.subplots_adjust(left=0.05, right=0.97, top=0.95, bottom=0.05)
    fig.savefig(path)


def write_md(res, path):
    L = ["# SRAM macros and placement (from the submitted GDS, LEF, resolved.json and SPEF)\n"]
    L.append(f"Die {res['die_um'][0]} x {res['die_um'][1]} um. Findings: {len(res['findings'])}.\n")
    for f in res["findings"]:
        L.append(f"- {f}")
    L.append("\n| Macro | Location (um) | Orient. | Size (um) | Halo (um) | Gap to die edge L/B/R/T (um) |")
    L.append("|---|---|---|---|---|---|")
    for m, v in res["macros"].items():
        e = v["distance_to_die_edge_um"]
        L.append(f"| {m} | {v['location_um']} | {v['orientation']} | {v['size_um'][0]} x {v['size_um'][1]} | "
                 f"{v['halo_um']['horizontal']} / {v['halo_um']['vertical']} | "
                 f"{e['left']:.2f} / {e['bottom']:.2f} / {e['right']:.2f} / {e['top']:.2f} |")
    L.append("\n| Macro | Pin group | Pins | Side | x range (um) |")
    L.append("|---|---|---|---|---|")
    for m, v in res["macros"].items():
        for g, p in v["pin_groups"].items():
            L.append(f"| {m} | {g} | {p['pins']} | {p['sides']} | {p['x_range_um']} |")
    if "stdcell_area_um2_by_kind" in res:
        L.append(f"\nStandard cells in the GDS: {res['stdcell_count']}; area by kind (um^2): {res['stdcell_area_um2_by_kind']}.")
        L.append(f"Hold-fix delay cells by third of the die (left / middle / right): {res['delay_cells_by_third']}.\n")
        for m, v in res["around_macros"].items():
            L.append(f"- {m}: cells in the halo: {v['cells_in_halo_by_type'] or 'none'}; around it: {v['around']}")
    jp = {p: v for p, v in res["block_pins"].items() if p.startswith(("ui_in", "uio_in", "rst_n", "clk"))}
    if jp:
        xs = [v["x_um"] for v in jp.values()]
        L.append(f"\nInput pins: all on the {Counter(v['side'] for v in jp.values()).most_common(1)[0][0]} edge, "
                 f"x from {min(xs)} to {max(xs)} um.")
    if "wires" in res:
        L.append(f"\nWires at the macro pins. Equivalent lengths in um at the highest per-um capacitance "
                 f"({res['wire_estimate']['method']}); min / median / max over the group's pins. 'to logic' follows "
                 f"the pin's net through buffers only, to the first other cell.\n")
        L.append("| Macro | Pin group | Nets (tied off) | Pin net (um) | Pin to logic (um) | Drivers | Chain ends |")
        L.append("|---|---|---|---|---|---|---|")
        for m, w in res["wires"].items():
            for g, v in w["pin_groups"].items():
                L.append(f"| {m} | {g} | {v['nets']} ({v['tied_off_bits']}) | {v.get('pin_net_um_at_max_cap')} | "
                         f"{v.get('to_logic_um_at_max_cap')} | {v.get('drivers', '')} | {v.get('chain_ends', '')} |")
        for m, w in res["wires"].items():
            L.append(f"\n- {m}: flip-flops reading its data in one combinational stage: "
                     f"{w['flops_reading_data_one_stage']['count']} (top: {dict(list(w['flops_reading_data_one_stage']['by_name'].items())[:12])}); "
                     f"feeding its address in one stage: {w['flops_feeding_address_one_stage']['count']} "
                     f"(top: {dict(list(w['flops_feeding_address_one_stage']['by_name'].items())[:12])})")
    open(path, "w").write("\n".join(L) + "\n")


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except SystemExit:
        raise
    except BaseException:
        import traceback
        traceback.print_exc()
        sys.exit(2)
