# ISA v1 spike: candidates sized by firmware, on the model only

Status: **closed with the ISA v1.0 tag (1 Dec); the spec is `ISA-V1-DIFF.md`, this file is the
working record** (19 Nov: the owner's decisions of 17 and 18 Nov, including
those of 18 Nov evening after the fifth independent review, are built; findings 12-17; 27 Nov: the
seventh review's findings fixed and `tnow` prototyped, finding 18; the spec diff in `ISA-V1-DIFF.md`
is the ISA v1.0 text, tagged `isa-v1.0` on 1 Dec after the tenth review). This folder is the spec
and its model; RTL v1 is being built from it, slice by slice (`docs/rtl-v1-plan.md`). As of 6 Dec:
slices 1-3 (memory sizes, image format 5, the v1 decode, the snapshot queue and poison) are in the RTL and `isa.yaml` carries the
v1 encodings; the rest is in this model only. Decided on 2 Dec: Referee 112 words (128 as variant
B), queue depth 2; C3, the CAN programs and the symmetric option dropped (B went on 18 Nov). This folder holds:

| File | What |
| --- | --- |
| `isa_v1.yaml` | copy of `isa.yaml` with the candidates (fields, enums, instructions) |
| `gen.py`, `isa_tables_v1.py` | the encoding tables, made with the project's generator |
| `asm_v1.py` | copy of `tools/refasm.py`; `diff tools/refasm.py spike/asm_v1.py` = the assembler changes |
| `model_v1.py` | copy of `tools/refmodel.py`; `diff tools/refmodel.py spike/model_v1.py` = the behaviour of every candidate |
| `bench.py` | pure-Python test bench: models, wires, bus devices, one clock cycle at a time |
| `firmware/` | the programs, written against the model |
| `tests/` | `python3 -m pytest spike/tests -q` |
| `rule_slots.py` | hardware rule slots, the measured alternative to the snapshot queue (finding 11) |
| `tests/test_ref_i2c_slow.py` | slow edges: a spec-level oracle against what the pads see (findings 13, 14, 16), the second review's H1-H5 as regression tests |
| `tests/test_ref_i2c_gate.py` | the three coverage measurements (owner, 18 Nov) on a fast and a slow declared bus |
| `tests/test_ref_i2c_strict.py` | the strict soundness fuzz: every verdict's X and Y mapped back to the wave's edges (`python3 spike/tests/test_ref_i2c_strict.py 1200` for the big run) |
| `tests/analog_i2c.py`, `tests/test_ref_i2c_analog.py` | the fifth review's analog checker (continuous time, RC / linear segments, Schmitt pads, `envelope_class`) and its findings as regressions (stopfall, runt, bounce, dissect, wtiming; envelope fuzz: `python3 spike/tests/analog_i2c.py N` for a big run) |
| `ISA-V1-DIFF.md` | the spec diff the spike produces: the ISA v1.0 text (tagged 1 Dec; planned for 21 Nov) |

The output of the spike is the ISA v1 spec diff (for `docs/isa-timing.md` section 0b), the
firmware, and the two tables at the end of this file.

## The rule

Each candidate below goes into the model. Then the firmware is written against the model. A
candidate stays only if **at least two real programs use it**, where a real program is one from
the lists below that passes its test on the model. A test written only to exercise a feature does
not count. At the end this file holds two tables: words per program, and "used by" per candidate.

## Programs

Emulation (the "Player" side):

| Program | Exists in v0.3 | Needs |
| --- | --- | --- |
| UART TX / RX, 8N1 | yes (18 / 16 words) | nothing new |
| UART TX / RX, 8E1 | no | parity |
| SPI controller, modes 0-3 | yes (29 / 28 words for CPHA 0 / 1) | separate shift registers (no byte spreading) |
| SPI target, modes 0-3 | no | separate shift registers |
| I2C controller (100 / 400 kHz, repeated START, stretching) | yes (63 of 64 words) | separate shift registers, second loop counter |
| I2C target (24C02-style EEPROM) | no | separate shift registers |
| CAN 2.0A frame TX and RX with ACK | no | CRC-15, bit stuffing, second loop counter |

Referee side:

| Program | Exists in v0.3 | Needs |
| --- | --- | --- |
| I2C tSU;DAT | yes (10 words) | guard band |
| I2C Fast-mode, all nine rules (tSU;DAT, tHD;DAT min and max, tLOW, tHIGH, tHD;STA, tSU;STA, tSU;STO, tBUF) | no | trigger on any edge of a set of channels, which edge triggered, line level at the trigger, guard band |
| UART bit timing (start-bit width, bit-to-bit edges against the baud tolerance) | no | trigger on any edge, guard band |
| SPI timing (CS-to-SCK setup, SCK high and low, data setup, CS hold and deselect) | no (`spi_referee.s` since 17 Nov) | trigger on any edge, level-qualified trigger, which edge triggered, guard band |

## Candidates

Opcode space: 5 bits. 0x00-0x17 are used; 0x18-0x1B were reserved for the bitstream unit; 0x1C-0x1F
are free. Operand space: 11 bits.

