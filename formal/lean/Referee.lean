-- SPDX-License-Identifier: Apache-2.0
import Referee.Examples

open Referee
#check soundness (R := Rat)
#print axioms Referee.soundness
#print axioms Referee.faster
#print axioms Referee.roundTrip
#print axioms Referee.refused
#print axioms Referee.outward
#print axioms Referee.compiledSound
#print axioms Referee.crossing
#print axioms Referee.clock
#print axioms Referee.offsets
#print axioms Referee.guard
#print axioms Referee.verdict
#print axioms Referee.atLeast
#print axioms Referee.atMost
#print axioms Referee.compiledOneSided
