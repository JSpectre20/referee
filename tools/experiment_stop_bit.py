#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Same bytes, same contract, three answers.

    python3 tools/experiment_stop_bit.py        regenerates docs/results/stop_bit.json

The Player sends the same two bytes three times as UART 115200 8N1. Only the stop bit between them
changes. An ordinary UART decoder accepts all three; the Referee, with the shipped contracts/uart.yaml
(every run lasts at least 98% of a bit), answers VIOLATION, CAN'T TELL and PASS for that stop bit.

Both engines run on the reference model, the Referee on the pin the Player drives. The program takes both
bytes before it sends, so the host's timing cannot change the wave (`pace`, tested). test/test.py runs the
same images on the chip's RTL."""

import itertools
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "spike")]
import contract  # noqa: E402
import refasm  # noqa: E402
import referee_host as host  # noqa: E402
from refmodel import Model  # noqa: E402

PROGRAM = ROOT / "firmware" / "demos" / "uart_stop_bit.s"
CONTRACT = ROOT / "contracts" / "uart.yaml"
RESULT = ROOT / "docs" / "results" / "stop_bit.json"
HZ, BIT = 60_000_000, 521
DATA = (0x35, 0x4A)  # (0x35 ends with a 0, sent last: the stop bit begins with the line's rise)
STOPS = (417, 510, 521)  # the stop bit of each variant, in cycles
WANT = ("VIOLATION", "INDETERMINATE", "PASS")
RULE = "run_min"


def images():
    """-> (global image, {engine: image}, the compiled contract). Every verdict is streamed."""
    prog = contract.Program(contract.Contract(CONTRACT.read_text()), words=refasm.program_words(0))
    player, _ = host.assemble(PROGRAM.read_text(), engine=host.PLAYER)
    glob = refasm.global_image(host.pin_config("0:pp", host.PLAYER), host.mux_config("0:uio0"))
    return glob, {0: prog.asmb.image(prog.words), 1: player}, prog


def uart_bytes(wave, bit=BIT):
    """An ordinary 8N1 receiver, written from the frame's definition: from each start bit's fall it samples
    the middle of the start bit, of the eight data bits and of the stop bit. -> [(byte, framing ok)]"""
    out, t = [], 1
    while t < len(wave) - 10 * bit:
        if wave[t - 1] == 1 and wave[t] == 0 and wave[t + bit // 2] == 0:
            bits = [wave[t + bit // 2 + k * bit] for k in range(1, 10)]
            out.append((sum(b << k for k, b in enumerate(bits[:8])), bits[8] == 1))
            t += 9 * bit + bit // 2  # from the middle of the stop bit on, look for the next start
        t += 1
    return out


def stop_bit(wave, bit=BIT):
    """(start, length) of the stop bit between the two frames, read off the wave: the high run that contains the
    middle of the first frame's stop bit."""
    first = next(t for t in range(1, len(wave)) if wave[t - 1] == 1 and wave[t] == 0)
    middle = first + 9 * bit + bit // 2
    assert wave[middle] == 1
    a = b = middle
    while wave[a - 1] == 1:
        a -= 1
    while wave[b] == 1:
        b += 1
    return a, b - a


def send(variant, data=DATA, pace=1200):
    """The Player sends `data` with this variant's stop bit, the Referee judges. `pace`: cycles between two bytes
    of the host (1200 = 20 us, a command and its reply at 3 Mbaud).
    -> (the line's level per cycle since the first data byte was given, [(cycle, verdict header)])."""
    glob, imgs, _ = images()
    m = Model()
    for i, w in enumerate(glob):
        m.write_global(i, w)
    m.set_crc(0, refasm.crc16(glob))
    for e, img in imgs.items():
        for i, w in enumerate(img):
            m.write_engine(i, w, e)
        m.set_crc(1 + e, refasm.crc16(img))
    wave, verdicts = [], []

    def step(n=1):
        for _ in range(n):
            out, oe, _ = m.pins()
            m.step(0xF0, out & oe)
            wave.append(out & oe & 1)
            v = m.verdict_pop()
            if v is not None:
                verdicts.append((len(wave), host.decode_verdict(v)))
    for e in (1, 0):  # the order `referee_host.py load2` uses
        assert m.run(e)
        step(refasm.program_words(e) + 200)
    wave.clear()
    verdicts.clear()
    for byte in (variant, *data):
        assert m.in_push(byte, 1)
        step(pace)
    step(21 * BIT + 600)
    assert m.out_pop(1) == 0 and m.eng[1].status() & 0x1F == m.eng[1].status() & 0x04, "the Player finished (idle PULLs set IN_UNDERRUN)"
    return wave, verdicts


def measure(variant, data=DATA, pace=1200):
    wave, verdicts = send(variant, data, pace)
    start, length = stop_bit(wave)
    slot = images()[2].idx[RULE]
    end = start + length  # the verdict on the stop bit comes just after the edge that ends it
    (stop,) = [v for c, v in verdicts if v["b"] == slot and end <= c < end + 100]
    others = [v["verdict"] for c, v in verdicts if v["b"] == slot and not end <= c < end + 100]
    flags = [k for k in ("FX", "FY", "TAG", "ORD", "P") if stop[k]]
    got = uart_bytes(wave)
    return {"variant": variant, "stop_cycles": length, "stop_ns": round(length * 1e9 / HZ, 1), "stop_bits": round(length * 115200 / HZ, 3),
            "decoded": [f"{b:02X}" for b, _ in got], "framing_ok": all(ok for _, ok in got),
            "verdict": stop["verdict"], "flags": flags,
            "other_runs": {v: others.count(v) for v in sorted(set(others))}}


def experiment():
    rows = [measure(v) for v in range(len(STOPS))]
    row = next(r for r in images()[2].cert["rules"] if r["rule"] == RULE)
    for r, length, want in zip(rows, STOPS, WANT, strict=True):
        assert r["stop_cycles"] == length and r["verdict"] == want and not r["flags"], r
        assert r["decoded"] == [f"{b:02X}" for b in DATA] and r["framing_ok"], r
    return {"program": "firmware/demos/uart_stop_bit.s", "contract": "contracts/uart.yaml", "rule": RULE, "limit": row["limit"],
            "certificate": {"violation_ns": row["violation_ns"], "pass_ns": row["pass_ns"]}, "clock_hz": HZ,
            "bytes": [f"{b:02X}" for b in DATA], "rows": rows}


def main():
    r = experiment()
    RESULT.write_text(json.dumps(r, indent=1) + "\n")
    print(f"the same bytes, {' '.join(r['bytes'])}, three times; rule: every run at least {r['limit']}")
    for row in r["rows"]:
        print(f"stop bit {row['stop_cycles']:3} cycles, {row['stop_ns']:6.1f} ns ({row['stop_bits']:.3f} bit)   decoder: "
              f"{' '.join(row['decoded'])}, framing {'ok' if row['framing_ok'] else 'ERROR'}   Referee: {row['verdict'].replace('INDETERMINATE', 'CAN' + chr(39) + 'T TELL')}")


if __name__ == "__main__":
    main()
