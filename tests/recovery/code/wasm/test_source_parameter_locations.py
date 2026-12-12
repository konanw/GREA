"""Typed ref/out entry locations preserve writes, aliases and normal-return facts."""
import pytest
from grea.recovery.code.wasm.wasm_state_ir import lower

INT=dict(identity='int',storage='int',type='int')
VOID=dict(identity='void',storage='void',type='void')
def param(kind='ref',**kw):return dict(INT,name='p',byRef=kind,**kw)
def recover(code,parameters=None,result=VOID,**kw):
    return lower(bytes.fromhex(code),{},parameters or[param()],result,static=True,object_abi=True,**kw)


def test_whole_out_value_zero_or_forward_is_definitely_assigned():
    record=dict(identity='17:4',storage='struct',type='Pair',typeKind=17,typeDefinitionIndex=4,payloadBytes=8)
    parameter=dict(record,name='p',byRef='out')
    target=dict(metadataMethodIndex=9,name='Fill',owner='Checks',static=True,parameters=[dict(record,byRef='out')],result=VOID,evidence={})
    def zero(key,at,count):
        return {'functionIndex':8} if (key,at,count)==(('direct',8,0),0,8) else None
    code='0020010440200041081008052000410010090b0b'
    options=dict(parameters=[parameter,dict(INT,name='condition')],frame_zero=zero,calls={('direct',9,0):target})
    r=recover(code,**options)
    assert '@p = default;' in r['source'] and 'Checks.@Fill(out @p)' in r['source']
    assert [o['bytes'] for o in r['stateIR']['operations'] if o['kind']=='whole-parameter-zero']==[8]
    for altered in (code.replace('41081008','41041008'),code.replace('200041001009',''),
                    code.replace('41081008','41081007')):
        with pytest.raises(ValueError):
            recover(altered,**options)


def test_reference_to_value_reads_a_proved_public_member_at_its_native_offset():
    value=dict(identity='17:4',storage='struct',type='Pair',typeKind=17,typeDefinitionIndex=4,payloadBytes=8,name='p',byRef='ref')
    member=dict(INT,target='Right',sourceName='Right',sourceFieldVisibility=6,declaringTypeIndex=4,metadataFieldIndex=29)
    def read(desc, field=member, op='280204'):
        return recover('002000'+op+'0b',parameters=[desc],result=INT,value_layout=lambda n:{4:field} if n==4 else {})
    r=read(value)
    assert '@p.@Right' in r['source'] and any(o.get('metadataFieldIndex')==29 for o in r['stateIR']['operations'])
    for f in (dict(member,sourceFieldVisibility=1),dict(member,sourceExplicitLayout=True),dict(member,declaringTypeIndex=2)):
        with pytest.raises(ValueError):read(value,f)
    with pytest.raises(ValueError):read(dict(value,byRef='out'))
    with pytest.raises(ValueError):read(value,op='280200')


def test_component_frame_contract_does_not_change_a_registered_byref_entry():
    member = dict(INT, target='Right', sourceFieldVisibility=6,
                  declaringTypeIndex=4, metadataFieldIndex=29)
    p = dict(name='p', identity='17:4', storage='struct', type='Pair', typeKind=17,
             typeDefinitionIndex=4, payloadBytes=8, byRef='ref', components={4: member})

    def store(parameter, layout):
        return recover('00200041073602040b', parameters=[parameter], value_layout=lambda _: layout,
                       function_signature={'params': [0x7f, 0x7f], 'results': []})

    assert store(p, {4: member})['source'] == '@p.@Right = unchecked((int)(7));'
    for bad in (dict(p, payloadBytes=None), dict(p, typeKind=21), dict(p, typeDefinitionIndex=-1)):
        with pytest.raises(ValueError, match='requires exact value layout'):
            store(bad, {4: member})
    with pytest.raises(ValueError, match='proved member layout'):
        store(p, {})
    with pytest.raises(ValueError, match='foreign receiver mutation'):
        store(dict(p, byRef='in'), {4: member})


