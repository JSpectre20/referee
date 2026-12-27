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
Tools: Yosys and ABC (`yosys-abc`), as in the OSS CAD Suite. It takes about 17
minutes (the proof itself about 3; most of the rest is the three controls) and
about 1.5 GB of memory.

## What it does

1. **Both designs in one miter.** Yosys reads the RTL as written (`prep`: no
   synthesis passes) and the netlist with each cell replaced by its logic
   function from the liberty file. The SRAM macros are black boxes in both; they
   become ports (`expose -evert`), so their pins are compared and their read data
   is one free input shared by both designs. `miter -equiv` compares every output.
2. **From reset.** Each design is simulated for 8 cycles with `rst_n` low, and
   the state it reaches is its starting state. The only flip-flops without a
   reset are storage that is written before it is read (bounds, FIFO data,
   claims); they start at 0 in both designs.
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
   running; `guard.py --check-control`). And `mutate.py` plants three faults, one at a time: two
   output pins' drivers swapped; the NAND2 / NOR2 / inverter nearest to engine
   0's program-memory address bit 0 replaced by its complement (the engine's
   read address is live right after reset; the output pins are constant until
   the host has configured the chip over the UART, thousands of cycles later);
   and an SRAM address pin swapped with the macro's enable. Each must fail the
   proof, and a bounded search (`bmc3`, 100 cycles) must find the input sequence
   that shows the difference. If a control passes, the check is broken and
   `run.sh` fails.

`run.sh` exits 0 only if the invariant, the equivalence and the start states
pass and every control is caught. It prints the SHA-256 of the netlist, the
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
- **Storage start values.** The storage without a reset starts at 0 in both
  designs, and the proof holds for that start: scorr's candidate pairs and its
  base case both come from it. Other start values (the chip powers up with
  random ones) are covered by the gate-level tests' random power-up starts, not
  by this proof.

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
PASS  invariant : the four one-hot state registers are one-hot after reset (35s)
PASS  equivalent: RTL == netlist, every output and SRAM pin, every cycle after reset (289s)
PASS  start     : the guarded and the unguarded netlist start in the same state (3782 flip-flops)
PASS  control   invariant: a wrong grouping of the registers is not proved, as it must be (28s)
PASS  control   pins_swap: difference found, as it must be (in frame 0, 191s)
PASS  control   gate_type: difference found, as it must be (in frame 0, 244s)
PASS  control   sram_addr: difference found, as it must be (in frame 0, 236s)
```
