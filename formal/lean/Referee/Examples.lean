import Referee.Bridge

namespace Referee

-- Exact threshold at 10 cycles. Reports 12 and 8 hit both SHARP equalities.
example : compileBound 160 0 0 0 0 0 0 = some (160, 0) := by decide +kernel
example : Sound (192 : Rat) 160 192 32 160 160 ∧
    Sound (128 : Rat) 160 128 32 160 160 := by unfold Sound; decide +kernel
example : ¬ ((160 : Rat) ≤ 160-32) ∧ ¬ ((160 : Rat)+32 ≤ 160) := by decide +kernel

-- A min PASS would be false with an unguarded (or inward-rounded) upper bound.
def falsePass (t n m d eps badHi goodHi : Rat) : Prop :=
  t < n ∧ m-32 < (1+eps)*(t+d) ∧ (1+eps)*(t+d) < m+32 ∧ badHi ≤ m-32 ∧ m-32 < goodHi

-- Omit one cycle of skew.
example : falsePass 152 160 192 16 0 160 (upper (160 : Rat) 16 0).ceil := by
  unfold falsePass; decide +kernel
-- Ignore +5000 ppm.
example : falsePass (160-1/2) 160 192 0 (1/200) 160 (upper (160 : Rat) 0 (1/200)).ceil := by
  unfold falsePass; decide +kernel
-- Floor instead of ceiling on a fractional upper endpoint.
example : falsePass (160-1/4) 160 192 (1/2) 0 (upper (160 : Rat) (1/2) 0).floor
    (upper (160 : Rat) (1/2) 0).ceil := by unfold falsePass; decide +kernel
-- A closed timestamp error would let a legal minimum be called a violation.
example : (160 : Rat) ≤ 128+32 ∧ ¬ Sound (160 : Rat) 160 128 32 160 160 := by
  unfold Sound; decide +kernel

example : compileBound 0 0 0 0 0 (1/2) (1/100) = some (1048575, 2) := by decide +kernel
example : encode (-524288) (-523265) = some (524288, 1023) := by decide
example : encode 524287 525310 = some (524287, 1023) := by decide
example : encode 524288 524288 = none ∧ encode (-524289) 0 = none ∧ encode 0 1024 = none := by decide

end Referee
