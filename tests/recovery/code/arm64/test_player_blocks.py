from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.layout import Gap
from grea.recovery.code.arm64.player_blocks import live_inputs, word
from grea.recovery.code.arm64.player_calls import Operand
from grea.recovery.code.arm64.player_registration import compressed_integer


def test_byte_array_reference_accounts_for_the_native_payload_offset():
    from grea.recovery.code.arm64.player_calls import as_value

    layout = SimpleNamespace(is_ref=lambda kind: False)
    raw_pointer = Operand("primitiveElement", "slot", ("byte", 32))
    element_pointer = Operand("primitiveElement", "slot", ("byte", 0))
    assert as_value(layout, raw_pointer, "out byte") == "out slot.Item1[unchecked(slot.Item2 - 32)]"
    assert as_value(layout, element_pointer, "ref byte") == "ref slot.Item1[slot.Item2]"
    with pytest.raises(Gap):
        as_value(layout, raw_pointer, "out int")


@pytest.mark.parametrize("fault", [None, "missing-length", "different-byte", "offset-overwritten"])
def test_byte_copy_preserves_the_proven_payload_offset_on_both_arrays(fault):
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    graph = Blocks.__new__(Blocks)
    flow = graph.flow = PlayerFlow.__new__(PlayerFlow)
    flow.layout = SimpleNamespace(is_ref=lambda kind: kind == "byte[]")
    flow.regs = {"g8": Operand("ulong", "offset")}
    flow.ins = {
        100: ("ldr", "w11, [x9, #0x18]"), 104: ("sub", "x10, x8, #0x20"),
        108: ("cmp", "x10, x11"), 112: ("b.hs", "#0xc8"),
        116: ("cbz", "x0, #0xcc"), 120: ("ldr", "w11, [x0, #0x18]"),
        124: ("cmp", "x10, x11"), 128: ("b.hs", "#0xc8"),
        132: ("ldrb", "w9, [x9, x8]"), 136: ("sub", "x10, x8, #0x1f"),
        140: ("strb", "w9, [x0, x8]"),
    }
    if fault == "missing-length": flow.ins.pop(120)
    if fault == "different-byte": flow.ins[140] = ("strb", "w7, [x0, x8]")
    if fault == "offset-overwritten": flow.ins[136] = ("sub", "x8, x8, #0x1f")
    expected = "unchecked((long)(offset - 32UL))" if fault is None else None

    flow.pc = 132
    assert graph.byte_copy_index("x9", "x8", False) == expected
    flow.pc = 140
    assert graph.byte_copy_index("x0", "x8", True) == expected


@pytest.mark.parametrize("op,dest,field,accepted",[
    ("ldrb","w8","bool",True),("ldr","w8","int",True),("ldr","x8",4,True),
    ("ldr","w8","bool",False),("ldrb","w8","int",False),("ldr","w8","float",False),
    ("ldr","w21","int",False)])
def test_preindexed_field_load_preserves_exact_address_and_width(op,dest,field,accepted):
    from grea.recovery.code.arm64.player_flow import PlayerFlow
    flow=PlayerFlow.__new__(PlayerFlow)
    flow.regs={"g21":Operand(3,"record")}
    flow.eh=[]
    flow.helpers={}
    flow.layout=SimpleNamespace(is_ref=lambda k:k in (3,4),fields=[{"name":"value"}])
    flow.get_field=lambda obj,offset:(SimpleNamespace(index=0,kind=field),obj.text+".value")
    flow.loaded=lambda obj,offset,register,size:Operand(field,"record.value",width=max(32,8*size))
    flow.ins={100:(op,f"{dest}, [x21, #0x18]!")}
    if accepted:
        flow.region(100,104,0)
        assert flow.regs["g8"].text=="record.value"
        assert flow.regs["g21"]==Operand("fieldAddress","record",(3,field,"value"))
    else:
        with pytest.raises(Gap): flow.region(100,104,0)


@pytest.mark.parametrize("symbol,length,kind,expected",[
    ("memset",8,"float",True),("memset",6,"float",False),("memset",8,"object",False),("memcpy",8,"float",None)])
def test_zero_fill_requires_the_import_and_whole_scalar_fields(monkeypatch,symbol,length,kind,expected):
    from grea.recovery.code.arm64 import player_eh
    from grea.recovery.code.arm64.player_aggregates import clear_field_span
    from grea.recovery.code.arm64.player_calls import number
    monkeypatch.setattr(player_eh,"plt_name",lambda elf,decoder,target:symbol)
    start=Operand("managedAddress","this.a","int")
    flow=SimpleNamespace(regs={"g0":start,"g1":number(0,32),"g2":number(length,32)},fields=set(),lines=[],calls=[],pc=64,eh=[],
        this_addresses={start.text:(Operand(2,"this"),16)},clobber=lambda:None,
        layout=SimpleNamespace(elf=None,fields=[dict(name="a",typeIndex=0),dict(name="b",typeIndex=1)],
                               descriptor=lambda index:(index,6),is_ref=lambda value:value=="object"))
    fields={16:(SimpleNamespace(index=0,kind="int"),"this.a"),20:(SimpleNamespace(index=1,kind=kind),"this.b")}
    flow.get_field=lambda obj,at:fields[at]
    if expected:
        assert clear_field_span(flow,32)
        assert flow.lines==["this.a = default;","this.b = default;"] and flow.calls[0]["fields"]==[0,1]
        assert flow.regs["g0"]==start
    elif expected is False:
        with pytest.raises(Gap,match="memset"): clear_field_span(flow,32)
        assert not flow.lines and not flow.calls
    else:
        assert not clear_field_span(flow,32) and not flow.lines


def test_preindexed_reference_store_keeps_the_original_declaring_object():
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_flow import PlayerFlow
    flow=PlayerFlow.__new__(PlayerFlow)
    kind=ClosedReference(7,("string",))
    flow.regs={"g21":Operand(3,"owner"),"g20":Operand(kind,"items")}
    flow.eh=[]
    flow.helpers={}
    flow.layout=SimpleNamespace(is_ref=lambda k:k in (3,kind),fields=[{"name":"items"}])
    flow.get_field=lambda obj,offset:(SimpleNamespace(index=0,kind=kind),obj.text+".items")
    writes=[]
    flow.write=lambda *args:writes.append(args)
    flow.ins={100:("str","x20, [x21, #0x10]!")}
    flow.region(100,104,0)
    assert writes==[(Operand(3,"owner"),16,8,Operand(kind,"items"))]
    assert flow.regs["g21"]==Operand("fieldAddress","owner",(3,kind,"items"))


@pytest.mark.parametrize("kind", ["int", "uint"])
def test_preindexed_word_store_keeps_the_original_field_address(kind):
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    owner = Operand(3, "record")
    value = Operand(kind, "nextValue", width=32)
    flow.regs = {"g21": owner, "g20": value}
    flow.ins = {100: ("str", "w20, [x21, #0x10]!")}
    flow.helpers, flow.eh = {}, []
    flow.layout = SimpleNamespace(is_ref=lambda k: k == 3, fields=[{"name": "value"}])
    flow.get_field = lambda obj, offset: (SimpleNamespace(index=0, kind=kind), obj.text + ".value")
    writes = []
    flow.write = lambda *args: writes.append(args)
    flow.region(100, 104, 0)
    assert writes == [(owner, 16, 4, value)]
    assert flow.regs["g21"] == Operand("fieldAddress", "record", (3, kind, "value"))


def test_preindexed_field_address_reads_a_registered_neighbor():
    from grea.recovery.code.arm64.layout import Field
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    flow.layout = SimpleNamespace(fields=[dict(name="position")], field_map=lambda owner: {24: Field(0, owner, "position", "int", 24)})
    read = flow.loaded
    reads = []
    flow.loaded = lambda *args: reads.append(args)
    read(Operand("fieldAddress", "buffer", (2, "int", "position")), 4, "w9", 4)
    read(Operand("fieldAddress", "buffer", (2, "int", "position")), 0, "x9", 8)
    assert reads == [(Operand(2, "buffer"), 28, "w9", 4), (Operand(2, "buffer"), 24, "x9", 8)]
    with pytest.raises(Gap, match="no unique registered field"):
        read(Operand("fieldAddress", "buffer", (2, "uint", "position")), 4, "w9", 4)
    assert len(reads) == 2


def test_pair_store_spacing_uses_the_source_register_width():
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    owner = Operand(3, "record")
    first = Operand("int", "fieldValue", width=32)
    flow.regs = {"g8": owner, "g9": first}
    flow.ins = {100: ("stp", "w9, wzr, [x8, #0x20]")}
    flow.helpers, flow.eh = {}, []
    writes = []
    flow.write = lambda *args: writes.append(args)
    flow.region(100, 104, 0)
    assert writes == [(owner, 32, 4, first), (owner, 36, 4, number(0, 32))]


@pytest.mark.parametrize("next_store, matches", [
    ("wzr, [x20, #0x20]", True),
    ("wzr, [x20, #0x24]", False),
    ("wzr, [x21, #0x20]", False),
])
def test_inlined_base_word_store_must_be_overwritten_on_the_same_receiver(next_store, matches):
    from grea.recovery.code.arm64.layout import Field
    from grea.recovery.code.arm64.player_constructors import overwritten_base_word_store

    parent, target = 2, 0x400
    receiver = Operand(3, "this")
    registers = {"x0": receiver, "x20": receiver, "x21": Operand(3, "other")}
    flow = SimpleNamespace(
        pc=0x100, lines=[], split_paths=False, eh=[],
        ins={0x100: ("bl", "#0x400"), 0x104: ("str", next_store)},
        registration=SimpleNamespace(parent=lambda kind: "object"), has_static_ctor=lambda kind: None,
        layout=SimpleNamespace(field_map=lambda kind: {32: Field(0, parent, "slot", "int", 32)}, scalar=lambda kind: kind),
        read=registers.__getitem__,
    )
    base = [
        ("stp", "x19, x30, [sp, #-0x10]!"), ("mov", "x1, xzr"), ("mov", "x19, x0"), ("bl", "#0x400"),
        ("mov", "w8, #-1"), ("str", "w8, [x19, #0x20]"), ("ldp", "x19, x30, [sp], #0x10"), ("ret", ""),
    ]

    assert overwritten_base_word_store(flow, parent, target, base) == matches


def test_backing_field_address_allows_loads_and_stores_but_rejects_managed_refs():
    from grea.recovery.code.arm64.layout import Field
    from grea.recovery.code.arm64.player_calls import as_value
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    flow.regs = {"g0": Operand(2, "owner")}
    flow.ins = {100: ("ldr", "w8, [x0, #0x18]!")}
    flow.helpers, flow.eh = {}, []
    flow.layout = SimpleNamespace(fields=[dict(name="<Index>k__BackingField")], is_ref=lambda kind: kind == 2)
    flow.get_field = lambda base, offset: (Field(0, 2, "Index", "int", 24), "owner.Index")
    flow.loaded = lambda base, offset, dest, size: Operand("int", "owner.Index", width=32)
    flow.region(100, 104, 0)
    source = flow.regs["g0"]
    assert source == Operand("propertyAddress", "owner", (2, 24))
    assert flow.regs["g8"] == Operand("int", "owner.Index", width=32)
    write = flow.write
    writes = []
    flow.write = lambda *args: writes.append(args)
    value = Operand("int", "nextIndex", width=32)
    write(source, 0, 4, value)
    assert writes == [(Operand(2, "owner"), 24, 4, value)]
    with pytest.raises(Gap):
        as_value(flow.layout, source, "ref int")


def test_register_alias_of_a_private_stack_slot_preserves_the_stored_value():
    from grea.recovery.code.arm64.frame import PlayerFrame
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    flow.frame = PlayerFrame()
    flow.frame.adjust(-32)
    value = number(0x03709512, 32)
    flow.frame.store(-20, 4, value)
    assert flow.loaded(Operand("stack", data=-24), 4, "w8", 4) == value


@pytest.mark.parametrize("already_initialized", [True, False])
def test_metadata_resolver_produces_a_value_without_assuming_later_slot_loads(already_initialized):
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    slot = Operand("slot", data=(1024, 1, 17))
    flow.regs = {"g0": slot, "g2": Operand("string", "clobbered")}
    flow.ins = {100: ("bl", "#0x900")}
    flow.helpers, flow.eh, flow.calls = {"resolveMetadata": 0x900}, [], []
    flow.targets = {}
    flow.guards = {1024} if already_initialized else set()

    def read(source, offset, dest, size):
        assert (source, offset, dest, size) == (slot, 0, "x0", 8)
        assert 1024 in flow.guards
        return Operand("class", data=17)

    flow.loaded = read
    flow.region(100, 104, 0)
    assert flow.regs == {"g0": Operand("class", data=17)}
    assert (1024 in flow.guards) == already_initialized
    assert flow.calls == [{"pc": 100, "target": 0x900, "runtimeHelper": "resolveMetadata", "metadataSlot": 1024}]


@pytest.mark.parametrize("offset", ["8", "0x8"])
def test_paired_static_register_store_accepts_capstone_small_displacements(offset):
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    target = Operand("static", data=2)
    value = Operand("string", "text")
    flow.regs = {"g8": target, "g9": value}
    flow.ins = {100: ("stp", f"x9, x9, [x8, #{offset}]")}
    flow.eh, flow.helpers = [], {}
    writes = []
    flow.write = lambda *args: writes.append(args)
    flow.region(100, 104, 0)
    assert writes == [(target, 8, 8, value), (target, 16, 8, value)]


@pytest.mark.parametrize("address_known", [True, False])
def test_paired_float_register_store_requires_a_proven_field_address(address_known):
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    address = Operand("managedAddress", "this.duration", "float")
    left, right = number(0x3f80000040000000, 64), number(0x42200000c2200000, 64)
    flow.regs = {"g8": address, "v0": left, "v1": right}
    flow.ins = {100: ("stp", "d0, d1, [x8]")}
    flow.eh, flow.helpers = [], {}
    flow.this_addresses = {address.text: (Operand(1, "this"), 28)} if address_known else {}
    writes = []
    flow.write = lambda *args: writes.append(args)
    if address_known:
        flow.region(100, 104, 0)
        assert writes == [(address, 0, 8, left), (address, 8, 8, right)]
    else:
        with pytest.raises(Gap, match="unsupported pair store"):
            flow.region(100, 104, 0)
        assert writes == []


def test_fixed_offset_array_store_uses_the_registered_element_width():
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    flow.layout = SimpleNamespace(is_ref=lambda _: False)
    flow.lines = []
    flow.write(Operand("int[]", "scratch"), 36, 4, number(-17, 32))
    assert flow.lines == ["scratch[1] = -17;"]


def test_wide_byte_array_store_writes_native_little_endian_bits():
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    flow.lines = []
    flow.write(Operand("byte[]", "scratch"), 35, 4, number(-17, 32))
    assert flow.lines == [
        "global::System.Buffers.Binary.BinaryPrimitives.WriteUInt32LittleEndian("
        "new global::System.Span<byte>(scratch, 3, 4), 4294967279u);"
    ]


def test_conditional_native_address_is_dereferenced_on_only_the_selected_path():
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    literal = Operand("slot", data=(1000, 5, 3))
    field = Operand("fieldAddress", "owner", (2, "string", "Value"))
    flow.regs = {"g0": Operand(2, "owner"), "g1": literal, "g2": field}
    flow.layout = SimpleNamespace(is_ref=lambda kind: kind in (2, "object"))
    flow.ins = {100: ("cmp", "x0, #0"), 104: ("csel", "x8, x1, x2, eq"),
                108: ("ldr", "x0, [x8]")}
    flow.eh, flow.helpers = [], {}
    blocks = Blocks.__new__(Blocks)
    blocks.flow, blocks.live, blocks.labels = flow, {}, set()

    def check_condition(expression, taken, fall, select):
        assert "ReferenceEquals" in expression and taken == fall == 108
        select(True)
        assert flow.regs["g8"] == literal
        select(False)
        assert flow.regs["g8"] == field

    blocks.conditional_edge = check_condition
    blocks.body(100)


@pytest.mark.parametrize("kind", ["objectVtable", "virtualCode", "virtualInfo"])
def test_conditional_preserves_native_virtual_operands_by_splitting_paths(kind):
    from grea.recovery.code.arm64.frame import PlayerFrame
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    flow.layout = SimpleNamespace(is_ref=lambda _: False)
    flow.pc, flow.end, flow.split_paths = 0x100, 0x130, False
    flow.ins = {0x10c: ("b", "#0x120")}
    flow.frame = PlayerFrame()
    flow.regs, flow.lines, flow.guards = {}, [], set()

    def branch(first, end, depth):
        flow.regs["g3"] = Operand(kind, "receiver", data=first)
        return 0x120

    flow.region = branch
    with pytest.raises(Gap, match="conditional arms reach different continuations"):
        flow.conditional(Operand("bool", "enabled", width=32), "cbnz", 0x110, 0)
    assert not flow.lines


@pytest.mark.parametrize("condition,bounded", [("ls", 128), ("hi", 108), ("le", None)])
def test_unsigned_jump_table_bound_follows_only_the_checked_edge(condition, bounded):
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    flow.regs = {"g8": Operand("uint", "selector", width=32)}
    flow.layout = SimpleNamespace(is_ref=lambda _: False)
    flow.ins = {100: ("cmp", "w8, #0xa"), 104: (f"b.{condition}", "#0x80")}
    flow.eh, flow.helpers, flow.lines = [], {}, []
    blocks = Blocks.__new__(Blocks)
    blocks.flow, blocks.live, blocks.labels = flow, {}, set()
    bounds = {}
    blocks.edge = lambda pc: bounds.update({pc: flow.regs["g8"].data})
    blocks.body(100)
    assert bounds == {pc: ("bound", 10) if pc == bounded else None for pc in (128, 108)}


@pytest.mark.parametrize("operation,kind,different", [("ldrb", "bool", "byte"), ("ldr", "int", "uint"),
                                                        ("ldr", "uint", "byte")])
def test_conditional_scalar_load_keeps_both_registered_fields(operation, kind, different):
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_calls import number

    holder = Operand(1, "holder")
    first = SimpleNamespace(kind=kind, index=1)
    second = SimpleNamespace(kind=kind, index=2)
    second_offset = 0x22 if operation == "ldrb" else 0x24
    fields = {0x20: (first, "holder.first"), second_offset: (second, "holder.second")}
    flow = SimpleNamespace(
        regs={"g0": holder}, fields=set(), layout=SimpleNamespace(is_ref=lambda kind: kind == 1),
        read={"x0": holder}.__getitem__, get_field=lambda receiver, offset: fields[offset],
        local=lambda kind, expression: Operand(kind, expression, width=32),
    )
    blocks = Blocks.__new__(Blocks)
    blocks.flow, blocks.live = flow, {}
    left, right = number(0x20, 64), number(second_offset, 64)

    assert blocks.selected_field_load("x8", operation, "w8, [x0, x8]", "takeFirst", left, right, 0x100)
    assert flow.regs["g8"] == Operand(kind, "(takeFirst ? holder.first : holder.second)", width=32)
    assert flow.fields == {1, 2}

    second.kind = different
    assert not blocks.selected_field_load("x8", operation, "w9, [x0, x8]", "takeFirst", left, right, 0x100)
    assert "g9" not in flow.regs


def test_dictionary_try_get_value_projects_only_an_exact_reference_field():
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_collections import framework_member

    owner = ClosedReference(1, ("string", 2))
    layout = SimpleNamespace(
        assembly={1: "mscorlib"},
        names={1: ("System.Collections.Generic", "Dictionary`2")},
        is_ref=lambda kind: kind in (owner, "string", 2),
        parameters=lambda method, resolve: [(resolve(10), "key"), (resolve(11), "value")],
        descriptor={10: (20, 0x130000), 11: (21, 0x20130002)}.__getitem__,
        kind=lambda _: "bool",
    )
    registers = {
        "x0": Operand(owner, "cache"),
        "x1": Operand("string", "key"),
        "x2": Operand("fieldAddress", "holder", (3, 2, "entry")),
    }
    flow = SimpleNamespace(
        layout=layout, registration=SimpleNamespace(generic_parameters=lambda _: (20, (20, 21))),
        pc=0x100, eh=[], regs={}, calls=[], read=registers.__getitem__, clobber=lambda: None,
        local=lambda kind, expression: Operand(kind, expression, width=32),
    )
    method = dict(index=4, name="TryGetValue", flags=6, parameterCount=2, returnTypeIndex=0)
    assert framework_member(flow, 0x200, method, owner, 5)
    assert flow.regs["g0"] == Operand("bool", "cache.TryGetValue(key, out holder.entry)", width=32)
    assert flow.calls == [dict(pc=0x100, method=4, methodSpec=5, target=0x200)]

    registers["x2"] = Operand("fieldAddress", "holder", (3, "string", "entry"))
    with pytest.raises(Gap, match="exact registered type"):
        framework_member(flow, 0x200, method, owner, 5)
    assert len(flow.calls) == 1


@pytest.mark.parametrize(("scalar", "size"), [("byte", 1), ("int", 4), ("ulong", 8)])
def test_dictionary_try_get_value_preserves_enum_type_and_stack_width(scalar, size):
    from grea.recovery.code.arm64.frame import PlayerFrame
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_collections import framework_member

    owner = ClosedReference(1, ("string", 2))
    layout = SimpleNamespace(
        assembly={1: "mscorlib", 2: "Example"},
        names={1: ("System.Collections.Generic", "Dictionary`2"), 2: ("Example", "State")},
        is_ref=lambda kind: kind in (owner, "string"),
        scalar=lambda _: scalar,
        bits={2: 3},
        parameters=lambda method, resolve: [(resolve(10), "key"), (resolve(11), "value")],
        descriptor={10: (20, 0x130000), 11: (21, 0x20130002)}.__getitem__,
        kind=lambda _: "bool",
    )
    registers = {"x0": Operand(owner, "cache"), "x1": Operand("string", "key"),
                 "x2": Operand("stack", data=-size)}
    frame = PlayerFrame()
    frame.adjust(-16)
    flow = SimpleNamespace(
        layout=layout, registration=SimpleNamespace(generic_parameters=lambda _: (20, ("TKey", "TValue"))),
        pc=0x100, eh=[], counter=0, frame=frame, regs={}, calls=[], read=registers.__getitem__,
        clobber=lambda: None, local=lambda kind, expression: Operand(kind, expression, width=32),
    )
    method = dict(index=4, name="TryGetValue", flags=6, parameterCount=2, returnTypeIndex=0)
    assert framework_member(flow, 0x200, method, owner, 5)
    assert flow.regs["g0"].text == "cache.TryGetValue(key, out global::Example.State nativeValue1)"
    assert frame.slots == {(-size, size): Operand(2, "nativeValue1", width=max(32, size * 8))}


@pytest.mark.parametrize("same_length", [True, False])
def test_header_relative_byte_load_requires_the_matching_array_bound(same_length):
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    flow.pc = 116
    flow.regs = {"g8": Operand("byte[]", "packet"), "g21": Operand("ulong", "offset")}
    flow.ins = {100: ("ldr", "w9, [x8, #0x18]"), 104: ("sub", "x10, x21, #0x20"),
                108: ("cmp", "x10, x9" if same_length else "x10, x7"), 112: ("b.hs", "#0x200")}
    flow.local = lambda kind, text: Operand(kind, text, width=32)
    blocks = Blocks.__new__(Blocks)
    blocks.flow = flow
    if same_length:
        assert blocks.arithmetic("ldrb", ["w1", "[x8", "x21]"])
        assert flow.regs["g1"].text == "packet[unchecked((long)(offset - 32UL))]"
    else:
        with pytest.raises(Gap, match="offset relative to the object header"):
            blocks.arithmetic("ldrb", ["w1", "[x8", "x21]"])


@pytest.mark.parametrize("reg,width,lsb,count,expected",[
    ("x",64,32,32,0x7654321089abcdef),("w",32,4,8,0x89abc10f),("x",64,0,64,0xfedcba9876543210)])
def test_bitfield_insert_preserves_destination_bits_and_uses_low_source_bits(reg,width,lsb,count,expected):
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_flow import PlayerFlow
    f=PlayerFlow.__new__(PlayerFlow)
    f.regs={"g0":number(0x1234567889abcdef,width),"g1":number(0xfedcba9876543210,width)}
    graph=Blocks.__new__(Blocks)
    graph.flow=f
    assert graph.arithmetic("bfi",[reg+"0",reg+"1",f"#{lsb}",f"#{count}"])
    assert f.regs["g0"]==number(expected,width)
    with pytest.raises(Gap,match="range"): graph.arithmetic("bfi",[reg+"0",reg+"1",f"#{width-1}","#2"])


def test_packed_integer_lanes_and_callee_saved_low_half():
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_flow import PlayerFlow
    graph=Blocks.__new__(Blocks)
    graph.labels={108}
    graph.edge=lambda address:None
    flow=PlayerFlow.__new__(PlayerFlow)
    flow.regs={"v8":number(0xffffffff_ffffffff,128),"v9":number(1,128)}
    flow.ins={100:("add","v8.2s, v8.2s, v9.2s"),104:("smov","x1, v8.s[1]"),108:("ret","")}
    graph.flow=flow
    graph.body(100)
    assert flow.regs["v8"].data==0xffffffff_00000000 and flow.regs["g1"]==number(-1,64)
    flow.regs.update(v8=number((1<<128)-1,128),v16=number(10,64))
    flow.clobber()
    assert flow.regs["v8"]==number(-1,64) and "v16" not in flow.regs
    flow.ins[104]=("smov","x1, v8.s[2]")
    with pytest.raises(Gap,match="unbound signed SIMD lane"): graph.body(104)


def test_packed_reciprocals_convert_two_signed_words_without_reordering():
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    flow.layout = SimpleNamespace(is_ref=lambda _: False)
    flow.regs = {"v0": number(-1, 32), "g0": Operand("int", "height", width=32)}
    flow.ins = {100: ("mov", "v0.s[1], w0"), 104: ("scvtf", "v0.2s, v0.2s"),
                108: ("fmov", "v1.2s, #1.00000000"), 112: ("fdiv", "v0.2s, v1.2s, v0.2s"),
                116: ("ret", "")}
    flow.counter, flow.lines = 0, []
    blocks = Blocks.__new__(Blocks)
    blocks.flow, blocks.labels, blocks.edge = flow, {116}, lambda address: None

    blocks.body(100)
    assert flow.regs["v0"] == Operand("ulong", "nativeValue3", ("adjacent32", "float", "float"), 64)
    assert flow.lines[0] == "ulong nativeValue1 = ((ulong)(4294967295u) | ((ulong)(unchecked((uint)(height))) << 32));"
    assert flow.lines[1].count("(float)unchecked((int)") == 2
    assert "(uint)(nativeValue1 >> 32)" in flow.lines[1]
    assert flow.lines[2].count("1065353216u") == 2
    assert flow.lines[2].count(" / ") == 2
    assert "(uint)(nativeValue2 >> 32)" in flow.lines[2]


def test_simd_lane_store_keeps_only_the_selected_word_of_a_field_pair():
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    slot = Operand("fieldAddress", "record", (3, "int", "word"))
    flow.regs = {"v0": Operand("ulong", "packed", ("adjacent32", "int", "int"), 64), "g8": slot}
    flow.ins = {100: ("st1", "{v0.s}[1], [x8]"), 104: ("ret", "")}
    writes = []
    flow.write = lambda *args: writes.append(args)
    graph = Blocks.__new__(Blocks)
    graph.flow, graph.labels, graph.edge = flow, {104}, lambda address: None
    graph.body(100)
    assert writes == [(slot, 0, 4, Operand("uint", "unchecked((uint)(packed >> 32))", width=32))]
    flow.regs["g8"] = Operand("managedAddress", "record.wide", "long")
    with pytest.raises(Gap, match="destination width"):
        graph.body(100)


def test_bit_clear_preserves_a_boolean_operand_for_managed_calls():
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_calls import as_value
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    flow.layout = SimpleNamespace(is_ref=lambda kind: False)
    flow.regs = {"g0": Operand("bool", "enabled", width=32), "g1": Operand("uint", "mask", width=32)}
    flow.lines, flow.counter = [], 0
    graph = Blocks.__new__(Blocks)
    graph.flow = flow
    assert graph.arithmetic("bic", ["w2", "w0", "w1"])
    assert as_value(flow.layout, flow.read("w2"), "bool") == "(nativeValue1 != 0)"
    assert graph.arithmetic("bic", ["w2", "w1", "w0"])
    with pytest.raises(Gap):
        as_value(flow.layout, flow.read("w2"), "bool")


@pytest.mark.parametrize("prefix, kind, width", [("w", "uint", 32), ("x", "ulong", 64)])
def test_or_with_complement_keeps_the_register_width(prefix, kind, width):
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    flow.layout = SimpleNamespace(is_ref=lambda k: False)
    flow.regs = {"g0": Operand(kind, "left", width=width), "g1": Operand(kind, "right", width=width)}
    flow.lines, flow.counter = [], 0
    graph = Blocks.__new__(Blocks)
    graph.flow = flow
    assert graph.arithmetic("orn", [prefix + str(index) for index in (2, 0, 1)])
    assert flow.lines == [f"{kind} nativeValue1 = unchecked(left | ~(right));"]
    assert flow.regs["g2"] == Operand(kind, "nativeValue1", width=width)


