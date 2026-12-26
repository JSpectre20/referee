# SPDX-License-Identifier: Apache-2.0
"""SPIKE copy of tools/refmodel.py with the ISA v1 candidates (spike/README.md).
`diff tools/refmodel.py spike/model_v1.py` is the behavioural spec diff of the candidates:
  A  separate shift registers SRO (sho, pull, ldsr) and SRI (shi, push, cmp); `o` on cmp / push reads SRO
  (B, a second loop counter, was dropped on 18 Nov: one designed-for program, CAN RX, rewritten without it)
  C1 7-bit addresses (128 words), 4-bit branch condition (new flags Z, U, A)
  C2 CRC / parity register L with polynomial POLY (crcp, bsc, sho ..., crc)
  C3 bit stuffing: run counter, flag U, sho / shi ..., stuff
  D  guard band per bound: signed n_lo and a width (verdict_rule)
  E1 trigger on a set of channels, rise / fall / any
  E2 tsts: line level as of the trigger, which edge triggered, flag A (ambiguous)
  P  poison: a lost trigger (or `desync`) forces every JUDGE to INDETERMINATE until `resync`
  K  trigq: a second, level-qualified trigger term
  J  judge b, flag: C <- PASS, A <- CAN'T TELL (no push, no stats), written at the end of the
     cycle after issue: the second instruction after the JUDGE may branch on them
  W  twin ch, n, rise|fall|any + flag W (branch code 14): the head's trigger edge is CLOSE to an
     edge of another channel (before or after it): the later of the two came within the window of
     its own channel and direction, so their true order may be the other way round
  Q  snapshot queue (Model(depth=2) is the design, owner 18 Nov: measured identical to depth 4 on
     every per-rule measurement, at a third of the area; 1 and 4 for comparison): events wait in a
     queue instead of being lost. REL clears the last-read mark (P)
  F  short-level taint: a timestamp next to a level of SHORT cycles or less forces CAN'T TELL; since
     review 7 (S2) computed from the hardware's small state (per channel AGE, per register SHB, per
     snapshot / tag a copied SHB + OPEN bit), not from an edge history
  M  "seen since RUN" tag per timestamp: an old timestamp (stale) is an answer, not a blank: a stale
     edge is certainly earlier than a young one (J order tests; reported intervals from a stale edge
     seen since RUN: at least M_SPAN cycles; ISA-V1-DIFF 2.M). Review 7 (F2): a reporting JUDGE never
     uses an edge not seen since RUN; a flag JUDGE uses one only as "at least PRE_SPAN before"
  T  `tnow r` (TSGET e = 3): r <- NOW; a JUDGE from an edge to NOW is one-sided and answered only
     while that edge is still its channel's latest (ISA-V1-DIFF 2.T; Part B prototype, 27 Nov)
  S5 Model(bitstream=False): the Referee (no C2 / C3 unit: CRCP / BSC are NOPs, Z / U read 0)
  G  non-PASS pulse on a chosen output pin (global word 7)
  stats: count-only counters for all 16 bounds, min / max for bounds 0-3
Not in the model: NRZI.
Model(words=64..512, a multiple of 16): the engine's program size. The image (format 6) is that program,
then 16 bounds x 2 words, the claimed-pin mask and 6 configuration words (asm_v1.image_words: 551 words at 512,
so the host's engine-image address is 10 bits); the pc wraps at the size; the RUN check takes 8 + image words cycles.
Post-tag diff 4 (ISA-V1-DIFF 7, SRAM step 2): any multiple of 16 up to 512 words (image format 6, up to 551 words, a
10-bit image address); JMP / LOOP take a 9-bit absolute address, BR goes to {pc[8:7], pa}: a word of its own
128-word page; pc + 1 runs across pages and wraps to 0 after the last word.

Original docstring:

Cycle-accurate reference model of the Referee engine subsystem (one engine).

Written from docs/isa-timing.md (the timing contract), not from the RTL, so the
lockstep tests compare two independent descriptions. Encodings come from the
generated tools/isa_tables.py.

What it models, per clock cycle:
  - input synchronizers for engine inputs 0..11 (uio_in[0..7], ui_in[0..3])
  - the judge-channel mux and edge_ts (4 channels, 16-bit timestamps)
  - the engine's snapshot (trigger, one-cycle delay, ORD window r-1..r+1, epoch, LOST)
  - the engine: every instruction, deadlines DL/TO, flags, FIFOs, JUDGE + stats
    (JUDGE in two cycles: issue latches its inputs; the next cycle computes the
    verdict and does the push, VERDICT_OVF, stats and the L clear together)
  - images, the RUN check (CRC + pin claims), halt, open-drain release

Host operations are methods called between cycles; `step(ui_in, uio_in)` runs one
cycle and returns the observable state.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isa_tables_v1 as T  # noqa: E402
from asm_v1 import ENGINE_SIZES, GLOBAL_WORDS, PROGRAM_WORDS, cfg_offsets, crc16, decode_word, image_words  # noqa: E402

M16 = 0xFFFF
TS_W = 16
QUARTER = 1 << (TS_W - 2)
M_SPAN = QUARTER // 2  # v1 (M): a stale edge is at least this many cycles before a young one (136.5 us at 60 MHz)
PRE_SPAN = 64  # v1 (M, review 7 F2): what an order test may claim about an edge NOT seen since RUN (below every RUN check)
AGE_MAX = 63  # v1 (F, review 7 S2): the per-channel level-age counter saturates here (6 bits); SHORT <= 62
U_FX = 2 * 16  # u = 2 cycles, in 1/16 cycle
UO_PINS = [0, 1, 2, 3, 5, 6, 7]  # output pins 8..14 -> uo_out bits

E = T.ENUMS
OPC = {k: v["opcode"] for k, v in T.INSTR.items()}


def s16(v):
    v &= M16
    return v - 0x10000 if v & 0x8000 else v


def verdict_rule(m, n_lo, width, is_max, invalid):
    """-> 'PASS' | 'VIOL' | 'INDET'  (u = 2 cycles, sharp VIOLATION).

    v1 (D): n_lo is SIGNED (1/16 cycle) and `width` replaces the 1-bit `inexact`: the bound
    the spec means lies somewhere in [n_lo, n_lo + width] as seen from our pads (rounding,
    guard band). PASS is tested against the far end, VIOLATION against the near end."""
    if invalid:
        return "INDET"
    mk, n_hi = m * 16, n_lo + width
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


def m_rule(m, n_lo, width, is_max, invalid):
    """v1 (M): the verdict when one end is old (stale) and the other young: m = +M_SPAN means the
    counted interval is AT LEAST M_SPAN cycles (X old), -M_SPAN that it is AT MOST -M_SPAN (Y old).
    Only the side that bound proves is answered; everything else is CAN'T TELL."""
    if invalid:
        return "INDET"
    mk, n_hi = m * 16, n_lo + width
    if m > 0 and mk - U_FX >= n_hi:  # the interval exceeds the bound's far end
        return "VIOL" if is_max else "PASS"
    if m < 0 and mk + U_FX <= n_lo:  # the interval is below the bound's near end
        return "PASS" if is_max else "VIOL"
    return "INDET"


