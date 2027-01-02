# The evidence chain: from a datasheet's timing table to a verdict

This page follows one timing rule from the table in a datasheet to a verdict on a real bus, link by
link. For each link it says what is claimed, at what level, which evidence supports it, the command or
CI run that checks it again, and what is not covered. Status: 1 January 2027. The
[traceability matrix](verification.md) traces each requirement to its evidence, gaps and exclusions.

The levels are the ones in the README's [claim ledger](../README.md#claim-ledger): **proved** (formal,
unbounded unless stated), **tested** (simulation, gate-level simulation or sign-off of the hardened
chip, checked end to end), **component evidence only** (each part checked, the whole not tested
against the truth), **modelled** (specified and checked on the reference model, not in the RTL), **not
done** (no evidence yet). **Assumed** marks a premise that no check covers.

## The chain

```
 datasheet timing table        e.g. NXP UM10204's I2C Fast-mode table
        |  1  written by hand
        v
 contract                      contracts/*.yaml: rules, lines, the bus declaration
        |  2  tools/contract.py                     <-- A  guard band and bus envelope
        v
 Referee program + certificate
        |  3  assembler (spike/asm_v1.py)
        v
 image                         program words, packed bound words, CRC
        |  4  host UART load; RUN checks the CRC and the pin claims
        v
 RTL (src/)                    timestamps, snapshot, verdict block, engines
        |                                           <-- B  Player firmware
        |                                           <-- C  independent decoders and oracles
        |  5  synthesis, place and route (LibreLane)
        v
 hardened netlist              the gate-level netlist in the tt_submission artifact
        |  6  layout
        v
 layout / GDS                  build B, run 51928981314
        |  7  fabrication: not yet
        v
 chip on a real bus                                 <-- D  recordings of real buses (model)
                                                    <-- E  FPGA board
                                                    <-- F  held-out round
```

## The main links

