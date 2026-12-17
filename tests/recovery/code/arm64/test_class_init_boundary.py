"""Open class initialization requires a registered guard or allocation edge."""

import json
import os
import struct
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.behavior_boundary import BoundaryCases
from grea.recovery.code.arm64.layout import Field
from grea.recovery.code.arm64.open_closure import Boundary, link
from grea.recovery.code.arm64.runtime_class_init import bind_missing_initializers

from .test_runtime_allocations import SLOT, initializer_fixture


def fixture(role="classInit"):
    layout, ctor = initializer_fixture()
    layout.types[0]["byvalTypeIndex"] = 0
    site = dict(runtime=role, metadataSlot=SLOT, typeIndex=0, initializer=ctor["index"])
    item = SimpleNamespace(calls={0}, call_bindings=[site], open_specs={}, class_inits=frozenset({0}),
                           fields=set(), static_fields=set(), features=set(), managed_result=None)
    return layout, item, site


@pytest.mark.parametrize("role", ["classInit", "objectNew"])
def test_only_missing_initializer_opens_with_registered_identity(role):
    layout, item, site = fixture(role)
    candidates = {1: item, 0: SimpleNamespace(class_inits=())}
    assert not bind_missing_initializers(layout, candidates)
    assert item.calls == {0} and item.class_inits == {0} and not item.open_specs
    del candidates[0]
    assert not bind_missing_initializers(layout, candidates)
    boundary = Boundary(0, class_init=0)
    assert item.open_specs == {boundary: ("void", ())}
    assert not item.calls and not item.class_inits
    assert "initializer" not in site and site["classInitBoundary"] == boundary.key
    cases = BoundaryCases(SimpleNamespace(layout=layout))
    assert cases.add_class_init(site) == boundary.key
    with pytest.raises(ValueError, match="Invalid class initialization"):
        cases.add_class_init(dict(site, typeIndex=1))
    assert link(layout, candidates, {1: None}, set())[2] == {1: {boundary}}
    assert link(layout, candidates, {1: None}, {1})[0] == {1}


@pytest.mark.parametrize("obstruction", ["slot", "static", "direct"])
def test_missing_initializer_rejects_unsupported_effects(obstruction):
    layout, item, site = fixture()
    if obstruction == "slot":
        layout.types[0]["byvalTypeIndex"] = 1
    elif obstruction == "static":
        item.fields.add(Field(0, 0, "x", "int", 0, static=True))
    else:
        item.call_bindings.append(dict(method=0))
    candidates = {1: item}
    assert bind_missing_initializers(layout, candidates) == {1: 0}
    assert not candidates and not item.open_specs


@pytest.mark.parametrize("change", [None, "offset", "field", "slot"])
def test_open_initializer_requires_the_projected_static_slot(change):
    layout, item, _ = fixture()
    field = layout.globals.static_field(0, 0, initialization_proven=True, read=True)
    item.fields.add(field)
    item.static_fields.add((SLOT, field.index + int(change == "field"), 4 if change == "offset" else 0))
    if change == "slot":
        struct.pack_into("<Q", layout.elf.data, SLOT, 0x20000003)
    blocked = bind_missing_initializers(layout, {1: item})
    assert blocked == ({1: 0} if change else {})


def test_initializer_writes_are_restricted_to_the_owning_heap():
    layout, _, site = fixture()
    cases = BoundaryCases(SimpleNamespace(layout=layout, type_name=layout.type_name))
    key = cases.add_class_init(dict(site, signatureTypeIndex=0, classInitBoundary="ClassInit_T0"))
    target = cases.targets[key]
    write = dict(staticField="0", value="ff")
    heap = dict(statics={"Example_T0": dict(fields={"0": dict(kind="int")})})
    with pytest.raises(ValueError, match="outside"):
        cases.initializer_write(target, dict(write, staticField="1"), heap, {})
    with pytest.raises(ValueError, match="typed heap"):
        cases.initializer_write(target, write, None, {})
    with pytest.raises(ValueError, match="concrete"):
        cases.initializer_write({}, write, heap, {})


