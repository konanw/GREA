"""Rehearse an upgrade of a released server on this machine: every way forward and every way back, with real failures.

Installs the old package into a temporary folder with its own containers and port, lets the project's own command play
on it, upgrades, and then breaks things on purpose: a program that does not start, a power cut in the middle, a damaged
backup, a missing key, a full disk. After every step the players' own view and every table are compared.
"""
import contextlib
import datetime
import json
import os
import platform
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from jsonschema import Draft202012Validator

from grea.contracts.server_release import REHEARSAL, REHEARSAL_DOCUMENT
from grea.kernel.errors import fail
from grea.kernel.io import safe

from .server_release import _sha256, write_sums

MIGRATIONS = ".grea_migrations"
MACHINES = {"x86_64": "amd64", "aarch64": "arm64"}


class StepFailed(Exception):
    pass


def expect(condition, message):
    if not condition:
        raise StepFailed(message)


def docker(*args):
    return subprocess.run(["docker", *map(str, args)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)


def unpack(package, folder):
    """The one folder of a package. Entries that would leave the target are refused by the tar filter."""
    folder.mkdir()
    with tarfile.open(package) as archive:
        archive.extractall(folder, filter="data")
    kits = list(folder.iterdir())
    if len(kits) != 1 or not (kits[0] / "ops.py").is_file():
        fail("SERVER_REHEARSAL_PACKAGE", str(package), "Expected a package made by grea server release-pack")
    return kits[0]


def changed(before, after, ignore=()):
    """Tables that differ. A table that only one side has counts as different."""
    return sorted(name for name in {*before, *after} if before.get(name) != after.get(name) and name not in ignore)


def upgraded(was, now, ignore=()):
    """What the new release did to the tables, and the sentence for the report. A column added to an empty table shows
    only in the shapes, which backups made by older releases do not have."""
    content = changed(was["tables"], now["tables"], ignore)
    old, new = was.get("shapes", {}), now.get("shapes", {})
    reshaped = [name for name in changed(old, new) if name in old and name in new]
    found = sorted({*content, *reshaped})
    real = [name for name in found if not name.endswith(MIGRATIONS)]
    message = "新版本改了这些表，核对是不是应该改的：" + "、".join(real) if real else "没有别的表变化"
    if reshaped:
        message += "。其中改了列或索引的：" + "、".join(reshaped)
    return found, message


class Watch(threading.Thread):
    """Asks the port players use ten times a second and remembers when nobody answered."""

    def __init__(self, url):
        super().__init__(daemon=True)
        self.url, self.done, self.gaps, self.since = url, threading.Event(), [], None

    def answers(self):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(self.url + "/healthz", timeout=1) as reply:
                return reply.status == 204
        except urllib.error.HTTPError as error:
            return error.code == 429  # the server is there, only this client asks too often
        except (OSError, ValueError):
            return False

    def run(self):
        while not self.done.wait(0.1):
            now, good = time.monotonic(), self.answers()
            if not good and self.since is None:
                self.since = now
            elif good and self.since is not None:
                self.gaps.append(now - self.since)
                self.since = None

    def stop(self):
        self.done.set()
        self.join()
        if self.since is not None:
            self.gaps.append(time.monotonic() - self.since)
        return round(sum(self.gaps), 1)


class Rehearsal:
    def __init__(self, old, new, work, play, secrets, config):
        self.work, self.play_command, self.steps, self.log = work, play, [], (work / "transcript.log").open("w", encoding="utf-8", newline="\n")
        self.old, self.new = unpack(old, work / "old"), unpack(new, work / "new")
        self.secrets_from, self.config_from = secrets, config
        self.home, self.project = work / "server", f"grea-rehearsal-{os.getpid()}"
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.environment = {**os.environ, "GREA_SERVER_HOME": str(self.home), "GREA_SERVER_PROJECT": self.project, "GREA_SERVER_LISTEN": f"127.0.0.1:{self.port}"}
        self.players, self.derived, self.quiet = work / "players", [], set()
        self.players.mkdir()

    # ---------- tools ----------

    def package(self, kit):
        return json.loads((kit / "package.json").read_text(encoding="utf-8"))

    def write(self, text):
        self.log.write(text.rstrip() + "\n")
        self.log.flush()

    def ops(self, *args, kit=None, good=True):
        """Run the operations script of the installed release, or of an unpacked package."""
        script = (kit or self.home / "current") / "ops.py"
        self.write(f"$ {script.parent.name}/ops.py {' '.join(map(str, args))}")
        done = subprocess.run([sys.executable, "-I", str(script), *map(str, args)], env=self.environment, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", timeout=3600)
        self.write(done.stdout + f"[exit {done.returncode}]")
        if good is not None:
            expect((done.returncode == 0) == good, ("ops.py " + str(args[0]) + (" failed: " if good else " succeeded but had to refuse: ")) + done.stdout.strip()[-1500:])
        return done.stdout

    def play(self, stage):
        if not self.play_command:
            return
        done = subprocess.run([*self.play_command, stage], env=self.player_environment(), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800)
        self.write(f"$ <play> {stage}\n{done.stdout}{done.stderr}[exit {done.returncode}]")
        expect(done.returncode == 0, f"the play command failed at {stage}: {(done.stderr or done.stdout).strip()[-800:]}")

    def player_environment(self):
        return {**os.environ, "GREA_REHEARSAL_URL": self.url, "GREA_REHEARSAL_DIR": str(self.players)}

    def remember(self, name):
        """What the players know now, to be compared after the saves went back to this moment."""
        shutil.copytree(self.players, self.work / f"players-{name}")

    def recall(self, name):
        shutil.rmtree(self.players)
        shutil.copytree(self.work / f"players-{name}", self.players)

    def tables(self):
        """Digest of every table now, from a backup made without stopping the server."""
        before = set((self.home / "backup").glob("*.sql.gz"))
        self.ops("backup")
        made = (set((self.home / "backup").glob("*.sql.gz")) - before).pop()
        return self.facts(made)["tables"], made

    @staticmethod
    def facts(backup):
        return json.loads(backup.with_name(backup.name.removesuffix(".sql.gz") + ".json").read_text(encoding="utf-8"))

    def version(self):
        return self.package(self.home / "current")["version"]

    def variant(self, suffix, image=None, edit=None):
        """The new package again under another version, to upgrade once more or to be broken."""
        kit = self.work / f"kit-{suffix}"
        shutil.copytree(self.new, kit, copy_function=self.link)
        package = self.package(kit)
        game, original = package["game"], package["version"]
        package["version"] = f"{original}-{suffix}"
        for name, text in {"package.json": json.dumps(package, ensure_ascii=False, indent=1) + "\n", **({"compose.yaml": edit((kit / "compose.yaml").read_text(encoding="utf-8"))} if edit else {})}.items():
            (kit / name).unlink()  # a hard link: never write through it
            (kit / name).write_text(text, encoding="utf-8", newline="\n")
        (kit / "SHA256SUMS").unlink()
        write_sums(kit)
        tag = f"{game}-server:{package['version']}"
        done = docker("tag", image or f"{game}-server:{original}", tag)
        expect(done.returncode == 0, done.stderr)
        self.derived.append(tag)
        return kit

    @staticmethod
    def link(source, target):
        try:
            os.link(source, target)
        except OSError:
            shutil.copy2(source, target)

    def containers(self):
        return docker("ps", "-aq", "--filter", f"label=com.docker.compose.project={self.project}").stdout.split()

    @contextlib.contextmanager
    def step(self, key, title):
        """One step of the report. A failure ends the rehearsal: later steps would only repeat it."""
        entry = {"id": key, "title": title, "state": "passed", "message": ""}
        self.steps.append(entry)
        self.write(f"\n== {title}")
        try:
            yield entry
        except (StepFailed, OSError, subprocess.SubprocessError, ValueError, KeyError) as error:
            entry.update(state="failed", message=str(error) or repr(error))
            self.write(f"FAILED: {error}")
            raise StepFailed(key) from error

    @contextlib.contextmanager
    def watched(self, entry):
        watch = Watch(self.url)
        watch.start()
        try:
            yield
        finally:
            entry["downSeconds"] = watch.stop()

    def compare(self, entry, before, after, what):
        found = changed(before, after, self.quiet)
        entry["changedTables"] = found
        expect(not found, f"{what}: {', '.join(found)} changed")

    # ---------- the rehearsal ----------

    def run(self):
        old, new = self.package(self.old)["version"], self.package(self.new)["version"]
        with self.step("install", f"从零安装 {old}，建表并启动，造几个玩家") as entry:
            self.ops("install", kit=self.old)
            self.configure()
            self.ops("start")
            self.play("seed")
            self.play("verify")
        with self.step("restart", "只重启一次，记下服务器自己会改的表") as entry:
            before, _ = self.tables()
            with self.watched(entry):
                self.ops("restart")
            after, _ = self.tables()
            self.quiet = set(changed(before, after))
            entry["message"] = "以后不算差别的表：" + ("、".join(sorted(self.quiet)) or "没有")

        self.first_upgrade(old, new)
        self.program_back(old, new)
        self.second_upgrade(new)
        self.broken_programs(new)
        self.power_cut(new)
        self.saves_back(new)
        self.bad_inputs()
        self.restore_and_reset()
        self.leaks()

    def configure(self):
        """Settings a person would fill in, with values that only suit this machine."""
        path = self.home / "etc/server.json"
        config = json.loads((self.config_from or path).read_text(encoding="utf-8"))
        if config["gateway"].get("proxyTermination") and not config["gateway"].get("trustedProxies"):
            config["gateway"]["trustedProxies"] = ["127.0.0.1/32"]
        path.write_text(json.dumps(config, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
        self.operator(disk={"minFreePercent": 0, "minFreeMegabytes": 0})
        if self.secrets_from:
            for source in sorted(p for p in self.secrets_from.rglob("*") if p.is_file()):
                target = self.home / "secrets" / source.relative_to(self.secrets_from)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
                target.chmod(0o600)

    def operator(self, **values):
        path = self.home / "etc/ops.json"
        path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), **values}, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")

    def upgrade_online(self, entry, kit):
        """Upgrade while a player is connected. Returns why the notice was not checked, or nothing."""
        reason = "没有给 --play" if not self.play_command else "" if json.loads((self.home / "current/release.json").read_text(encoding="utf-8"))["hooks"]["notice"] else "正在运行的版本没有写 hooks.notice"
        player = None
        if not reason:
            player = subprocess.Popen([*self.play_command, "online"], env=self.player_environment(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")
            first = player.stdout.readline()
            if first.strip() != "connected":
                player.kill()
                raise StepFailed(f"the play command did not connect: {first}{player.stdout.read()}")
        try:
            with self.watched(entry):
                self.ops("upgrade", kit=kit)
            if player:
                said, _ = player.communicate(timeout=60)
                self.write(f"$ <play> online\nconnected\n{said}[exit {player.returncode}]")
                expect(player.returncode == 0, f"the connected player was not told before the end: {said.strip()[-500:]}")
        finally:
            if player and player.poll() is None:
                player.kill()
        return reason

    def told(self, reason):
        self.steps.append({"id": "notice", "title": "停服以前，在线的人先收到通知再断开", "state": "not_run" if reason else "passed", "message": reason})

    def first_upgrade(self, old, new):
        with self.step("upgrade", f"升级 {old} → {new}") as entry:
            reason = self.upgrade_online(entry, self.new)
            expect(self.version() == new, "the version did not change")
            record = json.loads((self.home / "current/record.json").read_text(encoding="utf-8"))
            was = self.facts(self.home / "backup" / record["backup"])
            _, made = self.tables()
            entry["changedTables"], entry["message"] = upgraded(was, self.facts(made), self.quiet)
            self.play("verify")
        self.first_notice = reason

    def program_back(self, old, new):
        with self.step("rollback", f"玩一阵，只把程序退回 {old}，进度留着") as entry:
            self.play("seed")
            before, _ = self.tables()
            with self.watched(entry):
                self.ops("rollback")
            expect(self.version() == old, "the version did not change")
            after, _ = self.tables()
            self.compare(entry, before, after, "after the program went back")
            self.play("verify")
            self.play("seed")
        with self.step("forward", f"再换到 {new}") as entry:
            before, _ = self.tables()
            with self.watched(entry):
                self.ops("rollback")
            expect(self.version() == new, "the version did not change")
            after, _ = self.tables()
            self.compare(entry, before, after, "after the new program came back")
            self.play("verify")

    def second_upgrade(self, new):
        with self.step("upgradeAgain", f"接着再升一次，{new} → {new}-again") as entry:
            kit = self.variant("again")
            before, _ = self.tables()
            self.remember("again")
            reason = self.upgrade_online(entry, kit)
            expect(self.version() == f"{new}-again", "the version did not change")
            after, _ = self.tables()
            self.play("verify")
            self.compare(entry, before, after, "after the second upgrade") if reason else entry.update(changedTables=changed(before, after, self.quiet))
        self.told(self.first_notice and reason)

    def broken_programs(self, new):
        current = f"{new}-again"
        with self.step("refused", "新版本的程序根本跑不了：不停服就拒绝") as entry:
            package = self.package(self.new)
            kit = self.variant("refused", image=f"{package['game']}-redis:{package['tags']['redis']}")
            with self.watched(entry):
                self.ops("upgrade", kit=kit, good=False)
            expect(self.version() == current, "the version changed")
            expect(entry["downSeconds"] == 0, f"the server was away for {entry['downSeconds']} s although nothing had to stop")
            expect(not (self.home / "releases" / f"{new}-refused").exists(), "the refused release was left behind")
            self.play("verify")
        with self.step("startFails", "新版本改完表却起不来：自己退回") as entry:
            kit = self.variant("broken", edit=lambda text: text.replace("/app/etc/server.json", "/app/etc/missing.json"))
            self.operator(startSeconds=30)
            before, _ = self.tables()
            with self.watched(entry):
                said = self.ops("upgrade", kit=kit, good=False)
            expect("已退回" in said, "the script did not say that it went back")
            expect(self.version() == current, "the version changed")
            after, _ = self.tables()
            self.compare(entry, before, after, "after the failed upgrade")
            self.play("verify")
            self.operator(startSeconds=150)

    def power_cut(self, new):
        with self.step("powerCut", "升级到一半断电：再开机时退回") as entry:
            self.play("seed")
            before, _ = self.tables()
            kit = self.variant("cut")
            journal = self.home / "state/operation.json"
            with self.watched(entry):
                process = subprocess.Popen([sys.executable, "-I", str(kit / "ops.py"), "upgrade"], env=self.environment, stdin=subprocess.DEVNULL,
                                           stdout=self.log, stderr=subprocess.STDOUT, start_new_session=True)
                try:
                    deadline = time.monotonic() + 900
                    while process.poll() is None and time.monotonic() < deadline:
                        with contextlib.suppress(OSError, ValueError):
                            if json.loads(journal.read_text(encoding="utf-8"))["phase"] == "change":
                                break
                        time.sleep(0.01)
                    expect(process.poll() is None, "the upgrade ended before it could be interrupted")
                finally:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                docker("kill", *self.containers())
                expect("recover" in self.ops("start", good=False), "start did not point to recover")
                self.ops("recover")
            expect(self.version() == f"{new}-again" and not journal.exists(), "the interrupted upgrade was not undone")
            after, _ = self.tables()
            self.compare(entry, before, after, "after the power cut")
            self.play("verify")

    def saves_back(self, new):
        with self.step("rollbackData", f"连存档一起退回 {new}") as entry:
            record = json.loads((self.home / "current/record.json").read_text(encoding="utf-8"))
            before = self.facts(self.home / "backup" / record["backup"])["tables"]
            self.ops("rollback", "--data", "--confirm", "yes", good=False)
            with self.watched(entry):
                self.ops("rollback", "--data", "--confirm", "ROLLBACK DATA")
            expect(self.version() == new, "the version did not change")
            after, _ = self.tables()
            self.compare(entry, before, after, "compared with the saves before the upgrade")
            self.recall("again")
            self.play("verify")

    def bad_inputs(self):
        with self.step("damagedBackup", "坏的备份：不停服就拒绝") as entry:
            _, made = self.tables()
            raw = made.read_bytes()
            place = self.work / "damaged"
            place.mkdir()
            short, flipped, sidecar = place / "short.sql.gz", place / "flipped.sql.gz", place / made.name
            short.write_bytes(raw[: len(raw) // 2])
            middle = len(raw) // 2
            flipped.write_bytes(raw[:middle] + bytes([raw[middle] ^ 0xFF]) + raw[middle + 1:])
            sidecar.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
            shutil.copyfile(made.with_name(made.name.removesuffix(".sql.gz") + ".json"), place / (made.name.removesuffix(".sql.gz") + ".json"))
            with self.watched(entry):
                for path in (short, flipped, sidecar):
                    self.ops("restore", path, "--confirm", f"RESTORE {path.name.removesuffix('.sql.gz')}", good=False)
            expect(entry["downSeconds"] == 0, "the server stopped for a damaged backup")
            self.play("verify")
        with self.step("missingSecret", "缺密钥：不停服就拒绝") as entry:
            kit, secret = self.variant("keyless"), self.home / "secrets/common/redis.password"
            hidden = self.work / "hidden"
            secret.rename(hidden)
            try:
                with self.watched(entry):
                    for said in (self.ops("restart", good=False), self.ops("upgrade", kit=kit, good=False)):
                        expect("redis.password" in said, "the missing file is not named")
            finally:
                hidden.rename(secret)
            expect(entry["downSeconds"] == 0, "the server stopped although a key was missing")
        with self.step("fullDisk", "磁盘不够：不停服就拒绝（把要留的余量调到比整块盘还大来试）") as entry:
            total = shutil.disk_usage(self.home).total >> 20
            self.operator(disk={"minFreePercent": 0, "minFreeMegabytes": total + 1})
            with self.watched(entry):
                for said in (self.ops("backup", good=False), self.ops("upgrade", kit=kit, good=False)):
                    expect("磁盘" in said, "the disk is not named")
            self.operator(disk={"minFreePercent": 0, "minFreeMegabytes": 0})
            expect(entry["downSeconds"] == 0, "the server stopped although the disk was full")

    def restore_and_reset(self):
        with self.step("restore", "用备份恢复") as entry:
            before, made = self.tables()
            self.remember("backup")
            self.play("seed")
            with self.watched(entry):
                self.ops("restore", made, "--confirm", f"RESTORE {made.name.removesuffix('.sql.gz')}")
            after, _ = self.tables()
            self.compare(entry, before, after, "compared with the backup")
            self.recall("backup")
            self.play("verify")
        with self.step("reset", "清档重开，再反悔") as entry:
            game = self.package(self.home / "current")["game"]
            before, _ = self.tables()
            self.ops("reset", "--confirm", "RESET", good=False)
            with self.watched(entry):
                self.ops("reset", "--confirm", f"RESET {game}")
            empty, _ = self.tables()
            made = max((self.home / "backup").glob("*-reset.sql.gz"))
            if self.play_command:
                expect(changed(before, empty, self.quiet), "the saves were not cleared")
                try:
                    self.play("verify")
                except StepFailed:
                    pass
                else:
                    raise StepFailed("the players are still there after the reset")
            self.ops("rollback", "--data", "--confirm", "ROLLBACK DATA", good=False)
            self.ops("restore", made, "--settings", "--confirm", f"RESTORE {made.name.removesuffix('.sql.gz')}")
            after, _ = self.tables()
            self.compare(entry, before, after, "after the reset was taken back")
            self.play("verify")

    def leaks(self):
        with self.step("secrets", "密码和密钥没有出现在日志、结果和部署包里") as entry:
            values = set()
            for path in (p for p in (self.home / "secrets").rglob("*") if p.is_file() and p.name not in ("ca.pem", "cert.pem")):
                text = path.read_text(encoding="utf-8", errors="replace").strip()
                values |= {text, *(part for part in text.replace(":", " ").replace("@", " ").replace("#", " ").split() if len(part) >= 32)}
            values = {value.encode() for value in values if len(value) >= 8}
            logs = [docker("logs", name) for name in self.containers()]
            told = {f"log of container {n}": (done.stdout + done.stderr).encode() for n, done in enumerate(logs)}
            files = [p for folder in (self.home, self.old, self.new) for p in folder.rglob("*")
                     if p.is_file() and "secrets" not in p.relative_to(folder).parts and p.relative_to(folder).parts[0] not in ("mysql", "backup") and p.stat().st_size < 64 << 20]
            for path in [*files, self.work / "transcript.log"]:
                told[str(path.relative_to(self.work))] = self.plain(path)
            bad = sorted(name for name, data in told.items() if any(value in data for value in values))
            expect(values and not bad, "found in " + ", ".join(bad) if bad else "no secrets to look for")
            entry["message"] = f"拿 {len(values)} 个值找了 {len(told)} 处"

    @staticmethod
    def plain(path):
        import gzip

        data = path.read_bytes()
        with contextlib.suppress(OSError, EOFError):
            return gzip.decompress(data) if path.suffix == ".gz" else data
        return data

    def clean(self):
        """Remove only what this rehearsal made. Files of MySQL belong to its own account, so a container deletes them."""
        names = self.containers()
        if names:
            docker("rm", "-fv", *names)
        docker("network", "rm", f"{self.project}_default")
        for tag in self.derived:
            docker("image", "rm", tag)
        if (self.home / "mysql").exists():
            package = self.package(self.old)
            docker("run", "--rm", "--network", "none", "-v", f"{self.home}:/data", "--entrypoint", "sh", f"{package['game']}-mysql:{package['tags']['mysql']}", "-c", "rm -rf /data/mysql")
        self.log.close()


# Everything a complete rehearsal contains; steps that were not reached are listed as not_run.
TITLES = (("install", "从零安装"), ("restart", "重启"), ("upgrade", "升级"), ("rollback", "只退程序"), ("forward", "再换到新版本"), ("upgradeAgain", "再升一次"),
          ("notice", "停服前通知"), ("refused", "程序跑不了的包"), ("startFails", "起不来的版本"), ("powerCut", "升级到一半断电"), ("rollbackData", "连存档退回"),
          ("damagedBackup", "坏的备份"), ("missingSecret", "缺密钥"), ("fullDisk", "磁盘不够"), ("restore", "恢复"), ("reset", "清档和反悔"), ("secrets", "密钥没有外泄"))
MARKS = {"passed": "通过", "failed": "没通过", "not_run": "not_run"}


def markdown(report):
    lines = [f"# 升级演练：{report['packages']['old']['version']} → {report['packages']['new']['version']}", "",
             f"结论：**{ {'passed': '通过', 'failed': '没有通过', 'incomplete': '没有演练完整'}[report['verdict']] }**。{report['createdUtc']}，{report['machine']['note']}。", "",
             "| 步骤 | 结果 | 连不上多久 | 变了的表 | 说明 |", "| --- | --- | --- | --- | --- |"]
    for step in report["steps"]:
        down = f"{step['downSeconds']} 秒" if "downSeconds" in step else ""
        tables = "、".join(step["changedTables"]) or "没有" if "changedTables" in step else ""
        lines.append(f"| {step['title']} | {MARKS[step['state']]} | {down} | {tables} | {step['message'].replace('|', '/').replace(chr(10), ' ')} |")
    return "\n".join([*lines, "", *(f"- {note}" for note in report["notes"])]) + "\n"


def place(system, contained):
    """Where the rehearsal ran, so that a container is not taken for a server."""
    if system != "Linux":
        return f"在 {system} 的 Docker 里跑，没有在真的 Linux 服务器上跑"
    return "在 Linux 容器里跑，没有在真的 Linux 服务器上跑" if contained else "在这台 Linux 上直接跑"


def rehearse(old, new, out, play=None, secrets=None, config=None):
    old, new, target = safe(old), safe(new), safe(out)
    if target.exists():
        raise ValueError("Expected a new output directory")
    if os.name != "posix":
        fail("SERVER_REHEARSAL_PLATFORM", os.name, "The operations script needs Linux or macOS")
    version = docker("version", "--format", "{{.Server.Version}} {{.Server.Arch}} {{.Server.Os}}") if shutil.which("docker") else None
    if version is None or version.returncode:
        fail("SERVER_REHEARSAL_DOCKER", "docker", "Start Docker first")
    engine, architecture, _ = version.stdout.split()
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".grea-rehearsal-", dir=target.parent) as temporary:
        run = Rehearsal(old, new, Path(temporary).resolve(), shlex.split(play) if play else None, secrets and safe(secrets), config and safe(config))
        packages = {name: {"version": run.package(kit)["version"], "sha256": _sha256(path)} for name, kit, path in (("old", run.old, old), ("new", run.new, new))}
        try:
            for kit in (run.old, run.new):
                facts = run.package(kit)
                if facts["architecture"] != MACHINES.get(architecture, architecture):
                    fail("SERVER_REHEARSAL_ARCHITECTURE", kit.name, f"This machine runs {architecture}. Pack the same source once more with --architecture {architecture} and rehearse that package")
            if packages["old"]["version"] == packages["new"]["version"]:
                fail("SERVER_REHEARSAL_PACKAGE", packages["new"]["version"], "Both packages have the same version")
            with contextlib.suppress(StepFailed):
                run.run()
        finally:
            run.clean()
        seen = {step["id"] for step in run.steps}
        steps = [*run.steps, *({"id": key, "title": title, "state": "not_run", "message": "前面的步骤没有通过，没有做到这里"} for key, title in TITLES if key not in seen)]
        states = {step["state"] for step in steps}
        system = f"{platform.system()} {platform.release()}"
        report = {
            "contract": REHEARSAL, "verdict": "failed" if "failed" in states else "passed" if states == {"passed"} and play else "incomplete",
            "createdUtc": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "machine": {"system": system, "architecture": architecture, "docker": engine,
                        "note": place(platform.system(), Path("/.dockerenv").exists())},
            "packages": packages, "steps": steps,
            "notes": ["连不上多久：从玩家用的端口每 0.1 秒问一次，加起来的时间。数据少、机器快的时候比正式服务器短。",
                      "没有演练的：负载均衡、对外证书、crontab、把备份复制到别处、真的把盘写满。",
                      *([] if play else ["没有给 --play：只比了数据库的表，没有玩家看过存档。"])]}
        Draft202012Validator(REHEARSAL_DOCUMENT).validate(report)
        output = Path(temporary) / "output"
        output.mkdir()
        (output / "rehearsal.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
        (output / "rehearsal.md").write_text(markdown(report), encoding="utf-8", newline="\n")
        shutil.copyfile(run.work / "transcript.log", output / "transcript.log")
        os.replace(output, target)
    status = {"passed": "ok", "failed": "failed", "incomplete": "not_run"}[report["verdict"]]
    return {**report, "status": status, "output": str(target), "report": str(target / "rehearsal.json")}
