# edge_ts: the edge-timestamp unit

`src/edge_ts.v` watches N input pins (N = 2 by default). For each pin it latches, every
cycle and without firmware, the timestamp of the last rising edge and of the last falling
edge, plus a sticky "toggled since clear" bit, and gives one-cycle `rise` / `fall` pulses that
an engine can wait on. It is the hardware the referee's verdicts rest on: a setup time becomes
one subtraction (clock-rise timestamp minus data's last-edge timestamp), and no edge is lost
while firmware is busy.

It is the chip's timestamp unit: `src/engine_sys.v` instantiates it on the four judge channels
(16-bit timestamps), and the Referee's snapshot (`src/snapshot.v`) captures its state. The
contract below is for the module on its own, as its tests and proof check it.

## Contract

`now` is a free-running counter that increments every cycle; cycle c is the cycle with
now == c. An external edge at real time t inside cycle c is reported in cycle c+2 (c+3 if the
first synchronizer flop goes metastable and resolves to the old level), and the timestamp is
`now` of that cycle. Hence:

| Claim | Bound |
| --- | --- |
| Latency of one edge, timestamp - t | 1 to 3 cycles |
| Error of an interval between two external edges, on one pin or across pins | at most 2 cycles (the referee's u = 2) |
| Phantom edges (reported, but no real edge) | none |
| Missed edges | none |

Preconditions and rules:
- Each pin holds each level for at least 4 cycles. Shorter pulses may be missed or merged by
  the synchronizer; nothing is claimed about them.
- Out of reset, nothing is reported until the synchronizer holds the real level (3 cycles), so
  a pin that is already high is a level, not a rising edge.
- If `clear[i]` and an edge on pin i land in the same cycle, the edge wins.
- Timestamps wrap at 2^TS_W cycles; compare them by difference.

## How it is verified

**Formal** (`formal/edge_ts.sby`, harness `formal/edge_ts_formal.sv`). The harness models the
outside world below the clock: each cycle is P ticks, a pin may change at any tick of any
cycle, and a change in the last tick before the sampling edge is metastable and may resolve
either way (a free choice every time). The harness records the true time of every change on
its own and proves, by unbounded k-induction, every row of the table above, for every sequence
of edges, phases and metastable outcomes, including across counter wrap:

- `prove`: P = 4 ticks per cycle; `prove8`: P = 8, which shows the bounds don't come from the
  phase resolution.
- `cover`: the slowest (metastable) and fastest reports, a pulse width, a cross-pin interval,
  an edge beating a clear, and a measurement across counter wrap are all reachable.
- `mutant`: falling edges stamped one cycle late. The proof must fail, and it does.

This is the first step of the verdict-soundness proof: on top of these timestamp bounds,
`formal/interval.sby` proves PASS and VIOLATION sound for every pair of edges a snapshot holds, at
16-bit timestamps, with a precondition of 4 cycles plus the capture window per level
(`docs/verdict.md`).

**Simulation** (`test/edge_ts`, cocotb). 800 edges on two pins at random picosecond times
(never aligned to the clock) are each checked against their true time. Nothing goes
metastable in simulation, so the tighter simulation bounds are checked: latency in (1, 2]
cycles (worst seen 1.999) and interval error below 1 cycle (worst seen 0.994). Further tests:
no phantom edge out of reset, latches hold between edges, and an edge beats a clear in the
same cycle.

```bash
cd test && pytest edge_ts -v
cd formal && sby -f edge_ts.sby       # prove, prove8, cover, mutant (must FAIL)
```

## Area

Generic Yosys synthesis, N = 2, TS_W = 16: about 94 cells, 74 of them flip-flops (about 37 per
pin: two 16-bit latches, three synchronizer flops, the sticky bit; plus a 2-bit warm-up
counter shared by all pins).

## Who reads the first synchronizer flop

`s1` is the only flop that samples an asynchronous pin. It has two readers, both clocked by the same edge:
`s2` (the synchronizer's second stage) and the `missed` flag, whose next value is
`(s1 ^ s2) & (s2 ^ s3)`: "two transitions in the synchronizer at once", a level that lasted a cycle or
less. Synthesis (Yosys, this module alone, not the hardened netlist) gives `s1` exactly these two loads
per pin. A focused review
(19 December, after an outside review found that an older comment said `s2` was the only reader):

- **Inside the proof's assumptions nothing changes.** The proof assumes a metastable sample settles
  within one clock cycle (16.7 ns at 60 MHz). Then `s2` and `missed` read the same settled value of
  `s1`, and `missed` is a function of samples the synchronizer itself holds. The proof also assumes each
  level lasts at least 4 cycles, and then `missed` never fires at all.
- **Outside them, the safety net can fail, and that is not covered.** `missed` exists for inputs that
  break the 4-cycle assumption: a pulse of a cycle or less. If such a pulse also leaves `s1` metastable
  past the next clock edge, `s2` and `missed` may resolve it differently. `missed` can then fire
  without need (the verdict becomes CAN'T TELL: safe), or fail to fire for a pulse that should have set
  it. In the second case the verdict rests on an input the proof excludes, and no claim is made for it.
- **Metastability exposure.** A second flop reading `s1` roughly doubles the number of flops that can
  catch a metastable `s1`, and the XOR in front of `missed` takes a fraction of a nanosecond from the
  settling time. Static timing covers that path. The resulting failure rate has not been computed (it
  needs the flops' resolution constant from the IHP cell library).
- **A second synchronizer.** When a judge channel is switched to a `uio` pin, that pin is also sampled
  by the engines' own input synchronizers (inputs 0-7). A program that reads the pin both ways may see
  the two disagree for a cycle. That is by design: WAITP on inputs 12-15 reads the judge channels'
  own synchronizer, so a program that must agree with edge_ts uses those.
- **Decision:** no change to the logic before the freeze. Moving `missed` to read `s2`/`s3`/a fourth
  stage would change when it fires, and with it the snapshot alignment, the proofs and their controls.

## Two judge channels on one pin

*Note added on 1 January 2027, after the netlist audit in [characterization.md](characterization.md).
It describes the frozen RTL as it is. Nothing in the RTL changed.*

The judge-channel mux (global config word 6) lets two channels select the same `uio` pin. Each
channel still has its own synchronizer, so the two `s1` flip-flops sample the pin independently:

- An edge far from a clock edge is stamped in the same cycle on both channels.
- An edge inside the flip-flops' capture window can resolve differently in the two. One channel then
  stamps it one cycle later than the other.
- Each stamp is still inside its channel's proved latency of 1 to 3 cycles. An interval between the
  two channels' stamps of the same edge is within the proved error of less than 2 cycles. The proof
  (`formal/edge_ts.sby`) covers the case: it samples every channel as its own pin, with its own choice
  of metastable outcome, and two channels on one pin are two pins whose edges coincide.
- `missed`, `toggled`, `rise_seen` and `fall_seen` are per channel. They can differ for a cycle in the
  same way.

In the netlist, the two copies meet in the Referee's snapshot and edge-order logic and in both engines'
input selection (71 places per pair of channels). The audit lists them.
