# SPDX-License-Identifier: Apache-2.0
"""tools/shmoo.py without a chip: what the bracket and the word on a claim may say. (The session itself
runs on the chip in test/test.py, timing_sweep_finds_a_devices_limit.)"""

import math
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import shmoo  # noqa: E402


def rows(pairs):
    """[(measured min, max, taken of 8)]"""
    return [dict(w=(a + b) // 2, min=a, max=b, taken=t, **{"pass": 8, "viol": 0, "indet": 0}) for a, b, t in pairs]


def test_the_bracket_holds_the_limit_whatever_the_measurement_error():
    """Pulses of random true widths, measured with any error under 2 cycles, by a device with a limit."""
    rng, said = random.Random(0), {}
    for _ in range(20000):
        limit, got = rng.uniform(10, 30), []
        for w in range(5, 36):
            # (the device's decisions wobble by a tenth of a cycle; m: any integer less than 2 from w)
            m = [rng.randrange(w - 1, w + 2) for _ in range(8)]
            got.append(dict(w=w, min=min(m), max=max(m), taken=sum(w + rng.uniform(-0.1, 0.1) >= limit for _ in range(8)),
                            **{"pass": 8, "viol": 0, "indet": 0}))
        try:
            low, high = shmoo.bracket(got)
        except shmoo.host.HostError:
            said["error"] = said.get("error", 0) + 1  # (measured the other way round, right at the limit)
            continue
        assert low - 0.1 < limit < high + 0.1 and math.isfinite(low)
        claim = rng.uniform(5, 35)
        v = shmoo.verdict(low, high, claim)
        said[v] = said.get(v, 0) + 1
        assert v == "CAN'T TELL" or (v == "holds") == (claim >= limit), (low, high, limit, claim)
    assert all(said[v] > 500 for v in ("holds", "is broken", "CAN'T TELL")) and said.get("error", 0) < 4000, said


def test_what_was_not_reached_is_not_claimed():
    assert shmoo.bracket(rows([(10, 10, 8), (11, 11, 8)])) == (None, 12)
    assert shmoo.bracket(rows([(10, 10, 0), (11, 11, 0)])) == (9, None)
    for claim in (1, 11, 100):  # a stuck answer line takes or refuses everything: that says nothing
        assert shmoo.verdict(None, 12, claim) == "CAN'T TELL" and shmoo.verdict(9, None, claim) == "CAN'T TELL"
    assert "check the wiring" in shmoo.report(rows([(10, 10, 0), (11, 11, 0)]), 100)
    assert shmoo.bracket(rows([(10, 10, 0), (11, 11, 5), (12, 12, 8)])) == (8, 14), "taken sometimes: neither side"


def test_a_device_without_one_limit_or_a_missed_pulse_is_an_error():
    with pytest.raises(shmoo.host.HostError, match="no single limit"):
        shmoo.bracket(rows([(10, 10, 8), (14, 14, 0)]))
    with pytest.raises(shmoo.host.HostError, match="no single limit"):  # (a longer width refused only sometimes)
        shmoo.bracket(rows([(11, 11, 8), (12, 12, 8), (19, 19, 8), (20, 20, 5)]))
    bad = rows([(10, 10, 8)])
    bad[0]["pass"] = 7
    with pytest.raises(shmoo.host.HostError, match="not 8"):
        shmoo.bracket(bad)


@pytest.mark.parametrize("low, high", [(0, 0), (0, 12), (14, 12), (12, 15), (400, 400), (32767, -32768)])
def test_a_counter_without_a_measurement_is_an_error(low, high):
    """(Found on the chip variant without min / max counters: zeros read as "shorter than 33 ns, the claim
    holds".)"""
    bad = rows([(10, 10, 8)])
    bad[0].update(min=low, max=high, w=12)
    with pytest.raises(shmoo.host.HostError, match="no measurement"):
        shmoo.bracket(bad)


def test_a_chip_without_the_counters_is_refused(monkeypatch):
    monkeypatch.setattr(shmoo.refasm, "stats_minmax", lambda: 0)
    with pytest.raises(shmoo.host.HostError, match="no min / max"):
        next(shmoo.session([20], 300))
