# Contracts: from a datasheet's timing table to a Referee program

`tools/contract.py` turns a table of timing rules into two things: a program for the Referee, and a
**certificate** that says, before anything runs, which intervals each rule is sure to judge on your bus
and which it cannot.

```bash
python3 tools/contract.py contracts/spi.yaml         # the certificate
python3 tools/contract.py contracts/spi.yaml --asm   # the program
python3 tools/contract.py contracts/spi.yaml --json  # the certificate, for another tool
```

## A contract

```yaml
name: SPI target, mode 0
bus: {ppm: 100, skew: 5ns, vil: 0.242, vih: 0.606}
lines:
  CS:  {rise: scope 5ns, fall: scope 5ns}
  SCK: {rise: scope 5ns, fall: scope 5ns}
rules:
  tCH:  {from: SCK rise, to: SCK fall, min: 250ns, while: CS low}
  tCSS: {from: CS fall, to: SCK rise, min: 250ns, while: CS low, when: [SCK fall before CS fall]}
```

**`bus`** and **`lines`** describe the wires (`spike/ISA-V1-DIFF.md`, 2.D): the clock's tolerance, the
difference between two pins' input delays, the range in which a pad switches (as a fraction of the
supply), and each line's 30%-70% rise and fall time, measured (`scope 20ns`) or from the pull-up and the
capacitance (`rc 2200 100e-12`). The first line is judge channel 0 (`ui_in[4]`), and so on; four at most.

**A rule** has `from`, `to` and one of `min` / `max`. It means:

> At every `to` edge at which the `while` levels hold and every `when` condition is true, the time from
> the last `from` edge before it to that edge must be at least `min` (at most `max`).

| Part | Meaning |
| --- | --- |
| an edge | `LINE rise`, `LINE fall` or `LINE any`, and optionally the level its time is taken at: `first`, `last`, `30`, `70`. Default: `from` at its last crossing, `to` at its first, so an interval is read at its shortest. Check the datasheet's figure |
| `while` | levels of other lines at that moment: `CS low`, or a list |
| `when` | `A before B`, `A -> B at least T` or `A -> B at most T`, between the last edges of those kinds. An edge that has not happened since RUN counts as long ago |
| `at` | look at the rule on this edge instead of on `to`: between the last `from` and the last `to` before it, and only if that `from` came before that `to`. Good for a hold time: `{from: SCK rise, to: MOSI any, at: SCK fall}` costs no event of its own. It sees the *last* change before `at`, not the first one after `from` |
| `const` (top level) | names for times, usable in `min`, `max` and `when`: `const: {BIT: 1s/115200}` |

**Every time needs a unit:** `ns`, `us`, `ms` or `s`, or a constant that has one. The unit is carried through
the expression, so `BIT*93/100`, `BIT - 125ns` and `2*BIT` are times, and `min: 250`, `skew: 5` and
`100ns + 5` are errors. (Until 21 December a bare number was silently read as clock cycles: `min: 250`
meant 4,167 ns.) `ppm`, `vil`, `vih`, ohms and farads are plain numbers. In an assembler program (`.s`) a
bare number is still a number of cycles.

## What comes out

**The program keeps no state.** Every verdict comes from one snapshot, so an event that is lost or
unclear costs its own verdicts and cannot make another one wrong. A lost event (three events closer together
than the certificate's "none is lost" time) can also turn the verdict just before it into CAN'T TELL: the
program frees its snapshot one instruction before its last `judge`. What a snapshot cannot settle is
skipped: edges of two lines too close to order, a condition that is not certain, a level so short that it
may be a spike.

**The certificate** gives, for each rule, the true intervals for which PASS or VIOLATION is *certain*:
for every edge shape, threshold, skew, clock error and sampling phase the declaration allows. Between
them the answer may be CAN'T TELL. The `needs` lines belong to the promise: how far apart the edges of a
condition must be, and how far any other line's edge must stay from the event. It starts with what a reader must
not miss: `NEVER A VIOLATION` names the rules that can confirm but never accuse on the declared bus, and `WARNING`
two rules on the same interval, under the same conditions, that no interval can meet (a minimum above a maximum). Ordinary traffic can break
them (I2C data that changes right after SCL falls costs the clock-high verdict of that bit); then the
answer is missing or CAN'T TELL, not wrong. Three kinds of rule stand out:

- **It can confirm but never accuse.** SPI's 50 ns setup time is 3 clock cycles; a shorter one cannot be
  told from two edges in an unknown order. The rule can say PASS or CAN'T TELL, or give no answer.
- **Possible, never certain.** A violation can be seen, but whether it is depends on where the edges fall
  between clock ticks.
- **Not judged**, with the reason. The chip keeps one timestamp per line and direction, so "rise to the
  next rise" (a clock period) is refused: judge the high and the low time. A `max` beyond 273 us is
  refused too, and so is a `from` that could be the very edge the rule is looked at on.

It also gives the program's speed: how close together events may come before one is lost (a lost event is
counted, and never misjudged).

