# Referee on the PolarFire SoC Discovery Kit

*Status (19 December 2026): written and checked in simulation only, now with the current chip
(the SRAM program memory, which becomes FPGA block RAM: `fpga/rtl/sram_512x16_fpga.v`). Nothing here
has been through Libero or run on a board yet ("What is not verified" below).*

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
| `sim/run.sh` | local checks without Libero: lint, the capture's unit test, an end-to-end simulation, the capture checked by `ila_check.py` (and a negative control) |

## What you need

- The Discovery Kit and its **USB-C cable** (the one USB-C port powers the board, programs it
  and carries the UARTs).
- A Windows PC with **Libero SoC** (2024.1 or later) and its free **Silver licence**
  (step 1). Libero runs on Windows directly; nothing here needs WSL.
- **Python 3** on that PC with `pip install pyserial`, and this repository checked out.
- **Two 4.7 kohm resistors** (pull-ups for SCL and SDA to 3.3 V) and a few jumper wires.
  Optional: a **24C02 EEPROM** (address 0x50) so the I2C transfers are ACKed.

## Step by step

### 1. Install Libero and its licence (once)

1. On Microchip's site, download **Libero SoC Design Suite** for Windows (2024.1 or later) and
   install it with the default options (it is large: several GB).
2. Request the free **Silver** licence on Microchip's licensing portal (the Discovery Kit
   includes it); you get a licence file by email. Save it somewhere permanent, e.g.
   `D:\Microchip\License.dat`.
3. Tell Libero where it is: Windows Settings > System > About > Advanced system settings >
   Environment Variables > New (user variable): name `LM_LICENSE_FILE`, value the full path of
   the file. Add a second one, `SNPSLMD_LICENSE_FILE`, with the same value (Synplify, the
   synthesis tool inside Libero, reads that one). Sign out and in again.
4. Start Libero once from the Start menu: it should open without a licence error.

If anything in this step differs on your PC, tell Claude what Libero shows; the licence
details vary between Libero versions.

### 1b. First test: LEDs and a hello over USB (5 minutes)

Before the full build, build and program the tiny test design in `blinky/` (its README):
it checks Libero, the licence, the programmer and the USB-UART, and tells you which COM
port the chip will use.

### 2. Build (Libero, about 15-30 minutes)

Open a Windows **Command Prompt** in the repository's folder on a Windows drive (how to get it
there: `blinky/README.md`, step 1) and run (find Libero's path with
`where /r D:\Microchip libero.exe`; the version folder name differs):

```bat
"D:\Microchip\Libero_SoC_2026.1\Designer\bin\libero.exe" SCRIPT:fpga/polarfire/build.tcl
```

Or in the Libero window: **Project > Execute Script**, pick `fpga\polarfire\build.tcl`, Run.

It prints each stage (`==== SYNTHESIZE`, `==== PLACEROUTE`, ...). Two things to look at:

- the **derived clocks** printed near the start: the PLL must give **60 MHz** and **240 MHz**
  (periods 16.667 ns and 4.167 ns);
- **timing**: after `VERIFYTIMING`, open the project (`fpga\polarfire\build\referee_pf\referee_pf.prjx`
  in Libero) and look at **Verify Timing**: no violations on either clock. If the 240 MHz clock
  fails, see "If 240 MHz does not close" below; the chip's verdicts do not depend on it.

It ends with `DONE`. A failure stops it with the stage's name: send Claude the last lines.
To build again, delete `fpga\polarfire\build` first.

### 3. Program the board

Connect the USB-C cable. Either let the script program it (it runs the build again, then
programs):

```bat
"D:\Microchip\Libero_SoC_2026.1\Designer\bin\libero.exe" SCRIPT:fpga/polarfire/build.tcl "SCRIPT_ARGS:PROGRAM"
```

or open the project in Libero and double-click **Run PROGRAM Action** in the Design Flow, or
open `fpga\polarfire\build\referee_pf.job` in **FlashPro Express** (installed with Libero) and
click RUN. This replaces the board's demo design (Microchip publishes it if you want it back).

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
**interface D**, usually the highest-numbered one.
Find it with `id` (try each port until one answers):

```bat
python tools\referee_host.py --port COM7 id
:: Referee
```

Load the Referee (judging tSU;DAT, data setup time, >= 100 ns at every SCL rise, pushing every
non-PASS verdict with its exact interval) and the Player (an I2C controller on the header pins),
and run both:

```bat
python tools\referee_host.py --port COM7 load2 firmware\engine\i2c_setup_referee_raw.s firmware\engine\i2c_controller.s --pin1 2:od,3:od --run
python tools\referee_host.py --port COM7 drain
python tools\referee_host.py --port COM7 status
python tools\referee_host.py --port COM7 stats-clear 0
```

(`drain`, `status` and `stats-clear` start the run from zero: loading does not clear them.)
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
compares each verdict with the capture.

