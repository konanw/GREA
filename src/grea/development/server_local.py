"""Build one existing Go desktop companion for the current host."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from grea.host.provider_tools import executable_or_install
from grea.kernel.io import inside, safe, sha, write_json
from .payload import promote


GO_INPUTS = ("GoFiles", "CgoFiles", "CFiles", "CXXFiles", "MFiles", "HFiles",
             "FFiles", "SFiles", "SwigFiles", "SwigCXXFiles", "SysoFiles", "EmbedFiles")
SPACE = re.compile(r"\s*")


def file_identity(path, root):
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return dict(path=path.relative_to(root).as_posix(), bytes=path.stat().st_size, sha256=digest)


def local_inputs(raw, root):
    """Source files of the main module, plus the GREA server framework copy when go.mod replaces the
    framework with it (the copy is checked against its lock before building). Any other local
    replacement is mutable input and is refused."""
    from .server_framework import COPY, MODULE
    decoder = json.JSONDecoder()
    offset = 0
    files = {"go.mod"}
    if (root/"go.sum").is_file():
        files.add("go.sum")
    framework = (root/COPY).resolve()
    while (offset := SPACE.match(raw, offset).end()) < len(raw):
        package, offset = decoder.raw_decode(raw, offset)
        module = package.get("Module") or {}
        replacement = module.get("Replace")
        locked_copy = (replacement and module.get("Path") == MODULE and not replacement.get("Version")
                       and Path(replacement.get("Dir", "")).resolve() == framework)
        if replacement and not replacement.get("Version") and not locked_copy:
            raise ValueError("Build input has a mutable local module replacement: " + module["Path"])
        if module.get("Main") or locked_copy:
            directory = Path(package["Dir"]).relative_to(root)
            for field in GO_INPUTS:
                files.update((directory/name).as_posix() for name in package.get(field) or [])
    return [file_identity(inside(root, name), root) for name in sorted(files)]


NOTICES = "THIRD_PARTY_NOTICES.txt"
LICENSE_FILE = re.compile(r"(?i)^(?:licen[cs]e|copying|notice|patents)(?:[._-][^/]*)?$")
GRANT_FILE = re.compile(r"(?i)^(?:licen[cs]e|copying)")  # NOTICE or PATENTS alone is not a license
LICENSE_MARKERS =(("Mozilla Public License", "MPL-2.0"), ("Apache License", "Apache-2.0"),
                   ("GNU LESSER GENERAL PUBLIC", "LGPL"), ("GNU GENERAL PUBLIC", "GPL"),
                   ("Neither the name", "BSD-3-Clause"), ("names of its contributors", "BSD-3-Clause"),
                   ("name of the copyright holder", "BSD-3-Clause"), ("Redistribution and use", "BSD-2-Clause"),
                   ("Permission is hereby granted", "MIT"), ("ISC License", "ISC"))


def detected_license(text):
    """A hint for the receipt only; the notice file carries the full license texts."""
    flat = " ".join(text.split())
    return next((name for marker, name in LICENSE_MARKERS if marker in flat), "unknown")


def linked_modules(run, binary):
    """Non-main modules linked into the binary, with the directory their license files come from."""
    paths = []
    for line in run("version", "-m", str(binary), timeout=30).splitlines():
        fields = line.strip().split("\t")
        if fields[0] == "dep" and len(fields) >= 2:
            paths.append(fields[1])
    if not paths:
        return []
    decoder, raw, offset, modules = json.JSONDecoder(), run("list", "-mod=readonly", "-m", "-json", *paths, timeout=60), 0, []
    while (offset := SPACE.match(raw, offset).end()) < len(raw):
        module, offset = decoder.raw_decode(raw, offset)
        replacement = module.get("Replace") or {}
        version = replacement.get("Version") or ("local copy" if replacement else module.get("Version", ""))
        modules.append(dict(module=module["Path"], version=version, dir=replacement.get("Dir") or module.get("Dir")))
    return modules


def write_notices(run, binary, staged):
    """THIRD_PARTY_NOTICES.txt next to the binary: the Go runtime and every linked module, each with
    its license files verbatim. A module without a license file stops the build (fail closed)."""
    goroot = Path(run("env", "GOROOT", timeout=10).strip())
    # Some packagers (Homebrew) keep the Go LICENSE one level above GOROOT, instead of inside it.
    runtime_dirs = [goroot] + ([goroot.parent] if not (goroot/"LICENSE").is_file() else [])
    entries = [dict(module="Go standard library and runtime", version=run("env", "GOVERSION", timeout=10).strip(),
                    dirs=runtime_dirs)] + [dict(m, dirs=[Path(m["dir"] or "")]) for m in linked_modules(run, binary)]
    sections, modules, missing = [], [], []
    for entry in entries:
        files = sorted({p.name: p for d in entry["dirs"] if d.is_dir() for p in d.iterdir()
                        if p.is_file() and LICENSE_FILE.match(p.name)}.values())
        texts = [(p.name, p.read_text(encoding="utf-8", errors="replace").strip()) for p in files]
        grants = [text for name, text in texts if GRANT_FILE.match(name)]
        if not grants:
            missing.append(entry["module"])
            continue
        kind = detected_license(grants[0])
        modules.append(dict(module=entry["module"], version=entry["version"], license=kind, files=[n for n, _ in texts]))
        body = "\n\n".join(f"---- {name} ----\n{text}" for name, text in texts)
        sections.append(f"{'=' * 72}\n{entry['module']} {entry['version']}\n{'=' * 72}\n{body}\n")
    if missing:
        raise ValueError("No license file found for linked modules: " + ", ".join(missing[:10]))
    header = (f"Third-party notices for {binary.name}\n\n"
              "Generated by GREA build-local from the modules linked into this binary (go version -m).\n"
              "The game's own code is licensed by its project and is not listed here.\n"
              "Keep this file next to the binary wherever the binary is distributed.\n\n")
    (staged/NOTICES).write_text(header + "\n".join(sections), encoding="utf-8", newline="\n")
    return dict(file=file_identity(staged/NOTICES, staged), modules=modules)


TARGETS = ("darwin/arm64", "darwin/amd64", "windows/amd64", "windows/arm64", "linux/amd64", "linux/arm64")


def copy_bundle(root, bundle, dest):
    """Copy a local-profile bundle with symbolic links resolved. A link may only point inside the project, so
    the payload works on every platform (Windows players have no symlinks) and carries nothing from outside."""
    if Path(bundle).is_absolute():
        bundle = os.path.relpath(Path(bundle).resolve(), root)
    source = inside(root, str(bundle))
    if not source.is_dir() or not (source/"server.json").is_file():
        raise ValueError("Expected --bundle to be a project directory with the local profile's server.json")
    if json.loads((source/"server.json").read_text(encoding="utf-8")).get("profile") != "local":
        raise ValueError("The bundle's server.json must use the local profile")
    files = []

    def walk(folder, rel):
        for entry in sorted(folder.iterdir(), key=lambda p: p.name):
            resolved = entry.resolve()
            if not resolved.is_relative_to(root):
                raise ValueError(f"Bundle link leaves the project: {(rel/entry.name).as_posix()}")
            if entry.name.startswith("."):
                continue
            if resolved.is_dir():
                walk(resolved, rel/entry.name)
            elif resolved.is_file():
                (dest/rel).mkdir(parents=True, exist_ok=True)
                shutil.copyfile(resolved, dest/rel/entry.name)
                files.append(file_identity(dest/rel/entry.name, dest.parent))
    walk(source, Path())
    return files


def build(project, package, output, platform=None, bundle=None):
    """Build one main package. With platform ("<os>/<arch>") it cross-compiles; with bundle it also copies the
    local-profile payload beside the binary (local-bundle)."""
    root, target = safe(project), safe(output)
    if platform is not None and platform not in TARGETS:
        raise ValueError("Expected --target to be one of " + ", ".join(TARGETS))
    if not (root/"go.mod").is_file():
        raise ValueError("Expected a Go module at --project")
    if not re.fullmatch(r"\.|\./[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)*", package):
        raise ValueError("Expected a single local main package")
    if target.exists() or target.is_relative_to(root) or root.is_relative_to(target):
        raise ValueError("Expected a new output directory outside the project")
    go = executable_or_install("go")
    env = dict(os.environ, GOENV="off", GOFLAGS="", GOWORK="off", GOTOOLCHAIN="local",
               GOPROXY="off", GOSUMDB="off", GONOPROXY="none", GOVCS="*:off", CGO_ENABLED="0")
    for name in ("GOOS", "GOARCH"):
        env.pop(name, None)
    if platform:
        env["GOOS"], env["GOARCH"] = platform.split("/")

    def run(*args, timeout=180):
        try:
            result = subprocess.run([go, *args], cwd=root, env=env, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired as error:
            raise ValueError(f"Go {args[0]} exceeded its {timeout}s limit") from error
        if result.returncode:
            raise ValueError(f"Go {args[0]} failed: {result.stderr.strip()[-4000:]}")
        return result.stdout

    from .server_framework import LOCK, check as framework_check
    if (root/LOCK).is_file():
        lock_state = framework_check(root)
        if lock_state["status"] != "ok":
            raise ValueError("The GREA server framework copy differs from its lock: " +
                             ", ".join((lock_state["modified"] + lock_state["missing"] + lock_state["extra"])[:5]))
    os_name, architecture = run("env", "GOOS", "GOARCH", timeout=10).split()
    toolchain = run("version", timeout=10).strip()
    if run("list", "-mod=readonly", "-f", "{{.Name}}", package).strip() != "main":
        raise ValueError("Selected package must be executable (package main)")
    list_args = ("list", "-mod=readonly", "-deps", "-json", package)
    inputs = local_inputs(run(*list_args), root)
    filename = (Path(package).name or root.name) + (".exe" if os_name == "windows" else "")
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".grea-local-go-", dir=target.parent) as temp:
        staged = Path(temp)/"output"
        staged.mkdir()
        run("build", "-mod=readonly", "-trimpath", "-buildvcs=false", "-o", str(staged/filename), package)
        if local_inputs(run(*list_args), root) != inputs:
            raise ValueError("Go build inputs changed")
        notices = write_notices(run, staged/filename, staged)
        payload = copy_bundle(root, bundle, staged/"bundle") if bundle else None
        receipt = dict(schemaVersion=1, status="built_candidate", platform=os_name, architecture=architecture,
                       package=package, toolchain=toolchain, binary=file_identity(staged/filename, staged),
                       notices=notices,
                       sourceFiles=inputs, sourceSha256=sha(json.dumps(inputs, sort_keys=True).encode()),
                       networkAccess="disabled", integration="not_run")
        if payload is not None:
            receipt.update(bundle=dict(source=bundle, files=payload,
                                       sha256=sha(json.dumps(payload, sort_keys=True).encode())))
        write_json(staged/"build.json", receipt)
        promote(staged, target)
    return dict(receipt, output=str(target), report=str(target/"build.json"))
