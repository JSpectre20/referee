# Verification inventory

Every check the project has, one row each: what it checks, what it does not cover, how to rerun it,
the latest evidence, and its level. Status: 1 January 2027. The [evidence chain](evidence-chain.md)
shows how these checks connect, from a datasheet's timing table to a verdict; this page lists them all.

Levels, as in the README's [claim ledger](../README.md#claim-ledger), plus one:

- **proved**: formal, for every input within the stated assumptions (unbounded unless the row says
  bounded);
- **checked**: a deterministic comparison that is neither a proof of behaviour nor a simulation: a
  structural netlist check, a hash or byte comparison, a generated file compared with its source, a
  sign-off tool's report;
- **tested**: simulation or gate-level simulation, with the results compared against an independent
  reference;
- **modelled**: checked on the reference model or on recorded data, not on the chip's RTL.

"Latest evidence" is a CI run on `integration` or `main` where one exists, and the commit it ran on.
Where the files a check reads have not changed since that run, the row says so. Local runs are named as
such, with their date.

## Proofs

| What is checked | Scope, and what it does not cover | How to rerun | Latest evidence | Level |
| --- | --- | --- | --- | --- |
| `formal/interval.sby`: every interval kind at the chip's sizes (16-bit timestamps, 4 channels, u = 2). `e4_1`..`e4_8`, `e8_1`..`e8_8`: pins to snapshot entry, one task per layer, at 4 and 8 ticks per cycle; `all4`: all layers at once, as a cross-check; `pair4`, `pair8`: two entries to a right PASS / VIOLATION; `path`: snapshot entry through `tsget` and `judge` to the verdict block in `src/engine.v`; `v_bmc`: the verdicts against the true edges from reset, bounded (76 ticks, a smaller model); covers `pair_cover`, `path_cover`, `v_cover` | The three steps are joined on paper ([`verdict.md`](verdict.md#every-interval-kind-at-16-bits)), not in one model. Assumed: levels of at least 4 cycles plus the capture window on judged and trigger pins, no skew between them, the clock the program was assembled for, a metastable sample settling within one cycle (the analog behaviour of the synchronizer is not modelled). Not covered: whether a program picks the right edges for its rule | `cd formal && sby -f interval.sby` (about 50 minutes) | CI `verdict`, job `intervals`, run 51928981259 on `d2b85b3` (26 December); `src/` and `formal/` unchanged since | proved |
| Negative controls of `interval.sby`: `pair_u1`, `v_u1` (u = 1), `pair_young`, `pair_seen`, `pair_jexact`, `v_ord`, `v_last`, `v_glitch`, and the RTL mutants `v_early`, `v_fall`, `path_tnow`, `path_last` | Each removes one thing the proof needs and must fail; the workflow checks that every task is in the pass list or the fail list | as above | as above | proved (each fails as it must) |
| `formal/verdict.sby`, the first proof: `prove4`, `prove8` (rise to rise through the snapshot, and a high pulse, 6-bit timestamps), `sharp4`, `sharp8` (the sharper rule), `bmc4` (bounded cross-check), `comb` (the verdict block alone: two-sided rounded bounds, sound for any measurement within 2 cycles), `m4`, `m8` (idle-safe judging, ISA v1 M); covers `cover4`, `comb_cover`, `m4c` | 6-bit timestamps in the sequential tasks; the 16-bit proof is `interval.sby` | `cd formal && sby -f verdict.sby` (about 20 minutes with `-j 3`) | CI `verdict`, job `formal`, run 51928981259 on `d2b85b3`; unchanged since | proved |
| Negative controls of `verdict.sby`: `u1` (u = 1; counterexample kept in [`results/verdict_u1_counterexample.md`](results/verdict_u1_counterexample.md)), `glitch` (levels of one tick), `comb_u1`, `comb_onesided`, `m_young`, `m_mux`, `m_jexact` | must fail | as above | as above | proved (each fails as it must) |
| `formal/edge_ts.sby`: `prove`, `prove8` (edge timestamps have the stated latency, at 4 and 8 ticks per cycle), `cover`; control `mutant` (falls stamped one cycle late, must fail) | `src/edge_ts.v` alone, with a sub-cycle model of the outside world | `cd formal && sby -f edge_ts.sby` | CI `edge_ts` run 50905325105 on `609cd9f`, the frozen RTL (21 December, branch `status-register`). The latest on `main`, 48512448535 (10 December), predates a change to `src/edge_ts.v` | proved |
| `formal/engine.sby`: `prove` (both engines, every input free, any program: one cycle per instruction, deadlines, pins change one cycle after `set` and only if owned, image writes only while halted, the RUN check, the judge path, ISA v1 M tags), `snap` (the snapshot queue alone: each capture is the timestamp state of the right cycle, poison and RESYNC), covers `cover`, `snap_cover`; controls `snap_early`, `tie_timeout` (must fail) | Whole-cycle resolution; the Player at 160 words in the proof (the chip has 512: a 512-word engine cannot reach PC_FAULT); an engine of 112 words is not proved since SRAM step 2 | `cd formal && sby -f engine.sby` | CI `engine`, job `formal`, run 53139205645 on `cadefc8` (1 January 2027) | proved |
| `formal/host_port.sby`: `prove` (the host's read of the `missed` flags changes nothing; selectors 0-2 keep their one clear each), `cover`; control `q3_clears` (must fail) | `src/host_port.v` alone | `cd formal && sby -f host_port.sby` | CI `engine`, job `formal`, run 53139205645 | proved |
| `formal/isolation.sby`: `prove`, `memory`, `reset`, `cover`, `boundary`: two copies of the engine system with the same Player commands and inputs; any two passive Referee programs leave the Player's pins, enables and state equal on every clock; five planted couplings must fail (`isolation_mutants.sh`) | Digital RTL only; holds when global configuration is written only while both engines are halted ([`results/isolation.md`](results/isolation.md)) | `cd formal && sby -f isolation.sby prove memory reset cover boundary && bash isolation_mutants.sh` | CI `engine`, job `formal`, run 53139205645 | proved |
| `formal/uart.sby`: `tx_prove` (the transmitter's frame contract), `loopback` (TX to RX, bounded: every byte arrives in order), covers `tx_cover`, `lb_cover`; control `tx_mutant` (must fail) | Small cycles-per-bit values; `loopback` is bounded | `cd formal && sby -f uart.sby` | CI `uart` run 48512454336 on `main` (10 December); the UART files unchanged since | proved (`loopback`: bounded) |
| `formal/seq.sby`: `prove`, `cover`; control `mutant` | The v0 sequencer, `src/seq.v`: still in `src/`, not instantiated in the chip | `cd formal && sby -f seq.sby` | CI `seq` run 48512460130 on `main` (10 December); unchanged since | proved (not part of the chip) |
| The Hardcaml twin (`hardcaml/`): `src/verdict.v` equals its twin for every input (miter and SAT), at the chip's sizes and the four the proofs use; `src/edge_ts.v` equals its twin from reset in every cycle (`sat -tempinduct`, and `equiv_induct`); a guard on the instance sizes; three mutant twins must be caught | Equivalence at RTL; the twin is a second description, not a second proof of soundness | `hardcaml/equiv/run.sh` (about 4 minutes; needs only Yosys) | CI `hardcaml` run 51928981289 on `d2b85b3`; unchanged since | proved |
| The hardened netlist equals the RTL (`formal/netlist_eq/`), steps below | The digital behaviour from reset, on every output pin and every pin of the two SRAM macros, with the same read data given to both designs. It does not prove the physical memory cells (the SRAM macros are black boxes), start-up without reset, analog behaviour of the clock-domain crossings (synchronizers, metastability), timing, or the GDS. The storage without a reset starts at 0 in both designs | `formal/netlist_eq/from_run.sh 51928981314`, or in CI `gh workflow run netlist_eq.yaml --ref main -f run_id=51928981314` (about 15 minutes) | CI `netlist_eq` run 53119703855 on `main` at `9c79828` (1 January 2027), on build B's own artifact; earlier, on our machine, 27 December | proved (logic, from reset) |
| The guard band's arithmetic, in Lean 4.24.0 (`formal/lean/`): `soundness`, `compiledSound`, `compiledOneSided`, `crossing`; the proofs replayed in the kernel, with an axiom audit | Premises: the measured interval strictly within 2 cycles of the pads' interval (one common clock-rate error applied), each edge's offset inside its declared range, skew and clock error within their declared bounds. Not proved: that the declared ranges hold a real edge's offset (an open lemma), the bus envelope, the choice of edges, cycle-to-cycle jitter ([`formal/lean/`](../formal/lean/README.md#where-the-proof-stops)) | `bash formal/lean/check.sh` | run on our machine, 31 December 2026. The `lean` workflow has not run on GitHub | proved (under the premises) |
| The Lean catalog check, same command: for each of the 285 bounds of the 35 contracts (91 of them for conditions), an independent Python reader compares the image's two packed words with the bound it recomputes from the contract, and the Lean kernel checks that the low end and width are what `compileBound` gives; 855 altered words (285 min/max flips, 570 ends moved inward by 1/16 cycle) must each be rejected; each declared offset range is checked against the ideal offsets with exact rational arithmetic. `check_bounds.py` samples 48 more bounds, refusals included | The 35 contracts at 60 MHz and 512 words; other contracts or clocks are only sampled | as above | as above | checked |

## The netlist equivalence, step by step

The `netlist_eq` workflow reports 11 steps. They are one equivalence proof, the checks that proof relies
on, and seven negative controls; not 11 independent proofs ([`formal/netlist_eq/`](../formal/netlist_eq/README.md)).
Before the steps, `from_run.sh` checks the artifact: its SHA-256 against the digest GitHub recorded,
and every tracked `src/` file and `info.yaml` (15 files) byte for byte against the checkout, with five
planted differences that must be reported.

| Step | What it is | Level |
| --- | --- | --- |
| `clocks` | Structural: every flip-flop of the netlist is clocked by `clk` with its asynchronous reset tied off, both SRAM macros are on `clk`, the flip-flop count matches the netlist's cells, no combinational loop (the proof below assumes one clock) | checked |
| `invariant` | On the netlist itself: the four state registers that synthesis re-encoded as one-hot are one-hot in every state reachable after reset | proved |
| `equivalent` | The equivalence: a miter of `src/` and the netlist (each cell as its liberty function), from reset, proved by ABC's register correspondence (`scorr`); the one-hot registers guarded | proved |
| `start` | The guarded and the unguarded netlist start in the same state, so the guarded netlist proved equal to the RTL behaves as the real one | checked |
| `control invariant` | A wrong grouping of the registers must not be provable | negative control |
| `control pins_swap`, `gate_type`, `sram_addr`, `delayed` | Four planted logic faults (two output pins swapped, one gate complemented, an SRAM address pin swapped with its enable, a fault that shows only in a later cycle); each must fail the proof, and a bounded search must find the cycle | negative controls |
| `control clock_pin`, `reset_pin` | Two planted structural faults (a flip-flop clocked by an input pin; its asynchronous reset wired to `rst_n`); the `clocks` step must report each | negative controls |

## Sign-off of the submitted layout

| What is checked | Scope, and what it does not cover | How to rerun | Latest evidence | Level |
| --- | --- | --- | --- | --- |
| Timing, DRC, LVS, antenna and precheck of build B (LibreLane 3.1.0, Tiny Tapeout's flow) | The flow's own reports. From `stats/metrics.csv` in the `tt_submission` artifact: setup slack +2.0986644 ns at `nom_slow_1p08V_125C`, hold slack +0.1345157 ns at `nom_fast_1p32V_m40C`, utilisation 57.0019%, 0 setup, hold, max-slew and max-cap violations, DRC, LVS and antenna 0, precheck passes. The project did not rerun static timing analysis or extract the layout independently. `design__power_grid_violation__count` is 12,346, counted before the step that connects the SRAM macros' supply pins ([write-up, section 11](writeup.md#11-limits-plainly)) | `gh workflow run gds.yaml --ref <branch>` (hours); or read `stats/metrics.csv` of run 51928981314's artifact | CI `gds` run 51928981314 (26-27 December); every hash in the [freeze record](freeze.md) | checked |
| Gate-level tests of the hardened netlist, from five power-up starts (all X, all 0, all 1, two random seeds), each in six parts, plus Tiny Tapeout's own `gl_test` | The netlist in simulation with its cells' Verilog models; not timing; none of them reads unwritten storage | CI `gds` workflow | run 51928981314: all 31 gate-level jobs pass (three parts after reruns for GitHub's 6-hour limit; [freeze record](freeze.md)) | tested |

## CI workflows

CI runs by hand or on pull requests into `main`, not on every push.

| Workflow | What it runs | Latest success on `integration` or `main` | Level of what it runs |
| --- | --- | --- | --- |
| `docs.yaml` | Tiny Tapeout's datasheet build from `docs/info.md` and `info.yaml` | 53139198742 on `cadefc8` (1 January 2027) | checked |
| `test.yaml` | the 60 chip tests (`cd test && make`) and the identical-observations test at a 1 fs timebase | 53139202152 on `cadefc8` (1 January 2027) | tested |
| `engine.yaml` | `isagen --check`; `pytest tools` (with sigrok required); `pytest engine` (the lockstep); the compiled contracts on the RTL in 16 shards; `engine.sby`, `host_port.sby`, `isolation.sby` with its planted couplings | 53139205645 on `cadefc8` (1 January 2027) | checked, tested, proved |
| `verdict.yaml` | `verdict.sby` and `interval.sby`, every task in a pass or fail list | 51928981259 on `d2b85b3` (26 December); files unchanged since | proved |
| `edge_ts.yaml` | `pytest edge_ts` (random sub-cycle edges against the true time) and `edge_ts.sby` | 48512448535 on `main` (10 December), before a change to `src/edge_ts.v`; on the frozen RTL `609cd9f`: 50905325105 (branch `status-register`) | tested, proved |
| `uart.yaml` | `pytest uart` at 16 and 347 cycles per bit, and `uart.sby` | 48512454336 on `main` (10 December); files unchanged since | tested, proved |
| `seq.yaml` | the v0 sequencer's assembler check, `pytest seq`, `seq.sby` | 48512460130 on `main` (10 December); files unchanged since | tested, proved (not part of the chip) |
| `hardcaml.yaml` | the twin's build and simulation tests, a check that the generated Verilog matches the committed copy, `hardcaml/equiv/run.sh` | 51928981289 on `d2b85b3` (26 December); files unchanged since | tested, checked, proved |
| `gds.yaml` | Tiny Tapeout's hardening, precheck, `gl_test`, and the gate-level tests from five power-up starts in six parts | 51928981314 (build B, 26-27 December) | checked, tested |
| `netlist_eq.yaml` | `formal/netlist_eq/from_run.sh` on one named gds run's artifact | 53119703855 on `main` at `9c79828` (1 January 2027) | proved, checked |
| `lean.yaml` | `bash formal/lean/check.sh` | none: not yet run on GitHub (it runs on pull requests into `main`, and cannot be dispatched until the file is on `main`); run on our machine on 31 December | proved, checked |
| `fpga.yaml` | Tiny Tapeout's template bitstream build for its ICE40 simulator board; switched off (`branches: none`) | never run | none |

## Test suites

| What is checked | Scope, and what it does not cover | How to rerun | Latest evidence | Level |
| --- | --- | --- | --- | --- |
| 60 chip tests through the pins (cocotb, Icarus): host commands, pin ownership, both engines, every protocol program, two tests with an independent oracle, the I2C Fast-mode referee's counters against oracle-checked model verdicts | The RTL at 512 / 512 words; the smaller variants run locally | `cd test && make` | CI `test` run 53139202152 on `cadefc8`; 60 of 60 also in run 53120068189 on `2914360` | tested |
| Identical samples, opposite truths: two SPI clock highs (241.667 and 258.333 ns) with identical samples get CAN'T TELL; controls at 150 and 350 ns get VIOLATION and PASS; every eighth-clock phase | Model and chip RTL; a 1 fs timebase | `cd test && make COCOTB_TEST_MODULES=test_identical_observations COCOTB_HDL_TIMEPRECISION=1fs SIM_BUILD=sim_build/fs`; `python3 -m pytest -q test/tools/test_identical_observations.py` | CI `test` run 53139202152 | tested |
| Engine lockstep: the RTL against the reference model, cycle by cycle, on random programs and the firmware, at the 512-word size (smaller sizes locally) | A bug shared by the model and the RTL is not found here (the oracles below are for that) | `cd test && pytest engine -q` | CI `engine` run 53139205645 | tested |
| Compiled contracts on the RTL in lockstep, with the physical-bus oracle checking every verdict and every certain answer held at least five times | The 35 contracts' programs | `cd test && CONTRACT_SHARD=k/16 COCOTB_TEST_FILTER=lockstep_compiled_contracts_against_the_physical_oracle pytest engine -v`, k = 0..15 | CI `engine` run 53139205645, 16 of 16 shards | tested |
| Tool and unit tests (`pytest tools`, about 1,290): assembler and page layout, ISA tables, host tool, health, contract compiler, envelope, experiments, held-out kit, protocol pairs | The tools on the reference model; protocol tests need sigrok | `cd test && pytest tools -q` | CI `engine`, job `toolchain`, run 53139205645 | tested |
| `isagen --check`: the RTL constants, the assembler and model tables and the docs' instruction table are generated from `isa.yaml` | A stale generated file | `python3 tools/isagen.py --check` | CI `engine` run 53139205645 | checked |
| Reset reaches every program-counter flip-flop on synthesized gates (`test_pc_reset.py`) | One structural property of a local synthesis | part of `pytest tools` | CI `engine` run 53139205645 | checked |
| Unit tests of the edge-timestamp unit, the UART and the v0 sequencer | Those modules alone | `cd test && pytest edge_ts uart seq -q` | CI `edge_ts`, `uart`, `seq` (above) | tested |
| The accuracy sweep: one interval swept across its limit, the Referee against three two-valued counters | The reference model; the counts depend on the swept range | `python3 tools/sweep.py` (about 7 minutes) | 0 wrong of 100,400 (17 December); `test_sweep.py` in `pytest tools` | modelled |
| Recordings of real buses: no verdict says more than the recording | Seven public I2C and UART recordings, three of them in the repository; the reference model, no chip | `python3 -m pytest -q test/tools/test_capture.py` | 0 of 14,960 PASS contradicted (17 December); part of `pytest tools` | modelled |
| The guard-band brute force on simulated linear and RC waveforms, with negative controls | The reference model; does not use the assembler's formulas | `python3 -m pytest spike/tests/test_v1_core.py -q -k guard` | 0 wrong in 12,000 trials; locally, at the ISA v1.0 tag (1 December 2026) | modelled |
| The stateless I2C Fast-mode referee's strict fuzz: each verdict mapped back to its two waveform edges | The reference model | `python3 spike/tests/test_ref_i2c_strict.py 1200` | 0 failing in 292,824 verdicts; locally, at the ISA v1.0 tag | modelled |
| The Hardcaml twin's simulation tests: random verdicts against the rule in plain OCaml | The twin | `cd hardcaml && dune runtest` | CI `hardcaml` run 51928981289 | tested |

## Independent oracles and decoders

| What is checked | Scope, and what it does not cover | How to rerun | Latest evidence | Level |
| --- | --- | --- | --- | --- |
| The spike's oracle, which reads only the waveform, checks every verdict of the ISA v1 referees (I2C Fast-mode, SPI, UART) on the RTL | Written in this project, so it can share a misreading of a specification | `cd test && pytest engine -q` | CI `engine` run 53139205645; 10 December: 2,372 verdicts, the 1,662 that claim something each right | tested |
| The physical-bus oracle, written from a rule's definition with real edge shapes, checks the contract compiler's programs and their certificates | The same caveat | `python3 -m pytest -q test/tools/test_contract.py` | part of `pytest tools`, run 53139205645; 17 December: 0 wrong of 55,810 verdicts on 566 random contracts | tested |
| sigrok's decoders, or decoders and device models written in the tests from the specification, read what each protocol program sends | Some decoders were written by us; partial roles are labelled in [`protocols.md`](protocols.md) | `cd test && python3 -m pytest -q tools/test_proto_*.py` | part of `pytest tools`, run 53139205645 | tested |
| An independent UART receiver and sigrok read the stop-bit experiment's bytes | One UART transmission, sent three times | `python3 tools/experiment_stop_bit.py` | part of `pytest tools` | tested |

## Negative controls

Every proof above has tasks that must fail, and the workflows check that they do. The other checks have
their own:

| Check | Its negative controls |
| --- | --- |
| Netlist equivalence | a wrong invariant, four planted logic faults, two planted structural faults (above) |
| `from_run.sh` provenance | five planted differences: one byte of `info.yaml`, `src/config.json`, `src/pdn_cfg.tcl` and `src/project.v`, and an extra file |
| Lean | 855 altered packed words must be rejected; `Referee/Examples.lean` shows false verdicts when a premise is weakened (no skew term, no clock error, a floor for a ceiling, a closed timestamp bound) |
| Hardcaml equivalence | three mutant twins must be caught |
| Isolation | five planted couplings must fail |
| Guard brute force | the guard set to zero, the skew term dropped, the clock-error terms dropped, the old 30-70% threshold assumption: each must give wrong verdicts |
| Referee programs | programs without their order test, SCL one cycle late at the pins, and an RTL mutant must be caught by the oracle ([README claim ledger](../README.md#claim-ledger)) |
| Contract compiler | `test_the_oracle_catches_a_program_that_cuts_a_corner`: a safeguard removed from the generated program must make the oracle report wrong verdicts |
| Held-out kit | forged signatures (one with a small-order part added), forged randomness and keys, edited or unlisted files must each be refused |
