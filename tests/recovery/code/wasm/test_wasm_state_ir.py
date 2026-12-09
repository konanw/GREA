import re
import pytest
from grea.recovery.code.wasm.wasm_state_ir import lower
from recovery.code.wasm.test_wasm_state_methods import field
R=dict(identity='owner',storage='reference',type='Owner')


def test_branch_and_bitpacking_compose_without_whole_method_pattern():
    fields={32:field('enum','E',name='Mode',type='Mode'),12:field('int','int',name='Count',type='int')}
    r=lower(bytes.fromhex('0020004125360220200028020c4504402000417f36020c0b20000f0b'),fields,[],R)
    assert 'if ('in r['source']and 'this.@Mode ='in r['source']and 'this.@Count ='in r['source']and r['source'].endswith('return this;')
    assert {r['kind']for r in r['stateIR']['operations']}=={'store','branch'}
    r=lower(bytes.fromhex('002000280208200028020c411074720b'),{8:field('uint','uint','Id','uint'),12:field('uint','uint','Counter','uint')},[],dict(identity='int',type='int',storage='int'))
    assert '<<'in r['source']and ' | 'in r['source']and 'unchecked'in r['source']


def test_source_reads_are_materialized_before_interleaved_store():
    f={8:field('int','int','Value','int'),12:field('int','int','Copy','int')}
    b=bytes.fromhex('00200020002802082000410236020836020c0b')
    text=lower(b,f,[],dict(identity='void',type='void',storage='void'))['source']
    assert text.index('var greaStateValue')<text.index('this.@Value =')<text.index('this.@Copy =')
    assert text.rstrip().endswith('= greaStateValue3;')


def test_reference_conditions_keep_identity_and_guarded_order():
    callback=field(identity='object',name='Callback',type='object');f={8:callback}
    b=bytes.fromhex('0020010440200020013602080b20000b')
    text=lower(b,f,[dict(name='value',identity='object',storage='reference')],R)['source']
    assert '!object.ReferenceEquals(@value, null)'in text and 'this.@Callback = @value;'in text


@pytest.mark.parametrize('body',['002001044020010b20000b','00200010070b','00200028020c0b','00200041013601080b'])
def test_unbound_calls_locals_wrong_layout_and_branch_stack_are_refused(body):
    with pytest.raises((ValueError,IndexError)):lower(bytes.fromhex(body),{8:field('int','int',type='int')},[dict(name='a',identity='int',storage='int')],R)


def test_unknown_reference_ordering_and_foreign_mutation_are_rejected():
    p=[dict(name='other',identity='owner',storage='reference')];f={8:field('int','int',type='int')}
    for b in ['002001410136020820000b','0020002001480b']:
        with pytest.raises(ValueError):lower(bytes.fromhex(b),f,p,R)


def test_numeric_locals_snapshot_reads_and_preserve_branch_assignments():
    # float local2: snapshot 1, then overwrite with2, return the earlier read.
    b=bytes.fromhex('01017d430000803f21022002430000004021020b')
    r=lower(b,{},[],dict(identity='float',storage='float',type='float'))
    assert 'float greaLocal2 = 0f;'in r['source']
    assert r['source'].index('var greaStateValue3')<r['source'].rindex('greaLocal2 =')
    assert r['source'].endswith('return greaStateValue3;')
    # i32 local3 starts zero; assign in a branch and use the merged local.
    r=lower(bytes.fromhex('01017f20010440410521030b20030b'),{},[dict(name='condition',identity='bool',storage='bool')],dict(identity='int',type='int',storage='int'))
    assert 'int greaLocal3 = 0;'in r['source']and 'if (@condition)'in r['source']


def test_numeric_locals_reject_reference_erasure_and_method_info_writes():
    for b in ['01017f2000210220020b','00200021010b']:
        with pytest.raises(ValueError):lower(bytes.fromhex(b),{},[],R)


def test_source_bound_calls_keep_arguments_order_and_dependencies():
    target=dict(metadataMethodIndex=17,owner='Original.Owner',name='Run',static=False,parameters=[dict(identity='int',storage='int',type='int')],result=dict(identity='int',storage='int',type='int'),evidence=dict(sha256='a'*64))
    calls={('direct',7,0):target,('indirect',12,3):target}
    for b in ['0020004105410010070b','00200041054100410c1103000b']:
        r=lower(bytes.fromhex(b),{},[],target['result'],calls=calls)
        assert 'this.@Run(unchecked((int)(5)))'in r['source']
        assert r['dependenciesNotClaimedRestored']==[17]
    for b in ['0020004105410110070b','00200041054100410c1103010b']:
        with pytest.raises(ValueError):lower(bytes.fromhex(b),{},[],target['result'],calls=calls)


def test_float_math_materializes_separate_source_rounding_steps():
    r=lower(bytes.fromhex('0020012001942001920b'),{},[dict(name='value',identity='float',storage='float')],dict(identity='float',storage='float',type='float'))
    assert 'var greaStateValue3 = Grea.Recovery.Numerics.GreaWasmFloat32.Multiply(@value, @value);'in r['source']
    assert 'var greaStateValue5 = Grea.Recovery.Numerics.GreaWasmFloat32.Add(greaStateValue3, @value);'in r['source']


def test_object_hidden_struct_return_requires_all_source_components():
    c={0:field('float','float','x','float'),4:field('float','float','y','float')}
    result=dict(identity='Vec',storage='struct',type='Vec',components=c)
    b=bytes.fromhex('00200020012a0208380200200020012a020c3802040b')
    r=lower(b,{8:c[0],12:c[4]},[],result,object_abi=True,owner_type='Owner')
    assert 'Vec greaResult = default;'in r['source']and r['source'].endswith('return greaResult;')
    assert r['fields']==[8,12]
    with pytest.raises(ValueError,match='incomplete hidden return'):
        lower(bytes.fromhex('00200020012a02083802000b'),{8:c[0]},[],result,object_abi=True)


def test_object_static_fields_need_exact_type_and_header():
    static={12:dict(type='Owner',fields={0:field('float','float','value','float')})}
    resolve=lambda _:dict(kind='type-info',type=dict(typeDefinitionIndex=12))
    r=lower(bytes.fromhex('00412028020028025c2a02000b'),{},[],dict(identity='float',type='float',storage='float'),object_abi=True,static_fields=static,resolve_usage=resolve)
    assert 'Owner.@value'in r['source']and not r['fields']
    with pytest.raises(ValueError):lower(bytes.fromhex('0041202802002802582a02000b'),{},[],dict(identity='float',type='float',storage='float'),object_abi=True,static_fields=static,resolve_usage=resolve)


def test_object_reducible_exit_merges_scalar_aliases_and_rejects_other_targets():
    b=bytes.fromhex('01017f41012103024020010440410221030c010b410321030b20030b')
    r=lower(b,{},[dict(name='condition',identity='bool',storage='bool')],dict(identity='int',type='int',storage='int'),object_abi=True)
    assert 'int greaPhi'in r['source']and '} else {'in r['source']
    # br 0 inside the if targets the if itself: not an if/else shape, lowered as a labelled jump.
    general=lower(b.replace(bytes.fromhex('0c01'),bytes.fromhex('0c00')),{},[dict(name='condition',identity='bool',storage='bool')],dict(identity='int',type='int',storage='int'),object_abi=True)['source']
    assert 'goto greaIf'in general and general.index('= 2;')<general.index('_end: ;')<general.index('= 3;')


def test_object_nested_struct_write_is_source_component_only():
    c={0:field('float','float','x','float')};fields={8:dict(identity='Vec',storage='struct',type='Vec',target='position',components=c)}
    r=lower(bytes.fromhex('002000430000803f3802080b'),fields,[],dict(identity='void',storage='void',type='void'),object_abi=True)
    assert 'this.@position.@x ='in r['source']and r['fields']==[8]


def test_object_static_pointer_alias_is_not_a_managed_instance():
    static={12:dict(type='Owner',fields={0:field('float','float','value','float')})}
    r=lower(bytes.fromhex('01017f412028020028025c210220022a02000b'),{},[],dict(identity='float',type='float',storage='float'),object_abi=True,static_fields=static,resolve_usage=lambda _:dict(kind='type-info',type=dict(typeDefinitionIndex=12)))
    assert 'Owner.@value'in r['source']and '= Owner;'not in r['source']


def test_bounded_scratch_frame_and_source_struct_call_become_typed_locals():
    fields={8:field('reference','transform','Transform','Transform')};components={0:field('float','float','x','float')}
    target=dict(metadataMethodIndex=7,owner='Transform',name='get_position',propertyName='position',propertyKind='get',receiverIdentity='transform',static=False,parameters=[],result=dict(identity='Vec',storage='struct',type='Vec',components=components),evidence=dict(sha256='a'*64))
    # 16-byte frame in MethodInfo slot1; return record from get_position, return x.
    body=bytes.fromhex('00230041106b210120012400200120002802084100100720012a0200200141106a24000b')
    r=lower(body,fields,[],dict(identity='float',storage='float',type='float'),object_abi=True,calls={('direct',7,0):target})
    assert '.@position;'in r['source']and 'greaFrameWord0 = greaCallResult'in r['source']
    assert r['stateIR']['scratchFrame']==dict(local=1,size=16,globalIndex=0)
    assert r['dependenciesNotClaimedRestored']==[7]
    with pytest.raises(ValueError,match='restoration'):
        lower(body.replace(bytes.fromhex('200141106a'),bytes.fromhex('200141206a')),fields,[],dict(identity='float'),object_abi=True,calls={('direct',7,0):target})
    with pytest.raises(ValueError,match='receiver identity'):
        lower(body,fields,[],dict(identity='float'),object_abi=True,calls={('direct',7,0):dict(target,receiverIdentity='different')})
    with pytest.raises(ValueError,match='precedes definite write'):
        lower(bytes.fromhex('00230041106b21012001240020012a0200200141106a24000b'),fields,[],dict(identity='float'),object_abi=True)


def test_stack_frames_reject_escape_and_out_of_bounds_components():
    from grea.recovery.code.wasm.wasm_state_frames import extract
    prefix=[(0x23,0),(0x41,16),(0x6b,),(0x21,1),(0x20,1),(0x24,0)]
    suffix=[(0x20,1),(0x41,16),(0x6a,),(0x24,0),(0x0b,)]
    for middle in [[(0x23,0)],[(0x21,1)]]:
        with pytest.raises(ValueError):extract(prefix+middle+suffix)
    with pytest.raises(ValueError):extract([(0x23,0),(0x41,17)]+prefix[2:]+suffix)