| # | Candidate | Encoding | State added (per engine) |
| --- | --- | --- | --- |
| A | **Separate shift registers.** `sho` shifts SRO out; `shi` shifts into SRI. `pull` and `ldsr` load SRO; `push` and `cmp` read SRI. | no new opcode | +16 flops (SRO 16, SRI 16; the spike reports whether any program needs more than 8 bits of either) |
| B | **Second loop counter.** `ldrc imm[, rc1]`, `loop a[, rc1]` | one operand bit each | **dropped (owner, 18 Nov evening): one program used it** |
| C1 | **Wider branch field.** Address `a` grows to 7 bits (programs up to 128 words) and the branch condition `c` to 4 bits (room for the new flags below). BR uses all 11 operand bits | re-encodes BR, JMP, LOOP | +1 pc bit |
| C2 | **CRC / parity register** (Player only). 16-bit LFSR `L`, left-aligned polynomial `POLY`, fed in wire order with each bit `sho` sends or `shi` samples. `crcp imm[, hi]` loads the polynomial. `bsc ...` sets the tap (off / sho / shi), clears or presets `L`, and sets the stuffing mode. `sho p, crc` sends `L`'s top bit and shifts `L`. New branch condition Z: `L == 0` | opcodes 0x18 (`crcp`), 0x19 (`bsc`); one mode bit in `sho` | about 40 flops |
| C3 | **Bit stuffing.** A run counter on the tapped bit stream; new branch condition U: "the run has reached N" (N = 5, either level, for CAN; N = 6, ones only, for USB). `sho p, stuff` sends the complement of the last bit without touching SRO or `L`; `shi q, stuff` samples a bit without touching SRI or `L` and sets C if it equals the last bit (a stuff error) | mode bits in `sho` / `shi`; part of `bsc` | about 6 flops |
| C4 | NRZI on `sho` / `shi` | one bit in `bsc` | 2 flops. Low-speed USB only, which is first on the cut list: not implemented unless USB is attempted |
| D | **Per-bound guard band.** Bound word 2 becomes `{n_lo[3:0], 0, is_max, width[9:0]}`; `n_lo` is signed. PASS and VIOLATION test against `n_lo` and `n_lo + width` (the v0.3 `inexact` bit is `width = 1`). The assembler computes both from the rule and one declaration per bus | bound table layout; assembler directives `.bus`, `.bound ... from/to` | 10 flops in the JUDGE pipeline (Referee only) |
| E1 | **Trigger on a set of edges.** `trig` takes a channel mask and an edge kind (rise / fall / any) | operand bits of `trig` | about 6 flops (Referee only) |
| E2 | **Snapshot tests.** `tsts ch, what`: C <- the level of channel `ch` after its last edge in the snapshot, or "the trigger was this channel's rise / fall"; A <- 1 if that answer is ambiguous (the edge is order-ambiguous with the trigger, or flagged). New branch condition A | opcode 0x1C | about 12 flops (Referee only): the levels and trigger edges kept in the snapshot, and A |
| **Q** | **Snapshot queue** (finding 11): `rel` pops; a loss marks the next snapshot (gap), which poisons when it is reached | none (hardware only) | **depth 2 (owner, 18 Nov: measured identical to depth 4 per rule)**, about 14,000 um2; depth 1 and 4 runnable for the tables |
| J | **A verdict as a branch condition** (finding 3): `judge b, flag` | the unused fourth value of JUDGE's push field | 2 flops. **In the model (17 Nov)**: every classification of the stateless I2C referee (finding 16), the 1.5-bit class in the UART referee (finding 12) |
| W | **Close-edge windows** (findings 14, 16): `.twin ch, wn, rise / fall / any` (image configuration since review 9; opcode 0x1A until then) and branch flag W ("an edge of another channel came within the later edge's window, before or after the trigger") | 4 image words; branch code 14 / 15 | about 90 flops at depth 2. **In the model (17 Nov; symmetric since 18 Nov)** |
| **P** | **Poison** (the soundness fix, findings 1, 10 and 11): a lost trigger sets `poisoned` (when the first snapshot after the loss is reached); while it is set every JUDGE answers CAN'T TELL. `resync` clears it, but only while the program holds the snapshot it last read; `desync` sets it | opcodes 0x1D, 0x1E (could share one) | 2 flops (Referee only). **In the model** |
| K | **Level-qualified trigger** (findings 2 and 10): a second trigger term, `trigq mask, edge, ch, level` | opcode 0x1F | about 10 flops (Referee only). **In the model** |
| L | "A trigger was lost" as a branch condition | - | **dropped: P does the same job in hardware, and firmware cannot forget to check it** |
| M | **An old timestamp is an answer** (finding 3; owner, 18 Nov: MUST): one tag bit per timestamp, "seen since RUN"; a stale edge is certainly before a young one (J), and a reported interval from a stale edge seen since RUN is at least 8,192 cycles (one-sided verdict) | none (tags + JUDGE) | about 30 flops + a 16-bit subtract. **In the model (18 Nov evening)**; ISA-V1-DIFF 2.M has the soundness argument; finding 17 |
| F | Short-level taint: a timestamp next to a level that, as sampled, lasted SHORT[ch] cycles or less is flagged, which forces CAN'T TELL; SHORT per channel (`.tshort ch, n`, image configuration since review 9; opcode 0x1B until then), derived by the assembler from the `.line` (2.F) | 2 image words | 90 flops at depth 2 (hardware form, review 7 S2). **In the model (owner, 17 Nov; per channel 18 Nov evening)**; findings 15, 17, 18 |
| G | Non-PASS pulse on a chosen output pin | global config word 7 | a few flops. **In the model (owner, 17 Nov)** |
| H | Timestamp prescaler | - | default cut (decided on 23 Nov) |
| I | `call` / `ret` | 2 opcodes | only if two programs overflow without it |
| T | **`tnow r`**: r <- NOW; a JUDGE from an edge to NOW, one-sided, only while the edge is its channel's latest (ISA-V1-DIFF 2.T) | TSGET e = 3 (no opcode) | about 2 flops. **In the model (27 Nov, Part B)**; finding 18 |

