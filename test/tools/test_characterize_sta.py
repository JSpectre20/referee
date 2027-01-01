# SPDX-License-Identifier: Apache-2.0
"""tools/characterize/sta_env.py and sta_report.py without OpenSTA: the timing setup is
rebuilt from a resolved.json the way LibreLane 3.1.0 builds it, and the reports are read,
compared with the flow's metrics (1 ps target) and turned into the pad skew, on reports
written here in OpenSTA's `report_checks` layout. The OpenSTA run itself is in
.github/workflows/characterize.yaml."""
import csv
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "characterize"))
import sta_env  # noqa: E402
import sta_report  # noqa: E402

CIEL = "/home/runner/.ciel/ciel/ihp-sg13/versions/" + "e" * 40 + "/"
WORK = "/home/runner/work/referee/referee/"


def resolved(**over):
    cfg = {
        "PDK_ROOT": CIEL.rstrip("/"), "STA_CORNERS": ["nom_fast_1p32V_m40C", "nom_slow_1p08V_125C"],
        "CELL_LIBS": {"*_fast_1p32V_m40C": [CIEL + "ihp-sg13cmos5l/libs.ref/sc/lib/sc_fast.lib"],
                      "*_slow_1p08V_125C": [CIEL + "ihp-sg13cmos5l/libs.ref/sc/lib/sc_slow.lib"]},
        "PAD_LIBS": {"*_fast_1p32V_m40C": [CIEL + "ihp-sg13cmos5l/libs.ref/io/lib/io_fast.lib"],
                     "*_slow_1p08V_125C": [CIEL + "ihp-sg13cmos5l/libs.ref/io/lib/io_slow.lib"]},
        "CELL_LEFS": [CIEL + "ihp-sg13cmos5l/libs.ref/sc/lef/sc.lef"],
        "MACROS": {"RM": {"nl": [WORK + "src/bb.v"], "spef": {},
                          "lib": {"*_slow_*": [WORK + "macro/m_slow.lib"], "*_fast_*": [WORK + "macro/m_fast_m55C.lib"]}}},
        "STA_MACRO_PRIORITIZE_NL": True, "PNR_SDC_FILE": None, "SIGNOFF_SDC_FILE": None,
        "FALLBACK_SDC": "/nix/store/x-python3-env/lib/python3.14/site-packages/librelane/scripts/base.sdc",
        "CLOCK_PORT": "clk", "CLOCK_PERIOD": 16.6, "IO_DELAY_CONSTRAINT": 20, "MAX_FANOUT_CONSTRAINT": 10,
        "MAX_TRANSITION_CONSTRAINT": 1, "MAX_CAPACITANCE_CONSTRAINT": None, "SYNTH_DRIVING_CELL": "sg13cmos5l_buf_4/X",
        "SYNTH_CLK_DRIVING_CELL": None, "OUTPUT_CAP_LOAD": 6, "CLOCK_UNCERTAINTY_CONSTRAINT": 0.25,
        "CLOCK_TRANSITION_CONSTRAINT": 0.15, "TIME_DERATING_CONSTRAINT": 5, "DESIGN_NAME": "tt_um_shreyansh_referee"}
    cfg.update(over)
    return cfg


def test_corner_libs_in_flow_order():
    pdk, mac = sta_env.corner_libs(resolved(), "nom_fast_1p32V_m40C")
    assert pdk == ["ihp-sg13cmos5l/libs.ref/sc/lib/sc_fast.lib", "ihp-sg13cmos5l/libs.ref/io/lib/io_fast.lib"]
    assert mac == ["macro/m_fast_m55C.lib"]  # the flow's '*_fast_*' glob: the SRAM's -55 C liberty


@pytest.mark.parametrize("over, text", [
    ({"PNR_SDC_FILE": "/x/impl.sdc"}, "PNR_SDC_FILE is set"),
    ({"SIGNOFF_SDC_FILE": "/x/s.sdc"}, "SIGNOFF_SDC_FILE is set"),
    ({"FALLBACK_SDC": "/x/other.sdc"}, "not LibreLane's scripts/base.sdc"),
    ({"MACROS": {"RM": {"nl": ["/x"], "spef": {"*": ["/y"]}, "lib": {}}}}, "has a netlist and a SPEF"),
])
def test_unmirrored_settings_are_refused(over, text):
    with pytest.raises(sta_env.Bad, match=text):
        cfg = resolved(**over)
        sta_env.check_sdc(cfg)
        sta_env.corner_libs(cfg, "nom_slow_1p08V_125C")


