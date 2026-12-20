"""The readers of China-edition Unity files where the plugin's own environment has no UnityPy.

``unity_editions`` and ``unity_textures`` import UnityPy. Every command that reaches them runs in the managed environment, or
names what it could not read; none stops. The flow starts its steps as processes, so there the library is hidden by a
``sitecustomize`` module.
"""

import json
import struct
import sys

import pytest

pytest.importorskip("UnityPy")

# These keep `provider_path` from the moment they load, so they load before a test replaces it.
import grea.features.asset.recovery  # noqa: F401
import grea.features.source.recovery  # noqa: F401
from grea.commands.interface import route
from grea.common import GreaError
from grea.features import unitypy_commands
from grea.features.workflow import flow_runner

from . import samples

HIDE = '''
import importlib.util, os, sys
if not os.environ.get("GREA_UNITYPY_PROCESS"):
    find = importlib.util.find_spec
    importlib.util.find_spec = lambda name, *rest: None if name == "UnityPy" else find(name, *rest)
    sys.modules["UnityPy"] = None
    import grea.providers
    from grea.common import GreaError
    def provider_path(tool):
        if os.environ.get("TEST_PROVIDER") == "absent":
            raise GreaError("PROVIDER_OFFLINE", "The tool is not installed in this cache.")
        return sys.executable
    grea.providers.provider_path = provider_path
'''


def texture(name):
    """A texture as Tuanjie 2022.3.62 writes it: one field after the format and six at the end more than Unity."""
    raw = samples.unity_string(name) + struct.pack("<10i", 4, 0, 8, 4, 128, 0, 0, 0, 2, 0) + bytes(4) + struct.pack("<3i", 4, 0, 1)
    raw += bytes(16) + struct.pack("<2i", 1, 2) + struct.pack("<2if3i", 1, 1, 0, 1, 1, 1) + struct.pack("<3i", 6, 1, 0)
    return raw + struct.pack("<i", 128) + b"\xff\x00\x00\xff" * 32 + bytes(16 + 24)


@pytest.fixture
def game(tmp_path):
    folder = tmp_path / "game"
    folder.mkdir()
    version = "2022.3.62t7\n2"
    file = samples.serialized([(1, 28, texture("gem"), -1)], unity=version, platform=20)
    (folder / "ui.bundle").write_bytes(samples.unityfs([("CAB-ui", file, 4)], unity=version))
    return folder


@pytest.fixture(params=["managed", "absent"])
def provider(request):
    return request.param


@pytest.fixture
def plugin_environment(monkeypatch, provider):
    real = unitypy_commands.importlib.util.find_spec
    monkeypatch.setattr(unitypy_commands.importlib.util, "find_spec", lambda name, *a: None if name == "UnityPy" else real(name, *a))
    monkeypatch.setitem(sys.modules, "UnityPy", None)
    monkeypatch.delenv(unitypy_commands.MANAGED, raising=False)

    def path(tool):
        if provider == "absent":
            raise GreaError("PROVIDER_OFFLINE", "The tool is not installed in this cache.")
        return sys.executable
    monkeypatch.setattr("grea.providers.provider_path", path)


def run(capfd, *arguments):
    code = route([str(value) for value in arguments])
    return code, json.loads(capfd.readouterr().out)


def judged(evidence, provider):
    """The picture was read in the managed environment, or the report says why it was not."""
    pictures = sum(part["images"] for part in evidence["art"]["parts"])
    gaps = " ".join(row["reason"] for row in evidence["coverage"])
    assert (pictures, "UnityPy" in gaps) == ((1, False) if provider == "managed" else (0, True)), evidence["coverage"]


def test_the_commands_read_the_files_or_name_the_gap(game, tmp_path, plugin_environment, provider, capfd):
    code, receipt = run(capfd, "analyze", "scan-package", "--source", game, "--output", tmp_path / "scan")
    assert code in (0, 1) and receipt["status"] != "error", receipt  # counting never needs the library
    code, receipt = run(capfd, "analyze", "gameplay-evidence", "--source", game, "--analysis", tmp_path / "scan/analysis.json",
                        "--output", tmp_path / "gameplay")
    assert code in (1, 3) and receipt["status"] != "error", receipt
    judged(json.loads((tmp_path / "gameplay/gameplay-evidence.json").read_text(encoding="utf-8")), provider)


def test_an_analysis_that_did_not_recognise_unity(game, tmp_path, plugin_environment, capfd):
    # An earlier version wrote it: nothing asked for the managed environment, yet the files are Unity's.
    assert run(capfd, "analyze", "scan-package", "--source", game, "--output", tmp_path / "scan")[0] in (0, 1)
    path = tmp_path / "scan/analysis.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    document["engine"].update(name="未识别", value=None, version=None)
    path.write_text(json.dumps(document), encoding="utf-8")
    code, receipt = run(capfd, "analyze", "gameplay-evidence", "--source", game, "--analysis", path, "--output", tmp_path / "gameplay")
    assert code in (1, 3) and receipt["status"] != "error", receipt
    evidence = json.loads((tmp_path / "gameplay/gameplay-evidence.json").read_text(encoding="utf-8"))
    gap = next(row for row in evidence["coverage"] if "UnityPy" in row["reason"])
    assert "scan-package" in gap["need"]


def test_the_analysis_flow(game, tmp_path, provider, monkeypatch, capfd):
    hidden = tmp_path / "hidden"
    hidden.mkdir()
    (hidden / "sitecustomize.py").write_text(HIDE)
    real = flow_runner.environment

    def environment():
        values = real()
        return dict(values, PYTHONPATH=flow_runner.os.pathsep.join((str(hidden), values["PYTHONPATH"])), TEST_PROVIDER=provider)
    monkeypatch.setattr(flow_runner, "environment", environment)
    code, receipt = run(capfd, "workflow", "analyze", "--source", game, "--output", tmp_path / "run")
    steps = {row["id"]: row["status"] for row in receipt["result"]["steps"]}
    assert code in (0, 1) and "error" not in steps.values() and steps["report"] == "ok", receipt
    evidence = next((tmp_path / "run/steps").rglob("gameplay-evidence.json"))
    judged(json.loads(evidence.read_text(encoding="utf-8")), provider)
