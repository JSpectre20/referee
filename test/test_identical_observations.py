# SPDX-License-Identifier: Apache-2.0
"""Sub-cycle SPI witness at the chip pins. Run as a separate cocotb module."""

from itertools import product

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, ReadWrite, RisingEdge, Timer
from cocotb.utils import get_sim_steps, get_sim_time

import test as chip  # test.py provides the chip UART driver and tools path
import experiment_b as demo
import identical_observations as obs


async def restart(h):
    # Reuse the UART models. Creating new ones leaves old listeners on the pins.
    dut = h.dut
    await FallingEdge(dut.clk)
    dut.rst_n.value = 0
    dut.ui_in_pins.value = obs.LEAD[0]
    for uart in (h.src, h.sink):
        chip.set_baud(uart, chip.BAUD)
    h.baud = chip.BAUD
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 5)
    await h.fast()


async def drive(dut, pulses, canonical, period):
    """Drive edges, never sampled bytes. Check raw and synchronized pins each clock."""
    low, high = demo.SPARE, demo.SPARE | demo.SCK
    # Keys count rising edges from t=0. Change CS and MOSI half a clock
    # before their first new sample. Each SCK offset is relative to a real
    # rising edge so integer rounding in a 1 ps simulation never accumulates.
    events = {850: (4, low), len(canonical) - 220: (4, low | demo.CS)}
    for i, pulse in enumerate(pulses):
        start = len(obs.LEAD) + i * demo.PERIOD
        for edge, pins in ((pulse.rise, high), (pulse.fall, low)):
            cycle, phase = divmod(edge, 8)
            assert start + cycle not in events
            events[start + cycle] = phase, pins

    synced, transitions = [], []
    engine = dut.user_project.u_sys.u_eng0
    for n in range(len(canonical) + 2):
        await RisingEdge(dut.clk)
        await ReadWrite()  # after the sampling flops, before any phase-zero write
        now = get_sim_time(unit="step")
        if n == 0:
            origin = now
        assert now == origin + n * period
        if 1 <= n <= len(canonical):
            assert int(dut.ui_in.value) & 0xf0 == canonical[n - 1], n
        if n >= 2:  # s2 after this edge represents the preceding sample
            value = int(engine.in_sync.value)
            assert value >> 12 == canonical[n - 2] >> 4, n
            synced.append(value)  # all 16 input bits, including the non-judge pins
        if n in events:
            phase, pins = events[n]
            offset = (phase * period + 4) // 8
            if offset:
                await Timer(offset, unit="step")
            dut.ui_in_pins.value = pins
            await ReadOnly()
            assert int(dut.ui_in.value) & 0xf0 == pins
            if pins in (high, low) and n >= len(obs.LEAD):
                t = get_sim_time(unit="step") - origin
                assert abs(8 * (t - n * period) - phase * period) <= 4
                transitions.append(t)

    assert len(transitions) == 2 * demo.PULSES
    limit = get_sim_steps(demo.MIN_NS, unit="ns")
    for i, pulse in enumerate(pulses):
        width = transitions[2*i + 1] - transitions[2*i]
        assert (width >= limit) == (pulse.truth == "pass"), (i, width, pulse)
    return synced, transitions


@cocotb.test(skip=chip.GL)
async def identical_observations(dut):
    """Two different truths, one sampled history, plus controls and all 64 phase pairs."""
    assert int(dut.REFEREE_WORDS.value) == chip.host.refasm.program_words(0)
    assert int(dut.PLAYER_WORDS.value) == chip.host.refasm.program_words(1)
    glob, image, slot = obs.compile_spi()
    h = await chip.start(dut, fast=False)
    await RisingEdge(dut.clk)
    t0 = get_sim_time(unit="step")
    await RisingEdge(dut.clk)
    period = get_sim_time(unit="step") - t0
    assert period == get_sim_steps(16667, unit="ps")
    dut._log.info("Clock period %d steps, exact eighths %s", period, period % 8 == 0)

    cases = {name: [pulse] * demo.PULSES for name, pulse in obs.CASES.items()}
    cases["phases"] = [obs.Pulse(r, 15 * 8 + f) for r, f in product(range(8), repeat=2)] * 2
    results = {}
    for name, pulses in cases.items():
        await restart(h)
        await h.load(glob, image)
        assert await h.run()
        sys = dut.user_project.u_sys
        state = (int(sys.now.value), int(sys.u_eng0.pc.value), int(sys.running.value))
        if name == "A":
            initial = state
        assert state == initial, (name, initial, state)
        trace = obs.LEAD + b"".join(p.samples() for p in pulses) + obs.TAIL
        assert trace == demo.stimulus({"short": 9, "long": 21}.get(name, 15))
        synced, edges = await drive(dut, pulses, trace, period)
        await FallingEdge(dut.clk)
        stats = await h.stats(slot)
        counts = {"pass": stats["pass"], "violation": stats["viol"], "cant_tell": stats["indet"],
                  "poisoned": stats["poisoned"], "lost": await h.must(chip.host.pkt_lost())}
        status = await chip.engine_status(h, 0)
        assert status["running"] and not status["verdict_ovf"], status
        assert counts == demo.measure(glob, image, slot, trace), (name, counts)
        expected = {"short": "violation", "long": "pass"}.get(name, "cant_tell")
        assert counts[expected] == 128 and sum(counts.values()) == 128, (name, counts)
        dut._log.info("%s  %d synchronized samples  %s", name, len(synced), counts)
        results[name] = synced, edges, counts

    a, b = results["A"], results["B"]
    # A rises later and falls earlier than B on every pulse.
    assert all(x > y if i % 2 == 0 else x < y for i, (x, y) in enumerate(zip(a[1], b[1])))
    assert a[0] == b[0] == results["phases"][0]
    assert a[2] == b[2]
