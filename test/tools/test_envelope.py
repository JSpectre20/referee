# SPDX-License-Identifier: Apache-2.0
"""Operating envelopes against the compiler, physical bus oracle and actual model counters."""

import json
import random
import sys
from pathlib import Path

import pytest

import test_contract as tc

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import envelope as env  # noqa: E402
import refasm  # noqa: E402

RESULTS = ROOT / "docs" / "results"
WORDS = refasm.program_words(0)


def source(name):
    return (ROOT / "contracts" / f"{name}.yaml").read_text()


def rule(report, name):
    return next(r for r in report["rules"] if r["rule"] == name)


@pytest.fixture(scope="module")
def catalog():
    return env.catalog()


def test_catalog_is_reproducible(catalog):
    assert sorted(catalog) == sorted(tc.NAMES)
    assert json.loads((RESULTS / "envelope.json").read_text()) == catalog


def test_documented_table(catalog):
    doc = (RESULTS / "envelope.md").read_text()
    for name, c in catalog.items():
        active = [r for r in c["rules"] if r["judged"]]
        columns = [name, len(c["rules"]), sum(r["pass_ns"] is not None for r in active),
                   sum(r["violation_ns"] is not None for r in active), sum(r["can_violate"] for r in active),
                   c["words"], c["bounds_used"], c["event_cycles"], c["three_event_cycles"]]
        assert "| " + " | ".join(map(str, columns)) + " |" in doc.splitlines()


def check_certificate(report, cert):
    for key, expected in cert.items():
        if key != "rules":
            assert report[key] == expected
    for r, expected in zip(report["rules"], cert["rules"], strict=True):
        assert {k: r[k] for k in expected} == expected
    assert report["guard_cycles"] == 2
    assert report["min_pad_ns"] == 75
    assert report["stale_cycles"] == 16384 and report["stale_lower_cycles"] == 8192
    assert report["condition_age_cycles"] == 8184
    assert report["free_words"] == {str(s): s - cert["words"] for s in (512, 112)}
    assert report["three_event_cycles"] == 2 * max(cert["cycles_per_event"].values())


@pytest.mark.parametrize("name", tc.NAMES)
def test_physical_oracle(name, catalog):
    p = tc.compiled(name, words=WORDS)
    report = catalog[name]
    check_certificate(report, p.cert)
    # The oracle sees real spec crossings. The model only gets sampled pads.
    # Match actual edge identity, even for nearby events of the same kind.
    bus, facts, verdicts, _ = tc.trial(p, 713, n=48, level=5)
    assert tc.wrong(p, facts, verdicts) == []
    actual = {(b, id(e), id(x), id(y), v) for b, _, v, _, (events, x, y) in verdicts for e in events}
    promised = tc.promised(p, bus, facts)
    assert promised, name
    for fact, want in promised:
        r = rule(report, fact["r"].name)
        lo, hi = r["pass_ns" if want == "PASS" else "violation_ns"]
        ns = fact["S"] * 1e9
        assert lo <= ns and (hi is None or ns <= hi)
        assert (r["bound"], id(fact["e"]), id(fact["x"]), id(fact["y"]), want) in actual


def burst(p, span, overload):
    # Use clean, fast edges with zero skew. Sample spacing then equals the
    # chosen clock spacing, including a close pair in each sliding triple.
    bus = tc.Bus(random.Random(37), p, level=5)
    ln = next(line for line in bus.lines if all((line, d) in p.armed for d in ("rise", "fall")))
    bus.skew = 0
    for edges in bus.T.values():
        edges.update(rise=0, fall=0)
    if ln in p.qualified:
        other, level = p.qualified[ln]
        if not level:
            bus.edge(100 * bus.period, other)
    t = 500
    for i in range(80):
        bus.edge(t * bus.period, ln)
        t += 6 if overload or i % 2 == 0 else span - 6
    # Give the queue time to drain and check fresh events after overload.
    for _ in range(8):
        t += max(4 * span, 500)
        bus.edge(t * bus.period, ln)
    wave = bus.samples()
    marks = [e["smp"] for e in bus.edges if e["line"] == ln]
    assert min(z - x for x, z in zip(marks, marks[2:])) == (12 if overload else span)
    verdicts, lost = tc.run(p, bus, wave)
    assert not tc.wrong(p, tc.oracle(p, bus), verdicts)
    assert any(v != "CANT" and c >= marks[-8] for _, _, v, c, _ in verdicts)
    return lost


@pytest.mark.parametrize("name", tc.NAMES)
def test_burst_and_recovery(name, catalog):
    p = tc.compiled(name, words=WORDS)
    span = catalog[name]["three_event_cycles"]
    assert burst(p, span, False) == 0
    assert burst(p, span, True) > 0


