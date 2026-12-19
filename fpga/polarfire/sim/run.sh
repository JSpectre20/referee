#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Local checks of the PolarFire build that need no Libero. Run from the repo root:
#   fpga/polarfire/sim/run.sh          lint (Verilator) + the capture's unit test + the
#                                      end-to-end simulation (Icarus) + the capture converted
#                                      (cap_dump.py) and checked (tools/ila_check.py), with a
#                                      negative control that must fail
#   fpga/polarfire/sim/run.sh yosys    also the Yosys synth_microchip (PolarFire) estimate
set -euo pipefail
MODE="${1:-}"
cd "$(dirname "$0")/../../.."
O=fpga/polarfire/sim/out
mkdir -p $O/run
SRCS=$(sed -n '/source_files:/,/^$/p' info.yaml | grep -oE '"[^"]+\.v"' | tr -d '"' | sed 's|^|src/|')
# the SRAM macro's black box -> the FPGA's block RAM (fpga/rtl/sram_512x16_fpga.v), as build.tcl does
grep -q 'src/sram_512x16_bb.v' <<<"$SRCS" || { echo "FAIL: src/sram_512x16_bb.v is not in info.yaml: update the swap"; exit 1; }
SRCS=$(sed 's|src/sram_512x16_bb.v|fpga/rtl/sram_512x16_fpga.v|' <<<"$SRCS")

echo "== lint (verilator -Wall)"
verilator --lint-only -Wall -Wno-DECLFILENAME -DSYNTHESIS --top-module pf_top \
  fpga/polarfire/rtl/pf_top.v fpga/rtl/cap_core.v fpga/polarfire/sim/pf_ip_models.v $SRCS
echo "lint pf_top: clean"

echo "== capture unit test (Icarus)"
iverilog -g2012 -o $O/tb_cap.vvp -s tb_cap fpga/polarfire/sim/tb_cap.v fpga/rtl/cap_core.v
vvp -n $O/tb_cap.vvp | tee $O/cap.log
grep -q "^PASS: cap unit" $O/cap.log

echo "== end-to-end simulation (Icarus)"
python3 fpga/sim/gen_packets.py $O/packets.hex
rm -f $O/run/cap.txt $O/run/ila.csv $O/run/verdicts.jsonl
iverilog -g2012 -o $O/tb_pf.vvp -s tb_pf \
  fpga/polarfire/sim/tb_pf.v fpga/sim/zynq_ps_model.v fpga/polarfire/sim/pf_ip_models.v \
  fpga/polarfire/rtl/pf_top.v fpga/rtl/cap_core.v $SRCS
vvp -n $O/tb_pf.vvp ${VCD:++vcd} | tee $O/sim.log
grep -q "^PASS: all checks" $O/sim.log

echo "== the capture through cap_dump.py and tools/ila_check.py"
python3 fpga/polarfire/cap_dump.py convert $O/run/cap.txt $O/run/ila.csv
CRC=$(python3 -c "import sys; sys.path.insert(0, 'tools'); import referee_host as h, refasm; \
from pathlib import Path; g, img, n = h.build(Path('firmware/engine/i2c_setup_referee.s').read_text()); \
print(format(refasm.crc16(img), '04x'))")
# The simulated capture clock is 1 / 4.167 ns; the chip clock 1 / 16.667 ns (pf_ip_models.v).
cat > $O/run/run.json <<'JSON'
{
  "board": "simulation (fpga/polarfire/sim/tb_pf.v)",
  "ila_clock_hz": 239980801.536,
  "chip_clock_hz": 60000000,
  "skew_ns": 0.5, "aperture_ns": 0.25, "ppm": 50,
  "firmware": "firmware/engine/i2c_setup_referee.s", "image_crc16": "__CRC__",
  "push": "nonpass",
  "rule": {"name": "tSU;DAT", "trigger": "scl", "trigger_edge": "rise", "ref": "sda",
           "ref_edge": "last", "kind": "min", "bound_ns": 100, "slot": 0},
  "files": {"csv": "ila.csv", "verdicts": "verdicts.jsonl"}
}
JSON
sed -i "s/__CRC__/$CRC/" $O/run/run.json
python3 tools/ila_check.py $O/run --brief | tee $O/ila_check.log
tail -1 $O/ila_check.log | grep -qx PASSED
echo "== negative control: the same capture against a 30 ns bound must FAIL"
if python3 tools/ila_check.py $O/run --brief --bound-ns 30 > $O/ila_check_neg.log; then
  echo "FAIL: the negative control passed"; exit 1
fi
grep -E "^SUMMARY|^FAILED" $O/ila_check_neg.log

if [ "$MODE" = "yosys" ]; then
  echo "== yosys synth_microchip -family polarfire (the PLL and init monitor as black boxes)"
  yosys -q -p "read_verilog -lib -DSYNTHESIS fpga/polarfire/sim/pf_ip_models.v; \
    read_verilog $(echo $SRCS) fpga/rtl/cap_core.v fpga/polarfire/rtl/pf_top.v; \
    synth_microchip -family polarfire -top pf_top; tee -o $O/yosys_stat.txt stat"
  grep -E '^\s+[0-9]+\s+\S*(CFG|ARI|SLE|RAM|MACC|CLKINT|BUFF|INBUF|OUTBUF|BIBUF|TRIBUFF)' $O/yosys_stat.txt || tail -40 $O/yosys_stat.txt
fi
echo "ALL CHECKS PASSED"
