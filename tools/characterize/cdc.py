#!/usr/bin/env python3
"""Asynchronous inputs, clock and resets of the hardened netlist: a structural audit.

    cdc.py <netlist.json> <stdcell.lib> <out dir>

<netlist.json> comes from netlist_json.sh (Yosys, the netlist unflattened and
unoptimised). The liberty file gives the cells' pins and logic functions (any
corner). The checks, each on the netlist itself, not on the RTL:

  pads          every input pad bit (all but clk) is followed forward through
                combinational cells to every flip-flop it reaches. Each flip-flop
                whose D it reaches is a first-stage (synchronizer) flop. The set
                must be exactly the one the RTL documents (EXPECT below): one pad
                may feed several first-stage flops on purpose (a uio pin is both
                an engine input and a possible judge channel; ui_in[3] is both the
                host UART RX and engine input 11). A pad reaching anything else (a
                clock or reset pin, the SRAM, an output) is a finding.
  first stage   for each first-stage flop: every source of its D input must be a
                pad the RTL names for it, the synchronous reset rst_s, or (for the
                judge channels) the channel's select register. Ternary simulation
                of the D logic then shows, for EVERY select value, that D equals
                the selected pad while every other pad is unknown (X): the mux is
                the RTL's, and a pad that is not selected cannot move D at all,
                not even as a glitch, in the cells' logic model. In reset, D is
                the reset value whatever the pads do.
  readers       each first-stage flop's output is followed to every flip-flop
                that reads it; the set must be the documented one.
  chains        from each first-stage flop, the flops that copy it unchanged
                (s1 -> s2 -> s3) form its synchronizer chain.
  reconvergence for a pad with more than one chain, every flip-flop or pin that
                reads two of them in one combinational stage: where two copies of
                one pad that were synchronized separately meet (and may disagree
                for a cycle). Listed and matched against the RTL's documented
                handling; an undocumented pair is a finding.
  clock         every flip-flop clock pin and the SRAM clocks reach the pad clk
                through buffers only (no gated or generated clock, no inversion),
                and the clock net feeds nothing but clock pins and buffers.
  resets        every asynchronous reset / set pin is tied so that it is never
                active (the design's resets are synchronous, by the RTL).
  cells         no latches, clock-gating cells or unknown cells.

It writes cdc.json (everything, machine readable), cdc.md (the report),
flops.csv (every flip-flop: instance, cell, RTL name, block) and pads.json (the
first-stage flops per judged input, for the timing scripts).
Exit: 0 nothing flagged, 1 findings (listed), 2 an error.
"""
import csv
import json
import os
import re
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netgraph import SRAM, Liberty, Netlist  # noqa: E402

RUN = {"rst_s": 1}    # the synchronized reset, released (src/project.v: rst_s is rst_n after two flops)
RESET = {"rst_s": 0}


