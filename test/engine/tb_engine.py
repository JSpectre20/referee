# SPDX-License-Identifier: Apache-2.0
"""Engine lockstep: src/engine_sys.v against tools/refmodel.py, cycle by cycle.

Every cycle the RTL's state of BOTH engines (run state, pc, registers, flags,
snapshot S and epoch, LOST, FIFO levels, status) and the pads must equal the
model's. Programs for the Referee (engine 0) and the Player (engine 1), pin
ownership between them, bounds, configuration words, inputs and host operations
are random; the firmware in firmware/engine also runs in lockstep, on either
engine. The engine sizes and STATS_MINMAX are the variant's (env REFEREE_WORDS /
PLAYER_WORDS / STATS_MINMAX, default isa.yaml's: test_engine.py builds the RTL
with the same parameters, and tools/refasm.py gives the model the same sizes).
"""

import os
import random
import re
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import FallingEdge, RisingEdge, Timer

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import isa_tables as T  # noqa: E402
import refasm  # noqa: E402
import refmodel  # noqa: E402
from refmodel import Model  # noqa: E402

ST = {"halted": 0, "check": 1, "running": 2}
STROBES = ["h_gwe", "h_gcrc_we", "h_we", "h_crc_we", "h_run", "h_halt", "h_in_push", "h_out_pop",
           "h_vf_pop", "h_stats_latch", "h_stats_clear", "h_lost_clear", "h_status_clear", "h_fault_clear"]


def op_engine(op):
    """The engine a host op addresses (engine-0-only ops and global ops: 0)."""
    k = op[0]
    if k == "ew":
        return op[3] if len(op) > 3 else 0
    if k in ("ecrc", "in"):
        return op[2] if len(op) > 2 else 0
    if k in ("run", "halt", "out", "stclear", "fclear"):
        return op[1] if len(op) > 1 else 0
    return 0


class Lockstep:
    def __init__(self, dut, rng):
        self.dut, self.rng = dut, rng
        self.md = Model()
        self.engs = [dut.u_sys.u_eng0, dut.u_sys.u_eng1]
        self.eng = self.engs[0]
        self.ui = self.uio = 0
        self.cycle = 0
        self.log = []  # recent (cycle, ops, model states) for failure messages
        self.latched = False  # a stats latch happened last cycle: read the shadow
        self.pcs = [set(), set()]  # every pc each engine issued from (coverage)
        self.player_pcs = self.pcs[1]

    async def reset(self):
        d = self.dut
        d.rst_n.value = 0
        for s in STROBES:
            getattr(d, s).value = 0
        d.h_e.value = 0
        d.ui_in.value = 0
        d.uio_in.value = 0
        for _ in range(3):
            await RisingEdge(d.clk)
        await FallingEdge(d.clk)
        d.rst_n.value = 1
        # The RTL's first cycle out of reset runs on the next rising edge, with the
        # inputs set right here (all zero): the model takes the same cycle now.
        self.md.step(0, 0)
        self.cycle = 1

    def compare(self):
        d, md = self.dut, self.md
        uio_out, uio_oe, uo = md.pins()
        diff = {}
        pads = {"uio_out": (int(d.uio_out.value), uio_out), "uio_oe": (int(d.uio_oe.value), uio_oe),
                "uo": (int(d.uo_eng.value), uo), "missed": (int(d.missed.value), md.missed())}
        diff.update({k: v for k, v in pads.items() if v[0] != v[1]})
        for idx, (e, me) in enumerate(zip(self.engs, md.eng)):
            ob = me.observe()
            rtl = {
                "state": int(e.st.value), "pc": int(e.pc.value), "X": int(e.X.value), "Y": int(e.Y.value),
                "SRO": int(e.SRO.value), "SRI": int(e.SRI.value), "RC": int(e.RC.value), "DL": int(e.DL.value), "TO": int(e.TO.value),
                "T": int(e.T.value), "C": int(e.C.value), "E": int(e.E.value), "A": int(e.A.value), "S": int(e.S.value),
                "epoch": int(e.epoch.value), "lost": int(e.lost.value),
                "n_in": int(e.fin_n.value), "n_out": int(e.fout_n.value), "n_v": int(e.vf_count.value),
                "status": int(e.status.value), "poison": int(e.poison.value),
                "FX": int(e.FX.value), "OX": int(e.OX.value), "EX": int(e.EX.value),
                "FY": int(e.FY.value), "OY": int(e.OY.value), "EY": int(e.EY.value),
                **{t + r: int(getattr(e, t + r).value) for t in "KGNV" for r in "XY"},  # ISA v1 M tags
            }
            if "AGE" in ob:  # ISA v1 F (slice 7), the Referee only: AGE, the short bits, the tags' taint
                rtl.update(AGE=int(e.AGE.value), SHBR=int(e.SHBR.value), SHBF=int(e.SHBF.value),
                           TNTX=int(e.tnt_x.value), TNTY=int(e.tnt_y.value))
            if "NWX" in ob:  # ISA v1 T (slice 9), the Referee only: the NOW tags
                rtl.update(NWX=int(e.NWX.value), NWY=int(e.NWY.value))
            if "W" in ob:  # ISA v1 W (slice 8), the Referee only: the head's flag W
                rtl["W"] = int(e.sn_w.value)
            if "L" in ob:  # ISA v1 C2 (slice 11), the Player only: the CRC / parity unit and flag Z
                rtl.update(L=int(e.L.value), POLY=int(e.POLY.value), tap=int(e.bs_tap.value),
                           inv=int(e.bs_inv.value), Z=int(e.Z.value))
            want = dict(ob, state=ST[ob["state"]], status=me.status())
            if me.state != "running":  # registers only matter while running
                for k in ("X", "Y", "SRO", "SRI", "RC", "DL", "TO", "T", "C", "E", "A", "pc", "L", "POLY", "tap", "inv", "Z"):
                    rtl.pop(k, None)
                    want.pop(k, None)
            elif int(e.issue.value):
                self.pcs[idx].add(me.pc)
            diff.update({f"e{idx}.{k}": (rtl[k], want[k]) for k in want if rtl[k] != want[k]})
        if diff:  # (built outside the f-string: Python 3.11 in CI has no nested quotes in f-strings)
            recent = [x for x in self.log if x[1] not in (["latch"], ["gw"], ["ew"])][-8:]
            raise AssertionError(f"cycle {self.cycle} (now {md.now}): RTL != model: {diff}; recent: {recent}")

    async def tick(self, ui=None, uio=None, ops=(), read_shadow=False):
        """One cycle: compare, drive inputs and host strobes, step the model. All ops of
        one cycle address the same engine (one host command per cycle, as host_port)."""
        d, md = self.dut, self.md
        await FallingEdge(d.clk)
        self.compare()
        if read_shadow:  # the stats shadow through the host read port (combinational)
            for idx in range(6):  # (pass, viol, indet, min, max, poisoned: slice 10)
                d.h_stats_idx.value = idx
                await Timer(1, unit="ns")
                assert int(d.stats_rdata.value) == md.stats_read(idx), f"cycle {self.cycle}: stats idx {idx}"
        for s in STROBES:
            getattr(d, s).value = 0
        if ui is not None:
            self.ui = ui
        if uio is not None:
            self.uio = uio
        d.ui_in.value = self.ui
        d.uio_in.value = self.uio
        post = []
        live = []  # guards evaluated now, on the state this cycle starts from
        for op in ops:
            k, en = op[0], op_engine(op)
            e = self.engs[en]
            if k == "in" and int(e.in_full.value):
                continue
            if k == "out" and (int(e.out_empty.value) or int(e.fout_n.value) == 4):
                continue
            if k == "vf" and int(d.vf_count.value) == 0:
                continue
            if k == "run" and md.eng[en].state != "halted":
                continue
            live.append(op)
        ops = live
        sel = {op_engine(op) for op in ops if op[0] in ("ew", "ecrc", "in", "run", "halt", "out", "stclear", "fclear")}
        assert len(sel) <= 1, f"ops for two engines in one cycle: {ops}"
        en = sel.pop() if sel else 0
        d.h_e.value = en
        e = self.engs[en]
        for op in ops:
            kind = op[0]
            if kind == "gw":
                d.h_gwe.value, d.h_gaddr.value, d.h_gwdata.value = 1, op[1], op[2]
                post.append(lambda a=op[1], w=op[2]: md.write_global(a, w))
            elif kind == "ew":
                d.h_we.value, d.h_addr.value, d.h_wdata.value = 1, op[1], op[2]
                post.append(lambda a=op[1], w=op[2]: md.write_engine(a, w, en))
            elif kind == "gcrc":
                d.h_gcrc_we.value, d.h_gcrc.value = 1, op[1]
                post.append(lambda v=op[1]: md.set_crc(0, v))
            elif kind == "ecrc":
                d.h_crc_we.value, d.h_crc.value = 1, op[1]
                post.append(lambda v=op[1]: md.set_crc(1 + en, v))
            elif kind == "run":
                d.h_run.value = 1
                post.append(lambda: md.run(en))
            elif kind == "halt":
                d.h_halt.value = 1
                post.append(lambda: md.halt(en))
            elif kind == "in":
                d.h_in_push.value, d.h_in_data.value = 1, op[1]
                post.append(lambda b=op[1]: md.in_push(b, en))
            elif kind == "out":  # pop before the model's step: it reads the pre-step head
                d.h_out_pop.value = 1
                got, want = int(e.out_data.value), md.out_pop(en)
                assert got == want, f"cycle {self.cycle}: engine {en} OUT pop {got:#x} != model {want}"
            elif kind == "vf":
                d.h_vf_pop.value = 1
                got, want = int(d.vf_data.value), md.verdict_pop()
                assert got == want, f"cycle {self.cycle}: VERDICT pop {got:#06x} != model {want}"
            elif kind == "latch":
                d.h_stats_latch.value, d.h_stats_slot.value = 1, op[1]
                md.stats_latch(op[1])
            elif kind == "sclear":
                d.h_stats_clear.value, d.h_stats_slot.value = 1, op[1]
                post.append(lambda sl=op[1]: md.stats_clear(sl))
            elif kind == "lclear":
                d.h_lost_clear.value = 1
                post.append(md.lost_clear)
            elif kind == "stclear":
                d.h_status_clear.value = 1
                post.append(lambda: md.status_clear(en))
            elif kind == "fclear":
                d.h_fault_clear.value = 1
                post.append(lambda: md.fault_clear(en))
        md.step(self.ui, self.uio)
        for f in post:
            f()
        if ops:
            self.log.append((self.cycle, [o[0] for o in ops], [m.state for m in md.eng]))
        self.cycle += 1

    async def load(self, glob, img, gcrc=None, ecrc=None, e=0):
        """Global config (if glob is not None) and engine e's image, with both CRCs."""
        if glob is not None:
            for a, w in enumerate(glob):
                await self.tick(ops=[("gw", a, w)])
        for a, w in enumerate(img):
            await self.tick(ops=[("ew", a, w, e)])
        if glob is not None:
            await self.tick(ops=[("gcrc", refasm.crc16(glob) if gcrc is None else gcrc)])
        await self.tick(ops=[("ecrc", refasm.crc16(img) if ecrc is None else ecrc, e)])


# -----------------------------------------------------------------------------
# Random programs
# -----------------------------------------------------------------------------


def random_word(rng, referee_heavy=False, words=128):
    names = [n for n in T.INSTR if n != "halt"] + (["halt"] if rng.random() < 0.05 else [])
    if referee_heavy and rng.random() < 0.5:
        names = list(refasm.REFEREE_ONLY) + ["resync", "desync"]
    m = rng.choice(names)
    vals = {}
    for f, _ in T.INSTR[m]["operands"]:
        hi, lo = T.FIELDS[f]
        vals[f] = rng.randrange(1 << (hi - lo + 1))
    if m in ("jmp", "loop") and rng.random() < 0.97:
        vals["a"] = rng.randrange(words)  # now and then a target past the program: PC_FAULT (9 bits since diff 4)
    if m == "br" and rng.random() < 0.97:  # post-tag diff 4: a word of the BR's own 128-word page
        vals["pa"] = rng.randrange(min(words, 128))
    if m == "waitd":
        vals["n"] = rng.randrange(0, 12)
    if m in ("tmo", "tmon"):
        vals["t"], vals["x16"] = rng.randrange(0, 40), 0
    return refasm.encode_word(m, vals)


def random_config(rng):
    pins = {}
    for p in range(15):
        r = rng.random()
        owner = 1 if r < 0.45 else 2 if r < 0.85 else rng.choice([0, 3])  # 3 = none (reserved)
        mode = rng.choice([1, 2]) if p < 8 else rng.choice([1, 1, 1, 2])
        pins[p] = (owner, mode)
    mux = [0 if rng.random() < 0.7 else rng.randrange(1, 9) for _ in range(4)]
    return pins, mux


def random_image(rng, pins, e=0, referee_heavy=False):
    """A random image for engine e, format 5 (Referee: P words + bounds + configuration
    words; Player: P words, its bound and configuration words 0). Now and then a word the
    engine does not keep is written nonzero (a Player bound / configuration word, the top
    nibble of a Referee configuration word): that RUN must be refused."""
    a = refasm.Assembler(None, e)
    if a.has_bounds:
        for b in range(16):
            # ISA v1 D: a signed n_lo and a width (rounding only, or a guard band up to the limit)
            width = rng.choice([0, 1, rng.randrange(1024)])
            a.bounds[b] = (rng.randrange(-300, 600) & 0xFFFFF, width, rng.randrange(2))
    prog = [random_word(rng, referee_heavy, a.words_max) for _ in range(a.words_max)]
    img = a.image(prog)
    # Claim only owned pins most of the time, so RUN usually passes its check.
    owned = {p for p, (o, m) in pins.items() if o == e + 1 and (p < 8 or m == 1)}
    ca = refasm.claims_addr(e)
    if rng.random() < 0.85:
        img[ca] = img[ca] & sum(1 << p for p in owned)
    if a.has_bounds:  # the Referee's configuration words (TWIN, SHORT: 12 bits each)
        img[ca + 1:] = [rng.randrange(1 << 12) for _ in range(6)]
    if rng.random() < 0.05:  # a word the engine does not keep, nonzero
        k = rng.randrange(ca + 1, len(img)) if a.has_bounds else rng.choice([*range(a.words_max, ca), *range(ca + 1, len(img))])
        img[k] |= (1 << rng.randrange(12, 16)) if a.has_bounds else 1 << rng.randrange(16)
    return img


