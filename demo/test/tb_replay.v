// SPDX-License-Identifier: Apache-2.0
// Replays the page chip's inputs into src/*.v under Icarus Verilog, with IHP's own SRAM model, and compares every output
// in every clock cycle. Stimulus: one 32-bit word a line {uio_oe, uo_out, wires, ui_in} (demo/test/icarus.py).
`timescale 1ns / 1ps
`default_nettype none
module tb_replay;
  reg clk = 0, rst_n = 0;
  reg [7:0] ui = 8'hf8, uio = 8'hff;
  wire [7:0] uo, uio_out, uio_oe;
  tt_um_shreyansh_referee dut (.ui_in(ui), .uo_out(uo), .uio_in(uio), .uio_out(uio_out), .uio_oe(uio_oe), .ena(1'b1), .clk(clk), .rst_n(rst_n));
  integer f, n, bad, got;
  reg [31:0] w;
  reg [8*256:1] name;
  initial begin
    if (!$value$plusargs("stim=%s", name)) $finish;
    f = $fopen(name, "r"); n = 0; bad = 0;
    repeat (20) begin #4 clk = 1; #4 clk = 0; end
    rst_n = 1;
    repeat (20) begin #4 clk = 1; #4 clk = 0; end
    got = $fscanf(f, "%h\n", w);
    while (got == 1) begin
      ui = w[7:0]; uio = w[15:8];
      #4;
      if (uo !== w[23:16] || uio_oe !== w[31:24]) begin
        if (bad < 5) $display("cycle %0d: uo %h oe %h, the page's chip had uo %h oe %h", n, uo, uio_oe, w[23:16], w[31:24]);
        bad = bad + 1;
      end
      clk = 1; #4 clk = 0;
      n = n + 1;
      got = $fscanf(f, "%h\n", w);
    end
    $display("%0d cycles, %0d differ", n, bad);
    $finish;
  end
endmodule
