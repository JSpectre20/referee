// What one held edge of a snapshot entry says about the true edge it names (formal only).
//
// ONE text, used twice: formal/interval_formal.sv ASSERTS it (sequential proof, against the true
// edges), formal/pair_comb.sv ASSUMES it for X and for Y and proves the verdict on the pair. So the
// assumption of the second proof is exactly the statement of the first.
//
// Time is the first tick of cycle r + 3 plus `ph` ticks (r = the entry's trigger report cycle).
//   ts, stale, ord, seen   the held edge's fields in the entry
//   a       the age of the TRUE edge of the current source that the kind names, in ticks (SAT:
//           never, or older than the counter)
//   s0      ticks since the end of the last RUN start cycle (SAT: longer ago than the counter)
// Nothing is claimed about an ORD edge (the rule always refuses it).
`default_nettype none

module edge_lemma #(
    parameter integer K_W  = 2,
    parameter integer TS_W = 16,
    parameter integer CHK  = 559,
    parameter integer TW   = TS_W + K_W + 2
) (
    input  wire [TS_W-1:0] r, ts,
    input  wire            stale, ord, seen,
    input  wire [K_W-1:0]  ph,
    input  wire [TW-1:0]   a, s0,
    output wire            ok
);
  localparam integer K = 1 << K_W;
  localparam integer DMIN = K + 2, DMAX = 2 * K + 4;
  localparam integer QC = 1 << (TS_W - 2);
  localparam integer W = TW + 3;  // no overflow
  wire [TS_W-1:0] ra = r - ts;  // how many cycles before r the edge was reported
  wire [W-1:0] base = {{(W - TS_W - K_W) {1'b0}}, ra, {K_W{1'b0}}} + 3 * K + ph;  // ticks since its report cycle began
  wire [W-1:0] aw = a, sw = s0;
  wire sat = &a;
  // the timestamp is the true edge's, DMIN .. DMAX ticks late, and at most Q cycles old at r + 1
  wire exact = !sat && ra <= QC && aw >= base + DMIN && aw <= base + DMAX;
  // stale at the end of r + 1: reported in r + 1 - Q or before, so the true edge is at least this old
  wire old = sat || aw >= (QC + 2) * K + DMIN + ph;
  // the channel's source may have changed since: then the true edge is older than that change, which
  // was at least CHK - 2 cycles before the start; so is the edge the register still holds
  wire [W-1:0] mux = sw + (CHK - 2) * K;
  wire before = (sat || aw >= mux) && (stale || (ra <= QC && base + DMAX >= mux));
  assign ok = ord ||
      (seen ? ((stale ? old : exact) && (sat || (&s0) || aw <= sw + K + DMAX))  // reported in or after the start cycle
            : (stale ? old : (exact && base > sw)) || before);  // reported before it
endmodule

`default_nettype wire
