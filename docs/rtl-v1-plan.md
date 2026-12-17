# RTL v1: slices from ISA v0.3 to ISA v1.0

Written 2 December 2026. The spec is the tag `isa-v1.0` (`spike/ISA-V1-DIFF.md`, `spike/isa_v1.yaml`,
`spike/model_v1.py`). Dates (moved 5 and 11 December): feature complete 21 December, release candidate 23 December, RTL
freeze 30 December (`docs/fallback.md`). The first v1 hardening ran on 3-4 December (slices 1-2,
run 47214949132, green), the second on 5 December (slices 1-3, run 47568288745), the third on 6 December
(slices 1-6, run 47642668828, green: +1.59 ns, gate-level tests from all five starts). Then the slowest path ran from the program counter through fetch and decode into slice 6's 16-bit age subtract; that subtract now runs for all eight timestamps in parallel before the instruction picks one (same result, same cycle), which raised the slack to +2.61 ns
(run 47694769350, 68.0% of the core, antenna clean; 6-7 December).

**The rule for every slice.** A slice is merged only when it leaves a working chip: Verilator
`-Wall` clean, the chip tests (`test/`, `make`) and the engine lockstep (`pytest engine`) green, the
formal jobs it touches passing, and `isagen --check` clean. So whatever is merged on 21 December is
a coherent chip, and its claims are exactly the merged slices (the fallback page's "adjusted feature
by feature"). Every slice keeps the three hardening variants buildable by parameters alone: A
(Referee 112 / Player 96 / min-max on), B (128 / 96 / on), C (112 / 80 / off).

**Lockstep model.** Slice 1 keeps the v0.3 model (`tools/refmodel.py`, two engines), extended with
the image format, the sizes and the stats switch: `spike/model_v1.py` is a one-engine model that
decodes v1 encodings, and the RTL still executes v0.3 encodings in slice 1, so lockstep against it
would fail on every branch. Slice 2 switches the decode to v1 and, with it, the harness: a two-engine
wrapper of `model_v1.Model` (Referee `bitstream=False`, Player `bitstream=True`) with one feature
switch per later slice. Each slice turns its switch on; with every switch on the wrapper is the tag's
model (checked by running `spike/tests/test_v1_core.py` and the review 9 / 10 regressions through
it). Model switches that do not exist yet are added in the wrapper, never in `spike/`.

## The slices (must-haves first, in dependency order)

| # | Slice | Spec (ISA-V1-DIFF) | RTL files | Gate: tests and formal (2.V) | Days |
| --- | --- | --- | --- | --- | --- |
| 1 | **Foundation (done):** sizes and min / max stats as parameters; image format 5, 8-bit image address; host `W` / `w`, CRC at `r` 0xFF | 5 (image format 5, Referee memory), stats parameter | engine.v, engine_sys.v, project.v, host_port.v; isagen, refasm, refmodel, referee_host | lockstep at 112 / 96, 128 / 96, 112 / 80 without min / max, 64 / 128; chip tests; engine.sby `prove`, `cover`, `tie_timeout` (properties 6, 6b, 7, 12b at 8 bits) | 1 |
| 2 | **v1 decode cutover:** 7-bit `a`, 4-bit `c` (Z, U, A, W read 0 until their slices), the `trig` mask (E1), new opcodes decode (NOP until their slice), firmware ported to v1 sources | C1, E1 | engine.v, isa.yaml becomes the v1 text, isagen, firmware/engine, test.py | lockstep vs the model_v1 wrapper; chip tests with v1 firmware; engine.sby | 2 |
| 3 | **Soundness core: queue and poison:** snapshot queue depth 2, REL pops, the released head stays readable (F6), gap mark, poison / `resync` / `desync`, header bit 10, LOST redefined, tag reset F = 1 (F2), epoch-reuse invalidation (F7, P-E1) | Q, P, 2.M (F2 / F7 parts) | snapshot.v (queue), engine.v | P / Q row: snapshot lemma per entry, queue constancy, LOST, gap poisons exactly at the head, RESYNC needs S and the read mark; test_poison_*, test_f6_*, test_f7_* in lockstep | 2.5 |
| 4 | **Verdict: guard band and flag JUDGE:** signed n_lo + 10-bit width, `judge b, flag` (C / A written at the end of the cycle after issue) | D, J | verdict.v, engine.v; verdict.sby comb tasks | verdict `comb` re-proved with width (D is brute-forced in the spike); J timing in lockstep; I2C referee J tests | 1 |
| 5 | **Snapshot tests and the second trigger term:** `tsts` + flag A, `trigq` | E2, K | snapshot.v, engine.v | lockstep with `i2c_fm_referee.s` on synthetic waves; snap formal (level / trig / armed copied with the entry) | 1 |
| 6 | **Candidate M:** SEEN per register (cleared by the Referee's start only), OLD-OK / YOUNG at TSGET, `m_rule` (+-8,192), the SEEN rule of reporting JUDGEs, (O2) +-64 for flag JUDGEs | M | edge_ts.v, snapshot.v, engine.v, verdict.v | M1-M6 (M4 / M5 in the prove4 / prove8 harness, free mux word); negative controls (young = fresh; pre-RUN X; fresh not-SEEN end exact) | 2 |
| 7 | **Per-channel short-level taint (built 8 December):** AGE, SHB, entry SHB / OPEN (also the released head), tag K bits, taint at JUDGE issue; SHORT from image words P + 37 / 38 (stored since slice 1) | F (image configuration) | edge_ts.v, snapshot.v, engine.v | F-S2 (lockstep equality with the model's level definition, P-F1..P-F3 same-cycle cases); test_t4_*, review 9 t5 / t6 | 1.5 |
| 8 | **Close-edge windows (built 8 December):** TWIN from image words P + 33..36, per-entry age / channel mask / W, before and after side, flag W | W (image configuration) | snapshot.v, engine.v | W1 / W2 (P-W1, P-W2 two-cycle properties) and their negative controls; test_review5_wtiming_* in lockstep | 1.5 |
| 9 | **`tnow` (built 8 December):** TSGET e = 3, NOW tags, the NOW rule (X still its channel's latest via OPEN, live stale bit, Y's NOW tag valid: review 10 N1) | T | engine.v | T1, T2 (T3 tested in the model and the lockstep); test_f1_*, test_n1_*; SPI / UART referees in lockstep | 1 |
| 10 | **MUST (since 5 December), built 9 December:** count-only stats for bounds 4..15 and the poisoned counter; non-PASS pulse pin | stats (section 5), G | engine.v, engine_sys.v | test_stats_count_every_bound_*, G pin tests (pulse, viol_only, length, refused config) | 1 |
| 11 | **SHOULD, cut first (built 15 December):** separate SRO / SRI with `o` (A); CRC / parity unit on the Player (C2) | A, C2 | engine.v | lockstep with the SPI controller / target, UART 8E1 TX / RX | 0.5 + 1 |

Total about 16 days. Slices 1-5 (about 7.5 days) were planned for a first hardening run on about 10
December: they carry the decode, the queue (the largest area item, about 14,000 um2) and the verdict
path, which is what the area and timing estimate is least sure of. Slices 1-5 were built 2-6
December; 6-10 follow, then 11 if the must-haves are green with time left. (Slice 10 became a
must-have on 5 December, owner's decision.)

**Cut order if time runs out** (each cut leaves the chip of the slices before it): slice 11 only
(A first, then C2: without A the SPI referee's `cmp 1, o` becomes `cmp 1` on the single SR, an
equivalent program). Slice 10 was the first cut until 5 December, when the owner made it a
must-have: its counters and its scope-trigger pin are what a bench demo shows. The must-haves 1-10
are not cut; if one of them is not green on 21 December, the green build before it ships and its
features are claimed as "modelled, not in silicon" (`docs/fallback.md`). Within the must-haves, W
(8) is soundness and stays ahead of T (9), which adds coverage. Variant C's switch
(`STATS_MINMAX = 0`, Player 80 words) is the area valve, independent of the cuts.

**Dropped, not planned:** B (second loop counter), C3 (bit stuffing) and the CAN programs, C4, H,
I, L, the symmetric option (owner).

## Slice 1 as built

- Parameters `REFEREE_WORDS` (112), `PLAYER_WORDS` (96), `STATS_MINMAX` (1) on the top module, passed
  through `engine_sys` to `engine`; the defaults are generated from `isa.yaml` `engines.kinds`. Tests
  pick a variant with the same names as environment variables (test/Makefile, test_engine.py), and
  `variant_parameters_match_the_tools` checks the RTL and the tools agree.
- Image format 5 for both engines: program, 16 x 2 bound words, mask at P + 32, 6 configuration words
  (12 bits kept, not used yet); the Player keeps only its program and mask (other words read 0). The
  image, readback and RUN-check addresses are 8 bits; the check takes 8 + P + 39 cycles.
- Host: `W` (0x57) the Referee's image, `w` (0x77) the Player's, A = 8-bit address; an engine's
  computed CRC moved from `r` addr 0x80 (now an image word) to 0xFF (`docs/isa-timing.md` 0b, diff 24).
- The ISA is still v0.3: jump targets 0..63, words 64.. of both engines by falling through.
- Measured (Yosys, IHP sg13g2 typical liberty, synthesis before place and route): Referee engine
  304,569 / 327,139 / 353,308 um2 at 96 / 112 / 128 words, +267 flip-flops per 16 words at every
  step (nothing pruned: every image address is in range), about 1,520 um2 per word; min / max off
  saves 14,008 um2. Player 152,476 / 177,304 at 80 / 96. Whole chip: A 552,050, B 577,553, C
  512,352 um2 (the v0.3 chip: 474,931, hardened at 54.5%). Scaled by the v0.3 chip's
  hardened / synthesized ratio (1.386): A 63%, B 66%, C 59% of the 8x4 core before the v1 units of
  slices 2-11 (estimated +5.4 to +8.2%).

## Slice 2 as built

- `isa.yaml`'s fields, enums, aliases, reserved opcodes and instructions are ISA v1.0's (copied from
  `spike/isa_v1.yaml`; `test_encodings_are_the_tags` checks the generated tables against the tag's);
  its other sections still describe the chip as built, with the slice status in its header.
- C1: `a` is 7 bits, every word of an engine is a target. A target at or above the engine's size
  (80-, 96-, 112-word engines) set pc to 0 in slice 2, and the assembler refuses it:
  `spike/ISA-V1-DIFF.md` section 7, post-tag diff 3 (the tag's model fetched the image word at that
  address). The owner's decision (2 Dec), built in slice 3: such a taken jump halts the engine with
  the sticky PC_FAULT instead. `c` is 4 bits; Z, U, A and W read 0 until slices 11, 11, 4 / 5 and 8.
- E1: TRIG keeps a 4-bit mask and the kind (6 flops, was 4); the snapshot takes the armed rises and
  falls as two masks and remembers every armed edge reported in r (none of them is ORD).
- New opcodes (CRCP, BSC, TSTS, RESYNC, DESYNC, TRIGQ) and the reserved 0x1A / 0x1B are NOPs (the
  engine's `default`); `sm`, `o`, push mode 3 and TSGET e = 3 keep their v0.3 effect.
- Firmware and tests: `trig 1, rise` -> `trig CH1, rise` (the only source change); `tools/refasm.py`
  takes CH0..CH3 masks, optional enum operands in any order, and refuses `trig` with a number.
- Lockstep: `tools/refmodel.py` is the two-engine wrapper of `model_v1.Model` (switches `SLICES`,
  `BUILT = 2`). With every switch on, a wrapped engine equals `model_v1.Model` cycle for cycle on
  random v1 programs with judge traffic (`test_wrapper_with_every_switch_on_is_the_tags_model`); the
  run of `spike/tests/test_v1_core.py` and the review 9 / 10 regressions through the wrapper is due
  once enough switches are on for those programs to mean something (slices 3-9).
- Spec housekeeping: `spike/ISA-V1-DIFF.md` section 7 (post-tag diffs 1-3 and the text-only
  corrections); `spike/asm_v1.py` writes 0 in a Player image's bound and configuration words
  (`player=True`, `--player`).

## Slice 3 as built

- **Queue, depth 2** (`src/snapshot.v`): the head is the snapshot registers TSGET always read (no read mux
  on the TSGET path); the second entry `q1` (152 flip-flops) moves into them unchanged when REL pops the
  head. A trigger is accepted whenever no capture is in its r + 1 cycle; the capture in r + 2 takes a
  slot if one is free after that cycle's REL, else it is lost (LOST counts exactly those). A REL that
  empties the queue leaves the popped head in the registers (readable, S = 0: F6). Epochs are
  consecutive, so none is stored per entry: a 2-bit counter of captures, the head's epoch is it minus
  1 while two entries are queued.
- **Poison** (in `src/snapshot.v`, inputs TSGET / RESYNC / DESYNC issued): set by RUN, DESYNC and a gap
  (a lost capture before the snapshot that becomes the head; one bit per pending gap and per queued
  entry); RESYNC clears it only while S and a one-bit read mark (TSGET of the head since the last REL
  and since the head changed: equal to the model's epoch compare at depth 2). JUDGE: invalid includes
  the poison, header bit 10 = the poison at issue (`lost_since`, the v0.3 L bit, is gone); with the
  slice-10 counters still off, a poisoned JUDGE counts as INDETERMINATE.
- **Tags:** X / Y reset to F = 1 at reset and RUN (F2); a capture that takes epoch e sets F on a tag of
  epoch e (F7, P-E1). NOW tags (slice 9) go through the same tag registers, so the invalidation covers
  them when `tnow` lands.
- **Post-tag diff 3 changed (owner, 2 Dec):** a taken JMP / BR / LOOP to a word at or above P halts as
  HALT does (pc stays on the jump, LOOP does not count) and sets the sticky PC_FAULT, engine status bit
  8; the host reads and clears it with 'Q' e 2 (`{PC_FAULT, 0000000}`; the 'Q' e 0 byte has no free bit,
  and its clear leaves PC_FAULT set); a RUN clears it. The pc structure of the timing fix is unchanged
  (the fault target is `pc` inside pc_nxt; the halt enters the run state like HALT).
- Firmware: `resync` after the TSGETs in the three judging programs (RUN starts poisoned).
- Model: `BUILT = 3`; the wrapper compares the poison and the X / Y tags every cycle as well;
  `test/tools/test_wrapper_spike.py` runs the spike's queue / gap, REL read-mark, F6 and F7 regressions
  through the wrapper (the poison-stats, TSTS, flag-JUDGE, M and N1 ones need slices 4-10).
- Formal: `snap` (per-entry capture lemma, queue constancy, released head, LOST, gap poisons exactly at
  the head, RESYNC needs S and the read mark; ghosts written from the spec), `prove` (P-E1 with a ghost
  capture index, PC_FAULT, JUDGE invalid / bit 10), verdict `prove4` checks the tick-level lemma on
  every entry in the cycle after its capture, in the slot it went to.
- Mutants (each restored after): the queue at depth 1, v0.3's acceptance, a gap that does not poison,
  the released head cleared by REL, JUDGE ignoring the poison and usable tags at RUN fail the random
  lockstep; no epoch invalidation and no PC_FAULT fail the directed lockstep test
  (`lockstep_queue_poison_tags_and_pc_fault`); REL not clearing the read mark is equivalent at depth 2
  (the head change clears it too) and fails formal `snap`.
- **Area** (Yosys, IHP typical, before place and route): Referee engine at 112 words 342,655 um2, 3,719
  flip-flops: +15,515 um2 over slice 1 (327,139), of which +11,902 (+159 flip-flops) is slice 3 over
  slice 2 with the timing fix (330,752). Hardened at x1.386 about 16,500 um2, 1.4% of the core (the
  plan's 14,000 / 1.2% for the queue). Player 96: 180,063 (slice 1: 177,304).

## Slice 4 as built

- **D, guard band** (`src/verdict.v`): n_lo is signed (20 bits, 1/16 cycle) and v0.3's `inexact` bit is a
  10-bit `width`: PASS tests against n_lo + width, VIOLATION against n_lo. Bound word 2 is {n_lo[3:0], 0,
  is_max, width[9:0]}; the JUDGE pipeline keeps 15 of its bits (+9 flip-flops). `tools/refasm.py` takes
  `.bound b, min|max, t[, g_minus[, g_plus]]` as `spike/asm_v1.py` does (without the `.bus` derivation,
  which stays the spike's): n_lo = floor(N - g_minus), width = ceil(N + g_plus) - n_lo, a width over 1023
  refused. Without a guard the image is unchanged (width = the old `inexact`).
- **J, `judge b, flag`** (`src/engine.v`): push mode 3 pushes nothing and counts nothing; cycle 2 (the
  cycle after issue) writes C <- PASS and A <- CAN'T TELL at its end, after the instruction issued in that
  cycle (the JUDGE's write wins); the poison is not applied to it (the JUDGE pipeline now keeps the tag
  part of `invalid` and the poison apart). Flag A is a new register (its own block, reset and RUN as the
  last step, as the pc); BR codes 12 / 13 read it. TSTS (slice 5) writes it too.
- Model: `BUILT = 4`; the wrapper compares A every cycle.
- Tests: `lockstep_flag_judge_classifies` (I2C-style classification on two guarded bounds, one with a
  negative n_lo: the branch right after a flag JUDGE reads the old C, a CMP in its cycle 2 loses, two flag
  JUDGEs back to back, a poisoned first event answered; PASS / VIOLATION / CAN'T TELL all pushed by the
  program, nothing in the VERDICT FIFO or the stats); random lockstep bounds now have signed n_lo and
  widths up to 1023; tools: the verdict rule's brute force with signed n_lo and width, the `.bound`
  guard syntax, the flag JUDGE through the wrapper. The spike's own J regression uses TSTS: slice 5.
- Formal: verdict `comb` re-proved for every signed n_lo, width 0..1023 and true bound in the band
  (`comb_cover` reaches negative n_lo and wide bands; `comb_onesided` = width hidden, and `comb_u1`
  fail as they must); the tick-level harness gives its bounds as n_lo >= 0, width 0; engine `prove`: J
  (C and A after cycle 2 equal its verdict whatever issued then, A changes only so or by RUN, a flag
  JUDGE neither pushes nor counts) and JUDGE's latched invalid without the poison for a flag JUDGE.
- X-start reset check (every flop X, 20 cycles after reset): 64 control registers checked (A in both
  engines added), 0 X.
- **Area** (Yosys, IHP typical, before place and route): Referee engine at 112 words 345,622 um2, 3,729
  flip-flops: +2,967 um2 (+10 flip-flops: 9 bound bits in the JUDGE pipeline, A) over slice 3 (342,655).
- Mutants (each restored after): n_lo read unsigned and the width reduced to one bit fail the directed
  lockstep test (`lockstep_flag_judge_classifies`; the random programs miss both); the flag JUDGE's C not
  written, its C losing to the instruction of its cycle 2, the poison applied to it, a flag JUDGE counted in
  the stats and A never written fail the random lockstep.

## Slice 5 as built

- **E2, TSTS** (`src/snapshot.v`, `src/engine.v`): each queue entry (the head and q1) also keeps every
  channel's level as latched at the end of r + 1 (edge_ts's s3 in the capture cycle, a new edge_ts output),
  the trigger edges reported in r and the edges armed in r (both terms); 20 bits per entry, 8 more for the
  pending capture. TSTS writes C and A from the head in its issue cycle (the released head after a REL
  that emptied the queue; no valid snapshot: C = 0, A = 1, always so on the Player); a flag JUDGE's
  cycle 2 in the same cycle wins. TSTS is a read of the head for RESYNC's mark (as TSGET).
- **K, TRIGQ**: a second term (mask, kind, channel, level: 9 flip-flops, own block, reset and RUN last)
  that triggers only while the qualifying channel's synchronized level (s2, what WAITP sees) is the given
  level in the edge's report cycle; TRIG and RUN clear it. The snapshot takes the triggering edges and the
  armed edges as two pairs of masks.
- Found by formal `prove` (P-E1) while building it: TSTS counted as a TSGET in the epoch-reuse exception
  (a TSGET in the capture cycle keeps its tag), so a TSTS in the capture cycle would have kept a stale X / Y
  tag usable. The exception now names TSGET alone; the lockstep had not hit the case.
- Model: `BUILT = 5`. `test/tools/test_wrapper_spike.py` also runs the spike's flag-JUDGE, TSTS,
  TRIGQ, edge-one-cycle-after-the-trigger and RESYNC / DESYNC regressions through the wrapper.
- Lockstep: `lockstep_i2c_fm_referee` runs `spike/firmware/i2c_fm_referee.s` (assembled by
  `spike/asm_v1.py` for the Referee's size) on the spike's synthetic I2C traffic: legal, intervals down to
  half their minimum, and with 1-5 cycle glitches (M, F, W, T are off in the RTL and the wrapper alike).
- Formal: `snap` proves the level, the trigger edges and the armed edges copied with each entry (in the slot
  it went to); engine `prove`: TSTS's C / A, TRIGQ's arming and clearing, and the qualified trigger.
- X-start reset check: 68 control registers (TRIGQ's four added), 0 X.
- **Area** (Yosys, IHP typical, before place and route): Referee engine at 112 words 351,117 um2, 3,786
  flip-flops: +5,495 um2 (+57 flip-flops) over slice 4 (345,622), +8,462 over slice 3 (342,655). Player 96:
  180,126 (slice 3: 180,063).
- Mutants (each restored after): TSTS level reading the last-edge bit, TRIGQ unqualified, TRIG not
  clearing TRIGQ and TSTS not setting the read mark fail the random lockstep; TSTS's A ignoring the armed
  edges' ORD and the entry keeping only the trigger edges as armed fail `lockstep_i2c_fm_referee`; A
  ignoring "ch is a trigger edge among several" and TSTS suppressing the epoch-reuse invalidation (the
  bug formal found) passed every lockstep test until `lockstep_tsts_and_trigq_directed` was added (two
  trigger edges in one cycle; captures landing in TSTS cycles under a reused epoch), which fails both.

## Slice 6 as built

- **SEEN** (`src/edge_ts.v`): one bit per timestamp register (4 channels x rise / fall), set by every latch,
  cleared by `clear`, which is the Referee's RUN start only (the strobe that already clears `missed`; a Player
  RUN does not touch it). An edge latched in the start cycle itself is SEEN, one latched during the check is
  not. Each queue entry copies the 8 bits with the rest of it (+16 flip-flops at depth 2).
- **r** (`src/snapshot.v`, `sn_r`): the trigger's report cycle is not stored. Every trigger edge of an entry
  was latched in r and is still its register's value at the end of r + 1 (a second edge of one kind on one
  channel needs the other kind in between), so the OR of the trigger edges' timestamps is r.
- **Tags** (`src/engine.v`): TSGET also loads OLD-OK (stale, not missed, valid snapshot), YOUNG (F = 0 and
  (r + 1 - value) mod 2^16 < 8,192: a 16-bit subtract on the TSGET path), SEEN, and VALID (the tags came from
  a valid snapshot). VALID is the model's "the tag has M tags": the SEEN rule applies only when both X and Y
  have them, which decides FY in a header when X was never loaded. 8 flip-flops in their own block, reset and
  RUN as the last step; a capture that takes the tag's epoch clears OLD-OK and YOUNG with F (F7). The
  Player's are tied to 0.
- **JUDGE issue** (cycle 1, from the tags): one end old (OLD-OK and SEEN, or, for a flag JUDGE only, OLD-OK
  and not SEEN), the other young (YOUNG and SEEN), one capture, neither ORD: m <- +-8,192 (+-64 for a
  pre-RUN old end), FX = FY = 0, one-sided. Otherwise, with both tags VALID, the SEEN rule: a reporting
  JUDGE flags every end not SEEN; a flag JUDGE with exactly one end not SEEN, both F = 0, neither ORD, one
  capture, keeps m exact if |m| < 64 and else answers +-64 one-sided; otherwise it flags the not-SEEN ends.
  The latched m is what the raw slot and the header's 3-bit m carry (as the model's); the stats' min / max
  skip a one-sided m. `src/verdict.v` gets `onesided` (`model_v1.m_rule`): for m > 0 only the tests "above
  the far end" (minimum PASS, maximum VIOLATION), for m < 0 only "below the near end".
- Model: `BUILT = 6`; the wrapper compares the M tags (OLD-OK, YOUNG, SEEN, VALID of X and Y) every cycle;
  the M switches of the wrapper are now set only when off, so the spike's negative controls (class
  attributes) work through it. `test/tools/test_wrapper_spike.py` also runs the spike's M and F2 regressions
  (the one-sided answer and M off, a pre-RUN edge orders but gives no interval, the YOUNG margin's negative
  control, the two mux-change tests and the pre-RUN order test, registers never loaded, the mux-change order
  test fuzz): 20 tests.
- Lockstep: `lockstep_m_old_young_and_pre_run` (directed: edges 17,300 cycles old SEEN since RUN, the
  mirror, a fresh but not young end, a mux change between RUNs, an edge during the RUN check, pre-RUN old
  and young ends, and an edge reported in the start cycle itself); `lockstep_i2c_fm_referee` now runs with
  M on in the RTL and the wrapper alike.
- Formal: engine `prove`: M1 (SEEN = an edge latched since the Referee's last RUN start, ghost written from
  the spec; a Player RUN never clears it), the M tags TSGET loads and their F7 invalidation (M3), an M tag
  names one capture (P-E1 extended to OLD-OK / YOUNG), M5's one-cycle safety (a reporting JUDGE with an end
  not SEEN is INDETERMINATE with FX / FY), the M answer (+-8,192, one-sided, FX = FY = 0), M6's cases (both
  not SEEN: A; one: exact below 64, else +-64), `snap`: the SEEN bits copied with each entry. Verdict
  `comb`: the one-sided rule is sound for every m with the lemma's one side only. New harness
  `formal/m_formal.sv` (tasks `m4`, `m8`, `m4c`, controls `m_young`, `m_mux`, `m_jexact` in
  `formal/verdict.sby`): the tick-level harness of `prove4` with a run state (RUN check, start, halt), the
  judge-channel mux free while halted (a mux change hands pin 0 to a source whose history is free), and
  pin 0's held rise to its held fall judged from the snapshot of a pin-1 trigger by a reporting JUDGE and a
  flag JUDGE: every PASS / VIOLATION is sound against the CURRENT source (M5, M6), M2, M3 (sn_r is the
  report cycle), M4 and its mirror. Scaled: Q = 16 cycles, M_SPAN = 8, PRE_SPAN = 6, RUN check 10 cycles
  (the chip: 16,384, 8,192, 64, at least 111); at Q = 8 the YOUNG margin and the exact pre-RUN case were
  vacuous (a level lasts at least 4 cycles), so it runs at Q = 16. The three negative controls fail as they
  must: YOUNG = fresh (M4, M5; run with a 9-cycle check and `abc bmc3`, which finds the 112-tick
  counterexample in 8 minutes where smtbmc needed over an hour), no SEEN rule for a reporting JUDGE (the
  review's m_mux, M5), J taking a fresh pre-RUN end as exact (M6). `m4` 6 min, `m8` 39 min.
- X-start reset check: 79 control registers (SEEN in edge_ts, the Referee's M tags and `j_one` added), 0 X.
- **Area** (Yosys, IHP typical, before place and route): Referee engine at 112 words 354,404 um2, 3,811
  flip-flops: +3,286 um2 (+25 flip-flops: 16 SEEN bits in the queue, 8 tags, `j_one`) over slice 5
  (351,117); edge_ts +8 flip-flops; the Player no new flip-flops (180,576, +450 of synthesis noise). The
  spec's estimate for M was about 30 flip-flops and 2,000 um2.
- Mutants (17, each restored after): SEEN never cleared, the TSGET SEEN read live instead of from the
  snapshot, r from channel 0 only, no SEEN rule, the SEEN rule without VALID and YOUNG kept through an epoch
  reuse fail the random lockstep; YOUNG = fresh, no mirror, J's pre-RUN end always exact and min / max
  counting a one-sided m fail the directed or I2C lockstep; an old end not needing SEEN, PRE_SPAN taken as
  M_SPAN, a young end not needing SEEN (equivalent for a reporting JUDGE) and the start cycle's edge not
  SEEN passed every lockstep test until `lockstep_m_old_young_and_pre_run` was extended (pre-RUN old and
  young ends, a rise and a fall latched in the start cycle), which fails all four; OLD-OK ignoring `missed`,
  a Player RUN clearing SEEN (also the start-cycle edge) fail engine `prove` (M3, M1); the verdict ignoring
  `onesided` for m < 0 (equivalent unless a bound is below -8,192 cycles) fails verdict `comb`.

## Slice 7 as built

- **Where the state lives.** AGE (6 bits per channel: cycles since the channel's last reported edge, 0 at
  reset, 1 after a report, saturating at 63), the 8 short bits SHBR / SHBF (one per timestamp register) and
  `ash[ch]` = AGE[ch] <= SHORT[ch] are in the Referee engine (`src/engine.v`), not in `src/edge_ts.v`: they
  need only edge_ts's report pulses, SHORT is the engine's image configuration (P + 37 / 38, stored since
  slice 1), and edge_ts keeps its proof untouched. All of it starts from registers and the pulses: nothing
  depends on the instruction. In the Player it is 0 and removed.
- **Snapshot** (`src/snapshot.v`): each slot (head and q1) keeps a 12-bit taint record beside its entry:
  the 8 short bits as captured and an OPEN mask, all 1 at the capture. In every cycle in which channel ch
  reports an edge, every slot with OPEN[ch] set ORs `ash[ch]` into its short bit of ch's latest kind (the
  entry's own last_fall) and clears OPEN[ch]: the entry captured in that very cycle, a shifted q1 and the
  released head after a REL that emptied the queue included (`tc_close`, applied to each slot's next
  value). An empty q1 is closed too, harmlessly: a capture writes its whole record.
- **Tags** (`src/engine.v`): TSGET also loads the tag's channel (TC), its short bit (TS) and OPEN (TO: the
  snapshot's OPEN[ch] and the edge is ch's latest); while TO, an edge of TC closes it (TS |= ash, TO <- 0),
  in the load cycle too. As for YOUNG after the timing fix, the bits TSGET can load are computed for all 8
  registers in parallel and the instruction only selects one: the TSGET path gains a mux and a gate. No
  valid snapshot: TS = TO = 0 (the model's tag without an edge, never tainted; F is 1 anyway).
- **JUDGE issue:** tainted = TS or (TO and AGE[TC] <= SHORT[TC]), from registers. FX / FY become FX or the
  taint (so a tainted end is flagged, CAN'T TELL); an old end SEEN since RUN must be untainted for the M
  answer, the pre-RUN order path (2.M (O2)) does not use the taint, a young end must be untainted; the flag
  JUDGE's one-end-pre-RUN rule needs both ends untainted (`model_v1._judge`, `_m_side`).
- **Branch flags:** none. (U is the dropped bit stuffing's flag; Z is the Player's CRC, slice 11; W comes
  with slice 8.) The tight loop of the chip after the timing fix, fetch -> branch -> next pc, is untouched.
- Model: `BUILT = 7`; the wrapper also reports AGE, the short bits and each tag's taint, and the lockstep
  compares them every cycle. `test/tools/test_wrapper_spike.py` runs the spike's F regressions through the
  wrapper: review 9's F3 (an edge latched during the RUN check uses the image's SHORT; a runt right after
  the start at six placements; the negative control, a fixed SHORT of 5, gives the wrong VIOLATION), T4 (the
  hardware form equals the level definition, fuzz) and the hardware form equals the 16-edge history it
  replaced: 10 more tests.
- Lockstep: `lockstep_f_taint_old_young_and_open` (directed, SHORT 10 / 5 written into the configuration
  words, which the test assembler leaves 0): the trigger's level read right after the capture (open, short:
  Y tainted), an old clean end against a young one (the M answer), an old end tainted by a 3-cycle pulse (no
  M answer, flagged, reporting and flag JUDGE), the trigger's level read later (clean, exact);
  `lockstep_i2c_fm_referee` now runs with the taint on (its program writes `.tshort`; 1-5 cycle glitches).
  12 tests at three sizes.
- Formal: `snap` proves the taint record from the spec (a capture copies the short bits with OPEN = 1 and
  the capture cycle's edges already close it; afterwards OPEN[ch] falls exactly when ch reports an edge and a
  short bit rises only there, for ch's latest kind, when the level was short). Engine `prove`: the taint is
  TS or (TO and AGE <= SHORT); a tainted end gives no PASS or VIOLATION and is flagged (a reporting JUDGE,
  or a flag JUDGE when that end is SEEN); AGE counts as specified; a short bit rises only with an edge of its
  channel; no taint without a valid snapshot. Slice 6's M properties now require untainted ends (the
  induction step found the old ones false under F, as it should).
- X-start reset check: 79 control registers, 0 X at the slice's commit; the check's list did not yet name the
  new registers. Extended with slice 8 (AGE, the short bits, the taint tags, the snapshot's taint records): 0 X.
- Mutants (11, each restored after): ash as `<` instead of `<=`, AGE not saturating, the short bit
  without the level after it, the snapshot close ignoring ash, closing the wrong kind, the tag's own close
  missing, TSGET's OPEN ignoring this cycle's edge and FX without the taint fail the lockstep (most within
  seconds: the taint state is compared every cycle); an old SEEN end ignoring the taint passed every
  lockstep test until `lockstep_f_taint_old_young_and_open` was written, which fails it. FX without the
  taint and ash as `<` also fail engine `prove` on their own.
- **Area and timing:** from the hardening run of this slice (README).

## Slice 8 as built

- **Where it lives:** `src/snapshot.v`, next to the queue it marks. TWIN comes from the image's configuration
  words P + 33 .. P + 36 ({fall, rise}, 6 bits each, stored since slice 1); the snapshot gets `now` and the
  two TWIN vectors from the engine. Flag W of the head (`sn_w`) is a flip-flop, so the branch condition mux
  (`br_flag`, code 14 / 15) only gains an input from a register: the fetch -> branch -> next pc loop, the
  chip's tightest path after the timing fix (+2.61 ns), gets one wider mux and nothing else.
- **Before side** (at a trigger's acceptance, cycle r): w = the largest TWIN of this cycle's trigger edges
  (a max over at most 8 values); each latest edge of a channel that is not a trigger channel, not stale,
  2 .. w cycles old (8 subtractions of the latched timestamps from `now`, from registers) makes the pending
  trigger's `pw` 1. It is kept until the capture in r + 2.
- **After side:** each slot (head, q1) keeps W and its trigger's age (`hd_wa` / `q1_wa`: 3 in the cycle
  after the capture, +1 per cycle, saturating at 127, so a window of at most 63 cycles closes by itself). In
  every cycle an edge of a channel that is not one of the slot's trigger channels (the entry's tm_r | tm_f),
  with the slot's age <= TWIN[that channel][that direction], sets the slot's W. The capture cycle (age 2)
  marks the captured entry; a shift carries q1's W and age into the head; the released head after a REL
  that emptied the queue keeps being marked. A lost capture keeps nothing (no snapshot to read).
- **The two one-cycle relations** (the fifth review's finding 1): the mark is set in the edge's report cycle
  k and is the register a BR in k + 1 reads; WAITP on inputs 12-15 reads edge_ts's s2, the stage edge_ts
  reports from, so a `waitp` that ends on an edge ends in its report cycle.
- Model: `BUILT = 8`; the wrapper reports the head's W and the lockstep compares it every cycle (and the pc,
  so the branch reads the same W). `test/tools/test_wrapper_spike.py` runs the spike's W regressions through
  the wrapper: the after side (any edge of another channel), the before side (the trigger's own window), the
  trigger's own channel never counts, every open snapshot marked, review 9's F5 (TWIN in force from the
  first cycle, four placements, and its negative control), the fifth review's two one-cycle relations (they
  hold, and shifting either breaks the I2C referee) and the I2C referee testing W only after every window
  has closed: 11 more tests.
- Lockstep: `lockstep_w_windows_before_after_and_queued` (TWIN written into the configuration words, which
  the test assembler leaves 0): one CH1 edge per event at -9 .. +10 cycles from the trigger and a CH0 fall 2
  cycles after it, with the expected W computed in the test from the spec's rule (before: 2 .. TWIN[CH0]
  [rise]; after: 2 .. TWIN[CH1][the edge's direction]; 0-1 apart: ORD; own channel: never) and checked
  when every window has closed: 21 of 21 agree with the model and the RTL, and a stale edge that reads 3
  cycles old through the timestamp's wrap never counts; then 30 random events with
  triggers 4-15 cycles apart (q1 queued, released heads) and edges of CH1-CH3 around them.
  `lockstep_i2c_fm_referee` now runs with W on (its program sets `.twin` and branches on `jw`). 13 tests.
- Formal: engine `prove`: P-W1 (in a report cycle the level WAITP sees is already the new one). `snap`:
  P-W2 with ghosts (the cycle each pending / head / q1 trigger was accepted, from a counting `now`), so the
  window age is measured independently of the hardware's counter: the ages agree until saturation; while the
  head stays, an edge in its window makes W 1 in the next cycle, W never falls and rises only so.
- X-start reset check: 95 control registers (slice 7's and slice 8's added: AGE, SHBR / SHBF, the taint
  tags, the snapshot's taint records, `pw`, the slots' W and ages), 0 X.
- Mutants (10, each restored after): the before side counting an edge 1 cycle away (ORD), counting the
  trigger's own channel, the after side counting the own channel or swapping the directions' windows, the
  capture's age 2 instead of 3, the capture cycle's edges not marked, q1 never marked, the released head not
  marked, and the branch reading W as 0 fail the lockstep (the directed test, the random programs or the
  I2C referee); the before side ignoring the stale bit passed until the directed test got a CH1 edge
  65,539 cycles before the trigger (3 cycles old through the 16-bit wrap), which fails it.
- **Area and timing:** from the hardening run of this slice (README).

## Slice 9 as built

- **`tnow r`** is TSGET with e = 3 (no new opcode). It writes r <- NOW of its issue cycle with F = 0, O = 0
  and the current epoch, in both engines (the Player too, as the model). In the Referee it also loads the
  tags: a new NOW tag, VALID, YOUNG, SEEN, not OLD-OK, no taint. It is not a read of the snapshot: RESYNC's
  read mark is unchanged. The test assembler (`tools/refasm.py`) gets the `tnow X|Y` alias.
- **JUDGE with a NOW tag** (cycle 1, from registers only) takes the NOW path instead of M and the SEEN
  rule (`model_v1._now_side`): it answers only with Y = NOW and X an edge from a valid snapshot, not missed
  (fresh, or OLD-OK), not ORD, of Y's epoch, SEEN, untainted, **still its channel's latest edge** (slice 7's
  OPEN bit of the tag: the liveness check) and **Y's NOW tag still valid** (F = 0: review 10, N1). X's
  register then still holds X, and its **live** stale bit (edge_ts's, now, not the capture's: review 9, F1;
  the tag keeps X's channel and edge kind to read it) decides: stale: m = +8,192; fresh: m = NOW - X, refused
  if <= 0. The answer is one-sided on the long side (max VIOLATION / min PASS, never max PASS / min
  VIOLATION); anything else, and X = NOW, is CAN'T TELL with FX.
- **The configuration words now reset to 0.** Found by this slice's test: with a pin idling high right after
  reset, its first edge came before the image was written, and the short bit was computed from an unwritten
  SHORT: unknown in simulation (random on silicon, which the spec tolerates, but the X could reach a
  verdict). TWIN and SHORT reset to 0, as the model's image (72 flip-flops gain a reset); written as
  before, reset as the last step.
- Model: `BUILT = 9`; the wrapper reports the NOW tags and the lockstep compares them every cycle; the M
  tags are compared for the Referee only (the Player's are tied to 0 and nothing reads them; the model's
  Player would load NOW tags on `tnow`). `test/tools/test_wrapper_spike.py` runs the spike's T regressions
  through the wrapper: the long side only while the level lasts and its no-liveness negative control,
  review 9's long waits (up to 63,750 cycles), review 10's N1 (a NOW kept across an epoch reuse is refused;
  positive and negative controls), and the UART and SPI referees reporting a stuck line before its end edge
  (with their negative controls): 34 more tests.
- Lockstep: `lockstep_t_tnow_long_side_liveness_and_live_stale` (trigger CH0's fall, X = it, `tnow Y` after
  150 cycles or when CH0 rises, and again after 16,368 more cycles while CH0 stays low): lows of 50 and 120
  cycles have ended (CAN'T TELL with FX), a 300-cycle low after a 17,000-cycle idle (the rise register stale,
  X fresh: X's own kind's stale bit) gives max VIOLATION / min PASS with the exact m (160), a 17,000-cycle
  low gives the same and then m = +8,192 from the live stale bit; each event starts poisoned and runs `tnow`
  then RESYNC first, which must leave the poison. 14 tests at three sizes.
- Formal: engine `prove`: T1 (`tnow` writes NOW, F = O = 0, and the tags), the NOW path's one-cycle safety
  (an answer is one-sided with m > 0 and FX = FY = 0, otherwise flagged; X = NOW, a level that ended (not
  OPEN) or an invalid NOW tag never answers; never a max PASS or a min VIOLATION), T2 in the direction
  soundness needs (OPEN implies no edge of the tag's channel since TSGET loaded it: a ghost). Slices 6-8's
  JUDGE properties now exclude NOW tags, and two Player properties allow `tnow`'s F = 0 and NOW.
  T3, the tick-level theorem with an arbitrary wait from the capture to the TNOW, is tested in the model
  (directed tests with waits up to 63,750 cycles, review 11's fuzz) and in the lockstep, on top of the
  one-cycle properties above.
- X-start reset check: 98 control registers (the NOW and kind tags added), 0 X.
- Mutants (10, each restored after): no liveness check, the capture's stale bit instead of the live one,
  and `tnow` writing the timestamp fail the lockstep; m <= 0 accepted, the NOW tag's validity ignored, X = NOW
  answered, the NOW path ignoring the taint or SEEN pass the lockstep and fail engine `prove`; `tnow` counted
  as a read and the other kind's stale bit passed both until the directed test got the poisoned start and the
  idle before the 300-cycle low, which fail them.
- **Area and timing:** from the hardening run of this slice (README).

## Slice 10 as built

- **Stats for all 16 bounds** (`src/engine.v`): count-only counters PASS, VIOLATION, CAN'T TELL and
  **poisoned** (16 bits, saturating) per bound; a poisoned verdict counts as poisoned only (ISA v1 P), so
  the CAN'T TELL counter is the measurement's own. Every reporting JUDGE counts (any push mode); a flag
  JUDGE does not. Min / max of m stay on bounds 0-3 (and skip a one-sided m, as since slice 6). The host
  latches any bound (`'S'` slot 0..15, 4 bits: `src/host_port.v` takes the command's byte bits 11:8) into a
  6-word shadow and reads it with `'s'` idx 0..5 (pass, viol, indet, min, max, poisoned; min / max read 0
  for bounds 4-15); `'Z'` clears any bound. +16 x 4 x 16 bits of counters (the spec's estimate: 768 more
  flip-flops, about 37,600 um2, 3.1% of the core): measured by this slice's hardening run.
- **The G pin, the non-PASS pulse** (`src/engine_sys.v`): global word 7 = {enable, viol_only, length - 1,
  pin}. Every reporting JUDGE whose verdict is not PASS (VIOLATION only with viol_only; a poisoned answer
  is CAN'T TELL; a flag JUDGE never) loads a 5-bit counter with the length, from its cycle 2; the pin is
  high while the counter is not 0 (so `length` cycles from the cycle after the verdict, restarted by the
  next one). The pin's own config nibble must be owner 3 (unused otherwise) and push-pull, so no engine
  can own it; both engines' RUN checks refuse the image otherwise (`g_cfg_ok` in `claims_ok`). It is
  driven only once the Referee has had a RUN start, as every engine pin.
- Model: `BUILT = 10` (every switch of the tag's model is now on except slice 11's A and C2). The
  lockstep reads all 6 shadow words of random slots 0..15; the random programs now enable G in half of
  their configurations (sometimes on a pin not configured for it, so the RUN checks must refuse), and the
  pads are compared every cycle. `test/tools/test_wrapper_spike.py` runs the spike's stats / G tests
  through the wrapper (every bound counts and min / max for bounds 0-3; the pulse on the chosen pin; the
  refused configuration): 3 more tests. `tools/refasm.global_image` takes `g=(pin, length, viol_only)`.
- Lockstep: `lockstep_stats_16_bounds_and_g_pulse`: JUDGEs on all 16 bounds (PASS, VIOLATION and CAN'T
  TELL), the first 8 of each event poisoned; every slot latched and read (6 words), three cleared and read
  again; the pulse on a uo pin (length 5) and then VIOLATION-only on a uio pin (length 16); last, an
  enabled pulse on a pin owned by engine 0: the RUN check refuses. 15 tests.
- Formal: engine `prove`: the stats property for any of the 16 slots (each counter changes only by a
  reporting JUDGE of that slot with that verdict, poisoned only into the poisoned counter, and every
  poisoned one counts), the pulse's inputs come only from a reporting JUDGE's cycle 2; engine_sys: the
  pulse pin is driven only while enabled, configured and after the Referee's RUN, never an engine's pin,
  high exactly while the counter runs, the counter's load / count-down / restart. Two pad properties
  ("an unowned pin is never driven / never changes while an engine runs") now except the pulse pin: the
  induction step found its start at the Referee's RUN.
- X-start reset check: 100 control registers (the G pulse's counter and `ran` added), 0 X.
- Mutants (12, each restored after): a poisoned verdict counted as CAN'T TELL, stats only for bounds 0-3,
  a flag JUDGE counting, the shadow's poisoned word read from CAN'T TELL, a clear that keeps the poisoned
  count, G ignoring viol_only, a pulse one cycle short, a pulse not restarted, the G configuration check
  ignored, and G counting a flag JUDGE fail the lockstep; the pulse pin driven before the Referee's RUN
  passes the lockstep and fails engine `prove`; min / max kept for every bound (bounds 4-15 sharing bounds
  0-3's registers) passed both until the directed test gave bounds 4-15 the mirrored pair (m = -gap) and a
  property said a min / max changes only by a JUDGE of its own bound; both now fail it.

## Slice 11 as built

Built 15 December, the last feature before the freeze (now 30 December). Hardened green in run 49918900436
(16-17 December): +2.34 ns at the slow corner, hold +0.099 ns at the fast corner (+0.065 before, the margins
in `src/config.json` raised), 56.8% of the core (53.8% before), DRC / LVS / antenna clean, precheck, and
gate-level tests from all five starts.

- **A, both engines** (`src/engine.v`): SRO (SHO, PULL, LDSR) and SRI (SHI), 16 bits each, 0 at RUN. CMP and
  PUSH read SRI, or SRO with `o`: one 2:1 mux in front of the byte select.
- **C2, the Player only:** L, POLY, the tap, inv and flag Z. Nothing of it is in the Referee (constant 0): there
  CRCP and BSC do nothing, `sho p, crc` sends data and Z reads 0. `bsc .., ones` sets bit 15 down to POLY's lowest
  set bit (POLY | -POLY); with POLY = 0, which the spec does not define ("load POLY first"), all 16, as the model.
- **Timing:** Z is a flip-flop (the branch mux gains one register input, as W did). Its next value needs no 16-bit
  zero test after the fetch: "L << 1 is 0" and "L << 1 equals POLY" come from registers and the fetched
  instruction only selects. A small static estimate on the synthesized netlist (typical corner, no wires; a
  comparison, not a sign-off), from the fetch to the SRAM address: the Player 2.14 -> 2.15 ns, the Referee
  2.16 -> 2.37 ns. No CRC or shift-register cell is on the Referee's path (its Z is constant 0): the 0.21 ns
  comes from a different mapping of the same logic and more load on the shared instruction bits. CMP's C is
  at 1.4 ns, L / Z at 1.7 ns. The hardening run decides.
- **C3 (bit stuffing) is not built** (dropped 2 December). Its encodings stay reserved: `sm` = 2 and 3 act as
  data (the tap included), BSC's `st` is ignored, U reads 0. The wrapper's new switch `C3` says so; no slice turns
  it on.
- Model: `BUILT = 11`. The lockstep compares SRO, SRI, L, POLY, the tap, inv and Z in every cycle.
- **Firmware that relied on one shared register,** found and ported: `i2c_controller.s` (the command dispatch is
  `cmp .., o`), `spi_cpha0.s` and `spi_cpha1.s` (the end marker is `cmp 0xFF, o`). All three had the host spread a
  byte over two FIFO bytes; now a byte goes in after a marker and comes back as itself, so `referee_host.spread` /
  `gather` are gone. `uart_tx.s`, `uart_rx.s` and the referee programs were not affected. Five test
  programs that pushed or compared an LDSR constant got the `o`.
- Lockstep (23 tests): `lockstep_shift_and_crc_random_programs`; `lockstep_crc_against_long_division`
  (CRC-15/CAN, three CRC-16s, CRC-5/USB, CRC-8, both parities, sent and received, against a polynomial division
  that is itself checked on the published check values; a frame with one flipped bit gives Z = 0);
  `lockstep_uart_8e1_tx_and_rx` (the spike's programs as written, wrong parity and low stop bits included);
  `lockstep_spi_full_duplex_engine_to_engine` (the spike's SPI controller on the Referee against its target on the
  Player, four modes); `lockstep_source_flag_and_no_crc_unit_on_the_referee`. Chip test
  `player_full_duplex_with_crc` (gate-level part e). 23 chip tests.
- Formal: engine `prove` gained which instructions write SRO / SRI and their next values, the byte CMP and PUSH
  read, L's one-bit step, CRCP, BSC's tap / init / inv, the bit `sho p, crc` puts on the pin, when L stands still,
  Z == (L == 0) and what a BR on Z or U reads. `formal/interval.sby` is unchanged and behaves as before (`path` and
  `pair4` pass, the negative control `path_last` fails as it must): the judging path was not touched.
- The assembler (`tools/refasm.py`) refuses what the chip does not have (added after the independent review):
  bit stuffing on both engines, the CRC unit on the Referee.
- X-start reset check: 82 control registers (the new ones included), 0 X.
- Mutants (19, in a copy of the tree, each restored and compared after): `o` ignored or inverted, SHI taking
  SRO's bits, SRO refilled with 0, `sho .., crc` shifting SRO or feeding the tap, L shifted the other way,
  `inv` ignored into L or on the pin, the ones init wrong (two ways), Z read as 0 or wrong when POLY comes in,
  the reserved sm and tap values acting, the Referee sending L, RUN not clearing L: all fail the lockstep. Two
  of the 19 make the same mistake in the RTL and in the model (`ones` = 0xFFFF, `inv` not applied into L), and
  only the polynomial division catches those. Four were also run through engine `prove`, which no longer
  proves: each stops at one of the new assertions.
- **Area** (Yosys, IHP typical, before place and route, without the SRAMs): +12,770 um2 for the whole chip in
  the flow used for the slices above (446,240 -> 459,010), +6,856 without its delay buffering (378,003 ->
  384,859: Player +5,157, Referee +1,533); +68 flip-flops (SRO / SRI 16 in each engine, the CRC unit 36).
  Scaled as before (x1.39), about 0.8-1.5% of the core. The spec estimated 4,600 um2 for A, C1, C2 and C3
  together.
- **Hold margin:** `PL_RESIZER_HOLD_SLACK_MARGIN` 0.1 -> 0.2, `GRT_RESIZER_HOLD_SLACK_MARGIN` 0.05 -> 0.15 in
  `src/config.json` (SRAM step 2 met hold with +0.065 ns at the fast corner). Its effect shows in the next
  hardening run.

## Review 11 fixes and the REL timing path (9 December)

The milestone review of slices 1-10 (independent, adversarial) found no wrong verdict: 16 million
cycles of random programs and waveforms through the model, every PASS / VIOLATION checked against the
true interval of the edges its tags name (0 wrong of 34,031), and 480,000 cycles of NOW / M / epoch-heavy
programs with the RTL compared to the model every cycle (no difference). What it found, and what changed:
- **H1 (the chip):** `src/host_port.v` still refused `'S'` / `'Z'` slots above 3 and `'s'` idx 5 (the
  v0.3 limits), so slice 10's counters for bounds 4-15 and the poisoned word could not be reached from
  the pins; the engine lockstep drives engine_sys directly and the chip tests used slots 0-1 only. Now
  slot 0..15 and idx 0..5. New chip test `stats_slot15_through_the_host` (firmware
  `firmware/engine/stats_slot15.s`): judges on bound 15, compares slot 15's counts and the poisoned word
  with the streamed verdicts, clears slot 15, and checks slot 16 / word 6 are refused; with the old limit
  it fails. `Host.stats` and `tools/referee_host.py stats` read all six words.
- **V1 / V2 (proof gaps):** the M and NOW properties said "these conditions give an answer" but not "an
  answer needs these conditions": dropping YOUNG from the M answer, or "X not missed" from the NOW answer,
  passed `prove`. Two converse properties (stated from the tags, not from the `jm_*` / `jn_*` wires) now
  fail both mutants at the new assertions.
- **V3 (harness):** `formal/engine_formal.sv` drove a 2-bit stats slot into the 4-bit port, so host
  clears of slots 4-15 were never checked; now 4 bits, and the review's two clear mutants fail `prove`.
- **D1:** stale and over-claiming text in the README, the write-up, `docs/info.md`, `isa.yaml` and
  `docs/isa-timing.md` (rows 29-33 added for slices 6-10).
- **Timing (run 48212126635, slices 1-10, +0.83 ns at the slow corner, 78.9%):** the slowest 353 paths
  ran from the pc copies through fetch, REL's decode and the queue's pop / n1 / cap_hd logic into the
  select of all 360 head / q1 flip-flops, through a chain of ten size-1 placement buffers. `src/snapshot.v`
  now computes both next values from early signals (n, capture, the entry) and lets `rel` pick last
  (`(* keep *)` cut nets). Same function: a Yosys equivalence check of the module against 02dcae1 proves
  all 1,416 points, and a deliberately wrong variant fails it. The next paths
  in that build: `out_val0` +1.21, the next-pc loop +1.22.

## The ISA v1 referees on the RTL (10 December)

No RTL change. Until now the I2C Fast-mode, SPI and UART referees (`spike/firmware`) were checked
against the truth only on the model; on the RTL the I2C one ran in lockstep without a truth check.

- **Engine lockstep, three tests** (`test/engine/tb_engine.py`, `lockstep_referee_*`): each program
  on the RTL's Referee, RTL = model every cycle, from a fresh RUN per traffic mix, on the spike's own
  traffic generators; every JUDGE made raw (as the spike tests do), the host pops one slot per cycle,
  and the verdicts the RTL gives go through the spike's own oracle and `check()` (a PASS or VIOLATION
  must name a pair of edges the oracle found, with the answer its true interval gives). I2C: legal
  traffic (every event answered, no VIOLATION), intervals down to 50%, 1-5 cycle glitches (TSTS with
  A, TRIGQ seen). SPI: legal mode 0 with another target's activity while CS is high, mode 3 down to
  40%, CS low for 20 / 45 / 80 us (only the 80 us frame reported by `tnow`, while CS is low). UART at
  115200: exact baud, 5% slow and 5% fast (each caught), low runs of 19 and 25 bits (only the 25-bit
  one reported). Variant A: 2,372 verdicts in about 85 s; the 1,662 that claim something (PASS, VIOLATION, or an
  unflagged CAN'T TELL) each match the true interval, the other 710 are flagged or poisoned and
  are CAN'T TELL, as `check()` requires (489 of them in the I2C glitch run). The old `lockstep_i2c_fm_referee`
  is folded into the I2C test.
- **Chip test** (`test/test.py`, `referee_i2c_fast_mode_through_the_pins`): the I2C program as
  written, loaded over the host UART, the spike's traffic on ui_in[4] / ui_in[5] mid-cycle; the
  counters of the nine rule slots and LOST read through the host must equal the reference model's
  verdicts on the same waveform, which the test first checks one by one with the oracle (RTL: 810
  verdicts; at gate level a shorter waveform and four slots). This checks the chip's verdicts per
  rule slot, not one by one. The FIFO overflows here (nothing can
  drain it at this pace through the host UART); the counters do not depend on it.
- **Mutants** (each undone after its run): TRIGQ ignoring its level (lockstep I2C and
  SPI, chip test), the UART program without J and the I2C program without tHD;DAT's J (the model
  makes the same mistakes, so only the oracle on the RTL's verdicts can catch them: it does), SCL one
  cycle late at the chip top (the chip test). All caught.
- **Gate level in four parts** (`test/gl_parts.py`, `gds.yaml`): run 48285742617 had about 7 hours
  of gate-level tests per start on a normal runner and lost three half-jobs to slow runners; each
  power-up start now runs in four parts of about 110 minutes. The new chip test is `skip=GL`, so
  Tiny Tapeout's X-start job (every test in one job, 306 minutes) does not grow, and `gl_parts.py`
  names it, so it runs in the four power-up starts.
  (Since 12 December, SRAM step 2: every start, X included, runs in six parts, and that test is
  `skip=SLOW_GL`, like the other slow tests; see test/README.md.)
- **Variant chip tests build again** (`test/Makefile`): with REFEREE_WORDS / PLAYER_WORDS /
  STATS_MINMAX set, the build directory came out as three words (`$(foreach)` joins with spaces), so
  `make` failed for variants B and C before any test ran; the engine lockstep was not affected. With
  that fixed, three chip tests that read the min / max counters now expect 0 on variant C, which has
  none (found by the review of this change).

## Timing fix (3 December, between slices 2 and 3)

The first hardening of slice 1 (run 46853949136, Referee 112 / Player 96) used 63.2% of the core and
missed 60 MHz at the slow corner by 0.14 ns, on paths that all start and end at the
Referee's pc. The next-worst paths had +1.0 ns and started at the same flip-flop. In the worst path:

| Part | Delay (slow corner) |
| --- | --- |
| pc copy and 5 fan-out buffers in a row | 4.4 ns |
| bank mux and bank select | 1.4 ns |
| one fetched bit (the pin field of `waitp`) that also drives the datapath | 5.4 ns |
| pin select, wait decision, next pc | 2.3 ns |
| the next-pc net to all copies | 2.1 ns |

Cause of the first part: the per-bank pc copies drove nothing, because synthesis had moved every bank
onto one address register (write-up, bug ledger row 33).

What changed (no change in behaviour, cycle for cycle):
- **The read ports use explicit muxes** over constant-index word wires (`prog_w`, `mux16`), so the copies
  survive synthesis. This also covers the readback port.
- **Two fetch-address copies per bank**, one per half of the instruction word. Each address bit now drives
  about one 16-word x 8-bit mux.
- **The next-pc logic has its own bank select** (`pc_sel`, `instr_n`), so it no longer waits for nets that
  drive the datapath.
- **`src/config.json`:** the placement density target and the setup-slack margins of the timing repair (a
  separate commit). By default the repair stops at +0.05 ns (+0.025 ns after routing), so it never aimed at
  the +1 ns the green rule asks for.

Cost before hardening: +10 flip-flops in the Referee, +9 in the Player, about 1% of each engine's area.
**Result (hardening run 47125009922, 3 December, variant A with slices 1-2):** +2.92 ns at the slow corner
(it was -0.14), 64.2% of the core, 1 h 54 min, precheck passes. The gain is the RTL change, the config change
and newer tools together (Tiny Tapeout moved to LibreLane 3.1.0.dev8 and a newer PDK that day); they were not
measured apart. An earlier run that day (47121094212) stopped in placement because synthesis had used an
output pad cell as a buffer; `src/config.json` now excludes those cells.

The gate-level test with every flip-flop starting at X failed in the three chip tests that run the Player:
four of its pc bits stayed X through reset (simulation only, proved on the netlist; write-up, bug ledger row
34). The next pc now goes through a kept net (`pc_nxt`), and reset / start, hold and issue are the last step in
front of the pc and all its copies.

**Result with that fix (hardening run 47214949132, 3-4 December, commit 1600240, variant A with slices 1-2):
every check of the green rule passes for what is built so far.** +2.50 ns at the slow corner, 64.4% of the core,
1 h 51 min, DRC, LVS and antenna clean, precheck passes. The gate-level tests pass from all five starts (X, 0, 1
and two random seeds: 16 passed, 2 skipped each). 83 max-slew violations remain at the slow corner (178 in the
run before). The gate-level jobs took 3.4 to 5.2 hours; GitHub stops a job at 6 hours, so the later slices may
need these tests split over more jobs.
