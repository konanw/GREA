"""A literal IL2CPP interface slot must retain the original dispatch and ABI."""
import hashlib
import json
from pathlib import Path
import struct
import subprocess
from types import SimpleNamespace
import pytest
from grea.recovery.code.wasm.method_fragments import prepare
from grea.recovery.code.wasm.wasm_state_ir import lower
from grea.recovery.code.wasm.wasm_virtual_dispatch import recognize
from recovery.test_wasm_code_sources import section, uleb
from recovery.code.wasm.test_wasm_state_methods import leb


def helper(slot=8, *, sret=False, copies=False):
    # (sret?, itf, obj, long, bool) -> int (or a struct through sret).
    b = int(sret)
    get = lambda n: b'\x20'+uleb(n)
    prefix = get(0)+b'\x21\x05' if copies and sret else b''
    lead = (get(5 if copies else 0) if sret else b'')+get(b+1)+get(b+2)+get(b+3)
    return (b'\x01\x01\x7f' if copies and sret else b'\x00')+prefix+get(b+1)+get(b)+b'\x41'+leb(slot)+b'\x10\x02\x21'+uleb(b)+lead+get(b)+b'\x28\x02\x04'+get(b)+b'\x28\x02\x00\x11\x03\x00\x0b'


@pytest.mark.parametrize('sret,copies',[(False,False),(True,True)])
@pytest.mark.parametrize('slot',[0,8,46,65534])
def test_literal_slot_keeps_arguments_and_hidden_result(sret,copies,slot):
    r=recognize(helper(slot,sret=sret,copies=copies),dict(params=[0x7f]*(2+int(sret))+[0x7e,0x7f],results=[] if sret else[0x7f]))
    assert r==dict(kind='interface',arguments=[0x7e,0x7f],results=[] if sret else[0x7f],structReturn=sret,lookup=2,typeIndex=3,fixedSlot=slot)


@pytest.mark.parametrize('slot',[-1,65535,65536])
def test_literal_slot_must_fit_an_original_virtual_slot(slot):
    assert recognize(helper(slot),dict(params=[0x7f,0x7f,0x7e,0x7f],results=[0x7f])) is None


@pytest.mark.parametrize('old,new',[
    ('200120004108','200020014108'),   # receiver and interface swapped
    ('200120022003','200120032002'),   # source arguments reordered
    ('280204','280208'),             # wrong MethodInfo offset
    ('280200','280204'),             # wrong method pointer offset
    ('1103000b','1103010b'),         # non-default table
    ('1103000b','11030041001a0b'),   # extra effect
])
def test_literal_does_not_relax_the_lookup_or_invocation_template(old,new):
    body=bytes.fromhex(helper().hex().replace(old,new))
    assert body!=helper()
    assert recognize(body,dict(params=[0x7f,0x7f,0x7e,0x7f],results=[0x7f])) is None


