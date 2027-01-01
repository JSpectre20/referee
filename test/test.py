# SPDX-FileCopyrightText: © 2024 Tiny Tapeout
# SPDX-License-Identifier: Apache-2.0
"""Chip-level tests: a host loads and runs the Referee engine over the UART.

These tests touch only the chip's pins, so the same file runs on the RTL and
on the gate-level netlist (make GATES=yes). The host's UART is cocotbext-uart,
an independent model; the packets come from tools/referee_host.py, the same
code that talks to real hardware. The clock is the one in info.yaml (60 MHz;
`power_up_baud_matches_clock` checks the testbench, the chip and the hardening
flow agree with it). Every test's first packet, at the 115200 power-up rate, is the
'B' command that switches the link to clock / 20 (3 Mbaud at 60 MHz), so
loading a 151-word image takes ~5 ms of simulated time instead of ~90 ms and
gl_test stays fast. `reset_state`, `power_up_baud_matches_clock`,
`identify_and_fast_baud` and `resync_after_partial_packet` stay at 115200.
The engine sizes are the variant's (docs/fallback.md: env REFEREE_WORDS / PLAYER_WORDS /
STATS_MINMAX, default isa.yaml's); `variant_parameters_match_the_tools` checks that the
RTL was built with the sizes the host tools assemble for.

The referee test is an INDEPENDENT ORACLE: cocotb drives the judged edges at
known times in ns and computes each true interval from its own stimulus,
never from the reference model or the RTL. Every verdict the chip streams is
checked against that truth (sound: PASS => the true interval meets the bound,
VIOLATION => it breaks it), and when the true margin is larger than u + 1
cycle the verdict must be the decisive one.
"""

import json
import logging
import math
import os
import random
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import (ClockCycles, Edge, FallingEdge, First, ReadOnly, RisingEdge, SimTimeoutError, Timer,
                             with_timeout)
from cocotb.utils import get_sim_time
from cocotbext.uart import UartSink, UartSource

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import referee_host as host  # noqa: E402
import shmoo  # noqa: E402
from bus_models import I2CTarget, SPITarget  # noqa: E402

CLOCK_HZ = host.CLOCK_HZ
# One chip cycle as the testbench makes it: the clock's period rounded to tb.v's 1 ps
# resolution (16.667 ns at 60 MHz, as 8.333 + 8.334 ns), first rising edge at RISE0_NS.
# Timing in the tests uses these, not 1e9 / CLOCK_HZ: at 60 MHz the 0.3 ps difference
# adds up to ~80 ns over 4 ms of simulation, and the oracle's late-sample events aim
# within 1 ns of a clock edge.
P_NS = round(1e12 / CLOCK_HZ) / 1000
RISE0_NS = (round(1e12 / CLOCK_HZ) // 2) / 1000
U = 2  # the verdict rule's uncertainty, cycles
BAUD = host.BAUD
FAST_BAUD = CLOCK_HZ // host.FAST_DIV  # 3 Mbaud at 60 MHz
GL = os.environ.get("REFEREE_GL") == "1"  # gate-level: fewer events, skip timing-only tests
# skip=SLOW_GL: a test too slow for Tiny Tapeout's own gl_test job, which runs every test in ONE
# job (GitHub stops a job at 6 hours; at 512-word programs the whole suite needs ~9 h there).
# test/gl_parts.py names these, so they still run at gate level, from every start (X, 0, 1,
# random), in the parted jobs of .github/workflows/gds.yaml. skip=GL tests never run at gate level.
SLOW_GL = GL
FW = ROOT / "firmware" / "engine"


def set_baud(uart, baud):
    # cocotbext-uart's `baud` setter recurses into itself; set the field and restart.
    uart._baud = baud
    uart._restart()


class Host:
    """The host end of the chip's UART command port."""

    def __init__(self, dut):
        self.dut = dut
        self.src = UartSource(dut.host_rx, baud=BAUD, bits=8)
        self.sink = UartSink(dut.host_tx, baud=BAUD, bits=8)
        for u in (self.src, self.sink):
            u.log.setLevel(logging.WARNING)
        self.baud = BAUD

    async def _read(self, n):
        out = bytearray()
        byte_ns = 10 * 1e9 / self.baud
        while len(out) < n:
            if self.sink.empty():
                await self.sink.wait(timeout=int(40 * byte_ns), timeout_unit="ns")
            if self.sink.empty():
                raise AssertionError(f"reply too short: {bytes(out).hex()}")
            out += self.sink.read_nowait(1)
        return out

    async def transact(self, pkt):
        """Send one packet; return (status, data, extra bytes of a drain reply).

        Every NAK is checked here, in every test: its data byte must be the command
        byte (docs/isa-timing.md 0b, diff 23), never what the command was refused,
        e.g. the word a refused 'r' addressed (stale image flip-flops in silicon, X in
        a fresh simulation) or an empty FIFO's storage."""
        await self.src.write(pkt)
        await self.src.wait()
        status, data = await self._read(2)
        assert status in (host.ACK, host.NAK), f"{pkt.hex()}: status {status:#04x}"
        assert status == host.ACK or data == pkt[0], f"{pkt.hex()}: NAK with data {data:#04x}, not the command byte"
        extra = b""
        if pkt[0] == 0x44 and status == host.ACK:
            extra = bytes(await self._read(2 * data))
        return status, data, extra

    async def must(self, pkt):
        status, data, _ = await self.transact(pkt)
        assert status == host.ACK, f"{pkt.hex()}: expected ACK, got {status:#04x} {data:#04x}"
        return data

    async def fast(self):
        """Switch both ends to clock / 20 baud (the chip switches once its reply is out)."""
        await self.must(host.pkt_baud(host.FAST_DIV))
        # The sink hands over a byte before its stop bit has ended; the chip
        # switches only when that stop bit is out. Wait a couple of old bit times.
        await Timer(20, unit="us")
        for u in (self.src, self.sink):
            set_baud(u, FAST_BAUD)
        self.baud = FAST_BAUD

    async def load(self, glob, img):
        for p in host.load_packets(glob, img):
            await self.must(p)

    async def run(self):
        status, _, _ = await self.transact(host.pkt_run(True))
        return status == host.ACK

    async def word16(self, pkt_lo, pkt_hi):
        return (await self.must(pkt_hi)) << 8 | await self.must(pkt_lo)

    async def read(self, sel, addr):
        """A word: sel 0 global (8-bit address), sel 1 + e engine e's image at its 10-bit address
        (format 6: the bank is set first with 'H', and set back to 0 afterwards)."""
        if sel == 0:
            return await self.word16(host.pkt_read(0, addr, 0), host.pkt_read(0, addr, 1))
        bank, lo, hi = host.engine_read_packets(sel - 1, addr)
        await self.must(bank)
        w = await self.word16(lo, hi)
        await self.must(host.pkt_bank(sel - 1, 0))
        return w

    async def write_engine(self, e, addr, word):
        for p in host.engine_write_packets(e, addr, [word]):
            await self.must(p)

    async def drain(self):
        status, n, extra = await self.transact(host.pkt_drain(8))
        assert status == host.ACK
        return [extra[2 * i] << 8 | extra[2 * i + 1] for i in range(n)]

    async def stats(self, slot):
        await self.must(host.pkt_stats_latch(slot))
        names = ["pass", "viol", "indet", "min", "max", "poisoned"]
        return {n: await self.word16(host.pkt_stats_read(i, 0), host.pkt_stats_read(i, 1)) for i, n in enumerate(names)}


async def start(dut, fast=True):
    dut.ena.value = 1
    dut.ui_in_pins.value = 0
    dut.uio_in_pins.value = 0
    dut.uio_rx1.value = 1
    dut.i2c_scl_low.value = 0
    dut.i2c_sda_low.value = 0
    dut.spi_miso.value = 0
    dut.host_rx.value = 1
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 5)
    h = Host(dut)
    if fast:
        await h.fast()
    return h


async def load_and_run(h, source, pins=None, equ=None):
    glob, img, _ = host.build((FW / source).read_text(), pins, equ=equ)
    await h.load(glob, img)
    assert await h.run(), f"RUN of {source} refused: {host.decode_status(await h.must(host.pkt_status()))}"
    return glob, img


# -----------------------------------------------------------------------------


@cocotb.test()
async def reset_state(dut):
    """After reset: host TX idle high, no engine pin driven, every uio pin an input."""
    await start(dut, fast=False)
    assert int(dut.uo_out.value) == 0x10, f"uo_out = {int(dut.uo_out.value):#04x}: only uo_out[4] (UART TX, idle) high"
    assert int(dut.uio_oe.value) == 0x00, "uio pins must be inputs after reset"


@cocotb.test()
async def no_pin_driven_before_first_run(dut):
    """From reset until the first RUN check passes, nothing is driven: every uio pin is
    high-impedance and uo_out is 0 except uo_out[4] (host TX, idle high), even after the
    global config has given the engine push-pull and open-drain pins and while a RUN is
    refused. The first successful RUN then drives exactly what the config grants."""
    h = await start(dut)

    def undriven(when):
        assert int(dut.uio_oe.value) == 0x00, f"{when}: uio_oe = {int(dut.uio_oe.value):#04x}"
        assert int(dut.uio_out.value) == 0x00, f"{when}: uio_out = {int(dut.uio_out.value):#04x}"
        assert int(dut.uo_out.value) == 0x10, f"{when}: uo_out = {int(dut.uo_out.value):#04x}"

    undriven("after reset")
    # pin 0 = uio[0] push-pull, pin 1 = uio[1] open-drain, pin 8 = uo_out[0] push-pull
    src = """
        set  0, 1
        set  1, 1
        set  8, 1
loop:   jmp  loop
"""
    glob, img, _ = host.build(src, {0: (1, 1), 1: (1, 2), 8: (1, 1)})
    await h.load(glob, img)
    undriven("config loaded, before RUN")
    await h.must(host.pkt_crc(1, refasm_crc(img) ^ 1))  # a wrong expected CRC: RUN is refused
    assert not await h.run(), "RUN with a bad CRC must be refused"
    await ClockCycles(dut.clk, 20)
    undriven("after a refused RUN")
    await h.must(host.pkt_crc(1, refasm_crc(img)))
    assert await h.run()
    await ClockCycles(dut.clk, 20)
    assert int(dut.uio_oe.value) == 0x01, "after RUN: uio[0] push-pull driven, uio[1] open-drain released"
    assert int(dut.uio_out.value) == 0x01
    assert int(dut.uo_out.value) == 0x11, "after RUN: uo_out[0] high, uo_out[4] host TX idle"
    await h.must(host.pkt_run(False))
    await ClockCycles(dut.clk, 20)
    assert int(dut.uio_oe.value) == 0x01, "a halted engine keeps its push-pull levels (ISA 3.1)"


def refasm_crc(words):
    return host.refasm.crc16(words)


@cocotb.test()
async def power_up_baud_matches_clock(dut):
    """info.yaml's clock_hz, the testbench clock and the chip's power-up UART divisor agree:
    the chip answers at 115200 only if its divisor is round(clock_hz / 115200) for the clock
    the demo board will actually set (from info.yaml)."""
    h = await start(dut, fast=False)
    await RisingEdge(dut.clk)
    t1 = get_sim_time("ps")
    await RisingEdge(dut.clk)
    period_ps = get_sim_time("ps") - t1
    assert period_ps == round(1e12 / CLOCK_HZ), f"testbench clock {period_ps} ps, info.yaml says {CLOCK_HZ} Hz"
    # ... and the hardening flow times that clock: src/config.json CLOCK_PERIOD (ns) may be a
    # little tighter than the clock's period (never looser), within 1%
    sta_ns = json.loads((ROOT / "src" / "config.json").read_text())["CLOCK_PERIOD"]
    period_ns = 1e9 / CLOCK_HZ
    assert 0.99 * period_ns <= sta_ns <= period_ns, f"src/config.json CLOCK_PERIOD {sta_ns} ns, info.yaml says {CLOCK_HZ} Hz"
    # The reply to identify starts 06 = start bit, then bits 0, 1, 1, ...: the start bit's
    # falling edge to the next rising edge is exactly 2 bit periods.
    await h.src.write(host.pkt_id())
    # A divisor built for another clock never decodes the 115200 packet, so the chip never
    # replies: bound the wait (the packet takes ~350 us; allow 2 ms) and fail with the reason,
    # rather than hang until CI's job timeout.
    try:
        await with_timeout(FallingEdge(dut.host_tx), 2, "ms")
    except SimTimeoutError:
        assert False, (f"no reply at {BAUD} baud within 2 ms: the power-up divisor does not match "
                       f"info.yaml's clock ({CLOCK_HZ} Hz needs {round(CLOCK_HZ / BAUD)} cycles/bit)")
    t_fall = get_sim_time("ps")
    await RisingEdge(dut.host_tx)
    div = (get_sim_time("ps") - t_fall) / period_ps / 2
    assert div == host.POWER_UP_DIV == round(CLOCK_HZ / BAUD), (
        f"power-up divisor {div} cycles/bit; info.yaml clock {CLOCK_HZ} Hz needs {round(CLOCK_HZ / BAUD)}")
    assert (await h._read(2)) == bytes([host.ACK, host.ID])


@cocotb.test(skip=GL)
async def variant_parameters_match_the_tools(dut):
    """The chip under test was built with the engine sizes and STATS_MINMAX the host tools
    use (tools/refasm.py: the environment or isa.yaml's defaults; test/Makefile passes the
    same environment to the RTL). RTL only: a netlist has no parameters left."""
    u = dut.user_project
    built = (int(u.REFEREE_WORDS.value), int(u.PLAYER_WORDS.value), int(u.STATS_MINMAX.value))
    tools = (host.refasm.program_words(0), host.refasm.program_words(1), host.refasm.stats_minmax())
    assert built == tools, f"RTL built with {built} (REFEREE_WORDS, PLAYER_WORDS, STATS_MINMAX), tools use {tools}"


@cocotb.test()
async def identify_and_fast_baud(dut):
    """Identify at 115200, switch to clock / 20 baud, identify again; nothing dropped."""
    h = await start(dut, fast=False)
    assert await h.must(host.pkt_id()) == host.ID
    await h.fast()
    assert await h.must(host.pkt_id()) == host.ID
    assert await h.must(host.pkt_status(port=True)) == 0x00, "no overrun"


@cocotb.test(skip=SLOW_GL)
async def load_readback_and_run_check(dut):
    """Image writes, readback, the RUN check (CRC and pin claims), and write protection.
    Image format 6 (post-tag diff 4): every address of both images, up to P + 38 (550 for a
    512-word engine), is reached through the engine's bank ('H') and the 8-bit 'W' / 'w' / 'r' address;
    the Referee keeps 12 bits of a configuration word, the Player none of its bound and
    configuration words."""
    h = await start(dut)
    glob, img, _ = host.build((FW / "uart_tx.s").read_text(), {0: (1, 1)})
    await h.load(glob, img)
    pw, ca = host.refasm.program_words(0), host.refasm.claims_addr(0)
    for sel, addr, word in [(0, 0, glob[0]), (0, 2, glob[2]), (1, 0, img[0]), (1, 5, img[5]), (1, pw - 1, img[pw - 1]),
                            (1, ca, img[ca]), (1, len(img) - 1, img[-1])]:
        got = await h.read(sel, addr)
        assert got == word, f"readback sel {sel} addr {addr}: {got:#06x} != {word:#06x}"
    # the words past 127 and the configuration words: written, read back as kept
    for e, addr, word, kept in [(0, pw + 31, 0xBEEF, 0xBEEF), (0, ca + 1, 0xF5A3, 0x05A3), (0, len(img) - 1, 0x0ABC, 0x0ABC),
                                (1, host.refasm.program_words(1), 0x1234, 0), (1, host.engine_words(1) - 1, 0x0123, 0),
                                (1, host.refasm.program_words(1) - 1, 0xCAFE, 0xCAFE)]:
        await h.write_engine(e, addr, word)
        got = await h.read(1 + e, addr)
        assert got == kept, f"engine {e} word {addr}: wrote {word:#06x}, read {got:#06x}, expected {kept:#06x}"
    await h.load(glob, img)

    # A wrong expected CRC: RUN is refused (NAK after the check) and CRC_FAIL is set.
    await h.must(host.pkt_crc(1, host.refasm.crc16(img) ^ 1))
    assert not await h.run()
    st = host.decode_status(await h.must(host.pkt_status()))
    assert st["crc_fail"] and not st["running"], st

    # A claimed pin the global config doesn't give the engine: refused too.
    await h.must(host.pkt_crc(1, host.refasm.crc16(img)))
    await h.must(host.pkt_write_global(2, 0))  # pin 0 unowned
    await h.must(host.pkt_crc(0, host.refasm.crc16([glob[0], glob[1], 0] + glob[3:])))
    assert not await h.run()

    # Correct images: RUN is accepted; the computed CRCs read back after a halt.
    await h.must(host.pkt_write_global(2, glob[2]))
    await h.must(host.pkt_crc(0, host.refasm.crc16(glob)))
    assert await h.run()
    st = host.decode_status(await h.must(host.pkt_status()))
    assert st["running"] and st["ni"], st

    # While running, image writes, reads and expected-CRC writes are refused.
    for p in (host.pkt_write_engine(0, 0), host.pkt_write_global(0, 0), host.pkt_read(1, 0, 0), host.pkt_crc(1, 0)):
        assert (await h.transact(p))[0] == host.NAK, p.hex()
    await h.must(host.pkt_run(False))
    for sel, words in ((0, glob), (1, img)):
        a = host.GLOBAL_CRC if sel == 0 else host.ENGINE_CRC
        crc = await h.read(sel, a)
        assert crc == host.refasm.crc16(words), f"computed CRC sel {sel}: {crc:#06x}"


