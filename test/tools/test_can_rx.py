# SPDX-License-Identifier: Apache-2.0
"""Classical CAN receiver on the Player. Two transmitters share only the wire format."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from protocol_bench import Bench, FW, have_sigrok, judged, player, sigrok  # noqa: E402
from bench import Device  # noqa: E402
from can_bitstream import Frame, Wire, remainder  # noqa: E402
from test_proto_can import decoded, host_bytes  # noqa: E402

OK, STUFF, CRC, FORM, ACK = range(5)
BIT = 120
ESC = 0x7e


class Source(Device):
    def __init__(self, start, levels):
        super().__init__()
        self.start, self.levels = start, levels

    def drive(self, c):
        i = c - self.start
        return {"can": 0} if 0 <= i < len(self.levels) and not self.levels[i] else {}


def receiver(program="can_rx.s", every=1200, equ=None):
    b = Bench()
    b.net("can", pull=1)
    rx = player(b, program, {"uio0": "can"}, {"uio0": "od"}, equ)
    rx.host_every = every
    return b, rx


def unpack(body):
    if body[1] & 8:
        ident = (body[0] << 21 | (body[1] >> 5) << 18 | (body[1] & 7) << 15 |
                 body[2] << 7 | body[3] >> 1)
        rtr, n = body[3] & 1, 4
    else:
        ident = body[0] << 3 | body[1] >> 5
        rtr, n = body[1] & 16, 2
    dlc = body[n] & 15
    data = bytes(body[n + 1:])
    assert len(data) == (0 if rtr else dlc)
    return Frame(ident, data, n == 4, dlc if rtr else None)


def records(out):
    """Only expose data to the caller after the terminal status."""
    result, body = [], []
    stream = iter(out)
    for value in stream:
        if value == ESC:
            code = next(stream)
            if code != ESC:
                assert code in range(5)
                result.append((code, unpack(body) if code == OK else None))
                body = []
                continue
        body.append(value)
    assert not body
    return result


def receive(wire, ppm=0, phase=0, start=3000, **kw):
    b, rx = receiver(**kw)
    levels, edges = wire.render(ppm, phase)
    b.add(Source(start, levels))
    b.run(start + len(levels) + 5000)
    wave = b.wave("can")
    return records(rx.out()), wave, [start + i for i in edges]


def test_polynomial():
    assert remainder("".join(f"{ch:08b}" for ch in b"123456789")) == 0x059e


def confirm(f, wave, ppm=0, ack=True):
    if not have_sigrok():
        return
    rate = 500_000 + ppm // 2
    lines = sigrok(f"can:can_rx=CAN:nominal_bitrate={rate}", "can", {"CAN": wave}, every=1)
    text = [ln.split(": ", 1)[1] for ln in lines]
    prefix = "Full Identifier" if f.extended else "Identifier"
    assert f"{prefix}: {f.ident} (0x{f.ident:x})" in text, text
    if f.request is not None:
        # This decoder consumes CRC as data on nonzero remote DLC.
        assert "Remote transmission request: remote frame" in text
        if f.dlc:
            assert f"Data length code: {f.dlc}" in text
        return
    assert [int(x.split("0x")[-1], 16) for x in text if x.startswith("Data byte")] == list(f.data)
    assert f"CRC-15 sequence: 0x{remainder(f.body()):04x}" in text
    assert ("ACK slot: ACK" if ack else "ACK slot: NACK") in text
    assert "End of frame" in text


@pytest.mark.parametrize("f", [
    Frame(0), Frame(9), Frame(23),  # both polarities of final CRC stuff bit
    Frame(0x3f3, b"\x7e"), Frame(0x55, b"\xff" * 8),
    Frame(0, bytes(8), True), Frame(0x1abcdeff, bytes(range(8)), True),
    Frame(0x123, request=0), Frame(0x123, request=8),
    Frame(0x12234567, extended=True, request=8),
] + [Frame(0x300 + i, bytes(range(i))) for i in range(1, 9)])
def test_receive_and_drive_only_ack(f):
    w = Wire(f)
    result, wave, edges = receive(w)
    assert result == [(OK, f)]
    levels, _ = w.render()
    levels[w.ack * BIT:(w.ack + 1) * BIT] = [0] * BIT
    assert wave == [1] * edges[0] + levels + [1] * 5000
    confirm(f, wave)


DRIFT = Frame(0x15555555, b"\x0f" * 8, True)


@pytest.mark.parametrize("phase", [0, 250, 500, 750])
@pytest.mark.parametrize("ppm", [-11000, -5000, 5000, 15000])
def test_resync(ppm, phase):
    # Test both decoded data and the transmitter's view of ACK at its 75% sample.
    w = Wire(DRIFT)
    result, wave, edges = receive(w, ppm, phase, start=3017 + phase)
    assert result == [(OK, DRIFT)]
    start, end = edges[w.ack:w.ack + 2]
    assert wave[start + (end - start) * 3 // 4] == 0
    assert wave[start - 30] == wave[end + 90] == 1
    confirm(DRIFT, wave, ppm)


@pytest.mark.parametrize("ppm", [-50000, 50000])
def test_outside_lock(ppm):
    result, wave, _ = receive(Wire(DRIFT), ppm, 500)
    assert result == [(CRC, None)]
    confirm(DRIFT, wave, ppm, ack=False)


@pytest.mark.parametrize("fault,code", [
    ("stuff", STUFF), ("crc", CRC), ("flip", CRC), ("drop", CRC),
    ("delimiter", FORM), ("ack_delimiter", FORM), ("eof", FORM),
])
def test_broken_frames(fault, code):
    f = Frame(0x321, b"\xaaUU")
    w = Wire(f, corrupt_crc=fault == "crc")
    if fault == "stuff":
        w.bits[w.stuff[0]] ^= 1
    elif fault == "flip":
        w.bits[w.real[21]] ^= 1
    elif fault == "drop":
        # Suppress an entire dominant pulse, losing both of its edges.
        i = w.real[21]
        assert w.bits[i:i+3] == [1, 0, 1]
        w.bits[i + 1] = 1
    elif fault == "delimiter":
        w.bits[w.delimiter] = 0
    elif fault == "ack_delimiter":
        w.bits[w.ack + 1] = 0
    elif fault == "eof":
        w.bits[w.ack + 8] = 0
    result, wave, edges = receive(w)
    assert result == [(code, None)]
    # Faults in ACK delimiter or EOF cannot retract a preceding ACK.
    assert wave[edges[w.ack] + 90] == int(fault not in ("ack_delimiter", "eof"))
    if have_sigrok():
        # sigrok does not check CRC or reliably reject malformed frames.
        lines = sigrok("can:can_rx=CAN:nominal_bitrate=500000", "can", {"CAN": wave}, every=1)
        assert any("Identifier: 801 (0x321)" in x for x in lines)


@pytest.mark.parametrize("ident", [9, 23])
def test_last_crc_stuff_bit(ident):
    w = Wire(Frame(ident))
    assert w.stuff[-1] == w.delimiter - 1
    w.bits[w.stuff[-1]] ^= 1
    assert receive(w)[0] == [(STUFF, None)]


def test_invalid_profile_with_valid_crc():
    f = Frame(0x123)
    body = f.body()
    for bits in (body[:-5] + "10000", body[:-4] + "1001", body[:12] + "01" + body[14:]):
        assert receive(Wire(f, body=bits))[0] == [(FORM, None)]


def test_tx_and_rx_together():
    b, rx = receiver()
    tx = player(b, "can_tx.s", {"uio0": "can", "uio1": "s"}, {"uio0": "od", "uio1": "pp"})
    tx.host_every = 1200
    b.run(3000)
    frames = [Frame(0x123, b"123"), Frame(0x1234567, b"\xff\0", True), Frame(9)]
    for f in frames:
        tx.send(host_bytes(f.ident, list(f.data), ext=f.extended))
        b.run(30000)
    assert tx.out() == [OK] * len(frames)
    assert records(rx.out()) == [(OK, f) for f in frames]
    wave = b.wave("can")
    stats = judged("can_500k", wave)
    assert all(v["PASS"] and not v["VIOL"] and not v["CANT"] for v in stats.values()), stats
    if have_sigrok():
        assert decoded(wave) == [(f.ident, list(f.data), True) for f in frames]


def test_recover_after_crc_error_and_minimum_intermission():
    b, rx = receiver()
    f = Frame(0x321, b"\x12")
    valid = Wire(f).render()[0]
    bad = Wire(f, corrupt_crc=True).render()[0]
    traffic = bad + valid * 3
    b.add(Source(3000, traffic))
    b.run(3000 + len(traffic) + 5000)
    assert records(rx.out()) == [(CRC, None)] + [(OK, f)] * 3


def test_escape_load_requires_faster_host():
    f = Frame(0x123, b"\x7e" * 8)
    assert receive(Wire(f), every=400)[0] == [(OK, f)]
    b, rx = receiver()
    rx.forbid = ("PIN_FAULT",)  # inspect the expected overflow instead
    b.add(Source(3000, Wire(f).render()[0]))
    b.run(25000)
    assert rx.model.sticky["OUT_OVF"]


@pytest.mark.parametrize("fault", ["crc", "ack", "resync", "form"])
def test_mutation_controls(tmp_path, fault):
    """Each mutation must assemble and change an observation at the host or wire."""
    src = (FW / "can_rx.s").read_text()
    old, new = {
        "crc": ("crcp 0x32", "crcp 0x30"),
        "ack": ("set  RX, 0", "set  RX, 1"),
        "resync": ("mark\n        jmp  ones", "waitd SJW+2\n        jmp  ones"),
        "form": ("jnc  formerr\n        waitd BIT", "nop\n        waitd BIT"),
    }[fault]
    assert src.count(old) == 1
    mutant = tmp_path / "mutant.s"
    mutant.write_text(src.replace(old, new))
    f = DRIFT if fault == "resync" else Frame(0x321, b"\x12")
    w = Wire(f)
    if fault == "form":
        w.bits[w.ack + 2] = 0
    result, wave, edges = receive(w, 5000 if fault == "resync" else 0, program=mutant, every=600)
    if fault == "ack":
        assert result == [(ACK, None)] and wave[edges[w.ack] + 90] == 1
    elif fault == "form":
        assert result == [(OK, f)]
    else:
        assert len(result) == 1 and result[0][0] in (CRC, STUFF, FORM)
