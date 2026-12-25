"""Write a development deployment kit (image, Compose, configurations, scripts) for a GREA framework project.

Create-only. The kit runs the single and distributed profiles against MySQL and Redis on loopback: MySQL
and Redis use TLS with one account per data owner, distributed roles use mutual TLS, and the gateway serves
plain HTTP because TLS ends at the load balancer in production. Configurations are development ones;
production configurations, identities and secrets stay with the project.
"""
import json
import os
import re
import shutil
from pathlib import Path

from grea.kernel.io import safe

ROLES = ("gateway", "login", "world", "game", "billing", "chat")
OWNERS = ("login", "world", "game", "billing", "chat")
GAME = re.compile(r"^[a-z][a-z0-9]{1,23}$")
PACKAGE = re.compile(r"^\./cmd/[A-Za-z0-9_-]+$")
TEMPLATES = Path(__file__).resolve().parents[3] / "tools" / "server-go" / "stack"
SKIP = {".git", "bin", "data", "GreaRewrite", "node_modules", ".gocache", "vendor"}


def _yaml(value, indent=0):
    """Block-style YAML for dicts, lists and scalars (strings are always quoted)."""
    pad = "  " * indent
    if isinstance(value, dict):
        lines = []
        for key, item in value.items():
            if isinstance(item, (dict, list)) and item:
                lines.append(f"{pad}{key}:\n{_yaml(item, indent + 1)}")
            else:
                lines.append(f"{pad}{key}: {_scalar(item)}")
        return "\n".join(lines)
    lines = []
    for item in value:
        if isinstance(item, dict) and item:
            first, *rest = _yaml(item, indent + 1).split("\n")
            lines.append(f"{pad}- {first.lstrip()}" + "".join("\n" + r for r in rest))
        else:
            lines.append(f"{pad}- {_scalar(item)}")
    return "\n".join(lines)


def _scalar(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, (dict, list)):
        return "{}" if isinstance(value, dict) else "[]"
    return json.dumps(str(value), ensure_ascii=False)


def _bind(source, target):
    return {"type": "bind", "source": source, "target": target, "read_only": True, "bind": {"create_host_path": False}}


def _module_section(root, local_config, config_dir):
    """The local profile's module settings, with project paths rewritten for config_dir and collected as assets."""
    doc = json.loads(local_config.read_text(encoding="utf-8"))
    assets = set()

    def rewrite(value):
        if isinstance(value, dict):
            return {k: rewrite(v) for k, v in value.items()}
        if isinstance(value, list):
            return [rewrite(v) for v in value]
        if isinstance(value, str) and value and not os.path.isabs(value):
            candidate = (local_config.parent / value)
            if candidate.exists():
                real = candidate.resolve()
                if not real.is_relative_to(root):
                    raise ValueError(f"module path {value!r} leaves the project")
                rel = real.relative_to(root).as_posix()
                # Modules read files beside the ones they name; bake the whole top-level directory.
                assets.add(rel.split("/", 1)[0])
                return os.path.relpath(root / rel, config_dir).replace(os.sep, "/")
        return value
    return rewrite(doc.get("module")), assets


def _config(game, profile, role, port_listen, module):
    run = f"/run/{game}"
    ca = {"ca": f"{run}/common/ca.pem"}
    owners = OWNERS if role is None else [o for o in OWNERS if o == role]
    doc = {"schemaVersion": 1, "game": game, "realm": f"{profile}-dev", "profile": profile, "environment": "development",
           "instance": f"{role or profile}-dev"}
    if role is not None:
        doc["roles"] = [role]
    if role in (None, "gateway"):
        doc["gateway"] = {"listen": port_listen, "proxyTermination": True}
    if role is None:
        doc["transport"] = {"mode": "inproc"}
    else:
        doc["transport"] = {"mode": "mtls", "listen": "0.0.0.0:7443",
                            "tls": {"ca": f"{run}/pki/ca.pem", "cert": f"{run}/pki/cert.pem", "key": f"{run}/pki/key.pem"},
                            "peers": {r: f"{r}:7443" for r in ROLES if r != role}}
    if owners:
        doc["storage"] = {"driver": "mysql", "mysql": {o: {"dsnFile": f"{run}/owners/{o}.dsn", "tls": ca} for o in owners}}
    doc["cache"] = {"driver": "redis", "redis": {"endpoint": "redis:6379", "username": game, "passwordFile": f"{run}/common/redis.password",
                                                 "prefix": f"{game}:{profile}-dev:", "tls": ca}}
    if role in (None, "login"):
        doc["login"] = {"providers": [{"type": "devtoken", "credentialFile": f"{run}/login/devtokens"}]}
    if module is not None:
        doc["module"] = module
    return doc