@cocotb.test(skip=SLOW_GL)
async def no_image_writes_around_run(dut):
    """A13 at chip level: a RUN followed back to back by image and expected-CRC writes.
    A packet takes far longer than the 159-cycle check, so it can't land inside it (the
    cycle-exact case is proved in formal/engine.sby and hammered in the engine lockstep);
    here every such write is refused (dropped while the RUN reply is pending, or NAK'd
    because the engine runs), and after a halt the image and CRCs are unchanged."""
    h = await start(dut)
    glob, img, _ = host.build((FW / "uart_tx.s").read_text(), {0: (1, 1)})
    await h.load(glob, img)
    writes = [host.pkt_write_engine(0, 0xFFFF), host.pkt_crc(1, 0x1234), host.pkt_write_global(2, 0), host.pkt_crc(0, 0x4321)]
    await h.src.write(host.pkt_run(True) + b"".join(writes))  # no gap: RUN, then the writes
    await h.src.wait()
    await Timer(50, unit="us")
    replies = bytes(h.sink.read_nowait(h.sink.count()))
    assert replies[:2] == bytes([host.ACK, 1]), f"RUN must pass on the original image: {replies.hex()}"
    for i in range(2, len(replies), 2):
        assert replies[i] == host.NAK, f"a write while not halted was accepted: {replies.hex()}"
        assert replies[i + 1] in {w[0] for w in writes}, f"a NAK's data must be its command byte (diff 23): {replies.hex()}"
    await h.must(host.pkt_run(False))
    for sel, addr, word in [(1, 0, img[0]), (0, 2, glob[2])]:
        assert await h.read(sel, addr) == word
    for sel, words in ((0, glob), (1, img)):
        a = host.GLOBAL_CRC if sel == 0 else host.ENGINE_CRC
        crc = await h.read(sel, a)
        assert crc == host.refasm.crc16(words)
    assert await h.run(), "the expected CRCs are still the original ones"


@cocotb.test()
async def rejects_bad_commands(dut):
    """Every malformed or impossible command is NAK'd, and every NAK's data byte is the
    command byte (docs/isa-timing.md 0b, diff 23; checked in Host.transact). Must pass
    on its own, from a fresh reset: until 18 Nov the 'r' with sel 3 below returned the
    Referee's word 0, which nothing had written in a fresh simulation (an X byte on the
    host TX; stale flip-flop contents in silicon). The full suite hid it, because earlier
    tests had loaded word 0."""
    h = await start(dut)
    assert (await h.transact(bytes([0x7A, 1, 2, 3])))[:2] == (host.NAK, 0x7A), "unknown command"
    n0, n1 = host.engine_words(0), host.engine_words(1)
    # (image format 6: an address past the image is reached through the engine's bank, 'H')
    for e, n in ((0, n0), (1, n1), (0, host.ENGINE_CRC)):
        await h.must(host.pkt_bank(e, n >> 8))
        assert (await h.transact(host.pkt_write_engine(n & 0xFF, 0, e)))[0] == host.NAK, f"engine {e} address {n} is out of range"
        await h.must(host.pkt_bank(e, 0))
    assert (await h.transact(host.pkt_write_global(8, 0)))[0] == host.NAK, "global address 8 is out of range"
    assert (await h.transact(host.pkt_run(True, e=2)))[0] == host.NAK, "there is no engine 2"
    for p in (host.pkt_bank(2), host.pkt_bank(2, 0), host.pkt_bank(0, 4), host.pkt_bank(1, 0xFF), bytes([0x48, 0, 2, 0])):
        assert (await h.transact(p))[0] == host.NAK, f"{p.hex()}: no engine 2, no bank 4, no 'H' op 2"
    assert await h.must(host.pkt_bank(0)) == 0 and await h.must(host.pkt_bank(1)) == 0, "a refused 'H' changes nothing"
    for p in (host.pkt_drain(8, e=1), host.pkt_stats_latch(0, e=1), host.pkt_stats_read(0, 0, e=1),
              host.pkt_stats_clear(0, e=1), host.pkt_lost(e=1), host.pkt_read(3, 0, 0), host.pkt_crc(3, 0)):
        assert (await h.transact(p))[0] == host.NAK, f"{p.hex()}: the Player has no verdicts / stats / LOST; no sel 3"
    # reads refused for their address, in a fresh image (nothing written): the NAK must
    # not carry the addressed (unwritten) word: the first word past each image, global 8,
    # an engine address between the image and the CRC (1022, bank 3), a global CRC address past 0x81
    for e, n in ((0, n0), (1, n1), (0, host.ENGINE_CRC - 1)):
        bank, lo, hi = host.engine_read_packets(e, n)
        await h.must(bank)
        for p in (lo, hi):
            assert (await h.transact(p))[0] == host.NAK, f"engine {e} address {n}: out of range"
        await h.must(host.pkt_bank(e, 0))
    for p in (host.pkt_read(0, 8, 0), host.pkt_read(0, 0x82, 0)):
        assert (await h.transact(p))[0] == host.NAK, f"{p.hex()}: address out of range"
    assert (await h.transact(host.pkt_pop()))[0] == host.NAK, "OUT is empty"
    assert (await h.transact(host.pkt_baud(5)))[0] == host.NAK, "bit period below 6"
    assert await h.must(host.pkt_id()) == host.ID, "still works afterwards"


@cocotb.test()
async def engine_uart_tx(dut):
    """firmware/engine/uart_tx.s: bytes pushed into IN come out of uio[0] at 115200 8N1."""
    h = await start(dut)
    out = UartSink(dut.eng_pin0, baud=BAUD, bits=8)
    out.log.setLevel(logging.WARNING)
    await load_and_run(h, "uart_tx.s", {0: (1, 1)})  # pin 0 = uio[0], push-pull; CTS (ui_in[0]) low
    assert int(dut.uio_oe.value) & 1, "uio[0] driven by the engine"
    data = b"Ref" if GL else b"Referee\x00\xff"
    for b in data:
        while (await h.transact(host.pkt_push(b)))[0] != host.ACK:  # IN full: retry
            await Timer(20, unit="us")
    await Timer(int((len(data) + 1) * 10 * 1e6 / BAUD) + 50, unit="us")
    assert bytes(out.read_nowait(out.count())) == data


@cocotb.test(skip=SLOW_GL)
async def engine_uart_rx(dut):
    """firmware/engine/uart_rx.s: a 115200 8N1 stream on uio_in[1] arrives in OUT."""
    h = await start(dut)
    src = UartSource(dut.uio_rx1, baud=BAUD, bits=8)
    src.log.setLevel(logging.WARNING)
    await load_and_run(h, "uart_rx.s")
    data = b"OK!" if GL else b"Hello\x00\xff\x55"
    got = bytearray()
    for b in data:  # one at a time: OUT holds 4 bytes
        await src.write(bytes([b]))
        await src.wait()
        await Timer(30, unit="us")
        status, byte, _ = await h.transact(host.pkt_pop())
        assert status == host.ACK, f"no byte in OUT after sending {b:#04x}"
        got.append(byte)
    assert bytes(got) == data


@cocotb.test(skip=SLOW_GL)
async def referee_oracle(dut):
    """Independent oracle for the referee (firmware/engine/setup_oracle.s).

    Data = channel 0 (ui_in[4]), clock = channel 1 (ui_in[5]). For every clock
    rise the chip judges (data's latest edge -> clock rise) against a minimum
    bound of 400 ns (slot 0) and a maximum bound of 700 ns (slot 1) and streams
    both verdicts with the exact m. The test places the edges itself at
    arbitrary sub-cycle times and knows the true interval T exactly.
    """
    h = await start(dut)
    await load_and_run(h, "setup_oracle.s")
    rng = random.Random(2026)
    bounds = {0: ("min", 400.0), 1: ("max", 700.0)}
    sda = scl = 0
    last_sda_t = None  # time of data's latest edge (ns)

    def pins():
        dut.ui_in_pins.value = (sda << 4) | (scl << 5)

    async def at(t_ns):
        dt = round((t_ns - get_sim_time("ns")) * 1000)
        assert dt > 0
        await Timer(dt, unit="ps")

    # Interval plan: decisive for both bounds, near each bound, and near-coincident
    # data edges just before or just AFTER the clock rise (order-ambiguous: ORD).
    plan = [150, 600, 900, 250, 650, 1000, 120, 395, 405, 690, 715, 20, -10, -25, 8]
    # Late-resolving samples (see `edge` below): the worst case of the measurement, an
    # error just above one cycle, aimed right at each bound. u = 2 must stay sound here;
    # u = 1 must not (it is caught by these events).
    plan[3:3] = [("meta", "over", 0), ("meta", "over", 1), ("meta", "under", 0), ("meta", "under", 1)]
    n_events = 12 if GL else 40
    while len(plan) < n_events:
        plan.append(rng.choice([rng.uniform(60, 1200), rng.uniform(330, 470), rng.uniform(630, 770), rng.uniform(-40, 40)]))
    plan = plan[:n_events]

    # Sampling model. The chip's input flops sample at every rising clock edge. An input
    # that changes inside a flop's setup window may be captured as the OLD level (the
    # sample resolves late): the chip then sees the change one cycle later. The test
    # models this for chosen edges: the TRUE time (used for the truth) stays t, but the
    # pin changes just after the clock edge that follows t. APERTURE is the window.
    APERTURE = 1.0  # ns, < P_NS / 4

    def next_clock_edge(t):  # first rising edge at or after t (rising edges at RISE0 + kP)
        return RISE0_NS + math.ceil((t - RISE0_NS) / P_NS - 1e-9) * P_NS

    async def edge(t_true, late=False):
        if late:
            assert 0 < next_clock_edge(t_true) - t_true <= APERTURE
            await at(next_clock_edge(t_true) + 0.5)
        else:
            await at(t_true)

    # One data edge first, so the first judgment has a fresh reference.
    t = get_sim_time("ns") + 500
    await at(t)
    sda ^= 1
    pins()
    last_sda_t = t

    results = []
    max_err = 0.0  # largest measurement error seen on an unflagged verdict, in ns
    for k, ev in enumerate(plan):
        sda_late = scl_late = False
        if isinstance(ev, tuple):  # ("meta", over|under, bound slot)
            _, how, b = ev
            n = round(bounds[b][1] / P_NS)  # the bound in cycles (exact here)
            ea = next_clock_edge(get_sim_time("ns") + 1500)
            eb = ea + n * P_NS
            if how == "over":  # data sampled at once, clock sampled a cycle late: m = n + 1, T just below n
                t_sda, t_clk, scl_late = ea - 0.2, eb - 0.9, True
            else:  # data sampled a cycle late, clock at once: m = n - 1, T just above n
                t_sda, t_clk, sda_late = ea - 0.9, eb - 0.2, True
            T_plan = t_clk - t_sda
        else:
            T_plan = ev
            t_clk = get_sim_time("ns") + 1500 + rng.uniform(0, P_NS)  # any phase within a cycle
            t_sda = t_clk - T_plan
        if T_plan >= 0:
            await edge(t_sda, sda_late)
            sda ^= 1
            pins()
            last_sda_t = t_sda
            await edge(t_clk, scl_late)
            scl = 1
            pins()
            after = None
        else:  # data edge |T| ns AFTER the clock rise
            await at(t_clk)
            scl = 1
            pins()
            await at(t_clk - T_plan)
            after = t_clk - T_plan
        T_true = t_clk - last_sda_t  # data's latest edge truly before the clock rise
        if after is not None:
            sda ^= 1
            pins()
            last_sda_t = after
        await at(t_clk + 300)
        scl = 0
        pins()
        await Timer(1, unit="us")
        slots = await h.drain()
        verdicts = host.split_verdicts(slots)
        assert len(verdicts) == 2, f"event {k}: expected 2 verdicts, got {slots}"
        near = T_true <= 3 * P_NS or (after is not None and after - t_clk <= 3 * P_NS)
        results.append((k, T_true, near, verdicts))

    # ---- check every verdict against the truth -------------------------------
    seen = {(b, v): 0 for b in bounds for v in ("PASS", "VIOLATION", "INDETERMINATE")}
    decisive_expected = {(b, v): 0 for b in bounds for v in ("PASS", "VIOLATION")}
    for k, T, near, verdicts in results:
        for hd, m in verdicts:
            b = hd["b"]
            kind, N = bounds[b]
            v = hd["verdict"]
            seen[(b, v)] += 1
            where = f"event {k}: T = {T:.3f} ns, bound {b} ({kind} {N} ns), m = {m}, {hd}"
            # soundness
            if v == "PASS":
                assert (T >= N) if kind == "min" else (T <= N), "UNSOUND PASS: " + where
            if v == "VIOLATION":
                assert (T < N) if kind == "min" else (T > N), "UNSOUND VIOLATION: " + where
            # an unflagged measurement is within the proved error (< u = 2 cycles)
            flagged = hd["FX"] or hd["FY"] or hd["ORD"] or hd["TAG"]
            if not flagged:
                assert abs(m * P_NS - T) < U * P_NS, "measurement error >= 2 cycles: " + where
                max_err = max(max_err, abs(m * P_NS - T))
            # completeness: a margin above u + 1 cycle must be decided
            if not near and k > 0:
                margin = (T - N) if kind == "min" else (N - T)  # > 0: meets the bound
                if margin > (U + 1) * P_NS:
                    assert v == "PASS", "expected PASS: " + where
                    decisive_expected[(b, "PASS")] += 1
                elif margin < -(U + 1) * P_NS:
                    assert v == "VIOLATION", "expected VIOLATION: " + where
                    decisive_expected[(b, "VIOLATION")] += 1
    dut._log.info("oracle: %d events; verdicts %s; largest error %.2f cycles", len(results), seen, max_err / P_NS)
    assert max_err > P_NS, "the late-sample events must produce an error above one cycle (else u = 1 looks sound)"
    for key, n in decisive_expected.items():
        assert n > 0, f"no clear-margin case produced {key}: the plan must cover it"
    for b in bounds:
        assert seen[(b, "PASS")] and seen[(b, "VIOLATION")], f"bound {b}: PASS and VIOLATION must both appear"

    # ---- the stats agree with the streamed verdicts --------------------------
    for b in bounds:
        st = await h.stats(b)
        mine = [(hd, m) for _, _, _, vs in results for hd, m in vs if hd["b"] == b]
        assert st["pass"] == sum(hd["verdict"] == "PASS" for hd, _ in mine), (b, st)
        assert st["viol"] == sum(hd["verdict"] == "VIOLATION" for hd, _ in mine), (b, st)
        assert st["indet"] == sum(hd["verdict"] == "INDETERMINATE" for hd, _ in mine), (b, st)
        ms = [m for hd, m in mine if not (hd["FX"] or hd["FY"] or hd["ORD"] or hd["TAG"])]
        to16 = lambda x: x & 0xFFFF  # noqa: E731
        if host.refasm.stats_minmax():  # (variant C has no min / max counters: they read 0)
            assert st["min"] == to16(min(ms)) and st["max"] == to16(max(ms)), (b, st, min(ms), max(ms))
        else:
            assert st["min"] == 0 and st["max"] == 0, (b, st)
    assert await h.must(host.pkt_lost()) == 0, "no trigger lost at this pace"


@cocotb.test(skip=SLOW_GL)
async def stats_slot15_through_the_host(dut):
    """Slice 10's counters reach the pins (review 11, H1): a program judges against bound
    slot 15 (firmware/engine/stats_slot15.s); the host latches slot 15 ('S'), reads all six
    words ('s' idx 0..5, idx 5 = poisoned) and clears it ('Z'). The counts must equal the
    streamed verdicts: the first JUDGE after RUN is poisoned (counted as poisoned only), the
    rest PASS or VIOLATION by the interval. Slots above 15 and idx above 5 are still refused."""
    h = await start(dut)
    await load_and_run(h, "stats_slot15.s")
    sda = scl = 0

    def pins():
        dut.ui_in_pins.value = (sda << 4) | (scl << 5)

    plan = [200, 1500, 300, 1200, 250, 2000]  # ns from data's edge to the clock rise (max bound 700 ns)
    verdicts = []
    for T in plan:
        await Timer(2, unit="us")
        sda ^= 1
        pins()
        await Timer(T, unit="ns")
        scl = 1
        pins()
        await Timer(300, unit="ns")
        scl = 0
        pins()
        await Timer(1, unit="us")
        verdicts += host.split_verdicts(await h.drain())
    assert len(verdicts) == len(plan), verdicts
    assert all(hd["b"] == 15 for hd, _ in verdicts), verdicts
    first, rest = verdicts[0][0], [hd for hd, _ in verdicts[1:]]
    assert first["P"] and first["verdict"] == "INDETERMINATE", f"the first JUDGE after RUN is poisoned: {first}"
    for (hd, m), T in zip(verdicts[1:], plan[1:]):
        assert not hd["P"], hd
        assert hd["verdict"] == ("PASS" if T <= 700 else "VIOLATION"), (T, m, hd)

    st = await h.stats(15)
    want = {"pass": sum(hd["verdict"] == "PASS" for hd in rest),
            "viol": sum(hd["verdict"] == "VIOLATION" for hd in rest),
            "indet": 0, "min": 0, "max": 0, "poisoned": 1}  # min / max are kept for bounds 0..3 only
    assert st == want, (st, want)
    assert await h.stats(0) == {"pass": 0, "viol": 0, "indet": 0, "min": 0, "max": 0, "poisoned": 0}

    assert (await h.transact(host.pkt_stats_clear(15)))[0] == host.ACK
    assert await h.stats(15) == {k: 0 for k in want}, "'Z' 15 clears slot 15"
    for p in (host.pkt_stats_latch(16), host.pkt_stats_clear(16), host.pkt_stats_read(6, 0)):
        assert (await h.transact(p))[0] == host.NAK, f"{p.hex()}: no slot 16 / no word 6"


@cocotb.test(skip=GL)
async def resync_after_partial_packet(dut):
    """Half a packet, then silence: the chip drops it and the next packet works."""
    h = await start(dut, fast=False)
    await h.src.write(bytes([0x49, 0x00]))
    await h.src.wait()
    await Timer(round(1.1 * 2**17 / CLOCK_HZ * 1e6), unit="us")  # > 2**17 cycles
    assert h.sink.empty(), "a partial packet must not get a reply"
    assert await h.must(host.pkt_id()) == host.ID
    assert await h.must(host.pkt_status(port=True)) == 0x00, "no overrun"


