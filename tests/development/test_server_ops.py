"""ops.py of the release package against a pretended Docker: what it refuses, and what is left after each failure."""

import ast
import gzip
import hashlib
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RELEASE, STACK = ROOT / "tools/server-go/release", ROOT / "tools/server-go/stack"

pytestmark = pytest.mark.skipif(os.name != "posix" or shutil.which("openssl") is None, reason="ops.py runs on Linux and macOS and needs openssl")


def settings():
    from grea.development import server_release

    databases = {owner: f"sample_{owner}" for owner in server_release.OWNERS}
    return {
        "contract": server_release.SETTINGS, "game": "sample", "package": "./cmd/server", "assets": [], "services": {"server": "server", "mysql": "mysql", "redis": "redis"},
        "databases": databases, "port": 8080, "socketPath": "/grea.client.v1.Client/Connect", "timeZone": "UTC", "images": server_release._images(),
        "memory": {"server": "1g", "mysql": "1g", "redis": "64m"}, "mysqlOptions": [], "home": "/srv/sample",
        "secrets": [{"file": "login/platform.json", "purpose": "平台登录"}],
        "hooks": {"notice": ["notice", "-minutes", "{minutes}"], "close": ["close", "-config", "{config}"], "open": ["open"]}, "resetSettings": ["module.openDate"], "certificateDays": 30,
        "operator": {"listen": "127.0.0.1:1", "publicUrl": "", "webOrigins": [], "startSeconds": 5, "stopSeconds": 5,
                     "backup": {"keepDaily": 2, "at": "04:30", "copyTo": "", "verifyRestore": True}, "disk": {"minFreePercent": 0, "minFreeMegabytes": 0},
                     "bandwidth": {"players": 0, "kilobitsPerPlayer": 0, "linkMegabits": 0}, "keepReleases": 3}}


class Machine:
    """A server with packages on it. The path has a space and Chinese in it on purpose."""

    def __init__(self, folder):
        from grea.development import server_release

        self.folder, self.home, self.file = folder / "服务器 一", folder / "服务器 一/安装 目录", folder / "docker.json"
        self.folder.mkdir()
        (folder / "bin").mkdir()
        fake = folder / "bin/docker"
        fake.write_text(f'#!/bin/sh\nexec "{sys.executable}" -I "{Path(__file__).parent / "server_ops/fake_docker.py"}" "$@"\n')
        fake.chmod(0o755)
        self.settings, self.release = settings(), server_release
        self.set(containers={}, databases={}, owners=list(self.settings["databases"].values()), migrations={}, broken=[], badMigration=[], badCheck=[], fail=[], crash=[],
                 calls=[], told=[], architecture="x86_64")
        machine = self

        class Answer(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(204 if machine.get("containers").get("server", {}).get("running") else 503)
                self.end_headers()

            def log_message(self, *_):
                pass
        self.http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Answer)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.settings["operator"]["listen"] = f"127.0.0.1:{self.http.server_port}"
        self.environment = {**os.environ, "PATH": f"{folder / 'bin'}:{os.environ['PATH']}", "FAKE_DOCKER": str(self.file), "GREA_SERVER_HOME": str(self.home), "LC_ALL": "C"}

    def get(self, key):
        for _ in range(50):  # the pretended docker may be writing it just now
            try:
                return json.loads(self.file.read_text(encoding="utf-8"))[key]
            except ValueError:
                threading.Event().wait(0.01)
        raise AssertionError("state is unreadable")

    def set(self, **values):
        state = json.loads(self.file.read_text(encoding="utf-8")) if self.file.exists() else {}
        self.file.write_text(json.dumps({**state, **values}), encoding="utf-8")

    def kit(self, version, **changes):
        kit = self.folder / f"sample-{version}"
        (kit / "stack").mkdir(parents=True)
        for name in ("mysql-entrypoint.sh", "mysql-init.sh", "redis.conf"):
            (kit / "stack" / name).write_text(version)
        shutil.copyfile(RELEASE / "ops.py", kit / "ops.py")
        (kit / "ops.py").chmod(0o755)
        shutil.copyfile(STACK / "credentials.py", kit / "credentials.py")
        (kit / "images.tar.gz").write_bytes(b"images")
        (kit / "compose.yaml").write_text("services: {}\n")
        chosen = {**self.settings, **changes}
        self.release.validate(chosen, "release.json")
        (kit / "release.json").write_text(json.dumps(chosen), encoding="utf-8")
        (kit / "server.json").write_text(json.dumps(self.release.server_config("sample", chosen["databases"], chosen["services"], 8080, {"openDate": ""})), encoding="utf-8")
        (kit / "package.json").write_text(json.dumps({"game": "sample", "version": version, "architecture": "amd64", "binary": "server", "tags": {"mysql": "m", "redis": "r"}}))
        self.release.write_sums(kit)
        return kit

    def run(self, *args, kit=None, code=0, text=None):
        script = (kit or self.home / "current") / "ops.py"
        done = subprocess.run([sys.executable, "-I", str(script), *map(str, args)], env=self.environment, input=text, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, encoding="utf-8", timeout=120, start_new_session=True)
        assert code is None or done.returncode == code, done.stdout
        return done.stdout

    def config(self, change=None):
        path = self.home / "etc/server.json"
        config = json.loads(path.read_text(encoding="utf-8"))
        if change:
            change(config)
            path.write_text(json.dumps(config), encoding="utf-8")
        return config

    def operator(self, **values):
        path = self.home / "etc/ops.json"
        path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), **values}), encoding="utf-8")

    def rows(self, *rows):
        databases = self.get("databases")
        if rows:
            databases["sample_game"] = {"saves": list(rows)}
            self.set(databases=databases)
        return databases["sample_game"].get("saves", [])

    @property
    def version(self):
        return json.loads((self.home / "current/package.json").read_text())["version"]

    @property
    def running(self):
        server = self.get("containers").get("server", {})
        return server["version"] if server.get("running") else None

    def whole(self, version, rows):
        """No half server: this version runs with these saves, and nothing is left to be done."""
        assert (self.version, self.running, self.rows()) == (version, version, list(rows))
        assert not (self.home / "state/operation.json").exists()

    def backups(self, purpose="*"):
        return sorted((self.home / "backup").glob(f"*-{purpose}.sql.gz"))


