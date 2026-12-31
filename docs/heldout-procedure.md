# The held-out draw: procedure for 5 January 2027

This is how we run the sealed draw ([`heldout/README.md`](../heldout/README.md)) and record what follows. The tool is `tools/heldout_kit.py`. It lives outside `heldout/`, so the sealed files stay byte-identical to tag `heldout-seal-2026-12-11`.

The draw uses drand quicknet round **35434612**, published at **2027-01-05 00:00:00 UTC**.

## Before the draw (4 January)

```bash
git fetch origin --tags
pip install -r test/requirements.txt        # py_ecc verifies the BLS signatures
python3 tools/heldout_kit.py seal
cd test && pytest tools/test_heldout_kit.py tools/test_heldout_draw.py -q -rs
```

`-rs` lists skipped tests. Before the draw, none of the BLS tests may be skipped.

- `seal` compares `heldout/README.md`, `heldout/draw.py` and `heldout/pool.json` with the seal tag. It also checks the pool's SHA-256 against the one in the tag's message (`3e11e4d4...`). Only `heldout/results/` may be added later.
- Check that the frozen chip is the one named in [`docs/freeze.md`](freeze.md): `git rev-parse rtl-freeze^{commit}:src` must print `1b41e720374a9929832faa1735a3f59cc55235de`.

The tests rehearse every step offline, on a **dummy** pool (`test/tools/heldout_rehearsal/pool.json`, ten made-up protocols) and a past quicknet round (1000000, archived from all four relays). Forged signatures, forged randomness and forged chain keys must each be caught. Nothing before the draw touches the sealed pool's ranking.

## At the draw (5 January, from 00:00:10 UTC)

```bash
git switch -c heldout-draw origin/integration
python3 tools/heldout_kit.py seal
python3 tools/heldout_kit.py beacon --out heldout/results/beacon-round35434612
python3 tools/heldout_kit.py draw heldout/results/beacon-round35434612
python3 heldout/draw.py | tee heldout/results/beacon-round35434612/sealed-draw-output.txt
```

1. **`beacon`** asks all four public drand relays (api, api2, api3 and Cloudflare) for the chain info and the round. Before the round's time it refuses. It keeps every raw reply, with its HTTP status, the server's `Date` header and our fetch time. `manifest.json` lists the SHA-256 of every file. Then it verifies the archive:
   - every relay returned the same chain info and the same round;
   - the chain info hashes to the chain hash sealed in `pool.json` (drand's chain hash covers the chain's public key, so the key is the sealed chain's key);
   - the round's BLS signature verifies under that key (scheme `bls-unchained-g1-rfc9380`, checked with `py_ecc`). The signature and the key must both lie in the prime-order subgroup: a signature with a small-order part added would still pass the pairing check but would change the randomness;
   - the randomness is SHA-256 of the signature.
2. **`draw`** verifies the archive again and ranks with exactly the reply it verified. It then ranks the pool by the sealed rule with two independent implementations: the sealed `heldout/draw.py`'s own function, and a second one written in the kit. They must agree. The result goes to `draw.json`.
3. **`heldout/draw.py`**, the sealed script, is run as published. It fetches the round itself. Its printed randomness must equal `draw.json`'s `randomness`, and its eight drawn ids must equal `draw.json`'s `drawn`, in the same order. Its printed pool SHA-256 must be `3e11e4d4...`.
4. Run `seal` again. Then commit the archive and both outputs to `heldout-draw` and push it at once, before any protocol work starts. Open a pull request into `integration`. Commit dates are set by our machine, so they prove nothing. GitHub's record of the push and the pull request is the public record of when the draw was known.

**If `verify` or `draw` fails, stop.**
- Do not draw from a reply the checks refused.
- Do not delete relays from an archive. A reply with an HTTP error is kept, marked and left unused; any HTTP 200 reply that disagrees fails the check.
- Keep every archive, failed ones included. Rerun `beacon` into a new, empty directory (`beacon` never writes into one that is not empty).
- Publish what happened with the results.

If only one relay answers, the checks still run, but there is no cross-check between relays. Say so in the commit message. To ask other relays, give them to `beacon` as `--relays https://... https://...`. Any drand HTTP relay serving the quicknet chain will do, and every reply is checked the same way.

For one more independent check, compare the round with drand's own client or web verifier, and note the result in the commit message.

## After the draw: one record per protocol

```bash
python3 tools/heldout_kit.py results <id> --out heldout/results
python3 tools/heldout_kit.py log start <id> --file heldout/results/attempts.jsonl
```

- `results` writes `heldout/results/<id>.md`: the document, the wires and the sealed operating point or note, if any. It writes **one row for every rule the sealed pool names**, including those sealed as beyond range. It refuses the sealed pool before the draw. Each row gets the clause, the limit with its unit, and a judged / not judged (why) / beyond range answer, with the verdicts on legal and broken traffic. It never overwrites a file.
- `log` appends to `attempts.jsonl`: the UTC time, the event (`start`, `first-result`, `fix`, `rerun`, `done`, `stopped`), the commit, whether the tree was dirty, and a note. Log the first attempt as it happens, before any fix, and log every rerun.
- Every drawn protocol is reported, misses included. We never swap in an easier protocol after a miss.