async def run_check(ls, e, ops=None):
    """Tick through engine e's RUN check (8 + P + 39 cycles) and a few cycles more."""
    for _ in range(8 + refasm.image_words(e) + 4):
        await ls.tick(ops=ops or [])


async def random_traffic(ls, rng, cycles):
    for _ in range(cycles):
        ui, uio = ls.ui, ls.uio
        for b in range(8):
            if rng.random() < 0.04:
                ui ^= 1 << b
            if rng.random() < 0.04:
                uio ^= 1 << b
        ops = []
        r = rng.random()
        e = rng.randrange(2)  # the engine an engine command goes to
        if r < 0.06:
            ops.append(("in", rng.randrange(256), e))
        elif r < 0.14:
            ops.append(("out", e))
        elif r < 0.22:
            ops.append(("vf",))
        elif r < 0.23:
            ops.append(("latch", rng.randrange(16)))  # (16 bounds since slice 10)
        elif r < 0.235:
            ops.append(("sclear", rng.randrange(16)))
        elif r < 0.24:
            ops.append(("lclear",))
        elif r < 0.243:
            ops.append(("stclear", e))
        elif r < 0.245:
            ops.append(("fclear", e))
        elif r < 0.247:
            ops.append(("halt", e))
        elif r < 0.25:
            ops.append(("run", e))
        await ls.tick(ui, uio, ops, read_shadow=ls.latched)
        ls.latched = bool(ops) and ops[0][0] == "latch"


async def halt_all(ls):
    for e in (0, 1):
        if ls.md.eng[e].state != "halted":
            await ls.tick(ops=[("halt", e)])
            await ls.tick()


@cocotb.test()
async def lockstep_random_programs(dut):
    """Random programs on both engines (the Referee's P words + bounds + configuration
    words, the Player's P words; image format 5),
    random pin ownership between them, inputs and host traffic to either engine: RTL ==
    model every cycle. Each round loads both images and runs both, one after the other;
    the host traffic halts and re-runs either engine at random."""
    seeds = int(os.environ.get("SEEDS", "25"))
    rng = random.Random(2026)
    ls = Lockstep(dut, rng)
    await ls.reset()
    refused, started = [0, 0], [0, 0]
    for prog in range(seeds):
        pins, mux = random_config(rng)
        g = None
        if rng.random() < 0.5:  # ISA v1 G (slice 10): the non-PASS pulse, usually configured right (owner 3,
            gpin = rng.randrange(15)  # push-pull); otherwise both RUN checks must refuse the images
            if rng.random() < 0.85:
                pins[gpin] = (3, 1)
            g = (gpin, rng.randint(1, 16), rng.random() < 0.3)
        glob = refasm.global_image(pins, mux, g=g)
        await halt_all(ls)
        imgs = [random_image(rng, pins, e) for e in (0, 1)]
        bad = [rng.random() < 0.1 for e in (0, 1)]
        await ls.load(glob, imgs[0], ecrc=(refasm.crc16(imgs[0]) ^ 1) if bad[0] else None, e=0)
        await ls.load(None, imgs[1], ecrc=(refasm.crc16(imgs[1]) ^ 1) if bad[1] else None, e=1)
        for e in rng.sample([0, 1], 2):  # either order; the second check runs while the first engine runs
            await ls.tick(ops=[("run", e)])
            await run_check(ls, e)
            if ls.md.eng[e].state == "running":
                started[e] += 1
            else:
                refused[e] += 1
        await random_traffic(ls, rng, 400)
    hi = [sorted(p for p in pcs if p >= 64) for pcs in ls.pcs]
    dut._log.info("lockstep: %d rounds, started %s, refused %s, %d cycles, pcs >= 64: Referee %d, Player %d",
                  seeds, started, refused, ls.cycle, len(hi[0]), len(hi[1]))
    # (a random image passes with probability ~2/3: 15% claim pins the engine doesn't own, ~7% have
    # a misconfigured G pin, 10% a wrong CRC, 5% a nonzero word the engine does not keep. At 512
    # words the image draws more random numbers, and seed 2026 then gives 12 / 25 Referee starts,
    # the model and the RTL agreeing on every refusal: the bound is a third, not a half)
    assert min(started) > seeds // 3, "many random images should pass the RUN check"
    for e in (0, 1):  # (a 64-word engine has no words above 63)
        assert len(hi[e]) >= (refasm.program_words(e) - 64) // 3, f"random programs must run in words 64.. of engine {e}"


@cocotb.test()
async def lockstep_firmware(dut):
    """The firmware in firmware/engine runs in lockstep too (UART TX with bytes queued),
    first on the Referee, then on the Player (uio[0] given to engine 1)."""
    rng = random.Random(5)
    ls = Lockstep(dut, rng)
    await ls.reset()
    src = (ROOT / "firmware" / "engine" / "uart_tx.s").read_text().replace(".equ BIT 1s/115200", ".equ BIT 23")
    for e in (0, 1):
        await halt_all(ls)
        a = refasm.Assembler(60e6, e)  # cycle-level test: the spec's 60 MHz numbers
        img = a.image(a.assemble(src))
        await ls.load(refasm.global_image({0: (e + 1, 1)}), img, e=e)
        await ls.tick(ops=[("run", e)])
        for b in (0x55, 0xA3, 0x00):
            await ls.tick(ops=[("in", b, e)])
        for _ in range(3 * 11 * 23 + 300):
            await ls.tick(ui=0)  # CTS (ui_in[0]) low
        assert ls.md.eng[e].state == "running"


@cocotb.test()
async def lockstep_i2c_setup_referee(dut):
    """The section 5.3 referee (firmware/engine/i2c_setup_referee.s) in lockstep, judging a
    synthetic bus: SDA (channel 0 = ui_in[4]) changes d cycles before each SCL rise
    (channel 1 = ui_in[5]). Bound: min 100 ns = 6 cycles at 60 MHz, u = 2 cycles.

    The trigger edge (the SCL rise) is reported in the trigger cycle r itself; it must NOT
    be flagged ORD, or `tsget Y, 1, rise` would make every verdict INDETERMINATE. So all
    three verdicts must appear: d >= 9 PASS, d <= 3 VIOLATION, d within ~2 cycles of the
    SCL rise INDETERMINATE (ORD)."""
    rng = random.Random(7)
    ls = Lockstep(dut, rng)
    await ls.reset()
    a = refasm.Assembler(60e6)  # cycle-level test: the spec's 60 MHz numbers
    img = a.image(a.assemble((ROOT / "firmware" / "engine" / "i2c_setup_referee.s").read_text()))
    await ls.load(refasm.global_image(), img)
    await ls.tick(ops=[("run",)])
    await run_check(ls, 0)
    assert ls.md.ref.state == "running"
    sda = scl = 0

    async def hold(n):
        for _ in range(n):
            await ls.tick(ui=(sda << 4) | (scl << 5))

    await hold(20)
    for d in [20, 12, 9, 3, 1, 0, 15, 2, 10, 4]:
        sda ^= 1
        await hold(d)
        scl = 1
        await hold(30)
        scl = 0
        await hold(30 - d if d < 30 else 0)
    await ls.tick(ops=[("latch", 0)])
    await ls.tick(read_shadow=True)
    n_pass, n_viol, n_indet = ls.md.ref.stats[0][:3]
    dut._log.info("i2c referee: %d PASS, %d VIOLATION, %d INDETERMINATE", n_pass, n_viol, n_indet)
    assert n_pass + n_viol + n_indet == 10
    assert n_pass >= 4 and n_viol >= 1 and n_indet >= 1


@cocotb.test()
async def no_writes_during_run_check(dut):
    """A13: from RUN until the engine runs or the check fails, image, global config and
    both expected-CRC writes are refused in hardware. Hammer all four write strobes with
    corrupting values in every cycle of the (8 + P + 39)-cycle check: the check must still pass on
    the original image, and the image, config and expected CRCs must be unchanged
    (RTL == model every cycle, and read back directly). Done for the Referee's check, then
    for the Player's while the Referee runs (the running Referee's image is hammered too)."""
    rng = random.Random(13)
    ls = Lockstep(dut, rng)
    await ls.reset()
    src = (ROOT / "firmware" / "engine" / "uart_tx.s").read_text().replace(".equ BIT 1s/115200", ".equ BIT 23")
    imgs = [refasm.Assembler(60e6, e).image(refasm.Assembler(60e6, e).assemble(src)) for e in (0, 1)]
    glob = refasm.global_image({0: (1, 1), 1: (2, 1)})
    imgs[0][refasm.claims_addr(0) + 1:] = [0x0ABC, 0x0123, 0x0FFF, 0x0800, 0x0145, 0x0F0F]  # configuration words
    await ls.load(glob, imgs[0], e=0)
    # the Player's copy drives pin 1 instead of pin 0 (set 0, v -> set 1, v), claims pin 1
    pw1, ca1 = refasm.program_words(1), refasm.claims_addr(1)
    imgs[1] = [(w | 1) if (w >> 11) == refasm.T.INSTR["set"]["opcode"] else w for w in imgs[1][:pw1]] + imgs[1][pw1:]
    imgs[1][ca1] = 0b10
    await ls.load(None, imgs[1], e=1)
    # Engine 0's check, then engine 1's while engine 0 runs. Every write strobe is
    # hammered (to either engine, and the config) in every check cycle.
    for target in (0, 1):
        await ls.tick(ops=[("run", target)])
        hits = 0
        while ls.md.eng[target].state == "check":
            k = ls.cycle % 5
            op = [("ew", rng.randrange(refasm.image_words(target)), rng.randrange(1 << 16), target),
                  ("gw", rng.randrange(8), rng.randrange(1 << 16)),
                  ("gcrc", rng.randrange(1 << 16)), ("ecrc", rng.randrange(1 << 16), target),
                  ("ew", rng.randrange(refasm.image_words(1 - target)), rng.randrange(1 << 16), 1 - target)][k]
            if op[0] == "ew" and op[3] != target and ls.md.eng[op[3]].state == "halted":
                op = ("gw", rng.randrange(8), rng.randrange(1 << 16))  # (a halted engine may be written)
            await ls.tick(ops=[op])
            hits += 1
        assert hits >= 100, f"only {hits} check cycles hit"
        assert ls.md.eng[target].state == "running", "the check must pass on the original image"
    s = dut.u_sys
    for e in (0, 1):
        en, img = ls.engs[e], imgs[e]
        n, ca = refasm.program_words(e), refasm.claims_addr(e)
        # the program words, straight from the SRAM model's array (IHP's behavioural model, src/pmem.v)
        mem = en.u_pmem.u_sram.i_SRAM_1P_behavioral_bm_bist.memory
        assert [int(mem[i].value) for i in range(n)] == img[:n]
        if e == 0:
            assert [int(en.bnd[i].value) for i in range(32)] == img[n:ca]
            assert [int(en.cfg[i].value) for i in range(6)] == img[ca + 1:]
        assert int(en.claims.value) == img[ca]
        assert int(en.crc_exp_e.value) == refasm.crc16(img)
    assert [int(s.glob[i].value) for i in range(8)] == glob
    assert int(s.g_crc_exp.value) == refasm.crc16(glob)


@cocotb.test()
async def lockstep_missed_flags_around_a_run(dut):
    """Post-tag diff 7: edge_ts's `missed` flags as the host reads them, against the model in every cycle
    (as in every lockstep test), with a one-cycle pulse placed at every offset around the end of the
    Referee's RUN check, on each channel alone: before it (the RUN clears the flag), in the clearing cycle
    itself (the new miss wins) and after it. A channel blinded long before is set in every run, so the
    clear is always seen. Then the Player's RUN, which clears nothing."""
    ls = Lockstep(dut, random.Random(77))
    await ls.reset()
    loop = refasm.Assembler(60e6, 0).assemble("loop:   jmp  loop\n")
    img0 = refasm.Assembler(60e6, 0).image(loop)
    img1 = refasm.Assembler(60e6, 1).image(refasm.Assembler(60e6, 1).assemble("loop:   jmp  loop\n"))
    await ls.load(refasm.global_image(), img0)
    await ls.load(refasm.global_image(), img1, e=1)
    check = 8 + refasm.image_words(0)  # cycles of the RUN check
    seen = {}
    for ch in range(4):
        for off in range(-6, 5):
            old = 1 << (4 + (ch + 1) % 4)
            await ls.tick(ui=old)
            await ls.tick(ui=0)
            for _ in range(6):
                await ls.tick()
            assert ls.md.missed() >> ((ch + 1) % 4) & 1, "blinded before the RUN"
            await ls.tick(ops=[("run",)])
            started = None
            for k in range(check + 12):
                await ls.tick(ui=(1 << (4 + ch)) if k == check + off else 0)
                if started is None and ls.md.ref.state == "running":
                    started = k
            assert started is not None and not ls.md.missed() >> ((ch + 1) % 4) & 1, "the RUN cleared the old flag"
            seen.setdefault(off, set()).add(ls.md.missed())
            assert int(dut.missed.value) in (0, 1 << ch)
            if off == 4:  # the new flag stays through a Player RUN and a halt of both
                await ls.tick(ops=[("run", 1)])
                await run_check(ls, 1)
                assert int(dut.missed.value) == 1 << ch
            await halt_all(ls)
            await ls.tick()
            assert int(dut.missed.value) in (0, 1 << ch)
    kinds = {off: ("kept" if 0 not in v else "cleared") for off, v in seen.items()}
    dut._log.info("a pulse at the end of the RUN check, by offset: %s", kinds)
    assert all(len(v) in (1, 4) for v in seen.values()), seen
    assert "cleared" in kinds.values() and "kept" in kinds.values(), kinds


