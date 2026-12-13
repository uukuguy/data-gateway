"""Case folding must never replace a physical column with a different one."""

from contextlib import closing
from importlib import import_module
from pathlib import Path
import sqlite3
from unittest.mock import patch

import pytest


@pytest.fixture(params=["grid_database", "epri_catalog", "epri_query"])
def backend(request, tmp_path, monkeypatch):
    package = request.param
    options = {}
    if package.startswith("epri_"):
        service = package.replace("_", "-") + "-mcp"
        monkeypatch.syspath_prepend(
            str(Path(__file__).parents[1] / "services" / service / "src")
        )
        options["allowed_tables"] = ["main.*"]
    driver = import_module(package + ".database.drivers").SQLiteDriver
    database = import_module(package + ".database.backend").DatabaseBackend
    path = tmp_path / "empty.sqlite"
    # SQLite accepts both spellings, while Python folds them to the same key.
    with closing(sqlite3.connect(path)) as db:
        db.execute('CREATE TABLE T ("Maße" TEXT, "MASSE" TEXT, K INTEGER)')
    return database(driver(path), schemas=["main"], **options)


def test_exact_names_and_unique_fallback(backend):
    assert backend.query_records("main.T")["columns"] == ["Maße", "MASSE", "K"]
    names = ["MASSE", "Maße", "K"]
    assert (
        backend.query_records("main.T", columns=["MASSE", "Maße", "k"])["columns"]
        == names
    )


@pytest.mark.parametrize(
    ("kwargs", "path"),
    [
        (dict(columns=["masse"]), "/columns/0"),
        (dict(filters={"masse": "x"}), "/filters/masse"),
        (dict(order_by=["masse"]), "/order_by/0"),
        (dict(order_by=["-masse"]), "/order_by/0"),
    ],
)
def test_ambiguous_spelling_stops_before_sql(backend, kwargs, path):
    backend.describe_table("main.T")
    with patch.object(
        backend.driver, "session", side_effect=AssertionError("unexpected read")
    ):
        with pytest.raises(ValueError) as error:
            backend.query_records("main.T", **({"columns": ["K"]} | kwargs))
    scope = error.value.scope
    assert scope["path"] == path
    assert scope["executed"] is False and scope["correctable"] is False
    assert "suggestion" not in scope and "example" not in scope


def test_filter_and_sort_keep_exact_spelling(backend):
    backend.describe_table("main.T")
    with patch.object(backend.driver, "session") as session:
        read = session.return_value.__enter__.return_value.read
        read.return_value = []
        backend.query_records(
            "main.T", columns=["K"], filters={"Maße": "x"}, order_by=["Maße"]
        )
    sql = read.call_args.args[0]
    assert sql.count('"Maße"') == 2
    assert '"MASSE"' not in sql
