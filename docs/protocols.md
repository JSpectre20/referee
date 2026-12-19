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

**Limits:** no receiver yet. The transmitter sends no error flags, keeps no error counters and does not
resynchronize after the start bit. It reports a lost arbitration and a bit error with the same code. At 500
kbit/s the host must hand over each byte within about 20 us (one command and its reply at 3 Mbaud); a late
host is reported and the frame is cut off. Faster rates need a host that sends commands without waiting for
each reply, which is not tested.

An independent review (17 December) found that the first version could destroy another node's frame when both
started within 46 cycles of each other, and that the tests could not see it. Both are fixed.
