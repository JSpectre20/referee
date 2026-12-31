<!---
This file is used to generate your project datasheet.
-->

## How it works

*Status of this page (31 December 2026): this is the frozen design, the chip to be submitted
(freeze record: docs/freeze.md). Submission build: run 51928981314, 60 MHz with +2.0987 ns of setup
slack at the slow corner, hold +0.1345 ns, 57.0% of the core, DRC / LVS / antenna clean, precheck, and gate-level
tests from all five power-up starts (all X, all 0, all 1, two random seeds). Simulated, gate-level
simulated and hardened; an earlier RTL ran once on an FPGA board (19 December); not yet run as a chip.*

Referee is a programmable protocol emulator and bus referee, built for the Jane Street
protocol emulator ASIC competition. Protocols are programs, not fixed logic, and the chip
can also *judge* timing on a bus it is not part of, with verdicts that are proved sound under
stated assumptions for every interval between two edges of a snapshot (`docs/verdict.md`), for traffic within a bus envelope the user must assume
(a contract or a program declares it in `bus`).

This build contains two engines of ISA v1.0 (`docs/isa-timing.md`): engine 0, the **Referee**,
which emulates and judges, and engine 1, the **Player**, which only emulates. The Player has
no snapshot, verdict block, bounds or stats; its referee instructions are inert (`trig`, `rel`,
`judge` do nothing, `tsget` gives 0, `waits` only times out). It has a CRC / parity unit instead:
a CRC or parity of up to 16 bits over the bits it sends or samples (`crcp`, `bsc`, `sho p, crc`,
branch flag Z). Each engine's program (512 words)
is in its own IHP 512x16 SRAM macro. `jmp` and `loop` reach any word; a branch (`br`, `jc`,
...) reaches the words of its own 128-word page, and the assembler turns a branch to another
page into a short jump pair (a taken branch then costs 2 cycles; it lists every such insertion,
and `.exact` blocks refuse them).
The two share the pins (one owner per pin) and the judge channels, so the Referee can judge a
bus the Player drives. 24 protocols are written as Player firmware, each with a timing contract
that the Referee judges it by (`docs/protocols.md`, index `protocols.yaml`).

- **A 30-instruction timing engine** (each engine, ISA v1.0) with a 512-word program (chip parameters;
  smaller test variants exist; image format 6), held in an IHP 512 x 16 SRAM per engine
  (`src/pmem.v`; the SRAM is addressed one cycle ahead, so fetch timing is unchanged). Every instruction takes
  exactly one cycle, except the three waits. A `set` or `sho` changes its pin exactly one
  cycle later. Two deadline registers keep schedules drift-free: DL for the schedule
  (`mark`, `waitd`) and TO for timeouts (`tmo`, `tmon`). A UART transmitter or receiver is
  16 to 18 words of firmware (`firmware/engine/`).
- **An edge-timestamp unit** on four judge channels (default `ui_in[4..7]`, input-only pads, so
  judging them cannot disturb the bus). A **snapshot** freezes every channel's timestamps
  at one instant. The trigger edge sets that instant, and edges too close to it to order are
  flagged (ORD).
- **A three-valued verdict block**: `judge` compares a measured interval with a bound written
  in ns and answers PASS, VIOLATION or INDETERMINATE (CAN'T TELL). For any two edges of one snapshot (rise, fall
  or last, the same pin or two pins) the answer is proved sound by formal proofs
  (`formal/interval.sby`), under the assumptions in `docs/verdict.md`. A PASS means the true interval between the pads' switching
  moments met the bound, and a VIOLATION means it broke it. It is the specification's interval
  only within the bus envelope (edges complete within the assumed rise / fall time, levels reach
  VIL / VIH); see `docs/writeup.md` section 3.
  **Stats** count verdicts for each of the 16 bounds (PASS, VIOLATION, INDETERMINATE and
  poisoned), and a FIFO streams them (all, or only the non-PASS ones) to the host.
  The **G pin** (global word 7) pulses a chosen unowned pin for every non-PASS verdict (or
  every VIOLATION), so a scope or logic analyser can trigger on it.
- **More reasons to say CAN'T TELL, never a wrong verdict** (ISA v1): each bound is a band
  (a stored end and a width, in 1/16 cycle), so a guard band declared for slow edges is part of the
  bound. PASS and VIOLATION must each clear the whole band by the 2-cycle measurement uncertainty;
  anything else is CAN'T TELL. A timestamp next to a level of SHORT cycles or less is flagged; a
  trigger edge within TWIN cycles of another channel's edge sets flag W, so a program can skip that
  event (SHORT and TWIN are configuration words of the image). Snapshots wait in a queue of depth 2;
  a capture that finds no free slot is counted in LOST. The engine is poisoned at RUN, by `desync`,
  and when the snapshot after a lost capture becomes the current one, and stays poisoned until
  `resync`: meanwhile every reporting `judge` answers CAN'T TELL and counts only in its own counter.
  The counters keep counting across RUN until the host clears them (`5A`).
