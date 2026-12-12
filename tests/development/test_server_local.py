import json
import shutil
import subprocess
from pathlib import Path

import pytest

from grea.development.server_go import build_diagnostics
from grea.development.server_local import build


@pytest.mark.skipif(not shutil.which("go"), reason="Go toolchain unavailable")
def test_host_build_records_embedded_input_without_replacing_outputs(tmp_path):
    root = tmp_path/"go"
    root.mkdir()
    (root/"go.mod").write_text("module local.example/companion\n\ngo 1.22\n")
    (root/"banner.txt").write_text("companion\n")
    (root/"main.go").write_text('''package main

import (
\t_ "embed"
\t"fmt"
)

//go:embed banner.txt
var banner string

func main() { fmt.Print(banner) }
''')
    out = tmp_path/"candidate"
    result = build(root, ".", out)
    receipt = json.loads((out/"build.json").read_bytes())
    assert receipt["binary"] == result["binary"]
    assert {entry["path"] for entry in receipt["sourceFiles"]} == {"go.mod", "main.go", "banner.txt"}
    notices = (out/"THIRD_PARTY_NOTICES.txt").read_text(encoding="utf-8")
    assert [m["module"] for m in receipt["notices"]["modules"]] == ["Go standard library and runtime"]
    assert receipt["notices"]["modules"][0]["license"] == "BSD-3-Clause" and "Redistribution and use" in notices
    executable = out/receipt["binary"]["path"]
    assert subprocess.check_output([executable], text=True, timeout=8).strip() == "companion"
    diagnostics = build_diagnostics(root)
    assert diagnostics["status"] == "passed", diagnostics["goToolchain"]
    assert {path.name for path in root.iterdir()} == {"go.mod", "main.go", "banner.txt"}
    with pytest.raises(ValueError, match="new output"):
        build(root, ".", out)
    assert receipt == json.loads((out/"build.json").read_bytes())


def test_notices_list_every_linked_module_and_refuse_a_module_without_license(tmp_path):
    from grea.development.server_local import write_notices
    goroot, licensed, bare = tmp_path/"goroot", tmp_path/"licensed", tmp_path/"bare"
    for d in (goroot, licensed, bare):
        d.mkdir()
    (goroot/"LICENSE").write_text("Redistribution and use ... Neither the name of Google")
    (licensed/"LICENSE").write_text("Mozilla Public License Version 2.0")
    (licensed/"NOTICE.txt").write_text("notice text")
    (bare/"NOTICE").write_text("a notice is not a license")
    staged = tmp_path/"out"
    staged.mkdir()
    binary = staged/"app"
    binary.write_bytes(b"bin")

    def fake(deps):
        def run(*args, timeout=0):
            if args[:2] == ("env", "GOROOT"):
                return str(goroot)
            if args[:2] == ("env", "GOVERSION"):
                return "go1.0"
            if args[0] == "version":
                return "app\n\tpath\texample/app\n\tmod\texample/app\t(devel)\t\n" + "".join(
                    f"\tdep\t{name}\tv1.0.0\th1:x\n" for name, _ in deps)
            return "".join(json.dumps({"Path": name, "Version": "v1.0.0", "Dir": str(d)}) for name, d in deps)
        return run

    result = write_notices(fake([("example.com/licensed", licensed)]), binary, staged)
    assert [(m["module"], m["license"], m["files"]) for m in result["modules"]] == [
        ("Go standard library and runtime", "BSD-3-Clause", ["LICENSE"]),
        ("example.com/licensed", "MPL-2.0", ["LICENSE", "NOTICE.txt"])]
    text = (staged/"THIRD_PARTY_NOTICES.txt").read_text(encoding="utf-8")
    assert "example.com/licensed v1.0.0" in text and "notice text" in text
    with pytest.raises(ValueError, match="example.com/bare"):
        write_notices(fake([("example.com/licensed", licensed), ("example.com/bare", bare)]), binary, staged)


@pytest.mark.skipif(not shutil.which("go"), reason="Go toolchain unavailable")
def test_protocol_tools_report_source_digests_after_cleanup(tmp_path):
    from grea.development.server_go import prepare_protocol_tools
    result = prepare_protocol_tools(tmp_path/"bin")
    if result["status"] == "needs_action":  # module cache without the pinned plugin sources
        pytest.skip(result.get("reason"))
    assert result["status"] == "ready" and len(result["sourceGoModSha256"]) == 64 and len(result["sourceGoSumSha256"]) == 64
    assert {Path(t["path"]).name for t in result["tools"]} == {"protoc-gen-go", "protoc-gen-go-grpc"}


@pytest.mark.skipif(not shutil.which("go"), reason="Go toolchain unavailable")
def test_local_bundle_cross_compiles_and_resolves_bundle_links_inside_the_project(tmp_path):
    root = tmp_path/"go"
    (root/"configs/local").mkdir(parents=True)
    (root/"shared").mkdir()
    (root/"go.mod").write_text("module local.example/companion\n\ngo 1.22\n")
    (root/"main.go").write_text('package main\n\nfunc main() {}\n')
    (root/"configs/local/server.json").write_text('{"profile": "local"}')
    (root/"shared/table.json").write_text('{"rows": []}')
    (root/"configs/local/tables").symlink_to("../../shared", target_is_directory=True)
    result = build(root, ".", tmp_path/"win", platform="windows/amd64", bundle="configs/local")
    out = tmp_path/"win"
    assert result["platform"] == "windows" and result["binary"]["path"] == "go.exe"
    assert (out/"go.exe").read_bytes()[:2] == b"MZ"
    assert not (out/"bundle/tables").is_symlink() and (out/"bundle/tables/table.json").read_text() == '{"rows": []}'
    assert {f["path"] for f in result["bundle"]["files"]} == {"bundle/server.json", "bundle/tables/table.json"}
    assert (out/"THIRD_PARTY_NOTICES.txt").is_file()
    outside = tmp_path/"secret"
    outside.mkdir()
    (root/"configs/local/leak").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="leaves the project"):
        build(root, ".", tmp_path/"mac", platform="darwin/arm64", bundle="configs/local")
    with pytest.raises(ValueError, match="--target"):
        build(root, ".", tmp_path/"ios", platform="ios/arm64", bundle="configs/local")
