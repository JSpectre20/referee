(* Writes the Verilog of the Hardcaml twins into a directory.

     dune exec bin/gen.exe -- <dir>

   Each file holds one module of the same name. The twins, with the
   parameters src/verdict.v / src/edge_ts.v must be given to match them
   (hardcaml/equiv/run.sh does):

     verdict_hc.v       the chip's verdict block (src/engine.v, u_verdict):
                        M_W 16, FRAC_W 4, N_W 20, WD_W 10, U_FX 32, SHARP 1
     verdict_hc_k4.v    the formal proofs' sizes (formal/verdict_formal.sv,
     verdict_hc_k4s.v   m_formal.sv): M_W 6, WD_W 1; K = 4 (FRAC_W 2, N_W 9,
     verdict_hc_k8.v    U_FX 8) or K = 8 (FRAC_W 3, N_W 10, U_FX 16);
     verdict_hc_k8s.v   SHARP 0, or 1 for the names ending in s
     edge_ts_hc_n4.v    the chip's timestamp unit (src/engine_sys.v, u_edge):
                        N 4, TS_W 16
     edge_ts_hc_n2.v    the formal proofs' size: N 2, TS_W 6

   And the negative controls, each a twin with one deliberate bug, which the
   equivalence check must reject:

     verdict_hc_mut.v        chip sizes, the sharp minimum VIOLATION test weakened
     edge_ts_hc_n4_mut.v     chip size, falling edges stamped one cycle late
     edge_ts_hc_n4_mut2.v    chip size, pin 3's rise timestamp turns stale a cycle late *)

open! Base
open Hardcaml
module Verdict = Referee_hc.Verdict
module Edge_ts = Referee_hc.Edge_ts

let write ~dir name circuit =
  let file = Printf.sprintf "%s/%s.v" dir name in
  Stdio.Out_channel.with_file file ~f:(fun oc ->
    Rtl.output ~output_mode:(Rtl.Output_mode.To_channel oc) Verilog circuit);
  Stdio.printf "wrote %s\n" file
;;

let verdict ~dir ?bug name (module P : Verdict.Params) =
  let module V = Verdict.Make (P) in
  let module C = Circuit.With_interface (V.I) (V.O) in
  write ~dir name (C.create_exn ~name (V.create ?bug))
;;

let edge_ts ~dir ?bug name (module P : Edge_ts.Params) =
  let module E = Edge_ts.Make (P) in
  let module C = Circuit.With_interface (E.I) (E.O) in
  write ~dir name (C.create_exn ~name (E.create ?bug))
;;

let proof k_w sharp : (module Verdict.Params) =
  (module Verdict.Proof (struct
      let k_w = k_w
      let sharp = sharp
    end))
;;

let () =
  let dir =
    match Sys.get_argv () with
    | [| _; d |] -> d
    | _ -> failwith "usage: gen.exe <dir>"
  in
  verdict ~dir "verdict_hc" (module Verdict.Chip);
  verdict ~dir "verdict_hc_k4" (proof 2 false);
  verdict ~dir "verdict_hc_k4s" (proof 2 true);
  verdict ~dir "verdict_hc_k8" (proof 3 false);
  verdict ~dir "verdict_hc_k8s" (proof 3 true);
  edge_ts ~dir "edge_ts_hc_n4" (module Edge_ts.Chip);
  edge_ts ~dir "edge_ts_hc_n2" (module Edge_ts.Proof);
  verdict ~dir ~bug:Verdict.Sharp_min_weakened "verdict_hc_mut" (module Verdict.Chip);
  edge_ts ~dir ~bug:Edge_ts.Fall_late "edge_ts_hc_n4_mut" (module Edge_ts.Chip);
  edge_ts ~dir ~bug:Edge_ts.Last_pin_stale_late "edge_ts_hc_n4_mut2" (module Edge_ts.Chip)
;;
