from grea.recovery.code.wasm.wasm_inlined_effects import inlined_region, method_effect


def test_equivalent_inlined_field_updates_use_one_physical_body():
    from grea.recovery.code.wasm.wasm_inlined_effects import equivalent_store_target, field_update
    ops=[(32,0),(32,0),(40,2,16),(65,3),(106,),(54,2,16),(11,)]
    effect=field_update(ops,set())
    assert effect==dict(offset=16,opcode=106,immediate=3)
    assert field_update(ops,{16}) is None
    assert field_update(ops[:5]+[(54,2,20),(11,)],set()) is None
    first=dict(metadataMethodIndex=7,parameters=[],result=dict(identity='void'),receiverTypeIndex=2,fieldUpdate=effect,
               evidence=dict(segmentSha256='segment',functionIndex=8,sha256='body'))
    alias=dict(first,metadataMethodIndex=6)
    match=equivalent_store_target([first,alias])
    assert match['metadataMethodIndex']==6 and match['evidence']['fieldUpdate']==effect
    assert [r['metadataMethodIndex'] for r in match['evidence']['equivalentFieldUpdateMethods']]==[6,7]
    assert equivalent_store_target([first,dict(alias,evidence=dict(alias['evidence'],functionIndex=10))]) is None

# void Clear() { _size = 0; _version++; }  with _size at 12 and _version at 16
CLEAR = [(0x20, 0), (0x41, 0), (0x36, 2, 12), (0x20, 0), (0x20, 0), (0x28, 2, 16), (0x41, 1), (0x6A,), (0x36, 2, 16), (0x0B,)]
# int Count => _count - _freeCount  with fields at 16 and 24
COUNT = [(0x20, 0), (0x28, 2, 16), (0x20, 0), (0x28, 2, 24), (0x6B,), (0x0F,), (0x0B,)]
TARGETS = [(method_effect(CLEAR), dict(metadataMethodIndex=1, name='Clear')), (method_effect(COUNT), dict(metadataMethodIndex=2, name='get_Count'))]


def test_method_effect_summarises_field_writes_and_results():
    clear, count = method_effect(CLEAR), method_effect(COUNT)
    assert clear['result'] is None and set(clear['stores']) == {(12, 0x36, 2), (16, 0x36, 2)}
    assert clear['stores'][12, 0x36, 2] == ('const', 0x41, 0)
    assert count['stores'] == {} and count['result'][:2] == ('op', 0x6B)
    # A store read back at full width yields the stored value.
    twice = method_effect([(0x20, 0), (0x41, 7), (0x36, 2, 8), (0x20, 0), (0x20, 0), (0x28, 2, 8), (0x36, 2, 12), (0x0B,)])
    assert twice['stores'][12, 0x36, 2] == ('const', 0x41, 7)
    # The hidden MethodInfo slot reused as a temporary is an ordinary local once written.
    reused = method_effect([(0x20, 0), (0x28, 2, 16), (0x41, 1), (0x6A,), (0x21, 1), (0x20, 0), (0x41, 0), (0x36, 2, 12), (0x20, 0), (0x20, 1), (0x36, 2, 16), (0x0B,)])
    assert reused == clear


def test_method_effect_refuses_bodies_that_are_not_straight_line_receiver_code():
    assert method_effect([(0x20, 0), (0x28, 2, 12), (0x0B,)]) is None                       # plain accessor
    assert method_effect([(0x20, 0), (0x10, 5), (0x0B,)]) is None                           # call
    assert method_effect([(0x20, 0), (0x28, 2, 8), (0x28, 2, 12), (0x0B,)]) is None         # read through another pointer
    assert method_effect([(0x20, 0), (0x20, 1), (0x36, 2, 12), (0x0B,)]) is None            # hidden MethodInfo used
    assert method_effect([(0x20, 0), (0x20, 2), (0x36, 2, 12), (0x0B,)]) is None            # temporary read before written
    assert method_effect([(0x20, 0), (0x41, 1), (0x3A, 0, 12), (0x20, 0), (0x28, 2, 12), (0x0B,)]) is None  # narrow store re-read
    assert method_effect([(0x41, 0), (0x21, 0), (0x0B,)]) is None                           # receiver overwritten


