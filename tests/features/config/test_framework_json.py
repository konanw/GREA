"""Configuration classes for com.grea.framework: compiled without Unity or Newtonsoft, they read valid tables and name what is wrong."""

import json
from pathlib import Path

import pytest

from grea.development.configuration_v3 import generate
from grea.kernel.errors import DevelopmentError

from dotnet_sdk import require_sdk

CONTRACTS = Path(__file__).resolve().parents[3] / "tools/unity/framework/packages/com.grea.framework/Runtime/Game/Contracts"
SCHEMA = {
    "schemaVersion": 2, "rootName": "Book", "namespace": "Example",
    "definitions": {"price": {"type": "object", "required": ["coins"], "properties": {"coins": {"type": "integer", "minimum": 0}}}},
    "root": {"type": "object", "required": ["items", "weights"], "properties": {
        "items": {"type": "array", "items": {"type": "object", "name": "Item", "required": ["id", "kind", "price"], "properties": {
            "id": {"type": "integer", "bits": 64}, "kind": {"type": "enum", "base": "string", "values": ["food", "tool-2"]},
            "price": {"$ref": "#/definitions/price"}, "rate": {"type": "decimal", "default": {"policy": "value", "value": 1.5}},
            "note": {"type": "string", "default": {"policy": "preserve"}}, "limit": {"type": "integer", "default": {"policy": "preserve"}}}}},
        "weights": {"type": "dictionary", "values": {"type": "array", "items": {"type": "integer"}}}}}}
GOOD = {"items": [{"id": 5000000000, "kind": "tool-2", "price": {"coins": 3}, "limit": 4}, {"id": 2, "kind": "food", "price": {"coins": 0}, "rate": 2, "note": "n"}],
        "weights": {"a": [1, 2]}}
PROGRAM = """
using System; using System.IO; using Example;
static class Program { static void Main(string[] files) { foreach (var file in files) try {
  var book = Book.Parse(File.ReadAllText(file));
  foreach (var item in book.Items) Console.WriteLine(item.Id + " " + item.Kind + " " + item.Price.Coins + " " + item.Rate.ToString(System.Globalization.CultureInfo.InvariantCulture) + " " + (item.Note ?? "-") + " " + (item.Limit?.ToString() ?? "-"));
  Console.WriteLine(book.Weights["a"][1]);
} catch (FormatException error) { Console.WriteLine(error.Message); } } }
"""


def test_classes_read_tables_and_name_the_wrong_place(tmp_path):
    sdk = require_sdk()
    schema = tmp_path / "schema.json"
    schema.write_text(json.dumps(SCHEMA), encoding="utf-8")
    made = generate(schema, tmp_path / "made", "framework")
    assert made["diff"]["added"] == ["ConfigurationDtos.g.cs", "configuration.schema.json"]
    code = (tmp_path / "made/ConfigurationDtos.g.cs").read_text(encoding="utf-8")
    assert "Newtonsoft" not in code and "public sealed class Item\n" in code and "static class BookReader" in code
    (tmp_path / "Program.cs").write_text(PROGRAM, encoding="utf-8")

    def change(number, edit):
        document = json.loads(json.dumps(GOOD))
        edit(document)
        path = tmp_path / f"{number}.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        return path

    files = [change(0, lambda d: None), change(1, lambda d: d["items"][1].update(kind="drink")), change(2, lambda d: d["items"][0]["price"].pop("coins")),
             change(3, lambda d: d["items"][0].update(colour=1)), change(4, lambda d: d["weights"].update(a=[1, 2.5])), change(5, lambda d: d.update(items={}))]
    assembly = tmp_path / "Program.dll"
    sdk.compile(assembly, tmp_path / "Program.cs", tmp_path / "made/ConfigurationDtos.g.cs", CONTRACTS / "Json.cs")
    assert sdk.run(assembly, arguments=files).stdout.splitlines() == [
        "5000000000 tool_2 3 1.5 - 4", "2 food 0 2 n -", "2",
        "Configuration $/items/1/kind: unknown value drink", "Configuration $/items/0/price/coins: required property missing",
        "Configuration $/items/0/colour: unknown property", "Configuration $/weights/a/1: expected a whole number in range", "Configuration $/items: expected an array"]


def test_what_the_reader_cannot_hold_is_refused(tmp_path):
    schema = tmp_path / "schema.json"
    schema.write_text(json.dumps({"schemaVersion": 2, "root": {"type": "object", "required": ["n"], "properties": {"n": {"type": "integer", "bits": 128}}}}), encoding="utf-8")
    with pytest.raises(DevelopmentError, match="CONFIG_SCHEMA_FRAMEWORK"):
        generate(schema, tmp_path / "made", "framework")
