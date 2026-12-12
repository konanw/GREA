"""A table slot may denote a function shared by original instance methods."""
import hashlib,json,struct,subprocess
from pathlib import Path
from types import SimpleNamespace
import pytest
from grea.recovery.code.wasm.method_fragments import prepare
from recovery.test_wasm_code_sources import section, uleb


def fixture(root,*,different_body=False,duplicate_body=False,live_info=False,ambiguous=False,nominal=False,inherit=False,wrong_abi=False,wide=False,hidden_local=False,private_nominal=False,type_only=False,void=False,unregistered_slot=False,protected_actual=False,same_declaring=False,different_formal=False,base_dispatch=False,other_receiver=False):
    root.mkdir(exist_ok=True);strings=bytearray();names={}
    def name(s):
        if s not in names:names[s]=len(strings);strings.extend(s.encode()+b'\0')
        return names[s]
    definitions=['Caller','Actual','Nominal','Object']+(['Dummy'+str(i)for i in range(70)]if wide else[]);nclass=len(definitions);methods=[];types=[];fields=[];slots=[];next_slot=3;next_field=0
    for ti,n in enumerate(definitions):
        declarations=[('Run',0)]if ti==0 else[('Read',1)]+([('AlsoRead',3)]if ambiguous else[])if ti==1 else[('Wrong',2)]if ti==2 else[]if ti==3 else[('Read',next_slot)]
        if same_declaring and ti in (1,2):
            declarations = [('Read',1),('Wrong',2)] if ti==1 else []
        if ti>=4:next_slot+=1
        ms=len(methods);fs=len(fields);fc=int(ti not in(0,3)and not(ti==1 and inherit))
        if fc:fields.append(struct.pack('<IiI',name('other'if ti==2 else'value'),nclass,0x04000001+fs))
        for method,slot in declarations:
            visibility = 1 if private_nominal and slot==2 else 4 if protected_actual and slot==1 else 6
            if base_dispatch and ti in (1, 2):
                visibility = 0x40 | 4
            param_start = 0 if ti==0 else 3 if slot==2 and different_formal else 2
            index=len(methods);methods.append(struct.pack('<IiiiiIHHHH',name(method),ti,nclass+int(void),param_start,-1,0x06000001+index,visibility,0,65535,2 if ti==0 else 1));slots.append((ti,method,slot,index))
        parent = -1 if ti==3 else 2 if ti==1 and inherit else 1 if ti==0 and protected_actual else 3
        types.append(struct.pack('<IIiiiiiIiiiiiiiiHHHHHHHHII',name(n),name('System'if ti==3 else'Example'),ti,-1,parent,-1,-1,1,fs,ms,0,0,0,-1,0,0,len(declarations),0,fc,0,0,0,0,0,0,0x02000001+ti))
    params=b''.join(struct.pack('<IIi',name(n),0x08000001+i,t)for i,(n,t)in enumerate([('obj',2 if nominal else 1),('n',nclass),('n',nclass)]))
    if different_formal:
        params+=struct.pack('<IIi',name('n'),0x08000004,nclass+1+int(void))
    raw=bytearray(8+31*8);pairs=[(len(raw),0)]*31
    for table,data in [(2,strings),(5,b''.join(methods)),(10,params),(11,b''.join(fields)),(19,b''.join(types))]:pairs[table]=(len(raw),len(data));raw.extend(data)
    struct.pack_into('<II',raw,0,0xfab11baf,29)
    for i,pair in enumerate(pairs):struct.pack_into('<II',raw,8+i*8,*pair)
    memory=bytearray(8192)
    def put(at,*v):struct.pack_into('<'+'I'*len(v),memory,at,*v)
    type_kinds=[28 if i==3 else 18 for i in range(nclass)]+[8]+([1] if void else [])+([9] if different_formal else [])
    put(56,len(type_kinds),128);put(72,nclass,512);put(4096,8)
    for i,kind in enumerate(type_kinds):
        put(128+i*4,2048+i*8);put(2048+i*8,i if kind==18 else 0,kind<<16|6)
        if i<nclass:put(512+i*4,4096 if i not in(0,3)and not(i==1 and inherit)else 0)
    caller=bytes.fromhex('00200120024100410211')+bytes([2 if wrong_abi else 3 if type_only else 1,0,11])
    if base_dispatch and not other_receiver:
        caller = caller[:2] + b'\0' + caller[3:]
    callee=bytes.fromhex('0020002001360208' if void else '00200028020820016a')
    if live_info:
        callee += bytes.fromhex('20022802001a' if void else '20022802006a')
    callee+=b'\x0b';bodies=[caller,callee]
    if hidden_local:
        # A br_table forces the general local-web path, where dropping the
        # shared body's unused-MethodInfo proof previously changed merges.
        bodies[0]=b'\0'+bytes.fromhex('024041000e00000b')+caller[1:].replace(bytes.fromhex('41004102'),bytes.fromhex('20024102'))
    table=[0]+[1]*max(slot for _,_,slot,_ in slots)
    if different_body or duplicate_body:
        bodies.append(callee if duplicate_body else bytes.fromhex('00200041003602080b' if void else '00200028020820016b0b'))
        table[1]=2
    if wrong_abi:bodies.append(bytes.fromhex('0043000000000b'))
    result=bytes.fromhex('00' if void else '017f')
    callee_signature=bytes.fromhex('60037f7f7f')+result
    signatures=bytes([4 if type_only else 3])+bytes.fromhex('60047f7f7f7f')+result+callee_signature+bytes.fromhex('60037f7f7f017d')
    if type_only:signatures+=callee_signature
    codes=[0,1]+([2 if wrong_abi else 1]if len(bodies)==3 else[])
    wasm=b'\0asm\1\0\0\0'+section(1,signatures)+section(3,uleb(len(bodies))+bytes(codes))+section(4,b'\1\x70\0'+uleb(len(table)))+section(5,b'\1\0\1')+section(9,b'\1\0\x41\0\x0b'+uleb(len(table))+b''.join(uleb(x)for x in table))+section(10,uleb(len(bodies))+b''.join(uleb(len(v))+v for v in bodies))+section(11,b'\1\0\x41\0\x0b'+uleb(len(memory))+memory)
    chunks=['// Image 0: Game.dll - 0']
    for ti,n in enumerate(definitions):
        parent = ' : Nominal' if ti==1 and inherit else ' : Actual' if ti==0 and protected_actual else ''
        chunks+=['// Namespace: '+('System'if ti==3 else'Example'),'public class '+n+parent+' // TypeDefIndex: '+str(ti),'{']
        if ti not in(0,3)and not(ti==1 and inherit):chunks+=['public int '+('other'if ti==2 else'value')+'; // 0x8']
        for owner,method,slot,index in slots:
            if owner!=ti:continue
            chunks+=['// RVA: '+('-1' if ti==2 and unregistered_slot else hex(slot)),'public int '+method+'('+('Nominal'if nominal else'Actual')+' obj, int n) { }'if ti==0 else'public int '+method+'(int n) { }']
            if private_nominal and slot==2:chunks[-1]=chunks[-1].replace('public int','private int')
            if protected_actual and slot==1:chunks[-1]=chunks[-1].replace('public int','protected int')
            if base_dispatch and ti in (1, 2):chunks[-1]=chunks[-1].replace('public int','protected virtual int')
            if void:chunks[-1]=chunks[-1].replace(' int '+method+'(', ' void '+method+'(', 1)
            if different_formal and slot==2:chunks[-1]=chunks[-1].replace('(int ', '(uint ', 1)
        chunks+=['}']
    def pin(n,data):
        p=root/n;p.write_bytes(data);return dict(path=str(p),sha256=hashlib.sha256(data).hexdigest())
    request=dict(schemaVersion=1,profile='instance-state-v1',metadata=pin('metadata',raw),dump=pin('dump','\n'.join(chunks).encode()),segments=[pin('module',wasm)],metadataRegistrationAddress=32,methods=[0,1,next(i for _,_,slot,i in slots if slot==2)])
    p=pin('request.json',json.dumps(request).encode());return SimpleNamespace(manifest=p['path'],expected_manifest=p['sha256'],output=str(root/'out'))


