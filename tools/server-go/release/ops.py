#!/usr/bin/env python3
"""正式服的安装、启停、升级、退回、备份、恢复和清档。不带参数运行会列出用法，步骤见 README.md。

由 `grea server release-pack` 放进部署包。只用标准库，Python 3.8 以上；用装 Docker 时给了权限的普通账号运行，不用 root。
会改存档的命令都先写下做到哪一步（state/operation.json），失败和断电以后用同一段代码退回原来的版本和存档。
"""
import argparse
import contextlib
import datetime
import errno
import fcntl
import gzip
import hashlib
import http.client
import ipaddress
import json
import os
import pwd
import re
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.parse
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))

IMAGES = "images.tar.gz"
SUMS = "SHA256SUMS"
ARCHITECTURES = {"x86_64": "amd64", "aarch64": "arm64"}
DONE = b"-- Dump completed"
EXAMPLE_NETWORKS = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")]


class Problem(Exception):
    """能直接给人看的原因。"""


def say(text):
    with contextlib.suppress(OSError):  # SSH 断了也要把事情做完
        print(text, flush=True)


def stamp():
    return time.strftime("%Y%m%d-%H%M%S")


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        if default is None:
            raise Problem(f"找不到 {path}") from None
        return default
    except ValueError as error:
        raise Problem(f"{path} 不是正确的 JSON：{error}") from None


def write_file(path, text):
    """整个换掉一个文件，断电也不会留下半个。"""
    path = Path(path)
    temporary = path.with_name(path.name + ".new")
    with open(temporary, "w", encoding="utf-8") as stream:
        stream.write(text)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    sync_folder(path.parent)


def sync_folder(folder):
    handle = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


def write_json(path, value):
    write_file(path, json.dumps(value, ensure_ascii=False, indent=1) + "\n")


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def login_name():
    """谁在用这个账号，写进管理命令的操作记录。几个人共用部署账号时，自己加 --by。"""
    return os.environ.get("SUDO_USER") or pwd.getpwuid(os.getuid()).pw_name


def merged(base, extra):
    """base 里的值换成 extra 里写了的；没写的用部署包自带的。"""
    if not isinstance(base, dict) or not isinstance(extra, dict):
        return extra
    return {**base, **{key: merged(base[key], value) if key in base else value for key, value in extra.items()}}


def tail(text, count=2000):
    return text.strip()[-count:]


