/-
`#assert_std_axioms c₁ c₂ …` fails the build unless every named constant depends on no axiom
beyond `propext`, `Classical.choice` and `Quot.sound`. In particular it rejects `sorryAx` and
`Lean.ofReduceBool` (`native_decide`).
-/
import Lean

open Lean Elab Command

elab "#assert_std_axioms " ids:ident+ : command => do
  for id in ids do
    let n ← liftCoreM <| realizeGlobalConstNoOverloadWithInfo id
    let axs ← liftCoreM <| collectAxioms n
    for a in axs do
      unless a == ``propext || a == ``Classical.choice || a == ``Quot.sound do
        throwErrorAt id "{n} depends on the axiom {a}"
    logInfoAt id m!"{n}: axioms {axs.qsort Name.lt}"
