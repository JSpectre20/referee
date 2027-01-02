# Referee engine: ISA and timing model (v0.3, approved 28 Oct; spec diffs since are listed in §0b)

`isa.yaml` is the single source of truth: opcodes, fields, cycle costs, state, image formats.
In step 2 a generator produces from it the RTL opcode include, the assembler, the reference model,
and the instruction table below. This document explains the decisions, states the timing contract
as numbers, and keeps the **assumption ledger** (§11).

## 0. Changes since v0.2 (review of 28 Oct)

| Review item | Resolution | Where |
| --- | --- | --- |
| 1. SNAP_OVR the wrong way round | A lost trigger no longer forces INDETERMINATE: the held snapshot is still one instant. **Epoch tags** (2 bits) go with each timestamp, and JUDGE is INDETERMINATE if X and Y come from different snapshots. A saturating **LOST** counter (host-readable, host-clearable only) and a per-verdict **L** bit report the lost coverage. | §3.6, §3.7, A11 |
| 2. Target mode | `cmp imm[, hi][, o]`: C ← (SRI byte == imm; SRO with `o`, diff 35). I2C target address-match-and-ACK fragment with its cycle budget. | §5.4 |
| 3. Verdict throughput | JUDGE push mode `all / nonpass / none`; hardware **stats** for bound slots 0..3 (PASS/VIOLATION/INDETERMINATE counts, min/max m), with room for Σm and Σm². Host UART up to 3 Mbaud; bulk **drain** read. Throughput numbers corrected and worked out. | §3.7, §8 |
| 4. Two-engine image format | **Global config** (output-pin owner + mode, channel mux) plus **per-engine images** (program, bounds, claimed-pin mask), each with its own CRC. RUN refuses if an engine claims a pin it doesn't own, so two engines can never drive one pin. | §7 |
| 5. Wider `p` | 4 bits: uio[0..7] and uo_out[0,1,2,3,5,6,7]. **uo_out[4] is excluded:** it is the host UART TX. | §2, §4 |
| 6. TSGET `last` | `e` is 2 bits: rise / fall / last. §5.3 rewritten: one TSGET + one JUDGE per SCL rise. | §3.6, §5.3 |
| 7. Smaller items | Long WAITDs split by the assembler; 16-bit timestamp range in the ledger; HALT releases open-drain pins; the UART TX keeps its byte on a CTS timeout; proof plan as lemma + combinational theorem; RC has no nesting; one snapshot + trigger per engine. | §3.4, §5.1, §9, §11 |
| **Found while revising** | **Ordering gap:** a snapshot taken in the trigger's own report cycle can miss an edge that truly came *before* the trigger. Per-edge report latency varies by up to 1 + 2/K cycles, so a near-simultaneous earlier edge can be latched one cycle later, and JUDGE could then say a false PASS. The merged verdict proof only judges cross intervals once the earlier edge "has been reported", which is a harness condition, not hardware. **Fix:** take the snapshot one cycle after the trigger's report, and flag edges latched in that two-cycle window as order-ambiguous (**ORD**, forcing INDETERMINATE). | §3.6, A16 |

## 0b. Spec diffs after approval (in the engine-v0 PR)

