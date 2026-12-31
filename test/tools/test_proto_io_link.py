# SPDX-License-Identifier: Apache-2.0
"""IO-Link (SDCI) on the Player bench: the Player is a master port at COM3, the test's device wakes up, reads the
master's message and answers. Source: IO-Link Interface and System Specification 1.1.3 (June 2019): 5.3.3 (frame,
transmission characteristics, wake-up), 7.3.2.2 (start-up), Annex A (M-sequence, checksum, t1, t2, tA). The device and
the checksum are written here from that text; sigrok's `uart` decoder reads the wire as a second opinion.

Levels are UART logic: 1 = C/Q at 0 V (idle), 0 = 24 V. T is one bit, 60 MHz / 230,400 = 260.4167 clocks."""

import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from protocol_bench import Bench, have_sigrok, judged, player, sigrok  # noqa: E402
from bench import Device  # noqa: E402

T = 60e6 / 230400
US = 60
SETTLED = 1000
SRC = Path(__file__).resolve().parents[2] / "firmware/protocols/io_link.s"
READ, PAGE = 0x80, 0x20  # MC: bit 7 read; channel 1 (bits 6-5) = page


def checksum(octets, kind=0):
    """A.1.6: XOR of all octets (the check octet with its checksum bits 0) and the seed 0x52, folded from 8 to 6 bits; the
    two top bits of the check octet carry the M-sequence type or the status."""
    x = 0x52
    for o in octets:
        x ^= o
    x ^= kind << 6
    d = [x >> i & 1 for i in range(8)]
    six = [d[1] ^ d[0], d[3] ^ d[2], d[5] ^ d[4], d[7] ^ d[6], d[6] ^ d[4] ^ d[2] ^ d[0], d[7] ^ d[5] ^ d[3] ^ d[1]]
    return kind << 6 | sum(b << i for i, b in enumerate(six))


def test_checksum_of_two_octets_folded_by_hand():
    # read MinCycleTime (page channel, address 2): MC = A2. 52 ^ A2 = F0 = 1111 0000: D5 = 1^1^0^0 = 0, D4 = 1^1^0^0 = 0,
    # D3 = 1^1 = 0, D2 = 1^1 = 0, D1 = D0 = 0: CKT 00
    assert checksum([0xA2]) == 0x00
    # write MasterCommand 97 (startup) to address 0: MC = 20, OD = 97. 52^20^97 = E5 = 1110 0101: D5 = D7^D5^D3^D1 = 1^1^0^0 = 0,
    # D4 = D6^D4^D2^D0 = 1^0^1^1 = 1, D3 = D7^D6 = 0, D2 = D5^D4 = 1, D1 = D3^D2 = 1, D0 = D1^D0 = 1: 010111
    assert checksum([0x20, 0x97]) == 0x17


def read_page(address):
    mc = READ | PAGE | address
    return [mc, checksum([mc])]


def write_page(address, value):
    mc = PAGE | address
    return [mc, checksum([mc, value]), value]


def host(message, wake=False):
    return [2] * wake + [v for i, b in enumerate(message) for v in (int(i == len(message) - 1), b)]


class Port(Device):
    """The master's transceiver: DIR 1 drives C/Q with TX (it wins over a device: a wake-up current), and RX follows C/Q."""

    def __init__(self, idle=1):
        super().__init__()
        self.tx, self.dir, self.dev = 1, 0, None
        self.idle = idle

    def sample(self, c, lv):
        self.tx, self.dir, self.dev = lv["tx"], lv["dir"], lv["dev"]

    def drive(self, c):
        if self.dir:
            return {"cq": self.tx}
        return {"cq": self.idle if self.dev is None else self.dev}


