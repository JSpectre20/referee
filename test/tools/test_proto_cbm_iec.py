# SPDX-License-Identifier: Apache-2.0
"""The Commodore serial bus on the Player bench: the Player is the controller and talker, the test's listener is a drive.
Source: the Commodore 64 Programmer's Reference Guide (1982), pages 363-366 and its "Serial bus timing" table. The
listener is written here from that text and shares nothing with the firmware; sigrok's `iec` decoder reads the wires as
a second opinion."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from protocol_bench import Bench, have_sigrok, judged, player, sigrok  # noqa: E402
from bench import Device  # noqa: E402

US = 60
SETTLED = 1000
LINES = ("atn", "clk", "data")
LISTEN, UNLISTEN, SECOND, OPEN, CLOSE = 0x20, 0x3F, 0x60, 0xF0, 0xE0


class Drive(Device):
    """A listener with device number `n`. Times in us: tat its answer to ATN, th how long it holds off "ready for
    data", tye when it notices an EOI, tei how long it says so, tf its frame handshake. It checks the talker: Ts and Tv
    at least 20 us, Tbb at least 100 us, Try at most 60 us, DATA still while CLK is high. deaf: "atn", "eoi" or "frame" (that answer
    never comes), or "release" (EOI answered, never let go)."""

    def __init__(self, n=8, tat=50, th=30, tye=250, tei=80, tf=20, deaf=None, dead_after=None):
        super().__init__()
        self.n, self.tat, self.th, self.tye, self.tei, self.tf = n, tat * US, th * US, tye * US, tei * US, tf * US
        self.deaf, self.dead_after = deaf, dead_after
        self.got = []       # (byte, under ATN, EOI)
        self.commands, self.data, self.closed = [], [], 0
        self.low, self.at, self.todo = False, None, None
        self.state, self.listening = "off", False
        self.prev = {"atn": 1, "clk": 1, "data": 1}
        self.since = {"clk": 0, "data": 0}
        self.taken = None  # when it accepted the last byte

    def later(self, c, t, what):
        self.at, self.todo = c + max(t, 1), what

    def drive(self, c):
        return {"data": 0 if self.low else None}

    def sample(self, c, lv):
        p = self.prev
        atn_fell, atn_rose = p["atn"] and not lv["atn"], lv["atn"] and not p["atn"]
        clk_fell, clk_rose = p["clk"] and not lv["clk"], lv["clk"] and not p["clk"]
        if self.at is not None and c >= self.at:
            what, self.at = self.todo, None
            getattr(self, what)(c)
        if atn_fell and self.deaf != "atn":
            self.state = "wait"
            self.later(c, self.tat, "answer")
        if atn_rose:
            self.closed += 1
            if not self.listening:
                self.state = "off"
                self.later(c, 5 * US, "let_go_of_data")
        if self.state != "off":
            if clk_rose:
                if self.state == "wait" and self.low:
                    if self.taken is not None and c - self.taken < 100 * US:
                        self.err(c, "Tbb below 100 us")
                    self.later(c, self.th, "ready")
                elif self.state == "bits":
                    if c - self.since["clk"] < 20 * US or c - self.since["data"] < 20 * US:
                        self.err(c, "Ts below 20 us")
                    self.bits.append(lv["data"])
                elif self.state == "wait" and lv["atn"]:
                    self.state = "off"  # the bus is let go
            elif clk_fell:
                if self.state == "ready":
                    self.at = None  # no EOI after all
                    self.state, self.bits = "bits", []
                    if self.eoi and c - self.let_go > 61 * US:
                        self.err(c, "Try above 60 us")
                elif self.state == "bits":
                    if c - self.since["clk"] < 20 * US:
                        self.err(c, "Tv below 20 us")
                    if len(self.bits) == 8:
                        self.state = "ack"
                        if self.deaf != "frame" or len(self.got) < (self.dead_after or 0):
                            self.later(c, self.tf, "accept")
            if self.state == "bits" and lv["clk"] and p["clk"] and lv["data"] != p["data"]:
                self.err(c, "DATA moved while CLK was high")
        for k in ("clk", "data"):
            if lv[k] != p[k]:
                self.since[k] = c
        self.prev = dict(lv)

    def let_go_of_data(self, c):
        self.low = False

    def answer(self, c):
        self.low = True

    def ready(self, c):
        self.low, self.state, self.eoi = False, "ready", False
        if self.deaf != "eoi":
            self.later(c, self.tye, "notice")

    def notice(self, c):
        self.low, self.eoi = True, True
        if self.deaf != "release":
            self.later(c, self.tei, "release")

    def release(self, c):
        self.low, self.let_go = False, c

    def accept(self, c):
        byte = sum(b << i for i, b in enumerate(self.bits))
        atn = not self.prev["atn"]
        self.got.append((byte, atn, self.eoi))
        self.low, self.state, self.taken = True, "wait", c
        if not atn:
            self.data.append(byte)
            return
        self.commands.append(byte)
        if byte == LISTEN + self.n:
            self.listening = True
        elif byte == UNLISTEN:
            self.listening = False


def message(n, sa, payload):
    """The host's pairs: LISTEN n, SECOND sa, the payload (EOI on its last byte), UNLISTEN."""
    out = [2, LISTEN + n, 3, SECOND | sa]
    for i, b in enumerate(payload):
        out += [int(i == len(payload) - 1), b]
    return out + [4, UNLISTEN]


