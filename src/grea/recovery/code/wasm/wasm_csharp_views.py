"""Keep selected functions from the locked wasm2usharp 0.2.3 whole-module C# output."""
import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path
from threading import Event, Timer

from grea.host.provider_tools import executable_or_install
from grea.recovery.code.wasm.wasm_code_sources import _scan_wasm

VERSION = "0.2.3"
HEADER = re.compile(rb"(?:public )?(void|int|long|float|double) ([A-Za-z_]\w*)\(([^)]*)\) \{\r?\n")
NONCODE = re.compile(rb'''"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|//[^\n]*''')
CS_TYPES = {127: b"int", 126: b"long", 125: b"float", 124: b"double"}
PREFIXES = (b"int ", b"void ", b"long ", b"float ", b"double ", b"public ")
CHUNK = 128 * 1024


def verify_header(match, body):
    abi = body["typeSignature"]
    params = [part.split()[0] for part in match[3].split(b",") if part]
    result = [] if match[1] == b"void" else [match[1]]
    if (params != [CS_TYPES.get(t) for t in abi["params"]]
            or result != [CS_TYPES.get(t) for t in abi["results"]]):
        raise ValueError(f"wasm2usharp signature differs at original function {body['functionIndex']}")


def selected_digest(views):
    """Digest of the kept function texts, the part that repeats across runs."""
    rows = {str(index): views[index]["sha256"] for index in sorted(views)}
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def extract(stream, originals, selected, destination):
    # 0.2.3 emits defined functions in binary order, followed by its own helpers.
    # Imports have no generated body. Export or debug names may have been renamed.
    # Its module-level fields for imported modules come out in a different order on
    # each run, so a digest of the whole output is not repeatable and is not kept.
    first = stream.readline(CHUNK)
    if first.rstrip(b"\r\n") != f"// Converted from WebAssembly with wasm2usharp {VERSION}".encode():
        raise ValueError("Unexpected wasm2usharp C# format")
    size = len(first)
    ordinal = depth = 0
    views = {}
    output = None
    try:
        while ordinal < len(originals) or output:
            line = stream.readline(CHUNK)
            if not line:
                raise ValueError("Incomplete wasm2usharp source or function")
            size += len(line)
            if not line.endswith(b"\n"):
                if output or line.startswith(PREFIXES):
                    raise ValueError("Oversized wasm2usharp method line")
                # A module data or element array may span megabytes on one line.
                while line and not line.endswith(b"\n"):
                    line = stream.readline(CHUNK)
                    size += len(line)
                continue
            if output is None:
                if not line.startswith(PREFIXES):
                    continue
                match = HEADER.fullmatch(line)
                if match is None:
                    continue
                original = originals[ordinal]
                verify_header(match, original)
                ordinal += 1
                index = original["functionIndex"]
                if index not in selected:
                    continue
                file = destination / f"{index}.wasm.cs.txt"
                selected_hash = hashlib.sha256()
                output = file.open("xb")
                views[index] = dict(name=match[2].decode("ascii"), file=file.name)
            code = NONCODE.sub(b"", line)
            if b"/*" in code:
                raise ValueError("Unexpected multiline comment in wasm2usharp method")
            depth += code.count(b"{") - code.count(b"}")
            output.write(line)
            selected_hash.update(line)
            if depth == 0:
                output.close()
                output = None
                views[index]["sha256"] = selected_hash.hexdigest()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            size += len(chunk)
    finally:
        if output is not None:
            output.close()
    if views.keys() != selected.keys():
        raise ValueError("Missing selected wasm2usharp function")
    return views, dict(bytes=size, selectedSha256=selected_digest(views))


def convert(raw, selected, destination):
    tool = Path(executable_or_install("wasm2usharp"))
    version = subprocess.check_output([tool, "--version"], timeout=10).decode().strip()
    if version != f"wasm2usharp {VERSION}":
        raise ValueError(f"Unsupported wasm2usharp version {version}")
    originals, _, _ = _scan_wasm(raw)
    with (tempfile.TemporaryDirectory(dir=destination) as stage,
          tempfile.TemporaryFile() as source, tempfile.TemporaryFile() as errors):
        source.write(raw)
        source.seek(0)
        with subprocess.Popen([tool, "--test", "-"], stdin=source, stdout=subprocess.PIPE, stderr=errors) as proc:
            expired = Event()

            def expire():
                expired.set()
                proc.kill()

            timer = Timer(600, expire)
            timer.start()
            try:
                with proc.stdout as stream:
                    views, output = extract(stream, originals, selected, Path(stage))
                if proc.wait():
                    raise ValueError("wasm2usharp conversion failed")
            except Exception as failure:
                proc.kill()
                proc.wait()
                errors.seek(0)
                reason = "conversion timed out" if expired.is_set() else errors.read(2048).decode(errors="replace").strip()
                raise ValueError(f"wasm2usharp: {reason or failure}") from failure
            finally:
                timer.cancel()
                timer.join()
        for view in views.values():
            name = view["file"]
            (Path(stage) / name).replace(destination / name)
    tool_sha = hashlib.sha256(tool.read_bytes()).hexdigest()
    return views, dict(version=version, binarySha256=tool_sha, output=output,
                       definedFunctionsChecked=len(originals), selectedFunctions=len(views),
                       methodIdentity="module SHA-256, original function index and native body SHA-256")