class IoDevice(Device):
    """An IO-Link device at COM3. `ta`, `t2` in bits (its own answer: from the end of the last stop bit it received, which
    is ten and a half bits after it saw the start bit's edge plus the stop's half). `bit`: its own bit in clocks.
    awake: no wake-up needed. fault: "parity" or "stop" (of the reply's first byte), "mute"."""

    def __init__(self, ta=5.0, t2=0.0, bit=T, awake=True, sio=None, fault=None, cks_status=0):
        super().__init__()
        self.ta, self.t2, self.bit, self.awake, self.fault, self.status = ta, t2, bit, awake, fault, cks_status
        self.out = sio  # the switching output's level before the wake-up (None: off)
        self.page = {0x02: 0x04, 0x03: 0x11, 0x04: 0x11, 0x05: 0x82}
        self.got, self.messages, self.writes, self.replies = [], [], [], []
        self.prev, self.start, self.low_at, self.woken = 1, None, None, None
        self.edges, self.sent_at, self.ends = [], [], []

    def drive(self, c):
        while self.edges and c >= self.edges[0][0]:
            self.out = self.edges.pop(0)[1]
        return {"dev": self.out}

    def sample(self, c, lv):
        cq, p = lv["cq"], self.prev
        self.prev = cq
        if not self.awake:
            if cq != p:
                if self.low_at is not None and 75 * US <= c - self.low_at <= 85 * US:
                    self.awake, self.out, self.woken = True, None, c
                self.low_at = c
            return
        if self.edges or lv["dir"] == 0 and self.start is None:
            return  # talking itself, or nobody drives
        if self.start is None:
            if p == 1 and cq == 0:
                self.start, self.bits = c, []
            return
        # each bit read at 0.56 of its time: inside Table 9's window (0.35 to 0.78)
        if c >= self.start + (len(self.bits) + 0.56) * self.bit:
            self.bits.append(cq)
            if len(self.bits) == 11:
                b = self.bits
                if b[0] or not b[10] or sum(b[1:10]) % 2:
                    self.err(c, f"bad frame {b}")
                self.got.append(sum(v << i for i, v in enumerate(b[1:9])))
                self.message(self.start + 11 * self.bit)
                self.start = None

    def message(self, end):
        g = self.got
        need = 2 if g[0] & READ else 3
        if len(g) < need:
            return
        mc, ckt, od = g[0], g[1], g[2:]
        self.got = []
        if ckt != checksum([mc] + od):
            self.err(end, f"checksum {ckt:02X} of {bytes(g).hex()}")
            return
        self.messages.append(bytes(g))
        self.ends.append(end)
        if mc & READ:
            body = [self.page.get(mc & 0x1F, 0)]
        else:
            self.writes.append((mc & 0x1F, od[0]))
            body = []
        reply = body + [checksum(body, self.status)]
        if self.fault == "mute":
            return
        self.replies.append(bytes(reply))
        t = end + self.ta * self.bit
        for k, octet in enumerate(reply):
            bits = [0] + [octet >> i & 1 for i in range(8)]
            bits += [sum(bits) % 2, 1]
            if k == 0 and self.fault == "parity":
                bits[9] ^= 1
            if k == 0 and self.fault == "stop":
                bits[10] = 0
            self.sent_at.append(t)
            self.edges += [(t + i * self.bit, v) for i, v in enumerate(bits)]
            t += (11 + self.t2) * self.bit
        self.edges.append((t, None))


def wire(device=None, equ=None, idle=1, program="io_link.s"):
    b = Bench()
    b.net("tx", pull=1)
    b.net("dir", pull=0)
    b.net("cq", pull=1)
    b.net("dev")
    e = player(b, program, {"uio0": "tx", "uio1": "dir", "uio4": "cq"}, {"uio0": "pp", "uio1": "pp"}, equ)
    e.host_every = 1200
    b.add(Port(idle))
    if device is not None:
        b.add(device)
    b.run(SETTLED)
    return b, e


def talk(message, device=None, wake=False, equ=None, program="io_link.s", outs=None, extra=0):
    """One message and what comes back, until the Player reports the end. -> (bench, OUT)"""
    b, e = wire(device, equ, program=program)
    e.send(host(message, wake))
    ends = (1, 2, 3, 4)

    def over():
        o = [v for v in e.out()]
        while o and o[0] == 5:
            o.pop(0)
        return any(v in ends for v in o[::2])
    b.run_until(over, round((len(message) + 12) * 11 * T) + wake * 60_000 + extra)
    b.run(400)
    if outs is not None:
        assert e.out() == outs, e.out()
    return b, e.out()


