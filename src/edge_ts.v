/*
 * Copyright (c) 2026 Shreyansh
 * SPDX-License-Identifier: Apache-2.0
 *
 * edge_ts: edge-timestamp unit for N input pins (docs/edge_ts.md).
 *
 * For each pin it keeps, every cycle and with no help from firmware:
 *   - the timestamp of the last rising edge and of the last falling edge,
 *   - a sticky "toggled since clear" bit,
 *   - one-cycle `rise` / `fall` pulses that an engine can wait on.
 *
 * Why hardware and not firmware: a firmware referee spends a few cycles between
 * waking on one edge and re-arming for the next, and it cannot look back to see
 * when a data line last changed before a clock edge. With these latches a setup
 * time is one subtraction (clock-rise timestamp minus data's last-edge
 * timestamp), and no edge is lost while the engine is busy.
 *
 * Timing contract (formal/edge_ts.sby proves it with edges at any sub-cycle
 * phase and either outcome of a metastable sample)
 * ---------------------------------------------------------------------------
 *   `now` must be a free-running counter that increments by 1 every cycle;
 *   call cycle c the cycle in which now == c. An external edge that happens
 *   at real time t, inside cycle c (c <= t < c+1, in clock periods):
 *     - is sampled by the first synchronizer flop at the clock edge ending
 *       cycle c, or, if that sample goes metastable and resolves to the old
 *       level, at the edge ending cycle c+1;
 *     - is reported in cycle c+2 (or c+3): `rise`/`fall` pulses in that
 *       cycle and the timestamp latched is `now` of that cycle.
 *   So for every edge:     1 < timestamp - t <= 3          (cycles)
 *   and for any two edges: |(ts2 - ts1) - (t2 - t1)| < 2   (cycles)
 *   which is the u = 2 of the referee's three-valued rule (docs/verdict.md) for
 *   intervals whose both ends are external edges.
 *
 *   Precondition: a pin holds each level for at least 4 cycles. Shorter
 *   pulses can be missed or merged by the synchronizer; nothing below claims
 *   anything about them. (The referee reports such pulses separately later.)
 *
 *   Out of reset nothing is reported until the synchronizer holds the real
 *   pin level (3 cycles), so a pin that is already high is not a "rise".
 *
 *   If `clear[i]` and an edge on pin i arrive in the same cycle, the edge
 *   wins: `toggled[i]` stays set.
 *
 * Flags (a verdict built on a flagged timestamp is forced to INDETERMINATE)
 * ---------------------------------------------------------------------------
 *   rise_stale[i] / fall_stale[i]: set out of reset (no edge latched yet) and
 *     when the latched timestamp turns QUARTER = 2**(TS_W-2) cycles old;
 *     cleared when a new edge is latched. Timestamps wrap at 2**TS_W, so an
 *     older timestamp could alias; with the flag, any interval measured from
 *     a non-stale timestamp is at most QUARTER cycles and can't alias. The
 *     age `now - ts` grows by exactly 1 per cycle, so an equality compare
 *     catches the QUARTER crossing with no wrap ambiguity.
 *   missed[i]: sticky (cleared by `clear[i]`). Set when two transitions are
 *     in pin i's synchronizer at once, i.e. a level lasted about one sample
 *     period. A level shorter than one sample period can vanish between two
 *     samples and no sampled circuit can see that; this flag is the warning
 *     that the pin is toggling at that limit. (Within the 4-cycle-hold
 *     precondition it never sets.)
 *   rise_seen[i] / fall_seen[i] (ISA v1 M, SEEN): an edge of that kind was
 *     latched since the last cycle `clear[i]` was high (the Referee's RUN
 *     check passing: start_core). An edge latched in that very cycle is seen
 *     (the edge wins, as for `toggled`); 0 out of reset. A reporting JUDGE
 *     never uses a timestamp that is not SEEN; an order test (flag JUDGE)
 *     only as "at least 64 cycles before" (ISA-V1-DIFF 2.M, review 7 F2).
 */

`default_nettype none

module edge_ts #(
    parameter integer N    = 2,   // pins watched
    parameter integer TS_W = 16   // timestamp width (wraps; compare by difference)
) (
    input  wire              clk,
    input  wire              rst_n,     // synchronous, active low
    input  wire [     N-1:0] pins,      // asynchronous: straight from the pads
    input  wire [ TS_W-1:0]  now,       // free-running cycle counter
    input  wire [     N-1:0] clear,     // clear `toggled` (edge in the same cycle wins)

    output wire [     N-1:0] level,     // synchronized pin level
    output wire [     N-1:0] level3,    // the level as latched (s3: edge detection's previous level)
    output wire [     N-1:0] rise,      // pulse: rising edge reported this cycle
    output wire [     N-1:0] fall,      // pulse: falling edge reported this cycle
    output reg  [N*TS_W-1:0] rise_ts,   // pin i at [i*TS_W +: TS_W]
    output reg  [N*TS_W-1:0] fall_ts,
    output reg  [     N-1:0] toggled,
    output reg  [     N-1:0] rise_stale,  // rise_ts[i] is not a usable reference (see below)
    output reg  [     N-1:0] fall_stale,
    output reg  [     N-1:0] missed,      // sticky: edges on pin i may have been missed
    output reg  [     N-1:0] last_fall,   // 1: the last edge latched on pin i was a fall
    output reg  [     N-1:0] rise_seen,   // ISA v1 M: a rise latched since the last `clear`
    output reg  [     N-1:0] fall_seen
`ifdef FORMAL
    // Internal state, visible only to the formal harness (inductive invariants).
    ,
    output wire [       1:0] f_warm,
    output wire [     N-1:0] f_s1,
    output wire [     N-1:0] f_s2,
    output wire [     N-1:0] f_s3
