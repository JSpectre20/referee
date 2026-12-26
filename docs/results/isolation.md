# Can a passive Referee change the Player?

**No, provided the two runs have the same Player inputs and the same
effective global writes.** Two copies of [engine_sys](../../src/engine_sys.v)
can run different Referee programs and return opposite verdicts while the
Player issues instructions, advances its queues and drives its pins identically
on every clock. The safety result is unbounded for the 512-word Referee,
512-word Player and `STATS_MINMAX=1`.

**Host rule.** Keep global configuration and its expected CRC fixed during a
comparison, or update them with both engines halted in both runs. Even writing
the **same value** can change a pin. The `boundary` task demonstrates why.

## Run it

From the repository root with the OSS CAD Suite environment active, Bash and
Python 3 available, run

```sh
cd formal
time sby -ft isolation.sby prove memory reset cover boundary
time bash isolation_mutants.sh
```

Use [all five tasks](../../formal/isolation.sby) together. To keep the
waveforms, omit `-t` and use fresh output directories, for example
`sby isolation.sby cover boundary` from `formal/`. Inspect the VCDs under
`isolation_cover/engine_0/` and `isolation_boundary/engine_0/`.

| Task | Method | Local result |
| --- | --- | --- |
| `prove` | Two systems, k-induction, depth setting 3 | PASS, base and induction |
| `memory` | Two program memories, k-induction, depth setting 3 | PASS, base and induction |
| `reset` | Entry check, BMC depth 3 | PASS |
| `cover` | Common pulse, different reports, bound 38 | Reached at step 36 |
| `boundary` | Remove equal global acceptance, bound 5 | Reached at step 2 |

Measured wall time was 16.8 s for the five tasks together and 33.7 s for
the five sequential negative controls on a 4 GiB WSL instance. Tools were
SBY v0.69, Yosys 0.70+16 with the Slang plugin, Bitwuzla 0.9.1 and
BTOR MC 3.2.4. The depth settings for induction only determine how far the
solver searches for an inductive argument.

## What counts as passive?

The [harness](../../formal/isolation_formal.sv) checks the global words
directly. For each logical output `p = 0..14`, take the nibble at bit
`4*(p%4)` of word `2 + p/4` using integer division.

* Bits 3:2 of the nibble may never be `01` (Referee), even for a disabled
  mode. Owner `10` is the Player. Bits 1:0 select the mode, including
  push-pull and bidirectional open-drain. The proof does not validate images
  or grant meaning to reserved encodings.
* Word 7 bit 15 must be zero. This disables the separate non-PASS pulse
  driver, which could otherwise drive a pin without Referee ownership.
* Word 6, the four observation muxes, is unrestricted. A Referee can watch
  the Player through `uio_in`. The RTL's `ni` flag indicates that all four
  sources are dedicated inputs and is **not** a condition of this proof.

## Two executions

* Both systems share the clock, synchronous reset, and sampled `ui_in` and
  `uio_in` on every cycle. Input values can vary arbitrarily. Both use the
  same engine select. Player cycles share every command bit, including
  addresses, image and CRC writes, RUN, HALT, FIFO operations and clears.
  On Referee cycles the command buses can differ. Verdict pops, statistics
  operations and lost-count clears are independent throughout.
* Global configuration and expected-CRC requests share strobes, addresses
  and data. On those requests the two `all_halted` predicates must agree.
  Both may refuse. Each accepted configuration word must preserve passivity.
  The solver checks equality of the stored words and the Player's `ran` bit
  after the initial state.
* Start with equal Player images and the state relation below, equal passive
  global words and expected CRC, equal time and input stages, and no pending
  Player JUDGE. The Referee state and program need no equality or admission
  assumption. This includes any two admitted programs and allows one Referee
  to halt while the other runs.
* The separate `reset` task applies a common reset edge with no global or
  Player write. It checks entry into the relation from otherwise independent
  flops given equal Player claims and FIFO backing bytes, which have no
  reset. Equal SRAM contents are an image premise. Reset cannot establish
  equality of uninitialized storage.

### What is compared on every clock?

