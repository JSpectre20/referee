# SPDX-License-Identifier: Apache-2.0
"""fpga/polarfire/board_run.py without a board: the order of its steps, the image identity it
records, and the runs it refuses (the board answers are canned; test_board_run_model.py runs the real host tool)."""

import importlib.util
import json
import subprocess
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("board_run", ROOT / "fpga" / "polarfire" / "board_run.py")
br = importlib.util.module_from_spec(spec)
spec.loader.exec_module(br)

FRESH = "fresh session: the counts before: all 0; LOST 0; missed flags 0000\n"
STATUS = "{'running': True, 'S': False, 'crc_fail': False, 'pin_fault': False, 'in_underrun': False, " \
         "'verdict_ovf': %s, 'out_ovf': False, 'ni': True}\n"


def fake_board(monkeypatch, tmp_path, load2_out=None, ovf=False, bus=None, viol=0, indet=0):
    calls, checks = [], []

    def call(self, script, *args):
        name = Path(script).name
        calls.append((name, args))
        a = [x for x in args if x not in ("--port", "COM13")]
        if name == "cap_dump.py":
            if a[0] == "status":
                return "waiting for SCL to fall, 0 samples stored\n" if len(calls) < 12 else "recording, 900 samples stored\n"
            if a[0] == "dump":
                Path(a[1], "cap.txt").write_text("CAP 0e4e1c00 1f 28 0384 0\nEND\n")
            return "ok\n"
        if a[0] == "id":
            return "Referee\n"
        if a[0] == "load2":
            return load2_out if load2_out is not None else \
                FRESH + "loaded: Referee r.s, Player p.s; image crc16 referee b082 player 7ccc\nloaded, running\n"
        if a[0] == "status" or a[-1] == "status":
            return STATUS % ovf
        if a[0] == "stats":
            return "{'slot': 0, 'pass': 28, 'viol': %d, 'indet': %d, 'min': 79, 'max': 706, 'poisoned': 0}\n" % (viol, indet)
        if "i2c-write" in a:
            if bus is not None:
                return bus
            return "ACK\n" if a[a.index("i2c-write") + 1] == "50" else "NACK after 0 bytes\n"
        return "\n"

    real_run = subprocess.run

    def run(cmd, *k, **kw):
        if cmd[0] == "git":
            return types.SimpleNamespace(stdout="776aac8\n" if "rev-parse" in cmd else "", returncode=0)
        if Path(cmd[1]).name == "ila_check.py":
            checks.append(cmd)
            return types.SimpleNamespace(stdout="PASSED\n", stderr="", returncode=0)
        return real_run(cmd, *k, **kw)

    monkeypatch.setattr(br.Session, "call", call)
    monkeypatch.setattr(br.subprocess, "run", run)
    monkeypatch.setattr("builtins.input", lambda *a: "")
    return calls, checks


def test_a_run_records_the_loaded_image_and_checks_strictly(monkeypatch, tmp_path):
    calls, checks = fake_board(monkeypatch, tmp_path)
    d = tmp_path / "run1"
    assert br.main([str(d), "--port", "COM13", "--pullups", "4.7 kohm to 3.3 V", "--device", "24C02", "--experiment", "eeprom"]) == 0
    cfg = json.loads((d / "run.json").read_text())
    assert cfg["image_crc16"] == "b082" and cfg["firmware"] == br.REFEREE_FW
    assert cfg["pullups"] == "4.7 kohm to 3.3 V" and cfg["revision"] == "776aac8"
    assert checks and "--strict" in checks[0]
    order = [(n, [x for x in a if x not in ("--port", "COM13")][0]) for n, a in calls]
    # the capture is armed on the first SCL fall before any traffic, and stopped only after the read-out
    i_arm = order.index(("cap_dump.py", "arm"))
    i_write = next(i for i, (n, x) in enumerate(order) if n == "referee_host.py" and x == "--engine")
    i_stop = order.index(("cap_dump.py", "stop"))
    assert i_arm < i_write < i_stop
    assert ("--on-scl-fall" in calls[i_arm][1])


def test_a_lost_verdict_record_stops_the_run(monkeypatch, tmp_path):
    fake_board(monkeypatch, tmp_path, ovf=True)
    d = tmp_path / "run2"
    assert br.main([str(d), "--port", "COM13", "--pullups", "x", "--experiment", "eeprom"]) == 2
    assert "VERDICT_OVF" in (d / "session.txt").read_text()
    assert json.loads((d / "run.json").read_text())["attempt"].startswith("failed: VERDICT_OVF")