def test_packed_i64_copy_preserves_component_bits_and_rejects_reference_erasure():
    fields={8:field('float','float','X','float'),12:field('float','float','Y','float'),16:field('float','float','A','float'),20:field('float','float','B','float')}
    body=bytes.fromhex('00200020002902083702100b')
    r=lower(body,fields,[],dict(identity='void',storage='void',type='void'),object_abi=True)
    assert 'ulong greaPacked'in r['source']and 'SingleToInt32Bits(this.@X)'in r['source']and 'this.@A = System.BitConverter.Int32BitsToSingle'in r['source']
    assert {x['kind']for x in r['stateIR']['operations']}=={'packed-load64','packed-store64'}
    with pytest.raises(ValueError):lower(body,{**fields,12:field('reference','object','Reference','object')},[],dict(identity='void'),object_abi=True)
    with pytest.raises(ValueError):lower(body.replace(bytes.fromhex('290208'),bytes.fromhex('290209')),fields,[],dict(identity='void'),object_abi=True)


def test_packed_i64_shift_wrap_and_struct_argument_are_typed():
    body=bytes.fromhex('01017e427f21022002422088a70b')
    r=lower(body,{},[],dict(identity='int',storage='int',type='int'),object_abi=True)
    assert '18446744073709551615UL'in r['source']and '& 63'in r['source']and 'unchecked((int)'in r['source']
    fields={8:field('float','float','X','float')};components={0:field('float','float','x','float')}
    target=dict(metadataMethodIndex=8,owner='Owner',name='Accept',static=False,parameters=[dict(identity='Vec',storage='struct',type='Vec',components=components)],result=dict(identity='void'),evidence={})
    body=bytes.fromhex('00230041106b210120012400200120002a02083802002000200141001008200141106a24000b')
    r=lower(body,fields,[],dict(identity='void'),object_abi=True,calls={('direct',8,0):target})
    assert 'this.@Accept(new Vec { @x = greaFrameWord0 })'in r['source']


def test_delegate_dispatch_requires_same_snapshot_and_complete_abi():
    contract=dict(metadataMethodIndex=8,typeDefinitionIndex=3,result=dict(identity='float',storage='float',type='float'),parameters=[],layout={12:'invoke_impl',20:'method',32:'method_code'})
    fields={8:{**field('reference','delegate','Ease','Ease'), 'delegateContract':contract}}
    body=bytes.fromhex('01017f2000280208210220022802202002280214200228020c1101000b')
    r=lower(body,fields,[],dict(identity='float',storage='float',type='float'),object_abi=True,call_signatures={1:dict(params=[127,127],results=[125])})
    assert 'delegate-invoke'in str(r['stateIR'])and r['dependenciesNotClaimedRestored']==[8]and 'NullReferenceException'in r['source']
    with pytest.raises(ValueError,match='ABI'):
        lower(body,fields,[],dict(identity='float'),object_abi=True,call_signatures={1:dict(params=[127],results=[125])})
    different=body.replace(bytes.fromhex('2002280214'),bytes.fromhex('2000280208280214'))
    with pytest.raises(ValueError,match='receiver'):
        lower(different,fields,[],dict(identity='float'),object_abi=True,call_signatures={1:dict(params=[127,127],results=[125])})


def test_bounded_state_dispatch_preserves_early_return_and_default_paths():
    body=bytes.fromhex('0002400240024020002802080e020001020b2000410136020841010f0b2000417f3602080b41000f0b')
    r=lower(body,{8:field('int','int','State','int')},[],dict(identity='bool',type='bool',storage='bool'),object_abi=True)
    assert 'state-dispatch'in str(r['stateIR'])and ' == 0'in r['source']and ' == 1'in r['source']and r['source'].count('return ')==2
    general=lower(body.replace(bytes.fromhex('0e02000102'),bytes.fromhex('0e02000101')),{8:field('int','int','State','int')},[],dict(identity='bool',type='bool',storage='bool'),object_abi=True)['source']
    assert 'switch ('in general and 'case 1: goto greaBlock2_end;'in general and 'default: goto greaBlock2_end;'in general


def test_i64_split_zero_retains_null_reference_proof():
    body=bytes.fromhex('002000427f422088a73602080b')
    with pytest.raises(ValueError):lower(body,{8:field('reference','object','Value','object')},[],dict(identity='void'),object_abi=True)
    body=bytes.fromhex('0020004200422088a73602080b')
    r=lower(body,{8:field('reference','object','Value','object')},[],dict(identity='void'),object_abi=True)
    assert 'this.@Value = null;'in r['source']


def test_short_circuit_block_exits_keep_suffix_guarded_and_continuation_once():
    # if(a) exit block; if(b) exit block; Count=1; then return Count.
    body=bytes.fromhex('00024020010d0020020d00200041013602080b20002802080b')
    r=lower(body,{8:field('int','int','Count','int')},[dict(name='a',identity='bool',type='bool',storage='bool'),dict(name='b',identity='bool',type='bool',storage='bool')],dict(identity='int',type='int',storage='int'),object_abi=True)
    assert r['source'].count('if (')==2 and r['source'].count('this.@Count =')==1 and r['source'].count('return ')==1
    with pytest.raises(ValueError):lower(body.replace(bytes.fromhex('20010d00'),bytes.fromhex('20010d01')),{8:field('int','int','Count','int')},[dict(name='a',identity='bool',storage='bool'),dict(name='b',identity='bool',storage='bool')],dict(identity='int'),object_abi=True)


def test_typed_argument_delegate_without_stack_frame_preserves_dispatch_order():
    contract=dict(metadataMethodIndex=8,typeDefinitionIndex=3,result=dict(identity='void',storage='void',type='void'),parameters=[dict(identity='int',storage='int',type='int'),dict(identity='string',storage='reference',type='string')],layout={12:'invoke_impl',20:'method',32:'method_code'})
    fields={8:{**field('reference','delegate','Callback','Callback'),'delegateContract':contract}}
    body=bytes.fromhex('0020002802082100200004402000280220200120022000280214200028020c240323031103000b0b')
    ps=[dict(name='code',identity='int',storage='int',type='int'),dict(name='message',identity='string',storage='reference',type='string')]
    r=lower(body,fields,ps,dict(identity='void'),object_abi=True,call_signatures={3:dict(params=[127]*4,results=[])})
    assert '(@code, @message);'in r['source']and r['stateIR']['scratchFrame']is None and r['dependenciesNotClaimedRestored']==[8]
    with pytest.raises(ValueError):lower(body.replace(bytes.fromhex('24032303'),bytes.fromhex('24022302')),fields,ps,dict(identity='void'),object_abi=True,call_signatures={3:dict(params=[127]*4,results=[])})


def test_exact_forwarder_call_has_no_invented_methodinfo_argument():
    target=dict(metadataMethodIndex=4,owner='System.MathF',name='Cos',static=True,methodInfoParameter=False,forwardedCall=dict(source='pinned-wrapper'),parameters=[dict(identity='float',storage='float',type='float')],result=dict(identity='float',storage='float',type='float'),evidence={})
    body=bytes.fromhex('00200110040b');pars=[dict(name='x',identity='float',storage='float',type='float')]
    r=lower(body,{},pars,dict(identity='float',storage='float',type='float'),object_abi=True,calls={('direct',4,0):target})
    assert 'System.MathF.@Cos(@x)'in r['source']and r['dependenciesNotClaimedRestored']==[4]
    target.pop('forwardedCall')
    with pytest.raises(ValueError,match='forwarding'):lower(body,{},pars,dict(identity='float'),object_abi=True,calls={('direct',4,0):target})


def test_nested_short_circuit_phi_uses_unique_lexical_branch_identity():
    # Two nested block exits join the same local; branch end ordinals overlap.
    body=bytes.fromhex('01017f417f2103024020010d0020020d00410021030b20030b')
    pars=[dict(name='a',identity='bool',type='bool',storage='bool'),dict(name='b',identity='bool',type='bool',storage='bool')]
    r=lower(body,{},pars,dict(identity='int',type='int',storage='int'),object_abi=True)
    import re
    declarations=re.findall(r'int (greaPhi\w+);',r['source'])
    assert len(declarations)==2 and len(set(declarations))==2
    assert not re.search(r'(greaPhi\w+) = \1;',r['source'])


def test_foreign_private_static_field_requires_accessor_proof():
    static={12:dict(type='Example.Owner',fields={0:dict(field('float','float','Cache','float'),sourceFieldVisibility=1,declaringTypeIndex=12)})};resolve=lambda _:dict(kind='type-info',type=dict(typeDefinitionIndex=12));body=bytes.fromhex('00412028020028025c2a02000b');ret=dict(identity='float',type='float',storage='float')
    assert 'Example.Owner.@Cache'in lower(body,{},[],ret,object_abi=True,static_fields=static,resolve_usage=resolve,owner_index=12)['source']
    with pytest.raises(ValueError,match='nonpublic static'):lower(body,{},[],ret,object_abi=True,static_fields=static,resolve_usage=resolve,owner_index=13)
    # Internal/protected statics of another owner need the same accessor proof; public ones inline.
    static[12]['fields'][0]['sourceFieldVisibility']=3
    with pytest.raises(ValueError,match='nonpublic static'):lower(body,{},[],ret,object_abi=True,static_fields=static,resolve_usage=resolve,owner_index=13)
    static[12]['fields'][0]['sourceFieldVisibility']=6
    assert 'Example.Owner.@Cache'in lower(body,{},[],ret,object_abi=True,static_fields=static,resolve_usage=resolve,owner_index=13)['source']


def test_negative_add_frame_allocation_requires_balanced_inverse():
    from grea.recovery.code.wasm.wasm_state_frames import extract
    prefix=[(0x23,0),(0x41,-64),(0x6a,),(0x21,1),(0x20,1),(0x24,0)]
    suffix=[(0x20,1),(0x41,-64),(0x6b,),(0x24,0),(0x0b,)]
    assert extract(prefix+suffix)==([(0x0b,)],dict(local=1,size=64,globalIndex=0))
    with pytest.raises(ValueError):extract(prefix+[(0x20,1),(0x41,-64),(0x6a,),(0x24,0),(0x0b,)])


def test_i64_store32_preserves_low_word_and_leaves_adjacent_field():
    fields={8:field('float','float','X','float'),12:field('float','float','Y','float')}
    r=lower(bytes.fromhex('002000427f3e02080b'),fields,[],dict(identity='void',storage='void',type='void'),object_abi=True)
    assert 'this.@X = System.BitConverter.Int32BitsToSingle'in r['source']and 'this.@Y'not in r['source']
    assert r['stateIR']['operations'][0]['kind']=='packed-store32'


