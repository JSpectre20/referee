#!/bin/bash
# Equivalence of the Hardcaml twins (hardcaml/gen/*.v) with the chip's Verilog
# (src/verdict.v, src/edge_ts.v), with Yosys. Run from anywhere:
#
#   hardcaml/equiv/run.sh            checks the twins in hardcaml/gen/
#   hardcaml/equiv/run.sh <dir>      ... in <dir> (e.g. freshly generated ones)
#
# What is checked
#   guard      the chip still instantiates verdict and edge_ts with the sizes the
#              twins are built for (src/engine.v, src/engine_sys.v), and the
#              formal harnesses and .sby files still use the sizes the proof-size
#              twins are built for; if someone changes them, this script fails
#              until the twins are updated.
#   verdict    combinational, at the chip's sizes and at the four sizes the formal
#              proofs use: a miter of src/verdict.v (every parameter set
#              explicitly) and the twin; SAT proves the outputs equal for EVERY
#              input.
#   edge_ts    sequential, at the chip's size (4 pins, 16-bit timestamps) and the
#              formal proofs' size (2 pins, 6-bit timestamps). Two methods:
#              1. from reset: a miter comparing every output, both designs reset
#                 in cycle 1, then any inputs (pins, now, clear, rst_n free every
#                 cycle); `sat -tempinduct` proves the outputs equal in every
#                 cycle (base case from reset + induction step). Needs no
#                 matching names.
#              2. equiv_make / equiv_simple / equiv_induct: the outputs and the
#                 state matched by name (s1, s2, s3, warm) are equal in the next
#                 cycle whenever they were equal for the previous 4 (a second
#                 opinion; its base case is method 1's).
#   mutants    negative controls: twins with one deliberate bug (bin/gen.ml)
#              MUST be reported different by every method that checks them, with
#              a real counterexample or unproven points in the tool's log (an
#              error or a step limit does not count). If a mutant passes, the
#              check is broken and this script fails.
#
# Exit 0 only if the guard holds, every twin is proved equivalent and every
# mutant is caught.
set -u
here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/../.." && pwd)"
src="$root/src"
gen="$(cd "${1:-$here/../gen}" && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
fail=0

# The chip's parameters (keep in step with Verdict.Chip / Edge_ts.Chip).
VERDICT_CHIP="-set M_W 16 -set FRAC_W 4 -set N_W 20 -set WD_W 10 -set U_FX 32 -set SHARP 1"
# The formal proofs' verdict sizes (formal/verdict_formal.sv, m_formal.sv:
# M_W = TS_W = 6, FRAC_W = K_W, N_W = TS_W + K_W + 1, WD_W 1, U_FX = 2 K).
VERDICT_K4="-set M_W 6 -set FRAC_W 2 -set N_W 9 -set WD_W 1 -set U_FX 8"
VERDICT_K8="-set M_W 6 -set FRAC_W 3 -set N_W 10 -set WD_W 1 -set U_FX 16"

guard() {
  local f="$root/formal"
  # the chip's instances
  grep -qF '.M_W(16), .FRAC_W(4), .N_W(20), .WD_W(10), .U_FX(2 << 4), .SHARP(1)' "$src/engine.v" &&
    grep -qF '.N(4), .TS_W(16)' "$src/engine_sys.v" &&
    # the formal harnesses' sizes: 6-bit timestamps, K = 4 by default, 2 pins
    grep -qE '^ *parameter integer TS_W += 6,' "$f/verdict_formal.sv" &&
    grep -qE '^ *parameter integer K_W += 2,' "$f/verdict_formal.sv" &&
    grep -qE '^ *parameter integer TS_W += 6,' "$f/m_formal.sv" &&
    grep -qE '^ *parameter integer K_W += 2,' "$f/m_formal.sv" &&
    grep -qE '^ *parameter integer TS_W += 6,' "$f/edge_ts_formal.sv" &&
    grep -qE '^ *localparam integer N = 2;' "$f/edge_ts_formal.sv" &&
    # ... and the only size the .sby files change is K_W, to 3 (K = 8)
    [ "$(grep -h chparam "$f/verdict.sby" "$f/edge_ts.sby" |
          grep -oE -- '-set (TS_W|K_W|N|M_W|FRAC_W|N_W|WD_W|U_FX) [0-9]+' | sort -u)" = "-set K_W 3" ]
}

# Each check returns 0 if equivalent, 1 if the tool found a real difference
# (a counterexample or unproven points, seen in its log), and 2 for anything
# else (a parse error, a step limit). A mutant counts as caught only on 1.
verdict_check() {  # $1 = twin module, $2 = chparam arguments for src/verdict.v
  yosys -q -l "$work/$1.log" -p "
    read_verilog $src/verdict.v
    chparam $2 verdict
    read_verilog $gen/$1.v
    prep
    rename verdict gold
    rename $1 gate
    miter -equiv -flatten -make_assert gold gate miter
    hierarchy -top miter
    sat -verify -prove-asserts -show-inputs miter
  " > /dev/null 2>&1 && return 0
  grep -q 'SAT proof finished - model found: FAIL' "$work/$1.log" && return 1
  return 2
}

