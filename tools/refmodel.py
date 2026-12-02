# SPDX-License-Identifier: Apache-2.0
"""Cycle-accurate reference model of the Referee engine subsystem (two engines).

Written from docs/isa-timing.md (the timing contract), not from the RTL, so the
lockstep tests compare two independent descriptions. Encodings come from the
generated tools/isa_tables.py.

What it models, per clock cycle:
  - input synchronizers for engine inputs 0..11 (uio_in[0..7], ui_in[0..3])
  - the judge-channel mux and edge_ts (4 channels, 16-bit timestamps), shared
  - the global config (pin owner none / engine 0 / engine 1 + mode, channel mux),
    writable only while both engines are halted
  - engine 0, the Referee: every instruction, deadlines DL/TO, flags, FIFOs, the
    snapshot (trigger, one-cycle delay, ORD window r-1..r+1, epoch, LOST), JUDGE +
    stats (JUDGE in two cycles: issue latches its inputs; the next cycle computes the
    verdict and does the push, VERDICT_OVF, stats and the L clear together)
  - engine 1, the Player (docs/isa-timing.md 0b, diffs 17-20): the same instructions
    with a 96-word program (pc + 1 wraps after the last word; targets 0..63) and no
    referee hardware: TRIG, REL, JUDGE do nothing, TSGET writes 0, S stays 0
  - images (ISA v1's format 5, docs/isa-timing.md 0b diff 24: program, 16 x 2 bound
    words, the claimed-pin mask, 6 configuration words; the Player keeps only its
    program and the mask, the Referee 12 bits of each configuration word), the RUN
    check (CRC + pin claims, 8 + P + 39 cycles), halt, open-drain release, per engine
  - the engine sizes and STATS_MINMAX of the variant under test (tools/refasm.py:
    isa.yaml's defaults or the environment)

Host operations are methods called between cycles (engine ones take `e`, default 0);
`step(ui_in, uio_in)` runs one cycle. Per-engine state is in `Model.eng[e]`.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isa_tables as T  # noqa: E402
from refasm import (BOUNDS, ENGINES, GLOBAL_WORDS, claims_addr, crc16, decode_word, image_words,  # noqa: E402
                    program_words, stats_minmax)

M16 = 0xFFFF
TS_W = 16
QUARTER = 1 << (TS_W - 2)
U_FX = 2 * 16  # u = 2 cycles, in 1/16 cycle
UO_PINS = [0, 1, 2, 3, 5, 6, 7]  # output pins 8..14 -> uo_out bits

E = T.ENUMS
OPC = {k: v["opcode"] for k, v in T.INSTR.items()}


def s16(v):
    v &= M16
    return v - 0x10000 if v & 0x8000 else v


def verdict_rule(m, n_lo, inexact, is_max, invalid):
    """-> 'PASS' | 'VIOL' | 'INDET'  (u = 2 cycles, sharp VIOLATION, two-sided rounding)."""
    if invalid:
        return "INDET"
    mk, n_hi = m * 16, n_lo + inexact
    if not is_max:
        if mk - U_FX >= n_hi:
            return "PASS"
        if mk + U_FX <= n_lo:
            return "VIOL"
    else:
        if mk + U_FX <= n_lo:
            return "PASS"
        if mk - U_FX >= n_hi:
            return "VIOL"
    return "INDET"


class EdgeTs:
    def __init__(self):
        self.s1 = [0] * 4
        self.s2 = [0] * 4
        self.s3 = [0] * 4
        self.warm = 0
        self.ts = [[0, 0] for _ in range(4)]  # [rise, fall]
        self.stale = [[1, 1] for _ in range(4)]
        self.missed = [0] * 4
        self.last_fall = [0] * 4

    def pulses(self):
        armed = self.warm == 3
        return [[armed and self.s2[i] and not self.s3[i], armed and not self.s2[i] and self.s3[i]] for i in range(4)]

    def next_latched(self, now, pulses):
        """Latched state at the end of this cycle (what a capture sees)."""
        ts = [list(t) for t in self.ts]
        stale = [list(s) for s in self.stale]
        last = list(self.last_fall)
        missed = list(self.missed)
        armed = self.warm == 3
        for i in range(4):
            for e in (0, 1):
                if pulses[i][e]:
                    ts[i][e] = now
                    stale[i][e] = 0
                elif (now - self.ts[i][e]) & M16 == QUARTER:
                    stale[i][e] = 1
            if pulses[i][0]:
                last[i] = 0
            if pulses[i][1]:
                last[i] = 1
            if armed and (self.s1[i] ^ self.s2[i]) and (self.s2[i] ^ self.s3[i]):
                missed[i] = 1
        return ts, stale, last, missed

    def commit(self, now, pulses, raw, clear_missed):
        ts, stale, last, missed = self.next_latched(now, pulses)
        self.ts, self.stale, self.last_fall = ts, stale, last
        self.missed = [0] * 4 if clear_missed else missed
        self.s3, self.s2, self.s1 = list(self.s2), list(self.s1), list(raw)
        if self.warm < 3:
            self.warm += 1


class Engine:
    """One engine's state. `referee` False = the Player (no referee hardware)."""

    def __init__(self, sysm, idx):
        cfg = ENGINES[idx]
        self.sys, self.idx = sysm, idx
        self.referee = cfg["referee_hardware"]
        self.words = program_words(idx)  # pc + 1 wraps here
        self.img = [0] * image_words(idx)
        self.check_cycles = GLOBAL_WORDS + image_words(idx)  # the RUN check: 159 at 112 words, 143 at 96
        self.claims_at = claims_addr(idx)
        self.minmax = bool(self.referee and stats_minmax())
        self.crc_exp = 0
        self.crc_got = [0, 0]  # (global, engine) as computed by this engine's last RUN check
        self.state = "halted"  # halted | check | running
        self._state0 = "halted"  # the state at the start of the last step (gates host writes)
        self.check_idx = 0
        self.crc_fail = 0
        self.fifo_in, self.fifo_out, self.fifo_v = [], [], []
        self.stats = [[0, 0, 0, None, None] for _ in range(4)]  # pass viol indet min max
        self.lost = 0
        self.sticky = {"OUT_OVF": 0, "VERDICT_OVF": 0, "IN_UNDERRUN": 0, "PIN_FAULT": 0}
        self.out_val = [1] * 15
        self.ran = 0  # a RUN of this engine has started since reset: before that its pins are not driven
        self.j_pend = None  # a JUDGE issued last cycle: its cycle 2 runs at the start of this step
        self._popped_v = 0  # a host verdict pop happened before this step (frees room only next cycle)
        self._reset_core()

    def _reset_core(self):
        self.pc = 0
        self.X = self.Y = self.SR = self.RC = 0
        self.DL = self.TO = 0
        self.T = self.C = self.E = 0
        self.wd_stall = 0
        self.tag = {"X": [0, 0, 0], "Y": [0, 0, 0]}  # F, O, epoch
        self.S = 0
        self.valid = 0
        self.epoch = 0
        self.cap_stage = 0  # 0 idle, 1 = trigger was last cycle, 2 = capture this cycle
        self.trig = None  # (ch, e)
        self.trig_pend = None  # (ch, e) of the trigger edge reported in r, while a capture is pending
        self.lost_since = 0
        self.snap = None
        self.hist = [[[0, 0] for _ in range(4)] for _ in range(3)]  # pulses at c-1, c-2, c-3

    def owned(self, p):
        owner, mode = self.sys.pin_cfg(p)
        return owner == self.idx + 1 and mode != 0 and (p < 8 or mode == 1)

    def claims_ok(self):
        mask = self.img[self.claims_at]
        return all(self.owned(p) for p in range(15) if mask >> p & 1) and not mask >> 15

    def _halt(self):
        self.state = "halted"
        for p in range(8):  # release open-drain pins
            if self.sys.pin_cfg(p)[1] == 2:
                self.out_val[p] = 1

    def status(self):
        st = self.sticky
        return (int(self.state == "check") << 7 | int(self.state == "running") << 6 | self.S << 5
                | self.crc_fail << 4 | st["PIN_FAULT"] << 3 | st["IN_UNDERRUN"] << 2
                | st["VERDICT_OVF"] << 1 | st["OUT_OVF"])

    def observe(self):
        return {
            "state": self.state, "pc": self.pc, "X": self.X, "Y": self.Y, "SR": self.SR,
            "RC": self.RC, "DL": self.DL, "TO": self.TO, "T": self.T, "C": self.C, "E": self.E,
            "S": self.S, "epoch": self.epoch, "lost": self.lost,
            "n_in": len(self.fifo_in), "n_out": len(self.fifo_out), "n_v": len(self.fifo_v),
        }

    # -- the RUN check (one step of it) ---------------------------------------

    def _check_step(self):
        """-> True if the check passes in this cycle (the engine starts this cycle)."""
        start = False
        if self.check_idx == self.check_cycles - 1:
            g = self.sys.glob
            ok = (crc16(g) == self.sys.crc_exp_g and crc16(self.img) == self.crc_exp and self.claims_ok())
            self.crc_got = [crc16(g), crc16(self.img)]
            if ok:
                start = True
            else:
                self.crc_fail = 1
                self.state = "halted"
        self.check_idx += 1
        return start

    def _start(self, now):
        self.ran = 1
        self.state = "running"
        self._reset_core()
        self.DL = self.TO = (now + 1) & M16
        for k in self.sticky:
            self.sticky[k] = 0
        self.crc_fail = 0

    # -- the engine ----------------------------------------------------------

    def _execute(self, now, inp):
        """Issue at most one instruction; returns 1 if it was REL."""
        if self.wd_stall and s16(now - self.DL) < 0:
            return 0
        self.wd_stall = 0
        m, f = decode_word(self.img[self.pc])
        nxt = (self.pc + 1) % self.words  # the Player runs 63 -> 64 .. 95 -> 0
        rel = 0
        if m is None or m == "nop":
            pass
        elif m == "halt":
            self._halt()
            return 0
        elif m in ("set", "sho"):
            if m == "set":
                bit = f["v"]
            else:
                bit = (self.SR >> 15) & 1 if f["msb"] else self.SR & 1
                self.SR = ((self.SR << 1) | 1) & M16 if f["msb"] else (self.SR >> 1) | 0x8000
            if f["p"] < 15 and self.owned(f["p"]):
                self.out_val[f["p"]] = bit
            else:
                self.sticky["PIN_FAULT"] = 1
        elif m == "shi":
            b = inp[f["q"]]
            self.C = b
            self.SR = ((self.SR << 1) | b) & M16 if f["msb"] else (b << 15) | (self.SR >> 1)
        elif m == "tstp":
            self.C = inp[f["q"]]
        elif m == "mark":
            self.DL = now
        elif m in ("tmo", "tmon"):
            base = self.DL if m == "tmo" else now
            self.TO = (base + f["t"] * (16 if f["x16"] else 1)) & M16
        elif m == "waitd":
            self.DL = (self.DL + f["n"]) & M16
            self.wd_stall = 1
        elif m in ("waitp", "waits"):
            # (the Player's S is always 0: its WAITS ends only by the timeout)
            ev = (inp[f["q"]] == f["v"]) if m == "waitp" else bool(self.S)
            if ev:
                self.T = 0
            elif s16(now - self.TO) >= 0:
                self.T = 1
            else:
                return 0  # keep waiting at this pc
        elif m == "jmp":
            nxt = f["a"]
        elif m == "br":
            flag = [self.T, self.C, self.E, self.S][f["c"] >> 1]
            if flag ^ (f["c"] & 1):
                nxt = f["a"]
        elif m == "loop":
            if self.RC:
                self.RC -= 1
                nxt = f["a"]
        elif m == "ldrc":
            self.RC = f["imm"]
        elif m == "ldsr":
            self.SR = (self.SR & 0x00FF) | (f["imm"] << 8) if f["hi"] else (self.SR & 0xFF00) | f["imm"]
        elif m == "cmp":
            byte = (self.SR >> 8) & 0xFF if f["hi"] else self.SR & 0xFF
            self.C = int(byte == f["imm"])
        elif m == "pull":
            if self.fifo_in:
                b = self.fifo_in.pop(0)
                self.SR = (self.SR & 0x00FF) | (b << 8) if f["hi"] else (self.SR & 0xFF00) | b
                self.E = 0
            else:
                self.E = 1
                self.sticky["IN_UNDERRUN"] = 1
        elif m == "push":
            b = (self.SR >> 8) & 0xFF if f["hi"] else self.SR & 0xFF
            if len(self.fifo_out) < 4:
                self.fifo_out.append(b)
            else:
                self.sticky["OUT_OVF"] = 1
        elif m == "trig":
            if self.referee:  # Player: no trigger
                self.trig = (f["ch"], f["e"] & 1)
        elif m == "rel":
            rel = int(self.referee)  # Player: S is always 0 anyway
        elif m == "tsget":
            ch, e = f["ch"], f["e"]
            sn = self.snap  # the Player never has one: 0, F = 1, O = 0, epoch 0
            if sn is None:
                val, F, O = 0, 1, 0
            else:
                edge = sn["last"][ch] if e == E["e"]["last"] else (e & 1)
                val = sn["ts"][ch][edge]
                F = int(sn["stale"][ch][edge] or sn["missed"][ch] or not self.valid)
                O = sn["ord"][ch][edge]
            reg = "Y" if f["r"] else "X"
            setattr(self, reg, val)
            self.tag[reg] = [F, O, self.epoch]
        elif m == "judge":
            if self.referee:  # Player: nothing at all
                self._judge(f)
        self.pc = nxt
        return rel

    def _judge(self, f):
        """JUDGE cycle 1 (issue): latch m, the tags, bound b's words and the fields."""
        fx, ox, ex = self.tag["X"]
        fy, oy, ey = self.tag["Y"]
        b = f["b"]
        self.j_pend = {
            "m": s16(self.Y - self.X), "fx": fx, "fy": fy, "ord": int(ox or oy), "tagbad": int(ex != ey),
            "invalid": int(fx or fy or ox or oy or ex != ey), "b": b, "raw": f["raw"], "push": f["push"],
            "w_hi": self.img[self.words + 2 * b], "w_lo": self.img[self.words + 1 + 2 * b],
            "ni": self.sys.non_intrusive(),
        }

    def _judge2(self, jp):
        """JUDGE cycle 2: verdict, push (room against the level at the start of this
        cycle), VERDICT_OVF, stats, and the L bit's report and clear."""
        m, invalid, b = jp["m"], jp["invalid"], jp["b"]
        w_hi, w_lo = jp["w_hi"], jp["w_lo"]
        n_lo = (w_hi << 4) | (w_lo >> 12)
        inexact, is_max = (w_lo >> 11) & 1, (w_lo >> 10) & 1
        v = verdict_rule(m, n_lo, inexact, is_max, invalid)
        if b < 4:
            st = self.stats[b]
            k = {"PASS": 0, "VIOL": 1, "INDET": 2}[v]
            st[k] = min(st[k] + 1, M16)
            if not invalid:
                st[3] = m if st[3] is None else min(st[3], m)
                st[4] = m if st[4] is None else max(st[4], m)
        mode = jp["push"]
        push = mode == E["push"]["all"] or (mode == E["push"]["nonpass"] and v != "PASS")
        if push:
            need = 1 + jp["raw"]
            if len(self.fifo_v) + self._popped_v + need <= 8:
                vcode = {"INDET": 0, "PASS": 1, "VIOL": 2}[v]
                msat = max(-4, min(3, m)) & 7
                hdr = (vcode << 14 | jp["fx"] << 13 | jp["fy"] << 12 | jp["tagbad"] << 11 | self.lost_since << 10
                       | jp["ni"] << 9 | jp["raw"] << 8 | b << 4 | jp["ord"] << 3 | msat)
                self.fifo_v.append(hdr)
                if jp["raw"]:
                    self.fifo_v.append(m & M16)
            else:
                self.sticky["VERDICT_OVF"] = 1
        self.lost_since = 0