def test_out_record_assignment_meets_member_writes_and_a_whole_forward(tmp_path):
    from grea.recovery.code.wasm.wasm_parameter_locations import complete_out_members
    from recovery.code.wasm.test_erased_receiver import run_managed

    record = dict(identity='17:4', storage='struct', type='Pair', typeKind=17,
                  typeDefinitionIndex=4, payloadBytes=8, name='p', byRef='out')
    left = dict(INT, target='Left', sourceFieldVisibility=6, declaringTypeIndex=4, metadataFieldIndex=20)
    right = dict(left, target='Right', metadataFieldIndex=21)
    members = {0: left, 4: right}
    record['outMembers'] = complete_out_members(members, 4, 8, 2)
    assert record['outMembers'] == (0, 4)
    target = dict(fill('out'), owner='Check', parameters=[record])
    opts = dict(parameters=[record, dict(INT, name='flag')], calls={('direct', 7, 0): target},
                value_layout=lambda ti: members if ti == 4 else {})
    left_store, right_store = '20004101360200', '20004102360204'
    read_left = '20002802001a'
    # A block forces source-label dataflow. The callee writes both fields on
    # one path and the WASM stores write the very same location on the other.
    prefix = '00024020010440'
    forward = '052000410010070b0b'
    source = recover(prefix + left_store + read_left + right_store + forward + '0b', **opts)['source']
    run_managed(tmp_path, '''public struct Pair { public int Left, Right; }
public class Check {
    public static void Fill(out Pair p) { p = new Pair { Left = 3, Right = 4 }; }
    static void Read(out Pair p, int flag) { BODY }
    public static int Main() {
        Read(out var a, 1);
        Read(out var b, 0);
        return a.Left == 1 && a.Right == 2 && b.Left == 3 && b.Right == 4 ? 0 : 1;
    }
}'''.replace('BODY', source))
    with pytest.raises(ValueError, match='out parameter lacks definite write on return'):
        recover(prefix + left_store + forward + '0b', **opts)
    with pytest.raises(ValueError, match='out parameter lacks definite write on reaching path'):
        recover(prefix + read_left + left_store + right_store + forward + '0b', **opts)
    for wrong in ({0: left}, {0: left, 3: right}, {0: left, 4: dict(right, sourceFieldReadonly=True)},
                  {0: left, 4: dict(right, targetApiAdapter={'targetMember': 'Right'})}):
        assert complete_out_members(wrong, 4, 8, 2) == ()
    assert complete_out_members(members, 4, 8, 3) == ()  # A registered field is absent.


def test_ref_load_store_and_address_alias_keep_the_same_location():
    r=recover('01017f200021022002200228020041016a36020020022802000b',result=INT)
    assert '@p ='in r['source']and 'return 'in r['source']
    ops=r['stateIR']['operations'];assert sum(o['kind']=='source-parameter-read'for o in ops)==2
    assert any(o['kind']=='source-parameter-write'for o in ops)
    assert 'greaAlias'in r['source']or 'greaStateValue'in r['source']


def test_readonly_parameter_cannot_be_written_forwarded_as_ref_or_zeroed():
    assert '@p' in recover('0020002802000b', parameters=[param('in')], result=INT)['source']
    with pytest.raises(ValueError):
        recover('00200041003602000b', parameters=[param('in')])
    with pytest.raises(ValueError, match='not writable'):
        recover('002000410010070b', parameters=[param('in')], calls={('direct', 7, 0): fill('ref')})

    point = dict(name='p', identity='17:4', storage='struct', type='Point', typeKind=17,
                 typeDefinitionIndex=4, payloadBytes=8, byRef='in')
    member = dict(INT, target='Y', sourceFieldVisibility=6, declaringTypeIndex=4, metadataFieldIndex=20)
    opts = dict(parameters=[point], value_layout=lambda _: {4: member})
    assert '@p.@Y' in recover('0020002802040b', result=INT, **opts)['source']
    with pytest.raises(ValueError):
        recover('00200041003602040b', **opts)
    with pytest.raises(ValueError, match='read-only'):
        recover('002000410810080b', frame_zero=lambda *_: {'functionIndex': 8}, **opts)


