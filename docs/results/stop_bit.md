# The same bytes, three answers

A UART transmitter sends the bytes `35 4A` three times at 115200 baud. One thing changes: the stop bit
between the two bytes. The program, the contract and every other level stay the same.

| Stop bit | An ordinary UART decoder | Referee: "every run lasts at least 98% of a bit" |
| --- | --- | --- |
| 417 cycles, 6,950 ns (0.80 bit) | `35 4A`, no framing error | **VIOLATION** |
| 510 cycles, 8,500 ns (0.98 bit) | `35 4A`, no framing error | **CAN'T TELL** |
| 521 cycles, 8,683 ns (1.00 bit) | `35 4A`, no framing error | **PASS** |

A decoder looks at the middle of a stop bit, so it cannot see that the first one is a fifth too short; a
receiver with a slightly different clock may. The limit is 8,507 ns, and the second stop bit is within the
chip's uncertainty of it: 7 ns too short, which nobody can tell with a 60 MHz clock.
[Identical observations](identical_observations.md) shows why the honest answer there is CAN'T TELL.

```bash
python3 tools/experiment_stop_bit.py                                      # the reference model, seconds
cd test && python3 -m pytest tools/test_experiment_stop_bit.py            # sigrok's decoder too, if installed
cd test && COCOTB_TESTCASE=the_same_bytes_with_three_stop_bits make       # the chip's RTL, 3 minutes
```

- **Program:** [`firmware/demos/uart_stop_bit.s`](../../firmware/demos/uart_stop_bit.s). It takes both bytes from the
  host before it sends the first, and makes the stop bit itself, so the host's timing cannot change the wave
  (tested with a byte every 7 us, 20 us and 670 us).
- **Contract:** the shipped [`contracts/uart.yaml`](../../contracts/uart.yaml), rule `run_min`. The 98% is that
  example's tolerance, not a number from a UART standard. Its certificate promises VIOLATION up to 8,372 ns and
  PASS from 8,642 ns, and nothing in between.
- **Where it ran:** the reference model and the chip's RTL, both engines on one chip. Not on a board yet.
- **Checked:** the three waves are equal except for that one level; sigrok and a receiver written in the experiment read the same bytes;
  each verdict is the one on that stop bit, with no flag; a wrong byte with a whole stop bit changes the decoder's answer and
  no verdict, and a short stop bit with the right bytes changes the verdict and nothing the decoder says.

Numbers: [`stop_bit.json`](stop_bit.json).
