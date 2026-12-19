// SPDX-License-Identifier: Apache-2.0
//
// A first test of the PolarFire SoC Discovery Kit, before the Referee build: no Microchip
// cores, no PLL, no reset, only the 50 MHz oscillator, the LEDs, DIP switch 1 and the
// USB-UART. If this works, the Libero install, the licence, the programmer and the board's
// UART are all fine. fpga/polarfire/blinky/README.md says how to build and run it.
//
//   LED1        blinks once a second
//   LED2..LED7  a light running back and forth (twice as fast with DIP1 on)
//   UART TX     "Hello from the PolarFire (DIP1 off)" or "(DIP1 on)" once a second,
//               115200 baud 8N1, on the FTDI's interface D (the COM port the Referee uses);
//               between messages every character typed is echoed back (UART RX -> TX)
//
// No reset: every register recovers from any power-up value within one second.
`default_nettype none
module blinky (
    input  wire       REF_CLK_50MHz,
    input  wire       DIP1_N,       // DIP switch 1, active low: on = 0 (checked on the board)
    input  wire       UART_RX,      // echoed to UART_TX between messages
    output wire       UART_TX,
    output wire [6:0] LED
);
  wire clk = REF_CLK_50MHz;
  wire DIP1 = ~DIP1_N;  // 1 = the switch is on

  // one tick per second, and a faster one for the running light
  reg [25:0] sec_cnt;
  wire sec = (sec_cnt >= 26'd49_999_999);
  always @(posedge clk) sec_cnt <= sec ? 26'd0 : sec_cnt + 26'd1;

  reg [22:0] run_cnt;
  wire run_tick = DIP1 ? (run_cnt[21:0] == 22'd0) : (run_cnt == 23'd0);
  always @(posedge clk) run_cnt <= run_cnt + 23'd1;

  reg led1;
  always @(posedge clk) if (sec) led1 <= ~led1;

  reg [2:0] pos;   // 0..5: which of LED2..LED7 is on
  reg       dir;   // 1: towards LED7
  always @(posedge clk)
    if (pos > 3'd5) begin pos <= 3'd0; dir <= 1'b1; end
    else if (run_tick) begin
      if (dir && pos == 3'd5) begin dir <= 1'b0; pos <= 3'd4; end
      else if (!dir && pos == 3'd0) begin dir <= 1'b1; pos <= 3'd1; end
      else pos <= dir ? pos + 3'd1 : pos - 3'd1;
    end
  assign LED = {6'b000001 << pos, led1};

  // the message, sent once a second
  localparam N = 37;  // characters
  function [7:0] msg(input [5:0] i, input on);
    case (i)
      0: msg = "H";  1: msg = "e";  2: msg = "l";  3: msg = "l";  4: msg = "o";  5: msg = " ";
      6: msg = "f";  7: msg = "r";  8: msg = "o";  9: msg = "m"; 10: msg = " "; 11: msg = "t";
      12: msg = "h"; 13: msg = "e"; 14: msg = " "; 15: msg = "P"; 16: msg = "o"; 17: msg = "l";
      18: msg = "a"; 19: msg = "r"; 20: msg = "F"; 21: msg = "i"; 22: msg = "r"; 23: msg = "e";
      24: msg = " "; 25: msg = "("; 26: msg = "D"; 27: msg = "I"; 28: msg = "P"; 29: msg = "1";
      30: msg = " "; 31: msg = "o"; 32: msg = on ? "n" : "f"; 33: msg = on ? ")" : "f";
      34: msg = on ? " " : ")"; 35: msg = 8'h0d; 36: msg = 8'h0a;
      default: msg = " ";
    endcase
  endfunction

  // 115200 baud from 50 MHz: 434 clocks per bit (+0.01 %)
  reg [8:0] baud_cnt;
  wire bit_tick = (baud_cnt >= 9'd433);
  always @(posedge clk) baud_cnt <= bit_tick ? 9'd0 : baud_cnt + 9'd1;

  reg       busy;
  reg [5:0] ch;      // character index
  reg [3:0] bitn;    // 0 start, 1..8 data, 9 stop
  reg       on_q;    // DIP1, sampled at the start of a message
  reg       tx;
  wire [7:0] cur = msg(ch, on_q);
  /* verilator lint_off UNUSEDSIGNAL */
  wire [3:0] bm1 = bitn - 4'd1;
  /* verilator lint_on UNUSEDSIGNAL */
  wire [2:0] bidx = bm1[2:0];  // data bit 0..7 (bitn 1..8)
  always @(posedge clk) begin
    if (!busy) begin
      tx <= 1'b1;
      ch <= 6'd0;
      bitn <= 4'd0;
      if (sec) begin busy <= 1'b1; on_q <= DIP1; end
    end else if (ch >= N || bitn > 4'd9) begin
      busy <= 1'b0;
    end else if (bit_tick) begin
      tx <= (bitn == 4'd0) ? 1'b0 : (bitn == 4'd9) ? 1'b1 : cur[bidx];
      if (bitn == 4'd9) begin bitn <= 4'd0; ch <= ch + 6'd1; end
      else bitn <= bitn + 4'd1;
    end
  end
  // between messages the PC's own characters come straight back: checks the receive direction
  assign UART_TX = busy ? tx : UART_RX;
endmodule
`default_nettype wire
