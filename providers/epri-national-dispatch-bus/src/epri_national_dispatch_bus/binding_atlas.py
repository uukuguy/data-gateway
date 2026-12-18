"""Locally observed source bindings, partitioned by source fingerprint."""

import sqlite3
import threading
import time
from contextlib import nullcontext
from datetime import datetime, timezone


# A pilot routing policy. Age is measured from RPC verification, never the business date.
BINDING_MAX_AGE_SECONDS = 7 * 86400


def verification_age(stamp, now):
    try:
        if isinstance(stamp, str):
            value = datetime.fromisoformat(stamp)
            if value.utcoffset() is None:
                return None
            stamp = value.timestamp()
        if type(stamp) not in (int, float) or not 0 < stamp <= now:
            return None
        return int(now - stamp)
    except (OverflowError, OSError, ValueError):
        return None


def fresh_verification(stamp, now):
    age = verification_age(stamp, now)
    return age is not None and age < BINDING_MAX_AGE_SECONDS


def catalog_cutoff(changes, table, oid, mid):
    return max(changes.get(("dictionary:metrics", mid), 0),
               changes.get(("model:" + table, oid), 0),
               changes.get(("dictionary:tables", table), 0))


def after_change(stamp, cutoff):
    if not cutoff:
        return True
    if not isinstance(stamp, str):
        return isinstance(stamp, (int, float)) and stamp > cutoff
    try:
        value = datetime.fromisoformat(stamp)
        return value.utcoffset() is not None and value.timestamp() > cutoff
    except (ValueError, OverflowError, OSError):
        return False


