# ISA v1: spec diff against v0.3 (the ISA v1.0 text)

Status: **ISA v1.0 (1 Dec 2026, after the tenth independent review; its one finding, N1, fixed in 2.T).** Earlier: **19 Nov 2026, the owner's decisions of 17 and 18 Nov (including those of 18 Nov evening,
after the fifth independent review: the 300 ns window's STOP case, M, the per-channel taint, the two
W timing relations, the yaml fixes, the three measurement-2 numbers, B dropped, Referee memory)
implemented; each is marked with its date. 27 Nov: the seventh independent review's findings fixed
(F1 the envelope's E3, F2 a judge-channel mux change between RUNs, M3, M4, S1-S5, N3; marked "review
7"), and `tnow` prototyped against the owner's change gate (2.T). 27 Nov evening: the ninth review's
findings fixed (marked "review 9"): the NOW path's wrap (F1), unloaded registers (F2), TWIN and SHORT
as IMAGE CONFIGURATION instead of instructions (F3 / F5), E3's runt band (F4), REL's released head
(F6), the 2-bit epoch reuse (F7), S6.1-S6.11; the formal properties in one table (2.V).** Everything here was built and tested on the reference model (`spike/model_v1.py`,
`spike/asm_v1.py`, `spike/isa_v1.yaml`). RTL v1 is built from it slice by slice
(`docs/rtl-v1-plan.md`); as of 6 Dec 2026 slices 1-3 (C1, E1, image format 5, the memory sizes, the
snapshot queue Q, poison P, F2, F7) are in the RTL and the rest is in the model only. `diff tools/refmodel.py spike/model_v1.py` is the exact behaviour of every item. After
the tag, changes are numbered diffs (v1.1, ...) under the change gate (owner, 18 Nov).

**The rule (owner, 12 Nov):** an ISA addition used by fewer than two real programs is dropped. A
"real program" is one of the designed-for programs (UART 8N1 / 8E1, SPI 0-3 controller + target,
I2C controller + target, CAN 2.0A TX / RX) or a referee program, passing its own bus-level test
against a device model written from the protocol. Items that are not instructions (soundness
mechanisms, host configuration) are not decided by the count; each says who decides.

**The requirement that overrides everything (owner, 13 and 18 Nov):** no PASS or VIOLATION (or
unflagged, unpoisoned CAN'T TELL) may be about the wrong pair of edges; no VIOLATION on legal
traffic; legal traffic 0% unjudged. **Scope of the claim (owner, 18 Nov evening): sound on any
traffic within the declared bus envelope: edges complete, monotonically, within the declared
rise/fall time, and levels reach VIL/VIH** (precisely, and what lies outside it: 2.F, E1-E4). A runt
(an excursion that turns back exactly ONCE, without crossing the spec level its edge would complete
at, and returns monotonically, each segment no slower than the declared edge: 2.F, E3) is inside the
claim too: the short-level taint flags it. An excursion that turns back twice or more inside
(min(0.3, vil), max(0.7, vih)) (a dither, a multi-turn runt), or turns back after crossing 0.3 (from
high) / 0.7 (from low), is outside (review 7 F1, review 9 F4: such waves give wrong verdicts).

Verdicts: **KEEP** (two programs use it today), **UNPROVEN** (fewer than two today), **DROP**,
**OWNER** (not an instruction: the owner decides).

## 1. Summary

| # | Item | Programs using it today | Verdict | Cost per engine (est.) |
| --- | --- | --- | --- | --- |
| A | Separate shift registers SRO / SRI, with the `o` source flag on `cmp` / `push` | SPI controller, SPI target; the `o` flag: UART RX 8E1, CAN TX (`cmp 0, o` on a host marker), CAN RX | **KEEP** | +16 flops, about 800 um2 |
| B | Second loop counter RC1 | none since 18 Nov evening (CAN RX and the P-only comparison referee rewritten with one counter) | **DROP** (owner, 18 Nov: one program, the two-program rule) | - |
| C1 | 7-bit address, 4-bit branch condition (new flags Z, U, A, W) | UART RX 8E1 (Z), CAN TX (U, 65 words), I2C referee (A, W; 102 words), UART referee (A); CAN RX (Z, U; 125 words: model only) | **KEEP** (the 128-word Referee needs the 7-bit address) | +1 pc bit, branch mux |
| C2 | CRC / parity register (`crcp`, `bsc`, `sho .., crc`, flag Z) | UART TX 8E1, UART RX 8E1, CAN TX, CAN RX | **KEEP** (Player only) | about 45 flops, 2,200 um2 |
| C3 | Bit stuffing (run counter, flag U, `sho / shi .., stuff`) | CAN TX; CAN RX (125 words: fits neither the 96-word Player nor the CRC-less Referee, so not a v1 program) | **OWNER** (18 Nov evening): by the rule C3 has ONE v1 program (CAN TX); kept until the owner decides | about 6 flops |
| C4 | NRZI | none | **DROP** with low-speed USB | - |
| D | Guard band per bound (signed n_lo, 10-bit width) + the per-bus `.bus` / `.line` / `.rx` declaration, the pad threshold range, and the static list of bounds that cannot be judged | I2C referee, UART timing referee (both declare a `.bus`) | **KEEP** (on the never-cut list as well) | 10 pipeline flops + a 20-bit add in JUDGE cycle 2 |
| E1 | `trig <mask>, rise / fall / any` | I2C, SPI and UART referees | **KEEP** | about 6 flops |
| E2 | `tsts ch, level / trise / tfall` (flag A) | I2C, SPI and UART referees | **KEEP** | about 12 flops |
| J | `judge b, flag`: a verdict as a branch condition | I2C referee (every classification: tHD;DAT, tBUF vs tSU;STA, tHIGH vs tHD;STA, the 300 ns window), UART referee (the 1.5-bit class) | **KEEP** | 2 flops |
| K | `trigq`: level-qualified second trigger term | I2C referee, SPI referee | **KEEP** | about 10 flops |
| W | `.twin ch, wn, rise / fall / any` (image configuration since review 9; an instruction until then) + flag W: close-edge windows per channel and direction | I2C referee | **OWNER**: a soundness mechanism, not decided by the count (2.W) | 92 flops at depth 2 (counted in 2.W) |
| R | The 300 ns window as OUR definition (option A, motivated by UM10204 Rev. 6 Table 10 note [3]; revised 18 Nov evening: an SDA fall in it is "tHD;STA\|tHD;DAT", an SDA rise CAN'T TELL), with the `.rx` directive | I2C referee | **OWNER: in** (2.R; not hardware) | none |
| P | Poison: `resync`, `desync`, RUN starts poisoned, header bit 10, own stats counter; REL clears the last-read mark (owner, 17 Nov) | SPI referee (state in RC0); the I2C and UART referees are stateless and say `resync` at every event | **OWNER (13 Nov rule): in** | 2 flops + 4 x 16-bit counters (about 3,100 um2) |
| Q | Event-loss mechanism: **snapshot queue, depth 2** (owner, 18 Nov: measured identical to depth 4 per rule; depth 1 and 4 runnable) | every referee program | **OWNER: in** | about 14,000 um2 |
| - | "Lost" = an armed edge that is in no snapshot | - | follows from P | none |
| F | Short-level taint, threshold per channel (`.tshort ch, n`, image configuration since review 9, derived from the `.line`: 7 cycles fast bus, 20 slow); hardware form since review 7 (S2) | I2C, UART referees (`.tshort`) | OWNER (17 Nov: in; per channel 18 Nov: MUST; 2.F) | 90 flops at depth 2 (counted in 2.F) |
| G | Non-PASS pulse on an output pin | - | OWNER (17 Nov: in; 2.G) | a few flops |
| H | Timestamp prescaler | - | OWNER, default cut | about 10 flops + proof work |
| I | `call` / `ret` | no program overflowed | **DROP** | - |
| L | "trigger lost" as a branch condition | - | **DROP**: P does it in hardware | - |
| M | An old timestamp is an answer: one tag bit per timestamp, "seen since RUN"; a stale edge is certainly before a young one (J), and a reported interval from a stale edge seen since RUN is at least 8,192 cycles; since review 7 (F2) a reporting JUDGE never uses an edge not seen since RUN (2.M) | I2C referee (J9, J14, tSU;DAT, tLOW), UART referee (idle runs, breaks), SPI referee (tCSD, tSU after an idle bus) | **OWNER: in, MUST for RTL v1** (18 Nov; a soundness-and-coverage mechanism, not decided by the count) | about 30 flops + a 16-bit subtract at TSGET |
| T | `tnow r` (TSGET e = 3): r <- NOW; a JUDGE from an edge to NOW, one-sided, only while the edge is its channel's latest (2.T; Part B prototype, 27 Nov) | SPI referee (tCSL max), UART referee (stuck line) | **KEEP if the owner confirms the gate (GO: two programs, 2.T)** | 2 flops + about 40 gates, no opcode |
| - | **Referee program memory 112 or 128 words** (owner, 18 Nov evening: the synthesis estimate decides; model / assembler / image format 5 support both, default 128); Player 96 | the I2C referee (96 words) | **OWNER: in** | +48 / +64 words over the RTL's 64 |

## 2. The diffs

### A. Separate input and output shift registers
- **What:** `sho`, `pull`, `ldsr` use SRO; `shi`, `push`, `cmp` use SRI (16 bits each).
- **Why:** v0.3 programs that send and receive in one byte "spread" each byte over two FIFO bytes;
  the SPI controller for modes 0-3 drops from 29 + 28 words (two files) to 26 (one file), and an
  SPI target (39 words) becomes possible.
- **Defect found by the firmware, fixed (17 Nov):** with SRI as the only source of `cmp` and `push`, a
  program could not branch on a host byte (`pull; cmp 0x53`, the I2C controller's command dispatch)
  or push a constant (`ldsr 0xFF; push`). **Fix, built: a source flag `o` (operand bit 9) on `cmp`
  and `push`: read SRO instead of SRI.** The UART RX 8E1 drops from 42 to **33 words** (it pushes
  its status byte with `ldsr k; push o` instead of building 00 / FF from line samples; its host
  protocol is now D + one status byte 00 good / 01 parity / 02 framing). `cmp .., o` is tested
  (`pull; cmp 0x53, o` dispatch, with a negative control) but no ported program uses it yet: the I2C
  controller and target are not ported. No program needs more than 8 bits of SRO.

### B. Second loop counter: DROPPED (owner, 18 Nov evening)
`ldrc imm, rc1` / `loop a, rc1` are gone (field `rc1`, operand bit 8, freed; LDRC / LOOP are v0.3's
again). Its only designed-for user since the stateless I2C referee was the CAN RX; the owner applied
the two-program rule. Rewritten with one counter:
- **CAN RX** (125 words, was 120): RC0 builds the data byte count from the DLC bits (7, minus 4 / 2
  / 1 for each DLC bit that is 0; DLC3 = 1, i.e. 8 bytes, is remembered in SRO's high byte and read
  with `cmp 0x08, hi, o` after DLC0), and the 8 bits of a data byte are counted by SRO: loaded with
  0xFF00, shifted once per bit by `sho 1, msb` (the CAN pin gets SRO's top bit, always 1: the open
  drain stays released, the bus does not see it), its low byte is 0xFF exactly after the eighth bit
  (`cmp 0xFF, o`). Same tests pass (10 random frames, CRC / stuff errors, engine to engine).
  **It is not a v1 program:** 125 words is more than the 96-word Player, and the Referee (128 words)
  has no CRC unit. So C3 (bit stuffing) has one v1 program, the CAN TX: an open question for the owner
  (2.C3).
- **The P-only comparison referee** (56 words, was 52): RC0 holds three states (0, 1 = a START
  waits for its SCL fall, 2 = the bus is idle), read with two `loop`s that write back what they read.
Cost saved: 8 flops and the operand decode.

### C1. Wider branch field
Address `a` = 7 bits (programs up to 128 words); condition `c` = 4 bits: T, C, E, S as before, plus
Z (CRC register is 0), U (a stuff bit is due), A (the last `tsts` was ambiguous), W (2.W; codes 14
and 15), each with its negation. Re-encodes BR, JMP, LOOP. The 96-word Player and the
112- or 128-word Referee need the 7-bit address whatever else is decided.

### C2. CRC / parity register (Player engine only)
- 16-bit L and POLY. POLY is the polynomial without its top term, left-aligned (CRC-15 0x4599 ->
  0x8B32; parity -> 0x8000). `crcp imm[, hi]` loads POLY.
- `bsc tap[, init][, st][, inv]`: tap = off / the bits `sho` sends / the bits `shi` samples; init =
  keep / zeros / ones (ones = bit 15 down to POLY's lowest set bit, so narrow CRCs work);
  `inv` for CRCs sent inverted.
- `sho p, crc` sends L[15]. Flag Z = (L == 0).
- Opcodes 0x18 (`crcp`), 0x19 (`bsc`). (0x1A and 0x1B were TWIN and TSHORT from 18 to 27 Nov; since
  review 9 both are image configuration, so 0x1A and 0x1B are unimplemented again: NOP, reserved.)
- **On the Referee (no bitstream unit; review 7, S5):** as for every opcode an engine does not
  implement (v0.3's convention: `src/engine.v` decodes it to `default: ;`, a NOP), CRCP and BSC
  execute as NOP; `sho p, crc` / `sho p, stuff` send SRO's bit as plain data (`sm` ignored) and
  `shi q, stuff` samples as plain data; flags Z and U read 0. The assembler cannot tell the engines
  apart, so a Referee program must not use them (none does). Model: `Model(bitstream=False)`;
  test `test_s5_referee_has_no_bitstream_unit`.

### C3. Bit stuffing
A run counter on the tapped stream; `st` = none / can (5 equal bits) / usb (6 ones); flag U = a
stuff bit is due; `sho p, stuff` sends one; `shi q, stuff` samples one and sets C on a stuffing
error. **Used by CAN TX and CAN RX (17 Nov)**, which pass against CAN devices written from ISO
11898-1 (CRC-15 from its pseudo-code, stuffing, ACK) on an open-drain bus: 10 random frames each
way (0-8 data bytes, plus all-0 and all-1 frames for long stuffing runs), engine to engine with a
third node watching, no ACK without a receiver, and a wrong CRC and a missing stuff bit reported
(0x03 / 0x02) and not acknowledged. Details the port found:
- **SOF goes through `sho p, stuff` / `shi q, stuff`** right after `bsc .., zeros, can`: the stuff
  bit after the recessive idle bus is the dominant SOF, and it starts the run as CAN requires; a 0
  fed to a zeroed CRC changes nothing, so leaving SOF out of L is exact.
- **No ALU, so no DLC arithmetic.** The TX takes a host marker before every data byte (`cmp 0, o`
  ends the data: the A fix's first branch on a host byte). The RX builds the byte count in RC0 from
  the DLC bits as they arrive (RC0 <- 7, then `loop` 4 / 2 / 1 times for each DLC bit that is 0; 8
  if DLC3 is 1) and counts a byte's bits with SRO (2.B). RTR frames are not handled by the RX.
- **The RX tags every byte it pushes** (`push o` of 0x01 first): an error can end a frame anywhere,
  and the host must be able to tell a status byte from data. 125 words since B was dropped (2.B).
- The TX's edges are up to 7 cycles late at a data-byte boundary (the `pull` / `cmp` between bits);
  the test's devices accept that, but a real receiver needs SJW >= 1 tq at 500 kbit/s and cannot
  absorb it at 1 Mbit/s (section 5).
- **Since 18 Nov evening (Player 96 words, B dropped): the CAN RX (125 words) is not a v1 program**,
  so C3 has one v1 user (the CAN TX, 65 words). For the owner: keep C3 (6 flops) for the CAN TX and
  the post-freeze CAN referee, or drop it by the rule.
- Not built: arbitration (bit monitoring while sending the identifier), error frames, overload frames,
  remote frames.

### D. Guard band (per bound in hardware, per bus in the source)
- **Hardware:** bound word 2 = `{n_lo[3:0], 0, is_max, width[9:0]}`. n_lo is **signed** (20 bits,
  1/16 cycle): a bound such as tHD;DAT min 0 ns with a guard needs a negative n_lo, and clamping it
  would make VIOLATION unsound. PASS tests against n_lo + width, VIOLATION against n_lo (min bound;
  mirrored for max). v0.3's `inexact` bit is the special case width = 1.
- **Assembler:** n_lo = floor(N - g_minus), width = ceil(N + g_plus) - n_lo; a width over 1023
  (63.9 cycles) is refused, never clipped. g_minus / g_plus are given by hand
  (`.bound i, min, 600ns, 30ns, 50ns`) or derived from the bus declaration:

```
.bus  ppm 100, skew 5ns, vil 0.242, vih 0.606       ; clock tolerance; pad-path skew; pad threshold range
.line SDA, 0, rise rc 2200 100e-12, fall scope 20ns  ; per line: 30%-70% rise and fall times
.rx   SDA, SCL, 300ns                                ; the 300 ns window (2.R)
.bound 0, min, 100ns, SDA any last, SCL rise first   ; tSU;DAT: its two ends, direction and spec level
```

  `vil` / `vih` are REQUIRED (since 18 Nov): the range, as fractions of the bus supply, in which the
  pad switches (the input buffer's guaranteed VIL / VIH: JEDEC LVCMOS33's 0.8 V / 2.0 V on 3.3 V =
  0.242 / 0.606). `rc RP CB` gives 0.8473 x Rp x Cb (ln(7/3) = 0.84730, rounded up) and an RC
  (exponential) edge; `scope T` a measured value and an edge whose shape is not known (the worse of
  linear and RC is taken). An end is `LINE rise|fall|any LEVEL`, LEVEL = `first` / `last` (the level
  the edge crosses first / last: a rise crosses 30% first, a fall 70%), `30`, `70` or `any`. `.line`
  also defines `NAME_TR`, `NAME_TF` and the windows of 2.W (`NAME_RISE_W`, `NAME_FALL_W`, `NAME_W`,
  `BUS_W`), the short-level threshold `NAME_SHORT` and `BUS_SHORT`, `BUS_HOLD` (2.F); `.rx` defines
  `RX_W` and `RX_WAIT` (2.R). Expressions take `max(...)` / `min(...)` (in `.equ`).
- **Bounds that cannot be judged (owner's item 6, 18 Nov):** after assembling, the assembler lists,
  as notes and in `Assembler.unjudgeable`, every min bound N > 0 declared with its ends that cannot
  be judged BY THIS PROGRAM on the declared bus (the note says so: whether a W-flagged or tainted
  interval is skipped is the program's choice; the fifth review's finding 8): different lines and
  the largest violating measurement m_v = floor((n_lo - 32) / 16) < 2 cycles (no VIOLATION
  possible), or every violating interval (2 <= m <= m_v) inside its end edge's close-edge window
  (flag W); same line and m_v <= the line's SHORT (every violation a level that F flags). The test
  reports print the list at the top. On the example slow bus:
  **tSU;DAT** (m_v = 2 cycles, SCL's rise window 10 cycles); on the fast bus: none.

**The guard formulas and why they are sound (for their own review).**
Assumptions: (a1) the pad switches when the line crosses some level in the declared [vil, vih]
(any level, possibly a different one for rises and falls, as a Schmitt input), and each EDGE (an
excursion that goes from one band to the other: E3 of 2.F) is monotonic with the level-to-time map of
an RC edge (`rc` lines) or of an RC or a linear edge (`scope` lines); a runt (E3's one-turn excursion)
is no edge at the spec levels and is covered by the short-level taint (2.F), not by the guard (made
consistent with E3 after review 7, F1); (a2) each line's true 30%-70% transition time is anywhere in [0, the declared one];
(a3) the delay from a pin to the edge sampler differs between any two judged edges (same or
different line, either direction) by at most `skew`; (a4) the chip's clock runs at f(1 + eps), |eps|
<= ppm; (a5) the measured m is within 2 cycles of the pad interval counted in actual cycles (the
v0.3 proof, u = 2).
1. For one edge, let s be the time it crosses the spec level of its end and p the time the pad
   switches. By (a1, a2) e = p - s lies in [e_lo, e_hi] = the extremes over the threshold range,
   the shapes and every true transition time up to the declared one (`edge_offsets`; the range
   always includes 0, since a real edge may be faster than declared: found by the brute force on
   18 Nov). An end with direction `any` takes the union over both directions; LEVEL `any` the union
   over both spec levels.
2. The pad interval in real time is P = S + D, S the spec interval, D = e_end - e_start + d, |d| <=
   skew (a3). So D lies in [D_min, D_max] with D_max = e_end,max - e_start,min + skew and D_min =
   e_end,min - e_start,max - skew.
3. The chip counts P(1 + eps) cycles (a4), i.e. (S + D)(1 + eps) in cycles of the nominal clock the
   bound N was converted with.
4. Min bound, PASS: the rule says PASS only if m - 2 >= n_lo + width >= N + g_plus. Suppose S < N.
   Then the count is at most (N + D_max)(1 + eps) <= N + D_max + ppm |N + D_max| = N + g_plus with
   **g_plus = max(0, D_max + ppm x |N + D_max|)**, and by (a5) m - 2 < count <= N + g_plus:
   contradiction, so S >= N. VIOLATION: m + 2 <= n_lo <= N - g_minus. Suppose S >= N: the count is
   at least (N + D_min)(1 + eps) >= N + D_min - ppm |N + D_min| = N - g_minus with **g_minus = max(0,
   -D_min + ppm x |N + D_min|)**, and m + 2 > count >= N - g_minus: contradiction, so S < N. Max
   bounds are the mirror image with the same g_minus / g_plus. Rounding n_lo down and n_lo + width up
   only widens the band; so does clamping a negative g to 0.
5. Units: every term is converted to 1/16 cycle exactly (Fractions) with the image's clock.

Checked by brute force (`test_guard_derived_from_the_bus_declaration_is_sound`: 12,000 random buses
with pad thresholds inside and outside 30%-70%, linear and RC edges, ends, levels, true transition
times, skews and clock errors; the physics found by stepping the waveform, not from the formulas): no
PASS or VIOLATION contradicts the spec interval. Negative controls (6,000 trials each): g = 0 gives
over 100 wrong verdicts; dropping the skew term, or the ppm terms, gives wrong verdicts; declaring
the old 30%-70% range when the pads really switch at 24%-61% gives wrong verdicts (the second
review's counterexample, a legal tSU;DAT of 100 ns judged VIOLATION, is a test of its own). On the
slow-edge model (`test_ref_i2c_slow.py`: 186 ns RC rises, pad thresholds anywhere in 0.242-0.606, RC or
linear falls, the pad offsets found on the stepped waveform), the I2C referee with its declared bus
gives no wrong verdict on four mixes and a 60-waveform fuzz; the same program with g = 0 gives wrong
verdicts on every mix (tHIGH PASS on a spec interval of 35.1 cycles against 36, ...). That model
samples whole cycles, so it cannot catch a guard error under about one cycle: the unit brute force
covers those.
**Level conventions are an input, not derived:** the I2C referee measures every rule between its
"inner" crossings (an interval's first edge at the level it crosses last, its second at the level
it crosses first: the shortest reading). That is our reading of UM10204 Fig. 38 and has to be
confirmed rule by rule; a correction is a one-word source edit per `.bound`.

### E1. Trigger on a set of edges
`trig <mask>, rise | fall | any` (the assembler defines CH0..CH3 = 1, 2, 4, 8 and refuses a bare
number, so v0.3's `trig 1, rise` cannot silently change meaning). Clears the second term (K).

### E2. Snapshot tests
`tsts ch, level | trise | tfall` (opcode 0x1C). `level`: C <- ch's level after every edge the
snapshot holds; `trise / tfall`: C <- ch's rise / fall is a trigger edge of this snapshot. Flag A
<- the answer is ambiguous (an ORD edge of ch, ch missed, several trigger edges in one cycle, or
another armed edge with ORD). The snapshot keeps `level`, `trig` and `armed`.

### K. Level-qualified trigger
`trigq <mask>, e, ch, lv` (opcode 0x1F): a second trigger term, live only while channel ch's
synchronized level in the edge's report cycle equals lv. For I2C, `trig CH1, any` + `trigq CH0,
any, 1, 1` = every SCL edge plus START and STOP; data edges are never events, so they cannot crowd
out the SCL rise that ends tSU;DAT. Measured effect on legal traffic with SDA changing 100-200 ns
after SCL falls, at queue depth 1: 87.4% of events unjudged without K (the P-only variant), 0.1% with
it (the first START after RUN); at depth 2 both judge everything.

### P. Poison, and the stateless I2C referee (soundness)
- **Requirement (owner, 13 Nov):** no PASS or VIOLATION may be about the wrong pair of edges.
- `poisoned` (1 bit) is set by RUN, by `desync` (0x1E), and when a snapshot with a lost event
  before it becomes the current one. While it is set every JUDGE answers INDETERMINATE, with
  **header bit 10** set (v0.3's L bit, which it replaces) and counted in its own stats counter.
- `resync` (0x1D) clears it only while a snapshot is held and it is the one the program last read
  (same epoch). A loss after that snapshot does not block it; it poisons again when the next
  snapshot arrives. (An unconditional resync was tried first: it forgave an event lost while the
  current one was being handled, and the wrong-pair verdict came back.)
- **The 2-bit epoch hazard is fixed in hardware (owner, 17 Nov): REL clears the last-read mark.**
  `resync` works only after a TSGET / TSTS of the snapshot it holds since the last REL. Test: four
  pops without a read at depth 4, then `resync` leaves the poison set; negative control: without the
  clear it clears it.
- **REL and the released head (review 9, F6; written out because the `tnow` programs depend on it).**
  REL pops the head of the queue and clears RESYNC's last-read mark. If the queue becomes empty, the
  popped snapshot stays readable: TSGET / TSTS read its timestamps, levels, trigger edges, epoch and
  valid bit (valid stays 1) and its SHB / OPEN bits, which later edges still close (2.F), until the next
  snapshot becomes the head. Meanwhile S = 0: WAITS waits, and RESYNC has no effect (it needs S). In
  hardware the popped entry's slot simply keeps its data until a new capture takes it. Lockstep case:
  `test_review9.test_f6_tsget_after_rel_reads_the_released_head`.
- **"Lost" is redefined:** an armed edge reported one cycle after an accepted trigger is inside
  that snapshot (flagged ORD, visible through flag A), so it is not lost. Only an event that finds
  no snapshot slot is lost. This changes v0.3's LOST formal property.
- **The I2C referee is STATELESS (owner, 18 Nov).** Every verdict is decided from the snapshot of
  the event being handled (timestamps, levels, trigger edges, J's order tests, flags A and W) and
  from nothing the program remembers, and the program says `resync` right after reading each event.
  An ambiguous event skips its own verdicts; nothing cascades. (The 17-18 Nov program kept "a START
  waits for its first SCL fall" and "the bus is free" in RC0 / RC1, poisoned on every ambiguity until
  the next START or STOP, and lost 3,007 JUDGEs on the fast bus's mixes that way: section 3.) What
  the snapshot decides, and how (`spike/firmware/i2c_fm_referee.s`, 102 words):
  - SCL rise: tLOW; tSU;DAT (SDA's last edge -> the rise); tHD;DAT (SCL's fall -> SDA's last edge)
    only if J says SDA's last edge did not certainly come before that fall. W (an SDA edge close to
    the rise): tLOW only.
  - SCL fall: tHD;STA if there was a START since SCL's last rise, else tHIGH. Read as: the last SDA
    edge since SCL's last rise that is certainly 300 ns or more before this fall decides (a fall: a
    START; a rise: a STOP); an SDA edge certainly within 300 ns is in the window (2.R): a fall
    certainly after SCL's last rise is reported as "tHD;STA|tHD;DAT" (bound 10), a rise gets no
    verdict; then the SDA edge before it decides.
    Every "certainly" is a J test on a guarded bound (12: within 300 ns; 14: after SCL's rise);
    anything J cannot tell skips the verdict.
  - Every handler holds its event until W is final and no edge it uses is younger than its channel's
    short-level threshold (2.F; `RISE_WAIT`, `FALL_WAIT`, `SDA_TMO`, 0 extra cycles on the fast bus).
  - SDA event (SCL high): held until its windows close or SCL falls (`waitp`); W skips it; else a
    STOP (tSU;STO) or a START, tBUF if SDA's last rise came certainly after SCL's last rise (a STOP
    since: the bus was free), tSU;STA if certainly before, no verdict in between.
  The oracle's definitions match these readings; where the test oracle had to choose, the choice is
  a documented definition that only changes the classification of traffic that already breaks the
  spec (`test_ref_i2c.oracle`: the 300 ns window, rules 10 / 11; "the bus is free" = a STOP after
  SCL's last rise).
- **Measured (model):** zero verdicts about the wrong pair of edges on every test: five mixes with
  intervals down to 2% of their minimum at depths 1, 2, 4 for both variants; a 90-waveform fuzz per
  variant (random and glitchy); the start / stop regressions; the slow-edge fuzz; the second review's
  directed cases H1-H5 at depths 1, 2, 4 (`test_second_review_directed_cases_never_wrong`). **Strict
  fuzz** (27 Nov, after review 7's changes and `tnow`: 600 more waveforms in 3 batches, half sparse,
  half glitchy, depths 1 / 2 / 4: 0 failing, 144,964 verdicts checked)
  (`spike/tests/test_ref_i2c_strict.py`, reduced from the second reviewer's checker: every
  verdict's X and Y mapped back to the wave's own edges, and the pair must be an oracle event of
  that rule; then the verdict checked against the spec-level interval): **1,200 waveforms (whole-cycle,
  slow-edge, slow-edge with a 250 ns SCL fall; with and without glitches next to real edges; depths
  1, 2, 4; since 19 Nov half of them SPARSE: 3 transactions 1-10 ms apart, some with a 4-40 byte read
  of 0x00 or a 300 us clock stretch), 0 failing, 292,824 verdicts checked** (the v1.0 program, 19 Nov;
  18 Nov: 320,933 on the non-sparse set); 36 waveforms in CI (18 sparse). The fifth review's analog
  checker (`tests/analog_i2c.py`): see 2.F (envelope fuzz) and 2.W (wtiming). Negative controls: the SCL
  fall's choice made without J (every SDA fall 300 ns before the fall taken for a START) and made with
  J on an unguarded bound (bound 9 instead of 14, on the H1 waves) both give wrong pairs.
- **Legal traffic:** data hold 0, 0-33, 0-100, 0-800 and 300-800 ns: no lost event, no poisoned
  JUDGE, no VIOLATION, every event answered except the first START after RUN's tBUF (no earlier STOP).
  Its tHD;STA is answered since M (2.M: SCL's last rise is not seen since RUN, so it is certainly
  before the START). On sparse traffic (transactions 1-10 ms apart, a 1.1 ms read of 0x00 bytes, a
  300 us clock stretch) every event is answered except the tBUF of a START after more than 273 us of
  idle bus (2.M).

### M. An old timestamp is an answer (owner, 18 Nov: MUST for RTL v1; built)
**Why (the fifth review, finding 4).** A timestamp older than a quarter of the 16-bit range (Q =
16,384 cycles, 273 us at 60 MHz) is flagged stale, and a stale timestamp was a blank: CAN'T TELL. On
ordinary legal traffic that left events unanswered: the first tHD;STA after RUN or after an idle bus
(SCL's last rise is stale), and every tHIGH / tSU;DAT while SDA stays constant for more than 273 us
(a read of 0x00 bytes; a long clock stretch). Measured before / after on the sparse mixes below.
**Hardware.**
- edge_ts: per timestamp register (4 channels x rise / fall) one tag bit **SEEN** = "an edge of this
  kind was latched since the start of execution": **cleared when the RUN check passes** (the cycle the
  engine starts executing, `start_core`: 8 + P + 39 cycles after the RUN command; an edge latched
  during the check is NOT seen; an edge latched in that very cycle is; review 7, S3), set by every
  latch. The stale bit is unchanged: set when the register's age reaches Q (or never latched since
  reset), cleared by a new edge of that kind, which also replaces the timestamp.
- The snapshot copies SEEN with the stale bits. TSGET adds two tag bits to X / Y: **OLD-OK** (stale,
  not missed, valid snapshot; with the copied SEEN) and **YOUNG** = fresh, F = 0 (not missed, valid
  snapshot) and its age at the capture, (r + 1 - value) mod 2^16 with r the snapshot's trigger report
  cycle (= the trigger edge's own timestamp, already in the snapshot), below M_SPAN = Q / 2 = 8,192
  cycles (136.5 us).
- **A reporting JUDGE never uses an edge not SEEN since RUN (review 7, F2).** If X or Y is not SEEN,
  the JUDGE answers CAN'T TELL with FX / FY set, whatever else holds. Why: the judge-channel mux
  (global word 6) may change between RUNs, and a register then still holds the OLD source's edge
  (fresh or stale, never SEEN): the review's `m_mux.py` (a toy rule "high >= 5 us", line A pulses,
  HALT, ch1 re-muxed to line B, RUN, B falls) got a VIOLATION on legal B traffic from line A's rise.
  Since every reported interval now has both ends latched since execution started (after any mux
  write, which is possible only while halted), both ends are edges of the current source. Cost: the
  first interval after RUN whose earlier end came before RUN is CAN'T TELL (section 3: measured).
- JUDGE, **M** (one end old): if X is old and Y young (or the mirror), X and Y come from the same
  snapshot (EX = EY), neither is ORD, the young one is untainted and SEEN, and the old one is SEEN and
  untainted, then m is replaced by +M_SPAN (X old) or -M_SPAN (Y old) and the verdict is
  **one-sided** (`model_v1.m_rule`): +M_SPAN: a min bound PASS / a max bound VIOLATION if M_SPAN - u >=
  n_lo + width, else CAN'T TELL; -M_SPAN: a min bound VIOLATION / a max bound PASS if -M_SPAN + u <=
  n_lo, else CAN'T TELL. The header's FX / FY stay 0 for such a verdict; its raw slot carries +-8,192
  ("at least / at most 8,192 cycles"). Stats min / max skip it.
- **Flag JUDGE (J, an order test) with an end not SEEN ("pre-RUN"; review 7, F2):** both ends not SEEN:
  CAN'T TELL (A). One end not SEEN, the other SEEN, same snapshot, neither ORD nor flagged: if the
  not-SEEN end is fresh and |m| < PRE_SPAN = 64 cycles, m is exact; otherwise (|m| >= 64, or the
  not-SEEN end is stale, which needs the other end YOUNG) m is replaced by +-PRE_SPAN, one-sided as
  above. (Until 27 Nov a stale pre-RUN end gave +-M_SPAN and a fresh one was always exact: both are
  wrong after a mux change, test `test_f2_order_test_after_a_mux_change_never_answers_from_another_source`.)
- **Registers never loaded, and a reused epoch (review 9, F2 / F7).** After reset and at the start of
  execution X and Y have F = 1 (no M / K tags): a JUDGE using a register never loaded since RUN is
  CAN'T TELL with FX / FY (until 27 Nov the reset tags were usable: a JUDGE with no TSGET gave a
  VIOLATION from m = 0 - 0). The epoch is 2 bits: in the cycle a capture takes epoch e, every X / Y
  tag with epoch e is invalidated (F = 1, OLD-OK = YOUNG = 0), so **EX = EY means the same capture**,
  which (O1) ("Y young at THE capture where X is stale") and the exact rule (|Y - X| < 2^15) need. (A
  stateful program keeping one timestamp across four events got an M PASS "Y - X >= 8,192" when Y was
  150 cycles BEFORE X, and an exact VIOLATION on 39,700 cycles; `test_review9.test_f7_*` at depths 1 /
  2 / 4 with the negative control. v0.3 had the exact-rule case already.) Cost: 2 x 2-bit compares.
- Cost: 8 SEEN flops, 8 per queued snapshot (16 at depth 2), 4 tag flops (OLD-OK, YOUNG for X and Y),
  a 16-bit subtract and compare at TSGET, the one-sided rule and the |m| >= 64 test in JUDGE cycle 2:
  about 30 flops, about 2,000 um2.
**Soundness (the argument the formal proof is to carry; review 7, M4: an ORDER part and an INTERVAL
part).** u = 2 cycles is the v0.3 verdict proof's bound |m - T| < u on the unwrapped count.
**Assumptions** used by both parts: the timestamps come from one capture (EX = EY, which since review
9 F7 means the same capture: a reused epoch invalidates the older tag), neither is ORD, missed or
tainted with the image's SHORT (F = 0 on the young / exact side: not missed, valid, loaded since RUN);
and since review 7 F2 the SEEN rule above.
(O) **Order.** (O1) Let X be stale at the capture and SEEN: its edge was latched since execution
started (current source), and the stale bit says no edge of that kind was latched in the Q cycles up
to the end of r + 1 (set when the age reaches Q; only a new edge of that kind clears it): its counted
age at r + 1 is at least Q. Let Y be young: fresh (its 16-bit value is exact) and its counted age at
r + 1 below Q / 2. So the counted Y - X, unwrapped, exceeds Q - Q / 2 = M_SPAN, and the true T >
M_SPAN - u: Y certainly after X, by more than any bound's guard (a width is at most 1023 / 16 cycles).
Wraparound is harmless: fresh means a true age below Q, stale is a latched bit. The margin is needed:
with "young" = merely fresh, Y may be one cycle from going stale while X has just gone stale, and T
can be a few cycles (`test_m_negative_control_young_needs_the_margin`: a 6-cycle interval PASSed
against 10 us). (O2) Let X be NOT SEEN (pre-RUN) and Y SEEN. Every edge of X's kind on X's CURRENT
source that the register does not hold came before the register was last written by that source or
before the source was selected; a source change is a write of global word 6, possible only while the
engine is halted, so it came before the RUN command, at least the RUN check (8 + P + 39 >= 111 cycles)
before Y's latch (Y SEEN: at or after the start of execution). Cases for what the register holds:
(a) the current source's own edge (latched before the start of execution, possibly during the RUN
check: then 1 cycle before Y is possible, but the value is exact); (b) another source's edge, or the
level step a mux change itself makes the channel report: then the current source's last edge of that
kind, and the register's value, are both more than the RUN check before Y. So: if the counted |m| <
PRE_SPAN = 64 < 111 - u (review 9 measured the shortest gap: check_cycles - 3), case (a) holds and m is exact; otherwise, in every case, the true interval is
more than PRE_SPAN - u cycles (case (a): m exact; case (b): the RUN check; a stale not-SEEN register
without a mux change: older than Q > 64). The sign follows from Y SEEN and X not. Both ends not SEEN:
nothing (both may be another source's edges). This is what J may use; the I2C referee's J tests (bounds
9, 12, 13, 14: guarded 0 ns or 300 ns, at most about 24 cycles) are far below 64 - u.
(I) **Interval** (reporting JUDGE): X old and SEEN (so the edge exists on the current source and is
its last edge of that kind), Y young and SEEN, the assumptions above: T > M_SPAN - u by (O1). So a min
bound with N <= n_lo + width <= 16 (M_SPAN - u) certainly holds: PASS; a max bound of that size is
certainly broken: VIOLATION. Nothing is claimed on the other side (T may be anything larger). The
mirror (Y old, X young) gives T < -(M_SPAN - u). Every bound of the I2C, SPI and UART referees is far
below 136 us. With an end not SEEN a reporting JUDGE claims nothing (the F2 rule), so (I) never needs
(O2).
(c) Taint, ORD, missed, epochs: as before (an ORD or missed side, or two snapshots, is CAN'T TELL).
(Owner's wording of 18 Nov, "a channel with no edge since RUN whose current level is the level that
edge would have produced", is the per-channel form; per register, "no edge of this kind since RUN" is
all (O2) needs, so no level condition is checked.)
**What RTL v1's formal proof must add** (keeping the stale-flag proof shape of docs/verdict.md):
1. SEEN: SEEN(ch, e) = 1 iff an edge of that kind was latched since the last cycle the RUN check
   passed (a safety property of edge_ts, every input free).
2. The age lemma, unbounded: stale(ch, e) at the end of cycle t => no edge of that kind latched in
   cycles t - Q + 1 .. t (the existing stale lemma, stated as a lower bound on the age).
3. YOUNG at TSGET = fresh, F = 0, and (r + 1 - value) mod 2^16 < Q / 2 (combinational: the subtract),
   and the snapshot's r equals its trigger timestamp (the snapshot lemma).
4. (O1) / (I): X old (stale, SEEN, untainted) and Y young (SEEN, untainted), same snapshot, not ORD
   => the true interval T (in ticks, counted by the harness with no limit, as `prove4` / `prove8`
   do) exceeds (M_SPAN - u) cycles; hence m_rule's PASS (min) / VIOLATION (max) is sound, and the
   mirror. Covers: an M PASS with T > Q.
5. **(F2) the SEEN rule:** a reporting JUDGE whose X or Y is not SEEN answers INDETERMINATE with FX /
   FY (a one-cycle safety property of the JUDGE pipeline); and, in a harness where the judge-channel
   mux word is a free input written while halted, every reported PASS / VIOLATION is sound against the
   CURRENT source's true interval.
6. (O2): a flag JUDGE with one end not SEEN gives C / A as m_rule(+-PRE_SPAN) unless the not-SEEN end
   is fresh with |m| < 64 (then exact); both not SEEN: A. Theorem in the free-mux harness: J's
   PASS / VIOLATION is sound against the current source.
   Negative controls: young = fresh (no Q / 2 margin) must fail; a reported JUDGE taking a pre-RUN X
   must fail (the mux harness finds m_mux); a flag JUDGE taking a fresh not-SEEN end as exact must fail
   (the mux harness finds the J counterexample of `test_f2_order_test_...`).
**How the referees use it** (no program change was needed: J and the reported JUDGEs take it as is):
I2C: J14 at an SCL fall (the first START after RUN: SCL's last rise not SEEN => at least 64 cycles
before the START (O2) => tHD;STA; after an idle bus: SCL's last rise old (O1); a long constant SDA: L
old => certainly before SCL's rise => tHIGH), J9 at an SCL rise (SDA's last edge old => no data change in this low period), tSU;DAT from an
old SDA edge (PASS), tLOW after a long stretch (PASS). UART: the idle run before a start bit and a
break (PASS of "at least one bit"; J: not at most 1.5 bits). SPI: tCSD and the first tSU after an
idle bus. **Left unanswered:** the tBUF of a START after more than 273 us of idle bus: SCL's and SDA's
last rises are both old, so J13 cannot say which came last (tBUF or tSU;STA; both would PASS).
**Measured** (`test_ref_i2c_gate.test_m_sparse_traffic_first_start_and_legal_coverage_before_after`,
depth 2; "before" = the same program on the model with M off; sparse = transactions 1-10 ms apart):

| Mix (both buses alike) | unjudged before | after | first-START tHD;STA before | after |
| --- | --- | --- | --- | --- |
| sparse legal (4 transactions) | 8 of 278 (2.9%) | 4 (1.4%: the 4 tBUFs) | 0 of 4 | 4 of 4 |
| sparse legal + a 60-byte read of 0x00 (SDA low 1.1 ms) | 829 of 1,761 (47.1%) | 3 (0.2%) | 0 of 3 | 3 of 3 |
| sparse legal + a 300 us clock stretch | 58 of 256 (22.7%) | 3 (1.2%) | 0 of 3 | 3 of 3 |
| sparse, intervals down to 10%, fast bus / slow bus | 31 (14.4%) / 118 (54.9%) of 215 | 28 (13.0%) / 115 (53.5%) | 0 of 3 | 3 of 3 |

(Re-measured 27 Nov. The last row read 13 / 29 -> 10 / 25 until then: it was stale before review 7's
changes (the other rows, the per-rule table and measurement 2 re-measure exactly as on 19 Nov, and the
taint's hardware form is equal to the history it replaced); most of the slow bus's unjudged events on
that mix are tLOW / tHIGH / tSU;DAT next to levels of 20 cycles or less, the derived taint. **The F2
rule's cost** (`agent-logs` f2_cost: every row above with the SEEN rule on and off): **0 events on every
row and on both measurements**: these mixes RUN on an idle bus, where every pre-RUN edge was stale and
unjudged anyway. With RUN in the middle of traffic it costs the first interval of each rule whose
earlier end came before execution started.)

Sparse mixes are in every referee test (I2C whole-cycle at depths 1 / 2 / 4, the slow-edge model, the
strict fuzz (half of its jobs), SPI modes 0 / 3, UART with a 1 ms break), all sound; core tests
`test_m_*` (the one-sided answers, a pre-RUN edge orders but gives no interval, the margin's negative
control).

### J. A verdict as a branch condition
`judge b, flag` (JUDGE's push value 3): no push, no stats; **C <- PASS, A <- CAN'T TELL, written at the
end of the cycle after issue**, so the first instruction that may branch on them is the second after
the JUDGE, and the one right after it must not write C or A (if it does, the JUDGE's write wins).
**The poison is not applied** to a flag JUDGE (it tests the order of two timestamps; every JUDGE that
reports still applies the poison). **An end not SEEN since RUN** (review 7, F2): both not SEEN: CAN'T TELL; one: exact
only if fresh and less than 64 cycles from the other, else "at least 64 cycles" (2.M (O2)); this keeps
every order test sound after a judge-channel mux change, as long as its guarded bound is below 64 - u
cycles (every I2C J bound is; the UART's 1.5-bit J bound is not, and is simply not answered from a
pre-RUN end). Uses:
- I2C referee, every classification (bounds that are not rules, each guarded from the `.bus`):
  bound 9 (min 0 at the pads: did SDA's last edge come after this low period's SCL fall: tHD;DAT
  only then), bound 12 (max 300 ns: an SDA edge certainly within 300 ns of SCL's fall is data, 2.R;
  certainly not: START / STOP), bound 13 (did SDA's last rise come after SCL's last rise: tBUF vs
  tSU;STA), bound 14 (did this SDA edge come after SCL's last rise: tHD;STA vs tHIGH, and whether a
  data change has a negative hold). Negative controls: without the bound-9 test (a low period with
  no data change judged), the branch one instruction too early, the SCL fall's choice without J or on
  an unguarded bound (all give wrong pairs).
- UART timing referee: "is this low run certainly at most 1.5 bits?" (rule 1, the one-bit maximum,
  applies only to such runs, so a low run of (1 + TOL, 1.5] bits is a VIOLATION and a longer one is
  not judged against it; negative control: without J, two-bit runs are judged as one-bit runs).

### W. Close-edge windows (owner's item 5, 17 Nov; made symmetric after the second review, 18 Nov)
**The hazard.** The program decides START / STOP / data from which line the pads saw change first.
With slow edges two edges on different lines whose PAD times are close can be the other way round at
the levels I2C counts (their first spec crossings): a data change right after a slow SCL fall is seen
before it, a START just after a slow SCL rise is seen before it (the second review's H1), a data rise
that starts before SCL's rise (negative setup) is seen after it, a data rise just before SCL's fall is
seen after it (H4).
**The rule.** With pad offsets p (pad time - first spec crossing) in [p_lo, p_hi] per line and
direction (2.D), a pad pair "a then b" can truly be "b then a" only if the pad gap is below p_b,hi -
p_a,lo + skew. So: **two edges on different channels are CLOSE if the later one is reported 2 ..
TWIN[its channel][its direction] cycles after the earlier one** (0-1 cycles apart they are ORD,
flag A, instead), with TWIN set by `.twin ch, wn, rise|fall|any` (wn 0..63) from the assembler's
`NAME_RISE_W` / `NAME_FALL_W` = ceil(p_hi - min over all edges of p_lo + skew) + 1. **TWIN is image
configuration (review 9):** 4 engine-image words (P + 33 .. P + 36, {fall[11:6], rise[5:0]}), written
while halted, checked by the RUN CRC, in force from the image write on: the TWIN used at a trigger's
acceptance (before side) and at an edge's report (after side) is the image's, from the first cycle of
execution. (From 18 to 27 Nov it was the instruction TWIN, opcode 0x1A, and RUN set every TWIN to 0:
the I2C referee's `trig` came before its `twin` lines, so an SCL rise accepted 2-3 cycles after the
start got no before-side W; review 9's t8, now `test_review9.test_f5_*`.)
**Flag W** (branch code 14; 15 = not W) of the head snapshot = its trigger edge is close to ANY edge
of another channel, BEFORE it (from the latched timestamps when the trigger is accepted, with the
trigger's own channel and direction's window: the H1 fix) or AFTER it (set while the window is open,
for every pending and queued snapshot, by any edge, not only trigger edges: the H2 and H5 fixes). **W is
final once the largest window the program has set (the largest TWIN value) has passed since the
trigger's report cycle**: BUS_W when only the `.line` windows are set; with `.rx`, RX_W (22 on the
example bus) exceeds BUS_W (10), so the I2C referee waits RX_WAIT = max(RX_W, BUS_W). (Until 18 Nov
evening this said "once BUS_W cycles have passed": false with `.rx`, the fifth review's finding 5.)
Hardware: 8 x 6-bit TWIN, per pending / queued snapshot (4 at depth 2: two queued, two in the
capture pipeline) a 6-bit age, the trigger's channel mask (4 bits: several trigger edges can share a
cycle) and the W bit, and 8 before-side age compares. **Counted:** TWIN 8 x 6 = 48 flops; per entry
6 + 4 + 1 = 11, x 4 = 44; **92 flops at depth 2** (136 at depth 4). (The summary table said "about 60"
until 18 Nov evening: finding 5.) Since review 9 the 48 TWIN bits are 4 image words (64 bits of image
storage, written by the host port, read by the RUN check's CRC and wired to the W logic) instead of 48
flops written by an instruction: about +16 bits of storage, and the TWIN instruction's decode is gone.
**The two one-cycle relations (the fifth review's finding 1; spec since 18 Nov evening).** The SDA
event's early release (`tmon RX_WAIT - SDA_EV_MIN` / `waitp 13, 0` / `jw next`) is sound only because:
1. **WAITP on inputs 12-15 sees a judge channel's new level in the same cycle that edge_ts reports
   that channel's edge** (both read the channel's synchronizer stage s2; edge_ts compares s2 with s3).
   So when `waitp 13, 0` ends on SCL's fall in cycle k, the fall's report cycle is k.
2. **An edge reported in cycle k sets the after-side W mark of every open snapshot in cycle k, and a
   BR issued in cycle k + 1 reads it** (the head's W is the mark itself, no further register). So
   the `jw` right after the `waitp` (issued in k + 1 at the earliest) sees the W that SCL's fall set;
   after that fall nothing else can set W for an SDA event (W counts only other channels' edges).
Shifting either by one cycle breaks the program
(`test_ref_i2c_analog.test_review5_wtiming_the_two_one_cycle_relations_hold_and_are_needed`: the
review's directed waves, an SDA edge while SCL is high and SCL's fall 2-25 cycles later, depths 1 and
2: 96 runs, 0 failing as specified; the W mark one cycle late: 22 failing; WAITP one synchronizer
stage early: 18 failing; each failure a wrong-pair tSU;STO / tSU;STA PASS on a window edge).
**RTL v1 must carry them as lockstep and formal properties:** (P-W1) for each judge channel ch,
`in[12 + ch]` in cycle t equals edge_ts's s2[ch] in cycle t (WAITP's event cycle is the report
cycle); (P-W2) if edge_ts reports an edge of channel ch (direction d) in cycle k and a snapshot whose
trigger (on another channel) was reported in cycle r is pending or queued with 2 <= k - r <=
TWIN[ch][d], then the W that BR reads for that snapshot is 1 in cycle k + 1 and after (and the
before-side mirror at acceptance). The lockstep test against spike/model_v1.py compares both every
cycle; each formal property is a two-cycle safety assertion with every input free.
**How the I2C referee uses it.** `twin 1, RX_W, fall` (an SCL fall within RX_W of an SDA event: by
the 300 ns window, 2.R, possibly a data change), `twin 1, SCL_RISE_W, rise`, `twin 0, SDA_RISE_W,
rise`, `twin 0, SDA_FALL_W, fall`. An SDA event is held until every window has closed or SCL falls
(`waitp` on SCL: after that fall nothing can set W), then skipped if W. An SCL rise is held for BUS_HOLD = max(BUS_W, BUS_SHORT)
cycles; W skips its SDA verdicts (tSU;DAT, tHD;DAT) but not tLOW. The SCL fall needs no W: its
classification uses J's guarded order tests (2.P).
**The second review's holes, now regression tests** (`test_ref_i2c_slow.py`, each at depths 1, 2,
4, under check_spec and the strict checker): H1 (repeated START just after a slow SCL rise, read as
data), H2 (W marked only the newest snapshot), H3 (a flag JUDGE CAN'T TELL by taint fell through to
a verdict), H4 (a data rise just before SCL's fall: by 2.R, revised 18 Nov evening, a window rise:
CAN'T TELL only, never PASS or VIOLATION), H5 (W counted only trigger edges): all give no wrong
verdict. Negative controls: the program without its W tests gives wrong pairs on whole-cycle traffic
(the SDA event's W also carries the 300 ns window) and on the slow-SCL-fall mixes; without the SCL
rise's W test, the negative-setup wave gives a wrong pair.
**Cost** (`test_window_coverage_cost_on_the_traffic_mixes`; test_ref_i2c's mixes, whole-cycle edges,
depth 2, without F): the declared slow bus (windows 10 / 4 / 10, RX_W 22) leaves 334 of 5,614
violating intervals unjudged (5.9%), the same program declared for 10 ns edges (windows 2, RX_W 20)
143 of 5,807 (2.5%). On a bus whose edges really are slow, every data change that comes within a
window of an SCL edge is skipped: that is the honest answer at the pads.

### R. The 300 ns window: OUR DEFINITION (option A, owner 18 Nov; revised 18 Nov evening)
**What UM10204 says.** By UM10204's own wording an SDA change while SCL is HIGH is a START (a fall)
or a STOP (a rise) (Rev. 7.0, section 3.1.4: "A HIGH to LOW transition on the SDA line while SCL is
HIGH defines a START condition. A LOW to HIGH transition on the SDA line while SCL is HIGH defines a
STOP condition."). The 300 ns figure is a receiver requirement that only Rev. 6 states: UM10204 Rev. 6
(4 April 2014), p. 48, Table 10, note [3] (to the tHD;DAT minimum of 0): **"A device must internally
provide a hold time of at least 300 ns for the SDA signal (with respect to the VIH(min) of the SCL
signal) to bridge the undefined region of the falling edge of SCL."** The current Rev. 7.0
(1 October 2021) replaced it **in the Standard-mode / Fast-mode / Fast-mode Plus table** (p. 44,
Table 11, renumbered) with note [2], the transmitter-side form: **"Ensure SCL drops below 0.3VDD on
falling edge before SDA crosses into the indeterminate range of 0.3 VDD to 0.7 VDD."**; **Hs-mode keeps a
receiver-side note without a number** (Rev. 7.0 Table 13 note [3]: "A device must internally provide
a data hold time to bridge the undefined part between VIH and VIL of the falling edge of the SCLH
signal."; review 7). Rev. 7.0's revision history does not mention the change.
**Our definition, motivated by Rev. 6 Table 10 note [3]** (not UM10204's rule; the fifth review,
finding 2): an SDA change while SCL is high that SCL's fall (its first spec crossing, 70%) follows
within 300 ns is a **window edge**:
- an **SDA FALL** in the window is a START by the wording and a data change by the note, and **both
  readings are broken**: tHD;STA < 300 ns < 600 ns, and the data change has a negative hold (it also
  breaks Rev. 7.0's note [2]). It is reported once, as **bound 10, "tHD;STA|tHD;DAT"**: min 0 ns from
  SCL's fall (first crossing) to the SDA fall (first crossing), so a VIOLATION says the SDA fall
  certainly came while SCL was high and both rules are broken; inside the guard band, CAN'T TELL.
- an **SDA RISE** in the window is a STOP by the wording, legal (UM10204 sets no minimum from a STOP to
  the next SCL fall), or a data change with a negative hold by the note: **CAN'T TELL**, so the
  referee gives no verdict on it (the 17-18 Nov program called the review's `stopfall.py` case, a
  STOP followed 200-250 ns later by SCL's fall, a tHD;DAT VIOLATION on legal traffic).
- For every other rule a window edge is a data change (the note's receiver), as before; a data
  change at or after SCL's fall is data.
**How a verdict names both rules (the least mechanism).** A verdict entry carries its bound index
(header bits 7:4); the program's documentation maps each index to a rule name, and the I2C referee's
map gives bound 10 the name "tHD;STA|tHD;DAT" (in the .s file's `.bound` comment and the tests'
`RULES` table). No new hardware, no new header bit: one of the 16 bound slots (bound 10 was free).
The host prints "tHD;STA|tHD;DAT VIOLATION: a START held 0-300 ns, or a data change with a
negative hold; both are broken".
**The three conditions (owner, 18 Nov), and where each is met:**
1. The verdict on a window edge uses the guard band: an SDA fall that may truly have come after
   SCL's fall started is CAN'T TELL, never VIOLATION, and a true negative hold is never PASS. Tests:
   the slow-edge mixes, fuzz and the strict fuzz (zero wrong verdicts);
   `test_h4_is_a_window_rise_cant_tell_only`; negative control: g = 0 gives wrong verdicts.
2. The definition is written here, in the .s header and in the oracle's docstring
   (`test_ref_i2c.oracle`, definition 1: rule 10 for a window fall, rule 11 "STOP|tHD;DAT", CAN'T TELL
   only, for a window rise; `check()` rejects a PASS or VIOLATION on rule 11), and **the assembler
   refuses a bus on which the referee could misread a window edge**: `.rx DATA, CLOCK, TIME` refuses
   the bus if a DATA edge that the pads see after CLOCK's fall (or within the 2-cycle report
   uncertainty of it) could have started TIME or more before that fall: p_DATA,hi - p_CLOCKfall,lo +
   skew + 2 cycles must stay below TIME (`test_rx_refuses_a_bus_too_slow_for_the_receiver_rule`: a
   6.8 kohm x 100 pF SDA rise is refused). It also defines RX_W = ceil(TIME + p_CLOCKfall,hi - p_lo +
   skew) + 1 (the W window for CLOCK's fall after a DATA event) and RX_WAIT = max(RX_W, BUS_W). With
   slow edges the pads can see a window edge after SCL's fall (the referee then asks tHD;DAT about it
   at the next SCL rise: CAN'T TELL by bound 1's guard), and a data fall with a hold >= 0 before it
   (asked as bound 10: CAN'T TELL by bound 10's guard); the checkers accept exactly those CAN'T TELLs
   (`test_ref_i2c.rule_matches`).
3. Regressions (`test_ref_i2c.py`, whole cycles, depths 1, 2, 4; `test_ref_i2c_analog.py`, the
   review's own analog checker): the STOP followed by SCL's fall 200 / 250 / 400 ns later gives no
   VIOLATION; its twin, an SDA fall 200 / 250 ns before SCL's fall, gives exactly one VIOLATION, on
   bound 10; negative control: the 18 Nov program (bound 1 on every window edge) calls the legal STOP
   a VIOLATION.
Legal traffic: the window rise makes one legal case CAN'T TELL (a STOP followed within 300 ns by
SCL's fall); nothing else changes (section 3).

### F. Short-level taint, per channel (owner, 17 Nov: in; per channel since 18 Nov evening, MUST)
- **Rule:** a timestamp of judge channel ch whose neighbouring level, as sampled, lasted SHORT[ch]
  cycles or less is tainted; a JUDGE with a tainted X or Y reports it as FX / FY (CAN'T TELL,
  flagged). Per timestamp: a new edge of that kind replaces it, clean or tainted on its own levels.
  "Neighbouring" is both sides: the level before the edge, and the level after it, ended by the
  channel's next edge or, while the edge is still the channel's latest, the level so far (a JUDGE
  within SHORT cycles of its edge cannot vouch for it yet).
- **The threshold is per channel (the fifth review, finding 3) and IMAGE CONFIGURATION (review 9,
  F3):** `.tshort ch, n` (0..62; the assembler refuses 63, at which the hardware would taint every
  timestamp of the channel: the level-age counter saturates there) sets SHORT[ch] in 2 engine-image
  words (P + 37, P + 38: {SHORT[2k+1][11:6], SHORT[2k][5:0]}), default 5 (the fixed value of 17 Nov);
  written while halted, checked by the RUN CRC, **in force from the image write on**: every SHB bit of
  an edge latched during the RUN check or from the first cycle of execution is computed with the
  program's own SHORT. The assembler derives `NAME_SHORT` from the `.line` declaration, and a program
  writes `.tshort ch, NAME_SHORT` (the I2C and UART referees do). **Why not an instruction (review 9,
  F3; the choice):** until 27 Nov TSHORT was an instruction (0x1B) and RUN set every SHORT to 5; SHB is
  computed with the SHORT in force when an edge is latched, so an edge latched during the RUN check or
  before the program's `tshort` (its 8th instruction in the I2C referee) got SHORT 5: review 9's t6, an
  SCL runt right after a mid-traffic RUN, gave an unflagged tLOW VIOLATION on a legal low period, and
  t5 an exact pre-RUN order test from an untainted 10-cycle level. The alternatives were (b) RUN taints
  every edge and sets SHORT to 62 (coverage cost after every RUN, and SHORT changes would still need "the
  SHORT in force when the level ends" defined and built), or (c) a runtime TSHORT with that definition
  (more hardware: per-level SHORT snapshots). As image configuration there is ONE SHORT per run and no
  ordering hazard; the program needs no prologue (the I2C referee lost 6 words, 102 -> 96). An edge
  latched while halted before the last image write may carry the previous image's SHORT: it is not
  SEEN, more than the RUN check before execution, and only the one-sided +-64 order path (2.M (O2),
  which does not depend on the taint) can use it. Tests: `test_review9.test_f3_*` (t5, t6 at six
  placements, negative control: SHORT 5 gives the wrong VIOLATION).
- **The formula** (`asm_v1.Assembler.short_level`; the yaml and this text say the same since review 7,
  S1: the yaml had "max with ceil(tsp x f + 2)", which ignores the transition times around a spike and
  is NOT sound). With bot = min(0.3, vil), top = max(0.7, vih) and the declared edge's slowest shape
  (rc: exponential; scope: the worse of linear and RC): R_hi = the declared rise from vil to top, F_hi
  = the declared fall from top to vil, F_lo = the fall from vih to bot, R_lo = the rise from bot to vih;
  **SHORT = ceil((max(R_hi + F_hi, F_lo + R_lo) + tsp + skew) x (1 + ppm) + 2), at least 5**, where
  tsp is the protocol's spike width (`.bus ..., tsp 50ns`; I2C: 50 ns; default 0).
  **Derivation: the longest level the pads can show for a runt or a spike.**
  (i) A high RUNT (E3: an excursion from below bot that turns back once, below top, and returns
  monotonically below bot) that the pads see: the pad goes high when the line crosses the rising
  threshold vt_r >= vil on the way up and low when it crosses the falling threshold vt_f >= vil on the
  way down. Every segment is no slower than the declared edge, so the line spends less than the
  declared rise from vil to top above vt_r before it turns (had it gone on for R_hi it would have
  reached top: a complete edge, not a runt), and less than the declared fall from top to vil coming
  back down to vt_f: the pad level lasts less than R_hi + F_hi in real time, + skew between the line's
  rise and fall pad paths. A low runt is the mirror: F_lo + R_lo.
  (ii) A SPIKE (a complete pulse whose level at the spec levels, from the last crossing of one edge
  to the first crossing of the next, is under tSP): its pad level adds, at most, the time the rise
  spends between vil and 70% (the pad may switch as early as vil) and the fall between 70% and vil
  (as late as vil), i.e. at most tsp + R_hi + F_hi (mirror: tsp + F_lo + R_lo), + skew. (i) and (ii)
  together: max(R_hi + F_hi, F_lo + R_lo) + tsp + skew bounds both, which is the ADDITIVE form; a
  "max(runt, tsp)" form would miss a spike's transition times.
  (iii) The chip counts real time x (1 + eps), |eps| <= ppm, and the sampled level exceeds the pad
  level by less than u = 2 cycles. So a runt or a spike the pads see is a sampled level of at most
  SHORT cycles: tainted. 5 stays the floor (the proofs' 4-cycle level assumption).
  **Values at 60 MHz:** the fast bus (10 ns edges, 2 ns skew): **7 cycles**; the example slow bus
  (186 ns RC rises, 20 ns falls, 5 ns skew, tsp 50 ns): **20 cycles** (R_hi + F_hi = 203.9 + 25.1 ns,
  + 50 + 5 = 284 ns = 17.0 cycles, + 2: 20; without tsp it would be 17); the slow bus with a 250 ns SCL
  fall: SDA 20, SCL **37**. Refused above 62 (the age counter saturates at 63). Test:
  `test_s1_short_level_formula_is_the_additive_one`.
- **tSP, a definition.** UM10204 Rev. 7.0 Table 10 note [8]: **"Input filters on the SDA and SCL
  inputs suppress noise spikes of less than 50 ns."** Our definition: a level shorter than 50 ns
  (from one crossing to the next) is a spike, not a level: spikes are removed **shortest first, and
  among equally short ones the earliest first** (review 7, N3: "shortest first" alone is not total;
  on H L30 H30 L the surviving edge moves 60 ns with the order), repeatedly, and an edge is a crossing
  that remains (the receiver's filter, in the form that merges a spike into the level around it). The
  referee handles them soundly by the taint whatever the order: a spike the pads sample is a level of
  at most SHORT cycles (the tsp term). The fifth review's `bounce.py` (a 33 ns spike and a 10 ns dip
  that falls between two samples, before an SCL rise) gives no wrong verdict under this definition
  (`test_review5_bounce_a_sub_50ns_spike_gives_no_wrong_verdict`); the tie-break:
  `test_n3_tsp_tie_break_is_earliest_first`. (The fifth review removed the first spike found, which put
  the defined edge 43 ns after the pads' one; with no filter at all, the 10 ns dip is a level no
  flip-flop can see.)
- **The declared bus envelope, precisely** (the residual electrical assumption; the claim is "sound
  on any traffic within the declared bus envelope: edges complete, monotonically, within the declared
  rise/fall time, and levels reach VIL/VIH"). With bot = min(0.3, vil) and top = max(0.7, vih):
  (E1) the pad switches at a level in [vil, vih] (rising and falling thresholds may differ, as a
  Schmitt input), the line's edges have the declared shape (rc / scope), each line's true 30%-70% time
  is at most the declared one, skew and ppm as declared (assumptions (a1)-(a4) of 2.D);
  (E2) levels reach VIL / VIH: the line rests in [0, bot] or [top, 1] between excursions;
  (E3) **every excursion that leaves [0, bot] either reaches top monotonically (an edge), or turns back
  exactly once, below 0.7, and returns monotonically below bot (a runt); every excursion that leaves
  [top, 1] either reaches bot monotonically, or turns back exactly once, above 0.3, and returns
  monotonically above top; each segment is no slower than the declared edge** (review 7, F1; the
  turning band since review 9, F4: an excursion that crosses the spec level its edge would complete at,
  0.3 for a fall and 0.7 for a rise, goes on monotonically to bot / top). A runt the pads see is
  flagged by the taint (above); a runt the pads do not see crosses no pad threshold, and at the spec
  levels (30% / 70% with hysteresis) it is no edge either: it crosses only the level its edge would
  start at. (Review 9's t7: with bot = vil = 0.242 the 27 Nov text let a dip from high turn at 0.25-0.3:
  a complete fall + rise at the spec levels that pads with a 0.242 falling threshold never see; a
  wrong-pair tHIGH PASS; now outside, `test_review9_f4_*` in test_ref_i2c_analog.py.)
  (E4) every level at the PADS lasts at least one clock cycle (a shorter one can begin and end between
  two samples and leave no trace in any flip-flop: docs/verdict.md's assumption, unchanged).
  **Outside:** an excursion that turns back twice or more inside (bot, top): review 7's `d1` (a STOP
  rise the pad has seen, dithering below 30% for 1 us: a wrong-pair tBUF PASS on a 909 ns tBUF) and
  `d2` (an SCL runt seen by the pads, dithering at 0.45-0.5 VDD: an unflagged tLOW VIOLATION on legal
  traffic), and the fifth review's `dissect.py 788566596 slow 4 glitch` (an SDA fall that turned round
  at 0.32 VDD, rose a little and fell again, reaching the pads 6.4 cycles after its 70% crossing, where
  the declared 20 ns fall allows about 1.5; declared as what it is, an SDA fall of up to 60 ns, it
  gives no wrong verdict); a level at the pads under one cycle. (Until 27 Nov, E3 read "a transition
  may turn back only once the pads have seen it, or before it crosses its first spec level (then
  neither the spec levels nor the pads see anything)": it allowed any number of turns, and the
  parenthetical is false when vil < 0.3: review 7, F1.)
- **Checked** (`tests/analog_i2c.py`, the fifth review's analog checker in the repository, with
  `envelope_class` implementing E1-E4 as above: "in" / "runt" (inside; a runt the pads saw) / "out"):
  review 7's d1 / d2 and a single-turn runt sweep (`test_review7_*`: d1 / d2 with their dither are
  "out" and show their wrong verdicts; with ONE turn they are inside and right; 12 single-turn SCL runts
  of 150-262 ns with both pad thresholds at vil are "runt" and never used unflagged), the fifth
  review's runt (`runt.py`: 200 ns and 230 ns SCL pulses peaking at 0.60 VDD, CAN'T TELL; negative
  control: the 5-cycle taint gives the review's wrong pairs), bounce and dissect cases. **Envelope fuzz, 27 Nov** (after every review 7 change and `tnow`; one
  process, 4 batches of 200, `analog_i2c.job` kinds "cplain" (complete edges), "runt" (legal traffic +
  3-12 driver pulses of 20-400 ns away from edges, new in the repository), "idle" (274-290 us idle gaps:
  stale timestamps, M) and "glitch" (2-20 pulses of 3-200 ns near edges); buses slow / fast / slowfall,
  depths 1 / 2 / 4): **800 waves; inside the envelope 459 ("in" 348, "runt" 111): 0 failing, 86,394
  claims checked**; outside 341 waves, 7 failing (all "out": a second turn inside the band, or a pad
  level under a cycle). (19 Nov, before E3 was corrected: "in" 80 + "runt" 9 of 600 glitch waves, and
  160 + 32 of 300 runt waves, 0 failing.) CI: 30 waves + the review 7 regressions.
- **Hardware (review 7, S2: what the RTL implements; the model computes exactly this since 27 Nov).**
  - Per judge channel ch: SHORT[ch] (6 bits) and AGE[ch], a 6-bit counter of the cycles since the
    channel's last reported edge: 0 at reset, 1 in the cycle after a report, +1 per cycle, saturating
    at 63 (SHORT <= 62, so a saturated AGE is never short). In a report cycle AGE is the length of the
    level that the reported edge ends.
  - Per timestamp register (ch, e): a short bit SHB[ch][e]. In the cycle edge_ts latches an edge of
    kind e on ch: SHB[ch][e] <- (AGE[ch] <= SHORT[ch]) (the level BEFORE it, which began at the
    channel's previous edge), and SHB[ch][not e] |= (AGE[ch] <= SHORT[ch]) (the level AFTER the
    previous edge, which is the other register's: a channel's edges alternate).
  - Per queued snapshot: a copy of the 8 SHB bits as of the end of r + 1 (with the timestamps) and a
    4-bit OPEN mask (1 per channel at the capture: the level after the channel's latest edge is still
    going on). In every cycle in which channel ch reports an edge, every snapshot TSGET can still read
    (the queued ones, the one captured in that very cycle, AND the last head after REL, whose slot
    keeps its data until a new snapshot replaces it) with OPEN[ch] = 1 ORs (AGE[ch] <= SHORT[ch]) into
    its copy of SHB[ch][its latest kind] and clears OPEN[ch]. (Found by the `tnow` core test, 27 Nov:
    the first version updated only queued snapshots, and a TSGET after REL then saw a level as still
    open after it had ended.)
  - Per X / Y tag (TSGET): the channel and kind (3 bits), the snapshot's SHB copy of that register
    (1) and OPEN = the snapshot's OPEN[ch] and "this register is the channel's latest" (1); while
    OPEN, an edge of that channel closes it the same way (SHB |= AGE <= SHORT; OPEN <- 0).
  - **When it is evaluated:** at JUDGE issue (cycle 1), latched with the JUDGE's other inputs:
    tainted = SHB_tag or (OPEN_tag and AGE[ch] <= SHORT[ch]). AGE and the closing edges are the state
    as of the end of the previous cycle.
  - **A register overwritten after the capture** (two more edges of that channel): the snapshot's and
    the tag's copies keep the edge's own levels (both are closed by then), so nothing is lost and
    nothing is read from the overwritten register.
  - **Equivalent to the model's former 16-edge history** (the level before the edge and the level
    after it, ended by the channel's next edge or "so far"): `test_taint_hardware_form_equals_the_edge_history_it_replaced`
    compares both at every JUDGE of the I2C referee on the 10% / 2% mixes, both declared buses, depths
    1 / 2 / 4 (over 5,000 timestamps, over 200 tainted): no difference. (The one place they differ by
    construction: an edge within SHORT cycles of reset is tainted by its "before" level now; the
    history called it clean.) A cheaper first try, "a register overwritten since the capture is
    tainted", lost a queued snapshot's verdict (`test_queue_depth_2_...`) and was dropped.
  - **Flops at depth 2:** SHORT 4 x 6 = 24, AGE 4 x 6 = 24, SHB 8, per queued snapshot 8 + 4 = 12 (x 2
    = 24), per tag 3 + 2 = 5 (x 2 = 10): **90 flops** (depth 4: 114), about 4,400 um2 (was "about
    85"). Since review 9 the 24 SHORT bits are 2 image words (32 bits of image storage) instead of 24
    flops written by TSHORT: about +8 bits, no instruction decode. Together with TWIN the 6
    configuration words are about +24 bits of storage net, about +1,200 um2, and image format 5 adds 6
    words to every engine image (the Player ignores them; RUN check +6 cycles).
- **Tests:** glitchy I2C traffic (40 pulses of 1-5 cycles per waveform, 8 waveforms): no PASS or
  VIOLATION uses a timestamp next to a level of 5 cycles or less; without the taint some do (negative
  control); the runt / bounce / dissect regressions and the envelope fuzz above.
- **Cost:** section 3 (the three measurements with the 5-cycle and the derived thresholds).

### G. Non-PASS pulse (owner, 17 Nov: in; built)
Global config word 7 = `{enable[15], viol_only[14], length - 1 [7:4], pin[3:0]}`. While enabled, every
JUDGE that reports a verdict other than PASS (VIOLATION only, with viol_only; poisoned answers count
as CAN'T TELL; a flag JUDGE never) drives the pin high for `length` cycles, from the cycle after the
verdict (restarted by the next one). The pin's own config nibble must be owner 3 (a value v0.3 left
unused) and push-pull, so no engine can claim it: the RUN check refuses the image otherwise. Tests:
pulses counted on the pin for all non-PASS / VIOLATION only / off, the length field, and the refused
configuration. A few flops (4-bit counter, the pin mux).

### T. `tnow`: an interval from an edge to NOW (Part B prototype, 27 Nov; under the change gate)
**Why.** A max bound whose end edge never comes (CS held low, a UART line stuck low, SCL held low)
got no verdict: the program can time out (TMON / TMO) but nothing turned the timeout into a verdict.
(Escapement's bus monitor reports such a max-bound violation the moment its window runs out.)
**Encoding: no new opcode** (all 32 are used): `tnow r` is TSGET with e = 3 (`any`, which TSGET
refused until now; the assembler writes `tnow X | Y`, ch = 0). Effect: r <- NOW of the issue cycle;
tags: F = 0, O = 0, SEEN, YOUNG, a new NOW tag bit, epoch = the current snapshot's (as TSGET), no
taint (no edge). It is not a read of the snapshot (RESYNC's read mark is unchanged).
**JUDGE with Y = NOW** (X = NOW is never answered: CAN'T TELL, flagged): it answers only if X is an
edge of this epoch's snapshot, not ORD, not missed, SEEN, untainted, and **still its channel's latest
edge at JUDGE issue** (the tag's OPEN bit of 2.F: no edge of that channel latched after it up to the
end of the previous cycle), and **Y's NOW tag is valid** (F = 0, not invalidated by an epoch reuse;
review 10, N1: only a valid NOW tag of X's epoch guarantees the TNOW came after X's capture; a TNOW kept
across four captures has X's 2-bit epoch but came BEFORE X, and the 27 Nov / 1 Dec model answered it:
max VIOLATION / min PASS on a 200-cycle level; `test_review10.test_n1_*`, negative control
NOW_TAG_VALID = False); else CAN'T TELL with FX. X's register then still holds X, and **edge_ts's
LIVE stale bit of that register** (as of the end of the previous cycle) decides: fresh: m = NOW - X,
exact and > 0 (live fresh means a true age below Q, and TNOW came before the JUDGE), and m <= 0 is
refused anyway; stale: m = +M_SPAN as in 2.M. (Review 9, F1: the 27 Nov model used the stale bit AS OF
THE CAPTURE; nothing bounds the time from the capture to the TNOW (a released head held for long, a
busy program), and once NOW - X >= 2^15 the 16-bit difference wrapped negative and m_rule answered the
short side: max PASS / min VIOLATION on a level that had lasted 35,000+ cycles; `test_review9.test_f1_*`
with waits of 2,500 to 63,750 cycles, negative control: the capture's bit.) The verdict is **one-sided on the long side** (`model_v1.m_rule` with m > 0): a max bound
VIOLATION / a min bound PASS if 16 (m - u) >= n_lo + width, else CAN'T TELL; never a max PASS or a min
VIOLATION. Poison, stats (count only; min / max skip it), push modes as any JUDGE.
**Soundness (the argument the formal proof is to carry).** Notation of docs/verdict.md: an edge at
true time p is reported at the start of cycle q with latency L = q - p in (1 - d, 2 + d), d the capture
window (1/K in the K-tick harness); the timestamp is q. Edge to edge: m = q2 - q1, T = p2 - p1 = m -
(L2 - L1), |m - T| < 1 + 2d < 2 = u, symmetric. Edge to NOW: TNOW issues in cycle k and reads NOW = k,
an instant with NO synchronizer: T_now = k - p1 = m + L1 with m = k - q1, so **T_now is in (m + 1 - d,
m + 2 + d): one-sided (always longer than m) and half as wide** as edge to edge. But T_now (edge to the
TNOW instant) is not what a max bound asks: "the level after X lasted more than N" needs the level to
have gone on, which the liveness check gives. JUDGE issues in cycle j >= k + 1; "X is still the
latest" at j means no edge of X's channel was reported in cycles <= j - 1, so the next edge (if any)
is reported at q2 >= j, i.e. its true time p2 = q2 - L2 > j - 2 - d. The level after X lasted D = p2 -
p1 > (j - 2 - d) - (q1 - 1 + d) = (j - q1) - 1 - 2d >= m - 2d. So **D > m - 2d > m - 1 >= m - u**:
- **u = 2 can be reused safely** (D > m - 2 is weaker than what holds), with the existing m_rule (no
  new verdict hardware): this is what v1 does.
- **A tighter rule is possible:** u_now = 1 on the long side (sound for d < 1/2; with the proof's K = 4,
  d = 1/4: D > m - 1/2). It saves one cycle (16.7 ns) on limits of tens of microseconds: not worth a
  second rule and its own proof task; noted for the vernier work (docs/verdict.md's "1 cycle plus a
  few ticks").
- **Only the long side is answered:** D has no upper bound (the level is still going on), so a max
  PASS or a min VIOLATION would be unsound; the edge-to-instant bound T_now < m + 2 + d is never used.
- Guard band (2.D): the NOW end has no pad, no spec level and no skew of its own (`.bound ..., START,
  NOW`: offset 0); X's pad-path delay only makes the true interval longer, so the start's offsets and
  the skew term (kept, conservative) are the whole guard.
- Range: X fresh (counted age below Q = 16,384 cycles, 273 us) gives an exact m; X stale and SEEN
  gives T > M_SPAN - u (136 us) by 2.M (O1). So a NOW limit must be below about 270 us to be judged
  exactly; between 273 us and the 1.09 ms wrap only "at least 136 us" is known (a second stale level,
  age >= 2Q / 3Q, 8 more flops, would reach 819 us: not built).
**Hardware cost.** A 16-bit NOW input on the X / Y write mux (TSGET already muxes 8 timestamps), 2 NOW
tag flops, the liveness term (the tag's OPEN bit, which 2.F's taint needs anyway) and the NOW case in
JUDGE cycle 1's tag logic: about 2 flops and 30-40 gates, about 300-500 um2; no opcode, no new field
value (TSGET's e = 3 was refused).
**What RTL v1's formal proof must add.** (T1) after `tnow r` in cycle k: r = NOW(k), the tags as above
(a one-cycle property). (T2) the tag's OPEN bit = 1 at JUDGE issue iff no edge of X's channel was
latched after X's edge up to the end of the previous cycle (the property 2.F's taint needs too). (T3)
the theorem in the prove4 / prove8 harness (free inputs every tick, unbounded): a JUDGE with Y = NOW
that answers max VIOLATION (min PASS) implies the pin held X's level from X's true edge for more than
(min: at least) N ticks; it never answers max PASS / min VIOLATION, **whatever the delay from the
capture to the TNOW and to the JUDGE** (review 9 F1: the harness must allow delays beyond 2^15 cycles:
a long-wait case, or an abstraction of the counter that lets the wait be arbitrary), and the NOW path
never answers with m <= 0 (a one-cycle safety property). Negative controls: without the liveness check
(T3 fails: a level that ended is judged), with the capture's stale bit (the long-wait case fails), with
m compared to the bound without u (the cover task finds D = m - 1/2), X = NOW answered.
**The two programs (the owner's change gate: two real programs, limits inside the timestamp range).**
1. **SPI referee, tCSL max** (`spi_referee.s`, rule 6: CS low at most 50 us, an example frame-time
   limit; **63 words, was 50**: `mark` at RUN and after the CS fall's `judge 5`, `ldsr 0` in the CS-rise
   handler (the next frame not reported yet; not in the CS-fall path, whose tail after `rel` delays the
   first SCK edge: one more instruction there lost an edge at depth 1), the wait loop's timeout from DL (`tmo CSL_TMO`), and a 10-word timeout
   handler: `tstp 12` (CS still low?), `cmp 1, o` (already reported?), `tnow Y`, `tsget X, 0, fall`,
   `judge 6`, `ldsr 1`, then `tmon 1023, x16; jmp w2`: a wait WITHOUT the frame timer in the main
   loop's own `waits` (the next CS fall re-arms it; an event falls through to the dispatch with no extra
   cycle, which depth 1 needs: it has one cycle of margin at the legal tCSS). (Two versions the sparse
   test rejected, review 9 round: a timer re-armed while CS was high, and an idle loop of its own with a
   `jmp` to the dispatch; each delayed a CS fall by a cycle or more and lost the first SCK edge at
   depth 1.) Tests (`test_ref_spi.py`): every existing SPI
   test (legal traffic, violations, sparse, fuzz, both speed sweeps: the tCSS limit is unchanged) gets
   no rule-6 verdict at all; `test_tnow_cs_held_low_too_long_is_reported_without_waiting_for_the_cs_rise`
   (modes 0 / 3, depths 1 / 2 / 4): frames of 20 and 45 us are silent; frames of 80 and 200 us (8 SCK
   cycles at legal timing with a long pause) and a CS stuck low to the end are each reported as rule 6
   VIOLATION about 50 us after the CS fall, **while CS is still low, once per frame**; 0 CAN'T TELL;
   every other rule's verdict still checked. **Once per frame (review 9 S6.11; Claude's recommendation,
   the owner decides):** until then a frame that stayed low with SCK events going on was reported again
   every 50 us (n_viol counted one violation many times); now SRO[7:0] (unused by this program) holds
   "reported" and the CS rise clears it. The M form ("at least 136 us") would only come if
   no report had been made before the fall went stale, which this program never lets happen.
   Negative control (`test_tnow_spi_negative_control_...`): the program without its CS-level test
   judges an ended 45 us frame at the timeout: the hardware's liveness check makes it CAN'T TELL; with
   that check off too (`Model.NOW_LIVE = False`) it is a wrong VIOLATION, which the checker catches.
2. **UART referee, stuck line** (`uart_referee.s`, rule 3: a low run at most BREAK_MAX = 20 bits, 174
   us at 115200: longer is a line held low beyond any break the protocol allows; **34 words, was 24**
   (23 without its `tshort` instruction, now `.tshort`; the timer is off while RX is high, as for SPI),
   the same structure). Tests (`test_ref_uart.py`): legal frames at 0 / +-1% baud, +-5% baud, the
   glitch fuzz: no rule-3 verdict; the sparse test's 1 ms break: reported once, while the line is low,
   depths 1 / 2 / 4; `test_tnow_stuck_low_is_reported_without_waiting_for_the_end_edge` (depths 1 / 2 /
   4): breaks of 10, 13 and 19 bits silent; 1 ms, 250 us and a line stuck low to the end each reported
   once, about 174 us after the fall, before the line rises; 0 CAN'T TELL; rules 0 / 1 still sound.
   Negative control as for SPI (`test_tnow_negative_control_...`).
Core tests (`test_v1_core.py`): `test_tnow_judges_the_long_side_only_while_the_level_lasts` (max
VIOLATION / min PASS on a level still going on; CAN'T TELL near the bound, never max PASS / min
VIOLATION; flagged CAN'T TELL once the level has ended; X = NOW refused), its negative control
without the liveness check (both answers wrong), and the encoding. (The core test found a bug in the
first model of 2.F's hardware form: the last head kept after REL was not updated; fixed, 2.F.)
**Gate: GO for v1 by the owner's rule.** Two real programs (referees that pass their bus-level tests
against oracles written from the waveform, with negative controls) use `tnow`, each with a limit well
inside the timestamp range (50 us and 174 us; exact up to about 270 us, "at least 136 us" beyond).
Cost: no opcode, about 2 flops and 40 gates, +13 / +11 words in the two programs (both far inside
the 112 / 128-word Referee). It depends on 2.F's OPEN tag bit (needed anyway). What it does not do:
limits above about 270 us (would need a second stale level), and the I2C "SCL held low" check was not
written (the same 11-word handler would serve it).

### V. The formal properties RTL v1 carries (review 9's table, corrected)
Each is a property of the RTL (formal, or lockstep against `spike/model_v1.py` where marked), stated
precisely enough to write; "test" is the model-level regression that pins the behaviour.
| # | Property | Status after review 9 | Test (model) |
| --- | --- | --- | --- |
| M1 | SEEN(ch, e) = 1 iff an edge of that kind was latched since the last cycle the REFEREE's RUN check passed (start_core; a Player RUN does not clear it) | precise | test_f2_*, test_m_* |
| M2 | stale(ch, e) at the end of cycle t => no edge of that kind latched in t - Q + 1 .. t | precise | test_m_* |
| M3 | YOUNG at TSGET = fresh, F = 0, (r + 1 - value) mod 2^16 < Q / 2; the snapshot's r = its trigger timestamp | precise | test_m_negative_control_young_needs_the_margin |
| M4 | (O1) / (I): X old (stale, SEEN, untainted), Y young (SEEN, untainted), EX = EY (= the same capture, P-E1), not ORD => true T > M_SPAN - u | precise since F7 (epoch reuse invalidates) and F3 (taint with the image's SHORT) | test_f7_*, test_m_* |
| M5 | a reporting JUDGE with X or Y not SEEN, never loaded since RUN (F = 1 at reset) or invalidated is INDETERMINATE with FX / FY; in a harness with a free program, the mux word free while halted, and unbounded time, every reported PASS / VIOLATION is sound against the current source | precise since F2 / F7 | test_f2_*, test_f7_*, test_f2_mux_change_* |
| M6 | (O2): a flag JUDGE with one end not SEEN answers m_rule(+-64) unless that end is fresh and |m| < 64 (exact); both not SEEN: A; a register never latched since reset is stale with value 0, and an order claim about an edge that never happened treats it as infinitely early | precise (never-latched case: S6.10) | test_f2_order_test_*, test_t9_* |
| T1 | after `tnow r` in cycle k: r = NOW(k), F = 0, O = 0, SEEN, YOUNG, NOW, epoch = the current one, no K tags; the ch field is ignored | precise | test_tnow_* |
| T2 | X's OPEN tag = 1 at JUDGE issue iff no edge of X's channel was latched after X's edge up to the end of the previous cycle (P-F1 / P-F2 for the same-cycle cases) | precise | test_tnow_*, test_t4_* |
| T3 | a JUDGE with Y = NOW answers only max VIOLATION / min PASS, and those imply the pin held X's level for more than (at least) N; never with m <= 0; never with Y's NOW tag invalidated (N1: the TNOW came after X's capture); for EVERY capture-to-TNOW and TNOW-to-JUDGE delay (live stale bit) | precise since F1; the BMC must reach past 2^15 cycles (or abstract the counter) | test_f1_* (2,500 .. 63,750 cycles), test_n1_* |
| F-S2 | the taint state (AGE, SHB, snapshot SHB / OPEN, the released head's too, tag SHB / OPEN) equals the level definition (the level before the edge, and after it to the next edge or the JUDGE) with the image's SHORT | precise since F3 (one SHORT per run) | test_t4_* (fuzz, 0 differences; negative control: the released head not closed), test_taint_hardware_form_* |
| W1 / W2 | P-W1 (WAITP on inputs 12-15 reads s2), P-W2 (an edge reported in k sets W for a BR in k + 1); the TWIN in force at acceptance and at an edge's report is the image's | precise (TWIN: F5) | test_review5_wtiming_*, test_f5_* |
| P / Q | poison, RESYNC (needs S and the last-read mark), REL clears the mark and keeps the released head readable (F6), LOST, gap, queue constancy, the snapshot lemma; P-E1: a capture taking epoch e invalidates the tags of epoch e (edge AND NOW tags; the NOW rule honours it, N1) | precise | test_poison_*, test_f6_*, test_f7_* |
| D | the guard band's soundness (2.D) | brute force, not a formal property | test_guard_* |
The remaining review 9 spec items (S6.1-S6.10: tag reset values, stats for all 16 bounds, SHORT 63,
`tnow`'s ch field, "missed" and its clear at start_core, SEEN owned by the Referee and global writes
refused while any engine is in its RUN check, the same-cycle cases P-F1 / P-F2 / P-F3 / P-E1, FX's
causes and priority, "F including the taint", the never-latched case) are written in `isa_v1.yaml`
(machine.timestamp_tags, tag_reset, epoch_reuse, edge_ts_snapshot, JUDGE, TSGET, image_config).

## 3. Coverage: the three measurements, and the event-loss mechanism

**The measurements (owner, 18 Nov; `spike/tests/test_ref_i2c_gate.py`)** replace the single 5% gate.
Queue depth 2, on two declared buses: "fast" (10 ns edges, 2 ns skew: what the whole-cycle traffic
really is; short-level threshold 7 cycles) and "slow" (the example bus: 186 ns RC rises, 20 ns falls,
5 ns skew; threshold 20 cycles); pad thresholds 0.242-0.606 on both. Three program states are
reported: **A** = the stateless program of 18 Nov morning (5-cycle taint, the old window rule);
**B** = after tasks 1-2 of 18 Nov evening (the window's STOP case, M), still the 5-cycle taint;
**C** = the v1.0 program (102 words): + the per-channel taint derived from the `.line` (2.F) and the
holds it needs. B's numbers are the same program as C with its `tshort` lines removed
(`GATE_TAINT5=1`), except where marked.

**1. Per rule** (one rule violated at a time, intervals down to 10% of the minimum, floor 5 cycles,
3 seeds): violating intervals of at least 5 cycles unjudged (tLOW, tHIGH, whose interval IS one level:
from SHORT + 1 cycles, 8 on the fast bus, 21 on the slow one; the counts differ from A's accordingly).
Target < 5%. Causes that are truly ambiguous are split out: the 300 ns band, the end edge's
close-edge window, an end next to a level the taint flags (it may be a runt), the first START after
RUN (0 since M).

| Rule | fast, A | fast, C | slow, A | slow, B | slow, C |
| --- | --- | --- | --- | --- | --- |
| tSU;DAT | 0 of 436 | 0 | 436 of 436 | 436 of 436 | 436 of 436: **cannot be judged by this program on this bus** (every violation inside SCL's rise window) |
| tLOW | 0 of 1,032 | 0 | 0 | 0 of 851 | 0 of 851 |
| tHIGH | 0 of 890 | 0 of 837 | 0 | 0 of 464 | 0 of 464 |
| tHD;STA | 6 of 43 (5 band, 1 first START) | 5 of 43 (11.6%): all in the band | 11 (10 band, 1 first) | 10 (23.3%): band | 10 (23.3%): band |
| tSU;STA | 0 of 20 | 0 | 0 | 0 | 0 |
| tSU;STO | 0 of 52 | 0 | 10 (19.2%): window | 10: window | 10 (19.2%): window |
| tBUF | 0 of 52 | 0 | 0 | 0 | **13 of 52 (25.0%): next to a tainted level** (a STOP-to-START SDA high of 20 cycles or less: on this bus it may be a runt) |

Outside the truly ambiguous cases nothing is unjudged on either bus (asserted). Counting everything,
the target is missed by tHD;STA on both buses (its band is the window's own boundary: H +- 3.0 cycles
fast, +- 4.9 slow) and by tSU;STO and tBUF on the slow bus.

**2. First violation reported** (owner, 18 Nov evening: three numbers, each defined exactly; printed
by the test). In each transfer with a gross START / STOP violation (a START / STOP rule under half
its minimum, or an SDA fall in the 300 ns window: rule 10, 2.R), the first one, counted as:
- **(i) VIOLATION + the strict 300 ns band:** reported as VIOLATION, or an SDA fall in the window
  with -m >= H - M, or a tHD;STA with m <= H + M (H = 300 ns = 18 cycles; M = 2 cycles + how far the
  declared bus lets an SCL fall and an SDA edge move at the pads: 3.0 cycles fast, 4.9 slow);
- **(ii) (i) + the 18 Nov band extension:** + a START / STOP whose OWN next SCL fall lies within
  H - M .. H + M (whether it is a START / STOP at all is inside the band);
- **(iii) (ii) + "u" by the proof** (the only "u" the owner accepts): the two edges are within the
  proved ordering window (the snapshot lemma: edges reported 0-1 cycles apart are ORD; with
  whole-cycle edges a true interval |m| <= 1 cycle), so no instrument sampling at this clock could
  order them;
- **(iii') (ii) + "u" by the verdict rule** (the 18 Nov definition, for comparison): CAN'T TELL is what
  the verdict rule gives for that interval and bound (u = 2 cycles plus the bound's guard). **It
  differs from (iii):** the fifth review found it is the negative holds of m in {-1, -2} on the fast
  bus and {-1, -2, -3} on the slow one; the cases measured are m = -2 (fast) and -2 / -3 (slow): two
  edges reported 2-3 cycles apart, which the snapshot DOES order (outside ORD); they are CAN'T TELL
  only because bound 10's VIOLATION needs m + 2 <= n_lo (n_lo -0.38 cycles fast): the verdict rule's
  u and the guard, not the ordering window. So (iii) = (ii) here: no gross violation lies inside the
  proof's window. **This is largely by construction** (review 7, claim 5): the START / STOP rule
  entries (tHD;STA, tSU;STA, tSU;STO, tBUF) enter the measurement with m >= 5 cycles, so only an "rx"
  entry (an SDA fall in the window, rule 10, m <= -1) can be inside |m| <= 1, and only with m = -1;
  (iii) can differ from (ii) only by such entries (the gate test prints this).

| Bus, depth | VIOLATION | strict band | extension | u (proof) | u (rule, beyond) | (i) | (ii) | (iii) | (iii') |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| fast, A, d2 (review 5) | 86 | 11 | 5 | 0 | 2 | 89.8% | 94.4% | 94.4% | 96.3% |
| fast, B, d2 | 85 | 11 | 5 | 0 | 2 | 88.9% | 93.5% | 93.5% | 95.4% |
| **fast, C, d2** | 86 | 11 | 5 | 0 | 2 | **89.8%** | **94.4%** | **94.4%** | 96.3% |
| fast, C, d4 | 89 | 11 | 5 | 0 | 2 | 92.6% | 97.2% | 97.2% | 99.1% |
| slow, A, d2 (review 5) | 37 | 30 (strict + extension, not split then) | | - | 4 | - | 62.0% | - | 65.7% |
| slow, B, d2 / d4 | 36 / 38 | 21 | 9 | 0 | 5 | 52.8% / 54.6% | 61.1% / 63.0% | 61.1% / 63.0% | 65.7% / 67.6% |
| **slow, C, d2 / d4** | 26 / 26 | 21 | 9 | 0 | 5 | 43.5% | 51.9% | 51.9% | 56.5% |

(of 108 transfers each; the gate test records (iii) as measured, so a regression shows, and does not
assert the 95% target.) **The fast bus misses the 95% target by (iii) at depth 2 (94.4%: 102 of 108,
one transfer short) and meets it at depth 4 (97.2%).** Its misses at depth 2: 4 "other" (an event
lost to a full queue while the SDA event is held for its 300 ns window; a second data change within
300 ns of the fall; a tBUF whose STOP came 3 cycles after SCL's rise) and 2 inside the verdict rule's
u + guard.
**The slow bus, and why (corrected 19 Nov after the fifth review).** Of its 52 misses (C, d2): **26
lie inside bound 12's own guard band** (the J test "certainly less / more than 300 ns": on this bus
it resolves m <= 8 and m >= 23 cycles, a band of 9..22, wider than the measurement's 13.1..22.9; a
window fall with -m = 9..13 is "missed" by the measurement but is inside J's honest CAN'T TELL), 6
inside the end edge's close-edge window (a STOP within 10 cycles of a slow SCL rise), 5 inside the
verdict rule's u + guard, and 15 other (events lost to a full queue while held, longer on this bus,
and second data changes). The README and this section said until 18 Nov "its order tests need edges
about 11 cycles apart (bound 14)": wrong; the cause is bound 12's band. The measurement band (fast
15.0..21.0, slow 13.1..22.9 cycles) is not what bound 12 resolves (fast 16..20, slow 9..22): on the
fast bus J is narrower than the measurement's band, on the slow bus wider.
**What the longer taint costs (C against B):** the fast bus nothing measurable (7 cycles; -1 to +1
transfers between B and C is the holds' timing); the slow bus 10 transfers at depth 2 (61.1% ->
51.9% by (ii)), all from verdicts next to SDA / SCL levels of 20 cycles or less, which on this bus may
be runts.

**3. Lost after an ambiguity:** JUDGEs poisoned after an ambiguity, all mixes: **0 on both buses**
(A, B and C; before the stateless program: 3,007 fast, 7,588 slow), by construction (2.P). The old
all-mix gate (violating intervals of >= 5 cycles unjudged, every rule, every mix, F on), split by
cause:

| | old gate | event lost (queue full) | in the 300 ns band | other |
| --- | --- | --- | --- | --- |
| fast, A | 342 of 5,807 (5.9%) | 76 | 33 | 233 |
| fast, B | 350 (6.0%) | 87 | 33 | 230 |
| **fast, C** | **506 (8.7%)** | 85 | 33 | 388 |
| slow, A | 519 of 5,614 (9.2%) | 94 | 51 | 374 |
| slow, B | 558 (9.9%) | 165 | 50 | 343 |
| **slow, C** | **2,223 (39.6%)** | 162 | 49 | 2,012 |

"Other" is mostly the taint on the 10% and 2% mixes (levels down to 5 and 2 cycles: on the slow bus
every level of 20 cycles or less may be a runt), edges within the guard band of each other, and the
first START after RUN (none since M).

**Mechanism chosen: the snapshot queue, depth 2 (owner, 18 Nov).** The per-rule measurement is
identical at depths 2 and 4 on both buses; depth 2 costs about 14,000 um2, depth 4 about 42,000.
Depth 4 is better on measurement 2 (99.1% against 96.3% on the fast bus: the queue-full losses above).
The 17 Nov table of the old gate by depth, for the record (the 17 Nov program, whole-cycle mixes):

| Traffic mix (data hold 0-800 ns) | queue depth 1 (v0.3) | depth 2 | depth 4 | rule slots |
| --- | --- | --- | --- | --- |
| intervals down to 70% of their minimum | 0 of 742 | 0 | 0 | 0 |
| down to 50% | 0 of 1043 | 0 | 0 | 0 |
| down to 30% | 347 of 1302 (26.7%) | 0 | 0 | 0 |
| down to 10% | 1178 of 1541 (76.4%) | 0 | 0 | 0 |
| down to 2% (165 intervals under 4 cycles) | 1046 of 1281 (81.7%) | 67 (5.2%) | 0 | 0 |
| **all mixes** | **43.5%** | **1.1%** | **0%** | **0%** |
| area | - | +14,000 um2 (1.2% of the core) | +42,000 um2 (3.5%) | 8 slots: +83,000 to +218,000 um2 (6.9% to 18.0%) |

(The current program carries the 300 ns window, the windows and F, each of which costs coverage of
its own: measured above; the stateless referee at depth 1 / 2 / 4 on the same mixes: 36.4% / 9.2% /
8.5%, `test_snapshot_queue_depth_against_the_gate`.)

**Rule slots, as measured** (`spike/rule_slots.py`, `spike/tests/test_rule_slots.py`): 8 slots, each
an end edge with an optional level qualifier, a start edge and an optional three-valued order
condition, evaluated in hardware on every edge. Sound on every mix, 100 random seeds and 4 directed
corner cases; nothing is ever lost. Not chosen: 6 to 16 times the area of the depth-2 queue, and they
cannot judge rules that need protocol state or a protocol nobody built a slot kind for. They
implement the strict reading (rx = 0), not 2.R.

**A second limit (SPI referee, 17 Nov):** a firmware referee is limited by throughput as well as by
bursts. Every SCK edge is an event, and the SPI referee follows SCK half periods of 14 cycles or more
without losing one (SCK up to about 2.1 MHz at 60 MHz), **the same at queue depth 1 and 2**: a queue
absorbs a burst, not a faster steady rate. Judging a 5-10 MHz SPI bus needs the rules checked in
hardware (rule slots) or a sampled subset of edges.

| SCK half period (cycles) | 8 | 9 | 10 | 11 | 12 | 13 | 14 | 15 | 16 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| events lost, depth 1 (12 frames x 16 bits) | 192 | 192 | 192 | 132 | 132 | 72 | 0 | 0 | 0 |
| events lost, depth 2 | 156 | 120 | 96 | 72 | 48 | 24 | 0 | 0 | 0 |
| events lost, depth 4 | 132 | 106 | 80 | 53 | 26 | 0 | 0 | 0 | 0 |

## 4. Words per program (model; every row passes its bus-level test)

Engine sizes in v1 (owner, 18 Nov): **Player 96 words; Referee 112 or 128 words** (the synthesis
estimate decides; the model, the assembler and image format 5 support both, default 128,
`test_referee_memory_112_and_128_words_image_format_5`).

| Program | v0.3 words | v1 words | Engine (fits) | Uses |
| --- | --- | --- | --- | --- |
| UART TX / RX, 8N1 | 18 / 16 | 18 / 16 | Player | none |
| UART TX, 8E1 | - | 22 | Player | C2 |
| UART RX, 8E1 | - | **33** (42 before the A fix) | Player | A (`push o`), C2, C1 (Z) |
| SPI controller, modes 0-3 | 29 + 28 (two files) | 26 (one file) | Player | A |
| SPI target, modes 0-3 (SCK up to 4.29 MHz) | - | 39 | Player | A |
| CAN 2.0A TX (data frames, ACK check) | - | **65** | Player | A (`cmp o`, `push o`), C1 (U), C2, C3 |
| CAN 2.0A RX (data frames, ACK) | - | **125** (120 with B) | **none: not a v1 program** (over the 96-word Player; the Referee has no CRC unit) | A (`push o`, `cmp o`), C1 (U, Z), C2, C3 |
| I2C Fast-mode referee, P only, 8 rules (comparison; three states in RC0, no `.bus`, no windows) | 10 (one rule) | 56 | Referee (112 / 128) | E1, E2, P |
| I2C Fast-mode referee, **stateless**, P + K + J + W + M + F + the 300 ns window, **8 rules + "tHD;STA\|tHD;DAT"**, `.bus` / `.rx` declared | 10 (one rule) | **96** (102 until review 9 made its 6 `twin` / `tshort` prologue lines image configuration; 16 spare at 112, 32 at 128) | Referee | C1 (A, W), D, E1, E2, F (`.tshort`), J, K, M, P, R, W (`.twin`) |
| SPI timing referee, modes 0 and 3, 6 rules (tSU, tCH, tCL, tCSS, tCSH, tCSD) + tCSL max at a timeout (T) | - | **63** (50 without tCSL) | Referee | A (`cmp o`: once per frame), E1, E2, K, M, P, T |
| UART timing referee (runs >= 1 bit - tol; one-bit low runs <= 1 bit + tol; a stuck line at a timeout (T)), `.bus` declared, stateless | - | **34** (23 without the stuck-line rule; `.tshort` is image configuration since review 9) | Referee | C1 (A), D, E1, E2, F (`.tshort`), J, M, P, T |

**Used by** (real programs that pass their bus-level tests AND fit a v1 engine; "-" = not an
instruction, decided by the owner):

| Candidate | Programs | Count |
| --- | --- | --- |
| A, with the `o` fix | SPI controller, SPI target; `o`: UART RX 8E1, CAN TX | 4 |
| B | none (dropped 18 Nov evening) | 0: **DROP** |
| C1 | every program over 64 words (CAN TX on the 96-word Player, the I2C referee); new conditions: UART RX 8E1, CAN TX, I2C, UART referees | 5 |
| C2 | UART TX / RX 8E1, CAN TX | 3 |
| C3 | CAN TX (CAN RX: model only) | **1: owner** |
| D (`.bus`) | I2C referee, UART timing referee | 2 |
| E1, E2 | I2C, SPI and UART referees | 3 |
| F's `tshort` | I2C referee, UART timing referee | 2 (and a soundness mechanism) |
| J | I2C referee, UART timing referee | 2 |
| K | I2C referee, SPI referee | 2 |
| M | I2C, SPI and UART referees (sparse traffic) | 3 (and a soundness-and-coverage mechanism: owner, MUST) |
| T (`tnow`) | SPI referee (tCSL max), UART referee (stuck line) | 2 (the change gate: 2.T) |
| W, R | I2C referee | 1 (soundness mechanism / definition: owner) |
| P, Q, F, G, stats | - | owner |

**Still to write, and what each one decides:** I2C controller and I2C target (SRO width); tVD;DAT in
the I2C referee (it needs to know what follows); CAN arbitration and error frames; the rule-table
front end (owner, 18 Nov: the stateless rules as a table the assembler turns into the referee and its
guards).

## 5. Other changes in v1

- **Image format version 5, 8-bit addressing** (version 4 until review 9). Per-engine image = program
  (the engine's own size P: Referee 112 or 128, Player 96) + 16 bounds x 2 words + the claimed-pin mask
  + 6 configuration words (TWIN 4, SHORT 2: 2.W, 2.F) = P + 39 words (167 at 128, 151 at 112, 135 at
  96), so the host's engine-image address is 8 bits; the RUN check takes 8 + P + 39 cycles (175 at
  128, 111 at 64). Global word 1 = format 5; global word 7 = G's pulse (`isa_v1.yaml` images). The
  Player ignores the configuration words.
- **Two engines** from one parameterized module: Referee (full, **112 or 128 words**) and Player (no
  judge hardware, owns the CRC unit, **96 words**). The fetch path of both: its own read path,
  readback through a separate port, pc copies per 16-word bank.
- **Stats (owner, 17 Nov; built):** count-only counters (PASS, VIOLATION, CAN'T TELL, poisoned; 16
  bits, saturating) for **all 16 bounds**; min / max of m only for bounds 0-3 (an M verdict does not
  update them). Every JUDGE that reports counts (any push mode); a flag JUDGE (J) does not. The host
  latches one bound's counters into the shadow (bounds 4-15 read min / max as 0) and reads them byte
  by byte, as before. Cost: 12 more bounds x 4 x 16 bits = 768 flops, about 37,600 um2 (3.1% of the
  core); 3 counters per bound (dropping the separate poisoned counter for bounds 4-15) would save
  9,400 um2. Test: `test_stats_count_every_bound_and_keep_min_max_for_bounds_0_to_3`.
- **tVD;DAT (max 900 ns) is not judged:** the spec applies it to data and ACK bits only, and at the
  SDA edge the program cannot know whether a STOP or repeated START follows.
- **CAN timing, stated precisely:** the CAN TX's edges are up to 7 cycles late at a data-byte
  boundary. At 500 kbit/s (120 cycles per bit, 16 tq of 7.5 cycles) that is about 0.9 tq, which a
  receiver absorbs only with SJW >= 1 tq; at 1 Mbit/s (3.75 cycles per tq) it is 1.9 tq, more than
  SJW 1. The tests do not model resynchronization or a clock ppm on the CAN side.
- Open question from v0.3 (`docs/isa-timing.md` section 10, item 3): count ORD edges in the stats?

## 6. Area (estimate, flops at 49 um2 routed average)

| Addition | um2 |
| --- | --- |
| A, C1 (both engines) | about 2,100 (B's 8 flops, about 400, dropped) |
| C2, C3 (Player) | about 2,500 |
| D, E1, E2, J, K, P (Referee) | about 3,500 |
| W (92 flops, counted in 2.W) | about 4,500 |
| M (about 30 flops + a 16-bit subtract at TSGET, 2.M) | about 2,000 |
| F (90 flops at depth 2 in the hardware form of review 7 S2, 2.F) | about 4,400 |
| T (`tnow`: about 2 flops + 40 gates, 2.T; only if the owner takes it) | about 400 |
| Section 3 mechanism | 14,000 (queue depth 2, owner 18 Nov) |
| **Total** | **about 33,600 (2.8% of the 8x4 core) with T, 33,200 without**, before G and the stats counters (37,600; section 5), and the Referee's program memory (112 / 128 words: +48 / +64 words x 16 bits over the RTL's 64; Claude's synthesis estimate decides) |

The plan's budget for the ISA v1 additions was 28,000 um2 (it predates W, M and the per-channel F).

## 7. Post-tag diffs (v1.1, under the change gate)

Numbered changes after the tag `isa-v1.0`, each with its date and who decided it. The RTL, the
tools and `spike/` follow them; the tag's text above is unchanged except where noted.

1. **Player image (owner, 2 Dec 2026; RTL v1 slice 1).** Player: image words P..P+38 other than the
   pin mask must be 0; the RUN check refuses otherwise. (The Player stores only its program and the
   claimed-pin mask; the other words read 0, so the CRC the RUN check computes differs from the
   host's.) `spike/asm_v1.py` writes 0 there for `Assembler(..., player=True)` / `--player`.
2. **Configuration words (owner, 2 Dec 2026; RTL v1 slice 1).** Bits 15:12 of the six configuration
   words (P+33..P+38) must be 0; the RUN check refuses otherwise (they are stored as 12 bits).
3. **A jump target at or above the engine's size (owner, 2 Dec 2026; RTL v1 slices 2, 3).** The
   7-bit address `a` can name a word at or above P in an engine of 80, 96 or 112 words. A TAKEN
   JMP, BR or LOOP with such a target **halts the engine with the sticky PC_FAULT**: as HALT does
   (the pc stays on the jump, LOOP does not count, open-drain pins are released), plus PC_FAULT, which
   the host reads in the engine status ('Q' e 2) and clears like the other sticky status bits (its
   read clears it, and so does a RUN). Reason: a bad image must fail loudly, never restart silently
   (slice 2 set pc to 0). The assembler still refuses such a target, so only a hand-made image
   reaches it. The tag's model fetched the image word at that address (a bound or configuration
   word), which the hardware does not have in its program memory. A halted pc stays in range.
4. **512-word programs (owner, 11 Dec 2026, D-032: design B with fixes; SRAM step 2).** Each engine's
   program is an IHP 512x16 SRAM. `JMP a` and `LOOP a`: `a` is bits 8:0, an absolute address (the
   tag's `a` was 6:0 and the assembler wrote 0 in 10:7, so every old encoding keeps its meaning).
   `BR c, pa`: bits 6:0 (the tag's `a`, renamed `pa` in the tables because JMP's `a` grew); the
   target is {pc[8:7] of the BR's own address, pa}, a word of the BR's own 128-word page. pc is 9
   bits; pc + 1 runs across pages and wraps to 0 after the last word. Diff 3 is unchanged (in a
   512-word engine no target is missing, so PC_FAULT can't fire there). The assembler turns a BR
   to another page into `br !c, skip; jmp target; skip:` (taken: 2 cycles, not 1; not taken: 1),
   pads with NOPs when that pair would straddle a page edge, iterates the layout to a fixpoint,
   reports every insertion with its address and cycle cost, and refuses an insertion inside
   `.exact` ... `.endexact`. Image format 6 = format 5 with P up to 512 (551 words, a 10-bit image
   address; the host port's bank command 'H' gives its top 2 bits; an engine's computed CRC reads
   at image address 1023). `spike/isa_v1.yaml` (fields `a` 8:0, `pa` 6:0), `asm_v1.py` (layout,
   sizes up to 512) and `model_v1.py` (BR's page) follow; docs/isa-timing.md 0b, diff 34.
5. **A new global config releases the pins (owner, 19 Dec 2026, after an outside review).**
   An accepted write to the global config (only while both engines are halted) clears both engines'
   `ran`: every engine pin is released (uio not driven; uo_out reads 0, as these pads cannot float)
   until that pin's engine passes its next RUN check on the new config. Before, a config written
   after a RUN applied at once: a pin given a new owner or mode drove its old level before any check,
   and kept doing so if the check then failed. A refused write (an engine running) changes nothing.
   HALT alone still keeps push-pull levels. `model_v1.py` and `tools/refmodel.py` follow;
   docs/isa-timing.md 0b, diff 36.
6. **A passed RUN check releases the open-drain pins (owner, 19 Dec 2026, after a review of diff 5).**
   When engine e's RUN check passes, every open-drain pin's output value in e is set to 1 (released),
   as HALT does. Otherwise a pin that was push-pull and low when e halted, and open-drain in a new
   config, would hold its line low from the RUN on, even if the new program never touches it. With the
   config unchanged nothing changes (HALT already released those pins); push-pull pins keep their
   levels. `model_v1.py` follows; docs/isa-timing.md 0b, diff 37.
7. **The host reads the `missed` flags (owner, 21 Dec 2026, after an outside review).** Host interface
   only: no instruction, verdict or flag changes. A pulse that one clock sample sees sets edge_ts's
   sticky `missed` flag of that judge channel, and the Referee trusts nothing on that channel until
   its next RUN. Until now the host could not see it: the counters can look healthy (rules on other
   lines still PASS) while the rules on that line answer CAN'T TELL or nothing. 'Q' 0 3 answers
   {0000, missed[3:0]}, bit i = judge channel i. It is a pure read: it clears nothing. The flags
   still fall only at reset and when the Referee's RUN check passes. The Player ('Q' 1 3) is
   refused. A chip without this diff refuses 'Q' 0 3: a host must take that as "not supported",
   never as "no flag set". `tools/refmodel.py` (`missed()`) follows; docs/isa-timing.md 0b, diff 38.

Text-only corrections (no semantics): `isa_v1.yaml` global word 1 "format version (4)" -> (5), the
`per_engine` comment "image format 4" -> 5, `edge_ts_snapshot.seen` "8 + P + 33" -> "8 + P + 39";
`asm_v1.Assembler.image` docstring "format 4" -> 5; `model_v1.py` docstring "format 4, 161 words" ->
"format 5, 167 words" (and the RUN-check comment, 8 + 167); `spike/README.md` "image format 4" -> 5.
