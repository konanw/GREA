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


@pytest.mark.skipif(shutil.which("go") is None, reason="needs the Go toolchain")
def test_saves_orders_and_ranking(tmp_path):
    server, config = tmp_path / "Server", "Project/Assets/Game/Content/Config"
    shutil.copytree(EXAMPLE / "Server", server, ignore=shutil.ignore_patterns("bin", "data"))
    (tmp_path / config).mkdir(parents=True)
    shutil.copyfile(EXAMPLE / config / "store.json", tmp_path / config / "store.json")
    env = {**os.environ, "GOPROXY": "off", "GOFLAGS": "-mod=mod", "GOWORK": "off"}
    subprocess.run(["go", "mod", "edit", f"-replace={FRAMEWORK}={ROOT / 'tools/server-go/framework'}"], cwd=server, env=env, check=True)
    done = subprocess.run(["go", "test", "./..."], cwd=server, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert done.returncode == 0, (done.stdout + done.stderr)[-4000:]
