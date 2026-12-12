import pytest

from grea.recovery.code.wasm.source_signatures import array_spelling_matches
from grea.recovery.code.wasm.wasm_value_abi import packed_constant_fields
from grea.recovery.code.wasm.wasm_store_constructors import match_constructor, store_pattern
from recovery.code.wasm.test_wasm_state_ir import HELPER, INT, object_ir
from recovery.code.wasm.test_wasm_state_methods import field


def test_constructor_matches_all_stores_their_order_and_repeated_argument():
    fields = {8:field('reference','18:12','Item','Game.Thing')}
    ctor_body = [(0x20,0),(0x20,2),(0x36,2,12),(0x20,0),(0x20,1),(0x36,2,8),(0x0b,)]
    ctor = dict(metadataMethodIndex=42,type='Game.Thing',parameters=[INT,INT],evidence=HELPER,
                stores=store_pattern(ctor_body,[INT,INT]))
    options = dict(allocators={('direct',5,0):dict(sourceHelper=HELPER)},
                   allocation_facts=lambda ti:dict(valueType=False,abstract=False,generic=False),
                   store_constructors=lambda ti:[ctor])
    stores = '2002411636020c' + '2002410b360208'
    start = '01017f' + '41e40028020010052102'
    finish = '200020023602080b'
    result = object_ir(start+stores+finish,fields,**options)
    assert result['source'].count('new Game.Thing(')==1 and result['dependenciesNotClaimedRestored']==[42]
    args = result['source'].split('new Game.Thing(',1)[1].split(';',1)[0]
    assert args.index('11') < args.index('22')
    for altered in (stores.replace('36020c','360208'), stores.replace('2002410b','2001410b'), stores[:12]):
        with pytest.raises(ValueError):
            object_ir(start+altered+finish,fields,**options)
    with pytest.raises(ValueError):
        object_ir(start+stores+finish,fields,**dict(options,store_constructors=lambda ti:[ctor,dict(ctor,metadataMethodIndex=43)]))
    ref = dict(storage='reference',type='Game.Other')
    body = [(0x20,0),(0x20,1),(0x36,2,8),(0x20,0),(0x20,1),(0x28,2,12),(0x36,2,16)]
    stores = store_pattern(body+[(0x0f,),(0x0b,)],[ref])
    assert stores==[(0,None,(0x36,2,8)),(0,(0x28,2,12),(0x36,2,16))]
    pattern = dict(ctor,parameters=[ref],stores=stores)
    site = [(0x20,4),(0x20,2),(0x36,2,8),(0x20,4),(0x20,2),(0x28,2,12),(0x36,2,16)]
    assert match_constructor(site,4,[pattern])==(pattern,[site[1]],7)
    assert match_constructor([*site[:4],(0x20,3),*site[5:]],4,[pattern]) is None
    assert match_constructor([*site[:1],(0x20,4),*site[2:]],4,[pattern]) is None
    assert store_pattern(body+[(0x10,7),(0x0b,)],[ref]) is None
    assert store_pattern(body+[(0x0b,)],[INT]) is None


def test_allocation_with_single_store_ctor_keeps_object_and_argument_identity():
    fields={8:field('reference','18:12','Item','Game.Thing')}
    ctor=dict(metadataMethodIndex=42,type='Game.Thing',parameter=INT,evidence=HELPER)
    options=dict(allocators={('direct',5,0):dict(sourceHelper=HELPER)},
                 allocation_facts=lambda ti:dict(valueType=False,abstract=False,generic=False),
                 single_store_constructor=lambda ti,op,align,at:ctor if (ti,op,align,at)==(12,0x36,2,8) else None)
    def recover(stores):
        return object_ir('01017f41e4002802001005'+stores+'200020023602080b',fields,**options)
    for copies in ('2202','21022002'):
        recovered=recover(copies+'4107360208')
        assert 'new Game.Thing((int)(unchecked((int)(7))))' in recovered['source']
        assert 'this.@Item = ' in recovered['source']
        assert recovered['dependenciesNotClaimedRestored']==[42]
        proof,=[s for s in recovered['stateIR']['operations'] if s['kind']=='inlined-store-constructor']
        assert proof['metadataMethodIndex']==42 and proof['source']==HELPER
    for change in ('2202410736020c', '220241073a0008', '220241001a4107360208'):
        with pytest.raises(ValueError):
            recover(change)


