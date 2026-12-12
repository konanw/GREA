"""Find v29 ELF registration pairs backed by metadata tables and an AArch64 call site."""

import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs
from elftools.common.exceptions import ELFError

from grea.host import provider_tools
from grea.recovery.io import new_output, safe, sha, write_json
from .android_inputs import BINARY_LIMIT, METADATA_LIMIT, metadata_tables, pinned_bytes
from .image import Image
from .layout import Layout

_ADRP_X0 = re.compile(rb"(?=[\x00\x20\x40\x60\x80\xa0\xc0\xe0]..[\x90\xb0\xd0\xf0])", re.DOTALL)
_PROVIDER_ADDRESS = re.compile(r"\b(coderegistration|metadataregistration|codereg|metareg)\s*[:=]\s*(?:0x)?([0-9a-f]+)\b", re.I)


def _count_cells(image, count):
    needle = struct.pack("<Q", count)
    for start, end, file_offset, flags in image.segments:
        if flags & 1:
            continue
        stop = file_offset + end - start
        at = image.data.find(needle, file_offset, stop)
        while at != -1:
            address = start + at - file_offset
            if address % 8 == 0 and address not in image.relocations:
                yield address
            at = image.data.find(needle, at + 8, stop) if address % 8 == 0 else image.data.find(needle, at + 1, stop)


def _module_names(raw, tables):
    string_at, size = tables["strings"]
    start, length = tables["images"]
    names = set()
    for at in range(start, start + length, 40):
        index, = struct.unpack_from("<I", raw, at)
        stop = raw.find(b"\0", string_at + index, string_at + size)
        if index >= size or stop == -1:
            raise ValueError("Invalid metadata image name")
        names.add(raw[string_at + index:stop].decode())
    if not names or len(names) * 40 != length:
        raise ValueError("Expected unique metadata module names")
    return names


def _code_candidates(image, names):
    for cell in _count_cells(image, len(names)):
        try:
            _, modules = image.table(cell, 8)
            remaining = set(names)
            for i in range(len(names)):
                module = image.pointer(modules + 8 * i)
                remaining.remove(image.name(image.pointer(module)))
                image.table(module + 8, 8)
        except (ValueError, KeyError):
            continue
        for displacement in (0x68, 0x78):
            if cell > displacement:
                yield cell - displacement


def _metadata_candidates(image, type_count):
    for cell in _count_cells(image, type_count):
        if cell < 0x50:
            continue
        start = cell - 0x50
        try:
            offsets, _ = image.table(cell, 8)
            sizes, _ = image.table(cell + 0x10, 8)
            native_types, _ = image.table(start + 0x30, 8)
            if offsets == sizes == type_count and native_types >= type_count:
                yield start
        except ValueError:
            continue


def _argument_call(image, operations, code, metadata):
    regs = {}
    first = None
    for pc, op, args in operations:
        if op in ("b", "bl") and args.startswith("#"):
            pair = regs.get("x0"), regs.get("x1")
            if pair[0] in code and pair[1] in metadata and "x2" in regs:
                target = int(args[1:], 0)
                image.offset(target, 4, executable=True)
                image.offset(regs["x2"], 4)
                yield pair, dict(initializer=first, call=pc, target=target)
        parts = args.split(", ")
        dest = parts[0]
        if op in ("adr", "adrp") and dest in ("x0", "x1", "x2"):
            if not regs:
                first = pc
            regs[dest] = int(parts[1][1:], 0)
        elif (op == "add" and len(parts) == 3 and dest == parts[1] and dest in regs
              and parts[2].startswith("#")):
            regs[dest] += int(parts[2][1:], 0)
        elif op == "ldr" and dest in regs:
            match = re.fullmatch(r"x[012], \[(x[012])(?:, #(0x[\da-f]+|\d+))?\]", args)
            if not match or match[1] not in regs:
                regs.clear()
                continue
            ptr = regs[match[1]] + int(match[2] or "0", 0)
            if ptr not in image.relocations or image.relocations[ptr] is None:
                regs.clear()
                continue
            regs[dest] = image.pointer(ptr)
        elif op != "nop":
            regs.clear()