@pytest.mark.skipif(os.environ.get("GREA_TEST_ARM64_HOST") != "1", reason="requires Unicorn JIT and .NET 8")
@pytest.mark.parametrize("direct", [False, True, "resolver", "two-reloads", "lsda", "interleaved", "overwrite", "reverse", "retest", "conditional"])
def test_guard_compares_cold_hot_and_throwing_host_initialization(tmp_path, monkeypatch, direct):
    from grea.recovery.code.arm64 import runtime_class_init
    from grea.recovery.code.arm64.behavior import verify
    from grea.recovery.code.arm64.corpus import recover
    from grea.recovery.code.arm64.global_lowering import RuntimeMetadata
    from grea.recovery.io import sha
    from .test_android_pipeline import elf_fixture, make_run, metadata_fixture

    raw = bytearray(elf_fixture())
    # Preserve LR, resolve the slot at 0x6500 under a lazy flag at 0x6508,
    # then test klass+0xe0 and call the class helper at 0x4300 if cold.
    code = (0xA9BF7BF3, 0xD0000013, 0x39542268, 0x370000C8,
            0xD0000000, 0x91140000, 0x9400003A, 0x52800028, 0x39142268,
            0xF9428260, 0xB940E008, 0x35000068, 0x94000074, 0xF9428260,
            0x52800540, 0xA8C17BF3, 0xD65F03C0)
    if direct == "resolver":
        code = (code[0], *code[4:6], 0x9400003D, 0x9400007C, *code[14:])
    elif direct == "two-reloads":
        # Retain the same initialized class in x0 and x9 on both arms.
        code = (*code[:10], 0xf9428269, code[10], 0x35000088, 0x94000073,
                0xf9428260, 0xf9428269, *code[14:])
    elif direct == "lsda":
        from grea.recovery.code.arm64.image import Image
        from .test_scalar_eh import table

        original = Image.__init__

        def with_table(self, data):
            original(self, data)
            self.exception_tables[0x4100] = 0x4500
            lsda = table([0, 52, 0, 0, 52, 4, 60, 1])
            self.data = data[:0x1500] + lsda + data[0x1500 + len(lsda):]

        monkeypatch.setattr(Image, "__init__", with_table)
    elif direct == "overwrite":
        code = (*code[:10], 0xf9405c09, code[10], 0x35000088, 0x94000073,
                0xf9428269, 0xf9405d29, 0xb9400120, *code[-2:])
    elif direct == "interleaved":
        # x9 holds static storage on the hot path. On the cold edge
        # it first holds the class, then the same storage after reloading x0.
        code = (*code[:10], 0xf9405c09, code[10], 0x350000a8, 0x94000073,
                0xf9428269, 0xf9428260, 0xf9405d29, 0xb9400120, *code[-2:])
    elif direct is True:
        code = (*code[:10], 0x94000076, *code[13:])
    if direct not in ("resolver", "interleaved", "overwrite"):
        # Read the static after initialization, including a cold reload of x0.
        # The resolver form has no saved class register to reload after the call.
        code = (*code[:-3], 0xF9405C08, 0xB9400100, *code[-2:])
    if direct == "conditional":
        # Cold reloads the initialized static. Hot keeps the original seven.
        code = (*code[:10], 0x528000e9, code[10], 0x350000a8, 0x94000073,
                0xf9428260, 0xf9405c08, 0xb9400109, 0x2a0903e0, *code[-2:])
    if direct == "retest":
        # Hot W8=0; cold W8=(published byte == 0). Both guard the same slot again.
        code = (*code[:11], 0x34000068, 0x2a1f03e8, 0x14000005, 0x94000072,
                code[2], 0x7100011f, 0x1a9f17e8, 0x340000c8, *code[4:6],
                0x9400002b, *code[7:10], *code[-4:])
    if direct == "reverse":
        # CBZ to the cold BL after RET, reload X0, branch back to the static read.
        code = (*code[:11], 0x340000a8, *code[-4:], 0x94000070, 0xf9428260, 0x17fffffa)
    struct.pack_into("<I", raw, 0x2418, (8 << 16) | 0x36)
    struct.pack_into("<I", raw, 0x2370, 0)
    struct.pack_into("<I", raw, 0x2438, 4)
    struct.pack_into(f"<{len(code)}I", raw, 0x1100, *code)
    struct.pack_into("<I", raw, 0x2720, len(code) * 4)
    # Move the second method and its unwind record target. Leave it unsupported.
    struct.pack_into("<Q", raw, 0x2388, 0x4180)
    struct.pack_into("<i", raw, 0x272D, 0x4180 - 0x672D)
    struct.pack_into("<i", raw, 0x2814, 0x4180 - 0x6800)
    struct.pack_into("<I", raw, 0x1180, 0xD4000001)
    request, _ = make_run(tmp_path, raw)
    struct.pack_into("<QQ", raw, 0x2230, 3, 0x6460)
    struct.pack_into("<3Q", raw, 0x2460, 0x6410, 0x6420, 0x6440)
    struct.pack_into("<QI", raw, 0x2420, 0, 1 << 16)
    struct.pack_into("<QI", raw, 0x2440, 0, 0x12 << 16)
    struct.pack_into("<Q", raw, 0x2500, 0x20000005)
    metadata = bytearray(metadata_fixture().replace(b"Identity", b".cctor\0\0"))
    methods, = struct.unpack_from("<I", metadata, 8 + 5 * 8)
    types, = struct.unpack_from("<I", metadata, 8 + 19 * 8)
    struct.pack_into("<i", metadata, types + 8, 2)
    struct.pack_into("<4H", metadata, methods + 24, 16, 0, 0, 0)
    struct.pack_into("<4H", metadata, methods + 56, 0x1811, 0, 0, 0)
    spec = json.loads(request.read_text())
    for key, data in (("binary", raw), ("metadata", metadata)):
        (request.parent / spec[key]["path"]).write_bytes(data)
        spec[key]["sha256"] = sha(data)
    request.write_text(json.dumps(spec))
    pin = sha(request.read_bytes())
    monkeypatch.setattr(RuntimeMetadata, "entry", lambda self, addr: {1} if addr == 0x4200 else set())
    monkeypatch.setattr(runtime_class_init, "is_init_wrapper", lambda runtime, addr: addr == 0x4300)
    run = tmp_path / "open"
    assert recover(request, pin, tmp_path / "closed")["generatedMethods"] == 0
    recover(request, pin, run, closure="open")
    row = json.loads((run / "methods.jsonl").read_text().splitlines()[0])
    assert row.get("openCallees") == [{"methodIndex": 1, "classInit": 2}], str(row)
    step = dict(method=0, args=[])
    if direct == "resolver":
        # The resolver form keeps no static read, so only the thrown outcome is scripted.
        throwing = dict(step, boundaryOutcomes={"ClassInit_T2": [{"exception": "InvalidOperationException"}]})
        suite = tmp_path / "suite.json"
        suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[
            dict(objects={}, typedHeap=True, steps=[step, step]),
            dict(objects={}, typedHeap=True, steps=[throwing, step])])))
        out = tmp_path / "diff"
        result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
        assert result["status"] == "matched", result
        traces = [json.loads(line) for line in (out / "arm64.jsonl").read_text().splitlines()]
        assert [len(row["boundary"]) for row in traces] == [1, 0, 1, 0]
        assert traces[-1]["exception"] == traces[-2]["exception"] == "InvalidOperationException"
        return
    cold = dict(step, boundaryOutcomes={"ClassInit_T2": [dict(writes=[dict(staticField="0", value="2a")])]})
    throwing = dict(step, boundaryOutcomes={"ClassInit_T2": [
        dict(writes=[dict(staticField="0", value="ff")], exception="InvalidOperationException")]})
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps(dict(schemaVersion=1, sequences=[
        dict(objects={}, typedHeap=True, steps=[cold, throwing]),
        dict(objects={}, typedHeap=True, steps=[throwing, cold])])))
    out = tmp_path / "diff"
    result = verify(request, pin, run, out, suite=suite, expected_suite=sha(suite.read_bytes()), boundary=True)
    assert result["status"] == "matched", result
    traces = [json.loads(line) for line in (out / "arm64.jsonl").read_text().splitlines()]
    assert [len(row["boundary"]) for row in traces] == [1, 0, 1, 0]
    assert [row["result"] for row in traces[:2]] == ["2a", "7" if direct == "conditional" else "2a"]
    assert [next(iter(row["statics"].values()))["0"] for row in traces] == ["2a", "2a", "ff", "ff"]
    assert traces[-1]["exception"] == traces[-2]["exception"] == "InvalidOperationException"


