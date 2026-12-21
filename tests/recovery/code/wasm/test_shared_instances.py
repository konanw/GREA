from types import SimpleNamespace

import pytest

from grea.recovery.code.wasm import wasm_class_instantiations as instantiations
from grea.recovery.code.wasm.wasm_component_initializers import component, partition
from grea.recovery.code.wasm.wasm_open_context import CONTEXT_CALL, CONTEXT_VALUE
from grea.recovery.code.wasm.wasm_shared_instances import InstanceContext


def test_declaring_rgctx_setter_and_direct_virtual_base_reject_different_dispatch():
    from grea.recovery.code.wasm.wasm_shared_instances import declaring_member_contract

    setter = dict(index=1, name='set_Count', flags=0x804)
    value, void = dict(storage='int'), dict(storage='void')
    property_ = dict(propertyName='Count', propertyKind='set', propertyIndexParameters=0, propertyToken='0x17000001')
    bind = lambda cm, members, ps, result, base, contract=property_: declaring_member_contract(
        cm, members, ps, result, base=base, property_of=lambda *_: contract)
    assert bind(setter, [setter], [value], void, True) == property_
    with pytest.raises(ValueError, match='source property'):
        bind(setter, [setter], [value], value, True)
    with pytest.raises(ValueError, match='source property'):
        bind(setter, [setter], [value,value], void, True, dict(property_, propertyIndexParameters=1))
    virtual = dict(index=2, name='Clear', flags=0x46)
    assert bind(virtual, [virtual], [], void, True) == {}
    with pytest.raises(ValueError, match='Unsupported instance RGCTX callee'):
        bind(virtual, [virtual], [], void, False)
    with pytest.raises(ValueError, match='ambiguous member lookup'):
        bind(virtual, [virtual,dict(virtual,index=3)], [], void, True)


@pytest.mark.parametrize('base,virtual', [(False,False), (True,False), (True,True)])
def test_declaring_rgctx_property_uses_the_registered_accessor_and_direct_receiver(monkeypatch, base, virtual):
    from grea.recovery.code.wasm import wasm_shared_instances as shared
    from grea.recovery.code.wasm.wasm_state_ir import lower

    variable = dict(name='T', flags=4, constraintTypeIndices=[])
    monkeypatch.setattr(shared, 'type_parameters', lambda *_: [variable])
    monkeypatch.setattr(shared, 'vtable_reader', lambda *_: None)
    monkeypatch.setattr(shared, 'method_rows', lambda *_: [{'signature': 'public int Read() { }'}])
    monkeypatch.setattr(shared, 'registered_interfaces', lambda *_: {})
    owner = dict(index=0, genericContainerIndex=0, declaringIl2CppTypeIndex=-1, fieldStart=0, fieldCount=0,
                 methodStart=0, methodCount=2, parentTypeIndex=1)
    method = dict(index=0, name='Read', flags=6, genericContainerIndex=-1, parameterCount=0, parameterStart=-1,
                  returnTypeIndex=0, token=1)
    accessor = dict(method, index=1, name='get_Count', flags=0x806 | (0x40 if virtual else 0),
                    declaringType=int(base), token=2)
    arg = dict(typeKind=19, name='T', number=0, genericContainerIndex=0, genericParameterIndex=0)
    parent = dict(typeKind=21, definition=dict(typeKind=18, typeDefinitionIndex=1), arguments=[arg])
    resolver = SimpleNamespace(metadata=dict(fields=[], types=[owner, dict(owner,index=1, methodStart=1, methodCount=1)],
                                             methods=[method, accessor], qualifiedNames=['Example','Parent']),
                               raw_metadata=bytes(96), name=['Example','Parent'].__getitem__,
                               registered_type=[dict(typeKind=8,name='int'), parent].__getitem__, usage=lambda _: None)
    concrete = dict(typeKind=14, name='string')
    result = dict(type='int', identity='int', storage='int')
    abi = dict(params=[127, 127], results=[127])
    body = bytes.fromhex('00 20 00 20 01 28 02 10 28 02 60 28 02 00 20 01 28 02 10 28 02 60 28 02 00 28 02 04 11 00 00 0b')
    prop = dict(propertyName='Count', propertyKind='get', propertyToken='0x17000001', propertyIndexParameters=0)

    def object_body(m, sh, code, fields, ps, ret, options, name):
        options.pop('vector_elements')
        return lower(code,fields,ps,ret,object_abi=True,owner_type=name,**options)

    def recover(*, code=body, contract=prop, args=(arg,), signature=abi):
        evidence = dict(offset=0, bytes=len(code), functionIndex=0, sha256='body', typeSignature=abi)
        return shared.recover(method, owner, resolver=resolver, blocks={0:''}, registrations=[(0,0,'s',0)],
            slots={0:0}, functions={0:(evidence,code,'s')}, modules={'s':{0:evidence}}, data={'s':code},
            types={'s':{0:signature}}, imports={'s':{}}, bindings={'s':{'globals':[]}}, specifications=[(0,1)],
            method_spec=lambda n: (1,args,[]) if n else (0,[concrete],[]), sharing=lambda a,b: a==b or None,
            variants=lambda xs: [xs], reference=lambda td: td==concrete,
            context=lambda owner, slot, kind: (1, dict(slot=slot)), initializer=lambda _: None,
            describe=lambda *_: result, substitute=lambda td, _: td, ancestors=lambda *_: [(0,[concrete]),(1,[concrete])],
            accessible=lambda *_: True, object_body=object_body, property_of=lambda *_: contract)

    recovered = recover()
    assert ('base' if base else 'this')+'.@Count' in recovered['source']
    assert recovered['sharedImplementations'][0]['context'][0]['propertyToken'] == '0x17000001'
    with pytest.raises(ValueError, match='source property'):
        recover(contract=None)
    with pytest.raises(ValueError, match='different class arguments|not on the declared base'):
        recover(args=(concrete,))
    with pytest.raises(ValueError, match='signature differs'):
        recover(signature=dict(abi,results=[126]))
    with pytest.raises(ValueError, match='current receiver'):
        recover(code=body[:1]+bytes.fromhex('41 00')+body[3:])
    if base:
        accessor['flags'] |= 0x400
    else:
        accessor['flags'] |= 0x40
    with pytest.raises(ValueError, match='Unsupported instance RGCTX callee'):
        recover()


