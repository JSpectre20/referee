# SPDX-License-Identifier: Apache-2.0
"""The spike's regressions for the ISA v1 items built so far, run THROUGH the lockstep wrapper
(docs/rtl-v1-plan.md, "Lockstep model"): spike/model_v1.Model is replaced by the wrapper's engine
(tools/refmodel.V1Engine, a Referee with the switches of the slices built), then the spike tests
run unchanged. Each slice adds the tests its switches make meaningful; a test that also needs a
later item (TSTS, the flag JUDGE, M, the stats counters, tnow) waits for that slice.

Slice 3 (Q, P, review 9 F2 / F6 / F7): the queue keeps the event depth 1 loses and the gap poisons,
REL clears RESYNC's read mark, the released head stays readable, an epoch reuse invalidates a tag
(exact case; the M case is the same path)."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SLICE3 = [
    "test_v1_core.py::test_queue_depth_2_keeps_the_event_that_depth_1_loses_and_a_gap_poisons",
    "test_v1_core.py::test_rel_clears_the_read_mark_so_resync_cannot_vouch_for_an_unread_snapshot",
    "test_review9.py::test_f6_tsget_after_rel_reads_the_released_head",
    "test_review9.py::test_f7_a_tag_whose_epoch_is_reused_is_invalid",
]

RUNNER = """
import sys
sys.path[:0] = [{tools!r}, {spike!r}, {tests!r}]
import refmodel, model_v1


class Built(refmodel.V1Engine):
    def __init__(self, words=64, depth=2, bitstream=True):
        super().__init__(0, words, True, refmodel.switches())
        self.depth = depth  # (the spike's tests also run depths 1 and 4)


model_v1.Model = Built  # before the tests import it
import pytest
sys.exit(pytest.main(["-q", "-p", "no:cacheprovider", "--rootdir", {tests!r}] + sys.argv[1:]))
"""


def test_spike_regressions_of_the_built_slices_pass_through_the_wrapper():
    tests = ROOT / "spike" / "tests"
    code = RUNNER.format(tools=str(ROOT / "tools"), spike=str(ROOT / "spike"), tests=str(tests))
    r = subprocess.run([sys.executable, "-c", code, *SLICE3], cwd=tests, capture_output=True, text=True,
                       timeout=600)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
    assert "6 passed" in r.stdout, r.stdout[-500:]  # (f7 runs at depths 1, 2, 4)