# -----------------------------------------------------------------------------
# CP4: bit-serial controllers in firmware, against independent target models
# -----------------------------------------------------------------------------


async def push_in(h, byte, e=0):
    """Push one byte into engine e's IN, waiting while it is full."""
    for _ in range(200):
        if (await h.transact(host.pkt_push(byte, e)))[0] == host.ACK:
            return
        await Timer(5, unit="us")
    raise AssertionError("IN stayed full")


async def pop_out(h, timeout_us=2000, e=0):
    """Pop one byte from engine e's OUT, waiting until the firmware has pushed it."""
    t0 = get_sim_time("us")
    while get_sim_time("us") - t0 < timeout_us:
        status, byte, _ = await h.transact(host.pkt_pop(e))
        if status == host.ACK:
            return byte
        await Timer(5, unit="us")
    raise AssertionError("no byte in OUT")


async def serial_byte(h, byte, cmd=host.SPI_DATA, e=0):
    """One byte through i2c_controller.s ('X') or an SPI controller (SPI_DATA): its marker and
    the byte in, the 8 samples out (ISA v1 A: SRO and SRI, one plain byte each way)."""
    await push_in(h, cmd, e)
    await push_in(h, byte, e)
    return await pop_out(h, e=e)


async def i2c_bit(h, cmd, e=0):
    """'A' (SDA released, sampled) or 'K' (SDA low): one clock; returns the SDA sample."""
    await push_in(h, cmd, e)
    return (await pop_out(h, e=e)) & 1


async def i2c_write(h, addr, ptr, data, e=0):
    """START, address + W, pointer, data, STOP; returns the target's ACK bits (0 = ACK)."""
    acks = []
    await push_in(h, host.I2C_START, e)
    for b in [addr << 1, ptr] + list(data):
        assert await serial_byte(h, b, host.I2C_XFER, e) == b, "SDA must read back what the controller sent"
        acks.append(await i2c_bit(h, host.I2C_NACK, e))  # release SDA and sample: the target's ACK
        if acks[-1]:
            break
    await push_in(h, host.I2C_STOP, e)
    assert await pop_out(h, e=e) == 0, "STOP done"
    return acks


async def i2c_read(h, addr, ptr, n, e=0):
    """START, address + W, pointer, repeated START, address + R, n bytes (ACK all but the
    last, NACK the last), STOP."""
    await push_in(h, host.I2C_START, e)
    for b in (addr << 1, ptr):
        await serial_byte(h, b, host.I2C_XFER, e)
        assert await i2c_bit(h, host.I2C_NACK, e) == 0, f"no ACK for {b:#04x}"
    await push_in(h, host.I2C_START, e)
    await serial_byte(h, addr << 1 | 1, host.I2C_XFER, e)
    assert await i2c_bit(h, host.I2C_NACK, e) == 0, "no ACK for the read address"
    got = []
    for k in range(n):
        got.append(await serial_byte(h, 0xFF, host.I2C_XFER, e))  # SDA released: the target drives it
        await i2c_bit(h, host.I2C_ACK if k < n - 1 else host.I2C_NACK, e)
    await push_in(h, host.I2C_STOP, e)
    assert await pop_out(h, e=e) == 0, "STOP done"
    return got


async def i2c_session(dut, stretch_ns):
    h = await start(dut)
    t = I2CTarget(dut, addr=0x50, stretch_ns=stretch_ns)
    await load_and_run(h, "i2c_controller.s", {2: (1, 2), 3: (1, 2)})  # SCL, SDA open-drain
    data = [0xA5, 0x3C] if GL else [0xA5, 0x00, 0xFF, 0x3C, 0x81]
    assert await i2c_write(h, 0x50, 0x10, data) == [0] * (len(data) + 2), "every byte ACKed"
    assert list(t.mem[0x10:0x10 + len(data)]) == data, "the EEPROM holds what was written"
    assert await i2c_read(h, 0x50, 0x10, len(data)) == data, "read back through a repeated START"
    assert await i2c_write(h, 0x51, 0x00, [0x55]) == [1], "a wrong address is NACKed"
    t.stop_model()
    assert not t.violations, "I2C Fast-mode timing: " + "; ".join(t.violations[:5])
    return t


@cocotb.test(skip=SLOW_GL)
async def i2c_controller(dut):
    """firmware/engine/i2c_controller.s at 400 kHz against an EEPROM target model: write,
    read back through a repeated START, NACK for a wrong address. The model checks every
    Fast-mode timing limit on the bus wires; SDA reads back what the controller sent."""
    t = await i2c_session(dut, stretch_ns=0)
    starts = sum(1 for e in t.events if e[0] == "start")
    dut._log.info("i2c: %d STARTs, %d events, no timing violations", starts, len(t.events))


@cocotb.test(skip=SLOW_GL)
async def i2c_controller_clock_stretching(dut):
    """The same with a target that holds SCL low for 3 us after every byte: the firmware
    waits for SCL to be seen high, so every high phase still lasts tHIGH."""
    t = await i2c_session(dut, stretch_ns=3000)
    assert t.stretches > 5, "the target must actually stretch"


@cocotb.test(skip=GL)
async def i2c_controller_slow_host_and_stuck_clock(dut):
    """Through the pins and the serial port: a host that sends the byte 400 us after its 'X' (longer
    than the 273 us stretching budget) still gets all eight clocks when a target stretches the first one;
    then a target that holds SCL low for good makes the controller release both lines and halt. (Until
    19 December the budget ran from the command: a slow host used it up, the stretched byte got seven
    clocks and was reported as sent. An outside review found it.)"""
    h = await start(dut)
    await load_and_run(h, "i2c_controller.s", {2: (1, 2), 3: (1, 2)})
    rises, hold = [], {"ns": 0}

    async def watch():
        while True:
            await RisingEdge(dut.scl_bus)
            rises.append(get_sim_time("ns"))

    async def stretch():  # hold SCL low `hold` ns from the next time the chip pulls it low
        await FallingEdge(dut.scl_bus)
        dut.i2c_scl_low.value = 1
        await Timer(hold["ns"], unit="ns")
        dut.i2c_scl_low.value = 0

    tasks = [cocotb.start_soon(watch())]
    await push_in(h, host.I2C_START)
    await push_in(h, host.I2C_XFER)
    await Timer(400, unit="us")  # the slow host
    hold["ns"] = 2000
    tasks.append(cocotb.start_soon(stretch()))
    t0 = get_sim_time("ns")
    await push_in(h, 0xA5)
    assert await pop_out(h) == 0xA5
    assert len([r for r in rises if r > t0]) == 8, f"eight clocks: {len(rises)}"
    assert all(b - a >= 2500 for a, b in zip(rises, rises[1:])), "fSCL <= 400 kHz"

    hold["ns"] = 10**9  # for good
    tasks.append(cocotb.start_soon(stretch()))
    await push_in(h, host.I2C_XFER)
    await push_in(h, 0x3C)
    await Timer(600, unit="us")
    st = await engine_status(h, 0)
    assert not st["running"], st
    assert int(dut.uio_oe.value) & 0b1100 == 0, "both lines released"
    assert (await h.transact(host.pkt_pop(0)))[0] == host.NAK, "no byte reported for the stuck one"
    dut.i2c_scl_low.value = 0
    for k in tasks:
        k.cancel()


@cocotb.test(skip=SLOW_GL)
async def spi_controller_modes(dut):
    """firmware/engine/spi_cpha0.s / spi_cpha1.s in all four modes (CPOL by .equ) against an
    SPI target model: multi-byte full-duplex frames with CS held low; the model checks the
    clock idle level, half-periods (minimum, and equal within a byte), CS setup / hold and
    MOSI setup / hold."""
    h = await start(dut)
    rng = random.Random(4)
    half_ns = 500
    modes = [0, 3] if GL else [0, 1, 2, 3]
    for mode in modes:
        cpol, cpha = mode >> 1, mode & 1
        frames = [[0x9F, 0x00, 0x00]] if GL else [[0x9F, 0x00, 0x00, 0x00], [rng.randrange(256) for _ in range(5)]]
        replies = [[rng.randrange(256) for _ in f] for f in frames]
        t = SPITarget(dut, mode, replies, half_ns, P_NS)
        await load_and_run(h, f"spi_cpha{cpha}.s", {4: (1, 1), 5: (1, 1), 6: (1, 1)}, equ={"CPOL": cpol})
        await Timer(5, unit="us")
        assert int(dut.spi_sck.value) == cpol and int(dut.spi_cs.value) == 1, f"mode {mode}: idle bus"
        for f, r in zip(frames, replies):
            got = [await serial_byte(h, b) for b in f]
            await push_in(h, host.SPI_END)
            await Timer(5, unit="us")
            assert got == r, f"mode {mode}: received {[hex(x) for x in got]}, target sent {[hex(x) for x in r]}"
        t.stop_model()
        assert t.frames == frames, f"mode {mode}: target got {t.frames}, sent {frames}"
        assert not t.violations, f"mode {mode}: " + "; ".join(t.violations[:5])
        dut._log.info("spi mode %d: %d frames, %d bytes each way", mode, len(frames), sum(map(len, frames)))


# -----------------------------------------------------------------------------
# Two engines: the Referee (engine 0) and the Player (engine 1)
# -----------------------------------------------------------------------------


def assemble(src, e):
    return host.assemble(src, engine=e)[0]


async def run_engine(h, e):
    status, _, _ = await h.transact(host.pkt_run(True, e))
    return status == host.ACK


async def engine_status(h, e):
    return host.decode_status(await h.must(host.pkt_status(e=e)))


@cocotb.test(skip=SLOW_GL)
async def pin_ownership_two_engines(dut):
    """Two engines can never drive one pin (A17). The global config gives uio[0] to the
    Referee and uio[1] to the Player, both push-pull. RUN(e) is refused while e's image
    claims the other engine's pin, and the refused engine drives nothing. The global
    config can't be written while either engine runs. With correct images both run, each
    driving only its own pin; a Player image whose claimed-pin mask is forged (CRC made to
    match) passes RUN but its SET to the Referee's pin has no effect and sets PIN_FAULT."""
    h = await start(dut)
    glob = host.refasm.global_image({0: (1, 1), 1: (2, 1)})
    ref_ok = assemble("        set  0, 1\nloop:   jmp  loop\n", 0)
    ply_ok = assemble("        set  1, 1\nloop:   jmp  loop\n", 1)
    ply_bad = assemble("        set  0, 0\nloop:   jmp  loop\n", 1)  # claims the Referee's pin
    ref_bad = assemble("        set  1, 0\nloop:   jmp  loop\n", 0)  # claims the Player's pin

    for p in host.load_system_packets(glob, {0: ref_ok, 1: ply_bad}):
        await h.must(p)
    assert not await run_engine(h, 1), "the Player claims uio[0], which the Referee owns: RUN refused"
    st = await engine_status(h, 1)
    assert st["crc_fail"] and not st["running"], st
    await ClockCycles(dut.clk, 20)
    assert int(dut.uio_oe.value) == 0, "a refused RUN drives nothing"
    assert await run_engine(h, 0)
    await ClockCycles(dut.clk, 20)
    assert int(dut.uio_oe.value) == 0x01 and int(dut.uio_out.value) & 1, "only the Referee's uio[0]"

    # while the Referee runs: no global config write, no Referee image write; the
    # Player (halted) can be reloaded on its own
    assert (await h.transact(host.pkt_write_global(2, 0)))[0] == host.NAK, "config written while an engine runs"
    assert (await h.transact(host.pkt_crc(0, 0)))[0] == host.NAK
    assert (await h.transact(host.pkt_write_engine(0, 0, e=0)))[0] == host.NAK
    for p in host.load_engine_packets(ply_ok, 1)[1:]:  # (skip the halt: the Player is halted)
        await h.must(p)
    assert await run_engine(h, 1), "the Player's own pin: accepted while the Referee keeps running"
    await ClockCycles(dut.clk, 20)
    assert int(dut.uio_oe.value) == 0x03 and int(dut.uio_out.value) & 3 == 3, "each engine drives its own pin"
    assert (await engine_status(h, 0))["running"], "the Player's RUN left the Referee running"

    # the Referee claims the Player's pin: refused, and a refused RUN changes no pin
    for p in host.load_engine_packets(ref_bad, 0):
        await h.must(p)
    assert not await run_engine(h, 0), "the Referee claims uio[1], which the Player owns: RUN refused"
    assert (await engine_status(h, 1))["running"]
    assert int(dut.uio_oe.value) == 0x03 and int(dut.uio_out.value) & 3 == 3, "a halted engine keeps its level"

    # second line of defence: a forged claimed-pin mask passes the check (claims nothing),
    # but SET to an unowned pin does nothing at run time and sets PIN_FAULT
    forged = list(ply_bad)
    forged[host.refasm.claims_addr(1)] = 0
    for p in host.load_engine_packets(forged, 1):
        await h.must(p)
    assert await run_engine(h, 1), "a mask that claims nothing passes the check"
    await ClockCycles(dut.clk, 20)
    assert int(dut.uio_out.value) & 1 == 1, "the Player's SET 0, 0 must not move the Referee's uio[0]"
    st = await engine_status(h, 1)
    assert st["pin_fault"] and st["running"], st


@cocotb.test()
async def a_new_config_releases_every_pin(dut):
    """Post-tag diff 5 (owner, 19 Dec, after an outside review): an accepted global-config write releases every
    engine pin until that engine's next RUN check passes on the new config. Before, a pin reassigned
    after a RUN drove its old level at once, before any check, and kept doing so if the check failed.
    Through the pins: reassignment after a RUN, a wrong CRC, an interrupted load, both engines
    restarting independently, HALT alone (levels kept), a write refused while an engine runs,
    open-drain, the G pulse pin and the uo_out pins (which cannot float: released, they read 0)."""
    h = await start(dut)

    def pads():
        return int(dut.uio_oe.value), int(dut.uio_out.value), int(dut.uo_out.value) & 0xEF  # (uo_out[4]: host TX)

    # Referee: uio[0] push-pull high, uio[2] open-drain low, uo_out[0] (pin 8) high; Player: uio[1] high.
    # G pulse on uio[5] (owner 3, push-pull): driven, low, once the Referee has run.
    pins = {0: (1, 1), 2: (1, 2), 8: (1, 1), 1: (2, 1), 5: (3, 1)}
    glob = host.refasm.global_image(pins, g=(5, 4, 0))
    ref = assemble("        set  0, 1\n        set  2, 0\n        set  8, 1\n        halt\n", 0)
    ply = assemble("        set  1, 1\nloop:   jmp  loop\n", 1)
    for p in host.load_system_packets(glob, {0: ref, 1: ply}):
        await h.must(p)
    assert await run_engine(h, 0) and await run_engine(h, 1)
    await ClockCycles(dut.clk, 30)
    oe, out, uo = pads()
    # HALT keeps push-pull levels (uio[0], uo_out[0]) and releases open-drain (uio[2]); G drives uio[5] low
    assert oe == 0b100011 and out & 0b100011 == 0b000011 and uo & 1, (bin(oe), bin(out), bin(uo))

    # a write while the Player runs is refused and changes nothing
    assert (await h.transact(host.pkt_write_global(2, 0)))[0] == host.NAK
    assert pads() == (oe, out, uo) and (await engine_status(h, 1))["running"]

    # halt the Player: both halted, nothing changes yet (HALT alone keeps the levels)
    await h.must(host.pkt_run(False, 1))
    await ClockCycles(dut.clk, 10)
    assert pads() == (oe, out, uo), "HALT alone keeps push-pull levels"

    # an interrupted load: ONE accepted word of a new config (uio[0] now the Player's) is enough
    new = host.refasm.global_image({0: (2, 1), 2: (1, 2), 8: (1, 1), 1: (2, 1), 5: (3, 1)}, g=(5, 4, 0))
    await h.must(host.pkt_write_global(2, new[2]))
    await ClockCycles(dut.clk, 3)
    assert pads() == (0, 0, 0), f"released at once: {pads()}"

    # a wrong expected CRC: RUN refused, still nothing driven
    for p in host.load_system_packets(new, {0: ref, 1: ply}):
        if p[0] != ord("C") or p[1] != 0:
            await h.must(p)
    await h.must(host.pkt_crc(0, host.refasm.crc16(new) ^ 1))
    assert not await run_engine(h, 1), "a wrong global CRC"
    await ClockCycles(dut.clk, 30)
    assert pads() == (0, 0, 0), f"a refused RUN drives nothing: {pads()}"

    # the right CRC, only the Player runs: only the Player's pins, none of the Referee's, no G pulse
    await h.must(host.pkt_crc(0, host.refasm.crc16(new)))
    ply2 = assemble("        set  0, 0\n        set  1, 1\nloop:   jmp  loop\n", 1)
    for p in host.load_engine_packets(ply2, 1):
        await h.must(p)
    assert await run_engine(h, 1)
    await ClockCycles(dut.clk, 30)
    assert pads() == (0b11, 0b10, 0), f"the Player's uio[0] (low) and uio[1] only: {pads()}"

    # then the Referee too (a program without uio[0], now the Player's), on its own RUN: its pins and G come back
    ref2 = assemble("        set  2, 0\n        set  8, 1\n        halt\n", 0)
    for p in host.load_engine_packets(ref2, 0):
        await h.must(p)
    assert await run_engine(h, 0)
    await ClockCycles(dut.clk, 30)
    oe, out, uo = pads()
    assert oe == 0b100011 and out & 0b100011 == 0b10 and uo & 1, (bin(oe), bin(out), bin(uo))