class BindingAtlas:
    def __init__(self, path):
        self.path = str(path)
        self._backfill = None
        self._backfill_complete = False
        self._backfill_lock = threading.Lock()
        with sqlite3.connect(self.path) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS observed_metric_atlas (
                source_fingerprint TEXT NOT NULL, method TEXT NOT NULL,
                object_id TEXT NOT NULL, metric_id TEXT NOT NULL, data_source_id TEXT NOT NULL,
                status TEXT NOT NULL, usage_count INTEGER NOT NULL DEFAULT 0,
                last_used_at TEXT, last_point_count INTEGER, last_expected_count INTEGER,
                last_window_start TEXT, last_window_end TEXT, last_verified_at TEXT,
                evidence_origin TEXT, PRIMARY KEY(source_fingerprint,method,object_id,metric_id,data_source_id))""")

            db.execute(
                "CREATE TABLE IF NOT EXISTS atlas_recorded_bindings (source_fingerprint TEXT NOT NULL, job_id TEXT NOT NULL, object_id TEXT NOT NULL, PRIMARY KEY(source_fingerprint, job_id, object_id))"
            )

            db.execute("""CREATE TABLE IF NOT EXISTS observed_hourly_atlas (
                source_fingerprint TEXT NOT NULL, partition_name TEXT NOT NULL,
                object_id TEXT NOT NULL, metric_id TEXT NOT NULL,
                data_source_id TEXT NOT NULL, grid_id TEXT NOT NULL,
                checks INTEGER NOT NULL, nonempty_checks INTEGER NOT NULL,
                last_verified_at TEXT NOT NULL, window_start TEXT NOT NULL, window_end TEXT NOT NULL,
                observed_hours INTEGER NOT NULL, numeric_slots INTEGER NOT NULL,
                PRIMARY KEY(source_fingerprint,partition_name,object_id,metric_id,data_source_id,grid_id))""")

            db.execute("""CREATE TABLE IF NOT EXISTS observed_market_atlas (
                source_fingerprint TEXT NOT NULL, partition_name TEXT NOT NULL, object_id TEXT NOT NULL,
                metric_id TEXT NOT NULL, option_id TEXT NOT NULL, trading_day TEXT NOT NULL,
                numeric_slots INTEGER NOT NULL, checks INTEGER NOT NULL, last_verified_at TEXT NOT NULL,
                PRIMARY KEY(source_fingerprint,partition_name,object_id,metric_id,option_id))""")

    def observe_market(self, fingerprint, table, oid, metric, day, bindings):
        """Record the latest raw observation per annotated market option, never an RPC preference."""
        verified = datetime.now(timezone.utc).isoformat()
        with sqlite3.connect(self.path) as db:
            for binding in bindings:
                count, = db.execute("""
                    INSERT INTO observed_market_atlas VALUES (?,?,?,?,?,?,?,1,?)
                    ON CONFLICT(source_fingerprint,partition_name,object_id,metric_id,option_id)
                    DO UPDATE SET checks=checks+1, trading_day=excluded.trading_day,
                        numeric_slots=excluded.numeric_slots, last_verified_at=excluded.last_verified_at
                    RETURNING checks""", (fingerprint, table, oid, metric, binding["option_id"],
                                          day, binding["numeric_slots"], verified)).fetchone()
                binding.update(observation_count=count, last_verified_at=verified)

    def observe_hourly(self, fingerprint, table, oid, metric, start, end, bindings):
        """Keep raw slot observations separate from RPC point counts and user choices."""
        verified = datetime.now(timezone.utc).isoformat()
        with sqlite3.connect(self.path) as db:
            for binding in bindings:
                key = (fingerprint, table, oid, metric, binding["data_source_id"], binding["grid_id"] or "")
                slots = binding["numeric_slots"]
                counts = db.execute("""
                    INSERT INTO observed_hourly_atlas VALUES (?,?,?,?,?,?,1,?,?,?,?,?,?)
                    ON CONFLICT(source_fingerprint,partition_name,object_id,metric_id,data_source_id,grid_id)
                    DO UPDATE SET checks=checks+1, nonempty_checks=nonempty_checks+excluded.nonempty_checks,
                        last_verified_at=excluded.last_verified_at, window_start=excluded.window_start,
                        window_end=excluded.window_end, observed_hours=excluded.observed_hours,
                        numeric_slots=excluded.numeric_slots
                    RETURNING checks, nonempty_checks""",
                    (*key, int(slots > 0), verified, start, end, binding["observed_hours"], slots)
                ).fetchone()
                binding.update(observation_count=counts[0], nonempty_observation_count=counts[1],
                               last_verified_at=verified)

    def record_observation(
        self,
        source_fingerprint,
        method,
        object_id,
        metric_id,
        data_source_id,
        *,
        status,
        point_count=None,
        expected_count=None,
        window_start=None,
        window_end=None,
        evidence_origin="measurement_job",
        verified_at=None,
        _db=None,
    ):
        if status not in {
            "verified_non_empty",
            "verified_empty",
            "history_key_candidate",
        }:
            raise ValueError("Invalid observation status")
        if not all((source_fingerprint, method, object_id, metric_id, data_source_id)):
            raise ValueError("Complete binding identity required")
        now = datetime.now(timezone.utc).isoformat()
        if verified_at is not None:
            if verification_age(verified_at, time.time()) is None:
                raise ValueError("Expected a valid past verification timestamp")
            now = datetime.fromisoformat(verified_at).astimezone(timezone.utc).isoformat()
        with nullcontext(_db) if _db is not None else sqlite3.connect(self.path) as db:
            if status == "history_key_candidate":
                # A record key is weaker evidence than a completed RPC.
                db.execute(
                    """INSERT OR IGNORE INTO observed_metric_atlas
                       (source_fingerprint,method,object_id,metric_id,data_source_id,status,
                        last_window_start,last_window_end,evidence_origin) VALUES(?,?,?,?,?,?,?,?,?)""",
                    (
                        source_fingerprint,
                        method,
                        object_id,
                        metric_id,
                        data_source_id,
                        status,
                        window_start,
                        window_end,
                        evidence_origin,
                    ),
                )
                return
            # A malformed or future legacy timestamp must not block a new valid RPC.
            checked_at = time.time()
            db.create_function("valid_stamp", 1, lambda stamp: verification_age(stamp, checked_at) is not None)
            changed = db.execute(
                """INSERT INTO observed_metric_atlas VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(source_fingerprint,method,object_id,metric_id,data_source_id) DO UPDATE SET
                usage_count=observed_metric_atlas.usage_count+1,
                status=excluded.status, last_used_at=excluded.last_used_at,
                last_point_count=excluded.last_point_count, last_expected_count=excluded.last_expected_count,
                last_window_start=excluded.last_window_start, last_window_end=excluded.last_window_end,
                last_verified_at=excluded.last_verified_at, evidence_origin=excluded.evidence_origin
                WHERE NOT valid_stamp(observed_metric_atlas.last_verified_at) OR
                      observed_metric_atlas.last_verified_at <= excluded.last_verified_at""",
                (
                    source_fingerprint,
                    method,
                    object_id,
                    metric_id,
                    data_source_id,
                    status,
                    1,
                    now,
                    point_count,
                    expected_count,
                    window_start,
                    window_end,
                    now,
                    evidence_origin,
                ),
            )

            if not changed.rowcount:
                db.execute(
                    """UPDATE observed_metric_atlas SET usage_count=usage_count+1
                           WHERE source_fingerprint=? AND method=? AND object_id=? AND metric_id=? AND data_source_id=?""",
                    (source_fingerprint, method, object_id, metric_id, data_source_id),
                )

    def record_job_once(self, job_id, *identity, **observation):
        with sqlite3.connect(self.path) as db:
            inserted = db.execute(
                "INSERT OR IGNORE INTO atlas_recorded_bindings VALUES (?,?,?)",
                (identity[0], job_id, identity[2]),
            ).rowcount
            if not inserted:
                return False
            self.record_observation(*identity, **observation, _db=db)
        return True

    def backfill_from_existing_jobs(self, measurements):
        """Import successful local jobs without making source calls."""
        with sqlite3.connect(self.path) as db:
            jobs = [
                row[0]
                for row in db.execute(
                    """SELECT j.id FROM jobs j WHERE j.state='succeeded'
                    AND (SELECT count(*) FROM atlas_recorded_bindings b
                      WHERE b.job_id=j.id AND b.source_fingerprint=?) <
                        json_array_length(json_extract(j.plan,'$.query_json'),'$.object_ids')
                    ORDER BY j.rowid""",
                    (measurements.fingerprint,),
                )
            ]
        imported = 0
        for job_id in jobs:
            try:
                _, query = measurements._plan(job_id)
            except ValueError:
                continue  # another source fingerprint
            result = measurements.status(job_id)
            imported += measurements._record_atlas_job(
                job_id, query, result, evidence_origin="historical_measurement_job"
            )
        return imported

    def configure_lazy_backfill(self, measurements):
        self._backfill = measurements

    def _ensure_backfill(self):
        if self._backfill is not None and not self._backfill_complete:
            with self._backfill_lock:
                if not self._backfill_complete:
                    self.backfill_from_existing_jobs(self._backfill)
                    self._backfill_complete = True

    def catalog_changes(self, method):
        from .measurements import METHOD_OBJECT_CODE, ROUTES
        factory = getattr(self._backfill, "directory_catalog", None)
        if method not in ROUTES or not callable(factory):
            return "", {}
        table = ROUTES[method][1]
        lookup = getattr(factory(), "binding_changes", None)
        return table, lookup(METHOD_OBJECT_CODE[method], table) if callable(lookup) else {}

    def catalog_revision(self, method, object_ids, metric_id):
        table, changes = self.catalog_changes(method)
        return max((catalog_cutoff(changes, table, oid, metric_id) for oid in object_ids), default=0)

    def lookup_object_metric_bindings(
        self, source_fingerprint, method, object_id, metric_id
    ):
        self._ensure_backfill()
        with sqlite3.connect(self.path) as db:
            db.row_factory = sqlite3.Row
            now = time.time()
            rows = [
                dict(row)
                for row in db.execute(
                    """SELECT * FROM observed_metric_atlas WHERE source_fingerprint=? AND method=? AND object_id=? AND metric_id=? ORDER BY usage_count DESC, data_source_id""",
                    (source_fingerprint, method, object_id, metric_id),
                )
            ]

        table, changes = self.catalog_changes(method)
        cutoff = catalog_cutoff(changes, table, object_id, metric_id)
        for row in rows:
            row["catalog_changed"] = not after_change(row["last_verified_at"], cutoff)
            age = verification_age(row["last_verified_at"], now)
            row["verification_age_seconds"] = age
            row["verification_fresh"] = age is not None and age < BINDING_MAX_AGE_SECONDS
        return rows

    def _use_fresh_evidence(self, db, method):
        now = time.time()
        table, changes = self.catalog_changes(method)
        def eligible(stamp, oid, mid):
            return fresh_verification(stamp, now) and after_change(stamp, catalog_cutoff(changes, table, oid, mid))
        db.create_function("fresh_verification", 3, eligible)

    def verified_metric_counts(self, source_fingerprint, method, object_id):
        self._ensure_backfill()
        with sqlite3.connect(self.path) as db:
            self._use_fresh_evidence(db, method)
            return dict(
                db.execute(
                    "SELECT metric_id, count(*) FROM observed_metric_atlas WHERE source_fingerprint=? AND method=? AND object_id=? AND status='verified_non_empty' AND fresh_verification(last_verified_at,object_id,metric_id) GROUP BY metric_id",
                    (source_fingerprint, method, object_id),
                )
            )

    def build_data_source_choice_point(
        self, source_fingerprint, method, object_id, metric_id, preferred=None
    ):
        rows = self.lookup_object_metric_bindings(
            source_fingerprint, method, object_id, metric_id
        )
        observed = [row for row in rows if row["status"] == "verified_non_empty"]
        candidates = [row for row in observed if row["verification_fresh"] and not row["catalog_changed"]]
        winner = None
        basis = "user_confirmation_recommended"
        if preferred:
            winner = next(
                (r for r in candidates if r["data_source_id"] == preferred), None
            )
            if winner:
                basis = "explicit_preference"
        elif candidates:
            pool = candidates
            if (
                method == "PwrgridConMeasure"
                and len(object_id) == 10
                and object_id.startswith("0101")
                and object_id.isdigit()
            ):
                local = [
                    r
                    for r in candidates
                    if r["data_source_id"].startswith("0021" + object_id[4:6])
                ]
                if local:
                    pool = local
                    if len(local) == 1:
                        basis = "province_prefix_preference"
            if len(pool) == 1 or pool[0]["usage_count"] > pool[1]["usage_count"]:
                winner = pool[0]
                if basis != "province_prefix_preference":
                    basis = "historical_habit"
        return {
            "kind": "data_source",
            "object_id": object_id,
            "metric_id": metric_id,
            "candidates": candidates,
            "verification_max_age_seconds": BINDING_MAX_AGE_SECONDS,
            "catalog_changed_count": sum(row["catalog_changed"] for row in observed),
            "recheck_required_count": len(observed) - len(candidates),
            "ranking_basis": basis,
            "recommended_option_id": winner["data_source_id"] if winner else None,
            "user_confirmation_recommended": winner is None,
        }

    def candidate_history(self, fingerprint, method, kind, ids, object_id=None):
        """Summarize prior observations without merging values across sources."""
        import json

        self._ensure_backfill()
        key = "object_id" if kind == "object_identity" else "metric_id"
        params = [fingerprint, method, json.dumps(list(ids))]
        scope = ""
        if key == "metric_id" and object_id:
            scope = " AND object_id=?"
            params.append(object_id)
        with sqlite3.connect(self.path) as db:
            db.row_factory = sqlite3.Row
            self._use_fresh_evidence(db, method)
            rows = db.execute(f"""
                SELECT * FROM (
                    SELECT {key} AS option_id, SUM(usage_count) OVER (PARTITION BY {key}) AS usage_count,
                           last_verified_at, last_point_count, last_expected_count, status, data_source_id,
                           ROW_NUMBER() OVER (PARTITION BY {key} ORDER BY last_verified_at DESC,
                               object_id, metric_id, data_source_id) AS position
                    FROM observed_metric_atlas WHERE source_fingerprint=? AND method=?
                      AND {key} IN (SELECT value FROM json_each(?)) AND fresh_verification(last_verified_at,object_id,metric_id) {scope}
                ) WHERE position=1""", params)
            return {r["option_id"]: {k: r[k] for k in r.keys() if k not in ("option_id", "position")}
                    for r in rows}