## Findings so far (13-17 Nov)

1. **State kept across bus events is unsafe when events can be lost.** The first I2C Fast-mode
   referee (`firmware/i2c_fm_referee.s`, 47 words) triggers on every edge of SDA and SCL and keeps
   two one-bit states in the loop counters ("a START is waiting for its SCL fall", "the bus is
   idle"). On legal traffic it judges every event of eight rules correctly
   (`tests/test_ref_i2c.py`, first test). But one event takes about 14 cycles (230 ns) to handle,
   and an event that arrives inside that window is lost (the chip counts it). After a lost START or
   SCL fall the state is out of step, and the next SCL fall is judged as tHD;STA against an SDA
   fall that was not a START: a verdict about the wrong pair of edges. Fixed by finding 10; the
   test that showed it now has to pass.
2. **Short intervals are exactly the ones whose end event gets lost.** With SDA edges as triggers,
   an SCL rise that follows an SDA change by less than the handling time is lost, so a tSU;DAT
   violation is the case least likely to be judged. A device that changes SDA 100-200 ns after SCL
   falls loses every tHD;DAT event (third test: 0 of 257 judged, LOST saturated), though no
   verdict is wrong.
3. **Consequence for the candidates.** A referee program should be stateless (decide everything from
   the snapshot it holds) and should not use the start edge of an interval as a trigger. Two new
   candidates follow, to be tried next:
   - **J: a verdict as a branch condition.** `judge b, flag`: no push, no stats; C <- PASS,
     A <- CAN'T TELL (valid two instructions later, because JUDGE is two cycles). With a bound
     "min 0 ns" this is "did this edge certainly come after that one", which is how a program
     can tell a START from a data change, or whether SDA moved during this SCL low period,
     without remembering anything.
   - **K: a level-qualified trigger.** Trigger on an edge of one channel only while another
     channel is at a given level (SDA edges while SCL is high = START and STOP). Data edges then
     never trigger, so they cannot push out the SCL rise that ends tSU;DAT.
   - **L: "a trigger was lost" as a branch condition.** The hardware already keeps this bit
     for the verdict header. If firmware can branch on it, a program that does keep state can
     throw the state away after a loss and wait for the next START before it judges anything
     that depends on it.
   - **M: an old earlier edge is an answer, not a blank.** Today a timestamp older than 273 us
     forces CAN'T TELL. For a minimum bound that is far shorter than 273 us the true answer is
     PASS (tBUF after a long idle bus is the everyday case). This needs the "stale" flag kept
     apart from the "missed" flag, and care right after reset, where "stale" does not yet mean
     "old".
4. **Stats slots.** There are four, and the report needs nine rules: either three passes over the
   traffic with different rule groups, or count-only slots for bounds 4 and up. To decide in the
   spec diff.
5. **tVD;DAT (data valid time, maximum 900 ns) needs to know what comes next.** The spec applies
   it to data and ACK bits, not to the SDA change that prepares a STOP or a repeated START. At the
   SDA edge the program cannot know which it is, so the first version does not judge the rule at
   all (eight of nine). A stateless design can judge it one event later, once the SCL high period
   that follows has ended without a START or STOP.
6. **Candidate A as first modelled breaks two things v0.3 can do** (found by writing the UART and
   SPI programs). `cmp` and `push` read SRI, which only `shi` writes, so a program can no longer
   branch on a byte from the host (`pull; cmp 0x53`, the I2C controller's command dispatch) or
   push a constant to the host (`ldsr 0xFF, hi; push hi`). The 8E1 receiver builds its 00 / FF
   status bytes from line samples to get around it (about 7 words). Fix to try: a source flag on
   `cmp` and `push` (read SRO instead of SRI).
7. **Smaller things the firmware wanted:** a loop counter loaded from an IN byte (a frame length
   from the host); a way to add a sampled bit to the parity register without shifting SRI (the
   parity check costs 4 branch words without it); `^` in assembler expressions.
8. **A v0.3 firmware bug found on the way:** the SPI controller's `waitd HALF; loop` makes SCK one
   cycle asymmetric (8 high / 6 low at a 7-cycle half period). Fixed in the spike's controller;
   the v0.3 files in `firmware/engine/` still have it.
9. **Bugs the review of this folder found in the first version of the model** (all fixed, each with a
   test): `bsc off` could not be assembled (YAML reads `off` as false); "preset to ones" was wrong
   for CRCs narrower than 16 bits; `tsts` could report "not ambiguous" for two trigger edges one
   cycle apart; `trig 1, rise` silently changed meaning from v0.3 (now refused); the guard-band
   test would not have caught a rounding error on the far end of the band.

10. **The soundness fix: a lost event poisons the referee (13 Nov, the owner's rule).** One bit
    in hardware: every lost trigger sets it, and while it is set every JUDGE answers CAN'T TELL
    (reported and counted apart from ordinary CAN'T TELL). Firmware clears it with `resync`, which
    is its statement that its state now depends only on the event it is holding; for I2C that is a
    START or a STOP. Two details the tests forced:
    - `resync` must not forgive an event lost *while the current one was being handled* (the
      first version did, and the wrong-pair tHD;STA verdict came back). So it only clears while a
      snapshot is held and nothing was lost since that snapshot's trigger was accepted. (Since
      finding 11 the rule is a gap mark instead: a loss marks the next snapshot that gets a slot,
      and the poison starts when that snapshot is reached; `resync` vouches only for the snapshot
      the program last read.)
    - a referee must start poisoned (`desync` first): it may be switched on mid-transfer.

    With P, the test that was the known failure passes for both program variants on four traffic
    mixes with violations: **no verdict that is not marked poisoned is about the wrong pair of
    edges.** What P costs is coverage, and that depends on which edges are events:

    | Traffic | P only: every SDA and SCL edge is an event (52 words, 8 rules) | P + K: SCL edges, START, STOP (49 words, 7 rules) |
    | --- | --- | --- |
    | legal, SDA changes 300-800 ns after SCL falls | all judged | all judged |
    | legal, SDA changes 100-200 ns after SCL falls (many real devices) | **92.5% of events not judged** (every data edge is lost and poisons the rest of the transfer) | all judged, nothing lost |
    | intervals drawn down to 70% of their minimum | 54.7% not judged, 328 violations reported | all judged, 691 violations reported |
    | down to 50% of their minimum | 46.9% not judged, 515 reported | 2.7% not judged, 968 reported |
    | down to 30% of their minimum | 88.0% not judged, 135 reported | 64.3% not judged, 428 reported |
    | down to 10% of their minimum | 94.8% not judged, 70 reported | 88.3% not judged, 159 reported |

    (Measured on 13 Nov, before finding 11 changed what "lost" means and added the receiver rule:
    the current numbers are in finding 11. Each percentage is of the events of the rules that
    variant judges; "all judged" leaves out the first START after power-up, which is poisoned by
    design. tHD;DAT is not judged by P + K yet: it needs candidate J.) The loss that remains with P + K comes from intervals shorter than the
    handling time, about 250 ns: gross violations, under 40% of a 600 ns minimum. They are counted
    (LOST) and never misjudged, but they are not reported as VIOLATION either. Lowering that is
    the performance goal: a shorter path from edge to `rel`, and a resync point more often than
    START / STOP.
    Also by construction: RUN starts poisoned (a program that never says `resync` never gives a
    verdict), and `resync` only counts for the snapshot the program last read. In the table,
    "judged" includes ordinary CAN'T TELL answers (too close to the bound, or edges too close to
    order). (A coverage gap noted here on 13 Nov, a data hold under about 2 cycles poisoning the
    program, was closed by the receiver rule of finding 11.)
    The second reviewer fuzzed both programs with 300 random and glitchy waveforms each (intervals
    down to 1% of their minimum) and found no unpoisoned PASS or VIOLATION that contradicts the oracle.
    Smallest sound design: **P alone is enough for soundness (2 flops, 2 instructions) and replaces
    L. K is what makes the instrument useful on real buses. J is needed for tHD;DAT. M is still
    open.**

11. **Legal traffic must never poison; event loss measured against a gate (14-17 Nov).**
    - **A data hold time of 0 ns is legal in I2C**, and to the chip it is an SDA edge and an SCL
      edge too close to order. The program now follows the I2C receiver rule: UM10204 requires
      every device to hold SDA internally for at least 300 ns "to bridge the undefined region of
      the falling edge of SCL" (note to tHD;DAT in the bus-line characteristics table), so an
      SDA edge at or after SCL's fall is a data change, never a START or STOP. So when the event
      is SCL's fall and an SDA edge sits next to it, the protocol state moves on; the one verdict
      that uses the ambiguous edge may be CAN'T TELL. When the event is an SDA edge the chip saw
      while SCL was still high, with SCL falling a cycle later, the program loses track instead
      (poison until the next START or STOP): the fourth review (17 Nov) found that reading this
      case as data too dropped a START or STOP from the program's state and gave a later START
      the wrong rule; a regression test now covers it. Measured on
      legal traffic with data hold 0, 0-33, 0-100 and 0-800 ns: no lost event and no poisoned
      JUDGE (apart from the first START after RUN, which is poisoned by design).
    - **"Lost" now means "in no snapshot".** An armed edge reported one cycle after an accepted
      trigger is inside that snapshot (flagged as too close to order), so it is not lost and
      does not poison; the program sees it through flag A.
    - **Candidate Q, a snapshot queue.** Events that arrive while the previous one is being
      handled wait instead of being lost. A loss (queue full) marks the next snapshot; the
      poison starts when that snapshot is reached, so verdicts about earlier events stay valid.
      The gate is "under 5% of violating intervals of at least 5 cycles get no verdict":

      | Mix (data hold 0-800 ns) | depth 1 (no queue) | depth 2 | depth 4 |
      | --- | --- | --- | --- |
      | intervals down to 70% of their minimum | 0 of 742 | 0 | 0 |
      | down to 50% | 0 of 1043 | 0 | 0 |
      | down to 30% | 347 of 1302 (26.7%) | 0 | 0 |
      | down to 10% | 1178 of 1541 (76.4%) | 0 | 0 |
      | down to 2% (165 intervals under 4 cycles in this mix) | 1046 of 1281 (81.7%) | 67 of 1281 (5.2%) | 0 |
      | **all mixes** | **43.5%** | **1.1%** | **0%** |

      One extra snapshot (depth 2, about 14,000 um2, 1.2% of the core) passes the gate overall and
      on every mix down to 10% of the minimum; depth 4 (about 42,000 um2, 3.5%) leaves nothing
      unjudged in these mixes. Intervals under 4 clock cycles are below the minimum level length
      the proofs assume: no sampled design can judge them, and the tables list them separately.
      (The model, being cycle-exact, does judge them; the chip must not claim to.)
    - **Hardware rule slots** (`rule_slots.py`; every rule checked in hardware on every edge, no
      firmware) leave nothing unjudged on any mix and also judge tHD;DAT, but 8 slots cost about
      83,000-218,000 um2 (6.9-18% of the core; some sizes assumed). **Chosen: the queue at depth 2,
      the smallest design that passes the gate over all mixes**; depth 4 if the gate is read per mix
      (the owner decides on 23 Nov).
    - **Throughput is a second limit** (found with the SPI referee): every SCK edge is an event,
      and the program keeps up with SCK half periods of 14 cycles or more (about 2.1 MHz), at depth
      1 and 2 alike. A queue absorbs bursts, not a faster steady rate.

12. **The owner's decisions of 17 Nov, built on the model** (each with a test and a negative control):
    - **Queue depth 4 was the design** (depth 2 since 18 Nov: finding 16), and **REL clears the last-read mark**: four pops without a
      read at depth 4 no longer let `resync` vouch for an unread snapshot (the 2-bit epoch hazard).
    - **A's fix, `o` on `cmp` / `push`:** the UART RX 8E1 drops from 42 to 33 words; CAN TX branches
      on a host marker with `cmp 0, o`.
    - **J, `judge b, flag`:** C <- PASS, A <- CAN'T TELL at the end of the cycle after issue (the
      second instruction after the JUDGE may branch). The P + K I2C referee now judges **tHD;DAT** at
      the next SCL rise, only when J says SDA's last edge did not certainly come before this low
      period's SCL fall: every oracle tHD;DAT event answered on legal traffic with holds from 0 ns,
      no wrong pair on the mixes and a 90-waveform fuzz (random and glitchy) per variant at depths
      1, 2, 4. J does not apply the poison (it is an order test; finding 14 needs that).
    - **D, the `.bus` declaration** (ISA-V1-DIFF 2.D has the formulas and their argument), declared
      by the I2C referee and a new **UART timing referee** (23 words: every run >= 1 bit - tol, one-bit
      low runs <= 1 bit + tol; stateless, `resync` at every event; legal / +-5% baud / glitch fuzz;
      the first version also judged high runs and called a legal 1.3-bit idle gap a violation).
    - **Stats** for all 16 bounds (count only; min / max for 0-3) and **G**, the non-PASS pulse pin.
    - **CAN 2.0A TX (65 words) and RX (120 of 128 words; 125 without B since 18 Nov evening)** pass against protocol devices: C3 and B
      have their second users (ISA-V1-DIFF 2.C3; B lost its I2C user on 18 Nov: finding 16).
13. **Slow edges make g = 0 unsound, and the derived guard fixes it.** On a model where the pads
    see each edge where it crosses a threshold anywhere in the declared [vil, vih] range (since 18 Nov;
    until then anywhere in its 30%-70% crossing, an assumption the second review showed false for
    LVCMOS33 pads) on an RC or linear edge (186 ns RC rises), the I2C referee with g = 0 gives wrong
    verdicts on every mix (tHIGH PASS on 35.1 cycles against 36, ...); with the guard derived from
    its `.bus`, none. The guard is sound under the assumptions stated in ISA-V1-DIFF 2.D (a1)-(a5).
14. **Slow edges also move edges across each other at the pads.** A data change right after a slow
    SCL fall is seen before SCL falls (a START or STOP to the chip), and a data change that starts
    just before SCL's rise with a slow SDA rise is seen after it (found while building the model).
    Both read as START / STOP gave unpoisoned wrong pairs. Fixed with W: `twin ch, n` sets how late
    channel ch's edges may arrive (from the `.line`), the hardware marks a snapshot whose trigger was
    followed by another channel's trigger edge within that window, and the program (holding the
    snapshot until the window has closed) loses track instead of reading START / STOP; plus a J
    check against SCL's last rise. A firmware-only version ("is any event queued behind the head?")
    cost 26% of the 10% mix (late handling sees later events too) and was dropped. Cost on the mixes
    at depth 4: gate 202 of 5909 (3.4%) overall, 10.3% on the 2% mix. 64 of 64 words.
