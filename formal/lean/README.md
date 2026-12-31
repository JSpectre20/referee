# From measured time to a timing verdict

Run from `formal/lean` with Lean 4.24.0 and Python 3.10 or newer.

```sh
lake build
python3 -B check_bounds.py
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
This proof concerns the two-sided measurement case.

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

## Where the proof stops

The digital error bound and edge association are premises. Stale or
one-sided answers, NOW, missed events, flag handling, metastability and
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
