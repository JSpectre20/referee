#!/usr/bin/env python3
"""Read sta.tcl's reports for every corner, compare them with the flow's metrics and
write the timing characterization.

    sta_report.py --metrics-csv <tt_submission/stats/metrics.csv> --flops <flops.csv>
                  --contracts <contracts dir> [--inputs inputs.json] [--versions versions.txt]
                  --out <dir> <corner dir> [<corner dir> ...]

Each <corner dir> is one sta.tcl output directory. Writes <out>/sta.md and
<out>/summary.json.

Reproduction: for each corner, the flow's setup and hold worst slack (all paths and
register to register) are compared with ours; `reproduced` is true only if every
one agrees within 1 ps (TOLERANCE_NS). A disagreement is reported with its size,
never rounded away. The clock skews, fmax, TNS and design-rule counts are compared
and listed too (skews with the same 1 ps target; the others for information).

Pad skew: for each input pad and each first-stage flip-flop it reaches, the pad
to D delay minus the clock latency at that flip-flop (e = arrival at D - the input
delay - capture clock latency), from the max (late) and the min (early) analysis,
with the flow's 5% derate and without it. The spread between two judged inputs
is at most max(e_max) - min(e_min) over them: the most one pad's edge can be
stamped later than another's that switched at the same instant, from the
layout alone. It is compared with the premises: zero skew in the RTL proof of the
timestamps (docs/verdict.md), and the declared bus skew in every contract (the
`skew:` of `bus:`), which the Lean guard band and tools/contract.py allow for.
Exit: 0 if reproduced, 1 if not, 2 on an error.
"""
import argparse
import csv
import glob
import json
import os
import re
import sys
from collections import Counter, defaultdict

TOLERANCE_NS = 0.001
ASSUMPTIONS = [
    "constraints reconstructed: LibreLane 3.1.0 scripts/base.sdc (the run's FALLBACK_SDC; PNR_SDC_FILE and "
    "SIGNOFF_SDC_FILE were null) with the run's resolved.json values",
    "nominal RC only: the artifact's nom SPEF for all three corners, as in the flow; no min/max RC corners",
    "liberty files fetched from IHP-Open-PDK at the run's PDK commit; SRAM liberty from the built commit's macro/",
    "the fast corner times the SRAM with its fast_1p32V_m55C liberty, as the flow did (macro lib '*_fast_*')",
    "input skew is the tile's only: from the tile's pins to the first flip-flops, inputs driven by the SDC's "
    "buf_4 model; the Tiny Tapeout pads, input mux and chip-level routing are not in this layout and not measured",
    "no silicon: every number is a prediction of the PDK's models",
]
OUTPUT_PINS = {"X", "Y", "Q", "Q_N", "L_HI", "L_LO", "GCLK"}
LINE = re.compile(r"^\s*((?:-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?\s+)*)([\^v]\s+)?(\S.*?)\s*$")
PIN = re.compile(r"^(\S+)/(\S+) \((\S+)\)$")
PORT = re.compile(r"^(\S+) \((in|out)\)$")
COMPARED = [("timing__setup__ws", True), ("timing__hold__ws", True), ("timing__setup_r2r__ws", True),
            ("timing__hold_r2r__ws", True), ("clock__skew__worst_setup", False), ("clock__skew__worst_hold", False),
            ("timing__setup__tns", False), ("timing__hold__tns", False)]


def is_output_pin(pin):
    return pin in OUTPUT_PINS or pin.startswith("A_DOUT")


def parse_lines(block):
    out = []
    for raw in block.splitlines():
        m = LINE.match(raw)
        if not m or not m.group(3):
            continue
        nums = [float(x) for x in m.group(1).split()]
        desc = m.group(3)
        out.append({"nums": nums, "edge": (m.group(2) or "").strip(), "desc": desc,
                    "time": nums[-1] if nums else None, "delay": nums[-2] if len(nums) >= 2 else None})
    return out


