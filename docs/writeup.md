# Referee: write-up

*A living document, updated at every checkpoint. Status as of 1 January 2027; some sections still describe earlier steps
and say so by date. Where something is
in progress, planned or only in the model, the text says so. The README has a one-page claim
ledger: each claim, its evidence tier, and the command that checks it again; the
[evidence chain](evidence-chain.md) follows one timing rule from a datasheet to a verdict, link by link.*

## 1. What Referee is

Referee is a programmable protocol emulator that checks timing on the wire. The submitted chip (frozen
RTL, section 2) has two engines that run firmware, each with a 512-word program memory: the **Player**
generates traffic, and the **Referee** watches the pins and checks timing rules compiled from datasheets.
Protocols are programs, not fixed logic, so the same hardware takes new protocols after fabrication: 27
protocol examples, from UART, SPI and I2C to MIDI, CAN and ARINC 429, are written as firmware for the
frozen chip, each with a timing contract that judges it (the catalog is in the
[README](../README.md#the-examples), the details in [`protocols.md`](protocols.md)). About half of them
only transmit (USB low-speed and FlexRay among them; the quad SPI only writes), most of the rest take one
role (SPI and I2C controllers, an IO-Link master port), and VGA sync and IRIG-G are not serial buses. All of them run on the reference
model and on the chip's RTL in simulation; there is no silicon yet, and none has run against a real
device. A new protocol is a new Player program and a new contract, not a new chip; the held-out round
(section 14) tests that on protocols drawn after the freeze.

Most protocol emulators answer one question: can this chip speak protocol X? Referee also answers
a second one: **did this bus, ours or anyone else's, keep its timing contract?**

Referee speaks serial protocols written as firmware, and it judges buses. Point four input pins at
a bus and load a short program, and for every interval the program names (for example, I2C's data
setup time before each SCL rise) it answers whether the bound was met. The answer has three values:

| Verdict | Meaning |
| --- | --- |
| PASS | the real interval met the bound |
| VIOLATION | the real interval broke the bound |
| CAN'T TELL | the chip cannot decide from what it saw |

The third value is the point, because it makes a promise possible:

**Referee is built never to give a wrong timing verdict: when the measurement cannot settle it,
the chip answers CAN'T TELL.**
Proved for every interval between two snapshot edges on the chip's own RTL (unbounded, under written
assumptions). The ISA v1 referees (I2C Fast-mode, SPI, UART) run on the chip's RTL,
and an independent oracle checks every PASS and VIOLATION they give against the true interval.

A chip that samples pins with its own clock cannot know when an edge happened to better than about
a clock cycle, and a sample taken right at an edge can go either way. A two-valued checker hides
that, and with a margin of exactly one cycle it can be wrong, not only blind (our own proof fails
with u = 1; section 3). Referee carries the uncertainty into the verdict instead.

CAN'T TELL is a bounded band, not a hedge. It covers measured intervals within u = 2 cycles (about
33 ns at 60 MHz) of the limit, plus timestamps that a flag marks as untrustworthy. Today the promise
is **proved** for every interval between two edges of a snapshot, under assumptions that are written
down (section 3). That a referee program judges the right edges for its protocol rule is tested, not
proved. A tool that refuses to guess is what you want
when the question is "does this part meet its datasheet?".

The second idea is that **timing rules are firmware too**. A rule nobody planned for, on a
protocol nobody planned for, is a new program, not a new chip (section 7).

## 2. What is on the chip

