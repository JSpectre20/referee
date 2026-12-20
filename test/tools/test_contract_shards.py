# SPDX-License-Identifier: Apache-2.0
"""The compiled-contracts lockstep test runs in CI shards (contract_shards.py): every contract in
contracts/ must be in exactly one shard that CI runs, today and after any contract is added, and the
main lockstep job must leave the contracts to the shards (it runs them all otherwise, too slowly)."""

import re
from pathlib import Path

import pytest
import yaml

import contract_shards as cs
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
    """contract_shards counts the cycles of the traffic tb_engine's test makes: same seeds, same edges."""
    src = TB.read_text()
    body = src[src.index("async def lockstep_compiled_contracts_against_the_physical_oracle"):]
    body = body[:body.index("\nasync def ") if "\nasync def " in body else len(body)]
    seeds = re.search(r"for seed in \(([^)]*)\)", body).group(1)
    assert tuple(int(s) for s in seeds.split(",") if s.strip()) == cs.SEEDS
    assert f"tc.traffic(rng, prog, {cs.EDGES})" in body
    assert 'selected(os.environ.get("CONTRACT_SHARD"))' in body
