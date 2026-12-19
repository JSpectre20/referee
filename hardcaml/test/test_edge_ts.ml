(* Simulation test of the edge-timestamp twin (Hardcaml Cyclesim), chip size
   (4 pins). One pin rises and falls; the trace shows when each edge is
   reported and which timestamp is latched. The timing contract (an edge
   sampled at the end of cycle c is reported in cycle c + 2 and stamped with
   that cycle's [now]) is proved for src/edge_ts.v by formal/edge_ts.sby; the
   equivalence check in hardcaml/equiv/ carries it over to this twin. *)

open! Base
open Hardcaml
module P = Referee_hc.Edge_ts.Chip
module E = Referee_hc.Edge_ts.Make (P)
module Sim = Cyclesim.With_interface (E.I) (E.O)

let%expect_test "pin 0 rises in cycle 6, falls in cycle 12" =
  let sim = Sim.create (fun i -> E.create i) in
  let i = Cyclesim.inputs sim in
  let o = Cyclesim.outputs ~clock_edge:Before sim in
  let pin0 cycle = if cycle >= 6 && cycle < 12 then 1 else 0 in
  Stdio.printf "cycle pin0 | level rise fall rise_ts0 fall_ts0 rise_stale0 toggled0\n";
  for cycle = 0 to 17 do
    i.rst_n := Bits.of_bool (cycle >= 2) (* in reset for cycles 0 and 1 *);
    i.pins := Bits.of_int ~width:P.n (pin0 cycle);
    i.now := Bits.of_int ~width:P.ts_w cycle (* now == the cycle number *);
    i.clear := Bits.zero P.n;
    (* The outputs of this cycle, before the clock edge that ends it. *)
    Cyclesim.cycle_check sim;
    Cyclesim.cycle_before_clock_edge sim;
    let b s = Bits.to_int !s land 1 in
    let ts s = Bits.to_int (Bits.select !s (P.ts_w - 1) 0) in
    Stdio.printf
      "%5d %4d | %5d %4d %4d %8d %8d %11d %8d\n"
      cycle
      (pin0 cycle)
      (b o.level)
      (b o.rise)
      (b o.fall)
      (ts o.rise_ts)
      (ts o.fall_ts)
      (b o.rise_stale)
      (b o.toggled);
    Cyclesim.cycle_at_clock_edge sim;
    Cyclesim.cycle_after_clock_edge sim
  done;
  [%expect {|
    cycle pin0 | level rise fall rise_ts0 fall_ts0 rise_stale0 toggled0
        0    0 |     0    0    0        0        0           0        0
        1    0 |     0    0    0        0        0           1        0
        2    0 |     0    0    0        0        0           1        0
        3    0 |     0    0    0        0        0           1        0
        4    0 |     0    0    0        0        0           1        0
        5    0 |     0    0    0        0        0           1        0
        6    1 |     0    0    0        0        0           1        0
        7    1 |     0    0    0        0        0           1        0
        8    1 |     1    1    0        0        0           1        0
        9    1 |     1    0    0        8        0           0        1
       10    1 |     1    0    0        8        0           0        1
       11    1 |     1    0    0        8        0           0        1
       12    0 |     1    0    0        8        0           0        1
       13    0 |     1    0    0        8        0           0        1
       14    0 |     0    0    1        8        0           0        1
       15    0 |     0    0    0        8       14           0        1
       16    0 |     0    0    0        8       14           0        1
       17    0 |     0    0    0        8       14           0        1 |}]
;;