def _compose(game, profile, out_rel, image_env, port, roles):
    run = f"/run/{game}"
    local = f"./.local/{profile}"
    server = {"image": f"${{{image_env}_IMAGE:-{game}-server:local}}", "pull_policy": "never",
              "user": f"${{{image_env}_UID:?select the profile env file}}:${{{image_env}_GID:?select the profile env file}}",
              "init": True, "read_only": True, "restart": "on-failure:8",
              "depends_on": {"mysql": {"condition": "service_healthy"}, "redis": {"condition": "service_healthy"}}}
    services = {}
    for role in roles:
        name = "server" if profile == "single" else role
        config = "single.json" if profile == "single" else f"distributed/{role}.json"
        volumes = [_bind(f"./configs/{config}", f"/app/{out_rel}/configs/{config}"), _bind(f"{local}/common", f"{run}/common")]
        if profile == "single" or role in OWNERS:
            for owner in (OWNERS if profile == "single" else [role]):
                volumes.append(_bind(f"{local}/owners/{owner}.dsn", f"{run}/owners/{owner}.dsn"))
        if profile == "single" or role == "login":
            volumes.append(_bind(f"{local}/login", f"{run}/login"))
        if profile == "distributed":
            volumes += [_bind(f"{local}/pki/ca.pem", f"{run}/pki/ca.pem"), _bind(f"{local}/pki/{role}.pem", f"{run}/pki/cert.pem"),
                        _bind(f"{local}/pki/{role}-key.pem", f"{run}/pki/key.pem")]
        service = dict(server, command=["serve", "-config", f"/app/{out_rel}/configs/{config}"], volumes=volumes)
        if role in ("gateway", None) or profile == "single":
            service["ports"] = [f"127.0.0.1:{port}:8080"]
        services[name] = service
    return f"name: {game}-{profile}\ninclude:\n  - compose.dependencies.yaml\n\n" + _yaml({"services": services}) + "\n"


def generate(project, package, out=None, port_single=18080, port_distributed=18090, game=None):
    """Write the kit into out (default <project>/deploy). Paths in the kit are relative to the project."""
    root = safe(project)
    if not (root / "go.mod").is_file():
        raise ValueError("Expected a Go module at --project")
    if not PACKAGE.match(package) or not (root / package / "main.go").is_file():
        raise ValueError("Expected --package to be ./cmd/<name> with a main.go")
    target = safe(out) if out else root / "deploy"
    if not target.is_relative_to(root) or target == root:
        raise ValueError("The kit lives inside the project (Compose mounts project files)")
    if target.exists():
        raise ValueError(f"{target} already exists; the stack kit is create-only")
    from .server_go import inspect
    found = inspect(root)
    local = [root / p for p in found["profiles"].get("local", [])]
    if game is None:
        configured = {json.loads(p.read_text(encoding="utf-8")).get("game") for p in local}
        game = re.sub(r"[^a-z0-9]", "", (configured.pop() if len(configured) == 1 else root.name).lower())
    if not GAME.match(game):
        raise ValueError("game must be 2-24 lowercase letters or digits (it names databases, users and paths)")
    for port in (port_single, port_distributed):
        if not 1024 < int(port) < 65536:
            raise ValueError("ports must be between 1025 and 65535")
    out_rel = target.relative_to(root).as_posix()
    binary = package.rsplit("/", 1)[1]
    env = game.upper()
    files = {}
    assets = set()
    for profile, roles in (("single", [None]), ("distributed", list(ROLES))):
        for role in roles:
            name = "single.json" if role is None else f"distributed/{role}.json"
            config_dir = target / "configs" / Path(name).parent
            module = None
            if local:
                module, used = _module_section(root, local[0], config_dir)
                assets |= used
            doc = _config(game, profile, role, "0.0.0.0:8080", module)
            files[f"configs/{name}"] = json.dumps(doc, ensure_ascii=False, indent=1) + "\n"
    files["compose.single.yaml"] = _compose(game, "single", out_rel, env, port_single, [None])
    files["compose.distributed.yaml"] = _compose(game, "distributed", out_rel, env, port_distributed, list(ROLES))
    copies = "".join(f"RUN mkdir -p /out/assets/{Path(a).parent.as_posix()} && cp -RL {a} /out/assets/{a}\n" for a in sorted(assets))
    values = {"__GAME__": game, "__ENV__": env, "__BINARY__": binary, "__PACKAGE__": package, "__OUT__": out_rel,
              "__PORT_SINGLE__": str(port_single), "__PORT_DISTRIBUTED__": str(port_distributed),
              "__ASSET_COPIES__": copies, "__OWNERS__": " ".join(OWNERS), "__DATABASES__": " ".join(f"{o}:{game}_{o}" for o in OWNERS), "__ROLES__": ",".join(ROLES),
              "__ROOT_REL__": os.path.relpath(root, target).replace(os.sep, "/")}
    for template in sorted(TEMPLATES.iterdir()):
        if template.is_file():
            text = template.read_text(encoding="utf-8")
            for key, value in values.items():
                text = text.replace(key, value)
            name = template.name.removesuffix(".tmpl")
            files[".gitignore" if name == "gitignore" else name] = text
    target.mkdir(parents=True)
    written = []
    for rel, text in sorted(files.items()):
        path = target / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        if rel.endswith(".sh") or rel == "prepare_local.py":
            path.chmod(0o755)
        written.append(rel)
    return {"schemaVersion": 1, "status": "ok", "output": str(target), "game": game, "package": package,
            "ports": {"single": port_single, "distributed": port_distributed}, "assets": sorted(assets), "files": written,
            "next": f"{out_rel}/stack.sh single up  (builds the image, prepares secrets, migrates, serves)",
            "limitations": ["Development stack only: devtoken sign-in, development environment, self-signed internal TLS",
                            "Production needs its own configurations, identity provider, secrets and a TLS-terminating load balancer"]}
