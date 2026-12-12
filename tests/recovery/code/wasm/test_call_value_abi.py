import struct
from types import SimpleNamespace

import pytest

from grea.recovery.code.wasm.state_fragment_calls import CallMethods
from grea.recovery.code.wasm.state_fragment_layouts import LayoutMethods
from grea.recovery.code.wasm.state_fragment_methods import MethodSteps, recheck_member_copies
from grea.recovery.code.wasm.state_fragment_types import TypeMethods
from grea.recovery.code.wasm.wasm_frame_zero import proves_member_copy, proves_transfer
from grea.recovery.code.wasm.wasm_state_ir import lower
from grea.recovery.code.wasm.wasm_value_abi import i64_identity_conversion, opaque_i64_payload, whole_field_i64_lanes
from recovery.code.wasm.test_erased_receiver import run_managed
from recovery.code.wasm.test_frame_lifetimes import COPY_HELPER, FP, INT, ROW, ZERO_HELPER, address, encode, frame, target


VOID = dict(identity='void', storage='void', type='void')
MEMORY_ABI = dict(params=[127, 127, 127], results=[127])
TABLE = dict(module='loader', name='dispatch', elementType=0x70)


class CallBindings(CallMethods, LayoutMethods, TypeMethods):
    pass


def test_native_copy_proves_aligned_comparisons_and_same_base_xor():
    alignment = '200041086a417c714108490440000b'
    rounding = '200041086a417c7141086b20004b0440000b'
    unequal = '200041106a200073450440000b'
    copy = '20002001280200360200 20002001280204360204'
    payload = bytes.fromhex('00' + alignment + rounding + unequal + copy + '20000b')
    assert proves_member_copy(payload, 0, 8, 8)
    assert proves_transfer(payload, 16, 0, 8, 8)
    for wrong in (
        payload.replace(bytes.fromhex('410849'), bytes.fromhex('410949')),
        payload.replace(bytes.fromhex('41106a200073'), bytes.fromhex('41006a200073')),
        payload.replace(bytes.fromhex('360200'), bytes.fromhex('360201')),
        payload[:-3] + bytes.fromhex('20010b'),
    ):
        assert not proves_member_copy(wrong, 0, 8, 8)


def memory_bindings():
    bindings = CallBindings()
    helper = dict(functionIndex=7, offset=0, bytes=len(COPY_HELPER), typeSignature=MEMORY_ABI, sha256='copy')
    bindings.functions = {19: (helper, COPY_HELPER, 'definition')}
    bindings.modules = {'definition': {7: helper}}
    bindings.module_bytes = {'definition': COPY_HELPER}
    bindings.segment_slots = {'caller': {}, 'definition': {19: 7}}
    bindings.declared_types = {'caller': {4: MEMORY_ABI}}
    bindings.module_types = {'caller': {}}
    bindings.binding_imports = {sh: dict(tables=[TABLE]) for sh in bindings.segment_slots}
    bindings.image = SimpleNamespace(initialization_evidence=dict(
        definitionSegmentSha256='definition', bindings=[dict(segmentSha256='caller')]))
    return bindings


def test_native_copy_requires_unique_table_entry_signature_and_common_memory():
    key = ('indirect', 19, 4)
    bindings = memory_bindings()
    assert bindings.member_copy_helper('caller', key, 0, 16, 16)['tableSlot'] == 19
    assert bindings.frame_transfer_slot('caller', (19, 4), 32, 0, 16, 16)['typeIndex'] == 4
    for change in (
        lambda b: b.segment_slots['caller'].update({19: 4}),
        lambda b: b.declared_types['caller'].update({4: dict(MEMORY_ABI, results=[])}),
        lambda b: b.binding_imports['caller'].update(tables=[dict(TABLE, name='other')]),
        lambda b: setattr(b.image, 'initialization_evidence', None),
    ):
        bindings = memory_bindings()
        change(bindings)
        assert bindings.member_copy_helper('caller', key, 0, 16, 16) is None
        assert bindings.frame_transfer_slot('caller', (19, 4), 32, 0, 16, 16) is None


def test_native_copy_to_own_field_requires_its_registered_whole_value():
    bindings = memory_bindings()
    bindings.md = dict(types={ti: dict(flags=8, genericContainerIndex=-1, methodStart=0, methodCount=0)
                              for ti in (4, 9)}, methods=[])
    bindings.blocks = {4: ''}
    bindings.instance_slots = lambda ti: {8: [(4, 12)]} if ti == 4 else {}
    bindings.layout_for = lambda ti, owner: {8: dict(ROW, target='Payload', metadataFieldIndex=12,
                                                     sourceFieldVisibility=1)}
    bindings.value_type_definition = lambda ti: ti == 9
    bindings.payload_size = {4: 16, 9: 16}.__getitem__
    bindings.target_fields = {}
    key = ('indirect', 19, 4)
    proof = bindings.whole_member_transfer('caller', key, 4, 8, 9, None, 16, owner=4)
    assert proof['destination']['target'] == 'Payload'
    for size, owner in [(12, 4), (16, 9)]:
        assert bindings.whole_member_transfer('caller', key, 4, 8, 9, None, size, owner=owner) is None


