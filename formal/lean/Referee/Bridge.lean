-- SPDX-License-Identifier: Apache-2.0
import Referee.Guard
import Referee.Encoding

namespace Referee

/-- All time quantities here are in sixteenths of a nominal clock cycle.
    eps and p are dimensionless. -/
def compileBound (n sl sh el eh sk p : Rat) :=
  encode (lower n (el-sh-sk) p).floor (upper n (eh-sl+sk) p).ceil

theorem compiledSound (t n m s e skew sl sh el eh sk eps p : Rat) (bits width : Int)
    (start : sl ≤ s ∧ s ≤ sh) (stop : el ≤ e ∧ e ≤ eh)
    (path : -sk ≤ skew ∧ skew ≤ sk)
    (rate : -p ≤ eps ∧ eps ≤ p) (small : p < 1)
    (stamp : m-32 < (1+eps)*(t+(e-s+skew)) ∧ (1+eps)*(t+(e-s+skew)) < m+32)
    (ok : compileBound n sl sh el eh sk p = some (bits, width)) :
    Sound t n m 32 (signed bits : Rat) ((signed bits + width : Int) : Rat) := by
  obtain ⟨_, _, _, _, lo, hi⟩ := roundTrip ok
  apply soundness t n m 32 _ _ s e skew sl sh el eh sk eps p start stop path rate small stamp
  rw [hi, lo]
  refine ⟨Rat.floor_le _, ?_⟩
  rw [Rat.ceil_eq_neg_floor_neg, Rat.intCast_neg]
  have := Rat.floor_le (-(upper n (eh-sl+sk) p))
  grind

end Referee

namespace Referee

/-- A one-sided observation supplies only the strict inequality selected by
    its sign. The chip only enables the matching pair of comparisons. -/
theorem compiledOneSided (t n m s e skew sl sh el eh sk eps p : Rat) (bits width : Int)
    (start : sl ≤ s ∧ s ≤ sh) (stop : el ≤ e ∧ e ≤ eh)
    (path : -sk ≤ skew ∧ skew ≤ sk)
    (rate : -p ≤ eps ∧ eps ≤ p) (small : p < 1)
    (stamp : if 0 ≤ m then m-32 < (1+eps)*(t+(e-s+skew))
             else (1+eps)*(t+(e-s+skew)) < m+32)
    (ok : compileBound n sl sh el eh sk p = some (bits, width)) :
    (0 ≤ m → ((signed bits + width : Int) : Rat) ≤ m-32 → n < t) ∧
    (m < 0 → m+32 ≤ (signed bits : Rat) → t < n) := by
  obtain ⟨_, _, _, _, lo, hi⟩ := roundTrip ok
  have enclosed := guard n _ _ _ eps p (offsets _ _ _ _ _ _ _ _ start stop path) rate small
  have pos : 0 < 1+eps := by grind
  rw [hi, lo]
  constructor
  · intro sign
    rw [if_pos sign] at stamp
    apply atLeast t n m 32 _ _ eps pos stamp
    rw [Rat.ceil_eq_neg_floor_neg, Rat.intCast_neg]
    have := Rat.floor_le (-(upper n (eh-sl+sk) p))
    grind
  · intro sign
    rw [if_neg (by grind : ¬ 0 ≤ m)] at stamp
    apply atMost t n m 32 _ _ eps pos stamp
    have := Rat.floor_le (lower n (el-sh-sk) p)
    grind

end Referee
