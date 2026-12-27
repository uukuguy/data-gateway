"""Audit each exported theorem, and verify specific wrong implementations fail."""
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

THEOREMS = {
    "Series": {"wholeExact", "estimateExact", "additiveExact", "exclusiveAmounts"},
    "Claims": {"completeOnly", "topRequiresGrid", "integralRequiresSinglePowerDay",
               "candidateRequiresPair", "independentSectionPeak"},
    "Station": {"replayWithoutOperating", "operatingRequiresEvidence", "overloadRequiresRating"},
    "Navigation": {"scopedDefaultExact", "snapshotAdmitted", "snapshotPinChanged",
                   "conflictNeverAdmitted", "strictNeedsExplicitMatch", "positiveEvidence", "prepareIff", "lookupIff",
                   "protectedAlwaysStops", "readyIff", "noChoiceByRank", "noPromotion", "emptyStops"},
    "Admission": {"queueExact", "dispatchExact", "openBlocksWait", "probeFailureReopens", "recovered", "bounded",
                  "reserveExact", "exportExact", "debitExact", "debitBound", "exhaustedIff",
                  "explicitRetryOnly", "unknownStopped", "doneExact", "continueExact"},
}
MUTATIONS = {
    "Series": [
        ("wholeExact", "confirmed && covered && aligned", "covered && aligned"),
        ("wholeExact", "confirmed && covered && aligned", "confirmed && aligned"),
        ("wholeExact", "confirmed && covered && aligned", "confirmed && covered"),
        ("estimateExact", "known && power", "power"),
        ("additiveExact", "known && energy", "energy"),
        ("estimateExact", "power && !energy", "power"),
        ("additiveExact", "energy && !power", "energy"),
    ],
    "Claims": [
        ("completeOnly", "finished && exact && valid", "finished && valid"),
        ("candidateRequiresPair", "valueOk && timeOk", "valueOk"),
    ],
    "Station": [
        ("operatingRequiresEvidence", "declared && injection", "declared"),
        ("overloadRequiresRating", "injection && thermal", "injection && true"),
    ],
    "Navigation": [
        ("scopedDefaultExact", "!active && unique", "unique"),
        ("scopedDefaultExact", "!active && unique", "!active"),
        ("scopedDefaultExact", "exactName && matching", "matching"),
        ("scopedDefaultExact", "exactName && matching", "exactName"),
        ("snapshotAdmitted", "!unique || !valid", "!unique"),
        ("snapshotAdmitted", "!unique || !valid", "!valid"),
        ("snapshotPinChanged", "pinned && !matchesPin", "!matchesPin"),
        ("snapshotPinChanged", "pinned && !matchesPin", "pinned"),
        ("strictNeedsExplicitMatch", "then !strict else same", "then true else same"),
        ("conflictNeverAdmitted", "then !strict else same", "then !strict else true"),
        ("positiveEvidence", "unique && verified", "unique"),
        ("positiveEvidence", "fresh && stable", "fresh"),
        ("positiveEvidence", "compatible && confirmed", "confirmed"),
        ("prepareIff", "if !complete then", "if false then"),
        ("lookupIff", "else if choice then \"needs_data_source_selection\"", "else if false then \"needs_data_source_selection\""),
        ("protectedAlwaysStops", "if blocked then", "if false then"),
        ("readyIff", "choice || partialResult", "choice"),
        ("noPromotion", "filtered || review || choice", "review || choice"),
        ("emptyStops", "if !remaining then", "if false then"),
    ],
    "Admission": [
        ("queueExact", "if duplicate then", "if false then"),
        ("queueExact", "if full then", "if false then"),
        ("openBlocksWait", "if cooling then", "if false then"),
        ("dispatchExact", "if expired then", "if false then"),
        ("dispatchExact", "if waiting then", "if false then"),
        ("probeFailureReopens", "min (failures + 1) 3", "(failures + 1)"),
        ("recovered", "if ok then 0", "if ok then 1"),
        ("reserveExact", "else if remaining then", "else if true then"),
        ("reserveExact", "else if !resumable then", "else if false then"),
        ("exportExact", "if cancelled then", "if false then"),
        ("debitExact", "then some (used + 1)", "then some used"),
        ("exhaustedIff", "if used < budget", "if used <= budget"),
        ("explicitRetryOnly", 'state == "failed" && retry', 'state == "failed"'),
        ("unknownStopped", 'state == "queued" || state', 'true || state'),
        ("doneExact", "if !pending then", "if !pending || exhausted then"),
        ("continueExact", "else if exhausted then", "else if false then"),
        ("continueExact", "else if stop then", "else if false then"),
    ],
}


def audit(lean, name):
    path = Path(__file__).with_name(name + ".lean")
    source = path.read_text()
    if re.search(r"\b(sorry|admit|axiom|unsafe|native_decide|implemented_by)\b", source):
        raise ValueError(f"Proof escape in {name}")
    rows = subprocess.check_output([lean, "--run", path], text=True, timeout=90).splitlines()
    missing = THEOREMS[name].copy()
    while missing:
        result = rows.pop(0)
        match = re.fullmatch(r"'(\w+)' (?:depends on axioms: \[([^]]+)\]|does not depend on any axioms)", result)
        if not match or match[1] not in missing:
            raise RuntimeError(f"Expected {name} proof audit, got {result}")
        axioms = set(match[2].split(", ") if match[2] else ())
        if axioms - {"propext", "Classical.choice", "Quot.sound"}:
            raise RuntimeError(f"Unexpected proof dependency: {result}")
        missing.remove(match[1])
    with TemporaryDirectory() as temp:
        mutated = Path(temp) / "Fault.lean"
        for theorem, old, wrong in MUTATIONS[name]:
            if source.count(old) != 1:
                raise RuntimeError(f"Expected one mutation site for {name}.{theorem}")
            mutated.write_text(source.replace(old, wrong))
            run = subprocess.run([lean, mutated], text=True, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, timeout=45)
            if run.returncode == 0 or not re.search(rf"'{theorem}' .*sorryAx", run.stdout):
                raise RuntimeError(f"Mutation must fail at {name}.{theorem}: {run.stdout[:1600]}")
    print(f"{name}: verified {len(THEOREMS[name])} theorems and rejected {len(MUTATIONS[name])} mutations.")
    return rows