def test_env_file(tmp_path):
    rj = tmp_path / "resolved.json"
    rj.write_text(json.dumps(resolved()))
    for f in ("ihp-sg13cmos5l/libs.ref/sc/lib/sc_slow.lib", "ihp-sg13cmos5l/libs.ref/io/lib/io_slow.lib"):
        (tmp_path / "pdk" / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "pdk" / f).write_text("")
    (tmp_path / "repo" / "macro").mkdir(parents=True)
    (tmp_path / "repo" / "macro" / "m_slow.lib").write_text("")
    out = tmp_path / "env.tcl"
    r = subprocess.run([sys.executable, str(ROOT / "tools/characterize/sta_env.py"), "corner", str(rj),
                        "nom_slow_1p08V_125C", str(tmp_path / "pdk"), str(tmp_path / "repo"), str(out)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout
    t = out.read_text()
    assert "set ::env(CLOCK_PERIOD) 16.6\n" in t and "set ::env(SYNTH_DRIVING_CELL) sg13cmos5l_buf_4/X\n" in t
    assert "catch {unset ::env(SYNTH_CLK_DRIVING_CELL)}" in t  # null: not set, base.sdc falls back
    assert t.index("sc_slow.lib") < t.index("io_slow.lib") < t.index("m_slow.lib")


# ---------------------------------------------------------------------------- reports
def row(time, desc, delay=None, edge="", slew=None):
    nums = "".join(f"{x:10.6f}" for x in (slew, delay) if x is not None)
    return f"{nums:>30}{time:10.6f} {edge + ' ' if edge else '  '}{desc}"


def path(start, end, data, launch_ck, capture_ck, edge, slack, start_port=False, ext=3.32, ptype="max"):
    """An OpenSTA full_clock_expanded path. data: [(pin desc, delay)], times accumulate."""
    L = [f"Startpoint: {start} ({'input port clocked by clk' if start_port else 'rising edge-triggered flip-flop clocked by clk'})",
         f"Endpoint: {end.split('/')[0]} (rising edge-triggered flip-flop clocked by clk)",
         "Path Group: clk", f"Path Type: {ptype}", "Corner: c", "",
         "Fanout     Cap    Slew   Delay    Time   Description", "-" * 70,
         row(0.0, "clock clk (rise edge)", 0.0), row(0.0, "clock source latency", 0.0)]
    t = 0.0
    if start_port:
        L.append(row(0.0, "clock network delay (propagated)", 0.0))
        t = ext
        L.append(row(t, "input external delay", ext, "^"))
    else:
        t = launch_ck
        L.append(row(t, "clk (in)", 0.0, "^", 0.1))
        L.append("     1    0.0500                           clk (net)")
        L.append(row(t, f"{start}/CLK (sg13cmos5l_dfrbpq_1)", launch_ck, "^", 0.1))
    for desc, d in data:
        t += d
        L.append(row(t, desc, d, "v", 0.1))
        if desc.endswith(")") and "/X" in desc or "/Q" in desc:
            L.append("     2    0.0100                           net1 (net)")
    arrival = t
    L.append(row(arrival, "data arrival time"))
    L.append("")
    L.append(row(edge, "clock clk (rise edge)", edge))
    L.append(row(edge, "clock source latency", 0.0))
    L.append(row(edge, "clk (in)", 0.0, "^", 0.1))
    L.append(row(edge + capture_ck, f"{end.split('/')[0]}/CLK (sg13cmos5l_dfrbpq_1)", capture_ck, "^", 0.1))
    L.append(row(edge + capture_ck - 0.25, "clock uncertainty", -0.25))
    L.append(row(edge + capture_ck - 0.35, "library setup time", -0.1))
    L.append(row(edge + capture_ck - 0.35, "data required time"))
    L.append("-" * 70)
    L.append(f"{slack:40.6f}   slack (MET)")
    return "\n".join(L) + "\n\n"


def test_parse_path_depth_and_shares():
    text = path("_1_", "_2_/D", [("_1_/Q (sg13cmos5l_dfrbpq_1)", 0.5), ("_3_/A (sg13cmos5l_nand2_1)", 0.1),
                                  ("_3_/Y (sg13cmos5l_nand2_1)", 0.2), ("_2_/D (sg13cmos5l_dfrbpq_1)", 0.05)],
                launch_ck=1.0, capture_ck=1.1, edge=16.6, slack=2.0)
    (p,) = sta_report.parse_paths(text)
    assert (p["start"], p["end"], p["slack"], p["depth"]) == ("_1_", "_2_", 2.0, 1)
    assert p["cell_delay"] == pytest.approx(0.7) and p["wire_delay"] == pytest.approx(0.15)
    assert p["capture_clock_latency"] == pytest.approx(1.1)


def pad_rpt(pad, inst, to_d, ck, ptype):
    return path(pad, inst + "/D", [(f"{pad} (in)", 0.0), (f"{inst}/D (sg13cmos5l_dfrbpq_1)", to_d)],
                launch_ck=0, capture_ck=ck, edge=16.6 if ptype == "max" else 0.0, slack=1.0, start_port=True,
                ptype=ptype)


def corner_dir(d, corner, ws_setup, ws_hold, judged):
    d.mkdir()
    (d / "metrics.txt").write_text(
        f"corner {corner}\ntiming__setup__ws {ws_setup}\ntiming__hold__ws {ws_hold}\n"
        f"timing__setup_r2r__ws {ws_setup}\ntiming__hold_r2r__ws {ws_hold}\nclock__skew__worst_setup 0.4\n"
        "clock__skew__worst_hold -0.4\ntiming__setup__tns 0.0\ntiming__hold__tns 0.0\ntiming__clock__fmax 68.9\n")
    (d / "annotation.rpt").write_text("Found 0 unannotated drivers.\nFound 0 partially unannotated drivers.\n")
    one = path("_1_", "_2_/D", [("_1_/Q (sg13cmos5l_dfrbpq_1)", 0.5), ("_2_/D (sg13cmos5l_dfrbpq_1)", 0.05)],
               launch_ck=1.0, capture_ck=1.0, edge=16.6, slack=ws_setup)
    (d / "setup.rpt").write_text(one)
    (d / "hold.rpt").write_text(one)
    (d / "first_stage_setup.rpt").write_text("### from _10_\nEndpoint   Required   Arrival   Slack\n"
                                             "_12_/D (sg13cmos5l_dfrbpq_1)   16.0000   1.0000   15.0000 (MET)\n"
                                             "### from _11_\n_13_/D (sg13cmos5l_dfrbpq_1)   16.0000   2.5000   13.5000 (MET)\n")
    (d / "hold_under_0p3.rpt").write_text("Endpoint   Required   Arrival   Slack\n"
                                          "_2_/D (sg13cmos5l_dfrbpq_1)   0.2000   0.3345   0.1345 (MET)\n")
    (d / "sram.rpt").write_text("### engine0 to_address setup\nEndpoint   Required   Arrival   Slack\n"
                                "u_sys.u_eng0.u_pmem.u_sram/A_ADDR[0] (RM_IHPSG13_1P_512x16_c2_bm_bist)   16.0000   "
                                "14.0000   2.0000 (MET)\n### engine1 to_address setup\nNo paths found.\n")
    for sub in ("pads_flow", "pads_nominal"):
        (d / sub).mkdir()
        (d / sub / "broken__max.rpt").write_text("Error: something OpenSTA printed instead\n")
        for (pad, inst), (dmin, dmax, ck) in judged.items():
            tag = f"{pad}__{inst}".replace("[", "_").replace("]", "")
            (d / sub / f"{tag}__max.rpt").write_text(pad_rpt(pad, inst, dmax, ck, "max"))
            (d / sub / f"{tag}__min.rpt").write_text(pad_rpt(pad, inst, dmin, ck, "min"))


def test_report(tmp_path):
    corner = "nom_slow_1p08V_125C"
    judged = {("ui_in[4]", "_10_"): (0.30, 0.40, 1.00), ("ui_in[5]", "_11_"): (0.50, 0.70, 1.05)}
    corner_dir(tmp_path / "c", corner, 2.0986644127658334, 0.6343423743607752, judged)
    (tmp_path / "metrics.csv").write_text(
        "Metric,Value\n"
        f"timing__setup__ws__corner:{corner},2.0986644127658334\ntiming__hold__ws__corner:{corner},0.6343423743607752\n"
        f"timing__setup_r2r__ws__corner:{corner},2.098665\ntiming__hold_r2r__ws__corner:{corner},0.634342\n"
        f"clock__skew__worst_setup__corner:{corner},0.4\nclock__skew__worst_hold__corner:{corner},-0.4\n"
        f"timing__setup__tns__corner:{corner},0.0\ntiming__hold__tns__corner:{corner},0.0\n"
        f"timing__clock__fmax__corner:{corner}__clock:clk,68.9\n")
    with open(tmp_path / "flops.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["instance", "cell", "rtl_name", "netlist_q_net", "block", "clock_leaf_net"])
        w.writerows([["_1_", "c", "u_sys.u_eng0.pc[0]", "", "engine 0 (Referee)", ""],
                     ["_2_", "c", "u_sys.u_eng0.ir[0]", "", "engine 0 (Referee)", ""]])
    (tmp_path / "pads.json").write_text(json.dumps({"ui_in[4]": [{"flop": "u_sys.u_edge.s1[0]", "instance": "_10_"}],
                                                    "ui_in[5]": [{"flop": "u_sys.u_edge.s1[1]", "instance": "_11_"}]}))
    (tmp_path / "contracts").mkdir()
    (tmp_path / "contracts" / "a.yaml").write_text("bus: {ppm: 100, skew: 5ns, vil: 0.242}\n")
    args = [sys.executable, str(ROOT / "tools/characterize/sta_report.py"), "--metrics-csv", str(tmp_path / "metrics.csv"),
            "--flops", str(tmp_path / "flops.csv"), "--contracts", str(tmp_path / "contracts"),
            "--pads-json", str(tmp_path / "pads.json"), "--out", str(tmp_path / "out"), str(tmp_path / "c")]
    r = subprocess.run(args, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    s = json.loads((tmp_path / "out" / "summary.json").read_text())
    c = s["corners"][corner]
    assert s["reproduced"] and c["compare"]["timing__setup_r2r__ws"]["diff_ps"] == pytest.approx(0.0, abs=0.001)
    # e = pad to D - clock latency: ch0 [0.30 - 1.00, 0.40 - 1.00], ch1 [0.50 - 1.05, 0.70 - 1.05]
    assert c["pad_skew"]["pads_flow"]["spread_ns"]["judge_channels_default_mux"] == pytest.approx(-0.35 - (-0.70))
    assert s["declared_bus_skew_ns"]["min"] == 5.0
    assert c["worst_setup"][0]["start"] == "u_sys.u_eng0.pc[0]"
    assert c["first_stage_setup_slack"]["u_sys.u_edge.s1[1]"]["min_ns"] == 13.5
    assert c["sram_paths"]["engine0 to_address setup"]["slack"] == 2.0
    assert c["sram_paths"]["engine1 to_address setup"] is None
    # an unreadable report is listed, and everything else is still computed
    assert c["pad_skew"]["pads_flow"]["unreadable"] == ["broken__max.rpt: 0 paths"]
    (tmp_path / "c" / "setup.rpt").write_text("garbage\n")
    r = subprocess.run(args, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    c = json.loads((tmp_path / "out" / "summary.json").read_text())["corners"][corner]
    assert any(e.startswith("worst_setup") for e in c["errors"]) and "pad_skew" in c
    # 2 ps off in the hold worst slack: not reproduced, and the difference is reported
    (tmp_path / "c" / "metrics.txt").write_text((tmp_path / "c" / "metrics.txt").read_text().replace(
        "timing__hold__ws 0.6343423743607752", "timing__hold__ws 0.6363423743607752"))
    r = subprocess.run(args, capture_output=True, text=True)
    assert r.returncode == 1, r.stdout + r.stderr
    c = json.loads((tmp_path / "out" / "summary.json").read_text())["corners"][corner]
    assert c["compare"]["timing__hold__ws"]["diff_ps"] == pytest.approx(2.0) and not c["compare"]["timing__hold__ws"]["ok"]


# ---------------------------------------------------------------------------- flow_logs.py
def test_sdc_comparison_normalises_and_lists_differences():
    import flow_logs
    flow = flow_logs.norm_sdc("# written\ncreate_clock -name clk -period 16.600000 [get_ports {clk}]\n"
                              "set_input_delay  3.3200 -clock [get_clocks {clk}] [get_ports {ui_in[0]}]\n")
    ours = flow_logs.norm_sdc("create_clock -name clk -period 16.6 [get_ports {clk}]\n"
                              "set_input_delay 3.3201 -clock [get_clocks {clk}] [get_ports {ui_in[0]}]\n")
    d = flow_logs.diff_sdc(flow, ours)
    assert d["common"] == 1 and not d["identical"]
    assert d["only_flow"] == ["set_input_delay 3.32 -clock [get_clocks {clk}] [get_ports {ui_in[0]}]"]


def test_def_components(tmp_path):
    import flow_logs
    (tmp_path / "a.def").write_text(
        "VERSION 5.8 ;\nUNITS DISTANCE MICRONS 1000 ;\nCOMPONENTS 2 ;\n"
        "    - _61480_ sg13cmos5l_dfrbpq_1 + PLACED ( 164160 690120 ) FS ;\n"
        "    - u_sys\\.u_eng0\\.u_pmem\\.u_sram RM_IHPSG13_1P_512x16_c2_bm_bist + FIXED ( 2880 3780 ) FS ;\n"
        "END COMPONENTS\n")
    c = flow_logs.parse_def(str(tmp_path / "a.def"))
    assert c["_61480_"] == ("sg13cmos5l_dfrbpq_1", 164.16, 690.12, "FS")
    assert c["u_sys.u_eng0.u_pmem.u_sram"][1:3] == (2.88, 3.78)
