"""Go server tools that do not depend on a project layout: protocol compatibility, bounded build diagnostics,
the pinned toolchain and protocol plugins, plus framework-aware inspection and project generation.

Commands of the pre-framework six-process seed (module-*, migration-*, compose-plan, runtime-inspect, build)
are retired; see RETIRED for their replacements."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from grea.host.provider_tools import executable_or_install, go_environment, resolve

# Retired seed actions keep their parameters and explain the framework replacement.
RETIRED = {
    "module-generate": "A framework project is one game module; add features as packages (see the scaffold from `grea server generate`).",
    "module-plan": "A framework project is one game module; plan feature work with `grea server rewrite-plan` or in code.",
    "compose-plan": "Use `grea server stack --project <Server> --package ./cmd/<name>`; it writes the Compose files of a framework project for the single and the distributed profile.",
    "migration-plan": "Framework migrations are versioned in code; run `<server binary> check -config <file>` to list pending ones.",
    "migration-state": "Run `<server binary> check -config <file>`; it lists pending migrations per owner.",
    "migration-apply": "Run `<server binary> migrate -config <file>` (the stack scripts do this before serving).",
    "runtime-inspect": "Probe the gateway's /healthz and /readyz; the stack scripts wait on them.",
    "build": "Use `grea server local-bundle --target linux/<arch>` for a binary, or the stack's image build for containers.",
}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file(path: Path, root: Path) -> dict[str, Any]:
    raw = path.read_bytes()
    return {"path": path.relative_to(root).as_posix(), "bytes": len(raw), "sha256": _sha(raw)}


SKIP = {".git", "node_modules", "vendor", "bin", ".gocache", "GreaRewrite"}


def inspect(project: str | os.PathLike[str]) -> dict[str, Any]:
    """Inspect a Go server built on the GREA framework without executing Go, protoc, Docker or project code."""
    from .server_framework import state as framework_state
    root = Path(project).expanduser().resolve(strict=True)
    if not (root / "go.mod").is_file():
        raise ValueError("project must be a Go module (go.mod)")
    files = sorted(p for p in root.rglob("*") if p.is_file() and not p.is_symlink()
                   and not SKIP.intersection(p.relative_to(root).parts[:-1]) and not p.name.startswith("."))
    rels = [p.relative_to(root).as_posix() for p in files]
    mod_text = (root / "go.mod").read_text("utf-8", errors="replace")
    module = (re.search(r"(?m)^module\s+(\S+)", mod_text) or [None, None])[1]
    mains = sorted({Path(r).parent.as_posix() for r in rels if r.startswith("cmd/") and r.endswith("/main.go")})
    profiles = {}
    for r in rels:
        if r.startswith("configs/") and r.endswith(".json"):
            try:
                doc = json.loads((root / r).read_text("utf-8"))
            except ValueError:
                continue
            if isinstance(doc, dict) and doc.get("profile") in ("local", "single", "distributed"):
                profiles.setdefault(doc["profile"], []).append(r)
    framework = framework_state(root)
    return {"schemaVersion": 2, "project": str(root), "module": module,
            "framework": framework["status"] if framework["state"] == "required" else framework["state"],
            "frameworkVersion": framework["version"],
            "mainPackages": mains, "profiles": profiles,
            "protos": [r for r in rels if r.endswith(".proto") and not r.startswith("third_party/")],
            "deploy": sorted(r for r in rels if r.startswith("deploy/")),
            "files": len(rels), "treeSha256": _sha(json.dumps([_file(p, root) for p in files], sort_keys=True).encode()),
            "limitations": ["Static inventory only; build, tests and deployments are not run"]}


def scaffold_identity(spec: dict[str, Any]) -> dict[str, str]:
    """`grea server generate` keeps its spec input; the project now comes from the framework scaffold.
    Spec: {"game": "<key>", "modulePath": "<go module>"}; the game defaults to the module's last segment."""
    if not isinstance(spec, dict):
        raise ValueError("spec must be an object")
    module = spec.get("modulePath", "example.invalid/game/server")
    game = spec.get("game") or re.sub(r"[^a-z0-9]", "", module.rstrip("/").split("/")[-1].lower()) or "game"
    return {"game": game, "module": module}


