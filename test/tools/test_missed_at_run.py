# SPDX-License-Identifier: Apache-2.0
"""The `missed` flag when a RUN starts (the clear) in the very cycle a miss is detected.

src/edge_ts.v: missed <= (missed & ~clear) | (armed & (s1 ^ s2) & (s2 ^ s3)): a miss detected in the
clearing cycle wins over the clear, so a real missed edge is not hidden by the RUN that starts in the same
cycle. The reference model used to clear it regardless; these directed cases pin the RTL's rule."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "spike"))
import model_v1 as m  # noqa: E402


def warmed():
    e = m.EdgeTs()
    for t in range(4):  # three cycles to arm the synchronizer, all lines low
        e.commit(t, e.pulses(), [0] * 4, False)
    assert e.warm == 3 and e.missed == [0] * 4
    return e


def double_transition(e, t, ch=0):
    """Raw 1 then 0 on one channel: afterwards s1 != s2 != s3, a miss for the next commit to see."""
    for raw in (1, 0):
        r = [0] * 4
        r[ch] = raw
        e.commit(t, e.pulses(), r, False)
        t += 1
    assert e.s1[ch] != e.s2[ch] != e.s3[ch]
    return t


def test_a_miss_in_the_clearing_cycle_survives_the_clear():
    e = warmed()
    t = double_transition(e, 10, ch=2)
    e.commit(t, e.pulses(), [0] * 4, True)  # the RUN's clear, in the cycle the miss is detected
    assert e.missed == [0, 0, 1, 0]


def test_without_the_clear_the_miss_is_kept_too():
    e = warmed()
    t = double_transition(e, 10, ch=1)
    e.commit(t, e.pulses(), [0] * 4, False)
    assert e.missed == [0, 1, 0, 0]


def test_an_old_miss_is_cleared_by_the_run():
    e = warmed()
    t = double_transition(e, 10, ch=3)
    e.commit(t, e.pulses(), [0] * 4, False)
    assert e.missed[3] == 1
    for k in range(3):  # quiet lines: no new miss
        e.commit(t + 1 + k, e.pulses(), [0] * 4, False)
    e.commit(t + 9, e.pulses(), [0] * 4, True)
    assert e.missed == [0] * 4


def test_before_the_synchronizer_is_armed_nothing_is_missed():
    e = m.EdgeTs()
    for raw in (1, 0, 1):
        e.commit(0, e.pulses(), [raw] * 4, True)
    assert e.missed == [0] * 4
