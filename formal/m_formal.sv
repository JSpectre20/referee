// Formal harness: ISA v1 M (an old timestamp is an answer, the SEEN rule, the
// pre-RUN order test) is sound against the CURRENT source of a judge channel,
// with the judge-channel mux free while halted (ISA-V1-DIFF 2.M, 2.V M2-M6).
//
// It is the tick-level harness of formal/verdict_formal.sv (the same time
// model, src/edge_ts.v and src/snapshot.v, the same invariants for the edges),
// scaled down, plus:
//   - a run state: halted, a RUN check of CHK cycles whose last cycle is the
//     start (start_core: edge_ts's SEEN bits and the snapshot queue clear),
//     running; RUN and HALT are free inputs. The snapshot is armed only while
//     running, and the judging happens only while running;
//   - pin 0 is a judge channel behind the mux. The mux may change (a free input)
//     only while halted, as global word 6 can be written only while every engine
//     is halted. Pin 0's level (the pad) is free; a change of it in a tick with no
//     mux change is an edge of the CURRENT source; a mux change hands the channel
//     to a source whose history is unknown: its last rise and its last fall are
//     free values at or before the change (or never). The ghosts cur_r / cur_f
//     count the ticks since the current source's last rise / fall;
//   - pin 1 is the trigger (`trig CH1, rise`). In the cycle a snapshot becomes
//     visible (r + 3) the harness judges pin 0's held rise X to its held fall Y
//     (Y - X, as `tsget X, 0, rise; tsget Y, 0, fall; judge`), with the engine's
//     tags (src/engine.v: F, O, OLD-OK, YOUNG, SEEN) and its M rule, once as a
//     REPORTING JUDGE and once as a FLAG JUDGE (J), against the current source's
//     true interval: from its last rise to its last fall at or before the
//     trigger, in ticks (an edge that never happened is infinitely early).
//
// Scaled constants (the chip's in brackets): timestamps TS_W = 6 bits, Q = 16
// cycles [16 bits, 16,384], M_SPAN = Q / 2 = 8 [8,192], PRE_SPAN = PRE = 6 [64],
// the RUN check CHK = 10 cycles [8 + P + 39 >= 111]. What the argument needs:
// PRE <= CHK - 4 (an edge latched before the mux change, at most 3 cycles after
// it, is at least CHK - 4 cycles before an edge latched in or after the start
// cycle: [108 >= 64]), PRE < Q, u = 2 < M_SPAN. And for the cases to be reachable at all: a
// level lasts at least 4 cycles (the edge_ts precondition), so M_SPAN - u and
// PRE must exceed that (else the margin of YOUNG and the exact pre-RUN case
// would hold or be empty by the precondition alone, as they did at TS_W = 5).
//
// Proved (task m4: K = 4 ticks per cycle; m8: K = 8):
//   M2  stale at the end of a cycle => no edge of that kind latched in the last
//       Q cycles (on the pad ghosts: the held edge is at least Q cycles old)
//   M3  the snapshot's r (src/snapshot.v sn_r: the OR of its trigger edges'
//       timestamps) is the trigger's report cycle; YOUNG as the engine computes it
//   M4  X old (stale, SEEN, not missed) and Y young (SEEN), neither ORD, one
//       capture => the true interval exceeds (M_SPAN - u) cycles; the mirror
//   M5  every PASS / VIOLATION of the reporting JUDGE is sound against the
//       current source (the SEEN rule: a not-SEEN end is flagged)
//   M6  every PASS / VIOLATION of the flag JUDGE is sound against the current
//       source (a pre-RUN end only as "at least PRE cycles before" unless fresh
//       and |m| < PRE)
// Negative controls (EXPECTED TO FAIL, NC):
//   1  m_young    YOUNG = fresh (no Q / 2 margin): M4 / M5 fail
//   2  m_mux      no SEEN rule (a reporting JUDGE uses a pre-RUN end): M5 fails
//                 (the review's m_mux.py: another source's edge)
//   3  m_jexact   the flag JUDGE takes a fresh not-SEEN end as exact: M6 fails
`default_nettype none

module m_formal #(
    parameter integer K_W   = 2,  // K = 4 ticks per chip cycle
    parameter integer TS_W  = 6,  // timestamp width: Q = 16 cycles, M_SPAN = 8
    parameter integer U_CYC = 2,  // the uncertainty u, cycles
    parameter integer CHK   = 10, // the RUN check, cycles (its last cycle is the start)
    parameter integer PRE   = 6,  // PRE_SPAN, cycles
    parameter integer NC    = 0   // negative control (see above); 0 = the design
) ();
  localparam integer K = 1 << K_W;
  localparam integer TW = TS_W + K_W + 2;  // tick counters (two bits spare)
  localparam integer N_W = TS_W + K_W;  // bound width, ticks (signed: one more bit)
  localparam integer H = 4 * K + 2;  // the edge_ts precondition: ticks between changes of one pin
  localparam integer QC = 1 << (TS_W - 2);  // Q, cycles
  localparam integer MSPAN = QC / 2;  // M_SPAN, cycles
  localparam [TW-1:0] SAT = {TW{1'b1}};

  // ---------------------------------------------------------------------------
  // Clocks and reset (as formal/verdict_formal.sv)
  // ---------------------------------------------------------------------------
  reg [K_W-1:0] ph = 0;
  always @($global_clock) ph <= ph + 1'b1;
  reg clk = 1'b0;  // high during the tick with ph == 0: the first tick of a chip cycle
  always @($global_clock) clk <= (ph == K - 1);
  reg rst_n = 1'b0;
  always @($global_clock) if (clk) rst_n <= 1'b1;
  reg [TS_W-1:0] now;
  always @(posedge clk) now <= now + 1'b1;
  reg [7:0] since_rst;
  always @($global_clock) since_rst <= !rst_n ? 8'd0 : (&since_rst ? since_rst : since_rst + 1'b1);

  // ---------------------------------------------------------------------------
  // Run state (chip cycles): halted -> RUN check (CHK cycles) -> running
  // ---------------------------------------------------------------------------
  localparam [1:0] HALTED = 2'd0, CHECK = 2'd1, RUN = 2'd2;
  (* anyseq *) reg go, stop;
  reg [1:0] st;
  reg [3:0] chk;
  wire start = (st == CHECK) && (chk == CHK - 1);  // the last check cycle: start_core
  wire running = (st == RUN);
  always @(posedge clk) begin
    if (!rst_n) begin
      st  <= HALTED;
      chk <= 4'd0;
    end else if (st == HALTED) begin
      if (go) begin
        st  <= CHECK;
        chk <= 4'd0;
      end
    end else if (stop) st <= HALTED;
    else if (st == CHECK) begin
      if (start) st <= RUN;
      else chk <= chk + 4'd1;
    end
  end
  always @(*) assume (st != 2'd3);

  // ---------------------------------------------------------------------------
  // The outside world: pin 0 (behind the mux), pin 1 (the trigger)
  // ---------------------------------------------------------------------------
  (* anyseq *) reg [1:0] tp;  // levels (3 ticks ahead of the pins): pin 0 is the mux's output
  (* anyseq *) reg [1:0] coin;
  (* anyseq *) reg mchg;  // the mux changes in this tick (pin 0 now shows another source)
  (* anyseq *) reg [TW-1:0] v_r, v_f;  // that source's last rise / fall: ticks ago (SAT: never)
  reg [1:0] tp1, tp2, tp3;
  always @($global_clock) {tp3, tp2, tp1} <= {tp2, tp1, tp};
  reg [7:0] age[0:1];
  genvar i;
  generate
    for (i = 0; i < 2; i = i + 1) begin : g_pin
      wire chg = (tp[i] != tp1[i]);
      always @($global_clock) age[i] <= !rst_n ? 8'hff : chg ? 8'd1 : (&age[i] ? age[i] : age[i] + 1'b1);
      always @(*) if (chg) assume (rst_n && since_rst >= 6 * K && age[i] >= H);
      always @(*) if (!rst_n) assume (!chg);
    end
  endgenerate
  // the mux changes only while halted (global word 6 is written only then); its
  // step on pin 0 obeys the hold precondition like any other change (assumed)
  always @(*) if (mchg) assume (rst_n && st == HALTED && since_rst >= 6 * K);
  always @(*) assume (v_r != 0 && v_f != 0);  // at or before the change

  reg [1:0] din;
  wire [1:0] near = (tp3 ^ tp2) | (tp2 ^ tp1) | (tp1 ^ tp);
  always @($global_clock) if (ph == K - 2) din <= tp2 ^ (near & coin);

  // ---------------------------------------------------------------------------
  // Design under test: edge_ts (SEEN cleared by the start) and the snapshot queue
  // ---------------------------------------------------------------------------
  wire [1:0] rise, fall, level, toggled, rise_stale, fall_stale, missed, last_fall, rise_seen, fall_seen;
  wire [2*TS_W-1:0] rise_ts, fall_ts;
  wire [1:0] f_warm, f_s1, f_s2, f_s3;
  edge_ts #(
      .N(2), .TS_W(TS_W)
  ) dut (
      .clk(clk), .rst_n(rst_n), .pins(din), .now(now), .clear({2{start}}),
      .level(level), .level3(), .rise(rise), .fall(fall),
      .rise_ts(rise_ts), .fall_ts(fall_ts), .toggled(toggled),
      .rise_stale(rise_stale), .fall_stale(fall_stale), .missed(missed), .last_fall(last_fall),
      .rise_seen(rise_seen), .fall_seen(fall_seen),
      .f_warm(f_warm), .f_s1(f_s1), .f_s2(f_s2), .f_s3(f_s3)
  );

  (* anyseq *) reg rel, rd, resync, desync;
  wire S, s_valid, lost_now, poison, inv_v, f_cap_ok, f_to_q1;
  wire [1:0] epoch, f_cap_stage, f_tm_r, f_tm_f, inv_e, f_n;
  wire [2*TS_W-1:0] q_rts, q_fts;
  wire [1:0] q_rstale, q_fstale, q_missed, q_last, q_ord_r, q_ord_f, q_level, q_tm_r, q_tm_f, q_am_r, q_am_f;
  wire [1:0] q_rseen, q_fseen;
  wire [TS_W-1:0] q_r;
  wire [2*2*TS_W+13*2-1:0] f_q1;
  snapshot #(
      .N(2), .TS_W(TS_W)
  ) snap (
      .clk(clk), .rst_n(rst_n), .clear(start), .arm(running), .trig_mr(2'b10), .trig_mf(2'b00),
      .arm_mr(2'b10), .arm_mf(2'b00), .rel(rel),
      .rd(rd), .resync(resync), .desync(desync),
      .et_rise(rise), .et_fall(fall), .et_rise_ts(rise_ts), .et_fall_ts(fall_ts),
      .et_rise_stale(rise_stale), .et_fall_stale(fall_stale), .et_missed(missed), .et_last_fall(last_fall),
      .et_level3(f_s3), .et_rise_seen(rise_seen), .et_fall_seen(fall_seen),
      .et_rshb(2'b00), .et_fshb(2'b00), .ash(2'b00),  // F (slice 7): no taint in this harness
      .now({TS_W{1'b0}}), .twin_r(12'd0), .twin_f(12'd0),  // W (slice 8): no windows in this harness
      .S(S), .valid(s_valid), .epoch(epoch), .lost_now(lost_now), .poison(poison), .inv_v(inv_v), .inv_e(inv_e),
      .sn_rts(q_rts), .sn_fts(q_fts), .sn_rstale(q_rstale), .sn_fstale(q_fstale),
      .sn_missed(q_missed), .sn_last(q_last), .sn_ord_r(q_ord_r), .sn_ord_f(q_ord_f),
      .sn_level(q_level), .sn_tm_r(q_tm_r), .sn_tm_f(q_tm_f), .sn_am_r(q_am_r), .sn_am_f(q_am_f),
      .sn_rseen(q_rseen), .sn_fseen(q_fseen), .sn_r(q_r), .sn_rshb(), .sn_fshb(), .sn_open(), .sn_w(),
      .f_cap_stage(f_cap_stage), .f_tm_r(f_tm_r), .f_tm_f(f_tm_f), .f_n(f_n), .f_cap_ok(f_cap_ok),
      .f_to_q1(f_to_q1), .f_q1(f_q1)
  );
  reg cap_q, q1_q;  // a capture took a slot in the previous chip cycle; it was q1
  always @(posedge clk) {cap_q, q1_q} <= {rst_n && f_cap_ok, f_to_q1};
  // the entry captured last cycle
  wire [2*TS_W-1:0] sn_rts, sn_fts;
  wire [1:0] sn_rstale, sn_fstale, sn_missed, sn_last, sn_ord_r, sn_ord_f, sn_level, sn_tm_r, sn_tm_f, sn_am_r, sn_am_f;
  wire [1:0] sn_rseen, sn_fseen;
  assign {sn_rts, sn_fts, sn_rstale, sn_fstale, sn_missed, sn_last, sn_ord_r, sn_ord_f, sn_level, sn_tm_r, sn_tm_f,
          sn_am_r, sn_am_f, sn_rseen, sn_fseen} = q1_q ? f_q1 :
      {q_rts, q_fts, q_rstale, q_fstale, q_missed, q_last, q_ord_r, q_ord_f, q_level, q_tm_r, q_tm_f, q_am_r, q_am_f,
       q_rseen, q_fseen};
  // r of that entry (the same OR of its trigger edges' timestamps as sn_r)
  wire [TS_W-1:0] sn_r = (sn_rts[0+:TS_W] & {TS_W{sn_tm_r[0]}}) | (sn_rts[TS_W+:TS_W] & {TS_W{sn_tm_r[1]}}) |
                         (sn_fts[0+:TS_W] & {TS_W{sn_tm_f[0]}}) | (sn_fts[TS_W+:TS_W] & {TS_W{sn_tm_f[1]}});

  // ---------------------------------------------------------------------------
  // Ghosts (ticks): the pad's edges, the current source's edges, the mux, the start
  // ---------------------------------------------------------------------------
  wire rise0_now = tp[0] & ~tp1[0], fall0_now = ~tp[0] & tp1[0];
  wire rise1_now = tp[1] & ~tp1[1];
  wire src_rise = rise0_now && !mchg, src_fall = fall0_now && !mchg;  // an edge of the current source

  function automatic [TW-1:0] inc(input [TW-1:0] x);
    inc = (x == SAT) ? SAT : x + 1'b1;
  endfunction
  function automatic [TW:0] sadd(input [TW-1:0] a, input [TW-1:0] b);  // a + b, saturating at SAT
    sadd = ({1'b0, a} + {1'b0, b} >= {1'b0, SAT}) ? {1'b0, SAT} : {1'b0, a} + {1'b0, b};
  endfunction

  reg [TW-1:0] since_r0, since_r0p, since_f0, since_f0p;  // the pad's last / previous rise, fall
  reg [TW-1:0] since_r1;  // pin 1's last rise
  reg [TW-1:0] since_mchg;  // the last mux change (reset counts as one)
  reg [TW-1:0] cur_r, cur_f;  // the current source's last rise / fall (SAT: never, or long ago)
  reg [TW-1:0] since_start;  // ticks since the end of the last start cycle (SAT: none)
  reg pend_r0, pend_f0, pend_r1, seen_r0, seen_f0;
  // at the trigger (pin 1's last rise): the current source's last rise / fall
  // and the pad's, at or before it, in ticks before it
  reg [TW-1:0] tr_r, tr_f, xr, xf, xm;  // (xm: the mux's age at the trigger)
  reg pre_r, pre_f;  // the pad had risen / fallen at or before the trigger

  always @($global_clock) begin
    since_r0 <= !rst_n ? SAT : rise0_now ? 1 : inc(since_r0);
    since_r0p <= !rst_n ? SAT : rise0_now ? ((seen_r0 || pend_r0) ? inc(since_r0) : SAT) : inc(since_r0p);
    since_f0 <= !rst_n ? SAT : fall0_now ? 1 : inc(since_f0);
    since_f0p <= !rst_n ? SAT : fall0_now ? ((seen_f0 || pend_f0) ? inc(since_f0) : SAT) : inc(since_f0p);
    since_r1 <= !rst_n ? SAT : rise1_now ? 1 : inc(since_r1);
    since_mchg <= (!rst_n || mchg) ? 1 : inc(since_mchg);
    cur_r <= (!rst_n || mchg) ? v_r : src_rise ? 1 : inc(cur_r);
    cur_f <= (!rst_n || mchg) ? v_f : src_fall ? 1 : inc(cur_f);
    since_start <= !rst_n ? SAT : (ph == K - 1 && start) ? 0 : inc(since_start);
    if (!rst_n) begin
      {pre_r, pre_f} <= 2'b00;
      {tr_r, tr_f, xr, xf, xm} <= {5{SAT}};
    end else if (rise1_now) begin
      tr_r <= src_rise ? 0 : cur_r;
      tr_f <= src_fall ? 0 : cur_f;
      xr <= rise0_now ? 0 : since_r0;
      xf <= fall0_now ? 0 : since_f0;
      xm <= mchg ? 0 : since_mchg;
      pre_r <= rise0_now || seen_r0 || pend_r0;
      pre_f <= fall0_now || seen_f0 || pend_f0;
    end
    if (!rst_n) {pend_r0, pend_f0, pend_r1, seen_r0, seen_f0} <= 5'd0;
    else begin
      if (rise0_now) pend_r0 <= 1'b1;
      else if (rise[0]) pend_r0 <= 1'b0;
      if (fall0_now) pend_f0 <= 1'b1;
      else if (fall[0]) pend_f0 <= 1'b0;
      if (rise1_now) pend_r1 <= 1'b1;
      else if (rise[1]) pend_r1 <= 1'b0;
      if (rise[0]) seen_r0 <= 1'b1;
      if (fall[0]) seen_f0 <= 1'b1;
    end
  end

  // ---------------------------------------------------------------------------
  // The engine's tags and M rule (src/engine.v, TSGET and JUDGE issue), scaled
  // ---------------------------------------------------------------------------
  wire [TS_W-1:0] X = sn_rts[0+:TS_W], Y = sn_fts[0+:TS_W];
  wire fx = sn_rstale[0] | sn_missed[0], fy = sn_fstale[0] | sn_missed[0];  // F (valid: a capture)
  wire ox = sn_ord_r[0], oy = sn_ord_f[0];
  wire kx = sn_rstale[0] & ~sn_missed[0], ky = sn_fstale[0] & ~sn_missed[0];  // OLD-OK
  wire nx = sn_rseen[0], ny = sn_fseen[0];  // SEEN
  wire [TS_W-1:0] age_x = sn_r + 1'b1 - X, age_y = sn_r + 1'b1 - Y;
  wire gx = !fx && ((NC == 1) ? 1'b1 : (age_x < MSPAN));  // YOUNG (NC 1: = fresh)
  wire gy = !fy && ((NC == 1) ? 1'b1 : (age_y < MSPAN));
  wire signed [TS_W-1:0] d = Y - X;
  wire big = (d >= PRE) || (d <= -PRE);

  // one JUDGE (flagj: a flag JUDGE): -> m, one-sided, invalid (engine.v jm_*)
  function automatic [TS_W+1:0] mrule(input flagj);
    reg pos, neg, side, rule, j1, pre64, ffx, ffy;
    reg [TS_W-1:0] m;
    begin
      pos = !ox && !oy && kx && (nx || flagj) && gy && ny;
      neg = !ox && !oy && !pos && ky && (ny || flagj) && gx && nx;
      side = pos || neg;
      rule = !side && !(NC == 2 && !flagj);  // (NC 2: a reporting JUDGE without the SEEN rule)
      j1 = flagj && (nx ^ ny) && !fx && !fy && !ox && !oy;
      pre64 = rule && j1 && big && (NC != 3);
      ffx = !side && (fx || (rule && !j1 && !nx));
      ffy = !side && (fy || (rule && !j1 && !ny));
      m = pos ? (nx ? MSPAN : PRE) : neg ? -(ny ? MSPAN : PRE) : pre64 ? (d[TS_W-1] ? -PRE : PRE) : d;
      mrule = {m, side || pre64, ffx || ffy || ox || oy};
    end
  endfunction
  wire [TS_W+1:0] jr = mrule(1'b0), jf = mrule(1'b1);

  (* anyconst *) reg signed [N_W:0] n_r, n_f;  // the bounds, ticks (signed)
  (* anyconst *) reg max_r, max_f;
  wire pass_r, viol_r, pass_f, viol_f;
  verdict #(
      .M_W(TS_W), .FRAC_W(K_W), .N_W(N_W + 1), .WD_W(1), .U_FX(U_CYC * K), .SHARP(1)
  ) v_rep (
      .m(jr[TS_W+1:2]), .n_lo(n_r), .width(1'b0), .is_max(max_r), .invalid(jr[0]), .onesided(jr[1]),
      .pass(pass_r), .violation(viol_r)
  );
  verdict #(
      .M_W(TS_W), .FRAC_W(K_W), .N_W(N_W + 1), .WD_W(1), .U_FX(U_CYC * K), .SHARP(1)
  ) v_flag (
      .m(jf[TS_W+1:2]), .n_lo(n_f), .width(1'b0), .is_max(max_f), .invalid(jf[0]), .onesided(jf[1]),
      .pass(pass_f), .violation(viol_f)
  );

  // the true interval T = (last fall) - (last rise) of the current source, in
  // ticks: tr_r - tr_f. A rise that never happened (or more than SAT ticks ago)
  // is at least SAT ticks back: T >= tr_r - tr_f is then still a lower bound, so
  // a claim that T is LARGE needs only the fall known (tr_f != SAT), one that T
  // is SMALL only the rise (tr_r != SAT).
  wire signed [TW+1:0] T = $signed({2'b00, tr_r}) - $signed({2'b00, tr_f});
  wire signed [TW+1:0] NR = n_r, NF = n_f;
  wire judge = rst_n && cap_q && running;
  // the snapshot lemma's distances (formal/verdict_formal.sv): D = (timestamp, in ticks) - (tick of the
  // pad's last edge of that kind at or before the trigger)
  localparam integer LDMIN = K + 2, LDMAX = 2 * K + 4;
  localparam integer LGW = TS_W + K_W;
  wire [LGW-1:0] l_gt = {now, ph};
  wire [TW:0] tbr = {1'b0, since_r1} + {1'b0, xr}, tbf = {1'b0, since_r1} + {1'b0, xf};
  wire tbr_ok = since_r1 != SAT && xr != SAT && tbr < (1 << (LGW - 1));
  wire tbf_ok = since_r1 != SAT && xf != SAT && tbf < (1 << (LGW - 1));
  wire [LGW-1:0] dsx = {X, {K_W{1'b0}}} - (l_gt - tbr[LGW-1:0]);
  wire [LGW-1:0] dsy = {Y, {K_W{1'b0}}} - (l_gt - tbf[LGW-1:0]);

  // claim checks: big(T > or >= N) needs tr_f known, small needs tr_r known
  always @($global_clock) begin
    if (judge) begin
      // M5: the reporting JUDGE
      if (!max_r && pass_r) assert (tr_f != SAT && T >= NR);
      if (!max_r && viol_r) assert (tr_r != SAT && T < NR);
      if (max_r && pass_r) assert (tr_r != SAT && T <= NR);
      if (max_r && viol_r) assert (tr_f != SAT && T > NR);
      // M6: the flag JUDGE
      if (!max_f && pass_f) assert (tr_f != SAT && T >= NF);
      if (!max_f && viol_f) assert (tr_r != SAT && T < NF);
      if (max_f && pass_f) assert (tr_r != SAT && T <= NF);
      if (max_f && viol_f) assert (tr_f != SAT && T > NF);
      // M4: X old and SEEN, Y young and SEEN, neither ORD: T > (M_SPAN - u) cycles; the mirror
      if (kx && nx && gy && ny && !ox && !oy) assert (tr_f != SAT && T > (MSPAN - U_CYC) * K);
      if (ky && ny && gx && nx && !ox && !oy) assert (tr_r != SAT && T < -(MSPAN - U_CYC) * K);
      // the snapshot lemma for both of pin 0's registers (formal/verdict_formal.sv's, per edge kind): a
      // timestamp that is neither stale nor ORD is the pad's last edge of its kind at or before the
      // trigger; one that is not stale is never older than that edge
      if (!pre_r) assert (sn_rstale[0] || sn_ord_r[0]);
      if (!pre_f) assert (sn_fstale[0] || sn_ord_f[0]);
      if (pre_r && !sn_rstale[0]) begin
        if (tbr_ok) assert (dsx >= LDMIN && dsx <= tbr[LGW-1:0]);
        if (!sn_ord_r[0]) assert (tbr_ok && dsx <= LDMAX);
      end
      if (pre_f && !sn_fstale[0]) begin
        if (tbf_ok) assert (dsy >= LDMIN && dsy <= tbf[LGW-1:0]);
        if (!sn_ord_f[0]) assert (tbf_ok && dsy <= LDMAX);
      end
      // no mux change since the trigger (it is recent, and the engine runs)
      assert (since_mchg > since_r1);
      // M3: r is the trigger's report cycle (this is r + 3); the RTL's sn_r on the head
      assert (sn_r == now - 2'd3);
      if (!q1_q) assert (q_r == sn_r);
    end
  end

`ifndef NO_INVARIANTS
  // ---------------------------------------------------------------------------
  // Inductive strengthening (proved like the rest; see formal/verdict_formal.sv)
  // ---------------------------------------------------------------------------
  localparam integer DMIN = K + 2, DMAX = 2 * K + 4;
  localparam integer GW = TS_W + K_W;
  wire [GW-1:0] gt = {now, ph};
  wire [GW-1:0] cyc_t = {now, {K_W{1'b0}}};
  wire [GW-1:0] d0 = cyc_t - (gt - age[0]), d1 = cyc_t - (gt - age[1]);
  wire [GW-1:0] dr0 = {rise_ts[0+:TS_W], {K_W{1'b0}}} - (gt - since_r0[GW-1:0]);
  wire [GW-1:0] dr0p = {rise_ts[0+:TS_W], {K_W{1'b0}}} - (gt - since_r0p[GW-1:0]);
  wire [GW-1:0] df0 = {fall_ts[0+:TS_W], {K_W{1'b0}}} - (gt - since_f0[GW-1:0]);
  wire [GW-1:0] df0p = {fall_ts[0+:TS_W], {K_W{1'b0}}} - (gt - since_f0p[GW-1:0]);
  wire [GW-1:0] dr1 = {rise_ts[TS_W+:TS_W], {K_W{1'b0}}} - (gt - since_r1[GW-1:0]);
  wire armed = (f_warm == 2'd3);
  wire [TS_W-1:0] rage0 = now - rise_ts[0+:TS_W], fage0 = now - fall_ts[0+:TS_W];  // (mod 2^TS_W)
  localparam integer QT = (QC + 1) * K + DMAX;  // a fresh timestamp's pad edge is at most this old
  wire [TW+1:0] ss = {2'b00, since_start} + K + DMAX;  // a SEEN edge's pad edge is at most this old

  reg g_valid = 1'b0;
  always @($global_clock) g_valid <= 1'b1;

  always @($global_clock) begin
    if (g_valid) assert (clk == (ph == 0));
    if (rst_n) begin
      if (since_rst >= 4 * K) assert (armed);
      if (!armed) assert (age[0] == 8'hff && age[1] == 8'hff);
      for (int j = 0; j < 2; j++) begin
        if (age[j] == 1) assert (tp2[j] != tp1[j]);
        if (age[j] == 2) assert (tp2[j] == tp1[j] && tp3[j] != tp2[j]);
        if (age[j] >= 3) assert (tp3[j] == tp2[j] && tp2[j] == tp1[j]);
        if (age[j] >= K + 3) assert (din[j] == tp1[j]);
        if (age[j] >= 4 * K + 2 && armed) assert (f_s1[j] == tp1[j] && f_s2[j] == tp1[j] && f_s3[j] == tp1[j]);
      end
      if (rise[0] || fall[0]) assert (age[0] != 8'hff && d0 >= DMIN && d0 <= DMAX);
      if (rise[1] || fall[1]) assert (age[1] != 8'hff && d1 >= DMIN && d1 <= DMAX);
      if (age[0] != 8'hff && age[0] < DMIN) assert (f_s3[0] != tp1[0] && !rise[0] && !fall[0]);
      if (age[1] != 8'hff && age[1] < DMIN) assert (f_s3[1] != tp1[1] && !rise[1] && !fall[1]);
      if (age[0] != 8'hff && f_s3[0] != tp1[0]) assert (age[0] <= DMAX + K);
      if (age[1] != 8'hff && f_s3[1] != tp1[1]) assert (age[1] <= DMAX + K);
      if (pend_r0) assert (tp1[0] && f_s3[0] == 1'b0 && age[0] != 8'hff && age[0] <= DMAX + 1);
      if (pend_f0) assert (!tp1[0] && f_s3[0] == 1'b1 && age[0] != 8'hff && age[0] <= DMAX + 1);
      if (pend_r1) assert (tp1[1] && f_s3[1] == 1'b0 && age[1] != 8'hff && age[1] <= DMAX + 1);
      if (tp1[0] && age[0] <= DMIN) assert (pend_r0);
      if (!tp1[0] && age[0] <= DMIN) assert (pend_f0);
      if (tp1[1] && age[1] <= DMIN) assert (pend_r1);
      if (tp1[0] && age[0] != 8'hff) assert (since_r0 == age[0]);
      if (!tp1[0] && age[0] != 8'hff) assert (since_f0 == age[0]);
      if (tp1[1] && age[1] != 8'hff) assert (since_r1 == age[1]);
      // two edges of one kind on one pin are >= 2H ticks apart
      if (since_r0 != SAT && since_r0p != SAT) assert (since_r0p >= since_r0 + 2 * H);
      if (since_f0 != SAT && since_f0p != SAT) assert (since_f0p >= since_f0 + 2 * H);
      if (since_r0 == SAT) assert (since_r0p == SAT);
      if (since_f0 == SAT) assert (since_f0p == SAT);
      if (f_cap_stage == 2'd1) assert (since_r1 <= DMAX + 2 * K);
      if (f_cap_stage == 2'd2) assert (since_r1 <= DMAX + 3 * K);
      if (cap_q) assert (since_r1 <= DMAX + 4 * K);
      // latched timestamps vs their pad edges
      if (!rise_stale[1] && !pend_r1 && !rise[1]) assert (since_r1 <= QT && dr1 >= DMIN && dr1 <= DMAX);
      if ((pend_r0 || rise[0]) && !rise_stale[0]) assert (since_r0p <= QT + 2 * H && dr0p >= DMIN && dr0p <= DMAX);
      if (!rise_stale[0] && !pend_r0 && !rise[0]) assert (since_r0 <= QT && dr0 >= DMIN && dr0 <= DMAX);
      if ((pend_f0 || fall[0]) && !fall_stale[0]) assert (since_f0p <= QT + 2 * H && df0p >= DMIN && df0p <= DMAX);
      if (!fall_stale[0] && !pend_f0 && !fall[0]) assert (since_f0 <= QT && df0 >= DMIN && df0 <= DMAX);
      if (!rise_stale[0]) assert (seen_r0 && rage0 <= QC);
      if (!fall_stale[0]) assert (seen_f0 && fage0 <= QC);
      if (seen_r0) assert (since_r0 != 0);
      if (since_r0 != SAT) assert (seen_r0 || pend_r0);  // (a rise since reset is reported or pending)
      if (since_f0 != SAT) assert (seen_f0 || pend_f0);
      if (seen_f0) assert (since_f0 != 0);
      // M2: stale => the held edge is at least Q cycles old (its pad edge older still)
      if (rise_stale[0] && seen_r0 && !pend_r0 && !rise[0]) assert (since_r0 >= QC * K);
      if (rise_stale[0] && seen_r0 && (pend_r0 || rise[0])) assert (since_r0p >= QC * K);
      if (fall_stale[0] && seen_f0 && !pend_f0 && !fall[0]) assert (since_f0 >= QC * K);
      if (fall_stale[0] && seen_f0 && (pend_f0 || fall[0])) assert (since_f0p >= QC * K);
      // SEEN => the held edge was reported in or after the last start cycle
      if (rise_seen[0] && !pend_r0 && !rise[0]) assert (seen_r0 && {2'b00, since_r0} <= ss);
      if (rise_seen[0] && (pend_r0 || rise[0])) assert (seen_r0 && {2'b00, since_r0p} <= ss);
      if (fall_seen[0] && !pend_f0 && !fall[0]) assert (seen_f0 && {2'b00, since_f0} <= ss);
      if (fall_seen[0] && (pend_f0 || fall[0])) assert (seen_f0 && {2'b00, since_f0p} <= ss);
      // ... exactly: a fresh SEEN timestamp is the start cycle's or later
      if (rise_seen[0] && !rise_stale[0]) assert ({{(TW + 2 - TS_W) {1'b0}}, rage0} * K + ph <= {2'b00, since_start} + K);
      if (fall_seen[0] && !fall_stale[0]) assert ({{(TW + 2 - TS_W) {1'b0}}, fage0} * K + ph <= {2'b00, since_start} + K);
      // the run state vs the mux: a check started after the last mux change, a
      // start ended at least CHK cycles after it
      if (st == CHECK) assert (since_mchg == SAT || {1'b0, since_mchg} >= chk * K + ph + 1);
      if (running) assert (since_mchg == SAT || {2'b00, since_mchg} >= {2'b00, since_start} + CHK * K);
      // the trigger's records: the pad's and the source's last edges at or before it, and the mux's age
      if (since_r1 != SAT) begin
        if (since_r0 >= since_r1) assert ({1'b0, since_r0} == sadd(xr, since_r1));
        if (since_r0 < since_r1 && since_r0p >= since_r1) assert ({1'b0, since_r0p} == sadd(xr, since_r1));
        if (since_f0 >= since_r1) assert ({1'b0, since_f0} == sadd(xf, since_r1));
        if (since_f0 < since_r1 && since_f0p >= since_r1) assert ({1'b0, since_f0p} == sadd(xf, since_r1));
        if (since_mchg > since_r1) assert ({1'b0, since_mchg} == sadd(xm, since_r1));
      end
      if (xr < xm) assert (tr_r == xr);
      else assert (tr_r >= xm);
      if (xf < xm) assert (tr_f == xf);
      else assert (tr_f >= xm);
      // the current source vs the pad: since the last mux change they are one
      if (since_r0 < since_mchg) assert (cur_r == since_r0);
      else assert (cur_r >= since_mchg);
      if (since_f0 < since_mchg) assert (cur_f == since_f0);
      else assert (cur_f >= since_mchg);
    end
  end
`endif

  // ---------------------------------------------------------------------------
  // Covers: each answer is reachable (task m4c)
  // ---------------------------------------------------------------------------
  always @($global_clock) begin
    if (judge) begin
      cover (pass_r && jr[1] && !max_r);  // an M PASS (X old, Y young)
      cover (pass_r && !jr[1]);  // an exact PASS
      cover (fx && nx && !pass_r && !viol_r && kx && !gy);  // old X, Y fresh but not young: CAN'T TELL
      cover (pass_f && jf[1] && !nx);  // J: a pre-RUN rise "at least PRE before"
      cover (viol_f && !jf[1] && !nx);  // J: a pre-RUN fresh rise, exact
      cover (since_mchg != SAT && !nx && ny);  // after a mux change, X pre-RUN
    end
  end

endmodule

`default_nettype wire
