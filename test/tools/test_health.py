# SPDX-License-Identifier: Apache-2.0
"""tools/health.py and the host tool's start order, reporting and recovery, against the reference model behind
the host port's packets: a chip with the `missed` flags ('Q' 0 3, post-tag diff 7) and one without."""

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import contract as C  # noqa: E402
import health  # noqa: E402
import referee_host as host  # noqa: E402
import refasm  # noqa: E402
from refmodel import Model  # noqa: E402

SPI = ROOT / "contracts" / "spi.yaml"
WORDS = refasm.program_words(0)


class Chip(host.Referee):
    """host.Referee with the reference model instead of a serial port (the packets a monitor uses)."""

    def __init__(self, register=True, refuse_run=False):
        self.m, self.register, self.refuse_run, self.sent, self.e = Model(), register, refuse_run, [], host.REFEREE
        self.line = {"CS": 1, "SCK": 0, "MOSI": 0}
        self.after_run = None
        self.bank = 0

    def step(self, n=1):
        ui = 0x80 | self.line["CS"] << 4 | self.line["SCK"] << 5 | self.line["MOSI"] << 6
        for _ in range(n):
            self.m.step(ui, 0)

    def level(self, n, **lines):
        self.line.update(lines)
        self.step(n)

    def transact(self, pkt, extra=0):
        self.sent.append(bytes(pkt))
        m, (cmd, a, b, c) = self.m, pkt
        self.step(40)  # (a packet takes time on the wire)
        ok, nak = lambda d=0, rest=b"": (True, d, rest), (False, cmd, b"")
        if cmd == 0x47:
            return ok(a) if m.write_global(a, b << 8 | c) else nak
        if cmd == 0x48:
            self.bank = c if b else self.bank
            return ok(self.bank)
        if cmd in (0x57, 0x77):
            m.write_engine(self.bank << 8 | a, b << 8 | c, int(cmd == 0x77))
            return ok(a)
        if cmd == 0x43:
            m.set_crc(a, b << 8 | c)
            return ok(a)
        if cmd == 0x52:
            if not b:
                m.halt(a)
                self.step()
                return ok()
            if self.refuse_run or not m.run(a):
                return nak
            self.step(WORDS + 60)
            if self.after_run:
                self.after_run()
            return ok(1) if m.eng[a].state == "running" else nak
        if cmd == 0x72:  # the selected bank matters even when halted
            addr = self.bank << 8 | b
            valid = addr < host.engine_words(a - 1) or addr == host.ENGINE_CRC
            return ok() if valid and m.eng[a - 1].state == "halted" else nak
        if cmd == 0x51:
            if b == 3:
                return ok(sum(f << i for i, f in enumerate(m.edge.missed))) if self.register else nak
            assert b == 0
            st = m.status(a) << 1 & 0xFF
            m.status_clear(a)
            return ok(st)
        if cmd == 0x53:
            m.stats_latch(b)
            return ok(b)
        if cmd == 0x73:
            w = m.stats_read(b)
            return ok(w >> 8 if c else w & 0xFF)
        if cmd == 0x5A:
            m.stats_clear(b)
            return ok(b)
        if cmd == 0x50:  # IN push: NAK when full
            return ok(b) if m.in_push(b, a) else nak
        if cmd == 0x70:  # OUT pop: NAK when empty
            byte = m.out_pop(a)
            return nak if byte is None else ok(byte)
        if cmd == 0x4C:  # LOST (b = 1: clear it)
            lost = m.ref.lost
            if b:
                m.lost_clear()
            return ok(lost)
        if cmd == 0x44:
            slots = [m.verdict_pop() for _ in range(min(8, len(m.ref.fifo_v)))]
            return ok(len(slots), b"".join(bytes([s >> 8, s & 0xFF]) for s in slots))
        raise AssertionError(f"unexpected packet {pkt.hex()}")

    # -- the bus -----------------------------------------------------------------------------
    def frame(self, high, clocks=40):
        self.level(60, CS=0)
        for _ in range(clocks):
            self.level(high, SCK=1)
            self.level(35, SCK=0)
        self.level(30)
        self.level(100, CS=1)

    def spike(self, name):
        rest = self.line[name]
        self.level(1, **{name: 1 - rest})
        self.level(60, **{name: rest})

    def state(self):
        """All that a read could change by mistake."""
        r = self.m.ref
        return ([list(s) for s in r.stats], dict(r.sticky), list(r.fifo_v), list(r.edge.missed), r.lost, r.state)


def monitor(register=True, report="none", **kw):
    chip = Chip(register, **kw)
    prog = C.Program(C.Contract(SPI.read_text()), words=WORDS, report=report)
    chip.bank = 0
    for p in host.load_packets(refasm.global_image(), prog.asmb.image(prog.words)):
        chip.must(p)
    chip.step(200)
    assert chip.transact(host.pkt_run(True))[0]
    return chip, health.Watched(SPI)


LEGAL, AT_LIMIT = 24, 15  # clock high, cycles: 400 ns, and exactly the 250 ns limit


