#!/usr/bin/env python3
"""The timing setup of one hardening run, rebuilt from its resolved.json.

    sta_env.py pdk-files <resolved.json>
        every PDK file the signoff STA read, one per line: the path inside the PDK
        (e.g. ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lib/..._slow_1p08V_125C.lib),
        plus the standard-cell LEF (for placement.py)
    sta_env.py corner <resolved.json> <corner> <pdk dir> <repo dir> <out.tcl>
        a Tcl file for sta.tcl: the liberty files of that corner, in the flow's order
        (standard cells, pad cells, then the SRAM macro), and every variable the
        flow's SDC reads, with the values the run used
    sta_env.py pads <pads.json> <out.tcl>
        from cdc.py's pads.json, `set ::char_pads {{pad instance} ...}`: every input
        pad and each first-stage flip-flop it reaches

How LibreLane 3.1.0's signoff STA (OpenROAD.STAPostPNR, scripts/openroad/sta/corner.tcl)
chooses its inputs, which this mirrors:
  - the SDC is PNR_SDC_FILE, else FALLBACK_SDC; SIGNOFF_SDC_FILE replaces it when set.
    For this design all three are checked here: the two user files must be null,
    so the SDC is FALLBACK_SDC, LibreLane's scripts/base.sdc, which reads the
    variables below from the environment;
  - the liberty files of a corner are CELL_LIBS and PAD_LIBS entries whose key
    matches the corner (fnmatch), then each macro's lib entries that match, because
    STA_MACRO_PRIORITIZE_NL only swaps a macro's lib for its netlist when the macro
    also has a SPEF, and this design's SRAM has none (checked here);
  - variables that are null in resolved.json are not set at all (base.sdc tests
    `info exists`).
Paths: /home/runner/.ciel/.../versions/<commit>/ becomes <pdk dir>/, and the run's
checkout (/home/runner/work/<repo>/<repo>/) becomes <repo dir>/.
Exit 0, or 2 on any error (a missing file, a setting this script does not know how
to mirror).
"""
import fnmatch
import json
import os
import re
import sys

SDC_VARS = ["CLOCK_PORT", "CLOCK_PERIOD", "IO_DELAY_CONSTRAINT", "MAX_FANOUT_CONSTRAINT",
            "MAX_TRANSITION_CONSTRAINT", "MAX_CAPACITANCE_CONSTRAINT", "SYNTH_DRIVING_CELL",
            "SYNTH_CLK_DRIVING_CELL", "OUTPUT_CAP_LOAD", "CLOCK_UNCERTAINTY_CONSTRAINT",
            "CLOCK_TRANSITION_CONSTRAINT", "TIME_DERATING_CONSTRAINT", "DESIGN_NAME"]
PDK_RX = re.compile(r"^/home/runner/\.ciel/ciel/[^/]+/versions/([0-9a-f]{40})/(.*)$")
REPO_RX = re.compile(r"^/home/runner/work/[^/]+/[^/]+/(.*)$")


class Bad(Exception):
    pass


def tcl(v):
    if isinstance(v, list):
        return "{" + " ".join(tcl(x) for x in v) + "}"
    if isinstance(v, bool):
        return "1" if v else "0"
    s = str(v)
    if re.fullmatch(r"[A-Za-z0-9_./:+\-]+", s):
        return s
    return "{" + s + "}"


def pdk_rel(path, commit=None):
    m = PDK_RX.match(path)
    if not m:
        raise Bad(f"not a PDK path: {path}")
    if commit and m.group(1) != commit:
        raise Bad(f"{path} is not at the PDK commit {commit}")
    return m.group(2)


def check_sdc(cfg):
    for k in ("PNR_SDC_FILE", "SIGNOFF_SDC_FILE"):
        if cfg.get(k) is not None:
            raise Bad(f"{k} is set ({cfg[k]}): this run did not use LibreLane's fallback SDC; mirror it first")
    fb = cfg.get("FALLBACK_SDC") or ""
    if not fb.endswith("/librelane/scripts/base.sdc"):
        raise Bad(f"FALLBACK_SDC is {fb!r}, not LibreLane's scripts/base.sdc")
    if cfg.get("STA_EXTRA_CORNER_TCL_FILE") is not None or cfg.get("EXTRA_LIBS") is not None \
            or cfg.get("EXTRA_SPEFS") is not None:
        raise Bad("STA_EXTRA_CORNER_TCL_FILE / EXTRA_LIBS / EXTRA_SPEFS are set: not mirrored")
    return fb


