/- Admission of claims over one returned grid. Source identity, unit metadata
   and point normalization are checked by the runtime and fixture tests. -/
def whole (confirmed covered aligned : Bool) := confirmed && covered && aligned
def estimate (c g a power energy known : Bool) :=
  whole c g a && known && power && !energy
def additive (c g a power energy known : Bool) :=
  whole c g a && known && energy && !power

theorem wholeExact (c g a : Bool) :
    whole c g a = true ↔ c = true ∧ g = true ∧ a = true := by
  simp [whole, and_assoc]

theorem estimateExact (c g a p e u : Bool) :
    estimate c g a p e u = true ↔
    whole c g a = true ∧ u = true ∧ p = true ∧ e = false := by
  simp [estimate, and_assoc]

theorem additiveExact (c g a p e u : Bool) :
    additive c g a p e u = true ↔
    whole c g a = true ∧ u = true ∧ e = true ∧ p = false := by
  simp [additive, and_assoc]

theorem exclusiveAmounts (c g a p e u : Bool) :
    (estimate c g a p e u && additive c g a p e u) = false := by
  cases p <;> simp [estimate, additive]

#print axioms wholeExact
#print axioms estimateExact
#print axioms additiveExact
#print axioms exclusiveAmounts

def main : IO Unit := do
  for i in [:64] do
    let bit := fun n => i.testBit n
    let w := whole (bit 0) (bit 1) (bit 2)
    let r := estimate (bit 0) (bit 1) (bit 2) (bit 3) (bit 4) (bit 5)
    let s := additive (bit 0) (bit 1) (bit 2) (bit 3) (bit 4) (bit 5)
    IO.println s!"{w} {r} {s}"