def bus(drive=None, equ=None, every=1200):
    b = Bench()
    for n in LINES:
        b.net(n, pull=1)
    e = player(b, "cbm_iec.s", {"uio0": "atn", "uio1": "clk", "uio4": "data"}, {"uio0": "od", "uio1": "od", "uio4": "od"}, equ)
    e.host_every = every
    if drive is not None:
        b.add(drive)
    b.run(SETTLED)
    return b, e


def talk(pairs, drive=None, equ=None, every=1200, outs=None):
    """-> (bench, OUT) once every byte has been answered for, or an error has been reported."""
    b, e = bus(drive, equ, every)
    e.send(pairs)
    want = len(pairs) // 2
    b.run_until(lambda: len(e.out()) >= want or any(e.out()), want * 2500 * US + 100_000)
    b.run(200 * US)
    if outs is not None:
        assert e.out() == outs
    return b, e.out()


def both(atn, clk, data):
    """Both contracts on the same waves: two passes of the Referee."""
    first, second = judged("cbm_iec", clk, data, atn), judged("cbm_iec_eoi", clk, data, atn)
    assert first["Tv"] == second["Tv"]  # the rule both of them have
    return first | second


def table(b):
    return both(*(b.wave(n)[SETTLED:] for n in LINES))


def all_pass(t, but=()):
    return all(v["VIOL"] == 0 and (v["PASS"] > 0 or k in but) for k, v in t.items())


def test_a_message_to_drive_8():
    """LISTEN 8, SECOND 2, "OK" with EOI on the K, UNLISTEN: what the drive took, what sigrok reads, every rule."""
    d = Drive()
    b, out = talk(message(8, 2, b"OK"), d, outs=[0] * 5)
    assert d.errors == [] and d.commands == [0x28, 0x62, 0x3F] and bytes(d.data) == b"OK"
    assert d.got == [(0x28, True, False), (0x62, True, False), (0x4F, False, False), (0x4B, False, True), (0x3F, True, False)]
    assert all(b.wave(n)[-1] == 1 for n in LINES)  # the bus is free again
    t = table(b)
    assert all_pass(t), t
    assert t["Tye"]["PASS"] == t["Tei"]["PASS"] == t["Try"]["PASS"] == 1, t  # one EOI
    assert t["Tv"]["PASS"] == 40 and t["Tr"]["PASS"] == 2, t
    assert all(v["CANT"] == 0 for k, v in t.items()), t
    if have_sigrok():
        w = {n: b.wave(n) for n in LINES}
        got = sigrok("iec:data=data:clk=clk:atn=atn", "iec=gpib", w, every=60)
        assert [x.split(": ")[1].strip() for x in got] == ["L8", "R2", "O", "K", "?"] or [x.split()[-1] for x in got][:4] == ["L8", "R2", "O", "K"], got
        assert [x.split()[-1] for x in sigrok("iec:data=data:clk=clk:atn=atn", "iec=items", w, every=60)] == ["28", "62", "4F", "4B", "3F"]
        assert sum("EOI" in x.split(": ")[-1] for x in sigrok("iec:data=data:clk=clk:atn=atn", "iec=eoi", w, every=60)) == 1


FAST = {"TS": "30us", "TV": "25us"}


@pytest.mark.parametrize("payload", [b"\x00", b"\xff", b"\x55\xaa", bytes([1, 0x80, 0x0D])])
def test_payloads(payload):
    d = Drive(n=11)
    b, _ = talk(message(11, 15, payload), d, FAST, outs=[0] * (len(payload) + 3))
    assert d.errors == [] and bytes(d.data) == payload and [g[2] for g in d.got if not g[1]] == [False] * (len(payload) - 1) + [True]
    assert all_pass(table(b)), table(b)