def locate_pair(raw, image):
    tables = metadata_tables(raw)
    codes = set(_code_candidates(image, _module_names(raw, tables)))
    metas = set(_metadata_candidates(image, tables["typeDefinitions"][1] // 88))
    pages = {address & -4096 for address in codes}
    found = {}
    if not codes or not metas:
        raise ValueError("Registration table candidates do not match the v29 metadata")
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    for start, end, file_offset, flags in image.segments:
        if not flags & 1:
            continue
        for match in _ADRP_X0.finditer(image.data, file_offset, file_offset + end - start):
            at = match.start()
            pc = start + at - file_offset
            if pc % 4:
                continue
            word, = struct.unpack_from("<I", image.data, at)
            immediate = (word >> 5 & 0x7ffff) << 2 | word >> 29 & 3
            target_page = (pc & -4096) + ((immediate ^ 0x100000) - 0x100000) * 4096
            if target_page not in pages:
                continue
            left, right = max(start, pc - 24), min(end, pc + 32)
            offset = file_offset + left - start
            # Begin at each aligned instruction before ADRP so undecodable padding
            # or an earlier function does not hide a complete initializer.
            for begin in range(0, pc - left + 1, 4):
                ops = decoder.disasm_lite(image.data[offset + begin:offset + right - left], left + begin)
                try:
                    decoded = ((a, op, args) for a, _, op, args in ops)
                    for pair, evidence in _argument_call(image, decoded, codes, metas):
                        found.setdefault(pair, evidence)
                except (ValueError, IndexError):
                    continue
    if len(found) != 1:
        raise ValueError(f"Expected one proven ARM64 registration pair; found {len(found)}")
    (code, metadata), evidence = found.popitem()
    layout = Layout(raw, image, code, metadata)
    for method in layout.methods:
        address = layout.method_address(method)
        if address:
            image.offset(address, 4, executable=True)
    return code, metadata, evidence


def _cross_check(tool_id, binary, metadata, out, version, pair):
    command = provider_tools.argv(tool_id)
    env = dict(provider_tools.environment(tool_id), NO_COLOR="1")
    root = out / tool_id
    root.mkdir()
    env.update(DOTNET_BUNDLE_EXTRACT_BASE_DIR=str(root / "runtime"), DOTNET_CLI_HOME=str(root))
    if tool_id == "il2cppdumper":
        # The provider is cached and shared. Disable its console prompt in a copy.
        installed = Path(command[-1])
        local = root / "provider"
        shutil.copytree(installed.parent, local)
        config = local / "config.json"
        settings = json.loads(config.read_bytes())
        config.write_text(json.dumps(dict(settings, RequireAnyKey=False)), encoding="utf-8", newline="\n")
        dest = root / "dump"
        dest.mkdir()
        command = [*command[:-1], str(local / installed.name), str(binary), str(metadata), str(dest)]
        artifact = dest / "script.json"
    else:
        dest = root / "il"
        command += ["--force-binary-path", str(binary), "--force-metadata-path", str(metadata),
                    "--force-unity-version", version, "--output-as", "dll_il_recovery", "--output-to", str(dest)]
        artifact = dest
    log = root / "provider.log"
    with log.open("w", encoding="utf-8", newline="\n") as stream:
        try:
            code = subprocess.run(command, cwd=root, stdout=stream, stderr=subprocess.STDOUT,
                                  stdin=subprocess.DEVNULL, env=env, timeout=600).returncode
        except subprocess.TimeoutExpired:
            stream.write("\nProvider exceeded 600 seconds.\n")
            code = None
    addresses = {"code": set(), "metadata": set()}
    for kind, value in _PROVIDER_ADDRESS.findall(log.read_text(encoding="utf-8", errors="replace")):
        number = int(value, 16)
        if number:
            addresses["code" if kind.lower().startswith("code") else "metadata"].add(number)
    emitted = artifact.is_file() if tool_id == "il2cppdumper" else any(artifact.glob("*.dll"))
    matched = (code == 0 and emitted
               and addresses == {"code": {pair[0]}, "metadata": {pair[1]}})
    return dict(tool=tool_id, version=provider_tools.catalog()[tool_id]["version"],
                log=log.relative_to(out).as_posix(), logSha256=sha(log.read_bytes()),
                exitCode=code, matched=matched,
                codeRegistration=sorted(addresses["code"]), metadataRegistration=sorted(addresses["metadata"]))


def locate(binary, expected_binary, metadata, expected_metadata, output, *, providers=(), unity_version=None):
    binary, metadata = safe(binary), safe(metadata)
    if len(providers) != len(set(providers)) or set(providers) - {"il2cppdumper", "cpp2il"}:
        raise ValueError("Expected unique IL2CPP cross-check providers")
    if "cpp2il" in providers and not unity_version:
        raise ValueError("Explicit --unity-version is required by Cpp2IL")
    binary_data = pinned_bytes(binary, expected_binary, BINARY_LIMIT)
    raw = pinned_bytes(metadata, expected_metadata, METADATA_LIMIT)
    try:
        code, meta, evidence = locate_pair(raw, Image(binary_data))
    except (ELFError, struct.error, OverflowError) as exc:
        raise ValueError(f"Invalid ELF or registration tables: {exc}") from exc
    out = new_output(output, [binary, metadata])
    cross_checks = [_cross_check(tool, binary, metadata, out, unity_version, (code, meta)) for tool in providers]
    result = dict(schemaVersion=1, status="located", codeRegistration=code, metadataRegistration=meta,
                  binarySha256=expected_binary, metadataSha256=expected_metadata,
                  staticEvidence=evidence, providers=cross_checks)
    if not all(item["matched"] for item in cross_checks):
        result["status"] = "provider_disagreement"
    else:
        request = dict(schemaVersion=1,
                       binary=dict(path=Path(os.path.relpath(binary, out)).as_posix(), sha256=expected_binary),
                       metadata=dict(path=Path(os.path.relpath(metadata, out)).as_posix(), sha256=expected_metadata),
                       codeRegistration=code, metadataRegistration=meta)
        data = (json.dumps(request, indent=2) + "\n").encode()
        (out / "request.json").write_bytes(data)
        result.update(request="request.json", requestSha256=sha(data))
    write_json(out / "registration.json", result)
    return result
