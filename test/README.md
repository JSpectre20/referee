# Tests

| What | Where | How to run (from `test/`) |
| --- | --- | --- |
| 60 chip-level tests through the pins (cocotb, Icarus; 18 before slice 3, 20 with slice 10, 22 with SRAM step 2's `bank_command_and_pages`, 23 with slice 11's `player_full_duplex_with_crc`, 24 with `timing_sweep_finds_a_devices_limit`, 36 with the protocol pairs and `spi_three_outcomes`, 55 with all 24 protocol pairs, 56 with `dynamixel_reply_rule_cases`, 57 with `load2_fresh_discards_old_commands_and_saves_old_replies`, 60 with `irig_g_spoken_and_judged`, `cbm_iec_spoken_and_judged` and `io_link_start_up_spoken_and_judged`, RTL only): host commands (incl. the bank command 'H' and banked 551-word loads), every protocol program, two engines, pin ownership, two tests with an independent oracle that checks every verdict against the interval the test generated, and the I2C Fast-mode referee through the pins (`referee_i2c_fast_mode_through_the_pins`: its counters must equal the reference model's verdicts on the same waveform, each checked first by the spike's oracle) | `test.py`, `tb.v`, `bus_models.py` | `make` (a few minutes) |
| The engine RTL in lockstep with the reference model (`tools/refmodel.py`) on random programs, every cycle (512-word engines: BRs in every page; `lockstep_pages_512`: cross-page BRs as the assembler expands them, JMP / LOOP across pages, the 511 -> 0 wrap); also the ISA v1 referees (`spike/firmware`: I2C Fast-mode, SPI, UART) on the spike's traffic, with every verdict the RTL gives checked by the spike's independent oracle (`lockstep_referee_*`); slice 11: the CRC unit against a polynomial division, UART 8E1 both ways, the SPI controller against the SPI target; the programs compiled from every `contracts/*.yaml` on the RTL (`lockstep_compiled_contracts_*`; CI runs them in shards balanced by simulated cycles: `CONTRACT_SHARD=k/n`, or `none` to skip, see `test/tools/contract_shards.py`) | `engine/` | `pytest engine` |
| Tools: ISA generator, assembler (`test_pages.py`: SRAM step 2's page layout, inserted jumps, padding, the fixpoint, `.exact`, the listing), host tool (banked load / readback), the ILA checker, and a netlist check (`test_pc_reset.py`: reset reaches every pc flip-flop on synthesized gates; the fetch-address fanout check `test_fanout.py` went with the flip-flop program memory) | `tools/` | `pytest tools` |
| Unit tests of the edge-timestamp unit, the UART and the earlier sequencer | `edge_ts/`, `uart/`, `seq/` | `pytest edge_ts uart seq` |

`pytest tools engine seq uart edge_ts -q` runs the tool tests and the lockstep suites. The engine sizes are parameters (default 512 / 512 since SRAM step 2): set `REFEREE_WORDS`,
`PLAYER_WORDS` and `STATS_MINMAX` as environment variables to test another variant (112 96 1,
112 80 0, 128 96 1; the PC_FAULT tests need an engine below 512 words, so they run there).
With 512-word engines a full load is 551 words per engine and the RUN check 559 cycles, so the
chip tests and the lockstep take longer than at 112 / 96. The proofs are in
`../formal/`.

## How to run

To run the RTL simulation:

```sh
make -B
```

To run one test on its own (a regular expression on the test name; end it with `$$`,
which make turns into `$`, so `i2c_controller` does not also pick
`i2c_controller_clock_stretching`; `|` does not work because the Makefile passes the value
unquoted):

```sh
make COCOTB_TEST_FILTER='rejects_bad_commands$$'
```

**Every chip test must pass when run on its own**, from a fresh reset, as well as in the full
suite. A test that passes only after another one has run is a bug in the test or in the
chip: `rejects_bad_commands` passed in the suite for weeks while, run alone, a refused read
returned an image word nothing had written (an X byte on the host TX; docs/isa-timing.md 0b,
diff 23). Before a checkpoint, run all of them one at a time. (CI runs the suite as a whole; the
one-at-a-time runs are done by hand.)

To run gatelevel simulation, first harden your project and copy `../runs/wokwi/results/final/verilog/gl/{your_module_name}.v` to `gate_level_netlist.v`
(in CI the gl_test job copies it from the gds job's `tt_submission` artifact; never commit it).

Then run:

```sh
make -B GATES=yes PDK_ROOT=<the PDK root>
```

### Gate-level runs: flip-flop power-up values

`GL_POWERUP` chooses what every flip-flop holds at time 0:

| `GL_POWERUP` | flip-flop model | in CI (gds workflow) |
| --- | --- | --- |
| `x` (default) | the PDK's own cell models: every flop starts at X | `gl_test_parts` (all tests) and Tiny Tapeout's `gl_test` (short tests), **required** |
| `0` | every flop powers up at 0 | `gl_test_parts`, must pass |
| `1` | every flop powers up at 1 | `gl_test_parts`, must pass |
| `rand` | every flop its own random bit, from `GL_SEED=<n>` (default 1; printed in the log as `GL_SEED=...`) | `gl_test_parts` with fixed seeds, must pass |

```sh
make -B GATES=yes PDK_ROOT=<pdk> GL_POWERUP=rand GL_SEED=1234 COCOTB_TEST_FILTER='reset_state$$'
```

For `0`, `1` and `rand`, the flip-flop cells the netlist uses, `sg13cmos5l_dfrbpq_1` and
`sg13cmos5l_dfrbpq_2` (the same flop with a stronger output, used by the timing repair since the
SRAM program memory), are replaced by the behavioural model in `gl_powerup_dfrbpq.v` (same
function: Q takes D at the rising clock, RESET_B low clears it): the Makefile removes those two
modules from a copy of the PDK's cell file in the build directory and fails unless it finds
exactly one of each. A netlist with any other flip-flop or latch cell is refused. Every other
cell model is the PDK's. Each mode has its own build directory (`sim_build/gl`,
`sim_build/gl_pu0`, ...). The model is test-only and never in `info.yaml`.

Why both kinds of run. Silicon powers up with every flop at some 0 or 1, and our reset sets
every register that needs it. A simulation that starts at X is the strict check that the reset
really reaches every flop, but it is pessimistic: when synthesis folds a register's reset into
logic that also reads the register itself, X-simulation can't see that the result is the same
for q = 0 and q = 1. That happened in hardening run 44309280727: `u_sys.crc_got_e0[14]` had
D = o21ai(q, n1, o21ai(n2, n3, q)), which during reset is NOT(q AND NOT q), 1 in silicon and X
in simulation, and 12 of 17 tests failed at gate level although the chip would have worked
(the first failing test, `no_pin_driven_before_first_run`, passed on the same netlist with all
flops starting at 0 and at 1). The 0 / 1 / random runs check the chip from defined power-up
states; the X run stays the required gate.

The policy below has been used twice, and both times the fix was in the RTL, not a waiver. The
second case was hardening run 47125009922 (3 December): four bits of the Player's program counter
stayed X through reset, so the three tests that run the Player failed from X, while the random
starts passed. A SAT proof on that netlist showed the bits reach 0 after reset from any start
state. The RTL then computed the next pc on a kept net, with reset and start applied as the last
step; run 47214949132 passed from all five starts (write-up, bug ledger rows 31 and 34).

| Run | Chip | X | 0 | 1 | rand, seed 1 | rand, seed 2026 |
| --- | --- | --- | --- | --- | --- | --- |
| 44309280727 (18 Nov) | two engines, v0.3 | 12 of 17 failed (rows 30-31) | - | - | - | - |
| 44425384876 (19 Nov) | two engines, v0.3 | pass | pass | pass | pass | pass |
| 47125009922 (3 Dec) | RTL v1, slices 1-2 | 3 failed (Player pc) | did not finish | pass | pass | pass |
| 47214949132 (4 Dec) | RTL v1, slices 1-2 | pass | pass | pass | pass | pass |
| 47568288745 (5 Dec) | RTL v1, slices 1-3 | pass | did not finish | pass | did not finish | pass |

On RTL v1 each start runs all chip tests but two (16 of 18 before slice 3, 17 of 19 with it): one
timing-only test, and one that reads RTL parameters a netlist no longer has.
The gate-level jobs of run 47214949132 took 3.4 to 5.2 hours each, and GitHub stops a job at 6
hours (in run 47125009922 the power-up-0 job did not finish; in run 47568288745 the power-up-0
and random seed 1 jobs did not finish). "Did not finish" means stopped by that limit, not failed.
From 6 to 9 December each power-up start ran in two halves. Run 48285742617 (slices 1-10) took
about 7 hours of gate-level tests on a normal runner, and three of its eight half-jobs ran on runners
about 2.5 times slower and were stopped at 6 hours (all three passed on a re-run). Since 10 December
each power-up start runs in four parts of about 110 minutes on a normal runner (`test/gl_parts.py`):
parts a-c are fixed lists and part d is every other test, so a new test always runs and the split
cannot leave one out. Tests marked `skip=GL` are left out (naming a test makes cocotb run it even
when it is marked skip).
Since SRAM step 2 (12 December; 512-word programs, a full load is 551 words per engine) the whole
suite needs about 9 hours at gate level: run 48928648703 lost Tiny Tapeout's single-job X-start
`gl_test` to the 6-hour limit after 15 tests, and its power-up part d took up to 304 minutes. So
every start, X included, now runs in six parts (a-e fixed lists, f every other test) in the job
`gl_test_parts`, and Tiny Tapeout's own `gl_test` job keeps only the short tests: the slow ones
are marked `skip=SLOW_GL` in `test.py` (`gl_parts.py` names them, so they still run from every start).

### Waiver policy for gate-level X-pessimism

If a flop stays X through reset in the X run while the 0 / 1 / random runs pass, the fix is,
in this order: (1) rewrite the register in the RTL so that its reset or clear does not go
through logic that reads the register itself (as `crc_got_g` / `crc_got_e` in
`src/engine.v`), and harden again; (2) only if the X persists, an **explicit per-flop
waiver**: the flop's netlist name, its D cone showing the q AND NOT q structure, the proof
that its value after reset is the same for q = 0 and q = 1, and a review by someone other
than the author, recorded with the hardening run's number. In the X run a waiver deposits
that proved value into that one flop at the end of reset, nothing else; every other flop
still starts at X and every test runs unchanged. A waiver names one flop of one netlist and
lapses with the next hardening run (names change). No waiver exists yet, so the deposit
mechanism is not built; it comes with the first one. **The gate is never relaxed**: no test
is skipped, weakened or marked expected-to-fail at gate level to get past an X, and the X run
is never dropped or made optional.

If you wish to save the waveform in VCD format instead of FST format, edit tb.v to use `$dumpfile("tb.vcd");` and then run:

```sh
make -B FST=
```

This will generate `tb.vcd` instead of `tb.fst`.

## How to view the waveform file

Using GTKWave

```sh
gtkwave tb.fst tb.gtkw
```

Using Surfer

```sh
surfer tb.fst
```
