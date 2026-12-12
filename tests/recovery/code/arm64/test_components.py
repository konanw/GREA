import struct
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.components import cs_name, literal, literal_dispatch
from grea.recovery.code.arm64.layout import Gap
from grea.recovery.providers.player_layout import player_members, stage_player


@pytest.mark.parametrize("change",[None,"wrong-token","wrong-name","different-kind","new-slot"])
def test_own_and_engine_property_need_matching_records_and_virtual_slots(change):
    from grea.recovery.code.arm64.player_registration import PlayerRegistration,EngineProperty
    raw=bytearray(2*88+2*20)
    for owner in (0,1):
        struct.pack_into("<i",raw,88*owner+44,owner)
        struct.pack_into("<H",raw,88*owner+66,1)
        struct.pack_into("<IiiII",raw,176+20*owner,0,0,1,0,0x17000001)
    methods=[dict(index=i,declaringType=i//2,name=("get_Value","set_Value")[i%2],
                  flags=0x846 | (0x100 if i<2 else 0),slot=7+i%2,parameterCount=i%2,
                  returnTypeIndex=("int","void")[i%2]) for i in range(4)]
    if change=="wrong-token": struct.pack_into("<I",raw,212,0x06000001)
    if change=="wrong-name": methods[3]["name"]="set_Other"
    if change=="different-kind": methods[2]["returnTypeIndex"]="string"
    if change=="new-slot": methods[2]["flags"]|=256
    reg=PlayerRegistration.__new__(PlayerRegistration)
    reg.layout=SimpleNamespace(raw=raw,tables={19:(0,176),4:(176,40)},assembly={0:"UnityEngine.UI",1:"Sample"},
        types={t:dict(methodStart=2*t,methodCount=2,genericContainerIndex=-1) for t in (0,1)},methods=methods,
        string=lambda index:"Value",parameters=lambda m,resolve:iter([("int","value")] if m["parameterCount"] else []))
    reg.kind=lambda i:i
    reg.parent=lambda owner:0 if owner==1 else None
    reg.virtual_method=lambda owner,slot:methods[slot-7]
    if change in ("wrong-token","wrong-name","different-kind"):
        with pytest.raises(Gap): reg.engine_property(2)
    else:
        assert reg.engine_property(2)==(None if change=="new-slot" else EngineProperty("Value","int",2,3))


@pytest.mark.parametrize("change", [None, "shadow", "ambiguous", "wrong-offset", "wrong-width", "cycle"])
def test_inherited_engine_getter_reads_the_original_storage(change):
    from grea.recovery.code.arm64.layout import Field
    from grea.recovery.code.arm64.player_registration import EngineProperty, PlayerRegistration

    fields = [dict(name="m_Unknown" if change == "ambiguous" else "m_Value", typeIndex=0)]
    offsets = [{32: Field(0, 0, fields[0]["name"], "string", 32)}, {32: None} if change == "shadow" else {}]
    methods = [dict(index=i, name="get_" + name, flags=0x886, genericContainerIndex=-1, parameterCount=0)
               for i, name in enumerate(("legacyValue", "value"))]
    body = struct.pack("<II", 0xf9401400 if change == "wrong-offset" else 0xf9401000, 0xd65f03c0)
    reg = PlayerRegistration.__new__(PlayerRegistration)
    reg.layout = SimpleNamespace(field_map=offsets.__getitem__, assembly=["UnityEngine.UI", "Consumer"],
        types=[dict(methodStart=0, methodCount=2), {}], methods=methods, fields=fields,
        is_ref=lambda k: k == "string", scalar=lambda k: k, descriptor=lambda i: (0,1),
        method_address=lambda m: 64 + 8*m["index"], elf=SimpleNamespace(data=body*2, extents={64:(0,8),72:(8,8)}))
    reg.parent = lambda owner: 1 if change == "cycle" else 0 if owner == 1 else None
    reg.declared_property = lambda m: EngineProperty(m["name"][4:], "string", m["index"], None)
    binding = reg.external_field_read(1, 32, 4 if change == "wrong-width" else 8)
    assert binding == (None if change else (offsets[0][32], "value", 1, 72))


