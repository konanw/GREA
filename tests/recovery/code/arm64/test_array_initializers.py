"""Synthetic v29 FieldInfo, fresh array and registered framework consumer."""

from hashlib import sha256
import struct
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.behavior_allocations import HeapCases
from grea.recovery.code.arm64.layout import Field, Gap
from grea.recovery.code.arm64.player_registration import PlayerRegistration

from .test_global_memory import EPILOGUE, FLAG, GOT, LOAD_SLOT, PROLOGUE, SLOT
from .test_methods import definition
from .test_runtime_allocations import AllocationFixture, lift

PAYLOAD = struct.pack("<ii", -1, 42)
FIELD = SLOT + 8


def fixture():
    layout = AllocationFixture(1, 2)
    layout.names.update({0: ("", "<PrivateImplementationDetails>"), 1: ("System", "Array"),
                         2: ("System", "RuntimeFieldHandle"), 3: ("System.Runtime.CompilerServices", "RuntimeHelpers")})
    layout.bits[3] = 0
    layout.payload = lambda k: Field(1, 2, "value", "nint", 0) if k == 2 else None
    layout.fields[0].update(name=sha256(PAYLOAD).hexdigest(), typeIndex=1)
    raw = bytearray(320)
    struct.pack_into("<II", raw, 8 + 22 * 8, 264, 8)
    struct.pack_into("<II", raw, 8 + 7 * 8, 272, 12)
    struct.pack_into("<II", raw, 8 + 8 * 8, 284, 8)
    struct.pack_into("<iii", raw, 272, 0, 1, 0)
    raw[284:292] = PAYLOAD
    layout.raw = bytes(raw)
    layout.tables[22] = (264, 8)
    layout.elf.relocations[GOT + 8] = FIELD
    struct.pack_into("<Q", layout.elf.data, FIELD, 4 << 29 | 1)
    layout.globals.runtime.entry = lambda a: {1, 4} if a == 0x1080 else set()
    layout.signature_registration = PlayerRegistration(layout)
    layout.descriptor = lambda i: [(0, 0x120000), (0, 0x800a0133), (0, 0x1d0000)][i]
    layout.kind = lambda i: {0: 0, 1: "long", "Array": 1, "Handle": 2}.get(i, i)
    method = definition(0, "InitializeArray", result="void", inputs=("Array", "Handle"))
    method.update(flags=0x96, parameterCount=2, declaringType=3)
    layout.methods = [method]
    ops = [*PROLOGUE[:3], "cbnz w8, #0x1030", *PROLOGUE[4:7], "adrp x0, #0x3000",
           "ldr x0, [x0, #8]", "bl #0x1080", *PROLOGUE[-2:], "adrp x19, #0x3000", "ldr x19, [x19, #8]",
           *LOAD_SLOT, "mov w1, #2", "bl #0x1300", "ldr x1, [x19]", "mov x2, xzr", "mov x19, x0",
           "bl #0x1200", "mov x0, x19", *EPILOGUE]
    return layout, ops


def translate(layout, ops):
    return lift(layout, ops, definition(result=2, inputs=()), targets={0x1200: layout.methods[0]})


def test_array_payload_matches_registered_field_and_native_site():
    layout, ops = fixture()
    lower, body = translate(layout, ops)
    assert body == ["var v1 = new int[] { -1, 42 };", "return v1;"]
    plan = HeapCases(SimpleNamespace(layout=layout), [])
    row = dict(callBindings=lower.call_bindings)
    binding = lower.call_bindings[-1]
    plan.array_initializer(row, binding, 0)
    assert plan.helpers[str(0x1200)]["sites"][str(binding["pc"])] == dict(
        slot=FIELD, length=2, kind="int[]", data=PAYLOAD.hex(), allocationPc=0x1048)
    with pytest.raises(Gap, match="payload"):
        plan.array_initializer(row, binding | dict(payloadSha256="0" * 64), 0)
    with pytest.raises(Gap, match="matching vector"):
        plan.array_initializer(row, binding | dict(allocationPc=0), 0)


@pytest.mark.parametrize("change", ["unguarded", "wrong_tag", "size", "hidden", "escape", "target", "signature",
                                    "hash", "mutable", "handle_width", "effects"])
def test_array_initializer_refuses_unproven_payload_or_consumer(change):
    layout, ops = fixture()
    if change == "unguarded":
        ops[8] = "ldr x0, [x0]"
    elif change == "wrong_tag":
        struct.pack_into("<Q", layout.elf.data, FIELD, 7 << 29 | 1)
    elif change == "size":
        ops[17] = "mov w1, #1"
    elif change == "hidden":
        ops[20] = "mov x2, x1"
    elif change == "escape":
        ops[21] = "mov x19, x1"
    elif change == "target":
        ops[22] = "bl #0x1240"
    elif change == "signature":
        layout.methods[0]["inputs"] = ("Array", "Array")
    elif change == "hash":
        layout.fields[0]["name"] = "0" * 64
    elif change == "handle_width":
        layout.payload = lambda k: Field(1, 2, "value", "int", 0) if k == 2 else None
    elif change == "mutable":
        layout.descriptor = lambda i: [(0, 0x120000), (0, 0x800a0113), (0, 0x1d0000)][i]
    else:
        ops.insert(19, "str x0, [x19]")
    with pytest.raises(Gap):
        translate(layout, ops)


