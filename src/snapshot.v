/*
 * Copyright (c) 2026 Shreyansh
 * SPDX-License-Identifier: Apache-2.0
 *
 * snapshot: one engine's atomic, ordered copy of edge_ts (docs/isa-timing.md 3.6).
 *
 * Kept in its own module so that the tick-level soundness proof
 * (formal/verdict_formal.sv, snapshot lemma) runs on exactly the RTL the
 * engine uses, not on a copy.
 *
 * Timing (r = the cycle in which the trigger edge is REPORTED by edge_ts)
 * ---------------------------------------------------------------------------
 *   r     `hit` and no capture in its r+1 cycle: the capture is scheduled
 *         (cap_stage <- 1) and the trigger edge is remembered (tm_r / tm_f).
 *   r+1   cap_stage == 1.
 *   r+2   cap_stage == 2: the snapshot registers load edge_ts's registers.
 *         In cycle r+2 those registers hold exactly the state edge_ts latched
 *         at the END OF CYCLE r+1 (edges reported up to and including r+1;
 *         an edge reported in r+2 is latched only at the end of r+2, so it is
 *         not in the snapshot). The queue, S, epoch and valid update at the
 *         end of r+2, so the entry (and S) is visible from r+3.
 *
 * Why r+1 and not r: two edges' report latencies differ by less than 2
 * cycles, in either direction. An edge that truly came before the trigger
 * edge is therefore reported by r+1 at the latest, so it is in the snapshot.
 * An edge that truly came after the trigger can be reported as early as r-1.
 *
 * ORD (order-ambiguous) per edge = "reported in cycle r-1, r or r+1", taken
 * from the report-pulse history h3 / h2 / h1 (pulses 3 / 2 / 1 cycles before
 * the capture cycle r+2). Such an edge may have come just before or just
 * after the trigger, so a verdict using it must be INDETERMINATE. Edges
 * reported at r-2 or earlier truly came before the trigger.
 *
 * The trigger edge ITSELF is not ORD: it is reported in cycle r by
 * definition, and its order relative to the trigger is known (it IS the
 * trigger). Without this exception every judgment that uses the trigger edge
 * (e.g. `tsget Y, 1, rise` in the I2C setup-time referee) would be
 * INDETERMINATE. Only its cycle-r report is excluded; the same edge type on
 * the same channel cannot be reported again within 2 cycles anyway (edge_ts
 * needs every level held for >= 4 cycles).
 *
 * ISA v1 (E1): the trigger is any armed edge (trig_mr / trig_mf: TRIG's channel
 * mask and rise / fall / any). Every armed edge reported in r is a trigger
 * edge, so none of them is ORD (tm_r / tm_f hold them all).
 *
 * ISA v1 Q (RTL v1 slice 3): a QUEUE of depth 2. A trigger is accepted whenever
 * no capture is in its r + 1 cycle (an armed edge reported one cycle after an
 * accepted trigger is inside that snapshot, flagged ORD, so it is not lost).
 * The capture in r + 2 goes into the queue if it has room after this cycle's
 * REL; otherwise it is LOST (`lost_now`): only an event that finds no slot is
 * lost. The head of the queue is the sn_* registers, the second entry q1; REL
 * pops the head (q1 moves into the head registers unchanged). When REL empties
 * the queue the popped head stays in sn_* (still readable, ISA-V1-DIFF 2.P /
 * review 9 F6) until the next capture replaces it; S = 0 meanwhile. The epochs
 * of the entries are consecutive: the counter ctr is the last capture's epoch
 * and the head's is ctr - 1 while two entries are queued, else ctr.
 *
 * Poison (ISA v1 P): `poison` is set by RUN (clear), by DESYNC, and when a
 * snapshot with a gap before it (a capture lost since the previous capture
 * that got a slot) becomes the head; that last one after this cycle's
 * instruction, so it wins over a RESYNC. RESYNC clears it only while S and the
 * read mark: a TSGET of the head since the last REL and since the head last
 * changed (REL clears the mark: the 2-bit epoch hazard). `inv_v` / `inv_e`: a
 * capture took a slot with epoch inv_e; the engine invalidates the X / Y tags
 * of that epoch (review 9 F7, P-E1).
 *
 * Reset and RUN (`clear`) are the last step in front of every register (one
 * next-state expression each, then reset), as for the engine's pc.
 *
 * ISA v1 E2 / K (RTL v1 slice 5): each entry also keeps, for TSTS, every channel's
 * level as latched at the end of r + 1 (edge_ts's s3 in the capture cycle: the
 * level after every edge the snapshot holds), the trigger edges reported in r
 * (tm_r / tm_f) and the edges either trigger term was armed for in r (am_r /
 * am_f: TRIG's, and TRIGQ's whether or not its channel was at its level). They
 * are copied with the entry like the rest of it. trig_mr / trig_mf are the
 * edges that trigger in this cycle (TRIG's term, and TRIGQ's while qualified);
 * arm_mr / arm_mf the armed edges.
 *
 * ISA v1 M (RTL v1 slice 6): each entry also keeps edge_ts's SEEN bits (an edge
 * of that kind latched since the RUN check passed), copied with the rest of
 * the entry. sn_r is the head's trigger report cycle r, read from the entry
 * itself: every trigger edge of the entry was latched in r and is still its
 * register's value at the end of r + 1 (a second edge of one kind on one
 * channel needs the other kind in between), so the OR of the trigger edges'
 * timestamps is r (YOUNG at TSGET: (r + 1 - value) mod 2^16 < Q / 2).
 *
 * ISA v1 F (RTL v1 slice 7, the short-level taint in its hardware form,
 * ISA-V1-DIFF 2.F): each slot (head and q1) also keeps a 12-bit taint record,
 * kept beside the entry: the 8 short bits as the capture saw them (et_rshb /
 * et_fshb: edge_ts's registers' "the level next to this edge was SHORT cycles
 * or less", kept by the engine) and an OPEN mask, all 1 at the capture (the
 * level after each channel's latest edge is still going on). In every cycle
 * in which channel ch reports an edge, every slot whose OPEN[ch] is set ORs
 * ash[ch] (AGE[ch] <= SHORT[ch]: the level that edge ends was short) into its
 * short bit of ch's latest kind (the entry's own last_fall) and clears OPEN[ch].
 * That includes the entry captured in that very cycle (it holds the state as of
 * the end of the previous cycle) and the released head after a REL emptied the
 * queue (TSGET can still read it). An empty q1 slot is closed too: harmless,
 * since a capture into it writes the whole record.
 *
 * ISA v1 W (RTL v1 slice 8, close-edge windows, ISA-V1-DIFF 2.W): two edges on
 * different channels are CLOSE when the later one is reported 2 .. TWIN[its
 * channel][its direction] cycles after the earlier one (TWIN: image
 * configuration, 6 bits each). Flag W of the head = its trigger edge is close
 * to an edge of another channel. BEFORE side, when a trigger is accepted in
 * cycle r: the latest edge of each channel that is not a trigger channel, not
 * stale and 2 .. w cycles old, w = the largest window of the trigger's own
 * edges (8 age compares from the latched timestamps): kept in `pw` until the
 * capture. AFTER side: each slot keeps W and the age of its trigger (cycles
 * since r: 3 in the cycle after the capture, saturating at 127, so a window of
 * at most 63 closes by itself); in every cycle an edge of a channel that is not
 * one of the slot's trigger channels, with the slot's age <= TWIN[ch][dir],
 * sets the slot's W (in the capture cycle itself, age 2, into the captured
 * entry). The mark is set in the edge's report cycle k and is the register a
 * BR in k + 1 reads (relation 2 of 2.W). The released head after a REL that
 * emptied the queue keeps being marked, as it stays readable.
 *
 * `clear` (a RUN starting) empties everything: no valid snapshot, epoch 0,
 * no pending capture, poisoned, and the 2- and 3-cycle report history.
 */

