# SPDX-License-Identifier: Apache-2.0
"""Experiment B uses one compiled SPI contract and a fixed 700 ns SCK period."""

import json
import sys
from itertools import groupby
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import experiment_b as demo  # noqa: E402


@pytest.fixture(scope="module")
def result():
    return demo.sweep()


def test_reproduces_committed_result(result):
    assert result == json.loads((ROOT / "docs/results/experiment_b.json").read_text())
    assert result["clock_hz"] == 60_000_000
    assert result["minimum_ns"] == 250
    assert result["certificate"]["pass_ns"] == [339.4, None]
    assert result["certificate"]["violation_ns"] == [121.7, 161.1]


def test_only_duty_changes(result):
    # Check the input bytes without relying on the sweep's edge detector.
    for row in result["rows"]:
        high = row["high_cycles"]
        trace = demo.stimulus(high)
        assert trace[:850] == bytes([0xd0]) * 850
        assert trace[850:950] == bytes([0x80]) * 100
        assert trace[-320:] == bytes([0x80]) * 100 + bytes([0x90]) * 220
        runs = [(pins, len(list(group))) for pins, group in groupby(trace[950:-320])]
        assert runs == [(0xa0, high), (0x80, 42 - high)] * 128


def test_all_widths_and_both_band_edges(result):
    assert [r["high_cycles"] for r in result["rows"]] == list(range(8, 23))
    for r in result["rows"]:
        h = r["high_cycles"]
        assert h + r["low_cycles"] == 42
        assert r["high_ns"] == pytest.approx(h * 700 / 42, abs=0.0005)
        assert r["low_ns"] == pytest.approx((42 - h) * 700 / 42, abs=0.0005)
        assert r["oracle"] == ("PASS" if h >= 15 else "VIOLATION")
        assert r["guaranteed"] == ("VIOLATION" if h <= 9 else "PASS" if h >= 21 else None)
        assert r["lost"] == r["poisoned"] == 0
        # Observed boundaries on ideal inputs are tighter than the guarantee.
        expected = (0, 0, 128) if h <= 12 else (128, 0, 0) if h >= 19 else (0, 128, 0)
        assert (r["pass"], r["cant_tell"], r["violation"]) == expected, r


@pytest.mark.parametrize("high,bad", [(14, "pass"), (15, "violation")])
def test_one_wrong_decision_among_127_uncertain_is_detected(result, high, bad):
    row = next(r for r in result["rows"] if r["high_cycles"] == high)
    with pytest.raises(RuntimeError, match="wrong decisive"):
        demo.check({**row, "cant_tell": 127, bad: 1})


def test_missing_or_poisoned_results_and_broken_promises_are_detected(result):
    row = result["rows"][-1]
    for fault in ({"lost": 1}, {"pass": 127}, {"pass": 127, "poisoned": 1}):
        with pytest.raises(RuntimeError, match="incomplete or tainted"):
            demo.check({**row, **fault})
    with pytest.raises(RuntimeError, match="certificate region missed"):
        demo.check({**row, "pass": 127, "cant_tell": 1})


def test_oracle_rejects_a_stretched_high_with_an_unchanged_period():
    trace = bytearray(demo.stimulus(15))
    trace[950 + 15] |= 0x20
    with pytest.raises(ValueError, match="inconsistent high"):
        demo.oracle(trace)
