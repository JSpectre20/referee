# Referee

**Referee never gets a timing verdict wrong. When a measurement cannot settle it, it says
CAN'T TELL.**

What is proved today, exactly: for two kinds of interval (a rising edge on one pin to a rising
edge on another, read through the snapshot the way firmware reads it, and a high pulse on one
pin), a PASS or a VIOLATION is never wrong about the time between the moments the chip's pads
switched. The proof is unbounded (SymbiYosys, `formal/verdict.sby`) and runs on the chip's own
timestamp, snapshot and verdict RTL. It places outside edges on a grid of 4 and of 8 steps per
clock cycle and lets any sample taken next to an edge resolve either way. It rests on written
assumptions: each level on a judged pin lasts at least 4 cycles, the judged pins have no skew
between them, the chip runs at the clock the program was assembled for, a metastable sample
settles within one cycle, and no judged pin changes in the first 6 cycles after reset. Relating
the pads' moments to a specification's 30% / 70% levels needs a declared bus envelope (see "The
error budget"). Every other interval is tested, not proved, and the ISA v1 referees (I2C
Fast-mode, SPI, UART) are so far checked only on the reference model. The
[claim ledger](#claim-ledger) below says which claim has which evidence.

**CAN'T TELL is a number, not a shrug.** The chip answers CAN'T TELL only when the measured
interval is within u = 2 clock cycles (about 33 ns at 60 MHz) of the limit, or when a flag says a
timestamp cannot be trusted (a stale or missing reference edge, an edge the synchronizer missed,
two edges too close to put in order). The measurement error is below 2 cycles, so a true interval
more than about 4 cycles (67 ns) from the limit always gets a PASS or a VIOLATION unless a flag is
set.

**Why a third answer at all.** A monitor that samples pins with its own clock cannot place an
edge better than about a cycle, and a sample taken right at an edge can go either way. So a
one-cycle safety margin is not enough: with u = 1 our proof fails, and the counterexample is kept.
A true interval of 1.25 cycles is measured as 0, and a one-cycle rule calls it PASS against a
1-cycle maximum ([`docs/results/verdict_u1_counterexample.md`](docs/results/verdict_u1_counterexample.md)).
With u = 2 the proof goes through. Inside that band the honest answer is CAN'T TELL, and Referee
gives it.

Referee is an entry for the Jane Street protocol-emulator ASIC competition: a chip for
[Tiny Tapeout](https://tinytapeout.com) on IHP SG13CMOS5L, 8x4 tiles, with a 60 MHz clock and 24
digital pins. It also speaks serial protocols written as firmware (UART, SPI and I2C so far), so
one chip can drive a bus and judge it.

## Claim ledger

Each row is one claim, how it is checked, and the command that checks it again. Tiers:
**proved** (formal, unbounded unless stated), **tested** (simulation, gate-level simulation or
sign-off of the hardened chip), **modelled** (specified and checked on the reference model, not in
the RTL yet), **not done**.

| Claim | Checked by | Rerun | Result | Tier |
| --- | --- | --- | --- | --- |
| PASS / VIOLATION never wrong, rise-to-rise through the snapshot and a high pulse, u = 2 | k-induction, 4 and 8 steps per cycle, both verdict rules | `cd formal && sby -f verdict.sby prove4 prove8 sharp4 sharp8` | pass | proved |
| u = 1 is unsound | negative control `u1` | `cd formal && sby -f verdict.sby u1` | fails, as it must; counterexample kept | proved |
| Some minimum level length is needed | negative control `glitch` | `cd formal && sby -f verdict.sby glitch` | fails, as it must | proved |
| The verdict block alone is sound for any interval within 2 cycles of the truth | combinational theorem `comb`; controls `comb_u1`, `comb_onesided` | `cd formal && sby -f verdict.sby comb comb_u1 comb_onesided` | pass; both controls fail | proved |
| Edge timestamps (rise and fall) have the stated latency | `formal/edge_ts.sby`; control `mutant` | `cd formal && sby -f edge_ts.sby` | pass; the control fails | proved |
| Engine timing contract: one cycle per instruction, a pin changes one cycle after `set` and only if owned, the snapshot is the right cycle's state | `formal/engine.sby`, whole-cycle resolution; controls `snap_early`, `tie_timeout` | `cd formal && sby -f engine.sby` | pass; both controls fail | proved |
| The RTL equals the reference model, cycle for cycle | lockstep on random programs; unit tests of the tools | `cd test && pytest tools engine seq uart edge_ts -q` | 77 passed, 1 skipped | tested |
| The chip works through its pins, and every verdict agrees with an independent oracle | 18 cocotb chip tests | `cd test && make` | 18 of 18 | tested |
| The hardened netlist works from any power-up state | gate-level tests with flip-flops starting at X, 0, 1 and two random seeds | CI `gds` workflow (`gh workflow run gds.yaml --ref <branch>`) | run 47214949132: 16 passed, 2 skipped, from all five starts | tested |
| 60 MHz with at least +1 ns of slack at the slow corner | Tiny Tapeout hardening (LibreLane), precheck | same CI run | +2.50 ns, 64.4% of the core, DRC / LVS / antenna clean | tested |
| Verdicts on falling edges, "the latest edge", two edges of one pin | proved latency of falling edges; whole-cycle snapshot proof; lockstep; chip-test oracle | as above | no wrong verdict seen | tested, not proved |
| The guard band keeps verdicts sound on slow edges, against the spec's 30% / 70% levels | brute force on simulated waveforms, with negative controls | `python3 -m pytest spike/tests/test_v1_core.py -q -k guard` | 0 wrong in 12,000 trials | modelled |
| The stateless I2C Fast-mode referee never judges the wrong pair of edges | strict fuzz, each verdict mapped back to its two waveform edges | `python3 spike/tests/test_ref_i2c_strict.py 1200` | 0 failing, 292,824 verdicts | modelled |
| ISA v1 in silicon: snapshot queue, poison, guard band, idle-safe judging, short-level flag, close-edge windows, `tnow`, per-bound counts, a scope-trigger pin | RTL v1 slices 3-10 | - | slices 1-2 built and hardened; 3 in progress | not done |
| A run on real hardware (FPGA board, real bus) | `fpga/README.md` | - | build scripts exist; never run on a board | not done |
| Protocols and rules nobody planned for | held-out round, 25 December - 5 January | - | planned | not done |

The proof tasks also run in CI, by hand and on pull requests to `main`
(`.github/workflows/verdict.yaml`, `engine.yaml`, `edge_ts.yaml`). The
full `verdict.sby` took 18 minutes with `sby -j 3` on a desktop machine (5 December 2026), with the
results in the table.

## What the chip is

- **A protocol emulator.** Two timing engines run firmware: a **Referee** (112-word program,
  with all the judging hardware) and a **Player** (96 words, emulation only), so the chip can
  speak a protocol and judge a bus at the same time. Every instruction takes exactly one clock
  cycle except the three waits. UART, SPI and I2C are programs, not fixed logic: the UART
  transmitter is 18 words, the I2C controller 63 (`firmware/engine/`). A host loads programs
  over a UART port.
- **A bus referee.** Four judge channels, by default on input-only pins, timestamp every edge
  in hardware. Firmware picks two edges, and the chip compares the interval with a bound
  written in nanoseconds (for example the data setup time of Fast-mode I2C, at least 100 ns).
  The answer has three values:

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
| Longest interval that can be judged | 273 µs (16-bit timestamps); longer ones are flagged and answered CAN'T TELL |
| Assumed, not checked by the chip | each level on a judged pin lasts at least 4 clock cycles; the judged pins have no skew or pad-delay difference between them; the chip runs at the clock the firmware was assembled for; a sample that goes metastable settles within one cycle |
| The bus envelope (what "the true interval" means) | the proof is about the interval between the moments the chip's pads switched. Relating that to a specification's levels (I2C: 30% and 70% of the supply) holds only **within a declared bus envelope**: every edge completes, monotonically, within the declared rise / fall time, and every level reaches the specification's VIL / VIH. A runt that never reaches VIH, or a bounce, is outside the envelope and can be misjudged; no digital pad can see a level that sits at 60% of the supply. ISA v1 declares the edge times in `.bus`, derives the guard band from them and flags short levels per channel (in the model; in the RTL from slices 4 and 7) |
| Proved at sub-cycle resolution | (1) a rising edge on one pin to a rising edge on another, read through the snapshot the way firmware reads it; (2) a high pulse (rise to fall) on one pin, measured straight from the timestamp unit, which firmware cannot do today |
| Not yet proved at sub-cycle resolution | every other interval firmware can judge: any interval with a falling edge, "the latest edge, whichever way", or two edges of one pin. The I2C setup-time referee in this repo uses "the latest edge", so its verdicts are not yet covered by the proof |
| Evidence for the unproved cases | falling-edge timestamps have the same proved latency as rising ones (`formal/edge_ts.sby`); the snapshot's capture of falling edges and of which edge came last is proved at whole-cycle resolution (`formal/engine.sby`, task `snap`); `tsget`'s choice between them is checked in lockstep simulation against the reference model; a chip-level test checks every verdict of a "latest edge" referee against the interval the test generated |
| Input threshold against the levels a spec measures at (I2C: 30% and 70% of the supply) | not accounted for in the RTL yet. On a slow edge the chip's pin switches at a different moment than the spec's reference level. The ISA v1 guard band covers it (modelled, brute-forced, not proved) |
| Timestamp width in the proofs | the proofs run with 6-bit timestamps; that the result carries over to the chip's 16 bits is not itself proved |

The full list of assumptions is in [`docs/isa-timing.md`](docs/isa-timing.md), section 11. With
the ISA v1 guard band, the CAN'T TELL band widens by exactly what the declared bus's edges can
hide, so a slow bus gets more CAN'T TELL, never a wrong verdict.

**Scope of the referee for now:** I2C Standard-mode and Fast-mode timing, SPI and UART bit timing
(4800 baud and faster). Most of those rules involve a falling edge (an I2C START, a UART start
bit), so until the proof for falling edges is done they rest on the evidence row above, not on
the proof. Rules with intervals over 273 µs (a 1-Wire reset pulse, infrared remote codes) wait for
long-interval timestamps.

## Status (5 December 2026)

| Part | State |
| --- | --- |
| The chip on `main` (ISA v0.3) | **Two engines, hardened green on 19 November** (run 44425384876): 60 MHz with +1.34 ns at the slow corner, 54.4% of the core, precheck and gate-level tests from X / 0 / 1 / random starts. Referee 64 words, Player 96. This is the fallback chip ([`docs/fallback.md`](docs/fallback.md)) |
| ISA v1 | **specified and checked on the reference model, tagged `isa-v1.0` on 1 December**, after the tenth independent review. It adds the declared bus envelope and guard band, the per-channel short-level flag, idle-safe judging, `tnow`, a snapshot queue with event-loss poison, and referees for eight of the nine I2C Fast-mode rules, SPI and UART ([`spike/ISA-V1-DIFF.md`](spike/ISA-V1-DIFF.md)) |
| RTL v1, variant A (Referee 112 / Player 96), branch `rtl-v1` | **slices 1-2 of 11 built and hardened green** (run 47214949132, 4 December): +2.50 ns at the slow corner, 64.4% of the core, a 1 h 51 min build, DRC / LVS / antenna clean, precheck, gate-level tests from all five starts. Slice 1: engine sizes as parameters, image format 5. Slice 2: the v1 instruction decode. **Slice 3** (snapshot queue and poison) **started 5 December** ([`docs/rtl-v1-plan.md`](docs/rtl-v1-plan.md)) |
| Decided on 2 December | Referee 112 words, Player 96, queue depth 2. Dropped: the symmetric option (+5.5-6.5% area); bit stuffing (C3) and the CAN programs (CAN receive does not fit a 96-word engine, which left C3 one user, against the two-program rule) |
| Decided on 5 December | RTL freeze moved to 24 December. Slice 10 (count-only statistics for every bound, and a pin that pulses on every non-PASS verdict, usable as a scope trigger) became a must-have; slice 11 (the Player's CRC / parity unit, separate shift registers) stays a should-have and is the first to cut |
| Firmware that runs today (in simulation, on the chip RTL) | UART transmit and receive; I2C controller (400 kHz, clock stretching); SPI controller, modes 0 to 3; an I2C setup-time referee |
| Tests | 18 chip-level tests through the pins (cocotb), including an independent oracle that checks every verdict against the interval it generated; 78 unit and lockstep tests (`pytest`), including the engine RTL run in lockstep with the reference model |
| Proofs | verdict soundness, edge timestamps, engine properties, UART; each has negative controls that must fail |
| Real hardware | **none yet**: no chip, no board run, no bench measurement. An FPGA build for ZedBoard / PYNQ-Z2 exists ([`fpga/README.md`](fpga/README.md)) but has not been through Vivado |

## What we are doing next

All of this is planned work, not results.

1. **RTL v1, slices 3-10** (the soundness set: queue and poison, guard band and flag judge,
   snapshot tests, idle-safe judging, short-level flag, close-edge windows, `tnow`; then
   statistics for every bound and the scope-trigger pin), then slice 11 if time allows. Each slice
   keeps a working chip.
2. **Three hardening variants:** A (Referee 112 / Player 96), B (128 / 96, taken only if it meets
   the same green rule), C (112 / 80, no min / max statistics, the safety valve).
3. **Dates:** feature complete 21 December, release candidate 23 December, RTL freeze 24 December
   (moved three times: from 7 to 14, to 21, then to 24 December; the extra time is for RTL v1 and
   its verification only). If no v1 build is green by 21 December, the release candidate is the
   fallback chip, with the claims in [`docs/fallback.md`](docs/fallback.md).
4. **Held-out round, 25 December - 5 January:** protocols and timing rules written against the
   frozen chip. The list is sealed first: its SHA-256 hash goes into the repository under a dated
   tag before the round starts. Only the hash is committed, never the list.
5. **A head-to-head sweep:** one interval swept across a limit in sub-cycle steps, at random
   sampling phases, judged by Referee and by a naive one-tick, two-valued baseline written for
   the comparison. Then **real-device traces**: public logic-analyser recordings of real I2C, SPI
   and UART parts run through the referee model.
6. **The FPGA board run**, judging a real bus, with the raw logs kept.
7. **6 - 15 January 2027:** final hardening, write-up, video; submission on 15 January (the
   deadline is 18 January).

The [write-up](docs/writeup.md) has the full plan (section 14), the history (section 12), and how
Referee relates to other entries (section 13).

## Try it

Simulation needs Python 3.11 or newer, `make` and
[Icarus Verilog](https://github.com/steveicarus/iverilog); the proofs need
[OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build) (SymbiYosys).

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r test/requirements.txt

cd test && make                                     # 18 chip-level tests, a few minutes
pytest tools engine seq uart edge_ts -q             # unit and lockstep tests, under a minute
cd ../formal && sby -f engine.sby                   # engine properties, under a minute
sby -j 4 -f verdict.sby                             # verdict soundness, about 20 minutes
cd ..
```

`sby` reports the tasks named `u1`, `glitch`, `comb_u1`, `comb_onesided`, `snap_early` and
`tie_timeout` as FAIL. They are the negative controls: each removes one thing the proof needs,
and must fail.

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
| [`docs/writeup.md`](docs/writeup.md) | the write-up: the idea, what is proved, verification, bug ledger, reviews, history, related work, plan |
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
| [`fpga/`](fpga/README.md) | the FPGA build (not yet run on a board) |

## License

Apache-2.0, see [LICENSE](LICENSE).