def test_f32_sqrt_and_abs_have_native_binary32_and_bitwise_abs_semantics():
    p=dict(identity='float',storage='float',type='float',name='v')
    assert 'System.MathF.Sqrt'in lower(bytes.fromhex('002000910b'),{},[p],p,static=True)['source']
    text=lower(bytes.fromhex('0020008b0b'),{},[p],p,static=True)['source']
    assert '& 0x7fffffff'in text and 'SingleToInt32Bits'in text


def test_dispatch_case_exit_joins_after_switch_without_case_fallthrough():
    from grea.recovery.code.wasm.wasm_state_branches import normalize
    # Two dense cases. Case zero conditionally exits the OUTER join (depth 1).
    inner=[(0x41,0),(0x0e,(0,1),2)]
    case0=[(0x41,1),(0x0d,1),(0x0f,)]
    case1=[(0x41,2),(0x1a,)]
    out=normalize([(0x02,[(0x02,[(0x02,inner,[])]+case0,[])]+case1,[])])
    assert out[1][0]==0x100 and out[1][1][0]==[(0x41,1),(0x45,),(0x04,[(0x0f,)],[])]
    with pytest.raises(ValueError):normalize([(0x02,[(0x02,[(0x02,inner,[])]+[(0x41,1),(0x0d,0),(0x0f,)],[])]+case1,[])])


THING=dict(typeDefinitionIndex=12,name='Game.Thing')
HELPER=dict(segmentSha256='a'*64,functionIndex=5,sha256='b'*64)
VOID=dict(identity='void',storage='void',type='void')


def object_ir(body,fields,result=VOID,**options):
    resolve=options.pop('resolve',lambda _:dict(kind='type-info',type=THING))
    return lower(bytes.fromhex(body),fields,[],result,object_abi=True,resolve_usage=resolve,static_fields=lambda ti:dict(type='Game.Thing',fields={})if ti==12 else None,owner_index=12,receiver_compatible=lambda a,b:True,**options)


def test_allocation_becomes_new_only_at_its_constructor():
    ctor=dict(metadataMethodIndex=30,name='.ctor',owner='Game.Thing',static=False,parameters=[dict(identity='int',storage='int',type='int')],result=VOID,evidence={},constructor=True,receiverIdentity='18:12',receiverTypeIndex=12,methodInfoUnused=True)
    options=dict(calls={('direct',6,0):ctor},allocators={('direct',5,0):dict(sourceHelper=HELPER)},allocation_facts=lambda ti:dict(valueType=False,abstract=False,generic=False))
    fields={8:field('reference','18:12','Item','Game.Thing')}
    # alloc -> tee local -> ctor(7) -> this.Item = local
    r=object_ir('01017f'+'41e40028020010052202'+'410741001006'+'200020023602080b',fields,**options)
    assert 'new Game.Thing(unchecked((int)(7)))'in r['source'] and 'this.@Item = 'in r['source']
    assert [o['kind']for o in r['stateIR']['operations']if o['kind']=='construct']==['construct']
    with pytest.raises(ValueError,match='discarded'):object_ir('00'+'41e40028020010051a0b',fields,**options)
    with pytest.raises(ValueError,match='never reaches'):object_ir('01017f'+'41e400280200100521020b',fields,**options)
    with pytest.raises(ValueError):object_ir('01017f'+'41e40028020010052202'+'200020023602080b',fields,**options)
    abstract=dict(options,allocation_facts=lambda ti:dict(valueType=False,abstract=True,generic=False))
    with pytest.raises(ValueError,match='concrete class'):object_ir('01017f'+'41e40028020010052202'+'410741001006'+'200020023602080b',fields,**abstract)
    boxed=dict(options,allocation_facts=lambda ti:dict(valueType=True,abstract=False,generic=False))
    with pytest.raises(ValueError,match='boxing'):object_ir('01017f'+'41e40028020010052202'+'410741001006'+'200020023602080b',fields,**boxed)


def test_array_allocation_uses_loaded_array_type():
    fields={8:field('reference','29:999','Values','int[]')}
    resolve=lambda _:dict(kind='type-info',type=dict(name='int[]'))
    r=object_ir('00'+'2000'+'41e400280200'+'41031005'+'3602080b',fields,resolve=resolve,allocators={('direct',5,0):dict(kind='array',sourceHelper=HELPER)})
    assert 'new int[unchecked((int)(3))]'in r['source'] and 'this.@Values = greaArray'in r['source']
    resolve=lambda _:dict(kind='type-info',type=THING)
    with pytest.raises(ValueError,match='array type'):object_ir('00'+'2000'+'41e400280200'+'41031005'+'3602080b',fields,resolve=resolve,allocators={('direct',5,0):dict(kind='array',sourceHelper=HELPER)})


def test_static_constructor_guard_is_implicit_in_source():
    fields={12:field('int','int','Count','int')}
    binding=dict(allowedTypes={12},sourceHelper=HELPER,allowedTypesProof='metadata-static-constructor')
    r=object_ir('00'+'41e4002802001004'+'2000410536020c0b',fields,class_initializers={('direct',4,0):binding})
    assert 'RunClassConstructor'not in r['source'] and 'this.@Count = unchecked((int)(5));'in r['source']
    op=next(o for o in r['stateIR']['operations']if o['kind']=='class-initialization')
    assert op['implicitInSource'] and op['proof']=='metadata-static-constructor'
    with pytest.raises(ValueError,match='reviewed source type'):object_ir('00'+'41e4002802001004'+'2000410536020c0b',fields,class_initializers={('direct',4,0):dict(binding,allowedTypes={13})})


def test_direct_virtual_call_is_base_call_or_sealed_only():
    target=dict(metadataMethodIndex=31,name='OnEnable',owner='Game.Base',static=False,parameters=[],result=VOID,evidence={},virtual=True,sealedDispatch=False,receiverIdentity='owner',receiverTypeIndex=11,methodInfoUnused=True)
    assert 'base.@OnEnable();'in object_ir('00'+'2000410010060b',{},calls={('direct',6,0):target})['source']
    with pytest.raises(ValueError,match='base or sealed'):object_ir('00'+'2000410010060b',{},calls={('direct',6,0):dict(target,receiverTypeIndex=12)})
    assert 'this.@OnEnable();'in object_ir('00'+'2000410010060b',{},calls={('direct',6,0):dict(target,receiverTypeIndex=12,sealedDispatch=True)})['source']


def test_method_spec_calls_route_to_generic_binder():
    usage=dict(kind='generic-method',metadataMethodIndex=40,methodSpecIndex=9,classArguments=[dict(name='Game.Mgr',typeDefinitionIndex=20)],methodArguments=[])
    seen=[]
    mgr=dict(identity='18:20',storage='reference',type='Game.Mgr',typeDefinitionIndex=20)
    target=dict(metadataMethodIndex=40,name='get_Instance',owner='Game.Singleton<Game.Mgr>',static=True,parameters=[],result=mgr,evidence={},propertyKind='get',propertyName='Instance',receiverTypeName='Game.Singleton<Game.Mgr>',receiverTypeIndex=19)
    def binder(key,u):
        seen.append((key,u['methodSpecIndex']));return target
    r=lower(bytes.fromhex('00'+'41c8012802001007'+'0b'),{},[],mgr,static=True,object_abi=True,resolve_usage=lambda _:usage,generic_calls=binder)
    assert seen==[(('direct',7,0),9)] and '= Game.Singleton<Game.Mgr>.@Instance;'in r['source']
    def refuse(key,u):raise ValueError('State IR generic call: callee does not implement the caller method specification')
    with pytest.raises(ValueError,match='method specification'):lower(bytes.fromhex('00'+'41c80128020010070b'),{},[],mgr,static=True,object_abi=True,resolve_usage=lambda _:usage,generic_calls=refuse)


def test_metadata_guard_is_stripped_before_or_after_scratch_frame():
    fields={12:field('int','int','Count','int')}
    guard='41e4002d0000450440'+'41c8011009'+'41e40041013a00000b'
    store='2000410536020c'
    frame_first='01017f'+'23004110'+'6b2202'+'2400'+guard+store+'20024110'+'6a2400'+'0b'
    guard_first='01017f'+guard+'23004110'+'6b2202'+'2400'+store+'20024110'+'6a2400'+'0b'
    options=dict(object_abi=True,initializer=dict(kind='direct',index=9,typeIndex=0),resolve_usage=lambda _:dict(kind='method-definition',metadataMethodIndex=1))
    for body in (frame_first,guard_first):
        r=lower(bytes.fromhex(body),fields,[],VOID,**options)
        assert 'this.@Count = unchecked((int)(5));'in r['source'] and len(r['stateIR']['metadataInitializers'])==1


def test_dead_method_info_argument_only_for_nongeneric_targets():
    target=dict(metadataMethodIndex=31,name='Refresh',owner='Game.Thing',static=False,parameters=[],result=VOID,evidence={},receiverIdentity='owner',receiverTypeIndex=12)
    body='00'+'2000'+'4105'+'10060b'   # this.Refresh(<non-null hidden argument>)
    r=object_ir(body,{},calls={('direct',6,0):target})
    assert 'this.@Refresh();'in r['source']
    assert next(o for o in r['stateIR']['operations']if o['kind']=='call')['methodInfoArgument']=='nongeneric-hidden-argument-ignored'
    generic=dict(target,genericSpecification=dict(methodSpecIndex=1,classArguments=[],methodArguments=['int']))
    with pytest.raises(ValueError,match='MethodInfo differs'):object_ir(body,{},calls={('direct',6,0):generic})
    # LLVM reuses a live register such as `this` for the dead argument.
    assert 'this.@Refresh();'in object_ir('00'+'2000'+'2000'+'10060b',{},calls={('direct',6,0):target})['source']
    with pytest.raises(ValueError,match='MethodInfo differs'):object_ir('00'+'2000'+'2000'+'10060b',{},calls={('direct',6,0):generic})


def test_loops_lower_to_labels_with_typed_variables():
    # i = n; block { loop { if (i == 0) br block; sum += i; i -= 1; br loop } } return sum
    # sum (local 4) is never written before the loop: wasm's zero initial value.
    body='01027f'+'20012103'+'02400340'+'2003450440'+'0c02'+'0b'+'200420036a2104'+'200341016b2103'+'0c00'+'0b0b'+'20040b'
    r=lower(bytes.fromhex(body),{},[dict(name='n',identity='int',storage='int',type='int')],dict(identity='int',type='int',storage='int'),object_abi=True)
    text=r['source']
    assert '_start: ;'in text and 'goto greaLoop'in text and 'goto greaBlock'in text and 'greaBlock'in text.split('goto greaBlock')[1]
    assert re.search(r'int greaVar3_\d+ = @n;',text) is None and re.search(r'int greaVar4_\d+ = default;',text)
    assert {o['kind']for o in r['stateIR']['operations']}>={'loop','block','jump','typed-variable-write'}


