"""Commands that need UnityPy run in the managed environment when the plugin's own environment has none."""
import ast
import json
import sys
from pathlib import Path

import pytest

from grea.common import GreaError
from grea.commands.catalog import commands
from grea.commands.interface import route
from grea.features import unitypy_commands

ROOT = Path(__file__).resolve().parents[2] / "src/grea"
# Who runs each module that imports UnityPy. A new module must join a managed command or a provider worker.
COMMAND_MODULES = {
    "features/asset/rebuild_shaders.py", "features/asset/unity_audio.py", "features/asset/unity_curves.py",
    "features/asset/unity_mixer.py", "features/asset/unity_scene_source.py", "features/asset/unity_text.py",
    "features/config/export_config_tables.py", "features/config/unity_data.py", "features/source/mono_layouts.py",
    "features/build/unity_67_files.py", "recovery/unity/unity_runtime_hosts.py", "recovery/unity/unity_visual_repair.py",
}
# Read by `analyze gameplay-evidence`, which asks for the managed environment itself once it knows that the package is Unity's;
# tests/features/analyze/test_unitypy_environment.py runs it, and the flow that calls it, without UnityPy.
ANALYSIS_READERS = {"features/analyze/unity_editions.py", "features/analyze/unity_textures.py"}
BUNDLE_READERS = {f"recovery/unity/{name}.py" for name in (
    "unity_clip_paths", "unity_merged_curves", "unity_bundle_set", "unity_image_files", "unity_mesh", "unity_missing_references",
    "unity_shader_export", "unity_trimmed_sprites", "unity_asset_survey", "unity_asset_writers", "unity_layered_pictures")}
PROVIDER_WORKERS = {
    "recovery/sources/unity_hydrate_worker.py", "recovery/sources/unity_prefab_schema_worker.py",
    "recovery/sources/unity_worker.py",
    *(f"recovery/unity/{name}.py" for name in (
        "conversion_texture_scan", "unity_export_trees", "unity_object_dependencies", "unity_payloads",
        "unity_resource_members", "unity_serialized_shader", "unity_67_source", "unity_source_formats", "unity_stripped_layouts",
        "unity_edition_layouts", "unity_source_preparation")),
}


def test_every_unitypy_import_has_an_environment_that_provides_it():
    found = set()
    for path in ROOT.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            if any(name.split(".")[0] == "UnityPy" for name in names):
                found.add(path.relative_to(ROOT).as_posix())
    assert found == COMMAND_MODULES | ANALYSIS_READERS | BUNDLE_READERS | PROVIDER_WORKERS


def test_declared_commands_exist():
    assert unitypy_commands.COMMANDS <= commands().keys()


@pytest.fixture
def plugin_environment(monkeypatch):
    """This process has no UnityPy; the managed interpreter is the one running the tests."""
    pytest.importorskip("UnityPy")
    real = unitypy_commands.importlib.util.find_spec
    monkeypatch.setattr(unitypy_commands.importlib.util, "find_spec", lambda name, *a: None if name == "UnityPy" else real(name, *a))
    monkeypatch.setitem(sys.modules, "UnityPy", None)
    monkeypatch.delenv(unitypy_commands.MANAGED, raising=False)


def unity_text_request(folder):
    """Arguments of `asset extract-unity-text` for one file that is no AssetBundle."""
    from hashlib import sha256
    raw = b"not a bundle"
    (folder / "plain.ab").write_bytes(raw)
    manifest = folder / "manifest.json"
    manifest.write_text(json.dumps(dict(schemaVersion=1, files=[dict(path="plain.ab", sha256=sha256(raw).hexdigest(), bytes=len(raw))])))
    return ["--manifest", str(manifest), "--expected-manifest", sha256(manifest.read_bytes()).hexdigest(), "--output", str(folder / "out")]


def test_a_command_keeps_its_receipt_and_exit_code_in_the_managed_environment(tmp_path, plugin_environment, monkeypatch, capfd):
    monkeypatch.setattr("grea.providers.provider_path", lambda tool: sys.executable)
    code = route(["asset", "extract-unity-text", *unity_text_request(tmp_path)])
    receipt = json.loads(capfd.readouterr().out)
    assert receipt["command"] == "asset extract-unity-text" and receipt["exit_code"] == code
    # One file that is no bundle makes the extraction partial; the report proves that the command itself ran.
    assert (receipt["status"], code) == ("partial", 1) and (tmp_path / "out/text-extraction.json").is_file()
    # A request the command itself rejects is reported by the command, not as a failure of the managed run.
    assert route(["asset", "extract-unity-text", *unity_text_request(tmp_path)]) != 0
    assert "environment stopped" not in capfd.readouterr().out


def test_an_unavailable_provider_is_a_structured_error(tmp_path, plugin_environment, monkeypatch, capsys):
    def missing(tool):
        raise GreaError("PROVIDER_OFFLINE", "The tool is not installed in this cache.")
    monkeypatch.setattr("grea.providers.provider_path", missing)
    assert route(["asset", "extract-unity-text", *unity_text_request(tmp_path)]) == 2
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "PROVIDER_OFFLINE"