`default_nettype none

module snapshot #(
    parameter integer N    = 4,   // channels
    parameter integer TS_W = 16   // timestamp width
) (
    input  wire              clk,
    input  wire              rst_n,
    input  wire              clear,      // a RUN starts: empty everything
    input  wire              arm,        // the engine is running
    input  wire [     N-1:0] trig_mr,    // rises that trigger now (E1: TRIG's mask, kind rise or any; K: TRIGQ's while qualified)
    input  wire [     N-1:0] trig_mf,    // falls that trigger now
    input  wire [     N-1:0] arm_mr,     // rises either term is armed for (E2: kept with the entry)
    input  wire [     N-1:0] arm_mf,     // falls either term is armed for
    input  wire              rel,        // REL issued: pop the head (a capture in the same cycle can take the slot)
    input  wire              rd,         // TSGET issued: the program reads the head (RESYNC's read mark)
    input  wire              resync,     // RESYNC issued
    input  wire              desync,     // DESYNC issued

    // edge_ts: this cycle's report pulses and its registered state
    input  wire [     N-1:0] et_rise,
    input  wire [     N-1:0] et_fall,
    input  wire [N*TS_W-1:0] et_rise_ts,
    input  wire [N*TS_W-1:0] et_fall_ts,
    input  wire [     N-1:0] et_rise_stale,
    input  wire [     N-1:0] et_fall_stale,
    input  wire [     N-1:0] et_missed,
    input  wire [     N-1:0] et_last_fall,
    input  wire [     N-1:0] et_level3,  // each channel's level as latched (edge_ts's s3)
    input  wire [     N-1:0] et_rise_seen,  // M: SEEN since the RUN check passed
    input  wire [     N-1:0] et_fall_seen,
    input  wire [     N-1:0] et_rshb,    // F: the short bit of each channel's rise register (engine)
    input  wire [     N-1:0] et_fshb,    // F: ... and of its fall register
    input  wire [     N-1:0] ash,        // F: AGE[ch] <= SHORT[ch] (the level an edge now would end is short)
    input  wire [  TS_W-1:0] now,        // W: the cycle counter (edge_ts's timestamps are its values)
    input  wire [   6*N-1:0] twin_r,     // W: TWIN[ch][rise] at [6*ch +: 6] (image configuration)
    input  wire [   6*N-1:0] twin_f,     // W: TWIN[ch][fall]

    output wire              S,          // the queue holds a snapshot
    output reg               valid,      // a snapshot was taken since the RUN started
    output wire [       1:0] epoch,      // the head's epoch
    output wire              lost_now,   // a capture found the queue full
    output reg               poison,
    output wire              inv_v,      // a capture took a slot this cycle ...
    output wire [       1:0] inv_e,      // ... with this epoch
    // the head (the released head after a REL that emptied the queue)
    output wire [N*TS_W-1:0] sn_rts,
    output wire [N*TS_W-1:0] sn_fts,
    output wire [     N-1:0] sn_rstale,
    output wire [     N-1:0] sn_fstale,
    output wire [     N-1:0] sn_missed,
    output wire [     N-1:0] sn_last,    // 1: the last edge latched was a fall
    output wire [     N-1:0] sn_ord_r,   // rise is order-ambiguous with the trigger
    output wire [     N-1:0] sn_ord_f,
    output wire [     N-1:0] sn_level,   // E2: the level after every edge the snapshot holds
    output wire [     N-1:0] sn_tm_r,    // E2: the trigger edges (reported in r)
    output wire [     N-1:0] sn_tm_f,
    output wire [     N-1:0] sn_am_r,    // E2: the edges the trigger was armed for in r
    output wire [     N-1:0] sn_am_f,
    output wire [     N-1:0] sn_rseen,   // M: SEEN, copied with the entry
    output wire [     N-1:0] sn_fseen,
    output wire [  TS_W-1:0] sn_r,       // M: the head's trigger report cycle (its trigger edges' timestamp)
    output wire [     N-1:0] sn_rshb,    // F: the head's short bits (rise / fall registers) ...
    output wire [     N-1:0] sn_fshb,
    output wire [     N-1:0] sn_open,    // F: ... and its OPEN mask
    output wire              sn_w        // W: flag W of the head (its trigger edge is close to another channel's edge)
`ifdef FORMAL
    ,
    output wire [       1:0] f_cap_stage,
    output wire [     N-1:0] f_tm_r,
    output wire [     N-1:0] f_tm_f,
    output wire [       1:0] f_n,        // entries queued
    output wire              f_cap_ok,   // a capture takes a slot this cycle ...
    output wire              f_to_q1,    // ... the second one (else the head)
    output wire [2*N*TS_W+13*N-1:0] f_q1,  // the second entry, laid out as the head
    output wire [6*N-1:0] f_hist,        // the report history {h3_f, h3_r, h2_f, h2_r, h1_f, h1_r}
    output wire [N-1:0] f_q1_open        // the second entry's OPEN mask (F)