def test_member_copy_bounds_an_uninflated_closed_reference_base():
    bindings = CallBindings()
    owner = dict(index=0, flags=0, genericContainerIndex=-1, fieldStart=0, fieldCount=1, parentTypeIndex=7)
    base = dict(index=1, flags=0, genericContainerIndex=0, fieldStart=1, fieldCount=1, parentTypeIndex=8)
    record = dict(index=2, flags=8, genericContainerIndex=-1)
    bindings.md = dict(types=[owner, base, record], fields=[
        dict(index=0, name='Payload', typeIndex=0), dict(index=1, name='ParentRef', typeIndex=1),
    ])
    bindings.blocks = {0:'', 1:'public object ParentRef; // 0x0'}
    bindings.target_fields = {}
    bindings.table, bindings.type_table, bindings.type_count = 100, 200, 2
    words = {60:200, 100:120, 104:124, 120:12, 124:0, 204:360, 364:0x001c0006,
             200:320, 324:0x00110001, 404:600, 600:0}
    image = SimpleNamespace(word=words.__getitem__, words=lambda at,n:{72:(3,100),80:(3,400)}[at])
    raw = bytearray(512)
    struct.pack_into('<I',raw,8+19*8,240)
    struct.pack_into('<I',raw,240+88+80,0xc00)
    ref = dict(typeKind=28,name='object',byRef=False,pinned=False)
    args = [ref]
    bindings.resolver = SimpleNamespace(image=image, metadata=bindings.md, registration=32, raw_metadata=raw,
                                        registered_type={1:ref, 8:ref}.__getitem__)
    bindings.image = image
    bindings.definition_of = lambda parent: 1 if parent==7 else None
    bindings.accessor_ancestors = lambda ti,actual:[(0,[]),(1,args)]
    bindings.closed_reference = lambda desc: desc['typeKind']==28
    bindings.substitute = lambda desc,arguments:desc
    bindings.value_type_definition = lambda ti:ti==2
    bindings.payload_size = {0:20,2:16}.__getitem__
    bindings.layout_for = lambda ti,owner:{words[120]:dict(ROW,typeDefinitionIndex=2,target='Payload',
                                                           metadataFieldIndex=0,sourceFieldVisibility=1)}
    proof = bindings.copy_member(0,12,16,False,0)
    assert proof['genericBaseLayout'] == dict(typeDefinitionIndex=1,end=12,classArguments=['object'])
    words[120]=8
    assert bindings.copy_member(0,8,16,False,0) is None
    words[120]=12
    args[:] = [dict(typeKind=8,name='int')]
    assert bindings.copy_member(0,12,16,False,0) is None


@pytest.mark.parametrize('keep_result', [False, True])
def test_hidden_result_flows_through_a_native_copy_to_its_consumer(keep_result, tmp_path):
    head, tail = frame(32)
    calls = {
        ('direct', 6, 0): target('Produce', [], ROW, 'Example', 6),
        ('direct', 9, 0): target('Read', [ROW], INT, 'Example', 9),
    }
    bindings = memory_bindings()

    def recover(delta, **options):
        rows = [*head, FP, (0x41, 0), (0x10, 6), FP, (0x41, delta), (0x6b,), FP,
                (0x41, 16), (0x41, 19), (0x11, 4, 0),
                *([] if keep_result else [(0x1a,), *address(16)]),
                (0x41, 0), (0x10, 9), *tail]
        return lower(encode(rows, 1), {}, [dict(INT, name='a'), dict(INT, name='b')], INT,
                     static=True, object_abi=True, calls=calls, call_signatures={4: MEMORY_ABI},
                     frame_transfer_slot=lambda *args: bindings.frame_transfer_slot('caller', *args), **options)

    hints = []
    recover(-16, frame_hints=hints, diagnostic=True)
    result = recover(-16, frame_plan=hints)
    assert 'greaSlot0 = Example.@Produce();' in result['source']
    assert 'greaSlot16 = greaSlot0;' in result['source']
    assert 'Example.@Read(greaSlot16)' in result['source']
    for delta in (16, -4, -24):
        with pytest.raises(ValueError):
            recover(delta, frame_plan=hints)
    run_managed(tmp_path, f'''
struct FrameRow {{ public long First, Last; }}
class Example {{
    static FrameRow Produce() => new FrameRow {{ First = 32, Last = 10 }};
    static int Read(FrameRow row) => (int)(row.First + row.Last);
    static int Run(int a, int b) {{ {result['source']} }}
    static int Main() => Run(0, 0) == 42 ? 0 : 1;
}}''')