def waves(b):
    return b.wave("cq")[SETTLED:], b.wave("dir")[SETTLED:]


def table(b):
    return judged("io_link", *waves(b))


def frames(wave, bit=T, start=0):
    """-> [(start, byte)]: 8E1, least significant first, each bit read in its middle; parity and stop checked."""
    out, c = [], start
    while True:
        while c < len(wave) and not (wave[c] == 0 and wave[c - 1] == 1):
            c += 1
        if c + round(11 * bit) >= len(wave):
            return out
        bits = [wave[round(c + (k + 0.5) * bit)] for k in range(11)]
        assert bits[0] == 0 and bits[10] == 1 and sum(bits[1:10]) % 2 == 0, (c, bits)
        out.append((c, sum(v << i for i, v in enumerate(bits[1:9]))))
        c = round(c + 10.5 * bit)


def test_start_up_wake_up_then_read_min_cycle_time():
    """The specification's start-up (Figure 31, step 1): WURQ, TREN, TDMT, read MinCycleTime at COM3; the device answers."""
    d = IoDevice(awake=False)
    b, _ = talk(read_page(2), d, wake=True, outs=[5, 0, 0x04, 0, checksum([0x04]), 1])
    assert d.errors == [] and d.messages == [bytes([0xA2, 0x00])] and d.woken is not None
    cq = b.wave("cq")
    fall = cq.index(0, SETTLED)
    rise = cq.index(1, fall)
    assert abs(rise - fall - 80 * US) < 6  # TWU: 75 to 85 us
    first = cq.index(0, rise)
    bits = (first - rise - 500 * US) / T  # TDMT, counted after TREN's 500 us
    assert 27 <= bits <= 37 and abs(bits - 32) < 0.2, bits
    t = table(b)
    assert t["wake_min"]["PASS"] == 1 and t["wake_max"]["PASS"] > 0 and all(v["VIOL"] == 0 for v in t.values()), t
    for rule in ("t1_max", "rel_max", "ta_min", "ta_max", "t2_max", "d_low_min", "d_high_min"):
        assert t[rule]["PASS"] > 0 and t[rule]["CANT"] == 0, (rule, t)
    assert t["ta_min"]["PASS"] == t["ta_max"]["PASS"] == t["rel_max"]["PASS"] + (t["rel_max"]["PASS"] == 0) == 1, t
    if have_sigrok():
        text = sigrok("uart:rx=CQ:baudrate=230400:parity=even", "uart=rx-data", {"CQ": cq[rise + 2000:]}, every=6)
        assert [int(x.split()[-1], 16) for x in text] == [0xA2, 0x00, 0x04, checksum([0x04])], text


def test_literal_bits_of_the_master_message_no_decoder():
    """A2 00 as cells on C/Q while DIR is high: start, eight bits least significant first, even parity, stop; every edge
    within one clock of its place on the ideal 230.4 kbit/s grid."""
    b, _ = talk(read_page(2), IoDevice())
    cq, dr = b.wave("cq"), b.wave("dir")
    on = dr.index(1, SETTLED)
    first = cq.index(0, on)
    cells = [0, 0, 1, 0, 0, 0, 1, 0, 1, 1, 1] + [0] * 10 + [1]
    for k, v in enumerate(cells):
        a, z = first + k * T, first + (k + 1) * T
        assert set(cq[round(a) + 1:round(z) - 1]) == {v}, k
    release = dr.index(0, on)
    assert abs(release + 1 - (first + 22 * T)) <= 1  # (DIR changes one clock before the bus follows it)


@pytest.mark.parametrize("address,value", [(3, 0x11), (4, 0x11), (5, 0x82), (0x1F, 0x00)])
def test_reads(address, value):
    d = IoDevice(ta=1.5, t2=2)
    talk(read_page(address), d, outs=[0, value, 0, checksum([value]), 1])
    assert d.errors == []