edge_read() {  # $1 = twin module, $2 = pins, $3 = timestamp width
  echo "
    read_verilog $src/edge_ts.v
    chparam -set N $2 -set TS_W $3 edge_ts
    read_verilog $gen/$1.v
    proc
    opt_clean
    rename edge_ts gold
    rename $1 gate"
}

edge_from_reset() {  # method 1; same arguments
  yosys -q -l "$work/$1.reset.log" -p "$(edge_read "$@")
    miter -equiv -flatten -make_assert gold gate miter
    hierarchy -top miter
    sat -tempinduct -prove-asserts -set-init-zero -set-at 1 in_rst_n 0 -seq 1 -maxsteps 12 miter
  " > /dev/null 2>&1
  grep -q 'Induction step proven: SUCCESS' "$work/$1.reset.log" && return 0
  grep -q 'model found for base case: FAIL' "$work/$1.reset.log" && return 1
  return 2
}

edge_equiv_induct() {  # method 2; same arguments
  yosys -q -l "$work/$1.induct.log" -p "$(edge_read "$@")
    equiv_make gold gate equiv
    hierarchy -top equiv
    equiv_simple -seq 4
    equiv_induct -seq 4
    equiv_status -assert
  " > /dev/null 2>&1 && return 0
  grep -qE 'Found a total of [1-9][0-9]* unproven' "$work/$1.induct.log" && return 1
  return 2
}

expect() {  # $1 = pass|fail, $2 = label, rest = command
  local want="$1" label="$2" got
  shift 2
  local t0=$SECONDS
  "$@"
  case $? in
    0) got=pass ;;
    1) got=fail ;;
    *) got=error ;;
  esac
  local dt=$((SECONDS - t0))
  if [ "$got" = "$want" ]; then
    if [ "$want" = pass ] && [ "${label%% *}" = guard ]; then
      echo "PASS  $label"
    elif [ "$want" = pass ]; then
      echo "PASS  $label: equivalent (${dt}s)"
    else
      echo "PASS  $label: difference found, as it must be (${dt}s)"
    fi
  else
    echo "FAIL  $label: expected $want, got $got"
    fail=1
  fi
}

expect pass "guard     the chip's and the proofs' verdict / edge_ts sizes are the twins'" guard
expect pass "verdict   verdict_hc     (chip)"              verdict_check verdict_hc "$VERDICT_CHIP"
expect pass "verdict   verdict_hc_k4  (proofs, K 4)"       verdict_check verdict_hc_k4 "$VERDICT_K4 -set SHARP 0"
expect pass "verdict   verdict_hc_k4s (proofs, K 4, sharp)" verdict_check verdict_hc_k4s "$VERDICT_K4 -set SHARP 1"
expect pass "verdict   verdict_hc_k8  (proofs, K 8)"       verdict_check verdict_hc_k8 "$VERDICT_K8 -set SHARP 0"
expect pass "verdict   verdict_hc_k8s (proofs, K 8, sharp)" verdict_check verdict_hc_k8s "$VERDICT_K8 -set SHARP 1"
expect pass "edge_ts   edge_ts_hc_n4 (chip), from reset"    edge_from_reset edge_ts_hc_n4 4 16
expect pass "edge_ts   edge_ts_hc_n4 (chip), equiv_induct"  edge_equiv_induct edge_ts_hc_n4 4 16
expect pass "edge_ts   edge_ts_hc_n2 (proofs), from reset"  edge_from_reset edge_ts_hc_n2 2 6
expect pass "edge_ts   edge_ts_hc_n2 (proofs), equiv_induct" edge_equiv_induct edge_ts_hc_n2 2 6
expect fail "mutant    verdict_hc_mut"                       verdict_check verdict_hc_mut "$VERDICT_CHIP"
expect fail "mutant    edge_ts_hc_n4_mut,  from reset"       edge_from_reset edge_ts_hc_n4_mut 4 16
expect fail "mutant    edge_ts_hc_n4_mut,  equiv_induct"     edge_equiv_induct edge_ts_hc_n4_mut 4 16
expect fail "mutant    edge_ts_hc_n4_mut2, from reset"       edge_from_reset edge_ts_hc_n4_mut2 4 16
expect fail "mutant    edge_ts_hc_n4_mut2, equiv_induct"     edge_equiv_induct edge_ts_hc_n4_mut2 4 16
exit $fail