def test_coalesced_parameter_slots_split_into_independent_webs():
    fields={12:field('int','int','Count','int'),16:field('int','int','Total','int')}
    # The dead MethodInfo slot (local 1) is reused for a loop counter; the block/loop
    # forces general mode, and the counter web is independent of the hidden argument.
    # i = 3; block { loop { if (i == 0) break; this.Total = this.Total + i; i -= 1; continue } }
    body='00'+'41032101'+'02400340'+'2001450d01'+'2000'+'2000280210'+'20016a'+'360210'+'200141016b2101'+'0c000b0b'+'0b'
    r=lower(bytes.fromhex(body),fields,[],VOID,object_abi=True)
    text=r['source']
    assert 'this.@Total = 'in text and re.search(r'int greaVar1_\d+ = default;',text) and '3;'in text
    # Reading the hidden argument before any definition stays a gap.
    with pytest.raises(ValueError):lower(bytes.fromhex('00'+'02400340'+'2001450d01'+'200141016b2101'+'0c000b0b'+'0b'),fields,[],VOID,object_abi=True)


def test_scratch_frame_restores_before_each_early_return():
    from grea.recovery.code.wasm.wasm_state_frames import extract
    prologue=[(0x23,0),(0x41,16),(0x6b,),(0x22,2),(0x24,0)]
    restore=[(0x20,2),(0x41,16),(0x6a,),(0x24,0)]
    early=prologue+[(0x20,0),(0x04,),(0x41,1)]+restore+[(0x0f,),(0x0b,),(0x41,0)]+restore+[(0x0b,)]
    middle,frame=extract(early)
    assert frame==dict(local=2,size=16,globalIndex=0) and not any(r[0]in (0x23,0x24)for r in middle)
    assert middle==[(0x20,0),(0x04,),(0x41,1),(0x0f,),(0x0b,),(0x41,0),(0x0b,)]
    # LLVM may release the frame before computing the result: a restore need not precede the exit.
    released=prologue+[(0x41,7)]+restore+[(0x41,1),(0x6a,),(0x0f,),(0x0b,)]
    assert extract(released)[0]==[(0x41,7),(0x41,1),(0x6a,),(0x0f,),(0x0b,)]
    with pytest.raises(ValueError,match='restoration'):extract(prologue+[(0x41,0),(0x1a,)]*3+[(0x0b,)])
    with pytest.raises(ValueError,match='balanced lifetime'):extract(prologue+[(0x41,0),(0x21,2)]+restore+[(0x0b,)])


def test_folded_field_address_becomes_field_access_but_never_a_value():
    fields={48:field('reference','18:12','Item','Game.Thing'),64:field('int','int','Value','int'),8:field('int','int','Count','int')}
    # local2 = this + 48; *(local2) = 0; this.Count = *(this - -64)
    r=object_ir('01017f'+'200041306a2102'+'2002410036020'+'0'+'2000200041406b280200360208'+'0b',fields)
    assert 'this.@Item = null;'in r['source'] and re.search(r'var (greaStateValue\d+) = this\.@Value;[\s\S]*this\.@Count = \1;',r['source'])
    assert [o['offset']for o in r['stateIR']['operations']if o['kind']=='field-address']==[48,64]
    with pytest.raises(ValueError,match='by-ref'):lower(bytes.fromhex('002000413c6a0b'),fields,[],R,object_abi=True)
    with pytest.raises(ValueError,match='outside object'):object_ir('0020004170'+'6a'+'410036020'+'00b',fields)


INTS=dict(name='values',identity='29:1',storage='reference',type='int[]')
INDEX=dict(name='i',identity='int',storage='int',type='int')
INT=dict(identity='int',storage='int',type='int')


def array_ir(body,result=INT,**options):
    return lower(bytes.fromhex(body),{},[INTS,INDEX],result,object_abi=True,array_element=lambda name:dict(INT)if name=='int[]'else None,**options)


def test_array_length_and_scaled_elements_become_indexers():
    assert 'return unchecked((int)(@values.@Length));'in array_ir('00200128020c0b')['source'] or '@values.@Length'in array_ir('00200128020c0b')['source']
    r=array_ir('002001200241027'+'46a2802100b')
    assert re.search(r'= @values\[unchecked\(\(int\)\(@i\)\)\];',r['source']) and any(o['kind']=='array-element-address'and o['factor']==4 for o in r['stateIR']['operations'])
    assert '@values[2]'in array_ir('00200128021'+'80b')['source']
    store=array_ir('0020012002410274'+'6a4105360210'+'0b',VOID)['source']
    assert re.search(r'@values\[unchecked\(\(int\)\(@i\)\)\] = unchecked\(\(int\)\(5\)\);',store)
    with pytest.raises(ValueError,match='element size'):array_ir('002001200241017'+'46a2802100b')
    with pytest.raises(ValueError):array_ir('002001280212'+'0b')
    with pytest.raises(ValueError):array_ir('00200141053602'+'0c0b',VOID)
    with pytest.raises(ValueError,match='element type unavailable'):lower(bytes.fromhex('002001200241027'+'46a2802100b'),{},[INTS,INDEX],INT,object_abi=True)


def test_by_ref_arguments_are_exact_writable_field_locations():
    bump=dict(metadataMethodIndex=40,name='Bump',owner='Game.Util',static=True,parameters=[dict(INT,byRef='ref')],result=VOID,evidence={})
    fields={8:field('int','int','Count','int'),12:field('float','float','Scale','float')}
    r=object_ir('00'+'200041086a'+'41001006'+'0b',fields,calls={('direct',6,0):bump})
    assert 'Game.Util.@Bump(ref this.@Count);'in r['source'] and 8 in r['fields']
    out=dict(bump,parameters=[dict(INT,byRef='out')])
    assert 'out this.@Count'in object_ir('00'+'200041086a'+'41001006'+'0b',fields,calls={('direct',6,0):out})['source']
    with pytest.raises(ValueError,match='type differs'):object_ir('00'+'2000410c6a'+'41001006'+'0b',fields,calls={('direct',6,0):bump})
    with pytest.raises(ValueError,match='not a proven field address'):object_ir('00'+'2000'+'41001006'+'0b',fields,calls={('direct',6,0):bump})


def test_virtual_and_interface_invokers_bind_by_static_type_and_slot():
    invokers={('direct',9,0):dict(kind='virtual',arguments=[],results=[],structReturn=False,evidence={}),
              ('direct',10,0):dict(kind='interface',arguments=[0x7f],results=[],structReturn=False,evidence={})}
    seen=[]
    def target(info,ti,slot):
        seen.append((info['kind'],ti,slot))
        if info['kind']=='virtual' and (ti,slot)==(12,5):return dict(metadataMethodIndex=50,name='Refresh',owner='Game.Thing',static=False,parameters=[],result=VOID,evidence={},invoker='virtual',receiverIdentity='owner',receiverTypeIndex=12)
        if info['kind']=='interface' and (ti,slot)==(12,2):return dict(metadataMethodIndex=51,name='Use',owner='Game.Thing',static=False,parameters=[INT],result=VOID,evidence={},invoker='interface',receiverIdentity='18:12',receiverTypeIndex=12)
        raise ValueError('Object IR virtual call: no virtual declaration occupies the slot')
    options=dict(invoker=invokers.get,virtual_target=target)
    fields={8:field('reference','18:12','Item','Game.Thing')}
    r=object_ir('00'+'41052000'+'1009'+'0b',fields,**options)
    assert 'this.@Refresh();'in r['source'] and seen==[('virtual',12,5)]
    r=object_ir('00'+'4102'+'41e400280200'+'2000280208'+'4107'+'100a'+'0b',fields,**options)
    assert re.search(r'var (greaStateValue\d+) = this\.@Item;\n\1\.@Use\(unchecked\(\(int\)\(7\)\)\);',r['source'])
    with pytest.raises(ValueError,match='slot is not constant'):object_ir('00'+'2000280208'+'2000'+'1009'+'0b',{8:field('int','int','N','int')},**options)
    with pytest.raises(ValueError,match='occupies'):object_ir('00'+'41062000'+'1009'+'0b',fields,**options)


def test_inaccessible_field_read_binds_unique_inlined_accessor():
    fields={8:dict(field('reference','18:30','Other','Game.Other'),typeDefinitionIndex=30)}
    accessor=dict(INT,target='Count',inlinedAccessor=dict(metadataMethodIndex=77,segmentSha256='a'*64,functionIndex=3,sha256='b'*64))
    reader=lambda ti,offset,op,align:accessor if (ti,offset,op,align)==(30,16,0x28,2) else None
    layout=lambda ti,owner=None:{}
    r=lower(bytes.fromhex('00'+'2000280208'+'280210'+'0b'),fields,[],INT,object_abi=True,reference_layout=layout,inlined_read=reader)
    assert re.search(r'var (greaStateValue\d+) = this\.@Other;\nvar (greaStateValue\d+) = \1\.@Count;\nreturn \2;',r['source'])
    assert 77 in r['dependenciesNotClaimedRestored'] and any(o['kind']=='inlined-accessor'for o in r['stateIR']['operations'])
    with pytest.raises(ValueError,match='Unproved source field offset'):
        lower(bytes.fromhex('00'+'2000280208'+'280214'+'0b'),fields,[],INT,object_abi=True,reference_layout=layout,inlined_read=reader)
    with pytest.raises(ValueError):   # stores never become accessor calls
        lower(bytes.fromhex('00'+'2000280208'+'4101360210'+'0b'),fields,[],VOID,object_abi=True,reference_layout=layout,inlined_read=reader)