| Diff | Why |
| --- | --- |
| ORD window is cycles **r - 1, r, r + 1** (was r, r + 1) | Review of v0.3: report latencies differ by < 2 cycles in *either* direction, so an edge latched at r - 1 may truly come after the trigger. Edges latched at r - 2 or earlier are certainly before it; taking the snapshot at r + 1 already guarantees no earlier edge is missed. |
| §5.4 budget ≤ 11 cycles (183 ns) | 2 + 1/K (visibility) + 1 (`waitp` ends) + 6 instructions + 1 (pad) ≈ 10.25 cycles |
| Opcodes 0x18..0x1B reserved for the v1 bitstream unit | LFSR CRC/parity tapping SHO/SHI bits, bit stuffing, NRZI (ledger A18) |
| **1. Snapshot timing (accepted 28 Oct).** The snapshot is loaded at the **end of cycle r + 2** from the edge_ts registers. In cycle r + 2 those registers hold exactly the **edge_ts state as of the end of cycle r + 1**, so the content is what §3.6 specifies; an edge reported in r + 2 is not in it. **S is visible from r + 3**, one cycle later than v0.3 implied. §5.3's cycle budget is +1 | Loading from the registers (not from edge_ts's next-state logic) keeps the capture path short and the snapshot a plain register copy. Formal: `formal/engine.sby` (`snap`) |
| **ORD excludes the trigger edge itself** (found while writing the CP2 proofs) | The trigger edge is reported in cycle r by definition, so the r - 1..r + 1 rule flagged it ORD, and every judgment that uses it (e.g. `tsget Y, 1, rise` in §5.3) was INDETERMINATE: the referee could never say PASS. Its order relative to the trigger is known (it *is* the trigger), so its own report in r is excluded. All other edges keep the full window. Found by the snapshot lemma; the lockstep couldn't see it because the model followed the same rule. New lockstep test runs §5.3 and needs all three verdicts |
| **Lost triggers: while S *or a capture is pending*** (r .. r + 2) | Follows from diff 1: S is not yet 1 in r + 1 and r + 2. The same trigger edge can't repeat that fast (A1), so this only matters for a TRIG to another channel |
| **2. RUN start state:** pc = 0; X, Y, SRO, SRI, RC = 0 (diff 35; the Player's L, POLY, tap and inv too, so Z = 1); flags 0; **DL = TO = NOW of the first issue cycle**; snapshot, epoch, trigger and `valid` cleared (TSGET before any snapshot returns 0 with F = 1); sticky bits and CRC_FAIL cleared. LOST and stats are **not** cleared (host only); FIFO contents are kept | A defined start state for the proofs and the model. DL = TO = NOW makes a leading `waitd`/`tmo` relative to the first instruction |
| **3. RUN clears edge_ts `missed`** (through its `clear` input, which also clears `toggled`) | A `missed` from before the run must not poison the first verdicts |
| **4. Stricter pin-claim check:** a claimed pin must be owned by the engine **and in a driving mode**; uo_out pins must be push-pull | An owned pin in input mode would accept SET/SHO and drive nothing |
| **5. A stats clear also zeroes min/max** (they read 0 until the next valid judgment) | One clear = a fresh slot |
| **6. Host clears win** over a same-cycle hardware set (status read-and-clear, LOST clear) | The alternative loses the clear silently; a set in the same cycle is seen again on the next event |
| **7. RUN check timing:** strobe in cycle c, check in cycles c + 1 .. c + 105, first issue at c + 106 (= C_START) | 8 + 97 words, one per cycle |
| **8. `isa.yaml` gained `enums`, `flags_kw`, `aliases`** | Structured, non-semantic: the generator needs them |
| **9. Generated Verilog constants are spliced between markers in `src/engine.v`**, not `` `include ``d | Unsure whether the Tiny Tapeout LibreLane flow resolves include paths |
| **10. Host fast-baud command:** implemented in CP3 (`42 hi lo 00`, bit period in cycles, ≥ 6, applied after the reply has been sent) | `uart_tx` / `uart_rx` now take the bit period as a runtime input; the chip tests load images at clock / 20 (2 Mbaud at 40 MHz) |
| **11. Host port v2 as built (CP3)**: `r` (read word) takes the byte select in C and addr `0x80` = the CRC the last RUN check computed; `s` (stats read) takes the byte select in C; `L` takes its clear flag in B; `Q` B = 0 engine status `{running, S, CRC_FAIL, PIN_FAULT, IN_UNDERRUN, VERDICT_OVF, OUT_OVF, NI}` (read-and-clear), B = 1 port status `{overrun}`; the drain reply is `ACK, n, n × {hi, lo}`; RUN's reply waits for the image check | The §7 table left byte selects and reply layouts open; the 2-byte reply format needs them for 16-bit values. Documented in `src/host_port.v` and `docs/info.md` |
| **12. One clock, named in one place.** `info.yaml` clock_hz (**60 MHz since 29 Oct**: STA closes at the slow corner, `docs/timing-probes.md`; 40 MHz before), `src/config.json` CLOCK_PERIOD (16.6 ns: within 1% of the period, never looser), the power-up UART divisor (`CLKS_PER_BIT` 521 = round(60 MHz / 115200)) and `docs/info.md` change together; `test/test.py` (`power_up_baud_matches_clock`) checks divisor = round(clock_hz / 115200), that the testbench clock is info.yaml's and that CLOCK_PERIOD matches. Firmware is clock-independent (no `.clock_hz`; `BIT` = `1s/115200`): `tools/referee_host.py` assembles it for info.yaml's clock | The demo board sets the project clock from info.yaml; a divisor built for another clock would make "115200 at power-up" 76,800 or 172,800 baud and nothing could talk to the chip. Bounds and time literals must be converted at the clock the chip runs (A9) |
| **13. JUDGE is two pipeline cycles, still one issue slot** (pre-CP4 timing work, 28 Oct). Cycle 1 (the issue cycle) latches m = Y - X, the tags and bound b's two words. Cycle 2 (the next cycle, whatever issues in it) computes the verdict and does all of the JUDGE's effects together: the push and its FIFO-full check (against the level at the start of cycle 2), VERDICT_OVF, the stats update, and the L bit's report and clear of lost_since. A JUDGE in every cycle works | The verdict compare, FIFO write and stats increment after fetch + decode + the bounds mux were the slowest path on the chip (-6.8 ns at the slow corner at 60 MHz). JUDGE writes no register or flag the program reads, so firmware can't tell; the host sees each verdict one cycle later, and a trigger lost in the issue cycle is now reported in that JUDGE's L bit rather than the next one's. Formal: engine properties 8 and 11 (stated from the issue-cycle fields); lockstep `lockstep_back_to_back_judges` |
| **14. The RUN start is registered; C_START stays 106.** The pass / fail decision is computed in the check's second-to-last cycle (the last word is the claimed-pin mask, a plain register, and everything the check reads is constant during it) and held in a flip-flop; the last cycle's RUN start, which clears ~700 registers, comes from that flip-flop | The start used to come from the read mux, a CRC update and a 16-bit compare, then fan out to every engine register: the second slowest path group. Nothing outside the engine changes. Formal: property 7b (start_r equals the last-cycle check) |
| **15. Separate fetch and readback muxes; four pc copies** (no ISA change). Fetch always reads `prog[pc]`; the RUN check and host readback read the program through their own 64:1 mux. (From 28 Oct to 13 Nov 2026 the two shared one mux, selected by `running`; in the first 8x4 hardening run that select, the `running` flop through six buffers, was the only path group that missed 60 MHz at the slow corner, by 0.41 ns.) Four copies of pc each address one quarter of the program; synthesis keeps them (one `(* keep *)` process each) and formal asserts they always equal pc. **Corrected 3 December:** the copies were kept but drove nothing, because Yosys's memory pass rebuilt one address register for all banks; since then the ports use explicit muxes, with two copies of pc[3:0] per bank and a separate bank select for the next pc, and `test/tools/test_fanout.py` checks the loads (docs/rtl-v1-plan.md, "Timing fix") | The second mux costs about 13,000 um2 per engine, which is small at 33% of 8x4. One pc bit drove ~100 mux inputs through 9 small buffers (4.8 ns at the slow corner): hence the copies. Readback is only possible while halted (the host port NAKs it otherwise) |
| **16. No pin is driven before the first RUN since reset** (user, 29 Oct). Until a RUN check has passed, every uio pin is high-impedance and the engine's uo_out bits are 0 (uo_out[4] is the host TX), whatever the global config says; a refused RUN changes nothing. From the first RUN start on, the config's ownership and modes apply, and a halted engine keeps its push-pull levels (3.1) | The host writes the global config while loading, before any image has been checked: a pin must not start driving a bus because the config names an owner. Before this, a push-pull pin drove its stale value as soon as its config word was written. Formal: engine_sys `!ran` property (fails without the gate); chip test `no_pin_driven_before_first_run` |
| **17. Two engines; what the Player does with the referee instructions** (two-engine step, 17 Nov). Engine 0, the **Referee**, is the one-engine chip's engine unchanged (64 words, all referee hardware). Engine 1, the **Player**, is the same RTL module with `REFEREE = 0`: no snapshot or trigger, no verdict block, no bounds table, no stats, no VERDICT FIFO, no LOST; of edge_ts it sees only the four channels' synchronized levels (inputs 12..15). Its referee instructions behave as on a Referee whose trigger never fires and whose verdicts go nowhere: **TRIG** no effect; **REL** no effect; **TSGET r** writes r ← 0 (as before any snapshot: F 1, O 0, epoch 0, diff 2); **JUDGE** no effect at all (no push, no stats, VERDICT_OVF stays 0, no L); **WAITS** can only end by its timeout (T ← 1, at the same cycle a Referee WAITS without a snapshot would); **S is always 0** (`js` never taken, `jns` always). Status: S and VERDICT_OVF read 0. The assembler reports these instructions in a Player program but accepts them | One rule ("a Referee without a trigger") instead of five special cases, and every effect is one the Referee already has: the Player needs no new RTL path, and a program that runs on both engines does the same thing on both until it takes a snapshot. A fault bit for "referee instruction on the Player" would cost hardware for a mistake the assembler can report. WAITS as a pure timeout wait is even useful. Formal: engine property 13 (Player configuration); lockstep `lockstep_player_alongside_referee`; chip test `player_referee_instructions` |
| **18. The Player's 96 words with the 6-bit address field.** The Player's pc is 7 bits; straight-line code runs 63 → 64 → ... → 95 → **0** (pc + 1 wraps after the last word, as the Referee's wraps after 63). JMP / BR / LOOP targets stay 6 bits (0..63): words 64..95 can be reached **only by falling through from word 63**, and code there can jump back below 64. The assembler rejects a target ≥ 64 with that reason. The fetch path is the Referee's, generalized: one pc copy per 16-word bank (6 for the Player, each its own `(* keep *)` process, 7 x 7 pc flip-flops in the netlist), the bank picked by pc[6:4] | Of the three options (paged targets, only 64 reachable until v1, fall-through), fall-through keeps v1 simplest: v1 widens `a` to 7 bits and nothing else changes, and every Player program written today keeps its meaning (a superset, no paging to undo). It also puts the full 96-word fetch mux in the hardened netlist now, so timing and area are measured on the real structure, not on a 64-word subset. Formal: property 12 (copies = pc, pc < 96), covers for pc = 64 and the 95 → 0 wrap |
| **19. Image format and host commands for two engines.** The **Player's image is 97 words: program 0..95 + the claimed-pin mask at 96** (no bounds). So both images are 97 words, both RUN checks take 8 + 97 = 105 cycles and C_START is 106 for both, and the claimed-pin mask is at address 96 in both. Host commands (`e` = engine): `W` e in A[7], addr 0..96; `r` sel 0 global / **1 + e** engine e, addr 0x80 = that engine's last computed image CRC, global addr **0x80 + e** = the global CRC engine e's last check computed; `C` sel 0 global / 1 + e; `R`, `P`, `p`, `Q` take e = 0 or 1; **`D`, `S`, `s`, `Z`, `L` take only e = 0** (the Player has no verdicts, stats or LOST). The global config (`G`, `C` 0, `r` 0) needs **both** engines halted; an engine's image, expected CRC and readback need only **that** engine halted, so the Player can be reloaded and re-run while the Referee keeps judging. Global word 1 now says engine count 2 (format version stays 3: the Referee's image and the global layout are unchanged) | Bounds in the Player image would only hold unused words, and 96 + 32 + 1 = 129 words would not fit the `W` packet's 7-bit image address. Equal image lengths keep one RUN-check timing and one host address range for both engines. (`spike/ISA-V1-DIFF.md` section 5 draft gave the Player 16 bounds too; this supersedes that for v0.3.) Chip tests `pin_ownership_two_engines`, `rejects_bad_commands`; `tools/referee_host.py` `load_system_packets`, `load_engine_packets`, `load2` |
| **20. Per-engine "ran", and only the Referee's RUN clears edge_ts `missed`.** Diff 16 per engine: a pin owned by engine e is driven only once e has had a RUN start since reset; the other engine's RUN doesn't start it. edge_ts is shared, and diff 3 applies to the Referee's RUN only: the Player's RUN leaves `missed` alone | A Player RUN that cleared `missed` while the Referee runs would erase the flag of a missed edge the Referee has not yet snapshotted: a verdict on that timestamp could then be a false PASS. Formal: engine_sys properties (`et_clear_missed == run_start0`, per-engine `ran`); lockstep (the Player is re-run under a running Referee) |
| **21. Host actions take effect one cycle after the packet** (18 Nov). The host port decodes, checks and answers a packet in the cycle its 4th byte arrives; its actions (global / engine word writes, expected-CRC writes, RUN, halt, IN push, OUT pop, stats latch and clear) reach engine_sys **one cycle later**, from a pipeline register holding the strobe, its engine, address and data. Reads, and the read-and-clear commands ('Q' status, 'L' LOST), stay in the packet cycle (diff 6 unchanged). A RUN's reply now waits from one cycle after the strobe; RUN-check timing counted from the RUN strobe (diff 7: check in c + 1 .. c + 105, first issue at c + 106) is unchanged | The first two-engine hardening run (44150852691) missed the slow corner by 1.77 ns on 493 paths, all from the host port's command byte: the decode that decides ACK / NAK (which engine, whether it is halted, whether its FIFO is full) and the fan-out of every strobe to about 500 flip-flops in the same cycle. Splitting them costs about 37 flip-flops. Packets are at least 40 cycles apart, so the host cannot tell. The reference model and the lockstep work at the engine_sys boundary, which this does not change |
| **22. The readback / RUN-check address is registered, with one kept copy per 16-word bank** (18 Nov). The address of the image word that the RUN check and host readback read is a register loaded with the NEXT cycle's address (RUN accepted: the first check word; during the check: the next one; otherwise the host's read address), and each 16-word bank of the program is read through its own kept copy of the low 4 bits, as the fetch port's pc copies. (Until 3 December only the register had an effect; the copies drove nothing, as in diff 15.) The check's schedule is unchanged (check in c + 1 .. c + 105, first issue at c + 106), and so is the host's read reply: the address is packet byte B, which arrives at least a UART byte time before the packet completes | The second two-engine hardening run (44226517009) missed the slow corner by 0.19 ns on one path: the host read address fanned out through about 4.5 ns of buffers into the 96-word readback mux and on through the CRC update. The 96-word Referee would make it worse. Formal 12b: the copies equal the register, and during the check the register is exactly the word the check means to read |
| **23. Every NAK's data byte is the command byte** (18 Nov). A NAK reply is always `15 CMD`, for every command and every reason (out-of-range address, engine not halted, empty OUT, full IN, no such engine, a Referee-only command for e = 1, a RUN whose check failed). The DATA of each command in `src/host_port.v` is the data of its ACK. The unknown-command NAK already returned CMD; that rule now covers every NAK | Before, a NAK'd command still returned its normal data byte: a refused `r` (e.g. sel 3, or an address out of range) returned the addressed image word, a refused RUN its op. For a word nothing has written that is stale flip-flop contents in silicon (a refused command leaking storage) and X in simulation: `rejects_bad_commands` run on its own, from a fresh reset, put an X byte on the host TX. The full suite hid it because earlier tests had loaded word 0; the first two-engine gate-level run (hardening 44309280727), where image flip-flops start at X, found it. CMD rather than 0: it keeps the existing unknown-command reply unchanged, costs one 8-bit mux, and tells a host which packet was refused. Chip tests: every NAK in every test is checked (`Host.transact`), `rejects_bad_commands` reads refused addresses of a fresh image, and every chip test passes when run on its own |
| **24. Image format 5, 8-bit image addresses, engine sizes as parameters** (2 Dec, RTL v1 slice 1; `docs/rtl-v1-plan.md`). Both engines' images take ISA v1's format 5 (`spike/ISA-V1-DIFF.md` section 5): program (P words), 16 bounds x 2 words, the claimed-pin mask at **P + 32**, 6 configuration words (TWIN 0..3 at P + 33..36, SHORT at P + 37..38): **P + 39 words** (151 for the 112-word Referee, 135 for the 96-word Player). The Referee keeps 12 bits of each configuration word (bits 15:12 read 0; the RTL does not use them until ISA v1's W and F); the Player keeps only its program and the mask, so its bound and configuration words read 0 and its image passes the RUN check only with 0 there. RUN(e) checks 8 + P + 39 words (159 / 143 cycles), first issue at c + 8 + P + 40. Global word 1 says format 5. Host: **`W` (0x57) writes the Referee's image and `w` (0x77) the Player's, with the 8-bit address in A**; an engine's computed CRC is read at `r` 1 + e **0xFF** (0x80 is an image word now; the global CRC stays at `r` 0 0x80 + e). The program sizes (REFEREE_WORDS default 112, PLAYER_WORDS default 96) and STATS_MINMAX (default 1; 0 = counts only, min / max read 0) are parameters of the top module; isa.yaml's `engines.kinds` holds the defaults. The address field `a` is still 6 bits: words 64.. of both engines run by falling through from 63 | The Referee grows to 112 (or 128) words (owner, 18 Nov evening / 2 Dec): a 7-bit image address overflows at 96+ words (BND_END = P + 32 >= 128 pruned the bounds and claims in synthesis), and the `W` packet's A[7] can no longer carry the engine. Format 5 now, before ISA v1's TWIN / SHORT exist, so the image layout, the RUN check and the host protocol change once. Sizes as parameters so the three hardening variants of `docs/fallback.md` differ only in parameters. Tests: chip `load_readback_and_run_check`, `rejects_bad_commands`, `variant_parameters_match_the_tools`; engine lockstep at 112 / 96, 128 / 96, 112 / 80 without min / max, 64 / 128; formal/engine.sby properties 6, 6b, 7, 12b at 8 bits |
| **25. ISA v1 encodings: the decode cutover** (2 Dec, RTL v1 slice 2; `docs/rtl-v1-plan.md`). `isa.yaml`'s fields, enums, aliases, reserved opcodes and instructions are ISA v1.0's (`spike/isa_v1.yaml`; the generated table below). Built: C1, the 7-bit address `a` [6:0] (every word of an engine is a target; a taken jump to a target at or above the engine's size halts the engine with the sticky PC_FAULT and the assembler refuses it: `spike/ISA-V1-DIFF.md` section 7, post-tag diff 3, owner 2 Dec; in slice 2 it set pc to 0, see diff 26) and the 4-bit condition `c` [10:7] (Z, U, A, W read 0 until their slices, so their negations are always taken); E1, `trig <mask>, rise | fall | any` (the assembler takes only CH0..CH3 joined by `|`): any armed edge triggers, and every armed edge reported in the trigger cycle is a trigger edge (none of them is ORD). Until their slices the other v1 items keep v0.3 behaviour: CRCP, BSC, TSTS, RESYNC, DESYNC, TRIGQ execute as NOP; SHO / SHI ignore `sm`, CMP / PUSH ignore `o` (one SR); JUDGE push mode 3 does not push and updates the stats; TSGET e = 3 reads the fall; bounds keep {n_lo, inexact, is_max}; one snapshot, LOST as before. The lockstep model (`tools/refmodel.py`) is now `spike/model_v1.py` wrapped for two engines with one switch per later slice. (RESYNC, DESYNC, the queue and LOST: diff 26.) |
| **26. The snapshot queue and poison (ISA v1 Q, P), tag reset and epoch reuse, PC_FAULT** (5 Dec, RTL v1 slice 3; `docs/rtl-v1-plan.md`). **Queue, depth 2** (`src/snapshot.v`): a trigger is accepted whenever no capture is in its r + 1 cycle (an armed edge reported one cycle after an accepted trigger is inside that snapshot, ORD); its capture in r + 2 goes into the queue if a slot is free after that cycle's REL, else it is **lost** (LOST counts those, and only those). The head is the snapshot TSGET reads; REL pops it (the second entry becomes the head unchanged); a REL that empties the queue leaves the popped head readable (S = 0) until the next capture replaces it (ISA-V1-DIFF 2.P, review 9 F6). Epochs are consecutive per capture; the head's epoch is TSGET's tag. **Poison:** set by RUN, by DESYNC (0x1E), and when a snapshot with a lost capture before it becomes the head (after that cycle's instruction); RESYNC (0x1D) clears it only while S and a TSGET of the head since the last REL and since the head last changed. A JUDGE issued while poisoned is INDETERMINATE, and **header bit 10 is the poison** (it was L, a trigger lost since the last JUDGE; `lost_since` is gone). (Until slice 10 a poisoned JUDGE counted as INDETERMINATE in its stats slot; since slice 10 it counts in the poisoned counter only: diff 33.) **Tags:** X and Y reset to F = 1 at reset and RUN (review 9 F2: a register never loaded since RUN is CAN'T TELL); a capture that takes epoch e sets F = 1 on a tag of epoch e (review 9 F7, P-E1; a TSGET in the same cycle loads the head's epoch, never e). **PC_FAULT (post-tag diff 3, owner 2 Dec):** a taken JMP / BR / LOOP whose target is at or above the engine's size halts as HALT does (pc stays on the jump, LOOP does not count, open-drain pins released) and sets the sticky PC_FAULT, engine status bit 8: the host reads and clears it with **'Q' e 2** (`{PC_FAULT, 0000000}`; the 'Q' e 0 byte is full and its clear leaves PC_FAULT set); a RUN clears it too | The queue is the owner's section-3 mechanism (18 Nov); poison is what makes a lost event harmless (no verdict about the wrong pair of edges); F2 / F7 close review 9's tag holes; a bad image must fail loudly, never restart silently at word 0. Formal: engine.sby `snap` (per-entry capture lemma, queue constancy, LOST, gap poisons exactly at the head, RESYNC needs S and the read mark, the released head), `prove` (P-E1 with a ghost capture index, PC_FAULT 1b, JUDGE invalid / bit 10 with the poison), verdict.sby `prove4` on every queue entry; lockstep with poison, the tags and status bit 8 compared every cycle; chip test `pc_fault_halts_and_the_host_reads_it` |
| **27. Guard band and the flag JUDGE (ISA v1 D, J)** (6 Dec, RTL v1 slice 4; `docs/rtl-v1-plan.md`). **D:** bound word 2 is {n_lo[3:0], 0, is_max, width[9:0]}, n_lo signed (20 bits, 1/16 cycle); PASS tests against n_lo + width, VIOLATION against n_lo (`src/verdict.v`; v0.3's `inexact` is width = 1). The assembler takes `.bound b, min|max, t[, g_minus[, g_plus]]` and refuses a width over 1023. **J:** `judge b, flag` (push mode 3) pushes nothing and counts nothing; its cycle 2 (the cycle after issue) writes C <- PASS and A <- CAN'T TELL at its end, after the instruction issued in that cycle (the JUDGE's write wins), so the first instruction that may branch on them is the second after the JUDGE; the poison is not applied to it. Flag A (BR codes 12 / 13, `ja` / `jna`) is 0 at reset and RUN; TSTS (slice 5) writes it too. |
| **28. Snapshot tests and the second trigger term (ISA v1 E2, K)** (6 Dec, RTL v1 slice 5; `docs/rtl-v1-plan.md`). **E2:** each queue entry also keeps every channel's level as latched at the end of r + 1 (edge_ts's s3 in the capture cycle), the trigger edges reported in r and the edges armed in r (both terms), copied with the entry (`src/snapshot.v`, 20 bits per entry). `tsts ch, w` writes C and A in its issue cycle from the head (the released head after a REL that emptied the queue): level: C <- the level, A <- an edge of ch is ORD, ch is missed, or ch is a trigger edge among several; trise / tfall (w = 3 as tfall): C <- that edge is a trigger edge, A <- several trigger edges or an armed edge is ORD; no valid snapshot (always on the Player): C <- 0, A <- 1. TSTS is a read of the head for RESYNC's mark. A flag JUDGE's cycle 2 in the same cycle wins. **K:** `trigq tm, e, ch, lv` arms a second term (9 flip-flops) that triggers only while channel ch's synchronized level (s2, as WAITP sees it) is lv in the edge's report cycle; TRIG and RUN clear it; the Player has no trigger (TRIGQ does nothing). |
| **29. Idle-safe judging (ISA v1 M)** (6 Dec, RTL v1 slice 6; `docs/rtl-v1-plan.md` "Slice 6 as built"). Each timestamp register keeps SEEN (an edge since RUN) and each tag OLD-OK / YOUNG; one end old (OLD-OK, SEEN, untainted) and the other young (YOUNG, SEEN, untainted), one capture, neither ORD: m = +-8,192, one-sided (a flag JUDGE's pre-RUN old end: +-64); otherwise the SEEN rule flags every end not SEEN. YOUNG is computed for all eight timestamps in parallel from the snapshot head and the instruction only selects one (D-019, same function, same cycle) | An edge older than the 16-bit timestamp span (273 us at 60 MHz) must never be read as a short interval. Formal: engine.sby `prove` states the answer from the tags in both directions (the converse added after review 11, V1); `formal/m_formal.sv` proves the tick-level rule (on a copy of the rule); lockstep `lockstep_m_old_young_and_pre_run` |
| **30. Short-level taint (ISA v1 F)** (8 Dec, RTL v1 slice 7; "Slice 7 as built"). A timestamp next to a level of SHORT[ch] cycles or less (image words P + 37..38) is tainted: TS (its short bit), or TO (its level still open) and AGE[ch] <= SHORT[ch]; a tainted end is flagged (FX / FY, CAN'T TELL) | A runt or a spike can be seen at one threshold and not another. Formal: the taint equals the spec's hardware form; lockstep compares the taint state every cycle |
| **31. Close-edge windows (ISA v1 W)** (8 Dec, RTL v1 slice 8; "Slice 8 as built"). Flag W: the snapshot's trigger edge came within TWIN cycles (image words P + 33..36) of another line's edge, so the program skips the event instead of guessing the order; BR conditions W / !W | Slow edges can swap their order at the spec's levels. Lockstep compares W every cycle; directed tests from the spec's rule |
| **32. `tnow` and the NOW path (ISA v1 T, N1)** (8 Dec, RTL v1 slice 9; "Slice 9 as built"). `tnow r` (TSGET e = 3) loads NOW into X or Y with a NOW tag; a JUDGE with Y = NOW answers only on the long side, and only while X is still its channel's latest edge (OPEN), not missed, SEEN, untainted, of Y's epoch and Y's NOW tag valid (N1); otherwise CAN'T TELL with FX | A max bound on a level that has not ended (a CS or SCL held too long). Formal: the NOW answer is one-sided, never a max PASS or a min VIOLATION, and (review 11, V2) answers only under every listed condition; the tick-level theorem T3 is tested in the model and the lockstep (on the RTL, proved since 15 December: `interval.sby` layer 8 and `path`) |
| **33. Stats for every bound, and the G pin (ISA v1 stats, G)** (9 Dec, RTL v1 slice 10; "Slice 10 as built"). Count-only PASS / VIOLATION / CAN'T TELL / poisoned counters (16 bits, saturating) for all 16 bounds (min / max stay on bounds 0..3); a poisoned JUDGE counts as poisoned only. Host: `S` / `Z` slot 0..15, `s` idx 0..5 (5 = poisoned; review 11 H1: the host port refused slots above 3 and idx 5 until 9 Dec). G: global word 7 = {enable, viol_only, length - 1, pin}; every reporting non-PASS JUDGE (or VIOLATION only) drives the pin high for `length` cycles from the cycle after the verdict | Slice 10 is a must-have (5 Dec). Chip test `stats_slot15_through_the_host`; lockstep compares the 6-word shadow; formal property on host clears of any slot (harness slot 4 bits since review 11, V3) |
| **34. 512-word programs: SRAM step 2 (`spike/ISA-V1-DIFF.md` section 7, post-tag diff 4; owner's design B with fixes, D-032)** (11 Dec). Each engine's program is its 512x16 SRAM (step 1), now all of it: the default sizes are **512 / 512** (variants 112 / 96, 112 / 80, 128 / 96 stay supported). **pc** 9 bits (narrower in a smaller engine); pc + 1 runs across the 128-word pages and wraps to 0 after the last word. **JMP a, LOOP a:** `a` = bits 8:0, an absolute address (bits 8:7 were 0 in every older encoding, so old programs keep their meaning). **BR c, pa:** target = {pc[8:7] of the BR's own address, pa} (bits 6:0; the condition keeps 10:7): a word of the BR's own page. The **assembler** turns a BR to another page into `br !c, skip; jmp target; skip:`: its not-taken path still costs **1 cycle**, its **taken path 2 cycles (not 1)**; if that pair would straddle a page edge (the BR in a page's last two words) it inserts NOPs before it (1 cycle each when execution falls into them); it repeats the layout until nothing changes (a fixpoint: exact first, then monotone, bounded), reports every inserted jump and padding with its address and cycle cost (`--listing`), and **refuses** a program in which an insertion lands inside an `.exact` ... `.endexact` block. **PC_FAULT** (diff 26) is unchanged in meaning; it **can't fire in a 512-word engine** (every 9-bit target is a word), so its tests run at the 112 / 96 sizes. **Image format 6:** format 5 with P up to 512 (P + 39 <= 551 words), a **10-bit image address**; global word 1 says 6. The **RUN check** reads 8 + P + 39 words: **559 cycles at 512 (~9.3 us at 60 MHz)**, first issue 560 cycles after the strobe (chk_idx and the read address are 10 bits). **Host:** new command **'H' 0x48** `48 e op bank` ('B' 0x42 stays the baud rate): op 0 reads engine e's bank, op 1 sets it (0..3, NAK above 3), ACK data = the bank; the bank is the top 2 bits of engine e's image address for the following `57` / `77` / `72` of that engine. Reset sets both banks to 0; **RUN, HALT and PC_FAULT do not change them** (host addressing state, not engine state; 'H' is accepted while the engine runs). An engine's computed CRC moves from 'r' address 0xFF to image address **1023** (bank 3, 0xFF), since 0xFF in bank 0 is now a program word. | A 512-word program needs a 9-bit address; JMP / LOOP have free bits 8:7, BR does not (its 4-bit condition is in 10:7), so BR became page-relative instead of adding a `far` prefix and a page register (design A: more state, more proof work, a cycle on every far jump). The 2-cycle taken path of an inserted jump is a timing change the programmer must see, hence the report and `.exact`. Checked: assembler unit tests (`test/tools/test_pages.py`), lockstep at 512 / 512 and the old sizes (`lockstep_pages_512`), chip test `bank_command_and_pages`, formal (engine.sby: the next pc written from the spec, PC_FAULT, covers of a BR in page 1+ and a LOOP across pages). |
| **35. Two shift registers, and the Player's CRC / parity unit (ISA v1 A, C2)** (15 Dec, RTL v1 slice 11; "Slice 11 as built"). **A, both engines:** SRO (SHO shifts it out, refilling with 1; PULL and LDSR load it) and SRI (SHI shifts it in), both 0 at RUN; CMP and PUSH read SRI, or SRO with `o`. **C2, Player only:** L, POLY, the tap and inv, 0 at RUN; a data bit of the tapped stream steps L in the SHO / SHI's issue cycle; `sho p, crc` drives L[15] ^ inv on the pad at t + 1 and shifts L (0 in), whatever the tap; CRCP, BSC write at the end of their cycle. Flag Z = (L == 0) is a flip-flop written with L, so a BR in the next cycle reads it. Every instruction still takes 1 cycle. **Referee:** CRCP and BSC are NOPs, `sho p, crc` sends data, Z reads 0. **Not built, C3:** sm = 2 and 3 act as data, BSC's `st` is ignored, U reads 0 | A program that used one shared SR changes: a byte from PULL or LDSR is compared or pushed with `o`. Ported: `i2c_controller.s`, `spi_cpha0.s`, `spi_cpha1.s` (and their host protocol: one plain byte each way, no spreading). Formal: which register each instruction writes and reads, L's one-bit step, Z == (L == 0). Lockstep: CRC against a polynomial division |
| **36. A new global config releases the pins (`spike/ISA-V1-DIFF.md` section 7, post-tag diff 5; owner, 19 Dec)** (19 Dec). An accepted global-config write (both engines halted) clears both engines' `ran`, so no engine pin is driven until its engine's next RUN check passes on the new config (`uo_out` pins read 0). Diff 20 said "only a reset clears it": a config written after a RUN then drove a reassigned pin before any check (an outside review found it). A refused write changes nothing; HALT alone keeps push-pull levels. Formal: `engine.sby` asserts every engine pin released in the cycle after an accepted write. | Agreed |
| **37. A passed RUN check releases the open-drain pins (`spike/ISA-V1-DIFF.md` section 7, post-tag diff 6; owner, 19 Dec)**. At RUN start every open-drain pin's output value in that engine is set to 1, as HALT does: a pin left low as push-pull before a config change cannot hold a line low once the new program runs (a review of diff 36 found it). Nothing changes with the config unchanged; push-pull pins keep their levels. Formal: `engine.sby` property 10b. | Agreed |
| **38. The host reads the `missed` flags (`spike/ISA-V1-DIFF.md` section 7, post-tag diff 7; owner, 21 Dec)**. `51 00 03 00` answers {0000, missed[3:0]}, bit i = judge channel i: the channel saw a pulse one sample long, and every verdict that needs it is CAN'T TELL (or a `when` / `while` rule stays silent) until the Referee's next RUN. A pure read: it clears neither the flags, nor the port's overrun, nor any engine status. HALT, the Player's RUN and a refused RUN keep the flags; a miss in the very cycle of the RUN's clear stays set. NAK for the Player. No instruction, verdict or flag changes. | Agreed. Formal: `host_port.sby`. Lockstep: the flags against the model in every cycle |

## 1. Decisions, with evidence

| Decision | Status | Evidence / note |
| --- | --- | --- |
| STA at 60 MHz, 40 MHz fallback | Agreed | The demo board's `clock_project_PWM` uses an RP2 system clock that's a multiple of the project clock, up to twice it: 60 MHz = 120 MHz / 2 at 50% duty. 40 MHz = 120 / 3 at 33% duty, so STA must check the minimum pulse width there. The current chip has +10.7 ns setup slack at 20 ns. At 60 MHz, u = 2 cycles = 33 ns. |
| Every non-waiting instruction takes 1 cycle, incl. taken branches and LOOP | Agreed | Flop program memory is read combinationally. Only WAITD, WAITP and WAITS stall. |
| 64x16 flop program memory per engine | Agreed | ~55k µm² per engine. When this was decided the chip (before the engine) was 82k µm², 9.1% of the 6x4 core. SRAM clock-to-output (~6.3 ns) would sit in the 1-cycle branch path. |
| Engines | 2 (since 17 Nov) | Decided at the 8 Nov gate from the area ledger. Engine 0, the Referee (64 words, all referee hardware); engine 1, the Player (96 words, emulation only): one RTL module, two parameter sets (§0b, diffs 17-20). One shared edge_ts; the snapshot + trigger are the Referee's. |
| Judge channels | 4 | Default ui_in[4..7]; each has a mux to uio_in[0..7] for active modes. Non-intrusive only when all four are on ui_in; every verdict carries NI. |
| WAITP on judge channels | Required | Inputs 12..15 are the channels after the mux, the same synchronized signal edge_ts sees. |
| 10BASE-T | Out of v0 | Needs a hardware serializer. |

## 2. Machine state (per engine unless noted)

| State | Bits | Changed by |
| --- | --- | --- |
| PC | 6 (Referee) / 7 (Player) | issue, branches, RUN (→ 0); + 1 wraps after the last word (63 / 95) |
| X, Y | 16 each, + F, O, E tags (1+1+2 bits) | TSGET |
| SRO (output shift register) | 16 | SHO, LDSR, PULL (diff 35) |
| SRI (input shift register) | 16 | SHI (diff 35) |
| L, POLY, tap, inv (CRC / parity unit, Player only) | 16, 16, 2, 1 | SHO / SHI of the tapped stream, `sho p, crc`, BSC; CRCP; BSC (diff 35) |
| RC | 8 | LDRC, LOOP. One counter, **no nesting** in v0 (inner loops must be unrolled or use the schedule) |
| DL (schedule) | 16 | **MARK, WAITD only** |
| TO (timeout) | 16 | **TMO, TMON only** |
| Flags T, C, E, S, Z | 1 each | WAITP/WAITS; SHI/TSTP/CMP; PULL; snapshot logic, REL (S is always 0 on the Player); with L: L == 0 (Z is always 0 on the Referee) |
| LOST | 8, saturating | +1 per trigger lost while S; **cleared only by the host** (Referee only) |
| lost_since_verdict | 1 | set by a lost trigger; cleared by JUDGE (reported as L). Removed in RTL v1 slice 3 (diff 26): header bit 10 is the poison |
| Stats, slots 0..3 | 5 x 16 each (+ reserved Σm 32, Σm² 48) | JUDGE b < 4; cleared by the host (Referee only) |
| Sticky status: OUT_OVF, VERDICT_OVF, IN_UNDERRUN, PIN_FAULT, CRC_FAIL | 1 each | hardware; cleared by the host status read or a new RUN |
| NOW (shared) | 16 | +1 every cycle |
| Output pins (shared) | 15: uio[0..7] (input / push-pull / open-drain), uo_out[0,1,2,3,5,6,7] (push-pull) | owner + mode in the global config |

## 3. Timing contract (cycles of the engine clock)

### 3.1 Issue
- An instruction **issues** in the cycle it executes; straight-line code issues one per cycle.
- Every instruction costs **exactly 1 cycle** except WAITD, WAITP and WAITS. Branches (JMP, BR,
  LOOP), taken or not, cost 1 cycle.
- RUN checks the images (§7, 105 cycles, for either engine). If both pass, address 0 issues
  **C_START = 106** cycles after RUN is accepted.
- **HALT** (or a host halt) cancels any wait. Push-pull pins keep their level;
  **open-drain pins are released**, so a halted engine can't hold SDA low and hang the bus.

### 3.2 Outputs
- **Before the first RUN since reset nothing is driven** (uio high-impedance, engine uo_out bits 0;
  §0b diff 16), **and after an accepted global-config write, until the engine's next passed RUN check**
  (§0b diff 36).
- SET / SHO issued in cycle t change the pad from **cycle t+1**, for every pin and mode, if the
  engine owns the pin. Otherwise there is no effect and PIN_FAULT is set. Pads change at no
  other time and never glitch.

### 3.3 Inputs
- 2-flop synchronizers. An external edge at time t is visible to WAITP / TSTP / SHI between
  1 - 1/K and 2 + 1/K cycles later (the window proved for edge_ts).

### 3.4 Deadlines: two registers, nothing implicit
- **DL, the schedule.** `mark`: DL ← NOW. `waitd n` issued at t: DL ← DL + n; the next
  instruction issues at **max(t + 1, DL)**. Nothing else writes DL.
- **TO, the timeout.** `tmo t[, x16]`: TO ← DL + t·s; `tmon t[, x16]`: TO ← NOW + t·s, where
  s = 16 with `x16`, else 1. Maximum 16,368 cycles (273 µs at 60 MHz). Nothing else writes TO.
  The assembler takes times and rounds timeouts **up**, so they never fire early.
- **Waits** (`waitp q, v`, `waits`) stall until their event (T ← 0) or NOW - TO ≥ 0 by
  signed difference (T ← 1); the **event wins** a tie. They end the cycle after the condition
  is seen, and change neither DL nor TO.
- **Re-anchoring is explicit:** firmware issues `mark` after an input-paced wait if it wants
  to time from the event.
- **Long waits:** `waitd n` holds n ≤ 2047 (34 µs at 60 MHz). The assembler splits longer
  waits into consecutive WAITDs, which is exact because each one adds to DL. For example, a
  9600-baud bit, 6,250 cycles, becomes 2047 + 2047 + 2047 + 109. The assembler reports the extra
  words (here +3), because 64 words is tight.
- **Half-range rule:** DL - NOW and TO - NOW stay below 2^15. The assembler enforces a
  conservative static bound of 2^14.

### 3.5 FIFOs
- **PULL never stalls:** E ← 1 and sticky IN_UNDERRUN if IN is empty, SRO unchanged.
  - Why non-blocking: every non-wait instruction keeps a fixed cost, and timing never depends
    on host latency.
  - The firmware states its frame-boundary policy (`pull; je idle`); underrun stays observable.
- **PUSH and JUDGE never stall.** A full FIFO drops the entry (both slots if raw) and sets
  OUT_OVF / VERDICT_OVF.

### 3.6 Snapshots (atomic, ordered timestamps)
- `trig ch, e` arms this engine's trigger on channel ch, rise or fall.
- When the trigger edge is reported (report cycle r) and **S = 0** (and no capture is pending):
  - the snapshot ← every channel's {rise_ts, fall_ts, last-edge, stale and missed flags}
    **as edge_ts had latched them at the end of cycle r + 1**. The copy is made at the end of
    r + 2 from edge_ts's registers, which hold exactly that state during r + 2 (§0b, diff 1);
  - per edge, **ORD** = "latched in cycle r - 1, r or r + 1", **except the trigger edge
    itself** (its report in r: its order relative to the trigger is known);
  - epoch ← epoch + 1, S ← 1, both visible from cycle **r + 3**.
- **Why one cycle later, and why ORD:**
  - Two edges' report latencies differ by less than 1 + 2/K < 2 cycles, **in either direction**.
    - An edge that truly came *before* the trigger is latched by the end of cycle r + 1, so the
      snapshot contains it.
    - An edge that truly came *after* the trigger can be latched as early as cycle r - 1.
    - Only edges latched at r - 2 or earlier are certainly before it.
  - So an edge latched in cycles r - 1, r or r + 1 may have come just before *or* just after the
    trigger edge. Its order is unknowable, so it is flagged ORD and any verdict using it is
    INDETERMINATE.
  - The header still reports ORD, so near-coincident edges can be counted. For I2C, an SDA
    edge within ~2 cycles of an SCL rise breaks a rule whichever order it came in.
- **Trigger while S = 1 or a capture is pending (r .. r + 2):** the snapshot is kept (still one consistent instant), LOST + 1
  (saturating), and lost_since_verdict ← 1. **Not** INDETERMINATE: the loss is coverage, not
  soundness.
- `tsget r, ch, e`: r ← that edge's timestamp from the snapshot. e is rise, fall or **last**
  (whichever of the two was latched later, as tracked by edge_ts). Tags: F(r) ← stale |
  missed | no valid snapshot yet; O(r) ← ORD; E(r) ← epoch.
- `rel`: S ← 0. `waits`: wait for the next snapshot, with timeout TO.

### 3.7 JUDGE and stats
- `judge b[, raw][, push]`: m ← Y - X; verdict(m, bounds[b], **invalid = FX | FY | OX | OY |
  (EX ≠ EY)**) with the proved rule (u = 2 cycles, sharp VIOLATION, two-sided rounding of §6).
  - **EX ≠ EY**: X and Y came from different snapshots. This catches mixed instants, including
    firmware bugs such as `tsget X; rel; waits; tsget Y`. The 2-bit tag catches mixes up to
    3 snapshots apart.
- **Pipelined, not visible to firmware (§0b diff 13):** JUDGE issues in one cycle; its verdict,
  push, VERDICT_OVF, stats update and L-bit clear all happen together in the next cycle.
- **Push mode:** `all` (default) pushes every verdict; `nonpass` only VIOLATION and
  INDETERMINATE; `none` pushes nothing (stats only).
- **Header:** {verdict, FX, FY, TAG, L, NI, R, b, ORD, m saturated to 3 bits}. With `raw`, a
  second slot carries the exact m. Both slots go in or neither does.
- **Stats:** every `judge b` with b < 4 updates slot b, in every push mode:
  - n_pass, n_viol, n_indet (16-bit, saturating);
  - m_min, m_max over the judgments that weren't invalid.

  The host latches one slot into a shadow register (atomic) and reads it; it clears per slot.
  Address space for Σm (32 bits) and Σm² (48 bits) is reserved for the vernier work.

## 4. Instruction set

Generated from `isa.yaml` by `tools/isagen.py` (do not edit the table by hand). Opcode in [15:11]; 24 used,
4 reserved, 4 free.

Opcodes 0x18..0x1B are reserved for the v1 bitstream unit; 0x1C..0x1F are free.

<!-- BEGIN GENERATED instruction table (tools/isagen.py) -->
| Opcode | Syntax | Cycles | Effect |
| --- | --- | --- | --- |
| 0x00 | `nop` | 1 | nothing |
| 0x01 | `halt` | 1 | stop. Push-pull pins keep their level; open-drain pins are RELEASED (a held-low SDA would hang the bus). |
| 0x02 | `set p, v` | 1 | pin p <- v if this engine owns p (else no effect, PIN_FAULT). Push-pull: drive v. Open-drain: v=0 drives low, v=1 releases. |
| 0x03 | `sho p[, msb][, sm]` | 1 | v1 (A): pin p <- msb ? SRO[15] : SRO[0] (ownership as SET); SRO shifts that bit out, refilling with 1. (C2) sm = crc: pin p <- L[15] (^ inv), L shifts left. (C3, NOT BUILT: acts as data) sm = stuff: pin p <- the complement of the last stream bit (usb: 0); SRO and L untouched; the run counter restarts |
| 0x04 | `shi q[, msb][, sm]` | 1 | v1 (A): C <- in[q]; SRI <- msb ? {SRI[14:0], in[q]} : {in[q], SRI[15:1]}. (C3, NOT BUILT: acts as data) sm = stuff: sample a stuff bit: SRI and L untouched; C <- 1 if it breaks the stuffing rule (can: equals the last stream bit; usb: is 1); the run counter restarts |
| 0x05 | `tstp q` | 1 | C <- in[q] |
| 0x06 | `mark` | 1 | DL <- NOW |
| 0x07 | `tmo t[, x16]` | 1 | TO <- DL + t * (x16 ? 16 : 1) (timeout relative to the schedule) |
| 0x08 | `waitd n` | ≥ 1 (waits) | DL <- DL + n; the next instruction issues at max(t + 1, DL) |
| 0x09 | `waitp q, v` | ≥ 1 (waits) | until in[q] == v (T <- 0) or NOW - TO >= 0 (T <- 1); pin event wins a tie; DL and TO unchanged. v1 (ISA-V1-DIFF 2.W, relation 1): inputs 12-15 are the judge channels' synchronizer stage s2, the stage edge_ts compares with s3, so WAITP on a judge channel ends in the very cycle edge_ts reports that channel's edge (the I2C referee's SDA-event release depends on it) |
| 0x0a | `waits` | ≥ 1 (waits) | until S (T <- 0) or NOW - TO >= 0 (T <- 1); snapshot wins a tie; DL and TO unchanged. **Player:** S is never set: waits until NOW - TO >= 0, then T <- 1 (a pure timeout wait) |
| 0x0b | `jmp a` | 1 | pc <- a |
| 0x0c | `br c, pa` | 1 | if condition c: pc <- {pc[8:7], pa} (post-tag diff 4: the target is in the BR's own 128-word page). Aliases: jt jnt jc jnc je jne js jns, v1: jz jnz ju jnu ja jna jw jnw. v1 (flag W, codes 14 / 15): the head snapshot's trigger edge is CLOSE to an edge of another channel: BEFORE it (that channel's latest edge, of either direction, was 2..TWIN[trigger's channel][trigger's direction] cycles old when the trigger was accepted) or AFTER it (ANY edge, trigger or not, of another channel ch and direction d reported 2..TWIN[ch][d] cycles after the trigger's report cycle, on every pending and queued snapshot). An edge reported in cycle k is visible to a BR issued in cycle k + 1 (ISA-V1-DIFF 2.W, relation 2). W is final once the largest window of the image (the largest TWIN value) has passed since the trigger's report cycle (the I2C referee: RX_WAIT = max(RX_W, BUS_W)) |
| 0x0d | `loop a` | 1 | if RC != 0: RC <- RC - 1, pc <- a; else fall through (v1: one counter; B, a second one, dropped 18 Nov) |
| 0x0e | `ldrc imm` | 1 | RC <- imm |
| 0x0f | `ldsr imm[, hi]` | 1 | v1 (A): SRO[7:0] (or SRO[15:8]) <- imm |
| 0x10 | `pull[ hi]` | 1 | v1 (A): if IN non-empty: SRO byte <- IN, E <- 0; else E <- 1, SRO unchanged, IN_UNDERRUN <- 1. Never stalls. |
| 0x11 | `push[ hi][, o]` | 1 | v1 (A): OUT <- SRI byte (o: SRO byte); never stalls; full -> drop, OUT_OVF <- 1 |
| 0x12 | `trig tm, e` | 1 | v1 (E1): this engine's snapshot trigger <- any channel in the mask tm, edge e (rise, fall or any); clears the second term (TRIGQ). The assembler defines CH0..CH3 = 1, 2, 4, 8. **Player:** no effect (no trigger) |
| 0x13 | `rel` | 1 | v1 (review 9 F6): pops the head of the queue and clears RESYNC's last-read mark; if the queue becomes empty, the popped head stays readable (see snapshot.released_by). **Player:** no effect (S is always 0) |
| 0x14 | `tsget r, ch, e` | 1 | r <- snapshot timestamp of channel ch, edge e (rise, fall or last); F(r) <- its stale \| missed \| !valid; O(r) <- its ORD bit; E(r) <- snapshot epoch; v1 (M): M(r) <- OLD-OK, SEEN, YOUNG ((snapshot r + 1 - value) mod 2^16 < 8192, fresh and F = 0); v1 (F): K(r) <- ch, the edge kind, the snapshot's SHB bit for that register, OPEN = the snapshot's OPEN[ch] and that register holds the channel's latest edge. v1 (T, ISA-V1-DIFF 2.T): e = 3 (assembler: `tnow r`; the ch field is ignored by the hardware and written 0 by the assembler, review 9 S6.4): r <- NOW of the issue cycle, tags F = 0, O = 0, SEEN, YOUNG, NOW, epoch = the current snapshot's, no K; not a read of the snapshot (RESYNC's read mark unchanged). **Player:** r <- 0 (as before any snapshot: F 1, O 0, epoch 0; nothing reads the tags) |
| 0x15 | `judge b[, raw][, push]` | 1 | m <- Y - X; v <- verdict(m, bounds[b], invalid = FX \| FY \| OX \| OY \| (EX != EY) \| poisoned); update stats[b] for every bound b = 0..15 (v1: count-only for 4..15, min / max for 0..3; review 9 S6.2; a poisoned JUDGE counts in its own counter, not as INDETERMINATE); push per mode (all / nonpass / none; v1 (J) flag: no push, no stats, C <- (v == PASS), A <- (v == INDETERMINATE); the poison is NOT applied (an order test of two timestamps; the poison is about the program's state, and every JUDGE that reports still applies it), written at the END of the cycle after issue, so the first instruction that may branch on them is the second after the JUDGE, and the instruction right after it must not write C or A (if it does, the JUDGE's write wins)), header (+ m if raw), all or nothing. v1 (P): `poisoned` is set by RUN, by DESYNC, and when a snapshot with a lost trigger before it (a gap) becomes the current one; cleared only by RESYNC. A trigger is lost only if its edge is in no snapshot: the queue was full (Q: depth 1, 2 or 4; REL pops). An armed edge reported one cycle after an accepted trigger is not lost: it is in that snapshot, flagged ORD, and TSTS reports it through A; while it is set every JUDGE answers INDETERMINATE, so no verdict can depend on state that a lost event made stale. Header bit 10 reports it. v1 (F): a tainted X or Y (evaluated at issue: tag SHB, or tag OPEN and AGE[ch] <= SHORT[ch]) counts as FX / FY. v1 (M, review 7 F2): a reporting JUDGE (push all / nonpass / none) whose X or Y is not SEEN answers INDETERMINATE with FX / FY set (the judge-channel mux may have changed since the register was written). v1 (M, ISA-V1-DIFF 2.M; review 7 M3): if one of X / Y is OLD (stale, not missed, valid snapshot, SEEN and untainted) and the other YOUNG (fresh, F = 0: not missed, valid snapshot; SEEN; untainted), same epoch, neither ORD: m <- +8192 (X old) or -8192 (Y old) and the verdict is one-sided: +8192: min bound PASS / max bound VIOLATION if 8192 - u >= n_lo + width, else INDETERMINATE; -8192: min VIOLATION / max PASS if -8192 + u <= n_lo, else INDETERMINATE; FX / FY are 0 in its header and the raw slot carries +-8192. A flag JUDGE with an end NOT SEEN (pre-RUN): both not SEEN -> A; one not SEEN, the other SEEN, same epoch, neither ORD nor F (F including the taint; review 9 S6.9): exact if the not-SEEN end is fresh and \|m\| < 64, otherwise m <- +-64 one-sided (a stale not-SEEN end also needs the other end YOUNG) (ISA-V1-DIFF 2.M (O2); a register never latched since reset is stale with value 0, and an order claim about an edge that never happened treats it as infinitely early: review 9 S6.10). v1 (T, ISA-V1-DIFF 2.T): Y = NOW: answered only if X is an edge (not NOW) of this epoch, not ORD, not missed, valid (F = 0 at TSGET unless stale; not invalidated), SEEN, untainted and still its channel's latest edge at issue (X's OPEN tag), and Y's NOW tag is valid (F = 0, not invalidated by an epoch reuse: review 10 N1, the TNOW came after X's capture); X's register then still holds X, and edge_ts's LIVE stale bit of that register (as of the end of the previous cycle; review 9 F1: not the capture's) decides: fresh: m = NOW - X, exact and > 0 (m <= 0 is refused); stale: m = +8192 and the verdict is one-sided on the long side (max VIOLATION / min PASS if 16 (m - u) >= n_lo + width, else INDETERMINATE; never max PASS / min VIOLATION); otherwise INDETERMINATE with FX. X = NOW: INDETERMINATE with FX. **Player:** no effect (no verdict block, stats or VERDICT FIFO; VERDICT_OVF stays 0) |
| 0x16 | `tmon t[, x16]` | 1 | TO <- NOW + t * (x16 ? 16 : 1) (timeout relative to now, e.g. after an input-paced wait) |
| 0x17 | `cmp imm[, hi][, o]` | 1 | v1 (A): C <- (SRI[7:0] (or SRI[15:8]) == imm); o: compare SRO's byte instead |
| 0x18 | `crcp imm[, hi]` | 1 | C2: POLY[7:0] (or POLY[15:8]) <- imm. POLY is the generator polynomial without its top term, left-aligned in 16 bits (CRC-15 0x4599 -> 0x8B32; parity -> 0x8000) |
| 0x19 | `bsc tap[, init][, st][, inv]` | 1 | C2/C3: bitstream control. tap: the stream (off, the bits SHO sends, the bits SHI samples). Each data bit b of the stream: fb = L[15] ^ b ^ inv; L <- (L << 1) ^ (fb ? POLY : 0); the run counter follows data and crc bits. init: keep, zeros or ones (L; also clears the run counter; ones uses POLY, so load it with crcp first). st: the stuffing rule (C3, NOT BUILT: ignored, and U reads 0). Flags: Z = (L == 0); U = the run has reached its limit (a stuff bit is due) |
| 0x1f | `trigq tm, e, ch, lv` | 1 | K: a second trigger term, level-qualified: any channel in the mask tm, edge e (rise, fall or any), but only if channel ch is at level lv in the cycle the edge is reported. TRIG clears this term. (I2C: `trig CH1, any` + `trigq CH0, any, 1, 1` = every SCL edge, and SDA edges only while SCL is high: START and STOP. Data edges never trigger.) An edge within a cycle of a change on the qualifying channel is only reported as ambiguous if that channel's edges are armed too, or the program tests `tsts ch, level`: arm the qualifying channel |
| 0x1d | `resync` | 1 | P: the firmware's statement that its state is fully determined by the event whose snapshot it holds, whatever came before (for I2C: a START or a STOP). poisoned <- 0 only if a snapshot is held (S), it is the snapshot the program last read with TSGET or TSTS (same epoch: not a newer one that arrived after a REL), otherwise no effect. An event lost AFTER this snapshot does not block it: the first snapshot taken after a loss carries a gap mark, and poisons again when it becomes the current one. (REL clears the read mark, and a capture that reuses a 2-bit epoch invalidates the tags of that epoch: review 9 F6 / F7), so a program reads the head (TSGET or TSTS) before RESYNC |
| 0x1e | `desync` | 1 | P: poisoned <- 1. For a program that has itself lost track (an event it could not classify), and as the first instruction of a referee that starts in the middle of bus traffic |
| 0x1c | `tsts ch, w` | 1 | E2: test the snapshot. w = level: C <- channel ch's level after every edge of ch that the snapshot holds (those latched up to one cycle after the trigger's report cycle, the trigger edge included); A <- 1 if an edge of ch is order-ambiguous with the trigger (ORD), or ch is a trigger edge and another trigger edge was reported in the same cycle, or ch is flagged missed, or there is no valid snapshot. w = trise / tfall: C <- 1 if ch's rising / falling edge is a trigger edge of this snapshot; A <- 1 if more than one trigger edge was reported in the trigger cycle, or any other edge the trigger was armed for is order-ambiguous with it (ORD), or there is no valid snapshot |
| 0x1a..0x1b | reserved | - | was TWIN (18 Nov - 27 Nov): unimplemented, executes as NOP (engines.unimplemented_opcodes) |
<!-- END GENERATED instruction table -->

Output pins `p`: 0-7 = uio[0..7], 8-14 = uo_out[0,1,2,3,5,6,7]. Input pins `q`: 0-7 =
uio_in[0..7], 8-11 = ui_in[0..3], 12-15 = judge channels 0-3.

## 5. Programs that check the ISA

### 5.1 UART TX with flow control and a timeout, drift-free, byte kept
115200 baud at 60 MHz: `.equ BIT 521`.
```
start:  pull                 ; non-blocking
        je   idle
cts:    tmon 250us           ; assembler: 938 x 16 = 15008 cycles
        waitp 8, 0           ; CTS (ui_in[0]) low ...
        jt   cts             ; ... timed out: retry; the byte stays in SRO
        mark                 ; the frame's schedule starts here: DL = t0
        set  0, 0            ; start bit: pad at t0 + 2
        waitd BIT
        ldrc 7
bit:    sho  0               ; data bits, LSB first
        waitd BIT
        loop bit
        set  0, 1            ; stop bit
        waitd BIT
        jmp  start
idle:   mark                 ; nothing to send: poll every 10 us
        waitd 600
        jmp  start
```
DL is written only by `mark` and `waitd`, and `tmon`/`waitp` touch only TO and T. So inside a
frame DL = t0 + k·BIT, and the pad changes at **t0 + 2 + k·BIT** for k = 0..9, however long CTS
took. (Traced cycle by cycle in the v0.2 review.)

### 5.2 Schedule-relative timeout (half-duplex reply window)
```
        ...                  ; last stop bit sent: DL = end of the stop bit
        tmo  10*BIT          ; reply within 10 bit times (assembler: 326 x 16 = 5216)
        waitp 9, 0           ; peer's start bit on ui_in[1]
        jt   no_reply
        mark                 ; re-anchor on the peer's start bit (explicit)
```

### 5.3 Referee: I2C setup time, one TSGET + one JUDGE per SCL rise
Channels: 0 = SDA (ui_in[4]), 1 = SCL (ui_in[5]); non-intrusive (NI = 1).
```
.clock_hz 60e6
.bound 0, min, 100ns         ; Fast-mode tSU;DAT: 6.0 cycles, exact
        trig 1, rise         ; snapshot on every SCL rise
loop:   tmon 1023, x16       ; 273 us without an SCL rise = bus idle
        waits
        jt   bus_idle
        tsget X, 0, last     ; SDA's latest edge before this SCL rise (rise or fall)
        tsget Y, 1, rise     ; this SCL rise
        judge 0, nonpass     ; only VIOLATION / INDETERMINATE go to the host; stats count all
        rel
        jmp  loop
```
- **Cycle budget:** S appears in r + 3 (§0b, diff 1) → waits ends → 5 instructions → back in
  `waits` ~8 cycles after the SCL rise is reported (v0.3 said ~7; +1 for the capture delay).
  A 400 kHz SCL period is 150 cycles at 60 MHz, so no trigger is lost in steady state.
- `tsget Y, 1, rise` reads the trigger edge itself, which is never ORD (§3.6).
- **What each outcome means:**
  - SDA's last edge ≥ 100 ns + u before SCL: PASS.
  - Clearly closer: VIOLATION.
  - Within ~2 cycles of SCL: ORD, INDETERMINATE. The edge's order can't be known; for I2C it
    breaks a rule either way.
  - Stale or missed: INDETERMINATE.

### 5.4 I2C target: address match and ACK before the 9th SCL rise
SCL = uio_in[0] (input), SDA = uio[1] (open-drain, owned; read back as input 1). Address 0x50.
Entered after a START.
```
addr:   tmon 1023, x16       ; bus timeout for this byte (273 us)
        ldrc 7               ; 8 bits: address + R/W, MSB first
abit:   waitp 0, 1           ; SCL rises
        jt   bus_timeout
        shi  1, msb          ; sample SDA
        waitp 0, 0           ; SCL falls
        jt   bus_timeout
        loop abit            ; after the 8th fall: falls through
        cmp  0xA0            ; 0x50<<1 | W
        jc   ack
        cmp  0xA1            ; 0x50<<1 | R
        jnc  not_me
ack:    set  1, 0            ; ACK: pull SDA low
        waitp 0, 1           ; 9th SCL rise: the controller samples the ACK
        waitp 0, 0           ; 9th SCL fall
        set  1, 1            ; release SDA
```
**Deadline check, worst case (read address):**
- The 8th SCL fall becomes visible ≤ 2 + 1/K cycles after it happens.
- `waitp` ends the next cycle; then loop, cmp, jc, cmp, jnc, set are 6 instructions, and the pad
  changes one cycle after `set`.
- Budget: 2 + 1/K + 1 + 6 + 1 ≈ 10.25, so SDA is low **≤ 11 cycles = 183 ns after SCL falls**
  (275 ns at 40 MHz).
- Fast-mode guarantees SCL low ≥ 1.3 µs and needs tSU;DAT = 100 ns before the 9th rise:
  1.3 µs - 0.183 µs - 0.1 µs = **1.02 µs margin**.
- Fast-mode Plus (0.5 µs low, 50 ns setup): **267 ns margin**.
- SDA changes only after the fall has been seen, so the hold time (≥ 0) is met. No host round
  trip is involved.

## 6. Bounds from ns: sound at any clock

- The image is assembled for a clock (`.clock_hz` or `--clock-hz`); bounds are written in time
  (`.bound b, min|max, 600ns`).
- Stored: **n_lo = N rounded down** to 1/16 cycle, plus `inexact`; then n_hi = n_lo + 1/16.
  Since RTL v1 slice 4 (ISA v1 D, diff 27): n_lo is signed and `inexact` is a 10-bit `width`,
  n_hi = n_lo + width; with a guard band (`.bound b, min, 0ns, 20ns`) n_lo = floor(N - g_minus),
  width = ceil(N + g_plus) - n_lo. Without one, width is v0.3's `inexact` (0 or 1).

| Bound | PASS if | VIOLATION if |
| --- | --- | --- |
| minimum | m - u ≥ n_hi | m + u ≤ n_lo |
| maximum | m + u ≤ n_lo | m - u ≥ n_hi |

Each side tests against the bound that keeps it sound, whichever way the conversion rounded.
The chip must run at the assembled clock (A9).

## 7. Images and loader

Two engines since 17 Nov (§0b, diffs 17-20): engine 0 = the Referee, engine 1 = the Player.

**Global config (8 words, CRC-16):**
- magic `0x5246`;
- format version | engine count;
- 15 output pins × {owner (none / engine 0 / engine 1), mode};
- channel mux (4 × 4 bits);
- 1 reserved word.

It can be written only while **all** engines are halted.

**Per-engine image (format 6, P + 39 words, its own CRC-16; §0b, diffs 24 and 34):**
- program (P words: 512 for both engines by default; 112 / 96 / 80 / 128 in test variants), bounds (16 × 2 words), the
  claimed-pin mask, 6 configuration words (ISA v1's TWIN and SHORT, 12 bits each);
- the Player keeps only its program and the mask: its bound and configuration words read 0;
- the **claimed-pin mask** (15 bits, word P + 32 in both), computed by the assembler from the
  program's SET/SHO operands.

It can be written only while **that** engine is halted.

**RUN(e)** reads the global image and engine e's image through the read ports (8 + P + 39
cycles: 559 for a 512-word engine, ~9.3 us at 60 MHz; 159 for 112 words). It starts only if:
1. both CRCs match the host's expected values, and
2. every pin e claims is owned by e in the global config.

Otherwise e stays halted, CRC_FAIL is set, and the command is NAK'd. Because ownership is one
owner per pin and claims must be owned, **two engines can never drive one pin**. At run time, a
SET/SHO to an unowned pin has no effect and sets PIN_FAULT (a second line of defence).

**Other loader rules:**
- **Writes only while halted** are enforced in hardware (gated write enables), not only by
  the host port.
- **Readback** covers every image word and the computed CRCs, while halted.
- **CRC:** CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF), MSB first, over the image words in
  order.

**Host port commands** (4-byte commands, 2-byte replies unless noted; `e` = engine). The reply is
`06 data` (ACK) or `15 CMD` (NAK: the data byte of every NAK is the command byte, §0b diff 23):

| Command | Bytes | Notes |
| --- | --- | --- |
| Identify | `49 00 00 00` | data 0x52 |
| Write global word | `47 addr hi lo` | all engines halted |
| Engine bank | `48 e op bank` | diff 34: op 1 sets engine e's bank (0..3; NAK above 3), op 0 reads it; data = the bank. The top 2 bits of e's 10-bit image address for `57` / `77` / `72`. Reset: 0; RUN does not change it |
| Write engine word | `57 addr hi lo` / `77 addr hi lo` | `57` the Referee, `77` the Player; image address {bank, addr} = 0..P + 38 (10 bits); that engine halted |
| Read word | `72 sel addr part` | sel 0 global (both halted; addr 0x80 + e = the global CRC engine e computed), 1 + e engine e (e halted; image address {bank, addr} = 0..P + 38, 1023 (bank 3, 0xFF) = its computed CRC); high or low byte |
| Expected CRC | `43 sel hi lo` | sel: 0 global (both halted) / 1 + e engine e (e halted) |
| Run / halt | `52 e 01 00` / `52 e 00 00` | RUN is ACK'd only if the checks passed |
| IN push / OUT pop | `50 e byte 00` / `70 e 00 00` | |
| VERDICT drain | `44 0 max 00` | Referee only; reply: count, then 2 bytes per slot (up to 8) |
| Stats latch / read / clear | `53 0 slot 00` / `73 0 idx 00` / `5A 0 slot 00` | Referee only; latch is atomic per slot |
| Lost counter | `4C 0 00 00` | Referee only; reply: LOST; `4C 0 01 00` clears it (host only) |
| Baud | `42 div_hi div_lo 00` | applied after the reply; 60 / 30 / 20 = 1 / 2 / 3 Mbaud at 60 MHz |
| Status | `51 e sel 00` | sel 0: running, S, sticky bits, NI; read-and-clear of the sticky bits. sel 1: port status. sel 2: PC_FAULT (read-and-clear; can't fire at 512 words). sel 3 (e = 0 only): the four `missed` flags, a pure read (diff 38) |

## 8. Throughput (why push modes and stats are needed)

| Quantity | Value |
| --- | --- |
| 400 kHz I2C, one setup check per SCL rise | **400,000** judgments/s (9 SCL rises per byte = 44,000 bytes/s; the "40k" estimate is the per-byte rate) |
| One judgment per byte (e.g. per ACK) | ~44,000 judgments/s |
| Host link at 3 Mbaud | ~300 kB/s |
| Popping slots with single commands (6 bytes on the wire per byte) | ~25,000 slots/s |
| Popping slots with the drain read (~2 bytes per slot) | ~140,000 slots/s |
| VERDICT FIFO | 8 slots: absorbs a burst of 8 non-PASS verdicts (4 with raw) |

So all-verdict streaming of per-rise judging is impossible on any link the demo board has.
`nonpass` sends only the exceptions, stats count everything, and the FIFO absorbs bursts.
At 115200 baud (the power-up default) the drain gives ~5,000 slots/s, which is enough for
`nonpass` on mostly-compliant buses.

## 9. Proofs and tests in step 2

**Lemma (edge_ts + snapshot), tick-level harness as in `docs/verdict.md`:**
- For any accepted snapshot and any two of its edges without ORD and F, |(ts_Y - ts_X) -
  (t_Y - t_X)| < 2 cycles, where t is the true edge time.
- Every edge that truly came before the trigger edge is in the snapshot.
- ORD is set exactly on the edges latched in cycles r - 1 .. r + 1 (r = the trigger's report
  cycle) other than the trigger edge itself, and any edge latched at r - 2 or earlier truly
  came before the trigger.
- The snapshot equals the edge_ts state as of the end of cycle r + 1, and is constant while S.

This removes the harness condition used by the merged cross-interval proof (A16).

**Status (engine-v0 CP2): all of section 9's formal items are proved.**

| Item | Where | Task(s) |
| --- | --- | --- |
| Snapshot lemma at tick level: Y is the trigger edge and never ORD; X is never older than pin 0's last rise at or before the trigger (completeness); X without ORD *is* that rise (order); the cross verdict judged **through the snapshot** is sound, with the A16 harness condition removed | `formal/verdict_formal.sv` (+ `src/snapshot.v`) | `verdict.sby`: prove4, prove8, sharp4, sharp8 (unbounded), bmc4, cover4 |
| Every pair of held edges (rise / fall / last, same pin or two, any trigger set, reporting and flag JUDGE) and `tnow`, at 16 bits and 4 channels: every PASS / VIOLATION sound; the way from a snapshot entry through TSGET and JUDGE to the verdict block | `formal/interval_formal.sv`, `edge_lemma.sv`, `judge_rule.sv`, `pair_comb.sv`; `src/engine.v` (`INTERVAL_PATH`) | `interval.sby`: e4_*, e8_*, pair4, pair8, path (unbounded), v_bmc; covers and controls in its header (`docs/verdict.md`) |
| Snapshot at cycle level, every input free: capture == edge_ts state as of the end of r + 1, visible from r + 3; ORD exactly on reports in r - 1..r + 1 except the trigger edge; constant while S; lost triggers | `src/snapshot.v` (`SNAPSHOT_PROPS`) | `engine.sby`: snap, snap_cover; snap_early (capture at r + 1) must FAIL |
| Combinational theorem, engine parameters (M_W 16, FRAC_W 4, N_W 20, sharp) | `formal/verdict_comb.sv` | `verdict.sby`: comb, comb_cover; comb_onesided (rounded-down bound only) and comb_u1 must FAIL |
| Engine properties 1-10 above, every input free, arbitrary image; since 17 Nov for **both engines at once** (the Referee and the Player in one engine_sys), plus the Player's own (property 13: no referee hardware, WAITS only times out, TSGET writes 0; property 12: pc < 96) and the two-engine pad properties | `src/engine.v`, `src/engine_sys.v` (`FORMAL`) | `engine.sby`: prove (unbounded), cover; tie_timeout (timeout wins a tie) must FAIL |

The cover and tie_timeout tasks start the engine in the post-RUN state (define
`ENGINE_FORMAL_START_RUNNING`) so that they don't spend ~106 cycles in a RUN check with an
arbitrary image. That start is pinned to the real one: one predicate, `f_post_run` in
`src/engine.v` (pc 0; registers, flags, tags, trigger, sticky bits 0; DL = TO = NOW; no
snapshot or pending capture; valid pin claims), is asserted by `prove` in the cycle after every
real RUN, and by the fast-start tasks in their first cycle (claims constrained valid). `prove`
itself never uses the fast start.

**Theorem (verdict block alone, combinational):** for every m, n_lo, inexact, is_max and every
true interval T with |m - T| < u, PASS ⇒ T meets the true bound and VIOLATION ⇒ T breaks it.
(Since RTL v1 slice 4: every signed n_lo, every width 0..1023 and every true bound in [n_lo, n_lo +
width].)
This holds for any K, because bounds are in 1/16 cycle and the lemma is in cycles.

**Engine formal:**
- every non-waiting instruction issues in 1 cycle;
- WAITD: next issue = max(t+1, DL);
- DL is written only by MARK/WAITD and TO only by TMO/TMON;
- the wait event wins a tie;
- pads change only one cycle after SET/SHO, and only for owned pins;
- image writes only while halted;
- no issue unless both CRCs and the pin-claim check passed;
- JUDGE feeds the verdict block exactly Y - X with invalid = FX|FY|OX|OY|(EX≠EY);
- LOST increments iff a trigger arrives while S, and saturates;
- HALT releases open-drain pins.

**Lockstep, firmware and physical:**
- the RTL in lockstep with the generated model, on random programs;
- firmware: UART TX/RX, the §5.3 referee, the §5.4 target, and JUDGE on an external UART at
  in-spec and off-spec baud, on RTL and gate level;
- harden at 8x4 (the size confirmed for the shuttle on 9 Nov 2026; engine v0 was first
  hardened at 6x4), close STA at 60 MHz, update the area ledger.

## 10. Open questions

1. **Resolved:** one edge_ts; one snapshot and one trigger per engine.
2. **Resolved:** lost triggers are counted (LOST, host-cleared) and reported per verdict (L);
   they don't force INDETERMINATE.
3. *New:* ORD makes edges within ~2 cycles (33 ns at 60 MHz) of the trigger INDETERMINATE.
   Should the referee also count these "near-coincident" edges in the stats? That's cheap: one
   more counter per slot.

## 11. Assumption ledger

| # | Assumption | Used by | Handling |
| --- | --- | --- | --- |
| A1 | Each level on a judged pin lasts ≥ 4 cycles | edge_ts / verdict proofs | **Assumed.** Some minimum is unavoidable (`docs/results/glitch_counterexample.md`); `missed` warns at the limit |
| A2 | No judged pin changes in the first 6 cycles after reset | verdict proof | **Assumed**; timestamps are stale (INDETERMINATE) until the first edge anyway |
| A3 | Zero skew between the channels' synchronizers | verdict proof | **Assumed**; real skew (tens of ps) adds to u |
| A4 | No glitch filter on judge channels | u = 2 | Design fact; a filter's delay must be added to u |
| A5 | A metastable first flop resolves within one cycle | edge_ts proof | **Assumed** (standard 2-flop argument) |
| A6 | Intervals shorter than a quarter of the timestamp range | verdict | **Flagged** (stale) |
| A7 | Line-rate streaming needs IN non-empty at frame boundaries | throughput | **Observable** (E, IN_UNDERRUN); timing never depends on it |
| A8 | DL and TO within half the 16-bit range of NOW | waits | **Enforced** by the assembler (2^14) and the timeout encoding (≤ 16,368) |
| A9 | The chip runs at the clock the image was assembled for | bounds in ns, time literals | **Assumed**; the host library sets the demo-board clock from the image header |
| A10 | Non-intrusive only when all channels select ui_in | the non-intrusive claim | **Reported** per verdict (NI) |
| A11 | X and Y of one verdict come from one instant | JUDGE | **Enforced**: snapshot + epoch tags (EX ≠ EY → INDETERMINATE; detects mixes up to 3 snapshots apart). Lost triggers are coverage, **counted** (LOST, L), not a soundness issue |
| A12 | Timing contracts restart at `mark` after an input- or host-paced wait | static timing | **By construction** (DL only at MARK/WAITD) |
| A13 | The image in memory is the image the host meant | everything | **Enforced**: per-image CRC before RUN; readback |
| A14 | A judged interval is at most 16,384 cycles (16-bit timestamps): **273 µs at 60 MHz** (410 µs at 40) | JUDGE | **Flagged** (stale) beyond it. Per-bit UART checks fit at 9600 baud (104 µs per bit); a whole 9600-baud frame (1.04 ms) doesn't. 16 bits kept for v0; widening later is an ISA change |
| A15 | One LOOP counter, no nesting | firmware | Design limit for v0; the assembler reports nested-loop attempts |
| A16 | The earlier edge of a judged pair is latched before the pair is judged | cross intervals | Was a **harness condition** in the merged verdict proof. Now **enforced** by the one-cycle snapshot delay, ambiguous order **flagged** (ORD), and **proved**: the cross verdict is judged through `src/snapshot.v` with no harness condition (`formal/verdict.sby`, snapshot lemma, §9) |
| A18 | CRC / parity on the Player only; no bit stuffing, no NRZI | UART 8E1/8O1, CRC fields; CAN, USB | Since RTL v1 slice 11 (diff 35) the Player computes one CRC or parity (up to 16 bits) over the bits it sends or the bits it samples, not both at once. **Design limit:** bit stuffing (C3) was dropped, so CAN and USB frames are out; the Referee has no CRC unit |
| A17 | Two engines never drive one pin | outputs | **Enforced** by the image format (one owner per pin; claims ⊆ owned, checked at RUN) and at run time (PIN_FAULT); since 17 Nov with two real engines: formal (owned sets disjoint, a pin follows only its owner) and chip test `pin_ownership_two_engines` |
