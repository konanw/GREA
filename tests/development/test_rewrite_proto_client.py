import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from grea.common import package_root
from grea.development.rewrite.proto_client import ANY, _dispatch, generate
from grea.host.provider_tools import receipt, catalog
from grea.kernel.errors import DevelopmentError

URL = ANY + "demo.v1."
SETTINGS = dict(contract="grea-proto-client-config/1", generated_assembly="Demo.Network.Generated",
                runtime_assembly="Demo.Network", legacy_assembly="Demo.Legacy", port_assembly="Demo.Gameplay",
                legacy_packet="Demo.Legacy.Packet", legacy_body="Demo.Legacy.Body", legacy_header="Demo.Legacy.Head",
                network_port="Demo.Gameplay.IGameNetwork", bundle_type_url=URL + "Bundle",
                reconnect_reads=["state"], contextual_replies=[],
                branches=[dict(cmd=10, variant=0, label="by-id", where={"item_id": [7]}),
                          dict(cmd=11, variant=0, label="quantity-bundle", requires_replies=[11],
                               where_reply={"count": [2]})])
SCHEMA = """syntax = "proto3";
package demo.v1;
import "google/protobuf/any.proto";
message Request { uint64 item_id = 1; uint32 which = 2; Selection selection = 3; }
message Selection { oneof choice { Child child = 1; } }
message Child { int64 amount = 1; }
message Reply { uint32 count = 1; repeated uint32 quantities = 2; }
message Outcome { int32 ret = 1; }
message Bundle { repeated Entry replies = 1; }
message Entry { google.protobuf.Any payload = 1; bool notification = 2; }
"""
CODEC = dict(contract="grea-recovered-codec/1", types={
    "Demo.Legacy.Body": dict(kind="union", cases=[
        dict(value=10, field="Request", type="Demo.Legacy.Request", wire="struct"),
        dict(value=11, field="Reply", type="Demo.Legacy.Reply", wire="struct"),
        dict(value=12, field="Missing", type="Demo.Legacy.Request", wire="struct"),
    ]),
    "Demo.Legacy.Request": dict(kind="struct", status="proved", fields=[
        dict(name="ItemID", wire="u64"), dict(name="Which", wire="u8"),
        dict(name="Selection", wire="union", type="Demo.Legacy.Selection", select="Which")]),
    "Demo.Legacy.Selection": dict(kind="union", status="proved", cases=[
        dict(value=7, field="Child", type="Demo.Legacy.Child", wire="struct")]),
    "Demo.Legacy.Child": dict(kind="struct", status="proved", fields=[dict(name="Amount", wire="i64")]),
    "Demo.Legacy.Reply": dict(kind="struct", status="proved", fields=[
        dict(name="Count", wire="u8"), dict(name="Quantities", wire="u8", array=dict(count="Count", max=4))]),
})
SEMANTICS = dict(schema_version=1, requests=[
    dict(cmd=10, legacy_member="Request", status="standard_execute",
         target=dict(route="ClientFrame.execute", kind="buy", expected_revision="absent",
                     payload_type_url=URL + "Request", initial_view_type_url=URL + "Bundle",
                     result_type_url=URL + "Outcome", read_recovery=[dict(kind="state", query_type_url=None)]),
         legacy_replies=[dict(cmd=11)], notify_cmds=[11]),
    dict(cmd=12, legacy_member="Missing", status="recovered_request_unserved", target=None,
         legacy_replies=[], notify_cmds=[]),
], legacy_replies_by_cmd={"11": dict(name="Reply", type_url=URL + "Reply")},
    overloads=[dict(legacy_cmd=10, direction="request", variants=[dict(kind="buy", condition="item_id=7")]),
               dict(legacy_cmd=11, request_cmd=10, direction="response",
                    variants=[dict(kind="buy", condition="count=2 in bundled reply")])])