def test_delegate_constructor_becomes_method_group_creation():
    ctor=dict(metadataMethodIndex=60,name='.ctor',owner='Game.Thing',static=False,parameters=[dict(identity='object',storage='reference',type='object'),dict(identity='method-pointer',storage='method-pointer',type='System.IntPtr')],
              result=VOID,evidence={},constructor=True,delegateConstructor=True,receiverIdentity='18:12',receiverTypeIndex=12,methodInfoUnused=True)
    groups={70:dict(metadataMethodIndex=70,name='OnTick',static=False,owner='Game.Thing',declaringType=12,virtual=False,sealed=False),
            71:dict(metadataMethodIndex=71,name='Tick',static=True,owner='Game.Util',declaringType=13,virtual=False,sealed=False),
            72:dict(metadataMethodIndex=72,name='Run',static=False,owner='Game.Thing',declaringType=12,virtual=True,sealed=False)}
    def group(mi):
        return groups[mi]
    resolve=lambda a:dict(kind='type-info',type=THING)if a==100 else dict(kind='method-definition',metadataMethodIndex={200:70,201:71,202:72}[a])
    options=dict(calls={('direct',6,0):ctor},allocators={('direct',5,0):dict(sourceHelper=HELPER)},allocation_facts=lambda ti:dict(valueType=False,abstract=False,generic=False),method_group=group,resolve=resolve)
    fields={8:field('reference','18:12','Item','Game.Thing')}
    body=lambda receiver,method:'01017f'+'41e40028020010052202'+receiver+'41'+method+'280200'+'41001006'+'200020023602080b'
    r=object_ir(body('2000','c801'),fields,**options)
    assert 'new Game.Thing(this.@OnTick)'in r['source'] and 70 in r['dependenciesNotClaimedRestored']
    assert 'new Game.Thing(Game.Util.@Tick)'in object_ir(body('4100','c901'),fields,**options)['source']
    with pytest.raises(ValueError,match='has a receiver'):object_ir(body('2000','c901'),fields,**options)
    with pytest.raises(ValueError,match='base proof'):object_ir(body('2000','ca01'),fields,**options)


def test_integral_reinterpretation_and_implicit_reference_upcasts():
    fields={8:field('int','int','Count','int'),12:field('enum','18:40','Mode','Game.Mode'),16:field('uint','uint','Mask','uint'),
            20:field('reference','object','Boxed','object'),24:dict(field('reference','18:50','Sink','Game.ISink'),interface=True,typeDefinitionIndex=50),
            28:dict(field('reference','18:60','Base','Game.Base'),typeDefinitionIndex=60)}
    flag=dict(name='flag',identity='bool',storage='bool',type='bool')
    other=dict(name='other',identity='18:70',storage='reference',type='Game.Derived',typeDefinitionIndex=70)
    ir=lambda body,**kw:lower(bytes.fromhex(body),fields,[flag,other],VOID,object_abi=True,receiver_compatible=lambda a,b:a==70 and b in (50,60),**kw)['source']
    assert re.search(r'this\.@Count = unchecked\(\(int\)\(unchecked\(\(int\)\(greaStateValue\d+\)\)\)\);',ir('00'+'2000'+'200028020c'+'360208'+'0b'))
    assert 'this.@Mask = unchecked((uint)((@flag ? 1 : 0)));'in ir('00'+'2000'+'2001'+'360210'+'0b')
    assert 'this.@Boxed = @other;'in ir('00'+'2000'+'2002'+'360214'+'0b')
    assert 'this.@Sink = @other;'in ir('00'+'2000'+'2002'+'360218'+'0b')
    assert 'this.@Base = @other;'in ir('00'+'2000'+'2002'+'36021c'+'0b')
    with pytest.raises(ValueError,match='identities differ'):
        lower(bytes.fromhex('00'+'2000'+'2002'+'36021c'+'0b'),fields,[flag,other],VOID,object_abi=True,receiver_compatible=lambda a,b:False)


def test_managed_reference_fields_are_assignable_but_value_copies_are_not():
    other=dict(name='other',identity='18:70',storage='reference',type='Game.Other',typeDefinitionIndex=70)
    point=dict(name='point',identity='17:80',storage='struct',type='Game.Point',typeDefinitionIndex=80,components={0:field('int','int','X','int')})
    layout=lambda ti,owner=None:{8:field('int','int','Count','int')}if ti==70 else{}
    r=lower(bytes.fromhex('00'+'2001'+'4101'+'360208'+'0b'),{},[other],VOID,object_abi=True,reference_layout=layout)
    assert '@other.@Count = unchecked((int)(1));'in r['source']
    with pytest.raises(ValueError):lower(bytes.fromhex('00'+'2001'+'4101'+'360200'+'0b'),{},[point],VOID,object_abi=True,reference_layout=layout)


def test_inlined_empty_constructor_and_later_explicit_constructor():
    empty=dict(metadataMethodIndex=30,identity='18:12',evidence={})
    ctor=dict(metadataMethodIndex=31,name='.ctor',owner='Game.Thing',static=False,parameters=[INT],result=VOID,evidence={},constructor=True,receiverIdentity='18:12',receiverTypeIndex=12,methodInfoUnused=True)
    options=dict(calls={('direct',6,0):ctor},allocators={('direct',5,0):dict(sourceHelper=HELPER)},allocation_facts=lambda ti:dict(valueType=False,abstract=False,generic=False),trivial_constructor=lambda ti:empty if ti==12 else None)
    fields={8:field('reference','18:12','Item','Game.Thing')}
    r=object_ir('00'+'2000'+'41e400280200'+'1005'+'360208'+'0b',fields,**options)   # this.Item = new Thing() (ctor inlined away)
    assert re.search(r'var (greaObject\d+) = new Game\.Thing\(\);\nthis\.@Item = \1;',r['source']) and 30 in r['dependenciesNotClaimedRestored']
    r=object_ir('01017f'+'41e40028020010052202'+'410741001006'+'200020023602080b',fields,**options)   # explicit Thing(7)
    assert 'new Game.Thing(unchecked((int)(7)))'in r['source'] and 'new Game.Thing();'not in r['source']


def test_closed_generic_allocation_binds_constructor_by_method_spec():
    box=dict(name='Game.Box`1<int>',definition=dict(name='Game.Box`1',typeDefinitionIndex=20),arguments=[dict(name='int')])
    usage=dict(kind='generic-method',metadataMethodIndex=90,methodSpecIndex=5,classArguments=[dict(name='int')],methodArguments=[])
    resolve=lambda a:dict(kind='type-info',type=box)if a==100 else usage
    ctor=dict(metadataMethodIndex=90,name='.ctor',owner='Game.Box<int>',static=False,parameters=[],result=VOID,receiverTypeName='Game.Box<int>',receiverTypeIndex=20,
              genericSpecification=dict(methodSpecIndex=5,classArguments=['int'],methodArguments=[]),evidence={},constructor=True)
    facts=lambda ti:dict(valueType=False,abstract=False,generic=ti==20)
    options=dict(resolve=resolve,generic_calls=lambda key,u:ctor if key==('direct',6,0) else None,allocators={('direct',5,0):dict(sourceHelper=HELPER)},allocation_facts=facts)
    fields={8:field('reference','21:999','Items','Game.Box<int>')}
    body='01017f'+'41e40028020010052102'+'2002'+'41c801280200'+'1006'+'200020023602080b'
    r=object_ir(body,fields,**options)
    assert re.search(r'var (greaObject\d+) = new Game\.Box<int>\(\);\n(var \w+ = \1;\n)*this\.@Items = \w+;',r['source'])
    other=dict(ctor,receiverTypeName='Game.Box<long>')
    with pytest.raises(ValueError,match='constructor type differs'):object_ir(body,fields,**dict(options,generic_calls=lambda key,u:other))
    with pytest.raises(ValueError,match='not a concrete class'):object_ir(body,fields,**dict(options,allocation_facts=lambda ti:dict(valueType=False,abstract=True,generic=True)))


def test_generic_instance_reads_bind_shared_inlined_accessor():
    items=dict(field('reference','21:900','Items','System.Collections.Generic.List<Game.Foo>'),genericDefinitionIndex=20,genericArguments=[dict(name='Game.Foo',typeDefinitionIndex=31)])
    count=dict(INT,target='Count',inlinedAccessor=dict(metadataMethodIndex=88,segmentSha256='a'*64,functionIndex=4,sha256='b'*64,genericClassArguments=['Game.Foo']))
    calls=[]
    def reader(ti,offset,op,align,generic=None):
        calls.append((ti,offset,generic and generic[0]))
        return count if generic and generic[0]==20 and offset==12 else None
    r=lower(bytes.fromhex('00'+'2000280208'+'28020c'+'0b'),{8:items},[],INT,object_abi=True,inlined_read=reader)
    assert re.search(r'var (greaStateValue\d+) = this\.@Items;\nvar (greaStateValue\d+) = \1\.@Count;\nreturn \2;',r['source']) and calls==[(None,12,20)]
    with pytest.raises(ValueError,match='lacks proved layout'):lower(bytes.fromhex('00'+'2000280208'+'280210'+'0b'),{8:items},[],INT,object_abi=True,inlined_read=reader)


def test_runtime_delegate_constructor_binds_by_fresh_object_only():
    ctor=dict(metadataMethodIndex=60,name='.ctor',owner='Game.Thing',static=False,parameters=[dict(identity='object',storage='reference',type='object'),dict(identity='method-pointer',storage='method-pointer',type='System.IntPtr')],
              result=VOID,evidence={},constructor=True,delegateConstructor=True,receiverIdentity='18:12',receiverTypeIndex=12)
    resolve=lambda a:dict(kind='type-info',type=THING)if a==100 else dict(kind='method-definition',metadataMethodIndex=70)
    group=lambda mi:dict(metadataMethodIndex=70,name='OnTick',static=False,owner='Game.Thing',declaringType=12,virtual=False,sealed=False)
    options=dict(calls={},allocators={('direct',5,0):dict(sourceHelper=HELPER)},allocation_facts=lambda ti:dict(valueType=False,abstract=False,generic=False),
                 method_group=group,resolve=resolve,generic_constructor=lambda key,d,a:ctor if key==('direct',7,0) and d==12 else None)
    fields={8:field('reference','18:12','Item','Game.Thing')}
    r=object_ir('01017f'+'41e40028020010052102'+'2002'+'2000'+'41c801280200'+'4100'+'1007'+'200020023602080b',fields,**options)
    assert 'new Game.Thing(this.@OnTick)'in r['source']
    # A 4-argument call whose receiver slot is not the fresh object is never the constructor.
    with pytest.raises(ValueError):object_ir('01017f'+'41e40028020010052102'+'2000'+'2000'+'41c801280200'+'4100'+'1007'+'200020023602080b',fields,**options)


def test_reviewed_array_store_check_and_isinst():
    checks={('direct',8,0):dict(kind='array-store-check',sourceHelper=HELPER),('direct',9,0):dict(kind='isinst',sourceHelper=HELPER)}
    things=dict(name='items',identity='29:5',storage='reference',type='Game.Thing[]')
    other=dict(name='other',identity='object',storage='reference',type='object')
    facts=lambda ti:dict(valueType=False,abstract=False,generic=False)
    ir=lambda body,result=VOID:lower(bytes.fromhex(body),{},[things,other],result,object_abi=True,runtime_check=checks.get,resolve_usage=lambda a:dict(kind='type-info',type=THING),
                                     static_fields=lambda ti:None,allocation_facts=facts,owner_index=99,array_element=lambda n:dict(identity='18:12',storage='reference',type='Game.Thing'),receiver_compatible=lambda a,b:a==b)
    # check(items, other); items[0] = other as Thing
    r=ir('00'+'20012002'+'1008'+'2001'+'2002'+'41e400280200'+'1009'+'360210'+'0b')
    assert re.search(r'var (greaStateValue\d+) = @other as Game\.Thing;\n@items\[0\] = \1;',r['source']) and {'array-store-check','isinst'}<={o['kind']for o in r['stateIR']['operations']}
    with pytest.raises(ValueError,match='value type'):lower(bytes.fromhex('00'+'2002'+'41e400280200'+'1009'+'1a0b'),{},[things,other],VOID,object_abi=True,runtime_check=checks.get,resolve_usage=lambda a:dict(kind='type-info',type=THING),static_fields=lambda ti:None,allocation_facts=lambda ti:dict(valueType=True,abstract=False,generic=False))


