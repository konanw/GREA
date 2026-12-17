"""Runtime-provided declarations and the open caller that consumes one."""

import json
import os
import struct
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.behavior import verify
from grea.recovery.code.arm64.behavior_boundary import instrument
from grea.recovery.code.arm64.corpus import recover
from grea.recovery.code.arm64.layout import Gap, Pointer
from grea.recovery.code.arm64.native_bindings import delegate, import_arguments, internal_name
from grea.recovery.code.arm64.report import report
from grea.recovery.io import sha

from .test_open_boundary import ledger, request_with_call


def registered_call(tmp_path, flags=16, implementation=0x1000):
    request, _ = request_with_call(tmp_path, closed=True)
    metadata = tmp_path / "metadata.dat"
    data = bytearray(metadata.read_bytes())
    start, = struct.unpack_from("<I", data, 8 + 5 * 8)
    struct.pack_into("<HH", data, start + 32 + 24, flags, implementation)
    metadata.write_bytes(data)
    spec = json.loads(request.read_text())
    spec["metadata"]["sha256"] = sha(data)
    request.write_text(json.dumps(spec))
    return request, sha(request.read_bytes())


def test_runtime_is_not_a_body_or_a_closed_callee(tmp_path):
    request, pin = registered_call(tmp_path)
    strict, opened = tmp_path / "strict", tmp_path / "open"
    recover(request, pin, strict)
    assert ledger(strict)[0]["status"] == "unsupported"
    result = recover(request, pin, opened, closure="open", diagnose_all_blockers=True)
    caller, callee = ledger(opened)
    assert result["generatedMethods"] == 1 and result["coverage"] == dict(
        directMethods=2, total=1, closed=0, runtimeProvided=1)
    assert caller["closure"] == "open" and callee["status"] == "runtime-provided"
    assert "closure" not in callee and "generatedMethod" not in callee
    source = (opened / callee["source"]).read_text()
    assert "MethodImplOptions.InternalCall" in source and "static extern int Identity_M1(int @delta);" in source
    assert "NotImplementedException" not in source
    report(opened, tmp_path / "report", strict)
    assert json.loads((tmp_path / "report/diagnostics.json").read_text())["run"]["coverage"] == result["coverage"]


@pytest.mark.parametrize("impl", [0x80, 0x1000])
def test_no_guessed_import_or_conflicting_flags(tmp_path, impl):
    request, pin = registered_call(tmp_path, 0x2010, impl)
    run = tmp_path / "run"
    recover(request, pin, run)
    row = ledger(run)[1]
    assert row["status"] == "unsupported" and row["firstBlocker"]["stage"] == "runtime-binding"


def test_thunk_checks_qualified_name_and_immutability():
    elf = SimpleNamespace(name=lambda a: "Space.Outer/Inner::Call()", constant=lambda a, n: 1,
                          unread_relocations=False)
    layout = SimpleNamespace(elf=elf, names={0: ("Space", "Outer.Inner")})
    code = [(1, "adrp", "x0, #0x2000"), (5, "add", "x0, x0, #0x18"),
            (9, "bl", "#0x4000"), (13, "br", "x0")]
    method = dict(declaringType=0, name="Call")
    assert internal_name(layout, method, code)["resolutions"][0]["nameRva"] == 0x2018
    with pytest.raises(Gap, match="differs"):
        internal_name(layout, dict(method, name="Other"), code)
    elf.unread_relocations = True
    with pytest.raises(Gap, match="immutable"):
        internal_name(layout, method, code)


def test_import_views_are_bound_to_pointers_and_byte_lengths():
    elf = SimpleNamespace(name={0x1001: "native", 0x2002: "entry"}.get, constant=lambda a, n: 1,
                          unread_relocations=False)
    setup = [(0, "adrp", "x8, #0x1000"), (0, "adrp", "x10, #0x2000"),
             (0, "add", "x8, x8, #1"), (0, "mov", "w9, #6"),
             (0, "add", "x10, x10, #2"), (0, "mov", "w11, #5"),
             (0, "mov", "x0, sp"), (0, "stp", "x8, x9, [sp]"), (0, "stp", "x10, x11, [sp, #0x10]")]
    assert import_arguments(elf, setup) == dict(library="native", libraryRva=0x1001, entry="entry", entryRva=0x2002)
    with pytest.raises(Gap, match="incomplete"):
        import_arguments(elf, setup[:-1])
    setup[5] = (0, "mov", "w11, #4")
    with pytest.raises(Gap, match="immutable"):
        import_arguments(elf, setup)


def test_runtime_delegate_needs_the_registered_invoke_and_constructor():
    common = dict(implementationFlags=3, declaringType=0, genericContainerIndex=-1)
    methods = [dict(common, index=0, name=".ctor", flags=0x1806, returnTypeIndex="void"),
               dict(common, index=1, name="Invoke", flags=0x1c6, returnTypeIndex="bool")]
    layout = SimpleNamespace(types=[dict(methodStart=0, methodCount=2, fieldCount=0, flags=0x100)],
                             methods=methods, signature_registration=SimpleNamespace(delegate_invoke=lambda tid: 1),
                             kind=str, signature_kind=str, parameters=lambda m, *a: (
                                 [("int", "number")] if m["index"] else [("object", "target"), ("nint", "entry")]))
    assert delegate(layout, 0) == ("bool", (("int", "number"),), dict(invokeMethod=1))
    methods[0]["implementationFlags"] = 0
    with pytest.raises(Gap, match="family"):
        delegate(layout, 0)


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_runtime_extern_is_instrumented_only_in_the_open_verification_copy(tmp_path):
    request, pin = registered_call(tmp_path)
    run, suite = tmp_path / "run", tmp_path / "suite.json"
    recover(request, pin, run, closure="open")
    steps = [dict(method=0, receiver="counter", args=[bits]) for bits in ("0", "80000000", "ffffffff")]
    steps[-1]["boundaryOutcomes"] = {"MethodDef_1": [{"exception": "InvalidOperationException"}]}
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[
        dict(objects={"counter": dict(typeIndex=0, fields={"0": "9"})}, steps=steps)])))
    result = verify(request, pin, run, tmp_path / "trace", suite=suite, expected_suite=sha(suite.read_bytes()),
                    boundary=True)
    assert result["status"] == "matched", result