class Model:
    """The subsystem: shared time base, inputs, edge_ts and global config; eng[0] the
    Referee, eng[1] the Player."""

    def __init__(self):
        self.now = 0
        self.glob = [0] * GLOBAL_WORDS
        self.crc_exp_g = 0
        self.edge = EdgeTs()
        self.sync1 = [0] * 12
        self.sync2 = [0] * 12
        self.eng = [Engine(self, e) for e in range(len(ENGINES))]
        self.ref = self.eng[0]

    # -- config decode ----------------------------------------------------

    def pin_cfg(self, p):
        nib = (self.glob[2 + p // 4] >> (4 * (p % 4))) & 0xF
        return nib >> 2, nib & 3  # owner (0 none, 1 engine 0, 2 engine 1, 3 none), mode

    def mux(self, ch):
        return (self.glob[6] >> (4 * ch)) & 0xF

    def non_intrusive(self):
        return int(all(self.mux(ch) == 0 for ch in range(4)))

    def all_halted0(self):
        return all(e._state0 == "halted" for e in self.eng)

    # -- host operations (between cycles) ---------------------------------

    # Host writes are gated by the run state at the START of the cycle they
    # arrive in (as the RTL's `halted`), so none lands during a RUN check. The
    # global config (and its CRC) needs BOTH engines halted.
    def write_global(self, addr, word):
        if not self.all_halted0():
            return False
        self.glob[addr] = word & M16
        return True

    def write_engine(self, addr, word, e=0):
        """Image word addr of engine e, as the engine stores it: the program and the mask (16
        bits), the Referee's bounds (16 bits) and configuration words (12 bits); the Player keeps
        neither (they read 0), and an address past the image is dropped."""
        en = self.eng[e]
        if en._state0 != "halted":
            return False
        if addr >= len(en.img):
            return True
        if addr < en.words or addr == en.claims_at:
            en.img[addr] = word & M16
        elif en.referee:
            en.img[addr] = word & (M16 if addr < en.words + 2 * BOUNDS else 0x0FFF)
        return True

    def set_crc(self, sel, value):
        """sel 0 = global, 1 + e = engine e (as the host's 'C' command)."""
        if sel == 0:
            if not self.all_halted0():
                return False
            self.crc_exp_g = value & M16
            return True
        en = self.eng[sel - 1]
        if en._state0 != "halted":
            return False
        en.crc_exp = value & M16
        return True

    def run(self, e=0):
        en = self.eng[e]
        if en.state != "halted":
            return False
        en.state, en.check_idx = "check", 0  # called after the RUN cycle: the check starts next cycle
        return True

    def halt(self, e=0):
        en = self.eng[e]
        if en.state == "running":
            en._halt()
        elif en.state == "check":
            en.state = "halted"

    def in_push(self, b, e=0):
        en = self.eng[e]
        if len(en.fifo_in) >= 4:
            return False
        en.fifo_in.append(b & 0xFF)
        return True

    def out_pop(self, e=0):
        en = self.eng[e]
        return en.fifo_out.pop(0) if en.fifo_out else None

    # Referee only (engine 0): verdicts, stats, LOST
    def verdict_pop(self):
        r = self.ref
        if not r.fifo_v:
            return None
        r._popped_v = 1
        return r.fifo_v.pop(0)

    def stats_latch(self, slot):
        st = self.ref.stats[slot]
        mm = self.ref.minmax  # STATS_MINMAX = 0: min / max read 0
        self.ref.shadow = [st[0], st[1], st[2], (st[3] or 0) & M16 if mm else 0, (st[4] or 0) & M16 if mm else 0]

    def stats_read(self, idx):
        return getattr(self.ref, "shadow", [0] * 5)[idx]

    def stats_clear(self, slot):
        self.ref.stats[slot] = [0, 0, 0, None, None]

    def lost_clear(self):
        self.ref.lost = 0

    def status_clear(self, e=0):
        en = self.eng[e]
        for k in en.sticky:
            en.sticky[k] = 0
        en.crc_fail = 0

    def status(self, e=0):
        return self.eng[e].status()

    # -- observable outputs -----------------------------------------------

    def pins(self):
        """-> (uio_out, uio_oe, uo_out_bits): each pin follows its owner, once that
        owner has had a RUN start since reset."""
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
        return uio_out, uio_oe, uo

    def observe(self, e=0):
        uio_out, uio_oe, uo = self.pins()
        return dict(self.eng[e].observe(), uio_out=uio_out, uio_oe=uio_oe, uo=uo)

    # -- one clock cycle ----------------------------------------------------

    def step(self, ui_in, uio_in):
        for en in self.eng:
            en._state0 = en.state
        now = self.now
        ed = self.edge
        ref = self.ref
        pulses = ed.pulses()
        in_now = self.sync2 + [ed.s2[ch] for ch in range(4)]  # engine inputs 0..15 this cycle
        raw_sync = [(uio_in >> i) & 1 for i in range(8)] + [(ui_in >> i) & 1 for i in range(4)]
        raw_ch = []
        for ch in range(4):
            src = self.mux(ch)
            raw_ch.append((ui_in >> (4 + ch)) & 1 if src == 0 else (uio_in >> (src - 1)) & 1)

        # JUDGE cycle 2 for a JUDGE issued last cycle, on the state this cycle starts
        # from (lost_since, FIFO level before this cycle's pop); a trigger lost in this
        # same cycle sets lost_since again below (set wins over the clear)
        jp, ref.j_pend = ref.j_pend, None
        if jp is not None:
            ref._judge2(jp)
        # Registered state at the start of the cycle: an instruction issued in this
        # cycle (trig, halt) only takes effect from the next one.
        was_running, trig_before = ref.state == "running", ref.trig
        starts, rel = [], 0
        for en in self.eng:
            if en.state == "check":
                if en._check_step():
                    starts.append(en)
            elif en.state == "running":
                r = en._execute(now, in_now)
                if en is ref:
                    rel = r

        # Snapshot logic (the Referee only). A trigger reported in cycle r is captured
        # in cycle r+2 from the edge_ts registers, which then hold exactly the state
        # latched at the end of r+1. ORD marks edges latched in r-1, r, r+1 (= pulses
        # 3, 2, 1 cycles ago), except the trigger edge's own report in r: its order
        # relative to the trigger is known (it is the trigger).
        snap_next = None
        if ref.cap_stage == 2:
            ordb = [[int(ref.hist[0][i][e] or (ref.hist[1][i][e] and (i, e) != ref.trig_pend)
                         or ref.hist[2][i][e]) for e in (0, 1)] for i in range(4)]
            snap_next = {"ts": [list(t) for t in ed.ts], "stale": [list(x) for x in ed.stale],
                         "last": list(ed.last_fall), "missed": list(ed.missed), "ord": ordb}
        hit = was_running and trig_before is not None and pulses[trig_before[0]][trig_before[1]]
        lost_now = 0
        new_pending = 0
        if hit:
            if ref.S or ref.cap_stage:
                lost_now = 1
            else:
                new_pending = 1
                ref.trig_pend = trig_before
        if snap_next is not None:
            ref.snap = snap_next
            ref.epoch = (ref.epoch + 1) & 3
            ref.S, ref.valid = 1, 1
        elif rel:
            ref.S = 0
        ref.cap_stage = 1 if new_pending else (2 if ref.cap_stage == 1 else 0)
        if lost_now:
            ref.lost = min(ref.lost + 1, 255)
            ref.lost_since = 1

        # RUN starts. Only the Referee's clears edge_ts's `missed` (0b, diffs 3, 20).
        clear_missed = False
        for en in starts:
            en._start(now)
            clear_missed |= en.referee

        ref.hist = [pulses, ref.hist[0], ref.hist[1]]
        ed.commit(now, pulses, raw_ch, clear_missed)
        self.sync2, self.sync1 = list(self.sync1), raw_sync
        self.now = (now + 1) & M16
        for en in self.eng:
            en._popped_v = 0
