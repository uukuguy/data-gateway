-------------------------- MODULE Publication --------------------------
EXTENDS Naturals
VARIABLES phase, journal, active, contract, runtime, owner, stale, violation
vars == <<phase, journal, active, contract, runtime, owner, stale, violation>>
Init == /\ phase = "ready" /\ journal = FALSE /\ active = 0 /\ contract = 0
        /\ runtime = 0 /\ owner = TRUE /\ stale \in BOOLEAN /\ violation = FALSE
Begin == /\ phase = "ready" /\ ~stale
         /\ phase' = "prepared" /\ journal' = TRUE /\ violation' = stale
         /\ UNCHANGED <<active, contract, runtime, owner, stale>>
WriteContract == /\ phase = "prepared" /\ phase' = "contract" /\ contract' = 1
                 /\ UNCHANGED <<journal, active, runtime, owner, stale, violation>>
WriteActive == /\ phase = "contract" /\ phase' = "both" /\ active' = 1
               /\ UNCHANGED <<journal, contract, runtime, owner, stale, violation>>
Commit == /\ phase = "both" /\ phase' = "committed" /\ journal' = FALSE
          /\ UNCHANGED <<active, contract, runtime, owner, stale, violation>>
Install == /\ phase = "committed" /\ runtime' = active /\ phase' = "done"
           /\ UNCHANGED <<journal, active, contract, owner, stale, violation>>
Crash == /\ phase \in {"prepared","contract","both","committed","restore","restored"}
         /\ phase' = "restart" /\ owner' \in BOOLEAN
         /\ UNCHANGED <<journal, active, contract, runtime, stale, violation>>
Recover == /\ phase = "restart" /\ journal /\ owner
           /\ phase' = "restore" /\ active' = 0 /\ violation' = ~owner
           /\ UNCHANGED <<journal, contract, runtime, owner, stale>>
RestoreStamp == /\ phase = "restore" /\ phase' = "restored" /\ contract' = 0
                /\ UNCHANGED <<journal, active, runtime, owner, stale, violation>>
Clear == /\ phase = "restored" /\ phase' = "restart" /\ journal' = FALSE
         /\ UNCHANGED <<active, contract, runtime, owner, stale, violation>>
Reload == /\ phase = "restart" /\ ~journal /\ owner
          /\ phase' = "done" /\ runtime' = active
          /\ UNCHANGED <<journal, active, contract, owner, stale, violation>>
Next == Begin \/ WriteContract \/ WriteActive \/ Commit \/ Install \/ Crash
        \/ Recover \/ RestoreStamp \/ Clear \/ Reload \/ UNCHANGED vars
Safety == /\ ~violation /\ (~journal => active = contract)
          /\ (phase = "done" => (~journal /\ owner /\ runtime = active))
=========================================================================
