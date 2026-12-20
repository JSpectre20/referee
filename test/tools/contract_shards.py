# SPDX-License-Identifier: Apache-2.0
"""Split the compiled-contracts lockstep test (test/engine/tb_engine.py) into shards for CI.

That test runs every contracts/*.yaml on the RTL's Referee, cycle by cycle against the model, on the
bus of test_contract.py (seeds 101 and 102, 300 edges each). Its cost is the number of clock cycles
it simulates, which this module counts exactly: it builds the same traffic from the same seeds.
`shards(n)` deals the contracts out largest first, each to the shard with the fewest cycles so far
(names break ties), so the shards are balanced and every contract is in exactly one. A contract
added to contracts/ lands in a shard by itself; test_contract_shards.py checks the cover.

    CONTRACT_SHARD=k/n   run shard k of n (0 <= k < n)
    CONTRACT_SHARD=none  skip the test (the main lockstep job; the shards run in their own jobs)
    (unset)              run every contract, as before
"""

import random
from functools import lru_cache

import test_contract as tc

SEEDS = (101, 102)  # the seeds and edge count tb_engine's test uses
EDGES = 300
OVERHEAD = 300 + 200  # cycles per run around the wave: RUN check / first level, and the last level


@lru_cache(maxsize=None)
def cycles(name, words=512):
    """The clock cycles the lockstep test simulates for this contract (both seeds)."""
    prog = tc.compiled(name, words=words)
    return sum(len(tc.traffic(random.Random(s), prog, EDGES).samples()[0]) + OVERHEAD for s in SEEDS)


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
