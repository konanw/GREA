"""Standalone LSDA with local storage and a separately saved managed payload."""

import json
import os
import struct

import pytest

from grea.recovery.code.arm64.corpus import recover
from grea.recovery.code.arm64.behavior import verify
from grea.recovery.code.arm64.image import Image
from grea.recovery.io import sha

from .test_open_boundary import ledger, ledger_like
from .test_scalar_eh import catch_fixture, table


def local_catch(tmp_path, monkeypatch, change=None):
    request, _ = catch_fixture(tmp_path, monkeypatch, retry="payload")
    binary = tmp_path / "libil2cpp.so"
    data = bytearray(binary.read_bytes())
    old = struct.unpack_from("<34I", data, 0x1300)
    # Allocate a local area, preserve the wrapper in X19 and its payload in
    # X20. Call the same open method on match, then share the normal return.
    words = [
        0xd100c3ff, 0xa90153f5, 0xa9027bf3, old[1], old[2]-2,
        0xa9427bf3, 0xa94153f5, 0x9100c3ff, 0xd65f03c0,
        *old[5:18], 0xf9400274, 0x9400000e, 0xaa1403e0, 0xaa1f03e1, old[2]-24, 0x17ffffea,
        *old[21:34],
    ]
    words[11] += 3 * 32
    words[21] += 3 * 32
    for i in (13, 17, 20):
        words[i] -= 4
    for i in (29, 35, 37, 39, 40):
        words[i] -= 7
    if change == "volatile":
        words[22] = 0xf9400268  # LDR X8, [X19]
    if change == "overlap":
        words[1] = 0xa90253f5
    if change == "wrong-base":
        words[22] = 0xf9400294
    if change == "back-edge":
        words[27] -= 1
    struct.pack_into(f"<{len(words)}I", data, 0x1300, *words)
    lsda = bytearray(table([16, 4, 36, 3, 20, 40, 0, 0, 60, 24, 0x90, 1, 0,
                            84, 44, 0, 0, 0x80, 1, 16, 0x90, 1, 0]))
    lsda[-17:-13] = bytes.fromhex("0000017d")
    struct.pack_into("<q", lsda, len(lsda)-9, 0x6530 - (0x4500 + len(lsda)-9))
    data[0x1500:0x1500 + len(lsda)] = lsda
    binary.write_bytes(data)
    spec = json.loads(request.read_text())
    spec["binary"]["sha256"] = sha(data)
    request.write_text(json.dumps(spec))
    original = Image.__init__

    def bind(self, data):
        original(self, data)
        self.extents[0x4300] = (0x1300, len(words)*4)

    monkeypatch.setattr(Image, "__init__", bind)
    return request, sha(request.read_bytes())


@pytest.mark.parametrize("change", [None, "volatile", "wrong-base", "overlap", "back-edge"])
def test_private_frame_payload_requires_exact_save_and_exit(tmp_path, monkeypatch, change):
    request, pin = local_catch(tmp_path, monkeypatch, change)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    row = ledger(run)[0]
    if change:
        assert row["status"] == "unsupported"
    else:
        assert row["status"] == "generated", row
        assert row["callBindings"][0]["exceptionHandler"]["payloadRegister"] == 20


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_private_frame_match_passes_original_object_and_propagates_new_throw(tmp_path, monkeypatch):
    request, pin = local_catch(tmp_path, monkeypatch)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    ok, caught, miss = {"return": "123"}, {"exception": "IOException"}, {"exception": "SecurityException"}
    steps = [dict(method=0, args=["1"], boundaryOutcomes={"MethodDef_1": outcomes})
             for outcomes in ([ok], [miss], [caught, ok], [caught, miss])]
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[dict(objects={}, steps=steps)])))
    out = tmp_path / "verify"
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    trace = ledger_like(out / "arm64.jsonl")
    assert [r.get("exception") for r in trace] == [None, "SecurityException", None, "SecurityException"]
    assert [r["result"] for r in trace] == ["123", None, "123", None]
    assert all(r["boundary"][1]["args"] == ["exception:1:IOException"] for r in trace[2:])