@pytest.mark.parametrize("obstruction", [None, "wrong slot", "clobbered", "hot mismatch", "writeback"])
def test_cold_guard_reload_must_restore_hot_class(monkeypatch, obstruction):
    from grea.recovery.code.arm64 import runtime_class_init
    from grea.recovery.code.arm64.layout import Gap
    from .test_runtime_allocations import EPILOGUE, INITIALIZE, PROLOGUE, lift
    from .test_methods import definition

    layout, ctor = initializer_fixture()
    monkeypatch.setattr(runtime_class_init, "is_init_wrapper", lambda runtime, target: target == INITIALIZE)
    load = {"wrong slot": "ldr x0, [x19, #8]", "clobbered": "ldr x0, [x9]",
            "hot mismatch": "ldr x1, [x19]", "writeback": "ldr x0, [x19], #8"}.get(obstruction, "ldr x0, [x19]")
    code = [*PROLOGUE, "adrp x19, #0x3000", "ldr x19, [x19]", "mov x9, x19", "ldr x0, [x19]",
            "ldr w8, [x0, #0xe0]", "cbnz w8, #0x1044", "bl #0x1400", load,
            "ldr x8, [x0, #0xb8]", "ldr w0, [x8]", *EPILOGUE]
    method = definition(result="int", inputs=())
    if obstruction:
        with pytest.raises(Gap, match="class guard reload"):
            lift(layout, code, method)
    else:
        lower, body = lift(layout, code, method)
        assert body == ["Example_T0.GreaClassInit.Run();", "var v1 = Example_T0.@__GreaStatic_0;", "return v1;"]
        assert "class-guard-reload" in lower.features
        assert lower.call_bindings[0]["initializer"] == ctor["index"]