def parse_paths(text):
    """Every path of a `report_checks -format full_clock_expanded` report."""
    paths = []
    for blk in re.split(r"(?m)^(?=Startpoint: )", text):
        if not blk.startswith("Startpoint: "):
            continue
        p = {}
        m = re.search(r"^Startpoint: (\S+) \((.*)\)$", blk, re.M)
        p["start"], p["start_kind"] = m.group(1), m.group(2)
        m = re.search(r"^Endpoint: (\S+) \((.*)\)$", blk, re.M)
        p["end"], p["end_kind"] = m.group(1), m.group(2)
        m = re.search(r"^Path Type: (\w+)", blk, re.M)
        p["type"] = m.group(1) if m else None
        m = re.search(r"^\s*(-?[\d.]+)\s+slack \((\w+)\)", blk, re.M)
        p["slack"] = float(m.group(1)) if m else None
        lines = parse_lines(blk)
        ia = next((i for i, l in enumerate(lines) if l["desc"] == "data arrival time"), None)
        if ia is None or p["slack"] is None:
            raise ValueError(f"cannot read the path to {p['end']}")
        p["arrival"] = lines[ia]["time"]
        launch, capture = lines[:ia], lines[ia + 1:]
        # data path: from the start flop's output (or the input port) to the arrival
        i0 = None
        for i, l in enumerate(launch):
            pm, po = PIN.match(l["desc"]), PORT.match(l["desc"])
            if pm and pm.group(1) == p["start"] and is_output_pin(pm.group(2)):
                i0 = i
                break
            if po and po.group(1) == p["start"] and po.group(2) == "in":
                i0 = i
                break
        ext = next((l for l in launch if l["desc"] == "input external delay"), None)
        p["input_delay_time"] = ext["time"] if ext else None
        launch_ck = [l for l in launch[:i0 or 0] if PIN.match(l["desc"])]
        p["launch_clock_time"] = launch_ck[-1]["time"] if launch_ck and not ext else None
        cell = wire = 0.0
        depth, macro = 0, False
        for l in launch[i0 or 0:]:
            pm = PIN.match(l["desc"])
            if not pm or l["delay"] is None:
                continue
            if "RM_IHPSG13" in pm.group(3):
                macro = True
            if is_output_pin(pm.group(2)):
                cell += l["delay"]
                if pm.group(1) != p["start"]:
                    depth += 1
            else:
                wire += l["delay"]
        macro = macro or "u_sram" in p["start"] or "u_sram" in p["end"]
        p.update({"cell_delay": cell, "wire_delay": wire, "depth": depth, "through_macro": macro})
        # capture clock: the edge, then the end flip-flop's clock pin
        edge = next((l for l in capture if l["desc"].startswith("clock ") and l["desc"].endswith("edge)")), None)
        ck = None
        for l in capture:
            pm = PIN.match(l["desc"])
            if pm and pm.group(1) == p["end"].split("/")[0]:
                ck = l
                break
        p["capture_edge"] = edge["time"] if edge else None
        p["capture_clock_latency"] = (ck["time"] - edge["time"]) if ck and edge else None
        paths.append(p)
    return paths


def parse_end(text):
    """`-format end` lines: (endpoint, slack)."""
    out = []
    for line in text.splitlines():
        m = re.match(r"^(\S+)(?: \(\S+\))?\s+(-?[\d.]+)\s+(-?[\d.]+)\s+(-?[\d.]+)\s*(?:\((MET|VIOLATED)\))?\s*$", line)
        if m:
            out.append((m.group(1), float(m.group(4))))
    return out


def read_metrics_txt(path):
    d = {}
    for line in open(path):
        k, _, v = line.strip().partition(" ")
        if k:
            try:
                d[k] = float(v)
            except ValueError:
                d[k] = v
    return d


def flow_metrics(path, corner):
    rows = dict(csv.reader(open(path)))
    out = {}
    for k, v in rows.items():
        if k.endswith("__corner:" + corner):
            out[k[: -len("__corner:" + corner)]] = float(v)
        elif k.startswith("timing__clock__fmax__corner:" + corner + "__clock:"):
            out["timing__clock__fmax"] = float(v)
    for k in ("power__internal__total", "power__switching__total", "power__leakage__total", "power__total"):
        if k in rows:
            out["flow_aggregate_" + k] = float(rows[k])
    return out


def names(flops_csv):
    d = {}
    for r in csv.DictReader(open(flops_csv)):
        d[r["instance"]] = (r["rtl_name"], r["block"])
    return d


def rtl(inst, nm):
    base = inst.split("/")[0]
    if base in nm:
        return nm[base][0] + (("/" + inst.split("/", 1)[1]) if "/" in inst else "")
    return inst


def declared_skews(cdir):
    out = {}
    for f in sorted(glob.glob(os.path.join(cdir, "*.yaml"))):
        m = re.search(r"^bus:.*\bskew:\s*([\d.]+)\s*(ns|us|ps)", open(f).read(), re.M)
        if m:
            out[os.path.basename(f)] = float(m.group(1)) * {"ns": 1, "us": 1000, "ps": 0.001}[m.group(2)]
    return out