def nested_cleanup(tmp_path, monkeypatch, change=None):
    # Relocate the typed fallback behind a field-reset finally. Its only
    # protected instruction is the rethrow of the original X20 payload.
    template = tmp_path / "template"
    template.mkdir()
    with monkeypatch.context() as patch:
        catch_fixture(template, patch)
        words = list(struct.unpack_from("<34I", (template / "libil2cpp.so").read_bytes(), 0x1300))
    request, _ = catch_fixture(tmp_path, monkeypatch, reset=True)
    binary = tmp_path / "libil2cpp.so"
    data = bytearray(binary.read_bytes())
    for i in (9, 13, 16, 18, 22, 28, 30, 32, 33):
        words[i] = (words[i] - 59) & 0x3ffffff | 0x94000000
    words[20] -= 56  # Restore X19/LR, X20, then return.
    struct.pack_into("<29I", data, 0x1400, *words[5:])
    if change == "clobber":
        struct.pack_into("<I", data, 0x1340, 0xaa1f03e0)
    action = 1 if change == "filter" else 3
    pad = [36] if change == "cycle" else [0x80, 2]
    lsda = bytearray(table([16, 4, 36, 3, 20, 48, 0, 0, 68, 4, *pad, action,
                            0x80, 2, 24, 0, 0, 0x98, 2, 24, 0xe0, 2, 0,
                            0xb0, 2, 32, 0, 0, 0xd0, 2, 16, 0xe0, 2, 0]))
    lsda[-17:-13] = bytes.fromhex("0000017d")
    struct.pack_into("<q", lsda, len(lsda)-9, 0x6530 - (0x4500 + len(lsda)-9))
    data[0x1500:0x1500 + len(lsda)] = lsda
    binary.write_bytes(data)
    spec = json.loads(request.read_text())
    spec["binary"]["sha256"] = sha(data)
    request.write_text(json.dumps(spec))
    original = Image.__init__

    def bind(self, data):
        original(self, data)
        self.extents[0x4300] = (0x1300, 93*4)

    monkeypatch.setattr(Image, "__init__", bind)
    return request, sha(request.read_bytes())


@pytest.mark.parametrize("change", [None, "filter", "clobber", "cycle"])
def test_nested_cleanup_requires_original_rethrow_and_outer_wrapper(tmp_path, monkeypatch, change):
    request, pin = nested_cleanup(tmp_path, monkeypatch, change)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    row = ledger(run)[0]
    if change:
        assert row["status"] == "unsupported"
    else:
        assert row["status"] == "generated", row
        assert "nested-finally-catch" in row["features"]


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_nested_finally_runs_once_before_filter_and_outer_mismatch(tmp_path, monkeypatch):
    request, pin = nested_cleanup(tmp_path, monkeypatch)
    run = tmp_path / "run"
    recover(request, pin, run, closure="open")
    write = dict(writes=[dict(object="obj", field="0", value="55")])
    steps = [dict(method=0, args=["1"], receiver="obj", boundaryOutcomes={"MethodDef_1": [write | result]})
             for result in ({"return": "123"}, {"exception": "IOException"}, {"exception": "SecurityException"})]
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[
        dict(objects={"obj": dict(typeIndex=0, fields={"0": "1"})}, steps=steps)])))
    out = tmp_path / "verify"
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    trace = ledger_like(out / "arm64.jsonl")
    assert [r.get("exception") for r in trace] == [None, None, "SecurityException"]
    assert [r["result"] for r in trace] == ["123", "ffffffff", None]
    for row in trace:
        assert row["objects"]["obj"]["0"] == "0"
        assert [event["callee"] for event in row["boundary"]] == ["MethodDef_1", "Finally"]


@pytest.mark.parametrize("change", [None, "clobber", "different-pad", "inexact"])
def test_protected_vector_requires_exact_type_and_same_handler(monkeypatch, change):
    from dataclasses import replace

    from grea.recovery.code.arm64 import scalar_eh
    from grea.recovery.code.arm64.array_store_checks import checked_store
    from grea.recovery.code.arm64.layout import ReferenceVector

    from .test_array_store_checks import fixture

    lower, regs, _ = fixture()
    lower.code[1] = (0x1004, "ldr", "x1, [x8, #0x40]")
    lower.code[2] = (0x1008, "mov", "x0, x1" if change == "clobber" else "x0, x21")
    vector = ReferenceVector("object")
    regs["g20"] = replace(regs["g20"], kind=vector, allocation=0x1000,
                          exact_vector=None if change == "inexact" else vector)
    regs["g1"] = regs["g21"]
    elf = lower.layout.elf
    elf.exception_tables = {0x1000: 1}
    elf.offset = lambda *args, **kwargs: 0
    elf.data = table([12, 4, 52, 3, 40, 12, 48 if change == "different-pad" else 52, 3])
    lower.exception_sites = {0x1000: dict(allocation="arrayNew", handlerRva=0x1034, wrapperRtti=1)}
    monkeypatch.setattr(scalar_eh, "wrapper_type", lambda *args: 1)
    assert checked_store(lower, 0, regs, []) == (None if change else 5)
