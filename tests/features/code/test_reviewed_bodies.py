import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from grea.features.code.reviewed_bodies import apply, collect, export_scoped, packages
from grea.kernel.io import sha
from grea.recovery.code.gap_catalog import families
from grea.recovery.code.wasm.corpus_replay import hash_file
from recovery.code.wasm.test_candidate_corpus import corpus_request

ROSLYN = pytest.mark.skipif(not shutil.which("dotnet"), reason=".NET SDK required for C# syntax")
WABT = pytest.mark.skipif(not shutil.which("wasm2wat"), reason="WABT required for static WAT view")


def pin(path):
    return dict(path=path.name, sha256=hash_file(path))


def dump(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return pin(path)


def args(tmp, action, spec, **options):
    manifest = tmp / f"{action}.json"
    return SimpleNamespace(manifest=manifest,
                           expected_manifest=dump(manifest, dict(schemaVersion=1, **spec))["sha256"],
                           output=tmp / action, **options)


def method(i, name="Read", **values):
    return dict(dict(metadataMethodIndex=i, typeIndex=0, status="partial_body",
                     type="Example.Node", assembly="Game", name=name), **values)


def ledger(tmp, *rows):
    path = tmp / "methods.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return pin(path)


def reviewed(tmp, index, body, evidence="Reviewed statements", **extra):
    body_path = tmp / f"{index}-body.cs.txt"
    body_path.write_text(body, encoding="utf-8")
    evidence_path = tmp / f"{index}-evidence.md"
    evidence_path.write_text(evidence, encoding="utf-8")
    return dict(metadataMethodIndex=index, body=pin(body_path), evidence=[pin(evidence_path)], **extra)


def test_gap_families_uses_root_blockers_and_rejects_changed_ledger(tmp_path):
    failure = [dict(pattern="some-subpattern", reason="Unproved source field offset 4"),
               dict(pattern="typed-object-ir", partialBody=dict(gaps=[
                   dict(root=True, reason="Open parameter at 42"),
                   dict(root=False, reason="call target is not uniquely bound"),
                   dict(root=True, reason="Open parameter at 42"),
               ]))]
    methods = ledger(tmp_path, method(1, failure=failure),
                     method(2, status="unrestored_body", failure="numeric operand at 0x2"),
                     method(3, status="matched_nonempty"))
    a = args(tmp_path, "families", dict(methods=methods))
    assert families(a)["families"] == {
        "generics": {"methodReasonPairs": 1, "distinctReasons": 1},
        "typing": {"methodReasonPairs": 1, "distinctReasons": 1},
    }
    reason = json.loads((a.output / "typing.json").read_text())["reasons"][0]
    assert reason["reason"] == "numeric operand at 0xN"
    a.output = tmp_path / "stale"
    (tmp_path / methods["path"]).write_text(json.dumps(method(1)) + "\n")
    with pytest.raises(ValueError, match="fingerprint mismatch"):
        families(a)
    assert not a.output.exists()


@ROSLYN
@WABT
def test_gap_packages_binds_shared_instance_and_pins_generated_context(tmp_path):
    corpus_request(tmp_path)
    source_path = tmp_path / "source-request.json"
    source = json.loads(source_path.read_text())
    segment = source["segments"][0]["sha256"]
    dump_path = tmp_path / source["dump"]["path"]
    dump_path.write_text(dump_path.read_text().replace(
        "// RVA: 0x2 Offset: 0x2\npublic void .ctor() { }",
        "// RVA: -1 Offset: -1\npublic void .ctor() { }\n/* GenericInstMethod :\n"
        "|-RVA: 0x2 Offset: 0x2 VA: 0x2\n|-Node<object>..ctor\n*/"), newline="\n")
    source["dump"] = pin(dump_path)
    script = tmp_path / "Node.cs"
    script.write_text("namespace Example; class Node { public Node() {} "
                      "public object Value { get { return null; } } }")
    a = args(tmp_path, "packages", dict(
        corpusRoot=".", methods=ledger(tmp_path,
            method(0, "get_Value", target=pin(script), sourceBody=dict(
                segmentSha256=segment, sha256=sha(bytes.fromhex("0020002802080b")))),
            method(2, ".ctor", target=pin(script))),
        sourceRequest=dump(source_path, source), methodIndices=[0, 2]))
    # Output is a sibling of the declared corpus root.
    root = tmp_path / "corpus"
    root.mkdir()
    script.rename(root / script.name)
    spec = json.loads(a.manifest.read_text())
    spec["corpusRoot"] = root.name
    a.expected_manifest = dump(a.manifest, spec)["sha256"]
    stats = packages(a)
    assert stats["sourceBodies"] == {"direct": 1, "shared-generic": 1}
    assert stats["currentLocated"] == 2
    assert "i32.load" in (a.output / "0/body.wat.txt").read_text()
    assert "public Node() {}" in (a.output / "2/current.cs").read_text()
    assert "shared generic instantiation body at RVA 0x2" in (a.output / "2/body.wat.txt").read_text()
    assert set(stats["packages"][0]["files"]) == {
        "task.md", "dump.cs", "current.cs", "owner.cs", "body.wat.txt", "package.json"}
    a.output = tmp_path / "invalid"
    a.expected_manifest = dump(a.manifest, dict(spec, methodIndices=[99]))["sha256"]
    with pytest.raises(ValueError, match="without a candidate gap"):
        packages(a)
    assert not a.output.exists()


@ROSLYN
def test_apply_reviewed_constructors_overload_and_attributed_field(tmp_path):
    root = tmp_path / "original"
    root.mkdir()
    script = root / "Node.cs"
    before = '''namespace Example;
class Node : Parent {
    [FieldAttr(1)] private readonly int @state;
    public Node() : base(Fail("GREA unrecovered base constructor 1")) {
        if (false) { throw new System.NotSupportedException("GREA unrecovered source method 1"); }
    }
    public Node(int key) { throw new System.NotSupportedException("GREA unrecovered source method 2"); }
    public Node(string key) {
        // Existing partly recovered body containing braces in a string.
        var message = "}";
    }
    public int Read(int value) { return 0; }
    public int Read(string value) { return 0; }
    class Nested { public int Read(string value) { return 0; } }
}
'''
    script.write_bytes(b"\xef\xbb\xbf" + before.replace("\n", "\r\n").encode())
    evidence = '| Statement | Evidence |\n| `[FieldAttr(1)] private readonly int @state = 7;` | writes field |'
    initializer = tmp_path / "init.txt"
    initializer.write_text(": base(Choose(7))")
    target = pin(script)
    methods = ledger(tmp_path, *(method(i, ".ctor") for i in (1, 2, 3)), method(4))
    reviews = [reviewed(tmp_path, 1, "", evidence, target=target, initializer=pin(initializer)),
               reviewed(tmp_path, 2, "        Open(key);\n", target=target, initializer=pin(initializer)),
               reviewed(tmp_path, 3, "        Store(key);", target=target, initializer=pin(initializer),
                        declaration="public Node(string key)"),
               reviewed(tmp_path, 4, "        return 31;", target=target,
                        declaration="public int Read(string value)")]
    a = args(tmp_path, "apply", dict(methods=methods, scriptsRoot=root.name, reviews=reviews))
    receipt = apply(a)
    assert receipt["applied"] == 4 and receipt["fieldInitializers"] == 1
    data = (a.output / "Scripts/Node.cs").read_bytes()
    assert data.startswith(b"\xef\xbb\xbf") and b"\r\n" in data
    text = data.decode("utf-8-sig")
    assert text.count(": base(Choose(7))") == 3
    assert "state = 7;" in text and "[FieldAttr(1)]" in text
    assert "Read(int value) { return 0; }" in text
    assert "class Nested { public int Read(string value) { return 0; } }" in text
    assert "return 31;" in text and "GREA unrecovered" not in text
    assert script.read_text(encoding="utf-8-sig") == before

    a.output = tmp_path / "ambiguous"
    reviews[-1].pop("declaration")
    a.expected_manifest = dump(a.manifest, dict(schemaVersion=1, methods=methods, scriptsRoot=root.name,
                                              reviews=reviews))["sha256"]
    with pytest.raises(ValueError, match="ambiguous member"):
        apply(a)
    assert not a.output.exists()

    a.output = tmp_path / "bad-initializer"
    reviews[-1]["declaration"] = "public int Read(string value)"
    initializer.write_text(": base(7) {} public void Extra()")
    reviews[0]["initializer"] = pin(initializer)
    reviews[1]["initializer"] = pin(initializer)
    reviews[2]["initializer"] = pin(initializer)
    a.expected_manifest = dump(a.manifest, dict(schemaVersion=1, methods=methods, scriptsRoot=root.name,
                                              reviews=reviews))["sha256"]
    with pytest.raises(ValueError, match="Invalid constructor initializer"):
        apply(a)
    assert not a.output.exists()


@ROSLYN
def test_collect_keeps_pins_and_recipe_chain_and_reports_unbound_methods(tmp_path):
    original = corpus_request(tmp_path)
    export = pin(Path(original.manifest))
    source_path = tmp_path / "source-request.json"
    source = pin(source_path)
    segment = json.loads(source_path.read_text())["segments"][0]
    body_hash = sha(bytes.fromhex("0020002802080b"))
    recipe = dump(tmp_path / "recipe.json", dict(schemaVersion=1, exportRequest=export, compilation={}))
    items = [reviewed(tmp_path, 0, "return null;"), reviewed(tmp_path, 1, "return;")]
    methods = ledger(tmp_path, method(0, "get_Value", sourceBody=dict(segmentSha256=segment["sha256"],
                                                                      sha256=body_hash)),
                     method(1, "set_Value"))
    spec = dict(methods=methods, sourceRequest=source, recipe=recipe, reviews=items)
    a = args(tmp_path, "collect", spec)
    receipt = collect(a)
    assert receipt["added"] == [0] and receipt["status"] == "partial"
    assert receipt["skipped"][0]["reason"] == "no-independent-source-body"
    actual = json.loads((a.output / "source.json").read_text())
    candidate = actual["reviewedMethods"][0]
    assert candidate["bodySha256"] == body_hash
    for file in [candidate["body"], *candidate["evidence"]]:
        assert hash_file(a.output / file["path"]) == file["sha256"]
    assert json.loads((a.output / "export.json").read_text())["sourceRequest"] == receipt["sourceRequest"]
    assert json.loads((a.output / "recipe.json").read_text())["exportRequest"] == receipt["exportRequest"]
    assert hash_file(source_path) == source["sha256"]
    a.output = tmp_path / "duplicate"
    a.expected_manifest = dump(a.manifest, dict(dict(schemaVersion=1, **spec), reviews=items + items[:1]))["sha256"]
    with pytest.raises(ValueError, match="Duplicate reviewed method"):
        collect(a)
    assert not a.output.exists()

    wrong = ledger(tmp_path, method(0, "get_Value", sourceBody=dict(
        segmentSha256=segment["sha256"], sha256="a" * 64)), method(1, "set_Value"))
    a.output = tmp_path / "wrong-source-body"
    a.expected_manifest = dump(a.manifest, dict(dict(schemaVersion=1, **spec), methods=wrong))["sha256"]
    with pytest.raises(ValueError, match="source body fingerprint differs"):
        collect(a)
    assert not a.output.exists()


def test_scope_exports_original_corpus_and_removes_outside_reviews(tmp_path):
    original = corpus_request(tmp_path)
    req = json.loads(Path(original.manifest).read_text())
    source_path = tmp_path / req["sourceRequest"]["path"]
    source = json.loads(source_path.read_text())
    item = reviewed(tmp_path, 0, "return null;")
    source["reviewedMethods"] = [dict(item, moduleSha256="0" * 64, bodySha256="1" * 64)]
    req["sourceRequest"] = dump(source_path, source)
    original.expected_manifest = dump(Path(original.manifest), req)["sha256"]
    original.type_index, original.drop_reviews, original.jobs = [0], True, 1
    result = export_scoped(original)
    assert result["droppedReviews"] == 1 and result["keptReviews"] == 0
    assert result["statuses"] == {"matched_nonempty": 2, "matched_original_noop": 1}
    assert result["types"] == [0] and result["gapSites"] == 0
    original.output = tmp_path / "bad"
    original.type_index = [1]
    with pytest.raises(ValueError, match="outside the permitted"):
        export_scoped(original)
    assert not Path(original.output).exists()


@ROSLYN
def test_objdump_package_checks_direct_function_index(tmp_path):
    corpus_request(tmp_path)
    source_path = tmp_path / "source-request.json"
    segment = json.loads(source_path.read_text())["segments"][0]["sha256"]
    methods = ledger(tmp_path, method(0, "get_Value", sourceBody=dict(
        segmentSha256=segment, sha256=sha(bytes.fromhex("0020002802080b")))))
    folder = tmp_path / "0"
    folder.mkdir()
    (folder / "body.cs.txt").write_text("return null;")
    (folder / "evidence.md").write_text("Reviewed source.")
    wat = folder / "body.wat.txt"
    for function in (0, 1):
        wat.write_text(f"00002a func[{function}] <source>:\n")
        files = {path.name: hash_file(path) for path in folder.iterdir()}
        item = dict(metadataMethodIndex=0, package=dict(path=folder.name, files=files))
        a = args(tmp_path, f"objdump-{function}", dict(methods=methods, sourceRequest=pin(source_path), reviews=[item]))
        if function == 0:
            assert collect(a)["added"] == [0]
        else:
            with pytest.raises(ValueError, match="source body fingerprint differs"):
                collect(a)
            assert not a.output.exists()


@pytest.fixture
def shared_constructor(tmp_path):
    import struct

    export = corpus_request(tmp_path)
    export_spec = json.loads(Path(export.manifest).read_text())
    source_path = tmp_path / export_spec["sourceRequest"]["path"]
    source = json.loads(source_path.read_text())
    metadata_path = tmp_path / source["metadata"]["path"]
    raw = bytearray(metadata_path.read_bytes())
    # Make Node<T> a real generic TypeDef in the synthetic v29 metadata.
    strings, size = struct.unpack_from("<II", raw, 8 + 2 * 8)
    names = raw[strings:strings + size] + b"Node`1\0T\0"
    struct.pack_into("<II", raw, 8 + 2 * 8, len(raw), len(names))
    raw.extend(names)
    struct.pack_into("<II", raw, 8 + 12 * 8, len(raw), 16)
    raw.extend(struct.pack("<iIhhHH", 0, size + 7, -1, 0, 0, 0))
    struct.pack_into("<II", raw, 8 + 14 * 8, len(raw), 16)
    raw.extend(struct.pack("<iiii", 0, 1, 0, 0))
    owner = struct.unpack_from("<I", raw, 8 + 19 * 8)[0]
    struct.pack_into("<I", raw, owner, size)
    struct.pack_into("<i", raw, owner + 24, 0)
    metadata_path.write_bytes(raw)
    source["metadata"] = pin(metadata_path)
    dump_path = tmp_path / source["dump"]["path"]
    dump_path.write_text(dump_path.read_text().replace("class Node ", "class Node<T> ").replace(
        "// RVA: 0x2 Offset: 0x2\npublic void .ctor() { }",
        "// RVA: -1 Offset: -1\npublic void .ctor() { }\n/* GenericInstMethod :\n"
        "|-RVA: 0x2 Offset: 0x2 VA: 0x2\n|-Node<object>..ctor\n*/"), newline="\n")
    source["dump"] = pin(dump_path)
    initializer = tmp_path / "initializer.txt"
    initializer.write_text(": base()")
    binding = dict(slot=2, instance="Node<object>..ctor", functionIndex=2,
                   moduleSha256=source["segments"][0]["sha256"], bodySha256=sha(bytes.fromhex("000b")))
    return export_spec, source_path, source, binding, initializer


@ROSLYN
def test_collect_and_replay_shared_constructor_with_member_edits(tmp_path, shared_constructor):
    export_spec, source_path, source, binding, initializer = shared_constructor
    evidence = "| `private object backing = new object();` | original field write |"
    item = reviewed(tmp_path, 2, "        System.GC.KeepAlive(this);", evidence, sourceBinding=binding,
                    initializer=pin(initializer), declaration="public Node()", compact=True)
    spec = dict(methods=ledger(tmp_path, method(2, ".ctor", type="Example.Node`1")),
                sourceRequest=dump(source_path, source), reviews=[item])
    a = args(tmp_path, "collect-shared", spec)
    result = collect(a)
    assert result["added"] == [2] and not result["skipped"]
    collected_source = a.output / "source.json"
    export_spec["sourceRequest"] = dict(path=str(collected_source), sha256=hash_file(collected_source))
    scoped = args(tmp_path, "scoped", {k: v for k, v in export_spec.items() if k != "schemaVersion"},
                  type_index=[0], jobs=1, drop_reviews=False)
    result = export_scoped(scoped)
    assert result["corpus"]["blockedBatches"] == 0
    assert result["statuses"]["reviewed_body"] == 1
    candidate, = (scoped.output / "corpus/Candidates/Game/Example").glob("*.cs")
    text = candidate.read_text()
    assert "public Node() : base() { System.GC.KeepAlive(this); }" in text
    assert "backing = new object();" in text
    assert "GREA unrecovered source method 2" not in text

    for key, value, diagnostic in [
        ("bodySha256", "0" * 64, "source body fingerprint differs"),
        ("functionIndex", 0, "source body fingerprint differs"),
        ("instance", "Node<string>..ctor", "do not belong to this declaration"),
    ]:
        item["sourceBinding"] = dict(binding, **{key: value})
        bad = args(tmp_path, f"bad-{key}", spec)
        with pytest.raises(ValueError, match=diagnostic):
            collect(bad)
        assert not bad.output.exists()

    original_collected = collected_source.read_text()
    for filename in ("initializer", "evidence", "body"):
        broken = json.loads(original_collected)
        review = broken["reviewedMethods"][0]
        invalid = dict(path=review["body"]["path"], sha256="0" * 64)
        if filename == "initializer":
            review["memberEdit"][filename] = invalid
        elif filename == "evidence":
            review[filename] = [invalid]
        else:
            review[filename] = invalid
        broken_source = dump(collected_source, broken)
        broken_export = dict(export_spec, sourceRequest=dict(broken_source, path=str(collected_source)))
        bad = args(tmp_path, f"replay-bad-{filename}", {k: v for k, v in broken_export.items() if k != "schemaVersion"},
                   type_index=[0], jobs=1, drop_reviews=False)
        with pytest.raises(ValueError, match="Input fingerprint mismatch"):
            export_scoped(bad)
        # Restore the original collected request for the next corruption case.
        collected_source.write_text(original_collected)


@ROSLYN
@pytest.mark.parametrize("form", ["full-wat", "short-wat", "markdown", "ledger", "package", "sidecar"])
def test_collects_pinned_review_package_formats(tmp_path, shared_constructor, form):
    export_spec, source_path, source, binding, _ = shared_constructor
    module, body_hash = binding["moduleSha256"], binding["bodySha256"]
    row = method(2, ".ctor", type="Example.Node`1")
    prose = f"Shared RVA 0x2 maps to function 2 in segment {module}, body SHA-256 {body_hash}."
    numbered = f";; function 2 in segment {module[:12]}; shared generic instantiation body at RVA 0x2\n  (func (;2;)"
    files = {"body.cs.txt": "System.GC.KeepAlive(this);", "evidence.md": "Reviewed ctor.",
             "initializer.cs.txt": ": base()"}
    if form == "full-wat":
        files["shared-body.wat.txt"] = (
            f"; segment {module}\n; MethodDef 2, WASM table 0 slot 0x2\n; (func (;2;) body sha256 {body_hash}")
    elif form in {"short-wat", "markdown"}:
        files["evidence.md"] = prose
        if form == "short-wat":
            files["shared-body.wat.txt"] = numbered
    elif form == "ledger":
        row["sourceBody"] = dict(segmentSha256=module, sha256=body_hash)
        files["body.wat.txt"] = f"; function 2 in segment {module[:12]}  params=[127] results=[]"
    elif form == "package":
        fields = {k: row[k] for k in ("metadataMethodIndex", "typeIndex", "name", "type", "assembly")}
        files["package.json"] = json.dumps(dict(fields, schemaVersion=1, sourceBody=dict(
            binding, kind="shared-generic", rva=2)))
    else:
        files["source-binding.json"] = json.dumps(binding)
    folder = tmp_path / "2"
    folder.mkdir()
    for name, content in files.items():
        (folder / name).write_text(content)
    item = dict(metadataMethodIndex=2, declaration="public Node()", compact=True, package=dict(
        path=folder.name, files={name: hash_file(folder / name) for name in files}))
    spec = dict(methods=ledger(tmp_path, row), sourceRequest=dump(source_path, source), reviews=[item])
    a = args(tmp_path, "collect-package", spec)
    assert collect(a)["added"] == [2]
    collected_source = a.output / "source.json"
    saved, = json.loads(collected_source.read_text())["reviewedMethods"]
    assert saved["sharedInstance"] == {"slot": 2, "instance": "Node<object>..ctor"}
    assert saved["moduleSha256"] == module and saved["functionIndex"] == 2 and saved["bodySha256"] == body_hash
    assert {p["sha256"] for p in saved["evidence"]} == {
        hash_file(folder / n) for n in files.keys() - {"body.cs.txt", "initializer.cs.txt"}}
    if form == "short-wat":
        export_spec["sourceRequest"] = dict(path=str(collected_source), sha256=hash_file(collected_source))
        scoped = args(tmp_path, "package-replay", {k: v for k, v in export_spec.items() if k != "schemaVersion"},
                      type_index=[0], jobs=1, drop_reviews=False)
        assert export_scoped(scoped)["statuses"]["reviewed_body"] == 1
        candidate, = (scoped.output / "corpus/Candidates/Game/Example").glob("*.cs")
        assert "public Node() : base() { System.GC.KeepAlive(this); }" in candidate.read_text()


@pytest.mark.parametrize(("problem", "diagnostic"), [
    ("method", "MethodDef differs"), ("function", "function header differs"),
    ("function-prose", "Conflicting review package functionIndex"),
    ("prefix", "module is absent or ambiguous"), ("slot", "unique generic slot"),
    ("digest", "source body fingerprint differs"),
    ("unproved", "Incomplete WASM identity"), ("tamper", "fingerprint mismatch"),
])
def test_rejects_conflicting_review_package(tmp_path, shared_constructor, problem, diagnostic):
    _, source_path, source, binding, _ = shared_constructor
    module, body_hash = binding["moduleSha256"], binding["bodySha256"]
    folder = tmp_path / "2"
    folder.mkdir()
    prefix = "f" * 12 if problem == "prefix" else module[:12]
    slot = 8 if problem == "slot" else 2
    function = 1 if problem == "function" else 2
    wat = f";; function {function} in segment {prefix}; shared generic instantiation body at RVA 0x{slot:x}\n  (func (;2;)"
    if problem == "method":
        wat = f"; segment {module}\n; MethodDef 1, table slot 0x2\n; (func (;2;) body sha256 {body_hash}"
    prose_function = 1 if problem == "function-prose" else 2
    prose = f"RVA 0x{slot:x} binds to function {prose_function} in segment {module}, "
    prose += "body SHA-256 " + ("a" * 64 if problem == "digest" else body_hash)
    files = {"body.cs.txt": "return;", "evidence.md": "Review without a digest." if problem == "unproved" else prose,
             "shared-body.wat.txt": wat}
    for name, content in files.items():
        (folder / name).write_text(content)
    item = dict(metadataMethodIndex=2, package=dict(path=folder.name,
                files={name: hash_file(folder / name) for name in files}))
    a = args(tmp_path, "invalid-package", dict(
        methods=ledger(tmp_path, method(2, ".ctor", type="Example.Node`1")),
        sourceRequest=dump(source_path, source), reviews=[item]))
    if problem == "tamper":
        (folder / "shared-body.wat.txt").write_text(wat + "\n;; changed")
    with pytest.raises(ValueError, match=diagnostic):
        collect(a)
    assert not a.output.exists()


@ROSLYN
def test_amend_reviewed_constructor_keeps_original_inline_body(tmp_path, shared_constructor):
    export_spec, source_path, source, binding, initializer = shared_constructor
    row = method(2, ".ctor", type="Example.Node`1")
    body = "System.GC.KeepAlive(this);\nSystem.GC.KeepAlive(2);\n"
    item = reviewed(tmp_path, 2, body, sourceBinding=binding)
    existing = {k: v for k, v in item.items() if k != "sourceBinding"}
    existing.update({k: binding[k] for k in ("moduleSha256", "bodySha256", "functionIndex")})
    existing["sharedInstance"] = {k: binding[k] for k in ("slot", "instance")}
    source["reviewedMethods"] = [existing]
    row["status"] = "reviewed_body"
    item.update(replaceExistingBodySha256=item["body"]["sha256"], initializer=pin(initializer), initializerOnly=True)
    spec = dict(methods=ledger(tmp_path, row), sourceRequest=dump(source_path, source), reviews=[item])
    for label, change, diagnostic in [
        ("wrong-previous", {"replaceExistingBodySha256": "a" * 64}, "Existing reviewed body fingerprint differs"),
        ("changed-body", {"body": reviewed(tmp_path, 9, "return;")["body"]}, "same inline reviewed body"),
    ]:
        a = args(tmp_path, label, dict(spec, reviews=[dict(item, **change)]))
        with pytest.raises(ValueError, match=diagnostic):
            collect(a)
        assert not a.output.exists()
    a = args(tmp_path, "amend", spec)
    result = collect(a)
    assert result["added"] == [] and result["replaced"] == [2] and result["totalReviews"] == 1
    collected_source = a.output / "source.json"
    export_spec["sourceRequest"] = dict(path=str(collected_source), sha256=hash_file(collected_source))
    scoped = args(tmp_path, "amended-replay", {k: v for k, v in export_spec.items() if k != "schemaVersion"},
                  type_index=[0], jobs=1, drop_reviews=False)
    assert export_scoped(scoped)["statuses"]["reviewed_body"] == 1
    candidate, = (scoped.output / "corpus/Candidates/Game/Example").glob("*.cs")
    assert "public Node() : base() { " + body + " }" in candidate.read_text()


@ROSLYN
@pytest.mark.parametrize("text,initializer,fields,error", [
    ("class Node { int state = 2; Node() {} }", None, ["int state = 1;"], "Conflicting initializer for field state"),
    ("class Node { Node() : base(2) {} }", ": base(1)", [], "Conflicting constructor initializer"),
    ("class Node { Node() {} Node(int x) {} }", None, [], "ambiguous member"),
    ("class Node { int state; int state; Node() {} }", None, ["int state = 1;"], "ambiguous field"),
])
def test_replay_member_edits_fail_closed(text, initializer, fields, error):
    from grea.host.reviewed_bodies import edit_sources

    review = dict(index=4, owner="Node", name=".ctor", body="", initializer=initializer, fields=fields)
    with pytest.raises(ValueError, match=error):
        edit_sources("replay", [dict(text=text, reviews=[review])])
