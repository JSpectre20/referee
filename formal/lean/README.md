# From measured time to a timing verdict

Run from `formal/lean` with Lean 4.24.0 and Python 3.10 or newer.

```sh
bash check.sh
```

The project uses only Lean's standard distribution. The root module prints
the axiom dependencies. Expect only `propext`, `Classical.choice` and
`Quot.sound`. The Python check requires this repository's assembler.
It sends exact rational test cases to Lean over stdin.

## Claim

For a correctly paired, usable interval, a decisive minimum or maximum
comparison is correct at the specification crossings under the premises
below. See [the digital argument](../../docs/verdict.md),
[the comparator](../../src/verdict.v) and [the assembler](../../spike/asm_v1.py).
Both a fresh two-sided measurement and a signed one-sided bound are
covered, conditional on the relevant timestamp inequality.

* [Guard](Referee/Guard.lean) proves `soundness` over a linearly ordered
  commutative ring. Use a single time unit throughout. Let t be the true
  interval, n the limit, m the report and u the uncertainty. The measured
  interval before timestamp error is (1 + eps) × (t + e − s + skew).
  The start and end offsets s and e are each inside their declared hull.
  The signed path difference is bounded by sk in either direction.
  The same fractional clock error eps applies to the interval and the
  transformed threshold, with −p ≤ eps ≤ p < 1.
* The guard encloses the transformed **limit**. This permits negative
  endpoints and avoids bounding clock error at an arbitrary measured time.
  The timestamp error must be **strictly** less than u. Thus m − u ≥ high
  implies t > n, and m + u ≤ low implies t < n. These imply all four
  PASS and VIOLATION claims, including SHARP equality. No decision is
  promised inside the band.
* `crossing` bounds a rising or falling monotone crossing-time function
  scaled by any factor in [0,1]. The full-time endpoints and zero must
  lie in the hull. Apply this lemma separately to each allowed shape
  and reference level to justify the offset premises.
* [Encoding](Referee/Encoding.lean) proves outward division for arbitrary
  signed numerators and positive denominators, refusal conditions and
  reconstruction of a signed 20-bit low endpoint plus 10-bit width.
  [Bridge](Referee/Bridge.lean) instantiates the proof on exact rationals
  in sixteenths of a cycle, so u = 32. Its `compiledSound` derives both
  comparisons from successful rounding and encoding. Clock fractions are
  dimensionless. Convert every time, including offsets and skew, to the
  same units before applying this theorem.
* [Examples](Referee/Examples.lean) covers equality, abstention, field
  boundaries and false verdicts under weakened assumptions. These are
  arithmetic witnesses. They do not assert that a particular sampler
  implementation can generate every such trace.

### Old edges and physical time

For an old edge the digital logic sometimes supplies just a lower or
upper bound. In sixteenths, write P = (1 + eps) × (t + e − s + skew).
For nonnegative m the required premise is m − 32 < P. Only high ≤ m − 32
can decide (minimum PASS or maximum VIOLATION). For negative m require
P < m + 32. Only m + 32 ≤ low can decide (maximum PASS or minimum
VIOLATION). The generic lemmas `atLeast` and `atMost` also drive the
two-sided proof. `compiledOneSided` connects the enabled comparison to
accepted fields. The examples cover both signs at 8,192 cycles and
two nonzero-offset, nonzero-skew, nonzero-ppm witnesses of `compiledSound`.

The generic arithmetic applies in a compatible ordered ring with the
rounded containment premises. The executable encoding bridge uses exact
rational times. There is no formal embedding of RC logarithms or arbitrary
real-valued physical times into that bridge here. One common rate error
models the interval. Cycle-to-cycle jitter is outside this proof.

## Where the proof stops

The digital error bound and edge association are premises. Deciding when a stale
edge permits a bound, NOW, missed events, flag handling, metastability and
glitches are outside the claim. Physical conformance, the shape and
monotonicity of a real edge, RC logarithms and the floating-point widening
in `edge_offsets` remain external obligations. The theorem requires p < 1
even if the input parser accepts a larger declaration.

[The cross-check](check_bounds.py) samples 48 derived bounds at 60 MHz.
It uses the assembler's endpoint ranges, computes the nominal times and
clock tolerance independently, decodes the first bound from the packed
image, checks the min/max bit and asks Lean to reduce `compileBound`.
The sample includes refused inputs. This tests the Python implementation
and packing on those cases only. It does not verify the compiler or RTL.

## Catalog check and CI

With PyYAML available, run `bash formal/lean/check.sh` from the repository
root. Set `PYTHON` to select an interpreter. The script builds the project,
rechecks the imported Referee declarations using Lean's kernel in
[Replay.lean](Replay.lean), checks printed dependencies against the three allowed axioms, runs the
sample cases and checks every final derived slot (including conditions)
in every `contracts/*.yaml` at the compiler default clock and 512 words.
The axiom inventory assumes the project's simple one-line theorem
declarations. Replay rechecks every imported module under the Referee root. It allows
only Init, Std and Lean as dependencies and loads the trusted base from
the pinned toolchain's own search path. Other module roots fail the audit.
This supplements source review, including review of the checker itself.
Lean 4.24.0 supplies the tactics and ordered ring interface directly.
No Mathlib checkout or external solver is needed.

[Catalog check](check_catalog.py) uses [a separate source reader](source_bounds.py)
to check the nominal limits, kinds and both endpoints against YAML at
60 MHz, including implicit reference levels and condition slots. This
reader supports the expression subset used in the catalog. Every catalog
rule must compile at this operating point. A refusal fails the audit with
the contract path, rule and reason. The separate sample cases still test
expected refusals. The checker evaluates the four corners of the clock and
offset rectangle, includes the nominal limit, rounds outward, and compares
both packed words including kind and reserved bit. Lean separately checks
the exact rational result against `compileBound`. The controls flip the min/max bit
and, for nonzero widths, move either endpoint inward separately by one
sixteenth in an in-memory copy. Each change must be rejected.

For the catalog only, it also checks endpoint containment independently.
Reflect falling voltage to a rising coordinate, then for each threshold v
and reference r compare the linear offset and the exponential offset
proportional to log((1-r)/(1-v)). For RC declarations check both the ideal
RC time constant and the assembler's rounded 30–70% duration. All logarithms
are enclosed with rational arithmetic. For z = (x-1)/(x+1), sum the first
40 odd powers in 2 atanh(z). Bound the absolute remainder by replacing
all subsequent denominators with 81 and summing the geometric series.
This relies on the mathematical series identity for positive x.

| Link | Evidence |
|---|---|
| Monotone edge, threshold inside declared range, offset scales towards zero | Lean `crossing`, conditional on full-time endpoint containment |
| Signed skew, clock error, interval transfer and SHARP | Lean `soundness`, assuming the strict digital timestamp bound |
| Rounding and accepted packed field values | Lean `compiledSound`, `compiledOneSided`, `outward`, `roundTrip`, `refused` |
| Declared endpoint hulls, final packed image words | Catalog cross-test, including rational log enclosures |
| **Outstanding lemma** `end_range_contains_physical_offset` | General correctness of shape assumptions, monotonicity, RC conversion and floating evaluation for arbitrary declarations remains unproved |
| Parsing, correct rule selection, event association, runt pulses, missed events, RTL | External to these proofs. The digital proof has its own premises |