def test_typed_fallback_lowers_every_registered_instance_through_its_original_abi(monkeypatch):
    from grea.recovery.code.wasm import wasm_shared_instances as shared
    from grea.recovery.code.wasm.wasm_state_ir import lower

    variable = dict(name='T', flags=4, constraintTypeIndices=[])
    monkeypatch.setattr(shared, 'type_parameters', lambda *_: [variable])
    monkeypatch.setattr(shared, 'vtable_reader', lambda *_: None)
    monkeypatch.setattr(shared, 'method_rows', lambda *_: [{'signature': 'public int Add(int value) { }'}])
    monkeypatch.setattr(shared, 'registered_interfaces', lambda *_: {})
    raw = bytearray(108)
    raw[88:92] = (96).to_bytes(4, 'little')
    raw[92:96] = (12).to_bytes(4, 'little')
    owner = dict(index=0, genericContainerIndex=0, declaringIl2CppTypeIndex=-1, fieldStart=0, fieldCount=0, methodStart=0)
    method = dict(index=0, name='Add', flags=6, genericContainerIndex=-1, parameterCount=1, parameterStart=0,
                  returnTypeIndex=0, token=1)
    resolver = SimpleNamespace(metadata=dict(fields=[], types=[owner], qualifiedNames=['Example']),
                               raw_metadata=raw, name=lambda _: 'Example',
                               registered_type=lambda _: dict(typeKind=8, name='int'), usage=lambda _: None)
    reference = dict(typeKind=14, name='string')
    result = dict(type='int', identity='int', storage='int')
    abi = dict(params=[127, 127, 127], results=[127])
    body = bytes.fromhex('00 20 01 41 05 6a 0b')

    def object_body(m, sh, code, fields, ps, ret, options, name):
        elements = options.pop('vector_elements')
        return lower(code,fields,ps,ret,object_abi=True,owner_type=name,array_element=elements.get,**options)

    def recover(entries=(body,), *, typed=True, signature=abi, covers=True):
        wasm = b''.join(entries)
        bodies = {n: dict(offset=n*len(body), bytes=len(code), functionIndex=n, sha256=str(n), typeSignature=signature)
                  for n, code in enumerate(entries)}
        return shared.recover(method, owner, resolver=resolver, blocks={0: ''},
            registrations=[(n,n,'s',n) for n in bodies], slots={n:n for n in bodies},
            functions={n:(b,wasm,'s') for n,b in bodies.items()}, modules={'s':bodies}, data={'s':wasm},
            types={'s':{}}, imports={'s':{}}, bindings={'s':{'globals':[]}},
            specifications=[(n,1) for n in (bodies if covers else [*bodies,9])],
            method_spec=lambda n: (0,[reference if n!=9 else dict(typeKind=8,name='int')],[]),
            sharing=lambda a,b: a==b or None, variants=lambda args: [args], reference=lambda td: td==reference,
            context=None, initializer=lambda _: None, describe=lambda *_: result, substitute=None,
            ancestors=lambda *_: [], accessible=None, typed_body=typed, object_body=object_body)

    assert recover(typed=False) is None
    recovered = recover(entries=(body,body))
    assert '@value' in recovered['source'] and '+ unchecked((int)(5))' in recovered['source']
    assert [p['functionIndex'] for p in recovered['sharedImplementations']] == [0,1]
    with pytest.raises(ValueError, match='different managed effects'):
        recover(entries=(body,bytes.fromhex('00 20 01 41 06 6a 0b')))
    with pytest.raises(ValueError, match='WASM ABI'):
        recover(signature=dict(abi, results=[126]))
    with pytest.raises(ValueError, match='no unique compatible implementation'):
        recover(covers=False)


