// Formal: the verdict block alone (src/verdict.v), combinational theorem
// (docs/isa-timing.md section 9), with the engine's exact parameters.
//
//   For every m, every SIGNED n_lo, every width 0..1023 (ISA v1 D), is_max and
//   every true interval T with |m - T| < u (the measurement lemma's bound,
//   u = 2 cycles):
//     minimum bound:  PASS => T >= N      VIOLATION => T < N
//     maximum bound:  PASS => T <= N      VIOLATION => T > N
//   where N is the TRUE bound as seen from the pads, anywhere in
//   [n_lo, n_lo + width] (rounding of the ns -> cycles conversion and the guard
//   band; v0.3's `inexact` bit was width = 1). That N lies in that band is the
//   guard band's own soundness (ISA-V1-DIFF 2.D), checked by brute force in
//   spike/tests/test_v1_core.py, not here.
//
// Real numbers, finitely
// ----------------------
// T and N are real. The verdict only sees values on the 1/16-cycle grid (m in
// cycles, n_lo in 1/16, u = 2 cycles), so the outcome of every comparison
// depends only on where T and N fall relative to that grid, and on the order
// of T and N. A finer grid with E extra fractional bits has 2**E - 1 points
// strictly inside each 1/16 gap; two are enough to place T and N in the same
// gap in either order (and N on a grid point of the band, or between two). So E = 2 covers every real configuration, and this
// theorem holds for any K (ticks per cycle): bounds are in 1/16 cycle and the
// lemma (formal/verdict_formal.sv) is in cycles.
//
// ISA v1 M, the one-sided rule (model_v1.m_rule, `onesided`): the same block
// with m a bound on ONE side only, the lemma's one side: for m > 0 every T with
// m - T < u (T may be anything larger: an old end before a young one, (O1) /
// (I), or a pre-RUN end before a SEEN one, (O2)), for m < 0 every T with
// T - m < u. The same four implications hold, for every m of either sign
// (the engine gives +-8,192 and +-64).
//
// Negative controls (must FAIL, see formal/verdict.sby):
//   comb_onesided  the verdict block is given the near end of the band only
//                  (width forced to 0): PASS of a minimum bound is then
//                  unsound, so the two-sided test of section 6 / D is needed.
//   comb_u1        u = 1 cycle against a lemma error of up to 2 cycles.
`default_nettype none

module verdict_comb #(
    parameter integer U_CYC    = 2,  // u in the verdict block, cycles
    parameter integer ONESIDED = 0   // 1: hide `width` from the verdict block
) ();
  localparam integer M_W = 16, FRAC_W = 4, N_W = 20, WD_W = 10;  // as instantiated in src/engine.v
  localparam integer E = 2;  // extra fractional bits for the true values
  localparam integer F = FRAC_W + E;  // fractional bits of T and N
  localparam integer W = M_W + F + 3;  // signed width with headroom

  (* anyconst *) reg signed [M_W-1:0] m;
  (* anyconst *) reg signed [N_W-1:0] n_lo;
  (* anyconst *) reg [WD_W-1:0] width;
  (* anyconst *) reg is_max;
  (* anyconst *) reg signed [W-1:0] t;  // true interval, 2**-F cycles
  (* anyconst *) reg [WD_W+E-1:0] n_off;  // where N sits in the band above n_lo, 2**-F cycles

  wire pass, violation;
  verdict #(
      .M_W(M_W), .FRAC_W(FRAC_W), .N_W(N_W), .WD_W(WD_W), .U_FX(U_CYC << FRAC_W), .SHARP(1)
  ) dut (
      .m(m), .n_lo(n_lo), .width(ONESIDED ? {WD_W{1'b0}} : width), .is_max(is_max),
      .invalid(1'b0), .onesided(1'b0), .pass(pass), .violation(violation)
  );
  wire pass1, violation1;  // ISA v1 M: the one-sided rule
  verdict #(
      .M_W(M_W), .FRAC_W(FRAC_W), .N_W(N_W), .WD_W(WD_W), .U_FX(U_CYC << FRAC_W), .SHARP(1)
  ) dut1 (
      .m(m), .n_lo(n_lo), .width(ONESIDED ? {WD_W{1'b0}} : width), .is_max(is_max),
      .invalid(1'b0), .onesided(1'b1), .pass(pass1), .violation(violation1)
  );

  // Everything in units of 2**-F cycles.
  wire signed [W-1:0] mt = $signed({{(W - M_W - F) {m[M_W-1]}}, m, {F{1'b0}}});
  wire signed [W-1:0] nl = $signed({{(W - N_W - E) {n_lo[N_W-1]}}, n_lo, {E{1'b0}}});
  wire signed [W-1:0] n_true = nl + $signed({{(W - WD_W - E) {1'b0}}, n_off});
  localparam signed [W:0] LEMMA = 2 << F;  // |m - T| < 2 cycles
  // one bit wider than the operands, so the differences can't wrap
  wire signed [W:0] d_mt = mt - t;
  wire signed [W:0] d_tm = t - mt;

  // one-sided: only the lemma's side that m's sign names
  wire lemma2 = d_mt < LEMMA && d_tm < LEMMA;
  wire lemma1 = m[M_W-1] ? (d_tm < LEMMA) : (d_mt < LEMMA);

  always @(*) begin
    // the true bound: anywhere in the band [n_lo, n_lo + width]
    assume (n_off <= {width, {E{1'b0}}});
    // the measurement lemma (one side of it for the one-sided rule, below)
    assume (lemma1);
    if (lemma1 && !is_max && pass1) assert (t >= n_true);
    if (lemma1 && !is_max && violation1) assert (t < n_true);
    if (lemma1 && is_max && pass1) assert (t <= n_true);
    if (lemma1 && is_max && violation1) assert (t > n_true);
    cover (!is_max && pass1 && !m[M_W-1] && d_tm >= LEMMA);  // a one-sided PASS with T far above m
    cover (is_max && pass1 && m[M_W-1] && d_mt >= LEMMA);
    cover (!is_max && violation1 && m[M_W-1]);
    cover (is_max && violation1 && !m[M_W-1]);
    cover (pass && !pass1);  // the two-sided answer the one-sided rule must not give

    if (lemma2 && !is_max && pass) assert (t >= n_true);
    if (lemma2 && !is_max && violation) assert (t < n_true);
    if (lemma2 && is_max && pass) assert (t <= n_true);
    if (lemma2 && is_max && violation) assert (t > n_true);

    // not vacuous: every verdict and both kinds of rounding are reachable
    cover (!is_max && pass && width > 10'd1);
    cover (!is_max && violation && width > 10'd1 && n_lo < 0);  // a negative n_lo (D)
    cover (is_max && pass && width > 10'd1 && n_lo < 0);
    cover (is_max && violation && width == 10'd1023);
    cover (!pass && !violation && n_off != 0);
  end

endmodule

`default_nettype wire