def test_string_length_and_chars_are_read_only_indexers():
    text=dict(name='text',identity='string',storage='reference',type='string')
    ir=lambda body,result:lower(bytes.fromhex(body),{},[text,INDEX],result,object_abi=True)['source']
    assert '@text.@Length'in ir('00'+'2001'+'280208'+'0b',INT)
    assert re.search(r'= @text\[unchecked\(\(int\)\(@i\)\)\];',ir('00'+'2001'+'2002410174'+'6a'+'2f010c'+'0b',dict(identity='char',storage='char',type='char')))
    with pytest.raises(ValueError):ir('00'+'2001'+'2002410174'+'6a'+'4141'+'3b010c'+'0b',VOID)


def test_dispatch_register_writes_before_call_indirect_are_transparent():
    from grea.recovery.code.wasm.wasm_state_frames import strip_dispatch_register
    code=[(0x41,0),(0x41,26800),(0x24,3),(0x41,26800),(0x11,2,0),(0x20,1),(0x24,3),(0x23,3),(0x11,0,0),(0x0b,)]
    assert strip_dispatch_register(code)==[(0x41,0),(0x41,26800),(0x11,2,0),(0x20,1),(0x11,0,0),(0x0b,)]
    kept=[(0x20,1),(0x24,3),(0x20,2),(0x0b,)]   # a real write stays visible
    assert strip_dispatch_register(kept)==kept
    mixed=[(0x41,7),(0x24,3),(0x41,7),(0x11,0,0),(0x23,3),(0x1a,),(0x0b,)]
    assert strip_dispatch_register(mixed)==mixed


def test_inlined_generic_forwarder_through_rgctx_becomes_call_to_inlined_method():
    box=dict(name='Game.Box`1<int>',definition=dict(name='Game.Box`1',typeDefinitionIndex=20),arguments=[dict(name='int')])
    usage=dict(kind='generic-method',metadataMethodIndex=90,methodSpecIndex=5,classArguments=[dict(name='int')],methodArguments=[])
    resolve=lambda a:dict(kind='type-info',type=box)if a==100 else usage
    ctor=dict(metadataMethodIndex=90,name='.ctor',owner='Game.Box<int>',static=False,parameters=[],result=VOID,receiverTypeName='Game.Box<int>',receiverTypeIndex=20,
              genericSpecification=dict(methodSpecIndex=5,classArguments=['int'],methodArguments=[]),evidence={},constructor=True)
    seen=[]
    def rgctx(u,at,n,sig):
        seen.append((u['metadataMethodIndex'],at,n))
        return dict(target=ctor,pushes=[('param',0),('const',0),('const',0)],parameters=1,evidence={})
    options=dict(resolve=resolve,allocators={('direct',5,0):dict(sourceHelper=HELPER)},allocation_facts=lambda ti:dict(valueType=False,abstract=False,generic=ti==20),
                 rgctx_call=rgctx,call_signatures={3:dict(params=[0x7f]*4,results=[])})
    fields={8:field('reference','21:999','Items','Game.Box<int>')}
    chain='2003'+'280210'+'2802e000'+'280200'
    body=lambda consts:'01027f'+'41e40028020010052102'+'41c8012802002103'+'2002'+consts+chain+chain+'280204'+'110300'+'200020023602080b'
    r=object_ir(body('41004100'),fields,**options)
    assert re.search(r'var (greaObject\d+) = new Game\.Box<int>\(\);',r['source']) and seen==[(90,0,3)]
    assert any(o['kind']=='inlined-generic-forwarder'for o in r['stateIR']['operations'])
    with pytest.raises(ValueError,match='forwarded constant differs'):object_ir(body('41014100'),fields,**options)


def test_folded_callee_is_selected_only_by_a_deciding_receiver_type():
    a=dict(metadataMethodIndex=31,name='Refresh',owner='Game.Thing',static=False,parameters=[],result=VOID,evidence={},receiverIdentity='owner',receiverTypeIndex=12)
    b=dict(a,metadataMethodIndex=32,name='Reset',owner='Game.Other',receiverIdentity='18:30',receiverTypeIndex=30)
    folded={('direct',6,0):dict(foldedCandidates=[a,b],foldedIdentities=2)}
    body='00'+'2000'+'4100'+'10060b'
    run=lambda compat,calls=folded:lower(bytes.fromhex(body),{},[],VOID,object_abi=True,calls=calls,owner_index=12,owner_type='Game.Thing',receiver_compatible=compat)
    r=run(lambda x,y:x==y)
    assert 'this.@Refresh();'in r['source'] and any(o['kind']=='folded-callee-selected-by-types'for o in r['stateIR']['operations'])
    with pytest.raises(ValueError,match='types admit 2'):run(lambda x,y:True)
    statics={('direct',6,0):dict(foldedCandidates=[dict(a,static=True),dict(b,static=True)],foldedIdentities=2)}
    with pytest.raises(ValueError,match='shared by several methods'):lower(bytes.fromhex('00'+'4100'+'10060b'),{},[],VOID,object_abi=True,calls=statics,owner_index=12,receiver_compatible=lambda x,y:x==y)


def test_folded_hiding_declarations_bind_most_derived():
    base=dict(metadataMethodIndex=41,name='IsOpen',owner='Game.Base',static=False,parameters=[],result=dict(INT),evidence={},receiverIdentity='18:30',receiverTypeIndex=30)
    own=dict(base,metadataMethodIndex=42,owner='Game.Thing',receiverIdentity='owner',receiverTypeIndex=12)
    calls={('direct',6,0):dict(foldedCandidates=[base,own],foldedIdentities=2)}
    compat=lambda a,b:a==b or (a,b)==(12,30)
    r=lower(bytes.fromhex('00'+'2000'+'4100'+'10060b'),{},[],INT,object_abi=True,calls=calls,owner_index=12,receiver_compatible=compat)
    assert next(o for o in r['stateIR']['operations']if o['kind']=='folded-callee-selected-by-types')['metadataMethodIndex']==42
    renamed={('direct',6,0):dict(foldedCandidates=[dict(base,name='IsClosed'),own],foldedIdentities=2)}
    with pytest.raises(ValueError,match='types admit 2'):lower(bytes.fromhex('00'+'2000'+'4100'+'10060b'),{},[],INT,object_abi=True,calls=renamed,owner_index=12,receiver_compatible=compat)


def test_folded_static_and_instance_identities_are_decided_by_argument_types():
    inst=dict(metadataMethodIndex=51,name='Apply',owner='Game.Other',static=False,parameters=[INT],result=VOID,evidence={},receiverIdentity='18:30',receiverTypeIndex=30)
    stat=dict(metadataMethodIndex=52,name='Use',owner='Game.Util',static=True,parameters=[dict(identity='18:12',storage='reference',type='Game.Thing',typeDefinitionIndex=12),INT],result=VOID,evidence={})
    calls={('direct',6,0):dict(foldedCandidates=[inst,stat],foldedIdentities=2)}
    r=lower(bytes.fromhex('00'+'2000'+'4107'+'4100'+'10060b'),{},[],VOID,object_abi=True,calls=calls,owner_index=12,owner_type='Game.Thing',receiver_compatible=lambda a,b:a==b)
    assert 'Game.Util.@Use(this, unchecked((int)(7)));'in r['source']


def test_leading_parameterless_base_constructor_is_implicit():
    base=dict(metadataMethodIndex=61,name='.ctor',owner='Game.Base',static=False,parameters=[],result=VOID,evidence={},constructor=True,receiverIdentity='18:30',receiverTypeIndex=30,methodInfoUnused=True)
    fields={8:field('int','int','Count','int')}
    run=lambda body,**kw:lower(bytes.fromhex(body),fields,[],VOID,object_abi=True,calls={('direct',6,0):base},owner_index=12,receiver_compatible=lambda a,b:(a,b)in((12,30),(12,12)),**kw)
    r=run('00'+'2000'+'4100'+'1006'+'2000'+'4101'+'360208'+'0b',base_constructor_of=30)
    assert r['source'].strip()=='this.@Count = unchecked((int)(1));' and any(o['kind']=='implicit-base-constructor'for o in r['stateIR']['operations'])
    with pytest.raises(ValueError,match='follows other effects'):run('00'+'2000'+'4101'+'360208'+'2000'+'4100'+'1006'+'0b',base_constructor_of=30)
    with pytest.raises(ValueError,match='outside a pending allocation'):run('00'+'2000'+'4100'+'1006'+'0b')


def test_statements_before_base_constructor_become_field_initializers():
    base=dict(metadataMethodIndex=61,name='.ctor',owner='Game.Base',static=False,parameters=[],result=VOID,evidence={},constructor=True,receiverIdentity='18:30',receiverTypeIndex=30,methodInfoUnused=True)
    fields={8:field('int','int','Count','int'),12:field('int','int','Limit','int')}
    run=lambda body,**kw:lower(bytes.fromhex(body),fields,[dict(name='n',identity='int',storage='int',type='int')],VOID,object_abi=True,calls={('direct',6,0):base},owner_index=12,receiver_compatible=lambda a,b:True,base_constructor_of=30,**kw)
    # this.Count = 5; base(); this.Limit = n
    body='00'+'2000'+'4105'+'360208'+'2000'+'4100'+'1006'+'2000'+'2001'+'36020c'+'0b'
    r=run(body,field_initializers_allowed=True)
    assert r['fieldInitializers']==[dict(name='Count',expression='unchecked((int)(5))')] and r['constructorBody'].strip()=='this.@Limit = @n;'
    with pytest.raises(ValueError,match='follows other effects'):run(body)
    # an initializer reading a parameter is not a C# field initializer
    with pytest.raises(ValueError,match='parameter'):run('00'+'2000'+'2001'+'360208'+'2000'+'4100'+'1006'+'0b',field_initializers_allowed=True)


