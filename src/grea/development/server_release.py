"""Release package of a GREA framework server: one file that a Linux machine with Docker installs without network access.

`init` writes the settings a project keeps under version control; `pack` builds the program and the images and puts them
with the operations script (tools/server-go/release/ops.py) into a .tar. The package shares the MySQL and Redis files
and the credentials code of the development kit (server_stack). Passwords are made on the server, never here.
"""
import datetime
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

from jsonschema import Draft202012Validator

from grea.contracts.server_release import OPERATOR, OWNERS, SETTINGS, SETTINGS_DOCUMENT
from grea.kernel.errors import fail
from grea.kernel.io import safe

from .server_stack import PACKAGE, TEMPLATES as STACK, _bind, _module_section, _yaml

RELEASE = STACK.parent / "release"
GAME = re.compile(r"^[a-z][a-z0-9-]{1,23}$")
VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
ARCHITECTURES = ("amd64", "arm64")
SHARED = ("mysql-entrypoint.sh.tmpl", "mysql-init.sh.tmpl", "redis.conf.tmpl")
# File names and first bytes that have no place in a package.
SECRET_NAME = re.compile(r"(?i)(^\.env(\..*)?$|\.(pem|key|p12|pfx|jks|dsn|password)$|^id_(rsa|ed25519|ecdsa)$)")
SECRET_TEXT = re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----")
CONFIG_SECRET = re.compile(r"(?i)(password|passwd|secret|token|privatekey|apikey|dsn)$")


def _images():
    """The pinned images of the development kit, so that both are updated in one place."""
    text = (STACK / "compose.dependencies.yaml.tmpl").read_text(encoding="utf-8")
    found = re.findall(r"^    image: (\S+@sha256:[0-9a-f]{64})$", text, re.M)
    return {"mysql": next(i for i in found if "mysql" in i), "redis": next(i for i in found if "redis" in i)}


def _json(path, code="SERVER_RELEASE_INPUT"):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        fail(code, str(path), str(error))


def server_config(game, databases, services, port, module):
    """Production configuration of the single profile; the person who runs the server fills in trustedProxies."""
    ca = {"ca": f"/run/{game}/common/ca.pem"}
    config = {
        "schemaVersion": 1, "game": game, "realm": "s1", "profile": "single", "environment": "production", "instance": "s1-1",
        "gateway": {"listen": f"0.0.0.0:{port}", "proxyTermination": True, "trustedProxies": []},
        "transport": {"mode": "inproc"},
        "storage": {"driver": "mysql", "mysql": {owner: {"dsnFile": f"/run/{game}/owners/{owner}.dsn", "tls": ca} for owner in databases}},
        "cache": {"driver": "redis", "redis": {"endpoint": f"{services['redis']}:6379", "username": game, "passwordFile": f"/run/{game}/common/redis.password",
                                               "prefix": f"{game}:s1:", "tls": ca}},
        "login": {"providers": [{"type": "password"}]},
    }
    if module is not None:
        config["module"] = module
    return config


