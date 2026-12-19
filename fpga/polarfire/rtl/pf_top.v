// SPDX-License-Identifier: Apache-2.0
//
// pf_top: the Referee chip (tt_um_shreyansh_referee, src/, unchanged) on the
// Microchip PolarFire SoC Discovery Kit (MPFS095T-1FCSG325E), in the FPGA fabric
// only (the RISC-V cores of the MSS are not used). Libero top module; built by
// fpga/polarfire/build.tcl. The pins are in fpga/polarfire/pins.pdc, copied
// from Microchip's own Discovery Kit constraint files (sources in its header).
//
//   REF_CLK_50MHz ── PF_CCC_C0 ── OUT0 60 MHz ── chip clk
//                              └─ OUT1 240 MHz ── cap_core (the capture)
//   PC ── USB-UART (FTDI, interface D) ── UART_RX / UART_TX ──┬─ chip host port (DIP1 off)
//                                                            └─ cap_core       (DIP1 on)
//   Pi header pin 5 (SCL) / pin 3 (SDA): open-drain I2C bus, shared by the chip's
//     own engine pins uio[2] / uio[3] (the Player's i2c_controller.s) and any
//     external I2C device wired to the header; the chip judges the pads.
//
// Chip pins
//   ui_in[3]  <- host UART (when DIP1 is off; idle high otherwise)
//   ui_in[4]  <- SDA pad (judge channel 0), registered once in clk60
//   ui_in[5]  <- SCL pad (judge channel 1), registered once in clk60
//   ui_in[0..2,6,7] <- 0
//   uio[2], uio[3] <-> the SCL, SDA pads (driven only where uio_oe = 1)
//   uio[0,1,4..7] <-> six other header pins (README: the pin table)
//   uo_out[0..3] -> four header pins (engine pins 8..11; any can be the G pin)
//   uo_out[4]   -> host UART TX (when DIP1 is off)
//
// Reset: the chip's rst_n is low until the PLL has locked, the device has
// finished its power-up initialisation (PF_INIT_MONITOR DEVICE_INIT_DONE), and
// while SWITCH2 (USER_RST, active low) is pressed; it rises 16 chip cycles after
// all three are good (asynchronous assert, synchronous release). The capture
// gets its own synchronised reset in the 240 MHz domain.
//
// LEDs (active high, checked on the board on 19 December 2026)
//   LED1 heartbeat (~1 Hz from the 60 MHz chip clock, off in reset)
//   LED2 the chip's UART TX was active in the last ~17 ms
//   LED3 SCL low in the last ~17 ms (I2C activity)
//   LED4 the capture is recording
//   LED5 the capture buffer is full
//   LED6 DIP1: the USB-UART talks to the capture, not the chip
//   LED7 chip uo_out[0] (engine pin 8)
`default_nettype none

module pf_top #(
    parameter integer CAP_HZ = 240000000,  // must match PF_CCC_C0's OUT1 (fpga/polarfire/components)
    parameter integer CAP_AW = 13,         // capture depth 2^13 = 8192 entries
    parameter integer CAP_BAUD = 115200    // the capture's UART (the chip's host port is 115200 at power-up)
) (
    input  wire       REF_CLK_50MHz,
    input  wire       UART_RX,      // from the FTDI (its TXD)
    output wire       UART_TX,      // to the FTDI (its RXD)
    input  wire       USER_RST_N,   // SWITCH2, pressed = 0
    input  wire       MARK_BTN,     // SWITCH1: recorded as the capture's mark probe
    input  wire       DIP1_N,       // DIP switch 1, active low (0 = on): on = the USB-UART talks to the capture
    inout  wire       I2C_SCL,      // Pi header pin 5
    inout  wire       I2C_SDA,      // Pi header pin 3
    inout  wire [5:0] GPIO_UIO,     // uio[0, 1, 4, 5, 6, 7]
    output wire [3:0] GPIO_UO,      // uo_out[0..3]
    output wire [6:0] LED
);
  // ---------------------------------------------------------------- clocks
  wire clk60, clk_cap, pll_lock, init_done;
  PF_CCC_C0 u_ccc (
      .REF_CLK_0    (REF_CLK_50MHz),
      .OUT0_FABCLK_0(clk60),
      .OUT1_FABCLK_0(clk_cap),
      .PLL_LOCK_0   (pll_lock)
  );
  PF_INIT_MONITOR_C0 u_init (.DEVICE_INIT_DONE(init_done));

  // ---------------------------------------------------------------- reset
  wire rst_req_n = pll_lock & init_done & USER_RST_N;
  reg [1:0] r60_sync;
  reg [4:0] rst_cnt;
  always @(posedge clk60 or negedge rst_req_n) begin
    if (!rst_req_n) begin
      r60_sync <= 2'b00;
      rst_cnt <= 5'd0;
    end else begin
      r60_sync <= {r60_sync[0], 1'b1};
      if (r60_sync[1] && !rst_cnt[4]) rst_cnt <= rst_cnt + 5'd1;
    end
  end
  wire chip_rst_n = rst_cnt[4];

  wire cap_req_n = pll_lock & init_done;  // the capture ignores the user reset
  reg [1:0] rc_sync;
  always @(posedge clk_cap or negedge cap_req_n) begin
    if (!cap_req_n) rc_sync <= 2'b00;
    else rc_sync <= {rc_sync[0], 1'b1};
  end
  wire cap_rst = !rc_sync[1];

  // ---------------------------------------------------------------- pads
  // Each engine pin: a pad driven with uio_out while uio_oe is 1, else
  // released (high impedance; the PDC turns on the weak pull-up). Open-drain
  // engine pins come out as uio_oe = 1 only while driving low, so SCL / SDA
  // stay an open-drain bus shared with any device on the header.
  wire [7:0] uio_in, uio_out, uio_oe, uo_out;
  assign I2C_SCL = uio_oe[2] ? uio_out[2] : 1'bz;
  assign I2C_SDA = uio_oe[3] ? uio_out[3] : 1'bz;
  wire scl_pad = I2C_SCL, sda_pad = I2C_SDA;
  localparam [47:0] UIO_MAP = {8'd7, 8'd6, 8'd5, 8'd4, 8'd1, 8'd0};  // GPIO_UIO[k] = uio[UIO_MAP[k]]
  genvar k;
  generate
    for (k = 0; k < 6; k = k + 1) begin : g_uio
      localparam integer U = {24'd0, UIO_MAP[8*k+:8]};
      assign GPIO_UIO[k] = uio_oe[U] ? uio_out[U] : 1'bz;
      assign uio_in[U] = GPIO_UIO[k];
    end
  endgenerate
  assign uio_in[2] = scl_pad;
  assign uio_in[3] = sda_pad;
  assign GPIO_UO = uo_out[3:0];

  // The judge channels: the pads registered once in clk60 (both alike, so the
  // extra cycle delays SDA and SCL equally and changes no interval).
  reg scl_q, sda_q;
  always @(posedge clk60) begin
    scl_q <= scl_pad;
    sda_q <= sda_pad;
  end

  // ---------------------------------------------------------------- the UART switch
  // DIP1 off: the PC talks to the chip; on: to the capture. (Flip it only while
  // the link is idle; the side not selected sees an idle-high line.)
  // DIP1 is active low on the board (checked 19 Dec 2026: the switch off reads 1).
  wire DIP1 = ~DIP1_N;
  wire host_rx = DIP1 ? 1'b1 : UART_RX;
  wire cap_rx = DIP1 ? UART_RX : 1'b1;
  wire cap_tx;
  assign UART_TX = DIP1 ? cap_tx : uo_out[4];

  // ---------------------------------------------------------------- the chip
  wire [7:0] ui_in = {2'b00,    // ui_in[7:6] judge channels 2, 3: unused
                      scl_q,    // ui_in[5]   judge channel 1 = SCL
                      sda_q,    // ui_in[4]   judge channel 0 = SDA
                      host_rx,  // ui_in[3]   host UART RX
                      3'b000};  // ui_in[2:0] engine inputs 8..10: unused
  tt_um_shreyansh_referee u_chip (
      .ui_in  (ui_in),
      .uo_out (uo_out),
      .uio_in (uio_in),
      .uio_out(uio_out),
      .uio_oe (uio_oe),
      .ena    (1'b1),
      .clk    (clk60),
      .rst_n  (chip_rst_n)
  );

  // ---------------------------------------------------------------- the capture
  // The same 31 probes, in the same order, as the Zynq build's ILA
  // (fpga/rtl/fpga_top.v), so tools/ila_check.py reads both alike.
  wire [30:0] probes = {MARK_BTN,    // 30     mark (SWITCH1)
                        chip_rst_n,  // 29     chip reset (clk60)
                        uio_oe,      // 28:21  engine pin enables (clk60)
                        uio_in,      // 20:13  engine pins 0..7, pads
                        uo_out,      // 12:5   engine pins 8..14, uo_out[4] = UART TX (clk60)
                        host_rx,     // 4      host UART -> chip (ui_in[3])
                        sda_q,       // 3      the chip's judge channel 0 (clk60)
                        scl_q,       // 2      the chip's judge channel 1
                        sda_pad,     // 1      SDA pad, raw
                        scl_pad};    // 0      SCL pad, raw
  wire cap_recording, cap_full;
  cap_core #(.W(31), .AW(CAP_AW), .HB(18), .CLK_HZ(CAP_HZ), .BAUD(CAP_BAUD)) u_cap (
      .clk(clk_cap), .rst(cap_rst), .probes_async(probes), .rx_async(cap_rx), .tx(cap_tx),
      .recording(cap_recording), .full(cap_full));

  // ---------------------------------------------------------------- LEDs
  localparam integer HB_BIT = 25;  // 2^26 cycles at 60 MHz = 1.1 s
  localparam integer ACT_BITS = 20;  // 2^20 cycles = 17 ms
  reg [HB_BIT:0] hb;
  reg [ACT_BITS-1:0] tx_act, scl_act;
  always @(posedge clk60) begin
    if (!chip_rst_n) begin
      hb <= {(HB_BIT + 1) {1'b0}};
      tx_act <= {ACT_BITS{1'b0}};
      scl_act <= {ACT_BITS{1'b0}};
    end else begin
      hb <= hb + 1'b1;
      tx_act <= !uo_out[4] ? {ACT_BITS{1'b1}} : tx_act - {{(ACT_BITS - 1) {1'b0}}, |tx_act};
      scl_act <= !scl_q ? {ACT_BITS{1'b1}} : scl_act - {{(ACT_BITS - 1) {1'b0}}, |scl_act};
    end
  end
  assign LED = {uo_out[0], DIP1, cap_full, cap_recording, |scl_act, |tx_act, hb[HB_BIT] & chip_rst_n};

  wire _unused = &{1'b0, uo_out[7:5]};
endmodule

`default_nettype wire
