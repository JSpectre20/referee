"""A gate-level netlist as a graph, for the structural checks in this folder.

    from netgraph import Liberty, Netlist
    lib = Liberty(open("sg13cmos5l_stdcell_typ_1p20V_25C.lib").read())
    nl = Netlist(json.load(open("netlist.json")), lib)   # from netlist_json.sh

The liberty file gives each standard cell's pins, their directions and logic
functions, and its sequential group (ff, latch or statetable). The netlist is
Yosys's JSON of the unflattened gate-level netlist. Nets are Yosys bit numbers;
the constants are the strings "0", "1", "x" and "z".

Cell kinds: "comb" (a logic function per output; tie cells are comb with a
constant function), "ff", "latch", "icg" (a statetable: the library's clock
gates), "sram" (the SRAM macro), "sink" (no outputs: antenna diodes), and
"unknown" (not in the liberty file and not the macro).
"""
import re

SRAM = "RM_IHPSG13_1P_512x16_c2_bm_bist"
SRAM_CLOCKS = ("A_CLK", "A_BIST_CLK")
CONST = ("0", "1", "x", "z")


# ----------------------------------------------------------------------------
# Liberty: just enough of the format for cell pins, functions and state groups
# ----------------------------------------------------------------------------

def _groups(text, keyword):
    """(name, body) of every `keyword (name) { body }` group at any depth of text."""
    out = []
    for m in re.finditer(r"\b" + keyword + r"\s*\(([^)]*)\)\s*\{", text):
        depth, i = 1, m.end()
        while depth and i < len(text):
            c = text[i]
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
            i += 1
        out.append((m.group(1).strip().strip('"').strip(), text[m.end():i - 1]))
    return out


def _attr(body, name):
    m = re.search(r"\b" + name + r"\s*:\s*\"?([^\";]*)\"?\s*;", body)
    return m.group(1).strip() if m else None


def _top_level(body):
    """body with every nested { ... } group removed (the group's own attributes only)."""
    out, depth = [], 0
    for c in body:
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        elif depth == 0:
            out.append(c)
    return "".join(out)


class Expr:
    """A liberty boolean function: ! ' ^ * & + | and juxtaposition, 0 and 1.
    Precedence (liberty): inversion, then XOR, then AND, then OR."""

    def __init__(self, text):
        self.text = text
        self.toks = re.findall(r"[A-Za-z_][A-Za-z0-9_\[\]\.]*|[01]|[!'^*&+|()]", text)
        self.pos = 0
        self.tree = self._or()
        if self.pos != len(self.toks):
            raise ValueError(f"cannot parse liberty function {text!r}")

    def _peek(self):
        return self.toks[self.pos] if self.pos < len(self.toks) else None

    def _or(self):
        t = self._and()
        while self._peek() in ("+", "|"):
            self.pos += 1
            t = ("or", t, self._and())
        return t

    def _and(self):
        t = self._xor()
        while True:
            p = self._peek()
            if p in ("*", "&"):
                self.pos += 1
                t = ("and", t, self._xor())
            elif p is not None and (p == "(" or p == "!" or re.match(r"[A-Za-z_01]", p)):
                t = ("and", t, self._xor())  # juxtaposition is AND
            else:
                return t

    def _xor(self):
        t = self._un()
        while self._peek() == "^":
            self.pos += 1
            t = ("xor", t, self._un())
        return t

    def _un(self):
        p = self._peek()
        if p == "!":
            self.pos += 1
            t = ("not", self._un())
        elif p == "(":
            self.pos += 1
            t = self._or()
            if self._peek() != ")":
                raise ValueError(f"unbalanced liberty function {self.text!r}")
            self.pos += 1
        elif p in ("0", "1"):
            self.pos += 1
            t = ("const", int(p))
        elif p is not None and re.match(r"[A-Za-z_]", p):
            self.pos += 1
            t = ("var", p)
        else:
            raise ValueError(f"cannot parse liberty function {self.text!r}")
        while self._peek() == "'":
            self.pos += 1
            t = ("not", t)
        return t

    def vars(self, t=None):
        t = self.tree if t is None else t
        if t[0] == "var":
            return {t[1]}
        if t[0] == "const":
            return set()
        return set().union(*(self.vars(x) for x in t[1:]))

    def eval(self, env, t=None):
        """Ternary (Kleene) evaluation: env maps a pin to 0, 1 or None (X)."""
        t = self.tree if t is None else t
        k = t[0]
        if k == "const":
            return t[1]
        if k == "var":
            return env.get(t[1])
        if k == "not":
            v = self.eval(env, t[1])
            return None if v is None else 1 - v
        a, b = self.eval(env, t[1]), self.eval(env, t[2])
        if k == "and":
            if a == 0 or b == 0:
                return 0
            return 1 if a == 1 and b == 1 else None
        if k == "or":
            if a == 1 or b == 1:
                return 1
            return 0 if a == 0 and b == 0 else None
        if k == "xor":
            return None if a is None or b is None else a ^ b
        raise ValueError(k)


