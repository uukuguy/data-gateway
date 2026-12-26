"""Read-only, request-scoped national metadata. No transport or live evidence store."""

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

from .directory_catalog import normalized
from .measurements import NationalMeasurements, ROUTES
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
        "entry": "先用 discover_national_bus 批量解析分项。即使 partial，仍可按 provenance.next_actions 用 search_national_directory 一次核对指标原名、口径、OBJ_ID 和方法。已有同版声明时跳过。",
        "binding": "仅在已有可靠国调对象编码时用 discover_national_measurements 核对方法和指标声明。缺对象或绑定即停止取数。其他后端需独立验证对象、指标和原窗口覆盖，缺分区就报告缺口，不换日期或口径。",
        "scope": "仅支持目录类型、表、字段和指标。快照没有对象名录、来源绑定和时序数值。候选不证明指定窗口可取数。",
        "access": "仅用 auto 或 cache，禁止 access_mode=source 和 lookup_source=true。以 snapshot.revision 和 finished_at 判断版本与时间。",
    },
}


PARAMETERS = {
    "access_mode": "仅 auto 或 cache，均只读当前快照。",
    "lookup_source": "仅允许 false，快照无来源实证。",
    "object_name": "保留用户原始对象名称。快照无对象名录，无法确认对象身份。",
    "history_object_code": "离线快照禁止历史取数，省略此参数。",
    "preferred_data_source_id": "快照无来源绑定，省略此参数。",
    "metric_ids": "1–8 个唯一 MEAS_ID，批量核对指标声明，与单指标参数互斥。",
    "business_metrics": "1–8 个唯一业务键或别名，仅核对快照声明，与其他指标参数互斥。",
}


def describe_snapshot_parameters(schema):
    for key, spec in schema["properties"].items():
        if key in PARAMETERS:
            spec["description"] = PARAMETERS[key]


def guide_discovery(data):
    rules = SNAPSHOT_GUIDANCE["runtime_rules"]
    data["agent_guidance"] = SNAPSHOT_GUIDANCE
    data["rules"] = list(rules.values())
    # Keep the domain taxonomy, but do not advertise live jobs or source lookups.
    atlas = data["business_map"]
    atlas.update(
        scope=rules["scope"],
        dimensions=[item for item in atlas["dimensions"]
                    if item["lookup"]["tool"] == "search_national_directory"],
        routes=[
            dict(entry="discover_national_bus", result=rules["entry"]),
            dict(entry="discover_national_measurements", when=rules["binding"]),
        ],
        failure_routes={"missing_evidence": rules["binding"]},
        client_rule=rules["entry"],
    )
    resolutions = data.get("business_resolutions") or [data.get("business_resolution")]
    queries = []
    for resolution in resolutions:
        if not resolution:
            continue
        if "composite_guidance" in resolution:
            resolution["composite_guidance"].pop("tool", None)
            # Choice points reference the same candidate records.
            for candidate in resolution.get("atlas_metric_candidates", []):
                candidate.pop("suggested_tool", None)
        metric = resolution.get("metric")
        if metric and metric.get("MEAS_ID"):
            queries.append(str(metric["MEAS_ID"]))
        elif resolution["state"] == "metric_definition_unresolved":
            queries.append(resolution["business_goal"])
    if queries:
        # A single request shares one object type. Do not infer an object ID from a name.
        data["next_actions"] = [dict(
            tool="search_national_directory",
            arguments=dict(kind="metrics", table=resolutions[0]["object_table"],
                           queries=list(dict.fromkeys(queries)), access_mode="cache"),
            purpose="批量核对原始指标声明和对象类型。仅补充目录证据，不验证对象、绑定或窗口。",
            applicable_when="尚未核对同一快照的指标声明时执行一次",
        )]