def test_readonly_aggregate_loads_a_nested_scalar_only_at_the_proved_offset():
    long = dict(identity='long', storage='long', type='long')
    leaf = dict(long, target='Raw', offset=0, sourceFieldVisibility=6,
                declaringTypeIndex=5, metadataFieldIndex=20)
    member = dict(identity='17:5', storage='struct', type='Amount', typeDefinitionIndex=5,
                  target='Value', sourceFieldVisibility=6, declaringTypeIndex=4, metadataFieldIndex=19)
    p = dict(name='p', identity='17:4', storage='struct', type='Amounts', typeKind=17,
             typeDefinitionIndex=4, payloadBytes=16, byRef='in')

    def load(declared=leaf, resolved=leaf, opcode='290308', body=None):
        return recover(body or '002000'+opcode+'0b', parameters=[p], result=long,
                       value_layout={4: {8: dict(member, scalarAbiField=declared)}, 5: {0: resolved}}.get)

    assert '@p.@Value.@Raw' in load()['source']
    for changed in (dict(leaf, offset=4), dict(leaf, declaringTypeIndex=7), dict(leaf, sourceExplicitLayout=True)):
        with pytest.raises(ValueError):
            load(declared=changed)
    with pytest.raises(ValueError):
        load(resolved=dict(leaf, metadataFieldIndex=21))
    with pytest.raises(ValueError):
        load(opcode='290300')
    scratch = load(body='01017f230041106b210220022400200220002903083703002002290300200241106a24000f0b')['source']
    assert '@p.@Value.@Raw' in scratch
    assert 'uint greaFrameWord0 = 0u;' in scratch and 'uint greaFrameWord4 = 0u;' in scratch
    assert 'System.BitConverter' not in scratch


def test_out_assigns_on_both_paths_and_no_default_is_invented():
    ps=[param('out'),dict(INT,name='flag')]
    r=recover('00200104402000410136020005200041023602000b0b',parameters=ps)
    assert 'if ('in r['source']and '@p = 'in r['source']and 'default'not in r['source']


@pytest.mark.parametrize('code',[
    '0020002802001a0b',  # unassigned read
    '0020010440200041013602000b0b', # one normal branch lacks write
    '000f0b', # early normal return
    '00024020010d00200041013602000b0b', # a branch skips the only write
    '00024020010d00200041013602000b20002802001a200041023602000b', # read before later write
    '00024020010e010000200041013602000b0b', # all switch arms skip the write
])
def test_out_unwritten_or_unproved_paths_remain_gaps(code):
    with pytest.raises(ValueError,match='out parameter'):
        recover(code,parameters=[param('out'),dict(INT,name='flag')])


def test_out_writes_merge_at_structured_exits():
    ps=[param('out'),dict(INT,name='flag')]
    assert '@p =' in recover('000240200041013602000b0b',parameters=ps)['source']
    # The early block exit and the fall-through both write the original parameter.
    row = recover('00024020010440200041013602000c010b200041023602000b0b',parameters=ps)
    assert row['source'].count('@p =') == 2


def fill(*modifiers):
    return dict(metadataMethodIndex=7,name='Fill',owner='Example',static=True,
                parameters=[dict(INT,byRef=m)if m else dict(INT,name='v')for m in modifiers],result=VOID,evidence={})


def test_branch_forwarding_to_a_callee_out_is_the_definite_write():
    ps=[param('out'),dict(INT,name='flag')]
    calls={('direct',7,0):fill('out')}
    # Both arms assign: one through the callee, one by a store.
    r=recover('00200104402000410010070005200041013602000b0b',parameters=ps,calls=calls)
    assert 'Example.@Fill(out @p)'in r['source']and '@p = 'in r['source']
    # A block that forwards before a later store keeps both source effects in order.
    r=recover('0002402000410010070b200041013602000b',parameters=[param('out')],calls=calls)
    assert r['source'].index('Example.@Fill(out @p)')<r['source'].index('@p = ')
    # The other arm falls through without any assignment.
    with pytest.raises(ValueError,match='out parameter'):
        recover('00200104402000410010070b0b',parameters=ps,calls=calls)


def test_out_throw_path_does_not_need_an_invented_assignment():
    r=recover('00200104400005200041023602000b0b',parameters=[param('out'),dict(INT,name='flag')])
    assert 'throw new'in r['source']and 'default'not in r['source']