@pytest.mark.parametrize("report", ["none", "all"])
def test_check_names_the_line_and_changes_nothing(report):
    chip, w = monitor(report=report)
    chip.frame(LEGAL)
    chip.m.eng[0].sticky["IN_UNDERRUN"] = 1
    before = chip.state()
    assert health.check(chip, w)["state"] == "OK"
    chip.spike("SCK")
    blind = health.check(chip, w)
    assert blind["state"] == "BLIND" and blind["lines"] == ["SCK"] and "not reliable" in blind["reason"]
    after = chip.state()
    assert after[3] == [0, 1, 0, 0] and after[:3] + after[4:] == before[:3] + before[4:]
    chip.spike("CS")
    assert health.check(chip, w)["lines"] == ["CS", "SCK"]


def test_traffic_at_the_limit_is_not_called_blind():
    """Nothing but CAN'T TELL, for ever, from a monitor that works: a count of CAN'T TELL must not decide."""
    for register, want in ((True, "OK"), (False, "UNKNOWN")):
        chip, w = monitor(register)
        for _ in range(3):
            chip.frame(AT_LIMIT)
        c = health.counters(chip, w)["tCH"]
        assert c["pass"] == c["viol"] == 0 and c["indet"] >= 100
        assert health.check(chip, w)["state"] == want
        r = health.probe(chip, w, sleep=lambda s: [chip.frame(AT_LIMIT) for _ in range(2)])
        assert r["state"] == want and not r["signs"], r
        assert [n.split(":")[0] for n in r["notes"]] == ["tSU"], "MOSI never moved: said, but no alarm"


def test_an_old_chip_is_unknown_never_ok():
    chip, w = monitor(register=False)
    chip.frame(LEGAL)
    r = health.check(chip, w)
    assert r["state"] == "UNKNOWN" and "cannot report" in r["reason"]
    chip.spike("SCK")
    assert health.check(chip, w)["state"] == "UNKNOWN"
    quiet = health.probe(chip, w, sleep=lambda s: None)
    assert quiet["state"] == "UNKNOWN" and "no new verdict" in quiet["reason"]


def test_health_after_an_interrupted_crc_read_preserves_bank_three():
    chip, w = monitor()
    chip.must(host.pkt_bank(0, 3))
    assert health.check(chip, w)["state"] == "OK"
    chip.must(host.pkt_run(False))
    assert not chip.transact(host.pkt_read(1, 0, 0))[0]  # 768 does not exist
    assert health.check(chip, w)["state"] == "STOPPED"
    assert chip.bank == 3 and chip.sent[-1] == host.pkt_read(1, 255, 0)


def test_inconclusive_bank_read_never_permits_a_destructive_probe_or_restart():
    chip, w = monitor()
    chip.must(host.pkt_bank(0, 2))
    chip.sent.clear()
    assert health.check(chip, w)["state"] == "UNKNOWN"
    assert health.probe(chip, w)["running"] is None
    with pytest.raises(host.HostError, match="cannot confirm"):
        health.recover(chip, w, health.Log(None))
    assert all(p in (host.pkt_bank(), host.pkt_read(1, 0, 0)) for p in chip.sent)
    assert chip.bank == 2


def test_blindness_during_probe_wins_even_on_a_quiet_bus():
    chip, w = monitor()
    result = health.probe(chip, w, sleep=lambda _: chip.spike("SCK"))
    assert result["state"] == "BLIND" and result["lines"] == ["SCK"]
    assert result["start"]["flags"] == 0 and result["end"]["flags"] == 2
    assert not result["signs"] and not result["incomplete"]


@pytest.mark.parametrize("report,blind", [("nonpass", True), ("all", False)])
def test_busy_fifo_cannot_starve_either_side_of_the_probe(report, blind):
    chip, w = monitor(report=report)
    if blind:
        chip.spike("SCK")
    original, sleeps, drains = chip.transact, [], []

    def busy(pkt, extra=0):
        if pkt[0] == 0x44:
            drains.append(pkt)
            assert len(drains) <= 2 * health.DRAIN_PACKETS
            chip.frame(LEGAL, clocks=14)
        return original(pkt, extra)

    chip.transact = busy
    result = health.probe(chip, w, seconds=0.2, sleep=sleeps.append)
    assert sleeps == [0.2] and len(drains) == 2 * health.DRAIN_PACKETS
    assert result["incomplete"] and result["state"] == ("BLIND" if blind else "UNKNOWN")
    assert sum("incomplete sampling" in note for note in result["notes"]) == 2


@pytest.mark.parametrize("report", ["none", "all"])
@pytest.mark.parametrize("before", [LEGAL, AT_LIMIT])
def test_the_probe_sees_a_blinded_clock_on_an_old_chip(before, report):
    """Also after traffic at the limit, where the counters, min and max of a blinded monitor and of a healthy
    one are the same until they are cleared, and old headers fill the FIFO."""
    chip, w = monitor(register=False, report=report)
    chip.frame(before)
    chip.spike("SCK")
    r = health.probe(chip, w, sleep=lambda s: [chip.frame(before) for _ in range(2)])
    assert r["state"] == "SUSPECTED" and "SCK" in r["lines"] and any(s.startswith("tCH") for s in r["signs"]), r
    assert r["before"]["tCH"]["pass" if before == LEGAL else "indet"] > 0, "what it cleared is in the answer"


