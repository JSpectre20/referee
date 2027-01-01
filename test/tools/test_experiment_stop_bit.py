# SPDX-License-Identifier: Apache-2.0
"""The same two bytes with three stop bits (tools/experiment_stop_bit.py): decoders accept all three, the
Referee tells them apart. And the reverse: a wrong byte with good timing is the decoder's business only."""

import json
import sys
from itertools import groupby
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "test")]
import experiment_stop_bit as demo  # noqa: E402
from protocol_bench import have_sigrok, sigrok  # noqa: E402

BYTES = [f"{b:02X}" for b in demo.DATA]


@pytest.fixture(scope="module")
def sent():
    return [demo.send(v) for v in range(3)]


def test_reproduces_the_committed_result():
    r = demo.experiment()
    assert r == json.loads((ROOT / "docs/results/stop_bit.json").read_text())
    assert [x["verdict"] for x in r["rows"]] == ["VIOLATION", "INDETERMINATE", "PASS"]
    lo, hi = r["certificate"]["violation_ns"][1], r["certificate"]["pass_ns"][0]
    a, b, c = (x["stop_ns"] for x in r["rows"])
    assert a < lo < b < hi < c, "the certificate promises the two decisive answers, and nothing for the middle one"


def test_only_that_stop_bit_changes(sent):
    """Run by run, the three waves are the same but for one high level."""
    runs = [[(k, len(list(g))) for k, g in groupby(w)] for w, _ in sent]
    cut = [r[1:-1] for r in runs]  # (the idle levels around the frames depend on when the host was served)
    assert len({len(r) for r in cut}) == 1
    differ = [i for i, x in enumerate(zip(*cut)) if len(set(x)) > 1]
    assert len(differ) == 1 and [r[differ[0]] for r in cut] == [(1, n) for n in demo.STOPS]


def test_the_decoder_of_the_experiment_on_waves_made_by_hand():
    def frame(b, stop=521, bit=521, stop_level=1):
        return [0] * bit + [x for k in range(8) for x in [b >> k & 1] * bit] + [stop_level] * stop
    idle = [1] * 900
    assert demo.uart_bytes(idle + frame(0x00) + frame(0xFF) + idle * 8) == [(0x00, True), (0xFF, True)]
    assert demo.uart_bytes(idle + frame(0x35, stop=300) + frame(0x4A) + idle * 8) == [(0x35, True), (0x4A, True)]
    assert demo.uart_bytes(idle + frame(0x35, stop_level=0) + idle * 8)[0] == (0x35, False), "no stop bit: a framing error"


def test_sigrok_reads_the_same_bytes_three_times(sent):
    if not have_sigrok():
        pytest.skip("sigrok-cli is not installed")
    for wave, _ in sent:
        lines = sigrok("uart:rx=RX:baudrate=115200", "uart=rx-data", {"RX": [1] * 600 + wave})
        assert [x.split()[-1].upper() for x in lines] == BYTES
        assert not sigrok("uart:rx=RX:baudrate=115200", "uart=rx-warnings", {"RX": [1] * 600 + wave})


@pytest.mark.parametrize("pace", [400, 1200, 40_000])
def test_the_hosts_timing_does_not_change_the_answer(pace):
    """The program takes both bytes before it sends. (A first version of this demonstration, on another
    line code, made the gap from the host's bytes: at a real serial link's pace every gap was long.)"""
    for v, want in enumerate(demo.WANT):
        r = demo.measure(v, pace=pace)
        assert (r["stop_cycles"], r["verdict"], r["decoded"]) == (demo.STOPS[v], want, BYTES)


def test_wrong_byte_good_timing_and_good_byte_wrong_timing():
    """Two planted faults, each seen by one side only. The decoder: a wrong byte with a whole stop bit (every
    verdict PASS). The Referee: the right bytes with a short stop bit."""
    wrong_byte = demo.measure(2, data=(0x35, 0x5A))
    assert wrong_byte["decoded"] != BYTES and wrong_byte["framing_ok"]
    assert wrong_byte["verdict"] == "PASS" and set(wrong_byte["other_runs"]) <= {"PASS", "INDETERMINATE"}
    wrong_time = demo.measure(0)
    assert wrong_time["decoded"] == BYTES and wrong_time["framing_ok"] and wrong_time["verdict"] == "VIOLATION"


def test_every_other_run_is_fine(sent):
    """The rest of each transmission passes; only the first edge after RUN, with nothing before it, is CAN'T TELL."""
    for v in range(3):
        others = demo.measure(v)["other_runs"]
        assert others.get("INDETERMINATE", 0) <= 1 and "VIOLATION" not in others and others["PASS"] >= 13