def test_inlined_constructor_matches_an_initialized_string_literal():
    from recovery.code.wasm.test_enumerator_loops import encode
    from recovery.code.wasm.test_wasm_state_ir import THING

    literal, flag = 128, 300
    string = dict(identity='string', storage='reference', type='string')
    ctor = dict(metadataMethodIndex=42, type='Game.Thing', parameters=[string],
                evidence=HELPER, stores=[(0, None, (0x36, 2, 8))])
    fields = {8: field('reference', '18:12', 'Item', 'Game.Thing')}
    guard = [(0x41, flag), (0x2d, 0, 0), (0x45,), (0x04,), (0x41, literal), (0x10, 9),
             (0x41, flag), (0x41, 1), (0x3a, 0, 0), (0x0b,)]
    allocation = [(0x41, 100), (0x28, 2, 0), (0x10, 5), (0x21, 2)]
    writes = [(0x20, 2), (0x41, literal), (0x28, 2, 0), (0x36, 2, 8)]
    publish = [(0x20, 0), (0x20, 2), (0x36, 2, 8), (0x0b,)]

    def recover(init=guard, stores=writes, targets=(ctor,)):
        body = encode(init + allocation + stores + publish, 1)
        return object_ir(body.hex(), fields,
                         resolve=lambda address: dict(kind='string-literal', text='ready') if address == literal
                         else dict(kind='type-info', type=THING),
                         initializer=dict(kind='direct', index=9, typeIndex=0),
                         allocators={('direct', 5, 0): dict(sourceHelper=HELPER)},
                         allocation_facts=lambda _: dict(valueType=False, abstract=False, generic=False),
                         store_constructors=lambda _: targets)

    result = recover()
    assert 'new Game.Thing((string)("ready"))' in result['source'] and 'this.@Item =' in result['source']
    operation, = [op for op in result['stateIR']['operations'] if op['kind'] == 'inlined-constructor-stores']
    assert operation['literalArguments'] == [literal]
    assert result['dependenciesNotClaimedRestored'] == [42]
    for args in (dict(init=[]), dict(stores=[*writes[:2], (0x28, 2, 4), writes[3]]),
                 dict(targets=(ctor, dict(ctor, metadataMethodIndex=43))),
                 dict(targets=(dict(ctor, parameters=[dict(string, identity='object', type='object')]),))):
        with pytest.raises(ValueError):
            recover(**args)


def test_single_store_constructor_accepts_nontrapping_float_conversion():
    fields = {8:field('reference','18:12','Item','Game.Thing')}
    ctor = dict(metadataMethodIndex=42,type='Game.Thing',evidence=HELPER,
                parameter=dict(identity='float',storage='float',type='float'))
    options = dict(allocators={('direct',5,0):dict(sourceHelper=HELPER)},
                   allocation_facts=lambda _:dict(valueType=False,abstract=False,generic=False),
                   single_store_constructor=lambda ti,op,align,at:ctor if (ti,op,align,at)==(12,0x38,2,8) else None)

    def recover(argument):
        return object_ir('01017f41e400280200100521022002'+argument+'380208200020023602080b', fields, **options)

    assert 'new Game.Thing((float)' in recover('417fb2')['source']
    multiplied = recover('417fb2430000003f94')
    assert multiplied['source'].count('new Game.Thing((float)') == 1
    assert 'GreaWasmFloat32.Multiply(' in multiplied['source']
    assert multiplied['dependenciesNotClaimedRestored'] == [42]
    for changed in ('417f410171b2', '417f1a4101b2', '2002b2'):
        with pytest.raises(ValueError):
            recover(changed)


