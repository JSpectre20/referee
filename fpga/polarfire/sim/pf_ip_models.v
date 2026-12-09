// SPDX-License-Identifier: Apache-2.0
//
// Simulation stand-ins for the two Microchip IP cores fpga/polarfire/build.tcl
// generates (fpga/polarfire/components/*.tcl), with the ports pf_top uses.
// Behavioural, Icarus (-g2012) only; Yosys and Verilator use them as stubs.
//
//   PF_CCC_C0           OUT0 60 MHz (16.667 ns, as test/tb.v and fpga/sim) and
//                       OUT1 ~240 MHz (4.167 ns: 239.98 MHz, as fpga/sim/ila_model.v),
//                       PLL_LOCK_0 high after 2 us. On the board both come from
//                       one PLL (exactly 60 and 240 MHz); here they drift apart by
//                       about 20 ppm, which tools/ila_check.py must tolerate.
//   PF_INIT_MONITOR_C0  DEVICE_INIT_DONE high after 1 us.
`ifndef SYNTHESIS
`timescale 1ns / 1ps
`endif
`default_nettype none
/* verilator lint_off DECLFILENAME */
module PF_CCC_C0 (
    input  wire REF_CLK_0,
`ifndef SYNTHESIS
    output reg  OUT0_FABCLK_0,
    output reg  OUT1_FABCLK_0,
    output reg  PLL_LOCK_0
);
  initial begin
    OUT0_FABCLK_0 = 1'b0;
    forever begin
      #8.333 OUT0_FABCLK_0 = 1'b1;
      #8.334 OUT0_FABCLK_0 = 1'b0;
    end
  end
  initial begin
    OUT1_FABCLK_0 = 1'b0;
    #1.3;  // an arbitrary phase against OUT0
    forever begin
      #2.083 OUT1_FABCLK_0 = 1'b1;
      #2.084 OUT1_FABCLK_0 = 1'b0;
    end
  end
  initial begin
    PLL_LOCK_0 = 1'b0;
    #2000 PLL_LOCK_0 = 1'b1;
  end
  wire _unused = REF_CLK_0;
`else
    // (Verilator lint / Yosys: a port-only stub; the real core comes from Libero)
    output wire OUT0_FABCLK_0,
    output wire OUT1_FABCLK_0,
    output wire PLL_LOCK_0
);
  assign OUT0_FABCLK_0 = REF_CLK_0;
  assign OUT1_FABCLK_0 = REF_CLK_0;
  assign PLL_LOCK_0 = 1'b1;
`endif
endmodule

module PF_INIT_MONITOR_C0 (
`ifndef SYNTHESIS
    output reg DEVICE_INIT_DONE
);
  initial begin
    DEVICE_INIT_DONE = 1'b0;
    #1000 DEVICE_INIT_DONE = 1'b1;
  end
`else
    output wire DEVICE_INIT_DONE
);
  assign DEVICE_INIT_DONE = 1'b1;
`endif
endmodule
`default_nettype wire
