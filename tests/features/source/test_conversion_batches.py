import json
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest

from grea.kernel import conversion_inputs
from grea.kernel.conversion_inputs import identity
from grea.kernel.errors import DevelopmentError
from grea.kernel.io import write_json
from grea.recovery.unity import conversion_batches as batches
from grea.recovery.unity import conversion_texture_scan


def request(path, **data):
    write_json(path, dict(schemaVersion=1, **data))
    return path, identity(path)["sha256"]


def test_local_path_accepts_native_windows_absolute_pins(monkeypatch):
    monkeypatch.setattr(conversion_inputs, "safe", lambda candidate: candidate)
    parent = PureWindowsPath("C:/evidence/batch")
    source = PureWindowsPath("D:/input/assets.bundle")
    assert conversion_inputs.local_path(parent, str(source)) == source
    assert conversion_inputs.local_path(parent, source.as_posix()) == source
    assert conversion_inputs.local_path(parent, "files/assets.bundle") == parent / "files/assets.bundle"
    for invalid in (r"C:assets.bundle", r"\assets.bundle", r"files\assets.bundle", r"\\server\share\assets.bundle"):
        with pytest.raises(DevelopmentError, match="CONVERSION_PATH"):
            conversion_inputs.local_path(parent, invalid)
    with pytest.raises(DevelopmentError, match="CONVERSION_PATH"):
        conversion_inputs.local_path(PurePosixPath("/evidence"), str(source))


def test_plan_follows_roots_and_counts_shared_dependency_once(tmp_path):
    rows = []
    for name, deps in [("shared", ["a"]), ("a", ["shared"]), ("b", ["shared"]), ("c", [])]:
        file = tmp_path / name
        file.write_bytes(b"abc")
        rows.append(dict(identity(file), id=name, dependencies=deps))
    path, sha = request(tmp_path / "plan.json", roots=["a", "b", "c"], bundles=rows, maxFiles=3, maxBytes=9)
    out = tmp_path / "out"
    result = batches.plan(path, sha, out)
    assert result["batches"] == 2
    body = json.loads((out / "manifest.json").read_bytes())
    assert [(x["roots"], x["fileCount"], x["totalBytes"]) for x in body["batches"]] == [
        (["a", "b"], 3, 9), (["c"], 1, 3)
    ]
    body = json.loads((out / "batch-01/bundles.json").read_bytes())
    assert [Path(x["path"]).name for x in body["files"]] == ["a", "b", "shared"]
    with pytest.raises(DevelopmentError, match="OUTPUT_EXISTS"):
        batches.plan(path, sha, out)


@pytest.mark.parametrize("error", ["CONVERSION_MANIFEST_CHANGED", "CONVERSION_FILE_CHANGED",
                                   "CONVERSION_DEPENDENCY_MISSING", "CONVERSION_CLOSURE_LIMIT"])
