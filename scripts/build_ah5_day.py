"""Compile five AH5 snapshots strictly from the local cache."""

from copy import deepcopy
import csv
from datetime import datetime
import json
import os
from statistics import mean
import zipfile
from .ah5_points import requests, checked, OUT, REF, TARGETS, save
from epri_national_dispatch_bus.ah4 import solve
from epri_national_dispatch_bus.grid_case import digest


def snapshot(base, time):
    r = deepcopy(base)
    data = {}
    evidence = {}
    for path, q in requests(base, time):
        doc = json.loads(path.read_text())
        data.update(checked(doc, q, datetime.fromisoformat(time)))
        evidence[path.name] = dict(sha256=digest(doc), gaps=doc["gaps"], job=doc["job"])
    r.update(time=time, evidence=dict(atlas=base["evidence"]["atlas"], files=evidence))

    def pq(k):
        return [data[k, "00002001"], data[k, "00002002"]]

    for station in r["stations"].values():
        station["bars"] = {k: data[k, "00002202"] for k in station["bars"]}
        if min(station["bars"].values()) <= 0:
            raise ValueError("Invalid bus voltage")
        station["kv"] = mean(station["bars"].values())
    for line in r["lines"]:
        line["observed"] = [pq(k) for k in line["ends"]]
    for port in r["boundary"]:
        port["p"], port["q"] = pq(port["id"])
    return r


def run():
    import pandapower as pp

    os.umask(0o077)
    folder = OUT / "SGAI-AH5"
    lib = json.loads((folder / "ah5.json").read_text())
    if (
        digest(lib)
        != "d78c3b7a04a3a0b9b7c7afad250e2e8fd07cfcdcf0bbbcd500fa32fd142588e8"
        or pp.__version__ != lib["engine"]
    ):
        raise ValueError("Rebuild the pinned AH5 baseline first")
    base = lib["items"][0]["record"]
    compile_day(folder, lib, base, "SGAI-AH5")


def compile_day(folder, lib, base, code):
    import pandapower as pp

    archive = code.split("-")[1].lower() + "-day.json"
    lib["items"] = []
    targets = json.loads((OUT / "anhui-scale/v2-plan.json").read_text())["targets"]
    if sorted(p["time"] for p in targets) != sorted(
        [REF] + [f"2026-12-18T{x}:00+08:00" for x in TARGETS]
    ):
        raise ValueError("Wrong day")
    files = []
    rows = []
    for target in targets:
        t = target["time"]
        r = base if t == REF else snapshot(base, t)
        net, review = solve(r)
        review["reference_flow"] = [
            dict(
                id=x["id"],
                p_from_mw=y.p_from_mw,
                q_from_mvar=y.q_from_mvar,
                p_to_mw=y.p_to_mw,
                q_to_mvar=y.q_to_mvar,
            )
            for x, y in zip(r["lines"], net.res_line.itertuples(), strict=True)
        ]
        item = dict(record=r, case_id=digest(r), review=review, target=target)
        lib["items"].append(item)
        name = code + "-" + t[11:16].replace(":", "") + ".json"
        pp.to_json(net, str(folder / name))
        files.append(name)
        row = dict(
            **target,
            model=name,
            loss_mw=float(net.res_line.pl_mw.sum()),
            min_vm_pu=float(net.res_bus.vm_pu.min()),
            max_vm_pu=float(net.res_bus.vm_pu.max()),
            max_delta_kv=max(abs(x) for x in review["delta_kv"].values()),
            **{
                k: review[k]
                for k in ("slack_mw", "slack_mvar", "max_p_mw", "max_q_mvar")
            },
        )
        rows.append(row)
        print(
            t,
            *[
                round(row[k], 2)
                for k in (
                    "loss_mw",
                    "slack_mw",
                    "max_p_mw",
                    "max_q_mvar",
                    "max_delta_kv",
                )
            ],
        )
    save(folder / archive, lib)
    with (folder / "comparison.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    if code == "SGAI-AH13":
        files.append("line-comparison.csv")
        with (folder / files[-1]).open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(
                [
                    "time",
                    "line_id",
                    "name",
                    "end",
                    "terminal_id",
                    "p_mw",
                    "q_mvar",
                    "observed_p_mw",
                    "observed_q_mvar",
                    "delta_p_mw",
                    "delta_q_mvar",
                ]
            )
            for item in lib["items"]:
                record = item["record"]
                ends = {e["id"]: e for e in item["review"]["ends"]}
                for line in record["lines"]:
                    for side, k, (p, q) in zip(
                        ("from", "to"), line["ends"], line["observed"], strict=True
                    ):
                        e = ends[k]
                        writer.writerow(
                            [
                                record["time"],
                                line["id"],
                                line["name"],
                                side,
                                k,
                                e["p"],
                                e["q"],
                                p,
                                q,
                                e["delta_p"],
                                e["delta_q"],
                            ]
                        )
    with zipfile.ZipFile(folder / f"{code}-v2.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for name in files + ["comparison.csv", archive]:
            z.write(folder / name, name)
        z.write(f"docs/integration/{code}.md", "README.md")
    print(digest(lib))


if __name__ == "__main__":
    run()