def expectations():
    """The documented structure, from the RTL. Each first-stage flop: the pads and
    select bits its D may depend on; cases (select values -> pad D must equal);
    its value in reset; the flops that may read it (each a list of accepted
    netlist names: the netlist keeps one of several aliases); its chain kind;
    and where the RTL says so."""
    fs = {}
    for i in range(12):
        pad = f"uio_in[{i}]" if i < 8 else f"ui_in[{i - 8}]"
        fs[f"u_sys.sync1[{i}]"] = dict(
            pads=[pad], select=[], cases=[({}, pad)], run=RUN, reset=0,
            readers=[[f"u_sys.sync2[{i}]"]], kind="engine",
            what=f"engine input {i} (both engines), stage 1",
            ref="src/engine_sys.v: sync1 <= {ui_in[3:0], uio_in}; sync2 <= sync1")
    for p in range(4):
        sel = [f"u_sys.g_mux[{p}].src[{b}]" for b in range(4)]
        cases = []
        for v in range(16):
            pad = f"ui_in[{4 + p}]" if v == 0 else f"uio_in[{((v & 7) - 1) % 8}]"
            cases.append(({sel[b]: (v >> b) & 1 for b in range(4)}, pad))
        fs[f"u_sys.u_edge.s1[{p}]"] = dict(
            pads=[f"ui_in[{4 + p}]"] + [f"uio_in[{k}]" for k in range(8)], select=sel, cases=cases,
            run=RUN, reset=0,
            readers=[[f"u_sys.u_edge.s2[{p}]", f"u_sys.et_level[{p}]"],
                     [f"u_sys.u_edge.missed[{p}]", f"u_sys.et_missed[{p}]", f"missed[{p}]"]],
            kind="edge", what=f"judge channel {p} (edge_ts), stage 1, after the channel mux",
            ref="src/engine_sys.v g_mux: ch_raw = src == 0 ? ui_in[4+p] : uio_in[src[2:0]-1], src = global word 6; "
                "src/edge_ts.v: s1 <= pins; readers s2 and missed (docs/edge_ts.md, 'Who reads the first synchronizer flop')")
    fs["u_rx.s1"] = dict(pads=["ui_in[3]"], select=[], cases=[({}, "ui_in[3]")], run=RUN, reset=1,
                         readers=[["u_rx.s2"]], kind="uart", what="host UART RX, stage 1",
                         ref="src/uart_rx.v: {s1, s2, h1, h2} <= {rx, s1, s2, h1}, reset to 1; 'Nothing but s1 ever looks at the raw pin'")
    fs["rst_m"] = dict(pads=["rst_n"], select=[], cases=[({}, "rst_n")], run={}, reset=None,
                       readers=[["rst_s"]], kind="reset", what="reset synchronizer, stage 1",
                       ref="src/project.v: rst_m <= rst_n; rst_s <= rst_m (no reset of their own: they ARE the reset)")
    return fs


# Where two separately synchronized copies of one pad meet, and what the RTL says about it.
RECONV = {
    ("edge", "engine"): ("documented",
                         "docs/edge_ts.md, 'Who reads the first synchronizer flop', 'A second synchronizer': when a "
                         "judge channel watches a uio pin, the engines' own input synchronizer samples it too; a program "
                         "that reads the pin both ways may see the two disagree for a cycle, by design; WAITP on "
                         "inputs 12-15 reads the judge channels' own synchronizer"),
    ("edge", "edge"): ("within the proof's model",
                       "two judge channels can select the same uio pin; formal/edge_ts.sby treats each channel as its "
                       "own pin with its own metastable outcome, so two channels on one pad are two pins whose edges "
                       "coincide, each stamped within the proved bounds; the pair is not named in the docs"),
    # ("engine", "uart") is deliberately absent: ui_in[3] reaches both sync1[11] and u_rx.s1, and nothing
    # documents what happens where those two copies meet, so a meeting point would be a finding
}

# display names: the netlist keeps one alias of a net; these are the RTL's names for it
ALIAS = [(re.compile(r"^u_sys\.et_level\[(\d)\]$"), r"u_sys.u_edge.s2[\1]"),
         (re.compile(r"^u_sys\.et_level3\[(\d)\]$"), r"u_sys.u_edge.s3[\1]"),
         (re.compile(r"^missed\[(\d)\]$"), r"u_sys.u_edge.missed[\1]")]


def rtl(name):
    for rx, rep in ALIAS:
        if rx.match(name):
            return rx.sub(rep, name)
    return name


def block(name):
    n = rtl(name)
    for pre, b in (("u_sys.u_eng0.", "engine 0 (Referee)"), ("u_sys.u_eng1.", "engine 1 (Player)"),
                   ("u_sys.u_edge.", "edge_ts"), ("u_sys.", "engine_sys"), ("u_rx.", "uart_rx"),
                   ("u_tx.", "uart_tx"), ("u_host.", "host_port"), ("rst_", "reset synchronizer")):
        if n.startswith(pre):
            return b
    if n.startswith("?"):
        return "no RTL name (synthesis-generated)"
    return "top-level wire (driven inside a submodule)"


def pattern(name):
    return re.sub(r"\[\d+\]", "[*]", rtl(name))


