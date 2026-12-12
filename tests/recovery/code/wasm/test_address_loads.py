from grea.recovery.code.wasm.wasm_address_loads import distribute
from grea.recovery.code.wasm.wasm_record_structures import tree
from grea.recovery.code.wasm.wasm_state_ir import local_webs


def loop(*, before_read=(), before_backedge=(), use_offset=0):
    # The head field is on one object; the next field is on another object.
    rows = [(0x20,0),(0x41,8),(0x6a,),(0x21,3),(0x02,),(0x03,),
            *before_read,(0x20,3),(0x28,2,use_offset),(0x21,1),(0x20,1),(0x45,),(0x0d,1),
            (0x20,1),(0x41,12),(0x6a,),(0x21,3),*before_backedge,(0x0c,0),(0x0b,),(0x0b,),(0x0b,)]
    # Real instructions have independent identities even when opcodes and operands repeat.
    nodes = tree([tuple(list(row)) for row in rows])
    return distribute(nodes,local_webs(nodes)[2])


def test_linked_field_loads_move_only_on_unconditional_effect_free_edges():
    nodes,proof,checked=loop(use_offset=4)
    assert proof[0]['kind']=='common-address-load' and sorted(proof[0]['addressOffsets'])==[8,12]
    assert nodes[:3]==[(0x20,0),(0x28,2,12),(0x21,3)]
    body=nodes[3][1][0][1]
    assert body[:2]==[(0x20,3),(0x21,1)] and body[-4:]==[(0x20,1),(0x28,2,16),(0x21,3),(0x0c,0)]
    assert checked=={id(nodes[1]),id(body[-3])}


def test_field_load_never_moves_across_a_call_write_escape_or_wasm32_offset_overflow():
    for options in (dict(before_read=[(0x10,9)]), dict(before_backedge=[(0x20,0),(0x41,7),(0x36,2,8)]),
                    dict(before_backedge=[(0x20,1),(0x0d,1)]), dict(use_offset=0xfffffff8)):
        assert not loop(**options)[1]


def test_common_load_can_precede_a_pure_local_read_and_use_a_private_frame_word():
    def lifted(prefix):
        frame=dict(local=3,size=16)
        code=[(0x20,0),(0x04,),(0x20,3),(0x41,8),(0x6a,),(0x21,4),
              (0x05,),(0x20,1),(0x41,12),(0x6a,),(0x21,4),(0x0b,),
              *prefix,(0x20,4),(0x28,2,0),(0x36,2,16),(0x0b,)]
        nodes=tree([tuple(list(row)) for row in code])
        return distribute(nodes,local_webs(nodes)[2],frame)

    nodes,proof,checked=lifted([(0x20,2)])
    assert len(proof)==1 and sorted(proof[0]['addressOffsets'])==[8,12]
    yes,no=nodes[1][1:]
    assert yes==[(0x20,3),(0x28,2,8),(0x21,4)] and no==[(0x20,1),(0x28,2,12),(0x21,4)]
    assert nodes[2:]==[(0x20,2),(0x20,4),(0x36,2,16)]
    assert checked=={id(no[1])}
    assert not lifted([(0x20,2),(0x10,9)])[1]


def mixed_address_fixture(entry):
    from grea.recovery.code.wasm.wasm_state_ir import lower
    from recovery.code.wasm.test_enumerator_loops import encode

    int_type=dict(identity='int',type='int',storage='int')
    other=dict(identity='18:4',type='AddressReceiver',storage='reference',typeDefinitionIndex=4,name='other')
    params=[dict(int_type,name='chooseFrame'),other,dict(int_type,name='bias'),dict(int_type,name='value')]
    fp=(0x20,5)
    code=[(0x23,0),(0x41,16),(0x6b,),(0x22,5),(0x24,0),
          fp,(0x20,3),(0x36,2,8),(0x20,0),(0x04,),
          fp,(0x41,8),(0x6a,),(0x21,6),(0x05,),(0x20,1),(0x41,12),(0x6a,),(0x21,6),(0x0b,),
          (0x20,2),(0x20,6),(0x28,2,0),(0x6a,),fp,(0x41,16),(0x6a,),(0x24,0),(0x0b,)]
    result=lower(encode(code,2),{},params,int_type,static=True,object_abi=True,force_definition_webs=True,
                 reference_layout=lambda ti:{12:dict(int_type,target='Value')} if ti==4 else None)
    proof,=[e for e in result['stateIR']['operations'] if e['kind']=='common-address-load']
    assert sorted(proof['addressOffsets'])==[8,12]
    return """
class AddressReceiver { public int Value; }
class MixedAddressFixture
{
    static int Read(int chooseFrame, AddressReceiver other,int bias,int value) { BODY }
    public static int ENTRY()
    {
        if (Read(1,null,3,7) != 10) return 1;
        if (Read(0,new AddressReceiver { Value=11 },3,7) != 14) return 2;
        try { Read(0,null,3,7); return 3; }
        catch (System.NullReferenceException) { return 0; }
    }
}
""".replace('BODY',result['source']).replace('ENTRY',entry)


def test_mixed_address_load_keeps_path_specific_csharp_reads(tmp_path):
    from recovery.code.wasm.test_erased_receiver import run_managed

    run_managed(tmp_path,mixed_address_fixture('Main'))


def test_frame_receiver_call_runs_once_on_each_unconditional_exit():
    frame=dict(local=3,size=16)
    member=dict(static=False,parameters=[],result=dict(storage='reference'),metadataMethodIndex=17,evidence={'slot':7})
    def distribute_call(*, before=(), inside_loop=False, target=member, second_offset=12):
        consumer=[(0x20,2),(0x41,0),(0x10,7)]
        if inside_loop:
            consumer=[(0x03,),*consumer,(0x1a,),(0x20,0),(0x0d,0),(0x0b,)]
        rows=[(0x20,0),(0x04,),(0x20,3),(0x41,4),(0x6a,),(0x21,2),
              (0x05,),(0x20,3),(0x41,second_offset),(0x6a,),(0x21,2),(0x0b,),*before,*consumer,(0x0b,)]
        nodes=tree([tuple(list(row)) for row in rows])
        return distribute(nodes,local_webs(nodes)[2],frame,{('direct',7,0):target})
    nodes,proof,_=distribute_call()
    assert proof==[dict(kind='common-frame-receiver-call',local=2,addressOffsets=[4,12],metadataMethodIndex=17,source={'slot':7})]
    assert nodes[-1]==(0x20,2)
    for arm in nodes[1][1:]:
        assert arm[-3:]==[(0x41,0),(0x10,7),(0x21,2)]
    for options in (dict(before=[(0x10,9)]),dict(inside_loop=True),dict(second_offset=16),
                    dict(target=dict(member,static=True)),dict(target=dict(member,parameters=[{}]))):
        assert not distribute_call(**options)[1]