def test_inlined_region_matches_reordered_instructions_with_temporaries():
    # receiver in local 1, already pushed: v = r._version + 1; r._size = 0; r._version = v
    rows = [(0x28, 2, 16), (0x41, 1), (0x6A,), (0x21, 2), (0x20, 1), (0x41, 0), (0x36, 2, 12), (0x20, 1), (0x20, 2), (0x36, 2, 16), (0x20, 0)]
    target, width, temporaries = inlined_region(rows, 0, 1, TARGETS)
    assert target['name'] == 'Clear' and width == 10 and temporaries == [(0x21, 2)]
    # 1 + version is the same value as version + 1
    assert inlined_region([(0x28, 2, 16), (0x21, 9), (0x41, 1), (0x20, 9), (0x6A,)] + rows[3:], 0, 1, TARGETS)[0]['name'] == 'Clear'


def test_inlined_region_returns_values_and_stops_at_the_method_end():
    rows = [(0x28, 2, 16), (0x20, 4), (0x28, 2, 24), (0x6B,), (0x41, 3), (0x6A,)]
    target, width, temporaries = inlined_region(rows, 0, 4, TARGETS)
    assert target['name'] == 'get_Count' and width == 4 and temporaries == []


def test_straight_line_caller_invokes_the_closed_receiver_getter():
    import pytest
    from grea.recovery.code.wasm.wasm_state_ir import lower
    spec = [dict(name='v',identity='generic:Bag<int>',storage='reference',type='Bag<int>',
                 genericDefinitionIndex=12,genericArguments=[dict(name='int')])]
    result = dict(identity='int',type='int',storage='int')
    getter = dict(name='get_Count',propertyName='Count',propertyKind='get',metadataMethodIndex=7,
                  result=result,evidence='registered getter')
    body = bytes.fromhex('00200028021020002802186b0f0b')
    def summaries(ti, args):
        assert ti==12 and args==[dict(name='int')]
        return [(method_effect(COUNT),getter)]
    r = lower(body, {}, spec, result, static=True, object_abi=True, inlined_effects=summaries)
    assert '@v.@Count' in r['source'] and r['dependenciesNotClaimedRestored']==[7]
    other = dict(getter, name='ReadCount', propertyKind=None, metadataMethodIndex=8)
    with pytest.raises(ValueError):
        lower(body, {}, spec, result, static=True, object_abi=True,
              inlined_effects=lambda ti,args: summaries(ti,args)+[(method_effect(COUNT),other)])


def test_inlined_region_refuses_different_or_ambiguous_effects():
    # _size = 1 is not Clear
    assert inlined_region([(0x28, 2, 16), (0x41, 1), (0x6A,), (0x21, 2), (0x20, 1), (0x41, 1), (0x36, 2, 12), (0x20, 1), (0x20, 2), (0x36, 2, 16)], 0, 1, TARGETS) is None
    # operands of a subtraction are not interchangeable
    assert inlined_region([(0x21, 5), (0x20, 4), (0x28, 2, 24), (0x20, 4), (0x28, 2, 16), (0x6B,)], 0, 4, TARGETS) is None
    # a value from another local is not part of the receiver
    assert inlined_region([(0x28, 2, 16), (0x20, 7), (0x6A,), (0x21, 2), (0x20, 1), (0x41, 0), (0x36, 2, 12), (0x20, 1), (0x20, 2), (0x36, 2, 16)], 0, 1, TARGETS) is None
    # two different methods with the same effect cannot be told apart
    same = TARGETS + [(method_effect(COUNT), dict(metadataMethodIndex=3, name='get_Other'))]
    assert inlined_region([(0x28, 2, 16), (0x20, 4), (0x28, 2, 24), (0x6B,)], 0, 4, same) is None


def test_straight_line_inlined_mutation_checks_temporaries_for_later_uses():
    import pytest
    from grea.recovery.code.wasm.wasm_state_ir import lower
    receiver = dict(name='items',identity='list',storage='reference',type='List<int>',genericDefinitionIndex=12,genericArguments=[dict(name='int')])
    void = dict(identity='void',storage='void',type='void')
    # version = items._version + 1; items._size = 0; items._version = version;
    prefix = '01017f200028021041016a21022000410036020c20002002360210'
    target = dict(name='Clear',metadataMethodIndex=9,result=void,evidence='registered receiver method')
    def lower_body(tail, result_type):
        return lower(bytes.fromhex(prefix+tail+'0b'),{},[receiver],result_type,static=True,object_abi=True,
                     inlined_effects=lambda *_:[(method_effect(CLEAR),target)])
    result = lower_body('',void)
    assert result['dependenciesNotClaimedRestored']==[9] and '.@Clear()' in result['source']
    with pytest.raises(ValueError):
        lower_body('20020f',dict(identity='int',storage='int',type='int'))  # the caller returns the temporary


