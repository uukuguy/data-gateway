"""Read-only national historical data adapter. No live transport fallback."""

import json
import sqlite3
from contextlib import closing
from contextvars import ContextVar
from datetime import datetime
from functools import partial, wraps
from pathlib import Path

from epri_national_dispatch_bus.measurements import NationalMeasurements
from epri_national_dispatch_bus.operations import NationalBus
from epri_national_dispatch_bus.source import BridgeError


def millis(stamp):
    dt = datetime.fromisoformat(stamp)
    if dt.tzinfo is None:
        raise ValueError("需要带时区的时间")
    return int(dt.timestamp() * 1000)


def blocked(*args):
    raise BridgeError("offline_window_not_captured")


original_window = ContextVar("original_window", default=None)
cadence = ContextVar("cadence", default=1)


def database(root):
    db = sqlite3.connect((root / "atlas.sqlite3").as_uri() + "?mode=ro&immutable=1", uri=True)
    db.row_factory = sqlite3.Row
    return closing(db)


def captured(db, method, obj, metric, step, lo, hi):
    rows = db.execute(
        """
        SELECT source,id FROM windows WHERE method=? AND obj=? AND metric=? AND step=?
        AND lo<=? AND hi>=? AND (? - lo) % (step*60000)=0 ORDER BY (lo=? AND hi=?) DESC,id DESC
    """,
        (method, obj, metric, step, lo, hi, lo, lo, hi),
    )
    sources = {}
    for source, index in rows:
        sources.setdefault(source, index)
    return sources


def transport(request, timeout, *, root):
    if not request.get("service", "").startswith("dcloud.bigdata.measure."):
        blocked()
    p = request["params"]
    results = {}
    with database(root) as db:
        for item in p["ids"]:
            obj = item["sgDevId"]
            lo, hi = p["startTime"], p["endTime"]
            index = captured(
                db,
                request["method"],
                obj,
                p["measType"],
                p["timeSpace"],
                *(original_window.get() or (lo, hi)),
            ).get(p["dataSourceId"])
            if index is None:
                blocked()
            rows = db.execute(
                "SELECT stamp,value,quality FROM samples WHERE id=? AND obj=? AND stamp>=? AND stamp<? ORDER BY stamp",
                (index, obj, lo, hi),
            )
            results[obj] = [
                dict(time=t, value=v, isNull={"valid": 1, "invalid": 0}.get(q)) for t, v, q in rows
            ]
    return dict(success=True, body=dict(code=200, result=results))


class OfflineMeasurements(NationalMeasurements):
    def _fetch_page(self, query, job_id, shard, timeout):
        plan, _ = self._plan(job_id)
        token = original_window.set((millis(plan.shards[0].start), millis(plan.shards[-1].end)))
        try:
            return super()._fetch_page(query, job_id, shard, timeout)
        finally:
            original_window.reset(token)

    def discover(self, **kwargs):
        token = cadence.set(kwargs.get("sample_minutes", 1))
        try:
            return super().discover(**kwargs)
        finally:
            cadence.reset(token)

    def replay_candidates(self, method, objects, metrics, start, end):
        result = {}
        with database(self.archive) as db:
            for metric in metrics:
                matches = [
                    captured(db, method, obj, metric, cadence.get(), millis(start), millis(end))
                    for obj in objects
                ]
                sources = set.intersection(*(set(m) for m in matches))
                candidates = []
                for source in sorted(sources):
                    count = sum(
                        db.execute(
                            "SELECT count(*) FROM samples WHERE id=? AND obj=? AND stamp>=? AND stamp<?",
                            (m[source], obj, millis(start), millis(end)),
                        ).fetchone()[0]
                        for m, obj in zip(matches, objects)
                    )
                    candidates.append(
                        dict(
                            method=method,
                            object_ids=objects,
                            metric_id=metric,
                            data_source_id=source,
                            source_fingerprint=self.fingerprint,
                            verification="offline_completed_window",
                            evidence={"samples": count},
                        )
                    )
                result[metric] = dict(
                    candidate_bindings=[c for c in candidates if c["evidence"]["samples"]] or candidates,
                    empty_window_sources=[
                        c["data_source_id"] for c in candidates if not c["evidence"]["samples"]
                    ],
                    source_key_scan_complete=True,
                    requested_window_coverage_verified=False,
                    source_lookup_state="offline_captured" if candidates else "offline_window_not_captured",
                )
        return result

    def prepare(
        self, method, object_ids, metric_id, data_source_id, start_time, end_time, sample_minutes=1, **kw
    ):
        with database(self.archive) as db:
            for obj in object_ids:
                if data_source_id not in captured(
                    db, method, obj, metric_id, sample_minutes, millis(start_time), millis(end_time)
                ):
                    blocked()
        return super().prepare(
            method, object_ids, metric_id, data_source_id, start_time, end_time, sample_minutes, **kw
        )