_FIELD = re.compile(r"(?:(?<=^)|(?<=[;{}]))\s*(?:(?:optional|required|repeated)\s+)?([.\w<> ,]+?)\s+(\w+)\s*=\s*(\d+)\s*(?:\[(.*?)\])?\s*;", re.M)
_MESSAGE = re.compile(r"\bmessage\s+(\w+)\s*\{")
_SERVICE = re.compile(r"\bservice\s+(\w+)\s*\{")
_RPC = re.compile(r"\brpc\s+(\w+)\s*\(\s*(stream\s+)?([.\w]+)\s*\)\s*returns\s*\(\s*(stream\s+)?([.\w]+)\s*\)")


def _proto_blocks(text: str, pattern: re.Pattern[str]) -> list[tuple[re.Match[str], str]]:
    """Extract balanced proto blocks after removing line comments; bounded parser, not a compiler."""
    text = re.sub(r"(?m)//.*$", "", text)
    found = []
    for match in pattern.finditer(text):
        start = match.end()
        depth = 1
        end = start
        while end < len(text) and depth:
            if text[end] == "{": depth += 1
            elif text[end] == "}": depth -= 1
            end += 1
        if depth == 0: found.append((match, text[start:end - 1]))
    return found


def _proto(path: str | os.PathLike[str]) -> dict[str, Any]:
    text = Path(path).read_text("utf-8")
    text = re.sub(r"(?m)//.*$", "", text)
    package = (re.search(r"(?m)^\s*package\s+([.\w]+)\s*;", text) or [None, ""])[1]
    fields = []
    reserved_numbers: set[int] = set()
    reserved_names: set[str] = set()
    reserved_by_message: dict[str, dict[str, list[Any]]] = {}
    messages = _proto_blocks(text, _MESSAGE)
    for match, body in messages:
        message = match.group(1)
        message_numbers: set[int] = set(); message_names: set[str] = set()
        for field in _FIELD.finditer(body):
            fields.append({"message": message, "type": " ".join(field[1].split()), "name": field[2], "number": int(field[3]), "options": field[4] or ""})
        for statement in re.findall(r"\breserved\s+([^;]+);", body):
            for value in re.findall(r'"([^"\\]*(?:\\.[^"\\]*)*)"', statement):
                reserved_names.add(value); message_names.add(value)
            numeric = re.sub(r'"[^"\\]*(?:\\.[^"\\]*)*"', "", statement)
            for lo, hi in re.findall(r"(\d+)(?:\s+to\s+(\d+|max))?", numeric):
                first = int(lo); last = 536870911 if hi == "max" else int(hi or lo)
                if last - first > 100000: continue
                reserved_numbers.update(range(first, last + 1)); message_numbers.update(range(first, last + 1))
        reserved_by_message[message] = {"numbers": sorted(message_numbers), "names": sorted(message_names)}
    methods = []
    for match, body in _proto_blocks(text, _SERVICE):
        service = match.group(1)
        for rpc in _RPC.finditer(body):
            methods.append({"service": service, "method": rpc[1], "input": rpc[3], "inputStream": bool(rpc[2]), "output": rpc[5], "outputStream": bool(rpc[4])})
    return {"package": package, "fields": sorted(fields, key=lambda f: (f["message"], f["number"])),
            "reservedNumbers": sorted(reserved_numbers), "reservedNames": sorted(reserved_names), "reservedByMessage": reserved_by_message,
            "methods": sorted(methods, key=lambda m: (m["service"], m["method"]))}