def test_registered_reference_element_store_preserves_type_width_and_header():
    from grea.recovery.code.wasm.wasm_state_ir import lower
    element = dict(identity='class-var:2:0',type='T',storage='reference')
    fields = {8:dict(identity='array:T[]',storage='reference',type='T[]',target='items')}
    index = dict(identity='int',storage='int',type='int',name='index')
    result = dict(type='void',storage='void',identity='void')
    def store(scale=2, offset=16, item=element):
        code = bytes.fromhex('002000280208200141')+bytes([scale])+bytes.fromhex('746a20023602')+bytes([offset,11])
        return lower(code,fields,[index,dict(item,name='item')],result,object_abi=True,
                     open_context=InstanceContext(None,{}),array_element=lambda name: element if name=='T[]' else None)
    assert '] = @item;' in store()['source']
    for args in [(1,16,element), (2,12,element), (2,16,dict(element,type='U',identity='class-var:2:1'))]:
        with pytest.raises(ValueError):
            store(*args)


def test_private_scratch_zero_requires_a_dominating_store_and_all_uses():
    from grea.recovery.code.wasm.wasm_state_frames import private_zero_word
    fp = (0x20,3)
    frame = dict(local=3,size=16)
    init = [fp,(0x41,0),(0x36,2,12)]
    clear = [fp,(0x41,12),(0x6a,),(0x41,4),(0x10,7)]
    read = [fp,(0x28,2,12)]
    body = [(0x02,),*clear,*read,(0x1a,),(0x0c,0),(0x0b,),(0x0b,)]
    def prove(key, offset, count):
        return dict(verified=True) if (key,offset,count)==(('direct',7,0),12,4) else None
    reduced, proof = private_zero_word(init+body,frame,prove)
    assert reduced==[(0x02,),(0x41,0),(0x1a,),(0x0c,0),(0x0b,),(0x0b,)]
    assert proof==dict(offset=12,bytes=4,reads=1,zeroFills=[dict(verified=True)])
    for changed in ([*body], [*init,fp,(0x21,5),*body], [*init,(0x0c,0),*body],
                    [*init,(0x10,8),*body], [*init,(CONTEXT_CALL,2),*body],
                    [*init,fp,(0x28,2,8),*body], [*init,*clear[:-1],(0x10,8),*read,(0x0b,)],
                    [*init,fp,(0x41,1),(0x36,2,12),*body]):
        assert private_zero_word(changed,frame,prove)==(changed,None)


def test_object_frame_requires_the_same_stack_global_and_single_restoration():
    stack = dict(module='env', name='__stack_pointer', type=127, mutable=1)
    head = [(0x23,0), (0x41,16), (0x6b,), (0x22,3), (0x24,0)]
    cell = [(0x20,3), (0x41,5), (0x36,2,12)]
    tail = [(0x20,3), (0x41,16), (0x6a,), (0x24,0)]
    opened = InstanceContext(None, {}, globals_=[stack], object_frame=True)
    proof, = opened.source_calls(head+cell+tail, 1)
    assert proof['kind']=='shared-instance-private-frame' and proof['frame']['size']==16
    for changed in (head+cell, head+cell+tail+tail, head+[(0x23,1),(0x1a,)]+cell+tail,
                    head+cell+tail[:-1]+[(0x24,1)]):
        with pytest.raises(ValueError):
            opened.source_calls(changed, 1)
    with pytest.raises(ValueError):
        InstanceContext(None, {}, globals_=[dict(stack,mutable=0)], object_frame=True).source_calls(head+cell+tail, 1)
    with pytest.raises(ValueError):
        InstanceContext(None, {}, globals_=[dict(stack,module='foreign')], object_frame=True).source_calls(head+cell+tail, 1)


def test_constraint_binding_keeps_the_exact_interface_registration():
    from grea.recovery.code.wasm.wasm_generic_facts import registered_interfaces
    it = dict(typeKind=18, typeDefinitionIndex=1)
    registered = {10: it, 11: dict(it, byRef=True), 12: dict(it, pinned=True),
                  13: dict(it, typeDefinitionIndex=0), 14: dict(it, typeDefinitionIndex=2),
                  15: dict(it, typeKind=17)}
    types = [dict(flags=0, genericContainerIndex=-1), dict(flags=0x20, genericContainerIndex=-1),
             dict(flags=0x20, genericContainerIndex=4)]
    resolver = SimpleNamespace(metadata=dict(types=types), registered_type=registered.__getitem__)
    assert registered_interfaces(resolver, dict(constraintTypeIndices=list(registered))) == {1:10}
    assert registered_interfaces(resolver, dict(constraintTypeIndices=[13,14])) == {}


