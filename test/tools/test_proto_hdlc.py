# SPDX-License-Identifier: Apache-2.0
"""Synchronous HDLC for PPP (RFC 1662) on the Player bench, as a Zilog Z85C30 with an external TRxC receive clock
sees it. The host side here builds frames from RFC 1662 (address FF, control 03, protocol, information, FCS-16,
zero-bit insertion, closing flag). The decoder, written separately, samples DATA at each CLK rise, checks the clock
period against the Z85C30's 400 ns minimum (row 20 of its Table 7, not measurable on the chip), finds flags, removes
inserted zeros, recognises aborts and checks every FCS. sigrok has no HDLC decoder."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from protocol_bench import Bench, judged, player  # noqa: E402

FLAG_BITS = [0, 1, 1, 1, 1, 1, 1, 0]  # 7Eh, least significant bit first
TCTRX = 24                            # 400 ns in 60 MHz cycles (row 20, 10 MHz grade)


def fcs16(data):
    """RFC 1662 FCS-16 (CRC-16/X-25): polynomial 0x8408 reflected, initial 0xFFFF, sent complemented."""
    c = 0xFFFF
    for byte in data:
        c ^= byte
        for _ in range(8):
            c = (c >> 1) ^ 0x8408 if c & 1 else c >> 1
    return c ^ 0xFFFF


def test_fcs_reference_value():
    assert fcs16(b"123456789") == 0x906E


def host_frame(protocol, info, corrupt=False):
    """The host's side: RFC 1662 frame, FCS low byte first, zero-bit insertion, closing flag, as (bits, n)."""
    body = bytes([0xFF, 0x03]) + protocol.to_bytes(2, "big") + bytes(info)
    fcs = fcs16(body) ^ (1 if corrupt else 0)
    bits, ones, out = [], 0, []
    for byte in body + fcs.to_bytes(2, "little"):
        for k in range(8):
            b = byte >> k & 1
            bits.append(b)
            ones = ones + 1 if b else 0
            if ones == 5:
                bits.append(0)
                ones = 0
    bits += FLAG_BITS
    for i in range(0, len(bits), 8):
        chunk = bits[i:i + 8]
        out += [sum(b << k for k, b in enumerate(chunk)), len(chunk)]
    return out[:-2] + [0, 0] + out[-2:]  # (any, 0): the next pair ends the frame


def start(equ=None):
    b = Bench()
    b.net("clk", pull=0)
    b.net("data", pull=0)
    e = player(b, "hdlc_tx.s", {"uio0": "clk", "uio1": "data"}, {"uio0": "pp", "uio1": "pp"}, equ)
    b.run(1000)
    assert b.started()
    return b, e


def transmit(streams, equ=None, every=1200, pause=0, tail=40 * 600, outs=None):
    """streams: host streams sent one after another, each after the previous one's OUT byte and `pause`
    cycles. The capture ends right after a falling CLK edge."""
    b, e = start(equ)
    e.host_every = every
    b.run(20 * 600)  # flags as time fill first
    for st in streams:
        n = len(e.out()) + max(1, sum(1 for i in range(1, len(st), 2) if st[i] == 0))  # an OUT per frame end
        e.send(st)
        b.run_until(lambda: len(e.out()) >= n, len(st) * max(every, 8 * 600) + 20000)
        b.run(pause)
    b.run(tail)
    assert e.out() == (outs if outs is not None else [0] * len(streams))
    clk, data = b.wave("clk")[1000:], b.wave("data")[1000:]
    last = max(t for t in range(1, len(clk)) if clk[t - 1] and not clk[t]) + 100
    return clk[:last], data[:last]