- **Pin ownership**: a global config gives each output pin an owner and a mode (push-pull or
  open-drain). Each image carries a CRC, and RUN refuses an image that fails its CRC or
  claims a pin it doesn't own.
- **A UART host port** on the standard Tiny Tapeout UART pins: 115200 8N1 at power-up, and up
  to clock / 20 on command (3 Mbaud at 60 MHz). Commands are 4 bytes. Each reply is ACK (0x06) or NAK (0x15), then a
  data byte (for a NAK always the command byte); the verdict drain sends more.

`e` is the engine: 0 = Referee, 1 = Player.

| Command | Bytes | Effect |
| --- | --- | --- |
| Identify | `49 00 00 00` | reply `06 52` |
| Write global word | `47 addr hi lo` | addr 0..7; only while both engines are halted |
| Engine bank | `48 e op bank` | op 1: set engine e's bank (0..3) = the top 2 bits of its 10-bit image address for the following `57` / `77` / `72`; op 0: read it. Reply data = the bank. Reset sets 0; RUN does **not** change it (host addressing state) |
| Write engine word | `57 addr hi lo` / `77 addr hi lo` | `57` the Referee, `77` the Player; image address = bank x 256 + addr; image format 6, P = 512 program words: program 0..P-1, bounds P..P+31, claimed pins P+32, configuration P+33..P+38 (0..550); only while that engine is halted |
| Read word | `72 sel addr part` | sel 0 global / 1 + e engine e (address = its bank x 256 + addr); engine image address 1023 (bank 3, addr `FF`) = that engine's computed CRC (global: addr `80` + e = the global CRC engine e computed); part 0 low / 1 high byte |
| Expected CRC | `43 sel hi lo` | sel 0 global / 1 + e engine e |
| Run / halt | `52 e 01 00` / `52 e 00 00` | RUN answers after the image check (8 + P + 39 = 559 cycles, ~9.3 us at 60 MHz): ACK only if it passed |
| IN push / OUT pop | `50 e byte 00` / `70 e 00 00` | byte FIFOs between host and firmware, 4 bytes each way per engine (push NAK when full, pop NAK when empty). They survive HALT, a load and RUN; only a reset clears them, so a new program takes bytes still queued as its own (`referee_host.py load2 --fresh` empties them first) |
| Verdict drain | `44 00 max 00` | Referee only; reply `06 n`, then n 16-bit slots, high byte first |
| Stats latch / read / clear | `53 00 slot 00` / `73 00 idx part` / `5A 00 slot 00` | Referee only; any bound slot 0..15; idx 0..5 = PASS, VIOLATION, INDETERMINATE (CAN'T TELL) and poisoned counts (idx 5), min and max m (bounds 0..3 only; 0 for 4..15) |
| Lost triggers | `4C 00 op 00` | Referee only; op 1 also clears |
| Baud | `42 hi lo 00` | UART bit period in clock cycles (20 = 3 Mbaud at 60 MHz), after the reply |
| Status | `51 e sel 00` | sel 0: engine e's {running, S, CRC_FAIL, PIN_FAULT, IN_UNDERRUN, VERDICT_OVF, OUT_OVF, NI}, read-and-clear; sel 2: {PC_FAULT, 0000000}, read-and-clear (a taken jump past the program; it can't happen with 512-word engines, only in the smaller test variants); sel 3 (engine 0 only): {0000, missed[3:0]}, bit i = judge channel i saw a pulse only one clock sample long, and nothing on that channel is judged until the Referee's next RUN. Reading sel 3 clears nothing |

Pins: `uio[0..7]` are engine pins 0..7 (input, push-pull or open-drain). `uo_out[0..3]` and
`uo_out[5..7]` are engine pins 8..14 (push-pull). `uo_out[4]` is the host UART TX, which no
engine can ever drive. Each pin has one owner (none, Referee or Player) in the global config,
and RUN refuses an image that claims a pin its engine doesn't own, so two engines never drive
one pin. A pin is driven only once its owner's RUN check has passed, and a write to the global
config releases every engine pin again until the next check passes (`uo_out` pins then read 0:
they cannot float). A halted engine keeps its push-pull levels as long as the config stays; HALT and a passed RUN check
release its open-drain pins.
Global word 7 = {enable[15], viol_only[14], length - 1 [7:4], pin[3:0]} configures the G pin: the
pin must be configured owner 3 (no engine) and push-pull, else both RUN checks refuse; it is
driven only once the Referee has run (since reset, and since the last global-config write).

