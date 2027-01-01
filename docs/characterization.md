# Post-layout characterization of the submitted chip

Draft, 1 January 2027. This page measures the layout we submitted. It changes nothing in it: the RTL is
frozen (tag `rtl-freeze`, `609cd9f`) and the layout is build B, gds run 51928981314, built from commit
`0011c57d` (tag `submission-build`). The [freeze record](freeze.md) names both.

Every number here is a prediction from the PDK's models and the layout's extracted wiring. No silicon
exists yet. Where a number is the flow's own figure, not one we recomputed, the page says so.

## What is measured, and how

| Part | Question | Tool | Status |
|---|---|---|---|
| Netlist audit | Which flip-flops sample each input pad, what logic lies in front of them, who reads them, and where do two synchronized copies of one pad meet? Are there latches, gated or generated clocks, or live asynchronous resets? | Yosys reads the netlist; [`tools/characterize/cdc.py`](../tools/characterize/cdc.py) | done, below |
| Placement | Where are the SRAM macros and their pins, and how far is the logic that drives and reads them? | the GDS, LEF, `resolved.json` and SPEF; [`placement.py`](../tools/characterize/placement.py) | done, below |
| Timing | Can we reproduce the flow's sign-off slacks within 1 ps? Which paths are critical at each corner? What is the skew between judged inputs? | OpenSTA in the LibreLane 3.1.0 container; [`sta.tcl`](../tools/characterize/sta.tcl), [`sta_report.py`](../tools/characterize/sta_report.py) | pending |
| Flow cross-check | Do the flow's own constraints and worst paths match ours? Where exactly are named instances? | build B's `GDS_logs`, on the runner only; [`flow_logs.py`](../tools/characterize/flow_logs.py) | pending |
| Power | What does the chip draw with real switching activity, and how much of it is the SRAM? | OpenSTA with a VCD from a gate-level simulation; [`power.tcl`](../tools/characterize/power.tcl), [`power_report.py`](../tools/characterize/power_report.py) | pending (no VCD yet) |

### Inputs and pinned versions

Everything is taken from the run's `tt_submission` artifact, checked against the SHA-256 digest GitHub
recorded for it (`09c23fb4...`). [`fetch_run.sh`](../tools/characterize/fetch_run.sh) does the checks:

- The run is a successful `gds.yaml` run of this repository.
- Every tracked file under `src/`, and `info.yaml`, is in the artifact with the same bytes (the
  `provenance.py` check from the netlist equivalence proof). Two planted differences must be reported.
- The commit the flow checked out is in this repository. Its `macro/` folder (the SRAM's LEF and liberty
  files, which the artifact does not hold) is the same as the checkout's.
- The artifact's flow is LibreLane 3.1.0. Its PDK is IHP-Open-PDK `ihp-sg13cmos5l` at
  `e73adb4045731ddec21634146d536380057f6a26`. Its Tiny Tapeout tooling is `tt-support-tools`
  `18d837117bb87eb958fb0bd8702b498aed1652f7`.
- The PDK files the sign-off STA read (three standard-cell and three pad-cell liberty files), and the
  standard-cell LEF, are fetched from IHP-Open-PDK at that commit.

Tools: Yosys 0.70+16 (OSS CAD Suite 2026-10-14) for the netlist audit, and Python 3 with gdstk 0.9.60 and
matplotlib 3.11.2 for the placement. For timing and power, the LibreLane container
`ghcr.io/librelane/librelane:3.1.0`, pinned by digest `sha256:7ef59cbe...0e0830`. That is the image of
the same LibreLane release. The build itself ran LibreLane from Nix, so the job records whether the
run's own `base.sdc` store path exists in the image, which would mean the same Nix build. Each job's
`summary.json` records the versions, the file hashes, the assumptions, the checkout's commit and the
characterize run's id.

### How the runs are started