@cocotb.test()
async def lockstep_queue_poison_tags_and_pc_fault(dut):
    """Slice 3 in lockstep, directed (random programs reach these only rarely): a second event
    waits in the queue while the first is read, REL makes it the head unread, and RESYNC must
    not clear the poison then (REL and the head change clear the read mark); a tag kept across
    four more captures is invalidated when the fifth reuses its epoch (review 9 F7); events close
    enough to fill the queue are lost and the gap poisons; and the program ends in a jump to a
    word past the program (made by hand: the assembler refuses it), which halts the engine with
    PC_FAULT, read and cleared by the host ('Q' e 2; the 'Q' e 0 clear keeps it). The poison, the
    tags and the status (bit 8 = PC_FAULT) are compared every cycle."""
    rng = random.Random(33)
    ls = Lockstep(dut, rng)
    await ls.reset()
    src = """
.bound 0, min, 100ns
        trig CH1, rise
        tmon 1023, x16
        waits
        tsget X, 0, last     ; event 1: X keeps its epoch from here on
        tsget Y, 1, rise
        waitd 30             ; the next rise waits in the queue meanwhile
        rel                  ; it becomes the head, unread
        resync               ; no effect: the read mark went with the REL
        judge 0, raw         ; poisoned (since RUN)
        ldrc 5
ev:     tmon 1023, x16
        waits
        tsget Y, 1, rise
        resync
        judge 0, raw         ; X's epoch is reused by the 4th capture after event 1: flagged
        rel
        loop ev
        halt                 ; replaced below by a jump past the program
"""
    a = refasm.Assembler(60e6)
    prog = a.assemble(src)
    words = refasm.program_words(0)
    if words < 512:  # (post-tag diff 4: a 9-bit target can miss any engine below 512 words)
        k = max(i for i, w in enumerate(prog) if w == refasm.encode_word("halt", {}))
        prog[k] = refasm.encode_word("jmp", {"a": words})
    img = a.image(prog)
    await ls.load(refasm.global_image(), img)
    await ls.tick(ops=[("run",)])
    await run_check(ls, 0)
    assert ls.md.ref.state == "running"
    seen = {"queued": 0, "invalidated": 0, "lost": 0, "fault": 0}
    sda = 0
    for c in range(3000):
        scl = int(c % 9 < 4)  # a rise every 9 cycles: the queue fills during the WAITD
        if c % 11 == 0:
            sda ^= 1
        md = ls.md.ref
        ops = []
        if md.state == "halted" and md.pc_fault and c % 50 == 0:
            ops = [rng.choice([("fclear", 0), ("stclear", 0)])]
        await ls.tick(ui=(sda << 4) | (scl << 5), ops=ops)
        seen["queued"] += len(md.snapq) == 2
        seen["invalidated"] += md.tag["X"][0] == 1 and md.tag["X"][3] is not None
        seen["lost"] = md.lost
        seen["fault"] += md.pc_fault
        if md.state == "halted" and not md.pc_fault and words < 512:
            break
    dut._log.info("queue / poison / tags / PC_FAULT: %s, state %s, pc_fault %d", seen, ls.md.ref.state,
                  ls.md.ref.pc_fault)
    assert seen["queued"] and seen["invalidated"] and seen["lost"], seen
    if words < 512:
        assert ls.md.ref.state == "halted" and seen["fault"], "the jump past the program halted with PC_FAULT"


@cocotb.test()
async def lockstep_back_to_back_judges(dut):
    """JUDGE is two pipeline cycles (src/engine.v): cycle 2 does the verdict, the push and
    its FIFO-full check, VERDICT_OVF and the stats update together. This runs eight
    JUDGEs in a row on every clock rise (mixed raw / push modes / stats and non-stats
    slots), so cycle 2 of one overlaps cycle 1 of the next, with clock rises close enough
    to fill the snapshot queue and lose captures (ISA v1 P: the snapshot after the gap
    poisons; the first two JUDGEs of each event come before its RESYNC, so they are
    poisoned exactly then and after RUN), and the host popping, latching and clearing
    stats and clearing status in the same cycles. RTL == model every cycle, and every
    popped verdict slot (header with bit 10 = poisoned, and raw m) must equal the model's."""
    rng = random.Random(21)
    ls = Lockstep(dut, rng)
    await ls.reset()
    src = """
.bound 0, min, 100ns
.bound 1, max, 200ns
.bound 2, min, 50ns
.bound 6, max, 1us             ; slot 6: no stats
        trig CH1, rise
loop:   tmon 1023, x16
        waits
        jt   loop
        tsget X, 0, last
        tsget Y, 1, rise
        judge 0, raw           ; eight JUDGEs back to back: up to 12 slots per rise
        judge 1
        resync                 ; the snapshot is read: the rest are not poisoned
        judge 2, raw, nonpass
        judge 6, raw
        judge 0, none
        judge 1, raw
        judge 2
        judge 6, nonpass
        rel
        jmp  loop
"""
    a = refasm.Assembler(60e6)  # cycle-level test: the spec's 60 MHz numbers
    img = a.image(a.assemble(src))
    await ls.load(refasm.global_image(), img)
    await ls.tick(ops=[("run",)])
    await run_check(ls, 0)
    assert ls.md.ref.state == "running"

    # instrument the model: what the host pops, and when VERDICT_OVF rises
    popped = []
    pop0 = ls.md.verdict_pop

    def pop():
        v = pop0()
        popped.append(v)
        return v

    ls.md.verdict_pop = pop
    j2 = ls.md.ref._judge2
    l_reports = []  # every cycle 2: was its JUDGE poisoned (header bit 10)

    def judge2(jp):
        l_reports.append(jp["poison"])
        j2(jp)

    ls.md.ref._judge2 = judge2
    ovf = 0
    sda = scl = 0
    for k in range(100):
        sda ^= rng.random() < 0.7
        gap = rng.choice([1, 3, 6, 12, 20])  # data edge this many cycles before the clock rise
        for c in range(gap + rng.choice([2, 4, 6, 10, 25, 40])):  # short periods lose triggers
            if c == gap:
                scl = 1
            elif c == gap + 2:
                scl = 0
            ops = []
            r = rng.random()
            if r < 0.30:
                ops.append(("vf",))
            elif r < 0.33:
                ops.append(("latch", rng.randrange(16)))  # (16 bounds since slice 10)
            elif r < 0.35:
                ops.append(("sclear", rng.randrange(16)))
            elif r < 0.37:
                ops.append(("stclear",))
            await ls.tick(ui=(sda << 4) | (scl << 5), ops=ops, read_shadow=ls.latched)
            ls.latched = bool(ops) and ops[0][0] == "latch"
            ovf += ls.md.ref.sticky["VERDICT_OVF"]
    hdrs = [v for v in popped if v is not None]
    dut._log.info("back-to-back judges: %d JUDGEs, %d poisoned, %d slots popped, LOST %d, "
                  "%d cycles with VERDICT_OVF", len(l_reports), sum(l_reports), len(hdrs), ls.md.ref.lost, ovf)
    assert len(l_reports) >= 400, "eight JUDGEs per clock rise that wasn't lost"
    assert len(hdrs) > 100, "the host should drain plenty of verdicts"
    assert ovf > 0, "the FIFO should overflow (eight JUDGEs per clock rise)"
    assert ls.md.ref.lost > 0 and sum(l_reports) > 1, "close clock rises should fill the queue and poison"
    assert sum(l_reports) < len(l_reports) - 300, "JUDGEs after RESYNC are not poisoned"


@cocotb.test()
async def lockstep_flag_judge_classifies(dut):
    """Slice 4 (ISA v1 D, J) in lockstep, as the I2C referee classifies (ISA-V1-DIFF 2.J): a flag
    JUDGE on guarded bounds (bound 0: min 0 ns with a 20 ns guard, a negative n_lo; bound 1: max
    100 ns, guards 10 ns) writes C <- PASS, A <- CAN'T TELL at the end of the cycle after issue: the
    branch right after the JUDGE still reads the old C, a CMP in the JUDGE's cycle 2 loses to the
    JUDGE's write, two flag JUDGEs back to back overlap. The first event is poisoned (no RESYNC
    yet): a flag JUDGE ignores the poison. SDA (channel 0) changes d cycles before each SCL rise
    (channel 1; d <= 0: after it), so PASS, VIOLATION and CAN'T TELL (ORD) all appear; the program
    pushes 1 / 2 / 3 for them (and 0xEE when the early branch is taken), RTL == model every cycle,
    and nothing reaches the VERDICT FIFO or the stats."""
    rng = random.Random(44)
    ls = Lockstep(dut, rng)
    await ls.reset()
    src = """
.bound 0, min, 0ns, 20ns         ; ISA v1 D: n_lo = -20/16, width 40/16
.bound 1, max, 100ns, 10ns       ; n_lo 86/16, width 20/16
        trig CH1, rise
loop:   tmon 1023, x16
        waits
        jt   loop
        tsget X, 0, last         ; SDA's last edge
        tsget Y, 1, rise         ; the SCL rise (the trigger)
        judge 0, flag            ; poisoned on the first event: answered all the same
        jc   early               ; the C from BEFORE this JUDGE
back:   judge 1, flag            ; back to back with judge 0
        cmp  0x5A                ; writes C in the JUDGE's cycle 2: the JUDGE's write wins
        ja   indet
        jc   isok
        ldsr 2
        jmp  out
isok:   ldsr 1
        jmp  out
indet:  ldsr 3
out:    push o                   ; (ISA v1 A: the constant is in SRO)
        resync
        rel
        jmp  loop
early:  ldsr 0xEE
        push o
        jmp  back
"""
    a = refasm.Assembler(60e6)
    img = a.image(a.assemble(src))
    assert a.bounds[0] == ((-20) & 0xFFFFF, 40, 0) and a.bounds[1] == (86, 20, 1)
    await ls.load(refasm.global_image(), img)
    await ls.tick(ops=[("run",)])
    await run_check(ls, 0)
    assert ls.md.ref.state == "running"
    popped = []
    pop0 = ls.md.out_pop

    def pop(e=0):
        v = pop0(e)
        popped.append(v)
        return v

    ls.md.out_pop = pop
    sda = scl = 0
    for k in range(60):
        d = rng.choice([-3, -1, 0, 1, 2, 3, 5, 7, 9, 12, 20])
        for c in range(64):
            if c == 20 - d:
                sda ^= 1
            if c == 20:
                scl = 1
            if c == 44:
                scl = 0
            ops = [("out",)] if c % 4 == 0 else []
            await ls.tick(ui=(sda << 4) | (scl << 5), ops=ops)
    got = {v: popped.count(v) for v in set(popped) if v is not None}
    st = ls.md.ref.stats
    dut._log.info("flag judge: pushed %s, C %d A %d", got, ls.md.ref.C, ls.md.ref.A)
    assert got.get(1) and got.get(2) and got.get(3) and got.get(0xEE), got
    assert st[0][:3] == [0, 0, 0] and st[1][:3] == [0, 0, 0] and not ls.md.ref.fifo_v


def spike_test(name):
    """A module of spike/tests (its traffic generators, oracle and soundness check), imported as is."""
    for p in (str(ROOT / "spike" / "tests"), str(ROOT / "spike")):
        if p not in sys.path:
            sys.path.insert(0, p)
    import importlib
    return importlib.import_module(name)


def tools_test(name):
    """A module of test/tools, imported as is."""
    p = str(ROOT / "test" / "tools")
    if p not in sys.path:
        sys.path.insert(0, p)
    import importlib
    return importlib.import_module(name)


def referee_fits(dut, src):
    """False (and a log line) if the program does not fit this variant's Referee (a 64-word test engine)."""
    import asm_v1  # noqa: E402
    try:
        asm_v1.Assembler(60e6, refasm.program_words(0)).assemble(src)
    except asm_v1.AsmError as e:
        dut._log.info("the program does not fit %d words: %s", refasm.program_words(0), e)
        return False
    return True


async def referee_on_wave(ls, src, waves, chans, raw_re=r"\bjudge (\d+)", each=None):
    """Run a referee program of spike/firmware on the RTL's Referee, in lockstep (RTL == model every
    cycle), judging the waveform `waves` (one level list per channel; channel chans[i] = ui_in[4 +
    chans[i]]) from a fresh RUN, as the spike's own tests run it on the model: every JUDGE made raw
    (the exact m streamed after its header), the RUN check and 300 cycles in all on the first level,
    the wave, then 200 cycles of its last level; the host pops one verdict slot per cycle.
    -> (assembler, words, verdicts) in the spike tests' format, so their check() reads the chip's
    verdicts (`each(snapshot before the cycle)` is called after every cycle of the wave). `out` is the wave cycle the slot was popped after, as the spike tests count it: the RTL's
    pop in cycle k reads what cycle k - 1 pushed (the spike tests pop right after the model's step)."""
    import asm_v1  # noqa: E402 (spike/, put on the path by spike_test)
    a = asm_v1.Assembler(60e6, refasm.program_words(0))
    words = a.assemble(re.sub(raw_re, r"judge \1, raw", src))
    img = a.image(words)
    n = len(waves[0])

    def ui(k):
        return sum(w[min(k, n - 1)] << (4 + ch) for w, ch in zip(waves, chans))

    await halt_all(ls)
    ls.ui = ui(0)
    await ls.load(refasm.global_image(), img)
    t0 = ls.cycle
    await ls.tick(ops=[("run",)])
    await run_check(ls, 0)
    assert ls.md.ref.state == "running"
    while ls.cycle - t0 < 300:
        await ls.tick()
    slots = []
    pop0 = ls.md.verdict_pop
    got = []

    def pop():
        v = pop0()
        got.append(v)
        return v

    ls.md.verdict_pop = pop
    try:
        for k in range(n + 200):
            got.clear()
            snap = ls.md.ref.snap
            await ls.tick(ui=ui(k), ops=[("vf",)])
            if each:
                each(snap)
            if got and got[0] is not None:
                slots.append((got[0], k - 1))
    finally:
        ls.md.verdict_pop = pop0
    assert not ls.md.ref.sticky["VERDICT_OVF"], "the verdict FIFO overflowed: the test pops too slowly"
    verdicts = []
    for (hdr, k), (raw, _) in zip(slots[0::2], slots[1::2]):
        assert hdr >> 8 & 1, "every header announces a raw slot"
        verdicts.append({"b": (hdr >> 4) & 0xF, "m": raw - 0x10000 if raw & 0x8000 else raw,
                         "v": ["INDET", "PASS", "VIOL"][hdr >> 14], "out": k,
                         "poisoned": hdr >> 10 & 1, "flagged": bool(hdr & 0x3808)})
    assert len(slots) % 2 == 0, "a header without its raw slot"
    return a, len(words), verdicts


