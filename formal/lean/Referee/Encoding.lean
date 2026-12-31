-- SPDX-License-Identifier: Apache-2.0
import Std

namespace Referee

/-- Bounds use signed 20-bit sixteenths and an unsigned 10-bit width. -/
def encode (lo hi : Int) : Option (Int × Int) :=
  if -524288 ≤ lo ∧ lo < 524288 ∧ 0 ≤ hi - lo ∧ hi - lo ≤ 1023 then
    some (lo % 1048576, hi - lo)
  else none

def signed (bits : Int) := if bits ≥ 524288 then bits - 1048576 else bits

theorem roundTrip {l h b w : Int} (ok : encode l h = some (b, w)) :
    0 ≤ b ∧ b < 1048576 ∧ 0 ≤ w ∧ w ≤ 1023 ∧ signed b = l ∧ signed b + w = h := by
  unfold encode at ok
  split at ok
  · simp at ok
    unfold signed
    split <;> omega
  · contradiction

theorem refused (l h : Int) : encode l h = none ↔
    l < -524288 ∨ 524288 ≤ l ∨ h < l ∨ 1023 < h - l := by
  unfold encode
  split <;> simp <;> omega

/-- Exact rational endpoints a/d and b/e in nominal cycles.
    Int.ediv is floor division for positive denominators. -/
theorem outward (a b d e : Int) (hd : 0 < d) (he : 0 < e) :
    let l := (16*a) / d
    let h := -((-16*b) / e)
    l*d ≤ 16*a ∧ 16*a < (l+1)*d ∧ (h-1)*e < 16*b ∧ 16*b ≤ h*e := by
  have left := Int.emod_nonneg (16*a) (by omega : d ≠ 0)
  have right := Int.emod_nonneg (-16*b) (by omega : e ≠ 0)
  have := Int.emod_lt_of_pos (16*a) hd
  have upper := Int.emod_lt_of_pos (-16*b) he
  have x := Int.emod_add_mul_ediv (16*a) d
  have y := Int.emod_add_mul_ediv (-16*b) e
  dsimp
  rw [Int.mul_comm d] at x
  rw [Int.mul_comm e] at y
  simp only [Int.add_mul, Int.sub_mul, Int.one_mul, Int.neg_mul] at *
  omega

end Referee
