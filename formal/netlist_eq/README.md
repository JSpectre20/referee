# Netlist equivalence: the hardened chip is the RTL

`run.sh` proves that the gate-level netlist Tiny Tapeout's hardening produced
(`tt_submission/tt_um_shreyansh_referee.v`, the netlist that goes on the chip)
and the RTL in `src/` give the same value on every output pin, in every clock
cycle after reset, for every sequence of inputs. The pins of the two SRAM macros
(the engines' program memories) count as outputs too: address, data, write and
enables are compared every cycle, and both designs read the same data back.

```
formal/netlist_eq/run.sh <netlist.v> <sg13cmos5l_stdcell.lib> [workdir]
```

The liberty file is the PDK's standard-cell library at the commit named in
`tt_submission/pdk.json` (any corner: only the cells' logic functions are read).
Tools: Yosys and ABC (`yosys-abc`), as in the OSS CAD Suite. It takes about 15
minutes (the proof itself about 3-5; most of the rest is the controls) and
about 1.5 GB of memory.

To check the netlist of one named hardening run, and nothing else:

```
formal/netlist_eq/from_run.sh <gds run id> [workdir]
```

`from_run.sh` does the following, and stops at the first failure:

1. It downloads only that run's `tt_submission` artifact. Its SHA-256 must equal the digest GitHub recorded for it.
2. The artifact's `src/*.v` must equal this checkout's. Then every file git tracks under `src/`, and `info.yaml`, must be in the artifact with the same bytes (`provenance.py`; only the two files the flow writes there itself may be extra). Five planted differences must each be reported: one byte of `info.yaml`, `src/config.json`, `src/pdn_cfg.tcl` and `src/project.v`, and an extra file.
3. It fetches the liberty file at the PDK commit in the artifact's `pdk.json`.
4. It runs `run.sh` on the artifact's netlist.

It writes `summary.json` with the run, both commits, the digest, the hashes and the result. Its RTL hash is of `src/*.v` in C-locale order (`LC_ALL=C`), as in `docs/freeze.md`. It accepts only a successful run of this repository's gds workflow, and refuses a workdir that is not empty. CI runs the same script by hand, as `gh workflow run netlist_eq.yaml --ref <branch> -f run_id=<id>` (`.github/workflows/netlist_eq.yaml`, OSS CAD Suite pinned). GitHub can dispatch a workflow only once its file is on the default branch. That run keeps `summary.json` and the log as an artifact.

## What it does

0. **Clocks and asynchronous resets, on the netlist itself** (`clocks.py`). The
   proof below converts both designs to AIGER, which gives every flip-flop one
   implicit clock: a flip-flop clocked by anything else, or an asynchronous
   reset that is not tied off, would be invisible to it. So before the proof,
   the netlist is read with the cells' liberty functions, flattened and
   constant-folded (buffers and tie cells disappear), and every sequential cell
   must be a positive-edge flip-flop clocked by `clk`, with its asynchronous
   reset tied to the inactive constant; both SRAM macros must be clocked by
   `clk`; and the number of flip-flops must equal the number of flip-flop cells
   in the netlist file (every sequential cell of the library counted: flip-flops,
   latches, clock gates). A combinational loop (a latch built from gates) is
   reported too (`check -assert`).
1. **Both designs in one miter.** Yosys reads the RTL as written (`prep`: no
   synthesis passes) and the netlist with each cell replaced by its logic
   function from the liberty file. The SRAM macros are black boxes in both; they
   become ports (`expose -evert`), so their pins are compared and their read data
   is one free input shared by both designs. `miter -equiv` compares every output.
2. **From reset.** Each design is simulated for 8 cycles with `rst_n` low, and
   the state it reaches is its starting state. The only flip-flops without a
   reset are storage (bounds, FIFO data, claims); they start at 0 in both
   designs. The host can read the bounds and claims of a halted engine before it
   has written them, so this is a real assumption, not a formality (see the
   limits below).
3. **The proof.** ABC's `scorr` (register correspondence: it finds which
   registers and signals of the two designs are equal and proves it by induction)
   reduces the miter's output to constant 0: no input sequence makes the designs
   differ. No register is paired by name, so registers that synthesis renamed
   or merged need no hand mapping (the re-encoded ones need the next step).
4. **Four re-encoded state machines.** Synthesis re-encoded four small state
   registers of the RTL as one-hot: the UART receiver's state, the snapshot's
   capture stage, and each engine's halted / checking / running state. In states
   that are never reached (no bit or two bits set) the netlist and the RTL may do
   different things, and an induction has to exclude those states first.
   `guard.py` gives the netlist's readers of these registers a guarded value: the
   register if it is one-hot, else its reset code. On one-hot codes that is the
   identity, and step `invariant` proves on the netlist itself (unguarded) that
   the registers are one-hot in every state reachable after reset. So the guarded
   netlist, which `equivalent` proves equal to the RTL, behaves exactly like the
   netlist. That argument needs the guarded and the unguarded netlist to start in
   the same state; step `start` compares the start values of all their
   flip-flops.
5. **Negative controls.** The invariant must not be provable for a wrong
   grouping of the registers (engine 0's halted and checking with engine 1's
   running; `guard.py --check-control`). `mutate.py` plants six faults, one at
   a time. Two are structural and must be reported by step 0 for the right
   reason and nothing else: one storage flip-flop clocked by `ui_in[0]`, and the
   same flip-flop's asynchronous reset wired to `rst_n`. Four are logic faults:
   two output pins' drivers swapped; the NAND2 / NOR2 / inverter nearest to
   engine 0's program-memory address bit 0 replaced by its complement (the
   engine's read address is live right after reset; the output pins are
   constant until the host has configured the chip over the UART, thousands of
   cycles later); an SRAM address pin swapped with the macro's enable; and a
   delayed fault: the gate nearest to the D input of the host port's
   read-address flip-flop (it holds its value every cycle and feeds that address
   bit) complemented, outside the address pin's combinational cone, so it can
   show only after the flip-flop has taken the wrong value. Each logic fault
   must fail the proof, and a bounded search (`bmc3`, 100 cycles) must find the
   input sequence that shows the difference, no earlier than the cycle the fault
   is built for. If a control passes, the check is broken and `run.sh` fails.

