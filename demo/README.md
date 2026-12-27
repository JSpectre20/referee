# The browser demo

[`dist/referee-demo.html`](dist/referee-demo.html) is one file (under 1 MB) with everything inside: open it from
a folder, or serve it as it is. It loads nothing from the network.

**What it shows.** Drag the end of a pulse and the chip answers PASS, VIOLATION or CAN'T TELL. Two different
pulses that look the same to any 60 MHz clock. A thousand random pulses, judged by the chip and by a checker that
must say yes or no. All 24 protocols, spoken by one engine and judged by the other, with every edge there to be
pulled out of place. The same run on the placed layout.

**What is real.**

| On the page | Where it comes from |
| --- | --- |
| Every verdict | the counters of the chip's own Verilog (`../src/*.v`, unchanged), compiled with Verilator to WebAssembly |
| The two program memories | IHP's SRAM macros are layouts, so `../fpga/rtl/sram_512x16_fpga.v`, the FPGA build's model, stands in |
| Programs and timing rules | `../firmware`, `../contracts`, `../tools/contract.py`; loaded over the chip's serial port at 3 Mbaud |
| Other devices on the wires | the device models of `../test/tools`, recorded once by `tools/scenarios.py` and played back cycle by cycle |
| The yes-or-no checker | counts the clock samples of the pulse and compares with the limit (`app.js`) |
| The die | wires, flip-flop positions and names from the routed DEF and netlist of `gds` run 51928981314 (`tools/diemap.py`, `tools/wires.cpp`); 3,721 of 3,782 flip-flops (the rest have no register of that name in the Verilog, mostly state machines synthesis encoded again) |

**What is ideal.** The clock is exact, edges are square and a sample is never metastable. It is a simulation of the
design, not a measurement of a chip.

## Build

Needs Verilator, a C++ compiler, [Emscripten](https://emscripten.org), Node, and the Python packages of
`../test/requirements.txt`.

```bash
python3 demo/build.py                 # native, wasm, data, page: about a minute
```

`build/` is not kept in the repository; `dist/` is.

## Check

```bash
node demo/test/runs.mjs               # the page's chip against the runs that the tests' own decoders accepted
python3 demo/test/icarus.py uart      # the same chip in Icarus Verilog with IHP's SRAM model: every output, every cycle
CHROME=... node demo/test/page.mjs    # the page in a real browser, used as a visitor would (needs playwright-core)
```

- `runs.mjs`: 25 runs, every pin in every cycle and every counter equal; each of 2,620 drawn verdicts lies on real
  edges, exactly as long as the chip measured; 24,000 random pulses at 12 limits, none answered wrong.
- `build.py data` refuses a run in which a rule is broken, an event is lost or the other end reads something else.

## Files

`sim/chip.cpp` the chip, its clock, its serial host and its wires. `web/engine.js` drives it. `web/app.js` draws.
`tools/scenarios.py` the 25 runs. `tools/pack.py` makes the one file. Fonts: Archivo and Martian Mono (SIL Open Font
License, in `web/fonts`). The compiled chip contains Verilator's runtime (LGPL-3.0 or Artistic-2.0).