def init(project, package, out=None, game=None):
    """Write release.json and server.json into a new directory of the project (default <project>/release)."""
    from .server_go import inspect

    root = safe(project)
    if not (root / "go.mod").is_file():
        raise ValueError("Expected a Go module at --project")
    if not PACKAGE.match(package) or not (root / package / "main.go").is_file():
        raise ValueError("Expected --package to be ./cmd/<name> with a main.go")
    target = safe(out) if out else root / "release"
    if not target.is_relative_to(root) or target == root:
        raise ValueError("Expected --out inside the project")
    if target.exists():
        raise ValueError(f"{target} already exists; release-init never overwrites settings")
    local = [root / p for p in inspect(root)["profiles"].get("local", [])]
    game = game or next((_json(p).get("game") for p in local), None) or re.sub(r"[^a-z0-9]", "", root.name.lower())
    if not GAME.match(game):
        raise ValueError("--game must be the game of the server configuration: 2-24 lowercase letters, digits or hyphens")
    module, assets = _module_section(root, local[0], root / "etc") if local else (None, set())
    key = game.replace("-", "_")
    databases, services = {owner: f"{key}_{owner}" for owner in OWNERS}, {name: name for name in ("server", "mysql", "redis")}
    settings = {
        "contract": SETTINGS, "game": game, "package": package, "assets": sorted(assets), "services": services, "databases": databases,
        "port": 8080, "socketPath": "/grea.client.v1.Client/Connect", "timeZone": "UTC", "images": _images(),
        "memory": {"server": "2g", "mysql": "2g", "redis": "256m"}, "mysqlOptions": ["--innodb-buffer-pool-size=1G", "--disable-log-bin"],
        "home": f"/srv/{game}", "secrets": [], "hooks": {"notice": [], "close": [], "open": []}, "resetSettings": [], "certificateDays": 3650,
        "operator": {
            "listen": "127.0.0.1:8080", "publicUrl": "", "webOrigins": [], "startSeconds": 150, "stopSeconds": 90,
            "backup": {"keepDaily": 14, "at": "04:30", "copyTo": "", "verifyRestore": True},
            "disk": {"minFreePercent": 10, "minFreeMegabytes": 2048},
            "bandwidth": {"players": 0, "kilobitsPerPlayer": 0, "linkMegabits": 0}, "keepReleases": 3},
    }
    validate(settings, "release.json")
    target.mkdir(parents=True)
    for name, value in (("release.json", settings), ("server.json", server_config(game, databases, services, 8080, module))):
        (target / name).write_text(json.dumps(value, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    return {"schemaVersion": 1, "status": "ok", "output": str(target), "game": game, "assets": settings["assets"], "files": ["release.json", "server.json"],
            "next": f"Review both files, then: grea server release-pack --project {root} --settings {target / 'release.json'} --version <version> --out <new directory>",
            "notes": ["Sign-in is the framework's account and password provider; platform sign-in and payment need the project's own providers and secrets.",
                      "Without hooks.notice and hooks.close players are disconnected without a message when the server stops."]}


def validate(settings, where):
    problems = sorted(Draft202012Validator(SETTINGS_DOCUMENT).iter_errors(settings), key=lambda e: list(map(str, e.path)))
    if problems:
        fail("SERVER_RELEASE_SETTINGS", where, "; ".join(f"{'.'.join(map(str, e.path)) or '$'}: {e.message}" for e in problems[:8]))
    names = list(settings["databases"].values())
    if len(set(names)) != len(names) or len(set(settings["services"].values())) != 3:
        fail("SERVER_RELEASE_SETTINGS", where, "databases and services need different names")


def check_config(config, settings, where):
    """What the program's own check cannot know: the configuration has to fit the package, and holds no secret itself."""
    game, problems = settings["game"], []
    if config.get("game") != game:
        problems.append(f"game is {config.get('game')!r}, release.json says {game!r}")
    if config.get("profile") != "single" or config.get("environment", "production") != "production":
        problems.append("the package runs the single profile in the production environment")
    if str(config.get("gateway", {}).get("listen", "")).rsplit(":", 1)[-1] != str(settings["port"]):
        problems.append(f"gateway.listen must use port {settings['port']}")

    def walk(value, path):
        if isinstance(value, dict):
            for key, item in value.items():
                if isinstance(item, str) and item and CONFIG_SECRET.search(key):
                    problems.append(f"{path + key} holds a secret; name a file below /run/{game}/ instead")
                walk(item, f"{path}{key}.")
        elif isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, f"{path}{index}.")
    walk(config, "")
    if problems:
        fail("SERVER_RELEASE_CONFIG", where, "; ".join(problems))


def compose(settings, architecture, binary):
    """The three containers. RELEASE_* come from ops.py; do not call docker compose directly."""
    game, names, memory = settings["game"], settings["services"], settings["memory"]
    run, log = f"/run/{game}", {"driver": "json-file", "options": {"max-size": "50m", "max-file": "10"}}
    owner = "${RELEASE_UID}:${RELEASE_GID}"

    def home(folder, target):
        return _bind("${RELEASE_HOME}/" + folder, target)
    hardened = {"read_only": True, "cap_drop": ["ALL"], "security_opt": ["no-new-privileges:true"]}
    tags = image_tags(settings, architecture)
    services = {
        names["server"]: {
            "image": f"{game}-server:${{RELEASE_VERSION}}", "pull_policy": "never", "user": owner, "init": True, **hardened,
            "restart": "unless-stopped", "stop_grace_period": "${RELEASE_STOP}", "mem_limit": memory["server"], "logging": log,
            "environment": {"TZ": settings["timeZone"]}, "command": ["serve", "-config", "/app/etc/server.json"],
            "depends_on": {names["mysql"]: {"condition": "service_healthy"}, names["redis"]: {"condition": "service_healthy"}},
            "ports": [f"${{RELEASE_LISTEN}}:{settings['port']}"],
            "volumes": [home("etc", "/app/etc"), *(home(f"secrets/{name}", f"{run}/{name}") for name in secret_folders(settings))]},
        names["mysql"]: {
            "image": f"{game}-mysql:{tags['mysql']}", "pull_policy": "never", "restart": "unless-stopped", "stop_grace_period": "120s",
            "mem_limit": memory["mysql"], "logging": log, "entrypoint": ["/bin/sh", f"/opt/{game}/mysql-entrypoint.sh"],
            "command": ["mysqld", "--require-secure-transport=ON", "--mysqlx=OFF", "--partial-revokes=ON", f"--ssl-ca=/run/{game}-mysql/ca.pem",
                        f"--ssl-cert=/run/{game}-mysql/cert.pem", f"--ssl-key=/run/{game}-mysql/key.pem", *settings["mysqlOptions"]],
            "environment": {"MYSQL_ROOT_HOST": "localhost"}, "tmpfs": [f"/run/{game}-mysql"],
            "volumes": [dict(home("mysql", "/var/lib/mysql"), read_only=False), home("stack", f"/opt/{game}"), home("secrets/mysql", "/run/mysql-input")],
            "healthcheck": {"test": ["CMD", "mysqladmin", "--protocol=tcp", "--host=127.0.0.1", "--ssl-mode=REQUIRED", "ping", "--silent"],
                            "interval": "2s", "timeout": "5s", "retries": 150}},
        names["redis"]: {
            "image": f"{game}-redis:{tags['redis']}", "pull_policy": "never", "user": owner, **hardened, "restart": "unless-stopped",
            "mem_limit": memory["redis"], "logging": log, "command": ["redis-server", f"/opt/{game}/redis.conf"], "tmpfs": ["/data"],
            "volumes": [home("stack", f"/opt/{game}"), home("secrets/redis", f"{run}/redis"), home("secrets/common", f"{run}/common")],
            "healthcheck": {"test": ["CMD-SHELL", f"REDISCLI_AUTH=$$(cat {run}/common/redis.password) redis-cli --tls --cacert {run}/redis/ca.pem "
                                     f"-h {names['redis']} --user {game} ping | grep -qx PONG"], "interval": "2s", "timeout": "5s", "retries": 30}},
    }
    return ("# 由 grea server release-pack 生成。不要直接用 docker compose，用 ops.py：目录、版本和端口由它给。\n"
            + _yaml({"services": services}) + "\n")


def secret_folders(settings):
    """Folders below secrets/ that the server may read; the ones of MySQL and Redis are not among them."""
    return sorted({"common", "owners", "login", *(item["file"].split("/")[0] for item in settings["secrets"])} - {"mysql", "redis"})


def image_tags(settings, architecture):
    """A tag names the exact upstream image, so that a package with another MySQL never reuses the old one."""
    return {name: f"{image.rsplit(':', 1)[1][:12]}-{architecture}" for name, image in settings["images"].items()}


def _docker(*args, code="SERVER_RELEASE_IMAGE", **options):
    done = subprocess.run(["docker", *map(str, args)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800, **options)
    if done.returncode:
        fail(code, f"docker {args[0]}", done.stderr.strip()[-2000:])
    return done.stdout.strip()


def by_digest(image):
    """name:tag@digest without the tag. Docker does not always find an image it has under both at once."""
    name, digest = image.split("@", 1)
    folder, _, last = name.rpartition("/")
    return f"{folder}{'/' if folder else ''}{last.split(':')[0]}@{digest}"


def _present(image, platform):
    return subprocess.run(["docker", "image", "inspect", "--platform", platform, image], capture_output=True, timeout=60).returncode == 0


def _copy_assets(root, names, target):
    """Project files that go beside the program. Links are resolved and may not leave the project."""
    def walk(source, place):
        real = source.resolve()
        if not real.is_relative_to(root):
            fail("SERVER_RELEASE_ASSET", str(source.relative_to(root)), "leaves the project")
        if real.is_dir():
            for entry in sorted(real.iterdir()):
                if entry.name not in (".DS_Store", ".git", ".local", "__pycache__"):
                    walk(entry, place / entry.name)
        elif real.is_file():
            place.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(real, place)
        else:
            fail("SERVER_RELEASE_ASSET", str(source), "does not exist")
    for name in names:
        source = root / name
        if Path(name).is_absolute() or ".." in Path(name).parts or name in ("etc", "."):
            fail("SERVER_RELEASE_ASSET", name, "expected a path inside the project, and not etc")
        walk(source, target / name)


def audit(folder, root):
    """Nothing private leaves the build machine: no keys, no local paths. Returns the number of files looked at."""
    places = {str(Path.home()), str(root), str(folder)}
    # As written by programs on Windows, in JSON and with forward slashes.
    private = [text.encode() for place in places if len(place) > 4 for text in {place, place.replace("\\", "\\\\"), place.replace("\\", "/")}]
    count, bad = 0, []
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        count, name = count + 1, path.relative_to(folder).as_posix()
        if SECRET_NAME.search(path.name):
            bad.append(f"{name} is called like a secret")
            continue
        data = path.read_bytes()
        if SECRET_TEXT.search(data):
            bad.append(f"{name} contains a private key")
        bad += [f"{name} contains a path of this machine" for text in private if text in data][:1]
    if bad:
        fail("SERVER_RELEASE_PRIVATE", str(root), "; ".join(bad[:10]))
    return count


def _sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_sums(kit):
    """SHA256SUMS over every other file; ops.py refuses a package that does not match it."""
    rows = [f"{_sha256(p)}  {p.relative_to(kit).as_posix()}\n" for p in sorted(kit.rglob("*")) if p.is_file() and p.name != "SHA256SUMS"]
    (kit / "SHA256SUMS").write_text("".join(rows), encoding="utf-8", newline="\n")


def write_tar(kit, target):
    def clean(entry):
        entry.uid = entry.gid = 0
        entry.uname = entry.gname = ""
        entry.mode = 0o755 if entry.isdir() or entry.name.endswith("/ops.py") else 0o644
        return entry
    with tarfile.open(target, "w", format=tarfile.PAX_FORMAT) as archive:
        archive.add(kit, kit.name, filter=clean)


def readme(settings, architecture, version):
    text = (RELEASE / "README.md.tmpl").read_text(encoding="utf-8")
    names = settings["services"]
    secrets = "".join(f"\n   - `secrets/{item['file']}`：{item['purpose']}" for item in settings["secrets"]) or "\n   - 这个包没有要手工放的密钥"
    hooks = settings["hooks"]
    stop = ("先通知在线的人" if hooks["notice"] else "这个游戏没有写通知的命令，在线的人直接断开") + "，再" + (
        "用游戏自己的命令关入口、送走人" if hooks["close"] else "由框架断开所有连接、不再接新的连接") + "，最后停进程"
    values = {"GAME": settings["game"], "VERSION": version, "ARCHITECTURE": architecture, "HOME": settings["home"], "SECRETS": secrets, "STOP": stop,
              "PORT": str(settings["port"]), "SERVER": names["server"], "MYSQL": names["mysql"], "REDIS": names["redis"], "ZONE": settings["timeZone"]}
    for key, value in values.items():
        text = text.replace(f"__{key}__", value)
    return text


def pack(project, settings_file, version, out, architecture="amd64", pull=False):
    """Build <out>/<game>-<version>-linux-<architecture>.tar and package.json beside it."""
    from .server_local import build

    root, settings_path, target = safe(project), safe(settings_file), safe(out)
    if architecture not in ARCHITECTURES:
        raise ValueError("Expected --architecture amd64 or arm64")
    if not VERSION.match(version):
        raise ValueError("--version uses letters, digits, dots, hyphens and underscores")
    if target.exists():
        raise ValueError("Expected a new output directory")
    settings = _json(settings_path)
    validate(settings, str(settings_path))
    config = _json(settings_path.parent / "server.json")
    check_config(config, settings, str(settings_path.parent / "server.json"))
    if shutil.which("docker") is None:
        fail("SERVER_RELEASE_DOCKER", "docker", "Docker is needed to build the images")
    game, platform, binary = settings["game"], f"linux/{architecture}", settings["package"].rsplit("/", 1)[1]
    tags = image_tags(settings, architecture)
    for name, image in settings["images"].items():
        found = by_digest(image)
        if not _present(found, platform):
            if not pull:
                fail("SERVER_RELEASE_IMAGE", image, f"The image for {platform} is not on this machine; run again with --pull to download it by its digest")
            _docker("pull", "-q", "--platform", platform, image)
        _docker("tag", found, f"{game}-{name}:{tags[name]}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".grea-release-", dir=target.parent) as temporary:
        work = Path(temporary)
        built = build(root, settings["package"], work / "program", platform=platform)
        app = work / "image/app"
        app.mkdir(parents=True)
        shutil.copyfile(work / "program" / binary, app / binary)
        (app / binary).chmod(0o755)
        _copy_assets(root, settings["assets"], app)
        (app / "etc").mkdir()
        for path in app.rglob("*"):
            path.chmod(0o755 if path.is_dir() or path == app / binary else 0o644)
        audit(app, root)
        (work / "image/Dockerfile").write_text((RELEASE / "Dockerfile.tmpl").read_text(encoding="utf-8").replace("__BINARY__", binary), encoding="utf-8", newline="\n")
        image = f"{game}-server:{version}"
        _docker("build", "-q", "--network", "none", "--pull=false", "--provenance=false", "--platform", platform, "--build-arg", f"ROOTS={game}-mysql:{tags['mysql']}",
                "-t", image, work / "image")

        kit = work / f"{game}-{version}-linux-{architecture}"
        (kit / "stack").mkdir(parents=True)
        replace = {"__GAME__": game, "__DATABASES__": " ".join(f"{o}:{d}" for o, d in settings["databases"].items())}
        for name in SHARED:
            text = (STACK / name).read_text(encoding="utf-8")
            for key, value in replace.items():
                text = text.replace(key, value)
            (kit / "stack" / name.removesuffix(".tmpl")).write_text(text, encoding="utf-8", newline="\n")
        for source in (RELEASE / "ops.py", STACK / "credentials.py"):  # line ends of a Windows checkout would break the first line
            (kit / source.name).write_text(source.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
        (kit / "ops.py").chmod(0o755)
        shutil.copyfile(work / "program/THIRD_PARTY_NOTICES.txt", kit / "THIRD_PARTY_NOTICES.txt")
        package = {"schemaVersion": 1, "game": game, "version": version, "architecture": architecture, "binary": binary, "tags": tags,
                   "createdUtc": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                   "framework": built["framework"], "toolchain": built["toolchain"], "sourceSha256": built["sourceSha256"], "images": settings["images"]}
        for name, text in (("compose.yaml", compose(settings, architecture, binary)), ("README.md", readme(settings, architecture, version)),
                           ("release.json", json.dumps(settings, ensure_ascii=False, indent=1) + "\n"),
                           ("server.json", json.dumps(config, ensure_ascii=False, indent=1) + "\n"),
                           ("package.json", json.dumps(package, ensure_ascii=False, indent=1) + "\n")):
            (kit / name).write_text(text, encoding="utf-8", newline="\n")
        audit(kit, root)
        with subprocess.Popen(["docker", "save", "--platform", platform, image, *(f"{game}-{name}:{tag}" for name, tag in tags.items())],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as source, gzip.GzipFile(kit / "images.tar.gz", "wb", compresslevel=5, mtime=0) as packed:
            shutil.copyfileobj(source.stdout, packed, 1 << 20)
            problem = source.stderr.read().decode("utf-8", "replace")
        if source.returncode:
            fail("SERVER_RELEASE_IMAGE", "docker save", problem[-2000:])
        write_sums(kit)
        output = work / "output"
        output.mkdir()
        archive = output / f"{kit.name}.tar"
        write_tar(kit, archive)
        receipt = {**package, "package": archive.name, "bytes": archive.stat().st_size, "sha256": _sha256(archive),
                   "checked": ["no secrets, private keys or local paths in the package and the image", "images built without network access"],
                   "rehearsal": "not_run"}
        (output / "package.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
        os.replace(output, target)
    return {**receipt, "status": "ok", "output": str(target / receipt["package"]),
            "next": f"grea server release-rehearse --old <package now in use> --new {target / receipt['package']} --out <new directory>"}


__all__ = ["OPERATOR", "init", "pack", "validate", "write_sums", "write_tar"]
