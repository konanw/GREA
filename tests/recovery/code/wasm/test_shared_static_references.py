import struct
from types import SimpleNamespace

import pytest

from grea.recovery.code.wasm import wasm_rgctx_statics
from grea.recovery.code.wasm.wasm_state_ir import lower
from grea.recovery.code.wasm.wasm_static_accessors import direct_static_reference_write, direct_static_write


def test_private_static_setter_requires_an_unmodified_argument_and_exact_owner():
    base = bytes.fromhex('410728020028025c')
    store = bytes.fromhex('2000360204')
    def prove(ops, owner=12):
        return direct_static_reference_write(b'\0' + ops + b'\x0b', owner,
            lambda _: dict(kind='type-info',type=dict(typeDefinitionIndex=12)), None)
    assert prove(base + store)['offset'] == 4
    assert prove(base + store + base + b'\x1a')['offset'] == 4
    for wrong in (base + store + base + store, base + b'\x20\x01' + store[2:], base + store + b'\x10\x00'):
        with pytest.raises(ValueError):
            prove(wrong)
    with pytest.raises(ValueError, match='owner differs'):
        prove(base + store, 13)

    # Keep the original overload when a caller supplies a more specific object at runtime.
    parameter = dict(identity='18:4', storage='reference', type='Example.Service', typeDefinitionIndex=4, name='value')
    field = dict(parameter, target='hidden', declaringTypeIndex=12, sourceFieldVisibility=1)
    options = dict(static=True, owner_index=13, object_abi=True,
                   static_fields={12: dict(type='Example.Owner', fields={4: field})},
                   resolve_usage=lambda _: dict(kind='type-info', type=dict(typeDefinitionIndex=12)))
    caller = b'\0' + base + store + b'\x0b'
    for member, method, expected in [('Install', True, 'Example.Owner.@Install(((Example.Service)@value));'),
                                     ('Current', False, 'Example.Owner.@Current = @value;')]:
        field['staticSetter'] = dict(member=member, overloaded=method, method=method, metadataMethodIndex=22)
        result = lower(caller, {}, [parameter], dict(identity='void', storage='void', type='void'), **options)
        assert result['source'] == expected
        assert result['dependenciesNotClaimedRestored'] == [22]


def test_static_setter_may_run_its_reviewed_class_initializer_and_store_a_scalar():
    owner = lambda _: dict(kind='type-info', type=dict(typeDefinitionIndex=12))
    base = bytes.fromhex('410728020028025c')
    direct, indirect = bytes.fromhex('41072802001009'), bytes.fromhex('410728020041141100 00'.replace(' ', ''))
    reviewed = {('direct', 9, 0): dict(allowedTypes={12}, sourceHelper=dict(functionIndex=9)),
                ('indirect', 20, 0): dict(allowedTypes={12}, sourceHelper=dict(functionIndex=30))}
    prove = lambda ops, initializers=reviewed, ti=12: direct_static_write(b'\0' + ops + b'\x0b', ti, owner, None, initializers)
    flag = prove(direct + base + bytes.fromhex('20003a0009'))
    assert (flag['offset'], flag['store'], flag['classInitialization']) == (9, [0x3A, 0], [dict(functionIndex=9)])
    text = prove(indirect + base + bytes.fromhex('2000360214') + base + b'\x1a')
    assert (text['offset'], text['store'], text['classInitialization']) == (20, [0x36, 2], [dict(functionIndex=30)])
    assert prove(base + bytes.fromhex('2000370308'))['store'] == [0x37, 3] and not prove(base + bytes.fromhex('2000360204'))['classInitialization']
    for ops, initializers in ((direct + base + bytes.fromhex('20003a0009'), {}),                      # helper not reviewed
                              (direct + base + bytes.fromhex('20003a0009'), {('direct', 9, 0): dict(allowedTypes={13}, sourceHelper={})}),
                              (direct + direct + base + bytes.fromhex('20003a0009'), reviewed),       # initialized twice
                              (base + bytes.fromhex('20003a0109'), reviewed),                          # over-aligned byte store
                              (base + bytes.fromhex('4101') + bytes.fromhex('3a0009'), reviewed),      # stores a constant, not the argument
                              (direct + base + bytes.fromhex('20003a0009') + direct, reviewed)):       # effect after the store
        with pytest.raises(ValueError):
            prove(ops, initializers)
    # The reference-only form used for classes without a static constructor is unchanged.
    with pytest.raises(ValueError):
        direct_static_reference_write(b'\0' + direct + base + bytes.fromhex('2000360204') + b'\x0b', 12, owner, None)
    with pytest.raises(ValueError):
        direct_static_reference_write(b'\0' + base + bytes.fromhex('20003a0009') + b'\x0b', 12, owner, None)


