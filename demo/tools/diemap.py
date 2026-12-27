#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Where every flip-flop of the hardened chip sits, and which register bit it is.

    python3 demo/tools/diemap.py NETLIST.v PLACED.def[.gz] Vchip___024root.h

Reads the gate-level netlist (tt_submission of a `gds` run) for the register each flip-flop holds (its Q net
keeps the RTL name), and the placed DEF of the same run for its position. Writes demo/sim/flops.inc (packs those
bits out of the simulated chip, one word per 32 flip-flops) and demo/web/die.json (position and block of each).
Both are committed: a build of the page needs neither the netlist nor the DEF."""

import collections
import gzip
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
P = "tt_um_shreyansh_referee__DOT__"

# Synthesis names a net after one of the wires it is: port and wire names -> the register behind them.
ALIAS = {
    "u_sys.et_rise_ts": "u_sys.u_edge.rise_ts", "u_sys.et_fall_ts": "u_sys.u_edge.fall_ts",
    "u_sys.et_rise_seen": "u_sys.u_edge.rise_seen", "u_sys.et_fall_seen": "u_sys.u_edge.fall_seen",
    "u_sys.et_rise_stale": "u_sys.u_edge.rise_stale", "u_sys.et_fall_stale": "u_sys.u_edge.fall_stale",
    "u_sys.et_last_fall": "u_sys.u_edge.last_fall", "missed": "u_sys.u_edge.missed",
    "u_sys.et_level": "u_sys.u_edge.s2", "u_sys.et_level3": "u_sys.u_edge.s3",
    "u_sys.out_val0": "u_sys.u_eng0.out_val", "u_sys.out_val1": "u_sys.u_eng1.out_val",
    "u_sys.crc_got_e0": "u_sys.u_eng0.crc_got_e", "u_sys.crc_got_e1": "u_sys.u_eng1.crc_got_e",
    "u_sys.crc_got_g0": "u_sys.u_eng0.crc_got_g", "u_sys.crc_got_g1": "u_sys.u_eng1.crc_got_g",
    "u_sys.u_eng0.g_verdict.u_verdict.m": "u_sys.u_eng0.j_m",
    "u_sys.u_eng0.g_verdict.u_verdict.width": "u_sys.u_eng0.j_blo",
    "u_sys.u_eng0.g_verdict.u_verdict.onesided": "u_sys.u_eng0.j_one",
    "h_crc": "u_host.q_wdata", "h_addr": "u_host.q_addr", "div": "u_host.div", "lost": "u_sys.u_eng0.lost_r",
    "rx_data": "u_rx.data", "h_raddr": "u_host.b1", "u_host.a": "u_host.b1", "u_host.vf_count": "u_sys.u_eng0.fv_n",
    "tx": "u_tx.tx", "rx_valid": "u_rx.valid", "rx_ferr": "u_rx.frame_err",
    "h_gwe": "u_host.q_gwe", "h_gcrc_we": "u_host.q_gcrc_we", "h_we": "u_host.q_we", "h_crc_we": "u_host.q_crc_we",
    "h_run": "u_host.q_run", "h_halt": "u_host.q_halt", "h_in_push": "u_host.q_in_push", "h_out_pop": "u_host.q_out_pop",
    "h_stats_latch": "u_host.q_slatch", "h_stats_clear": "u_host.q_sclr",
    "u_sys.et_clear_missed": "u_sys.u_eng0.start_r", "u_sys.run_start1": "u_sys.u_eng1.start_r",
}

# (first match wins) what a register is for: the page's legend
BLOCKS = [
    ("edges", r"u_edge\.|u_sys\.now|sync[12]"),
    ("snapshot", r"g_snap"),
    ("verdict", r"u_eng0\.(j_|bnd|X$|Y$|[FOETGKNV][XY]$|TS[XY]|TO[XY]$|TC[XY]$|TK[XY]$|NW[XY]$|SHB|cfg|AGE|fv)|g_verdict"),
    ("counters", r"u_eng0\.(st_|shadow|lost)"),
    ("referee", r"u_eng0\."),
    ("player", r"u_eng1\."),
    ("host", r"."),
]


def flops(netlist):
    for name, body in re.findall(r"sg13cmos5l_dfrbpq_[12] (\S+)\s*\((.*?)\);", netlist, re.S):
        q = re.search(r"\.Q\s*\((.*?)\)\s*[,)]", body + ")", re.S)[1].strip().lstrip("\\").strip()
        yield name.lstrip("\\"), q


def main(netlist, placed, header):
    text = Path(netlist).read_text()
    opened = gzip.open(placed, "rt") if placed.endswith(".gz") else open(placed)
    where, sram = {}, {}
    for line in opened:
        m = re.match(r"\s+- (\S+) (sg13cmos5l_dfrbpq_[12]|RM_IHPSG13\S+) .*?(?:PLACED|FIXED) \( (\d+) (\d+) \)", line)
        if m:
            (sram if m[2].startswith("RM_") else where)[m[1].replace("\\", "")] = (int(m[3]) / 1000, int(m[4]) / 1000)
        elif line.startswith("DIEAREA"):
            die = [int(v) / 1000 for v in re.findall(r"\d+", line)][2:]
    members = {}
    for m in re.finditer(r"^\s+(VlUnpacked<)?([CSIQ]Data|VlWide<\d+>)\s*/\*(\d+):0\*/(?:,\s*(\d+)>)?\s+(\w+);", Path(header).read_text(), re.M):
        members[m[5]] = (m[2], int(m[3]) + 1, int(m[4] or 0))

    def member(reg):
        n = P + reg.replace(".", "__DOT__")
        return n if n in members else None

    rows, lost, recoded = [], collections.Counter(), set()
    for cell, q in flops(text):
        m = re.fullmatch(r"(.*?)((?: ?\[\d+\])*)", q)
        base, idx = m[1], [int(i) for i in re.findall(r"\d+", m[2])]
        shift = 0
        g = re.fullmatch(r"u_sys\.g_pin\[(\d+)\]\.(owner|mode)|u_sys\.g_mux\[(\d+)\]\.src|u_sys\.(g_len1|g_en|g_vo)", re.sub(r" ?\[\d+\]$", "", q) if not q.endswith(("g_en", "g_vo")) else q)
        if g:  # fields of the global configuration words
            bit = idx[-1] if idx else 0
            if g[1]:
                p = int(g[1]); base, idx = "u_sys.glob", [2 + p // 4, 4 * (p % 4) + (2 if g[2] == "owner" else 0) + bit]
            elif g[3]:
                base, idx = "u_sys.glob", [6, 4 * int(g[3]) + bit]
            else:
                base, idx = "u_sys.glob", [7, {"g_len1": 4 + bit, "g_en": 15, "g_vo": 14}[g[4]]]
        if base == "u_sys.u_eng0.g_verdict.u_verdict.n":  # {j_bhi, j_blo[14:11]}
            base, idx = ("u_sys.u_eng0.j_bhi", [idx[0] - 4]) if idx[0] >= 4 else ("u_sys.u_eng0.j_blo", [idx[0] + 11])
        elif base == "u_sys.u_eng0.g_verdict.u_verdict.is_max":
            base, idx = "u_sys.u_eng0.j_blo", [10]
        elif base == "u_sys.u_eng0.g_verdict.u_verdict.hi":
            base = "?"
        c = re.fullmatch(r"u_sys\.u_eng0\.cfg", base)
        reg = ALIAS.get(base, base)
        n = member(reg)
        if n is None and c:
            n = member(f"u_sys.u_eng0.cfg__BRA__{idx[0]}__KET__")
            idx = idx[1:]
        if n is None:
            lost[base] += 1
            continue
        typ, width, depth = members[n]
        expr = f"root->{n}"
        if depth:
            expr += f"[{idx[0]}]"
            idx = idx[1:]
        bit = (idx[0] if idx else 0) + shift
        if bit >= width or reg in recoded:  # a state machine synthesis encoded one-hot: no bit of the RTL register
            recoded.add(reg)
            lost[base] += 1
            continue
        if typ.startswith("VlWide"):
            expr += f"[{bit // 32}]"
            bit %= 32
        x, y = where[cell]
        block = next(b for b, pat in BLOCKS if re.search(pat, reg))
        rows.append((block, reg, expr, bit, x, y))
    lost.update(r[1] for r in rows if r[1] in recoded)
    rows = [r for r in rows if r[1] not in recoded]
    order = [b for b, _ in BLOCKS]
    rows.sort(key=lambda r: (order.index(r[0]), r[1], r[2], r[3]))
    words = -(-len(rows) // 32)
    with open(HERE / "sim" / "flops.inc", "w") as f:
        f.write(f"// Generated by demo/tools/diemap.py: {len(rows)} placed flip-flops, 32 per word, in the order of web/die.json.\n")
        f.write(f"static const int FLOP_COUNT = {len(rows)}, FLOP_WORDS = {words};\nstatic inline void flops(uint32_t* w) {{\n")
        for k in range(words):
            groups = []  # runs of bits that keep their distance are copied together
            for j, r in enumerate(rows[32 * k:32 * k + 32]):
                if groups and groups[-1][0] == r[2] and r[3] - groups[-1][1] == j - groups[-1][2]:
                    groups[-1][3] = r[3]
                else:
                    groups.append([r[2], r[3], j, r[3]])
            f.write(f"  w[{k}] = " + " | ".join(
                f"(uint32_t)({e} >> {lo} & {hex((1 << hi - lo + 1) - 1)}u) << {j}" for e, lo, j, hi in groups) + ";\n")
        f.write("}\n")
    names, reg_of = [], []
    for r in rows:
        if not names or names[-1] != r[1]:
            names.append(r[1])
        reg_of.append(len(names) - 1)
    json.dump({"die": die, "cell": [12.48, 3.78], "sram": {("referee" if "eng0" in k else "player"): v for k, v in sram.items()},
               "blocks": order, "block": "".join(str(order.index(r[0])) for r in rows), "names": names, "name": reg_of,
               "x": [round(r[4], 1) for r in rows], "y": [round(r[5], 1) for r in rows]},
              open(HERE / "web" / "die.json", "w"), separators=(",", ":"))
    print(len(rows), "flip-flops placed;", collections.Counter(r[0] for r in rows), "without a register:", sum(lost.values()), dict(lost))


if __name__ == "__main__":
    main(*sys.argv[1:4])