def test_a_write_and_its_one_octet_answer():
    d = IoDevice()
    b, _ = talk(write_page(0, 0x97), d, outs=[0, checksum([]), 1])
    assert d.writes == [(0, 0x97)] and d.errors == [] and all(v["VIOL"] == 0 for v in table(b).values())


# -- the zero of tA: the end of the last stop bit, whatever the last octet looks like ----------------------------------

LAST = [0x00, 0x01, 0x80, 0x7F, 0xFF, 0xFE, 0x55, 0xAA, 0xC0, 0xE0, 0xF0, 0x03]


@pytest.mark.parametrize("last", LAST)
def test_dir_falls_at_the_end_of_the_stop_bit_for_every_ending(last):
    """The last edge of C/Q before the release can be the stop bit's rise (parity 0) or up to ten bits earlier (high data
    bits, parity 1): the end of the stop bit has no edge of its own, so the Player makes one, DIR's fall. It must come
    11 bits after the last start bit for every pattern, and `ta_min` / `ta_max` must be answered for each."""
    b, _ = talk([0xA2, last])  # nobody answers: any octet will do
    cq, dr = b.wave("cq"), b.wave("dir")
    starts = [c for c, _ in frames(cq, start=SETTLED)]
    assert [v for _, v in frames(cq, start=SETTLED)] == [0xA2, last]
    release = dr.index(0, dr.index(1, SETTLED))
    assert abs(release + 1 - (starts[-1] + 11 * T)) <= 1.5
    # a device that answers 5 bits later is judged, whatever the ending was
    cut = [cq[SETTLED:release + 1] + [1] * round(5 * T) + [0] * 300 + [1] * 4000, dr[SETTLED:release + 1] + [0] * (round(5 * T) + 4300)]
    t = judged("io_link", *cut)
    assert t["ta_min"]["PASS"] == 1 and t["ta_max"]["PASS"] == 1 and t["ta_min"]["CANT"] == t["ta_max"]["CANT"] == 0, t
    assert all(v["VIOL"] == 0 for v in t.values()), t


@pytest.mark.parametrize("last", [0x00, 0x01, 0xFF, 0x7F])
@pytest.mark.parametrize("ta,early,late", [(0.85, "VIOL", "PASS"), (0.95, None, "PASS"), (1.0, "PASS", "PASS"), (1.1, "PASS", "PASS"),
                                           (9.9, "PASS", "PASS"), (10.0, "PASS", None), (10.1, "PASS", "VIOL"), (11.5, "PASS", "VIOL")])
def test_replies_near_both_limits(last, ta, early, late):
    """tA from 0.85 to 11.5 bits after the end of the last stop bit, for four endings (built from the master's own waves).
    Oracle: 1 to 10 bits are legal; the contract lets a reply pass up to REL = 1/16 bit early (said there)."""
    b, _ = talk([0xA2, last])
    cq, dr = b.wave("cq"), b.wave("dir")
    end = [c for c, _ in frames(cq, start=SETTLED)][-1] + 11 * T  # the oracle's zero, from the start bit
    at = round(end + ta * T)
    w = cq[SETTLED:round(end)] + [1] * (at - round(end)) + [0] * 300 + [1] * 4000
    t = judged("io_link", w, dr[SETTLED:SETTLED + len(w)])
    for rule, want in (("ta_min", early), ("ta_max", late)):
        n = t[rule]
        assert n["PASS"] + n["VIOL"] + n["CANT"] == 1, (rule, t)
        if want:
            assert n[want] == 1, (rule, ta, n)
        else:
            assert n["VIOL"] == 0, (rule, ta, n)  # legal, or inside the band


