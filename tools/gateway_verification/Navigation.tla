--------------------------- MODULE Navigation ---------------------------
EXTENDS Naturals
\* Two independently requested metrics share a catalog and a publication epoch.
\* A late window verdict or lane closure must invalidate earlier proposals.
VARIABLES phase, scoped, complete, selectable, enabled, changed, blocked, pending, issued
vars == <<phase, scoped, complete, selectable, enabled, changed, blocked, pending, issued>>
Items == 1..2
Init == /\ phase = "read"
        /\ scoped \in SUBSET Items /\ complete \in SUBSET Items
        /\ selectable \in SUBSET Items /\ enabled \in SUBSET Items
        /\ changed = FALSE /\ blocked = FALSE /\ pending = {} /\ issued = {}
Inputs == <<scoped, complete, selectable, enabled>>
Select == /\ phase = "read" /\ phase' = "classified"
          /\ pending' = scoped \cap complete \cap selectable
          /\ UNCHANGED <<Inputs, changed, blocked, issued>>
Invalidate == /\ phase = "classified" /\ ~changed /\ changed' = TRUE
              /\ UNCHANGED <<phase, Inputs, blocked, pending, issued>>
Close == /\ phase = "classified" /\ ~blocked /\ blocked' = TRUE
         /\ UNCHANGED <<phase, Inputs, changed, pending, issued>>
Publish == /\ phase = "classified" /\ phase' = "final"
           /\ issued' = IF changed \/ blocked THEN {} ELSE pending \cap enabled
           /\ UNCHANGED <<Inputs, changed, blocked, pending>>
Next == Select \/ Invalidate \/ Close \/ Publish \/ (phase = "final" /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Next)
Publishes == <>(phase = "final")
Safety ==
    /\ (phase # "final" => issued = {})
    /\ ((changed \/ blocked) => issued = {})
    /\ \A i \in issued : i \in scoped /\ i \in complete /\ i \in selectable /\ i \in enabled
    /\ ((phase = "final" /\ ~changed /\ ~blocked) =>
          \A i \in Items : (i \in scoped /\ i \in complete /\ i \in selectable /\ i \in enabled) => i \in issued)
=========================================================================