def test_literal_field_store_proof_stops_at_a_merge_or_a_different_integer_width():
    from grea.recovery.code.wasm.wasm_inlined_effects import preceding_i32_constant, prefixed_store_body
    write = [(0x42,-1),(0x21,3),(0x20,0),(0x20,3),(0x42,32),(0x88,),(0xa7,),(0x36,2,8),(0x0b,)]
    assert preceding_i32_constant(write,7)==0xffffffff
    assert preceding_i32_constant(write[:-3],6) is None
    assert prefixed_store_body(write,set(),0)==(write[:2],write[2:])
    assert prefixed_store_body(write,{8},0) is None
    assert prefixed_store_body(write[:2]+[(0x0f,)]+write[2:],set(),0) is None
    assert preceding_i32_constant(write[:2]+[(0x04,[],[])]+write[2:],8) is None
    assert preceding_i32_constant([(0x41,0x80000000),(0x41,33),(0x76,)],3)==0x40000000


def test_folded_constant_writes_require_identical_registered_body_and_receiver():
    from grea.recovery.code.wasm.wasm_inlined_effects import equivalent_store_target
    target=dict(metadataMethodIndex=6,literalPrefix=[(0x42,0),(0x21,2)],result={'identity':'void'},parameters=[],
                receiverTypeIndex=7,evidence=dict(segmentSha256='module',functionIndex=10,sha256='original'))
    other=dict(target,metadataMethodIndex=4)
    hit=equivalent_store_target([target,other])
    assert hit['metadataMethodIndex']==4 and [c['metadataMethodIndex'] for c in hit['evidence']['equivalentConstantStoreMethods']]==[4,6]
    for delta in (dict(receiverTypeIndex=8),dict(literalPrefix=None),dict(result={'identity':'int'}),dict(parameters=['int']),
                  dict(evidence=dict(target['evidence'],sha256='else')),dict(evidence=dict(target['evidence'],functionIndex=11))):
        assert equivalent_store_target([target,dict(other,**delta)]) is None


def test_guarded_setter_matches_the_branch_store_and_consumes_the_original_argument():
    import pytest
    from grea.recovery.code.wasm.wasm_inlined_effects import guarded_field_setter
    from grea.recovery.code.wasm.wasm_record_structures import tree
    from grea.recovery.code.wasm.wasm_state_ir import lower
    code=[(0x20,1),(0x20,0),(0x28,2,8),(0x47,),(0x04,),(0x20,0),(0x20,1),(0x36,2,8),(0x0b,),(0x0b,)]
    assert guarded_field_setter(code,set()) and not guarded_field_setter(code,{8})
    for compare in range(0x46,0x50):
        assert guarded_field_setter(code[:3]+[(compare,)]+code[4:],set())
    for pos,change in ((3,(0x73,)),(2,(0x28,1,8)),(5,(0x20,2)),(6,(0x41,0)),(7,(0x36,2,12))):
        assert not guarded_field_setter(code[:pos]+[change]+code[pos+1:],set())
    arg=dict(identity='int',storage='int',type='int',name='mode')
    obj=dict(identity='object',storage='reference',type='Controller',typeDefinitionIndex=77,name='owner')
    void=dict(identity='void',storage='void',type='void')
    target=dict(name='set_Mode',propertyKind='set',propertyName='Mode',guardedSetter=True,metadataMethodIndex=78,
                receiverTypeIndex=77,nodes=tree(code),result=void,parameters=[arg],evidence=dict(functionIndex=91))
    def run(body):
        return lower(bytes.fromhex(body),{},[obj,arg],void,object_abi=True,static=True,
                     inline_bodies=lambda ti:[target] if ti==77 else [],receiver_compatible=lambda a,b:a==b)
    body='0020012000280208470440200020013602080b0b'
    result=run(body)
    assert '.@Mode = ' in result['source'] and result['dependenciesNotClaimedRestored']==[78]
    for broken in (body.replace('084704','084604'),body.replace('360208','36020c'),body.replace('200136','410036')):
        with pytest.raises(ValueError):
            run(broken)
    target.pop('propertyKind')
    target.pop('propertyName')
    target.update(name='Raise',nodes=tree(code[:3]+[(0x4a,)]+code[4:]))
    assert '.@Raise(' in run(body.replace('084704','084a04'))['source']
    with pytest.raises(ValueError):
        run(body.replace('084704','084b04'))  # unsigned caller, signed callee


