#!/bin/bash
# Netlist equivalence: the hardened netlist equals the RTL, cycle for cycle after
# reset (formal/netlist_eq/README.md). Run from anywhere:
#
#   formal/netlist_eq/run.sh <netlist.v> <stdcell.lib> [workdir]
#
#   <netlist.v>    tt_submission/tt_um_shreyansh_referee.v from the gds workflow
#   <stdcell.lib>  the PDK's sg13cmos5l_stdcell liberty file at the PDK commit in
#                  tt_submission/pdk.json (any corner: only the cells' logic
#                  functions are read)
#   [workdir]      where the intermediate files go (default: a new temporary
#                  directory, kept, its path printed)
#
# What is checked (each step prints PASS or FAIL):
#   clocks      structure of the netlist itself (clocks.py): every flip-flop is a
#               positive-edge flip-flop clocked by clk, every asynchronous reset is
#               tied inactive, both SRAM macros are clocked by clk. The proof
#               below cannot see these: its conversion to AIGER gives every
#               flip-flop one implicit clock.
#   invariant   the netlist's four one-hot state registers (guard.py --list) are
#               one-hot in every state reachable after reset: ABC proves the
#               output 'any of them is not one-hot' is always 0, on the netlist
#               itself.
#   equivalent  the RTL (src/) and the netlist with those registers guarded
#               (guard.py: the identity on one-hot codes, so by 'invariant' the
#               guarded netlist behaves exactly like the netlist) give the same
#               value on every output pin AND on every pin of the two SRAM macros
#               (whose read data is the same free input for both), in every cycle
#               after reset, for every input sequence. Yosys builds the miter, ABC's
#               scorr proves it by register correspondence (induction).
#   start       the guarded and the unguarded netlist start in the same state
#               (the argument above needs it: the invariant is proved from one,
#               the equivalence from the other).
#   controls    the invariant must NOT be proved for a wrong grouping of the
#               registers (guard.py --check-control); each planted logic fault
#               (mutate.py) must NOT be proved equivalent, and a bounded search
#               (ABC bmc3) must find an input sequence that makes the two designs
#               differ, no earlier than the cycle the fault is built for; each
#               planted clock / reset fault must fail 'clocks'. A control that
#               passes means the check is broken.
# Reset: both designs start in the state their own reset puts them in (Yosys
# simulates 8 cycles with rst_n low and keeps the final state). The storage
# without a reset (bounds, FIFO data, claims) starts at 0 in both: the proof
# covers that start only (the host can read that storage before writing it).
#
# Exit 0 only if every step passes.
set -u
here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/../.." && pwd)"
[ $# -ge 2 ] || { sed -n '2,13p' "$0"; exit 2; }
for tool in yosys yosys-abc python3 sha256sum; do
  command -v "$tool" > /dev/null || { echo "run.sh: $tool not found"; exit 2; }
done
net="$(realpath "$1")"
lib="$(realpath "$2")"
work="${3:-$(mktemp -d)}"
mkdir -p "$work"
work="$(cd "$work" && pwd)"
echo "work directory: $work"
echo "netlist  $(sha256sum < "$net" | cut -c1-64)  $1"
echo "liberty  $(sha256sum < "$lib" | cut -c1-64)  $2"
echo "RTL      $(cat "$root"/src/*.v | sha256sum | cut -c1-64)  src/*.v"
fail=0
SRAM=RM_IHPSG13_1P_512x16_c2_bm_bist
RTL=""
for m in pmem uart_rx uart_tx edge_ts verdict seq snapshot host_port engine engine_sys project; do
  RTL="$RTL \"$root/src/$m.v\""
done

# $1 = netlist file, $2 = name, $3 = file for its start state; the steps both
# designs share: read, flatten, the SRAM macros become ports, reset by simulation
read_gate() {
  echo "
read_liberty -ignore_miss_func \"$lib\"
read_verilog -sv \"$root/src/sram_512x16_bb.v\"
read_verilog \"$1\"
hierarchy -top tt_um_shreyansh_referee
prep -top tt_um_shreyansh_referee
flatten
opt_clean
expose -evert tt_um_shreyansh_referee/t:$SRAM
sim -zinit -clock clk -resetn rst_n -rstlen 8 -n 8 -w tt_um_shreyansh_referee
tee -q -o \"$3\" dump tt_um_shreyansh_referee/a:init
rename tt_um_shreyansh_referee $2"
}

# structural check of clocks and asynchronous resets (and, with 'check -assert',
# no combinational loop); $1 = netlist, $2 = out dir; 0 all right, 1 a problem
# (listed in $2/clocks.txt), 2 an error
clocks() {
  mkdir -p "$2"
  yosys -q -l "$2/clocks.log" -p "
read_liberty -ignore_miss_func \"$lib\"
read_verilog -sv \"$root/src/sram_512x16_bb.v\"
read_verilog \"$1\"
hierarchy -top tt_um_shreyansh_referee
prep -top tt_um_shreyansh_referee
flatten
opt_expr
opt_clean
check -assert
select -set gates t:\$_AND_ t:\$_OR_ t:\$_XOR_ t:\$_NOT_ t:\$_NAND_ t:\$_NOR_ t:\$_XNOR_ t:\$_ANDNOT_ t:\$_ORNOT_ t:\$_MUX_ t:\$_BUF_ t:\$scopeinfo
select tt_um_shreyansh_referee/t:* @gates %d tt_um_shreyansh_referee/w:clk
write_json -selected \"$2/ff.json\"
" > /dev/null 2>&1 || return 2
  python3 "$here/clocks.py" "$2/ff.json" "$1" "$lib" > "$2/clocks.txt" 2>&1
}

# the flip-flops' start values (their internal state nets, cell.IQ), one per line
start_state() {  # $1 = dump from read_gate
  awk '/attribute \\init/ { v = $3; next } /^ *wire / { if (v != "" && $NF ~ /\.IQ$/) print $NF, v; v = "" }' "$1" | sort
}

to_aiger() {  # $1 = top, $2 = output file
  echo "
hierarchy -top $1
proc
flatten
opt_clean
async2sync
dffunmap
techmap
opt_clean
abc -g AND
opt_clean
write_aiger -zinit \"$2\""
}

# miter of the RTL and a (guarded) netlist; $1 = netlist file, $2 = out dir
miter() {
  mkdir -p "$2"
  yosys -q -l "$2/miter.log" -p "
read_verilog -sv \"$root/src/sram_512x16_bb.v\"
read_verilog -sv $RTL
hierarchy -top tt_um_shreyansh_referee
prep -top tt_um_shreyansh_referee
flatten
memory_map
opt_clean
expose -evert tt_um_shreyansh_referee/t:$SRAM
sim -zinit -clock clk -resetn rst_n -rstlen 8 -n 8 -w tt_um_shreyansh_referee
rename tt_um_shreyansh_referee gold
design -stash gold_design
$(read_gate "$1" gate "$2/start.dump")
design -copy-from gold_design -as gold gold
miter -equiv -flatten gold gate miter
$(to_aiger miter "$2/miter.aig")
" > /dev/null 2>&1 || { echo "yosys failed, see $2/miter.log"; return 2; }
  # every flip-flop must have a start value: the AIGER inputs are the 51 pins
  # and SRAM data bits, nothing more
  local inputs
  inputs="$(head -1 "$2/miter.aig" | awk '{print $3}')"
  [ "$inputs" = 51 ] || { echo "miter has $inputs inputs, expected 51 (a flip-flop without a start value?)"; return 2; }
}

# 0 if ABC's scorr reduces the miter's output to constant 0
prove() {  # $1 = dir with miter.aig (or inv.aig), $2 = file name
  # (yosys-abc exits 0 even when it cannot read its input: never read an old
  # result, and treat any error in its log as a failure)
  rm -f "$1/reduced.aig"
  yosys-abc -c "read_aiger \"$1/$2\"; strash; scorr -C 100000; write_aiger \"$1/reduced.aig\"" \
    > "$1/scorr.log" 2>&1 || return 2
  grep -qiE "cannot|error|empty network" "$1/scorr.log" && return 2
  [ -s "$1/reduced.aig" ] || return 2
  # binary AIGER: header 'aig M I L O A', then L latch lines, then O output
  # lines; there is one output and its literal must be 0 (constant false)
  local out
  out="$(awk 'NR == 1 { if ($1 != "aig" || $5 != 1) exit 1; n = 2 + $4; next }
              NR == n { print $1; exit }' "$1/reduced.aig")" || return 2
  [ "$out" = 0 ] && return 0
  return 1
}

# 0 if a bounded search finds an input sequence that makes the output 1
cex() {  # $1 = dir with miter.aig
  yosys-abc -c "read_aiger \"$1/miter.aig\"; strash; bmc3 -F 100 -T 900" > "$1/bmc.log" 2>&1
  grep -qE "Output 0 of miter .* was asserted in frame" "$1/bmc.log"
}

step() {  # $1 = PASS|FAIL, $2 = label, $3 = detail
  echo "$1  $2${3:+: $3}"
  [ "$1" = PASS ] || fail=1
}

# the invariant model: the netlist (unguarded) with one output, 'a register is not
# one-hot'; $1 = guard.py mode, $2 = out dir; 0 proved, 1 not proved, 2 error
invariant() {
  mkdir -p "$2"
  python3 "$here/guard.py" "$1" "$net" "$2/check.v" || return 2
  yosys -q -l "$2/inv.log" -p "
$(read_gate "$2/check.v" inv "$2/start.dump")
delete -port inv/o:* inv/w:nleq_bad %d
$(to_aiger inv "$2/inv.aig")
" > /dev/null 2>&1 || return 2
  prove "$2" inv.aig
}

# --- clocks: the netlist's clocks and asynchronous resets -------------------------
clocks "$net" "$work/clocks"
case $? in
  0) step PASS "clocks    " "$(tail -1 "$work/clocks/clocks.txt"): every flip-flop on clk, no asynchronous reset in use" ;;
  1) step FAIL "clocks    " "see $work/clocks/clocks.txt"; sed 's/^/          /' "$work/clocks/clocks.txt" ;;
  *) step FAIL "clocks    " "error, see $work/clocks/clocks.log" ;;