`endif
);

  localparam integer EW = 2 * N * TS_W + 13 * N;  // one entry

  reg [1:0] cap_stage;  // 0 idle; 1 in r+1; 2 in r+2 (capture)
  reg [N-1:0] tm_r, tm_f;  // the trigger edges reported in r (every triggering edge reported in r)
  reg [N-1:0] am_r, am_f;  // the edges armed in r (E2)
  // report-pulse history: h1 = last cycle, h2 = 2 cycles ago, h3 = 3 cycles ago
  reg [N-1:0] h1_r, h1_f, h2_r, h2_f, h3_r, h3_f;
  reg [EW-1:0] hd, q1;  // the head and the second entry
  reg q1_gap;  // a capture was lost between the head's capture and q1's
  reg gap_pend;  // a capture was lost since the last capture that got a slot
  reg [1:0] n;  // entries queued, 0..2
  reg [1:0] ctr;  // the last capture's epoch
  reg rd_mark;  // RESYNC's read mark

  assign {sn_rts, sn_fts, sn_rstale, sn_fstale, sn_missed, sn_last, sn_ord_r, sn_ord_f,
          sn_level, sn_tm_r, sn_tm_f, sn_am_r, sn_am_f, sn_rseen, sn_fseen} = hd;
  // r: the OR of the head's trigger edges' timestamps (all equal r; see above)
  reg [TS_W-1:0] r_or;
  integer ri;
  always @(*) begin
    r_or = {TS_W{1'b0}};
    for (ri = 0; ri < N; ri = ri + 1)
      r_or = r_or | (sn_rts[ri*TS_W+:TS_W] & {TS_W{sn_tm_r[ri]}}) | (sn_fts[ri*TS_W+:TS_W] & {TS_W{sn_tm_f[ri]}});
  end
  assign sn_r = r_or;

  wire [N-1:0] hit_r = et_rise & trig_mr;  // armed edges reported this cycle
  wire [N-1:0] hit_f = et_fall & trig_mf;
  wire hit = arm && ((hit_r | hit_f) != {N{1'b0}});
  wire new_pending = hit && (cap_stage != 2'd1);
`ifdef SNAPSHOT_MUTANT_EARLY
  // Negative control for formal/engine.sby: capture one cycle early (at r + 1,
  // the v0.3 timing). The snapshot properties must FAIL when this is defined.
  wire capture = (cap_stage == 2'd1);
`else
  wire capture = (cap_stage == 2'd2);
`endif
  wire pop = rel && (n != 2'd0);
  wire [1:0] n1 = n - {1'b0, pop};  // entries left after this cycle's REL
  wire cap_ok = capture && !n1[1];  // (n1 < 2: a slot is free)
  assign lost_now = capture && n1[1];
  wire shift = rel && (n == 2'd2);  // q1 becomes the head
  wire cap_hd = cap_ok && (n1 == 2'd0);  // the capture becomes the head
  wire cap_q1 = cap_ok && (n1 == 2'd1);
  wire head_new = shift || cap_hd;
  wire head_gap = shift ? q1_gap : gap_pend;
  assign S = (n != 2'd0);
  assign epoch = ctr - {1'b0, n == 2'd2};
  assign inv_v = cap_ok;
  assign inv_e = ctr + 2'd1;

  // the entry a capture writes: edge_ts as latched at the end of r + 1, ORD from the history
  wire [EW-1:0] ent = {et_rise_ts, et_fall_ts, et_rise_stale, et_fall_stale, et_missed, et_last_fall,
                       h1_r | (h2_r & ~tm_r) | h3_r, h1_f | (h2_f & ~tm_f) | h3_f,
                       et_level3, tm_r, tm_f, am_r, am_f, et_rise_seen, et_fall_seen};

  // ISA v1 F: the taint records {rise short bits, fall short bits, OPEN}, next to hd / q1.
  // tc_close applies this cycle's edges to a record whose entry's latest kinds are `lst`.
  reg [3*N-1:0] hd_t, q1_t;
  wire [N-1:0] evc = et_rise | et_fall;  // channels reporting an edge this cycle
  function [3*N-1:0] tc_close(input [3*N-1:0] t, input [N-1:0] lst, input [N-1:0] ev, input [N-1:0] sh);
    reg [N-1:0] cl;
    begin
      cl = t[N-1:0] & ev;  // open levels this cycle's edges end
      tc_close = {t[3*N-1:2*N] | (cl & ~lst & sh), t[2*N-1:N] | (cl & lst & sh), t[N-1:0] & ~ev};
    end
  endfunction
  wire [3*N-1:0] ent_t = {et_rshb, et_fshb, {N{1'b1}}};
  wire [N-1:0] q1_last = q1[9*N+:N];  // (the entry's last_fall field: 9 N-bit fields follow it)
  wire [3*N-1:0] hd_t_d = tc_close(cap_hd ? ent_t : shift ? q1_t : hd_t,
                                   cap_hd ? et_last_fall : shift ? q1_last : sn_last, evc, ash);
  wire [3*N-1:0] q1_t_d = tc_close(cap_q1 ? ent_t : q1_t, cap_q1 ? et_last_fall : q1_last, evc, ash);
  assign {sn_rshb, sn_fshb, sn_open} = hd_t;

  // ISA v1 W: the before side, at acceptance. w_trig = the largest window of this
  // cycle's trigger edges; a channel's latest edge of either kind, not a trigger
  // channel, not stale, 2 .. w_trig cycles old: close.
  wire [N-1:0] chs_new = hit_r | hit_f;
  reg  [5:0] w_trig;
  reg        pw_d;
  integer wi;
  always @(*) begin
    w_trig = 6'd0;
    for (wi = 0; wi < N; wi = wi + 1) begin
      if (hit_r[wi] && twin_r[6*wi+:6] > w_trig) w_trig = twin_r[6*wi+:6];
      if (hit_f[wi] && twin_f[6*wi+:6] > w_trig) w_trig = twin_f[6*wi+:6];
    end
    pw_d = 1'b0;
    for (wi = 0; wi < N; wi = wi + 1)
      if (!chs_new[wi])
        pw_d = pw_d || w_before(now - et_rise_ts[wi*TS_W+:TS_W], et_rise_stale[wi], w_trig)
                    || w_before(now - et_fall_ts[wi*TS_W+:TS_W], et_fall_stale[wi], w_trig);
  end
  function w_before(input [TS_W-1:0] d, input stale, input [5:0] w);
    w_before = !stale && (d[TS_W-1:6] == {(TS_W - 6) {1'b0}}) && (d[5:0] >= 6'd2) && (d[5:0] <= w);
  endfunction
  // the after side: this cycle's edges mark a record whose trigger is `a` cycles
  // old (a >= 2) and whose trigger channels are `c`
  function w_mark(input [6:0] a, input [N-1:0] c, input [N-1:0] er, input [N-1:0] ef,
                  input [6*N-1:0] tr, input [6*N-1:0] tf);
    integer k;
    begin
      w_mark = 1'b0;
      for (k = 0; k < N; k = k + 1)
        if (!c[k]) w_mark = w_mark || (er[k] && a <= {1'b0, tr[6*k+:6]}) || (ef[k] && a <= {1'b0, tf[6*k+:6]});
    end
  endfunction
  reg pw;  // the pending trigger's before-side W (accepted in r, captured in r + 2)
  reg hd_w, q1_w;  // W of the head / of q1
  reg [6:0] hd_wa, q1_wa;  // their triggers' age (cycles since r), saturating at 127
  wire [N-1:0] hd_chs = sn_tm_r | sn_tm_f, q1_chs = q1[5*N+:N] | q1[4*N+:N];  // (the entry's tm_r / tm_f)
  wire ent_w = pw || w_mark(7'd2, tm_r | tm_f, et_rise, et_fall, twin_r, twin_f);
  wire q1_wm = q1_w || w_mark(q1_wa, q1_chs, et_rise, et_fall, twin_r, twin_f);
  wire hd_wm = hd_w || w_mark(hd_wa, hd_chs, et_rise, et_fall, twin_r, twin_f);
  wire [6:0] q1_wa1 = (&q1_wa) ? q1_wa : q1_wa + 7'd1, hd_wa1 = (&hd_wa) ? hd_wa : hd_wa + 7'd1;
  wire hd_w_d = cap_hd ? ent_w : shift ? q1_wm : hd_wm;
  wire [6:0] hd_wa_d = cap_hd ? 7'd3 : shift ? q1_wa1 : hd_wa1;
  wire q1_w_d = cap_q1 ? ent_w : q1_wm;
  wire [6:0] q1_wa_d = cap_q1 ? 7'd3 : q1_wa1;
  assign sn_w = hd_w;

  // next state (reset and RUN are applied after this, below)
  // The head and q1 (2 x EW = 360 flops at N = 4) are the widest loads of `rel`, and `rel`
  // arrives late: it is decoded from the instruction fetched this cycle (the slowest
  // path of run 48212126635, +0.83 ns: fetch -> REL -> pop / n1 / cap_hd -> 360 selects).
  // So both next values are computed from early signals only (n, capture, ent) for
  // rel = 0 and rel = 1, and `rel` picks one last: the same function as
  //   hd_d = cap_hd ? ent : shift ? q1 : hd,  q1_d = cap_q1 ? ent : q1
  // (checked equal to the old form by a Yosys equivalence check). With rel: n1 = n - (n != 0),
  // so the capture becomes the head when n <= 1, q1 when n == 2 (and q1 shifts up);
  // without rel: the head when n == 0, q1 when n == 1. (* keep *): synthesis must not fold
  // `rel` back into the selects.
  (* keep *) wire [EW-1:0] hd_d_rel = (capture && !n[1]) ? ent : (n == 2'd2) ? q1 : hd;
  (* keep *) wire [EW-1:0] hd_d_nor = (capture && n == 2'd0) ? ent : hd;
  (* keep *) wire [EW-1:0] q1_d_rel = (capture && n == 2'd2) ? ent : q1;
  (* keep *) wire [EW-1:0] q1_d_nor = (capture && n == 2'd1) ? ent : q1;
  wire [EW-1:0] hd_d = rel ? hd_d_rel : hd_d_nor;
  wire [EW-1:0] q1_d = rel ? q1_d_rel : q1_d_nor;
  wire q1_gap_d = cap_q1 ? gap_pend : q1_gap;
  wire gap_pend_d = lost_now || (gap_pend && !cap_ok);
  wire [1:0] n_d = n1 + {1'b0, cap_ok};
  wire [1:0] ctr_d = ctr + {1'b0, cap_ok};
  wire valid_d = valid || cap_ok;
  wire poison_d = (head_new && head_gap) || desync || (poison && !(resync && S && rd_mark));
  wire rd_mark_d = !rel && !head_new && (rd_mark || (rd && valid));
  wire [1:0] cap_stage_d = new_pending ? 2'd1 : (cap_stage == 2'd1) ? 2'd2 : 2'd0;
  wire clr = !rst_n || clear;

  always @(posedge clk) begin
    hd <= clr ? {EW{1'b0}} : hd_d;
    q1 <= clr ? {EW{1'b0}} : q1_d;
    hd_t <= clr ? {3 * N{1'b0}} : hd_t_d;
    pw <= !clr && (new_pending ? pw_d : pw);
    hd_w <= !clr && hd_w_d;
    q1_w <= !clr && q1_w_d;
    hd_wa <= clr ? 7'd127 : hd_wa_d;  // (127: no window open)
    q1_wa <= clr ? 7'd127 : q1_wa_d;
    q1_t <= clr ? {3 * N{1'b0}} : q1_t_d;
    q1_gap <= !clr && q1_gap_d;
    gap_pend <= !clr && gap_pend_d;
    n <= clr ? 2'd0 : n_d;
    ctr <= clr ? 2'd0 : ctr_d;
    valid <= !clr && valid_d;
    poison <= clr || poison_d;
    rd_mark <= !clr && rd_mark_d;
    cap_stage <= clr ? 2'd0 : cap_stage_d;
    tm_r <= clr ? {N{1'b0}} : new_pending ? hit_r : tm_r;
    tm_f <= clr ? {N{1'b0}} : new_pending ? hit_f : tm_f;
    am_r <= clr ? {N{1'b0}} : new_pending ? arm_mr : am_r;
    am_f <= clr ? {N{1'b0}} : new_pending ? arm_mf : am_f;
    {h3_r, h3_f, h2_r, h2_f} <= clr ? {4 * N{1'b0}} : {h2_r, h2_f, h1_r, h1_f};
    // h1 keeps recording during a RUN start (as before the split), not in reset
    h1_r <= rst_n ? et_rise : {N{1'b0}};
    h1_f <= rst_n ? et_fall : {N{1'b0}};
  end

`ifdef FORMAL
  assign f_cap_stage = cap_stage;
  assign f_tm_r = tm_r;
  assign f_tm_f = tm_f;
  assign f_n = n;
  assign f_cap_ok = cap_ok;
  assign f_to_q1 = cap_q1;
  assign f_q1 = q1;
  assign f_q1_open = q1_t[N-1:0];
  assign f_hist = {h3_f, h3_r, h2_f, h2_r, h1_f, h1_r};
`endif

`ifdef SNAPSHOT_PROPS
  // ===========================================================================
  // Snapshot properties (docs/isa-timing.md section 9), cycle level, with every
  // input free: proved by formal/engine.sby (task `snap`). The tick-level
  // lemma, that the snapshot holds every edge truly before the trigger and that
  // ORD-free edges truly came before it, is in formal/verdict_formal.sv.
  // (A separate define, so the tick-level harness doesn't pick these up.)
  // ===========================================================================
  reg [2:0] f_up;  // cycles since reset or clear ended (saturating)
  always @(posedge clk) f_up <= (!rst_n || clear) ? 3'd0 : (&f_up ? f_up : f_up + 3'd1);

  // "edge_ts state as of the end of cycle c" = what edge_ts latched at the clock
  // edge ending cycle c = the contents of its registers during cycle c + 1.
  // So during cycle c + 2, f_end_* holds the state as of the end of cycle c.
  reg [N*TS_W-1:0] f_end_rts, f_end_fts;
  reg [N-1:0] f_end_rstale, f_end_fstale, f_end_missed, f_end_last, f_end_level, f_end_rseen, f_end_fseen;
  always @(posedge clk) begin
    f_end_level <= et_level3;
    f_end_rseen <= et_rise_seen;
    f_end_fseen <= et_fall_seen;
    f_end_rts <= et_rise_ts;
    f_end_fts <= et_fall_ts;
    f_end_rstale <= et_rise_stale;
    f_end_fstale <= et_fall_stale;
    f_end_missed <= et_missed;
    f_end_last <= et_last_fall;
  end

  // f_r3: this is cycle r + 3, r = the cycle a trigger was accepted
  // (new_pending), and its capture in r + 2 took a slot. f_up >= 4: no reset
  // or clear in cycles r - 1 .. r + 2, so the report history back to r - 1 is real.
  reg f_np1, f_np2, f_np3;  // new_pending 1, 2, 3 cycles ago
  reg f_cap1, f_q1_1;  // cap_ok / cap_q1 last cycle
  always @(posedge clk) {f_np3, f_np2, f_np1, f_cap1, f_q1_1} <= {f_np2, f_np1, new_pending, cap_ok, cap_q1};
  wire f_r3 = (f_up >= 3'd4) && f_np3 && f_cap1;
  // the entry that capture wrote: the head, or q1 if one entry was left after that cycle's REL
  wire [EW-1:0] f_ent = f_q1_1 ? q1 : hd;
  wire [N*TS_W-1:0] fe_rts, fe_fts;
  wire [N-1:0] fe_rstale, fe_fstale, fe_missed, fe_last, fe_ord_r, fe_ord_f, fe_level, fe_tm_r, fe_tm_f, fe_am_r, fe_am_f;
  wire [N-1:0] fe_rseen, fe_fseen;
  assign {fe_rts, fe_fts, fe_rstale, fe_fstale, fe_missed, fe_last, fe_ord_r, fe_ord_f,
          fe_level, fe_tm_r, fe_tm_f, fe_am_r, fe_am_f, fe_rseen, fe_fseen} = f_ent;

  // Ghosts for poison (P), written from the spec, not from the RTL's registers:
  //   fg_lost  a capture was lost since the last capture that got a slot
  //   fg_hd / fg_q1  the gap of the head / of the second entry: fg_lost when it was captured
  //   fg_ok    a RESYNC succeeded since the head last changed
  reg fg_lost, fg_hd, fg_q1, fg_ok;
  always @(posedge clk) begin
    if (!rst_n || clear) {fg_lost, fg_hd, fg_q1, fg_ok} <= 4'd0;
    else begin
      fg_lost <= lost_now || (fg_lost && !cap_ok);
      if (cap_hd) fg_hd <= fg_lost;
      else if (shift) fg_hd <= fg_q1;
      if (cap_q1) fg_q1 <= fg_lost;
      fg_ok <= !head_new && (fg_ok || (resync && S && rd_mark));
    end
  end
  // ghost read mark: a TSGET while a snapshot exists, since the last REL and the last head change
  reg fg_rd;
  always @(posedge clk) fg_rd <= !(!rst_n || clear) && !rel && !head_new && (fg_rd || (rd && valid));

  integer fc;
  always @(posedge clk) begin
    if (rst_n && f_up != 3'd0) begin
      // -- (snapshot lemma, per entry) a trigger reported in r is captured once,
      //    as the edge_ts state as of the END OF CYCLE r + 1, into the queue's
      //    free slot, and is visible in r + 3
      if (f_r3) begin
        // (during r + 3, f_end_* = the edge_ts state as of the end of r + 1)
        assert (fe_rts == f_end_rts && fe_fts == f_end_fts);
        assert (fe_rstale == f_end_rstale && fe_fstale == f_end_fstale);
        assert (fe_missed == f_end_missed && fe_last == f_end_last);
        // -- (E2) the level after every edge it holds, the trigger edges reported
        //    in r and the edges armed in r are copied with the entry
        assert (fe_level == f_end_level);
        assert (fe_tm_r == $past(et_rise & trig_mr, 3) && fe_tm_f == $past(et_fall & trig_mf, 3));
        assert (fe_am_r == $past(arm_mr, 3) && fe_am_f == $past(arm_mf, 3));
        // -- (M) the SEEN bits as of the end of r + 1 are copied with the entry
        assert (fe_rseen == f_end_rseen && fe_fseen == f_end_fseen);
        assert (S && valid && ctr == $past(ctr) + 2'd1);
        // its epoch: the head's if it went to the head, else the head's + 1
        assert (f_q1_1 ? (n == 2'd2 && epoch + 2'd1 == ctr) : (n == 2'd1 && epoch == ctr));
        // -- ORD is set exactly on the edges reported in r - 1, r or r + 1,
        //    except the trigger edge itself (its own report in r)
        for (fc = 0; fc < N; fc = fc + 1) begin
          assert (fe_ord_r[fc] == ($past(et_rise[fc], 2) ||
                                   ($past(et_rise[fc], 3) && !$past(trig_mr[fc], 3)) ||
                                   $past(et_rise[fc], 4)));
          assert (fe_ord_f[fc] == ($past(et_fall[fc], 2) ||
                                   ($past(et_fall[fc], 3) && !$past(trig_mf[fc], 3)) ||
                                   $past(et_fall[fc], 4)));
        end
      end
      // -- queue constancy (Q): the head changes only when a capture takes the
      //    empty queue or a REL moves q1 into it, unchanged; q1 only when a
      //    capture takes it; the count moves by REL and captures only
      if (!$past(clear)) begin
        if (!$past(head_new)) assert (hd == $past(hd));
        if ($past(shift)) assert (hd == $past(q1));
        if (!$past(cap_q1)) assert (q1 == $past(q1));
        assert (n == $past(n) - {1'b0, $past(rel && n != 2'd0)} + {1'b0, $past(cap_ok)});
        assert (ctr == $past(ctr) + {1'b0, $past(cap_ok)});
        if ($past(S) && !$past(rel)) assert (S);
        // the released head stays readable (F6): a REL that empties the queue keeps it
        if ($past(rel && n == 2'd1) && !$past(cap_ok)) assert (!S && hd == $past(hd) && epoch == $past(epoch));
      end
      assert (n <= 2'd2 && S == (n != 2'd0) && epoch == ctr - {1'b0, n == 2'd2});
      if (!valid) assert (n == 2'd0 && ctr == 2'd0);
      // -- a capture happens only 2 cycles after an accepted trigger; a
      //    trigger is accepted whenever no capture is in its r + 1 cycle
      if (capture) assert ($past(new_pending, 2) || f_up < 3'd2);
      assert (new_pending == (hit && cap_stage != 2'd1));
      // -- LOST (redefined): exactly a capture that finds no slot after this cycle's REL
      assert (lost_now == (capture && n - {1'b0, rel && n != 2'd0} == 2'd2));
      // -- poison (P): a lost capture poisons exactly when the snapshot after
      //    the gap becomes the head (and from then on until a RESYNC after
      //    reading it); poison rises only by RUN, DESYNC or that, and falls only
      //    by a RESYNC while S and the read mark
      assert (q1_gap == fg_q1 && gap_pend == fg_lost && rd_mark == fg_rd);
      if (S && fg_hd && !fg_ok) assert (poison);
      if (!$past(clear)) begin
        if (poison && !$past(poison)) assert ($past(desync) || $past(head_new && head_gap));
        if (!poison && $past(poison)) assert ($past(resync && S && rd_mark));
        if ($past(head_new) && $past(head_gap)) assert (poison);
      end
      // -- RESYNC needs the read mark: a TSGET of the head since the last REL
      //    and since the head last changed (REL clears it: the epoch hazard)
      if ($past(rel)) assert (!rd_mark);
      if (rd_mark) assert (valid);
    end
    if (rst_n && $past(clear)) assert (poison && !S && !valid && !rd_mark);
  end

  always @(posedge clk) begin
    if (rst_n && f_up != 3'd0) begin
      cover (f_r3 && fe_ord_r[0] && !$past(et_rise[0], 3));  // ORD from r - 1 or r + 1
      cover (f_r3 && $past(et_rise[0], 3) && !fe_ord_r[0]);  // the trigger edge, not ORD
      cover (f_r3 && fe_ord_f[1]);
      cover (f_r3 && f_q1_1);  // a capture into the second slot
      cover (f_r3 && f_q1_1 && fe_tm_r[0] && fe_tm_f[1] && (fe_am_f & ~fe_tm_f) != {N{1'b0}} && fe_level[2]);  // E2 fields in q1
      cover (lost_now);  // the queue is full
      cover ($past(shift) && poison && !$past(poison));  // a gap poisons when its snapshot becomes the head
      cover (!poison && $past(poison));  // RESYNC after a read
      cover ($past(sn_open[0]) && !sn_open[0] && sn_fshb[0] && !$past(sn_fshb[0]) && !$past(head_new));  // F: a short level closed
    end
  end

  // -- ISA v1 W (slice 8), P-W2 (the fifth review's finding 1, relation 2). Ghosts:
  //    `now` counts cycles (assumed here, where it is free), f_pr / f_hr / f_qr are
  //    the cycle the pending / head / q1 trigger was accepted (r), so the head's
  //    window age f_hage = now - r is measured without the hardware's counter.
  //    While the head stays: an edge of a channel that is not one of its trigger
  //    channels, reported in cycle k with the head's age 2 .. TWIN[ch][dir], makes
  //    W 1 in k + 1 (the register a BR in k + 1 reads); W never falls, and rises
  //    only so. The hardware age equals the ghost age until it saturates.
  reg f_nv = 1'b0;
  reg [TS_W-1:0] f_pr, f_hr, f_qr;
  always @(posedge clk) begin
    f_nv <= 1'b1;
    if (f_nv) assume (now == $past(now) + {{(TS_W - 1) {1'b0}}, 1'b1});
    if (new_pending) f_pr <= now;
    if (cap_hd) f_hr <= f_pr; else if (shift) f_hr <= f_qr;
    if (cap_q1) f_qr <= f_pr;
  end
  wire [TS_W-1:0] f_hage = now - f_hr;
  reg f_win;  // an edge in the head's window this cycle
  integer fw;
  always @(*) begin
    f_win = 1'b0;
    for (fw = 0; fw < N; fw = fw + 1)
      if (!hd_chs[fw] && f_hage >= 2 && f_hage < 64)
        f_win = f_win || (et_rise[fw] && f_hage[5:0] <= twin_r[6*fw+:6]) || (et_fall[fw] && f_hage[5:0] <= twin_f[6*fw+:6]);
  end
  always @(posedge clk) begin
    // the ages: the pending trigger is 1 / 2 cycles old in the capture pipeline,
    // the head's and q1's hardware ages equal the ghosts' until they saturate
    if (rst_n && f_nv) begin
      if (cap_stage == 2'd1) assert (now - f_pr == {{(TS_W - 1) {1'b0}}, 1'b1});
      if (cap_stage == 2'd2) assert (now - f_pr == {{(TS_W - 2) {1'b0}}, 2'd2});
      if (valid && hd_wa != 7'd127) assert (f_hage == {{(TS_W - 7) {1'b0}}, hd_wa});
      if (n == 2'd2 && q1_wa != 7'd127) assert (now - f_qr == {{(TS_W - 7) {1'b0}}, q1_wa});
    end
    if (rst_n && f_up >= 3'd4 && valid && !$past(head_new) && $past(valid)) begin
      if ($past(f_win && hd_wa != 7'd127)) assert (sn_w);
      if ($past(sn_w)) assert (sn_w);
      if (sn_w && !$past(sn_w)) assert ($past(f_win));
    end
  end

  // -- ISA v1 F (slice 7): the head's taint record, from the spec's rule (ISA-V1-DIFF 2.F,
  //    hardware): a capture copies the 8 short bits with OPEN = 1 for every channel, and an edge
  //    reported in the capture cycle already closes its channel; afterwards, while the head stays,
  //    OPEN[ch] falls exactly when ch reports an edge, never rises, and a short bit rises only
  //    there: the bit of ch's latest kind, when the level that edge ends was short (ash).
  always @(posedge clk) begin
    if (rst_n && f_up != 3'd0) begin
      if ($past(cap_hd))
        assert (sn_open == ~$past(evc) &&
                sn_rshb == ($past(et_rshb) | ($past(evc & ash) & ~$past(et_last_fall))) &&
                sn_fshb == ($past(et_fshb) | ($past(evc & ash) & $past(et_last_fall))));
      if (!$past(head_new)) begin
        assert (sn_open == ($past(sn_open) & ~$past(evc)));
        assert (sn_rshb == ($past(sn_rshb) | ($past(sn_open & evc & ash) & ~sn_last)));
        assert (sn_fshb == ($past(sn_fshb) | ($past(sn_open & evc & ash) & sn_last)));
      end
    end
  end
`endif

endmodule

`default_nettype wire