```bat
set P=COM7
set R=fpga\runs\2027-01-02_polarfire_i2c
mkdir %R%
copy fpga\polarfire\build\ila_info.txt %R%\
:: 1. DIP1 off. Load and run as in step 5; empty and clear: drain, status, stats-clear 0.
:: 2. DIP1 ON, then arm the capture:
python fpga\polarfire\cap_dump.py --port %P% arm
:: 3. DIP1 OFF, then the traffic:
python tools\referee_host.py --port %P% --engine 1 i2c-write 50 10 a5 3c
:: 4. The chip's side (DIP1 off), into the run folder:
python tools\referee_host.py --port %P% drain   >> %R%\verdicts.txt
python tools\referee_host.py --port %P% stats 0 >> %R%\verdicts.txt
python tools\referee_host.py --port %P% status  >> %R%\verdicts.txt
:: 5. DIP1 ON: stop and dump the capture (8192 samples take about 15 s at 115200 baud):
python fpga\polarfire\cap_dump.py --port %P% stop
python fpga\polarfire\cap_dump.py --port %P% dump %R%
:: 6. Describe the run (run.json, below) and check:
python tools\ila_check.py %R%
```

Flip DIP1 only while nothing is being sent. LED4 is on while the capture records, LED5 when
its buffer is full (then capture a shorter burst), LED6 while DIP1 is on.

`run.json` for step 6 (in the run folder; the keys are explained in `fpga/runs/README.md`):

```json
{
  "board": "PolarFire SoC Discovery Kit (MPFS095T)",
  "ila_clock_hz": 240000000,
  "chip_clock_hz": 60000000,
  "skew_ns": 3.0, "aperture_ns": 0.25, "ppm": 100,
  "firmware": "firmware/engine/i2c_setup_referee_raw.s", "image_crc16": "<the crc load2 printed>",
  "push": "nonpass",
  "rule": {"name": "tSU;DAT", "trigger": "scl", "trigger_edge": "rise", "ref": "sda",
           "ref_edge": "last", "kind": "min", "bound_ns": 100, "slot": 0},
  "files": {"csv": "ila.csv", "verdicts": "verdicts.txt"},
  "pullups": "4.7 kohm to 3.3 V"
}
```

`ila_check.py` ends with **PASSED** (every judged SCL rise is in the capture, every verdict
agrees with it) or **FAILED** with the reason. A healthy bus gives only PASS verdicts, each
confirmed to about +-7.7 ns (240 MHz samples, 3 ns pad skew bound) against the chip's own +-33 ns.
To see VIOLATIONs, slow SDA's edges down (a large pull-up, e.g. 47 kohm, plus a few nF from SDA to
ground) and run step 6 again.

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

## What is not verified

- **Nothing here has been through Libero or on a board.** In particular: the Libero Tcl commands
  and options (written from Microchip's reference design scripts and documentation, not run); the
  PLL configuration (the exported parameter set with the outputs changed: `build.tcl` prints the
  derived clocks, check them); timing at 60 MHz and 240 MHz on the -1 part; the SDC object names
  (`get_clocks {*OUT0*}`, `get_cells {u_cap/s1[0] ...}`: SmartTime warns if a name matches nothing).
- The pins are Microchip's, but the **LED and SWITCH1 polarity** and the **pull-up option**
  (`-RES_PULL Up`) are assumed. Which COM port is interface D is from the board's documentation, not
  tried.
- **The resources**: `sim/run.sh yosys` gives Yosys's PolarFire estimate, not Synplify's. On
  19 December (the chip with its two 512-word SRAM program memories, which become block RAM):
  3,909 flip-flops (SLE), 6,676 LUTs (CFG1-4), 1,065 carry cells (ARI1) and 34 large RAM blocks
  (RAM1K20: 30 for the capture's 8192 x 71 bits, 4 for the two program memories): well under 10%
  of the MPFS095T's 93,000 logic elements. (The 9 December build, before the SRAM, kept the
  programs in flip-flops: 7,325 SLE.) Libero's own numbers replace these after step 2.
- The simulation models the I2C devices and the UART at their pins, and stands in for the PLL; the
  capture's 115200-baud dump of a full buffer is not simulated (too slow): the format is checked by
  `tb_cap.v`, and the full system's dump is written from the core's RAM.
- The Player-driven traffic of step 5 (`load2` with `i2c_controller.s`) is checked at chip level by
  the cocotb chip tests (`test/test.py`), not in this board simulation.

## Scope: what this shows and what it does not

The same as the Zynq build (`fpga/README.md`, "Scope"): the chip's unchanged RTL, at its own
60 MHz, refereeing a real I2C bus on real pins, checked against an independent 240 MHz capture. It
does not show the ASIC: the FPGA's input buffers, thresholds and delays are not the IHP pads'.