def test_the_probe_sees_rules_that_went_silent():
    """CS blinded: the clock-high rule goes on with PASS, three other rules answer nothing at all."""
    chip, w = monitor(register=False)
    chip.frame(LEGAL)
    for _ in range(8):
        chip.frame(LEGAL, clocks=2)
    chip.spike("CS")
    r = health.probe(chip, w, sleep=lambda s: [chip.frame(LEGAL, clocks=8) for _ in range(2)])
    assert r["after"]["tCH"]["pass"] > 0 and r["after"]["tCL"]["pass"] == 0
    assert r["state"] == "SUSPECTED" and any("tCL: no verdict any more" in s for s in r["signs"]), r


def test_the_probe_finds_nothing_on_a_healthy_old_chip():
    chip, w = monitor(register=False, report="all")
    chip.frame(LEGAL)
    r = health.probe(chip, w, sleep=lambda s: [chip.frame(LEGAL) for _ in range(2)])
    assert r["state"] == "UNKNOWN" and not r["signs"] and "no sign" in r["reason"], r


def test_a_line_that_stands_still_is_not_an_alarm_but_a_blinded_one_beside_it_is():
    """MOSI has not moved since the RUN (constant data): every tSU verdict is invalid on a healthy chip. Only a
    note. A blinded SCK in the same traffic is a sign, by the rule on SCK alone. (Once MOSI has moved, a long
    rest is no problem: the chip knows its last edge is old, and tSU passes.)"""
    chip, w = monitor(register=False)
    chip.frame(LEGAL)
    r = health.probe(chip, w, sleep=lambda s: [chip.frame(LEGAL) for _ in range(2)])
    assert r["state"] == "UNKNOWN" and not r["signs"] and any(n.startswith("tSU") for n in r["notes"]), r
    chip.spike("SCK")
    r = health.probe(chip, w, sleep=lambda s: [chip.frame(LEGAL) for _ in range(2)])
    assert r["state"] == "SUSPECTED" and any(s.startswith("tCH") for s in r["signs"]), r
    chip, w = monitor(register=False)
    chip.level(20, MOSI=1)
    chip.step(17000)
    r = health.probe(chip, w, sleep=lambda s: [chip.frame(LEGAL) for _ in range(2)])
    assert not r["notes"] and r["after"]["tSU"]["pass"] == 80


def test_recover_keeps_the_counts_and_logs_the_gap(tmp_path):
    chip, w = monitor()
    chip.frame(LEGAL)
    chip.spike("SCK")
    chip.frame(LEGAL)
    old = health.counters(chip, w)["tCH"]
    log = health.Log(tmp_path / "log.jsonl")
    r = health.recover(chip, w, log)
    assert r["state"] == "OK" and r["not_monitored_s"] > 0
    assert health.counters(chip, w)["tCH"] == old, "a RUN does not clear the counters"
    chip.frame(LEGAL)
    assert health.counters(chip, w)["tCH"]["pass"] >= old["pass"] + 39, "and it judges again"
    start, end = [json.loads(x) for x in (tmp_path / "log.jsonl").read_text().splitlines()]
    assert (start["event"], end["event"]) == ("recover_start", "recovered")
    assert start["was"]["state"] == "BLIND" and start["was"]["lines"] == ["SCK"] and start["counters"]["tCH"] == old
    assert end["session"] == start["session"] + 1 and end["not_monitored_s"] > 0 and end["contract"] == w.name
    assert health.Log(tmp_path / "log.jsonl").session == end["session"], "the next command goes on counting"


def test_recover_says_when_it_cannot_help(tmp_path):
    chip, w = monitor()
    chip.spike("SCK")
    chip.after_run = lambda: chip.spike("SCK")
    r = health.recover(chip, w, health.Log(None))
    assert r["state"] == "BLIND" and "again at once" in r["reason"]
    chip.after_run, chip.refuse_run = None, True
    with pytest.raises(host.HostError, match="stopped"):
        health.recover(chip, w, health.Log(tmp_path / "x"))
    assert json.loads((tmp_path / "x").read_text().splitlines()[-1])["event"] == "recover_failed"
    assert health.check(chip, w)["state"] == "STOPPED"
    with pytest.raises(host.HostError, match="not running"):
        health.recover(chip, w, health.Log(None))


def test_a_blinded_channel_the_contract_does_not_use_is_no_alarm():
    chip, w = monitor()
    chip.m.edge.missed[3] = 1
    assert health.check(chip, w)["state"] == "OK"
    assert health.check(chip, health.Watched())["lines"] == ["channel 3"]


# ------------------------------------------------------------------------------ the command line

