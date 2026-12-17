"""Bind a synthetic delegate Invoke triple and exercise its open boundary."""

import json
import os
import struct

import pytest

from grea.recovery.code.arm64.behavior import verify
from grea.recovery.code.arm64.corpus import recover
from grea.recovery.code.arm64.open_closure import Boundary
from grea.recovery.code.arm64.report import report
from grea.recovery.io import sha

from .test_android_pipeline import elf_fixture
from .test_open_boundary import ledger, ledger_like


def delegate_request(tmp_path, change=None, *, parameter=0, invoke_parameter=None):
    binary = bytearray(elf_fixture())
    if invoke_parameter is None:
        invoke_parameter = parameter
    # Keep the same delegate in x8 while x0 becomes method_code.
    code = [0xaa0003e8, 0xf9400d09, 0xf9402100, 0xf9401502, 0xd61f0120]
    if change == "receiver":
        code[2] = 0xaa0803e0
    if change == "context":
        code[3] = 0xf9401503
    struct.pack_into("<5I", binary, 0x1100, *code)
    binary[0x2400:0x240d] = b"mscorlib.dll\0"
    for offset, values in {
        0x2230: (7, 0x6500), 0x2250: (3, 0x6540), 0x2260: (3, 0x6560),
        0x2500: (0x6410, 0x6450, 0x6460, 0x6470, 0x6480, 0x6490, 0x64a0),
        0x2540: (0, 0, 0x6590), 0x2560: (0x6580, 0x6580, 0x6580),
    }.items():
        struct.pack_into(f"<{len(values)}Q", binary, offset, *values)
    for i in range(3):
        struct.pack_into("<QI", binary, 0x2450 + i * 16, i, 0x12 << 16)
    struct.pack_into("<QI", binary, 0x2480, 0, 0x18 << 16)
    struct.pack_into("<QI", binary, 0x2490, 0, 0x20080000)  # ref int
    struct.pack_into("<QI", binary, 0x24a0, 0, 0x20080002)  # out int
    struct.pack_into("<I", binary, 0x2580, 0x80)
    struct.pack_into("<3I", binary, 0x2590, 0x18, 0x28, 0x38 if change == "layout" else 0x40)

    raw = bytearray(256)
    struct.pack_into("<II", raw, 0, 0xFAB11BAF, 29)
    strings = (b"\0Handler\0System\0MulticastDelegate\0Delegate\0Invoke\0Run\0value\0"
               b"invoke_impl\0method\0method_code\0mscorlib.dll\0mscorlib\0")

    def name(text):
        return strings.index(b"\0" + text.encode() + b"\0") + 1

    def table(index, data):
        struct.pack_into("<II", raw, 8 + index * 8, len(raw), len(data))
        raw.extend(data)

    table(2, strings)
    table(5, b"".join(struct.pack("<IiiiiI4H", name(method), 0, 0, i, -1, 0x06000001 + i,
                                 flags, implementation, slot, 1)
                      for i, (method, flags, implementation, slot) in enumerate(
                          (("Run", 0, 0, 65535), ("Invoke", 0x1c6, 3, 0)))))
    table(10, b"".join(struct.pack("<IIi", name("value"), 0x08000001 + i, index)
                       for i, index in enumerate((parameter, invoke_parameter))))
    table(11, b"".join(struct.pack("<IiI", name(field), 4, 0x04000001 + i)
                       for i, field in enumerate(("invoke_impl", "method", "method_code"))))
    table(17, struct.pack("<I", 0x60000001 if change == "slot" else 0x60000003))
    table(19, b"".join(struct.pack(
        "<IIiiiiiIiiiiiiii8HII", name(label), name("System"), i + 1, -1, i + 2 if i < 2 else -1,
        -1, -1, 0x100 if i == 0 else 0, 0, 0, -1, -1, -1, -1, 0, -1,
        2 if i == 0 else 0, 0, 3 if i == 2 else 0, 0, 0, int(i == 0), 0, 0, 0, 0x02000001 + i)
        for i, label in enumerate(("Handler", "MulticastDelegate", "Delegate"))))
    table(20, struct.pack("<10I", name("mscorlib.dll"), 0, 0, 3, 0, 0, 0, 0, 0, 0))
    table(21, struct.pack("<16I", 0, 0x20000001, 0, 0, name("mscorlib"), *[0] * 11))
    request = tmp_path / "request.json"
    manifest = dict(schemaVersion=1, codeRegistration=0x6100, metadataRegistration=0x6200, methodIndices=[0])
    for key, data in (("binary", binary), ("metadata", raw)):
        (tmp_path / key).write_bytes(data)
        manifest[key] = dict(path=key, sha256=sha(data))
    request.write_text(json.dumps(manifest))
    return request, sha(request.read_bytes())