def test_native_copy_from_hidden_result_to_a_registered_field(tmp_path):
    head, tail = frame(32)
    bindings = memory_bindings()
    bindings.md = dict(types={ti: dict(flags=8, genericContainerIndex=-1, methodStart=0, methodCount=0)
                              for ti in (4, 9)}, methods=[])
    bindings.blocks = {4: ''}
    bindings.instance_slots = lambda ti: {8: [(4, 12)]} if ti == 4 else {}
    field = dict(ROW, target='Payload', metadataFieldIndex=12, sourceFieldVisibility=6)
    bindings.layout_for = lambda ti, owner: {8: field}
    bindings.value_type_definition = lambda ti: ti == 9
    bindings.payload_size = {4: 16, 9: 16}.__getitem__
    bindings.target_fields = {}
    calls = {('direct', 6, 0): target('Produce', [], ROW, 'Example', 6)}
    holder = dict(identity='18:4', storage='reference', type='Holder', typeDefinitionIndex=4, name='holder')

    def recover(count, at, slot, *, write=True, **options):
        producer = [FP, (0x41, 0), (0x10, 6)] if write else []
        rows = [*head, *producer, (0x20, 0), (0x41, 8), (0x6a,), *address(at), (0x41, count),
                (0x41, slot), (0x11, 4, 0), (0x1a,), *tail]
        return lower(encode(rows, 1), {}, [holder, dict(INT, name='unused')], VOID, static=True, object_abi=True,
                     calls=calls, call_signatures={4: MEMORY_ABI},
                     member_transfer=lambda *args:bindings.whole_member_transfer('caller', *args), **options)

    hints = []
    recover(16, 0, 19, diagnostic=True, frame_hints=hints)
    result = recover(16, 0, 19, frame_plan=hints)
    assert '@holder.@Payload = greaSlot0;' in result['source']
    for count, at, slot, write in ((12,0,19,True),(16,4,19,True),(16,0,20,True),(16,0,19,False)):
        with pytest.raises(ValueError):
            recover(count, at, slot, frame_plan=hints, write=write)
    run_managed(tmp_path, f'''
struct FrameRow {{ public long First, Last; }}
class Holder {{ public FrameRow Payload; }}
class Example {{
    static FrameRow Produce() => new FrameRow {{ First = 32, Last = 10 }};
    static void Run(Holder holder, int unused) {{ {result['source']} }}
    static int Main() {{ var h = new Holder(); Run(h, 0); return h.Payload.First + h.Payload.Last == 42 ? 0 : 1; }}
}}''')


def test_member_copy_recheck_proves_hidden_result_on_every_incoming_path(tmp_path):
    head, tail = frame(32)
    bindings = memory_bindings()
    bindings.copy_member = lambda ti, at, size, write, owner: (
        dict(valueTypeIndex=9, sourceFieldIndex=12, offset=8, target='Payload')
        if (ti, at, size, write) == (4, 8, 16, True) else None)
    bindings.payload_size = {4: 16}.__getitem__
    holder = dict(identity='18:4', storage='reference', type='Holder', typeDefinitionIndex=4, name='holder')
    calls = {('direct', n, 0): target(name, [], ROW, 'Example', n)
             for n, name in ((6, 'First'), (8, 'Second'))}
    signatures = {n: dict(params=[127, 127], results=[]) for n in (6, 8)}
    options = dict(static=True, object_abi=True, calls=calls, call_signatures={4: MEMORY_ABI},
                   frame_transfer_slot=lambda *args: bindings.frame_transfer_slot('caller', *args),
                   member_transfer=lambda *args: bindings.whole_member_transfer('caller', *args))

    def import_body(*, second=True, slot=19):
        produce = [FP, (0x41, 0), (0x10, 8)] if second else []
        loop = [(0x02,), (0x03,), (0x20, 1), (0x45,), (0x0d, 1),
                (0x20, 1), (0x41, 1), (0x6b,), (0x21, 1), (0x0c, 0), (0x0b,), (0x0b,)]
        rows = [*head, (0x20, 1), (0x04,), FP, (0x41, 0), (0x10, 6), (0x05,), *produce, (0x0b,),
                *loop,
                *address(16), FP, (0x41, 16), (0x41, 19), (0x11, 4, 0), (0x1a,),
                (0x20, 0), (0x41, 8), (0x6a,), *address(16), (0x41, 16),
                (0x41, slot), (0x11, 4, 0), (0x1a,), *tail]
        body = encode(rows, 1)
        return lambda kwargs: lower(body, {}, [holder, dict(INT, name='choose')], VOID, **kwargs)

    lift = import_body()
    hints = []
    lift(dict(options, diagnostic=True, frame_hints=hints, function_signature=signatures.get))
    with pytest.raises(ValueError, match='managed frame copy before definite write'):
        lift(dict(options, frame_plan=hints))
    result = recheck_member_copies(lift, options, signatures.get)
    assert 'greaSlot16 = greaSlot0;' in result['source']
    assert '@holder.@Payload = greaSlot16;' in result['source']
    for case in (dict(second=False), dict(slot=20)):
        assert recheck_member_copies(import_body(**case), options, signatures.get) is None
    run_managed(tmp_path, f'''
struct FrameRow {{ public long First, Last; }}
class Holder {{ public FrameRow Payload; }}
class Example {{
    static FrameRow First() => new FrameRow {{ First = 32, Last = 10 }};
    static FrameRow Second() => new FrameRow {{ First = 12, Last = 21 }};
    static void Run(Holder holder, int choose) {{ {result['source']} }}
    static int Main() {{
        var holder = new Holder();
        Run(holder, 1);
        if (holder.Payload.First != 32 || holder.Payload.Last != 10) return 1;
        Run(holder, 0);
        return holder.Payload.First == 12 && holder.Payload.Last == 21 ? 0 : 1;
    }}
}}''')