@pytest.mark.parametrize("percent", [-2.0, -1.0, -0.5, 0.5, 1.0, 2.0])
@pytest.mark.parametrize("ta", [1.05, 1.4, 9.7])
def test_a_device_with_its_own_clock(percent, ta):
    """The device's bit is off by up to 2 % (the specification bounds only the master's rate; a receiver must read what falls
    inside Table 9's window), and it times everything with that clock: also where it takes the end of the stop bit to be, 11 of
    ITS bits after the start bit. 2 % fast moves that point 0.22 bits early, so a device that aims at 1.05 bits answers
    after 0.81: too early on the wire. The oracle measures the wire; the Player reads the reply in every case."""
    d = IoDevice(ta=ta, t2=2.5, bit=T * (1 + percent / 100))
    b, _ = talk(read_page(2), d, outs=[0, 0x04, 0, checksum([0x04]), 1])
    cq = b.wave("cq")
    starts = [c for c, _ in frames(cq, start=SETTLED)]
    actual = (starts[2] - (starts[1] + 11 * T)) / T  # bits, from the master's own start bit
    t = table(b)
    assert d.errors == []
    for rule, wrong, sure in (("ta_min", actual < 1, actual > 1.02), ("ta_max", actual > 10, actual < 9.95)):
        n = t[rule]
        assert n["PASS"] + n["VIOL"] + n["CANT"] == 1 and (not n["VIOL"] or wrong) and (not sure or n["PASS"]), (rule, actual, n)
        assert not (wrong and n["PASS"]) or actual > 1 - 1 / 16 - 0.03, (rule, actual, n)  # REL: up to 1/16 bit early may pass
    assert all(t[r]["VIOL"] == 0 for r in t if r not in ("ta_min", "ta_max")), t


@pytest.mark.parametrize("ta,rule", [(0.5, "ta_min"), (11.0, "ta_max")])
def test_a_device_that_answers_at_the_wrong_time_is_accused(ta, rule):
    d = IoDevice(ta=ta)
    b, out = talk(read_page(2), d)
    assert out == [0, 0x04, 0, checksum([0x04]), 1]  # the bytes are fine: a UART alone would see nothing wrong
    assert table(b)[rule]["VIOL"] == 1


def test_a_pause_inside_the_reply():
    """t2 has no edge at its start either. Its rule bounds what can be seen: no high level inside a reply may be longer than
    seven ones, the parity bit, the stop bit and three bits of pause (12, and half a bit for the device's clock). So 4 bits
    after an octet that ends in zeros pass unseen, and after FE they are accused."""
    seen = IoDevice(t2=4)
    seen.page[2] = 0xFE
    b, out = talk(read_page(2), seen)
    assert out == [0, 0xFE, 0, checksum([0xFE]), 1] and table(b)["t2_max"]["VIOL"] == 1
    b, out = talk(read_page(2), IoDevice(t2=4))  # 04
    assert out == [0, 0x04, 0, checksum([0x04]), 1] and table(b)["t2_max"]["VIOL"] == 0
    three = IoDevice(t2=2.9)
    three.page[2] = 0xFE
    b, out = talk(read_page(2), three)
    assert table(b)["t2_max"]["VIOL"] == 0 and table(b)["t2_max"]["CANT"] == 0


# -- what the Player reports -------------------------------------------------------------------------------------------

def test_no_device():
    b, _ = talk(read_page(2), None, outs=[1])
    dr, cq = b.wave("dir"), b.wave("cq")
    assert dr[-1] == 0


@pytest.mark.parametrize("fault,outs", [("parity", [0, 0x04, 2]), ("stop", [0, 0x04, 3]), ("mute", [1])])
def test_a_faulty_reply(fault, outs):
    b, out = talk(read_page(2), IoDevice(fault=fault))
    assert out[:len(outs)] == outs


def test_a_late_host_byte_cuts_the_message_after_a_whole_stop_bit():
    b, e = wire()
    e.send([0, 0xA2])
    b.run(20 * round(T) + 3000)
    assert e.out() == [4]
    cq, dr = b.wave("cq"), b.wave("dir")
    got = frames(cq, start=SETTLED)
    assert [v for _, v in got] == [0xA2]
    assert abs(dr.index(0, dr.index(1, SETTLED)) + 1 - (got[0][0] + 11 * T)) <= 1.5