@pytest.mark.parametrize("obstruction", [None, "cycle", "special", "finalizer", "interface"])
def test_plain_allocation_walks_closed_bases_with_actual_arguments(obstruction):
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.runtime_allocations import closed_generic_object, plain_ancestry
    from .test_runtime_allocations import GenericAllocationFixture

    layout = GenericAllocationFixture(cctor=False)
    layout.types[4]["parentTypeIndex"] = 8
    layout.assembly[4] = "Example"
    layout.names[4] = ("Example", "List")
    parent = ClosedReference(4, (0,))
    layout.types[0]["flags"] = 0x20 if obstruction == "interface" else 0
    if obstruction == "special":
        layout.assembly[0], layout.names[0] = "mscorlib", ("System", "Delegate")
    if obstruction == "finalizer":
        layout.types[0]["methodCount"] = 1
        layout.methods[0]["name"] = "Finalize"

    def generic_type(index, context):
        assert (index, context) == (8, parent)
        return parent if obstruction == "cycle" else 0

    layout.signature_registration = SimpleNamespace(
        parent=lambda owner: "object" if owner == 0 else 0, generic_type=generic_type)
    assert closed_generic_object(layout, parent) == (0 if obstruction is None else None)
    layout.signature_registration.parent = lambda owner: parent if owner == 1 else "object"
    assert plain_ancestry(layout, 1) == (obstruction is None)


@pytest.mark.parametrize("arm", ["storage", "join", "wrong-base", "wrong-join", "wrong-destination"])
def test_class_guard_rejoins_only_identical_hot_storage(monkeypatch, arm):
    from grea.recovery.code.arm64 import runtime_class_init
    from grea.recovery.code.arm64.layout import Gap
    from .test_methods import definition
    from .test_runtime_allocations import EPILOGUE, INITIALIZE, PROLOGUE, lift

    layout, _ = initializer_fixture()
    monkeypatch.setattr(runtime_class_init, "is_init_wrapper", lambda runtime, target: target == INITIALIZE)
    cold = ["ldr x0, [x19]", "ldr x8, [x0, #0xb8]"]
    if arm == "wrong-base":
        cold[1] = "ldr x8, [x1, #0xb8]"
    if arm == "wrong-destination":
        cold[1] = "ldr x9, [x0, #0xb8]"
    if arm in ("join", "wrong-join"):
        cold = ["b #0x1048" if arm == "join" else "b #0x1044", "mov w0, #1"]
    code = [*PROLOGUE, "adrp x19, #0x3000", "ldr x19, [x19]", "ldr x0, [x19]",
            "ldr x8, [x0, #0xb8]", "ldr w9, [x0, #0xe0]", "cbnz w9, #0x1048", "bl #0x1400",
            *cold, "mov w0, #7" if "join" in arm else "ldr w0, [x8]", *EPILOGUE]
    method = definition(result="int", inputs=())
    if arm.startswith("wrong"):
        with pytest.raises(Gap):
            lift(layout, code, method)
    else:
        lower, body = lift(layout, code, method)
        assert lower.call_bindings[0]["pc"] == 0x103c
        assert body[0] == "Example_T0.GreaClassInit.Run();"
        assert ("class-guard-static-reload" in lower.features) == (arm == "storage")


