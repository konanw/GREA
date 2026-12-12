"""Exercise public pipeline stages with a locally constructed metadata and ELF pair."""

import gzip
from io import BytesIO
import json
import os
import struct
from zipfile import ZipFile

import pytest

from grea.commands.interface import route
from grea.recovery.code.arm64.android_inputs import METADATA_MEMBER, TABLES, extract, normalize
from grea.recovery.code.arm64.android_registration import locate
from grea.recovery.code.arm64.behavior import verify
from grea.recovery.code.arm64.corpus import recover
from grea.recovery.code.arm64.publication import publish
from grea.recovery.io import sha


def metadata_fixture():
    raw = bytearray(256)
    struct.pack_into("<II", raw, 0, 0xFAB11BAF, 29)
    strings = b"\0Counter\0value\0Add\0Identity\0delta\0Example.dll\0Example\0"

    def name(text):
        return strings.index(text.encode() + b"\0")

    def table(index, data):
        struct.pack_into("<II", raw, 8 + index * 8, len(raw), len(data))
        raw.extend(data)

    table(2, strings)
    table(5, b"".join(struct.pack("<IiiiiI4H", name(method), 0, kind, kind, -1, 0x06000001 + kind,
                                 flags, 0, 0, 1)
                      for method, kind, flags in (("Add", 0, 0), ("Identity", 1, 16))))
    table(10, b"".join(struct.pack("<IIi", name("delta"), 0x08000001 + kind, kind) for kind in range(2)))
    table(11, struct.pack("<IiI", name("value"), 0, 0x04000001))
    table(19, struct.pack("<IIiiiiiIiiiiiiiiHHHHHHHHII", name("Counter"), 0, 0, -1, -1, -1, -1, 0,
                          0, 0, -1, -1, -1, -1, -1, -1, 2, 0, 1, 0, 0, 0, 0, 0, 0, 0x02000001))
    table(20, struct.pack("<10I", name("Example.dll"), 0, 0, 1, 0, 0, 0, 0, 0, 0))
    table(21, struct.pack("<16I", 0, 0x20000001, 0, 0, name("Example"), *[0] * 11))
    return bytes(raw)


def elf_fixture(*, registered=True):
    raw = bytearray(0x3000)
    struct.pack_into("<16sHHIQQQIHHHHHH", raw, 0, b"\x7fELF\x02\x01\x01", 3, 183, 1, 0, 64, 0x2c00,
                     0, 64, 56, 2, 64, 4, 3)
    for i, (flags, offset, address) in enumerate(((5, 0x1000, 0x4000), (6, 0x2000, 0x6000))):
        struct.pack_into("<II6Q", raw, 64 + 56 * i, 1, flags, offset, address, address, 0x1000, 0x1000, 0x1000)
    # ADRP/Xn + ADD/Xn materializes each registration and the options address.
    struct.pack_into("<7I", raw, 0x1000, 0xd0000000, 0xd0000001, 0xd0000002,
                     0x91040000 if registered else 0x91042000, 0x91080021, 0x910c0042, 0x1400000a)
    struct.pack_into("<I", raw, 0x1040, 0xd65f03c0)
    # int Add(int delta): value += delta; return value.
    struct.pack_into("<5I", raw, 0x1100, 0xb9401002, 0x0b010042, 0xb9001002, 0x2a0203e0, 0xd65f03c0)
    # float Identity(float value) returns the original S0 bits.
    struct.pack_into("<I", raw, 0x1120, 0xd65f03c0)
    slots = {0x2168: (1, 0x6300), 0x2230: (2, 0x6340), 0x2250: (1, 0x6350), 0x2260: (1, 0x6360),
             0x2300: (0x6320,), 0x2320: (0x6400, 2, 0x6380), 0x2340: (0x6410, 0x6420), 0x2350: (0x6370,),
             0x2360: (0x6430,), 0x2370: (16,), 0x2380: (0x4100, 0x4120)}
    for offset, values in slots.items():
        struct.pack_into(f"<{len(values)}Q", raw, offset, *values)
    raw[0x2400:0x240c] = b"Example.dll\0"
    struct.pack_into("<QI", raw, 0x2410, 0, 8 << 16)
    struct.pack_into("<QI", raw, 0x2420, 0, 12 << 16)
    struct.pack_into("<I", raw, 0x2430, 32)

    cie = bytes.fromhex("00000000017a5200017c1e011b0c1f00")
    frame = struct.pack("<I", len(cie)) + cie
    entries = []
    for address, length in ((0x4100, 20), (0x4120, 4)):
        fde = 0x6700 + len(frame)
        entries.append(struct.pack("<ii", address - 0x6800, fde - 0x6800))
        frame += struct.pack("<IIiIB", 13, len(frame) + 4, address - fde - 8, length, 0)
    header = struct.pack("<4siI", bytes.fromhex("011b033b"), 0, len(entries)) + b"".join(entries)
    names = b"\0.eh_frame\0.eh_frame_hdr\0.shstrtab\0"
    for i, (name, kind, offset, address, data) in enumerate((
            (b".eh_frame", 1, 0x2700, 0x6700, frame), (b".eh_frame_hdr", 1, 0x2800, 0x6800, header),
            (b".shstrtab", 3, 0x2a00, 0, names)), start=1):
        raw[offset:offset + len(data)] = data
        struct.pack_into("<II4QII2Q", raw, 0x2c00 + i * 64, names.index(name + b"\0"), kind,
                         0, address, offset, len(data), 0, 0, 1, 0)
    return bytes(raw)