@pytest.mark.parametrize("native_offset", [82, 83])
def test_socket_connected_uses_the_matching_registered_byte_getter(native_offset):
    from grea.recovery.code.arm64.layout import Field
    from grea.recovery.code.arm64.player_registration import EngineProperty, PlayerRegistration

    field = Field(0, 0, "is_connected", "bool", 82)
    method = dict(index=0, name="get_Connected", flags=0x886, genericContainerIndex=-1, parameterCount=0)
    body = struct.pack("<II", 0x39400000 | native_offset << 10, 0xd65f03c0)
    registration = PlayerRegistration.__new__(PlayerRegistration)
    registration.layout = SimpleNamespace(
        field_map=lambda owner: {82: field}, assembly=["System"], names=[("System.Net.Sockets", "Socket")],
        types=[dict(methodStart=0, methodCount=1)], methods=[method], fields=[dict(name=field.name, typeIndex=0)],
        is_ref=lambda kind: False, scalar=lambda kind: kind, method_address=lambda callee: 64,
        elf=SimpleNamespace(data=body, extents={64: (0, 8)}),
    )
    registration.declared_property = lambda callee: EngineProperty("Connected", "bool", 0, None)
    expected = (field, "Connected", 0, 64) if native_offset == field.offset else None
    assert registration.external_field_read(0, field.offset, 1) == expected


def test_guarded_virtual_dispatch_only_admits_selected_original_overrides(monkeypatch):
    from grea.recovery.code.arm64 import player_calls
    from grea.recovery.code.arm64.player_registration import PlayerRegistration
    methods=[dict(index=i,declaringType=i,returnTypeIndex="void",flags=0x46,name="Run",slot=4,genericContainerIndex=-1) for i in range(4)]
    methods[3]["returnTypeIndex"]="int"
    reg=PlayerRegistration.__new__(PlayerRegistration)
    reg.layout=SimpleNamespace(types={i:dict(flags=0,genericContainerIndex=-1) for i in range(5)},
        is_ref=lambda tid:True,parameters=lambda m,resolve:[],method_address=lambda method:100+method["index"])
    reg.kind=lambda i:i
    reg.virtual_method=lambda tid,slot:methods[0 if tid==4 else tid]
    monkeypatch.setattr(player_calls,"accepts",lambda layout,tid,root:root==0)
    assert reg.exact_virtual_receivers(methods[0],{0,1,2,3,4},{0,1,3})=={0:0,1:1,4:0}


@pytest.mark.parametrize("fault", [None, "wrong-context", "float-argument"])
def test_closed_delegate_invocation_reads_reference_and_integer_abi_registers(fault):
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_calls import Operand
    from grea.recovery.code.arm64.player_collections import method_context_call

    kinds = ("string", "float" if fault == "float-argument" else "uint", "long")
    owner = ClosedReference(0, kinds)
    context = (12, 0, kinds, ())
    layout = SimpleNamespace(methods=[dict(declaringType=0, flags=6, name="Invoke", parameterCount=3, returnTypeIndex=0)],
                             names=[("System", "Action`3")], is_ref=lambda k: k == owner or k == "string",
                             parameters=lambda m, resolve: [(resolve(n), "arg") for n in (1, 2, 3)])
    registration = SimpleNamespace(delegate_invoke=lambda closed: 0 if closed == owner else None,
                                   generic_type=lambda index, closed: ("void", *closed.arguments)[index])
    registers = {"x0": Operand(owner, "listener"), "x1": Operand("string", "name"),
                 "w2": Operand("uint", "sequence", width=32), "x3": Operand("long", "ticks"),
                 "x4": Operand("frameworkInfo", data=context if fault != "wrong-context" else None)}
    flow = SimpleNamespace(layout=layout, registration=registration, lines=[], calls=[], regs={}, pc=100, eh=[],
                           read=registers.__getitem__, clobber=lambda: None)
    if fault:
        with pytest.raises(Gap):
            method_context_call(flow, context)
        assert not flow.lines and not flow.calls
    else:
        method_context_call(flow, context)
        assert flow.lines == ["listener(name, sequence, ticks);"]
        assert flow.calls == [dict(pc=100, method=0, contextMethodSpec=12, delegateInvoke=0)]