@cocotb.test()
async def a_passed_run_releases_open_drain_pins(dut):
    """Post-tag diff 6 (owner, 19 Dec, after a review of diff 5): a pin that was push-pull and low when
    its engine halted, then made open-drain by a new config, must not hold its line low once the next
    RUN passes, even if the new program never touches it. HALT alone still keeps push-pull levels."""
    h = await start(dut)
    low = assemble("        set  3, 0\n        halt\n", 0)
    glob = host.refasm.global_image({3: (1, 1)})
    for p in host.load_system_packets(glob, {0: low}):
        await h.must(p)
    assert await run_engine(h, 0)
    await ClockCycles(dut.clk, 30)
    assert int(dut.uio_oe.value) >> 3 & 1 and not int(dut.uio_out.value) >> 3 & 1, "push-pull low, kept after HALT"
    idle = assemble("loop:   jmp  loop\n", 0)  # never touches uio[3]
    glob2 = host.refasm.global_image({3: (1, 2)})  # uio[3] now open-drain
    for p in host.load_system_packets(glob2, {0: idle}):
        await h.must(p)
    assert int(dut.uio_oe.value) == 0, "a new config: released"
    assert await run_engine(h, 0)
    await ClockCycles(dut.clk, 30)
    assert int(dut.uio_oe.value) >> 3 & 1 == 0, "the old low must not come back as an open-drain pull-down"


@cocotb.test(skip=SLOW_GL)
async def player_referee_instructions(dut):
    """The Player has no referee hardware; its referee instructions do what
    docs/isa-timing.md 0b diff 17 says: TRIG, REL and JUDGE do nothing, WAITS can only
    time out (T = 1), S is never set. A JUDGE on the Player produces no verdict, stats
    or VERDICT_OVF anywhere (not even in the Referee's FIFO), and the Player answers no
    drain, stats or LOST command. The program also runs past word 63 (by falling through).
    """
    h = await start(dut)
    src = """
        ldsr 0x11
        trig CH1, rise       ; no trigger on the Player
        rel
        tsget X, 0, rise     ; X <- 0
        judge 0, raw         ; nothing
        tmon 10us
        waits                ; S never comes: ends by the timeout
        jnt  bad
        js   bad
        push o               ; 0x11: WAITS timed out, S = 0
        jmp  far
bad:    ldsr 0xEE
        push o               ; (o: from SRO, where ldsr put it; ISA v1 A)
        halt
far:    nop
""" + "        nop\n" * 47 + """        ldsr 0x22           ; word 63
        push o               ; word 64: reached by falling through
        judge 1
        ldsr 0x33
        push o
        halt
"""
    img = assemble(src, 1)
    # the claimed-pin mask is empty; the Referee stays halted throughout
    for p in host.load_packets(host.refasm.global_image(), img, e=1):
        await h.must(p)
    await ClockCycles(dut.clk, 5)
    t_run = get_sim_time("ns")
    assert await run_engine(h, 1)
    first = await pop_out(h, e=1)
    t_first = get_sim_time("ns")
    assert first == 0x11, f"WAITS on the Player must time out with T = 1 and S = 0 (got {first:#04x})"
    assert t_first - t_run >= 10_000, "the WAITS waited for its whole 10 us timeout"
    assert await pop_out(h, e=1) == 0x22 and await pop_out(h, e=1) == 0x33, "words 63, 64.. ran in order"
    await ClockCycles(dut.clk, 20)
    st = await engine_status(h, 1)
    assert not st["running"] and not st["S"] and not st["verdict_ovf"] and not st["pin_fault"], st
    assert await h.drain() == [], "the Player's JUDGEs put nothing in the Referee's VERDICT FIFO"
    stats = await h.stats(0)
    assert stats == {"pass": 0, "viol": 0, "indet": 0, "min": 0, "max": 0, "poisoned": 0}, stats
    for p in (host.pkt_drain(8, e=1), host.pkt_stats_latch(0, e=1), host.pkt_lost(e=1)):
        assert (await h.transact(p))[0] == host.NAK


@cocotb.test(skip=SLOW_GL)
async def player_full_duplex_with_crc(dut):
    """RTL v1 slice 11 (ISA v1 A and C2) through the pins and the host port: for each byte the host
    pushes, the Player sends it on uio[0], MSB first, while it samples another byte from uio_in[1]
    (SRO and SRI at once), then sends the CRC-8 (x^8 + x^2 + x + 1) of the byte it sent (`sho 0,
    crc`). OUT gets the byte received (SRI) and then 0x5A (SRO: `push o`) if Z = 1, i.e. the CRC
    register is empty once its 8 bits are out. The CRC expected is a polynomial division done here."""
    h = await start(dut)
    src = """
        set  0, 1
        crcp 0x07, hi        ; CRC-8, left-aligned
wait:   pull hi
        je   wait
        bsc  sho, zeros      ; L follows the bits SHO sends
        mark
        set  0, 0            ; the sync the test waits for
        waitd 120            ; 2 us per bit
        ldrc 7
data:   sho  0, msb
        waitd 60
        shi  1, msb          ; the other way, in mid-bit
        waitd 60
        loop data
        push                 ; the byte received
        ldrc 7
crc:    sho  0, crc
        waitd 120
        loop crc
        ldsr 0x5A
        jnz  bad
        push o
        set  0, 1
        jmp  wait
bad:    halt
"""
    for p in host.load_packets(host.refasm.global_image({0: (2, 1)}), assemble(src, 1), e=1):
        await h.must(p)
    assert await run_engine(h, 1)
    rng = random.Random(11)
    bit_ns = 120 * P_NS

    async def far_end(rx):
        """The other end of the two wires: from the sync on, drive rx and sample the 16 bits sent."""
        await FallingEdge(dut.eng_pin0)
        await Timer(round(bit_ns), unit="ns")
        bits = []
        for k in range(16):
            dut.uio_rx1.value = rx >> (7 - k) & 1 if k < 8 else 1
            await Timer(round(0.75 * bit_ns), unit="ns")
            bits.append(int(dut.eng_pin0.value))
            await Timer(round(0.25 * bit_ns), unit="ns")
        return int("".join(map(str, bits)), 2)

    for tx in (0xA5, 0x01) if GL else (0xA5, 0x00, 0xFF, 0x01, 0x80, rng.randrange(256)):
        rx, rem = rng.randrange(256), tx << 8
        for k in range(15, 7, -1):  # the remainder of tx * x^8 divided by x^8 + x^2 + x + 1
            rem ^= (0x107 << (k - 8)) if rem >> k & 1 else 0
        wire = cocotb.start_soon(far_end(rx))
        await push_in(h, tx, 1)
        sent = await wire
        assert sent == (tx << 8 | rem), f"sent {sent:#06x}, want {tx:#04x} and its CRC-8 {rem:#04x}"
        got = [await pop_out(h, e=1), await pop_out(h, e=1)]
        assert got == [rx, 0x5A], f"OUT {got}, want the byte received {rx:#04x} and 0x5a (Z = 1)"


@cocotb.test()
async def pc_fault_halts_and_the_host_reads_it(dut):
    """ISA-V1-DIFF 7, post-tag diff 3 (owner, 2 Dec): a taken jump to a word at or above the
    engine's size halts the engine with the sticky PC_FAULT, never a silent restart. The image
    is made by hand (the assembler refuses such a target). The host reads PC_FAULT with 'Q' e 2,
    which clears it; the 'Q' e 0 status read (which clears the other sticky bits) leaves it set.
    Both engines, if they have fewer than 512 words (post-tag diff 4: a 9-bit target cannot miss
    a 512-word engine; the 112 / 96 variants run this test)."""
    h = await start(dut)
    for e in (0, 1):
        words = host.refasm.program_words(e)
        if words >= 512:
            continue
        img = assemble("        ldsr 0x5A\n        push o\nloop:   jmp  loop\n", e)
        img[2] = host.refasm.encode_word("jmp", {"a": words})  # the first word past the program
        for p in host.load_packets(host.refasm.global_image(), img, e=e):
            await h.must(p)
        assert await h.must(host.pkt_status(e=e, fault=True)) == 0x00, "no PC_FAULT before the RUN"
        assert await run_engine(h, e)
        assert await pop_out(h, e=e) == 0x5A, "the program ran up to the jump"
        await ClockCycles(dut.clk, 20)
        st = await engine_status(h, e)
        assert not st["running"] and not st["pin_fault"], st
        assert await h.must(host.pkt_status(e=e, fault=True)) == 0x80, f"engine {e}: PC_FAULT set, kept by 'Q' e 0"
        assert await h.must(host.pkt_status(e=e, fault=True)) == 0x00, f"engine {e}: 'Q' e 2 cleared it"
        assert not (await engine_status(h, e))["running"], "still halted"



@cocotb.test(skip=SLOW_GL)
async def bank_command_and_pages(dut):
    """Post-tag diff 4 (SRAM step 2) through the pins. 'H' e op bank: reset leaves both banks 0;
    op 1 sets one engine's bank and its ACK data is the bank, op 0 reads it back; the other
    engine's bank is separate; a RUN and the program's own HALT leave the bank as it was (host addressing state).
    A full image (P + 39 words, banked) loads, reads back at the first and last word of every bank
    and passes the RUN check, and the engine's computed CRC reads at image address 1023 (bank 3,
    'r' 0xFF). The program runs across pages: word 0 jumps to page 2, a BR there goes back to
    page 0 (the assembler inserts `br !c, skip; jmp`), and the two bytes it pushes come out."""
    h = await start(dut)
    for e in (0, 1):
        assert await h.must(host.pkt_bank(e)) == 0, f"engine {e}: bank 0 after reset"
    assert await h.must(host.pkt_bank(1, 2)) == 2
    assert await h.must(host.pkt_bank(1)) == 2 and await h.must(host.pkt_bank(0)) == 0, "per engine"
    await h.must(host.pkt_bank(1, 0))
    for e in (0, 1):
        words = host.refasm.program_words(e)
        far = min(300, words - 20)
        src = ("        jmp  far\n" + "back:   ldsr 0x99\n        push o\n        halt\n" + "        nop\n" * (far - 4)
               + "far:    ldsr 0x3C\n        push o\n        jnt  back\n")
        a = host.refasm.Assembler(host.CLOCK_HZ, e)
        img = a.image(a.assemble(src))
        assert (len([x for x in a.inserted if x["kind"] == "jump"]) == 1) == (words > 256), a.inserted
        for p in host.load_packets(host.refasm.global_image(), img, e=e):
            await h.must(p)
        assert await h.must(host.pkt_bank(e)) == 0, "a banked load leaves the bank at 0"
        for addr in sorted({0, 255, 256, 511, 512, len(img) - 1} & set(range(len(img)))):
            assert await h.read(1 + e, addr) == img[addr], f"engine {e} word {addr}"
        await h.must(host.pkt_bank(e, 3))  # the bank survives RUN and halt
        assert await run_engine(h, e), f"engine {e}: RUN refused"
        assert [await pop_out(h, e=e), await pop_out(h, e=e)] == [0x3C, 0x99], "page 0 -> 2 -> 0"
        await ClockCycles(dut.clk, 20)
        assert not (await engine_status(h, e))["running"], "halted at the end"
        assert await h.must(host.pkt_bank(e)) == 3, "RUN and HALT leave the bank alone"
        crc = await h.word16(host.pkt_read(1 + e, 0xFF, 0), host.pkt_read(1 + e, 0xFF, 1))  # bank 3: address 1023
        assert crc == host.refasm.crc16(img), f"engine {e}: computed CRC {crc:#06x}"
        await h.must(host.pkt_bank(e, 0))


Q_MISSED = bytes([0x51, 0, 3, 0])  # 'Q' 0 3: the four sticky `missed` flags, a pure read (post-tag diff 7)


async def spike(dut, ch):
    """One clock cycle high on judge channel ch's own pad (ui_in[4 + ch], low before and after)."""
    await FallingEdge(dut.clk)
    dut.ui_in_pins.value = 1 << (4 + ch)
    await FallingEdge(dut.clk)
    dut.ui_in_pins.value = 0
    await ClockCycles(dut.clk, 8)


@cocotb.test()
async def missed_flags_through_the_pins(dut):
    """Post-tag diff 7: the host reads which judge channels saw a pulse one sample long ('Q' 0 3, bit i =
    channel i). Each channel alone, from its own reset; then all four, one after the other. The read
    clears nothing. The Player has no judge channels (NAK), and there is no selector 4. No image is
    loaded, so this runs at gate level in little time."""
    for ch in range(4):
        h = await start(dut)
        assert await h.must(Q_MISSED) == 0, "no pulse yet"
        await spike(dut, ch)
        assert await h.must(Q_MISSED) == 1 << ch, f"channel {ch} alone"
        assert await h.must(Q_MISSED) == 1 << ch, "reading it does not clear it"
    for ch, want in ((1, 0b1010), (0, 0b1011), (2, 0b1111)):  # (channel 3 is still set)
        await spike(dut, ch)
        assert await h.must(Q_MISSED) == want
    assert (await h.transact(bytes([0x51, 1, 3, 0])))[0] == host.NAK, "the Player has no judge channels"
    assert (await h.transact(bytes([0x51, 0, 4, 0])))[0] == host.NAK, "there is no selector 4"
    assert await h.must(Q_MISSED) == 0b1111


@cocotb.test(skip=GL)  # (two image loads, a forced register: the gate-level half is the test above)
async def missed_flags_across_run_and_halt(dut):
    """Who clears the `missed` flags: the Referee's RUN and nothing else. Not HALT (so they can be read after a
    stop), not the Player's RUN, not a refused RUN, not the other status reads. And reading them ('Q' 0 3)
    leaves the port's overrun and the engine's own sticky bits for their own reads."""
    h = await start(dut)
    loop = "loop:   jmp  loop\n"
    imgs = {0: assemble("        pull\n" + loop, 0), 1: assemble(loop, 1)}  # (pull: IN is empty, IN_UNDERRUN)
    for p in host.load_system_packets(host.refasm.global_image(), imgs):
        await h.must(p)
    assert await run_engine(h, 0)
    assert await h.must(Q_MISSED) == 0
    for ch in (2, 0):
        await spike(dut, ch)
    assert await h.must(Q_MISSED) == 0b0101
    # the read leaves the other sticky state alone
    dut.user_project.u_host.overrun.value = 1
    await ClockCycles(dut.clk, 2)
    assert await h.must(Q_MISSED) == 0b0101
    assert await h.must(host.pkt_status(port=True)) == 0x80, "the port's overrun survived the read"
    assert await h.must(host.pkt_status(port=True)) == 0x00
    st = await engine_status(h, 0)
    assert st["in_underrun"], "the engine's sticky bits survived the read"
    assert await h.must(host.pkt_status(fault=True)) == 0x00
    assert await h.must(Q_MISSED) == 0b0101, "no other status read clears the flags"
    assert await run_engine(h, 1)
    assert await h.must(Q_MISSED) == 0b0101, "the Player's RUN keeps them"
    await h.must(host.pkt_run(False))
    assert await h.must(Q_MISSED) == 0b0101, "HALT keeps them"
    await h.must(host.pkt_crc(1, host.refasm.crc16(imgs[0]) ^ 1))
    assert not await run_engine(h, 0)
    assert await h.must(Q_MISSED) == 0b0101, "a refused RUN keeps them"
    await h.must(host.pkt_crc(1, host.refasm.crc16(imgs[0])))
    assert await run_engine(h, 0)
    assert await h.must(Q_MISSED) == 0, "the Referee's RUN clears them"


async def watch_i2c(dut, rises):
    """Record, for every SCL rise on the bus wires, the time since SDA's latest edge (ns),
    i.e. the true interval the Referee's tsget X, 0, last / tsget Y, 1, rise measures."""
    scl, sda = int(dut.scl_bus.value), int(dut.sda_bus.value)
    t_sda = None
    while True:
        await First(Edge(dut.scl_bus), Edge(dut.sda_bus))
        await ReadOnly()
        now = get_sim_time("ns")
        nscl, nsda = int(dut.scl_bus.value), int(dut.sda_bus.value)
        if nsda != sda:
            t_sda = now
        if nscl and not scl:
            rises.append(None if t_sda is None else now - t_sda)
        scl, sda = nscl, nsda