def write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_changed_schema_number_makes_an_explicit_stub():
    messages = {
        "demo.v1.Request": {"item_id": (4, "UINT64", False, None, False),
                            "which": (2, "UINT32", False, None, False),
                            "selection": (3, "MESSAGE", False, "demo.v1.Selection", False)},
        "demo.v1.Reply": {"count": (1, "UINT32", False, None, False),
                          "quantities": (2, "UINT32", True, None, False)},
        "demo.v1.Outcome": {}, "demo.v1.Bundle": {},
    }
    requests, replies, gaps, _ = _dispatch(SEMANTICS, CODEC, messages, SETTINGS)
    assert [r["status"] for r in requests] == ["stub", "stub"]
    assert "field number" in requests[0]["reason"]
    assert "recovered_request_unserved" in requests[1]["reason"]
    assert [r["cmd"] for r in replies] == [11]
    assert gaps == []


def test_descriptors_accept_windows_line_endings(tmp_path, monkeypatch):
    """protoc --decode writes text-mode stdout, so on Windows every line ends with CRLF."""
    protoc = shutil.which("protoc")
    if not protoc or subprocess.check_output([protoc, "--version"], text=True).strip() != "libprotoc 34.1":
        pytest.skip("protoc 34.1 is required")
    from grea.development.rewrite import proto_client

    real = subprocess.run

    def windows_text_mode(argv, *args, **kwargs):
        run = real(argv, *args, **kwargs)
        if any(str(arg).startswith("--decode=") for arg in argv):
            # Windows already writes CRLF; elsewhere the test turns every line ending into CRLF.
            run.stdout = run.stdout.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        return run

    monkeypatch.setattr(proto_client.subprocess, "run", windows_text_mode)
    (tmp_path / "proto").mkdir()
    (tmp_path / "proto" / "demo.proto").write_text(SCHEMA, encoding="utf-8")
    roots = [tmp_path / "proto", package_root() / "tools/server-go/framework/api"]
    stage = tmp_path / "stage"
    (stage / "Generated").mkdir(parents=True)
    files, reflections, messages = proto_client._descriptors(
        proto_client._protoc(protoc), roots, proto_client._schemas(roots, ["demo.proto"]), stage, stage / "Generated")
    assert files["demo.proto"] == roots[0] / "demo.proto"
    assert "Demo.V1.DemoReflection" in reflections
    assert messages["demo.v1.Request"]["item_id"] == (1, "UINT64", False, None, False)
    assert messages["demo.v1.Reply"]["quantities"] == (2, "UINT32", True, None, False)


def test_bridge_generates_missing_payload_and_keeps_native_routes(tmp_path):
    protoc = shutil.which("protoc")
    if not protoc or subprocess.check_output([protoc, "--version"], text=True).strip() != "libprotoc 34.1":
        pytest.skip("protoc 34.1 is required")
    if not all(receipt(catalog()[name]) for name in
               ("google-protobuf-csharp", "system-runtime-compilerservices-unsafe")):
        pytest.skip("locked C# protobuf libraries must be cached")

    codec = json.loads(json.dumps(CODEC))
    codec["types"]["Demo.Legacy.Body"]["cases"][-1]["type"] = "Demo.Legacy.OtherRequest"
    codec["types"]["Demo.Legacy.OtherRequest"] = dict(kind="struct", status="proved", fields=[
        dict(name="Number", wire="u64"),
    ])
    settings = dict(SETTINGS, adapter_assembly="Demo.GameAdapter", bridge=dict(
        kind_prefix="legacy/", package="demo.v1", go_package="demo.local/protocol", outcome_type_url=URL + "Outcome"))
    (tmp_path / "demo.proto").write_text(SCHEMA)
    framework = package_root() / "tools/server-go/framework/api"
    output = tmp_path.parent / (tmp_path.name + "-output")
    generate(write(tmp_path / "semantics.json", SEMANTICS), write(tmp_path / "codec.json", codec),
             write(tmp_path / "settings.json", settings), [tmp_path, framework], ["demo.proto"], output, executable=protoc)

    report = json.loads((output / "receipt.json").read_text())
    assert report["coverage"]["stubs"] == 0
    assert [(row["cmd"], row["kind"], row["payload"]) for row in report["requests"]] == [
        (10, "buy", URL + "Request"), (12, "legacy/12", URL + "OtherRequest"),
    ]
    assert "uint64 number = 1;" in (output / "demo/v1/bridge_payloads.proto").read_text()
    runtime = json.loads((output / "Runtime/Demo.Network.asmdef").read_text())
    adapter = json.loads((output / "Adapter/Demo.GameAdapter.asmdef").read_text())
    assert "Demo.Legacy" not in runtime["references"]
    assert "Demo.Legacy" in adapter["references"]
    assert (output / "Adapter/StandardGameSession.cs").is_file()