@pytest.mark.parametrize("lane",[0, 0xffffffffffffffff, 0x00ff0000ff00ff00, 0x0100, 1<<64])
def test_doubleword_movi_duplicates_an_encodable_mask(lane):
    from grea.recovery.code.arm64.player_flow import PlayerFlow
    flow=PlayerFlow.__new__(PlayerFlow)
    flow.regs={}
    flow.eh=[]
    flow.helpers={}
    flow.ins={100:("movi",f"v7.2d, #{lane:#x}")}
    if lane in (0x0100,1<<64):
        with pytest.raises(Gap,match="byte mask"): flow.region(100,104,0)
    else:
        flow.region(100,104,0)
        assert flow.regs["v7"]==Operand("bits",data=lane|(lane<<64),width=128)
        assert flow.read("d7").data==lane


@pytest.mark.parametrize("known", [True, False])
def test_doubleword_dup_preserves_both_constant_lanes(known):
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    word = 0x0FEDCBA987654321
    flow.regs = {"g8": number(word, 64) if known else Operand("ulong", "input", width=64)}
    flow.eh, flow.helpers = [], {}
    flow.ins = {0x100: ("dup", "v7.2d, x8")}

    if not known:
        with pytest.raises(Gap, match="constant duplicated vector lanes"):
            flow.region(0x100, 0x104, 0)
    else:
        flow.region(0x100, 0x104, 0)
        assert flow.read("q7") == number(word | word << 64, 128)


@pytest.mark.parametrize("register,width,suffix", [("w",32,"u"),("x",64,"UL")])
def test_conditional_negation_uses_unsigned_flags_and_wraps_at_register_width(register,width,suffix):
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_flow import PlayerFlow
    graph=Blocks.__new__(Blocks)
    flow=graph.flow=PlayerFlow.__new__(PlayerFlow)
    limit=1<<(width-1)
    flow.regs={"g1":number(limit,width),"g2":number(1,width)}
    flow.layout=SimpleNamespace(is_ref=lambda kind:False)
    flow.lines=[]
    flow.counter=0
    flow.ins={100:("cmp",f"{register}1, {register}2"),104:("cneg",f"{register}0, {register}1, lo"),108:("ret","")}
    graph.labels={108}
    graph.edge=lambda address:None
    graph.body(100)
    source=f"{limit}{suffix}"
    kind="uint" if width==32 else "ulong"
    assert flow.regs["g0"].kind==kind
    assert flow.lines==[f"{kind} nativeValue1 = (({source} < 1{suffix}) ? unchecked(0{suffix} - {source}) : {source});"]


@pytest.mark.parametrize(("register", "kind", "width", "suffix"), [("w", "uint", 32, "u"), ("x", "ulong", 64, "UL")])
@pytest.mark.parametrize("operation", ["csinv", "cinv"])
def test_conditional_invert_preserves_arm64_operand_order_and_width(register, kind, width, suffix, operation):
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    flow.regs = {"g1": number(3, width), "g2": number(2, width)}
    flow.layout = SimpleNamespace(is_ref=lambda _: False)
    flow.lines, flow.counter = [], 0
    operands = f"{register}0, {register}1, " + (f"{register}zr, " if operation == "csinv" else "")
    flow.ins = {100: ("cmp", f"{register}1, {register}2"),
                104: (operation, operands + "ne"), 108: ("ret", "")}
    graph = Blocks.__new__(Blocks)
    graph.flow, graph.labels, graph.edge = flow, {108}, lambda _: None
    graph.body(100)

    left = "3" + suffix
    yes, no = (left, f"~(0{suffix})") if operation == "csinv" else (f"~({left})", left)
    assert flow.lines == [f"{kind} nativeValue1 = (({left} != 2{suffix}) ? {yes} : {no});"]
    assert flow.regs["g0"] == Operand(kind, "nativeValue1", width=width)


@pytest.mark.parametrize("register,width,suffix", [("w", 32, "u"), ("x", 64, "UL")])
def test_compare_immediate_keeps_the_encoded_twelve_bit_shift(register, width, suffix):
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    graph = Blocks.__new__(Blocks)
    flow = graph.flow = PlayerFlow.__new__(PlayerFlow)
    flow.layout = SimpleNamespace(is_ref=lambda kind: False)
    flow.regs = {"g1": number(204800, width)}
    flow.lines, flow.counter = [], 0
    flow.ins = {100: ("cmp", f"{register}1, #0x64, lsl #12"),
                104: ("cneg", f"{register}0, {register}1, lo"), 108: ("ret", "")}
    graph.labels = {108}
    graph.edge = lambda address: None

    graph.body(100)

    assert f"204800{suffix} < 409600{suffix}" in flow.lines[0]


@pytest.mark.parametrize("shift,operator", [("lsl", "<<"), ("lsr", ">>")])
@pytest.mark.parametrize("reg,kind,width,suffix", [("w", "uint", 32, "u"), ("x", "ulong", 64, "UL")])
def test_shifted_eor_uses_an_unsigned_operand_at_native_width(shift, operator, reg, kind, width, suffix):
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    graph = Blocks.__new__(Blocks)
    flow = graph.flow = PlayerFlow.__new__(PlayerFlow)
    flow.layout = SimpleNamespace(is_ref=lambda kind: False)
    flow.regs = {"g1": number(3, width), "g2": number(5, width)}
    flow.counter, flow.lines = 0, []
    registers = [reg + str(index) for index in range(3)]
    assert graph.arithmetic("eor", [*registers, f"{shift} #{width - 1}"])
    assert flow.lines == [f"{kind} nativeValue1 = (3{suffix} ^ (5{suffix} {operator} {width - 1}));"]
    with pytest.raises(Gap, match="invalid logical shift operand"):
        graph.arithmetic("eor", [*registers, f"{shift} #{width}"])


def test_class_byref_keeps_exact_registered_slot_across_field_and_parameter():
    from grea.recovery.code.arm64.layout import RefClass
    from grea.recovery.code.arm64.player_calls import reference_argument
    from grea.recovery.code.arm64.player_registration import PlayerRegistration
    reg=PlayerRegistration.__new__(PlayerRegistration)
    reg.layout=SimpleNamespace(descriptor=lambda i:(0,0x20120000),types=[{"genericContainerIndex":-1}],bits={0:0})
    signature=reg.kind(0)
    assert signature==RefClass(0)
    f=SimpleNamespace(layout=reg.layout)
    assert reference_argument(f,Operand("managedAddress","slot",0),signature)=="ref slot"
    assert reference_argument(f,Operand("fieldAddress","value",(1,0,"entry")),signature)=="ref value.entry"
    with pytest.raises(Gap,match="exact registered type"):
        reference_argument(f,Operand("managedAddress","other",1),signature)
    with pytest.raises(Gap,match="addressable"):
        reference_argument(f,Operand(0,"value"),signature)


def test_registered_reference_array_passes_only_an_exact_ref_slot():
    from grea.recovery.code.arm64.layout import RefClass, ReferenceVector
    from grea.recovery.code.arm64.player_calls import reference_argument
    from grea.recovery.code.arm64.player_registration import PlayerRegistration

    registration = PlayerRegistration.__new__(PlayerRegistration)
    descriptors = {0: (0, 0x001d0000), 1: (0, 0x201d0000), 2: (7, 0x00120000)}
    registration.layout = SimpleNamespace(
        descriptor=descriptors.__getitem__, type_ptrs=80, kind={2: 7}.__getitem__, is_ref=lambda kind: kind == 7,
    )
    registration.elf = SimpleNamespace(pointer={80: 100, 88: 200, 100: 300, 200: 300}.__getitem__)
    registration.type_pointers = {300: 2}

    vector = ReferenceVector(7)
    assert registration.kind(0) == vector
    signature = registration.kind(1)
    assert signature == RefClass(vector)
    flow = SimpleNamespace(layout=registration.layout)
    assert reference_argument(flow, Operand("managedAddress", "addresses", vector), signature) == "ref addresses"
    with pytest.raises(Gap, match="exact registered type"):
        reference_argument(flow, Operand("managedAddress", "objects", ReferenceVector(8)), signature)


def test_protected_call_preserves_ref_local_for_the_normal_exit(monkeypatch):
    from grea.recovery.code.arm64 import player_eh
    from grea.recovery.code.arm64.player_blocks import Blocks

    monkeypatch.setattr(player_eh, "catch_return", lambda flow, site: "return false;")
    graph = Blocks.__new__(Blocks)
    flow = graph.flow = SimpleNamespace(
        eh=[(100, 104, 200, 1)], targets={300: {"name": "Resolve"}}, lines=[], method={"index": 1}, helpers={},
    )
    statement = "bool nativeValue2 = Helper.Resolve(ref nativeValue1);"

    def region(start, stop, depth):
        assert not flow.eh
        flow.lines.extend(["Example[] nativeValue1 = priorValue;", statement])

    flow.region = region
    graph.instruction(100, "bl", "#300")
    assert flow.lines[:6] == [
        "Example[] nativeValue1 = priorValue;", "bool nativeValue2;", "try", "{",
        "    nativeValue2 = Helper.Resolve(ref nativeValue1);", "}",
    ]
    assert flow.eh == [(100, 104, 200, 1)]

    def unsupported(start, stop, depth):
        flow.lines.extend(["Example[] nativeValue1 = ReadAnotherValue();", statement])

    flow.region = unsupported
    with pytest.raises(Gap, match="protected managed call expression"):
        graph.instruction(100, "bl", "#300")


@pytest.mark.parametrize("destination", ("w25", "w24", "x21"))
def test_interface_lookup_preserves_instructions_scheduled_before_table_search(destination):
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_flow import PlayerFlow
    from grea.recovery.code.arm64.player_interfaces import lookup

    flow = PlayerFlow.__new__(PlayerFlow)
    flow.pc, flow.end, flow.counter = 0x100, 0x180, 0
    flow.lines, flow.allowed, flow.helpers = [], {9}, {"interfaceLookup": 0x4000}
    flow.layout = SimpleNamespace(
        types={7: {"flags": 32, "methodStart": 0, "methodCount": 1}},
        methods=[{"slot": 8, "flags": 0x400, "index": 9}],
        is_ref=lambda kind: False,
    )
    receiver = Operand(7, "receiver")
    flow.regs = {
        "g1": Operand("class", data=7), "g8": Operand("interfaceVtable", data=receiver),
        "g10": number(64, 32), "g23": number(12, 32), "g24": receiver,
    }
    scheduled = ("sub", destination + ", w10, w23")
    if destination == "x21":
        page = Operand("page", data=0x7000)
        flow.regs["g21"] = page
        flow.loaded = lambda base, offset, register, size: Operand("slot", data=base.data + offset)
        scheduled = ("ldr", "x21, [x21, #0x30]")
    operations = [
        ("ldrh", "w9, [x8, #0x12a]"), scheduled, ("cbz", "x9, #0x12c"),
        ("ldr", "x10, [x8, #0xb0]"), ("add", "x10, x10, #8"), ("ldur", "x11, [x10, #-8]"),
        ("cmp", "x11, x1"), ("b.eq", "#0x13c"), ("subs", "x9, x9, #1"), ("add", "x10, x10, #0x10"),
        ("b.ne", "#0x114"), ("mov", "w2, #8"), ("mov", "x0, x24"), ("bl", "#0x4000"), ("b", "#0x14c"),
        ("ldr", "w9, [x10]"), ("add", "w9, w9, #8"), ("add", "x8, x8, w9, sxtw #4"), ("add", "x0, x8, #0x138"),
    ]
    flow.ins = {flow.pc + 4 * index: operation for index, operation in enumerate(operations)}
    if destination == "w24":
        with pytest.raises(Gap, match="overwrites the interface receiver"):
            lookup(flow)
    else:
        assert lookup(flow) == 0x14c
        if destination == "x21":
            assert flow.lines == []
            assert flow.regs["g21"] == Operand("slot", data=0x7030)
        else:
            assert flow.lines == ["uint nativeValue1 = unchecked(64u - 12u);"]
            assert flow.regs["g25"] == Operand("uint", "nativeValue1", width=32)
        assert flow.regs["g0"] == Operand("interfaceSlot", "receiver", data=(7, 8, 9, 7))


@pytest.mark.parametrize("first", ("x21", "x24"))
def test_interface_lookup_preserves_scheduled_static_field_load_pair(first):
    from grea.recovery.code.arm64.player_flow import PlayerFlow
    from grea.recovery.code.arm64.player_interfaces import lookup

    flow = PlayerFlow.__new__(PlayerFlow)
    flow.pc, flow.end = 0x100, 0x180
    flow.allowed, flow.helpers = {9}, {"interfaceLookup": 0x4000}
    flow.layout = SimpleNamespace(types={7: {"flags": 32, "methodStart": 0, "methodCount": 1}},
                                  methods=[{"slot": 8, "flags": 0x400, "index": 9}])
    receiver, address, metadata = Operand(8, "receiver"), Operand("static", data=3), Operand("slot", data=27)
    flow.regs = {"g8": Operand("interfaceVtable", data=receiver), "g10": address, "g23": metadata, "g24": receiver}

    def loaded(base, offset, register, size):
        if base == metadata and offset == 0 and register == "x1" and size == 8:
            return Operand("class", data=7)
        assert base == address and offset in (32, 40) and size == 8
        return Operand(5, f"staticField{offset}")

    flow.loaded = loaded
    operations = [
        ("ldrh", "w9, [x8, #0x12a]"), ("ldp", f"{first}, x22, [x10, #0x20]"), ("ldr", "x1, [x23]"),
        ("cbz", "x9, #0x130"), ("ldr", "x10, [x8, #0xb0]"), ("add", "x10, x10, #8"),
        ("ldur", "x11, [x10, #-8]"), ("cmp", "x11, x1"), ("b.eq", "#0x140"), ("subs", "x9, x9, #1"),
        ("add", "x10, x10, #0x10"), ("b.ne", "#0x118"), ("mov", "w2, #8"), ("mov", "x0, x24"),
        ("bl", "#0x4000"), ("b", "#0x150"), ("ldr", "w9, [x10]"), ("add", "w9, w9, #8"),
        ("add", "x8, x8, w9, sxtw #4"), ("add", "x0, x8, #0x138"),
    ]
    flow.ins = {flow.pc + 4 * index: operation for index, operation in enumerate(operations)}
    if first == "x24":
        with pytest.raises(Gap, match="overwrites the interface receiver"):
            lookup(flow)
        return
    assert lookup(flow) == 0x150
    assert flow.regs["g21"] == Operand(5, "staticField32")
    assert flow.regs["g22"] == Operand(5, "staticField40")
    assert flow.regs["g0"] == Operand("interfaceSlot", "receiver", data=(7, 8, 9, 8))


def test_distinct_static_reads_may_precede_the_interface_search():
    from grea.recovery.code.arm64.player_interfaces import scheduled_static_loads

    address = Operand("static", data=3)
    flow = SimpleNamespace(ins={0x104: ("ldr", "x22, [x10, #0x30]"), 0x108: ("ldr", "x21, [x10, #0x20]"),
                                0x10C: ("cbz", "x9, #0x130")}, regs={"g10": address})
    assert scheduled_static_loads(flow, 0x100) == (8, [("x22", address, 48), ("x21", address, 32)])
    flow.regs["g10"] = Operand("stack", data=-32)
    assert scheduled_static_loads(flow, 0x100) == (0, [])


@pytest.mark.parametrize("wrong_slot", [False, True])
def test_conditional_interface_search_preserves_each_registered_slot(wrong_slot):
    from grea.recovery.code.arm64.player_interfaces import conditional_lookup

    instructions = {0x100: ("ldrh", "w9, [x8, #0x12a]"), 0x104: ("cbz", "w22, #0x138")}
    for start, slot, slow, fast, join in ((0x108, 8, 0x180, 0x1c0, 0x210), (0x138, 6, 0x190, 0x1d0, 0x220)):
        search = [
            ("cbz", f"w9, #{start + 36:#x}"), ("ldr", "x10, [x8, #0xb0]"),
            ("add", "x10, x10, #8"), ("ldur", "x11, [x10, #-8]"), ("cmp", "x11, x1"),
            ("b.eq", f"#{fast:#x}"), ("subs", "x9, x9, #1"), ("add", "x10, x10, #0x10"),
            ("b.ne", f"#{start + 12:#x}"), ("mov", f"w2, #{slot}"), ("b", f"#{slow:#x}"),
        ]
        instructions.update({start + 4 * index: op for index, op in enumerate(search)})
        instructions.update({
            slow: ("mov", "x0, x21"), slow + 4: ("bl", "#0x4000"), slow + 8: ("b", f"#{join:#x}"),
            fast: ("ldr", "w9, [x10]"), fast + 4: ("add", f"w9, w9, #{slot + int(wrong_slot and slot == 6)}"),
            fast + 8: ("b", f"#{join - 8:#x}"), join - 8: ("add", "x8, x8, w9, sxtw #4"),
            join - 4: ("add", "x0, x8, #0x138"), join: ("ret", ""),
        })
    receiver = Operand(7, "receiver")
    registers = {"x21": receiver, "w22": Operand("uint", "mode", width=32)}
    layout = SimpleNamespace(types={7: dict(flags=32, methodStart=0, methodCount=2)},
                             methods=[dict(index=10, slot=6, flags=1024), dict(index=11, slot=8, flags=1024)])
    flow = SimpleNamespace(layout=layout, ins=instructions, pc=0x100, eh=[], read=registers.__getitem__,
                           regs={"g8": Operand("interfaceVtable", data=receiver), "g1": Operand("class", data=7)},
                           helpers={"interfaceLookup": 0x4000}, allowed={10, 11})
    dispatch = conditional_lookup(flow)
    if wrong_slot:
        assert dispatch is None
    else:
        assert dispatch == ("mode == 0u", (
            (0x220, Operand("interfaceSlot", "receiver", (7, 6, 10, 7))),
            (0x210, Operand("interfaceSlot", "receiver", (7, 8, 11, 7))),
        ))


@pytest.mark.parametrize("flags,element,allowed",[(0x20130002,7,True),(0x20130000,7,False),(0x20130002,"uint",False)])
def test_closed_generic_out_uses_the_registered_reference_type_and_direction(flags,element,allowed):
    from grea.recovery.code.arm64.layout import ClosedReference, RefClass
    from grea.recovery.code.arm64.player_calls import reference_argument
    from grea.recovery.code.arm64.player_registration import PlayerRegistration
    reg=PlayerRegistration.__new__(PlayerRegistration)
    reg.layout=SimpleNamespace(descriptor=lambda i:(6,flags),is_ref=lambda k:k==7,names={7:("Example","Entry")})
    reg.elf=None
    reg.generic_parameters=lambda owner:(6,("T",))
    owner=ClosedReference(2,(element,))
    if not allowed:
        with pytest.raises(Gap): reg.generic_type(0,owner)
        return
    kind=reg.generic_type(0,owner)
    assert kind==RefClass(7,"out")
    flow=SimpleNamespace(layout=reg.layout)
    assert reference_argument(flow,Operand("managedAddress","destination",7),kind)=="out destination"
    with pytest.raises(Gap): reference_argument(flow,Operand("managedAddress","other",2),kind)


@pytest.mark.parametrize(("modifier", "direction"), [(0, "ref"), (2, "out"), (1, None)])
def test_by_reference_constructed_class_keeps_its_signature(modifier, direction):
    from grea.recovery.code.arm64.layout import ClosedReference, RefClass
    from grea.recovery.code.arm64.player_calls import reference_argument
    from grea.recovery.code.arm64.player_registration import PlayerRegistration

    registration = PlayerRegistration.__new__(PlayerRegistration)
    descriptors = {0: (0, 0x20150000 | modifier), 1: (2, 0x120000), 2: (6, 0x130000)}
    pointers = {100: 200, 200: 300, 300: 400, 308: 500, 316: 0, 600: 700}
    registration.layout = SimpleNamespace(descriptor=descriptors.__getitem__, type_ptrs=100, types=[{}, {}, {"flags": 1}],
                                          assembly={2: "Example"}, names={2: ("Example", "Box`1")}, bits={2: 0})
    registration.elf = SimpleNamespace(pointer=pointers.__getitem__, table=lambda address, width: (1, 600))
    registration.type_pointers = {400: 1, 700: 2}
    registration.generic_parameters = lambda owner: (6, ("T",))
    owner = ClosedReference(1, ("string",))
    if direction is None:
        with pytest.raises(Gap, match="modified generic operand"):
            registration.generic_type(0, owner)
        return
    box = ClosedReference(2, ("string",))
    kind = registration.generic_type(0, owner)
    assert kind == RefClass(box, direction)
    flow = SimpleNamespace(layout=registration.layout)
    assert reference_argument(flow, Operand("managedAddress", "slot", box), kind) == direction + " slot"
    with pytest.raises(Gap, match="exact registered type"):
        reference_argument(flow, Operand("managedAddress", "other", ClosedReference(2, ("object",))), kind)


def test_closed_base_instance_method_is_not_a_constructor_call():
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_constructors import base_call

    parent = ClosedReference(4, ("string",))
    method = {"name": "Register", "declaringType": 4}
    registration = SimpleNamespace(parent=lambda owner: parent,
                                   generic_call=lambda spec, target: (method, parent.arguments, ()))
    flow = SimpleNamespace(method={"name": ".ctor", "declaringType": 5}, layout=SimpleNamespace(),
                           registration=registration, targets={},
                           regs={"g0": Operand(5, "this"), "g1": Operand("spec", data=1)})
    assert not base_call(flow, 0x100)


@pytest.mark.parametrize("guarded_owner", [4, 6])
def test_tail_base_constructor_reuses_only_the_matching_selected_type_initializer(guarded_owner):
    from grea.recovery.code.arm64 import player_constructors
    from grea.recovery.code.arm64.player_calls import number

    base_method = dict(index=8, name=".ctor", declaringType=4, parameterCount=0, flags=6)
    layout = SimpleNamespace(names={4: ("Example", "Parent"), 6: ("Example", "Other")})
    layout.elf = SimpleNamespace(data=bytes.fromhex("c0035fd6"), extents={0x100: (0, 4)})
    scope = player_constructors.qualified(layout, guarded_owner)
    guard = ("global::System.Runtime.CompilerServices.RuntimeHelpers.RunClassConstructor("
             f"typeof({scope}).TypeHandle);")
    field = "this.value = 1;"
    flow = SimpleNamespace(
        method={"name": ".ctor", "declaringType": 5},
        layout=layout,
        registration=SimpleNamespace(parent=lambda kind: 4 if kind == 5 else "object"),
        targets={0x100: base_method}, owners={4, 5, 6}, allowed={8, 10},
        regs={"g0": Operand(5, "this"), "g1": number(0, 64)}, pc=0x80,
        ins={0x80: ("b", "#0x100")}, lines=[field, guard], calls=[],
        split_paths=False, has_static_ctor=lambda kind: 10 if kind == 4 else None,
        clobber=lambda: None,
    )
    assert player_constructors.base_call(flow, 0x100)
    assert flow.lines == ([field] if guarded_owner == 4 else [field, guard])
    assert flow.calls == [{"pc": 0x80, "method": 8, "target": 0x100}]


@pytest.mark.parametrize("obstruction", [None, "context", "computed argument", "effects", "class initializer"])
def test_parameterized_base_constructor_preserves_registered_order(obstruction):
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_constructors import base_call

    base = dict(index=8, name=".ctor", declaringType=4, flags=4, parameterCount=2,
                genericContainerIndex=-1, returnTypeIndex=0)
    derived = dict(index=9, name=".ctor", declaringType=5)
    layout = SimpleNamespace(
        method_address=lambda method: 0x100, parameters=lambda *args: (("int", "count"), ("float", "speed")),
        is_ref=lambda kind: False, types={5: dict(methodStart=1, methodCount=1, fieldStart=7, fieldCount=1)},
        methods=[base, derived], fields={7: {"name": "values"}},
    )
    regs = {"x0": Operand(5, "this"), "w1": Operand("int", "count", width=32), "x2": number(0, 64),
            "s0": Operand("float", "speed", width=32)}
    flow = SimpleNamespace(
        method=derived, layout=layout, registration=SimpleNamespace(parent=lambda _: 4, kind=lambda _: "void"),
        targets={0x100: base}, owners={4, 5}, allowed={8, 9}, regs={"g0": regs["x0"]}, read=regs.__getitem__,
        pc=0x80, low=0x60, ins={0x80: ("bl", "#0x100")}, parameters=[("int", "count"), ("float", "speed")],
        split_paths=False, eh=[], fields={7}, base_call=None, initializers={},
        lines=["int[] nativeValue1 = new int[2];", "this.values = nativeValue1;"], calls=[],
        frame=SimpleNamespace(slots={(-8, 8): None, (-16, 8): Operand("int[]", "nativeValue1")}),
        has_static_ctor=lambda _: 10 if obstruction == "class initializer" else None, clobber=lambda: None,
    )
    if obstruction == "context":
        regs["x2"] = number(1, 64)
    elif obstruction == "computed argument":
        regs["w1"] = Operand("int", "nativeValue2", width=32)
    elif obstruction == "effects":
        flow.lines.append("this.Run();")
    if obstruction:
        with pytest.raises(Gap):
            base_call(flow, 0x100)
        assert flow.base_call is None
        assert not flow.initializers
        return

    assert base_call(flow, 0x100)
    assert flow.base_arguments == ["count", "speed"]
    assert flow.initializers == {7: "new int[2]"}
    assert flow.frame.slots == {(-8, 8): None}
    assert flow.calls == [{"pc": 0x80, "method": 8, "target": 0x100}]
    assert not flow.lines


@pytest.mark.parametrize("additional_effect", [False, True])
def test_closed_framework_list_base_reuses_the_registered_parameterless_constructor(additional_effect):
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_constructors import base_call

    parent = ClosedReference(4, ("string",))
    constructor = dict(index=8, name=".ctor", declaringType=4, parameterCount=0, flags=0x1886)
    layout = SimpleNamespace(
        assembly={4: "mscorlib"}, types={4: {"flags": 1}},
        names={4: ("System.Collections.Generic", "List`1")},
        elf=SimpleNamespace(data=bytes.fromhex("c0035fd6"), extents={0x100: (0, 4)}),
    )
    guard = ("global::System.Runtime.CompilerServices.RuntimeHelpers.RunClassConstructor("
             "typeof(global::System.Collections.Generic.List<string>).TypeHandle);")
    flow = SimpleNamespace(
        layout=layout, method={"name": ".ctor", "declaringType": 5},
        registration=SimpleNamespace(parent=lambda _: parent,
                                     generic_call=lambda context, target: (constructor, ("string",), ())),
        targets={}, regs={"g0": Operand(5, "this"), "g1": Operand("spec", data=9)}, split_paths=False,
        lines=[guard, "this.value = 1;"] if additional_effect else [guard],
        pc=0x80, ins={0x80: ("b", "#0x100")}, calls=[], clobber=lambda: None,
    )
    if additional_effect:
        with pytest.raises(Gap, match="unproven framework collection base construction"):
            base_call(flow, 0x100)
        assert not flow.calls
    else:
        assert base_call(flow, 0x100)
        assert not flow.lines
        assert flow.calls == [{"pc": 0x80, "method": 8, "target": 0x100, "methodSpec": 9}]


@pytest.mark.parametrize(("index_kind", "read_only"), [("bool", True), ("uint", True), ("bool", False)])
def test_float_table_load_requires_a_boolean_index_and_read_only_storage(index_kind, read_only):
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    graph = Blocks.__new__(Blocks)
    flow = graph.flow = PlayerFlow.__new__(PlayerFlow)
    read = lambda address, size: 0x7fc0000180000000 if (address, size, read_only) == (0x104, 8, True) else None
    flow.layout = SimpleNamespace(elf=SimpleNamespace(constant=read), is_ref=lambda kind: False)
    flow.regs = {"g9": Operand("page", data=0x104), "g8": Operand(index_kind, "condition", width=32)}
    flow.lines, flow.counter = [], 0
    operands = ["s8", "[x9", "w8", "uxtw #2]"]
    if not read_only:
        with pytest.raises(Gap, match="read-only constants"):
            graph.arithmetic("ldr", operands)
    elif index_kind != "bool":
        assert not graph.arithmetic("ldr", operands)
    else:
        assert graph.arithmetic("ldr", operands)
        assert flow.regs["v8"] == Operand("float", "nativeValue1", width=32)
        assert "condition ? global::System.BitConverter.Int32BitsToSingle(unchecked((int)0x7fc00001u))" in flow.lines[0]
        assert ": global::System.BitConverter.Int32BitsToSingle(unchecked((int)0x80000000u))" in flow.lines[0]


