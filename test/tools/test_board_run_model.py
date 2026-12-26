# SPDX-License-Identifier: Apache-2.0
"""fpga/polarfire/board_run.py with the real host tool against the reference model of the chip on an I2C bus.

test_board_run.py uses canned replies, so it cannot notice when the host tool's output changes. Here every
`referee_host.py` command the script gives runs for real (host.main, in this process); behind the port are the
reference model with both engines, the bus's pull-ups and, for the EEPROM run, a target that ACKs. Only the capture
(cap_dump.py) and ila_check.py are stand-ins: they need the board's 240 MHz record."""

import contextlib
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

spec = importlib.util.spec_from_file_location("board_run_model", ROOT / "fpga" / "polarfire" / "board_run.py")
br = importlib.util.module_from_spec(spec)
spec.loader.exec_module(br)


class BusChip(Chip):
    """The model wired as pf_top.v: SCL = uio[2] and ui[5], SDA = uio[3] and ui[4], both with pull-ups. target: an
    I2C device that ACKs every byte (it pulls SDA low from the 8th to the 9th SCL fall after START)."""

    def __init__(self, register=True, target=False):
        super().__init__(register)
        self.target, self.pull, self.count, self.busy = target, False, 0, False
        self.scl = self.sda = 1
        self.starts, self.rises = 0, 0  # seen on the bus

    def step(self, n=1):
        for _ in range(n):
            _, oe, _ = self.m.pins()
            scl, sda = int(not oe >> 2 & 1), int(not (oe >> 3 & 1 or self.pull))
            if self.scl and scl and self.sda and not sda:  # START
                self.busy, self.count, self.starts = True, 0, self.starts + 1
            elif self.scl and scl and not self.sda and sda:  # STOP
                self.busy = False
            elif scl and not self.scl:
                self.rises += 1
                self.count += 1
            elif self.scl and not scl and self.busy:
                self.pull = self.target and self.count == 8
                self.count %= 9
            self.scl, self.sda = scl, sda
            self.m.step(1 << 7 | 1 << 6 | scl << 5 | sda << 4, 0xF3 | scl << 2 | sda << 3)

    def transact(self, pkt, extra=0):
        if pkt[0] == 0x49:
            return True, host.ID, b""
        return super().transact(pkt, extra)


@pytest.fixture
def board(monkeypatch):
    """-> run(chip, folder, experiment): (exit code, session.txt, run.json)."""
    def call(self, script, *args):
        self.note("$ " + " ".join([Path(script).name, *args]))
        if Path(script).name == "cap_dump.py":
            if "dump" in args:
                Path(args[-1], "cap.txt").write_text("CAP 0e4e1c00 1f 28 0384 0\nEND\n")
            return "waiting for SCL to fall, 0 samples stored\n"
        printed = io.StringIO()
        try:
            with contextlib.redirect_stdout(printed):
                host.main(list(args))
        except SystemExit as exc:
            raise br.RunError(f"{Path(script).name} failed: {exc}") from exc
        finally:
            self.note(printed.getvalue())
        return printed.getvalue()

    def run(cmd, *k, **kw):  # git and ila_check.py
        return types.SimpleNamespace(stdout="PASSED\n" if "--strict" in cmd else "", stderr="", returncode=0)

    def go(chip, folder, experiment):
        def port(_port, engine=0):
            chip.e = engine
            return chip
        monkeypatch.setattr(host, "Referee", port)
        code = br.main([str(folder), "--port", "x", "--pullups", "model", "--experiment", experiment])
        return code, (folder / "session.txt").read_text(), json.loads((folder / "run.json").read_text())

    monkeypatch.chdir(ROOT)
    monkeypatch.setattr(br.Session, "call", call)
    monkeypatch.setattr(br, "subprocess", types.SimpleNamespace(run=run))
    monkeypatch.setattr("builtins.input", lambda *a: "")
    return go


@pytest.mark.parametrize("experiment", sorted(br.EXPERIMENTS))
def test_each_experiment_runs_and_gives_its_expected_answer(board, tmp_path, experiment):
    x = br.EXPERIMENTS[experiment]
    chip = BusChip(target=x["ack"])
    code, session, cfg = board(chip, tmp_path / "run", experiment)
    assert code == 0, session
    assert "expected outcome " + x["expect"] + " seen" in session
    # the image CRC is read from what load2 really prints
    img, _ = host.assemble((ROOT / x["referee"]).read_text(), engine=host.REFEREE)
    assert cfg["image_crc16"] == f"{refasm.crc16(img):04x}"
    assert cfg["i2c"]["host_saw"] == ("ACK" if x["ack"] else "NACK after 0 bytes")
    # one verdict per SCL rise of this run's one transaction, nothing else counted
    stats = re.search(r"'pass': (\d+), 'viol': (\d+), 'indet': (\d+)", (tmp_path / "run" / "verdicts.txt").read_text())
    assert chip.starts == 1 and sum(map(int, stats.groups())) == chip.rises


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
    stats = re.search(r"'pass': (\d+), 'viol': (\d+), 'indet': (\d+)", (tmp_path / "second" / "verdicts.txt").read_text())
    assert sum(map(int, stats.groups())) == chip.rises


def test_a_bitstream_older_than_the_freeze_is_refused_before_any_traffic(board, tmp_path):
    chip = BusChip(register=False)
    code, session, cfg = board(chip, tmp_path / "run", "limit100")
    assert code == 2 and "older than the freeze RTL" in session and chip.starts == 0
    assert cfg["attempt"].startswith("failed: this bitstream")
