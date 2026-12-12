import pytest

from grea.recovery.code.wasm.wasm_exception_regions import EXCEPTION_REGION
from grea.recovery.code.wasm.wasm_state_ir import local_webs, lower
from grea.recovery.code.wasm.wasm_stack_boxes import ENUM_PAYLOAD, ENUM_STRING, enum_strings
from recovery.code.wasm.test_enumerator_loops import encode
from recovery.code.wasm.test_erased_receiver import run_managed
from recovery.code.wasm.test_metadata_guard_positions import guard, INIT
from recovery.code.wasm.test_wasm_forwarders import c

INT = dict(identity='int', type='int', storage='int')
STRING = dict(identity='string', type='string', storage='reference')
FRAME = (0x20, 2)
LAYOUT = dict(parentDefinitionIndex=7, typeDefinitionIndex=12, metadataFieldIndex=31,
              registeredFieldTypeIndex=2, underlyingKind=8)
ENUM = dict(identity='enum:12', type='Choice', storage='enum', enumUnderlying='int', enumLayout=LAYOUT)
TARGET = dict(metadataMethodIndex=17, owner='System.Enum', name='ToString', static=False,
              receiverTypeIndex=7, parameters=[], result=STRING, evidence={'functionIndex':6})
USAGE = dict(kind='type-info', type=dict(name='Choice', typeDefinitionIndex=12))
ROWS = [(0x41,200), (0x28,2,0), (0x21,3),
        FRAME, (0x41,-1), (0x36,2,4), FRAME, (0x20,3), (0x36,2,0),
        FRAME, FRAME, (0x28,2,12), (0x36,2,8), FRAME, (0x41,0), (0x10,6), (0x0b,)]


def test_source_box_uses_exact_enum_and_private_header():
    def bind(rows, *, initialized=(200,), enum=ENUM, target=TARGET, core=True):
        sites = enum_strings(rows, dict(local=2,size=16), initialized, lambda _:USAGE, lambda _:enum,
                             lambda _:target, lambda _:core)[1]
        return sites[0] if sites else None
    assert bind(ROWS)['metadataMethodIndex']==17
    for changed in ({'initialized':()}, {'enum':dict(ENUM,enumUnderlying='byte')}, {'core':False},
                    {'target':dict(TARGET,receiverTypeIndex=9)}, {'target':dict(TARGET,name='GetHashCode')},
                    {'target':dict(TARGET,static=True)}, {'target':dict(TARGET,parameters=[INT])}):
        assert bind(ROWS,**changed) is None
    for i,row in ((4,(0x41,0)), (5,(0x36,2,0)), (11,(0x28,2,4)), (12,(0x36,2,4)), (14,(0x41,1))):
        assert bind(ROWS[:i]+[row]+ROWS[i+1:]) is None
    for escape in ([FRAME,(0x10,4)], [FRAME,(0x28,2,0),(0x1a,)],
                   [FRAME,(0x41,4),(0x36,2,8)], [FRAME,(0x29,3,12),(0x1a,)]):
        assert bind(escape+ROWS) is None


def test_recomputed_box_address_indirect_dispatch_and_private_frame_uses():
    address = [FRAME,(0x41,8),(0x6a,)]
    slot = [(0x41,15),(0x11,3,0)]
    rows = (ROWS[:3]+address+[(0x41,-1),(0x36,2,4)]+address+[(0x20,3),(0x36,2,0)]
            +address+[FRAME,(0x28,2,24),(0x36,2,8)]+address+[(0x41,0)]+slot+[(0x0b,)])
    getter = dict(TARGET, owner='Host', name='Get', methodInfoUnused=True, receiverUnused=True)
    allowed = [FRAME,FRAME,(0x41,14),(0x11,3,0),(0x1a,),
               FRAME,(0x41,24),(0x6a,),(0x28,2,0),(0x1a,)]
    def bind(prefix, *, source=rows, helper=getter, target=TARGET):
        targets = {('indirect',15,3):target, ('indirect',14,3):helper}
        sites = enum_strings(prefix+source, dict(local=2,size=32), {200}, lambda _:USAGE,
                             lambda _:ENUM, targets.get, lambda ti:ti==7)[1]
        return sites[0] if sites else None
    proof = bind(allowed)
    assert (proof['frameOffset'],proof['payloadOffset'],proof['sourceOffset'])==(8,16,24)
    for changed in (dict(methodInfoUnused=False),dict(receiverUnused=False),dict(virtual=True),
                    dict(parameters=[INT]),dict(static=True),dict(methodInfoParameter=False)):
        assert bind(allowed,helper=dict(getter,**changed)) is None
    assert bind(allowed,source=rows[:-3]+[(0x41,15),(0x11,3,1),(0x0b,)]) is None
    assert bind(allowed,source=rows[:-3]+[(0x41,15),(0x11,4,0),(0x0b,)]) is None
    assert bind([FRAME,(0x41,4),(0x6a,),(0x29,2,0),(0x1a,)]) is None
    assert bind([FRAME,(0x41,32),(0x6a,),(0x28,2,0),(0x1a,)]) is None
    assert bind([FRAME,(0x21,4)]) is None