class Audit:
    def __init__(self, nl):
        self.nl = nl
        self.bad = []       # findings: (check, text)
        self.notes = []
        self.ff = nl.flops()
        self.fname = {f: nl.flop_name(f) for f in self.ff}
        self.by_name = defaultdict(list)
        for f, n in self.fname.items():
            self.by_name[n].append(f)
        self.E = expectations()
        self.out = {}

    def flag(self, check, text):
        self.bad.append((check, text))

    # flip-flop pins: every data pin (a scan flop has D, SCD and SCE), the true output(s)
    def d_cone(self, f):
        data, _, _ = self.nl.seq_pins(f)
        srcs, passed = set(), set()
        for p in sorted(data):
            s, c = self.nl.cone(self.nl.pin(f, p))
            srcs |= s
            passed |= c
        return srcs, passed

    def single_d(self, f):
        """The data pin's net when the next state is that one pin (a plain D flip-flop), else None."""
        nxt = self.nl.lib.cells[self.nl.cells[f][0]].seq.get("next")
        return self.nl.pin(f, nxt.tree[1]) if nxt is not None and nxt.tree[0] == "var" else None

    def q_true(self, f):
        """The outputs that carry the stored value itself (function IQ), not its inverse."""
        lc = self.nl.lib.cells[self.nl.cells[f][0]]
        pins = [o for o in lc.outputs if o in lc.funcs and lc.funcs[o].tree == ("var", "IQ")] or \
               [o for o in lc.outputs if o == "Q"]
        return [self.nl.pin(f, o) for o in pins if self.nl.pin(f, o) is not None]

    def endpoint_name(self, e):
        inst, port = e
        if inst == "<out>":
            return f"output {port}"
        k = self.nl.kind.get(inst)
        if k == "ff":
            return self.fname[inst]
        return f"{inst}.{port} ({self.nl.cells[inst][0]})"

    def bit_of(self, name):
        """Net of a pad or of a flip-flop's Q, by name."""
        for pname, (d, bits) in self.nl.ports.items():
            for i, b in enumerate(bits):
                if (pname if len(bits) == 1 else f"{pname}[{i}]") == name:
                    return b
        fl = self.by_name.get(name)
        if fl and len(fl) == 1:
            return self.q_true(fl[0])[0]
        raise KeyError(f"no pad or single flip-flop named {name}")

    def src_name(self, s):
        inst, port = s
        if inst == "<in>":
            return port
        if inst == "const":
            return f"constant {port}"
        if inst == "undriven":
            return f"undriven net {port}"
        k = self.nl.kind.get(inst)
        if k == "ff":
            return self.fname[inst]
        return f"{inst}.{port} ({k})"

    # -- cells, clock, resets ---------------------------------------------------
    def cells(self):
        kinds = Counter(self.nl.kind.values())
        types = Counter(self.nl.cells[i][0] for i in self.ff)
        for i, k in self.nl.kind.items():
            if k in ("latch", "icg", "unknown"):
                self.flag("cells", f"{i}: {self.nl.cells[i][0]} is a cell of kind '{k}' (latch, clock gate or unknown)")
        srams = [i for i, k in self.nl.kind.items() if k == "sram"]
        self.out["cells"] = {"kinds": dict(kinds), "flip_flop_types": dict(types), "srams": sorted(srams)}

    def trace_clock(self, b):
        """Follow a clock pin's net back to its root. (root, buffers, inverters, problem)"""
        bufs = invs = 0
        seen = set()
        while True:
            if not isinstance(b, int):
                return f"constant {b}", bufs, invs, "tied to a constant"
            if b in seen:
                return None, bufs, invs, "loop"
            seen.add(b)
            d = self.nl.driver.get(b)
            if d is None:
                return None, bufs, invs, "undriven"
            inst, port = d
            if inst == "<in>":
                return port, bufs, invs, None if port == "clk" else f"driven by the pad {port}, not clk"
            bl = self.nl.buffer_like(inst) if self.nl.kind.get(inst) == "comb" else None
            if bl is None:
                k = self.nl.kind.get(inst)
                return None, bufs, invs, f"driven by {inst} ({self.nl.cells[inst][0]}, {k}): a gated or generated clock"
            if bl == "buf":
                bufs += 1
            else:
                invs += 1
            t, con, _ = self.nl.cells[inst]
            b = con[self.nl.lib.cells[t].inputs[0]][0]

    def clock(self):
        depth = Counter()
        sram_clk = {}
        clock_pins = set()
        for f in self.ff:
            _, ck, _ = self.nl.seq_pins(f)
            for p in ck:
                clock_pins.add((f, p))
                root, bufs, invs, prob = self.trace_clock(self.nl.pin(f, p))
                if prob:
                    self.flag("clock", f"{self.fname[f]} ({f}).{p}: {prob}")
                    continue
                lc = self.nl.lib.cells[self.nl.cells[f][0]]
                neg = lc.seq["clock"].tree[0] == "not"
                if (invs % 2 == 1) != neg:
                    self.flag("clock", f"{self.fname[f]} ({f}): clocked on the falling edge of clk")
                depth[bufs + invs] += 1
        for i, k in self.nl.kind.items():
            if k != "sram":
                continue
            for p in ("A_CLK", "A_BIST_CLK"):
                b = self.nl.pin(i, p)
                clock_pins.add((i, p))
                cv = self.nl.const_value(b)
                if cv is not None:
                    sram_clk[f"{i}.{p}"] = f"tied to {cv}"
                    if p == "A_CLK":
                        self.flag("clock", f"{i}.A_CLK tied to a constant")
                    continue
                root, bufs, invs, prob = self.trace_clock(b)
                sram_clk[f"{i}.{p}"] = prob or f"clk through {bufs} buffers, {invs} inverters"
                if prob or invs % 2:
                    self.flag("clock", f"{i}.{p}: {prob or 'inverted clock'}")
                if p == "A_BIST_CLK" and not prob:
                    self.notes.append(f"{i}.A_BIST_CLK is clocked (BIST clock connected to clk)")
        # the clock tree feeds only clock pins, buffers, inverters and antenna diodes
        clk = self.nl.ports["clk"][1][0]
        todo, seen, tree_bufs, stray = [clk], set(), 0, []
        while todo:
            b = todo.pop()
            if b in seen:
                continue
            seen.add(b)
            for inst, port in self.nl.loads.get(b, []):
                if inst == "<out>":
                    stray.append(f"output {port}")
                    continue
                k = self.nl.kind.get(inst)
                if (inst, port) in clock_pins or k == "sink":
                    continue
                if k == "comb" and self.nl.buffer_like(inst):
                    tree_bufs += 1
                    todo += self.nl.outputs_of(inst)
                    continue
                stray.append(f"{inst}.{port} ({self.nl.cells[inst][0]})")
        for s in stray:
            self.flag("clock", f"the clock net reaches a data pin: {s}")
        self.out["clock"] = {"flip_flop_clock_depth": dict(sorted(depth.items())), "sram_clock_pins": sram_clk,
                             "clock_tree_buffers": tree_bufs, "clock_used_as_data": stray}

    def resets(self):
        tied = Counter()
        for f in self.ff:
            t = self.nl.cells[f][0]
            lc = self.nl.lib.cells[t]
            env = {}
            _, _, asyn = self.nl.seq_pins(f)
            if not asyn:
                tied["none"] += 1
                continue
            for p in asyn:
                env[p] = self.nl.const_value(self.nl.pin(f, p))
            for k in ("clear", "preset"):
                if k in lc.seq:
                    v = lc.seq[k].eval(env)
                    if v != 0:
                        self.flag("resets", f"{self.fname[f]} ({f}): asynchronous {k} is "
                                  f"{'active' if v == 1 else 'not tied to a constant'} ({env})")
                    else:
                        tied[f"{k} tied inactive"] += 1
        self.out["async_resets"] = dict(tied)

    # -- pads and synchronizers -----------------------------------------------
    def pads(self):
        E = self.E
        expect_pad = defaultdict(list)
        for f, s in E.items():
            for p in s["pads"]:
                expect_pad[p].append(f)
        pads_out = {}
        first = {}    # flop instance -> first-stage name
        for pname, (d, bits) in sorted(self.nl.ports.items()):
            if d != "input" or pname == "clk":
                continue
            for i, b in enumerate(bits):
                pad = pname if len(bits) == 1 else f"{pname}[{i}]"
                ends, passed = self.nl.forward([b])
                fs, other, diodes = set(), [], []
                for inst, port in sorted(ends, key=str):
                    k = self.nl.kind.get(inst)
                    if k == "ff":
                        data, ck, asyn = self.nl.seq_pins(inst)
                        if port in data:
                            fs.add(inst)
                            continue
                        other.append(f"{self.fname[inst]}.{port} ({'clock' if port in ck else 'asynchronous reset'} pin)")
                    elif k == "sink":
                        diodes.append(inst)
                    else:
                        other.append(self.endpoint_name((inst, port)))
                names = sorted(self.fname[f] for f in fs)
                for n, k in Counter(names).items():
                    if k > 1:
                        self.flag("pads", f"{pad}: {k} flip-flops carry the first-stage name {n} (duplicated by synthesis?)")
                for o in other:
                    self.flag("pads", f"{pad} reaches {o} combinationally")
                want = sorted(expect_pad.get(pad, []))
                for n in sorted(set(want) - set(names)):
                    self.flag("pads", f"{pad}: the documented first-stage flop {n} is missing")
                for n in sorted(set(names) - set(want)):
                    self.flag("pads", f"{pad} reaches the D input of {n}, which is not a documented first-stage flop for it")
                for f in fs:
                    first[f] = self.fname[f]
                pads_out[pad] = {"first_stage": names, "first_stage_instances": sorted(fs, key=lambda f: self.fname[f]),
                                 "expected": want, "other_endpoints": other, "antenna_diodes": diodes,
                                 "cells_passed": dict(Counter(self.nl.cells[c][0] for c in passed))}
                if not want and not names and not other:
                    self.notes.append(f"{pad} is not used by the logic (only antenna diodes: {len(diodes)})")
        self.out["pads"] = pads_out
        self.first = first

    def first_stage(self):
        res = {}
        for name in self.E:
            k = len(self.by_name.get(name, []))
            if k > 1:
                self.flag("first stage", f"{name}: {k} flip-flops carry this name (a first stage must be one flip-flop)")
        for f, name in sorted(self.first.items(), key=lambda x: x[1]):
            spec = self.E.get(name)
            r = {"instance": f, "cell": self.nl.cells[f][0], "what": spec["what"] if spec else None,
                 "rtl_ref": spec["ref"] if spec else None}
            res[name] = r
            srcs, passed = self.d_cone(f)
            sn = sorted(self.src_name(s) for s in srcs)
            r["d_sources"] = sn
            r["d_cells"] = dict(Counter(self.nl.cells[c][0] for c in passed))
            r["d_cell_count"] = len(passed)
            if spec is None:
                continue
            allowed = set(spec["pads"]) | set(spec["select"]) | set(spec["run"])
            for s in sn:
                if s not in allowed:
                    self.flag("first stage", f"{name}: D depends on {s}, which is neither its pad(s), its select "
                              f"register nor the synchronous reset")
            for s in spec["select"]:
                if s not in sn:
                    self.flag("first stage", f"{name}: the select bit {s} does not reach D")
            # ternary simulation: every case, every pad not selected unknown
            d = self.single_d(f)
            checked, fails = 0, []
            if d is None:
                self.flag("first stage", f"{name}: not a plain D flip-flop ({self.nl.cells[f][0]}); the ternary check needs one")
                continue
            try:
                base = {self.bit_of(k): v for k, v in spec["run"].items()}
                for sel, pad in spec["cases"]:
                    for v in (0, 1):
                        assign = dict(base)
                        assign.update({self.bit_of(k): x for k, x in sel.items()})
                        assign[self.bit_of(pad)] = v   # every other pad: X (unassigned)
                        got = self.nl.simulate(d, assign)
                        checked += 1
                        if got != v:
                            fails.append(f"select {sel or '-'}, {pad} = {v}: D = {'X' if got is None else got}")
                if spec["reset"] is not None:
                    assign = {self.bit_of(k): v for k, v in RESET.items()}
                    got = self.nl.simulate(d, assign)
                    checked += 1
                    if got != spec["reset"]:
                        fails.append(f"in reset (rst_s = 0, every pad X): D = {'X' if got is None else got}, not {spec['reset']}")
            except KeyError as e:
                fails.append(f"cannot check: {e}")
            r["ternary_cases"] = checked
            r["ternary_failures"] = fails
            for x in fails:
                self.flag("first stage", f"{name}: {x}")
        self.out["first_stage"] = res

    def readers_and_chains(self):
        res, chains = {}, {}
        rst_s = set(self.by_name.get("rst_s", []))
        for f, name in sorted(self.first.items(), key=lambda x: x[1]):
            spec = self.E.get(name)
            ends, _ = self.nl.forward(self.nl.q_bits(f))
            readers = sorted({self.endpoint_name(e) for e in ends if self.nl.kind.get(e[0]) != "sink"})
            res[name] = readers
            if spec:
                acc = spec["readers"]
                for rd in readers:
                    if not any(rd in a for a in acc):
                        self.flag("readers", f"{name} is read by {rtl(rd)}, which is not a documented reader")
                for a in acc:
                    if not any(rd in a for rd in readers):
                        self.flag("readers", f"{name}: the documented reader {a[0]} does not read it")
            # chain: flops that copy the last stage unchanged (D = last stage while running)
            chain, last = [f], f
            while True:
                nxt = []
                ends, _ = self.nl.forward(self.nl.q_bits(last))
                for inst, port in ends:
                    if self.nl.kind.get(inst) != "ff" or inst in chain or self.single_d(inst) is None \
                            or self.nl.pin(inst, port) != self.single_d(inst):
                        continue
                    srcs, _ = self.d_cone(inst)
                    if not all(s[0] in (last, "const") or s[0] in rst_s for s in srcs):
                        continue
                    run = {q: 1 for r in rst_s for q in self.q_true(r)} if name != "rst_m" else {}
                    qs = self.q_true(last)
                    if qs and all(self.nl.simulate(self.single_d(inst), {**run, **{q: v for q in qs}}) == v
                                  for v in (0, 1)):
                        nxt.append(inst)
                if len(nxt) != 1:
                    break
                chain.append(nxt[0])
                last = nxt[0]
            chains[f] = chain
        self.out["readers"] = res
        self.out["chains"] = {self.fname[f]: [rtl(self.fname[x]) for x in c] for f, c in chains.items()}
        self.chains = chains

    def reconvergence(self):
        kind_of = {f: (self.E.get(self.fname[f]) or {}).get("kind", "?") for f in self.chains}
        reach = {}
        for f, c in self.chains.items():
            ends, _ = self.nl.forward([b for x in c for b in self.nl.q_bits(x)])
            reach[f] = {e for e in ends if self.nl.kind.get(e[0]) != "sink" and e[0] not in c}
        res = {}
        seen_pairs = {}
        for pad, p in self.out["pads"].items():
            insts = p["first_stage_instances"]
            if len(insts) < 2:
                continue
            pairs = []
            for a in range(len(insts)):
                for b in range(a + 1, len(insts)):
                    fa, fb = insts[a], insts[b]
                    key = tuple(sorted((fa, fb)))
                    if key not in seen_pairs:
                        meet = reach[fa] & reach[fb]
                        pat = Counter(pattern(self.endpoint_name(e)) for e in meet)
                        seen_pairs[key] = (len(meet), pat)
                    n, pat = seen_pairs[key]
                    kinds = tuple(sorted((kind_of[fa], kind_of[fb])))
                    status, why = RECONV.get(kinds, ("UNDOCUMENTED", ""))
                    if n and status == "UNDOCUMENTED":
                        self.flag("reconvergence", f"{pad}: copies {self.fname[fa]} and {self.fname[fb]} meet at {n} "
                                  f"pins ({', '.join(k for k, _ in pat.most_common(3))}), and the RTL does not document it")
                    pairs.append({"a": rtl(self.fname[fa]), "b": rtl(self.fname[fb]), "kinds": list(kinds),
                                  "meeting_pins": n, "by_name": dict(pat.most_common()),
                                  "status": status if n else "do not meet within one stage", "why": why if n else ""})
            res[pad] = pairs
        self.out["reconvergence"] = res

    def table(self, path):
        rows = []
        for f in sorted(self.ff, key=lambda x: self.fname[x]):
            n = self.fname[f]
            rows.append([f, self.nl.cells[f][0], rtl(n), n, block(n), self.nl.name(self.nl.pin(f, "CLK"))])
        with open(path, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["instance", "cell", "rtl_name", "netlist_q_net", "block", "clock_leaf_net"])
            w.writerows(rows)
        self.out["flops_by_block"] = dict(Counter(r[4] for r in rows))
        unnamed = [r for r in rows if r[2].startswith("?")]
        un = []
        for r in unnamed:
            f = r[0]
            srcs, _ = self.d_cone(f)
            ends, _ = self.nl.forward(self.nl.q_bits(f))
            un.append({"instance": f, "d_from": sorted({pattern(self.src_name(s)) for s in srcs}),
                       "read_by": sorted({pattern(self.endpoint_name(e)) for e in ends
                                          if self.nl.kind.get(e[0]) != "sink"})})
        self.out["unnamed_flops"] = un

    def pads_for_sta(self, path):
        """First-stage D pins of every judged or engine input, for the timing scripts."""
        out = {}
        for pad, p in self.out["pads"].items():
            out[pad] = [{"flop": rtl(n), "instance": i, "pin": "D"}
                        for n, i in zip(p["first_stage"], p["first_stage_instances"])]
        with open(path, "w") as fh:
            json.dump(out, fh, indent=1)