@cocotb.test(skip=SLOW_GL)
async def referee_judges_player_i2c(dut):
    """The Player speaks a bus and the Referee judges it, on one chip.

    The Player (engine 1) runs firmware/engine/i2c_controller.s on uio[2] (SCL) and
    uio[3] (SDA), open-drain, against the EEPROM model. The Referee (engine 0) watches
    the same wires through the judge-channel mux (channel 0 = uio_in[3] = SDA, channel 1 =
    uio_in[2] = SCL; not non-intrusive) and judges every SCL rise: the time since SDA's
    latest edge against Fast-mode tSU;DAT (min 100 ns, slot 0) and against a 1.26 us
    minimum (slot 1) that the bus meets on some rises and breaks on others. An
    independent monitor in the test records the true interval of every SCL rise from the
    bus wires; the Referee's stats must count exactly those rises, find no tSU;DAT
    violation, and agree with the truth on slot 1 (sound counts, decisive outside u + 1
    cycle of the bound, min / max m within u of the true extremes)."""
    h = await start(dut)
    referee = """
.bound 0, min, 100ns         ; Fast-mode tSU;DAT
.bound 1, min, 1260ns        ; a bound the bus meets on some rises and breaks on others
        trig CH1, rise       ; channel 1 = SCL
loop:   tmon 1023, x16
        waits
        jt   loop
        tsget X, 0, last     ; channel 0 = SDA: its latest edge before this SCL rise
        tsget Y, 1, rise
        resync               ; ISA v1 P: RUN starts poisoned
        judge 0, nonpass
        judge 1, none
        rel
        jmp  loop
"""
    img0 = assemble(referee, 0)
    img1 = assemble((FW / "i2c_controller.s").read_text(), 1)
    glob = host.refasm.global_image({2: (2, 2), 3: (2, 2)}, host.mux_config("0:uio3,1:uio2"))
    for p in host.load_system_packets(glob, {0: img0, 1: img1}):
        await h.must(p)
    t = I2CTarget(dut, addr=0x50)
    assert await run_engine(h, 0), "the Referee claims no pin"
    assert await run_engine(h, 1), "the Player claims uio[2], uio[3], which it owns"
    rises = []
    mon = cocotb.start_soon(watch_i2c(dut, rises))
    data = [0xA5, 0x3C] if GL else [0xA5, 0x00, 0xFF, 0x3C]
    assert await i2c_write(h, 0x50, 0x10, data, e=1) == [0] * (len(data) + 2), "every byte ACKed"
    assert await i2c_read(h, 0x50, 0x10, len(data), e=1) == data, "read back through a repeated START"
    await Timer(20, unit="us")
    mon.cancel()
    t.stop_model()
    assert not t.violations, "I2C Fast-mode timing: " + "; ".join(t.violations[:5])
    st = await engine_status(h, 0)
    assert st["running"] and not st["ni"], st

    # the truth, from the bus wires
    true = [x for x in rises if x is not None]
    assert len(true) == len(rises), "SDA moved (the first START) before the first SCL rise"
    n = len(true)
    s0, s1 = await h.stats(0), await h.stats(1)
    dut._log.info("referee on the player's bus: %d SCL rises, true setup %.0f..%.0f ns; slot 0 %s; slot 1 %s",
                  n, min(true), max(true), s0, s1)
    assert s0["pass"] + s0["viol"] + s0["indet"] == n, "one judgment per SCL rise"
    assert s1["pass"] + s1["viol"] + s1["indet"] == n
    assert s0["viol"] == 0 and s0["indet"] == 0, "the Player's controller meets tSU;DAT on every rise"
    assert await h.drain() == [], "judge 0, nonpass: no non-PASS verdict"
    N = 1260.0  # between the ACK bits (setup ~1.20 us) and the controller's own (~1.32 us)
    must_pass = sum(x >= N + (U + 1) * P_NS for x in true)
    must_viol = sum(x <= N - (U + 1) * P_NS for x in true)
    assert must_pass > 0 and must_viol > 0, f"the 1.26 us bound must split the rises: {sorted(true)}"
    assert must_pass <= s1["pass"] <= sum(x >= N for x in true), (s1, must_pass)
    assert must_viol <= s1["viol"] <= sum(x < N for x in true), (s1, must_viol)
    to_s = lambda v: v - 0x10000 if v & 0x8000 else v  # noqa: E731
    if host.refasm.stats_minmax():  # (variant C has no min / max counters)
        assert abs(to_s(s1["min"]) * P_NS - min(true)) < U * P_NS and abs(to_s(s1["max"]) * P_NS - max(true)) < U * P_NS, s1
    assert await h.must(host.pkt_lost()) == 0, "no trigger lost at 400 kHz"


@cocotb.test(skip=GL)  # (two more image loads, no hardware the other tests don't reach)
async def timing_sweep_finds_a_devices_limit(dut):
    """tools/shmoo.py on the chip: the Player sweeps a pulse width, a device on the wires accepts pulses
    longer than a limit only it knows, the Referee measures what reached the pin. The bracket the tool
    reports must hold the device's true limit, and its word on a claim must be right: for a claim well
    above the limit, one well below, and one so close that nothing can be said."""
    h = await start(dut)
    dut.uio_rx1.value = 0
    rng = random.Random(4)
    limit = {"ns": 0.0}

    async def device():
        while True:
            await FallingEdge(dut.eng_pin0)
            t = get_sim_time("ns")
            await RisingEdge(dut.eng_pin0)
            ok = get_sim_time("ns") - t >= limit["ns"]
            await Timer(50, unit="ns")
            dut.uio_rx1.value = int(ok)
            await Timer(1500, unit="ns")
            dut.uio_rx1.value = 0

    async def sweep(widths, claim):
        s, answer = shmoo.session(widths, claim), None
        try:
            while True:
                answer = (await h.transact(s.send(answer)))[:2]
                answer = (answer[0] == host.ACK, answer[1])
        except StopIteration as done:
            return done.value

    async def pad():  # the pin's own level comes back to the chip's input, as on a real bidirectional pad
        while True:
            await Edge(dut.eng_pin0)
            dut.uio_in_pins.value = int(dut.eng_pin0.value)

    if not host.refasm.stats_minmax():  # variant C: the tool must refuse, not read zeros
        try:
            next(shmoo.session([20], 320.0))
        except host.HostError as e:
            dut._log.info("refused: %s", e)
            return
        raise AssertionError("a sweep without min / max counters")
    tasks = [cocotb.start_soon(device()), cocotb.start_soon(pad())]
    # What an interrupted run leaves behind: answers nobody read, and a byte the Player never took
    for p in host.load_packets(host.refasm.global_image(), assemble("        ldsr 0x77\n        push o\n        push o\n        halt\n", 1), e=1):
        await h.must(p)
    assert await run_engine(h, 1)
    await ClockCycles(dut.clk, 20)
    await h.must(host.pkt_push(0xEE, 1))
    limit["ns"] = rng.uniform(235, 285)
    mid = round(limit["ns"] / P_NS)
    rows = await sweep(list(range(mid - 3, mid + 4)), 250.0)
    low, high = shmoo.bracket(rows)
    assert low * P_NS < limit["ns"] <= high * P_NS, (low, high, limit)
    assert high - low <= 2 * shmoo.U + 1, "one step, and the uncertainty on both sides"
    assert all(r["min"] == r["max"] == r["w"] for r in rows), "the Player's pulses are exact, and read exactly"
    for r in rows:  # the Referee's own verdicts on these pulses, against the 250 ns bound it was given
        assert not (r["viol"] and r["w"] * P_NS >= 250) and not (r["pass"] and r["w"] * P_NS < 250), r
    for claim, want in ((320.0, "holds"), (200.0, "is broken"), (limit["ns"] + 3, "CAN'T TELL")):
        text = shmoo.report(rows, claim)
        assert want in text.splitlines()[-1], text
    dut._log.info("device limit %.1f ns\n%s", limit["ns"], shmoo.report(rows, 320.0))
    for t in tasks:
        t.cancel()
    # Nothing connected: an answer line stuck high is an error, one stuck low supports no claim
    tasks = [cocotb.start_soon(pad())]
    dut.uio_rx1.value = 1
    try:
        await sweep([mid, mid + 1], 250.0)
        raise AssertionError("a stuck answer line was taken for a device")
    except host.HostError as e:
        assert "before a pulse" in str(e), e
    dut.uio_rx1.value = 0
    rows = await sweep([mid, mid + 1], 250.0)
    assert "CAN'T TELL" in shmoo.report(rows, 250.0).splitlines()[-1] and "check the wiring" in shmoo.report(rows, 250.0)
    tasks[0].cancel()


@cocotb.test(skip=SLOW_GL)
async def referee_i2c_fast_mode_through_the_pins(dut):
    """The I2C Fast-mode referee (spike/firmware/i2c_fm_referee.s as written: eight of the nine
    rules, STATELESS, every SCL edge plus START and STOP as events) on the chip, through its pins.

    The host loads the program over the UART and runs it; the test drives SDA (ui_in[4]) and SCL
    (ui_in[5]) with the spike's I2C traffic (spike/tests/test_ref_i2c.py): legal transfers, then
    transfers with intervals down to half their minimum, then transfers with 1-5 cycle glitches,
    every edge in the middle of a clock cycle. Afterwards the host reads the counters of the nine
    rule slots (PASS, VIOLATION, CAN'T TELL, min, max, poisoned) and LOST.

    The expected counts come from the reference model run on the same waveform (the spike's runner
    makes every JUDGE raw, which changes what is pushed, not the counters or the timing), and the test first
    checks every one of the model's verdicts with the spike's independent oracle (the rules and true
    intervals read from the waveform alone): a PASS or VIOLATION must name a pair of edges the oracle
    found and give the answer its true interval gives. The chip's counters must then equal those
    verdicts' counts exactly; this checks the chip's verdicts per rule slot, not one by one. (The engine lockstep compares every
    verdict of the same program cycle by cycle; this test adds the real pins, the input
    synchronizers, the pin mux, the image load over the host UART and the host's counter reads.)"""
    for p in (str(ROOT / "spike" / "tests"), str(ROOT / "spike")):
        if p not in sys.path:
            sys.path.insert(0, p)
    import asm_v1  # noqa: E402
    import test_ref_i2c as ri  # noqa: E402

    words = host.refasm.program_words(0)
    rng = random.Random(4242)
    n = (2, 2, 2) if GL else (4, 6, 4)
    sda, scl = ri.i2c_wave(rng, n[0], 0.0)
    for spread, k, glitches in ((0.5, n[1], 0), (0.3, n[2], 3 * n[2])):
        s, c = ri.i2c_wave(rng, k, spread)
        if glitches:
            s, c = ri.glitchy(s, c, rng, glitches)
        sda, scl = sda + s, scl + c

    # the expected verdicts: the model on this waveform, every verdict checked against the oracle
    a_m, md, _, verdicts = ri.run_referee(sda, scl, ri.PK, depth=2, words=words)
    exp = ri.oracle_for(ri.PK, sda, scl)
    ri.check(a_m, exp, verdicts, ri.VARIANTS[ri.PK], latency=ri.LATENCY * 3, due=ri.judge_due(scl, exp))
    rules = sorted(ri.VARIANTS[ri.PK])
    kinds = {v: sum(x["v"] == v for x in verdicts) for v in ("PASS", "VIOL", "INDET")}
    assert kinds["PASS"] > 20 and kinds["VIOL"] > 5, kinds

    # the chip: the program as written (no raw m: the counters are the check)
    a = asm_v1.Assembler(CLOCK_HZ, words)
    img = a.image(a.assemble((ROOT / "spike" / "firmware" / ri.PK).read_text()))
    h = await start(dut)
    dut.ui_in_pins.value = (1 << 4) | (1 << 5)  # the bus idles high
    await h.load(host.refasm.global_image(), img)
    assert await h.run(), "RUN of i2c_fm_referee.s refused"
    await ClockCycles(dut.clk, 300)
    await FallingEdge(dut.clk)  # every edge mid-cycle: the chip samples it at the next rising edge
    prev = None
    for lv in zip(sda, scl):
        if lv != prev:
            dut.ui_in_pins.value = (lv[0] << 4) | (lv[1] << 5)
            prev = lv
        await FallingEdge(dut.clk)
    await ClockCycles(dut.clk, 200)

    st = await engine_status(h, 0)
    assert st["running"] and st["ni"], st  # NI: it judges input-only pins (ui_in), so it cannot disturb the bus
    slots = rules if not GL else [0, 1, 3, 4]  # (at gate level: the slots with the most verdicts)
    minmax = host.refasm.stats_minmax()  # variant C has no min / max counters: they read 0
    for b in slots:
        got = await h.stats(b)
        want = dict(zip(["pass", "viol", "indet", "min", "max", "poisoned"],
                        [md.stats[b][0], md.stats[b][1], md.stats[b][2],
                         ((md.stats[b][3] or 0) & 0xFFFF) if minmax else 0,
                         ((md.stats[b][4] or 0) & 0xFFFF) if minmax else 0, md.stats[b][5]]))
        mine = [x for x in verdicts if x["b"] == b]
        assert [want["pass"], want["viol"], want["indet"]] == [sum(x["v"] == v for x in mine) for v in ("PASS", "VIOL", "INDET")]
        assert got == want, f"rule {ri.RULES[b]} (slot {b}): chip {got}, the model's checked verdicts {want}"
    lost = await h.must(host.pkt_lost())
    assert lost == min(md.lost, 255), f"LOST: chip {lost}, model {md.lost}"
    dut._log.info("i2c_fm_referee through the pins: %d cycles of traffic, %d verdicts %s, LOST %d; "
                  "chip counters == the checked verdicts on slots %s", len(sda), len(verdicts), kinds, lost, slots)


# -----------------------------------------------------------------------------
# Protocol pairs: the Player speaks a protocol, the Referee judges the same wires
# -----------------------------------------------------------------------------


async def bus_cycles(dut, nets, devices):
    """Join the chip's uio pads to nets and devices, every clock cycle: nets {name: (uio number, pull)},
    devices from spike/bench.py. A net is 0 if the chip or a device drives 0, else its pull (or the chip's
    level). Every net's level per cycle is kept in the returned dict as it runs."""
    waves = {n: [] for n in nets}

    async def run():
        c, rest = 0, 0xFF
        while True:
            await FallingEdge(dut.clk)
            out, oe, pads = int(dut.uio_out.value), int(dut.uio_oe.value), rest
            level, driven = {}, [d.drive(c) for d in devices]
            for n, (bit, pull) in nets.items():
                drv = [x[n] for x in driven if x.get(n) is not None] + ([out >> bit & 1] if oe >> bit & 1 else [])
                assert len(set(drv)) < 2, f"net {n}: two levels driven at once"
                level[n] = drv[0] if drv else pull
                pads = pads & ~(1 << bit) | level[n] << bit
                waves[n].append(level[n])
            dut.uio_in_pins.value, dut.uio_rx1.value = pads, pads >> 1 & 1
            for d in devices:
                d.sample(c, level)
            c += 1
    return waves, cocotb.start_soon(run())


async def load_pair(h, program, pins, contract_name, mux, report="all", equ=None, text=None):
    """The Player with firmware/protocols/<program> (or the source `text`; its .equ values replaced by `equ`), the
    Referee with the compiled contracts/<name>.yaml: loaded, not started (run_pair)."""
    import contract
    from bench import set_equ
    prog = contract.Program(contract.Contract((ROOT / "contracts" / f"{contract_name}.yaml").read_text()),
                            words=host.refasm.program_words(0), report=report)
    img1 = assemble(set_equ(text if text is not None else (ROOT / "firmware" / "protocols" / program).read_text(), equ), 1)
    glob = host.refasm.global_image({p: (2, m) for p, m in pins.items()}, host.mux_config(mux))
    for p in host.load_system_packets(glob, {0: prog.asmb.image(prog.words), 1: img1}):
        await h.must(p)
    for r in prog.rules:  # the counters outlive a RUN: a second pass would start with the first one's
        await h.must(host.pkt_stats_clear(prog.idx[r.name]))
    return prog


async def run_pair(h):
    assert await run_engine(h, 0) and await run_engine(h, 1)


async def rule_counts(h, prog):
    return {r.name: await h.stats(prog.idx[r.name]) for r in prog.rules}


@cocotb.test(skip=GL)  # (cycle by cycle in Python: too slow at gate level; no hardware the other tests miss)
async def can_spoken_and_judged(dut):
    """CAN on the chip: the host feeds frames over its serial port, the Player sends them at 500 kbit/s to
    a CAN node that acknowledges, the Referee judges the bus with the compiled contract. Then a node that
    breaks the stuffing rule, and one that starts too early: the Referee must say so."""
    if host.refasm.program_words(1) < 256:
        dut._log.info("the CAN transmitter needs 215 words, this variant's Player has %d", host.refasm.program_words(1))
        return
    sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
    import test_proto_can as tp
    h = await start(dut)
    node = tp.CanRx("can", tp.BIT, tol=tp.GRID)
    puller = tp.Puller("can", [])
    prog = await load_pair(h, "can_tx.s", {0: 2, 1: 1}, "can_500k", "0:uio0")
    waves, task = await bus_cycles(dut, {"can": (0, 1), "s": (1, 1)}, [node, puller])
    await ClockCycles(dut.clk, 10)
    await run_pair(h)
    frames = [(0x123, [0x11, 0x22, 0x33]), (0x000, [0] * 8), (0x7FF, [0xFF] * 8)]
    for f in frames:
        for byte in tp.host_bytes(*f):
            await push_in(h, byte, e=1)
        assert await pop_out(h, e=1) == tp.OK
    await ClockCycles(dut.clk, 12 * tp.BIT)
    assert node.errors == [] and node.frames == frames
    good = await rule_counts(h, prog)
    assert all(s["viol"] == 0 and s["pass"] > 0 for s in good.values()), good
    t = tp.judged("can_500k", waves["can"])  # the reference model on the recorded bus
    assert {r: (s["pass"], s["viol"], s["indet"]) for r, s in good.items()} == {r: (k["PASS"], k["VIOL"], k["CANT"]) for r, k in t.items()}, (good, t)
    if tp.have_sigrok():
        assert tp.decoded(waves["can"]) == [(i, d, True) for i, d in frames]
    now = len(waves["can"])
    puller.spans = [(now + 100, now + 100 + 6 * tp.BIT), (now + 100 + 13 * tp.BIT, now + 100 + 14 * tp.BIT)]
    await ClockCycles(dut.clk, 30 * tp.BIT)
    bad = await rule_counts(h, prog)
    assert bad["dom_max"]["viol"] == 1 and bad["idle"]["viol"] == 1 and bad["dom_min"]["viol"] == 0, bad
    assert await h.must(host.pkt_lost()) == 0
    dut._log.info("CAN: %d frames, %s; then two faults: %s", len(frames), good, bad)
    task.cancel()


@cocotb.test(skip=GL)
async def ws2812_spoken_and_judged(dut):
    h = await start(dut)
    prog = await load_pair(h, "ws2812_tx.s", {0: 1}, "ws2812", "0:uio0", report="nonpass")
    waves, task = await bus_cycles(dut, {"din": (0, 0)}, [])
    try:
        assert await run_engine(h, 1)
        await ClockCycles(dut.clk, host.refasm.program_words(1) + 120)
        assert await run_engine(h, 0)
        await ClockCycles(dut.clk, host.refasm.program_words(0) + 120)
        for frame in ([2, 255, 0, 0, 18, 52, 86], [1, 0, 0, 0]):
            for byte in frame:
                await push_in(h, byte, e=1)
            assert await pop_out(h, e=1) == 0
        counts = await rule_counts(h, prog)
        expected = dict(high_min=72, high_max=72, low_min=70, low_max=70, reset=1)
        assert {r: s["pass"] for r, s in counts.items()} == expected, counts
        assert all(s["viol"] == s["indet"] == 0 for s in counts.values()), counts
        assert await h.must(host.pkt_lost()) == 0
        assert not (await engine_status(h, 0))["verdict_ovf"]
    finally:
        task.cancel()