def test_delayed_field_handle_requires_preserved_alias_and_zero_context():
    layout, ops = fixture()
    ops[19:22] = ["adrp x8, #0x3000", "ldr x8, [x8, #8]", "mov x2, xzr", "mov x19, x0", "ldr x1, [x8]"]
    assert translate(layout, ops)[1] == ["var v1 = new int[] { -1, 42 };", "return v1;"]
    ops[21] = "mov x2, x0"
    with pytest.raises(Gap):
        translate(layout, ops)


def test_field_handle_spill_stays_in_private_frame():
    layout, ops = fixture()
    ops[0] = "stp x19, x30, [sp, #-0x20]!"
    ops[21] = "str x0, [sp, #0x10]"
    ops[23] = "ldr x0, [sp, #0x10]"
    ops[24] = "ldp x19, x30, [sp], #0x20"
    assert translate(layout, ops)[1][-1] == "return v1;"
    ops[21] = "str x0, [sp, #0x20]"
    with pytest.raises(Gap, match="private frame"):
        translate(layout, ops)


def test_field_array_native_heap_matches_managed_initializer(tmp_path):
    import os
    import shutil
    import subprocess

    from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs

    if os.environ.get("GREA_ARM64_DIFFERENTIAL") != "1" or not shutil.which("dotnet"):
        pytest.skip("requires Unicorn and the .NET 8 SDK")
    uc = pytest.importorskip("unicorn")
    from unicorn import arm64_const as abi
    from grea.recovery.code.arm64.unicorn_trace import NativeHeap

    layout, ops = fixture()
    code = struct.pack("<26I", 0xa9bf7bf3, 0x90000033, 0x39408268, 0x35000128, 0xd0000000, 0xf9400000,
                       0x9400001a, 0xd0000000, 0xf9400400, 0x94000017, 0x52800028, 0x39008268, 0xd0000013,
                       0xf9400673, 0xd0000008, 0xf9400108, 0xf9400100, 0x52800041, 0x940000ae, 0xf9400261,
                       0xaa1f03e2, 0xaa0003f3, 0x9400006a, 0xaa1303e0, 0xa8c17bf3, 0xd65f03c0)
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    assert [(op + " " + text).rstrip() for _, _, op, text in decoder.disasm_lite(code, 0x1000)] == ops
    lower, body = translate(layout, ops)
    builder = HeapCases(SimpleNamespace(layout=layout), [])
    builder.array_initializer(dict(callBindings=lower.call_bindings), lower.call_bindings[-1], 0)
    builder.helpers[str(0x1300)] = dict(role="arrayNew", types={"int[]": [2]})
    builder.slots[str(SLOT)] = dict(type="int[]")
    cpu = uc.Uc(uc.UC_ARCH_ARM64, uc.UC_MODE_ARM)
    cpu.mem_map(0x1000, 0x8000)
    cpu.mem_write(0x1000, code)
    cpu.mem_write(GOT, struct.pack("<QQ", SLOT, FIELD))
    trace = SimpleNamespace(cpu=cpu, base=0x100000, heap_mapped=False, seed_elf_data=cpu.mem_write, objects={})
    heap = NativeHeap(trace, dict(types={"int[]": dict(width=4, size=32, element="int")}, statics={},
                                 helpers=builder.helpers, flags=[FLAG], slots=builder.slots))
    for address in (0x1200, 0x1300):
        cpu.hook_add(uc.UC_HOOK_CODE, lambda cpu, pc, size, ctx: heap.call(pc), begin=address, end=address)
    cpu.reg_write(abi.UC_ARM64_REG_SP, 0x9000)
    cpu.reg_write(abi.UC_ARM64_REG_LR, 0x1100)
    cpu.emu_start(0x1000, 0x1100, count=64)
    assert cpu.reg_read(abi.UC_ARM64_REG_PC) == 0x1100
    native = heap.snapshot(cpu.reg_read(abi.UC_ARM64_REG_X0), True)["result"]["data"]
    (tmp_path / "Program.cs").write_text(
        "using System; static int[] Init() { " + " ".join(body) + " }\n"
        "Console.WriteLine(Convert.ToHexString(System.Runtime.InteropServices.MemoryMarshal.AsBytes(Init().AsSpan())));")
    (tmp_path / "Check.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net8.0</TargetFramework><NuGetAudit>false</NuGetAudit></PropertyGroup></Project>')
    env = dict(os.environ, DOTNET_CLI_HOME=str(tmp_path), DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_NOLOGO="1")
    subprocess.run(["dotnet", "build", "--nologo", "-v:q"], cwd=tmp_path, env=env, check=True, timeout=90)
    managed = subprocess.check_output(["dotnet", "bin/Debug/net8.0/Check.dll"], cwd=tmp_path, env=env, text=True)
    assert native == managed.strip().lower() == PAYLOAD.hex()


def test_enum_initializer_uses_registered_underlying_width():
    from grea.recovery.code.arm64.layout import ReferenceVector

    layout, ops = fixture()
    layout.bits.append(3)
    signature, name = layout.signature_kind, layout.type_name
    layout.signature_kind = lambda i: ReferenceVector(4) if i == 2 else signature(i)
    layout.type_name = lambda kind: "Mode_T4" if kind == 4 else name(kind)
    layout.scalar = lambda k: "int" if k == 4 else k
    assert translate(layout, ops)[1][0] == "var v1 = new Mode_T4[] { (Mode_T4)(-1), (Mode_T4)(42) };"
    layout.scalar = lambda k: "short" if k == 4 else k
    with pytest.raises(Gap, match="payload"):
        translate(layout, ops)
