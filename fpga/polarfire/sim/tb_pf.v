// SPDX-License-Identifier: Apache-2.0
//
// End-to-end simulation of fpga/polarfire/rtl/pf_top.v (the PolarFire SoC Discovery Kit
// build) with the chip at 60 MHz. fpga/sim/zynq_ps_model.v plays the outside world here
// (u_ext): the PC on the USB-UART, an I2C controller and an I2C target at 0x50 wired to the
// Pi header's SCL / SDA (what a Pico 2 and a 24C02 EEPROM would be on the board).
// fpga/polarfire/pf_ip_models.v stands in for Microchip's PLL and init monitor.
// Run: fpga/polarfire/sim/run.sh
//
// Checks (as fpga/sim/tb_fpga.v, plus the capture):
//   1. With DIP1 off, at 115200: identify 49 00 00 00 -> 06 52.
//   2. Every load packet of firmware/engine/i2c_setup_referee.s is ACKed; RUN is ACKed.
//   3. DIP1 on: 'a' arms the capture (cap_core); DIP1 off again.
//   4. I2C traffic over the open-drain header pins: write and read back at 400 kHz and
//      100 kHz (the target stretches SCL once), then a byte with SDA changing 40 ns before
//      each SCL rise.
//   5. The judge channels follow the pads; stats 0 has one verdict per SCL rise, the bad
//      byte gives VIOLATIONs; drain returns them.
//   6. DIP1 on: '?' answers "S 2 nnnn" (recording) through the UART switch at 115200; 'x'
//      stops. The stored samples are then written in cap_core's dump format to
//      fpga/polarfire/sim/out/run/cap.txt straight from the core's RAM (sending them over a
//      simulated 115200 UART would take hours of simulation; tb_cap.v checks the core's own
//      UART dump against the same format). run.sh converts it with cap_dump.py and runs
//      tools/ila_check.py on it, as on a board run, with a negative control.
`timescale 1ns / 1ps
`default_nettype none

