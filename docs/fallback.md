# Fallback: what ships, and what we claim, if ISA v1 misses the release candidate

This page is written in advance (2 December 2026; dates updated 5 December and 16 December: the
freeze is now 30 December) so that the decision on 21-23 December is mechanical, not made under pressure.

## The rule

| Date | What happens |
| --- | --- |
| 3-4 December (done) | first ISA v1 hardening runs, variant A with slices 1-2 only: green on run 47214949132 (below). Variants B and C not built yet |
| 21 December | feature complete. **If no ISA v1 variant is green by 21 December, the 23 December release candidate is the fallback chip** |
| 23 December | release candidate |
| 30 December | RTL freeze (moved four times: from 7 to 14, to 21, to 24, then on 11 December to 30 December) |

"Green" means all of the following on one build:
- hardening at 8x4 tiles meets 60 MHz at the slow corner with at least +1 ns of slack;
- the build takes under about 4 hours;
- the Tiny Tapeout precheck passes;
- the gate-level tests pass with flip-flops starting at X, at 0, at 1 and at random;
- the RTL passes its chip tests and runs in lockstep with the ISA v1 model (tag `isa-v1.0`).

Variant A has met this rule five times: with slices 1-2 (run 47214949132, 4 December: +2.50 ns
at the slow corner, 64.4% of the core), with slices 1-6 (run 47642668828, 6 December: +1.59 ns,
67.5%; and run 47694769350 after a timing fix: +2.61 ns, 68.0%), with slices 1-7 (run 48150471774,
8 December: +1.41 ns, 68.3%), and with slices 1-10, every must-have slice (run 48285742617, 9-10 December: +2.03 ns,
80.2%, precheck, gate-level tests from X, 0, 1 and two random seeds). That last build is on `main`
since 10 December. The fallback is now needed only if a later change breaks the rule and cannot be
repaired by the freeze.

A green ISA v1 build that is not feature complete is not the fallback chip. It ships with the
scope it has, and the claims below are adjusted feature by feature: only what that build's RTL
implements and has passed lockstep and chip tests is claimed for silicon.

## The ISA v1 variants (first v1 hardening run)

Memory sizes and the min / max statistics are RTL parameters, so the three variants differ only in
parameters:

| Variant | Referee | Player | Statistics | Estimated core use |
| --- | --- | --- | --- | --- |
| A (the plan until SRAM step 2) | 112 words | 96 words | count and min / max | about 67-71% (64.4% hardened with slices 1-2) |
| B | 128 words | 96 words | count and min / max | about 69-74% |
| C (safety valve) | 112 words | 80 words | counts only | a few % below A |

Prefer A. Take B only if it passes the same green rule. Take C only if A is not green. The
estimates come from per-module synthesis calibrated to the two-engine chip's hardened area (the
ISA v1 additions are counted from flip-flop numbers, so they are uncertain by about 40%). In all
three, the snapshot queue has depth 2, and there is no bit stuffing (C3) and no CAN program
(dropped under the two-program rule: CAN receive fits neither engine, which left C3 one user). The CRC unit stays on the Player for UART parity.

## The fallback chip

The fallback is the two-engine chip that hardened green on 19 November (run 44425384876):
- a Referee engine (64-word program, judging hardware) and a Player engine (96 words, emulation only);
- 60 MHz met at the slow corner with +1.34 ns, 54.4% of the core;
- precheck and gate-level tests pass (X / 0 / 1 / random start).

Its RTL is ISA v0.3. It was on `main` until 10 December, when RTL v1 replaced it, and is kept
under the tag `v0.3-chip` (commit a8a6d74). Its Referee has 64 words, which is
one reason it is smaller than the v1 builds (54.4% against 64.4% for slices 1-2 and 80.2% for
slices 1-10).

## What we claim for the fallback chip

**Proved (SymbiYosys, sub-cycle resolution, uncertainty u = 2 cycles):**
- a rising edge on one pin to a rising edge on another, read through the snapshot the way
  firmware reads it;
- a high pulse on one pin, measured straight from the timestamp unit (firmware cannot do this on
  v0.3).

For these, a PASS or a VIOLATION is never wrong about the interval between the moments the pads
switched. This holds under the assumptions in `docs/isa-timing.md` section 11:
- every level on a judged pin lasts at least 4 cycles plus the capture window;
- there is no skew between the judged pins;
- the clock is the one the firmware was assembled for;
- metastability settles within one cycle;
- the interval is at most 273 µs (longer intervals are flagged and answered CAN'T TELL).

**Tested, not proved:**
- every other interval firmware can judge on v0.3: anything with a falling edge, "the latest edge",
  or two edges of one pin;
- in particular the I2C setup-time referee (`firmware/engine/i2c_setup_referee.s`).

The evidence for these is the proved falling-edge latency of the timestamp unit, the whole-cycle
proof of the snapshot, lockstep simulation against the reference model, and a chip-level oracle
that checks every verdict.

**Not claimed for the fallback chip:**
- **No spec-level conformance on slow edges.** v0.3 has no declared bus envelope or guard band, so
  a verdict is about the pads' switching moments, not the 30% / 70% levels a specification measures
  at.
- **No protection against short levels.** v0.3 has no short-level taint; levels under 4 cycles are
  an assumption, not a flag.
- **No event-loss poison and no snapshot queue.** A program that loses an event can judge stale
  state.

## Model-only if v1 misses

Everything in ISA v1.0 (tag `isa-v1.0`, `spike/ISA-V1-DIFF.md`) is then described as **specified
and checked on the reference model, not in silicon**. That covers:
- the stateless I2C Fast-mode referee (eight of nine rules), the SPI and UART timing referees;
- the declared bus envelope and its guard band;
- the per-channel short-level taint;
- idle-safe judging (candidate M) and `tnow`;
- the snapshot queue and the poison / resync mechanism;
- the 112 / 128-word Referee (built and hardened on the v1 branch, but not on the fallback chip, whose
  Referee has 64 words).

The numbers reported for them (fuzz counts, the measurement-2 rates, the strict checker) are
labelled as model results. The README's status table and the write-up say this in the same words.

## What changes in the repository on 23 December if the fallback is taken

1. The README status table and the write-up's section 12 say "ISA v1: specified and modelled; the
   chip is ISA v0.3", with this page linked.
2. The RTL freeze tag goes on the fallback RTL (tag `v0.3-chip`), and `main` goes back to that RTL;
   the v1 RTL stays on a branch.
3. The held-out round (from 5 January) runs on the fallback chip's ISA: speaking programs
   on the Player and v0.3 referees, with the same honesty about proved vs tested intervals.