@pytest.mark.parametrize('member_source', [False, True])
def test_copy_result_keeps_the_written_value_at_its_original_call_site(member_source, tmp_path):
    head, tail = frame(32)
    access = [(0x20, 0), (0x41, 8), (0x6a,)] if member_source else [(0x20, 0)]
    calls = {('direct', 9, 0): target('Use', [ROW], INT, 'Example', 9)}
    source = (dict(identity='18:4', storage='reference', type='Holder', typeDefinitionIndex=4, name='input')
              if member_source else dict(ROW, name='input'))

    def copy(key, dst, ti, src, size):
        origin = (4, 8) if member_source else (9, None)
        if (ti, src) == origin and key == ('direct', 7, 0) and proves_member_copy(COPY_HELPER, dst, src or 0, size):
            proof = dict(target='Payload') if member_source else dict(byValueParameter=True)
            return ROW, dict(source=proof, helper=dict(functionIndex=7), bytes=size)

    opts = dict(static=True, object_abi=True, calls=calls, member_to_frame=copy)

    def recover(count, offset, **options):
        rows = [*head, *address(offset), *access, (0x41, count), (0x10, 7), (0x41, 0), (0x10, 9), *tail]
        return lower(encode(rows, 1), {}, [source, dict(INT, name='unused')], INT, **opts, **options)

    hints = []
    recover(16, 8, diagnostic=True, frame_hints=hints)
    recovered = recover(16, 8, frame_plan=hints)
    copy_site, = [op for op in recovered['stateIR']['operations'] if op['kind'].endswith('-to-frame-copy')]
    assert copy_site['returnsDestination'] and copy_site['offset'] == 8
    assert 'Example.@Use(greaSlot8)' in recovered['source']
    for count, offset in [(12, 8), (16, 20)]:
        with pytest.raises(ValueError):
            recover(count, offset, frame_plan=hints)
    arg = 'Holder' if member_source else 'FrameRow'
    value = 'new Holder { Payload = row }' if member_source else 'row'
    run_managed(tmp_path, f'''
struct FrameRow {{ public int Count; public object Tag; }}
class Holder {{ public FrameRow Payload; }}
class Example {{
    static int Use(FrameRow r) => r.Tag == null ? 0 : r.Count;
    static int Read({arg} input, int unused) {{ {recovered['source']} }}
    static int Main() {{
        var row = new FrameRow {{ Count = 37, Tag = new object() }};
        return Read({value}, 0) == 37 ? 0 : 1;
    }}
}}''')


def test_readonly_call_checks_raw_direction_and_the_bound_declaration():
    bindings = CallBindings()
    method = dict(index=0, declaringType=0, parameterCount=1)
    bindings.md = dict(types=[dict(methodStart=0)])
    bindings.ordinal = {(0, 0): ('static void Inspect(in int item)', 21)}
    bindings.type_count, bindings.type_table = 1, 4
    bindings.primitives = {8: 'int'}
    bits = {4: 100, 100: 0, 104: (1 << 29) | (8 << 16) | 1}
    bindings.image = SimpleNamespace(word=bits.__getitem__)
    assert bindings.readonly_call_parameter(method, 21, 0, 0, 0)['byRef'] == 'in'
    assert bindings.readonly_call_parameter(method, 22, 0, 0, 0) is None
    bits[104] |= 2
    with pytest.raises(ValueError, match='By-ref state values'):
        bindings.readonly_call_parameter(method, 21, 0, 0, 0)
    bits[104] &= ~2
    bindings.ordinal[0, 0] = ('static void Inspect(ref int item)', 21)
    assert bindings.readonly_call_parameter(method, 21, 0, 0, 0) is None
    bindings.ordinal[0, 0] = ('static void Inspect(in long item)', 21)
    with pytest.raises(ValueError, match='signature spelling disagrees'):
        bindings.readonly_call_parameter(method, 21, 0, 0, 0)