[`characterize.yaml`](../.github/workflows/characterize.yaml) runs on GitHub. GitHub starts a
`workflow_dispatch` workflow only once the file is on the default branch. Until then, runs are started
from a dedicated branch (`characterize-gate`), pushed only at reviewed verification gates. That push
trigger is temporary and is removed before the workflow is merged. The workflow has read-only
permissions and runs one characterization at a time.

For build B only, one job also reads the flow's own run directory (the run's `GDS_logs` artifact, about
400 MB). [`fetch_gds_logs.sh`](../tools/characterize/fetch_gds_logs.sh) names that one artifact by its
id and digest; no input can choose another. The job downloads it on the GitHub runner, checks the digest
GitHub recorded, and unzips only the final DEF and SDC, the sign-off STA step's reports and
`resolved.json`. It publishes derived reports only, never the raw logs. It compares the flow's
constraints with the rebuilt ones line by line, compares the flow's own worst paths with ours, and
takes exact instance positions from the DEF.

The synchronizer audit's negative controls also run in the `edge_ts` workflow, next to the edge_ts
proofs (about 5 seconds).

To repeat the netlist audit and the placement locally (about 30 s and 0.5 GB of memory):

```bash
tools/characterize/fetch_run.sh 51928981314 /tmp/char/in
lib=/tmp/char/in/pdk/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_typ_1p20V_25C.lib
tools/characterize/netlist_json.sh /tmp/char/in/art/tt_submission/tt_um_shreyansh_referee.v "$lib" /tmp/char/netlist.json
python3 tools/characterize/cdc.py /tmp/char/netlist.json "$lib" /tmp/char/cdc
python3 tools/characterize/placement.py --art /tmp/char/in/art/tt_submission \
  --macro-lef macro/RM_IHPSG13_1P_512x16_c2_bm_bist/RM_IHPSG13_1P_512x16_c2_bm_bist.lef \
  --stdcell-lef /tmp/char/in/pdk/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lef/sg13cmos5l_stdcell.lef \
  --netlist-json /tmp/char/netlist.json --liberty "$lib" --out /tmp/char/placement
python3 tools/characterize/holdfix.py /tmp/char/netlist.json "$lib" \
  /tmp/char/in/pdk/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lef/sg13cmos5l_stdcell.lef /tmp/char/holdfix
python3 tools/characterize/sram_power.py 60 macro/RM_IHPSG13_1P_512x16_c2_bm_bist/*.lib
cd test && pytest tools/test_characterize_cdc.py tools/test_characterize_sta.py   # the controls
```

## Asynchronous inputs, clock and resets

The check runs on the netlist itself, not on the RTL. Yosys reads the netlist as it is, with no
flattening, optimization or renaming. The standard cells come in as black boxes with their pins, and
`cdc.py` takes each cell's logic function from the liberty file. It follows every input pad forward, gate
by gate, to every flip-flop it reaches.

The RTL routes some pads to more than one synchronizer on purpose. A `uio` pin is both an engine input
and a possible judge channel. `ui_in[3]` is both the host UART's RX and engine input 11. So the check
does not ask for one synchronizer per pad. It asks for exactly the set of first-stage flip-flops the RTL
documents. For each one, it checks the logic in front of D, every reader of its output, and every place
where two synchronized copies of one pad meet.

