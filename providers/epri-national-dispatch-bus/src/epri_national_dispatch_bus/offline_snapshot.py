"""Read-only, request-scoped national metadata. No transport or live evidence store."""

from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

from .directory_catalog import normalized
from .measurements import NationalMeasurements, OBJ_ID_EXPECTED_TABLE, ROUTES
from .operations import DIRECTORIES, NationalBus
from .source import BridgeError

TOOLS = frozenset(
    {
        "discover_national_bus",
        "search_national_directory",
        "discover_national_measurements",
    }
)


SNAPSHOT_GUIDANCE = {
    "version": "provider-description/1",
    "purpose": "离线国调目录与指标导航。仅返回快照声明和候选，不连接业务源。",
    "runtime_rules": {
        "entry": "用 discover_national_bus 解析业务目标，用 search_national_directory 查询原始声明，用 discover_national_measurements 核对方法与指标。",
        "scope": "仅支持目录类型、表、字段和指标。快照没有对象名录、来源绑定和时序数值。候选不证明指定窗口可取数。",
        "access": "仅用 auto 或 cache，禁止 access_mode=source 和 lookup_source=true。以 snapshot.revision 和 finished_at 判断版本与时间。",
    },
}


class SnapshotCatalog:
    has_object_directory = False

    def __init__(self, db, revision):
        self.db = db
        self.revision = revision
        self._records = {}

    def atlas_records(self, target):
        kind = target.removeprefix("dictionary:")
        if kind not in {"metrics", "tables"}:
            raise ValueError("Invalid snapshot atlas")
        if kind not in self._records:
            self._records[kind] = [
                normalized(kind, json.loads(attrs), json.loads(codes))
                for attrs, codes in self.db.execute(
                    "SELECT attributes,source_codes FROM national_entries WHERE kind=? ORDER BY page,position",
                    (kind,),
                )
            ]
        return self._records[kind]

    def directory(
        self,
        kind,
        query="",
        table=None,
        page_index=1,
        limit=20,
        object_code=None,
        *,
        refresh=False,
        allow_source=False,
    ):
        if refresh:
            raise BridgeError("provider_source_access_disabled")
        if (
            kind not in DIRECTORIES
            or not 1 <= page_index <= 1000000
            or not 1 <= limit <= 200
            or len(query) > 128
        ):
            raise ValueError("Invalid bounded directory request")
        _, columns, label, key = DIRECTORIES[kind]
        filters = ["kind=?"]
        params = [kind]

        def raw(field):
            # All field names originate in the provider's static directory definitions.
            return f"coalesce(nullif(json_extract(source_codes,'$.{field}'),''),json_extract(attributes,'$.{field}'))"

        if query:
            filters.append(
                f"(instr(lower(json_extract(attributes,'$.{label}')),lower(?)) OR instr(lower({raw(key)}),lower(?)))"
            )
            params.extend((query, query))
        if table:
            if "TABLE_NAME_ENG" not in columns:
                raise ValueError("This directory has no table binding")
            condition = raw("TABLE_NAME_ENG") + "=?"
            params.append(table)
            code = next(
                (k for k, v in OBJ_ID_EXPECTED_TABLE.items() if v == table), None
            )
            if kind == "metrics" and code:
                condition = f"({condition} OR {raw('OBJ_ID')}=?)"
                params.append(code)
            filters.append(condition)
        if object_code is not None:
            field = {"metrics": "OBJ_ID", "tables": "OBJECT_CODE", "types": "CODE"}.get(
                kind
            )
            if not field:
                raise ValueError("This dictionary has no object type filter")
            filters.append(raw(field) + "=?")
            params.append(object_code)
        clause = " FROM national_entries WHERE " + " AND ".join(filters)
        count = self.db.execute("SELECT count(*)" + clause, params).fetchone()[0]
        offset = (page_index - 1) * limit
        items = self.db.execute(
            "SELECT attributes,source_codes"
            + clause
            + " ORDER BY page,position LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ).fetchall()
        return dict(
            rows=[json.loads(x) for x, _ in items],
            codes=[json.loads(x) for _, x in items],
            reported_count=count,
            next_page=page_index + 1 if offset + len(items) < count else None,
            read_from="offline_snapshot",
            catalog_generation=self.revision,
            source_accessed=False,
            transaction_snapshot_verified=False,
        )


class SnapshotMeasurements(NationalMeasurements):
    """Reuse method, default and parameter validation without opening a jobs database."""

    def __init__(self, catalog, defaults):
        self.fingerprint = "snapshot:" + catalog.revision
        self.directory_catalog = lambda: catalog
        self._metric_def_cache = {}
        self._configure_metric_defaults(defaults)
        # Defaults are suggestions only. Validate declarations against this snapshot.
        self.metric_definitions.clear()

    def _build_metric_discovery(self, method, object_ids, metric_id, *args, **kwargs):
        if method not in ROUTES:
            raise ValueError("Unsupported measurement method")
        definition = self._lookup_metric_definition(method, metric_id)
        declared = bool(definition["rows"])
        return dict(
            metric_id=metric_id,
            object_ids=object_ids,
            method=method,
            metric_declaration_status="declared"
            if declared
            else "not_declared_for_object_type",
            metric_definitions=definition["rows"],
            match_basis=definition.get(
                "match_basis", "configured" if declared else None
            ),
            catalog_table_mismatch=definition.get("catalog_table_mismatch", False),
            binding_status="not_observed",
            verified_bindings=[],
            candidate_bindings=[],
            requested_window_coverage_verified=False,
            next_actions=[],
            gaps=[
                dict(
                    reason="offline_binding_unavailable"
                    if declared
                    else "metric_not_declared_for_object_type",
                    message="快照只含目录声明，不能验证对象、来源绑定和时间窗。"
                    if declared
                    else "当前快照未找到适用指标声明。",
                )
            ],
        )


class SnapshotBus(NationalBus):
    """Only directory and business navigation are dispatched on this view."""

    def __init__(self, catalog, defaults):
        self.catalog = catalog
        self.metrics = SnapshotMeasurements(catalog, defaults)
        self.fingerprint = self.metrics.fingerprint

    def measurements(self):
        return self.metrics

    def directory_catalog(self):
        return self.catalog

    def query_model_records(self, *args, **kwargs):
        return dict(
            rows=[],
            codes=[],
            reported_count=0,
            next_page=None,
            read_from="offline_snapshot",
        )


def read_snapshot(config, operation, arguments):
    if (
        config.get("metadata_only") is not True
        or operation not in TOOLS
        or arguments.get("lookup_source")
        or arguments.get("access_mode") == "source"
    ):
        raise BridgeError("provider_source_access_disabled")
    try:
        uri = (
            Path(config["offline_catalog_path"]).resolve(strict=True).as_uri()
            + "?mode=ro"
        )
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN")
            try:
                (revision,) = db.execute("SELECT revision FROM snapshot").fetchone()
                manifest = json.loads(
                    db.execute("SELECT payload FROM national_manifest").fetchone()[0]
                )
                finished = datetime.fromisoformat(manifest["finished_at"])
                counts = {k: int(manifest["counts"][k]) for k in DIRECTORIES}
                if (
                    not isinstance(revision, str)
                    or not revision
                    or finished.tzinfo is None
                    or min(counts.values()) < 0
                ):
                    raise ValueError("Invalid snapshot")
            except (ValueError, TypeError, KeyError) as exc:
                raise BridgeError("dictionary_snapshot_unavailable") from exc
            if config.get("offline_catalog_revision", revision) != revision:
                raise BridgeError("dictionary_revision_changed")
            info = dict(
                revision=revision,
                finished_at=finished.isoformat(),
                age_seconds=int(
                    (datetime.now(timezone.utc) - finished).total_seconds()
                ),
                counts=counts,
                scope="catalog_only",
                object_directory_available=False,
                live_data_verified=False,
                requested_window_coverage_verified=False,
            )
            bus = SnapshotBus(
                SnapshotCatalog(db, revision), config.get("metric_defaults", {})
            )
            if operation == "discover_national_bus":
                data = bus.discover(**arguments)
                data.update(
                    environment="offline_snapshot", query_modes=["metadata_only"]
                )
                data["agent_guidance"] = SNAPSHOT_GUIDANCE
                data["rules"] = list(SNAPSHOT_GUIDANCE["runtime_rules"].values())
                if arguments.get("object_name"):
                    data.setdefault("gaps", []).append(
                        dict(
                            reason="offline_object_directory_unavailable",
                            message="快照未包含对象名录。保留指标候选，不能据此判定对象不存在。",
                        )
                    )
                    resolutions = data.get("business_resolutions") or [
                        data["business_resolution"]
                    ]
                    for resolution in resolutions:
                        if resolution["state"] == "needs_object_disambiguation":
                            resolution["state"] = "needs_object_snapshot"
                        resolution["missing_inputs"] = [
                            "object_directory"
                            if item == "unique_object_identity"
                            else item
                            for item in resolution["missing_inputs"]
                        ]
                    for gap in data["gaps"]:
                        scope = gap.get("scope", {})
                        if "missing_inputs" in scope:
                            scope["missing_inputs"] = list(
                                dict.fromkeys(
                                    item
                                    for r in resolutions
                                    for item in r["missing_inputs"]
                                )
                            )
                        if "state" in scope:
                            scope["state"] = resolutions[0]["state"]
                        if "states" in scope:
                            scope["states"] = {
                                r["business_goal"]: r["state"] for r in resolutions
                            }
            elif operation == "search_national_directory":
                data = bus.search_directory(**arguments)
            else:
                data = bus.measurements().discover(**arguments)
                data["workflow"] = list(SNAPSHOT_GUIDANCE["runtime_rules"].values())
                data["data_source_rule"] = SNAPSHOT_GUIDANCE["runtime_rules"]["scope"]
            data.update(
                snapshot=info, source_accessed=False, source_fingerprint=bus.fingerprint
            )
            return data
    except (OSError, sqlite3.Error, json.JSONDecodeError, KeyError, TypeError) as exc:
        raise BridgeError("dictionary_snapshot_unavailable") from exc
