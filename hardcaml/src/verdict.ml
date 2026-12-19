(* verdict: the referee's three-valued rule, written in Hardcaml.

   This is a twin of src/verdict.v (the block on the chip). It is not used on
   the chip: hardcaml/equiv/ proves that the Verilog it generates is logically
   equivalent to src/verdict.v for every input, at the chip's sizes and at the
   sizes formal/verdict.sby uses, so the formal proofs made on src/verdict.v
   apply to this twin exactly as far as they apply to the chip.

   Given an interval m measured from edge timestamps (signed cycles), a bound
   [n_lo, n_lo + width] (signed fixed point, cycles with [frac_w] fractional
   bits), a minimum / maximum flag and the uncertainty U, answer:

     PASS           the true interval certainly meets the bound
     VIOLATION      the true interval certainly breaks the bound
     neither        CAN'T TELL (INDETERMINATE)

     minimum bound  PASS if m - U >= n_hi   VIOLATION if m + U <= n_lo  (< if not sharp)
     maximum bound  PASS if m + U <= n_lo   VIOLATION if m - U >= n_hi  (> if not sharp)

   PASS is tested against the far end of the bound and VIOLATION against the
   near end, so both stay sound wherever in [n_lo, n_hi] the true bound lies.
   [onesided] (ISA v1 M): m is a bound on one side only (m > 0: the interval is
   at least m; m < 0: at most m), so only the tests that side proves are made.
   The full explanation is in src/verdict.v and docs/verdict.md. *)

open! Base
open Hardcaml
open Signal

(* The sizes, as the parameters of src/verdict.v. *)
module type Params = sig
  val m_w : int (* width of m, signed cycles *)
  val frac_w : int (* fractional bits of n_lo and U *)
  val n_w : int (* width of n_lo, signed *)
  val wd_w : int (* width of [width], unsigned *)
  val u_fx : int (* the uncertainty U, in the same fixed point: 2 cycles *)
  val sharp : bool (* VIOLATION also when m + U = n_lo (min) / m - U = n_hi (max) *)
end

(* The one instance on the chip (src/engine.v, u_verdict). *)
module Chip : Params = struct
  let m_w = 16
  let frac_w = 4
  let n_w = m_w + frac_w
  let wd_w = 10
  let u_fx = 2 lsl frac_w
  let sharp = true
end

(* The sizes the formal proofs instantiate src/verdict.v with
   (formal/verdict_formal.sv, formal/m_formal.sv): timestamps of 6 bits, K = 4
   or 8 ticks per cycle (FRAC_W = 2 or 3), U = 2 cycles, both rule variants.
   The twin is checked equivalent at these sizes too, so the proofs made with
   them apply to it exactly as they apply to the Verilog. *)
module Proof (K : sig
    val k_w : int
    val sharp : bool
  end) : Params = struct
  let m_w = 6
  let frac_w = K.k_w
  let n_w = 6 + K.k_w + 1
  let wd_w = 1
  let u_fx = 2 lsl K.k_w
  let sharp = K.sharp
end

(* A deliberate bug, for the negative control of the equivalence check: the
   sharp VIOLATION test of a minimum bound weakened from <= to <. The check
   must report the twin different from src/verdict.v. *)
type bug = Sharp_min_weakened

module Make (P : Params) = struct
  module I = struct
    type 'a t =
      { m : 'a [@bits P.m_w]
      ; n_lo : 'a [@bits P.n_w]
      ; width : 'a [@bits P.wd_w]
      ; is_max : 'a
      ; invalid : 'a (* a stale or missed timestamp: force CAN'T TELL *)
      ; onesided : 'a
      }
    [@@deriving sexp_of, hardcaml]
  end

  module O = struct
    type 'a t =
      { pass : 'a
      ; violation : 'a
      }
    [@@deriving sexp_of, hardcaml]
  end

  (* One signed width in which m scaled up, plus or minus U, and n_hi can't
     overflow: the widest operand plus two bits. *)
  let w = Int.max (Int.max (P.m_w + P.frac_w) P.n_w) P.wd_w + 2

  (* [bug] is only for the negative control (see [bug] above). *)
  let create ?bug (i : _ I.t) : _ O.t =
    let weakened = Option.is_some bug in
    let mk = sresize (concat_msb [ i.m; zero P.frac_w ]) w in
    let u = of_int ~width:w P.u_fx in
    let n = sresize i.n_lo w in
    let nh = n +: uresize i.width w in
    let lo = mk -: u (* the true interval is above this ... *) in
    let hi = mk +: u (* ... and below this *) in
    let m_neg = msb i.m in
    let up_ok = ~:(i.onesided) |: ~:m_neg (* the "above the far end" tests *) in
    let dn_ok = ~:(i.onesided) |: m_neg (* the "below the near end" tests *) in
    let min_pass = up_ok &: (lo >=+ nh) in
    let min_viol =
      dn_ok &: if P.sharp && not weakened then hi <=+ n else hi <+ n
    in
    let max_pass = dn_ok &: (hi <=+ n) in
    let max_viol = up_ok &: if P.sharp then lo >=+ nh else lo >+ nh in
    let valid = ~:(i.invalid) in
    { pass = valid &: mux2 i.is_max max_pass min_pass
    ; violation = valid &: mux2 i.is_max max_viol min_viol
    }
  ;;
end
