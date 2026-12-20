# Recordings of real parts, judged

Public logic-analyser recordings of real I2C and UART parts, from the sigrok project's
[example captures](https://sigrok.org/wiki/Example_dumps) (public domain), run through the Referee with
`tools/capture.py` and the contracts in [`contracts/`](../contracts). This is the chip's reference model on
recorded signals, **not a measurement by a chip**.

```bash
python3 tools/capture.py contracts/i2c_fast.yaml \
    test/tools/recordings/sensirion_sht31_25rh_28rh.sr SDA=SDA SCL=SCL
```

**A recording is a measurement too.** An analyser at 8 MHz knows an edge to 125 ns. That sample goes into
the guard band, next to the chip's own uncertainty, so a coarse recording gets more CAN'T TELL and not more
verdicts. Times are those at the analyser's input threshold: a digital recording does not show how slow the
edges were.

## Results (17 December 2026; up to 16.7 ms of each)

| Recording | Analyser | Judged by | PASS | VIOLATION | CAN'T TELL | no verdict | a plain counter: violations |
| --- | --- | --- | --- | --- | --- | --- | --- |
| SHT3x humidity sensor on its bus | 8 MHz | I2C Fast-mode | 2,603 | 0 | 571 | 173 | 140 |
| SHT2x humidity sensor on its bus, "100 kHz" | 8 MHz | I2C Standard-mode | 823 | 0 | 351 | 110 | 13 |
| RTC-8564JE real-time clock | 16 MHz | I2C Standard-mode | 4,289 | 0 | 0 | 1 | 0 |
| USB thermometer: EEPROM and LM75-type sensor | 12 MHz | I2C Fast-mode | 2,432 | 0 | 0 | 302 | 0 |
| 24LC64 EEPROM, power-up of a USB device | 8 MHz | I2C Standard-mode | 4,142 | 0 | 2 | 1 | 0 |
| AT24C128 EEPROM, power-up of an FX2 board | 8 MHz | I2C Standard-mode | 172 | 0 | 0 | 5 | 0 |
| MAX3232E transceiver, 57600 baud | 100 MHz | UART, 2% | 499 | 0 | 1 | 0 | 0 |

"No verdict": a rule applied, but another line's edge was too close to say in which order they came, or a
condition was not certain, so the program gave no answer at all (the `needs` of the contract's certificate).
"A plain counter" compares the same measurement with the limit and has only two answers.

Every one of the 14,960 PASS verdicts was checked against the recording: an interval of n samples lasted
more than n - 1 and less than n + 1 of them, and each PASS holds over that whole range.

## Two recordings with a clock at the limit

On I2C the controller drives the clock, the START and the STOP, so these timings are those of the host
board in each recording, **not of the sensor**.

- **SHT3x recording.** Fast-mode asks for a clock low of 1,300 ns. The shortest are 10 samples: somewhere
  between 1,125 and 1,375 ns each. The plain counter reports 108 violations there and 140 in all. No single
  interval proves one, and the Referee, which judges each interval by itself, says CAN'T TELL. Taken together
  the recording says more: all 24 START holds are 4 samples against a limit of 4.8, which a legal hold would
  not show every time, so there the counter is very probably right.
- **SHT2x recording.** Standard-mode asks for a clock high of 4,000 ns. Of the 353 the rule applies to, 297
  are 32 samples, right at the limit, and 13 are 31 samples: short by less than a sample, if the analyser's
  clock is exact. The plain counter reports those 13; **the Referee does not find them**: with its own 2
  cycles of uncertainty added, it says CAN'T TELL.

So the third answer has a price: a violation smaller than the uncertainty is not reported, and a pattern
over many intervals is not seen. What it buys is that a single report means something. Judged by the much
slower Standard-mode table, the first 1.7 ms of the SHT3x recording get 153 VIOLATIONs of the clock-low
rule, every one borne out by the recording.

## Limits

- Seven recordings, picked by hand from the collection's recordings of 8 MHz or more, after a look at the
  clock timing of all of them: five to have different parts, and the two Sensirion ones because their clock
  sits at a limit. They are examples, not a survey, and say nothing about
  how common such timing is.
- The limits are the bus specification's, not each part's data sheet's. Nothing here says that a part or a
  board is faulty.
- No SPI yet: the parts recorded fast enough have limits of a few nanoseconds, far below a 60 MHz clock.
- Where SDA and SCL change in the same sample their order is unknown; the Referee gives no verdict that
  depends on it.
