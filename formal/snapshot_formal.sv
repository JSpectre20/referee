// Formal harness: src/snapshot.v alone, every input free (the edge_ts outputs
// included, so nothing is assumed about them). The properties themselves are
// in src/snapshot.v under `ifdef SNAPSHOT_PROPS`. See formal/engine.sby.
`default_nettype none

module snapshot_formal ();
  (* gclk *) reg clk;

  reg f_init = 1'b1;
  always @(posedge clk) f_init <= 1'b0;

  (* anyseq *) reg rst_n, clear, arm, rel, rd, resync, desync;
  (* anyseq *) reg [3:0] trig_mr, trig_mf, arm_mr, arm_mf, et_level3, et_rise_seen, et_fall_seen;
  (* anyseq *) reg [3:0] et_rise, et_fall, et_rise_stale, et_fall_stale, et_missed, et_last_fall;
  (* anyseq *) reg [63:0] et_rise_ts, et_fall_ts;
  (* anyseq *) reg [3:0] et_rshb, et_fshb, ash;  // F (slice 7): free as well
  (* anyseq *) reg [15:0] now;  // W (slice 8): free as well
  (* anyseq *) reg [23:0] twin_r, twin_f;
  always @(*) if (f_init) assume (!rst_n);

  wire S, valid, lost_now, poison, inv_v, f_cap_ok, f_to_q1;
  wire [1:0] epoch, f_cap_stage, inv_e, f_n;
  wire [179:0] f_q1;
  wire [63:0] sn_rts, sn_fts;
  wire [3:0] sn_rstale, sn_fstale, sn_missed, sn_last, sn_ord_r, sn_ord_f, f_tm_r, f_tm_f;
  snapshot #(
      .N(4), .TS_W(16)
  ) dut (
      .clk(clk), .rst_n(rst_n), .clear(clear), .arm(arm), .trig_mr(trig_mr), .trig_mf(trig_mf),
      .arm_mr(arm_mr), .arm_mf(arm_mf), .rel(rel),
      .rd(rd), .resync(resync), .desync(desync),
      .et_rise(et_rise), .et_fall(et_fall), .et_rise_ts(et_rise_ts), .et_fall_ts(et_fall_ts),
      .et_rise_stale(et_rise_stale), .et_fall_stale(et_fall_stale), .et_missed(et_missed),
      .et_last_fall(et_last_fall), .et_level3(et_level3), .et_rise_seen(et_rise_seen), .et_fall_seen(et_fall_seen),
      .et_rshb(et_rshb), .et_fshb(et_fshb), .ash(ash), .now(now), .twin_r(twin_r), .twin_f(twin_f),
      .S(S), .valid(valid), .epoch(epoch), .lost_now(lost_now), .poison(poison), .inv_v(inv_v), .inv_e(inv_e),
      .sn_rts(sn_rts), .sn_fts(sn_fts), .sn_rstale(sn_rstale), .sn_fstale(sn_fstale),
      .sn_missed(sn_missed), .sn_last(sn_last), .sn_ord_r(sn_ord_r), .sn_ord_f(sn_ord_f),
      .sn_level(), .sn_tm_r(), .sn_tm_f(), .sn_am_r(), .sn_am_f(), .sn_rseen(), .sn_fseen(), .sn_r(), .sn_rshb(), .sn_fshb(), .sn_open(), .sn_w(),
      .f_cap_stage(f_cap_stage), .f_tm_r(f_tm_r), .f_tm_f(f_tm_f), .f_n(f_n), .f_cap_ok(f_cap_ok),
      .f_to_q1(f_to_q1), .f_q1(f_q1)
  );
endmodule

`default_nettype wire