def cli(monkeypatch, chip, *args):
    monkeypatch.setattr(host, "Referee", lambda port, engine=0: chip)
    monkeypatch.setattr("time.sleep", lambda s: (chip.sent.append(s), chip.step(int(min(s, 0.01) * 60e6))))
    host.main(["--port", "x", *map(str, args)])


def runs(chip):
    """The RUN commands and the waits between them, in order."""
    return [("run", p[1]) if isinstance(p, bytes) else ("wait", p) for p in chip.sent
            if not isinstance(p, bytes) or (p[0] == 0x52 and p[2])]


WS = ("contracts/ws2812.yaml", "firmware/protocols/ws2812_tx.s", "--pin1", "0:pp", "--mux", "0:uio0")


def pair(name):
    return [ROOT / x if "/" in x else x for x in name]


def test_load2_starts_the_player_first_and_says_so(monkeypatch, capsys):
    chip = Chip()
    chip.bank = 0
    cli(monkeypatch, chip, "load2", *pair(WS), "--run")
    assert runs(chip) == [("run", 1), ("wait", host.SETTLE_S), ("run", 0)]
    out = capsys.readouterr().out
    assert "started player-first (protocols.yaml, ws2812:" in out and "streamed: nonpass" in out and "WARNING" not in out
    chip = Chip()
    chip.bank = 0
    cli(monkeypatch, chip, "load2", *pair(WS), "--run", "--start-order", "referee-first", "--settle-ms", "5", "--report", "all")
    assert runs(chip) == [("run", 0), ("wait", 0.005), ("run", 1)]
    assert "started referee-first (--start-order)" in capsys.readouterr().out



DSHOT = ("contracts/dshot.yaml", "firmware/protocols/dshot_tx.s", "--pin1", "0:pp", "--mux", "0:uio0")


def spi_then_dshot(monkeypatch, *args):
    """40 legal SPI clocks judged, then DShot loaded with load2 and no DShot traffic. -> (chip, DShot's rules' counts)"""
    chip, _ = monitor()
    chip.frame(LEGAL)
    assert any(any(host.read_stats(chip, k).values()) for k in range(refasm.BOUNDS))
    cli(monkeypatch, chip, "load2", *pair(DSHOT), "--run", *args)
    chip.step(20_000)
    prog = C.Program(C.Contract((ROOT / DSHOT[0]).read_text()), words=WORDS)
    return chip, {r.name: host.read_stats(chip, prog.idx[r.name]) for r in prog.rules}


def test_load2_keeps_the_counts_of_the_program_before_by_default(monkeypatch, capsys):
    """Today's default, kept: the counters outlive the load and the RUN, so DShot's first rules show SPI's PASSes
    (the host tool says so, and names what it loaded)."""
    chip, counts = spi_then_dshot(monkeypatch)
    assert any(c["pass"] for c in counts.values()), counts
    out = capsys.readouterr().out
    assert "the stats slots keep their counts and the IN / OUT FIFOs their queued bytes across this load" in out
    assert "loaded: Referee " in out and "dshot.yaml, Player " in out
    # board_run.py reads the Referee's image CRC from this line
    img0, _ = host.contract_image(str(ROOT / DSHOT[0]), report="nonpass")
    assert re.search(r"image crc16 referee ([0-9a-f]{4})", out).group(1) == f"{refasm.crc16(img0):04x}"


def test_load2_fresh_saves_the_old_counts_then_clears_them(monkeypatch, capsys, tmp_path):
    log = tmp_path / "session.jsonl"
    chip, counts = spi_then_dshot(monkeypatch, "--fresh", "--log", log)
    assert all(not any(c.values()) for c in counts.values()), counts
    assert all(not any(host.read_stats(chip, k).values()) for k in range(refasm.BOUNDS))
    out = capsys.readouterr().out
    assert "fresh session: the counts before: slot 0 {'pass': " in out and "; LOST 0; missed flags 0000" in out
    assert "fresh session: both engines parked, every stats slot and LOST cleared; 0 queued verdict slots drained" in out
    entries = [json.loads(x) for x in log.read_text().splitlines()]
    assert [e["event"] for e in entries] == ["previous_counts", "previous_out", "start"]
    assert entries[0]["slots"]["0"]["pass"] > 0 and entries[0]["lost"] == 0 and entries[0]["missed"] == 0
    assert entries[1]["out"] == {"0": [], "1": []} and entries[2]["session"] == entries[0]["session"] + 1


def test_load2_fresh_prints_the_old_counts_before_a_refused_run(monkeypatch, capsys):
    """Without --log, the counts before are printed before anything is cleared: a RUN refused afterwards (which
    stops load2 before its notes) cannot lose them."""
    chip, _ = monitor()
    chip.frame(LEGAL)
    transact, runs = chip.transact, []

    def refuse_after_parking(pkt, extra=0):  # the two parking RUNs pass; the pair's first RUN is refused
        if pkt[0] == 0x52 and pkt[2]:
            runs.append(pkt[1])
            chip.refuse_run = len(runs) > 2
        return transact(pkt, extra)

    chip.transact = refuse_after_parking
    with pytest.raises(SystemExit, match="RUN of engine 1 refused"):
        cli(monkeypatch, chip, "load2", *pair(DSHOT), "--run", "--fresh")
    assert runs == [1, 0, 1]
    out = capsys.readouterr().out
    assert "fresh session: the counts before: slot 0 {'pass': " in out


