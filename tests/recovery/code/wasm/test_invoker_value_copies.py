"""Invoker-local byte copies must cover the exact by-value source record."""
import hashlib,json,struct,subprocess
from pathlib import Path
from types import SimpleNamespace
import pytest
from grea.recovery.code.wasm.wasm_virtual_dispatch import recognize
from grea.recovery.code.wasm.method_fragments import prepare
from recovery.test_wasm_code_sources import section, uleb
from recovery.code.wasm.test_wasm_state_methods import leb


def helper(*,width=16,wrong_byte=False,extra_store=False,duplicate=False,literal=None):
    get=lambda i:b'\x20'+uleb(i)
    frame_size = 32 if duplicate and width == 16 else 16
    b=bytearray.fromhex('01047f230041')+leb(frame_size)+bytes.fromhex('6b21042004240020012000410810022103')
    b.extend(bytes.fromhex('2003280204210520032802002106'))
    for base in ([0, width] if duplicate else [0]):
        for at in range(0,width,8):
            b.extend(get(4)+get(2)+b'\x28\x02'+uleb(at)+b'\xad'+get(2)+b'\x28\x02'+uleb(at+(0 if wrong_byte else 4))+bytes.fromhex('ad422086843703')+uleb(base+at))
    if extra_store:b.extend(bytes.fromhex('20014100360200'))
    b.extend(bytes.fromhex('20012004'))
    if literal is not None:
        b.extend(bytes([literal[0]])+leb(literal[1]))
    b.extend(bytes.fromhex('20052006110300200441')+leb(frame_size)+bytes.fromhex('6a24000b'))
    return bytes(b)


def test_copy_shape_carries_exact_source_parameter_and_width():
    r=recognize(helper(),dict(params=[0x7f]*3,results=[]))
    assert r==dict(kind='interface',arguments=[0x7f],lookup=2,typeIndex=3,fixedSlot=8,argumentCopies=[dict(parameter=0,bytes=16)],results=[],structReturn=False)


@pytest.mark.parametrize('body',[
    helper(wrong_byte=True),helper(extra_store=True),helper(width=8),
    helper().replace(bytes.fromhex('370300'),bytes.fromhex('370304'),1),
    helper().replace(bytes.fromhex('200420052006'),bytes.fromhex('200220052006')),
    helper().replace(bytes.fromhex('200441106a2400'),bytes.fromhex('200441206a2400')),
    helper().replace(bytes.fromhex('110300'),bytes.fromhex('110301')),
])
def test_copy_mismatch_extra_effect_or_unbalanced_frame_is_rejected(body):
    r=recognize(body,dict(params=[0x7f]*3,results=[]))
    # A complete shorter transfer is a shape proof, but must fail the consumer's
    # declared record-width check (covered by the raw registration test below).
    if body==helper(width=8):assert r['argumentCopies']==[dict(parameter=0,bytes=8)]
    else:assert r is None