def box_with_alias(frame, source, *, handler=(), loader=(0x28,2,0)):
    alias = (0x20, frame[1]+2)
    klass = (0x20, frame[1]+1)
    return [(0x41,200), loader, (0x21,klass[1]),
            frame, (0x41,8), (0x6a,), (0x21,alias[1]),
            alias, (0x41,-1), (0x36,2,4), alias, klass, (0x36,2,0),
            alias, frame, (0x28,2,source), (0x36,2,8),
            *handler, alias, (0x41,0), (0x10,6)]


def test_protected_box_keeps_payload_read_outside_handler_and_refuses_address_escape():
    marker = [(EXCEPTION_REGION, 8), (0x04,)]
    rows = box_with_alias(FRAME, 24, handler=marker, loader=(0x10,7))
    code = rows + [(0x1a,), (0x0b,), (0x0b,)]
    def get(source, binding):
        return enum_strings(source,dict(local=2,size=32),set(),lambda _:USAGE,lambda _:ENUM,
                            {('direct',6,0):TARGET}.get,lambda i:i==7,local_webs=local_webs,
                            metadata_value=lambda fn: binding if fn==7 else None)
    result, (proof,) = get(code, {'functionIndex':7})
    assert (proof['addressLocal'], proof['protectedRegion'], proof['sourceOffset']) == (4,8,24)
    assert result[3:9] == [FRAME,(0x28,2,24),(ENUM_PAYLOAD,0),*marker,(ENUM_STRING,0)]
    assert get(code, None) == (code, [])
    escaped = rows + [(0x1a,), (0x20,4), (0x28,2,0), (0x1a,), (0x0b,), (0x0b,)]
    assert get(escaped, {'functionIndex':7}) == (escaped, [])


def test_neighboring_primitive_receiver_requires_disjoint_width_and_core_identity():
    target = dict(TARGET, owner='System.Int32', receiverTypeIndex=13)
    targets = {('direct',6,0):TARGET, ('direct',7,0):target}

    def verify(offset, primitive_core=True):
        other = [FRAME,(0x41,offset),(0x6a,),(0x41,0),(0x10,7),(0x1a,)]
        rows = other+box_with_alias(FRAME,24)+[(0x0b,)]
        return enum_strings(rows,dict(local=2,size=32),{200},lambda _:USAGE,
                            {12:ENUM,13:INT}.get,targets.get,lambda ti:ti==7 or ti==13 and primitive_core,
                            local_webs=local_webs)[1]

    assert verify(28)
    assert not verify(16)
    assert not verify(30)
    assert not verify(28,primitive_core=False)


def branch_fixture(entry='Main'):
    fp = (0x20,4)
    choose = (0x20,0)
    head = [(0x23,0),(0x41,32),(0x6b,),(0x21,4),fp,(0x24,0)]
    init = [fp,(0x20,1),(0x36,2,24),fp,(0x20,2),(0x36,2,28)]
    store = [(0x21,7)]
    branches = [choose,(0x04,),*box_with_alias(fp,24),*store,(0x05,),
                *box_with_alias(fp,28),*store,(0x0b,)]
    tail = [fp,(0x41,32),(0x6a,),(0x24,0),(0x20,7),(0x0b,)]
    params = [dict(INT,name=name) for name in ('choose','first','second')]
    body = encode(head,4) + guard() + encode(init+branches+tail,4)[3:]
    lifted = lower(body,{},params,STRING,static=True,object_abi=True,
                   initializer=INIT,resolve_usage=lambda _:USAGE,value_descriptor=lambda _:ENUM,
                   calls={('direct',6,0):TARGET},core_enum_parent=lambda i:i==7)
    proof = [op for op in lifted['stateIR']['operations'] if op['kind']=='stack-boxed-enum-string']
    assert [(op['frameOffset'],op['sourceOffset'],op['addressLocal']) for op in proof] == [(8,24,6),(8,28,6)]
    return '''enum Choice { None=0, Ready=2 }
sealed class BoxedEnumFixture {
    static string Pick(int choose, int first, int second) { BODY }
    public static int ENTRY() {
        int[] values = {0, 2, 3, -1, int.MinValue, int.MaxValue};
        foreach (int value in values) {
            if (Pick(1, value, 42) != unchecked((Choice)value).ToString()) return 1;
            if (Pick(0, 42, value) != unchecked((Choice)value).ToString()) return 2;
        }
        return 0;
    }
}'''.replace('BODY',lifted['source']).replace('ENTRY',entry)


def test_two_branches_can_reuse_one_private_enum_box(tmp_path):
    run_managed(tmp_path,branch_fixture())