**Result: nothing flagged.** The structure is the documented one, pad by pad. Level: checked on the
hardened netlist, exhaustively for the structure and for every select value of the mux, in the cells'
logic model. It is not a timing or an electrical check (timing is the STA's part). Negative controls
(`test/tools/test_characterize_cdc.py`) plant 16 kinds of defect in small netlists, and each must be
reported. Among them: a pad reaching an output or a clock pin, a swapped mux input, a missing or
duplicated first stage, a latch, an unknown cell, a gated or inverted clock, and a live reset.

| Pad | First-stage flip-flops in the netlist |
|---|---|
| `ui_in[0..2]` | engine inputs 8-10: `u_sys.sync1[8..10]` |
| `ui_in[3]` | host UART RX `u_rx.s1`, and engine input 11 `u_sys.sync1[11]` |
| `ui_in[4..7]` | judge channels 0-3: `u_sys.u_edge.s1[0..3]` (through the channel mux) |
| `uio_in[k]` | engine input k `u_sys.sync1[k]`, and all four judge channels `u_sys.u_edge.s1[0..3]` (any channel can select any `uio` pin) |
| `rst_n` | reset synchronizer `rst_m` |
| `ena` | nothing (unused, as Tiny Tapeout allows) |

- **Nothing else sees a pad.** No pad reaches a clock pin, a reset pin, the SRAM or an output through
  logic. In front of D, each engine-input and UART first stage has only an AND or NAND with the
  synchronous reset `rst_s`, plus buffers. Five of them also have one hold-fix delay cell.
- **The judge-channel mux is the RTL's, and in the cells' logic model an unselected pad cannot move
  it.** For each channel,
  the logic in front of `s1` depends only on the channel's nine possible pads, its 4-bit select register
  (`u_sys.g_mux[p].src`, global config word 6, written only while both engines are halted) and `rst_s`.
  Ternary simulation of that logic covers all 16 select values with the selected pad at 0 and at 1.
  Every other pad is left unknown (X). In every case, D equals the selected pad. So the mapping is the
  RTL's (`src == 0` picks `ui_in[4+p]`, else `uio_in[src[2:0]-1]`), and an unselected pad cannot move D,
  not even as a glitch, in the cells' logic model. In reset, D is 0 whatever the pads do. That is 33
  cases per channel, all passed. The logic in front of each channel's `s1` is 23 to 30 cells, counting the
  pads' and the select register's buffers. 3 to 5 of them are hold-fix delay cells. Not covered: a
  change of the select value itself (the check holds it fixed; the register is written only while
  both engines are halted), and electrical effects such as crosstalk or charge sharing inside a cell.
- **Readers are the documented ones.** `u_sys.sync1[i]` is read only by `sync2[i]`, `u_rx.s1` only by
  `u_rx.s2`, and `rst_m` only by `rst_s`. Each judge channel's `s1` is read by `s2` and by `missed`, as
  [edge_ts.md](edge_ts.md#who-reads-the-first-synchronizer-flop) documents. Synthesis has not duplicated
  or merged any first-stage flip-flop: each documented name is exactly one flip-flop, and no other
  flip-flop's D sees a pad.
- **Synchronizer chains**, found as the flip-flops that copy the previous stage unchanged:
  `sync1 -> sync2`, `s1 -> s2 -> s3` for each judge channel, `u_rx.s1 -> s2 -> h1 -> h2`, and
  `rst_m -> rst_s`.
- **Where two copies of one pad meet** (the same combinational stage reads both; deeper, sequential
  reconvergence is not examined):

  | Copies | Where they meet | Status |
  |---|---|---|
  | a `uio` pin's engine input (`sync1/sync2[k]`) and a judge channel (`u_edge.s1..s3[p]`) | 45 pins per pair: both engines' `pc` and input-selection logic (WAITP, `L`, `SRI`, flags), and both SRAM address inputs (the next fetch address depends on a wait condition) | documented: an engine selects one input per instruction, so a program that reads a pin both ways may see the two copies disagree for a cycle ([edge_ts.md](edge_ts.md#who-reads-the-first-synchronizer-flop), "A second synchronizer") |
  | two judge channels that select the same `uio` pin | 71 pins per pair: the above, plus the Referee's snapshot and edge-order logic | inside the timestamp proof's model, which samples each channel as its own pin with its own metastable outcome. Two channels on one pad are two pins whose edges coincide, each stamped within the proved bounds. The docs do not name this case |
  | `ui_in[3]`: the UART's copy and engine input 11 | none within one stage | they do not meet within one stage |

- **Two judge channels on one pin.** The global config can point two channels at the same `uio`
  pin. Each channel then samples it with its own first-stage flip-flop, so a sample inside the
  flip-flops' capture window may resolve differently in the two. One channel can then stamp the
  same physical edge one cycle later than the other. Each stamp is still within its channel's proved
  latency (1 to 3 cycles), and an interval between the two channels' stamps of that edge is within the
  proved two-cycle error. [edge_ts.md](edge_ts.md#two-judge-channels-on-one-pin) now says so.
- **One clock, no gating.** All 3,782 flip-flops and both SRAM clock pins reach `clk` through exactly
  six buffers, with no inversion. There are 674 clock-tree buffers. The clock feeds nothing but clock
  pins. The SRAMs' BIST clock pins are tied to 0.
- **No asynchronous reset is live.** The library's flip-flops all have an asynchronous reset pin
  (`sg13cmos5l_dfrbpq`). In all 3,782 of them the pin is tied inactive by a tie-high cell. The design's
  resets are synchronous, as in the RTL.
- **No latches, clock-gating cells or unknown cells.**
- The flip-flop table (`flops.csv` in the job's artifact) maps every netlist flip-flop to its RTL name and
  block. 20 flip-flops have no RTL name: synthesis re-encoded some control state there. None of them is
  near an input.

### Metastability: what is assumed, and what a number would need

The timestamp proof ([edge_ts.md](edge_ts.md)) assumes that a metastable first-stage sample settles
within one clock cycle, 16.6 ns. It allows either outcome of the sample. This page gives no failure
rate (MTBF). An MTBF needs the flip-flop's resolution time constant (tau) and its metastability window
(T0), characterized for `sg13cmos5l_dfrbpq_1` at each corner, for example by transistor-level
simulation with the PDK's SPICE models. It also needs the pad toggle rates of each protocol. The liberty
files give setup and hold times, not tau and T0, and setup and hold do not determine them. What the
layout can give is the time budget: the setup slack from each first-stage flip-flop to its readers. That
is the settling time a metastable sample has beyond the nominal clock-to-Q. The STA job reports it per
corner.

## SRAM macros and placement

Each engine's program is in one IHP `RM_IHPSG13_1P_512x16_c2_bm_bist` SRAM macro (236.8 x 191.34 um).
The block is 1724.16 x 710.64 um.

![Floorplan of build B](results/characterization/floorplan.png)

| Macro | Position (lower left) | Orientation | Distance to the die edge (left / bottom / right) |
|---|---|---|---|
| engine 0, the Referee (`u_sys.u_eng0.u_pmem.u_sram`) | 2.88, 3.78 um | FS (mirrored) | 2.88 / 3.78 / 1484.48 um |
| engine 1, the Player (`u_sys.u_eng1.u_pmem.u_sram`) | 1484.16, 3.78 um | FS | 1484.16 / 3.78 / 3.20 um |

- **The GDS matches the flow's placement.** Each macro's GDS reference has its origin at the top-left
  corner of its outline, mirrored. That is the FS placement at the positions in `resolved.json`. The
  macro's own GDS extends 0.225 um beyond its LEF outline (below its origin, so above the outline once
  mirrored). That is inside the 10 um halo.
- **The halo is clean.** The flow's macro halo is 10 um on every side. No standard cell of any kind
  lies inside either halo.
- **Pins face the core.** Once mirrored, every signal pin is on the macro's top edge. The 9 address pins
  and the control pins sit together near the middle of the edge. The 16 read-data, 16 write-data and 16
  bit-mask pins spread across the width.
- **Tied-off pins.** The bit mask (16) and all BIST pins (46) are tied. `A_MEN`, `A_REN` and `A_DLY` are
  tied high, so each macro is enabled and reads every cycle. This is a premise for the power analysis.
  `A_WEN` is driven.
- **Wiring to the macros differs between the engines.** The table gives equivalent wire lengths: the
  net's total extracted capacitance in the SPEF, divided by the highest per-um capacitance of the
  routing layers (Metal2 to Metal4). Coupling, vias and other layers make this approximate in both
  directions. It is not a routed length: the submission artifact has no DEF. The `flow_logs` job
  replaces it with exact positions from the flow's DEF.

  | | Engine 0 | Engine 1 |
  |---|---|---|
  | Address pin nets (median) | 13 um, from a `buf_2` at the macro edge | 363 um, from `buf_8` long-wire repeaters |
  | Address pin to the logic that computes it (median) | 339 um | 867 um |
  | Read-data pin to the logic that uses it (median) | 452 um | 856 um |

  This is consistent with a flow step of this project, `BufferSramInputs`
  (`librelane_plugin_sram_inputs.py`). That step buffers an SRAM input from a cell next to the pin only
  when the input's slew on the global routes exceeds 0.3 ns. 8 of engine 0's 9 address pins have such a
  buffer; engine 1's are driven by the resizer's `buf_8` repeaters. The step's own log has not been read.
  Whether the difference matters for timing is a question for the STA, which reports the setup and hold
  slack into and out of each engine's macro at each corner. Timing closed in the flow for both.
- **Cell area** (from the GDS with the LEF outlines; it equals the flow's 598,063 um² of standard cells):
  logic 226,918 um², flip-flops 185,305, hold-fix delay cells 94,205 (5,769 cells, 15.8% of the
  non-filler area), buffers 63,161, tie cells 28,392, antenna diodes 82, plus 509,193 um² of filler and
  decap. The 3,820 tie-high cells
  exist mostly because the library has no flip-flop without a reset pin. Each flip-flop's unused reset
  needs a tie.

### Hold-fix delay cells: where they are (the timing half is pending)

The flow's timing repair added 5,769 delay cells (`sg13cmos5l_dlygate4sd3_1`), 15.8% of the standard-cell
area. [`holdfix.py`](../tools/characterize/holdfix.py) follows each one through the logic, one
combinational stage each way:

| Launched by -> captured by | Cells | Area (um²) |
|---|---|---|
| register -> register | 4,892 | 79,884 |
| SRAM read data (and registers) -> register | 633 | 10,337 |
| register -> SRAM input (and registers) | 158 | 2,580 |
| register -> output pad (and registers) | 57 | 931 |
| SRAM read data -> SRAM input (and registers) | 26 | 425 |
| pad (and registers) -> register | 3 | 49 |

- 3,773 of the 3,782 flip-flops have a delay cell in front of them, within one combinational stage.
- 2,535 delay cells sit between exactly one launching and one capturing pin: each fixes a single short
  path. Nearly all are single cells, not chains: only 9 pairs sit back to back.
- By block, 4,317 are in engine 0 (the Referee, which has most of the flip-flops) and 466 in engine 1.

So the cells are spread over ordinary register-to-register paths, not concentrated on one interface.
Why so many paths needed them, and what they cost, is for the STA to show: the hold slack at the fast
corner, the clock skew between launching and capturing flip-flops, and the flow's hold targets (0.25 ns
clock uncertainty, which applies to hold checks too, plus a repair margin of 0.2 ns after placement and
0.15 ns after routing). The trade-off (area and power of the delay cells against hold margin) is computed
when those numbers exist. Nothing here changes the frozen design.

## Timing (pending)

The STA job recomputes the flow's sign-off at the three corners, `nom_slow_1p08V_125C`,
`nom_typ_1p20V_25C` and `nom_fast_1p32V_m40C`. It uses the artifact's netlist and nominal SPEF, and the
OpenSTA of the pinned LibreLane 3.1.0 container. It will be filled in from the first run of
`characterize.yaml` at a verification gate:
`gh workflow run characterize.yaml -f run_id=51928981314` once the workflow is on main, or a push to
`characterize-gate` before that.

**The constraints are reconstructed, not copied.** The artifact holds no SDC. In `resolved.json`,
`PNR_SDC_FILE` and `SIGNOFF_SDC_FILE` are null, so LibreLane used its fallback SDC,
`librelane/scripts/base.sdc`. [`sta_env.py`](../tools/characterize/sta_env.py) rebuilds the inputs of
that SDC from the run's `resolved.json`: a 16.6 ns clock on `clk`, 20% input and output delay
(3.32 ns), a `buf_4` driving each input, a 6 fF load on each output, 0.25 ns clock uncertainty,
0.15 ns clock transition, a 5% timing derate (early and late) and propagated clocks. It mirrors how the
flow picks the liberty files of each corner, and refuses a setting it does not mirror. The workflow
takes `base.sdc` from the container, at the exact path the run's `resolved.json` names, and checks it
against LibreLane's tag 3.1.0.

**Reproduction is the test of the setup.** For each corner, the flow's worst setup and hold slack (all
paths, and register to register) must agree with ours within 1 ps. The flow's figures (`metrics.csv`):

| Corner | Setup WS | Hold WS | Fmax |
|---|---|---|---|
| slow 1.08 V 125 C | +2.0987 ns | +0.6343 ns | 68.96 MHz |
| typ 1.20 V 25 C | +7.5499 ns | +0.3297 ns | 110.5 MHz |
| fast 1.32 V -40 C | +10.6672 ns | +0.1345 ns | 168.6 MHz |

If any slack differs by more than 1 ps, the job fails and reports the difference. The difference is not
rounded away. Once the setup is reproduced, the job reports:

- the 20 worst setup endpoints and the 20 worst hold endpoints at each corner, mapped to RTL names, with
  logic depth, cell and wire delay, and whether an SRAM macro is on the path;
- every endpoint with hold slack under 0.3 ns;
- paths from the input pads and to the output pads, and the reset: `rst_n` to the reset synchronizer,
  `rst_s` to its loads, and recovery and removal checks (none expected, since every asynchronous reset
  pin is tied off);
- the setup slack from each first-stage flip-flop to its readers (see Metastability);
- per engine, the worst setup and hold slack into its SRAM macro (address, write data, write enable) and
  from its read data, with the worst address and read-data paths in full;
- the input skew, compared with the premises below.

**Two independent checks of the constraints.** The 1 ps agreement of the slacks is one. For build B,
the `flow_logs` job adds the other: it compares the SDC the flow's sign-off STA actually held (its
`resolved.sdc` report per corner, and the final SDC) with ours line by line, after normalising
whitespace and number formats, and lists every line found on one side only. It also compares the
flow's own worst setup and hold path at each corner with ours.

**Input skew against the premises.** For each input pad and each first-stage flip-flop it reaches, the
job measures the pad-to-D delay minus the clock latency at that flip-flop. It does this in the late and
the early analysis, with the flow's 5% derate and without it. The spread between two judged inputs is at
most the largest late value minus the smallest early value. It compares that spread with two premises:

- The RTL proof of the timestamps assumes **zero** skew between pins ([verdict.md](verdict.md)).
- Every contract declares a **bus skew of 5 ns** (`bus: {skew: 5ns}`). The Lean guard band
  (`formal/lean/Referee/Guard.lean`, premise `-sk <= skew <= sk`) and `tools/contract.py` allow for it.

What is measured is the tile only: from our block's pins to its first flip-flops, with inputs driven
by the SDC's `buf_4` model. The Tiny Tapeout chip's IO pads, its input mux and the chip-level routing to
our tile are not in our layout and are not measured. The tile's spread uses part of the 5 ns budget;
what remains has to cover those, the board and the bus. The comparison will say how much of the
budget the tile uses, not that the whole path fits.

## Power (pending: no activity file yet)

The flow reports 19.76 mW in total: 16.56 mW internal, 3.17 mW switching and 0.037 mW leakage. That
figure has no activity file behind it (OpenSTA's default activity). LibreLane merges the corners in the
order of `STA_CORNERS`, so the un-suffixed power figures should be the last corner's (typical); the
STA job records each corner's vectorless power and will confirm it. The power job reads a VCD from a
gate-level simulation of one scenario, at each corner. It reports:

- **annotation coverage**: how many pins took their activity from the VCD, and how many from defaults
  or propagation. The unannotated pins are listed. The job fails if it cannot read the coverage;
- the totals, next to the vectorless figure;
- the split by block: flip-flops by RTL name, the two SRAM macros, the clock tree, and combinational
  logic assigned to the nearest flip-flop or macro it feeds. That last assignment is an approximation
  and is labelled as one;
- **the SRAM macros' share**.

**What the SRAM's own model says about reading every cycle.** Both macros have `A_MEN` and `A_REN` tied
high, so each reads on every clock edge, whether its engine is running or halted. The macro's liberty
gives the energy per clock edge by mode ([`sram_power.py`](../tools/characterize/sram_power.py)):

| Corner (macro liberty) | Read (pJ) | Write (pJ) | Enabled, no access (pJ) | Reading every cycle at 60 MHz, both macros |
|---|---|---|---|---|
| typical 1.20 V 25 C | 19.57 | 23.47 | 0 | 2.35 mW |
| slow 1.08 V 125 C | 15.81 | 19.43 | 0 | 1.90 mW |
| fast 1.32 V -55 C | 24.53 | 29.97 | 0 | 2.94 mW |

These are the liberty model's figures for the macro alone, not a measurement. The wiring and the
logic that drives the macro are not included. The VCD-based power job measures the whole chip, and
gives the macros' real share per scenario. The model predicts no clock-edge energy with the read
disabled, so a future design could stop reading while an engine is halted. That would need an RTL
change; the frozen design keeps the reads.

**The five scenarios**, each a window of 10,000 cycles (167 us at 60 MHz) taken once the scenario is in
steady state:

| Scenario | What runs | From |
|---|---|---|
| Idle | reset released, no image loaded, both engines halted, no host traffic | the start of every chip test (`start` in `test/test.py`) |
| Player only | the Player shifts bytes out and in while the Referee stays halted | `player_full_duplex_with_crc` |
| Referee only | the Referee judges edges that the testbench places on channels 0 and 1; the Player halted | `referee_oracle` (`setup_oracle.s`) |
| Both | the Player speaks I2C at about 392 kHz and the Referee judges it | `referee_judges_player_i2c` |
| Sustained high activity | all four judge channels and the engine inputs toggling at the fastest legal rate (each level held 5 cycles), both engines running, host traffic at 3 Mbaud | a new test; not written yet |

How a VCD is to be produced (design; not implemented yet):

- **Simulator and netlist:** Icarus Verilog 13 with the PDK's cell models at the run's PDK commit, on
  the artifact's gate-level netlist. This is the set-up of the gate-level tests in `gds.yaml`, with the
  flip-flops powered up at 0.
- **Dump:** the value-change dump must cover the chip only, and only the window. The plan is a
  testbench define that replaces `tb.v`'s whole-run FST dump with `$dumpvars(1, tb.user_project)`:
  the flat netlist's own nets. A `$dumpon`/`$dumpoff` would be driven from the cocotb test at the
  window's start and end. The OpenSTA scope is then `tb/user_project`.
- **Where:** in `characterize.yaml`, as a job per scenario that uploads `vcd_<scenario>`. The power job
  would then take the VCDs of the same run, so no run id or artifact name would be typed in by hand.
- **Coverage:** `report_activity_annotation` counts the pins annotated from the VCD. Nets whose
  activity comes from defaults are listed by name.

## What this does not cover

- **Nominal RC only.** The artifact has one SPEF, at nominal parasitics. The flow used it for all three
  corners, and so do we. There are no minimum or maximum RC corners.
- **No silicon.** Every number comes from the PDK's models.
- **No MTBF number** (see above).
- **The flow's figures and ours are kept apart.** A number reproduced within 1 ps is marked as
  reproduced. A flow figure we did not recompute (power, IR drop) is quoted as the flow's.
- **The SRAM's fast corner.** The flow timed the SRAM with its `fast_1p32V_m55C` liberty at the
  standard cells' -40 C corner: its `*_fast_*` pattern matched the only fast file the macro has. We
  reproduce the flow, so we do the same.
- **Placement of named logic.** The GDS has no instance names, and the submission artifact has no DEF.
  The distances on this page are equivalent wire lengths from the SPEF. Exact positions come from the
  flow's DEF in the `flow_logs` job, for build B only.
