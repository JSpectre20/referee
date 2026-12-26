# SPDX-License-Identifier: Apache-2.0
"""Cycle-accurate reference model of the chip's two engines, for the RTL lockstep tests.

Since RTL v1 slice 2 this is a WRAPPER of the tag's model, spike/model_v1.py (ISA v1.0, one
engine), not a model of its own (docs/rtl-v1-plan.md, "Lockstep model"):

  - two `model_v1.Model` instances, engine 0 the Referee (no bitstream unit) and engine 1 the
    Player (no referee hardware: TRIG, TRIGQ, REL and JUDGE do nothing, TSGET reads "no valid
    snapshot", S stays 0), sharing the global image; edge_ts and the input synchronizers are
    computed by each instance from the same inputs (the Player reads no snapshot, so its copy of
    the timestamps is never used);
  - one switch per ISA v1 item that a LATER slice builds (SLICES). A switch that is off makes the
    wrapper behave as the v0.3 machine does for that item, which is what the RTL does until the
    slice lands; each slice turns its switch on, and with every switch on the engines are the
    tag's model (test/tools/test_isa.py checks that). Switches are added here, never in spike/;
  - ISA-V1-DIFF 7, post-tag diff 3 (always; owner, 2 Dec): a TAKEN JMP / BR / LOOP whose target
    is at or above the engine's size halts the engine as HALT does (the pc stays on the jump, RC is
    not decremented) and sets the sticky PC_FAULT: status bit 8, which the host reads and clears
    with 'Q' e 2 (fault_clear); a RUN clears it too, the 'Q' e 0 clear does not;
  - post-tag diff 4 (SRAM step 2, in spike/model_v1.py itself): 9-bit JMP / LOOP targets, BR inside
    its own 128-word page, sizes up to 512 words, image format 6;
  - the image as the chip stores it (format 5: the Player keeps only its program and the
    claimed-pin mask, the Referee 12 bits of each configuration word; ISA-V1-DIFF 7, diffs 1, 2),
    the engine sizes and STATS_MINMAX of the variant under test (tools/refasm.py: isa.yaml's
    defaults or the environment; the 80-word Player of variant C included).

Host operations are methods called between cycles (engine ones take `e`, default 0);
`step(ui_in, uio_in)` runs one cycle. Per-engine state is in `Model.eng[e]`.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(1, str(HERE.parent / "spike"))
import isa_tables as T  # noqa: E402
from refasm import BOUNDS, ENGINES, program_words, stats_minmax  # noqa: E402

import asm_v1  # noqa: E402
import model_v1  # noqa: E402

# The engine sizes are a chip parameter (multiples of 16, 64..512 since SRAM step 2, post-tag diff 4:
# 512 / 512 is the default; variant C's 80-word Player and the 112 / 128 variants stay supported).
asm_v1.ENGINE_SIZES = model_v1.ENGINE_SIZES = tuple(range(64, 513, 16))

M16 = 0xFFFF
UO_PINS = model_v1.UO_PINS
E = T.ENUMS
OPC = {k: v["opcode"] for k, v in T.INSTR.items()}

# switch -> the RTL v1 slice that builds it (docs/rtl-v1-plan.md). Slices 2 (C1, E1), 3 (QP), 4 (D, J),
# 5 (E2, K) and 6 (M) are in.
SLICES = {
    "QP": 3,     # snapshot queue (depth 2), poison / RESYNC / DESYNC, header bit 10 = poisoned, LOST
                 # redefined, tag reset F = 1 (review 9 F2), epoch-reuse invalidation (F7)
    "D": 4,      # guard band: signed n_lo + 10-bit width (off: v0.3 {n_lo, inexact, is_max})
    "J": 4,      # judge b, flag (off: push mode 3 = no push, stats updated, as v0.3)
    "E2": 5,     # TSTS, flag A (off: TSTS is a NOP)
    "K": 5,      # TRIGQ (off: a NOP)
    "M": 6,      # SEEN, OLD-OK / YOUNG, m_rule, the SEEN rule
    "F": 7,      # short-level taint
    "W": 8,      # close-edge windows, flag W (off: W reads 0)
    "T": 9,      # tnow = TSGET e = 3 (off: e = 3 reads the fall, as v0.3's e & 1)
    "STATS": 10,  # count-only stats for all 16 bounds + the poisoned counter (off: bounds 0-3)
    "G": 10,     # non-PASS pulse (off: global word 7 is ignored)
    "A": 11,     # separate SRO / SRI and `o` (off: one shift register SR)
    "C2": 11,    # the Player's CRC / parity unit (off: CRCP / BSC NOP, Z / U read 0)
    "C3": 99,    # bit stuffing: DROPPED (2 Dec), no slice builds it. Off: SHO / SHI with sm = stuff act as
                 # data (as on the Referee, and as the reserved sm = 3), BSC's `st` is ignored, U reads 0
}
BUILT = 11  # the last RTL v1 slice built


def switches(built=BUILT):
    """{switch: on} for the chip after slice `built` (99: every switch on, the tag's model)."""
    return {k: s <= built for k, s in SLICES.items()}


def s16(v):
    v &= M16
    return v - 0x10000 if v & 0x8000 else v


# v0.3's rule is v1's with width = the 1-bit `inexact` (and n_lo unsigned): the D-off verdict
verdict_rule = model_v1.verdict_rule

_NOP = 0


def _field(w, f, v):
    hi, lo = T.FIELDS[f]
    mask = ((1 << (hi - lo + 1)) - 1) << lo
    return (w & ~mask) | (v << lo)


class V1Engine(model_v1.Model):
    """One engine: model_v1.Model with the switches of the slices not built yet turned off."""

    def __init__(self, idx, words, referee, sw):
        self.idx, self.referee, self.sw = idx, referee, dict(sw)
        self.minmax = True
        # the tag model's own class switches, per instance (set before __init__ resets the core)
        if not sw["QP"]:  # (when on, the tag model's class attributes stay in force: its negative controls)
            self.TAG_RESET_F, self.EPOCH_INVALIDATE = 0, False
        if not sw["M"]:  # (when on, the tag model's class attributes stay in force: its negative controls)
            self.MODEL_M = self.SEEN_RULE = False
        if not sw["F"]:
            self.TAINT = False
        self.SR = 0
        super().__init__(words=words, depth=2 if sw["QP"] else 1, bitstream=bool(sw["C2"] and not referee))

    def _reset_core(self):
        super()._reset_core()
        self.pc_fault = 0  # post-tag diff 3: cleared by reset and by a RUN
        self.SR = 0  # (A off: SRO and SRI are one register)
        if not self.sw["QP"]:
            self.poison = 0
            self.trig03 = None  # v0.3 snapshot: (armed rises, armed falls) as channel masks
            self.cap_stage = 0  # 0 idle, 1 = trigger was last cycle, 2 = capture this cycle
            self.trig_pend = set()  # the trigger edges reported in r

    def owned(self, p):
        owner, mode = self.pin_cfg(p)
        return owner == self.idx + 1 and mode != 0 and (p < 8 or mode == 1)

    def g_pin(self):
        return super().g_pin() if self.sw["G"] else None

    def _close(self):
        return super()._close() if self.sw["W"] else 0

    # -- issue: substitute what this chip does not have yet --------------------------------

    def _substitute(self, w):
        m, f = model_v1.decode_word(w)
        sw = self.sw
        if not self.referee and m in ("trig", "trigq", "rel", "judge"):
            return _NOP  # the Player has no referee hardware
        if (m in ("resync", "desync") and not sw["QP"]) or (m == "tsts" and not sw["E2"]) \
                or (m == "trigq" and not sw["K"]):
            return _NOP
        if not sw["C3"]:
            if m in ("sho", "shi") and f["sm"] == E["sm"]["stuff"]:
                return _field(w, "sm", 0)
            if m == "bsc":
                return _field(w, "st", 0)
        if m == "tsget" and f["e"] == E["e"]["any"] and not sw["T"]:
            return _field(w, "e", 1)  # v0.3: e & 1, the fall
        return w

    def _execute(self, now, inp):
        pc0, w = self.pc, self.img[self.pc]
        w2 = self._substitute(w)
        a_off = not self.sw["A"]
        if a_off:
            self.SRO = self.SRI = self.SR
        self.img[pc0] = w2
        rc0 = self.RC[0]
        try:
            rel = super()._execute(now, inp)
        finally:
            self.img[pc0] = w
        if self.pc >= self.words:  # post-tag diff 3: a taken jump to a missing word halts, PC_FAULT
            self.pc, self.RC[0] = pc0, rc0
            self._halt()
            self.pc_fault = 1
        if a_off:  # one shift register: at most one of the two changed
            self.SR = self.SRO if self.SRO != self.SR else self.SRI
            self.SRO = self.SRI = self.SR
        if not self.sw["QP"]:
            if self.trig is not None:  # TRIG: arm the v0.3 snapshot instead of the queue
                mask, kind = self.trig
                self.trig03 = (mask if kind in (0, 3) else 0, mask if kind in (1, 3) else 0)
                self.trig = None
            self._rel = rel
        return rel

    # -- one cycle: v0.3's single snapshot while QP is off ----------------------------------

    def step(self, ui_in, uio_in):
        if self.sw["QP"] or not self.referee:
            return super().step(ui_in, uio_in)
        ed, now, hist = self.edge, self.now, self.hist
        pulses = ed.pulses()
        was_running, trig, S0 = self.state == "running", self.trig03, self.S
        snap_next = None
        if self.cap_stage == 2:  # captured from edge_ts as latched at the end of r + 1
            tp = self.trig_pend
            ordb = [[int(hist[0][i][e] or (hist[1][i][e] and (i, e) not in tp) or hist[2][i][e])
                     for e in (0, 1)] for i in range(4)]
            snap_next = {"ts": [list(t) for t in ed.ts], "stale": [list(x) for x in ed.stale],
                         "seen": [list(x) for x in ed.seen], "r": self.cap_r, "last": list(ed.last_fall),
                         "missed": list(ed.missed), "ord": ordb, "level": list(ed.s3), "trig": set(tp),
                         "armed": set(), "pend": {"close": 0}, "shb": [list(x) for x in ed.shb],
                         "open": [1] * 4, "gap": 0}
        hits = set()
        if was_running and trig is not None:
            hits = {(ch, e) for ch in range(4) for e in (0, 1) if (trig[e] >> ch) & 1 and pulses[ch][e]}
        self._rel = 0
        super().step(ui_in, uio_in)
        if self._state0 == "check" and self.state == "running":
            return  # a RUN started: the core reset (snapshot included) wins
        self.S = S0
        lost_now = new_pending = 0
        if hits:
            if S0 or self.cap_stage:
                lost_now = 1
            else:
                new_pending = 1
                self.trig_pend, self.cap_r = hits, now
        if snap_next is not None:
            self.epoch = (self.epoch + 1) & 3
            snap_next["epoch"] = self.epoch
            self.snap, self.S, self.valid = snap_next, 1, 1
        elif self._rel:
            self.S = 0
        self.cap_stage = 1 if new_pending else (2 if self.cap_stage == 1 else 0)
        if lost_now:
            self.lost = min(self.lost + 1, 255)
            self.lost_since = 1

    # -- JUDGE cycle 2 ------------------------------------------------------------------------

    def _judge2(self, jp):
        sw = self.sw
        if all(sw[k] for k in ("D", "J", "QP", "STATS", "G")):
            return super()._judge2(jp)
        m, invalid, b = jp["m"], jp["invalid"], jp["b"]
        w_hi, w_lo = jp["w_hi"], jp["w_lo"]
        n_lo, is_max = (w_hi << 4) | (w_lo >> 12), (w_lo >> 10) & 1
        if sw["D"]:
            if n_lo & 0x80000:
                n_lo -= 1 << 20
            width = w_lo & 0x3FF
        else:
            width = (w_lo >> 11) & 1  # v0.3: the inexact bit
            assert not jp["mside"], "a one-sided verdict needs D"
        rule = model_v1.verdict_rule if not jp["mside"] else model_v1.m_rule
        v = rule(m, n_lo, width, is_max, invalid)
        if sw["J"] and jp["push"] == E["push"]["flag"]:
            v = rule(m, n_lo, width, is_max, jp["invalid"] and not (jp["poison"] and not (
                jp["fx"] or jp["fy"] or jp["ord"] or jp["tagbad"])))
            return int(v == "PASS"), int(v == "INDET")
        st = self.stats[b]
        if sw["STATS"]:
            k = 5 if jp["poison"] else {"PASS": 0, "VIOL": 1, "INDET": 2}[v]
            st[k] = min(st[k] + 1, M16)
        elif b < 4:
            k = {"PASS": 0, "VIOL": 1, "INDET": 2}[v]
            st[k] = min(st[k] + 1, M16)
        if b < 4 and not invalid and not jp["mside"]:
            st[3] = m if st[3] is None else min(st[3], m)
            st[4] = m if st[4] is None else max(st[4], m)
        g = self.glob[7]
        if sw["G"] and g >> 15 and v != "PASS" and (v == "VIOL" or not (g >> 14) & 1):
            self.g_left = ((g >> 4) & 0xF) + 1
        mode = jp["push"]
        if mode == E["push"]["all"] or (mode == E["push"]["nonpass"] and v != "PASS"):
            need = 1 + jp["raw"]
            if len(self.fifo_v) + self._popped_v + need <= 8:
                vcode = {"INDET": 0, "PASS": 1, "VIOL": 2}[v]
                msat = max(-4, min(3, m)) & 7
                bit10 = jp["poison"] if sw["QP"] else self.lost_since  # v0.3: L, a trigger was lost
                hdr = (vcode << 14 | jp["fx"] << 13 | jp["fy"] << 12 | jp["tagbad"] << 11 | bit10 << 10
                       | jp["ni"] << 9 | jp["raw"] << 8 | b << 4 | jp["ord"] << 3 | msat)
                self.fifo_v.append(hdr)
                if jp["raw"]:
                    self.fifo_v.append(m & M16)
            else:
                self.sticky["VERDICT_OVF"] = 1
        self.lost_since = 0
        return None

    def status(self):
        return super().status() | self.pc_fault << 8

    def fault_clear(self):
        self.pc_fault = 0

    def observe(self):
        """The registers the RTL has (one SR while A is off)."""
        o = {"state": self.state, "pc": self.pc, "X": self.X, "Y": self.Y, "RC": self.RC[0], "DL": self.DL,
             "TO": self.TO, "T": self.T, "C": self.C, "E": self.E, "S": self.S, "epoch": self.epoch,
             "lost": self.lost, "n_in": len(self.fifo_in), "n_out": len(self.fifo_out), "n_v": len(self.fifo_v)}
        if self.sw["J"] or self.sw["E2"]:  # flag A (J: the flag JUDGE; E2: TSTS)
            o["A"] = self.A
        if self.sw["QP"]:  # (and the X / Y tags: F, O, epoch; review 9 F2 / F7)
            o["poison"] = self.poison
            for r in ("X", "Y"):
                o["F" + r], o["O" + r], o["E" + r] = self.tag[r][:3]
        if self.sw["M"] and self.referee:  # the M tags as the RTL keeps them: OLD-OK, YOUNG (F = 0), SEEN, from a
            # valid snapshot (the Referee's: the Player's are tied to 0 in the RTL and nothing reads them; since slice
            # 9 its `tnow` would load NOW tags in the model)
            for r in ("X", "Y"):
                t = self.tag[r]
                mt = t[4]
                o["V" + r] = int(mt is not None)
                o["K" + r] = int(mt is not None and bool(mt["stale"]) and not mt["bad"])
                o["G" + r] = int(mt is not None and bool(mt["young"]) and not t[0])
                o["N" + r] = int(mt is not None and bool(mt["seen"]))
        if self.sw["F"] and self.referee:  # the taint state (slice 7): AGE, the short bits, each tag's taint
            ed = self.edge
            o["AGE"] = sum(ed.age[ch] << (6 * ch) for ch in range(4))
            o["SHBR"] = sum(ed.shb[ch][0] << ch for ch in range(4))
            o["SHBF"] = sum(ed.shb[ch][1] << ch for ch in range(4))
            o["TNTX"], o["TNTY"] = self._tainted(self.tag["X"]), self._tainted(self.tag["Y"])
        if self.sw["T"] and self.referee:  # the NOW tags (slice 9): the register was written by `tnow`
            o["NWX"], o["NWY"] = (int(bool((self.tag[r][4] or {}).get("now"))) for r in ("X", "Y"))
        if self.sw["W"] and self.referee:  # flag W of the head (slice 8), the register a BR reads
            o["W"] = self._close()
        if self.sw["A"]:
            o.update(SRO=self.SRO, SRI=self.SRI)
        else:
            o["SR"] = self.SR
        if self.sw["C2"] and not self.referee:  # the CRC / parity unit (slice 11); Z: the flag a BR reads
            o.update(L=self.L, POLY=self.POLY, tap=self.tap, inv=self.inv, Z=int(self.L == 0))
        return o


class Model:
    """The two engines: eng[0] the Referee, eng[1] the Player; `sw` the switches (switches())."""

    def __init__(self, sw=None):
        self.sw = switches() if sw is None else dict(sw)
        self.eng = [V1Engine(e, program_words(e), ENGINES[e]["referee_hardware"], self.sw)
                    for e in range(len(ENGINES))]
        self.ref = self.eng[0]
        self.ref.minmax = bool(stats_minmax())
        for en in self.eng[1:]:  # one global image
            en.glob = self.ref.glob

    @property
    def now(self):
        return self.ref.now

    @property
    def glob(self):
        return self.ref.glob

    @property
    def edge(self):
        return self.ref.edge

    def pin_cfg(self, p):
        return self.ref.pin_cfg(p)

    def mux(self, ch):
        return self.ref.mux(ch)

    def non_intrusive(self):
        return self.ref.non_intrusive()

    def all_halted0(self):
        return all(e._state0 == "halted" for e in self.eng)

    # -- host operations (between cycles) ----------------------------------------------------
    # Gated by the run state at the START of the cycle they arrive in; the global image (and its
    # CRC) needs every engine halted.

    def write_global(self, addr, word):
        if not self.all_halted0():
            return False
        self.glob[addr] = word & M16
        for en in self.eng:  # post-tag diff 5: released until the next passed RUN check
            en.ran = 0
        return True

    def write_engine(self, addr, word, e=0):
        """Image word addr of engine e as the engine stores it: the program and the mask (16 bits),
        the Referee's bounds (16 bits) and configuration words (12 bits); the Player keeps neither
        (they read 0: ISA-V1-DIFF 7, diffs 1, 2); an address past the image is dropped."""
        en = self.eng[e]
        if en._state0 != "halted":
            return False
        if addr >= len(en.img):
            return True
        ca = en.words + 2 * BOUNDS
        if addr < en.words or addr == ca:
            en.img[addr] = word & M16
        elif en.referee:
            en.img[addr] = word & (M16 if addr < ca else 0x0FFF)
        if addr > ca:
            en._load_cfg()
        return True

    def set_crc(self, sel, value):
        """sel 0 = global, 1 + e = engine e (as the host's 'C' command)."""
        if sel == 0:
            if not self.all_halted0():
                return False
            for en in self.eng:
                en.crc_exp[0] = value & M16
            return True
        en = self.eng[sel - 1]
        if en._state0 != "halted":
            return False
        en.crc_exp[1] = value & M16
        return True

    def run(self, e=0):
        return self.eng[e].run()

    def halt(self, e=0):
        self.eng[e].halt()

    def in_push(self, b, e=0):
        return self.eng[e].in_push(b)

    def out_pop(self, e=0):
        return self.eng[e].out_pop()

    # Referee only (engine 0): verdicts, stats, LOST
    def verdict_pop(self):
        return self.ref.verdict_pop()

    def stats_latch(self, slot):
        st, mm = self.ref.stats[slot], self.ref.minmax  # STATS_MINMAX = 0: min / max read 0
        self.ref.shadow = [st[0], st[1], st[2], (st[3] or 0) & M16 if mm else 0, (st[4] or 0) & M16 if mm else 0]
        if self.sw["STATS"]:
            self.ref.shadow.append(st[5])

    def stats_read(self, idx):
        return getattr(self.ref, "shadow", [0] * 6)[idx]

    def stats_clear(self, slot):
        self.ref.stats[slot] = [0, 0, 0, None, None, 0]

    def lost_clear(self):
        self.ref.lost = 0

    def status_clear(self, e=0):
        self.eng[e].status_clear()

    def status(self, e=0):
        return self.eng[e].status()

    def fault_clear(self, e=0):
        self.eng[e].fault_clear()

    def missed(self):
        """edge_ts's four sticky `missed` flags, bit i = judge channel i (host 'Q' 0 3, a pure read)."""
        return sum(int(m) << i for i, m in enumerate(self.edge.missed))

    # -- observable outputs -----------------------------------------------------------------

    def pins(self):
        """-> (uio_out, uio_oe, uo_out_bits): each pin follows its owner, once that owner has had
        a RUN start since reset and since the last global-config write (post-tag diff 5), and, with G, the
        non-PASS pulse pin."""
        uio_out = uio_oe = uo = 0
        for p in range(8):
            owner, mode = self.pin_cfg(p)
            if owner not in (1, 2) or not self.eng[owner - 1].ran:
                continue
            val = self.eng[owner - 1].out_val[p]
            if mode == 1:
                uio_oe |= 1 << p
                uio_out |= val << p
            elif mode == 2 and not val:
                uio_oe |= 1 << p
        for k, bit in enumerate(UO_PINS):
            p = 8 + k
            owner, mode = self.pin_cfg(p)
            if owner in (1, 2) and self.eng[owner - 1].ran and mode == 1:
                uo |= self.eng[owner - 1].out_val[p] << bit
        gp = self.ref.g_pin()
        if gp is not None and self.pin_cfg(gp) == (3, 1) and self.ref.ran:
            on = int(self.ref.g_left > 0)
            if gp < 8:
                uio_oe |= 1 << gp
                uio_out |= on << gp
            else:
                uo |= on << UO_PINS[gp - 8]
        return uio_out, uio_oe, uo

    def observe(self, e=0):
        uio_out, uio_oe, uo = self.pins()
        return dict(self.eng[e].observe(), uio_out=uio_out, uio_oe=uio_oe, uo=uo)

    def step(self, ui_in, uio_in):
        for en in self.eng:
            en.step(ui_in, uio_in)