def report(a, path):
    o = a.out
    L = []
    w = L.append
    w("# Asynchronous inputs, clock and resets: netlist audit\n")
    w(f"Flip-flops: {len(a.ff)}. Cells by kind: {o['cells']['kinds']}. Flip-flop types: {o['cells']['flip_flop_types']}.\n")
    w(f"**Findings: {len(a.bad)}.**" + ("" if a.bad else " Nothing flagged.") + "\n")
    for c, t in a.bad:
        w(f"- [{c}] {t}")
    w("\n## Per pad: first-stage flops\n")
    w("| Pad | First-stage flops (netlist) | As documented | Cells passed (pad to all its first-stage D pins) |")
    w("|---|---|---|---|")
    for pad, p in o["pads"].items():
        ok = "yes" if sorted(p["first_stage"]) == sorted(p["expected"]) and not p["other_endpoints"] else "**NO**"
        cells = ", ".join(f"{k.replace('sg13cmos5l_', '')} {v}" for k, v in sorted(p["cells_passed"].items()))
        fsn = ", ".join(rtl(n) for n in p["first_stage"]) or "none"
        w(f"| {pad} | {fsn} | {ok} | {cells or '-'} |")
    w("\n## Per first-stage flop: what reaches D, who reads Q\n")
    w("| Flop | Instance | D depends on | Logic in front of D | Ternary check | Read by |")
    w("|---|---|---|---|---|---|")
    for n, r in o["first_stage"].items():
        cells = ", ".join(f"{k.replace('sg13cmos5l_', '')} {v}" for k, v in sorted(r["d_cells"].items()))
        srcs = ", ".join(r["d_sources"])
        tern = f"{r.get('ternary_cases', 0)} cases, {len(r.get('ternary_failures', []))} failures"
        rd = ", ".join(rtl(x) for x in o["readers"][n])
        w(f"| {rtl(n)} | {r['instance']} | {srcs} | {cells or 'a wire'} | {tern} | {rd} |")
    w("\n## Synchronizer chains (flops that copy the first stage unchanged)\n")
    for n, c in o["chains"].items():
        w(f"- {rtl(n)}: {' -> '.join(c)}")
    w("\n## Reconvergence: where two synchronized copies of one pad meet (within one combinational stage)\n")
    w("Rows that differ only in the pad or the channel index are merged.\n")
    w("| Pads | Copy A | Copy B | Pins where they meet (each pair) | Status |")
    w("|---|---|---|---|---|")
    groups = defaultdict(list)
    for pad, pairs in o["reconvergence"].items():
        for q in pairs:
            key = (pattern(q["a"]), pattern(q["b"]), q["meeting_pins"],
                   tuple(q["by_name"].items()), q["status"])
            groups[key].append((pad, q["a"], q["b"]))
    for (pa, pb, n, by, st), rows in groups.items():
        pads = sorted({r[0] for r in rows})
        top = "; ".join(f"{k} x{v}" for k, v in by)
        w(f"| {', '.join(pads)} | {pa} | {pb} | {n}{': ' + top if top else ''} | {st} ({len(rows)} pairs) |")
    whys = {tuple(q["kinds"]): (q["status"], q["why"]) for pairs in o["reconvergence"].values() for q in pairs if q["why"]}
    for k, (s, why) in sorted(whys.items()):
        w(f"\n- {' / '.join(k)} ({s}): {why}")
    w("\n## Clock\n")
    c = o["clock"]
    w(f"Every flip-flop clock pin reaches clk through buffers only: depth (buffers) -> flops: {c['flip_flop_clock_depth']}. "
      f"SRAM clock pins: {c['sram_clock_pins']}. Clock-tree buffers: {c['clock_tree_buffers']}. "
      f"Clock net used as data: {c['clock_used_as_data'] or 'none'}.\n")
    w("## Asynchronous resets\n")
    w(f"{o['async_resets']}\n")
    w("## Flip-flops by block\n")
    for b, n in sorted(o["flops_by_block"].items()):
        w(f"- {b}: {n}")
    if o["unnamed_flops"]:
        w(f"\n{len(o['unnamed_flops'])} flip-flops have no RTL name (synthesis re-encoded state); what feeds and reads each:\n")
        for u in o["unnamed_flops"]:
            w(f"- {u['instance']}: D from {', '.join(u['d_from'][:6])}{' ...' if len(u['d_from']) > 6 else ''}; "
              f"read by {', '.join(u['read_by'][:4])}{' ...' if len(u['read_by']) > 4 else ''}")
    if a.notes:
        w("\n## Notes\n")
        for n in a.notes:
            w(f"- {n}")
    with open(path, "w") as fh:
        fh.write("\n".join(L) + "\n")


