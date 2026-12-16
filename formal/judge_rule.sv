// The rule between two held timestamps and the verdict block, as a function of ONE snapshot entry
// (formal only; written from ISA-V1-DIFF 2.M and src/engine.v's TSGET tags and JUDGE issue).
//
// It is the hinge of the interval proof (docs/verdict.md, "Every interval kind"):
//   - formal/interval_formal.sv proves, against the true edges, that src/verdict.v fed with this
//     rule's m / one / inv is sound, for every pair of held edges;
//   - src/engine.v (`ifdef INTERVAL_PATH`, proved by formal/interval.sby, task `path`) proves that a
//     JUDGE either says CAN'T TELL or feeds src/verdict.v exactly this rule's m / one, with inv = 0,
//     applied to the entry its two TSGETs read.
//
// Per end: the timestamp, stale, missed, ord, seen (of that edge); r = the entry's trigger report
// cycle. flagj: a flag JUDGE (J) instead of a reporting one.
`default_nettype none

module judge_rule #(
    parameter integer TS_W  = 16,
    parameter integer MSPAN = 8192,  // Q / 2, cycles
    parameter integer PRE   = 64,    // PRE_SPAN, cycles
    parameter integer NC    = 0      // negative controls, 0 = the design (see interval_formal.sv)
) (
    input  wire            flagj,
    input  wire [TS_W-1:0] r,
    input  wire [TS_W-1:0] x, y,
    input  wire            xs, xm, xo, xn,  // X: stale, missed, ORD, SEEN
    input  wire            ys, ym, yo, yn,
    output wire [TS_W-1:0] m,
    output wire            one,
    output wire            inv
);
  wire fx = xs | xm, fy = ys | ym;        // F
  wire kx = xs & ~xm, ky = ys & ~ym;      // OLD-OK
  wire [TS_W-1:0] age_x = r + 1'b1 - x, age_y = r + 1'b1 - y;
  wire gx = !fx && ((NC == 1) ? 1'b1 : (age_x < MSPAN));  // YOUNG (NC 1: = fresh, no Q / 2 margin)
  wire gy = !fy && ((NC == 1) ? 1'b1 : (age_y < MSPAN));
  wire ox = xo && (NC != 4), oy = yo && (NC != 4);  // (NC 4: ORD ignored)
  wire signed [TS_W-1:0] d = y - x;
  wire big = (d >= PRE) || (d <= -PRE);

  wire pos = !ox && !oy && kx && (xn || flagj) && gy && yn;          // X old, Y young: Y - X >= span
  wire neg = !ox && !oy && !pos && ky && (yn || flagj) && gx && xn;  // the mirror
  wire side = pos || neg;
  wire rule = !side && !(NC == 2 && !flagj);  // the SEEN rule (NC 2: a reporting JUDGE without it)
  wire j1 = flagj && (xn ^ yn) && !fx && !fy && !ox && !oy;  // J, one end from before the RUN
  wire pre64 = rule && j1 && big && (NC != 3);  // (NC 3: that end taken as exact)
  wire ffx = !side && (fx || (rule && !j1 && !xn));
  wire ffy = !side && (fy || (rule && !j1 && !yn));
  wire [TS_W-1:0] span_x = xn ? MSPAN : PRE, span_y = yn ? MSPAN : PRE, pre = PRE;
  assign m = pos ? span_x : neg ? -span_y : pre64 ? (d[TS_W-1] ? -pre : pre) : d;
  assign one = side || pre64;
  assign inv = ffx || ffy || ox || oy;
endmodule

`default_nettype wire
