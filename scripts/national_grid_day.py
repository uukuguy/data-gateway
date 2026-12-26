"""Capture a Beijing calendar day of real grid observations, without filling gaps."""

import argparse
import asyncio
from datetime import date, datetime, timedelta
import json

from .national_case_evidence import ROOT, query, scopes, setup
from .national_case_snapshot import SOURCE, INDICATORS, ZONE


async def capture(day):
    if day >= datetime.now(ZONE).date():
        raise ValueError("Choose a completed historical day")
    ids = sorted(i["grid_id"] for i, _ in scopes())
    async with setup() as session:
        table = "SG_CON_PWRGRID_H1_MEA_" + str(day.year)
        filters = [
            dict(field="ID", op="in", value=ids),
            dict(field="CREATE_TIME", op="gte", value=f"{day} 00:00:00"),
            dict(field="CREATE_TIME", op="lt", value=f"{day + timedelta(days=1)} 00:00:00"),
            dict(field="MEAS_TYPE", op="in", value=list(INDICATORS)),
            dict(field="DATASOURCE_ID", op="eq", value=SOURCE),
        ]
        doc = await query(
            session,
            table,
            ["ID", "DATASOURCE_ID", "MEAS_TYPE", "CREATE_TIME"] + [f"V{i:02}" for i in range(60)],
            filters,
        )
        if any(r["ID"] not in ids for r in doc["rows"]):
            raise ValueError("Grid mismatch")
        folder = ROOT / "days"
        folder.mkdir(exist_ok=True)
        path = folder / (day.isoformat() + ".json")
        path.with_suffix(".tmp").write_text(json.dumps(doc, ensure_ascii=False, allow_nan=False))
        path.with_suffix(".tmp").replace(path)
        print(day, len(doc["rows"]), len(ids) * 72)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("day", type=date.fromisoformat)
    asyncio.run(capture(parser.parse_args().day))