@pytest.mark.parametrize('load,store,value,desc',[
    ('290300','370300','4203',dict(identity='long',storage='long',type='long')),
    ('2a0200','380200','430000803f',dict(identity='float',storage='float',type='float')),
    ('2b0300','390300','44000000000000f03f',dict(identity='double',storage='double',type='double')),
    ('280200','360200','4100',dict(identity='string',storage='reference',type='string')),
])
def test_exact_wide_float_and_reference_locations(load,store,value,desc):
    r=recover('002000'+value+store+'2000'+load+'0b',parameters=[dict(desc,name='p',byRef='out')],result=desc)
    assert '@p ='in r['source']and 'return 'in r['source']


@pytest.mark.parametrize('code',['0020002802010b','0020002903000b','0020002801000b'])
def test_wrong_offset_width_and_alignment_are_rejected(code):
    with pytest.raises(ValueError):recover(code,result=INT)


def test_ref_forwarding_is_invariant_and_does_not_copy_the_value():
    target=dict(metadataMethodIndex=7,name='Bump',owner='Example',static=True,parameters=[dict(INT,byRef='ref')],result=VOID,evidence={})
    r=recover('002000410010070b',calls={('direct',7,0):target})
    assert 'Example.@Bump(ref @p)'in r['source']
    target['parameters']=[dict(identity='uint',storage='uint',type='uint',byRef='ref')]
    with pytest.raises(ValueError,match='type or offset'):recover('002000410010070b',calls={('direct',7,0):target})


def test_unassigned_out_is_assigned_only_by_a_completed_callee_out():
    r=recover('002000410010070b',parameters=[param('out')],calls={('direct',7,0):fill('out')})
    assert 'Example.@Fill(out @p)'in r['source']and 'default'not in r['source']
    assert [e.get('assignedBy')for e in r['stateIR']['operations']if e['kind']=='source-parameter-reference']==['callee-out']
    # A `ref` callee reads the location, so it cannot be this method's first write.
    with pytest.raises(ValueError,match='definite write'):
        recover('002000410010070b',parameters=[param('out')],calls={('direct',7,0):fill('ref')})
    # Within one call the forward is not yet a write: `Fill(out p, ref p)` and `Fill(out p, p)` stay unassigned.
    with pytest.raises(ValueError,match='definite write'):
        recover('0020002000410010070b',parameters=[param('out')],calls={('direct',7,0):fill('out','ref')})
    with pytest.raises(ValueError,match='definite write'):
        recover('00200020002802004100 10070b'.replace(' ',''),parameters=[param('out')],calls={('direct',7,0):fill('out',None)})
    # After the call completes the parameter is readable like any assigned location.
    r=recover('0020004100100720002802000b',parameters=[param('out')],calls={('direct',7,0):fill('out')},result=INT)
    assert 'Example.@Fill(out @p)'in r['source']and 'return 'in r['source']
    mismatch=fill('out');mismatch['parameters']=[dict(identity='uint',storage='uint',type='uint',byRef='out')]
    with pytest.raises(ValueError,match='type or offset'):
        recover('002000410010070b',parameters=[param('out')],calls={('direct',7,0):mismatch})