@pytest.mark.parametrize("member,assembly,component,lifecycle", [
    ("AddComponent", "UnityEngine.UI", True, False),
    ("AddComponent", "GameLogic", True, True),
    ("AddComponent", "GameLogic", True, False),
    ("AddComponent", "GameLogic", False, True),
    ("GetComponent", "GameLogic", False, False),
])
def test_inflated_component_construction_checks_type_and_player_lifecycle(monkeypatch, member, assembly, component, lifecycle):
    from grea.recovery.code.arm64 import player_calls
    from grea.recovery.code.arm64.player_calls import Operand
    from grea.recovery.code.arm64.player_collections import method_context_call

    context = (42, 0, (), (1,))
    method = dict(declaringType=0, flags=6, name=member, parameterCount=0, returnTypeIndex=9)
    layout = SimpleNamespace(methods=[method], names=[("UnityEngine", "GameObject"), ("Example", "ExampleComponent")],
                             assembly=["UnityEngine.CoreModule", assembly], is_ref=lambda kind: kind in (0, 1))
    registration = SimpleNamespace(unity_component=lambda kind: kind == 1 and component)
    registers = {"x0": Operand(0, "root"), "x1": Operand("frameworkInfo", data=context)}
    included = []
    flow = SimpleNamespace(layout=layout, registration=registration, regs={}, calls=[], pc=100, eh=[],
                           read=registers.__getitem__, include_reference=included.append, clobber=lambda: None,
                           local=Operand, construction_selected=lambda kind, callbacks: kind == 1 and callbacks and lifecycle)
    monkeypatch.setattr(player_calls, "result_type", lambda l, m, types: types[0])

    if member == "AddComponent" and not (component and (assembly == "UnityEngine.UI" or lifecycle)):
        with pytest.raises(Gap, match="component construction or lifecycle"):
            method_context_call(flow, context)
        assert not included and not flow.calls
    else:
        method_context_call(flow, context)
        assert included == [1]
        assert flow.regs["g0"] == Operand(1, f"root.{member}<global::Example.ExampleComponent>()")
        assert flow.calls == [dict(pc=100, method=0, contextMethodSpec=42)]


@pytest.mark.parametrize("query,parameters,result,supported", [
    ("GetComponentInParent", ("bool",), "element", True),
    ("GetComponentsInChildren", ("bool",), "array", True),
    ("GetComponentsInChildren", ("bool", "list"), "void", True),
    ("GetComponentsInChildren", ("bool", "other-list"), "void", False),
    ("GetComponentsInChildren", ("bool", "foreign-list"), "void", False),
    ("GetComponentsInChildren", ("bool", "list"), "array", False),
])
def test_unity_component_queries_require_the_registered_result_and_destination(monkeypatch, query, parameters, result, supported):
    from grea.recovery.code.arm64 import player_calls
    from grea.recovery.code.arm64.layout import ClosedReference, ReferenceVector

    kinds = {"element": 2, "array": ReferenceVector(2), "list": ClosedReference(1, (2,)),
             "other-list": ClosedReference(1, (3,)), "foreign-list": ClosedReference(4, (2,))}
    monkeypatch.setattr(player_calls, "method_type", lambda layout, method, arguments, kind, registration: kinds.get(kind, kind))
    layout = SimpleNamespace(
        assembly={0: "UnityEngine.CoreModule", 1: "mscorlib", 4: "Fixture"},
        names={0: ("UnityEngine", "Component"), 1: ("System.Collections.Generic", "List`1"),
               4: ("System.Collections.Generic", "List`1")},
        is_ref=lambda kind: kind == 2,
        parameters=lambda method, resolve: [(resolve(kind), "arg") for kind in parameters],
    )
    registration = SimpleNamespace(layout=layout)
    method = dict(declaringType=0, name=query, flags=6, returnTypeIndex=result)
    assert player_calls.unity_component_query(registration, method, (), (2,)) is supported


