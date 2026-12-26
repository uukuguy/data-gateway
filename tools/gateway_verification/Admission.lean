/- Bounded model of one lane after normalizing the monotonic clock. -/
def queueStep (duplicate full : Bool) : String :=
  if duplicate then "duplicate" else if full then "queue_full" else "enqueue"

theorem queueExact (d f : Bool) :
    queueStep d f = "enqueue" ↔ d = false ∧ f = false := by
  cases d <;> cases f <;> decide

def dispatchStep (cooling expired waiting : Bool) : String :=
  if cooling then "circuit_open"
  else if expired then "deadline"
  else if waiting then "wait" else "send"

theorem dispatchExact (c e w : Bool) :
    dispatchStep c e w = "send" ↔ c = false ∧ e = false ∧ w = false := by
  cases c <;> cases e <;> cases w <;> decide

theorem openBlocksWait (e w : Bool) : dispatchStep true e w = "circuit_open" := by rfl

def nextFailures (failures : Nat) (ok : Bool) :=
  if ok then 0 else min (failures + 1) 3

theorem probeFailureReopens (n : Nat) :
    nextFailures n false = 3 ↔ n ≥ 2 := by simp [nextFailures]; omega

theorem recovered (n : Nat) : nextFailures n true = 0 := by rfl

theorem bounded (n : Nat) (ok : Bool) : nextFailures n ok ≤ 3 := by
  cases ok <;> simp [nextFailures] <;> omega

def deliveryStep (cancelled complete resumable remaining : Bool) : String :=
  if cancelled then "stop"
  else if complete then "export"
  else if !resumable then "source_task_requires_attention"
  else if remaining then "reserve" else "source_budget_exhausted"

theorem reserveExact (c f r b : Bool) :
    deliveryStep c f r b = "reserve" ↔ c = false ∧ f = false ∧ r = true ∧ b = true := by
  cases c <;> cases f <;> cases r <;> cases b <;> decide

theorem exportExact (c f r b : Bool) :
    deliveryStep c f r b = "export" ↔ c = false ∧ f = true := by
  cases c <;> cases f <;> cases r <;> cases b <;> decide

def nextReservation (used budget : Nat) : Option Nat :=
  if used < budget then some (used + 1) else none

theorem debitExact (used budget charged : Nat) :
    nextReservation used budget = some charged ↔ used < budget ∧ charged = used + 1 := by
  unfold nextReservation
  split <;> simp <;> omega

theorem debitBound (used budget charged : Nat)
    (h : nextReservation used budget = some charged) : used < charged ∧ charged ≤ budget := by
  have := (debitExact used budget charged).mp h
  omega

theorem exhaustedIff (used budget : Nat) : nextReservation used budget = none ↔ budget ≤ used := by
  simp [nextReservation]

def queryStart (state : String) (retry : Bool) : Bool :=
  state == "queued" || state == "paused" || (state == "failed" && retry)

theorem explicitRetryOnly (retry : Bool) : queryStart "failed" retry = retry := by
  cases retry <;> decide

theorem unknownStopped (state : String) (retry : Bool)
    (q : state ≠ "queued") (p : state ≠ "paused") (f : state ≠ "failed") :
    queryStart state retry = false := by
  simp [queryStart, q, p, f]

def queryAfterCommit (pending exhausted stop : Bool) : String :=
  if !pending then "succeeded"
  else if exhausted then "budget_exhausted"
  else if stop then "paused" else "running"

theorem doneExact (p e s : Bool) : queryAfterCommit p e s = "succeeded" ↔ p = false := by
  cases p <;> cases e <;> cases s <;> decide

theorem continueExact (p e s : Bool) :
    queryAfterCommit p e s = "running" ↔ p = true ∧ e = false ∧ s = false := by
  cases p <;> cases e <;> cases s <;> decide

#print axioms explicitRetryOnly
#print axioms unknownStopped
#print axioms doneExact
#print axioms continueExact
#print axioms debitExact
#print axioms debitBound
#print axioms exhaustedIff
#print axioms reserveExact
#print axioms exportExact
#print axioms queueExact
#print axioms dispatchExact
#print axioms openBlocksWait
#print axioms probeFailureReopens
#print axioms recovered
#print axioms bounded

def main : IO Unit := do
  for i in [:4] do
    IO.println (queueStep (i.testBit 0) (i.testBit 1))
  for i in [:8] do
    IO.println (dispatchStep (i.testBit 0) (i.testBit 1) (i.testBit 2))
  for n in [:4] do
    for ok in [false, true] do
      IO.println (nextFailures n ok)
  for i in [:16] do
    IO.println (deliveryStep (i.testBit 0) (i.testBit 1) (i.testBit 2) (i.testBit 3))
  for used in [:5] do
    for budget in [:5] do
      match nextReservation used budget with
      | some n => IO.println n
      | none => IO.println "refused"
  for state in ["queued", "paused", "running", "failed", "succeeded", "cancelled", "budget_exhausted", "unknown"] do
    for retry in [false, true] do
      IO.println (queryStart state retry)
  for i in [:8] do
    IO.println (queryAfterCommit (i.testBit 0) (i.testBit 1) (i.testBit 2))
