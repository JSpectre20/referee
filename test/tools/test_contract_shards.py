# SPDX-License-Identifier: Apache-2.0
"""The compiled-contracts lockstep test runs in CI shards (contract_shards.py): every contract in
contracts/ must be in exactly one shard that CI runs, today and after any contract is added, and the
main lockstep job must leave the contracts to the shards (it runs them all otherwise, too slowly)."""

import random
import re
from pathlib import Path

import pytest
import yaml

import contract_shards as cs
import directed_traffic as dt
import test_contract as tc

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "engine.yaml"
TB = ROOT / "test" / "engine" / "tb_engine.py"


def jobs():
    return yaml.safe_load(WORKFLOW.read_text())["jobs"]


def ci_shards():
    """-> (n, the shard indices CI's matrix runs), from the lockstep-contracts job."""
    job = jobs()["lockstep-contracts"]
    m = re.fullmatch(r"\$\{\{ *matrix\.shard *\}\}/(\d+)", job["env"]["CONTRACT_SHARD"])
    assert m, job["env"]
    return int(m.group(1)), job["strategy"]["matrix"]["shard"]


def test_ci_runs_every_contract_exactly_once():
    n, matrix = ci_shards()
    assert sorted(matrix) == list(range(n)), (n, matrix)  # every shard, each once
    run = [name for k in matrix for name in cs.selected(f"{k}/{n}")]
    assert sorted(run) == sorted(tc.NAMES) and len(run) == len(set(run)), run
    assert sorted(tc.NAMES) == sorted(p.stem for p in (ROOT / "contracts").glob("*.yaml"))


def test_ci_shard_jobs_run_the_contracts_test():
    """Each shard job runs exactly the compiled-contracts test (its filter matches that test's name and
    no other cocotb test in tb_engine), and no step overrides the job's CONTRACT_SHARD."""
    job = jobs()["lockstep-contracts"]
    assert job["strategy"].get("fail-fast") is False  # one red shard must not cancel the others
    assert not any("CONTRACT_SHARD" in (s.get("env") or {}) for s in job["steps"])
    runs = [s["run"] for s in job["steps"] if "pytest engine" in s.get("run", "")]
    assert len(runs) == 1, runs
    flt = re.search(r"COCOTB_TEST_FILTER=(\S+)", runs[0]).group(1)
    tests = re.findall(r"^async def (\w+)\(dut\)", TB.read_text(), re.M)
    hit = [t for t in tests if re.search(flt, f"tb_engine.{t}")]
    assert hit == ["lockstep_compiled_contracts_against_the_physical_oracle"], (flt, hit)


def test_the_main_lockstep_job_leaves_the_contracts_to_the_shards():
    runs = [s.get("run", "") for s in jobs()["lockstep"]["steps"] if "pytest engine" in s.get("run", "")]
    assert runs and all("CONTRACT_SHARD=none" in r for r in runs), runs


@pytest.mark.parametrize("n", range(1, len(tc.NAMES) + 2))
def test_shards_cover_every_contract_exactly_once(n):
    sh = cs.shards(n)
    flat = [name for s in sh for name in s]
    assert len(sh) == n and sorted(flat) == sorted(tc.NAMES) and len(flat) == len(set(flat))
    loads = [sum(cs.cycles(x) for x in s) for s in sh]
    # largest-first greedy: no shard is more than the mean plus the largest contract
    assert max(loads) <= sum(loads) / n + max(cs.cycles(x) for x in tc.NAMES)


def test_selected():
    assert cs.selected(None) == list(tc.NAMES) and cs.selected("") == list(tc.NAMES)
    assert cs.selected("none") == []
    assert cs.selected("0/1") == list(cs.shards(1)[0])
    for bad in ("3/3", "-1/2", "1", "a/b"):
        with pytest.raises(ValueError):
            cs.selected(bad)


def test_the_cost_model_is_the_tests_traffic():
    """contract_shards counts the cycles of the traffic tb_engine's test makes: the test takes its waves from there."""
    src = TB.read_text()
    body = src[src.index("async def lockstep_compiled_contracts_against_the_physical_oracle"):]
    body = body[:body.index("\nasync def ") if "\nasync def " in body else len(body)]
    assert "cs.plan(name, words=refasm.program_words(0))" in body and "for bus in buses:" in body and "tc.traffic" not in body
    assert 'selected(os.environ.get("CONTRACT_SHARD"))' in body


# ------------------------------------------------------------------------------ Q-22: coverage and budget

@pytest.mark.parametrize("name", tc.NAMES)
def test_every_certain_answer_is_asked_for_five_times_within_the_budget(name):
    prog, buses, got = cs.plan(name)
    thin = {t: got.get(t, 0) for t in dt.targets(prog) if got.get(t, 0) < (dt.BAND if t[1] == "BAND" else dt.K)}
    assert not thin or name in cs.EXCEPTIONS, thin
    assert cs.cycles(name) <= cs.EXCEPTIONS.get(name, (cs.BUDGET, ""))[0]
    assert cs.edges(name) == cs.EDGES, "on 21 December every contract fitted with all its random edges"
    assert len(buses) in (2, 3) and all(len(b.edges) >= cs.EDGES for b in buses[:2])


def test_the_random_waves_are_the_ones_that_ran_before():
    """The directed wave is added; the two random ones are the same traffic, sample for sample."""
    for name in ("spi", "i2c_fast", "uart"):
        prog, buses, _ = cs.plan(name)
        for seed, bus in zip(cs.SEEDS, buses):
            assert bus.samples() == tc.traffic(random.Random(seed), tc.compiled(name), cs.EDGES).samples()


def test_the_gap_the_directed_wave_closes_is_real():
    """Without it, most contracts miss K for some rule (10 of 17 when a review found it on 21 December; one more
    since `promised` allows for a loss right after the event)."""
    short = set()
    for name in tc.NAMES:
        prog, buses, _ = cs.plan(name)
        got = {}
        for b in buses[:2]:
            for k, n in dt.count(prog, b).items():
                got[k] = got.get(k, 0) + n
        if any(got.get(t, 0) < dt.K for t in dt.targets(prog) if t[1] != "BAND"):
            short.add(name)
    assert len(short) >= 10 and {"spi", "i2c_fast", "smbus"} <= short, short


def test_there_are_enough_shards():
    n, _ = ci_shards()
    loads = [sum(cs.cycles(x) for x in s) for s in cs.shards(n)]
    need = -(-sum(loads) // cs.BUDGET)
    assert n >= need, f"set the matrix in engine.yaml to {need} shards"
    assert max(loads) <= cs.BUDGET, loads


def test_a_contract_over_the_budget_loses_random_edges_only(monkeypatch):
    monkeypatch.setattr(cs, "BUDGET", 85_000)
    cs.edges.cache_clear()
    try:
        n = cs.edges("usb_ls")
        assert 0 < n < cs.EDGES
        prog, buses, got = cs.plan("usb_ls")
        assert len(buses) == 3 and all(got.get(t, 0) >= dt.K for t in dt.targets(prog) if t[1] != "BAND")
        monkeypatch.setattr(cs, "BUDGET", 100)
        cs.edges.cache_clear()
        with pytest.raises(ValueError, match="EXCEPTIONS"):
            cs.edges("usb_ls")
    finally:
        cs.edges.cache_clear()
        cs.cycles.cache_clear()