@pytest.mark.parametrize("fault", [None, "swapped-result", "foreign-formatter", "protected-call"])
def test_guid_formatter_requires_the_complete_spill_and_registered_targets(fault):
    from grea.recovery.code.arm64.player_calls import guid_string_wrapper

    start=0x100
    ops=[("sub","sp, sp, #0x20"),("str","x30, [sp, #0x10]"),("mov","x0, xzr"),("bl","#0x200"),
         ("stp","x1, x0, [sp]" if fault=="swapped-result" else "x0, x1, [sp]"),("mov","x0, sp"),
         ("mov","x1, xzr"),("bl","#0x300"),("ldr","x30, [sp, #0x10]"),("add","sp, sp, #0x20"),("ret","")]
    layout=SimpleNamespace(assembly={1:"mscorlib"},names={1:("System","Guid")},bits={1:1},kind=lambda index:index)
    caller=dict(flags=0x16,parameterCount=0,genericContainerIndex=-1,returnTypeIndex="string")
    targets={0x200:dict(caller,index=10,declaringType=1,name="NewGuid",returnTypeIndex=1),
             0x300:dict(caller,index=11,declaringType=2 if fault=="foreign-formatter" else 1,name="ToString",flags=6)}
    flow=SimpleNamespace(layout=layout,method=caller,eh=[(start,start+44)] if fault=="protected-call" else [],
                         spec=None,low=start,end=start+44,ins={start+4*i:op for i,op in enumerate(ops)},
                         targets=targets,lines=[],calls=[])
    assert guid_string_wrapper(flow) is (fault is None)
    if fault:
        assert not flow.lines and not flow.calls
    else:
        assert flow.lines==["return global::System.Guid.NewGuid().ToString();"]
        assert [(call["pc"],call["method"]) for call in flow.calls]==[(start+12,10),(start+28,11)]


@pytest.mark.parametrize("fault", [None, "body-call", "unbalanced-frame"])
def test_reference_guard_can_return_through_restored_stack_frame(fault):
    from grea.recovery.code.arm64.frame import PlayerFrame
    from grea.recovery.code.arm64.player_calls import Operand
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    flow.layout = SimpleNamespace(is_ref=lambda kind: kind == "object")
    flow.pc, flow.end = 0x130, 0x140
    flow.ins = {
        0x100: ("ldp", "x19, x30, [sp, #0x10]"),
        0x104: ("bl", "#0x900") if fault == "body-call"
            else ("add", f"sp, sp, #{0x10 if fault else 0x20:#x}"),
        0x108: ("ret", ""),
    }
    flow.frame, flow.regs, flow.lines, flow.return_kind = PlayerFrame(), {}, [], "void"
    flow.frame.adjust(-0x20)
    flow.frame.access("stp", "x19, x30, [sp, #0x10]", {}, lambda reg: reg, lambda reg: 64)
    predicate = Operand("object", "window")

    if fault == "unbalanced-frame":
        with pytest.raises(Gap, match="unbalanced return frame"):
            flow.early_return(predicate, "cbz", 0x100)
    else:
        assert flow.early_return(predicate, "cbz", 0x100) is (fault is None)
    assert flow.frame.sp == -0x20 and flow.pc == 0x130
    assert flow.lines == ([] if fault else ["if (object.ReferenceEquals(window, null))", "{", "    return;", "}"])


