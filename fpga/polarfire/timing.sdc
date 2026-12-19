# SPDX-License-Identifier: Apache-2.0
# Timing constraints of fpga/polarfire/rtl/pf_top.v, added to the clocks Libero derives from
# PF_CCC_C0 (derive_constraints_sdc: REF_CLK_50MHz 20 ns, OUT0 60 MHz, OUT1 240 MHz).
# Written for Libero SoC's SmartTime; not yet run (fpga/polarfire/README.md, "What is not verified").

# The chip clock (OUT0) and the capture clock (OUT1) come from one PLL, but nothing crosses
# between them except through the capture's two synchroniser flops (cap_core s1 / s2), which
# sample the chip's signals on purpose at any phase: no path between the two is timed.
set_false_path -from [get_clocks {*OUT0*}] -to [get_clocks {*OUT1*}]
set_false_path -from [get_clocks {*OUT1*}] -to [get_clocks {*OUT0*}]

# Asynchronous inputs (switches, the host UART, the engine pins): each goes through a
# synchroniser (the chip's own, the capture's, or the reset synchroniser in pf_top).
set_false_path -from [get_ports {UART_RX USER_RST_N MARK_BTN DIP1_N GPIO_UIO*}]
set_false_path -to [get_ports {UART_TX LED* GPIO_UO* GPIO_UIO*}]

# The judged pads. Their delay to the capture's first sampling flops sets how well the capture
# can time an edge (tools/ila_check.py's skew_ns: the difference between the SCL and SDA paths).
# Bounding both paths to 3 ns bounds that difference by 3 ns (ila_info.txt's skew_ns); the
# timing report (VERIFYTIMING) gives the real values. All other paths from these pads are
# asynchronous (the chip's own synchronisers).
set_max_delay 3.0 -from [get_ports {I2C_SCL I2C_SDA}] -to [get_cells {u_cap/s1[0] u_cap/s1[1]}]
set_false_path -to [get_ports {I2C_SCL I2C_SDA}]
