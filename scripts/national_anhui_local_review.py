"""Verify target-hour same-source coverage, retaining missing and duplicate rows."""

from collections import defaultdict, Counter
import os
from datetime import datetime
from .national_anhui_local import BASE, ST, ENDS, LINE, PARAM, TOPO
from .national_anhui_compare import read, valid
from .national_week_capture import OUT, save, SOURCE, ZONE
from .national_week_devices import records


def run():
    os.umask(0o077)
    ends = {r["ID"]: r for r in records(BASE / ENDS)}
    params = {r["ID"]: r for r in records(BASE / PARAM)}
    links = defaultdict(list)
    for r in records(BASE / TOPO):
        links[r["ID"]].append(r)
    source = "0021340000"
    group = defaultdict(list)
    seen = set()
    paths = []
    for path in sorted(
        (OUT / "devices/2026-12-18/SG_DEV_ACLINE").glob("12-900[012]-*.json.gz")
    ):
        d = read(path)
        if d["source"] != SOURCE or not d["job_id"]:
            raise ValueError("source")
        paths.append(str(path.relative_to(OUT)))
        seen.update(d["filters"][0]["value"])
        for r in d["rows"]:
            if int(r["CREATE_TIME"]) != int(
                datetime(2026, 12, 18, 12, tzinfo=ZONE).timestamp() * 1000
            ):
                raise ValueError("wrong hour")
            if r["DATASOURCE_ID"] == source:
                group[r["ACLINEEND_ID"], r["MEAS_TYPE"]].append(r)
    if seen != set(ends) or len(paths) != 3:
        raise ValueError("terminals")

    def ok(k, m):
        rows = group[k, m]
        return len(rows) == 1 and valid(rows[0]["V38"])

    lines = []
    for r in records(BASE / LINE):
        if r["VOLTAGE_TYPE"] != 1003 or r["RUNNING_STATE"] != 1003:
            continue
        keys = [k for k, v in ends.items() if v["LINE_ID"] == r["ID"]]
        if len(keys) != 2:
            raise ValueError("endpoints")
        local = [k for k in keys if ends[k]["ST_ID"] in ST]
        p = params.get(r["ID"], {})
        lines.append(
            dict(
                name=r["NAME"],
                id=r["ID"],
                internal=len(local) == 2,
                local=local,
                ends=keys,
                rx_b=all(valid(p.get(k)) and float(p[k]) > 0 for k in ["R", "X", "B"]),
                local_pq=all(ok(k, m) for k in local for m in ["00002001", "00002002"]),
                both_pqi=all(
                    ok(k, m) for k in keys for m in ["00002001", "00002002", "00002401"]
                ),
                topology=all(
                    len(links[k]) == 1
                    and any(
                        str(links[k][0][f] or "").strip("0")
                        for f in ["FIRST_NODE_ID", "SECOND_NODE_ID"]
                    )
                    for k in local
                ),
            )
        )
    print(
        Counter(
            (r["internal"], r["rx_b"], r["local_pq"], r["both_pqi"], r["topology"])
            for r in lines
        )
    )
    print([r["name"] for r in lines if not r["local_pq"]])
    save(
        BASE / "coverage.json",
        dict(
            source=source, stamp="2026-12-18T12:38:00+08:00", paths=paths, lines=lines
        ),
    )


if __name__ == "__main__":
    run()