def recovered(root,**options):return json.loads(Path(prepare(fixture(root,**options))['report']).read_text())


@pytest.mark.parametrize('option',[None,'nominal','inherit','different_body','live_info','ambiguous'])
def test_inaccessible_table_declaration_requires_a_distinct_typed_receiver(tmp_path,option):
    report = recovered(tmp_path,private_nominal=True,**({option:True} if option else {}))
    caller = next((m for m in report['methods'] if m['metadataMethodIndex']==0),None)
    if option:
        assert caller is None
    else:
        assert '@Read(@n)' in caller['source'] and caller['dependenciesNotClaimedRestored']==[1]
        proof, = [op for op in caller['stateIR']['operations'] if op['kind']=='original-table-function-alias']
        assert (proof['dispatchSlot'],proof['methodSlot'],proof['nominal'])==(2,1,False)


@pytest.mark.parametrize('option', [None, 'hidden_local', 'nominal', 'inherit', 'live_info', 'ambiguous', 'protected_actual'])
def test_inaccessible_void_table_declaration_needs_an_exact_accessible_receiver(tmp_path, option):
    report = recovered(tmp_path, private_nominal=True, void=True, **({option: True} if option else {}))
    caller = next((m for m in report['methods'] if m['metadataMethodIndex'] == 0), None)
    if option and option != 'hidden_local':
        assert caller is None
    else:
        assert '@Read(@n);' in caller['source']
        proof, = [op for op in caller['stateIR']['operations'] if op['kind'] == 'original-table-function-alias']
        assert (proof['dispatchSlot'], proof['methodSlot']) == (2, 1)
        if option == 'hidden_local':
            assert any(op['kind'] == 'unused-hidden-local-read' for op in caller['stateIR']['operations'])