def fixture(root, *, indirect=False, wrong_outer=False, wrong_inner=False,
            wrong_lookup=False, wrong_metadata=False, missing_slot=False,
            ambiguous=False, inaccessible=False, unknown_interface=False,
            two_helpers=False):
    root.mkdir(exist_ok=True);strings=bytearray();names={}
    def name(s):
        if s not in names:names[s]=len(strings);strings.extend(s.encode()+b'\0')
        return names[s]
    types=[]
    for i,(ns,n,parent,start,count,flags)in enumerate([
        ('Example','Host',2,0,1,1),('Example','ISink',-1,1,2,0xa1),('System','Object',-1,3,0,1)]):
        types.append(struct.pack('<IIiiiiiIiiiiiiiiHHHHHHHHII',name(n),name(ns),i,-1,parent,-1,-1,flags,0,start,0,0,0,-1,0,0,count,0,0,0,0,0,0,0,0,0x02000001+i))
    methods=b''.join(struct.pack('<IiiiiIHHHH',name(n),owner,3,start,-1,0x06000001+i,flags,0,slot,count)
        for i,(n,owner,start,count,flags,slot)in enumerate([
            ('Run',0,0,3,6,65535),('Use',1,3,2,0x5c1 if inaccessible else 0x5c6,7 if missing_slot else 8),
            ('Other',1,3,2,0x5c6,8 if ambiguous else 9)]))
    parameters=b''.join(struct.pack('<IIi',name(n),0x08000001+i,ti)for i,(n,ti)in enumerate([
        ('sink',1),('n',4),('enabled',5),('n',3 if wrong_metadata else 4),('enabled',5)]))
    raw=bytearray(8+31*8);pairs=[(len(raw),0)]*31
    for table,data in [(2,strings),(5,methods),(10,parameters),(19,b''.join(types))]:
        pairs[table]=(len(raw),len(data));raw.extend(data)
    struct.pack_into('<II',raw,0,0xfab11baf,29)
    for i,pair in enumerate(pairs):struct.pack_into('<II',raw,8+i*8,*pair)
    memory=bytearray(1024)
    def put(at,*values):struct.pack_into('<'+'I'*len(values),memory,at,*[v&0xffffffff for v in values])
    put(32+24,6,128);put(32+40,3,192);put(192,0,0,0)
    for i,kind in enumerate([18,18,28,8,10,2]):
        put(128+i*4,256+i*8);put(256+i*8,i if i<3 else 0,kind<<16|6)
    put(800,0x20000003)  # Encoded TypeInfo for registered type index 1.
    args=(b'\x41\x00' if unknown_interface else b'\x41'+leb(800)+b'\x28\x02\x00')+bytes.fromhex('200120022003')
    call=bytes.fromhex('410111'+('03'if wrong_outer else'01')+'00')if indirect else bytes.fromhex('1001')
    caller=b'\x00'+args+call+(args+bytes.fromhex('10046a')if two_helpers else b'')+b'\x0b'
    first=helper();second=first[:-1]+b'\x0f\x0b'
    bodies=[caller,first,bytes.fromhex('0041000b'),bytes.fromhex('0041000b'),second]
    sigs=[([0x7f,0x7f,0x7e,0x7f,0x7f],[0x7f]),([0x7f,0x7f,0x7e,0x7f],[0x7f]),
          ([0x7f]*3,[0x7f]),([0x7f,0x7f if wrong_inner else 0x7e,0x7f,0x7f],[0x7f])]
    signatures=uleb(len(sigs))+b''.join(b'\x60'+uleb(len(p))+bytes(p)+uleb(len(r))+bytes(r)for p,r in sigs)
    wasm=(b'\0asm\1\0\0\0'+section(1,signatures)+section(3,bytes([5,0,1,1 if wrong_lookup else 2,3,1]))+
          section(4,b'\1\x70\0\5')+section(5,b'\1\0\1')+
          section(9,bytes.fromhex('010041000b050001020304'))+
          section(10,b'\5'+b''.join(uleb(len(v))+v for v in bodies))+
          section(11,b'\1\0\x41\0\x0b'+uleb(len(memory))+memory))
    dump='''// Image 0: Game.dll - 0
// Namespace: Example
public class Host // TypeDefIndex: 0
{
// RVA: 0x0
public int Run(Example.ISink sink, long n, bool enabled) { }
}
// Namespace: Example
public interface ISink // TypeDefIndex: 1
{
// RVA: -1
public abstract int Use(long n, bool enabled) { }
// RVA: -1
public abstract int Other(long n, bool enabled) { }
}
// Namespace: System
public class Object // TypeDefIndex: 2
{
}
'''
    def pin(n,data):
        p=root/n;p.write_bytes(data);return dict(path=str(p),sha256=hashlib.sha256(data).hexdigest())
    request=dict(schemaVersion=1,profile='instance-state-v1',metadata=pin('metadata',raw),dump=pin('dump',dump.encode()),
                 segments=[pin('module',wasm)],metadataRegistrationAddress=32,methods=[0])
    p=pin('request.json',json.dumps(request).encode())
    return SimpleNamespace(manifest=p['path'],expected_manifest=p['sha256'],output=str(root/'out'))


def recovered(root,**options):
    return json.loads(Path(prepare(fixture(root,**options))['report']).read_text())


@pytest.mark.parametrize('indirect',[False,True])
def test_metadata_and_original_helper_bind_a_fixed_interface_call(tmp_path,indirect):
    r=recovered(tmp_path,indirect=indirect);assert not r['blockedMethods'];m=r['methods'][0]
    assert '@sink.@Use(@n, @enabled)'in m['source']
    assert m['dependenciesNotClaimedRestored']==[1]
    proof=next(o for o in m['stateIR']['operations']if o['kind']=='fixed-interface-slot')
    assert proof['slot']==8 and proof['metadataMethodIndex']==1 and proof['source']['functionIndex']==1
    assert proof['source']['sha256']==hashlib.sha256(helper()).hexdigest()
    call, = (o for o in m['stateIR']['operations'] if o['kind']=='call')
    assert call['receiverParameterIndex']==0


