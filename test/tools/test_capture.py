# SPDX-License-Identifier: Apache-2.0
"""tools/capture.py on recordings of real parts (test/tools/recordings/README.md): no verdict says more than
the recording can. An interval of n samples lasted more than n - 1 and less than n + 1 of them."""

import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "test" / "tools")]
import capture  # noqa: E402
import test_contract as tc  # noqa: E402

REC = ROOT / "test" / "tools" / "recordings"
I2C = {"SDA": "SDA", "SCL": "SCL"}


def judged(contract, name, want, cycles, const=None):
    """-> (program, verdicts, the oracle's intervals as recorded, seconds per sample)"""
    rate, lines = capture.load(REC / name, want)
    prog = capture.program(ROOT / "contracts" / f"{contract}.yaml", rate, const)
    edges, n = capture.replay(lines, cycles)
    verdicts, lost = capture.judge(prog, capture.waves(edges, n))
    assert lost == 0
    bus = SimpleNamespace(lines=list(lines), edges=[
        {"line": ln, "dir": "rise" if lv else "fall", "cyc": t, **{k: t / tc.F for k in ("first", "last", "30", "70", "pad")}}
        for ln, es in zip(lines, edges) for t, lv in es[1:]])
    return prog, verdicts, tc.oracle(prog, bus), 1 / rate


def unsupported(prog, verdicts, facts, sample):
    """The verdicts that no interval in the recording bears out for certain."""
    bad = []
    for name, m, v, c in verdicts:
        if v == "CANT":
            continue
        r = next(r for r in prog.rules if r.name == name)
        lim = tc.limit(prog, r)
        short = (v == "VIOL") == (r.kind == "min")  # the verdict says: shorter than the limit
        if not any(f["r"] is r and -3 <= c - f["e"]["cyc"] <= 250 and (abs(f["count"] - m) < 2 or m == 8192 < f["count"] + 2) and
                   (f["S"] + sample <= lim if short else f["S"] - sample >= lim) for f in facts):
            bad.append((name, m, v, c))
    return bad


@pytest.mark.parametrize("contract, name, want, const", [
    ("i2c_fast", "sensirion_sht31_25rh_28rh.sr", I2C, None),
    ("i2c_standard", "i2c-sht21-100khz-read-serial-hold.sr", I2C, None),
    ("uart", "max3232e_hello_world_57600_8n1.sr", {"RX": "MAX3232E DOUT1"}, {"BIT": "1s/57600"}),
])
def test_no_verdict_says_more_than_the_recording(contract, name, want, const):
    prog, verdicts, facts, sample = judged(contract, name, want, 250_000, const)
    assert unsupported(prog, verdicts, facts, sample) == []
    assert sum(v[2] == "PASS" for v in verdicts) > 50
    print(f"\n{name}: {capture.table(prog, verdicts)}")


def test_two_recordings_at_a_limit_are_not_accused():
    """The clock (which the controller drives, not the sensor). SHT3x: clock low 10 samples of 125 ns
    against 1300 ns: 1125 to 1375 ns. SHT2x: 31 samples against 4000 ns: short by less than a sample, if the
    analyser's clock is exact, and more than the chip can resolve. Both: CAN'T TELL; a plain counter
    reports violations in both."""
    for contract, name, rule in (("i2c_fast", "sensirion_sht31_25rh_28rh.sr", "tLOW"),
                                 ("i2c_standard", "i2c-sht21-100khz-read-serial-hold.sr", "tHIGH")):
        prog, verdicts, facts, sample = judged(contract, name, I2C, 250_000)
        t = capture.table(prog, verdicts)
        assert all(k["VIOL"] == 0 for k in t.values()) and t[rule]["CANT"] > 10 and t[rule]["counter"] > 0, t
        # ... and the counter is not accused of more than it does: it counts short intervals, exactly
        short = sum(f["r"].name == rule and f["S"] < tc.limit(prog, f["r"]) - 1e-12 for f in facts)
        assert t[rule]["counter"] <= short, (t[rule], short)


def test_a_real_violation_in_a_recording_is_found():
    """The SHT3x's fast clock judged by the Standard-mode table: every clock low inside a byte is far too
    short for that (the ones between bytes are long enough, and pass)."""
    prog, verdicts, facts, sample = judged("i2c_standard", "sensirion_sht31_25rh_28rh.sr", I2C, 100_000)
    t = capture.table(prog, verdicts)
    assert t["tLOW"]["VIOL"] > 20 and t["tLOW"]["PASS"] < 5 and unsupported(prog, verdicts, facts, sample) == []


def test_a_coarse_recording_or_a_wrong_channel_is_an_error(tmp_path):
    f = tmp_path / "slow.sr"
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("metadata", "[device 1]\nsamplerate=1 MHz\nunitsize=1\nprobe1=SDA\nprobe2=SCL\n")
        z.writestr("logic-1-1", bytes([3, 3, 1, 0, 2, 3]))
        z.writestr("logic-1-2", bytes([1]))
    rate, lines = capture.load(f, I2C)
    assert rate == 1e6, "and the two parts of the data are one stream:"
    assert [(round(t * 1e6), lv) for t, lv in lines["SDA"]] == [(0, 1), (3, 0), (5, 1)]
    assert [(round(t * 1e6), lv) for t, lv in lines["SCL"]] == [(0, 1), (2, 0), (4, 1), (6, 0)]
    with pytest.raises(capture.CaptureError, match="too coarse"):
        capture.program(ROOT / "contracts" / "i2c_fast.yaml", rate)
    with pytest.raises(capture.CaptureError, match="no channel 'CLK'"):
        capture.load(f, {"SCL": "CLK"})