@cocotb.test()
async def lockstep_referee_i2c_fm_against_the_oracle(dut):
    """The I2C Fast-mode referee (spike/firmware/i2c_fm_referee.s, eight of the nine rules) on the
    RTL's Referee, in lockstep, and every verdict the CHIP pops checked against the truth by the
    spike's own oracle (spike/tests/test_ref_i2c.py: the rules and true intervals read from the
    waveform alone; a PASS or VIOLATION must name a pair of edges the oracle found, with the answer
    the rule gives for its true interval). Three runs from a fresh RUN each: legal traffic (every
    event answered, no VIOLATION), intervals down to half their minimum (VIOLATIONs caught), and
    traffic with 1-5 cycle glitches (soundness, edges too close to order: TSTS's flag A). The program
    must also be seen using TSTS (with A set) and TRIGQ (slice 5, E2 and K)."""
    ri = spike_test("test_ref_i2c")
    src = (ROOT / "spike" / "firmware" / ri.PK).read_text()
    if not referee_fits(dut, src):
        return
    rng = random.Random(55)
    ls = Lockstep(dut, rng)
    await ls.reset()
    seen = {"tsts": 0, "tsts_a": 0, "trigq": 0}
    ex0 = ls.md.ref._execute

    def ex(now, inp):  # count what the program does (the model's view; the RTL is compared every cycle)
        md = ls.md.ref
        op = T.OPCODES.get(md.img[md.pc] >> 11)
        if op == "tsts":
            seen["tsts"] += 1
        r = ex0(now, inp)
        if op == "tsts":
            seen["tsts_a"] += md.A
        return r

    def each(snap):  # a new snapshot triggered by an SDA edge: TRIGQ's term (SDA while SCL is high)
        new = ls.md.ref.snap
        if new is not snap and new is not None and any(ch == ri.SDA for ch, _ in new["trig"]):
            seen["trigq"] += 1

    ls.md.ref._execute = ex
    viol = 0
    for name, spread, n, glitches in (("legal", 0.0, 6, 0), ("down to 50%", 0.5, 8, 0), ("glitches", 0.3, 8, 40)):
        sda, scl = ri.i2c_wave(rng, n, spread)
        if glitches:
            sda, scl = ri.glitchy(sda, scl, rng, glitches)
        a, words, verdicts = await referee_on_wave(ls, src, (sda, scl), (ri.SDA, ri.SCL), each=each)
        exp = ri.oracle_for(ri.PK, sda, scl)
        res = ri.check(a, exp, verdicts, ri.VARIANTS[ri.PK], latency=ri.LATENCY * 3, due=ri.judge_due(scl, exp))
        t = res.table
        kinds = {v: sum(r[k] for r in t.values()) for v, k in (("PASS", "P"), ("VIOL", "V"), ("INDET", "I"))}
        dut._log.info("i2c_fm_referee (%d words), %s: %d verdicts, %s, flagged %d, poisoned %d, LOST %d",
                      words, name, len(verdicts), kinds, sum(r["flagged"] for r in t.values()),
                      sum(r["poisoned"] for r in t.values()), ls.md.ref.lost)
        if name == "legal":
            assert ls.md.ref.lost == 0
            for b in ri.VARIANTS[ri.PK]:
                assert t[b]["V"] == 0, f"{ri.RULES[b]}: a VIOLATION on legal traffic"
                assert t[b]["judged"] == t[b]["events"] - (1 if b in ri.FIRST_START[ri.PK] else 0), \
                    f"{ri.RULES[b]}: an event got no answer"
        else:
            viol += kinds["VIOL"]
    assert viol > 10, "the traffic with violations must have VIOLATIONs that are caught"
    dut._log.info("i2c_fm_referee: program events %s", seen)
    assert seen["tsts"] > 50 and seen["tsts_a"] > 0 and seen["trigq"] > 2, seen


@cocotb.test()
async def lockstep_referee_spi_against_the_oracle(dut):
    """The SPI referee (spike/firmware/spi_referee.s: tSU, tCH, tCL, tCSS, tCSH, tCSD and, with
    `tnow`, CS low at most 50 us) on the RTL's Referee, in lockstep, every verdict checked against
    the spike's oracle (spike/tests/test_ref_spi.py). From a fresh RUN each: legal mode 0 traffic
    with another target's SCK / MOSI activity while CS is high (every event answered except the
    first tCSD, which has no earlier CS rise; no VIOLATION, nothing poisoned), mode 3 traffic down to
    40% of the minimums (VIOLATIONs caught), and frames with CS low for 20, 45 and 80 us: only the
    80 us one is reported (rule 6, `tnow`), while CS is still low."""
    rs = spike_test("test_ref_spi")
    src = rs.FW.read_text()
    if not referee_fits(dut, src):
        return
    rng = random.Random(66)
    ls = Lockstep(dut, rng)
    await ls.reset()
    chans = (rs.CS, rs.SCK, rs.MOSI)
    lat = rs.LATENCY * 3

    async def run(wave, name):
        a, words, vd = await referee_on_wave(ls, src, wave, chans)
        t = rs.check(a, rs.oracle(*wave), vd, lat)
        nv, ni = rs.check_csl(wave[0], vd, lat)
        dut._log.info("spi_referee (%d words), %s: %d verdicts, PASS %d, VIOL %d, INDET %d, flagged %d, "
                      "poisoned %d; rule 6 (tnow) VIOL %d, CAN'T TELL %d; LOST %d", words, name, len(vd),
                      *(sum(r[k] for r in t.values()) for k in ("P", "V", "I", "flagged", "poisoned")),
                      nv, ni, ls.md.ref.lost)
        return t, nv, ni

    wave = rs.spi_wave(rng, 10, 0, 0.0)
    t, nv, ni = await run(wave, "legal, mode 0")
    assert (nv, ni) == (0, 0) and ls.md.ref.lost == 0
    for b, r in t.items():
        assert r["V"] == 0 and r["poisoned"] == 0, f"{rs.RULES[b]}: {r} on legal traffic"
        assert r["judged"] == r["events"] - (1 if b == 5 else 0), f"{rs.RULES[b]}: an event got no answer"
    t, nv, ni = await run(rs.spi_wave(rng, 12, 3, 0.6, floor=4), "mode 3, down to 40%")
    assert (nv, ni) == (0, 0)
    assert sum(r["V"] for r in t.values()) > 10, "the traffic with violations must have VIOLATIONs that are caught"
    t, nv, ni = await run(rs.long_frames(rng, 0, [20, 45, 80]), "CS low 20, 45, 80 us")
    assert (nv, ni) == (1, 0), "only the 80 us frame breaks rule 6, and it is reported"
    assert all(r["V"] == 0 for r in t.values())


@cocotb.test()
async def lockstep_referee_uart_against_the_oracle(dut):
    """The UART referee (spike/firmware/uart_referee.s at 115200 baud, tolerance 2%: every run at
    least one bit, a one-bit low run at most one bit, and with `tnow` a low run at most 20 bits) on
    the RTL's Referee, in lockstep, every verdict checked against the spike's oracle
    (spike/tests/test_ref_uart.py). From a fresh RUN each: two frames at the exact baud (every run
    answered, the first edge after RUN flagged: it has no earlier edge; no VIOLATION), two from a
    transmitter 5% slow (the one-bit maximum caught) and two 5% fast (the one-bit minimum caught), and
    a frame then low runs of 19 and 25 bits: only the 25-bit one is reported (rule 3, `tnow`), while
    the line is still low."""
    ru = spike_test("test_ref_uart")
    src = ru.FW.read_text()
    if not referee_fits(dut, src):
        return
    rng = random.Random(77)
    ls = Lockstep(dut, rng)
    await ls.reset()

    async def run(lv, name):
        a, words, vd = await referee_on_wave(ls, src, (lv,), (0,), raw_re=r"\bjudge (\d+)\b(?!, flag)")
        t = ru.check(a, ru.oracle(lv), vd)
        nv, ni = ru.check_stuck(lv, vd)
        dut._log.info("uart_referee (%d words), %s: %d verdicts, PASS %d, VIOL %d, INDET %d, flagged %d; "
                      "rule 3 (tnow) VIOL %d, CAN'T TELL %d; LOST %d", words, name, len(vd),
                      *(sum(r[k] for r in t.values()) for k in ("P", "V", "I", "flagged")), nv, ni, ls.md.ref.lost)
        return t, nv, ni

    t, nv, ni = await run(ru.uart_wave(rng, 2, 0.0), "exact baud")
    assert (nv, ni) == (0, 0) and ls.md.ref.lost == 0
    for b, r in t.items():
        assert r["V"] == 0, f"{ru.RULES[b]}: a VIOLATION on legal traffic"
        assert r["judged"] + r["flagged"] == r["events"] and r["flagged"] <= 1, f"{ru.RULES[b]}: {r}"
    t, nv, ni = await run(ru.uart_wave(rng, 2, 0.05), "5% slow")
    assert nv == 0 and t[1]["V"] > 0, "a 5% slow transmitter breaks the one-bit maximum"
    t, nv, ni = await run(ru.uart_wave(rng, 2, -0.05), "5% fast")
    assert nv == 0 and t[0]["V"] > 0, "a 5% fast transmitter breaks the one-bit minimum"
    lv = ru.uart_wave(rng, 1, 0.0)
    lv += [0] * round(19 * ru.BIT) + [1] * round(2 * ru.BIT) + [0] * round(25 * ru.BIT) + [1] * 400
    t, nv, ni = await run(lv, "low runs of 19 and 25 bits")
    assert (nv, ni) == (1, 0), "only the 25-bit low run breaks rule 3, and it is reported"
    assert all(r["V"] == 0 for r in t.values())


@cocotb.test()
async def lockstep_tsts_and_trigq_directed(dut):
    """Slice 5 (E2, K) in lockstep, directed at what the I2C traffic reaches rarely: two trigger edges
    in one cycle (TSTS level of a channel that is one of them: A), edges a cycle apart (ORD), TRIGQ's
    term (CH2 falls trigger only while CH3 is high), TSTS in the cycle 2 of a flag JUDGE (the JUDGE's A
    wins), and TSTS issued in nearly every cycle while X is kept from the first event, so that captures
    land in TSTS cycles and X's epoch is reused under them (review 9 F7: the invalidation is TSGET's
    exception only). C, A, the tags and the poison are compared every cycle."""
    rng = random.Random(66)
    ls = Lockstep(dut, rng)
    await ls.reset()
    src = """
.bound 0, min, 50ns
        trig  CH0|CH1, rise
        trigq CH2, fall, 3, 1     ; CH2 falls, only while CH3 is high
        tmon 1023, x16
        waits
        tsget X, 0, rise          ; kept: its epoch is reused four captures later
        ldrc 3
loop:   tsts 0, level
        tsts 1, level
        tsts 0, trise
        tsts 1, trise
        tsts 2, tfall
        tsts 3, level
        tsget Y, 1, rise
        judge 0, flag
        tsts 2, level             ; the flag JUDGE's cycle 2: its A wins
        jns  loop
        resync
        rel
        loop loop                 ; X kept for four events,
        tsget X, 0, rise          ; then read again
        ldrc 3
        jmp  loop
"""
    a = refasm.Assembler(60e6)
    img = a.image(a.assemble(src))
    await ls.load(refasm.global_image(), img)
    await ls.tick(ops=[("run",)])
    await run_check(ls, 0)
    assert ls.md.ref.state == "running"
    seen = {"multi": 0, "own_multi_a": 0, "trigq": 0, "inval_in_tsts": 0}
    ex0 = ls.md.ref._execute

    def ex(now, inp):
        md = ls.md.ref
        op = T.OPCODES.get(md.img[md.pc] >> 11)
        fx0 = md.tag["X"][0]
        r = ex0(now, inp)
        if op == "tsts" and md.snap is not None and len(md.snap["trig"]) > 1:
            seen["multi"] += 1
            seen["own_multi_a"] += md.A
        md._tsts_fx = (op == "tsts", fx0)
        return r

    ls.md.ref._execute = ex
    lv = [0, 0, 0, 0]
    for k in range(160):
        kind = rng.choice(["same", "adjacent", "apart", "q_high", "q_low", "ch3"])
        if kind == "same":  # CH0 and CH1 rise in one cycle
            lv[0] = lv[1] = 1
        elif kind == "adjacent":
            lv[0] = 1
            await ls.tick(ui=sum(b << (4 + i) for i, b in enumerate(lv)))
            lv[1] = 1
        elif kind == "apart":
            lv[rng.randrange(2)] = 1
        elif kind in ("q_high", "q_low"):  # CH2 falls with CH3 high (triggers) or low (does not)
            lv[3] = int(kind == "q_high")
            await ls.tick(ui=sum(b << (4 + i) for i, b in enumerate(lv)))
            lv[2] = 1
            for _ in range(5):
                await ls.tick(ui=sum(b << (4 + i) for i, b in enumerate(lv)))
            lv[2] = 0
        else:
            lv[3] ^= 1
        for _ in range(rng.choice([5, 8, 13, 21])):
            md = ls.md.ref
            await ls.tick(ui=sum(b << (4 + i) for i, b in enumerate(lv)))
            t = getattr(md, "_tsts_fx", (False, 1))
            if t[0] and not t[1] and md.tag["X"][0]:
                seen["inval_in_tsts"] += 1  # X invalidated by a capture in a TSTS cycle
            if md.snap is not None and any(ch == 2 for ch, _ in md.snap["trig"]):
                seen["trigq"] += 1
        lv[0] = lv[1] = 0
        for _ in range(6):
            await ls.tick(ui=sum(b << (4 + i) for i, b in enumerate(lv)))
    dut._log.info("tsts / trigq directed: %s, LOST %d", seen, ls.md.ref.lost)
    assert seen["multi"] and seen["own_multi_a"] and seen["trigq"] and seen["inval_in_tsts"], seen


