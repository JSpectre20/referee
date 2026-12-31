-- SPDX-License-Identifier: Apache-2.0
import Std
open Std
open Lean.Grind
namespace Referee
variable {R : Type} [CommRing R] [LE R] [LT R] [LawfulOrderLT R] [IsLinearOrder R] [OrderedRing R] [DecidableLT R]

def mag (x : R) := if x < 0 then -x else x
def clip (x : R) := if x < 0 then 0 else x

theorem clock (x eps p : R) (hl : -p ≤ eps) (hu : eps ≤ p) :
    x - p * mag x ≤ (1+eps)*x ∧ (1+eps)*x ≤ x + p * mag x := by
  unfold mag
  split
  · have a := OrderedRing.mul_le_mul_of_nonneg_right hl (by grind : 0 ≤ -x)
    have b := OrderedRing.mul_le_mul_of_nonneg_right hu (by grind : 0 ≤ -x)
    grind
  · have a := OrderedRing.mul_le_mul_of_nonneg_right hl (by grind : 0 ≤ x)
    have b := OrderedRing.mul_le_mul_of_nonneg_right hu (by grind : 0 ≤ x)
    grind

omit [DecidableLT R] in
/-- A faster edge scales its offset towards zero. The envelope must include zero. -/
theorem faster (x l h k : R) (a : l ≤ x) (b : x ≤ h) (c : l ≤ 0) (d : 0 ≤ h)
    (f : 0 ≤ k) (g : k ≤ 1) : l ≤ k*x ∧ k*x ≤ h := by
  have i := OrderedRing.mul_le_mul_of_nonneg_left a f
  have j := OrderedRing.mul_le_mul_of_nonneg_left b f
  have m := OrderedRing.mul_le_mul_of_nonneg_right g d
  have n := OrderedRing.mul_le_mul_of_nonneg_right g (by grind : 0 ≤ -l)
  grind

omit [DecidableLT R] in
theorem offsets (s e skew sl sh el eh sk : R)
    (start : sl ≤ s ∧ s ≤ sh) (stop : el ≤ e ∧ e ≤ eh)
    (path : -sk ≤ skew ∧ skew ≤ sk) :
    el-sh-sk ≤ e-s+skew ∧ e-s+skew ≤ eh-sl+sk := by grind

def lower (n a p : R) := n - clip (-a + p * mag (n+a))
def upper (n b p : R) := n + clip (b + p * mag (n+b))

theorem guard (n a b d eps p : R) (range : a ≤ d ∧ d ≤ b)
    (rate : -p ≤ eps ∧ eps ≤ p) (small : p < 1) :
    lower n a p ≤ (1+eps)*(n+d) ∧ (1+eps)*(n+d) ≤ upper n b p := by
  have pos : 0 ≤ 1+eps := by grind
  have l := OrderedRing.mul_le_mul_of_nonneg_left (by grind : n+a ≤ n+d) pos
  have h := OrderedRing.mul_le_mul_of_nonneg_left (by grind : n+d ≤ n+b) pos
  have lo := (clock (n+a) eps p rate.1 rate.2).1
  have hi := (clock (n+b) eps p rate.1 rate.2).2
  have aux (x : R) : x ≤ clip x := by unfold clip; split <;> grind
  have i := aux (-a + p * mag (n+a))
  have j := aux (b + p * mag (n+b))
  unfold lower upper
  grind

/-- In order: minimum PASS, minimum VIOLATION, maximum PASS, maximum VIOLATION.
    Equality on the digital comparison is safe only under strict timestamp error. -/
def Sound (t n m u l h : R) : Prop :=
  (h ≤ m-u → n ≤ t) ∧ (m+u ≤ l → t < n) ∧
  (m+u ≤ l → t ≤ n) ∧ (h ≤ m-u → n < t)

omit [DecidableLT R] in
/-- ISA v1 M, "an old end before a young one": the chip knows only that the interval is at LEAST m (less u). That half
    of the timestamp premise is enough for a minimum PASS and a maximum VIOLATION. -/