def test_inverse_private_field_comparison_preserves_signedness_and_prefers_the_exact_callee():
    import pytest
    from grea.recovery.code.wasm.wasm_inlined_effects import inverse_field_comparison
    from grea.recovery.code.wasm.wasm_record_structures import tree
    from grea.recovery.code.wasm.wasm_state_ir import lower

    arg = dict(identity='int', storage='int', type='int', name='limit')
    obj = dict(identity='object', storage='reference', type='Counter', typeDefinitionIndex=11, name='owner')
    boolean = dict(identity='bool', storage='bool', type='bool')
    code = [(0x20,0),(0x28,2,8),(0x20,1),(0x4c,),(0x0b,)]
    inverse = inverse_field_comparison(code,set())
    assert inverse == 0x4a and inverse_field_comparison(code,{8}) is None
    for pos, different in ((0,(0x20,1)),(1,(0x28,1,8)),(2,(0x20,0)),(3,(0x73,))):
        assert inverse_field_comparison(code[:pos]+[different]+code[pos+1:],set()) is None
    target = dict(name='Within', metadataMethodIndex=21, receiverTypeIndex=11, nodes=tree(code),
                  result=boolean, parameters=[arg], inverseComparison=inverse, evidence={})

    def run(last, targets):
        body = bytes.fromhex('00 2000 280208 2001') + bytes([last,0x0b])
        return lower(body,{},[obj,arg],boolean,static=True,object_abi=True,
                     inline_bodies=lambda ti:targets if ti==11 else [],receiver_compatible=lambda a,b:a==b)

    negated = run(inverse,[target])
    assert '!(@owner.@Within(' in negated['source'] and negated['dependenciesNotClaimedRestored'] == [21]
    assert any(op.get('complementedComparison')==inverse for op in negated['stateIR']['operations'])
    direct = dict(target,name='Exceeds',metadataMethodIndex=22,nodes=tree(code[:3]+[(inverse,)]+code[4:]),inverseComparison=0x4c)
    exact = run(inverse,[target,direct])
    assert '.@Exceeds(' in exact['source'] and exact['dependenciesNotClaimedRestored'] == [22]
    for opcode, targets in ((0x4b,[target]),(inverse,[target,dict(target,metadataMethodIndex=23)])):
        with pytest.raises(ValueError):
            run(opcode,targets)


def test_nullable_reader_returns_the_same_field_and_preserves_live_caller_locals():
    from grea.recovery.code.wasm.wasm_inlined_effects import nullable_member_loads, nullable_return_width
    first,second=(0x28,2,12),(0x28,2,24)
    code=[(0x20,0),first,(0x21,0),(0x20,0),(0x45,),(0x04,),(0x41,0),(0x0f,),(0x0b,),(0x20,0),second,(0x0f,),(0x0b,)]
    assert nullable_member_loads(code)==(first,second)
    assert nullable_member_loads(code[:6]+[(0x41,1)]+code[7:]) is None
    assert nullable_member_loads(code[:9]+[(0x20,2)]+code[10:]) is None
    target=(0x21,3)
    yes,no=[(0x20,4),second,target],[(0x41,0),target]
    region=[first,(0x21,4),(0x20,4),(0x04,yes,no),(0x20,3),(0x0f,)]
    assert nullable_return_width(region,0,(first,second))==5
    for branch in ((0x04,no,yes),(0x04,yes,[(0x41,1),target]),(0x04,yes,[(0x41,0),(0x21,4)])):
        assert not nullable_return_width(region[:3]+[branch]+region[4:],0,(first,second))
    assert not nullable_return_width(region[:-1]+[(0x20,4)],0,(first,second))
    assert not nullable_return_width(region,0,(second,first))


def test_inlined_short_circuit_checks_the_entire_private_getter():
    from grea.recovery.code.wasm.wasm_inlined_effects import short_circuit_getter
    read = [(0x41,0),(0x21,1),(0x02,),(0x20,0),(0x28,2,8),(0x45,),(0x0d,0),
            (0x20,0),(0x28,2,12),(0x41,5),(0x46,),(0x21,1),(0x0b,),(0x20,1),(0x0b,)]
    assert short_circuit_getter(read,set())
    assert not short_circuit_getter(read,{8})
    assert not short_circuit_getter(read[:6]+[(0x0d,1)]+read[7:],set())
    assert not short_circuit_getter(read[:8]+[(0x10,8)]+read[9:],set())


