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
`ghcr.io/librelane/librelane:3.1.0`, pinned by digest `sha256:7ef59cbe...0e0830` (the image LibreLane
3.1.0 runs). Each job's `summary.json` records the versions, the file hashes and the checkout's commit.

### How the runs are started

[`characterize.yaml`](../.github/workflows/characterize.yaml) runs on GitHub. GitHub starts a
`workflow_dispatch` workflow only once the file is on the default branch. Until then, runs were started
from a dedicated branch (`characterize-gate`), pushed only at reviewed verification gates. That push
trigger is temporary and is removed before the workflow is merged. The workflow has read-only
permissions and runs one characterization at a time.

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
(`test/tools/test_characterize_cdc.py`) plant eight kinds of defect in small netlists, and each must be
reported.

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
- **The judge-channel mux is the RTL's, and it cannot glitch from an unselected pad.** For each channel,
  the logic in front of `s1` depends only on the channel's nine possible pads, its 4-bit select register
  (`u_sys.g_mux[p].src`, global config word 6, written only while both engines are halted) and `rst_s`.
  Ternary simulation of that logic covers all 16 select values with the selected pad at 0 and at 1.
  Every other pad is left unknown (X). In every case, D equals the selected pad. So the mapping is the
  RTL's (`src == 0` picks `ui_in[4+p]`, else `uio_in[src[2:0]-1]`), and an unselected pad cannot move D,
  not even as a glitch, in the cells' logic model. In reset, D is 0 whatever the pads do. That is 33
  cases per channel, all passed. The logic in front of each channel's `s1` is 23 to 30 cells, counting the
  pads' and the select register's buffers. 3 to 5 of them are hold-fix delay cells.
