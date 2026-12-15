# Verdict soundness

`src/verdict.v` is the referee's three-valued rule. `formal/verdict.sby` proves the rule is
**sound** when it runs on timestamps from `src/edge_ts.v`, measured against the true interval
at sub-cycle resolution:

- **VIOLATION** means the true interval really broke the bound.
- **PASS** means the true interval really met it.
- Anything the instrument can't decide is **INDETERMINATE**.

**Which intervals.** Since 15 December 2026 this is proved for **every pair of held edges** a program
can judge (`tsget X, chA, kA; tsget Y, chB, kB; judge b`, kinds `rise`, `fall`, `last`, the same pin or
two pins, any trigger), at the chip's 16-bit timestamps and four channels, and for a level judged
against `tnow`: see [Every interval kind, at 16 bits](#every-interval-kind-at-16-bits)
(`formal/interval.sby`). The sections before it describe the first proof (`formal/verdict.sby`: 6-bit
timestamps, two kinds of interval), which still runs.

**Scope.** "The true interval" here is the interval between the moments the chip's input pads
switched. A protocol specification measures between fixed levels of each edge (I2C: 30% and 70%
of the supply). The two agree only within a **declared bus envelope**: every edge completes,
monotonically, within the declared rise / fall time, and every level reaches the specification's
VIL / VIH. A runt pulse that never reaches VIH, or a bounce on a slow edge, is outside the envelope
and can be misjudged with no flag: a digital pad cannot see a level that stops at 60% of the
supply. This is an electrical assumption the user declares, like the skew and the guard band (ISA
v1 `.bus`); it is listed in `docs/writeup.md` section 3 and ledger row 24.

## The rule

m is the measured interval in cycles (signed, from two edge timestamps). N is the contract's
bound, in fixed point with `FRAC_W` fractional bits, so a non-integer number of cycles is
represented exactly. u is the measurement uncertainty, 2 cycles.

| Bound | PASS if | VIOLATION if (default, `SHARP = 1`) | otherwise |
| --- | --- | --- | --- |
| minimum (interval must be >= N) | m - u >= N | m + u <= N | INDETERMINATE |
| maximum (interval must be <= N) | m + u <= N | m - u >= N | INDETERMINATE |

## What is proved

Proved by unbounded k-induction, for every input sequence that meets the sampling precondition
(each level held at least 4K + 2 ticks: 4 cycles plus the capture window, 4.5 cycles at K = 4),
with **no limit on the length of the interval**:

- minimum bound: VIOLATION => T < N, and PASS => T >= N
- maximum bound: VIOLATION => T > N, and PASS => T <= N

In other words, every verdict is **sound or flagged** (within the envelope above). When a flag is
set, the verdict is
INDETERMINATE, which claims nothing:

- **`rise_stale` / `fall_stale`** (per pin, in `edge_ts`): the reference timestamp is missing
  (nothing latched since reset) or older than a quarter of the timestamp range. Timestamps wrap,
  so an older one could alias; the flag turns "intervals must be short" from an assumption into
  something the hardware checks.
- **`missed`** (per pin, sticky): two transitions were in the pin's synchronizer at once, i.e. a
  level lasted about one sample period, at the edge of what can be observed.

`src/verdict.v` takes the OR of the relevant flags on its `invalid` input.

T is the true interval in ticks, counted by the harness from the free inputs, independently of
the design. Two kinds of interval are judged:
- a pulse width on one pin (rise to fall);
- the time from a rising edge on pin 0 to a rising edge on pin 1 (e.g. data edge to clock
  edge, for a setup time), **judged through the engine's snapshot** (`src/snapshot.v`), the way
  firmware does it: `trig 1, rise; waits; tsget X, 0, rise; tsget Y, 1, rise; judge`. X and Y
  come from the snapshot taken on pin 1's rise, in the cycle it becomes visible; ORD on either
  forces INDETERMINATE; REL is a free input, so snapshots can be held and triggers lost.

Each is judged against a free bound N and a free choice of minimum or maximum bound.

| Task | What | Result |
| --- | --- | --- |
| `prove4` | u = 2, K = 4 ticks per cycle, unbounded, original (non-sharp) rule | PASS |
| `prove8` | u = 2, K = 8, unbounded, original rule | PASS |
| `sharp4`, `sharp8` | the sharp VIOLATION rule (the default), K = 4 and K = 8, unbounded | PASS |
| `cover4` | every verdict, for min and max bounds; INDETERMINATE with the true interval on both sides of the bound; a measured error above one cycle in both directions; a long pulse flagged stale | all 17 reached (incl. ORD on both sides of the trigger, a pin-0 rise too late for the snapshot, a lost trigger) |
| `u1` | negative control: u = 1 | **FAILS**, as it must; counterexample in `docs/results/verdict_u1_counterexample.md` |
| `glitch` | negative control: no hold precondition (levels may last one tick) | **FAILS**, as it must; counterexample in `docs/results/glitch_counterexample.md` |
| `bmc4` | bounded cross-check, 96 ticks (also passed at 160, which takes 11 min) | PASS |
| `comb` | the combinational theorem: `verdict.v` alone, engine parameters, every m, every signed n_lo, every width 0..1023 (ISA v1 D, RTL v1 slice 4), is_max, every true bound in [n_lo, n_lo + width] and true T with \|m - T\| < 2 cycles | PASS |
| `comb_cover` | every verdict reachable in that theorem, with wide bands and negative n_lo | all reached |
| `comb_onesided` | negative control: the block sees only the near end n_lo (width 0) | **FAILS**, as it must: the two-sided test is needed |
| `comb_u1` | negative control: u = 1 in the theorem | **FAILS**, as it must |

## The model (what the proof assumes)

- **Time.** A formal clock ticks K times per chip clock cycle, and the chip clock rises once
  every K ticks. Each pin's true level is a free input every tick, so an edge can occur at any
  tick. Bounds N are in ticks, so a bound of, say, 1.25 cycles is exact at K = 4.
- **Near-edge capture.** If a pin changes within one tick of a chip clock edge (just before,
  at, or just after it), the first synchronizer flop captures the old or the new level, a free
  choice each time. This models a sample inside the flop's setup/hold window resolving either
  way. Otherwise it captures the level just before the edge.
- **Assumptions**, which are stated limits, not hidden ones:
  - **Zero skew between pins:** every pin's synchronizer sees the same clock edge at the same
    instant. Real routing skew is a few tens of picoseconds; it would add to the error.
  - **No glitch filter.** `edge_ts` has none. A future 3-sample filter adds a fixed delay per
    pin and must be added to u.
  - **Each level held at least 4 cycles plus the capture window** (4K + 2 ticks: 4.5 cycles at
    K = 4, 4.25 at K = 8; the `edge_ts` proof itself uses 4 cycles). Some minimum is
    unavoidable: a level that begins and ends between two samples leaves no trace in any
    flip-flop, so no instrument can judge or flag it. The `glitch` task proves the point with
    a counterexample. The 4-cycle figure is what is proved today; the physical floor is about
    one sample period, and lowering the proved figure towards it is future work.
  - **No pin changes before the first sample after reset** (the harness keeps pins quiet
    for 6 cycles after reset). A change before the first post-reset sample is
    indistinguishable from the level the pin had at reset. Every later change is reported,
    and until then the reference timestamps are stale.
  - (Removed: the earlier "interval shorter than a quarter of the timestamp range"
    assumption. Long intervals are now flagged stale instead.)
- **Not modelled:** metastability lasting longer than one clock cycle (the second
  synchronizer flop is assumed to resolve), analog edge rates, and pad delays. These are
  silicon characterization questions; a loopback self-test (drive an edge at a known cycle,
  read it back on an input) is planned to measure them.

## The snapshot lemma (ledger A16, removed 28 Oct)

Until engine-v0 CP2 the cross interval was judged in the cycle pin 1's rise was reported, and
only if pin 0's rise "had been reported already" (`!pend_r0 || rise[0]`). That was a condition
on the harness, not something hardware enforced, and it hid a real gap: report latencies differ
by up to 1 + 2/K cycles, so an earlier edge can be latched a cycle *after* the trigger.

Now the interval is judged from the engine's snapshot and there is no such condition. The
harness proves, in the cycle the snapshot becomes visible:

- **Y is the trigger edge**: its timestamp belongs to pin 1's last true rise, it is fresh, and
  it is **never ORD**. (Writing this proof found that the RTL flagged the trigger edge itself
  as ORD, which made every judgment that uses it INDETERMINATE. Fixed in `src/snapshot.v`;
  see `docs/isa-timing.md` §0b.)
- **Completeness**: X is never older than pin 0's last true rise at or before the trigger. Every
  edge that truly came before the trigger is in the snapshot.
- **Order**: if X is not ORD, X *is* that rise. An edge latched at r - 2 or earlier truly came
  before the trigger.
- If pin 0 never rose before the trigger, X is stale or ORD, so the verdict is INDETERMINATE.
- With these, the cross verdict is sound against the true interval (min and max bounds).

The cycle-level facts the lemma rests on (the capture equals the edge_ts state as of the end of
cycle r + 1; ORD is exactly the reports in r - 1..r + 1 other than the trigger edge; the
snapshot is constant while S) are proved separately with every input free (`formal/engine.sby`,
task `snap`).

## Every interval kind, at 16 bits

`formal/interval.sby` (15 December 2026). **Claim:** for `tsget X, chA, kA; tsget Y, chB, kB; judge b`
(or `judge b, flag`), with kA and kB any of `rise`, `fall`, `last`, on the same pin or two pins, any
trigger, a minimum or a maximum bound: a PASS or a VIOLATION is right about the true time between the
two edges those TSGETs name, for a true bound anywhere in the band [n_lo, n_lo + width]. Unbounded, at
the chip's sizes: 16-bit timestamps, four channels, the 559-cycle RUN check, Q = 16,384 cycles,
M_SPAN = 8,192, PRE_SPAN = 64. Also for `tnow` (Y = NOW): a verdict is right that the level X's edge
began has lasted at least that long.

**What "the edge a kind names" means.** The trigger edge itself, if the kind names it; otherwise the
last edge of that kind that the pin's current source made at or before the trigger edge (`last`: the
later of the two kinds). If several trigger edges were reported in one cycle, it holds measured from
each of them.