def test_readonly_reference_passes_the_original_location_and_requires_assignment(tmp_path):
    def recover(formal, parameter, rows='00 2000 4100 1009 0b'):
        calls = {('direct', 9, 0): target('Inspect', [dict(INT, byRef=formal)], INT, 'Reader', 9)}
        return lower(bytes.fromhex(rows), {}, [parameter], INT, static=True, object_abi=True, calls=calls)

    parameter = dict(INT, name='value', byRef='in')
    source = recover('in', parameter)['source']
    assert 'Reader.@Inspect(in @value)' in source
    for mode, actual, rows in (
        ('ref', parameter, '00 2000 4100 1009 0b'),
        ('in', dict(parameter, byRef='out'), '00 2000 4100 1009 0b'),
        ('in', parameter, '00 2000 4104 6a 4100 1009 0b'),
        ('in', parameter, '01 01 7f 230041106b22012400 200141001009 200141106a24000b'),
    ):
        with pytest.raises(ValueError):
            recover(mode, actual, rows)
    run_managed(tmp_path, f'''
class Reader {{
    static int Inspect(in int value) => value + 1;
    static int Read(in int value) {{ {source} }}
    static int Main() {{ int value = 41; return Read(in value) == 42 ? 0 : 1; }}
}}''')


def test_wrapped_native_clear_requires_the_entire_registered_field(tmp_path):
    bindings = CallBindings()
    bindings.FIELD_RANGE_BYTES = 128
    wrapper = bytes.fromhex('0020004100200110071a0b')
    bindings.modules = {'main': {
        7: dict(functionIndex=7, offset=0, bytes=len(ZERO_HELPER), typeSignature=MEMORY_ABI, sha256='fill'),
        8: dict(functionIndex=8, offset=len(ZERO_HELPER), bytes=len(wrapper), sha256='wrapper',
                typeSignature=dict(params=[127,127], results=[])),
    }}
    bindings.module_bytes = {'main': ZERO_HELPER + wrapper}
    bindings.md = dict(types=[dict(genericContainerIndex=-1)], fields=[dict(typeIndex=0)])
    bindings.target_fields = {}
    bindings.type_table = 4
    bindings.image = SimpleNamespace(word={4: 100, 104: 0}.__getitem__)
    bindings.value_type_definition = lambda ti: ti == 9
    sizes = {0: 20, 9: 16}
    bindings.payload_size = sizes.__getitem__
    bindings.instance_slots = lambda ti: {8: [(0, 0)], 24: [(0, 1)]}
    member = dict(ROW, target='Payload', declaringTypeIndex=0, metadataFieldIndex=0, offset=8)
    bindings.layout_for = lambda ti, owner: {8: member}
    bindings.copy_member = lambda ti, at, size, write, lexical: member if (ti,at,size,write,lexical)==(0,8,16,True,0) else None

    def recover(fields, code):
        return lower(bytes.fromhex(code), fields, [], VOID, object_abi=True, owner_index=0, owner_type='Holder',
                     frame_zero=lambda key, at, width: bindings.frame_zero('main', key, at, width),
                     zero_field_range=lambda *args, **kw: bindings.zero_field_range('main', *args, **kw))

    body = '00 200041086a 4110 1008 0b'
    recovered = recover({8: member}, body)
    assert 'this.@Payload = default;' in recovered['source']
    bindings.instance_slots = lambda ti: {8: [(0, 0)]}
    member['sourceFieldIndex'] = 0
    assert 'this.@Payload = default;' in recover({8:member},body)['source']
    bindings.instance_slots = lambda ti: {8: [(0, 0)], 24: [(0, 1)]}
    with pytest.raises(ValueError):
        recover({8: member}, body.replace('4110', '410c'))
    with pytest.raises(ValueError):
        recover({8: dict(member, sourceFieldReadonly=True)}, body)
    sizes[9] = 20
    with pytest.raises(ValueError):
        recover({8: member}, body)
    run_managed(tmp_path, f'''
struct FrameRow {{ public long A, B; }}
class Holder {{
    public FrameRow Payload = new FrameRow {{ A = 4, B = 5 }};
    public int Neighbor = 3;
    void Clear() {{ {recovered['source']} }}
    static int Main() {{
        var h = new Holder(); h.Clear();
        return h.Payload.A == 0 && h.Payload.B == 0 && h.Neighbor == 3 ? 0 : 1;
    }}
}}''')