def test_toolchain_and_client_runtime(tmp_path, monkeypatch):
    protoc = shutil.which("protoc")
    if not protoc or subprocess.check_output([protoc, "--version"], text=True).strip() != "libprotoc 34.1":
        pytest.skip("protoc 34.1 is required")
    dotnet = os.environ.get("GREA_TEST_DOTNET") or shutil.which("dotnet")
    if not dotnet or not any(row.startswith("8.") for row in subprocess.check_output([dotnet, "--list-sdks"], text=True).splitlines()):
        pytest.skip(".NET 8 SDK is required")
    libraries = {name: receipt(catalog()[name]) for name in
                 ("google-protobuf-csharp", "system-runtime-compilerservices-unsafe")}
    if not all(libraries.values()):
        pytest.skip("locked C# protobuf libraries must be cached")
    monkeypatch.setattr("grea.development.rewrite.proto_client.resolve", libraries.__getitem__)

    proto = tmp_path / "proto"
    proto.mkdir()
    (proto / "demo.proto").write_text(SCHEMA)
    framework = package_root() / "tools/server-go/framework/api"
    args = (write(tmp_path / "semantics.json", SEMANTICS), write(tmp_path / "codec.json", CODEC),
            write(tmp_path / "settings.json", SETTINGS), [proto, framework], ["demo.proto"])
    first, second = tmp_path / "first", tmp_path / "second"
    generate(*args, first, executable=protoc)
    generate(*args, second, executable=protoc)
    assert (first / "receipt.json").read_bytes() == (second / "receipt.json").read_bytes()
    report = json.loads((first / "receipt.json").read_text())
    assert report["coverage"] == dict(total=2, generated=1, stubs=1, typedRejection=0, replies=1, replyGaps=0)
    assert all((first / file).read_bytes() == (second / file).read_bytes() for file in report["files"])
    with pytest.raises(DevelopmentError, match="new directory"):
        generate(*args, first, executable=protoc)

    # Build and execute the public surfaces with the same generated library.
    harness = tmp_path / "harness"
    harness.mkdir()
    shutil.copyfile(Path(__file__).with_name("proto_client_fixture.cs"), harness / "Program.cs")
    (harness / "global.json").write_text('{"sdk":{"version":"8.0.100","rollForward":"latestFeature"}}')
    (harness / "Harness.csproj").write_text("""<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType><TargetFramework>net8.0</TargetFramework>
    <NuGetAudit>false</NuGetAudit><RestoreSources></RestoreSources>
  </PropertyGroup>
  <ItemGroup>
    <Compile Include="../first/Generated/**/*.cs" />
    <Compile Include="../first/Runtime/*.cs" />
    <Reference Include="Google.Protobuf"><HintPath>../first/Plugins/Google.Protobuf.dll</HintPath></Reference>
  </ItemGroup>
</Project>""")
    process = subprocess.run([dotnet, "run", "--project", harness / "Harness.csproj", "--nologo"],
                             cwd=harness, check=False, capture_output=True, text=True, timeout=120)
    assert process.returncode == 0, process.stdout + process.stderr
    assert "protocol contract passed" in process.stdout