def test_a_wake_up_against_a_device_whose_output_is_on():
    """C/Q rests at 24 V (logic 0: the device's switching output is on): the pulse goes the other way."""
    d = IoDevice(awake=False, sio=0)
    b, _ = talk(read_page(3), d, wake=True, outs=[5, 0, 0x11, 0, checksum([0x11]), 1])
    assert d.errors == [] and d.woken is not None


@pytest.mark.parametrize("us", [72, 80, 88])
@pytest.mark.parametrize("sio,rest", [(None, 1), (1, 1), (0, 0)])
def test_the_wake_up_pulse_at_both_idle_levels(us, sio, rest):
    """TWU is 75 to 85 us, whichever way the pulse goes. The contract judges it only from a line at 0 V (logic 1). From a
    line held at 24 V (logic 0) a pulse of 72 or 88 us gets no verdict: no VIOLATION, and wake_min has no answer at all, also
    when all is well (Codex, C21-3). What is left there is the device: it does not wake up."""
    d = IoDevice(awake=False, sio=sio)
    b, out = talk(read_page(3), d, wake=True, equ={"WAKE": f"{us}us"})
    cq, legal = b.wave("cq"), 75 <= us <= 85
    start = cq.index(1 - rest, SETTLED)
    assert cq[SETTLED] == rest and abs(cq.index(rest, start) - start - us * US) < 6  # the pulse on the wire
    assert (d.woken is not None) == legal and (d.messages == [bytes(read_page(3))]) == legal
    assert (out == [5, 0, 0x11, 0, checksum([0x11]), 1]) == legal, out
    t = table(b)
    low, high = t["wake_min"], t["wake_max"]
    if rest:
        assert low["VIOL"] == (us < 75) and high["VIOL"] == (us > 85) and low["PASS"] == (us > 75), t
    else:
        assert low["PASS"] == low["VIOL"] == low["CANT"] == high["VIOL"] == 0 and high["PASS"] > 0, t  # (other lows)


# (release: DIR's fall against the end of the stop bit, clocks; delay: the reply after that end; what the contract says)
REL = T / 16  # 16.3 clocks


@pytest.mark.parametrize("release,delay,ta_min,ta_max", [
    (0, 230, "VIOL", "PASS"), (0, 250, "PASS", "PASS"), (0, 261, "PASS", "PASS"), (0, 2595, "PASS", "PASS"), (0, 2615, "PASS", "VIOL"),
    (16, 240, "VIOL", "PASS"), (16, 261, "CANT", "PASS"), (16, 270, "PASS", "PASS"), (16, 2615, "PASS", "PASS"), (16, 2630, "PASS", "VIOL"),
    (-16, 250, "PASS", "PASS"), (-16, 2595, "PASS", "VIOL"), (-16, 2604, "PASS", "VIOL")])
def test_what_a_verdict_on_the_reply_certifies(release, delay, ta_min, ta_max):
    """The octet ends in ones, so nothing on C/Q marks the end of the stop bit and the contract takes DIR's word for it. Built by
    hand: the reply `delay` clocks after the real end, DIR `release` clocks off. A bit is 260.4 clocks, ten are 2,604.2.
    For a port inside its allowance (0 to REL late) an accusation is always right, and a PASS certifies 15/16 bit and 10
    1/16 bits: 250 clocks and, with a late release, 2,615 pass although the standard forbids both (Codex, C21-4). A port
    that lets go early is outside the assumption, and then a legal 2,595 or 2,604 is blamed; no rule sees that port."""
    wave = [1] * 500 + [0] * 521 + [1] * (2344 + delay) + [0] * 260 + [1] * 500  # 11 bits from the start bit: 2,865
    dr = [0] * 300 + [1] * (200 + 2865 + release) + [0] * (delay + 760 - release)
    t = judged("io_link", wave, dr)
    for rule, want in (("ta_min", ta_min), ("ta_max", ta_max)):
        assert {k: t[rule][k] for k in ("PASS", "VIOL", "CANT")} == {k: int(k == want) for k in ("PASS", "VIOL", "CANT")}, (rule, t[rule])
    early, late = delay < T, delay > 10 * T
    if 0 <= release <= REL:
        assert (ta_min != "VIOL" or early) and (ta_max != "VIOL" or late)  # nobody is blamed wrongly
        assert (ta_min != "PASS" or delay >= T - REL - 2) and (ta_max != "PASS" or delay <= 10 * T + REL + 2)
    else:
        assert t["stop_kept"]["VIOL"] == t["rel_max"]["VIOL"] == 0  # the port's fault has no edge to be seen by