@pytest.mark.parametrize(("word", "method"), [(0x60000003, 1), (0x60000002, None), (0xc0000003, None)])
def test_constrained_rgctx_binds_type_and_tagged_method_definition(word, method):
    import struct
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_registration import PlayerRegistration

    raw = bytearray(80)
    struct.pack_into("<Iii", raw, 16, 0x02000001, 0, 1)
    struct.pack_into("<QQ", raw, 40, 5, 72)
    struct.pack_into("<II", raw, 72, 19, word)
    registration = PlayerRegistration.__new__(PlayerRegistration)
    registration.layout = SimpleNamespace(module={0: "Sample"}, module_addresses={"Sample": 0},
                                          types=[{"token": "0x02000001"}], methods=[{}, {}])
    registration.elf = SimpleNamespace(data=raw, offset=lambda address, size: address,
                                       table=lambda address, width: {64: (1, 16), 80: (1, 40)}[address],
                                       pointer=lambda address: struct.unpack_from("<Q", raw, address)[0],
                                       u64=lambda address: struct.unpack_from("<Q", raw, address)[0])
    registration.generic_type = lambda index, closed: closed.arguments[0] if index == 19 else None
    owner = ClosedReference(0, ("uint",))
    if method is None:
        with pytest.raises(Gap, match="constrained method declaration"):
            registration.context_operand(owner, 0)
        return
    assert registration.context_operand(owner, 0) == ("constrainedMethod", ("uint", method))


def test_canonical_generic_struct_keeps_its_definition_and_value_arguments():
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_registration import PlayerRegistration
    reg=PlayerRegistration.__new__(PlayerRegistration)
    pair=ClosedReference(10,("uint",ClosedReference(11,("string",))))
    canonical=ClosedReference(10,("uint","object"))
    reg.layout=SimpleNamespace(is_ref=lambda k:isinstance(k,ClosedReference) and k.definition==11,methods={2:{"index":2}})
    reg.specification=lambda i:(2,3,-1)
    reg.instance_arguments=lambda i:{3:(pair,),4:(canonical,),-1:()}[i]
    reg.generic_addresses={}
    reg.bodies={160:[(5,(2,4,-1))],240:[(7,(2,3,-1))]}
    assert reg.generic_call(9,160)==({"index":2},(pair,),())
    with pytest.raises(Gap,match="canonical body"): reg.generic_call(9,240)
    reg.generic_addresses[9]=240
    with pytest.raises(Gap,match="different native pointer"): reg.generic_call(9,160)


@pytest.mark.parametrize("prefix,width,kind,suffix",[("w",32,"uint","u"),("x",64,"ulong","UL")])
def test_unsigned_divide_and_multiply_subtract_keep_native_zero_and_overflow(prefix,width,kind,suffix):
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_flow import PlayerFlow
    graph=Blocks.__new__(Blocks)
    flow=graph.flow=PlayerFlow.__new__(PlayerFlow)
    flow.layout=SimpleNamespace(is_ref=lambda _:False)
    flow.regs={"g1":number(-1,width),"g2":number(0,width),"g3":number(9,width)}
    flow.lines=[]
    flow.counter=0
    assert graph.arithmetic("udiv",[prefix+n for n in "012"])
    assert flow.regs["g0"]==number(0,width)
    flow.regs["g2"]=Operand(kind,"divisor",width=width)
    assert graph.arithmetic("udiv",[prefix+n for n in "012"])
    largest=f"{(1<<width)-1}{suffix}"
    zero="0"+suffix
    assert flow.lines[-1]==f"{kind} nativeValue1 = (divisor == {zero} ? {zero} : {largest} / divisor);"
    flow.regs["g2"]=number(0,width)
    assert graph.arithmetic("msub",[prefix+n for n in "0132"])
    assert flow.regs["g0"]==number(9,width)


def test_generic_reference_array_requires_an_element_of_the_current_registered_method():
    import struct
    from grea.recovery.code.arm64.layout import ReferenceVector
    from grea.recovery.code.arm64.player_calls import method_type
    descriptors={3:(0,0x1d0000),4:(9,0x1e0000)}
    layout=SimpleNamespace(raw=struct.pack("<4i",18,1,1,9),tables={14:(0,16)},type_ptrs=80,
        elf=SimpleNamespace(pointer={104:200,200:300}.__getitem__),is_ref=lambda k:k==24,descriptor=descriptors.__getitem__)
    reg=SimpleNamespace(type_pointers={300:4},kind=lambda i:None)
    method=dict(genericContainerIndex=0,index=18)
    assert method_type(layout,method,(24,),3,reg)==ReferenceVector(24)
    descriptors[4]=(10,0x1e0000)
    with pytest.raises(Gap,match="outside the MethodDef container"): method_type(layout,method,(24,),3,reg)


def test_generic_method_ref_parameter_binds_to_its_concrete_reference():
    import struct
    from grea.recovery.code.arm64.layout import RefClass
    from grea.recovery.code.arm64.player_calls import method_type, reference_argument

    layout = SimpleNamespace(raw=struct.pack("<4i", 18, 1, 1, 9), tables={14: (0, 16)},
                             descriptor=lambda index: (9, 0x201e0000), is_ref=lambda kind: kind in (24, "string"))
    method = {"genericContainerIndex": 0, "index": 18}
    kind = method_type(layout, method, (24,), 0)
    assert kind == RefClass(24)
    assert reference_argument(SimpleNamespace(layout=layout), Operand("managedAddress", "destination", 24), kind) == "ref destination"
    assert method_type(layout, method, ("string",), 0) == "ref string"
    with pytest.raises(Gap, match="unsupported by-reference method type argument"):
        method_type(layout, method, ("int",), 0)
    layout.descriptor = lambda index: (9, 0x201e0002)
    with pytest.raises(Gap, match="unsupported by-reference method type argument"):
        method_type(layout, method, (24,), 0)


def test_closed_generic_reference_reads_nongeneric_base_at_registered_offset():
    from grea.recovery.code.arm64.layout import ClosedReference, Field
    from grea.recovery.code.arm64.player_generic_constructors import registered_base_field

    closed = ClosedReference(3, (1,))
    layout = SimpleNamespace(
        types={3: {"flags": 1, "parentTypeIndex": 45}, 2: {"flags": 1}, 1: {"flags": 1}},
        is_ref=lambda kind: True,
        field_map=lambda kind: {40: Field(10, kind, "closed", "bool", 40)} if kind == 1 else {},
    )
    registration = SimpleNamespace(layout=layout, generic_type=lambda index, context: {45: 2}[index],
                                   parent=lambda kind: {2: 1, 1: "object"}[kind])
    assert registered_base_field(registration, closed, 40) == 1
    assert registered_base_field(registration, closed, 48) is None
    layout.types[3]["flags"] |= 16
    assert registered_base_field(registration, closed, 40) is None


def test_enum_sharing_respects_underlying_type_and_an_explicit_native_pointer():
    from grea.recovery.code.arm64.player_registration import PlayerRegistration
    reg=PlayerRegistration.__new__(PlayerRegistration)
    reg.layout=SimpleNamespace(types=[{}]*5,names=[("Game","Mode"),("System","Int32Enum"),("System","UInt32Enum"),
        ("Game","Other"),("System","Int32Enum")],assembly=["App","mscorlib","mscorlib","App","App"],
        bits=[3]*5,scalar=lambda n:["int","int","uint","uint","int"][n],is_ref=lambda k:False,methods={9:{"index":9}})
    reg.specification=lambda spec:(9,-1,2)
    reg.instance_arguments=lambda idx:{-1:(),2:(0,),3:(1,),4:(2,)}[idx]
    reg.generic_addresses={}
    reg.bodies={160:[(5,(9,-1,3))],240:[(6,(9,-1,4))]}
    assert reg.generic_call(48,160)==({"index":9},(),(0,))
    with pytest.raises(Gap,match="no registered canonical body"): reg.generic_call(48,240)
    reg.generic_addresses[48]=400
    with pytest.raises(Gap,match="different native pointer"): reg.generic_call(48,160)


@pytest.mark.parametrize("offset,other,works",[(16,"input",True),(0,"input",False),(16,"second",False)])
def test_indirect_record_copy_requires_complete_ordered_chunks_from_one_value(offset,other,works,monkeypatch):
    from grea.recovery.code.arm64 import player_aggregates as aggregates
    from grea.recovery.code.arm64.frame import PlayerFrame
    frame=PlayerFrame()
    frame.adjust(-48)
    frame.store(-48,16,Operand("recordPart","input",(12,0),128))
    frame.store(-32,16,Operand("recordPart",other,(12,offset),128))
    flow=SimpleNamespace(layout=SimpleNamespace(field_map=lambda k:{}),frame=frame)
    monkeypatch.setattr(aggregates,"indirect_size",lambda f,k:32)
    if works: assert aggregates.indirect_argument(flow,12,Operand("stack",data=-48))=="input"
    else:
        with pytest.raises(Gap,match="incomplete indirect argument record"):
            aggregates.indirect_argument(flow,12,Operand("stack",data=-48))


@pytest.mark.parametrize("ref_offset,size,valid", [(8,24,True), (16,32,False), (8,28,False)])
def test_indirect_record_permits_only_native_alignment_padding(monkeypatch,ref_offset,size,valid):
    from grea.recovery.code.arm64 import player_aggregates as aggregates
    from grea.recovery.code.arm64.frame import PlayerFrame
    from grea.recovery.code.arm64.layout import Field
    fields = [Field(0,7,"severity","byte",0), Field(1,7,"message","string",ref_offset),
              Field(2,7,"time","float",ref_offset+8)]
    layout = SimpleNamespace(names={7:("Test","Record")}, field_map=lambda k:{f.offset:f for f in fields},
        fields=[{"name":f.name,"typeIndex":f.index} for f in fields], descriptor=lambda i:(0,6),
        scalar=lambda k:k, is_ref=lambda k:k=="string")
    frame = PlayerFrame()
    frame.adjust(-32)
    for f,width in zip(fields,(1,8,4)):
        frame.store(-32+f.offset,width,Operand(f.kind,f.name,width=8*width))
    flow = SimpleNamespace(layout=layout,frame=frame,fields=set())
    monkeypatch.setattr(aggregates,"indirect_size",lambda flow,kind:size)
    if valid:
        assert aggregates.indirect_argument(flow,7,Operand("stack",data=-32)) == (
            "new global::Test.Record { severity = severity, message = message, time = time }")
        assert flow.fields == {0,1,2}
    else:
        with pytest.raises(Gap,match="field alignment|incomplete indirect argument"):
            aggregates.indirect_argument(flow,7,Operand("stack",data=-32))


def test_out_record_retains_a_field_read_and_the_full_value_across_stack_copies(monkeypatch):
    from grea.recovery.code.arm64 import player_aggregates as aggregates
    from grea.recovery.code.arm64.frame import PlayerFrame
    from grea.recovery.code.arm64.layout import Field, OutStruct
    from grea.recovery.code.arm64.player_calls import number, reference_argument
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    fields = [Field(i,7,name,kind,8*i) for i,(name,kind) in enumerate(
        (("name","string"),("started","long"),("duration","double"),("sequence","ulong")))]
    layout = SimpleNamespace(names={7:("Example","Record")}, field_map=lambda k:{f.offset:f for f in fields},
        fields=[{"name":f.name,"typeIndex":f.index} for f in fields], descriptor=lambda i:(0,6),
        scalar=lambda k:k, is_ref=lambda k:k=="string")
    flow=PlayerFlow.__new__(PlayerFlow)
    flow.layout,flow.frame,flow.fields=layout,PlayerFrame(),set()
    flow.counter,flow.blocks=0,SimpleNamespace(declarations=[])
    flow.frame.adjust(-64)
    flow.frame.store(-32,32,number(0,256))
    monkeypatch.setattr(aggregates,"indirect_size",lambda current,kind:32)
    assert reference_argument(flow,Operand("stack",data=-32),OutStruct(7,32))=="out nativeValue1"
    assert flow.fields=={0,1,2,3}

    def read_field(base,offset,dest,size):
        assert (base,offset,dest,size)==(Operand("byval","nativeValue1",7),0,"x1",8)
        return Operand("string","nativeValue1.name")

    flow.loaded=read_field
    assert flow.stack_load(-32,8,"x1").text=="nativeValue1.name"
    for offset in (0,16):
        flow.frame.store(-64+offset,16,flow.frame.load(-32+offset,16))
    assert aggregates.indirect_argument(flow,7,Operand("stack",data=-64))=="nativeValue1"


@pytest.mark.parametrize("change",["","differentTypeArgument","wrongInfo","coveredCall"])
def test_closed_base_context_invocation_preserves_the_concrete_type_argument(change):
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_specializations import invoke
    parent=ClosedReference(1,("string",))
    receiver=ClosedReference(2,("int","object" if change=="differentTypeArgument" else "string"))
    method=dict(index=18,flags=6,declaringType=1,returnTypeIndex=4)
    layout=SimpleNamespace(methods={18:method},types={1:{"parentTypeIndex":0},2:{"parentTypeIndex":2}},
            parameters=lambda method,resolve:[(resolve(3),"name")],is_ref=lambda k:k=="string" or isinstance(k,ClosedReference))
    def resolve(index,owner):
        if index==2: return ClosedReference(1,(owner.arguments[1],))
        return {0:"object",3:"string",4:"void"}[index]
    row=dict(method=18,type=parent.definition,classArguments=parent.arguments,rva=80,emittedName="ClosedInit",
             contextOf=8,contextSlot=1,templateMethodSpec=7,canonicalMethodSpec=3)
    entries={"x0":Operand(receiver,"derived"),"x1":Operand("string","name"),
             "x2":Operand("specializedInfo",data=(8,2 if change=="wrongInfo" else 1))}
    flow=SimpleNamespace(shared={(8,1):row},layout=layout,registration=SimpleNamespace(layout=layout,generic_type=resolve),
            read=entries.__getitem__,pc=20,eh=[(16,24,0,0)] if change=="coveredCall" else [],calls=[],lines=[],clobber=lambda:None)
    if change:
        with pytest.raises(Gap): invoke(flow,(8,1))
        assert not flow.lines and not flow.calls
    else:
        invoke(flow,(8,1))
        assert flow.lines==["derived.ClosedInit(name);"]
        assert flow.calls[0]["contextSlot"]==1 and flow.calls[0]["target"]==80


@pytest.mark.parametrize("underlying,register", [("int","w1"),("uint","w1"),("long","x1"),("ulong","x1")])
def test_specialized_enum_argument_uses_registered_storage_width(underlying,register):
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_specializations import invoke
    m=dict(index=3,declaringType=1,flags=6,returnTypeIndex=4)
    owner=ClosedReference(1,("string",))
    layout=SimpleNamespace(methods={3:m},bits={2:3},scalar=lambda kind:underlying,is_ref=lambda kind:isinstance(kind,ClosedReference),
                           parameters=lambda method,resolve:[(resolve(2),"state")])
    reg=SimpleNamespace(layout=layout,generic_type=lambda index,context:2 if index==2 else "void")
    row=dict(method=3,type=1,classArguments=["string"],rva=64,emittedName="Register")
    entries={"x0":Operand(owner,"entry"),register:Operand(2,"state",width=32 if register=="w1" else 64),
             "x2":Operand("spec",data=9)}
    flow=SimpleNamespace(layout=layout,shared={9:row},registration=reg,read=entries.__getitem__,pc=8,eh=[],
                         lines=[],calls=[],clobber=lambda:None)
    invoke(flow,9)
    assert flow.lines==["entry.Register(state);"]


@pytest.mark.parametrize("flags,expected", [(0x146,"GreaCompiler_Direct_7"), (0x166,"Register"), (6,"Register")])
def test_direct_native_call_to_overridable_method_uses_nonvirtual_body(flags,expected):
    from grea.recovery.code.arm64.player_calls import call
    method=dict(index=7,declaringType=0,name="Register",flags=flags,genericContainerIndex=-1,
                returnTypeIndex=1,parameterCount=0)
    layout=SimpleNamespace(names={0:("Example","Parent")},assembly={0:"Example"},bits={0:0},
                           parameters=lambda m,resolve:(),descriptor=lambda i:(0,0x10000))
    registration=SimpleNamespace(kind=lambda i:"void",object_type=2,nongeneric_children={0:[1]},
                                 ignores_receiver=lambda *a,**kw:False)
    flow=SimpleNamespace(layout=layout,method={"name":"Start","declaringType":1,"flags":6},registration=registration,
                         regs={"g0":Operand(0,"entry")},targets={100:method},allowed={7},low=8,pc=12,eh=[],
                         helpers={},calls=[],lines=[],clobber=lambda:None)
    call(flow,100)
    assert flow.lines==[f"entry.{expected}();"]
    assert bool(flow.calls[0].get("directVirtualTarget"))==(flags==0x146)


@pytest.mark.parametrize("mode_assembly, context", [("System", 0), ("Example", 0), ("System", 1)])
def test_socket_shutdown_binds_the_registered_enum_and_hidden_argument(mode_assembly, context):
    from grea.recovery.code.arm64.player_calls import call, number

    method = dict(index=7, declaringType=0, name="Shutdown", flags=0x86, genericContainerIndex=-1,
                  returnTypeIndex="void", parameterCount=1)
    layout = SimpleNamespace(
        names={0: ("System.Net.Sockets", "Socket"), 1: ("System.Net.Sockets", "SocketShutdown")},
        assembly={0: "System", 1: mode_assembly}, bits={0: 0, 1: 2}, kind=lambda kind: kind,
        scalar=lambda kind: "int" if kind == 1 else kind, is_ref=lambda kind: kind == 0,
        parameters=lambda target, resolve=lambda kind: kind: iter([(resolve(1), "how")]),
    )
    inputs = {"x0": Operand(0, "socket"), "w1": number(2, 32), "x2": number(context, 64)}
    registration = SimpleNamespace(kind=layout.kind, object_type=2, nongeneric_children={})
    flow = SimpleNamespace(layout=layout, method=dict(name="Teardown", declaringType=3, flags=6),
                           registration=registration, regs={"g0": inputs["x0"]}, read=inputs.__getitem__,
                           targets={100: method}, allowed=set(), low=8, pc=12, eh=[], helpers={},
                           calls=[], lines=[], clobber=lambda: None)
    if mode_assembly != "System" or context:
        with pytest.raises(Gap, match="outside component selection"):
            call(flow, 100)
    else:
        call(flow, 100)
        assert flow.lines == ["socket.Shutdown((global::System.Net.Sockets.SocketShutdown)(2));"]


@pytest.mark.parametrize("out_descriptor", [0x200b0002, 0x200a0002])
def test_uint64_try_parse_requires_unsigned_eight_byte_out_storage(out_descriptor):
    from grea.recovery.code.arm64.player_calls import call, number
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    method = dict(index=7, declaringType=0, name="TryParse", flags=0x16, returnTypeIndex="bool", parameterCount=2)
    flow.layout = SimpleNamespace(
        names={0: ("System", "UInt64")}, assembly={0: "mscorlib"}, kind=lambda kind: kind,
        is_ref=lambda kind: kind == "string",
        parameters=lambda method, resolve: [(resolve(1), "text"), (resolve(2), "result")],
        descriptor=lambda index: (0, 0xe0000 if index == 1 else out_descriptor),
    )
    flow.method, flow.targets = {"name": "Read"}, {64: method}
    flow.pc, flow.lines, flow.calls, flow.eh, flow.counter = 12, [], [], [], 0
    flow.regs = {"g0": Operand("string", "text"), "g1": Operand("stack", data=-24), "g2": number(0, 64)}
    writes = []
    flow.frame = SimpleNamespace(store=lambda *args: writes.append(args))
    if out_descriptor == 0x200a0002:
        with pytest.raises(Gap, match="unproven numeric TryParse out parameter"):
            call(flow, 64)
        assert not writes and not flow.lines
    else:
        call(flow, 64)
        assert flow.lines == ["bool nativeValue2 = ulong.TryParse(text, out ulong nativeValue1);"]
        assert writes == [(-24, 8, Operand("ulong", "nativeValue1", width=64))]
        assert flow.regs["g0"].text == "nativeValue2"


@pytest.mark.parametrize("change", [None, "padded", "readonly", "nonserialized", "constructor"])
def test_integer_register_record_preserves_bits_and_requires_writable_exact_layout(change):
    from grea.recovery.code.arm64.layout import Field
    from grea.recovery.code.arm64.player_calls import as_value, native_width, number

    def payload(kind):
        if change == "padded":
            raise Gap("padded value layout")
        return Field(0, kind, "bits", "long", 0)

    layout = SimpleNamespace(
        bits={2: 1}, names={2: ("Sample", "Record")}, assembly={2: "Sample"},
        types={2: dict(methodStart=0, methodCount=1)},
        methods=[dict(name=".ctor" if change == "constructor" else "Read", parameterCount=0)],
        fields=[dict(name="bits", typeIndex=7)], payload=payload, is_ref=lambda kind: False,
        descriptor=lambda index: (0, {"readonly": 0x26, "nonserialized": 0x86}.get(change, 6)),
    )
    if change:
        with pytest.raises(Gap, match="unbound non-scalar"):
            native_width(layout, 2)
        return
    assert native_width(layout, 2) == 64
    assert as_value(layout, number(0xffff_ffff_ffff_ffff, 64), 2) == "new global::Sample.Record { bits = -1L }"
    assert word(SimpleNamespace(layout=layout), Operand(2, "record"), 64, True) == "(record).bits"


@pytest.mark.parametrize("fault", [None, "swapped", "unrelated"])
def test_decimal_argument_requires_the_two_matching_register_halves(fault):
    from grea.recovery.code.arm64.player_calls import decimal_argument, decimal_halves

    first, second = decimal_halves(2, "amount")
    if fault == "swapped":
        first, second = second, first
    elif fault == "unrelated":
        _, second = decimal_halves(2, "other")
    flow = SimpleNamespace(read={"x0": first, "x1": second}.__getitem__)
    if fault:
        with pytest.raises(Gap, match="same value"):
            decimal_argument(flow, 2, 0)
    else:
        assert decimal_argument(flow, 2, 0) == "amount"


def test_unsigned_bitfield_extract_reads_the_high_64_bit_lane():
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_calls import number

    blocks = Blocks.__new__(Blocks)
    blocks.flow = SimpleNamespace(regs={}, read=lambda _: number(0xb900_0000_0000_0000, 64))
    assert blocks.arithmetic("ubfx", ["x1", "x0", "#0x38", "#4"])
    assert blocks.flow.regs["g1"] == number(9, 64)
    with pytest.raises(Gap, match="invalid 64-bit bitfield extraction"):
        blocks.arithmetic("ubfx", ["x1", "x0", "#0x38", "#9"])


@pytest.mark.parametrize("change", [None, "slot", "source", "import"])
def test_native_stack_guard_requires_same_tls_offset_and_saved_slot(monkeypatch, change):
    from grea.recovery.code.arm64 import player_eh

    instructions = {
        100: ("mrs", "x19, tpidr_el0"),
        104: ("ldr", "x8, [x19, #0x28]"),
        108: ("adrp", "x21, #0x1000"),
        112: ("str", "x8, [sp, #0x28]"),
        116: ("mov", "w0, #0"),
        120: ("ldr", "x8, [x19, #0x28]" if change != "source" else "x8, [x19, #0x30]"),
        124: ("ldr", "x9, [sp, #0x28]" if change != "slot" else "x9, [sp, #0x30]"),
        128: ("cmp", "x8, x9"),
        132: ("b.ne", "#0x90"),
        136: ("add", "sp, sp, #0x40"),
        140: ("ret", ""),
        144: ("bl", "#0x1000"),
    }
    monkeypatch.setattr(player_eh, "plt_name", lambda elf, decoder, address:
                        "__stack_chk_fail" if change != "import" and address == 0x1000 else "other")
    flow = SimpleNamespace(pc=100, end=148, ins=instructions, layout=SimpleNamespace(elf=None))
    assert player_eh.thread_stack_guard(flow, "x19") == ((104, 120, 144) if not change else None)


@pytest.mark.parametrize("overwrite", [False, True])
def test_native_stack_guard_discharges_only_the_unchanged_comparison(monkeypatch, overwrite):
    from grea.recovery.code.arm64 import player_blocks, player_eh
    from grea.recovery.code.arm64.frame import PlayerFrame
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    flow.low, flow.end = 96, 148
    flow.parameters, flow.eh, flow.return_kind = (), [], "void"
    flow.lines, flow.calls, flow.gaps, flow.regs = [], [], [], {}
    flow.guards, flow.this_addresses, flow.arrays = set(), {}, {}
    flow.frame = PlayerFrame()
    flow.layout = SimpleNamespace(elf=None, is_ref=lambda kind: False)
    flow.method, flow.helpers, flow.spec = {"index": 0}, {}, None
    flow.ins = {
        96: ("sub", "sp, sp, #0x40"), 100: ("mrs", "x19, tpidr_el0"),
        104: ("ldr", "x8, [x19, #0x28]"), 108: ("str", "x8, [sp, #0x28]"),
        112: ("mov", "x8, #0"), 116: ("str", "x8, [sp, #0x28]") if overwrite else ("mov", "x10, #0"),
        120: ("ldr", "x8, [x19, #0x28]"), 124: ("ldr", "x9, [sp, #0x28]"),
        128: ("cmp", "x8, x9"), 132: ("b.ne", "#0x90"),
        136: ("add", "sp, sp, #0x40"), 140: ("ret", ""), 144: ("bl", "#0x1000"),
    }
    monkeypatch.setattr(player_eh, "plt_name", lambda *_: "__stack_chk_fail")
    monkeypatch.setattr(player_blocks, "live_inputs", lambda *_: {pc: {"g8", "g9", "g19"} for pc in flow.ins})
    lines = "\n".join(Blocks(flow).run())
    if overwrite:
        assert flow.gaps and "return;" not in lines
    else:
        assert not flow.gaps and "return;" in lines and "block_90" not in lines


def test_nongeneric_receiver_requires_exact_closed_base_arguments():
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_specializations import closed_subclass
    parent=ClosedReference(1,("string",))
    bases={2:parent,3:2,4:4}
    reg=SimpleNamespace(layout=SimpleNamespace(types={
        1:{"parentTypeIndex":-1,"genericContainerIndex":0},
        **{i:{"genericContainerIndex":-1} for i in bases}}),parent=bases.__getitem__)
    assert closed_subclass(reg,3,parent)
    assert not closed_subclass(reg,3,ClosedReference(1,("object",)))
    assert not closed_subclass(reg,1,parent)
    assert not closed_subclass(reg,4,parent)


def test_closed_argument_inherits_an_interface_with_substituted_arguments():
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_specializations import closed_argument
    source=ClosedReference(0,("uint","string"))
    base=ClosedReference(1,("string",))
    target=ClosedReference(2,("string",))
    layout=SimpleNamespace(types={0:{"parentTypeIndex":8},1:{"parentTypeIndex":-1},2:{"parentTypeIndex":-1,"flags":32}},
                           is_ref=lambda k:True)
    registration=SimpleNamespace(layout=layout,generic_type=lambda idx,child:base,interfaces=lambda k:(target,) if k==base else ())
    assert closed_argument(registration,Operand(source,"entries"),target)=="entries"
    with pytest.raises(Gap):
        closed_argument(registration,Operand(source,"entries"),ClosedReference(2,("object",)))


@pytest.mark.parametrize("missing,wrong_result",[(False,False),(True,False),(False,True)])
def test_nonleaf_virtual_requires_every_original_override_and_the_same_signature(missing,wrong_result):
    from grea.recovery.code.arm64.player_registration import PlayerRegistration
    reg=PlayerRegistration.__new__(PlayerRegistration)
    methods={k:dict(index=k,name="Read",slot=4,flags=0x46,returnTypeIndex=int(k==11 and wrong_result)) for k in (10,11)}
    reg.layout=SimpleNamespace(types=[{"flags":0,"genericContainerIndex":-1} for _ in range(3)],parameters=lambda m,resolve:())
    reg.nongeneric_children={0:[1],1:[2]}
    reg.kind=lambda k:("void","bool")[k]
    reg.virtual_method=lambda owner,slot:methods[10 if owner<2 else 11]
    result=reg.projected_virtual(0,methods[10],{10} if missing else {10,11})
    assert result==({} if missing or wrong_result else {0:10,1:10,2:11})


@pytest.mark.parametrize("missing,open_override", [(False,False),(True,False),(False,True)])
def test_virtual_inherited_through_generic_base_checks_its_closed_descendants(missing,open_override):
    from grea.recovery.code.arm64.player_registration import PlayerRegistration
    reg=PlayerRegistration.__new__(PlayerRegistration)
    reg.layout=SimpleNamespace(types=[dict(flags=0,genericContainerIndex=n) for n in (-1,7,-1)],parameters=lambda m,r:())
    reg.nongeneric_children={0:[1]}
    reg.generic_base_children={1:[2]}
    methods=[dict(index=20+i,name="Tick",declaringType=i,slot=5,flags=0x46,returnTypeIndex=0) for i in range(3)]
    reg.kind=lambda i:"void"
    reg.virtual_method=lambda owner,slot:methods[owner if open_override or owner!=1 else 0]
    actual=reg.projected_virtual(0,methods[0],{20,21} if missing else {20,21,22})
    assert actual==({} if missing or open_override else {0:20,1:20,2:22})