def test_aliased_parameterless_constructor_elides_only_private_scratch_writes():
    fields = {8:field('reference','18:12','Item','Game.Thing')}
    body = [(0x42,9),(0x21,2),(0x20,0),(0x20,2),(0xa7,),(0x36,2,8)]
    ctor = dict(metadataMethodIndex=42,nodes=body,initializesFreshFields=True,evidence=HELPER)
    options = dict(allocators={('direct',5,0):dict(sourceHelper=HELPER)},
                   allocation_facts=lambda _:dict(valueType=False,abstract=False,generic=False),
                   constructor_body=lambda _:ctor)
    allocation = '02027f017e41e4002802001005210220022103'
    prefix = '4209210420032004a7360208'
    publish = '20002003360208'

    def recover(stores, continuation):
        return object_ir(allocation+stores+publish+continuation+'0b', fields, **options)

    result = recover(prefix, '')
    assert result['source'].count('new Game.Thing()') == 1
    assert result['dependenciesNotClaimedRestored'] == [42]
    # A later read of the matched definition is different from a read of a replacement.
    assert 'new Game.Thing()' in recover(prefix, '4201210420041a')['source']
    with pytest.raises(ValueError):
        recover(prefix, '20041a')
    with pytest.raises(ValueError):
        recover(prefix.replace('4209','420a'), '')


@pytest.mark.parametrize('changes', ['', 'another-receiver', 'throws', 'handler-falls-through', 'flag-live'])
def test_protected_construction_keeps_the_allocate_handler_and_low_words(changes):
    from grea.recovery.code.wasm.wasm_exception_regions import EXCEPTION_REGION, flatten
    from grea.recovery.code.wasm.wasm_record_structures import tree
    from grea.recovery.code.wasm.wasm_state_ir import local_webs
    from grea.recovery.code.wasm.wasm_store_constructors import protected_inlined_stores

    a = (0x41,100)
    clear = [a,(0x41,0),(0x36,2,0)]
    allocate = [(0x41,200),(0x28,2,0),(0x10,5),(0x21,4)]
    handler = [(0x0C,0 if changes=='handler-falls-through' else 1)]
    stores = [(0x20,3 if changes=='another-receiver' else 4),(0x20,1),(0x36,2,8),
              (0x20,4),(0x20,2),(0x3E,2,12)]
    if changes=='throws':
        stores.insert(3,(0x10,6))
    flag = [a,(0x28,2,0),(0x21,5),*clear,(0x20,5),(0x41,1),(0x46,),(0x0D,0)]
    end = [(0x20,5 if changes=='flag-live' else 4),(0x1A,)]
    code = flatten([(0x02,[(EXCEPTION_REGION,0),(0x04,allocate,handler),*clear,*stores,*flag,*end],[])])+[(0x0B,)]
    target = dict(metadataMethodIndex=12,parameters=[INT,INT],stores=[
        (0,None,(0x36,2,8)),(1,None,(0x36,2,12)),
    ])
    regions = [{}]
    got = protected_inlined_stores(code,dict(threw=100),regions,lambda key:key==('direct',5,0),
                                  lambda _:dict(kind='type-info',type=dict(typeDefinitionIndex=9)),
                                  lambda owner:[target] if owner==9 else [],local_webs)
    if changes:
        assert got is code
    else:
        arm = tree(got)[0][1][1]
        assert arm[1]==allocate+stores[:5]+[(0xA7,),(0x36,2,12)] and arm[2]==handler
        assert a not in got and regions[0]['privateConstructorStores']['metadataMethodIndex']==12


def test_packed_field_constant_respects_layout_visibility_and_width():
    def member(t,name,i):
        return dict(field(t,t,name,t),metadataFieldIndex=i,declaringTypeIndex=12)
    fields={8:member('bool','Enabled',4),9:member('byte','Code',5),10:member('short','Amount',6)}
    bits=0xFFFE0701
    assert packed_constant_fields(fields,8,4,bits)==[(8,1),(9,7),(10,65534)]
    assert packed_constant_fields(fields,8,2,0x701)==[(8,1),(9,7)]
    assert not packed_constant_fields(fields,8,4,bits+1)
    assert not packed_constant_fields({**fields,11:fields[9]},8,4,bits)
    for overrides in (dict(declaringTypeIndex=1),dict(sourceExplicitLayout=True),dict(targetApiAdapter=True)):
        assert not packed_constant_fields({**fields,10:dict(fields[10],**overrides)},8,4,bits)
    body='00200041810e3b01080b'
    result=object_ir(body,fields)
    assert result['source'].splitlines() == ['this.@Enabled = (1 != 0);','this.@Code = unchecked((byte)(7));']
    proof,=[s for s in result['stateIR']['operations'] if s['kind']=='packed-constant-fields']
    assert proof['metadataFields']==[4,5]
    with pytest.raises(ValueError,match='readonly'):
        object_ir(body,{**fields,9:dict(fields[9],sourceFieldReadonly=True)})