@pytest.mark.parametrize('option',[
    'wrong_inner','wrong_lookup','wrong_metadata','missing_slot','ambiguous','inaccessible','unknown_interface'])
def test_literal_slot_cannot_replace_metadata_signature_or_type_proof(tmp_path,option):
    r=recovered(tmp_path,**{option:True});assert not r['methods']and r['blockedMethods']


def test_indirect_outer_abi_is_also_checked(tmp_path):
    r=recovered(tmp_path,indirect=True,wrong_outer=True);assert not r['methods']and r['blockedMethods']


def test_dispatch_cache_does_not_reuse_another_helpers_byte_evidence(tmp_path):
    r=recovered(tmp_path,two_helpers=True);assert not r['blockedMethods']
    ops=r['methods'][0]['stateIR']['operations']
    fixed=[o for o in ops if o['kind']=='fixed-interface-slot']
    assert [o['source']['functionIndex']for o in fixed]==[1,4]
    calls=[o for o in ops if o['kind']=='call']
    assert [o['source']['functionIndex']for o in calls]==[1,4]


def test_ordinary_reference_argument_retains_the_source_call_that_produced_it():
    node = dict(identity='18:3',storage='reference',type='Example.Node',typeDefinitionIndex=3)
    void = dict(identity='void',storage='void',type='void')
    factory = dict(metadataMethodIndex=17,static=True,result=node,parameters=[],owner='Example.Factory',name='Make',
                   evidence=dict(methodSpecIndex=7,methodInfoAddress=40))
    consumer = dict(metadataMethodIndex=21,static=True,result=void,parameters=[node],owner='Example.Host',name='Use',evidence={})
    def arguments(code, parameters):
        r=lower(bytes.fromhex(code),{},parameters,void,static=True,object_abi=True,
                calls={('direct',5,0):factory,('direct',6,0):consumer})
        return r['stateIR']['operations'][-1].get('referenceArguments',[])
    assert arguments('0041001005410010060b',[])==[dict(parameterIndex=0,producerInstruction=2,typeIndex=3)]
    assert not arguments('002000410010060b',[dict(node,name='existing')])


def test_ambiguous_null_keeps_the_parameter_of_the_source_method():
    void = dict(identity='void',storage='void',type='void')
    obj = dict(identity='18:3',storage='reference',type='Example.Entry',typeDefinitionIndex=3)
    def invocation(param):
        target = dict(metadataMethodIndex=4,static=True,result=void,parameters=[param],owner='Example.Host',name='Use',evidence={})
        return lower(bytes.fromhex('004100410010060b'),{},[],void,static=True,object_abi=True,
                     calls={('direct',6,0):target})['source']
    assert 'Use(default(Example.Entry))' in invocation(dict(obj,qualifiedNull=True))
    assert 'Use(null)' in invocation(obj)


def ordered_call():
    integer=dict(identity='int',storage='int',type='int')
    long=dict(identity='long',storage='long',type='long')
    boolean=dict(identity='bool',storage='bool',type='bool')
    sink=dict(identity='18:1',storage='reference',type='Example.ISink',typeDefinitionIndex=1)
    calls={('direct',i,0):dict(metadataMethodIndex=i,name=name,owner='Example.Program',static=True,parameters=[],result=result,evidence={})
           for i,name,result in [(10,'Receiver',sink),(11,'Number',long),(12,'Flag',boolean)]}
    info=dict(kind='interface',arguments=[0x7e,0x7f],results=[0x7f],structReturn=False,fixedSlot=8,evidence={})
    target=dict(metadataMethodIndex=1,name='Use',owner='Example.ISink',static=False,parameters=[long,boolean],result=integer,
                invoker='interface',receiverIdentity='18:1',receiverTypeIndex=1,evidence={})
    body=bytes.fromhex('0041e4002802004100100a4100100b4100100c10010b')
    return lower(body,{},[],integer,object_abi=True,resolve_usage=lambda _:dict(kind='type-info',type=dict(typeDefinitionIndex=1,name='Example.ISink')),
                 calls=calls,invoker=lambda key:info if key==('direct',1,0)else None,virtual_target=lambda *args:target)


