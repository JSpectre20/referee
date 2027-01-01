#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Contract compiler: a datasheet's timing table -> a Referee program and a certificate.

    python3 tools/contract.py contracts/spi.yaml              the certificate, as text
    python3 tools/contract.py contracts/spi.yaml --asm        the generated program (spike/asm_v1.py source)
    python3 tools/contract.py contracts/spi.yaml --json       the certificate, for a program to read

A contract (docs/contracts.md) names up to four lines and a list of rules:

    tSU: {from: MOSI any, to: SCK rise, min: 50ns, while: CS low}
    tCH: {from: SCK rise, to: SCK fall, min: 250ns, while: CS low, when: [CS fall before SCK rise]}

WHAT A RULE MEANS (the test's oracle is written from this text, not from the code below).
At every `to` edge at which the `while` levels hold and every `when` condition is true, the time
from the last `from` edge before it to that edge must be at least `min` (at most `max`). With `at:
EDGE` the rule is looked at on that edge instead, between the last `from` and the last `to` edge
before it, and only if that `from` came before that `to`. In a `when`, an edge that has not happened since RUN counts as long ago (a line that has been
high since RUN did rise, before everything seen since); a rule whose own `from` edge has not happened
has nothing to measure.

THE PROGRAM IS STATELESS: every verdict comes from the one snapshot of the event being handled, so a
lost or unclear event costs its own verdicts and can never make another one wrong. (It can cost the verdict
before it too: the last JUDGE of an event comes right after the REL that brings in the next snapshot, and if
an event was lost before that one, the chip's poison is set by then: CAN'T TELL.) Whatever the
snapshot cannot settle is skipped: two edges too close to order (flags A and W), a condition that is
not certain (JUDGE as a branch), a level too short to trust (the taint).

THE CERTIFICATE says, before anything runs, for which true intervals each rule is sure to be answered
on the declared bus, which rules the chip cannot judge at all and why, and how close together events
may come. Its numbers are worst cases: it promises an answer only where every allowed edge shape, pad
threshold, skew, clock error and sampling phase gives one.
"""

import argparse
import ast
import json
import re
import sys
from fractions import Fraction
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "spike"))
import asm_v1  # noqa: E402

CLOCK = 60e6
U = 2                 # the proved measurement uncertainty, in cycles: |m - true count| < 2
FRESH = 1 << 14       # a timestamp is exact for 2^14 cycles (273 us at 60 MHz), then stale
M_SPAN = 1 << 13      # ISA v1 M: a stale edge is known to be at least 2^13 cycles before a fresh one
FIRST = 4             # the first instruction after WAITS issues 4 cycles after the edge's report cycle
OTHER = {"rise": "fall", "fall": "rise"}


class ContractError(Exception):
    pass


# -------------------------------------------------------------------------------------- units

# The assembler reads a bare number as clock cycles, which is right for a program and a trap in a
# contract: `min: 250` was 250 cycles, 4,167 ns, not 250 ns, and nothing said so. So every place of a
# contract that means a time must work out to one: the unit is carried through the expression.

def _dimension(node, consts, text):
    """The power of time of an expression: 0 a plain number, 1 a time, 2 a time squared, ..."""
    def of(n):
        return _dimension(n, consts, text)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return 0
    if isinstance(node, ast.Name):
        if node.id == "_time_":
            return 1
        if node.id not in consts:
            raise ContractError(f"{text!r}: unknown name {node.id!r}")
        return consts[node.id]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return of(node.operand)
    if isinstance(node, ast.BinOp):
        a, b = of(node.left), of(node.right)
        if isinstance(node.op, (ast.Add, ast.Sub)):
            if a != b:
                raise ContractError(f"{text!r} adds a time and a number without a unit: give every part a unit (ns, us, ms or s)")
            return a
        if isinstance(node.op, ast.Mult):
            return a + b
        if isinstance(node.op, ast.Div):
            return a - b
    raise ContractError(f"{text!r}: only numbers, times, names and + - * / are allowed here")


def _dim(text, consts):
    # Only a literal matched by _TIME may introduce the internal unit marker.
    if re.search(r"\b_time_\b", str(text)):
        raise ContractError("'_time_' is reserved for time literals")
    try:
        tree = ast.parse(asm_v1._TIME.sub("_time_", str(text)).strip(), mode="eval")
    except SyntaxError:
        raise ContractError(f"{text!r} is not a time (for example 250ns, 1.5us or BIT*93/100)") from None
    return _dimension(tree.body, consts, str(text))


def check_time(text, consts, where):
    """Refuse `text` unless it is a time. `consts`: name -> the power of time of each constant."""
    try:
        dim = _dim(text, consts)
    except ContractError as e:
        raise ContractError(f"{where}: {e}") from None
    if dim == 0:
        hint = f"; write {text}ns if you mean nanoseconds" if re.fullmatch(r"[\d.]+", str(text)) else ""
        raise ContractError(f"{where}: {str(text)!r} has no unit{hint} (ns, us, ms or s)")
    if dim != 1:
        raise ContractError(f"{where}: {str(text)!r} is not a time (a time multiplied or divided by a time)")


# ------------------------------------------------------------------------------------ reading

class Edge:
    """`LINE rise|fall|any [first|last|30|70]`: an edge, and the spec level its time is taken at."""

    def __init__(self, text, lines, level):
        w = str(text).split()
        if len(w) not in (2, 3) or w[0] not in lines or w[1] not in ("rise", "fall", "any"):
            raise ContractError(f"{text!r}: expected LINE rise|fall|any [first|last|30|70], LINE one of {', '.join(lines)}")
        self.line, self.dir = w[:2]
        self.level = w[2] if len(w) == 3 else level
        if self.level not in ("first", "last", "30", "70"):
            raise ContractError(f"{text!r}: level {self.level!r} is not first, last, 30 or 70")

    def end(self):
        return f"{self.line} {self.dir} {self.level}"

    def __str__(self):
        return f"{self.line} {self.dir}"


class Cond:
    """`A before B`, or `A -> B at least T` / `A -> B at most T` (a guarded JUDGE used as a branch)."""

    def __init__(self, text, lines):
        m = re.fullmatch(r"(.+?) before (.+)", text)
        n = re.fullmatch(r"(.+?) -> (.+?) at (least|most) (.+)", text)
        if not (m or n):
            raise ContractError(f"when {text!r}: expected 'A before B' or 'A -> B at least|most TIME'")
        self.a, self.b = (Edge(t, lines, "first") for t in (m or n).groups()[:2])
        self.kind, self.time = ("min", "0ns") if m else ({"least": "min", "most": "max"}[n[3]], n[4])
        self.text = text


class Rule:
    KEYS = {"from", "to", "at", "min", "max", "while", "when", "doc"}

    def __init__(self, name, d, lines):
        if not isinstance(d, dict) or set(d) - self.KEYS or not {"from", "to"} <= set(d) or ("min" in d) == ("max" in d):
            raise ContractError(f"rule {name}: needs from, to and one of min / max; may have at, while, when, doc")
        self.name, self.doc = name, d.get("doc", "")
        # The default levels measure an interval at its shortest: from where the first edge is
        # complete to where the second one starts. A datasheet that says otherwise names its levels.
        self.frm, self.to = Edge(d["from"], lines, "last"), Edge(d["to"], lines, "first")
        self.at = Edge(d["at"], lines, "first") if "at" in d else self.to
        if (self.at.line, self.at.dir) == (self.to.line, self.to.dir):
            self.at = self.to
        self.kind = "min" if "min" in d else "max"
        self.time = str(d[self.kind])
        self.levels = []
        for t in _list(d.get("while")):
            w = str(t).split()
            if len(w) != 2 or w[0] not in lines or w[1] not in ("low", "high") or w[0] == self.at.line:
                raise ContractError(f"rule {name}: while {t!r}: expected OTHER_LINE low|high")
            self.levels.append((w[0], int(w[1] == "high")))
        self.conds = [Cond(str(t), lines) for t in _list(d.get("when"))]
        if self.at is not self.to:  # both ends are in the past: which came first has to be asked
            self.conds.insert(0, Cond(f"{self.frm} before {self.to}", lines))

    def events(self):
        return [(self.at.line, d) for d in (("rise", "fall") if self.at.dir == "any" else (self.at.dir,))]

    def is_event(self, e):
        """Is edge e, in the snapshot of this rule's event, always the event itself?"""
        return e.line == self.at.line and e.dir in (self.at.dir, "any")

    def one_line_pair(self):
        return self.at is self.to and self.frm.line == self.to.line

    def one_line(self):
        """Only the event's own line matters: an edge of another line close by changes nothing."""
        edges = [self.frm, self.to] + [e for c in self.conds for e in (c.a, c.b)]
        return not self.levels and all(e.line == self.at.line for e in edges)


class _Loader(yaml.SafeLoader):
    """YAML keeps the last of two equal keys without a word: a rule would vanish."""

    def construct_mapping(self, node, deep=False):
        keys = [self.construct_object(k, deep=deep) for k, _ in node.value]
        for k in keys:
            if keys.count(k) > 1:
                raise ContractError(f"{k!r} is defined twice")
        return super().construct_mapping(node, deep)


def _list(v):
    return [] if v is None else v if isinstance(v, list) else [v]


class Contract:
    def __init__(self, text, clock_hz=CLOCK):
        try:
            d = yaml.load(text, _Loader)
        except yaml.YAMLError as e:
            raise ContractError(f"not YAML: {e}") from None
        if not isinstance(d, dict) or set(d) - {"name", "source", "bus", "lines", "rules", "const"} or \
                not {"name", "bus", "lines", "rules"} <= set(d):
            raise ContractError("a contract has name, bus, lines and rules (and maybe source, const)")
        self.name, self.source, self.clock = d["name"], d.get("source", ""), clock_hz
        self.bus, self.const = d["bus"], d.get("const") or {}
        self.lines = list(d["lines"])
        if not 1 <= len(self.lines) <= 4:
            raise ContractError(f"{len(self.lines)} lines: the chip judges one to four")
        self.edges = d["lines"]
        for ln, e in self.edges.items():
            if not isinstance(e, dict) or set(e) != {"rise", "fall"}:
                raise ContractError(f"line {ln}: needs rise and fall (each `scope TIME` or `rc OHM FARAD`)")
        for k in self.const:
            if k == "_time_":
                raise ContractError("const _time_: reserved for time literals")
            if re.fullmatch(r"next|wait|h\d+(_\d+)?|CH\d", str(k)) or any(str(k).startswith(ln) for ln in self.lines):
                raise ContractError(f"const {k}: the name is taken (generated labels, or a line's own names)")
        self.rules = [Rule(n, r, self.lines) for n, r in d["rules"].items()]
        self._check_units()

    def _check_units(self):
        """Every time in the contract has a unit (or a constant that has one). ppm, vil, vih, ohms and farads are
        plain numbers."""
        dims = {}  # (a constant may use the ones above it, as the assembler's .equ)
        for k, v in self.const.items():
            try:
                dims[str(k)] = _dim(v, dims)
            except ContractError as e:
                raise ContractError(f"const {k}: {e}") from None
        if isinstance(self.bus, dict):
            for k in ("skew", "tsp"):
                if k in self.bus:
                    check_time(self.bus[k], dims, f"bus {k}")
        for ln, e in self.edges.items():
            for d in ("rise", "fall"):
                w = str(e[d]).split(None, 1)
                if len(w) == 2 and w[0] == "scope":
                    check_time(w[1], dims, f"line {ln}, {d}")
        for r in self.rules:
            check_time(r.time, dims, f"rule {r.name}, {r.kind}")
            for c in r.conds:
                check_time(c.time, dims, f"rule {r.name}, when {c.text!r}")

    def ch(self, line):
        return self.lines.index(line)


# ------------------------------------------------------------------------------------ compiling

class Program:
    """One contract, compiled: .asm (source text), .words, .asmb (the Assembler), .cert (a dict)."""

    def __init__(self, contract, report="all", words=512):
        self.c, self.report, self.size = contract, report, words
        self.refused = {}  # rule name -> why the chip cannot judge it
        rules = [r for r in contract.rules if not self._structural(r)]
        # Two passes: the first one only finds the rules no interval of which can be judged on this
        # bus (that needs the assembler's guard bands); the second compiles the ones that are left.
        self._compile(rules)
        left = [r for r in rules if not self._hopeless(r)]
        if len(left) != len(rules):
            self._compile(left)
        self.rules = left
        self.cert = self._certificate()

    # -- what the chip cannot do -------------------------------------------------------------

    def _structural(self, r):
        why = None
        if r.frm.line == r.to.line and r.frm.dir == r.to.dir != "any":
            why = (f"from {r.frm} to the next {r.to}: the chip keeps one timestamp per line and direction, "
                   "so the first edge is overwritten by the second (judge the high and the low time instead)")
        elif r.at is not r.to and any(e.dir == "any" and e.line == r.at.line for e in (r.frm, r.to)):
            why = f"with `at: {r.at}`, name the direction of an edge of {r.at.line} (rise or fall)"
        elif r.frm.line == r.at.line and r.frm.dir != "any" and r.at.dir in (r.frm.dir, "any"):
            # its one timestamp is, or can be, the event's own: an interval from an edge to itself
            why = (f"at {r.at}, the last {r.frm} can be that very edge: the one before it is already overwritten "
                   f"(name the direction of {'`at`' if r.at is not r.to else '`to`'}, the opposite of `from`'s)")
        if why:
            self.refused[r.name] = why
        return why

    def _hopeless(self, r):
        g = self._ranges(r)
        why = g["never"]
        if why:
            self.refused[r.name] = why
        return why

    # -- code --------------------------------------------------------------------------------

    def _compile(self, rules):
        c = self.c
        self.idx, self.lines_out, bounds = {}, [], []
        for r in rules:
            self.idx[r.name] = len(bounds)
            bounds.append((r.kind, r.time, r.frm.end(), r.to.end(), r.name))
        self.cond_idx = {}
        for r in rules:
            for k in r.conds:
                key = (k.kind, k.time, k.a.end(), k.b.end())
                if key not in self.cond_idx:
                    self.cond_idx[key] = len(bounds)
                    bounds.append(key + (f"condition: {k.text}",))
        if len(bounds) > asm_v1.BOUNDS:
            raise ContractError(f"{len(rules)} rules and {len(self.cond_idx)} different conditions: the chip has "
                                f"{asm_v1.BOUNDS} bounds (split the contract)")
        out = [f"; {c.name}: generated by tools/contract.py, do not edit", "; Stateless: every verdict comes from one snapshot.",
               f".bus {', '.join(f'{k} {v}' for k, v in c.bus.items())}"]
        out += [f".equ {k} {v}" for k, v in c.const.items()]
        for ln in c.lines:
            e = c.edges[ln]
            out.append(f".line {ln}, {c.ch(ln)}, rise {e['rise']}, fall {e['fall']}")
        for i, (kind, t, a, b, what) in enumerate(bounds):
            out.append(f".bound {i}, {kind}, {t}, {a}, {b}  ; {what}")
        for ln in c.lines:
            for d in ("rise", "fall"):
                out.append(f".twin {c.ch(ln)}, {ln}_{d.upper()}_W, {d}")
            out.append(f".tshort {c.ch(ln)}, {ln}_SHORT")
        hold = asm_v1.Assembler(c.clock, self.size)
        try:
            hold.assemble("\n".join(out))
        except asm_v1.AsmError as e:
            raise ContractError(str(e)) from None
        for (kind, t, *_), i in self.cond_idx.items():
            n_lo, width, _ = hold.bounds[i]
            if not n_lo & 0x80000 and n_lo + width > (M_SPAN - U) * 16:
                raise ContractError(f"when ... {'at least' if kind == 'min' else 'at most'} {t}: a condition's limit must be "
                                    f"below {self.ns(M_SPAN) / 1000:.0f} us (of an older edge the chip knows only that it is older)")
        self.hold_w, self.hold_f = int(hold.names["BUS_W"]), int(hold.names["BUS_SHORT"])
        self.asm = "\n".join(out + self._code(rules)) + "\n"
        self.asmb = asm_v1.Assembler(c.clock, self.size)
        try:
            self.words = self.asmb.assemble(self.asm)
        except asm_v1.AsmError as e:
            raise ContractError(str(e)) from None

    def _code(self, rules):
        c, ch = self.c, self.c.ch
        events = {}  # (line, dir) -> its rules, in the contract's order
        for r in rules:
            for ev in r.events():
                events.setdefault(ev, []).append(r)
        self.events = events
        if not events:
            return ["        halt                 ; no rule can be judged"]
        out, self.armed, self.qualified = self._trigger(events)
        out += ["next:   rel", "wait:   waits", "        jt   wait"]
        # Which edge is this? A trigger term covers a set of lines with one direction, so an edge with
        # no rule can be armed too: then every event is tested for, and the others are ignored.
        exact = self.armed == set(events)
        handlers, n = [], FIRST + 1
        for k, ev in enumerate(events):
            label, last = f"h{k}", exact and k == len(events) - 1
            if k == 0 or not last:
                out += [f"        tsts {ch(ev[0])}, t{ev[1]:15} ; {ev[0]} {ev[1]}?"]
                n += 1
            if k == 0:  # (flag A of `trise` / `tfall` speaks for every armed edge: one test is enough)
                out += ["        resync               ; all that follows depends on this snapshot alone",
                        "        ja   next            ; two events too close to order: no verdict"]
                n += 2
            if not last:
                out += [f"        jc   {label}"]
                n += 1
            handlers.append((label, ev, n, last))
        if not exact:
            out += ["        jmp  next            ; an edge no rule ends at"]
        for label, ev, n, last in sorted(handlers, key=lambda h: not h[3]):  # the fall-through one first
            out += [f"{label}:     ; ---- {ev[0]} {ev[1]}"] + self._handler(label, ev, events[ev], n)
        return out

    def _trigger(self, events):
        """TRIG arms one set of lines with one direction; TRIGQ a second set, with a level. The
        second term takes the lines whose every rule asks for the same level of the same line."""
        c, ch = self.c, self.c.ch
        quals = {}
        for ev, rs in events.items():
            common = set.intersection(*(set(r.levels) for r in rs))
            quals.setdefault(ev[0], []).append(common)
        best, choice = None, None
        for q in sorted({q for sets in quals.values() for s in sets for q in s}):
            lines = [ln for ln, sets in quals.items() if all(q in s for s in sets)]
            if lines and (best is None or len(lines) > len(best)):
                best, choice = lines, q

        def term(lines):
            dirs = {d for ln, d in events if ln in lines}
            e = "any" if len(dirs) == 2 else dirs.pop()
            return "|".join(f"CH{ch(ln)}" for ln in c.lines if ln in lines), e, \
                {(ln, d) for ln in lines for d in (("rise", "fall") if e == "any" else (e,))}

        free = {ln for ln, _ in events} - set(best or [])
        out, armed = [], set()
        if free:
            m, e, a = term(free)
            out.append(f"        trig {m}, {e}")
            armed |= a
        if best:
            if not free:  # (TRIG clears the second term, and RUN starts with no trigger)
                pass
            m, e, a = term(best)
            out.append(f"        trigq {m}, {e}, {ch(choice[0])}, {choice[1]}  ; only while {choice[0]} is {'high' if choice[1] else 'low'}")
            armed |= a
        return out, armed, {ln: choice for ln in best or []}

    def _ref(self, e, ev, start=False):
        """The TSGET operands of edge `e` in an event `ev`'s snapshot. On the event's own line the last
        edge is the event itself; for the start of an interval (`any` on that line) it is the one before."""
        d = e.dir
        if e.line == ev[0] and d == "any":
            d = OTHER[ev[1]] if start else ev[1]
        return f"{self.c.ch(e.line)}, {'last' if d == 'any' else d}"

    def _handler(self, label, ev, rules, n):
        """Straight code, one rule after the other. First the rules about this line alone; then the ones
        that depend on the order of edges on two lines, which flag W can rule out. `n`: the first
        instruction issues at least n cycles after the edge's report."""
        ch = self.c.ch
        # regs: what X and Y hold, and the last order test ("J") whose answer flags C and A still give;
        # t: the next instruction's earliest issue
        out, regs, t = [], {}, n

        def emit(s, note=""):
            nonlocal t
            out.append(f"        {s:20} ; {note}" if note else f"        {s}")
            t += 1

        def until(cycle, why):
            nonlocal t
            if t < cycle:
                n = cycle - t
                emit("mark", why)
                emit(f"waitd {n}")
                t = max(t, cycle)

        def load(reg, ref):
            if regs.get(reg) != ref:
                emit(f"tsget {reg}, {ref}")
                regs[reg] = ref

        near = [r for r in rules if r.one_line()]
        far = [r for r in rules if not r.one_line()]
        push = "" if self.report == "all" else f", {self.report}"
        order, checked = near + far, set()
        for i, r in enumerate(order):
            final = i == len(order) - 1
            skip, exits = "next" if final else f"{label}_{i + 1}", []

            def leave(op):
                emit(f"{op:4} {skip}")
                exits.append((t, dict(regs), set(checked)))

            if far and r is far[0]:
                until(self.hold_w + 1, "until no other line's edge can still turn out to be close")
                emit("jw   next", "an edge of another line is too close to order")
            for ln, lv in r.levels:
                by_trigger = self.qualified.get(ev[0]) == (ln, lv)
                # A level is unclear if its line changed within a cycle of the event. If both of its
                # edges are armed, the dispatch has tested that already.
                clear = {(ln, "rise"), (ln, "fall")} <= self.armed or ln in checked
                if by_trigger and clear:
                    continue
                emit(f"tsts {ch(ln)}, level", f"while {ln} {'high' if lv else 'low'}")
                regs.pop("J", None)
                if not clear:
                    emit("ja   next", "it changed together with this edge")
                    checked.add(ln)
                if not by_trigger:
                    leave("jnc" if lv else "jc")
            x, y = self._ref(r.frm, ev, start=True), self._ref(r.to, ev)
            for k, cond in enumerate(r.conds):
                # One JUDGE answers "A before B" (PASS) and "B before A" (VIOLATION): don't ask twice
                # On a rise, any and rise read the same timestamp. Their electrical
                # bounds can still differ, so reuse requires the declared endpoints.
                this = (self._ref(cond.a, ev), self._ref(cond.b, ev), cond.a.end(), cond.b.end(), cond.kind, cond.time)
                back = (this[1], this[0], this[3], this[2], "min", "0ns")
                if regs.get("J") == this:
                    leave("jnc")
                    continue
                if regs.get("J") == back and this[4:] == back[4:]:
                    leave("jc")
                    leave("ja")
                    continue
                load("X", self._ref(cond.a, ev))
                load("Y", self._ref(cond.b, ev))
                until(self.hold_f + 1, "until this level is long enough to trust")
                emit(f"judge {self.cond_idx[(cond.kind, cond.time, cond.a.end(), cond.b.end())]}, flag", f"{r.name}: {cond.text}?")
                # C is valid two instructions after the JUDGE: load what comes next meanwhile
                after = r.conds[k + 1] if k + 1 < len(r.conds) else None
                nxt = (self._ref(after.a, ev), self._ref(after.b, ev)) if after else (x, y)
                want = [(g, ref) for g, ref in zip("XY", nxt) if regs.get(g) != ref]
                if want:
                    load(*want[0])
                else:
                    emit("nop")
                regs["J"] = this
                leave("jnc")
            load("X", x)
            load("Y", y)
            until(self.hold_f + 1, "until this level is long enough to trust")
            if final:
                emit("rel", "everything is read: let the next event in")
            emit(f"judge {self.idx[r.name]}{push}", f"{r.name}: {r.frm} -> {r.to}, {r.kind} {r.time}")
            if final:
                emit("jmp  wait")
            elif exits:
                out.append(f"{skip}:")
                for t2, regs2, checked2 in exits:  # what holds on every way here
                    t = min(t, t2)
                    checked &= checked2
                    regs = {g: v for g, v in regs.items() if regs2.get(g) == v}
        return out

    # -- certificate -------------------------------------------------------------------------

    def _sure(self, i, start, end):
        """Bound i, as true intervals S in cycles: (sure PASS, sure VIOLATION), each a threshold.
        The pad interval is S + D, D in [d_min, d_max] (edge shape, threshold, skew); the chip counts
        it times (1 +- ppm); the measured m is within U of that count; the verdict adds its own U."""
        a = self.asmb
        n_lo, width, is_max = a.bounds[i]
        n_lo -= (1 << 20) if n_lo & 0x80000 else 0
        near, far = Fraction(n_lo, 16), Fraction(n_lo + width, 16)
        (s_lo, s_hi), (e_lo, e_hi) = a.end_range(start), a.end_range(end)
        self._d = d_min, d_max = e_lo - s_hi - a.bus["skew"], e_hi - s_lo + a.bus["skew"]
        ppm = a.bus["ppm"]
        above = max((far + 2 * U) / (1 - ppm), (far + 2 * U) / (1 + ppm)) - d_min  # S >= this: beyond the far end
        below = min((near - 2 * U) / (1 + ppm), (near - 2 * U) / (1 - ppm)) - d_max  # S <= this: short of the near end
        return (below, above) if is_max else (above, below)

    def _ranges(self, r):
        """The true intervals (cycles, None = no limit) for which a verdict is certain."""
        a, i = self.asmb, self.idx[r.name]
        p, v = self._sure(i, r.frm.end(), r.to.end())
        d_min, d_max = self._d
        ppm = a.bus["ppm"]
        n_lo, width, is_max = a.bounds[i]
        n_lo -= (1 << 20) if n_lo & 0x80000 else 0
        floor, why, small = Fraction(0), "", -FRESH
        if r.at is r.to:
            if r.frm.line == r.to.line:
                small = a.short[self.c.ch(r.to.line)]
                why = f"a level of {small} cycles or less may be a runt or a spike"
                big = small
            else:
                ws = [int(a.names[f"{r.to.line}_{d.upper()}_W"]) for d in (("rise", "fall") if r.to.dir == "any" else (r.to.dir,))]
                small, big = min(ws), max(ws)  # measurements up to `small` are always flagged, above `big` never
                why = f"the order of edges within {big} cycles on two lines is not known"
            floor = max(Fraction(0), (big + U) / (1 - ppm) - d_min)
        else:  # the order test of the two ends comes first
            k = r.conds[0]
            j = self.cond_idx[(k.kind, k.time, k.a.end(), k.b.end())]
            lo, wide, _ = a.bounds[j]
            lo -= (1 << 20) if lo & 0x80000 else 0
            small = -(-(lo + wide + 16 * U) // 16) - 1
            # (a condition is asked at the first crossings, the rule at its own levels: both must be safe)
            floor = self._sure(j, k.a.end(), k.b.end())[0] + max(Fraction(0), self._between(r.frm) + self._between(r.to))
            why = "which of the two edges came first is not certain"
            if r.frm.line == r.to.line:
                n = a.short[self.c.ch(r.to.line)]
                small, floor = max(small, n), max(floor, (n + U) / (1 - ppm) - d_min)
                why = f"a level of {n} cycles or less may be a runt or a spike"
        top = (FRESH - 8) / (1 + ppm) - d_max  # beyond it the timestamp may be stale
        one_sided = (M_SPAN - U) * 16 >= n_lo + width  # ISA v1 M still answers: "at least 2^13 cycles"
        if r.at is not r.to:
            # `to` is in the past as well. While it is younger than M_SPAN (the certificate asks for that),
            # `from` is exact up to M_SPAN before it, and beyond that known to be "at least M_SPAN" before
            top = (M_SPAN - 8) / (1 + ppm) - d_max
        if any(not r.is_event(k.b) for k in (r.conds if r.at is r.to else r.conds[1:])):
            # The order of two edges that are both in the past is certain only while the later one is
            # younger than M_SPAN; here that edge may be as old as the interval's own start
            top, one_sided = (M_SPAN - 8) / (1 + ppm) - d_max, False
        # Can a measurement m exist that gives this verdict? (verdict_rule: m - u >= far, m + u <= near)
        short_ok = (n_lo - 16 * U) // 16 > small
        long_ok = one_sided or -(-(n_lo + width + 16 * U) // 16) < FRESH
        if is_max:
            pas, vio, can_p, can_v = (floor, min(p, top)), (max(v, floor), None if one_sided else top), short_ok, long_ok
        else:
            pas, vio, can_p, can_v = (max(p, floor), None if one_sided else top), (floor, min(v, top)), long_ok, short_ok

        def rng(x):
            return None if x[1] is not None and x[0] > x[1] else x

        never = ""
        if not (can_p or can_v):
            never = f"no interval can be judged ({why})"
        elif is_max and not can_v:
            never = f"the limit is beyond the chip's range of {self.ns(FRESH) / 1000:g} us: a VIOLATION could never be seen"
        return {"pass": rng(pas), "violation": rng(vio), "can_pass": can_p, "can_violate": can_v, "never": never, "why": why}

    def _between(self, e):
        """The longest time between the first crossing of edge `e` and any other of its crossings."""
        ln = self.asmb.lines[e.line]
        return 2 * max(Fraction(ln["rise"]), Fraction(ln["fall"]))

    def _clear(self, r):
        """How far from the event every other line's edges must be (cycles, first crossings), so that the
        order is known. A rule about one line only minds an armed edge in the same cycle or the next."""
        a = self.asmb
        offs = [a.edge_offsets(ln, d, "first") for ln in a.lines.values() for d in ("rise", "fall")]
        spread = max(hi for _, hi in offs) - min(lo for lo, _ in offs) + a.bus["skew"]
        others = {ln for ln, _ in self.armed} - {r.at.line}
        if r.one_line() and not others:
            return None
        w = 1 if r.one_line() else int(a.names["BUS_W"])
        return (w + U) / (1 - a.bus["ppm"]) + spread

    def ns(self, cycles):
        return round(float(cycles) * 1e9 / self.c.clock, 1)

    def _paths(self):
        """-> {event: cycles}: the longest time from a snapshot's WAITS back to it, per event: what the
        program costs. One cycle per instruction, `waitd n` at most n. The code has no other loop."""
        dec = [asm_v1.decode_word(w) for w in self.words]
        wait = next(k for k, (m, _) in enumerate(dec) if m == "waits")
        labels, memo = {int(self.asmb.names[f"h{k}"]): f"h{k}" for k in range(len(self.events))}, {}

        def longest(pc):  # -> {the handler reached (None: none): cycles}
            if pc == wait:
                return {None: 0}
            if pc not in memo:
                m, f = dec[pc]
                cost = max(1, f["n"]) if m == "waitd" else 1
                nxt = [f["a"]] if m == "jmp" else [pc + 1]
                if m == "br" and pc != wait + 1:  # (`jt wait` after the WAITS: no event, no cost)
                    nxt.append((pc & ~127) | f["pa"])
                here = labels.get(pc)
                best = {}
                for q in nxt:
                    for h, c in longest(q).items():
                        best[here or h] = max(best.get(here or h, 0), cost + c)
                memo[pc] = best
            return memo[pc]
        paths = longest(wait + 1)
        # (None: an edge that is armed but ends no rule, or is too close to another: straight back to WAITS)
        # Why "three in a row in 2 L" is enough (L: the longest time): one event is served, one waits, so
        # event k needs a place by the time event k - 2 is done. In a busy stretch from t0 that is at most
        # t0 + (k - 1) L, and t[k] >= t[k - 2] + 2 L for every k gives t[k] >= t0 + (k - 1) L.
        # + WAITS itself, and one cycle in case its timeout was just being handled
        cost = {ev: 2 + paths[f"h{k}"] for k, ev in enumerate(self.events)}
        cost.update({ev: 2 + paths[None] for ev in sorted(self.armed - set(self.events))})
        return cost

    def _speed(self, cost):
        """Lines whose every edge is an event, with a minimum for the high and for the low time: can the
        program follow them for ever at those minimums?

        "It keeps up" is a promise, so it rests only on rules that apply to EVERY high and low: no `when`,
        no `while`. A conditional rule bounds only the levels it applies to; the bus may legally go faster
        elsewhere. It can still show that the program does NOT keep up: a burst at its minimums is legal
        whenever its conditions hold (an SPI clock while CS is low). A rule for long levels only (`CAN rise
        -> CAN fall at least ...`) is left out of that too. (Until 19 December any conditional rule counted:
        CAN's idle rule made a 20,460 ns cycle out of a 4,000 ns one, and a review built a contract with a
        200 ns cycle reported as 5,100 ns and "keeps up".)"""
        out = []
        for ln in self.c.lines:
            need, need_all = {}, {}
            for r in self.rules:
                if r.kind != "min" or not r.one_line_pair() or r.frm.line != ln or self._self_timed(r):
                    continue
                lim = self.asmb.bound_ends[self.idx[r.name]][1] / 16
                for d in ("rise", "fall") if r.to.dir == "any" else (r.to.dir,):
                    need_all[d] = max(need_all.get(d, 0), lim)
                    if not r.conds and not r.levels:
                        need[d] = max(need.get(d, 0), lim)
            for n, promise in ((need, True), (need_all, False)):
                if len(n) == 2 and all((ln, d) in cost for d in n):
                    have, use = sum(n.values()), sum(cost[(ln, d)] for d in n)
                    if use > have or promise:
                        out.append({"line": ln, "limit_ns": self.ns(have), "needs_ns": self.ns(use), "keeps_up": use <= have})
                        break
        return out

    @staticmethod
    def _self_timed(r):
        return any(" -> " in k.text and k.a.line == k.b.line == r.to.line for k in r.conds)  # (not "A before B")

    def _contradictions(self):
        """Pairs of rules on the same interval, under the same conditions, that no interval can meet: the smallest
        maximum is below the largest minimum. A warning, not an error: each rule by itself is judged correctly.
        Rules that differ in `at`, an edge's level, `while` or `when` may both be right, so they are left alone."""
        same, out = {}, []
        for r in self.c.rules:
            key = (r.frm.end(), r.to.end(), r.at.end() if r.at is not r.to else None, frozenset(r.levels),
                   frozenset((k.kind, self.asmb.cycles(k.time), k.a.end(), k.b.end()) for k in r.conds))
            same.setdefault(key, []).append(r)
        for rs in same.values():
            for lo in (r for r in rs if r.kind == "min"):
                for hi in (r for r in rs if r.kind == "max"):
                    if self.asmb.cycles(lo.time) > self.asmb.cycles(hi.time):
                        out.append(f"{lo.name} (min {lo.time}) and {hi.name} (max {hi.time}) contradict each other: every interval "
                                   f"from {lo.frm} to {lo.to} breaks at least one of them")
        return out

    def _certificate(self):
        a, rows = self.asmb, []
        for r in self.c.rules:
            row = {"rule": r.name, "from": str(r.frm), "to": str(r.to), "at": str(r.at), "kind": r.kind, "limit": r.time, "doc": r.doc}
            if r.name in self.refused:
                row.update(judged=False, why=self.refused[r.name])
            else:
                g = self._ranges(r)

                def ns(x):
                    return None if x is None else [self.ns(x[0]), None if x[1] is None else self.ns(x[1])]

                row.update(judged=True, bound=self.idx[r.name], can_violate=g["can_violate"], can_pass=g["can_pass"],
                           pass_ns=ns(g["pass"]), violation_ns=ns(g["violation"]), short_why=g["why"])
                clear = self._clear(r)
                row["clear_ns"] = None if clear is None else self.ns(clear)
                row["needs"] = []
                for k in r.conds:
                    i = self.cond_idx[(k.kind, k.time, k.a.end(), k.b.end())]
                    sure = self._sure(i, k.a.end(), k.b.end())[0]
                    row["needs"].append(f"{k.a} -> {k.b} {'at least' if k.kind == 'min' else 'at most'} {self.ns(sure)} ns")
            rows.append(row)
        cert = {"contract": self.c.name, "source": self.c.source, "clock_hz": int(self.c.clock), "bus": self.c.bus,
                "lines": {ln: self.c.ch(ln) for ln in self.c.lines}, "rules": rows, "words": len(self.words),
                "bounds_used": len(self.idx) + len(self.cond_idx),
                "never_violation": [r["rule"] for r in rows if not (r["judged"] and r["can_violate"])],
                "warnings": self._contradictions(),
                "short_ns": {ln: self.ns((a.short[self.c.ch(ln)] + U) / (1 - a.bus["ppm"]) + a.bus["skew"]) for ln in self.c.lines}}
        if self.events:
            cost = self._paths()
            n = max(cost.values())
            cert["event_cycles"], cert["event_ns"] = n, self.ns(n)
            cert["cycles_per_event"] = {f"{ln} {d}": v for (ln, d), v in cost.items()}
            cert["speed"] = self._speed(cost)
        return cert

    def text(self):
        c = self.cert
        out = [f"{c['contract']}", f"  {c['source']}" if c["source"] else "",
               f"  {sum(r['judged'] and r['can_violate'] for r in c['rules'])} of {len(c['rules'])} rules can find a violation; {c['words']} words, "
               f"{c['bounds_used']} of {asm_v1.BOUNDS} bounds, {c['clock_hz'] / 1e6:g} MHz"]
        out += [f"  WARNING: {w}" for w in c["warnings"]]
        rules = {r["rule"]: r for r in c["rules"]}
        for n in c["never_violation"]:
            r = rules[n]
            zero = r["kind"] == "min" and self.asmb.cycles(r["limit"]) <= 0
            out.append(f"  NEVER A VIOLATION: {n} ({r['kind']} {r['limit']})" + (", not judged at all" if not r["judged"] else
                       ": an interval is never shorter than that" if zero else
                       ": on this bus a broken limit gets CAN'T TELL or no answer. It can only confirm"))
        out.append("")

        def span(x, can):
            if not can:
                return "never possible"
            if x is None:
                return "possible, but never certain: it depends on where the edges fall between clock ticks"
            return "certain for " + (f"{x[0]:g} ns and more" if x[1] is None else
                                     f"up to {x[1]:g} ns" if x[0] <= 0 else f"{x[0]:g} to {x[1]:g} ns")
        for r in c["rules"]:
            out.append(f"  {r['rule']}: {r['from']} -> {r['to']}, {r['kind']} {r['limit']}" + (f"  ({r['doc']})" if r["doc"] else ""))
            if not r["judged"]:
                out.append(f"    NOT JUDGED: {r['why']}")
                continue
            out.append(f"    VIOLATION {span(r['violation_ns'], r['can_violate'])}")
            out.append(f"    PASS      {span(r['pass_ns'], r['can_pass'])}")
            if r["short_why"]:
                out.append(f"    below that: CAN'T TELL ({r['short_why']})")
            for n in r["needs"]:
                out.append(f"    needs {n}")
            if r["clear_ns"]:
                out.append(f"    needs no other edge of another line within {r['clear_ns']:g} ns of {r['at']}")
        if "event_cycles" in c:
            out += ["", "  Everywhere else the answer may be CAN'T TELL.",
                    f"  No wrong verdict, as long as the bus is as declared and every level lasts {self.ns(Fraction(9, 2)):g} ns or more at the pads:",
                    "  tested, not proved, for generated programs. A shorter pulse may go unseen; one that a single clock sample",
                    "  sees silences its line until the next RUN.",
                    f"  A certain answer also takes: a level of more than {max(c['short_ns'].values()):g} ns on both sides of every edge that a rule or a",
                    f"  `needs` names, all of those edges since RUN, and the later edge of a `needs` at most {self.ns(M_SPAN - 8) / 1000:.0f} us old.",
                    f"  Events (every edge the program wakes up for): none is lost while any three in a row take {2 * c['event_ns']:g} ns",
                    f"  or more ({2 * c['event_cycles']} cycles; two may be as close as they like: the chip queues two).",
                    "  Closer, an event may be lost, and the loss may also turn the verdict just before it into CAN'T TELL.",
                    "    cycles per event: " + ", ".join(f"{k} {v}" for k, v in c["cycles_per_event"].items())]
            for v in c["speed"]:
                out.append(f"    {v['line']} at its own limits: a high and a low in {v['limit_ns']:g} ns; the program needs {v['needs_ns']:g} ns: " +
                           ("it keeps up" if v["keeps_up"] else "in a long burst that fast some events go unjudged (counted, never misjudged)"))
        return "\n".join(ln for k, ln in enumerate(out) if ln or k > 1)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("contract", type=Path)
    ap.add_argument("--clock-hz", type=float, default=CLOCK)
    ap.add_argument("--report", choices=["all", "nonpass", "none"], default="all", help="which verdicts the host gets")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--asm", action="store_true", help="print the generated program")
    g.add_argument("--json", action="store_true", help="print the certificate as JSON")
    args = ap.parse_args(argv)
    try:
        p = Program(Contract(args.contract.read_text(), args.clock_hz), args.report)
    except ContractError as e:
        sys.exit(f"{args.contract}: {e}")
    print(p.asm if args.asm else json.dumps(p.cert, indent=2) if args.json else p.text())


if __name__ == "__main__":
    main()
