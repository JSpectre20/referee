"""The draw-day kit (tools/heldout_kit.py), rehearsed on a DUMMY pool and a past drand round.

The archive in heldout_rehearsal/ was fetched from the four public relays for
quicknet round 1000000 (27 Sep 2023); the pool there is a dummy. Nothing here
draws from the sealed pool.
"""

import datetime as dt
import hashlib
import importlib.util
import json
import random
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
REH = Path(__file__).resolve().parent / "heldout_rehearsal"
ARCH = REH / "archive-round1000000"
DUMMY = str(REH / "pool.json")

spec = importlib.util.spec_from_file_location("heldout_kit", ROOT / "tools" / "heldout_kit.py")
kit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kit)

needs_bls = pytest.importorskip  # BLS checks need py_ecc (test/requirements.txt)


def copy_archive(tmp_path):
    dst = tmp_path / "arch"
    shutil.copytree(ARCH, dst)
    (dst / "draw.json").unlink(missing_ok=True)
    return dst


def rewrite(arch, fn, change):
    """Change one archived reply AND its manifest hash (a consistent forgery)."""
    p = arch / fn
    p.write_bytes(change(p.read_bytes()))
    m = json.loads((arch / "manifest.json").read_text())
    m["files"][fn] = hashlib.sha256(p.read_bytes()).hexdigest()
    (arch / "manifest.json").write_text(json.dumps(m))


def flip_hex(field):
    def f(raw):
        d = json.loads(raw)
        v = d[field]
        d[field] = v[:-1] + ("0" if v[-1] != "0" else "1")
        return json.dumps(d).encode()
    return f


def test_sealed_pool_hash():
    assert hashlib.sha256((ROOT / "heldout" / "pool.json").read_bytes()).hexdigest() == kit.SEALED_POOL_SHA256


def test_sealed_files_are_unchanged():
    try:
        kit.git("rev-parse", "--verify", "-q", "heldout-seal-2026-12-11^{commit}")
    except Exception:
        pytest.skip("the seal tag is not in this clone (CI checks out without tags)")
    assert kit.main(["seal"]) == 0


def test_dummy_pool_is_not_the_sealed_one():
    assert not kit.is_real_pool(DUMMY)
    assert json.loads(Path(DUMMY).read_text())["title"].startswith("REHEARSAL ONLY")


def test_chain_info_hashes_to_the_sealed_chain_hash():
    info = json.loads((ARCH / "info-api_drand_sh.json").read_bytes())
    sealed = json.loads((ROOT / "heldout" / "pool.json").read_bytes())["draw"]["chain_hash"]
    assert kit.chain_hash_of(info) == sealed == info["hash"]


def test_rehearsal_archive_verifies(capsys):
    needs_bls("py_ecc")
    assert kit.main(["verify", str(ARCH), "--pool", DUMMY]) == 0
    out = capsys.readouterr().out
    assert "BLS signature of round 1000000 under the chain's key: valid" in out and "0 problems" in out


@pytest.mark.parametrize("fn,change,expect", [
    ("round-api_drand_sh.json", flip_hex("signature"), "BLS signature does not verify"),
    ("round-api2_drand_sh.json", flip_hex("randomness"), "the relays returned different rounds"),
    ("info-api3_drand_sh.json", flip_hex("public_key"), "the relays returned different chain info"),
])
def test_forged_replies_are_caught(tmp_path, capsys, fn, change, expect):
    needs_bls("py_ecc")
    arch = copy_archive(tmp_path)
    rewrite(arch, fn, change)
    assert kit.main(["verify", str(arch), "--pool", DUMMY]) == 1
    assert expect in capsys.readouterr().out


def test_forgery_on_every_relay_is_still_caught(tmp_path, capsys):
    """All relays agree on a wrong signature: the BLS check and the SHA-256 relation catch it."""
    needs_bls("py_ecc")
    arch = copy_archive(tmp_path)
    for fn in [f for f in json.loads((arch / "manifest.json").read_text())["files"] if f.startswith("round-")]:
        rewrite(arch, fn, flip_hex("signature"))
    assert kit.main(["verify", str(arch), "--pool", DUMMY]) == 1
    out = capsys.readouterr().out
    assert "BLS signature does not verify" in out and "randomness is not SHA-256(signature)" in out


def test_a_file_changed_without_its_manifest_is_caught(tmp_path, capsys):
    needs_bls("py_ecc")
    arch = copy_archive(tmp_path)
    (arch / "round-api3_drand_sh.json").write_bytes(b'{"round": 1000000}')
    assert kit.main(["verify", str(arch), "--pool", DUMMY]) in (1, 2)


def test_draw_rehearsal_both_implementations_agree(tmp_path, capsys):
    needs_bls("py_ecc")
    arch = copy_archive(tmp_path)
    assert kit.main(["draw", str(arch), "--pool", DUMMY]) == 0
    d = json.loads((arch / "draw.json").read_text())
    assert d["both_implementations_agree"] and len(d["drawn"]) == 3 and len(d["ranking"]) == 10