**The submitted chip:** RTL v1 with all 11 slices and the read-only `missed` register, frozen at `609cd9f`,
hardened as submission build B (run 51928981314; [`freeze.md`](freeze.md)). It exists in simulation,
gate-level simulation and the sign-off tools; there is no silicon, and the one board run used an earlier
RTL (section 11). The README has a [block diagram](../README.md#architecture); how the chip got here, from
one engine to two and through the eleven RTL v1 slices, is in section 12.

- **Two timing engines, one instruction set.** Engine 0, the **Referee**, emulates and judges; engine 1,
  the **Player**, only emulates. Both run ISA v1.0 (30 instructions; section 5 and
  [`isa-timing.md`](isa-timing.md)). Every instruction takes exactly one clock cycle except the three
  waits, and a `set` or `sho` changes its pin exactly one cycle later. Two deadline registers keep
  schedules free of drift: one for the schedule, one for timeouts. Each engine has separate input and
  output shift registers; the Player has a CRC / parity unit where the Referee has the judging hardware.
- **512 words of program per engine**, each in its own IHP 512 x 16 SRAM macro, in 128-word pages (image
  format 6). `jmp` and `loop` reach any word; the assembler turns a branch to another page into a jump
  pair and lists its cost. The UART transmitter is 18 words, the I2C controller 70, the largest Player
  program (the CAN receiver) 344.
- **An edge-timestamp unit** on four judge channels (by default `ui_in[4..7]`, input-only pads; a mux can
  pick a `uio` pin instead): every rising and falling edge gets a 16-bit timestamp in hardware.
- **A snapshot queue of depth 2.** A trigger edge (a set of channels and directions, with a
  level-qualified second term) freezes all timestamps at one instant, one cycle after the trigger is
  reported. Edges too close to the trigger to put in order are flagged (ORD). A capture that finds no
  free slot is counted in LOST and poisons the Referee until the program's `resync`.
- **A three-valued verdict block** with 16 bounds. `judge` compares the interval between two snapshot
  timestamps with a bound written in nanoseconds, with u = 2 cycles (33 ns at 60 MHz). Each bound is a
  band whose width holds the guard band the assembler derives from the declared bus. The mechanisms of
  section 5 (idle-safe judging, the short-level flag, close-edge windows) turn what cannot be settled
  into CAN'T TELL, and `tnow` judges a level that is still going on.
- **Counters and a verdict FIFO**, so the host can read counts (PASS, VIOLATION, CAN'T TELL and poisoned,
  for each of the 16 bounds; extremes for bounds 0-3) and every verdict, or only the non-PASS ones,
  without streaming each one. A G pin pulses on every non-PASS verdict, for a scope.
- **A host port and checked images.** A UART port (115200 baud at power-up, up to clock / 20) with
  4-byte commands loads the images and the global configuration, and moves bytes through each engine's
  IN and OUT FIFOs. Each image carries a CRC, and RUN refuses an image that fails it or claims a pin its
  engine does not own. No pin is driven before the first successful RUN
  ([`info.md`](info.md) has the pins and every command).


### Non-intrusive by construction

```
                 the bus being judged (SDA, SCL, CS, ...)
                                   │
                                   ▼
  ui_in[4..7]   input-only pads: there is no output driver behind them
                                   │
                                   ▼                 global config word 6, per channel:
        judge-channel mux  <──── uio_in[0..7]   <──  "watch a uio pin instead" (the only
        (default: ui_in)          (bidirectional       intrusive option; NI = 0 when any
                                   pads)               channel selects it)
                                   │
                                   ▼
        2-flop synchronizers ──> edge_ts ──> snapshot (queue) ──> verdict ──> FIFO / stats ──> host
                                                                    │
                                              every verdict header carries the NI bit
                                              (1 = all four channels on ui_in)

  Pin drivers exist only on uio[0..7] and uo_out. Only the engines drive them (plus the host UART's
  TX on uo_out[4]): an owned pin, after a checked RUN, one cycle after a `set` / `sho`. Nothing on
  the judging path has an output.
```

The judging path, from the pad to the verdict, has no connection to any pin driver. The
judge-channel mux can route a channel to a `uio` pin instead, so that the Referee can judge a bus
the Player is driving; that is the only intrusive configuration, and the verdict header and the
engine status both carry the NI bit, so a report says which it was. (A Referee program could still
own and drive `uio` pins of its own; its image's pin claims, checked at RUN, say whether it does.)

## 3. What a verdict means, and what is proved

The rule, with m the measured interval and N the bound (both in cycles), for a minimum bound:
PASS if m - u >= N, VIOLATION if m + u <= N, CAN'T TELL otherwise (mirrored for a maximum).
Bounds written in nanoseconds are rounded so that each side stays sound whichever way the
conversion rounds.

**Proved (SymbiYosys, unbounded):** external edges are placed on a grid of 4 or 8 steps per clock
cycle, and a sample taken next to an edge may resolve either way. Under that model, for any two edges
a program reads from a snapshot (a rise, a fall or the last edge, on the same pin or on two pins, after
any trigger), a PASS or VIOLATION is never wrong about the interval between the moments the pads
switched; the same holds for a level judged against `tnow`. The proof runs on the chip's own
`edge_ts.v`, `snapshot.v`, `verdict.v` and `engine.v` at the chip's sizes (16-bit timestamps, 4
channels), in three steps: pins to snapshot entry, two entries to a verdict, and snapshot entry through
`tsget` / `judge` to the verdict block. What one step assumes another proves; that they fit together is
an argument on paper ([`verdict.md`](verdict.md#every-interval-kind-at-16-bits)). A verdict is right for
a true bound anywhere in the programmed band, which covers the rounding of bounds written in
nanoseconds. (The first proof, 6-bit timestamps and two kinds of interval, still runs.)

**Why the third answer exists.** With u = 1 instead of 2 the proof fails, and the counterexample
is kept ([`docs/results/verdict_u1_counterexample.md`](results/verdict_u1_counterexample.md)): a
true interval of 1.25 cycles is measured as 0. A one-cycle rule calls that a PASS against a 1-cycle
maximum, which the true interval breaks. The reason is that each edge's report delay depends on
where it falls against the clock, and a sample inside the flop's window can resolve either way: one
edge's delay lies between 1 - 1/K and 2 + 1/K cycles, so an interval can be off by more than one
cycle. The 1.25 is the figure on the proof's coarse grid (a window of one step, a quarter cycle, each
side). In silicon the excess over one cycle is the flop's capture window plus clock jitter, which is
small. So a margin of one tick either way is unsound in principle, by a small amount, whenever a
sample can resolve either way; the point is soundness, not size. u = 2 is the smallest whole-cycle
uncertainty that is sound.

**How wide CAN'T TELL is.** For a minimum bound N (in cycles), the chip says VIOLATION if m <= N - 2,
PASS if m >= N + 2, and CAN'T TELL in between: in measured terms a band 4 cycles wide, centred on the
bound, about ±33 ns at 60 MHz. For every interval between two edges of one snapshot the measurement error is under 2 cycles
(at most 1 + 2/K, 1.5 at K = 4, in the proof's model), so a true interval at least 4 cycles (67 ns)
from the bound always gets PASS or VIOLATION, unless a flag is set; in true terms the band can
reach up to 4 cycles either side. The flags (a stale or missing reference edge, an edge missed by the
synchronizer, two edges too close to order, timestamps from two different snapshots) also give
CAN'T TELL, and they claim nothing. ISA v1 adds more reasons (a lost event, a short level, edges too
close at the pads) and a guard band that widens the band by exactly what a declared bus's edges can
hide (section 5).

**Assumed, and written down:** each level on a judged pin or a trigger pin lasts at least 4 cycles plus
the capture window (4K + 2 steps in the proof: 4.5 cycles at K = 4, 4.25 at K = 8); those pins
have no skew between them; the chip runs at the clock the program was assembled for; a metastable
sample settles within a cycle; and the **bus envelope**: the proof is about the interval between
the moments the pads switched, which is the specification's interval only if every edge completes,
monotonically, within the declared rise / fall time and every level reaches VIL / VIH. A runt that
never reaches VIH, or a bounce, is outside the envelope and can be misjudged with no flag (ledger
row 24); no digital pad can detect a level that stops at 60% of the supply. ISA v1 declares the
edge times in `.bus`, and the short-level flag's threshold is derived from them per channel, so
that runts and bounces up to that length are flagged (row 24; in the model, RTL slice 7).
**Not proved:** that a referee program picks the right edges for its protocol rule (tested against the
oracles), how often the chip answers CAN'T TELL, and the engine and the pads in one model (the proof's
steps are joined on paper, [`docs/verdict.md`](verdict.md#every-interval-kind-at-16-bits)).

**Slow edges and the pad threshold (ISA v1: in the model; in the RTL since slice 4).** A specification measures an
interval between fixed levels of an edge (I2C: 30% and 70% of the supply); the chip's pad switches
somewhere else, and on a slow edge that moves the pad's view of the interval. The v1 guard band
(section 5) widens each bound's CAN'T TELL band by exactly what a declared bus can hide. Its
formulas have a written soundness argument, a brute-force check against an independent waveform
model (section 4) and a reviewer's own check.

**Proved, in Lean 4.24.0** ([`formal/lean/`](../formal/lean/README.md)): if the measured interval is
strictly within 2 cycles of the pads' interval (with one common clock-rate error applied), each edge's
offset from its reference level lies in the range the bus declaration gives it, the skew is within its
declared bound and the clock error within its declared tolerance, then a PASS or VIOLATION from the
guarded, outward-rounded and packed bound is right about the interval at the specification's levels.
That covers the one-sided answers from an old edge too. For the 35 contracts in `contracts/`, for every
bound (285, 91 of them for conditions) an independent checker compares the image's packed words with
the bound it recomputes from the contract and the declared offset ranges, and the Lean kernel checks that the same low end and width are what the proved
function gives; each of 855 altered words (285 with the min/max bit flipped, 570 with one end moved
inward) is rejected (`bash formal/lean/check.sh`, run on our machine on 31 December;
the `lean` workflow has not run on GitHub yet). **Not proved there:** that the declared ranges hold a
real edge's offset (a lemma still open; for the 35 contracts it is checked with exact rational
arithmetic, and the brute force tests it on simulated waveforms); the bus envelope itself; the choice
of edges, stale-edge decisions, `tnow`, missed events and flags; cycle-to-cycle clock jitter. The
2-cycle premise is what the tick-level proof above establishes in its own model; the two proofs are
not joined in one machine-checked model.

## 4. How it is verified

| Layer | What | Why it is there |
| --- | --- | --- |
| Formal, tick level | verdict soundness through the snapshot; edge-timestamp latency; negative controls (u = 1, a glitch, one-sided rounding, a snapshot one cycle early) that must FAIL | the only layer that sees sub-cycle timing and metastability |
| Formal, cycle level | engine properties (one cycle per instruction, deadlines, pins change only one cycle after `set` and only if owned, no image write while running, the snapshot equals the timestamp state of the right cycle); for two engines also the Player's configuration and per-engine "ran" | the timing contract firmware relies on |
| Lockstep | the RTL against a cycle-accurate reference model on random programs, every cycle | two independent descriptions: the model is written from the spec, not the RTL |
| Generated ISA | one YAML file generates the RTL constants, the assembler tables, the model's tables and the instruction table in the docs | nothing can drift apart |
| Chip tests | cocotb tests through the pins: 60 on the frozen design, 60 of 60 in CI run 53120068189 (1 January 2027), plus a test of two pulses with identical samples at a 1 fs timebase (earlier: 14 on the one-engine chip, 17 on the two-engine chip, 19 with RTL v1 slice 3). Gate-level runs of the hardened netlist start from flip-flops at X, 0, 1 and random (README claim ledger). They include two tests with an independent oracle that checks every verdict against the interval the test generated, with late-resolving samples | end to end |
| Firmware on the model | every protocol program against a device model written from the protocol, with negative controls (a bit time 3% off, the wrong clock phase) | a program counts only if an independent device accepts it |
| Referee programs | random traffic with intervals drawn around every bound; an oracle that reads the waveform alone; fuzzing with glitchy waveforms; a slow-edge model in which the pads see each edge where their threshold is crossed. Since 10 December the I2C Fast-mode, SPI and UART referees also run on the chip's RTL in lockstep, and the same oracle checks every verdict the RTL gives; the I2C one also runs through the chip's pins | a verdict about the wrong pair of edges is the worst failure a referee can have |
| Guard band in Lean | the guard's arithmetic, outward rounding and the 20-bit / 10-bit fields, proved; for every bound of the 35 contracts the image's words are checked against an independent recomputation and the Lean kernel checks its fields against the proved function; altered words (min/max bit, either end moved inward) rejected (section 3) | the brute force samples; the proof covers every value within its premises |
| Guard-band brute force | see below | the guard formulas must not share their assumptions with their test |
| Netlist equivalence | the hardened netlist against `src/`: a Yosys miter, ABC's `scorr` from reset, a structural check of clocks and resets, seven controls that must fail ([`formal/netlist_eq/`](../formal/netlist_eq/README.md)); in CI on the submission build's own artifact (run 53119703855) | the chip is made from the netlist, not from the RTL that the layers above check |
| Independent reviews | adversarial reviews by a second AI that did not write the code, with their own fuzzers (section 9) | a test written with the code shares its blind spots |

A lockstep test cannot find a bug that the model shares with the RTL. That is why the referee
programs' lockstep tests also run the oracle on the RTL's verdicts: a UART or I2C program with its
order test removed makes the same mistakes in the model and the RTL, the lockstep stays equal, and
the oracle still catches it (10 December). Several of the bugs below
were found by the layers that do not share the model: the proofs, the independent oracles, the
waveform brute force and reviews against the specification text.

**The independent-waveform brute force** (`spike/tests/test_v1_core.py`, in the ISA v1.0 tag). It checks the guard band without using the assembler's formulas. For each trial it
draws a random bus (clock 40-60 MHz, clock error, skew, a pad threshold range, rise and fall times,
RC or linear edges), a random bound and its two ends, and a true interval near the bound. It then
builds each edge's voltage as a function of time (a linear ramp, or an RC exponential, with a true
transition time anywhere up to the declared one) and finds, **by bisection on that waveform**, when
it crosses the specification's level and when it crosses the pad's threshold (anywhere in the
declared range, plus a delay up to the skew). That gives the interval the pads see; the chip's
count is taken at the extremes the 2-cycle bound allows, and the verdict the assembler's bound
gives is compared with the true specification interval. 12,000 trials: no wrong PASS or VIOLATION.
Negative controls on the same trials must fail: the guard set to zero (over 100 wrong), the skew
term dropped, the clock-error terms dropped, and the old "threshold between 30% and 70%" assumption
on pads that really switch at 24-61% (10 wrong in 12,000). It caught two of the AI's own bugs
(ledger rows 22 and 23): it found the first, that the threshold range must include zero, by
itself, and it now reproduces the second, the false 30-70% assumption that a reviewer found, as a
standing negative control.

## 5. ISA v1: sized by firmware first

Before changing the hardware, every candidate addition went into a copy of the reference model,
and the programs were written against it. **An addition used by fewer than two real programs is
dropped**, where a real program passes a bus-level test against an independent device model.
Soundness mechanisms are not instructions and are decided by the owner, not by the count. The diff,
with the evidence for each item, is `spike/ISA-V1-DIFF.md`, tagged `isa-v1.0` on 1 December after
the tenth independent review (the planned 21 November date was missed). **Everything in this section
is specified and checked on the reference model.** In the RTL (slices 1-10 on 9 December, slice 11
on 15 December): everything in this section except what was dropped (bit stuffing, CAN); section 14 has the remaining work.

- **Separate input and output shift registers** (an SPI controller for all four modes drops from
  29 + 28 words in two files to 26 in one; an SPI target becomes possible), a source flag `o` on
  `cmp` / `push` (a UART receiver with parity drops from 42 to 33 words), a **CRC / parity
  register** and **bit stuffing** (UART 8E1; CAN 2.0A TX in 65 words and RX in 120, 125 once B was
  dropped, which is more than either engine). Bit stuffing and CAN were dropped on 2 December (below).
- **Triggers and snapshot tests:** a trigger on a set of edges (`trig <mask>, rise|fall|any`), a
  level-qualified second trigger term (`trigq`: for I2C, SDA edges only while SCL is high, so data
  edges never crowd out the SCL rise that ends tSU;DAT), and `tsts` (which edge triggered, a line's
  level, flag A when that is ambiguous).
- **J, a verdict as a branch condition** (`judge b, flag`): with a bound of "min 0 ns" it asks
  "did this edge certainly come after that one", which lets a program classify an event from the
  snapshot instead of remembering state.
- **A referee must never judge from a stale state.** If the chip loses an event, the referee is
  *poisoned*: every verdict is CAN'T TELL until the firmware states, with `resync`, that its
  verdicts depend only on the snapshot it holds; `resync` counts only for the snapshot the program
  last read, and `rel` clears that mark.
- **Event loss: a snapshot queue of depth 2, chosen by measurement.** One snapshot left 43.5% of
  violating intervals unjudged on the test mixes (the 17 November program). Measured per rule on 18 November (section 6),
  depth 2 and depth 4 gave identical results on both declared buses, so the queue went from the
  depth 4 chosen on 17 November to depth 2: about 14,000 um2 instead of 42,000. Checking every rule
  in dedicated hardware also left nothing unjudged, at 6 to 16 times the area of the depth-2 queue.
- **A guard band, declared per bus.** The user declares the bus once: clock tolerance, skew, the
  **pad's threshold range** (`vil`, `vih` as fractions of the supply: required, since the pad's
  real range, for example JEDEC LVCMOS33's 0.8 V / 2.0 V on 3.3 V, is 24-61%, not 30-70%), and each
  line's rise and fall time (from the pull-up and capacitance, or a scope). The assembler derives
  every bound's two-sided guard from that and from the specification level at each end of the
  interval. The bound word gets a signed lower end, because a "min 0 ns" bound with a guard needs a
  negative one.
- **Flag W, for slow edges.** An SDA and an SCL edge that reach the pads close together may truly
  have come in the other order at the levels the specification counts, so a data change can look
  like a START or STOP, or the reverse. `twin ch, n, rise|fall|any` sets per channel and direction
  how late an edge can arrive (the assembler computes it from the declaration), and the hardware
  marks W on a snapshot whose trigger has an edge of another channel within that window, before or
  after it. The program then loses track (poison) instead of misreading.
- **The receiver rule, as our definition (option A, owner, 18 November), motivated by UM10204.**
  UM10204 Rev. 6 (4 April 2014), Table 10, note [3]: "A device must internally provide a hold time
  of at least 300 ns for the SDA signal (with respect to the VIH(min) of the SCL signal) to bridge
  the undefined region of the falling edge of SCL." The current Rev. 7.0 (1 October 2021) replaces
  that note with a transmitter-side rule (Table 11, note [2]): "Ensure SCL drops below 0.3VDD on
  falling edge before SDA crosses into the indeterminate range of 0.3 VDD to 0.7 VDD." So the 300 ns
  classification is the project's definition, motivated by the Rev. 6 note and by what receivers
  implement, not a rule of the current specification. The referee classifies an SDA change that
  SCL's fall follows within 300 ns as a possible data change with a negative hold time. As first
  built it called every such change data; for an SDA **rise** that is wrong, because the rise may be
  a STOP and UM10204 sets no minimum time from a STOP to the next SCL fall (ledger row 25: the fifth
  review found a STOP followed 200-250 ns later by an SCL fall reported as a VIOLATION). Since then
  (18 November, evening): an SDA **fall** in the window is a VIOLATION naming both rules (tHD;STA if
  a START, tHD;DAT if data; both are broken); an SDA **rise** is CAN'T TELL. The tHD;DAT verdict uses the
  guard band, so a truly
  negative hold that looks positive at the pads is CAN'T TELL, never PASS, and the assembler
  refuses a bus whose SDA windows reach 300 ns. Why: the alternative, poisoning on every such case,
  also poisoned legal traffic (with data holds of 0-33 ns, 51.6% of it went unjudged).
- **The short-level taint.** A timestamp next to a level that, as sampled, lasted 5 cycles or less
  is flagged, so its verdict is CAN'T TELL. The proofs assume levels of at least 4 cycles; this
  puts a hardware flag on that assumption instead of trusting it.
- **The Referee gets 112 words** (owner, 18 November: 112 or 128; first set at 96, but the
  stateless I2C referee then used 96 of 96, leaving no room for a firmware fix after the freeze).
  Decided on 2 December from a synthesis estimate of the full v1: about 67-71% of the core at
  112 words, 69-74% at 128 (per-module synthesis with the IHP cell library, calibrated to the
  two-engine chip's hardened area; the v1 additions are counted from flip-flop numbers, so they
  are uncertain by about 40%). Memory sizes and the min / max statistics are RTL parameters. The
  plan has three variants: A, Referee 112 / Player 96 (the plan); B, 128 / 96 (taken only if it
  meets the same rule: at least +1 ns, under about 4 hours); C, 112 / 80 without min / max
  statistics (the safety valve). Variant A with slices 1-2 hardened on 3-4 December (section 12); B
  and C have not been built yet. The estimate also settled queue depth 2 (depth 4 adds 3-4%) and
  dropped the symmetric option (both engines with CRC and bit stuffing, +5.5-6.5%). Bit stuffing
  (C3) and the CAN programs went with it: CAN receive (125 words) fits neither engine, which left
  C3 a single user, CAN transmit, against the two-program rule. The CRC unit stays on the Player
  for UART parity. Slice 1 then measured the memory: about 1,520 µm² per word before place and
  route (Referee 304,569 / 327,139 / 353,308 µm² at 96 / 112 / 128 words).
- **The stateless I2C referee (in the model, in the ISA v1.0 tag).** The earlier referee (82
  words) kept one bit of protocol state; the stateless one reads it from the snapshot with J, so an
  ambiguous event skips its own verdict instead of poisoning those after it. With the STOP fix,
  candidate M and the per-channel short-level threshold it was 102 words; 96 since the ninth review
  made the close-edge windows and short-level thresholds image configuration words.
- **A stated limit:** a firmware referee needs about 14 cycles between events, so it follows SPI
  only up to about 2.1 MHz SCK, the same at queue depths 1 and 2. Fast SPI judging is out of scope.

**What goes into the RTL first** (the owner's cut line, 18 November): must have = the soundness set
(queue depth 2, poison / resync / desync, trigger mask + `trigq` + `tsts`, the signed guard band, J,
the short-level taint, made programmable per channel, and candidate M, the stale-edge tag) + 7-bit
addresses + image format 5 with 8-bit addressing + a 112- or 128-word Referee; should have = the
separate shift registers and the CRC unit; cut first = count-only stats for all 16 bounds and the
violation pulse pin. On 5 December the owner moved those two (RTL slice 10) to must-have, so the
should-haves (slice 11) are now the first to cut.

## 6. Measurement definitions, and every change to them, with the reason

Coverage numbers are only meaningful if their definitions are fixed and public. These are every
change made this week, in order, with the reason, and with the old number still reported, so that
no reader has to take a new definition on trust.

**1. The single 5% gate became three measurements (owner, 18 November).** The original gate (14
November) was: under 5% of the violating intervals of at least 5 cycles get no verdict, over all
the traffic mixes. After the slow-edge and receiver-rule fixes the I2C referee scored 31.5% on the
fast declared bus and 52.6% on the slow one, against 3.4% before the redesign. That one number
mixed three different things, so it was replaced by three, and the old number is still computed
and split by cause (`spike/tests/test_ref_i2c_gate.py`, in the ISA v1.0 tag):

| Measurement | Definition | Why |
| --- | --- | --- |
| 1. Per rule | violate one rule at a time; under 5% of its violating intervals of at least 5 cycles unjudged | an all-mix number lets one rule's loss hide behind another's coverage |
| 2. First violation reported | in each transfer with a gross START / STOP violation, is that first violation reported as VIOLATION? Only cases inside the truly ambiguous band around 300 ns may be CAN'T TELL. Target: at least 95% | what a user needs is that the violation that matters is reported, not that every later interval of a broken transfer is |
| 3. Lost after an ambiguity | the JUDGEs poisoned after a poisoning START / STOP event | a stated cost of soundness, reported, not gated |

The old gate's unjudged intervals on the fast bus, split by cause (first measurement, 18 November):
27.8% inside the 300 ns band, 47.9% certainly data but poisoned anyway, 24.3% other. The middle
group is what the firmware change below and the stateless referee are meant to recover.

**2. tHIGH and tLOW are counted from 6 cycles, not 5.** The first per-rule run showed about 6% of
violating tHIGH intervals unjudged. The cause was found before anything was committed: it is
entirely the short-level taint, which flags every level of 5 cycles or less **by design**, and a
tHIGH or tLOW interval *is* one level of one line. With the taint switched off, 0 of 948 were
unjudged on the fast bus (2 of 948 on the slow one). So for these two rules measurement 1 counts
from 6 cycles; the 5-cycle ones are CAN'T TELL by the definition of the taint.

**3. The 300 ns band.** Under the receiver rule, an SDA change while SCL is high is a START / STOP
if SCL's fall comes 300 ns or more later, and data if it comes sooner. Near 300 ns the chip cannot
tell which, within a band of 18 cycles (300 ns) plus or minus a margin: the 2-cycle measurement
uncertainty plus how far the declared bus lets an SCL fall and an SDA edge move at the pads. Inside
the band, CAN'T TELL is the correct answer, so measurement 2 counts it as allowed. That includes a
START or STOP whose **own** SCL fall lies in the band: whether it was a START / STOP at all cannot
be decided, so neither can its rule.

**4. Two declared buses, fast and slow.** Every measurement runs on both: a "fast" declaration
(10 ns edges, 2 ns skew), which is what the whole-cycle test traffic really is, and the "slow"
example bus of the I2C referee (2.2 kohm x 100 pF, so 186 ns rises, 20 ns falls, 5 ns skew). Both
use the LVCMOS33 threshold range (24-61%). The slow bus shows what slow edges cost; it is not a
second chance at a target.

**Results so far** (queue depth 4, which per rule gives the same numbers as depth 2; model only):

- Measurement 1, fast bus: every rule 0% unjudged except tHD;STA, 5 of 43 (11.6%), all in the
  300 ns band: **tHD;STA misses the per-rule 5% target.** Slow bus (first measurement, before the
  firmware change below): tSU;DAT 100%, tLOW 53.1%, tHD;STA 23.3%, tSU;STO 19.2%, tSU;STA and tBUF
  0% (section 11 says why).
- Measurement 2: first 38.9% (fast) and 23.1% (slow). The program then got the words it needed
  (96-word Referee): at an SDA event that SCL's fall follows closely, it waits for that fall and asks
  J whether the two are certainly less than 300 ns apart; if so it reports the negative hold as a
  VIOLATION instead of poisoning. Now **91.3% on the fast bus (84 of 92) and 43.6% on the slow bus
  (34 of 78): below the 95% target.** The remaining fast misses are cascades (poison from another
  ambiguity swallowing a later report), and 3 are holds of -2 or -3 cycles, within u of the 0 ns
  bound and so CAN'T TELL by the verdict rule. The stateless referee is meant to remove the
  cascades; that is expected, not measured.
- Measurement 3 (first measurement): 5,050 poisoned JUDGEs on the fast bus, 7,974 on the slow bus,
  over all mixes.
- Legal traffic: 0% unjudged on both buses, for every data hold tested from 0 ns (measured after
  option A), on the dense test mixes. After more than 273 µs of idle bus, or of constant SDA, it was
  not 0% (ledger row 26); candidate M fixed that in the model, and sparse traffic is now in every
  referee test.

**The numbers at the tag** (ISA v1.0, queue depth 2, the stateless referee, 108 transfers per bus;
`spike/ISA-V1-DIFF.md` section 3). Measurement 2, the first gross violation reported, counted four
ways:

| Counted as reported or allowed | Fast bus | Slow bus |
| --- | --- | --- |
| VIOLATION, or inside the strict 300 ns band | 89.8% (97 of 108) | 43.5% |
| + the band extension of 18 November | 94.4% (102) | 51.9% |
| + edges within the proof's ordering window (the definition at the tag) | 94.4% (102): no gross violation falls there | 51.9% |
| + CAN'T TELL by the verdict rule's own margin (the 18 November definition, superseded) | 96.3% (104) | 56.5% |

So **the fast bus misses the 95% target by one transfer at depth 2**, and meets it at depth 4
(97.2%). Measurement 1: tHD;STA misses the per-rule target on both buses
(11.6% fast, all inside the 300 ns band; 23.3% slow), and on the slow bus so do tSU;STO (19.2%) and
tBUF (25.0%); tSU;DAT cannot be judged at all on the slow bus (section 11).

## 7. Generality

The thesis is that a new timing rule, on a protocol nobody planned for, is a program. What makes
that possible is a small set of primitives, none of them specific to one protocol:

| Primitive | What it gives a referee program |
| --- | --- |
| edge timestamps | every edge of four channels, timed in hardware, whatever the program is doing |
| snapshot + queue | all timestamps frozen at one instant per event; events wait instead of being lost |
| trigger mask, level-qualified trigger | the events are the protocol's own (an SCL edge; SDA while SCL is high) |
| `tsts` | which edge triggered, a line's level, and whether that answer is ambiguous |
| J | "did this edge certainly come after that one", as a branch, from the snapshot alone |
| the guarded verdict | three values, sound within the declared bus envelope (section 3), with the guard derived by the assembler |
| poison / resync | a program that keeps state cannot give a confident verdict from a stale state |
| flag W | two edges close enough at the pads that their true order is unknown are never misread |

The **two-program rule** keeps the primitives general: an instruction that fewer than two real
programs use is dropped. In the model today the I2C, SPI and UART timing referees share them (the
UART referee was 23 words on 17 November; the SPI referee is 50).

**A rule-table front end: the contract compiler** (built 16 December; [`contracts.md`](contracts.md)).
Each rule is one row of a table: the edge an interval starts at, the edge that ends it, a minimum or a
maximum, levels that must hold, and conditions on the order of edges. `tools/contract.py` generates the
stateless referee and its guard bands, and a certificate: which true intervals are sure to be answered
on the declared bus, and which rules cannot be judged, with the reason. The SPI and UART tables pass the
hand-written referees' own tests: on UART with the same counts of PASS and VIOLATION, on SPI with fewer violations found
(1,554 against 2,164 of 9,288 events), because the generated program has guard bands and the hand-written
one assumes perfect edges, and because it is slower (about 1.5 MHz of SCK against 2.1). What it cannot
express: a clock period (the chip keeps one timestamp per line and direction) and rules that need state.
That the generated program picks the right edges is tested, not proved; a proof for the generated
template is not done. The arithmetic of the bounds it packs is proved in Lean for the 35 contracts
(section 3).

**Referees written from datasheets as tables: what exists.** The plan was 4-5 of them after the RTL
freeze: UART bit timing, 1-Wire, SMBus, WS2812 and CAN bit timing. All five exist, written before the
freeze, as contracts in `contracts/`: `uart.yaml` (17 December), `can_500k.yaml` (17 December),
`ws2812.yaml`, `onewire.yaml` and `onewire_presence.yaml` (19 December), `smbus.yaml` (20 December).
CAN, WS2812, 1-Wire and SMBus are each paired with a Player program ([`protocols.md`](protocols.md)). In all
there are 35 contracts for 27 protocols. Because these were written before the hardware was fixed, they
are not the test of the thesis; the held-out round is (section 14): rules written for protocols drawn
after the freeze.

## 8. Bug ledger

Every real bug found so far, how it was found, and what now stops it from coming back. Rows 15-32
were found in the week of 17 November; the ISA v1 ones (17-29) are fixed in the model and in the
ISA v1.0 tag, and reach the RTL with their slices. Rows 33-35 are from the first RTL v1 hardening
runs (2-4 December). Mistakes in our own claims and plans are listed too (rows 24, 29, 32): showing what was
corrected, and how, is part of the method.

| # | Bug | Found by | Consequence if shipped | Fix and regression |
| --- | --- | --- | --- | --- |
| 1 | An uncertainty of u = 1 cycle is unsound (an interval can be misread by more than a cycle when a sample resolves late) | the tick-level proof; zero-delay simulation had hidden it | false PASS / VIOLATION | u = 2; proof task `u1` must fail (counterexample kept); the chip-test oracle now models late-resolving samples |
| 2 | Ordering gap: a snapshot taken in the trigger's own report cycle could miss an edge that truly came before the trigger. The first proof hid it behind a harness condition ("the earlier edge has been reported") | re-reading the proof's assumptions while revising the ISA | a false PASS | snapshot one cycle later, edges in the uncertain window flagged ORD; the proof now goes through the real snapshot with no harness condition; task `snap_early` must fail |
| 3 | The trigger edge itself was flagged ORD, so the referee could never say PASS | the snapshot lemma (formal); the lockstep was blind because the model shared the rule | a referee that only says CAN'T TELL | trigger edge exempt from ORD; a lockstep test runs the I2C referee and needs all three verdicts |
| 4 | The proof harness overflowed: a difference wrapped at 25 bits, so an interval about 230,000 cycles off satisfied "within 2 cycles" | a spurious failure of the first combinational proof | a proof that fails for the wrong reason: the wrapped assumption admitted impossible cases | differences one bit wider; negative controls that must fail around every theorem |
| 5 | The expected-CRC registers could be written during the RUN check, so the image checked might not be the image run | a review of the RUN check before a checkpoint | an unchecked program running | writes gated in hardware; formal (constant while not halted); a lockstep mutant hammers the write strobes in every check cycle |
| 6 | A chip test hung, instead of failing, when the power-up baud divisor did not match the clock | a test run that never finished | a hang instead of a clear failure | the test fails in 2 ms; the clock is named in one place and a test checks the divisor, the testbench clock and the hardening clock agree |
| 7 | Synthesis merged the four "kept" copies of the program counter that split the fetch fan-out | reading the netlist | the timing fix silently undone | one keep process per copy, checked in the netlist; formal asserts the copies equal pc |
| 8 | The first 8x4 hardening missed 60 MHz by 0.41 ns: fetch and readback shared one program read port | the hardening run (the flow fails the job on any setup violation) | no chip at 60 MHz | fetch got its own read path: +2.74 ns |
| 9 | The SPI controller's SCK was one cycle asymmetric (8 high, 6 low) in modes 1 and 3 | writing the ISA v1 SPI controller | out-of-spec clock on fast SPI | fixed in firmware; model and chip tests check every SCK phase |
| 10 | A lost event left an I2C referee's state out of step, and it judged a START's hold time against an SDA edge that was not a START | the referee test's independent oracle | a confident verdict about the wrong pair of edges | the poison rule; that test must now pass on every traffic mix |
| 11 | The first `resync` forgave an event lost while the current one was being handled; the wrong-pair verdict came back | the same test | as 10 | `resync` vouches only for the snapshot the program last read; a lost event poisons when the first snapshot after it is reached |
| 12 | The receiver rule was also applied when the event was an SDA edge seen with SCL still high and SCL fell one cycle later: a START or STOP dropped out of the referee's state | the fourth independent review's fuzz with glitchy waveforms (19 failures in about 3,500 runs) | a later START judged against the wrong rule, unpoisoned | the rule now applies only when SCL's fall is itself the event; 12 regression cases (6 failed before the fix) |
| 13 | A data-valid-time rule was applied where the I2C specification does not apply it, by the program and its oracle alike | a review against the specification text | VIOLATIONs where the specification sets no bound | the rule is not judged until it can be judged correctly; lesson: an oracle that shares the program's reading proves the mechanism, not the rule |
| 14 | Smaller model and assembler bugs (a counter named like a method shadowed it; YAML read `off` as false; CRC preset wrong for narrow CRCs; an ambiguity flag missing for two triggers a cycle apart; `trig 1` silently changing meaning) | reviews of the model | wrong firmware sizing | each fixed with a test |
| 15 | Two engines, first hardening: 60 MHz missed by 1.77 ns on 493 endpoints. The host port's command decode (which engine, is it halted, is its FIFO full) and the fan-out of every strobe to about 500 flip-flops happened in one cycle | the hardening run | no two-engine chip at 60 MHz | the host port's actions take effect one cycle after the packet (a pipeline register, about 37 flip-flops; spec diff 21); chip, lockstep and formal pass; the rerun moved the miss to row 16 |
| 16 | Two engines, second hardening: 0.19 ns missed on one endpoint: the host read address, through about 4.5 ns of fan-out buffers, into the readback / RUN-check mux of the Player's 96 words and the CRC update. Functionally a false path (the host reads only when no check runs), structurally real | the hardening rerun | no two-engine chip at 60 MHz | a registered readback address, one kept copy per 16-word bank (like the pc copies), the RUN check's schedule unchanged (spec diff 22); chip, lockstep and formal pass, with a new formal property that during the check the register is exactly the word read; the rerun met 60 MHz and then showed rows 30-31 |
| 17 | H1 (slow edges): a slow SCL rise let a repeated START be read as data | the independent soundness review's strict fuzz on the slow-edge model (21 failures in 1,200 runs, with 0 on whole-cycle edges) | wrong-pair verdicts on a slow bus | flag W made symmetric: an edge of another channel close **before** the trigger counts too, with the trigger's own channel and direction window; core test `test_flag_w_before_side_with_the_triggers_own_window` |
| 18 | H2: W was marked only on the newest snapshot in the queue | the same review | a queued snapshot missing its W, misread | W marked on every open snapshot; `test_flag_w_marks_every_open_snapshot_not_only_the_newest` |
| 19 | H3: a flag JUDGE that was CAN'T TELL because of the taint fell through to the "certainly fine" branch | the same review | an unchecked SDA event treated as START / STOP | that check removed (the symmetric W makes it redundant) |
| 20 | H4: a slow SDA rise just before SCL's fall read as a STOP: so the docs' claim "lost coverage, never a wrong verdict" was false | the same review | a STOP that was not one; a false claim in the docs | resolved by option A (section 5): such an edge is defined as data with a negative hold; tHD;DAT judged with its guard band; the assembler refuses buses where the definition cannot hold. The reviewer's directed cases are still to be added to the slow-edge test file |
| 21 | H5: W counted only edges that were themselves trigger edges | the same review | close edges missed | W counts any edge of another channel; `test_flag_w_after_side_any_edge_of_another_channel`. Fixing H5 alone raised the old gate to 7.5% (443 of 5909), one reason for section 6 |
| 22 | The guard band assumed the pad's threshold lies between 30% and 70% of the supply; false for JEDEC LVCMOS33 (24-61%). The reviewer's counterexample: a legal tSU;DAT of 100 ns with SCL rising in 186 ns and a 24% threshold reads 4.95 cycles at the pads and could be judged VIOLATION | the independent guard-band review (3,729 wrong in 100,000 trials) | a false VIOLATION on a legal bus | the threshold range is declared in `.bus` (required) and the edge offsets are computed for it, linear or RC; `test_reviewer_counterexample_slow_scl_rise_low_threshold`; the waveform brute force keeps the old assumption as a negative control |
| 23 | With a declared threshold range strictly inside 30-70%, the computed pad offset range excluded zero; but a real edge may be faster than declared, and then its pad crossing comes as close to the specification crossing as you like | the independent-waveform brute force (section 4) | a guard too narrow: a possible false PASS or VIOLATION | the offset range always includes zero; the brute force (with thresholds of 45-55% among its cases) is the regression |
| 24 | An overclaim: the ISA v1 draft said the referee is sound "on any traffic". An interrupted or non-monotonic edge breaks that: an SCL runt that peaks at 60% of the supply (the pads see a high level of more than 5 cycles, the specification sees no edge), or a 27 ns bounce on a slow SDA fall, gives a PASS or VIOLATION about the wrong interval with no flag | the independent review of the stateless referee (review 5), with directed waveforms; its strict fuzz found nothing else in 4,200 waveforms | wrong verdicts on a ringing bus, and a false claim in the docs | the claim narrowed in the README, the datasheet, `docs/verdict.md` and this write-up to "within the declared bus envelope" (edges complete within the declared rise / fall time, levels reach VIL / VIH), section 3 (the ISA v1 spec draft and tables still to change); the short-level flag's threshold is programmable per channel, derived from the declared edge time (in the ISA v1.0 tag; RTL slice 7) |
| 25 | A false VIOLATION on legal traffic: option A (row 20) also classified an SDA **rise** up to 300 ns before SCL's fall as data, so a STOP followed 200-250 ns later by an SCL fall was reported as a tHD;DAT VIOLATION. UM10204 sets no minimum time from a STOP to the next SCL fall | review 5 (`stopfall.py`) | a VIOLATION on legal traffic, against the first principle | an SDA **fall** in the window is a VIOLATION naming both rules (tHD;STA if a START, tHD;DAT if data: both are broken); an SDA **rise** is CAN'T TELL; option A is stated as the project's definition, motivated by the UM10204 note, not as the specification's own rule (in the ISA v1.0 tag) |
| 26 | Blind after idle: the first START after RUN or after about 273 µs of idle bus, and tHIGH / tSU;DAT after SDA has been constant that long, were never judged (the reference edge is stale). Dense test traffic hid it; real buses are idle for milliseconds between transactions | the referee agent's own report, then review 5 (a legal 60-byte read of 0x00: 412 of 550 tSU;DAT unanswered) | the first START of almost every real transaction unjudged: exactly the bit-banged-driver bug the demo is about | candidate M: a tag bit per timestamp, "seen since RUN" or not; a seen but stale edge is certainly earlier than any fresh one, and its interval is at least about 273 µs minus u; sparse traffic (transactions 1-10 ms apart) in every referee test (in the ISA v1.0 tag; RTL slice 6) |
| 27 | The SDA event's early release relied on two one-cycle relations no spec text stated (`waitp` sees an edge in the cycle the timestamp unit reports it; an edge reported in cycle k sets W before a branch in cycle k + 1) | review 5 (shifting either by one cycle gives 16-20 wrong-pair PASS verdicts) | an RTL faithful to the written spec could be unsound | both relations written into the spec and the ISA tables; a lockstep / formal property (P-W1, P-W2) in RTL slice 8 |
| 28 | Stale spec text that the RTL would be written from: the branch-on-W definition, the trigger text from v0.3, "W is final after BUS_W cycles" (false when the receiver window is longer), two different flop counts for W | review 5 | RTL built from an old definition | corrected before the v1.0 tag |
| 29 | Measurement 2's headline (96.3%, target 95%) combined two widened definitions: a band extension (a START / STOP whose own SCL fall is in the 300 ns band) and a new "u" category (gross violations within the verdict rule's own uncertainty); with the strict 300 ns band alone it is 89.8%. The slow bus's misses were wrongly explained by edge spacing; most sit inside bound 12's own guard band | review 5's recomputation | a target met by redefining the measurement | all three numbers reported with their definitions: 89.8% (strict band), 94.4% (with the band extension), 96.3% (also excluding "u"); "u" kept only if it is exactly the edges within the proved ordering window, to be confirmed by measurement; the slow-bus cause corrected. At the tag "u" is defined by the proof's ordering window, and the fast bus is at 94.4%, one transfer of 108 short of the target (section 6) |
| 30 | A NAKed host command still returned a data byte read from image memory; a test passed only because earlier tests had written that memory | the first two-engine gate-level run (12 of 17 tests failed), then running each test alone | stale memory in host replies; a test suite that depended on its order | every NAK's data byte is the command byte (spec diff 23; a refused RUN replies 15 52); every NAK in every chip test is checked; every chip test also runs on its own (17 single runs pass); the new checks fail on the old RTL and on the old netlist; hardening run 44425384876 green |
| 31 | Gate-level X pessimism: one bit of the Referee's CRC register stayed X through reset (the synthesized reset path computes NOT(q AND NOT q): 1 in silicon, X in simulation), so the RUN check could not be shown at gate level | the same gate-level run, diagnosed in a local gate-level simulation (the first failing test, `no_pin_driven_before_first_run`, passes with flip-flops powering up 0 and with 1) | none in silicon, but a gate that could not show the RUN check | the CRC registers rewritten as one next-state expression each, the seed forced through its own term with the update nets kept as a synthesis cut point (cycle-identical: formal property 14, a mutant fails it); gate-level tests also run with flip-flops powering up at 0, at 1 and at random (two fixed seeds); the X-start run stays required; any future case needs an explicit, reviewed per-flop waiver, never a relaxed gate. Hardening run 44425384876: the X-start run and all four power-up runs pass |
| 32 | Planning mistakes in our own plan, caught by checking it against the code: the cost of a 128-word Referee was estimated at +25k µm² from 96 words; the RTL Referee has 64. Claude's first correction (about +50k) was also too low: a local synthesis (64 vs 80 words, every address still in range) gives about 1,290 µm² per word before hardening, about 1,580 after (each word has a write enable and two read ports), so +64 words is about +100k µm², 54.5% to about 63% of the core before the other v1 additions. That too was low: on 2 December, a synthesis with the IHP cell library, calibrated against the whole two-engine chip (474,931 µm² synthesized, 658,377 µm² hardened: a factor of 1.39), gives 1,460-1,590 µm² per word before hardening and about 1,800-2,200 after, so +64 words is +9.4% to +11.7% of the core. Also, the rule-table front end was scheduled before RTL v1 | Claude's check of the plan against the code, then a synthesis measurement | an area overrun; hardware work squeezed against the then-planned 7 December freeze (now 24 December) | the full-v1 estimate (2 December) decided 112 words, with 128 built in parallel and taken only if it meets the same rule; RTL v1 before the front end (software keeps improving after the freeze) |
| 33 | Row 7 was not really fixed: the per-bank copies of the fetch address (and, since row 16, of the readback address) were all in the netlist, but only one of them drove anything. Yosys's memory pass treats "a register, then a memory read" as one synchronous read port, absorbs the address register and rebuilds it once for all banks; the kept copies stayed behind as dead flip-flops. In the hardened netlist of run 46853949136 one copy drove about 400 loads and the other six drove none, in both engines | the first 112-word hardening (slice 1 of RTL v1) missed 60 MHz by 0.14 ns; a small timing script on our own synthesis showed one address flip-flop with 947 loads, and the hardened netlist confirmed it. Our first reading of the same report ("each copy drives a whole bank") was wrong | no functional effect; about 4 ns of buffers at the start of every slow path, in every chip hardened so far. The earlier check counted the copies, not what they drive | the read ports select from the words with explicit muxes instead of indexing the memory with a register; `test/tools/test_fanout.py` synthesizes both engines and fails if a copy drives nothing or more than its bank (it fails on the old form). The next complete hardening (run 47125009922) reached +2.92 ns at the slow corner, from -0.14, but that is this fix, new timing-repair settings and newer tools together; they were not measured apart |
| 34 | Gate-level X pessimism again, now in the Player's program counter: after the row 33 fix, synthesis folded the reset of `pc[6:5]` and `pc_sel[2:1]` into next-pc logic that reads the pc itself, so the four bits stayed X through reset | the gate-level test of hardening run 47125009922 (flip-flops start at X): the three chip tests that run the Player failed; the waveform showed these four bits as the only undefined control registers before the Player started | none in silicon on the evidence: a SAT proof on the hardened netlist shows all four at 0 after 6 cycles of reset from any start state (the control, reset off, fails); but the required gate could not show the Player running | the next pc is computed on a kept net, then reset / start, hold and issue are applied as one last step (the method of row 31); `test/tools/test_pc_reset.py` checks on synthesized gates that nothing else reaches a pc flip-flop, and fails on the old code; hardening run 47214949132 passes the gate-level tests from all five starts (X, 0, 1, two random seeds) |
| 35 | A flow problem, not ours to cause but ours to fix: on 3 December Tiny Tapeout moved the hardening action to LibreLane 3.1.0.dev8 and a newer IHP PDK, and in the next run synthesis used an output pad cell (`sg13cmos5l_IOPadOut4mA`) as a buffer inside the core | hardening run 47121094212 stopped after 7 minutes, in global placement, on that cell | no chip from that flow version | `src/config.json` excludes the output pad cells from synthesis (commit d583d19); the rerun (47125009922) placed and routed. Which part of the tool change triggered it is not known |
| 36 | A new instruction inherited an exception meant for another: making `tsts` count as a read of the snapshot head (for the RESYNC read mark) also put it into the exception for a `tsget` in the capture cycle, so a `tsts` in that one cycle would have left a stale X / Y tag usable | the unbounded engine proof (`formal/engine.sby` prove) while slice 5 was being built; random lockstep had never hit that cycle | none: found before commit | the exception now covers `tsget` only; a directed lockstep test (`lockstep_tsts_and_trigq_directed`) catches the old form as a mutant |

## 9. Independent review

Every important piece of work gets an adversarial review by a second AI agent (a Claude Opus agent,
or OpenAI Codex; section 10) that did not write it, reads it from the files, and is told to break the claim: to find a concrete input
for which a PASS or VIOLATION is wrong. The reviewers write their own fuzzers and checkers, and the
strictest of them maps every verdict's two timestamps back to the two waveform edges they came
from, so a verdict about the wrong pair of edges is caught even when its value looks right. Their
findings go into the ledger with a regression test.

| Review | Asked to break | Method | Found |
| --- | --- | --- | --- |
| Model review (spike, mid-November) | the first ISA v1 model and assembler | reading against the spec; directed tests | the smaller bugs of ledger row 14, each fixed with a test |
| Second review of the poison rule and the level-qualified trigger | "no wrong pair once poisoned" | 300 random and glitchy waveforms per program | no unpoisoned PASS or VIOLATION contradicting the oracle |
| Fourth review (17 November), receiver rule and snapshot queue | the gap rule at every queue depth, edges folded into a snapshot, the receiver rule, the test's own checker | fuzz at depths 1, 2 and 4: 3,600 random and about 3,500 glitchy waveforms | one hole (ledger row 12): 19 failures in about 3,500 runs; 0 after the fix |
| SPI timing referee (17 November) | the new referee and its oracle | 3,000 + 450 fuzz runs | sound; a tCSS point and comment fixes applied |
| Soundness review (18 November) | J ignoring the poison, the slow-edge windows (W), `rel` clearing the read mark, the short-level taint, the I2C referee read against UM10204 | its own strict fuzz, 1,200 runs at depths 1, 2 and 4, edges mapped back to the waveform, with a slow-edge skew model | **must fix**: 0 failures with whole-cycle edges but 21 on the slow-edge model; five holes H1-H5 (rows 17-21). J ignoring the poison, the `rel` clear and the taint: sound |
| Guard-band review (18 November) | the guard formulas from first principles (signs, clock-error term, rounding, the 30-70% assumption), the slow-edge test's fairness, the UART and CAN claims | its own 200,000-trial brute force; JEDEC thresholds | the maths sound (0 wrong), but **must fix**: the threshold assumption is false for LVCMOS33 (3,729 wrong in 100,000; row 22). Also: negative controls for the skew and clock-error terms were missing (added); the slow-edge test cannot catch guard errors under about a cycle (the unit brute force covers them); the CAN claims overreached on bit-timing tolerance and were to be reworded; several overclaims in the spec-diff draft |
| Fact checks (smaller model) | numbers and claims in documents, this write-up included | each number traced to its source | the first draft of this write-up: 12 findings, fixed |
| Fifth review (18 November), the stateless I2C referee | soundness inside and outside the bus envelope, the 300 ns rule, the measurement numbers | its own analog checker (continuous time, RC edges, Schmitt pads), directed waveforms, a strict fuzz of 4,200 waveforms | rows 24-29: an overclaim ("any traffic"), a false VIOLATION after a STOP, blind after idle, two unwritten one-cycle relations, stale spec text, a headline built on widened definitions. All fixed before the tag |
| Seventh review (27 November) | the ISA v1 text and model | reading against the spec; directed cases | the envelope's runt clause, a judge-channel mux change between RUNs, and smaller items; fixed (`spike/README.md`, finding 18) |
| Ninth review (27 November) | the ISA v1 text and model, `tnow` | two fuzz harnesses of its own (kept as regressions) | `tnow` after a long wait, registers never loaded, the close-edge and short-level settings moved to image words, a 2-bit epoch reused; fixed (finding 19) |
| Tenth review (1 December), the last before the tag | the whole ISA v1 text and model | the same, with the earlier regressions | one wrong-verdict path (a `tnow` kept across four captures); fixed, then ISA v1.0 was tagged (finding 20) |

On the RTL v1 branch each slice is committed after its own gates (section 14); the adversarial
break-the-claim reviews of this section are per milestone, before the branch is merged.

## 10. How AI was used

The competition asks entrants to say how they used AI. This section is the record. Every commit after
the Tiny Tapeout template is authored under the owner's git identity, so git authorship does not say who
wrote a piece of code; the branch names and this section do. Shipped means merged into `integration` or
`main`; work on unmerged branches is named as such.

**Who implemented what.**

| Who | Implemented (shipped) | Reviewed |
| --- | --- | --- |
| Claude (Anthropic), main session in Claude Code, with agent sessions for bounded tasks | the RTL (`src/`), the ISA and the reference model, the assembler and host tools, the verdict, engine, timestamp and UART proofs, the Hardcaml twin, the contract compiler, the netlist-equivalence check, the held-out kit, the FPGA build in `fpga/`, the UART, SPI, I2C and CAN transmit programs, the pairs on `claude/<id>` branches (DShot300, ARINC 429, J1850 VPW, IrDA SIR, quad SPI, HDLC, DYNAMIXEL 2.0, FlexRay, VGA sync), the shared files (index, docs, chip tests, workflows), except those of the IO-Link, Commodore serial bus and IRIG-G pairs, and every merge into `integration` | every other agent's work at acceptance; its own agent sessions run the adversarial reviews of section 9 |
| Claude Opus, a second, separately run session | the software work merged on 22 December (units required in contracts, contradictions named, `load2` start order with the `health` and `recover` commands, the stop-bit demonstration, RTL runs that hold every answer a certificate calls certain); the IO-Link, Commodore serial bus and IRIG-G pairs (written 31 December, merged 1 January 2027), with their shared files and chip tests | the `claude/<id>` pairs (it completed Codex's review of the first batch and confirmed the J1850 VPW finding, then reviewed the second and third), the freeze-preparation documents of 24 December, and the Lean proof of the guard band |
| OpenAI Codex | the WS2812, 1-Wire, USB low-speed, PS/2, DHT22, SENT and SMBus pairs, the MIDI, DMX512, LIN and Modbus RTU pairs, and the CAN receiver (branches `codex/<id>`, 20-22 December); the model part of the three-outcome experiment (`tools/experiment_b.py`); the compiler's operating envelope (`tools/envelope.py`); the two-copy passive-monitor isolation proof (`formal/isolation*`); identical observations, opposite truths (`tools/identical_observations.py` and its model and RTL tests); five fixes to the second session's software work, each with a regression test; the Lean proof of the guard band (`formal/lean/`, branch `codex/lean-guard`) | an independent review of the whole project on 19 December, whose findings led to the fixes of 19-20 December (PR #35, hardened in run 50501460804); the second session's software work (the findings those five fixes answer); the first batch of `claude/<id>` pairs, DShot300, ARINC 429 and J1850 VPW (it found that the J1850 VPW program sent the complement of every bit, fixed in commit `c16b622` before the merge); the IO-Link, Commodore serial bus and IRIG-G pairs (its findings are credited in their tests); the freeze record and its artifacts; the held-out kit's selection, on a dummy pool; and it is reviewing the board harness, which is in preparation and not merged |
| Other AI assistants, one of them Gemini | nothing in the repository | the October plan (four plan reviews, 11-15 October); much of the first review was adopted, three-valued verdicts among it |

For the pairs that Codex wrote, the main session added the shared files and the chip-level test, reran
the required tests and one check of its own, and recorded the result before merging. For the IO-Link,
Commodore serial bus and IRIG-G pairs, the second session also wrote the shared files and the three chip
tests, as one patch that Codex reviewed; the main session applied it unchanged, reran the required tests
and merged. Not merged, and not described here beyond their status: the board harness (in preparation) and
trials of overlapping contract rules (under review).

**How the owner decided.** The owner set the goals and made every decision recorded in the plan (each
dated decision above, such as option A, queue depth 2 and the three measurements, is the owner's).
Only the owner merges into `main`, publishes, and approves the held-out draw; a change the owner did not
approve was not merged into `main`. Merges into `integration` follow the owner's rules: the checks pass
and a reviewer that did not write the change has said GO. A hardening run that fails is shown to the
owner, with the cause, before it is fixed.

**One reviewer-found counterexample that changed shipped work.** The held-out kit verifies the drand
round's BLS signature before it draws. Before the kit was merged, an independent review (a Claude Opus
agent) showed that the check could be fooled: `py_ecc`'s point decompression only checks that a point
is on the curve, so a point of small order added to the genuine signature still satisfies the pairing
equation, but changes the signature's bytes and therefore the randomness and the draw. The kit now
refuses any signature or key outside the prime-order subgroup (`tools/heldout_kit.py`), and
`test_a_signature_outside_the_prime_order_subgroup_is_refused` in `test/tools/test_heldout_kit.py`
builds exactly that forgery and requires it to be refused.

What kept it honest:
- **Nothing is merged into `integration` or `main` without a second reviewer** that did not write it, and the reviews are told
  to try to break the claim, with a concrete failing input for every hole (section 9). Codex and the
  two Claude sessions review each other's work.
- **Independent oracles and models**: the reference model is written from the spec, not from the
  RTL; device models are written from the protocol, not from the firmware; the referee oracle reads
  only the waveform; the guard brute force simulates the edges instead of reusing the formulas.
- **Negative controls everywhere**: every proof and every important test has a deliberately broken
  variant that must fail.

What the AI got wrong, and was caught: the code is AI-written, so every bug in the ledger is an AI
bug. Most were caught by the proofs and the independent oracles; rows 12, 13 and 17-22 were caught
by a second AI reviewer, row 23 by a brute force the AI wrote to check its own formulas. Later
examples, caught before merge: the J1850 VPW symbol table and the BLS subgroup check above. The AI
also overclaimed in prose: a first README said "any protocol" and implied proofs that did not
exist, and was toned down twice by review before publication; the ISA v1 notes said slow edges
cost "coverage, never a wrong verdict" until the soundness review showed H4; estimated numbers
were twice written down before they were measured, and replaced; the first description of the Lean
catalog check said the Lean kernel checks every packed bound word, where Lean checks the bound's two
fields and a separate checker compares the words (corrected in review before it was merged, 1 January 2027).

**Commit trailers.** 42 commits across the repository's branches end with a "Co-Authored-By:
Claude ..." trailer (33 Claude Opus, 9 Claude Fable; 39 of them on the main line of history, 3 on
the October timing-probe branches), and they stay there as a record of how the work was
produced. From 18 November, by the owner's choice, new commits carry no such trailer; this section
is where the AI's part is stated.

## 11. Limits (plainly)

- No silicon. One FPGA run so far (19 December, a PolarFire board): the Player drove I2C with no device on
  the bus, and the Referee gave 10 PASS. No real device and no independent capture yet. That bitstream was
  built from the RTL of commit 7cabaec (the RTL on `main`), not from the freeze design (609cd9f, which adds the
  read-only `missed` register). Board experiments with an independent capture are in preparation. The held-out
  round has not run yet (the draw is on 5 January).
- The submitted chip is RTL v1 with all 11 slices and the read-only `missed` register, frozen at `609cd9f`,
  with its programs in two SRAM macros (512 words per engine). It is submission build B (run 51928981314,
  LibreLane 3.1.0: +2.0987 ns at the slow corner, hold +0.13452 ns, 57.0% of the core; [`freeze.md`](freeze.md)).
  How it was built, slice by slice, is in section 12 and [`rtl-v1-plan.md`](rtl-v1-plan.md).
  Of the three planned variants (section 14), only A was built; "build A" and "build B" in the freeze record are two
  hardening runs of the same frozen RTL, not variants. The fallback, ISA v0.3 (tag `v0.3-chip`: +1.34 ns at 60 MHz, 54.4%,
  run 44425384876), is not submitted.
  On the RTL, `tnow`'s verdicts are proved sound at 16 bits for any wait (since 15 December: `interval.sby`
  layer 8 and `path`, with `verdict.sby` `comb`; the three steps are joined on paper, as for every interval kind).
  The reference model's statement of it (T3) is tested on the model (directed tests, and review 11's ground-truth
  fuzz: no wrong verdict in 16 million cycles) and in the RTL lockstep.
