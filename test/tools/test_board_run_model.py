# SPDX-License-Identifier: Apache-2.0
"""fpga/polarfire/board_run.py with the real host tool against the reference model of the chip on an I2C bus,
and the real capture converter and checker on what the bus did.

test_board_run.py uses canned replies, so it cannot notice when the host tool's output changes. Here every
`referee_host.py` command the script gives runs for real (host.main, in this process); behind the port are the
reference model with both engines, wired as pf_top.v wires it (the judge inputs are the pads registered once in
clk60), the bus's pull-ups and, for the EEPROM run, a target that ACKs only its own address. The capture is a
stand-in for cap_core.v: it records the pads and the chip's registered copies at 240 MHz from the first SCL fall
after `arm --on-scl-fall`, and its dump goes through cap_dump.py's converter and `tools/ila_check.py --strict`,
which decodes the whole I2C write from the pads and checks every verdict against them."""

import contextlib
import hashlib
import importlib.util
import io
import json
import re
import subprocess
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_health import ROOT, Chip, host, refasm  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


br = _load("board_run_model", ROOT / "fpga" / "polarfire" / "board_run.py")
cap_dump = _load("cap_dump_model", ROOT / "fpga" / "polarfire" / "cap_dump.py")

RATIO = 4  # capture samples per chip cycle: 240 MHz / 60 MHz, one PLL
EEPROM = 0x50
# build.tcl's ila_info.txt
ILA_INFO = "ila_clock_hz 240000000\nchip_clock_hz 60000000\nskew_ns 3.0\nbuild_args polarfire-discovery\n"


class BusChip(Chip):
    """The model wired as pf_top.v: SCL = uio[2] (the pad) and ui[5] (the pad registered once in clk60), SDA =
    uio[3] and ui[4] the same way, both with pull-ups. target: the 7-bit address of an I2C device that ACKs it
    (write) and then every byte (it pulls SDA low from the 8th to the 9th SCL fall of each frame); None: nothing
    answers. The capture: arm() -> records from the first SCL fall, rec = [(sample, probes)] on every change."""

    def __init__(self, register=True, target=None):
        super().__init__(register)
        self.target, self.pull, self.count, self.busy = target, False, 0, False
        self.frame, self.shift, self.addressed = 0, 0, False
        self.scl = self.sda = 1
        self.q = (1, 1)  # pf_top.v scl_q, sda_q
        self.starts, self.rises = 0, 0  # seen on the bus
        self.cycle, self.armed, self.recording, self.rec = 0, False, False, []

    def arm(self):
        self.armed, self.recording, self.rec = True, False, []

    def step(self, n=1):
        for _ in range(n):
            _, oe, _ = self.m.pins()
            scl, sda = int(not oe >> 2 & 1), int(not (oe >> 3 & 1 or self.pull))
            if self.scl and scl and self.sda and not sda:  # START
                self.busy, self.count, self.frame, self.shift = True, 0, 0, 0
                self.addressed, self.starts = False, self.starts + 1
            elif self.scl and scl and not self.sda and sda:  # STOP
                self.busy = False
            elif scl and not self.scl:
                self.rises += 1
                self.count += 1
                if self.busy and self.frame == 0 and self.count <= 8:
                    self.shift = self.shift << 1 | sda
                    if self.count == 8:  # the address byte, write
                        self.addressed = self.target is not None and self.shift == self.target << 1
            elif self.scl and not scl and self.busy:
                self.pull = self.addressed and self.count == 8
                if self.count == 9:
                    self.count, self.frame = 0, self.frame + 1
            if self.armed and not self.recording and self.scl and not scl:
                self.recording = True
            if self.recording:
                probes = scl | sda << 1 | self.q[0] << 2 | self.q[1] << 3 | 1 << 4 | scl << 15 | sda << 16 | 1 << 29
                if not self.rec or self.rec[-1][1] != probes:
                    self.rec.append((RATIO * self.cycle, probes))
            self.scl, self.sda = scl, sda
            qscl, qsda = self.q
            self.m.step(1 << 7 | 1 << 6 | qscl << 5 | qsda << 4, 0xF3 | scl << 2 | sda << 3)
            self.q = (scl, sda)
            self.cycle += 1

    def transact(self, pkt, extra=0):
        if pkt[0] == 0x49:
            return True, host.ID, b""
        return super().transact(pkt, extra)