def corner_libs(cfg, corner):
    """(PDK-relative liberty paths, repo-relative macro liberty paths) of one corner, in order."""
    commit = json_commit(cfg)
    pdk = []
    for key in ("CELL_LIBS", "PAD_LIBS"):
        for pat, files in (cfg.get(key) or {}).items():
            if fnmatch.fnmatchcase(corner, pat):
                pdk += [pdk_rel(f, commit) for f in files]
    macros = []
    for name, m in (cfg.get("MACROS") or {}).items():
        if cfg.get("STA_MACRO_PRIORITIZE_NL") and m.get("nl") and m.get("spef"):
            raise Bad(f"macro {name} has a netlist and a SPEF: the flow timed it from those, not mirrored")
        for pat, files in (m.get("lib") or {}).items():
            if fnmatch.fnmatchcase(corner, pat):
                for f in files:
                    r = REPO_RX.match(f)
                    if not r:
                        raise Bad(f"macro lib outside the checkout: {f}")
                    macros.append(r.group(1))
    if not pdk:
        raise Bad(f"no standard-cell liberty for corner {corner}")
    if not macros:
        raise Bad(f"no macro liberty for corner {corner}")
    return pdk, macros


def json_commit(cfg):
    m = PDK_RX.match(cfg.get("PDK_ROOT", "") + "/x")
    if not m:
        raise Bad(f"cannot read the PDK commit from PDK_ROOT {cfg.get('PDK_ROOT')}")
    return m.group(1)


def main(argv):
    if len(argv) >= 3 and argv[1] == "pdk-files":
        cfg = json.load(open(argv[2]))
        check_sdc(cfg)
        files = []
        for corner in cfg["STA_CORNERS"]:
            p, _ = corner_libs(cfg, corner)
            files += [f for f in p if f not in files]
        files += [pdk_rel(f, json_commit(cfg)) for f in cfg["CELL_LEFS"]]
        print("\n".join(files))
        return 0
    if len(argv) == 4 and argv[1] == "pads":
        pads = json.load(open(argv[2]))
        pairs = [f"{{{tcl(p)} {tcl(f['instance'])}}}" for p, fl in sorted(pads.items()) for f in fl]
        if not pairs:
            raise Bad("no first-stage flip-flops in " + argv[2])
        open(argv[3], "w").write("set ::char_pads {" + " ".join(pairs) + "}\n")
        return 0
    if len(argv) == 7 and argv[1] == "corner":
        _, _, rj, corner, pdkdir, repo, out = argv
        cfg = json.load(open(rj))
        if corner not in cfg["STA_CORNERS"]:
            raise Bad(f"{corner} is not one of the run's STA_CORNERS {cfg['STA_CORNERS']}")
        fb = check_sdc(cfg)
        pdk, macros = corner_libs(cfg, corner)
        libs = [os.path.join(pdkdir, p) for p in pdk] + [os.path.join(repo, m) for m in macros]
        for f in libs:
            if not os.path.isfile(f):
                raise Bad(f"missing {f}")
        lines = [f"# generated by sta_env.py from {os.path.basename(rj)} for corner {corner}",
                 f"set ::char_corner {tcl(corner)}",
                 f"set ::char_libs {tcl(libs)}",
                 f"set ::char_flow_sdc {tcl(fb)}"]
        for k in SDC_VARS:
            v = cfg.get(k)
            if v is None:
                lines.append(f"catch {{unset ::env({k})}}  ;# null in resolved.json: not set, as in the flow")
            else:
                lines.append(f"set ::env({k}) {tcl(v)}")
        lines.append("set ::env(OPENLANE_SDC_IDEAL_CLOCKS) 0  ;# STAPostPNR sets this")
        open(out, "w").write("\n".join(lines) + "\n")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except Bad as e:
        print(f"sta_env.py: {e}")
        sys.exit(2)
    except Exception as e:
        print(f"sta_env.py: error: {e!r}")
        sys.exit(2)