def test_load2_fresh_clears_lost_and_drains_the_old_verdicts(monkeypatch, capsys):
    """LOST and the verdicts the program before left queued belong to it too (O56 saw 8 verdicts and LOST 5 left)."""
    chip, _ = monitor(report="all")
    chip.frame(LEGAL)
    chip.m.ref.lost = 5
    queued = len(chip.m.ref.fifo_v)
    assert queued
    cli(monkeypatch, chip, "load2", *pair(DSHOT), "--fresh")
    assert chip.m.ref.lost == 0 and not chip.m.ref.fifo_v
    out = capsys.readouterr().out
    assert "; LOST 5" in out and f"LOST cleared; {queued} queued verdict slots drained" in out


def leftovers(chip, n_in, out=(0xA5,)):
    """n_in old command bytes queued in both engines' IN FIFOs and old reply bytes in their OUT FIFOs."""
    for e in (host.REFEREE, host.PLAYER):
        for k in range(n_in):
            assert chip.m.in_push(0x80 | k, e)
        chip.m.eng[e].fifo_out.extend(out)


@pytest.mark.parametrize("n_in", range(host.FIFO_BYTES + 1))
def test_load2_fresh_parks_both_engines(monkeypatch, capsys, n_in):
    """The IN / OUT FIFOs survive HALT, a load and RUN. --fresh discards the queued IN bytes (old commands the new
    program would take as its own) and pops the OUT bytes (an old reply would be its first), in both engines, with
    no pin assigned while parked, before the pair is loaded; the pair then starts normally."""
    chip, _ = monitor()
    leftovers(chip, n_in)
    cli(monkeypatch, chip, "load2", *pair(DSHOT), "--fresh", "--run")
    for e in (host.REFEREE, host.PLAYER):
        assert chip.m.eng[e].fifo_in == [] and chip.m.eng[e].fifo_out == [], e
    assert chip.m.eng[1].state == "running" and chip.m.eng[0].state == "running"
    out = capsys.readouterr().out
    assert "queued IN bytes discarded (pending commands); OUT bytes left by the program before: engine 0 a5; engine 1 a5" in out
    first_glob = [p for p in chip.sent if isinstance(p, bytes) and p[0] == 0x47][:host.GLOBAL_WORDS]
    assert [p[2] << 8 | p[3] for p in first_glob] == list(refasm.global_image()), "parked with no pin assigned"


def test_load2_without_fresh_keeps_the_queued_bytes_and_says_so(monkeypatch, capsys):
    chip, _ = monitor()
    leftovers(chip, 2)
    cli(monkeypatch, chip, "load2", *pair(DSHOT))
    assert chip.m.eng[1].fifo_in == [0x80, 0x81] and chip.m.eng[1].fifo_out == [0xA5]
    assert "the IN / OUT FIFOs their queued bytes across this load" in capsys.readouterr().out


def test_load2_fresh_that_cannot_park_loads_nothing(monkeypatch, capsys):
    """A failed step stops --fresh: both engines halted, the pins released, the new pair neither loaded nor started."""
    chip, _ = monitor()
    chip.frame(LEGAL)
    leftovers(chip, 2)
    chip.refuse_run = True
    with pytest.raises(SystemExit, match=r"fresh session failed \(park both engines\).*engine pins released.*not loaded"):
        cli(monkeypatch, chip, "load2", *pair(DSHOT), "--fresh", "--run")
    assert chip.m.eng[0].state == "halted" and chip.m.eng[1].state == "halted"
    dshot, _ = host.assemble((ROOT / DSHOT[1]).read_text(), engine=host.PLAYER)
    assert chip.m.eng[1].img[:len(dshot)] != list(dshot)
    assert "fresh session: the counts before: slot 0 {'pass': " in capsys.readouterr().out


