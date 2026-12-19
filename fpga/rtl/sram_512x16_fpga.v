// SPDX-License-Identifier: Apache-2.0
// FPGA stand-in for IHP's RM_IHPSG13_1P_512x16_c2_bm_bist SRAM macro (the chip's program memories,
// src/pmem.v). On the chip the macro is a hard block and src/sram_512x16_bb.v is only its black box,
// so an FPGA build needs a memory of its own: this one, which Vivado maps to block RAM.
//
// It behaves as IHP's behavioural model (test/models/RM_IHPSG13_1P_core_behavioral_bm_bist.v), as the
// chip uses it: one port, address and data taken on the rising edge, DOUT registered; a write with
// REN high is written through to DOUT. The chip always writes whole words (src/pmem.v ties the bit mask
// BM to all ones), so this stand-in writes whole words too: a mask would make block-RAM inference depend
// on synthesis seeing it as a constant. A simulation stops on any other mask. DLY and the BIST port
// change nothing here (the chip ties BIST off). Contents start undefined, as on the chip: every word is
// written by the host before a RUN, and the RUN check reads them back through its CRC.
`default_nettype none
module RM_IHPSG13_1P_512x16_c2_bm_bist (
    input  wire        A_CLK,
    input  wire        A_MEN,
    input  wire        A_WEN,
    input  wire        A_REN,
    input  wire [ 8:0] A_ADDR,
    input  wire [15:0] A_DIN,
    input  wire        A_DLY,
    output wire [15:0] A_DOUT,
    input  wire [15:0] A_BM,
    input  wire        A_BIST_CLK,
    input  wire        A_BIST_EN,
    input  wire        A_BIST_MEN,
    input  wire        A_BIST_WEN,
    input  wire        A_BIST_REN,
    input  wire [ 8:0] A_BIST_ADDR,
    input  wire [15:0] A_BIST_DIN,
    input  wire [15:0] A_BIST_BM
);
  (* ram_style = "block" *) reg [15:0] mem[0:511];
  reg [15:0] dout;
  always @(posedge A_CLK) begin
    if (A_MEN && A_WEN) begin
      mem[A_ADDR] <= A_DIN;
      if (A_REN) dout <= A_DIN;
    end else if (A_MEN && A_REN) begin
      dout <= mem[A_ADDR];
    end
  end
  assign A_DOUT = dout;
`ifndef SYNTHESIS
  always @(posedge A_CLK)
    if (A_MEN && A_WEN && A_BM !== 16'hffff) begin
      $display("FAIL: sram_512x16_fpga.v writes whole words only, A_BM = %h", A_BM);
      $finish;
    end
`endif
  wire _unused = &{1'b0, A_BM, A_DLY, A_BIST_CLK, A_BIST_EN, A_BIST_MEN, A_BIST_WEN, A_BIST_REN, A_BIST_ADDR, A_BIST_DIN,
                   A_BIST_BM};
endmodule
`default_nettype wire