`endif
);

  localparam [TS_W-1:0] QUARTER = {2'b01, {(TS_W - 2) {1'b0}}};  // 2**(TS_W-2)

  // Two-flop synchronizer (s1, s2), plus s3 = s2 one cycle ago for edge detection.
  // s1 is the only flop that ever sees an asynchronous input. Two flops read it:
  // s2, and `missed` below (through (s1 ^ s2) & (s2 ^ s3)), both on the same
  // clock edge. (Until 19 December this comment said nothing but s2 reads s1;
  // an outside review found the second reader. What it does and does not
  // change is in docs/edge_ts.md, "Who reads the first synchronizer flop".)
  reg [N-1:0] s1, s2, s3;

  // Warm-up: the synchronizer flops come out of reset at 0, which may not be
  // the pin's level. After three clock edges s3 holds the real level; until
  // then edge reporting is off, so a pin that was high all along does not
  // produce a phantom rising edge.
  reg [1:0] warm;
  wire      armed = (warm == 2'd3);

`ifdef FORMAL
  assign f_warm = warm;
  assign {f_s1, f_s2, f_s3} = {s1, s2, s3};
`endif

  assign level = s2;
  assign level3 = s3;
  assign rise  = {N{armed}} & s2 & ~s3;
  assign fall  = {N{armed}} & ~s2 & s3;

  always @(posedge clk) begin
    if (!rst_n) begin
      s1   <= {N{1'b0}};
      s2   <= {N{1'b0}};
      s3   <= {N{1'b0}};
      warm <= 2'd0;
    end else begin
      s1 <= pins;
      s2 <= s1;
      s3 <= s2;
      if (!armed) warm <= warm + 2'd1;
    end
  end

  // Per-pin timestamp latches and sticky bit.
  genvar i;
  generate
    for (i = 0; i < N; i = i + 1) begin : g_pin
      always @(posedge clk) begin
        if (!rst_n) begin
          rise_ts[i*TS_W+:TS_W] <= {TS_W{1'b0}};
          fall_ts[i*TS_W+:TS_W] <= {TS_W{1'b0}};
          toggled[i]            <= 1'b0;
          rise_stale[i]         <= 1'b1;  // nothing latched yet
          fall_stale[i]         <= 1'b1;
          missed[i]             <= 1'b0;
          last_fall[i]          <= 1'b0;
        end else begin
          if (rise[i]) rise_ts[i*TS_W+:TS_W] <= now;
`ifdef EDGE_TS_MUTANT_FALL_LATE
          // Negative control for the formal proof: falling edges stamped one
          // cycle late. formal/edge_ts.sby must FAIL when this is defined.
          if (fall[i]) fall_ts[i*TS_W+:TS_W] <= now + {{(TS_W - 1) {1'b0}}, 1'b1};
`else
          if (fall[i]) fall_ts[i*TS_W+:TS_W] <= now;
`endif
          // A new edge wins over a clear in the same cycle.
          toggled[i] <= (toggled[i] & ~clear[i]) | rise[i] | fall[i];

          // Staleness: cleared by a new latch, set at the QUARTER crossing.
          if (rise[i]) rise_stale[i] <= 1'b0;
          else if (now - rise_ts[i*TS_W+:TS_W] == QUARTER) rise_stale[i] <= 1'b1;
          if (fall[i]) fall_stale[i] <= 1'b0;
          else if (now - fall_ts[i*TS_W+:TS_W] == QUARTER) fall_stale[i] <= 1'b1;

          // Which edge came last (for `tsget ..., last`).
          if (rise[i]) last_fall[i] <= 1'b0;
          if (fall[i]) last_fall[i] <= 1'b1;

          // Two transitions in the synchronizer at once (s1 != s2 != s3).
          missed[i] <= (missed[i] & ~clear[i]) | (armed & (s1[i] ^ s2[i]) & (s2[i] ^ s3[i]));
        end
      end
    end
  endgenerate

  // SEEN (ISA v1 M): one next-state expression, then reset as the last step.
  // `clear` (the RUN check passing) keeps only this cycle's edge.
  always @(posedge clk) begin
    rise_seen <= {N{rst_n}} & ((clear & rise) | (~clear & (rise_seen | rise)));
    fall_seen <= {N{rst_n}} & ((clear & fall) | (~clear & (fall_seen | fall)));
  end

endmodule

`default_nettype wire