@pytest.mark.parametrize('underlying,kind',[('int',8),('uint',9)])
def test_native_enum_box_becomes_managed_formatting_for_named_and_unknown_values(tmp_path,underlying,kind):
    writes=bytes.fromhex('2002200036020c')+c(200)+bytes.fromhex(
        '28020021032002417f360204200220033602002002200228020c360208200241001006')
    body=bytes.fromhex('01027f230041106b22022400')+guard()+writes+bytes.fromhex('200241106a24000b')
    result=lower(body,{},[dict(INT,name='bits')],STRING,static=True,object_abi=True,
                 initializer=INIT,resolve_usage=lambda _:USAGE,
                 value_descriptor=lambda _:dict(ENUM,enumUnderlying=underlying,enumLayout=dict(LAYOUT,underlyingKind=kind)),
                 calls={('direct',6,0):TARGET},core_enum_parent=lambda i:i==7)
    proof,=[op for op in result['stateIR']['operations'] if op['kind']=='stack-boxed-enum-string']
    assert (proof['usageAddress'],proof['payloadOffset'],proof['sourceOffset'])==(200,8,12)
    assert 17 in result['dependenciesNotClaimedRestored']
    source='''enum Choice : UNDERLYING { None=0, Ready=2 }
class Probe {
    static string Convert(int bits) { BODY }
    static int Main() {
        foreach (int value in new[] {0, 2, 3, -1, int.MinValue, int.MaxValue})
            if (Convert(value)!=unchecked((Choice)value).ToString()) return 1;
        return 0;
    }
}'''.replace('UNDERLYING',underlying).replace('BODY',result['source'])
    run_managed(tmp_path,source)
def test_stack_enum_header_excludes_each_use_of_a_branch_local_frame_alias():
    from grea.recovery.code.wasm.wasm_stack_boxes import _private_header
    from grea.recovery.code.wasm.wasm_state_ir import local_webs

    fp=(0x20,3)
    def proves(offset, consumer):
        code=[(0x20,0),(0x04,),fp,(0x41,offset),(0x6a,),(0x21,1),
              (0x05,),(0x20,2),(0x21,1),(0x0b,),
              (0x20,1),*consumer,(0x0b,)]
        return _private_header(code,fp,8,48,lambda _:None,lambda _:None,lambda _:False,local_webs)
    assert proves(24,[(0x28,2,0),(0x1a,)])
    assert not proves(16,[(0x28,2,0),(0x1a,)])
    assert not proves(24,[(0x10,9)])


def test_a_computed_value_stored_beside_the_box_keeps_the_header_private():
    from grea.recovery.code.wasm.wasm_stack_boxes import _computed_store, _private_header
    fp=(0x20,3)
    element=[(0x20,6),(0x20,5),(0x41,2),(0x74,),(0x6a,),(0x28,2,16)]             # array[i]
    assert _computed_store(element+[(0x36,2,12)],0,fp)==(0x36,2,12)
    def proves(value, store, base=0):
        return _private_header([fp,*value,store,(0x0b,)],fp,base,16,lambda _:None,lambda _:None,lambda _:False)
    assert proves(element,(0x36,2,12))                                          # frame[12] = array[i]
    assert not proves(element,(0x36,2,8))                                       # the payload of the box itself
    assert not proves(element,(0x37,3,12))                                      # eight bytes do not fit behind it
    assert proves(element,(0x36,2,0),base=4)
    # Not a value computed from locals alone: the frame again, a call, a store inside, or no store at all.
    for value in ([fp,(0x28,2,12)], [(0x20,6),(0x10,9)], [(0x20,6),(0x20,5),(0x36,2,0),(0x20,5)], [(0x20,6),(0x1a,)]):
        assert _computed_store(value+[(0x36,2,12)],0,fp) is None and not proves(value,(0x36,2,12))
    assert _computed_store(element,0,fp) is None and _computed_store([(0x6a,),(0x36,2,12)],0,fp) is None


def test_a_value_returned_by_a_direct_call_may_be_stored_beside_the_box():
    from grea.recovery.code.wasm.wasm_stack_boxes import _computed_store, _private_header
    fp=(0x20,3)
    shapes={71:dict(params=[0x7f]*3,results=[0x7f]),72:dict(params=[0x7f],results=[]),73:dict(params=[0x7f]*2,results=[0x7f,0x7f])}
    item=[(0x20,2),(0x20,0),(0x41,900),(0x28,2,0),(0x10,71)]                    # list[i] through its shared body
    assert _computed_store(item+[(0x36,2,24)],0,fp,shapes.get)==(0x36,2,24)
    def proves(value, store, signature=shapes.get):
        return _private_header([fp,*value,store,(0x0b,)],fp,8,32,lambda _:None,lambda _:None,lambda _:False,signature=signature)
    assert proves(item,(0x36,2,24)) and not proves(item,(0x36,2,16))
    # Without the callee's shape the stack cannot be followed; a call that takes the frame address may reach the box;
    # a call that leaves no single value, or needs more operands than were pushed, is not a value expression.
    assert not proves(item,(0x36,2,24),signature=None) and not proves(item,(0x36,2,24),signature=lambda fn:None)
    assert not proves([(0x20,2),fp,(0x41,0),(0x10,71)],(0x36,2,24))
    assert not proves([(0x20,2),(0x10,72)],(0x36,2,24)) and not proves([(0x20,2),(0x20,0),(0x10,73)],(0x36,2,24))
    assert not proves([(0x20,2),(0x10,71)],(0x36,2,24))
    assert not proves([(0x20,2),(0x41,5),(0x11,3,0)],(0x36,2,24))               # an indirect call has no known target