### The argument

| Step | Statement | Where |
| --- | --- | --- |
| B. Pins to entry | For every channel and kind: the timestamp a snapshot entry holds is the named true edge's, K + 2 .. 2K + 4 ticks late and at most Q old; or it is stale and that edge is at least Q old; or ORD is set; and SEEN says whether it was reported since the RUN's start (a pre-RUN edge may belong to the mux's earlier source: then the true edge is older than the last mux change) | `edge_lemma.sv`, asserted by `interval_formal.sv` on `src/edge_ts.v` + `src/snapshot.v`; tasks `e4_*`, `e8_*` |
| A. Two entries to a verdict | If X and Y each satisfy that lemma, every PASS / VIOLATION of the JUDGE rule (`judge_rule.sv`: exact, one-sided M, the SEEN rule, the pre-RUN order test) and `src/verdict.v` is right. No state: one step, every input free | `pair_comb.sv`, which **assumes** the same `edge_lemma.sv` twice; tasks `pair4`, `pair8` |
| C. Entry to the verdict block | In the engine: a JUDGE that is not forced to CAN'T TELL had X and Y read from one capture, and the verdict block's inputs are exactly `judge_rule.sv` applied to the two edges of that entry that the TSGETs named. Any program, every input free | `src/engine.v` (`INTERVAL_PATH`); task `path` |
| B'. The trigger bits | A snapshot entry's trigger bits are exactly the edges that were reported and armed in its trigger cycle. "The trigger edge" above is defined by them | `interval_formal.sv` layers 5 and 6 (four channels, against a ghost of the armed reports), and `engine.sby` `snap` on `src/snapshot.v` with every input free |
| C'. The outputs | the pushed word, the counters and C / A are that block's output; the bound words are bound b's | `engine.sby` `prove`, as before |

- **Induction never has to see a long time.** The ghosts are ages. Wrap, stale (2^14 cycles) and the RUN
  check are handled by invariants that compare ages; the depth (8 ticks at K = 4, 12 at K = 8) depends
  on K only.
- **Layers.** Step B is proved in layers, one task each (`e4_1` .. `e4_8`): layer n asserts its own
  invariants and assumes only those of the layers below, which their own tasks assert on the same
  model. Layer 1 assumes none, so there is no circle. As a cross-check, task `all4` proves all layers at
  once, with nothing assumed, for two pins at K = 4.
- **The trigger is free.** In every cycle any set of reported edges may trigger, which includes whatever
  TRIG and TRIGQ can arm: a rise, a fall, any, a mask, several edges at once.
- **`tnow`**: layer 8 shows that a level whose edge is still its pin's latest reported one has lasted
  longer than m - 2 cycles (its true length is computed from the pads' ghosts alone); `path` shows that the engine answers only then, with that m, one-sided;
  task `comb` of `verdict.sby` shows that the one-sided rule is sound on that.

### Kinds and pairs

Each cell of the first three columns holds for the same pin and for two pins, for a rising and a falling
trigger edge, for min and max bounds, and for reporting and flag JUDGEs. (The same kind on the same pin
names one edge: its interval is 0.) The `tnow` column is about one pin: it says how long the level has
lasted at the JUDGE, and answers on the long side only (a min PASS or a max VIOLATION).

| X \ Y | rise | fall | last | `tnow` |
| --- | --- | --- | --- | --- |
| rise | proved | proved | proved | proved |
| fall | proved | proved | proved | proved |
| last | proved | proved | proved | proved |

"Proved" means: never a wrong PASS or VIOLATION. An edge that cannot be ordered against the trigger, is
too old or was not seen since RUN still gets CAN'T TELL, except where the M rule allows a one-sided answer.

### Results

Run on 15 December 2026 (one laptop core per task; bitwuzla). `cd formal && sby -f interval.sby <task>`.

| Task | What | Result |
| --- | --- | --- |
| `e4_1` .. `e4_8` | step B, four channels, K = 4, unbounded (k-induction, depth 8) | all PASS (6 s to 3 min each) |
| `e8_1` .. `e8_8` | the same, K = 8 (depth 12) | all PASS (5 s to 5 min each) |
| `all4` | all layers of step B at once, nothing assumed, two pins, K = 4 | PASS (4 min) |
| `pair4`, `pair8` | step A, every input | PASS |
| `path` | step C, unbounded (k-induction, depth 6) | PASS |
| `pair_cover` | exact PASS / VIOLATION, the 2-cycle band, M answers both ways, pre-RUN order answers, refused by the SEEN rule alone | 9 of 9 reached |
| `path_cover` | in the engine: PASS, VIOLATION, a flag JUDGE's PASS, CAN'T TELL, a pre-RUN order answer, and for `tnow` PASS, VIOLATION and CAN'T TELL | all reached |
| `v_cover` | from reset, 16-bit: 9 kind pairs x (same pin, two pins) x (rising, falling trigger edge) x (PASS, VIOLATION, the band, flagged) | 144 of 144 reached |
| `v_bmc` | the verdicts checked directly, two pins, 76 ticks from reset | PASS |
| `pair_u1`, `v_u1` | negative control: u = 1 | **FAIL**, as they must |
| `pair_young`, `pair_seen`, `pair_jexact` | no Q / 2 margin for YOUNG; no SEEN rule; a pre-RUN end taken as exact | **FAIL**, as they must |
| `v_ord`, `v_last`, `v_glitch` | ORD ignored; `last` reads the other kind; a level may last one tick | **FAIL**, as they must |
| `v_early`, `v_fall` | RTL mutants: the snapshot one cycle early; falls stamped one cycle late | **FAIL**, as they must |
| `path_last` | the rule reads the other edge than TSGET's `last` | **FAILS**, as it must |
| `path_tnow` | RTL mutant: a `tnow` answer although the level may have ended | **FAILS**, as it must |

The `v_*` tasks use the same model with two pins, a 12-cycle RUN check and PRE_SPAN 6 (16-bit timestamps),
so that a JUDGE is reached within the bound. The `v_*` controls fail at tick 68 or 72 from reset; `v_bmc`
is that model without the fault, checked past those ticks: it covers the first two JUDGE cycles only, so
it is a cross-check, not the proof.

### What it assumes, and what is not covered

- The model of the next section: time in K = 4 or 8 ticks per cycle, either outcome for a sample next
  to an edge, zero skew between pins, a metastable sample settles within one cycle, every level lasts at
  least 4K + 2 ticks (on every channel, a trigger that is neither X nor Y included), no pin change and no
  mux change in the first 6 cycles after reset. A judge channel's mux switch is
  held to the same rule (the level it leaves and the level it makes last that long).
- The mux changes only while the engines are halted (proved in `engine.sby`; the harness also allows the
  first two check cycles, where a write in the RUN command's own cycle lands).
- The wires between the pieces (`src/engine_sys.v` connects `edge_ts` straight to the Referee's snapshot,
  and one start signal clears both) are read from the source, not proved in one model with ticks and
  the engine together. The composition of A, B and C is the argument above, on paper.
- "True" is the moment the pad switches, within the bus envelope, and bounds are in cycles of the clock
  the program was assembled for.
- It says nothing about whether a referee *program* picks the right edges for its protocol rule, nor
  about completeness (how often it answers CAN'T TELL).
- The M answer (m = +-8,192) is shown reachable for the rule (`pair_cover`) and at 6-bit timestamps
  (`verdict.sby` `m4c`), not by a trace from reset at 16 bits: that trace is over 16,384 cycles long.

## Why the harness's 3-tick look-ahead doesn't bias intervals

To decide whether a capture is "near an edge", the harness must know the pin level one tick
*after* the clock edge, at the moment it prepares the value the flop will sample. It does this by
treating its free inputs as running 3 ticks ahead of the physical pins: the physical level of
every pin is the free input delayed by exactly 3 ticks.

- **The shift is the same for every pin and every edge.** The whole outside world moves
  3 ticks later, rigidly. The true interval between any two edges is the difference of their
  times, so it is unchanged: T is counted from the free inputs, and the 3 ticks cancel.
- **The design never sees the free inputs**, only the delayed physical levels, through the
  capture model. No chip-side quantity is computed from the look-ahead.
- **The +3 shows up in exactly one place:** the per-edge latency D (K+2 .. 2K+4 ticks)
  measured from the free input. Intervals are differences of two such latencies, so it cancels
  there too. Measured from the physical edge, the latency is K-1 .. 2K+1 ticks, i.e.
  1 - 1/K .. 2 + 1/K cycles, which is the figure used below.

## Why u = 2 (and not 1)

The latency from a true edge to the start of the cycle that reports it is between K+2 and 2K+4
ticks: 1 - 1/K to 2 + 1/K cycles, plus the harness's fixed 3-tick look-ahead. The error of an
interval is the difference of two latencies, at most 1 + 2/K cycles. That is 1.5 cycles at
K = 4, and just over 1 cycle for any non-zero capture window. So:

- u = 2 is sound (proved).
- u = 1 is not sound. The counterexample is a true 1.25-cycle interval measured as 0 cycles;
  see `docs/results/verdict_u1_counterexample.md`.
- Because the error is strictly below 2 cycles, the sharper VIOLATION rule (m + u <= N for a
  minimum, m - u >= N for a maximum) is sound too, and it is the default (`SHARP = 1`). It
  turns the boundary case into a definite VIOLATION instead of INDETERMINATE. The original rule
  (`SHARP = 0`) is proved as well (`prove4`, `prove8`).

The bound also suggests a future refinement: an uncertainty of 1 cycle plus a few ticks,
expressed in fixed point (`U_FX`), would be sound and would shrink the INDETERMINATE band by
almost half. It needs a characterized capture window from silicon or the FPGA loopback first.

## How the proof closes

Inductive strengthening invariants in `formal/verdict_formal.sv` relate the synchronizer
pipeline and the latched timestamps to the ghost history:
- the per-edge latency D is between K+2 and 2K+4 ticks;
- the ghost intervals are equal to differences of per-pin ages;
- for the snapshot: pin 0's previous rise is still latched while its newest one is unreported,
  two rises of one pin are at least 2H ticks apart, and the trigger rise is recent while a
  capture is in flight;
- the delay-line and synchronizer state is fixed once a pin has been stable long enough.

Each invariant is itself asserted and proved, so none of them weakens the result.

```bash
cd formal && sby -f verdict.sby          # every task; CI runs the same (.github/workflows/verdict.yaml)
```
