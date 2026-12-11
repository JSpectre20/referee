(* edge_ts: the edge-timestamp unit, written in Hardcaml.

   This is a twin of src/edge_ts.v (the block on the chip). It is not used on
   the chip: hardcaml/equiv/ proves that the Verilog it generates is
   equivalent to src/edge_ts.v, cycle for cycle from reset, at the chip's size
   (4 pins, 16-bit timestamps) and at the size the formal proofs use (2 pins,
   6-bit timestamps). So the timing contract proved for src/edge_ts.v
   (formal/edge_ts.sby: every timestamp is 1 to 3 cycles after the real edge,
   so any interval between two edges is measured to within 2 cycles) applies
   to this twin exactly as far as it applies to the chip.

   For each of [n] pins, every cycle:
   - a two-flop synchronizer (s1, s2) and s3 = s2 one cycle ago, for edges;
   - rise / fall pulses, and the timestamp [now] latched at each edge;
   - sticky bits: toggled, missed (two transitions in the synchronizer at
     once), rise_seen / fall_seen (an edge since the last [clear]);
   - stale flags: no edge latched yet, or the timestamp is a quarter of the
     counter's range old (so an interval can't alias when [now] wraps);
   - last_fall: the last edge latched was a fall.

   The reset is synchronous and active low, applied as the last step in front
   of each flop, exactly as in the Verilog. Internal names (s1, s2, s3, warm)
   are the Verilog's, so the equivalence checker can line up the state. The
   full explanation is in src/edge_ts.v and docs/edge_ts.md. *)

open! Base
open Hardcaml
open Signal

module type Params = sig
  val n : int (* pins watched *)
  val ts_w : int (* timestamp width; wraps *)
end

(* The instance on the chip (src/engine_sys.v, u_edge). *)
module Chip : Params = struct
  let n = 4
  let ts_w = 16
end

(* The size the formal proofs use (formal/edge_ts_formal.sv,
   verdict_formal.sv, m_formal.sv): 6-bit timestamps, so the wrap is reached. *)
module Proof : Params = struct
  let n = 2
  let ts_w = 6
end

(* Deliberate bugs, for the negative controls of the equivalence check (each
   must be reported different from src/edge_ts.v):
   - [Fall_late]: falling edges stamped one cycle late, on every pin (the same
     bug as EDGE_TS_MUTANT_FALL_LATE, which formal/edge_ts.sby must reject);
   - [Last_pin_stale_late]: on the last pin only, the rise timestamp turns
     stale one cycle late (at a quarter of the range plus one): a bug at the
     wrap, on one pin. *)
type bug =
  | Fall_late
  | Last_pin_stale_late