@pytest.fixture
def board(monkeypatch, tmp_path):
    """-> run(chip, folder, experiment, load2=None, write=None): (exit code, session.txt, run.json). load2 / write:
    functions that change what load2 printed / the i2c-write arguments (planted faults)."""
    state = {}

    def call(self, script, *args):
        self.note("$ " + " ".join([Path(script).name, *args]))
        chip = state["chip"]
        if Path(script).name == "cap_dump.py":
            cmd = [x for x in args if x not in ("--port", "x")][0]
            if cmd == "arm":
                chip.arm()
            elif cmd == "stop":
                chip.armed = chip.recording = False
            elif cmd == "dump":
                lines = [f"CAP 0e4e1c00 1f 28 {len(chip.rec):04x} 0"]
                lines += [f"{t:010x} {p:08x}" for t, p in chip.rec] + ["END"]
                Path(args[-1], "cap.txt").write_text("\n".join(lines) + "\n")
                cap_dump.convert(Path(args[-1], "cap.txt"), Path(args[-1], "ila.csv"))
            return (f"recording, {len(chip.rec)} samples stored\n" if chip.recording else
                    "waiting for SCL to fall, 0 samples stored\n" if chip.armed else "stopped\n")
        args = list(args)
        if "i2c-write" in args and state.get("write"):
            args = state["write"](args)
        printed = io.StringIO()
        try:
            with contextlib.redirect_stdout(printed):
                host.main(args)
        except SystemExit as exc:
            raise br.RunError(f"{Path(script).name} failed: {exc}") from exc
        finally:
            self.note(printed.getvalue())
        out = printed.getvalue()
        return state["load2"](out) if "load2" in args and state.get("load2") else out

    real_run = subprocess.run

    def run(cmd, *k, **kw):  # git: a stand-in; ila_check.py: the real one
        if Path(cmd[1]).name == "ila_check.py":
            return real_run(cmd, *k, **kw)
        return types.SimpleNamespace(stdout="", stderr="", returncode=0)

    info, job = tmp_path / "ila_info.txt", tmp_path / "referee_pf.job"
    info.write_text(ILA_INFO)
    job.write_bytes(b"a FlashPro Express job\n")

    def go(chip, folder, experiment, load2=None, write=None):
        state.update(chip=chip, load2=load2, write=write)

        def port(_port, engine=0):
            chip.e = engine
            return chip
        monkeypatch.setattr(host, "Referee", port)
        code = br.main([str(folder), "--port", "x", "--pullups", "model", "--experiment", experiment])
        return code, (folder / "session.txt").read_text(), json.loads((folder / "run.json").read_text())

    monkeypatch.chdir(ROOT)
    monkeypatch.setattr(br.Session, "call", call)
    monkeypatch.setattr(br, "subprocess", types.SimpleNamespace(run=run))
    monkeypatch.setattr(br, "INFO", info)
    monkeypatch.setattr(br, "JOB", job)
    monkeypatch.setattr("builtins.input", lambda *a: "")
    go.job_sha256 = hashlib.sha256(job.read_bytes()).hexdigest()
    return go


def counts(folder):
    stats = re.search(r"'pass': (\d+), 'viol': (\d+), 'indet': (\d+)", (folder / "verdicts.txt").read_text())
    return tuple(map(int, stats.groups()))


@pytest.mark.parametrize("experiment", sorted(br.EXPERIMENTS))
def test_each_experiment_runs_and_the_strict_check_passes_on_the_pads(board, tmp_path, experiment):
    x = br.EXPERIMENTS[experiment]
    chip = BusChip(target=EEPROM if x["ack"] else None)
    code, session, cfg = board(chip, tmp_path / "run", experiment)
    assert code == 0, session
    assert "RESULT: ila_check PASSED; expected outcome " + x["expect"] + " seen" in session
    check = (tmp_path / "run" / "ila_check.txt").read_text()
    assert "the whole transaction run.json's i2c expects" in check, check
    # the image CRC is read from what load2 really prints
    img, _ = host.assemble((ROOT / x["referee"]).read_text(), engine=host.REFEREE)
    assert cfg["image_crc16"] == f"{refasm.crc16(img):04x}"
    assert cfg["i2c"]["host_saw"] == ("ACK" if x["ack"] else "NACK after 0 bytes")
    assert cfg["i2c"]["data"] == x["write"][1:]
    assert cfg["bitstream_sha256"] == board.job_sha256
    # one verdict per SCL rise of this run's one transaction, nothing else counted: address + data frames and
    # the STOP's rise (37 for the EEPROM write, 10 for an address nothing answers)
    assert chip.starts == 1 and sum(counts(tmp_path / "run")) == chip.rises == (37 if x["ack"] else 10)
    # the raw non-PASS records fill the verdict queue exactly (2 slots each, 8 slots): none to spare on the board
    assert sum(counts(tmp_path / "run")[1:]) == (0 if x["expect"] == "pass" else 4)


