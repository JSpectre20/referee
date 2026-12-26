# Referee on the PolarFire SoC Discovery Kit

*Status (19 December 2026): **built with Libero 2026.1 and run on the board.** The chip answers
over the USB-UART, loads both engines' programs (CRC checked), runs them, and judged real I2C
traffic driven by its own Player on the header pins ("First board run" below). Not yet done on
the board: the run with external pull-ups and an I2C device, and the capture cross-check of
step 6. **The bitstream of that run is older than the freeze RTL: build and program again (steps 2
and 3) before an evidence run.** `src/` here is the freeze RTL; it has been simulated in this board
design (`sim/run.sh`), not yet built with Libero.*

## First board run (19 December 2026)

The chip in this run was the RTL of commit `7cabaec`, before the last change to the chip (the
read-only missed-edge flags of the freeze RTL). The timing and resource numbers are that build's.

| Check | Result |
| --- | --- |
| Libero 2026.1 build (`build.tcl`) | no errors; derived clocks 60 MHz and 240 MHz as intended |
| Timing, all three corners | 60 MHz setup **+7.755 ns** (slow corner); 240 MHz setup **+0.125 ns**; hold +0.080 ns and +0.075 ns (fast corner); **no violations** |
| Resources (Libero) | 10,045 4LUT (10.7 %), 5,397 DFF (5.8 %), 37 LSRAM (12 %), 32 uSRAM |
| Programming over USB | PROGRAM PASSED (about 1 minute) |
| Identify, raw bytes on the UART | `49 00 00 00` answered `06 52` |
| `referee_host.py id` / `status`, both engines | `Referee`; status clean |
| `load2 i2c_setup_referee_raw.s i2c_controller.s --pin1 2:od,3:od --run` | loaded, CRC passed, both engines running |
| `--engine 1 i2c-write 50 10 a5 3c`, no device, only the FPGA's weak pull-ups | `NACK after 0 bytes` (expected: nothing at 0x50) |
| `stats 0` (the Referee's tSU;DAT check at every SCL rise) | **10 PASS, 0 VIOLATION, 0 CAN'T TELL**, 0 poisoned |

Board facts learned on the way: **DIP1 is active low** (the switch off reads 1; `pf_top.v` and
`pins.pdc` now use `DIP1_N`); the LEDs are active high; the fabric UART is FTDI interface D, which
Windows named **COM13** here (interfaces B, C, D appear as three COM ports; A is the programmer).
The first test design in `blinky/` built and ran the same day.

This build puts the Referee chip (`src/`, the RTL that hardens for Tiny Tapeout, unchanged) in
the FPGA fabric of Microchip's **PolarFire SoC Discovery Kit** (MPFS095T-1FCSG325E), at its own
**60 MHz** clock, with its host protocol unchanged. It does the same job as the Zynq build in
`fpga/` (`fpga/README.md`), on a board you already have:

- the PC talks to the chip with `tools/referee_host.py` through the board's USB-UART;
- the chip judges a **real I2C bus** on the Raspberry Pi header: its own Player drives the bus
  (or any I2C device you wire to the header does), its Referee judges every SCL rise;
- a **capture core** (`fpga/rtl/cap_core.v`, plain Verilog, works on any FPGA) records the
  bus pins at **240 MHz** (4 x the chip clock) and dumps them over the same USB-UART;
  `tools/ila_check.py` then checks every chip verdict against that independent, finer record,
  exactly as it checks a ZedBoard run.

The RISC-V cores of the board (the MSS) are not used: everything is in the fabric.

```
 PC ── USB-C (FTDI, interface D) ── UART_RX / UART_TX ──┬─ chip host port     (DIP1 off)
                                                         └─ capture core       (DIP1 on)
 50 MHz oscillator ── PLL ── 60 MHz ── chip clk
                          └─ 240 MHz ── capture
 Pi header pin 5 (SCL) / pin 3 (SDA) ── open-drain I2C bus: the chip's Player (uio[2], uio[3]),
                                        any external I2C device; the chip's Referee judges the pads
```

| File | What |
| --- | --- |
| `build.tcl` | Libero batch script: project, cores, sources, constraints, synthesis, place and route, timing, programming data, FlashPro Express job |
| `components/PF_CCC_C0.tcl` | the PLL: 50 MHz in, 60 MHz (chip) and 240 MHz (capture) out |
| `components/PF_INIT_MONITOR_C0.tcl` | holds the chip in reset until the device has finished starting up |
| `pins.pdc` | every pin, copied from Microchip's Discovery Kit reference design (sources in its header) |
| `timing.sdc` | timing constraints added to the PLL's clocks |
| `rtl/pf_top.v` | the board top: PLL, reset, the UART switch, the pads, the chip, the capture, LEDs |
| `../rtl/cap_core.v` | the capture core (vendor-neutral; its dump format is in its header) |
| `cap_dump.py` | arm / stop / dump the capture; converts the dump to the CSV `tools/ila_check.py` reads |
| `board_run.py` | the guided evidence run of step 6: load, capture armed on the first SCL fall, traffic, dump, `run.json`, `ila_check.py --strict` |
| `libero.bat`, `program.tcl` | run a Libero script with the licence set; program a built project without rebuilding |
| `blinky/` | a first test design: LEDs, DIP1, a hello and an echo over the USB-UART |
| `demo/` | the Referee program with the tSU;DAT limit moved to 1320 ns and 1500 ns (step 6, CAN'T TELL and VIOLATION) |
| `sim/run.sh` | local checks without Libero: lint, the capture's unit test, an end-to-end simulation, the capture checked by `ila_check.py` (and a negative control) |

## What you need

- The Discovery Kit and its **USB-C cable** (the one USB-C port powers the board, programs it
  and carries the UARTs).
- A Windows PC with **Libero SoC** (run with 2026.1; 2024.1 or later should do) and its free
  **Silver licence** (step 1). Libero runs on Windows directly; nothing here needs WSL. It needs
  about 30 GB of disk: install it on a drive with room.
- **Python 3** on that PC with `pip install pyserial`, and this repository checked out.
- **Two 4.7 kohm resistors** (pull-ups for SCL and SDA to 3.3 V) and a few jumper wires.
  Optional: a **24C02 EEPROM** (address 0x50) so the I2C transfers are ACKed.

## Step by step

### 1. Install Libero and its licence (once)

1. On Microchip's site (FPGA software downloads), download the Windows **Full Installer** of
   **Libero SoC Design Suite** (about 15 GB: one `.exe` and several `.7z` archives in one folder).
   Start the `.exe` **from that folder** (double-click it in File Explorer): started from
   elsewhere it cannot find its archives ("Cannot open archive ... smarthls.7z"). Choose the
   installation folder (for example `D:\Microchip`; the installer adds a version folder) and the
   IP vault folder (for example `D:\Microchip\Common`; it grows to several GB).
2. Request the free licence on microchipdirect.com (FPGA software products, Register Free FPGA
   license): **Libero Silver Nodelocked 1 Year License for Windows**. It asks for the **Disk ID**,
   the serial number of drive C even if Libero is on another drive: `vol C:` in a Command Prompt
   prints it, enter it as `XXXX-XXXX`. The licence file arrives by email within minutes (an
   attachment). Save it somewhere permanent, e.g. `D:\Microchip\License.dat`.
3. Tell Libero where it is: Windows Settings > System > About > Advanced system settings >
   Environment Variables > New (user variable): name `LM_LICENSE_FILE`, value the full path of
   the file. Add a second one, `SNPSLMD_LICENSE_FILE`, with the same value (Synplify, the
   synthesis tool inside Libero, reads that one). Sign out and in again.
4. **Install the board's programmer driver.** Libero copies it but may not install it: if
   Device Manager still shows four "Embedded FlashPro5" entries with a warning sign, run
   `Designer\fp_drivers\FP5_drivers\dpinst_x64.exe` (in Libero's folder) as administrator,
   then unplug and replug the board. Afterwards there are three "FlashPro5 Port (COMn)" entries.
5. Edit the two paths at the top of **`fpga\polarfire\libero.bat`** (Libero's `libero.exe` and the
   licence file). Every Libero step below goes through it: it sets the licence itself (a Command
   Prompt started from another program may not see the Windows variables) and writes the log to
   `fpga\polarfire\libero_last.log`.

If anything in this step differs on your PC, tell Claude what Libero shows; the licence
details vary between Libero versions.

### 1b. First test: LEDs and a hello over USB (5 minutes)

Before the full build, build and program the tiny test design in `blinky/` (its README):
it checks Libero, the licence, the programmer and the USB-UART, and tells you which COM
port the chip will use.

### 2. Build (Libero, about 15-30 minutes)

Open a Windows **Command Prompt** in the repository's folder on a Windows drive (how to get it
there: `blinky/README.md`, step 1) and, after editing `libero.bat` (step 1.5), run:

```bat
fpga\polarfire\libero.bat fpga/polarfire/build.tcl
```

Or in the Libero window: **Project > Execute Script**, pick `fpga\polarfire\build.tcl`, Run.
(On 19 December it took about 10 minutes.)

It prints each stage (`==== SYNTHESIZE`, `==== PLACEROUTE`, ...). Two things to look at:

- the **derived clocks** printed near the start: the PLL must give **60 MHz** and **240 MHz**
  (periods 16.667 ns and 4.167 ns);
- **timing**: after `VERIFYTIMING`, open the project (`fpga\polarfire\build\referee_pf\referee_pf.prjx`
  in Libero) and look at **Verify Timing**: no violations on either clock. If the 240 MHz clock
  fails, see "If 240 MHz does not close" below; the chip's verdicts do not depend on it.

It ends with `DONE`. A failure stops it with the stage's name: send Claude the last lines.
To build again, delete `fpga\polarfire\build` first.

### 3. Program the board

Connect the USB-C cable and program the build (no rebuild; about 1 minute):

```bat
fpga\polarfire\libero.bat fpga/polarfire/program.tcl
```

Its log ends with `PROGRAM PASSED`. Or open the project in Libero and double-click
**Run PROGRAM Action** in the Design Flow, or
open `fpga\polarfire\build\referee_pf.job` in **FlashPro Express** (installed with Libero) and
click RUN. This replaces the board's demo design (Microchip publishes it if you want it back).
The design is kept in the FPGA's flash: it is still there after the board is unplugged.

After programming, **LED1 blinks** about once a second: the chip runs at 60 MHz and is out of
reset. Pressing **SWITCH2** holds the chip in reset (LED1 off).

### 4. Wire the bus

The Pi header is mounted **rotated by 180 degrees** on this board: find pin 1 on the silkscreen
(the square pad) before wiring. Standard Raspberry Pi numbering:

| Header pin | Signal | Chip |
| --- | --- | --- |
| 3 | SDA | judge channel 0, and the Player's `uio[3]` (open-drain) |
| 5 | SCL | judge channel 1, and the Player's `uio[2]` (open-drain) |
| 1 or 17 | 3.3 V | for the pull-ups |
| 6, 9, 14, 20, 25, 30, 34, 39 | GND | |
| 7 | `uio[0]` | |
| 11 | `uio[1]` | |
| 13, 15, 16, 18 | `uio[4]`, `uio[5]`, `uio[6]`, `uio[7]` | SPI: SCK, MOSI, CS, MISO in `firmware/engine/spi_cpha*.s` |
| 22, 29, 31, 32 | `uo_out[0..3]` | engine pins 8-11 (any can be the G scope-trigger pin) |

- **Pull-ups:** a 4.7 kohm resistor from pin 3 to pin 1, and one from pin 5 to pin 1. (The FPGA's
  own pull-ups are on too, but they are weak and give slow edges.)
- **Optional EEPROM:** a 24C02 with its SDA on pin 3, SCL on pin 5, VCC on 3.3 V, GND, and its
  address pins A0-A2 to GND (address 0x50).
- A logic analyser or scope, if you have one: on pins 3 and 5, ground on pin 6.

### 5. Talk to the chip

**DIP1 off** (the USB-UART goes to the chip). Before Libero (and its FlashPro drivers) is
installed, Windows lists the board's USB chip as four **Embedded FlashPro5** entries under
"Other devices" with a warning sign; that is expected. After the install, unplug and replug the
board: the programmer is then recognised and the UART interfaces appear as COM ports (the
FTDI chip's interfaces A-D; Bluetooth COM ports are something else). The fabric is on
**interface D**, usually the highest-numbered one (COM13 on the first board).
Find it with `id` (try each port until one answers):

```bat
python tools\referee_host.py --port COM7 id
:: Referee
```

Load the Referee (judging tSU;DAT, data setup time, >= 100 ns at every SCL rise, pushing every
non-PASS verdict with its exact interval) and the Player (an I2C controller on the header pins),
and run both:

```bat
python tools\referee_host.py --port COM7 load2 firmware\engine\i2c_setup_referee_raw.s firmware\engine\i2c_controller.s --pin1 2:od,3:od --fresh --run
python tools\referee_host.py --port COM7 status
```

(`--fresh` starts from zero: it prints the counts and replies the program before left in the chip and
clears them, and discards its queued commands and verdicts. Without it, all of those survive a load
and a RUN, and an old queued command would go out on the bus.)
Then make traffic with the Player, and look at the result:

```bat
python tools\referee_host.py --port COM7 --engine 1 i2c-write 50 10 a5 3c
python tools\referee_host.py --port COM7 stats 0
:: {'slot': 0, 'pass': 37, 'viol': 0, 'indet': 0, ...}   (one verdict per SCL rise)
python tools\referee_host.py --port COM7 drain
```

Without the EEPROM the write is NACKed after the address byte (`NACK`), which is fine: the bus
still toggles and every SCL rise is judged.

### 6. Capture and check every verdict

This is the evidence run: the capture records the pins while the chip judges, and the checker
compares each verdict with the capture. **Use the guided script**; it runs the steps in the order
that protects the capture's short recording window and refuses a run that cannot be evidence:

```bat
python fpga\polarfire\board_run.py --port COM13 --experiment eeprom    fpga\runs\2026-12-20_pf_eeprom    --pullups "4.7 kohm to 3.3 V" --device "24C02 at 0x50"
python fpga\polarfire\board_run.py --port COM13 --experiment limit100  fpga\runs\2026-12-20_pf_limit100  --pullups "4.7 kohm to 3.3 V" --device "24C02 at 0x50"
python fpga\polarfire\board_run.py --port COM13 --experiment limit1320 fpga\runs\2026-12-20_pf_limit1320 --pullups "4.7 kohm to 3.3 V" --device "24C02 at 0x50"
python fpga\polarfire\board_run.py --port COM13 --experiment limit1500 fpga\runs\2026-12-20_pf_limit1500 --pullups "4.7 kohm to 3.3 V" --device "24C02 at 0x50"
```

| Experiment | Referee limit | Traffic | Bus must show | Expected verdicts | What it is |
| --- | --- | --- | --- | --- | --- |
| `eeprom` | 100 ns | write 0x50: 10 a5 3c | **ACK** (the 24C02 answers) | all PASS | interoperability with a real I2C target, judged against the Fast-mode tSU;DAT limit |
| `limit100` | 100 ns | write 0x40: 00 00 | **NACK** at the address | all PASS | programmable-threshold demo, reference point |
| `limit1320` | 1320 ns | identical | NACK | CAN'T TELL on the ~1.32 us setups | programmable-threshold demo (not an I2C requirement) |
| `limit1500` | 1500 ns | identical | NACK | VIOLATION on the ~1.32 us setups | programmable-threshold demo (not an I2C requirement) |

The CAN'T TELL and VIOLATION verdicts of the limit runs are the chip's answers to limits we set,
not violations of the I2C specification: the bus meets I2C's 100 ns. The script checks the ACK
or NACK the host saw and stops if it is wrong; `ila_check.py` reads the whole write again from
the captured pads (run.json `i2c`: the address byte, each data byte, every ACK bit and the STOP;
pulses shorter than 50 ns are ignored, as I2C inputs do), independently of the chip and the
host, so a run whose bus carried another write than the record says fails. It ends with `RESULT: ila_check PASSED; expected outcome ... seen`.

It asks for each DIP1 flip (Enter to go on; nothing is sent while it waits) and then:

1. (DIP1 off) identifies the chip, loads and runs both engines with `load2 --fresh` (so nothing a
   stopped run left in the chip reaches this one, and no reset is needed in between), refuses a
   chip older than the freeze RTL (load2 must print the Referee's four missed-edge flags, e.g.
   `missed flags 0000`; any other answer halts both engines again, before any bus traffic; HALT
   keeps the pins' levels, and the idle Player has both lines released), and
   keeps the **image CRC** load2 prints
   (`image crc16 referee ...`): the chip's RUN check compared it, and
   `run.json` records it so `ila_check.py` can check the firmware file against it;
2. (DIP1 on) arms the capture **on the first SCL fall**, so nothing is stored while you flip the
   switch;
3. (DIP1 off) sends the traffic at once, then drains the verdicts, reads the stats and the status
   into `verdicts.txt`; a sticky VERDICT_OVF (records lost) stops the run;
4. (DIP1 on) stops and dumps the capture (`cap.txt`, `ila.csv`; about 15 s for a full buffer);
5. writes `run.json` (with the SHA-256 of `fpga\polarfire\build\referee_pf.job`, the job
   exported by the build you programmed in step 3: program the board from this checkout's build,
   or the hash names another bitstream), copies `fpga\polarfire\build\ila_info.txt`, and runs
   `tools\ila_check.py --strict`, which must end with **PASSED**.

Every command and answer is kept in the run folder's `session.txt`; a stopped run's folder is
kept as well (failed attempts are part of the record). Each run needs a new folder.

Why the order matters: the capture holds 8,192 entries and stores a heartbeat every 2^18 samples
(1.09 ms at 240 MHz) even on an idle bus, so armed at once it is full after about 9 s, less with
traffic, and a slow switch flip could fill it before the first transaction. Armed on the first
SCL fall, the window starts with the traffic. (The START condition's SDA fall comes just before
that first SCL fall and is not in the trace; for the first judged rise the checker then knows
only that the last SDA edge was before the trace, which is enough for a 100 ns minimum.) LED4 is
on while the capture records, LED5 when its buffer is full, LED6 while DIP1 is on. The raw
non-PASS firmware uses two queue slots per record and the queue holds eight: keep a run's
non-PASS verdicts to four between drains (the script stops on an overflow). The `limit1320` and
`limit1500` runs are expected to give exactly four non-PASS records each (four CAN'T TELL, four
VIOLATION; the model of the bus in `test/tools/test_board_run_model.py` does): the queue is then
full, so one more non-PASS verdict on the board stops the run.

`run.json` (the script writes it; the keys are explained in `fpga/runs/README.md`):

```json
{
  "board": "PolarFire SoC Discovery Kit (MPFS095T)",
  "ila_clock_hz": 240000000,
  "chip_clock_hz": 60000000,
  "skew_ns": 3.0, "aperture_ns": 0.25, "ppm": 100,
  "firmware": "firmware/engine/i2c_setup_referee_raw.s", "image_crc16": "b082",
  "push": "nonpass",
  "rule": {"name": "tSU;DAT", "trigger": "scl", "trigger_edge": "rise", "ref": "sda",
           "ref_edge": "last", "kind": "min", "bound_ns": 100, "slot": 0},
  "files": {"csv": "ila.csv", "verdicts": "verdicts.txt"},
  "i2c": {"address": "50", "rw": 0, "data": ["10", "a5", "3c"], "ack": true, "host_saw": "ACK"},
  "bitstream_file": "fpga/polarfire/build/referee_pf.job", "bitstream_sha256": "<64 hex digits>",
  "pullups": "4.7 kohm to 3.3 V"
}
```

`b082` is what `i2c_setup_referee_raw.s` assembles to at the default sizes (the Player's
`i2c_controller.s` is `7ccc`); the script takes the value load2 printed. `ila_check.py` fails a
run whose `image_crc16` is missing (under `--strict`), malformed, a placeholder, or does not
match what the firmware file assembles to. `skew_ns` 3.0 is the bound `timing.sdc` puts on each
pad-to-capture path, a configured bound: the 19 December timing report lists 1.993 ns (SDA) and
1.955 ns (SCL) for the two sampling flops at one corner, which is not yet a worst-case
differential skew.

`ila_check.py` ends with **PASSED** (every judged SCL rise is in the capture, every verdict
agrees with it) or **FAILED** with the reason. A healthy bus gives only PASS verdicts, each
confirmed to about +-7.7 ns (240 MHz samples, 3 ns pad skew bound) against the chip's own +-33 ns.

**VIOLATION and CAN'T TELL on the same wires.** `i2c_controller.s` puts each data bit on SDA
just after SCL falls and raises SCL tLOW (1.3 us) later, so the data setup time on the bus is
about 1.3 us (the first board run's `stats 0` gave min 79 cycles = 1.32 us at 60 MHz, consistent
with that). Only the rule's limit moves; the wires and the Player stay the same. The chip says
CAN'T TELL within about +-68 ns of its limit (+-(2u + 1/16) cycles) and is sure outside it, so:

| Referee program | Limit | Expected on the ~1.32 us setups |
| --- | --- | --- |
| `firmware/engine/i2c_setup_referee_raw.s` | 100 ns (Fast-mode) | PASS |
| `fpga/polarfire/demo/tsu_1320ns_raw.s` | 1320 ns | CAN'T TELL |
| `fpga/polarfire/demo/tsu_1500ns_raw.s` | 1500 ns | VIOLATION |

Rises with no SDA change in the low phase before them measure a much longer setup and stay PASS.
The limit runs keep the non-PASS records within the queue (four between drains) with a short
transfer to an address nothing answers, which ends after the address byte; the address's top bit
is 1, so SDA rises inside the capture, after its first-SCL-fall trigger. (0x40 sends 1000 0000:
SDA changes before bit 7's and bit 6's rises, at the released ACK and at STOP: up to four
non-PASS records. Not yet run on the board; the script stops on an overflow.) The script takes
the limit from the program's `.bound 0` line into `run.json`, and the capture confirms each
verdict against the same waveform.

Do **not** slow SDA with a large RC (for example 47 kohm with nanofarads: a 47-470 us time
constant against a 2.55 us bit): SDA then never reaches a valid high in time, and the result is
broken traffic, not a clean setup violation. A slowed-edge run is a separate demonstration of a
degraded bus; record what happens.

## The capture

| | |
| --- | --- |
| Clock | 240 MHz from the same PLL as the chip's 60 MHz (the Zynq build uses a separate oscillator; here the board has one fabric oscillator, a DSC1001 50 MHz, well inside `ila_check.py`'s 100 ppm) |
| Probes | the same 31 as the Zynq build's ILA, same names: the SCL / SDA pads (raw), the chip's judge channels, the host UART, `uo_out`, `uio_in`, `uio_oe`, the chip reset, a mark (SWITCH1) |
| Storage | every sample where a probe changed, plus a heartbeat every 2^18 samples (1.09 ms), with a 40-bit sample number; 8192 entries (about 11 I2C write cycles) |
| Commands | over the USB-UART with DIP1 on, 115200 8N1: `a` arm now, `f` arm on the first SCL fall, `x` stop, `d` dump, `?` status (`cap_dump.py` sends them) |
| Uncertainty | per interval +-(T + 2 x aperture + skew) = +-(4.17 + 0.5 + 3) ns with the 3 ns pad bound of `timing.sdc` |

## If 240 MHz does not close

The capture's clock domain is small (two synchroniser stages, a compare, a counter, the RAM),
but the -1 speed grade may still miss 240 MHz. Then use **200 MHz** (the same 1200 MHz VCO
divided by 6): in `components/PF_CCC_C0.tcl` change `GL1_0_OUT_FREQ:240` to `200` and
`GL1_0_DIV:5` to `6`; in `rtl/pf_top.v` set `CAP_HZ` to `200000000`; delete `build` and rebuild;
in `build.tcl`'s `ila_info.txt` lines and in run.json use `ila_clock_hz` 200000000. The
uncertainty grows to about +-8.5 ns, still about 4 x finer than the chip's. Claude can make
that change for you.

## Local checks (no Libero)

```bash
fpga/polarfire/sim/run.sh          # lint + the capture's unit test + simulation + ila_check, ~15 min
fpga/polarfire/sim/run.sh yosys    # also a Yosys estimate of the PolarFire resources
```

The simulation (`sim/tb_pf.v`) runs `pf_top` with the chip at 60 MHz and stand-ins for the PLL and
the init monitor (`sim/pf_ip_models.v`), and the Zynq simulation's models of an I2C controller, an
I2C target (clock stretching) and the PC's UART wired to the header pins. It loads
`i2c_setup_referee.s` through the UART switch, arms the capture, makes I2C traffic (400 kHz,
100 kHz, and one byte with a 40 ns setup), checks stats and drain, reads the capture's status
through the UART switch, and writes the capture in its dump format; `cap_dump.py` converts it and
`tools/ila_check.py` must say PASSED, and FAILED against a 30 ns bound (the negative control).
`sim/tb_cap.v` checks the capture core's own UART dump character by character against its RAM.

## What is verified and what is not

Verified on the board on 19 December 2026 (Libero 2026.1): the Tcl flow of `build.tcl`,
`blinky/build_blinky.tcl` and `program.tcl`; the PLL (60 MHz and 240 MHz derived as intended);
timing on the -1 part at both clocks; the pins of the UART, LEDs and DIP1; DIP1 (active low) and
LED (active high) polarity; the fabric UART on FTDI interface D; the chip's host protocol, program
load, CRC check, RUN, Player-driven I2C and the Referee's verdicts ("First board run" above). The
I2C pads are in use (the Player drives the pads the Referee reads; the bus toggled on the FPGA's
own pull-ups, so `-RES_PULL Up` is on, strength not measured); that they are Pi header pins 3
and 5 is not yet checked with a probe or a device.

Not yet verified:

- **External parts**: the run with 4.7 kohm pull-ups and a 24C02 (ACKed transfers), and the
  VIOLATION / CAN'T TELL runs (step 6, a moved limit on the same waveform).
- **The capture on the board**: arming, the dump through `cap_dump.py` and the `ila_check.py`
  cross-check of step 6 (`board_run.py`). The SDC object names of the capture path are accepted
  by Libero (timing met, no warnings); the pad-to-capture skew bound of 3 ns is a configured
  bound (the report's per-path delays are below it, step 6).
- SWITCH1's polarity.
- **Resources**: Libero reports 10,045 4LUT, 5,397 DFF, 37 LSRAM and 32 uSRAM. Yosys's
  `sim/run.sh yosys` estimate (3,909 SLE, 6,676 LUTs, 34 RAM1K20) counts differently; Libero's
  numbers are the ones that hold.
- The simulation models the I2C devices and the UART at their pins, and stands in for the PLL; the
  capture's 115200-baud dump of a full buffer is not simulated (too slow): the format is checked by
  `tb_cap.v`, and the full system's dump is written from the core's RAM.
- `program.tcl`: if the board is unplugged during the step that follows programming, Libero
  reports the PROGRAMDEVICE step as failed although its log says `PROGRAM PASSED`; run it again
  with the board connected to be sure.

## Scope: what this shows and what it does not

The same as the Zynq build (`fpga/README.md`, "Scope"): the chip's unchanged RTL, at its own
60 MHz, refereeing a real I2C bus on real pins, checked against an independent 240 MHz capture. It
does not show the ASIC: the FPGA's input buffers, thresholds and delays are not the IHP pads'.
