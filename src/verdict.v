/*
 * Copyright (c) 2026 Shreyansh
 * SPDX-License-Identifier: Apache-2.0
 *
 * verdict: the referee's three-valued rule (docs/verdict.md), as hardware.
 *
 * Given an interval measured from edge timestamps (m, in clock cycles), a
 * timing bound from a protocol contract (ISA v1 D: a SIGNED n_lo and a width,
 * in fixed point: cycles with FRAC_W fractional bits, so a bound such as
 * 600 ns = 36.0 cycles at 60 MHz is represented to 1/16 cycle), and whether it
 * is a minimum or a maximum bound, return:
 *
 *   PASS           the true interval certainly meets the bound
 *   VIOLATION      the true interval certainly breaks the bound
 *   INDETERMINATE  the measurement can't tell (true interval within the
 *                  instrument's uncertainty of the bound)
 *
 * The bound the spec means, as seen from the pads, lies somewhere in
 * [n_lo, n_hi], n_hi = n_lo + width (rounding of the ns -> cycles conversion,
 * and the guard band of ISA-V1-DIFF 2.D; v0.3's `inexact` bit is width = 1).
 * PASS is tested against the far end, VIOLATION against the near end.
 * n_lo is signed: a bound such as tHD;DAT min 0 ns with a guard needs a
 * negative n_lo, and clamping it would make VIOLATION unsound.
 *
 * With U = the measurement uncertainty (U_FX, same fixed point as n_lo):
 *   minimum bound  PASS if m - U >= n_hi   VIOLATION if m + U <= n_lo  (< if SHARP = 0)
 *   maximum bound  PASS if m + U <= n_lo   VIOLATION if m - U >= n_hi  (> if SHARP = 0)
 *   The sharper VIOLATION test (default) is sound because the measurement
 *   error is strictly below U = 2 cycles (at most 1 + 2/K cycles in the proof).
 *
 * formal/verdict.sby proves this rule sound on top of src/edge_ts.v, with
 * external edges at any sub-cycle time and either outcome of a sample taken
 * right at an edge: PASS => the true interval meets the bound, VIOLATION =>
 * it breaks it. U = 2 cycles is proved sound; U = 1 is not, and the proof's
 * counterexample is kept in docs/results/. See docs/verdict.md.
 *
 * `m` is signed: two external edges a fraction of a cycle apart can be
 * measured in either order.
 *
 * ISA v1 M, `onesided` (model_v1.m_rule): m is not a measurement but a bound
 * on one side, m > 0 "the interval is at least m" (an old end before a young
 * one: +M_SPAN, or +PRE_SPAN for an order test with a pre-RUN end), m < 0 "at
 * most m". Only the tests that bound proves are made: for m > 0 the interval
 * above the far end (minimum PASS, maximum VIOLATION), for m < 0 below the near
 * end (minimum VIOLATION, maximum PASS); everything else is INDETERMINATE.
 * formal/verdict_comb.sv proves it sound with the lemma's one side only.
 */

`default_nettype none

module verdict #(
    parameter integer M_W    = 16,              // width of m (signed cycles)
    parameter integer FRAC_W = 4,               // fractional bits of n_lo and U_FX
    parameter integer N_W    = M_W + FRAC_W,    // width of n_lo (signed)
    parameter integer WD_W   = 10,              // width of `width` (unsigned)
    parameter integer U_FX   = 2 << FRAC_W,     // uncertainty: 2 cycles
    parameter integer SHARP  = 1                // 1: VIOLATION also when m+U == n (min) / m-U == n (max); proved sound
) (
    input  wire signed [M_W-1:0] m,        // measured interval, cycles
    input  wire signed [N_W-1:0] n_lo,     // near end of the bound, cycles, fixed point (signed)
    input  wire       [WD_W-1:0] width,    // n_hi = n_lo + width (same fixed point)
    input  wire                  is_max,   // 0: minimum bound, 1: maximum bound
    input  wire                  invalid,  // stale timestamp or `missed` pin: force INDETERMINATE
    input  wire                  onesided, // ISA v1 M: m is a one-sided bound (m_rule)
    output wire                  pass,
    output wire                  violation  // neither: INDETERMINATE
);

  // Everything in one signed fixed-point width that can't overflow:
  // m scaled by 2**FRAC_W, plus or minus U, compared with n.
  localparam integer W0 = (M_W + FRAC_W > N_W) ? M_W + FRAC_W : N_W;
  localparam integer W = ((W0 > WD_W) ? W0 : WD_W) + 2;

  wire signed [W-1:0] mk = $signed({{(W - M_W - FRAC_W) {m[M_W-1]}}, m, {FRAC_W{1'b0}}});
  wire signed [W-1:0] u = U_FX[W-1:0];
  // Two-sided (docs/isa-timing.md section 6, ISA v1 D): PASS is tested against
  // the far end n_hi, VIOLATION against the near end n_lo, so both stay sound
  // wherever in [n_lo, n_hi] the true bound is.
  wire signed [W-1:0] n = $signed({{(W - N_W) {n_lo[N_W-1]}}, n_lo});
  wire signed [W-1:0] nh = n + $signed({{(W - WD_W) {1'b0}}, width});
  wire signed [W-1:0] lo = mk - u;  // the true interval is above this
  wire signed [W-1:0] hi = mk + u;  // ... and below this

  // one-sided (ISA v1 M): m > 0 only says the interval is above lo, m < 0 below hi
  wire up_ok = !onesided || !m[M_W-1];  // the "above the far end" tests
  wire dn_ok = !onesided || m[M_W-1];  // the "below the near end" tests
  wire min_pass = up_ok && (lo >= nh);
  wire min_viol = dn_ok && ((SHARP != 0) ? (hi <= n) : (hi < n));
  wire max_pass = dn_ok && (hi <= n);
  wire max_viol = up_ok && ((SHARP != 0) ? (lo >= nh) : (lo > nh));

  assign pass      = !invalid && (is_max ? max_pass : min_pass);
  assign violation = !invalid && (is_max ? max_viol : min_viol);

endmodule

`default_nettype wire
