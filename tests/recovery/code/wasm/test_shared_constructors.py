import struct
from types import SimpleNamespace

import pytest

from grea.recovery.code.wasm import wasm_class_instantiations as domain
from grea.recovery.code.wasm.owner_candidates import render_owner
from grea.recovery.code.wasm.state_fragment_events import EventMethods
from grea.recovery.code.wasm.wasm_generic_sharing import argument_proofs
from grea.recovery.code.wasm.wasm_shared_constructors import ABI, base_tail, bound_specializations, template_layout


def test_base_dispatch_consumes_own_hidden_parameter_and_the_same_context_entry():
    entry = [(0x20,1),(0x28,2,16),(0x28,2,96),(0x28,2,12)]
    prefix = [(0x41,5),(0x1a,)]
    direct = [(0x20,0),*entry,*entry,(0x28,2,4),(0x11,7,0)]
    types = {7:ABI}
    assert base_tail(prefix+direct,types)==(prefix,3)
    assert base_tail(prefix+direct[:-1]+[(0x24,3),(0x23,3),direct[-1]],types)==(prefix,3)
    assert base_tail(direct[:8]+[(0x28,2,8)]+direct[9:],types) is None
    assert base_tail(direct[:-1]+[(0x24,3),(0x23,1),direct[-1]],types) is None
    assert base_tail(direct,{7:dict(params=[127],results=[])}) is None
    assert base_tail(direct[:-1]+[(0x11,7,1)],types) is None


@pytest.mark.parametrize('damage', [None, 'component-offset', 'boxed-size', 'packing', 'byref', 'template-offset'])
def test_template_places_registered_primitive_record_at_its_alignment(damage):
    raw = bytearray(512)
    struct.pack_into('<I', raw, 8+19*8, 256)
    struct.pack_into('<I', raw, 256+80, 0xc00)
    struct.pack_into('<I', raw, 256+88+80, 0xc01 if damage != 'packing' else 0xcc1)
    owner = dict(index=0, flags=0, genericContainerIndex=0, fieldStart=0, fieldCount=3, parentTypeIndex=0)
    record = dict(index=1, flags=8, genericContainerIndex=-1, fieldStart=3, fieldCount=3, parentTypeIndex=1)
    fields = [dict(index=n, name=name, typeIndex=kind) for n, (name, kind) in enumerate(
        [('prefix', 2), ('record', 3), ('suffix', 2), ('x', 4), ('y', 4), ('z', 4)])]
    types = {0: dict(typeKind=28, name='object'), 1: dict(typeKind=18, name='System.ValueType'),
             2: dict(typeKind=8), 3: dict(typeKind=17, typeDefinitionIndex=1),
             4: dict(typeKind=12, byRef=damage == 'byref')}
    words = {124:5, 128:200, 140:2, 144:300, 148:2, 152:320,
             208:400, 212:420, 216:440, 404:0, 424:0, 444:0,
             300:500, 304:520, 320:540, 324:560, 540:0, 560:16 if damage == 'boxed-size' else 20,
             500:0, 504:0, 508:24 if damage == 'template-offset' else 0,
             520:8, 524:16 if damage == 'component-offset' else 12, 528:16}
    image = SimpleNamespace(word=words.__getitem__, words=lambda at, n: [words[at+4*i] for i in range(n)])
    resolver = SimpleNamespace(image=image, raw_metadata=raw, registration=100,
                               metadata=dict(types=[owner, record], fields=fields), registered_type=types.__getitem__)
    blocks = {0:'public int prefix; // 0x0\npublic Record record; // 0x0\npublic int suffix; // 0x0'}
    if damage:
        with pytest.raises(ValueError, match='field size or template offset'):
            template_layout(resolver, blocks, owner, specialize=lambda _, td: td)
    else:
        got = template_layout(resolver, blocks, owner, specialize=lambda _, td: td)
        assert [(f['offset'], f['width']) for f in got] == [(8, 4), (12, 12), (24, 4)]


@pytest.mark.parametrize('damage', [None, 'different-type', 'different-abi', 'different-body', 'missing-slot',
                                   'value-type', 'side-effect', 'unrelated-definition'])