def archive(entries):
    buffer = BytesIO()
    with ZipFile(buffer, "w") as stream:
        for name, data in entries:
            stream.writestr(name, data)
    return buffer.getvalue()


@pytest.mark.parametrize("kind", ["apk", "aab", "xapk"])
def test_extract_unique_requested_abi(tmp_path, kind):
    binary = "lib/arm64-v8a/libil2cpp.so"
    entries = [(binary, b"arm64"), ("lib/x86/libil2cpp.so", b"x86"), (METADATA_MEMBER, b"metadata")]
    if kind == "aab":
        entries = [(f"base/{name}", data) for name, data in entries]
    if kind == "xapk":
        entries = [("config.arm64.apk", archive(entries[:1])), ("base.apk", archive(entries[1:]))]
    source = tmp_path / f"source.{kind}"
    source.write_bytes(archive(entries))
    out = tmp_path / "extract"
    digest = sha(source.read_bytes())
    receipt = extract(source, digest, "arm64-v8a", out)
    assert receipt["sha256"] == digest
    assert receipt["payloads"][0]["split"] == ("config.arm64.apk" if kind == "xapk" else None)
    assert (out / "libil2cpp.so").read_bytes() == b"arm64"
    assert receipt["payloads"][1]["sha256"] == sha(b"metadata")
    with pytest.raises(ValueError, match="package SHA-256 mismatch"):
        extract(source, "0" * 64, "arm64-v8a", tmp_path / "wrong")