def from_the_command_line(*args):
    """What `referee_host.py ARGS` sends, in order: packets (bytes) and waits (seconds). The tool runs as
    it is; only its serial port is replaced, by one that says yes to everything."""
    import time
    sent, sleep, port = [], time.sleep, host.Referee

    class Recorder(host.Referee):
        def __init__(self, _port, engine=0):
            self.e = engine

        def transact(self, pkt, extra=0):
            sent.append(bytes(pkt))
            return True, 0, b""
    host.Referee, time.sleep = Recorder, sent.append
    try:
        host.main(["--port", "none", *args])
    finally:
        host.Referee, time.sleep = port, sleep
    return sent


async def loopback(dut):
    """uio[0] reads back what the chip drives; pulled low while nobody drives it."""
    while True:
        await First(Edge(dut.uio_out), Edge(dut.uio_oe))
        await Timer(1, unit="ns")
        dut.uio_in_pins.value = int(dut.uio_out.value) & int(dut.uio_oe.value) & 1


@cocotb.test(skip=GL)
async def load2_from_the_command_line_judges_a_line_that_rests_low(dut):
    """`load2 contracts/ws2812.yaml firmware/protocols/ws2812_tx.s --pin1 0:pp --mux 0:uio0 --run`, packet by
    packet as the tool sends it, then one pixel. DIN is push-pull and rests low: it is high for one clock when
    the Player starts, and a Referee that already watched would be blinded (until 21 December load2 started it
    first: 0 PASS, 48 CAN'T TELL). The counters must show every bit judged, and with the default reporting no
    verdict is dropped."""
    h = await start(dut)
    task = cocotb.start_soon(loopback(dut))
    pair = [str(ROOT / "contracts/ws2812.yaml"), str(ROOT / "firmware/protocols/ws2812_tx.s"), "--pin1", "0:pp", "--mux", "0:uio0"]
    try:
        for step in from_the_command_line("load2", *pair, "--run"):
            if isinstance(step, bytes):
                await h.must(step)
            else:
                await Timer(round(step * 1e9), unit="ns")
        for byte in (1, 0x12, 0x34, 0x56):
            await push_in(h, byte, e=1)
        assert await pop_out(h, e=1) == 0, "the frame was sent whole"
        import contract
        prog = contract.Program(contract.Contract(Path(pair[0]).read_text()), words=host.refasm.program_words(0))
        got = {r: (s["pass"], s["viol"], s["indet"]) for r, s in (await rule_counts(h, prog)).items()}
        assert got == dict(high_min=(24, 0, 0), high_max=(24, 0, 0), low_min=(23, 0, 0), low_max=(23, 0, 0), reset=(0, 0, 0)), got
        st = await engine_status(h, 0)
        assert st["running"] and not st["verdict_ovf"], st
        assert await h.drain() == [], "nonpass: no PASS verdict is streamed"
    finally:
        task.cancel()


@cocotb.test(skip=GL)
async def the_same_bytes_with_three_stop_bits(dut):
    """tools/experiment_stop_bit.py on the chip: one load of both engines, then the same two UART bytes three
    times, with a stop bit of four fifths of a bit, of 98% (the limit) and of a whole bit between them. An
    ordinary UART decoder, on the level of the pad, accepts all three. The Referee streams what is not a PASS:
    exactly one VIOLATION, exactly one CAN'T TELL, nothing."""
    import experiment_stop_bit as demo
    h = await start(dut)
    task = cocotb.start_soon(loopback(dut))
    glob, _, prog = demo.images()
    import contract
    prog = contract.Program(contract.Contract(demo.CONTRACT.read_text()), words=host.refasm.program_words(0), report="nonpass")
    player = assemble(demo.PROGRAM.read_text(), 1)
    for p in host.load_system_packets(glob, {0: prog.asmb.image(prog.words), 1: player}):
        await h.must(p)
    slot, wave = prog.idx[demo.RULE], []

    async def record():
        while True:
            await FallingEdge(dut.clk)
            wave.append(int(dut.uio_out.value) & int(dut.uio_oe.value) & 1)

    async def transmit(variant):
        for byte in (variant, *demo.DATA):
            await push_in(h, byte, e=1)
        assert await pop_out(h, e=1) == 0
        await ClockCycles(dut.clk, 200)
    try:
        assert await run_engine(h, 1)
        await Timer(1, unit="us")
        assert await run_engine(h, 0)
        await transmit(2)  # (the first edge after the RUN has nothing before it: CAN'T TELL, once)
        await h.drain()
        for variant, (length, want) in enumerate(zip(demo.STOPS, demo.WANT, strict=True)):
            await h.must(host.pkt_stats_clear(slot))
            wave.clear()
            rec = cocotb.start_soon(record())
            await transmit(variant)
            rec.cancel()
            level = [1] * 600 + wave + [1] * 6000
            assert demo.uart_bytes(level) == [(b, True) for b in demo.DATA], "an ordinary decoder accepts it"
            assert demo.stop_bit(level)[1] == length
            got = [v for v, _ in host.split_verdicts(await h.drain())]
            assert [v["verdict"] for v in got] == ([] if want == "PASS" else [want]), (variant, got)
            assert all(v["b"] == slot and not (v["FX"] or v["FY"] or v["ORD"] or v["TAG"] or v["P"]) for v in got), got
            s = await h.stats(slot)
            assert (s["viol"], s["indet"]) == (int(want == "VIOLATION"), int(want == "INDETERMINATE")) and s["pass"] >= 13, s
            assert s["min"] == min(length, 521), s
            dut._log.info("stop bit %d cycles: decoded %s, Referee %s", length, demo.uart_bytes(level), want)
    finally:
        task.cancel()


@cocotb.test(skip=GL)
async def a_blinded_line_is_named_and_recovered(dut):
    """tools/health.py's check and recovery, packet by packet, on the chip: SPI at a legal rate, one pulse of one
    clock on SCK, the same traffic again. On a chip with the `missed` flags ('Q' 0 3, post-tag diff 7) the host
    learns which line it is; on one without, that it cannot be known. After the RUN it judges again, and the
    counters have gone on."""
    import contract
    h = await start(dut)
    cs, sck = 0x10, 0x20
    dut.ui_in_pins.value = 0x80 | cs
    prog = contract.Program(contract.Contract((ROOT / "contracts/spi.yaml").read_text()), words=host.refasm.program_words(0), report="none")
    await h.load(host.refasm.global_image({}), prog.asmb.image(prog.words))
    assert await h.run()

    async def level(pins, cycles):
        await FallingEdge(dut.clk)
        dut.ui_in_pins.value = 0x80 | pins
        await ClockCycles(dut.clk, cycles)

    async def frame():
        await level(0, 60)
        for _ in range(16):
            await level(sck, 24)
            await level(0, 35)
        await level(0, 30)
        await level(cs, 120)

    async def tch():
        s = await h.stats(prog.idx["tCH"])
        return s["pass"], s["viol"], s["indet"]
    has_flags = hasattr(dut.user_project.u_host, "missed")
    ask = bytes([0x51, 0, 3, 0])
    await frame()
    assert await tch() == (16, 0, 0)
    status, flags, _ = await h.transact(ask)
    assert (status, flags) == ((host.ACK, 0) if has_flags else (host.NAK, 0x51))
    await level(cs | sck, 1)
    await level(cs, 60)
    await frame()
    assert await tch() == (16, 0, 16), "blinded: the same legal clocks get CAN'T TELL"
    status, flags, _ = await h.transact(ask)
    assert (status, flags) == ((host.ACK, 1 << prog.c.ch("SCK")) if has_flags else (host.NAK, 0x51))
    await h.must(host.pkt_run(False))
    assert await h.run()
    await frame()
    assert await tch() == (32, 0, 16), "it judges again, and the counters went on"
    if has_flags:
        assert await h.must(ask) == 0
    dut._log.info("'Q' 0 3 on this chip: %s", "yes" if has_flags else "no")


@cocotb.test(skip=GL)
async def onewire_spoken_and_judged(dut):
    sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
    import test_proto_onewire as tp
    h = await start(dut)
    prog = await load_pair(h, "onewire_master.s", {0: 2}, "onewire", "0:uio0", report="nonpass")
    node = tp.Target(1, [0xa5])
    waves, task = await bus_cycles(dut, {"dq": (0, 1)}, [node])
    try:
        assert await run_engine(h, 1)
        await ClockCycles(dut.clk, host.refasm.program_words(1) + 120)
        await push_in(h, tp.RESET, e=1)
        assert await pop_out(h, e=1) == 1
        assert await run_engine(h, 0)
        await ClockCycles(dut.clk, host.refasm.program_words(0) + 120)
        assert await serial_byte(h, 0x33, cmd=tp.X, e=1) == 0x33
        assert node.written == tp.bits([0x33])
        counts = await rule_counts(h, prog)
        expected = dict(low_min=8, one_max=4, zero_min=4, low_max=8, recovery=7)
        assert {r: s["pass"] for r, s in counts.items()} == expected, counts
        assert all(s["viol"] == s["indet"] == 0 for s in counts.values()), counts
        assert await h.must(host.pkt_lost()) == 0
        assert not (await engine_status(h, 0))["verdict_ovf"]
        await h.must(host.pkt_run(False, 0))
        assert await serial_byte(h, 0xff, cmd=tp.X, e=1) == 0xa5
        if tp.have_sigrok():
            assert tp.decoded(waves["dq"]) == ["Reset", "Presence: true"] + [
                f"Bit: {x}" for x in tp.bits([0x33, 0xa5])]
    finally:
        task.cancel()

@cocotb.test(skip=GL)
async def usb_ls_spoken_and_judged(dut):
    sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
    import test_proto_usb_ls as tp
    h = await start(dut)
    waves, task = await bus_cycles(dut, {"dp": (0, 0), "dm": (1, 1)}, [])
    try:
        for name, expected in [
            ("usb_ls", dict(k_min=22, k_max=22, j_min=20, j_max=20)),
            ("usb_ls_eop", dict(dm_high_min=21, dm_high_max=21, dm_low_min=23, dm_low_max=23,
                                after_k_min=1, after_k_max=1, after_j_min=1, after_j_max=1)),
        ]:
            prog = await load_pair(h, "usb_ls_tx.s", {0: 1, 1: 1}, name, "0:uio0,1:uio1",
                                   report="nonpass")
            for slot in range(16):  # load and RUN keep the stats: each contract counts from zero
                await h.must(host.pkt_stats_clear(slot))
            assert await run_engine(h, 1)
            await ClockCycles(dut.clk, host.refasm.program_words(1) + 120)
            assert await run_engine(h, 0)
            await ClockCycles(dut.clk, host.refasm.program_words(0) + 120)
            for value in (0xff, 0xf9):
                start_at = len(waves["dp"])
                packet = tp.data0([value])
                for byte in [len(packet), *packet]:
                    await push_in(h, byte, e=1)
                assert await pop_out(h, e=1) == 0
                w = list(zip(waves["dp"][start_at:], waves["dm"][start_at:]))
                tp.check_wire(w, packet)
                if tp.have_sigrok():
                    assert f"Databyte: {value:02X}" in tp.decoded(w, "usb_packet")
            counts = await rule_counts(h, prog)
            assert {r: s["pass"] for r, s in counts.items()} == expected, counts
            assert all(s["viol"] == s["indet"] == 0 for s in counts.values()), counts
            assert await h.must(host.pkt_lost()) == 0
            assert not (await engine_status(h, 0))["verdict_ovf"]
    finally:
        task.cancel()

@cocotb.test(skip=GL)
async def spi_three_outcomes(dut):
    import contract
    import experiment_b as demo

    h = await start(dut)
    dut.ui_in_pins.value = 0xd0
    prog = contract.Program(contract.Contract((ROOT / "contracts/spi.yaml").read_text()),
                            report="none", words=host.refasm.program_words(0))
    await h.load(host.refasm.global_image({}), prog.asmb.image(prog.words))
    assert await h.run()
    slot = prog.idx["tCH"]
    for high, expected in [(21, (128, 0, 0)), (15, (0, 128, 0)), (9, (0, 0, 128))]:
        # RUN does not clear counters. Keep the same image running throughout.
        await h.must(host.pkt_stats_clear(slot))
        trace = demo.stimulus(high)
        assert demo.oracle(trace)[0] == high
        for pins in trace:
            await FallingEdge(dut.clk)
            dut.ui_in_pins.value = pins
        await ClockCycles(dut.clk, 2)
        s = await h.stats(slot)
        assert (s["pass"], s["indet"], s["viol"]) == expected, (high, s)
        assert s["poisoned"] == 0
        assert await h.must(host.pkt_lost()) == 0
        st = await engine_status(h, 0)
        assert st["running"] and not st["verdict_ovf"], st

@cocotb.test(skip=GL)
async def ps2_spoken_and_judged(dut):
    sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
    import test_proto_ps2 as tp

    h = await start(dut)
    dut.uio_in_pins.value = 1
    dut.uio_rx1.value = 1
    for name, expected in [
        ("ps2", dict(low_min=33, low_max=33, high_min=30, high_max=30,
                     setup_min=33, setup_max=18, hold_min=15, idle_min=2)),
        ("ps2_host", dict(low_min=12, low_max=11, high_min=10, high_max=10, inhibit=1)),
    ]:
        prog = await load_pair(h, "ps2_device.s", {0: 2, 1: 2}, name, "0:uio0,1:uio1",
                               report="nonpass")
        for slot in range(16):  # load and RUN keep the stats: each contract counts from zero
            await h.must(host.pkt_stats_clear(slot))
        await run_pair(h)
        node = tp.Host(0xed)
        waves, task = await bus_cycles(dut, {"clk": (0, 1), "data": (1, 1)},
                                       [] if name == "ps2" else [node])
        try:
            if name == "ps2":
                await ClockCycles(dut.clk, 3600)
                values = [0x15, 0xf0, 0x15]
                for value in values:
                    await push_in(h, value, e=1)
                for _ in values:
                    assert await pop_out(h, e=1) == 0
                clk, data = list(waves["clk"]), list(waves["data"])
                tp.check_tx(clk, data, values)
                if tp.have_sigrok():
                    falls = tp.edges(clk)[::2]
                    for i, value in enumerate(values[:-1]):
                        window = slice(falls[i * 11] - 1800, falls[(i + 1) * 11] + 600)
                        fields = tp.decoded(clk[window], data[window])
                        assert f"Data: {value:02x}" in fields and "Parity OK" in fields
            else:
                assert await pop_out(h, e=1) == 1
                assert await pop_out(h, e=1) == 0xed
                assert node.samples == tp.frame(0xed)[1:] + [0]
            counts = await rule_counts(h, prog)
            assert {r: s["pass"] for r, s in counts.items()} == expected, counts
            assert all(s["viol"] == s["indet"] == 0 for s in counts.values()), counts
            assert await h.must(host.pkt_lost()) == 0
            assert not (await engine_status(h, 0))["verdict_ovf"]
        finally:
            task.cancel()

@cocotb.test(skip=GL)
async def dht22_spoken_and_judged(dut):
    sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
    import test_proto_dht22 as tp

    h = await start(dut)
    dut.uio_in_pins.value = 1
    prog = await load_pair(h, "dht22.s", {0: 2}, "dht22", "0:uio0", report="nonpass")
    assert await run_engine(h, 1)
    data = tp.packet(658, -123)
    for byte in data:
        await push_in(h, byte, e=1)
    peer = tp.Host()
    waves, task = await bus_cycles(dut, {"dq": (0, 1)}, [peer])
    try:
        # Fixed synthetic timing only. The fast UART starts the Referee
        # within the response high, 110..190 us after host release.
        await ClockCycles(dut.clk, peer.release + 130 * tp.US)
        assert await run_engine(h, 0)
        ones = sum(bin(x).count("1") for x in data)
        end = peer.release + (190 + 40 * 76 + 44 * ones) * tp.US
        await ClockCycles(dut.clk, end + 5 * tp.US - len(waves["dq"]))
        await h.must(host.pkt_run(False, 0))  # stop during 50 us trailing low
        assert await pop_out(h, e=1) == 0
        assert peer.read() == data
        w = list(waves["dq"])
        tp.check_trace(w, data)
        if tp.have_sigrok():
            assert "Checksum: OK" in tp.decoded(w)
        counts = await rule_counts(h, prog)
        expected = dict(low_min=40, low_max=40, high_min=40, high_max=40, zero_max=24, one_min=16)
        assert {r: s["pass"] for r, s in counts.items()} == expected, counts
        assert all(s["viol"] == s["indet"] == 0 for s in counts.values()), counts
        assert await h.must(host.pkt_lost()) == 0
        assert not (await engine_status(h, 0))["verdict_ovf"]
    finally:
        task.cancel()

    # Same Player image and pin configuration, reverse roles.
    sensor = tp.Sensor(data)
    waves, task = await bus_cycles(dut, {"dq": (0, 1)}, [sensor])
    try:
        await push_in(h, 0xff, e=1)
        result = [await pop_out(h, timeout_us=3000, e=1) for _ in range(6)]
        assert result == data + [0]
        tp.check_trace(list(waves["dq"]), data)
    finally:
        task.cancel()

@cocotb.test(skip=GL)
async def sent_spoken_and_judged(dut):
    sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
    import test_proto_sent as tp

    h = await start(dut)
    dut.uio_in_pins.value = 0xff
    prog = await load_pair(h, "sent_tx.s", {0: 1}, "sent", "0:uio0", report="nonpass")
    assert await run_engine(h, 1)  # idle high before monitoring
    waves, task = await bus_cycles(dut, {"tx": (0, 1)}, [])
    try:
        assert await run_engine(h, 0)
        frames = [(0, [1, 2, 3, 4, 5, 6]), (7, [8, 9, 10, 11, 12, 13]), (14, [15] * 6)]
        stream = [n for s, d in frames for n in tp.frame(s, d)]
        for n in stream:
            await push_in(h, n, e=1)
        assert [await pop_out(h, e=1) for _ in frames] == [0, 0, 0]
        await ClockCycles(dut.clk, 100)
        w = list(waves["tx"])
        assert tp.decode(w) == frames
        tp.check_grid(w, stream)
        counts = await rule_counts(h, prog)
        expected = dict(low_min=28, low_max=28, nibble_high_min=24,
                        nibble_high_max=24, sync_high_min=3, sync_high_max=3)
        assert {r: s["pass"] for r, s in counts.items()} == expected, counts
        assert all(s["viol"] == s["indet"] == 0 for s in counts.values()), counts
        assert await h.must(host.pkt_lost()) == 0
        assert not (await engine_status(h, 0))["verdict_ovf"]
        status = await engine_status(h, 1)
        assert status["running"] and not status["out_ovf"] and not status["pin_fault"]
    finally:
        task.cancel()