@cocotb.test()
async def lockstep_m_old_young_and_pre_run(dut):
    """Slice 6 (ISA v1 M, review 7 F2) in lockstep, directed at what random traffic cannot reach (an edge
    more than Q = 16,384 cycles old) and at the RUN boundary. Run 1: CH1, CH2, CH3 rise after RUN (SEEN),
    CH2 falls 9,000 and CH3 12,000 cycles later, CH0 rises (the trigger) 17,300 cycles after CH2: X old
    (stale, SEEN) and Y young give the one-sided answers (min PASS / max VIOLATION with m = +8,192 in the
    raw slot, the mirror m = -8,192: min VIOLATION / max PASS, J PASS), CH2's fall is fresh but older than
    M_SPAN at the capture (not YOUNG: CAN'T TELL), CH3's fall is young. Run 2, after a HALT: the judge
    channel mux moves CH1 to uio_in[0], whose rise comes before the RUN, and CH3 rises during the RUN
    check: neither is SEEN, so the reported JUDGEs flag them (FX), J takes CH1's rise only as "at least
    64 cycles" (CAN'T TELL against 100) and CH3's, fresh and less than 64 cycles from the trigger, as exact
    (VIOLATION against 50); CH2's rise, old and not SEEN, is no interval for a reported JUDGE (FX) and
    only "at least 64 cycles" before the trigger for J (CAN'T TELL against 100), and nothing against
    CH3's rise (young but not SEEN: A). Then RUNs with a CH2 edge reported around the start cycle: one
    latched in the start cycle itself is SEEN, earlier ones are not. The tags (OLD-OK, YOUNG, SEEN, valid) and C / A are compared every cycle,
    the VERDICT FIFO at every pop, and the stats' min / max skip every one-sided verdict."""
    rng = random.Random(77)
    ls = Lockstep(dut, rng)
    await ls.reset()
    src = """
.bound 0, min, 10us
.bound 1, max, 10us
.bound 2, min, 50          ; J (cycles)
.bound 3, min, 100         ; J (cycles)
        trig CH0, rise
loop:   tmon 1023, x16
        waits
        jt   loop
        tsget X, 1, rise   ; CH1's rise to the trigger
        resync
        tsget Y, 0, rise
        judge 0, raw
        judge 1
        judge 3, flag
        tsget X, 0, rise   ; the mirror
        tsget Y, 1, rise
        judge 0
        judge 1, raw
        tsget X, 2, rise   ; CH2's rise to its fall
        tsget Y, 2, fall
        judge 0
        tsget X, 3, rise   ; CH3's rise to the trigger
        tsget Y, 0, rise
        judge 0
        judge 2, flag
        tsget X, 2, rise   ; CH2's rise to CH3's fall
        tsget Y, 3, fall
        judge 1
        tsget Y, 0, rise   ; CH2's rise to the trigger (run 2: old and not SEEN)
        judge 0
        judge 3, flag
        tsget Y, 3, rise   ; CH2's rise to CH3's rise (run 2: during the check, young, not SEEN)
        judge 2, flag
        rel
        jmp  loop
"""
    a = refasm.Assembler(60e6)
    img = a.image(a.assemble(src))
    glob = refasm.global_image()
    await ls.load(glob, img)
    words, flags = [], []
    md = ls.md.ref
    pop0, j2 = ls.md.verdict_pop, md._judge2

    def pop():
        v = pop0()
        words.append(v)
        return v

    def parse(ws):
        """-> headers, raw slots (a header with bit 8 set is followed by its raw m)"""
        hs, rs, k = [], [], 0
        while k < len(ws):
            hs.append(ws[k])
            if ws[k] >> 8 & 1:
                rs.append(ws[k + 1])
                k += 1
            k += 1
        return hs, rs

    def judge2(jp):
        r = j2(jp)
        if r is not None:
            flags.append((jp["b"], r, jp["mside"]))
        return r

    ls.md.verdict_pop, md._judge2 = pop, judge2
    lv = [0, 0, 0, 0]
    uio = 0

    async def run_for(n, at=None):
        for c in range(n):
            if at and c in at:
                at[c]()
            ops = [("vf",)] if ls.md.ref.fifo_v else []
            await ls.tick(ui=sum(b << (4 + i) for i, b in enumerate(lv)), uio=uio, ops=ops)

    def flip(ch):
        return lambda: lv.__setitem__(ch, lv[ch] ^ 1)

    await ls.tick(ops=[("run",)])
    await run_check(ls, 0)
    assert md.state == "running"
    t2 = 60  # run 1: CH2 rises here
    await run_for(t2 + 17300 + 200, {50: flip(1), t2: flip(2), 100: flip(3), t2 + 9000: flip(2), 12100: flip(3),
                                       t2 + 17300: flip(0), t2 + 17330: flip(0)})
    assert ls.md.ref.state == "running"
    n1 = len(words)
    # run 2: HALT, CH1 -> uio_in[0] (low: the mux makes CH1 fall), uio_in[0] rises, RUN; CH3 (low since
    # run 1) rises during the RUN check, 20 cycles before the start; CH0 rises 20 cycles after it
    await ls.tick(ops=[("halt", 0)])
    await ls.tick()
    glob2 = refasm.global_image(mux=[0, 1, 0, 0])
    await ls.tick(ops=[("gw", 6, glob2[6])])
    await ls.tick(ops=[("gcrc", refasm.crc16(glob2))])
    await run_for(40)
    uio = 1
    await run_for(30)
    await ls.tick(ops=[("run",)])
    check = 8 + refasm.image_words(0)
    await run_for(check - 20, {check - 21: flip(3)})
    while ls.md.ref.state != "running":
        await run_for(1)
    await run_for(200, {20: flip(0), 50: flip(0)})
    run1, raws = parse(words[:n1])
    run2, _ = parse(words[n1:])
    await ls.tick(ops=[("latch", 0)])
    await ls.tick(read_shadow=True)
    await ls.tick(ops=[("latch", 1)])
    await ls.tick(read_shadow=True)

    def v(h):
        return (["INDET", "PASS", "VIOL"][h >> 14], h >> 4 & 15, h >> 13 & 1, h >> 12 & 1)

    dut._log.info("M: run 1 %s raws %s; run 2 %s; flag JUDGEs %s", [v(h) for h in run1], raws,
                  [v(h) for h in run2], flags)
    r1 = [v(h) for h in run1]
    # run 1: one event (CH2's rise to its fall: X stale, so FX)
    assert r1[:8] == [("PASS", 0, 0, 0), ("VIOL", 1, 0, 0), ("VIOL", 0, 0, 0), ("PASS", 1, 0, 0),
                      ("INDET", 0, 1, 0), ("PASS", 0, 0, 0), ("VIOL", 1, 0, 0), ("PASS", 0, 0, 0)], r1
    assert raws[:2] == [8192, 0x10000 - 8192], raws
    assert flags[:4] == [(3, (1, 0), 1), (2, (1, 0), 1), (3, (1, 0), 1), (2, (0, 1), 0)], flags
    r2 = [v(h) for h in run2]
    assert r2[0] == ("INDET", 0, 1, 0) and r2[1] == ("INDET", 1, 1, 0), r2  # CH1's rise not SEEN: FX
    assert flags[4:8] == [(3, (0, 1), 1), (2, (0, 0), 0), (3, (0, 1), 1), (2, (0, 1), 0)], flags
    assert r2[-1] == ("INDET", 0, 1, 0), r2  # CH2's old rise, not SEEN: no M answer for a reported JUDGE
    st = ls.md.ref.stats
    assert st[0][3] is None and st[1][3] is None, st  # min / max skip the one-sided verdicts
    # M1 at the start cycle: RUN again with a CH2 edge at offsets around the start
    hit = 0
    for k in range(12):  # (CH2 toggles once per RUN: each offset with a rise and with a fall)
        await ls.tick(ops=[("halt", 0)])
        await ls.tick()
        await ls.tick(ops=[("run",)])
        c, t0 = 1, None
        while ls.md.ref.state != "running":
            if c == check - 6 + k // 2:
                flip(2)()
            t0 = ls.md.now
            await run_for(1)
            c += 1
        e = lv[2] ^ 1  # the edge: 0 rise, 1 fall
        ed = ls.md.ref.edge
        hit += ed.ts[2][e] == (t0 & 0xFFFF) and ed.seen[2][e]
        await run_for(60, {20: flip(0), 40: flip(0)})
    assert hit == 2, hit  # a rise and a fall, each latched in the start cycle


@cocotb.test()
async def lockstep_f_taint_old_young_and_open(dut):
    """Slice 7 (ISA v1 F, the short-level taint) in lockstep, directed at what the I2C traffic reaches
    rarely, with SHORT = 10 on CH0 and 5 on CH1-CH3 (written straight into the image's configuration
    words P + 37 / 38; the test assembler leaves them 0). CH1 pulses high for 3 cycles (its rise and fall
    are tainted), CH2 rises cleanly; both are old (more than Q = 16,384 cycles) when CH3 rises (clean,
    young) and, 400 cycles later, CH0 rises: the trigger. Right after the capture, X = CH3's rise and
    Y = CH0's rise: the level after the trigger is still open and not yet longer than SHORT, so Y is
    tainted (FY). X = CH2's old clean rise, Y = CH3's young rise: the one-sided M answer. X = CH1's old
    TAINTED rise: no M answer, X flagged (a reported JUDGE and a flag JUDGE alike). Then the first pair
    again, the trigger's level now longer than SHORT: clean, an exact answer. AGE, the short bits and both
    tags' taint are compared every cycle; the taint of X and Y at each JUDGE is checked against the plan."""
    rng = random.Random(88)
    ls = Lockstep(dut, rng)
    await ls.reset()
    src = """
.bound 0, min, 10us
.bound 1, max, 10us
.bound 2, min, 50          ; J (cycles)
        trig CH0, rise
loop:   tmon 1023, x16
        waits
        jt   loop
        tsget X, 3, rise   ; CH3's young rise to the trigger, read at once: Y's level still open and short
        tsget Y, 0, rise
        judge 1
        tsget X, 2, rise   ; CH2's old clean rise to CH3's young rise: the one-sided answer
        tsget Y, 3, rise
        judge 0
        tsget X, 1, rise   ; CH1's old rise, tainted by its 3-cycle pulse: flagged
        judge 0
        judge 2, flag
        tsget X, 3, rise   ; the trigger again: its level is now longer than SHORT, clean
        tsget Y, 0, rise
        judge 1
        rel
        jmp  loop
"""
    a = refasm.Assembler(60e6)
    img = a.image(a.assemble(src))
    p = refasm.image_words(0) - 39
    assert len(img) == p + 39, (len(img), p)
    img[p + 37] = (5 << 6) | 10  # {SHORT1, SHORT0}
    img[p + 38] = (5 << 6) | 5  # {SHORT3, SHORT2}
    await ls.load(refasm.global_image(), img)
    md = ls.md.ref
    seen = []
    j0 = md._judge

    def judge(f):  # the taint of X and Y as this JUDGE issues (the model's; the RTL's is compared every cycle)
        seen.append((f["b"], md._tainted(md.tag["X"]), md._tainted(md.tag["Y"])))
        return j0(f)

    md._judge = judge
    lv = [0, 0, 0, 0]

    async def run_for(n, at=None):
        for c in range(n):
            if at and c in at:
                at[c]()
            ops = [("vf",)] if ls.md.ref.fifo_v else []
            await ls.tick(ui=sum(b << (4 + i) for i, b in enumerate(lv)), ops=ops)

    def flip(ch):
        return lambda: lv.__setitem__(ch, lv[ch] ^ 1)

    await ls.tick(ops=[("run",)])
    await run_check(ls, 0)
    assert md.state == "running" and md.short == [10, 5, 5, 5], md.short
    t3 = 17460  # CH3 rises here, the trigger 400 cycles later
    await run_for(t3 + 400 + 300, {50: flip(1), 53: flip(1), 60: flip(2), t3: flip(3), t3 + 400: flip(0)})
    assert md.state == "running"
    dut._log.info("F: taint at each JUDGE (bound, X, Y): %s", seen)
    assert seen[:5] == [(1, 0, 1), (0, 0, 0), (0, 1, 0), (2, 1, 0), (1, 0, 0)], seen


