# The Hardcaml twin

The chip's two measurement blocks, written a second time in
[Hardcaml](https://github.com/janestreet/hardcaml) (Jane Street's OCaml hardware
library), and proved **logically equivalent** to the Verilog on the chip:

| Twin | Chip block | What it does |
|---|---|---|
| [`src/verdict.ml`](src/verdict.ml) | [`src/verdict.v`](../src/verdict.v) | the three-valued rule: PASS, VIOLATION or CAN'T TELL from an interval and a bound |
| [`src/edge_ts.ml`](src/edge_ts.ml) | [`src/edge_ts.v`](../src/edge_ts.v) | the edge-timestamp unit: synchronizer, rise / fall pulses, timestamps, stale / missed / seen flags |

The chip itself is still built from the Verilog. The twin is a second
description of the two blocks every timing verdict rests on, in a different
language, with a machine check that both say the same thing.

## What it gives, and what it doesn't

- **The formal proofs apply to the twin as far as they apply to the chip.**
  The proofs in `formal/verdict.sby`, `formal/edge_ts.sby` and (since 15 December, at 16-bit
  timestamps) `formal/interval.sby` were made on the
  Verilog, some at the chip's sizes (the combinational verdict theorem `comb`)
  and most at smaller sizes (6-bit timestamps, 4 or 8 ticks per cycle). The
  twin is proved equivalent at the chip's sizes **and** at every size those
  proofs use, so each proof holds for the twin at exactly the sizes it holds
  for the Verilog. (The 6-bit proofs of `verdict.sby` cover
  the chip's 16-bit timestamps only by a scaling argument; `interval.sby` is proved
  at 16 bits and needs none.)
- **A second description, not an independent design.** Each twin was written
  from the rule it implements, in Hardcaml's style (signed comparison
  operators instead of hand-built sign extension, a list of per-pin latches
  instead of a `generate` loop). But it follows the Verilog's structure and
  names on purpose (`s1`, `s2`, `s3`, `warm`, `lo`, `hi`, ...), so it catches
  slips made in one version, not mistakes made the same way in both.
- **An executable statement of the rule in OCaml.**
  [`test/test_verdict.ml`](test/test_verdict.ml) states the verdict rule as
  plain integer arithmetic and checks the twin against it on 20,000 random
  inputs in Hardcaml's simulator.

## The equivalence check

[`equiv/run.sh`](equiv/run.sh) runs Yosys on the generated Verilog in [`gen/`](gen/).

| Check | Method | Sizes |
|---|---|---|
| guard | the chip's `verdict` and `edge_ts` instances (`src/engine.v`, `src/engine_sys.v`), and the formal harnesses and `.sby` files, still use the sizes the twins are built for; otherwise the script fails | chip and proofs |
| `verdict_hc*` = `src/verdict.v` | miter + SAT: equal outputs for **every** input (for the chip: 2^49 input combinations, proved, not sampled) | chip; and K = 4 / 8 ticks per cycle, each with both rule variants (the proofs' sizes) |
| `edge_ts_hc_n4`, `edge_ts_hc_n2` = `src/edge_ts.v` | 1. a miter of every output, both designs reset in cycle 1, then any inputs every cycle (pins, `now`, `clear`, `rst_n`); `sat -tempinduct` proves the outputs equal in every cycle (base case from reset plus an induction step). 2. A second opinion: `equiv_make` / `equiv_induct` on the outputs and the state matched by name | 4 pins, 16-bit timestamps (chip); 2 pins, 6-bit timestamps (the proofs) |
| negative controls | twins with one deliberate bug must be reported different by every method, with a real counterexample or unproven points in the tool's log (an error or a step limit does not count): the sharp VIOLATION test of a minimum bound weakened (`verdict_hc_mut`); falling edges stamped one cycle late (`edge_ts_hc_n4_mut`); pin 3's rise timestamp turning stale a cycle late, a bug only at the wrap on one pin (`edge_ts_hc_n4_mut2`) | chip |

The whole script takes about 4 minutes (the chip-size proof from reset is
most of it).

## Run it

Needs OCaml 4.14 with opam (and GMP: `libgmp-dev`), and the OSS CAD Suite
(Yosys) on `PATH`. Hardcaml v0.16 is the last release for OCaml 4.14 (its ppx
is `ppx_deriving_hardcaml`; v0.17 needs OCaml 5).

```bash
opam install hardcaml.v0.16.0 ppx_deriving_hardcaml.v0.16.0 ppx_jane.v0.16.0 stdio.v0.16.0 dune
```

```bash
cd hardcaml && dune build && dune runtest
```

```bash
cd hardcaml && dune exec bin/gen.exe -- gen && git diff --exit-code gen
```

```bash
hardcaml/equiv/run.sh
```

The third command regenerates the Verilog and checks it matches the committed
copy in `gen/`, so the equivalence check (which needs only Yosys) runs on what
the OCaml produces. CI runs all of it by hand:
[`.github/workflows/hardcaml.yaml`](../.github/workflows/hardcaml.yaml).

## Limits

- Only the two measurement blocks have a twin. The engines (fetch, decode,
  the snapshot queue, the host port) stay Verilog only.
- The equivalence is at the RTL level. It says nothing about the hardened
  netlist; the gate-level tests in the `gds` workflow cover that for the Verilog.