def test_shared_store_binds_both_helpers_and_rejects_extra_writes():
    address = bytes.fromhex('200128021010072802604102100828025c')
    store = bytes.fromhex('2000360204')
    lookup = bytes.fromhex('00200020014102746a28020010070f0b')
    review = dict(kind='class-metadata-init')
    def prove(ops, helper=lookup, verified=True):
        return wasm_rgctx_statics.reference_assignment(b'\0'+ops+b'\x0b',
            lambda fn: (helper, dict(functionIndex=fn)), lambda fn: review if verified and fn == 7 else None)
    slot, offset, proof = prove(address+store+address+b'\x1a')
    assert (slot, offset, proof['classLookup']['functionIndex']) == (2, 4, 8)
    with pytest.raises(ValueError,match='reviewed binding'):
        prove(address+store,verified=False)
    for helper in (lookup.replace(b'\x10\x07',b'\x10\x06'), lookup.replace(b'\x41\x02', b'\x41\x03')):
        with pytest.raises(ValueError,match='different indexing'):
            prove(address+store, helper)
    with pytest.raises(ValueError):
        prove(address+store+address+store)


def test_rgctx_owner_type_token_slot_kind_and_type_identity(monkeypatch):
    raw = bytearray(400)
    struct.pack_into('<II',raw,8+2*8,320,10)
    raw[320:330] = b'Codec.dll\0'
    struct.pack_into('<II',raw,8+20*8,260,40)
    monkeypatch.setattr(wasm_rgctx_statics,'images',lambda raw,count: [('Codec',range(3),0,0)])
    memory = bytearray(2048)
    def write(start,*values):
        struct.pack_into('<'+'I'*len(values),memory,start,*values)
    image = SimpleNamespace(word=lambda at: struct.unpack_from('<I',memory,at)[0],
                            words=lambda at,n: list(struct.unpack_from('<'+'I'*n,memory,at)))
    write(128+52,1,440)
    write(440,600)
    write(600,800)
    memory[800:810] = b'Codec.dll\0'
    write(632,1,900,1,1000)
    write(900,0x02000003,0,1)
    write(1000,2,1100)
    write(1100,77)
    md = dict(types=[{}, {},dict(token='0x02000003')], methods=[dict(token='0x06000003',declaringType=2)])
    def read(index=0, owner=2, kind='declaring-class', method=None):
        def registered(ti):
            assert ti == 77
            return dict(definition=dict(typeDefinitionIndex=owner))
        resolver=SimpleNamespace(registered_type=registered,spec_count=80)
        return wasm_rgctx_statics.owner_context_reader(image,raw,md,128,resolver)(2,index,kind,method=method)
    assert read()[1]['registeredTypeIndex'] == 77
    with pytest.raises(ValueError,match='outside TypeDef'):
        read(1)
    with pytest.raises(ValueError,match='another type'):
        read(owner=1)
    write(1000,3,1100)
    with pytest.raises(ValueError,match='not a class'):
        read()
    assert read(kind='method')[1]['methodSpecIndex'] == 77
    write(1100,80)
    with pytest.raises(ValueError,match='outside table'):
        read(kind='method')
    write(1100,77)
    write(1000,1,1100)
    assert read(kind='type')[1]['registeredTypeIndex'] == 77
    with pytest.raises(ValueError,match='kind differs'):
        read(kind='method')
    write(900,0x06000003,0,1)
    with pytest.raises(ValueError,match='outside TypeDef'):
        read()

    assert read(kind='type',method=0)[1] == dict(moduleAddress=600,methodToken='0x06000003',contextIndex=0,registeredTypeIndex=77)
    with pytest.raises(ValueError,match='outside MethodDef'):
        read(index=1,kind='type',method=0)
    with pytest.raises(ValueError,match='owner or slot use'):
        read(method=0)
    md['methods'][0]['declaringType'] = 1
    with pytest.raises(ValueError,match='owner or slot use'):
        read(kind='type',method=0)


def test_interface_consumption_requires_all_reaching_reference_definitions():
    def ref(name):
        return dict(name=name,storage='reference',identity=name,type=name)
    condition=dict(name='choose',storage='bool',type='bool',identity='bool')
    # A single Wasm local holds either implementation, then supplies the interface result.
    body=bytes.fromhex('01017f200004402001210405200221040b20040b')
    def run(second):
        return lower(body,{},[condition,ref('First'),ref(second)],ref('IService'),object_abi=True,
            static=True,force_definition_webs=True,common_reference=lambda *args: ref('object'),
            reference_assignable=lambda a,t: t['type']=='IService' and a['type'] in ('First','Second'))
    lifted=run('Second')
    proof=next(r for r in lifted['stateIR']['operations'] if r['kind']=='reaching-reference-conversion')
    assert set(proof['fromTypes'])=={'First','Second'} and proof['toType']=='IService'
    with pytest.raises(ValueError,match='identities differ'):
        run('Unrelated')