@pytest.mark.parametrize("times", [dict(tat=1, th=1, tye=201, tei=80, tf=1), dict(tat=900, th=700, tye=900, tei=300, tf=900),
                                   dict(tat=300, th=10, tye=205, tei=61, tf=500)])
def test_fast_and_slow_listeners(times):
    d = Drive(**times)
    b, _ = talk(message(8, 0, b"\xa7\x18"), d, FAST, outs=[0] * 5)
    t = table(b)
    assert d.errors == [] and bytes(d.data) == b"\xa7\x18"
    assert all(v["VIOL"] == 0 for v in t.values()), t


def test_another_device_answers_atn_but_does_not_listen():
    """Every device answers ATN; the one that was not called lets go when ATN rises, and the data byte finds nobody."""
    d = Drive(n=9)
    b, out = talk(message(8, 2, b"X")[:6], d, FAST)  # (after OUT 2 a host would flush the UNLISTEN)
    # nobody holds DATA low, so "ready" is seen at once; the byte is an EOI byte and nobody answers the EOI
    assert out == [0, 0, 2] and d.data == [] and d.commands == [0x28, 0x62]
    assert all(b.wave(n)[-1] == 1 for n in LINES)


@pytest.mark.parametrize("drive,outs", [(None, [1]), (dict(deaf="atn"), [1]), (dict(deaf="frame", dead_after=2), [0, 0, 2]),
                                        (dict(deaf="eoi"), [0, 0, 2]), (dict(deaf="release"), [0, 0, 2])])
def test_a_missing_answer_frees_the_bus(drive, outs):
    b, out = talk(message(8, 2, b"X")[:2 * len(outs)], None if drive is None else Drive(**drive), FAST)
    assert out == outs
    assert b.wave("atn")[-1] == b.wave("clk")[-1] == 1 and (b.wave("data")[-1] == 1 or drive["deaf"] == "release" or drive["deaf"] == "frame")
    if drive is None:
        fell = b.wave("atn").index(0, SETTLED)
        assert 1000 * US <= b.wave("atn").index(1, fell) - fell <= 1010 * US  # Tat: 1 ms, then "device not present"


class SlowRise(Device):
    """The capacitance of a long cable: DATA stays low for `us` after the controller has let go of it."""

    def __init__(self, engine, us=2.5):
        super().__init__()
        self.engine, self.n, self.until = engine, round(us * US), 0

    def drive(self, c):
        if ("data", 0) in self.engine.drivers():
            self.until = c + self.n
        return {"data": 0 if c < self.until else None}


def test_a_slowly_rising_line_is_not_a_handshake():
    """LISTEN 8 ends in a zero bit: the controller itself held DATA low until a moment ago. A listener that never answers
    must still give OUT 2, not a handshake read from the line's own rise."""
    b, e = bus(None, FAST)
    d = b.add(Drive(deaf="frame"))
    b.add(SlowRise(e))
    e.send([2, 0x28])
    b.run_until(lambda: e.out(), 6000 * US)
    assert e.out() == [2] and d.commands == []


