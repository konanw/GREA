import json
import os
import shutil
import subprocess

import pytest

from grea.development import server_stack

pytestmark = pytest.mark.skipif(shutil.which("go") is None, reason="needs the Go toolchain")


@pytest.fixture
def project(tmp_path):
    from grea.features.server.server_go_project import generate
    root = tmp_path / "server"
    generate(root, game="sample", module="example.invalid/sample")
    shared = root / "gamedata"
    shared.mkdir()
    (shared / "rules.json").write_text("{}")
    (shared / "beside.json").write_text("{}")
    local = root / "configs/local/server.json"
    doc = json.loads(local.read_text())
    doc["module"] = {"rules": "../../gamedata/rules.json", "flag": True}
    local.write_text(json.dumps(doc))
    return root


def test_kit_configs_compose_and_scripts(project):
    r = server_stack.generate(project, "./cmd/server")
    kit = project / "deploy"
    assert r["game"] == "sample" and r["assets"] == ["gamedata"]
    assert {"Dockerfile", "build_image.sh", "stack.sh", "prepare_local.py", "compose.single.yaml", "compose.distributed.yaml",
            "compose.dependencies.yaml", ".gitignore", "configs/single.json", "configs/distributed/game.json"} <= set(r["files"])
    single = json.loads((kit / "configs/single.json").read_text())
    assert single["gateway"] == {"listen": "0.0.0.0:8080", "proxyTermination": True} and "tls" not in single["gateway"]
    assert single["module"]["rules"] == "../../gamedata/rules.json" and single["module"]["flag"] is True
    game = json.loads((kit / "configs/distributed/game.json").read_text())
    assert set(game["transport"]["peers"]) == {"gateway", "login", "world", "billing", "chat"}
    assert game["module"]["rules"] == "../../../gamedata/rules.json"
    assert "cp -RL gamedata /out/assets/gamedata" in (kit / "Dockerfile").read_text()
    if os.name == "posix":
        assert (kit / "stack.sh").stat().st_mode & 0o111
    # The framework validates a configuration before it reads secrets: reaching the DSN file means it passed.
    for config, owner in (("single.json", "login"), ("distributed/game.json", "game")):
        gate = subprocess.run(["go", "run", "./cmd/server", "check", "-config", f"deploy/configs/{config}"], cwd=project,
                              capture_output=True, text=True, timeout=300)
        assert f"read {owner} DSN file" in gate.stderr, gate.stderr
    with pytest.raises(ValueError, match="create-only"):
        server_stack.generate(project, "./cmd/server")


@pytest.mark.skipif(shutil.which("docker") is None, reason="needs docker compose")
def test_compose_files_are_valid(project):
    server_stack.generate(project, "./cmd/server")
    kit = project / "deploy"
    env = kit / "test.env"
    env.write_text("SAMPLE_PROFILE=single\nSAMPLE_UID=1000\nSAMPLE_GID=1000\nSAMPLE_IMAGE=sample-server:local\n")
    for profile in ("single", "distributed"):
        check = subprocess.run(["docker", "compose", "--env-file", str(env), "-f", f"compose.{profile}.yaml", "config", "-q"],
                               cwd=kit, capture_output=True, text=True, timeout=60)
        assert check.returncode == 0, check.stderr


def test_module_paths_may_not_leave_the_project(project, tmp_path):
    outside = tmp_path / "elsewhere.json"
    outside.write_text("{}")
    local = project / "configs/local/server.json"
    doc = json.loads(local.read_text())
    doc["module"] = {"rules": str(outside.relative_to(local.parent, walk_up=True))}
    local.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="leaves the project"):
        server_stack.generate(project, "./cmd/server")