def fixture(root,*,copy_width=16,by_ref=False,wrong_inner=False,wrong_lookup=False,wrong_byte=False,duplicate=False,literal=None,wide_parameter=False):
    root.mkdir(exist_ok=True);strings=bytearray();names={}
    def name(s):
        if s not in names:names[s]=len(strings);strings.extend(s.encode()+b'\0')
        return names[s]
    types=[]
    for i,(ns,n,parent,ms,mc,fc,flags)in enumerate([
        ('Example','Host',2,0,1,0,1),('Example','ISink',-1,1,1,0,0xa1),('System','Object',-1,2,0,0,1),('Example','Vec',4,2,0,4,1),('System','ValueType',2,2,0,0,1)]):
        types.append(struct.pack('<IIiiiiiIiiiiiiiiHHHHHHHHII',name(n),name(ns),i,-1,parent,-1,-1,flags,0,ms,0,0,0,-1,0,0,mc,0,fc,0,0,0,0,0,0,0x02000001+i))
    methods=b''.join(struct.pack('<IiiiiIHHHH',name(n),owner,7,ps,-1,0x06000001+i,flags,0,slot,pc)for i,(n,owner,ps,pc,flags,slot)in enumerate([('Run',0,0,2,6,65535),('Use',1,2,1+int(literal is not None),0x5c6,8)]))
    arguments=[('sink',1),('v',3),('v',8 if by_ref else 3)]
    if literal is not None:arguments.append(('priority',6))
    params=b''.join(struct.pack('<IIi',name(n),0x08000001+i,ti)for i,(n,ti)in enumerate(arguments))
    fields=b''.join(struct.pack('<IiI',name(n),5,0x04000001+i)for i,n in enumerate('xyzw'))
    raw=bytearray(8+31*8);pairs=[(len(raw),0)]*31
    for table,data in [(2,strings),(5,methods),(10,params),(11,fields),(19,b''.join(types))]:pairs[table]=(len(raw),len(data));raw.extend(data)
    struct.pack_into('<II',raw,0,0xfab11baf,29)
    for i,pair in enumerate(pairs):struct.pack_into('<II',raw,8+i*8,*pair)
    memory=bytearray(1024)
    def put(at,*values):struct.pack_into('<'+'I'*len(values),memory,at,*[v&0xffffffff for v in values])
    put(56,9,128);put(72,5,192);put(192,0,0,0,400,0);put(400,8,12,16,20)
    for i,kind in enumerate([18,18,18,17,18,12,10 if wide_parameter else 8,1,17]):
        put(128+i*4,256+i*8);put(256+i*8,3 if i==8 else i if i<5 else 0,kind<<16|6|(1<<29 if i==8 else 0))
    put(800,0x20000003)
    caller=b'\x00\x41'+leb(800)+bytes.fromhex('2802002001200210010b')
    bodies=[caller,helper(width=copy_width,wrong_byte=wrong_byte,duplicate=duplicate,literal=literal),bytes.fromhex('0041000b'),bytes.fromhex('000b')]
    inner=[0x7f,0x7d if wrong_inner else 0x7f]+([0x7e if wide_parameter else 0x7f] if literal is not None else [])+[0x7f]
    sigs=[([0x7f]*4,[]),([0x7f]*3,[]),([0x7f]*(2 if wrong_lookup else 3),[0x7f]),(inner,[])]
    signatures=uleb(len(sigs))+b''.join(b'\x60'+uleb(len(p))+bytes(p)+uleb(len(r))+bytes(r)for p,r in sigs)
    wasm=b'\0asm\1\0\0\0'+section(1,signatures)+section(3,b'\4\0\1\2\3')+section(4,b'\1\x70\0\4')+section(5,b'\1\0\1')+section(9,bytes.fromhex('010041000b0400010203'))+section(10,b'\4'+b''.join(uleb(len(v))+v for v in bodies))+section(11,b'\1\0\x41\0\x0b'+uleb(len(memory))+memory)
    priority_type = 'long' if wide_parameter else 'int'
    extra_declaration = f', {priority_type} priority' if literal is not None else ''
    dump='''// Image 0: Game.dll - 0
// Namespace: Example
public class Host // TypeDefIndex: 0
{
// RVA: 0x0
public void Run(Example.ISink sink, Example.Vec v) { }
}
// Namespace: Example
public interface ISink // TypeDefIndex: 1
{
// RVA: -1
public abstract void Use(REFExample.Vec vEXTRA) { }
}
// Namespace: System
public class Object // TypeDefIndex: 2
{
}
// Namespace: Example
public struct Vec // TypeDefIndex: 3
{
public float x; // 0x0
public float y; // 0x4
public float z; // 0x8
public float w; // 0xc
}
// Namespace: System
public class ValueType // TypeDefIndex: 4
{
}
'''.replace('REF','ref 'if by_ref else'').replace('EXTRA',extra_declaration)
    def pin(n,data):
        p=root/n;p.write_bytes(data);return dict(path=str(p),sha256=hashlib.sha256(data).hexdigest())
    q=dict(schemaVersion=1,profile='instance-state-v1',metadata=pin('metadata',raw),dump=pin('dump',dump.encode()),segments=[pin('module',wasm)],metadataRegistrationAddress=32,methods=[0]);p=pin('request.json',json.dumps(q).encode());return SimpleNamespace(manifest=p['path'],expected_manifest=p['sha256'],output=str(root/'out'))


def test_raw_callee_record_size_and_dispatch_are_proved(tmp_path):
    r=json.loads(Path(prepare(fixture(tmp_path))['report']).read_text());assert not r['blockedMethods'],r['blockedMethods']
    m=r['methods'][0];assert '@sink.@Use(@v);'in m['source']and m['dependenciesNotClaimedRestored']==[1]
    op=next(o for o in m['stateIR']['operations']if o['kind']=='invoker-value-argument-copy');assert op['parameters']==[dict(parameter=0,bytes=16)]