@pytest.mark.parametrize("change", ["","missing","wrong_type","wrong_slot","different_interface"])
def test_closed_equality_comparer_requires_both_selected_native_slots(change):
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_registration import PlayerRegistration
    reg=PlayerRegistration.__new__(PlayerRegistration)
    iface=ClosedReference(0,("ulong",))
    methods=[dict(index=i,name=name,slot=i%2,flags=6,returnTypeIndex=i%2) for i,name in enumerate(("Equals","GetHashCode")*2)]
    reg.layout=SimpleNamespace(assembly={0:"mscorlib"},names={0:("System.Collections.Generic","IEqualityComparer`1")},
        types={0:dict(methodStart=0,methodCount=2)},methods=methods,
        parameters=lambda m,r:[("long" if change=="wrong_type" else "ulong","x")]*(2-m["slot"]))
    reg.kind=lambda i:("bool","int")[i]
    reg.interfaces=lambda owner:() if change=="different_interface" else (iface,)
    reg.interface_target=lambda owner,kind,slot:2+(slot if change!="wrong_slot" else 0)
    selected={2} if change=="missing" else {2,3}
    assert reg.comparer_methods(1,iface,selected)==(() if change else (2,3))


@pytest.mark.parametrize("change", ["", "wrongArgument", "wrongSlot", "methodArgument", "withoutProof"])
def test_inherited_generic_vtable_slot_requires_the_registered_constant_base(change):
    import struct
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_registration import PlayerRegistration
    reg=PlayerRegistration.__new__(PlayerRegistration)
    row=[0]*26
    row[21]=1
    raw=struct.pack("<16i8HII",*row)+struct.pack("<I",(6<<29)|(2<<1)|1)
    code=bytes.fromhex("c0035fd6")
    method=dict(index=0,declaringType=1,slot=int(change=="wrongSlot"),name="Init",flags=0x1c3,
                genericContainerIndex=-1,parameterCount=0,returnTypeIndex=5)
    reg.layout=SimpleNamespace(raw=raw,tables={19:(0,88),17:(88,4)},types=[{"genericContainerIndex":-1},{"genericContainerIndex":0}],
        methods=[method],elf=SimpleNamespace(data=code,extents={100:(0,4)}))
    reg.parent=lambda i:ClosedReference(1,("string",))
    reg.specification={2:(0,1,3 if change=="methodArgument" else -1)}.__getitem__
    reg.instance_arguments={1:("object" if change=="wrongArgument" else "string",)}.__getitem__
    reg.implementations=lambda mid:[100]
    reg.kind=lambda i:"void"
    if change:
        with pytest.raises(Gap):
            reg.virtual_method(0,0,constant_closed_base=change!="withoutProof")
    else:
        assert reg.virtual_method(0,0,constant_closed_base=True) is method


@pytest.mark.parametrize("kind,offset,size,expected",[
    ("int[]",32,4,("int",0)),("int[]",36,4,("int",1)),("int[]",35,4,None),
    ("int[]",32,8,None),("string[]",48,8,("string",2)),("object",32,8,None)])
def test_array_field_offsets_preserve_element_width_and_header(kind,offset,size,expected):
    from grea.recovery.code.arm64.player_flow import vector_slot
    layout=SimpleNamespace(is_ref=lambda element:element in ("string","object"))
    assert vector_slot(layout,kind,offset,size)==expected
    assert vector_slot(layout,kind,24,size) is None


@pytest.mark.parametrize("rank,count,pointer,works",[(2,0,0,True),(1,0,0,False),(3,0,0,False),(2,1,0,False),(2,0,48,False)])
def test_rectangular_array_requires_the_registered_rank_and_unspecified_bounds(rank,count,pointer,works):
    from grea.recovery.code.arm64.player_registration import PlayerRegistration
    reg=PlayerRegistration.__new__(PlayerRegistration)
    shape=bytearray(32)
    shape[8:11]=bytes((rank,count,0))
    reg.elf=SimpleNamespace(pointer={64:96,96:128,128:160,144:pointer,152:0}.__getitem__,
                            offset=lambda addr,size:0,data=shape)
    reg.type_pointers={160:1}
    def kind(index):
        if index==1: return "int"
        raise Gap("unsupported array")
    reg.layout=SimpleNamespace(descriptor=lambda index:(0,0x140000),type_ptrs=64,kind=kind)
    if works: assert reg.kind(0)=="int[,]"
    else:
        with pytest.raises(Gap): reg.kind(0)


@pytest.mark.parametrize("name,index,argument,works",[
    ("add_Changed",11,1,True),("remove_Changed",13,1,True),("add_Changed",13,1,False),
    ("remove_Change",13,1,False),("add_Changed",11,2,False)])
def test_event_accessors_verify_declaring_range_method_and_delegate_signature(name,index,argument,works):
    import struct
    from grea.recovery.code.arm64.player_registration import PlayerRegistration
    descriptor=[0]*26
    descriptor[10],descriptor[19]=1,1
    events=struct.pack("<5iI",4,1,1,3,-1,0x14000001)
    raw=struct.pack("<16i8HII",*descriptor)+bytes(24)+events
    reg=PlayerRegistration.__new__(PlayerRegistration)
    reg.kind=lambda key:("void",2,3)[key]
    reg.layout=SimpleNamespace(types={0:{"methodStart":10}},raw=raw,tables={19:(0,88),3:(88,48)},
                               parameters=lambda m,resolve:[(resolve(argument),"handler")],string=lambda i:"Changed")
    method=dict(index=index,declaringType=0,name=name,returnTypeIndex=0,flags=0x896)
    if works: assert reg.event_accessor(method)=="Changed"
    else:
        with pytest.raises(Gap): reg.event_accessor(method)


@pytest.mark.parametrize("receiver,visibility", [("this",4),("this",5),("this",6),("this",1),("other",4)])
def test_engine_base_field_requires_accessible_storage_and_the_current_instance(receiver,visibility):
    from grea.recovery.code.arm64.layout import Field
    from grea.recovery.code.arm64.player_flow import PlayerFlow
    field=Field(0,0,"m_Value","string",32)
    flow=PlayerFlow.__new__(PlayerFlow)
    flow.owners={1}
    flow.method={"declaringType":1}
    flow.registration=SimpleNamespace(parent=lambda owner:0)
    flow.layout=SimpleNamespace(field_map=lambda owner:{32:field} if owner==0 else {},is_ref=lambda k:k in (0,1),
                                assembly={0:"UnityEngine.UI"},fields=[dict(name="m_Value",typeIndex=0)],
                                descriptor=lambda index:(0,visibility))
    if receiver=="this" and visibility in (4,5,6):
        assert flow.get_field(Operand(1,receiver),32)==(field,"base.m_Value")
    else:
        with pytest.raises(Gap): flow.get_field(Operand(1,receiver),32)


@pytest.mark.parametrize("change", [None, "other-object", "different-slot", "unrelated-base", "abstract", "context",
                                    "inherited-base", "hidden-base", "hidden-field"])
def test_direct_unity_protected_call_preserves_base_dispatch(change):
    from grea.recovery.code.arm64.player_calls import call, number

    method = dict(index=0, declaringType=0, name="LateUpdate", flags=0x1c4, genericContainerIndex=-1,
                  parameterCount=0, returnTypeIndex="void", slot=3)
    if change == "abstract":
        method["flags"] |= 0x400
    caller = dict(declaringType=1, name="LateUpdate", flags=0xc4)
    ancestors = {1: 0}
    if change in ("inherited-base", "hidden-base", "hidden-field", "unrelated-base"):
        ancestors = {1: 3, 3: "object" if change == "unrelated-base" else 0}
    layout = SimpleNamespace(assembly=["UnityEngine.UI", "Sample"], names=[("UnityEngine.UI", "InputField")],
                             types={3: {"methodStart": 0, "methodCount": int(change == "hidden-base"),
                                        "fieldStart": 0, "fieldCount": int(change == "hidden-field")}},
                             methods=[{"name": "LateUpdate"}], fields=[{"name": "LateUpdate"}],
                             parameters=lambda m, resolve: (), kind=lambda index: index)
    registration = SimpleNamespace(object_type=2, kind=layout.kind, ignores_receiver=lambda address: False,
                                   parent=ancestors.__getitem__,
                                   virtual_method=lambda owner, slot: caller if change == "different-slot" else method)
    registers = {"g0": Operand(1, "other" if change == "other-object" else "this"),
                 "g1": number(int(change == "context"), 64)}
    flow = SimpleNamespace(method=caller, pc=32, low=16, layout=layout, targets={64: method},
                           registration=registration, regs=registers, eh=[], included=set(), lines=[], calls=[],
                           read=lambda register: registers["g" + register[1:]], clobber=registers.clear)
    if change not in (None, "inherited-base"):
        expected = "MethodInfo context" if change == "context" else "unsupported engine binding"
        with pytest.raises(Gap, match=expected):
            call(flow, 64)
        assert not flow.lines and not flow.calls
    else:
        call(flow, 64)
        assert flow.lines == ["base.LateUpdate();"]
        assert flow.calls == [dict(pc=32, method=0, target=64, engineBinding="unity-protected-base")]


def test_direct_unity_protected_property_requires_registered_accessors():
    from grea.recovery.code.arm64.player_calls import direct_engine_base_call

    getter = dict(index=0, declaringType=0, name="get_graphic", flags=0x884, genericContainerIndex=-1, slot=65535)
    registration = SimpleNamespace(parent=lambda _: 0,
                                   declared_property=lambda _: SimpleNamespace(name="graphic"))
    flow = SimpleNamespace(method={"declaringType": 1, "flags": 6}, registration=registration)
    assert direct_engine_base_call(flow, getter, Operand(1, "this"))
    registration.declared_property = lambda _: None
    assert not direct_engine_base_call(flow, getter, Operand(1, "this"))


def test_inherited_field_offset_selects_declaring_type_and_rejects_overlap():
    from grea.recovery.code.arm64.layout import Field
    from grea.recovery.code.arm64.player_flow import PlayerFlow
    fields={0:{24:Field(4,0,"value","int",24)},1:{32:Field(5,1,"value","int",32)}}
    f=PlayerFlow.__new__(PlayerFlow)
    f.owners={0,1}
    f.registration=SimpleNamespace(parent=lambda k:0 if k==1 else "object")
    f.layout=SimpleNamespace(field_map=fields.__getitem__,assembly={0:"App",1:"App"},names={0:("Example","Base"),1:("Example","Derived")},
                             types={0:{"genericContainerIndex":-1},1:{"genericContainerIndex":-1}},
                             fields={4:{"name":"value"},5:{"name":"value"}},is_ref=lambda k:k in (0,1))
    receiver=Operand(1,"entry")
    assert f.get_field(receiver,24)==(fields[0][24],"((global::Example.Base)entry).value")
    assert f.get_field(receiver,32)==(fields[1][32],"entry.value")
    fields[1][24]=None
    with pytest.raises(Gap,match="unresolved field"): f.get_field(receiver,24)


@pytest.mark.parametrize("flags", [6, 4, 0x16, 0x26])
def test_engine_reference_fields_require_registered_public_instance_storage(flags):
    from grea.recovery.code.arm64.layout import Field
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    flow.owners = set()
    flow.registration = SimpleNamespace(empty_array_element=lambda _: None)
    field = Field(0, 1, "index", "int", 16)
    flow.layout = SimpleNamespace(
        is_ref=lambda kind: kind == 1,
        assembly={1: "UnityEngine.CoreModule"},
        fields=[dict(typeIndex=0, name="index")],
        field_map=lambda _: {16: field},
        descriptor=lambda _: (0, flags),
    )
    receiver = Operand(1, "entry")
    if flags == 6:
        assert flow.get_field(receiver, 16) == (field, "entry.index")
    else:
        with pytest.raises(Gap, match="owner outside projection"):
            flow.get_field(receiver, 16)
    with pytest.raises(Gap, match="owner outside projection"):
        flow.get_field(receiver, 20)


def test_word_store_accepts_only_the_proven_32_bit_enum_representation():
    from grea.recovery.code.arm64.player_calls import as_value
    layout=SimpleNamespace(bits={1:3},types={1:{"parentTypeIndex":-1}},scalar=lambda k:"uint")
    assert as_value(layout,Operand(1,"mode",width=32),"int")=="unchecked((int)(mode))"
    with pytest.raises(Gap): as_value(layout,Operand(1,"mode",width=64),"int")
    layout.scalar=lambda k:"short"
    with pytest.raises(Gap): as_value(layout,Operand(1,"mode",width=32),"int")


def test_zero_extended_byte_argument_and_indexed_low_byte_store():
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_calls import as_value, number
    layout=SimpleNamespace(is_ref=lambda _:False)
    assert as_value(layout,Operand("byte","frame",width=32),"int")=="(int)(frame)"
    with pytest.raises(Gap): as_value(layout,Operand("byte","frame",width=64),"int")
    assert as_value(layout,Operand("bool","enabled",width=32),"byte")=="(byte)(enabled ? 1 : 0)"
    with pytest.raises(Gap): as_value(layout,Operand("bool","enabled",width=64),"byte")
    registers={"x11":Operand("arrayData","payload","byte[]"),"w13":number(0x180,32)}
    flow=SimpleNamespace(layout=layout,read=registers.__getitem__,regs={"g9":number(3,64)},lines=[])
    blocks=object.__new__(Blocks)
    blocks.flow=flow
    assert blocks.arithmetic("strb",["w13","[x11","x9]"])
    assert flow.lines==["payload[3L] = 128;"]
    registers["x11"]=Operand("arrayData","characters","char[]")
    assert not blocks.arithmetic("strb",["w13","[x11","x9]"])


def test_displaced_stack_address_remains_in_the_current_frame():
    from grea.recovery.code.arm64.player_blocks import Blocks

    registers = {"g8": Operand("stack", data=-96)}
    flow = SimpleNamespace(regs=registers, frame=SimpleNamespace(sp=-128),
                           async_builder_address=lambda *_: None)
    blocks = Blocks.__new__(Blocks)
    blocks.flow = flow
    assert blocks.arithmetic("add", ["x26", "x8", "#0xc"])
    assert registers["g26"] == Operand("stack", data=-84)
    assert blocks.arithmetic("sub", ["x24", "x8", "#0x20"])
    assert registers["g24"] == Operand("stack", data=-128)

    with pytest.raises(Gap, match="stack displacement"):
        blocks.arithmetic("add", ["x26", "x8", "#0x60"])
    with pytest.raises(Gap, match="stack displacement"):
        blocks.arithmetic("sub", ["x26", "x8", "#0x21"])
    assert registers["g26"] == Operand("stack", data=-84)


def test_rectangular_row_major_load_and_store_preserve_bounds_and_64_bit_index():
    from grea.recovery.code.arm64.layout import Layout
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_flow import PlayerFlow
    flow=PlayerFlow.__new__(PlayerFlow)
    flow.layout=Layout.__new__(Layout)
    flow.counter,flow.lines=0,[]
    flow.regs={"g1":Operand("int[,]","board"),"g2":number(0x100000005,64)}
    graph=Blocks.__new__(Blocks)
    graph.flow=flow
    bounds=flow.loaded(flow.read("x1"),16,"x5",8)
    assert bounds==Operand("matrixBounds","board",data="int[,]")
    flow.loaded(bounds,16,"x4",8)
    assert flow.lines[-1].endswith("(ulong)board.GetLongLength(1);")
    assert graph.arithmetic("add",["x3","x1","x2","lsl #2"])
    address=flow.read("x3")
    assert "4294967301UL" in address.text
    assert flow.loaded(address,32,"w0",4).kind=="int"
    flow.write(address,32,4,number(9,32))
    assert flow.lines[-1].endswith(" = 9;")
    assert all(part in flow.lines[-1] for part in ("GetLowerBound(0)","GetLowerBound(1)"," / "," % "))
    assert sum("IndexOutOfRangeException" in line for line in flow.lines)==2


@pytest.mark.parametrize("source,allowed",[("int[]",True),("uint[]",False)])
def test_collection_copy_constructor_preserves_the_registered_sequence_element(source,allowed):
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_constructors import collection_call
    owner=ClosedReference(1,("int",))
    method=dict(name=".ctor",flags=6,parameterCount=1,index=17)
    layout=SimpleNamespace(assembly={1:"mscorlib",2:"mscorlib"},names={1:("System.Collections.Generic","List`1"),
            2:("System.Collections.Generic","IEnumerable`1")},parameters=lambda m,resolve:[(resolve(4),"values")])
    allocation=Operand("allocation",data=(owner,64))
    flow=SimpleNamespace(layout=layout,pc=80,eh=[],allowed=set(),regs={"g0":allocation},calls=[],
        frame=SimpleNamespace(slots={}),include_reference=lambda k:None,local=lambda k,s:Operand(k,s),clobber=lambda:None,
        read=lambda x:allocation if x=="x0" else Operand(source,"input"),registration=SimpleNamespace(generic_type=lambda i,o:ClosedReference(2,o.arguments)))
    if not allowed:
        with pytest.raises(Gap): collection_call(flow,92,method,owner,12)
        assert not flow.calls
    else:
        assert collection_call(flow,92,method,owner,12)
        assert flow.regs["g0"].text=="new global::System.Collections.Generic.List<int>(input)"
        assert flow.calls==[dict(pc=80,method=17,methodSpec=12,target=92)]


@pytest.mark.parametrize("capacity", [0, 256, -1])
@pytest.mark.parametrize("collection", ["Queue", "Stack"])
def test_capacity_constructor_preserves_the_signed_argument(capacity, collection):
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_constructors import collection_call

    owner = ClosedReference(1, ("string",))
    allocation = Operand("allocation", data=(owner, 64))
    layout = SimpleNamespace(
        assembly={1: "mscorlib"}, names={1: ("System.Collections.Generic", collection + "`1")},
        parameters=lambda method, resolve: [("int", "capacity")], is_ref=lambda _: False,
    )
    flow = SimpleNamespace(
        layout=layout, pc=80, eh=[], calls=[], allowed=set(), regs={"g0": allocation, "g19": allocation},
        read={"x0": allocation, "w1": number(capacity, 32)}.__getitem__,
        frame=SimpleNamespace(slots={}), registration=SimpleNamespace(),
        include_reference=lambda _: None, local=lambda kind, code: Operand(kind, code), clobber=lambda: None,
    )
    constructor = dict(index=4, name=".ctor", flags=6, parameterCount=1)
    assert collection_call(flow, 92, constructor, owner, 7)
    assert flow.regs["g19"].text == f"new global::System.Collections.Generic.{collection}<string>({capacity})"
    assert flow.calls == [{"pc": 80, "method": 4, "methodSpec": 7, "target": 92}]


@pytest.mark.parametrize("name, kind, suffix", [("get_Count", "int", "Count"), ("Dequeue", "string", "Dequeue()")])
def test_queue_context_binds_the_original_member_and_return_type(name, kind, suffix):
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_collections import framework_member

    owner = ClosedReference(1, ("string",))
    receiver = Operand(owner, "pending")
    layout = SimpleNamespace(
        assembly={1: "mscorlib"}, names={1: ("System.Collections.Generic", "Queue`1")},
        parameters=lambda method, resolve: (), is_ref=lambda item: item in ("string", owner),
    )
    flow = SimpleNamespace(
        layout=layout, registration=SimpleNamespace(generic_type=lambda index, current: kind),
        pc=80, eh=[], calls=[], regs={}, read={"x0": receiver}.__getitem__,
        clobber=lambda: None, local=lambda result, text: Operand(result, text),
    )
    method = dict(index=4, flags=6, name=name, parameterCount=0, returnTypeIndex=2)

    assert framework_member(flow, None, method, owner, 7)
    assert flow.regs["g0"] == Operand(kind, f"pending.{suffix}")
    assert flow.calls == [{"pc": 80, "method": 4, "contextMethodSpec": 7}]


@pytest.mark.parametrize("key",["int","ulong"])
def test_dictionary_null_comparer_keeps_the_exact_overload(key):
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_constructors import collection_call
    from grea.recovery.code.arm64.player_calls import number
    owner=ClosedReference(1,(key,"string"))
    comparer=ClosedReference(2,(key,))
    layout=SimpleNamespace(assembly={1:"mscorlib",2:"mscorlib"},names={
        1:("System.Collections.Generic","Dictionary`2"),2:("System.Collections.Generic","IEqualityComparer`1")},
        parameters=lambda m,resolve:[(resolve(4),"comparer")])
    allocation=Operand("allocation",data=(owner,64))
    flow=SimpleNamespace(layout=layout,allowed=set(),eh=(),pc=80,regs={"g0":allocation},calls=[],
        frame=SimpleNamespace(slots={}),include_reference=lambda k:None,local=lambda k,s:Operand(k,s),clobber=lambda:None,
        read=lambda x:allocation if x=="x0" else number(0,64),registration=SimpleNamespace(generic_type=lambda i,o:comparer))
    assert collection_call(flow,None,dict(name=".ctor",flags=6,parameterCount=1,index=4),owner,7)
    assert flow.regs["g0"].text.endswith(f"((global::System.Collections.Generic.IEqualityComparer<{key}>)null)")
    assert flow.calls==[dict(pc=80,method=4,contextMethodSpec=7)]


@pytest.mark.parametrize("name,bits,flags,assembly,matched",[
    ("ValueCollection",0,2,"mscorlib",True),("ValueCollection.Enumerator",1,2,"mscorlib",True),
    ("ValueCollection.Enumerator",0,2,"mscorlib",False),("ValueCollection",0,1,"mscorlib",False),
    ("ValueCollection",0,2,"Other",False),("KeyCollection.Enumerator",1,2,"mscorlib",False)])
def test_dictionary_value_members_match_framework_visibility_and_storage(name,bits,flags,assembly,matched):
    from grea.recovery.code.arm64.layout import ClosedReference,dictionary_values_member
    from grea.recovery.code.arm64.components import qualified
    layout=SimpleNamespace(assembly={1:assembly},names={1:("System.Collections.Generic","Dictionary`2."+name)},
        bits={1:bits},types={1:{"flags":flags}})
    assert bool(dictionary_values_member(layout,1)) is matched
    if matched:
        assert qualified(layout,ClosedReference(1,("ulong","string")))==f"global::System.Collections.Generic.Dictionary<ulong, string>.{name}"


@pytest.mark.parametrize("assembly,argument,matches",[("mscorlib",3,True),("mscorlib",4,False),("Other",3,False)])
def test_reference_vector_assigns_to_the_matching_framework_readonly_list(assembly,argument,matches):
    from grea.recovery.code.arm64.layout import ClosedReference,ReferenceVector
    from grea.recovery.code.arm64.player_calls import accepts
    layout=SimpleNamespace(assembly={1:assembly},names={1:("System.Collections.Generic","IReadOnlyList`1")},
        types={1:{"flags":32}},is_ref=lambda kind:True)
    assert accepts(layout,ReferenceVector(3),ClosedReference(1,(argument,))) is matches


@pytest.mark.parametrize("assembly,argument,matches", [("mscorlib", 3, True), ("mscorlib", 4, False), ("Other", 3, False)])
def test_list_assigns_to_the_exact_framework_readonly_list(assembly, argument, matches):
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_calls import accepts

    layout = SimpleNamespace(
        assembly={1: "mscorlib", 2: assembly},
        names={1: ("System.Collections.Generic", "IReadOnlyList`1"), 2: ("System.Collections.Generic", "List`1")},
        types={1: {"flags": 32}, 2: {"parentTypeIndex": -1}}, is_ref=lambda kind: True,
    )
    assert accepts(layout, ClosedReference(2, (3,)), ClosedReference(1, (argument,))) is matches


@pytest.mark.parametrize("shape,position",[((3,),2),((4,5,3),2),((5,4,3),None),((4,3),None)])
def test_parented_engine_clone_counts_homogeneous_float_arguments_outside_integer_registers(shape,position,monkeypatch):
    from grea.recovery.code.arm64 import player_calls
    layout=SimpleNamespace(assembly={i:"UnityEngine.CoreModule" for i in range(6)},types={1:{"parentTypeIndex":8}},
        names={0:("UnityEngine","Object"),1:("UnityEngine","GameObject"),3:("UnityEngine","Transform"),4:("UnityEngine","Vector3"),5:("UnityEngine","Quaternion")},
        descriptor=lambda idx:(0,0x12<<16),kind=lambda idx:0,parameters=lambda m,resolve:[(k,"") for k in (1,*shape)])
    monkeypatch.setattr(player_calls,"result_type",lambda *args:1)
    # Concrete-to-Object assignability (including the generic type argument) is checked before the ABI.
    layout.types[0]={"flags":0}
    method={"declaringType":0,"name":"Instantiate","flags":0x16}
    assert player_calls.instantiate_context(SimpleNamespace(layout=layout,registration=None),method,(),(1,))==position


def test_scaled_reference_store_reuses_the_checked_array_index():
    from grea.recovery.code.arm64.layout import ReferenceVector
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_calls import number
    vector=ReferenceVector(12)
    regs={"x0":Operand(vector,"entries"),"x4":number(6,64),"x1":Operand(12,"value")}
    layout=SimpleNamespace(is_ref=lambda k:k in (12,vector))
    flow=SimpleNamespace(layout=layout,read=regs.__getitem__,lines=[],pc=120,
        ins={100:("ldr","w8, [x0, #0x18]"),104:("sub","x9, x4, #4"),108:("cmp","x9, x8"),
             112:("b.hs","#0xb4"),116:("cmp","x4, #9")})
    blocks=object.__new__(Blocks)
    blocks.flow=flow
    args=["x1","[x0","x4","lsl #3]"]
    assert blocks.arithmetic("str",args)
    assert flow.lines==["entries[unchecked((long)(6UL - 4UL))] = value;"]
    flow.ins[100]=("ldr","w8, [x5, #0x18]")
    assert not blocks.arithmetic("str",args)
    assert len(flow.lines)==1


@pytest.mark.parametrize("change", [None, "different-bound", "branch-entry"])
def test_second_array_access_reuses_only_the_checked_payload_index(change):
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_calls import number

    operations = [
        ("ldr", "w9, [x21, #0x18]"), ("sub", "x8, x23, #4"), ("cmp", "w8, w9"), ("b.hs", "#0x200"),
        ("str", "x22, [x21, x23, lsl #3]"), ("ldr", "x21, [x19, #0x30]"), ("cbz", "x21, #0x210"),
        ("ldr", "w9, [x21, #0x18]"), ("cmp", "w8, w9"), ("b.hs", "#0x200"),
    ]
    if change == "different-bound":
        operations[-2] = ("cmp", "w7, w9")
    graph = Blocks.__new__(Blocks)
    graph.labels = {0x100} if change == "branch-entry" else set()
    graph.flow = SimpleNamespace(ins={0xe0 + 4 * i: op for i, op in enumerate(operations)}, read=lambda _: number(6, 64))

    assert graph.header_relative_array_index("x21", "x23", 4, 0x108) == (
        "unchecked((long)(6UL - 4UL))" if change is None else None)


def test_scaled_reference_load_accepts_the_same_32_bit_bounds_check():
    from grea.recovery.code.arm64.layout import ReferenceVector
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_calls import number
    vector = ReferenceVector(12)
    regs = {"x8": Operand(vector, "entries"), "x20": number(6, 64)}
    flow = SimpleNamespace(read=regs.__getitem__, regs={}, local=lambda kind, text: Operand(kind, text), pc=116,
                           ins={100: ("ldr", "w9, [x8, #0x18]"), 104: ("sub", "x10, x20, #4"),
                                108: ("cmp", "w10, w9"), 112: ("b.hs", "#0x90")})
    blocks = object.__new__(Blocks)
    blocks.flow = flow
    args = ["x0", "[x8", "x20", "lsl #3]"]
    assert blocks.arithmetic("ldr", args)
    assert flow.regs["g0"] == Operand(12, "entries[unchecked((long)(6UL - 4UL))]")
    flow.ins[108] = ("cmp", "w10, w8")
    assert not blocks.arithmetic("ldr", args)


def test_exact_runtime_type_load_keeps_the_scheduled_receiver_copy():
    from grea.recovery.code.arm64.player_blocks import Blocks

    flow = SimpleNamespace(pc=0x100, ins={
        0x104: ("mov", "x23, x0"),
        0x108: ("ldr", "x8, [x8]"),
        0x10c: ("cmp", "x9, x8"),
    }, layout=SimpleNamespace(is_ref=lambda kind: kind == 12),
        read=lambda register: {"x0": Operand(12, "receiver")}[register],
        regs={"g8": Operand("slot", data=(0x600, 1, 42))}, guards={0x600})
    blocks = object.__new__(Blocks)
    blocks.flow = flow

    assert blocks.type_load("ldr", "x9, [x0]")
    assert flow.regs.pop("g9") == Operand("runtimeClass", "receiver", 12)

    for clobbered in ("x8", "x9"):
        flow.ins[0x104] = ("mov", f"{clobbered}, x0")
        assert not blocks.type_load("ldr", "x9, [x0]")
    assert "g9" not in flow.regs


def test_array_type_mismatch_requires_the_verified_raise_sequence():
    from grea.recovery.code.arm64.player_blocks import array_type_mismatch_exit
    flow = SimpleNamespace(helpers={"arrayTypeMismatchException": 0x180, "raiseException": 0x190},
                           ins={0x104: ("mov", "x1, xzr"), 0x108: ("bl", "#0x190")}, eh=[])
    assert array_type_mismatch_exit(flow, 0x100, 0x180)
    flow.eh.append((0x108, 0x10c, 0x150, 1))
    assert not array_type_mismatch_exit(flow, 0x100, 0x180)
    flow.eh.clear()
    flow.ins[0x108] = ("bl", "#0x194")
    assert not array_type_mismatch_exit(flow, 0x100, 0x180)