def test_spi_boundaries_and_asymmetry(catalog):
    c = catalog["spi"]
    assert (c["words"], c["bounds_used"], c["event_cycles"]) == (52, 9, 25)
    assert c["speed"] == [dict(line="SCK", limit_ns=500, needs_ns=666.7, keeps_up=False)]
    hi = rule(c, "tCH")
    assert hi["pass_ns"] == [339.4, None]
    assert hi["violation_ns"] == [121.7, 161.1]
    assert hi["unpromised_ns"] == [[None, 121.7], [161.1, 339.4]]
    assert hi["while_levels"] == ["CS low"] and hi["clear_ns"] == 78.7
    assert not rule(c, "tSU")["can_violate"]
    assert "VIOLATION impossible" in env.render(c)
    fast = catalog["i2c_fast"]
    high = rule(fast, "tHIGH")
    assert high["can_violate"] and high["violation_ns"] is None
    assert high["unpromised_ns"] == [[None, 906.1], [136152.4, None]]
    assert "VIOLATION possible, never guaranteed" in env.render(fast)
    assert high["needs"] and high["when"]


def test_recompile_bus_and_separate_passes():
    cases = env.scenarios(source("spi"), clock_ppm=0, skew_ns=0, edge_ns=1, split=True)
    orig = cases["original"]
    assert orig["bus"]["ppm"] == 100
    changed = tc.compiled("spi", edit=lambda s: s.replace("ppm: 100", "ppm: 0")
                          .replace("skew: 5ns", "skew: 0ns").replace("scope 5ns", "scope 1ns"))
    check_certificate(cases["modified"], changed.cert)
    for r in orig["rules"]:
        single = cases["separate pass: " + r["rule"]]
        assert len(single["rules"]) == 1
        assert single["lines"] == orig["lines"]
        assert single["rules"][0]["when"] == r["when"]
    alone = cases["separate pass: tCH"]
    assert (alone["words"], alone["event_cycles"]) == (15, 14)
    assert rule(alone, "tCH")["pass_ns"] == [319.8, None]
    assert rule(alone, "tCH")["violation_ns"] == [116.7, 179.9]
    original_pass = env.scenarios(source("spi"), split=True)["separate pass: tCH"]
    assert (original_pass["words"], original_pass["event_cycles"]) == (15, 14)
    assert rule(original_pass, "tCH")["pass_ns"] == [339.4, None]


def test_bit_rate_is_a_new_contract():
    cases = env.scenarios(source("uart"), bit_rate=57600)
    slower = tc.compiled("uart", edit=lambda s: s.replace("1s/115200", "1s/57600"))
    check_certificate(cases["modified"], slower.cert)
    assert rule(cases["modified"], "run_min")["pass_ns"] == [17150.1, None]
    with pytest.raises(tc.C.ContractError, match="condition's limit"):
        env.scenarios(source("uart"), bit_rate=9600)
    with pytest.raises(tc.C.ContractError, match="BIT constant"):
        env.scenarios(source("spi"), bit_rate=9600)


def test_refusals_do_not_turn_into_uncertainty():
    p = tc.build("{from: A rise, to: A rise, min: 1us}",
                 "{from: A fall, to: A rise, max: 300us}",
                 "{from: A rise, to: A any, min: 100ns}",
                 "{from: A any, to: B fall, at: A rise, max: 50ns}")
    report = env.envelope(p)
    assert "event_cycles" not in report and "halts" in env.render(report)
    assert all(not r["judged"] and "unpromised_ns" not in r for r in report["rules"])
    assert rule(report, "r1")["beyond_range"]
    for message in ["overwritten", "beyond_range", "that very edge", "name the direction"]:
        assert message in env.render(report)


def test_split_can_rescue_an_over_budget_table():
    text = tc.BASE + "".join(f"  r{i}: {{from: A rise, to: A fall, min: {i + 1}us}}\n" for i in range(17))
    reports = env.scenarios(text, split=True)
    assert "16 bounds" in reports.pop("original")["compile_error"]
    assert len(reports) == 17
    assert all(report["bounds_used"] == 1 for report in reports.values())


@pytest.mark.parametrize("options,pass_from,violation", [
    (dict(clock_ppm=5000), 342.1, [122.3, 159.2]),
    (dict(skew_ns=2.5), 333.8, [119.2, 165.7]),
    (dict(edge_ns=10), 350.9, [121.7, 149.1]),
])
def test_one_bus_change_at_a_time(options, pass_from, violation):
    scenarios = env.scenarios(source("spi"), **options)
    r = rule(scenarios["modified"], "tCH")
    assert r["pass_ns"] == [pass_from, None]
    assert r["violation_ns"] == violation


def test_cli(capsys):
    path = str(ROOT / "contracts" / "spi.yaml")
    env.main([path, "--clock-ppm", "0", "--skew-ns", "0", "--edge-ns", "1.0", "--json"])
    c = json.loads(capsys.readouterr().out)["modified"]
    assert rule(c, "tCH")["pass_ns"] == [319.8, None]
    for args in [["--skew-ns", "-1"], ["--clock-ppm", "1000000"], ["--edge-ns", "nan"],
                 ["--bit-rate", "0"], ["--catalog"]]:
        with pytest.raises(SystemExit) as e:
            env.main([path, *args])
        assert e.value.code == 2
