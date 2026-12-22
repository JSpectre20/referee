# SPDX-License-Identifier: Apache-2.0
"""What the compiled-contracts lockstep test (test/engine/tb_engine.py) runs, what it costs, and its CI shards.

That test runs every contracts/*.yaml on the RTL's Referee, cycle by cycle against the model, on the
bus of test_contract.py: two random waves (seeds 101 and 102, 300 edges each) and one directed wave
(directed_traffic.py) that brings every answer the certificate calls certain up to K = 5 per rule, and
every reachable limit up to BAND = 3 intervals.

THE BUDGET (Q-22). The cost is the number of clock cycles simulated, which this module counts exactly. A
contract may cost BUDGET cycles. All 17 contracts of 21 December fit with their 300 edges, so nothing that ran
before was cut. A later contract that does not fit gets fewer random edges per seed, never fewer seeds, rules
or directed edges. Extra cycles and exceptions to a coverage target are independent decisions.
test_contract_shards.py checks all of it.

`shards(n)` deals the contracts out largest first, each to the shard with the fewest cycles so far
(names break ties), so the shards are balanced and every contract is in exactly one. A contract
added to contracts/ lands in a shard by itself; test_contract_shards.py checks the cover.

    CONTRACT_SHARD=k/n   run shard k of n (0 <= k < n)
    CONTRACT_SHARD=none  skip the test (the main lockstep job; the shards run in their own jobs)
    (unset)              run every contract, as before
"""

from functools import lru_cache

import directed_traffic
import test_contract as tc

SEEDS = (101, 102)
EDGES = 300
OVERHEAD = 300 + 200  # cycles per run around the wave: RUN check / first level, and the last level
BUDGET = 1_400_000  # cycles per contract, about 10 minutes on a CI runner
BUDGET_OVERRIDES = {}  # contract -> (cycles, reason), never waives a coverage check
EXCEPTIONS = {}  # (contract, rule, PASS / VIOL / BAND / CANT) -> reason


def budget(name):
    return BUDGET_OVERRIDES.get(name, (BUDGET, ""))[0]


def shortfalls(name, counts, required):
    """Only the named rule and outcome may fall short, never a whole contract."""
    return {(rule, answer): counts.get((rule, answer), 0)
            for (rule, answer), minimum in required.items()
            if counts.get((rule, answer), 0) < minimum and not EXCEPTIONS.get((name, rule, answer), "").strip()}


def plan(name, words=512):
    """-> (compiled contract, [bus], {(rule, answer): how many}): what tb_engine runs, in order, on fresh buses
    (Bus.samples() draws the sampling phase, so a bus is good for one use)."""
    return directed_traffic.waves(name, SEEDS, edges(name, words), words)


def _cost(name, n, words):
    _, buses, _ = directed_traffic.waves(name, SEEDS, n, words)
    return sum(len(b.samples()[0]) + OVERHEAD for b in buses)


@lru_cache(maxsize=None)
def edges(name, words=512):
    """Random edges per seed: EDGES, or as many tens as fit the budget."""
    limit = budget(name)
    n = EDGES
    while _cost(name, n, words) > limit:
        n -= 10 if n > 10 else n
        if n <= 0:
            raise ValueError(f"{name}: directed traffic and 10 random edges per seed exceed {limit} cycles; check BUDGET_OVERRIDES")
    return n


@lru_cache(maxsize=None)
def cycles(name, words=512):
    """The clock cycles the lockstep test simulates for this contract (all waves)."""
    return _cost(name, edges(name, words), words)


def shards(n, names=None):
    """-> n lists of contract names, balanced by cycles; together every name exactly once."""
    if n < 1:
        raise ValueError("at least one shard")
    names = list(tc.NAMES if names is None else names)
    load, out = [0] * n, [[] for _ in range(n)]
    for name in sorted(names, key=lambda x: (-cycles(x), x)):
        k = min(range(n), key=lambda i: (load[i], i))
        out[k].append(name)
        load[k] += cycles(name)
    return out


def selected(env):
    """The contract names to run for the value of CONTRACT_SHARD (None: all of them)."""
    if env is None or env == "":
        return list(tc.NAMES)
    if env == "none":
        return []
    k, _, n = env.partition("/")
    k, n = int(k), int(n)
    if not 0 <= k < n:
        raise ValueError(f"CONTRACT_SHARD={env}: need 0 <= k < n")
    return shards(n)[k]