def test_complete_field_lanes_in_reverse_order_reject_partial_or_interrupted_copies():
    def lane(at, dst):
        return [(0x20,0), FP, (0x29,3,at), (0x37,3,dst)]

    code = lane(48,24) + lane(40,16) + lane(32,8)
    assert whole_field_i64_lanes(code,2,32,24) == (8,9)
    assert whole_field_i64_lanes(code[:-4],2,32,24) is None
    assert whole_field_i64_lanes(code[:4]+[(0x10,7)]+code[4:],2,32,24) is None
    assert whole_field_i64_lanes(code[:8]+lane(32,16),2,32,24) is None
    assert whole_field_i64_lanes(code[:8]+lane(40,16),2,32,24) is None


def test_opaque_i64_arguments_and_results_preserve_whole_fields(tmp_path):
    long = dict(storage='long', sourceFieldVisibility=1, metadataFieldIndex=0)
    assert opaque_i64_payload({0:long},1,8,8) == 0
    for fields, count, size, flags in (
        ({0:long},2,8,8), ({0:long},1,16,8), ({0:long},1,8,16), ({4:long},1,8,8),
        ({0:dict(long,storage='reference')},1,8,8), ({0:dict(long,sourceFieldVisibility=6)},1,8,8),
    ):
        assert opaque_i64_payload(fields,count,size,flags) is None
    value = dict(identity='17:9', storage='struct', type='Number', typeDefinitionIndex=9, opaqueI64=0)
    scalar = dict(value,storage='managed-i64')
    fields = {8:dict(value,target='Before',metadataFieldIndex=1),16:dict(value,target='After',metadataFieldIndex=2)}
    calls = {('direct',7,0):target('Bump',[scalar],scalar,'Holder',7)}

    def recover(code, fields=fields):
        return lower(bytes.fromhex(code), fields, [], VOID, object_abi=True, owner_index=4, owner_type='Holder',
                     calls=calls, value_descriptor=lambda ti: value if ti==9 else None)

    body = '00 2000 2000 290308 4100 1007 370310 0b'
    result = recover(body)
    assert {o['kind'] for o in result['stateIR']['operations']} >= {'whole-scalar-field-read','whole-scalar-field-write'}
    for rejected in (body.replace('290308','29030c'),body.replace('2000 290308','4201'),
                     body.replace('370310','3e0210')):
        with pytest.raises(ValueError):
            recover(rejected)
    with pytest.raises(ValueError):
        recover(body,fields | {16:dict(fields[16],identity='17:10')})
    run_managed(tmp_path, f'''
struct Number {{
    long bits;
    public Number(long value) {{ bits = value; }}
    public long Get() => bits;
}}
class Holder {{
    Number Before = new Number(long.MaxValue);
    Number After;
    static Number Bump(Number value) => new Number(unchecked(value.Get()+1));
    void Run() {{ {result['source']} }}
    static int Main() {{ var h = new Holder(); h.Run(); return h.After.Get()==long.MinValue ? 0 : 1; }}
}}''')


def test_scalar_store_to_opaque_i64_field_requires_a_whole_value_and_exact_bits(tmp_path):
    value = dict(identity='17:9', storage='struct', type='Number', typeDefinitionIndex=9, opaqueI64=12)
    member = dict(value, target='NumberValue', metadataFieldIndex=1, declaringTypeIndex=4)
    conversion = dict(method=20, storage='long', metadataFieldIndex=12)
    desc = dict(value, scalarPayloadConversions={'fromBits': conversion})

    def recover(code, *, field=member, descriptor=desc, source_method=10):
        return lower(bytes.fromhex(code), {8:field}, [], VOID, object_abi=True, owner_index=4,
                     owner_type='Holder', value_descriptor=lambda ti: descriptor if ti==9 else None,
                     source_method=source_method)

    zero = recover('00 2000 4200 370308 0b', descriptor=value)
    assert 'this.@NumberValue = default(Number);' in zero['source']
    store = '00 2000 427f 370308 0b'
    result = recover(store)
    assert {o['kind'] for o in result['stateIR']['operations']} >= {
        'whole-scalar-field-write', 'managed-scalar-conversion'}
    for code, options in (
            (store, {'descriptor':value}), (store, {'source_method':20}),
            (store, {'field':dict(member, sourceFieldReadonly=True)}),
            (store, {'field':dict(member, targetApiAdapter={'name':'Other'})}),
            (store.replace('370308','37030c'), {}),
            (store.replace('370308','3e0208'), {})):
        with pytest.raises(ValueError):
            recover(code, **options)
    run_managed(tmp_path, f'''
struct Number {{
    long bits;
    public long Read() => bits;
    public static implicit operator Number(long value) => new Number {{ bits = value }};
}}
class Holder {{
    Number NumberValue;
    void Store() {{ {result['source']} }}
    void Clear() {{ {zero['source']} }}
    static int Main() {{
        var h = new Holder();
        h.Store();
        if (h.NumberValue.Read() != -1) return 1;
        h.Clear();
        return h.NumberValue.Read() == 0 ? 0 : 1;
    }}
}}''')