def test_the_judge_inputs_are_the_pads_one_chip_cycle_late(board, tmp_path):
    """pf_top.v registers SCL and SDA once in clk60 before the chip's judge inputs (scl_q, sda_q): the model's ui[5:4]
    are the pads of the cycle before, and the capture sees that copy 4 samples after the pad. (The verdicts cannot
    show it: the register delays both lines alike.)"""
    chip = BusChip()
    pads, judge, step = [], [], chip.m.step

    def watched(ui, uio):
        pads.append((uio >> 2 & 1, uio >> 3 & 1))
        judge.append((ui >> 5 & 1, ui >> 4 & 1))
        return step(ui, uio)
    chip.m.step = watched
    assert board(chip, tmp_path / "run", "limit100")[0] == 0
    assert judge[1:] == pads[:-1] and len(set(pads)) == 4
    # the capture starts on an SCL fall: its first row is a pad edge
    pad = [chip.rec[0][0]] + [t for (t, p), (_, q) in zip(chip.rec[1:], chip.rec) if (p ^ q) & 1]
    reg = [t for (t, p), (_, q) in zip(chip.rec[1:], chip.rec) if (p ^ q) & 4]
    assert len(pad) == 20 and [t + RATIO for t in pad] == reg  # the first fall, then 10 rises and 9 falls


def test_what_a_stopped_run_left_in_the_chip_does_not_reach_the_next_one(board, tmp_path):
    """Commands still queued for the Player, an unread reply and old counts, without a reset in between."""
    chip = BusChip()
    assert board(chip, tmp_path / "first", "limit100")[0] == 0
    old = chip.starts
    chip.m.halt(1)
    chip.step()
    for b in (host.I2C_START, 0xA5):
        assert chip.m.in_push(b, 1)
    chip.m.eng[1].fifo_out.append(0x5A)
    chip.rises = 0
    code, session, cfg = board(chip, tmp_path / "second", "limit100")
    assert code == 0, session
    assert chip.starts == old + 1, "only the new run's own START went out"
    assert "engine 1 5a" in session and "fresh session: the counts before: slot 0 {'pass': " in session
    assert cfg["i2c"]["host_saw"] == "NACK after 0 bytes"
    assert sum(counts(tmp_path / "second")) == chip.rises


@pytest.mark.parametrize("load2", [
    None,                                                          # the host's own words: "missed flags unknown ..."
    lambda o: o.replace("missed flags unknown", "missed flags unavailable"),  # other words for the same thing
    lambda o: re.sub(r"; missed flags[^\n]*", "", o),             # no missed-flags reply at all
    lambda o: o.replace("missed flags unknown", "missed flags 00"),  # not four flags
], ids=["unknown", "unavailable", "absent", "malformed"])
def test_a_bitstream_older_than_the_freeze_is_refused_before_any_traffic(board, tmp_path, load2):
    chip = BusChip(register=False)
    code, session, cfg = board(chip, tmp_path / "run", "limit100", load2=load2)
    assert code == 2 and "older than the freeze RTL" in session and chip.starts == 0
    assert cfg["attempt"].startswith("failed: load2 did not read the four missed-edge flags")
    assert [e.state for e in chip.m.eng] == ["halted", "halted"], "both engines are stopped again"


def test_a_target_at_another_address_does_not_ack_and_the_run_is_refused(board, tmp_path):
    chip = BusChip(target=0x51)
    code, session, _ = board(chip, tmp_path / "run", "eeprom")
    assert code == 2 and "the EEPROM did not ACK" in session and "NACK after 0 bytes" in session


@pytest.mark.parametrize("write, target, why", [
    (lambda a: a[:-1] + ["55"], EEPROM, "the pads show the I2C frames a0 A 10 A a5 A 55 A; run.json's i2c expects "
                                        "a0 A 10 A a5 A 3c A"),
    (lambda a: [x if x != "50" else "51" for x in a], 0x51, "the pads show the I2C frames a2 A"),
    (lambda a: a[:-1], EEPROM, "the pads show the I2C frames a0 A 10 A a5 A; run.json's i2c expects"),
], ids=["payload", "address", "short"])
def test_traffic_other_than_the_recorded_write_fails_the_strict_check(board, tmp_path, write, target, why):
    """The host and the EEPROM both say ACK, every verdict is right, but the bus carried another write than
    run.json records: the strict check reads the whole write from the pads and fails."""
    chip = BusChip(target=target)
    code, session, _ = board(chip, tmp_path / "run", "eeprom", write=write)
    assert code != 0 and "RESULT: ila_check FAILED" in session
    assert why in (tmp_path / "run" / "ila_check.txt").read_text()
