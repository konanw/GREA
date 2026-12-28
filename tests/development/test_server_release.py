"""Settings and packages of a server release: what is generated, and what must never get into a package."""

import json
import os
import shutil
import subprocess
import tarfile

import pytest

from grea.development import server_release
from grea.kernel.errors import DevelopmentError

NEEDS_GO = pytest.mark.skipif(shutil.which("go") is None, reason="needs the Go toolchain")


@pytest.fixture(scope="module")
def generated(tmp_path_factory):
    from grea.features.server.server_go_project import generate

    root = tmp_path_factory.mktemp("服务端 工程") / "server"
    generate(root, game="sample-game", module="example.invalid/sample", sync=False)
    (root / "gamedata").mkdir()
    (root / "gamedata/rules.json").write_text("{}")
    local = root / "configs/local/server.json"
    config = json.loads(local.read_text())
    config["module"] = {"rules": "../../gamedata/rules.json"}
    local.write_text(json.dumps(config))
    server_release.init(root, "./cmd/server")
    return root


@pytest.fixture
def project(generated, tmp_path):
    root = tmp_path / "a b"
    shutil.copytree(generated, root)
    return root


def edit(path, change):
    value = json.loads(path.read_text(encoding="utf-8"))
    change(value)
    path.write_text(json.dumps(value), encoding="utf-8")


def test_settings_name_everything_a_project_may_change(project):
    settings = json.loads((project / "release/release.json").read_text(encoding="utf-8"))
    config = json.loads((project / "release/server.json").read_text(encoding="utf-8"))
    assert settings["databases"]["game"] == "sample_game_game" and settings["assets"] == ["gamedata"] and settings["home"] == "/srv/sample-game"
    assert set(settings["operator"]) == {"listen", "publicUrl", "webOrigins", "startSeconds", "stopSeconds", "backup", "disk", "bandwidth", "keepReleases"}
    assert config["environment"] == "production" and config["gateway"]["trustedProxies"] == [] and config["module"] == {"rules": "../gamedata/rules.json"}
    with pytest.raises(ValueError, match="never overwrites"):
        server_release.init(project, "./cmd/server")


