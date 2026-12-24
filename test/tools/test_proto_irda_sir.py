# SPDX-License-Identifier: Apache-2.0
"""IrDA SIR at 115.2 kbit/s on the Player bench, LED-drive side. The wire is read back by a decoder written
here from the IrDA SIR physical layer (a zero is one short pulse in its bit cell, a one none; UART framing,
LSB first) and then as IrLAP asynchronous frames (XBOFs, BOF 0xC0, control escape 0x7D, FCS-16, EOF 0xC1),
built by the host in the test. The decoder shares no code with the firmware. sigrok has no IrDA decoder."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from protocol_bench import Bench, judged, player  # noqa: E402

C = 60e6 / 115200          # a bit cell in clock cycles, from the bit rate (520.83)
BOF, EOF, ESC, XBOF = 0xC0, 0xC1, 0x7D, 0xFF


def fcs16(data):
    """IrLAP FCS: CRC-16/X-25 (polynomial 0x1021 reflected, initial 0xFFFF, final XOR 0xFFFF)."""
    c = 0xFFFF
    for byte in data:
        c ^= byte
        for _ in range(8):
            c = (c >> 1) ^ 0x8408 if c & 1 else c >> 1
    return c ^ 0xFFFF


def test_fcs_reference_value():
    assert fcs16(b"123456789") == 0x906E  # the catalogue's check value for CRC-16/X-25


def frame(payload, xbofs=10):
    """IrLAP asynchronous frame: XBOFs, BOF, the payload and its FCS (LSB first), escaped, EOF."""
    body = bytes(payload) + fcs16(payload).to_bytes(2, "little")
    out = [XBOF] * xbofs + [BOF]
    for b in body:
        out += [ESC, b ^ 0x20] if b in (BOF, EOF, ESC) else [b]
    return out + [EOF]


def start(equ=None):
    b = Bench()
    b.net("tx", pull=0)
    e = player(b, "irda_sir_tx.s", {"uio0": "tx"}, {"uio0": "pp"}, equ)
    b.run(1000)
    assert b.started() and b.wave("tx")[-1] == 0
    return b, e


def transmit(data, equ=None, every=1200):
    b, e = start(equ)
    e.host_every = every
    e.send([~x & 0xFF for x in data])  # the host sends each byte inverted
    b.run(len(data) * max(every, round(10 * C)) + 20 * round(C))
    assert not e.host_in and not e.model.fifo_in
    return b.wave("tx")[1000:]


def pulses(wave):
    ts = [i for i in range(1, len(wave)) if wave[i] != wave[i - 1]]
    assert wave[0] == 0 and len(ts) % 2 == 0
    return list(zip(ts[::2], ts[1::2]))


def uart(wave):
    """-> bytes. A byte starts with a pulse while idle (its start bit); its cell k (k = 0 start .. 9 stop) is
    the window of one cell around start + k * C; a pulse in it is a zero. The stop cell must be dark."""
    rises = [r for r, _ in pulses(wave)]
    out, i = [], 0
    while i < len(rises):
        s = rises[i]
        bits = [0] * 10
        j = i
        while j < len(rises) and rises[j] < s + 9.5 * C:
            k = round((rises[j] - s) / C)
            assert abs(rises[j] - s - k * C) < C / 4, "pulse off its cell"
            bits[k] = 1
            j += 1
        assert bits[0] == 1 and bits[9] == 0, ("framing", bits)
        out.append(sum((1 - bits[k + 1]) << k for k in range(8)))
        i = j
    return out


def irlap(data):
    """-> [payloads]. Asserts the frame structure and every FCS."""
    frames, k = [], 0
    while k < len(data):
        while data[k] == XBOF:
            k += 1
        assert data[k] == BOF, ("BOF", k, data[k])
        k += 1
        body = []
        while data[k] != EOF:
            b = data[k]
            assert b != BOF
            if b == ESC:
                k += 1
                b = data[k] ^ 0x20
            body.append(b)
            k += 1
        k += 1
        payload, fcs = bytes(body[:-2]), int.from_bytes(bytes(body[-2:]), "little")
        assert fcs16(payload) == fcs, f"FCS of {payload.hex()}: {fcs:#06x}"
        frames.append(payload)
    return frames


# An IrLAP SNRM-like command (address 0xFF, control 0x93) and an information frame whose payload needs
# escapes (0xC0, 0xC1, 0x7D inside).
PAYLOADS = [bytes([0xFF, 0x93, 0x01, 0x02, 0x03, 0x04]), bytes([0xFE, 0x10, 0xC0, 0x7D, 0xC1, 0x55, 0x00, 0xAA])]
WIRE = frame(PAYLOADS[0], 4) + frame(PAYLOADS[1], 2)


def test_frames_decoded_and_judged():
    w = transmit(WIRE)
    data = uart(w)
    assert data == WIRE
    assert irlap(data) == PAYLOADS
    assert all(f - r == 98 for r, f in pulses(w))
    table = judged("irda_sir", w)
    assert all(v["VIOL"] == 0 for v in table.values()), table
    assert table["pulse_min"]["PASS"] == table["pulse_max"]["PASS"] == len(pulses(w)), table
    # the capture's first pulse has no fall before it: only its dark time may be CAN'T TELL
    assert table["dark_min"]["CANT"] <= 1 and table["dark_min"]["PASS"] >= len(pulses(w)) - 1, table


def test_back_to_back_bytes_keep_the_cell_grid():
    w = transmit([0x00, 0x00, 0x55, 0xAA], every=60)  # the host is ahead: bytes follow without idle
    rises = [r for r, _ in pulses(w)]
    gaps = {b - a for a, b in zip(rises, rises[1:])}
    assert gaps <= {521 * k for k in range(1, 11)}, gaps
    assert uart(w) == [0x00, 0x00, 0x55, 0xAA]


@pytest.mark.parametrize("delay", [4700, 4900, 5100, 5200])
def test_a_byte_during_the_stop_cell_keeps_the_stop_bit(delay):
    # the second byte reaches the Player while the first one's stop cell is going on
    b, e = start()
    e.send(~0x41 & 0xFF)
    b.run(delay)
    e.send(~0x42 & 0xFF)
    b.run(25 * 521)
    assert uart(b.wave("tx")[1000:]) == [0x41, 0x42]


def test_slow_host_idles_between_bytes():
    w = transmit([0x12, 0x34, 0xFF, 0x00], every=12000)
    assert uart(w) == [0x12, 0x34, 0xFF, 0x00]


@pytest.mark.parametrize("rule,high,low,want", [
    ("pulse_min", 78, 423, "VIOL"), ("pulse_min", 98, 423, "PASS"),
    ("pulse_max", 140, 423, "VIOL"), ("pulse_max", 98, 423, "PASS"),
    ("dark_min", 98, 300, "VIOL"), ("dark_min", 98, 423, "PASS"),
])
def test_one_level_near_each_limit(rule, high, low, want):
    # Oracle from Table 2 and IrPHY 1.2: pulse 1.41..2.23 us; dark >= 8.68 us / 1.0087 - 2.23 us - 2 x 6.5 % of a
    # bit = 5.247 us.
    ns = (high if rule.startswith("pulse") else low) / 0.06
    ok = {"pulse_min": ns >= 1410, "pulse_max": ns <= 2230,
          "dark_min": ns >= 1e9 / 115200 / 1.0087 - 2230 - 1e9 / 115200 * 0.13}[rule]
    assert ok == (want == "PASS")
    w = [0] * 2000 + [1] * 98 + [0] * low + [1] * high + [0] * 2000
    counts = judged("irda_sir", w)[rule]
    assert counts[want] >= 1, counts
    assert counts["VIOL"] == (1 if want == "VIOL" else 0), counts  # only the level under test


def test_legal_irphy_jitter_is_never_accused():
    """IrPHY 1.2 lets each leading edge sit up to +-6.5 % of a bit from its place, counted from the Start pulse. A
    legal transmitter at the fast end of the rate (+0.87 %) with the longest pulses (2.23 us), its edges pushed
    alternately late and early by 98 % of that jitter, brings two zeros' pulses within about 5.27 us of dark."""
    bit, f = 1 / 115200 / 1.0087, 60e6
    jit, width = 0.065 * 0.98 / 115200, 2.23e-6
    edges, t = [], 30e-6
    for _ in range(20):                      # bytes of 00h: a start and eight zeros, all pulses
        edges += [t + k * bit + (0 if k == 0 else jit if k % 2 else -jit) for k in range(9)]
        t += 10 * bit + 3e-6
    w = [0] * int((t + 30e-6) * f)
    for e in edges:
        w[int(e * f) + 1:int((e + width) * f) + 1] = [1] * (int((e + width) * f) - int(e * f))
    darks = [round(b - a - width, 9) for a, b in zip(edges, edges[1:])]
    assert min(darks) < 1 / 115200 / 1.0087 - 2230e-9 - 1 / 115200 / 16  # shorter than the old 1/16-bit limit
    table = judged("irda_sir", w)
    assert all(v["VIOL"] == 0 for v in table.values()), table
    assert table["dark_min"]["PASS"] + table["dark_min"]["CANT"] >= len(edges) - 1, table


