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

## What comes out

**The program keeps no state.** Every verdict comes from one snapshot, so an event that is lost or
unclear costs its own verdicts and cannot make a later one wrong. What a snapshot cannot settle is
skipped: edges of two lines too close to order, a condition that is not certain, a level so short that it
may be a spike.

**The certificate** gives, for each rule, the true intervals for which PASS or VIOLATION is *certain*:
for every edge shape, threshold, skew, clock error and sampling phase the declaration allows. Between
them the answer may be CAN'T TELL. The `needs` lines belong to the promise: how far apart the edges of a
condition must be, and how far any other line's edge must stay from the event. Ordinary traffic can break
them (I2C data that changes right after SCL falls costs the clock-high verdict of that bit); then the
answer is missing or CAN'T TELL, not wrong. Three kinds of rule stand out:

- **It can confirm but never accuse.** SPI's 50 ns setup time is 3 clock cycles; a shorter one cannot be
  told from two edges in an unknown order. The rule can say PASS or CAN'T TELL.
- **Possible, never certain.** A violation can be seen, but whether it is depends on where the edges fall
  between clock ticks.
- **Not judged**, with the reason. The chip keeps one timestamp per line and direction, so "rise to the
  next rise" (a clock period) is refused: judge the high and the low time. A `max` beyond 273 us is
  refused too, and so is a `from` that could be the very edge the rule is looked at on.

It also gives the program's speed: how close together events may come before one is lost (a lost event is
counted, and never misjudged).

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
