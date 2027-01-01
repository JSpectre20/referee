# Referee

**Referee is built never to give a wrong timing verdict: when the measurement cannot settle it,
the chip answers CAN'T TELL.**
Proved for every interval between two snapshot edges on the chip's own RTL (unbounded, under written
assumptions). The ISA v1 referees (I2C Fast-mode, SPI, UART) run on the chip's RTL, and an independent
oracle checks every PASS and VIOLATION they give against the true interval.

- **Proved** (SymbiYosys, unbounded, `formal/interval.sby`, 15 December 2026): for any two edges a
  program reads from a snapshot (`tsget`: a rise, a fall or the last edge, on the same pin or on two,
  after any trigger), a PASS or a VIOLATION is never wrong about the time between the moments the
  chip's pads switched. A verdict against `tnow` is never wrong that the level has lasted at least that
  long. The proof runs on the chip's
  `edge_ts.v`, `snapshot.v`, `verdict.v` and `engine.v`. Outside edges sit on a grid of 4 and of 8 steps
  per clock cycle, and any sample taken next to an edge may resolve either way.
- **How the proof is set up:** the chip's sizes (16-bit timestamps, 4 channels, its RUN check and
  constants), in three steps: pins to snapshot entry; two entries to a verdict; and, in the engine,
  snapshot entry through `tsget` and `judge` to the verdict block (plus `engine.sby`: `snap` for the
  trigger bits and `prove` for the outputs). Each step's assumption is what
  another step proves; that they fit together is an argument on paper
  ([`docs/verdict.md`](docs/verdict.md#every-interval-kind-at-16-bits)), not one machine-checked model.
  A verdict is right for a true bound anywhere in the programmed band.
- **Also proved** (Lean 4.24.0, run on our machine, not yet in CI): for every bound of the 35
  contracts in [`contracts/`](contracts), the guard band the assembler puts around the limit keeps a
  PASS or a VIOLATION right about the interval at the specification's reference levels (I2C: 30% and
  70% of the supply), given that the measurement is strictly within 2 cycles, that each edge's offset lies in
  the range the bus declaration gives it, and that skew and clock error stay within their declared
  bounds ([`formal/lean/`](formal/lean/README.md)). That a real edge's offset lies in that range is
  checked for the 35 contracts and brute-forced on simulated waveforms, not proved in general.
- **Assumed:** each level on a judged pin or a trigger pin lasts at least 4 cycles plus the capture
  window (4K + 2 steps in the proof: 4.5 cycles at K = 4), also across a switch of a judge channel's
  mux; those pins have no skew between them; the
  chip runs at the clock the program was assembled for; a metastable sample settles within one
  cycle; no such pin changes, and no mux
  switches, in the first 6 cycles after reset. "The time between the moments
  the pads switched" is the specification's interval only within a declared bus envelope (see the
  error budget below).
