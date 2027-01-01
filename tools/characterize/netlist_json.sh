#!/bin/bash
# Read a gate-level netlist with Yosys and write it as JSON for cdc.py and placement.py:
#
#   tools/characterize/netlist_json.sh <netlist.v> <stdcell.lib> <out.json>
#
# The standard cells are read from the liberty file as black boxes (ports and
# directions only), and the SRAM macro from its black box (src/sram_512x16_bb.v).
# Nothing is optimised, flattened or renamed: the JSON has the netlist's own
# instances and nets. Filler and decap cells (no signal pins) are dropped.
# On the 6.4 MB submission netlist: about 10 s and 450 MB of memory.
set -eu
[ $# -eq 3 ] || { sed -n '2,10p' "$0"; exit 2; }
here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/../.." && pwd)"
net="$(realpath "$1")"
lib="$(realpath "$2")"
out="$3"
command -v yosys > /dev/null || { echo "netlist_json.sh: yosys not found"; exit 2; }
yosys -q -l "$out.log" -p "
read_liberty -lib \"$lib\"
read_verilog -sv \"$root/src/sram_512x16_bb.v\"
read_verilog \"$net\"
hierarchy -top tt_um_shreyansh_referee
delete t:sg13cmos5l_fill_* t:sg13cmos5l_decap_*
write_json \"$out\"
" > /dev/null
[ -s "$out" ] || { echo "netlist_json.sh: no JSON written, see $out.log"; exit 2; }