@cocotb.test()
async def lockstep_w_windows_before_after_and_queued(dut):
    """Slice 8 (ISA v1 W, close-edge windows) in lockstep, with TWIN written straight into the image's
    configuration words (the test assembler leaves them 0): CH0 rise 6 / fall 2, CH1 rise 8 / fall 4,
    CH2 3 / 3, CH3 0 / 0. The trigger is CH0's rise. Directed part: one CH1 edge per event at an offset
    from the trigger of -9 .. +10 cycles; the expected flag W is computed HERE from the spec's rule (before
    the trigger: 2 .. TWIN[CH0][rise] cycles; after it: 2 .. TWIN[CH1][that edge's direction]; 0-1 apart:
    ORD, not W) and checked when every window has closed; the trigger's own channel never counts (a CH0
    fall 2 cycles after the trigger, inside TWIN[CH0][fall]). Random part: CH1-CH3 edges around triggers
    that come close together, so that a second snapshot is queued (q1) and the released head after REL
    are marked too. And a stale edge never counts on the before side: a CH1 edge 65,539 cycles before the
    trigger looks 3 cycles old through the 16-bit wrap. The head's W is compared with the model every cycle and the program branches on it
    (`jw`), so the pc checks the branch reads the same W."""
    rng = random.Random(99)
    ls = Lockstep(dut, rng)
    await ls.reset()
    src = """
        trig CH0, rise
loop:   tmon 1023, x16
        waits
        jt   loop
        tmon 30            ; let every window close (TWIN <= 8 here)
        waitp 0, 1         ; (input 0 stays low: this times out)
        jw   isw
        rel
        jmp  loop
isw:    rel
        jmp  loop
"""
    a = refasm.Assembler(60e6)
    img = a.image(a.assemble(src))
    p = refasm.image_words(0) - 39
    twin = [(6, 2), (8, 4), (3, 3), (0, 0)]  # (rise, fall) per channel
    for ch, (wr, wf) in enumerate(twin):
        img[p + 33 + ch] = (wf << 6) | wr
    await ls.load(refasm.global_image(), img)
    md = ls.md.ref
    lv = [0, 0, 0, 0]

    async def run_for(n, at=None):
        for c in range(n):
            for f in (at or {}).get(c, ()):
                f()
            await ls.tick(ui=sum(b << (4 + i) for i, b in enumerate(lv)))

    def flip(ch):
        return lambda: lv.__setitem__(ch, lv[ch] ^ 1)

    await ls.tick(ops=[("run",)])
    await run_check(ls, 0)
    assert md.state == "running" and md.twin == [list(t) for t in twin], md.twin
    got, want = [], []
    T = 20  # the trigger's cycle inside each 200-cycle event
    for o in list(range(-9, 11)) + ["own"]:
        at = {T: [flip(0)]}  # CH0 rises: the trigger
        if o == "own":
            at[T + 2] = [flip(0)]  # CH0 falls 2 cycles later: the trigger's own channel never counts
            want.append(0)
        else:
            at[T + 60] = [flip(0)]  # (CH0 falls long after every window)
            rise = lv[1] == 0  # this CH1 edge's direction
            at.setdefault(T + o, []).append(flip(1))
            win = twin[0][0] if o < 0 else twin[1][0 if rise else 1]  # before: the trigger's window
            want.append(int(2 <= abs(o) <= win))
        await run_for(T + 26, {k: v for k, v in at.items() if k < T + 26})
        got.append(md._close())  # every window has closed: W is final
        await run_for(200 - T - 26, {k - T - 26: v for k, v in at.items() if k >= T + 26})
    # a stale edge never counts: CH1's edge 65,539 cycles before the trigger reads as 3 cycles old
    # through the 16-bit timestamp's wrap, inside TWIN[CH0][rise] = 6, but it is stale
    at = {0: [flip(1)], 65539: [flip(0)]}
    await run_for(65539 + 26, at)
    got.append(md._close())
    want.append(0)
    await run_for(150, {34: [flip(0)]})
    dut._log.info("W directed: got %s want %s", got, want)
    assert got == want, (got, want)
    # random part: triggers 4-15 cycles apart (q1 queued), other channels' edges around them
    for ev in range(30):
        at = {}
        t = 10
        for k in range(rng.choice([1, 2, 2, 3])):
            at.setdefault(t, []).append(flip(0))
            at.setdefault(t + 2, []).append(flip(0))
            t += rng.randint(4, 15)
        for _ in range(rng.randint(1, 4)):
            at.setdefault(rng.randint(0, t + 12), []).append(flip(rng.choice([1, 2, 3])))
        await run_for(t + 150, at)
    assert md.state == "running"


@cocotb.test()
async def lockstep_t_tnow_long_side_liveness_and_live_stale(dut):
    """Slice 9 (ISA v1 T, `tnow`) in lockstep. The trigger is CH0's fall; X = that fall; the program waits 150
    cycles (or until CH0 rises: `waitp` on input 12, CH0's level), then `tnow Y` and judges max 100 / min 100
    cycles; while CH0 is still low it waits up to 16,368 more cycles and judges again. Lows of 50 and 120
    cycles have ended before the TNOW: X is no longer its channel's latest edge, so both JUDGEs are CAN'T
    TELL (FX), the liveness check. A low of 300 cycles is still going on: max VIOLATION / min PASS, m = NOW
    - X exact (the raw slot). A low of 17,000 cycles: the same at the first TNOW, and at the second X's
    register has gone stale (its LIVE stale bit, review 9 F1): m = +8,192, one-sided. Never a max PASS or a
    min VIOLATION. The 300-cycle low comes after a 17,000-cycle idle, so the rise register is stale while X
    (the fall) is fresh: the live stale bit must be X's own kind's. Each event starts poisoned (DESYNC at
    the end of the previous one) and runs `tnow` then RESYNC first: `tnow` is not a read of the snapshot,
    so that RESYNC leaves the poison (the poison is compared every cycle). The NOW tags are compared every
    cycle, the verdicts here."""
    rng = random.Random(111)
    ls = Lockstep(dut, rng)
    await ls.reset()
    src = """
.bound 0, max, 100
.bound 1, min, 100
        trig CH0, fall
loop:   tmon 1023, x16
        waits
        jt   loop
        tnow Y             ; not a read of the snapshot: this RESYNC must not clear the poison
        resync
        tsget X, 0, fall
        resync             ; (the snapshot read: clears the poison)
        tmon 150
        waitp 12, 1        ; CH0 back high ends the wait early
        tnow Y
        judge 0, raw
        judge 1
        tmon 1023, x16
        waitp 12, 1
        jnt  done          ; CH0 rose: no second TNOW
        tnow Y
        judge 0, raw
        judge 1
done:   desync             ; poisoned again: the next event's first RESYNC must leave it so
        rel
        jmp  loop
"""
    a = refasm.Assembler(60e6)
    img = a.image(a.assemble(src))
    lv = [1, 0, 0, 0]  # CH0 idles high
    ls.ui = 1 << 4
    await ls.load(refasm.global_image(), img)
    md = ls.md.ref
    words = []
    pop0 = ls.md.verdict_pop

    def pop():
        v = pop0()
        words.append(v)
        return v

    ls.md.verdict_pop = pop

    async def run_for(n, at=None):
        for c in range(n):
            for f in (at or {}).get(c, ()):
                f()
            ops = [("vf",)] if ls.md.ref.fifo_v else []
            await ls.tick(ui=sum(b << (4 + i) for i, b in enumerate(lv)), ops=ops)

    def flip(ch):
        return lambda: lv.__setitem__(ch, lv[ch] ^ 1)

    await ls.tick(ops=[("run",)])
    await run_check(ls, 0)
    assert md.state == "running"
    for low in (50, 120, 300, 17000):
        if low == 300:  # a long idle first: CH0's rise register is stale while its fall (X) is fresh
            await run_for(17000)
        await run_for(low + 400, {10: [flip(0)], 10 + low: [flip(0)]})
    hs, raws, k = [], [], 0
    while k < len(words):
        if words[k] is None:
            k += 1
            continue
        hs.append(words[k])
        if words[k] >> 8 & 1:
            raws.append(words[k + 1])
            k += 1
        k += 1
    v = [(["INDET", "PASS", "VIOL"][h >> 14], h >> 4 & 15, h >> 13 & 1) for h in hs]
    dut._log.info("T: verdicts %s raws %s", v, raws)
    assert v == [("INDET", 0, 1), ("INDET", 1, 1), ("INDET", 0, 1), ("INDET", 1, 1),
                 ("VIOL", 0, 0), ("PASS", 1, 0), ("VIOL", 0, 0), ("PASS", 1, 0), ("VIOL", 0, 0), ("PASS", 1, 0)], v
    assert 150 <= raws[2] < 170 and 150 <= raws[3] < 170 and raws[4] == 8192, raws


@cocotb.test()
async def lockstep_stats_16_bounds_and_g_pulse(dut):
    """Slice 10 (ISA v1 stats, G) in lockstep. The program judges CH1's rise to the trigger (CH0's rise)
    against all 16 bounds, half of them first while poisoned (a DESYNC before the first JUDGEs of an event:
    those count in the poisoned counter only), with limits that give PASS, VIOLATION and CAN'T TELL; then
    the host latches every slot and reads all 6 shadow words (compared with the model: pass, viol, indet,
    min, max (bounds 0-3 only), poisoned), clears a few and reads again. Bounds 4-15 judge the mirrored
    pair (m = -gap), so a min / max wrongly kept for them would change bounds 0-3's. The G pulse is enabled on
    uo pin 10 (length 5), then VIOLATION-only on uio pin 2 (length 16): the pads are compared every
    cycle, and the pulse must be seen. Last, an enabled G whose pin is NOT configured for it (owner 1):
    the RUN check refuses the image."""
    rng = random.Random(1010)
    ls = Lockstep(dut, rng)
    await ls.reset()
    bounds = "".join(f".bound {b}, {'min' if b % 2 else 'max'}, {(20, 300, 40)[b % 3]}\n" for b in range(16))
    src = bounds + """
        trig CH0, rise
loop:   tmon 1023, x16
        waits
        jt   loop
        tsget X, 1, rise
        resync
        tsget Y, 0, rise
        desync             ; poisoned: the next 8 JUDGEs count as poisoned
""" + "".join(f"        judge {b}\n" for b in range(8)) + """        resync
""" + "".join(f"        judge {b}\n" for b in range(4)) + """        tsget X, 0, rise   ; the mirror for bounds 4-15: m = -gap, so a min / max kept for
        tsget Y, 1, rise   ; them (they have none) would show in bounds 0-3's
""" + "".join(f"        judge {b}\n" for b in range(4, 16)) + """        rel
        jmp  loop
"""
    a = refasm.Assembler(60e6)
    img = a.image(a.assemble(src))
    md = ls.md.ref
    lv = [0, 0, 0, 0]
    seen_g = [0]

    async def run_for(n, at=None):
        for c in range(n):
            for f in (at or {}).get(c, ()):
                f()
            ops = [("vf",)] if ls.md.ref.fifo_v else []
            await ls.tick(ui=sum(b << (4 + i) for i, b in enumerate(lv)), ops=ops)
            seen_g[0] += md.g_left > 0

    def flip(ch):
        return lambda: lv.__setitem__(ch, lv[ch] ^ 1)

    async def read_all():
        for slot in range(16):
            await ls.tick(ops=[("latch", slot)])
            await ls.tick(read_shadow=True)

    for g, pins in (((10, 5, False), {10: (3, 1)}), ((2, 16, True), {2: (3, 1)})):
        await halt_all(ls)
        await ls.load(refasm.global_image(pins, g=g), img)
        await ls.tick(ops=[("run",)])
        await run_check(ls, 0)
        assert md.state == "running", md.state
        for k, gap in enumerate((30, 120, 250, 400, 30, 600)):  # CH1 rises `gap` cycles before CH0
            await run_for(gap + 300, {10: [flip(1)], 10 + gap: [flip(0)], 40 + gap: [flip(0)], 60 + gap: [flip(1)]})
        await read_all()
        st = [list(x) for x in md.stats]  # (before the clears)
        for slot in (0, 5, 15):
            await ls.tick(ops=[("sclear", slot)])
        await read_all()
        assert all(md.stats[b][k] in (0, None) for b in (0, 5, 15) for k in range(6)), md.stats
    assert seen_g[0] > 20, seen_g
    assert all(st[b][5] > 0 for b in range(8)) and all(sum(st[b][:3]) > 0 for b in range(16)), st
    # an enabled pulse on a pin that is not configured for it: the RUN check refuses
    await halt_all(ls)
    await ls.load(refasm.global_image({10: (1, 1)}, g=(10, 5, False)), img)
    await ls.tick(ops=[("run",)])
    for _ in range(8 + refasm.image_words(0) + 40):  # (the whole check: 559 cycles at 512 words)
        await ls.tick()
        if md.state != "check":
            break
    assert md.state == "halted" and md.crc_fail, (md.state, md.crc_fail)


@cocotb.test()
async def lockstep_player_alongside_referee(dut):
    """The Player's referee instructions while the Referee judges. The Referee runs the
    section 5.3 referee (firmware/engine/i2c_setup_referee.s) on a synthetic bus; the
    Player runs random P-word programs in which half the words are TRIG, REL, TSGET,
    JUDGE or WAITS. RTL == model every cycle for both engines: the Player's TRIG must not
    arm anything, its WAITS ends only by its timeout, its TSGET writes 0, its JUDGE
    neither reaches the Referee's VERDICT FIFO and stats nor sets anything, and its RUN
    (it is re-run often) must not clear edge_ts's `missed` under the running Referee.
    The Player's pc must reach words 64..P-1 and wrap from P-1 to 0."""
    rng = random.Random(31)
    ls = Lockstep(dut, rng)
    await ls.reset()
    a = refasm.Assembler(60e6)
    ref_img = a.image(a.assemble((ROOT / "firmware" / "engine" / "i2c_setup_referee.s").read_text()))
    pins, _ = random_config(rng)
    glob = refasm.global_image(pins)
    await ls.load(glob, ref_img, e=0)
    await ls.tick(ops=[("run", 0)])
    await run_check(ls, 0)
    assert ls.md.ref.state == "running"
    sda = scl = 0
    wraps = waits_to = player_runs = 0
    for rnd in range(12):
        img = random_image(rng, pins, 1, referee_heavy=True)
        # words 64..P-1 straight-line (no jump, branch, loop or halt) and an occasional
        # jump to 63, so the pc runs through the top banks and wraps from P-1 to 0
        ctl = {T.INSTR[m]["opcode"] for m in ("jmp", "br", "loop", "halt")}
        for w in range(64, refasm.program_words(1)):
            if img[w] >> 11 in ctl:
                img[w] = 0  # nop
        for w in rng.sample(range(0, 63), 3):
            img[w] = refasm.encode_word("jmp", {"a": 63})
        if ls.md.eng[1].state != "halted":
            await ls.tick(ops=[("halt", 1)])
        await ls.load(None, img, e=1)
        await ls.tick(ops=[("run", 1)])
        for c in range(700 + 2 * refasm.program_words(1)):
            # the bus: SDA moves, then SCL rises 1..20 cycles later (ORD, PASS, VIOLATION)
            ph = c % 50
            if ph == 0:
                sda ^= 1
            if ph == rng.choice([1, 3, 8, 20]):
                scl = 1
            if ph == 35:
                scl = 0
            p1 = ls.md.eng[1]
            before = (p1.state, p1.pc)
            ops = [("in", rng.randrange(256), 1)] if rng.random() < 0.05 else []
            await ls.tick(ui=(sda << 4) | (scl << 5) | rng.randrange(16), ops=ops)
            if before[0] == "running" and before[1] == p1.words - 1 and p1.pc == 0:
                wraps += 1
            if before[0] == "running" and p1.state == "running" and T.OPCODES.get(p1.img[before[1]] >> 11) == "waits" \
                    and p1.pc != before[1]:
                waits_to += 1
                assert p1.T == 1, "a Player WAITS can only end by its timeout"
        player_runs += ls.md.eng[1].ran
    st = ls.md.ref.stats[0]
    hi = sorted(p for p in ls.player_pcs if p >= 64)
    dut._log.info("player alongside referee: Referee %d PASS / %d VIOL / %d INDET, LOST %d; Player: %d pcs >= 64, "
                  "%d wraps P-1 -> 0, %d WAITS timeouts", st[0], st[1], st[2], ls.md.ref.lost, len(hi), wraps, waits_to)
    assert ls.md.ref.state == "running", "the Referee kept running"
    assert st[0] > 0 and st[1] > 0 and st[2] > 0, "the Referee judged the bus (all three verdicts)"
    assert len(hi) >= (refasm.program_words(1) - 64) // 2 and wraps > 0 and waits_to > 0, "the Player ran words 64.., wrapped and timed out WAITS"


