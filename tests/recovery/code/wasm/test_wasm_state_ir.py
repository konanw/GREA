import re
import pytest
from grea.recovery.code.wasm.wasm_state_ir import lower
from recovery.code.wasm.test_wasm_state_methods import field
R=dict(identity='owner',storage='reference',type='Owner')


def test_displaced_reference_keeps_the_declared_layout(tmp_path):
    from recovery.code.wasm.test_erased_receiver import run_managed
    receiver = dict(name='value', identity='18:12', storage='reference', type='Holder', typeDefinitionIndex=12)
    active = field(identity='object', name='Active', type='object')
    void = dict(identity='void', type='void', storage='void')

    def recover(code, result):
        return lower(bytes.fromhex(code), {}, [receiver], result, static=True, object_abi=True,
                     reference_layout={12: {8: active}}.get)['source']

    # Two additions in the store. The load splits its offset between the add and the memarg.
    clear = recover('00 2000 4104 6a 4104 6a 4100 360200 0b', void)
    read = recover('00 2000 4104 6a 280204 0b', active)
    run_managed(tmp_path, '''
        class Holder { public object Active; }
        class Probe {
            static void Clear(Holder value) { CLEAR }
            static object Read(Holder value) { READ }
            static int Main() {
                var first = new Holder { Active = new object() };
                var second = new Holder { Active = first.Active };
                if (!object.ReferenceEquals(Read(first), second.Active)) return 1;
                Clear(first);
                if (Read(first) != null || Read(second) == null) return 2;
                try { Clear(null); return 3; } catch (System.NullReferenceException) { }
                return 0;
            }
        }'''.replace('CLEAR', clear).replace('READ', read))


@pytest.mark.parametrize(('code', 'type_index', 'attributes'), [
    ('4104 6a 4100 360200', 12, {}),  # padding
    ('4108 6a 4100 3a0000', 12, {}),  # only part of the reference
    ('4108 6a 4100 360100', 12, {}),  # wrong alignment
    ('4108 6a 4100 360200', 13, {}),  # unregistered receiver type
    ('4108 6a 4100 360200', 12, {'sourceFieldReadonly': True, 'declaringTypeIndex': 12}),
])
def test_displacement_requires_a_writable_registered_field(code, type_index, attributes):
    receiver = dict(name='value', identity=f'18:{type_index}', storage='reference', type='Holder',
                    typeDefinitionIndex=type_index)
    active = dict(field(identity='object', name='Active', type='object'), **attributes)
    with pytest.raises(ValueError):
        lower(bytes.fromhex('00 2000 ' + code + ' 0b'), {}, [receiver],
              dict(identity='void', type='void', storage='void'), static=True, object_abi=True,
              reference_layout={12: {8: active}}.get)


def test_signed_remainders_preserve_minimum_values_traps_and_operand_evaluation(tmp_path):
    from recovery.code.wasm.test_erased_receiver import run_managed
    methods = []
    for op, div, word in ((0x6f, 0x6d, 'int'), (0x81, 0x7f, 'long')):
        value = dict(identity=word, storage=word, type=word)
        void = dict(identity='void', storage='void', type='void')
        params = [dict(value, name=n) for n in ('a', 'b')]
        operands = bytes.fromhex('20002001')
        minus_one = bytes([0x41 if word == 'int' else 0x42, 0x7f])
        for name, expression, result in (
            ('Rem', operands + bytes([op]), value),
            ('Drop', operands + bytes([op, 0x1a]), void),
            ('Nested', operands + bytes([div]) + minus_one + bytes([op]), value),
        ):
            body = lower(b'\x00' + expression + b'\x0b', {}, params, result, static=True, object_abi=True)['source']
            methods.append(f"static {result['type']} {name}({word} a, {word} b) {{ {body} }}")
    run_managed(tmp_path, 'class Probe {\n' + '\n'.join(methods) + '''
        static int Main() {
            if (Rem(int.MinValue, -1) != 0 || Rem(long.MinValue, -1L) != 0
                || Rem(-17, 5) != -2 || Rem(17L, -5L) != 2) return 1;
            try { Drop(1, 0); return 2; } catch (System.DivideByZeroException) { }
            try { Drop(1L, 0L); return 3; } catch (System.DivideByZeroException) { }
            try { Nested(1, 0); return 4; } catch (System.DivideByZeroException) { }
            try { Nested(1L, 0L); return 5; } catch (System.DivideByZeroException) { }
            return 0;
        }
    }''')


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


def test_proven_fill_clears_one_writable_reference_field(tmp_path):
    from recovery.code.wasm.test_erased_receiver import run_managed
    body = '00 2000 4110 6a 4104 1007 0b'
    member = dict(storage='reference',identity='class-var:0:0',type='T',target='item',
                  offset=16,declaringTypeIndex=12,metadataFieldIndex=85)
    fields = {16:member,20:dict(member,target='next',offset=20,metadataFieldIndex=86)}
    def fill(key,at,count):
        return HELPER if (key,at,count)==(('direct',7,0),16,4) else None
    recovered = object_ir(body,fields,frame_zero=fill)
    operation, = [op for op in recovered['stateIR']['operations'] if op['kind']=='reference-field-zero']
    assert (operation['metadataFieldIndex'],operation['offset'],operation['bytes'],operation['source'])==(85,16,4,HELPER)
    source = recovered['source']
    run_managed(tmp_path, 'class Holder<T> where T : class { public T item, next; public void Clear() { '+source+''' } }
        class Probe { static int Main() {
            var before=new object(); var value=new Holder<object>{item=before,next=before};
            value.Clear(); value.Clear();
            return value.item==null && object.ReferenceEquals(value.next,before) ? 0 : 1;
        } }''')
    for wrong, layout, verifier in [
        (body.replace('4104','4108'),fields,fill), (body.replace('4110','410c'),fields,fill),
        (body,fields,lambda *_:None), (body,{16:dict(member,storage='int')},fill),
        (body,{16:dict(member,sourceFieldReadonly=True)},fill),
        (body,{16:dict(member,sourceExplicitLayout=True)},fill),
    ]:
        with pytest.raises(ValueError):
            object_ir(wrong,layout,frame_zero=verifier)


def test_native_fill_over_consecutive_fields_clears_each_field(tmp_path):
    from recovery.code.wasm.test_erased_receiver import run_managed
    # memset(this + 12, 0, 16) and its dropped result.
    body = '00 2000 410c 6a 4100 4110 1007 1a 0b'
    def member(offset,index,name,storage,kind,**extra):
        return dict(dict(storage=storage,identity=kind,type=kind,target=name,offset=offset,declaringTypeIndex=12,
                         metadataFieldIndex=index),**extra)
    fields = {8:member(8,80,'before','int','int'),12:member(12,81,'count','int','int'),
              16:member(16,82,'ratio','float','float'),20:member(20,83,'item','reference','18:5',type='object'),
              24:member(24,84,'done','bool','bool'),28:member(28,85,'after','int','int')}
    covered = [(12,81),(16,82),(20,83),(24,84)]
    def cleared(fn,owner,at,count):
        return dict(fields=covered,source=HELPER) if (fn,owner,at,count)==(7,12,12,16) else None
    recovered = object_ir(body,fields,zero_field_range=cleared)
    operation, = [op for op in recovered['stateIR']['operations'] if op['kind']=='field-range-zero']
    assert (operation['offset'],operation['bytes'],operation['metadataFieldIndices'],operation['source'])==(12,16,[81,82,83,84],HELPER)
    source = recovered['source']
    assert [line.split(' = ')[0] for line in source.splitlines()]==['this.@count','this.@ratio','this.@item','this.@done']
    run_managed(tmp_path, 'class Holder { public int before, count; public float ratio; public object item; public bool done; '
        'public int after; public void Clear() { '+source+''' } }
        class Probe { static int Main() {
            var value=new Holder{before=3,count=4,ratio=5f,item=new object(),done=true,after=6};
            value.Clear();
            return value.before==3 && value.count==0 && value.ratio==0f && value.item==null && !value.done && value.after==6 ? 0 : 1;
        } }''')
    def changed(offset,**extra):
        return {**fields,offset:dict(fields[offset],**extra)}
    for wrong, layout, proof in [
        (body.replace('4100 4110','4101 4110'),fields,cleared),      # fills with a non-zero byte
        (body.replace('4110','4114'),fields,cleared),                # another length has no proof
        (body.replace('1007 1a','1007 2000 1a'),fields,cleared),     # the result is used
        (body,fields,lambda *_:None),
        (body,changed(16,metadataFieldIndex=90),cleared),            # the lifter's field is another one
        (body,changed(20,sourceFieldReadonly=True),cleared),
        (body,changed(24,accessViaSourceSetter=True),cleared),
        (body,changed(12,declaringTypeIndex=11),cleared),
        (body,changed(16,storage='struct'),cleared),
        (body,{k:v for k,v in fields.items() if k!=24},cleared),     # a covered field the lifter cannot name
    ]:
        with pytest.raises(ValueError):
            object_ir(wrong,layout,zero_field_range=proof)


def test_indirect_fill_defaults_a_complete_closed_record_and_preserves_neighbors(tmp_path):
    from grea.recovery.code.wasm.wasm_value_abi import closed_word_fields
    from recovery.code.wasm.test_erased_receiver import run_managed
    ref = dict(typeKind=18,typeDefinitionIndex=5,name='Item')
    word = dict(typeKind=8,name='int')
    parts = [(8,ref),(9,word),(10,word),(11,ref)]
    fields = closed_word_fields(parts,16)
    assert len(fields)==4 and closed_word_fields(parts,12) is None
    for bad in (dict(word,typeKind=10),dict(ref,byRef=True),dict(typeKind=19,number=0)):
        assert closed_word_fields(parts[:3]+[(11,bad)],16) is None
    body = '00 2000 4110 6a 4110 4107 110000 0b'
    def layout(owner,offset,size):
        if (owner,offset,size)==(12,16,16):
            return dict(target='current',metadataFieldIndex=31,components=fields)
    def zero(key,at,size):
        if (key,at,size)==(('indirect',7,0),16,16):return dict(HELPER,tableSlot=7)
    s = object_ir(body,{},frame_zero=zero,zero_closed_field=layout)
    proof, = [op for op in s['stateIR']['operations'] if op['kind']=='closed-value-field-zero']
    assert proof['components']==fields and proof['source']['tableSlot']==7
    run_managed(tmp_path, '''class Holder {
        public struct Record<T> { public T first,last; public int index,version; }
        public int before,after; public Record<string> current;
        public void Clear() { '''+s['source']+''' }
    } class Probe { static int Main() {
        var h=new Holder { before=3, after=7, current=new Holder.Record<string>{first="a",last="b",index=17,version=27} };
        h.Clear(); h.Clear();
        return h.current.first==null && h.current.last==null && h.current.index==0 && h.current.version==0
            && h.before==3 && h.after==7 ? 0 : 1;
    } }''')
    for program,region,helper in [(body,lambda *_:None,zero),(body,layout,lambda *_:None),
                                   (body.replace('4107','4108'),layout,zero)]:
        with pytest.raises(ValueError):object_ir(program,{},frame_zero=helper,zero_closed_field=region)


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