def test_diagnostic_mode_records_every_root_cause_and_skips_cascades():
    fields={8:field('int','int','Count','int')}
    sigs={7:dict(params=[0x7f],results=[0x7f]),9:dict(params=[0x7f],results=[])}
    run=lambda body:lower(bytes.fromhex(body),fields,[],VOID,object_abi=True,diagnostic=True,function_signature=sigs.get)
    # two independent unbound calls: both are root causes
    r=run('00'+'4100'+'1007'+'1a'+'4100'+'1009'+'0b')
    assert r['kind']=='diagnostic' and len(r['blockers'])==2
    # unbound call result used as a field receiver: one root cause, the field use is a cascade
    r=run('00'+'4100'+'1007'+'280208'+'1a'+'0b')
    assert [b['reason'][:40]for b in r['blockers']]==['State IR call target is not uniquely bou']
    # opaque integers keep flowing through arithmetic and stores without new blockers
    r=run('00'+'2000'+'4100'+'1007'+'410174'+'360208'+'0b')
    assert len(r['blockers'])==1


def test_diagnostics_retry_structural_gaps_in_general_control_flow():
    # loop with an unbound call inside: the structured pass cannot shape the loop; general mode reports the call
    sigs={7:dict(params=[0x7f],results=[])}
    body='01017f'+'0340'+'4100'+'1007'+'2002'+'0d00'+'0b'+'0b'
    r=lower(bytes.fromhex(body),{},[],VOID,object_abi=True,diagnostic=True,function_signature=sigs.get)
    assert [b['reason'][:24]for b in r['blockers']]==['State IR call target is ']


def test_remaining_numeric_instructions_have_exact_csharp_forms():
    fields={8:field('int','int','Count','int'),16:field('double','double','Ratio','double'),12:field('float','float','Scale','float')}
    a=dict(name='a',identity='int',storage='int',type='int');b=dict(a,name='b')
    run=lambda body,result=VOID:lower(bytes.fromhex(body),fields,[a,b],result,object_abi=True)['source']
    assert '(unchecked((int)(@a)) / unchecked((int)(@b)))'in run('00'+'2000'+'20012002'+'6d'+'360208'+'0b')
    assert 'unchecked((uint)(unchecked((int)(@a)))) % unchecked((uint)(unchecked((int)(@b))))'in run('00'+'2000'+'20012002'+'70'+'360208'+'0b')
    # this.Ratio = (double)this.Count * 2.0 ; f64 const, convert, mul, store
    src=run('00'+'2000'+'2000280208'+'b7'+'440000000000000040'+'a2'+'390310'+'0b')
    assert re.search(r'this\.@Ratio = \(\(\(double\)unchecked\(\(int\)\(greaStateValue\d+\)\)\) \* System\.BitConverter\.Int64BitsToDouble',src)
    assert 'System.MathF.Floor('in run('00'+'2000'+'20002a020c'+'8e'+'38020c'+'0b')
    assert 'System.BitConverter.SingleToInt32Bits('in run('00'+'2000'+'20002a020c'+'bc'+'360208'+'0b')
    # f64 local of the object ABI
    assert 'double greaLocal4 = 0d;'in lower(bytes.fromhex('01017c'+'2000'+'2004'+'390310'+'0b'),fields,[a,b],VOID,object_abi=True)['source']


def test_struct_field_members_are_addressed_through_the_value_layout():
    pos=dict(field('struct','17:80','Pos','Game.Point'),typeDefinitionIndex=80)
    inner={0:field('int','int','X','int'),4:field('int','int','Y','int')}
    fields={8:pos,16:field('int','int','Count','int')}
    run=lambda body:lower(bytes.fromhex(body),fields,[],VOID,object_abi=True,value_layout=lambda ti:inner if ti==80 else None)['source']
    src=run('00'+'2000'+'200028020c'+'360210'+'0b')   # this.Count = this.Pos.Y
    assert re.search(r'var (greaStateValue\d+) = this\.@Pos\.@Y;\nthis\.@Count = \1;',src)
    assert 'this.@Pos.@X = unchecked((int)(3));'in run('00'+'2000'+'4103'+'360208'+'0b')
    with pytest.raises(ValueError):run('00'+'2000'+'280214'+'1a'+'0b')


def test_struct_descent_never_skips_a_nearer_field():
    pos=dict(field('struct','17:80','Pos','Game.Point'),typeDefinitionIndex=80)
    inner={0:field('int','int','X','int'),4:field('int','int','Y','int'),12:field('int','int','Z','int')}
    fields={8:pos,16:field('int','int','Count','int')}
    with pytest.raises(ValueError):lower(bytes.fromhex('00'+'2000'+'280214'+'1a'+'0b'),fields,[],VOID,object_abi=True,value_layout=lambda ti:inner)


def test_type_token_through_get_type_from_handle_is_typeof():
    get_type=dict(metadataMethodIndex=70,name='GetTypeFromHandle',owner='System.Type',static=True,parameters=[dict(identity='type-handle',storage='type-handle',type='System.RuntimeTypeHandle')],
                  result=dict(identity='18:5',storage='reference',type='System.Type'),evidence={},typeofCall=True,methodInfoUnused=True)
    resolve=lambda a:dict(kind='il2cpp-type',type=dict(name='Game.Thing'))
    fields={8:field('reference','18:5','Kind','System.Type')}
    r=lower(bytes.fromhex('00'+'2000'+'41e400280200'+'4100'+'1006'+'360208'+'0b'),fields,[],VOID,object_abi=True,resolve_usage=resolve,calls={('direct',6,0):get_type})
    assert re.search(r'var (greaStateValue\d+) = typeof\(Game\.Thing\);\nthis\.@Kind = \1;',r['source'])


def test_inaccessible_field_store_binds_unique_inlined_property_setter():
    fields={8:dict(field('reference','18:30','Other','Game.Other'),typeDefinitionIndex=30)}
    setter=dict(INT,target='Count',inlinedAccessor=dict(metadataMethodIndex=78,segmentSha256='a'*64,functionIndex=3,sha256='b'*64,accessorKind='setter'))
    writer=lambda ti,offset,op,align:setter if (ti,offset,op)==(30,16,0x36) else None
    r=lower(bytes.fromhex('00'+'2000280208'+'4105'+'360210'+'0b'),fields,[],VOID,object_abi=True,reference_layout=lambda ti,owner=None:{},inlined_write=writer)
    assert re.search(r'greaStateValue\d+\.@Count = unchecked\(\(int\)\(5\)\);',r['source']) and 78 in r['dependenciesNotClaimedRestored']
    with pytest.raises(ValueError,match='Unproved source field offset'):
        lower(bytes.fromhex('00'+'2000280208'+'4105'+'360214'+'0b'),fields,[],VOID,object_abi=True,reference_layout=lambda ti,owner=None:{},inlined_write=writer)


def test_metadata_guard_after_hoisted_constant_local_initialization():
    fields={12:field('int','int','Count','int')}
    guard='41e4002d0000450440'+'41c8011009'+'41e40041013a00000b'
    options=dict(object_abi=True,initializer=dict(kind='direct',index=9,typeIndex=0),resolve_usage=lambda _:dict(kind='method-definition',metadataMethodIndex=1))
    r=lower(bytes.fromhex('01017f'+'41002102'+guard+'2000'+'2002'+'36020c'+'0b'),fields,[],VOID,**options)
    assert len(r['stateIR']['metadataInitializers'])==1 and 'this.@Count ='in r['source']


def test_reviewed_get_type_is_object_get_type():
    checks={('direct',9,0):dict(kind='get-type',sourceHelper=HELPER)}
    fields={8:field('reference','18:5','Kind','System.Type'),12:field('reference','object','Item','object')}
    r=lower(bytes.fromhex('00'+'2000'+'200028020c'+'1009'+'360208'+'0b'),fields,[],VOID,object_abi=True,runtime_check=checks.get,system_type_index=5)
    assert re.search(r'var (greaStateValue\d+) = greaStateValue\d+\.GetType\(\);\nthis\.@Kind = \1;',r['source'])


def test_out_argument_into_scratch_frame_is_a_typed_local():
    get=dict(metadataMethodIndex=81,name='TryGet',owner='Game.Util',static=True,parameters=[dict(INT,byRef='out')],result=dict(identity='bool',storage='bool',type='bool'),evidence={})
    fields={8:field('int','int','Count','int')}
    body='01017f'+'23004110'+'6b2202'+'2400'+'200241046a'+'4100'+'1006'+'1a'+'2000'+'2002280204'+'360208'+'20024110'+'6a2400'+'0b'
    r=lower(bytes.fromhex(body),fields,[],VOID,object_abi=True,calls={('direct',6,0):get})
    assert 'int greaSlot4 = default;'in r['source'] and 'Game.Util.@TryGet(out greaSlot4)'in r['source'] and re.search(r'= greaSlot4;\nthis\.@Count = ',r['source'])
    # `ref` needs the slot written first
    ref=dict(get,parameters=[dict(INT,byRef='ref')])
    with pytest.raises(ValueError,match='before definite write'):lower(bytes.fromhex(body),fields,[],VOID,object_abi=True,calls={('direct',6,0):ref})


def test_reviewed_box_of_typed_frame_local_and_field():
    checks={('direct',9,0):dict(kind='box',sourceHelper=HELPER)}
    fields={8:field('reference','object','Boxed','object'),12:field('int','int','Count','int')}
    n=dict(name='n',identity='int',storage='int',type='int')
    opts=dict(object_abi=True,runtime_check=checks.get,resolve_usage=lambda a:dict(kind='type-info',type=dict(name='int',typeDefinitionIndex=12)),static_fields=lambda ti:None,value_descriptor=lambda ti:dict(INT)if ti==12 else None)
    # frame+4 = n; this.Boxed = Box(int, frame+4)
    body='01017f'+'23004110'+'6b2202'+'2400'+'2002'+'2001'+'360204'+'2000'+'41e400280200'+'200241046a'+'1009'+'360208'+'20024110'+'6a2400'+'0b'
    r=lower(bytes.fromhex(body),fields,[n],VOID,**opts)
    assert 'int greaSlot4 = default;'in r['source'] and 'greaSlot4 = @n;'in r['source'] and re.search(r'var (greaStateValue\d+) = \(object\)greaSlot4;\nthis\.@Boxed = \1;',r['source'])
    # field location: this.Boxed = Box(int, &this.Count)
    r=lower(bytes.fromhex('00'+'2000'+'41e400280200'+'2000410c6a'+'1009'+'360208'+'0b'),fields,[n],VOID,**opts)
    assert '(object)this.@Count'in r['source']