def test_declaring_class_lookup_inside_a_block_uses_only_the_entry_method_info():
    def bind_class(slot, fn):
        if (slot, fn) != (4, 12):
            raise ValueError('Invalid context entry or lookup')
        return 'closed-class', dict(contextIndex=slot,lookup=fn)
    ctx = InstanceContext(None,{},bind_class=bind_class)
    header = [(0x20,1),(0x28,2,16),(0x28,2,96),(0x41,4),(0x10,12)]
    code = [(0x02,),*header,(0x1a,),(0x0b,),(0x0b,)]
    assert ctx.rewrite(code,None,1)==[(0x02,),(CONTEXT_VALUE,4),(0x1a,),(0x0b,),(0x0b,)]
    assert ctx.values=={4:'closed-class'} and ctx.proof==[dict(kind='shared-instance-context-class',contextIndex=4,lookup=12)]
    for changed in ([*header[:3],(0x41,5),header[4]], [*header[:4],(0x10,13)]):
        with pytest.raises(ValueError,match='Invalid context'):
            ctx.rewrite(changed+[(0x0b,)],None,1)
    with pytest.raises(ValueError,match='overwritten'):
        ctx.rewrite([(0x41,0),(0x21,1),*code],None,1)


def test_saved_class_table_and_method_pointer_require_the_same_source_slot():
    signature = dict(params=[127,127],results=[])
    target = dict(metadataMethodIndex=42,evidence=dict(contextIndex=2))
    def bind(slot, abi):
        assert slot==2 and abi==signature
        return target
    spill = dict(module="wasm_split",name="__wasm_split_waitTableId",type=127,mutable=1)
    ctx = InstanceContext(bind,{7:signature},globals_=[spill])
    head = [(0x20,1),(0x28,2,16),(0x28,2,96)]
    cache = [*head,(0x21,2),*head,(0x28,2,8),(0x28,2,4),(0x21,3)]
    call = [(0x20,0),(0x20,2),(0x28,2,8),(0x20,3),(0x24,0),(0x23,0),(0x11,7,0),(0x0b,)]
    assert ctx.rewrite(cache+call,None,1)==[(0x20,0),(CONTEXT_CALL,2),(0x0b,)]
    assert [r['kind'] for r in ctx.proof]==['instance-context-table-local','instance-context-pointer-local','shared-instance-context-method']
    assert ctx.calls=={2:target}
    for changed in ([*call[:2],(0x28,2,12),*call[3:]], [*call[:6],(0x11,7,1),(0x0b,)],
                    [(0x20,3),(0x1a,),*call], [(0x41,1),(0x04,),(0x41,0),(0x21,2),(0x0b,),*call]):
        with pytest.raises(ValueError):
            ctx.rewrite(cache+changed,None,1)
    with pytest.raises(ValueError,match='no consumer'):
        ctx.rewrite(cache+[(0x0b,)],None,1)


def test_instance_type_token_is_distinct_from_a_method_or_class_entry():
    def bind_type(slot):
        if slot!=4:
            raise ValueError('Expected a registered type slot')
        return 'typeof(T)',dict(type='T',contextIndex=slot)
    ctx = InstanceContext(None,{},bind_type=bind_type)
    head = [(0x20,1),(0x28,2,16),(0x28,2,96)]
    code = [*head,(0x28,2,16),(0x21,3),(0x20,3),(0x0b,)]
    assert ctx.rewrite(code,None,1)==[(CONTEXT_VALUE,4),(0x21,3),(0x20,3),(0x0b,)]
    with pytest.raises(ValueError,match='registered type'):
        ctx.rewrite([*head,(0x28,2,20),*code[4:]],None,1)


def test_context_dispatch_checks_original_entry_local_table_and_split_global():
    signature = dict(params=[127, 127], results=[])
    target = dict(metadataMethodIndex=26, evidence=dict(contextIndex=2))

    def bind(slot, abi):
        assert slot == 2 and abi == signature
        return target

    spill = dict(module="wasm_split", name="__wasm_split_waitTableId", type=127, mutable=1)
    context = InstanceContext(bind, {4: signature}, globals_=[spill])

    def entry(offset=8):
        return [(0x20, 1), (0x28, 2, 16), (0x28, 2, 96), (0x28, 2, offset)]

    tail = [(0x28, 2, 4), (0x24, 0), (0x23, 0), (0x11, 4, 0), (0x0B,)]
    code = [(0x20, 0), *entry(), *entry(), *tail]
    assert context.source_calls(code[:-1], 1)[0]["tableIndexGlobal"] == 0
    with pytest.raises(ValueError, match="unbound WASM global"):
        context.source_calls([(0x23, 1), (0x24, 1), *code[:-1]], 1)
    for _ in range(2):
        assert context.rewrite(code, None, 1) == [(0x20, 0), (CONTEXT_CALL, 2), (0x0B,)]
        assert context.calls == {2: target} and len(context.proof) == 1
    for altered in (
        [*entry(), *entry(12), *tail],
        [(0x41, 0), (0x21, 1), *code],
        [*entry(), *entry(), *tail[:3], (0x11, 4, 1), (0x0B,)],
    ):
        with pytest.raises(ValueError):
            context.rewrite(altered, None, 1)
    with pytest.raises(ValueError, match="escapes"):
        InstanceContext(bind, {4: signature}, globals_=[dict(spill, module="foreign")]).rewrite(code, None, 1)


