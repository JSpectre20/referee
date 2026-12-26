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


def test_the_rtl_coverage_check_waives_one_rule_and_outcome_at_a_time():
    """tb_engine honours contract_shards.EXCEPTIONS by (contract, rule, outcome), as shortfalls() does: an entry can never
    waive a whole contract, and an entry without a reason waives nothing."""
    src = TB.read_text()
    body = src[src.index("async def lockstep_compiled_contracts_against_the_physical_oracle"):]
    body = body[:body.index("\nasync def ") if "\nasync def " in body else len(body)]
    assert "in cs.EXCEPTIONS," not in body and "or name in cs.EXCEPTIONS" not in body
    assert "c == name and why.strip()" in body and "t not in waived" in body and '(r.name, "CANT") not in waived' in body
    assert "assert not thin and not silent" in body


# ------------------------------------------------------------------------------ Q-22: coverage and budget

ORIGINAL = {
    "can_500k", "dht22", "dht22_response", "dht22_turnaround", "i2c_fast", "i2c_standard",
    "onewire", "onewire_presence", "ps2", "ps2_host", "sent", "smbus", "spi", "uart",
    "usb_ls", "usb_ls_eop", "ws2812",
}


def test_original_random_coverage_is_preserved():
    assert ORIGINAL <= set(tc.NAMES)
    for name in ORIGINAL:
        assert cs.edges(name) == 300, name


def test_exceptions_are_specific_and_explained():
    for name, (limit, reason) in cs.BUDGET_OVERRIDES.items():
        assert name in tc.NAMES and limit > cs.BUDGET and reason.strip()
    for (name, rule, answer), reason in cs.EXCEPTIONS.items():
        assert name in tc.NAMES and reason.strip()
        prog = tc.compiled(name)
        assert (rule, answer) in dt.targets(prog) or (answer == "CANT" and rule in prog.idx)


def test_a_single_waiver_does_not_hide_another_shortfall(monkeypatch):
    required = {("a", "PASS"): 5, ("a", "VIOL"): 5, ("a", "CANT"): 1, ("b", "PASS"): 5}
    monkeypatch.setitem(cs.BUDGET_OVERRIDES, "demo", (2_000_000, "slow"))
    assert len(cs.shortfalls("demo", {}, required)) == 4
    monkeypatch.setitem(cs.EXCEPTIONS, ("demo", "a", "PASS"), "specific reason")
    assert set(cs.shortfalls("demo", {}, required)) == set(required) - {("a", "PASS")}
    assert len(cs.shortfalls("other", {}, required)) == 4


def check_plan(name):
    prog, buses, got = cs.plan(name)
    required = {t: dt.BAND if t[1] == "BAND" else dt.K for t in dt.targets(prog)}
    thin = cs.shortfalls(name, got, required)
    assert not thin, thin
    assert cs.cycles(name) <= cs.budget(name)
    assert 0 < cs.edges(name) <= cs.EDGES
    assert len(buses) in (2, 3) and all(len(b.edges) >= cs.edges(name) for b in buses[:2])


@pytest.mark.parametrize("name", tc.NAMES)
def test_every_certain_answer_is_asked_for_five_times_within_the_budget(name):
    check_plan(name)


def test_one_cycle_over_budget_does_not_require_all_300_edges(monkeypatch):
    name = "onewire_presence"
    limit = cs.cycles(name) - 1
    monkeypatch.setattr(cs, "BUDGET", limit)
    cs.edges.cache_clear()
    cs.cycles.cache_clear()
    try:
        check_plan(name)
        assert 0 < cs.edges(name) < 300
    finally:
        cs.edges.cache_clear()
        cs.cycles.cache_clear()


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
    # A contract larger than a normal shard needs a justified budget override
    # and a shard to itself. It grants no extra room to any other contract.
    loads = [sum(min(cs.cycles(x), cs.BUDGET) for x in s) for s in cs.shards(n)]
    need = -(-sum(loads) // cs.BUDGET)
    assert n >= need, f"set the matrix in engine.yaml to {need} shards"
    assert max(loads) <= cs.BUDGET, loads


def test_a_contract_over_the_budget_loses_random_edges_only(monkeypatch):
    monkeypatch.setattr(cs, "BUDGET", 85_000)
    cs.edges.cache_clear()
    try:
        n = cs.edges("usb_ls")
        assert 0 < n < cs.EDGES
        cs.cycles.cache_clear()
        check_plan("usb_ls")
        prog, buses, got = cs.plan("usb_ls")
        assert len(buses) == 3 and all(got.get(t, 0) >= dt.K for t in dt.targets(prog) if t[1] != "BAND")
        monkeypatch.setattr(cs, "BUDGET", 100)
        cs.edges.cache_clear()
        with pytest.raises(ValueError, match="BUDGET_OVERRIDES"):
            cs.edges("usb_ls")
    finally:
        cs.edges.cache_clear()
        cs.cycles.cache_clear()


@pytest.mark.parametrize("name", tc.NAMES)
def test_every_rule_says_cant_tell_on_the_model(name):
    """The RTL lockstep (lockstep_compiled_contracts_against_the_physical_oracle) wants a CAN'T TELL from every rule on
    the planned waves, unless an exception waives it. The same on the reference model, in seconds, so a rule whose
    uncertain zone the planner never reaches is caught here and not only in a CI shard (23 Dec: qspi tSLCH)."""
    prog, buses, _ = cs.plan(name)
    unsure = set()
    for bus in buses:
        got = tc.run(prog, bus, bus.samples())
        got = got[0] if isinstance(got, tuple) else got
        unsure |= {v[0] for v in got if v[2] == "CANT"}
    waived = {r for (c, r, a), why in cs.EXCEPTIONS.items() if c == name and a == "CANT" and why.strip()}
    silent = [r.name for r in prog.rules if prog.idx[r.name] not in unsure and r.name not in waived]
    assert not silent, f"{name}: no CAN'T TELL for {silent}"