esac

# --- invariant: the one-hot registers of the netlist itself ----------------------
inv="$work/invariant"
t0=$SECONDS
invariant --check "$inv"
case $? in
  0) step PASS "invariant " "the four one-hot state registers are one-hot after reset ($((SECONDS - t0))s)" ;;
  1) step FAIL "invariant " "not proved, see $inv/scorr.log" ;;
  *) step FAIL "invariant " "error, see $inv/inv.log and $inv/scorr.log" ;;
esac

# --- equivalence: RTL == guarded netlist ------------------------------------------
eq="$work/equivalent"
mkdir -p "$eq"
python3 "$here/guard.py" "$net" "$eq/guarded.v" || exit 2
t0=$SECONDS
if miter "$eq/guarded.v" "$eq"; then
  prove "$eq" miter.aig
  case $? in
    0) step PASS "equivalent" "RTL == netlist, every output and SRAM pin, every cycle after reset ($((SECONDS - t0))s)" ;;
    1) if cex "$eq"; then step FAIL "equivalent" "DIFFERENCE found, see $eq/bmc.log"
       else step FAIL "equivalent" "not proved (no counterexample within 100 cycles), see $eq/scorr.log"; fi ;;
    *) step FAIL "equivalent" "ABC failed, see $eq/scorr.log" ;;
  esac