def test_forwarded_method_and_class_parameters_keep_correlated_tuples(monkeypatch):
    def variable(kind, container, position):
        return dict(
            typeKind=kind,
            number=position,
            genericContainerIndex=container,
            genericParameterIndex=2 * container + position,
            name=("K", "V")[position],
        )

    class_args = [variable(19, 2, n) for n in (0, 1)]
    method_args = [variable(30, 5, n) for n in (0, 1)]
    concrete = [
        [dict(typeKind=8, name="int"), dict(typeKind=14, name="string")],
        [dict(typeKind=11, name="ulong"), dict(typeKind=28, name="object")],
    ]
    source = {10: method_args, 11: class_args, 12: concrete[0], 13: concrete[1]}
    md = dict(
        types=[dict(index=3, genericContainerIndex=2)], methods=[dict(index=7, genericContainerIndex=5)]
    )
    resolver = SimpleNamespace(raw_metadata=b"", metadata=md, instance=lambda addr, seen: source[addr])
    reader = instantiations.ClassInstantiations(resolver, lambda t: t["typeKind"] in (14, 28))
    reader.method_instances = {7: {10, 11}}
    reader.contexts = {3: {12, 13}}
    for name in ("type_parameters", "method_parameters"):
        monkeypatch.setattr(instantiations, name, lambda raw, owner: [dict(name="K"), dict(name="V")])
    assert reader.closed_variants(method_args) == concrete
    with pytest.raises(ValueError, match="Unresolved"):
        reader.closed_variants([class_args[0], method_args[1]])
    reader.contexts = {3: {10,12,13}}
    assert reader.closed_variants(method_args) == concrete
    # A concrete exit at the root cannot license an independent unresolved cycle.
    source[14]=class_args
    reader.method_instances = {7: {11,12}}
    reader.contexts = {3: {14}}
    with pytest.raises(ValueError,match="no concrete"):
        reader.closed_variants(method_args)
    reader.method_instances = {7: {10,11}}
    reader.contexts = {3: {10}}
    with pytest.raises(ValueError, match="Unbounded"):
        reader.closed_variants(method_args)


def test_prebase_value_factory_keeps_evaluation_count_order_and_field_identity():
    layout = {0: dict(target="a"), 4: dict(target="b")}
    pair = dict(target="pair", type="Example.Pair", metadataFieldIndex=15, components=layout)
    next_field = dict(target="tail", metadataFieldIndex=16)
    fields = {8: pair, 16: next_field}
    batch = [
        "var greaWord = Example.Source.@Read();",
        "this.@pair.@a = greaWord;",
        "this.@pair.@b = greaWord;",
        "this.@tail = 4;",
    ]
    groups = partition(batch, fields)
    entry, temps = component(*groups[0])
    assert groups[1] == (next_field, [batch[-1]]) and temps == {"greaWord"}
    assert entry["componentInitialization"] == [batch[0], "value.@a = greaWord;", "value.@b = greaWord;"]
    with pytest.raises(ValueError, match="order"):
        partition([batch[-1], *batch[:-1]], fields)
    with pytest.raises(ValueError, match="disjoint native storage"):   # interleaved, but the storage is unproved
        partition([*batch[:2], batch[-1], batch[2]], fields)
    for broken in (
        batch[:2],
        [batch[0], batch[1], batch[1]],
        [batch[1], batch[2]],
        [batch[0].replace("Example.Source", "this"), *batch[1:3]],
    ):
        with pytest.raises(ValueError):
            component(pair, broken)


def test_scheduled_prebase_fields_keep_stores_on_the_same_side_of_each_observable_read():
    pair = dict(target="pair", type="Example.Pair", offset=8, metadataFieldIndex=1,
                components={0: dict(target="a", storage="int"), 4: dict(target="b", storage="int")})
    first = dict(target="first", storage="int", offset=16, metadataFieldIndex=2)
    last = dict(target="last", storage="int", offset=20, metadataFieldIndex=3)
    fields = {8: pair, 16: first, 20: last}
    original = [
        "var greaBits = 123UL;",
        "var greaValue = Example.Source.@Read();",
        "this.@last = unchecked((int)(greaBits));",
        "this.@first = unchecked((int)(greaBits));",
        "this.@pair.@b = greaValue;",
        "this.@pair.@a = greaValue;",
    ]
    ordered = partition(original, fields)
    assert ordered == [(pair, [original[1], *original[-2:]]), (first, [original[0], original[3]]),
                       (last, [original[0], original[2]])]
    assert component(*ordered[0])[0]["componentInitialization"] == [
        original[1], "value.@b = greaValue;", "value.@a = greaValue;"]
    with pytest.raises(ValueError, match="crosses an observable evaluation"):
        partition([original[0], original[2], original[1], *original[3:]], fields)
    with pytest.raises(ValueError, match="shares or drops a nonliteral"):
        partition([original[0].replace("123UL", "Example.Source.@Read()"), *original[1:]], fields)
    with pytest.raises(ValueError, match="overlaps native storage"):
        partition(original, {**fields, 20: dict(last, offset=14)})


