import json
import re
import shutil
from pathlib import Path

import pytest

from grea.development import server_go
from grea.development.server_go import build_diagnostics, inspect, protocol_diff, scaffold_identity, toolchain_inspect


def test_protocol_requires_reserved_and_detects_method_removal(tmp_path):
    a, b = tmp_path / "a.proto", tmp_path / "b.proto"
    a.write_text('message M { int32 id = 5; } service S { rpc Put(M) returns (M); }')
    b.write_text('message M { reserved 5; } service S {}')
    report = protocol_diff(a, b)
    assert report["status"] == "breaking"
    kinds = {x["kind"] for x in report["issues"]}
    assert "removed_rpc_method" in kinds and "deleted_field_not_reserved" not in kinds


def test_protocol_diff_detects_number_reuse_and_signature_change(tmp_path):
    old, new = tmp_path / "old.proto", tmp_path / "new.proto"
    old.write_text('syntax="proto3"; package game.v1; message M { string id = 1; int64 score = 2; } service S { rpc Put(M) returns (M); }')
    new.write_text('syntax="proto3"; package game.v1; message M { string id = 1; string score = 2; } service S { rpc Put(M) returns (Other); } message Other {}')
    kinds = {x["kind"] for x in protocol_diff(old, new)["issues"]}
    assert {"field_number_reused_or_changed", "rpc_signature_changed"} <= kinds
    old.write_text('syntax="proto3"; package game.v1; message M { string id = 1; reserved 3; } service S { rpc Put(M) returns (M); }')
    new.write_text('syntax="proto3"; package game.v1; message M { string id = 1; int64 score = 3; } service S { rpc Put(M) returns (M); }')
    assert "reserved_field_number_or_name_reused" in {x["kind"] for x in protocol_diff(old, new)["issues"]}


def test_retired_seed_actions_explain_their_replacement():
    from grea.features.server import development
    from grea.kernel.errors import DevelopmentError
    assert set(server_go.RETIRED) == {"module-generate", "module-plan", "compose-plan", "migration-plan",
                                      "migration-state", "migration-apply", "runtime-inspect", "build"}
    with pytest.raises(DevelopmentError) as caught:
        development._server(type("A", (), {"action": "compose-plan"})())
    assert caught.value.code == "SERVER_ACTION_RETIRED" and "grea server stack" in str(caught.value)
    from grea.commands.catalog import commands
    flags = commands()["server", "stack"].parser._option_string_actions
    assert all(flag in flags for flag in re.findall(r"--[a-z-]+", server_go.RETIRED["compose-plan"]))


@pytest.mark.skipif(shutil.which("go") is None, reason="needs the Go toolchain")
def test_generate_uses_the_framework_scaffold_and_inspect_reads_it(tmp_path):
    root = tmp_path / "server"
    from grea.features.server.server_go_project import generate
    generate(root, **scaffold_identity({"game": "sample", "modulePath": "example.invalid/sample/server"}))
    assert scaffold_identity({"modulePath": "example.invalid/Pet-Shop"})["game"] == "petshop"
    found = inspect(root)
    assert found["module"] == "example.invalid/sample/server" and found["framework"] == "ok" and found["frameworkVersion"]
    assert found["mainPackages"] == ["cmd/server"]
    assert set(found["profiles"]) == {"local", "single", "distributed"}
    report = build_diagnostics(root)
    assert report["status"] == "passed", report
    assert report["networkAccess"] == "disabled"
    assert toolchain_inspect()["downloads"] == "disabled"