class PadTable(dict):
    errors = None


def pad_table(cdir, sub):
    """{(pad, inst): {'max': e, 'min': e}} from pads_<sub>/; unreadable files are listed in .errors."""
    res = PadTable()
    res.errors = []
    for f in sorted(glob.glob(os.path.join(cdir, sub, "*.rpt"))):
        try:
            ps = parse_paths(open(f).read())
            if len(ps) != 1:
                raise ValueError(f"{len(ps)} paths")
            p = ps[0]
            if p["input_delay_time"] is None or p["capture_clock_latency"] is None:
                raise ValueError("no input delay or capture clock")
        except Exception as e:
            res.errors.append(f"{os.path.basename(f)}: {e}")
            continue
        e = p["arrival"] - p["input_delay_time"] - p["capture_clock_latency"]
        kind = "max" if f.endswith("__max.rpt") else "min"
        res.setdefault((p["start"], p["end"]), {})[kind] = {
            "e": e, "pad_to_d": p["arrival"] - p["input_delay_time"], "clock_latency": p["capture_clock_latency"]}
    return res


def spread(entries):
    if not entries:
        return None
    hi = max(v["max"]["e"] for v in entries)
    lo = min(v["min"]["e"] for v in entries)
    return hi - lo


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--metrics-csv", required=True)
    ap.add_argument("--flops", required=True)
    ap.add_argument("--contracts", required=True)
    ap.add_argument("--pads-json", required=True, help="cdc.py's pads.json (which flop is which first stage)")
    ap.add_argument("--inputs")
    ap.add_argument("--versions")
    ap.add_argument("--out", required=True)
    ap.add_argument("corners", nargs="+")
    a = ap.parse_args(argv[1:])
    nm = names(a.flops)
    pads = json.load(open(a.pads_json))
    stage, stage_name = {}, {}
    for pad, fl in pads.items():
        for f in fl:
            stage[(pad, f["instance"])] = f["flop"]
            stage_name[f["instance"]] = f["flop"]
    skews = declared_skews(a.contracts)
    summary = {"tolerance_ns": TOLERANCE_NS, "corners": {}, "assumptions": ASSUMPTIONS,
               "characterize_run": {"run_id": os.environ.get("GITHUB_RUN_ID"), "commit": os.environ.get("GITHUB_SHA")}}
    reproduced = True
    md = ["# Timing characterization: our OpenSTA run against the flow's signoff\n"]
    md.append(f"Agreement target: every worst slack within {TOLERANCE_NS * 1000:.0f} ps of the flow's metrics.\n")
    md.append("| Corner | Metric | Flow | Ours | Difference (ps) | Within 1 ps |")
    md.append("|---|---|---|---|---|---|")
    # 1. the comparison first: it must survive any later parse problem
    corners = []
    for cdir in a.corners:
        try:
            ours = read_metrics_txt(os.path.join(cdir, "metrics.txt"))
            corner = ours["corner"]
        except Exception as e:
            summary["corners"][cdir] = {"errors": [f"metrics.txt: {e!r}"]}
            reproduced = False
            continue
        flow = flow_metrics(a.metrics_csv, corner)
        c = {"compare": {}, "ours": ours, "flow": flow, "errors": []}
        for k, gate in COMPARED + [("timing__clock__fmax", False)]:
            if k not in flow or k not in ours or not isinstance(ours[k], float):
                c["compare"][k] = {"flow": flow.get(k), "ours": ours.get(k), "diff_ps": None, "ok": False}
                if gate:
                    reproduced = False
                md.append(f"| {corner} | {k} | {flow.get(k)} | {ours.get(k)} | missing | **NO** |")
                continue
            d = ours[k] - flow[k]
            ok = abs(d) <= TOLERANCE_NS if k != "timing__clock__fmax" else None
            unit = 1 if k == "timing__clock__fmax" else 1000
            c["compare"][k] = {"flow": flow[k], "ours": ours[k], "diff_ps": d * unit if unit == 1000 else None,
                               "diff_mhz": d if unit == 1 else None, "ok": ok}
            if gate and not ok:
                reproduced = False
            md.append(f"| {corner} | {k} | {flow[k]:.6f} | {ours[k]:.6f} | "
                      f"{'%.3f' % (d * 1000) if unit == 1000 else '%.4f MHz' % d} | "
                      f"{'-' if ok is None else ('yes' if ok else '**NO**')} |")
        summary["corners"][corner] = c
        corners.append((corner, cdir, c))
    summary["reproduced"] = reproduced
    summary["declared_bus_skew_ns"] = {"min": min(skews.values()) if skews else None,
                                       "max": max(skews.values()) if skews else None, "contracts": len(skews)}
    if a.inputs:
        summary["inputs"] = json.load(open(a.inputs))
    if a.versions:
        summary["tools"] = open(a.versions).read().strip().splitlines()
    os.makedirs(a.out, exist_ok=True)

    def write():
        json.dump(summary, open(os.path.join(a.out, "summary.json"), "w"), indent=1, default=str)
        open(os.path.join(a.out, "sta.md"), "w").write("\n".join(md) + "\n")

    write()

    # 2. the analyses, each on its own: a report that cannot be read is recorded, not fatal
    def section(c, name, fn):
        try:
            c[name] = fn()
        except Exception as e:
            c["errors"].append(f"{name}: {e!r}")

    def worst(cdir, f):
        ps = parse_paths(open(os.path.join(cdir, f)).read())
        if not ps:
            raise ValueError(f"no path read from {f}")
        return [{"start": rtl(p["start"], nm), "end": rtl(p["end"], nm), "slack": p["slack"],
                 "depth": p["depth"], "cell_ns": round(p["cell_delay"], 4),
                 "wire_ns": round(p["wire_delay"], 4), "through_macro": p["through_macro"],
                 "start_block": nm.get(p["start"], ("", p["start_kind"]))[1],
                 "end_block": nm.get(p["end"].split("/")[0], ("", p["end_kind"]))[1]}
                for p in ps]

    def parasitics(cdir):
        ann = open(os.path.join(cdir, "annotation.rpt")).read()
        return {"unannotated_drivers": [int(x) for x in re.findall(r"Found (\d+) unannotated drivers", ann)],
                "partially_annotated_drivers": [int(x) for x in re.findall(r"Found (\d+) partially unannotated drivers", ann)],
                "report_head": ann[:1500]}

    def hold_under(cdir):
        under = parse_end(open(os.path.join(cdir, "hold_under_0p3.rpt")).read())
        kinds = Counter()
        for ep, _ in under:
            inst = ep.split("/")[0]
            kinds["register" if inst in nm else "macro pin" if "u_sram" in inst else "output port" if "/" not in ep
                  else "other"] += 1
        return {"count": len(under), "by_kind": dict(kinds), "endpoints": [(rtl(e, nm), s) for e, s in under[:200]]}

    def first_stage(cdir):
        fs, cur = {}, None
        for line in open(os.path.join(cdir, "first_stage_setup.rpt")).read().splitlines():
            m = re.match(r"^### from (\S+)", line)
            if m:
                cur = m.group(1)
                continue
            for ep, sl in parse_end(line):
                fs.setdefault(stage_name.get(cur, rtl(cur, nm)), []).append((rtl(ep, nm), sl))
        return {k: {"min_ns": min(x for _, x in v), "paths": v} for k, v in fs.items()}

    def sram(cdir):
        """### <engine> <what> <setup|hold> blocks of sram.rpt: the worst slack of each."""
        out, cur = {}, None
        for line in open(os.path.join(cdir, "sram.rpt")).read().splitlines():
            m = re.match(r"^### (\S+) (\S+) (setup|hold)", line)
            if m:
                cur = f"{m.group(1)} {m.group(2)} {m.group(3)}"
                out[cur] = None
                continue
            for ep, sl in parse_end(line):
                if cur and (out[cur] is None or sl < out[cur]["slack"]):
                    out[cur] = {"slack": sl, "endpoint": rtl(ep, nm)}
        return out

    def pad_skew(cdir):
        pad = {}
        for sub in ("pads_flow", "pads_nominal"):
            t = pad_table(cdir, sub)
            rows = {f"{p} -> {stage.get((p, i), rtl(i, nm))}": {
                "e_min_ns": v["min"]["e"], "e_max_ns": v["max"]["e"],
                "pad_to_d_ns": [v["min"]["pad_to_d"], v["max"]["pad_to_d"]],
                "clock_latency_ns": [v["min"]["clock_latency"], v["max"]["clock_latency"]]}
                for (p, i), v in sorted(t.items()) if "min" in v and "max" in v}
            full = [v for v in t.values() if "min" in v and "max" in v]
            judged = [v for (p, i), v in t.items() if v in full and re.fullmatch(r"ui_in\[[4-7]\]", p)
                      and "u_edge.s1" in stage.get((p, i), "")]
            uio_judge = [v for (p, i), v in t.items() if v in full and "u_edge.s1" in stage.get((p, i), "")]
            engine = [v for (p, i), v in t.items() if v in full and "sync1" in stage.get((p, i), "")]
            pad[sub] = {"paths": rows, "unreadable": t.errors,
                        "spread_ns": {"judge_channels_default_mux": spread(judged),
                                      "judge_channels_any_source": spread(uio_judge),
                                      "engine_inputs": spread(engine)}}
        return pad

    for corner, cdir, c in corners:
        section(c, "parasitics", lambda: parasitics(cdir))
        section(c, "worst_setup", lambda: worst(cdir, "setup.rpt"))
        section(c, "worst_hold", lambda: worst(cdir, "hold.rpt"))
        section(c, "hold_under_0p3", lambda: hold_under(cdir))
        section(c, "first_stage_setup_slack", lambda: first_stage(cdir))
        section(c, "sram_paths", lambda: sram(cdir))
        section(c, "pad_skew", lambda: pad_skew(cdir))

    md.append(f"\n**Reproduced within 1 ps: {'yes' if reproduced else 'NO'}.**\n")
    md.append("## Input skew against the premises\n")
    md.append(f"Declared bus skew in the contracts: {summary['declared_bus_skew_ns']} (ns). The RTL timestamp proof "
              "assumes zero skew between pins. Measured here: the tile only, from its pins to the first flip-flops "
              "(the Tiny Tapeout pads, input mux and chip routing are not in this layout).\n")
    md.append("| Corner | Analysis | Judge channels, default mux (ns) | Judge channels, any source (ns) | Engine inputs (ns) |")
    md.append("|---|---|---|---|---|")

    def f4(x):
        return "-" if x is None else f"{x:.4f}"

    for corner, _, c in corners:
        for sub in ("pads_flow", "pads_nominal"):
            sp = c.get("pad_skew", {}).get(sub, {}).get("spread_ns")
            if sp is None:
                md.append(f"| {corner} | {sub} | unreadable | | |")
                continue
            md.append(f"| {corner} | {'flow derate 5%' if sub == 'pads_flow' else 'no derate'} | "
                      f"{f4(sp['judge_channels_default_mux'])} | {f4(sp['judge_channels_any_source'])} | {f4(sp['engine_inputs'])} |")
    md.append("\n## SRAM paths, worst slack per engine (ns)\n")
    md.append("| Corner | Path | Worst slack | Endpoint |")
    md.append("|---|---|---|---|")
    for corner, _, c in corners:
        for k, v in (c.get("sram_paths") or {}).items():
            md.append(f"| {corner} | {k} | {'-' if v is None else f4(v['slack'])} | {'' if v is None else v['endpoint']} |")
    for corner, _, c in corners:
        md.append(f"\n## {corner}\n")
        if c["errors"]:
            md.append("Reports that could not be read: " + "; ".join(c["errors"]) + "\n")
        for kind in ("setup", "hold"):
            if f"worst_{kind}" not in c:
                continue
            md.append(f"### The 20 worst {kind} endpoints\n")
            md.append("| Slack (ns) | From | To | Depth | Cell / wire (ns) | Macro |")
            md.append("|---|---|---|---|---|---|")
            for p in c[f"worst_{kind}"]:
                md.append(f"| {p['slack']:.4f} | {p['start']} | {p['end']} | {p['depth']} | {p['cell_ns']} / {p['wire_ns']} | "
                          f"{'yes' if p['through_macro'] else ''} |")
        if "hold_under_0p3" in c:
            h = c["hold_under_0p3"]
            md.append(f"\nEndpoints with hold slack under 0.3 ns: {h['count']} ({h['by_kind']}).\n")
        if "first_stage_setup_slack" in c:
            md.append("First-stage flip-flops, worst setup slack to their readers (the settling time a metastable "
                      "sample has beyond the nominal clock-to-Q; no MTBF is derived from it):\n")
            for k, v in sorted(c["first_stage_setup_slack"].items()):
                md.append(f"- {k}: {v['min_ns']:.4f} ns")
    write()
    print(f"reproduced within {TOLERANCE_NS * 1000:.0f} ps: {reproduced}")
    return 0 if reproduced else 1


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except SystemExit:
        raise
    except BaseException:
        import traceback
        traceback.print_exc()
        sys.exit(2)