@pytest.mark.parametrize(("kind", "register", "size", "result", "converter"), [
    ("float", "w8", 4, "int", "SingleToInt32Bits"),
    ("double", "x8", 8, "long", "DoubleToInt64Bits"),
])
def test_integral_load_of_floating_reference_keeps_its_raw_bits(kind, register, size, result, converter):
    from grea.recovery.code.arm64.player_flow import PlayerFlow
    flow = object.__new__(PlayerFlow)
    flow.layout = SimpleNamespace(is_ref=lambda _: False)
    flow.out_vectors = set()
    flow.local = lambda data_type, text: Operand(data_type, text)
    value = flow.loaded(Operand("managedAddress", "value", kind), 0, register, size)
    assert value == Operand(result, f"global::System.BitConverter.{converter}(value)")


def test_unity_color32_projects_a_word_only_for_the_proven_byte_union():
    import struct
    from grea.recovery.code.arm64.player_calls import as_value, native_width, number, packed_color32

    elf = SimpleNamespace(data=struct.pack("<I5i", 20, 16, 16, 17, 18, 19),
                          pointer={0x800: 0x100, 0x900: 0x104}.__getitem__,
                          offset=lambda address, size: address - 0x100)
    layout = SimpleNamespace(
        names={0: ("UnityEngine", "Color32")}, assembly={0: "UnityEngine.CoreModule"},
        bits={0: 1}, types={0: {"flags": 0x10, "fieldStart": 0, "fieldCount": 5}},
        fields=[{"name": name, "typeIndex": i} for i, name in enumerate(("rgba", "r", "g", "b", "a"))],
        descriptor=lambda i: (0, 6 if i else 1), kind=lambda i: "byte" if i else "int",
        elf=elf, size_ptrs=0x800, offset_ptrs=0x900, is_ref=lambda _: False)

    assert native_width(layout, 0) == 32
    assert as_value(layout, number(0xffe3eff3, 32), 0) == (
        "new global::UnityEngine.Color32 { r = 243, g = 239, b = 227, a = 255 }")
    assert word(SimpleNamespace(layout=layout), Operand(0, "color", width=32), 32) == (
        "(((uint)(color).r << 0) | ((uint)(color).g << 8) | ((uint)(color).b << 16) | ((uint)(color).a << 24))")
    elf.data = struct.pack("<I5i", 20, 16, 16, 17, 18, 18)
    assert not packed_color32(layout, 0)
    with pytest.raises(Gap, match="register value incompatible"):
        as_value(layout, number(0xffe3eff3, 32), 0)


def test_touch_memcpy_requires_a_complete_disjoint_private_record(monkeypatch):
    from grea.recovery.code.arm64 import player_input
    from grea.recovery.code.arm64.frame import PlayerFrame
    from grea.recovery.code.arm64.player_calls import number

    frame = PlayerFrame()
    frame.adjust(-192)
    value = Operand("byval", "touch", 42, width=544)
    frame.store(-184, 68, value)
    registers = {"g0": Operand("stack", data=-112), "g1": Operand("stack", data=-184), "g2": number(68, 32)}
    flow = SimpleNamespace(regs=registers, frame=frame, layout=SimpleNamespace(elf=None), pc=0x100,
                           calls=[], eh=[], clobber=registers.clear)
    monkeypatch.setattr(player_input, "touch_type", lambda layout, kind: kind == 42)
    monkeypatch.setattr(player_input, "plt_name", lambda elf, decoder, target: "memcpy" if target == 0x180 else "memmove")

    assert not player_input.copy_touch(flow, 0x184)
    registers["g0"] = Operand("stack", data=-132)
    assert not player_input.copy_touch(flow, 0x180)
    assert flow.calls == []

    registers["g0"] = destination = Operand("stack", data=-112)
    assert player_input.copy_touch(flow, 0x180)
    assert frame.load(-112, 68) == value
    assert registers == {"g0": destination}
    assert flow.calls == [dict(pc=0x100, target=0x180, indirectRecordCopyBytes=68)]


def test_legacy_touch_provider_emits_an_opt_in_query_and_preserves_the_native_fallback():
    from grea.recovery.code.arm64.player_input import TOUCH_BINDING, touch_expression

    original = "global::UnityEngine.Input.GetTouch(index)"
    registration = SimpleNamespace(engine_bindings=set())
    flow = SimpleNamespace(registration=registration, counter=0)
    assert touch_expression(flow, original, "[index]") == (original, {})
    assert flow.counter == 0

    registration.engine_bindings.add(TOUCH_BINDING)
    query, proof = touch_expression(flow, original, "[index]")
    assert proof == {"engineBinding": TOUCH_BINDING}
    assert query == (
        '(global::System.AppDomain.CurrentDomain.GetData("GREA.Unity.LegacyTouches") '
        'is global::System.Func<global::UnityEngine.Touch[]> legacyTouchSource1 '
        '? legacyTouchSource1()[index] : global::UnityEngine.Input.GetTouch(index))')


def test_unaligned_zero_store_preserves_the_prefix_of_an_integral_field():
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_flow import PlayerFlow
    fields = {44: SimpleNamespace(index=1, kind="uint", name="first"),
              48: SimpleNamespace(index=2, kind="uint", name="second"),
              52: SimpleNamespace(index=3, kind="bool", name="flag")}
    flow = object.__new__(PlayerFlow)
    flow.layout = SimpleNamespace(is_ref=lambda kind: kind == 1, scalar=lambda kind: kind,
                                  field_map=lambda _: fields)
    flow.get_field = lambda base, offset: (fields[offset], base.text + "." + fields[offset].name)
    flow.fields, flow.lines = set(), []
    flow.write(Operand(1, "target"), 45, 8, number(0, 64))
    assert flow.fields == {1, 2, 3}
    assert flow.lines == [
        "target.first = target.first & 255u;", "target.second = 0u;", "target.flag = false;",
    ]


def test_simd_zero_store_starting_in_a_long_preserves_its_low_word():
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    fields = {0x30: SimpleNamespace(index=1, kind="ulong", name="First"),
              0x38: SimpleNamespace(index=2, kind="ulong", name="Second"),
              0x40: SimpleNamespace(index=3, kind="float", name="Time")}
    flow = PlayerFlow.__new__(PlayerFlow)
    flow.layout = SimpleNamespace(is_ref=lambda kind: kind == 1, scalar=lambda kind: kind, field_map=lambda _: fields)
    flow.get_field = lambda obj, offset: (fields[offset], obj.text + "." + fields[offset].name)
    flow.fields, flow.lines = set(), []
    flow.write(Operand(1, "target"), 0x34, 16, number(0, 128))
    assert flow.lines == [
        "target.First = target.First & 4294967295UL;", "target.Second = 0UL;",
        "target.Time = global::System.BitConverter.Int32BitsToSingle(unchecked((int)0u));",
    ]
    assert flow.fields == {1, 2, 3}


@pytest.mark.parametrize("clear_offset", [0x38, 0x30])
def test_overlapping_zero_store_requires_immediate_complete_reference_clear(clear_offset):
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    fields = {0x38: SimpleNamespace(index=1, kind=2, name="active"),
              0x40: SimpleNamespace(index=2, kind="uint", name="count"),
              **{offset: SimpleNamespace(index=offset, kind="bool", name=f"flag{offset:x}")
                 for offset in range(0x44, 0x48)}}
    flow = PlayerFlow.__new__(PlayerFlow)
    flow.layout = SimpleNamespace(is_ref=lambda kind: kind in (1, 2), scalar=lambda kind: kind,
                                  field_map=lambda _: fields, bits={2: 0})
    flow.pc = 0x100
    flow.ins = {0x104: ("str", f"xzr, [x19, #{clear_offset:#x}]")}
    target = Operand(1, "target")
    flow.regs = {"g19": target}
    flow.fields, flow.lines = set(), []

    def get_field(instance, offset):
        field = fields.get(offset)
        if not field:
            raise Gap("unresolved field")
        return field, instance.text + "." + field.name

    flow.get_field = get_field
    if clear_offset != 0x38:
        with pytest.raises(Gap, match="unresolved field"):
            flow.write(target, 0x3f, 8, number(0, 64))
        assert flow.lines == []
    else:
        flow.write(target, 0x3f, 8, number(0, 64))
        flow.write(target, 0x38, 8, number(0, 64))
        assert flow.lines == [
            "target.count = 0u;", "target.flag44 = false;", "target.flag45 = false;", "target.flag46 = false;",
            "target.active = null;",
        ]


@pytest.mark.parametrize("interleaving", [
    ("strb", "wzr, [x19, #0x54]"),
    ("ldr", "x0, [x19, #0x38]"),
    ("strb", "wzr, [x19, #0x39]"),
    ("strb", "wzr, [x20, #0x54]"),
])
def test_split_vector_reference_clear_requires_only_nonoverlapping_same_object_stores(interleaving):
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    fields = {
        0x2c: SimpleNamespace(index=1, kind="float", name="time"),
        0x30: SimpleNamespace(index=2, kind=2, name="current"),
        0x38: SimpleNamespace(index=3, kind=2, name="last"),
    }
    flow = PlayerFlow.__new__(PlayerFlow)
    flow.layout = SimpleNamespace(
        is_ref=lambda kind: kind in (1, 2), scalar=lambda kind: kind,
        field_map=lambda _: fields, bits={2: 0},
    )
    instance = Operand(1, "target")
    flow.regs = {"g19": instance}
    flow.ins = {0x104: interleaving, 0x108: ("str", "wzr, [x19, #0x3c]")}
    flow.pc = 0x100
    flow.eh, flow.lines, flow.fields, flow.guards = [], [], set(), set()

    def get_field(receiver, offset):
        assert receiver == instance
        if offset not in fields:
            raise Gap("unresolved field")
        field = fields[offset]
        return field, f"{receiver.text}.{field.name}"

    flow.get_field = get_field
    if interleaving[1] == "wzr, [x19, #0x54]":
        flow.write(instance, 0x2c, 16, number(0, 128))
        assert flow.lines == [
            "target.time = global::System.BitConverter.Int32BitsToSingle(unchecked((int)0u));",
            "target.current = null;",
        ]
        flow.pc = 0x108
        flow.write(instance, 0x3c, 4, number(0, 32))
        assert flow.lines[-1] == "target.last = null;"
        assert flow.fields == {1, 2, 3}
    else:
        with pytest.raises(Gap, match="partial managed field write"):
            flow.write(instance, 0x2c, 16, number(0, 128))
        assert not flow.lines
    assert not flow.guards


@pytest.mark.parametrize("destination_type", ["string", "long"])
def test_paired_native_field_copy_preserves_the_reference_lane(destination_type):
    from grea.recovery.code.arm64.player_aggregates import adjacent_vector_load
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    fields = {0x20: (0, "ulong", "Id"), 0x28: (1, "string", "Name"),
              0x10: (2, "ulong", "Id"), 0x18: (3, destination_type, "Name")}
    flow = PlayerFlow.__new__(PlayerFlow)
    flow.layout = SimpleNamespace(is_ref=lambda kind: kind in (1, "string"), scalar=lambda kind: kind)
    flow.fields, flow.lines, flow.counter = set(), [], 0

    def get_field(owner, offset):
        index, kind, name = fields[offset]
        return SimpleNamespace(index=index, kind=kind), owner.text + "." + name

    flow.get_field = get_field
    pair = adjacent_vector_load(flow, Operand(1, "source"), 0x20)
    assert pair == Operand("fieldVector", "nativeValue1", ((0, "ulong"), (8, "string")), 128)
    assert flow.lines == ["var nativeValue1 = (source.Id, source.Name);"]
    if destination_type == "string":
        flow.write(Operand(1, "target"), 0x10, 16, pair)
        assert flow.lines[1:] == ["target.Id = nativeValue1.Item1;", "target.Name = nativeValue1.Item2;"]
        assert flow.fields == {0, 1, 2, 3}
    else:
        with pytest.raises(Gap, match="native store spans incompatible fields"):
            flow.write(Operand(1, "target"), 0x10, 16, pair)
        assert len(flow.lines) == 1 and flow.fields == {0, 1}


def test_word_load_reads_only_the_lower_half_of_a_registered_long():
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    flow.layout = SimpleNamespace(is_ref=lambda kind: kind in (1, "string"), scalar=lambda kind: kind,
                                  types={1: {"flags": 0}}, bits={1: 0})
    flow.get_field = lambda obj, offset: (SimpleNamespace(index=0, kind="long"), "record.Timestamp")
    flow.local = lambda kind, expression: Operand(kind, expression, width=32)
    flow.fields, flow.owners = set(), {1}
    flow.registration = SimpleNamespace(external_field_read=lambda *_: None)
    assert flow.loaded(Operand(1, "record"), 0x10, "w4", 4) == Operand(
        "uint", "unchecked((uint)(record.Timestamp))", width=32)
    assert flow.fields == {0}


