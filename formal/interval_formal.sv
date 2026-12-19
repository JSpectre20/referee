// Formal harness: every PASS / VIOLATION on a pair of held edges of one snapshot is sound, for every
// interval kind `tsget X, chA, kA; tsget Y, chB, kB; judge b` can name, at the chip's 16-bit
// timestamps (tasks: formal/interval.sby; the argument: docs/verdict.md, "Every interval kind").
//
// It generalizes formal/m_formal.sv (same time model; read that first):
//   - NP pins, all alike: each is a judge channel behind its mux, and each can be the trigger;
//   - the trigger masks are free in EVERY cycle: any set of reported rises and falls may trigger.
//     That includes whatever TRIG and TRIGQ can do (either edge, any, a mask, a qualifier), and
//     several trigger edges reported in one cycle;
//   - X and Y are free choices (constant in a trace): channel px / py, kind rise, fall or last.
//     The same pin, the same edge twice (T = 0), and an end that is or is not the trigger are included;
//   - a reporting or a flag JUDGE (flagj), through formal/judge_rule.sv and src/verdict.v with a
//     signed n_lo in 1/16 cycle, a width and min / max: checked against the WHOLE band, so it is
//     sound for a true bound anywhere in [n_lo, n_lo + width];
//   - the chip's constants: TS_W 16, Q = 16,384 cycles, M_SPAN 8,192, PRE_SPAN 64, a RUN check of
//     559 cycles (8 + 512 + 39). No trace ever has to be that long: wrap, stale and the RUN check
//     are handled by invariants that relate ages, so the induction depth depends on K only.
//
// The true interval, from free inputs only: for each pin and kind the ghosts cur / curp count the
// ticks since the current source's last and last-but-one edge (saturating; a mux change puts free
// values there). With s = the age of a trigger edge (any of them), the edge a kind names is
//   the trigger edge itself, if it is one; else the source's last edge of that kind at or before s;
//   `last`: the later of the pin's rise and fall so defined;
// and T = age(X's edge) - age(Y's edge). It is read in the cycle the entry is visible (r + 3); the
// entry moves through the queue unchanged (formal/engine.sby `snap`), so the verdict is as sound
// whenever the program reads it (task `path` for the way through TSGET and JUDGE).
//
// Negative controls (EXPECTED TO FAIL): NC 1 YOUNG = fresh, 2 no SEEN rule, 3 a pre-RUN end taken as
// exact by a flag JUDGE (these three in pair_comb.sv); 4 ORD ignored, 5 `last` reads the other kind;
// U_CYC 1; HOLD 1; the RTL mutants SNAPSHOT_MUTANT_EARLY and EDGE_TS_MUTANT_FALL_LATE.
`default_nettype none

// The assertions are proved in LAYERS (one task each), because all at once the solver does not
// finish. Layer n is asserted with the layers below it ASSUMED; those are asserted, for the same
// model, by the tasks of their own layers. The order has no cycle: layer 1 assumes nothing.
//   1 the model: synchronizer, the pads' edges, run state, mux   2 edge_ts's timestamps and stale bits
//   3 its SEEN bits against the last start                        4 the current source against the pad
//   5 the snapshot's report history, a capture in flight          6 the captured entry
//   7 the edge lemma (formal/edge_lemma.sv); 8 the `tnow` lemma
//                        0 all asserted at once (bounded tasks)
`define CK(n, x) begin if (LAYER == 0 || LAYER == n) assert (x); else if (LAYER > n) assume (x); end