def test_unpublished_metadata_and_unproven_writers_keep_the_family_code():
    from grea.recovery.code.arm64.diagnostics import reason_code
    from .test_global_memory import Fixture, LOAD_SLOT, lift

    layout = Fixture()
    layout.elf.writable.append((0x6000, 0x6000, 0x7000))
    for code, cause in [(LOAD_SLOT, "unpublished stringLiteral"), (["adrp x8, #0x6000", "ldr x0, [x8]"], "BSS writers")]:
        with pytest.raises(Gap, match=cause) as error:
            lift(layout, [*code, "ret"], "string")
        assert reason_code(str(error.value)) == "global-load-outside-immutable-scalar-data"


def test_import_needs_a_registered_method_and_a_matching_resolver():
    from grea.recovery.code.arm64.native_bindings import declaration

    # B +0x40, followed at the target by a resolver accepting two string views.
    words = (0xd10283ff, 0xf90033f8, 0xa9075bf7, 0xa90853f5, 0xa9097bf3,
             0xb9402402, 0x91004014, 0xaa1403e1, 0xaa0003f3, 0x94000008, 0xa9400660)
    data = bytearray(struct.pack("<I", 0x14000010) + struct.pack("<11I", *words))
    elf = SimpleNamespace(name={0x1001: "native", 0x2002: "entry"}.get, constant=lambda a, n: 1,
                          extents={0x3000: (0, 4), 0x3040: (4, 44)}, data=data, unread_relocations=False)
    method = dict(implementationFlags=0x80, flags=0x2010, index=0, name="Call", declaringType=0,
                  genericContainerIndex=-1, returnTypeIndex="int")
    layout = SimpleNamespace(methods=[method], types=[dict(methodStart=0, methodCount=1, flags=0,
                                                           genericContainerIndex=-1)],
                             elf=elf, signature_kind=str, parameters=lambda *args: [], type_name=str,
                             names={0: ("Example", "Type")}, method_address=lambda m: 0x4000)
    ops = ["adrp x19, #0x5000", "ldr x8, [x19]", "cbnz x8, #0x403c",
           "adrp x8, #0x1000", "adrp x10, #0x2000", "add x8, x8, #1", "mov w9, #6",
           "add x10, x10, #2", "mov w11, #5", "mov x0, sp", "stp x8, x9, [sp]",
           "stp x10, x11, [sp, #0x10]", "bl #0x3000", "mov x8, x0", "str x0, [x19]", "blr x8"]
    code = [(0x4000 + 4*i, *op.split(" ", 1)) for i, op in enumerate(ops)]
    proof = declaration(layout, method, {0x4000: method}, code)
    assert 'DllImport("native", EntryPoint = "entry")] public static extern int Call_M0();' in proof["declaration"]
    with pytest.raises(Gap, match="ambiguous"):
        declaration(layout, method, {0x4000: None}, code)
    # A registered pointer parameter makes the declaration itself unsafe,
    # and the verification copy must still recognize it as a boundary.
    layout.parameters = lambda *args: [(Pointer("byte"), "buffer")]
    layout.type_name = lambda kind: getattr(kind, "element", kind) + "*" * isinstance(kind, Pointer)
    unsafe = declaration(layout, method, {0x4000: method}, code)["declaration"]
    assert unsafe.endswith("public unsafe static extern int Call_M0(byte* @buffer);")
    target = dict(observe=False, args=[], result=dict(kind="int"), csResult="int")
    source = instrument({"Type.cs": f"        {unsafe}\n".encode()}, {"MethodDef_0": target})["Type.cs"].decode()
    assert "extern" not in source and "public unsafe static int Call_M0(byte* @buffer)" in source
    layout.parameters = lambda *args: []
    struct.pack_into("<I", data, 4 + 6*4, 0x91006014)  # Wrong second view address.
    with pytest.raises(Gap, match="lacks proven"):
        declaration(layout, method, {0x4000: method}, code)


@pytest.mark.parametrize("mixed", [False, True])
def test_delegate_projection_keeps_generated_allocation_valid(tmp_path, mixed):
    from grea.recovery.code.arm64.corpus import render

    name = "Handler_T0"
    layout = SimpleNamespace(type_name=lambda tid: name, assembly={0: "Example"}, names={0: ("", "Handler")},
                             types=[dict(genericContainerIndex=-1)], bits=[0])
    signature = "RuntimeSignature" if mixed else name
    proof = dict(provider="Runtime", declaration=f"public delegate int {signature}(int @value);",
                 opaqueReceiver=mixed)
    render(layout, {}, set(), {0}, set(), tmp_path, runtime={0: {0: proof, 1: proof}})
    source = (tmp_path / "Sources/Example/Handler_T0.cs").read_text()
    assert source.count("public delegate ") == 1
    assert ("public class Handler_T0" in source) == mixed
    assert proof["declaration"] in source
