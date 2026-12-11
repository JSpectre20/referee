"""The held-out draw script (heldout/draw.py) and its sealed pool (heldout/pool.json)."""

import hashlib
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("draw", ROOT / "heldout" / "draw.py")
draw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(draw)

# A real quicknet beacon (round 34732154, 11 Dec 2026), to check the
# randomness = SHA-256(signature) relation on genuine data.
REAL_ROUND = 34732154
REAL_RANDOMNESS = "873f3c88e965fe097314987a700aa16bb46a5834f7ea42b42c24316ce3247988"
REAL_SIGNATURE = ("a18f7e5735a0cb05db562cd90348001538e50a5468dddcb990d976620bdd436c"
                  "a5d1c64388740d1ea0e310911d5e9dff")


def test_pool_shape():
    pool, _ = draw.load_pool()
    ps = pool["protocols"]
    ids = [p["id"] for p in ps]
    assert len(ps) == 24 and len(set(ids)) == 24
    for p in ps:
        assert 1 <= len(p["wires"]) <= 4, p["id"]
        assert p["document"] and p["rules"], p["id"]
    assert pool["draw"]["count"] == 8


def test_draw_round_is_5_january_2027_midnight_utc():
    pool, _ = draw.load_pool()
    d = pool["draw"]
    assert draw.round_time(d, d["round"]) == 1799107200  # 2027-01-05T00:00:00Z
    assert draw.round_time(d, REAL_ROUND) <= 1797000000  # the sample round is from 11 Dec


def test_real_beacon_randomness_is_sha256_of_signature():
    assert hashlib.sha256(bytes.fromhex(REAL_SIGNATURE)).hexdigest() == REAL_RANDOMNESS


def test_draw_is_deterministic_and_draws_8_distinct():
    pool, _ = draw.load_pool()
    ids = [p["id"] for p in pool["protocols"]]
    a, ranked = draw.draw(REAL_RANDOMNESS, ids, 8)
    b, _ = draw.draw(REAL_RANDOMNESS, list(reversed(ids)), 8)
    assert a == b and len(set(a)) == 8 and sorted(ranked) == sorted(ids)


def test_draw_depends_on_the_randomness():
    pool, _ = draw.load_pool()
    ids = [p["id"] for p in pool["protocols"]]
    seen = {tuple(draw.draw(hashlib.sha256(bytes([k])).hexdigest(), ids, 8)[0]) for k in range(20)}
    assert len(seen) > 15


def test_offline_cli_checks_the_signature(capsys):
    draw.main(["--randomness", REAL_RANDOMNESS, "--signature", REAL_SIGNATURE])
    out = capsys.readouterr().out
    assert "randomness = SHA-256(signature): OK" in out and out.count("\n  ") == 8