def request_key(request):
    shape = {
        key: request.get(key) for key in ("table", "columns", "filters", "domain", "group_by", "aggregates")
    }
    for field in ("filters", "group_by", "aggregates"):
        shape[field] = shape[field] or []
    return json.dumps(shape, sort_keys=True, ensure_ascii=False)


def records_db(root):
    return closing(sqlite3.connect((root / "records.sqlite3").as_uri() + "?mode=ro&immutable=1", uri=True))


class ReplayBus(NationalBus):
    def discover(self, **kwargs):
        data = super().discover(**kwargs)
        rows = data.get("business_resolutions") or [data.get("business_resolution")]
        window = data.get("resolved_window") or kwargs
        if not rows[0] or not window.get("start_time") or not window.get("end_time"):
            return data
        if not kwargs.get("object_name") or kwargs.get("preferred_data_source_id"):
            return data
        if not data.get("business_resolutions") and not rows[0].get("metric_owner"):
            return data  # Daily features, weather, topology or a still unresolved name.
        if any(
            not r.get("object")
            or not r.get("metric")
            or not r.get("metric_owner")
            or r["state"] not in {"ready_for_measurement_prepare", "ready_for_binding_lookup"}
            for r in rows
        ):
            data["window_check"] = dict(state="needs_clarification", reasons=[r["state"] for r in rows])
            return data
        start, end = window["start_time"], window["end_time"]
        step = kwargs.get("sample_minutes", 1)
        lo, hi = millis(start), millis(end)
        stride = step * 60000
        expected = len(range(lo, hi, stride))
        checks, choices, descriptors, metric_units = [], [], [], []
        from .unit_conventions import resolve_metric_unit
        with database(self.archive) as db:
            for row in rows:
                obj = row["object"]["id"]
                metric = row["metric"]["MEAS_ID"]
                method = row["metric_owner"]["measurement_method"]
                unit_info = resolve_metric_unit(row.get("metric"), metric_id=metric)
                metric_units.append(unit_info["unit"])
                sources = captured(db, method, obj, metric, step, lo, hi)
                counts, full = {}, set()
                for source, index in sources.items():
                    count, distinct = db.execute(
                        """SELECT count(*), count(DISTINCT stamp) FROM samples WHERE id=? AND obj=? AND stamp>=? AND stamp<?
                        AND (stamp-?) % ?=0 AND quality='valid' AND value IS NOT NULL""",
                        (index, obj, lo, hi, lo, stride),
                    ).fetchone()
                    counts[source] = distinct
                    if count == distinct == expected and expected > 0:
                        full.add(source)
                choices.append(full)
                state = (
                    "complete"
                    if full
                    else "not_captured"
                    if not counts
                    else "incomplete"
                    if any(counts.values())
                    else "no_valid_samples"
                )
                checks.append(
                    dict(
                        goal=row["business_goal"],
                        metric_id=metric,
                        unit=unit_info["unit"],
                        state=state,
                        valid_points=max(counts.values(), default=0),
                        expected_points=expected,
                    )
                )
                descriptors.append(
                    dict(
                        method=method,
                        object_ids=[obj],
                        metric_id=metric,
                        start_time=start,
                        end_time=end,
                        sample_minutes=step,
                    )
                )
        common = set.intersection(*choices)
        state = (
            "complete"
            if len(common) == 1
            else "ambiguous"
            if common
            else "no_common_source"
            if all(choices)
            else "incomplete"
        )
        unique_units = list(dict.fromkeys(metric_units))
        window_unit = unique_units[0] if len(unique_units) == 1 else "mixed"
        data["window_check"] = dict(
            state=state,
            metrics=checks,
            business_quality="unknown",
            unit=window_unit,
            unit_basis="grid_industry_default",
        )
        # A window verdict supersedes every provisional directory action, including
        # nested alternatives. Never let a consumer follow a stale binding pointer.
        for row in rows:
            row["next_actions"] = []
        data["next_actions"] = []
        if len(common) == 1:
            (source,) = common
            data["next_actions"] = [
                dict(
                    tool="prepare_national_measurement_query",
                    arguments=dict(d, data_source_id=source, wait_seconds=15),
                    purpose="同一来源已覆盖原窗口，按原采样间隔取数。",
                )
                for d in dict((d["metric_id"], d) for d in descriptors).values()
            ]
        else:
            data.setdefault("gaps", []).append(dict(
                reason="offline_window_" + state,
                message="保留各项窗口核验结果。共同来源或完整采样未确定，不重复探测、改窗或跨源补齐。",
            ))
        return data

    def background_tick(self, can_access=lambda: True):
        return None

    def query_model_records(
        self, domain, table, columns, filters=None, page_index=1, page_size=20, access_mode="auto"
    ):
        return super().query_model_records(
            domain,
            table,
            columns,
            filters=filters,
            page_index=page_index,
            page_size=page_size,
            access_mode="cache",
        )

    def search_directory(
        self,
        kind,
        query="",
        table=None,
        page_index=1,
        limit=20,
        object_code=None,
        access_mode="auto",
        queries=None,
    ):
        return super().search_directory(
            kind,
            query=query,
            table=table,
            page_index=page_index,
            limit=limit,
            object_code=object_code,
            access_mode="cache",
            queries=queries,
        )

    def prepare_records(self, **kwargs):
        import uuid

        shape = request_key(kwargs)
        with records_db(self.archive) as archive, self.db() as db:
            match = archive.execute("SELECT max(id) FROM requests WHERE shape=?", (shape,)).fetchone()[0]
            if match is None:
                raise BridgeError("offline_query_not_captured")
            job = uuid.uuid4().hex
            plan = json.loads(shape)
            plan.update(
                source_fingerprint=self.fingerprint,
                aggregate=bool(plan["aggregates"]),
                request=kwargs,
                mode="offline_replay",
                page_size=kwargs.get("page_size", 200),
            )
            values = archive.execute("SELECT payload FROM facts WHERE id=? ORDER BY rowid", (match,))
            db.executemany(
                "INSERT INTO records(job,identity,payload) VALUES(?,?,?)",
                ((job, str(i), p) for i, (p,) in enumerate(values)),
            )
            count = db.execute("SELECT count(*) FROM records WHERE job=?", (job,)).fetchone()[0]
            db.execute(
                "INSERT INTO jobs(id,plan,state,page,attempts,expected) VALUES(?,?,'succeeded',2,0,?)",
                (job, json.dumps(plan), count),
            )
        return self.status(job)