def test_restores_the_original_opaque_identity_conversion_bodies(tmp_path):
    bits = dict(identity='long', storage='long', type='long')
    number = dict(identity='17:9', storage='struct', type='Number', typeDefinitionIndex=9, opaqueI64=12)
    field = dict(bits, target='Bits', declaringTypeIndex=9, offset=0, metadataFieldIndex=12)
    methods = MethodSteps()
    methods.layout_for = lambda *args, **kwargs: {0:field}
    methods.adapted_methods = set()
    abi = dict(params=[126,127], results=[126])

    def method(parameter, result, *, source=b'\x00\x20\x00\x0f\x0b', signature=abi, **flags):
        return SimpleNamespace(m=dict(name='op_Implicit', flags=0x816, genericContainerIndex=-1, index=20) | flags,
                               owner=9, parameters=[dict(parameter,name='greaScalarValue')], ret=result,
                               source=source, body=dict(typeSignature=signature))

    from_bits = method(bits, number)
    to_bits = method(number, bits)
    assert methods.lift_scalar_conversion(from_bits) and from_bits.ret['storage'] == 'managed-i64'
    assert methods.lift_scalar_conversion(to_bits) and to_bits.parameters[0]['storage'] == 'managed-i64'
    for invalid in (method(bits, number, signature=dict(params=[127,127], results=[127])),
                    method(bits, number, source=b'\x00\x20\x00\x42\x01\x7c\x0b'),
                    method(bits, dict(number, opaqueI64=13)),
                    method(bits, number, name='GetNumber')):
        assert not methods.lift_scalar_conversion(invalid)
    field['sourceFieldReadonly'] = True
    assert not methods.lift_scalar_conversion(method(bits, number))
    run_managed(tmp_path, f'''
struct Number {{
    long Bits;
    public static implicit operator Number(long greaScalarValue) {{ {from_bits.lifted['source']} }}
    public static explicit operator long(Number greaScalarValue) {{ {to_bits.lifted['source']} }}
    static int Main() => (long)(Number)long.MinValue == long.MinValue ? 0 : 1;
}}''')


def test_scalar_identity_conversions_use_the_exact_registered_payload_type(tmp_path):
    code = b'\x00\x20\x00\x0f\x0b'
    abi = dict(params=[126,127], results=[126])
    assert i64_identity_conversion(code,abi)
    assert not i64_identity_conversion(code.replace(b'\x20\x00',b'\x20\x01'),abi)
    assert not i64_identity_conversion(code,dict(abi,results=[127]))
    assert not i64_identity_conversion(b'\x00\x20\x00\x42\x01\x7c\x0b',abi)
    value = dict(identity='17:0', storage='struct', type='Number', typeDefinitionIndex=0, opaqueI64=12)
    wide = dict(identity='long',storage='long',type='long')
    bindings = CallBindings()
    bindings.layout_for = lambda *args,**kwargs:{0:dict(wide,metadataFieldIndex=12)}
    bindings.blocks = {0:'// RVA: 0x1\n// RVA: 0x2\n'}
    bindings.md = dict(types=[dict(methodStart=0,methodCount=2)], methods=[
        dict(index=0, name='op_Implicit', flags=0x816, genericContainerIndex=-1, parameterCount=1,
             parameterStart=0, returnTypeIndex=0),
        dict(index=1, name='op_Explicit', flags=0x816, genericContainerIndex=-1, parameterCount=1,
             parameterStart=1, returnTypeIndex=1),
    ])
    bindings.raw = struct.pack('<III' 'III',0,0,1,0,0,0)
    bindings.pstart, bindings.psize = 0, 24
    bindings.adapted_methods = set()
    bindings.descriptor = lambda i,*args,**options:[value,wide][i]
    bindings.functions = {slot:(dict(offset=0,bytes=len(code),typeSignature=abi,functionIndex=slot,sha256='body'),code,'code')
                          for slot in (1,2)}
    conversions = bindings.scalar_payload_conversions(0,12)
    assert {kind:proof['method'] for kind,proof in conversions.items()} == {'fromBits':0,'toBits':1}
    scalar = dict(value,storage='managed-i64')
    call = target('Same',[scalar],scalar,'Example',7)
    body = bytes.fromhex('00 42 7f 41 00 10 07 42 02 7c 0b')
    opts = dict(static=True,object_abi=True,calls={('direct',7,0):call})
    result = lower(body,{},[],wide,value_descriptor=lambda _:dict(value,scalarPayloadConversions=conversions),**opts)
    for method in (0,1):
        with pytest.raises(ValueError):
            lower(body,{},[],wide,source_method=method,
                  value_descriptor=lambda _:dict(value,scalarPayloadConversions=conversions),**opts)
    run_managed(tmp_path,f'''
struct Number {{
    long bits;
    public static implicit operator Number(long value) => new Number {{ bits=value }};
    public static explicit operator long(Number value) => value.bits;
}}
class Example {{
    static Number Same(Number n) => n;
    static long Run() {{ {result['source']} }}
    static int Main() => Run()==1 ? 0 : 1;
}}''')


