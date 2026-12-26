def replay (demo ready : Bool) := !demo && ready
def operating (demo ready declared injection : Bool) :=
  replay demo ready && declared && injection
def overload (demo ready declared injection thermal : Bool) :=
  operating demo ready declared injection && thermal

theorem replayWithoutOperating (i t : Bool) :
    replay false true = true ∧ operating false true false i = false ∧
    overload false true false i t = false := by simp [replay, operating, overload]

theorem operatingRequiresEvidence (d r a i : Bool) :
    operating d r a i = true ↔ d = false ∧ r = true ∧ a = true ∧ i = true := by
  simp [operating, replay, and_assoc]

theorem overloadRequiresRating (d r a i t : Bool) :
    overload d r a i t = true ↔ operating d r a i = true ∧ t = true := by
  simp [overload]

#print axioms replayWithoutOperating
#print axioms operatingRequiresEvidence
#print axioms overloadRequiresRating

def main : IO Unit := do
  for n in [:32] do
    let b := fun k => n.testBit k
    let x := replay (b 0) (b 1)
    let y := operating (b 0) (b 1) (b 2) (b 3)
    let z := overload (b 0) (b 1) (b 2) (b 3) (b 4)
    IO.println s!"{x} {y} {z}"