@pytest.mark.parametrize("left,right,predicate,expected", [(7,7,"eq","true"), (7,7,"ne","false"), (7,8,"eq",None)])
def test_comparison_proves_equal_registered_native_classes(left, right, predicate, expected):
    from grea.recovery.code.arm64.player_blocks import condition
    from grea.recovery.code.arm64.player_calls import Operand

    flow = SimpleNamespace(layout=SimpleNamespace(is_ref=lambda kind: False))
    flags = ("cmp", Operand("class", data=left), Operand("class", data=right), 64)
    if expected is None:
        with pytest.raises(Gap, match="expected an integral register"):
            condition(flow, flags, predicate)
    else:
        assert condition(flow, flags, predicate) == expected


@pytest.mark.parametrize("fault", [None, "context-read", "intermediate-effect", "different-tail"])
def test_parameterless_base_forwarder_requires_an_unread_context_and_exact_tail(monkeypatch, fault):
    from grea.recovery.code.arm64 import player_constructors as constructors
    from grea.recovery.code.arm64.player_calls import Operand

    bridge_pc, target = 0x100, 0x200
    derived = dict(index=2, declaringType=2, name=".ctor", flags=6, parameterCount=0)
    bridge = dict(derived, index=1, declaringType=1)
    base = dict(derived, index=0, declaringType=0)
    tail_pc = bridge_pc + (4 if fault == "intermediate-effect" else 0)
    tail_target = target + (4 if fault == "different-tail" else 0)
    tail = struct.pack("<I", 0x14000000 | ((tail_target - tail_pc) // 4))
    body = (bytes.fromhex("e8031faa") if fault == "intermediate-effect" else b"") + tail
    monkeypatch.setattr(constructors, "exact_body", lambda layout, address: body if address == bridge_pc else None)
    monkeypatch.setattr(constructors, "unused_constructor_context", lambda flow, address: fault != "context-read")
    layout = SimpleNamespace(types={1: dict(methodStart=1, methodCount=1)}, methods=[base, bridge, derived],
                             assembly={0: "Fixture"}, method_address=lambda method: bridge_pc)
    registration = SimpleNamespace(parent={2: 1, 1: 0, 0: "object"}.__getitem__)

    def unknown_register(name):
        raise Gap(f"unproven register {name}")

    flow = SimpleNamespace(method=derived, layout=layout, registration=registration, pc=0x80,
                           regs={"g0": Operand(2, "this")}, targets={target: base}, ins={0x80: ("b", "#0x200")},
                           allowed={0, 1, 2}, owners={0, 1, 2}, calls=[], read=unknown_register, clobber=lambda: None)
    if fault:
        with pytest.raises(Gap):
            constructors.base_call(flow, target)
        assert not flow.calls
    else:
        assert constructors.base_call(flow, target)
        assert flow.base_call == 0x80 and flow.calls == [dict(pc=0x80, method=0, target=target)]


@pytest.mark.parametrize("change", [None, "retry", "fence"])
def test_atomic_reference_helper_requires_exact_exclusive_loop(monkeypatch, change):
    from grea.recovery.code.arm64 import components
    from hashlib import sha256

    atomic = bytearray.fromhex("e80300aa00fd5fc81f0002eb8100005401fd09c889ffff35020000145f3f03d5bf3b03d5c0035fd6")
    if change == "retry":
        atomic[20:24] = bytes.fromhex("a9ffff35")
    if change == "fence":
        atomic[32:36] = bytes.fromhex("1f2003d5")
    bodies = {0x800: bytes(atomic)}
    digest = lambda body: sha256(body).hexdigest()
    rows = {"compareExchangeReference": {"rva": 0x800, "sha256": digest(atomic)}}
    for i, role in enumerate(("initializeMetadata", "classInit", "objectNew", "nullException"), 1):
        start = i * 0x100
        thunk = bytes.fromhex("fe0f1ff801000094" if role == "nullException" else "01000014")
        impl = bytes.fromhex("c0035fd6")
        bodies[start] = thunk
        bodies[start + len(thunk)] = impl
        rows[role] = {"rva": start, "sha256": digest(thunk), "implementationSha256": digest(impl)}
    monkeypatch.setattr(components, "exact_body", lambda layout, address: bodies[address])
    if change:
        with pytest.raises(ValueError, match="atomic reference"):
            components.checked_intrinsics(None, rows)
    else:
        assert components.checked_intrinsics(None, rows)["compareExchangeReference"] == 0x800


def packed(names):
    directory = 20 + sum(12+len(n) for n in names)
    return (b"UnityWebData1.0\0" + struct.pack("<I", directory)
            + b"".join(struct.pack("<III", directory+i, 1, len(n))+n for i,n in enumerate(names))
            + bytes(range(len(names))))


def test_typed_player_preserves_assembly_bytes_and_rejects_filename_aliases(tmp_path):
    names = [b"globalgamemanagers", b"Managed/Assembly.dll"]
    assert stage_player(packed(names), tmp_path/"Game_Data") == 2
    assert (tmp_path/"Game_Data/Managed/Assembly.dll").read_bytes() == b"\x01"
    for extra in (b"../bad", b"Managed/../x", b"/root", b"Managed/ASSEMBLY.dll", b"managed",
                  b"NUL.dat", b"sub\\file", b"bad.", b"Managed/Assembly.dll/extra"):
        with pytest.raises(ValueError):
            player_members(packed([*names, extra]))
    raw = bytearray(packed(names))
    struct.pack_into("<I",raw,20,0)
    with pytest.raises(ValueError):
        player_members(raw)


def test_literal_uses_bounded_length_and_component_names_work_with_unity_importer():
    static_callback=cs_name("<.cctor>b__12_3")
    assert static_callback != cs_name("<.ctor>b__12_3")
    assert static_callback != cs_name(static_callback)
    raw = struct.pack("<II", 3, 2) + b"xxa\x00b"
    layout = SimpleNamespace(raw=raw,tables=[(0,8),(8,5)])
    assert literal(layout,0) == "a\x00b"
    assert cs_name("Example") == "Example" and cs_name("event") == "@event"
    closure=["<>c","<>9","<>9__8_0","<.ctor>b__8_0","<Run>b__8_0","GreaCompiler_Closure"]
    assert len({cs_name(name) for name in closure})==len(closure)
    with pytest.raises(Gap):
        literal(layout,1)
    with pytest.raises(Gap):
        literal_dispatch(layout, [(0x1000,"b","")], {}, {})


def test_compiler_generated_local_function_names_keep_distinct_owner_and_function_parts():
    names = ["<Build_Battle>g__Wave|12_3", "<Build>g__Battle_Wave|12_3", "<Build_Battle>g__Wave|12_4"]
    translated = [cs_name(name) for name in names]
    assert translated == [
        "GreaCompiler_LocalFunction_12_Build_Battle_Wave_12_3",
        "GreaCompiler_LocalFunction_5_Build_Battle_Wave_12_3",
        "GreaCompiler_LocalFunction_12_Build_Battle_Wave_12_4",
    ]
    assert cs_name(translated[0]) != translated[0]


def test_managed_stack_keeps_overlapping_zero_bytes_and_rejects_partial_references():
    from grea.recovery.code.arm64.frame import PlayerFrame
    from grea.recovery.code.arm64.player_calls import Operand, number

    frame = PlayerFrame()
    frame.adjust(-32)
    frame.store(-24,4,number(0x12345678,32))
    frame.store(-21,4,number(0,32))
    assert frame.load(-24,4).data == 0x00345678
    assert frame.load(-21,4).data == 0
    before = frame.copy()
    frame.store(-16,8,Operand("string", "name"))
    assert (-16,8) not in before.slots
    with pytest.raises(Gap, match="partial overwrite"):
        frame.store(-15,1,number(0,8))
    assert frame.load(-16,8) == Operand("string", "name")
    with pytest.raises(Gap, match="outside frame"):
        before.store(-33,1,number(0,8))


def test_player_fallback_uses_only_an_exact_registered_reference_shared_method():
    from grea.recovery.code.arm64.player_registration import PlayerRegistration

    registration = PlayerRegistration(SimpleNamespace(elf=None, methods=[{"name":"Append"}],is_ref=lambda k:k=="string"))
    registration.specification = lambda spec: (0,-1,2)
    registration.instance_arguments = lambda i: {-1:(),1:("object",),2:("string",),3:("int",)}[i]
    registration.__dict__["generic_addresses"] = {7:0x9080}
    registration.__dict__["bodies"] = {0x9080:[(7,(0,-1,1))],0xa000:[(9,(0,-1,3))]}
    assert registration.generic_call(17,0x9080)==({"name":"Append"},(),("string",))
    with pytest.raises(Gap,match="canonical body"):
        registration.generic_call(17,0xa000)
    with pytest.raises(Gap,match="different native pointer"):
        registration.generic_call(7,0xa000)
    registration.specification = lambda spec: (0,2,-1)
    registration.__dict__["bodies"][0xb000] = [(5,(0,1,-1))]
    assert registration.generic_call(12,0xb000)==({"name":"Append"},("string",),())
    with pytest.raises(Gap,match="canonical body"):
        registration.generic_call(12,0x9080)


def test_exception_table_rejects_out_of_range_landing_pad():
    from grea.recovery.code.arm64.player_eh import protected_sites

    # LPStart omitted, signed PC-relative type entries, unsigned LEB site table.
    raw=bytes.fromhex("ff9c0e010400080a01")+bytes(16)
    class Elf:
        exception_tables={0x8000:0x9000}
        data=raw
        @staticmethod
        def offset(address,size):
            assert address==0x9000 and size<=len(raw)
            return 0

    assert protected_sites(Elf,0x8000,16)==[(0x8000,0x8008,0x800a,1)]
    with pytest.raises(Gap,match="range"):
        protected_sites(Elf,0x8000,8)
    Elf.exception_tables={0x8000:None}
    with pytest.raises(Gap,match="encoding"):
        protected_sites(Elf,0x8000,16)


def test_closed_static_layout_uses_reference_alignment_and_checks_registered_offsets():
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_registration import PlayerRegistration

    elf = SimpleNamespace(data=bytearray(64), pointer=lambda address: 32, offset=lambda address,size: address)
    layout = SimpleNamespace(elf=elf, types=[dict(fieldCount=2,fieldStart=0,flags=0)], offset_ptrs=0,
                             fields=[dict(index=0,name="ready",typeIndex=0),dict(index=1,name="instance",typeIndex=1)],
                             descriptor=lambda index:(0,0x10), is_ref=lambda kind:kind=="string")
    registration = PlayerRegistration(layout)
    registration.generic_type = lambda idx,closed: ("bool",closed.arguments[0])[idx]
    closed = ClosedReference(0,("string",))
    storage = registration.inflated_static_fields(closed)
    assert [(offset,field.name,field.kind) for offset,field in storage.items()] == [(0,"ready","bool"),(8,"instance","string")]
    for offset, error in ((-1,"thread-static"),(4,"conflicts")):
        struct.pack_into("<i",elf.data,36,offset)
        registration.inflated_static_fields.cache_clear()
        with pytest.raises(Gap,match=error):
            registration.inflated_static_fields(closed)


def test_early_return_checks_the_real_epilogue_without_mutating_fallthrough():
    from grea.recovery.code.arm64.frame import PlayerFrame
    from grea.recovery.code.arm64.player_calls import Operand
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = object.__new__(PlayerFlow)
    flow.ins = {32:("ldp","x19, x30, [sp], #0x10"),36:("ret","")}
    flow.pc,flow.end,flow.return_kind = 16,40,"void"
    flow.frame,flow.regs,flow.lines = PlayerFrame(),{},[]
    flow.frame.adjust(-16)
    flow.frame.slots={(-16,8):None,(-8,8):None}
    assert flow.early_return(Operand("bool","ready",width=32),"cbz",32)
    assert flow.lines==["if (!ready)","{","    return;","}"] and flow.frame.sp==-16 and flow.pc==16
    flow.ins[36]=("bl","#0x500")
    assert not flow.early_return(Operand("bool","ready",width=32),"cbz",32)
