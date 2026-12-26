"""Replay historical device inputs without bridging missing data or combining reporting sources."""

from collections import defaultdict
from datetime import datetime
from math import fsum, isfinite

PQ = ("00002001", "00002002")


def switch_history(rows, cutoff):
    """Keep per-source last events; event status codes are not a trusted initial state."""
    if cutoff.tzinfo is None:
        raise ValueError("Need explicit time zone")
    streams = defaultdict(list)
    for row in rows:
        if int(row["TIME"]) <= int(cutoff.timestamp() * 1000):
            streams[(row["ID"], row["DATASOURCE_ID"])].append(row)
    output = []
    for (device, source), events in sorted(streams.items()):
        stamp = max(int(r["TIME"]) for r in events)
        last = [r for r in events if int(r["TIME"]) == stamp]
        output.append(
            dict(
                device=device,
                source=source,
                changes=len(events),
                time=datetime.fromtimestamp(stamp / 1000, cutoff.tzinfo).isoformat(),
                last_code=last[0]["STATUS_VALUE"] if len(last) == 1 else None,
                ambiguous=len(last) != 1,
            )
        )
    return output


def signed_pairs(members, by_device, instant):
    """Calculate candidate signed sums from complete raw P/Q pairs, without assigning injections."""
    if instant.tzinfo is None or instant.second or instant.microsecond:
        raise ValueError("Need an exact historical minute")
    hour = int(instant.replace(minute=0).timestamp() * 1000)
    slot = f"V{instant.minute:02}"
    problems = set()
    weights = {}
    for row in members:
        key = str(row["DEV_ID"])
        if key in weights:
            problems.add("duplicate_member")
        if not key or not key.startswith(str(row["OBJ_TYPE"]).zfill(4)):
            problems.add("member_type_mismatch")
        if str(row["SYMBOL"]) not in {"1", "-1"}:
            problems.add("unknown_sign")
        weights[key] = row["SYMBOL"]
    if not members:
        problems.add("no_composition")
    grouped = defaultdict(lambda: defaultdict(list))
    for key in weights:
        for r in by_device.get(key, []):
            source = r["DATASOURCE_ID"]
            if not source or str(r["CREATE_TIME"]) != str(hour) or r["MEAS_TYPE"] not in PQ:
                continue
            grouped[source][key, r["MEAS_TYPE"]].append(r.get(slot))
    sums = []
    if not problems:
        for source, values in sorted(grouped.items()):
            terms = defaultdict(list)
            for key, sign in weights.items():
                for metric in PQ:
                    raw = values[key, metric]
                    if len(raw) != 1 or isinstance(raw[0], bool):
                        continue
                    try:
                        value = float(raw[0])
                    except (ValueError, TypeError):
                        continue
                    if isfinite(value):
                        terms[metric].append(int(sign) * value)
            if all(len(terms[m]) == len(weights) for m in PQ):
                sums.append(dict(source=source, values={m: fsum(terms[m]) for m in PQ}))
        if not sums:
            problems.add("incomplete_or_ambiguous_same_source_pq")
    return dict(time=instant.isoformat(), signed_sums=sums, gaps=sorted(problems), injection_verified=False)


def paired_ends(line, samples, instant):
    """Report coincident raw readings. Direction and losses require a separate sign convention."""
    if len(line["terminals"]) != 2 or {
        "ends_unverified",
        "station_changed",
        "measurement_station_conflict",
    }.intersection(line["gaps"]):
        return []
    ends = {str(t["end"]["ST_ID"]): str(t["end"]["ID"]) for t in line["terminals"]}
    if len(ends) != 2 or len(line["base"]) != 1:
        return []
    ordered = [ends.get(str(line["base"][0][field])) for field in ("START_ST_ID", "END_ST_ID")]
    if not all(key in samples for key in ordered):
        return []
    slot = f"V{instant.minute:02}"
    hour = int(instant.replace(minute=0, second=0, microsecond=0).timestamp() * 1000)
    pairs = defaultdict(lambda: defaultdict(list))
    for key in ordered:
        for r in samples[key]["rows"]:
            if (
                str(r["ACLINEEND_ID"]) != key
                or str(r["CREATE_TIME"]) != str(hour)
                or not r["DATASOURCE_ID"]
                or r["MEAS_TYPE"] not in PQ
            ):
                continue
            pairs[r["DATASOURCE_ID"]][key, r["MEAS_TYPE"]].append(r.get(slot))
    output = []
    for source, values in sorted(pairs.items()):
        if any(len(values[end, m]) != 1 for end in ordered for m in PQ):
            continue
        try:
            if not all(
                not isinstance(values[end, m][0], bool) and isfinite(float(values[end, m][0]))
                for end in ordered
                for m in PQ
            ):
                continue
        except (ValueError, TypeError):
            continue
        output.append(
            dict(
                source=source,
                time=instant.isoformat(),
                line_id=line["atlas"]["id"],
                ends=[dict(id=end, values={m: values[end, m][0] for m in PQ}) for end in ordered],
            )
        )
    return output
