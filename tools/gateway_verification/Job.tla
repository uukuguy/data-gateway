------------------------------ MODULE Job ------------------------------
EXTENDS Naturals
VARIABLES phase, charged, sent, cursor, pages, cancelled, frozen, unknown
vars == <<phase, charged, sent, cursor, pages, cancelled, frozen, unknown>>
Init == /\ phase = "idle" /\ charged = 0 /\ sent = 0 /\ cursor = 0
        /\ pages = {} /\ cancelled = FALSE /\ frozen = <<0,0,0>> /\ unknown = FALSE
Reserve == /\ phase = "idle" /\ ~cancelled /\ charged < 3 /\ cursor < 2
           /\ phase' = "reserved" /\ charged' = charged + 1
           /\ UNCHANGED <<sent,cursor,pages,cancelled,frozen,unknown>>
Dispatch == /\ phase = "reserved" /\ ~cancelled
            /\ phase' = "sent" /\ sent' = sent + 1
            /\ UNCHANGED <<charged,cursor,pages,cancelled,frozen,unknown>>
Commit == /\ phase = "sent" /\ ~cancelled
          /\ cursor' = cursor + 1 /\ pages' = pages \cup {cursor+1}
          /\ phase' = "idle"
          /\ UNCHANGED <<charged,sent,cancelled,frozen,unknown>>
Interrupt == /\ phase \in {"reserved","sent"} /\ ~cancelled
             /\ unknown' = (phase = "sent")
             /\ phase' = IF unknown' THEN "failed" ELSE "idle"
             /\ UNCHANGED <<charged,sent,cursor,pages,cancelled,frozen>>
ExplicitRetry == /\ phase = "failed" /\ ~cancelled
                 /\ phase' = "idle" /\ unknown' = FALSE
                 /\ UNCHANGED <<charged,sent,cursor,pages,cancelled,frozen>>
Cancel == /\ ~cancelled /\ cursor < 2
          /\ cancelled' = TRUE /\ frozen' = <<charged,sent,cursor>>
          /\ UNCHANGED <<phase,charged,sent,cursor,pages,unknown>>
Worker == Reserve \/ Dispatch \/ Commit \/ Interrupt
Next == Worker \/ ExplicitRetry \/ Cancel \/ UNCHANGED vars
Spec == Init /\ [][Next]_vars /\ WF_vars(Worker)
\* A continuing worker may interrupt every request. Each reservation is
\* charged, so even explicit retries cannot keep the task active forever.
Stopped == cancelled \/ phase = "failed" \/ (phase = "idle" /\ (charged = 3 \/ cursor = 2))
Settles == <>[]Stopped
Safety == /\ cursor <= sent /\ sent <= charged /\ charged <= 3
          /\ cursor <= 2 /\ pages = 1..cursor
          /\ (cancelled => frozen = <<charged,sent,cursor>>)
          /\ (unknown => phase = "failed")
=========================================================================