@pytest.mark.parametrize('entry', ['ref-store', 'in-read', 'ref-void', 'out-void'])
def test_raw_signature_ref_modifier_and_wasm_pointer_abi(tmp_path, entry):
    import json,struct,hashlib
    from pathlib import Path
    from recovery.code.wasm.test_source_call_adapters import fixture
    from recovery.test_wasm_code_sources import section, uleb
    from grea.recovery.code.wasm.method_fragments import prepare
    args=fixture(tmp_path,nongeneric=True);request=Path(args.manifest);q=json.loads(request.read_text())
    direction = entry.split('-')[0]
    is_void = entry.endswith('-void')
    raw=bytearray((tmp_path/'metadata').read_bytes());at=struct.unpack_from('<I',raw,8+10*8)[0];struct.pack_into('<i',raw,at+8,5)
    if is_void:
        methods = struct.unpack_from('<I', raw, 8+5*8)[0]
        struct.pack_into('<i', raw, methods+8, 3)
    (tmp_path/'metadata').write_bytes(raw);q['metadata']['sha256']=hashlib.sha256(raw).hexdigest()
    dump=(tmp_path/'dump').read_text().replace('int Run(int n)', ('void' if is_void else 'int')+' Run('+direction+' int n)')
    (tmp_path/'dump').write_text(dump, newline="\n");q['dump']['sha256']=hashlib.sha256(dump.encode()).hexdigest()
    wasm=(tmp_path/'module').read_bytes();pos=8;rebuilt=bytearray(wasm[:8])
    def read():
        nonlocal pos
        n=shift=0
        while True:
            v=wasm[pos];pos+=1;n|=(v&127)<<shift
            if not v&128:return n
            shift+=7
    while pos<len(wasm):
        tag=wasm[pos];pos+=1;size=read();data=bytearray(wasm[pos:pos+size]);pos+=size
        if is_void and tag==1:
            data=bytes([5])+data[1:]+bytes.fromhex('60037f7f7f00')
        elif is_void and tag==3:
            data[1]=4
        if tag==10:
            main = {'ref-store': '002001200128020041016a36020020012802000b', 'in-read': '0020012802000b'}
            bodies=[bytes.fromhex(main.get(entry, '00010b')),
                    bytes.fromhex('00200020016a0b'),bytes.fromhex('0020004101200110010b')]
            data=b'\3'+b''.join(uleb(len(v))+v for v in bodies)
        elif tag==11:
            attrs = {'ref': 0, 'in': 1, 'out': 2}[direction]
            memory=bytearray(data[-1024:]);struct.pack_into('<I',memory,56,6);struct.pack_into('<I',memory,148,296);struct.pack_into('<II',memory,296,0,(8<<16)|(1<<29)|attrs);data=data[:-1024]+memory
        rebuilt.extend(section(tag,data))
    (tmp_path/'module').write_bytes(rebuilt);q['segments'][0]['sha256']=hashlib.sha256(rebuilt).hexdigest();request.write_text(json.dumps(q));args.expected_manifest=hashlib.sha256(request.read_bytes()).hexdigest()
    r=json.loads(Path(prepare(args)['report']).read_text())
    if entry=='out-void':
        assert not r['methods'] and 'out parameter lacks definite write' in r['blockedMethods'][0]['reason']
    else:
        assert not r['blockedMethods']
        m=r['methods'][0]
        assert direction+' int n' in m['qualifiedSignature']
        if is_void:
            assert (m['kind'], m['source']) == ('source-noop', '')
        else:
            assert '@n' in m['source']
    wrong = 'out' if direction=='ref' else 'ref'
    dump=dump.replace('Run('+direction+' int n)','Run('+wrong+' int n)');(tmp_path/'dump').write_text(dump, newline="\n");q['dump']['sha256']=hashlib.sha256(dump.encode()).hexdigest();request.write_text(json.dumps(q));args.expected_manifest=hashlib.sha256(request.read_bytes()).hexdigest();args.output=str(tmp_path/'bad')
    r=json.loads(Path(prepare(args)['report']).read_text())
    diagnostic = 'By-ref state values need a separate ABI' if direction=='in' else 'modifier disagrees'
    assert not r['methods'] and diagnostic in r['blockedMethods'][0]['reason']


