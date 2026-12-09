"""Typed ref/out entry locations preserve writes, aliases and normal-return facts."""
import pytest
from grea.recovery.code.wasm.wasm_state_ir import lower

INT=dict(identity='int',storage='int',type='int')
VOID=dict(identity='void',storage='void',type='void')
def param(kind='ref',**kw):return dict(INT,name='p',byRef=kind,**kw)
def recover(code,parameters=None,result=VOID,**kw):
    return lower(bytes.fromhex(code),{},parameters or[param()],result,static=True,object_abi=True,**kw)


def test_ref_load_store_and_address_alias_keep_the_same_location():
    r=recover('01017f200021022002200228020041016a36020020022802000b',result=INT)
    assert '@p ='in r['source']and 'return 'in r['source']
    ops=r['stateIR']['operations'];assert sum(o['kind']=='source-parameter-read'for o in ops)==2
    assert any(o['kind']=='source-parameter-write'for o in ops)
    assert 'greaAlias'in r['source']or 'greaStateValue'in r['source']


def test_out_assigns_on_both_paths_and_no_default_is_invented():
    ps=[param('out'),dict(INT,name='flag')]
    r=recover('00200104402000410136020005200041023602000b0b',parameters=ps)
    assert 'if ('in r['source']and '@p = 'in r['source']and 'default'not in r['source']


@pytest.mark.parametrize('code',[
    '0020002802001a0b',  # unassigned read
    '0020010440200041013602000b0b', # one normal branch lacks write
    '000f0b', # early normal return
    '000240200041013602000b0b', # jumps require a separate proof
])
def test_out_unwritten_or_unproved_paths_remain_gaps(code):
    with pytest.raises(ValueError,match='out parameter'):
        recover(code,parameters=[param('out'),dict(INT,name='flag')])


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


def test_unassigned_out_forwarding_is_not_marked_written_before_call():
    target=dict(metadataMethodIndex=7,name='Fill',owner='Example',static=True,parameters=[dict(INT,byRef='out')],result=VOID,evidence={})
    with pytest.raises(ValueError,match='definite write'):recover('002000410010070b',parameters=[param('out')],calls={('direct',7,0):target})


def test_raw_signature_ref_modifier_and_wasm_pointer_abi(tmp_path):
    import json,struct,hashlib
    from pathlib import Path
    from recovery.code.wasm.test_source_call_adapters import fixture
    from recovery.test_wasm_code_sources import section, uleb
    from grea.recovery.code.wasm.method_fragments import prepare
    args=fixture(tmp_path,nongeneric=True);request=Path(args.manifest);q=json.loads(request.read_text())
    raw=bytearray((tmp_path/'metadata').read_bytes());at=struct.unpack_from('<I',raw,8+10*8)[0];struct.pack_into('<i',raw,at+8,5)
    (tmp_path/'metadata').write_bytes(raw);q['metadata']['sha256']=hashlib.sha256(raw).hexdigest()
    dump=(tmp_path/'dump').read_text().replace('Run(int n)','Run(ref int n)');(tmp_path/'dump').write_text(dump);q['dump']['sha256']=hashlib.sha256(dump.encode()).hexdigest()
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
        if tag==10:
            bodies=[bytes.fromhex('002001200128020041016a36020020012802000b'),bytes.fromhex('00200020016a0b'),bytes.fromhex('0020004101200110010b')]
            data=b'\3'+b''.join(uleb(len(v))+v for v in bodies)
        elif tag==11:
            memory=bytearray(data[-1024:]);struct.pack_into('<I',memory,56,6);struct.pack_into('<I',memory,148,296);struct.pack_into('<II',memory,296,0,(8<<16)|(1<<29));data=data[:-1024]+memory
        rebuilt.extend(section(tag,data))
    (tmp_path/'module').write_bytes(rebuilt);q['segments'][0]['sha256']=hashlib.sha256(rebuilt).hexdigest();request.write_text(json.dumps(q));args.expected_manifest=hashlib.sha256(request.read_bytes()).hexdigest()
    r=json.loads(Path(prepare(args)['report']).read_text());assert not r['blockedMethods'];m=r['methods'][0]
    assert 'ref int n'in m['qualifiedSignature']and '@n ='in m['source']
    dump=dump.replace('Run(ref int n)','Run(out int n)');(tmp_path/'dump').write_text(dump);q['dump']['sha256']=hashlib.sha256(dump.encode()).hexdigest();request.write_text(json.dumps(q));args.expected_manifest=hashlib.sha256(request.read_bytes()).hexdigest();args.output=str(tmp_path/'bad')
    r=json.loads(Path(prepare(args)['report']).read_text());assert not r['methods']and 'modifier disagrees'in r['blockedMethods'][0]['reason']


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