`run.sh` exits 0 only if the clock check, the invariant, the equivalence and the
start states pass and every control is caught. It prints the SHA-256 of the netlist, the
liberty file and the RTL it checked.

## What it does not cover

- **Timing.** Equal logic, cycle for cycle; that the netlist meets its clock is
  static timing analysis, in the hardening run.
- **The cells' transistors and the layout.** The cells are taken as their
  liberty logic functions. Layout against netlist is the hardening's LVS check.
- **Before reset.** `rst_n` passes a 2-flop synchronizer, so the rest of the
  chip is reset at the third clock edge after `rst_n` falls; the claim starts
  from the cycle after that reset has acted. The gate-level tests in CI cover
  power-up from all-X, all-0, all-1 and random flip-flop values.
- **The SRAM macros' contents.** They are black boxes; the read data is free
  and the same for both designs. IHP's macro and its model are outside the
  proof.
- **Storage start values.** The storage without a reset (an engine's bounds
  and claims, the FIFO data) starts at 0 in both designs, and the proof holds
  for that start: scorr's candidate pairs and its base case both come from it.
  The host can read bounds and claims before writing them, so with other start
  values (the chip powers up with random ones) such a read is not covered by
  this proof. The gate-level tests start from random flip-flop values, but none
  of them reads that storage before writing it.

## Result

27 December 2026, on the netlist of the freeze RTL. The netlist is the same file
(SHA-256 `a96f34b84b968ef8550629ea99d47553cc8bf972dfe9d3b32b52c040bffd956b`)
in the freeze hardening run 50905303570 (LibreLane 3.1.0rc1) and in run
51928981314 (LibreLane 3.1.0); both use the PDK at commit `e73adb40`. Liberty
file: `sg13cmos5l_stdcell_typ_1p20V_25C.lib` at that commit. Yosys 0.70+16.

```
netlist  a96f34b84b968ef8550629ea99d47553cc8bf972dfe9d3b32b52c040bffd956b
liberty  34163f3e7de9f854afac57332ba06f1739b78e7ac35660a8a5ddd39c570124ad
RTL      15c998853d81caebc3260e3c062030a9c3d623a6219555942572a04f92af1297  src/*.v
PASS  clocks    : 3782 flip-flops, 2 SRAM macros, 0 problems: every flip-flop on clk, no asynchronous reset in use
PASS  invariant : the four one-hot state registers are one-hot after reset (27s)
PASS  equivalent: RTL == netlist, every output and SRAM pin, every cycle after reset (160s)
PASS  start     : the guarded and the unguarded netlist start in the same state (3782 flip-flops)
PASS  control   invariant: a wrong grouping of the registers is not proved, as it must be (19s)
PASS  control   pins_swap: difference found, as it must be (in frame 0, 158s)
PASS  control   gate_type: difference found, as it must be (in frame 0, 156s)
PASS  control   sram_addr: difference found, as it must be (in frame 0, 162s)
PASS  control   delayed: difference found, as it must be (in frame 2, 206s)
PASS  control   clock_pin: the structural check reports it, as it must (_62021_: clocked by [3530])
PASS  control   reset_pin: the structural check reports it, as it must (_62021_: asynchronous reset/set is [3532])
```