def test_jagged_closed_generic_array_requires_every_element_and_rank():
    value=dict(typeKind=18,name='Example.Entry')
    box=dict(typeKind=21,definition=dict(name='Collections.Box`1'),arguments=[value])
    array=dict(typeKind=29,element=dict(typeKind=29,element=box))
    assert array_spelling_matches(array,'Box<Entry>[][]')
    for changed in ('Box<Entry>[]','Box<Item>[][]','Box<Entry,Entry>[][]','Box<Entry>[,]','Bag<Entry>[][]'):
        assert not array_spelling_matches(array,changed)


def test_packed_wasm32_store_preserves_enum_bits_clears_references_and_reinterprets_float(tmp_path):
    from recovery.code.wasm.test_erased_receiver import run_managed
    from recovery.code.wasm.test_wasm_forwarders import leb

    def member(offset, storage, type_name, name, **traits):
        return dict(field(storage,type_name,name,type_name),offset=offset,metadataFieldIndex=20+offset,
                    declaringTypeIndex=12,**traits)

    def body(bits):
        signed = bits if bits < 1 << 63 else bits - (1 << 64)
        return '00200042'+leb(signed).hex()+'3703080b'

    def enum(at, name):
        return member(at,'enum','Code',name,enumUnderlying='int',typeDefinitionIndex=33,
                      enumLayout=dict(typeDefinitionIndex=33,underlyingKind=8,metadataFieldIndex=77),
                      sourceFieldReadonly=True)

    enums = {8:enum(8,'A'),12:enum(12,'B')}
    constants = 0x8000000180000000
    ctor = object_ir(body(constants),enums,constructor_kind='.ctor')
    proof, = [item for item in ctor['stateIR']['operations'] if item['kind']=='packed-constant-fields']
    assert [f['bits'] for f in proof['fields']] == [0x80000000,0x80000001]
    assert proof['metadataFields'] == [28,32] and proof['constantBits'] == constants
    refs = {8:member(8,'reference','object','X'),12:member(12,'reference','string','Y')}
    reset = object_ir(body(0),refs)['source']
    mixed = {**refs,12:member(12,'float','float','F')}
    float_reset = object_ir(body(0xFFC1234500000000),mixed)['source']
    run_managed(tmp_path,'''enum Code : int {}
class Probe {
    readonly Code A, B; object X = new object(); string Y = "alive"; float F;
    Probe() { CTOR }
    void Reset() { RESET }
    void Mixed() { MIXED }
    static int Main() {
        var p = new Probe();
        if ((int)p.A != int.MinValue || (int)p.B != int.MinValue+1) return 1;
        p.Mixed();
        if (p.X != null || p.Y != "alive" || System.BitConverter.SingleToInt32Bits(p.F) != unchecked((int)0xffc12345u)) return 2;
        p.X = new object(); p.Reset();
        return p.X == null && p.Y == null ? 0 : 3;
    }
}'''.replace('CTOR',ctor['source']).replace('RESET',reset).replace('MIXED',float_reset))
    with pytest.raises(ValueError,match='readonly'):
        object_ir(body(constants),enums)
    for bits in (1,1<<32):
        with pytest.raises(ValueError):
            object_ir(body(bits),refs)
    for changed in (dict(sourceExplicitLayout=True),dict(offset=13),dict(declaringTypeIndex=13),
                    dict(metadataFieldIndex=28),dict(byRef='ref'),dict(eventBackingField=True)):
        assert not packed_constant_fields({**refs,12:dict(refs[12],**changed)},8,8,0)
    assert not packed_constant_fields({8:refs[8],13:refs[12]},8,8,0)
    assert not packed_constant_fields({**enums,12:dict(enums[12],enumLayout={})},8,8,constants)


