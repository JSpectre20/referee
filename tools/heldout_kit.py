#!/usr/bin/env python3
"""Draw-day kit for the sealed held-out round (heldout/README.md).

Everything here lives outside heldout/, so the sealed files stay byte-identical
to tag heldout-seal-2026-12-11. The procedure is in docs/heldout-procedure.md.

    heldout_kit.py seal                         the sealed files are unchanged
    heldout_kit.py beacon --out DIR [--pool P]  fetch the pool's drand round from every
                                                relay, keep the raw replies, verify them
    heldout_kit.py verify DIR [--pool P]        verify an archive again, offline
    heldout_kit.py draw DIR [--pool P]          rank the pool with the archived randomness
                                                (two independent implementations)
    heldout_kit.py results ID --out DIR [--pool P]   one results file per drawn protocol,
                                                a row for every rule named in the pool
    heldout_kit.py log EVENT ID --file F [--note TEXT]   append to the attempt log

What `verify` checks, each step needed by the next:
  1. every archived file has the SHA-256 the archive's manifest records;
  2. every relay returned the same chain info and the same round;
  3. the chain info hashes to the chain hash sealed in the pool (drand's chain
     hash: SHA-256 of period (uint32), genesis time (int64), public key, group
     hash and beacon id), so the public key is the sealed chain's key;
  4. the round's BLS signature verifies against that key (scheme
     bls-unchained-g1-rfc9380: the message is SHA-256 of the round number as 8
     big-endian bytes, the signature a G1 point; both points must be in the
     prime-order subgroup); needs py_ecc;
  5. the randomness is SHA-256 of the signature.
`draw` refuses the real pool unless the archive holds the pool's own round: a
rehearsal uses a dummy pool, never the sealed one.
"""

import argparse
import datetime as dt
import hashlib
import importlib.util
import json
import struct
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POOL = ROOT / "heldout" / "pool.json"
SEAL_TAG = "heldout-seal-2026-12-11"
SEALED_FILES = ["heldout/README.md", "heldout/draw.py", "heldout/pool.json"]
SEALED_POOL_SHA256 = "3e11e4d4c110d3d6ef1829d0e7c0ec2f5a7f2c5b02ca6039c81e726e69619db1"  # in the seal tag's message
RELAYS = ["https://api.drand.sh", "https://api2.drand.sh", "https://api3.drand.sh",
          "https://drand.cloudflare.com"]
SCHEME = "bls-unchained-g1-rfc9380"
DST_G1 = b"BLS_SIG_BLS12381G1_XMD:SHA-256_SSWU_RO_NUL_"
UA = {"User-Agent": "referee-heldout-kit/1"}


class KitError(Exception):
    pass


def sha256(b):
    return hashlib.sha256(b).hexdigest()


def utc_now():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def load_pool(path):
    data = Path(path).read_bytes()
    return json.loads(data), sha256(data)


def is_real_pool(path):
    return Path(path).resolve() == POOL.resolve() or sha256(Path(path).read_bytes()) == SEALED_POOL_SHA256


# ------------------------------------------------------------------ seal

def git(*args):
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, check=True).stdout


def cmd_seal(_args):
    try:
        tag_commit = git("rev-parse", "--verify", "-q", f"{SEAL_TAG}^{{commit}}").strip()
    except subprocess.CalledProcessError:
        raise KitError(f"tag {SEAL_TAG} is not in this clone: git fetch origin tag {SEAL_TAG}")
    bad = 0
    for f in SEALED_FILES:
        sealed = git("rev-parse", f"{tag_commit}:{f}").strip()
        here = git("hash-object", str(ROOT / f)).strip()
        state = "same" if here == sealed else "CHANGED"
        bad += state != "same"
        print(f"{here}  {state:7}  {f}")
    pool_hash = sha256(POOL.read_bytes())
    ok = pool_hash == SEALED_POOL_SHA256
    bad += not ok
    print(f"pool.json SHA-256 {pool_hash}: {'equals' if ok else 'DIFFERS FROM'} the sealed {SEALED_POOL_SHA256}")
    tracked = [f for f in git("ls-files", "heldout").split() if f not in SEALED_FILES]
    extra = [f for f in tracked if not f.startswith("heldout/results/")]
    for f in extra:
        print(f"{'-' * 40}  EXTRA    {f} (only heldout/results/ may be added)")
    bad += len(extra)
    print(f"seal tag {SEAL_TAG} = {tag_commit}; {bad} problems")
    return 1 if bad else 0