def docker(*args, **options):
    """运行 docker，返回它打印的内容。失败时把原因写进 Problem。"""
    options.setdefault("timeout", 900)
    try:
        done = subprocess.run(["docker", *map(str, args)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, **options)
    except subprocess.TimeoutExpired:
        raise Problem(f"docker {args[0]} 超过 {options['timeout']} 秒没有做完") from None
    except FileNotFoundError:
        raise Problem("这台机器没有 docker") from None
    if done.returncode:
        raise Problem(f"docker {args[0]} 没有成功：{tail(done.stderr.decode('utf-8', 'replace'))}")
    return done.stdout.decode("utf-8", "replace")


class Dump:
    """边读存档边记下：里面有哪些库，每张表的内容是什么（校验值），有没有写到最后。"""

    def __init__(self):
        self.databases, self.tables, self.database, self.complete = [], {}, "", False
        self.columns, self.making = {}, ""  # 每张表有哪些列和索引；正在读哪张表的建表语句

    def feed(self, line):
        if self.making:
            if line.startswith(b")"):
                self.making = ""
            else:
                self.columns[self.making].append(line.strip().rstrip(b",").decode("utf-8", "replace"))
        elif line.startswith(b"INSERT "):
            name = line.split(b"`", 2)[1].decode()
            self.tables[f"{self.database}.{name}"].update(line)
        elif line.startswith(b"USE `"):
            self.database = line.split(b"`", 2)[1].decode()
            if self.database not in self.databases:
                self.databases.append(self.database)
        elif line.startswith(b"CREATE TABLE `"):
            self.making = f"{self.database}.{line.split(b'`', 2)[1].decode()}"
            self.tables[self.making], self.columns[self.making] = hashlib.sha256(), []
        self.complete = line.startswith(DONE) if line.strip() else self.complete

    def digests(self):
        return {name: value.hexdigest() for name, value in sorted(self.tables.items())}

    def shapes(self):
        """每张表的列和索引的校验值，和内容分开：空表改了列，内容看不出来。"""
        return {name: hashlib.sha256("\n".join(sorted(lines)).encode()).hexdigest() for name, lines in sorted(self.columns.items())}


class Server:
    def __init__(self):
        self.settings = read_json(HERE / "release.json")
        self.game = self.settings["game"]
        installed = HERE.parent.name == "releases"
        home = HERE.parent.parent if installed else Path(os.environ.get("GREA_SERVER_HOME") or self.settings["home"])
        self.home = Path(os.path.realpath(home))  # 路径只留一种写法，不然 Compose 以为配置变了
        self.project = os.environ.get("GREA_SERVER_PROJECT") or self.game
        self.state, self.releases, self.secrets = self.home / "state", self.home / "releases", self.home / "secrets"
        self.config, self.operator_file = self.home / "etc/server.json", self.home / "etc/ops.json"
        self.journal = self.state / "operation.json"

    # ---------- 版本和设置 ----------

    @property
    def current(self):
        link = self.home / "current"
        if not link.is_symlink():
            raise Problem("还没有安装，先在解压出来的目录里运行 ./ops.py install")
        return Path(os.path.realpath(link))

    @property
    def previous(self):
        link = self.home / "previous"
        return Path(os.path.realpath(link)) if link.is_symlink() and link.exists() else None

    @staticmethod
    def version(kit):
        return read_json(kit / "package.json")["version"]

    def operator(self, kit=None):
        settings = self.settings if kit is None else read_json(kit / "release.json")
        return merged(settings["operator"], read_json(self.operator_file, {}))

    def switch(self, name, kit):
        temporary = self.home / f".{name}.new"
        with contextlib.suppress(FileNotFoundError):
            temporary.unlink()
        temporary.symlink_to(f"releases/{kit.name}")
        os.replace(temporary, self.home / name)
        sync_folder(self.home)

    # ---------- 容器 ----------

    def compose(self, kit, *args, **options):
        package, listen = read_json(kit / "package.json"), os.environ.get("GREA_SERVER_LISTEN") or self.operator(kit)["listen"]
        environment = {**os.environ, "RELEASE_HOME": str(self.home), "RELEASE_VERSION": package["version"],
                       "RELEASE_UID": str(os.getuid()), "RELEASE_GID": str(os.getgid()), "RELEASE_LISTEN": listen,
                       "RELEASE_STOP": f"{self.operator(kit)['stopSeconds']}s"}
        return docker("compose", "--progress", "quiet", "--project-name", self.project, "--project-directory", kit, "-f", kit / "compose.yaml", *args,
                      env=environment, **options)

    def service(self, role):
        return self.settings["services"][role]

    def container(self, role, running=True):
        """容器编号，没有就是空的。"""
        filters = ["--filter", f"label=com.docker.compose.project={self.project}", "--filter", "label=com.docker.compose.oneoff=False",
                   "--filter", f"label=com.docker.compose.service={self.service(role)}"]
        return docker("ps", "-q", "--no-trunc", *([] if running else ["-a"]), *filters).strip().split("\n")[0]

    def inspect(self, container, template):
        return docker("inspect", container, "-f", template).strip()

    def hook(self, name):
        """正在运行的那个版本写的命令，新版本可能不一样。"""
        return read_json(self.current / "release.json")["hooks"][name]

    def command(self, kit, words, minutes=0):
        """在运行中的游戏服务器容器里执行游戏自己的命令，例如预告停服。"""
        fill = {"{config}": "/app/etc/server.json", "{minutes}": str(minutes)}
        docker("exec", self.container("server"), f"/app/{read_json(kit / 'package.json')['binary']}", *[fill.get(w, w) for w in words], timeout=120)

    def tool(self, kit, *args, timeout=600):
        """用某个版本的程序跑一次框架的命令：check 或 migrate。"""
        return self.compose(kit, "run", "--rm", "--no-deps", "-T", self.service("server"), *args, "-config", "/app/etc/server.json", timeout=timeout)

    def address(self):
        host, port = (os.environ.get("GREA_SERVER_LISTEN") or self.operator()["listen"]).rsplit(":", 1)
        return ("127.0.0.1" if host in ("", "0.0.0.0", "[::]") else host.strip("[]")), int(port)

    def ask(self, path, headers=None, timeout=3):
        """直接问游戏服务器的对外端口，返回状态码，连不上是 0。"""
        host, port = self.address()
        if read_json(self.config)["gateway"].get("tls"):
            context = ssl.create_default_context()
            context.check_hostname, context.verify_mode = False, ssl.CERT_NONE  # 只看起没起来，证书由 check 去查
            connection = http.client.HTTPSConnection(host, port, timeout=timeout, context=context)
        else:
            connection = http.client.HTTPConnection(host, port, timeout=timeout)
        try:
            connection.request("GET", path, headers=headers or {})
            return connection.getresponse().status
        except (OSError, http.client.HTTPException):
            return 0
        finally:
            connection.close()

    def databases_up(self, kit):
        """启动数据库和缓存。第一次初始化做到一半断过电的，清掉那半个空库重来；有过存档的库绝不清。"""
        fresh = self.state / "first-start"
        for attempt in (1, 2):
            problem = None
            try:
                self.compose(kit, "up", "-d", "--wait", "--wait-timeout", "300", self.service("mysql"), self.service("redis"), timeout=400)
                missing = set(self.databases()) - set(self.query("SHOW DATABASES").split())
                if not missing:
                    with contextlib.suppress(FileNotFoundError):
                        fresh.unlink()
                    return
                problem = Problem("数据库里缺这些库：" + "、".join(sorted(missing)))
            except Problem as error:
                problem = error
            if attempt == 2 or not fresh.exists():
                raise problem
            say("数据库第一次初始化没有做完，清掉重来……")
            self.compose(kit, "rm", "-sf", self.service("mysql"))
            image = f"{self.game}-mysql:{read_json(kit / 'package.json')['tags']['mysql']}"
            docker("run", "--rm", "--network", "none", "-v", f"{self.home / 'mysql'}:/data", "--entrypoint", "sh", image,
                   "-c", "rm -rf /data/* /data/.[!.]*")

    def up(self, kit):
        """建表、启动，等到能用。没起来就停掉并说明原因。"""
        self.databases_up(kit)
        self.tool(kit, "migrate")
        self.keep_log()
        name, seconds = self.service("server"), self.operator(kit)["startSeconds"]
        self.compose(kit, "up", "-d", "--no-deps", name)
        container, deadline, good = self.container("server", running=False), time.monotonic() + seconds, 0
        while time.monotonic() < deadline:
            good = good + 1 if self.ask("/healthz") == 204 else 0
            running, restarts = self.inspect(container, "{{.State.Running}} {{.RestartCount}}").split()
            if good >= 5 and running == "true":  # 连着 1 秒都好，不是刚起来就倒
                say(f"已启动，版本 {self.version(kit)}")
                return
            if int(restarts) >= 3:
                break
            time.sleep(0.2)
        log = docker("logs", "--tail", "20", container) + "\n"
        self.compose(kit, "stop", name)
        raise Problem(f"版本 {self.version(kit)} 没有启动成功，最后的日志：\n{tail(log, 4000)}")

    def keep_log(self):
        """容器一换日志就没了，先留下来，最多留 30 份。"""
        container = self.container("server", running=False)
        if not container:
            return
        with gzip.open(self.home / f"log/{stamp()}-server.log.gz", "wb") as target:
            with subprocess.Popen(["docker", "logs", container], stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as source:
                shutil.copyfileobj(source.stdout, target)
        for old in sorted((self.home / "log").glob("*-server.log.gz"))[:-30]:
            old.unlink()

    # ---------- 存档 ----------

    def databases(self):
        return list(self.settings["databases"].values())

    def in_mysql(self, *words):
        """在 MySQL 容器里用 root 运行的命令。密码只在容器里读，不出现在参数和日志里。"""
        container = self.container("mysql")
        if not container:
            raise Problem("数据库没有运行")
        return ["docker", "exec", "-i", container, "sh", "-c", f'MYSQL_PWD="$(cat /run/{self.game}-mysql/root.password)" exec "$@"', "sh", *words]

    def query(self, sql):
        done = subprocess.run(self.in_mysql("mysql", "-uroot", "-N", "--default-character-set=utf8mb4"), input=sql.encode(),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
        if done.returncode:
            raise Problem(f"数据库没有应答：{tail(done.stderr.decode('utf-8', 'replace'))}")
        return done.stdout.decode()

    def size(self):
        """五个库一共多大，按字节。备份不会比它大多少。"""
        names = ",".join(f"'{name}'" for name in self.databases())
        return int(self.query("SET SESSION information_schema_stats_expiry=0; SELECT COALESCE(SUM(data_length+index_length),0) "
                              f"FROM information_schema.tables WHERE table_schema IN ({names})").strip() or 0)

    def dump(self, target=None):
        """导出五个库同一时刻的内容。target 是写到哪个文件，没有就只算每张表的校验值。"""
        words = self.in_mysql("mysqldump", "-uroot", "--single-transaction", "--quick", "--hex-blob", "--no-tablespaces", "--set-gtid-purged=OFF",
                              "--routines", "--triggers", "--events", "--order-by-primary", "--add-drop-database", "--databases", *self.databases())
        seen = Dump()
        with tempfile.TemporaryFile() as errors:
            with subprocess.Popen(words, stdout=subprocess.PIPE, stderr=errors, stdin=subprocess.DEVNULL) as source:
                try:
                    with contextlib.ExitStack() as stack:
                        raw = stack.enter_context(open(target, "wb")) if target else None
                        packed = stack.enter_context(gzip.GzipFile(filename="", fileobj=raw, mode="wb", compresslevel=5, mtime=0)) if target else None
                        for line in source.stdout:
                            seen.feed(line)
                            if packed:
                                packed.write(line)
                        if packed:
                            packed.close()
                            raw.flush()
                            os.fsync(raw.fileno())
                except BaseException:
                    source.kill()
                    raise
            errors.seek(0)
            if source.returncode or not seen.complete:
                raise Problem(f"存档没有导出完整：{tail(errors.read().decode('utf-8', 'replace'))}")
        return seen

    def backup(self, purpose):
        """备份一份，返回文件。旁边的 .json 记着版本、校验值、每张表的内容和当时的设置。"""
        target = self.home / f"backup/{stamp()}-{purpose}.sql.gz"
        while target.exists():
            time.sleep(1)
            target = self.home / f"backup/{stamp()}-{purpose}.sql.gz"
        part = target.with_name(target.name + ".part")
        try:
            seen = self.dump(part)
            facts = {"version": self.version(self.current), "createdUtc": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                     "bytes": part.stat().st_size, "sha256": file_sha256(part), "tables": seen.digests(), "shapes": seen.shapes(),
                     "settings": read_json(self.config)}
            write_json(self.facts_file(target), facts)
            os.replace(part, target)
            sync_folder(target.parent)
        except OSError as error:
            for left in (part, self.facts_file(target), self.facts_file(target).with_name(self.facts_file(target).name + ".new")):
                with contextlib.suppress(FileNotFoundError):
                    left.unlink()
            raise Problem("磁盘写满了，没有备份成功" if error.errno in (errno.ENOSPC, errno.EDQUOT) else f"没有备份成功：{error}") from None
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                part.unlink()
            raise
        return target

    @staticmethod
    def facts_file(backup):
        return backup.with_name(backup.name[:-len(".sql.gz")] + ".json")

    def inspect_backup(self, path):
        """从头到尾读一遍备份，坏的、不完整的、不是这个游戏的都不收。"""
        path = Path(path)
        if not path.name.endswith(".sql.gz") or not path.is_file():
            raise Problem(f"找不到备份 {path}。现有的备份：\n" + "\n".join(str(p) for p in sorted((self.home / "backup").glob("*.sql.gz"))))
        facts, seen = read_json(self.facts_file(path), {}), Dump()
        if facts and file_sha256(path) != facts["sha256"]:
            raise Problem(f"备份 {path.name} 和它的校验值不一样，已经坏了")
        try:
            with gzip.open(path, "rb") as stream:
                for line in stream:
                    seen.feed(line)
        except (OSError, EOFError, zlib.error, ValueError, IndexError, KeyError) as error:
            raise Problem(f"备份 {path.name} 读不下去，已经坏了：{error}") from None
        if not seen.complete:
            raise Problem(f"备份 {path.name} 不完整，后面缺了一截")
        if sorted(seen.databases) != sorted(self.databases()):
            raise Problem(f"备份 {path.name} 里的库是 {'、'.join(seen.databases)}，不是这个服务器的")
        return facts, seen.digests()

    def put_back(self, path):
        """用备份换掉五个库，清掉缓存，再逐表核对。要先停服；做到一半可以整个重来。"""
        _, wanted = self.inspect_backup(path)
        with tempfile.TemporaryFile() as errors:
            with subprocess.Popen(self.in_mysql("mysql", "-uroot", "--default-character-set=utf8mb4"), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=errors) as target:
                try:
                    with gzip.open(path, "rb") as source, contextlib.suppress(BrokenPipeError):
                        shutil.copyfileobj(source, target.stdin, 1 << 20)
                    with contextlib.suppress(BrokenPipeError):
                        target.stdin.close()
                except BaseException:
                    target.kill()
                    raise
            errors.seek(0)
            if target.returncode:
                raise Problem(f"存档没有放回去：{tail(errors.read().decode('utf-8', 'replace'))}")
        self.clear_cache()
        if self.operator()["backup"]["verifyRestore"]:
            found = self.dump().digests()
            wrong = sorted(name for name in {*wanted, *found} if wanted.get(name) != found.get(name))
            if wrong:
                raise Problem(f"放回去的存档和备份不一样，不同的表：{'、'.join(wrong[:10])}")

    def clear_cache(self):
        self.compose(self.current, "restart", self.service("redis"))  # 缓存不落盘，重启就是空的
        self.compose(self.current, "up", "-d", "--no-recreate", "--wait", "--wait-timeout", "60", self.service("redis"))

    # ---------- 上线前清单 ----------

    def checks(self, kit=None, public=True):
        """逐项检查。blocking 是不解决就不能启动的，返回 [(编号, 名称, 状态, 说明, blocking)]。

        状态：ok、problem、warning，查不了的写 not_run，不当成通过。"""
        kit, found = kit or self.current, []
        operator = self.operator(kit)

        def add(key, title, state, text, blocking=False):
            found.append({"id": key, "title": title, "state": state, "message": text, "blocking": blocking and state == "problem"})

        config = read_json(self.config)
        gateway = config.get("gateway", {})
        production = config.get("environment", "production") == "production"
        add("environment", "运行环境", "ok" if production else "problem",
            "production，开发用的登录和支付都关着" if production else f"{self.config} 的 environment 不是 production", True)

        proxies, title = gateway.get("trustedProxies") or [], "可信代理"
        where = f"{self.config} 里 gateway.trustedProxies"
        try:
            networks = [ipaddress.ip_network(value) for value in proxies]
        except ValueError as error:
            add("proxies", title, "problem", f"{where} 写错了：{error}", True)
        else:
            if not gateway.get("proxyTermination"):
                add("proxies", title, "ok" if gateway.get("tls") else "problem", "没有负载均衡，游戏服务器自己提供 HTTPS" if gateway.get("tls") else
                    f"{self.config} 里 gateway.proxyTermination 和 gateway.tls 都没有写", True)
            elif not networks:
                add("proxies", title, "problem", f"{where} 是空的。写负载均衡连过来的网段，格式是 [\"网段/位数\"]，可以写几个。没有它，所有玩家会合在一起算请求次数", True)
            elif any(n.prefixlen == 0 for n in networks):
                add("proxies", title, "problem", f"{where} 写成了所有地址，谁都能冒充别人的来源", True)
            elif any(n.version == 4 and any(n.overlaps(e) for e in EXAMPLE_NETWORKS) for n in networks):
                add("proxies", title, "problem", f"{where} 还是文档里的示例网段", True)
            else:
                strangers = [a for a in self.peers() if not any(ipaddress.ip_address(a) in n for n in networks)] if public and self.container("server") else None
                add("proxies", title, "warning" if strangers else "ok", f"{'、'.join(proxies)}。" + (
                    "服务器没有运行，没有核对实际连过来的地址" if strangers is None else
                    f"现在有别的地址直接连着：{'、'.join(strangers[:5])}" if strangers else "现在连着的地址都在里面，或者没有人连着"))

        missing = [f"{self.secrets / item['file']}（{item['purpose']}）" for item in self.settings["secrets"] if not self.filled(self.secrets / item["file"])]
        missing += [str(path) for path in self.mentioned(config) if not self.filled(path) and not any(str(path) in m for m in missing)]
        loose = [str(p) for p in self.secrets.rglob("*") if p.is_file() and p.stat().st_mode & 0o077]
        if missing:
            add("secrets", "密码和密钥", "problem", "缺少或者是空的：" + "；".join(missing), True)
        elif loose:
            add("secrets", "密码和密钥", "problem", f"别的账号也能读，运行 chmod 600 {loose[0]}", True)
        else:
            add("secrets", "密码和密钥", "ok", "都在，只有部署账号能读")

        try:
            left = min(self.days_left(self.secrets / name) for name in ("common/ca.pem", "mysql/cert.pem", "redis/cert.pem"))
            add("internalCertificates", "内部证书", "problem" if left < 0 else "warning" if left < 60 else "ok",
                f"游戏服务器连数据库和缓存用的证书还有 {left} 天到期" if left >= 0 else "已经过期，连不上数据库", True)
        except Problem as error:
            add("internalCertificates", "内部证书", "problem", str(error), True)

        self.check_public(add, operator, public)
        self.check_bandwidth(add, operator["bandwidth"])
        self.check_backups(add, operator["backup"])
        free, share, enough = self.room(operator)
        add("disk", "磁盘余量", "ok" if enough else "problem", f"{self.home} 还剩 {free >> 20} MB（{share}%），"
            f"要求至少 {operator['disk']['minFreeMegabytes']} MB 和 {operator['disk']['minFreePercent']}%", True)
        return found

    @staticmethod
    def filled(path):
        with contextlib.suppress(OSError):
            return path.is_file() and path.stat().st_size > 0
        return False

    def mentioned(self, value):
        """设置里写到的密钥文件在这台机器上的位置。"""
        inside = f"/run/{self.game}/"
        if isinstance(value, dict):
            return [path for item in value.values() for path in self.mentioned(item)]
        if isinstance(value, list):
            return [path for item in value for path in self.mentioned(item)]
        return [self.secrets / value[len(inside):]] if isinstance(value, str) and value.startswith(inside) else []

    @staticmethod
    def days_left(certificate):
        done = subprocess.run(["openssl", "x509", "-noout", "-enddate", "-in", str(certificate)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        if done.returncode:
            raise Problem(f"证书 {certificate} 不在或者读不了")
        return int((ssl.cert_time_to_seconds(done.stdout.strip().split("=", 1)[1]) - time.time()) // 86400)

    def check_public(self, add, operator, look):
        url, title = operator["publicUrl"], "对外证书"
        if not url or not look:
            add("certificate", title, "not_run", f"{self.operator_file} 的 publicUrl 没有写，不知道玩家从哪个地址进来" if not url else "这次没有查")
        else:
            parts = urllib.parse.urlsplit(url)
            try:
                if parts.scheme != "https" or not parts.hostname:
                    raise Problem(f"publicUrl 要写成 https://域名，现在是 {url}")
                with socket.create_connection((parts.hostname, parts.port or 443), timeout=10) as raw:
                    with ssl.create_default_context().wrap_socket(raw, server_hostname=parts.hostname) as secure:
                        left = int((ssl.cert_time_to_seconds(secure.getpeercert()["notAfter"]) - time.time()) // 86400)
                        secure.sendall(f"GET /healthz HTTP/1.1\r\nHost: {parts.netloc}\r\nConnection: close\r\n\r\n".encode())
                        answer = secure.recv(64).split(b" ")
                alive = len(answer) > 1 and answer[1] == b"204"
                add("certificate", title, "problem" if not alive else "warning" if left < 14 else "ok",
                    f"{parts.hostname} 的证书还有 {left} 天到期，" + ("从外面能连到游戏服务器" if alive else "但是从外面连不到游戏服务器"))
            except (Problem, OSError, ssl.SSLError) as error:
                add("certificate", title, "problem", f"{url} 不能用：{error}")
        origins, title = operator["webOrigins"], "网页来源"
        if not origins:
            add("origins", title, "not_run", f"{self.operator_file} 的 webOrigins 没有写。游戏在网页或小程序里跑时，写上它带的来源；只有安装包时不用写")
        elif not self.container("server"):
            add("origins", title, "not_run", "服务器没有运行，没有试")
        else:
            refused = [origin for origin in origins if self.knock(origin) != 101]
            stranger = self.knock("https://not-allowed.invalid") == 101
            add("origins", title, "problem" if refused or stranger else "ok",
                f"这些来源连不上长连接：{'、'.join(refused)}" if refused else "没有登记的来源也能连上" if stranger else f"{'、'.join(origins)} 能连，别的来源不能")

    def knock(self, origin):
        return self.ask(self.settings["socketPath"], {"Connection": "Upgrade", "Upgrade": "websocket", "Sec-WebSocket-Version": "13",
                                                      "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ==", "Origin": origin})

    def check_bandwidth(self, add, values):
        players, each, link = values["players"], values["kilobitsPerPlayer"], values["linkMegabits"]
        if not (players and each and link):
            add("bandwidth", "带宽估算", "not_run", f"{self.operator_file} 的 bandwidth 没有写全：同时在线几人、每人每秒多少千比特（要先量）、服务器带宽多少兆")
            return
        need = players * each / 1000
        add("bandwidth", "带宽估算", "problem" if need > link else "warning" if need > link * 0.7 else "ok",
            f"{players} 人同时在线约要 {need:.1f} Mbps，服务器有 {link} Mbps。按填的数算出来的，没有实测")

    def check_backups(self, add, values):
        folder, title = values["copyTo"], "备份去处"
        if not folder:
            add("backupCopy", title, "problem", f"备份只在这台机器上，机器坏了就没了。把 {self.operator_file} 的 backup.copyTo 写成另一块盘或者挂载好的网络盘")
        else:
            try:
                self.other_disk(folder)
                add("backupCopy", title, "ok", f"会复制到 {folder}")
            except Problem as error:
                add("backupCopy", title, "problem", str(error))
        done = subprocess.run(["crontab", "-l"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) if shutil.which("crontab") else None
        add("backupSchedule", "定时备份", "not_run" if done is None else "ok" if self.cron_mark() in done.stdout else "problem",
            "这台机器没有 crontab，没有查" if done is None else "已经设好" if self.cron_mark() in done.stdout else "还没有设，运行 ops.py schedule")
        latest = max((self.home / "backup").glob("*.sql.gz"), default=None)
        if latest:
            hours = (time.time() - latest.stat().st_mtime) / 3600
            add("backupLatest", "最近的备份", "warning" if hours > 26 else "ok", f"{latest.name}，{hours:.1f} 小时以前")
        else:
            add("backupLatest", "最近的备份", "warning", "还没有备份过")

    def other_disk(self, folder):
        if not os.path.isdir(folder):
            raise Problem(f"{folder} 不在，盘可能没有挂上")
        if os.stat(folder).st_dev == os.stat(self.home).st_dev:
            raise Problem(f"{folder} 和存档在同一块盘上，盘可能没有挂上")

    def room(self, operator, need=0):
        """剩多少字节、百分之几、放进 need 以后够不够。"""
        usage = shutil.disk_usage(self.home)
        free = usage.free - need
        limits = operator["disk"]
        return usage.free, usage.free * 100 // usage.total, free >= limits["minFreeMegabytes"] << 20 and free * 100 >= usage.total * limits["minFreePercent"]

    def need_room(self, need, what):
        free, share, enough = self.room(self.operator(), need)
        if not enough:
            raise Problem(f"磁盘不够，没有开始{what}：还剩 {free >> 20} MB（{share}%），{what}约要 {need >> 20} MB，"
                          f"另外要留出 {self.operator_file if self.operator_file.exists() else HERE / 'release.json 的 operator'} 里 disk 写的余量。"
                          "先清掉不用的东西，例如旧的备份")

    def full(self):
        """盘满了时，数据库报的错看不出原因，补上一句。"""
        free = shutil.disk_usage(self.home).free >> 20
        return f"\n磁盘只剩 {free} MB，多半是盘满了，先清出地方" if free < 200 else ""

    def ready(self, kit=None):
        """不解决就不能启动的，一次说全。"""
        wrong = [item for item in self.checks(kit, public=False) if item["blocking"]]
        if wrong:
            raise Problem("还不能启动：\n" + "\n".join(f"- {item['title']}：{item['message']}" for item in wrong))

    def peers(self):
        """现在直接连着游戏服务器的地址，用来核对负载均衡的网段。"""
        image = self.inspect(self.container("mysql"), "{{.Config.Image}}")
        text = docker("run", "--rm", "--pull", "never", "--network", f"container:{self.container('server')}", "--entrypoint", "sh", image,
                      "-c", "cat /proc/net/tcp /proc/net/tcp6")
        port, found = self.settings["port"], set()
        for line in text.splitlines():
            words = line.split()
            if len(words) > 3 and words[0].endswith(":") and int(words[1].rsplit(":", 1)[1], 16) == port and words[3] in ("01", "06", "08"):
                raw = bytes.fromhex(words[2].rsplit(":", 1)[0])
                address = ipaddress.ip_address(b"".join(raw[i:i + 4][::-1] for i in range(0, len(raw), 4)))
                found.add(str(getattr(address, "ipv4_mapped", None) or address))
        return sorted(found)

    # ---------- 停服和退回 ----------

    @property
    def closed(self):
        return (self.state / "closed").exists()

    def close(self):
        """关上入口并送走所有人，进程照常运行。"""
        words = self.hook("close")
        if not words:
            raise Problem("这个游戏没有写关入口的命令（release.json 的 hooks.close）。停服时框架会先断开所有人、不再接新的连接，再停下来")
        self.command(self.current, words)
        write_file(self.state / "closed", stamp() + "\n")

    def open(self):
        if self.hook("open") and self.container("server"):
            self.command(self.current, self.hook("open"))
        with contextlib.suppress(FileNotFoundError):
            (self.state / "closed").unlink()

    def leave(self, minutes):
        """停服：先预告，再踢人和关入口，等存档写完，最后停进程。"""
        if self.container("server"):
            words = self.hook("notice")
            if minutes and not words:
                raise Problem("这个游戏没有写预告的命令（release.json 的 hooks.notice），不能用 --notice")
            for left in range(minutes, 0, -1):
                self.command(self.current, words, left)
                say(f"已预告，{left} 分钟以后停服")
                time.sleep(60)
            for name in ("notice", "close"):
                if self.hook(name) and not (name == "close" and self.closed):
                    try:
                        self.command(self.current, self.hook(name))
                    except Problem as error:
                        say(f"没有先{'通知' if name == 'notice' else '关好入口'}，直接停服，存档照样会写完：{error}")
        self.halt()

    def halt(self):
        container = self.container("server")
        self.compose(self.current, "stop", self.service("server"), timeout=self.operator()["stopSeconds"] + 120)
        if container and self.inspect(container, "{{.State.ExitCode}}") == "137":
            say("注意：服务器没有在时限内停完，被强行停掉了。最后几秒的进度可能没有写进存档，把 stopSeconds 调大")

    def begin(self, operation, **facts):
        write_json(self.journal, {"operation": operation, "phase": "prepare", "keep": self.current.name, "running": bool(self.container("server")),
                                  "startedAt": stamp(), **facts})

    def note(self, **facts):
        write_json(self.journal, {**read_json(self.journal), **facts})

    def finish(self):
        self.journal.unlink()
        sync_folder(self.state)

    def bring(self, kit, running=True):
        """启动，原来关着入口的，起来以后再关上。"""
        if not running:
            return
        self.up(kit)
        words = read_json(kit / "release.json")["hooks"]["close"]
        if self.closed and words:
            self.command(kit, words)

    def undo(self):
        """按 operation.json 回到动手以前的版本、存档和设置。失败时和断电以后都走这里，可以重来。"""
        facts = read_json(self.journal)
        keep, target = self.releases / facts["keep"], self.releases / facts.get("target", facts["keep"])
        if facts["phase"] != "prepare":
            if facts.get("target") and self.current == target and self.current != keep:  # 换版本是最后一步，换过去就是做成了
                self.switch("previous", keep)
                self.bring(target)
                self.finish()
                return f"{facts['operation']} 其实已经做完，现在是 {self.version(target)}"
            self.databases_up(keep)
            self.compose(keep, "stop", self.service("server"), timeout=self.operator()["stopSeconds"] + 120)
            if facts.get("backup"):
                self.put_back(self.home / "backup" / facts["backup"])
                if facts.get("settings"):
                    write_json(self.config, read_json(self.facts_file(self.home / "backup" / facts["backup"]))["settings"])
        if facts.get("discard") and target.exists():
            if not facts.get("backup"):  # 还没有动过存档，不用留着查原因
                version = read_json(target / "package.json", {}).get("version")
                shutil.rmtree(target)
                with contextlib.suppress(Problem):
                    docker("image", "rm", f"{self.game}-server:{version}")
            else:
                target.rename(target.with_name(f"{target.name}-failed-{stamp()}"))
        if facts["phase"] != "prepare" or (facts["running"] and not self.container("server")):
            self.bring(keep, facts["running"])
        self.finish()
        return f"已退回 {self.version(keep)}，存档是动手以前的"

    @contextlib.contextmanager
    def operation(self, name, **facts):
        """做一件会动存档的事。里面出了任何错都退回，退不回就停着，等 recover。"""
        self.begin(name, **facts)
        try:
            yield
        except BaseException as error:
            if not isinstance(error, (Problem, OSError, KeyboardInterrupt, subprocess.SubprocessError)):
                say(f"程序出错：{error!r}")
            reason = "被中断了" if isinstance(error, KeyboardInterrupt) else str(error) or repr(error)
            say(f"没有成功：{reason}\n正在退回……")
            try:
                result = self.undo()
            except BaseException as second:
                raise Problem(f"也没有退回去：{second}{self.full()}\n服务器停着，存档的备份在 {self.home / 'backup'}。解决以后运行 {self.home}/current/ops.py recover") from None
            lines = [line for line in reason.splitlines() if line.strip()]
            raise Problem(f"{result}。原因：{' …… '.join(dict.fromkeys((lines[0], lines[-1])))}") from None
        self.finish()

    def secure_copy(self, purpose):
        """停服以后、动存档以前的那一份备份。"""
        self.note(phase="stopped")
        latest = self.backup(purpose)
        self.note(phase="change", backup=latest.name)
        return latest

    # ---------- 命令 ----------

    def verify_package(self):
        """部署包传坏了、少了文件，都在动手以前发现。"""
        listed = {}
        try:
            lines = (HERE / SUMS).read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            raise Problem(f"{HERE} 里没有 {SUMS}，部署包不完整") from None
        for line in lines:
            digest, name = line.split("  ", 1)
            listed[name] = digest
        for name, digest in listed.items():
            path = HERE / name
            if not path.is_file():
                raise Problem(f"部署包里少了 {name}，重新传一次")
            if file_sha256(path) != digest:
                raise Problem(f"部署包里的 {name} 坏了，重新传一次")
        architecture = docker("info", "-f", "{{.Architecture}}").strip()
        package = read_json(HERE / "package.json")
        if ARCHITECTURES.get(architecture, architecture) != package["architecture"]:
            raise Problem(f"这个包是给 {package['architecture']} 的，这台机器是 {architecture}")

    def place(self):
        """把包放进 releases/，导入镜像。"""
        target = self.releases / self.version(HERE)
        docker("load", "-i", HERE / IMAGES)
        shutil.copytree(HERE, target, ignore=shutil.ignore_patterns(IMAGES, "__pycache__"))
        return target

    def package_size(self):
        return (HERE / IMAGES).stat().st_size * 4  # 导入以后解开的大小，按经验放宽

    def install(self, _):
        if os.getuid() == 0:
            raise Problem("不要用 root，用部署账号运行")
        if (self.home / "current").is_symlink():
            raise Problem(f"已经装过，升级用 {HERE}/ops.py upgrade")
        if re.search(r"[:,%\n]", str(self.home)):
            raise Problem(f"安装目录的名字里不能有冒号、逗号和百分号：{self.home}")
        for tool in ("docker", "openssl"):
            if not shutil.which(tool):
                raise Problem(f"这台机器没有 {tool}")
        docker("compose", "version")
        self.verify_package()
        try:
            self.home.mkdir(parents=True, exist_ok=True)
            for name in ("etc", "backup", "log", "state", "releases", "stack"):
                (self.home / name).mkdir(exist_ok=True)
        except PermissionError:
            raise Problem(f"建不了 {self.home}。让管理员建好，并交给账号 {os.getuid()}") from None
        self.need_room(self.package_size(), "安装")
        if not self.secrets.exists():
            import credentials
            with tempfile.TemporaryDirectory(prefix=".secrets-", dir=self.home) as work:
                made = Path(work) / "secrets"
                made.mkdir()
                credentials.create(made, self.game, self.settings["databases"], self.service("mysql"), self.service("redis"), self.settings["certificateDays"])
                for item in self.settings["secrets"]:
                    (made / item["file"]).parent.mkdir(parents=True, exist_ok=True)
                made.rename(self.secrets)
        if not (self.home / "mysql").exists():
            write_file(self.state / "first-start", stamp() + "\n")  # 只有这里新建的空库，初始化断了才可以清掉重来
            (self.home / "mysql").mkdir()
        if not self.config.exists():
            shutil.copyfile(HERE / "server.json", self.config)
        if not self.operator_file.exists():
            write_json(self.operator_file, self.settings["operator"])
        target = self.releases / self.version(HERE)
        if target.exists():  # 上次安装做到一半
            shutil.rmtree(target)
        self.place()
        self.copy_stack(target)
        self.switch("current", target)
        wrong = [item for item in self.checks(target, public=False) if item["blocking"]]
        say(f"已装好 {self.version(target)}，还没有启动。接着：")
        for item in wrong:
            say(f"- {item['title']}：{item['message']}")
        say(f"- {self.home}/current/ops.py start     建表并启动\n- {self.home}/current/ops.py check     上线前清单\n"
            f"- {self.home}/current/ops.py schedule  每天自动备份")

    def copy_stack(self, kit):
        """数据库和缓存的启动文件放在版本目录以外，换版本时它们的容器不用重建。"""
        for path in (kit / "stack").iterdir():
            write_file(self.home / "stack" / path.name, path.read_text(encoding="utf-8"))

    def start(self, _):
        self.ready()
        self.bring(self.current)

    def stop(self, args):
        self.leave(args.notice)
        self.compose(self.current, "stop", timeout=300)
        say("已停下，数据库和缓存也停了")

    def restart(self, args):
        self.ready()
        self.databases_up(self.current)
        self.tool(self.current, "check")
        self.leave(args.notice)
        self.bring(self.current)

    def upgrade(self, args):
        old = self.current
        if HERE.parent == self.releases:
            raise Problem("要在新包解压出来的目录里运行")
        self.verify_package()
        name = self.version(HERE)
        target = self.releases / name
        if target.exists():
            raise Problem(f"版本 {name} 已经装过")
        package = read_json(HERE / "package.json")
        if package["game"] != self.version_facts(old)["game"]:
            raise Problem(f"这个包是 {package['game']} 的，装着的是 {self.version_facts(old)['game']}")
        for key in ("services", "databases"):
            if self.settings[key] != read_json(old / "release.json")[key]:
                raise Problem(f"新包的 {key} 和装着的不一样，不能直接升级：旧存档会找不到")
        self.ready(HERE)
        self.databases_up(old)
        self.need_room(self.package_size() + 2 * self.size(), "升级")
        with self.operation("upgrade", target=name, discard=True):
            self.place()
            say("用新版本检查现在的设置和存档……")
            pending = [line for line in self.tool(target, "check").splitlines() if line.startswith("pending ")]
            say(f"设置能用，要改 {len(pending)} 处表。停服并备份……")
            self.leave(args.notice)
            before = self.secure_copy("upgrade")
            write_json(target / "record.json", {"from": old.name, "backup": before.name})
            say(f"已备份 {before.name}，改表并启动新版本……")
            self.copy_stack(target)
            self.bring(target)
            self.switch("current", target)
            self.switch("previous", old)
        self.sweep()

    @staticmethod
    def version_facts(kit):
        return read_json(kit / "package.json")

    def rollback(self, args):
        old, to = self.current, self.previous
        if to is None or to == old:
            raise Problem("没有上一个版本")
        self.ready(to)
        self.databases_up(old)
        self.need_room(2 * self.size(), "退回")
        before = None
        if args.data:
            record = read_json(old / "record.json", {})
            before = self.home / "backup" / record.get("backup", "-")
            if record.get("from") != to.name:
                raise Problem("现在的版本不是从上一个版本升级来的，或者升级以后清过档，没有能一起退的存档")
            self.inspect_backup(before)
            self.confirm(args, "ROLLBACK DATA", f"要退回 {self.version(to)}，存档也退到升级以前（{before.name}）。升级以后玩家的进度会丢。")
        settings = None
        if args.old_settings:
            settings = read_json(self.facts_file(self.home / "backup" / read_json(old / "record.json")["backup"]))["settings"]
        with self.operation("rollback", target=to.name, settings=bool(settings)):
            if not settings:
                try:
                    self.tool(to, "check")
                except Problem as error:
                    raise Problem(f"{self.version(to)} 不能用现在的设置或存档，没有停服。升级以后改过设置的，加 --old-settings 用升级以前的设置；"
                                  f"存档不能用的，加 --data 连存档一起退。{error}") from None
            say("停服并备份……")
            self.leave(args.notice)
            self.secure_copy("rollback")
            if settings:
                write_json(self.config, settings)
            if before:
                self.put_back(before)
            self.copy_stack(to)
            self.bring(to)
            self.switch("current", to)
            self.switch("previous", old)

    def restore(self, args):
        path = Path(args.file).resolve()
        facts, _ = self.inspect_backup(path)
        self.ready()
        self.databases_up(self.current)
        self.need_room(3 * self.size(), "恢复")
        made = facts.get("version", "不知道哪个版本")
        warning = "" if made == self.version(self.current) else f"\n注意：它是 {made} 做的，现在是 {self.version(self.current)}。"
        if args.settings and not facts.get("settings"):
            raise Problem("这份备份旁边没有 .json，里面没有当时的设置")
        self.confirm(args, f"RESTORE {path.name[:-len('.sql.gz')]}", f"要用 {path.name} 换掉现在的全部存档。{warning}现在的存档会先备份一份。")
        with self.operation("restore", settings=args.settings):
            self.leave(args.notice)
            latest = self.secure_copy("replaced")
            if args.settings:
                write_json(self.config, facts["settings"])
            self.put_back(path)
            self.bring(self.current)
        say(f"已恢复。换下来的存档在 {latest}")

    def reset(self, args):
        """清空所有账号和角色，重新开服。"""
        config = read_json(self.config)
        for pair in args.set or []:
            key, _, value = pair.partition("=")
            if key not in self.settings["resetSettings"]:
                raise Problem(f"--set 只能改 release.json 的 resetSettings 里写的：{'、'.join(self.settings['resetSettings']) or '一个也没有'}")
            *folders, last = key.split(".")
            place = config
            for folder in folders:
                place = place.setdefault(folder, {})
            try:
                place[last] = json.loads(value)
            except ValueError:
                place[last] = value
        self.ready()
        self.databases_up(self.current)
        self.need_room(2 * self.size(), "清档")
        self.confirm(args, f"RESET {self.game}", f"要清空这台服务器上的所有账号和存档，流水、封禁和管理命令的记录也一起清掉，现在约 {self.size() >> 10} KB。密钥和其他设置不动，清空以前会备份。"
                     + ("".join(f"\n改设置：{pair}" for pair in args.set or [])))
        with self.operation("reset", settings=True):
            self.leave(args.notice)
            latest = self.secure_copy("reset")
            self.query("".join(f"DROP DATABASE IF EXISTS `{name}`; CREATE DATABASE `{name}` CHARACTER SET utf8mb4;" for name in self.databases()))
            self.clear_cache()
            if args.set:
                write_json(self.config, config)
            self.bring(self.current)
            with contextlib.suppress(FileNotFoundError):
                (self.current / "record.json").unlink()  # 升级以前的存档是清空以前的，不能再用 rollback --data 退回去
        say(f"已经清空并重新开服。反悔用 {self.home}/current/ops.py restore {latest} --settings")

    def confirm(self, args, phrase, text):
        say(text)
        if args.confirm is None:
            try:
                answer = input(f"确定就输入“{phrase}”再按回车：")
            except EOFError:
                answer = ""
        else:
            answer = args.confirm
        if answer.strip() != phrase:
            raise Problem(f"要输入的是“{phrase}”，什么都没有动")

    def recover(self, _):
        if not self.journal.exists():
            say("没有做到一半的事")
            return
        facts = read_json(self.journal)
        say(f"{facts['startedAt']} 的 {facts['operation']} 做到“{facts['phase']}”就断了，正在退回……")
        say(self.undo())

    def make_backup(self, args):
        self.need_room(self.size(), "备份")
        made = self.backup(args.purpose)
        say(str(made))
        values = self.operator()["backup"]
        for old in sorted((self.home / "backup").glob("*-daily.sql.gz"))[:-values["keepDaily"]]:
            old.unlink()
            with contextlib.suppress(FileNotFoundError):
                self.facts_file(old).unlink()
        if values["copyTo"]:
            self.copy_away(values["copyTo"])
        else:
            say("注意：备份没有复制到别处")

    def copy_away(self, folder):
        """把还没有复制过的备份复制到另一块盘，写完读回来核对。只往外写，从不删那边的文件。"""
        self.other_disk(folder)
        for path in sorted((self.home / "backup").glob("*.sql.gz")):
            for source in (path, self.facts_file(path)):
                target = Path(folder) / source.name
                if not source.is_file() or target.exists():
                    continue
                part = target.with_name(target.name + ".part")
                try:
                    with open(source, "rb") as reader, open(part, "wb") as writer:
                        shutil.copyfileobj(reader, writer, 1 << 20)
                        writer.flush()
                        os.fsync(writer.fileno())
                except OSError as error:
                    with contextlib.suppress(OSError):
                        part.unlink()
                    raise Problem(f"备份在 {path}，没有复制到 {folder}：{error}") from None
                if file_sha256(part) != file_sha256(source):
                    raise Problem(f"写到 {part} 的内容不对")
                os.replace(part, target)
                say(f"已复制 {source.name}")

    def verify(self, args):
        facts, tables = self.inspect_backup(Path(args.file))
        say(f"完整，{len(tables)} 张表，" + (f"{facts['createdUtc']} 由 {facts['version']} 备份" if facts else "旁边没有 .json，没有校验值可以对"))

    def cron_mark(self):
        return f"{self.home}/current/ops.py"

    def schedule(self, _):
        hour, minute = self.operator()["backup"]["at"].split(":")
        done = subprocess.run(["crontab", "-l"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        keep = [line for line in done.stdout.splitlines() if self.cron_mark() not in line]
        line = f"{int(minute)} {int(hour)} * * * '{self.cron_mark()}' backup daily >> '{self.home}/log/backup.log' 2>&1"
        subprocess.run(["crontab", "-"], input="\n".join([*keep, line]) + "\n", text=True, check=True)
        say(f"每天 {hour}:{minute} 备份，留最近 {self.operator()['backup']['keepDaily']} 份")

    def sweep(self):
        """旧版本的目录和镜像只留最近几个，现在的和上一个一定留着。备份不动。"""
        keep = {self.current, self.previous}
        used = {self.version(kit) for kit in keep}
        others = sorted((p for p in self.releases.iterdir() if p.is_dir() and p not in keep), key=lambda p: p.stat().st_mtime, reverse=True)
        for path in others[max(self.operator()["keepReleases"] - len(keep), 0):]:
            version = read_json(path / "package.json", {}).get("version")
            shutil.rmtree(path)
            if version not in used:
                with contextlib.suppress(Problem):
                    docker("image", "rm", f"{self.game}-server:{version}")

    def check(self, args):
        found = self.checks()
        if args.json:
            say(json.dumps(found, ensure_ascii=False, indent=1))
        else:
            words = {"ok": "可以", "problem": "有问题", "warning": "留意", "not_run": "not_run"}
            for item in found:
                say(f"[{words[item['state']]}] {item['title']}：{item['message']}")
        return 1 if any(item["state"] == "problem" for item in found) else 0

    def status(self, _):
        say(f"版本 {self.version(self.current)}" + (f"，上一个 {self.version(self.previous)}" if self.previous else ""))
        if self.journal.exists():
            facts = read_json(self.journal)
            say(f"注意：{facts['startedAt']} 的 {facts['operation']} 没有做完，运行 {self.home}/current/ops.py recover")
        for role, name in self.settings["services"].items():
            container = self.container(role, running=False)
            say(f"{name}：" + (self.inspect(container, "{{.State.Status}}，重启过 {{.RestartCount}} 次，{{.Config.Image}}") if container else "没有容器"))
        say(f"对外端口：{'能用' if self.ask('/healthz') == 204 else '连不上'}，入口{'关着，用 ops.py open 打开' if self.closed else '开着'}")
        latest = max((self.home / "backup").glob("*.sql.gz"), default=None)
        free, share, enough = self.room(self.operator())
        say(f"最近的备份：{latest.name if latest else '没有'}\n磁盘还剩 {free >> 20} MB（{share}%）{'' if enough else '，不够了'}")

    def logs(self, args):
        subprocess.run(["docker", "logs", "--tail", "200", *(["-f"] if args.follow else []), self.container("server", running=False)], check=False)

    def admin(self, args):
        """把后面的字原样交给游戏服务器程序的管理命令。服务器停着时另起一个容器来做。"""
        config, words = "/app/etc/server.json", args.words or ["help"]
        offset = time.strftime("%z")
        words = [words[0], "-config", config, "-by", login_name(), "-zone", f"{offset[:3]}:{offset[3:]}", *words[1:]] if words[0] != "help" else words
        container = self.container("server")
        if container:
            program = f"/app/{read_json(self.current / 'package.json')['binary']}"
            return subprocess.run(["docker", "exec", container, program, "admin", *words], stdin=subprocess.DEVNULL).returncode
        if words[0] != "help" and not self.container("mysql"):
            raise Problem(f"数据库没有运行，先运行 {self.home}/current/ops.py start")
        say(self.compose(self.current, "run", "--rm", "--no-deps", "-T", self.service("server"), "admin", *words).rstrip("\n"))
        return 0

    def show_peers(self, _):
        say("现在直接连着游戏服务器的地址：\n" + ("\n".join(self.peers()) or "没有人连着"))

    @contextlib.contextmanager
    def alone(self, wait):
        """同时只做一件事：定时备份不会撞上升级。"""
        with open(self.state / "lock", "w", encoding="utf-8") as stream:
            deadline = time.monotonic() + wait
            while True:
                try:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() > deadline:
                        raise Problem("另一个 ops.py 正在做事，等它做完再来") from None
                    time.sleep(1)
            yield


READING = {"check", "status", "logs", "peers", "verify"}


def parser():
    top = argparse.ArgumentParser(description="正式服的安装、启停、升级、退回、备份、恢复和清档。")
    sub = top.add_subparsers(dest="command", metavar="命令", required=True)

    def add(name, text, notice=False, confirm=False):
        item = sub.add_parser(name, help=text, description=text)
        if notice:
            item.add_argument("--notice", type=int, default=0, metavar="分钟", help="先预告几分钟，每分钟一次")
        if confirm:
            item.add_argument("--confirm", metavar="要输入的字", help="不问，直接用这几个字确认")
        return item

    add("install", "第一次安装，在解压出来的目录里运行")
    add("start", "建表并启动")
    add("stop", "送走在线的人，停下三个容器", notice=True)
    add("restart", "重启游戏服务器，改了设置以后用", notice=True)
    add("close", "关上入口并送走所有人，服务器照常运行")
    add("open", "打开入口")
    add("status", "版本、容器、最近的备份、磁盘")
    item = add("check", "上线前清单，能查的自动查，查不了的写 not_run")
    item.add_argument("--json", action="store_true", help="打印 JSON")
    item = add("logs", "游戏服务器的日志")
    item.add_argument("-f", "--follow", action="store_true", help="一直看")
    add("peers", "现在直接连着的地址，用来核对负载均衡的网段")
    item = add("backup", "备份一份，不用停服")
    item.add_argument("purpose", nargs="?", default="manual", choices=["manual", "daily"], help="daily 只留最近几份")
    item = add("verify", "检查一份备份坏没坏，不动存档")
    item.add_argument("file")
    item = add("restore", "用备份换掉现在的存档，要确认", notice=True, confirm=True)
    item.add_argument("file")
    item.add_argument("--settings", action="store_true", help="设置也换回备份那时的")
    item = add("reset", "清空所有账号和存档，重新开服，要确认", notice=True, confirm=True)
    item.add_argument("--set", action="append", metavar="名字=值", help="顺便改一项设置，例如开服日期")
    add("upgrade", "升级，在新包解压出来的目录里运行，不成功会自动退回", notice=True)
    item = add("rollback", "换回上一个版本", notice=True, confirm=True)
    item.add_argument("--data", action="store_true", help="存档也退到升级以前，要确认")
    item.add_argument("--old-settings", action="store_true", help="设置也用升级以前的")
    item = add("admin", "管理命令：查玩家、补发、公告、踢人、封禁、流水、对账。不带别的字列出全部")
    item.add_argument("words", nargs=argparse.REMAINDER, metavar="...")
    add("recover", "做到一半断电或被强行停掉以后，退回动手以前")
    add("schedule", "每天自动备份")
    return top


def main():
    args = parser().parse_args()
    if getattr(args, "notice", 0) < 0:
        raise Problem("--notice 后面写分钟数")
    os.umask(0o077)
    server = Server()
    name = args.command
    run = {"backup": server.make_backup, "peers": server.show_peers, "close": lambda _: server.close(), "open": lambda _: server.open()}.get(
        name) or getattr(server, name)
    if name == "install":
        return run(args)
    server.current  # 没有安装就在这里停下
    if name in READING or name == "admin" and "yes" not in (word.lstrip("-").split("=")[0] for word in args.words):
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)  # 后面接 head 一类的命令时安静地停下
        return run(args)
    if server.home.stat().st_uid != os.getuid():
        raise Problem("要用安装时的那个账号运行")
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    with server.alone(600 if name == "backup" else 0):
        if server.journal.exists() and name != "recover":
            facts = read_json(server.journal)
            raise Problem(f"{facts['startedAt']} 的 {facts['operation']} 没有做完，先运行 {server.home}/current/ops.py recover")
        return run(args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (Problem, subprocess.SubprocessError, OSError) as problem:
        sys.exit(f"没有成功：{problem}")
    except KeyboardInterrupt:
        sys.exit("被中断了")
