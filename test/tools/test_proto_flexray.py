# SPDX-License-Identifier: Apache-2.0
"""FlexRay static frames at 2.5 Mbit/s on the Player bench (FlexRay Protocol Specification 2.1 Rev. A: chapter 3
coding, chapter 4 frame format and CRCs, Appendices A and B). The host's side (header CRC, frame CRC, frame
bytes) and the decoder are written here from the specification and share no code with the firmware; sigrok's
flexray decoder is the outside opinion. The specification has no worked CRC example: the header CRC is checked
against a value from Freescale's FlexRay example configuration, quoted on NXP's community forum."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from protocol_bench import Bench, have_sigrok, judged, player, sigrok  # noqa: E402

BIT = 24  # 0.4 us at 60 MHz
TSS = 5
SETTLED = 1000


def crc(bits, size, init, poly):
    """Section 4.5.1: shift left, the next bit XOR the register's top bit decides whether to apply the polynomial."""
    r = init
    for b in bits:
        top = b ^ (r >> (size - 1) & 1)
        r = (r << 1) & ((1 << size) - 1)
        if top:
            r ^= poly
    return r


def header_crc(sync, startup, fid, plen):
    """4.5.2: 11 bits, initial 0x1A, polynomial 0x385, over sync, startup, frame ID (11) and payload length (7)."""
    return crc([sync, startup] + [fid >> (10 - i) & 1 for i in range(11)] + [plen >> (6 - i) & 1 for i in range(7)],
               11, 0x1A, 0x385)


def frame(fid, payload, cycle=0, sync=0, startup=0, ppi=0, null=1):
    """Chapter 4: 5 header bytes, the payload (an even number of bytes), the 24-bit frame CRC (channel A)."""
    plen = len(payload) // 2
    bits = [0, ppi, null, sync, startup] + [fid >> (10 - i) & 1 for i in range(11)] + [plen >> (6 - i) & 1 for i in range(7)]
    h = header_crc(sync, startup, fid, plen)
    bits += [h >> (10 - i) & 1 for i in range(11)] + [cycle >> (5 - i) & 1 for i in range(6)]
    bits += [b >> (7 - i) & 1 for b in payload for i in range(8)]
    c = crc(bits, 24, 0xFEDCBA, 0x5D6DCB)
    bits += [c >> (23 - i) & 1 for i in range(24)]
    return [sum(bits[k + i] << (7 - i) for i in range(8)) for k in range(0, len(bits), 8)]


def coded(data, tss=TSS):
    """Chapter 3: TSS LOW bits, FSS HIGH, per byte BSS (HIGH, LOW) and eight bits most significant first, FES."""
    return [0] * tss + [1] + [v for b in data for v in [1, 0] + [b >> (7 - i) & 1 for i in range(8)]] + [0, 1]


def test_header_crc_of_a_vendor_example():
    # Freescale's example configuration: frame ID 1, payload length 16 words, a sync and startup frame: 242
    assert header_crc(1, 1, 1, 16) == 242
    assert len(frame(1, [0] * 8)) == 16


def transmit(frames, equ=None, every=200, outs=None):
    b = Bench()
    b.net("txd", pull=1)
    b.net("txen", pull=1)
    e = player(b, "flexray_tx.s", {"uio0": "txd", "uio1": "txen"}, {"uio0": "pp", "uio1": "pp"}, equ)
    e.host_every = every  # 3.3 us a byte: a 3 Mbaud host
    b.run(SETTLED)
    for f in frames:
        n = len(e.out()) + 1
        e.send(f)
        b.run_until(lambda: len(e.out()) >= n, len(f) * 12 * BIT + 4000 + len(f) * every)
        b.run(40 * BIT)
    b.run(20 * BIT)
    assert e.out() == (outs if outs is not None else [0] * len(frames))
    return b.wave("txd")[SETTLED:], b.wave("txen")[SETTLED:]