@pytest.fixture
def machine(tmp_path):
    made = Machine(tmp_path)
    yield made
    made.http.shutdown()


@pytest.fixture(scope="module")
def installed(tmp_path_factory):
    """Version 1 in use, with two saves. Every test gets a copy: an installation does not know where it lies."""
    machine = Machine(tmp_path_factory.mktemp("installed"))
    machine.run("install", kit=machine.kit("1"))
    machine.config(lambda c: c["gateway"].update(trustedProxies=["100.64.0.0/16"]))
    secret = machine.home / "secrets/login/platform.json"
    secret.write_text('{"appSecret":"do-not-tell-0123456789"}')
    secret.chmod(0o600)
    machine.run("start")
    machine.rows("甲", "乙")
    yield machine
    machine.http.shutdown()


@pytest.fixture
def server(machine, installed):
    shutil.copytree(installed.home, machine.home, symlinks=True)
    machine.set(**json.loads(installed.file.read_text(encoding="utf-8")))
    machine.operator(listen=machine.settings["operator"]["listen"])
    return machine


def test_the_script_runs_on_python_3_8_with_the_standard_library():
    for path in (RELEASE / "ops.py", STACK / "credentials.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), feature_version=(3, 8))
        names = {n.name.split(".")[0] for x in ast.walk(tree) if isinstance(x, ast.Import) for n in x.names} | {
            x.module.split(".")[0] for x in ast.walk(tree) if isinstance(x, ast.ImportFrom)}
        assert names <= set(sys.stdlib_module_names) | {"credentials"}


def test_a_fresh_installation_names_everything_that_is_missing(machine):
    said = machine.run("install", kit=machine.kit("1"))
    assert "可信代理" in said and "platform.json" in said
    said = machine.run("start", code=1)
    assert "trustedProxies" in said and "platform.json" in said and machine.get("containers") == {}
    assert all(p.stat().st_mode & 0o077 == 0 for p in (machine.home / "secrets").rglob("*"))
    for value, word in ((["0.0.0.0/0"], "所有地址"), (["192.0.2.0/24"], "示例网段"), (["100.64.0.1/16"], "写错")):
        machine.config(lambda c: c["gateway"].update(trustedProxies=value))
        assert word in machine.run("start", code=1)
    assert "已经装过" in machine.run("install", kit=machine.kit("2"), code=1)


def test_an_interrupted_installation_and_first_start_can_be_repeated(machine):
    kit = machine.kit("1")
    machine.set(fail=["load"])
    machine.run("install", kit=kit, code=1)
    assert not (machine.home / "current").exists()
    secret = (machine.home / "secrets/mysql/root.password").read_text()
    machine.run("install", kit=kit)
    assert (machine.home / "secrets/mysql/root.password").read_text() == secret
    machine.config(lambda c: c["gateway"].update(trustedProxies=["100.64.0.0/16"]))
    (machine.home / "secrets/login/platform.json").write_text("{}")
    (machine.home / "secrets/login/platform.json").chmod(0o600)
    machine.set(fail=["up -d --wait --wait-timeout 300 mysql"])  # the first initialization broke off
    said = machine.run("start")
    assert "清掉重来" in said and any("rm -rf /data" in call for call in machine.get("calls"))
    machine.set(fail=["up -d --wait --wait-timeout 300 mysql"], calls=[])  # later the same failure never clears anything
    machine.run("start", code=1)
    assert not any("rm -rf" in call for call in machine.get("calls"))


def test_two_upgrades_and_every_way_back(server):
    server.set(migrations={"2": ["gifts"]})
    server.run("upgrade", kit=server.kit("2"))
    server.whole("2", ["甲", "乙"])
    server.rows("甲", "乙", "丙")
    server.run("rollback")
    server.whole("1", ["甲", "乙", "丙"])
    server.run("rollback")
    server.whole("2", ["甲", "乙", "丙"])
    server.run("upgrade", kit=server.kit("3"))
    server.whole("3", ["甲", "乙", "丙"])
    server.rows("丁")
    assert "要输入的是" in server.run("rollback", "--data", text="yes\n", code=1)
    server.whole("3", ["丁"])
    server.run("rollback", "--data", text="ROLLBACK DATA\n")
    server.whole("2", ["甲", "乙", "丙"])
    # 2 was not made from 3: there are no saves that belong to a step back with saves from here.
    assert "没有能一起退的存档" in server.run("rollback", "--data", "--confirm", "ROLLBACK DATA", code=1)


def test_players_are_told_before_the_server_stops(server):
    server.set(told=[], calls=[])
    server.run("upgrade", kit=server.kit("2", hooks={"notice": ["other"], "close": [], "open": []}))
    # The commands of the running version, not those of the new package.
    assert server.get("told") == [["1", "notice", "-minutes", "0"], ["1", "close", "-config", "/app/etc/server.json"]]
    calls = server.get("calls")
    places = [next(i for i, call in enumerate(calls) if word in call) for word in ("/app/server notice", "/app/server close", "stop server")]
    assert places == sorted(places)
    server.set(fail=["/app/server other"])
    assert "没有先通知" in server.run("restart")  # a message that cannot be sent does not keep the server from stopping
    assert "没有写关入口的命令" in server.run("close", code=1)


def test_a_closed_door_stays_closed(server):
    server.run("close")
    server.set(told=[])
    server.run("restart")
    assert ["1", "close", "-config", "/app/etc/server.json"] == server.get("told")[-1]
    assert "入口关着" in server.run("status")
    server.run("open")
    assert "入口开着" in server.run("status")


def test_a_program_that_cannot_run_is_refused_without_stopping(server):
    server.set(badCheck=["2"], calls=[])
    said = server.run("upgrade", kit=server.kit("2"), code=1)
    assert "已退回 1" in said and not any("stop server" in call for call in server.get("calls"))
    server.whole("1", ["甲", "乙"])
    assert not (server.home / "releases/2").exists()
    server.set(badCheck=[])
    server.run("upgrade", kit=server.folder / "sample-2")  # the same package again, once it can run
    server.whole("2", ["甲", "乙"])


@pytest.mark.parametrize("problem", ["broken", "badMigration"])
def test_a_failed_upgrade_goes_back_by_itself(server, problem):
    server.set(migrations={"2": ["gifts"]}, **{problem: ["2"]})
    before = server.get("databases")
    said = server.run("upgrade", kit=server.kit("2"), code=1)
    assert "已退回 1" in said and server.get("databases") == before  # the new table is gone, too
    server.whole("1", ["甲", "乙"])
    assert list((server.home / "releases").glob("2-failed-*"))
    server.set(broken=[], badMigration=[])
    server.run("upgrade", kit=server.folder / "sample-2")
    server.whole("2", ["甲", "乙"])


@pytest.mark.parametrize("moment", ["load -i", "check -config", "stop server", "exec mysqldump", "migrate -config", "up -d --no-deps server"])
def test_a_power_cut_at_any_moment_can_be_taken_back(server, moment):
    server.set(migrations={"2": ["gifts"]})
    before, kit = server.get("databases"), server.kit("2")
    server.set(crash=[moment.replace("exec mysqldump", "mysqldump")])
    server.run("upgrade", kit=kit, code=-9)
    assert "recover" in server.run("start", code=1) and "recover" in server.run("backup", code=1)
    assert "没有做完" in server.run("status")
    server.set(containers={})
    said = server.run("recover")
    if moment in ("load -i", "check -config"):  # nothing had been stopped; Docker brings the old server back by itself
        assert "已退回 1" in said
    server.whole("1", ["甲", "乙"])
    left = [p.name for p in (server.home / "releases").iterdir() if p.name != "1"]
    assert not left if moment in ("load -i", "check -config", "stop server", "exec mysqldump") else left[0].startswith("2-failed-")
    assert server.get("databases") == before and "没有做到一半" in server.run("recover")


def test_a_power_cut_while_going_back_and_after_the_last_step(server):
    server.set(broken=["2"], crash=["restart redis"])
    server.run("upgrade", kit=server.kit("2"), code=-9)
    server.run("recover")
    server.whole("1", ["甲", "乙"])
    # The new release is in place, only the note was not cleared: this upgrade counts as done.
    server.set(broken=[])
    server.run("upgrade", kit=server.kit("3"))
    (server.home / "state/operation.json").write_text(json.dumps(
        {"operation": "upgrade", "phase": "change", "keep": "1", "target": "3", "discard": True, "running": True, "startedAt": "now", "backup": "none.sql.gz"}))
    server.rows("甲", "乙", "丙")
    assert "已经做完" in server.run("recover")
    server.whole("3", ["甲", "乙", "丙"])


def test_a_failed_way_back_stops_and_says_what_to_do(server):
    server.set(broken=["2"], fail=["restart redis"])
    said = server.run("upgrade", kit=server.kit("2"), code=1)
    assert "也没有退回去" in said and "recover" in said and server.running is None
    server.run("recover")
    server.whole("1", ["甲", "乙"])


def damaged(path, how):
    raw = path.read_bytes()
    if how == "short":
        return raw[: len(raw) // 2]
    if how == "flipped":
        return raw[:40] + bytes([raw[40] ^ 255]) + raw[41:]
    text = gzip.decompress(raw).decode()
    return gzip.compress((text.replace("-- Dump completed\n", "") if how == "cut" else text.replace("sample_chat", "other_chat")).encode())


@pytest.mark.parametrize("how,word", [("short", "坏了"), ("flipped", "坏了"), ("cut", "不完整"), ("foreign", "不是这个服务器的"), ("sum", "校验值不一样")])
def test_damaged_backups_are_refused_without_stopping(server, how, word):
    made = Path(server.run("backup").splitlines()[0])
    bad = made if how == "sum" else server.folder / "bad.sql.gz"
    bad.write_bytes(damaged(made, "flipped" if how == "sum" else how))
    server.set(calls=[])
    assert word in server.run("restore", bad, "--confirm", f"RESTORE {bad.name[:-7]}", code=1)
    assert word in server.run("verify", bad, code=1)
    assert not any("stop server" in call for call in server.get("calls"))
    server.whole("1", ["甲", "乙"])


def test_restore_asks_first_and_keeps_what_it_replaces(server):
    made = Path(server.run("backup").splitlines()[0])
    server.rows("丙")
    server.config(lambda c: c["module"].update(openDate="2030-01-01"))
    phrase = f"RESTORE {made.name[:-7]}"
    assert "什么都没有动" in server.run("restore", made, text="\n", code=1)
    server.whole("1", ["丙"])
    server.run("restore", made, "--settings", text=phrase + "\n")
    server.whole("1", ["甲", "乙"])
    assert server.config()["module"]["openDate"] == ""
    replaced = server.backups("replaced")[0]
    assert "丙".encode() in gzip.decompress(replaced.read_bytes())
    server.set(broken=["1"])  # the server does not come up with the restored saves: the replaced ones return
    server.run("restore", replaced, "--confirm", f"RESTORE {replaced.name[:-7]}", code=1)
    server.set(broken=[])
    server.run("recover")
    server.whole("1", ["甲", "乙"])


def test_reset_asks_first_and_can_be_regretted(server):
    server.run("upgrade", kit=server.kit("2"))
    assert "只能改" in server.run("reset", "--set", "gateway.listen=1", "--confirm", "RESET sample", code=1)
    assert "什么都没有动" in server.run("reset", "--confirm", "yes", code=1)
    server.whole("2", ["甲", "乙"])
    server.run("reset", "--set", "module.openDate=2030-01-01", "--confirm", "RESET sample")
    server.whole("2", [])
    assert server.config()["module"]["openDate"] == "2030-01-01"
    server.run("rollback", "--data", "--confirm", "ROLLBACK DATA", code=1)  # those saves are older than the reset
    made = server.backups("reset")[0]
    server.run("restore", made, "--settings", "--confirm", f"RESTORE {made.name[:-7]}")
    server.whole("2", ["甲", "乙"])
    assert server.config()["module"]["openDate"] == ""


def test_missing_keys_and_a_full_disk_are_named_before_anything_stops(server):
    kit = server.kit("2", secrets=[*server.settings["secrets"], {"file": "pay/key.json", "purpose": "支付"}])
    server.set(calls=[])
    assert "pay/key.json（支付）" in server.run("upgrade", kit=kit, code=1)
    (server.home / "secrets/common/redis.password").rename(server.folder / "hidden")
    assert "redis.password" in server.run("restart", code=1)
    (server.folder / "hidden").rename(server.home / "secrets/common/redis.password")
    server.operator(disk={"minFreePercent": 0, "minFreeMegabytes": 1 << 40})
    for args in (("backup",), ("restart",), ("upgrade",)):
        assert "磁盘" in server.run(*args, kit=server.folder / "sample-2" if args == ("upgrade",) else None, code=1)
    assert not any("stop server" in call for call in server.get("calls")) and not (server.home / "releases/2").exists()
    server.whole("1", ["甲", "乙"])
    server.operator(disk={"minFreePercent": 0, "minFreeMegabytes": 0})


@pytest.mark.parametrize("damage", ["changed", "missing", "architecture"])
def test_a_damaged_or_wrong_package_is_refused(server, damage):
    kit = server.kit("2")
    if damage == "changed":
        (kit / "images.tar.gz").write_bytes(b"imagez")
    elif damage == "missing":
        (kit / "stack/redis.conf").unlink()
    else:
        server.set(architecture="aarch64")
    said = server.run("upgrade", kit=kit, code=1)
    assert {"changed": "坏了", "missing": "少了", "architecture": "这台机器是"}[damage] in said
    server.whole("1", ["甲", "乙"])


def test_an_older_program_that_does_not_know_a_setting(server):
    server.run("upgrade", kit=server.kit("2"))
    server.config(lambda c: c["module"].update(fresh=True))
    server.set(badCheck=["1"])
    assert "--old-settings" in server.run("rollback", code=1)
    server.whole("2", ["甲", "乙"])
    server.run("rollback", "--old-settings")
    server.whole("1", ["甲", "乙"])
    assert "fresh" not in server.config()["module"]


def test_daily_backups_are_kept_for_the_configured_days_and_copied_only_to_another_disk(server, monkeypatch):
    for _ in range(3):
        server.run("backup", "daily")
    manual = server.run("backup").splitlines()[0]
    assert len(server.backups("daily")) == 2 and Path(manual).exists()
    assert len(list((server.home / "backup").glob("*-daily.json"))) == 2
    folder = server.folder / "copies"
    folder.mkdir()
    server.operator(backup={"keepDaily": 2, "at": "04:30", "copyTo": str(folder), "verifyRestore": True})
    said = server.run("backup", code=1)
    assert "同一块盘" in said and len(server.backups("manual")) == 2  # the copy failed, the backup is there


def test_the_daily_backup_is_scheduled_once_beside_other_entries(server):
    table, tool = server.folder / "crontab", server.folder.parent / "bin/crontab"
    table.write_text("0 1 * * * /usr/bin/other\n")
    tool.write_text(f'#!/bin/sh\n[ "$1" = -l ] && exec cat "{table}"\nexec cat > "{table}"\n')
    tool.chmod(0o755)
    server.run("schedule")
    server.operator(backup={**server.settings["operator"]["backup"], "at": "05:07"})
    server.run("schedule")
    lines = table.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "0 1 * * * /usr/bin/other" and len(lines) == 2 and lines[1].startswith("7 5 * * * '") and "backup daily" in lines[1]
    done = subprocess.run(["sh", "-c", lines[1].split(" ", 5)[5]], env=server.environment, capture_output=True)  # the line works although the path has a space
    assert done.returncode == 0 and len(server.backups("daily")) == 1


def test_checks_say_what_was_not_looked_at(server):
    found = {item["id"]: item for item in json.loads(server.run("check", "--json", code=1))}
    assert {found[k]["state"] for k in ("certificate", "origins", "bandwidth")} == {"not_run"}
    assert found["backupCopy"]["state"] == "problem" and found["proxies"]["state"] == "ok" and found["secrets"]["state"] == "ok"
    server.operator(bandwidth={"players": 1000, "kilobitsPerPlayer": 20, "linkMegabits": 10}, webOrigins=["https://game.example.com"], publicUrl="http://game.example.com")
    server.config(lambda c: c["gateway"].update(trustedProxies=["100.65.0.0/16"]))
    found = {item["id"]: item for item in json.loads(server.run("check", "--json", code=1))}
    assert found["bandwidth"]["state"] == "problem" and "20.0 Mbps" in found["bandwidth"]["message"]
    assert found["origins"]["state"] == "problem" and found["certificate"]["state"] == "problem"
    assert found["proxies"]["state"] == "warning" and "100.64.0.2" in found["proxies"]["message"]


def test_old_releases_are_cleared_and_backups_are_not(server):
    for version in "2345":
        server.run("upgrade", kit=server.kit(version))
    assert sorted(p.name for p in (server.home / "releases").iterdir()) == ["3", "4", "5"]
    assert len(server.backups("upgrade")) == 4 and "image rm sample-server:2" in server.get("calls")


def test_secrets_appear_nowhere_in_what_is_said_or_kept(server):
    said = [server.run("upgrade", kit=server.kit("2")), server.run("check", code=1), server.run("status"), server.run("logs")]
    values = {p.read_text().strip() for p in (server.home / "secrets").rglob("*") if p.suffix in (".password", ".dsn")} | {"do-not-tell-0123456789"}
    kept = [p.read_bytes() for p in server.home.rglob("*") if p.is_file() and "secrets" not in p.relative_to(server.home).parts]
    assert len(values) > 10
    for value in values:
        assert not any(value in text for text in said) and not any(value.encode() in data for data in kept) and value not in " ".join(server.get("calls"))


def test_only_one_thing_at_a_time(server):
    from grea.host.files import lock_descriptor

    with (server.home / "state/lock").open("w") as stream:
        lock_descriptor(stream.fileno())
        assert "正在做事" in server.run("restart", code=1)
        server.run("status")


def test_administrator_commands_go_to_the_game_program(server):
    from grea.host.files import lock_descriptor

    server.set(told=[], calls=[])
    server.run("admin", "grant", "甲 乙", "--items", "currency/coins:5", "--note", "掉线 补偿")
    version, *words = server.get("told")[0]
    assert (version, *words[:5]) == ("1", "admin", "grant", "-config", "/app/etc/server.json", "-by") and words[6] == "-zone"
    assert words[8:] == ["甲 乙", "--items", "currency/coins:5", "--note", "掉线 补偿"] and re.fullmatch(r"[+-]\d\d:\d\d", words[7])
    server.run("admin")
    assert server.get("told")[-1] == ["1", "admin", "help"]
    # What the game program answers is the answer.
    server.set(fail=["/app/server admin audit"])
    server.run("admin", "audit", code=1)
    # Looking is always possible; changing something waits for a backup or an upgrade to end.
    with (server.home / "state/lock").open("w") as stream:
        lock_descriptor(stream.fileno())
        server.run("admin", "find", "甲")
        assert "正在做事" in server.run("admin", "kick", "甲", "--reason", "x", "--yes", code=1)
    # With the server stopped another container does it, as long as the database runs.
    containers = server.get("containers")
    containers["server"]["running"] = False
    server.set(containers=containers, calls=[])
    server.run("admin", "grant", "甲", "--yes")
    assert any("run --rm --no-deps -T server admin grant -config" in call for call in server.get("calls"))
    server.run("stop")
    assert "数据库没有运行" in server.run("admin", "bans", code=1)


def test_sums_cover_the_whole_package(machine):
    kit = machine.kit("1")
    rows = dict(reversed(line.split("  ")) for line in (kit / "SHA256SUMS").read_text().splitlines())
    assert set(rows) == {p.relative_to(kit).as_posix() for p in kit.rglob("*") if p.is_file()} - {"SHA256SUMS"}
    assert rows["ops.py"] == hashlib.sha256((kit / "ops.py").read_bytes()).hexdigest()
