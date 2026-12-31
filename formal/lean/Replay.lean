-- SPDX-License-Identifier: Apache-2.0
import Lean
import Lean.Replay
open Lean
/-- Re-check every constant the project's own modules add, on top of the environment of everything else they import. -/
def main (mods : List String) : IO UInt32 := do
  initSearchPath (← findSysroot)
  let names := mods.map String.toName
  let env ← importModules (names.map ({module := ·})).toArray {} 0
  let mine := env.header.moduleNames.toList.filter fun n => n.getRoot == `Referee
  let others := env.header.moduleNames.toList.filter fun n => n.getRoot != `Referee
  let mut new : Std.HashMap Name ConstantInfo := {}
  for m in mine do
    let some i := env.getModuleIdx? m | throw (IO.userError s!"missing module {m}")
    for c in env.header.moduleData[i.toNat]!.constants do new := new.insert c.name c
  if new.isEmpty then throw (IO.userError "no declarations to replay")
  let base ← importModules (others.map ({module := ·})).toArray {} 0
  discard <| base.replay new
  IO.println s!"kernel re-checked {new.size} constants of {mine}"
  return 0