def test_the_older_recover_entry_uses_the_managed_environment_too(plugin_environment, monkeypatch):
    calls = []
    monkeypatch.setattr("grea.providers.provider_path", lambda tool: "managed-python")
    monkeypatch.setattr(unitypy_commands.subprocess, "call", lambda argv, env: calls.append((argv, env)) or 1)
    from grea.compat.recover_cli import main
    assert main(["tool", "export_config_tables", "a.ab", "out"]) == 1
    argv, env = calls[0]
    assert argv == ["managed-python", "-B", "-m", "grea.cli", "recover", "tool", "export_config_tables", "a.ab", "out"]
    assert env[unitypy_commands.MANAGED] == "1" and env["PYTHONPATH"].split(unitypy_commands.os.pathsep)[0] == str(ROOT.parent)


def test_a_managed_run_never_delegates_again(plugin_environment, monkeypatch):
    monkeypatch.setenv(unitypy_commands.MANAGED, "1")
    assert unitypy_commands.delegate("asset", "extract-unity-text", []) is None


def test_export_unity_animation_runs_in_the_managed_environment(tmp_path, plugin_environment, monkeypatch, capfd):
    # With no UnityPy in this process, export-unity-animation must delegate to the managed environment (it is
    # in COMMANDS) instead of failing every package with ModuleNotFoundError. The managed interpreter here is
    # the test's own, which has UnityPy. Dropping ("source", "export-unity-animation") from COMMANDS makes this
    # fail: the command then runs in-process without UnityPy and stops with UNITY_ANIMATION_ENVIRONMENT,
    # writing no report.
    monkeypatch.setattr("grea.providers.provider_path", lambda tool: sys.executable)
    source = tmp_path / "src"
    source.mkdir()
    (source / "plain.ab").write_bytes(b"not a bundle")
    code = route(["source", "export-unity-animation", "--source", str(source), "--output", str(tmp_path / "out")])
    captured = capfd.readouterr()
    receipt = json.loads(captured.out)
    self_report = tmp_path / "out" / "unity-animation.json"
    assert receipt["command"] == "source export-unity-animation"
    assert (receipt.get("error") or {}).get("code") != "UNITY_ANIMATION_ENVIRONMENT"
    assert self_report.is_file() and code in (0, 1)       # the command itself ran and wrote its report
    assert "ModuleNotFoundError" not in captured.out and "environment stopped" not in captured.out


def test_export_unity_assets_and_its_workers_run_in_the_managed_environment(tmp_path, plugin_environment, monkeypatch, capfd):
    # The bundles are read in processes of their own, which have to find UnityPy too.
    monkeypatch.setattr("grea.providers.provider_path", lambda tool: sys.executable)
    source = tmp_path / "src"
    source.mkdir()
    (source / "cut.ab").write_bytes(b"UnityFS\0" + bytes(60))
    code = route(["source", "export-unity-assets", "--source", str(source), "--output", str(tmp_path / "out")])
    out = capfd.readouterr().out
    files = [json.loads(line) for line in (tmp_path / "out" / "files.jsonl").read_text().splitlines()]
    assert (code, json.loads(out)["command"], [row["state"] for row in files]) == (1, "source export-unity-assets", ["damaged"])
    assert "ModuleNotFoundError" not in out + str(files)


@pytest.fixture
def animated_character():
    """A self-made bundle with a rig, a clip and a textured skinned mesh; made before UnityPy is hidden from this process."""
    from recovery.unity.test_unity_mesh_source import MOVES, body, bundle
    from recovery.unity.test_unity_mesh_textures import cloth, pointer, renderer, skin

    return bundle("cab-hero", [*MOVES, body(), renderer(pointer(5), pointer(10)), cloth(), skin()])


def test_mesh_reading_also_runs_in_the_managed_environment(tmp_path, animated_character, plugin_environment, monkeypatch, capfd):
    # Reading skinned meshes and decoding textures needs UnityPy too, so an installed plugin has to export them through the managed environment.
    monkeypatch.setattr("grea.providers.provider_path", lambda tool: sys.executable)
    source = tmp_path / "hero.ab"
    source.write_bytes(animated_character)
    code = route(["source", "export-unity-animation", "--source", str(source), "--output", str(tmp_path / "out")])
    receipt = json.loads(capfd.readouterr().out)
    report = json.loads((tmp_path / "out" / "unity-animation.json").read_text())
    assert (code, receipt["status"], report["unresolvedMeshes"]) == (0, "ok", [])
    assert (report["counts"]["clipsExported"], report["counts"]["meshesAttached"]) == (1, 1)
    assert report["counts"]["submeshesTextured"] == 1
    assert (tmp_path / "out" / "hero.ab.glb").is_file() and (tmp_path / "out" / "images" / "Skin.png").is_file()
