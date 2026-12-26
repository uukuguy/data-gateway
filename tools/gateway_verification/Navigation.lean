/- The order of inputs is checked against the live provider by check_navigation. -/
def scopeAllowed (requested same unknown strict : Bool) :=
  !requested || (if unknown then !strict else same)

theorem conflictNeverAdmitted (strict : Bool) :
    scopeAllowed true false false strict = false := by rfl

theorem strictNeedsExplicitMatch (same unknown : Bool) :
    scopeAllowed true same unknown true = true ↔ unknown = false ∧ same = true := by
  cases same <;> cases unknown <;> decide

def scopedDefault (active unique exactName matching : Bool) :=
  !active && unique && exactName && matching

theorem scopedDefaultExact (a u e m : Bool) :
    scopedDefault a u e m = true ↔ a = false ∧ u = true ∧ e = true ∧ m = true := by
  simp [scopedDefault, and_assoc]

def snapshotRoute (unique valid pinned matchesPin : Bool) : String :=
  if !unique || !valid then "dictionary_snapshot_unavailable"
  else if pinned && !matchesPin then "dictionary_revision_changed"
  else "accepted"

theorem snapshotAdmitted (u v p m : Bool) :
    snapshotRoute u v p m = "accepted" ↔ u = true ∧ v = true ∧ (p = false ∨ m = true) := by
  cases u <;> cases v <;> cases p <;> cases m <;> decide

theorem snapshotPinChanged (u v p m : Bool) :
    snapshotRoute u v p m = "dictionary_revision_changed" ↔
      u = true ∧ v = true ∧ p = true ∧ m = false := by
  cases u <;> cases v <;> cases p <;> cases m <;> decide

def sourceAllowed (unique verified fresh stable compatible confirmed : Bool) :=
  unique && verified && fresh && stable && compatible && confirmed

theorem positiveEvidence (u v f s p c : Bool) :
    sourceAllowed u v f s p c = true ↔
      u = true ∧ v = true ∧ f = true ∧ s = true ∧ p = true ∧ c = true := by
  simp [sourceAllowed, and_assoc]

def metricStep (complete choice eligible : Bool) : String :=
  if !complete then "blocked"
  else if choice then "needs_data_source_selection"
  else if eligible then "ready_for_measurement_prepare"
  else "ready_for_binding_lookup"

theorem prepareIff (complete choice eligible : Bool) :
    metricStep complete choice eligible = "ready_for_measurement_prepare" ↔
      complete = true ∧ choice = false ∧ eligible = true := by
  cases complete <;> cases choice <;> cases eligible <;> decide

theorem lookupIff (complete choice eligible : Bool) :
    metricStep complete choice eligible = "ready_for_binding_lookup" ↔
      complete = true ∧ choice = false ∧ eligible = false := by
  cases complete <;> cases choice <;> cases eligible <;> decide

def disposition (blocked choice partialResult actions : Bool) : String :=
  if blocked then "stop"
  else if actions then (if choice || partialResult then "review" else "ready")
  else if choice then "clarify"
  else if partialResult then "stop"
  else "done"

theorem protectedAlwaysStops (choice partialResult actions : Bool) :
    disposition true choice partialResult actions = "stop" := by rfl

theorem readyIff (blocked choice partialResult actions : Bool) :
    disposition blocked choice partialResult actions = "ready" ↔
      blocked = false ∧ choice = false ∧ partialResult = false ∧ actions = true := by
  cases blocked <;> cases choice <;> cases partialResult <;> cases actions <;> decide

theorem noChoiceByRank (partialResult : Bool) :
    disposition false true partialResult false = "clarify" := by rfl

def publicationStep (remaining filtered review choice : Bool) : String :=
  if !remaining then "stop"
  else if filtered || review || choice then "review" else "ready"

theorem noPromotion (remaining filtered review choice : Bool) :
    publicationStep remaining filtered review choice = "ready" ↔
      remaining = true ∧ filtered = false ∧ review = false ∧ choice = false := by
  cases remaining <;> cases filtered <;> cases review <;> cases choice <;> decide

theorem emptyStops (filtered review choice : Bool) :
    publicationStep false filtered review choice = "stop" := by rfl

#print axioms scopedDefaultExact
#print axioms snapshotAdmitted
#print axioms snapshotPinChanged
#print axioms conflictNeverAdmitted
#print axioms strictNeedsExplicitMatch
#print axioms positiveEvidence
#print axioms prepareIff
#print axioms lookupIff
#print axioms protectedAlwaysStops
#print axioms readyIff
#print axioms noChoiceByRank
#print axioms noPromotion
#print axioms emptyStops

def main : IO Unit := do
  for i in [:16] do
    IO.println (scopeAllowed (i.testBit 0) (i.testBit 1) (i.testBit 2) (i.testBit 3))
  for i in [:16] do
    IO.println (scopedDefault (i.testBit 0) (i.testBit 1) (i.testBit 2) (i.testBit 3))
  for i in [:16] do
    IO.println (snapshotRoute (i.testBit 0) (i.testBit 1) (i.testBit 2) (i.testBit 3))
  for i in [:64] do
    IO.println (sourceAllowed (i.testBit 0) (i.testBit 1) (i.testBit 2) (i.testBit 3) (i.testBit 4) (i.testBit 5))
  for i in [:8] do
    IO.println (metricStep (i.testBit 0) (i.testBit 1) (i.testBit 2))
  for i in [:16] do
    IO.println (disposition (i.testBit 0) (i.testBit 1) (i.testBit 2) (i.testBit 3))
  for i in [:16] do
    IO.println (publicationStep (i.testBit 0) (i.testBit 1) (i.testBit 2) (i.testBit 3))