def test_outlined_class_guard_requires_exact_branch_and_runtime_anchor():
    from grea.recovery.code.arm64.image import RuntimeFunctions
    from grea.recovery.code.arm64.runtime_class_init import is_init_wrapper

    body = [("nop", "")] * 15
    body[5:8] = [("mov", "x22, x0"), ("ldr", "w8, [x22, #0xe0]!"), ("cbz", "w8, #0x3038")]
    body[13] = ("ret", "")
    code = {0x1000: (("ldr", "w8, [x0, #0xe0]"), ("cbz", "w8, #0x100c"), ("ret", ""), ("b", "#0x2000")),
            0x2000: (("b", "#0x3000"),), 0x3000: tuple(body)}
    runtime = SimpleNamespace(image=SimpleNamespace(extents=code, exception_tables={}), api=lambda name: 0x3000,
                              instructions=lambda addr, *args: code.get(addr, ()), destination=RuntimeFunctions.destination)
    assert is_init_wrapper(runtime, 0x1000)
    runtime.image.exception_tables[0x1000] = 1
    assert not is_init_wrapper(runtime, 0x1000)
    runtime.image.exception_tables.clear()
    code[0x2000] = (("b", "#0x3004"),)
    assert not is_init_wrapper(runtime, 0x1000)
    code[0x1000] = (("ldr", "w8, [x0, #0xe4]"), *code[0x1000][1:3], ("b", "#0x3000"))
    assert not is_init_wrapper(runtime, 0x1000)


def test_only_fresh_resolver_result_can_replace_the_guarded_class_load(monkeypatch):
    from grea.recovery.code.arm64 import runtime_class_init
    from grea.recovery.code.arm64.layout import Gap
    from .test_methods import definition
    from .test_runtime_allocations import EPILOGUE, INITIALIZE, PROLOGUE, lift

    layout, _ = initializer_fixture()
    monkeypatch.setattr(runtime_class_init, "is_init_wrapper", lambda runtime, addr: addr == INITIALIZE)
    ops = [PROLOGUE[0], *PROLOGUE[4:7]]
    suffix = ["bl #0x1400", "mov w0, #1", *EPILOGUE]
    method = definition(inputs=())
    lower, _ = lift(layout, [*ops, *suffix], method)
    resolver, init = lower.call_bindings
    assert resolver["runtime"] == "resolveMetadata" and init["resolverPc"] == resolver["pc"]
    assert resolver["metadataSlot"] == init["metadataSlot"] == SLOT
    with pytest.raises(Gap):
        lift(layout, [*ops, "mov x0, xzr", *suffix], method)
    with pytest.raises(Gap):
        lift(layout, [*ops, *PROLOGUE[4:6], "ldr x0, [x0]", *suffix], method)


