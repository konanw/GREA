"""Proof boundaries for standalone ARM64 reference receivers."""

import os
from pathlib import Path
import struct
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.image import RuntimeFunctions
from grea.recovery.code.arm64.layout import Gap, ReferenceVector
from grea.recovery.code.arm64.lowering import Lowerer
from grea.recovery.code.arm64.nonnull import ReceiverEvidence

from .test_methods import Layout, definition


class ReceiverLayout(Layout):
    types = [dict(genericContainerIndex=-1, flags=0, parentTypeIndex=parent)
             for parent in (5, 0, 1, 5)]
    bits = [0] * 4

    def is_ref(self, kind):
        return isinstance(kind, ReferenceVector) or kind in (0, 1, 2, 3, "string", "object")

    def kind(self, idx):
        return "object" if idx == 5 else idx

    def type_name(self, kind):
        return f"Class_T{kind}" if isinstance(kind, int) else str(kind)


def evidence(bodies, targets, *, noops=(), helper=0x2300, exceptions=()):
    data = bytearray(0x3000)
    extents = {}
    for entry, words in bodies.items():
        struct.pack_into(f"<{len(words)}I", data, entry, *words)
        extents[entry] = (entry, 4 * len(words))
    layout = ReceiverLayout()
    layout.elf = SimpleNamespace(data=data, extents=extents, exception_tables=dict.fromkeys(exceptions))
    binding = SimpleNamespace(registration=SimpleNamespace(layout=layout, string_length_offset=0x10),
                              runtime=RuntimeFunctions(layout.elf))
    return layout, ReceiverEvidence(binding, targets, noops, lambda target: target == helper)


def test_registered_ancestor_call_preserves_the_receiver_object():
    base = definition(5, "Get", static=False, inputs=())
    targets = {0x2000: base}
    layout, proof = evidence({}, targets)
    caller = definition(6, "Read", static=False, inputs=()) | {"declaringType": 2}
    lower = Lowerer(layout, 2, caller, [(0x1000, "b", "#0x2000")], targets, (), receivers=proof)
    assert lower.lower() == ["var v1 = ((Class_T0)(this)).Get_M5();", "return v1;"]
    assert lower.receiver_bases == {2: 1, 1: 0}
    assert lower.dependencies == {5}

    with pytest.raises(Gap, match="unproven non-null call receiver"):
        Lowerer(layout, 3, caller, [(0x1000, "b", "#0x2000")], targets, (), receivers=proof).lower()


def test_noop_tail_chain_requires_void_and_exact_register_only_thunks():
    targets = {0x2000: definition(5, result="void"), 0x2010: definition(6, result="void")}
    tail = 0x14000003  # B 0x2010 from 0x2004.
    _, proof = evidence({0x2000: (0xaa1f03e1, tail), 0x2010: (0xd65f03c0,)}, targets, noops={0x2010})
    assert proof.noop_path(0x2000) == (0x2000, 0x2010)
    _, proof = evidence({0x2000: (0xb9001001, tail), 0x2010: (0xd65f03c0,)}, targets, noops={0x2010})
    assert not proof.noop_path(0x2000)
    _, proof = evidence({0x2000: (0x14000000,)}, targets, noops={0x2010})
    assert not proof.noop_path(0x2000)


@pytest.mark.parametrize("first, have_helper, exceptions, accepted", [
    (0xb4000060, True, (), True),  # CBZ X0, 0x200c
    (0x34000060, True, (), False),  # CBZ W0 loses pointer bits.
    (0xb4000061, True, (), False),  # CBZ X1 does not test the receiver.
    (0xb9001001, True, (), False),  # A native object store before the throw proof.
    (0xb4000060, False, (), False),
    (0xb4000060, True, (0x2000,), False),
])
def test_nullable_call_needs_a_proved_native_exception_path(first, have_helper, exceptions, accepted):
    callee = definition(5, "Get", static=False, inputs=())
    targets = {0x2000: callee}
    native = (first, 0xb9401000, 0xd65f03c0, 0x140000bd)
    layout, proof = evidence({0x2000: native}, targets, helper=0x2300 if have_helper else 0x2400,
                             exceptions=exceptions)
    caller = Lowerer(layout, 0, definition(inputs=(0,)), [(0x1000, "b", "#0x2000")], targets, (), receivers=proof)
    if not accepted:
        with pytest.raises(Gap, match="unproven non-null call receiver"):
            caller.lower()
        return
    assert caller.lower() == [
        "if (object.ReferenceEquals(@p0, null)) throw new global::System.NullReferenceException();",
        "var v1 = @p0.Get_M5();", "return v1;",
    ]
    assert caller.call_bindings == [
        dict(pc=0x1000, target=0x2300, runtime="NullReferenceException", via=0x2000),
    ]


