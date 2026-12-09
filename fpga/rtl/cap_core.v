// SPDX-License-Identifier: Apache-2.0
//
// cap_core: a small, vendor-neutral logic capture for the FPGA builds (plain
// Verilog-2005: no vendor primitive, no IP). It does the job of the Zynq build's
// Xilinx ILA on any FPGA: it samples a set of pins on its own fast clock (240 MHz
// on the PolarFire build, 4 x the chip clock), stores every change with a
// timestamp in an inferred RAM, and prints the stored samples as text over a
// UART. fpga/polarfire/cap_dump.py turns that text into the CSV that
// tools/ila_check.py reads, so the same checker works for both builds.
//
// Sampling (as fpga/rtl/fpga_top.v's ILA logic): every probe passes two flops in
// clk (s1 is the sampling point, s2 the second synchroniser flop); `p` is the
// registered sample and `chg` says it differs from the previous one. A heartbeat
// (every 2^HB samples, about 1.09 ms at 240 MHz) is stored even without a change,
// so an idle bus still shows the timeline. `ts` is the sample number (TSW bits;
// 40 bits = 76 minutes at 240 MHz).
//
// Storage: from arming until the buffer is full or a stop command, every sample
// with chg = 1 is written as {ts, p} at the next address: 2^AW entries.
//
// UART commands (one byte each, 8N1 at BAUD):
//   'a'  arm now: clear the buffer and record from the next sample on
//   'f'  arm on SCL fall: clear the buffer, record from the first sample where
//        probe bit 0 (the SCL pad) falls (that sample included)
//   'x'  stop recording (the buffer is kept)
//   'd'  dump (stops recording first): one header line, one line per entry,
//        then "END". All numbers are hex:
//          CAP <clk_hz:8> <W:2> <TSW:2> <count:4> <flags:1>
//          <ts:10> <probes:8>            (count lines, oldest first)
//          END
//        flags: bit 0 the buffer filled up, bit 1 still waiting for the trigger
//        when the dump started (nothing was recorded).
//   '?'  status: "S <state:1> <count:4>" (state 0 idle, 1 waiting for SCL to
//        fall, 2 recording, 3 dumping)
// Other bytes are ignored. Lines end with "\n".
`default_nettype none

module cap_core #(
    parameter integer W      = 31,           // probe bits (at most 31)
    parameter integer AW     = 13,           // 2^AW entries (at most 14)
    parameter integer HB     = 18,           // heartbeat every 2^HB samples
    parameter integer CLK_HZ = 240000000,    // this core's clock, printed in the header
    parameter integer BAUD   = 115200
) (
    input  wire         clk,
    input  wire         rst,         // synchronous to clk, active high
    input  wire [W-1:0] probes_async,
    input  wire         rx_async,    // UART from the PC (idle high)
    output reg          tx,          // UART to the PC (idle high)
    output wire         recording,   // for an LED
    output wire         full
);
  localparam integer DIV = (CLK_HZ + BAUD / 2) / BAUD;  // clocks per UART bit
  localparam integer DEPTH = 1 << AW;
  localparam integer TSW = 40;  // timestamp bits: 76 minutes at 240 MHz
  wire [31:0] w32 = W, tsw32 = TSW, div_m1 = DIV - 1, div_h = DIV / 2;

  // ---------------------------------------------------------------- sampling
  // The two synchroniser stages are kept apart from everything else so the
  // first one is the sampling point for every probe (see fpga/polarfire/README.md).
  (* syn_preserve = 1, keep = 1 *) reg [W-1:0] s1;
  (* syn_preserve = 1, keep = 1 *) reg [W-1:0] s2;
  reg [W-1:0] p;
  reg chg;
  reg [TSW-1:0] cnt, ts;
  always @(posedge clk) begin
    s1  <= probes_async;
    s2  <= s1;
    p   <= s2;
    chg <= (s2 != p) || (cnt[HB-1:0] == {HB{1'b0}});
    ts  <= cnt;
    cnt <= rst ? {TSW{1'b0}} : cnt + 1'b1;
  end

  // ---------------------------------------------------------------- UART receiver
  reg rx1, rx2;
  reg [15:0] rx_cnt;
  reg [3:0] rx_bit;
  reg [7:0] rx_sh;
  reg rx_busy, rx_valid;
  reg [7:0] rx_byte;
  always @(posedge clk) begin
    rx1 <= rx_async;
    rx2 <= rx1;
    rx_valid <= 1'b0;
    if (rst) begin
      rx_busy <= 1'b0;
      rx_cnt <= 16'd0;
      rx_bit <= 4'd0;
    end else if (!rx_busy) begin
      if (!rx2) begin  // start bit: sample it again half a bit later
        rx_busy <= 1'b1;
        rx_cnt <= div_h[15:0];
        rx_bit <= 4'd0;
      end
    end else if (rx_cnt != 16'd0) begin
      rx_cnt <= rx_cnt - 16'd1;
    end else begin
      rx_cnt <= div_m1[15:0];
      if (rx_bit == 4'd0) begin
        if (rx2) rx_busy <= 1'b0;  // a glitch, not a start bit
        rx_bit <= 4'd1;
      end else if (rx_bit <= 4'd8) begin
        rx_sh <= {rx2, rx_sh[7:1]};
        rx_bit <= rx_bit + 4'd1;
      end else begin  // stop bit
        rx_busy <= 1'b0;
        if (rx2) begin
          rx_valid <= 1'b1;
          rx_byte <= rx_sh;
        end
      end
    end
  end

  // ---------------------------------------------------------------- UART transmitter
  reg [15:0] tx_cnt;
  reg [3:0] tx_bit;
  reg [8:0] tx_sh;
  reg tx_busy, tx_go;
  reg [7:0] tx_byte;
  always @(posedge clk) begin
    if (rst) begin
      tx <= 1'b1;
      tx_busy <= 1'b0;
    end else if (!tx_busy) begin
      if (tx_go) begin
        tx <= 1'b0;  // start bit
        tx_sh <= {1'b1, tx_byte};
        tx_busy <= 1'b1;
        tx_bit <= 4'd0;
        tx_cnt <= div_m1[15:0];
      end
    end else if (tx_cnt != 16'd0) begin
      tx_cnt <= tx_cnt - 16'd1;
    end else begin
      tx_cnt <= div_m1[15:0];
      if (tx_bit == 4'd9) begin
        tx_busy <= 1'b0;  // the stop bit has been sent
      end else begin
        tx <= tx_sh[0];
        tx_sh <= {1'b1, tx_sh[8:1]};
        tx_bit <= tx_bit + 4'd1;
      end
    end
  end

  // ---------------------------------------------------------------- storage
  reg [TSW+W-1:0] mem[0:DEPTH-1];
  reg [TSW+W-1:0] rd;
  reg [AW:0] wp;  // entries stored (DEPTH = full)
  reg [AW-1:0] ra;
  localparam [1:0] S_IDLE = 2'd0, S_WAIT = 2'd1, S_REC = 2'd2, S_DUMP = 2'd3;
  reg [1:0] st;
  reg was_wait, prev_scl;
  wire scl_fell = prev_scl && !p[0];
  wire we = (st == S_REC || (st == S_WAIT && scl_fell)) && chg && !wp[AW];
  always @(posedge clk) begin
    if (we) mem[wp[AW-1:0]] <= {ts, p};
    rd <= mem[ra];
  end
  assign recording = (st == S_REC);
  assign full = wp[AW];

  // ---------------------------------------------------------------- text output
  function [7:0] hexc(input [3:0] n);
    hexc = (n < 4'd10) ? 8'h30 + {4'd0, n} : 8'h57 + {4'd0, n};  // 0-9, a-f
  endfunction

  // A line is up to 32 characters, built as text in `line` (first character in
  // the top byte) and sent from the top.
  localparam integer LC = 32;
  reg [8*LC-1:0] line;
  reg [5:0] line_n;  // characters left in this line
  reg [AW:0] di;     // next entry to dump
  reg [2:0] ph;      // dump phase: 0 header, 1 read, 2 wait, 3 format, 4 send line, 5 END
  reg [AW:0] n_dump;
  wire [39:0] rd_ts = rd[TSW+W-1:W];
  wire [31:0] rd_p = {{(32 - W) {1'b0}}, rd[W-1:0]};
  wire [31:0] hz = CLK_HZ;
  wire [15:0] cnt16 = {{(15 - AW) {1'b0}}, wp};
  always @(posedge clk) begin
    tx_go <= 1'b0;
    prev_scl <= p[0];
    if (rst) begin
      st <= S_IDLE;
      wp <= {(AW + 1) {1'b0}};
      was_wait <= 1'b0;
      ra <= {AW{1'b0}};
      line_n <= 6'd0;
      ph <= 3'd0;
    end else begin
      if (we) wp <= wp + 1'b1;
      if (st == S_REC && wp[AW]) st <= S_IDLE;  // full: stop
      if (st == S_WAIT && we) st <= S_REC;      // the trigger sample was stored
      // commands (ignored while dumping)
      if (rx_valid && st != S_DUMP) begin
        case (rx_byte)
          8'h61: begin  // 'a'
            wp <= {(AW + 1) {1'b0}};
            st <= S_REC;
          end
          8'h66: begin  // 'f'
            wp <= {(AW + 1) {1'b0}};
            st <= S_WAIT;
          end
          8'h78: st <= S_IDLE;  // 'x'
          8'h64: begin          // 'd'
            was_wait <= (st == S_WAIT);  // flags bit 1: the trigger never came
            n_dump <= wp;
            di <= {(AW + 1) {1'b0}};
            st <= S_DUMP;
            ph <= 3'd0;
          end
          8'h3f: begin  // '?': "S s cccc\n"
            line <= {8'h53, 8'h20, hexc({2'b00, st}), 8'h20, hexc(cnt16[15:12]), hexc(cnt16[11:8]),
                     hexc(cnt16[7:4]), hexc(cnt16[3:0]), 8'h0a, {(8 * (LC - 9)) {1'b0}}};
            line_n <= 6'd9;
          end
          default: ;
        endcase
      end
      // the dump
      if (st == S_DUMP && line_n == 6'd0) begin
        case (ph)
          3'd0: begin  // header
            line <= {"CAP ", hexc(hz[31:28]), hexc(hz[27:24]), hexc(hz[23:20]), hexc(hz[19:16]),
                     hexc(hz[15:12]), hexc(hz[11:8]), hexc(hz[7:4]), hexc(hz[3:0]), 8'h20,
                     hexc(w32[7:4]), hexc(w32[3:0]), 8'h20, hexc(tsw32[7:4]), hexc(tsw32[3:0]), 8'h20,
                     hexc(cnt16[15:12]), hexc(cnt16[11:8]), hexc(cnt16[7:4]), hexc(cnt16[3:0]), 8'h20,
                     hexc({2'b00, was_wait, wp[AW]}), 8'h0a, {(8 * (LC - 26)) {1'b0}}};
            line_n <= 6'd26;
            ph <= 3'd1;
          end
          3'd1: begin  // read the next entry, or finish
            if (di == n_dump) begin
              line <= {"END", 8'h0a, {(8 * (LC - 4)) {1'b0}}};
              line_n <= 6'd4;
              ph <= 3'd5;
            end else begin
              ra <= di[AW-1:0];
              ph <= 3'd2;
            end
          end
          3'd2: ph <= 3'd3;  // the RAM's read register
          3'd3: begin
            line <= {hexc(rd_ts[39:36]), hexc(rd_ts[35:32]), hexc(rd_ts[31:28]), hexc(rd_ts[27:24]),
                     hexc(rd_ts[23:20]), hexc(rd_ts[19:16]), hexc(rd_ts[15:12]), hexc(rd_ts[11:8]),
                     hexc(rd_ts[7:4]), hexc(rd_ts[3:0]), 8'h20,
                     hexc(rd_p[31:28]), hexc(rd_p[27:24]), hexc(rd_p[23:20]), hexc(rd_p[19:16]),
                     hexc(rd_p[15:12]), hexc(rd_p[11:8]), hexc(rd_p[7:4]), hexc(rd_p[3:0]), 8'h0a,
                     {(8 * (LC - 20)) {1'b0}}};
            line_n <= 6'd20;
            di <= di + 1'b1;
            ph <= 3'd1;
          end
          default: begin  // 5: END sent
            st <= S_IDLE;
            was_wait <= 1'b0;
          end
        endcase
      end
      // send the line, one character at a time
      if (line_n != 6'd0 && !tx_busy && !tx_go) begin
        tx_byte <= line[8*LC-1-:8];
        tx_go <= 1'b1;
        line <= {line[8*LC-9:0], 8'h00};
        line_n <= line_n - 6'd1;
      end
    end
  end
  // (only the low bits of these constants are printed / counted)
  wire _unused = &{1'b0, w32[31:8], tsw32[31:8], div_m1[31:16], div_h[31:16]};
endmodule

`default_nettype wire