module tb_pf;
  wire i2c_scl, i2c_sda;
  wire [5:0] gpio_uio;
  wire [3:0] gpio_uo;
  wire [6:0] led;
  pullup (i2c_scl);
  pullup (i2c_sda);
  pullup (gpio_uio[0]); pullup (gpio_uio[1]); pullup (gpio_uio[2]);
  pullup (gpio_uio[3]); pullup (gpio_uio[4]); pullup (gpio_uio[5]);
  reg ref_clk = 1'b0;  // the board's 50 MHz oscillator (the PLL model makes its own clocks)
  always #10 ref_clk = ~ref_clk;
  reg dip1 = 1'b0, mark = 1'b0, user_rst_n = 1'b1;
  wire uart_pc_to_fpga, uart_fpga_to_pc;

  pf_top dut (
      .REF_CLK_50MHz(ref_clk), .UART_RX(uart_pc_to_fpga), .UART_TX(uart_fpga_to_pc),
      .USER_RST_N(user_rst_n), .MARK_BTN(mark), .DIP1_N(~dip1), .I2C_SCL(i2c_scl), .I2C_SDA(i2c_sda),
      .GPIO_UIO(gpio_uio), .GPIO_UO(gpio_uo), .LED(led)
  );

  // The outside world: PC UART, I2C controller (IIC_0) and target (IIC_1) on the header pins.
  wire c_scl_o, c_scl_t, c_sda_o, c_sda_t, t_scl_o, t_scl_t, t_sda_o, t_sda_t;
  wire [19:0] gpio_o, gpio_t;
  wire ext_clk60, ext_locked, ext_rst_n;
  wire [14:0] DDR_addr; wire [2:0] DDR_ba; wire [3:0] DDR_dm, DDR_dqs_n, DDR_dqs_p;
  wire [31:0] DDR_dq; wire [53:0] FIXED_IO_mio;
  wire DDR_cas_n, DDR_ck_n, DDR_ck_p, DDR_cke, DDR_cs_n, DDR_odt, DDR_ras_n, DDR_reset_n,
       DDR_we_n, FIXED_IO_ddr_vrn, FIXED_IO_ddr_vrp, FIXED_IO_ps_clk, FIXED_IO_ps_porb,
       FIXED_IO_ps_srstb;
  zynq_ps u_ext (
      .DDR_addr(DDR_addr), .DDR_ba(DDR_ba), .DDR_cas_n(DDR_cas_n), .DDR_ck_n(DDR_ck_n),
      .DDR_ck_p(DDR_ck_p), .DDR_cke(DDR_cke), .DDR_cs_n(DDR_cs_n), .DDR_dm(DDR_dm),
      .DDR_dq(DDR_dq), .DDR_dqs_n(DDR_dqs_n), .DDR_dqs_p(DDR_dqs_p), .DDR_odt(DDR_odt),
      .DDR_ras_n(DDR_ras_n), .DDR_reset_n(DDR_reset_n), .DDR_we_n(DDR_we_n),
      .FIXED_IO_ddr_vrn(FIXED_IO_ddr_vrn), .FIXED_IO_ddr_vrp(FIXED_IO_ddr_vrp),
      .FIXED_IO_mio(FIXED_IO_mio), .FIXED_IO_ps_clk(FIXED_IO_ps_clk),
      .FIXED_IO_ps_porb(FIXED_IO_ps_porb), .FIXED_IO_ps_srstb(FIXED_IO_ps_srstb),
      .clk60(ext_clk60), .mmcm_locked(ext_locked), .ps_rst_n(ext_rst_n),
      .IIC_0_scl_i(i2c_scl), .IIC_0_scl_o(c_scl_o), .IIC_0_scl_t(c_scl_t),
      .IIC_0_sda_i(i2c_sda), .IIC_0_sda_o(c_sda_o), .IIC_0_sda_t(c_sda_t),
      .IIC_1_scl_i(i2c_scl), .IIC_1_scl_o(t_scl_o), .IIC_1_scl_t(t_scl_t),
      .IIC_1_sda_i(i2c_sda), .IIC_1_sda_o(t_sda_o), .IIC_1_sda_t(t_sda_t),
      .UART_EMIO_txd(uart_pc_to_fpga), .UART_EMIO_rxd(uart_fpga_to_pc),
      .GPIO_0_tri_i(20'd0), .GPIO_0_tri_o(gpio_o), .GPIO_0_tri_t(gpio_t)
  );
  // open drain: a device pulls the line low while its _t is 0 (its _o is always 0)
  assign i2c_scl = (!c_scl_t && !c_scl_o) ? 1'b0 : 1'bz;
  assign i2c_sda = (!c_sda_t && !c_sda_o) ? 1'b0 : 1'bz;
  assign i2c_scl = (!t_scl_t && !t_scl_o) ? 1'b0 : 1'bz;
  assign i2c_sda = (!t_sda_t && !t_sda_o) ? 1'b0 : 1'bz;

  // Optional waveform: +vcd
  initial if ($test$plusargs("vcd")) begin
    $dumpfile("fpga/polarfire/sim/out/tb_pf.vcd");
    $dumpvars(0, tb_pf);
  end

  integer errors = 0;
  task check(input cond, input [8*80-1:0] what);
    begin
      if (!cond) begin
        errors = errors + 1;
        $display("FAIL: %0s", what);
      end
    end
  endtask

  // ---------------------------------------------------------------- bus monitors
  // Edges on the pads, and the same edges as the chip's judge channels see them.
  integer scl_rises = 0, scl_edges = 0, sda_edges = 0, j_scl_edges = 0, j_sda_edges = 0;
  always @(posedge i2c_scl) scl_rises = scl_rises + 1;
  always @(i2c_scl) scl_edges = scl_edges + 1;
  always @(i2c_sda) sda_edges = sda_edges + 1;
  always @(dut.u_chip.ui_in[5]) j_scl_edges = j_scl_edges + 1;
  always @(dut.u_chip.ui_in[4]) j_sda_edges = j_sda_edges + 1;

  // ---------------------------------------------------------------- host side
  reg [31:0] pkts[0:1023];
  integer npkt;
  reg [7:0] r0, r1;

  task transact(input [31:0] p, output [7:0] st, output [7:0] data);
    integer n0;
    begin
      n0 = u_ext.rx_n;
      u_ext.uart_send(p[31:24]);
      u_ext.uart_send(p[23:16]);
      u_ext.uart_send(p[15:8]);
      u_ext.uart_send(p[7:0]);
      fork : wait_reply
        wait (u_ext.rx_n >= n0 + 2);
        begin
          #2_000_000;
          $display("FAIL: no reply to %08h", p);
          errors = errors + 1;
        end
      join_any
      disable wait_reply;
      st = u_ext.rx_buf[n0 % 1024];
      data = u_ext.rx_buf[(n0 + 1) % 1024];
    end
  endtask

  task stat16(input [7:0] idx, output [15:0] v);
    reg [7:0] s, hi, lo;
    begin
      transact({8'h73, 8'h00, idx, 8'h01}, s, hi);
      transact({8'h73, 8'h00, idx, 8'h00}, s, lo);
      v = {hi, lo};
    end
  endtask

  // ---------------------------------------------------------------- I2C helpers
  reg nack;
  reg [7:0] rb;
  task i2c_write(input [7:0] ptr, input [31:0] d);
    integer i;
    begin
      u_ext.m_start;
      u_ext.m_write_byte(8'hA0, u_ext.t_su, nack); check(!nack, "address ACK (write)");
      u_ext.m_write_byte(ptr, u_ext.t_su, nack);  check(!nack, "pointer ACK");
      for (i = 3; i >= 0; i = i - 1) begin
        u_ext.m_write_byte(d[8*i +: 8], u_ext.t_su, nack); check(!nack, "data ACK");
      end
      u_ext.m_stop;
    end
  endtask
  task i2c_read_check(input [7:0] ptr, input [31:0] d);
    integer i;
    begin
      u_ext.m_start;
      u_ext.m_write_byte(8'hA0, u_ext.t_su, nack); check(!nack, "address ACK (ptr)");
      u_ext.m_write_byte(ptr, u_ext.t_su, nack);  check(!nack, "pointer ACK (read)");
      u_ext.m_rstart;
      u_ext.m_write_byte(8'hA1, u_ext.t_su, nack); check(!nack, "address ACK (read)");
      for (i = 3; i >= 0; i = i - 1) begin
        u_ext.m_read_byte(rb, i == 0);
        check(rb == d[8*i +: 8], "read-back data");
      end
      u_ext.m_stop;
    end
  endtask

  // ---------------------------------------------------------------- the test
  integer i, rises0, n, fd;
  integer e0_scl, e0_sda, e0_jscl, e0_jsda;
  reg [15:0] npass, nviol, nind, smin, smax;
  reg [15:0] slot;
  integer viol_drained, vf;
  initial begin
    #500_000_000;
    $display("FAIL: global timeout");
    $finish;
  end

  initial begin
    fd = $fopen("fpga/polarfire/sim/out/packets.hex", "r");
    if (fd == 0) begin
      $display("FAIL: run fpga/sim/gen_packets.py first");
      $finish;
    end
    npkt = 0;
    while (npkt < 1024 && $fscanf(fd, "%h\n", pkts[npkt]) == 1) npkt = npkt + 1;
    if (!$feof(fd)) begin
      $display("FAIL: more than 1024 host packets in packets.hex, or a line that is not hex");
      $finish;
    end
    $fclose(fd);
    if (pkts[npkt-1] !== 32'h52000100) begin
      $display("FAIL: the last packet is not the RUN of engine 0 (the load was cut short?)");
      $finish;
    end
    $display("%0d host packets", npkt);

    wait (dut.chip_rst_n === 1'b1);
    wait (dut.cap_rst === 1'b0);
    #2000;

    // 1 + 2: identify, load, run (all at 115200, through the EMIO UART)
    for (i = 0; i < npkt; i = i + 1) begin
      transact(pkts[i], r0, r1);
      if (i == 0) begin
        $display("identify: 49 00 00 00 -> %02h %02h (expect 06 52)", r0, r1);
        check(r0 == 8'h06 && r1 == 8'h52, "identify reply 06 52");
      end else begin
        check(r0 == 8'h06, "load/run packet ACK");
        if (r0 != 8'h06) $display("  packet %0d %08h -> %02h %02h", i, pkts[i], r0, r1);
      end
    end
    $display("loaded and running at t = %0t ns", $time);
    rises0 = scl_rises;
    e0_scl = scl_edges; e0_sda = sda_edges; e0_jscl = j_scl_edges; e0_jsda = j_sda_edges;
    // 3: arm the capture from RUN on (DIP1 on, 'a', DIP1 off), like the board run's steps
    dip1 = 1'b1;
    #20000;
    u_ext.uart_send(8'h61);
    #20000;
    check(dut.u_cap.recording === 1'b1, "the capture records after 'a'");
    dip1 = 1'b0;
    #20000;
    mark = 1'b1;  // SWITCH1 pressed during the traffic: recorded as the mark probe

    // 3: traffic. 400 kHz
    u_ext.t_low = 1300.0; u_ext.t_high = 1200.0; u_ext.t_su = 600.0;
    i2c_write(8'h10, 32'ha53c5ac3);
    #5000;
    i2c_read_check(8'h10, 32'ha53c5ac3);
    #5000;
    // 100 kHz
    u_ext.t_low = 4700.0; u_ext.t_high = 4000.0; u_ext.t_su = 2000.0;
    i2c_write(8'h20, 32'h01020304);
    #20000;
    i2c_read_check(8'h20, 32'h01020304);
    #20000;
    check(u_ext.s_stretches == 1, "the target stretched SCL once");
    // bad setup: 0x55 with SDA changing 40 ns before each SCL rise (400 kHz)
    u_ext.t_low = 1300.0; u_ext.t_high = 1200.0; u_ext.t_su = 600.0;
    u_ext.m_start;
    u_ext.m_write_byte(8'hA0, 600.0, nack);
    u_ext.m_write_byte(8'h30, 600.0, nack);
    u_ext.m_write_byte(8'h55, 40.0, nack);
    u_ext.m_stop;
    mark = 1'b0;
    #20000;

    // 4: the judge channels followed the pads
    $display("since RUN: pad edges SCL %0d SDA %0d; judge channel edges SCL %0d SDA %0d",
             scl_edges - e0_scl, sda_edges - e0_sda, j_scl_edges - e0_jscl, j_sda_edges - e0_jsda);
    check(j_scl_edges - e0_jscl == scl_edges - e0_scl && j_sda_edges - e0_jsda == sda_edges - e0_sda,
          "judge channels see every pad edge");
    check(scl_edges - e0_scl > 400, "the bus toggled");

    // 5: stats 0
    transact(32'h53000000, r0, r1); check(r0 == 8'h06, "stats latch ACK");
    stat16(8'd0, npass);
    stat16(8'd1, nviol);
    stat16(8'd2, nind);
    stat16(8'd3, smin);
    stat16(8'd4, smax);
    $display("stats 0: pass %0d viol %0d indet %0d; SCL rises since RUN %0d",
             npass, nviol, nind, scl_rises - rises0);
    check(npass + nviol + nind == scl_rises - rises0, "one verdict per SCL rise");
    check(nviol >= 7, "the 40 ns setup byte gives violations");
    check(nviol + nind <= 9, "no non-PASS verdict outside the bad byte");

    // 6: drain
    transact(32'h44000800, r0, r1);
    n = r1;
    #(2 * n * 87000 + 100000);
    viol_drained = 0;
    for (i = 0; i < n; i = i + 1)
      if (u_ext.rx_buf[(u_ext.rx_n - 2 * n + 2 * i) % 1024] >> 6 == 2)
        viol_drained = viol_drained + 1;
    $display("drain: %0d slots, %0d VIOLATION headers", n, viol_drained);
    check(r0 == 8'h06 && viol_drained >= 7, "VIOLATIONs drained");

    // 7: the chip's side of the ILA check (tools/ila_check.py record format)
    vf = $fopen("fpga/polarfire/sim/out/run/verdicts.jsonl", "w");
    $fwrite(vf, "{\"type\": \"stats\", \"slot\": 0, \"pass\": %0d, \"viol\": %0d, \"indet\": %0d, \"min\": %0d, \"max\": %0d}\n",
            npass, nviol, nind, smin, smax);
    $fwrite(vf, "{\"type\": \"drain\", \"slots\": [");
    for (i = 0; i < n; i = i + 1) begin
      slot = {u_ext.rx_buf[(u_ext.rx_n - 2 * n + 2 * i) % 1024],
              u_ext.rx_buf[(u_ext.rx_n - 2 * n + 2 * i + 1) % 1024]};
      $fwrite(vf, "%0s%0d", i ? ", " : "", slot);
    end
    $fwrite(vf, "]}\n");
    transact(32'h51000000, r0, r1); check(r0 == 8'h06, "status ACK");
    $fwrite(vf, "{\"type\": \"status\", \"data\": %0d}\n", r1);
    $fclose(vf);

    // 6: the capture: status through the UART switch, stop, write the dump
    dip1 = 1'b1;
    #20000;
    n = u_ext.rx_n;
    u_ext.uart_send(8'h3f);  // '?'
    #1_000_000;
    check(u_ext.rx_n == n + 9, "'?' answers 9 characters");
    $display("capture status: %c%c%c%c%c%c%c%c (expect S 2 nnnn)",
             u_ext.rx_buf[n % 1024], u_ext.rx_buf[(n + 1) % 1024], u_ext.rx_buf[(n + 2) % 1024],
             u_ext.rx_buf[(n + 3) % 1024], u_ext.rx_buf[(n + 4) % 1024], u_ext.rx_buf[(n + 5) % 1024],
             u_ext.rx_buf[(n + 6) % 1024], u_ext.rx_buf[(n + 7) % 1024]);
    check(u_ext.rx_buf[n % 1024] == 8'h53 && u_ext.rx_buf[(n + 2) % 1024] == 8'h32, "status: recording");
    u_ext.uart_send(8'h78);  // 'x'
    #20000;
    check(dut.u_cap.recording === 1'b0, "'x' stops the capture");
    check(dut.u_cap.full === 1'b0, "the capture did not fill up");
    vf = $fopen("fpga/polarfire/sim/out/run/cap.txt", "w");
    $fwrite(vf, "CAP %08h %02h %02h %04h %01h\n", 32'd240000000, 8'd31, 8'd40, dut.u_cap.wp, {2'b00, dut.u_cap.wp[13]});
    for (i = 0; i < dut.u_cap.wp; i = i + 1)
      $fwrite(vf, "%010h %08h\n", dut.u_cap.mem[i][70:31], {1'b0, dut.u_cap.mem[i][30:0]});
    $fwrite(vf, "END\n");
    $fclose(vf);
    $display("capture: %0d samples written to fpga/polarfire/sim/out/run/cap.txt", dut.u_cap.wp);
    dip1 = 1'b0;

    $display("LEDs %b (7..1)", led);
    if (errors == 0) $display("PASS: all checks");
    else $display("FAILED: %0d checks", errors);
    $finish;
  end
endmodule
`default_nettype wire
