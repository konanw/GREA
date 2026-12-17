import json

import pytest

from grea.features.config.reference_audit import audit


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text if isinstance(text, str) else json.dumps(text), encoding="utf-8")


@pytest.fixture
def request_file(tmp_path):
    root = tmp_path / "game"
    write(root / "tables/Text.json", {"rows": [{"ID": 100, "Content": "a"}, {"ID": 101, "Content": "b"}, {"ID": 102, "Content": "c"}]})
    write(root / "tables/Function.json", {"rows": [{"NameID": 100, "Level": 7}, {"NameID": 205}, {"NameID": 0}, {"TipIDs": [101, 206]}]})
    write(root / "code/ui/Text.cs", "enum T {\n  Ok = 100,\n  Gone = 300,\n}\n")
    write(root / "code/.hidden/Text.cs", "Old = 999,\n")
    write(root / "server/a.go", "r.Ret = 1\nr.Ret = 101\nr.Ret = 1\n")
    document = {
        "contract": "grea-reference-audit/1", "root": "game",
        "definitions": [{"id": "texts", "files": ["tables/Text.json"], "jsonField": "ID", "reportUnused": True}],
        "uses": [
            {"id": "code", "files": ["code/**/*.cs"], "pattern": r"^\s*(?P<name>\w+) = (?P<value>\d+),", "definedIn": ["texts"]},
            {"id": "tables", "files": ["tables/F*.json"], "jsonField": "NameID|TipIDs", "ignore": ["^0$"], "definedIn": ["texts"]},
            {"id": "server", "files": ["server/*.go"], "pattern": r"\.Ret = (\d+)", "definedIn": ["texts"]},
        ],
    }
    path = tmp_path / "request.json"

    def change(**values):
        write(path, {**document, **values})
        return path
    change()
    return path, document, change


def test_lists_what_is_used_but_not_defined(tmp_path, request_file):
    path, _, _ = request_file
    result = audit(path, tmp_path / "out")
    assert result["status"] == "partial" and result["missing"] == {"code": 1, "tables": 2, "server": 1}
    report = json.loads((tmp_path / "out/reference-audit.json").read_text())
    code, tables, server = report["uses"]
    assert code["missing"] == [{"value": "300", "names": ["Gone"], "count": 1, "places": ["code/ui/Text.cs:3"]}]
    assert [(m["value"], m["names"]) for m in tables["missing"]] == [("205", ["NameID"]), ("206", ["TipIDs"])]
    assert server["missing"][0] == {"value": "1", "names": [], "count": 2, "places": ["server/a.go:1", "server/a.go:3"]}
    assert report["unused"] == {"texts": ["102"]}


def test_clean_project(tmp_path, request_file):
    path, document, change = request_file
    change(uses=[{**document["uses"][2], "ignore": ["^1$"]}])
    assert audit(path, tmp_path / "out")["status"] == "ok"


@pytest.mark.parametrize("use, message", [
    ({"files": ["moved/*.go"]}, "No file matches"),
    ({"definedIn": ["items"]}, "Unknown definitions"),
    ({"pattern": r"\d+"}, "needs a group"),
    ({"pattern": "("}, "Invalid pattern"),
    ({"jsonKeys": True}, "valid under"),
])
def test_wrong_requests_are_refused(tmp_path, request_file, use, message):
    path, document, change = request_file
    change(uses=[{**document["uses"][2], **use}])
    with pytest.raises(Exception, match=message):
        audit(path, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_keys_of_a_json_object(tmp_path, request_file):
    path, document, change = request_file
    write(tmp_path / "game/server/names.json", {"100": "a", "400": "b"})
    change(uses=[{"id": "names", "files": ["server/names.json"], "jsonKeys": True, "definedIn": ["texts"]}])
    assert audit(path, tmp_path / "out")["missing"] == {"names": 1}


def test_uses_without_an_identifier_are_not_checked(tmp_path, request_file):
    path, document, change = request_file
    code = {"id": "code", "files": ["code/**/*.cs"], "pattern": r"NoSuch\((\d+)\)", "definedIn": ["texts"]}
    good = {"id": "good", "files": ["server/*.go"], "pattern": r"\.Ret = (101)", "definedIn": ["texts"]}
    result = audit(change(uses=[code]), tmp_path / "none")
    assert (result["status"], result["outcome"], result["notChecked"]) == ("not_checked", "not_checked", ["code"])
    result = audit(change(uses=[code, good]), tmp_path / "some")
    assert (result["status"], result["outcome"]) == ("partial", "partly_checked")
    assert "Not checked" in (tmp_path / "some/reference-audit.md").read_text(encoding="utf-8")
    # Identifiers that the request ignores were still read.
    assert audit(change(uses=[{**good, "ignore": ["101"]}]), tmp_path / "ignored")["outcome"] == "clean"