@pytest.mark.parametrize('option', [None, 'different_body', 'duplicate_body', 'live_info', 'ambiguous', 'wrong_abi', 'protected_actual'])
def test_unregistered_table_slot_requires_the_same_function_and_exact_receiver(tmp_path, option):
    report = recovered(tmp_path, unregistered_slot=True, **({option: True} if option else {}))
    caller = next((m for m in report['methods'] if m['metadataMethodIndex'] == 0), None)
    if option:
        assert caller is None
    else:
        assert '@Read(@n)' in caller['source']
        proof, = [op for op in caller['stateIR']['operations'] if op['kind'] == 'original-table-function-alias']
        assert proof['unregisteredDispatchSlot']
        assert (proof['dispatchSlot'], proof['methodSlot'], proof['receiverTypeIndex']) == (2, 1, 1)


@pytest.mark.parametrize('option', [None, 'different_body', 'different_formal', 'live_info', 'protected_actual'])
def test_inaccessible_table_call_can_use_a_public_alias_on_the_same_type(tmp_path, option):
    report = recovered(tmp_path, same_declaring=True, private_nominal=True, void=True,
                       **({option: True} if option else {}))
    caller = next((m for m in report['methods'] if m['metadataMethodIndex'] == 0), None)
    if option:
        assert caller is None
    else:
        assert '@Read(@n);' in caller['source']
        proof, = [op for op in caller['stateIR']['operations'] if op['kind'] == 'original-table-function-alias']
        assert (proof['originalTableMethodIndex'], proof['metadataMethodIndex']) == (2, 1)


@pytest.mark.parametrize('option', [None, 'other_receiver', 'different_body', 'different_formal', 'live_info', 'wrong_abi'])
def test_inaccessible_protected_table_call_can_use_immediate_base_without_redispatch(tmp_path, option):
    report = recovered(tmp_path, base_dispatch=True, protected_actual=True, void=True,
                       **({option: True} if option else {}))
    caller = next((m for m in report['methods'] if m['metadataMethodIndex'] == 0), None)
    if option:
        assert caller is None
    else:
        assert 'base.@Read(@n);' in caller['source']
        proof, = [op for op in caller['stateIR']['operations'] if op['kind'] == 'original-table-function-alias']
        assert (proof['dispatchSlot'], proof['methodSlot'], proof['baseTypeIndex']) == (2, 1, 1)


@pytest.mark.parametrize('wrong_abi', [False, True])
def test_call_indirect_matches_types_even_without_a_definition_using_the_type(tmp_path, wrong_abi):
    report = recovered(tmp_path, nominal=True, type_only=True, wrong_abi=wrong_abi)
    caller = next((m for m in report['methods'] if m['metadataMethodIndex'] == 0), None)
    if wrong_abi:
        assert caller is None
    else:
        assert '@Wrong(@n)' in caller['source']


@pytest.mark.parametrize('wide',[False,True])
def test_original_function_and_receiver_select_unique_other_table_identity(tmp_path,wide):
    r=recovered(tmp_path,wide=wide);m=next(m for m in r['methods']if m['metadataMethodIndex']==0);assert '@Read(@n)'in m['source']and '@Wrong'not in m['source']
    proof=next(x for x in m['stateIR']['operations']if x['kind']=='original-table-function-alias');assert proof['metadataMethodIndex']==1 and proof['dispatchSlot']==2 and proof['methodSlot']==1 and not proof['nominal'];assert proof['source']['sha256']==proof['dispatchSource']['sha256'];assert m['dependenciesNotClaimedRestored']==[1]


@pytest.mark.parametrize('option',['different_body','duplicate_body','live_info','ambiguous','wrong_abi'])
def test_missing_function_equivalence_context_or_unique_owner_stays_gap(tmp_path,option):
    r=recovered(tmp_path,**{option:True});assert not any(m['metadataMethodIndex']==0 for m in r['methods'])


@pytest.mark.parametrize('inherit',[False,True])
def test_original_slot_is_preserved_when_its_receiver_is_admissible(tmp_path,inherit):
    r=recovered(tmp_path,nominal=not inherit,inherit=inherit);m=next(m for m in r['methods']if m['metadataMethodIndex']==0);assert '@Wrong(@n)'in m['source'];assert m['dependenciesNotClaimedRestored']==[2]