def test_rectangular_allocation_uses_registered_outer_rank_and_written_lengths():
    runtime = dict(segmentSha256='a'*64, functionIndex=8, sha256='c'*64)
    bindings = {('direct',5,0): dict(kind='rectangular-array', sourceHelper=HELPER, runtimeTarget=runtime)}
    frame = '00230041106b210120012400'
    writes = '200141023602002001410436020420014106360208'
    allocate = '200041e4002802002001'
    finish = '1005360208200141106a24000b'

    def emit(spelling, rank, init=writes, offset=''):
        def resolve(_):
            return dict(kind='type-info', type=dict(typeKind=20, name=spelling, rank=rank))
        fields = {8:field('reference','original-array','Values',spelling)}
        return object_ir(frame+init+allocate+offset+finish,fields,resolve=resolve,allocators=bindings)

    result = emit('int[,,][]',3)
    text = result['source']
    allocation, = [line for line in text.splitlines() if 'new int[' in line]
    assert allocation.endswith('][];') and allocation.index('Word0') < allocation.index('Word4') < allocation.index('Word8')
    operation, = [op for op in result['stateIR']['operations'] if op['kind']=='rectangular-array-allocation']
    assert (operation['rank'], operation['frameOffset'], operation['runtimeTarget']) == (3, 0, runtime)
    with pytest.raises(ValueError, match='registered array rank'):
        emit('int[,]',3)
    with pytest.raises(ValueError, match='precedes definite write'):
        emit('int[,,]',3,init=writes[:len(writes)//3])
    for offset,reason in (('41026a','scratch address outside frame'),('410c6a','aligned frame range')):
        with pytest.raises(ValueError, match=reason):
            emit('int[,]',2,offset=offset)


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



def test_field_address_beyond_4k_needs_an_exact_registered_field():
    # A generated message union: this.Body (at 5000) = null through the folded field address.
    fields={5000:field('reference','18:12','Body','Game.Thing'),8:field('int','int','Count','int')}
    r=object_ir('01017f'+'2000418827'+'6a2102'+'2002410036020'+'0'+'0b',fields)
    assert 'this.@Body = null;'in r['source']
    with pytest.raises(ValueError,match='outside object'):object_ir('01017f'+'2000418c27'+'6a2102'+'2002410036020'+'0'+'0b',fields)

INTS=dict(name='values',identity='29:1',storage='reference',type='int[]')
INDEX=dict(name='i',identity='int',storage='int',type='int')
INT=dict(identity='int',storage='int',type='int')


def array_ir(body,result=INT,**options):
    return lower(bytes.fromhex(body),{},[INTS,INDEX],result,object_abi=True,array_element=lambda name:dict(INT)if name=='int[]'else None,**options)


def test_rectangular_bounds_and_flat_storage_require_the_original_rank_and_width():
    matrix=dict(INTS,type='int[,,]',identity='rect:3')
    def emit(instructions, result=INT):
        return lower(bytes.fromhex('00'+instructions+'0b'),{},[matrix,INDEX],result,object_abi=True,
                     array_element=lambda name:dict(INT) if name==matrix['type'] else None)
    for offset,axis,getter in (('00',0,'GetLength'),('0c',1,'GetLowerBound'),('10',2,'GetLength')):
        result=emit('20012802082802'+offset)
        assert f'.{getter}({axis})' in result['source']
        proof,=[op for op in result['stateIR']['operations'] if op['kind']=='rectangular-array-bound']
        assert (proof['rank'],proof['dimension'],proof['member'])==(3,axis,getter)
    for opcode,outcome,store in (('280210',INT,False),('4105360210',VOID,True)):
        result=emit('200120024102746a'+opcode,outcome)
        proof,=[op for op in result['stateIR']['operations'] if op['kind']=='rectangular-array-element']
        assert (proof['elementBytes'],proof['dataOffset'],proof['store'])==(4,16,store)
        assert 'return ref array[array.GetLowerBound(0) + linearIndex, index1, index2]' in result['source']
    with pytest.raises(ValueError):
        emit('2001280208280218')
    with pytest.raises(ValueError,match='element size'):
        emit('200120024101746a280210')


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


def test_intrinsic_reference_signature_uses_the_registered_core_type_for_virtual_dispatch():
    arg=dict(name='text',type='string',identity='14:string',storage='reference')
    info=dict(kind='virtual',arguments=[],results=[0x7f],structReturn=False,evidence={})
    target=dict(metadataMethodIndex=12,name='GetHashCode',owner='System.String',static=False,parameters=[],
                result=INT,evidence={},invoker='virtual',receiverIdentity='18:36',receiverTypeIndex=36)
    def bind(signature,ti,slot):
        assert (signature,ti,slot)==(info,36,2)
        return target
    opts=dict(object_abi=True,static=True,invoker={('direct',9,0):info}.get,virtual_target=bind,
              receiver_compatible=lambda a,b:a==b)
    body=bytes.fromhex('004102200010090b')
    recovered=lower(body,{},[arg],INT,primitive_types={'string':36},**opts)
    assert '@text.@GetHashCode()' in recovered['source']
    with pytest.raises(ValueError,match='lacks a source type'):
        lower(body,{},[arg],INT,primitive_types={},**opts)


def test_interface_invoker_uses_the_original_method_parameter_constraint():
    from grea.recovery.code.wasm.wasm_method_context import MethodContext
    identity='method-var:5:0'
    fields={8:field('reference',identity,'Item','T')}
    invocation=dict(kind='interface',arguments=[127],results=[],structReturn=False,evidence={})
    member=dict(metadataMethodIndex=51,name='Use',owner='Game.IThing',static=False,parameters=[INT],result=VOID,
                evidence={},invoker='interface',receiverIdentity='18:12',receiverTypeIndex=12)
    ctx=MethodContext(None,None,None,None,{},{(identity,'T',12):33})
    opts=dict(invoker={('direct',10,0):invocation}.get,virtual_target=lambda info,ti,slot:member,open_context=ctx)
    body='00410241e40028020020002802084107100a0b'
    recovered=object_ir(body,fields,**opts)
    assert '((Game.IThing)' in recovered['source']
    assert any(op.get('constraintTypeIndex')==33 and op.get('receiverIdentity')==identity
               for op in recovered['stateIR']['operations'])
    for wrong in (('method-var:6:0','T',12),(identity,'T',13),(identity,'U',12)):
        ctx.interface_constraints={wrong:33}
        with pytest.raises(ValueError,match='call receiver identity differs'):
            object_ir(body,fields,**opts)


def test_constrained_receiver_records_the_call_results_that_reach_its_local():
    from grea.recovery.code.wasm.wasm_method_context import MethodContext
    identity='class-var:5:0'
    made=dict(identity=identity,storage='reference',type='T')
    condition=dict(name='reuse',storage='bool',type='bool',identity='bool')
    def source(index,name):
        return dict(metadataMethodIndex=index,name=name,owner='Game.Pool',static=True,parameters=[],result=made,evidence={})
    invocation=dict(kind='interface',arguments=[127],results=[],structReturn=False,evidence={})
    member=dict(metadataMethodIndex=51,name='Use',owner='Game.IThing',static=False,parameters=[INT],result=VOID,
                evidence={},invoker='interface',receiverIdentity='18:12',receiverTypeIndex=12)
    ctx=MethodContext(None,None,None,None,{},{(identity,'T',12):33})
    opts=dict(object_abi=True,static=True,force_definition_webs=True,open_context=ctx,owner_index=12,
              calls={('direct',7,0):source(40,'Take'),('direct',8,0):source(41,'Make')},
              invoker={('direct',10,0):invocation}.get,virtual_target=lambda info,ti,slot:member,
              resolve_usage=lambda _:dict(kind='type-info',type=THING),receiver_compatible=lambda a,b:True,
              static_fields=lambda ti:dict(type='Game.Thing',fields={})if ti==12 else None)
    # One local holds the reused object or the newly made one; the constrained call follows the merge.
    merged='01017f 2000 0440 4100 1007 2102 05 4100 1008 2102 0b 4102 41e400 280200 2002 4107 100a 0b'
    lifted=lower(bytes.fromhex(merged),{},[condition],VOID,**opts)
    receiver,=[op for op in lifted['stateIR']['operations'] if op['kind']=='constrained-interface-receiver']
    produced={op['instruction']:op['metadataMethodIndex'] for op in lifted['stateIR']['operations']
              if op['kind']=='call' and op['metadataMethodIndex'] in (40,41)}
    assert 'receiverResultInstruction' not in receiver
    assert [produced[i] for i in receiver['receiverReachingResultInstructions']]==[40,41]
    # A receiver with one definition keeps naming that single result.
    single='01017f 4100 1008 2102 4102 41e400 280200 2002 4107 100a 0b'
    lifted=lower(bytes.fromhex(single),{},[condition],VOID,**opts)
    receiver,=[op for op in lifted['stateIR']['operations'] if op['kind']=='constrained-interface-receiver']
    assert 'receiverReachingResultInstructions' not in receiver
    call,=[op for op in lifted['stateIR']['operations'] if op['kind']=='call' and op['metadataMethodIndex']==41]
    assert receiver['receiverResultInstruction']==call['instruction']


def test_constrained_method_parameter_can_be_stored_as_its_original_interface():
    from grea.recovery.code.wasm.wasm_method_context import MethodContext
    identity='method-var:5:0'
    ctx=MethodContext(None,None,None,None,{},{(identity,'T',12):33})
    fields={8:field('reference',identity,'Item','T')}
    target=dict(identity='18:12',storage='reference',type='Game.IThing',typeDefinitionIndex=12)
    body='0020002802080b'
    result=object_ir(body,fields,target,open_context=ctx)
    assert 'return ' in result['source']
    conversion,=[op for op in result['stateIR']['operations'] if op['kind']=='constrained-interface-conversion']
    assert (conversion['parameterIdentity'],conversion['constraintTypeIndex'],conversion['interfaceTypeIndex'])==(identity,33,12)
    for key in (('method-var:4:0','T',12),(identity,'U',12),(identity,'T',13)):
        ctx.interface_constraints={key:33}
        with pytest.raises(ValueError,match='value/target identities differ'):
            object_ir(body,fields,target,open_context=ctx)
    ctx.interface_constraints={(identity,'T',12):33}
    with pytest.raises(ValueError,match='value/target identities differ'):
        object_ir(body,fields,dict(target,genericDefinitionIndex=12),open_context=ctx)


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


def test_virtual_call_with_a_slot_chosen_on_two_paths_becomes_two_calls():
    invokers={('direct',9,0):dict(kind='virtual',arguments=[],results=[],structReturn=False,evidence={})}
    names={5:'Shown',6:'Hidden'}
    def target(info,ti,slot):
        if ti==12 and slot in names:return dict(metadataMethodIndex=50+slot,name=names[slot],owner='Game.Thing',static=False,parameters=[],result=VOID,evidence={},invoker='virtual',receiverIdentity='owner',receiverTypeIndex=12)
        raise ValueError('Object IR virtual call: no virtual declaration occupies the slot')
    fields={8:field('bool','bool','Visible','bool')}
    # slot = this.Visible ? 5 : 6; invoke(slot, this)
    body='01017f'+'20002d0008'+'0440'+'4105'+'2102'+'05'+'4106'+'2102'+'0b'+'2002'+'2000'+'1009'+'0b'
    r=lower(bytes.fromhex(body),fields,[],VOID,object_abi=True,owner_index=12,invoker=invokers.get,virtual_target=target,
            receiver_compatible=lambda a,b:True)
    source=r['source']
    assert source.index('this.@Shown();')<source.index('this.@Hidden();') and '== unchecked((int)(5))' in source
    proof,=[op for op in r['stateIR']['operations'] if op['kind']=='virtual-slot-choice']
    assert proof['slots']==[5,6] and sorted(r['dependenciesNotClaimedRestored'])==[55,56]
    # A slot that is not a set of constants stays refused.
    computed=body.replace('4106'+'2102','200028020c'+'2102')
    with pytest.raises(ValueError,match='slot is not constant'):
        lower(bytes.fromhex(computed),{**fields,12:field('int','int','N','int')},[],VOID,object_abi=True,owner_index=12,
              invoker=invokers.get,virtual_target=target,receiver_compatible=lambda a,b:True)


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


def test_switch_selected_method_definitions_construct_only_the_selected_static_delegate(tmp_path):
    from recovery.code.wasm.test_erased_receiver import run_managed
    ctor = dict(metadataMethodIndex=60, name='.ctor', owner='Game.Thing', static=False, constructor=True,
                delegateConstructor=True, methodInfoUnused=True, receiverIdentity='18:12', receiverTypeIndex=12,
                parameters=[dict(identity='object',storage='reference',type='object'),
                            dict(identity='method-pointer',storage='method-pointer',type='System.IntPtr')],
                result=VOID, evidence={})
    def group(method):
        return dict(metadataMethodIndex=method, name={70:'Left',71:'Right'}[method], static=True,
                    owner='Game.Factory', declaringType=30)
    usages = {100:dict(kind='type-info',type=THING),
              200:dict(kind='method-definition',metadataMethodIndex=70), 201:dict(kind='method-definition',metadataMethodIndex=71)}
    options = dict(calls={('direct',6,0):ctor}, allocators={('direct',5,0):dict(sourceHelper=HELPER)},
                   allocation_facts=lambda ti:dict(valueType=False,abstract=False,generic=False),
                   resolve=usages.__getitem__, method_group=group)
    fields = {8:field('int','int','Mode','int')}
    body = ('01027f4100210341c9012102' '02400240024020002802080e020001020b41c80121020b'
            '41e40028020010052103200341002002280200410010060b20030f0b')
    result = dict(identity='18:12',storage='reference',type='Game.Thing',typeDefinitionIndex=12)
    lifted = object_ir(body,fields,result,**options)
    proof, = [op for op in lifted['stateIR']['operations'] if op['kind']=='merged-static-delegate-targets']
    assert [(r['usageAddress'],r['metadataMethodIndex']) for r in proof['choices']] == [(200,70),(201,71)]
    assert {60,70,71} <= set(lifted['dependenciesNotClaimedRestored'])
    run_managed(tmp_path, '''namespace Game {
        public delegate int Thing();
        public static class Factory {
            public static int Left() { return 3; } public static int Right() { return 7; }
        }
    }
    class Probe {
        int Mode;
        Game.Thing Choose() { BODY }
        static int Main() {
            var probe = new Probe();
            var first = probe.Choose();
            probe.Mode = 1;
            var second = probe.Choose();
            probe.Mode = -1;
            return first() == 3 && second() == 7 && probe.Choose() == null ? 0 : 1;
        }
    }'''.replace('BODY',lifted['source']))
    usages[201] = dict(kind='string-literal',text='other')
    with pytest.raises(ValueError):
        object_ir(body,fields,result,**options)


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

    # A MethodSpec operand: a static method of a closed generic class is named with the class arguments and no receiver.
    spec=dict(kind='generic-method',metadataMethodIndex=73,methodSpecIndex=9)
    closed=dict(metadataMethodIndex=73,name='Create',static=True,owner='Game.Factory<Game.A, Game.B>',declaringType=14,virtual=False,
                sealed=False,genericMethodBinding=dict(methodSpecIndex=9,receiverTypeIndex=14,classArguments=['Game.A','Game.B']))
    seen=[]
    def by_spec(mi,receiver_type,delegate_type,arguments,usage,receiver_arguments):
        seen.append((mi,receiver_type,delegate_type,usage['methodSpecIndex']))
        return closed
    generic=dict(options,resolve=lambda a:dict(kind='type-info',type=THING)if a==100 else spec,method_spec_delegate=by_spec)
    r=object_ir(body('4100','cb01'),fields,**generic)
    assert 'new Game.Thing(Game.Factory<Game.A, Game.B>.@Create)' in r['source'] and seen==[(73,None,12,9)]
    binding,=[op for op in r['stateIR']['operations'] if op['kind']=='delegate-target']
    assert binding['genericMethodBinding']['classArguments']==['Game.A','Game.B']
    with pytest.raises(ValueError,match='has a receiver'):object_ir(body('2000','cb01'),fields,**generic)

    # Some closed runtime ctors reuse the allocated delegate as their fourth WASM
    # argument. Only its exact alias, a static method group and a proved dead entry qualify.
    aliased = body('4100','c901').replace('41001006','20021006')
    proof = dict(ctor, methodInfoUnused=False, deadDelegateArgument=dict(slot=808,invoke=61))
    kwargs = dict(options, calls={('direct',6,0):proof}, static_delegate_matches=lambda mi,inv:(mi,inv)==(71,61))
    result = object_ir(aliased, fields, **kwargs)
    assert 'new Game.Thing(Game.Util.@Tick)' in result['source']
    assert any(op.get('slot')==808 and op.get('method')==71 for op in result['stateIR']['operations'])
    for change in [dict(static_delegate_matches=lambda *_:False),
                   dict(calls={('direct',6,0):dict(proof,deadDelegateArgument=None)})]:
        with pytest.raises(ValueError, match='MethodInfo differs'):
            object_ir(aliased,fields,**(kwargs|change))
    with pytest.raises(ValueError, match='MethodInfo differs'):
        object_ir(aliased.replace('410041c901','200041c901'),fields,**kwargs)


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


def test_closed_generic_empty_constructor_requires_its_initialized_dropped_method_spec():
    args = [dict(name='object',typeKind=28)]
    box = dict(name='Game.Box`1<object>',definition=dict(name='Game.Box`1',typeDefinitionIndex=20),arguments=args)
    usage = dict(kind='generic-method',name='.ctor',metadataMethodIndex=90,methodSpecIndex=5,classArguments=args,methodArguments=[])
    ctor = dict(metadataMethodIndex=90,evidence=dict(methodSpecIndex=5,sha256='c'*64))
    options = dict(resolve=lambda a:dict(kind='type-info',type=box) if a==100 else usage,
                   allocators={('direct',5,0):dict(sourceHelper=HELPER)},
                   allocation_facts=lambda ti:dict(valueType=False,abstract=False,generic=ti==20),
                   initializer=dict(kind='direct',index=9,typeIndex=0),
                   dropped_generic_constructor=lambda ti,t,u:ctor if ti==20 and t==args and u==usage else None)
    fields = {8:field('reference','closed:Game.Box<object>','Items','Game.Box<object>')}
    guard = '41012d0000450440 41c8011009 410141013a00000b'
    body = '41e40028020010052102 41c8012802001a 200020023602080b'
    run = lambda guard,body,opts:object_ir('01017f '+guard+' '+body,fields,**opts)
    good = run(guard,body,options)
    assert 'new Game.Box<object>();' in good['source'] and good['dependenciesNotClaimedRestored']==[90]
    for check,code,opts in (('',body,options),(guard,body.replace('2802001a','2802002103'),options),
                            (guard,body,dict(options,dropped_generic_constructor=lambda *args:None))):
        with pytest.raises(ValueError):
            run(check,code,opts)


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


def test_context_slot_callee_receives_the_pushed_values_and_its_own_method_info():
    usage=dict(kind='generic-method',metadataMethodIndex=90,methodSpecIndex=5,classArguments=[dict(name='string')],methodArguments=[])
    callee=dict(kind='generic-method',metadataMethodIndex=91,methodSpecIndex=None,classArguments=[dict(name='string')],methodArguments=[])
    items=dict(name='items',identity='generic:Game.Bag<string>',storage='reference',type='Game.Bag<string>')
    count=dict(name='count',identity='int',storage='int',type='int')
    insert=dict(metadataMethodIndex=91,name='Insert',owner='Game.Bag<string>',static=False,parameters=[dict(count)],result=VOID,receiverTypeName='Game.Bag<string>',
                receiverIdentity='generic:Game.Bag<string>',genericSpecification=dict(methodSpecIndex=None,classArguments=['string'],methodArguments=[]),evidence={})
    seen=[]
    def rgctx(u,at,n,sig,target=insert,called=callee):
        seen.append((u['metadataMethodIndex'],at,n))
        return dict(target=target,pushes=[('param',0),('param',1)],parameters=2,tail=[],evidence=dict(kind='context-callee'),**(dict(calleeUsage=called)if called else{}))
    chain='2002'+'280210'+'2802e000'+'280208'
    body='01017f'+'41c8012802002102'+'20002001'+chain+chain+'280204'+'110300'+'0b'
    run=lambda **kw:lower(bytes.fromhex(body),{},[items,count],VOID,static=True,object_abi=True,resolve_usage=lambda a:usage,
                          rgctx_call=lambda u,at,n,sig:rgctx(u,at,n,sig,**kw),call_signatures={3:dict(params=[0x7f]*3,results=[])})
    r=run()
    assert '@items.@Insert(@count);'in r['source'] and seen==[(90,8,2)]
    assert [o['callee']for o in r['stateIR']['operations']if o['kind']=='inlined-generic-context-callee']==[dict(kind='context-callee')]
    # Without the slot's own specification the inlined method's MethodInfo names another definition.
    with pytest.raises(ValueError,match='MethodInfo differs'):run(called=None)


def test_inlined_reference_getter_runs_once_and_preserves_the_intervening_out_argument(tmp_path):
    bag = dict(name='bag', identity='closed:Game.Bag<int>', storage='reference', type='Game.Bag<int>')
    text = dict(identity='string', storage='reference', type='string')
    usage = dict(kind='generic-method', metadataMethodIndex=90, methodSpecIndex=5,
                 classArguments=[dict(name='int')], methodArguments=[])
    getter = dict(metadataMethodIndex=90, name='get_Text', propertyKind='get', propertyName='Text',
                  receiverTypeName=bag['type'], receiverIdentity=bag['identity'], owner=bag['type'], static=False,
                  parameters=[], result=text, genericSpecification=dict(methodSpecIndex=5, classArguments=['int'],
                  methodArguments=[]), evidence={})
    consume = dict(metadataMethodIndex=91, name='Consume', owner='Game.Util', static=True,
                   parameters=[dict(INT, byRef='out'), text], result=VOID, evidence={})
    def resolve(context, offset, count, signature):
        assert (context, offset, count, signature) == (usage, 8, 1, dict(params=[127,127], results=[]))
        return dict(target=getter, pushes=[('param',0)], parameters=1, receiverField=(0x28,2,32),
                    evidence=dict(fieldOffset=32))
    chain = '2002' + '280210' + '2802e000' + '280208'
    dispatch = '41c8012802002102' + '2000' + chain + chain + '280204110300'
    options = dict(static=True, object_abi=True, resolve_usage=lambda _: usage, rgctx_call=resolve,
                   call_signatures={3:dict(params=[127,127], results=[])}, calls={('direct',6,0):consume})
    direct = '01017f' + dispatch + '20002802200b'
    result = lower(bytes.fromhex(direct), {}, [bag], text, **options)
    assert result['source'].count('@bag.@Text') == 1
    source = ('01027f' + '230041106b22032400' + dispatch + '200341046a' + '2000280220'
              + '41001006' + '200341106a2400' + '0b')
    result = lower(bytes.fromhex(source), {}, [bag], VOID, **options)
    assert re.search(r'var (\w+) = @bag\.@Text;\nGame\.Util\.@Consume\(out greaSlot4, \1\);', result['source'])
    proof, = [op for op in result['stateIR']['operations'] if op['kind']=='inlined-generic-getter']
    assert (proof['metadataMethodIndex'], proof['rgctxOffset'], proof['forwarder']['fieldOffset']) == (90,8,32)
    nested = source.replace(dispatch,dispatch+'0240').replace('41001006','410010060b')
    compiled = lower(bytes.fromhex(nested), {}, [bag], VOID, **options)['source']
    from recovery.code.wasm.test_erased_receiver import run_managed
    run_managed(tmp_path, '''namespace Game {
        class Bag<T> { public int Reads; public string Text { get { Reads++; return "ok"; } } }
        class Util { static int calls; public static void Consume(out int n,string s) {
            n=1; if(s!="ok")throw new System.Exception(); calls++;
        }
        static void Run(Bag<int> bag) {'''+compiled+'''}
        static int Main() {var b=new Bag<int>();Run(b);return b.Reads==1 && calls==1?0:1;} } }''')
    with pytest.raises(ValueError, match='differs after dispatch'):
        lower(bytes.fromhex(source.replace('2000280220','200028021c')), {}, [bag], VOID, **options)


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


def test_folded_instance_names_need_every_registered_identity_and_the_same_body(tmp_path):
    from recovery.code.wasm.test_erased_receiver import run_managed
    identity = dict(segmentSha256='b'*64,functionIndex=6,sha256='c'*64)
    def candidate(n,name):
        return dict(metadataMethodIndex=n,name=name,owner='Holder',receiverTypeIndex=12,receiverIdentity='owner',
                    parameters=[INT],result=VOID,static=False,methodInfoUnused=True,sameOwnerDirectAliases=[8,9],
                    evidence=dict(identity,slot=n))
    first,second = candidate(8,'Adjust'),candidate(9,'Update')
    def run(a,b):
        return lower(bytes.fromhex('00 2000 4105 4100 1006 0b'),{},[],VOID,object_abi=True,owner_index=12,
                     owner_type='Holder',receiver_compatible=lambda a,b:a==b,calls={('direct',6,0):dict(foldedCandidates=[b,a])})
    r = run(first,second)
    proof, = [op for op in r['stateIR']['operations'] if op['kind']=='equivalent-direct-instance-methods']
    assert proof['metadataMethodIndex']==8 and [v['slot'] for v in proof['declarations']]==[8,9]
    run_managed(tmp_path,'class Holder { public int n; void Adjust(int a){n+=a;} void Update(int a){n+=a;} void Apply(){'+
                r['source']+'} static int Main(){var h=new Holder(); h.Apply(); h.Apply(); return h.n==10 ? 0 : 1;} }')
    for changed in [dict(sameOwnerDirectAliases=[8,9,10]),dict(sameOwnerDirectAliases=[]),
                    dict(evidence=dict(identity,slot=9,functionIndex=7)),dict(owner='Base')]:
        with pytest.raises(ValueError,match='types admit 2'):run(first,dict(second,**changed))


def test_folded_static_alias_prefers_the_callers_namespace():
    # An identical copy in another assembly's namespace (lower index) may not be referenced by the caller.
    body=dict(segmentSha256='c'*64,functionIndex=6,sha256='d'*64)
    num=dict(identity='float',storage='float',type='float')
    own=dict(metadataMethodIndex=90,name='Ease',owner='Game.Tween',static=True,parameters=[dict(num)],result=dict(num),evidence=dict(body,slot=9,token='0x06000009'))
    copy=dict(own,metadataMethodIndex=30,owner='Plugin.Framework.Tween',evidence=dict(body,slot=4,token='0x06000004'))
    calls={('direct',6,0):dict(foldedCandidates=[copy,own],foldedIdentities=2)}
    r=lower(bytes.fromhex('00'+'2000'+'4100'+'1006'+'0b'),{},[dict(num,name='t')],dict(num),static=True,object_abi=True,calls=calls,
            owner_index=12,owner_type='Game.Caller',receiver_compatible=lambda x,y:x==y)
    assert 'Game.Tween.@Ease(@t)' in r['source'] and 'Plugin.Framework' not in r['source']


def test_folded_static_declarations_differing_only_in_owner_bind_the_lowest_index():
    body=dict(segmentSha256='c'*64,functionIndex=6,sha256='d'*64)
    text=dict(identity='string',storage='reference',type='string')
    flag=dict(identity='bool',storage='bool',type='bool')
    first=dict(metadataMethodIndex=45,name='Exists',owner='Game.Paths',static=True,parameters=[dict(text)],result=dict(flag),evidence=dict(body,slot=9,token='0x06000009'))
    second=dict(first,metadataMethodIndex=41,owner='Game.Files',evidence=dict(body,slot=4,token='0x06000004'))
    def run(*candidates):
        calls={('direct',6,0):dict(foldedCandidates=list(candidates),foldedIdentities=len(candidates))}
        return lower(bytes.fromhex('00'+'2000'+'4100'+'1006'+'0b'),{},[dict(text,name='path')],dict(flag),static=True,object_abi=True,calls=calls,
                     owner_index=12,receiver_compatible=lambda x,y:x==y)
    r=run(first,second)
    assert 'Game.Files.@Exists(@path)'in r['source'] and 'Game.Paths'not in r['source']
    op=next(o for o in r['stateIR']['operations']if o['kind']=='folded-static-alias-selected-by-lowest-index')
    assert (op['metadataMethodIndex'],op['aliases'],op['owners'])==(41,[41,45],['Game.Files','Game.Paths'])
    for other in (dict(second,name='IsFile'),                                               # another name
                  dict(second,parameters=[dict(identity='object',storage='reference',type='object')]),  # another parameter type
                  dict(second,result=dict(identity='int',storage='int',type='int')),                 # another result
                  dict(second,evidence=dict(body,sha256='e'*64)),                                    # another body
                  dict(second,evidence={}),                                                          # unproved body
                  dict(second,genericSpecification=dict(methodSpecIndex=3)),                         # closed generic owner
                  dict(second,callAdapter=dict(arguments=[]))):                                      # reached through a wrapper
        with pytest.raises(ValueError,match='shared by several methods'):run(first,other)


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
    # The optimizer may park the receiver in a local before the call; the copy is still `this`, it is not a
    # field initializer, and the body keeps it for later uses.
    parked=run('01017f'+'2000'+'2102'+'2002'+'4100'+'1006'+'2002'+'4101'+'360208'+'0b',base_constructor_of=30)
    assert any(o['kind']=='implicit-base-constructor'for o in parked['stateIR']['operations'])
    assert not parked.get('fieldInitializers') and '.@Count = unchecked((int)(1));' in parked['source']
    copy,=re.findall(r'var (\w+) = this;',parked['source'])
    assert parked['source'].index('var '+copy)<parked['source'].index('.@Count')
    # A real effect before the call is still refused, also when the receiver is a copy.
    with pytest.raises(ValueError,match='follows other effects'):
        run('01017f'+'2000'+'2102'+'2000'+'4101'+'360208'+'2002'+'4100'+'1006'+'0b',base_constructor_of=30)
    from grea.recovery.code.wasm.candidate_corpus import matched_body_status
    base['receiverClassArguments'] = ['Example']
    body = '002000410010060b'
    recovered = run(body,base_constructor_of=lambda target:target['receiverClassArguments']==['Example'])
    assert recovered['implicitBaseCall'] and recovered['source'] == ''
    assert recovered['dependenciesNotClaimedRestored'] == [61]
    assert matched_body_status(recovered) == 'matched_nonempty'
    assert matched_body_status(dict(source='')) == 'matched_original_noop'
    with pytest.raises(ValueError,match='outside a pending allocation'):
        run(body,base_constructor_of=lambda target:target['receiverClassArguments']==['Other'])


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


def test_two_pre_base_fields_can_share_a_packed_literal_but_cannot_duplicate_a_call():
    base=dict(metadataMethodIndex=61,name='.ctor',owner='Game.Base',static=False,parameters=[],result=VOID,
              evidence={},constructor=True,receiverIdentity='18:30',receiverTypeIndex=30,methodInfoUnused=True)
    read=dict(metadataMethodIndex=70,name='Read',owner='Game.Source',static=True,parameters=[],result=INT,evidence={})
    fields={8:field('int','int','Low','int'),12:field('int','int','High','int')}
    def run(before):
        return lower(bytes.fromhex(before+'2000410010060b'),fields,[],VOID,object_abi=True,
                     calls={('direct',6,0):base,('direct',7,0):read},owner_index=12,
                     receiver_compatible=lambda a,b:True,base_constructor_of=30,field_initializers_allowed=True)

    pair=run('01017e 4282808080102102 20002002a7360208 20002002422088a736020c ')
    low,high=pair['fieldInitializers']
    assert (low['name'],high['name'])==('Low','High')
    assert all('4294967298UL' in f['expression'] for f in (low,high))
    assert '>>' not in low['expression'] and '>>' in high['expression'] and '32UL' in high['expression']
    with pytest.raises(ValueError,match='temporary is not single-use'):
        run('01017f 410010072102 20002002360208 2000200236020c ')


def test_constant_array_literal_before_base_constructor_is_one_field_initializer():
    base=dict(metadataMethodIndex=61,name='.ctor',owner='Game.Base',static=False,parameters=[],result=VOID,evidence={},constructor=True,receiverIdentity='18:30',receiverTypeIndex=30,methodInfoUnused=True)
    fields={8:field('reference','29:999','Values','int[]'),12:field('reference','29:999','Other','int[]')}
    def run(middle,size='02'):
        # values = new int[size]; <element stores and field stores>; base()
        # locals: this, n, MethodInfo, values
        body='01017f'+'41e400280200'+'41'+size+'1005'+'2103'+middle+'2000'+'4100'+'1006'+'0b'
        return lower(bytes.fromhex(body),fields,[dict(name='n',identity='int',storage='int',type='int')],VOID,object_abi=True,calls={('direct',6,0):base},
                     allocators={('direct',5,0):dict(kind='array',sourceHelper=HELPER)},resolve_usage=lambda _:dict(kind='type-info',type=dict(name='int[]')),
                     array_element=lambda name:dict(identity='int',storage='int',type='int'),static_fields=lambda ti:None,
                     owner_index=12,receiver_compatible=lambda a,b:True,base_constructor_of=30,field_initializers_allowed=True)
    element=lambda at,value:'2003'+value+'3602'+at
    publish=lambda at='08':'2000'+'2003'+'3602'+at
    r=run(element('10','4105')+element('14','4107')+publish())
    assert r['fieldInitializers']==[dict(name='Values',expression='(new int[] { unchecked((int)(5)), unchecked((int)(7)) })')]
    assert 'this.'not in r['constructorBody'] and '['not in r['constructorBody']
    # An array without element stores keeps its plain allocation.
    plain=run(publish())['fieldInitializers']
    assert [f['name']for f in plain]==['Values'] and 'new int[unchecked((int)(2))]'in plain[0]['expression'] and '{'not in plain[0]['expression']
    for middle,reason in ((element('10','4105')+publish(),'complete ordered literal'),                       # second element never stored
                          (element('14','4107')+element('10','4105')+publish(),'complete ordered literal'),   # not in index order
                          (element('10','4105')+element('10','4107')+publish(),'complete ordered literal'),   # stored twice
                          (element('10','2001')+element('14','4107')+publish(),'complete ordered literal'),  # element reads a parameter
                          (element('10','4105')+element('14','4107')+publish()+publish('0c'),'escapes its field'),   # shared by two fields
                          (element('10','4105')+publish()+element('14','4107'),'complete ordered literal')):   # stored after publication
        with pytest.raises(ValueError,match=reason):run(middle)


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
    # An open generic type definition (`ldtoken List<>`) keeps its arity: `typeof(List)` does not compile.
    for name,text in (('System.Collections.Generic.List`1','System.Collections.Generic.List<>'),
                      ('System.Collections.Generic.Dictionary`2','System.Collections.Generic.Dictionary<,>')):
        r=lower(bytes.fromhex('00'+'2000'+'41e400280200'+'4100'+'1006'+'360208'+'0b'),fields,[],VOID,object_abi=True,
                resolve_usage=lambda a,name=name:dict(kind='il2cpp-type',type=dict(name=name)),calls={('direct',6,0):get_type})
        assert 'typeof('+text+');'in r['source']


def test_inaccessible_field_store_binds_unique_inlined_property_setter():
    fields={8:dict(field('reference','18:30','Other','Game.Other'),typeDefinitionIndex=30)}
    setter=dict(INT,target='Count',inlinedAccessor=dict(metadataMethodIndex=78,segmentSha256='a'*64,functionIndex=3,sha256='b'*64,accessorKind='setter'))
    writer=lambda ti,offset,op,align:setter if (ti,offset,op)==(30,16,0x36) else None
    r=lower(bytes.fromhex('00'+'2000280208'+'4105'+'360210'+'0b'),fields,[],VOID,object_abi=True,reference_layout=lambda ti,owner=None:{},inlined_write=writer)
    assert re.search(r'greaStateValue\d+\.@Count = unchecked\(\(int\)\(5\)\);',r['source']) and 78 in r['dependenciesNotClaimedRestored']
    with pytest.raises(ValueError,match='Unproved source field offset'):
        lower(bytes.fromhex('00'+'2000280208'+'4105'+'360214'+'0b'),fields,[],VOID,object_abi=True,reference_layout=lambda ti,owner=None:{},inlined_write=writer)
    # A plain one-parameter method with that single effect is called by name; an overload set keeps the parameter type.
    register=lambda overloaded:lambda ti,offset,op,align:dict(identity='int',storage='int',type='int',target='Register',callSetter=True,overloadedSetter=overloaded,
        inlinedAccessor=dict(metadataMethodIndex=78,accessorKind='setter-method'))if (ti,offset,op,align)==(30,16,0x36,2)else None
    body=bytes.fromhex('00'+'2000280208'+'4105'+'360210'+'0b')
    r=lower(body,fields,[],VOID,object_abi=True,reference_layout=lambda ti,owner=None:{},inlined_write=register(False))
    assert re.search(r'\.@Register\(unchecked\(\(int\)\(5\)\)\);',r['source']) and ' = unchecked'not in r['source'].split('@Register')[1]
    assert r['dependenciesNotClaimedRestored']==[78] and any(o['kind']=='inlined-accessor' and o['accessorKind']=='setter-method'for o in r['stateIR']['operations'])
    r=lower(body,fields,[],VOID,object_abi=True,reference_layout=lambda ti,owner=None:{},inlined_write=register(True))
    assert '.@Register(((int)unchecked((int)(5))));'in r['source']
    # A float parameter written from an integer bit pattern still calls the method.
    scale=lambda ti,offset,op,align:dict(identity='float',storage='float',type='float',target='SetScale',callSetter=True,overloadedSetter=False,
        inlinedAccessor=dict(metadataMethodIndex=79,accessorKind='setter-method'))if (ti,offset,op,align)==(30,16,0x38,2)else None
    r=lower(body,fields,[],VOID,object_abi=True,reference_layout=lambda ti,owner=None:{},inlined_write=scale)
    assert re.search(r'\.@SetScale\(System\.BitConverter\.Int32BitsToSingle\(.*\)\);',r['source']) and '@SetScale = 'not in r['source']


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


def test_boxed_enum_requires_matching_scratch_storage_width():
    checks = {('direct',9,0): dict(kind='box', sourceHelper=HELPER)}
    fields = {8: field('reference','object','Boxed','object')}
    backing = dict(identity='sbyte', storage='sbyte', type='sbyte', name='n')
    enum = dict(identity='17:12', type='Mode', storage='byte', enumUnderlying='byte')
    options = dict(object_abi=True, runtime_check=checks.get, static_fields=lambda ti: None,
                   resolve_usage=lambda a: dict(kind='type-info', type=dict(name='Mode', typeDefinitionIndex=12)),
                   value_descriptor=lambda ti: enum)
    body = bytes.fromhex('01017f230041106b22022400200220013a0004200041e400280200200241046a1009360208200241106a24000b')
    lifted = lower(body,fields,[backing],VOID,**options)
    assert '(object)unchecked((Mode)greaSlot4)' in lifted['source']
    enum.update(storage='ushort', enumUnderlying='ushort')
    with pytest.raises(ValueError, match='boxed frame value type differs'):
        lower(body,fields,[backing],VOID,**options)


def test_boxed_byte_boolean_needs_a_canonical_value_on_every_reaching_frame_write():
    checks = {('direct',9,0): dict(kind='box',sourceHelper=HELPER)}
    fields = {8:field('reference','object','Boxed','object')}
    boolean = dict(identity='bool',storage='bool',type='bool')
    options = dict(object_abi=True,runtime_check=checks.get,static_fields=lambda ti:None,
                   resolve_usage=lambda _:dict(kind='type-info',type=dict(name='bool',typeDefinitionIndex=12)),
                   value_descriptor=lambda ti:boolean if ti==12 else None)
    # Two definitions of the spilled i32 merge. The independent byte at frame+15 supplies the box.
    prologue = '01027f 230041106b22022400 '
    suffix = ' 2000 41e400280200 2002410f6a 1009 360208 200241106a24000b'
    write = '200220033a000f'

    def replay(code):
        body = bytes.fromhex(prologue+code+suffix)
        args = (body,fields,[dict(INT,name='n')],VOID)
        hints = []
        lower(*args,**options,diagnostic=True,frame_hints=hints)
        assert any(at==15 and d.get('boxedScalar') for at,d in hints)
        return lower(*args,**options,frame_plan=hints)

    branch = '20010440 2001410171 2103 05 200145 2103 0b '
    good = replay(branch+write)
    assert 'bool greaSlot15 = default;' in good['source'] and '(object)greaSlot15' in good['source']
    # The store executes in both branches. Discarding either one would fabricate an initialized byte.
    paths = '20010440 200241013a000f 05 200241003a000f 0b'
    assert '(object)greaSlot15' in replay(paths)['source']
    for bad in (branch.replace('200145','2001'),branch.replace('200145','418002'),branch.replace('410171','410172')):
        with pytest.raises(ValueError):
            replay(bad+write)
    for code in (paths.replace('200241003a000f',''),paths.replace('000f 0b','000e 0b')):
        with pytest.raises(ValueError):
            replay(code)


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
    call=bytes.fromhex('002000410010060b')
    result=lower(call,{},[dict(n,byRef='ref')],to_string['result'],static=True,**opts)
    assert '@n.@ToString()' in result['source']
    with pytest.raises(ValueError,match='definite write'):
        lower(call,{},[dict(n,byRef='out')],to_string['result'],static=True,**opts)
    with pytest.raises(ValueError,match='type or offset differs'):
        lower(call,{},[dict(n,byRef='ref',type='uint',identity='uint',storage='uint')],to_string['result'],static=True,**opts)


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


def test_inlined_method_on_a_loaded_field_receiver_becomes_a_call():
    # `this.client.Destroy()` where Destroy is `m_handler = null` on a private field the caller cannot name.
    destroy=dict(metadataMethodIndex=99,name='Destroy',result=VOID,receiverTypeIndex=30,evidence={},parameters=[],
                 nodes=[(0x20,0),(0x41,0),(0x36,2,88)])
    twice=dict(destroy,metadataMethodIndex=100,name='Twice',nodes=[(0x20,0),(0x41,0),(0x36,2,88),(0x20,0),(0x41,0),(0x36,2,92)])
    fields={8:dict(field('reference','18:30','client','Game.Other'),typeDefinitionIndex=30)}
    opts=dict(object_abi=True,receiver_compatible=lambda a,b:a==b,reference_layout=lambda ti,owner=None:{})
    body='00'+'2000'+'280208'+'4100'+'360258'+'0b'
    r=lower(bytes.fromhex(body),fields,[],VOID,inline_bodies=lambda ti:[destroy]if ti==30 else[],**opts)
    assert re.search(r'var (greaStateValue\w+) = this\.@client;\s*\1\.@Destroy\(\);',r['source']) and 99 in r['dependenciesNotClaimedRestored']
    # a callee that reads `this` again needs a caller local; a loaded receiver is used once
    body='00'+'2000'+'280208'+'4100'+'360258'+'2000'+'280208'+'4100'+'36025c'+'0b'
    with pytest.raises(ValueError):lower(bytes.fromhex(body),fields,[],VOID,inline_bodies=lambda ti:[twice]if ti==30 else[],**opts)


@pytest.mark.parametrize('stored,load,expected',[
    ('long','280208','unchecked((int)(this.@Value))'),
    ('ulong','280208','unchecked((int)(this.@Value))'),
    ('int','2d0008','unchecked((byte)(this.@Value))'),
    ('int','2c0008','unchecked((sbyte)(this.@Value))'),
    ('float','280208','System.BitConverter.SingleToInt32Bits(this.@Value)'),
])
def test_narrow_or_reinterpreting_field_read_names_the_bits_it_observes(stored,load,expected):
    from recovery.code.wasm.test_wasm_state_methods import field
    fields={8:field(stored,stored,'Value',stored)}
    r=lower(bytes.fromhex('00'+'2000'+load+'0b'),fields,[],INT,object_abi=True)
    assert expected in r['source']
    assert [e['readAs'] for e in r['stateIR']['operations'] if e['kind']=='reinterpreted-field-read']
    # partial-width stores and reads wider than the field are not reinterpretations
    with pytest.raises(ValueError,match='width or alignment'):
        lower(bytes.fromhex('00'+'2000'+'4101'+'3a0008'+'0b'),{8:field('int','int','Value','int')},[],VOID,object_abi=True)
    with pytest.raises(ValueError,match='width or alignment'):
        lower(bytes.fromhex('00'+'2000'+'280208'+'0b'),{8:field('bool','bool','Value','bool')},[],INT,object_abi=True)


def test_inlined_method_with_constant_argument_becomes_a_call():
    set_count=dict(metadataMethodIndex=98,name='Reset',result=VOID,receiverTypeIndex=30,evidence={},parameters=[dict(INT)],
                   nodes=[(0x20,0),(0x20,1),(0x36,2,12)])
    other=dict(name='other',identity='18:30',storage='reference',type='Game.Other',typeDefinitionIndex=30)
    opts=dict(object_abi=True,inline_bodies=lambda ti:[set_count]if ti==30 else[],receiver_compatible=lambda a,b:a==b)
    r=lower(bytes.fromhex('00'+'2001'+'4105'+'36020c'+'0b'),{},[other],VOID,**opts)
    assert '@other.@Reset(unchecked((int)(5)));'in r['source']


def test_inlined_argument_from_a_reused_receiver_local_is_not_this():
    from grea.recovery.code.wasm.wasm_state_ir import _lower
    set_target=dict(metadataMethodIndex=98,name='SetTarget',result=VOID,receiverTypeIndex=30,evidence={},
                    parameters=[dict(identity='18:30',storage='reference',type='Game.Other',typeDefinitionIndex=30)],
                    nodes=[(0x20,0),(0x20,1),(0x36,2,12)])
    other=dict(name='other',identity='18:30',storage='reference',type='Game.Other',typeDefinitionIndex=30)
    opts=dict(object_abi=True,general=True,owner_type='Game.Other',owner_index=30,receiver_compatible=lambda a,b:a==b,
              inline_bodies=lambda ti:[set_target]if ti==30 else[],reference_layout=lambda ti,owner=None:{})
    lift=lambda body:_lower(bytes.fromhex('00'+body+'0b'),{},[other],VOID,**opts)['source']
    assert lift('2001'+'2000'+'36020c').strip()=='@other.@SetTarget(this);'
    # LLVM reuses local 0 for `other`: passing it is not passing `this`
    try:
        source=lift('2001'+'2100'+'2001'+'2000'+'36020c')
    except ValueError:
        return
    assert 'SetTarget(this)' not in source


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


def _leb(value):
    out=b''
    while True:
        byte=value&0x7f;value>>=7
        if value==0 and not byte&0x40:return (out+bytes([byte])).hex()
        out+=bytes([byte|0x80])


def _exit_chain(count):
    # block { repeat: flag = (code == k); if (flag) leave the block; this.Count = k } return flag
    step=lambda k:'2001'+'41'+_leb(k)+'46'+'2202'+'0d00'+'2000'+'41'+_leb(k)+'360208'
    return bytes.fromhex('01017f'+'0240'+''.join(step(k)for k in range(count))+'0b'+'20020b')


def _brace_depth(text):
    depth=best=0
    for ch in text:
        if ch=='{':depth+=1;best=max(best,depth)
        elif ch=='}':depth-=1
    return best


def test_wide_jump_table_emits_sibling_case_scopes_and_preserves_every_exit(tmp_path):
    from grea.recovery.code.wasm.wasm_inspection import leb
    from recovery.code.wasm.test_erased_receiver import run_managed

    count = 255
    targets = [*reversed(range(count - 1)), count - 1]
    table = b'\x0e' + leb(count - 1) + b''.join(leb(i) for i in targets)
    exits = b''.join(bytes.fromhex('0b41' + _leb(i) + '0f') for i in range(count))
    body = b'\x00' + b'\x02\x40' * count + b'\x20\x00' + table + exits + b'\x0b'
    integer = dict(type='int', identity='int', storage='int')
    source = lower(body, {}, [dict(integer, name='selector')], integer, static=True, object_abi=True)['source']
    assert _brace_depth(source) <= 2
    assert len(set(re.findall(r'^greaBlock\d+_end: ;$', source, re.M))) == count
    run_managed(tmp_path, 'class Probe { static int Read(int selector) {\n' + source + '''
    }
    static int Main() {
        for (int i = -1; i <= 256; i++)
            if (Read(i) != (i >= 0 && i < 254 ? 253-i : 254)) return 1;
        return 0;
    } }''')


def test_long_early_exit_chains_are_emitted_flat_and_keep_their_results(tmp_path):
    import json,subprocess
    from grea.recovery.code.wasm.wasm_state_ir import FLATTEN_BRANCH_DEPTH
    from recovery.code.js.test_code_draft_compile import toolchain
    fields={8:field('int','int','Count','int')};result=dict(identity='int',type='int',storage='int')
    parameters=[dict(name='code',identity='int',storage='int')]
    short=lower(_exit_chain(3),fields,parameters,result,object_abi=True)['source']
    # Below the limit the nested shape is unchanged.
    assert 'greaJoin'not in short and _brace_depth(short)==3 and short.count('} else {')==2
    deep=lower(_exit_chain(70),fields,parameters,result,object_abi=True)['source']
    assert _brace_depth(deep)==FLATTEN_BRANCH_DEPTH and deep.count('this.@Count =')==70
    labels=re.findall(r'^(greaJoin\d+): ;$',deep,re.M)
    assert len(labels)==70-FLATTEN_BRANCH_DEPTH and len(set(labels))==len(labels)
    assert all(deep.count('goto '+label+';')==1 for label in labels)
    stores=[int(v)for v in re.findall(r'this\.@Count = unchecked\(\(int\)\((\d+)\)\);',deep)]
    assert stores==list(range(70))
    tools,references=toolchain()
    harness=tmp_path/'Check.cs'
    harness.write_text('class Owner { public int Count = -1;\npublic int F(int code) {\n'+deep+'\n}\nstatic void Main() {'
        ' foreach (int code in new[] { -1, 0, 1, 35, 69, 70 }) { var owner = new Owner(); int flag = owner.F(code);'
        ' System.Console.Write(flag + ":" + owner.Count + " "); } } }')
    target=tmp_path/'Check.dll'
    compiled=subprocess.run([tools['dotnet'],tools['compiler'],'-nologo','-target:exe','-out:'+str(target),
                             *['-r:'+r for r in references],str(harness)],capture_output=True,text=True,timeout=120)
    assert compiled.returncode==0,compiled.stdout+compiled.stderr
    (tmp_path/'Check.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm='net8.0',framework=dict(name='Microsoft.NETCore.App',version='8.0.0')))))
    executed=subprocess.run([tools['dotnet'],str(target)],capture_output=True,text=True,timeout=60)
    assert executed.returncode==0,executed.stdout+executed.stderr
    # No match runs every store; a match at k leaves the block after k stores.
    assert executed.stdout.split()==['0:69','1:-1','1:0','1:34','1:68','0:69']


def test_checked_reference_cast_and_open_type_parameter_values():
    cast=lambda exact:dict(kind='checked-cast',exactClass=exact,sourceHelper=HELPER)
    checks=lambda exact:{('direct',9,0):dict(kind='isinst',sourceHelper=HELPER),('direct',10,0):cast(exact)}.get
    other=dict(name='other',identity='object',storage='reference',type='object')
    thing=dict(identity='18:12',storage='reference',type='Game.Thing',typeDefinitionIndex=12)
    ir=lambda body,result,exact=False,sealed=False,usage=None:lower(bytes.fromhex(body),{},[other],result,static=True,object_abi=True,runtime_check=checks(exact),
        resolve_usage=lambda a:usage or dict(kind='type-info',type=THING),static_fields=lambda ti:None,owner_index=99,receiver_compatible=lambda a,b:a==b,
        allocation_facts=lambda ti:dict(valueType=False,abstract=False,generic=False,sealed=sealed))
    # return (Thing)other;
    r=ir('00'+'2000'+'41e400280200'+'100a'+'0b',thing)
    assert re.search(r'var (greaStateValue\d+) = \(\(Game\.Thing\)@other\);\nreturn \1;',r['source'])
    assert [o for o in r['stateIR']['operations']if o['kind']=='checked-cast']==[dict(instruction=4,kind='checked-cast',type='Game.Thing',source=HELPER)]
    # return other as Thing;  -- the compiler follows the type test with a cast that cannot fail.
    r=ir('00'+'2000'+'41e400280200'+'1009'+'41e400280200'+'100a'+'0b',thing)
    assert ' as Game.Thing;'in r['source'] and '((Game.Thing)'not in r['source']
    assert [o.get('redundant')for o in r['stateIR']['operations']if o['kind']=='checked-cast']==[True]
    # A comparison of the object's class with the target is a cast only for a sealed target.
    with pytest.raises(ValueError,match='exact-class cast to a type that is not sealed'):ir('00'+'2000'+'41e400280200'+'100a'+'0b',thing,exact=True)
    assert '((Game.Thing)@other)'in ir('00'+'2000'+'41e400280200'+'100a'+'0b',thing,exact=True,sealed=True)['source']
    # The class of an open type parameter: `(T)x` always, `x as T` only with a reference constraint.
    opened=dict(identity='method-var:3:0',storage='reference',type='T')
    usage=lambda reference:dict(kind='type-info',type=dict(name='T',openIdentity='method-var:3:0',openBound=None,openReference=reference))
    r=ir('00'+'2000'+'41e400280200'+'100a'+'0b',opened,usage=usage(False))
    assert re.search(r'var (greaStateValue\d+) = \(\(T\)@other\);\nreturn \1;',r['source'])
    assert ' as T;'in ir('00'+'2000'+'41e400280200'+'1009'+'0b',opened,usage=usage(True))['source']
    with pytest.raises(ValueError,match='without a reference constraint'):ir('00'+'2000'+'41e400280200'+'1009'+'0b',opened,usage=usage(False))
    with pytest.raises(ValueError,match='exact-class cast to an open type parameter'):ir('00'+'2000'+'41e400280200'+'100a'+'0b',opened,exact=True,usage=usage(True))


def test_null_of_an_open_method_type_parameter_is_spelled_default():
    opened=dict(identity='method-var:3:0',storage='reference',type='T')
    other=dict(name='other',identity='object',storage='reference',type='object')
    r=lower(bytes.fromhex('00'+'4100'+'0b'),{},[other],opened,static=True,object_abi=True)
    assert 'return default(T);'in r['source'] and 'null'not in r['source']
    # An ordinary reference keeps `null`.
    r=lower(bytes.fromhex('00'+'4100'+'0b'),{},[other],dict(identity='18:12',storage='reference',type='Game.Thing'),static=True,object_abi=True)
    assert 'return null;'in r['source']


def test_default_on_a_class_parameter_follows_its_own_constraint(tmp_path):
    from grea.recovery.code.wasm.wasm_shared_instances import InstanceContext
    from recovery.code.wasm.test_erased_receiver import run_managed
    context = InstanceContext(None, {})
    context.default_identities = {'class-var:3:0'}
    opened = dict(identity='class-var:3:0', storage='reference', type='T')
    body = bytes.fromhex('00 4100 0b')
    def source(td):
        return lower(body, {}, [], td, static=True, object_abi=True, open_context=context)['source']
    unbounded = source(opened)
    bounded = source(dict(opened, identity='class-var:4:0'))
    assert 'return default(T);' in unbounded and 'return null;' in bounded
    run_managed(tmp_path, """
interface IItem {}
struct Value : IItem {}
class Item : IItem {}
class A<T> where T : IItem, new() { public static T Read() { """+unbounded+""" } }
class B<T> where T : class, IItem { public static T Read() { """+bounded+""" } }
class Program { static int Main() { return A<Item>.Read() == null && A<Value>.Read().Equals(default(Value))
        && B<Item>.Read() == null ? 0 : 1; } }
""")


def test_unbox_read_at_once_is_a_value_cast():
    other=dict(name='other',identity='object',storage='reference',type='object')
    INT=dict(identity='int',storage='int',type='int');FLOAT=dict(identity='float',storage='float',type='float')
    ir=lambda body,result,desc=INT:lower(bytes.fromhex(body),{},[other],result,static=True,object_abi=True,owner_index=99,
        runtime_check={('direct',10,0):dict(kind='unbox',sourceHelper=HELPER)}.get,resolve_usage=lambda a:dict(kind='type-info',type=THING),
        static_fields=lambda ti:None,value_descriptor=lambda ti:desc if ti==12 else None)
    # return (int)other;
    r=ir('00'+'2000'+'41e400280200'+'100a'+'280200'+'0b',INT)
    assert re.search(r'var (greaStateValue\d+) = \(\(int\)@other\);\nreturn \1;',r['source'])
    assert [o['type']for o in r['stateIR']['operations']if o['kind']=='unbox']==['int']
    assert '((float)@other)'in ir('00'+'2000'+'41e400280200'+'100a'+'2a0200'+'0b',FLOAT,FLOAT)['source']
    # A read at another width or offset, or a kept address (struct unboxing), is not this form.
    for tail in ('2a0200','280204','1a4100'):
        with pytest.raises(ValueError,match='not read at once at its own width'):ir('00'+'2000'+'41e400280200'+'100a'+tail+'0b',INT)
    with pytest.raises(ValueError,match='not read at once at its own width'):
        ir('00'+'2000'+'41e400280200'+'100a'+'280200'+'0b',INT,dict(identity='18:12',storage='reference',type='Game.Thing'))


def test_virtual_method_lookup_feeds_a_delegate_of_the_same_object():
    ctor=dict(metadataMethodIndex=60,name='.ctor',owner='Game.Thing',static=False,parameters=[dict(identity='object',storage='reference',type='object'),dict(identity='method-pointer',storage='method-pointer',type='System.IntPtr')],
              result=VOID,evidence={},constructor=True,delegateConstructor=True,receiverIdentity='18:12',receiverTypeIndex=12,methodInfoUnused=True)
    groups={72:dict(metadataMethodIndex=72,name='Run',static=False,owner='Game.Thing',declaringType=12,virtual=True,sealed=False)}
    item=dict(field('reference','18:12','Item','Game.Thing'),typeDefinitionIndex=12)
    options=dict(calls={('direct',6,0):ctor},allocators={('direct',5,0):dict(sourceHelper=HELPER)},allocation_facts=lambda ti:dict(valueType=False,abstract=False,generic=False),
                 method_group=groups.__getitem__,runtime_check={('direct',9,0):dict(kind='virtual-method-lookup',sourceHelper=HELPER)}.get,
                 virtual_method=lambda ti,slot:72 if (ti,slot)==(12,27)else None)
    body=lambda receiver,looked,slot='411b':'01017f'+'41e40028020010052202'+receiver+looked+slot+'1009'+'41001006'+'200020023602080b'
    # this.Item = new Thing(this.Run)  -- the virtual method is looked up on the delegate's own target.
    r=object_ir(body('2000','2000'),{8:item},**options)
    assert 'new Game.Thing(this.@Run)'in r['source'] and 'base.'not in r['source']
    proof,=[o for o in r['stateIR']['operations']if o['kind']=='virtual-method-lookup']
    assert (proof['slot'],proof['metadataMethodIndex'])==(27,72)
    with pytest.raises(ValueError,match='no unique declaration in the receiver type'):object_ir(body('2000','2000','411c'),{8:item},**options)
    # Looked up on one object and bound to another is not a C# method group.
    with pytest.raises(ValueError,match='looked up on another object'):object_ir(body('2000280208','2000'),{8:item},**options)


def test_interface_invoker_through_a_closed_generic_interface():
    invokers={('direct',10,0):dict(kind='interface',arguments=[0x7f],results=[],structReturn=False,evidence={})}
    seen=[]
    def target(info,definition,slot,arguments=None):
        seen.append((definition,slot,[a['name']for a in arguments or[]]))
        return dict(metadataMethodIndex=51,name='Use',owner='Game.IBag<int>',static=False,parameters=[INT],result=VOID,evidence={},invoker='interface',
                    receiverIdentity='generic:Game.IBag<int>',receiverTypeName='Game.IBag<int>',receiverTypeIndex=40,receiverClassArguments=arguments,closedGenericInterface=True)
    usage=dict(kind='type-info',type=dict(name='Game.IBag<int>',definition=dict(typeDefinitionIndex=40),arguments=[dict(name='int')]))
    bag=dict(name='bag',identity='generic:Game.IBag<int>',storage='reference',type='Game.IBag<int>',genericDefinitionIndex=40,genericArguments=[dict(name='int')])
    thing=dict(name='thing',identity='18:12',storage='reference',type='Game.Thing',typeDefinitionIndex=12)
    ir=lambda parameter,**extra:lower(bytes.fromhex('00'+'4102'+'41e400280200'+'2001'+'4107'+'100a'+'0b'),{},[parameter],VOID,object_abi=True,resolve_usage=lambda a:usage,
        static_fields=lambda ti:None,owner_index=12,receiver_compatible=lambda a,b:True,invoker=invokers.get,virtual_target=target,**extra)
    # bag.Use(7) dispatched through IBag<int>, slot 2
    r=ir(bag)
    assert '@bag.@Use(unchecked((int)(7)));'in r['source'] and seen==[(40,2,['int'])]
    # A receiver of another static type is not written as a plain call, even where a definition-level test would pass.
    with pytest.raises(ValueError,match='not proven to be that closed interface'):ir(thing)
    # A proven conversion to the closed interface is written as that cast.
    r=ir(dict(bag,name='list',identity='generic:Game.IList<int>',type='Game.IList<int>',genericDefinitionIndex=41),reference_assignable=lambda value,wanted:wanted.get('genericDefinitionIndex')==40)
    assert '((Game.IBag<int>)@list).@Use(unchecked((int)(7)));'in r['source']


def test_reviewed_metadata_value_helper_reads_the_usage_it_makes_ready():
    # this.Name = "ready", with the literal made ready where it is used: helper(&usage), called directly or through its table slot.
    checks={('direct',9,0):dict(kind='metadata-value',sourceHelper=HELPER),('indirect',77,3):dict(kind='metadata-value',sourceHelper=HELPER)}
    fields={8:field('reference','string','Name','string')}
    usage=lambda address:dict(kind='string-literal',text='ready')
    for call in ('1009','41cd00'+'110300'):
        r=lower(bytes.fromhex('00'+'2000'+'41e400'+call+'360208'+'0b'),fields,[],VOID,object_abi=True,runtime_check=checks.get,resolve_usage=usage)
        assert 'this.@Name = "ready";'in r['source']
        assert [(e['address'],e['source'])for e in r['stateIR']['operations']if e['kind']=='metadata-value']==[(100,HELPER)]
    # Any other function called with a constant is a call like any other, and is not known here.
    with pytest.raises(ValueError):lower(bytes.fromhex('00'+'2000'+'41e400'+'100a'+'360208'+'0b'),fields,[],VOID,object_abi=True,runtime_check=checks.get,resolve_usage=usage)


def test_narrow_frame_reference_uses_the_original_signed_cell_and_unsigned_load():
    desc=dict(storage='short',identity='short',type='short')
    adjust=dict(metadataMethodIndex=81,name='Adjust',owner='Example',static=True,
                parameters=[dict(desc,byRef='ref')],result=VOID,evidence={})
    body=bytes.fromhex('01017f230041106b22022400'+'200241003b010e'+'2002410e6a41001006'
                       +'20022f010e'+'200241106a24000b')
    opts=dict(object_abi=True,calls={('direct',6,0):adjust})
    hints=[]
    lower(body,{},[],INT,diagnostic=True,frame_hints=hints,**opts)
    assert hints and hints[0][0]==14
    src=lower(body,{},[],INT,frame_plan=hints,**opts)['source']
    assert 'short greaSlot14 = default;' in src and 'Example.@Adjust(ref greaSlot14)' in src
    assert 'unchecked((ushort)greaSlot14)' in src
    missing=body.replace(bytes.fromhex('200241003b010e'),b'')
    with pytest.raises(ValueError,match='before definite write'):
        lower(missing,{},[],INT,frame_plan=hints,**opts)


def test_narrow_ref_cell_is_discovered_before_a_neighboring_reference_is_typed():
    gate = dict(storage='reference', identity='object', type='object')
    taken = dict(storage='bool', identity='bool', type='bool')
    enter = dict(metadataMethodIndex=81, name='Enter', owner='System.Threading.Monitor', static=True,
                 parameters=[gate, dict(taken, byRef='ref')], result=VOID, evidence={})
    # A one-byte flag immediately precedes a four-byte reference. The prior
    # zero store alone cannot distinguish it from an untyped word.
    body = bytes.fromhex('01017f230041106b22022400'
                         '2002410036020c200241003a000b2002200036020c'
                         '200228020c2002410b6a41001006'
                         '200241106a24000b')
    opts = dict(static=True, object_abi=True, calls={('direct', 6, 0): enter})
    parameters = [dict(gate, name='gate')]
    hints = []
    lower(body, {}, parameters, VOID, diagnostic=True, frame_hints=hints, **opts)
    assert (11, dict(size=1, alignment=1, fields={0: taken})) in hints
    receiver, = [plan for offset, plan in hints if offset == 12]
    assert receiver['size'] == 4 and receiver['fields'][0]['storage'] == 'reference'
    source = lower(body, {}, parameters, VOID, frame_plan=hints, **opts)['source']
    assert ' = greaSlot12;' in source and 'Monitor.@Enter(' in source and ', ref greaSlot11)' in source


def reference_select_fixture(entry='Main'):
    from recovery.code.wasm.test_enumerator_loops import encode
    reference = dict(identity='object',storage='reference',type='object')
    params = [dict(reference,name='first'),dict(reference,name='second'),
              dict(INT,name='takeFirst'),dict(INT,name='takeSecond')]
    # The carried i32 starts at zero and may be assigned either reference.
    # The first read is emitted before visiting the managed back-edge definition.
    loop = [(0x02,),(0x03,),
            (0x20,0),(0x20,1),(0x20,6),(0x45,),(0x1b,),
            (0x20,5),(0x20,2),(0x20,3),(0x20,6),(0x45,),(0x1b,),(0x1b,),(0x21,5),
            (0x20,6),(0x41,1),(0x6a,),(0x22,6),(0x41,2),(0x48,),(0x0d,0),
            (0x0b,),(0x0b,),(0x20,5),(0x0b,)]

    def restore(rows):
        return lower(encode(rows,2),{},params,reference,static=True,object_abi=True)['source']

    body = restore(loop)
    with pytest.raises(ValueError):
        restore([(0x41,1),(0x21,5),*loop])
    return '''sealed class ReferenceSelectFixture {
    static object Carry(object first, object second, int takeFirst, int takeSecond) { BODY }
    public static int ENTRY() {
        var one = new object();
        var two = new object();
        if (Carry(one,two,0,0) != null) return 1;
        if (!object.ReferenceEquals(Carry(one,two,1,0),one)) return 2;
        if (!object.ReferenceEquals(Carry(one,two,0,1),two)) return 3;
        if (!object.ReferenceEquals(Carry(one,two,1,1),two)) return 4;
        if (Carry(one,null,1,1) != null) return 5;
        return 0;
    }
}'''.replace('BODY',body).replace('ENTRY',entry)


def test_select_infers_a_reference_from_the_zero_initialized_loop_web(tmp_path):
    from recovery.code.wasm.test_erased_receiver import run_managed
    run_managed(tmp_path,reference_select_fixture())


def test_box_raw_frame_words_checks_both_halves():
    box={('direct',9,0):dict(kind='box',sourceHelper=HELPER)}
    fields={8:field('reference','object','Boxed','object')}
    desc=dict(identity='ulong',storage='ulong',type='ulong')
    opts=dict(object_abi=True,static_fields=lambda ti:None,runtime_check=box.get,
              resolve_usage=lambda a:dict(kind='type-info',type=dict(name='ulong',typeDefinitionIndex=12)),
              value_descriptor=lambda ti:desc)
    pre='01017f230041106b220224002002417f360200'
    high='20024101360204'
    tail='200041e40028020020021009360208200241106a24000b'
    result=lower(bytes.fromhex(pre+high+tail),fields,[],VOID,**opts)['source']
    assert 'uint greaFrameWord0 = 0u;' in result and 'uint greaFrameWord4 = 0u;' in result and '<< 32' in result
    assert 'System.BitConverter' not in result
    with pytest.raises(ValueError,match='boxed frame'):
        lower(bytes.fromhex(pre+tail),fields,[],VOID,**opts)


def test_constant_value_array_field_respects_registered_stride_and_padding():
    record=dict(identity='17:10',storage='struct',type='Point',typeDefinitionIndex=10,
                arrayValueLayout=dict(stride=12,fields={0:field('int','int','x','int'),8:field('int','int','y','int')}))
    arg=dict(identity='point-array',type='Point[]',storage='reference',name='points')
    def recover(offset):
        return lower(bytes.fromhex('0020012802')+bytes([offset,0x0b]),{},[arg],INT,object_abi=True,
                     array_element=lambda name:record)
    lifted=recover(36)
    assert '@points[1].@y' in lifted['source']
    assert any(op['kind']=='value-array-field-read' and op['index']==1 for op in lifted['stateIR']['operations'])
    with pytest.raises(ValueError, match='field offset'):
        recover(32)


def test_literal_system_type_argument_records_the_consumed_metadata_operand():
    from grea.recovery.code.wasm.component_constructors import bound_calls
    typ=dict(identity='18:5',storage='reference',type='System.Type')
    get_type=dict(metadataMethodIndex=70,name='GetTypeFromHandle',owner='System.Type',static=True,typeofCall=True,
                  parameters=[dict(identity='type-handle',storage='type-handle',type='System.RuntimeTypeHandle')],
                  result=typ,evidence={},methodInfoUnused=True)
    use=dict(metadataMethodIndex=71,name='Use',owner='Host',static=True,parameters=[typ],result=VOID,
             evidence={},methodInfoUnused=True)
    calls={('direct',6,0):get_type,('direct',7,0):use}
    resolve=lambda address:dict(kind='il2cpp-type',type=dict(name='Game.Thing'),address=address)
    body=bytes.fromhex('00 41e400 280200 4100 1006 4100 1007 0b')
    fragment=lower(body,{},[],VOID,object_abi=True,resolve_usage=resolve,calls=calls)
    assert bound_calls(fragment)==[(71,None,100)]
    argument=lower(bytes.fromhex('00 2000 4100 1007 0b'),{},[dict(typ,name='argument')],VOID,static=True,object_abi=True,calls=calls)
    assert not bound_calls(argument)


def test_method_context_pointer_and_info_must_use_same_kind_and_slot():
    usage=dict(kind='generic-method',metadataMethodIndex=17,methodSpecIndex=33,classArguments=[],methodArguments=[dict(name='string')])
    target=dict(metadataMethodIndex=18,name='Find<string>',owner='Store',static=True,parameters=[],
                result=INT,genericSpecification=dict(methodSpecIndex=34),evidence={})
    callee=dict(usage,metadataMethodIndex=18,methodSpecIndex=34)
    def context(u,at,n,sig,*,method_context):
        assert method_context and u==usage and at==4 and n==0
        return dict(target=target,pushes=[],parameters=0,calleeUsage=callee,evidence={})
    def run(info,pointer):
        body='01017f41c8012802002101'+info+pointer+'2802041104000b'
        return lower(bytes.fromhex(body),{},[],INT,static=True,object_abi=True,resolve_usage=lambda a:usage,
                     rgctx_call=context,call_signatures={4:dict(params=[127],results=[127])})
    method='200128021c280204'
    assert 'Store.@Find<string>()' in run(method,method)['source']
    with pytest.raises(ValueError,match='MethodInfo differs'):
        run('20012802102802e000280204',method)
    with pytest.raises(ValueError,match='MethodInfo differs'):
        run('200128021c280200',method)


def test_indexed_value_array_reads_use_registered_stride_and_real_field_width():
    record=dict(identity='point',type='Point',storage='struct',typeDefinitionIndex=3,
                arrayValueLayout=dict(stride=12,fields={8:field('float','float','z','float')}))
    array=dict(identity='points',type='Point[]',storage='reference',name='points')
    def run(stride,offset):
        return lower(bytes([0,32,1,32,2,65,stride,108,106,42,2,offset,11]),{},[array,INDEX],
                     dict(identity='float',type='float',storage='float'),object_abi=True,array_element=lambda _:record)
    assert '].@z' in run(12,24)['source']
    with pytest.raises(ValueError,match='element'):
        run(8,24)
    with pytest.raises(ValueError,match='field offset'):
        run(12,20)


def test_nested_array_fields_use_original_stride_and_write_the_array_element(tmp_path):
    from grea.recovery.code.wasm.wasm_value_abi import array_value_fields
    from recovery.code.wasm.test_erased_receiver import run_managed
    component = dict(field('float','float','x','float'), sourceFieldVisibility=6, metadataFieldIndex=8)
    segment = dict(identity='point',type='Point',storage='struct',typeDefinitionIndex=2,target='point',
                   sourceFieldVisibility=6,metadataFieldIndex=5)
    def record(outer):
        layouts={1:(16,{4:outer}), 2:(8,{0:component,4:dict(component,target='y',metadataFieldIndex=9)})}
        leaves=array_value_fields(1,layouts.__getitem__)
        return dict(identity='vertex',type='Vertex',storage='struct',typeDefinitionIndex=1,
                    arrayValueLayout=dict(stride=16,fields=leaves))
    array=dict(identity='vertices',type='Vertex[]',storage='reference',name='a')
    floating=dict(type='float',identity='float',storage='float',name='value')
    indexed=bytes.fromhex('2000 2001 4110 6c 6a')
    def run(item,member=24):
        body=b'\x00'+indexed+bytes([32,2,0x38,2,member])+indexed+bytes([0x2a,2,member,11])
        return lower(body,{},[array,dict(INDEX,name='index'),floating],floating,static=True,object_abi=True,array_element=lambda _:item)
    lifted=run(record(segment))
    effects=[op for op in lifted['stateIR']['operations'] if op['kind'].startswith('value-array-field-')]
    assert [(op['kind'],op['offset'],op['memberPath']) for op in effects]==[
        ('value-array-field-write',8,[5,9]),('value-array-field-read',8,[5,9])]
    source='''struct Point { public float x,y; }
struct Vertex { public Point point; }
class Probe {
    static float Change(Vertex[] a,int index,float value) { BODY }
    static int Main() {
        var a=new Vertex[2]; a[0].point.y=2; a[1].point.x=7;
        return Change(a,1,-3)==-3 && a[0].point.y==2 && a[1].point.y==-3 && a[1].point.x==7 ? 0 : 1;
    }
}'''.replace('BODY',lifted['source'])
    run_managed(tmp_path,source)
    with pytest.raises(ValueError,match='writable source field'):
        run(record(dict(segment,sourceFieldReadonly=True)))
    for changed in (dict(sourceFieldVisibility=1),dict(sourceExplicitLayout=True),dict(targetApiAdapter=True)):
        with pytest.raises(ValueError,match='field offset'):
            run(record(dict(segment,**changed)))
    with pytest.raises(ValueError,match='field offset'):
        run(record(segment),28)


def test_inlined_store_forwarder_calls_the_whole_public_method_once():
    bag = dict(name='bag', identity='closed:Game.Bag<int>', storage='reference', type='Game.Bag<int>')
    usage = dict(kind='generic-method', metadataMethodIndex=90, methodSpecIndex=5,
                 classArguments=[dict(name='int')], methodArguments=[])
    method = dict(metadataMethodIndex=90, name='Apply', receiverTypeName=bag['type'], receiverIdentity=bag['identity'],
                  owner=bag['type'], static=False, parameters=[INT]*3, result=VOID, evidence={},
                  genericSpecification=dict(methodSpecIndex=5, classArguments=['int'], methodArguments=[]))
    stores = [(2,(0x36,2,28)), (3,(0x36,2,24))]
    def resolve(context, offset, count, signature):
        assert (context,offset,count) == (usage,8,2)
        return dict(target=method, pushes=[('param',0),('param',1)], parameters=4, receiverStores=stores,
                    evidence=dict(stores=stores))
    chain = '2004 280210 2802e000 280208 '
    source = ('01017f 41c8012802002104 2000 2001 '+chain+chain+
              '280204110300 2000200236021c 20004100360218 0b')
    options = dict(static=True, object_abi=True, resolve_usage=lambda _:usage, rgctx_call=resolve,
                   call_signatures={3:dict(params=[127]*3, results=[])})
    params = [bag,dict(INT,name='first'),dict(INT,name='second')]
    result = lower(bytes.fromhex(source), {}, params, VOID, **options)
    assert result['source'].count('@bag.@Apply(') == 1
    assert '@first' in result['source'] and '@second' in result['source']
    assert result['dependenciesNotClaimedRestored'] == [90]
    assert any(op['kind']=='inlined-generic-store-forwarder' for op in result['stateIR']['operations'])
    with pytest.raises(ValueError, match='differs after dispatch'):
        lower(bytes.fromhex(source.replace('20004100360218','20014100360218')), {}, params, VOID, **options)


def test_private_nullable_constructor_requires_an_unaliased_frame_and_original_field():
    from grea.recovery.code.wasm.wasm_inlined_effects import NULLABLE_BOOLEAN_STORE, private_nullable_store
    frame = dict(local=4, size=16)
    get = (0x20,4)
    code = [get,(0x41,0),(0x3b,1,14),(0x41,64),(0x28,2,0),(0x1a,),get,(0x41,1),(0x3a,0,14),
            get,(0x20,2),(0x3a,0,15),(0x20,1),get,(0x2f,1,14),(0x3b,1,20),(0x0b,)]
    assert private_nullable_store(code,frame,{64}) == [(0x20,1),(0x20,2),(NULLABLE_BOOLEAN_STORE,64,14,20),(0x0b,)]
    assert private_nullable_store(code,frame,set()) == code
    for index, row in ((7,(0x41,0)),(8,(0x3a,0,15)),(10,(0x10,9)),(12,get),(14,(0x2e,1,14))):
        other = list(code)
        other[index] = row
        assert private_nullable_store(other,frame,{64}) == other
    reused = code[:-1]+[get,(0x2d,0,15),(0x1a,),(0x0b,)]
    assert private_nullable_store(reused,frame,{64}) == reused


def test_wide_nullable_field_store_checks_both_lanes_and_preserves_conversion():
    from grea.recovery.code.wasm.wasm_inlined_effects import WIDE_NULLABLE_FIELD_STORE, private_wide_nullable_store

    frame = dict(local=4, size=16)
    fp, receiver, value = (0x20, 4), (0x20, 1), (0x20, 2)
    code = [fp, (0x42, 0), (0x37, 3, 8), fp, (0x42, 0), (0x37, 3, 0),
            (0x41, 64), (0x28, 2, 0), (0x1a,), fp, (0x41, 1), (0x3a, 0, 0),
            fp, value, (0xb7,), (0x39, 3, 8),
            receiver, fp, (0x29, 3, 8), (0x37, 3, 32),
            receiver, fp, (0x29, 3, 0), (0x37, 3, 24), (0x0b,)]
    assert private_wide_nullable_store(code, frame, {64}) == [
        receiver, value, (0xb7,), (WIDE_NULLABLE_FIELD_STORE, 64, 0, 24, 0x39), (0x0b,)]
    assert private_wide_nullable_store(code, frame, set()) == code
    for index, replacement in ((10, (0x41, 0)), (18, (0x29, 3, 0)), (20, value), (23, (0x37, 3, 16))):
        altered = code.copy()
        altered[index] = replacement
        assert private_wide_nullable_store(altered, frame, {64}) == altered
    escaped = code[:-1] + [fp, (0x10, 17), (0x0b,)]
    assert private_wide_nullable_store(escaped, frame, {64}) == escaped


def test_dictionary_insertion_of_a_fresh_object_records_its_exact_class():
    MAP='System.Collections.Generic.Dictionary<int, Game.Thing>'
    ctor=dict(metadataMethodIndex=30,name='.ctor',owner='Game.Thing',static=False,parameters=[dict(identity='int',storage='int',type='int')],result=VOID,evidence={},constructor=True,receiverIdentity='18:12',receiverTypeIndex=12,methodInfoUnused=True)
    add=dict(metadataMethodIndex=31,name='Add',owner=MAP,static=False,result=VOID,evidence={},receiverIdentity='generic:'+MAP,methodInfoUnused=True,
             parameters=[dict(identity='int',storage='int',type='int'),dict(identity='18:12',storage='reference',type='Game.Thing')])
    options=dict(calls={('direct',6,0):ctor,('direct',9,0):add},allocators={('direct',5,0):dict(sourceHelper=HELPER)},
                 allocation_facts=lambda ti:dict(valueType=False,abstract=False,generic=False))
    fields={8:field('reference','18:12','Item','Game.Thing'),12:dict(field('reference','generic:'+MAP,'Map',MAP),metadataFieldIndex=21)}
    # local = new Thing(7); this.Map.Add(5, local)
    built='01017f'+'41e40028020010052202'+'410741001006'
    r=object_ir(built+'200028020c'+'4105'+'2002'+'4100'+'1009'+'0b',fields,**options)
    assert 'new Game.Thing(unchecked((int)(7)))' in r['source'] and '.@Add(' in r['source']
    construct,=[o for o in r['stateIR']['operations'] if o['kind']=='construct']
    insert,=[o for o in r['stateIR']['operations'] if o['kind']=='call' and o['metadataMethodIndex']==31]
    assert (insert['dictionaryField'],insert['valueConstructInstruction'],insert['valueTypeIndex'])==(21,construct['instruction'],12)
    assert 'valueProducerInstruction' not in insert
    # A value read back from a field is not known to be freshly built, and another method than Add proves nothing.
    r=object_ir(built+'20002002360208'+'200028020c'+'4105'+'2000280208'+'4100'+'1009'+'0b',fields,**options)
    insert,=[o for o in r['stateIR']['operations'] if o['kind']=='call' and o['metadataMethodIndex']==31]
    assert 'valueConstructInstruction' not in insert and 'dictionaryField' not in insert
    renamed=dict(options,calls={('direct',6,0):ctor,('direct',9,0):dict(add,name='Set')})
    r=object_ir(built+'200028020c'+'4105'+'2002'+'4100'+'1009'+'0b',fields,**renamed)
    insert,=[o for o in r['stateIR']['operations'] if o['kind']=='call' and o['metadataMethodIndex']==31]
    assert 'valueConstructInstruction' not in insert


def test_checked_cast_to_a_vector_type_is_a_reference_cast_whatever_its_elements_are():
    cast=lambda exact:dict(kind='checked-cast',exactClass=exact,sourceHelper=HELPER)
    other=dict(name='other',identity='18:40',storage='reference',type='System.Array',typeDefinitionIndex=40)
    choices=dict(identity='array:Game.Choice[]',storage='reference',type='Game.Choice[]')
    asked=[]
    def facts(ti):
        asked.append(ti)
        return dict(valueType=True,abstract=False,generic=False,sealed=True)
    ir=lambda exact=False,name='Game.Choice[]':lower(bytes.fromhex('00'+'2000'+'41e400280200'+'100a'+'0b'),{},[other],choices,static=True,object_abi=True,
        runtime_check={('direct',10,0):cast(exact)}.get,resolve_usage=lambda a:dict(kind='type-info',type=dict(name=name)),
        static_fields=lambda ti:None,owner_index=99,receiver_compatible=lambda a,b:a==b,allocation_facts=facts)
    # return (Choice[])other;  -- the element type is an enum, the array class is still a reference type
    r=ir()
    assert re.search(r'var (greaStateValue\d+) = \(\(Game\.Choice\[\]\)@other\);\nreturn \1;',r['source'])
    assert [o for o in r['stateIR']['operations']if o['kind']=='checked-cast']==[dict(instruction=4,kind='checked-cast',type='Game.Choice[]',source=HELPER)]
    assert asked==[]
    # Element variance makes a class comparison something else than a cast, and a bare value type still is not one.
    with pytest.raises(ValueError,match='exact-class cast to an array type'):ir(exact=True)
    with pytest.raises(ValueError,match='cast to a value type'):ir(name='Game.Choice')


def test_a_delegate_read_back_from_a_merged_local_is_invoked_through_its_type():
    contract=dict(metadataMethodIndex=8,typeDefinitionIndex=3,result=dict(identity='void'),parameters=[],layout={12:'invoke_impl',20:'method',32:'method_code'})
    fields={8:{**field('reference','delegate','Ease','Ease'),'typeDefinitionIndex':3}}
    asked=[]
    def delegate_of(desc):
        asked.append(desc.get('typeDefinitionIndex'))
        return contract if desc.get('typeDefinitionIndex')==3 else None
    # local = null; if (this.Ease != null) local = this.Ease; local();
    body=bytes.fromhex('01017f41002102'+'2000280208'+'0440'+'20002802082102'+'0b'+'2002280220'+'2002280214'+'200228020c'+'110100'+'0b')
    options=dict(object_abi=True,call_signatures={1:dict(params=[127,127],results=[])})
    r=lower(body,fields,[],dict(identity='void'),delegate_of=delegate_of,**options)
    assert 'delegate-invoke'in str(r['stateIR'])and r['dependenciesNotClaimedRestored']==[8]and 3 in asked
    assert 'Ease greaVar' in r['source'] and '();' in r['source']
    # Without the contract of its type the local is an untyped receiver, as before.
    with pytest.raises(ValueError):lower(body,fields,[],dict(identity='void'),**options)
    with pytest.raises(ValueError):lower(body,fields,[],dict(identity='void'),delegate_of=lambda desc:None,**options)
    # An assignment between the dispatch loads means they may read different objects.
    changed=body.replace(bytes.fromhex('2002280214'),bytes.fromhex('20002802082102'+'2002280214'))
    with pytest.raises(ValueError,match='receiver'):lower(changed,fields,[],dict(identity='void'),delegate_of=delegate_of,**options)


def test_whole_word_store_into_a_color32_array_element_constructs_the_value():
    color=dict(identity='17:5',storage='struct',type='UnityEngine.Color32',typeDefinitionIndex=5)
    colors=dict(name='colors',identity='color-array',storage='reference',type='UnityEngine.Color32[]')
    word=dict(name='word',identity='int',storage='int',type='int')
    def recover(body,element=color):
        return lower(bytes.fromhex('00'+body+'0b'),{},[colors,word],VOID,object_abi=True,array_element=lambda name:element)
    lifted=recover('2001'+'2002'+'360214')          # colors[1] = (word as r,g,b,a little-endian)
    m=re.search(r'\{ int (greaPacked\d+) = (.+); @colors\[1\] = new UnityEngine\.Color32\((.+)\); \}',lifted['source'])
    assert m and '@word' in m[2]
    assert m[3]==', '.join(f'unchecked((byte)({m[1]}{" >> "+str(8*i) if i else ""}))' for i in range(4))
    assert any(op['kind']=='packed-value-array-element-write' and op['index']=='1' for op in lifted['stateIR']['operations'])
    for broken in ('2001'+'280214'+'1a',            # a whole-word read is not a constructed value
                   '2001'+'2002'+'360212'):         # not an element boundary
        with pytest.raises(ValueError):
            recover(broken)
    # A 64-bit store spans two adjacent elements: each word becomes its own constructed value.
    wide=recover('2001'+'2002'+'ac'+'370314')['source']
    assert '@colors[1] = new UnityEngine.Color32(' in wide and '@colors[2] = new UnityEngine.Color32(' in wide and '>> 32' in wide
    with pytest.raises(ValueError):
        recover('2001'+'2002'+'360214',element=dict(color,type='Game.Rgba'))
