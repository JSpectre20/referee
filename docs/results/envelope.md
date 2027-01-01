# What can this bus monitor decide?

The [operating envelope](../../tools/envelope.py) answers two separate questions before loading
a program. Which true intervals will definitely get a decision on this bus? How often can the
program accept an event? A perfectly measurable pulse can go unjudged if the queue is full.

```sh
python3 tools/envelope.py contracts/spi.yaml
python3 tools/envelope.py contracts/spi.yaml --clock-ppm 0 --skew-ns 0 --edge-ns 1
python3 tools/envelope.py contracts/spi.yaml --split
python3 tools/envelope.py contracts/uart.yaml --bit-rate 57600 --json
python3 tools/envelope.py --catalog --json > docs/results/envelope.json
```

Each scenario uses the [contract compiler](../contracts.md) at 60 MHz with all verdicts enabled.
The tool leaves the YAML alone. The [machine-readable catalog](envelope.json) includes each
certificate, rule conditions, level crossings, line settings, remaining program space and gaps
between guaranteed intervals. In a single-file run the keys identify the original, modified
and separate passes. The source name stays fixed. Check the active constants and bus settings.

## SPI worked example

Take the [example SPI timing table](../../contracts/spi.yaml). With CS low, tCH requires at
least 250 ns from the last crossing of the rising SCK edge to the first crossing of the falling
edge. The bus allows 100 ppm of clock error, 5 ns of skew and 5 ns transitions.

| True tCH, ns | What the certificate promises under the conditions below |
|---|---|
| [0, 121.7) | No guarantee. A very short level may be treated as a spike or go unseen. |
| [121.7, 161.1] | VIOLATION |
| (161.1, 339.4) | No guarantee. The chip can sometimes decide here. CAN'T TELL is possible. |
| [339.4, ∞) | PASS |

Thresholds use the compiler's display precision of 0.1 ns. Keep margin at rounded boundaries.
The rule still needs CS low and other lines clear within 78.7 ns of SCK falling. Adjacent pad
levels must exceed 121.7 ns. In particular, do not rely on equality at the rounded lower endpoint.
The time in the left column is the true interval at the specification's thresholds. The chip
sees sampled pad levels. For instance, the [fixed-period simulation](experiment_b.json) decides
some 200 ns highs as VIOLATION even though the bus declaration cannot guarantee that result
across all allowed edge shapes and phases.

The program uses **52 words**, leaving 460 on the 512-word Referee and 60 on the 112-word
variant. Nine of 16 bounds are occupied. Its maximum service costs are 25 clocks on SCK rise,
15 on SCK fall, 21 on CS rise and 16 on CS fall. A uniform 25 clocks per armed event suffices.
With two snapshot slots, any sliding triple can instead span at least 50 sampled clocks from
first to third, even with a close pair. Include armed CS events. A single pair of isolated
edges says little about sustained throughput.

At the example's minimum high and low widths the SCK period is 500 ns. SCK rise plus fall
alone need 40 clocks (666.7 ns nominal) on the longest paths. A sustained burst at those minima
can lose events. The general 50-clock triple test is conservative and accounts for other
armed event types. Use sampled clocks to check the queue condition. A nominal ns conversion
does not account for phase, skew or clock error on an external source.

### Recompile before changing the setup

| SPI options, each relative to the original | Certain tCH VIOLATION, ns | Certain tCH PASS from, ns | Words | Worst clocks/event |
|---|---|---:|---:|---:|
| Original | 121.7–161.1 | 339.4 | 52 | 25 |
| `--clock-ppm 5000` | 122.3–159.2 | 342.1 | 52 | 25 |
| `--skew-ns 2.5` | 119.2–165.7 | 333.8 | 52 | 25 |
| `--edge-ns 10` | 121.7–149.1 | 350.9 | 52 | 25 |
| `--clock-ppm 0 --skew-ns 0 --edge-ns 1` | 116.7–179.9 | 319.8 | 52 | 25 |
| `--split`, tCH pass only | 121.7–161.1 | 339.4 | 15 | 14 |

