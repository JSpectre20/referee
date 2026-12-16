// Combinational theorem (formal only): for ANY two held edges of one snapshot entry that satisfy
// formal/edge_lemma.sv, every PASS / VIOLATION of judge_rule + src/verdict.v is right about the
// true interval T = (age of X's edge) - (age of Y's edge). Every input is free: no state, no depth.
// The only assumptions are the two lemma instances, which formal/interval_formal.sv proves for every
// channel and kind, and the ranges of the choices. NC / U_CYC: see interval_formal.sv.
`default_nettype none

module pair_comb #(
    parameter integer K_W   = 2,
    parameter integer TS_W  = 16,
    parameter integer U_CYC = 2,
    parameter integer CHK   = 559,
    parameter integer PRE   = 64,
    parameter integer NC    = 0
) ();
  localparam integer K = 1 << K_W;
  localparam integer TW = TS_W + K_W + 2;
  localparam integer MSPAN = 1 << (TS_W - 3);
  localparam integer WD_W = 10;
  (* anyseq *) reg [TS_W-1:0] r, x, y;
  (* anyseq *) reg xs, xm, xo, xn, ys, ym, yo, yn, flagj, is_max;
  (* anyseq *) reg [K_W-1:0] ph;
  (* anyseq *) reg [TW-1:0] ax, ay, s0;
  (* anyseq *) reg signed [TS_W+3:0] n_lo;
  (* anyseq *) reg [WD_W-1:0] width;
  wire okx, oky, one, inv, pass, viol;
  wire [TS_W-1:0] m;
  edge_lemma #(.K_W(K_W), .TS_W(TS_W), .CHK(CHK)) lx (.r(r), .ts(x), .stale(xs), .ord(xo), .seen(xn), .ph(ph), .a(ax), .s0(s0), .ok(okx));
  edge_lemma #(.K_W(K_W), .TS_W(TS_W), .CHK(CHK)) ly (.r(r), .ts(y), .stale(ys), .ord(yo), .seen(yn), .ph(ph), .a(ay), .s0(s0), .ok(oky));
  always @(*) assume (okx && oky);
  judge_rule #(.TS_W(TS_W), .MSPAN(MSPAN), .PRE(PRE), .NC(NC)) rule (
      .flagj(flagj), .r(r), .x(x), .y(y), .xs(xs), .xm(xm), .xo(xo), .xn(xn), .ys(ys), .ym(ym), .yo(yo), .yn(yn),
      .m(m), .one(one), .inv(inv)
  );
  verdict #(
      .M_W(TS_W), .FRAC_W(4), .N_W(TS_W + 4), .WD_W(WD_W), .U_FX(U_CYC << 4), .SHARP(1)
  ) ver (
      .m(m), .n_lo(n_lo), .width(width), .is_max(is_max), .invalid(inv), .onesided(one), .pass(pass), .violation(viol)
  );
  // T in 1/16 cycle. An age of SAT means "never, or longer ago": T is then only a lower bound (ax)
  // or an upper bound (ay), so a claim may rest only on the side that is known.
  localparam [TW-1:0] SAT = {TW{1'b1}};
  wire signed [TW+5:0] T16 = ($signed({6'd0, ax}) - $signed({6'd0, ay})) <<< (4 - K_W);
  wire signed [TW+5:0] NLO = n_lo, NHI = NLO + $signed({1'b0, width}), M16 = $signed(m) <<< 4;
  always @(*) begin
    // the true bound may lie anywhere in [NLO, NHI]: right for the whole band
    if (pass && !is_max) assert (ay != SAT && T16 >= NHI);
    if (viol && !is_max) assert (ax != SAT && T16 < NLO);
    if (pass && is_max) assert (ax != SAT && T16 <= NLO);
    if (viol && is_max) assert (ay != SAT && T16 > NHI);
    if (U_CYC == 2 && !inv && !one) assert (ax != SAT && ay != SAT && M16 - T16 < 32 && M16 - T16 > -32);
    cover (pass && !one && !flagj);
    cover (viol && !one && !flagj);
    cover (!inv && !one && !pass && !viol);
    cover (pass && one && $signed(m) == MSPAN && !flagj);   // an M answer (X old, Y young)
    cover (viol && one && $signed(m) == -MSPAN && !flagj);  // the mirror
    cover (pass && one && $signed(m) == PRE && flagj);      // a pre-RUN order answer
    cover (viol && one && $signed(m) == -PRE && flagj);
    cover (pass && !one && flagj && xn && !yn);    // a pre-RUN end taken as exact (|m| < PRE)
    cover (inv && !xo && !yo && !xs && !ys && !xm && !ym);  // refused by the SEEN rule alone
  end
endmodule

`default_nettype wire
