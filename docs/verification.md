# Verification: requirements to evidence

This page is a traceability matrix. Each requirement the project claims gets a number (R1, R2, ...),
a precise statement with its premises, and then:

- the **evidence** and where to find its latest run;
- its **level**;
- the **assertions and checks** that encode it;
- the **mutations and negative controls** that show those checks can fail;
- its **coverage gaps**: parts of the requirement that nothing checks;
- its **exclusions**: what is deliberately out of scope.

After the requirements come a reverse table (evidence to requirements), a list of requirements with no
or weak evidence, the netlist-equivalence steps, the layout sign-off and the CI workflows. Status:
1 January 2027. The [evidence chain](evidence-chain.md) shows how the links connect, from a datasheet's
timing table to a verdict.

**Levels**, as in the README's [claim ledger](../README.md#claim-ledger), plus **checked** and **assumed**:

- **proved**: formal, for every input within the stated premises (unbounded unless the row says
  bounded);
- **checked**: a deterministic comparison that is neither a proof of behaviour nor a simulation (a
  structural netlist check, a hash or byte comparison, a generated file against its source, a sign-off
  tool's report);
- **tested**: simulation or gate-level simulation, with results compared against an independent
  reference;
- **modelled**: checked on the reference model or on recorded data, not on the chip's RTL;
- **not evidenced**: nothing yet.
- **assumed**: a premise that no check covers.

**Assertions** in the SymbiYosys proofs are unnamed immediate `assert` statements. They are cited by file,
with the number of non-comment `assert (` lines in that file. Tests are cited by function name. Every
name below exists in the repository. **Mutation results** are cited only where the mutant is in a file
and is run by a command or workflow named here. Where there is none, the row says "no mutation
testing".

**Latest runs** used below. Where a check's files have not changed since the run, the run still applies:

| Run | Workflow | Commit | Date |
| --- | --- | --- | --- |
| 53139205645 | `engine` | `cadefc8` | 1 January 2027 |
| 53139202152 | `test` | `cadefc8` | 1 January 2027 |
| 51928981259 | `verdict` | `d2b85b3` | 26 December; `src/` and the proof files `verdict.yaml` reads unchanged since |
| 51928981289 | `hardcaml` | `d2b85b3` | 26 December; unchanged since |
| 50905325105 | `edge_ts` | `609cd9f`, the frozen RTL | 21 December |
| 48512454336, 48512460130 | `uart`, `seq` | `main` | 10 December; files unchanged since |
| 51928981314 | `gds` | build B | 26-27 December |
| 53119703855 | `netlist_eq` | `main` at `9c79828` | 1 January 2027 |

## Requirements

### R1. A PASS or VIOLATION is never wrong about the pads' interval

**Requirement.** For any two edges a program reads from one snapshot, the verdict `judge` gives is right
about the time between the moments the chip's pads switched, for a true bound anywhere in the programmed
band, with u = 2 cycles. This holds for a rise, a fall or the last edge, on one pin or two, after any
trigger. The same holds for a level judged against `tnow`, on its long side. **Premises:** each level on
a judged or trigger pin lasts at least 4 cycles plus the capture window, also across a switch of a judge
channel's mux; no skew between those pins; the chip runs at the clock the program was assembled for; a
metastable sample settles within one cycle; no such pin changes, and no mux switches, in the first 6
cycles after reset.

- **Evidence:** `formal/interval.sby`: tasks `e4_1`..`e4_8`, `e8_1`..`e8_8`, `all4`, `pair4`, `pair8`,
  `path`, `v_bmc`, covers `pair_cover`, `path_cover`, `v_cover`. CI `verdict` run 51928981259.
- **Level:** proved (`v_bmc`: bounded).
- **Assertions:** `formal/interval_formal.sv` (74 layered checks, through its `CK` macro, and 5
  `assert`s), `formal/pair_comb.sv` (5), and the `INTERVAL_PATH` assertions in `src/engine.v`.
- **Mutations and controls:** all must fail.
  - `pair_u1` and `v_u1` (u = 1);
  - `pair_young`, `pair_seen`, `pair_jexact`, `v_ord`, `v_last`, `v_glitch`;
  - the RTL mutants `v_early` (snapshot one cycle early), `v_fall` (falls stamped one cycle late),
    `path_tnow` and `path_last`.

  The workflow requires every task to be in its pass list or its fail list.
- **Coverage gaps:** the three steps (pins to entry, entries to verdict, entry to verdict block) are
  joined on paper ([`verdict.md`](verdict.md#every-interval-kind-at-16-bits)), not in one model.
- **Exclusions:**
  - the specification's interval: R14 covers it, not this requirement;
  - the analog behaviour of the synchronizers;
  - metastability MTBF, which is not derived anywhere;
  - levels shorter than the premise (R8 flags them).

### R2. The verdict rule itself, on the first proof's sizes

**Requirement.** The verdict block, with bounds rounded outward, is sound for any measurement within
2 cycles of the truth, including the one-sided rule of ISA v1 M. With 6-bit timestamps, the
rise-to-rise and high-pulse verdicts through the snapshot are sound, and so is the sharper rule.

- **Evidence:** `formal/verdict.sby`: `prove4`, `prove8`, `sharp4`, `sharp8`, `comb`, `bmc4`, covers
  `cover4`, `comb_cover`. CI `verdict` run 51928981259.
- **Level:** proved. Also tested by brute force in `test_verdict_rule_is_sound_by_brute_force` and
  `test_bounds_two_sided_rounding` (`test/tools/test_isa.py`).
- **Assertions:** `formal/verdict_formal.sv` (48), `formal/verdict_comb.sv` (8).
- **Mutations and controls:** `u1` (counterexample kept in
  [`results/verdict_u1_counterexample.md`](results/verdict_u1_counterexample.md)), `glitch`, `comb_u1`
  and `comb_onesided`, all failing.
- **Coverage gaps:** the sequential tasks use 6-bit timestamps (R1 is the 16-bit proof).
- **Exclusions:** as R1.

### R3. Edge timestamps have the stated latency

**Requirement.** `src/edge_ts.v` stamps every rise and fall with the documented latency, within the
sub-cycle model of the outside world.

- **Evidence:**
  - `formal/edge_ts.sby`: `prove`, `prove8`, `cover`;
  - the cocotb unit tests in `test/edge_ts` (random sub-cycle edges against the true time);
  - the Hardcaml twin (R18).

  CI `edge_ts` run 50905325105 on the frozen RTL.
- **Level:** proved; tested.
- **Assertions:** `formal/edge_ts_formal.sv` (30).
- **Mutations and controls:** `mutant` (falls stamped one cycle late) fails.
- **Coverage gaps:** none known within the model.
- **Exclusions:** pad delay and its spread across pins (assumed equal, R1).

### R4. The engine keeps its cycle timing contract

**Requirement.** Every instruction takes one cycle, except the three waits. `WAITD` waits until the
later of the next cycle and the deadline. An event wins a tie with a timeout. A pin changes one cycle
after `set` or `sho`. The fetched word is the program memory's word at `pc`. The snapshot is the
timestamp state of the right cycle. **Premises:** the Referee at 512 words and the Player at 160 in the
proof.

- **Evidence:** `formal/engine.sby` `prove`, `cover`, `snap`, `snap_cover`; `lockstep_random_programs`
  and `lockstep_pages_512` (`test/engine/tb_engine.py`). CI `engine` run 53139205645.
- **Level:** proved; tested.
- **Assertions:** the `ifdef FORMAL` assertions in `src/engine.v` (182), `src/engine_sys.v` (32) and
  `src/snapshot.v` (42).
- **Mutations and controls:** `snap_early` (capture one cycle early) and `tie_timeout` (the timeout wins
  a tie) fail.
- **Coverage gaps:** a 112-word engine is not in the proof since SRAM step 2. The 512-word Player is
  proved as 160 words.
- **Exclusions:** the SRAM macro's own timing and contents (a model in `src/pmem.v` for the proof).

### R5. Pins and images are safe

**Requirement.**
- No pin is driven before the first successful RUN.
- A pin follows only its owner, and each pin has one owner.
- RUN refuses an image that fails its CRC or claims a pin it does not own.
- No image or configuration write happens while an engine runs.
- A new configuration releases every pin.
- HALT releases open-drain pins.

**Evidence:**
- `formal/engine.sby` `prove`;
- chip tests `no_pin_driven_before_first_run`, `load_readback_and_run_check`,
  `no_image_writes_around_run`, `pin_ownership_two_engines`, `a_new_config_releases_every_pin` and
  `a_passed_run_releases_open_drain_pins`;
- lockstep `no_writes_during_run_check`.

CI `engine` run 53139205645 and `test` run 53139202152.

- **Level:** proved; tested.
- **Assertions:** as R4, plus the chip tests' checks.
- **Mutations and controls:** no mutation testing beyond R4's controls.
- **Coverage gaps:** none known at RTL.
- **Exclusions:** pad electrical behaviour.

### R6. A lost event never makes a verdict wrong

**Requirement.**
- The snapshot queue holds two captures.
- A capture with no free slot sets LOST and poisons the referee, and every verdict is CAN'T TELL until
  the program states `resync` for the snapshot it last read.
- `rel` clears that read mark.

**Evidence:**
- `formal/engine.sby` `snap`, `snap_cover`;
- `lockstep_queue_poison_tags_and_pc_fault`;
- `test_a_lost_event_can_cost_the_verdict_before_it_but_never_make_it_wrong`
  (`test/tools/test_contract.py`).

CI `engine` run 53139205645.

- **Level:** proved; tested.
- **Assertions:** `src/snapshot.v` (42).
- **Mutations and controls:** `snap_early` fails.
- **Coverage gaps:** none known at RTL.
- **Exclusions:** none.

### R7. An old edge is used only as the idle-safe rule allows (ISA v1 M)

**Requirement.**
- A reporting `judge` uses an edge only if it was seen since RUN.
- An edge older than 273 µs gives only the one-sided answer.
- A flag `judge` on edges from before RUN gives only the order test.
- All of this holds also after a change of the judge-channel mux while halted.

**Evidence:**
- `formal/verdict.sby` `m4`, `m8`, cover `m4c`;
- lockstep `lockstep_m_old_young_and_pre_run`.

CI `verdict` run 51928981259 and `engine` run 53139205645.

- **Level:** proved; tested.
- **Assertions:** `formal/m_formal.sv` (85).
- **Mutations and controls:** `m_young`, `m_mux` and `m_jexact` fail.
- **Coverage gaps:** none known.
- **Exclusions:** intervals over 273 µs get no two-sided answer (by design).

### R8. The short-level, close-edge and `tnow` flags behave as specified

**Requirement.**
- A timestamp next to a level of SHORT cycles or less is flagged (F).
- Flag W marks a trigger with another channel's edge inside the declared window.
- `tnow` answers only on the long side, and only while its edge is the channel's latest (T).
- Two one-cycle relations hold:
  - P-W1: `waitp` sees an edge in the cycle the timestamp unit reports it;
  - P-W2: an edge reported in cycle k sets W before a branch in cycle k + 1.

**Evidence:**
- lockstep `lockstep_f_taint_old_young_and_open`, `lockstep_w_windows_before_after_and_queued` and
  `lockstep_t_tnow_long_side_liveness_and_live_stale`;
- the P-W1 assertions in `src/engine_sys.v` and the P-W2 assertions in `src/snapshot.v`;
- the soundness of a `tnow` verdict is in R1 (layer 8 of `interval.sby`).

- **Level:**
  - P-W1, P-W2 and the soundness of `tnow`: proved;
  - the flags' behaviour against the specification: tested.
- **Assertions:** as R4.
- **Mutations and controls:** `path_tnow` fails (R1). On the reference model,
  `test_f3_negative_control_short_5_gives_the_wrong_violation`, `test_f5_negative_control_no_windows_no_w`
  and `test_review5_runt_negative_control_the_fixed_5_cycle_taint` (`spike/tests`, run locally) fail as
  they must; there is no mutation testing of F and W on the RTL.
- **Coverage gaps:** that F's threshold and W's windows equal what the specification needs rests on the
  assembler's derivation and the lockstep against the model.
- **Exclusions:** a pulse that falls between two samples is seen by nothing.

### R9. The host can read counters, verdicts and the `missed` flags without disturbing the chip

**Requirement.**
- The PASS, VIOLATION, CAN'T TELL and poisoned counters are kept for all 16 bounds.
- The G pin pulses on every non-PASS verdict.
- Reading the `missed` flags (status selector 3) clears nothing and changes nothing.

**Evidence:**
- `formal/host_port.sby` `prove`, `cover`;
- lockstep `lockstep_stats_16_bounds_and_g_pulse` and `lockstep_missed_flags_around_a_run`;
- chip tests `stats_slot15_through_the_host`, `missed_flags_through_the_pins` and
  `missed_flags_across_run_and_halt`;
- `test/tools/test_missed_at_run.py`.

CI `engine` run 53139205645 and `test` run 53139202152.

- **Level:** proved (the `missed` read; each counter changes only on its own bound's verdict of its kind;
  the G pulse, in `engine.sby` `prove`); tested (the counts end to end).
- **Assertions:** `src/host_port.v` (11).
- **Mutations and controls:** `q3_clears` (the read also clears overrun) fails.
- **Coverage gaps:** that the counts equal the verdicts over a whole run is tested, not proved.
- **Exclusions:** none.

### R10. The host protocol works as documented

**Requirement.** The commands in [`info.md`](info.md) work as documented:
- identify and baud change;
- load and readback, banks and the CRC read;
- RUN and HALT;
- status, stats and FIFO reads.

Bad commands get a NAK whose data byte is the command byte. A partial packet is resynchronised. The
UART frames are right. **Premises:** the demo board's clock is the one the host assumes.

**Evidence:**
- chip tests `power_up_baud_matches_clock`, `identify_and_fast_baud`, `load_readback_and_run_check`,
  `rejects_bad_commands`, `resync_after_partial_packet` and `bank_command_and_pages`;
- `test/tools/test_host.py`;
- `formal/uart.sby` `tx_prove`, `loopback`, covers;
- the tests in `test/uart`.

CI `test` run 53139202152, `engine` run 53139205645 and `uart` run 48512454336.

- **Level:** tested; the UART transmitter proved, the loopback bounded.
- **Assertions:** `src/uart_tx.v` (13), `formal/uart_loopback.sv` (4).
- **Mutations and controls:** `tx_mutant` (stop bit one cycle short) fails.
- **Coverage gaps:** the command decoder as a whole is not proved.
- **Exclusions:** the demo board's USB-UART bridge.

### R11. The RTL matches the reference model, cycle for cycle

**Requirement.** On random programs and on the firmware, the engine RTL and `tools/refmodel.py` agree
in every cycle, at 512 / 512 words (and at smaller sizes locally).

- **Evidence:**
  - `lockstep_random_programs`, `lockstep_firmware`, `lockstep_player_alongside_referee`,
    `lockstep_shift_and_crc_random_programs` and `lockstep_back_to_back_judges`;
  - `python3 tools/isagen.py --check`: the RTL constants, the assembler and model tables come from
    `isa.yaml`.

  CI `engine` run 53139205645.
- **Level:** tested; `isagen --check`: checked.
- **Assertions:** the lockstep comparison of every register the test names, every cycle.
- **Mutations and controls:** no mutation testing of the lockstep itself. R12's oracles exist because
  the lockstep cannot see a bug the model shares.
- **Coverage gaps:** a bug shared by the model and the RTL.
- **Exclusions:** none.

### R12. A referee program judges the right pair of edges for its rule

**Requirement.** The ISA v1 referees judge the right edges: I2C Fast-mode (eight of its nine rules),
SPI (six rules and CS low too long) and UART (bit times and a line stuck low). So does the I2C setup
referee. On the declared bus, every verdict is about the edges the rule names.

**Evidence:**
- lockstep `lockstep_referee_i2c_fm_against_the_oracle`, `lockstep_referee_spi_against_the_oracle`,
  `lockstep_referee_uart_against_the_oracle` and `lockstep_i2c_setup_referee`;
- chip tests `referee_oracle`, `referee_i2c_fast_mode_through_the_pins` and
  `referee_judges_player_i2c`;
- the spike's strict fuzz `spike/tests/test_ref_i2c_strict.py` (0 failing in 292,824 verdicts, at the
  ISA v1.0 tag).

CI `engine` run 53139205645 and `test` run 53139202152.

- **Level:** tested (RTL); modelled (the strict fuzz). Not proved.
- **Assertions:** the oracle's comparison of each verdict with the true interval.
- **Mutations and controls:** the spike's negative controls, in `spike/tests`:
  - `test_ref_i2c.py`: `test_negative_control_thd_dat_without_j_judges_low_periods_with_no_data_change`
    and `test_negative_control_j_flags_read_one_instruction_too_early`;
  - `test_ref_spi.py`: `test_negative_control_without_flag_a` and
    `test_negative_control_without_the_level_qualified_trigger`;
  - `test_ref_uart.py`: `test_negative_control_without_j_judges_runs_of_two_bits_as_one`;
  - `test_ref_i2c_strict.py`: `test_negative_controls_the_scl_falls_stateless_choice_is_needed`.

  Four mutants run once on the RTL (10 December, README claim ledger) were not kept as tests.
- **Coverage gaps:** no proof of any program's choice of edges; rules outside the three referees.
- **Exclusions:** tVD;DAT (not judged); SPI above about 2.1 MHz SCK.

### R13. A compiled contract keeps its certificate

**Requirement.** The program that `tools/contract.py` makes from a contract gives no wrong verdict on a
bus within its declaration. It gives every answer the certificate calls certain. It keeps the speed the
certificate states. Every rule it cannot judge is named with the reason.

**Evidence:**
- `test/tools/test_contract.py`:
  - `test_no_verdict_is_wrong_and_every_promise_is_kept`;
  - `test_random_contracts_are_never_wrong_and_keep_their_promises` (17 December: 0 wrong of 55,810
    verdicts on 566 random contracts);
  - `test_the_speed_promise`;
  - `test_an_interval_from_an_edge_to_itself_is_refused`;
  - `test_a_pulse_one_sample_long_silences_the_line_and_is_never_misjudged`.
- `test/tools/test_envelope.py`: `test_physical_oracle`, `test_burst_and_recovery`,
  `test_refusals_do_not_turn_into_uncertainty`.
- On the RTL: `lockstep_compiled_contracts_against_the_physical_oracle`, in 16 shards.

CI `engine` run 53139205645, all 16 shards.

- **Level:** tested (RTL in lockstep, model); the envelope: modelled.
- **Assertions:** the physical-bus oracle's checks; the one-to-one matching of promises to verdicts.
- **Mutations and controls:**
  - `test_the_oracle_catches_a_program_that_cuts_a_corner` (no W check, no condition, no guard: each
    must give wrong verdicts);
  - `test_the_declaration_matters`;
  - `test_usb_deleting_all_reusable_results_exposes_35_missing_promises`;
  - `test_a_later_usb_pass_cannot_also_pay_for_a_missing_one`.
- **Coverage gaps:** no proof of the generated template's choice of edges; rules that need state or a
  clock period cannot be expressed.
- **Exclusions:** intervals over 273 µs.

### R14. The guard band makes a pads' verdict right about the specification's interval

**Requirement.** On a bus within its declared envelope, a PASS or VIOLATION is right about the interval
between the specification's reference levels (I2C: 30% and 70% of the supply). The envelope is:
- monotonic edges within the declared rise and fall times;
- levels that reach VIL and VIH;
- pad thresholds within the declared `vil`..`vih`;
- skew and clock error within their declared bounds.

**Premises:** the measurement is strictly within 2 cycles of the pads' interval, with one common
clock-rate error (R1); each edge's offset is inside its declared range.

**Evidence:**
- Lean 4.24.0, `formal/lean/`: `soundness`, `compiledSound`, `compiledOneSided`, `crossing`;
- for the catalog, `bash formal/lean/check.sh`: an independent reader compares each of the 285 bounds'
  packed words with a recomputed bound, the Lean kernel checks the low end and width against
  `compileBound`, and the declared offset ranges are checked with exact rational arithmetic. Run on our
  machine, 31 December 2026; the `lean` workflow has not run on GitHub.
- the brute force `test_guarded_verdict_is_sound_by_brute_force` and
  `test_guard_derived_from_the_bus_declaration_is_sound` (`spike/tests/test_v1_core.py`; 0 wrong in
  12,000 trials);
- `test_bounds_guard_band_isa_v1_d` (`test/tools/test_isa.py`).

- **Level:**
  - proved: the arithmetic, under the premises;
  - checked: the catalog's packed words;
  - modelled: the brute force;
  - assumed: the envelope.
- **Assertions:** the Lean theorems; `Referee.lean` prints their axioms, and `check.sh` audits them.
- **Mutations and controls:**
  - 855 altered packed words (285 min/max flips, 570 ends moved inward) each rejected;
  - `formal/lean/Referee/Examples.lean`: false verdicts when the skew term, the clock error or the ceiling is
    dropped, or the timestamp bound is closed;
  - `test_negative_control_guard_zero_on_the_same_buses_is_unsound` and
    `test_negative_controls_each_guard_term_is_needed`.
- **Coverage gaps:**
  - the open lemma that a declared range holds a real edge's offset, for arbitrary declarations;
  - contracts outside `contracts/`, or other clocks (only 48 sampled bounds);
  - the assembler's floating-point offsets;
  - R1 and this requirement are not joined in one machine-checked model.
- **Exclusions:**
  - runts and bounces outside the envelope (misjudged with no flag);
  - cycle-to-cycle jitter;
  - the pad's analog threshold behaviour.

### R15. The Player speaks each protocol as an independent reader accepts it

**Requirement.** Each of the 27 protocols' programs, in the role and direction listed in
[`protocols.md`](protocols.md), produces traffic that sigrok's decoder, or a decoder or device model
written from the specification, reads as intended. Its contract judges that traffic.

**Evidence:**
- `test/tools/test_proto_*.py` and `test/tools/test_can_rx.py`;
- the chip tests `*_spoken_and_judged` (24 of them), `can_received_and_judged` and
  `dynamixel_reply_rule_cases`;
- for UART, SPI and I2C: `engine_uart_tx`, `engine_uart_rx`, `spi_controller_modes`,
  `i2c_controller`, `i2c_controller_clock_stretching` and `i2c_controller_slow_host_and_stuck_clock`.

CI `engine` run 53139205645 and `test` run 53139202152.

- **Level:** tested (model and RTL).
- **Assertions:** the decoders' readings compared with the intended bytes and frames.
- **Mutations and controls:** planted timing faults in the pair tests, for example `test_timing_mutants`
  in the DShot, ARINC 429, J1850 VPW, IrDA SIR, FlexRay, DYNAMIXEL, VGA sync, MIDI and DMX512 tests,
  `test_timing_controls` (Modbus) and `test_bad_controller` (SMBus);
  `test_checksum_mutant_is_caught_by_the_decoder_not_the_referee` (DShot).
- **Coverage gaps:**
  - partial roles;
  - some decoders were written by us;
  - no protocol has run on hardware, except one I2C run on the FPGA board with no device (R24).
- **Exclusions:** analog line levels (RS-485, ARINC rails, IrDA optics).

### R16. The Player's CRC / parity unit and full-duplex shifting are right

**Requirement.**
- CRC-15, three CRC-16s, CRC-5, CRC-8 and parity equal a polynomial division.
- UART 8E1 works both ways.
- The SPI controller and target exchange full duplex in all four modes.

**Evidence:**
- lockstep `lockstep_crc_against_long_division`, `lockstep_uart_8e1_tx_and_rx`,
  `lockstep_spi_full_duplex_engine_to_engine` and
  `lockstep_source_flag_and_no_crc_unit_on_the_referee`;
- the chip test `player_full_duplex_with_crc`;
- `test_crc16_ccitt_false_vector` (`test/tools/test_isa.py`).

CI `engine` run 53139205645 and `test` run 53139202152.

- **Level:** tested.
- **Assertions:** the comparison with a long division checked on published values.
- **Mutations and controls:** no mutation testing.
- **Coverage gaps:** not proved.
- **Exclusions:** none.

### R17. A passive Referee cannot change the Player

**Requirement.** For any two passive Referee programs, with the same Player commands and inputs, the
Player's pins, enables and state are equal on every clock. **Premise:** global configuration is written
only while both engines are halted.

- **Evidence:** `formal/isolation.sby` `prove`, `memory`, `reset`, `cover`, `boundary`
  ([`results/isolation.md`](results/isolation.md)). CI `engine` run 53139205645.
- **Level:** proved (digital RTL).
- **Assertions:** `formal/isolation_formal.sv` (11).
- **Mutations and controls:** the five planted couplings of `formal/isolation_mutants.sh` each fail their
  target assertion:
  - the verdict reaching a Player input;
  - the Referee's check halting the Player;
  - the Referee's RUN history reaching an output enable;
  - the Referee blocking a Player image write;
  - a read address corrupting the next write.
- **Coverage gaps:** active Referee programs (those that own pins) are outside it.
- **Exclusions:** electrical coupling; the bus itself. That the judging pins cannot drive the bus is a
  structural fact (input-only pads, see R25), not part of this proof.

### R18. The Hardcaml twin equals the chip's verdict block and timestamp unit

**Requirement.** `src/verdict.v` equals its Hardcaml twin for every input, at the chip's sizes and at the
sizes the proofs use. `src/edge_ts.v` equals its twin in every cycle from reset.

- **Evidence:** `hardcaml/equiv/run.sh`; the twin's simulation tests (`dune runtest`). CI `hardcaml` run
  51928981289.
- **Level:** proved (equivalence at RTL); tested.
- **Assertions:** Yosys miters (SAT, `sat -tempinduct`, `equiv_induct`) and a guard on the instance
  sizes.
- **Mutations and controls:** three mutant twins (`verdict_hc_mut`, `edge_ts_hc_n4_mut`,
  `edge_ts_hc_n4_mut2`) must each be caught.
- **Coverage gaps:** only these two modules.
- **Exclusions:** none.

### R19. The hardened netlist is the RTL

**Requirement.** The digital behaviour of the submitted netlist equals `src/` from reset, on every output
pin and every pin of the two SRAM macros, in every cycle and for every input sequence. The same read
data is given to both designs, and the storage without a reset starts at 0.

- **Evidence:** `formal/netlist_eq/` (steps below). CI `netlist_eq` run 53119703855 on build B's own
  artifact; earlier, on our machine, 27 December.
- **Level:** proved (logic, from reset), with its structural checks: checked.
- **Assertions:** the miter's outputs, proved constant 0 by `scorr`; the one-hot invariant.
- **Mutations and controls:** seven, all reported as they must be. They are listed under
  [The netlist equivalence, step by step](#the-netlist-equivalence-step-by-step).
- **Coverage gaps:** a host read of bounds or claims before they are written, when that storage powers
  up with values other than 0.
- **Exclusions:**
  - the physical memory cells (the SRAM macros are black boxes);
  - start-up without reset;
  - the analog behaviour of clock-domain crossings;
  - timing (R21);
  - the GDS (R21).

### R20. The netlist starts and runs from any power-up state

**Requirement.** After reset, the hardened netlist passes the chip tests from five power-up starts: all
X, all 0, all 1 and two random seeds. Reset reaches every program-counter flip-flop.

- **Evidence:**
  - the gate-level tests of CI `gds` run 51928981314 (31 gate-level jobs pass);
  - the chip test `reset_state`;
  - `test_reset_decides_every_pc_bit_from_x` (`test/tools/test_pc_reset.py`, on a local synthesis; skipped
    in CI, where the toolchain job has no Yosys).
- **Level:** tested; `test_pc_reset.py`: checked.
- **Assertions:** the chip tests' checks, at gate level.
- **Mutations and controls:** no mutation testing.
- **Coverage gaps:** none of the gate-level tests reads unwritten storage; not every chip test runs at
  gate level.
- **Exclusions:** timing in simulation; metastability at power-up.

### R21. The layout meets 60 MHz and the sign-off checks

**Requirement.** The submitted layout meets:
- a 60 MHz clock with at least +1 ns of setup slack at the slow corner, and no hold violation at the
  fast corner;
- DRC, LVS and antenna with no errors;
- Tiny Tapeout's precheck.

- **Evidence:** CI `gds` run 51928981314. From `stats/metrics.csv` in its `tt_submission` artifact:
  - setup slack +2.0986644 ns at `nom_slow_1p08V_125C`;
  - hold slack +0.1345157 ns at `nom_fast_1p32V_m40C`;
  - utilisation 57.0019%;
  - 0 setup, hold, max-slew and max-cap violations;
  - DRC, LVS and antenna 0;
  - precheck passes.
- **Level:** checked (the flow's own reports).
- **Assertions:** the flow's sign-off steps.
- **Mutations and controls:** none.
- **Coverage gaps:**
  - timing was analysed at three PVT corners with nominal parasitics only (one `nom` SPEF; no minimum or
    maximum RC corner); the artifact has no standalone SDC or Liberty file, so reproducing the timing
    needs the constraints reconstructed;
  - the project did not rerun static timing analysis or extract the layout itself;
  - `design__power_grid_violation__count` is 12,346, counted before the step that connects the SRAM
    macros' supply pins ([write-up, section 11](writeup.md#11-limits-plainly)).
- **Exclusions:** silicon.

### R22. The submission is built from the frozen RTL

**Requirement.** Build B's artifact is the one GitHub recorded. Every tracked `src/` file and `info.yaml`
in it equals the frozen RTL `609cd9f` byte for byte.

- **Evidence:** `formal/netlist_eq/from_run.sh` (digest and `provenance.py`), in CI run 53119703855;
  the hashes and commands in the [freeze record](freeze.md).
- **Level:** checked.
- **Assertions:** SHA-256 and byte comparisons.
- **Mutations and controls:** five planted differences (one byte of `info.yaml`, `src/config.json`,
  `src/pdn_cfg.tcl` and `src/project.v`, and an extra file), each reported.
- **Coverage gaps:** none.
- **Exclusions:** the tools' own correctness (LibreLane, the PDK).

### R23. Measurement claims of the demonstrations hold

**Requirement.**
- (a) Two SPI clock highs with identical samples get CAN'T TELL, while the 150 ns and 350 ns controls
  get VIOLATION and PASS.
- (b) One SPI waveform sweeps from VIOLATION through CAN'T TELL to PASS.
- (c) The same UART bytes get three different timing answers.
- (d) A timing sweep brackets a device's limit.
- (e) Around a limit, the Referee gives no wrong verdict where two-valued counters do.
- (f) On recordings of real buses, no verdict says more than the recording.

**Evidence:**

| Claim | Tests and chip tests |
| --- | --- |
| (a) | `test/tools/test_identical_observations.py`; `test/test_identical_observations.py` at 1 fs |
| (b) | `test/tools/test_experiment_b.py`; `spi_three_outcomes` |
| (c) | `test/tools/test_experiment_stop_bit.py`; `the_same_bytes_with_three_stop_bits` |
| (d) | `test/tools/test_shmoo.py`; `timing_sweep_finds_a_devices_limit` |
| (e) | `test/tools/test_sweep.py`; `tools/sweep.py` |
| (f) | `test/tools/test_capture.py` |

- **Level:** tested for (a)-(d); modelled for (e) and (f).
- **Assertions:** each test's comparison with its committed result and its oracle.
- **Mutations and controls:**
  - `test_rejects_one_bad_answer` (a);
  - `test_one_wrong_decision_among_127_uncertain_is_detected` (b);
  - `test_oracle_rejects_a_stretched_high_with_an_unchanged_period` (b);
  - `test_wrong_byte_good_timing_and_good_byte_wrong_timing` (c);
  - `test_a_chip_without_the_counters_is_refused` (d);
  - `test_a_coarse_recording_or_a_wrong_channel_is_an_error` (f).
- **Coverage gaps:** (e) depends on the swept range; (f) has three of its seven recordings in the
  repository.
- **Exclusions:** (d) was not tried on a real device.

### R24. The chip judges a real bus

**Requirement.** The chip, or its RTL on an FPGA, judges a real device's bus, and an independent capture
confirms the verdicts.

- **Evidence:** one FPGA run, 19 December: the chip's RTL of commit `7cabaec` on a PolarFire board,
  10 PASS on I2C the Player drove, no device on the bus
  ([board notes](https://github.com/JSpectre20/referee/blob/fpga-polarfire/fpga/polarfire/README.md)).
  Board experiments with an independent capture are in preparation.
- **Level:** not evidenced; one FPGA run is component evidence only.
- **Mutations and controls:** none.
- **Coverage gaps:** everything physical.
- **Exclusions:** silicon (none exists).

### R25. The judging path cannot drive the bus

**Requirement.**
- The four judge channels read input-only pads by default.
- The only intrusive configuration, a judge channel routed to a `uio` pin, is reported by the NI bit in
  every verdict header and in the engine status.

**Evidence:**
- the pin architecture (`src/project.v`; write-up, section 2);
- `referee_i2c_fast_mode_through_the_pins` checks the NI bit in the engine status;
- `formal/engine.sby` proves pads change only through their owner (R5).

- **Level:** assumed (the pin architecture: the judge channels read input-only pads), with `engine.sby`'s
  ownership proof (R5) and one tested status bit.
- **Assertions:** one chip-test check of `ni`.
- **Mutations and controls:** no mutation testing.
- **Coverage gaps:** no proof that the NI bit equals the mux configuration in every verdict header.
- **Exclusions:** electrical loading of the bus by the input pads.

### R26. A blinded channel is named, never a source of a wrong verdict

**Requirement.** A pulse that only one clock sample sees sets a sticky flag, and nothing that needs that
channel is judged until the next RUN. `referee_host.py health` names the line, or says UNKNOWN on a
chip that cannot report it. `recover` re-runs the Referee and logs the gap.

- **Evidence:**
  - `test/tools/test_health.py` (for example `test_check_names_the_line_and_changes_nothing`,
    `test_an_old_chip_is_unknown_never_ok` and `test_recover_keeps_the_counts_and_logs_the_gap`);
  - the chip test `a_blinded_line_is_named_and_recovered`;
  - `test_a_pulse_one_sample_long_silences_the_line_and_is_never_misjudged`.

  CI `engine` run 53139205645 and `test` run 53139202152.
- **Level:** tested.
- **Mutations and controls:** `test_blindness_during_probe_wins_even_on_a_quiet_bus` and
  `test_busy_fifo_cannot_starve_either_side_of_the_probe` (regressions for faults found in review).
- **Coverage gaps:** not proved.
- **Exclusions:** a pulse between two samples is seen by nothing.

### R27. The held-out round is honest and the chip handles protocols nobody prepared it for

**Requirement.**
- The draw is the sealed rule applied to a verified drand round (quicknet 35434612, 5 January 2027,
  00:00 UTC).
- The sealed pool is unchanged.
- Each drawn protocol gets a Player program and a contract on the frozen chip, and every result is
  reported, misses included.

**Evidence:**
- the kit's tests, `test/tools/test_heldout_kit.py` and `test/tools/test_heldout_draw.py`:
  - `test_sealed_files_are_unchanged`;
  - `test_rehearsal_archive_verifies`;
  - `test_the_two_rankings_agree_on_random_inputs`;
  - `test_the_real_round_is_refused_before_it_is_published`;
  - `test_results_file_has_a_row_per_rule_and_is_never_overwritten`.
- the procedure in [`heldout-procedure.md`](heldout-procedure.md).

- **Level:** the kit: tested on a dummy pool and a past round. The round itself: not evidenced; no
  results exist yet.
- **Mutations and controls:** the kit must refuse each of these:
  - forged replies (`test_forged_replies_are_caught`, `test_forgery_on_every_relay_is_still_caught`);
  - a signature with a small-order part added
    (`test_a_signature_outside_the_prime_order_subgroup_is_refused`);
  - an edited file (`test_a_file_changed_without_its_manifest_is_caught`).
- **Coverage gaps:**
  - on 1 January, the kit writes the records but does not check that all eight drawn protocols were
    reported; a separate reconciliation check is in preparation;
  - the round has not run.
- **Exclusions:** none.

## Reverse table: evidence to requirements

| Evidence | Requirements |
| --- | --- |
| `formal/interval.sby` | R1, R8 (`tnow`) |
| `formal/verdict.sby` | R2, R7 |
| `formal/edge_ts.sby`, `test/edge_ts` | R3 |
| `formal/engine.sby` (`src/engine.v`, `engine_sys.v`, `snapshot.v` assertions) | R4, R5, R6, R8 (P-W1, P-W2), R25 |
| `formal/host_port.sby` | R9 |
| `formal/isolation.sby`, `isolation_mutants.sh` | R17 |
| `formal/uart.sby`, `test/uart` | R10 |
| `formal/seq.sby`, `test/seq` | none: the v0 sequencer (`src/seq.v`) is not instantiated in the chip |
| `hardcaml/equiv/run.sh` | R18 (and through it R2, R3) |
| `formal/netlist_eq/` | R19, R22 |
| `formal/lean/` | R14 |
| Engine lockstep (`test/engine`) | R4, R5, R6, R7, R8, R9, R11, R12, R13, R16 |
| Chip tests (`test/test.py`) | R5, R9, R10, R12, R15, R16, R20, R23, R25, R26 |
| Tool tests (`test/tools`) | R2, R6, R9, R10, R13, R14, R15, R16, R20, R23, R26, R27 |
| Spike tests (`spike/tests`, run locally; no workflow) | R8, R12, R14 |
| Gate-level tests (`gds`) | R20 |
| Sign-off (`gds`) | R21 |
| FPGA run of 19 December | R24 |
| `fpga.yaml` | none: Tiny Tapeout's template, switched off |

## Requirements with no or weak evidence

- **R24 (a real bus)** and **R27 (the held-out round):** not evidenced. No silicon, no device on the board,
  no draw yet.
- **R12 (the choice of edges)** and the same part of **R13:** tested only, never proved, for every referee
  program. This is the largest gap between "the verdict is right" and "the rule is judged right".
- **R14 (the guard band):** the arithmetic is proved, but the step from a real edge to its declared
  range is an open lemma. The bus envelope is assumed, and runts outside it can be misjudged.
- **R21 (timing):** the flow's own reports only. Nominal RC only, no independent STA, no silicon, no MTBF figure.
- **R25 (non-intrusiveness):** rests on the pin architecture, with one tested status bit.
- **R16 (CRC, full duplex)** and **R20 (power-up):** tested, with no mutation testing.
- **Joins:** R1's three steps, and R1 with R14, are joined on paper, not in one model.

## The netlist equivalence, step by step

The `netlist_eq` workflow reports 11 steps. They are one equivalence proof, the checks that proof relies
on, and seven negative controls; not 11 independent proofs ([`formal/netlist_eq/`](../formal/netlist_eq/README.md)).
Before the steps, `from_run.sh` checks the artifact:
- its SHA-256 against the digest GitHub recorded;
- every tracked `src/` file and `info.yaml` (15 files), byte for byte against the checkout, with five
  planted differences that must be reported (R22).

The proof compares digital behaviour from reset, including the SRAM interfaces with the same read data
given to both designs. It does not prove:
- the physical memory cells;
- start-up without reset;
- the analog behaviour of clock-domain crossings;
- timing;
- the GDS.

| Step | What it is | Level |
| --- | --- | --- |
| `clocks` | Structural: every flip-flop of the netlist is clocked by `clk` with its asynchronous reset tied off, both SRAM macros are on `clk`, the flip-flop count matches the netlist's cells, no combinational loop (the proof below assumes one clock) | checked |
| `invariant` | On the netlist itself: the four state registers that synthesis re-encoded as one-hot are one-hot in every state reachable after reset | proved |
| `equivalent` | The equivalence: a miter of `src/` and the netlist (each cell as its liberty function), from reset, proved by ABC's register correspondence (`scorr`); the one-hot registers guarded | proved |
| `start` | The guarded and the unguarded netlist start in the same state, so the guarded netlist proved equal to the RTL behaves as the real one | checked |
| `control invariant` | A wrong grouping of the registers must not be provable | negative control |
| `control pins_swap`, `gate_type`, `sram_addr`, `delayed` | Four planted logic faults, made by `formal/netlist_eq/mutate.py`: two output pins swapped, one gate complemented, an SRAM address pin swapped with its enable, and a fault that shows only in a later cycle. Each must fail the proof, and a bounded search must find the cycle | negative controls |
| `control clock_pin`, `reset_pin` | Two planted structural faults: a flip-flop clocked by an input pin, and its asynchronous reset wired to `rst_n`. The `clocks` step must report each | negative controls |

In run 53119703855 every step passed: the four checks held, and each control failed or was reported as
it must.

## CI workflows

CI runs by hand or on pull requests into `main`, not on every push.

| Workflow | What it runs | Latest success on `integration` or `main` | Requirements |
| --- | --- | --- | --- |
| `docs.yaml` | Tiny Tapeout's datasheet build from `docs/info.md` and `info.yaml` | 53139198742 on `cadefc8` (1 January 2027) | none (documentation) |
| `test.yaml` | the 60 chip tests and the identical-observations test at a 1 fs timebase | 53139202152 on `cadefc8` (1 January 2027) | R5, R9, R10, R12, R15, R16, R20, R23, R25, R26 |
| `engine.yaml` | `isagen --check`; `pytest tools` (with sigrok required); `pytest engine`; the compiled contracts on the RTL in 16 shards; `engine.sby`, `host_port.sby`, `isolation.sby` and its planted couplings | 53139205645 on `cadefc8` (1 January 2027) | R2, R4-R17, R20, R23, R25-R27 |
| `verdict.yaml` | `verdict.sby` and `interval.sby`, every task in a pass or a fail list | 51928981259 on `d2b85b3` (26 December); files unchanged since | R1, R2, R7, R8 |
| `edge_ts.yaml` | `pytest edge_ts` and `edge_ts.sby` | 48512448535 on `main` (10 December), before a change to `src/edge_ts.v`; on the frozen RTL `609cd9f`: 50905325105 (branch `status-register`) | R3 |
| `uart.yaml` | `pytest uart` at 16 and 347 cycles per bit, and `uart.sby` | 48512454336 on `main` (10 December); files unchanged since | R10 |
| `seq.yaml` | the v0 sequencer's assembler check, `pytest seq`, `seq.sby` | 48512460130 on `main` (10 December); files unchanged since | none (not part of the chip) |
| `hardcaml.yaml` | the twin's build and simulation tests, the generated Verilog against the committed copy, `hardcaml/equiv/run.sh` | 51928981289 on `d2b85b3` (26 December); files unchanged since | R18 |
| `gds.yaml` | Tiny Tapeout's hardening, precheck, `gl_test`, and the gate-level tests from five power-up starts in six parts | 51928981314 (build B, 26-27 December) | R20, R21 |
| `netlist_eq.yaml` | `formal/netlist_eq/from_run.sh` on one named gds run's artifact | 53119703855 on `main` at `9c79828` (1 January 2027) | R19, R22 |
| `lean.yaml` | `bash formal/lean/check.sh` | none: not yet run on GitHub (it runs on pull requests into `main`, and cannot be dispatched until the file is on `main`); run on our machine on 31 December | R14 |
| `fpga.yaml` | Tiny Tapeout's template bitstream build for its ICE40 simulator board; switched off (`branches: none`) | never run | none |