def decode(clk, data):
    """-> (frames as bytes without FCS, aborts). Asserts every period, the flags, the stuffing and each FCS."""
    rises = [t for t in range(1, len(clk)) if clk[t] and not clk[t - 1]]
    assert all(b - a >= TCTRX for a, b in zip(rises, rises[1:])), "TRxC cycle below 400 ns"
    bits = [data[t] for t in rises]
    frames, aborts, k = [], 0, 0
    while k + 8 <= len(bits) and bits[k:k + 8] != FLAG_BITS:
        k += 1  # hunt for the first flag
    cur, ones, inframe = [], 0, False
    k += 8
    while k < len(bits):
        if bits[k:k + 8] == FLAG_BITS:
            if cur:
                assert len(cur) % 8 == 0, f"frame of {len(cur)} bits"
                raw = bytes(sum(cur[i + j] << j for j in range(8)) for i in range(0, len(cur), 8))
                body, fcs = raw[:-2], int.from_bytes(raw[-2:], "little")
                assert fcs16(body) == fcs, f"FCS of {body.hex()}: {fcs:#06x}"
                frames.append(body)
            cur, ones, k = [], 0, k + 8
            continue
        b = bits[k]
        if b and ones == 6:  # a seventh one: abort, the frame is discarded
            aborts += 1
            cur, ones = [], 7
            while k < len(bits) and bits[k]:
                k += 1
            while k + 8 <= len(bits) and bits[k:k + 8] != FLAG_BITS:
                k += 1
            continue
        if not b and ones == 5:  # an inserted zero
            ones, k = 0, k + 1
            continue
        cur.append(b)
        ones = ones + 1 if b else 0
        k += 1
    return frames, aborts


LCP = 0xC021
INFOS = [[0x01, 0x01, 0x00, 0x0A, 0x02, 0x06, 0x00, 0x00, 0x00, 0x00], [0xFF] * 6, [0x7E, 0x7D, 0x00, 0xF8]]


def test_frames_flags_and_stuffing_decoded_and_judged():
    stream = sum((host_frame(LCP, info) for info in INFOS), [])
    clk, data = transmit([stream], every=300, outs=[0, 0, 0])  # a host this quick never stretches CLK
    frames, aborts = decode(clk, data)
    assert frames == [bytes([0xFF, 0x03, 0xC0, 0x21] + info) for info in INFOS] and aborts == 0
    rises = [t for t in range(1, len(clk)) if clk[t] and not clk[t - 1]]
    assert {b - a for a, b in zip(rises, rises[1:])} == {600}  # a steady 100 kHz clock
    table = judged("hdlc", clk, data)
    assert all(v["VIOL"] == 0 and v["PASS"] > 0 for v in table.values()), table
    # The capture starts inside a CLK high: its first fall and the first DATA change have no rise before
    # them in the record. Those two, and nothing else, may be CAN'T TELL.
    assert table["tTRXh"]["CANT"] <= 1 and table["thRXD"]["CANT"] <= 1 and table["tTRXl"]["CANT"] <= 1, table


def test_a_pause_between_frames_is_filled_with_flags():
    clk, data = transmit([host_frame(LCP, INFOS[0]), host_frame(LCP, INFOS[2])], pause=60 * 600)
    frames, aborts = decode(clk, data)
    assert frames == [bytes([0xFF, 0x03, 0xC0, 0x21] + INFOS[0]), bytes([0xFF, 0x03, 0xC0, 0x21] + INFOS[2])]
    assert aborts == 0


# A frame's last pair carries 1..8 bits (the closing flag's tail); each n takes its own path in the firmware.
# These payloads were found by search so that, stuffed and closed, the frame's last pair has exactly n bits.
ENDS_IN = {1: [104, 0xFF, 0xFF, 0xFF], 2: [2], 3: [0], 4: [31], 5: [159], 6: [126, 0xFF], 7: [241, 0xFF],
           8: [230, 0xFF, 0xFF]}


@pytest.mark.parametrize("n", sorted(ENDS_IN))
def test_a_good_frame_whose_last_pair_has_n_bits(n):
    stream = host_frame(LCP, ENDS_IN[n])
    assert stream[-1] == n and stream[-3] == 0  # the end marker, then a last pair of n bits
    clk, data = transmit([stream])
    assert decode(clk, data) == ([bytes([0xFF, 0x03, 0xC0, 0x21] + ENDS_IN[n])], 0)
    assert all(v["VIOL"] == 0 for v in judged("hdlc", clk, data).values())


def test_a_late_n_only_stretches_one_low():
    clk, data = transmit([host_frame(LCP, INFOS[1])], every=1500)
    assert decode(clk, data)[0] == [bytes([0xFF, 0x03, 0xC0, 0x21] + INFOS[1])]