def main(argv):
    if len(argv) != 4:
        print(__doc__)
        return 2
    js = json.load(open(argv[1]))
    lib = Liberty(open(argv[2]).read())
    nl = Netlist(js, lib)
    os.makedirs(argv[3], exist_ok=True)
    a = Audit(nl)
    a.cells()
    a.clock()
    a.resets()
    a.pads()
    a.first_stage()
    a.readers_and_chains()
    a.reconvergence()
    a.table(os.path.join(argv[3], "flops.csv"))
    a.pads_for_sta(os.path.join(argv[3], "pads.json"))
    a.out["findings"] = [{"check": c, "text": t} for c, t in a.bad]
    a.out["notes"] = a.notes
    with open(os.path.join(argv[3], "cdc.json"), "w") as fh:
        json.dump(a.out, fh, indent=1, sort_keys=True)
    report(a, os.path.join(argv[3], "cdc.md"))
    for c, t in a.bad:
        print(f"  [{c}] {t}")
    print(f"{len(a.ff)} flip-flops, {len(a.out['pads'])} input pads, {len(a.first)} first-stage flops, {len(a.bad)} findings")
    return 1 if a.bad else 0


if __name__ == "__main__":
    sys.setrecursionlimit(100000)
    try:
        sys.exit(main(sys.argv))
    except SystemExit:
        raise
    except BaseException:  # a crash is an error (2), never a finding (1)
        import traceback
        traceback.print_exc()
        sys.exit(2)