@pytest.mark.parametrize("fail_at,out0,out1,shown", [
    (4, (0xA5, 0xA6, 0xA7), (0xB1,), "engine 0 a5 a6 a7; engine 1 not reached \\(still in the chip\\)"),  # engine 0's NAK pop
    (4, (0xA5, 0xA6), (0xB1,), "engine 0 a5 a6; engine 1 none"),  # engine 1's first pop
    (4, (0xA5,), (0xB1, 0xB2), "engine 0 a5; engine 1 b1"),  # partway through engine 1
])
def test_load2_fresh_keeps_the_replies_popped_before_a_link_failure(monkeypatch, capsys, tmp_path, fail_at, out0, out1, shown):
    """The OUT bytes popped before the link fails are no longer in the chip: the error and the log still have them."""
    chip, _ = monitor()
    chip.m.eng[0].fifo_out.extend(out0)
    chip.m.eng[1].fifo_out.extend(out1)
    original, pops = chip.transact, []

    def link_fails(pkt, extra=0):
        if pkt[0] == 0x70:
            pops.append(pkt)
            if len(pops) == fail_at:
                raise host.HostError(f"bad reply nothing to {bytes(pkt).hex()}")
        return original(pkt, extra)

    chip.transact = link_fails
    log = tmp_path / "log.jsonl"
    with pytest.raises(SystemExit, match=rf"fresh session failed \(park both engines\): bad reply nothing.*"
                                         rf"OUT bytes popped before the failure \(no longer in the chip\): {shown}\..*"
                                         r"engine pins released.*not loaded"):
        cli(monkeypatch, chip, "load2", *pair(DSHOT), "--fresh", "--run", "--log", log)
    rec = [json.loads(x) for x in log.read_text().splitlines()]
    partial = [r for r in rec if r["event"] == "previous_out"]
    assert len(partial) == 1 and partial[0]["partial"] is True
    popped0 = min(len(out0), fail_at - 1)
    popped1 = list(out1[:fail_at - 2 - popped0]) if fail_at - 1 > popped0 else None  # None: engine 1 not reached
    assert partial[0]["out"] == {"0": list(out0[:popped0]), "1": popped1}
    assert chip.m.eng[1].fifo_out == list(out1[len(popped1 or []):]), "engine 1's bytes not popped are still in the chip"
    assert chip.m.eng[0].state == "halted" and chip.m.eng[1].state == "halted"


def opened_never(monkeypatch):
    """host.Referee that fails the test if the port is opened: every argument must be checked before."""
    def refuse(port, engine=0):
        raise AssertionError("the port was opened before the arguments were checked")
    monkeypatch.setattr(host, "Referee", refuse)


@pytest.mark.parametrize("bad", [["--pin1", "2:xx"], ["--pin1", "16:od"], ["--pin0", "a:pp"], ["--mux", "7:uio1"],
                                 ["--mux", "0:uio9"], ["--mux", "0uio3"]])
def test_load2_bad_pin_or_mux_is_a_clean_error_before_the_port_is_opened(monkeypatch, bad):
    opened_never(monkeypatch)
    with pytest.raises(SystemExit, match=r"(pin|--mux) '.*': expected "):
        host.main(["--port", "x", "--fast", "load2", *map(str, pair(DSHOT)), *bad])


def test_load2_missing_file_is_a_clean_error_before_the_port_is_opened(monkeypatch, tmp_path):
    opened_never(monkeypatch)
    with pytest.raises(SystemExit, match=r"nope\.s: No such file"):
        host.main(["--port", "x", "load2", str(ROOT / DSHOT[0]), str(tmp_path / "nope.s")])


@pytest.mark.parametrize("settle", ["-1", "nan", "inf"])
def test_load2_bad_settle_ms_is_an_error_before_the_port_is_opened(monkeypatch, settle):
    """--settle-ms -1 once cleared the counts, parked the engines and loaded the pair before it was refused."""
    opened_never(monkeypatch)
    with pytest.raises(SystemExit, match=r"--settle-ms .*: must be finite and nonnegative"):
        host.main(["--port", "x", "--fast", "load2", *map(str, pair(DSHOT)), "--fresh", "--run", "--settle-ms", settle])


SMBUS = ("contracts/smbus.yaml", "firmware/engine/i2c_controller.s", "--pin1", "2:od,3:od", "--mux", "0:uio3,1:uio2")


def test_load2_assembles_a_listed_pair_with_its_catalog_timings(monkeypatch, capsys):
    """protocols.yaml gives SMBus TLOW, THIGH and TSU; the Player image load2 loads is the one its bench runs."""
    sys.path[:0] = [str(ROOT / "test" / "tools"), str(ROOT / "test")]
    import test_proto_smbus as smbus

    src = (ROOT / SMBUS[1]).read_text()
    bench, _ = host.assemble(src, equ=smbus.TIMING, engine=host.PLAYER)
    plain, _ = host.assemble(src, engine=host.PLAYER)
    assert sum(a != b for a, b in zip(bench, plain)) == 8  # what load2 loaded before
    chip = Chip()
    chip.bank = 0
    cli(monkeypatch, chip, "load2", *pair(SMBUS))
    assert chip.m.eng[1].img[:len(bench)] == list(bench)
    assert "Player .equ TLOW=5100ns, THIGH=4850ns, TSU=5100ns (protocols.yaml, smbus)" in capsys.readouterr().out
    chip = Chip()
    chip.bank = 0
    cli(monkeypatch, chip, "load2", *pair(SMBUS), "--equ", "TSU=6000ns")
    mine, _ = host.assemble(src, equ={**smbus.TIMING, "TSU": "6000ns"}, engine=host.PLAYER)
    assert chip.m.eng[1].img[:len(mine)] == list(mine) and mine != bench
    assert "TSU=6000ns (protocols.yaml, smbus and --equ)" in capsys.readouterr().out

I2C_PLAYER = ROOT / "firmware" / "engine" / "i2c_controller.s"


@pytest.mark.parametrize("referee", ["contracts/i2c_fast.yaml", "contracts/i2c_standard.yaml",
                                     "firmware/engine/i2c_setup_referee.s"])