def test_interleaved_component_stores_of_two_value_fields_regroup_by_declaration_order():
    color = lambda name, index, offset: dict(target=name, type="UnityEngine.Color", offset=offset, metadataFieldIndex=index,
        components={0: dict(target="r", storage="float"), 4: dict(target="g", storage="float")})
    unlock, lock = color("unLockColor", 3, 8), color("lockColor", 4, 16)
    oper = dict(target="oper", offset=24, metadataFieldIndex=5, storage="reference")
    fields = {8: unlock, 16: lock, 24: oper}
    lines = [
        "var greaA = 4575657222473777152UL;",
        "this.@unLockColor.@r = System.BitConverter.Int32BitsToSingle(unchecked((int)(greaA)));",
        "var greaB = 0UL;",
        "this.@lockColor.@r = System.BitConverter.Int32BitsToSingle(unchecked((int)(greaB)));",
        "this.@unLockColor.@g = System.BitConverter.Int32BitsToSingle(unchecked((int)(greaA >> 32)));",
        "this.@lockColor.@g = System.BitConverter.Int32BitsToSingle(unchecked((int)(greaB >> 32)));",
        "var greaObject = new SampleGame.LoadRequest();",
        "this.@oper = greaObject;",
    ]
    groups = partition(lines, fields)
    assert [owner["target"] for owner, _ in groups] == ["unLockColor", "lockColor", "oper"]
    assert groups[0][1] == [lines[0], lines[1], lines[4]] and groups[1][1] == [lines[2], lines[3], lines[5]]
    assert groups[2][1] == lines[6:]
    # A component store that would move across an observable evaluation stays a gap.
    moved = [lines[0], lines[1], lines[6], lines[7], lines[4], *lines[2:4], lines[5]]
    with pytest.raises(ValueError, match="observable evaluation"):
        partition(moved, fields)


def test_backing_fields_and_the_object_root_of_a_generic_class_constructor():
    from grea.recovery.code.wasm.wasm_shared_constructors import declared_offsets
    from grea.recovery.code.wasm.wasm_shared_instances import field_target, object_root

    block = """internal class Holder<T> : IHolder // TypeDefIndex: 7
{
\t// Fields
\t[CompilerGenerated]
\tprivate bool <IsActive>k__BackingField; // 0x0
\tprivate bool m_ready; // 0x0
\tprivate Action<T> m_created; // 0x0
\tpublic const int Limit = 3;
}"""
    assert declared_offsets(block) == {'<IsActive>k__BackingField': '0', 'm_ready': '0', 'm_created': '0'}
    assert field_target('<IsActive>k__BackingField') == 'recoveredBacking_IsActive'
    assert field_target('m_ready') == 'm_ready'
    # Display-class and state-machine fields have no C# name of their own here.
    assert field_target('<>4__this') is None and field_target('<value>5__2') is None

    types = [dict(index=0, namespace='System', name='Object', parentTypeIndex=-1),
             dict(index=1, namespace='Game', name='Object', parentTypeIndex=0),
             dict(index=2, namespace='System', name='ValueType', parentTypeIndex=0)]
    assert object_root(types, dict(typeKind=28, name='object')) == 0
    assert object_root(types, dict(typeKind=21, definition=dict(typeKind=18, typeDefinitionIndex=1))) is None
    # Two candidate roots or none: no base is assumed.
    assert object_root(types + [dict(index=3, namespace='System', name='Object', parentTypeIndex=-1)], dict(typeKind=28)) is None
    assert object_root(types[1:], dict(typeKind=28)) is None


