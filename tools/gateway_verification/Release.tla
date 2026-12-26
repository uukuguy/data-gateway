--------------------------- MODULE Release ---------------------------
EXTENDS Naturals
VARIABLES phase, baseOK, clean, applied, binding, processVersion, manifest, verified
vars == <<phase, baseOK, clean, applied, binding, processVersion, manifest, verified>>
Init == /\ phase = "live" /\ baseOK \in BOOLEAN /\ clean \in BOOLEAN
        /\ applied = 0 /\ binding = 0 /\ processVersion = 0
        /\ manifest = 0 /\ verified = FALSE
Stop == /\ phase = "live" /\ baseOK /\ clean
        /\ phase' = "stopped" /\ processVersion' = 2
        /\ UNCHANGED <<baseOK, clean, applied, binding, manifest, verified>>
Rebase == /\ phase = "stopped" /\ phase' = "prepared"
          /\ applied' = 1 /\ binding' = 1
          /\ UNCHANGED <<baseOK, clean, processVersion, manifest, verified>>
Start == /\ phase = "prepared" /\ phase' = "candidate" /\ processVersion' = 1
         /\ UNCHANGED <<baseOK, clean, applied, binding, manifest, verified>>
Verify == /\ phase = "candidate" /\ phase' = "checked" /\ verified' = TRUE
          /\ UNCHANGED <<baseOK, clean, applied, binding, processVersion, manifest>>
Publish == /\ phase = "checked" /\ phase' = "done" /\ manifest' = 1
           /\ UNCHANGED <<baseOK, clean, applied, binding, processVersion, verified>>
Rollback == /\ phase \in {"stopped","prepared","candidate","checked"}
            /\ phase' = "reverted" /\ processVersion' = 0 /\ applied' = 0
            /\ binding' = 0 /\ manifest' = 0 /\ verified' = FALSE
            /\ UNCHANGED <<baseOK, clean>>
Next == Stop \/ Rebase \/ Start \/ Verify \/ Publish \/ Rollback \/ UNCHANGED vars
Safety == /\ (phase # "live" => (baseOK /\ clean))
          /\ (manifest = 1 => verified)
          /\ (processVersion # 2 => (binding = applied /\ applied = processVersion))
          /\ (phase \in {"done","reverted"} => manifest = processVersion)
======================================================================