def test_load2_lends_smbus_timings_to_no_other_i2c_pair(monkeypatch, capsys, referee):
    """SMBus is the only entry that speaks i2c_controller.s; its slow TLOW, THIGH and TSU are for its own contract.
    Any other Referee with this Player (the datasheet's example, the board demo) gets the source's 400 kHz values."""
    plain, _ = host.assemble(I2C_PLAYER.read_text(), engine=host.PLAYER)
    chip = Chip()
    chip.bank = 0
    cli(monkeypatch, chip, "load2", ROOT / referee, I2C_PLAYER, *SMBUS[2:])
    assert chip.m.eng[1].img[:len(plain)] == list(plain)
    out = capsys.readouterr().out
    assert "Player .equ" not in out and "not the repository's" not in out


def test_load2_keeps_a_copys_own_timings(monkeypatch, capsys, tmp_path):
    """Files named smbus.yaml and i2c_controller.s elsewhere are not the catalog's pair: the copy keeps its values."""
    contract, player = tmp_path / "smbus.yaml", tmp_path / "i2c_controller.s"
    contract.write_text((ROOT / SMBUS[0]).read_text())
    player.write_text(I2C_PLAYER.read_text().replace(".equ TSU 700ns", ".equ TSU 800ns"))
    mine, _ = host.assemble(player.read_text(), engine=host.PLAYER)
    chip = Chip()
    chip.bank = 0
    cli(monkeypatch, chip, "load2", contract, player, *SMBUS[2:])
    assert chip.m.eng[1].img[:len(mine)] == list(mine)
    out = capsys.readouterr().out
    assert "Player .equ" not in out
    assert "not the repository's smbus files: its catalog timings were not applied" in out


@pytest.mark.parametrize("cmd", [["load2", SPI, I2C_PLAYER, "--pin1", "2:od,3:od"], ["--engine", "1", "load", I2C_PLAYER]])
@pytest.mark.parametrize("bad", ["TLOW", "TLOW=", "TLOW=5 us", "=5us", "TL OW=5us"])
def test_a_malformed_equ_is_a_clean_error_before_the_port_is_opened(monkeypatch, cmd, bad):
    """Even with --fast (a packet sent first, before): nothing is sent, the port is not even opened."""
    opened_never(monkeypatch)
    with pytest.raises(SystemExit, match=r"--equ .*: expected NAME=value \(one word, no spaces\)"):
        host.main(["--port", "x", "--fast", *map(str, cmd), "--equ", bad])


def test_load2_equ_on_a_pair_not_in_the_catalog(monkeypatch, capsys):
    src = ROOT / "firmware" / "engine" / "uart_tx.s"
    chip = Chip()
    chip.bank = 0
    cli(monkeypatch, chip, "load2", SPI, src, "--pin1", "0:pp", "--equ", "BIT=1s/9600")
    mine, _ = host.assemble(src.read_text(), equ={"BIT": "1s/9600"}, engine=host.PLAYER)
    assert chip.m.eng[1].img[:len(mine)] == list(mine)
    assert "Player .equ BIT=1s/9600 (--equ)" in capsys.readouterr().out


def test_an_unlisted_pair_starts_the_player_first_with_a_warning():
    order, why = host.start_order("contracts/spi.yaml", "mine.s")
    assert order == "player-first" and "first edges are not judged" in why
    assert host.start_order("contracts/usb_ls_eop.yaml", "firmware/protocols/usb_ls_tx.s")[1].startswith("protocols.yaml, usb_ls")


@pytest.mark.parametrize("order,second", [("player-first", 0), ("referee-first", 1)])
def test_load2_bad_second_crc_halts_both_and_releases_push_pull(monkeypatch, order, second):
    chip = Chip()
    original, seen = chip.transact, []

    def corrupt(pkt, extra=0):
        if pkt[0] == 0x43 and pkt[1] == 1 + second:
            pkt = bytes([*pkt[:3], pkt[3] ^ 1])
        if pkt == host.pkt_run(True, second):
            seen.append(chip.m.eng[1 - second].state)
            if second == 0:
                assert chip.m.pins()[1] & 1  # Player really was driving
        return original(pkt, extra)

    chip.transact = corrupt
    args = [] if order == "player-first" else ["--start-order", order]
    with pytest.raises(SystemExit, match="crc_fail.*Player halted, Referee halted, engine pins released.*HALT"):
        cli(monkeypatch, chip, "load2", *pair(WS), "--run", *args)
    assert seen == ["running"]
    assert all(e.state == "halted" and not e.ran for e in chip.m.eng)
    assert chip.m.pins()[1] == 0
    assert chip.m.glob == refasm.global_image(host.pin_config("0:pp", 1), host.mux_config("0:uio0"))


def test_load2_reports_unconfirmed_release_when_the_link_is_lost():
    chip = Chip()

    def disconnected(pkt, extra=0):
        raise OSError("link lost")

    chip.transact = disconnected
    with pytest.raises(host.HostError, match="Player state unknown.*Referee state unknown.*release unconfirmed"):
        host.start_both(chip, "player-first", glob=refasm.global_image())


