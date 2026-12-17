#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The timing sweep: find the shortest pulse a device accepts, with both engines of one chip.

    python3 tools/shmoo.py --port /dev/ttyUSB0 --from 150ns --to 450ns --claim 250ns

The Player sends low pulses on uio[0], one clock cycle longer each step, 8 of each. uio[1] is the device's
answer: low before a pulse, and high 1 us after a pulse that it accepted, low again within another 2 us.
The Referee watches uio[0] as well and measures what really reached the pin: its program comes from the
contract compiler (tools/contract.py), and its counters give the shortest and the longest of the 8 as
measured. The host steps the sweep and draws the conclusion.

WHAT THE RESULT MEANS. A measurement m is less than 2 cycles from the time between the moments the pad
switched (docs/verdict.md: proved for the chip's RTL, under its assumptions). So if pulses measured m_no
are refused and pulses measured m_yes are accepted, the device's own limit lies between m_no - 2 and
m_yes + 2 cycles of the chip's clock, provided the device has one limit. The claim then

    holds         if the whole bracket is at or below it,
    is broken     if the whole bracket is above it,
    CAN'T TELL    if it is inside the bracket, or the sweep did not see both a refused and an accepted width.

The pad is the chip's: what the wire and the device's own input threshold add is not in the bracket, nor is
the error of the chip's clock. Anything that does not look like such a device is an error, not a result: an
answer line that is high before a pulse, a wider pulse refused after a narrower one was accepted, an answer
of another step, a counter that holds no measurement of this pulse."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import contract  # noqa: E402
import referee_host as host  # noqa: E402

refasm = host.refasm
REPEATS = 8  # (one byte of answers per step)
U = contract.U


def player(widths, gap="2us", settle="1us"):
    """The Player's program: for every width (cycles, 2 or more) wait for a byte, send the pulses, push 3
    bytes: the step's number and 16 samples of the answer line, two for each pulse: before and after (from
    bit 0 of the first byte on). Both SETs come right after a WAITD, so the pulse is exactly w cycles at the
    pin: an instruction between the WAITD and the first SET would shorten it."""
    out = ["        set  0, 1", "old:    pull                 ; a byte left over from an earlier run", "        jne  old"]
    for k, w in enumerate(widths):
        out.append(f"""s{k}:     pull
        je   s{k}
        ldrc {REPEATS - 1}
        mark
p{k}:     waitd {gap}
        shi  1
        waitd 4
        set  0, 0
        waitd {w}
        set  0, 1
        waitd {settle}
        shi  1
        loop p{k}
        ldsr {k}
        push o
        push
        push hi""")
    return "\n".join(out + ["end:    jmp  end"]) + "\n"


STEP_WORDS = 17
POLLS = 5000  # how often an answer is asked for before the Player is given up


def referee(limit_ns, clock_hz):
    return contract.Program(contract.Contract(f"""
name: shmoo
bus: {{ppm: 100, skew: 1ns, vil: 0.242, vih: 0.606}}
lines: {{P: {{rise: scope 2ns, fall: scope 2ns}}}}
rules: {{width: {{from: P fall, to: P rise, min: {limit_ns:g}ns}}}}
""", clock_hz), report="none", words=refasm.program_words(0))


def session(widths, claim_ns, clock_hz=host.CLOCK_HZ):
    """The whole sweep as a generator of packets: yields one, is sent (ok, data byte). Returns the rows
    [{w: programmed cycles, min, max: measured cycles, taken: how many of the 8, pass, viol, indet}].
    (A generator, so that the chip test and the serial port run the same code.)"""
    def must(pkt):
        ok, data = yield pkt
        if not ok:
            raise host.HostError(f"NAK for {pkt.hex()}")
        return data

    def word(i):
        lo = yield from must(host.pkt_stats_read(i, 0))
        return (yield from must(host.pkt_stats_read(i, 1))) << 8 | lo

    if not refasm.stats_minmax():
        raise host.HostError("this chip variant has no min / max counters: nothing to measure with")
    prog, rows = referee(claim_ns, clock_hz), []
    shortest = prog.asmb.short[0] + 1 + U  # (shorter levels may be flagged, and then are not measured)
    if min(widths) < shortest:
        raise host.HostError(f"pulses under {shortest} clock cycles cannot be measured")
    img0 = prog.asmb.image(prog.words)
    glob = refasm.global_image({0: (2, 1)}, host.mux_config("0:uio0"))
    per_load = min(256, (refasm.program_words(1) - 4) // STEP_WORDS)
    for start in range(0, len(widths), per_load):
        part = widths[start:start + per_load]
        for e in (1, 0):
            yield from must(host.pkt_run(False, e))
        while (yield host.pkt_pop(1))[0]:
            pass  # (RUN keeps the FIFOs: an answer left by an interrupted run would shift all that follow)
        img1, _ = host.assemble(player(part), clock_hz, engine=host.PLAYER)
        for p in host.load_system_packets(glob, {0: img0, 1: img1}):
            yield from must(p)
        for e in (0, 1):  # the Referee first: it sees the very first pulse
            yield from must(host.pkt_run(True, e))
        for k, w in enumerate(part):
            yield from must(host.pkt_stats_clear(0))
            yield from must(host.pkt_push(0, 1))
            got, polls = [], 0
            while len(got) < 3:
                ok, byte = yield host.pkt_pop(1)
                if ok:
                    got.append(byte)
                polls += 1
                if polls > POLLS:
                    raise host.HostError(f"width {w}: no answer from the Player")
            if got[0] != k & 0xFF:
                raise host.HostError(f"width {w}: the answer of step {got[0]} came for step {k}")
            answers = got[2] << 8 | got[1]
            if answers & 0x5555:
                raise host.HostError(f"width {w}: uio[1] was high before a pulse: no device, or one whose answer is "
                                     "latched or slow (it must be low again 2 us after it was sampled)")
            yield from must(host.pkt_stats_latch(0))
            vals = []
            for i in range(5):
                vals.append((yield from word(i)))
            rows.append(dict(zip(("pass", "viol", "indet", "min", "max"), vals), w=w, taken=bin(answers & 0xAAAA).count("1")))
    return rows


def bracket(rows):
    """-> (low, high) cycles: the device's shortest accepted pulse lies between them. None: that side was
    not reached. Raises if the device is not consistent (it takes a pulse and refuses a longer one)."""
    for r in rows:
        if r["pass"] + r["viol"] + r["indet"] != REPEATS:
            raise host.HostError(f"width {r['w']}: {r['pass'] + r['viol'] + r['indet']} pulses measured, not {REPEATS}")
        # A counter that holds no measurement must never pass for one (0 after a clear, or a chip without
        # these counters). The pin is the chip's own: a real one is within U of the width that was sent.
        if not 0 < r["min"] <= r["max"] or max(abs(r["min"] - r["w"]), abs(r["max"] - r["w"])) > U:
            raise host.HostError(f"width {r['w']}: measured {r['min']} to {r['max']} cycles: that is no measurement of this pulse")
    # a width taken only sometimes is at the device's limit: it is on neither side for certain
    low = max((r["min"] for r in rows if r["taken"] == 0), default=None)
    high = min((r["max"] for r in rows if r["taken"] == REPEATS), default=None)
    worst = max((r["min"] for r in rows if r["taken"] < REPEATS), default=None)
    if high is not None and worst is not None and worst > high:
        raise host.HostError(f"the device takes every pulse of {high} cycles but not every one of {worst}: it has no single limit")
    return None if low is None else low - U, None if high is None else high + U


def verdict(low, high, claim):
    """The claim "every pulse of `claim` cycles or more is accepted". Only a sweep that saw the device both
    refuse and accept says anything: a dead input refuses all, and a stuck one takes all."""
    if low is None or high is None:
        return "CAN'T TELL"
    return "holds" if high <= claim else "is broken" if low >= claim else "CAN'T TELL"


def report(rows, claim_ns, clock_hz=host.CLOCK_HZ):
    ns = 1e9 / clock_hz
    out = [f"{'sent':>9} {'measured':>15}   taken"]
    for r in rows:
        m = f"{r['min']}" if r["min"] == r["max"] else f"{r['min']}-{r['max']}"
        out.append(f"{r['w'] * ns:7.1f}ns {m:>9} cycles   {'#' * r['taken']:8} {r['taken']} of {REPEATS}")
    low, high = bracket(rows)
    side = [f"more than {low * ns:.1f} ns" if low is not None else "", f"less than {high * ns:.1f} ns" if high is not None else ""]
    out.append(f"The device's shortest accepted pulse is {' and '.join(s for s in side if s) or 'not found'}.")
    v = verdict(low, high, claim_ns / ns)
    out.append("(At the chip's pin, in cycles of its clock, for a device with one limit.)")
    if low is None or high is None:
        out.append(f"No width was {'refused' if low is None else 'accepted'}: check the wiring, or sweep wider.")
    out.append(f"The claim \"{claim_ns:g} ns is enough\": {v}." if v == "CAN'T TELL" else f"The claim \"{claim_ns:g} ns is enough\" {v}.")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--port", required=True)
    for name in ("from", "to", "claim"):
        ap.add_argument(f"--{name}", required=True, dest=name, help="a time, for example 250ns")
    ap.add_argument("--step", type=int, default=1, help="clock cycles per step")
    args = ap.parse_args(argv)
    a = refasm.Assembler(host.CLOCK_HZ)
    lo, hi, claim = (a.cycles(getattr(args, n)) for n in ("from", "to", "claim"))
    claim_ns = float(claim) * 1e9 / host.CLOCK_HZ
    link = host.Referee(args.port)
    try:
        link.must(host.pkt_id())
        link.fast()
    except host.HostError:  # (the chip keeps the fast rate of an earlier run until its reset)
        link.ser.baudrate = host.CLOCK_HZ // host.FAST_DIV
        link.ser.reset_input_buffer()
        link.must(host.pkt_id())
    s, answer = session(list(range(int(lo), int(hi) + 1, args.step)), claim_ns), None
    try:
        while True:
            answer = link.transact(s.send(answer))[:2]
    except StopIteration as done:
        print(report(done.value, claim_ns))


if __name__ == "__main__":
    main()