def test_dropped_constructor_follows_compatible_active_reference_registration(damage):
    events = EventMethods()
    obj = dict(typeKind=28, name='object')
    text = dict(typeKind=14, name='string')
    argument = dict(typeKind=8, name='int') if damage == 'value-type' else text
    events.md = dict(methods=[dict(declaringType=0, name='.ctor', flags=6, parameterCount=0, genericContainerIndex=-1)])
    events.method_accessible = lambda *_: True
    events.closed_class_arguments = lambda _, args: args
    events.closed_reference = lambda arg: arg in (obj,text)
    events.method_spec = lambda spec: (int(spec == 1 and damage == 'unrelated-definition'),
                                       [argument if spec == 1 else obj], [])
    events.shares = lambda left, right: left == right or left == [obj] and right == [text]
    events.index_class_instantiations = lambda: None
    events.image = SimpleNamespace(initialization_evidence=None)
    native = bytes.fromhex('00 20 00 41 01 36 02 08 0b') if damage == 'side-effect' else bytes.fromhex('00 0b')
    body = dict(offset=0, bytes=len(native), functionIndex=7, sha256='body',
                typeSignature=dict(params=[127],results=[]) if damage == 'different-abi' else ABI)
    active = dict(body, functionIndex=8) if damage == 'different-body' else body
    events.spec_entries = {0:[(2,3,'s',7)]}
    events.generic_slots = {} if damage == 'missing-slot' else {2:3}
    events.functions = {3:(active,native,'s')}
    events.modules = {'s':{7:body, active['functionIndex']:active}}
    events.module_bytes = {'s':native}
    events.module_types = events.imports = events.binding_imports = {'s':{}}
    events.noop_cache = {}
    usage = dict(kind='generic-method', name='.ctor', methodArguments=[], metadataMethodIndex=0, methodSpecIndex=1)
    result = events.dropped_generic_constructor(1, 0, [obj if damage == 'different-type' else argument], usage)
    if damage:
        assert result is None
    else:
        assert result['evidence']['methodSpecIndex'] == 1
        assert result['evidence']['implementationMethodSpecIndex'] == 2
        assert result['evidence']['functionIndex'] == 7


def test_forwarded_parameters_retain_correlated_original_instantiations(monkeypatch):
    def var(n):
        return dict(typeKind=19,number=n,genericContainerIndex=0,genericParameterIndex=n,name=('K','V')[n])
    integer = dict(typeKind=8,name='int')
    wide = dict(typeKind=11,name='ulong')
    text = dict(typeKind=14,name='string')
    item = dict(typeKind=18,name='Item',typeDefinitionIndex=2)
    obj = dict(typeKind=28,name='object')
    args = {1:[integer,text],2:[wide,item],3:[var(0),var(1)]}
    owner = dict(index=0,token='class0',genericContainerIndex=0)
    resolve = SimpleNamespace(raw_metadata=b'',metadata={'types':[owner]},instance=lambda at,seen:args[at])
    ref = lambda t:t['typeKind'] in (14,18,28)
    inst = domain.ClassInstantiations(resolve,ref)
    inst.contexts={0:{1,2,3}}
    monkeypatch.setattr(domain,'type_parameters',lambda raw,t:[dict(name='K'),dict(name='V')])
    assert inst.closed_variants([var(0),var(1)])==[args[1],args[2]]
    assert inst.reference_proof(var(0)) is None
    assert inst.reference_proof(var(1))['referenceContexts']==2
    sites = {4:[integer,obj],5:[wide,obj],6:[var(0),var(1)]}
    read = lambda n:(10,sites[n],[])
    share = lambda l,r:argument_proofs(l,r,ref,lambda t:None)
    assert bound_specializations([4,5,6],{4,5},read,share,inst.closed_variants)[-1]==dict(
        methodSpecIndex=6,implementationMethodSpecs=[4,5])
    with pytest.raises(ValueError,match='compatible implementation'):
        bound_specializations([4,6],{4},read,share,inst.closed_variants)
    args[1]=[integer,integer]
    another=domain.ClassInstantiations(resolve,ref)
    another.contexts=inst.contexts
    assert another.reference_proof(var(1)) is None


def test_guarded_field_initializer_runs_before_base_and_cannot_shadow_original_members():
    original = 'private readonly System.Type kind; // 0x0'
    proof = dict(name='kind',metadataFieldIndex=7,typeInitialization='System.Type',resultType='System.Type',
                 expression='typeof(ulong)')
    member = dict(metadataMethodIndex=8,signature='public void .ctor() { }')
    options=dict(field_initializers={'kind':proof},constructor_initializers={8:' : base()'})
    code,missing = render_owner('public class Child : Parent','Example',original,[member],{8:''},**options)
    assert not missing and 'private readonly System.Type kind = GreaInitializeField7();' in code
    assert code.index('RunClassConstructor(typeof(global::System.Type).TypeHandle);')<code.index('return typeof(ulong);')
    assert 'public Child() : base()' in code
    with pytest.raises(ValueError,match='guarded field initializer'):
        render_owner('public class Child : Parent','Example',original+'\nvoid GreaInitializeField7() {}',[member],{8:''},**options)
