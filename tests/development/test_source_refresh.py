"""Offline CLI tests with a sealed synthetic replay and an edited Unity source layer."""
import contextlib
import io
import json

import pytest

from grea.kernel.errors import DevelopmentError

from grea.commands.interface import route
from grea.development import source_refresh
from grea.kernel.io import encoded, sha, write_json
from grea.recovery.unity.unity_editable_bindings import stable_guid

SCRIPTS = "Assets/Game/Scripts"
GUID = b"fileFormatVersion: 2\nguid: 0123456789abcdef0123456789abcdef\n"


def pin(path):
    return {"path": str(path), "sha256": sha(path.read_bytes())}


def invoke(action, path, out):
    key = "request" if action == "plan" else "plan"
    stream = io.StringIO()
    with contextlib.redirect_stdout(stream):
        code = route(["project", "refresh-unity-sources-" + action, "--" + key, str(path),
                      "--expected-" + key, pin(path)["sha256"], "--out", str(out)])
    return code, json.loads(stream.getvalue())


def put(root, path, raw):
    path = root / path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw if isinstance(raw, bytes) else raw.encode())
    return path


def seal(root, sources, methods):
    scope = {"mode": "all"}
    metadata_hash = "a" * 64
    source = root / "source.json"
    write_json(source, {"metadata": {"sha256": metadata_hash}})
    export = root / "export.json"
    write_json(export, {"scope": scope, "sourceRequest": {**pin(source), "path": source.name}})
    kit = root / "inputs.json"
    write_json(kit, {"exportRequest": {**pin(export), "path": export.name}})
    replay = root / "Replay"
    raw_hashes = {}
    for path, text in sources.items():
        target = "Candidates/Demo/" + path
        path = put(replay, "Corpus/" + target, text)
        raw_hashes[target] = pin(path)["sha256"]
    compact, corpus = [], []
    for index, name, status in methods:
        target = "Candidates/Demo/Mixed.cs"
        member = dict(assembly="Demo", name=name, typeIndex=0, metadataMethodIndex=index,
                      token=f"0x{0x06000001 + index:08x}", status=status)
        compact.append(dict(member, candidate=target))
        corpus.append(dict(member, type="Mixed", target=dict(path=target, sha256=raw_hashes[target])))
    ledger = put(replay, "Corpus/methods.jsonl", "".join(json.dumps(row) + "\n" for row in corpus))
    compact = put(replay, "methods.jsonl", "".join(json.dumps(row) + "\n" for row in compact))
    write_json(replay / "Corpus/corpus.json", {"catalogPins": {"methods.jsonl": pin(ledger)["sha256"]}})
    receipt = replay / "replay.json"
    write_json(receipt, dict(status="ok", remainingErrors=0, missingAssemblies=[], inputSha256=pin(kit)["sha256"],
                            candidatesSha256=sha(encoded(raw_hashes)), scopeIdentity=sha(encoded([metadata_hash, scope])),
                            compileSources=dict(portableSha256=sha(encoded(sorted(("Corpus/" + p, d)
                                                                                 for p, d in raw_hashes.items())))),
                            binaries=[{"name": "Demo"}], corpus="Corpus/corpus.json",
                            methods={**pin(compact), "path": compact.name}))
    return dict(receipt=pin(receipt), inputs=pin(kit), methods=pin(ledger), candidates=str(replay / "Corpus/Candidates"))


def body(field, constructor, complete, partial, local_extra=""):
    return ("class Mixed {\n"
            f"    int field {field};\n"
            f"    Mixed() {{ field = {constructor}; }}\n"
            f"    int Complete() {{ return {complete}; }}\n"
            f"    int Partial() {{ return {partial}; }}\n{local_extra}"
            "}\n")