@pytest.mark.parametrize("case", ["two", "got", "wrong slot", "clobbered", "wrong GOT"])
def test_cold_reloads_preserve_only_proven_class_slots(monkeypatch, case):
    from grea.recovery.code.arm64 import runtime_class_init
    from grea.recovery.code.arm64.layout import Gap
    from .test_methods import definition
    from .test_runtime_allocations import EPILOGUE, INITIALIZE, PROLOGUE, lift

    layout, _ = initializer_fixture()
    monkeypatch.setattr(runtime_class_init, "is_init_wrapper", lambda runtime, target: target == INITIALIZE)
    cold = ["ldr x0, [x19]", "ldr x9, [x19]"]
    if case == "wrong slot":
        cold[-1] = "ldr x9, [x19, #8]"
    if case == "clobbered":
        cold[-1] = "ldr x9, [x10]"
    if case in ("got", "wrong GOT"):
        cold = ["adrp x9, #0x3000", "ldr x9, [x9]" if case == "got" else "ldr x9, [x9, #0x10]",
                "ldr x9, [x9]"]
    code = [*PROLOGUE, "adrp x19, #0x3000", "ldr x19, [x19]", "mov x10, x19",
            "ldr x0, [x19]", "ldr x9, [x19]", "ldr w8, [x0, #0xe0]",
            f"cbnz w8, #{0x1044 + 4 * len(cold):#x}", "bl #0x1400", *cold,
            "ldr x8, [x9, #0xb8]", "ldr w0, [x8]", *EPILOGUE]
    if case in ("two", "got"):
        lower, body = lift(layout, code, definition(inputs=()))
        assert "class-guard-slot-reloads" in lower.features
        assert body == ["Example_T0.GreaClassInit.Run();", "var v1 = Example_T0.@__GreaStatic_0;", "return v1;"]
    else:
        with pytest.raises(Gap):
            lift(layout, code, definition(inputs=()))


@pytest.mark.parametrize("case", ["fresh", "stale", "recursive", "unbound", "different call", "null branch", "pair"])
def test_only_a_fresh_recheck_after_nonreentrant_completion_elides_cold_reloads(monkeypatch, case):
    from grea.recovery.code.arm64 import runtime_class_init
    from grea.recovery.code.arm64.global_lowering import RuntimeMetadata
    from grea.recovery.code.arm64.layout import Gap
    from grea.recovery.code.arm64.player_registration import PlayerRegistration
    from .test_methods import definition
    from .test_runtime_allocations import CONSTRUCT, EPILOGUE, INITIALIZE, PROLOGUE, lift

    layout, ctor = initializer_fixture()
    monkeypatch.setattr(runtime_class_init, "is_init_wrapper", lambda runtime, target: target == INITIALIZE)
    layout.signature_registration = PlayerRegistration(layout)
    layout.elf.extents = {CONSTRUCT: (CONSTRUCT, 8)}
    struct.pack_into("<II", layout.elf.data, CONSTRUCT, 0xd63f0100 if case == "recursive" else 0xd503201f, 0xd65f03c0)
    layout.globals.runtime.body = RuntimeMetadata(layout.globals).body
    code = [*PROLOGUE, "adrp x19, #0x3000", "ldr x19, [x19]", "ldr x0, [x19]",
            "ldr w20, [x0, #0xe0]", "ldr w8, [x0, #0xe0]", "cbnz w8, #0x1044", "bl #0x1400",
            "ldr x0, [x19]", "ldr x8, [x0, #0xb8]", "ldr w1, [x8]",
            "nop" if case == "stale" else "ldr w20, [x0, #0xe0]", "cbnz w20, #0x1064",
            "bl #0x1410" if case == "different call" else "bl #0x1400", "ldr x8, [x19]",
            "ldr x8, [x8, #0xb8]", "ldr w1, [x8]", "mov w0, w1", *EPILOGUE]
    targets = {} if case == "unbound" else {CONSTRUCT: ctor}
    if case == "null branch":
        code[-8] = "cbnz w20, #0x1068"
        code.insert(-3, "cbz x8, #0x106c")
    if case == "pair":
        code[-4] = "ldp w1, w2, [x8]"
    if case in ("fresh", "null branch", "pair"):
        lower, body = lift(layout, code, definition(inputs=()), targets=targets)
        assert "completed-class-recheck" in lower.features
        assert body == ["Example_T0.GreaClassInit.Run();", "var v1 = Example_T0.@__GreaStatic_0;", "return v1;"]
    else:
        with pytest.raises(Gap):
            lift(layout, code, definition(inputs=()), targets=targets)