**A blinded channel.** A pulse on a judge channel that only one clock sample sees (up to 33 ns) stops all judging
that needs this channel until the next RUN of the Referee: such rules answer CAN'T TELL or nothing, never a
wrong verdict. `python3 tools/referee_host.py --port ... health CONTRACT` asks the chip (UNKNOWN if it cannot say);
`recover` halts and re-runs the Referee and keeps the counters. When both engines share a line, start the Player first
(`load2 --run` does): a push-pull pin is high for one clock when its engine starts.

## How to test

Set the project clock to 60 MHz (the clock in `info.yaml`; the power-up 115200 baud and the
firmware timing depend on it). Connect a 3.3 V serial port at 115200 baud to `ui_in[3]`
(chip RX) and `uo_out[4]` (chip TX); the demo board's microcontroller can act as the host.
Then, from a PC:

```bash
python3 tools/referee_host.py --port /dev/ttyUSB0 id
python3 tools/referee_host.py --port /dev/ttyUSB0 load firmware/engine/uart_tx.s --pin 0:pp --run
```

The second command assembles the UART transmitter, gives the engine `uio[0]` (push-pull),
loads both images with their CRCs and runs it. Bytes pushed into IN (`50 00 byte 00`) come
out of `uio[0]` at 115200 baud while `ui_in[0]` (CTS) is low.

To referee a bus, load `firmware/engine/setup_oracle.s` (or `i2c_setup_referee.s`) and feed
the data and clock lines to `ui_in[4]` and `ui_in[5]`. Then read the verdicts:

```bash
python3 tools/referee_host.py --port /dev/ttyUSB0 load firmware/engine/i2c_setup_referee.s --run
python3 tools/referee_host.py --port /dev/ttyUSB0 drain
python3 tools/referee_host.py --port /dev/ttyUSB0 stats 0
```

To drive a bus from the chip, load a bit-serial controller and talk through it. The I2C
controller (at most 400 kHz: 392 kHz at 60 MHz without stretching; open-drain SCL on `uio[2]`, SDA on `uio[3]`; clock stretching honoured up to 1023 x 16 cycles per clock, 273 us at 60 MHz, then the controller releases the bus and halts)
and the SPI controller (1 MHz, modes 0-3: `spi_cpha0.s` for modes 0/2, `spi_cpha1.s` for 1/3,
CPOL set with `--equ`; SCK `uio[4]`, MOSI `uio[5]`, CS `uio[6]`, MISO `uio[7]`):

```bash
python3 tools/referee_host.py --port /dev/ttyUSB0 load firmware/engine/i2c_controller.s --pin 2:od,3:od --run
python3 tools/referee_host.py --port /dev/ttyUSB0 i2c-write 50 10 a5 3c
python3 tools/referee_host.py --port /dev/ttyUSB0 i2c-read 50 10 2
python3 tools/referee_host.py --port /dev/ttyUSB0 load firmware/engine/spi_cpha0.s --pin 4:pp,5:pp,6:pp --equ CPOL=1 --run
python3 tools/referee_host.py --port /dev/ttyUSB0 spi 9f 00 00 00
```

The same controllers run on the Player (`--engine 1`), and the Referee can then judge the bus
it drives: route judge channels to `uio_in` with `--mux` (here channel 0 = SDA = `uio_in[3]`,
channel 1 = SCL = `uio_in[2]`):

```bash
python3 tools/referee_host.py --port /dev/ttyUSB0 load2 firmware/engine/i2c_setup_referee.s firmware/engine/i2c_controller.s --pin1 2:od,3:od --mux 0:uio3,1:uio2 --run
python3 tools/referee_host.py --port /dev/ttyUSB0 --engine 1 i2c-write 50 10 a5 3c
python3 tools/referee_host.py --port /dev/ttyUSB0 stats 0
```

Each engine has an output and an input shift register, so a byte goes out while another comes in.
The host sends each data byte after a marker byte (`X` for I2C, 0 for SPI, whose frame ends with
0xFF) and gets the 8 samples back as one OUT byte (`referee_host.serial_byte`).

## External hardware

A 3.3 V USB-serial adapter (or the demo board's RP2350 as host) for the command port.
To referee a bus, wire its lines to `ui_in[4..7]`, for example an I2C bus's SDA and SCL.
To drive one, use `uio[2..3]` (I2C, with external pull-ups) or `uio[4..7]` (SPI).