def protocol_diff(before: str | os.PathLike[str], after: str | os.PathLike[str]) -> dict[str, Any]:
    a, b = _proto(before), _proto(after)
    af = {(f["message"], f["number"]): f for f in a["fields"]}; bf = {(f["message"], f["number"]): f for f in b["fields"]}
    issues = []
    if a["package"] != b["package"]: issues.append({"severity": "breaking", "kind": "package_changed", "before": a["package"], "after": b["package"]})
    for key, old in af.items():
        new = bf.get(key)
        message_reserved = b["reservedByMessage"].get(old["message"], {"numbers": [], "names": []})
        if new is None and old["number"] not in message_reserved["numbers"] and old["name"] not in message_reserved["names"]:
            issues.append({"severity": "breaking", "kind": "deleted_field_not_reserved", "message": old["message"], "number": old["number"], "name": old["name"]})
        elif new and (new["name"] != old["name"] or new["type"] != old["type"]):
            issues.append({"severity": "breaking", "kind": "field_number_reused_or_changed", "message": old["message"], "number": old["number"], "before": old, "after": new})
    for field in b["fields"]:
        previous_reserved = a["reservedByMessage"].get(field["message"], {"numbers": [], "names": []})
        if field["number"] in previous_reserved["numbers"] or field["name"] in previous_reserved["names"]:
            issues.append({"severity": "breaking", "kind": "reserved_field_number_or_name_reused", "message": field["message"], "number": field["number"], "name": field["name"]})
    for field in b["fields"]:
        current_reserved = b["reservedByMessage"].get(field["message"], {"numbers": [], "names": []})
        if (field["message"], field["number"]) not in af and field["number"] not in current_reserved["numbers"] and field["name"] not in current_reserved["names"]:
            issues.append({"severity": "compatible_addition_review", "kind": "added_field", "message": field["message"], "number": field["number"], "name": field["name"]})
    oldm = {(m["service"], m["method"]): m for m in a["methods"]}; newm = {(m["service"], m["method"]): m for m in b["methods"]}
    for key, old in oldm.items():
        new = newm.get(key)
        if new is None: issues.append({"severity": "breaking", "kind": "removed_rpc_method", "service": key[0], "method": key[1]})
        elif new != old: issues.append({"severity": "breaking", "kind": "rpc_signature_changed", "before": old, "after": new})
    for key in sorted(set(newm) - set(oldm)):
        issues.append({"severity": "compatible_addition_review", "kind": "added_rpc_method", "service": key[0], "method": key[1]})
    return {"schemaVersion": 1, "status": "breaking" if any(x["severity"] == "breaking" for x in issues) else "compatible_or_review", "before": a, "after": b, "issues": issues, "limitations": ["Finite proto parser; use fixed protoc descriptor checks for compiler-grade validation", "Proto imports/options/oneof/map semantics require descriptor validation"]}




def build_diagnostics(project: str | os.PathLike[str], packages: list[str] | None = None) -> dict[str, Any]:
    """Run bounded local Go formatting/test/build with module downloads explicitly disabled."""
    root = Path(project).expanduser().resolve(strict=True)
    if not (root / "go.mod").is_file(): raise ValueError("project has no go.mod")
    scope = packages or ["./..."]
    if any(not isinstance(x, str) or not re.fullmatch(r"(?:\./)?[A-Za-z0-9_./*+-]+", x) or ".." in Path(x).parts for x in scope):
        raise ValueError("invalid package scope")
    import tempfile
    cache = tempfile.TemporaryDirectory(prefix="grea-development-go-build-cache-")
    from .server_module import offline_environment
    env = offline_environment(GOCACHE=cache.name, GOWORK=os.environ.get("GOWORK", ""), GOFLAGS=os.environ.get("GOFLAGS", ""))
    build_output = Path(cache.name) / "artifacts"
    build_output.mkdir()
    results = []
    go_files = sorted(str(p) for p in root.rglob("*.go") if p.is_file() and not p.is_symlink())
    go = executable_or_install("go")
    commands = [[executable_or_install("gofmt", "go"), "-d", *go_files], [go, "test", *scope],
                [go, "build", "-o", str(build_output), *scope]]
    for args in commands:
        try:
            proc = subprocess.run(args, cwd=root, env=env, capture_output=True, text=True, timeout=180)
            results.append({"command": args, "exitCode": proc.returncode, "stdout": proc.stdout[-12000:], "stderr": proc.stderr[-12000:]})
        except (OSError, subprocess.TimeoutExpired) as exc:
            results.append({"command": args, "error": type(exc).__name__, "detail": str(exc)[:500]})
            break
    cache.cleanup()
    ok = len(results) == 3 and all(x.get("exitCode") == 0 for x in results)
    return {"schemaVersion": 1, "status": "passed" if ok else "failed_or_needs_action", "project": str(root), "packages": scope,
            "networkAccess": "disabled", "goToolchain": results, "sourceSha256": _sha(json.dumps(inspect(root), sort_keys=True).encode()),
            "limitations": ["No integration services started", "No protoc generation or Unity Player check"]}