class Cell:
    def __init__(self, name, kind, inputs, outputs, funcs=None, seq=None):
        self.name, self.kind = name, kind
        self.inputs, self.outputs = inputs, outputs
        self.funcs = funcs or {}   # output pin -> Expr (comb cells)
        self.seq = seq or {}       # 'next' / 'clock' / 'clear' / 'preset' / 'enable' / 'data_in' -> Expr


class Liberty:
    def __init__(self, text):
        self.cells = {}
        for name, body in _groups(text, "cell"):
            pins = {}
            for pname, pbody in _groups(body, "pin"):
                own = _top_level(pbody)
                pins[pname] = (_attr(own, "direction"), _attr(own, "function"))
            inputs = [p for p, (d, _) in pins.items() if d == "input"]
            outputs = [p for p, (d, _) in pins.items() if d == "output"]
            seq, kind = {}, "comb"
            for key, gkind in (("ff", "ff"), ("latch", "latch"), ("statetable", "icg")):
                g = _groups(body, key)
                if g:
                    kind = gkind
                    for attr, k in (("next_state", "next"), ("clocked_on", "clock"), ("clear", "clear"),
                                    ("preset", "preset"), ("enable", "enable"), ("data_in", "data_in")):
                        v = _attr(g[0][1], attr)
                        if v:
                            seq[k] = Expr(v)
                    break
            if kind == "comb" and not outputs:
                kind = "sink"
            funcs = {}
            if kind == "comb":
                for o in outputs:
                    f = pins[o][1]
                    if f is None:
                        kind = "unknown"  # an output with no function: not a plain logic cell
                        break
                    funcs[o] = Expr(f)
            self.cells[name] = Cell(name, kind, inputs, outputs, funcs, seq)

    def sequential_pins(self, cell):
        """For an ff / latch cell: (data pins, clock pins, async pins)."""
        s = cell.seq
        data = set()
        for k in ("next", "data_in"):
            if k in s:
                data |= s[k].vars()
        clock = set()
        for k in ("clock", "enable"):
            if k in s:
                clock |= s[k].vars()
        asyn = set()
        for k in ("clear", "preset"):
            if k in s:
                asyn |= s[k].vars()
        return data, clock, asyn


# ----------------------------------------------------------------------------
# The netlist graph
# ----------------------------------------------------------------------------

GENERIC = re.compile(r"^(_\d+_|net\d+|clknet_.*|\$.*|.*\$.*|_\d+__\d+)$")


