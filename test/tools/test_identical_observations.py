# SPDX-License-Identifier: Apache-2.0
"""Truth is determined before sampling. The classifier sees only the samples."""

import hashlib
import json
import sys
from fractions import Fraction
from itertools import product
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import experiment_b as demo  # noqa: E402
import identical_observations as obs  # noqa: E402


@pytest.fixture(scope="module")
def result():
    return obs.run()


def test_reproduces_evidence(result):
    assert result == json.loads((ROOT / "docs/results/identical_observations.json").read_text())
    assert (demo.HZ, demo.MIN_NS, demo.PERIOD, demo.PULSES) == (60_000_000, 250, 42, 128)
    assert result["bytes_per_stream"] == 6646


@pytest.mark.parametrize("name,rise,fall,width,truth,ticks,answer", [
    ("A", 6, 122, Fraction(725, 3), "violation", 15, "cant_tell"),
    ("B", 2, 126, Fraction(775, 3), "pass", 15, "cant_tell"),
    ("short", 2, 74, 150, "violation", 9, "violation"),
    ("long", 2, 170, 350, "pass", 21, "pass"),
])
def test_ideal_truth_and_chip_answers(result, name, rise, fall, width, truth, ticks, answer):
    row = result["cases"][name]
    assert (row["rise_eighths"], row["fall_eighths"]) == (rise, fall)
    assert Fraction(row["width_ns"]) == width
    assert row["truth"] == truth
    assert row["high_samples"] == ticks
    trace = obs.CASES[name].stream()
    assert trace == demo.stimulus(ticks)
    assert row["sample_sha256"] == hashlib.sha256(trace).hexdigest()
    assert row["counts"] == {key: 128 if key == answer else 0
                             for key in ("pass", "violation", "cant_tell", "poisoned", "lost")}
    assert row["verdict_overflow"] is False


def test_binary_contradiction(result):
    pair = [obs.CASES[name].stream() for name in ("A", "B")]
    assert pair[0] == pair[1] == demo.stimulus(15)
    assert [obs.high_samples(trace) for trace in pair] == [15, 15]
    truths = [result["cases"][name]["truth"] for name in ("A", "B")]
    assert truths == ["violation", "pass"]

    # Exhaust every possible output of any deterministic function of this
    # one byte string. Even a lookup table keyed by the whole frame fails.
    for choice in ("pass", "violation"):
        classifier = {pair[0]: choice}
        assert sum(classifier[s] != t for s, t in zip(pair, truths)) == 1

    # 15 ticks meets the minimum. A plain counter falsely passes A. Moving
    # the threshold above 15 falsely rejects B. Include both constant rules.
    assert [obs.high_samples(s) >= 15 for s in pair] == [True, True]
    errors = [obs.binary_errors(pair, truths, n) for n in range(44)]
    assert errors == [1] * 44
    assert result["wrong_cases_on_pair"] == {"plain_counter": errors[15],
                                             "best_fixed_threshold": min(errors)}


def test_all_edge_phases():
    # Include the last decisive and first uncertain sample counts on each
    # side. Testing 15 alone could pass by abstaining on every trial.
    config = obs.compile_spi()
    for ticks, expected in [(9, "violation"), (12, "violation"), (13, "cant_tell"),
                            (15, "cant_tell"), (18, "cant_tell"), (19, "pass"), (21, "pass")]:
        # A deterministic fresh model sees exactly one stream per group.
        # Check byte equality for every pair before reusing its measurement.
        trace = demo.stimulus(ticks)
        counts = demo.measure(*config, trace)
        assert counts[expected] == 128 and sum(counts.values()) == 128, (ticks, counts)
        passes = 0
        for r, f in product(range(8), repeat=2):
            pulse = obs.Pulse(r, 8*ticks + f)
            assert pulse.stream() == trace
            # One clock is 50/3 ns. Equality meets the minimum, including
            # all eight equal-phase pairs at exactly 15 clocks.
            width = (ticks + Fraction(f - r, 8)) * Fraction(50, 3)
            truth = "pass" if width >= 250 else "violation"
            assert pulse.width_ns == width and pulse.truth == truth
            assert counts["violation" if truth == "pass" else "pass"] == 0
            passes += truth == "pass"
        if ticks == 15:
            assert passes == 36  # 28 fail, 28 exceed and 8 exactly meet the minimum


@pytest.mark.parametrize("fault", [{"pass": 1, "cant_tell": 127}, {"cant_tell": 127},
                                   {"poisoned": 1}, {"lost": 1}])
def test_rejects_one_bad_answer(result, fault):
    counts = result["cases"]["A"]["counts"]
    with pytest.raises(RuntimeError):
        obs.check_counts({**counts, **fault}, "violation", "cant_tell")
