// SPDX-License-Identifier: Apache-2.0
// Relational check at the engine_sys host boundary. Slang resolves the
// hierarchical observations below without adding ports to the design.
// Use only pmem's formal implementation, not the in-module property suites.
// Equal initial Player and image, common pins/reset, common Player host
// cycles and common, equally accepted global updates. Referee programs,
// commands, observation reads and internal states may differ freely.
`define FORMAL
`include "pmem.v"
`undef FORMAL
`include "edge_ts.v"
`include "snapshot.v"
`include "verdict.v"
`include "engine.v"
`include "engine_sys.v"
`default_nettype none

// Program memory lemma. Two initially equal images stay equal at
// every address under identical writes, even with unrelated read requests.
// The watched address is arbitrary and constant throughout a run.
module isolation_memory (
    input wire clk, we,
    input wire [8:0] wa, ra, rb, watch,
    input wire [15:0] data
);
    reg first = 1;
    wire [15:0] qa, qb, va, vb;
    wire [8:0] aa, ab;
    pmem #(.WORDS(512)) a(clk, we, we ? wa : ra, data, qa, aa, watch, va);
    pmem #(.WORDS(512)) b(clk, we, we ? wa : rb, data, qb, ab, watch, vb);
    always @(posedge clk) begin
        first <= 0;
        if (first) assume(va == vb);
        else assume(watch == $past(watch));
        assert(va == vb);
        if (aa == watch && ab == watch) assert(qa == qb);
    end
endmodule

module isolation_formal (
    input wire clk, rst_n,
    input wire [7:0] ui_in, uio_in,
    input wire h_gwe, h_gcrc_we,
    input wire [2:0] h_gaddr,
    input wire [15:0] h_gwdata, h_gcrc,
    input wire player,
    // Each command bundles all the per-engine pins, even on idle cycles.
    input wire [67:0] p_cmd, r_cmd_a, r_cmd_b,
    input wire [10:0] obs_a, obs_b
);
    reg first = 1;
    always @(posedge clk) first <= 0;

    // Nibble p in words 2..5: [3:2] owner 01 is forbidden even with
    // mode 00. Word 7 bit 15 disables the independent non-PASS driver
    // when zero. Observation mux word 6 is deliberately unrestricted.
    function automatic passive(input [127:0] g);
        integer i;
        begin
            passive = !g[127];
            for (i = 0; i < 15; i = i + 1)
                if (g[32+4*i+2 +: 2] == 1) passive = 0;
        end
    endfunction

    for (genvar i = 0; i < 2; i++) begin : side
        wire [67:0] cmd = player ? p_cmd : (i == 0 ? r_cmd_a : r_cmd_b);
        wire [10:0] obs = i == 0 ? obs_a : obs_b;
        engine_sys #(.REFEREE_WORDS(512), .PLAYER_WORDS(512), .STATS_MINMAX(1)) dut (
            .clk(clk), .rst_n(rst_n), .ui_in(ui_in), .uio_in(uio_in),
            .h_gwe(h_gwe), .h_gaddr(h_gaddr), .h_gwdata(h_gwdata),
            .h_gcrc_we(h_gcrc_we), .h_gcrc(h_gcrc), .h_e(player),
            .h_we(cmd[0]), .h_addr(cmd[10:1]), .h_wdata(cmd[26:11]),
            .h_raddr(cmd[36:27]), .h_crc_we(cmd[37]), .h_crc(cmd[53:38]),
            .h_run(cmd[54]), .h_halt(cmd[55]), .h_in_push(cmd[56]),
            .h_in_data(cmd[64:57]), .h_out_pop(cmd[65]),
            .h_status_clear(cmd[66]), .h_fault_clear(cmd[67]),
            .h_vf_pop(obs[0]), .h_stats_latch(obs[1]), .h_stats_slot(obs[5:2]),
            .h_stats_idx(obs[8:6]), .h_stats_clear(obs[9]), .h_lost_clear(obs[10])
        );

        wire [127:0] config_words;
        for (genvar j = 0; j < 8; j++)
            assign config_words[j*16 +: 16] = dut.glob[j];
        wire [63:0] fifo;
        for (genvar j = 0; j < 4; j++)
            assign fifo[j*16 +: 16] = {dut.u_eng1.fin[j], dut.u_eng1.fout[j]};

        // The registered host read address and SRAM response in HALT
        // can reflect a Referee read. Only compare them when consumed.
        wire [9:0] check_addr = dut.checking[1] ? dut.u_eng1.ra : 0;
        wire [8:0] read_addr = (dut.running[1] || dut.checking[1]) ?
                                dut.u_eng1.u_pmem.f_raddr : 0;
    end

`define A side[0].dut
`define B side[1].dut
`define P0 side[0].dut.u_eng1
`define P1 side[1].dut.u_eng1
`define R0 side[0].dut.u_eng0
`define R1 side[1].dut.u_eng0
    // This state relation is assumed once. Match all FIFO slots even
    // when empty, so an invalid pop cannot hide different payloads.
`define ARCH(P) {P.pc, P.st, P.chk_idx, P.start_r, P.claims, P.crc_exp_e, P.crc_got_e, P.crc_got_g, \
                  P.X, P.Y, P.DL, P.TO, P.SRO, P.SRI, P.L, P.POLY, P.bs_tap, P.bs_inv, P.Z, \
                  P.RC, P.T, P.C, P.E, P.A, P.wd_stall, P.out_val, P.status, \
                  P.FX, P.FY, P.OX, P.OY, P.EX, P.EY, P.fin_rp, P.fin_wp, P.fin_n, \
                  P.fout_rp, P.fout_wp, P.fout_n}
    // The separate memory proof discharges the read guarantee below.
    // Check the real SRAM pins, including data only on writes.
    wire same_write = `P0.u_pmem.we == `P1.u_pmem.we &&
        (!`P0.u_pmem.we || {`P0.u_pmem.addr, `P0.u_pmem.din} ==
                            {`P1.u_pmem.addr, `P1.u_pmem.din});
    wire player_equal = (`ARCH(`P0) == `ARCH(`P1)) && side[0].fifo == side[1].fifo &&
                        side[0].check_addr == side[1].check_addr &&
                        side[0].read_addr == side[1].read_addr;
    wire common_equal = side[0].config_words == side[1].config_words &&
                        `A.g_crc_exp == `B.g_crc_exp && `A.ran[1] == `B.ran[1] &&
                        `A.now == `B.now && `A.sync1 == `B.sync1 && `A.sync2 == `B.sync2 &&
                        `A.u_edge.s1 == `B.u_edge.s1 && `A.u_edge.s2 == `B.u_edge.s2;
    wire passive_cfg = passive(side[0].config_words) && passive(side[1].config_words);
    wire pads_equal = {`A.uo_eng, `A.uio_out, `A.uio_oe} == {`B.uo_eng, `B.uio_out, `B.uio_oe};
    // Only the Referee can have a pending JUDGE. This is established by
    // reset and by every subsequent transition in a Player.
    wire no_judge = !`P0.j_v && !`P1.j_v;

    // Identical requests alone are insufficient for a global write:
    // acceptance depends on whether the respective Referee has halted.
    wire same_accept = `A.all_halted == `B.all_halted;
    wire [127:0] write_bits = {112'b0,h_gwdata} << (16*h_gaddr);
    always @(posedge clk) begin
`ifdef RESET_ENTRY
        // Synchronous reset establishes the relation even from different
        // flop contents. Claims and FIFO backing words have no reset.
        if (first) begin
            assume(!rst_n && !h_gwe && !h_gcrc_we && !player);
            assume(`P0.claims == `P1.claims && side[0].fifo == side[1].fifo);
        end else begin
            assert(common_equal && passive_cfg && no_judge);
            assert(player_equal && pads_equal);
        end
`else
        if (first) begin
            assume(common_equal && passive_cfg && no_judge);
            assume(player_equal);
        end
        if (h_gwe && `A.all_halted) assume(passive(write_bits));
`ifndef BOUNDARY
        if (h_gwe || h_gcrc_we) assume(same_accept);
        assert(common_equal);
        assert(passive_cfg && no_judge);
`ifndef WITNESS
        // Only use the RAM lemma for the SAME registered address. This
        // says nothing about fetch addresses, writes or the next state.
        if (`P0.u_pmem.f_raddr == `P1.u_pmem.f_raddr)
            assume(`P0.u_pmem.q == `P1.u_pmem.q);
`endif
        assert(same_write);
        assert(player_equal);
        assert(pads_equal);
        assert(`P0.in_sync == `P1.in_sync);
        assert(`P0.issue == `P1.issue);
`else
        // Deliberately omit same_accept. A common write can release one
        // halted Player's retained output while the other keeps driving.
        assume(rst_n && !h_gcrc_we && !player && r_cmd_a == 0 && r_cmd_b == 0);
        if (first) begin
            assume(`A.all_halted && `B.running[0] && `B.halted[1]);
            assume(!`P0.start && `A.ran[1] && `A.glob[2] == 9);
            assume(h_gwe && h_gaddr == 2 && h_gwdata == 9);
        end
        cover(!first && $past(first && `A.uio_oe[0] && `B.uio_oe[0]) &&
              !`A.uio_oe[0] && `B.uio_oe[0] && side[0].config_words == side[1].config_words);
`endif
`endif
    end
`ifdef WITNESS
    // Cover only: a loaded image at the RUN boundary. The Referees are on
    // their penultimate check cycle. The Players are one cycle behind.
    // No time shortcut in the induction task. Keep the actual SRAM, fetch,
    // trigger, edge path, snapshot, TSGET, JUDGE and verdict FIFO here.
    for (genvar s = 0; s < 2; s++) begin : image
`define D side[s].dut
`define R side[s].dut.u_eng0
`define P side[s].dut.u_eng1
        always @(posedge clk) if (first) begin
            // uio0: Player push-pull, observed by channel zero.
            assume(side[s].config_words == {16'h0,16'h1,48'h0,16'h9,16'h0602,16'h5246});
            assume(`D.g_crc_exp == 16'hb575 && `R.crc_got_g == 16'hb575 && `P.crc_got_g == 16'hb575);
            assume(`D.ran == 0 && `D.now == 0);
            assume(`D.u_edge.s1 == 1 && `D.u_edge.s2 == 1 && `D.u_edge.s3 == 1);
            assume(`D.u_edge.warm == 3);
            // CRCs over the first 548 / 549 image words and the full
            // 551 words (HALT padding, unused bounds and config zero).
            assume(`P.checking && `P.chk_idx == 556 && !`P.start && `P.ra == 548);
            assume(`P.crc_got_e == 16'h0ad2 && `P.crc_exp_e == 16'hf563);
            assume(`P.claims == 1 && `P.out_val == 15'h7fff);
            assume(`R.checking && `R.chk_idx == 557 && !`R.start && `R.ra == 549);
            assume(`R.crc_got_e == (s == 0 ? 16'h1903 : 16'haef8));
            assume(`R.crc_exp_e == (s == 0 ? 16'h5a70 : 16'he92f) && `R.claims == 0);
            assume(!`R.j_v && `R.fv_n == 0 && `R.fv_rp == 0 && `R.fv_wp == 0);
            assume(`R.cfg[0] == 0 && `R.cfg[4] == 5 && `R.cfg[5] == 0);
            // Player: SET high, WAITD 6, SET low, WAITD 14, SET high, spin.
            assume(`P.u_pmem.mem[0] == 16'h1010);
            assume(`P.u_pmem.mem[1] == 16'h4006);
            assume(`P.u_pmem.mem[2] == 16'h1000);
            assume(`P.u_pmem.mem[3] == 16'h400e);
            assume(`P.u_pmem.mem[4] == 16'h1010);
            assume(`P.u_pmem.mem[5] == 16'h5805);
            // TRIG CH0 rise, TMON 200, WAITS, TSGET X fall / Y rise,
            // RESYNC, JUDGE min 8 (A) or min 20 (B), spin.
            assume(`R.u_pmem.mem[0] == 16'h9010);
            assume(`R.u_pmem.mem[1] == 16'hb0c8);
            assume(`R.u_pmem.mem[2] == 16'h5000);
            assume(`R.u_pmem.mem[3] == 16'ha004);
            assume(`R.u_pmem.mem[4] == 16'ha020);
            assume(`R.u_pmem.mem[5] == 16'he800);
            assume(`R.u_pmem.mem[6] == (s == 0 ? 16'ha800 : 16'ha801));
            assume(`R.u_pmem.mem[7] == 16'h5807);
            assume(`R.bnd[0] == 8 && `R.bnd[1] == 0);
            assume(`R.bnd[2] == 20 && `R.bnd[3] == 0);
        end
`undef D
`undef P
`undef R
    end
    reg low_seen = 0, rise_seen = 0, read_seen = 0, matched = 1;
    always @(posedge clk) begin
        assume(rst_n && !h_gwe && !h_gcrc_we);
        assume(p_cmd == 0 && r_cmd_a == 0 && r_cmd_b == 0 && obs_a == 0 && obs_b == 0);
        assume(ui_in == 0 && uio_in == {7'b0, !`A.uio_oe[0] || `A.uio_out[0]});
        matched <= matched && player_equal && pads_equal;
        if (`A.uio_oe[0] && !`A.uio_out[0]) low_seen <= 1;
        if (low_seen && `A.et_rise[0] && `B.et_rise[0] &&
            `R0.hit_mr[0] && `R1.hit_mr[0]) rise_seen <= 1;
        if (rise_seen && `R0.tsget_now && `R1.tsget_now && `R0.S && `R1.S) read_seen <= 1;
        // One trace must connect all three milestones, in order.
        cover(matched && read_seen && `A.uio_oe[0] && `A.uio_out[0] && player_equal && pads_equal &&
              &`A.running && &`B.running &&
              `R0.j_m == 14 && `R1.j_m == 14 &&
              `A.vf_count == 1 && `B.vf_count == 1 &&
              `A.vf_data == 16'h4003 && `B.vf_data == 16'h8013);
    end
`endif
endmodule