class Netlist:
    def __init__(self, js, lib, top="tt_um_shreyansh_referee"):
        self.lib = lib
        mod = js["modules"][top]
        self.top = top
        self.ports = {}        # port name -> (direction, [bits])
        self.port_of = {}      # bit -> "name[i]" (or "name" for a 1-bit port)
        for pname, p in mod["ports"].items():
            self.ports[pname] = (p["direction"], p["bits"])
            for i, b in enumerate(p["bits"]):
                self.port_of[b] = pname if len(p["bits"]) == 1 else f"{pname}[{i}]"
        self.names = {}        # bit -> list of (hidden, name)
        for nname, n in mod["netnames"].items():
            bits = n["bits"]
            for i, b in enumerate(bits):
                if isinstance(b, int):
                    nm = nname if len(bits) == 1 else f"{nname}[{i}]"
                    self.names.setdefault(b, []).append((n.get("hide_name", 0), nm))
        self.cells = {}        # instance -> (type, {port: [bits]}, {port: direction})
        self.kind = {}         # instance -> kind
        self.driver = {}       # bit -> (instance, port) or ("<in>", port name)
        self.loads = {}        # bit -> [(instance, port)] (and ("<out>", port name))
        for b, nm in self.port_of.items():
            d = self.ports[nm.split("[")[0]][0]
            if d == "input":
                self.driver[b] = ("<in>", nm)
            else:
                self.loads.setdefault(b, []).append(("<out>", nm))
        for iname, c in mod["cells"].items():
            t = c["type"]
            dirs = c.get("port_directions", {})
            self.cells[iname] = (t, c["connections"], dirs)
            if t == SRAM:
                self.kind[iname] = "sram"
            elif t in lib.cells:
                self.kind[iname] = lib.cells[t].kind
            else:
                self.kind[iname] = "unknown"
            for port, bits in c["connections"].items():
                d = dirs.get(port)
                if d is None and t in lib.cells:
                    lc = lib.cells[t]
                    d = "output" if port in lc.outputs else "input"
                for b in bits:
                    if not isinstance(b, int):
                        continue
                    if d == "output":
                        self.driver[b] = (iname, port)
                    else:
                        self.loads.setdefault(b, []).append((iname, port))

    # -- names ----------------------------------------------------------------
    def name(self, b):
        """The most readable name of net b: a public (RTL) name when there is one."""
        if not isinstance(b, int):
            return f"const {b}"
        if b in self.port_of:
            return self.port_of[b]
        cands = self.names.get(b, [])
        public = sorted(n for h, n in cands if not h and not GENERIC.match(n))
        if public:
            return min(public, key=len)
        return sorted(n for _, n in cands)[0] if cands else f"bit{b}"

    def is_public(self, b):
        return b in self.port_of or any(not h and not GENERIC.match(n) for h, n in self.names.get(b, []))

    def pin(self, inst, port):
        """The single bit on inst.port."""
        bits = self.cells[inst][1].get(port, [])
        return bits[0] if bits else None

    # -- flip-flops -----------------------------------------------------------
    def flops(self):
        return [i for i, k in self.kind.items() if k == "ff"]

    def seq_pins(self, inst):
        t = self.cells[inst][0]
        return self.lib.sequential_pins(self.lib.cells[t])

    def q_bits(self, inst):
        t, con, _ = self.cells[inst]
        if t == SRAM:
            return [b for b in con.get("A_DOUT", []) if isinstance(b, int)]
        lc = self.lib.cells[t]
        return [b for o in lc.outputs for b in con.get(o, []) if isinstance(b, int)]

    def flop_name(self, inst):
        """RTL name of a flip-flop: the public name of its Q net; otherwise the
        public name reached through buffers from Q; otherwise '?' + instance."""
        t = self.cells[inst][0]
        outs = self.lib.cells[t].outputs
        con = self.cells[inst][1]
        for o in sorted(outs, key=lambda p: p != "Q"):
            for b in con.get(o, []):
                if isinstance(b, int) and self.is_public(b):
                    return self.name(b) + ("" if o == "Q" else f" ({o})")
        # follow buffer chains from Q (the resizer can leave the name downstream)
        for o in outs:
            for b in con.get(o, []):
                seen, todo = set(), [b]
                while todo:
                    x = todo.pop()
                    if x in seen or not isinstance(x, int):
                        continue
                    seen.add(x)
                    if self.is_public(x):
                        return self.name(x) + " (via buffer)"
                    for li, lp in self.loads.get(x, []):
                        if li in self.cells and self.buffer_like(li) == "buf":
                            todo += [y for y in self.outputs_of(li)]
        return "?" + inst

    # -- combinational structure ----------------------------------------------
    def outputs_of(self, inst):
        t, con, _ = self.cells[inst]
        lc = self.lib.cells.get(t)
        if lc is None:
            return []
        return [b for o in lc.outputs for b in con.get(o, []) if isinstance(b, int)]

    def buffer_like(self, inst):
        """'buf' or 'inv' for a one-input one-output identity / inversion cell, else None."""
        t = self.cells[inst][0]
        lc = self.lib.cells.get(t)
        if lc is None or lc.kind != "comb" or len(lc.outputs) != 1:
            return None
        f = lc.funcs[lc.outputs[0]]
        if f.tree[0] == "var":
            return "buf"
        if f.tree[0] == "not" and f.tree[1][0] == "var":
            return "inv"
        return None

    def forward(self, bits):
        """Follow nets forward through combinational cells. Returns (endpoints,
        comb cells passed): endpoints are (instance, port) pins of non-combinational
        cells (flip-flops, latches, macros, sinks, unknown cells) and ("<out>", port)."""
        seen, ends, passed = set(), set(), set()
        todo = [b for b in bits if isinstance(b, int)]
        while todo:
            b = todo.pop()
            if b in seen:
                continue
            seen.add(b)
            for inst, port in self.loads.get(b, []):
                if inst == "<out>" or self.kind.get(inst) != "comb":
                    ends.add((inst, port))
                    continue
                passed.add(inst)
                todo += self.outputs_of(inst)
        return ends, passed

    def cone(self, b):
        """Follow net b backward through combinational cells. Returns (sources,
        comb cells passed): sources are ("<in>", port), (instance, pin) of a
        non-combinational cell's output, or ("const", value)."""
        seen, srcs, passed = set(), set(), set()
        todo = [b]
        while todo:
            x = todo.pop()
            if not isinstance(x, int):
                srcs.add(("const", x))
                continue
            if x in seen:
                continue
            seen.add(x)
            d = self.driver.get(x)
            if d is None:
                srcs.add(("undriven", self.name(x)))
                continue
            inst, port = d
            if inst == "<in>" or self.kind.get(inst) != "comb":
                srcs.add(d)
                continue
            passed.add(inst)
            t, con, _ = self.cells[inst]
            for ip in self.lib.cells[t].inputs:
                todo += con.get(ip, [])
        return srcs, passed

    def const_value(self, b, _memo=None):
        """0 or 1 if net b is a constant through combinational logic (tie cells), else None."""
        memo = {} if _memo is None else _memo
        if not isinstance(b, int):
            return {"0": 0, "1": 1}.get(b)
        if b in memo:
            return memo[b]
        memo[b] = None  # a loop is not a constant
        d = self.driver.get(b)
        if d is None or d[0] == "<in>" or self.kind.get(d[0]) != "comb":
            return None
        t, con, _ = self.cells[d[0]]
        lc = self.lib.cells[t]
        env = {ip: self.const_value(con.get(ip, [None])[0], memo) for ip in lc.inputs}
        v = lc.funcs[d[1]].eval(env)
        memo[b] = v
        return v

    def simulate(self, target, assign):
        """Ternary value of net `target` when the nets in `assign` (bit -> 0/1/None)
        have those values and every other source of its cone is X (None)."""
        memo = {}

        def val(x):
            if not isinstance(x, int):
                return {"0": 0, "1": 1}.get(x)
            if x in assign:
                return assign[x]
            if x in memo:
                return memo[x]
            memo[x] = None
            d = self.driver.get(x)
            if d is None or d[0] == "<in>" or self.kind.get(d[0]) != "comb":
                return None
            t, con, _ = self.cells[d[0]]
            lc = self.lib.cells[t]
            env = {ip: val(con.get(ip, [None])[0]) for ip in lc.inputs}
            memo[x] = lc.funcs[d[1]].eval(env)
            return memo[x]

        return val(target)


