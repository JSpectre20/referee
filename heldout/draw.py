#!/usr/bin/env python3
"""The held-out draw: which 8 of the 24 protocols in pool.json are drawn.

The draw is decided by a public randomness beacon (drand, the League of
Entropy's "quicknet" chain): the randomness of round 35434612, which the
network publishes at 2027-01-05 00:00:00 UTC. Nobody, including us, can know
or steer it before then, and anyone can redo the draw afterwards.

    python3 heldout/draw.py                      fetch the round from drand and draw
    python3 heldout/draw.py --randomness HEX     draw from a given randomness (offline)
    python3 heldout/draw.py --signature HEX      check randomness = SHA-256(signature) and draw

The rule (also in pool.json): rank every protocol by
SHA-256(randomness bytes || id as UTF-8), ascending; the first 8 are drawn.

It also prints the SHA-256 of pool.json, so a reader can check the pool is the
one sealed (the sealing commit gives the same hash).

What this script checks and what it does not: for quicknet, the randomness is
SHA-256 of the round's BLS signature, and this script checks that. It does not
verify the BLS signature against the chain's public key (that needs a BLS
library); `drand` or any drand client does, e.g. drand's own web verifier.
"""

import argparse
import hashlib
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

POOL = Path(__file__).with_name("pool.json")


def load_pool(path=POOL):
    data = path.read_bytes()
    return json.loads(data), hashlib.sha256(data).hexdigest()


def draw(randomness_hex, ids, count):
    """The ids ranked by SHA-256(randomness || id); the first `count` are drawn."""
    r = bytes.fromhex(randomness_hex)
    if len(r) != 32:
        raise ValueError("drand randomness is 32 bytes (64 hex digits)")
    ranked = sorted(ids, key=lambda i: hashlib.sha256(r + i.encode("utf-8")).hexdigest())
    return ranked[:count], ranked


def round_time(d, rnd):
    """Unix time at which round `rnd` is published."""
    return d["genesis_time"] + (rnd - 1) * d["period_s"]


# drand's public HTTP relays (any one is enough; the value is the same everywhere)
RELAYS = ["https://api.drand.sh", "https://api2.drand.sh", "https://api3.drand.sh",
          "https://drand.cloudflare.com"]


def fetch(d):
    last = None
    for relay in RELAYS:
        url = f"{relay}/{d['chain_hash']}/public/{d['round']}"
        req = urllib.request.Request(url, headers={"User-Agent": "referee-heldout-draw/1"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as e:
            if e.code == 425:  # drand: "Too Early"
                sys.exit(f"round {d['round']} is not published yet: it comes at {d['round_time_utc']}")
            last = e
        except OSError as e:  # network trouble: try the next relay
            last = e
    sys.exit(f"no drand relay answered ({last}); use --randomness / --signature from any drand client")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--randomness", help="the round's randomness, hex (offline draw)")
    ap.add_argument("--signature", help="the round's signature, hex; checked against the randomness")
    args = ap.parse_args(argv)

    pool, pool_hash = load_pool()
    d = pool["draw"]
    ids = [p["id"] for p in pool["protocols"]]
    print(f"pool.json SHA-256: {pool_hash}")
    print(f"pool: {len(ids)} protocols; drawing {d['count']} with drand quicknet round {d['round']} ({d['round_time_utc']})")

    randomness, signature = args.randomness, args.signature
    if randomness is None:
        beacon = fetch(d)
        if beacon.get("round") != d["round"]:
            sys.exit(f"drand returned round {beacon.get('round')}, expected {d['round']}")
        randomness, signature = beacon["randomness"], beacon["signature"]
    if signature is not None:
        if hashlib.sha256(bytes.fromhex(signature)).hexdigest() != randomness.lower():
            sys.exit("randomness is not SHA-256(signature): not this round's beacon")
        print("randomness = SHA-256(signature): OK")
    print(f"randomness: {randomness}")

    drawn, ranked = draw(randomness, ids, d["count"])
    names = {p["id"]: p["protocol"] for p in pool["protocols"]}
    print("drawn:")
    for n, i in enumerate(drawn, 1):
        print(f"  {n}. {i}: {names[i]}")
    print("not drawn: " + ", ".join(ranked[d["count"]:]))


if __name__ == "__main__":
    main()