def toolchain_inspect() -> dict[str, Any]:
    """Report fixed tool requirements without installing or downloading anything."""
    private_bin = Path(__file__).resolve().parents[2] / ".private/v03/server-go/toolchain-bin"
    protoc_gen_go = shutil.which("protoc-gen-go") or (str(private_bin / "protoc-gen-go") if (private_bin / "protoc-gen-go").is_file() else "protoc-gen-go")
    protoc_gen_go_grpc = shutil.which("protoc-gen-go-grpc") or (str(private_bin / "protoc-gen-go-grpc") if (private_bin / "protoc-gen-go-grpc").is_file() else "protoc-gen-go-grpc")
    checks = {"go": ["go", "version"], "protoc": ["protoc", "--version"],
              "protoc-gen-go": [protoc_gen_go, "--version"],
              "protoc-gen-go-grpc": [protoc_gen_go_grpc, "--version"],
              "docker": ["docker", "version", "--format", "{{.Client.Version}}"],
              "docker-compose": ["docker", "compose", "version"]}
    found = {}
    for key, command in checks.items():
        binary = command[0] if Path(command[0]).is_file() else shutil.which(command[0])
        if not binary and key in ("go", "protoc", "protoc-gen-go", "protoc-gen-go-grpc"):
            from grea.common import GreaError
            try:
                binary = str(resolve(key, install=False))
            except GreaError:
                pass
        if not binary:
            found[key] = {"status": "needs_action", "reason": "executable_missing"}
            continue
        try:
            result = subprocess.run([binary, *command[1:]], capture_output=True, text=True, timeout=8,
                                    env=go_environment() if key == "go" else None)
            found[key] = {"status": "available" if result.returncode == 0 else "unavailable",
                          "version": (result.stdout or result.stderr).strip()[:400], "exitCode": result.returncode}
        except (OSError, subprocess.TimeoutExpired) as exc:
            found[key] = {"status": "unavailable", "reason": type(exc).__name__}
    expected = {"go": "1.26.12", "protoc": "34.1", "protoc-gen-go": "1.36.12", "protoc-gen-go-grpc": "1.6.2"}
    for key, version in expected.items():
        item = found[key]
        if item["status"] == "available" and version not in item.get("version", ""):
            item["status"] = "needs_action"
            item["reason"] = "version_mismatch"
    return {"schemaVersion": 1, "status": "needs_action" if any(x["status"] != "available" for x in found.values()) else "available",
            "tools": found, "fixedVersions": expected, "downloads": "disabled"}


def prepare_protocol_tools(output: str | os.PathLike[str]) -> dict[str, Any]:
    """Build pinned protoc plugins from already-cached Go modules into the explicit output directory."""
    out = Path(output).expanduser().absolute()
    if out.exists() and out.is_symlink(): raise ValueError("protocol plugin output may not be a symlink")
    out.mkdir(parents=True, exist_ok=True)
    build_temp = tempfile.TemporaryDirectory(prefix="grea-development-proto-tools-")
    build_root = Path(build_temp.name)
    # The pinned build manifest lives in tools/server-go/protocol-tools (go.mod and go.sum).
    pinned = Path(__file__).resolve().parents[3] / "tools" / "server-go" / "protocol-tools"
    mod_path, sum_path = build_root / "go.mod", build_root / "go.sum"
    shutil.copyfile(pinned / "go.mod", mod_path)
    shutil.copyfile(pinned / "go.sum", sum_path)
    # Digests are read before the temporary build directory is removed.
    sources = {"sourceGoModSha256": _sha(mod_path.read_bytes()), "sourceGoSumSha256": _sha(sum_path.read_bytes())}
    cache = tempfile.TemporaryDirectory(prefix="grea-development-proto-cache-")
    env = go_environment(GOTOOLCHAIN="local", GOPROXY="off", GOSUMDB="off", GOCACHE=cache.name)
    built = []
    try:
        for package, filename, mode in (("google.golang.org/protobuf/cmd/protoc-gen-go", "protoc-gen-go", "readonly"),
                                        ("google.golang.org/grpc/cmd/protoc-gen-go-grpc", "protoc-gen-go-grpc", "mod")):
            path = out / filename
            try:
                result = subprocess.run([executable_or_install("go"), "build", f"-mod={mode}", "-o", str(path), package], cwd=build_root,
                                        env=env, capture_output=True, text=True, timeout=180)
            except (OSError, subprocess.TimeoutExpired) as exc:
                return {"status": "needs_action", "tool": filename, "reason": type(exc).__name__, "network": "disabled"}
            if result.returncode:
                return {"status": "needs_action", "tool": filename, "reason": "cached_module_missing_or_build_failed",
                        "diagnostic": (result.stderr or result.stdout)[-3000:], "network": "disabled"}
            version = subprocess.run([str(path), "--version"], capture_output=True, text=True, timeout=10)
            built.append({"path": str(path), "sha256": _sha(path.read_bytes()), "version": (version.stdout or version.stderr).strip()})
    finally:
        cache.cleanup(); build_temp.cleanup()
    return {"schemaVersion": 1, "status": "ready", "tools": built, "network": "disabled", **sources}

