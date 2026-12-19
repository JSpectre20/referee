(* Simulation tests of the verdict twin (Hardcaml Cyclesim).

   1. A few hand-picked cases, printed as a table (the expected output is the
      rule worked out by hand: see the comments).
   2. 20,000 random inputs against a plain OCaml statement of the rule on
      integers (no bit widths, no overflow), the same rule as docs/verdict.md.

   These tests show the twin does what the rule says; the proof that it is the
   chip's block is the equivalence check in hardcaml/equiv/. *)

open! Base
open Hardcaml
module P = Referee_hc.Verdict.Chip
module V = Referee_hc.Verdict.Make (P)
module Sim = Cyclesim.With_interface (V.I) (V.O)

let sim = lazy (Sim.create (fun i -> V.create i))

(* Run the twin on one input; "PASS", "VIOL" or "CANT". *)
let run ~m ~n_lo ~width ~is_max ~invalid ~onesided =
  let sim = Lazy.force sim in
  let i = Cyclesim.inputs sim in
  let o = Cyclesim.outputs sim in
  i.m := Bits.of_int ~width:P.m_w m;
  i.n_lo := Bits.of_int ~width:P.n_w n_lo;
  i.width := Bits.of_int ~width:P.wd_w width;
  i.is_max := Bits.of_bool is_max;
  i.invalid := Bits.of_bool invalid;
  i.onesided := Bits.of_bool onesided;
  Cyclesim.cycle sim;
  match Bits.to_bool !(o.pass), Bits.to_bool !(o.violation) with
  | true, false -> "PASS"
  | false, true -> "VIOL"
  | false, false -> "CANT"
  | true, true -> "BOTH!"
;;

(* The rule on plain integers, in sixteenths of a cycle (docs/verdict.md):
   the true interval lies in [m - U, m + U]; the true bound in [n_lo, n_hi]. *)
let reference ~m ~n_lo ~width ~is_max ~invalid ~onesided =
  let u = P.u_fx in
  let mk = m * (1 lsl P.frac_w) in
  let lo = mk - u
  and hi = mk + u
  and nh = n_lo + width in
  let up_ok = (not onesided) || m >= 0
  and dn_ok = (not onesided) || m < 0 in
  let pass, viol =
    if is_max
    then dn_ok && hi <= n_lo, up_ok && lo >= nh
    else up_ok && lo >= nh, dn_ok && hi <= n_lo
  in
  if invalid then "CANT" else if pass then "PASS" else if viol then "VIOL" else "CANT"
;;

let%expect_test "hand-picked cases" =
  (* A minimum bound of 36 cycles (600 ns at 60 MHz), exact (width 0):
     PASS needs m - 2 >= 36, VIOLATION needs m + 2 <= 36. *)
  let n36 = 36 * 16 in
  List.iter [ 33; 34; 35; 36; 37; 38; 39 ] ~f:(fun m ->
    Stdio.printf
      "min 36, m=%d: %s\n"
      m
      (run ~m ~n_lo:n36 ~width:0 ~is_max:false ~invalid:false ~onesided:false));
  (* The same bound as a maximum. *)
  List.iter [ 33; 34; 38; 39 ] ~f:(fun m ->
    Stdio.printf
      "max 36, m=%d: %s\n"
      m
      (run ~m ~n_lo:n36 ~width:0 ~is_max:true ~invalid:false ~onesided:false));
  (* A rounded bound: somewhere in [36, 37] cycles. PASS is tested against 37. *)
  Stdio.printf
    "min [36,37], m=38: %s\n"
    (run ~m:38 ~n_lo:n36 ~width:16 ~is_max:false ~invalid:false ~onesided:false);
  Stdio.printf
    "min [36,37], m=39: %s\n"
    (run ~m:39 ~n_lo:n36 ~width:16 ~is_max:false ~invalid:false ~onesided:false);
  (* A flagged timestamp: always CAN'T TELL. *)
  Stdio.printf
    "min 36, m=50, invalid: %s\n"
    (run ~m:50 ~n_lo:n36 ~width:0 ~is_max:false ~invalid:true ~onesided:false);
  (* One-sided (ISA v1 M): m = +50 says "the interval is at least 50 cycles":
     a minimum of 36 PASSes, a maximum of 36 is VIOLATED. m = -20 says "at
     most -20 cycles" (the ends came in the other order): a minimum of 36 is
     VIOLATED, a maximum of 36 PASSes. *)
  Stdio.printf
    "min 36, onesided +50: %s\n"
    (run ~m:50 ~n_lo:n36 ~width:0 ~is_max:false ~invalid:false ~onesided:true);
  Stdio.printf
    "max 36, onesided +50: %s\n"
    (run ~m:50 ~n_lo:n36 ~width:0 ~is_max:true ~invalid:false ~onesided:true);
  Stdio.printf
    "min 36, onesided -20: %s\n"
    (run ~m:(-20) ~n_lo:n36 ~width:0 ~is_max:false ~invalid:false ~onesided:true);
  Stdio.printf
    "max 36, onesided -20: %s\n"
    (run ~m:(-20) ~n_lo:n36 ~width:0 ~is_max:true ~invalid:false ~onesided:true);
  (* A negative near end (tHD;DAT min 0 ns with a guard band): n_lo = -1.5. *)
  Stdio.printf
    "min [-1.5,0.5], m=-4: %s\n"
    (run ~m:(-4) ~n_lo:(-24) ~width:32 ~is_max:false ~invalid:false ~onesided:false);
  [%expect {|
    min 36, m=33: VIOL
    min 36, m=34: VIOL
    min 36, m=35: CANT
    min 36, m=36: CANT
    min 36, m=37: CANT
    min 36, m=38: PASS
    min 36, m=39: PASS
    max 36, m=33: PASS
    max 36, m=34: PASS
    max 36, m=38: VIOL
    max 36, m=39: VIOL
    min [36,37], m=38: CANT
    min [36,37], m=39: PASS
    min 36, m=50, invalid: CANT
    min 36, onesided +50: PASS
    max 36, onesided +50: VIOL
    min 36, onesided -20: VIOL
    max 36, onesided -20: PASS
    min [-1.5,0.5], m=-4: VIOL |}]
;;

let%expect_test "20,000 random inputs agree with the integer rule" =
  let rng = Random.State.make [| 2026 |] in
  let mismatches = ref 0 in
  for _ = 1 to 20_000 do
    (* Mostly near the bound, where the answer changes; sometimes anywhere. *)
    let n_lo = Random.State.int_incl rng (-(1 lsl 19)) ((1 lsl 19) - 1) in
    let n_lo =
      if Random.State.bool rng then Int.clamp_exn (n_lo / 64) ~min:(-2000) ~max:2000 else n_lo
    in
    let near = (n_lo / 16) + Random.State.int_incl rng (-70) 70 in
    let m =
      if Random.State.int rng 4 = 0
      then Random.State.int_incl rng (-32768) 32767
      else Int.clamp_exn near ~min:(-32768) ~max:32767
    in
    let width = Random.State.int_incl rng 0 1023 in
    let is_max = Random.State.bool rng in
    let invalid = Random.State.int rng 8 = 0 in
    let onesided = Random.State.int rng 4 = 0 in
    let got = run ~m ~n_lo ~width ~is_max ~invalid ~onesided in
    let want = reference ~m ~n_lo ~width ~is_max ~invalid ~onesided in
    if not (String.equal got want)
    then (
      Int.incr mismatches;
      if !mismatches <= 5
      then
        Stdio.printf
          "MISMATCH m=%d n_lo=%d width=%d max=%b inv=%b one=%b: twin %s, rule %s\n"
          m
          n_lo
          width
          is_max
          invalid
          onesided
          got
          want)
  done;
  Stdio.printf "mismatches: %d\n" !mismatches;
  [%expect {| mismatches: 0 |}]
;;