def test_simd_load_recovers_each_four_byte_field_before_the_copy():
    from grea.recovery.code.arm64.player_aggregates import adjacent_vector_load

    kinds = ("int", "uint", "float", "int")
    flow = SimpleNamespace(
        get_field=lambda obj, offset: (SimpleNamespace(kind=kinds[offset // 4], index=offset // 4),
                                       f"source.Lane{offset // 4}"),
        fields=set(), lines=[], counter=0,
    )
    vector = adjacent_vector_load(flow, Operand(1, "source"), 0)
    assert vector.data == tuple((4 * index, kind) for index, kind in enumerate(kinds))
    assert flow.lines == ["var nativeValue1 = (source.Lane0, source.Lane1, source.Lane2, source.Lane3);"]
    assert flow.fields == {0, 1, 2, 3}


def test_simd_extract_then_unzip_keeps_field_order_and_types():
    from grea.recovery.code.arm64.player_blocks import Blocks

    graph = Blocks.__new__(Blocks)
    lanes = ((0, "int"), (4, "uint"), (8, "float"), (12, "int"))
    vector = Operand("fieldVector", "original", lanes, 128)
    graph.flow = SimpleNamespace(regs={"v0": vector}, lines=[], counter=0)
    assert graph.arithmetic("ext", ["v1.16b", "v0.16b", "v0.16b", "#4"])
    assert graph.arithmetic("uzp2", ["v0.4s", "v0.4s", "v1.4s"])
    assert graph.flow.lines == [
        "var nativeValue1 = (original.Item2, original.Item3, original.Item4, original.Item1);",
        "var nativeValue2 = (original.Item2, original.Item4, nativeValue1.Item2, nativeValue1.Item4);",
    ]
    assert graph.flow.regs["v0"].data == ((0, "uint"), (4, "int"), (8, "float"), (12, "int"))
    graph.flow.regs["v0"] = Operand("fieldVector", "pair", ((0, "long"), (8, "string")), 128)
    assert graph.arithmetic("ext", ["v1.16b", "v0.16b", "v0.16b", "#8"])
    assert graph.flow.regs["v1"].data == ((0, "string"), (8, "long"))
    assert graph.flow.lines[-1] == "var nativeValue3 = (pair.Item2, pair.Item1);"
    with pytest.raises(Gap, match="SIMD shuffle would split a managed field"):
        graph.arithmetic("ext", ["v1.16b", "v0.16b", "v0.16b", "#4"])


def test_allocation_null_guard_only_follows_an_unconditional_branch_to_the_helper():
    from grea.recovery.code.arm64.player_blocks import Blocks
    blocks=object.__new__(Blocks)
    blocks.flow=SimpleNamespace(ins={100:("b","#0x70"),112:("bl","#0x90")},helpers={"nullException":144})
    assert blocks.raises_null(100) and blocks.raises_null(112)
    blocks.flow.ins[112]=("bl","#0x94")
    assert not blocks.raises_null(100)
    blocks.flow.ins[112]=("bl","#0x90")
    blocks.flow.ins[100]=("b.eq","#0x70")
    assert not blocks.raises_null(100)


def test_owner_of_nested_shared_context_must_exist_and_match_the_entire_path():
    from grea.recovery.code.arm64.player_specializations import bindings,child_context,context_path,specialization_name
    assert child_context(child_context(17,3),4)==(17,3,4)
    assert context_path([17,{"virtualSlot":3},4])==(17,~3,4)
    assert specialization_name((17,~3,4))=="GreaMethodSpec17Virtual3Context4"
    reg=SimpleNamespace(layout=SimpleNamespace())
    row=dict(contextOf=[17,3],slot=4,canonicalMethodSpec=8,rva=32,sha256="unread")
    with pytest.raises(ValueError,match="requires a selected parent"): bindings(reg,[row],set())
    for invalid in ([17],[],[17,True],[-1,3],"17",[17,{"virtualSlot":65536}],[17,-4],[17,{"virtualSlot":False}]):
        with pytest.raises(ValueError,match="parent specialization path"):
            bindings(reg,[dict(row,contextOf=invalid)],set())


@pytest.mark.parametrize("name,kind,accepted", [
    ("get_IsReady", "bool", True),
    ("get_Count", "int", False),
    ("IsReady", "bool", False),
])
def test_registered_static_boolean_getter_on_closed_class(monkeypatch,name,kind,accepted):
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64 import player_specializations
    from grea.recovery.io import sha

    owner=ClosedReference(0,("object",))
    method=dict(index=0,declaringType=0,name=name,flags=0x896,genericContainerIndex=-1,returnTypeIndex=2)
    layout=SimpleNamespace(types=[dict(flags=1,methodStart=0,methodCount=1)],methods=[method],
        assembly=["Example"],names=[("Example","Holder`1")],is_ref=lambda value:value=="object",
        parameters=lambda method,resolve:[])
    registration=SimpleNamespace(layout=layout,method_class=lambda spec:owner,
        generic_type=lambda index,closed:kind,generic_call=lambda spec,address:(method,owner.arguments,()))
    body=b"exact body"
    monkeypatch.setattr(player_specializations,"exact_body",lambda layout,address:body)
    rows=[dict(methodSpec=1,rva=16,sha256=sha(body))]
    if accepted:
        bound=player_specializations.bindings(registration,rows,set())
        assert bound[1]["classArguments"]==["object"] and bound[1]["emittedName"]=="GreaMethodSpec1"
    else:
        with pytest.raises(ValueError,match="closed static reference-returning specialization"):
            player_specializations.bindings(registration,rows,set())


def test_nested_closed_owner_collects_all_required_local_types(monkeypatch):
    from grea.recovery.code.arm64 import player_specializations
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.io import sha

    inner = ClosedReference(1, (ClosedReference(3, (2,)), 4))
    owner = ClosedReference(0, (inner,))
    method = dict(index=0, declaringType=0, name="get_Instance", flags=0x16,
                  genericContainerIndex=-1, returnTypeIndex=4)
    layout = SimpleNamespace(assembly=["Example"] * 3 + ["mscorlib", "UnityEngine.CoreModule"],
                             types=[dict(methodStart=0, methodCount=1, flags=1)] * 5, methods=[method],
                             names=[("Example", "Holder`1"), ("Example", "Pool`2"),
                                    ("Example", "Entry"), ("System.Collections.Generic", "List`1"),
                                    ("UnityEngine", "Transform")],
                             is_ref=lambda kind: isinstance(kind, ClosedReference),
                             parameters=lambda *_: ())
    registration = SimpleNamespace(layout=layout, method_class=lambda _: owner,
                                   generic_type=lambda *_: inner,
                                   generic_call=lambda *_: (method, owner.arguments, ()))
    body = b"exact body"
    monkeypatch.setattr(player_specializations, "exact_body", lambda *_: body)
    owners = set()
    player_specializations.bindings(registration, [dict(methodSpec=1, rva=16, sha256=sha(body))], owners)
    assert owners == {0, 1, 2}


@pytest.mark.parametrize(("kind", "raw", "argument"), [
    ("byte", 266, "(byte)(10)"),
    ("sbyte", 255, "(sbyte)(-1)"),
    ("short", 65534, "(short)(-2)"),
    ("ushort", 65535, "(ushort)(65535)"),
    ("float", 0, None),
])
def test_projected_virtual_tail_call_keeps_narrow_argument_type(kind, raw, argument):
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    method = dict(index=10, declaringType=0, name="Apply", flags=0x46, slot=4, returnTypeIndex=1)
    flow = PlayerFlow.__new__(PlayerFlow)
    flow.layout = SimpleNamespace(methods={10: method}, assembly=["Example"], bits=[0],
                                  types=[dict(genericContainerIndex=-1)], is_ref=lambda k: k == 0,
                                  parameters=lambda m, resolve: [(kind, "value"), ("bool", "visible")])
    flow.registration = SimpleNamespace(kind=lambda index: "void", nongeneric_children={},
                                        object_type=None, system_string=None)
    flow.allowed = {10}
    flow.regs = {"g0": Operand(0, "this"), "g1": number(raw, 32), "g2": number(0, 32),
                 "g4": Operand("virtualCode", "this", 10)}
    flow.regs["g2" if kind == "float" else "g3"] = Operand("virtualInfo", "this", 10)
    flow.eh, flow.lines, flow.calls = [], [], []
    flow.ins = {100: ("br", "x4")}
    flow.frame = SimpleNamespace(sp=0)
    flow.return_kind = "void"

    if argument is None:
        with pytest.raises(Gap, match="unsupported managed virtual parameter ABI"):
            flow.region(100, 104, 0)
    else:
        assert flow.region(100, 104, 0)
        assert flow.lines == [f"this.Apply({argument}, false);", "return;"]
        assert flow.calls == [dict(pc=100, virtualMethod=10, slot=4)]


@pytest.mark.parametrize("change", [None, "missingLanding", "differentIndex", "differentBuffer", "unprovenThrow", "clobberedLength"])
def test_protected_byte_buffer_compaction_preserves_exceptional_side_effects(monkeypatch, change):
    from grea.recovery.code.arm64 import player_eh

    ops = {}

    def instructions(start, rows):
        for index, instruction in enumerate(rows):
            op, _, operands = instruction.partition(" ")
            ops[start + 4 * index] = op, operands

    instructions(0x200, [
        "mov x24, x1", "cmp w24, #1", "mov x23, x0", "b.eq #0x234",
        "mov w8, #1", "cmp w24, w8", "b.ne #0x3a0", "mov x0, x23",
        "bl #0x1000", "ldr x24, [x0]", "bl #0x1004", "mov w25, wzr", "b #0x320",
    ])
    instructions(0x234, [
        "mov x0, x23", "bl #0x1000", "mov x23, x0", "adrp x0, #0x8000",
        "ldr x0, [x0, #8]", "bl #0x48", "ldr x8, [x23]", "ldr x1, [x8]",
        "bl #0x4c", "tbz w0, #0, #0x270", "ldr x23, [x23]", "bl #0x1004",
        "mov x0, x23", "bl #0xa0", "b #0x3a0", "mov w0, #8",
        "bl #0x1008", "ldr x8, [x23]", "str x8, [x0]", "adrp x1, #0x9000",
        "add x1, x1, #8", "mov x2, xzr", "bl #0x100c",
    ])
    instructions(0x2a0, ["b #0x2a4", "mov x24, x1", "mov x23, x0", "b #0x210"])
    instructions(0x320, [
        "ldr w8, [x19, #0x28]", "subs w23, w8, w20", "b.mi #0x348", "ldr x0, [x19, #0x20]",
        "mov w1, w20", "mov w3, wzr", "mov w4, w23", "mov x2, x0", "mov x5, xzr",
        "bl #0x2000", "str w23, [x19, #0x28]", "cbnz x24, #0x380",
    ])
    instructions(0x380, ["mov x0, x24", "bl #0xa4"])
    if change == "differentIndex":
        ops[0x330] = "mov", "w1, w21"
    if change == "differentBuffer":
        ops[0x32c] = "ldr", "x0, [x22, #0x20]"
    if change == "clobberedLength":
        ops[0x324] = "subs", "w24, w8, w20"
        ops[0x338] = "mov", "w4, w24"
        ops[0x348] = "str", "w24, [x19, #0x28]"
    symbols = {0x1000: "__cxa_begin_catch", 0x1004: "__cxa_end_catch",
               0x1008: "__cxa_allocate_exception", 0x100c: "__cxa_throw"}
    monkeypatch.setattr(player_eh, "plt_name", lambda elf, decoder, address: symbols.get(address))
    monkeypatch.setattr(player_eh, "exception_wrapper", lambda *args: True)
    monkeypatch.setattr(player_eh, "managed_rethrow_wrapper",
                        lambda flow, address, *_: address != 0xa4 or change != "unprovenThrow")
    layout = SimpleNamespace(elf=None, names={1: ("System", "Buffer"), 2: ("System", "Array")},
                             assembly={1: "mscorlib", 2: "mscorlib"},
                             parameters=lambda m, resolver: [(k, "") for k in (2, "int", 2, "int", "int")])
    fields = {0x28: (SimpleNamespace(index=3, kind="int"), "source.Count"),
              0x20: (SimpleNamespace(index=4, kind="byte[]"), "source.Bytes")}
    operands = {"x19": Operand(1, "source"), "w20": Operand("int", "consumed", width=32)}
    sites = [(0x160, 0x164, 0x200, 3)]
    if change != "missingLanding":
        sites.append((0x264, 0x26c, 0x2a0, 3))
    flow = SimpleNamespace(ins=ops, eh=sites, layout=layout, fields=set(), read=operands.__getitem__,
                           helpers={"resolveMetadata": 0x48, "classAssignable": 0x4c},
                           get_field=lambda receiver, offset: fields[offset],
                           targets={0x2000: dict(name="BlockCopy", flags=0x16, declaringType=1, returnTypeIndex=0)},
                           registration=SimpleNamespace(kind=lambda index: "void"))
    cleanup = player_eh.rethrow_buffer_compaction(flow, sites[0])
    if change:
        assert cleanup is None and not flow.fields
    else:
        assert cleanup == [
            "int GreaCompiler_ConsumedBytes = consumed;",
            "int GreaCompiler_RemainingBytes = unchecked(source.Count - GreaCompiler_ConsumedBytes);",
            "if (GreaCompiler_RemainingBytes >= 0)",
            "{",
            "    byte[] GreaCompiler_CompactionBuffer = source.Bytes;",
            "    global::System.Buffer.BlockCopy(GreaCompiler_CompactionBuffer, GreaCompiler_ConsumedBytes,",
            "        GreaCompiler_CompactionBuffer, 0, GreaCompiler_RemainingBytes);",
            "}",
            "source.Count = GreaCompiler_RemainingBytes;",
            "throw;",
        ]
        assert flow.fields == {3, 4}


@pytest.mark.parametrize("change",["","differentArguments","wrongOverride","wrongInfo","insideHandler"])
def test_closed_virtual_call_proves_receiver_type_slot_and_method_info(change):
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_specializations import invoke_virtual
    base=ClosedReference(1,("string",))
    args=("object" if change=="differentArguments" else "string",)
    decl=dict(name="Read",returnTypeIndex=1)
    override=dict(name="Read",returnTypeIndex=1,index=18)
    layout=SimpleNamespace(methods={18:override},types={2:{"parentTypeIndex":2},1:{"parentTypeIndex":0}},
        names={2:("Example","Derived`1")},is_ref=lambda k:k=="string" or isinstance(k,ClosedReference),
        parameters=lambda m,resolve:[])
    def resolve(index,owner):
        return {0:"object",1:"string",2:ClosedReference(1,owner.arguments)}[index]
    reg=SimpleNamespace(layout=layout,virtual_method=lambda owner,slot:decl if owner==1 or change=="wrongOverride" else override,
                        generic_type=resolve)
    fn=Operand("closedVirtualCode","entry",(base,4))
    entries={"x0":Operand(base,"entry"),"x1":Operand("closedVirtualInfo","entry",(base,5 if change=="wrongInfo" else 4))}
    row=dict(method=18,virtualSlot=4,type=2,classArguments=args,emittedName="ReadEntry",rva=80,canonicalMethodSpec=9)
    flow=SimpleNamespace(read=entries.__getitem__,registration=reg,layout=layout,method={"index":7},pc=44,
        eh=[(40,48,0,0)] if change=="insideHandler" else [],shared={(8,~4):row},calls=[],gaps=[],
        regs={},local=lambda kind,text:Operand(kind,text),clobber=lambda:None)
    if change:
        with pytest.raises(Gap): invoke_virtual(flow,fn)
        assert not flow.calls and not flow.gaps
    else:
        invoke_virtual(flow,fn)
        assert "entry.GetType() == typeof(global::Example.Derived<string>)" in flow.regs["g0"].text
        assert ".ReadEntry()" in flow.regs["g0"].text and "throw new" in flow.regs["g0"].text
        assert flow.calls[0]["target"]==80 and flow.gaps[0]["frontierRva"]==44


@pytest.mark.parametrize("change",["", "differentMethod", "differentInterface", "differentInfo"])
def test_closed_interface_getter_uses_registered_slot_on_exact_runtime_class(change):
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_interfaces import invoke
    args=("string",)
    base,child,iface=(ClosedReference(i,args) for i in (1,2,3))
    declared=dict(name="Read",parameterCount=0,genericContainerIndex=-1,returnTypeIndex=9,flags=0x446)
    actual=dict(declared,index=5,flags=0x46)
    layout=SimpleNamespace(methods={4:declared,5:actual},is_ref=lambda k:k=="string",names={1:("Demo","Base`1"),2:("Demo","Child`1"),3:("Demo","IRead`1")},
        types={1:dict(flags=128,parentTypeIndex=-1),2:dict(flags=0,parentTypeIndex=8),3:dict(flags=32,parentTypeIndex=-1)})
    supplied=ClosedReference(3,("object",)) if change=="differentInterface" else iface
    reg=SimpleNamespace(layout=layout,generic_type=lambda idx,owner:base if idx==8 else "string",
        interfaces=lambda owner:(supplied,) if owner==base else (),
        closed_interface_target=lambda owner,it,slot:(dict(actual,index=6) if change=="differentMethod" else actual,base))
    identity=(iface,0,4,iface)
    fn=Operand("interfaceCode","source",identity)
    regs={"x0":Operand(iface,"source"),"x1":Operand("interfaceInfo","other" if change=="differentInfo" else "source",identity)}
    selected=dict(type=1,classArguments=args,method=5,rva=44,emittedName="ReadEntry")
    flow=SimpleNamespace(registration=reg,layout=layout,pc=80,method={"index":8},eh=[],calls=[],gaps=[],
        shared={1:selected,2:dict(type=2,classArguments=args,method=4)},read=regs.__getitem__,clobber=lambda:None,regs={},local=lambda k,text:Operand(k,text))
    if change:
        with pytest.raises(Gap): invoke(flow,fn)
        assert not flow.calls
    else:
        invoke(flow,fn)
        assert "source.GetType() == typeof(global::Demo.Child<string>)" in flow.regs["g0"].text
        assert ".ReadEntry()" in flow.regs["g0"].text and "throw new" in flow.regs["g0"].text
        assert [(c["method"],c["slot"],c["target"]) for c in flow.calls]==[(5,0,44)]


@pytest.mark.parametrize("result,raw,expected",[
    ("void","c0035fd6","return;"),("bool","20008052c0035fd6","return true;"),
    ("bool","e0031f2ac0035fd6","return false;"),("bool","40008052c0035fd6",None)])
def test_open_virtual_uses_the_same_native_return_across_registered_instantiations(result,raw,expected):
    from grea.recovery.code.arm64.player_specializations import registered_constant_virtual
    code=bytes.fromhex(raw)
    elf=SimpleNamespace(data=code*2,extents={100:(0,len(code)),200:(len(code),len(code))})
    layout=SimpleNamespace(types={40:{"genericContainerIndex":3}},elf=elf)
    reg=SimpleNamespace(layout=layout,kind=lambda idx:result,implementations=lambda mid:[100,200])
    method=dict(genericContainerIndex=-1,declaringType=40,flags=0x1c6,index=5,returnTypeIndex=10)
    if expected is None:
        with pytest.raises(Gap,match="constant return"): registered_constant_virtual(reg,method)
    else:
        lines,proof=registered_constant_virtual(reg,method)
        assert lines==[expected] and proof["registeredVirtualBodies"]==[100,200]
        elf.data=code+bytes(len(code))
        with pytest.raises(Gap,match="identical registered body"): registered_constant_virtual(reg,method)


def test_generic_virtual_entry_keeps_unknown_types_and_mismatched_registration_explicit():
    from grea.recovery.code.arm64.player_specializations import registered_virtual_entry
    raw=bytes.fromhex("20008052c0035fd6")
    method=dict(index=5,declaringType=1,returnTypeIndex=8,genericContainerIndex=-1,flags=0xc6,parameterCount=0)
    layout=SimpleNamespace(types={1:{"genericContainerIndex":2}},names={1:("Example","Handler`1")},
                           elf=SimpleNamespace(data=raw,extents={100:(0,len(raw))}))
    reg=SimpleNamespace(layout=layout,implementations=lambda mid:[100],kind=lambda i:"void",generic_parameters=lambda k:(2,("T",)),
                        generic_call=lambda key,addr:(method,("string",),()))
    row=dict(method=5,rva=100,bytes=len(raw),bodySha256="source",classArguments=["string"],methodSpec=7,emittedName="Body7")
    code,receipt=registered_virtual_entry(reg,method,{7:row})
    assert "typeof(global::Example.Handler<T>) == typeof(global::Example.Handler<string>)" in code[0]
    assert "this.Body7();" in code[2] and "throw new" in code[-1]
    assert receipt["status"]=="prefix" and receipt["calls"][0]["methodSpec"]==7
    row["classArguments"]=["object"]
    with pytest.raises(Gap,match="differs"): registered_virtual_entry(reg,method,{7:row})


@pytest.mark.parametrize("change", ["", "otherContext", "readonly", "wrongHelper"])
def test_open_generic_reset_proves_both_static_writes_and_reference_context(change):
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_specializations import registered_reference_static_reset

    body = bytes.fromhex(
        "f37bbfa9281040f9086140f9000140f909c84439a9000037f30301aa39000094681240f9086140f9"
        "095c40f93f010039000140f908c844394800003731000094085c40f91f0500f9f37bc1a8c0035fd6"
    )
    method = dict(index=4, declaringType=1, returnTypeIndex=7, parameterCount=0,
                  genericContainerIndex=-1, flags=0x1c6, name="Reset")
    open_type = ClosedReference(1, ("T",))
    canonical = ClosedReference(1, ("object",))
    fields = {0: SimpleNamespace(index=10, kind="bool", name="Ready"),
              8: SimpleNamespace(index=11, kind="object", name="Instance")}
    layout = SimpleNamespace(
        types={1: dict(methodStart=0, methodCount=0)},
        names={1: ("Example", "Registry`1")}, methods=[],
        fields={10: {"typeIndex": 8}, 11: {"typeIndex": 9}},
        descriptor=lambda index: (0, 0x30 if change == "readonly" and index == 9 else 0x10),
        elf=SimpleNamespace(data=body, extents={0x1000: (0, len(body))}),
        is_ref=lambda kind: kind == "object",
    )
    registration = SimpleNamespace(
        layout=layout, kind=lambda _: "void", implementations=lambda _: [0x1000],
        generic_parameters=lambda _: (0, ("T",)),
        context_operand=lambda owner, slot: ("class", canonical if change == "otherContext" else open_type),
        bodies={0x1000: [(1, (4, 0, -1))]}, method_class=lambda _: canonical,
        inflated_static_fields=lambda _: fields,
    )
    lowered = registered_reference_static_reset(registration, method, {"classSetup": 0x1200 if change == "wrongHelper" else 0x1100})
    if change:
        assert lowered is None
    else:
        lines, proof = lowered
        assert "typeof(T).IsValueType" in lines[0]
        assert lines[1:] == ["global::Example.Registry<T>.Ready = false;",
                             "global::Example.Registry<T>.Instance = default;", "return;"]
        assert proof["staticFields"] == [10, 11]
        assert proof["registeredVirtualBodies"] == [0x1000]


def test_generic_reference_field_offsets_include_base_padding_and_ignore_statics():
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_generic_constructors import reference_fields
    parent=ClosedReference(1,("string",))
    child=ClosedReference(2,("string",))
    layout=SimpleNamespace(types={1:dict(parentTypeIndex=0,flags=0,fieldStart=0,fieldCount=3),
                                  2:dict(parentTypeIndex=1,flags=0,fieldStart=3,fieldCount=1)},
            fields=[{"typeIndex":i} for i in (2,3,4,5)],
            descriptor=lambda idx:(0,0x16 if idx==3 else 6),is_ref=lambda kind:kind in ("string","object"))
    types={0:"object",1:parent,2:"string",3:"object",4:"bool",5:"object"}
    reg=SimpleNamespace(layout=layout,generic_type=lambda idx,owner:types[idx])
    fields=reference_fields(reg,child)
    assert {offset:(kind,owner) for offset,(_,kind,owner) in fields.items()}=={16:("string",1),24:("bool",1),32:("object",2)}
    layout.fields[0],layout.fields[2]=layout.fields[2],layout.fields[0]
    fields=reference_fields(reg,child)
    assert {offset:(kind,owner) for offset,(_,kind,owner) in fields.items()}=={16:("bool",1),24:("string",1),32:("object",2)}


def test_generic_class_layout_aligns_enum_storage_between_references():
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_generic_constructors import reference_fields

    owner = ClosedReference(1, ("string",))
    kinds = {0: "object", 1: "string", 2: "bool", 3: 7, 4: "string"}
    layout = SimpleNamespace(types={1: dict(parentTypeIndex=0, flags=0, fieldStart=0, fieldCount=4)},
                             fields=[dict(typeIndex=index) for index in range(1, 5)],
                             descriptor=lambda index: (0, 1), is_ref=lambda kind: kind in ("string", "object"),
                             bits={7: 3}, scalar=lambda kind: "int")
    registration = SimpleNamespace(layout=layout, generic_type=lambda index, current: kinds[index])
    assert [(offset, kind) for offset, (_, kind, _) in reference_fields(registration, owner).items()] == [
        (16, "string"), (24, "bool"), (28, 7), (32, "string"),
    ]


@pytest.mark.parametrize("change",["","resizeRegister","recordSize","resizeOwner","crossingHandler"])
def test_inlined_record_append_requires_both_native_paths(change):
    import struct
    from grea.recovery.code.arm64.layout import ClosedReference, Field
    from grea.recovery.code.arm64.player_collections import inline_record_add

    owner=ClosedReference(10,(11,))
    add=dict(index=1,name="Add",declaringType=10,flags=6,returnTypeIndex=0)
    resize=dict(index=2,name="AddWithResize",declaringType=12 if change=="resizeOwner" else 10,flags=1,returnTypeIndex=0)
    members=[Field(i,11,name,kind,offset) for i,(name,kind,offset) in enumerate([
        ("label","string",0),("a","int",8),("b","int",12),("c","int",16),("d","int",20)])]
    elf=SimpleNamespace(data=struct.pack("<I",36 if change=="recordSize" else 40),pointer=lambda address:32,offset=lambda address,n:0)
    layout=SimpleNamespace(names={10:("System.Collections.Generic","List`1"),11:("Example","Row")},assembly={10:"mscorlib"},
            bits={11:1},methods={1:add,2:resize},kind=lambda index:"void",parameters=lambda m,resolve:[(11,"value")],
            field_map=lambda tid:{f.offset:f for f in members},fields=[dict(typeIndex=f.index,name=f.name) for f in members],
            descriptor=lambda index:(0,6),size_ptrs=0,elf=elf,is_ref=lambda k:k=="string")
    registration=SimpleNamespace(generic_addresses={7:4096},method_class=lambda spec:owner,generic_call=lambda spec,rva:(add,(11,),()),
            context_operand=lambda c,slot:("contextMethod",(3,2,(11,),())))
    pc=0x100
    instructions="""
ldr w10, [x0, #0x1c]
ldr x8, [x0, #0x10]
ldr x9, [x9]
add w10, w10, #1
str w10, [x0, #0x1c]
cbz x8, #0x180
ldrsw x10, [x0, #0x18]
ldr w11, [x8, #0x18]
cmp w10, w11
b.hs #0x148
mov w11, #0x18
add w9, w10, #1
madd x8, x10, x11, x8
str w9, [x0, #0x18]
str x23, [x8, #0x20]
stp w22, w21, [x8, #0x28]
stp w20, w19, [x8, #0x30]
b #0x170
ldr x8, [x9, #0x20]
add x1, sp, #8
ldr x8, [x8, #0xc0]
ldr x9, [x8, #0x58]
ldr x9, [x9, #8]
str x23, [sp, #8]
stp w22, w21, [sp, #0x10]
stp w20, w19, [sp, #0x18]
ldr x2, [x8, #0x58]
blr x9
""".strip().splitlines()
    ins={pc+4*i:tuple(line.split(" ",1)) for i,line in enumerate(instructions)}
    ins.update({0x170:("ret",""),0x180:("bl","#0x8000")})
    if change=="resizeRegister": ins[0x164]=("stp","w19, w20, [sp, #0x18]")
    values={r:Operand(f.kind,f.name) for r,f in zip(("x23","w22","w21","w20","w19"),members)}
    flow=SimpleNamespace(regs={"g0":Operand(owner,"rows"),"g9":Operand("slot",data=(64,6,7))},layout=layout,
            registration=registration,guards={64},owners={11},return_kind="void",counter=0,lines=[],fields=set(),calls=[],
            eh=[(0x150,0x158,0,0)] if change=="crossingHandler" else [],helpers={"nullException":0x8000},
            ins=ins,read=values.__getitem__,clobber=lambda:None)
    result=inline_record_add(flow,pc)
    if change:
        assert result is None and not flow.lines and not flow.calls
    else:
        assert result==0x170 and flow.fields=={0,1,2,3,4}
        assert flow.lines==["global::Example.Row nativeRecord1 = default;",*[f"nativeRecord1.{f.name} = {f.name};" for f in members],
                            "rows.Add(nativeRecord1);"]
        assert flow.calls==[dict(pc=pc,method=1,methodSpec=7,target=4096,resizeMethod=2,inlined=True)]


@pytest.mark.parametrize("change",["","wrongReturnRegister","smallRecord","hiddenMember","outsideFrame","padding"])
def test_indirect_indexer_results_preserve_each_proven_stack_field(change):
    import struct
    from grea.recovery.code.arm64.frame import PlayerFrame
    from grea.recovery.code.arm64.layout import Field
    from grea.recovery.code.arm64.player_aggregates import indirect_record_result

    names=["label","a","b","c","d"]
    offsets=[0,8,12,16,21 if change=="padding" else 20]
    kinds=["string","int","uint","int","uint"]
    members={at:Field(i,11,name,kind,at) for i,(name,kind,at) in enumerate(zip(names,kinds,offsets))}
    elf=SimpleNamespace(data=struct.pack("<I",32 if change=="smallRecord" else 40),pointer=lambda _:24,offset=lambda *_:0)
    layout=SimpleNamespace(elf=elf,size_ptrs=0,names={11:("Example","Row")},field_map=lambda _:members,
            fields=[dict(name=n,typeIndex=i) for i,n in enumerate(names)],is_ref=lambda k:k=="string",
            descriptor=lambda i:(0,1 if i==2 and change=="hiddenMember" else 6))
    dest=Operand("managedAddress" if change=="wrongReturnRegister" else "stack",data=-16 if change=="outsideFrame" else -32)
    frame=PlayerFrame()
    frame.adjust(-48)
    flow=SimpleNamespace(layout=layout,read={"x8":dest}.__getitem__,owners={11},lines=[],counter=0,fields=set(),frame=frame)
    if change:
        with pytest.raises(Gap): indirect_record_result(flow,11,"rows[index]")
        assert not flow.lines and not frame.slots
    else:
        indirect_record_result(flow,11,"rows[index]")
        assert flow.lines==["global::Example.Row nativeRecord1 = rows[index];"]
        assert flow.fields==set(range(len(names)))
        for name,kind,offset in zip(names,kinds,offsets):
            width=64 if offset==0 else 32
            assert frame.load(-32+offset,width//8)==Operand(kind,"nativeRecord1."+name,width=width)


def test_native_comparison_reads_its_first_register_on_a_back_edge():
    # cmp w0,#6 ; b.eq #-4 ; ret
    data=bytes.fromhex("1f180071e0ffff54c0035fd6")
    flow=SimpleNamespace(low=0x8000,end=0x800c,ins={0x8000:(),0x8004:(),0x8008:()},
                         layout=SimpleNamespace(elf=SimpleNamespace(extents={0x8000:(0,len(data))},data=data)))
    assert "g0" in live_inputs(flow)[0x8000]


def test_switch_liveness_uses_all_proven_destinations():
    # br x9; add w0,w1,#2; ret; add w0,w2,#3; ret
    data=bytes.fromhex("20011fd620080011c0035fd6400c0011c0035fd6")
    flow=SimpleNamespace(low=0x8000,end=0x8014,ins={i:() for i in range(0x8000,0x8014,4)},
                         layout=SimpleNamespace(elf=SimpleNamespace(extents={0x8000:(0,len(data))},data=data)))
    live=live_inputs(flow,{0x8000:{0x8004,0x800c}})[0x8000]
    assert {"g1","g2","g9"}<=live and "g3" not in live


@pytest.mark.parametrize("arity,read_after,proven",[(1,False,True),(2,False,False),(1,True,False)])
def test_unused_argument_requires_a_shorter_bound_call_and_no_subsequent_use(arity,read_after,proven):
    from grea.recovery.code.arm64.player_calls import calls_without_gpr
    from grea.recovery.code.arm64.player_registration import PlayerRegistration
    # BL 0x8100, MOV W0,W3 or MOV W0,#0, RET.
    raw=bytes.fromhex("40000094"+("e003032a" if read_after else "00008052")+"c0035fd6")
    elf=SimpleNamespace(extents={0x8000:(0,len(raw))},data=raw)
    layout=SimpleNamespace(elf=elf,types={1:{"genericContainerIndex":-1}},is_ref=lambda kind:False,
        parameters=lambda method,resolve:[("out int","value")]*method["parameterCount"])
    reg=PlayerRegistration.__new__(PlayerRegistration)
    reg.layout=layout
    reg.elf=elf
    reg.bodies={}
    child=dict(index=3,declaringType=1,genericContainerIndex=-1,flags=6,implementationFlags=0,parameterCount=arity)
    flow=SimpleNamespace(allowed={3},targets={0x8100:child},layout=layout,registration=reg,helpers={})
    callees=calls_without_gpr(flow,0x8000,3)
    assert reg.ignores_receiver(0x8000,argument=3,void_return=True,calls_without_argument=callees) is proven


@pytest.mark.parametrize("reads_argument", (False, True))
def test_unused_reference_requires_every_nested_direct_call_to_ignore_it(reads_argument):
    from grea.recovery.code.arm64.player_calls import calls_without_gpr
    from grea.recovery.code.arm64.player_registration import PlayerRegistration

    # Parent calls child, child calls leaf, and leaf either reads W3 or returns zero.
    calls = bytes.fromhex("40000094c0035fd640000094c0035fd6")
    leaf = bytes.fromhex(("e003032a" if reads_argument else "00008052") + "c0035fd6")
    image = SimpleNamespace(extents={0x8000: (0, 8), 0x8100: (8, 8), 0x8200: (16, 8)}, data=calls + leaf)
    layout = SimpleNamespace(elf=image, types={1: {"genericContainerIndex": -1}}, is_ref=lambda kind: kind == "object",
                             parameters=lambda method, resolve: [("object", "buf"), ("uint", "version"), ("object", "stack")])
    registration = PlayerRegistration.__new__(PlayerRegistration)
    registration.layout, registration.elf = layout, image
    registration.kind = lambda index: "int"
    registration.bodies = {}
    methods = {address: dict(index=index, declaringType=1, genericContainerIndex=-1, flags=6,
                             implementationFlags=0, parameterCount=3, returnTypeIndex=0)
               for address, index in ((0x8100, 1), (0x8200, 2))}
    flow = SimpleNamespace(layout=layout, registration=registration, allowed={1, 2}, targets=methods, helpers={})
    callees = calls_without_gpr(flow, 0x8000, 3)
    assert registration.ignores_receiver(0x8000, argument=3, void_return=True, calls_without_argument=callees) is (not reads_argument)


@pytest.mark.parametrize("element,stride",[("int",4),("uint",4),("long",8),("string",8)])
def test_array_reference_addresses_use_the_registered_element_width(element,stride):
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_calls import reference_argument
    from grea.recovery.code.arm64.player_flow import PlayerFlow
    graph=Blocks.__new__(Blocks)
    flow=graph.flow=PlayerFlow.__new__(PlayerFlow)
    flow.regs={"g1":Operand(element+"[]","values"),"g2":Operand("ulong","offset",width=64)}
    flow.layout=SimpleNamespace(is_ref=lambda kind:kind==element+"[]")
    flow.lines=[]
    flow.counter=0
    assert graph.arithmetic("add",["x3","x1","x2"])
    assert f"& {stride-1}UL" in flow.lines[0] and f"/ {stride}UL" in flow.lines[1]
    assert flow.regs["g3"]==Operand("managedAddress","values[nativeValue1]",data=element)
    assert reference_argument(flow,flow.regs["g3"],"out "+element)=="out values[nativeValue1]"


def test_w_register_view_zero_extends_before_a_wider_logical_operation():
    flow=SimpleNamespace(layout=SimpleNamespace())
    assert "(uint)" in word(flow,Operand("int","signedResult",width=32),64)
    with pytest.raises(Gap,match="integral"):
        word(flow,Operand("object","item"),32)


def test_stack_pair_spills_the_wider_register_view():
    from grea.recovery.code.arm64.frame import PlayerFrame
    from grea.recovery.code.arm64.lowering import reg_key, reg_width
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    flow.frame = PlayerFrame()
    flow.frame.adjust(-32)
    flow.regs = {"g8": Operand("ulong", "wide", width=64), "g9": Operand("int", "word", width=32)}
    flow.frame.access("stp", "x8, x9, [sp, #0x8]", flow.regs, reg_key, reg_width, flow.read)
    assert flow.frame.load(-24, 8) == flow.regs["g8"]
    widened = flow.frame.load(-16, 8)
    assert widened == flow.read("x9") and "(uint)" in widened.text
    assert flow.regs["g9"].width == 32


def test_scaled_uint_array_index_uses_only_the_low_byte():
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    blocks = Blocks.__new__(Blocks)
    flow = blocks.flow = PlayerFlow.__new__(PlayerFlow)
    flow.layout = SimpleNamespace()
    flow.regs = {"g1": Operand("uint[]", "values"), "g2": Operand("uint", "index", width=32)}
    assert blocks.arithmetic("add", ["x3", "x1", "w2", "uxtb #2"])
    assert flow.regs["g3"] == Operand("primitiveElement", "(values, (long)((index & 255u)))", ("uint", 32))
    with pytest.raises(Gap, match="mismatched array index register"):
        blocks.arithmetic("add", ["x3", "x1", "x2", "uxtb #2"])
    assert blocks.arithmetic("add", ["x3", "x1", "w2", "uxtw #2"])
    assert flow.regs["g3"] == Operand("primitiveElement", "(values, (long)(index))", ("uint", 32))


def test_signed_addition_condition_does_not_wrap_at_int32_minimum():
    from grea.recovery.code.arm64.player_blocks import condition
    from grea.recovery.code.arm64.player_calls import number

    flags = ("cmn", number(-2147483648, 32), number(-1, 32), 32)
    assert condition(SimpleNamespace(), flags, "lt") == "(((long)(-2147483648) + -1) < 0L)"


@pytest.mark.parametrize("width,register,kind",[(32,"w","int"),(64,"x","long")])
def test_signed_division_preserves_arm64_zero_and_overflow(width,register,kind):
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    graph=Blocks.__new__(Blocks)
    flow=graph.flow=PlayerFlow.__new__(PlayerFlow)
    flow.regs={"g1":Operand(kind,"dividend",width=width),"g2":Operand(kind,"divisor",width=width)}
    flow.layout=SimpleNamespace(is_ref=lambda _:False)
    flow.lines=[]
    flow.counter=0
    assert graph.arithmetic("sdiv",[register+"0",register+"1",register+"2"])
    assert "== 0 ? 0 :" in flow.lines[-1]
    assert ("(long)" if width==32 else "== long.MinValue") in flow.lines[-1]
    assert flow.regs["g0"].kind==kind


def test_date_constructor_materializes_the_registered_value_in_stack_storage(monkeypatch):
    from grea.recovery.code.arm64 import player_aggregates
    from grea.recovery.code.arm64.player_calls import number

    owner=7
    layout=SimpleNamespace(names={owner:("System","DateTime")},assembly={owner:"mscorlib"},
        scalar=lambda _: "ulong",parameters=lambda _: [("int",key) for key in ("year","month","day")],
        kind=lambda _: "void",is_ref=lambda _: False)
    method=dict(declaringType=owner,index=4,name=".ctor",flags=6,parameterCount=3,returnTypeIndex=0)
    values={"w1":number(1970,32),"w2":number(1,32),"w3":number(1,32),"x4":number(0,64)}
    written=[]
    flow=SimpleNamespace(layout=layout,regs={"g0":Operand("stack",data=-8)},pc=0x1000,eh=(),calls=[],
        read=values.__getitem__,local=lambda kind,expression:Operand(kind,expression,width=64),
        frame=SimpleNamespace(store=lambda offset,size,value:written.append((offset,size,value))),clobber=lambda:None)
    monkeypatch.setattr(player_aggregates,"qualified",lambda *_:"global::System.DateTime")
    assert player_aggregates.stack_constructor(flow,method,0x2000)
    assert written==[(-8,8,Operand(owner,"new global::System.DateTime(1970, 1, 1)",width=64))]


@pytest.mark.parametrize("raw,signed,expected",[
    ("02",True,1),("01",True,-1),("7e",True,63),("8080",True,64),
    ("c0004000",False,16384),("f078563412",False,0x12345678),
    ("fe",False,0xfffffffe),("ff",True,-2147483648)])
def test_metadata_enum_constants_use_bounded_compressed_indices(raw,signed,expected):
    data=bytes.fromhex(raw)
    assert compressed_integer(data,0,len(data),signed)==expected


@pytest.mark.parametrize("raw",["80","c0","f00000","e1"])
def test_invalid_or_truncated_enum_constants_are_rejected(raw):
    data=bytes.fromhex(raw)
    with pytest.raises(Gap):
        compressed_integer(data,0,len(data),True)


def test_got_usage_allows_zero_offset_only_on_a_relocated_pointer():
    from grea.recovery.code.arm64.components import encoded_slot
    elf=SimpleNamespace(relocations={0x1000},pointer=lambda address:0x4000,u64=lambda slot:(5<<29)|17)
    layout=SimpleNamespace(elf=elf)
    assert encoded_slot(layout,"x0, #0x1000","x0, [x0]","x0")== (0x4000,5,8)
    with pytest.raises(Gap,match="relocation"):
        encoded_slot(layout,"x0, #0x1000","x0, [x0, #8]","x0")


def test_displaced_load_requires_an_executable_ldr_and_the_exact_return_address():
    import struct
    from grea.recovery.code.arm64.image import Image
    image=Image.__new__(Image)
    image.starts=[0x2000]
    image.segments=[(0x2000,0x2008,0,5)]
    image.extents={}
    back=0x14000000|((-0x1000//4)&0x03ffffff)
    image.data=struct.pack("<II",0xf9401129,back)
    assert image.displaced_load(0x1000,0x2000)==image.data
    assert image.displaced_load(0x1004,0x2000) is None
    image.extents[0x2000]=(0,8)
    assert image.displaced_load(0x1000,0x2000) is None
    image.extents.clear()
    image.data=struct.pack("<II",0xf9001129,back)
    assert image.displaced_load(0x1000,0x2000) is None


def test_empty_constructor_needs_no_shared_initializer_on_an_overloaded_type():
    from grea.recovery.code.arm64.player_constructors import initializers
    layout=SimpleNamespace(types={2:{"methodStart":0,"methodCount":2}},methods=[{"name":".ctor"}]*2)
    flow=SimpleNamespace(layout=layout,method={"declaringType":2},lines=["return;"])
    assert initializers(flow)=={}
    flow.lines.insert(0,"this.value = 5;")
    with pytest.raises(Gap,match="multiple constructor paths"):
        initializers(flow)


@pytest.mark.parametrize("change", [None, "otherRegister", "otherField", "protected"])
def test_inlined_float_constructor_preserves_the_native_initializer(monkeypatch, change):
    from grea.recovery.code.arm64 import player_constructors, player_enumerators
    from grea.recovery.code.arm64.player_calls import number

    constructor = dict(index=3, declaringType=1, name=".ctor", flags=6, parameterCount=1, returnTypeIndex=0)
    layout = SimpleNamespace(
        names={1: ("Example", "Interval")}, assembly={1: "Example"},
        types={1: dict(methodStart=0, methodCount=1)}, methods=[constructor],
        parameters=lambda method, resolve: [("float", "time")], method_address=lambda method: 0x200,
        field_map=lambda owner: {0x14: SimpleNamespace(kind="float")},
    )
    monkeypatch.setattr(player_constructors, "supported_base", lambda layout, method, parent: parent == "object")
    monkeypatch.setattr(player_enumerators, "operations", lambda flow, address: [
        ("str", "d8, [sp, #-0x20]!"), ("stp", "x19, x30, [sp, #0x10]"), ("mov", "x1, xzr"),
        ("mov", "v8.16b, v0.16b"), ("mov", "x19, x0"), ("bl", "#0x400"),
        ("str", "s8, [x19, #0x18]" if change == "otherField" else "s8, [x19, #0x14]"),
        ("ldp", "x19, x30, [sp, #0x10]"), ("ldr", "d8, [sp], #0x20"), ("ret", ""),
    ])
    allocation = Operand("allocation", data=(1, 0x100))
    result = Operand(1, "nativeValue1")
    flow = SimpleNamespace(
        pc=0x110, layout=layout, owners={1}, allowed={3}, calls=[],
        regs={"g0": allocation, "g1": number(0, 64), "g20": allocation},
        frame=SimpleNamespace(slots={}), clobber=lambda: None, include_reference=lambda owner: None,
        has_static_ctor=lambda owner: None,
        registration=SimpleNamespace(parent=lambda owner: "object", kind=lambda index: "void"),
        ins={0x114: ("mov", "w8, #0"), 0x118: ("movk", "w8, #0x3fc0, lsl #16"),
             0x11c: ("str", "w9, [x20, #0x14]" if change == "otherRegister" else "w8, [x20, #0x14]")},
        eh=[(0x110, 0x114, 0x150, 1)] if change == "protected" else [],
    )
    emitted = []
    flow.local = lambda kind, expression: emitted.append(expression) or result
    assert player_constructors.inline_float_constructor(flow, {}, 0x400) == (None if change else 0x120)
    if change:
        assert not emitted and not flow.calls
    else:
        assert emitted == ["new global::Example.Interval(global::System.BitConverter.Int32BitsToSingle(unchecked((int)0x3fc00000u)))"]
        assert flow.regs["g20"] == result and flow.regs["g8"] == number(0x3fc00000, 32)
        assert flow.calls == [dict(pc=0x110, method=3, target=0x200, inlined=True)]


@pytest.mark.parametrize("change",["","differentBase","extraEffect","unreadUnknown"])
def test_forwarded_parameterless_constructor_requires_exact_tail_and_unused_hidden_argument(change):
    from grea.recovery.code.arm64.player_constructors import forwards_initialized_constructor
    # A single B from 0x100 to 0x120. An added NOP prevents proving exact forwarding.
    data=bytes.fromhex("08000014")+(bytes.fromhex("1f2003d5") if change=="extraEffect" else b"")
    layout=SimpleNamespace(elf=SimpleNamespace(data=data,extents={0x100:(0,len(data))}),types={8:{"methodStart":0,"methodCount":1}},
            methods=[{"index":5,"name":".ctor","parameterCount":0}],method_address=lambda m:0x100)
    flow=SimpleNamespace(registration=SimpleNamespace(parent=lambda k:4,ignores_receiver=lambda *a,**kw:change!="unreadUnknown"),
            layout=layout,allowed={5},has_static_ctor=lambda k:None,pc=16,ins={12:("mov","x19, x0")},
            helpers={"initializeMetadata":64,"objectNew":80,"nullException":96})
    assert forwards_initialized_constructor(flow,8,8,0x120,parent=6 if change=="differentBase" else 4)==(not change)


def test_native_conditions_preserve_boolean_bits_and_signedness():
    from grea.recovery.code.arm64.player_blocks import condition
    from grea.recovery.code.arm64.player_calls import number
    flow=SimpleNamespace(layout=SimpleNamespace(is_ref=lambda kind:False))
    flags=("cmp",Operand("bool","enabled",width=32),number(1,32),32)
    assert condition(flow,flags,"eq")=="((enabled ? 1u : 0u) == 1u)"
    assert condition(flow,("cmp",number(0xffffffff,32),number(1,32),32),"lt")=="(-1 < 1)"


def test_array_upcast_requires_a_managed_array_and_the_framework_array_type():
    from grea.recovery.code.arm64.player_calls import accepts
    layout=SimpleNamespace(assembly={12:"mscorlib",21:"Game"},names={12:("System","Array"),21:("","Array")},
                           types={12:{"flags":0},21:{"flags":0}},is_ref=lambda k:k=="byte[]")
    assert accepts(layout,"byte[]",12)
    assert not accepts(layout,"byte[]",21)

def test_iterator_names_preserve_original_identity_without_csharp_symbol_collisions():
    from grea.recovery.code.arm64.components import cs_name, storage_name
    names=["<Run>d__12","GreaCompiler_Iterator_Run_12","<>4__this","<value>5__1","<value>5__2"]
    assert [cs_name(n) for n in names][0]=="GreaCompiler_Iterator_Run_12"
    assert len(set(map(cs_name,names)))==len(names)
    assert storage_name("<Item>k__BackingField")=="Item"
    assert storage_name("<>1__state")!=storage_name("<state>5__1")


def test_halfword_jump_table_keeps_scale_and_rejects_targets_outside_extent():
    from grea.recovery.code.arm64.player_blocks import Blocks
    read=[]
    def constant(at,width):
        read.append((at,width))
        return {0x1000:1,0x1002:0x102}[at]
    flow=SimpleNamespace(pc=0x7ffc,ins={0x8004:(),0x8408:()},layout=SimpleNamespace(elf=SimpleNamespace(constant=constant)),lines=[])
    graph=Blocks.__new__(Blocks)
    graph.flow=flow
    graph.edge=lambda dest:flow.lines.append("goto block_"+str(dest)+";")
    graph.switch_targets={}
    idx=Operand("uint","state",("bound",1),32)
    branch=Operand("jumpTable",data=(0x1000,0x8000,idx,2))
    graph.switch(branch)
    assert read==[(0x1000,2),(0x1002,2)]
    assert graph.switch_targets=={0x7ffc:{0x8004,0x8408}}
    assert any("case 1u" in line for line in flow.lines)
    del flow.ins[0x8408]
    with pytest.raises(Gap,match="outside the original extent"):
        graph.switch(branch)


@pytest.mark.parametrize("context", [0, 1])
def test_integer_pair_constructor_writes_both_typed_stack_slots(context):
    from grea.recovery.code.arm64.frame import PlayerFrame
    from grea.recovery.code.arm64.player_aggregates import stack_constructor
    from grea.recovery.code.arm64.player_calls import number

    code = bytes.fromhex("010800a9c0035fd6")
    elf = SimpleNamespace(data=code + bytes.fromhex("2000000010000000"),
                          extents={0x100: (0, len(code))}, pointer=lambda _: 0x200,
                          offset=lambda address, width: len(code))
    layout = SimpleNamespace(
        types={3: {"flags": 8, "genericContainerIndex": -1, "methodStart": 0, "methodCount": 0}},
        bits={3: 1}, methods=[],
        names={3: ("Example", "Pair")}, assembly={3: "Example"}, elf=elf, size_ptrs=0x300,
        field_map=lambda _: {0: SimpleNamespace(index=7, kind="long"), 8: SimpleNamespace(index=8, kind="ulong")},
        fields={7: {"typeIndex": 20}, 8: {"typeIndex": 21}}, descriptor=lambda _: (0, 6),
        parameters=lambda m, resolve=None: [("long", "first"), ("ulong", "second")],
    )
    left, right = Operand("long", "first"), Operand("ulong", "second")
    operands = {"x1": left, "x2": right, "x3": number(context, 64)}
    frame = PlayerFrame()
    frame.adjust(-32)
    flow = SimpleNamespace(
        layout=layout, registration=SimpleNamespace(kind=lambda _: "void"), pc=0x90,
        eh=[], frame=frame, calls=[], fields=set(), clobber=lambda: None,
        regs={"g0": Operand("stack", data=-24)}, read=operands.__getitem__,
    )
    method = dict(index=9, declaringType=3, parameterCount=2, flags=6, name=".ctor",
                  genericContainerIndex=-1, returnTypeIndex=1)
    if context:
        with pytest.raises(Gap, match="storage or context"):
            stack_constructor(flow, method, 0x100)
        assert not frame.slots
    else:
        assert stack_constructor(flow, method, 0x100)
        assert frame.load(-24, 8) == left and frame.load(-16, 8) == right
        assert flow.fields == {7, 8}


def test_integer_pair_return_preserves_both_members_in_register_order(monkeypatch):
    from grea.recovery.code.arm64 import player_aggregates
    from grea.recovery.code.arm64.layout import Field
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    layout = SimpleNamespace(
        names={3: ("Example", "Pair")}, assembly={3: "Example"},
        fields={7: {"name": "first"}, 8: {"name": "second"}}, is_ref=lambda _: False,
    )
    members = (Field(7, 3, "first", "long", 0), Field(8, 3, "second", "ulong", 8))
    monkeypatch.setattr(player_aggregates, "integer_pair_members", lambda source, kind: members)
    flow = PlayerFlow.__new__(PlayerFlow)
    flow.layout, flow.return_kind = layout, 3
    flow.frame = SimpleNamespace(sp=0)
    flow.regs = {"g0": Operand("long", "left"), "g1": Operand("ulong", "right")}
    flow.fields, flow.lines = set(), []

    flow.ret()

    assert flow.lines == ["return new global::Example.Pair { first = left, second = right };"]
    assert flow.fields == {7, 8}


@pytest.mark.parametrize("swapped", [False, True])
def test_indirect_integer_result_requires_the_complete_ordered_simd_copy(swapped):
    import struct

    from grea.recovery.code.arm64.frame import PlayerFrame
    from grea.recovery.code.arm64.layout import Field
    from grea.recovery.code.arm64.player_aggregates import (
        indirect_integer_result, integer_record_fields, transfer_integer_record_pair,
    )
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    kind = 2
    fields = {offset: Field(index, kind, f"word{index}", "long", offset)
              for index, offset in enumerate(range(0, 32, 8))}
    layout = SimpleNamespace(
        bits={kind: 1}, types={kind: dict(flags=8, genericContainerIndex=-1)}, size_ptrs=0,
        field_map=lambda _: fields, names={kind: ("Sample", "Value")},
        elf=SimpleNamespace(data=struct.pack("<Ii", 48, 32), pointer=lambda _: 1, offset=lambda *args: 0),
    )
    flow = PlayerFlow.__new__(PlayerFlow)
    flow.layout, flow.return_kind, flow.counter = layout, kind, 0
    flow.regs, flow.lines, flow.guards, flow.fields = {}, [], set(), set()
    flow.frame = PlayerFrame()
    flow.frame.adjust(-32)
    flow.indirect_result = Operand("indirectResult", "nativeReturnValue", kind)
    sources = {"x8": Operand("stack", data=-32), "x19": flow.indirect_result}
    flow.read = sources.__getitem__
    indirect_integer_result(flow, kind, integer_record_fields(layout, kind, 32), "Compute()")
    assert transfer_integer_record_pair(flow, "ldp", "q1, q0, [sp]")
    assert transfer_integer_record_pair(flow, "stp", ("q0, q1" if swapped else "q1, q0") + ", [x19]") is not swapped
    flow.frame.adjust(32)
    if swapped:
        with pytest.raises(Gap, match="not fully assigned"):
            flow.ret()
    else:
        flow.ret()
        assert flow.lines == ["global::Sample.Value nativeRecord1 = Compute();",
                              "nativeReturnValue = nativeRecord1;", "return nativeReturnValue;"]


def test_pre_base_string_array_requires_an_ordered_complete_literal_initializer():
    from grea.recovery.code.arm64.player_constructors import initializers
    layout=SimpleNamespace(types={2:{"methodStart":0,"methodCount":1,"fieldStart":8,"fieldCount":1}},methods=[{"name":".ctor"}],
                           fields={8:{"name":"names"}})
    flow=SimpleNamespace(layout=layout,method={"declaringType":2},fields={8},lines=[
        'string[] nativeValue1 = new string[2];','nativeValue1[0] = "one";','nativeValue1[1] = "two";',
        'this.names = nativeValue1;','return;'])
    assert initializers(flow)=={8:'new string[2] { "one", "two" }'}
    flow.lines[2]='nativeValue1[0] = "two";'
    with pytest.raises(Gap,match="unordered"):
        initializers(flow)
    del flow.lines[2]
    with pytest.raises(Gap,match="incomplete"):
        initializers(flow)


def test_pre_base_constant_writes_commute_only_within_the_declaring_type_and_without_allocations():
    from grea.recovery.code.arm64.player_constructors import initializers
    layout=SimpleNamespace(types={0:dict(methodStart=0,methodCount=1,fieldStart=8,fieldCount=3)},
                           methods=[{"name":".ctor"}],fields={i:{"name":f"f{i}"} for i in range(7,11)})
    f=SimpleNamespace(layout=layout,method={"declaringType":0},fields={7,8,9,10},lines=[])
    f.lines=["this.f10 = 10;","this.f8 = 8;","return;"]
    assert initializers(f)=={10:"10",8:"8"}
    for stores in (["this.f8 = 8;","this.f8 = 9;"],["this.f7 = 7;"],
                   ["this.f10 = 10;","int[] nativeValue1 = new int[1];","this.f9 = nativeValue1;"],
                   ["int[] nativeValue1 = new int[1];","this.f9 = nativeValue1;","this.f8 = 8;"]):
        f.lines=stores+["return;"]
        with pytest.raises(Gap): initializers(f)


def test_pre_base_collection_capacity_is_a_literal_and_the_allocation_is_used_once():
    from grea.recovery.code.arm64.player_constructors import initializers
    collection="global::System.Collections.Generic.List<int>"
    layout=SimpleNamespace(types={2:dict(methodStart=0, methodCount=1, fieldStart=8, fieldCount=1)},
                           methods=[{"name":".ctor"}],fields={8:{"name":"entries"}})
    flow=SimpleNamespace(layout=layout,method={"declaringType":2},fields={8},
                         lines=[f"{collection} nativeValue1 = new {collection}(6);",
                                "this.entries = nativeValue1;","return;"])
    assert initializers(flow)=={8:f"new {collection}(6)"}
    flow.lines[0]=flow.lines[0].replace("(6)", "(this.capacity)")
    with pytest.raises(Gap):
        initializers(flow)


def test_pre_base_readonly_value_requires_proven_source_and_field_order():
    from grea.recovery.code.arm64.player_constructors import initializers

    kind = "global::UnityEngine.Vector2"
    expression = kind + ".zero"
    layout = SimpleNamespace(types={0: dict(methodStart=0, methodCount=1, fieldStart=8, fieldCount=2)},
                             methods=[{"name": ".ctor"}], fields={8: {"name": "offset"}, 9: {"name": "scale"}})
    flow = SimpleNamespace(layout=layout, method={"declaringType": 0}, fields={8, 9},
                           prebase_initializer_values={("nativeValue1", expression)},
                           lines=[f"{kind} nativeValue1 = {expression};",
                                  "this.offset = nativeValue1;", "this.scale = 1;", "return;"])
    assert initializers(flow) == {8: expression, 9: "1"}

    flow.lines.insert(0, flow.lines.pop(2))
    with pytest.raises(Gap, match="unproven order"):
        initializers(flow)

    flow.lines.pop(0)
    flow.prebase_initializer_values.clear()
    with pytest.raises(Gap, match="unproven field initializer order"):
        initializers(flow)


@pytest.mark.parametrize("constant", [False, True])
def test_pre_base_static_factory_reuses_only_a_matching_initialization_guard(constant):
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_constructors import prebase_static_result

    init = "global::System.Runtime.CompilerServices.RuntimeHelpers.RunClassConstructor(typeof(global::Sample.Factory).TypeHandle);"
    expression = "global::Sample.Factory.Create(1)"
    result = Operand(2, "nativeValue1")
    assignment = f"global::Sample.Item {result.text} = {expression};"
    flow = SimpleNamespace(method={"name": ".ctor"}, base_call=None, lines=[init, assignment],
                           layout=SimpleNamespace(is_ref=lambda kind: kind == 2, names={1: ("Sample", "Factory")}),
                           allowed={7}, has_static_ctor=lambda owner: 7, prebase_initializer_values=set(),
                           regs={"g0": number(1, 32) if constant else Operand("uint", "parameter", width=32)})
    prebase_static_result(flow, 1, 1, result, expression)
    assert flow.lines == ([assignment] if constant else [init, assignment])
    assert flow.prebase_initializer_values == ({(result.text, expression)} if constant else set())


def test_floating_equality_remains_an_ieee_comparison():
    from grea.recovery.code.arm64.player_blocks import condition
    flow=SimpleNamespace(layout=SimpleNamespace(is_ref=lambda kind:False))
    flags=("fcmp",Operand("float","rounded",width=32),Operand("float","limit",width=32),32)
    assert condition(flow,flags,"eq")=="(rounded == limit)"
    assert condition(flow,flags,"ne")=="(rounded != limit)"
    assert condition(flow,flags,"mi")=="(rounded < limit)"
    assert condition(flow,flags,"pl")=="!(rounded < limit)"
    assert condition(flow,flags,"hi")=="!(rounded <= limit)"
    assert condition(flow,flags,"lt")=="!(rounded >= limit)"
    assert condition(flow,flags,"vs")=="(float.IsNaN(rounded) || float.IsNaN(limit))"


@pytest.mark.parametrize(("register", "kind", "decode", "infinity"), [
    ("s", "float", "Int32BitsToSingle", "0x7f800000u"),
    ("d", "double", "Int64BitsToDouble", "0x7ff0000000000000UL"),
])
@pytest.mark.parametrize(("op", "zero_operator", "ordering"), [("fmin", "|", "<"), ("fmax", "&", ">")])
def test_scalar_extrema_preserve_nan_priority_and_signed_zero(register, kind, decode, infinity, op, zero_operator, ordering):
    from grea.recovery.code.arm64.player_blocks import Blocks

    flow = SimpleNamespace(layout=SimpleNamespace(), regs={}, lines=[])
    width = 32 if register == "s" else 64
    flow.read = lambda source: Operand(kind, ("a" if source.endswith("1") else "b"), width=width)

    def local(local_kind, expression):
        name = f"value{len(flow.lines)}"
        flow.lines.append(expression)
        return Operand(local_kind, name, width=width)

    flow.local = local
    graph = Blocks.__new__(Blocks)
    graph.flow = flow
    assert graph.arithmetic(op, [register + str(i) for i in range(3)])
    assert flow.lines[6:8] == [f"value{i} > {infinity}" for i in (4, 5)]
    assert flow.lines[8].index("value6 &&") < flow.lines[8].index("value7 &&")
    assert flow.lines[8].index("value7 &&") < flow.lines[8].index("value6 ? value2")
    assert f"== 0 ? value2 {zero_operator} value3" in flow.lines[8]
    assert f"value0 {ordering} value1 ? value2 : value3" in flow.lines[8]
    assert decode in flow.lines[9]
    assert flow.regs["v0"].kind == kind
    assert not graph.arithmetic(op, ["s0", "d1", "s2"])


def test_missing_delegate_context_requires_nonobservation_including_the_null_arm():
    from grea.recovery.code.arm64.player_constructors import unread_delegate_context
    # cbz x1,slow; ret; slow: mov x0,x3; ret
    data=bytes.fromhex("410000b4c0035fd6e00303aac0035fd6")
    layout=SimpleNamespace(elf=SimpleNamespace(extents={0x8000:(0,len(data))},data=data))
    assert unread_delegate_context(layout,0x8000,True)
    assert not unread_delegate_context(layout,0x8000,False)


def test_selected_flow_budget_and_floating_bit_patterns():
    from grea.recovery.code.arm64.components import MAX_FLOW_METHODS, MAX_LAYOUT_TYPES, indices
    from grea.recovery.code.arm64.player_calls import as_value, number
    layout=SimpleNamespace(is_ref=lambda k:False)
    assert "0x80000000u" in as_value(layout,number(0x80000000,32),"float")
    assert "0x7ff8000000000001UL" in as_value(layout,number(0x7ff8000000000001,64),"double")
    assert len(indices(list(range(16384)),20000,MAX_FLOW_METHODS))==16384
    for items in (list(range(16385)),[7,7],[-1]):
        with pytest.raises(ValueError): indices(items,20000,MAX_FLOW_METHODS)
    with pytest.raises(ValueError): indices(list(range(513)),5000)
    assert len(indices(list(range(1024)),5000,MAX_LAYOUT_TYPES))==1024
    with pytest.raises(ValueError): indices(list(range(1025)),5000,MAX_LAYOUT_TYPES)


def test_disposable_surface_uses_registered_slot_for_public_and_explicit_implementations():
    from grea.recovery.code.arm64.player_iterators import iterator_surface
    method={"name":"Dispose","flags":6,"parameterCount":0,"declaringType":1,"returnTypeIndex":3}
    layout=SimpleNamespace(assembly={2:"mscorlib"},names={2:("System","IDisposable")},methods=[method],types={1:{"flags":0}})
    registration=SimpleNamespace(layout=layout,interfaces=lambda owner:(2,),kind=lambda index:"void",
                                 interface_target=lambda owner,iface,slot:{(1,2,0):0}[(owner,iface,slot)])
    assert iterator_surface(registration,1,set())==((),{})
    assert iterator_surface(registration,1,{0})==((2,),{})
    method.update(name="System.IDisposable.Dispose",flags=1)
    assert iterator_surface(registration,1,{0})==((2,),{0:("void global::System.IDisposable.Dispose()",False)})
    method["parameterCount"]=1
    with pytest.raises(Gap,match="disposal"):
        iterator_surface(registration,1,{0})
    layout.types[1]["flags"]=32
    assert iterator_surface(registration,1,set())==((2,),{})


@pytest.mark.parametrize("paired",[False,True])
def test_dictionary_enumerator_copy_requires_all_40_bytes_from_the_same_return_buffer(paired):
    from grea.recovery.code.arm64.frame import PlayerFrame
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_enumerators import transfer
    kind=ClosedReference(10,("string","object"))
    layout=SimpleNamespace(names={10:("System.Collections.Generic","Dictionary`2.Enumerator")},
                           assembly={10:"mscorlib"},bits={10:1})
    ins={100:("ldur","q0, [sp, #0x10]"),104:("ldur","q1, [sp]"),108:("ldr","x8, [sp, #0x20]"),
         112:("stp","q1, q0, [sp, #0x30]"),116:("str","x8, [sp, #0x50]")}
    if paired:
        ins[100]=("ldp","q1, q0, [sp]")
        ins[104]=("adrp","x12, #0x6000")
    def invocation():
        frame=PlayerFrame()
        frame.adjust(-96)
        frame.store(-96,40,Operand("enumerator",data=(kind,"source"),width=320))
        return SimpleNamespace(layout=layout,pc=100,frame=frame,lines=[],regs={},ins=ins,blocks=SimpleNamespace(labels=set(),declarations=[]))
    flow=invocation()
    assert transfer(flow,100,*ins[100])==120
    assert flow.frame.load(-48,40).data==(kind,"enumeratorCopy_64")
    assert flow.lines==["enumeratorCopy_64 = source;"]
    ins[116]=("str","x8, [sp, #0x48]")
    with pytest.raises(Gap,match="incomplete"):
        transfer(invocation(),100,*ins[100])
    ins.update({116:("adrp","x9, #0x2000"),120:("ldr","x9, [x9, #0x20]"),
                124:("add","x1, sp, #0x30"),128:("ldr","x9, [x9]"),132:("str","x8, [sp, #0x50]")})
    flow=invocation()
    calls=[]
    def loaded(base,offset,dest,size):
        calls.append((base.kind,offset,dest,size))
        return Operand("slot" if base.kind=="page" else "class",data=0x3000)
    flow.loaded=loaded
    assert transfer(flow,100,*ins[100])==136
    assert calls==[("page",32,"x9",8),("slot",0,"x9",8)]
    assert flow.regs["g1"].data==-48 and flow.regs["g9"].kind=="class"
    assert flow.frame.load(-48,40).data==(kind,"enumeratorCopy_64")
    ins[132]=("mov","x19, x9")
    ins[136]=("str","x8, [sp, #0x50]")
    flow=invocation()
    flow.loaded=loaded
    assert transfer(flow,100,*ins[100])==140
    assert flow.regs["g19"]==flow.regs["g9"]
    ins[132]=("mov","x8, x9")
    with pytest.raises(Gap,match="incomplete dictionary enumerator stack copy"):
        transfer(flow,100,*ins[100])


@pytest.mark.parametrize("src,kind",[("s1","float"),("d1","double")])
@pytest.mark.parametrize("dest,result",[("w0","int"),("x0","long")])
def test_signed_float_truncation_preserves_nan_and_saturation(src,kind,dest,result):
    from grea.recovery.code.arm64.player_blocks import Blocks
    graph=Blocks.__new__(Blocks)
    graph.labels={104}
    graph.edge=lambda dest: None
    graph.flow=SimpleNamespace(ins={100:("fcvtzs",dest+", "+src),104:("ret","")},regs={},
        read=lambda reg:Operand(kind,"input"),local=lambda ty,expr:Operand(ty,expr))
    graph.body(100)
    assert graph.flow.regs["g0"]==Operand(result,f"{kind}.IsNaN(input) ? 0 : input >= {result}.MaxValue ? {result}.MaxValue : input <= {result}.MinValue ? {result}.MinValue : ({result})input")
    graph.flow.ins[100]=("scvtf","s0, "+src)
    graph.body(100)
    assert ("SingleToInt32Bits(input)" if src=="s1" else "DoubleToInt64Bits(input)") in graph.flow.regs["v0"].text
    graph.flow.ins[100]=("scvtf","s0, "+("d1" if src=="s1" else "s1"))
    with pytest.raises(Gap,match="bit width"): graph.body(100)


def test_float_aggregate_getter_requires_an_exact_unmodified_scalar_load():
    from grea.recovery.code.arm64.player_aggregates import float_getter
    # ldr s0,[x0,#12]; ret
    elf=SimpleNamespace(data=bytes.fromhex("000c40bdc0035fd6"),extents={0x9000:(0,8)})
    layout=SimpleNamespace(descriptor=lambda idx:(0,12<<16),elf=elf,method_address=lambda m:0x9000)
    method=dict(flags=6,parameterCount=0,name="get_Last",returnTypeIndex=1)
    assert float_getter(layout,method)==12
    elf.data=bytes.fromhex("200c40bdc0035fd6")  # receiver in x1
    assert float_getter(layout,method) is None
    elf.data=bytes.fromhex("000c40bdc0035fd6")
    layout.descriptor=lambda idx:(0,0x200c0000)
    assert float_getter(layout,method) is None


def test_static_out_array_requires_the_exact_field_type_and_addressable_storage():
    from grea.recovery.code.arm64.player_calls import reference_argument
    field=SimpleNamespace(kind="long[]",index=2)
    layout=SimpleNamespace(fields={2:{"name":"values"}},is_ref=lambda k:k=="long[]")
    flow=SimpleNamespace(get_field=lambda base,offset:(field,"Owner.values"),layout=layout,fields=set())
    address=Operand("static",data=1)
    assert reference_argument(flow,address,"out long[]")=="out Owner.values" and flow.fields=={2}
    with pytest.raises(Gap,match="addressable"): reference_argument(flow,address,"out int[]")
    layout.fields[2]["name"]="<Values>k__BackingField"
    with pytest.raises(Gap,match="addressable"): reference_argument(flow,address,"out long[]")


def test_metadata_guard_accepts_a_proven_saved_one_and_a_prior_initialized_slot():
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_flow import PlayerFlow
    from grea.recovery.code.arm64.lowering import reg_key
    elf=SimpleNamespace(relocations={0x1000},pointer=lambda addr:0x2000,u64=lambda addr:(1<<29)|3)
    layout=SimpleNamespace(elf=elf)
    klass=Operand("class",data=4)
    flow=SimpleNamespace(pc=4,helpers={"initializeMetadata":0x9000},layout=layout,guards={0x3000},
        regs={"g19":Operand("page",data=0x4000),"g20":number(1,32),"g21":Operand("slot",data=(0x3000,1,4)),"g0":klass},
        ins={8:("adrp","x0, #0x1000"),12:("ldr","x0, [x0]"),16:("bl","#0x9000"),
             20:("ldr","x0, [x21]"),24:("strb","w20, [x19]")})
    flow.read=lambda reg:flow.regs[reg_key(reg)]
    flow.loaded=lambda base,offset,reg,size:klass
    flow.clobber=lambda:flow.regs.pop("g0",None)
    flag=Operand("flag",data=0x4000)
    assert PlayerFlow.metadata_guard(flow,flag,28)==28
    assert flow.guards=={0x2000,0x3000} and flow.regs["g0"]==klass
    flow.guards.clear()
    with pytest.raises(Gap,match="reload"): PlayerFlow.metadata_guard(flow,flag,28)
    flow.regs["g20"]=number(0,32)
    with pytest.raises(Gap,match="flag value"): PlayerFlow.metadata_guard(flow,flag,28)


@pytest.mark.parametrize("restore,valid",[("x9, x20",True),("x10, x20",False)])
def test_metadata_guard_preserves_only_a_matching_callee_saved_backup(restore,valid):
    from grea.recovery.code.arm64.player_flow import PlayerFlow
    flow=PlayerFlow.__new__(PlayerFlow)
    flow.pc=4
    elf=SimpleNamespace(relocations={0x1000},pointer=lambda addr:0x2000,u64=lambda addr:(1<<29)|3)
    flow.layout=SimpleNamespace(elf=elf)
    flow.helpers={"initializeMetadata":0x9000}
    flow.guards=set()
    before=Operand("slot",data=(0x3000,1,4))
    flow.regs={"g9":before,"g19":Operand("page",data=0x4000),"g20":Operand("page",data=0x5000)}
    ops=[("adrp","x0, #0x1000"),("ldr","x0, [x0]"),("mov","x20, x9"),("bl","#0x9000"),
         ("mov",restore),("mov","w8, #1"),("strb","w8, [x19]")]
    flow.ins={8+4*i:ins for i,ins in enumerate(ops)}
    if valid:
        assert flow.metadata_guard(Operand("flag",data=0x4000),36)==36
        assert flow.regs["g9"]==before and "g20" not in flow.regs
    else:
        with pytest.raises(Gap): flow.metadata_guard(Operand("flag",data=0x4000),36)


@pytest.mark.parametrize("destination", ["#0x24", "#0x20"])
def test_metadata_guard_with_a_direct_join_skips_the_interleaved_block(destination):
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    flow.pc = 4
    flow.helpers = {"initializeMetadata": 0x9000}
    flow.layout = SimpleNamespace(elf=SimpleNamespace(relocations={0x1000}, pointer=lambda _: 0x2000,
                                                     u64=lambda _: (1 << 29) | 3))
    flow.guards = set()
    flow.regs = {"g19": Operand("page", data=0x4000)}
    flow.ins = {8: ("adrp", "x0, #0x1000"), 12: ("ldr", "x0, [x0]"), 16: ("bl", "#0x9000"),
                20: ("mov", "w8, #1"), 24: ("strb", "w8, [x19]"), 28: ("b", destination),
                32: ("str", "wzr, [x1]")}
    flag = Operand("flag", data=0x4000)
    if destination == "#0x24":
        assert flow.metadata_guard(flag, 36) == 36
        assert flow.guards == {0x2000}
    else:
        with pytest.raises(Gap, match="metadata guard store"):
            flow.metadata_guard(flag, 36)
        assert not flow.guards


def test_list_enumerator_fragments_require_one_snapshot_and_both_native_offsets():
    from grea.recovery.code.arm64.frame import PlayerFrame
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_enumerators import transfer
    from grea.recovery.code.arm64.player_specializations import argument_evidence
    kind=ClosedReference(10,("object",))
    source=Operand("listEnumerator",data=(kind,"original"),width=192)
    layout=SimpleNamespace(names={10:("System.Collections.Generic","List`1.Enumerator")},
                           assembly={10:"mscorlib"},bits={10:1},types={10:{"flags":2}})
    flow=SimpleNamespace(layout=layout,pc=100,frame=PlayerFrame(),lines=[],regs={},
                         blocks=SimpleNamespace(labels=set(),declarations=[]),ins={104:("ldr","x8, [sp, #0x10]")})
    flow.frame.adjust(-64)
    flow.frame.store(-64,24,source)
    assert transfer(flow,100,"ldr","q0, [sp]")==108
    assert flow.lines==["enumeratorCopy_64 = original;"]
    flow.pc=108
    flow.ins[112]=("str","x8, [sp, #0x30]")
    assert transfer(flow,108,"str","q0, [sp, #0x20]")==116
    assert flow.frame.load(-32,24).data==(kind,"enumeratorStorage_6c")
    assert flow.lines[-1]=="enumeratorStorage_6c = enumeratorCopy_64;"
    flow.ins[112]=("str","x8, [sp, #0x28]")
    with pytest.raises(Gap,match="different native fragments"):
        transfer(flow,108,"str","q0, [sp, #0x20]")
    from grea.recovery.code.arm64.player_calls import number
    flow.regs["v1"]=number((1<<127)+37,128)
    flow.ins[112]=("str","q1, [sp]")
    flow.ins[116]=("str","x8, [sp, #0x30]")
    assert transfer(flow,108,"str","q0, [sp, #0x20]")==120
    assert flow.frame.load(-64,16)==flow.regs["v1"]
    assert flow.frame.load(-32,24).data==(kind,"enumeratorStorage_6c")
    flow.ins[112]=("str","q1, [sp, #0x28]")
    with pytest.raises(Gap, match="overlaps"): transfer(flow,108,"str","q0, [sp, #0x20]")
    assert argument_evidence(kind)==dict(definition=10,arguments=["object"])


@pytest.mark.parametrize("name,count", [("Vector2",2),("Vector3",3),("Vector4",4)])
def test_out_vector_requires_contiguous_writable_fields_and_matching_native_size(name,count):
    import struct
    from grea.recovery.code.arm64.player_aggregates import out_vector_members
    fields={4*i:SimpleNamespace(index=i,kind="float") for i in range(count)}
    flags=[6]*count
    layout=SimpleNamespace(names={1:("UnityEngine",name)},assembly={1:"UnityEngine.CoreModule"},size_ptrs=0,
        fields=[{"typeIndex":i,"name":c} for i,c in enumerate("xyzw"[:count])],
        field_map=lambda k:fields,descriptor=lambda i:(0,flags[i]),
        elf=SimpleNamespace(data=struct.pack("<I",16+4*count),pointer=lambda a:4,offset=lambda a,n:0))
    assert out_vector_members(layout,1,4*count)==tuple("xyzw"[:count])
    with pytest.raises(Gap): out_vector_members(layout,1,4*count+4)
    flags[-1]=0x26
    with pytest.raises(Gap): out_vector_members(layout,1)
    layout.names[1]=("UnityEngine","Hash128")
    assert out_vector_members(layout,1,16)==()


@pytest.mark.parametrize("flags,size,accepted", [(6,32,True),(6,28,False),(0x26,32,False),(1,32,False)])
def test_packed_float_store_requires_complete_public_writable_fields(flags,size,accepted):
    import struct
    from grea.recovery.code.arm64.player_aggregates import writable_float_storage
    fields={4*i:SimpleNamespace(index=i,kind="float") for i in range(4)}
    layout=SimpleNamespace(bits={1:1},fields=[{"typeIndex":i} for i in range(4)],size_ptrs=0,
        field_map=lambda k:fields,descriptor=lambda i:(0,flags if i==3 else 6),
        elf=SimpleNamespace(data=struct.pack("<I",size),pointer=lambda a:4,offset=lambda a,n:0))
    assert writable_float_storage(layout,1)==(fields if accepted else {})


@pytest.mark.parametrize("high_kind", ["float", "int"])
@pytest.mark.parametrize("count", [2, 3])
def test_packed_float_pair_copies_native_words_into_managed_fields(high_kind, count):
    import struct
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    lanes = {4*i: SimpleNamespace(index=i, kind="float") for i in range(count)}
    flow = PlayerFlow.__new__(PlayerFlow)

    def unproven_scalar(kind):
        raise Gap("non-scalar value layout")

    flow.layout = SimpleNamespace(
        bits={1: 1}, names={1: ("UnityEngine", f"Vector{count}")}, size_ptrs=0,
        fields=[dict(typeIndex=i, name=name) for i, name in enumerate("xyz"[:count])],
        descriptor=lambda _: (0, 6), field_map=lambda _: lanes, is_ref=lambda kind: kind == 2,
        scalar=unproven_scalar,
        elf=SimpleNamespace(data=struct.pack("<I", 16 + 4*count), pointer=lambda _: 4, offset=lambda *args: 0),
    )
    flow.counter = 0
    flow.lines = []
    flow.fields = set()
    flow.get_field = lambda base, offset: (SimpleNamespace(index=3, kind=1), "target.position")
    source = Operand("ulong", "bits", ("adjacent32", "float", high_kind), 64)
    if high_kind == "int":
        with pytest.raises(Gap, match="non-scalar"):
            flow.write(Operand(2, "target"), 16, 8, source)
        assert not flow.lines
    else:
        flow.write(Operand(2, "target"), 16, 8, source)
        initial = "default" if count == 2 else "target.position"
        assert flow.lines == [
            f"global::UnityEngine.Vector{count} nativeValue1 = {initial};",
            "nativeValue1.x = global::System.BitConverter.Int32BitsToSingle(unchecked((int)(bits)));",
            "nativeValue1.y = global::System.BitConverter.Int32BitsToSingle(unchecked((int)(bits >> 32)));",
            "target.position = nativeValue1;",
        ]
        assert flow.fields == {0, 1, 3}


def test_quad_constant_store_uses_the_registered_field_address_span():
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    instance = Operand(1, "this")
    fields = {16 + i * 4: SimpleNamespace(index=i, kind="float") for i in range(4)}
    flow.layout = SimpleNamespace(is_ref=lambda kind: kind == 1, scalar=lambda kind: kind)
    flow.this_addresses = {"this.first": (instance, 16)}
    flow.lines = []
    flow.fields = set()

    def get_field(base, offset):
        assert base == instance
        if offset not in fields:
            raise Gap("unresolved lane")
        index = fields[offset].index
        return fields[offset], f"this.field{index}"

    flow.get_field = get_field
    lanes = (0x3f800000, 0x40000000, 0x40400000, 0x40800000)
    address = Operand("managedAddress", "this.first", "float")
    value = number(sum(bits << (i * 32) for i, bits in enumerate(lanes)), 128)
    flow.write(address, 0, 16, value)
    assert flow.fields == {0, 1, 2, 3}
    assert flow.lines == [
        f"this.field{i} = global::System.BitConverter.Int32BitsToSingle(unchecked((int){bits}u));"
        for i, bits in enumerate(lanes)
    ]

    fields.pop(28)
    flow.lines.clear()
    with pytest.raises(Gap, match="unresolved lane"):
        flow.write(address, 0, 16, value)
    assert not flow.lines


@pytest.mark.parametrize("attributes", [0x36, 0x31, 0x16, 0x56])
def test_public_static_engine_float_requires_readonly_registered_field(attributes):
    from grea.recovery.code.arm64.player_aggregates import static_float_lane

    layout = SimpleNamespace(
        assembly={1: "UnityEngine.CoreModule"}, names={1: ("UnityEngine", "ScalarConstants")},
        types={1: {"flags": 1}}, fields={7: {"typeIndex": 9, "name": "Unit"}},
        descriptor=lambda _: (0, attributes),
    )
    field = SimpleNamespace(kind="float", index=7)
    flow = SimpleNamespace(
        layout=layout, registration=SimpleNamespace(static_fields=lambda _: {4: field}),
        local=lambda kind, expression: Operand(kind, expression, width=32),
    )
    expected = Operand("float", "global::UnityEngine.ScalarConstants.Unit", width=32)
    assert static_float_lane(flow, 1, 4) == (expected if attributes == 0x36 else None)
    assert static_float_lane(flow, 1, 5) is None


def test_array_float_lanes_keep_their_storage_width_and_bits():
    from grea.recovery.code.arm64.player_flow import vector_slot
    layout=SimpleNamespace(is_ref=lambda k:False)
    assert vector_slot(layout,"float[]",36,4)==("float",1)
    assert vector_slot(layout,"double[]",40,8)==("double",1)
    assert vector_slot(layout,"float[]",36,8) is None


@pytest.mark.parametrize("member,kinds,result,expression", [
    ("Add", ("float",), "void", "values.Add(sample);"),
    ("set_Item", ("int", "float"), "void", "values[index] = sample;"),
    ("get_Item", ("int",), "float", "values[index]"),
])
def test_closed_float_list_members_use_separate_integer_and_float_registers(member, kinds, result, expression):
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_collections import framework_member

    owner = ClosedReference(4, ("float",))
    method = dict(name=member, index=9, flags=6, parameterCount=len(kinds), returnTypeIndex=1)
    registers = {"x0": Operand(owner, "values", width=64), "w1": Operand("int", "index", width=32),
                 "s0": Operand("float", "sample", width=32)}
    flow = SimpleNamespace(
        layout=SimpleNamespace(assembly={4: "mscorlib"}, names={4: ("System.Collections.Generic", "List`1")},
                               parameters=lambda *args: zip(kinds, ("a", "b")), is_ref=lambda kind: kind == owner),
        registration=SimpleNamespace(generic_type=lambda *args: result), pc=128, eh=[], lines=[], calls=[], regs={},
        clobber=lambda: None, read=registers.__getitem__, local=lambda kind, value: Operand(kind, value, width=32),
    )
    assert framework_member(flow, 4096, method, owner, 12)
    assert flow.calls == [dict(pc=128, method=9, methodSpec=12, target=4096)]
    if result == "void":
        assert flow.lines == [expression]
        assert not flow.regs
    else:
        assert flow.regs == {"v0": Operand("float", expression, width=32)}


@pytest.mark.parametrize("assembly", ["mscorlib", "GameLogic"])
def test_registered_queue_clear_binds_only_the_framework_closed_type(assembly):
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_collections import framework_member

    owner = ClosedReference(4, ("int",))
    flow = SimpleNamespace(
        layout=SimpleNamespace(assembly={4: assembly}, names={4: ("System.Collections.Generic", "Queue`1")},
                               parameters=lambda *args: ()),
        registration=SimpleNamespace(generic_type=lambda *args: "void"),
        pc=128, eh=[], lines=[], calls=[], clobber=lambda: None,
        read=lambda _: Operand(owner, "pending", width=64),
    )
    method = dict(name="Clear", index=9, flags=6, parameterCount=0, returnTypeIndex=1)
    bound = framework_member(flow, 4096, method, owner, 12)
    assert bound == (assembly == "mscorlib")
    assert flow.lines == (["pending.Clear();"] if bound else [])
    assert flow.calls == ([dict(pc=128, method=9, methodSpec=12, target=4096)] if bound else [])


@pytest.mark.parametrize("obstruction", [None, "live scratch", "branch", "different body", "different instance"])
def test_inlined_clear_requires_the_registered_value_list_body(obstruction):
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_collections import inlined_list_clear

    closed = ClosedReference(4, (14,))
    method = dict(name="Clear", index=0, flags=6, genericContainerIndex=-1, parameterCount=0, returnTypeIndex=1)
    native = bytes.fromhex("081c40b9 08050011 1f200329 c0035fd6")
    if obstruction == "different body":
        native = native[:4] + bytes.fromhex("08090011") + native[8:]
    layout = SimpleNamespace(
        types={4: dict(methodStart=0, methodCount=1)}, methods=[method],
        names={4: ("System.Collections.Generic", "List`1")}, assembly={4: "mscorlib"},
        kind=lambda _: "void", is_ref=lambda kind: kind != 14,
        elf=SimpleNamespace(data=native, extents={4096: (0, len(native))}),
    )

    def generic_call(spec, address):
        if spec == 18:
            raise Gap("unsupported generic value type")
        arguments = (15,) if obstruction == "different instance" else (14,)
        return method, arguments, ()

    registration = SimpleNamespace(
        canonical_arguments=lambda args: args,
        implementations=lambda _: (4096,),
        bodies={4096: [(18, (0, 15, -1)), (17, (0, 14, -1))]},
        generic_call=generic_call,
    )
    flow = SimpleNamespace(
        layout=layout, registration=registration, eh=[], lines=[], calls=[],
        regs={"g9": Operand(closed, "vertices"), "g10": Operand("int", "previous")},
        ins={132: ("add", "w10, w10, #1"), 136: ("stp", "wzr, w10, [x9, #0x18]")},
    )
    live = {140: {"g10"} if obstruction == "live scratch" else set()}
    labels = {132} if obstruction == "branch" else set()
    assert inlined_list_clear(flow, 128, "w10, [x9, #0x1c]", live, labels) == (obstruction is None)
    if obstruction is None:
        assert flow.lines == ["vertices.Clear();"]
        assert flow.calls == [dict(pc=128, method=0, methodSpec=17, target=4096, inlined=True)]
        assert set(flow.regs) == {"g9"}
    else:
        assert not flow.lines and not flow.calls and set(flow.regs) == {"g9", "g10"}


@pytest.mark.parametrize("offset", [0x20, 0x24])
def test_inlined_hashset_count_requires_the_registered_native_field_offset(offset):
    from grea.recovery.code.arm64.layout import ClosedReference
    from grea.recovery.code.arm64.player_collections import hashset_count

    closed = ClosedReference(4, ("string",))
    method = dict(name="get_Count", index=0, flags=2534, parameterCount=0, returnTypeIndex=1)
    native = bytes.fromhex("002040b9c0035fd6")
    layout = SimpleNamespace(
        types={4: dict(methodStart=0, methodCount=1)}, methods=[method],
        kind=lambda _: "int", elf=SimpleNamespace(data=native, extents={4096: (0, len(native))}),
    )
    registration = SimpleNamespace(
        canonical_arguments=lambda args: ("object",) if args == ("string",) else (),
        implementations=lambda index: [4096] if index == 0 else [],
        bodies={4096: [(17, (0, 14, -1))]},
        generic_call=lambda spec, address: (method, ("object",), ()),
    )
    flow = SimpleNamespace(layout=layout, registration=registration)
    if offset == 0x20:
        assert hashset_count(flow, closed, offset) == (0, 17, 4096)
    else:
        with pytest.raises(Gap, match="differs from its registered getter"):
            hashset_count(flow, closed, offset)


@pytest.mark.parametrize("version_offset", ["0x38", "0x1c"])
@pytest.mark.parametrize("element", ["string", "uint"])
def test_hashset_enumerator_requires_the_registered_constructor_layout(monkeypatch, version_offset, element):
    from grea.recovery.code.arm64 import player_enumerators
    from grea.recovery.code.arm64.layout import ClosedReference

    owner = ClosedReference(0, (element,))
    iterator = ClosedReference(1, (element,))
    constructor = dict(declaringType=1, name=".ctor")
    method = dict(index=1, declaringType=0, name="GetEnumerator")
    getter_ops = [
        ("stp", "xzr, xzr, [x8]"), ("str", "xzr, [x8, #0x10]"), ("ldr", "x9, [x1, #0x20]"),
        ("mov", "x1, x0"), ("mov", "x0, x8"), ("ldr", "x9, [x9, #0xc0]"),
        ("ldr", "x2, [x9, #0xa8]"), ("b", "#0x2000"),
    ]
    ctor_ops = [
        ("str", "x30, [sp, #-0x10]!"), ("str", "x1, [x0]"), ("str", "wzr, [x0, #8]"),
        ("cbz", "x1, #0x2024"), ("ldr", f"w8, [x1, #{version_offset}]"),
        ("str", "xzr, [x0, #0x10]"), ("str", "w8, [x0, #0xc]"),
        ("ldr", "x30, [sp], #0x10"), ("ret", ""), ("bl", "#0x3000"),
    ]
    if element == "uint":
        ctor_ops[3:7] = [("cbz", "x1, #0x2020"), ("ldr", f"w8, [x1, #{version_offset}]"),
                         ("stp", "w8, wzr, [x0, #0xc]")]
    monkeypatch.setattr(player_enumerators, "operations", lambda _, address: {4096: getter_ops, 8192: ctor_ops}[address])
    monkeypatch.setattr(player_enumerators, "bound_return", lambda *_: iterator)

    def context_operand(receiver, slot):
        assert receiver == owner and slot == 21
        return "contextMethod", (8, 0, owner.arguments, ())

    stores = []
    flow = SimpleNamespace(
        layout=SimpleNamespace(bits={0: 0, 1: 1}, assembly={0: "System.Core", 1: "System.Core"},
                               names={0: ("System.Collections.Generic", "HashSet`1"),
                                      1: ("System.Collections.Generic", "HashSet`1.Enumerator")},
                               methods=[constructor]),
        registration=SimpleNamespace(list_current=lambda kind: kind == iterator, context_operand=context_operand,
                                     implementations=lambda mid: [8192] if mid == 0 else []),
        helpers={"nullException": 0x3000}, pc=128, lines=[], calls=[], blocks=SimpleNamespace(declarations=[]),
        clobber=lambda: None, read=lambda _: Operand(owner, "items"),
        frame=SimpleNamespace(store=lambda *entry: stores.append(entry)),
    )
    address = Operand("stack", data=-32)
    if version_offset == "0x38":
        assert player_enumerators.list_call(flow, 4096, method, owner, 7, address)
        assert flow.lines == ["enumerator_80 = items.GetEnumerator();"]
        assert stores == [(-32, 24, Operand("listEnumerator", data=(iterator, "enumerator_80"), width=192))]
        flow.frame = SimpleNamespace(sp=-64, slots={(start, size): value for start, size, value in stores})
        flow.layout.is_ref = lambda kind: kind == "string"
        flow.local = lambda kind, text: Operand(kind, text, width=64 if kind == "string" else 32)
        flow.regs = {}
        reg, wrong = ("x", "w") if element == "string" else ("w", "x")
        assert player_enumerators.transfer(flow, 128, "ldr", f"{reg}7, [sp, #0x30]") == 132
        assert flow.regs["g7"] == flow.local(element, "enumerator_80.Current")
        with pytest.raises(Gap, match="native width"):
            player_enumerators.transfer(flow, 128, "ldr", f"{wrong}7, [sp, #0x30]")
    else:
        with pytest.raises(Gap, match="unproven list enumerator construction"):
            player_enumerators.list_call(flow, 4096, method, owner, 7, address)
        assert not stores


@pytest.mark.parametrize(("array", "store"), [
    ("int[]", "entries[index] = 0;"),
    ("uint[]", "entries[index] = 0u;"),
    ("float[]", "entries[index] = global::System.BitConverter.Int32BitsToSingle(0);"),
])
def test_scaled_word_store_accepts_the_zero_register_for_typed_arrays(array, store):
    from grea.recovery.code.arm64.player_blocks import Blocks
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    flow = PlayerFlow.__new__(PlayerFlow)
    flow.layout = SimpleNamespace(is_ref=lambda kind: False)
    flow.regs = {"g10": Operand("arrayData", "entries", array), "g8": Operand("long", "index", width=64)}
    flow.lines = []
    graph = Blocks.__new__(Blocks)
    graph.flow = flow
    args = ["wzr", "[x10", "x8", "lsl #2]"]
    assert graph.arithmetic("str", args)
    assert flow.lines == [store]
    assert not graph.arithmetic("ldr", args)
    flow.regs["g10"] = Operand("arrayData", "entries", "byte[]")
    assert not graph.arithmetic("str", args)


@pytest.mark.parametrize("opcode,condition_code,comparison",[("cmn","hs","<"),("cmn","lo",">=")])
def test_addition_carry_uses_unsigned_wrapping(opcode,condition_code,comparison):
    from grea.recovery.code.arm64.player_blocks import condition
    from grea.recovery.code.arm64.player_calls import number
    flags=(opcode,number(0xffffffff,32),number(1,32),32)
    assert condition(SimpleNamespace(),flags,condition_code)==f"(unchecked(4294967295u + 1u) {comparison} 4294967295u)"



@pytest.mark.parametrize("nzcv,fallback", [(0,"false"),(4,"true")])
def test_conditional_compare_preserves_zero_flag_on_both_paths(nzcv,fallback):
    from grea.recovery.code.arm64.player_blocks import Blocks,condition
    from grea.recovery.code.arm64.player_calls import number
    from grea.recovery.code.arm64.player_flow import PlayerFlow
    flow=PlayerFlow.__new__(PlayerFlow)
    flow.layout=SimpleNamespace(is_ref=lambda kind:False)
    flow.regs={"g0":number(7,32),"g1":number(9,32)}
    flow.lines=[]
    flow.counter=0
    flow.ins={100:("cmp","w0, #1"),104:("ccmp",f"w1, #9, #{nzcv}, ne"),108:("ret","")}
    graph=Blocks.__new__(Blocks)
    graph.flow,graph.labels,graph.edge=flow,{108},lambda address:None
    graph.body(100)
    left,right=flow.regs["flagLeft"],flow.regs["flagRight"]
    flags=("ccmp-zero",left,right,32)
    assert flow.lines==[f"bool nativeValue1 = ((7u != 1u) ? (9u == 9u) : {fallback});"]
    assert condition(flow,flags,"ne")=="!nativeValue1"
    with pytest.raises(Gap):
        condition(flow,flags,"ge")


def test_closed_compiler_type_uses_its_original_nongeneric_enclosing_type():
    from grea.recovery.code.arm64.components import qualified
    from grea.recovery.code.arm64.layout import ClosedReference, RefClass
    layout=SimpleNamespace(names={1:("Sample","Outer.<>c__DisplayClass1_0`1")})
    assert qualified(layout,RefClass(ClosedReference(1,("int",))))=="ref global::Sample.Outer.GreaCompiler_DisplayClass_1_0<int>"
    with pytest.raises(Gap):
        qualified(layout,ClosedReference(1,("int","int")))


@pytest.mark.parametrize("cached", [False, True])
@pytest.mark.parametrize("fault", ["", "other-depth", "overwritten-target", "wrong-scale", "live-flags"])
def test_indexed_class_test_preserves_only_proven_ancestor_index(cached, fault, monkeypatch):
    from grea.recovery.code.arm64 import player_blocks
    from grea.recovery.code.arm64.player_flow import PlayerFlow

    graph = player_blocks.Blocks.__new__(player_blocks.Blocks)
    flow = graph.flow = PlayerFlow.__new__(PlayerFlow)
    expected = Operand("typeDepth", data=4, width=32)
    actual = Operand("runtimeDepth", "item", 3, 32)
    flow.layout = SimpleNamespace(is_ref=lambda k: k in (3, 4))
    flow.include_reference = lambda kind: None
    monkeypatch.setattr(player_blocks, "qualified", lambda layout, kind: "Target")
    flow.regs = {"g1": Operand("class", data=4), "g2": Operand(3, "item"),
                 "g9": Operand("runtimeClass", "item", 3), "g8": expected}
    flow.ins = {104: ("b.lo", "#0xc8"), 108: ("ldr", "x10, [x9, #0xc8]")}
    cursor = 112
    if cached:
        flow.regs["g11"] = Operand("typeDepthIndex", data=4)
    else:
        flow.ins[112] = ("sub", "x11, x8, #1")
        cursor += 4
    flow.ins[cursor] = ("ldr", "x12, [x10, x11, lsl #3]")
    flow.ins[cursor + 4] = ("cmp", "x12, x1")
    flow.ins[cursor + 8] = ("b.ne", "#0xc8")
    hit = cursor + 12
    graph.live = {hit: {"g11"}, 200: set()}
    if fault == "other-depth":
        flow.regs["g11" if cached else "g8"] = Operand("typeDepthIndex" if cached else "typeDepth", data=5)
    elif fault == "overwritten-target":
        flow.ins[cursor + 4] = ("cmp", "x12, x10")
    elif fault == "wrong-scale":
        flow.ins[cursor] = ("ldr", "x12, [x10, x11, lsl #2]")
    elif fault == "live-flags":
        graph.live[hit].add("nzcv")

    edges = {}
    flow.lines = []
    graph.edge = lambda destination: edges.update({destination: flow.regs.copy()})
    assert graph.indexed_class_test(100, actual, expected) == (not fault)
    if not fault:
        assert edges[hit]["g11"] == Operand("typeDepthIndex", data=4)
        assert edges[hit]["g2"].kind == 4
        assert edges[200]["g2"].kind == 3
        assert ("g11" in edges[200]) == cached
    else:
        assert not edges


# A64 results with the default FPCR. A signalling NaN wins over a quiet one and is quieted,
# then the first NaN operand wins; an invalid operation gives the positive default NaN.
# x64 instead keeps the first NaN operand and produces the negative default NaN 0xffc00000.
SCALAR_NAN_CASES = [
    ("fmul", 0x7fc00123, 0xff800123, 0xffc00123),
    ("fmul", 0x7f800001, 0xffc00002, 0x7fc00001),
    ("fadd", 0x7fc00001, 0xffc00002, 0x7fc00001),
    ("fsub", 0x3f800000, 0xff800123, 0xffc00123),
    ("fdiv", 0xff800005, 0x3f800000, 0xffc00005),
    ("fmul", 0x7f800000, 0x00000000, 0x7fc00000),
    ("fadd", 0x7f800000, 0xff800000, 0x7fc00000),
    ("fsub", 0xff800000, 0xff800000, 0x7fc00000),
    ("fdiv", 0x80000000, 0x00000000, 0x7fc00000),
    ("fmul", 0x3fc00000, 0x40000000, 0x40400000),
    ("fdiv", 0x3f800000, 0x80000000, 0xff800000),
]


def test_scalar_single_arithmetic_follows_a64_nan_rules_on_any_host(tmp_path):
    from dotnet_sdk import require_sdk
    from grea.recovery.code.arm64.player_blocks import Blocks

    sdk = require_sdk()
    methods = []
    for index, (op, _, _, _) in enumerate(SCALAR_NAN_CASES):
        flow = SimpleNamespace(layout=SimpleNamespace(), regs={}, lines=[])
        flow.read = lambda source: Operand("float", "a" if source == "s1" else "b", width=32)

        def local(kind, expression, flow=flow):
            name = f"value{len(flow.lines)}"
            flow.lines.append(f"{kind} {name} = {expression};")
            return Operand(kind, name, width=32)

        flow.local = local
        graph = Blocks.__new__(Blocks)
        graph.flow = flow
        assert graph.arithmetic(op, ["s0", "s1", "s2"])
        result = flow.regs["v0"]
        assert result.kind == "float"
        methods.append(f"static float Case{index}(float a, float b) {{ {' '.join(flow.lines)} return {result.text}; }}")
    calls = [f"System.Console.WriteLine((uint)System.BitConverter.SingleToInt32Bits(Case{i}("
             f"Bits(args[{2 * i}]), Bits(args[{2 * i + 1}]))));" for i in range(len(SCALAR_NAN_CASES))]
    source = tmp_path / "Check.cs"
    source.write_text("class Check { static float Bits(string text) => System.BitConverter.Int32BitsToSingle("
                      "unchecked((int)uint.Parse(text))); " + " ".join(methods)
                      + " static void Main(string[] args) { " + " ".join(calls) + " } }", encoding="utf-8")
    # Pass the operands at run time: constant folding could quiet a signalling NaN before the operation.
    operands = [str(value) for _, a, b, _ in SCALAR_NAN_CASES for value in (a, b)]
    done = sdk.run(sdk.compile(tmp_path / "Check.exe", source), arguments=operands)
    assert [int(line) for line in done.stdout.split()] == [expected for *_, expected in SCALAR_NAN_CASES]