| Interface or state | Signals |
| --- | --- |
| Pads | All `uo_eng`, `uio_out` and `uio_oe` bits, including released pins. Bidirectional inputs are shared. Dedicated output bit 4 is zero here and used for UART elsewhere. |
| Player execution | `pc`, `st`, `chk_idx`, `start_r`, `claims`, `crc_exp_e`, `crc_got_e`, `crc_got_g`, `issue`, `wd_stall`, `status`, `out_val`, `in_sync`. Both Player `j_v` bits stay clear. |
| Datapath | `X Y DL TO SRO SRI L POLY bs_tap bs_inv Z RC T C E A FX FY OX OY EX EY` |
| Byte queues | All four bytes of each of `fin` and `fout`, including inactive slots, plus both read pointers, write pointers and occupancies |
| Memory | Write enable and, on writes, address and data. Registered SRAM address during CHECK and RUN, image read address `ra` during CHECK. |
| Shared state | `glob[0..7]`, `g_crc_exp`, `ran[1]`, `now`, `sync1/2` and edge sampler `s1/s2` |

A Referee read can change the idle Player memory read address. Comparing that
address during HALT would test the host read bus. The proof checks addresses
when the Player consumes them. Referee timestamps, sticky flags, snapshot
state, reports, statistics and verdict queues are free to differ.

### Why the memory assumption is justified

The proof uses the registered-read, write-through [formal SRAM model](../../src/pmem.v).
Only this module is compiled with `FORMAL`. Slang resolves the internal probes
without changes to RTL. Unconnected observation ports can produce elaboration
warnings. The unused word probe is removed before the driver checks and the
script ends with `check -assert`.

The two induction results compose as follows.

1. `memory` chooses any fixed 9-bit word address. If that word starts equal
   and both memories receive identical writes, it remains equal, even with
   independent reads. When both registered addresses select that word, the
   responses agree. The choice spans all 512 words.
2. `prove` uses response equality only for equal registered addresses. It
   **asserts** equality of the actual Player memory writes. It also asserts
   the relevant registered addresses match, so a diverted fetch cannot be
   hidden by the response condition.
3. At a first possible difference, the memory response depends on the initial
   image and writes through the preceding edge. All those writes already
   agree. Hence the response condition holds before checking the current
   writes. This argument connects the two jobs by hand. Running only
   `prove` leaves the memory obligation open.

## Witnesses and negative controls

**Active observation.** In a single trace both Players drive a 14-clock low
pulse on push-pull `uio[0]`. The pad reads back its driven level, with a
pull-up on release. Both Referees trigger on the rising edge of channel 0,
read the snapshot with TSGET and measure 14. One JUDGE selects the 8-tick
minimum and the other the 20-tick minimum. The verdict FIFOs go from empty
to one entry each, PASS `0x4003` and VIOLATION `0x8013`. All four engines
are running. The trace requires matched Player state and pads throughout.

This cover starts at check indices 557 (Referee) and 556 (Player). It seeds
partial CRCs, expected CRCs and the fetched words, leaving unused program
locations free. The RTL makes the final RUN decisions and executes the
programs using real memory reads without the response assumption. This is a
witness from late in admission. It skips the preceding load and CRC scan.
The induction jobs have no such program, timing or loopback constraints.

**Global write boundary.** Both Players have halted after RUN and still drive
pin 0. Only the second Referee is running. Both hosts rewrite global word 2
with its existing value `0x0009`. The first system accepts and clears
`ran[1]`. The second refuses and retains it. One edge later the configurations
still match but only the second system has output enable asserted.

**Planted faults.** The [script](../../formal/isolation_mutants.sh) copies
sources into a fresh temporary directory per fault. It requires SBY FAIL
and the specific base-case assertion below. A timeout, tool error or failed
induction attempt alone fails the script.

| Planted coupling | Failure observed |
| --- | --- |
| XOR Referee violation into Player input bit 0 | `in_sync` |
| Halt the Player during Referee checking | `player_equal` |
| Let Referee RUN history enable pin 0 | `pads_equal` |
| Block a Player image write while the Referee runs | `same_write` |
| Let the previous read address corrupt the next SRAM write | Watched word equality in `memory` |

These failures establish sensitivity of the assertions from the permitted
starting states. They do not establish serial-host reachability of every
mutant trace.

## Scope

This is a digital RTL result at the engine host interface. It excludes host
reply equality, UART scheduling, software that changes Player commands in
response to reports, different external input histories, power-up before
reset, electrical contention, metastability, physical side channels, macro
implementation, gate-level behavior and timing closure. It makes no claim
about the correctness of a verdict or whether the observed signal meets a
protocol specification.