def test_own_method_slot_read_as_a_value_is_a_delegate_target():
    from grea.recovery.code.wasm.owner_lowering import bind_method_group
    from grea.recovery.code.wasm.wasm_shared_instances import method_value

    own = [dict(typeKind=19, genericContainerIndex=7, number=0)]
    method = dict(index=12, declaringType=3, genericContainerIndex=-1, flags=0x81, name='OnChanged')
    value = method_value(method, own, [], 3, 7, 1)
    assert (value.identity, value.constant) == ('method-info', 12)
    for changed, args, margs in [
        (dict(declaringType=4), own, []),                    # a method of another class
        (dict(flags=0x91), own, []),                         # static: needs the closed owner spelling
        (dict(flags=0xC1), own, []),                         # virtual: needs dispatch proof
        (dict(genericContainerIndex=2), own, []),
        ({}, own, [dict(typeKind=8)]),
        ({}, [dict(typeKind=19, genericContainerIndex=7, number=1)], []),
        ({}, [dict(typeKind=8)], []),
    ]:
        with pytest.raises(ValueError, match='method value'):
            method_value(dict(method, **changed), args, margs, 3, 7, 1)

    # The value reaches the lifter through the type-token position and keeps its own proof kind.
    ctx = InstanceContext(None, {}, bind_type=lambda slot: (value, dict(contextIndex=slot)))
    code = [(0x20,1),(0x28,2,16),(0x28,2,96),(0x28,2,0),(0x21,3),(0x0b,)]
    assert ctx.rewrite(code, None, 1) == [(CONTEXT_VALUE,0),(0x21,3),(0x0b,)]
    assert ctx.values[0] is value and ctx.proof == [dict(kind='shared-instance-context-method-value', contextIndex=0)]

    # Inside the open class the method group is the class's own member; elsewhere a generic declaring type is refused.
    md = dict(types=[dict(index=0, genericContainerIndex=7, methodStart=0, methodCount=1, flags=0)],
              methods=[dict(index=0, declaringType=0, genericContainerIndex=-1, flags=0x81, name='OnChanged')])
    def group(**options):
        return bind_method_group(md, 0, 0, lambda _: 'Game.Holder', lambda _: None, lambda *_: True, **options)
    with pytest.raises(ValueError, match='generic method'):
        group()
    assert group(declaring_instantiation=0)['name'] == 'OnChanged'


def test_generic_delegate_constructor_is_bound_by_its_single_runtime_shape():
    from grea.recovery.code.wasm.wasm_shared_instances import delegate_constructor

    definition = dict(index=5, flags=1, declaringIl2CppTypeIndex=-1, genericContainerIndex=9)
    ctor = dict(index=40, genericContainerIndex=-1, flags=0x1886)
    parameters = [dict(typeKind=28), dict(typeKind=24)]
    args = [dict(typeKind=19, name='T')]
    abi = dict(params=[127]*4, results=[])
    options = dict(arity=1, legal=True, visible=True, name='System.Action<T>')
    bound = delegate_constructor(definition, ctor, [ctor], parameters, args, [], abi, **options)
    assert bound['delegateConstructor'] and bound['constructor'] and bound['receiverTypeIndex'] == 5
    assert bound['receiverTypeName'] == 'System.Action<T>' and bound['receiverClassArguments'] == args
    assert [p['storage'] for p in bound['parameters']] == ['reference', 'method-pointer']
    refusals = [
        dict(constructors=[ctor, ctor]), dict(parameters=[dict(typeKind=28), dict(typeKind=8)]),
        dict(parameters=[dict(typeKind=28), dict(typeKind=24, byRef=True)]), dict(args=[]),
        dict(abi=dict(params=[127]*3, results=[])), dict(arity=2), dict(legal=False), dict(visible=False),
        dict(definition=dict(definition, flags=0)), dict(definition=dict(definition, genericContainerIndex=-1)),
    ]
    for change in refusals:
        values = dict(definition=definition, constructors=[ctor], parameters=parameters, args=args, abi=abi, **options)
        values.update(change)
        with pytest.raises(ValueError, match='delegate constructor'):
            delegate_constructor(values['definition'], ctor, values['constructors'], values['parameters'], values['args'],
                                 [], values['abi'], arity=values['arity'], legal=values['legal'],
                                 visible=values['visible'], name=values['name'])
    with pytest.raises(ValueError, match='Unrepresentable'):
        delegate_constructor(definition, ctor, [ctor], parameters, args, [], abi, **dict(options, name=None))


def test_first_refusal_is_retried_only_for_a_discarded_result_or_a_value_only_context(monkeypatch):
    from grea.recovery.code.wasm import wasm_shared_instances as shared

    plain = {0x10, 0x11, 0x20, 0x21, 0x28, 0x41}
    def outside(_, row):
        return row[0] not in plain
    head = [(0x20,1),(0x28,2,16),(0x28,2,96)]
    assert shared.set_aside([(0x20,0),(0x10,7),(0x1a,),(0x20,0),(0x11,2,0)], 1, outside)
    assert shared.set_aside([*head,(0x28,2,0),(0x10,7)], 1, outside)          # value-only class context
    assert not shared.set_aside([(0x20,0),(0x10,7)], 1, outside)              # nothing the retry adds
    assert not shared.set_aside([(0x20,0),(0x1a,),(0x11,2,0)], 1, outside)    # the drop is not a call result
    assert not shared.set_aside([(0x10,7),(0x1a,),(0x6a,),(0x11,2,0)], 1, outside)
    assert not shared.set_aside([*head,(0x28,2,0),(0x10,7)], 2, outside)      # another local is not the MethodInfo

    calls = []
    def scripted(first, second):
        def run(m, t, *, refused=None, dropped_results=False, **_):
            calls.append(dropped_results)
            if not dropped_results:
                if first == 'aside':
                    refused.append(m)
                    return None
                return first
            if isinstance(second, Exception):
                raise second
            return second
        return run
    for first, second, expected, passes in [
        ('row', None, 'row', [False]),                       # the first answer stands
        (None, 'never', None, [False]),                      # refused for another reason: no retry
        ('aside', 'retried', 'retried', [False, True]),
        ('aside', ValueError('refused'), None, [False, True]),
        ('aside', KeyError(3), None, [False, True]),
    ]:
        calls.clear()
        monkeypatch.setattr(shared, '_recover', scripted(first, second))
        assert shared.recover(1, 2) == expected and calls == passes