class EdgeTs:
    def __init__(self):
        self.s1 = [0] * 4
        self.s2 = [0] * 4
        self.s3 = [0] * 4
        self.warm = 0
        self.ts = [[0, 0] for _ in range(4)]  # [rise, fall]
        self.stale = [[1, 1] for _ in range(4)]
        self.seen = [[0, 0] for _ in range(4)]  # v1 (M): an edge of this kind was latched since RUN
        self.missed = [0] * 4
        self.last_fall = [0] * 4
        # v1 (F, review 7 S2): the hardware form of the short-level taint. AGE[ch]: cycles since the
        # channel's last reported edge (6 bits, saturating at AGE_MAX; 0 at reset). SHB[ch][e]: the
        # level next to register (ch, e)'s edge was SHORT[ch] cycles or less: set from AGE when the
        # edge is latched (the level BEFORE it) and OR'ed when the channel's next edge (the other kind)
        # is latched (the level AFTER it). The level so far of the channel's latest edge is AGE itself.
        self.age = [0] * 4
        self.shb = [[0, 0] for _ in range(4)]

    def pulses(self):
        armed = self.warm == 3
        return [[armed and self.s2[i] and not self.s3[i], armed and not self.s2[i] and self.s3[i]] for i in range(4)]

    def next_latched(self, now, pulses):
        """Latched state at the end of this cycle (what a capture sees)."""
        ts = [list(t) for t in self.ts]
        stale = [list(s) for s in self.stale]
        seen = [list(s) for s in self.seen]
        last = list(self.last_fall)
        missed = list(self.missed)
        armed = self.warm == 3
        for i in range(4):
            for e in (0, 1):
                if pulses[i][e]:
                    ts[i][e] = now
                    stale[i][e] = 0
                    seen[i][e] = 1
                elif (now - self.ts[i][e]) & M16 == QUARTER:
                    stale[i][e] = 1
            if pulses[i][0]:
                last[i] = 0
            if pulses[i][1]:
                last[i] = 1
            if armed and (self.s1[i] ^ self.s2[i]) and (self.s2[i] ^ self.s3[i]):
                missed[i] = 1
        return ts, stale, last, missed, seen

    def commit(self, now, pulses, raw, clear_missed, short=None):
        ts, stale, last, missed, seen = self.next_latched(now, pulses)
        for i in range(4):  # v1 (F): AGE and SHB (short = the engine's SHORT[ch] in this cycle)
            if pulses[i][0] or pulses[i][1]:
                e = 0 if pulses[i][0] else 1
                sh = int(short is not None and self.age[i] <= short[i])
                self.shb[i][e] = sh
                self.shb[i][1 - e] |= sh
                self.age[i] = 1
            else:
                self.age[i] = min(self.age[i] + 1, AGE_MAX)
        self.ts, self.stale, self.last_fall = ts, stale, last
        # As src/edge_ts.v: a miss detected in the clearing cycle itself wins over the clear (a real
        # missed edge is not hidden by the RUN that starts in the same cycle).
        armed = self.warm == 3
        new = [int(armed and (self.s1[i] ^ self.s2[i]) and (self.s2[i] ^ self.s3[i])) for i in range(4)]
        self.missed = new if clear_missed else missed
        # v1 (M): RUN clears "seen since RUN" (an edge latched in the RUN cycle itself counts as seen)
        self.seen = [[int(pulses[i][e]) for e in (0, 1)] for i in range(4)] if clear_missed else seen
        self.s3, self.s2, self.s1 = list(self.s2), list(self.s1), list(raw)
        if self.warm < 3:
            self.warm += 1