def test_a_late_last_pair_is_waited_for_not_aborted():
    # the host stalls right after the end marker: the Player holds CLK low and finishes the frame
    full = host_frame(LCP, INFOS[0])
    b, e = start()
    e.host_every = 1200
    b.run(20 * 600)
    e.send(full[:-2])
    b.run(len(full) * 8 * 600 + 60 * 600)  # everything but the last pair, then a long stall
    assert e.out() == []                   # no abort while waiting for the announced last pair
    e.send(full[-2:])
    b.run_until(lambda: e.out() == [0], 20 * 600)
    b.run(20 * 600)
    clk, data = b.wave("clk")[1000:], b.wave("data")[1000:]
    assert decode(clk, data) == ([bytes([0xFF, 0x03, 0xC0, 0x21] + INFOS[0])], 0)


def test_underrun_inside_a_frame_aborts_it():
    # one byte per 400 us: far slower than the 40 us per byte the wire needs inside a frame
    clk, data = transmit([host_frame(LCP, INFOS[0])[:8]], every=24000, outs=[1])
    frames, aborts = decode(clk, data)
    assert frames == [] and aborts == 1


def test_abort_discards_the_frame():
    part = host_frame(LCP, INFOS[0])[:6]  # three chunks of the frame, then seven ones and a flag
    clk, data = transmit([part + [0x7F, 7, 0x7E, 8] + host_frame(LCP, INFOS[2])])
    frames, aborts = decode(clk, data)
    assert aborts == 1 and frames == [bytes([0xFF, 0x03, 0xC0, 0x21] + INFOS[2])]


def test_fcs_fault_is_caught_by_the_decoder_not_the_referee():
    clk, data = transmit([host_frame(LCP, INFOS[0], corrupt=True)])
    assert all(v["VIOL"] == 0 for v in judged("hdlc", clk, data).values())
    with pytest.raises(AssertionError, match="FCS"):
        decode(clk, data)


def test_fill_of_ones_instead_of_flags_is_caught():
    clk, data = transmit([host_frame(LCP, INFOS[0])], {"FLAG": 0xFF})
    frames, aborts = decode(clk, data)
    assert frames == []  # no opening flag before it: the frame is never received


def test_too_fast_a_clock_is_caught_by_the_decoder_and_never_passed():
    """HALF 7: a 233 ns cycle and highs and lows of 117 ns or less (the n chain's cycles squeeze some to 2-4),
    all below the Z85C30's limits. The decoder refuses the period; the Referee never PASSes a high or low that
    short, and accuses nothing (its events come too fast: lost, counted)."""
    clk, data = transmit([host_frame(LCP, INFOS[1])], {"HALF": 7, "LAG": 2}, every=10, tail=2000)
    with pytest.raises(AssertionError, match="cycle"):
        decode(clk, data)
    from protocol_bench import ROOT, capture, contract
    prog = contract.Program(contract.Contract((ROOT / "contracts/hdlc.yaml").read_text()))
    verdicts, lost = capture.judge(prog, [[0] * 40 + clk + [0] * 400, [0] * 40 + data + [data[-1]] * 400])
    assert not [v for v in verdicts if v[0] in ("tTRXh", "tTRXl") and v[2] == "PASS" and v[1] <= 7], verdicts[:5]
    assert not [v for v in verdicts if v[2] == "VIOL"]


def test_rfc1662_good_fcs_residue_no_decoder():
    """RFC 1662 Appendix C: running the FCS over a frame AND its transmitted FCS (low byte first) leaves
    PPPGOODFCS16 = 0xF0B8 in the register (initial 0xFFFF, no final complement)."""
    for info in INFOS:
        body = bytes([0xFF, 0x03, 0xC0, 0x21] + info)
        c = 0xFFFF
        for byte in body + fcs16(body).to_bytes(2, "little"):
            c ^= byte
            for _ in range(8):
                c = (c >> 1) ^ 0x8408 if c & 1 else c >> 1
        assert c == 0xF0B8


def test_literal_wire_bits_no_decoder():
    """RFC 1662 5.5: octets least significant bit first; flags 01111110; a 0 after five 1s. Written by hand: idle
    flags, then FF 03 on the wire as 11111 0 111, 11 0 000000 (the run of ones carries across the octet)."""
    clk, data = transmit([host_frame(LCP, INFOS[0])])
    bits = "".join(str(data[t]) for t in range(1, len(clk)) if clk[t] and not clk[t - 1])
    assert "01111110" + "111110111" + "110000000" in bits  # a flag, then the frame's first two octets
    assert bits.count("01111110") >= 3                       # flags before and after it