def summarize_goals(data):
    """Keep the selected definitions ahead of the much larger candidate lists."""
    resolutions = data.get("business_resolutions") or [data.get("business_resolution")]
    if not resolutions[0]:
        return data
    items = []
    # The provider builds the top-level choice list from these same objects.
    pointers = {id(point): f"/data/choice_points/{i}" for i, point in enumerate(data["choice_points"])}
    for resolution in resolutions:
        item = {key: resolution[key] for key in ("business_goal", "state", "missing_inputs")}
        if resolution.get("requested_scope"):
            item["requested_scope"] = resolution["requested_scope"]
        metric = resolution.get("metric")
        if metric:
            item.update(measurement_id=metric["MEAS_ID"], name=metric["NAME_CHN"])
        items.append(item)
        points = resolution.pop("choice_points", [])
        if points:
            resolution["choice_point_refs"] = [pointers[id(point)] for point in points]
            for point in points:
                if point.get("candidates") is resolution.get("atlas_metric_candidates"):
                    resolution.pop("atlas_metric_candidates", None)
                    resolution["atlas_metric_candidates_ref"] = pointers[id(point)] + "/candidates"
    summary = data.pop("business_resolution_summary", {"total": len(items)})
    summary.update(items=items, data_coverage_verified=False)
    atlas = data["business_map"]
    data["business_map"] = dict(version=atlas["version"], scope=atlas["scope"],
                                overview="无参调用 discover_national_bus 查看完整业务地图。")
    return {"business_resolution_summary": summary, **data}


class SnapshotCatalog:
    has_object_directory = False

    def has_metric_generation(self):
        return True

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
            from .data_atlas import object_tables
            code = next((k for k, v in object_tables(self).items() if v == table), None) if kind == "metrics" else None
            if kind == "metrics" and code:
                condition = f"(({condition} AND COALESCE({raw('OBJ_ID')},'')='') OR {raw('OBJ_ID')}=?)"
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
        self.config = {"metric_defaults": defaults}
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


def snapshot_route(unique, valid, pinned, matches):
    """One disposition for all tool and metadata readers of an offline catalog."""
    if not unique or not valid:
        return "dictionary_snapshot_unavailable"
    if pinned and not matches:
        return "dictionary_revision_changed"
    return "accepted"


def _read_header(db, config):
    revisions = db.execute("SELECT revision FROM snapshot LIMIT 2").fetchall()
    manifests = db.execute("SELECT payload FROM national_manifest LIMIT 2").fetchall()
    unique = len(revisions) == len(manifests) == 1
    revision = revisions[0][0] if unique else None
    try:
        manifest = json.loads(manifests[0][0]) if unique else {}
        finished = datetime.fromisoformat(manifest["finished_at"])
        counts = {k: manifest["counts"][k] for k in DIRECTORIES}
        valid = (isinstance(revision, str) and 0 < len(revision) <= 119
                 and revision.isprintable() and revision.strip() == revision
                 and finished.tzinfo is not None
                 and all(type(n) is int and n >= 0 for n in counts.values()))
    except (ValueError, TypeError, KeyError, RecursionError):
        valid = False
    route = snapshot_route(unique, valid, "offline_catalog_revision" in config,
                           revision == config.get("offline_catalog_revision"))
    if route != "accepted":
        raise BridgeError(route)
    return revision, finished, counts


@contextmanager
def snapshot_view(config):
    """Read identity, manifest and any requested rows in one read-only transaction."""
    if config.get("metadata_only") is not True or not config.get("offline_catalog_path"):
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
            revision, finished, counts = _read_header(db, config)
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
            yield bus, info
    except (OSError, sqlite3.Error, json.JSONDecodeError, KeyError, TypeError) as exc:
        raise BridgeError("dictionary_snapshot_unavailable") from exc


def read_snapshot(config, operation, arguments):
    if (
        config.get("metadata_only") is not True
        or operation not in TOOLS
        or arguments.get("history_object_code") is not None
        or arguments.get("lookup_source")
        or arguments.get("access_mode") == "source"
    ):
        raise BridgeError("provider_source_access_disabled")
    with snapshot_view(config) as (bus, info):
        if operation == "discover_national_bus":
            data = bus.discover(**arguments)
            data.update(
                environment="offline_snapshot", query_modes=["metadata_only"]
            )
            guide_discovery(data)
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
            data = summarize_goals(data)
        elif operation == "search_national_directory":
            data = bus.search_directory(**arguments)
        else:
            data = bus.measurements().discover(**{k:v for k,v in arguments.items() if k != "history_object_code"})
            data["workflow"] = list(SNAPSHOT_GUIDANCE["runtime_rules"].values())
            data["data_source_rule"] = SNAPSHOT_GUIDANCE["runtime_rules"]["scope"]
        data.update(
            snapshot=info, source_accessed=False, source_fingerprint=bus.fingerprint
        )
        return data
