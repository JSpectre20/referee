// SPDX-License-Identifier: Apache-2.0
// Unit test of fpga/rtl/cap_core.v (Icarus): arm, toggle probes, dump, check the text.
// A fast UART (12 Mbaud at 240 MHz: 20 clocks a bit) keeps the run short.
`timescale 1ns / 1ps
`default_nettype none
module tb_cap;
  reg clk = 1'b0;
  always #2.0833 clk = ~clk;
  reg rst = 1'b1;
  reg [30:0] pr = 31'd0;
  reg rx = 1'b1;
  wire tx, recording, full;
  cap_core #(.W(31), .AW(4), .HB(10), .CLK_HZ(240000000), .BAUD(12000000)) dut (
      .clk(clk), .rst(rst), .probes_async(pr), .rx_async(rx), .tx(tx),
      .recording(recording), .full(full));
  localparam real BIT = 1000.0 / 12.0;  // ns
  task send(input [7:0] b);
    integer i;
    begin
      rx = 1'b0; #(BIT);
      for (i = 0; i < 8; i = i + 1) begin rx = b[i]; #(BIT); end
      rx = 1'b1; #(BIT);
    end
  endtask
  // receiver: collect characters into text
  reg [8*4096-1:0] text = 0;
  integer nch = 0;
  reg [7:0] c;
  integer j;
  always begin
    @(negedge tx);
    #(BIT * 1.5);
    for (j = 0; j < 8; j = j + 1) begin c[j] = tx; #(BIT); end
    text = {text[8*4095-1:0], c};
    nch = nch + 1;
  end
  integer errors = 0, k, n0, i, nexp;
  reg [7:0] exp[0:2047];
  reg [8*32-1:0] ln;
  task add_str(input [8*32-1:0] str, input integer len);
    integer q;
    begin
      for (q = len - 1; q >= 0; q = q - 1) begin
        exp[nexp] = str[8*q+:8];
        nexp = nexp + 1;
      end
    end
  endtask
  initial begin
    #100 rst = 1'b0;
    #200 send("f");              // wait for SCL (bit 0) to fall
    #300 pr[0] = 1'b1;           // a rise: not stored (waiting)
    #300 pr[5] = 1'b1;           // not stored either
    #300 pr[0] = 1'b0;           // the trigger: stored
    #300 pr[30] = 1'b1;
    #300 pr[0] = 1'b1;
    #300 pr[0] = 1'b0;
    #300 send("?");
    #12000;  // 9 characters at 12 Mbaud
    if (nch != 9 || text[8*9-1:0] != "S 2 0004\n") begin
      errors = errors + 1;
      $display("FAIL: status line");
    end
    n0 = nch;
    send("d");
    #200000;
    // the expected dump, from the core's RAM
    nexp = 0;
    $sformat(ln, "CAP 0e4e1c00 1f 28 %04h 0\n", dut.wp);
    add_str(ln, 26);
    for (i = 0; i < dut.wp; i = i + 1) begin
      $sformat(ln, "%010h %08h\n", dut.mem[i][70:31], {1'b0, dut.mem[i][30:0]});
      add_str(ln, 20);
    end
    add_str("END\n", 4);
    $display("received %0d characters after 'd' (expected %0d):", nch - n0, nexp);
    for (k = nch - n0 - 1; k >= 0; k = k - 1) $write("%c", text[8*k+:8]);
    if (nch - n0 != nexp) errors = errors + 1;
    else
      for (k = 0; k < nexp; k = k + 1)
        if (text[8*(nexp-1-k)+:8] !== exp[k]) begin
          if (errors < 3) $display("FAIL: character %0d: got %c, expected %c", k, text[8*(nexp-1-k)+:8], exp[k]);
          errors = errors + 1;
        end
    // stored: the trigger, then the 3 changes, then only heartbeats (every 2^HB = 1024 samples)
    if (dut.wp < 5 || dut.mem[1][30:0] !== 31'h40000020 || dut.mem[2][30:0] !== 31'h40000021 ||
        dut.mem[3][30:0] !== 31'h40000020) begin
      errors = errors + 1;
      $display("FAIL: the stored samples are not trigger + 3 changes (%0d stored)", dut.wp);
    end
    for (i = 4; i < dut.wp; i = i + 1)
      if (dut.mem[i][40:31] !== 10'd0 || dut.mem[i][30:0] !== 31'h40000020) begin
        errors = errors + 1;
        $display("FAIL: sample %0d is not a heartbeat", i);
      end
    if (dut.mem[0][30:0] !== 31'h20) begin
      errors = errors + 1;
      $display("FAIL: the first stored sample must be the SCL fall (probes 0x20)");
    end
    if (errors == 0) $display("PASS: cap unit");
    else $display("FAIL: %0d errors", errors);
    $finish;
  end
endmodule
`default_nettype wire