def test_select_retains_managed_i64_identity_only_with_a_proved_bit_conversion(tmp_path):
    value = dict(identity='17:9', storage='struct', type='Number', typeDefinitionIndex=9, opaqueI64=12)
    scalar = dict(value, storage='managed-i64')
    conversion = dict(method=17, storage='long', metadataFieldIndex=12)
    call = target('Make', [], scalar, 'Example', 7)
    options = dict(static=True, object_abi=True, calls={('direct', 7, 0): call})
    first, second = '4100 1007', '2001'

    def recover(proof, left=first, right=second, **kwargs):
        code = bytes.fromhex(f'00 {left} {right} 2000 1b 0b')
        params = [dict(INT, name='flag'), dict(identity='long', storage='long', type='long', name='bits')]
        return lower(code, {}, params, scalar, **options, **kwargs,
                     value_descriptor=lambda _: dict(value, scalarPayloadConversions={'fromBits': proof}))

    selected = recover(conversion)
    inverted = recover(conversion, second, first)
    assert 17 in selected['dependenciesNotClaimedRestored']
    for proof, method in ((dict(conversion, metadataFieldIndex=13), 0), (conversion, 17)):
        with pytest.raises(ValueError, match='value/target identities differ'):
            recover(proof, source_method=method)
    run_managed(tmp_path, f'''
struct Number {{
    long bits;
    public static implicit operator Number(long value) => new Number {{ bits = value }};
    public long Get() => bits;
}}
class Example {{
    static Number Make() => 305L;
    static Number Select(int flag, long bits) {{ {selected['source']} }}
    static Number Invert(int flag, long bits) {{ {inverted['source']} }}
    static int Main() => Select(1, -8).Get() == 305 && Select(0, -8).Get() == -8
        && Invert(1, long.MinValue).Get() == long.MinValue && Invert(0, 9).Get() == 305 ? 0 : 1;
}}''')


def test_unadjusted_static_storage_receiver_must_be_the_exact_writable_value_field(tmp_path):
    value = dict(identity='17:9', storage='struct', type='Counter', typeDefinitionIndex=9)
    field = dict(value, target='Stored', offset=0, declaringTypeIndex=4, metadataFieldIndex=20,
                 sourceFieldVisibility=6)
    call = dict(target('Increment', [], INT, 'Counter', 7), static=False,
                receiverTypeIndex=9, receiverIdentity=value['identity'])
    body = bytes.fromhex('00 4120 280200 28025c 4100 1007 0b')

    def recover(fields):
        return lower(body, {}, [], INT, static=True, object_abi=True, owner_index=5,
                     calls={('direct', 7, 0): call},
                     resolve_usage=lambda _: dict(kind='type-info', type=dict(typeDefinitionIndex=4)),
                     static_fields=lambda _: dict(type='Storage', fields=fields),
                     value_descriptor=lambda ti: value if ti == 9 else None)

    result = recover({0: field})
    assert 'Storage.@Stored.@Increment()' in result['source']
    for rejected in ({8: dict(field, offset=8)}, {0: dict(field, typeDefinitionIndex=10)},
                     {0: dict(field, declaringTypeIndex=5)}, {0: dict(field, sourceFieldReadonly=True)},
                     {0: dict(field, accessViaSourceGetter='Read')}, {0: dict(field, sourceFieldVisibility=1)}):
        with pytest.raises(ValueError):
            recover(rejected)
    run_managed(tmp_path, f'''
struct Counter {{
    int count;
    public int Increment() => ++count;
}}
static class Storage {{ public static Counter Stored; }}
class Probe {{
    static int Run() {{ {result['source']} }}
    static int Main() => Run() == 1 && Run() == 2 ? 0 : 1;
}}''')