# ------------------------------------------------------------------ beacon archive

def get(url):
    """(status, raw bytes, Date header). A refusal (HTTP 425 'Too Early') is returned, not raised."""
    req = urllib.request.Request(url, headers=UA)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read(), r.headers.get("Date")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Date") if e.headers else None


def cmd_beacon(args):
    pool, pool_hash = load_pool(args.pool)
    d = pool["draw"]
    out = Path(args.out)
    rnd, chain = d["round"], d["chain_hash"]
    publish = d["genesis_time"] + (rnd - 1) * d["period_s"]
    if dt.datetime.now(dt.timezone.utc).timestamp() < publish:
        raise KitError(f"round {rnd} is published at {dt.datetime.fromtimestamp(publish, dt.timezone.utc).isoformat()}; not yet")
    if out.exists() and any(out.iterdir()):
        raise KitError(f"{out} is not empty: an archive is written once")
    relays = list(dict.fromkeys(r.rstrip("/") for r in args.relays))
    if any(not r.startswith("https://") for r in relays):
        raise KitError("relays are https:// URLs")
    out.mkdir(parents=True, exist_ok=True)
    log, files = [], {}
    for relay in relays:
        name = relay.split("//")[1].replace(".", "_")
        for kind, url in (("info", f"{relay}/{chain}/info"), ("round", f"{relay}/{chain}/public/{rnd}")):
            t0 = utc_now()
            try:
                status, raw, date = get(url)
            except OSError as e:
                log.append({"relay": relay, "kind": kind, "url": url, "fetched_utc": t0, "error": str(e)})
                continue
            fn = f"{kind}-{name}.json"
            (out / fn).write_bytes(raw)
            files[fn] = sha256(raw)
            log.append({"relay": relay, "kind": kind, "url": url, "fetched_utc": t0, "http_status": status,
                        "http_date": date, "file": fn, "sha256": files[fn]})
    manifest = {"pool_sha256": pool_hash, "round": rnd, "chain_hash": chain, "round_time_utc_from_pool":
                d.get("round_time_utc"), "archived_utc": utc_now(), "fetches": log, "files": files}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"archived {len(files)} replies from {len(relays)} relays in {out}")
    return cmd_verify(argparse.Namespace(dir=str(out), pool=args.pool))


# ------------------------------------------------------------------ verify

def chain_hash_of(info):
    """drand's chain hash of a chain info (as in drand's Info.Hash)."""
    h = hashlib.sha256()
    h.update(struct.pack(">I", int(info["period"])))
    h.update(struct.pack(">q", int(info["genesis_time"])))
    h.update(bytes.fromhex(info["public_key"]))
    h.update(bytes.fromhex(info["groupHash"]))
    beacon_id = (info.get("metadata") or {}).get("beaconID", "default")
    if beacon_id not in ("", "default"):
        h.update(beacon_id.encode())
    return h.hexdigest()


