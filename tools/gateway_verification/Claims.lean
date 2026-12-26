def covered (finished exact valid : Bool) := finished && exact && valid
def top (finished exact valid grid : Bool) := covered finished exact valid && grid
def energy (finished exact valid single voltage : Bool) :=
  covered finished exact valid && single && !voltage

theorem completeOnly (f e v : Bool) :
    covered f e v = true ↔ f = true ∧ e = true ∧ v = true := by
  simp [covered, and_assoc]

theorem topRequiresGrid (f e v g : Bool) :
    top f e v g = true ↔ covered f e v = true ∧ g = true := by
  simp [top]

theorem integralRequiresSinglePowerDay (f e v s b : Bool) :
    energy f e v s b = true ↔ covered f e v = true ∧ s = true ∧ b = false := by
  simp [energy, and_assoc]

def candidate (supported consistent valueOk timeOk : Bool) :=
  supported && consistent && valueOk && timeOk

theorem candidateRequiresPair (s c v t : Bool) :
    candidate s c v t = true ↔ s = true ∧ c = true ∧ v = true ∧ t = true := by
  simp [candidate, and_assoc]

theorem independentSectionPeak (minValue minTime : Bool) :
    (candidate true true true true, candidate true true minValue minTime).1 = true := by
  rfl

#print axioms completeOnly
#print axioms topRequiresGrid
#print axioms integralRequiresSinglePowerDay
#print axioms candidateRequiresPair
#print axioms independentSectionPeak

def main : IO Unit := do
  for i in [:64] do
    let bit := fun n => i.testBit n
    let c := covered (bit 0) (bit 1) (bit 2)
    let t := top (bit 0) (bit 1) (bit 2) (bit 3)
    let a := energy (bit 0) (bit 1) (bit 2) (bit 4) (bit 5)
    IO.println s!"{c} {t} {a}"

  for i in [:16] do
    IO.println (candidate (i.testBit 0) (i.testBit 1) (i.testBit 2) (i.testBit 3))