def create_bus(tmp, root):
    root = Path(root).resolve(strict=True)
    with database(root) as db:
        defaults, digest = db.execute("SELECT * FROM manifest").fetchone()
        anchor = db.execute("SELECT max(updated) FROM targets").fetchone()[0]
    bus = ReplayBus(dict(state_path=tmp, source_fingerprint=digest), call=partial(transport, root=root))
    bus.archive = root
    catalog = bus.directory_catalog()
    catalog.db = partial(database, root)
    catalog.clock = lambda: anchor
    # Immutable snapshot. Never expire into an attempted live lookup.
    catalog.interval = lambda key: 10**10
    catalog.allow_empty_index = True
    bus._measurement_service = OfflineMeasurements(
        bus.call,
        bus.root / "measurements",
        digest,
        metric_defaults=json.loads(defaults),
        directory_catalog=bus.directory_catalog,
        call_history=lambda j, n: bus.bus_call_history("measurement", j, n),
    )
    bus._measurement_service.archive = root
    return bus


def offline(fn):
    @wraps(fn)
    async def invoke(**kwargs):
        if kwargs.get("access_mode") == "source":
            raise ValueError("离线测试禁止访问实时来源")
        packet = await fn(**kwargs)
        provenance = packet["provenance"]
        provenance.update(
            data_environment="private_offline_replay",
            source_accessed=False,
            source_access_attempted=False,
            replay_requests=provenance.get("source_requests", 0),
            source_requests=0,
            source_request_scope="全部调用仅回放本地历史数据",
        )
        data = packet.get("data") or {}
        if "environment" in data:
            data["environment"] = "private_offline_replay"
        return packet

    return invoke