def test_no_image_crc_from_load2_stops_the_run(monkeypatch, tmp_path):
    fake_board(monkeypatch, tmp_path, load2_out=FRESH + "loaded, running\n")
    d = tmp_path / "run3"
    assert br.main([str(d), "--port", "COM13", "--pullups", "x", "--experiment", "eeprom"]) == 2
    assert "image CRC" in (d / "session.txt").read_text()


def test_a_used_folder_is_refused(tmp_path):
    d = tmp_path / "run4"
    d.mkdir()
    (d / "old.txt").write_text("x")
    with pytest.raises(SystemExit):
        br.main([str(d), "--port", "COM13", "--pullups", "x", "--experiment", "eeprom"])


def test_the_verdict_file_is_what_ila_check_reads(monkeypatch, tmp_path):
    import sys
    sys.path.insert(0, str(ROOT / "tools"))
    import ila_check as ic
    fake_board(monkeypatch, tmp_path)
    d = tmp_path / "run5"
    assert br.main([str(d), "--port", "COM13", "--pullups", "x", "--experiment", "eeprom"]) == 0
    text = (d / "verdicts.txt").read_text()
    assert text.count("\n") == 3  # drain (empty), stats, status: one line each
    log = ic.read_verdict_log(d / "verdicts.txt")
    assert len(log["stats"]) == 1 and len(log["status"]) == 1 and log["stats"][0]["pass"] == 28


@pytest.mark.parametrize("exp, bound, viol, indet", [
    ("limit100", 100, 0, 0), ("limit1320", 1320, 0, 3), ("limit1500", 1500, 3, 0)])
def test_the_three_limits_send_identical_traffic_and_expect_a_nack(monkeypatch, tmp_path, exp, bound, viol, indet):
    calls, _ = fake_board(monkeypatch, tmp_path, viol=viol, indet=indet)
    d = tmp_path / exp
    assert br.main([str(d), "--port", "COM13", "--pullups", "x", "--experiment", exp]) == 0
    cfg = json.loads((d / "run.json").read_text())
    assert cfg["rule"]["bound_ns"] == bound and cfg["i2c"] == {"address": "40", "rw": 0, "data": ["00", "00"],
                                                                 "ack": False, "host_saw": "NACK after 0 bytes"}
    assert "not an I2C" in cfg["claim"] or exp == "limit100"
    writes = [a for n, a in calls if "i2c-write" in a]
    assert writes and writes[0][-3:] == ("40", "00", "00")


def test_the_eeprom_run_requires_an_ack(monkeypatch, tmp_path):
    fake_board(monkeypatch, tmp_path, bus="NACK after 0 bytes\n")
    d = tmp_path / "eeprom"
    assert br.main([str(d), "--port", "COM13", "--pullups", "x", "--experiment", "eeprom"]) == 2
    assert "did not ACK" in (d / "session.txt").read_text() and (d / "cap.txt").exists()
    cfg = json.loads((d / "run.json").read_text())
    assert cfg["attempt"].startswith("failed") and cfg["image_crc16"] == "b082"


def test_something_answering_at_0x40_stops_the_limit_runs(monkeypatch, tmp_path):
    fake_board(monkeypatch, tmp_path, bus="ACK\n")
    d = tmp_path / "l"
    assert br.main([str(d), "--port", "COM13", "--pullups", "x", "--experiment", "limit100"]) == 2


def test_an_unexpected_outcome_is_reported(monkeypatch, tmp_path):
    fake_board(monkeypatch, tmp_path)  # all PASS where VIOLATION is expected
    d = tmp_path / "v"
    assert br.main([str(d), "--port", "COM13", "--pullups", "x", "--experiment", "limit1500"]) == 3
    assert "NOT seen" in (d / "session.txt").read_text()


def test_a_failed_run_after_arming_keeps_the_capture(monkeypatch, tmp_path):
    calls, _ = fake_board(monkeypatch, tmp_path, ovf=True)
    d = tmp_path / "run7"
    assert br.main([str(d), "--port", "COM13", "--pullups", "x", "--experiment", "eeprom"]) == 2
    assert (d / "cap.txt").exists()