def test_the_bus_waits_for_a_slow_host():
    d = Drive()
    b, e = bus(d, FAST)
    p = message(8, 2, b"AB")
    for k in range(0, len(p), 2):
        e.send(p[k:k + 2])
        b.run_until(lambda: len(e.out()) == k // 2 + 1, 3000 * US)
        b.run([0, 700, 1500, 40, 300][k // 2] * US)
    assert d.errors == [] and bytes(d.data) == b"AB" and all_pass(table(b))


def wave_of(steps):
    """[(us, atn, clk, data)] -> three waves."""
    out = [[], [], []]
    for us, *lv in steps:
        for w, v in zip(out, lv):
            w += [v] * round(us * US)
    return out


def scene(ts=70, tv=60, tne=40, eoi=None, tlow=70, tr=30, hidden=None):
    """One byte 0x01 on ideal wires, then ATN's release; the parts under test in us. eoi: (tye, tei, try). hidden: the
    listener answers while the talker still holds the last zero (no edge), and ATN goes this long after the last clock."""
    a = int(eoi is not None)  # an EOI belongs to a data byte: ATN high
    s = [(400, 1, 1, 1), (150, a, 0, 0), (30, a, 1, 0)]     # ready to send, the listener holds off
    s += [(tne, a, 1, 1)] if eoi is None else [(eoi[0], a, 1, 1), (eoi[1], a, 1, 0), (eoi[2], a, 1, 1)]
    s += [(5, a, 0, 1), (tlow, a, 0, 1), (tv, a, 1, 1)]      # a one
    s += [(5, a, 0, 1), (ts, a, 0, 0), (tv, a, 1, 0)]        # a zero: DATA moves 5 us after CLK
    s += [(5, a, 0, 0), (25, a, 0, 1), (tr, a, 0, 0), (300, 1, 0, 0)] if hidden is None else [(hidden, a, 0, 0), (300, 1, 0, 0)]
    return wave_of(s)


@pytest.mark.parametrize("rule,args,want", [
    ("Ts", dict(ts=18), "VIOL"), ("Ts", dict(ts=22), "PASS"), ("Ts", dict(ts=20), "CANT"),
    ("Tlow", dict(tlow=13), "VIOL"), ("Tlow", dict(tlow=17), "PASS"), ("Tlow", dict(tlow=15), "CANT"),
    ("Tv", dict(tv=18), "VIOL"), ("Tv", dict(tv=22), "PASS"), ("Tv", dict(tv=20), "CANT"),
    ("Try", dict(eoi=(250, 80, 62)), "VIOL"), ("Try", dict(eoi=(250, 80, 58)), "PASS"), ("Try", dict(eoi=(250, 80, 60)), "CANT"),
    ("Tye", dict(eoi=(197, 80, 30)), "VIOL"), ("Tye", dict(eoi=(203, 80, 30)), "PASS"), ("Tye", dict(eoi=(200, 80, 30)), "CANT"),
    ("Tei", dict(eoi=(250, 58, 30)), "VIOL"), ("Tei", dict(eoi=(250, 62, 30)), "PASS"), ("Tei", dict(eoi=(250, 60, 30)), "CANT"),
    ("Tr", dict(tr=18), "VIOL"), ("Tr", dict(tr=22), "PASS"), ("Tr", dict(tr=20), "CANT"),
    ("Tr_clk", dict(hidden=18), "VIOL"), ("Tr_clk", dict(hidden=22), "PASS"), ("Tr_clk", dict(hidden=20), "CANT"),
])
def test_one_interval_near_each_limit(rule, args, want):
    base = both(*scene(**{k: v for k, v in args.items() if k == "eoi" and rule not in ("Try", "Tye", "Tei")}))
    got = both(*scene(**args))
    assert all(v["VIOL"] == 0 for v in base.values()), base
    assert got[rule][want] >= 1 and got[rule]["VIOL"] == (got[rule][want] if want == "VIOL" else 0), got[rule]
    assert all(v["VIOL"] == 0 for k, v in got.items() if k != rule and not (rule == "Ts" and k == "Tlow")), got


@pytest.mark.parametrize("equ,rule,listener", [({"TS": "12us", "TH": "2us"}, "Ts", "Ts below"), ({"TV": "15us"}, "Tv", "Tv below"),
                                               ({"TRY": "70us"}, "Try", "Try above"), ({"TR": "10us"}, "Tr", None)])
def test_a_wrong_constant_is_accused(equ, rule, listener):
    d = Drive()
    b, _ = talk(message(8, 2, b"\x05"), d, FAST | equ)
    assert table(b)[rule]["VIOL"] > 0
    assert listener is None or any(listener in m for m in d.errors)


def last_edge(wave, level, before):
    return max(k for k in range(1, before) if wave[k] == level != wave[k - 1])


@pytest.mark.parametrize("tf,tr,visible,clock", [(1, 8, None, "VIOL"), (4, 8, None, "VIOL"), (1, 30, None, "PASS"), (4, 30, None, "PASS"),
                                                 (20, 8, "VIOL", "PASS"), (20, 30, "PASS", "PASS")])
def test_a_handshake_without_an_edge_gets_no_verdict(tf, tr, visible, clock):
    """SECOND 0x62 ends in a zero, so the talker holds DATA low until 5 us after the last clock. A listener that answers
    within that time (the table has no minimum for Tf) makes no edge: DATA's last fall is bit 7's, 130 us ago, and Tr must
    not be answered from it. It once was: PASS, with the bus released 8 us after the handshake (Codex, C21-1). The oracle
    here is the last clock on the wires, not the contract."""
    d = Drive(tf=tf)
    b, out = talk([2, 0x28, 3, 0x62], d, {"TR": f"{tr}us"}, outs=[0, 0])  # (the real lengths of a bit, not FAST)
    atn, clk, data = (b.wave(n)[SETTLED:] for n in LINES)
    assert d.errors == [] and d.commands == [0x28, 0x62]
    up = last_edge(atn, 1, len(atn))
    clocked, fell = (up - last_edge(clk, 0, up)) / US, (up - last_edge(data, 0, up)) / US
    shown = fell < clocked  # DATA fell after the last clock: a handshake with an edge
    assert shown == (visible is not None) and (shown or fell > 100), (clocked, fell)
    t = both(atn, clk, data)
    assert {k: t["Tr"][k] for k in ("PASS", "VIOL", "CANT")} == {k: int(k == visible) for k in ("PASS", "VIOL", "CANT")}, t["Tr"]
    assert t["Tr_clk"][clock] == 1 and (clocked < 20) == (clock == "VIOL"), (t["Tr_clk"], clocked)
    # Tr_clk is necessary, not enough: at tf = 20, TR = 8 the clock is 28 us old, it passes, and Tr accuses
    assert all(v["VIOL"] == 0 for k, v in t.items() if k not in ("Tr", "Tr_clk")), t


@pytest.mark.parametrize("tei,general,external", [(59, False, False), (62, True, False), (70, True, False), (80, True, True)])
def test_the_eoi_answer_is_held_to_the_general_minimum(tei, general, external):
    """PROFILE. The table: Tei 60 us at least; its note 5: 80 us when the listener is an external device. The wires do not
    say which one listens, so the contract demands 60: 62 and 70 us PASS although a drive or printer must hold 80."""
    assert (tei >= 60, tei >= 80) == (general, external)
    got = both(*scene(eoi=(250, tei, 30)))["Tei"]
    assert got["PASS" if general else "VIOL"] == 1 and got["PASS"] + got["VIOL"] + got["CANT"] == 1, got


def test_bytes_too_close_together_are_the_drives_find():
    """Tbb: 60 us instead of 100 between a handshake and the next byte. One snapshot cannot tell that handshake from a
    zero bit, so the Referee passes it; the drive's own check does not."""
    d = Drive()
    b, _ = talk(message(8, 2, b"\x05\x06"), d, FAST | {"TBB": "60us"})
    assert any("Tbb" in m for m in d.errors) and all(v["VIOL"] == 0 for v in table(b).values())


@pytest.mark.parametrize("drive,rule", [(dict(tye=150), "Tye"), (dict(tei=40), "Tei")])
def test_a_drive_that_breaks_its_own_rules_is_accused(drive, rule):
    d = Drive(**drive)
    b, _ = talk(message(8, 2, b"\x05"), d, FAST)
    assert table(b)[rule]["VIOL"] == 1


def test_most_significant_first_is_the_decoders_find():
    """Planted: the bits go out in the wrong order. Every interval is right; only the content is wrong."""
    src = (Path(__file__).resolve().parents[2] / "firmware/protocols/cbm_iec.s").read_text()
    assert src.count("        sho  DATA\n") == 1
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".s") as f:
        # shifting left sends the flag in SRO's high byte (0x02 / 0x03 ...) and not the command
        f.write(src.replace("        sho  DATA\n", "        sho  DATA, msb\n"))
        f.flush()
        b = Bench()
        for n in LINES:
            b.net(n, pull=1)
        e = player(b, f.name, {"uio0": "atn", "uio1": "clk", "uio4": "data"}, {"uio0": "od", "uio1": "od", "uio4": "od"}, FAST)
        e.host_every = 1200
        d = b.add(Drive())
        b.run(SETTLED)
        e.send([2, 0x28])
        b.run_until(lambda: e.out(), 6000 * US)
        assert d.commands == [0x40]  # 0x02, reversed
        assert all(v["VIOL"] == 0 for v in table(b).values())


def test_a_drive_that_answers_atn_at_once_is_not_accused():
    """The bus freed 50 us ago, then ATN low, and a 1541's hardware pulls DATA low while CLK is still high. That is no
    answer to an EOI: with Tye judged under ATN this was a false VIOLATION."""
    got = both(*wave_of([(300, 0, 0, 0), (50, 1, 1, 1), (3, 0, 1, 1), (20, 0, 1, 0), (100, 0, 0, 0)]))
    assert all(v["VIOL"] == 0 for v in got.values()), got


@pytest.mark.parametrize("late", [5, 200, 990])
def test_a_late_answer_to_atn_is_not_the_talkers_set_up_time(late):
    """The table lets a device answer ATN after up to 1000 us, and names no pause between that answer and the talker's
    "ready to send". DATA's fall 5 us before CLK's rise is then the device's, not a late bit."""
    steps = [(400, 1, 1, 1), (late, 0, 0, 1), (5, 0, 0, 0), (100, 0, 1, 0)]
    got = both(*wave_of(steps))
    assert all(v["VIOL"] == 0 for v in got.values()), got


def test_either_engine_may_start_first():
    """Open-drain pins rest released: no edge before the host's first byte, whichever engine starts first."""
    b, e = bus()
    assert all(set(b.wave(n)) == {1} for n in LINES)