@pytest.mark.parametrize("change", [None, "slot", "context", "receiver", "layout"])
def test_only_proven_delegate_invoke_is_an_open_call(tmp_path, change):
    request, pin = delegate_request(tmp_path, change)
    run = tmp_path / "open"
    recover(request, pin, run, closure="open")
    row, = ledger(run)
    if change:
        assert row["status"] == "unsupported"
        assert ("virtual method identity" if change == "slot" else "delegate") in row["reason"]
        return
    assert row["openCallees"] == [{"methodIndex": 1, "delegateType": 1}]
    assert Boundary.from_evidence(row["openCallees"][0]).key == "DelegateInvoke_T1"
    assert "DelegateInvoke_T1(this, @value)" in (run / row["source"]).read_text()
    report(run, tmp_path / "report")
    recover(request, pin, tmp_path / "closed")
    assert ledger(tmp_path / "closed")[0]["status"] == "unsupported"


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_delegate_boundary_compares_receiver_arguments_return_and_exception(tmp_path):
    request, pin = delegate_request(tmp_path)
    run, suite, out = tmp_path / "run", tmp_path / "suite.json", tmp_path / "verify"
    recover(request, pin, run, closure="open")
    steps = [dict(method=0, receiver="callback", args=[bits], boundaryOutcomes={"DelegateInvoke_T1": [outcome]})
             for bits, outcome in (("0", {"return": "a"}), ("ffffffff", {"return": "80000000"}),
                                   ("1", {"exception": "InvalidOperationException"}))]
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[
        dict(objects={"callback": dict(typeIndex=0, fields={})}, steps=steps)])))
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    trace = ledger_like(out / "arm64.jsonl")
    assert [event["boundary"][0]["args"] for event in trace] == [
        ["callback", "0"], ["callback", "ffffffff"], ["callback", "1"]]
    assert [event["result"] for event in trace] == ["a", "80000000", None]
    assert trace[-1]["exception"] == "InvalidOperationException"


@pytest.mark.parametrize("parameter, target, expected", [
    (5, 5, "ref @value"), (6, 6, "out @value"), (0, 5, None), (6, 5, None),
])
def test_delegate_byref_needs_an_exact_assigned_address(tmp_path, parameter, target, expected):
    request, pin = delegate_request(tmp_path, parameter=parameter, invoke_parameter=target)
    run = tmp_path / "open"
    recover(request, pin, run, closure="open")
    row, = ledger(run)
    if expected is None:
        assert row["status"] == "unsupported"
        assert ("high bits" if parameter == 0 else "unassigned out") in row["reason"]
    else:
        assert f"DelegateInvoke_T1(this, {expected})" in (run / row["source"]).read_text()


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_delegate_ref_writes_are_observable_even_on_throw(tmp_path):
    request, pin = delegate_request(tmp_path, parameter=5)
    run, suite = tmp_path / "run", tmp_path / "suite.json"
    recover(request, pin, run, closure="open")
    steps = [dict(method=0, receiver="callback", args=[bits], boundaryOutcomes={"DelegateInvoke_T1": [
        dict(outcome, byref={"1": value})]})
        for bits, value, outcome in (("0", "1", {"return": "a"}), ("1", "ffffffff", {"return": "0"}),
                                     ("ffffffff", "2", {"exception": "InvalidOperationException"}))]
    suite.write_text(json.dumps(dict(schemaVersion=1, addressFixtures=True, sequences=[
        dict(objects={"callback": dict(typeIndex=0, fields={})}, steps=steps)])))
    out = tmp_path / "verify"
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    trace = ledger_like(out / "arm64.jsonl")
    assert [event["byref"] for event in trace] == [["1"], ["ffffffff"], ["2"]]
    assert trace[-1]["exception"] == "InvalidOperationException"


def test_delegate_descriptor_from_registered_field_argument_must_match():
    from types import SimpleNamespace

    from grea.recovery.code.arm64.delegate_dispatch import signature_index
    from grea.recovery.code.arm64.layout import ClosedReference, Field, Gap

    delegate = ClosedReference(2, ("int",))
    outer = ClosedReference(1, ("uint", delegate))
    pointers = {0x100: 0x200, 0x200: 0x300, 0x308: 0x400, 0x508: 0x600}
    kinds = {0: outer, 1: delegate, 2: ClosedReference(2, ("uint",))}
    layout = SimpleNamespace(fields=[dict(typeIndex=0)], type_ptrs=0x100, parameters=lambda *_: (),
                             signature_kind=kinds.__getitem__, signature_registration=SimpleNamespace(
                                 type_pointers={0x600: 1, 0x700: 2}),
                             elf=SimpleNamespace(pointer=pointers.__getitem__, table=lambda *_: (2, 0x500)))
    lower = SimpleNamespace(layout=layout, fields={Field(0, 0, "items", outer, 16)}, method={})
    assert signature_index(lower, delegate) == 1
    for address in (0x700, 0x800):
        pointers[0x508] = address
        with pytest.raises(Gap, match="unproven closed delegate"):
            signature_index(lower, delegate)
