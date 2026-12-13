import asyncio
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from epri_query.service import QueryService


class ReadConstraintTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        path = Path(folder) / "source.sqlite"
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE example(ID INTEGER PRIMARY KEY)")
        self.config = dict(
            driver="sqlite",
            source_id="fixture",
            instance_id="one",
            data_path=str(path),
            schemas=["main"],
            allowed_tables=["main.example"],
            data_environment="synthetic",
            require_read_constraints=True,
        )

    def test_invalid_policy_or_unidentified_service_fails_at_startup(self):
        for override in (
            {"require_read_constraints": "true"},
            {"data_environment": "unknown"},
            {"source_id": " "},
            {"instance_id": " "},
        ):
            with self.subTest(override=override), self.assertRaises(ValueError):
                QueryService(dict(self.config, **override))
        del self.config["instance_id"]
        with self.assertRaises(ValueError):
            QueryService(self.config)

    def test_every_business_entry_checks_before_source_access(self):
        service = QueryService(self.config)
        info = service.describe_service()["data"]
        self.assertIs(info["require_read_constraints"], True)
        guards = info["read_constraints"]
        self.assertEqual(len(guards), 3)
        with patch.object(service, "lock") as lock:
            for tool in set(service.tools) - {"describe_service"}:
                for key in guards:
                    for explicit_null in (False, True):
                        args = dict(guards)
                        del args[key]
                        if explicit_null:
                            args[key] = None
                        with self.subTest(
                            tool=tool, key=key, explicit_null=explicit_null
                        ):
                            result = getattr(service, tool)(**args)
                            self.assertEqual(result["data"], {})
                            self.assertEqual(
                                result["error"]["reason"], "read_constraints_required"
                            )
                            self.assertEqual(
                                result["error"]["scope"],
                                dict(
                                    executed=False, source_accessed=False, missing=[key]
                                ),
                            )
            lock.acquire.assert_not_called()
        result = service.search_data_catalog(**guards)
        self.assertEqual(result["status"], "ok")
        other = QueryService(dict(self.config, instance_id="two"))
        rejected = other.search_data_catalog(**guards)
        self.assertEqual(rejected["error"]["reason"], "service_instance_mismatch")
        self.assertFalse(rejected["error"]["scope"]["source_accessed"])

    def test_published_inputs_follow_each_instance_policy(self):
        from epri_query.server import create_app
        from jsonschema import Draft202012Validator

        async def schemas(strict):
            _, server = create_app(
                dict(self.config, require_read_constraints=strict), "a" * 32
            )
            return {tool.name: tool.inputSchema for tool in await server.list_tools()}

        strict = asyncio.run(schemas(True))
        optional = asyncio.run(schemas(False))
        self.assertEqual(strict.keys(), optional.keys())
        guards = QueryService(self.config).describe_service()["data"][
            "read_constraints"
        ]
        for name, schema in strict.items():
            with self.subTest(name=name):
                if name == "describe_service":
                    self.assertEqual(schema, optional[name])
                    self.assertFalse(schema["properties"])
                    continue
                self.assertEqual(
                    set(schema["required"]),
                    set(optional[name].get("required", [])) | set(guards),
                )
                for key, value in guards.items():
                    field = schema["properties"][key]
                    self.assertNotIn("default", field)
                    validator = Draft202012Validator(field)
                    self.assertTrue(validator.is_valid(value))
                    for bad in (None, "", "unknown", "X" * 64):
                        self.assertFalse(validator.is_valid(bad))
                    self.assertNotIn(key, optional[name].get("required", []))
        self.assertEqual(strict, asyncio.run(schemas(True)))

    def test_query_reference_policy_is_independent_of_read_guards(self):
        from epri_query.server import create_app
        from jsonschema import Draft202012Validator

        async def verify():
            for guards in (True, False):
                for required in (True, False):
                    config = dict(
                        self.config,
                        require_read_constraints=guards,
                        require_query_ref=required,
                    )
                    _, server = create_app(config, "a" * 32)
                    for tool in await server.list_tools():
                        schema = tool.inputSchema
                        names = set(schema.get("required", []))
                        self.assertEqual(
                            "expected_data_environment" in names,
                            guards and tool.name != "describe_service",
                        )
                        self.assertEqual(
                            "expected_query_ref" in names,
                            required and tool.name == "execute_data_query",
                        )
                        if required and tool.name == "execute_data_query":
                            field = Draft202012Validator(
                                schema["properties"]["expected_query_ref"]
                            )
                            self.assertTrue(field.is_valid("a" * 64))
                            self.assertFalse(field.is_valid(None))
                            self.assertFalse(field.is_valid(""))

        asyncio.run(verify())