def decode(txd, txen):
    """-> [(header fields, payload)], each frame's coding, header CRC and frame CRC checked."""
    out, k = [], 0
    while True:
        try:
            k = txen.index(0, k)
        except ValueError:
            return out
        end = txen.index(1, k)
        start = txd.index(0, k)
        bits = [txd[start + BIT * i + BIT // 2] for i in range((end - start) // BIT)]
        tss = bits.index(1)
        assert 3 <= tss <= 15 and bits[tss] == 1, "TSS / FSS"
        body, i = [], tss + 1
        while bits[i:i + 2] == [1, 0]:
            body.append(bits[i + 2:i + 10])
            i += 10
        assert bits[i:i + 2] == [0, 1] and i + 2 == len(bits), "FES / TxEN"
        flat = [v for byte in body for v in byte]
        sync, startup = flat[3], flat[4]
        fid = int("".join(map(str, flat[5:16])), 2)
        plen = int("".join(map(str, flat[16:23])), 2)
        assert int("".join(map(str, flat[23:34])), 2) == header_crc(sync, startup, fid, plen), "header CRC"
        assert len(body) == 5 + 2 * plen + 3, "length"
        assert crc(flat[:-24], 24, 0xFEDCBA, 0x5D6DCB) == int("".join(map(str, flat[-24:])), 2), "frame CRC"
        payload = [int("".join(map(str, b)), 2) for b in body[5:5 + 2 * plen]]
        out.append(((fid, plen, int("".join(map(str, flat[34:40])), 2), sync, startup), payload))
        k = end


PAYLOADS = [[0x55] * 8, [0x00, 0xFF, 0x12, 0x34, 0xAA, 0x0F, 0xF0, 0x81]]


def test_literal_coding_no_decoder():
    """The coded bits of a frame, cell by cell, while TxEN is low; TxEN rises at the end of the FES."""
    f = frame(1, PAYLOADS[1], sync=1, startup=1)
    txd, txen = transmit([f])
    k = txen.index(0)
    start = txd.index(0, k)
    want = [v for v in coded(f) for _ in range(BIT)]
    assert txd[start:start + len(want)] == want
    assert txen.index(1, k) - (start + len(want)) in range(-1, 3)


def test_frames_decoded_and_judged():
    frames = [frame(3, p, cycle=7) for p in PAYLOADS]
    txd, txen = transmit(frames)
    assert decode(txd, txen) == [((3, 4, 7, 0, 0), p) for p in PAYLOADS]
    table = judged("flexray", txd, txen)  # (asserts no event lost)
    assert all(v["VIOL"] == 0 for v in table.values()), table
    for rule in ("low_max", "high_max", "tss_min"):
        assert table[rule]["PASS"] > 0 and table[rule]["CANT"] == 0, table
    if have_sigrok():
        text = sigrok("flexray:channel=TXD:bitrate=2500000", "flexray", {"TXD": txd}, every=4)
        assert not any("warning" in s.lower() or "error" in s.lower() for s in text), text
        assert sum("Header CRC" in s and s.endswith("(OK)") for s in text) == 2, text
        assert sum("Frame CRC" in s and s.endswith("(OK)") for s in text) == 2, text
        assert [int(s.rsplit(" ", 1)[1], 16) for s in text if ": Data byte " in s] == PAYLOADS[0] + PAYLOADS[1]


@pytest.mark.parametrize("equ,rule", [({"TSS": 2}, "tss_min"), ({"TSS": 16}, "low_max"), ({"BIT": 18}, "low_min")])
def test_timing_mutants(equ, rule):
    txd, txen = transmit([frame(3, PAYLOADS[1])], equ, every=100)  # (a faster host for the faster bits)
    assert judged("flexray", txd, txen)[rule]["VIOL"] > 0


def test_a_late_txen_is_accused():
    src = (Path(__file__).resolve().parents[2] / "firmware/protocols/flexray_tx.s").read_text()
    old = "        waitd BIT\n        set  TXEN, 1            ; at the end of the FES"
    assert old in src
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".s", delete=False) as f:
        f.write(src.replace(old, "        waitd BIT*2\n        set  TXEN, 1"))
    try:
        b = Bench()
        b.net("txd", pull=1)
        b.net("txen", pull=1)
        e = player(b, f.name, {"uio0": "txd", "uio1": "txen"}, {"uio0": "pp", "uio1": "pp"})
        e.host_every = 200
        b.run(SETTLED)
        e.send(frame(3, PAYLOADS[1]))
        b.run(16 * 12 * BIT + 4000)
        assert e.out() == [0]
        assert judged("flexray", b.wave("txd")[SETTLED:], b.wave("txen")[SETTLED:])["fes_max"]["VIOL"] == 1
    finally:
        Path(f.name).unlink()


def test_least_significant_first_is_caught_by_the_decoder_not_the_referee():
    src = (Path(__file__).resolve().parents[2] / "firmware/protocols/flexray_tx.s").read_text()
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".s", delete=False) as f:
        f.write(src.replace("pull hi", "pull").replace("sho  TXD, msb", "sho  TXD"))
    try:
        b = Bench()
        b.net("txd", pull=1)
        b.net("txen", pull=1)
        e = player(b, f.name, {"uio0": "txd", "uio1": "txen"}, {"uio0": "pp", "uio1": "pp"})
        e.host_every = 200
        b.run(SETTLED)
        e.send(frame(3, PAYLOADS[1]))
        b.run(16 * 12 * BIT + 4000)
        txd, txen = b.wave("txd")[SETTLED:], b.wave("txen")[SETTLED:]
        assert all(v["VIOL"] == 0 for v in judged("flexray", txd, txen).values())
        with pytest.raises(AssertionError, match="CRC"):
            decode(txd, txen)
    finally:
        Path(f.name).unlink()


def test_a_slow_host_cuts_the_frame_and_reports_1():
    # one byte per 10 us: the second byte is late; the rest, if the host keeps sending, start frames that fail too
    b = Bench()
    b.net("txd", pull=1)
    b.net("txen", pull=1)
    e = player(b, "flexray_tx.s", {"uio0": "txd", "uio1": "txen"}, {"uio0": "pp", "uio1": "pp"})
    e.host_every = 600
    b.run(SETTLED)
    e.send(frame(3, PAYLOADS[1]))
    b.run(16 * 600 + 4000)
    assert e.out()[0] == 1 and set(e.out()) == {1}
    txd, txen = b.wave("txd")[SETTLED:], b.wave("txen")[SETTLED:]
    assert txen[-1] == 1 and txd[-1] == 1
    with pytest.raises((AssertionError, ValueError)):
        decode(txd, txen)