@cocotb.test(skip=GL)
async def smbus_spoken_and_judged(dut):
    sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
    import test_proto_smbus as tp
    import contract

    h = await start(dut)
    g, img1, _ = host.build(tp.SOURCE.read_text(), {2: (2, 2), 3: (2, 2)},
                            host.mux_config("0:uio3,1:uio2"), equ=tp.TIMING, engine=1)
    prog = contract.Program(contract.Contract((ROOT / "contracts/smbus.yaml").read_text()),
                            report="nonpass", words=host.refasm.program_words(0))
    for pkt in host.load_system_packets(g, {0: prog.asmb.image(prog.words), 1: img1}):
        await h.must(pkt)
    assert await run_engine(h, 1)
    target = tp.Target()
    sda, scl = [], []

    async def monitor():
        # tb.v resolves uio2/3 on dedicated open-drain nets.
        while True:
            await FallingEdge(dut.clk)
            c = len(sda)
            dut.i2c_sda_low.value = int(target.drive(c)["sda"] == 0)
            await ReadOnly()
            scl.append(int(dut.scl_bus.value))
            sda.append(int(dut.sda_bus.value))
            target.sample(c, {"sda": sda[-1], "scl": scl[-1]})

    task = cocotb.start_soon(monitor())
    try:
        assert await run_engine(h, 0)
        assert await i2c_write(h, 0x2c, 0x10, [0xa5, 0x50], e=1) == [0] * 4
        assert target.value == 0xa5
        assert await i2c_read(h, 0x2c, 0x10, 2, e=1) == [0xa5, 0x2d]
        await ClockCycles(dut.clk, 100)
        assert target.acks == [0, 1] and (target.starts, target.stops) == (3, 2)
        tp.check_wire(sda, scl)
        if tp.have_sigrok():
            tp.check_decode(sda, scl, 0xa5)
        counts = await rule_counts(h, prog)
        assert counts["tLOW"]["pass"] == counts["tSUDAT"]["pass"] == 84
        assert counts["tSUSTA"]["pass"] == counts["tBUF"]["pass"] == 1
        assert counts["tHDSTA"]["pass"] == 3 and counts["tSUSTO"]["pass"] == 2
        assert all(s["pass"] > 0 and s["viol"] == s["indet"] == 0 for s in counts.values()), counts
        assert await h.must(host.pkt_lost()) == 0
        assert not (await engine_status(h, 0))["verdict_ovf"]
        assert not (await engine_status(h, 1))["out_ovf"]
    finally:
        task.cancel()
        dut.i2c_sda_low.value = 0


def _tools_module(name):
    sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
    return __import__(name)


async def _all_passed(h, prog):
    counts = await rule_counts(h, prog)
    assert all(s["pass"] and not s["viol"] and not s["indet"] for s in counts.values()), counts
    assert await h.must(host.pkt_lost()) == 0
    return counts


@cocotb.test(skip=GL)
async def can_received_and_judged(dut):
    """CAN receive on the Player (same family as CAN transmit): two good frames from a simulated node are
    decoded and acknowledged, a frame with a damaged CRC is refused without ACK, and the Referee judges the bus
    with the same CAN contract: PASS only."""
    if host.refasm.program_words(1) < 344:
        dut._log.info("the CAN receiver needs 344 words, this variant's Player has %d", host.refasm.program_words(1))
        return
    cr = _tools_module("test_can_rx")
    h = await start(dut)
    prog = await load_pair(h, "can_rx.s", {0: 2}, "can_500k", "0:uio0", report="none")
    f = cr.Frame(0x123)
    w = cr.Wire(f)
    levels, edges = w.render()
    src = cr.Source(10**9, levels)
    waves, task = await bus_cycles(dut, {"can": (0, 1)}, [src])
    try:
        await ClockCycles(dut.clk, 10)
        await run_pair(h)
        for _ in range(2):
            src.start = len(waves["can"]) + 3000
            out = [await pop_out(h, e=1) for _ in range(5)]
            assert cr.records(out) == [(cr.OK, f)]
            assert waves["can"][src.start + edges[w.ack] + 90] == 0, "the receiver drove ACK"
        bad = cr.Wire(f, corrupt_crc=True)
        src.levels = bad.render()[0]
        src.start = len(waves["can"]) + 3000
        out = [await pop_out(h, e=1) for _ in range(5)]
        assert cr.records(out) == [(cr.CRC, None)]
        await ClockCycles(dut.clk, 3000)
        assert waves["can"][src.start + bad.ack * 120 + 90] == 1, "no ACK for a bad CRC"
        await _all_passed(h, prog)
    finally:
        task.cancel()


@cocotb.test(skip=GL)
async def midi_spoken_and_judged(dut):
    t = _tools_module("test_proto_midi")
    h = await start(dut)
    p = await load_pair(h, "midi_tx.s", {0: 1}, "midi", "0:uio0", report="none")
    waves, task = await bus_cycles(dut, {"tx": (0, 1)}, [])
    try:
        assert await run_engine(h, 1)
        await ClockCycles(dut.clk, 1000)
        assert await run_engine(h, 0)
        data = [0x90, 60, 100, 64, 0xf8, 75]
        for v in data:
            await push_in(h, v, e=1)
        await ClockCycles(dut.clk, 7 * 19200)
        t.check_bits(waves["tx"], data)
        await _all_passed(h, p)
    finally:
        task.cancel()


@cocotb.test(skip=GL)
async def dmx512_spoken_and_judged(dut):
    t = _tools_module("test_proto_dmx512")
    h = await start(dut)
    p = await load_pair(h, "dmx512_tx.s", {0: 1, 1: 1}, "dmx512", "0:uio0,1:uio1", report="none")
    waves, task = await bus_cycles(dut, {"tx": (0, 1), "tag": (1, 0)}, [])
    try:
        assert await run_engine(h, 1)
        await ClockCycles(dut.clk, 1000)
        assert await run_engine(h, 0)
        data = [0x55, 0xaa, 0, 255] * 6
        for x in [0] + data:
            await push_in(h, x, e=1)
        assert await pop_out(h, e=1) == 0
        t.inspect(waves["tx"], waves["tag"], data)
        await _all_passed(h, p)
    finally:
        task.cancel()


@cocotb.test(skip=GL)
async def lin_spoken_and_judged(dut):
    t = _tools_module("test_proto_lin")
    h = await start(dut)
    p = await load_pair(h, "lin_master.s", {0: 1, 1: 1}, "lin", "0:uio0,1:uio1", report="none")
    waves, task = await bus_cycles(dut, {"tx": (0, 1), "tag": (1, 0)}, [])
    try:
        assert await run_engine(h, 1)
        await ClockCycles(dut.clk, 1000)
        assert await run_engine(h, 0)
        data = t.prepare(0x12, [1])
        for x in data:
            await push_in(h, x, e=1)
        assert await pop_out(h, e=1, timeout_us=6000) == 0
        t.inspect(waves["tx"], waves["tag"], data)
        await _all_passed(h, p)
    finally:
        task.cancel()


@cocotb.test(skip=GL)
async def modbus_spoken_and_judged(dut):
    t = _tools_module("test_proto_modbus")
    h = await start(dut)
    p = await load_pair(h, "modbus_tx.s", {0: 1, 1: 1}, "modbus", "0:uio0", report="none")
    waves, task = await bus_cycles(dut, {"tx": (0, 1), "enable": (1, 0)}, [])
    try:
        assert await run_engine(h, 1)
        await ClockCycles(dut.clk, 1000)
        assert await run_engine(h, 0)
        pkt = bytes.fromhex("01 03 00 00 00 02")
        for x in t.host(pkt):
            await push_in(h, x, e=1)
        assert await pop_out(h, e=1, timeout_us=10000) == 0
        t.inspect(waves["tx"], waves["enable"], [pkt])
        await _all_passed(h, p)
    finally:
        task.cancel()


@cocotb.test(skip=GL)
async def dshot_spoken_and_judged(dut):
    t = _tools_module("test_proto_dshot")
    h = await start(dut)
    p = await load_pair(h, "dshot_tx.s", {0: 1}, "dshot", "0:uio0", report="none")
    waves, task = await bus_cycles(dut, {"tx": (0, 0)}, [])
    try:
        assert await run_engine(h, 1)
        await ClockCycles(dut.clk, 1000)
        settled = len(waves["tx"])  # after the Player's one-clock high at RUN (why it starts first)
        assert await run_engine(h, 0)
        frames = [(1046, 1), (0x555, 0), (48, 0)]
        for throttle, telemetry in frames:
            value = throttle << 1 | telemetry
            await push_in(h, value >> 4, e=1)
            await push_in(h, (value & 15) << 4, e=1)
        assert [await pop_out(h, e=1) for _ in frames] == [0] * len(frames)
        assert t.decode(waves["tx"][settled:]) == frames
        counts = await rule_counts(h, p)
        assert all(s["pass"] and not s["viol"] for s in counts.values()), counts
        # the first rise has no fall before it since RUN: only its low may be CAN'T TELL
        assert {r: s["indet"] for r, s in counts.items() if s["indet"]} in ({}, {"low_min": 1}), counts
        assert await h.must(host.pkt_lost()) == 0
    finally:
        task.cancel()


async def command_line(h, *args):
    """`referee_host.py ARGS` itself against this chip, with its replies: the tool runs in a thread (cocotb's bridge)
    and each packet it sends waits for the simulated chip's answer (resume); its waits are simulation time.
    -> (what it printed, the error it exited with or None)."""
    import contextlib
    import io
    import time
    from cocotb.task import bridge, resume

    @resume
    async def xact(pkt):
        return await h.transact(pkt)

    @resume
    async def wait(seconds):
        await Timer(max(1, round(seconds * 1e9)), unit="ns")

    class Port(host.Referee):
        def __init__(self, _port, engine=0):
            self.e = engine

        def transact(self, pkt, extra=0):
            status, data, rest = xact(bytes(pkt))
            return status == host.ACK, data, rest

    printed = io.StringIO()

    def run():
        port, sleep = host.Referee, time.sleep
        host.Referee, time.sleep = Port, wait
        try:
            with contextlib.redirect_stdout(printed):
                host.main(["--port", "none", *args])
            return None
        except SystemExit as exc:
            return str(exc)
        finally:
            host.Referee, time.sleep = port, sleep
    error = await bridge(run)()
    return printed.getvalue(), error


async def reset_chip(dut, h):
    """A reset (the only thing that empties the IN / OUT FIFOs), keeping the host's UART: back to the reset baud, then fast."""
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 5)
    for u in (h.src, h.sink):
        set_baud(u, BAUD)
    h.baud = BAUD
    await h.fast()


def high_runs(wave):
    """The length in cycles of every high on a per-cycle wave."""
    runs, n = [], 0
    for level in [*wave, 0]:
        if level:
            n += 1
        elif n:
            runs, n = runs + [n], 0
    return runs


@cocotb.test(skip=GL)
async def load2_fresh_discards_old_commands_and_saves_old_replies(dut):
    """The IN / OUT FIFOs survive HALT, a load and RUN (only a reset empties them). A DShot Player halted with old
    command bytes in its IN and an old reply in its OUT, then `load2 ... --run` by the host tool itself:
    - without --fresh (the control): 2 old bytes go out as a whole frame nobody asked for, before the Referee runs;
      1 old byte shifts the next request (throttle 1365 goes out as another value); the old reply comes back first;
    - with --fresh: nothing goes out but the Player's known one-clock high at RUN, the requested frame is exact, the
      only reply is the new program's, and the tool printed the old reply byte (an outside review, 25 December)."""
    t = _tools_module("test_proto_dshot")
    h = await start(dut)
    waves, task = await bus_cycles(dut, {"tx": (0, 0)}, [])
    cli = [str(ROOT / "contracts/dshot.yaml"), str(ROOT / "firmware/protocols/dshot_tx.s"), "--pin1", "0:pp",
           "--mux", "0:uio0", "--report", "none", "--settle-ms", "0.1", "--run"]

    async def frame(throttle):
        value = throttle << 1
        await push_in(h, value >> 4, e=1)
        await push_in(h, (value & 15) << 4, e=1)
        await ClockCycles(dut.clk, 12_000)

    async def replies():
        out = []
        while (r := await h.transact(host.pkt_pop(1)))[0] == host.ACK:
            out.append(r[1])
        return out

    try:
        for old, fresh in (((0x82,), False), ((0x82,), True), ((0x80, 0x81), False), ((0x80, 0x81), True)):
            await reset_chip(dut, h)
            await load_pair(h, "dshot_tx.s", {0: 1}, "dshot", "0:uio0", report="none")
            assert await run_engine(h, 1)
            await frame(1046)  # its reply (0) stays in OUT
            await h.must(host.pkt_run(False, 1))
            for b in old:
                await h.must(host.pkt_push(b, e=1))
            mark = len(waves["tx"])
            printed, error = await command_line(h, "load2", *cli, *(["--fresh"] if fresh else []))
            assert error is None, error
            await ClockCycles(dut.clk, 12_000)
            extra = [n for n in high_runs(waves["tx"][mark:]) if n > 1]
            mark = len(waves["tx"])
            await frame(1365)
            sent = t.decode(waves["tx"][mark:])
            got = await replies()
            dut._log.info("old IN %s, --fresh %s: pulses before the request %s, request sent as %s, replies %s",
                          [hex(b) for b in old], fresh, extra, sent, got)
            if fresh:
                assert extra == [], "nothing but the one-clock high at RUN"
                assert sent == [(1365, 0)] and got == [0], (sent, got)
                assert "OUT bytes left by the program before: engine 0 none; engine 1 00" in printed, printed
            elif len(old) == 2:
                assert len(extra) == 16, "the control: a whole frame nobody asked for"
                assert got == [0, 0, 0], got
            else:
                assert extra == [] and sent != [(1365, 0)] and got[0] == 0 and len(got) == 2, (sent, got)
                assert "IN / OUT FIFOs their queued bytes across this load" in printed
    finally:
        task.cancel()


@cocotb.test(skip=GL)
async def arinc429_spoken_and_judged(dut):
    t = _tools_module("test_proto_arinc429")
    h = await start(dut)
    p = await load_pair(h, "arinc429_tx.s", {0: 1, 1: 1}, "arinc429", "0:uio0,1:uio1", report="none")
    waves, task = await bus_cycles(dut, {"a": (0, 0), "b": (1, 0)}, [])
    try:
        assert await run_engine(h, 1)
        await ClockCycles(dut.clk, 1000)
        settled = len(waves["a"])  # after the Player's one-clock high at RUN (why it starts first)
        assert await run_engine(h, 0)
        words = [t.word(0o310, 0, 0x12345, 3), t.word(0o205, 2, 0x55555, 2), t.word(0o200, 1, 0, 0)]
        for w in words:
            for x in t.host(w):
                await push_in(h, x, e=1)
        assert [await pop_out(h, e=1, timeout_us=1000) for _ in words] == [0] * len(words)
        assert t.decode(waves["a"][settled:], waves["b"][settled:]) == words
        counts = await rule_counts(h, p)
        assert all(not s["viol"] for s in counts.values()), counts
        assert sum(s["indet"] for s in counts.values()) <= 4, counts
        assert all(counts[r]["pass"] for r in ("a_high_min", "b_high_max", "ab_bit_min", "ba_bit_max")), counts
        assert await h.must(host.pkt_lost()) == 0
    finally:
        task.cancel()


@cocotb.test(skip=GL)
async def j1850vpw_spoken_and_judged(dut):
    t = _tools_module("test_proto_j1850vpw")
    h = await start(dut)
    p = await load_pair(h, "j1850vpw_tx.s", {0: 1, 1: 1}, "j1850vpw", "0:uio0", report="none")
    waves, task = await bus_cycles(dut, {"tx": (0, 0), "tag": (1, 0)}, [])
    try:
        assert await run_engine(h, 1)
        await ClockCycles(dut.clk, 1000)
        settled = len(waves["tx"])  # after the Player's one-clock high at RUN (why it starts first)
        assert await run_engine(h, 0)
        frames = [bytes.fromhex("686A"), bytes.fromhex("F20183")]  # F2 01 83 (+ 37): SAE J1850's published example
        for f in frames:
            for x in t.host(f):
                await push_in(h, x, e=1)
        assert [await pop_out(h, e=1, timeout_us=6000) for _ in frames] == [0] * len(frames)
        assert t.decode(waves["tx"][settled:]) == [f + bytes([t.crc8(f)]) for f in frames]
        assert t.crc8(frames[1]) == 0x37
        counts = await rule_counts(h, p)
        assert all(not s["viol"] for s in counts.values()), counts
        assert all(counts[r]["pass"] for r in ("active_min", "active_short_max", "active_long_min",
                                                "active_max", "passive_min", "passive_short_max")), counts
        assert await h.must(host.pkt_lost()) == 0
    finally:
        task.cancel()