# -- planted faults ----------------------------------------------------------------------------------------------------

def planted(old, new):
    src = SRC.read_text()
    assert src.count(old) == 1, old
    f = tempfile.NamedTemporaryFile("w", suffix=".s", delete=False)
    f.write(src.replace(old, new))
    f.close()
    return f.name


def with_fault(old, new, message=None, **kw):
    name = planted(old, new)
    try:
        d = IoDevice(awake=not kw.get("wake"))
        b, out = talk(message or read_page(2), d, program=name, **kw)
        return b, out, d
    finally:
        Path(name).unlink()


@pytest.mark.parametrize("us,rule", [(73, "wake_min"), (87, "wake_max")])
def test_a_wake_up_pulse_of_the_wrong_length(us, rule):
    d = IoDevice(awake=False)
    b, out = talk(read_page(2), d, wake=True, equ={"WAKE": f"{us}us"})
    assert table(b)[rule]["VIOL"] == 1 and out == [5, 1] and d.messages == []


def test_releasing_half_a_bit_early():
    b, out, d = with_fault("last:   waitd 261 ", "last:   waitd 130 ", message=write_page(0, 0x97))  # (ends in 97: parity 1)
    c, _, _ = with_fault("last:   waitd 261 ", "last:   waitd 130 ")                                  # (ends in 00: parity 0)
    assert table(c)["stop_kept"]["VIOL"] == 1
    assert table(b)["stop_kept"]["VIOL"] == 0  # after a 1 the end of the stop bit cannot be told from C/Q: a known limit


def test_releasing_a_fifth_of_a_bit_late():
    b, _, _ = with_fault("last:   waitd 261 ", "last:   waitd 313 ")
    assert table(b)["rel_max"]["VIOL"] == 1


def test_a_bit_1_percent_short():
    src = SRC.read_text()
    f = tempfile.NamedTemporaryFile("w", suffix=".s", delete=False)
    f.write(src.replace("waitd 260\n", "waitd 256\n").replace("waitd 261\n", "waitd 257\n"))
    f.close()
    try:
        b, _ = talk(read_page(5), IoDevice(), program=f.name)
        assert table(b)["m_low_min"]["VIOL"] > 0
    finally:
        Path(f.name).unlink()


def test_a_pause_between_the_masters_frames():
    b, _, d = with_fault("byte:   waitd 261 ", "byte:   waitd 1000 ")
    cq = [1] * 3000 + [0] * 260 + [1] * round(11 * T) + [0] * 260 + [1] * 3000
    dr = [0] * 2700 + [1] * (len(cq) - 2700)
    assert judged("io_link", cq, dr)["t1_max"]["VIOL"] == 1


def test_odd_parity_is_the_devices_find_not_the_referees():
    b, out, d = with_fault("        sho  TX, crc            ; even parity", "        sho  TX                 ; even parity")
    assert d.errors and out == [1]
    t = table(b)
    assert all(v["VIOL"] == 0 for v in t.values()), t


def test_what_only_the_checksum_sees():
    """MC with one bit wrong and correct parity: every interval is legal; the device refuses the message."""
    d = IoDevice()
    b, out = talk([0xA3, 0x00], d)
    assert out == [1] and any("checksum" in m for m in d.errors) and all(v["VIOL"] == 0 for v in table(b).values())