def test_the_sealed_pool_is_never_drawn_with_a_rehearsal_round(tmp_path, capsys):
    needs_bls("py_ecc")
    arch = copy_archive(tmp_path)
    assert kit.main(["draw", str(arch)]) == 2  # the archive belongs to the dummy pool: refused


def test_the_two_rankings_agree_on_random_inputs():
    rng = random.Random(7)
    for _ in range(200):
        ids = [f"p{rng.randrange(10**6)}-{k}" for k in range(rng.randrange(2, 30))]
        r = "".join(rng.choice("0123456789abcdef") for _ in range(64))
        drawn, ranked = kit.rank_sealed_script(r, ids, 3)
        assert ranked == kit.rank_independent(r, ids) and drawn == ranked[:3]


def test_the_real_round_is_refused_before_it_is_published(tmp_path, capsys):
    pool = json.loads((ROOT / "heldout" / "pool.json").read_bytes())["draw"]
    publish = pool["genesis_time"] + (pool["round"] - 1) * pool["period_s"]
    if dt.datetime.now(dt.timezone.utc).timestamp() >= publish:
        pytest.skip("the draw round is published: this check only applies before it")
    assert kit.main(["beacon", "--out", str(tmp_path / "a")]) == 2
    assert "not yet" in capsys.readouterr().out


def test_results_file_has_a_row_per_rule_and_is_never_overwritten(tmp_path):
    assert kit.main(["results", "dummy-c", "--out", str(tmp_path), "--pool", DUMMY]) == 0
    text = (tmp_path / "dummy-c.md").read_text()
    assert all(f"| rule {k} of dummy c |" in text for k in (1, 2, 3))
    assert kit.main(["results", "dummy-c", "--out", str(tmp_path), "--pool", DUMMY]) == 2
    assert kit.main(["results", "nope", "--out", str(tmp_path), "--pool", DUMMY]) == 2


def test_attempt_log_appends_timed_entries(tmp_path):
    f = tmp_path / "attempts.jsonl"
    assert kit.main(["log", "start", "dummy-a", "--file", str(f)]) == 0
    assert kit.main(["log", "fix", "dummy-a", "--file", str(f), "--note", "wrong edge"]) == 0
    assert kit.main(["log", "guess", "dummy-a", "--file", str(f)]) == 2
    rows = [json.loads(x) for x in f.read_text().splitlines()]
    assert [r["event"] for r in rows] == ["start", "fix"] and rows[1]["note"] == "wrong edge"
    assert all(len(r["commit"]) == 40 and r["utc"].endswith("Z") for r in rows)