@pytest.fixture
def fixture(tmp_path):
    project = tmp_path / "Project"
    scripts = project / SCRIPTS / "Demo"
    (project / "ProjectSettings").mkdir(parents=True)
    write_json(project / "Analysis/Readback/unity-source-assembly.json",
               dict(operation="assemble-unity-sources", scriptsRoot=SCRIPTS,
                    metadataSha256="a" * 64, assemblies={"Demo": {}}))
    slot = put(project, "SourceRecovery/Add.cs.meta",
               GUID.replace(b"0123456789abcdef0123456789abcdef", b"ab" * 16))
    write_json(project / "Analysis/unity-code-quarantine.json",
               dict(providerCode=[dict(source="Assets/Scripts/Demo/Slot.cs",
                                       preserved=str(slot.relative_to(project)).removesuffix(".meta"))]))
    common = dict(old=dict(Bulk="class Bulk { int n = 1; }", Gone="class Gone {}", Hold="class Hold {}"),
                  new=dict(Bulk="class Bulk { int n = 2; }", Add="class Add {}", Slot="class Slot {}", Hold="class Hold {}"))
    old = {key + ".cs": raw for key, raw in common["old"].items()}
    new = {key + ".cs": raw for key, raw in common["new"].items()}
    old["Mixed.cs"] = body("", 0, 0, 0)
    new["Mixed.cs"] = body("= 2", 2, 2, 2, "    int ReplayOnly() => 6;\n")
    local = dict(old, **{"Mixed.cs": body("= 1", 1, 1, 1, "    int LocalOnly() => 4;\n"),
                         "Hold.cs": "class Hold { int onlyLocal; }", "Private.cs": "class Private {}"})
    for i, (path, data) in enumerate(local.items()):
        put(scripts, path, data)
        put(scripts, path + ".meta", GUID.replace(b"0123456789abcdef0123456789abcdef", f"{i+1:032x}".encode()))
    put(scripts, "Demo.asmdef", '{"name":"Demo"}')
    methods = [(0, "Complete", "partial_body"), (1, "Partial", "partial_body"), (2, ".ctor", "partial_body")]
    new_methods = [(0, "Complete", "matched_nonempty"), (1, "Partial", "partial_body"), (2, ".ctor", "matched_nonempty")]
    local_layer = tmp_path / "local.json"
    write_json(local_layer, dict(schemaVersion=1, files=[], members=[
        dict(path="Demo/Mixed.cs", sha256=pin(scripts / "Mixed.cs")["sha256"],
             reason="Reviewed UI constructor", metadataMethodIndex=2),
    ]))
    request = tmp_path / "request.json"
    write_json(request, dict(schemaVersion=1, project=str(project), scriptsRoot=SCRIPTS, assemblies=["Demo"],
                             old=seal(tmp_path / "old", old, methods), new=seal(tmp_path / "new", new, new_methods),
                             localLayer=pin(local_layer)))
    return project, scripts, request, tmp_path / "Plan"


def test_source_refresh_plan_and_apply(fixture, tmp_path):
    project, scripts, request, out = fixture
    initial = source_refresh.inventory(project / SCRIPTS, ["Demo"])
    code, receipt = invoke("plan", request, out)
    assert code == 0, receipt
    assert source_refresh.inventory(project / SCRIPTS, ["Demo"]) == initial
    code, _ = invoke("plan", request, tmp_path / "IdenticalPlan")
    assert code == 0
    assert (out / "plan.json").read_bytes() == (tmp_path / "IdenticalPlan/plan.json").read_bytes()
    plan = json.loads((out / "plan.json").read_text())
    assert plan["counts"] == dict(add=2, delete=1, merge=1, replace=1, retain=2)
    code, receipt = invoke("apply", out / "plan.json", tmp_path / "Applied")
    assert code == 0, receipt
    assert source_refresh.inventory(project / SCRIPTS, ["Demo"]) == source_refresh.snapshot(plan, "after")
    assert not (project / ".grea-source-refresh").exists()
    assert not (scripts / "Gone.cs.meta").exists()
    merged = (scripts / "Mixed.cs").read_text()
    assert "int field = 1;" in merged
    assert "Mixed() { field = 1; }" in merged
    assert "Complete() { return 2; }" in merged
    assert "Partial() { return 1; }" in merged
    assert "int LocalOnly() => 4;" in merged and "int ReplayOnly() => 6;" in merged
    assert stable_guid(f"{SCRIPTS}/Demo/Add.cs").encode() in (scripts / "Add.cs.meta").read_bytes()
    assert b"ab" * 16 in (scripts / "Slot.cs.meta").read_bytes()
    decisions = json.loads((tmp_path / "Applied/receipt.json").read_text())["members"][0]["decisions"]
    assert {d["reason"] for d in decisions} >= {"matched-incoming", "keep-local-overlap", "declared-local-member"}