@NEEDS_GO
def test_the_framework_accepts_the_generated_configuration(project):
    from grea.development.server_framework import sync

    sync(project, build=False)
    place = project / "etc"
    place.mkdir()
    shutil.copyfile(project / "release/server.json", place / "server.json")
    edit(place / "server.json", lambda c: c["gateway"].update(trustedProxies=["100.64.0.0/16"]))
    done = subprocess.run(["go", "run", "./cmd/server", "check", "-config", "etc/server.json"], cwd=project, capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert "read login DSN file" in done.stderr, done.stderr  # everything before the secrets was accepted


def test_names_ports_and_limits_come_from_the_settings(project):
    path = project / "release/release.json"
    edit(path, lambda s: s.update(services={"server": "api", "mysql": "saves", "redis": "cache"}, port=9000, timeZone="Asia/Shanghai",
                                  memory={"server": "3g", "mysql": "4g", "redis": "64m"}, secrets=[{"file": "pay/key.json", "purpose": "支付"}]))
    settings = json.loads(path.read_text(encoding="utf-8"))
    server_release.validate(settings, "release.json")
    text = server_release.compose(settings, "amd64", "server")
    for part in ('\n  api:\n', '\n  saves:\n', '\n  cache:\n', '"${RELEASE_LISTEN}:9000"', 'TZ: "Asia/Shanghai"', 'mem_limit: "4g"', '"${RELEASE_HOME}/secrets/pay"', "-h cache --user sample-game"):
        assert part in text, part
    assert text.count("ports:") == 1 and "secrets/mysql" not in text.split("\n  saves:\n")[0]  # only the server is reachable, and it never sees the root password


@pytest.mark.skipif(shutil.which("docker") is None, reason="needs docker compose")
def test_docker_accepts_the_compose_file(project, tmp_path):
    settings = json.loads((project / "release/release.json").read_text(encoding="utf-8"))
    (tmp_path / "compose.yaml").write_text(server_release.compose(settings, "amd64", "server"), encoding="utf-8")
    values = {"RELEASE_HOME": str(tmp_path / "安装 目录"), "RELEASE_VERSION": "1", "RELEASE_UID": "1000", "RELEASE_GID": "1000", "RELEASE_LISTEN": "127.0.0.1:18080", "RELEASE_STOP": "90s"}
    done = subprocess.run(["docker", "compose", "-f", str(tmp_path / "compose.yaml"), "-p", "x", "config", "-q"], env={**os.environ, **values}, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize("change,word", [
    (lambda s: s.update(home="relative"), "home"),
    (lambda s: s["images"].update(mysql="mysql:latest"), "images.mysql"),
    (lambda s: s["databases"].update(chat="sample_game_game"), "different names"),
    (lambda s: s["operator"]["backup"].update(at="25:00"), "operator.backup.at"),
    (lambda s: s.update(extra=1), "extra"),
    (lambda s: s.pop("hooks"), "hooks"),
])
def test_wrong_settings_are_named(project, change, word):
    path = project / "release/release.json"
    edit(path, change)
    with pytest.raises(DevelopmentError, match=word):
        server_release.pack(project, path, "1", project.parent / "out")


@pytest.mark.parametrize("change,word", [
    (lambda c: c.update(environment="development"), "production"),
    (lambda c: c["gateway"].update(listen="0.0.0.0:1234"), "port 8080"),
    (lambda c: c.update(game="other"), "release.json says"),
    (lambda c: c["login"]["providers"].append({"type": "platform", "options": {"appSecret": "do-not-tell"}}), "login.providers.1.options.appSecret holds a secret"),
])
def test_a_configuration_that_does_not_fit_or_holds_a_secret_is_refused(project, change, word):
    edit(project / "release/server.json", change)
    with pytest.raises(DevelopmentError, match=word) as error:
        server_release.pack(project, project / "release/release.json", "1", project.parent / "out")
    assert "do-not-tell" not in str(error.value) and not (project.parent / "out").exists()


@pytest.mark.parametrize("name,text,word", [
    (".env", "A=1", "called like a secret"), ("tls/server.key", "x", "called like a secret"),
    ("note.txt", "-----BEGIN " + "PRIVATE KEY-----", "private key"), ("path.json", None, "path of this machine"), ("fine.json", "{}", None)])
def test_private_things_never_get_into_a_package(tmp_path, name, text, word):
    folder = tmp_path / "包"
    path = folder / name
    path.parent.mkdir(parents=True)
    path.write_text(str(tmp_path / "project/x") if text is None else text, encoding="utf-8")
    if word:
        with pytest.raises(DevelopmentError, match=word):
            server_release.audit(folder, tmp_path / "project")
    else:
        assert server_release.audit(folder, tmp_path / "project") == 1


def test_windows_paths_are_found_in_every_spelling(tmp_path, monkeypatch):
    home = ["C:", "Users", "someone"]
    monkeypatch.setattr(server_release.Path, "home", staticmethod(lambda: "\\".join(home)))
    for number, between in enumerate(("\\", "\\\\", "/")):  # as it is, in JSON, with forward slashes
        text = between.join([*home, "x"])
        folder = tmp_path / str(number)
        folder.mkdir()
        (folder / "a.txt").write_text(text)
        with pytest.raises(DevelopmentError, match="path of this machine"):
            server_release.audit(folder, tmp_path / "project")


@pytest.mark.skipif(os.name != "posix", reason="making links needs a privilege on Windows")
def test_assets_stay_inside_the_project(project, tmp_path):
    (tmp_path / "elsewhere").write_text("x")
    (project / "gamedata/link").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(DevelopmentError, match="leaves the project"):
        server_release._copy_assets(project, ["gamedata"], tmp_path / "app")
    for name in ("../x", "etc", "missing"):
        with pytest.raises(DevelopmentError):
            server_release._copy_assets(project, [name], tmp_path / "app")


def test_images_are_looked_up_by_digest_alone():
    digest = "sha256:" + "0" * 64
    assert server_release.by_digest(f"mysql:8.4.8@{digest}") == f"mysql@{digest}"
    assert server_release.by_digest(f"localhost:5000/library/redis:7@{digest}") == f"localhost:5000/library/redis@{digest}"


def test_the_archive_belongs_to_nobody_and_keeps_the_script_executable(tmp_path):
    kit = tmp_path / "sample-1"
    (kit / "stack").mkdir(parents=True)
    for name in ("ops.py", "README.md", "stack/redis.conf"):
        (kit / name).write_text("x")
    server_release.write_sums(kit)
    server_release.write_tar(kit, tmp_path / "a.tar")
    with tarfile.open(tmp_path / "a.tar") as archive:
        entries = {e.name: e for e in archive.getmembers()}
    assert {(e.uid, e.gid, e.uname) for e in entries.values()} == {(0, 0, "")}
    assert entries["sample-1/ops.py"].mode == 0o755 and entries["sample-1/README.md"].mode == 0o644


def test_the_readme_has_no_open_places(project):
    settings = json.loads((project / "release/release.json").read_text(encoding="utf-8"))
    for hooks in ({"notice": [], "close": [], "open": []}, {"notice": ["n"], "close": ["c"], "open": ["o"]}):
        text = server_release.readme({**settings, "hooks": hooks, "secrets": [{"file": "pay/key.json", "purpose": "支付"}]}, "amd64", "1.0")
        assert "__" not in text and "secrets/pay/key.json" in text
