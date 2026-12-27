# The browser demo

[`dist/referee-demo.html`](dist/referee-demo.html) is one file (under 1 MB) with everything inside: open it from
a folder, or serve it as it is. It loads nothing from the network.

**What it shows.** Drag the end of a pulse and the chip answers PASS, VIOLATION or CAN'T TELL. Two different
pulses that look the same to the chip's clock. A thousand random pulses, judged by the chip and by a checker that
must say pass or fail, with a threshold you can set. All 24 protocols (some in one role or direction only), spoken by one engine
and judged by the other: pull an edge on a judged wire out of place and see what a decoder reads and what the chip says.
The address keeps what you typed and pulled, and the run can be saved as a VCD file. The same run on the placed layout.

**What is real.**

| On the page | Where it comes from |
| --- | --- |
| Every verdict | whichever counter moved in the chip's own Verilog (`../src/*.v`, unchanged), compiled with Verilator to WebAssembly |
| The two program memories | IHP's SRAM macros are layouts, so `../fpga/rtl/sram_512x16_fpga.v`, the FPGA build's model, stands in |
| Programs and timing rules | `../firmware`, `../contracts`, `../tools/contract.py`; loaded over the chip's serial port at 3 Mbaud. The UART run sends one byte before its trace starts, so that the Referee has seen every edge on the screen. The first load is done when the page is built (`tools/boot.mjs`); the page starts from the state after it |
| The ruling after a pull | PASS, VIOLATION and CAN'T TELL are the chip's; the page chooses which of them to show. It calls a pulled edge good only if every rule that judged it before passes it at its new place, no edge of another judged wire is within 200 ns, and no event was lost. Otherwise it says there is no verdict |
| Other devices on the wires | the memory on I2C and the device on SMBus are a small live model in `sim/chip.cpp`; the others (CAN, 1-Wire, DHT22, DYNAMIXEL) are the models of `../test/tools`, recorded once by `tools/scenarios.py` and played back cycle by cycle: they do not react to a pull, and the page says so |
| The binary checker | counts the high clock samples of the pulse and passes it from a number the visitor sets, 15 at first (`app.js`); it sees the samples the chip sees |
| The die | wires, flip-flop positions and names from the routed DEF and netlist of `gds` run 51928981314 (`tools/diemap.py`, `tools/wires.cpp`); 3,721 of 3,782 flip-flops (the rest have no register of that name in the Verilog, mostly state machines synthesis encoded again) |

**What is ideal.** On the first screen, in the two pulses and in the protocols the clock is exact, edges are square
and a sample is never taken in mid-change. The thousand calls use a rougher wire (`realPulse` in `web/engine.js`, a
simpler form of the model in `../tools/sweep.py`: straight edges, no clock error): edges up to 5 ns slow, pads that switch anywhere from 24 to 61 % of the supply, up to
5 ns between two edges' delays, and samples just after a change that may still see the old level. That is the bus
`contracts/pulse.yaml` declares, so the truth there is the interval at the data sheet's levels. All of it is a
simulation of the design, not a measurement of a chip.

## Build

Needs Verilator, a C++ compiler, [Emscripten](https://emscripten.org), Node, and the Python packages of
`../test/requirements.txt`.

```bash
python3 demo/build.py                 # native, wasm, data, page: about a minute
```

`build/` is not kept in the repository; `dist/` is. The build is repeatable: with Verilator 5.053, Emscripten 7.0.5 and
Python 3.12 the same sources give the same file, so `python3 demo/build.py && git diff --exit-code demo/dist` shows
whether `dist/` is up to date. It wants a full clone (the page names the revision of `../src`) and no uncommitted change
in `../src`.

## Check

```bash
node demo/test/runs.mjs               # the page's chip against the runs, and against the truth: half a minute
CHROME=... PLAYWRIGHT=... node demo/test/page.mjs   # the page in a real browser, used as a visitor would: a minute
python3 demo/test/icarus.py all       # the same chip in Icarus Verilog with IHP's SRAM model: about eight minutes
```

- `build.py data` refuses a run in which a rule is broken, an event is lost, or the content read back off the wires by a
  decoder is not what was sent. For the VGA run it checks the sync pulse and the line; the frame is a shortened one.
- `runs.mjs`: 25 runs, every pin in every cycle and every counter as in the build's own native run. 2,713 verdicts are drawn: 121
  CAN'T TELL and 2,592 PASS. Every PASS names two edges that are on the wires where the page draws them (four edges are
  from before the trace and are not looked at), 2,581 are exactly as long as the chip measured, 11 are past its 273 µs range.
  For each of the 101 limits, the answers change from VIOLATION to CAN'T TELL to PASS where the margins say, and
  1,000 to 4,000 random pulses close to it get no wrong answer: 137,000 on the ideal wire, 137,000 on the rougher one.
- `icarus.py all`: from reset and a full load on, 17,171,914 clock cycles, no difference in any
  of the 25 runs (27 December 2026). Compared in every cycle: `uo_out`, `uio_oe`, and
  `uio_out` on each pad the chip drives.
- `page.mjs`: 206 checks, headless Chrome, from 320 to 1,920 pixels wide. Not tried: Safari, Firefox, a real phone,
  a screen reader.
- The tests were tested: 25 planted faults (swapped words, colors and signs, a limit that is another, a hidden lost
  event, a chip that never answers ...) are each caught by `runs.mjs` or `page.mjs`, and one in the shared pins by
  `icarus.py`.

## Files

`sim/chip.cpp` the chip, its clock, its serial host and its wires. `web/engine.js` drives it. `web/app.js` draws.
`tools/scenarios.py` the 25 runs. `tools/pack.py` makes the one file. `web/licenses.txt` the licenses of what
is inside the file (Verilator's runtime, Emscripten's libraries, the fonts Archivo and Martian Mono); the page shows it.