def test_a_signature_outside_the_prime_order_subgroup_is_refused(tmp_path, capsys):
    """A point of small order added to the genuine signature keeps the pairing equation true but changes the
    signature's bytes, so the randomness and the draw: the subgroup check must refuse it."""
    needs_bls("py_ecc")
    from py_ecc.bls.point_compression import compress_G1, decompress_G1
    from py_ecc.optimized_bls12_381 import FQ, add, curve_order, field_modulus, is_inf, multiply
    arch = copy_archive(tmp_path)
    rounds = [f for f in json.loads((arch / "manifest.json").read_text())["files"] if f.startswith("round-")]
    sig = json.loads((arch / rounds[0]).read_bytes())["signature"]
    x = 5
    while True:  # a curve point outside the subgroup, then its part of small order
        rhs = (x ** 3 + 4) % field_modulus
        y = pow(rhs, (field_modulus + 1) // 4, field_modulus)
        if y * y % field_modulus == rhs:
            t = multiply((FQ(x), FQ(y), FQ(1)), curve_order)
            if not is_inf(t):
                break
        x += 1
    forged = compress_G1(add(decompress_G1(int(sig, 16)), t)).to_bytes(48, "big").hex()
    rnd = hashlib.sha256(bytes.fromhex(forged)).hexdigest()

    def put(raw):
        d = json.loads(raw)
        d.update(signature=forged, randomness=rnd)
        return json.dumps(d).encode()
    for fn in rounds:
        rewrite(arch, fn, put)
    assert kit.main(["verify", str(arch), "--pool", DUMMY]) == 1
    assert "BLS signature does not verify" in capsys.readouterr().out


def test_a_relay_that_answers_an_error_is_kept_but_not_used(tmp_path, capsys):
    needs_bls("py_ecc")
    arch = copy_archive(tmp_path)
    fn = "round-api2_drand_sh.json"
    (arch / fn).write_bytes(b"<html>503 Service Unavailable</html>")
    m = json.loads((arch / "manifest.json").read_text())
    m["files"][fn] = hashlib.sha256((arch / fn).read_bytes()).hexdigest()
    for f in m["fetches"]:
        if f.get("file") == fn:
            f["http_status"] = 503
    (arch / "manifest.json").write_text(json.dumps(m))
    assert kit.main(["verify", str(arch), "--pool", DUMMY]) == 0
    assert f"note: {fn} is not an HTTP 200 reply (status 503)" in capsys.readouterr().out


def test_a_file_missing_from_the_fetch_log_is_caught(tmp_path, capsys):
    needs_bls("py_ecc")
    arch = copy_archive(tmp_path)
    m = json.loads((arch / "manifest.json").read_text())
    m["fetches"] = [f for f in m["fetches"] if f.get("file") != "round-api3_drand_sh.json"]
    (arch / "manifest.json").write_text(json.dumps(m))
    assert kit.main(["verify", str(arch), "--pool", DUMMY]) == 1
    assert "the manifest's file list and its fetch log differ" in capsys.readouterr().out


def test_results_keep_beyond_range_rules_and_sealed_notes(tmp_path):
    pool = json.loads(Path(DUMMY).read_text())
    pool["protocols"][0].update(beyond_range=["a rule longer than 273 us"], conversion="at a 20 kHz cycle",
                                note="an operating point fixed when sealed")
    path = tmp_path / "pool.json"
    path.write_text(json.dumps(pool))
    assert kit.main(["results", "dummy-a", "--out", str(tmp_path / "r"), "--pool", str(path)]) == 0
    text = (tmp_path / "r" / "dummy-a.md").read_text()
    assert "| a rule longer than 273 us | | | beyond range" in text
    assert "at a 20 kHz cycle" in text and "an operating point fixed when sealed" in text


def test_no_record_is_prepared_for_the_sealed_pool_before_the_draw(tmp_path, capsys):
    pool = json.loads((ROOT / "heldout" / "pool.json").read_bytes())["draw"]
    if dt.datetime.now(dt.timezone.utc).timestamp() >= pool["genesis_time"] + (pool["round"] - 1) * pool["period_s"]:
        pytest.skip("after the draw, records are prepared")
    assert kit.main(["results", "i2s", "--out", str(tmp_path)]) == 2
    assert not any(tmp_path.iterdir())


def mark_status(arch, fn, body, code):
    (arch / fn).write_bytes(body)
    m = json.loads((arch / "manifest.json").read_text())
    m["files"][fn] = hashlib.sha256(body).hexdigest()
    for f in m["fetches"]:
        if f.get("file") == fn:
            f["http_status"] = code
    (arch / "manifest.json").write_text(json.dumps(m))


def first_round_file(arch):
    return next(f for f in json.loads((arch / "manifest.json").read_text())["files"] if f.startswith("round-"))


def test_the_draw_uses_the_checked_reply_when_the_first_relay_sent_an_error_page(tmp_path, capsys):
    needs_bls("py_ecc")
    arch = copy_archive(tmp_path)
    mark_status(arch, first_round_file(arch), b"<html>503</html>", 503)
    assert kit.main(["draw", str(arch), "--pool", DUMMY]) == 0
    d = json.loads((arch / "draw.json").read_text())
    genuine = json.loads((ARCH / "round-api3_drand_sh.json").read_bytes())["randomness"]
    assert d["randomness"] == genuine


def test_a_non_200_reply_carrying_another_round_fails_and_never_reaches_the_draw(tmp_path, capsys):
    needs_bls("py_ecc")
    arch = copy_archive(tmp_path)
    fake = json.dumps({"round": 1000000, "randomness": "ff" * 32, "signature": "aa" * 48}).encode()
    mark_status(arch, first_round_file(arch), fake, 500)
    assert kit.main(["verify", str(arch), "--pool", DUMMY]) == 1
    assert kit.main(["draw", str(arch), "--pool", DUMMY]) == 2 and not (arch / "draw.json").exists()
    assert "carries a different round" in capsys.readouterr().out


def test_a_reply_file_left_out_of_the_manifest_is_caught(tmp_path, capsys):
    needs_bls("py_ecc")
    arch = copy_archive(tmp_path)
    fn = "round-api_drand_sh.json"
    m = json.loads((arch / "manifest.json").read_text())
    del m["files"][fn]
    m["fetches"] = [f for f in m["fetches"] if f.get("file") != fn]
    (arch / "manifest.json").write_text(json.dumps(m))
    assert kit.main(["verify", str(arch), "--pool", DUMMY]) == 1
    assert "the folder's reply files and the manifest's file list differ" in capsys.readouterr().out


def test_a_copy_of_the_sealed_pool_elsewhere_is_still_the_sealed_pool(tmp_path):
    copy = tmp_path / "elsewhere.json"
    copy.write_bytes((ROOT / "heldout" / "pool.json").read_bytes())
    assert kit.is_real_pool(str(copy)) and not kit.is_real_pool(DUMMY)