@pytest.mark.parametrize('wide',[False,True])
@pytest.mark.parametrize('live_info',[False,True])
def test_shared_body_preserves_only_proven_dead_hidden_local_read(tmp_path,wide,live_info):
    r=recovered(tmp_path,nominal=True,wide=wide,live_info=live_info,hidden_local=True)
    m=next(m for m in r['methods']if m['metadataMethodIndex']==0)
    omitted=[x for x in m['stateIR']['operations']if x['kind']=='unused-hidden-local-read']
    assert bool(omitted)==(not live_info)
    if omitted:assert omitted[0]['local']==2
    assert '@Wrong(@n)'in m['source']


def test_folded_string_receiver_keeps_exact_source_identity_without_type_index():
    from grea.recovery.code.wasm.wasm_state_ir import lower
    string=dict(identity='string',storage='reference',type='string')
    integer=dict(identity='int',storage='int',type='int')
    target=dict(metadataMethodIndex=7,name='CompareTo',owner='System.String',static=False,parameters=[string],result=integer,evidence={},receiverIdentity='string',receiverTypeIndex=10,methodInfoUnused=True,tableAliasEvidence=dict(nominal=True))
    calls={('indirect',2,0):dict(foldedCandidates=[target],foldedIdentities=2)}
    r=lower(bytes.fromhex('0020012002410041021100000b'),{},[dict(string,name='a'),dict(string,name='b')],integer,calls=calls,object_abi=True,general=True,owner_index=0,owner_type='Example.Caller',receiver_compatible=lambda a,b:a==b)
    assert '@a.@CompareTo(@b)'in r['source']and r['dependenciesNotClaimedRestored']==[7]


def test_direct_folded_call_still_requires_receiver_type_evidence():
    from grea.recovery.code.wasm.wasm_state_ir import lower
    string=dict(identity='string',storage='reference',type='string',typeDefinitionIndex=10)
    integer=dict(identity='int',storage='int',type='int')
    target=dict(metadataMethodIndex=7,name='CompareTo',owner='System.String',static=False,parameters=[string],result=integer,evidence={},receiverIdentity='string',receiverTypeIndex=10,methodInfoUnused=True)
    other=dict(target,metadataMethodIndex=8,name='Other',owner='Example.Other',receiverTypeIndex=20)
    calls={('direct',2,0):dict(foldedCandidates=[target,other],foldedIdentities=2)}
    r=lower(bytes.fromhex('0020012002410010020b'),{},[dict(string,name='a'),dict(string,name='b')],integer,calls=calls,object_abi=True,owner_index=0,owner_type='Example.Caller',receiver_compatible=lambda a,b:a==b)
    assert '@a.@CompareTo(@b)'in r['source']and r['dependenciesNotClaimedRestored']==[7]


def test_native_shared_table_call_keeps_declared_receiver_arithmetic_and_null(tmp_path):
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk');cs=sorted((sdk/'sdk').glob('*/Roslyn/bincore/csc.dll'));refs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*'));runtime=sorted((sdk/'shared/Microsoft.NETCore.App').glob('*'))
    if not(sdk/'dotnet').is_file()or not cs or not refs or not runtime:pytest.skip('Installed .NET SDK unavailable')
    root=tmp_path/'source';root.mkdir();r=recovered(root);bodies={m['metadataMethodIndex']:m['source']for m in r['methods']}
    code='''namespace Example {public class Actual {public int value;public int Read(int n){ACTUAL}}public class Nominal {public int other;public int Wrong(int n){NOMINAL}}public class Caller {public int Run(Actual obj,int n){CALLER}}}
class Probe {static int Main(){var c=new Example.Caller();foreach(int a in new[]{int.MinValue,-9,0,1,int.MaxValue})foreach(int b in new[]{int.MinValue,-1,0,9,int.MaxValue})if(c.Run(new Example.Actual{value=a},b)!=unchecked(a+b))return 1;try{c.Run(null,3);return 2;}catch(System.NullReferenceException){}return 0;}}
'''.replace('ACTUAL',bodies[1]).replace('NOMINAL',bodies[2]).replace('CALLER',bodies[0]);src=tmp_path/'Probe.cs';src.write_text(code);dll=tmp_path/'Probe.dll';rsp=tmp_path/'compile.rsp';rsp.write_text('\n'.join(['-nologo','-target:exe',f'-out:"{dll}"',*[f'-r:"{x}"'for x in sorted(refs[-1].glob('*.dll'))],f'"{src}"']))
    p=subprocess.run([str(sdk/'dotnet'),str(cs[-1]),'@'+str(rsp)],capture_output=True,text=True,timeout=60);assert p.returncode==0,p.stdout+p.stderr
    (tmp_path/'Probe.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm=refs[-1].name,framework=dict(name='Microsoft.NETCore.App',version=runtime[-1].name)))))
    p=subprocess.run([str(sdk/'dotnet'),str(dll)],capture_output=True,text=True,timeout=30);assert p.returncode==0,p.stdout+p.stderr