@pytest.mark.parametrize("case", ["shared", "wrong target", "protected", "wrong slot", "wrong storage"])
def test_guard_follows_only_the_proven_cold_path(monkeypatch, case):
    from grea.recovery.code.arm64 import runtime_class_init
    from grea.recovery.code.arm64.layout import Gap
    from .test_methods import definition
    from .test_runtime_allocations import EPILOGUE, INITIALIZE, PROLOGUE, lift

    layout, _ = initializer_fixture()
    monkeypatch.setattr(runtime_class_init, "is_init_wrapper", lambda runtime, target: target == INITIALIZE)
    monkeypatch.setattr(runtime_class_init, "scalar_exception_escapes",
                        lambda elf, code, pos: case != "protected" or code[pos][1] != "bl")
    cold = ["b #0x1044", "mov x0, xzr", "bl #0x1400"]
    if case == "wrong target":
        cold[0] = "b #0x1040"
    if case in ("wrong slot", "wrong storage"):
        cold = ["bl #0x1400", "ldr x8, [x19, #8]" if case == "wrong slot" else "ldr x8, [x19]",
                "ldr x0, [x19]", "ldr x8, [x8, #0xb0]" if case == "wrong storage" else "ldr x8, [x8, #0xb8]"]
    code = [*PROLOGUE, "adrp x19, #0x3000", "ldr x19, [x19]", "ldr x0, [x19]",
            "ldr x8, [x0, #0xb8]", "ldr w9, [x0, #0xe0]", f"cbnz w9, #{0x103c + len(cold)*4:#x}",
            *cold, "mov w0, #7", *EPILOGUE]
    if case == "shared":
        lower, body = lift(layout, code, definition(inputs=()))
        assert lower.call_bindings[0]["pc"] == 0x1044
        assert "shared-class-init-call" in lower.features
        assert body[0] == "Example_T0.GreaClassInit.Run();"
    else:
        with pytest.raises(Gap):
            lift(layout, code, definition(inputs=()))


@pytest.mark.parametrize("case", ["overwrite", "wrong offset", "wrong slot", "wrong register"])
def test_guard_reuses_the_same_register_for_class_and_storage(monkeypatch, case):
    from grea.recovery.code.arm64 import runtime_class_init
    from grea.recovery.code.arm64.layout import Gap
    from .test_methods import definition
    from .test_runtime_allocations import EPILOGUE, INITIALIZE, PROLOGUE, lift

    layout, _ = initializer_fixture()
    monkeypatch.setattr(runtime_class_init, "is_init_wrapper", lambda runtime, target: target == INITIALIZE)
    code = [*PROLOGUE, "adrp x19, #0x3000", "ldr x19, [x19]", "ldr x0, [x19]",
            "ldr x8, [x0, #0xb8]", "ldr w9, [x0, #0xe0]", "cbnz w9, #0x1048", "bl #0x1400",
            "ldr x8, [x19, #8]" if case == "wrong slot" else "ldr x8, [x19]",
            "ldr x8, [x8, #0xb0]" if case == "wrong offset" else "ldr x8, [x8, #0xb8]",
            "ldr w0, [x0]" if case == "wrong register" else "ldr w0, [x8]", *EPILOGUE]
    if case != "overwrite":
        with pytest.raises(Gap):
            lift(layout, code, definition(inputs=()))
    else:
        lower, body = lift(layout, code, definition(inputs=()))
        assert "class-guard-slot-reloads" in lower.features
        assert body[:2] == ["Example_T0.GreaClassInit.Run();", "var v1 = Example_T0.@__GreaStatic_0;"]


def test_guard_reloads_only_an_unchanged_vector_length_or_spill():
    from grea.recovery.code.arm64.class_reloads import saved_loads
    from grea.recovery.code.arm64.frame import Frame
    from grea.recovery.code.arm64.lowering import Value

    frame = Frame()
    frame.adjust(-32)
    regs = dict(g19=Value("int[]", "a", 64, nonnull=True), g8=Value("int", "n", 32, length_of="a"))
    call = (4, "bl", "#0x100")
    load = (8, "ldr", "w8, [x19, #0x18]")
    assert saved_loads(None, [call, load], 1, regs, set(), frame) == (call, {"g8": regs["g8"]})
    regs["g19"] = Value("int[]", "b", 64, nonnull=True)
    assert saved_loads(None, [call, load], 1, regs, set(), frame) is None
    regs["v1"] = Value("float", "s", 32)
    block = [(0, "str", "q1, [sp]"), call, (8, "ldr", "q1, [sp]")]
    assert saved_loads(None, block, 1, regs, set(), frame) == (call, {"v1": regs["v1"]})
    assert not frame.slots
    frame.store_slot(-32, 8, regs["g19"])
    assert saved_loads(None, block, 1, regs, set(), frame) is None