def test_extract_refuses_multiple_matches(tmp_path):
    member = "lib/arm64-v8a/libil2cpp.so"
    source = tmp_path / "source.aab"
    source.write_bytes(archive([("base/" + member, b"1"), ("other/" + member, b"2")]))
    with pytest.raises(ValueError, match="found 2"):
        extract(source, sha(source.read_bytes()), "arm64-v8a", tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_normalize_validates_v29_and_declines_unknown_versions(tmp_path):
    raw = metadata_fixture()
    source = tmp_path / "global-metadata.dat"
    source.write_bytes(raw)
    assert normalize(source, sha(raw), tmp_path / "standard")["sha256"] == sha(raw)
    old = raw[:4] + struct.pack("<I", 28) + raw[8:]
    source.write_bytes(old)
    with pytest.raises(ValueError, match="standard version 28"):
        normalize(source, sha(old), tmp_path / "old")


def test_normalize_reorders_and_decodes_a_pinned_directory_trailer(tmp_path):
    expected = bytearray(metadata_fixture())
    cursor = 256
    for i in range(len(TABLES)):
        _, size = struct.unpack_from("<II", expected, 8 + i * 8)
        struct.pack_into("<I", expected, 8 + i * 8, cursor)
        cursor += size
    trailer = bytes.fromhex(
        "7416a7baba3658b175a56d8de3ee07f95632c9d39ffe9ecc8b973795bb7a476491cb33f15216c20a"
        "321e6a20a6e5d6ee94a74dca4ee8f3deb4f69425785565d0247f2812059ff3986d44500d29ff507c"
        "8c630db6607eeab855d90d9805862758aa7c4f4bee25e7dffaed76f4e5a7e18268226ec0b1f834a9"
        "69e9db3e438fb5d14ae0bf52485bf2f2f40c82c4283a47ec41aa3b6ffb495422b017a1b999e018bd"
        "5fbc2c4ae6f70d51f129941dfe5a2bf727cf023f874c017d8f7f4506754924d8d741459b9aa95a76"
        "8a3234818673b466ab3a7bb681d896a192ddb2762f94a6d0b88d9ed21b1390e4d53877d784f45c43"
        "c6e15be39c1f6a42c80af55ec4401e972bcafa35"
    )
    wrapped = bytearray(len(expected))
    wrapped[:4] = b"TEST"
    struct.pack_into("<QI4I", wrapped, 8, len(wrapped), len(trailer), 1, 2, 3, 4)
    wrapped[256:] = expected[256:]
    names_start, names_size = struct.unpack_from("<II", expected, 24)
    for i in range(names_start, names_start + names_size):
        if wrapped[i]:
            wrapped[i] ^= 0xa5
    wrapped.extend(trailer)
    recipe = dict(schemaVersion=1, magicHex=b"TEST".hex(), trailerOffsetAt=8, trailerSizeAt=16, keyAt=20,
                  tables={name: [8 * i, 8 * i + 4, 1] for i, name in enumerate(TABLES)},
                  reversedLiteralRows=False, xorByteAt=4, preservedNameByteAt=0)
    source, profile, binary = (tmp_path / name for name in ("wrapped.dat", "recipe.json", "binary.so"))
    source.write_bytes(wrapped)
    profile.write_text(json.dumps(recipe))
    binary.write_bytes(struct.pack("<IB", 0, 0xa5))
    pins = dict(recipe=profile, expected_recipe=sha(profile.read_bytes()), binary=binary,
                expected_binary=sha(binary.read_bytes()))
    normal = tmp_path / "normalized"
    normalize(source, sha(wrapped), normal, **pins)
    assert (normal / "metadata-v29.dat").read_bytes() == expected
    with pytest.raises(ValueError, match="Input SHA-256 mismatch"):
        normalize(source, sha(wrapped), tmp_path / "invalid", **(pins | {"expected_recipe": "0" * 64}))


def make_run(tmp_path, binary_data=None):
    binary, metadata = tmp_path / "libil2cpp.so", tmp_path / "metadata.dat"
    binary.write_bytes(elf_fixture() if binary_data is None else binary_data)
    metadata.write_bytes(metadata_fixture())
    result = locate(binary, sha(binary.read_bytes()), metadata, sha(metadata.read_bytes()), tmp_path / "registration")
    assert (result["codeRegistration"], result["metadataRegistration"]) == (0x6100, 0x6200)
    request = tmp_path / "registration/request.json"
    return request, result["requestSha256"]


def test_locate_convert_and_publish_exact_bytes(tmp_path, capsys):
    request, pin = make_run(tmp_path)
    run_a, run_b = tmp_path / "a", tmp_path / "b"
    assert route(["code", "recover-arm64-methods", "--manifest", str(request), "--expected-manifest", pin,
                  "--output", str(run_a)]) == 0
    assert json.loads(capsys.readouterr().out)["result"]["generatedMethods"] == 2
    assert recover(request, pin, run_b)["generatedMethods"] == 2
    output = tmp_path / "publish"
    result = publish(run_a, output, compare=run_b)
    assert result["reproducibility"]["matchingFiles"] == 4
    globals_ledger = output / "global-addresses.jsonl"
    assert sha(globals_ledger.read_bytes()) == json.loads((output / "generated.json").read_bytes())["globalAddresses"]["sha256"]
    assert gzip.decompress((output / "methods.jsonl.gz").read_bytes()) == (run_a / "methods.jsonl").read_bytes()
    assert (output / "Sources/Example.cs").read_bytes() == next((run_a / "Sources/Example").glob("*.cs")).read_bytes()
    (run_b / "unexpected").write_text("different")
    refused = tmp_path / "refused"
    assert publish(run_a, refused, compare=run_b)["status"] == "different"
    assert not (refused / "generated.json").exists()
    (run_b / "methods.jsonl").write_text("tampered")
    with pytest.raises(ValueError, match="Method ledger differs"):
        publish(run_b, tmp_path / "bad")


def test_public_blocker_scan_preserves_strict_recovery(tmp_path, capsys):
    binary = bytearray(elf_fixture())
    # The first body has two independent unsupported instructions before RET.
    struct.pack_into("<5I", binary, 0x1100, 0x1a000000, 0x5a000000, 0xd503201f, 0xd503201f, 0xd65f03c0)
    request, pin = make_run(tmp_path, binary)
    primary, continued = tmp_path / "primary", tmp_path / "continued"
    recover(request, pin, primary)
    assert route(["code", "recover-arm64-methods", "--manifest", str(request), "--expected-manifest", pin,
                  "--diagnose-all-blockers", "--output", str(continued)]) == 1
    assert json.loads(capsys.readouterr().out)["result"]["generatedMethods"] == 1
    first, deep = (json.loads((run / "recovery.json").read_bytes()) for run in (primary, continued))
    assert first["totals"] == deep["totals"]
    assert first["sourceTreeSha256"] == deep["sourceTreeSha256"]
    assert first["globalAddresses"] == deep["globalAddresses"]
    assert deep["blockerScanVersion"] == 1
    base_row, deep_row = (json.loads((run / "methods.jsonl").read_text().splitlines()[0])
                          for run in (primary, continued))
    assert base_row["firstBlocker"] == deep_row["firstBlocker"]
    assert [site["reasonCode"] for site in deep_row["continuedBlockers"]] == ["instruction.sbc"]


def test_table_identity_without_initializer_is_insufficient(tmp_path):
    binary, metadata = tmp_path / "libil2cpp.so", tmp_path / "metadata.dat"
    binary.write_bytes(elf_fixture(registered=False))
    metadata.write_bytes(metadata_fixture())
    with pytest.raises(ValueError, match="found 0"):
        locate(binary, sha(binary.read_bytes()), metadata, sha(metadata.read_bytes()), tmp_path / "registration")


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_native_and_managed_match_float_bits_and_continuous_field_writeback(tmp_path):
    request, pin = make_run(tmp_path)
    run = tmp_path / "run"
    recover(request, pin, run)
    suite = dict(schemaVersion=1, sequences=[
        dict(objects={"counter": dict(typeIndex=0, fields={"0": "7fffffff"})},
             steps=[dict(method=0, receiver="counter", args=["1"]),
                    dict(method=0, receiver="counter", args=["ffffffff"]),
                    dict(method=1, args=["80000000"]),
                    dict(method=1, args=["7fc12345"])])])
    spec = tmp_path / "suite.json"
    spec.write_text(json.dumps(suite))
    out = tmp_path / "test"
    result = verify(request, pin, run, out, suite=spec, expected_suite=sha(spec.read_bytes()))
    assert result["status"] == "matched", result
    assert result["nativeTraceSha256"] == result["managedTraceSha256"]
    trace = list(map(json.loads, (out / "arm64.jsonl").read_text().splitlines()))
    assert [row["result"] for row in trace] == ["80000000", "7fffffff", "80000000", "7fc12345"]
    assert [row["objects"]["counter"]["0"] for row in trace] == ["80000000", "7fffffff", "7fffffff", "7fffffff"]


    # Simulate a repeatable but incorrect lowering with a consistent tree receipt.
    path = run / "Sources/Example/Counter_T0.cs"
    original = path.read_text()
    changed = original.replace("return @delta;", "return 0f;")
    assert changed != original
    path.write_text(changed)
    report_path = run / "recovery.json"
    report = json.loads(report_path.read_text())
    report["sourceTreeSha256"] = sha(f"Sources/Example/Counter_T0.cs\0{sha(path.read_bytes())}\n".encode())
    report_path.write_text(json.dumps(report))
    wrong = verify(request, pin, run, tmp_path / "wrong", suite=spec, expected_suite=sha(spec.read_bytes()))
    assert wrong["status"] == "mismatch"
    assert wrong["firstMismatch"]["methodIndex"] == 1
    assert wrong["firstMismatch"]["native"]["result"] == "80000000"
    assert wrong["firstMismatch"]["managed"]["result"] == "0"