| # | Link | What is claimed | Level | Evidence, and how to check it again | Gaps |
| --- | --- | --- | --- | --- | --- |
| 1 | Datasheet table to contract | Each rule of a contract is the datasheet's rule: the two edges, the level each is read at, the limit, the conditions | not done (no machine check; each contract is written by hand from its datasheet) | Each of the 35 contracts names its source in a `source:` line. Read the contract next to it; `python3 tools/contract.py contracts/<name>.yaml` prints what the compiler understood | No machine check. A misread limit, or an edge read at the wrong level, passes every later link. The level each I2C interval is measured between is our reading of UM10204's timing figure, still to be confirmed rule by rule ([write-up, section 11](writeup.md#11-limits-plainly)) |
| 2 | Contract to Referee program and certificate | The generated program gives no wrong verdict on a bus as declared, and gives every answer the certificate calls certain. The certificate names every rule the chip cannot judge, with the reason | tested (reference model; RTL in lockstep). The arithmetic of each bound: proved (link A) | `python3 -m pytest -q test/tools/test_contract.py`: an oracle written from the rule's definition, on a bus with real edge shapes; 0 wrong of 55,810 verdicts on 566 random contracts (17 December). The RTL in lockstep, in 16 CI shards: `cd test && CONTRACT_SHARD=0/16 COCOTB_TEST_FILTER=lockstep_compiled_contracts_against_the_physical_oracle pytest engine -v` (shards 0 to 15; CI `engine`, run 53139205645 on `cadefc8`). What each contract promises: `python3 tools/envelope.py contracts/<name>.yaml` ([`results/envelope.md`](results/envelope.md)) | That the program picks the right pair of edges for the rule is tested, not proved. Rules that need protocol state, a clock period (one timestamp per line and direction) or an interval over 273 µs cannot be expressed or are refused ([`contracts.md`](contracts.md)) |
| 3 | Program to image | The image holds the program, and each bound word is the guard band rounded outward and packed (a signed 20-bit lower end in sixteenths of a cycle, a 10-bit width). The ISA tables of the RTL, assembler and model come from one file | the rounding and 20-bit / 10-bit fields of the 35 contracts' bounds at 60 MHz: proved (Lean); the packed words against those fields: checked. The rest: tested | `bash formal/lean/check.sh`: for every bound of the 35 contracts (285, 91 of them for conditions) an independent reader checks the packed words against the bound recomputed from the contract and the declared offset ranges, and the Lean kernel checks that its low end and width are what the proved `compileBound` gives; each of 855 altered words (285 min/max flips, 570 ends moved inward by 1/16 cycle) is rejected (run on our machine on 31 December; the `lean` workflow has not run on GitHub yet). `python3 tools/isagen.py --check`; `cd test && pytest tools/test_pages.py tools/test_isa.py -q` (pages, inserted jumps, `.exact`) | For contracts outside `contracts/`, or at another clock, the packed words are not checked against the proof; `formal/lean/check_bounds.py` samples 48 other bounds at 60 MHz, refusals included. The assembler's floating-point edge offsets are checked, not proved ([`formal/lean/`](../formal/lean/README.md#where-the-proof-stops)) |
| 4 | Image to verdict on the RTL | A PASS or VIOLATION is never wrong about the time between the moments the pads switched, for any two edges of a snapshot and for a level judged against `tnow`, at 16 bits, u = 2 cycles. Edge timestamps have the stated latency. The engine keeps its cycle timing contract. A passive Referee cannot change the Player. RUN refuses an image whose CRC or pin claims fail. The RTL matches the reference model cycle for cycle | proved (verdict, timestamps, engine properties, isolation; the Hardcaml twins' equivalence). Tested (lockstep, chip tests) | `cd formal && sby -f interval.sby` (about 50 minutes), `sby -f engine.sby`, `sby -f edge_ts.sby`, `sby -f isolation.sby prove memory reset cover boundary`; `hardcaml/equiv/run.sh`; `cd test && make`: 60 of 60 chip tests and the 1 fs test in CI run 53120068189 (1 January 2027, on `2914360`, the branch merged as `cadefc8`, with the same `src/` as `609cd9f`); `cd test && pytest tools engine seq uart edge_ts -q` (CI `engine` runs `tools` and `engine`: run 53139205645 on `cadefc8`; `seq`, `uart` and `edge_ts` have their own workflows) | The proof's three steps are joined on paper ([`verdict.md`](verdict.md#every-interval-kind-at-16-bits)). Assumed: every level on a judged or trigger pin lasts at least 4 cycles plus the capture window, no skew between those pins, the chip runs at the clock the program was assembled for, a metastable sample settles within one cycle. `tnow`'s verdicts are proved on the RTL (`interval.sby` layer 8 and `path`); the reference model's T3 is tested |
| 5 | RTL to hardened netlist | The netlist gives the same value as the RTL on every output pin and every pin of the two SRAM macros, in every cycle after reset, for every input sequence (the storage without a reset starting at 0) | proved (logic, from reset). Gate level: tested | CI `netlist_eq`, run 53119703855 (1 January 2027), on build B's own artifact: its SHA-256 equals GitHub's digest, all 15 frozen input files (every tracked `src/` file and `info.yaml`) are in it with the same bytes, and all 11 steps pass (one equivalence proof, the one-hot invariant and start-state check it relies on, a structural clock and reset check, and seven negative controls; not 11 independent proofs). Again: `gh workflow run netlist_eq.yaml --ref main -f run_id=51928981314`, or `formal/netlist_eq/from_run.sh 51928981314` on a machine with Yosys 0.70+16 and an authenticated `gh` (GitHub keeps the artifact until 26-27 March 2027; about 15 minutes, 1.5 GB). Gate-level tests from five power-up starts: run 51928981314 | Not timing (that is link 6). Not the cycles before reset, the SRAM macros' contents (a black box), or a host read of unwritten bounds or claims when that storage powers up with other values than 0 ([limits](../formal/netlist_eq/README.md#what-it-does-not-cover)) |
| 6 | Netlist to layout and GDS | The layout is the netlist and meets 60 MHz: at least +1 ns of setup slack at the slow corner, no hold violation at the fast corner; DRC, LVS, antenna and precheck clean | tested (sign-off tools) | CI `gds`, run 51928981314, LibreLane 3.1.0: setup +2.0987 ns (`nom_slow_1p08V_125C`), hold +0.13452 ns (`nom_fast_1p32V_m40C`), 0 setup / hold / max-slew / max-cap violations, DRC, LVS and antenna 0, 57.0% of the core, precheck passes. Figures from `stats/metrics.csv` in the artifact; every hash in the [freeze record](freeze.md) | Tool checks, not silicon. `design__power_grid_violation__count` is 12,346 because LibreLane counts it before our step that connects the SRAM macros' supply pins; the later checks on the finished layout pass ([write-up, section 11](writeup.md#11-limits-plainly)). The SRAM macro and its model are IHP's |
| 7 | Layout to a chip on a real bus | The chip judges a real bus as the RTL does | not done | No silicon yet | Everything physical: pads, thresholds, the clock on a demo board |

## The side links

| | Link | What is claimed | Level | Evidence, and how to check it again | Gaps |
| --- | --- | --- | --- | --- | --- |
| A | Guard band and bus envelope | On a bus within its declared envelope, the guard band makes a verdict about the pads' interval right about the specification's interval (I2C: between 30% and 70% of the supply): a slow bus gets more CAN'T TELL, not a wrong verdict | proved, for the arithmetic, under premises (Lean 4.24.0). Modelled (brute force). The envelope: assumed | `bash formal/lean/check.sh` ([`formal/lean/`](../formal/lean/README.md)): `soundness`, `compiledSound`, `compiledOneSided`, `crossing`; premises: the measured interval strictly within 2 cycles of the pads' interval with one clock-rate error applied, each edge's offset inside its declared range, skew and clock error within their declared bounds. On our machine (31 December): 35 contracts, 285 bounds, 855 altered words rejected, the proofs replayed in the kernel with an axiom audit. Brute force on simulated linear and RC waveforms: `python3 -m pytest spike/tests/test_v1_core.py -q -k guard`, 0 wrong in 12,000 trials, negative controls fail | That a real edge's offset lies in its declared range is an open lemma: for the 35 contracts it is checked with exact rational arithmetic, and the brute force tests it. The 2-cycle premise comes from link 4's proof, in that proof's own model; the two are not joined in one machine-checked model. Cycle-to-cycle jitter is outside the Lean model. A runt or a bounce outside the envelope can be misjudged with no flag; the short-level flag catches levels up to its threshold |
| B | Player firmware | Each of the 27 protocols' programs speaks its protocol, in the role listed, as an independent decoder or device model reads it, and its contract judges it | tested (reference model and chip RTL) | [`protocols.md`](protocols.md) (24 of the 27); `cd test && python3 -m pytest -q tools/test_proto_*.py`; the chip tests named `*_spoken_and_judged` in `cd test && make` (run 53120068189). UART, SPI and I2C: the claim ledger's rows for the ISA v1 referees, and `contracts/uart.yaml`, `spi.yaml`, `i2c_fast.yaml` | About half of the protocols only transmit or generate, and most of the rest take one role. Some decoders are sigrok's, others were written in the tests by us. None of the protocols in `protocols.md` has run on hardware; I2C ran once on the FPGA board, with no device on the bus (link E) |
| C | Independent decoders and oracles | A verdict is checked against a truth computed without the compiler or the reference model | tested | ISA v1 referees on the RTL, each verdict checked by the spike's oracle (10 December): 2,372 verdicts, the 1,662 that claim something each match the true interval, the other 710 flagged (`cd test && pytest engine -q`). Through the pins, 810 oracle-checked verdicts (`cd test && make`). Compiled contracts: the physical-bus oracle (link 2) | The oracles were written in this project, so a misreading of a specification can be shared with the code they check. A lockstep test cannot find a bug that the model shares with the RTL ([write-up, section 4](writeup.md#4-how-it-is-verified)) |
| D | Recordings of real buses | On public recordings of real I2C and UART parts, no verdict says more than the recording | modelled (the reference model on recorded samples; no chip) | [`captures.md`](captures.md); `python3 -m pytest -q test/tools/test_capture.py`: 0 of 14,960 PASS contradicted, seven recordings | Three of the seven recordings are in the repository. No SPI recording. A digital recording does not show how slow the edges were, and its sample period limits what can be claimed |
| E | FPGA board | The chip's RTL runs on an FPGA and judges a bus | component evidence only | 19 December: a PolarFire SoC Discovery Kit, built with Libero, images loaded and CRC-checked, both engines running, 10 PASS from the Referee on I2C the Player drove ([board notes](https://github.com/JSpectre20/referee/blob/fpga-polarfire/fpga/polarfire/README.md)) | That bitstream was built from commit `7cabaec`, not from the frozen RTL. No device on the bus, the pins not probed, no independent capture. Board experiments with an independent capture are in preparation |
| F | Held-out round | A Player program and a contract can be written, on the frozen chip, for protocols nobody prepared it for; every drawn protocol is reported, misses included | not done (the draw is pending) | The pool of 24 protocols was sealed on 11 December (tag `heldout-seal-2026-12-11`, [`heldout/README.md`](../heldout/README.md)). The draw is drand quicknet round 35434612, published at 00:00 UTC on 5 January 2027. The kit is `tools/heldout_kit.py`, the steps are in [`heldout-procedure.md`](heldout-procedure.md); its rehearsal: `cd test && pytest tools/test_heldout_kit.py tools/test_heldout_draw.py -q -rs` | No held-out results exist yet |

## Where the chain is weakest

- **Link 1** is done by hand. Nothing checks a contract against its datasheet.
- **The choice of edges** (links 2 and 4): the verdict on a pair of edges is proved; that a program
  picks the pair its rule is about is tested.
- **The physical offsets** (link A): the arithmetic is proved, but that a real edge stays within its
  declared range is checked for the 35 contracts and brute-forced, not proved in general, and the
  bus envelope is assumed.
- **Link 7 and side links E and F**: no silicon; the board run had no device on the bus and no
  independent capture; the held-out round has not run.