def test_nonpublic_field_of_another_class_is_retried_through_its_accessor():
    from grea.recovery.code.wasm.wasm_shared_instances import field_retry

    accessor = lambda ti, at: dict(typeIndex=ti, offset=at)
    refusal = ValueError('Unproved source field offset: reference typed definition (empty layout) [Game.Queue+12 store]')
    seen = []
    def lower(first, second):
        def run(extra):
            seen.append(sorted(extra))
            answer = second if extra else first
            if isinstance(answer, Exception):
                raise answer
            return answer
        return run

    assert field_retry(lower(dict(source='a'), None), accessor) == dict(source='a') and seen == [[]]
    seen.clear()
    needed = dict(source='b', requiredFieldAccessors=[dict(member='GreaInstanceField7')])
    assert field_retry(lower(refusal, needed), accessor) == needed and seen == [[], ['instance_field']]
    # The first refusal stands when the retry fails, when it did not need an accessor, when no accessor is
    # offered, and when the body was refused for another reason.
    for first, second, offered in [
        (refusal, ValueError('Object IR call target differs'), accessor),
        (refusal, KeyError(4), accessor),
        (refusal, dict(source='c'), accessor),
        (refusal, needed, None),
        (ValueError('Unsupported instance RGCTX callee'), needed, accessor),
    ]:
        with pytest.raises(ValueError) as raised:
            field_retry(lower(first, second), offered)
        assert raised.value is first


def test_provider_value_fields_take_their_value_layout_for_prebase_initializers():
    from types import SimpleNamespace
    from grea.recovery.code.wasm.wasm_state_ir_calls import CallMethods
    raw = dict(target="_serializedValue", storage="long", type="long", identity="long", sourceFieldVisibility=6)
    rate = dict(target="m_randomRate", type="BattleCore.FP", storage="struct", typeDefinitionIndex=40, offset=8, metadataFieldIndex=3)
    nested = dict(target="m_box", type="Game.Box", storage="struct", typeDefinitionIndex=41, offset=16, metadataFieldIndex=4)
    layouts = {40: {0: raw}, 41: {0: dict(raw, storage="struct", target="inner")}}
    owner = SimpleNamespace(fields={8: rate, 16: nested}, value_layout=layouts.get)
    fields = CallMethods.initializer_fields(owner)
    assert fields[8]["components"] == {0: raw} and "components" not in fields[16]   # nested structs stay unproved
    lines = ["var greaOne = BattleCore.FP.@One.@_serializedValue;", "this.@m_randomRate.@_serializedValue = greaOne;"]
    (field, group), = partition(lines, fields)
    entry, temps = component(field, group)
    assert entry["componentInitialization"] == [lines[0], "value.@_serializedValue = greaOne;"] and temps == {"greaOne"}
    assert CallMethods.initializer_fields(SimpleNamespace(fields={8: rate}, value_layout=None)) == {8: rate}


def test_enum_literal_stores_are_not_observable_evaluations_when_regrouping():
    mode = dict(target="m_shootPoint", type="SkillCoreDummyPoint", storage="enum", enumUnderlying="int", offset=16, metadataFieldIndex=5)
    delay = dict(target="m_delay", type="BattleCore.FP", storage="struct", offset=8, metadataFieldIndex=4,
                 components={0: dict(target="_serializedValue", storage="long")})
    shoot = dict(target="m_shoot", storage="reference", offset=20, metadataFieldIndex=6)
    lines = ["this.@m_shootPoint = unchecked((SkillCoreDummyPoint)(1));",
             "this.@m_delay.@_serializedValue = unchecked((long)(0UL));",
             "var greaObject = new Game.Shoot();",
             "this.@m_shoot = greaObject;"]
    fields = {8: delay, 16: mode, 20: shoot}
    assert [owner["target"] for owner, _ in partition(lines, fields)] == ["m_delay", "m_shootPoint", "m_shoot"]
    # A conversion to another type may run a user operator: it stays an observable evaluation.
    other = [lines[0].replace("(SkillCoreDummyPoint)", "(Game.Wrapper)"), *lines[1:]]
    with pytest.raises(ValueError, match="observable evaluation"):
        partition(other, fields)