- **Not proved:** that a referee *program* picks the right edges for its protocol rule. The I2C setup-time
  referee and the ISA v1 referees (I2C Fast-mode, SPI, UART) are tested for that on the chip's RTL
  against an independent oracle. The
  [claim ledger](#claim-ledger) says which evidence each claim has.

**CAN'T TELL is a number, not a shrug.** On the chip today, the answer is CAN'T TELL when the
measured interval is within u = 2 clock cycles (about 33 ns at 60 MHz) of the limit, or when the
timestamps cannot be trusted: a stale or missing reference edge, an edge the synchronizer missed,
two edges too close to put in order, or timestamps from two different snapshots. For the proved
interval kinds the measurement error is under 2 cycles (at most 1.5 in the proof's model), so a
true interval at least 4 cycles (67 ns) from the limit always gets a PASS or a VIOLATION unless a
flag is set. ISA v1 adds more reasons to say CAN'T TELL (a lost event, a short level, edges too
close at the pads) and a declared guard band, which widens that distance by what the declared
bus's edges can hide.

**Why a third answer at all.** A monitor that samples pins with its own clock cannot place an
edge better than about a cycle, and a sample taken right at an edge can go either way. So a margin
of exactly one cycle is not enough: with u = 1 our proof fails, and the counterexample is kept. On
the proof's grid of 4 steps per cycle, a true interval of 1.25 cycles is measured as 0, and a
one-cycle rule calls it PASS against a 1-cycle maximum
([`docs/results/verdict_u1_counterexample.md`](docs/results/verdict_u1_counterexample.md)). The
1.25 is the coarse grid's figure. In silicon the excess over one cycle is the flop's capture window
plus clock jitter, which is small. So a one-cycle margin is unsound in principle, by a small amount;
the point is soundness, not size. With u = 2 the proof goes through, and inside that band the
honest answer is CAN'T TELL.

The need for that third answer can be shown with two pulses. At 60 MHz, an SPI clock high of
241.667 ns and one of 258.333 ns give exactly the same 15 high samples, bit for bit. Only the
second meets a 250 ns minimum, so any checker that must answer PASS or VIOLATION from those samples
is wrong on one of them. Referee answers CAN'T TELL on both, and VIOLATION and PASS on 150 ns and
350 ns controls, in the model and in the chip RTL
([`docs/results/identical_observations.md`](docs/results/identical_observations.md)).

![Share of right, wrong and CAN'T TELL answers near a limit: the Referee is never wrong, three simple counters are](docs/results/sweep.svg)

*Simulated with the chip's reference model (`python3 tools/sweep.py`): 100,400 trials of one interval around
its limit. The Referee gives 0 wrong verdicts and says CAN'T TELL 38,062 times. A counter that compares
sampled ticks with the limit is wrong 5,330 times; with the best threshold there is for each bus, 3,618 times.*

Referee is an entry for the Jane Street protocol-emulator ASIC competition: a chip for
[Tiny Tapeout](https://tinytapeout.com) on IHP SG13CMOS5L, 8x4 tiles, with a 60 MHz clock and 24
digital pins. It also speaks 27 protocols written as firmware (UART, SPI, I2C, CAN, WS2812, 1-Wire, USB low-speed transmit, PS/2, DHT22, SENT, SMBus, MIDI, DMX512, LIN, Modbus RTU, DShot300, ARINC 429, J1850 VPW, IrDA SIR, quad SPI write, HDLC, DYNAMIXEL 2.0, FlexRay, VGA sync, IO-Link, the Commodore serial bus and IRIG-G; several in one role or direction only, and VGA sync and IRIG-G are not serial buses), each with a timing contract that judges it ([`docs/protocols.md`](docs/protocols.md)), so
one chip can drive a bus and judge it.

## Claim ledger

Each row is one claim, how it is checked, and the command that checks it again. The
[evidence chain](docs/evidence-chain.md) follows a timing rule from a datasheet's table to a verdict,
link by link, with the level of each link and its gaps. Tiers:
**proved** (formal, unbounded unless stated), **tested** (simulation, gate-level simulation or
sign-off of the hardened chip, checked end to end), **component evidence only** (each part
checked, the whole not tested against the truth), **modelled** (specified and checked on the
reference model, not in the RTL yet), **not done**.

| Claim | Checked by | Rerun | Result | Tier |
| --- | --- | --- | --- | --- |
| PASS / VIOLATION never wrong, for any two edges of a snapshot (rise, fall or last; the same pin or two; any trigger) and for a level judged against `tnow`, at the chip's 16 bits and 4 channels, u = 2 | three steps, k-induction at 4 and 8 edge positions per cycle plus a combinational theorem, joined on paper ([`docs/verdict.md`](docs/verdict.md#every-interval-kind-at-16-bits)); 144 covers; 12 controls | `cd formal && sby -f interval.sby` (about 50 minutes; the core is all eight of `e4_1` .. `e4_8`, with `pair4` and `path`: about 9 minutes) and `sby -f engine.sby snap prove` | 15 December: every proof passes, every control fails; in a smaller model (two pins, a 12-cycle RUN check) every kind pair reaches PASS, VIOLATION and CAN'T TELL from reset | proved, under the assumptions at the top |
| The same, first proof: rise-to-rise through the snapshot and a high pulse, 6-bit timestamps | k-induction, 4 and 8 steps per cycle, both verdict rules | `cd formal && sby -f verdict.sby prove4 prove8 sharp4 sharp8` | pass (all four on 5 December; `prove4` again with slice 3, on every queue entry) | proved |
| u = 1 is unsound | negative control `u1` | `cd formal && sby -f verdict.sby u1` | fails, as it must; counterexample kept | proved |
| Some minimum level length is needed | negative control `glitch` | `cd formal && sby -f verdict.sby glitch` | fails, as it must | proved |
| The verdict block alone, with rounded bounds, is sound for any interval measured within 2 cycles of the truth | combinational theorem `comb`; controls `comb_u1`, `comb_onesided` | `cd formal && sby -f verdict.sby comb comb_u1 comb_onesided` | pass; both controls fail | proved |
| Edge timestamps (rise and fall) have the stated latency | `formal/edge_ts.sby`; control `mutant` | `cd formal && sby -f edge_ts.sby` | pass; the control fails | proved |
| The verdict block and the timestamp unit, written a second time in Hardcaml ([`hardcaml/`](hardcaml/README.md)), are equivalent to `src/verdict.v` and `src/edge_ts.v` at the chip's sizes and at every size the proofs above use, so those proofs apply to the twin as far as they apply to the chip | Yosys: miter + SAT for the verdict block (every input); for the timestamp unit a miter from reset with `sat -tempinduct` (every cycle) and `equiv_induct`; a guard on the chip's instance sizes; three mutant twins as controls | `hardcaml/equiv/run.sh` | 11 December: all seven twins equivalent, all three mutants caught; Hardcaml simulation: 20,000 random verdicts agree with the rule in plain OCaml | proved (equivalence at RTL) |
| Engine timing contract: one cycle per instruction, a pin changes one cycle after `set` and only if owned, the snapshot is the right cycle's state | `formal/engine.sby`, whole-cycle resolution; controls `snap_early`, `tie_timeout` | `cd formal && sby -f engine.sby` | pass; both controls fail | proved |
| The RTL matches the reference model cycle for cycle, on random programs | lockstep at three engine sizes (four for slice 11); unit tests of the tools | `cd test && pytest tools engine seq uart edge_ts -q` | 9 December (slices 1-10): tools 75 passed, 1 skipped; engine lockstep 15 of 15 at each of three sizes (17 of 17 on 10 December). 16 December (slice 11): tools 99 passed, 1 skipped; engine lockstep 23 of 23 at each of four sizes | tested |
| The chip works through its pins; in the two oracle tests every verdict agrees with the interval the test generated | 60 cocotb chip tests | `cd test && make` | 21 of 21 (10 December, slices 1-10); 23 of 23 at 512 / 512 and 112 / 96 words (16 December, slice 11); 36 of 36 at 512 / 512 and 112 / 96 words (20 December, with the protocol pairs and the three-outcome demo); 55 of 55 at 512 / 512 words in CI (run 51651150111, 24 December, with all 24 protocol pairs); 57 of 57 at 512 / 512 words in CI (run 51866958340, 26 December, with `load2 --fresh` from the command line); 60 of 60 at 512 / 512 words in CI, and the 1 fs test (run 53120068189, 1 January 2027, on `2914360`, the branch merged as `cadefc8`, with the same `src/` as `609cd9f`; with IO-Link, the Commodore serial bus and IRIG-G) | tested |
| In whole programs on the chip, verdicts on "the latest edge of one pin (rise or fall)" to a rise of another agree with the truth | the two chip-test oracles above | `cd test && make` | every verdict agrees | tested (the verdicts themselves: proved, first row) |
| In whole programs, verdicts with a falling trigger edge, or on two edges of one pin | the ISA v1 referees below (their triggers are any edge; the UART one judges two edges of one pin) | as below | as below | tested (the verdicts themselves: proved, first row) |
| The hardened netlist works from five power-up starts (all X, all 0, all 1, two random seeds) | gate-level tests in CI | CI `gds` workflow (`gh workflow run gds.yaml --ref <branch>`) | run 47214949132 (slices 1-2): 16 passed, 2 skipped, from all five starts. Run 47568288745 (slices 1-3): incomplete (two starts cut by GitHub's 6-hour job limit; since then each start runs in two halves). Run 47642668828 (slices 1-6): all five starts pass. Run 47694769350 (slices 1-6 + a timing fix): all five starts pass (one half first hit the 6-hour limit on a slow runner and passed when re-run). Run 48285742617 (slices 1-10): all five starts pass (three halves first hit the 6-hour limit and passed when re-run; since 10 December each power-up start runs in four parts). SRAM program memory, step 1 (11 December): all five starts pass (run 48787363558: all X; the 0 / 1 / random starts in run 48803073709, whose netlist is byte-identical). SRAM step 2 (12 December, 512-word programs): all five starts pass in run 48974092481 (since 12 December every start, X included, runs in six parts, because at 512-word programs the suite needs ~9 hours; Tiny Tapeout's own gl_test job runs the 7 short tests). Slice 11 (16-17 December): all five starts pass in run 49918900436. Fixes from an outside review (19-20 December): all five starts pass in run 50501460804 (one part passed on its third attempt after two 6-hour timeouts). The freeze design, with a read-only register of missed pulses (21-22 December): all five starts pass in run 50905303570 (three parts passed on a rerun: one runner lost contact, two hit the 6-hour limit). The submission build of the same RTL (LibreLane 3.1.0, 26-27 December): all five starts pass in run 51928981314 (part f of three starts hit the 6-hour limit; two passed on the first rerun, one on the second) | tested |
| The hardened netlist is the RTL: the same value on every output pin and on every pin of the two SRAM macros, in every cycle after reset, for every input sequence (the storage without a reset starting at 0; limits in [`formal/netlist_eq/`](formal/netlist_eq/README.md#what-it-does-not-cover)) | sequential equivalence: a Yosys miter of `src/` and the netlist (each cell as its logic function from the PDK's liberty file), proved by ABC's register correspondence (`scorr`, induction); the four state registers synthesis re-encoded as one-hot are guarded, and proved one-hot after reset on the netlist itself; a structural check that every flip-flop is clocked by `clk` with its asynchronous reset tied off (the proof itself assumes one clock); four planted logic faults (two pins swapped, one gate complemented, an SRAM pin swapped, a fault that shows only a cycle later), two planted clock / reset faults and a wrong invariant as controls ([`formal/netlist_eq/`](formal/netlist_eq/README.md)) | `formal/netlist_eq/run.sh <netlist.v> <stdcell.lib>` (about 15 minutes); for one hardening run's own artifact, `formal/netlist_eq/from_run.sh <gds run id>`, in CI `gh workflow run netlist_eq.yaml --ref main -f run_id=<gds run id>` | 1 January 2027, in CI on the submission build's own artifact (run 53119703855, for gds run 51928981314): the artifact's SHA-256 equals GitHub's digest, all 15 frozen input files (every tracked `src/` file and `info.yaml`) are in it with the same bytes, and all 11 steps of the check pass on its netlist (one equivalence proof, the one-hot invariant and start-state check it relies on, a structural clock and reset check, and seven negative controls; not 11 independent proofs). 27 December, on our machine, on the freeze netlist (byte-identical in runs 50905303570 and 51928981314): every flip-flop on `clk` with no asynchronous reset in use; proved (the one-hot registers in 27 s, the equivalence in 160 s); each planted logic fault fails the proof with a counterexample (cycle 0 for three, cycle 2 for the delayed one), both clock / reset faults are reported, the wrong invariant is not proved | proved (logic, from reset; timing: STA in the same runs; layout: LVS) |
| 60 MHz with at least +1 ns of slack at the slow corner | Tiny Tapeout hardening (LibreLane), precheck | same CI runs | slices 1-2: +2.50 ns, 64.4% of the core, DRC / LVS / antenna clean, 83 max-slew warnings at the slow corner. Slices 1-3: +2.42 ns, 65.8%, precheck passes. Slices 1-6: +1.59 ns, 67.5% (run 47642668828). Slices 1-6 with the timing fix: +2.61 ns, 68.0%, antenna clean (run 47694769350). Slices 1-10: +2.03 ns, 80.2% (run 48285742617). With the program in an IHP SRAM (step 1, 11 December): +2.09 ns, 54.0% of the core, hold +0.02 ns at the fast corner, antenna clean, precheck passes (run 48787363558). 512-word programs in 128-word pages (step 2, 12 December): +2.25 ns, 53.8%, hold +0.065 ns, antenna clean, precheck passes (run 48974092481). Slice 11 (16-17 December): +2.34 ns, 56.8%, hold +0.099 ns, antenna clean, precheck passes (run 49918900436). Fixes from an outside review (19-20 December): +1.99 ns, 57.0%, hold +0.11 ns (run 50501460804). The freeze design (21-22 December): +2.098 ns, 57.0%, hold +0.1345 ns, DRC / LVS / antenna / max-slew clean, precheck passes (run 50905303570). The submission build of the same RTL, LibreLane 3.1.0 ([freeze record](docs/freeze.md)): +2.0987 ns, 57.0%, hold +0.1345 ns, DRC / LVS / antenna / max-slew clean, precheck passes (run 51928981314) | tested |
| For every bound of the 35 contracts at 60 MHz, the guard band keeps a PASS or VIOLATION right about the interval at the spec's reference levels, if: the measured interval is strictly within 2 cycles of the pads' interval (with the clock error applied); each edge's offset from its reference level lies in its declared range; skew and clock error stay within their declared bounds | Lean 4.24.0, core library only ([`formal/lean/`](formal/lean/README.md)): `soundness` (the guard, skew and clock error; all four PASS / VIOLATION claims, SHARP equality included), `compiledSound` and `compiledOneSided` (outward rounding and the packed 20-bit / 10-bit fields; one-sided answers from an old edge), `crossing` (for a monotone edge whose pad switches between `vil` and `vih`, or a faster edge of the same shape, the offset lies in the range if the offsets at `vil`, at `vih` and zero do); for each bound of the catalog, an independent Python reader checks the image's two packed words (low end, width, min/max bit) against the bound it recomputes from the contract and the declared offset ranges, and the Lean kernel checks that the same low end and width are what `compileBound` gives; each altered word (the min/max bit flipped, or one end moved inward by 1/16 cycle) must be rejected by that check; the proofs replayed in the kernel, with an axiom audit | `bash formal/lean/check.sh` (Lean 4.24.0 through elan, PyYAML); CI workflow `lean` (on pull requests into `main`; not yet run on GitHub) | run on our machine (31 December): 35 contracts, 285 bounds (91 of them conditions), 855 altered words rejected (285 min/max flips, 570 ends moved inward) | proved (the arithmetic, under those premises). Not proved: that the declared ranges hold a real edge's offset (checked for the 35 contracts with exact rational arithmetic; the brute force below); the 2-cycle premise comes from the tick-level proof (first row), joined on paper; the bus envelope is assumed; cycle-to-cycle clock jitter is outside the Lean model |
| The guard band keeps verdicts sound on slow edges, against the spec's 30% / 70% levels, on simulated linear and RC waveforms | brute force on simulated waveforms, with negative controls; it does not use the assembler's formulas, and it also covers the step the Lean proof takes as a premise (the edge's offset) | `python3 -m pytest spike/tests/test_v1_core.py -q -k guard` | 0 wrong in 12,000 trials | modelled (the chip's use of the band: tested, below) |
| The stateless I2C Fast-mode referee never judges the wrong pair of edges | strict fuzz, each verdict mapped back to its two waveform edges | `python3 spike/tests/test_ref_i2c_strict.py 1200` | 0 failing, 292,824 verdicts (ISA v1.0 run) | modelled |
| The ISA v1 referees (I2C Fast-mode, eight of its nine rules; SPI, six rules and CS low too long; UART, bit times and a line stuck low) give right verdicts on the chip's RTL | each program in the engine lockstep (RTL = model every cycle) on the spike's traffic (legal, intervals down to 40-50% of their minimum, 1-5 cycle glitches, `tnow` time-outs), every verdict the RTL gives checked by the spike's independent oracle; the I2C Fast-mode referee also through the chip's pins (its counters per rule equal the model's verdicts on the same waveform, each checked by the oracle) | `cd test && pytest engine -q`; `cd test && make` | 10 December, in lockstep: 2,372 verdicts; the 1,662 that claim something (PASS, VIOLATION, or an unflagged CAN'T TELL) each match the true interval, the other 710 are flagged or poisoned and are CAN'T TELL, as they must be. Through the pins: the chip's counters equal 810 oracle-checked verdicts. Four mutants (an RTL one, two programs without their order test, SCL one cycle late at the pins) are all caught | tested, not proved |
| ISA v1 in the chip's RTL: guard band, idle-safe judging, short-level flag, close-edge windows, `tnow`, per-bound counts, a scope-trigger pin | RTL v1 slices 3-10 | lockstep, chip tests, formal | slices 1-10 built and checked (9 December) and hardened green together (run 48285742617: +2.03 ns, 80.2%) | tested |
| A program made by the contract compiler gives no wrong verdict on a bus as declared, and every answer its certificate calls certain | an oracle written from the definition, with real edge shapes; random contracts; the same on the RTL in lockstep | `python3 -m pytest -q test/tools/test_contract.py`; `lockstep_compiled_contracts_against_the_physical_oracle` | 17 December: 0 wrong of 55,810 verdicts on 566 random contracts; pass on the RTL at two sizes. Since 21 December the RTL runs also hold at least five intervals of every answer each certificate calls certain (before, some rules had none) | tested |
| Around a limit the Referee gives no wrong verdict where every two-valued threshold does | the sweep | `python3 tools/sweep.py` (about 7 minutes) | 0 wrong of 100,400; the best thresholds 3,618 | modelled |
| A timing sweep brackets a device's limit, and does not answer without a device | chip test | `cd test && COCOTB_TESTCASE=timing_sweep_finds_a_devices_limit make` | pass at 512 / 512 and 112 / 96 words | tested |
| On recordings of real buses no verdict says more than the recording | each verdict against the recording's samples | `python3 -m pytest -q test/tools/test_capture.py` | 0 of 14,960 (seven recordings; three are in the repository) | modelled |
| CRC and parity (the Player) and full-duplex shifting (both engines) are right | CRC-15, three CRC-16s, CRC-5, CRC-8 and parity, sent and received, against a polynomial division checked on published values; UART 8E1 both ways; the SPI controller against the SPI target, four modes; all in the engine lockstep | `cd test && COCOTB_TEST_FILTER='long_division\|uart_8e1\|full_duplex' pytest engine -q` | pass (RTL v1 slice 11, 16 December); hardened in run 49918900436 | tested |
| The same bytes can be right and their timing wrong, and the chip tells the difference | one UART transmission sent three times, only one stop bit changed; an independent receiver and sigrok read the same bytes each time | `python3 tools/experiment_stop_bit.py`; `cd test && COCOTB_TESTCASE=the_same_bytes_with_three_stop_bits make` | VIOLATION, CAN'T TELL and PASS for the same `35 4A` ([`docs/results/stop_bit.md`](docs/results/stop_bit.md)), on the model and the chip RTL | tested |
| A compiled contract's guaranteed regions, speed and refusals can be read before running it | `tools/envelope.py` against the certificate and, on random traffic, the physical-bus oracle; bursts at and beyond the declared spacing | `python3 tools/envelope.py contracts/spi.yaml`; `cd test && python3 -m pytest -q tools/test_envelope.py` | all 35 contracts ([`docs/results/envelope.md`](docs/results/envelope.md)); every promised answer given, none wrong (reference model) | modelled |
| A passive Referee program cannot change the Player: same Player pins, enables and state on every clock, for any two passive Referee programs | two copies of the engine system with the same Player commands and inputs, k-induction (unbounded); a cover with the two Referees giving opposite verdicts; five planted couplings must fail. Holds when global configuration is written only while both engines are halted | `cd formal && sby -f isolation.sby prove memory reset cover boundary && bash isolation_mutants.sh` | proved, 20 December ([`docs/results/isolation.md`](docs/results/isolation.md)); digital RTL only | proved |
| Identical samples can hide opposite truths; the chip then says CAN'T TELL | two SPI clock highs (241.667 ns and 258.333 ns against a 250 ns minimum) with byte-identical samples; controls at 150 and 350 ns; every eighth-clock phase of both edges | `cd test && python3 -m pytest -q tools/test_identical_observations.py`; `cd test && make COCOTB_TEST_MODULES=test_identical_observations COCOTB_HDL_TIMEPRECISION=1fs SIM_BUILD=sim_build/fs` | model and chip RTL: 128 + 128 CAN'T TELL, controls 128 VIOLATION and 128 PASS, none lost ([`docs/results/identical_observations.md`](docs/results/identical_observations.md)) | tested |
| A run on real hardware (FPGA board, real bus) | the chip's RTL on a PolarFire SoC Discovery Kit ([board notes on the `fpga-polarfire` branch](https://github.com/JSpectre20/referee/blob/fpga-polarfire/fpga/polarfire/README.md)) | - | 19 December: built with Libero, programmed, images loaded and CRC-checked, both engines running; the Player drove I2C on its I2C pads (assigned to header pins 3 and 5, not yet probed; no device attached, so the address was not acknowledged) and the Referee's setup-time check gave 10 PASS. Not yet: a real device and an independent capture | component evidence only |
| Protocols and rules nobody planned for | held-out round, 8 protocols drawn on 5 January | - | planned | not done |

The proof tasks also run in CI, by hand and on pull requests to `main`
(`.github/workflows/verdict.yaml`, `engine.yaml`, `edge_ts.yaml`). The full `verdict.sby` took 18
minutes with `sby -j 3` on a desktop machine (5 December 2026). The green rule for a hardening run
(`docs/fallback.md`) does not include the max-slew warnings.

## What the chip is

- **A protocol emulator.** Two timing engines run firmware: a **Referee** (with all the judging
  hardware; 512 words of program in 128-word pages since SRAM step 2, 112 before it, 64 on the fallback chip) and a **Player**
  (512 words since step 2, 96 before; emulation only), so the chip can speak a protocol and judge a bus at the same time.
  Every instruction takes exactly one clock cycle except the three waits. UART, SPI and I2C are
  programs, not fixed logic: the UART transmitter is 18 words, the I2C controller 70
  (`firmware/engine/`). A host loads programs over a UART port.
- **A bus referee.** Four judge channels, by default on input-only pins, timestamp every edge
  in hardware. Firmware picks two edges, and the chip compares the interval with a bound
  written in nanoseconds (for example an SPI clock high of at least 250 ns).
  The answer has three values (what is proved about them: see the top of this page):

  | Verdict | Meaning |
  | --- | --- |
  | PASS | the real interval met the bound |
  | VIOLATION | the real interval broke the bound |
  | CAN'T TELL (`INDETERMINATE` in the code) | the interval is within u = 2 cycles of the bound, or a timestamp was flagged |

  [`docs/verdict.md`](docs/verdict.md) explains the rule and its proof.

Timing rules are firmware too: a new rule is a few lines
([`firmware/engine/i2c_setup_referee.s`](firmware/engine/i2c_setup_referee.s) is 10 instructions).

## The error budget, as it stands today

| Item | Today |
| --- | --- |
| Measurement uncertainty | 2 clock cycles (33 ns at 60 MHz); fixed in hardware |
| Longest interval that can be judged | 273 µs exactly (16-bit timestamps). An older edge seen since RUN gives a one-sided answer (at least 8,192 cycles, slice 6), and a level still going on is judged against NOW on its long side (`tnow`, slice 9); any other case is flagged CAN'T TELL |
| Assumed, not checked by the chip | each level on a judged pin or a trigger pin lasts at least 4 clock cycles plus the capture window; those pins have no skew or pad-delay difference between them; the chip runs at the clock the firmware was assembled for; a sample that goes metastable settles within one cycle |
| The bus envelope (what "the true interval" means) | the proof is about the moments the chip's pads switched. That equals the specification's interval (I2C: 30% and 70% of the supply) only **within a declared bus envelope**: monotonic edges within the declared rise / fall time, levels that reach VIL / VIH. A runt or a bounce outside it can be misjudged with no flag ([write-up, section 3](docs/writeup.md#3-what-a-verdict-means-and-what-is-proved)) |
| Proved at sub-cycle resolution | every interval between two edges of one snapshot: each a rise, a fall or the last edge, on the same pin or on two pins, after any trigger, read by `tsget` and judged by `judge` (reporting or flag); and a level judged against `tnow`, on its long side |
| One blind spot the host has to watch | a pulse that a single clock sample sees (up to 33 ns) blinds its judge channel: nothing that needs it is judged until the Referee's next RUN. Never a wrong verdict, but rules on that line go to CAN'T TELL or fall silent while others still PASS. `referee_host.py health` says so where the chip can report it, and UNKNOWN where it cannot; `recover` re-runs the Referee and logs the gap ([`tools/health.py`](tools/health.py)). A pulse between two samples is seen by nothing |
| Not proved | that a program judges the right pair of edges for its protocol rule (tested against the oracles); how often the chip answers CAN'T TELL; the engine and the pads in one model (the proof's three steps are joined on paper) |
| Input threshold against the levels a spec measures at (I2C: 30% and 70% of the supply) | On a slow edge the chip's pin switches at a different moment than the spec's reference level. The guard band of the declared bus covers it: in the RTL since slice 4. Its arithmetic is proved in Lean for every bound of the 35 contracts, given that each edge's offset lies in its declared range; that premise is checked for those contracts and brute-forced on simulated waveforms, not proved in general |
| Timestamp width in the proofs | 16 bits, the chip's, in `formal/interval.sby`; the older `formal/verdict.sby` tasks run with 6-bit timestamps |

The full list of assumptions is in [`docs/isa-timing.md`](docs/isa-timing.md), section 11. With
the ISA v1 guard band, the CAN'T TELL band widens by exactly what the declared bus's edges can
hide, so a slow bus gets more CAN'T TELL rather than a wrong verdict. That the widened band is
sound is proved in Lean for the 35 contracts' bounds, under the premises in the claim ledger; that a
real edge stays within its declared range is checked and brute-forced, not proved.

**Scope of the referee programs.** Three hand-written ISA v1 referees (I2C Fast-mode, SPI, UART) and the
programs compiled from the 35 contracts in [`contracts/`](contracts) run on the chip's RTL. Some rules can
confirm but never accuse: I2C Fast-mode's 100 ns data setup is 6 clock cycles, less than the chip needs to
put an SDA and an SCL edge in order on a real bus, so the compiled contract answers PASS, CAN'T TELL or nothing there,
never VIOLATION. The certificate names such rules first (today also SPI's 50 ns setup; SMBus's 0 ns hold, which
nothing can break). The small [`i2c_setup_referee.s`](firmware/engine/i2c_setup_referee.s) can answer VIOLATION, but
about the moments the pads switched, without a guard band. Most rules involve a falling edge (an I2C START, a UART start bit): the proof covers the verdict on any
two edges a program picks, while the program's choice of edges rests on tests and the model. Rules with intervals over 273 µs
(a 1-Wire reset pulse, infrared remote codes) wait for long-interval timestamps.

## Status (1 January 2027)

| Part | State |
| --- | --- |
| The chip as submitted | **Frozen RTL `609cd9f` (tag `rtl-freeze`, committed 21 December; `src/` and `info.yaml` unchanged since). Submission build B: run 51928981314, LibreLane 3.1.0, merge commit `0011c57d` (tag `submission-build`): 60 MHz with +2.0987 ns at the slow corner, hold +0.13452 ns at the fast corner, 57.0% of the core, DRC / LVS / antenna / max-slew clean, precheck, gate-level tests from all five power-up starts. Its netlist is proved equal to the RTL in CI, on the build's own artifact (run 53119703855).** Hashes, tools, the other build of the same RTL, and how to check each of them: the [freeze record](docs/freeze.md) |
| What the frozen RTL is | RTL v1 with all 11 slices ([`docs/rtl-v1-plan.md`](docs/rtl-v1-plan.md)): two engines, a Referee and a Player, each with 512 words of program in an IHP 512 x 16 SRAM, in 128-word pages (image format 6); the snapshot queue with poison, the guard band in the verdict, idle-safe judging, the short-level flag, close-edge windows, `tnow`, counters for all 16 bounds and the G pin (slices 1-10); separate shift registers and the Player's CRC / parity unit (slice 11); a read-only register of the judge channels' sticky `missed` flags (21 December). The SRAM integration files (PDN plugin, buffer steps, trimmed LEF, GDS) come from MarcosAsh/protocol-emulator (Apache-2.0), each with a provenance header; the macro's views from IHP-Open-PDK. The hardening runs of each step are in the claim ledger above and in [`docs/rtl-v1-plan.md`](docs/rtl-v1-plan.md); the history is in the [write-up](docs/writeup.md), section 12 |
| ISA v1 | Specified and checked on the reference model, tagged `isa-v1.0` on 1 December after the tenth independent review ([`spike/ISA-V1-DIFF.md`](spike/ISA-V1-DIFF.md)). In the frozen RTL: everything in the write-up's section 5 except what was dropped on 2 December (bit stuffing, and the CAN programs of the time); CAN transmit and receive came back later as programs that do their own stuffing |
| The fallback chip (ISA v0.3, tag `v0.3-chip`) | Hardened green on 19 November (run 44425384876: +1.34 ns at the slow corner, 54.4% of the core). It was the planned fallback and is not submitted ([`docs/fallback.md`](docs/fallback.md)) |
| Contract compiler (16 December) | **A datasheet's timing table in, a Referee program and a certificate out** ([`docs/contracts.md`](docs/contracts.md)). The certificate says, per rule, which true intervals are sure to get PASS or VIOLATION on the declared bus, and which rules the chip cannot judge and why. 35 contracts since 1 January 2027 (31 from 24 December, the first 24 protocol pairs' rules, and 4 for IO-Link, the Commodore serial bus and IRIG-G, written on 31 December 2026 and merged into `integration` on 1 January 2027; [`docs/protocols.md`](docs/protocols.md)); tested on the model and, in lockstep, on the RTL, with an independent oracle on a bus with real edge shapes. The arithmetic of every bound it packs for these 35 is proved (next row). Not yet run on hardware |
| The guard band, in Lean | **The guard band's arithmetic is proved in Lean 4.24.0** ([`formal/lean/`](formal/lean/README.md), core library only; the proofs replayed in the kernel, with an axiom audit): a PASS or VIOLATION from a guarded bound is right at the specification's levels, given that the measurement is strictly within 2 cycles, that each edge's offset lies in its declared range, and that skew and clock error stay within their declared bounds. `bash formal/lean/check.sh`, run on our machine (31 December): 35 contracts, 285 bounds (91 of them conditions), 855 altered words rejected (285 min/max flips, 570 ends moved inward). The `lean` workflow runs on pull requests into `main`; it has not run on GitHub yet |
| Firmware that runs today (in simulation, on the chip RTL) | UART transmit and receive, 8N1 and (engine lockstep) 8E1; an SPI target (engine lockstep); I2C controller (392 kHz at most, clock stretching, a stuck clock detected); SPI controller, modes 0 to 3; a CAN transmitter with arbitration; WS2812, 1-Wire (master), USB low-speed (transmit), PS/2 (device, both directions), DHT22 (sensor and reader), SENT (transmit) and SMBus (over the I2C controller) with their timing contracts (20 December); MIDI, DMX512, LIN (master) and Modbus RTU (request and reply replay), each a partial role, and a CAN receiver that acknowledges (512-word Player), judged with the CAN contract (22 December); DShot300 (a fixture profile), ARINC 429 high speed (two logic rails) and SAE J1850 VPW, each transmit (23 December); IrDA SIR (LED drive), synchronous HDLC for PPP (line driver) and a write-only quad SPI variant into a simulated W25Q80BV (23 December); a DYNAMIXEL Protocol 2.0 controller (PING out, status reply in, half duplex), a FlexRay static frame transmitter at 2.5 Mbit/s and a VGA 800x600 sync generator (24 December); an IO-Link master port (COM3, wake-up and request, the reply window judged), a Commodore serial bus controller as talker, and an IRIG-G time-code generator (DC level shift) (31 December 2026; merged into `integration` on 1 January 2027); an I2C setup-time referee; the ISA v1 referees for I2C Fast-mode, SPI and UART, with an independent oracle checking their verdicts (10 December) |
| Not on the chip yet | An I2C target. Bit-stuffing hardware was dropped; the CAN transmitter and receiver do the stuffing in their programs |
| Recordings of real parts (17 December) | **Seven public logic-analyser recordings of real I2C and UART buses, judged by the reference model** ([`docs/captures.md`](docs/captures.md)): 14,960 PASS, each borne out by the recording, no VIOLATION, 925 CAN'T TELL. In two of them the host's clock sits at a limit: a plain counter reports 153 violations that no single interval proves, except 13 that are short by less than one sample, which the chip cannot resolve |
| Timing sweep with both engines (17 December) | **The chip measures a device's timing limit** (`tools/shmoo.py`, RTL simulation against a simulated device): the Player sends pulses one clock cycle longer each step and notes whether the device took them, the Referee measures what reached the pin, the host draws the conclusion. The limit lies within 2 cycles of the two measurements around it; a data sheet's claim then holds, is broken, or the answer is CAN'T TELL. Written to drive a board too; not tried on one |
| Three answers from one waveform (20 December) | **The SPI contract on a fixed 700 ns clock, only the duty cycle changing** (`tools/experiment_b.py`, reference model, and the chip test `spi_three_outcomes` on the RTL): 128 clock highs per step from 133 to 367 ns against a 250 ns minimum. VIOLATION up to 200 ns, CAN'T TELL from 217 to 300 ns, PASS from 317 ns; of 1,920 intervals none answered wrong. Data: [`docs/results/experiment_b.json`](docs/results/experiment_b.json) |
| Tests | 60 chip-level tests through the pins (cocotb), two of them with an independent oracle that checks every verdict against the interval it generated, and one that runs the I2C Fast-mode referee and compares its counters with verdicts checked by an oracle; one more that drives two pulses with identical samples at every eighth-clock phase (1 fs timebase); about 1,290 unit tests of the tools and protocol programs and 25 tests that run the engine RTL in lockstep with the reference model (`pytest`; the compiled contracts run in 16 CI shards). In CI: the 60 chip tests and the 1 fs test pass in run 53120068189 (1 January 2027); the lockstep and unit tests pass on the `integration` head `cadefc8` (`engine`, run 53139205645) |
| Proofs | verdict soundness, edge timestamps, engine properties, UART, passive-Referee isolation (20 December) (SymbiYosys); the Hardcaml twins' equivalence with `src/` (11 December); the submitted netlist's equivalence with the RTL (27 December on our machine, 1 January 2027 in CI, run 53119703855); the guard band's arithmetic (Lean, on our machine). Each has negative controls, planted faults or mutations that must fail |
| Held-out round | **The pool of 24 protocols was sealed on 11 December (tag `heldout-seal-2026-12-11`); the draw is drand quicknet round 35434612, published at 00:00 UTC on 5 January 2027.** The kit, `tools/heldout_kit.py`, archives and verifies the beacon, ranks the pool with two independent implementations and writes one record per drawn protocol, misses included; the steps are in [`docs/heldout-procedure.md`](docs/heldout-procedure.md). No results yet |
| Real hardware | **First board run, 19 December**: the chip's RTL on a PolarFire SoC Discovery Kit (FPGA), 10 PASS from the Referee on I2C the Player drove ([board notes](https://github.com/JSpectre20/referee/blob/fpga-polarfire/fpga/polarfire/README.md)). No real device on the bus yet, no independent capture, no chip. Board experiments with an independent capture are in preparation. The ZedBoard / PYNQ-Z2 build ([`fpga/README.md`](fpga/README.md)) has not been through Vivado |

## What we are doing next

Items 1 and 2 are done; the rest is planned work, not results.

1. **RTL freeze and submission build: done.** The [freeze record](docs/freeze.md) names the frozen
   RTL (`609cd9f`, committed 21 December) and the submission build: run 51928981314, LibreLane
   3.1.0, 60 MHz with +2.0987 ns at the slow corner, hold +0.1345 ns, 57.0% of the core, precheck
   and gate-level tests from all five power-up starts. It was written on 31 December, a day after
   the planned date; the RTL did not change in between, and the record shows how to check that. No
   further RTL change is planned.
2. **Proofs on the frozen design: done as far as listed.** The submitted netlist is proved equal to
   the RTL, in CI on the build's own artifact (run 53119703855). The guard band's arithmetic is
   proved in Lean on our machine (`bash formal/lean/check.sh`); its workflow runs on pull requests
   into `main` and has not run on GitHub yet. What neither proves is in the claim ledger and the
   [evidence chain](docs/evidence-chain.md).
3. **Held-out round, from 5 January:** protocols and timing rules written against the frozen chip.
   The pool of 24 protocols is public and was fixed on 11 December; at 00:00 UTC on 5 January drand
   quicknet round 35434612 draws 8 of them ([`heldout/README.md`](heldout/README.md)). The kit and
   the procedure are ready ([`docs/heldout-procedure.md`](docs/heldout-procedure.md)); every drawn
   protocol is reported, misses included.
4. **More protocols on the same chip**, each with an independent decoder and a timing contract, and
   every rule the chip cannot judge listed with the reason: 27 so far ([`docs/protocols.md`](docs/protocols.md)).
   Protocols are firmware, so this continues on the frozen hardware.
5. **Real hardware:** board experiments with an independent capture are in preparation.
6. **After the freeze:** a browser lab for trying contracts on recorded or generated waveforms.
7. **6 - 15 January 2027:** write-up, video; submission on 15 January (the deadline is 18 January).

The [write-up](docs/writeup.md) has the full plan (section 14), the history (section 12), and how
Referee relates to other entries (section 13).

## Try it

Simulation needs Python 3.11 or newer, `make` and
[Icarus Verilog](https://github.com/steveicarus/iverilog); the proofs need
[OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build) (SymbiYosys).

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r test/requirements.txt

cd test && make                                     # the chip-level tests, about 50 minutes
pytest tools engine seq uart edge_ts -q             # unit and lockstep tests: about two hours in one go;
                                                    # CI runs them in parallel jobs (engine.yaml)
cd ../formal && sby -f engine.sby                   # engine properties, under a minute
sby -j 3 -f verdict.sby                             # verdict soundness, about 20 minutes
cd ..
```

`sby` reports the tasks named `u1`, `glitch`, `comb_u1`, `comb_onesided`, `snap_early` and
`tie_timeout` as FAIL. They are the negative controls: each removes one thing the proof needs,
and must fail.

The Hardcaml twin of the verdict block and the timestamp unit (needs OCaml 4.14 and opam; see
[`hardcaml/README.md`](hardcaml/README.md)):

```bash
cd hardcaml && dune build && dune runtest && cd ..   # build and Hardcaml simulation tests
hardcaml/equiv/run.sh                                # equivalence with src/ (needs only Yosys), about 4 minutes
```

The Lean proof of the guard band, checked against every contract (needs Lean 4.24.0 through elan,
and PyYAML; see [`formal/lean/README.md`](formal/lean/README.md)):

```bash
bash formal/lean/check.sh
```

Assemble a program and look at its image (from the repo root):

```bash
python3 tools/refasm.py --clock-hz 60000000 --image firmware/engine/i2c_setup_referee.s
```

Once a chip exists (there is none yet), the host tool talks to its UART port from a PC. It
needs `pip install pyserial`, the demo board's project clock set to 60 MHz, and for this
example an I2C bus's SDA on `ui_in[4]` and SCL on `ui_in[5]`.
[`docs/info.md`](docs/info.md) has the pins and every command.

```bash
python3 tools/referee_host.py --port /dev/ttyUSB0 load firmware/engine/i2c_setup_referee.s --run
python3 tools/referee_host.py --port /dev/ttyUSB0 stats 0
```

## Where things are

| Path | What |
| --- | --- |
| [`docs/writeup.md`](docs/writeup.md) | the write-up: the idea, what is proved, verification, bug ledger, reviews, how AI was used (section 10), history, related work, plan |
| [`docs/verification.md`](docs/verification.md) | requirements to evidence: each requirement the project claims, with its proofs, assertions, tests, CI runs, mutations and negative controls, coverage gaps and exclusions |
| [`docs/evidence-chain.md`](docs/evidence-chain.md) | the evidence chain from a datasheet's timing table to a verdict: each link's claim, level, rerun command and gaps |
| [`docs/freeze.md`](docs/freeze.md) | the freeze record: the frozen RTL, the submission build, their hashes and evidence |
| [`docs/heldout-procedure.md`](docs/heldout-procedure.md) | how the held-out draw on 5 January is run and recorded |
| [`docs/verdict.md`](docs/verdict.md) | the verdict rule, what is proved, why the uncertainty is 2 cycles |
| [`docs/isa-timing.md`](docs/isa-timing.md) | the instruction set, the timing contract, the assumption list |
| [`docs/rtl-v1-plan.md`](docs/rtl-v1-plan.md) | the eleven RTL v1 slices, their gates and the hardening runs so far |
| [`docs/fallback.md`](docs/fallback.md) | what ships and what is claimed if ISA v1 misses the release candidate |
| [`docs/info.md`](docs/info.md) | datasheet: pins, host commands, how to use the chip |
| [`docs/edge_ts.md`](docs/edge_ts.md), [`docs/uart.md`](docs/uart.md) | the edge-timestamp unit and the UART, with their proofs |
| [`spike/`](spike/README.md) | the ISA v1 work on the reference model: firmware, referees, fuzzers, the spec diff |
| `isa.yaml` | the one description of the ISA; the RTL constants and the tables used by the assembler and the reference model are generated from it |
| `src/` | RTL (Verilog) |
| `firmware/engine/` | protocol and referee programs |
| `tools/` | assembler, reference model, host tool |
| `test/`, `formal/` | cocotb tests and SymbiYosys proofs |
| [`formal/netlist_eq/`](formal/netlist_eq/README.md) | the proof that the hardened netlist is the RTL |
| [`formal/lean/`](formal/lean/README.md) | the Lean proof of the guard band's arithmetic |
| [`fpga/`](fpga/README.md) | the FPGA build (not yet run on a board) |

## License

Apache-2.0, see [LICENSE](LICENSE).
