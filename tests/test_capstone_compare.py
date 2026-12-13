"""Exercise the offline archive with real disposable query service responses."""

from contextlib import closing
import hashlib
import json
import sqlite3
import subprocess
import sys

import pytest

from scripts.build_capstone_field_check import build
from scripts.check_capstone_catalog import fingerprint
from scripts.check_capstone_schema import aggregate_request, receipt


@pytest.fixture
def evidence(tmp_path, request):
    service = pytest.importorskip("epri_query.service")
    path = tmp_path / "test.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
        CREATE TABLE private_table(stamp TIMESTAMP,amount REAL);
        INSERT INTO private_table VALUES ('2025-01-01',0.5),('2025-01-01',0.5),
          ('2025-01-01',NULL),('2025-01-02',100);
        """)
    client = service.QueryService(
        dict(
            driver="sqlite",
            data_path=str(path),
            source_id="private_source",
            instance_id="private_service",
            data_environment="synthetic",
            schemas=["main"],
            allowed_tables=["main.private_table"],
        )
    )
    options = dict(getattr(request, "param", {}))
    with_counts = options.pop("with_counts", False)
    schema = client.describe_data_table("main.private_table", **options)["data"]
    if options:
        schema.update(
            verified_hints={"numeric": schema["field_matches"]["numeric"]},
            field_terms_sha256=fingerprint({"numeric": options["numeric_terms"]}),
        )
    schema.update(
        field_bindings=dict(numeric="amount", time="stamp"),
        candidates_checked=1,
        exact_field_types=[],
    )
    window = ["2025-01-01", "2025-01-02"]
    query = aggregate_request(schema, "sum", window, with_counts=with_counts)
    schema["window_counts_requested"] = with_counts
    plan = client.prepare_data_query(query)["data"]
    packet = client.execute_data_query(query, plan["query_ref"])
    source = dict(
        source_sha256=fingerprint("private_source"),
        service_sha256=fingerprint("private_service"),
        data_environment="synthetic",
    )
    schema.update(
        prepared_plan=plan,
        evidence_binding=dict(
            **source,
            driver="sqlite",
            source_revision_bound=True,
            revision_sha256=fingerprint(plan["source_revision"]),
        ),
    )
    ref = dict(
        **source,
        source_revision=plan["source_revision"],
        table=schema["table_ref"],
        numeric_field="amount",
        time_field="stamp",
        op="sum",
        window=window,
        rows=[[window[0], v] for v in (0.5, 0.5, None)],
    )
    return receipt("ok", schema), packet, ref


@pytest.fixture
def run(tmp_path, evidence):
    app = tmp_path / "check.pyz"
    build(app)

    def invoke(reason=None, raw=None, *, claim=None):
        args = [sys.executable, "-I", "-S", app, "compare"]
        for name, obj in zip(
            ("preflight", "result", "reference"), evidence, strict=True
        ):
            path = tmp_path / name
            path.write_text(raw if name == "reference" and raw else json.dumps(obj))
            args.extend(["--" + name, path])
        extra = {}
        if claim is not None:
            path = tmp_path / "claim"
            path.write_text(claim if isinstance(claim, str) else json.dumps(claim))
            args.extend(["--claim", path])
            extra.update(
                structured_claim_matched=reason is None, business_answer_verified=False
            )
        proc = subprocess.run(args, cwd=tmp_path, text=True, capture_output=True)
        assert not proc.stderr, proc.stderr
        assert proc.returncode == (2 if reason else 0), proc.stdout
        matched = (
            reason is None or reason == "invalid_claim" or reason.startswith("claim_")
        )
        assert json.loads(proc.stdout) == dict(
            **extra,
            scope="offline_aggregate_comparison",
            stop_reason=reason,
            aggregate_matched=matched,
            window_counts_matched=matched
            and evidence[0].get("window_counts_requested") is True,
            gateway_contacted=False,
            query_executed_by_checker=False,
            production_verified=False,
            independent_source_verified=False,
            coverage_verified=False,
            business_semantics_verified=False,
        )

    return invoke


def test_bound_offline_check(run, evidence):
    plan, packet, ref = evidence
    assert packet["data"]["query_ref"] not in json.dumps(plan)
    run()
    ref["rows"].pop(0)
    run("aggregate_mismatch")
    ref["rows"] = [["2025-01-01", 1]]
    run(
        raw=json.dumps(ref).replace(", 1]", ", 1.00000000000000001]"),
        reason="aggregate_mismatch",
    )
    run("invalid_input", raw='{"secret":1,"secret":2}')
    run("invalid_input", raw=json.dumps(ref).replace(", 1]", ", 1e-999999999]"))
    ref["rows"] = [["2025-01-02", 1]]
    run("invalid_input")


def test_null_and_zero(run, evidence):
    _, packet, ref = evidence
    packet["data"]["rows"] = [{"metric": None}]
    ref["rows"] = []
    run()
    ref["rows"] = [["2025-01-01", None]]
    run()
    ref["rows"].append(["2025-01-01", 0])
    run("aggregate_mismatch")


def test_binding_and_completeness(run, evidence):
    plan, packet, ref = evidence
    data = packet["data"]
    for obj, key, value, reason in [
        (plan, "scope", "authorized_table_metadata_only", "invalid_preflight"),
        (packet["provenance"], "source_instance", "other", "source_mismatch"),
        (ref, "service_sha256", "other", "source_mismatch"),
        (ref, "data_environment", "live_production", "source_mismatch"),
        (data, "source_revision", "sqlite-v1:" + "0" * 64, "source_mismatch"),
        (data, "query_ref", "1" * 64, "plan_mismatch"),
        (data["tables"][0], "schema_sha256", "2" * 64, "plan_mismatch"),
        (ref, "op", "avg", "plan_mismatch"),
        (ref, "numeric_field", "other", "plan_mismatch"),
        (data, "truncated", True, "invalid_result"),
        (data, "returned_rows", True, "invalid_result"),
        (data, "rows", [{"metric": True}], "invalid_input"),
    ]:
        old = obj[key]
        obj[key] = value
        run(reason)
        obj[key] = old


def test_unversioned_requires_schema_recheck(run, evidence):
    plan, packet, ref = evidence
    binding = plan["evidence_binding"]
    binding.update(driver="dameng", source_revision_bound=False)
    del binding["revision_sha256"]
    packet["provenance"]["driver"] = "dameng"
    del packet["data"]["source_revision"]
    ref["source_revision"] = None
    packet["data"]["schema_rechecked"] = False
    run("source_mismatch")
    packet["data"]["rows"] = [{"metric": "1.00E+0"}]
    packet["data"]["schema_rechecked"] = True
    run()


@pytest.mark.parametrize(
    ("op", "expected"), [("sum", 6), ("min", 1), ("max", 3), ("avg", 2)]
)
def test_exact_operators(op, expected):
    from scripts.capstone_compare import recompute

    window = ["2025-03-01", "2025-03-02"]
    rows = [["2025-03-01T23:59:59.999999999", v] for v in (1, 2, None, 3)]
    assert recompute(rows, op, window) == expected


@pytest.mark.parametrize("evidence", [{"numeric_terms": ["amount"]}], indirect=True)
def test_offline_compare_requires_same_field_context(run, evidence):
    plan, packet, _ = evidence
    run()
    assert packet["data"]["field_context_sha256"] == plan["field_context_sha256"]
    packet["data"]["field_context_sha256"] = "b" * 64
    run("plan_mismatch")
    del packet["data"]["field_context_sha256"]
    run("plan_mismatch")
    del plan["field_context_sha256"]
    run("plan_mismatch")


@pytest.mark.parametrize(
    "evidence", [{"numeric_terms": ["amount"], "with_counts": True}], indirect=True
)
def test_same_sum_does_not_hide_different_window_inputs(run, evidence):
    plan, packet, ref = evidence
    row = packet["data"]["rows"][0]
    assert row == dict(metric=1, records=3, observed=2, distinct_times=1)
    assert packet["data"]["aggregate_review"]["count_status"] == "ready"
    run()
    null_row = ref["rows"].pop()
    run("record_count_mismatch")
    ref["rows"].append([null_row[0], 0])
    run("nonnull_count_mismatch")
    ref["rows"][-1] = ["2025-01-01T00:00:00.000000001", None]
    run("distinct_time_count_mismatch")
    ref["rows"][-1] = ["2025-01-01T00:00:00.000000000", None]
    row["records"] = "3"
    run()
    row["distinct_times"] = True
    run("invalid_input")
    del row["distinct_times"]
    run("invalid_result")
    del plan["window_counts_requested"]
    run("plan_mismatch")


@pytest.mark.parametrize("evidence", [{"with_counts": True}], indirect=True)
def test_counted_empty_all_null_and_zero(run, evidence):
    _, packet, ref = evidence
    row = packet["data"]["rows"][0]
    row.update(metric=None, records=0, observed=0, distinct_times=0)
    ref["rows"] = []
    run()
    ref["rows"].append([ref["window"][0], None])
    run("record_count_mismatch")
    row.update(records=1, distinct_times=1)
    run()
    ref["rows"][0][1] = 0
    run("aggregate_mismatch")
    row.update(metric=0, observed=1)
    run()


@pytest.fixture
def claim(evidence):
    _, packet, ref = evidence
    return dict(
        table=ref["table"],
        time_field=ref["time_field"],
        numeric_field=ref["numeric_field"],
        op=ref["op"],
        window=ref["window"],
        result_sha256=hashlib.sha256(json.dumps(packet).encode()).hexdigest(),
        state="value",
        metric="1.00",
    )


def test_claim_requires_verified_counts(run, claim):
    run("claim_requires_counts", claim=claim)


@pytest.mark.parametrize("evidence", [{"with_counts": True}], indirect=True)
def test_check_cited_answer(run, evidence, claim):
    run(claim=claim)
    for key, value, reason in (
        ("result_sha256", "a" * 64, "claim_citation_mismatch"),
        ("window", list(reversed(claim["window"])), "claim_context_mismatch"),
        ("op", "max", "claim_context_mismatch"),
        ("numeric_field", "other", "claim_context_mismatch"),
        ("state", "all_null", "claim_state_mismatch"),
        ("metric", "1.00000000000000001", "claim_metric_mismatch"),
        ("metric", None, "claim_metric_mismatch"),
        ("metric", True, "invalid_claim"),
        ("unit", "private", "invalid_claim"),
    ):
        run(reason, claim={**claim, key: value})
    run("invalid_claim", claim='{"metric":1,"metric":1}')
    evidence[2]["rows"].pop()
    run("record_count_mismatch", claim=claim)


@pytest.mark.parametrize("evidence", [{"with_counts": True}], indirect=True)
def test_claim_distinguishes_empty_null_and_zero(run, evidence, claim):
    _, packet, ref = evidence
    for values, state, metric in (
        ([], "no_rows", None),
        ([None], "all_null", None),
        ([0], "value", 0),
    ):
        ref["rows"] = [[ref["window"][0], value] for value in values]
        packet["data"]["rows"][0].update(
            metric=metric,
            records=len(values),
            observed=int(metric is not None),
            distinct_times=len(values),
        )
        claim.update(
            result_sha256=hashlib.sha256(json.dumps(packet).encode()).hexdigest(),
            state=state,
            metric=metric,
        )
        run(claim=claim)
        wrong = "all_null" if state == "no_rows" else "no_rows"
        run("claim_state_mismatch", claim=dict(claim, state=wrong))