def test_select_with_null_reference_and_float_operands():
    fields={8:dict(field('reference','18:12','Item','Game.Thing'),typeDefinitionIndex=12),12:field('float','float','Scale','float')}
    flag=dict(name='flag',identity='bool',storage='bool',type='bool')
    src=lower(bytes.fromhex('00'+'2000'+'2000280208'+'4100'+'2001'+'1b'+'360208'+'0b'),fields,[flag],VOID,object_abi=True)['source']
    assert re.search(r'= @flag \? greaStateValue\d+ : \(Game\.Thing\)null;',src)
    src=lower(bytes.fromhex('00'+'2000'+'20002a020c'+'430000803f'+'2001'+'1b'+'38020c'+'0b'),fields,[flag],VOID,object_abi=True)['source']
    assert 'this.@Scale = 'in src


def test_value_type_method_receiver_is_the_local_or_field():
    to_string=dict(metadataMethodIndex=90,name='ToString',owner='System.Int32',static=False,parameters=[],result=dict(identity='string',storage='reference',type='string'),evidence={},receiverIdentity='int',receiverTypeIndex=50)
    fields={8:field('reference','string','Name','string'),12:field('int','int','Count','int')}
    n=dict(name='n',identity='int',storage='int',type='int')
    opts=dict(object_abi=True,calls={('direct',6,0):to_string},value_descriptor=lambda ti:dict(INT)if ti==50 else None)
    body='01017f'+'23004110'+'6b2202'+'2400'+'2002'+'2001'+'360204'+'2000'+'200241046a'+'4100'+'1006'+'360208'+'20024110'+'6a2400'+'0b'
    assert re.search(r'= greaSlot4\.@ToString\(\);',lower(bytes.fromhex(body),fields,[n],VOID,**opts)['source'])
    src=lower(bytes.fromhex('00'+'2000'+'2000410c6a'+'4100'+'1006'+'360208'+'0b'),fields,[n],VOID,**opts)['source']
    assert 'this.@Count.@ToString()'in src


def test_inlined_parameterless_constructor_body_becomes_new():
    body=dict(metadataMethodIndex=95,nodes=[(0x20,0),(0x41,5),(0x36,2,12)],evidence={})
    fields={8:field('reference','18:12','Item','Game.Thing'),12:field('int','int','Count','int')}
    options=dict(allocators={('direct',5,0):dict(sourceHelper=HELPER)},allocation_facts=lambda ti:dict(valueType=False,abstract=False,generic=False),constructor_body=lambda ti:body if ti==12 else None)
    r=object_ir('01017f'+'41e40028020010052102'+'2002410536020c'+'200020023602080b',fields,**options)
    assert re.search(r'var (greaObject\d+) = new Game\.Thing\(\);',r['source']) and 'Count'not in r['source'] and 95 in r['dependenciesNotClaimedRestored']
    with pytest.raises(ValueError):object_ir('01017f'+'41e40028020010052102'+'2002410636020c'+'200020023602080b',fields,**options)


def test_inlined_parameterless_method_tail_becomes_a_call():
    # get_Total => this.items.Count (private items at 8, its count at 12), inlined after the receiver
    total=dict(metadataMethodIndex=99,name='get_Total',static=False,parameters=[],result=dict(INT),nodes=[(0x28,2,8),(0x28,2,12)],evidence={},receiverTypeIndex=30,propertyName='Total',propertyKind='get')
    fields={8:dict(field('reference','18:30','Other','Game.Other'),typeDefinitionIndex=30),16:field('int','int','Count','int')}
    seen=[]
    def methods(ti,first):
        seen.append((ti,first));return [total]if ti==30 and first==(0x28,2,8)else[]
    opts=dict(object_abi=True,reference_layout=lambda ti,owner=None:{},inlined_methods=methods,receiver_compatible=lambda a,b:a==b)
    r=lower(bytes.fromhex('00'+'2000'+'2000280208'+'280208'+'28020c'+'360210'+'0b'),fields,[],VOID,**opts)
    assert re.search(r'var (greaStateValue\d+) = greaStateValue\d+\.@Total;\nthis\.@Count = \1;',r['source']) and 99 in r['dependenciesNotClaimedRestored']
    with pytest.raises(ValueError):   # the tail differs: no call
        lower(bytes.fromhex('00'+'2000'+'2000280208'+'280208'+'280210'+'360210'+'0b'),fields,[],VOID,**opts)


def test_inlined_method_body_reading_this_twice_becomes_a_call():
    on_create=dict(metadataMethodIndex=97,name='OnCreate',result=VOID,receiverTypeIndex=30,evidence={},
                   nodes=[(0x20,0),(0x41,0),(0x3a,0,160),(0x20,0),(0x41,0),(0x36,2,156)])
    other=dict(name='other',identity='18:30',storage='reference',type='Game.Other',typeDefinitionIndex=30)
    opts=dict(object_abi=True,inline_bodies=lambda ti:[on_create]if ti==30 else[],receiver_compatible=lambda a,b:a==b)
    r=lower(bytes.fromhex('00'+'2001'+'41003a00a001'+'2001'+'4100'+'36029c01'+'0b'),{},[other],VOID,**opts)
    assert r['source'].strip().endswith('@other.@OnCreate();') and 97 in r['dependenciesNotClaimedRestored']
    # a differing constant is not the method body
    with pytest.raises(ValueError):lower(bytes.fromhex('00'+'2001'+'41013a00a001'+'2001'+'4100'+'36029c01'+'0b'),{},[other],VOID,**dict(opts,reference_layout=lambda ti,owner=None:{}))


def test_inlined_method_with_constant_argument_becomes_a_call():
    set_count=dict(metadataMethodIndex=98,name='Reset',result=VOID,receiverTypeIndex=30,evidence={},parameters=[dict(INT)],
                   nodes=[(0x20,0),(0x20,1),(0x36,2,12)])
    other=dict(name='other',identity='18:30',storage='reference',type='Game.Other',typeDefinitionIndex=30)
    opts=dict(object_abi=True,inline_bodies=lambda ti:[set_count]if ti==30 else[],receiver_compatible=lambda a,b:a==b)
    r=lower(bytes.fromhex('00'+'2001'+'4105'+'36020c'+'0b'),{},[other],VOID,**opts)
    assert '@other.@Reset(unchecked((int)(5)));'in r['source']


def test_inlined_result_kept_in_caller_local():
    alloc=dict(metadataMethodIndex=96,name='NextId',result=dict(INT),receiverTypeIndex=30,evidence={},parameters=[],
               nodes=[(0x20,0),(0x28,2,16),(0x21,1),(0x20,0),(0x20,1),(0x41,1),(0x6a,),(0x36,2,16),(0x20,1)])
    other=dict(name='other',identity='18:30',storage='reference',type='Game.Other',typeDefinitionIndex=30)
    fields={8:field('int','int','Count','int')}
    opts=dict(object_abi=True,inline_bodies=lambda ti:[alloc]if ti==30 else[],receiver_compatible=lambda a,b:a==b)
    # caller: inlined body with temp in local 2, then this.Count = local2
    body='01017f'+'2001'+'280210'+'2102'+'2001'+'2002'+'41016a'+'360210'+'2000'+'2002'+'360208'+'0b'
    r=lower(bytes.fromhex(body),fields,[other],VOID,**opts)
    assert re.search(r'var (greaStateValue\w+) = @other\.@NextId\(\);',r['source']) and 'this.@Count = 'in r['source']


def test_partial_body_keeps_recovered_code_and_marks_each_gap():
    fields={8:field('int','int','Count','int'),12:field('int','int','Limit','int')}
    sigs={7:dict(params=[0x7f],results=[0x7f])}
    # this.Count = Unknown(0); this.Limit = 3
    body='00'+'2000'+'4100'+'1007'+'360208'+'2000'+'4103'+'36020c'+'0b'
    r=lower(bytes.fromhex(body),fields,[],VOID,object_abi=True,diagnostic=True,partial=True,function_signature=sigs.get)
    assert r['kind']=='partial-object-ir' and r['partial'] and len(r['blockers'])==1
    src=r['source']
    assert 'Grea.Recovery.GreaGap.Unrecovered(0, "root: State IR call target'in src
    assert 'this.@Count = unchecked((int)(Grea.Recovery.GreaGap.I32(0)));'in src and 'this.@Limit = unchecked((int)(3));'in src
    assert 'grea-gap'in r['requiredRuntimeSupport']
    # a value-returning method whose result depends on the gap ends in a throwing gap
    r=lower(bytes.fromhex('00'+'4100'+'1007'+'280208'+'0b'),fields,[],INT,object_abi=True,diagnostic=True,partial=True,function_signature=sigs.get)
    assert r['source'].rstrip().endswith('return unchecked((int)(Grea.Recovery.GreaGap.I32(1)));') and [g['root']for g in r['gaps']]==[True,False]


@pytest.mark.parametrize('abi,helper,kind',[(0x7f,'I32','int'),(0x7e,'I64','ulong'),(0x7d,'F32','float'),(0x7c,'F64','double')])
def test_partial_unknown_result_assigned_to_local_keeps_typed_throw(abi,helper,kind):
    from grea.recovery.code.wasm.wasm_state_ir import _lower
    # A loop merges two unknown definitions into one typed local web.
    body=bytes([1,1,abi])+bytes.fromhex('10072102034020021a1007210241000d000b20020b')
    result=dict(identity=kind,storage=kind,type=kind)
    r=_lower(body,{},[],result,general=True,object_abi=True,diagnostic=True,partial=True,
            function_signature=lambda _:dict(params=[],results=[abi]))
    assert 'greaGap' not in r['source']
    assert 'Grea.Recovery.GreaGap.'+helper+'(0)' in r['source']
    assert kind+' greaVar2_' in r['source']


@pytest.mark.parametrize('setter,indices',[(False,1),(True,1),(False,2),(True,2)])
def test_bound_indexer_calls_use_brackets_and_preserve_argument_order(setter,indices):
    ps=[INT]*(indices+int(setter))
    target=dict(metadataMethodIndex=7,owner='Owner',name='set_Item'if setter else'get_Item',
                static=False,parameters=ps,result=VOID if setter else INT,evidence={},
                receiverIdentity='owner',propertyKind='set'if setter else'get',
                propertyName='Item',propertyIndexParameters=indices,methodInfoUnused=True)
    body=bytes.fromhex('002000')+b''.join(bytes([0x41,i+1])for i in range(len(ps)))+bytes.fromhex('410010070b')
    r=lower(body,{},[],VOID if setter else INT,object_abi=True,calls={('direct',7,0):target})
    assert 'this['+', '.join('unchecked((int)('+str(i+1)+'))'for i in range(indices))+']' in r['source']
    assert 'get_Item'not in r['source']and 'set_Item'not in r['source']
    if setter:assert '= unchecked((int)('+str(len(ps))+'));'in r['source']