else
  step FAIL "equivalent" "miter not built"
fi

# --- start: the guarded netlist starts where the netlist does ---------------------
start_state "$inv/start.dump" > "$work/start.netlist"
start_state "$eq/start.dump" > "$work/start.guarded"
n=$(wc -l < "$work/start.netlist")
if [ "$n" -gt 0 ] && cmp -s "$work/start.netlist" "$work/start.guarded"; then
  step PASS "start     " "the guarded and the unguarded netlist start in the same state ($n flip-flops)"
else
  step FAIL "start     " "the start states differ (or are missing): diff $work/start.netlist $work/start.guarded"
fi

# --- controls -----------------------------------------------------------------------
t0=$SECONDS
invariant --check-control "$work/control-invariant"
case $? in
  1) step PASS "control   invariant" "a wrong grouping of the registers is not proved, as it must be ($((SECONDS - t0))s)" ;;
  0) step FAIL "control   invariant" "a wrong grouping PROVED: the invariant step is broken" ;;
  *) step FAIL "control   invariant" "error, see $work/control-invariant" ;;
esac

# --- negative controls ----------------------------------------------------------
mut="$work/mutants"
list="$(python3 "$here/mutate.py" "$net" "$mut/src")" || list=""
if [ "$(echo "$list" | grep -c .)" != 6 ]; then
  step FAIL "mutants   " "mutate.py did not write its six mutants"
fi
while read -r kind name frame reason; do
  [ -n "$name" ] || continue
  d="$mut/$name"
  mkdir -p "$d"
  t0=$SECONDS
  if [ "$kind" = structure ]; then
    clocks "$mut/src/$name.v" "$d"
    r=$?
    # caught only if reported for the right reason and nothing else
    if [ $r = 1 ] && grep -q "${reason//_/ }" "$d/clocks.txt" && grep -q ', 1 problems$' "$d/clocks.txt"; then
      step PASS "control   $name" "the structural check reports it, as it must ($(grep -m1 -oE '[^ ]+: (clocked by|asynchronous reset/set is) [^,]*' "$d/clocks.txt"))"
    elif [ $r = 0 ]; then
      step FAIL "control   $name" "NOT reported by the structural check: it is broken"
    else
      step FAIL "control   $name" "not the expected single report, see $d/clocks.txt and $d/clocks.log"
    fi
    continue
  fi
  python3 "$here/guard.py" "$mut/src/$name.v" "$d/guarded.v" || { step FAIL "control   $name" "guard.py failed"; continue; }
  if ! miter "$d/guarded.v" "$d"; then step FAIL "control   $name" "miter not built"; continue; fi
  prove "$d" miter.aig
  r=$?
  if [ $r = 0 ]; then
    step FAIL "control   $name" "PROVED equivalent: the check is broken"
  elif [ $r = 1 ] && cex "$d"; then
    f="$(grep -oE 'in frame [0-9]+' "$d/bmc.log" | head -1 | grep -oE '[0-9]+')"
    if [ "$f" -ge "$frame" ]; then
      step PASS "control   $name" "difference found, as it must be (in frame $f, $((SECONDS - t0))s)"
    else
      step FAIL "control   $name" "difference in frame $f, but this fault is built to show from frame $frame on"
    fi
  else
    step FAIL "control   $name" "not proved but no counterexample found, see $d/bmc.log"
  fi
done <<< "$list"

exit $fail
