-- SPDX-License-Identifier: Apache-2.0
import Lean
import Lean.Replay
open Lean
/-- Re-check every constant the project's own modules add, against toolchain imports only. -/
def main (mods : List String) : IO UInt32 := do
  initSearchPath (← findSysroot)
  let names := mods.map String.toName
  let env ← importModules (names.map ({module := ·})).toArray {} 0
  let mine := env.header.moduleNames.toList.filter fun n => n.getRoot == `Referee
  let others := env.header.moduleNames.toList.filter fun n => n.getRoot != `Referee
  let foreign := others.filter fun n => !([`Init, `Std, `Lean].contains n.getRoot)
  unless foreign.isEmpty do throw (IO.userError s!"unexpected proof imports: {foreign}")
  let mut new : Std.HashMap Name ConstantInfo := {}
  for m in mine do
    let some i := env.getModuleIdx? m | throw (IO.userError s!"missing module {m}")
    for c in env.header.moduleData[i.toNat]!.constants do new := new.insert c.name c
  if new.isEmpty then throw (IO.userError "no declarations to replay")
  -- Resolve trusted imports from the distribution even if Lake added a local search path.
  searchPathRef.set (← getBuiltinSearchPath (← findSysroot))
  let base ← importModules (others.map ({module := ·})).toArray {} 0
  discard <| base.replay new
  IO.println s!"kernel re-checked {new.size} constants of {mine}"
  return 0