The ideal clock and skew row is a sensitivity study. Use measured or defensible bounds in
service. `--edge-ns` replaces **every** rise and fall declaration, including RC models, with a
30%–70% scope bound. `--split` recompiles each rule alone, including its conditions, after
any bus changes. This needs repeatable traffic or separate observations. A single pass no
longer covers the other five SPI rules. An over-budget combined program can still have useful
separate passes. A compiler error is reported per pass with a nonzero exit status.

For a slower data rate, `--bit-rate` changes an existing BIT constant to 1 second divided by
the requested rate. The chip clock stays fixed. UART at 115200 baud guarantees run_min PASS
from 8642.0 ns. At 57600 baud this moves to 17150.1 ns. At 9600 baud the compiler refuses the
one-bit classification condition because its 1.5-bit limit exceeds the condition horizon.
For fixed datasheet limits, slowing the actual source only moves the operating point within
the existing envelope. The tool will never scale the requirements to make the signal pass.

## Catalog at the declared bus settings

The counts are **rules**, not measured verdicts. P and V count rules with a nonempty guaranteed
PASS or VIOLATION interval. Can V includes rules where a violation is possible but never
guaranteed. L is the worst handler cost in clocks. The last column gives the sufficient
first-to-third spacing for every consecutive triple of armed events, in sampled clocks.

| Contract | Rules | P | V | Can V | Words | Bounds | L | Triple |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| arinc429 | 10 | 10 | 10 | 10 | 64 | 16 | 31 | 62 |
| can_500k | 3 | 3 | 3 | 3 | 22 | 4 | 15 | 30 |
| dht22 | 6 | 6 | 6 | 6 | 41 | 9 | 41 | 82 |
| dht22_response | 4 | 4 | 4 | 4 | 28 | 5 | 28 | 56 |
| dht22_turnaround | 4 | 4 | 4 | 4 | 24 | 4 | 24 | 48 |
| dmx512 | 5 | 5 | 5 | 5 | 35 | 7 | 21 | 42 |
| dshot | 7 | 7 | 7 | 7 | 35 | 11 | 21 | 42 |
| dynamixel | 5 | 5 | 5 | 5 | 42 | 8 | 23 | 46 |
| flexray | 6 | 6 | 6 | 6 | 41 | 7 | 21 | 42 |
| hdlc | 3 | 3 | 0 | 1 | 34 | 3 | 17 | 34 |
| i2c_fast | 7 | 7 | 4 | 6 | 69 | 12 | 36 | 72 |
| i2c_standard | 7 | 7 | 6 | 7 | 69 | 12 | 36 | 72 |
| irda_sir | 3 | 3 | 3 | 3 | 19 | 3 | 13 | 26 |
| j1850vpw | 7 | 7 | 7 | 7 | 35 | 11 | 21 | 42 |
| lin | 5 | 5 | 5 | 5 | 32 | 7 | 22 | 44 |
| midi | 3 | 3 | 3 | 3 | 25 | 5 | 16 | 32 |
| modbus | 3 | 3 | 3 | 3 | 25 | 5 | 16 | 32 |
| onewire | 5 | 5 | 5 | 5 | 34 | 8 | 30 | 60 |
| onewire_presence | 4 | 4 | 4 | 4 | 24 | 4 | 22 | 44 |
| ps2 | 8 | 8 | 8 | 8 | 76 | 13 | 59 | 118 |
| ps2_host | 5 | 5 | 5 | 5 | 35 | 8 | 52 | 104 |
| qspi | 9 | 9 | 0 | 0 | 82 | 11 | 29 | 58 |
| sent | 6 | 6 | 6 | 6 | 30 | 8 | 23 | 46 |
| smbus | 9 | 9 | 7 | 8 | 81 | 14 | 37 | 74 |
| spi | 6 | 6 | 5 | 5 | 52 | 9 | 25 | 50 |
| uart | 2 | 2 | 2 | 2 | 22 | 3 | 16 | 32 |
| usb_ls | 4 | 4 | 4 | 4 | 24 | 5 | 17 | 34 |
| usb_ls_eop | 8 | 8 | 8 | 8 | 53 | 12 | 42 | 84 |
| vga_hsync | 4 | 4 | 4 | 4 | 20 | 4 | 13 | 26 |
| vga_vsync | 3 | 3 | 3 | 3 | 19 | 3 | 13 | 26 |
| ws2812 | 5 | 5 | 5 | 5 | 28 | 7 | 21 | 42 |
| io_link | 11 | 11 | 11 | 11 | 83 | 16 | 53 | 106 |
| cbm_iec | 5 | 5 | 5 | 5 | 75 | 9 | 42 | 84 |
| cbm_iec_eoi | 4 | 4 | 4 | 4 | 65 | 9 | 48 | 96 |
| irig_g | 8 | 8 | 8 | 8 | 40 | 13 | 30 | 60 |

