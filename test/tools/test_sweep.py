# SPDX-License-Identifier: Apache-2.0
"""tools/sweep.py, short: the Referee is never wrong near a limit, the two-valued counters are, and the
committed results (docs/results/sweep.json) say the same."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import sweep  # noqa: E402


@pytest.mark.parametrize("bus", list(sweep.BUSES))
def test_the_referee_is_never_wrong_and_every_counter_is(bus):
    res = sweep.sweep(bus, 12, seed=99, step=0.5)
    s = sweep.summary(res)
    assert s["referee"]["wrong"] == 0 and s["referee"]["cant_tell"] > 0
    assert all(s[j]["wrong"] > 0 for j in sweep.JUDGES[1:]), s
    assert min(p + v for _, p, v in res["thresholds"]) > 0, "no threshold is always right"
    # outside the certificate's "certain" ranges CAN'T TELL is allowed, inside them it is not
    lo, hi = res["certificate"]["violation_ns"][1], res["certificate"]["pass_ns"][0]
    for r in res["rows"]:
        ns = (res["limit_cycles"] + r["x"]) / sweep.F * 1e9
        assert lo < ns < hi or r["referee"][2] == 0, (ns, lo, hi)


def test_the_committed_results():
    for res in json.loads((ROOT / "docs" / "results" / "sweep.json").read_text()):
        assert res["summary"] == json.loads(json.dumps(sweep.summary(res)))
        assert res["summary"]["referee"]["wrong"] == 0 and len(res["rows"]) > 100