# -----------------------------------------------------------------------------
# RTL v1 slice 11: separate shift registers (A), the Player's CRC / parity unit (C2)
# -----------------------------------------------------------------------------

SHIFT_CRC = ("sho", "shi", "crcp", "bsc", "pull", "push", "cmp", "ldsr")


@cocotb.test()
async def lockstep_shift_and_crc_random_programs(dut):
    """Random programs on both engines in which most words are the shift / CRC instructions with
    every field random (sm = 2 and 3 and the `st` field, the dropped bit stuffing's, included: they
    act as data / do nothing), with many branches on Z and U. RTL == model every cycle: SRO, SRI, L,
    POLY, the tap, inv and Z are compared in every cycle (compare()). Mostly straight-line code, so
    that many words run; the counts below make sure the interesting cases were reached."""
    rng = random.Random(1111)
    ls = Lockstep(dut, rng)
    await ls.reset()
    decode = refmodel.model_v1.decode_word
    seen = dict.fromkeys(("z_taken", "z_not", "L_to_0", "crc_bit", "fed_sho", "fed_shi", "ones", "ref_apart", "ref_crc_ops"), 0)
    for _ in range(int(os.environ.get("SEEDS", "25")) // 2 + 1):
        pins, mux = random_config(rng)
        await halt_all(ls)
        for e in (0, 1):
            a = refasm.Assembler(None, e)
            prog = []
            while len(prog) < a.words_max:
                r = rng.random()
                if r < 0.72:
                    m = rng.choice(SHIFT_CRC)
                    v = {f: rng.randrange(1 << (T.FIELDS[f][0] - T.FIELDS[f][1] + 1)) for f, _ in T.INSTR[m]["operands"]}
                    if m == "sho" and rng.random() < 0.5:
                        v["sm"] = 0
                    if m == "crcp" and rng.random() < 0.6:  # short polynomials: L returns to 0 often
                        v["imm"] = 0x80 if v["hi"] else 0
                    prog.append(refasm.encode_word(m, v))
                elif r < 0.92:  # a branch on Z, !Z, U, !U, C or E a few words ahead, in its own page
                    tgt = min(len(prog) + rng.randint(1, 4), len(prog) | 127, a.words_max - 1)
                    prog.append(refasm.encode_word("br", {"c": rng.choice([8, 8, 9, 9, 10, 11, 2, 4]), "pa": tgt & 127}))
                else:
                    prog.append(random_word(rng, words=a.words_max) if rng.random() < 0.2 else 0)
            img = a.image(prog)
            img[refasm.claims_addr(e)] &= sum(1 << p for p, (o, mode) in pins.items() if o == e + 1 and (p < 8 or mode == 1))
            await ls.load(refasm.global_image(pins, mux) if e == 0 else None, img, e=e)
        for e in (0, 1):
            await ls.tick(ops=[("run", e)])
            await run_check(ls, e)
        rf, pl = ls.md.eng
        for _ in range(700):
            L0, tap, (m, f) = pl.L, pl.tap, decode(pl.img[pl.pc])
            runs = pl.state == "running" and not pl.wd_stall
            if rf.state == "running":
                seen["ref_apart"] += rf.SRO != rf.SRI
                seen["ref_crc_ops"] += decode(rf.img[rf.pc])[0] in ("crcp", "bsc")
            r, e = rng.random(), rng.randrange(2)
            await ls.tick(rng.randrange(256), rng.randrange(256),
                          [("in", rng.randrange(256), e)] if r < 0.15 else [("out", e)] if r < 0.4 else [])
            if runs and m == "br" and f["c"] >> 1 == 4:
                seen["z_taken" if (L0 == 0) ^ (f["c"] & 1) else "z_not"] += 1
            if runs and m in ("sho", "shi"):
                seen["L_to_0"] += L0 != 0 and pl.L == 0
                seen["crc_bit"] += m == "sho" and f["sm"] == 1
                seen["fed_sho"] += m == "sho" and f["sm"] != 1 and tap == 1
                seen["fed_shi"] += m == "shi" and tap == 2
            seen["ones"] += runs and m == "bsc" and f["init"] == 2
    dut._log.info("shift / CRC random programs: %s", seen)
    assert min(seen.values()) >= 10, f"a case was hardly reached: {seen}"


async def run_player(ls, src, pins, e=1):
    """Assemble src for engine e (tools/refasm.py), load it with the pins {pin: mode}, RUN it, and tick
    through the RUN check. ls.out[e] then collects every byte popped from engine e's OUT."""
    await halt_all(ls)
    a = refasm.Assembler(60e6, e)
    await ls.load(refasm.global_image({p: (e + 1, m) for p, m in pins.items()}), a.image(a.assemble(src)), e=e)
    await ls.tick(ops=[("run", e)])
    await run_check(ls, e)
    assert ls.md.eng[e].state == "running"


def collect_out(ls):
    """ls.out = [bytes popped from engine 0's OUT, from engine 1's] (tick checks them against the RTL)."""
    ls.out, pop0 = [[], []], ls.md.out_pop

    def pop(e=0):
        b = pop0(e)
        ls.out[e].append(b)
        return b

    ls.md.out_pop = pop


def crc_by_division(bits, width, poly, init):
    """The CRC of `bits` (in the order sent), by polynomial long division on integers: an oracle that
    shares nothing with the chip's shift register or the model. The message times x^width, plus the
    initial value times x^len(bits), modulo the generator x^width + poly."""
    n = len(bits)
    v = int("".join(map(str, bits)), 2) << width
    v ^= init << n
    for k in range(n + width - 1, width - 1, -1):
        if v >> k & 1:
            v ^= (1 << width | poly) << (k - width)
    return v


# name: (width, polynomial, initial value, sent inverted, data LSB first, published check value for "123456789")
CRCS = {
    "CRC-15/CAN": (15, 0x4599, 0, 0, 0, 0x059E),
    "CRC-16/CCITT-FALSE": (16, 0x1021, 0xFFFF, 0, 0, 0x29B1),
    "CRC-16/XMODEM": (16, 0x1021, 0, 0, 0, 0x31C3),
    "CRC-16/USB": (16, 0x8005, 0xFFFF, 1, 1, 0xB4C8),
    "CRC-5/USB": (5, 0x05, 0x1F, 1, 1, 0x19),
    "CRC-8/SMBUS": (8, 0x07, 0, 0, 0, 0xF4),
    "even parity": (1, 1, 0, 0, 1, None),
    "odd parity": (1, 1, 0, 1, 1, None),
}


def crc_frame(data, spec):
    """(data bits, CRC field) as they go on the wire, the CRC by division, its top bit first."""
    width, poly, init, inv, lsb, _ = spec
    bits = [b >> (k if lsb else 7 - k) & 1 for b in data for k in range(8)]
    v = crc_by_division(bits, width, poly, init) ^ (((1 << width) - 1) if inv else 0)
    return bits, [v >> k & 1 for k in range(width - 1, -1, -1)]


@cocotb.test()
async def lockstep_crc_against_long_division(dut):
    """ISA v1 C2 against an independent CRC (crc_by_division, itself checked on the published check
    values): CRC-15/CAN, three CRC-16s, CRC-5/USB, CRC-8 and both parities, which between them use
    the zeros and ones init, `inv`, MSB- and LSB-first data, and narrow and 16-bit polynomials.
      TX: the Player sends 3 random bytes, then its CRC register (`sho 0, crc`; `inv` set only for an
          inverted CRC's field). The pad, sampled in mid-bit, carries the data and the divided CRC.
      RX: the Player samples 3 bytes and the CRC from input 1 (with `inv` for an inverted field) and
          branches on Z: 1 for a good frame, 0 for the same frame with one bit flipped (two random
          positions per CRC, one frame each).
    (And RTL == model in every cycle.)"""
    rng = random.Random(15)
    for name, spec in CRCS.items():  # the oracle itself, on the published values
        if spec[5] is not None:
            f = crc_frame(b"123456789", spec)[1]
            assert int("".join(map(str, f[::-1] if spec[4] else f)), 2) == spec[5], f"{name}: the oracle is wrong"
    ls = Lockstep(dut, rng)
    await ls.reset()
    collect_out(ls)
    good = bad = 0
    for name, spec in CRCS.items():
        width, poly, init, inv, lsb, _ = spec
        left, msb, kind = poly << (16 - width), "" if lsb else ", msb", "ones" if init else "zeros"
        head = f"        crcp {left >> 8}, hi\n        crcp {left & 0xFF}\n"
        flip = "        bsc  {}, keep, inv\n" if inv else ""
        data = [rng.randrange(256) for _ in range(3)]
        bits, field = crc_frame(data, spec)
        # TX: pin 0 high (a halt keeps the last level), falls (the sync), then one bit every 16 cycles
        await run_player(ls, "        set  0, 1\n" + head + "wait:   pull" + ("" if lsb else " hi") + f"""
        je   wait
        bsc  sho, {kind}
        mark
        set  0, 0
        waitd 16
        ldrc 2
byte:
""" + f"        sho  0{msb}\n        waitd 16\n" * 8 + f"        pull{'' if lsb else ' hi'}\n        loop byte\n"
                         + flip.format("sho") + f"        ldrc {width - 1}\ncrc:    sho  0, crc\n        waitd 16\n        loop crc\n        halt\n",
                         {0: 1})
        for b in data:
            await ls.tick(ops=[("in", b, 1)])
        pad = []
        while ls.md.eng[1].state == "running" and len(pad) < 2000:
            await ls.tick()
            pad.append(int(dut.uio_out.value) & 1)  # (the RTL's pad)
        fall = pad.index(0)
        wire = [pad[fall + 16 + 6 + 16 * k] for k in range(24 + width)]
        assert wire == bits + field, f"{name}: the pad carried {wire}, want {bits} + {field}"
        # RX: a start (line low for 16 cycles), then one bit every 16 cycles; 0xAA if Z, else 0x55
        ls.uio = 2
        await run_player(ls, head + f"""
idle:   tmon 1023, x16
        waitp 1, 1
        waitp 1, 0
        jt   idle
        mark
        waitd 24
        bsc  shi, {kind}
        ldrc 23
bit:    shi  1{msb}
        waitd 16
        loop bit
""" + flip.format("shi") + f"""        ldrc {width - 1}
crc:    shi  1
        waitd 16
        loop crc
        jz   ok
        ldsr 0x55
        push o
        jmp  idle
ok:     ldsr 0xAA
        push o
        jmp  idle
""", {})
        n = 24 + width
        for flipped in [None, rng.randrange(24), rng.randrange(24, n), None]:
            frame = [b ^ (k == flipped) for k, b in enumerate(bits + field)]
            ls.out[1].clear()
            for b in [0] + frame + [1, 1, 1]:
                for _ in range(16):
                    await ls.tick(uio=b << 1, ops=[("out", 1)])
            want = [0xAA if flipped is None else 0x55]
            assert ls.out[1] == want, f"{name}: flipped bit {flipped}: OUT {ls.out[1]}, want {want}"
            good, bad = good + (flipped is None), bad + (flipped is not None)
    dut._log.info("CRC: %d kinds sent and received; %d good frames accepted, %d corrupted ones refused", len(CRCS), good, bad)


@cocotb.test()
async def lockstep_uart_8e1_tx_and_rx(dut):
    """spike/firmware/uart_tx_8e1.s and uart_rx_8e1.s as written (only BIT changed: 32 cycles) on the
    Player. TX: the pad decoded in mid-bit by this test: start, 8 data bits, a parity bit that makes
    the number of 1s even, stop. RX: frames made by this test: good ones, a wrong parity, a low stop
    bit; the program must answer each byte and its status (00 / 01 / 02)."""
    rng, bit = random.Random(81), 32
    ls = Lockstep(dut, rng)
    await ls.reset()
    collect_out(ls)
    fw = ROOT / "spike" / "firmware"
    ls.ui, ls.uio = 0, 2  # CTS low, the RX line idle
    await run_player(ls, (fw / "uart_tx_8e1.s").read_text().replace(".equ BIT 1s/115200", f".equ BIT {bit}"), {0: 1})
    data = [0x00, 0xFF, 0x01, 0xA5] + [rng.randrange(256) for _ in range(4)]
    pad, feed = [], list(data)
    for c in range(len(data) * 11 * bit + 1500):  # (an idle program polls IN every 600 cycles)
        room = len(ls.md.eng[1].fifo_in) < 4
        await ls.tick(ops=[("in", feed.pop(0), 1)] if feed and room else [])
        pad.append(int(dut.uio_out.value) & 1)
    got, k = [], 0
    while 0 in pad[k:]:
        k = pad.index(0, k)  # a start bit's falling edge
        b = [pad[k + bit // 2 + bit * i] for i in range(11)]
        assert b[0] == 0 and b[10] == 1 and sum(b[1:10]) % 2 == 0, f"frame {len(got)}: {b}"
        got.append(sum(x << i for i, x in enumerate(b[1:9])))
        k += bit // 2 + bit * 10
    assert got == data, f"TX: {got} != {data}"
    await run_player(ls, (fw / "uart_rx_8e1.s").read_text().replace("1s/115200", str(bit)), {})
    ls.out[1].clear()
    want = []
    for n in range(14):
        d, err = data[n % 8], (0, 0, 1, 0, 2, 0, 1)[n % 7]
        bits = [d >> i & 1 for i in range(8)]
        frame = [0, *bits, (sum(bits) & 1) ^ (err == 1), err != 2, 1, 1]
        for b in frame:
            for _ in range(bit):
                await ls.tick(uio=int(b) << 1, ops=[("out", 1)])
        want += [d, err]
    for _ in range(50):
        await ls.tick(ops=[("out", 1)])
    assert ls.out[1] == want, f"RX: {ls.out[1]} != {want}"


@cocotb.test()
async def lockstep_spi_full_duplex_engine_to_engine(dut):
    """ISA v1 A on both engines at once: spike/firmware/spi_controller.s on the Referee against
    spi_target.s on the Player over the pads (uio_in = uio_out), in all four modes. Every byte goes
    out of SRO while another comes into SRI: each side must receive exactly what the other sent
    (different random data each way, two frames per mode)."""
    rng = random.Random(45)
    ls = Lockstep(dut, rng)
    await ls.reset()
    collect_out(ls)
    fw = ROOT / "spike" / "firmware"

    def prog(name, e, **equ):
        src = (fw / name).read_text()
        for k, v in equ.items():
            src, n = re.subn(rf"(?m)^\.equ {k} \S+", f".equ {k} {v}", src)
            assert n == 1, k
        a = refasm.Assembler(60e6, e)
        return a.image(a.assemble(src))

    async def wire(n, done=lambda: False):  # uio_in = the pads, one cycle later
        for _ in range(n):
            if done():
                return
            await ls.tick(uio=int(dut.uio_out.value), ops=[("out", ls.cycle & 1)])

    pins = {4: (1, 1), 5: (1, 1), 6: (1, 1), 7: (2, 1)}  # SCK, MOSI, CS: the Referee's; MISO: the Player's
    for mode in range(4):
        await halt_all(ls)
        cpol, cpha = mode >> 1, mode & 1
        ctl = prog("spi_controller.s", 0, CPOL=cpol, CPHA=cpha, HALF=12, GAP=300, POLL=20)
        tgt = prog("spi_target.s", 1, CPOL=cpol, CPHA=cpha)
        await ls.load(refasm.global_image(pins), ctl, e=0)
        await ls.load(None, tgt, e=1)
        for e in (0, 1):  # (the controller first: it must hold CS high when the target starts)
            await ls.tick(ops=[("run", e)])
            await wire(8 + refasm.image_words(e) + 20)
        for _ in range(2):
            mosi, miso = [rng.randrange(256) for _ in range(3)], [rng.randrange(256) for _ in range(3)]
            for o in ls.out:
                o.clear()
            for b in miso:
                await ls.tick(uio=int(dut.uio_out.value), ops=[("in", b, 1)])
            for b in mosi:
                await ls.tick(uio=int(dut.uio_out.value), ops=[("in", b, 0)])
            await wire(3 * 8 * 24 + 900)  # the frame, then GAP and CS high
            assert int(dut.uio_out.value) >> 6 & 1 and ls.out == [miso, mosi], (
                f"mode {mode}: controller got {ls.out[0]} (target sent {miso}), target got {ls.out[1]} (sent {mosi})")


@cocotb.test()
async def lockstep_source_flag_and_no_crc_unit_on_the_referee(dut):
    """One program on each engine, the answers written down from the spec. The `o` flag: after
    `ldsr`s into SRO and 8 samples into SRI, `push [hi][, o]` sends each of the four bytes, and `cmp`
    compares the one it names. The CRC unit: on the Player `bsc sho, zeros` makes Z 1 and `sho 0, crc`
    sends L (0 after zeros); on the Referee CRCP and BSC do nothing, Z reads 0 and `sho 0, crc` sends
    SRO's bit as data (so SRO shifts and refills with 1)."""
    ls = Lockstep(dut, random.Random(3))
    await ls.reset()
    collect_out(ls)
    src = """
        ldsr 0xC4                ; SRO = 5AC4
        ldsr 0x5A, hi
        ldrc 7
bit:    shi  1                   ; input 1 is 1, LSB first: SRI = FF00
        loop bit
        push
        push hi
        push o
        push hi, o
        waitd 200                ; (OUT holds 4: the host pops them)
        crcp 0x80, hi
        bsc  sho, zeros
        jz   z1
        ldsr 0x00                ; Z = 0: the Referee
        jmp  go
z1:     ldsr 0x01                ; Z = 1: the Player
go:     push o
        ldsr 0x0D
        sho  0, crc              ; Referee: SRO's bits 1, 0, 1, 1; Player: L's 0, 0, 0, 0
        sho  0, crc
        sho  0, crc
        sho  0, crc
        push hi, o               ; Referee: SRO = F5A0; Player: 5A0D, as it was
        push o
        cmp  0xFF, hi            ; SRI's high byte ...
        jnc  bad
        cmp  0xFF, hi, o         ; ... is not SRO's
        jc   bad
        ldsr 0x77
        cmp  0x77, o
        jnc  bad
        push o
        halt
bad:    halt
"""
    for e, (z, bits, sro) in enumerate([(0, [1, 0, 1, 1], 0xF5A0), (1, [0, 0, 0, 0], 0x5A0D)]):
        ls.uio = 2
        await halt_all(ls)
        a = refasm.Assembler(60e6, e, allow_not_built=True)  # (the Referee: what it does without the unit)
        await ls.load(refasm.global_image({0: (e + 1, 1)}), a.image(a.assemble(src)), e=e)
        ls.out[e].clear()
        await ls.tick(ops=[("run", e)])
        pads, me = [], ls.md.eng[e]
        for _ in range(refasm.image_words(e) + 400):
            sho = me.state == "running" and T.OPCODES.get(me.img[me.pc] >> 11) == "sho"
            await ls.tick(ops=[("out", e)])
            if pads and pads[-1] is None:  # (the RTL's pad, one cycle after the SHO issued)
                pads[-1] = int(dut.uio_out.value) & 1
            if sho:
                pads.append(None)
        assert me.state == "halted"
        want = [0x00, 0xFF, 0xC4, 0x5A, z, sro >> 8, sro & 0xFF, 0x77]
        assert ls.out[e] == want and pads == bits, f"engine {e}: OUT {ls.out[e]}, pads {pads}; want {want}, {bits}"


@cocotb.test()
async def lockstep_compiled_contracts_against_the_physical_oracle(dut):
    """The programs tools/contract.py makes from contracts/*.yaml, on the RTL's Referee (in lockstep),
    on the bus of test/tools/test_contract.py: real edge shapes, pad thresholds, skew, clock error and
    phase. Its oracle knows only the rules' definition: no verdict the CHIP pops is wrong, and every
    answer the certificate promises comes out of the chip. Two random waves and a directed one
    (test/tools/directed_traffic.py): together at least five promised intervals of each certain answer, and a
    CAN'T TELL, for every rule, or a listed exception (contract_shards.py). CONTRACT_SHARD=k/n runs one shard of the
    contracts (test/tools/contract_shards.py, balanced by simulated cycles; CI runs every shard in its
    own job), CONTRACT_SHARD=none none of them; unset, all of them."""
    tc = tools_test("test_contract")
    cs, dt = tools_test("contract_shards"), tools_test("directed_traffic")
    names = cs.selected(os.environ.get("CONTRACT_SHARD"))
    dut._log.info("contracts (CONTRACT_SHARD=%s): %s", os.environ.get("CONTRACT_SHARD"),
                  names or "none here: they run in the lockstep-contracts CI shards")
    if not names:
        return
    ls = Lockstep(dut, random.Random(7))
    await ls.reset()
    for name in names:
        try:
            prog, buses, _ = cs.plan(name, words=refasm.program_words(0))
        except tc.C.ContractError as e:  # a 64-word test engine
            dut._log.info("%s: %s", name, e)
            continue
        kept, unsure = {}, set()
        for bus in buses:
            wave = bus.samples()
            facts = tc.oracle(prog, bus)
            _, words, got = await referee_on_wave(ls, prog.asm, wave, range(len(wave)), raw_re=r"\bjudge (\d+)\b(?!, flag)")
            verdicts = [(v["b"], v["m"], "CANT" if v["v"] == "INDET" else v["v"], v["out"]) for v in got]
            bad = tc.wrong(prog, facts, verdicts)
            assert not bad, f"{name}: wrong verdicts {bad[:3]}"
            late, n = tc.missing(prog, bus, facts, verdicts)
            assert not late, f"{name}: promised and not given {late[:3]}"
            for key, k in n.items():
                kept[key] = kept.get(key, 0) + k
            unsure |= {b for b, _, v, _ in verdicts if v == "CANT"}
        # an exception waives one rule and one outcome, with its reason (contract_shards.EXCEPTIONS), never a contract
        waived = {(r, a) for (c, r, a), why in cs.EXCEPTIONS.items() if c == name and why.strip()}
        thin = {t: kept.get(t, 0) for t in dt.targets(prog)
                if t[1] != "BAND" and kept.get(t, 0) < dt.K and t not in waived}
        silent = [r.name for r in prog.rules if prog.idx[r.name] not in unsure and (r.name, "CANT") not in waived]
        assert not thin and not silent, f"{name}: promised and given {thin}, no CAN'T TELL for {silent}"
        dut._log.info("%s (%d words): no wrong verdict on the RTL; promised and given: %s", name, words, kept)


def _pages_source(words):
    """A program that crosses pages every way (post-tag diff 4): BRs to other pages (the
    assembler expands them: `br !c, skip; jmp t`), BRs inside page 1 and 3, JMP / LOOP across
    pages, straight-line code across a page edge, and the wrap from word words - 1 to 0. Code
    blocks are put at fixed word positions by NOP filling (the inserted jumps move them by a
    few words). Conditions come from the inputs: C <- ui_in[0] / ui_in[1] (TSTP 8 / 9)."""
    blocks = {
        0: ["start: ldrc 6",
            "loop0:  tstp 8",
            "        jc   far3",             # page 0 -> page 3: expanded
            "        jmp  mid2",             # page 0 -> page 2
            "back:   tstp 9",
            "        jnc  edge",             # page 0 -> page 0 (edge is at 120): in page
            "        loop loop0",
            "        jmp  tail"],
        120: ["edge:   nop"],                # falls through 127 -> 128 (page 0 -> page 1)
        130: ["        tstp 8",
              "p1:     jc   p1x",            # inside page 1
              "        jmp  back",           # page 1 -> page 0
              "p1x:    jnc  back",           # page 1 -> page 0: expanded (never taken: C = 1 here)
              "        jmp  back"],
        260: ["mid2:   tstp 9",
              "        jnc  back",           # page 2 -> page 0: expanded
              "        jc   far3",           # page 2 -> page 3: expanded
              "        jmp  back"],
        390: ["far3:   tstp 8",
              "f3:     jc   f3x",            # inside page 3
              "        jmp  back",
              "f3x:    loop f3",             # LOOP inside page 3 (RC from loop0)
              "        jmp  mid2"],          # page 3 -> page 2
        440: ["tail:   nop"],                # straight to the last word, then wrap to 0
    }
    lines, at = [], 0
    for addr in sorted(blocks):
        lines += ["        nop"] * (addr - at)
        lines += blocks[addr]
        at = addr + len(blocks[addr])
    src = "\n".join(lines) + "\n"
    a = refasm.Assembler(60e6, refasm.REFEREE)
    n = len(a.assemble(src))  # (with the inserted jumps): fill up to the last word exactly
    return src + "        nop\n" * (words - n)


@cocotb.test()
async def lockstep_pages_512(dut):
    """Post-tag diff 4 in lockstep: a 512-word program on each engine with BRs inside pages 1 and
    3, BRs to other pages (assembled as `br !c, skip; jmp t`), JMP and LOOP across pages, a fall
    through from word 127 to 128 and the wrap from 511 to 0, with the conditions driven by the
    inputs. RTL == model every cycle; every page is visited and the pc wraps. (Engines of 128
    words or fewer have one page: the test needs a 512-word engine.)"""
    rng = random.Random(512)
    ls = Lockstep(dut, rng)
    await ls.reset()
    for e in (0, 1):
        words = refasm.program_words(e)
        if words < 512:
            dut._log.info("engine %d has %d words: the test is written for 512-word engines", e, words)
            continue
        await halt_all(ls)
        a = refasm.Assembler(60e6, e)
        img = a.image(a.assemble(_pages_source(words)))
        jumps = [x for x in a.inserted if x["kind"] == "jump"]
        assert len(jumps) >= 4, a.inserted
        await ls.load(refasm.global_image(), img, e=e)
        await ls.tick(ops=[("run", e)])
        await run_check(ls, e)
        assert ls.md.eng[e].state == "running"
        ui = 0
        wraps, pcs = 0, set()
        for c in range(6000):
            if rng.random() < 0.05:
                ui ^= 1 << rng.randrange(2)
            p0 = ls.md.eng[e].pc
            await ls.tick(ui=ui)
            p1 = ls.md.eng[e].pc
            pcs.add(p1)
            wraps += p0 == words - 1 and p1 == 0
        pages = {p // 128 for p in pcs}
        # the inserted jump words themselves ran (all but p1x's, never taken: C = 1 there)
        ran = {x["addr"] for x in jumps if x["br"] != a.names["p1x"]}
        dut._log.info("pages 512, engine %d: %d inserted jumps, pages %s, %d wraps, inserted jumps run %s of %s",
                      e, len(jumps), sorted(pages), wraps, sorted(ran & pcs), sorted(ran))
        assert pages == {0, 1, 2, 3} and wraps > 0 and len(ran) >= 3 and ran <= pcs
        assert ls.md.eng[e].state == "running"