@cocotb.test(skip=GL)
async def irda_sir_spoken_and_judged(dut):
    t = _tools_module("test_proto_irda_sir")
    h = await start(dut)
    p = await load_pair(h, "irda_sir_tx.s", {0: 1}, "irda_sir", "0:uio0", report="none")
    waves, task = await bus_cycles(dut, {"tx": (0, 0)}, [])
    try:
        assert await run_engine(h, 1)
        await ClockCycles(dut.clk, 1000)
        settled = len(waves["tx"])  # after the Player's one-clock high at RUN (why it starts first)
        assert await run_engine(h, 0)
        wire = t.frame(t.PAYLOADS[0], 2)
        for x in wire:
            await push_in(h, ~x & 0xFF, e=1)
        await ClockCycles(dut.clk, 60 * 521)  # the bytes still queued in IN (four at most) and their stop cells
        data = t.uart(waves["tx"][settled:])
        assert data == wire and t.irlap(data) == [t.PAYLOADS[0]]
        counts = await rule_counts(h, p)
        assert all(s["pass"] and not s["viol"] for s in counts.values()), counts
        assert sum(s["indet"] for s in counts.values()) <= 1, counts  # the first pulse's dark time
        assert await h.must(host.pkt_lost()) == 0
    finally:
        task.cancel()


@cocotb.test(skip=GL)
async def qspi_spoken_and_judged(dut):
    """Both pairs of data lanes, one pass each (four judge channels for six lines): CS, CLK and IO0 / IO1, then
    CS, CLK and IO2 / IO3. Each pass a write enable and a page program the flash model reads back."""
    t = _tools_module("test_proto_qspi")
    h = await start(dut)
    pins = {k: 1 for k in range(6)}
    data = t.DATA
    for mux, also in (("0:uio0,1:uio1,2:uio2,3:uio3", ("tCLH", "tCLL", "tSLCH", "tCHSH")),
                      ("0:uio0,1:uio1,2:uio4,3:uio5", ())):
        p = await load_pair(h, "qspi_tx.s", pins, "qspi", mux, report="none")
        waves, task = await bus_cycles(dut, {n: (k, 0) for k, n in enumerate(t.NETS)}, [])
        try:
            assert await run_engine(h, 1)
            await ClockCycles(dut.clk, 1000)
            settled = len(waves["cs"])
            assert await run_engine(h, 0)
            for tr in (t.wren(), t.page_program(0x000100, data)):
                for x in (v for pair in tr for v in pair):
                    await push_in(h, x, e=1)
                assert await pop_out(h, e=1, timeout_us=1000) == 0
            f = t.decode({n: waves[n][settled:] for n in t.NETS})
            assert f.mem == {0x100 + i: d for i, d in enumerate(data)}
            counts = await rule_counts(h, p)
            assert all(not s["viol"] for s in counts.values()), counts  # never a VIOLATION on this bus
            assert all(counts[r]["pass"] for r in also + ("tDVCH_A", "tDVCH_B", "tCHDX_A", "tCHDX_B")), (mux, counts)
            assert await h.must(host.pkt_lost()) == 0
        finally:
            task.cancel()
        await h.must(host.pkt_run(False, 0))  # both halted: the next pass loads new images
        await h.must(host.pkt_run(False, 1))


@cocotb.test(skip=GL)
async def hdlc_spoken_and_judged(dut):
    t = _tools_module("test_proto_hdlc")
    h = await start(dut)
    p = await load_pair(h, "hdlc_tx.s", {0: 1, 1: 1}, "hdlc", "0:uio0,1:uio1", report="none")
    waves, task = await bus_cycles(dut, {"clk": (0, 0), "data": (1, 0)}, [])
    try:
        assert await run_engine(h, 1)
        await ClockCycles(dut.clk, 1000)
        settled = len(waves["clk"])
        assert await run_engine(h, 0)
        await ClockCycles(dut.clk, 20 * 600)  # whole flags first: the capture began inside one
        info = [0x01, 0x7E, 0xFF, 0x00]
        for x in t.host_frame(t.LCP, info):
            await push_in(h, x, e=1)
        assert await pop_out(h, e=1, timeout_us=2000) == 0
        await ClockCycles(dut.clk, 16 * 600)  # flags after the frame
        frames, aborts = t.decode(waves["clk"][settled:], waves["data"][settled:])
        assert frames == [bytes([0xFF, 0x03, 0xC0, 0x21] + info)] and aborts == 0
        counts = await rule_counts(h, p)
        assert all(s["pass"] and not s["viol"] for s in counts.values()), counts
        assert await h.must(host.pkt_lost()) == 0
    finally:
        task.cancel()


@cocotb.test(skip=GL)
async def dynamixel_ping_exchange_spoken_and_judged(dut):
    """The Player sends the published PING, hands the bus to a servo model through a direction buffer and reads
    its status packet back; the Referee judges the bus and DIR."""
    t = _tools_module("test_proto_dynamixel")
    h = await start(dut)
    p = await load_pair(h, "dynamixel.s", {0: 1, 1: 1}, "dynamixel", "0:uio4,1:uio1", report="none")
    servo = t.Servo()
    waves, task = await bus_cycles(dut, {"tx": (0, 1), "dir": (1, 0), "bus": (4, 1)}, [t.Buffer(), servo])
    try:
        assert await run_engine(h, 1)
        await ClockCycles(dut.clk, 1000)
        settled = len(waves["bus"])
        assert await run_engine(h, 0)
        for x in t.host(t.PING_1):
            await push_in(h, x, e=1)
        got = []
        for _ in range(2 * len(t.STATUS_1) + 1):
            try:
                got.append(await pop_out(h, e=1, timeout_us=4000))
            except AssertionError:
                raise AssertionError(f"OUT so far {got}; servo got {servo.packets}, errors {servo.errors}, sent {servo.sent}")
        assert got == [v for x in t.STATUS_1 for v in (0, x)] + [1], got
        assert servo.errors == [] and servo.sent == t.STATUS_1
        bus, dr = waves["bus"][settled:], waves["dir"][settled:]
        read = t.uart(bus, t.BIT)
        assert [v for c, v in read if dr[c]] == t.PING_1 and [v for c, v in read if not dr[c]] == t.STATUS_1
        counts = await rule_counts(h, p)
        assert all(s["pass"] and not s["viol"] for s in counts.values()), counts
        assert await h.must(host.pkt_lost()) == 0
    finally:
        task.cancel()


@cocotb.test(skip=GL)
async def dynamixel_reply_rule_cases(dut):
    """The reply rule's regression cases on the chip (test_proto_dynamixel.py gives the reasons): (a) the Player
    releasing 420 cycles late and a servo 2.5 % fast counting from its stop sample, (b) the Player 1 % slow, releasing
    late, and a servo 3 % fast in its bit and its delay timer: one PASS, no VIOLATION; (e) a servo waiting 66.7 us
    instead of 100: one VIOLATION."""
    t = _tools_module("test_proto_dynamixel")
    src = (ROOT / "firmware" / "protocols" / "dynamixel.s").read_text()
    assert "last:   waitd BIT " in src
    late = src.replace("last:   waitd BIT ", "last:   waitd BIT+420 ")
    for case, text, equ, servo, want in [("a", late, None, t.MidServo(bit=1016, rdt=6000), (1, 0)),
                                         ("b", late, {"BIT": 1052}, t.MidServo(bit=1011, rdt=5820), (1, 0)),
                                         ("e", src, None, t.Servo(rdt=4000), (0, 1))]:
        h = await start(dut)
        p = await load_pair(h, "dynamixel.s", {0: 1, 1: 1}, "dynamixel", "0:uio4,1:uio1", report="none", equ=equ, text=text)
        waves, task = await bus_cycles(dut, {"tx": (0, 1), "dir": (1, 0), "bus": (4, 1)}, [t.Buffer(), servo])
        try:
            assert await run_engine(h, 1)
            await ClockCycles(dut.clk, 1000)
            settled = len(waves["bus"])
            assert await run_engine(h, 0)
            for x in t.host(t.PING_1):
                await push_in(h, x, e=1)
            got = [await pop_out(h, e=1, timeout_us=4000) for _ in range(2 * len(t.STATUS_1) + 1)]
            assert got == [v for x in t.STATUS_1 for v in (0, x)] + [1], (case, got)
            assert servo.errors == [] and servo.sent == t.STATUS_1, case
            gap = t.stop_rise_to_reply(waves["bus"][settled:], waves["dir"][settled:])
            reply = (await rule_counts(h, p))["reply"]
            dut._log.info(f"case {case}: stop rise to reply {gap} cycles, reply {reply}")
            assert (reply["pass"], reply["viol"]) == want, (case, reply)
            assert await h.must(host.pkt_lost()) == 0
        finally:
            task.cancel()

@cocotb.test(skip=GL)
async def flexray_spoken_and_judged(dut):
    t = _tools_module("test_proto_flexray")
    h = await start(dut)
    p = await load_pair(h, "flexray_tx.s", {0: 1, 1: 1}, "flexray", "0:uio0,1:uio1", report="none")
    waves, task = await bus_cycles(dut, {"txd": (0, 1), "txen": (1, 1)}, [])
    try:
        assert await run_engine(h, 1)
        await ClockCycles(dut.clk, 1000)
        settled = len(waves["txd"])
        assert await run_engine(h, 0)
        for _ in range(3):
            await push_in(h, 0x00, e=1)
            assert await pop_out(h, e=1, timeout_us=200) == 0
        await ClockCycles(dut.clk, 40 * 24)
        assert t.decode(waves["txd"][settled:], waves["txen"][settled:]) == [((3, 0, 7, 0, 0), [])] * 3
        counts = await rule_counts(h, p)
        assert not any(s["viol"] for s in counts.values()), counts
        assert all(counts[r]["pass"] for r in ("low_max", "high_max", "tss_min")), counts
        assert await h.must(host.pkt_lost()) == 0
    finally:
        task.cancel()


@cocotb.test(skip=GL)
async def vga_sync_spoken_and_judged(dut):
    """Shortened frames (36 lines, the same code with fewer lines before VSYNC): HSYNC judged in one pass, VSYNC in
    its own (its edges come with HSYNC's)."""
    t = _tools_module("test_proto_vga_sync")
    h = await start(dut)
    for contract_name, mux, checks in (("vga_hsync", "0:uio0", ("low_min", "low_max")),
                                       ("vga_vsync", "0:uio1", ("vs_min", "vs_max", "vs_low"))):
        p = await load_pair(h, "vga_sync.s", {0: 1, 1: 1}, contract_name, mux, report="none", equ=t.SHORT)
        waves, task = await bus_cycles(dut, {"hs": (0, 0), "vs": (1, 0)}, [])
        try:
            assert await run_engine(h, 1)
            await ClockCycles(dut.clk, 1000)
            settled = len(waves["hs"])
            assert await run_engine(h, 0)
            await ClockCycles(dut.clk, 3 * 36 * 1584)
            assert t.decode(waves["hs"][settled:], waves["vs"][settled:])[:1] == [(36, 4)]
            counts = await rule_counts(h, p)
            assert not any(s["viol"] for s in counts.values()), counts
            assert all(counts[r]["pass"] for r in checks), counts
            assert await h.must(host.pkt_lost()) == 0
        finally:
            task.cancel()
        await h.must(host.pkt_run(False, 0))  # both halted: the next pass loads new images
        await h.must(host.pkt_run(False, 1))


def _counters_equal_the_model(counts, table):
    """The chip's counters against the model on the same waves: PASS, VIOLATION and CAN'T TELL of every rule."""
    got = {r: (s["pass"], s["viol"], s["indet"]) for r, s in counts.items()}
    want = {r: (k["PASS"], k["VIOL"], k["CANT"]) for r, k in table.items()}
    assert got == want, (got, want)


@cocotb.test(skip=GL)
async def irig_g_spoken_and_judged(dut):
    """One whole frame, the standard's own example (Figure 6-5)."""
    t = _tools_module("test_proto_irig_g")
    h = await start(dut)
    p = await load_pair(h, "irig_g_tx.s", {0: 1}, "irig_g", "0:uio0", report="none")
    waves, task = await bus_cycles(dut, {"tc": (0, 0)}, [])
    try:
        assert await run_engine(h, 1)
        await ClockCycles(dut.clk, 1000)
        settled = len(waves["tc"])
        assert await run_engine(h, 0)
        await ClockCycles(dut.clk, 1000)
        for x in t.host(**t.FIGURE):
            await push_in(h, x, e=1)
        assert await pop_out(h, e=1, timeout_us=12000) == 0
        await ClockCycles(dut.clk, 6000)
        wave = waves["tc"][settled:]
        got = t.decode(wave, start=1)
        assert [(g["day"], g["hour"], g["min"], g["sec"], g["tenth"], g["year"]) for g in got] == [(173, 21, 18, 42, 8, 3)]
        counts = await rule_counts(h, p)
        assert not any(s["viol"] for s in counts.values()) and all(s["pass"] for s in counts.values()), counts
        _counters_equal_the_model(counts, t.judged("irig_g", wave))
        assert await h.must(host.pkt_lost()) == 0
        dut._log.info("IRIG-G %s", counts)
    finally:
        task.cancel()


@cocotb.test(skip=GL)
async def cbm_iec_spoken_and_judged(dut):
    """LISTEN, SECOND, one byte with EOI, UNLISTEN to a drive model; two passes, one per contract."""
    t = _tools_module("test_proto_cbm_iec")
    h = await start(dut)
    for name in ("cbm_iec", "cbm_iec_eoi"):
        p = await load_pair(h, "cbm_iec.s", {0: 2, 1: 2, 4: 2}, name, "0:uio1,1:uio4,2:uio0", report="none", equ=t.FAST)
        drive = t.Drive()
        waves, task = await bus_cycles(dut, {"atn": (0, 1), "clk": (1, 1), "data": (4, 1)}, [drive])
        try:
            assert await run_engine(h, 0)
            await ClockCycles(dut.clk, 1000)
            settled = len(waves["atn"])
            assert await run_engine(h, 1)
            for x in t.message(8, 2, b"K"):
                await push_in(h, x, e=1)
            got = [await pop_out(h, e=1, timeout_us=4000) for _ in range(4)]
            assert got == [0] * 4, (got, drive.commands, drive.errors, [(n, [(i, b) for i, (a, b) in enumerate(zip(waves[n][settled:], waves[n][settled + 1:])) if a != b][:12]) for n in t.LINES])
            await ClockCycles(dut.clk, 6000)
            assert drive.errors == [] and drive.commands == [0x28, 0x62, 0x3F] and drive.data == [0x4B]
            counts = await rule_counts(h, p)
            assert not any(s["viol"] for s in counts.values()) and all(s["pass"] for s in counts.values()), counts
            _counters_equal_the_model(counts, t.judged(name, *(waves[n][settled:] for n in ("clk", "data", "atn"))))
            if name == "cbm_iec":
                # a listener quicker than the talker lets go of a last zero: its handshake has no edge, so Tr
                # must stay silent (it once passed on bit 7's edge); only the clock's own rule answers
                drive.tf = t.US
                for x in (2, 0x28, 3, 0x62, 4, 0x3F):
                    await push_in(h, x, e=1)
                assert [await pop_out(h, e=1, timeout_us=4000) for _ in range(3)] == [0] * 3
                await ClockCycles(dut.clk, 6000)
                quick = await rule_counts(h, p)
                assert quick["Tr"] == counts["Tr"] and quick["Tr_clk"]["pass"] == counts["Tr_clk"]["pass"] + 2, quick
                _counters_equal_the_model(quick, t.judged(name, *(waves[n][settled:] for n in ("clk", "data", "atn"))))
            assert await h.must(host.pkt_lost()) == 0
            dut._log.info("%s %s", name, counts)
        finally:
            task.cancel()
        await h.must(host.pkt_run(False, 0))
        await h.must(host.pkt_run(False, 1))


@cocotb.test(skip=GL)
async def io_link_start_up_spoken_and_judged(dut):
    """Wake-up, then the test message at COM3 and the device's answer; then a device that answers after 11.5 bits."""
    t = _tools_module("test_proto_io_link")
    h = await start(dut)
    p = await load_pair(h, "io_link.s", {0: 1, 1: 1}, "io_link", "0:uio4,1:uio1", report="none")
    dev = t.IoDevice(awake=False)
    waves, task = await bus_cycles(dut, {"tx": (0, 1), "dir": (1, 0), "cq": (4, 1), "dev": (5, None)}, [])
    task.cancel()
    port = t.Port()

    class Both:  # the transceiver and the device behind one wire: the pads see only C/Q
        def __init__(self):
            self.level = None

        def drive(self, c):
            self.level = dev.drive(c)["dev"]
            port.dev = self.level
            return port.drive(c)

        def sample(self, c, lv):
            port.tx, port.dir = lv["tx"], lv["dir"]
            dev.sample(c, lv)

    waves, task = await bus_cycles(dut, {"tx": (0, 1), "dir": (1, 0), "cq": (4, 1)}, [Both()])
    try:
        assert await run_engine(h, 1)
        await ClockCycles(dut.clk, 1000)
        settled = len(waves["cq"])
        assert await run_engine(h, 0)
        await ClockCycles(dut.clk, 1000)
        for x in t.host(t.read_page(2), wake=True):
            await push_in(h, x, e=1)
        got = [await pop_out(h, e=1, timeout_us=3000) for _ in range(6)]
        assert got == [5, 0, 0x04, 0, t.checksum([0x04]), 1], got
        assert dev.errors == [] and dev.messages == [bytes([0xA2, 0x00])]
        counts = await rule_counts(h, p)
        assert not any(s["viol"] for s in counts.values()), counts
        assert all(s["pass"] for r, s in counts.items() if r not in ("m_low_min",)), counts
        _counters_equal_the_model(counts, t.judged("io_link", waves["cq"][settled:], waves["dir"][settled:]))
        dev.ta = 11.5
        for x in t.host(t.read_page(3)):
            await push_in(h, x, e=1)
        got = [await pop_out(h, e=1, timeout_us=3000) for _ in range(5)]
        assert got == [0, 0x11, 0, t.checksum([0x11]), 1], got  # every byte is right ...
        late = await rule_counts(h, p)
        assert late["ta_max"]["viol"] == 1 and late["ta_min"]["viol"] == 0, late  # ... and it came too late
        _counters_equal_the_model(late, t.judged("io_link", waves["cq"][settled:], waves["dir"][settled:]))
        assert await h.must(host.pkt_lost()) == 0
        dut._log.info("IO-Link %s", late)
    finally:
        task.cancel()