`python3 tools/envelope.py contracts/spi.yaml` prints all of this for one contract: per rule, the true
intervals that are sure to get PASS or VIOLATION, the gaps where no answer is promised, the rules the chip
cannot judge and why, the program's size and its speed. The two snapshot slots allow close pairs of
events as long as every three events in a row span at least twice the slowest handler's cycles; the
rules' own conditions and the host's reading of the verdicts are checked separately. `--clock-ppm`,
`--skew-ns` and `--edge-ns` recompile the contract for a different bus, and `--split` compiles each rule
in its own pass. All 31 contracts: the [worked SPI example and table](results/envelope.md) and the
[JSON catalog](results/envelope.json).

## How it is checked

`test/tools/test_contract.py` has an oracle written from the definition above; it shares only the
contract's parser with the compiler. The traffic is made of real-valued edges with their own shapes,
thresholds, delays and clock error; the reference model sees the sampled pads. The check is strict: it
reads out of the model which two edges each verdict was about.

- **No wrong verdict** on random traffic made to provoke wrong pairs, for the contracts in
  [`contracts/`](../contracts) (SPI, UART, CAN, I2C Fast-mode and Standard-mode) and for random contracts: two to four lines,
  up to four rules with any mix of `at`, `while` and `when` (57 of them in the test file; 566 more on
  17 December: 55,810 PASS and VIOLATION verdicts, none wrong, and all 40,864 promised answers given).
- **Every certain answer arrived**, for every rule and both answers.
- **The speed promise:** no event lost at the stated rate, some lost at twice that.
- **On the RTL,** in lockstep with the model, for the same contracts.
- **Negative controls:** without flag W, the conditions or the guard bands, or with pads that switch
  outside the declared range, verdicts do go wrong and the oracle sees it.

This is testing, not proof. What is proved is the verdict on a pair of edges
([`verdict.md`](verdict.md)); that a program picks the right pair is tested here, on the reference model.

## Limits

- The tag's I2C referee (`spike/firmware/i2c_fm_referee.s`) reads an SDA change shortly before SCL falls
  as data, by a 300 ns window. The I2C contract here uses the plain definition (any SDA change while SCL
  is high is a START or a STOP).
- Rules that need more than one snapshot (bit counting, "the fourth clock") stay hand-written, and so do
  the watchdogs that fire while a line is still stuck (`tnow`).
- At most 16 bounds: one for each rule and one for each different condition (an `at` rule has one).
- A condition's own time limit must be below 136 us: of an older edge the chip knows only that it is older.

An independent review (17 December) found two ways in which a contract unlike the shipped ones got
wrong verdicts: a `from` that was the event itself, and a level taken as checked on a path that had not
checked it. Both are fixed, with tests that fail without the fix; the random contracts come from that review.

### Periods are not measured

The chip keeps one timestamp per line and per direction: the latest rise and the latest fall of each
judged line. An interval between two different edges (a rise to the next fall, a fall on one line to a
rise on another) is measured from them. An interval between two edges of the same kind on the same line
(a fall to the next fall: a clock period, a bit period, a frame period) is not: by the time the second
edge arrives, it has overwritten the first. The compiler refuses such a rule and says why in the
certificate, for example "from SCL fall to the next SCL fall: the chip keeps one timestamp per line and
direction, so the first edge is overwritten by the second (judge the high and the low time instead)".

What the widths still give. A period is a high plus a low. If a contract requires every high to be at
least H and every low at least L, a period shorter than H + L must contain a high shorter than H or a
low shorter than L, and that width gets a VIOLATION or a CAN'T TELL, never a PASS, provided the width
rules apply to those edges (a rule that holds only `when` a condition is met says nothing about the
others; a lost event or a broken `needs` line gives CAN'T TELL or no answer, never a false PASS).
Maximum widths bound a period from above the same way. A period limit inside those bounds (tighter than
H + L, or looser than the two maximums) is not checked by the chip.

Affected shipped pairs: every one whose specification limits a clock or bit period. The I2C and SMBus
clock frequency, the SENT tick and frame length, 1-Wire slots that run from one fall to the next, and the
bit cells of UART, CAN, USB low speed, DHT22, WS2812 and PS/2. In each, the chip judges the levels' widths, and the
pair's tests read the traffic with an independent decoder (sigrok's, or for SENT a receiver written in
the test).

Other ways to check a period, none of them a continuous verdict on the chip:

- **Offline**: report every edge raw and add consecutive widths on the host. Sound only for a clean,
  complete record (no lost event, no overflow, no gap), with the uncertainty of each width counted once.
- **One selected period at a time**: a program can arm one channel and time the next like edge with the
  engine's own deadline waits, giving PASS, VIOLATION or CAN'T TELL within two cycles of the limit. It
  reports through OUT only (no counters, no certificate) and is not packaged as a tool.

A native fix, a record of the previous like edge for each judged line, was designed but not built for
this chip: it would change the proved interval logic, both reference models, the instruction set and the
compiler, and the chip would have to be hardened again. The chip keeps the proven design, and this limit
is stated instead.