- **Readers are the documented ones.** `u_sys.sync1[i]` is read only by `sync2[i]`, `u_rx.s1` only by
  `u_rx.s2`, and `rst_m` only by `rst_s`. Each judge channel's `s1` is read by `s2` and by `missed`, as
  [edge_ts.md](edge_ts.md#who-reads-the-first-synchronizer-flop) documents. Synthesis has not duplicated
  or merged any first-stage flip-flop.
- **Synchronizer chains**, found as the flip-flops that copy the previous stage unchanged:
  `sync1 -> sync2`, `s1 -> s2 -> s3` for each judge channel, `u_rx.s1 -> s2 -> h1 -> h2`, and
  `rst_m -> rst_s`.
- **Where two copies of one pad meet** (the same combinational stage reads both):

  | Copies | Where they meet | Status |
  |---|---|---|
  | a `uio` pin's engine input (`sync1/sync2[k]`) and a judge channel (`u_edge.s1..s3[p]`) | 45 pins per pair: both engines' `pc` and input-selection logic (WAITP, `L`, `SRI`, flags), and both SRAM address inputs (the next fetch address depends on a wait condition) | documented: an engine selects one input per instruction, so a program that reads a pin both ways may see the two copies disagree for a cycle ([edge_ts.md](edge_ts.md#who-reads-the-first-synchronizer-flop), "A second synchronizer") |
  | two judge channels that select the same `uio` pin | 71 pins per pair: the above, plus the Referee's snapshot and edge-order logic | inside the timestamp proof's model, which samples each channel as its own pin with its own metastable outcome. Two channels on one pad are two pins whose edges coincide, each stamped within the proved bounds. The docs do not name this case |
  | `ui_in[3]`: the UART's copy and engine input 11 | none within one stage | the copies do not meet |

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
- **The halo is clean.** The flow's macro halo is 10 um on every side. No logic cell lies inside either
  halo, only filler and decap cells.
- **Pins face the core.** Once mirrored, every signal pin is on the macro's top edge. The 9 address pins
  and the control pins sit together near the middle of the edge. The 16 read-data, 16 write-data and 16
  bit-mask pins spread across the width.
- **Tied-off pins.** The bit mask (16) and all BIST pins (46) are tied. `A_MEN`, `A_REN` and `A_DLY` are
  tied high, so each macro is enabled and reads every cycle. This is a premise for the power analysis.
  `A_WEN` is driven.
- **Wiring to the macros is asymmetric.** The table gives equivalent wire lengths: the net's extracted
  capacitance in the SPEF, divided by the routing layers' capacitance per um. This is an upper estimate,
  since coupling is included. It is not a routed length, because the artifact has no DEF.

  | | Engine 0 | Engine 1 |
  |---|---|---|
  | Address pin nets (median) | 13 um, from a `buf_2` at the macro edge | 363 um, from `buf_8` long-wire repeaters |
  | Address pin to the logic that computes it (median) | 339 um | 867 um |
  | Read-data pin to the logic that uses it (median) | 452 um | 856 um |

  The cause is a flow step of this project. `BufferSramInputs` (`librelane_plugin_sram_inputs.py`)
  buffers an SRAM input from a cell next to the pin only when its slew on the global routes exceeds
  0.3 ns. Engine 0's inputs qualified (8 of its 9 address pins). Engine 1's were already driven by the
  resizer's `buf_8` repeaters, so no buffer was added at the pin. Timing closed in the flow either way.
  The STA job reports the slack on the SRAM address and data paths at each corner.
- **Cell area** (from the GDS with the LEF outlines; it equals the flow's 598,063 um² of standard cells):
  logic 226,918 um², flip-flops 185,305, hold-fix delay cells 94,205 (5,769 cells, 16% of the non-filler
  area), buffers 63,161, tie cells 28,392, plus 509,193 um² of filler and decap. The 3,820 tie-high cells
  exist mostly because the library has no flip-flop without a reset pin. Each flip-flop's unused reset
  needs a tie.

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
- the input skew, compared with the premises below.

**Input skew against the premises.** For each input pad and each first-stage flip-flop it reaches, the
job measures the pad-to-D delay minus the clock latency at that flip-flop. It does this in the late and
the early analysis, with the flow's 5% derate and without it. The spread between two judged inputs is at
most the largest late value minus the smallest early value. It compares that spread with two premises:

- The RTL proof of the timestamps assumes **zero** skew between pins ([verdict.md](verdict.md)).
- Every contract declares a **bus skew of 5 ns** (`bus: {skew: 5ns}`). The Lean guard band
  (`formal/lean/Referee/Guard.lean`, premise `-sk <= skew <= sk`) and `tools/contract.py` allow for it.
  The on-chip spread uses part of that budget. What remains is for the board and the bus.

## Power (pending: no activity file yet)

The flow reports 19.76 mW in total: 16.56 mW internal, 3.17 mW switching and 0.037 mW leakage. That
figure has no activity file behind it (OpenSTA's default activity), and `metrics.csv` does not say which
corner it is. The power job reads a VCD from a gate-level simulation of one scenario, at each corner. It
reports:

- **annotation coverage**: how many pins took their activity from the VCD, and how many from defaults
  or propagation. The unannotated pins are listed;
- the totals, next to the vectorless figure;
- the split by block: flip-flops by RTL name, the two SRAM macros, the clock tree, and combinational
  logic assigned to the nearest flip-flop or macro it feeds. That last assignment is an approximation
  and is labelled as one;
- **the SRAM macros' share**. Each macro is enabled and reads every cycle (see above), so the SRAM's
  share is expected to be large even when the chip is idle.

Scenarios planned, each a short window of a gate-level simulation: idle after reset, the chip test with
the Player speaking I2C while the Referee judges it, a heavy Referee program, UART host traffic, and
every judge channel toggling at the fastest legal rate. No VCD exists yet. The job runs when a dispatch
names the run and artifact that hold one.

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
- **Placement of named logic.** The GDS has no instance names, and the artifact has no DEF. Distances to
  named logic are therefore equivalent wire lengths from the SPEF, not coordinates.