def test_conjunction_requires_the_same_receiver_result_and_short_circuit_fields():
    from grea.recovery.code.wasm.wasm_inlined_effects import conjunction_getter, conjunction_region
    load_a,load_b = (0x28,2,8),(0x28,2,12)
    code=[(0x20,0),load_a,(0x45,),(0x04,),(0x41,0),(0x0f,),(0x0b,),(0x20,0),load_b,(0x41,0),(0x47,),(0x0b,)]
    loads=conjunction_getter(code,set())
    assert loads==(load_a,load_b) and conjunction_getter(code,{8}) is None
    yes=[(0x20,3),load_b,(0x41,0),(0x47,),(0x21,1)]
    rows=[(0x20,3),load_a,(0x04,yes,[(0x41,0),(0x21,1)])]
    assert conjunction_region(rows,0,3,loads)==1
    assert conjunction_region(rows,0,2,loads) is None
    assert conjunction_region(rows[:2]+[(0x04,yes,[(0x41,0),(0x21,2)])],0,3,loads) is None
    assert conjunction_region(rows,0,3,(load_b,load_a)) is None


def test_coalesced_reference_fields_require_the_first_nonnull_return_and_exact_fallback():
    from grea.recovery.code.wasm.wasm_inlined_effects import coalesced_fields, coalesced_region
    a,b=(0x28,2,16),(0x28,2,32)
    get=(0x20,3)
    source=[(0x20,0),a,(0x21,3),get,(0x04,),get,(0x0f,),(0x0b,),(0x20,0),b,(0x0f,),(0x0b,)]
    fields=coalesced_fields(source,{16})
    assert fields==(a,b) and coalesced_fields(source,{16,32}) is None
    for n,replacement in ((0,(0x20,1)),(2,(0x21,0)),(5,(0x20,1)),(6,(0x1a,)),(8,(0x20,2)),(9,a)):
        assert coalesced_fields(source[:n]+[replacement]+source[n+1:],set()) is None
    receiver,dest=(0x20,2),(0x21,4)
    prefix=[receiver,a,dest];read=(0x20,4);fallback=[receiver,b,dest]
    block=(0x02,[read,(0x04,[(0x0c,1)],[])]+fallback,[])
    assert coalesced_region(prefix+[block],0,2,fields)==(4,4)
    assert coalesced_region(prefix+[read,(0x04,[],fallback)],0,2,fields)==(4,5)
    assert coalesced_region(prefix+[read,(0x04,fallback,[])],0,2,fields) is None
    assert coalesced_region(prefix+[(0x02,[read,(0x0d,0)]+fallback+[(0x10,0)],[])],0,2,fields) is None
    assert coalesced_region(prefix+[block],0,4,fields) is None


def test_hidden_field_access_proves_inlining_by_loads_and_single_value_stores():
    from grea.recovery.code.wasm.wasm_inlined_effects import hidden_field_access
    clear=[(0x20,0),(0x41,0),(0x36,2,88)]                                 # this.m_handler = null
    assert hidden_field_access(clear,{8},0) and not hidden_field_access(clear,{88},0)
    assert hidden_field_access([(0x20,0),(0x20,1),(0x36,2,88)],set(),1)    # this.m_value = value
    assert not hidden_field_access([(0x20,0),(0x20,2),(0x36,2,88)],set(),1)  # a temporary is not a parameter
    assert hidden_field_access([(0x20,0),(0x28,2,16)],{8},0)
    assert not hidden_field_access([(0x20,0),(0x41,0),(0x41,1),(0x6a,),(0x36,2,88)],set(),0)


def test_folded_getters_with_one_physical_body_are_one_inlined_read():
    from grea.recovery.code.wasm.wasm_inlined_effects import equivalent_store_target
    # int uniqueId => (int)(_id | counter << 16); int id => the same body, folded into one function.
    unique=dict(metadataMethodIndex=11,name='get_uniqueId',propertyKind='get',propertyName='uniqueId',parameters=[],
                result=dict(identity='int'),receiverTypeIndex=4,evidence=dict(segmentSha256='s',functionIndex=9,sha256='b'))
    same=dict(unique,metadataMethodIndex=12,name='get_id',propertyName='id')
    match=equivalent_store_target([same,unique])
    assert match['propertyName']=='uniqueId' and [r['metadataMethodIndex'] for r in match['evidence']['equivalentGetterMethods']]==[11,12]
    assert equivalent_store_target([unique,dict(same,evidence=dict(unique['evidence'],functionIndex=10))]) is None
    assert equivalent_store_target([unique,dict(same,result=dict(identity='uint'))]) is None
    assert equivalent_store_target([unique,dict(same,propertyKind=None,name='Id')]) is None