### Reading a row safely

- For each judged rule, `pass_ns` and `violation_ns` are closed spans. A null upper end is
  unbounded. A null span means no guarantee. For instance Fast-mode I²C tHIGH can detect some
  violations but has no guaranteed VIOLATION span. SPI tSU cannot detect violations at all.
  A false `can_violate` or `can_pass` rules out that result. A true flag is a capability of
  the rule as a whole, not a prediction for every time in a gap.
- In `unpromised_ns` finite endpoints are excluded. A null lower end starts at zero inclusive.
  A gap may yield a correct decision, CAN'T TELL or no report. A skipped check and an explicit
  CAN'T TELL are different. A refused rule carries the compiler's reason instead. Examples
  include same-direction period measurements (one timestamp overwritten), a start that can
  be the trigger itself, an ambiguous direction with a delayed check and an out-of-range
  maximum (`beyond_range`). Invalid syntax fails compilation.
- Respect the declared bus, the two-clock measurement guard and the 4.5-clock minimum pad
  level assumption (75 ns nominal). A short pulse may disappear. A pulse visible for only
  one sample can silence the line until RUN. For certainty, require all named edges since
  RUN, levels longer than the largest `short_ns` on either side, `while`, `when`, the
  certificate's stronger `needs` and other-line clearance. The later edge of a condition
  must be at most 8184 clocks old. Rule applicability alone is insufficient.
- A timestamp goes stale at 16384 clocks (273.07 µs nominal). In eligible comparisons the
  lower bound of 8192 clocks can still settle a long interval. The finite and unbounded
  upper endpoints already reflect this. Idle by itself produces no timeout verdict.
- Check LOST (saturates at 255) and the separate VERDICT_OVF flag. A gap can poison a
  snapshot. The stateless observer can resume on later clean events. Drain verdicts fast
  enough or use counters. Service spacing does not promise host bandwidth or payload validity.

## Reproduce the checks

```sh
cd test
python3 -m pytest -q tools/test_envelope.py
REFEREE_WORDS=112 PLAYER_WORDS=96 python3 -m pytest -q tools/test_envelope.py
```

The [tests](../../test/tools/test_envelope.py) compare the catalog with the live compiler
and use [the independent bus oracle](../../test/tools/test_contract.py) for the physical
intervals. The oracle sees the underlying crossings while the reference model sees sampled
pads. Each promised decision must match the trigger and both measured edges. Every definitive
verdict is checked, even outside the promised bands.

For each contract a second test drives pairs six clocks apart at the exact triple limit,
then separately drives a sustained six-clock spacing to cause loss. It checks LOST, both
streams' definitive verdicts and recovery after draining the queue. These are model tests
on constructed traffic. They complement the broader compiler and RTL lockstep suites.