def test_truncating_i64_store_and_reference_identity_use_managed_types(tmp_path):
    from grea.recovery.code.wasm.wasm_state_ir import lower
    from recovery.code.wasm.test_erased_receiver import run_managed
    from recovery.code.wasm.test_wasm_state_ir import VOID
    lane=dict(field('enum','17:20','status','Code'),metadataFieldIndex=15,offset=8,
              typeDefinitionIndex=20,enumUnderlying='int',
              enumLayout=dict(typeDefinitionIndex=20,metadataFieldIndex=2,underlyingKind=8))
    write=lambda f:lower(bytes.fromhex('00200020013e02080b'),{8:f},
                         [dict(identity='long',type='long',storage='long',name='n')],VOID,object_abi=True)
    store=write(lane)
    assert any(op['kind']=='truncated-enum-store' for op in store['stateIR']['operations'])
    with pytest.raises(ValueError):
        write(dict(lane,enumLayout=dict(lane['enumLayout'],underlyingKind=7)))
    param=dict(storage='reference',type='Probe',identity='18:1',name='a')
    def compare(p):
        return lower(bytes.fromhex('0020002001460b'),{},[param,p],dict(identity='bool',storage='bool',type='bool'),
                     static=True,object_abi=True)
    equal=compare(dict(storage='reference',type='object',identity='object',name='b'))
    assert any(op['kind']=='managed-reference-identity' for op in equal['stateIR']['operations'])
    with pytest.raises(ValueError,match='comparison identities'):
        compare(dict(storage='int',type='int',identity='int',name='b'))
    program='''enum Code : int {} class Probe {
        Code status; void Write(long n) { WRITE }
        static bool Same(Probe a, object b) { SAME }
        static int Main() { var p=new Probe(); object alias=p;
            p.Write(0x7123456780000001L);
            return (int)p.status==int.MinValue+1 && Same(p,alias) && Same(null,null) &&
                   !Same(p,new Probe()) && !Same(null,alias) ? 0 : 1; }
    }'''
    run_managed(tmp_path,program.replace('WRITE',store['source']).replace('SAME',equal['source']))


def test_inlined_constructors_preserve_fixed_stores_reordered_arguments_and_aliases():
    from grea.recovery.code.wasm.wasm_store_constructors import initializes_fresh_fields
    p=dict(storage='float',type='float',identity='float')
    code=[(0x20,0),(0x41,-1),(0x36,2,12),(0x20,0),(0x20,1),(0x38,2,8),(0x0b,)]
    stores=store_pattern(code,[p])
    candidate=dict(parameters=[p],stores=stores)
    expr=[(0x20,4),(0x43,0x40000000),(0x95,)]
    site=[(0x20,3),(0x41,-1),(0x36,2,12),(0x20,3),*expr,(0x38,2,8)]
    assert match_constructor(site,3,[candidate],aliases=(2,))==(candidate,[expr],len(site))
    for changed in ([(0x20,3),(0x41,0),*site[2:]],site[:4]+[(0x20,2)]+site[5:],
                    site[:6]+[(0x10,99)]+site[7:]):
        assert match_constructor(changed,3,[candidate],aliases=(2,)) is None
    pure=[(0x42,0),(0x21,2),(0x20,0),(0x20,2),(0xa7,),(0x36,2,12),(0x0b,)]
    assert initializes_fresh_fields(pure)
    for impure in ([(0x10,12),*pure],[(0x20,1),*pure[1:]],pure[:-2]+[(0x36,2,4),(0x0b,)]):
        assert not initializes_fresh_fields(impure)


def test_skipping_an_aliased_ctor_preserves_caller_reads_and_live_locals():
    fields={8:field('reference','18:12','Item','Game.Thing'),12:field('int','int','Count','int')}
    ctor=dict(metadataMethodIndex=95,nodes=[(0x41,5),(0x21,2),(0x20,0),(0x20,2),(0x36,2,12)],
              initializesFreshFields=True,evidence=HELPER)
    options=dict(allocators={('direct',5,0):dict(sourceHelper=HELPER)},
                 allocation_facts=lambda _:dict(valueType=False,abstract=False,generic=False),
                 constructor_body=lambda _:ctor,force_definition_webs=True)
    head='01047f41e4002802001005210220022103'
    prelude='200028020c2105'
    stores='410521042003200436020c'
    end='200020023602080b'
    result=object_ir(head+prelude+stores+end,fields,**options)
    assert 'new Game.Thing()' in result['source'] and 'this.@Count' in result['source']
    assert 95 in result['dependenciesNotClaimedRestored']
    for changed in (stores.replace('4105','4106'),stores+'2000200436020c'):
        with pytest.raises(ValueError):
            object_ir(head+prelude+changed+end,fields,**options)