def test_specialized_copy_keeps_the_literal_and_every_copied_byte(tmp_path):
    result=json.loads(Path(prepare(fixture(tmp_path,duplicate=True,literal=(0x41,-7)))['report']).read_text())
    method,=result['methods']
    assert '@sink.@Use(@v, ' in method['source'] and '-7' in method['source']
    ops={o['kind']:o for o in method['stateIR']['operations']}
    assert ops['invoker-constant-arguments']['parameters']==[dict(parameter=1,wasmType=0x7f,value=-7)]
    assert ops['invoker-value-argument-copy']['parameters']==[dict(parameter=0,bytes=16,duplicateFrameOffsets=[16])]
    bad=json.loads(Path(prepare(fixture(tmp_path/'mismatch',duplicate=True,literal=(0x42,-7)))['report']).read_text())
    assert not bad['methods'] and bad['blockedMethods']
    wide_value = -(1 << 40) - 7
    wide = fixture(tmp_path/'wide', duplicate=True, literal=(0x42,wide_value), wide_parameter=True)
    wide_method, = json.loads(Path(prepare(wide)['report']).read_text())['methods']
    literal, = [op for op in wide_method['stateIR']['operations'] if op['kind']=='invoker-constant-arguments']
    assert literal['parameters'] == [dict(parameter=1,wasmType=0x7e,value=wide_value)]
    assert str(wide_value & 0xffffffffffffffff)+'UL' in wide_method['source']


def test_spare_frame_range_must_be_a_whole_unescaped_copy_live_at_dispatch():
    body=helper(duplicate=True)
    signature=dict(params=[0x7f]*3,results=[])
    restore=bytes.fromhex('200441206a2400')
    for old,new in [
        ('370318','370314'),  # overlapping spare stores
        ('200228020cad42208684370318','2002280204ad42208684370318'),  # wrong upper word in spare copy
        ('2001200420052006','2001410020052006'),  # copied parameter never forwarded
        ('110300'+restore.hex(),restore.hex()+'110300'),  # frame returned before use
    ]:
        original=bytes.fromhex(old)
        assert original in body
        assert recognize(body.replace(original,bytes.fromhex(new)),signature) is None


@pytest.mark.parametrize('bad',[dict(copy_width=8),dict(by_ref=True),dict(wrong_inner=True),dict(wrong_lookup=True),dict(wrong_byte=True)])
def test_callee_copy_never_relaxes_width_ref_or_abi(tmp_path,bad):
    r=json.loads(Path(prepare(fixture(tmp_path,**bad))['report']).read_text());assert not r['methods']and r['blockedMethods']


def test_generated_interface_dispatch_copies_value_and_keeps_exceptions(tmp_path):
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk');compilers=sorted((sdk/'sdk').glob('*/Roslyn/bincore/csc.dll'));refs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*'));runtimes=sorted((sdk/'shared/Microsoft.NETCore.App').glob('*'))
    if not(sdk/'dotnet').is_file()or not compilers or not refs or not runtimes:pytest.skip('Installed .NET SDK unavailable')
    r=json.loads(Path(prepare(fixture(tmp_path/'source'))['report']).read_text());body=r['methods'][0]['source']
    source='''namespace Example { public struct Vec {public float x,y,z,w;} public interface ISink {void Use(Vec v);}
    public class Sink:ISink {public int Calls;public bool Fail;public Vec Seen; public void Use(Vec v){Calls++;Seen=v;v.x=99;if(Fail)throw new System.InvalidOperationException();}}
    public class Host {public void Run(ISink sink,Vec v){ BODY }
    static int Main(){var h=new Host();var s=new Sink();var v=new Vec{x=1,y=-2,z=float.PositiveInfinity,w=float.NaN};h.Run(s,v);if(s.Calls!=1||v.x!=1||s.Seen.y!=-2||!float.IsPositiveInfinity(s.Seen.z)||!float.IsNaN(s.Seen.w))return 1;s.Fail=true;try{h.Run(s,v);return 2;}catch(System.InvalidOperationException){}try{h.Run(null,v);return 3;}catch(System.NullReferenceException){}return s.Calls==2?0:4;}}}'''.replace('BODY',body)
    p=tmp_path/'Probe.cs';p.write_text(source);assembly=tmp_path/'Probe.dll';rsp=tmp_path/'compile.rsp';rsp.write_text('\n'.join(['-nologo','-target:exe',f'-out:"{assembly}"',*[f'-r:"{x}"'for x in sorted(refs[-1].glob('*.dll'))],f'"{p}"']))
    c=subprocess.run([str(sdk/'dotnet'),str(compilers[-1]),'@'+str(rsp)],capture_output=True,text=True,timeout=60);assert c.returncode==0,c.stdout+c.stderr
    (tmp_path/'Probe.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm=refs[-1].name,framework=dict(name='Microsoft.NETCore.App',version=runtimes[-1].name)))))
    ran=subprocess.run([str(sdk/'dotnet'),str(assembly)],capture_output=True,text=True,timeout=30);assert ran.returncode==0,ran.stdout+ran.stderr