15. **F costs the gate on the mixes with short levels.** With the taint, the 10% and 2% mixes (levels
    down to 5 and 2 cycles) lose 69 and 150 more violating intervals of 5 cycles or more: 421 of
    5909 (7.1%) overall with W, over the 5% gate. The owner decides between excluding intervals next
    to a tainted level from the gate (they are below the proofs' assumptions anyway) and a lower
    threshold (not measured).

16. **The I2C referee is stateless; the receiver rule is a definition (18 Nov, the owner's decisions).**
    - **Every verdict is decided from the current snapshot** (timestamps, levels, trigger edges, J's
      order tests on guarded bounds, flags A and W), and the program says `resync` after reading each
      event: an ambiguous event skips its own verdicts and nothing cascades. RC0 / RC1 are gone. At an
      SCL fall the rule (tHD;STA or tHIGH) is read as "the last SDA edge since SCL's last rise that is
      certainly 300 ns or more before this fall is a fall (a START)" (ISA-V1-DIFF 2.P). 96 of 96 words
      on 18 Nov (102 since the fifth review's fixes; the Referee has 112 or 128 words since 18 Nov evening).
    - **Option A (owner):** the UM10204 receiver rule ("a device must internally provide a hold time
      of at least 300 ns for the SDA signal ... to bridge the undefined region of the falling edge of
      SCL") is a DEFINITION: an SDA change that SCL's fall follows within 300 ns is a data change with
      a negative hold (tHD;DAT, "or tHD;STA if a START was intended"), never START / STOP; its verdict
      uses the guard band (never PASS on a true negative hold); `.rx` refuses a bus on which the
      referee could misread it (ISA-V1-DIFF 2.R).
    - **Close-edge windows are symmetric** (the second review's H1-H5): `twin ch, wn, rise|fall|any`
      per channel and direction; W = the trigger is close to any edge of another channel, before or
      after it; the five holes are regression tests. `.bus` declares the pad threshold range
      (`vil, vih`), and the windows and guards come from it (the second review's (a1) finding).
    - **Measured** (three measurements, depth 2): per rule, nothing is unjudged on either declared bus
      outside the truly ambiguous cases (the 300 ns band, the end edge's window, the stale first START;
      slow-bus tLOW 53.1% -> 0%); first gross START / STOP violation reported or truly ambiguous: fast
      bus 96.3% (target 95%; superseded: 94.4% at the tag, finding 17 and write-up ledger row 29), slow bus 65.7% (missed: most of the slow misses are inside bound 12's own
      guard band, the fifth review found: corrected in finding 17);
      poisoned JUDGEs after an ambiguity: 0 (was 3,007 / 7,588). The assembler lists the bounds that
      cannot be judged on a bus (slow bus: tSU;DAT). Strict fuzz (X / Y mapped to the wave's edges):
      1,200 waveforms, whole-cycle and slow-edge, depths 1 / 2 / 4, glitches: 0 failing, 320,933
      verdicts checked.
    - **Open (closed by finding 17, M):** the first tHD;STA after RUN or after 273 us of idle bus was not
      judged (SCL's last rise is stale).

17. **The fifth independent review's findings, fixed (18 Nov evening, the owner's decisions; ISA v1.0).**
    - **The 300 ns window is OUR definition** (motivated by UM10204 Rev. 6 Table 10 note [3]; Rev. 7.0
      replaced it in the Standard / Fast / Fm+ table with Table 11 note [2], and Hs-mode keeps a
      receiver-side note without a number, Table 13 note [3]; quoted in ISA-V1-DIFF 2.R): an SDA fall in it is one
      VIOLATION naming both rules, bound 10 "tHD;STA|tHD;DAT"; an SDA rise in it is CAN'T TELL (a STOP
      followed 200 ns later by SCL's fall is legal; the review's `stopfall.py` case gave a VIOLATION).
    - **M** (2.M): sparse traffic (transactions 1-10 ms apart), a 1.1 ms read of 0x00 bytes and a 300 us
      clock stretch: unjudged legal events 47.1% -> 0.2% and 22.7% -> 1.2%; the first tHD;STA of every
      transaction judged (0 -> 100%); only the tBUF of a START after > 273 us idle is left.
    - **The short-level taint per channel** (2.F), from the declared rise / fall time (7 cycles on the
      fast bus, 20 on the slow one, formula in 2.F); runts the pads see are CAN'T TELL (the review's
      `runt.py`); tSP is a definition (spikes under 50 ns removed shortest first: `bounce.py` right);
      the claim is now "sound on any traffic within the declared bus envelope: edges complete,
      monotonically, within the declared rise/fall time, and levels reach VIL/VIH" (E3 corrected by
      review 7: a runt turns back exactly once; finding 18); the review's
      `dissect.py` case (a bounce inside an SDA fall the pads never see) is outside it, and right when
      the fall is declared as slow as it is. Envelope fuzz on the review's analog checker
      (`tests/analog_i2c.py`): 0 failing inside the envelope (600 glitchy waves: 89 inside; 300 legal
      waves with 20-400 ns driver pulses: 192 inside). Strict fuzz, 1,200 waveforms, half sparse:
      0 failing, 292,824 verdicts.
    - **The two one-cycle relations of W** written into the spec (2.W) with their RTL v1 properties
      (P-W1, P-W2); the review's `wtiming.py` is a regression with both negative controls.
    - **B dropped** (CAN RX rewritten with one counter: 125 words, not a v1 program; C3 then has one
      v1 user: for the owner). **Referee 112 or 128 words** (image format 5, 8-bit addressing).
    - **Measurement 2 as three numbers** with exact definitions (ISA-V1-DIFF section 3): fast bus,
      depth 2: (i) strict band 89.8%, (ii) + the 18 Nov extension 94.4%, (iii) + "u" by the proof
      94.4% (no gross violation lies inside the proof's ordering window; the 18 Nov "u", by the verdict
      rule, gives 96.3%); depth 4: 92.6 / 97.2 / 97.2%. Slow bus: 43.5 / 51.9 / 51.9%; its misses are
      mostly inside bound 12's guard band (26 of 52), not "edges ~11 cycles apart".

18. **The seventh independent review's findings, fixed (27 Nov), and `tnow` (Part B, the owner's change
    gate).** Each in ISA-V1-DIFF with "review 7":
    - **F1 (blocker), the envelope:** E3 now reads "every excursion that leaves [0, bot] either reaches
      top monotonically, or turns back exactly once and returns monotonically below bot; each segment
      no slower than the declared edge; mirror for falls" (bot = min(0.3, vil), top = max(0.7, vih));
      the false parenthetical is gone, (a1) of 2.D agrees. The review's d1 (a STOP rise dithering below
      30% after the pad saw it: a wrong-pair tBUF PASS) and d2 (a multi-turn SCL runt: an unflagged
      tLOW VIOLATION) are OUTSIDE (`analog_i2c.envelope_class` counts the turns); with one turn they are
      inside and right. Regressions in `test_ref_i2c_analog.py`.
    - **F2, a judge-channel mux change between RUNs:** a reporting JUDGE flags (CAN'T TELL) every
      timestamp not SEEN since execution started; an order test (J) may use a not-SEEN end only as "at
      least 64 cycles before" a SEEN one (exact below 64), both not SEEN: CAN'T TELL. The review's
      `m_mux.py` is a regression (no VIOLATION; negative control: the VIOLATION), and so is an order
      test that answered about the old line (`test_f2_*`). Coverage cost: 0 on every measurement (the same numbers with the rule on and off; it costs the first interval of a rule whose earlier end came before execution started, which these mixes do not have).
    - **S2, the taint in hardware form:** per channel a 6-bit level age, per register a short bit, per
      queued snapshot and tag a copied short bit and an "open" bit: equal to the model's former
      16-edge history at every JUDGE of the test mixes (90 flops at depth 2). M3, M4, S1 (the additive
      TSHORT formula everywhere, slow bus 20), S3 (SEEN cleared when the RUN check passes), S4 (stale
      text; the yaml's machine / flags / tags / stats are v1), S5 (the Referee runs CRCP / BSC as NOP,
      Z / U read 0), N3 (tSP: earliest of equally short spikes first), the UM10204 wording, claim 5.
    - **`tnow` (2.T):** `tnow r` = TSGET with e = 3 (no new opcode): r <- NOW; a JUDGE from an edge
      to NOW answers only while that edge is still its channel's latest, one-sided (max VIOLATION / min
      PASS), with u = 2 (the level lasted more than m - 2d > m - 1 cycles, d the capture window).
      Two programs: the SPI referee's tCSL (CS low at most 50 us) and the UART referee's stuck line (a
      low run at most 20 bits, 174 us at 115200), each reported while the line is still low.
      Both report while the line is still low (no end edge needed), at depths 1 / 2 / 4, with legal
      traffic never reported and a negative control (no liveness check: a wrong VIOLATION). Cost: no
      opcode, about 2 flops; +13 / +11 words. **Gate: GO** (two real programs); the owner decides.
    - **Verified 27 Nov:** full suite 345 passed (single process); `gen.py --check`; envelope fuzz 800
      analog waves, 459 inside the envelope, 0 failing (86,394 claims); strict whole-cycle fuzz 600
      waves (half sparse, half glitchy, depths 1 / 2 / 4), 0 failing (144,964 claims); measurement 2
      and both old gates unchanged from 19 Nov.

19. **The ninth independent review's findings, fixed (27 Nov evening).** Regressions with negative
    controls in `tests/test_review9.py` (the review's two fuzz harnesses copied as `r9_*.py`):
    - **F1, `tnow` after a long wait:** the NOW path uses edge_ts's LIVE stale bit of X's register, not
      the capture's, and refuses m <= 0 (waits of 35,000+ cycles gave max PASS / min VIOLATION).
    - **F2, registers never loaded:** X / Y reset to F = 1 (a JUDGE with no TSGET gave a VIOLATION).
    - **F3 / F5, TWIN and SHORT are image configuration** (`.twin` / `.tshort`, 6 image words, format 5,
      P + 39): in force before the RUN check, so no edge or trigger in the first cycles uses RUN's old
      defaults (a runt right after a mid-traffic RUN gave a tLOW VIOLATION on legal traffic; W was off
      for an SCL rise 2-3 cycles after the start). TWIN / TSHORT the instructions are gone (0x1A /
      0x1B reserved again); the I2C referee is 96 words (was 102), the UART referee 34, the SPI referee 63.
    - **F4, E3's runt band:** a runt from high turns back above 0.3 (from low: below 0.7); a dip into
      (vil, 0.3] is a complete spec pulse the pads may not see: outside (it gave a wrong-pair tHIGH PASS).
    - **F6, REL's released head** written out (the `tnow` programs read it). **F7, the 2-bit epoch:** a
      capture that reuses epoch e invalidates the tags of epoch e (a kept timestamp gave a wrong M PASS
      and an exact VIOLATION four events later).
    - S6.1-S6.10 in the yaml; **S6.11:** the SPI tCSL is reported once per frame (owner decides).
      The formal properties RTL v1 carries are one table (ISA-V1-DIFF 2.V).
    - Result: full suite 380 passed; envelope fuzz 800 waves, 0 failing inside the envelope (~77,000
      claims inside; the 9 wrong pairs are all on waves outside it); strict whole-cycle fuzz 600 waves,
      0 failing (153,916 claims).

20. **The tenth independent review (1 Dec), the last before the ISA v1.0 tag: one finding, fixed.**
    **N1, a `tnow` kept across four captures:** a capture that reuses the 2-bit epoch invalidated the
    NOW tag too (F7), but the NOW rule read only X's tags, so a TNOW taken BEFORE X's capture was
    answered as NOW - X (max VIOLATION / min PASS on a 200-cycle level). The NOW rule now also requires
    Y's NOW tag valid (F = 0, not invalidated): only then did the TNOW come after X's capture. The
    shipped SPI / UART referees (`tnow Y; tsget X; judge` back to back) were not exposed. Regression,
    positive and negative controls in `tests/test_review10.py`; the REL / RESYNC yaml text brought up to
    date (m1, m2), 2.T and the formal table (T3, P-E1) state the condition (m3, m4).

## Results

(filled in as programs pass their tests on the model)

| Program | v0.3 words | v1 words | Candidates used |
| --- | --- | --- | --- |
| UART TX, 8N1 (`uart_tx.s`) | 18 | 18 | none |
| UART RX, 8N1 (`uart_rx.s`) | 16 | 16 | none |
| UART TX, 8E1 (`uart_tx_8e1.s`) | - | 22 | C2 |
| UART RX, 8E1 (`uart_rx_8e1.s`) | - | 33 (42 before the A fix) | A (`push o`), C2, C1 (branch on Z) |
| SPI controller, modes 0-3 (`spi_controller.s`) | 29 + 28 (one file per CPHA) | 26 (one file) | A |
| SPI target, modes 0-3 (`spi_target.s`), up to 4.29 MHz SCK | - | 39 | A |
| CAN 2.0A TX (`can_tx.s`): **dropped 2 Dec** with C3 | - | 65 | A (`cmp o`, `push o`), C1 (U), C2, C3 |
| CAN 2.0A RX (`can_rx.s`): **not a v1 program** (over the 96-word Player; the Referee has no CRC unit); dropped 2 Dec | - | 125 (model, 128-word Player) | A (`push o`, `cmp o`), C1 (U, Z), C2, C3 |
| I2C Fast-mode referee, P only (`i2c_fm_referee_p.s`): eight of nine rules, every edge an event, three states in RC0 (comparison) | - (one rule: 10) | 56 of 128 | E1, E2, P |
| I2C Fast-mode referee (`i2c_fm_referee.s`): **stateless**, eight of nine rules + "tHD;STA\|tHD;DAT", events = SCL edges, START, STOP; `.bus` / `.rx`; close-edge windows; the 300 ns window as our definition; M; per-channel taint | - | 96 of 128 (16 spare at 112; 102 before review 9 made `twin` / `tshort` image configuration) | C1, D, E1, E2, F, J, K, M, P, R, W |
| SPI timing referee (`spi_referee.s`), modes 0 and 3: tSU, tCH, tCL, tCSS, tCSH, tCSD; tCSL max at a timeout (`tnow`) | - | 63 of 128 (50 without tCSL) | A (`cmp o`), E1, E2, K, M, P, T |
| UART timing referee (`uart_referee.s`): runs and one-bit low runs against the baud tolerance; a stuck line at a timeout (`tnow`); `.bus`; stateless | - | 34 of 128 (23 without) | C1, D, E1, E2, F, J, M, P, T |

Every row passes a bus-level test in `tests/` against a device model written from the protocol,
not from the firmware, with negative controls (a bit time 3% off, the wrong clock phase, an SCK
just above the stated limit, each of which must fail), and the UART and SPI pairs also run engine
to engine on two models wired together.

| Candidate | Used by | Verdict |
| --- | --- | --- |
| A separate shift registers (+ `o`) | SPI controller, SPI target; `o`: UART RX 8E1, CAN TX, CAN RX | stays. No program needs more than 8 bits of SRO |
| B second loop counter | none since 18 Nov evening (CAN RX, P-only referee: one counter) | **dropped** |
| C1 wider branch field | the 102-word I2C referee, the 65-word CAN TX on the 96-word Player; new conditions in five programs | stays |
| C2 CRC / parity register | UART TX / RX 8E1, CAN TX (CAN RX: model only) | stays |
| C3 bit stuffing | CAN TX (CAN RX: 125 words, not a v1 program) | one v1 program since 18 Nov evening: **dropped (owner, 2 Dec)**, with the CAN programs and the symmetric option (+5.5-6.5% area) |
| D guard band + `.bus` | I2C referee, UART timing referee | two programs: stays |
| E1 / E2 | I2C, SPI, UART referees | stays |
| J verdict as a branch condition | I2C referee, UART timing referee | two programs: stays |
| K level-qualified trigger | I2C referee, SPI referee | stays |
| W close-edge windows | I2C referee | soundness mechanism: the owner decides |
| R the 300 ns window as our definition (`.rx`; an SDA fall in it: "tHD;STA\|tHD;DAT", a rise: CAN'T TELL) | I2C referee | the owner's decisions of 18 Nov (option A, revised in the evening): in |
| M old timestamps, F per-channel taint | I2C, SPI, UART referees (M); I2C, UART (`tshort`) | the owner's decisions of 18 Nov evening: in (MUST) |
| T `tnow` (an edge -> NOW interval at a timeout, one-sided) | SPI referee (tCSL max), UART referee (stuck line) | two programs: passes the change gate (27 Nov; the owner decides) |
| P, Q (depth 2), F, G, stats, Referee 112 / 128 words, Player 96 | - | the owner's decisions of 13-18 Nov: in. 2 Dec: Referee 112 (128 as hardening variant B). 5 Dec: G and the count-only stats are must-haves |