@pytest.mark.parametrize("kind, offset, feature", [
    ("string", 0x10, "nonnull-string-length"),
    (ReferenceVector("byte"), 0x18, "nonnull-vector-length"),
])
def test_length_requires_a_full_width_non_null_branch(kind, offset, feature):
    layout, proof = evidence({}, {})
    caller = definition(inputs=(kind,))
    operations = [(0x1000, "cbz", "x0, #0x100c"), (0x1004, "ldr", f"w0, [x0, #{offset:#x}]"),
                  (0x1008, "ret", ""), (0x100c, "mov", "w0, wzr"), (0x1010, "ret", "")]
    lower = Lowerer(layout, 0, caller, operations, {}, (), receivers=proof)
    assert "var v1 = (@p0).Length;" in lower.lower()
    assert feature in lower.features
    operations[0] = (0x1000, "nop", "")
    with pytest.raises(Gap, match="unproven field receiver"):
        Lowerer(layout, 0, caller, operations, {}, (), receivers=proof).lower()


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
def test_nullable_native_call_matches_compiled_null_and_live_vectors(tmp_path):
    import json
    import shutil

    from grea.common import package_root
    from grea.host import provider_tools
    from grea.host.roslyn import resolve_toolchain
    from grea.recovery.code.arm64 import behavior
    from grea.recovery.io import sha

    caller = definition(inputs=(0,))
    callee = definition(5, "Get", static=False, inputs=())
    targets = {0x2000: callee}
    layout, proof = evidence({
        0x1000: (0x14000400,),  # B 0x2000
        0x2000: (0xb4000060, 0xb9401000, 0xd65f03c0, 0x140000bd),
        0x2300: (0xd4200000,),  # Fixture exception boundary. Unicorn observes entry.
    }, targets)
    def throw(entry):
        return entry == 0x2300

    def generate(entry, method):
        code = [(entry + i * 4, op, args) for i, (op, args) in enumerate(proof.runtime.instructions(entry))]
        lower = Lowerer(layout, 0, method, code, targets, (), null_helper=throw, receivers=proof)
        return "\n".join(lower.lower())

    source = (
        "public class Class_T0 { public int first;\n"
        "public static int increment_M1(Class_T0 @p0) {\n" + generate(0x1000, caller) + "\n}\n"
        "public int Get_M5() {\n" + generate(0x2000, callee) + "\n} }\n"
    )
    (tmp_path / "Fixture.cs").write_text(source)
    data = tmp_path / "instructions.bin"
    data.write_bytes(layout.elf.data)
    methods = {"1": dict(rva=0x1000, type="Class_T0", name="increment_M1", instance=False,
                         nativeNoop=False, args=["ref:Class_T0"], result="int")}
    sequences = []
    for value in (None, "0", "7fffffff", "80000000", "ffffffff"):
        objects = {} if value is None else {"ref": dict(type="Class_T0", fields={
            "0": dict(name="first", offset=16, kind="int", value=value),
        })}
        sequences.append(dict(objects=objects, steps=[dict(method=1, args=[None if value is None else "ref"])]))
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps(dict(binarySha256=sha(data.read_bytes()), segments=[[0x1000, 0x3000, 0x1000, 5]],
                                    relocations=[], widths={"int": 4}, methods=methods, sequences=sequences,
                                    throws={0x2300: "NullReferenceException"})))
    native, managed = tmp_path / "native.jsonl", tmp_path / "managed.jsonl"
    tools_dir = package_root() / "tools/dotnet/Arm64Trace"
    for name in ("Arm64Trace.csproj", "Program.cs", "HeapTrace.cs", "BoundaryTrace.cs"):
        shutil.copyfile(tools_dir / name, tmp_path / name)
    sdk = resolve_toolchain()
    (tmp_path / "global.json").write_text(json.dumps(dict(sdk=dict(version=sdk["sdkVersion"], rollForward="disable"))))
    (tmp_path / "NuGet.Config").write_text("<configuration><packageSources><clear /></packageSources></configuration>")
    env = provider_tools.environment("dotnet8") | {"DOTNET_CLI_HOME": str(tmp_path), "DOTNET_NOLOGO": "1",
                                                   "DOTNET_CLI_TELEMETRY_OPTOUT": "1"}
    dll = tmp_path / "bin/Release/net8.0/Arm64Trace.dll"
    commands = {
        "unicorn": [provider_tools.resolve("unicorn"), "-I", "-X", "faulthandler",
                    Path(behavior.__file__).with_name("unicorn_trace.py"), plan, data, native],
        "dotnet-build": [sdk["dotnet"], "build", "Arm64Trace.csproj", "-c", "Release", "--disable-build-servers"],
        "dotnet-run": [sdk["dotnet"], dll, plan, managed],
    }
    for stage, command in commands.items():
        log = tmp_path / (stage + ".log")
        assert behavior._process(command, log, env=env, cwd=tmp_path, timeout=120) == 0, log.read_text()
    assert behavior._compare_traces(native, managed, len(sequences)) is None
    results = [json.loads(line) for line in native.read_text().splitlines()]
    assert results[0]["exception"] == "NullReferenceException"
    assert [row["result"] for row in results[1:]] == ["0", "7fffffff", "80000000", "ffffffff"]
