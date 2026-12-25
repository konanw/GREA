"""The server of the sample game examples/firefly-ferry, built against the framework of this checkout."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
EXAMPLE = ROOT / "examples/firefly-ferry"
FRAMEWORK = "github.com/konanw/GREA/tools/server-go/framework"


def test_the_sample_uses_the_published_framework():
    pinned = json.loads((ROOT / "tools/server-go/framework-version.json").read_text(encoding="utf-8"))
    used = re.search(rf"{re.escape(FRAMEWORK)} (v\S+)", (EXAMPLE / "Server/go.mod").read_text(encoding="utf-8"))[1]
    # While a framework version is prepared the sample stays with the last one that can be downloaded.
    assert pinned["sum"] is None or used == pinned["version"], "run grea server framework-sync --project examples/firefly-ferry/Server"
    assert "replace" not in (EXAMPLE / "Server/go.mod").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def played(tmp_path_factory):
    """The tests of the server ran; returns the folder with the progress they exported."""
    if shutil.which("go") is None:
        pytest.skip("needs the Go toolchain")
    tmp_path = tmp_path_factory.mktemp("ferry")
    exports = tmp_path / "进度 一"
    exports.mkdir()
    server, config = tmp_path / "Server", "Project/Assets/Game/Content/Config"
    shutil.copytree(EXAMPLE / "Server", server, ignore=shutil.ignore_patterns("bin", "data"))
    (tmp_path / config).mkdir(parents=True)
    shutil.copyfile(EXAMPLE / config / "store.json", tmp_path / config / "store.json")
    env = {**os.environ, "GOPROXY": "off", "GOFLAGS": "-mod=mod", "GOWORK": "off", "FERRY_PROGRESS_DIR": str(exports)}
    subprocess.run(["go", "mod", "edit", f"-replace={FRAMEWORK}={ROOT / 'tools/server-go/framework'}"], cwd=server, env=env, check=True)
    done = subprocess.run(["go", "test", "./..."], cwd=server, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert done.returncode == 0, (done.stdout + done.stderr)[-4000:]
    return exports


def test_saves_orders_ledger_and_ranking(played):
    assert len(list(played.iterdir())) == 4


def test_the_calibration_names_the_wall_and_nothing_else(played):
    from grea.development.server_calibrate import calibrate

    def report(name):
        return calibrate(played / f"{name}-people.jsonl", EXAMPLE / "Server/progress-plan.json", played / f"校准 {name}", played / f"{name}-robots.jsonl")
    walled, smooth = report("wall"), report("smooth")
    assert walled["verdict"] == "findings"
    assert [(s["step"], [f["kind"] for f in s["findings"]]) for s in walled["stretches"] if s["findings"]] == [(6, ["slow", "stops", "simulation"])]
    assert smooth["verdict"] == "clear" and "每一段都在范围内" in Path(smooth["report"]).read_text(encoding="utf-8")