module Make (P : Params) = struct
  let n = P.n
  let ts_w = P.ts_w

  module I = struct
    type 'a t =
      { clk : 'a
      ; rst_n : 'a (* synchronous, active low *)
      ; pins : 'a [@bits n] (* asynchronous, straight from the pads *)
      ; now : 'a [@bits ts_w] (* free-running cycle counter *)
      ; clear : 'a [@bits n] (* clear the sticky bits; an edge in the same cycle wins *)
      }
    [@@deriving sexp_of, hardcaml]
  end

  module O = struct
    type 'a t =
      { level : 'a [@bits n]
      ; level3 : 'a [@bits n]
      ; rise : 'a [@bits n]
      ; fall : 'a [@bits n]
      ; rise_ts : 'a [@bits n * ts_w] (* pin i at bits [i*ts_w, (i+1)*ts_w) *)
      ; fall_ts : 'a [@bits n * ts_w]
      ; toggled : 'a [@bits n]
      ; rise_stale : 'a [@bits n]
      ; fall_stale : 'a [@bits n]
      ; missed : 'a [@bits n]
      ; last_fall : 'a [@bits n]
      ; rise_seen : 'a [@bits n]
      ; fall_seen : 'a [@bits n]
      }
    [@@deriving sexp_of, hardcaml]
  end

  (* [bug] is only for the negative controls (see [bug] above). *)
  let create ?bug (i : _ I.t) : _ O.t =
    let spec = Reg_spec.create ~clock:i.clk () in
    (* A flop whose next value is [f q], with the synchronous reset as the
       last step in front of it: in reset it loads [reset]. *)
    let flop name ~reset f =
      reg_fb spec ~width:(width reset) ~f:(fun q -> mux2 i.rst_n (f q) reset) -- name
    in
    let zeros = zero n in
    (* 2 ** (ts_w - 2): a timestamp this old is stale. *)
    let quarter = of_int ~width:ts_w (1 lsl (ts_w - 2)) in
    (* Warm-up: edge reporting is off until s3 holds the real pin level
       (three clock edges after reset), so a pin that was high all along is
       not reported as a rise. *)
    let warm = flop "warm" ~reset:(zero 2) (fun w -> mux2 (w ==:. 3) w (w +:. 1)) in
    let armed = repeat (warm ==:. 3) n in
    let s1 = flop "s1" ~reset:zeros (fun _ -> i.pins) in
    let s2 = flop "s2" ~reset:zeros (fun _ -> s1) in
    let s3 = flop "s3" ~reset:zeros (fun _ -> s2) in
    let rise = armed &: s2 &: ~:s3 in
    let fall = armed &: ~:s2 &: s3 in
    let not_clear = ~:(i.clear) in
    (* A new edge wins over a clear in the same cycle. *)
    let toggled = flop "toggled" ~reset:zeros (fun t -> t &: not_clear |: rise |: fall) in
    (* Two transitions in the synchronizer at once (s1 != s2 != s3). *)
    let missed =
      flop "missed" ~reset:zeros (fun m ->
        m &: not_clear |: (armed &: (s1 ^: s2) &: (s2 ^: s3)))
    in
    (* Which edge came last (a fall wins if both, as in the Verilog, where
       the fall assignment comes second; a pin can't rise and fall at once). *)
    let last_fall = flop "last_fall" ~reset:zeros (fun l -> fall |: (l &: ~:rise)) in
    (* SEEN (ISA v1 M): an edge of that kind since the last cycle [clear] was
       high; an edge in that very cycle is seen. *)
    let seen name edge =
      flop name ~reset:zeros (fun s -> i.clear &: edge |: (not_clear &: (s |: edge)))
    in
    let rise_seen = seen "rise_seen" rise in
    let fall_seen = seen "fall_seen" fall in
    (* Per pin: the timestamp latch and its stale flag. *)
    let pin_ts kind edge ~stamp ~stale_at =
      List.init n ~f:(fun p ->
        let e = bit edge p in
        let ts =
          flop (Printf.sprintf "%s_ts_%d" kind p) ~reset:(zero ts_w) (fun ts ->
            mux2 e stamp ts)
        in
        (* Stale out of reset (nothing latched yet) and when the timestamp
           turns a quarter of the range old; fresh again at a new edge. The
           age now - ts grows by exactly 1 a cycle, so an equality compare
           catches the crossing without wrap trouble. *)
        let stale =
          flop (Printf.sprintf "%s_stale_%d" kind p) ~reset:vdd (fun st ->
            mux2 e gnd (mux2 (i.now -: ts ==: stale_at p) vdd st))
        in
        ts, stale)
    in
    let rise_pins =
      pin_ts "rise" rise ~stamp:i.now ~stale_at:(fun p ->
        match bug with
        | Some Last_pin_stale_late when p = n - 1 -> quarter +:. 1
        | _ -> quarter)
    in
    let fall_pins =
      pin_ts
        "fall"
        fall
        ~stamp:
          (match bug with
           | Some Fall_late -> i.now +:. 1
           | _ -> i.now)
        ~stale_at:(fun _ -> quarter)
    in
    (* Pin 0 in the low bits, as in the Verilog's [i*TS_W +: TS_W]. *)
    let ts_of pins = concat_lsb (List.map pins ~f:fst) in
    let stale_of pins = concat_lsb (List.map pins ~f:snd) in
    { level = s2
    ; level3 = s3
    ; rise
    ; fall
    ; rise_ts = ts_of rise_pins
    ; fall_ts = ts_of fall_pins
    ; toggled
    ; rise_stale = stale_of rise_pins
    ; fall_stale = stale_of fall_pins
    ; missed
    ; last_fall
    ; rise_seen
    ; fall_seen
    }
  ;;
end