def test_fixed_slot_keeps_a_struct_return_location_before_the_receiver():
    from recovery.code.wasm.test_wasm_state_methods import field
    float_type=dict(identity='float',storage='float',type='float')
    target=dict(metadataMethodIndex=1,name='Position',owner='Example.ISink',static=False,parameters=[],
                result=dict(identity='Vec',storage='struct',type='Vec',components={0:field('float','float','x','float')}),
                invoker='interface',receiverIdentity='18:1',receiverTypeIndex=1,evidence={})
    info=dict(kind='interface',arguments=[],results=[],structReturn=True,fixedSlot=8,evidence={})
    body=bytes.fromhex('00230041106b210120012400200141e4002802002000280208100720012a0200200141106a24000b')
    r=lower(body,{8:dict(field('reference','18:1','Sink','Example.ISink'),typeDefinitionIndex=1)},[],float_type,object_abi=True,
            resolve_usage=lambda _:dict(kind='type-info',type=dict(typeDefinitionIndex=1,name='Example.ISink')),
            invoker=lambda key:info if key==('direct',7,0)else None,virtual_target=lambda *args:target)
    assert '.@Position();'in r['source']and 'greaFrameWord0 = greaCallResult'in r['source']
    assert r['dependenciesNotClaimedRestored']==[1]


def test_native_interface_dispatch_returns_throws_and_preserves_argument_order(tmp_path):
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk')
    compilers=sorted((sdk/'sdk').glob('*/Roslyn/bincore/csc.dll'));refs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*'));runtimes=sorted((sdk/'shared/Microsoft.NETCore.App').glob('*'))
    if not(sdk/'dotnet').is_file()or not compilers or not refs or not runtimes:pytest.skip('Installed .NET SDK unavailable')
    source=recovered(tmp_path/'fixture')['methods'][0]['source']
    code='''namespace Example {
    public interface ISink { int Use(long n, bool enabled); }
    public class Sink : ISink { public static bool Fail; public int Use(long n, bool enabled) {
        if(Fail) throw new System.InvalidOperationException(); return enabled ? checked((int)n+7) : -1; } }
    public class Host { public int Run(ISink sink, long n, bool enabled) { BODY } }
    public class Program {
      static int Order; static bool FailNumber;
      public static ISink Receiver() { Order=Order*10+1; return new Sink(); }
      public static long Number() { Order=Order*10+2; if(FailNumber) throw new System.ArgumentException(); return 35; }
      public static bool Flag() { Order=Order*10+3; return true; }
      public static int Ordered() { ORDERED_BODY }
      public static void Main() {
        var host=new Host();
        if(Ordered()!=42 || Order!=123) throw new System.Exception("dispatch/order");
        Order=0; FailNumber=true;
        try { Ordered(); throw new System.Exception("argument throw lost"); }
        catch(System.ArgumentException) { if(Order!=12) throw new System.Exception("argument order"); }
        if(host.Run(new Sink(),1,false)!=-1) throw new System.Exception("bool");
        try { host.Run(null,1,true); throw new System.Exception("null accepted"); }
        catch(System.NullReferenceException) { }
        Sink.Fail=true;
        try { host.Run(new Sink(),1,true); throw new System.Exception("throw lost"); }
        catch(System.InvalidOperationException) { }
        System.Console.WriteLine("fixed-interface-ok");
      }
    }}'''.replace('ORDERED_BODY',ordered_call()['source']).replace('BODY',source)
    p=tmp_path/'Program.cs';p.write_text(code);dll=tmp_path/'Program.dll'
    result=subprocess.run([str(sdk/'dotnet'),str(compilers[-1]),'/nologo','/target:exe','/out:'+str(dll),*[('/r:'+str(p))for p in refs[-1].glob('*.dll')],str(p)],capture_output=True,text=True,timeout=60)
    assert result.returncode==0,result.stdout+result.stderr
    (tmp_path/'Program.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm='net'+'.'.join(runtimes[-1].name.split('.')[:2]),framework=dict(name='Microsoft.NETCore.App',version=runtimes[-1].name)))))
    result=subprocess.run([str(sdk/'dotnet'),str(dll)],capture_output=True,text=True,timeout=30)
    assert result.returncode==0,result.stdout+result.stderr
    assert result.stdout.strip()=='fixed-interface-ok'
