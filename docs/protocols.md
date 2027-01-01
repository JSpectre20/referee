# Protocol pairs: spoken and judged

Each protocol here comes as two files: a **program** with which the Player speaks it, and a **timing
contract** from which `tools/contract.py` makes the Referee's program. The index is
[`protocols.yaml`](../protocols.yaml). None of these protocols is in the sealed held-out pool
([`heldout/`](../heldout/README.md)); a test checks that.

What is proved and what is tested: the PASS / VIOLATION rule on a pair of edges is proved
([`verdict.md`](verdict.md)). That a contract's program picks the right pair is tested, and so is
everything on this page.

| Protocol | Program | Contract | Read by | Where it ran |
| --- | --- | --- | --- | --- |
| CAN 2.0A / 2.0B, transmit | [`can_tx.s`](../firmware/protocols/can_tx.s), 225 words | [`can_500k.yaml`](../contracts/can_500k.yaml), 3 rules | sigrok `can` | reference model; chip RTL with both engines at work. No hardware yet |
| WS2812B, transmit | [`ws2812_tx.s`](../firmware/protocols/ws2812_tx.s), 46 words | [`ws2812.yaml`](../contracts/ws2812.yaml), 5 rules | sigrok `rgb_led_ws281x` | reference model; chip RTL with both engines at work. No hardware yet |
| 1-Wire, standard-speed master | [`onewire_master.s`](../firmware/protocols/onewire_master.s), 72 words | [`onewire.yaml`](../contracts/onewire.yaml), [`onewire_presence.yaml`](../contracts/onewire_presence.yaml) | sigrok `onewire_link` | reference model; chip RTL with both engines at work. No hardware yet |
| USB low-speed, digital packet transmit | [`usb_ls_tx.s`](../firmware/protocols/usb_ls_tx.s), 82 words | [`usb_ls.yaml`](../contracts/usb_ls.yaml), [`usb_ls_eop.yaml`](../contracts/usb_ls_eop.yaml) | sigrok `usb_signalling`, `usb_packet` | reference model; chip RTL with both engines at work. No hardware yet |
| PS/2 device, both directions | [`ps2_device.s`](../firmware/protocols/ps2_device.s), 96 words | [`ps2.yaml`](../contracts/ps2.yaml), [`ps2_host.yaml`](../contracts/ps2_host.yaml) | sigrok `ps2` | reference model; chip RTL with both engines at work. No hardware yet |
| DHT22 / AM2302, sensor and reader | [`dht22.s`](../firmware/protocols/dht22.s), 96 words | [`dht22.yaml`](../contracts/dht22.yaml), [`dht22_response.yaml`](../contracts/dht22_response.yaml), [`dht22_turnaround.yaml`](../contracts/dht22_turnaround.yaml) | sigrok `am230x` | reference model; chip RTL with both engines at work. No hardware yet |
| SENT fast channel, transmit | [`sent_tx.s`](../firmware/protocols/sent_tx.s), 79 words | [`sent.yaml`](../contracts/sent.yaml), 6 rules | an independent receiver in the test (no sigrok decoder) | reference model; chip RTL with both engines at work. No hardware yet |
| SMBus Write Byte / Read Byte with PEC, 100 kHz class | reuses [`i2c_controller.s`](../firmware/engine/i2c_controller.s), 70 words, re-timed | [`smbus.yaml`](../contracts/smbus.yaml), 9 rules | sigrok `i2c`, PEC checked above it | reference model; chip RTL with both engines at work. No hardware yet |
| CAN 2.0A / 2.0B, receive and acknowledge (same family as CAN transmit) | [`can_rx.s`](../firmware/protocols/can_rx.s), 344 words (512-word Player only) | [`can_500k.yaml`](../contracts/can_500k.yaml), 3 rules (the same contract) | sigrok `can`, plus an independent CRC check in the test | reference model; chip RTL at 512 words. No hardware yet |
| MIDI 1.0 DIN, logic-side transmit | [`midi_tx.s`](../firmware/protocols/midi_tx.s), 26 words | [`midi.yaml`](../contracts/midi.yaml), 3 rules | sigrok `uart`, `midi` | reference model; chip RTL with both engines at work. No hardware yet |
| DMX512-A, transmit with a phase tag | [`dmx512_tx.s`](../firmware/protocols/dmx512_tx.s), 71 words | [`dmx512.yaml`](../contracts/dmx512.yaml), 5 rules | sigrok `dmx512` | reference model; chip RTL with both engines at work. No hardware yet |
| LIN 2.2A, master with its own response | [`lin_master.s`](../firmware/protocols/lin_master.s), 90 words | [`lin.yaml`](../contracts/lin.yaml), 5 rules | sigrok `uart`, `lin` | reference model; chip RTL with both engines at work. No hardware yet |
| Modbus RTU, request and reply replay | [`modbus_tx.s`](../firmware/protocols/modbus_tx.s), 96 words | [`modbus.yaml`](../contracts/modbus.yaml), 3 rules | sigrok `uart`, `modbus` | reference model; chip RTL with both engines at work. No hardware yet |
| DShot300, transmit (fixture profile) | [`dshot_tx.s`](../firmware/protocols/dshot_tx.s), 30 words | [`dshot.yaml`](../contracts/dshot.yaml), 7 rules | sigrok `pwm` (duty cycles), plus a decoder in the test | reference model; chip RTL with both engines at work. No hardware yet |
| ARINC 429 high speed, transmit (two logic rails) | [`arinc429_tx.s`](../firmware/protocols/arinc429_tx.s), 31 words | [`arinc429.yaml`](../contracts/arinc429.yaml), 10 rules | a decoder in the test (no sigrok decoder) | reference model; chip RTL with both engines at work. No hardware yet |
| SAE J1850 VPW, transmit | [`j1850vpw_tx.s`](../firmware/protocols/j1850vpw_tx.s), 91 words | [`j1850vpw.yaml`](../contracts/j1850vpw.yaml), 7 rules | a decoder in the test, and literal widths and CRCs from SAE J1850 (sigrok's upstream `sae_j1850_vpw` decoder is not in the installed release) | reference model; chip RTL with both engines at work. No hardware yet |
| IrDA SIR 115.2 kbit/s, transmit (LED drive) | [`irda_sir_tx.s`](../firmware/protocols/irda_sir_tx.s), 25 words | [`irda_sir.yaml`](../contracts/irda_sir.yaml), 3 rules | a decoder in the test: UART from pulses and IrLAP frames (no sigrok decoder) | reference model; chip RTL with both engines at work. No hardware yet |
| Quad SPI write into a W25Q80BV (a write-only variant of SPI) | [`qspi_tx.s`](../firmware/protocols/qspi_tx.s), 57 words | [`qspi.yaml`](../contracts/qspi.yaml), 9 rules, PASS-only | a flash model in the test | reference model; chip RTL with both engines at work. No hardware yet |
| Synchronous HDLC for PPP (RFC 1662), line driver | [`hdlc_tx.s`](../firmware/protocols/hdlc_tx.s), 78 words | [`hdlc.yaml`](../contracts/hdlc.yaml), 3 rules | a decoder in the test from RFC 1662 (no sigrok decoder) | reference model; chip RTL with both engines at work. No hardware yet |
| DYNAMIXEL Protocol 2.0 controller, PING and status reply (half duplex) | [`dynamixel.s`](../firmware/protocols/dynamixel.s), 53 words | [`dynamixel.yaml`](../contracts/dynamixel.yaml), 5 rules | sigrok `uart`; a servo model and packet decoder in the test | reference model; chip RTL with both engines at work. No hardware yet |
| FlexRay static frame, 2.5 Mbit/s, transmit | [`flexray_tx.s`](../firmware/protocols/flexray_tx.s), 89 words | [`flexray.yaml`](../contracts/flexray.yaml), 6 rules | sigrok `flexray`; a decoder in the test | reference model; chip RTL with both engines at work. No hardware yet |
| VGA 800x600 at 60 Hz sync (sync timing only, no video) | [`vga_sync.s`](../firmware/protocols/vga_sync.s), 42 words | [`vga_hsync.yaml`](../contracts/vga_hsync.yaml), 4 rules, and [`vga_vsync.yaml`](../contracts/vga_vsync.yaml), 3 rules | a decoder in the test (no sigrok decoder) | reference model; chip RTL with both engines at work. No hardware yet |
| IO-Link (SDCI) master port, COM3: wake-up, M-sequence, device reply | [`io_link.s`](../firmware/protocols/io_link.s), 95 words | [`io_link.yaml`](../contracts/io_link.yaml), 11 rules | sigrok `uart`; a device model in the test | reference model; chip RTL with both engines at work. No hardware yet |
| Commodore serial bus, controller and talker | [`cbm_iec.s`](../firmware/protocols/cbm_iec.s), 96 words | [`cbm_iec.yaml`](../contracts/cbm_iec.yaml), 5 rules, and [`cbm_iec_eoi.yaml`](../contracts/cbm_iec_eoi.yaml), 4 rules | sigrok `iec`; a drive model in the test | reference model; chip RTL with both engines at work. No hardware yet |
| IRIG-G time code generator, DC level shift | [`irig_g_tx.s`](../firmware/protocols/irig_g_tx.s), 45 words | [`irig_g.yaml`](../contracts/irig_g.yaml), 8 rules | decoder in the test | reference model; chip RTL with both engines at work. No hardware yet |

## CAN

**Speaks:** data and remote frames with 11-bit or 29-bit identifiers, bit stuffing, CRC-15, the ACK slot.
It waits for a free bus. A node that starts in the third bit of intermission, before it, is joined at once;
when another node wins the arbitration it lets go in the very bit it loses, so the winner's frame arrives
whole. That is tested with two nodes that wait for the same busy bus, the other one starting anywhere from
120 cycles before our start bit to 25 after it, with the higher and with the lower priority. Tested at 125,
250, 500, 625 kbit/s and 1 Mbit/s on the model, and at 500 kbit/s on the chip's RTL. When it sends alone,
every edge is on the bit grid to the cycle.

The chip has no bit-stuffing hardware (it was dropped on 2 December, when a program had 96 words). The
program does the work instead: it keeps the last bits sent in the input shift register and looks for five
equal ones.

**Judges** (500 kbit/s; a level may be 7% short):

| Rule | VIOLATION, for example | Not seen |
| --- | --- | --- |
| a dominant level lasts at least one bit | bits more than 13% too short | bits 7% to 13% too short: CAN'T TELL |
| a dominant level lasts at most five bits, and half a bit for the delay between nodes | a missing stuff bit, an active error flag | a dominant level that has not ended yet: rules are looked at on an edge, so a stuck bus gets no verdict |
| a recessive level longer than five and a half bits lasts at least ten | a frame that starts 6 to 9 bits after the one before | one that starts sooner: that looks like data |

A bus that is too slow is caught only if a frame holds five equal dominant bits. **Legal but reported:** an
overload frame breaks the second and the third rule; the contract is for a bus whose nodes send none.
**Not judged:** a short recessive level, because one wire does not show whether other nodes shortened it.

**Limits:** the receiver is a separate program ([below](#can-receive-and-acknowledge)). The transmitter sends no error flags, keeps no error counters and does not
resynchronize after the start bit. It reports a lost arbitration and a bit error with the same code. At 500
kbit/s the host must hand over each byte within about 20 us (one command and its reply at 3 Mbaud); a late
host is reported and the frame is cut off. Faster rates need a host that sends commands without waiting for
each reply, which is not tested.

An independent review (17 December) found that the first version could destroy another node's frame when both
started within 46 cycles of each other, and that the tests could not see it. Both are fixed.

## WS2812B

The [Worldsemi data transfer table, p. 3](https://www.mouser.com/datasheet/2/813/WS2812B-3401633.pdf#page=3)
used here specifies a reset low longer than 50 us. Other revisions have different requirements.

**Speaks.** One or two pixels at 800 kbit/s on push-pull uio[0]. Start the Player, let it drive
DIN low, then start the Referee on channel 0 before sending data. This avoids sampling the initial
one-cycle high when the output first turns on. Send the pixel count (1 or 2), then green, red,
blue bytes per pixel. Each bit starts high. At tick 24 the Player shifts out the data bit, so a
zero falls then and a one stays high until tick 48. The next bit starts at tick 75, even across
byte and pixel boundaries. Reset holds low for at least another 60 us.

One byte takes 10 us on the wire. After loading the first green byte the program waits 80 us to
prefill the four-byte FIFO. Both frame sizes work with one host byte every 20 us. Wait for the
reply before the next frame. 0 means complete, 2 rejects an invalid count, and 1 means late data.
In that case a prefix may latch. Finish supplying the declared frame so the Player can discard
the remainder. Polling an empty FIFO between frames can set IN_UNDERRUN even on a good run.

**Judges.** High pulses must be 250–950 ns and data lows 300–1000 ns. A low longer than 2 us is
treated as a candidate reset and checked against 50 us at the following rise. Near the 2 us split
the classification can be skipped. The final idle has no closing edge. A borderline 50 us reset
gets CAN'T TELL. These outer limits cannot distinguish the intended bit, check the gaps between
the zero and one windows or pair a high with its following low. A new rise replaces the previous
rise timestamp, so the tests check the bit period directly. For sustained monitoring use counters
with non-PASS reporting. Reporting every check can overflow the eight-slot verdict FIFO.

## 1-Wire, standard speed

Use `firmware/protocols/onewire_master.s` at 60 MHz with uio0 open drain
and an external pull-up. Send ASCII `S` for a 500 µs reset and 500 µs
recovery. OUT gives 1 if low at 70 µs after release, 0 if high, or 2 if
still low at the end. Send `X` and a byte for eight LSB-first 70 µs slots.
A one releases after 6 µs and a zero after 65 µs. OUT holds the sampled
byte. To read, send `X FF`. For Read ROM on one drop, send `S`, check
presence, exchange `33` hex, then exchange eight `FF` bytes. Drain each
result. Late input pauses between bytes with DQ released. Polling an empty
FIFO can set IN_UNDERRUN. No strong pull-up or parasite-power support.

Use separate capture windows on DQ. Arm `contracts/onewire.yaml` on idle
high for writes only. It checks low widths and recovery. A low in the
15–60 µs gap can trip both overlapping guards. The waveform alone cannot
identify the intended bit. For `contracts/onewire_presence.yaml`, arm
during reset low and stop before data. The reset release produces two
cold CAN'T TELL results, then a present device gives four measurements.
An absent pulse has no closing edge. Use the Player's presence response.
The 480 µs reset requirements exceed the timestamp range. The bench
checks slot spacing and read timing separately. These are model results
under the declared bus assumptions, including a 200 ns rise and 20 ns
fall limit. Measure the actual pull-up and wiring before using those limits.

## USB low-speed, digital packet transmit

At 60 MHz, `firmware/protocols/usb_ls_tx.s` uses uio0 for D+ and uio1 for D−.
Both are push-pull. Use a digital test fixture with local readback. Keep
the outputs isolated from a USB cable. RUN initially drives both pins high
for one clock. Start the Player first and arm the Referee after idle J
(D+ low, D− high) has settled.

Send a length from 1 to 4 followed by that many bytes, PID first, including
the host-computed CRC where required. For example, send `04 C3 F9 80 FD`
(hex) for DATA0 with one byte F9. The last CRC bit requires a stuffed zero
just before EOP. Keep the gap between accepted host bytes at or below
20 µs. During a 90 µs lead time the entire packet fits in the four-byte
FIFO. Wait for the OUT byte before sending another length. Zero means sent.
One means the packet was truncated and the Player halted. Discard late
input and restart. Two rejects a length without consuming a body. Empty
polls can set IN_UNDERRUN even on success.

The Player inserts SYNC and stuffs after six ones, including across bytes.
A zero switches J/K by lowering the high pin then raising the other pin a
clock later. EOP holds both low for 80 clocks then returns to J. The bench
checks every cycle, and sigrok decodes the signalling and packet fields.

Use separate runs for `contracts/usb_ls.yaml` (D+ on channel 0) and
`contracts/usb_ls_eop.yaml` (D+ on 0, D− on 1). The first checks data run
widths. The second checks D− widths and times SE0 from the later falling
edge to the return to J, assuming complementary traffic outside SE0.
Long idle is excluded. The digital limits assume fast logic edges. Exact
bit count, stuffing, CRC, line-state legality, electrical compliance and
transaction scheduling are outside these timing verdicts.

## PS/2 keyboard or mouse link

`firmware/protocols/ps2_device.s` uses uio0 for Clock and uio1 for Data,
both open drain with external pull-ups. The device supplies the clock in
both directions. At 60 MHz the low phase is 33 µs and the high phase
40 µs, about 13.70 kHz. Allow at least 60 µs of Clock high before
transmission. Use a level-compatible interface for a physical bus.

Send one raw scan-code byte per IN entry. For example, `15 F0 15` sends
a set 2 Q make and break sequence. The Player inserts start, odd parity
and stop. A PS/2 host can inhibit transmission and request a transfer.
The device clocks the byte in and acknowledges a valid frame on the
wire. This link ACK is separate from a keyboard command response.

Drain OUT, where 0 means sent, 1 precedes a received byte, 2 means bad
parity, 3 missing stop, 4 interrupted transmit and 5 interrupted receive.
For retryable multi-byte sequences send one byte at a time, wait for its
completion and resubmit the whole sequence after 4. Empty polls while
idle can set IN_UNDERRUN. The controlling software owns buffering, scan
sets and command responses. Bad parity or missing stop gets no link ACK.
On a missing stop the device waits for Data release.

Use `contracts/ps2.yaml` for uninterrupted device frames (Clock on
channel 0, Data on 1). It checks clock phases, setup, time from Clock
rise to a Data change, and distinguishable starts after a previous
frame. Long idle and repeated bits need different treatment from active
transitions. For a host request, arm `contracts/ps2_host.yaml` on Clock
before inhibit. It checks pulse widths and the inhibit interval using
width guards. Neither contract reconstructs the frame. The tests check
bit order, parity, stop and ACK separately.

Timing follows [Adam Chapweske, The PS/2 Mouse/Keyboard Protocol
(1999), Communication and Figures 2–4](https://www.burtonsys.com/ps2_chapweske.htm).

## DHT22 / AM2302, sensor and reader

`firmware/protocols/dht22.s` uses uio0 open drain with an external pull-up.
The same 60 MHz image can emulate the sensor or read one. The example
contracts model a short bus with a 4.7 kΩ pull-up, 50 pF total load, ≤50 ns
fall, 100 ppm clock error and 5 ns skew. Check those assumptions on the
fixture and recompile if they change.

- To emulate the sensor, queue five bytes before the external host releases
  its start pulse. Load the first byte before the start. Send humidity and
  sign-magnitude temperature in tenths, both high byte first, then the low
  byte of the sum of the first four bytes. For example, `02 92 80 7B 8F`
  represents 65.8% RH and −12.3 °C. Expect one status byte in OUT.
- To read, send `FF` (outside the range of the first humidity byte).
  Drain OUT while the transfer runs. Expect five raw bytes followed by a
  status byte. Verify the byte count, engine state and checksum. Status 0
  means the transfer completed. On missing input during transmission or
  a reader timeout, the Player reports 1 and halts. Discard stale input
  before restarting. Empty polls while idle can set IN_UNDERRUN.

[Aosong AM2302 Technical Manual V1.0, Table 7 and Figure 8](https://aosong.com/uploadfiles/2025/04/20250417105409216.pdf#page=6)
give a 0.8–20 ms start with 1 ms typical. The example in §5.4 asks for
at least 1 ms. The reader drives 60,001 clocks. Observe the sensor's
power-up delay and allow at least two seconds between physical readings.

Use separate captures on channel 0. In `contracts/dht22_turnaround.yaml`
measure the high after host release or the low before final release.
The first edge gives two CAN'T TELL results because its predecessor is
unknown. The second edge closes the measurement. For
`contracts/dht22_response.yaml`, arm after host release and stop on the
first data fall. For `contracts/dht22.yaml`, arm during response high and
stop after the fall ending bit 40, before the trailing low ends. The
overlapping short/long guards can both flag an invalid pulse. Pulse
widths alone cannot establish position, bit count or checksum.

## SENT fast-channel transmitter

`firmware/protocols/sent_tx.s` drives uio0 push-pull into a single logic
input. Use a compatible interface for an automotive receiver. The 60 MHz
Player sends 3 µs ticks (180 clocks) without the optional pause. This
example follows [Freescale AN4852 Rev. 0, §2.1](https://www.nxp.com/docs/en/application-note/AN4852.pdf#page=2).
The sync lasts 56 ticks. The status, six data nibbles and CRC each take
12 plus the nibble value in ticks. Each pulse starts low for six ticks.

Send eight bytes in that order, each 0–15. The host supplies the recommended
CRC-4 from [Microchip DS70005145B, Example 4-1](https://ww1.microchip.com/downloads/aemDocuments/documents/OTH/ProductDocuments/ReferenceManuals/70005145b.pdf#page=10).
Start with 5, process only the six data nibbles and append a zero nibble.
For example, send `03 01 02 03 04 05 06 02`. Keep IN fed at one byte per
20 µs when space is available. Queue the next status before the final
low ends to send continuous frames. The fall closing the CRC begins the
next sync. Without a queued status the pin returns high after six ticks
and waits there. Start a new capture for a separate burst.

Drain one OUT byte per frame. Zero means transmission completed. A missing
byte inside the frame or a value above 15 returns one and halts high.
Discard stale input before restart. An idle poll can set IN_UNDERRUN.

`contracts/sent.yaml` checks this transmitter's low widths and the high
ranges for sync and nibbles. The ±0.2 tick margin on each level is a
fixture choice. The guards overlap between classes. A pulse of the wrong
class can pass, and the high range alone cannot check integer tick spacing.
Use `decode` in `test/tools/test_proto_sent.py` for fall-to-fall timing,
recalibration, pulse count and CRC. A frame in this profile spans 462–810 µs,
longer than the 273 µs timestamp range.

## SMBus Write Byte and Read Byte with PEC

This pair uses the existing `firmware/engine/i2c_controller.s`. Assemble
for the Player at 60 MHz with `TLOW=5100ns`, `THIGH=4850ns` and
`TSU=5100ns` using `referee_host.build(..., equ=...)`. Keep uio2 (SCL)
and uio3 (SDA) open drain. Route SDA to judge channel 0 and SCL to 1.
Within a byte, 306 + 291 + 9 clocks give 10.1 µs per bit (99.01 kHz).
Use the 100 kHz class in [SMBus 3.3.1, Table 2](https://www.smbus.org/specs/SMBus_3_3_1_20241020.pdf#page=18).

The host computes PEC, CRC-8 with polynomial 0x07, initial zero, MSB first,
including address and direction bytes. At address 0x2C, command 0x10,
write A5 with PEC 50. To read it, send 58 10, repeated START, 59, read A5,
ACK it, read PEC 2D, NACK it and STOP. Verify every address and write ACK,
both STOP completions and the read PEC. See
[Figures 27 and 30](https://www.smbus.org/specs/SMBus_3_3_1_20241020.pdf#page=40).
The test queues a fixed exchange on a simulated target. A live host must
stop on a NACK and handle a halted engine or missing reply.

`contracts/smbus.yaml` checks the level widths, including the 50 µs clock
high maximum on ordinary pulses, START, repeated START, STOP, bus free
and data timing. The data hold minimum is zero (Table 2, Note 2).
Near-coincident changes may leave no verdict. An early data change can
look like START or STOP. Check the complete wire trace for clock frequency,
framing and PEC. The example assumes a short digital bus with 2.2 kΩ,
20 pF per line, 20 ns fall, 100 ppm clock error and 5 ns skew. The
compiler uses 30/70% crossings. Verify actual voltage thresholds and
edge rates separately.

The controller releases the lines and halts on a stretch of about 273 µs
at 60 MHz. It cannot implement SMBus millisecond timeout recovery.
The monitor gives no low-width verdict until a rising edge. A very late
rise can still pass the minimum low width. That result says nothing about
timeouts or cumulative extensions.

## CAN receive and acknowledge

`firmware/protocols/can_rx.s` is classical CAN receive on the Player, at 500 kbit/s, on uio0 open drain on a
pulled-up logic bus. It is the receiving side of the CAN family, judged with the same `contracts/can_500k.yaml`;
it needs a 512-word Player (344 words). The program synchronises on SOF, samples at 75% of the bit and adjusts
only after a recessive sample. The falling-edge window is ±12 clocks: an earlier low clamps to the opening, and a
late edge outside the window gives no correction. The idle-timeout refresh can delay SOF acquisition by two clocks.
It removes the stuffing in firmware, uses the CRC-15 hardware, and acknowledges before it checks the ACK delimiter
and EOF. OUT bytes are provisional until `7E 00`; the program's header gives the encoding and the status codes.
Discard a batch after an output overflow, flush and re-arm. See
[Bosch CAN Specification 2.0 (1991), Part B](https://tekeye.uk/downloads/can2spec.pdf#page=58).

Start the Referee first, then the Player, then the traffic. The pull-up must already be present. Supply at least
11 recessive bit times before the first SOF after the Player starts. This lab profile requires dominant reserved
bits, DLC 0-8 and seven recessive EOF bits, stricter than a receiver's last-bit exception. It has no fault
confinement and sends no active error flags; only ACK is driven. On one test vector it decodes from -1.10% to
+1.50% bit-rate error; these are limits of that vector, not a CAN oscillator specification. The timing contract
observes only the wired level. Use a transceiver and a real controller for a live network.

## MIDI 1.0 DIN, transmit

`firmware/protocols/midi_tx.s` sends host-prepared bytes, 8N1 at 31,250 bit/s, on push-pull uio0, before the
current-loop driver. An empty input extends the idle. The tests read the wire with sigrok `uart` and `midi`: Note
On and Off, Control Change, running status, and an F8 clock inserted between a key and its velocity. Start the
Player first, then the Referee, then send bytes.

`contracts/midi.yaml` judges the shortest lows and highs and the longest one-cell low, conditional on a run shorter
than 1.5 cells; see the [MIDI 1.0 Detailed Specification](https://midi.org/midi-1-0-detailed-specification) and
[CA-033, page 2](https://midi.org/wp-content/uploads/wpforo/default_attachments/1709416667-ca33-MIDI-10-Electrical-Specification-Update.pdf#page=2).
The Referee measures runs, not musical messages. It infers no maximum high, no count in long runs, no period and
no message meaning. Nine cells (288 µs) and a byte (320 µs) are beyond the timestamp range; edges faster than 2 µs
need an analog scope.

## DMX512-A, transmit

`firmware/protocols/dmx512_tx.s` sends a null start code and 24 or 512 data slots, 8N2 at 250 kbit/s plus a 1 µs
mark between slots. Send 0 or 1 for the size, then the slot bytes. OUT 0 means finished, 1 means starved: flush
and restart after starvation. TX on uio0 feeds a separate line driver. A logic-only marker on uio1 identifies the
two edges that close BREAK and MAB; without it, the fall at the end of MAB would overwrite the one at the start of
BREAK. Start the Player first, wait for the marker to settle low, then the Referee, then the host.

`contracts/dmx512.yaml` measures the BREAK and MAB minima and the 3.92-4.08 µs cell envelope where it is
observable ([ANSI E1.11-2024, Table 6](https://tsp.esta.org/tsp/documents/docs/ANSI%20E1.11%20-%202024.pdf#page=30)).
The marker can lie, so the test also finds both intervals on TX alone. The tests feed one byte per 20 µs, check
every clock and recover the whole payload through sigrok. The host schedules repeats; a nominal full frame is
23.277 ms. The maxima near a second and the 1204 µs minimum packet interval are beyond the timestamp range.

## LIN 2.2A master

`firmware/protocols/lin_master.s` is a LIN master at 19.2 kbit/s that publishes its own response. Give it the
length, the protected ID, the payload and the checksum from the schedule (`prepare()` in the test). The Player
sends BREAK, delimiter, sync and contiguous serial fields on uio0. A bad length or a missing byte gives OUT 1 and
halts; flush the input and restart. A separate tag on uio1 qualifies the delimiter's minimum. Start the Player
first, wait for the tag to settle low, then the Referee, then the host.

`contracts/lin.yaml` checks isolated lows and highs against the inverse of the master's rate tolerance
([LIN Specification Package 2.2A, §§2.3, 6.3, Table 6.1](https://www.cs-group.de/wp-content/uploads/2016/11/LIN_Specification_Package_2.2A.pdf#page=33)).
This gap-free example does not tolerate extra marks on the monitored single-cell highs. The test's decoder checks
header and response timing and a break of at least 13 nominal bits; a stale timestamp cannot establish that
duration. No external slave, electrical driver, wake-up or diagnostic service is claimed.

## Modbus RTU, request and reply replay

`firmware/protocols/modbus_tx.s` replays Modbus RTU frames at 19200 8E1: FC03 and FC06 requests and replies, with
exclusive ownership of the line; it is not a responding server or a bus arbitrator. IN pairs a flag (1 for the
last byte, else 0) with each byte of the frame before the CRC (address, function, data). The Player computes the CRC with the bitstream unit and forms even
parity by reading TX back. OUT 0 means complete, 1 invalid or starved: flush and restart. The host sends one byte
every 20 µs. Start the Player first; keep a real transceiver inhibited until RUN, since the push-pull enable is
briefly high.

`contracts/modbus.yaml` checks logic-side level widths against a ±1% example baud window. The host test checks the
11-bit framing and the gaps between characters. At exactly 19200 baud, 1.5 and 3.5 characters are 859.375 µs and
about 2005.21 µs, beyond the timestamp range; the fixed 750 / 1750 µs values apply only above 19200
([Serial Line V1.02, §2.5.1](https://cdn.linak.com/-/media/files/ic-and-bus-actuators/modbus-over-serial-line-v1-02.pdf#page=13),
[Application Protocol V1.1b3, §§6.3, 6.6](https://www.modbus.org/docs/Modbus_Application_Protocol_V1_1b3.pdf#page=15)).

## DShot300, transmit

`firmware/protocols/dshot_tx.s` sends DShot300 frames on push-pull uio0, idle low: 16 bits MSB first, each a
3.333 µs cell that is high for 1.25 µs (a zero) or 2.5 µs (a one), as in
[Betaflight's DSHOT guide](https://betaflight.com/docs/wiki/guides/current/Dshot). Send two bytes per frame,
`value >> 4` then `(value & 15) << 4`, where value is the 11-bit throttle shifted left once plus the telemetry
request bit. The Player appends the 4-bit checksum itself: the XOR of the three nibbles is the remainder of
value × x⁴ by x⁴ + 1, which the CRC unit computes. OUT 0 follows each frame and its 20 µs gap. No bidirectional
(inverted) mode, no ESC attached. Start the Player first.

The guide gives nominal targets only, so `contracts/dshot.yaml` judges **this fixture's profile**, not a
standard: each high within ±10% of its nominal, a low of 5 µs or more is a gap and lasts at least 10 µs, and the
lows inside a frame within what a bit period of ±3% leaves. A high between the two windows is neither bit. The
bit period itself (rise to rise) is not judged: one timestamp per line and direction.
The test's decoder reads every frame and its checksum, and sigrok's `pwm` decoder checks the duty cycle of the
first 15 bits of each frame (the last bit has no next rise inside the frame).

## ARINC 429 high speed, transmit

`firmware/protocols/arinc429_tx.s` drives two push-pull logic rails ahead of a line driver: A (uio0) high for
HI, B (uio1) high for LO, both low for NULL. At 100 kbit/s each cell is 5 µs active and 5 µs NULL, 32 cells per
word, then at least four NULL cells. Send 8 bytes per word in transmission order, four cells each, least
significant pair first (bit 2k = A, bit 2k+1 = B of a cell). The host orders the label (bit 1 is its most
significant bit) and sets the odd parity of bit 32. Keep up inside a word: at least one byte per 40 µs. A byte
missing when its cells are due gives OUT 1, both rails NULL, halt. Start the Player first.

`contracts/arinc429.yaml` judges each rail's active half (X = 5 µs ±5%), the bit time (Y = 10 µs ±2.5%) where a
one meets a zero (A rise to B rise and back), and the word gap when the same rail ends one word and starts the
next ([ARINC 429 Part 1-17, timing diagram](https://rotate.aero/media/kunena/attachments/936/Arinc429WordList_2024-02-12.pdf#page=126)).
The minimum gap is the shortest legal NULL after the last cell (Y min − X max = 4.5 µs) plus four shortest bit
times: 43.5 µs. The bit time between equal bits and the other two gap cases are left to the test's decoder, an
exact check of this firmware's grid (stricter than Part 1's ranges, so not a conformance oracle) with the parity
and the 32-cell length; the tests compare the labels read from the wire with the expected ones. Rise and fall times (1.5 ± 0.5 µs) are analog and need the
line driver and a scope.

## SAE J1850 VPW, transmit

`firmware/protocols/j1850vpw_tx.s` sends J1850 VPW frames at 10.4 kbit/s on push-pull uio0, the transceiver's
input: high is active, low passive. Each bit is one level, levels alternate: passive short (64 µs) = 0, passive
long (128 µs) = 1, active short = 1, active long = 0 (SAE J1850, 8.6.2.1, Figure 14), after a 200 µs active SOF. For each byte of the frame (at
most 11), send the byte and then a flag, 0 if more follow, 1 for the last. The Player appends the CRC-8
(x⁸+x⁴+x³+x²+1, initial all ones, sent inverted) from the CRC unit, then holds passive for EOD, EOF and IFS
(300 µs) and sends OUT 0. A missing byte gives OUT 1, TX passive, halt. uio1 is a logic tag, not part of J1850:
each symbol puts its bit there and reads it back, because a level's length depends on the bit and the Player can
branch only on a pin or a flag. No IFR, no arbitration, no break. Start the Player first.

`contracts/j1850vpw.yaml` judges the transmitter's level windows of
[SAE J1850 (MAY2001), 9.3.3.1, Table 5](https://ptacts.uspto.gov/ptacts/public-informations/petitions/1550976/download-documents?artifactId=QGQwZoktVLveEWpRa99iGOGx70-jm6KK_y9Ab1KTWpRpdVadxs8mUsI#page=33):
short 49-79 µs, long 112 µs or more, and the 218 µs SOF maximum for every active level, each level classified by
its own length at 95.5 µs. Not judged on the chip: the long maximum (145 µs) and the SOF minimum (182 µs), because
telling them apart needs a threshold between 145 and 182 µs and a condition's limit must be below about 136 µs
here;
the passive maximum, since EOD runs into EOF and IFS; and EOD, EOF, IFS and break, which reach or pass the 273 µs
range. A legal break (280 µs or more) is at most CAN'T TELL, never a violation. The test's decoder
checks all of these and the CRC.

The tests also check, with no decoder, the literal symbol widths of SAE Table 1's example F2 01 83 37 and the
published CRC-8 examples. The decoder takes an IFS from 280 µs (Table 5) and refuses messages outside 2 to 12
bytes; the host must send 1 to 11 bytes (the firmware does not check the count).

## IrDA SIR, transmit

`firmware/protocols/irda_sir_tx.s` drives the IR LED driver's input on push-pull uio0 (high = light) at
115.2 kbit/s: each UART bit (start, 8 data least significant first, stop) is a cell of 521 clocks, and a zero is
a pulse of 98 clocks (3/16 of a bit, 1.63 µs) from 7/16 of its cell. Send each byte inverted (~b): the Player
shifts it out and a data zero drives the pulse without a branch. Bytes may come at any pace; a byte that arrives
during a stop cell waits for the cell to end. The host builds any IrLAP framing (XBOFs, BOF C0h, escapes, FCS-16,
EOF C1h). Start the Player first.

`contracts/irda_sir.yaml` judges the pulse width, 1.41 to 2.23 µs, from
[TI TIDUCF0, Table 2](https://www.ti.com/lit/ug/tiducf0/tiducf0.pdf#page=6), and the shortest dark time between two
zeros. The table gives no dark limit: that one is derived (the shortest cell at −0.87 % less the longest pulse,
less twice the ±6.5 % edge jitter of [IrPHY 1.2](https://web.mit.edu/rec/iap/mirror/irda/IrPHY_1_2.PDF), taken as a
share of the bit, the reading that never accuses a legal transmitter: 5.25 µs) and says so. The test's decoder reads the bytes from the pulses and the
IrLAP frames, FCS included. Optical power and edges are out of scope.

## Quad SPI write (a write-only variant of SPI)

`firmware/protocols/qspi_tx.s` is the host side of Winbond W25Q80BV writes, mode 0 at 100 kHz: uio0 /CS, uio1 CLK,
uio2..5 IO0..IO3, all push-pull. The host sends (byte, flag) pairs: 0 a single-lane byte on IO0 (most significant
bit first), 1 the same and the last of the transaction, 2 a quad byte (IO3..IO0 carry bits 7..4, then 3..0), 3 the
same and the last; /CS falls before the first byte and rises after the last, then OUT 0. Write Enable (06h) and Quad
Page Program (32h, 24-bit address on IO0, data on four lanes) are built this way. A late byte only pauses CLK low.
There are no reads and no turnaround: a pin's direction cannot change while a program runs, so the flash's QE bit
must already be set and the host waits out the page program time (4 ms maximum) instead of polling status. Start the
Player first. A real flash must not be wired for programming during these tests.

`contracts/qspi.yaml` takes the W25Q80BV's AC table (Revision C1, section 8.6): clock high and low 4 ns, /CS setup and
hold 5 ns, data setup 2 ns and hold 5 ns, /CS deselect 100 ns. These are a few nanoseconds: at 60 MHz the chip
**never accuses** on this bus; every rule answers PASS, CAN'T TELL or nothing, so the contract confirms margins rather than
finding violations. Four judge channels cover six lines in two passes, CS, CLK, IO0, IO1 and then CS, CLK, IO2, IO3;
no claim is made that all six were judged at once. A flash model in the test reads both lane pairs and checks Write
Enable, the address, page wrap and that programming only clears bits.

## Synchronous HDLC for PPP, line driver

`firmware/protocols/hdlc_tx.s` drives a synchronous HDLC line for PPP
([RFC 1662](https://www.rfc-editor.org/rfc/rfc1662.html)) at 100 kHz: uio0 CLK, running all the time, and uio1
DATA, changing after each falling edge for a receiver that samples on the rising edge, least significant bit first.
Between frames it sends flags (7Eh). The host sends the frame already stuffed (a 0 after five 1s), with its FCS-16
and closing flag, as (bits, n) pairs of 1 to 8 bits, and announces the last pair with (any, 0) just before it; the
Player then sends OUT 0. The CRC unit's stuffing rules are CAN's and USB's, not HDLC's, so the stuffing is the
host's. Inside a frame the host must stay ahead: at one byte per 20 µs it does; slower than one per 40 µs the Player
aborts the frame (eight ones), sends OUT 1 and returns to flags. After OUT 1 the host must stop sending that frame:
its remaining pairs would go out as a new frame with a bad FCS and earn their own OUT 0, which is not a success.
Start the Player first.

`contracts/hdlc.yaml` judges the electrical timing of a Zilog Z85C30 receiving with an external TRxC clock
([PS011708-0115, Table 7](https://www.allelcoelec.com/datasheets.b4/Z85C3008PSG.pdf#page=67), 10 MHz grade): clock high
and low at least 120 ns (at 60 MHz these can only be confirmed) and data hold after the rising edge at least 125 ns.
The 400 ns clock cycle is rise to rise, which the chip cannot measure; the test's decoder checks it, and checks all
of RFC 1662's framing: flags, zero-bit insertion, abort and the FCS-16.

## DYNAMIXEL Protocol 2.0 controller (PING and status reply)

`firmware/protocols/dynamixel.s` is the controller of a half-duplex TTL bus at 57,600 bit/s 8N1 through a direction
buffer: uio0 TX and uio1 DIR, push-pull (DIR high: the buffer drives the bus), uio4 the bus itself, an input. The host
builds the instruction packet (header FF FF FD 00, ID, length, instruction, parameters, byte stuffing, CRC-16) and
sends it as (flag, byte) pairs, flag 1 on the last byte. The Player drives the bus, sends the bytes, finishes the last
stop bit, releases the bus and listens: OUT 0 and the byte for every byte it receives, 1 after 1.5 ms of quiet (the
protocol's byte-to-byte limit), 2 on a low stop bit, 3 when a host byte comes late. This is a real exchange: transmit,
direction handover, receive. Start the Player first.

`contracts/dynamixel.yaml` judges the bus and DIR from the [ROBOTIS e-Manual](https://emanual.robotis.com/docs/en/dxl/x/xl430-w250/):
every bit within the XL430-W250 page's 3 % baud error, the last stop bit driven to its end before DIR falls, and the
servo's Return Delay Time (register 9 = 50: 100 us; the default 500 us is beyond the range). The chip cannot see when
the servo starts counting (the middle of the last stop bit or its end), so `reply` runs from the stop bit's rise, which
no valid stop sample can precede, to the reply's first fall, with a minimum of 97 us. The 3 % allowed for the servo's
delay timer is our assumption, not a ROBOTIS figure: the e-Manual gives no tolerance for the delay. VIOLATION is the
strong answer: no servo within these assumptions gets one. PASS proves less than the full 100 us: at nominal bit
rates it is certain from about 80 us of actual delay if the servo counts from the stop bit's end and from about
88.5 us if it counts from the middle, so a reply up to about 20 us (or 11.5 us) early can pass. Until 25 December the
rule ran from DIR's fall with a minimum of 100 us less one bit; a controller releasing 7 us late (inside the window
below) and a servo 2.5 % fast that counts from its stop sample then got a false VIOLATION (found by an outside
review; the tests keep that case and a servo 3 % fast in its delay timer, which `min: RDT` would also accuse).
No source bounds how late a controller may let go, so the reply is judged only after a prompt release (DIR within
1.5 bits of the rise into the last stop bit) and only at its first start bit: after a late release, or when the last
byte's top bit is 1, it gets no answer rather than a wrong one. Set the Return Delay Time to 10 us or more: a servo
3 % fast could otherwise answer before the bus is released. The test's servo model answers a PING; the published PING
and status packets of the [Protocol 2.0 page](https://emanual.robotis.com/docs/en/dxl/protocol2/) come out bit for bit, CRC-16 matches all
four published packets, and sigrok's uart reads both directions.

## FlexRay static frame transmitter

`firmware/protocols/flexray_tx.s` drives TxD (uio0) and TxEN (uio1, active low) of a FlexRay node at 2.5 Mbit/s,
channel A: TSS, FSS, a BSS and eight bits for each byte, FES, with TxEN low from the TSS to the end of the FES
(FlexRay Protocol Specification 2.1 Rev. A, chapter 3). The frame is an empty static frame (payload length 0: the
5-byte header and the 24-bit frame CRC, 88 bits), built into the program as fixed vectors `F0`..`F7`, computed
offline and set when assembling: the specification has the header CRC configured offline, and the chip's host link
(one IN byte per request and reply) cannot feed a byte every 4 us. Any host byte sends one frame; the program then
waits the 11 idle bits of cChannelIdleDelimiter, so queued host bytes still leave the channel idle between frames,
and gives OUT 0.
No schedule, clock synchronization, bus guardian or dynamic segment. Start the Player first.

`contracts/flexray.yaml` judges what the coding rules and Appendices A and B fix: a LOW at least gdBitMin (1500 ppm),
no LOW longer than the longest TSS (15 bits), no HIGH inside a frame longer than ten bits (derived from the coding),
a TSS of at least three bits, and TxEN rising one bit after the FES's HIGH begins. One-bit levels within 1500 ppm
are inside the chip's guard band: legal ones are CAN'T TELL, and only gross errors are accused. A HIGH's minimum is
left out: with it the program could not keep up with one-bit levels. The idle time between frames is not judged: a
rule from TxEN's rise to its next fall gives no verdict, because TxEN and TxD fall at most a clock apart; a test
queues six host bytes and checks the 11 bits. The test's decoder and sigrok's `flexray`
decoder read the frames and check both CRCs; the specification gives no worked CRC example, so the header CRC is
checked against a value from a vendor's example configuration.

## VGA sync, 800 x 600 at 60 Hz (sync timing only, no video)

`firmware/protocols/vga_sync.s` generates HSYNC (uio0) and VSYNC (uio1), positive, from the
[VESA DMT](https://glenwing.github.io/docs/VESA-DMT-1.13.pdf) 800 x 600 at 60 Hz timing (DMT ID 09h, adopted as VESA
#900602): 40 MHz pixels are 1.5 clock cycles, so every count is whole (a line of 1584 cycles, HSYNC 192, 628 lines,
VSYNC 4 lines from line 601). The tables give VSYNC in whole lines; this generator changes it with HSYNC's leading
edge. No video. Start the Player first.

The table's tolerance is the pixel clock's +-0.5 %; the limits are those times widened by 10 ns of edge jitter the
standard does not state (derived, and said so). HSYNC and VSYNC have **two contracts**, each in its own pass:
VSYNC's edges come with HSYNC's, and one program watching both could not order them, so VSYNC would get no verdict.
[`vga_hsync.yaml`](../contracts/vga_hsync.yaml): a legal HSYNC width (+-16 ns of 3.2 us) is CAN'T TELL at 60 MHz and
only a gross error is accused; its low time is confirmed. [`vga_vsync.yaml`](../contracts/vga_vsync.yaml): VSYNC's
four lines are confirmed; its low time (624 lines, 16.5 ms) is beyond the chip's bounds, so only "at least 130 us"
is judged. The test's decoder counts lines and pixels.

## IO-Link master port, COM3

`firmware/protocols/io_link.s` is one master port of IO-Link, the point-to-point link to industrial sensors
([Interface and System Specification 1.1.3](https://io-link.com/fileadmin/user_upload/Downloads/Package_2020/IOL-Interface-Spec_10002_V113_Jun19.pdf)),
at COM3, 230.4 kbit/s. uio0 TX and uio1 DIR, push-pull, go to a master transceiver; uio4 reads C/Q back. It sends the
80 µs wake-up pulse, waits TREN and TDMT, sends an M-sequence the host built (MC, CKT with its 6-bit checksum, data),
releases the line at the end of the last stop bit and reads the device's answer, checking parity and stop bits. A bit is
260.42 clocks: the program alternates 260 and 261. COM1 and COM2, cyclic timing, the retry strategy and the checksum are the
host's or not done. Start the Player first.

`contracts/io_link.yaml` judges C/Q and DIR. The device's response time tA, 1 to 10 bits, runs from the *end* of the
master's last stop bit, and that instant has no edge on C/Q when the octet ends in ones. The program marks it with DIR's
fall; a test checks that for twelve endings, and replies from 0.85 to 11.5 bits are judged against the wire. The
contract allows the release to be up to 1/16 bit late, so it never blames a device for the port's delay. The price is what a
PASS certifies: at least 15/16 bit and at most 10 1/16 bits, where the standard says 1 and 10. The port itself must be
checked first: one that lets go *early* after an octet ending in ones is seen by nobody, and a legal late reply is then
blamed. The wake-up pulse (75 to 85 µs) and tA are the standard's limits. **The pulse is judged only when C/Q rests at 0 V.**
When the device's switching output holds the line at 24 V the pulse goes the other way, no rule measures it, and the counters
of `wake_min` stay at zero. The limits on pauses (t1, t2) are derived: no legal message shows a high level
longer than ten (twelve) bits; a shorter pause hides behind an octet that ends in zeros. A legal bit lies inside the chip's own
uncertainty of the master's 0.1 % rate limit, so that rule answers CAN'T TELL when all is well and accuses from about 1.2 %.
A device whose clock is 2 % fast and that aims at 1.05 bits answers after 0.81 bits on the wire, and is accused: rightly.

| Fault | Referee | Decoder or device only | Nobody |
|---|---|---|---|
| wake-up pulse outside 75 to 85 µs, line resting at 0 V | yes | | |
| the same, line held at 24 V by the device | | yes (it does not wake up) | |
| reply earlier than 15/16 bit or later than 10 1/16 bits | yes outside the measurement guard band, otherwise CAN'T TELL is possible | | |
| reply between 15/16 and 1 bit, or between 10 and 10 1/16 bits | sometimes, depending on the port's release | | otherwise |
| master's bit off by more than 1.2 % | yes | | |
| release early or late, last octet with parity 0 | yes | | |
| release early or late, last octet with parity 1 | | | yes |
| pause too long inside a message | only after an octet ending in ones | | after other octets |
| parity, stop bit, checksum, wrong octet | | yes | |

## Commodore serial bus, controller and talker

`firmware/protocols/cbm_iec.s` drives the serial bus of the Commodore 64
([Programmer's Reference Guide](https://www.zimmers.net/cbmpics/cbm/c64/c64prg.txt), pages 363 to 366): ATN (uio0), CLK
(uio1) and DATA (uio4), open drain. It sends commands under ATN (LISTEN, SECOND, UNLISTEN) and data bytes, waits for the
listener as long as it likes, signals the last byte by staying silent (EOI), takes the listener's answer, and reports a missing
device or handshake after 1 ms. Not done: the TALK turnaround and the controller as listener, SRQ, fast loaders. Either
engine may start first.

Two contracts, two passes. `contracts/cbm_iec.yaml`: bit set-up and data valid (20 µs), handshake to ATN release (20 µs)
and the 200 µs a listener must wait before it answers an EOI. `contracts/cbm_iec_eoi.yaml`: that answer's 60 µs, the
talker's 60 µs to go on, and the clock's low time. All limits are the guide's; the edge rates are our fixture's. Set-up time is not judged where
the guide lets a *listener* move DATA just before CLK rises (its late answer to ATN): early versions of these rules
accused a legal drive there, and the tests keep both cases.

**The EOI answer is held to the general minimum of 60 µs.** Note 5 of the guide's table asks 80 µs of an *external* listener,
such as a drive. The wires do not say who listens, so an answer of 61 or 70 µs passes here although it is too short for a
drive. For a bus where every listener is external, change `Tei` to 80 µs.

**The handshake before ATN's release (`Tr`) is judged when it can be seen.** A listener that answers while the talker still
holds a last zero bit makes no edge on DATA; `Tr` then gives no answer. `Tr_clk` covers part of that case: less than 20 µs
between the last clock and ATN's release is a violation whatever DATA shows. Its PASS does not say that `Tr` was kept.

| Fault | Referee | Decoder or drive only | Nobody |
|---|---|---|---|
| set-up, data valid, EOI answer (against 60 µs) or return too short or long | yes | | |
| ATN released under 20 µs after a handshake that has an edge, or after the last clock | yes | | |
| the same after a handshake without an edge, 20 µs or more after the last clock | | | yes |
| an external listener's EOI answer of 60 to under 80 µs | | | yes |
| silence over 200 µs that is not an EOI | | yes (the drive answers it as one) | |
| under 100 µs between bytes | | yes | |
| wrong bit order or byte; DATA moving while CLK is high | | yes | |
| no device, no handshake, no EOI answer | | yes (the Player's OUT 1 and 2) | |
| EOI answer longer than 95 µs, then a slow talker | | yes | |

## IRIG-G time code generator

`firmware/protocols/irig_g_tx.s` generates IRIG-G in its DC level shift form
([IRIG Standard 200-04](https://www.richardhess.com/manuals/IRIG_Timecode/IRIG_TIMECODE_200-04_TT-45.pdf), 6.6): 100 marks in 10 ms,
one every 100 µs, 20, 50 or 80 µs long for a zero, a one and a position mark. The host sends the BCD date and control
bits, 19 bytes a frame; the Player adds the position marks and joins frames without a gap. The time in the standard's own
Figure 6-5 comes out mark for mark, with no jitter in the model. No modulated form, no synchronization to a clock. Start the
Player first.

`contracts/irig_g.yaml` judges the lengths. **The standard gives them no tolerance**: what it limits (Table C-1: 20 ns of
rise time and of jitter between leading edges) the chip cannot measure, because two rising edges share one timestamp. The
limits here, 1 µs around each nominal length, are our fixture's, so a VIOLATION means "more than 1 µs off", not
"outside IRIG 200".

| Fault | Referee | Decoder only | Nobody |
|---|---|---|---|
| a mark or gap more than 1 µs from every legal length | yes | | |
| mark in the wrong place, index marker set, digit above 9, cut frame | | yes | |
| the grid drifting, leading edges off by more than one clock from the capture's first mark, also at a frame boundary | | yes | |
| a wrong but well-formed time; jitter below one clock (16.7 ns) | | | yes |
