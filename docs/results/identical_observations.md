# Two SPI pulses, one sampled history

The [SPI example](../../contracts/spi.yaml) requires SCK to stay high for
at least 250 ns (tCH). Sample at ticks 1 through 42 of each period. Pulse A
fits entirely inside pulse B. Both rise between ticks 0 and 1 and fall
between ticks 15 and 16. **Both read high at ticks 1–15 and low at 16–42.**
At 60 MHz, the true widths are 14½ and 15½ clocks, either side of the
15-clock minimum.

| Case | Rise → fall (clocks) | Ideal high (ns) | Truth | High samples | Model and RTL, each |
| --- | --- | ---: | --- | ---: | --- |
| A | 0.75 → 15.25 | 241.667 | VIOLATION | 15 | 128 CAN'T TELL |
| B | 0.25 → 15.75 | 258.333 | PASS | 15 | 128 CAN'T TELL |
| Short | 0.25 → 9.25 | 150 | VIOLATION | 9 | 128 VIOLATION |
| Long | 0.25 → 21.25 | 350 | PASS | 21 | 128 PASS |

The [model results](identical_observations.json) include exact rational
widths and SHA-256 digests. The test compares all 6,646 bytes of A and B
directly, including framing. The [chip test](../../test/test_identical_observations.py)
resets and reloads the same image over UART for each waveform. It compares
the Referee's full 16-bit synchronized input on every sample. The histories
match. Every pulse has an answer, with zero loss, poisoning or FIFO overflow.

A counter accepting 15 high samples falsely passes A. Raising the threshold
falsely rejects B. Even a deterministic checker that reads the whole frame
must give the same answer to both given the same initial information.
Abstaining avoids a forced error. This witness needs no metastability.
It establishes neither a population error rate nor a measurement of physical
edges. The [separate u = 1 counterexample](verdict_u1_counterexample.md)
addresses the size of the uncertainty bound.

## Reproduce

From the repository root with Icarus and `test/requirements.txt` installed,
run the following commands. Use distinct build directories for each timebase.

```sh
python3 tools/identical_observations.py
cd test
pytest -q tools/test_identical_observations.py
REFEREE_WORDS=112 PLAYER_WORDS=96 pytest -q tools/test_identical_observations.py
make COCOTB_TEST_MODULES=test_identical_observations
make COCOTB_TEST_MODULES=test_identical_observations COCOTB_HDL_TIMEPRECISION=1fs SIM_BUILD=sim_build/fs
REFEREE_WORDS=112 PLAYER_WORDS=96 make COCOTB_TEST_MODULES=test_identical_observations COCOTB_HDL_TIMEPRECISION=1fs SIM_BUILD=sim_build/fs_small
```

The table uses the ideal 60 MHz clock. The [testbench](../../test/tb.v)
period is 16,667 ps. With 1 fs simulator precision an eighth is exactly
2,083,375 fs, giving widths of 241.6715 and 258.3385 ns for A and B.
The default 1 ps run rounds each offset independently to the nearest ps.
Both runs check the applied edge times against the 250 ns limit.

The model checks all 64 rise/fall phase pairs at each of 9, 12, 13, 15, 18,
19 and 21 high samples, reusing one measurement per byte-identical group.
The RTL also drives all 64 pairs twice at 15 high samples in a fifth frame.
Phase zero changes the pin just after sampling. None of the four named cases
has a coincident edge. Gate-level runs skip this test.

With Icarus 12.0, cocotb 2.0.1 and waveform dumping disabled (`FST=-none`),
each 512/512 RTL run took about 5 min 40 s and the 112/96 run took 2 min 21 s.
