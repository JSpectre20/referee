// SPDX-License-Identifier: Apache-2.0
// Icarus check of blinky.v with the second shortened (iverilog -DSHORT is not used: the
// testbench forces the second counter instead). Decodes the UART and checks the message.
`timescale 1ns/1ps
module tb_blinky;
  reg clk = 0, dip = 0, rx = 1;
  always #10 clk = ~clk;
  wire tx; wire [6:0] led;
  blinky dut (.REF_CLK_50MHz(clk), .DIP1_N(~dip), .UART_RX(rx), .UART_TX(tx), .LED(led));
  reg [8*40-1:0] got; integer n, k; reg [7:0] c;
  task rx_line;  // collect characters until \n
    begin
      got = 0; n = 0; c = 0;
      while (c != 8'h0a) begin
        @(negedge tx); #(8680/2);
        for (k = 0; k < 8; k = k + 1) begin #8680; c[k] = tx; end
        #8680; if (tx !== 1'b1) begin $display("FAIL: stop bit"); $finish; end
        got = {got[8*39-1:0], c}; n = n + 1;
      end
    end
  endtask
  initial begin
    dut.sec_cnt = 26'd49_999_990; dut.busy = 0; dut.tx = 1; dut.baud_cnt = 0;
    dut.pos = 7; dut.run_cnt = 0; dut.led1 = 0;
    rx_line;
    if (n != 37 || got[8*37-1:0] != "Hello from the PolarFire (DIP1 off)\015\012") begin
      $display("FAIL: got %0d chars '%s'", n, got); $finish; end
    if (led[0] !== 1'b1) begin $display("FAIL: LED1 did not toggle"); $finish; end
    if (led[6:1] !== 6'b000001) begin $display("FAIL: running light %b", led[6:1]); $finish; end
    dip = 1; @(posedge clk); dut.sec_cnt = 26'd49_999_990;
    rx_line;
    if (n != 37 || got[8*37-1:0] != "Hello from the PolarFire (DIP1 on) \015\012") begin
      $display("FAIL: got %0d chars '%s'", n, got); $finish; end
    // between messages the board echoes the PC's line
    #20000; if (dut.busy) begin $display("FAIL: still busy"); $finish; end
    rx = 0; #100; if (tx !== 1'b0) begin $display("FAIL: no echo of a 0"); $finish; end
    rx = 1; #100; if (tx !== 1'b1) begin $display("FAIL: no echo of a 1"); $finish; end
    $display("PASS: blinky (two messages, the echo, LED1 toggles, the running light starts at LED2)");
    $finish;
  end
endmodule