def test_native_byref_aliases_snapshot_before_write_and_exception_order(tmp_path):
    import json,subprocess
    from pathlib import Path
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk');compilers=sorted((sdk/'sdk').glob('*/Roslyn/bincore/csc.dll'));refs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*'));runtimes=sorted((sdk/'shared/Microsoft.NETCore.App').glob('*'))
    if not compilers or not refs or not runtimes:pytest.skip('Installed .NET SDK unavailable')
    # p and q can alias. The first read must be captured before q is overwritten.
    body=recover('01017f200028020021032001410936020020030b',parameters=[param(),dict(INT,name='q',byRef='ref')],result=INT)['source']
    call=dict(metadataMethodIndex=7,name='Fail',owner='Probe',static=True,parameters=[],result=VOID,evidence={})
    fail=recover('002000410336020041001007200041043602000b',calls={('direct',7,0):call})['source']
    branch=recover('00200104402000410136020005200041023602000b0b',parameters=[param('out'),dict(INT,name='flag')])['source']
    rotate=recover('00200020002802002001773602000b',parameters=[param(),dict(INT,name='count')])['source']
    source='''class Probe { static void Rotate(ref int p,int count) { ROTATE } static int Alias(ref int p,ref int q) { BODY } static void WriteFail(ref int p) { FAIL }
    public static void Fail() { throw new System.InvalidOperationException(); }
    static void Fill(out int p,int flag) { BRANCH }
    static int Main() { foreach(int n in new[]{0,1,-1,int.MinValue,123456789}) foreach(int k in new[]{int.MinValue,-65,-32,-1,0,1,31,32,33,int.MaxValue}) { int z=n;Rotate(ref z,k);if((uint)z!=System.Numerics.BitOperations.RotateLeft((uint)n,k))return 6; } int p=5; if(Alias(ref p,ref p)!=5||p!=9)return 1;
    try{WriteFail(ref p);return 2;}catch(System.InvalidOperationException){}if(p!=3)return 3;
    Fill(out p,1);if(p!=1)return 4;Fill(out p,0);return p==2?0:5; } }'''.replace('BODY',body).replace('FAIL',fail).replace('BRANCH',branch).replace('ROTATE',rotate)
    p=tmp_path/'Probe.cs';p.write_text(source);dll=tmp_path/'Probe.dll';cp=subprocess.run([str(sdk/'dotnet'),str(compilers[-1]),'/nologo','/target:exe','/out:'+str(dll),*['/r:'+str(x)for x in refs[-1].glob('*.dll')],str(p)],capture_output=True,text=True,timeout=60);assert cp.returncode==0,cp.stdout+cp.stderr
    (tmp_path/'Probe.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm=refs[-1].name,framework=dict(name='Microsoft.NETCore.App',version=runtimes[-1].name)))))
    rp=subprocess.run([str(sdk/'dotnet'),str(dll)],capture_output=True,text=True,timeout=30);assert rp.returncode==0,rp.stdout+rp.stderr


def test_rotate_in_byref_body_uses_portable_unsigned_shifts():
    for opcode in ('77','78'):
        r=recover('00200020002802002001'+opcode+'3602000b',parameters=[param(),dict(INT,name='count')])
        assert 'BitOperations'not in r['source']and '<<'in r['source']and '>>'in r['source']


def test_field_read_after_branch_merge_preserves_definite_out_writes(tmp_path):
    from recovery.code.wasm.test_erased_receiver import run_managed
    def receiver(name, i):
        return dict(identity='18:'+str(i),storage='reference',type=name,typeDefinitionIndex=i,name=name.lower())
    layout={1:{8:dict(INT,target='First')},2:{12:dict(INT,target='Last')}}
    ps=[receiver('FirstRow',1),receiver('LastRow',2),dict(INT,name='condition'),param('out')]
    # Each branch computes a field address on a different receiver. Both reach the same read.
    branches='01017f0240024020020d00200041086a21050c010b2001410c6a21050b20052802002105'
    store='200320053602000f'
    def lift(first_exit):
        return recover(branches+'20020440'+first_exit+'0b200341793602000f0b',
                       parameters=ps,reference_layout=layout.get)
    result=lift(store)
    moved,=[e for e in result['stateIR']['operations'] if e['kind']=='common-address-load']
    assert sorted(moved['addressOffsets'])==[8,12]
    run_managed(tmp_path, """class FirstRow { public int First; } class LastRow { public int Last; }
class Check {
    static void Read(FirstRow firstrow, LastRow lastrow, int condition, out int p) { BODY }
    public static int Main() {
        Read(new FirstRow { First = 8 }, null, 0, out int a);
        Read(null, new LastRow { Last = 19 }, 1, out int b);
        return a == -7 && b == 19 ? 0 : 1;
    }
}""".replace('BODY',result['source']))
    with pytest.raises(ValueError, match='out parameter lacks definite write on return'):
        lift('0f')