def bls_verify(rnd, sig_hex, pk_hex):
    """True / False for a bls-unchained-g1-rfc9380 beacon; raises KitError without py_ecc."""
    try:
        from py_ecc.bls.hash_to_curve import hash_to_G1
        from py_ecc.bls.point_compression import decompress_G1, decompress_G2
        from py_ecc.optimized_bls12_381 import G2, curve_order, is_inf, multiply, pairing
    except ImportError as e:
        raise KitError(f"py_ecc is needed to verify the BLS signature ({e}); pip install py_ecc") from e
    sig, pk = bytes.fromhex(sig_hex), bytes.fromhex(pk_hex)
    if len(sig) != 48 or len(pk) != 96:
        return False
    try:
        s = decompress_G1(int.from_bytes(sig, "big"))
        p = decompress_G2((int.from_bytes(pk[:48], "big"), int.from_bytes(pk[48:], "big")))
    except Exception:  # not a valid point encoding
        return False
    if is_inf(s) or is_inf(p):
        return False
    # py_ecc's decompression only checks that a point is on the curve. A point outside the prime-order
    # subgroup could carry a small-order part that leaves the pairing equation true but changes the
    # signature's bytes, hence the randomness: both points must be in the subgroup.
    if not (is_inf(multiply(s, curve_order)) and is_inf(multiply(p, curve_order))):
        return False
    h = hash_to_G1(hashlib.sha256(rnd.to_bytes(8, "big")).digest(), DST_G1, hashlib.sha256)
    return pairing(G2, s) == pairing(p, h)


def cmd_verify(args):
    problems, _beacon = check_archive(args.dir, args.pool)
    return 1 if problems else 0


def check_archive(dir_, pool_path):
    """-> (problems, the round reply that was checked). Prints what it checks."""
    args = argparse.Namespace(dir=dir_, pool=pool_path)
    pool, pool_hash = load_pool(args.pool)
    d = pool["draw"]
    arch = Path(args.dir)
    m = json.loads((arch / "manifest.json").read_text())
    problems = []
    if m["pool_sha256"] != pool_hash:
        problems.append(f"archive was made with pool {m['pool_sha256']}, not this pool {pool_hash}")
    if m["round"] != d["round"] or m["chain_hash"] != d["chain_hash"]:
        problems.append("archive round or chain differs from the pool's")
    for fn, h in m["files"].items():
        if sha256((arch / fn).read_bytes()) != h:
            problems.append(f"{fn}: SHA-256 differs from the manifest")
    on_disk = {f.name for f in arch.iterdir() if f.name.startswith(("info-", "round-"))}
    if on_disk != set(m["files"]):
        problems.append("the folder's reply files and the manifest's file list differ")
    status = {f["file"]: f.get("http_status") for f in m.get("fetches", []) if "file" in f}
    if set(status) != set(m["files"]):
        problems.append("the manifest's file list and its fetch log differ")
    ok = [fn for fn in m["files"] if status.get(fn) == 200]
    for fn in sorted(set(m["files"]) - set(ok)):
        print(f"note: {fn} is not an HTTP 200 reply (status {status.get(fn)}): kept, not used")
    for f in m.get("fetches", []):
        if "error" in f:
            print(f"note: {f['relay']} {f['kind']}: no reply ({f['error']})")
    infos = {fn: json.loads((arch / fn).read_bytes()) for fn in ok if fn.startswith("info-")}
    rounds = {fn: json.loads((arch / fn).read_bytes()) for fn in ok if fn.startswith("round-")}
    if not infos or not rounds:
        raise KitError("the archive holds no HTTP 200 chain info or no HTTP 200 round reply")
    if len(rounds) < 2:
        print(f"note: only {len(rounds)} relay answered the round: no cross-check between relays")
    if len({json.dumps(v, sort_keys=True) for v in infos.values()}) != 1:
        problems.append("the relays returned different chain info")
    canon = lambda r: (r.get("round"), r.get("randomness"), r.get("signature"))
    if len({canon(v) for v in rounds.values()}) != 1:
        problems.append("the relays returned different rounds")
    info, beacon = next(iter(infos.values())), next(iter(rounds.values()))
    print(f"relays: {len(infos)} chain infos, {len(rounds)} round replies, all equal: "
          f"{not any('relays returned' in p for p in problems)}")
    ch = chain_hash_of(info)
    print(f"chain info hashes to {ch}: {'the sealed chain' if ch == d['chain_hash'] else 'NOT the sealed chain'}")
    if ch != d["chain_hash"] or info.get("hash") != d["chain_hash"]:
        problems.append("chain info is not the sealed chain's")
    if info.get("schemeID") != SCHEME:
        problems.append(f"scheme {info.get('schemeID')}, expected {SCHEME}")
    if beacon.get("round") != d["round"]:
        problems.append(f"round reply is round {beacon.get('round')}, expected {d['round']}")
    ok_sig = bls_verify(d["round"], beacon["signature"], info["public_key"])
    print(f"BLS signature of round {d['round']} under the chain's key: {'valid' if ok_sig else 'INVALID'}")
    if not ok_sig:
        problems.append("BLS signature does not verify")
    for fn in sorted(set(m["files"]) - set(ok)):
        try:
            other = json.loads((arch / fn).read_bytes())
        except ValueError:
            continue  # an error page: nothing to compare
        if isinstance(other, dict) and fn.startswith("round-") and \
                any(k in other for k in ("signature", "randomness")) and canon(other) != canon(beacon):
            problems.append(f"{fn} (not HTTP 200) carries a different round")
    ok_r = sha256(bytes.fromhex(beacon["signature"])) == beacon["randomness"].lower()
    print(f"randomness = SHA-256(signature): {'yes' if ok_r else 'NO'}")
    if not ok_r:
        problems.append("randomness is not SHA-256(signature)")
    for p in problems:
        print("PROBLEM: " + p)
    print(f"randomness {beacon['randomness']}; {len(problems)} problems")
    return problems, beacon