def assign_blocks(nl, block_of_name):
    """Every instance to a design block, for power and area splits of a flat netlist:
    a flip-flop by its RTL name (block_of_name), the SRAM macros by name, the clock tree
    (buffers reached from clk through buffers only), tie and antenna cells as such, and
    every other combinational cell to the block of the nearest flip-flop or macro it
    feeds (breadth first; ties go to the first found). An approximation for the
    combinational logic between blocks; the flip-flops and macros are exact."""
    from collections import deque
    block = {}
    for f in nl.flops():
        block[f] = block_of_name(nl.flop_name(f))
    for i, k in nl.kind.items():
        if k == "sram":
            block[i] = "SRAM " + ("engine 0" if "eng0" in i else "engine 1" if "eng1" in i else i)
        elif k == "sink":
            block[i] = "antenna diodes"
    clk = nl.ports.get("clk", (None, [None]))[1][0]
    todo, seen = [clk], set()
    while todo:
        b = todo.pop()
        if b in seen or b is None:
            continue
        seen.add(b)
        for inst, _ in nl.loads.get(b, []):
            if inst in nl.kind and nl.kind[inst] == "comb" and nl.buffer_like(inst) and inst not in block:
                block[inst] = "clock tree"
                todo += nl.outputs_of(inst)
    for i, k in nl.kind.items():
        if k == "comb" and i not in block and not nl.lib.cells[nl.cells[i][0]].inputs:
            block[i] = "tie cells"
    # backward, breadth first, from every flip-flop / macro input and output pad at once:
    # a cell gets the block of the nearest one it feeds
    q = deque()
    for inst, k in nl.kind.items():
        if k in ("ff", "sram"):
            for port, bits in nl.cells[inst][1].items():
                for b in bits:
                    if isinstance(b, int) and nl.driver.get(b, ("",))[0] != inst:
                        q.append((b, block[inst] + (" input logic" if k == "sram" else "")))
    for b, nm in nl.port_of.items():
        if nl.ports[nm.split("[")[0]][0] == "output":
            q.append((b, "output pads"))
    seen = set()
    while q:
        b, blk = q.popleft()
        if b in seen:
            continue
        seen.add(b)
        d = nl.driver.get(b)
        if not d or d[0] == "<in>" or nl.kind.get(d[0]) != "comb" or d[0] in block:
            continue
        block[d[0]] = blk
        t = nl.cells[d[0]][0]
        for ip in nl.lib.cells[t].inputs:
            for x in nl.cells[d[0]][1].get(ip, []):
                if isinstance(x, int):
                    q.append((x, blk))
    for i, k in nl.kind.items():
        block.setdefault(i, "unloaded")
    return block