def test_plan_rejects_unpinned_or_unbounded_graph(tmp_path, error):
    a, b = (tmp_path / name for name in ("a", "b"))
    a.write_bytes(b"a")
    b.write_bytes(b"b")
    rows = [dict(identity(a), id="a", dependencies=["b"]), dict(identity(b), id="b")]
    if error == "CONVERSION_DEPENDENCY_MISSING":
        rows.pop()
    path, sha = request(tmp_path / "job.json", roots=["a"], bundles=rows, maxBytes=1)
    if error == "CONVERSION_FILE_CHANGED":
        b.write_bytes(b"B")
    with pytest.raises(DevelopmentError, match=error):
        batches.plan(path, "0"*64 if error == "CONVERSION_MANIFEST_CHANGED" else sha, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def run_spec(tmp_path, extra=None, **kwargs):
    source, bundle = (tmp_path / name for name in ("source.data", "assets.bundle"))
    source.write_bytes(b"primary")
    bundle.write_bytes(b"bundle")
    listing, _ = request(tmp_path / "bundles.json", files=[identity(bundle)])
    return request(tmp_path / "run.json", source=identity(source),
                   batches=[dict(id="batch-01", bundles=identity(listing), **(extra or {}))], **kwargs)


def test_run_keeps_terminal_exit_and_resumes_in_fresh_directory(tmp_path, monkeypatch):
    path, sha = run_spec(tmp_path)
    calls = []

    def convert(directory, source, schema, bundles, textures, budget, python, ripper):
        calls.append((directory.name, source.name, budget))
        log, result = directory / "conversion.log", directory / "result.json"
        log.write_text("provider output\nexit=1\n")
        write_json(result, dict(completed=True))
        return log, result, 1

    monkeypatch.setattr(batches, "_convert", convert)
    first = batches.run(path, sha, tmp_path / "first")
    second = batches.run(path, sha, tmp_path / "second", resume=first["report"], expected_resume=first["manifestSha256"])
    assert calls == [("batch-01", "source.data", 600)]
    assert first["status"] == second["status"] == "partial"
    assert second["skipped"] == second["candidates"] == 1
    with pytest.raises(DevelopmentError, match="CONVERSION_MANIFEST_CHANGED"):
        batches.run(path, sha, tmp_path / "invalid", resume=first["report"], expected_resume="0"*64)


def test_run_rejects_log_without_terminal_marker(tmp_path):
    log = tmp_path / "historical.log"
    log.write_text("exit=0\nmore from unfinished provider\n")
    path, sha = run_spec(tmp_path, dict(previousLog=identity(log)))
    with pytest.raises(DevelopmentError, match="CONVERSION_EXIT_MARKER"):
        batches.run(path, sha, tmp_path / "out")


def test_prepare_combines_base_with_exact_bare_astc_key_and_actual_bucket(tmp_path, monkeypatch):
    name = "Name.2e569651"
    key = name.encode()
    typed = {"image data": bytes([len(key)]) + key, "m_Width": 32, "m_Height": 64}
    tokens = conversion_texture_scan.texture_keys(typed)
    assert tokens == ((f"{name}.txt", "astc"),)
    typed["m_StreamData"] = {"size": 10}
    assert conversion_texture_scan.texture_keys(typed) == ()
    first, second = tmp_path / "first-cache", tmp_path / "second-cache"
    data = [(first / f"dds/64/{name}.txt", b"wrong-family"),
            (first / f"astc/32/{name}.txt", b"exact"),
            (second / f"astc/64/{name}.txt", b"lower-priority")]
    for file, body in data:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(body)
    existing = tmp_path / "base.txt"
    existing.write_bytes(b"base")
    base, _ = request(tmp_path / "base.json", files=[
        dict(identity(existing), logicalPath="Assets/Textures/astc/32/base.12345678.txt")
    ])
    monkeypatch.setattr(conversion_texture_scan, "scan_with_provider", lambda *args: (tokens, []))
    path, sha = run_spec(tmp_path, baseTextures=identity(base), textureRoots=[str(first), str(second)])
    result = batches.run(path, sha, tmp_path / "out", prepare_only=True)
    assert result["status"] == "prepared"
    stored = json.loads((tmp_path / "out/batch-01/textures.json").read_text())["files"]
    assert len(stored) == 2
    assert stored[1]["logicalPath"] == f"Assets/Textures/astc/32/{name}.txt"
    assert stored[1]["sha256"] == identity(data[1][0])["sha256"]


def test_resume_recovers_terminal_marker_written_before_parent_receipt(tmp_path):
    path, sha = run_spec(tmp_path)
    prior = tmp_path / "prior"
    log = prior / "batch-01" / "conversion.log"
    log.parent.mkdir(parents=True)
    log.write_text("exit=1\n")
    resume, expected = request(prior / "manifest.json", kind="unity-conversion-run", inputSha256=sha,
                               batches=[dict(id="batch-01", status="running")])
    result = batches.run(path, sha, tmp_path / "out", resume=resume, expected_resume=expected)
    assert result["skipped"] == 1
    assert result["candidates"] == 0