- **The netlist proof is about logic, from reset.** The submitted netlist equals the RTL on every output and SRAM
  pin in every cycle after reset, with the storage that has no reset starting at 0 (proved; in CI on the build's
  own artifact, run 53119703855). It does not cover timing (static timing analysis, in the hardening run), the
  cells' transistors or the layout (LVS, in the hardening run), the cycles before reset, the SRAM macros'
  contents, or a host read of bounds or claims before they are written when that storage powers up with other
  values ([`formal/netlist_eq/`](../formal/netlist_eq/README.md#what-it-does-not-cover)).
- **Power to the SRAM macros: one metric in the reports looks bad, and is not the final state.** Both SRAM
  builds report `design__power_grid_violation__count` = 12,346 (0 without SRAM). LibreLane counts it when
  it generates the power grid, before our own step (`librelane_plugin_sram_pdn.py`) extends the power
  stripes over the macros' supply pins. The later checks on the finished layout are clean: the IR-drop
  report of run 48974092481 says all shapes on VPWR and VGND are connected (worst drop 0.42 mV), and LVS
  finds no difference. Those are tool checks; no silicon has confirmed them.
- **Soundness holds within the declared bus envelope only**: every edge completes, monotonically,
  within the declared rise / fall time, and every level reaches VIL / VIH. A runt or a bounce outside
  it can be misjudged with no flag (row 24); no digital pad can see a level stopping at 60% of the
  supply.
- On the fallback chip (ISA v0.3), the first START after RUN or after about 273 µs of idle bus is not
  judged, nor tHIGH / tSU;DAT after SDA has been constant that long (row 26). Idle-safe judging (M, RTL
  slice 6, on `main`) fixes it.
- The proofs cover every interval between two snapshot edges at sub-cycle resolution, but in three
  steps joined on paper, and not the choice of edges a referee program makes: that rests on
  simulation and fuzzing (section 3). The guard band's arithmetic is proved in Lean for the 35 contracts' bounds
  (on our machine; not yet in CI), under premises: the 2-cycle measurement bound, and each edge's offset inside
  its declared range, which is checked for those contracts and brute-forced on simulated waveforms but not
  proved in general. The Lean model has one common clock-rate error; cycle-to-cycle jitter is outside it
  (section 3).
- **One short pulse can blind a judge channel until the Referee runs again.** A pulse that a single clock
  sample sees (up to 33 ns; I2C Fast-mode allows spikes up to 50 ns) sets a sticky flag, and from then on
  nothing that needs that channel is judged. No verdict is wrong, but some rules answer CAN'T TELL and others
  nothing, while rules on other lines still PASS. The host tool's `health` command names the line on a chip that can report
  the flag, and says UNKNOWN on one that cannot. Until 21 December `load2` could cause it by itself, by
  starting the Referee before a push-pull Player.
- The proofs assume every level on a judged pin lasts at least 4 clock cycles plus the capture
  window. In v1 the short-level taint flags levels of 5 cycles or less, so those give CAN'T TELL.
- **On a slow bus some rules cannot be judged, and that is physics, not a defect.** On the example
  bus (186 ns rises), the guard for tSU;DAT is larger than the bound itself: the assembler's
  CAN'T TELL band runs from about 4.3 to 26.1 cycles (about 72 to 435 ns) around a 100 ns bound, so
  every short setup is CAN'T TELL (436 of 436 violating intervals unjudged). On the same bus, 53.1%
  of violating tLOW and 23.3% of tHD;STA intervals went unjudged (first measurement); at the tag:
  tLOW 0%, tHD;STA 23.3%, tSU;STO 19.2%, tBUF 25.0%. A future
  version of the assembler is to list such rules at the top of its report.
- The first gross START / STOP violation per transfer is reported below the 95% target. Before the
  stateless referee: 91.3% on the fast bus, 43.6% on the slow bus. At the tag (section 6): 89.8%
  with the strict 300 ns band, 94.4% with the band extension and 94.4% with "u" as finally defined,
  so one transfer of 108 short on the fast bus; 96.3% only under the earlier "u" definition, which
  differs by two transfers; 51.9% on the slow bus. tHD;STA misses the per-rule target on the fast
  bus (11.6%, all inside the 300 ns band).
- Intervals longer than 273 microseconds are flagged and answered CAN'T TELL.
- A firmware referee follows SPI only up to about 2.1 MHz SCK.
- tVD;DAT (I2C data valid time) is not judged: at the SDA edge the program cannot know whether a
  STOP or repeated START follows.
- The level each I2C interval is measured between (our reading of UM10204's timing figure) is an
  input to the guard band, still to be confirmed rule by rule against the specification.

## 12. History

### The designs before the frozen chip

**The one-engine chip** (ISA v0.3; hardened green on 13 November at 8x4 tiles, 60 MHz, +2.7 ns of
slack at the slow corner, 34.5% of the core; simulation only at the time, no silicon or FPGA run; on `main`
until 26 November, then the Referee half of the two-engine chip below):

```
 host PC / demo board ── UART ──> host port ──> engine ──> pins (uio, uo_out)
                                     │            ▲
 4 judge channels (ui_in[4..7]) ──> edge timestamps ──> snapshot ──> verdict block ──> FIFO + stats
```

- **A timing engine.** 24 instructions; every one takes exactly one clock cycle except the three
  waits, and a `set` changes its pin exactly one cycle later. Two deadline registers keep schedules
  free of drift: one for the schedule, one for timeouts. UART, SPI and I2C controllers are 16 to 63
  words of firmware in a 64-word memory.
- **An edge-timestamp unit** on four judge channels: every rising and falling edge gets a 16-bit
  timestamp in hardware.
- **A snapshot.** A trigger edge freezes all timestamps at one instant, one cycle after the
  trigger is reported. Edges too close to the trigger to put in order are flagged (ORD).
- **A three-valued verdict block.** `judge` compares the interval between two snapshot timestamps
  with a bound written in nanoseconds. The uncertainty is u = 2 cycles (33 ns at 60 MHz).
- **Stats and a verdict FIFO**, so the host can read counts, extremes and every non-PASS verdict
  without streaming each one.
- **Pin ownership and checked images.** Each image carries a CRC, and RUN refuses an image that
  fails it or claims a pin it does not own. No pin is driven before the first successful RUN.

**Two engines (17-19 November; merged into `integration` and `main` on 26 November).** One parameterized
engine module, built twice: the **Referee** (the engine above, 64 words, all judging hardware) and
a lean **Player** (96 words, no snapshot, verdict block, bounds or stats), so the chip can speak a
protocol and judge a bus at once. Locally, at the time: 17 of 17 chip tests, 39 unit and lockstep
tests and the formal tasks pass. Hardening (the dated log below): the first run missed 60 MHz by 1.77 ns, the fix moved
that to 0.19 ns on one endpoint, and the second fix (a registered readback address) met 60 MHz
(+1.80 ns) but its gate-level test failed, 12 of 17 (ledger rows 30 and 31). With both fixed, run
44425384876 (19 November) is green throughout: +1.34 ns at the slow corner at 60 MHz, 54.4% of the
core, a 1 h 43 min build, precheck, and the gate-level tests with every flip-flop starting at X and
with them starting at 0, at 1 and at random. It was the chip on `main` until 10 December (tag `v0.3-chip`) and is the fallback
([`docs/fallback.md`](fallback.md)).

**RTL v1, variant A (2-5 December, branch `rtl-v1`).** The same chip, with ISA v1 built in eleven
slices ([`docs/rtl-v1-plan.md`](rtl-v1-plan.md)). Slice 1 made the engine sizes parameters (Referee
112 words, Player 96) and moved to image format 5. Slice 2 switched the decoder to the v1
encodings; the RTL now runs in lockstep against a two-engine wrapper of the tagged model. The first
hardening of slice 1 missed 60 MHz by 0.14 ns (ledger row 33). After a fix to the fetch path, one
run that stopped in placement (row 35) and one gate-level failure from X (row 34), run 47214949132
(4 December) is green throughout: +2.50 ns at the slow corner, 64.4% of the core, a 1 h 51 min
build, precheck, and the gate-level tests from all five starts. Slice 3 (5 December) added the
snapshot queue of depth 2, poison / `resync` / `desync`, the tag reset and epoch-reuse rules, and
PC_FAULT: an out-of-range jump halts the engine and sets a sticky fault bit the host can read.
With it: 19 of 19 chip tests, lockstep at three engine sizes, the formal jobs pass. Its hardening
run 47568288745 has +2.42 ns at the slow corner and 65.8% of the core, and precheck passes; two of its
five gate-level starts were cut by GitHub's 6-hour job limit (no result), so each start now runs in two halves. Slices 4-5 (6 December): the guard band in the verdict (a signed lower offset and a 10-bit width) and the flag JUDGE; snapshot tests (`tsts`, flag A) and the qualified trigger term (`trigq`). Lockstep at three sizes, 19 of 19 chip tests, the formal jobs pass; during slice 5 a formal proof found a real bug before it was committed (bug ledger row 36). Slice 6 (6 December): idle-safe judging (ISA v1 M). Slices 1-6 hardened green: +1.59 ns,
67.5%, precheck, gate-level tests from all five starts (run 47642668828). In that build the slowest path ran from the program counter through fetch and decode into slice 6's 16-bit age subtract; that subtract now runs for all eight timestamps in parallel before the instruction picks one (same result, same cycle), which raised the slack to +2.61 ns (run 47694769350). Slices 7-11, the move of the programs into SRAM (512 words per
engine) and the freeze follow in the dated log below.

**An FPGA build** (merged into `integration` on 17 November, `fpga/`): the one-engine chip of the time,
unchanged, at 60 MHz in a Zynq-7020 (ZedBoard first, PYNQ-Z2 from the same script), judging a real
I2C bus that the Zynq's own I2C controllers (third-party IP) drive on Pmod pins. Lint and an
end-to-end Icarus simulation pass, and Yosys estimates about 2,300 LUTs. **It has not been through
Vivado or run on a board yet**; timing at 60 MHz on the board is unverified.

### Dated log

| Date | Done |
| --- | --- |
| 13 November | one engine hardened green at 8x4 and 60 MHz (+2.7 ns), with precheck and gate-level tests |
| 17 November | FPGA build for ZedBoard / PYNQ-Z2 merged (not yet run on a board); two engines in RTL (pull request open); ISA v1 spec closure in the model |
| 18 November | two-engine hardening: -1.77 ns, fixed to -0.19 ns (build 1 h 54 min, 55.2% of the core), then +1.80 ns (1 h 44 min, 54.5%) with the gate-level test red (rows 30, 31); the two reviews' holes fixed in the model; option A; queue depth 2; three measurements; the stateless I2C referee and its review (the fifth); soundness claims narrowed to the declared bus envelope |
| 19 November | gate-level fixes; two-engine hardening green throughout (+1.34 ns, 54.4%, 1 h 43 min; gate level with X / 0 / 1 / random start); in the model: the STOP fix, candidate M (idle-safe judging), the per-channel short-level threshold, B dropped, 112- / 128-word Referee |
| 26 November | two engines merged into `integration` and `main`; RTL freeze moved once, to 14 December, with the scope frozen |
| 27 November | the seventh and ninth independent reviews' findings fixed in the model; `tnow` added; an ILA (on-chip logic analyser) and a verdict checker added to the FPGA build |
| 1 December | the tenth independent review of the ISA v1 model: one wrong-verdict path found (a `tnow` kept across four captures) and fixed; ISA v1.0 tagged (`isa-v1.0`) |
| 2 December | full-v1 area estimate: a 112-word Referee, queue depth 2, no symmetric option, no C3 or CAN; the fallback written down in advance ([`docs/fallback.md`](fallback.md)); RTL freeze moved to 21 December, the extra week for RTL v1 and its verification only. RTL v1 slices 1 and 2 built; the first v1 hardening (run 46853949136, slice 1) missed 60 MHz by 0.14 ns, 63.2% of the core (row 33) |
| 3 December | timing fix: the fetch-address copies made real, a shorter pc loop, new timing-repair settings. Tiny Tapeout moved the hardening action to LibreLane 3.1.0.dev8 and a newer IHP PDK the same day. Run 47121094212 stopped in placement after 7 minutes (a pad cell in the core, row 35; fixed). Run 47125009922: +2.92 ns, 64.2%, precheck passes, but the gate-level test from X fails in the three tests that run the Player (row 34); the X-pessimism proved on the netlist and fixed in the RTL (commit 1600240) |
| 4 December | run 47214949132 green throughout: +2.50 ns at the slow corner, 64.4%, 1 h 51 min, DRC / LVS / antenna clean, precheck, gate-level tests from all five starts (16 passed, 2 skipped each). The first green hardening of v1 RTL |
| 5 December | slice 3 built: the snapshot queue of depth 2, poison / `resync` / `desync`, the tag reset and epoch-reuse rules, PC_FAULT (an out-of-range jump halts the engine with a sticky fault bit); 19 of 19 chip tests, lockstep at three sizes, formal passes. Hardening run 47568288745 (slices 1-3): +2.42 ns at the slow corner, 65.8% of the core, precheck passes, gate-level tests pending. The owner moved the RTL freeze to 24 December and made slice 10 (statistics for every bound, the scope-trigger pin) a must-have. A survey of other entries (section 13) |
| 6 December | slices 4-5 built: the guard band and flag JUDGE, `tsts` and flag A, the `trigq` trigger term; lockstep at three sizes, 19 of 19 chip tests, formal passes; a formal proof caught a bug in slice 5 before commit (row 36). Slice 6 built: idle-safe judging (ISA v1 M: SEEN since RUN, the one-sided answer from an old edge, the pre-RUN order test), with a new formal harness in which the judge-channel mux may change between runs |
| 6-7 December | slices 1-6 hardened green (+1.59 ns, 67.5%, gate-level tests from all five starts, run 47642668828); the slowest path ended in slice 6's age subtract after fetch and decode, so that subtract now runs for all eight timestamps in parallel: +2.61 ns, 68.0% (run 47694769350) |
| 8 December | slice 7 built: the short-level taint (F) in its hardware form (AGE, short bits, OPEN per snapshot and tag), CAN'T TELL next to a level of SHORT cycles or less; lockstep at three sizes with the taint state compared every cycle, a new directed test, formal (taint record, flagging, AGE), 11 mutants caught |
| 8 December | slice 8 built: close-edge windows (W): flag W from the image's windows, before and after the trigger, every open snapshot marked, a register the branch reads; the expected W computed from the spec's rule in the lockstep test, P-W1 / P-W2 proved |
| 8 December | slice 9 built: `tnow` (T): a max bound on a level still going on, the long side only, the live stale bit, the NOW tag's validity (N1); the configuration words now reset (found by the slice's test) |
| 9 December | slice 10 built (the last MUST): counters for all 16 bounds with a separate poisoned counter, the host reads any bound; the G pin pulses on every non-PASS verdict, on a pin no engine can own; lockstep with G in random configurations, formal for the stats and the pulse |
| 9-10 December | independent review 11 (no wrong verdict found; the host port's limit on bounds 4-15 fixed, two converse engine properties added); the REL path into the snapshot queue restructured (equivalence-checked); run 48285742617 green: +2.03 ns at the slow corner, 80.2% of the core, precheck, gate level from all five starts; RTL v1 merged into `integration` and `main` (the v0.3 chip kept under the tag `v0.3-chip`) |
| 10 December | the ISA v1 referees on the chip's RTL: the I2C Fast-mode, SPI and UART programs run in the engine lockstep on the spike's traffic, and its independent oracle checks every verdict the RTL gives (2,372 verdicts: the 1,662 that claim something each match the true interval, the other 710 are flagged or poisoned CAN'T TELLs); the I2C Fast-mode referee also through the chip's pins (its counters equal 810 oracle-checked verdicts of the model on the same waveform); four mutants caught. Gate-level power-up starts split into four parts of about 110 minutes |
| 11 December | program memory moved into an IHP 512 x 16 SRAM per engine (step 1, same programs and timing): 60 MHz with +2.09 ns, the core from 80.2% to 54.0%, gate level from all five starts (runs 48787363558, 48803073709); a Hardcaml twin of the verdict block and the timestamp unit, proved equivalent; the held-out round sealed (drand round 35434612 draws 8 of 24 protocols on 5 January); the RTL freeze moved from 24 to 30 December, for the SRAM program memory and its verification |
| 12 December | 512-word programs in 128-word pages (SRAM step 2; image format 6, host bank command `H`): the assembler inserts a jump for a branch to another page, lists its cycle cost and refuses it inside `.exact`; 60 MHz with +2.25 ns, 53.8% of the core, gate level from all five starts, each now in six parts (run 48974092481) |
| 16-17 December | slice 11: separate output and input shift registers, the Player's CRC / parity unit; hold margins raised. An independent review found no RTL bug. Run 49918900436: +2.34 ns, 56.8% of the core, hold +0.099 ns, gate level from all five starts. Slice 11 cost 3.0 points of the core (53.8% before), twice what the synthesis estimate said (0.8-1.5): most of it timing-repair buffers (10,281, were 8,673), the rest logic and 68 flip-flops |
| 19 December | the first board run: the chip's RTL on a PolarFire SoC Discovery Kit, 10 PASS from the Referee on I2C the Player drove, no device on the bus (section 11) |
| 19-20 December | fixes from an outside review; run 50501460804: +1.99 ns, 57.0%, hold +0.11 ns, gate level from all five starts. Passive-Referee isolation proved (20 December) |
| 21-22 December | the freeze design: the host can read the judge channels' sticky `missed` flags (status selector 3, a pure read), and selector 1 is matched exactly, so that read leaves the host port's overrun flag alone; no instruction, verdict or flag changes. Run 50905303570: +2.098 ns, 57.0%, hold +0.1345 ns, DRC / LVS / antenna / max-slew clean, precheck, gate level from all five starts. This is the frozen RTL (`609cd9f`) |
| 26-27 December | submission build B of the same RTL with LibreLane 3.1.0, run 51928981314: +2.0987 ns, 57.0%, hold +0.13452 ns, gate level from all five starts ([`freeze.md`](freeze.md)). The netlist proved equal to the RTL on our machine (27 December) |
| 31 December | the freeze record written, a day after the planned date, with the evidence that the RTL did not change ([`freeze.md`](freeze.md)); the held-out kit and procedure ([`heldout-procedure.md`](heldout-procedure.md)); the Lean proof of the guard band's arithmetic, checked against all 35 contracts on our machine |
| 1 January 2027 | the netlist equivalence in CI, on build B's own artifact (run 53119703855: digest, all 15 input files; its 11 steps are one equivalence proof with its supporting checks and seven negative controls); 60 of 60 chip tests and the 1 fs test in CI (run 53120068189), with IO-Link, the Commodore serial bus and IRIG-G: 27 protocols, 35 contracts; the Lean proof of the guard band's arithmetic, run against those 35 contracts on 31 December, merged into `integration` with the four new contracts |

A dated plan item that slipped: the first FPGA board run, planned for late November on a ZedBoard, happened
on 19 December on a PolarFire board instead, with no device on the bus (section 11); board experiments with an
independent capture are in preparation (section 14).

The gate-level jobs of run 47214949132 took 3.4 to 5.2 hours each, and GitHub stops a job at 6
hours; in run 47125009922 the power-up-0 job did not finish. Later slices may need these tests split
over more jobs.

## 13. Related work

Other entries in this competition work on nearby problems. This section says what each one claims
in its own public documents (read on 5 December 2026) and how Referee's claim differs. It is not a
ranking, and their documents may have changed since.

**Escapement** ([github.com/parthDOOM/escapement](https://github.com/parthDOOM/escapement)) has a
passive bus timing monitor
([docs/22-BUS-MONITOR.md](https://github.com/parthDOOM/escapement/blob/main/docs/22-BUS-MONITOR.md)).
It has four rules of one shape: the next edge of pin B comes at least MIN and at most MAX ticks
after an edge of pin A. It keeps per-rule violation counts and a record of the first violation, and
it can pulse a spare pin as a scope trigger. Its answer is two-valued: a violation, or silence. Its
documentation states the limit plainly: a measured interval "can differ from the true one by up to
one tick either way", and "a violation smaller than one tick ... can go unseen". It argues that the
common two-flop input delay cancels between pins. Our tick-level proof models the case where a
sample taken at an edge can resolve either way, and there one tick either way is not quite enough:
an interval can be off by one tick plus the flop's capture window (in silicon a small amount, but
not zero; on the proof's grid of 4 steps per cycle, a true 1.25 cycles measured as 0; section 3). That case is what Referee's third answer
is for. The two claims are different, and both are stated openly by their authors. Escapement has
evidence we do not have yet: its README reports all 91 of its programs matching its model on an
FPGA board, a held-out round of 8 protocols sealed by hash, 146 proof tasks and 169 planted bugs
that each make a proof fail.

**Plumb** ([github.com/unbalancedparentheses/plumb](https://github.com/unbalancedparentheses/plumb))
writes its RTL in Lean 4 and proves that the chip matches an executable model on every cycle. It
also has a verified timing checker, but the checker is about Plumb's own receivers: whether a
receiver program samples every bit correctly when the transmitter's bit period lies in a given
range. Its model places an edge at the first cycle at or after it (one-cycle quantization), and its
stated limits include synchronizer latency. It does not judge the timing of another device's bus.
Its README says that nothing has run on hardware yet.

**Wirelingo** ([github.com/josusanmartin/wirelingo](https://github.com/josusanmartin/wirelingo))
has an I2C sniffer program that decodes START, STOP, bytes and ACKs; the sniffer does not measure
intervals or give timing verdicts. Wirelingo's other timing checks (the acceptance windows of its
pulse-teach receiver, its Lean certificates, its `@budget` checker) are about its own firmware. Its README labels every result with its evidence level, a practice we follow with the
README's claim ledger.

**MarcosAsh/protocol-emulator**
([github.com/MarcosAsh/protocol-emulator](https://github.com/MarcosAsh/protocol-emulator)) is
written in Hardcaml: two cores and three IHP 512 x 16 SRAM macros, at 48 MHz with +2.232 ns of
setup slack at the slow corner (its README). A small kernel checks a certificate of each program's
timing and refuses anything it cannot check, and the kernel is proved against the RTL: a program it
accepts never misses a deadline, under the assumptions its verification page lists. It is about
the timing of its own outputs; refusing what it cannot check is the same instinct as CAN'T TELL,
applied to firmware instead of to a measured bus.

**mrnathanhumphrey-droid/protocol-emulator-asic**
([github.com/mrnathanhumphrey-droid/protocol-emulator-asic](https://github.com/mrnathanhumphrey-droid/protocol-emulator-asic))
has a second design (v2) with an IHP SRAM program store (256 x 32) and a per-lane `WIN` window: an
armed edge is judged against it and reported EARLY or LATE. Its README says each bound is rounded
outward by one tick, "so a reported violation is certain and an arrival in that one-tick band is
not flagged". That is the nearest idea to ours that we found; it is two-valued (a notice, or none),
and we have not checked how its window counts an edge that a sample can resolve either way. Its
README lists v2's 60 MHz timing as not yet closed.

**60 MHz is not a distinction.** At least one other entry reports meeting 60 MHz at the slow corner
([soundgod10-droid/protocol-emulator-asic](https://github.com/soundgod10-droid/protocol-emulator-asic),
+2.71 ns in its README). We say how fast Referee runs, not that it is the fastest.

**What we have not found elsewhere.** In the public READMEs we read on 5 December (seven GitHub
repository searches for the competition, 61 repositories pushed since 26 November, each README
searched for words such as verdict, indeterminate, uncertainty and guard band; plus Escapement's
monitor documentation), we found no timing verdict with a third value for measurement uncertainty,
and no soundness proof for one. The nearest are two-valued windows (Escapement's monitor, the
`WIN` window above). That is the result of a search,
not a proof; we may have missed something.

**Where we are behind.** Our one board run (19 December, PolarFire) had no device on the bus and no
independent capture. Escapement has FPGA-board runs and a
hash-sealed held-out round; Wirelingo has FPGA-board runs; MarcosAsh's entry runs its RTL on an FPGA
board; soundgod10-droid's entry has hold-out trials. Our held-out round has not run. We cover fewer protocols than
the broadest entries, and we have no project site or film.

## 14. What we are doing next

What is done says so; everything else in this section is planned, not a result.

**RTL v1, slice by slice** ([`docs/rtl-v1-plan.md`](rtl-v1-plan.md)). Done, every must-have
(9 December): 1-3 (sizes, image format 5, the v1 decode, the snapshot queue and poison, PC_FAULT),
4 (the guard band and the verdict as a branch condition), 5 (snapshot tests and the second trigger
term), 6 (idle-safe judging), 7 (the per-channel short-level flag), 8 (close-edge windows), 9
(`tnow`), 10 (count-only statistics for every bound and a pin that pulses on every non-PASS
verdict). Slices 1-10 hardened green together (run 48285742617: +2.03 ns, 80.2%). Slice 11 (15 December), separate
shift registers and the Player's CRC / parity unit, hardened green on 16-17 December (run 49918900436: +2.34 ns, 56.8%, hold +0.099 ns). A slice is merged only when it leaves a working chip: lint clean, chip tests, lockstep
against the tagged model and the formal jobs it touches all pass.

**Hardening (done).** Three variants that differ only in parameters were planned: A (Referee 112 / Player 96, the plan),
B (128 / 96, taken only if it is green too), C (112 / 80 without min / max statistics, the safety
valve). Only variant A was built (with 512-word engines since SRAM step 2), and it is the submitted chip
([`freeze.md`](freeze.md)). Green means at least +1 ns at the slow corner at 60 MHz, a build under about 4 hours,
precheck, gate-level tests from X / 0 / 1 / random starts, and lockstep with the v1 model
([`docs/fallback.md`](fallback.md)).

| Target date | Milestone |
| --- | --- |
| 21 December | feature complete; if no v1 build is green, the release candidate is the fallback chip |
| 23 December | release candidate |
| 30 December | RTL freeze, recorded on 31 December in [`freeze.md`](freeze.md) (moved four times: from 7 to 14, to 21, to 24, then on 11 December to 30 December; hardware changes until then only with measured evidence, full proofs, gate-level tests and a green hardening build) |
| 31 December - 1 January | done: the submitted netlist proved equal to the RTL, in CI on the build's own artifact (run 53119703855); the guard band's arithmetic proved in Lean (on our machine). What neither covers: section 11 and the [evidence chain](evidence-chain.md) |
| from 5 January 2027 | held-out round (drand quicknet round 35434612, at 00:00 UTC, draws 8 of the 24 protocols); board experiments with an independent capture (in preparation) |
| 6 - 15 January 2027 | write-up, video (no new hardening: the submission build is run 51928981314, named in the freeze record); submission on 15 January (deadline 18 January) |

**A sealed held-out round** (from 5 January). The pool of 24 protocols is public and was fixed on
11 December; a public randomness beacon draws 8 of them on 5 January
([`heldout/README.md`](../heldout/README.md)). Every drawn protocol gets a speaking program and a referee, written against the
frozen chip, and every miss is reported. The kit (`tools/heldout_kit.py`) archives the beacon's replies from
four relays, verifies the round's signature against the sealed chain, ranks the pool with two independent
implementations and writes one record per drawn protocol; the steps are in
[`heldout-procedure.md`](heldout-procedure.md). No results exist yet. The contract compiler (section 7) is
the tool for it. Also in that window: the time-boxed firmware proof.

**The accuracy sweep** (17 December; simulation of the reference model, `tools/sweep.py`). One interval,
a 1,300 ns minimum, is swept across its limit in steps of 0.1 clock cycle at random sampling phases, 200
trials a step. The same samples are judged by the Referee (a program from the contract compiler) and by
three two-valued baselines that we wrote for the comparison (not any other entry's design): a counter
that passes from the limit on, one that forgives a tick, and one that demands a tick more.

| Judge | 1 ns edges: wrong of 20,200 | I2C edges: wrong of 80,200 |
| --- | --- | --- |
| Referee | **0** (CAN'T TELL 10,026, all within 3.05 cycles of the limit) | **0** (CAN'T TELL 28,036, within 11.45 cycles) |
| counter | 1,061 | 4,269 |
| one tick lenient | 3,034 | 6,259 |
| one tick strict | 944 | 2,839 |

No choice of threshold removes the errors. On the same trials the best one of all is wrong 944 times on the
fast bus (limit + 1) and 2,674 times on the I2C bus (limit + 2). A yes / no judge can be made safe on one side
only: with a threshold of limit + 8 it never passes a violation on the I2C bus, and rejects 11,775 good
intervals. The I2C bus's slow edges add several cycles of doubt, which the Referee's guard band declares and a
plain counter ignores. The price of the third answer is the CAN'T TELL column. The counts depend on how wide a range is swept: they show where the errors are, not how often a real
bus would meet them. Chart: [`results/sweep.svg`](results/sweep.svg).

**The timing sweep** (17 December; `tools/shmoo.py`, chip test `timing_sweep_finds_a_devices_limit`, RTL
simulation). What a lab calls a shmoo, with both engines of one chip: the Player sends low pulses, one clock
cycle longer each step, eight of each, and samples whether the device under test accepted them; the Referee
measures the same pin; the host steps the sweep and draws the conclusion. A measurement is less than 2 cycles
from the time between the moments the pad switched (the proved part), so the device's limit lies between the
longest refused measurement minus 2 cycles and the shortest accepted one plus 2, if the device has one limit.
In the test a simulated device with a limit of 246.8 ns was found to lie between 200.0 and 283.3 ns. Three
faults of the first versions are worth keeping here, all of them a confident wrong answer: on a chip variant
without min / max counters it read zeros and said that the device's claim "holds"; a byte left by an
interrupted run shifted every answer by a step; and with nothing connected a stuck answer line gave a
verdict. The first we found, the other two an independent review. All three are errors or CAN'T TELL now.

**Recordings of real parts** (17 December; `tools/capture.py`, [`captures.md`](captures.md)). Seven public
sigrok recordings of I2C and UART buses, judged by the reference model with the recording's own sample period
in the guard band: 14,960 PASS, each borne out by the recording, no VIOLATION, 925 CAN'T TELL. In two of them
the host's clock sits at the limit, where a plain counter reports 153 violations. 13 of those are short by
less than a sample, if the analyser's clock is exact; the Referee does not see a violation that small.

**More real-device traces** (software, planned): SPI. The public SPI recordings that are fast enough are of
parts with limits far below one 60 MHz clock cycle, so a slower part is needed.

**Board experiments** with an independent capture are in preparation. The ZedBoard build (17 November) has not
run on a board.

**Also planned:** one command that reproduces every claim in the README and this write-up and ends
PASSED or FAILED, and a mutation campaign on the verdict, snapshot, timestamp and poison logic.