def test_report_is_for_contracts(monkeypatch):
    with pytest.raises(SystemExit, match="--report"):
        cli(monkeypatch, Chip(), "load", ROOT / "firmware/engine/i2c_setup_referee.s", "--report", "none")


def test_health_and_recover_from_the_command_line(monkeypatch, capsys, tmp_path):
    chip, _ = monitor()
    chip.frame(LEGAL)
    chip.spike("SCK")
    log = tmp_path / "l.jsonl"
    cli(monkeypatch, chip, "health", SPI, "--log", log)
    assert "BLIND: SCK" in capsys.readouterr().out
    cleared = [p for p in chip.sent if isinstance(p, bytes) and p[0] in (0x5A, 0x44) or p[:3] == b"\x51\x00\x00"]
    assert not cleared, "plain `health` clears nothing"
    cli(monkeypatch, chip, "recover", SPI, "--log", log)
    out = capsys.readouterr().out
    assert "nothing was judged for" in out and "session 1" in out and "\nOK" in out
    cli(monkeypatch, chip, "health", SPI, "--probe", "--log", log)
    assert "cleared by the probe" in capsys.readouterr().out
    records = [json.loads(x) for x in log.read_text().splitlines()]
    assert [x["event"] for x in records] == ["health", "recover_start", "recovered", "probe_start", "probe"]
    assert records[-1]["start"] == records[-2]["start"]
    assert records[-1]["start"]["flags"] == records[-1]["end"]["flags"] == 0


def test_probe_saves_counts_before_first_clear_even_if_the_link_fails(monkeypatch, capsys, tmp_path):
    chip, w = monitor()
    chip.frame(LEGAL)
    counts = health.counters(chip, w)
    log = tmp_path / "probe.jsonl"
    original = chip.transact

    def interrupt(pkt, extra=0):
        if pkt[0] == 0x5A:
            assert json.loads(log.read_text())["before"] == counts
            assert "counters to be cleared" in capsys.readouterr().out
            raise host.HostError("link lost")
        return original(pkt, extra)

    chip.transact = interrupt
    with pytest.raises(SystemExit, match="link lost"):
        cli(monkeypatch, chip, "health", SPI, "--probe", "--log", log)
    assert health.counters(chip, w) == counts


# ------------------------------------------------------------------------------ every shipped pair's start

def test_the_start_orders_in_the_index_blind_no_line():
    """Every pair of protocols.yaml on the model, started both ways, lines at rest as their pulls hold them: the
    order in the index leaves every judged line usable. The other order blinds exactly the pairs whose
    push-pull pin rests low."""
    import yaml
    hurt = set()
    for p in yaml.safe_load((ROOT / "protocols.yaml").read_text())["protocols"]:
        assert p["start"]["order"] in host.START_ORDERS and p["start"]["why"], p["id"]
        pins, mux = host.pin_config(p["pins"], host.PLAYER), host.mux_config(p["mux"])
        prog = C.Program(C.Contract((ROOT / p["contract"]).read_text()), words=WORDS)
        try:
            player = host.assemble((ROOT / p["speaks"]).read_text(), equ=p.get("equ"), engine=1)[0]
        except refasm.AsmError as e:  # (a small variant's Player: CAN needs 225 words)
            assert "holds" in str(e) and refasm.program_words(1) < 512, e
            continue
        img = {0: prog.asmb.image(prog.words), 1: player}
        pull = sum(1 << q for q, (_, mode) in pins.items() if mode == 2)  # open drain: pulled up; push-pull: low until driven
        if p["id"] in ("sent", "can"):
            pull |= 1  # (their line rests high)
        if p["id"] == "usb_ls":
            pull |= 2  # (idle J: D- high)
        if p["id"] in ("dynamixel", "io_link"):
            pull |= 16  # (the bus on uio4 rests high: its pull-up; IO-Link: C/Q at its idle level)
        for order in host.START_ORDERS:
            m = Model()
            glob = refasm.global_image(pins, mux)
            for i, w in enumerate(glob):
                m.write_global(i, w)
            m.set_crc(0, refasm.crc16(glob))
            for e in (0, 1):
                for i, w in enumerate(img[e]):
                    m.write_engine(i, w, e)
                m.set_crc(1 + e, refasm.crc16(img[e]))

            def step(n):
                for _ in range(n):
                    out, oe, _ = m.pins()
                    m.step(0xF0, out & oe | pull & ~oe)
            step(20)
            for e in ((1, 0) if order == "player-first" else (0, 1)):
                assert m.run(e)
                step(6000)
                assert m.eng[e].state == "running", (p["id"], e)
            used = m.edge.missed[:len(prog.c.lines)]
            if order == p["start"]["order"]:
                assert not any(used), (p["id"], used)
            elif any(used):
                hurt.add(p["id"])
    assert hurt == {"ws2812", "usb_ls", "dshot", "arinc429", "j1850vpw", "irda_sir", "hdlc", "vga_sync", "irig_g"}
