#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""SPIKE copy of tools/refasm.py for the ISA v1 candidates (spike/isa_v1.yaml; tables in
spike/isa_tables_v1.py, made by spike/gen.py). `diff tools/refasm.py spike/asm_v1.py` shows
exactly what the candidates change in the assembler:
  - 128 program words (the Player's maximum; the Referee has 96): the size is reported;
  - optional enum operands in any order (sho p, crc / bsc sho, zeros, can);
  - trig takes a channel mask (CH0..CH3 predefined) and rise | fall | any;
  - .bus / .line and .bound idx, min|max, time, START, END: the per-bus declaration; the guard
    band of each bound is derived from it (derive_guard, spike/ISA-V1-DIFF.md 2.D);
  - the bounds that cannot be judged on the declared bus are listed (list_unjudgeable; owner's
    item 6, 18 Nov);
  - v1 (T): `tnow X|Y` (= TSGET e = 3, r <- NOW) and the interval end `NOW` in `.bound ..., START, NOW`
    (offset 0: no pad, no spec level); TSHORT is refused above 62 (review 7, S2);
  - .bound idx, min|max, time[, g_minus[, g_plus]]: the guard band (candidate D). The pad
    interval may read up to g_plus longer, or up to g_minus shorter, than the interval the
    spec defines; n_lo = floor(N - g_minus), width = ceil(N + g_plus) - n_lo, both in 1/16
    cycle; n_lo is signed; a width over 1023 is refused, never clipped.

Original docstring:

Assembler for the Referee engine (ISA in isa.yaml; encoding tables generated
into tools/isa_tables.py by tools/isagen.py).

Source syntax, one instruction per line, `;` or `#` starts a comment:

    .clock_hz 60e6             clock the image is built for (needed for time literals)
    .equ BIT 521               constant
    .bound 0, min, 100ns       bounds-table entry: index, min|max, time
    loop:                      label
        waitd 8.68us           time literals: ns, us, ms (converted with .clock_hz)
        tmon 250us             timeouts are rounded UP (and use x16 when needed)
        jnc  loop              aliases: jt jnt jc jnc je jne js jns  (= br c, a)
        tsget X, 0, last       enums: X/Y, rise/fall/last, all/nonpass/none
        judge 0, raw, nonpass  1-bit options as bare keywords: msb, hi, raw, x16

`waitd` longer than 2047 cycles is split into consecutive WAITDs (exact: each
one adds to the deadline); the assembler reports how many words that costs.

    python3 tools/refasm.py prog.s [--clock-hz 60e6]          words, one per line (hex)
    python3 tools/refasm.py prog.s --image                    the engine image + CRC (v1: --words 112 / 128)
"""

import argparse
import ast
import math
import operator
import re
import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isa_tables_v1 as T  # noqa: E402

PROGRAM_WORDS = 128  # v1: the address field is 7 bits: the largest engine. Referee 112 or 128 (default 128), Player 96
# program sizes the model and the image format support (64: v0.3-sized tests). Post-tag diff 4 (ISA-V1-DIFF 7, SRAM
# step 2): any multiple of 16 up to 512 (9-bit JMP / LOOP targets, BR inside its own 128-word page; image format 6)
ENGINE_SIZES = tuple(range(64, 513, 16))
PAGE = 128  # post-tag diff 4: a BR reaches the words of its own 128-word page
MAX_PASSES = 16  # layout passes before the assembler gives up
WIDTH_MAX = (1 << 10) - 1  # guard-band width field, in 1/16 cycle
AGE_MAX = 63  # v1 (F, review 7 S2): the per-channel level-age counter (6 bits, saturating); TSHORT <= 62
BOUNDS = 16


CFG_WORDS = 6  # v1 (review 9 F3 / F5): TWIN (4 words) and SHORT (2 words) are image configuration


def image_words(size=PROGRAM_WORDS):
    """v1 image format 5: the engine's program (its own size) + 16 bounds x 2 words + the claimed-pin
    mask + 6 configuration words (TWIN, SHORT; review 9). 128 + 39 = 167 words: the host's engine-image
    address is 8 bits. Format 6 (post-tag diff 4): the same with P up to 512 (551 words, a 10-bit address)."""
    assert size in ENGINE_SIZES, size
    return size + 2 * BOUNDS + 1 + CFG_WORDS


def cfg_offsets(size):
    """-> (claim mask, first TWIN word, first SHORT word) addresses in an image of a `size`-word engine.
    TWIN word P + 33 + ch = {fall[11:6], rise[5:0]}; SHORT word P + 37 + k = {SHORT[2k+1][11:6], SHORT[2k][5:0]}."""
    return size + 2 * BOUNDS, size + 2 * BOUNDS + 1, size + 2 * BOUNDS + 5


IMAGE_WORDS = image_words(PROGRAM_WORDS)  # the largest engine's image
GLOBAL_WORDS = 8
FRAC = 16  # bounds are in 1/16 cycle
N_MAX = (1 << 11) - 1
T_MAX = (1 << 10) - 1
HALT_WORD = T.INSTR["halt"]["opcode"] << T.OPCODE_SHIFT


class AsmError(Exception):
    pass


# ----------------------------------------------------------------------------
# Numbers, times, expressions
# ----------------------------------------------------------------------------

_TIME = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?(?:e[+-]?\d+)?)\s*(ns|us|ms|s)\b")
_UNIT = {"ns": Fraction(1, 10**9), "us": Fraction(1, 10**6), "ms": Fraction(1, 10**3), "s": Fraction(1)}
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.LShift: operator.lshift, ast.RShift: operator.rshift,
        ast.BitOr: operator.or_, ast.BitAnd: operator.and_}


def evaluate(expr, names):
    """Exact (Fraction) value of a small expression. Time literals must already be replaced."""

    def walk(n):
        if isinstance(n, ast.Expression):
            return walk(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return Fraction(str(n.value)) if isinstance(n.value, float) else Fraction(n.value)
        if isinstance(n, ast.Name):
            if n.id not in names:
                raise AsmError(f"unknown name {n.id!r}")
            return Fraction(names[n.id])
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            a, b = walk(n.left), walk(n.right)
            if type(n.op) in (ast.LShift, ast.RShift, ast.BitOr, ast.BitAnd, ast.FloorDiv):
                if a.denominator != 1 or b.denominator != 1:
                    raise AsmError(f"integer operator on a non-integer in {expr!r}")
                return Fraction(_OPS[type(n.op)](int(a), int(b)))
            return _OPS[type(n.op)](a, b)
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub):
            return -walk(n.operand)
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("max", "min")
                and n.args and not n.keywords):  # v1: max(a, b, ...) / min(...) (hold times from the .line names)
            return (max if n.func.id == "max" else min)(walk(x) for x in n.args)
        raise AsmError(f"unsupported expression {expr!r}")

    try:
        return walk(ast.parse(expr.strip(), mode="eval"))
    except SyntaxError as e:
        raise AsmError(f"bad expression {expr!r}") from e


class Assembler:
    def __init__(self, clock_hz=None, size=PROGRAM_WORDS, player=False):
        self.clock = Fraction(str(clock_hz)) if clock_hz else None
        assert size in ENGINE_SIZES, size
        # post-tag diff 1 (ISA-V1-DIFF 7): the Player keeps only its program and the claimed-pin mask;
        # its image's bound and configuration words must be 0, so a Player image writes 0 there
        self.player = player
        self.engine_words = size  # v1: the engine's program memory (Referee 112 or 128, Player 96); programs over it are refused
        self.names = {"CH0": 1, "CH1": 2, "CH2": 4, "CH3": 8}  # v1: trig channel masks
        self.bounds = [(0, 0, 0)] * BOUNDS  # (n_lo, inexact, is_max)
        self.notes = []  # reports: splits, rounding, inserted jumps and padding (post-tag diff 4)
        self.inserted = []  # post-tag diff 4: every inserted jump / padding
        self.listing = []  # (addr, word, lineno, text)
        self._addr = 0  # the address of the instruction being encoded (BR's page)
        self.bus = None  # v1 (D): {"ppm": Fraction, "skew": cycles} from .bus
        self.lines = {}  # v1 (D): name -> {"ch", "rise", "fall" (cycles, 30%-70%), "src"} from .line
        self.guards = {}  # bound idx -> (g_minus, g_plus) in 1/16 cycle, derived from the declaration
        self.bound_ends = {}  # v1 (D): bound idx -> (kind, N in 1/16 cycle, start spec, end spec) when declared with ends
        self.unjudgeable = []  # v1 (D, owner's item 6): bounds that cannot be judged on the declared bus (notes)
        # v1 (review 9 F3 / F5): the per-channel windows and short-level thresholds are IMAGE CONFIGURATION
        # (`.twin` / `.tshort`), in force from the image write on, before the RUN check, CRC-checked
        self.twin = [[0, 0] for _ in range(4)]
        self.short = [self.SHORT_LEVEL] * 4

    # -- values -------------------------------------------------------------

    def cycles(self, expr):
        """Expression in cycles; time literals converted exactly with the clock."""

        def conv(m):
            if self.clock is None:
                raise AsmError(f"time literal {m.group(0)!r} needs .clock_hz or --clock-hz")
            c = Fraction(m.group(1)) * _UNIT[m.group(2)] * self.clock
            return f"({c.numerator}/{c.denominator})"

        return evaluate(_TIME.sub(conv, expr), self.names)

    def nearest(self, expr, lo, hi, what):
        """Like integer(), but a time literal may round to the nearest cycle (reported)."""
        v = self.cycles(expr)
        n = int(v + Fraction(1, 2)) if v >= 0 else -int(-v + Fraction(1, 2))
        if v.denominator != 1:
            err = float((n - v) / v) if v else 0.0
            self.notes.append(f"{expr}: {float(v):.3f} cycles -> {n} ({err:+.3%})")
        if not lo <= n <= hi:
            raise AsmError(f"{what} {n} out of range {lo}..{hi}")
        return n

    def integer(self, expr, lo, hi, what):
        v = self.cycles(expr)
        if v.denominator != 1:
            raise AsmError(f"{what} {expr!r} = {float(v)} is not an integer")
        v = int(v)
        if not lo <= v <= hi:
            raise AsmError(f"{what} {v} out of range {lo}..{hi}")
        return v

    # -- pass 1: sizes and labels -------------------------------------------

    def parse(self, text):
        lines = []
        for lineno, raw in enumerate(text.splitlines(), 1):
            line = re.split(r"[;#]", raw, maxsplit=1)[0].strip()
            if line:
                lines.append((lineno, line))
        return lines

    def assemble(self, text):
        entries = self.read(text)
        return self.layout(entries)

    def read(self, text):
        """Pass 1: directives, labels and instruction sizes, in source order -> entries:
        ("label", name) or ("ins", lineno, mnemonic, args, size, exact, text). Labels are
        given their addresses by layout(), so a .equ cannot use a label."""
        entries = []
        exact = None  # line of the open .exact
        self._labels = set()
        for lineno, line in self.parse(text):
            try:
                if line.startswith("."):
                    d = line.split()[0]
                    if d == ".exact":
                        if exact is not None:
                            raise AsmError(f".exact inside the .exact of line {exact}")
                        exact = lineno
                    elif d == ".endexact":
                        if exact is None:
                            raise AsmError(".endexact without .exact")
                        exact = None
                    else:
                        self.directive(line)
                    continue
                m = re.match(r"^([A-Za-z_]\w*):\s*(.*)$", line)
                if m:
                    label, line = m.groups()
                    if label in self.names or any(e[0] == "label" and e[1] == label for e in entries):
                        raise AsmError(f"{label!r} defined twice")
                    entries.append(("label", label))
                    self._labels.add(label)
                    if not line:
                        continue
                mnemonic, _, rest = line.partition(" ")
                mnemonic = mnemonic.lower()
                args = [a.strip() for a in rest.split(",")] if rest.strip() else []
                entries.append(("ins", lineno, mnemonic, args, self.size(mnemonic, args), exact is not None, line))
            except AsmError as e:
                raise AsmError(f"line {lineno}: {e}") from None
        if exact is not None:
            raise AsmError(f"line {exact}: .exact without .endexact")
        return entries

    @staticmethod
    def is_branch(mnemonic):
        return mnemonic == "br" or mnemonic in T.ALIASES

    def place(self, entries, expand, padonly=frozenset()):
        """One layout pass: addresses with the BRs in `expand` expanded (2 words) and padded to
        the next page if their pair would straddle a page edge. Sets every label (a label names
        the instruction after any padding). -> (end address, [(entry index, addr, pad)])."""
        addr, pending, placed = 0, [], []
        for i, ent in enumerate(entries):
            if ent[0] == "label":
                pending.append(ent[1])
                continue
            pad = PAGE - addr % PAGE if (i in expand or i in padonly) and addr % PAGE >= PAGE - 2 else 0
            addr += pad
            for lb in pending:
                self.names[lb] = addr
            pending = []
            placed.append((i, addr, pad))
            addr += 2 if i in expand else ent[4]
        for lb in pending:
            self.names[lb] = addr
        return addr, placed

    def branch_target(self, ent, strict=True):
        """The BR's target address (strict: inside the engine; during the layout passes any
        integer, so an intermediate layout that runs past the end is not an error)."""
        lineno, mnemonic, args = ent[1], ent[2], ent[3]
        try:
            if not args:
                raise AsmError(f"{mnemonic} needs a target")
            return self.integer(args[-1], 0, self.engine_words - 1 if strict else 1 << 20, "address")
        except AsmError as e:
            raise AsmError(f"line {lineno}: {e}") from None

    def layout(self, entries):
        """Pass 2 (post-tag diff 4): place, expand every BR whose target is in another page,
        re-place until nothing changes, check .exact, then encode."""
        # Exact fixpoint first: the BRs to expand are exactly those that need it in the layout they
        # produce. If that keeps changing for MAX_PASSES passes (oscillation), a BR once expanded
        # stays expanded (monotone: it must settle; an expanded BR in its own page is still right,
        # only 1 cycle slower when taken).
        expand, monotone = set(), False
        for npass in range(2 * MAX_PASSES):
            end, placed = self.place(entries, expand)
            need = {i for i, addr, _ in placed if self.is_branch(entries[i][2])
                    and self.branch_target(entries[i], strict=False) // PAGE != addr // PAGE}
            if need == expand or (monotone and need <= expand):
                break
            if npass == MAX_PASSES - 1:
                monotone = True
                self.notes.append(f"BR layout: no exact fixpoint in {MAX_PASSES} passes; expanded BRs stay expanded")
            expand = (expand | need) if monotone else need
        else:
            raise AsmError(f"the BR layout did not settle in {2 * MAX_PASSES} passes (inserted jumps keep moving BRs "
                           "across page edges): move code or shorten it")
        # A BR expanded in a page's last 2 words can end, after its padding, in its target's own
        # page (the exact fixpoint oscillates there). It needed only the padding: drop its inserted
        # jump (taken: 1 cycle again) and keep the padding, if the rest of the layout still holds.
        padonly = set()
        for i in sorted(expand):
            at = {j: a for j, a, _ in placed}
            if self.branch_target(entries[i], strict=False) // PAGE != at[i] // PAGE:
                continue
            e2, p2 = expand - {i}, padonly | {i}
            end2, placed2 = self.place(entries, e2, p2)
            need2 = {j for j, a, _ in placed2 if self.is_branch(entries[j][2])
                     and self.branch_target(entries[j], strict=False) // PAGE != a // PAGE}
            if need2 == e2:
                expand, padonly, end, placed = e2, p2, end2, placed2
        end, placed = self.place(entries, expand, padonly)  # (sets the labels for the final layout)
        if end > self.engine_words:
            raise AsmError(f"program is {end} words; this engine holds {self.engine_words}")
        self.list_unjudgeable()
        self.inserted, self.listing = [], []
        words = []
        nop = encode_word("nop", {})
        for i, addr, pad in placed:
            _, lineno, mnemonic, args, size, exact, text = entries[i]
            try:
                if pad:
                    if exact:
                        raise AsmError(f"{pad} padding NOP(s) at {addr - pad:#05x} would land inside .exact "
                                       "(a BR to another page needs its pair in one page)")
                    self.inserted.append({"kind": "pad", "line": lineno, "addr": addr - pad, "words": pad,
                                          "cycles": f"{pad} cycle(s) if execution falls through into it"})
                    why = "moves the BR into its target's page" if i in padonly else "keeps the BR pair in one page"
                    self.notes.append(f"line {lineno}: {pad} padding NOP(s) at {addr - pad:#05x} ({why}): "
                                      f"{pad} cycle(s) if execution falls through into it")
                    for k in range(pad):
                        words.append(nop)
                        self.listing.append((addr - pad + k, nop, lineno, "nop  ; inserted: padding"))
                assert len(words) == addr
                self._addr = addr
                if i in expand:
                    if exact:
                        raise AsmError(f"the BR at {addr:#05x} targets another page: an inserted jump would land "
                                       "inside .exact (it would cost a cycle on the taken path)")
                    tgt = self.branch_target(entries[i])
                    c = args[0] if mnemonic == "br" else T.ALIASES[mnemonic]
                    cv = self.operand("br", "c", c) ^ 1  # the inverted condition (codes come in pairs)
                    inv = [k for k, v in T.ENUMS["c"].items() if v == cv][0]
                    ws = self.encode("br", [inv, str(addr + 2)]) + self.encode("jmp", [str(tgt)])
                    self.inserted.append({"kind": "jump", "line": lineno, "addr": addr + 1, "br": addr, "target": tgt,
                                          "cycles": "taken: 2 cycles (was 1); not taken: 1 cycle"})
                    where = ("same page: kept expanded so the layout settles" if tgt // PAGE == addr // PAGE
                             else "another page")
                    self.notes.append(f"line {lineno}: BR at {addr:#05x} to {tgt:#05x} ({where}): inserted "
                                      f"jump at {addr + 1:#05x}; taken: 2 cycles (was 1), not taken: 1 cycle")
                    self.listing.append((addr, ws[0], lineno, f"br {inv}, {addr + 2:#05x}  ; was: {text}"))
                    self.listing.append((addr + 1, ws[1], lineno, f"jmp {tgt:#05x}  ; inserted: taken path 2 cycles"))
                else:
                    ws = self.encode(mnemonic, args)
                    assert len(ws) == size
                    for k, w in enumerate(ws):
                        self.listing.append((addr + k, w, lineno, text if k == 0 else "  (continued)"))
                words += ws
            except AsmError as e:
                raise AsmError(f"line {lineno}: {e}") from None
        return words

    def listing_text(self):
        """The listing: address, word, source line, text; inserted words are marked."""
        out = [f"{a:03x}  {w:04x}  {ln:5d}  {tx}" for a, w, ln, tx in self.listing]
        out.append(f"; {sum(1 for x in self.inserted if x['kind'] == 'jump')} inserted jump(s), "
                   f"{sum(x['words'] for x in self.inserted if x['kind'] == 'pad')} padding word(s)")
        out += [f"; {x}" for x in self.inserted]
        return "\n".join(out) + "\n"

    def directive(self, line):
        name, _, rest = line.partition(" ")
        if name == ".equ":
            key, expr = rest.split(None, 1)
            if key in getattr(self, "_labels", ()):
                raise AsmError(f".equ {key}: {key!r} is already a label")
            self.names[key] = self.cycles(expr)
        elif name == ".clock_hz":
            self.clock = Fraction(str(float(rest)))
        elif name == ".bus":
            self.directive_bus(rest)
        elif name == ".line":
            self.directive_line(rest)
        elif name == ".rx":
            self.directive_rx(rest)
        elif name == ".twin":  # v1 (W; review 9): .twin ch, wn, rise|fall|any  (image configuration)
            parts = [a.strip() for a in rest.split(",")]
            if len(parts) != 3 or parts[2] not in ("rise", "fall", "any"):
                raise AsmError(".twin ch, wn, rise|fall|any")
            ch = self.integer(parts[0], 0, 3, "judge channel")
            wn = self.integer(parts[1], 0, 63, "window")
            for d in ((0, 1) if parts[2] == "any" else ((0,) if parts[2] == "rise" else (1,))):
                self.twin[ch][d] = wn
        elif name == ".tshort":  # v1 (F; review 9): .tshort ch, n  (image configuration)
            parts = [a.strip() for a in rest.split(",")]
            if len(parts) != 2:
                raise AsmError(".tshort ch, n")
            ch = self.integer(parts[0], 0, 3, "judge channel")
            self.short[ch] = self.integer(parts[1], 0, AGE_MAX - 1, f"short-level threshold (the level-age counter saturates at {AGE_MAX})")
        elif name == ".bound":
            parts = [a.strip() for a in rest.split(",")]
            if not 3 <= len(parts) <= 5:
                raise AsmError(".bound idx, min|max, time[, g_minus[, g_plus]] or .bound idx, min|max, time, START, END")
            idx, kind, t = parts[:3]
            idx = self.integer(idx, 0, BOUNDS - 1, "bound index")
            if kind not in ("min", "max"):
                raise AsmError("bound kind must be min or max")
            n = self.cycles(t) * FRAC  # exact, in 1/16 cycle
            # v1 (D): guard band. g_minus: how much SHORTER than the spec-defined interval the
            # interval at our pads can read; g_plus: how much LONGER. No guard given: both 0.
            # One guard given: it is used for both sides (the conservative reading).
            # Or, with a .bus declaration, the two ENDS of the interval: "LINE rise|fall|any LEVEL"
            # (LEVEL = first | last | 30 | 70 | any: the spec level of that end), and the guard is
            # derived (derive_guard; spike/ISA-V1-DIFF.md section 2.D has the argument).
            if len(parts) == 5 and parts[3].split()[0] in self.lines:
                g_minus, g_plus = self.derive_guard(n, parts[3], parts[4])
                self.guards[idx] = (g_minus, g_plus)
                self.bound_ends[idx] = (kind, n, parts[3], parts[4])
            else:
                g_minus = self.cycles(parts[3]) * FRAC if len(parts) > 3 else Fraction(0)
                g_plus = self.cycles(parts[4]) * FRAC if len(parts) > 4 else g_minus
            if g_minus < 0 or g_plus < 0:
                raise AsmError("guard bands must be >= 0")
            lo, hi = n - g_minus, n + g_plus
            n_lo = lo.numerator // lo.denominator  # floor (also for negative values)
            n_hi = -((-hi.numerator) // hi.denominator)  # ceil
            width = n_hi - n_lo
            if not -(1 << 19) <= n_lo < (1 << 19):
                raise AsmError(f"bound {t} out of range")
            if width > WIDTH_MAX:
                raise AsmError(f"bound {idx}: guard band too wide ({width}/16 cycles; the limit is {WIDTH_MAX}/16)."
                               " Refused, not clipped: a clipped guard would make verdicts unsound")
            self.bounds[idx] = (n_lo & 0xFFFFF, width, int(kind == "max"))
            self.notes.append(f"bound {idx}: {t} = {float(n / FRAC):.4f} cycles -> n_lo {n_lo}/16, width {width}/16"
                              + (f" (guard -{float(g_minus / FRAC):.3f} / +{float(g_plus / FRAC):.3f} cycles)"
                                 if g_minus or g_plus else ""))
        else:
            raise AsmError(f"unknown directive {name}")

    # -- v1 (D): the per-bus declaration and the derived guard band -------------------------

    def directive_bus(self, rest):
        """.bus ppm P, skew T, vil L, vih H: the chip's clock is within P ppm of the clock the image is
        built for; T bounds the difference of the pad-to-sampler delays of any two judged edges (pins,
        board, input buffers, either direction); the pads switch somewhere between L and H, given as
        fractions of the bus supply (the input buffer's guaranteed VIL / VIH over the supply the bus
        swings to: e.g. JEDEC LVCMOS33, 0.8 V / 2.0 V on a 3.3 V bus = 0.242 / 0.606). Required, because
        the guard band and the slow-edge windows depend on it: a threshold outside the protocol's own
        levels (I2C: 30% / 70%) makes an edge cross early or late by more than its 30-70% time."""
        kv = self._keyvals(rest, {"ppm", "skew", "vil", "vih"}, optional={"tsp"})
        self.bus = {"ppm": Fraction(kv["ppm"]) / 10**6, "skew": self.cycles(kv["skew"]),
                    "vil": Fraction(kv["vil"]), "vih": Fraction(kv["vih"]),
                    "tsp": self.cycles(kv["tsp"]) if "tsp" in kv else Fraction(0)}  # v1 (F): the protocol's spike width
        if self.bus["ppm"] < 0 or self.bus["skew"] < 0:
            raise AsmError(".bus: ppm and skew must be >= 0")
        if not 0 < self.bus["vil"] <= self.bus["vih"] < 1:
            raise AsmError(".bus: need 0 < vil <= vih < 1 (fractions of the bus supply)")
        self.notes.append(f".bus: clock within {float(self.bus['ppm'] * 10**6):g} ppm, skew {float(self.bus['skew']):.3f} cycles, "
                          f"pad threshold {float(self.bus['vil']):.3f}-{float(self.bus['vih']):.3f} of the supply")

    def directive_line(self, rest):
        """.line NAME, ch, rise rc RP CB | rise scope T, fall rc RP CB | fall scope T

        The 30%-70% transition time of each direction: from the pull-up and the bus capacitance
        (rc: 0.8473 x Rp x Cb, ln(7/3) rounded up; Rp in ohm, Cb in farad) or a scope value
        (scope: a time). Defines NAME_TR, NAME_TF (cycles) and NAME_FALL_W, NAME_RISE_W, NAME_W:
        the whole cycles within which this line's fall / rise / either edge can be reported after an
        edge of another line that it truly preceded (ceil(T + skew) + 1); BUS_W: the largest NAME_W."""
        if self.bus is None:
            raise AsmError(".line needs a .bus declaration first")
        parts = [a.strip() for a in rest.split(",")]
        if len(parts) != 4:
            raise AsmError(".line NAME, ch, rise rc RP CB | rise scope T, fall ...")
        name, ch = parts[0], self.integer(parts[1], 0, 3, "judge channel")
        if not re.fullmatch(r"[A-Za-z_]\w*", name) or name in self.lines:
            raise AsmError(f".line: bad or repeated name {name!r}")
        line = {"ch": ch, "src": {}, "model": {}}
        for p in parts[2:]:
            w = p.split()
            if len(w) < 3 or w[0] not in ("rise", "fall") or w[0] in line:
                raise AsmError(f".line {name}: expected 'rise|fall rc RP CB' or 'rise|fall scope T', got {p!r}")
            if w[1] == "rc" and len(w) == 4:
                rp, cb = Fraction(w[2]), Fraction(w[3])
                secs = Fraction(8473, 10000) * rp * cb  # 0.8473 >= ln(7/3) = 0.84730
                if self.clock is None:
                    raise AsmError(".line rc needs .clock_hz")
                line[w[0]] = secs * self.clock
                line["src"][w[0]] = f"rc {w[2]} ohm x {w[3]} F = {float(secs) * 1e9:.1f} ns"
                line["model"][w[0]] = ("exp",)  # an RC edge: exponential
            elif w[1] == "scope" and len(w) == 3:
                line[w[0]] = self.cycles(w[2])
                line["src"][w[0]] = f"scope {w[2]}"
                line["model"][w[0]] = ("lin", "exp")  # shape unknown: the worse of linear and RC
            else:
                raise AsmError(f".line {name}: bad transition {p!r}")
        if "rise" not in line or "fall" not in line:
            raise AsmError(f".line {name}: needs both rise and fall")
        self.lines[name] = line
        self.names[f"{name}_TR"], self.names[f"{name}_TF"] = line["rise"], line["fall"]
        line["short"] = self.short_level(line)
        self.names[f"{name}_SHORT"] = Fraction(line["short"])
        self._windows()
        self.notes.append(f".line {name} (ch {ch}): rise {float(line['rise']):.3f} cycles ({line['src']['rise']}), "
                          f"fall {float(line['fall']):.3f} cycles ({line['src']['fall']}); "
                          f"short-level taint {line['short']} cycles ({name}_SHORT)")

    def _span(self, line, d, v0, v1):
        """Cycles the declared d-edge of `line` takes from level v0 to level v1 (fractions of the
        supply), the slowest over its allowed shapes (rc: exponential; scope: linear or exponential)."""
        T = float(line[d])
        tau = T / math.log(7 / 3)
        rise = d == "rise"

        def t(v, kind):
            if kind == "lin":
                return T * ((v - 0.3) if rise else (0.7 - v)) / 0.4
            return -tau * math.log(1 - v) if rise else -tau * math.log(v)
        return max(abs(t(v1, k) - t(v0, k)) for k in line["model"][d])

    def short_level(self, line):
        """v1 (F, per channel since 18 Nov): the short-level taint threshold of this line, in cycles.
        An INTERRUPTED transition (a runt: the driver turns the line back before it has crossed the
        far spec level and the whole pad range) that the pads see at all shows as a level of at most
          high runt: R_hi + F_hi = the declared rise from vil to max(0.7, vih) (the longest the line
                     can stay above a pad threshold while still rising towards the level it never
                     reaches) + the declared fall from max(0.7, vih) back to vil;
          low runt:  F_lo + R_lo = the fall from vih to min(0.3, vil) + the rise back to vih;
        plus the skew between the line's rise and fall pad paths, in real time. A complete pulse
        shorter than the protocol's tSP (`.bus ... tsp T`; I2C: 50 ns) is a spike by definition, not
        a level (2.F), and shows at the pads as at most tsp + the same transition times. The chip
        counts real time x (1 + ppm), and the sampled level exceeds it by less than u = 2 cycles. So
          SHORT = ceil((max(R_hi + F_hi, F_lo + R_lo) + tsp + skew) x (1 + ppm) + 2), at least 5
        (the fixed value of 17 Nov, above the proofs' 4-cycle level). A level of SHORT cycles or less
        is tainted, so every runt of a declared edge and every spike the pads see is CAN'T TELL.
        Refused above 63 (TSHORT's field)."""
        vil, vih, sk, ppm = float(self.bus["vil"]), float(self.bus["vih"]), float(self.bus["skew"]), float(self.bus["ppm"])
        top, bot = max(0.7, vih), min(0.3, vil)
        hi = self._span(line, "rise", vil, top) + self._span(line, "fall", top, vil)
        lo = self._span(line, "fall", vih, bot) + self._span(line, "rise", bot, vih)
        n = max(math.ceil((max(hi, lo) + float(self.bus["tsp"]) + sk) * (1 + ppm) + 2 + 1e-9), 5)
        if n > AGE_MAX - 1:
            raise AsmError(f".line: short-level taint {n} cycles exceeds TSHORT's {AGE_MAX - 1} (an edge too slow for this clock)")
        return n

    def directive_rx(self, rest):
        """.rx DATA, CLOCK, TIME: the 300 ns window (OUR definition, motivated by UM10204 Rev. 6 Table 10
        note [3], a 300 ns internal hold in every receiver; ISA-V1-DIFF 2.R): a DATA change that
        CLOCK's fall follows within TIME is a window edge: classified as a data change for every other
        rule; a fall is reported as "tHD;STA|tHD;DAT", a rise is CAN'T TELL. Defines:
          RX_W     the flag W window for CLOCK's fall after a DATA event: a DATA edge the pads see
                   while CLOCK is high is data (not START / STOP) if CLOCK's fall started less than
                   TIME after it, i.e. possibly if the pads report that fall within
                   ceil(TIME + p_fall,hi - p_lo + skew) + 1 cycles (p: pad offsets from the first spec
                   crossing; +1: the report uncertainty);
          RX_WAIT  max(RX_W, BUS_W): how long a program holds a snapshot before testing W.
        Refuses a bus on which a DATA edge that the pads see AFTER CLOCK's fall (or within the 2-cycle
        report uncertainty of it) could have started TIME or more before that fall: such an edge would
        be a START / STOP by the definition, and the referee reads it as data. That needs
        p_DATA,hi - p_CLOCKfall,lo + skew + 2 cycles < TIME."""
        parts = [a.strip() for a in rest.split(",")]
        if len(parts) != 3 or parts[0] not in self.lines or parts[1] not in self.lines or parts[0] == parts[1]:
            raise AsmError(".rx DATA, CLOCK, TIME: two different declared .line names and a time")
        data, clk = self.lines[parts[0]], self.lines[parts[1]]
        h = self.cycles(parts[2])
        sk = self.bus["skew"]
        offs = [self.edge_offsets(ln, d, "first") for ln in self.lines.values() for d in ("rise", "fall")]
        lo_min = min(lo for lo, _ in offs)
        c_lo, c_hi = self.edge_offsets(clk, "fall", "first")
        d_hi = max(self.edge_offsets(data, d, "first")[1] for d in ("rise", "fall"))
        lead = d_hi - c_lo + sk + 2
        if lead >= h:
            raise AsmError(f".rx {parts[0]}, {parts[1]}: a {parts[0]} edge seen after {parts[1]}'s fall may have started "
                           f"{float(lead):.2f} cycles before it, not less than the {float(h):.2f}-cycle receiver rule: "
                           "this bus is too slow for the referee to read data changes by the rule. Refused")
        x = h + c_hi - lo_min + sk
        self.names["RX_W"] = Fraction(-((-x.numerator) // x.denominator) + 1)
        if self.names["RX_W"] > 63:
            raise AsmError(f".rx: window {self.names['RX_W']} cycles exceeds TWIN's 63")
        self.names["RX_WAIT"] = max(self.names["RX_W"], self.names["BUS_W"])
        self.notes.append(f".rx {parts[0]}, {parts[1]}: {float(h):.2f} cycles; RX_W {self.names['RX_W']}, "
                          f"largest lead of a {parts[0]} edge seen after the fall {float(lead):.2f} cycles")

    @staticmethod
    def _keyvals(rest, keys, optional=frozenset()):
        kv = {}
        for p in rest.split(","):
            w = p.split(None, 1)
            if len(w) != 2 or w[0] not in keys | optional or w[0] in kv:
                raise AsmError(f"expected {', '.join(sorted(keys))} once each (optional: {', '.join(sorted(optional)) or '-'}), got {p.strip()!r}")
            kv[w[0]] = w[1].strip()
        if set(kv) - set(optional) != keys:
            raise AsmError(f"missing {', '.join(sorted(keys - set(kv)))}")
        return kv

    def edge_offsets(self, line, d, lvl):
        """(lo, hi) in cycles: where the PAD crossing of this line's d-edge can lie relative to the
        crossing of the spec level lvl ("first" or "last": rise 30% / 70%, fall 70% / 30%), before
        skew. The pad switches at some level in [vil, vih] (.bus). Edge shape (assumption (a1)):
        monotonic, and with level-to-time map that of an RC edge ("rc" lines) or, for "scope" lines,
        either linear or RC (the union of both is taken), scaled so that its 30%-70% time is the
        declared T. With vil = 0.3 and vih = 0.7 this is the old [0, T] / [-T, 0]."""
        T = float(line[d])
        tau = T / math.log(7 / 3)
        vil, vih = float(self.bus["vil"]), float(self.bus["vih"])
        rise = d == "rise"
        spec = (0.3 if lvl == "first" else 0.7) if rise else (0.7 if lvl == "first" else 0.3)

        def t(v, kind):  # crossing time of level v, up to a constant
            if kind == "lin":
                return T * ((v - 0.3) if rise else (0.7 - v)) / 0.4
            return -tau * math.log(1 - v) if rise else -tau * math.log(v)

        # The declared T is the SLOWEST the edge can be: a real edge may be faster (any 30%-70% time in
        # [0, T]), and every offset scales with it (linearly, for both shapes), so the range must
        # include 0 as well (with vil < 0.3 < 0.7 < vih it did anyway; with a threshold range
        # strictly between the spec levels it does not: found by the guard brute force, 18 Nov).
        lo = hi = 0.0
        for kind in line["model"][d]:
            a, b = t(vil, kind) - t(spec, kind), t(vih, kind) - t(spec, kind)
            lo, hi = min(lo, a, b), max(hi, a, b)
        # widen by a hair so the float log never rounds a bound the unsafe way
        return Fraction(lo - 1e-9).limit_denominator(10**9) - Fraction(1, 10**8), \
            Fraction(hi + 1e-9).limit_denominator(10**9) + Fraction(1, 10**8)

    def _windows(self):
        """Flag W windows (TWIN), whole cycles: NAME_RISE_W / NAME_FALL_W / NAME_W and BUS_W. A pad
        pair "a then b" (different lines) can truly be "b then a" (at their first spec crossings,
        which the protocol orders by) only if the pad gap is below p_b,hi - p_a,lo + skew, where p is
        an edge's pad offset from its first spec crossing. So b's window is that bound with the
        smallest p_a,lo over every declared edge, rounded up, + 1 for the report uncertainty (the
        reported gap exceeds the pad gap by less than 2 cycles; TWIN is compared with <=)."""
        sk = self.bus["skew"]
        offs = {(n, d): self.edge_offsets(ln, d, "first") for n, ln in self.lines.items() for d in ("rise", "fall")}
        lo_min = min(lo for lo, _ in offs.values())
        for n in self.lines:
            ws = {}
            for d, key in (("rise", "RISE_W"), ("fall", "FALL_W")):
                x = offs[(n, d)][1] - lo_min + sk
                ws[key] = Fraction(-((-x.numerator) // x.denominator) + 1)
                self.names[f"{n}_{key}"] = ws[key]
            self.names[f"{n}_W"] = max(ws.values())
        # BUS_W: the largest window: once it has passed since a trigger, that trigger's W is final
        self.names["BUS_W"] = max(self.names[f"{n}_W"] for n in self.lines)
        # v1 (F): BUS_SHORT: the largest short-level threshold: a JUDGE issued more than BUS_SHORT
        # cycles after its newest edge is not tainted by "the level so far" of that edge; BUS_HOLD:
        # how long a handler holds an event before judging, so that both W and the taint are final
        self.names["BUS_SHORT"] = Fraction(max(ln["short"] for ln in self.lines.values()))
        self.names["BUS_HOLD"] = max(self.names["BUS_W"], self.names["BUS_SHORT"])

    def end_range(self, spec):
        """'LINE rise|fall|any LEVEL' -> (e_min, e_max) in cycles: where the pad crossing can lie
        relative to the spec-level crossing of that end (pad time - spec time), before skew; see
        edge_offsets for the threshold range and edge-shape assumption."""
        if spec.strip() == "NOW":  # v1 (T): the moment of `tnow`: no pad, no spec level (offset 0; the
            return Fraction(0), Fraction(0)  # start's pad-path delay only lengthens the true interval)
        w = spec.split()
        if len(w) != 3 or w[0] not in self.lines or w[1] not in ("rise", "fall", "any") or \
                w[2] not in ("first", "last", "30", "70", "any"):
            raise AsmError(f"interval end {spec!r}: expected LINE rise|fall|any first|last|30|70|any")
        line, lo, hi = self.lines[w[0]], None, None
        for d in (("rise", "fall") if w[1] == "any" else (w[1],)):
            lvl = w[2]
            if lvl in ("30", "70"):  # rise crosses 30% first, 70% last; a fall the other way round
                lvl = "first" if (lvl == "30") == (d == "rise") else "last"
            for lv in (("first", "last") if lvl == "any" else (lvl,)):
                a, b = self.edge_offsets(line, d, lv)
                lo, hi = (a if lo is None else min(lo, a)), (b if hi is None else max(hi, b))
        return lo, hi

    def derive_guard(self, n, start, end):
        """n: the bound in 1/16 cycle. -> (g_minus, g_plus) in 1/16 cycle (see ISA-V1-DIFF 2.D):
        D = pad interval - spec interval in real time = e_end - e_start + skew difference, so
        D_max = e_end.max - e_start.min + skew, D_min = e_end.min - e_start.max - skew; the chip
        counts (1 + eps) x real time, |eps| <= ppm. Then
          g_plus  = max(0, D_max + ppm x |N + D_max|),   g_minus = max(0, -D_min + ppm x |N + D_min|)."""
        if self.bus is None:
            raise AsmError(".bound with interval ends needs .bus and .line")
        s_lo, s_hi = self.end_range(start)
        e_lo, e_hi = self.end_range(end)
        sk, ppm, N = self.bus["skew"], self.bus["ppm"], n / FRAC
        d_max, d_min = e_hi - s_lo + sk, e_lo - s_hi - sk
        g_plus = max(Fraction(0), d_max + ppm * abs(N + d_max))
        g_minus = max(Fraction(0), -d_min + ppm * abs(N + d_min))
        return g_minus * FRAC, g_plus * FRAC

    SHORT_LEVEL = 5  # ISA v1 (F): the default short-level threshold of a channel with no `.tshort` (17 Nov's value)

    def list_unjudgeable(self):
        """Owner's item 6 (18 Nov): per declared bus, the bounds that cannot be judged at all. For a
        min bound N > 0 declared with its two ends, a VIOLATION needs m + 2 <= n_lo (u = 2 cycles), so
        the largest violating measurement is m_v = floor((n_lo - 32) / 16) cycles. The bound cannot
        be judged on this bus if
          - its ends are on DIFFERENT lines and m_v < 2 (two edges 0-1 cycles apart are too close to
            order: flagged), or every violating interval (2 <= m <= m_v) has its end edge within that
            edge's close-edge window (NAME_RISE_W / NAME_FALL_W; for `any`, the smaller of the two):
            flag W, so a program that tests W skips it;
          - its ends are on the SAME line (one level, or a run of levels, of one line) and m_v <= 5:
            every violation is a level of 5 cycles or less, which the short-level taint (F) flags.
        Listed as notes ("cannot be judged by this program on this bus: ...": a property of the
        program (how it tests W and the taint) on the declared bus, finding 8 of the fifth review) and
        in self.unjudgeable. Max bounds and
        bounds of 0 ns or less (order tests, a negative-hold rule) are not listed: their violations
        are not bounded by the guard."""
        self.unjudgeable = []
        for idx in sorted(self.bound_ends):
            kind, n, start, end = self.bound_ends[idx]
            if kind != "min" or n <= 0:
                continue
            n_lo = self.bounds[idx][0]
            n_lo -= (1 << 20) if n_lo & 0x80000 else 0
            m_v = (n_lo - 32) // 16
            s_line, e_line = start.split()[0], end.split()[0]
            if e_line == "NOW":  # v1 (T): judged one-sided at a timeout, not by an edge pair
                continue
            why = None
            if s_line == e_line:
                short = self.short[self.lines[s_line]["ch"]]
                if m_v <= short:
                    why = (f"a VIOLATION needs m <= {m_v} cycles: a level of {short} cycles or less, "
                           f"which the short-level taint flags ({s_line}_SHORT)")
            else:
                e_dirs = ("rise", "fall") if end.split()[1] == "any" else (end.split()[1],)
                win = min(int(self.names[f"{e_line}_{d.upper()}_W"]) for d in e_dirs)
                if m_v < 2:
                    why = f"no VIOLATION possible (it needs m <= {m_v} cycles: within the 2-cycle order uncertainty)"
                elif m_v <= win:
                    why = (f"every VIOLATION (m <= {m_v} cycles) has its end edge ({end}) within that edge's "
                           f"close-edge window ({win} cycles): flag W")
            if why:
                note = f"bound {idx} ({start} -> {end}): cannot be judged by this program on this bus: {why}"
                self.unjudgeable.append(note)
                self.notes.append(note)

    def size(self, mnemonic, args):
        if mnemonic == "waitd" and args:
            try:
                n = self.nearest(args[0], 0, 1 << 30, "waitd")
            except AsmError:
                return 1  # label-dependent: must be small, checked in encode
            k = max(1, -(-n // N_MAX))
            if k > 1:
                self.notes.append(f"waitd {n}: split into {k} WAITDs (+{k - 1} words)")
            return k
        return 1

    # -- pass 2: encoding ---------------------------------------------------

    def encode(self, mnemonic, args):
        if mnemonic == "tnow":  # v1 (T): `tnow X|Y` = TSGET with e = 3 (NOW); no opcode of its own
            if len(args) != 1 or args[0] not in T.ENUMS["r"]:
                raise AsmError("tnow X | Y")
            return [encode_word("tsget", {"r": T.ENUMS["r"][args[0]], "ch": 0, "e": T.ENUMS["e"]["any"]})]
        if mnemonic in T.ALIASES:
            return self.encode("br", [T.ALIASES[mnemonic]] + args)
        if mnemonic in ("twin", "tshort"):  # review 9: image configuration since 27 Nov
            raise AsmError(f"{mnemonic} is image configuration since review 9: write `.{mnemonic} ...` (a directive)")
        if mnemonic not in T.INSTR:
            raise AsmError(f"unknown instruction {mnemonic!r}")
        spec = T.INSTR[mnemonic]
        if mnemonic == "waitd":
            n = self.nearest(args[0], 0, 1 << 30, "waitd")
            parts = [N_MAX] * (n // N_MAX) + ([n % N_MAX] if n % N_MAX or n == 0 else [])
            return [encode_word("waitd", {"n": p}) for p in parts]
        values = {}
        required = [f for f, opt in spec["operands"] if not opt]
        optional = [f for f, opt in spec["operands"] if opt]
        if len(args) < len(required):
            raise AsmError(f"{mnemonic} needs {', '.join(required)}")
        for f, a in zip(required, args):
            values[f] = self.operand(mnemonic, f, a)
        for a in args[len(required):]:
            key = a.lower()
            enum_f = [f for f in optional if f in T.ENUMS and a in T.ENUMS[f]]  # v1: any optional enum
            if (key if key in T.FLAG_KEYWORDS else (enum_f or [None])[0]) in values:
                raise AsmError(f"{mnemonic}: operand {a!r} repeats or contradicts an earlier one")
            if key in T.FLAG_KEYWORDS and key in optional:
                values[key] = 1
            elif enum_f:
                values[enum_f[0]] = T.ENUMS[enum_f[0]][a]
            else:
                raise AsmError(f"{mnemonic}: unexpected operand {a!r}")
        if mnemonic in ("tmo", "tmon") and "x16" in values:
            values["t"] = self.integer(args[0], 0, T_MAX, "timeout (x16 units)")
        elif mnemonic in ("tmo", "tmon"):
            t = self.cycles(args[0])
            cyc = -(-t.numerator // t.denominator)  # round up: never time out early
            if cyc > T_MAX:
                units = -(-cyc // 16)
                if units > T_MAX:
                    raise AsmError(f"timeout {args[0]} = {cyc} cycles exceeds {T_MAX * 16}")
                self.notes.append(f"{mnemonic} {args[0]}: {cyc} cycles -> {units} x 16 = {units * 16}")
                values["t"], values["x16"] = units, 1
            else:
                values["t"] = cyc
        if mnemonic in ("trig", "trigq") and values.get("e") == T.ENUMS["e"]["last"]:
            raise AsmError(f"{mnemonic} needs rise, fall or any")
        if mnemonic in ("trig", "trigq") and not re.fullmatch(r"\s*CH[0-3](\s*\|\s*CH[0-3])*\s*", args[0]):
            # v0.3 wrote a channel NUMBER here (trig 1, rise = channel 1); v1 takes a MASK. Only the
            # names CH0..CH3 joined by | are accepted, so an old source (or `.equ SCL 1`) cannot
            # silently select a different channel.
            raise AsmError("trig takes a channel mask in v1: write CH0, CH1, CH0|CH1 ... (not a channel number)")
        if mnemonic in ("trig", "trigq") and not values.get("tm"):
            raise AsmError("trig needs a non-empty channel mask (CH0 | CH1 ...)")
        if mnemonic == "tsget" and values.get("e") == T.ENUMS["e"]["any"]:
            raise AsmError("tsget needs rise, fall or last (NOW: `tnow X|Y`)")
        if mnemonic == "shi" and values.get("sm") == T.ENUMS["sm"]["crc"]:
            raise AsmError("shi has no crc mode")
        return [encode_word(mnemonic, values)]

    def operand(self, mnemonic, f, a):
        hi, lo = T.FIELDS[f]
        width = hi - lo + 1
        if f in T.ENUMS and a in T.ENUMS[f]:
            return T.ENUMS[f][a]
        if f == "t" and mnemonic in ("tmo", "tmon"):
            return 0  # filled in by encode (rounding, x16)
        if f == "imm":
            return self.integer(a, -128, 255, "immediate") & 0xFF
        if f == "a":  # post-tag diff 4: JMP / LOOP, any word of this engine (9 bits)
            return self.integer(a, 0, self.engine_words - 1, "address")
        if f == "pa":  # post-tag diff 4: BR, a word of its own page (layout() expands the others)
            v = self.integer(a, 0, self.engine_words - 1, "address")
            if v // PAGE != self._addr // PAGE:
                raise AsmError(f"BR at {self._addr:#05x}: target {v:#05x} is in another 128-word page")
            return v % PAGE
        return self.integer(a, 0, (1 << width) - 1, f"operand {f}")

    # -- image --------------------------------------------------------------

    def image(self, words, size=None):
        """v1 image format 5 for an engine of `size` words (default: the assembler's size)."""
        size = size or self.engine_words
        if len(words) > size:
            raise AsmError(f"program is {len(words)} words; the engine holds {size}")
        prog = list(words) + [HALT_WORD] * (size - len(words))
        bw = []
        bounds = [(0, 0, 0)] * BOUNDS if self.player else self.bounds  # post-tag diff 1: the Player's are 0
        for n_lo, width, is_max in bounds:  # v1 (D): {n_lo[19:4]}; {n_lo[3:0], 0, is_max, width[9:0]}
            bw += [(n_lo >> 4) & 0xFFFF, ((n_lo & 0xF) << 12) | (is_max << 10) | width]
        # v1 (review 9): the configuration words, after the claimed-pin mask
        cfg = [(self.twin[ch][1] << 6) | self.twin[ch][0] for ch in range(4)]
        cfg += [(self.short[1] << 6) | self.short[0], (self.short[3] << 6) | self.short[2]]
        if self.player:  # post-tag diff 1: the Player has no TWIN / SHORT; its configuration words are 0
            cfg = [0] * CFG_WORDS
        img = prog + bw + [claimed_pins(words)] + cfg
        assert len(img) == image_words(size)
        return img


def encode_word(mnemonic, values):
    spec = T.INSTR[mnemonic]
    w = spec["opcode"] << T.OPCODE_SHIFT
    for f, _ in spec["operands"]:
        v = values.get(f, 0)
        hi, lo = T.FIELDS[f]
        if v >> (hi - lo + 1):
            raise AsmError(f"{mnemonic}: {f} = {v} doesn't fit in {hi - lo + 1} bits")
        w |= v << lo
    return w


def decode_word(w):
    """-> (mnemonic, {field: value})"""
    m = T.OPCODES.get(w >> T.OPCODE_SHIFT)
    if m is None:
        return None, {}
    vals = {}
    for f, _ in T.INSTR[m]["operands"]:
        hi, lo = T.FIELDS[f]
        vals[f] = (w >> lo) & ((1 << (hi - lo + 1)) - 1)
    return m, vals


def claimed_pins(words):
    mask = 0
    for w in words:
        m, v = decode_word(w)
        if m in ("set", "sho"):
            mask |= 1 << v["p"]
    return mask


def crc16_bytes(data, crc=0xFFFF):
    """CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF, no reflection, no final xor)."""
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return crc


def crc16(words):
    """CRC-16/CCITT-FALSE over 16-bit words, each word high byte first."""
    return crc16_bytes(b"".join(bytes([(w >> 8) & 0xFF, w & 0xFF]) for w in words))


def global_image(pins=None, mux=None, engines=1, g=0):
    """pins: {pin: (owner 0/1/2 (3: the v1 non-PASS pulse), mode 0 input/1 push-pull/2 open-drain)};
    mux: 4 sources; g: v1 (G) word 7 = {enable[15], viol_only[14], length - 1 [7:4], pin[3:0]}."""
    pins = pins or {}
    mux = mux or [0, 0, 0, 0]
    w = [0x5246, (6 << 8) | engines, 0, 0, 0, 0, 0, g & 0xFFFF]  # v1: format 5 (review 9: + TWIN / SHORT words); 6 (post-tag diff 4)
    for p, (owner, mode) in pins.items():
        nib = (owner << 2) | mode
        w[2 + p // 4] |= nib << (4 * (p % 4))
    for ch, src in enumerate(mux):
        w[6] |= src << (4 * ch)
    return w


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("source")
    ap.add_argument("--clock-hz", type=float)
    ap.add_argument("--image", action="store_true", help="print the engine image and its CRC")
    ap.add_argument("--words", type=int, default=PROGRAM_WORDS, choices=ENGINE_SIZES, help="the engine's program size")
    ap.add_argument("--player", action="store_true", help="a Player image (bound and configuration words 0)")
    args = ap.parse_args(argv)
    asm = Assembler(args.clock_hz, args.words, player=args.player)
    try:
        words = asm.assemble(Path(args.source).read_text())
    except AsmError as e:
        sys.exit(f"{args.source}: {e}")
    out = asm.image(words) if args.image else words
    for w in out:
        print(f"{w:04x}")
    if args.image:
        print(f"crc {crc16(out):04x}")
    for n in asm.notes:
        print(f"; {n}", file=sys.stderr)
    print(f"; {len(words)} of {asm.engine_words} words", file=sys.stderr)


if __name__ == "__main__":
    main()
