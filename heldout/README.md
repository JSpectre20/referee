# The held-out round: sealed 11 December 2026

A test of the chip on protocols nobody prepared it for. The pool of 24 protocols in
[`pool.json`](pool.json) is fixed by this commit. On **5 January 2027 at 00:00:00 UTC** a public
randomness beacon picks **8** of them. For each drawn protocol we then write a program that speaks
it (the Player) and one that referees its timing rules (the Referee), **on the frozen chip** (RTL
freeze 30 December), and report every result, misses included.

## Why a beacon

If we picked the protocols, we could pick the ones the chip handles well. Instead the draw comes
from [drand](https://drand.love), the League of Entropy's distributed randomness beacon (run by
universities and companies, publishing a verifiable random value every 3 seconds). We fix today
which future value decides the draw: **quicknet round 35434612**, published at 2027-01-05
00:00:00 UTC. Nobody, including us, can know or steer it before then (unless a threshold of the
beacon's independent operators colluded), and anyone can redo the draw afterwards:

```bash
python3 heldout/draw.py
```

The rule: rank every protocol by SHA-256(randomness || id), ascending; the first 8 are drawn. The
script prints the SHA-256 of `pool.json`, which must equal the hash of the file in this sealing
commit, and checks that the randomness is SHA-256 of the round's signature. (It does not check the
BLS signature itself; any drand client does.)

## What the pool is

- **24 protocols, each with a real timing specification** (a data sheet or a standard, named in
  `pool.json`; we use the revision current on 11 December 2026), **at most 4 wires** each (the chip
  judges up to 4 channels). For the parallel buses (HD44780, ILI9341, IEEE 1284, the 8051 bus) the
  4 wires are the control handshake plus address / data bits, named now. Some standards are sold,
  not free (ISO/IEC 7816-3, IEEE 1284, IEEE 802.3, SIA AC-01): if one is drawn, the clauses we use
  are quoted with the results.
- **Rules are named now, numbers are read later.** For each protocol the sealed file names the
  wires and the rules; the numbers come from the cited document after the draw, only for the 8
  drawn. Which wires and rules are named is our choice, made now; no timing number is ours, except
  three operating points fixed now, where the document gives rules relative to a clock or a speed:
  the quadrature encoder at a 20 kHz cycle, the ISO 7816 card clock at 3.5712 MHz, the 8051
  oscillator at 12 MHz.
- **Physically possible on the chip.** Every protocol's signals can be sampled by 60 MHz digital
  pins (at the chip's logic levels; other levels need a level shifter on the board). A mix of easy
  rules (microseconds) and hard ones (setup and hold times of a few ns, below the chip's
  2-cycle, 33 ns uncertainty, where the right answer near the limit is CAN'T TELL).
- **Rules longer than the chip's range are listed, not dropped.** Timestamps turn stale after
  2^14 cycles (273 us). Rules that need a longer interval are marked `beyond_range` and reported as
  out of range.

## What is left out, and why

- **Anything built or planned before the freeze:** I2C and its family, SPI, the UART family (LIN,
  DMX512, MIDI, Modbus RTU, SDI-12), 1-Wire, WS2812, consumer infrared, DHT22, SENT, PS/2, CAN, USB
  low-speed. These are not "held out".
- **SPI-like shift interfaces** (74HC595, DS1302, HT1621, Microwire, SSI encoders), so the round
  is not SPI in disguise. Five single-wire protocols (HDQ, UNI/O, Microchip SWI, EasyScale, SWIM)
  and Wiegand's pulse pair stay in: each has its own pulse timing, none is 1-Wire's.
- **What the chip can't do:** high-speed links (USB full-speed and up, Ethernet, HDMI, MIPI),
  buses defined by analog levels, and protocols whose core timing is longer than 273 us (DALI,
  RC servo, HDMI-CEC).

## What happens after the draw

For each of the 8: the Player program, the Referee program, a test on the RTL model and in the
engine lockstep, and a table of every rule: judged (with the verdicts on legal and broken
traffic), or not judged and why. Results go in `heldout/results/` and the write-up.