@pytest.mark.parametrize("equ,rule", [
    ({"PULSE": 78}, "pulse_min"), ({"PULSE": 140}, "pulse_max"), ({"CELL": 395}, "dark_min"),
])
def test_timing_mutants(equ, rule):
    w = transmit([0x00, 0x00, 0x00], equ, every=60)
    assert judged("irda_sir", w)[rule]["VIOL"] > 0


def test_fcs_fault_is_caught_by_the_decoder_not_the_referee():
    bad = frame(PAYLOADS[0], 2)
    bad[-2] ^= 0x01  # damage the FCS's high byte
    w = transmit(bad)
    table = judged("irda_sir", w)
    assert all(v["VIOL"] == 0 for v in table.values()), table
    with pytest.raises(AssertionError, match="FCS"):
        irlap(uart(w))


@pytest.mark.parametrize("byte,zeros", [(0x00, list(range(1, 9))), (0xFF, []), (0x55, [2, 4, 6, 8])])
def test_literal_pulses_no_decoder(byte, zeros):
    """IrDA SIR without a decoder: a zero (start bit included) is one pulse of 3/16 of a bit in its cell, a one is
    none; the cells of a byte are 1/115200 s apart. Written out by hand per byte: the start pulse, then one pulse
    for each zero data bit k (k = 1..8, least significant first)."""
    w = transmit([byte])
    p = pulses(w)
    assert len(p) == 1 + len(zeros)
    s = p[0][0]
    assert [round((r - s) / C) for r, _ in p[1:]] == zeros
    assert all(f - r == 98 for r, f in p) and abs(98 - 3 / 16 * C) < 1  # 3/16 of a bit, within a clock
