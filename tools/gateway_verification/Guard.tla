----------------------------- MODULE Guard -----------------------------
EXTENDS Naturals, FiniteSets
VARIABLES pending, active, failures, cool, delay, bad
vars == <<pending, active, failures, cool, delay, bad>>
Ids == 1..4
Init == /\ pending = {} /\ active = 0 /\ failures = 0
        /\ cool = 0 /\ delay = 0 /\ bad = FALSE
Queue(i) == /\ i \notin pending /\ Cardinality(pending) < 3
            /\ pending' = pending \cup {i}
            /\ bad' = (i \in pending)
            /\ UNCHANGED <<active, failures, cool, delay>>
Drop(i) == /\ i \in pending /\ i # active
           /\ pending' = pending \ {i}
           /\ UNCHANGED <<active, failures, cool, delay, bad>>
Start(i) == /\ i \in pending /\ active = 0 /\ cool = 0 /\ delay = 0
            /\ active' = i /\ delay' = 1
            /\ bad' = (active # 0 \/ cool > 0 \/ delay > 0)
            /\ UNCHANGED <<pending, failures, cool>>
Finish(ok) == /\ active # 0 /\ active' = 0
              /\ pending' = pending \ {active}
              /\ failures' = IF ok THEN 0 ELSE IF failures < 3 THEN failures + 1 ELSE 3
              /\ cool' = IF failures' = 3 THEN 2 ELSE 0
              /\ delay' = IF ok THEN delay ELSE 1
              /\ UNCHANGED bad
Tick == /\ cool' = IF cool > 0 THEN cool - 1 ELSE 0
        /\ delay' = IF delay > 0 THEN delay - 1 ELSE 0
        /\ UNCHANGED <<pending, active, failures, bad>>
Next == Tick \/ (\E i \in Ids : Queue(i) \/ Drop(i) \/ Start(i))
             \/ (\E ok \in BOOLEAN : Finish(ok))
Spec == Init /\ [][Next]_vars
             /\ WF_vars(\E ok \in BOOLEAN : Finish(ok))
             /\ \A i \in Ids : WF_vars(Drop(i))
Settled == \A i \in Ids : (i \in pending) ~> (i \notin pending)
Safety == /\ ~bad /\ Cardinality(pending) <= 3
          /\ (active # 0 => active \in pending)
          /\ (cool > 0 => active = 0)
=============================================================================