# ------------------------------------------------------------------ draw

def rank_independent(randomness_hex, ids):
    """The sealed rule, written again here: ascending SHA-256(randomness bytes || id UTF-8)."""
    r = bytes.fromhex(randomness_hex)
    keyed = [(hashlib.sha256(r + i.encode("utf-8")).digest(), i) for i in ids]
    return [i for _, i in sorted(keyed)]


def rank_sealed_script(randomness_hex, ids, count):
    spec = importlib.util.spec_from_file_location("sealed_draw", ROOT / "heldout" / "draw.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.draw(randomness_hex, ids, count)


def cmd_draw(args):
    problems, beacon = check_archive(args.dir, args.pool)
    if problems:
        raise KitError("the archive does not verify: no draw")
    pool, pool_hash = load_pool(args.pool)
    d = pool["draw"]
    m = json.loads((Path(args.dir) / "manifest.json").read_text())
    if is_real_pool(args.pool) and m["round"] != d["round"]:
        raise KitError("the sealed pool is drawn only with its own round")
    ids = [p["id"] for p in pool["protocols"]]
    mine = rank_independent(beacon["randomness"], ids)
    drawn, ranked = rank_sealed_script(beacon["randomness"], ids, d["count"])
    if ranked != mine or drawn != mine[:d["count"]]:
        raise KitError("the two implementations of the rule disagree")
    names = {p["id"]: p.get("protocol", p["id"]) for p in pool["protocols"]}
    result = {"pool_sha256": pool_hash, "round": d["round"], "randomness": beacon["randomness"],
              "drawn": drawn, "ranking": ranked, "both_implementations_agree": True}
    out = Path(args.dir) / "draw.json"
    out.write_text(json.dumps(result, indent=2) + "\n")
    print("drawn (both implementations agree):")
    for n, i in enumerate(drawn, 1):
        print(f"  {n}. {i}: {names[i]}")
    print(f"written {out}")
    return 0


# ------------------------------------------------------------------ results and log

RESULT_COLUMNS = ["Rule (as sealed)", "Clause in the cited document", "Limit, with unit",
                  "Judged?", "Legal traffic", "Broken traffic", "Notes"]


def before_the_draw(pool_path):
    d = load_pool(pool_path)[0]["draw"]
    publish = d["genesis_time"] + (d["round"] - 1) * d["period_s"]
    return is_real_pool(pool_path) and dt.datetime.now(dt.timezone.utc).timestamp() < publish


def cmd_results(args):
    if before_the_draw(args.pool):
        raise KitError("no record is prepared for the sealed pool before the draw")
    pool, pool_hash = load_pool(args.pool)
    p = next((x for x in pool["protocols"] if x["id"] == args.id), None)
    if p is None:
        raise KitError(f"{args.id} is not in the pool")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    f = out / f"{args.id}.md"
    if f.exists():
        raise KitError(f"{f} exists; results are never overwritten")
    head = "| " + " | ".join(RESULT_COLUMNS) + " |\n|" + "---|" * len(RESULT_COLUMNS) + "\n"
    rows = "".join(f"| {r} | | | not yet | | | |\n" for r in p["rules"])
    rows += "".join(f"| {r} | | | beyond range (sealed as longer than 273 us) | | | |\n"
                    for r in p.get("beyond_range", []))
    extra = "".join(f"- {k.replace('_', ' ').capitalize()} (as sealed): {p[k]}\n"
                    for k in p if k not in ("id", "protocol", "document", "wires", "rules", "beyond_range"))
    f.write_text(
        f"# {p.get('protocol', p['id'])} (`{p['id']}`)\n\n"
        f"Drawn in the held-out round. Pool SHA-256 `{pool_hash}`.\n\n"
        f"- Document: {p.get('document', '')} (the revision current on the seal date)\n"
        f"- Wires: {', '.join(p.get('wires', []))}\n{extra}"
        f"- Frozen chip: tag `rtl-freeze` (`src/` tree `1b41e720374a9929832faa1735a3f59cc55235de`)\n"
        f"- Attempt log: `attempts.jsonl` (start, first result, every fix and rerun, with times)\n\n"
        f"## Rules\n\nOne row for every rule the sealed pool names. 'Judged?' is yes, no (with the reason) "
        f"or beyond range (longer than 273 us).\n\n{head}{rows}\n"
        f"## Programs and tests\n\n- Player program:\n- Referee program:\n- RTL test:\n- Engine lockstep:\n"
        f"- Independent decoder or oracle:\n- Achieved wire rate:\n\n## What went wrong first\n\n"
        f"(The first attempt, as it happened, before any fix.)\n")
    print(f"written {f} ({len(p['rules'])} rules, {len(p.get('beyond_range', []))} beyond range)")
    return 0


EVENTS = ("start", "first-result", "fix", "rerun", "done", "stopped")


def cmd_log(args):
    if args.event not in EVENTS:
        raise KitError(f"event must be one of {', '.join(EVENTS)}")
    head = git("rev-parse", "HEAD").strip()
    dirty = bool(git("status", "--porcelain", "--", ".", ":(exclude)heldout/results").strip())
    entry = {"utc": utc_now(), "event": args.event, "id": args.id, "commit": head, "dirty": dirty,
             "note": args.note or ""}
    with open(args.file, "a") as f:
        f.write(json.dumps(entry) + "\n")
    print(json.dumps(entry))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("seal")
    b = sub.add_parser("beacon")
    b.add_argument("--out", required=True)
    b.add_argument("--pool", default=str(POOL))
    b.add_argument("--relays", nargs="+", default=RELAYS)
    for name in ("verify", "draw"):
        v = sub.add_parser(name)
        v.add_argument("dir")
        v.add_argument("--pool", default=str(POOL))
    r = sub.add_parser("results")
    r.add_argument("id")
    r.add_argument("--out", required=True)
    r.add_argument("--pool", default=str(POOL))
    lg = sub.add_parser("log")
    lg.add_argument("event")
    lg.add_argument("id")
    lg.add_argument("--file", required=True)
    lg.add_argument("--note")
    a = ap.parse_args(argv)
    fn = {"seal": cmd_seal, "beacon": cmd_beacon, "verify": cmd_verify, "draw": cmd_draw,
          "results": cmd_results, "log": cmd_log}[a.cmd]
    try:
        return fn(a)
    except KitError as e:
        print(f"heldout_kit: {e}")
        return 2
    except Exception as e:  # a malformed archive or reply: an error, never a pass
        print(f"heldout_kit: error: {type(e).__name__}: {e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