theorem atLeast (t n m u h d eps : R) (pos : 0 < 1+eps) (stamp : m-u < (1+eps)*(t+d))
    (bound : (1+eps)*(n+d) ≤ h) (say : h ≤ m-u) : n < t := by
  apply Classical.byContradiction
  intro bad
  have := OrderedRing.mul_le_mul_of_nonneg_left (by grind : t+d ≤ n+d) (by grind : 0 ≤ 1+eps)
  grind
omit [DecidableLT R] in
/-- "at MOST m": a minimum VIOLATION and a maximum PASS. -/
theorem atMost (t n m u l d eps : R) (pos : 0 < 1+eps) (stamp : (1+eps)*(t+d) < m+u)
    (bound : l ≤ (1+eps)*(n+d)) (say : m+u ≤ l) : t < n := by
  apply Classical.byContradiction
  intro bad
  have := OrderedRing.mul_le_mul_of_nonneg_left (by grind : n+d ≤ t+d) (by grind : 0 ≤ 1+eps)
  grind

omit [DecidableLT R] in
theorem verdict (t n m u l h d eps : R) (pos : 0 < 1+eps)
    (stamp : m-u < (1+eps)*(t+d) ∧ (1+eps)*(t+d) < m+u)
    (bounds : l ≤ (1+eps)*(n+d) ∧ (1+eps)*(n+d) ≤ h) :
    Sound t n m u l h := by
  have above := atLeast t n m u h d eps pos stamp.1 bounds.2
  have below := atMost t n m u l d eps pos stamp.2 bounds.1
  unfold Sound
  grind

theorem soundness (t n m u l h s e skew sl sh el eh sk eps p : R)
    (start : sl ≤ s ∧ s ≤ sh) (stop : el ≤ e ∧ e ≤ eh)
    (path : -sk ≤ skew ∧ skew ≤ sk)
    (rate : -p ≤ eps ∧ eps ≤ p) (small : p < 1)
    (stamp : m-u < (1+eps)*(t+(e-s+skew)) ∧ (1+eps)*(t+(e-s+skew)) < m+u)
    (rounded : l ≤ lower n (el-sh-sk) p ∧ upper n (eh-sl+sk) p ≤ h) :
    Sound t n m u l h := by
  have enclosed := guard n _ _ _ eps p (offsets _ _ _ _ _ _ _ _ start stop path) rate small
  exact verdict t n m u l h _ eps (by grind) stamp (by grind)

end Referee

namespace Referee
variable {R : Type} [CommRing R] [LE R] [LT R] [LawfulOrderLT R] [IsLinearOrder R] [OrderedRing R]

/-- At full slew time the crossing function is monotone in either direction.
    The offset hull includes both endpoints and zero for each permitted shape. -/
theorem crossing (f : R → R) (vil v vih ref k l h : R)
    (order : (∀ x y, x ≤ y → f x ≤ f y) ∨ (∀ x y, x ≤ y → f y ≤ f x))
    (pad : vil ≤ v ∧ v ≤ vih)
    (left : l ≤ f vil - f ref ∧ f vil - f ref ≤ h)
    (right : l ≤ f vih - f ref ∧ f vih - f ref ≤ h)
    (zero : l ≤ 0 ∧ 0 ≤ h) (scale : 0 ≤ k ∧ k ≤ 1) :
    l ≤ k * (f v - f ref) ∧ k * (f v - f ref) ≤ h := by
  have between : l ≤ f v - f ref ∧ f v - f ref ≤ h := by
    cases order with
    | inl inc =>
      have a := inc _ _ pad.1
      have b := inc _ _ pad.2
      grind
    | inr dec =>
      have a := dec _ _ pad.1
      have b := dec _ _ pad.2
      grind
  exact faster _ _ _ _ between.1 between.2 zero.1 zero.2 scale.1 scale.2

end Referee
