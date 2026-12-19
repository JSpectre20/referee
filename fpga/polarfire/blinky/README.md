# First test of the Discovery Kit: LEDs and a hello over USB

Before the Referee build, this tiny design checks that everything around it works:
Libero, its licence, the board's programmer and the board's USB-UART. It uses no Microchip
cores, no PLL and no reset, only the 50 MHz oscillator, the LEDs, DIP switch 1 and the UART.
The build takes about 5 minutes.

| What | Shows |
| --- | --- |
| LED1 | blinks once a second |
| LED2 to LED7 | one light running back and forth; twice as fast with **DIP1 on** |
| USB-UART | `Hello from the PolarFire (DIP1 off)` (or `on`) once a second, 115200 baud; anything you type is echoed back |

Built with Libero 2026.1 and run on the board on 19 December 2026: LEDs as described, the
hello line every second and the echo on interface D (COM13 there). DIP1 is active low on the
board; `blinky.v` inverts it.

## 1. Build and program

The repository has to be on a Windows drive (a Command Prompt cannot work inside WSL's
`\\wsl$` folders). Either clone it with Git for Windows:

```bat
git clone -b fpga-polarfire https://github.com/JSpectre20/referee D:\referee
```

or, from WSL, `git clone -b fpga-polarfire <your local repository> /mnt/d/referee`.
For this test alone, a copy of the `fpga\polarfire\blinky` folder anywhere is enough.

Edit the two paths at the top of `fpga\polarfire\libero.bat` once (where `libero.exe` and the
licence file are; `where /r D:\Microchip libero.exe` finds the first). Then, in a **Command
Prompt** in the repository folder (`cd /d D:\referee`):

```bat
fpga\polarfire\libero.bat fpga/polarfire/blinky/build_blinky.tcl
fpga\polarfire\libero.bat fpga/polarfire/program.tcl SCRIPT_ARGS:BLINKY
```

The first builds (about 5 minutes, ends with `DONE`), the second programs the board (about
1 minute, the log `fpga\polarfire\libero_last.log` ends with `PROGRAM PASSED`).

Verify Timing lists the switch, UART and LED pins as unconstrained: expected, they have no
timing requirement here.

If a step stops, copy the last 20 lines of the log for Claude. To build again, delete
`fpga\polarfire\blinky\build` first. You can also program with **FlashPro Express**
(installed with Libero): open `fpga\polarfire\blinky\build\blinky.job` and click **RUN**.

Programming replaces Microchip's demo design. Microchip publishes it if you want it back.

## 2. Look at the LEDs

LED1 blinks and a light runs across LED2 to LED7. Flip **DIP1**: the running light speeds up.
If the LEDs look inverted (mostly on, one off), the LEDs are active low on this board; tell
Claude, it is a one-line change in the Referee build too.

## 3. Read the hello

In Device Manager, under **Ports (COM & LPT)**, the board now has COM ports (after Libero's
install, unplug and replug it once; three or four of them: one FTDI interface may stay the
programmer). If none appear, install FTDI's free VCP driver. The Bluetooth ones are something else. Try the
highest-numbered board port first:

```bat
python -m pip install pyserial
python -m serial.tools.miniterm COM7 115200
```

(use your port number instead of COM7). A line arrives once a second. Flip DIP1 and the line
changes to `(DIP1 on)`; if it says `on` while the switch is off, DIP1 is inverted on this board:
tell Claude (the Referee build uses DIP1 to switch the UART). Type a few characters: they come
back (the board echoes them between messages). Ctrl+] quits. If nothing arrives, try the board's other COM ports.
Write down the one that works: the Referee build uses the same one.

## Local check (no Libero)

```bash
verilator --lint-only -Wall fpga/polarfire/blinky/blinky.v
iverilog -g2012 -o /tmp/bl.vvp fpga/polarfire/blinky/tb_blinky.v fpga/polarfire/blinky/blinky.v && vvp -n /tmp/bl.vvp
```

The testbench decodes the UART and checks both messages, the echo and the LEDs (about 1 minute).