module interval_formal #(
    parameter integer K_W   = 2,     // K = 4 ticks per chip cycle
    parameter integer TS_W  = 16,
    parameter integer NP    = 2,     // pins (2..4)
    parameter integer U_CYC = 2,
    parameter integer CHK   = 559,   // the RUN check, cycles (its last cycle is the start)
    parameter integer PRE   = 64,
    parameter integer NC    = 0,
    parameter integer LAYER = 0,
    parameter integer HOLD  = 0      // minimum ticks per level; 0 = the edge_ts precondition (4K + 2)
) ();
  localparam integer K = 1 << K_W;
  localparam integer TW = TS_W + K_W + 2;  // tick counters (two bits spare)
  localparam integer H = (HOLD != 0) ? HOLD : 4 * K + 2;  // the edge_ts precondition: ticks between changes of one pin
  localparam integer QC = 1 << (TS_W - 2);  // Q, cycles
  localparam integer MSPAN = QC / 2;
  localparam integer NE = 2 * NP;  // edge kinds: e = 2 * pin + (0 rise, 1 fall)
  localparam integer WD_W = (TS_W == 16) ? 10 : 4;
  localparam integer DMIN = K + 2, DMAX = 2 * K + 4;  // report latency D, ticks (with the 3-tick look-ahead)
  localparam [TW-1:0] SAT = {TW{1'b1}};

  // ---- clocks, reset (as m_formal.sv) ----------------------------------------------------------
  reg [K_W-1:0] ph = 0;
  always @($global_clock) ph <= ph + 1'b1;
  reg clk = 1'b0;
  always @($global_clock) clk <= (ph == K - 1);
  reg rst_n = 1'b0;
  always @($global_clock) if (clk) rst_n <= 1'b1;
  reg [TS_W-1:0] now;
  always @(posedge clk) now <= now + 1'b1;
  reg [7:0] since_rst;
  always @($global_clock) since_rst <= !rst_n ? 8'd0 : (&since_rst ? since_rst : since_rst + 1'b1);

  // ---- run state (as m_formal.sv) --------------------------------------------------------------
  localparam [1:0] HALTED = 2'd0, CHECK = 2'd1, RUN = 2'd2;
  (* anyseq *) reg go, stop;
  reg [1:0] st;
  reg [9:0] chk;
  wire start = (st == CHECK) && (chk == CHK - 1);
  wire running = (st == RUN);
  always @(posedge clk) begin
    if (!rst_n) begin
      st  <= HALTED;
      chk <= 10'd0;
    end else if (st == HALTED) begin
      if (go) begin
        st  <= CHECK;
        chk <= 10'd0;
      end
    end else if (stop) st <= HALTED;
    else if (st == CHECK) begin
      if (start) st <= RUN;
      else chk <= chk + 10'd1;
    end
  end

  // ---- the outside world -----------------------------------------------------------------------
  (* anyseq *) reg [NP-1:0] tp;  // levels, 3 ticks ahead of the pins (the muxes' outputs)
  (* anyseq *) reg [NP-1:0] coin;
  (* anyseq *) reg [NP-1:0] mchg;  // this channel's mux changes in this tick
  (* anyseq *) reg [NE*TW-1:0] v, vp;  // the new source's last / last-but-one edges: ticks ago (SAT: never)
  reg [NP-1:0] tp1, tp2, tp3, din;
  always @($global_clock) {tp3, tp2, tp1} <= {tp2, tp1, tp};
  wire [NP-1:0] near = (tp3 ^ tp2) | (tp2 ^ tp1) | (tp1 ^ tp);
  always @($global_clock) if (ph == K - 2) din <= tp2 ^ (near & coin);
  reg [7:0] age[0:NP-1];
  genvar i, g;
  generate
    for (i = 0; i < NP; i = i + 1) begin : g_pin
      wire chg = (tp[i] != tp1[i]);
      always @($global_clock) age[i] <= !rst_n ? 8'hff : chg ? 8'd1 : (&age[i] ? age[i] : age[i] + 1'b1);
      always @(*) if (chg) assume (rst_n && since_rst >= 6 * K && age[i] >= H);
      always @(*) if (!rst_n) assume (!chg);
      // the mux changes only while halted (formal/engine.sby: config writes only while all engines are
      // halted), or in the first two check cycles: a write in the RUN strobe's own cycle lands there
      always @(*) if (mchg[i]) assume (rst_n && (st == HALTED || (st == CHECK && chk <= 1)) && since_rst >= 6 * K);
    end
  endgenerate

  // ---- the design: edge_ts and the snapshot queue ----------------------------------------------
  wire [NP-1:0] rise, fall, rise_stale, fall_stale, missed, last_fall, rise_seen, fall_seen, f_s1, f_s2, f_s3;
  wire [NP*TS_W-1:0] rise_ts, fall_ts;
  wire [1:0] f_warm;
  edge_ts #(
      .N(NP), .TS_W(TS_W)
  ) dut (
      .clk(clk), .rst_n(rst_n), .pins(din), .now(now), .clear({NP{start}}),
      .level(), .level3(), .rise(rise), .fall(fall), .rise_ts(rise_ts), .fall_ts(fall_ts), .toggled(),
      .rise_stale(rise_stale), .fall_stale(fall_stale), .missed(missed), .last_fall(last_fall),
      .rise_seen(rise_seen), .fall_seen(fall_seen),
      .f_warm(f_warm), .f_s1(f_s1), .f_s2(f_s2), .f_s3(f_s3)
  );

  localparam integer EW = 2 * NP * TS_W + 13 * NP;
  (* anyseq *) reg rel, rd, resync, desync;
  (* anyseq *) reg [NP-1:0] trig_mr, trig_mf;  // the edges that trigger in this cycle: free, always
  wire f_cap_ok, f_to_q1;
  wire [1:0] f_cap_stage, f_n;
  wire [NP-1:0] f_tm_r, f_tm_f;
  wire [EW-1:0] f_q1;
  wire [6*NP-1:0] f_hist;
  wire [NP*TS_W-1:0] q_rts, q_fts;
  wire [NP-1:0] q_rstale, q_fstale, q_missed, q_last, q_ord_r, q_ord_f, q_level, q_tm_r, q_tm_f, q_am_r, q_am_f, q_rseen, q_fseen;
  wire [TS_W-1:0] q_r;
  snapshot #(
      .N(NP), .TS_W(TS_W)
  ) snap (
      .clk(clk), .rst_n(rst_n), .clear(start), .arm(running), .trig_mr(trig_mr), .trig_mf(trig_mf),
      .arm_mr(trig_mr), .arm_mf(trig_mf), .rel(rel), .rd(rd), .resync(resync), .desync(desync),
      .et_rise(rise), .et_fall(fall), .et_rise_ts(rise_ts), .et_fall_ts(fall_ts),
      .et_rise_stale(rise_stale), .et_fall_stale(fall_stale), .et_missed(missed), .et_last_fall(last_fall),
      .et_level3(f_s3), .et_rise_seen(rise_seen), .et_fall_seen(fall_seen),
      .et_rshb({NP{1'b0}}), .et_fshb({NP{1'b0}}), .ash({NP{1'b0}}),  // F, W: not read by the rule
      .now({TS_W{1'b0}}), .twin_r({6*NP{1'b0}}), .twin_f({6*NP{1'b0}}),
      .S(), .valid(), .epoch(), .lost_now(), .poison(), .inv_v(), .inv_e(),
      .sn_rts(q_rts), .sn_fts(q_fts), .sn_rstale(q_rstale), .sn_fstale(q_fstale),
      .sn_missed(q_missed), .sn_last(q_last), .sn_ord_r(q_ord_r), .sn_ord_f(q_ord_f),
      .sn_level(q_level), .sn_tm_r(q_tm_r), .sn_tm_f(q_tm_f), .sn_am_r(q_am_r), .sn_am_f(q_am_f),
      .sn_rseen(q_rseen), .sn_fseen(q_fseen), .sn_r(q_r), .sn_rshb(), .sn_fshb(), .sn_open(), .sn_w(),
      .f_cap_stage(f_cap_stage), .f_tm_r(f_tm_r), .f_tm_f(f_tm_f), .f_n(f_n), .f_cap_ok(f_cap_ok),
      .f_to_q1(f_to_q1), .f_q1(f_q1), .f_hist(f_hist)
  );
  reg cap_q, q1_q;  // a capture took a slot in the previous chip cycle; it was q1
  always @(posedge clk) {cap_q, q1_q} <= {rst_n && f_cap_ok && !start, f_to_q1};
  // the entry captured last cycle (the head or q1)
  wire [NP*TS_W-1:0] sn_rts, sn_fts;
  wire [NP-1:0] sn_rstale, sn_fstale, sn_missed, sn_last, sn_ord_r, sn_ord_f, sn_level, sn_tm_r, sn_tm_f, sn_am_r, sn_am_f, sn_rseen, sn_fseen;
  assign {sn_rts, sn_fts, sn_rstale, sn_fstale, sn_missed, sn_last, sn_ord_r, sn_ord_f, sn_level, sn_tm_r, sn_tm_f,
          sn_am_r, sn_am_f, sn_rseen, sn_fseen} = q1_q ? f_q1 :
      {q_rts, q_fts, q_rstale, q_fstale, q_missed, q_last, q_ord_r, q_ord_f, q_level, q_tm_r, q_tm_f, q_am_r, q_am_f,
       q_rseen, q_fseen};

  // everything per edge kind e = 2 * pin + (0 rise, 1 fall)
  wire [NE-1:0] rep, estale, eseen, etm, nstale, nord, nseen, ntm;  // e*: edge_ts now; n*: the entry
  wire [NE*TS_W-1:0] ets, nts;
  generate
    for (g = 0; g < NP; g = g + 1) begin : g_e
      assign rep[2*g+:2] = {fall[g], rise[g]};
      assign estale[2*g+:2] = {fall_stale[g], rise_stale[g]};
      assign eseen[2*g+:2] = {fall_seen[g], rise_seen[g]};
      assign etm[2*g+:2] = {f_tm_f[g], f_tm_r[g]};
      assign ets[2*g*TS_W+:2*TS_W] = {fall_ts[g*TS_W+:TS_W], rise_ts[g*TS_W+:TS_W]};
      assign nstale[2*g+:2] = {sn_fstale[g], sn_rstale[g]};
      assign nord[2*g+:2] = {sn_ord_f[g], sn_ord_r[g]};
      assign nseen[2*g+:2] = {sn_fseen[g], sn_rseen[g]};
      assign ntm[2*g+:2] = {sn_tm_f[g], sn_tm_r[g]};
      assign nts[2*g*TS_W+:2*TS_W] = {sn_fts[g*TS_W+:TS_W], sn_rts[g*TS_W+:TS_W]};
    end
  endgenerate
  // r of that entry (the same OR of its trigger edges' timestamps as sn_r)
  reg [TS_W-1:0] sn_r;
  integer ri;
  always @(*) begin
    sn_r = {TS_W{1'b0}};
    for (ri = 0; ri < NE; ri = ri + 1) sn_r = sn_r | (nts[ri*TS_W+:TS_W] & {TS_W{ntm[ri]}});
  end

  // the edges that really triggered (reported and armed in the cycle), 1, 2 and 3 cycles ago
  wire [NE-1:0] armed_e;
  generate for (g = 0; g < NP; g = g + 1) begin : g_arm
    assign armed_e[2*g+:2] = {trig_mf[g], trig_mr[g]};
  end endgenerate
  reg [NE-1:0] hitg1, hitg2, hitg3;
  always @(posedge clk) {hitg3, hitg2, hitg1} <= {hitg2, hitg1, rep & armed_e & {NE{running}}};
  // ---- ghosts, in ticks, from the free inputs only ---------------------------------------------
  function automatic [TW-1:0] inc(input [TW-1:0] x);
    inc = (x == SAT) ? SAT : x + 1'b1;
  endfunction
  reg [TW-1:0] since_start;  // since the end of the last start cycle (SAT: none)
  always @($global_clock) since_start <= !rst_n ? SAT : (ph == K - 1 && start) ? 0 : inc(since_start);
  reg started;  // there was a start since reset
  always @($global_clock) started <= rst_n && (started || (ph == K - 1 && start));
  reg [TW-1:0] since_mchg[0:NP-1];  // the last mux change (reset counts as one)
  reg [NE*TW-1:0] cur, curp;  // the current SOURCE's last / last-but-one edge (the truth)
  reg [NE*TW-1:0] pad, padp;  // the same for the pad, whatever the mux did (for the invariants)
  reg [NE-1:0] pend, got;  // the pad's last edge is not yet reported; one has been reported since reset
  wire [NE-1:0] ev;  // an edge of the pad in this tick
  generate
    for (g = 0; g < NE; g = g + 1) begin : g_gh
      localparam integer P = g / 2;
      assign ev[g] = (tp[P] != tp1[P]) && (tp[P] == (g % 2 == 0));
      wire [TW-1:0] vi = v[g*TW+:TW], vpi = vp[g*TW+:TW];
      always @(*) assume (vi != 0 && vpi >= vi);  // at or before the change, in order
      always @($global_clock) begin
        if (!rst_n || mchg[P]) {cur[g*TW+:TW], curp[g*TW+:TW]} <= {vi, vpi};
        else if (ev[g]) {cur[g*TW+:TW], curp[g*TW+:TW]} <= {{{(TW - 1) {1'b0}}, 1'b1}, inc(cur[g*TW+:TW])};
        else {cur[g*TW+:TW], curp[g*TW+:TW]} <= {inc(cur[g*TW+:TW]), inc(curp[g*TW+:TW])};
        if (!rst_n) {pad[g*TW+:TW], padp[g*TW+:TW]} <= {SAT, SAT};
        else if (ev[g]) {pad[g*TW+:TW], padp[g*TW+:TW]} <= {{{(TW - 1) {1'b0}}, 1'b1}, inc(pad[g*TW+:TW])};
        else {pad[g*TW+:TW], padp[g*TW+:TW]} <= {inc(pad[g*TW+:TW]), inc(padp[g*TW+:TW])};
        pend[g] <= rst_n && (ev[g] || (pend[g] && !rep[g]));
        got[g] <= rst_n && (got[g] || rep[g]);
      end
    end
    for (g = 0; g < NP; g = g + 1) begin : g_mc
      always @($global_clock) since_mchg[g] <= (!rst_n || mchg[g]) ? 1 : inc(since_mchg[g]);
    end
  endgenerate

  // ---- X and Y: which edges, what the snapshot holds, the truth --------------------------------
  (* anyconst *) reg [1:0] px, py, kx, ky;  // channel, kind (0 rise, 1 fall, 2 last)
  (* anyconst *) reg flagj;
  (* anyconst *) reg [2:0] tsel;  // the trigger edge the truth is measured from (any of the entry's)
  always @(*) assume (px < NP && py < NP && kx != 2'd3 && ky != 2'd3 && tsel < NE);
  wire ex = (kx == 2'd2) ? sn_last[px] ^ (NC == 5) : kx[0];  // TSGET's choice (src/engine.v ts_edge)
  wire ey = (ky == 2'd2) ? sn_last[py] ^ (NC == 5) : ky[0];
  wire [TS_W-1:0] X = ex ? sn_fts[px*TS_W+:TS_W] : sn_rts[px*TS_W+:TS_W];
  wire [TS_W-1:0] Y = ey ? sn_fts[py*TS_W+:TS_W] : sn_rts[py*TS_W+:TS_W];
  wire xs = ex ? sn_fstale[px] : sn_rstale[px], ys = ey ? sn_fstale[py] : sn_rstale[py];
  wire xo = ex ? sn_ord_f[px] : sn_ord_r[px], yo = ey ? sn_ord_f[py] : sn_ord_r[py];
  wire xn = ex ? sn_fseen[px] : sn_rseen[px], yn = ey ? sn_fseen[py] : sn_rseen[py];

  wire [TW-1:0] s = cur[tsel*TW+:TW];
  reg [NE*TW-1:0] tru;  // per edge kind: the age of the edge it names
  integer ti;
  always @(*)
    for (ti = 0; ti < NE; ti = ti + 1)
      tru[ti*TW+:TW] = (ntm[ti] || cur[ti*TW+:TW] >= s) ? cur[ti*TW+:TW] : curp[ti*TW+:TW];
  function automatic [TW-1:0] pick(input [NE*TW-1:0] t, input [1:0] p, input [1:0] k);
    reg [TW-1:0] r, f;
    begin
      r = t[2*p*TW+:TW];
      f = t[(2*p+1)*TW+:TW];
      pick = (k == 2'd0) ? r : (k == 2'd1) ? f : (r < f) ? r : f;  // last: the later one
    end
  endfunction
  wire [TW-1:0] ax = pick(tru, px, kx), ay = pick(tru, py, ky);
  // T = ax - ay. An age of SAT means "never, or longer ago than SAT": with ax = SAT, T is still a
  // lower bound (a claim that the interval is long needs only Y known), with ay = SAT an upper one.
  wire signed [TW+5:0] T16 = ($signed({6'd0, ax}) - $signed({6'd0, ay})) <<< (4 - K_W);  // 1/16 cycle

  // ---- the rule and the verdict block ----------------------------------------------------------
  wire [TS_W-1:0] m;
  wire one, inv, pass, viol;
  judge_rule #(
      .TS_W(TS_W), .MSPAN(MSPAN), .PRE(PRE), .NC(NC)
  ) rule (
      .flagj(flagj), .r(sn_r), .x(X), .y(Y), .xs(xs), .xm(sn_missed[px]), .xo(xo), .xn(xn),
      .ys(ys), .ym(sn_missed[py]), .yo(yo), .yn(yn), .m(m), .one(one), .inv(inv)
  );
  (* anyconst *) reg signed [TS_W+3:0] n_lo;
  (* anyconst *) reg [WD_W-1:0] width;
  (* anyconst *) reg is_max;
  verdict #(
      .M_W(TS_W), .FRAC_W(4), .N_W(TS_W + 4), .WD_W(WD_W), .U_FX(U_CYC << 4), .SHARP(1)
  ) ver (
      .m(m), .n_lo(n_lo), .width(width), .is_max(is_max), .invalid(inv), .onesided(one), .pass(pass), .violation(viol)
  );
  wire signed [TW+5:0] NLO = n_lo, NHI = NLO + $signed({1'b0, width});
  wire judge = rst_n && cap_q && running && ntm[tsel];

`ifdef VERDICTS
  // the verdicts themselves, checked directly (bounded tasks, negative controls; unbounded: the
  // lemma above + formal/pair_comb.sv)
  always @($global_clock) begin
    if (judge) begin
      if (pass && !is_max) assert (ay != SAT && T16 >= NHI);
      if (viol && !is_max) assert (ax != SAT && T16 < NLO);
      if (pass && is_max) assert (ax != SAT && T16 <= NLO);
      if (viol && is_max) assert (ay != SAT && T16 > NHI);
    end
  end
`endif
`ifndef VERDICTS
  // the lemma, for the edge X names (px and kx are free, so for every channel and kind)
  wire lem;
  edge_lemma #(
      .K_W(K_W), .TS_W(TS_W), .CHK(CHK)
  ) lemma (
      .r(sn_r), .ts(X), .stale(xs), .ord(xo), .seen(xn), .ph(ph), .a(ax), .s0(since_start), .ok(lem)
  );
  always @($global_clock) if (judge) `CK(7, (lem))
  // the entry itself: r, and the trigger edges never ORD
  always @($global_clock)
    if (rst_n && cap_q) begin
      `CK(7, (sn_r == now - 2'd3 && ntm != 0 && (ntm & (nord | nstale)) == 0))
      if (!q1_q) `CK(7, (q_r == sn_r))
    end

`endif

`ifndef NO_INVARIANTS
  // ---- inductive strengthening (asserted and proved like the rest) -----------------------------
  wire [TW+1:0] ss = {2'b00, since_start} + K + DMAX;  // a SEEN edge's pad edge is at most this old
  reg g_valid = 1'b0;
  always @($global_clock) g_valid <= 1'b1;
  always @($global_clock) begin
    if (g_valid) `CK(1, (clk == (ph == 0)))
    if (rst_n) begin
      `CK(1, (st != 2'd3 && chk < CHK && (!running || started) && (started || since_start == SAT)))
      if (since_rst >= 4 * K) `CK(1, (f_warm == 2'd3))
      if (f_warm != 2'd3) `CK(1, (since_rst + 1 == f_warm * K + ph))
      if (since_start != SAT) `CK(1, (since_start[K_W-1:0] == ph))
      if (f_cap_stage != 0) `CK(5, (started && etm != 0 && since_start >= f_cap_stage * K))
      if (cap_q) `CK(6, (started && ntm != 0 && since_start >= 3 * K))
      `CK(5, (f_cap_stage != 2'd3))
      if (f_cap_stage == 2'd1) `CK(5, (etm == hitg1))
      if (f_cap_stage == 2'd2) `CK(5, (etm == hitg2))
      if (cap_q) `CK(6, (ntm == hitg3))
      if (f_warm != 2'd3) `CK(1, (got == 0))
      if (f_warm != 2'd3) `CK(5, (f_cap_stage == 0 && !cap_q))
    end
  end
  generate
    for (g = 0; g < NP; g = g + 1) begin : g_ip  // per pin: the synchronizer against the last change
      wire [7:0] a = age[g];
      wire [TW-1:0] pn = pad[(tp1[g]?2*g:2*g+1)*TW+:TW], po = pad[(tp1[g]?2*g+1:2*g)*TW+:TW];  // the kind of the last change, the other
      wire [TW-1:0] ppn = padp[(tp1[g]?2*g:2*g+1)*TW+:TW], ppo = padp[(tp1[g]?2*g+1:2*g)*TW+:TW];
      wire [7:0] odin = (ph == K - 1) ? 8'd0 : ph + 8'd1;
      always @($global_clock) if (rst_n) begin
        if (f_warm != 2'd3) `CK(1, (a == 8'hff))
        if (a == 1) `CK(1, (tp2[g] != tp1[g]))
        if (a == 2) `CK(1, (tp2[g] == tp1[g] && tp3[g] != tp2[g]))
        if (a >= 3) `CK(1, (tp3[g] == tp2[g] && tp2[g] == tp1[g]))
        // the pipeline, exactly: the capture that a stage holds was `off` ticks ago; a change 4 or more
        // ticks before it is in, a change after it is not, one within the window may be either
        if (a == 8'hff) `CK(1, (din[g] == tp1[g] && (f_warm < 1 || f_s1[g] == tp1[g]) && (f_warm < 2 || f_s2[g] == tp1[g]) && (f_warm < 3 || f_s3[g] == tp1[g])))
        if (a != 8'hff) begin
          if (a >= odin + 4) `CK(1, (din[g] == tp1[g]))
          if (a <= odin) `CK(1, (din[g] != tp1[g]))
          if (a >= ph + 5) `CK(1, (f_s1[g] == tp1[g]))
          if (a <= ph + 1) `CK(1, (f_s1[g] != tp1[g]))
          if (a >= ph + 5 + K) `CK(1, (f_s2[g] == tp1[g]))
          if (a <= ph + 1 + K) `CK(1, (f_s2[g] != tp1[g]))
          if (a >= ph + 5 + 2 * K) `CK(1, (f_s3[g] == tp1[g]))
          if (a <= ph + 1 + 2 * K) `CK(1, (f_s3[g] != tp1[g]))
        end
        if (ph != K - 1 && f_warm != 0) `CK(1, (f_s1[g] == din[g]))
        // pending = the last change not yet in s3, up to the first tick of its report cycle
        `CK(1, (pend[2*g] == (a != 8'hff && tp1[g] && !f_s3[g] && !(rise[g] && ph != 0))))
        `CK(1, (pend[2*g+1] == (a != 8'hff && !tp1[g] && f_s3[g] && !(fall[g] && ph != 0))))
        if (st == CHECK && chk >= 2) `CK(1, (since_mchg[g] == SAT || since_mchg[g] >= (chk - 2) * K + ph + 1))
        if (running) `CK(1, (since_mchg[g] == SAT || {2'b00, since_mchg[g]} >= {2'b00, since_start} + (CHK - 2) * K))
        // edges of the two kinds alternate: the older kind's last edge is H or more before the newer's
        if (tp1[g] && a != 8'hff) `CK(1, (pad[2*g*TW+:TW] == a))
        if (!tp1[g] && a != 8'hff) `CK(1, (pad[(2*g+1)*TW+:TW] == a))
        // the two kinds alternate, H or more apart: the newest, the other kind's, the one before, ...
        if (po != SAT) `CK(1, (po >= pn + H))
        if (ppn != SAT) `CK(1, (po != SAT && ppn >= po + H))
        if (ppo != SAT) `CK(1, (ppn != SAT && ppo >= ppn + H))
        if (a == 8'hff) `CK(1, (pad[2*g*TW+:TW] >= 255 && pad[(2*g+1)*TW+:TW] >= 255))
        // `last` follows the reported level (once an edge was reported)
        if ((got[2*g+:2] & ~rep[2*g+:2]) != 0) `CK(1, (last_fall[g] == !f_s3[g]))
      end
    end
    for (g = 0; g < NE; g = g + 1) begin : g_ie  // per edge kind: the register against the pad's edges
      localparam integer P = g / 2;
      localparam integer g0 = P + (g % 2) * NP;  // f_hist: rises, then falls
      wire [TW-1:0] p = pad[g*TW+:TW], pp = padp[g*TW+:TW], c = cur[g*TW+:TW], cp = curp[g*TW+:TW], mc = since_mchg[P];
      wire [TS_W-1:0] t = ets[g*TS_W+:TS_W], rage = now - t;
      wire fresh_pend = pend[g] || rep[g];  // the register still holds the edge before the pad's last
      wire [TW-1:0] h = fresh_pend ? pp : p;  // the pad edge the register holds
      wire late0 = age[P] != 8'hff && f_s3[P] != tp1[P];  // the pin's last change is not latched yet: the level ended then
      wire [TW-1:0] hl = fresh_pend ? pp : p;
      wire [TW-1:0] lv = late0 ? hl - age[P] : hl;
      wire late = fresh_pend || f_hist[g0];
      localparam integer og = 2 * P + (1 - g % 2);
      wire [TW-1:0] oc = cur[og*TW+:TW], ocp = curp[og*TW+:TW];
      wire [TW-1:0] hc = cur[g*TW+:TW];  // the source's last edge of this kind
      wire [TW-1:0] lvt = (ocp < hc) ? hc - ocp : (oc < hc) ? hc - oc : hc;
      wire [TW-1:0] hn = late ? pp : p;
      wire [TS_W-1:0] tn = nts[g*TS_W+:TS_W], ragen = now - tn;
      wire [TW-1:0] qn = {2'b00, ragen, ph};
      wire [TW-1:0] qh = {2'b00, rage, ph};  // ticks since the report cycle began
      always @($global_clock) if (rst_n) begin
        // the snapshot's report history, against the registers
        `CK(5, (f_hist[g0] == (got[g] && !estale[g] && rage == 1 && !rep[g])))
        if (f_hist[g0+2*NP]) `CK(5, (got[g] && !estale[g] && rage == 2 && !rep[g]))
        if (got[g] && !estale[g] && rage == 2 && since_start >= K) `CK(5, (f_hist[g0+2*NP]))
        if (f_hist[g0+4*NP]) `CK(5, (got[g] && !estale[g] && rage == 3 && !rep[g]))
        if (got[g] && !estale[g] && rage == 3 && since_start >= 2 * K) `CK(5, (f_hist[g0+4*NP]))
        if (p != SAT && pp != SAT) `CK(1, (pp >= p + 2 * H))
        if (p == SAT) `CK(1, (pp == SAT))
        if (pp != SAT) `CK(1, (got[g]))  // (the last-but-one edge was reported)
        `CK(1, (p != 0))
        if (p != SAT) `CK(1, (got[g] || pend[g]))
        // fresh: the latched timestamp is the held edge's, D late, at most Q cycles old
        if (!estale[g]) `CK(2, (got[g] && rage <= QC && h >= qh + DMIN && h <= qh + DMAX))
        // stale: the held edge is at least Q cycles old
        if (estale[g] && got[g]) `CK(2, (h == SAT || h >= (QC + 1) * K + DMIN + ph))
        // SEEN: reported in or after the last start cycle
        if (eseen[g]) `CK(3, (got[g] && {2'b00, h} <= ss))
        if (eseen[g] && !estale[g]) `CK(3, ({2'b00, qh} <= {2'b00, since_start} + K))
        // not SEEN: reported before the last start cycle
        if (started && !eseen[g] && !estale[g])
          `CK(3, ({2'b00, qh} >= {2'b00, since_start} + 2 * K))
        // the source against the pad: the same edges since the last mux change
        if (p < mc) `CK(4, (c == p))
        else `CK(4, (c >= mc))
        if (pp < mc) `CK(4, (cp == pp))
        else `CK(4, (cp >= mc))
        `CK(4, (cp >= c))
        // `tnow` (layer 8): e is its pin's latest reported edge, SEEN, and the program asks how long the
        // level it began has lasted, with Y = the NOW of an earlier cycle: m = Y - X <= rage - 1, or
        // 8,192 once the register is stale (src/engine.v, INTERVAL_PATH). lvt = the true length of that
        // level of the source so far (to its end, if it has ended), from the ghosts of the pads alone:
        // longer than m - 2 cycles. lv is the same length by the design's state (a helper).
        if (running && eseen[g] && last_fall[P] == (g % 2 == 1)) begin
          `CK(8, (c == p))
          `CK(8, (lvt == lv))
          if (!estale[g]) `CK(8, (lvt + 3 * K > {rage, {K_W{1'b0}}}))
          else `CK(8, (lvt > (MSPAN - 2) * K))
        end
        // a capture in flight: its trigger edges are recent
        if (f_cap_stage == 2'd1 && etm[g]) `CK(5, (t == now - 2'd1 && !estale[g] && !fresh_pend && p <= DMAX + 2 * K))
        if (f_cap_stage == 2'd2 && etm[g]) `CK(5, (t == now - 2'd2 && !estale[g] && !fresh_pend && p <= DMAX + 3 * K))
        if (cap_q && ntm[g]) `CK(6, (tn == t && !fresh_pend && p <= DMAX + 4 * K && p >= DMIN + 3 * K + ph))
        // the entry, in r + 3, against the pad's edges: it holds hn, the last edge, or the one before
        // if the last one was reported in r + 2 or later
        if (cap_q) begin
          if (!nstale[g]) `CK(6, (got[g] && ragen <= QC + 2 && hn >= qn + DMIN && hn <= qn + DMAX))
          if (nstale[g] && got[g]) `CK(6, (hn == SAT || hn >= (QC + 2) * K + DMIN + ph))
          if (nstale[g] && !got[g]) `CK(6, (hn == SAT))
          if (nseen[g]) `CK(6, ({2'b00, hn} <= ss))
          if (!nseen[g] && !nstale[g]) `CK(6, ({2'b00, qn} >= {2'b00, since_start} + 2 * K))
          // and the order against every trigger edge, unless it is ORD
          for (int j = 0; j < NE; j++)
            if (ntm[j] && !nord[g] && !ntm[g]) `CK(6, (late ? (p < pad[j*TW+:TW]) : (p >= pad[j*TW+:TW])))
        end
      end
    end
  endgenerate
`endif

`include "interval_covers.vh"
endmodule

`default_nettype wire