def test_source_refresh_rejects_file_conflict(fixture, tmp_path):
    _, scripts, request, out = fixture
    put(scripts, "Add.cs", "class Different {}")
    code, receipt = invoke("plan", request, out)
    assert code == 3, receipt
    assert json.loads((out / "plan.json").read_text())["conflicts"] == [
        dict(path="Demo/Add.cs", reason="incompatible-file-add-or-delete"),
    ]
    code, _ = invoke("apply", out / "plan.json", tmp_path / "Rejected")
    assert code == 3
    assert (scripts / "Add.cs").read_text() == "class Different {}"


@pytest.mark.parametrize("what", ["project", "stage", "plan"])
def test_source_refresh_rejects_stale_hash(fixture, tmp_path, what):
    _, scripts, request, out = fixture
    code, receipt = invoke("plan", request, out)
    assert code == 0, receipt
    plan = out / "plan.json"
    original = pin(plan)["sha256"]
    if what == "project":
        put(scripts, "Hold.cs", "class Changed {}")
    elif what == "stage":
        put(out / "Scripts/Demo", "Bulk.cs", "class Changed {}")
    else:
        plan.write_bytes(plan.read_bytes() + b"\n")
    with pytest.raises(DevelopmentError, match="differs|Demo/"):
        source_refresh.apply(plan, original, tmp_path / "Rejected")
    assert (scripts / "Bulk.cs").read_text() == "class Bulk { int n = 1; }"
    assert not (scripts / "Add.cs").exists()


def test_source_refresh_rolls_back_failed_install(fixture, tmp_path, monkeypatch):
    project, scripts, request, out = fixture
    code, receipt = invoke("plan", request, out)
    assert code == 0, receipt
    starting = source_refresh.inventory(project / SCRIPTS, ["Demo"])
    install = source_refresh.install

    def broken(path, source, digest, mode, created):
        if path == scripts / "Bulk.cs":
            raise OSError("synthetic write error")
        install(path, source, digest, mode, created)

    monkeypatch.setattr(source_refresh, "install", broken)
    txn = tmp_path / "Rollback"
    code, receipt = invoke("apply", out / "plan.json", txn)
    assert code != 0, receipt
    assert json.loads((txn / "journal.json").read_text())["status"] == "rolled_back"
    assert source_refresh.inventory(project / SCRIPTS, ["Demo"]) == starting
    assert not (project / ".grea-source-refresh").exists()


def test_member_merge_blocks_incompatible_structure_and_directives():
    baseline = "class Mixed { int Value() => 0; }"
    local = "class Mixed : Left { int Value() => 1; }"
    incoming = "class Mixed : Right { int Value() => 2; }"

    def job(path, old, ours, theirs):
        return dict(path=path, baseline=old, local=ours, incoming=theirs,
                    oldMethods=[], newMethods=[], protected=[])

    def conditional(text):
        return "#if UNITY_EDITOR\n" + text + "\n#endif\n"

    structure, directives = source_refresh.merge_members([
        job("Shape.cs", baseline, local, incoming),
        job("Defines.cs", conditional(baseline), conditional(local), conditional(incoming)),
    ])
    assert structure["text"] is None and directives["text"] is None
    assert "non-member declaration" in structure["conflicts"][0]["detail"]
    assert "Preprocessor directives" in directives["conflicts"][0]["detail"]
