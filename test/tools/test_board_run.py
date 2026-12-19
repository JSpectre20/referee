# SPDX-License-Identifier: Apache-2.0
"""fpga/polarfire/board_run.py without a board: the order of its steps, the image identity it
records, and the runs it refuses (the board answers are canned)."""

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

STATUS = "{'running': True, 'S': False, 'crc_fail': False, 'pin_fault': False, 'in_underrun': False, " \
         "'verdict_ovf': %s, 'out_ovf': False, 'ni': True}\n"


def fake_board(monkeypatch, tmp_path, load2_out=None, ovf=False):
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
                "image crc16 referee b082\nimage crc16 player 7ccc\nglobal crc16 1234\nloaded, running\n"
        if a[0] == "status" or a[-1] == "status":
            return STATUS % ovf
        if a[0] == "stats":
            return "{'slot': 0, 'pass': 28, 'viol': 0, 'indet': 0, 'min': 79, 'max': 706, 'poisoned': 0}\n"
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
    assert br.main([str(d), "--port", "COM13", "--pullups", "4.7 kohm to 3.3 V", "--device", "24C02"]) == 0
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
    assert br.main([str(d), "--port", "COM13", "--pullups", "x"]) == 2
    assert "VERDICT_OVF" in (d / "session.txt").read_text() and not (d / "run.json").exists()


def test_no_image_crc_from_load2_stops_the_run(monkeypatch, tmp_path):
    fake_board(monkeypatch, tmp_path, load2_out="loaded, running\n")
    d = tmp_path / "run3"
    assert br.main([str(d), "--port", "COM13", "--pullups", "x"]) == 2
    assert "image CRC" in (d / "session.txt").read_text()


def test_a_used_folder_is_refused(tmp_path):
    d = tmp_path / "run4"
    d.mkdir()
    (d / "old.txt").write_text("x")
    with pytest.raises(SystemExit):
        br.main([str(d), "--port", "COM13", "--pullups", "x"])


def test_the_verdict_file_is_what_ila_check_reads(monkeypatch, tmp_path):
    import sys
    sys.path.insert(0, str(ROOT / "tools"))
    import ila_check as ic
    fake_board(monkeypatch, tmp_path)
    d = tmp_path / "run5"
    assert br.main([str(d), "--port", "COM13", "--pullups", "x"]) == 0
    text = (d / "verdicts.txt").read_text()
    assert text.count("\n") == 3  # drain (empty), stats, status: one line each
    log = ic.read_verdict_log(d / "verdicts.txt")
    assert len(log["stats"]) == 1 and len(log["status"]) == 1 and log["stats"][0]["pass"] == 28


def test_the_demo_programs_set_the_limit_in_run_json(monkeypatch, tmp_path):
    fake_board(monkeypatch, tmp_path)
    d = tmp_path / "run6"
    assert br.main([str(d), "--port", "COM13", "--pullups", "x",
                    "--referee", "fpga/polarfire/demo/tsu_1500ns_raw.s", "--write", "40", "00", "00"]) == 0
    cfg = json.loads((d / "run.json").read_text())
    assert cfg["rule"]["bound_ns"] == 1500 and cfg["firmware"] == "fpga/polarfire/demo/tsu_1500ns_raw.s"
    assert br.referee_bound_ns(ROOT / br.REFEREE_FW) == 100


def test_a_failed_run_after_arming_keeps_the_capture(monkeypatch, tmp_path):
    calls, _ = fake_board(monkeypatch, tmp_path, ovf=True)
    d = tmp_path / "run7"
    assert br.main([str(d), "--port", "COM13", "--pullups", "x"]) == 2
    assert (d / "cap.txt").exists()