class Model:
    # v1 (P, owner 17 Nov): REL clears the last-read mark, so RESYNC can never vouch for a snapshot
    # the program has not read since its last REL (the 2-bit epoch wraps after four pops at depth 4).
    # Class attribute only so the negative-control test can switch it off.
    REL_CLEARS_READ = True
    # v1 (W, the fifth review's finding 1): the two one-cycle relations ISA-V1-DIFF 2.W states.
    # Class attributes only so the negative controls can break them: W_LATE = the after-side W mark of
    # an edge reported in cycle k becomes visible one cycle later; WAITP_EARLY = WAITP on inputs 12-15
    # sees the judge channel one synchronizer stage earlier than edge_ts reports it.
    W_LATE = False
    WAITP_EARLY = False
    # v1 (F, owner 17 Nov; per channel since 18 Nov): a timestamp next to a level that, as sampled,
    # lasted SHORT[ch] cycles or less is tainted: JUDGE treats it as flagged (CAN'T TELL). TAINT: for the
    # negative control.
    TAINT = True
    # (review 9 F3 / F5: SHORT[ch] and TWIN[ch][e] are IMAGE CONFIGURATION, read from the engine image's
    # configuration words: in force from the image write, before the RUN check; no RUN reset, no TSHORT /
    # TWIN instruction. See _load_cfg.)
    # v1 (M, review 7 F2): a REPORTED JUDGE flags every timestamp not SEEN since RUN (the judge-channel
    # mux may have changed between RUNs: the register may hold another source's edge). Class attribute
    # only for the negative control (m_mux).
    SEEN_RULE = True
    # v1 (T, Part B): `tnow r` (TSGET with e = 3): r <- NOW. Class attribute for the negative control:
    # NOW_LIVE = False drops the check that X's edge is still its channel's latest at JUDGE issue.
    NOW_LIVE = True
    # Negative-control switches for review 9: NOW_LIVE_STALE = False uses X's stale bit as of the capture
    # on the NOW path (F1); TAG_RESET_F = 0 resets X / Y tags usable (F2); EPOCH_INVALIDATE = False keeps
    # a tag whose 2-bit epoch a new capture reuses (F7).
    NOW_LIVE_STALE = True
    CLOSE_HELD = True  # negative control (review 9 t4): False = the 27 Nov bug, the held head after REL not closed
    TAG_RESET_F = 1
    EPOCH_INVALIDATE = True
    # Review 10 N1 negative control: NOW_TAG_VALID = False ignores Y's NOW tag F / invalidation on the NOW
    # path (a tnow held across 4 captures would then be answered as if it came after X's capture).
    NOW_TAG_VALID = True

    def __init__(self, words=PROGRAM_WORDS, depth=2, bitstream=True):
        assert words in ENGINE_SIZES and depth in (1, 2, 4)
        # v1 (S5, review 7): the Referee engine has no bitstream unit (C2 / C3): bitstream=False makes
        # CRCP and BSC execute as NOP (the convention for every opcode an engine does not implement:
        # src/engine.v's `default: ;`), `sho p, crc|stuff` sends SRO's bit as plain data, `shi q, stuff`
        # samples as plain data, and flags Z and U read 0. The Player (bitstream=True) has it.
        self.bitstream = bitstream
        self.depth = depth  # v1 (Q): snapshot queue depth; 2 is the design (owner, 18 Nov); 1 = v0.3, 4 for comparison
        self.words = words  # v1: this engine's program size (Referee 112 or 128, default 128; Player 96); pc wraps here
        self.check_cycles = GLOBAL_WORDS + image_words(words)  # the RUN check: 8 + 167 cycles at 128 (105 in v0.3)
        self.now = 0
        self.abs_now = 0  # the model's own unwrapped cycle count (for F's level history only)
        self.levels = [[] for _ in range(4)]  # v1 (F): per judge channel, recent edges (abs cycle, kind)
        self.glob = [0] * GLOBAL_WORDS
        self.img = [0] * image_words(words)
        self.twin = [[0, 0] for _ in range(4)]  # v1 (W): per channel, [rise, fall] window in cycles (image config)
        self.short = [0] * 4  # v1 (F): per channel short-level taint threshold, cycles (image config)
        self._load_cfg()
        self.crc_exp = [0, 0]  # global, engine
        self.crc_got = [0, 0]
        self.edge = EdgeTs()
        self.sync1 = [0] * 12
        self.sync2 = [0] * 12
        self.state = "halted"  # halted | check | running
        self._state0 = "halted"  # the state at the start of the last step (gates host writes)
        self.check_idx = 0
        self.crc_fail = 0
        self.fifo_in, self.fifo_out, self.fifo_v = [], [], []
        # v1 (stats, owner 17 Nov): count-only counters for all 16 bounds (pass, viol, indet, poisoned);
        # min / max of m only for bounds 0-3
        self.stats = [[0, 0, 0, None, None, 0] for _ in range(16)]  # pass viol indet min max poisoned
        self.g_left = 0  # v1 (G): cycles left of the non-PASS pulse
        self.lost = 0
        self.sticky = {"OUT_OVF": 0, "VERDICT_OVF": 0, "IN_UNDERRUN": 0, "PIN_FAULT": 0}
        self.out_val = [1] * 15
        self.ran = 0  # a RUN has started since reset and since the last global write (post-tag diff 5): else no pin is driven
        self.j_pend = None  # a JUDGE issued last cycle: its cycle 2 runs at the start of this step
        self._popped_v = 0  # a host verdict pop happened before this step (frees room only next cycle)
        self._reset_core()

    def _reset_core(self):
        self.pc = 0
        self.X = self.Y = 0
        self.SRO = self.SRI = 0  # v1 (A): separate output / input shift registers
        self.RC = [0]  # one loop counter (v1's B, a second one, dropped 18 Nov)
        # v1 (C2/C3): bitstream unit
        self.L = self.POLY = 0  # CRC / parity register and polynomial (left-aligned, top term implied)
        self.tap = 0  # 0 off, 1 the bits SHO sends, 2 the bits SHI samples
        self.st = 0  # stuffing rule: 0 none, 1 can, 2 usb
        self.inv = 0
        self.runlen = 0  # consecutive equal stream bits (usb: consecutive ones)
        self.lastbit = 1
        self.A = 0  # v1 (E2): the last TSTS answer was ambiguous
        self.poison = 1  # v1 (P): a trigger was lost (or desync ran) since the last resync. RUN starts
        #                  poisoned: no verdict counts until the program has vouched for its state
        self.read_epoch = None  # v1 (P): epoch of the snapshot the program last read (tsget / tsts)
        self.DL = self.TO = 0
        self.T = self.C = self.E = 0
        self.wd_stall = 0
        # F, O, epoch, v1 (F): (ch, edge, ts), v1 (M) tags, v1 (F, S2): [short bit, level after it still open]
        # review 9 F2: after RUN (and reset) a register has no timestamp: F = 1, so a JUDGE that uses a register
        # never loaded since RUN is CAN'T TELL with FX / FY (TAG_RESET_F = 0: the negative control)
        f0 = self.TAG_RESET_F
        self.tag = {"X": [f0, 0, 0, None, None, [0, 0]], "Y": [f0, 0, 0, None, None, [0, 0]]}
        self.S = 0
        self.valid = 0
        self.epoch = 0
        self.cap1 = self.cap2 = None  # v1 (Q): capture pipeline: {"trig": edges at r, "armed": edges armed}
        self.snapq = []  # v1 (Q): queued snapshots, oldest first; self.snap is the head (kept after rel)
        self.epoch_ctr = 0  # epoch of the last capture (self.epoch is the head's)
        self.gap_pending = 0  # v1 (P): a trigger was lost since the last capture that got a slot
        self.trig = None  # v1 (E1): (channel mask, edge kind 0 rise / 1 fall / 3 any)
        self.trigq = None  # v1 (K): second trigger term (mask, kind, qualifying channel, level)
        self.open_pends = []  # v1 (flag W): accepted triggers whose after-window may still be open
        self.lost_since = 0
        self.snap = None
        self.hist = [[[0, 0] for _ in range(4)] for _ in range(3)]  # pulses at c-1, c-2, c-3

    # -- config decode ----------------------------------------------------

    def pin_cfg(self, p):
        nib = (self.glob[2 + p // 4] >> (4 * (p % 4))) & 0xF
        return nib >> 2, nib & 3  # owner, mode

    def mux(self, ch):
        return (self.glob[6] >> (4 * ch)) & 0xF

    def non_intrusive(self):
        return int(all(self.mux(ch) == 0 for ch in range(4)))

    def owned(self, p):
        owner, mode = self.pin_cfg(p)
        return owner == 1 and mode != 0 and (p < 8 or mode == 1)

    def g_pin(self):
        """v1 (G): global word 7 = {enable[15], viol_only[14], length - 1 [7:4], pin[3:0]}; the pin's
        config must be owner 3 (the pulse), push-pull."""
        g = self.glob[7]
        return (g & 0xF) if g >> 15 else None

    def claims_ok(self):
        mask = self.img[cfg_offsets(self.words)[0]]
        gp = self.g_pin()
        if gp is not None and (gp > 14 or self.pin_cfg(gp) != (3, 1)):
            return False  # v1 (G): the pulse pin must be configured for it (owner 3, push-pull)
        return all(self.owned(p) for p in range(15) if mask >> p & 1) and not mask >> 15

    # -- host operations (between cycles) ---------------------------------

    # Host writes are gated by the run state at the START of the cycle they
    # arrive in (as the RTL's `halted`), so none lands during a RUN check.
    def write_global(self, addr, word):
        if self._state0 != "halted":
            return False
        self.glob[addr] = word & M16
        self.ran = 0  # post-tag diff 5 (19 Dec): released until the next passed RUN check
        return True

    def write_engine(self, addr, word):
        if self._state0 != "halted":
            return False
        self.img[addr] = word & M16
        if addr >= cfg_offsets(self.words)[1]:
            self._load_cfg()
        return True

    def _load_cfg(self):
        """v1 (review 9 F3 / F5): TWIN and SHORT come from the image's configuration words (held in flops
        with the image, read combinationally), so they are in force from the image write on: during the
        RUN check and from the first cycle of execution, for every edge latched and every trigger accepted."""
        _, tw, sh = cfg_offsets(self.words)
        for ch in range(4):
            w = self.img[tw + ch]
            self.twin[ch] = [w & 63, (w >> 6) & 63]
            self.short[ch] = (self.img[sh + ch // 2] >> (6 * (ch % 2))) & 63

    def set_crc(self, sel, value):
        if self._state0 != "halted":
            return False
        self.crc_exp[sel] = value & M16
        return True

    def run(self):
        if self.state != "halted":
            return False
        self.state, self.check_idx = "check", 0  # called after the RUN cycle: the check starts next cycle
        return True

    def halt(self):
        if self.state == "running":
            self._halt()
        elif self.state == "check":
            self.state = "halted"

    def _halt(self):
        self.state = "halted"
        for p in range(8):  # release open-drain pins
            if self.pin_cfg(p)[1] == 2:
                self.out_val[p] = 1

    def in_push(self, b):
        if len(self.fifo_in) >= 4:
            return False
        self.fifo_in.append(b & 0xFF)
        return True

    def out_pop(self):
        return self.fifo_out.pop(0) if self.fifo_out else None

    def verdict_pop(self):
        if not self.fifo_v:
            return None
        self._popped_v = 1
        return self.fifo_v.pop(0)

    def stats_latch(self, slot):
        st = self.stats[slot]
        self.shadow = [st[0], st[1], st[2], (st[3] or 0) & M16, (st[4] or 0) & M16, st[5]]

    def stats_read(self, idx):
        return getattr(self, "shadow", [0] * 5)[idx]

    def stats_clear(self, slot):
        self.stats[slot] = [0, 0, 0, None, None, 0]

    def lost_clear(self):
        self.lost = 0

    def status_clear(self):
        for k in self.sticky:
            self.sticky[k] = 0
        self.crc_fail = 0

    def status(self):
        st = self.sticky
        return (int(self.state == "check") << 7 | int(self.state == "running") << 6 | self.S << 5
                | self.crc_fail << 4 | st["PIN_FAULT"] << 3 | st["IN_UNDERRUN"] << 2
                | st["VERDICT_OVF"] << 1 | st["OUT_OVF"])

    # -- observable outputs -----------------------------------------------

    def pins(self):
        """-> (uio_out, uio_oe, uo_out_bits) driven by the engine."""
        uio_out = uio_oe = uo = 0
        if not self.ran:  # nothing is driven before a RUN (since reset, and since the last global write)
            return 0, 0, 0
        for p in range(8):
            owner, mode = self.pin_cfg(p)
            if owner == 1 and mode == 1:
                uio_oe |= 1 << p
                uio_out |= self.out_val[p] << p
            elif owner == 1 and mode == 2 and not self.out_val[p]:
                uio_oe |= 1 << p
        for k, bit in enumerate(UO_PINS):
            p = 8 + k
            owner, mode = self.pin_cfg(p)
            if owner == 1 and mode == 1:
                uo |= self.out_val[p] << bit
        gp = self.g_pin()  # v1 (G): the non-PASS pulse (high while it lasts)
        if gp is not None and self.pin_cfg(gp) == (3, 1):
            if gp < 8:
                uio_oe |= 1 << gp
                uio_out |= int(self.g_left > 0) << gp
            else:
                uo |= int(self.g_left > 0) << UO_PINS[gp - 8]
        return uio_out, uio_oe, uo

    def observe(self):
        uio_out, uio_oe, uo = self.pins()
        return {
            "state": self.state, "pc": self.pc, "X": self.X, "Y": self.Y, "SRO": self.SRO, "SRI": self.SRI,
            "RC0": self.RC[0], "L": self.L, "runlen": self.runlen, "A": self.A, "poison": self.poison, "DL": self.DL, "TO": self.TO, "T": self.T, "C": self.C, "E": self.E,
            "S": self.S, "epoch": self.epoch, "lost": self.lost,
            "uio_out": uio_out, "uio_oe": uio_oe, "uo": uo,
            "n_in": len(self.fifo_in), "n_out": len(self.fifo_out), "n_v": len(self.fifo_v),
        }

    # -- one clock cycle ----------------------------------------------------

    def step(self, ui_in, uio_in):
        self._state0 = self.state
        now = self.now
        ed = self.edge
        pulses = ed.pulses()
        # engine inputs 0..15 this cycle. v1 (2.W, relation 1): inputs 12-15 are the judge channels'
        # s2, the stage edge_ts compares with s3: WAITP sees a channel's new level in the very cycle
        # edge_ts reports its edge
        in_now = self.sync2 + [(ed.s1[ch] if self.WAITP_EARLY else ed.s2[ch]) for ch in range(4)]
        raw_sync = [(uio_in >> i) & 1 for i in range(8)] + [(ui_in >> i) & 1 for i in range(4)]
        raw_ch = []
        for ch in range(4):
            src = self.mux(ch)
            raw_ch.append((ui_in >> (4 + ch)) & 1 if src == 0 else (uio_in >> (src - 1)) & 1)

        clear_missed = False
        start_core = False
        rel = 0
        # JUDGE cycle 2 for a JUDGE issued last cycle, on the state this cycle starts
        # from (lost_since, FIFO level before this cycle's pop); a trigger lost in this
        # same cycle sets lost_since again below (set wins over the clear)
        if self.g_left:  # v1 (G): the pulse counts down; a JUDGE below may restart it
            self.g_left -= 1
        jp, self.j_pend = self.j_pend, None
        jflags = None
        if jp is not None:
            jflags = self._judge2(jp)
        # Registered state at the start of the cycle: an instruction issued in this
        # cycle (trig, halt) only takes effect from the next one.
        was_running, trig_before, trigq_before = self.state == "running", self.trig, self.trigq
        if self.state == "check":
            if self.check_idx >= 0:
                if self.check_idx == self.check_cycles - 1:
                    ok = (crc16(self.glob) == self.crc_exp[0] and crc16(self.img) == self.crc_exp[1]
                          and self.claims_ok())
                    self.crc_got = [crc16(self.glob), crc16(self.img)]
                    if ok:
                        start_core = True
                    else:
                        self.crc_fail = 1
                        self.state = "halted"
            self.check_idx += 1
        elif self.state == "running":
            rel = self._execute(now, in_now)
        if jflags is not None:  # v1 (J): `judge b, flag` writes C and A at the END of its second cycle
            self.C, self.A = jflags  # (after this cycle's instruction: the JUDGE's write wins)

        # Snapshot logic. A trigger reported in cycle r is captured in cycle r+2 from
        # the edge_ts registers, which then hold exactly the state latched at the end
        # of r+1. ORD marks edges latched in r-1, r, r+1 (= pulses 3, 2, 1 cycles ago),
        # except the trigger edge's own report in r: its order relative to the trigger
        # is known (it is the trigger).
        # v1 (Q): the capture is a two-stage pipeline (cap1: the trigger was last cycle; cap2:
        # capture this cycle), and snapshots go into a queue of `self.depth` entries that `rel`
        # pops (depth 1 = the single snapshot register of v0.3).
        captured = None
        if self.cap2 is not None:
            tp = self.cap2["trig"]
            ordb = [[int(self.hist[0][i][e] or (self.hist[1][i][e] and (i, e) not in tp)
                         or self.hist[2][i][e]) for e in (0, 1)] for i in range(4)]
            # v1 (E2): "level" is each channel's level after every edge latched up to the end of
            # r+1 (= s3 in this cycle, r+2); "trig" is the set of trigger edges reported in r.
            captured = {"ts": [list(t) for t in ed.ts], "stale": [list(x) for x in ed.stale],
                        "seen": [list(x) for x in ed.seen], "r": self.cap2["r"],  # v1 (M)
                        "last": list(ed.last_fall), "missed": list(ed.missed), "ord": ordb,
                        "level": list(ed.s3), "trig": set(tp), "armed": self.cap2["armed"], "pend": self.cap2,
                        # v1 (F, S2): the short bits as of the capture, and per channel whether the
                        # level after its latest edge is still open (it closes at the channel's next edge)
                        "shb": [list(x) for x in ed.shb], "open": [1] * 4}
        # v1 (E1): the trigger is any selected edge of any channel in the mask
        hits, armed = set(), set()
        if was_running:
            terms = []
            if trig_before is not None:
                terms.append((trig_before[0], trig_before[1], True))
            if trigq_before is not None:  # v1 (K): only while the qualifying channel is at its level
                mask, kind, qch, qlv = trigq_before
                terms.append((mask, kind, ed.s2[qch] == qlv))
            for mask, kind, qualified in terms:
                for ch in range(4):
                    for e in (0, 1):
                        if (mask >> ch) & 1 and (kind == 3 or kind == e):
                            armed.add((ch, e))
                            if qualified and pulses[ch][e]:
                                hits.add((ch, e))
        # A trigger hit one cycle after an accepted trigger (cap1 busy) starts no capture of its
        # own: its edge is latched by the end of r+1, so it IS in that snapshot, flagged ORD, and
        # the program sees it through flag A. It is not lost. (v0.3 counted it as lost.)
        # v1 (flag W). Two edges on different channels are CLOSE when the later one is reported
        # 2..TWIN[its channel][its direction] cycles after the earlier one (0-1 cycles: ORD, flag A).
        # AFTER side: every edge reported now (any edge, not only trigger hits) marks every accepted
        # trigger of another channel whose window is still open (pending or queued snapshots alike).
        # v1 (2.W, relation 2): the mark is set in the edge's report cycle k, so a BR in cycle k + 1
        # reads it (the head's W is combinational from its pending entry)
        prevp = self.hist[0] if self.W_LATE else pulses
        for p in self.open_pends:
            age = (now - p["r"] - (1 if self.W_LATE else 0)) & M16
            for ch in range(4):
                for e in (0, 1):
                    if prevp[ch][e] and ch not in p["chs"] and 2 <= age <= self.twin[ch][e]:
                        p["close"] = 1
        self.open_pends = [p for p in self.open_pends if ((now - p["r"]) & M16) < 64]  # windows are < 64
        new_pending = ({"trig": hits, "armed": armed, "r": now, "close": 0, "chs": {ch for ch, _ in hits}}
                       if hits and self.cap1 is None else None)
        if new_pending is not None:
            # BEFORE side: the latest edge of each other channel (latched by the end of the previous
            # cycle, so at least 1 cycle old) within the trigger's own window. Hardware: 8 age compares.
            w = max(self.twin[ch][e] for ch, e in hits)
            for ch in range(4):
                for e in (0, 1):
                    if ch not in new_pending["chs"] and not ed.stale[ch][e] and 2 <= ((now - ed.ts[ch][e]) & M16) <= w:
                        new_pending["close"] = 1
            self.open_pends.append(new_pending)
        if rel and self.snapq:
            self.snapq.pop(0)
        lost_now = 0
        if captured is not None:
            if len(self.snapq) < self.depth:
                self.epoch_ctr = (self.epoch_ctr + 1) & 3
                captured["epoch"] = self.epoch_ctr
                # review 9 F7: the 2-bit epoch is reused by this capture: X / Y tags of an earlier snapshot
                # with the same epoch would pass EX == EY although they are captures apart: invalidate them
                # (F = 1). (The held head after REL is replaced by this snapshot in this very cycle.)
                if self.EPOCH_INVALIDATE:
                    for reg in ("X", "Y"):
                        t = self.tag[reg]
                        if t[2] == self.epoch_ctr:
                            t[0] = 1
                            if t[4] is not None:
                                t[4] = dict(t[4], bad=1, young=0)
                # v1 (P): "gap" = an armed edge was lost (it is in no snapshot) between the
                # previous snapshot and this one
                captured["gap"], self.gap_pending = self.gap_pending, 0
                self.snapq.append(captured)
                self.valid = 1
            else:  # no room: this event is in no snapshot
                lost_now = 1
        self.cap2, self.cap1 = self.cap1, new_pending
        if lost_now:
            self.lost = min(self.lost + 1, 255)
            self.lost_since = 1
            self.gap_pending = 1
        # The head of the queue is the snapshot the program sees. When a snapshot with a gap
        # before it becomes the head, the referee is poisoned: from here on the program's state
        # may be missing an event. (Verdicts about earlier snapshots were about events before the
        # loss, and stay valid.) After this cycle's instruction, so it wins over a resync.
        head = self.snapq[0] if self.snapq else None
        if head is not None and head is not self.snap:
            self.snap, self.epoch = head, head["epoch"]
            if head["gap"]:
                self.poison = 1
        self.S = int(head is not None)

        if start_core:
            self.ran = 1
            self.state = "running"
            for p in range(8):  # post-tag diff 6 (19 Dec): a passed RUN check releases open-drain pins, as HALT does
                if self.pin_cfg(p)[1] == 2:
                    self.out_val[p] = 1
            self._reset_core()
            self.DL = self.TO = (now + 1) & M16
            for k in self.sticky:
                self.sticky[k] = 0
            self.crc_fail = 0
            clear_missed = True

        # v1 (F, S2): an edge reported in this cycle closes the level after its channel's previous edge.
        # Every queued snapshot (the one captured in this cycle included: it holds the state as of the
        # end of the previous cycle) whose level for that channel is still open records whether that
        # level was short, and so do X / Y if their tag's edge was that latest edge
        for ch in range(4):
            if pulses[ch][0] or pulses[ch][1]:
                sh = int(ed.age[ch] <= self.short[ch])
                # the queued snapshots and the last head, which TSGET can still read after REL (its
                # slot keeps the data until a new snapshot replaces it)
                held = [self.snap] if (self.CLOSE_HELD and self.snap is not None
                                       and not any(x is self.snap for x in self.snapq)) else []
                for sq in self.snapq + held:
                    if sq["open"][ch]:
                        sq["shb"][ch][sq["last"][ch]] |= sh
                        sq["open"][ch] = 0
                for reg in ("X", "Y"):
                    t = self.tag[reg]
                    if t[3] is not None and t[3][0] == ch and t[5][1]:
                        t[5] = [t[5][0] | sh, 0]
        self.hist = [pulses, self.hist[0], self.hist[1]]
        for ch in range(4):  # v1 (F): the level history the taint is computed from
            for e in (0, 1):
                if pulses[ch][e]:
                    self.levels[ch] = (self.levels[ch] + [(self.abs_now, e)])[-16:]
        ed.commit(now, pulses, raw_ch, clear_missed, self.short)
        self.sync2, self.sync1 = list(self.sync1), raw_sync
        self.now = (now + 1) & M16
        self.abs_now += 1
        self._popped_v = 0

    # -- the engine ----------------------------------------------------------

    def _execute(self, now, inp):
        """Issue at most one instruction; returns 1 if it was REL."""
        if self.wd_stall and s16(now - self.DL) < 0:
            return 0
        self.wd_stall = 0
        m, f = decode_word(self.img[self.pc])
        nxt = (self.pc + 1) % self.words
        rel = 0
        if not self.bitstream:  # v1 (S5): no bitstream unit on this engine (the Referee)
            if m in ("crcp", "bsc"):
                m = "nop"
            elif m in ("sho", "shi") and f.get("sm") in (E["sm"]["crc"], E["sm"]["stuff"]):
                f = dict(f, sm=0)
        if m is None or m == "nop":
            pass
        elif m == "halt":
            self._halt()
            return 0
        elif m in ("set", "sho"):
            if m == "set":
                bit = f["v"]
            elif f["sm"] == E["sm"]["crc"]:  # v1 (C2): send the CRC register's top bit
                bit = ((self.L >> 15) & 1) ^ self.inv
                self.L = (self.L << 1) & M16
                self._run(bit)
            elif f["sm"] == E["sm"]["stuff"]:  # v1 (C3): send a stuff bit; SRO and L untouched
                bit = 0 if self.st == E["st"]["usb"] else 1 - self.lastbit
                self._run_restart(bit)
            else:
                bit = (self.SRO >> 15) & 1 if f["msb"] else self.SRO & 1
                self.SRO = ((self.SRO << 1) | 1) & M16 if f["msb"] else (self.SRO >> 1) | 0x8000
                if self.tap == E["tap"]["sho"]:
                    self._feed(bit)
                    self._run(bit)
            if f["p"] < 15 and self.owned(f["p"]):
                self.out_val[f["p"]] = bit
            else:
                self.sticky["PIN_FAULT"] = 1
        elif m == "shi":
            b = inp[f["q"]]
            if f["sm"] == E["sm"]["stuff"]:  # v1 (C3): sample a stuff bit; C = 1 if it breaks the rule
                self.C = int(b == 1) if self.st == E["st"]["usb"] else int(b == self.lastbit)
                self._run_restart(b)
            else:
                self.C = b
                self.SRI = ((self.SRI << 1) | b) & M16 if f["msb"] else (b << 15) | (self.SRI >> 1)
                if self.tap == E["tap"]["shi"]:
                    self._feed(b)
                    self._run(b)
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
            flag = [self.T, self.C, self.E, self.S, int(self.bitstream and self.L == 0), int(self.bitstream and self._stuff_due()),
                    self.A, self._close()][f["c"] >> 1]
            if flag ^ (f["c"] & 1):  # post-tag diff 4: a word of the BR's own 128-word page
                nxt = (self.pc & ~0x7F) | f["pa"]
        elif m == "loop":
            if self.RC[0]:
                self.RC[0] -= 1
                nxt = f["a"]
        elif m == "ldrc":
            self.RC[0] = f["imm"]
        elif m == "ldsr":
            self.SRO = (self.SRO & 0x00FF) | (f["imm"] << 8) if f["hi"] else (self.SRO & 0xFF00) | f["imm"]
        elif m == "crcp":  # v1 (C2)
            self.POLY = (self.POLY & 0x00FF) | (f["imm"] << 8) if f["hi"] else (self.POLY & 0xFF00) | f["imm"]
        elif m == "bsc":  # v1 (C2/C3)
            self.tap, self.st, self.inv = f["tap"], f["st"], f["inv"]
            if f["init"] != E["init"]["keep"]:
                # ones: only the CRC's own bits (bit 15 down to POLY's lowest set bit); a 1 below
                # them would shift up into a CRC narrower than 16 bits
                ones = M16 & ~((self.POLY & -self.POLY) - 1) if self.POLY else M16
                self.L = ones if f["init"] == E["init"]["ones"] else 0
                self.runlen, self.lastbit = 0, 1
        elif m == "resync":  # v1 (P): only while holding the snapshot it vouches for (the head of
            # the queue, and the one the program last read). A loss AFTER this snapshot does not
            # block it: that loss poisons again when the first snapshot after it becomes the head.
            if self.S and self.read_epoch == self.epoch:
                self.poison = 0
        elif m == "desync":
            self.poison = 1
        elif m == "tsts":  # v1 (E2)
            sn = self.snap
            self.read_epoch = self.epoch if (sn is not None and self.valid) else None
            if sn is None or not self.valid:
                self.C, self.A = 0, 1
            elif f["w"] == E["w"]["level"]:
                ch = f["ch"]
                self.C = sn["level"][ch]
                # ambiguous: an edge of ch too close to the trigger to order (ORD), or ch itself
                # is one of several trigger edges of the same cycle (they are exempt from ORD)
                own_trig = len(sn["trig"]) > 1 and any(t[0] == ch for t in sn["trig"])
                self.A = int(sn["ord"][ch][0] or sn["ord"][ch][1] or sn["missed"][ch] or own_trig)
            else:
                edge = (f["ch"], 0 if f["w"] == E["w"]["trise"] else 1)
                self.C = int(edge in sn["trig"])
                # ambiguous: several trigger edges in the trigger cycle, or another edge the
                # trigger was armed for sits in the ORD window (it may truly have come first)
                near = any(sn["ord"][c][e] for c, e in sn["armed"])
                self.A = int(len(sn["trig"]) > 1 or near)
        elif m == "cmp":
            src = self.SRO if f["o"] else self.SRI  # v1 (A fix): o = compare a byte of SRO (a host byte)
            byte = (src >> 8) & 0xFF if f["hi"] else src & 0xFF
            self.C = int(byte == f["imm"])
        elif m == "pull":
            if self.fifo_in:
                b = self.fifo_in.pop(0)
                self.SRO = (self.SRO & 0x00FF) | (b << 8) if f["hi"] else (self.SRO & 0xFF00) | b
                self.E = 0
            else:
                self.E = 1
                self.sticky["IN_UNDERRUN"] = 1
        elif m == "push":
            src = self.SRO if f["o"] else self.SRI  # v1 (A fix): o = push a byte of SRO (e.g. a constant from ldsr)
            b = (src >> 8) & 0xFF if f["hi"] else src & 0xFF
            if len(self.fifo_out) < 4:
                self.fifo_out.append(b)
            else:
                self.sticky["OUT_OVF"] = 1
        elif m == "trig":
            self.trig = (f["tm"], f["e"])  # v1 (E1): channel mask, rise / fall / any
            self.trigq = None  # v1 (K): TRIG clears the second term
        elif m == "trigq":
            self.trigq = (f["tm"], f["e"], f["ch"], f["lv"])
        elif m == "rel":
            rel = 1
            if self.REL_CLEARS_READ:  # v1 (P): the program has not read whatever becomes the head next
                self.read_epoch = None
        elif m == "tsget":
            ch, e = f["ch"], f["e"]
            sn = self.snap
            mt = None
            reg = "Y" if f["r"] else "X"
            if e == E["e"]["any"]:  # v1 (T): `tnow r`: r <- NOW (no synchronizer: always fresh, never ORD, SEEN)
                setattr(self, reg, now)  # (not a read of the snapshot: RESYNC's read mark is unchanged)
                self.tag[reg] = [0, 0, self.epoch, None, {"now": 1, "stale": 0, "bad": 0, "seen": 1, "young": 1}, [0, 0]]
                self.pc = nxt
                return rel
            if sn is None:
                val, F, O = 0, 1, 0
            else:
                edge = sn["last"][ch] if e == E["e"]["last"] else (e & 1)
                val = sn["ts"][ch][edge]
                st, bad = sn["stale"][ch][edge], int(sn["missed"][ch] or not self.valid)
                F = int(st or bad)
                O = sn["ord"][ch][edge]
                # v1 (M): the M tags. seen: latched since RUN; young: fresh, and younger than M_SPAN at
                # the capture (age = r + 1 - value: the capture holds the state as of the end of r + 1)
                mt = {"stale": st, "bad": bad, "seen": sn["seen"][ch][edge],
                      "young": int(not st and ((sn["r"] + 1 - val) & M16) < self.M_YOUNG)}
            self.read_epoch = self.epoch if sn is not None else None  # v1 (P)
            setattr(self, reg, val)
            # v1 (F, S2): the short bit of this register as the snapshot holds it, and whether the level
            # after this edge is still open (it is the channel's latest edge and none has come since)
            sb = [sn["shb"][ch][edge], int(sn["open"][ch] and sn["last"][ch] == edge)] if sn is not None else [1, 0]
            self.tag[reg] = [F, O, self.epoch, (ch, edge, val) if sn is not None else None, mt, sb]
        elif m == "judge":
            self._judge(f)
        self.pc = nxt
        return rel

    def _tainted(self, tag):
        """v1 (F; the hardware form since review 7 S2), evaluated at JUDGE issue. The tag carries the
        register's short bit as the snapshot captured it, OR'ed with the length of the level after the
        edge once the channel's next edge closes it (tag[5][0]), and whether that level is still open
        (tag[5][1]: the edge is still its channel's latest). Tainted = the short bit, or the level
        is still open and has lasted SHORT[ch] cycles or less so far (AGE[ch] <= SHORT[ch]).
        Equivalent to the per-channel edge history the model used until 27 Nov (the level before the
        edge and the level after it, ended by the next edge or "so far"), with no history."""
        if not self.TAINT or len(tag) < 4 or tag[3] is None:
            return 0
        ch = tag[3][0]
        sb, open_ = tag[5]
        return int(sb or (open_ and self.edge.age[ch] <= self.short[ch]))

    def _latest(self, tag):
        """v1 (T): the tag's edge is still its channel's latest edge (none of that channel came after
        it, up to the end of the previous cycle): the level after it is still going on."""
        return tag[3] is not None and bool(tag[5][1])

    def _close(self):
        """v1 (flag W): the head snapshot's trigger edge is close to an edge of another channel, before
        or after it (see step()); final once BUS_W cycles have passed since the trigger."""
        return int(self.snap is not None and self.snap["pend"]["close"])

    # -- v1 (C2/C3): bitstream unit ------------------------------------------

    def _feed(self, bit):
        """One data bit of the tapped stream into the CRC / parity register."""
        fb = ((self.L >> 15) & 1) ^ bit ^ self.inv
        self.L = (self.L << 1) & M16
        if fb:
            self.L ^= self.POLY

    def _run(self, bit):
        """The run counter follows every data and crc bit of the stream (not while tap is off)."""
        if self.tap == E["tap"]["off"]:
            return
        if self.st == E["st"]["usb"]:
            self.runlen = self.runlen + 1 if bit else 0
        elif self.st == E["st"]["can"]:
            self.runlen = self.runlen + 1 if (self.runlen and bit == self.lastbit) else 1
        self.lastbit = bit

    def _run_restart(self, bit):
        """After a stuff bit: can counts it as the first bit of a new run; usb starts from zero."""
        if self.tap == E["tap"]["off"]:
            return
        self.runlen = 1 if self.st == E["st"]["can"] else 0
        self.lastbit = bit

    def _stuff_due(self):
        if self.tap == E["tap"]["off"]:
            return 0
        return int((self.st == E["st"]["can"] and self.runlen >= 5) or (self.st == E["st"]["usb"] and self.runlen >= 6))

    MODEL_M = True  # v1 (M); class attribute for the before / after measurement
    M_YOUNG = M_SPAN  # v1 (M): "young" = younger than this at the capture; QUARTER = the negative control (no margin)

    def _m_side(self, flagj):
        """v1 (M): -> (+1 | -1 | 0, span): +1 if X is old and Y young (the counted Y - X is at least
        `span` cycles), -1 for the mirror, 0 if M does not apply. Old = stale, not missed, from a valid
        snapshot, SEEN since RUN and untainted (span M_SPAN). A flag JUDGE (an order test) also takes
        an edge NOT seen since RUN ("pre-RUN"), but only against a SEEN young edge, and only as at
        least PRE_SPAN cycles before it (review 7 F2: if the judge-channel mux changed between RUNs,
        the register may hold another source's edge, and the current source's last edge of that kind
        came before the mux write, i.e. more than the RUN check (>= 111 cycles) before any SEEN edge;
        without a mux change it is older than Q). Young = fresh, younger than M_SPAN at its capture,
        F = 0 (not missed, valid snapshot), SEEN, untainted. Same snapshot, no ORD."""
        tx, ty = self.tag["X"], self.tag["Y"]
        if not self.MODEL_M or tx[4] is None or ty[4] is None or tx[1] or ty[1] or tx[2] != ty[2]:
            return 0, 0
        if tx[4].get("now") or ty[4].get("now"):
            return 0, 0  # NOW (2.T) is handled by _now_side

        def old(t):
            m = t[4]
            if not (m["stale"] and not m["bad"]):
                return None
            if m["seen"]:
                return M_SPAN if not self._tainted(t) else None  # an old edge seen since RUN must be clean
            return PRE_SPAN if flagj else None  # pre-RUN: order tests only (the edge may never have happened)

        def young(t):  # (an old SEEN end with a young not-SEEN one cannot happen: the young end would be
            # the older latch; required anyway, so the rule reads the same for every JUDGE)
            return t[4]["young"] and not t[0] and not self._tainted(t) and t[4]["seen"]

        ox, oy = old(tx), old(ty)
        if ox and young(ty):
            return 1, ox
        if oy and young(tx):
            return -1, oy
        return 0, 0

    def _now_side(self):
        """v1 (T): Y is NOW (`tnow Y`). The JUDGE answers only on the long side: X is an edge (not NOW),
        from the snapshot of this epoch, not ORD, SEEN since RUN, untainted, and STILL its channel's
        latest edge at JUDGE issue (the level after it is still going on), and fresh (m = NOW - X
        exact) or old (stale, not missed, valid: m = +M_SPAN). -> (ok, m) ; X = NOW is never valid."""
        tx, ty = self.tag["X"], self.tag["Y"]
        if tx[4] is not None and tx[4].get("now"):
            return False, 0
        mx = tx[4]
        if mx is None or tx[1] or tx[2] != ty[2] or not mx["seen"] or mx["bad"] or self._tainted(tx):
            return False, 0
        # review 10 N1: Y's NOW tag must itself be valid (F = 0, not invalidated by an epoch reuse). Only a
        # valid NOW tag of X's epoch guarantees the TNOW came after X's capture; a TNOW kept across 4
        # captures has the same 2-bit epoch but came BEFORE X (m wraps or is not NOW - X at all)
        if self.NOW_TAG_VALID and (ty[0] or ty[4] is None or ty[4].get("bad")):
            return False, 0
        if self.NOW_LIVE and not self._latest(tx):
            return False, 0
        # review 9 F1: X is still its channel's latest edge, so the register still holds it: use edge_ts's
        # LIVE stale bit (as of the end of the previous cycle), not the capture's: a level can outlast Q
        # after the capture, and then NOW - X wraps (max PASS / min VIOLATION on a long level)
        ch, kind, _ = tx[3]
        stale = self.edge.stale[ch][kind] if self.NOW_LIVE_STALE else mx["stale"]
        if stale:
            return (True, M_SPAN) if self.MODEL_M else (False, 0)
        m = s16(self.Y - self.X)
        if m <= 0 and self.NOW_LIVE_STALE:  # cannot happen (fresh at j - 1 => 0 < NOW - X < Q); refused anyway
            return False, 0
        return True, m

    def _judge(self, f):
        """JUDGE cycle 1 (issue): latch m, the tags, bound b's words and the fields."""
        fx, ox, ex = self.tag["X"][:3]
        fy, oy, ey = self.tag["Y"][:3]
        fx |= self._tainted(self.tag["X"])  # v1 (F)
        fy |= self._tainted(self.tag["Y"])
        b = f["b"]
        flagj = f["push"] == E["push"]["flag"]
        tx, ty = self.tag["X"], self.tag["Y"]
        onesided, m = 0, s16(self.Y - self.X)
        if (tx[4] or {}).get("now") or (ty[4] or {}).get("now"):  # v1 (T): an edge -> NOW interval
            ok, mm = self._now_side()
            if ok:
                fx = fy = 0
                onesided, m = 1, mm
            else:
                fx, fy = 1, 0  # flagged: CAN'T TELL
            mside = 0
        else:
            mside, span = self._m_side(flagj)
            if mside:  # v1 (M): the stale side is not a flag here: the verdict is the one-sided M rule
                fx = fy = 0
                onesided, m = 1, mside * span
            elif self.SEEN_RULE and tx[4] is not None and ty[4] is not None:
                sx, sy = tx[4]["seen"], ty[4]["seen"]
                if not flagj:  # v1 (M, F2): a REPORTED JUDGE never uses an edge not seen since RUN
                    fx |= int(not sx)
                    fy |= int(not sy)
                elif not (sx and sy):  # a flag JUDGE: a pre-RUN side only as "PRE_SPAN or more before"
                    if not (sx or sy) or fx or fy or ox or oy or ex != ey:
                        fx |= int(not sx)
                        fy |= int(not sy)
                    elif abs(m) >= PRE_SPAN:
                        onesided, m = 1, (PRE_SPAN if m > 0 else -PRE_SPAN)
                    # |m| < PRE_SPAN with one fresh not-SEEN side: a real edge of the current source
                    # (another source's edge would be more than the RUN check away): exact
        self.j_pend = {
            "m": m, "mside": onesided,
            "fx": fx, "fy": fy, "ord": int(ox or oy), "tagbad": int(ex != ey),
            "invalid": int(fx or fy or ox or oy or ex != ey or self.poison), "poison": self.poison,
            "b": b, "raw": f["raw"], "push": f["push"],
            "w_hi": self.img[self.words + 2 * b], "w_lo": self.img[self.words + 1 + 2 * b],
            "ni": self.non_intrusive(),
        }

    def _judge2(self, jp):
        """JUDGE cycle 2: verdict, push (room against the level at the start of this
        cycle), VERDICT_OVF, stats, and the L bit's report and clear."""
        m, invalid, b = jp["m"], jp["invalid"], jp["b"]
        w_hi, w_lo = jp["w_hi"], jp["w_lo"]
        n_lo = (w_hi << 4) | (w_lo >> 12)
        if n_lo & 0x80000:  # v1 (D): n_lo is signed
            n_lo -= 1 << 20
        width, is_max = w_lo & 0x3FF, (w_lo >> 10) & 1
        rule = verdict_rule if not jp["mside"] else m_rule  # v1 (M): one-sided (m = +-M_SPAN is a bound)
        v = rule(m, n_lo, width, is_max, invalid)
        if jp["push"] == E["push"]["flag"]:  # v1 (J): a verdict as a branch condition: no push, no stats.
            # An order test of two timestamps: it ignores the poison (which is about the program's
            # protocol state, not about the timestamps), so a poisoned program can still classify.
            v = rule(m, n_lo, width, is_max, jp["invalid"] and not (jp["poison"] and not (
                jp["fx"] or jp["fy"] or jp["ord"] or jp["tagbad"])))
            return int(v == "PASS"), int(v == "INDET")
        st = self.stats[b]  # v1: every bound counts; min / max for bounds 0-3 only
        k = 5 if jp["poison"] else {"PASS": 0, "VIOL": 1, "INDET": 2}[v]  # v1 (P): own counter
        st[k] = min(st[k] + 1, M16)
        if b < 4 and not invalid and not jp["mside"]:
            st[3] = m if st[3] is None else min(st[3], m)
            st[4] = m if st[4] is None else max(st[4], m)
        g = self.glob[7]  # v1 (G): a pulse on the chosen pin for every non-PASS verdict (or VIOLATION only)
        if g >> 15 and v != "PASS" and (v == "VIOL" or not (g >> 14) & 1):
            self.g_left = ((g >> 4) & 0xF) + 1
        mode = jp["push"]
        push = mode == E["push"]["all"] or (mode == E["push"]["nonpass"] and v != "PASS")
        if push:
            need = 1 + jp["raw"]
            if len(self.fifo_v) + self._popped_v + need <= 8:
                vcode = {"INDET": 0, "PASS": 1, "VIOL": 2}[v]
                msat = max(-4, min(3, m)) & 7
                hdr = (vcode << 14 | jp["fx"] << 13 | jp["fy"] << 12 | jp["tagbad"] << 11 | jp["poison"] << 10
                       | jp["ni"] << 9 | jp["raw"] << 8 | b << 4 | jp["ord"] << 3 | msat)
                self.fifo_v.append(hdr)
                if jp["raw"]:
                    self.fifo_v.append(m & M16)
            else:
                self.sticky["VERDICT_OVF"] = 1
        self.lost_since = 0
