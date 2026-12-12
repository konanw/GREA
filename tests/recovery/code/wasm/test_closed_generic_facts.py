"""Closed instances retain their metadata arguments across result and field facts."""
import json,hashlib,struct
from pathlib import Path
import pytest
from grea.recovery.code.wasm.wasm_generic_facts import arguments_key, class_arguments
from grea.recovery.code.wasm.method_fragments import prepare
from recovery.code.wasm.test_inherited_generic_accessors import fixture
from recovery.test_wasm_code_sources import section, uleb


def edit_module(root,request,*,body=None,memory_change=None):
    wasm=(root/'module').read_bytes();pos=8;result=bytearray(wasm[:8])
    def integer(data,cursor):
        n=shift=0
        while True:
            v=data[cursor];cursor+=1;n|=(v&127)<<shift
            if not v&128:return n,cursor
            shift+=7
    while pos<len(wasm):
        tag=wasm[pos];pos+=1;size,pos=integer(wasm,pos);data=wasm[pos:pos+size];pos+=size
        if tag==10 and body is not None:
            count,cursor=integer(data,0);size,start=integer(data,cursor);data=uleb(count)+uleb(len(body))+body+data[start+size:]
        elif tag==11 and memory_change:
            memory=bytearray(data[-2048:]);memory_change(memory);data=data[:-2048]+memory
        result.extend(section(tag,data))
    (root/'module').write_bytes(result);request['segments'][0]['sha256']=hashlib.sha256(result).hexdigest()


def save(args,q):
    p=Path(args.manifest);p.write_text(json.dumps(q));args.expected_manifest=hashlib.sha256(p.read_bytes()).hexdigest()


def nested_fixture(root,**options):
    args=fixture(root,**options);q=json.loads(Path(args.manifest).read_text())
    edit_module(root,q,body=bytes.fromhex('0020012802082802080b'),memory_change=lambda m:struct.pack_into('<I',m,708,416))
    dump=(root/'dump').read_text().replace('Leaf : Mid<Host>','Leaf : Mid<Base<Host>>');(root/'dump').write_text(dump, newline="\n");q['dump']['sha256']=hashlib.sha256(dump.encode()).hexdigest();save(args,q);return args


def test_nested_closed_getter_retains_arguments_for_the_second_receiver(tmp_path):
    r=json.loads(Path(prepare(nested_fixture(tmp_path))['report']).read_text());assert not r['blockedMethods'];m=r['methods'][0]
    assert m['source'].count('.@Value')==2
    facts=[o for o in m['stateIR']['operations']if o['kind']=='inlined-accessor']
    assert [o['genericClassArguments']for o in facts]==[['Example.Base`1<Example.Host>'],['Example.Host']]
    assert facts[1]['closedReceiverArguments']and m['dependenciesNotClaimedRestored']==[1]


@pytest.mark.parametrize('option',['missing_spec','ambiguous','wrong_offset','wrong_abi','exact_conflict','cycle'])
def test_closed_arguments_do_not_replace_unique_method_body_evidence(tmp_path,option):
    r=json.loads(Path(prepare(nested_fixture(tmp_path,**{option:True}))['report']).read_text())
    assert not r['methods']and r['blockedMethods']


def test_cache_identity_distinguishes_equal_names_and_ignores_storage_address():
    a=dict(name='Example.Node',typeKind=18,typeDefinitionIndex=7,address=100)
    assert arguments_key([a])==arguments_key([dict(a,address=200)])
    assert arguments_key([a])!=arguments_key([dict(a,typeDefinitionIndex=8)])
    assert arguments_key([a])!=arguments_key([dict(a,byRef=True)])


def test_raw_and_expanded_arguments_must_match_definition_arity_and_closure():
    a=dict(name='Example.Node',typeKind=18,typeDefinitionIndex=7)
    td=dict(definition=dict(typeDefinitionIndex=8),arguments=[a]);resolve=lambda _:td
    assert class_arguments(8,100,resolve,lambda _:1)==class_arguments(8,[a],resolve,lambda _:1)
    for definition,value,arity in [(9,100,1),(8,100,2),(8,[dict(a,byRef=True)],1),(8,[dict(name='T',typeKind=19,genericParameterIndex=1)],1)]:
        with pytest.raises(ValueError):class_arguments(definition,value,resolve,lambda _:arity)


def field_fixture(root,*,store=False,readonly=False,private=False,wrong_offset=False,value_argument=False,closed_parameter=False,cycle=False):
    args=fixture(root,missing_spec=True,cycle=cycle);q=json.loads(Path(args.manifest).read_text())
    def memory(m):
        struct.pack_into('<I',m,380,(19<<16)|(1 if private else 6)|(0x20 if readonly else 0))
        if wrong_offset:struct.pack_into('<I',m,440,12)
        if value_argument:struct.pack_into('<I',m,708,408) # Mid<int>, not the shared reference layout
    edit_module(root,q,body=bytes.fromhex('002001200036020820012802080b')if store else None,memory_change=memory)
    dump=(root/'dump').read_text().replace('private T backing;',('private 'if private else'public ')+('readonly 'if readonly else'')+'T backing;')
    if closed_parameter:
        raw=bytearray((root/'metadata').read_bytes());at=struct.unpack_from('<I',raw,8+10*8)[0];struct.pack_into('<i',raw,at+8,12);(root/'metadata').write_bytes(raw);q['metadata']['sha256']=hashlib.sha256(raw).hexdigest();dump=dump.replace('Run(Leaf node)','Run(Base<Host> node)')
    (root/'dump').write_text(dump, newline="\n");q['dump']['sha256']=hashlib.sha256(dump.encode()).hexdigest();save(args,q);return args


@pytest.mark.parametrize('store',[False,True])
@pytest.mark.parametrize('closed_parameter',[False,True])
def test_closed_public_field_uses_exact_raw_offset_and_declaring_cast(tmp_path,store,closed_parameter):
    r=json.loads(Path(prepare(field_fixture(tmp_path,store=store,closed_parameter=closed_parameter))['report']).read_text());assert not r['blockedMethods'];m=r['methods'][0]
    assert '((Example.Base<Example.Host>)@node).@backing'in m['source']
    facts=[o for o in m['stateIR']['operations']if o['kind']=='closed-generic-field']
    assert len(facts)==(2 if store else 1)and facts[0]['declaringTypeIndex']==3 and facts[0]['offset']==8
    assert not m['dependenciesNotClaimedRestored']  # direct field, no invented accessor


@pytest.mark.parametrize('option',['private','wrong_offset','value_argument','cycle'])
def test_unproved_closed_field_layout_stays_blocked(tmp_path,option):
    r=json.loads(Path(prepare(field_fixture(tmp_path,**{option:True}))['report']).read_text());assert not r['methods']and r['blockedMethods']


def test_closed_readonly_field_can_be_read_but_not_written(tmp_path):
    a=tmp_path/'read';a.mkdir();r=json.loads(Path(prepare(field_fixture(a,readonly=True))['report']).read_text());assert r['methods']
    b=tmp_path/'write';b.mkdir();r=json.loads(Path(prepare(field_fixture(b,readonly=True,store=True))['report']).read_text());assert not r['methods']


def test_closed_receiver_proof_is_required_before_calling_original_parent():
    from grea.recovery.code.wasm.wasm_state_ir import lower
    void=dict(type='void',identity='void',storage='void');args=[dict(typeKind=18,typeDefinitionIndex=4,name='Example.Node')]
    parameter=dict(type='Example.Derived<Example.Node>',identity='closed:derived',storage='reference',name='node',genericDefinitionIndex=5,genericArguments=args)
    target=dict(metadataMethodIndex=7,receiverTypeIndex=3,receiverIdentity='18:3',owner='Example.Parent',static=False,name='Touch',parameters=[],result=void,evidence={})
    seen=[]
    def proof(a,b):seen.append((a,b));return a['genericDefinitionIndex']==5 and b['typeDefinitionIndex']==3
    r=lower(bytes.fromhex('002000410010070b'),{},[parameter],void,static=True,object_abi=True,calls={('direct',7,0):target},reference_assignable=proof)
    assert '((Example.Parent)@node).@Touch()'in r['source']and seen[0][0]['genericArguments']==args
    assert any(o['kind']=='closed-generic-receiver'for o in r['stateIR']['operations'])
    with pytest.raises(ValueError,match='receiver identity'):lower(bytes.fromhex('002000410010070b'),{},[parameter],void,static=True,object_abi=True,calls={('direct',7,0):target},reference_assignable=lambda a,b:False)


def test_native_closed_fields_and_nested_getters_preserve_targets_and_nulls(tmp_path):
    import subprocess
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk');compilers=sorted((sdk/'sdk').glob('*/Roslyn/bincore/csc.dll'));refs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*'));runtimes=sorted((sdk/'shared/Microsoft.NETCore.App').glob('*'))
    if not compilers or not refs or not runtimes:pytest.skip('Installed .NET SDK unavailable')
    a=tmp_path/'write';a.mkdir();write=json.loads(Path(prepare(field_fixture(a,store=True))['report']).read_text())['methods'][0]['source']
    a=tmp_path/'nested';a.mkdir();nested=json.loads(Path(prepare(nested_fixture(a))['report']).read_text())['methods'][0]['source']
    source='''namespace Example {
    public class Base<T> { public T backing; public T Value { get {return backing;} } }
    public class Mid<T>:Base<T>{} public class Leaf:Mid<Host>{public new Host backing;}
    public class NestedLeaf:Mid<Base<Host>>{}
    public class Host { public Host Write(Leaf node){ WRITE } public Host Nested(NestedLeaf node){ NESTED }
    public static int Main(){var h=new Host();var x=new Leaf();var other=new Host();x.backing=other;
    if(!object.ReferenceEquals(h,h.Write(x))||!object.ReferenceEquals(((Base<Host>)x).backing,h)||!object.ReferenceEquals(x.backing,other))return 1;
    var n=new NestedLeaf();n.backing=new Base<Host>();n.backing.backing=h;if(!object.ReferenceEquals(h,h.Nested(n)))return 2;
    try{h.Write(null);return 3;}catch(System.NullReferenceException){}n.backing=null;try{h.Nested(n);return 4;}catch(System.NullReferenceException){}return 0;} } }'''.replace('WRITE',write).replace('NESTED',nested)
    p=tmp_path/'Probe.cs';p.write_text(source);dll=tmp_path/'Probe.dll';cp=subprocess.run([str(sdk/'dotnet'),str(compilers[-1]),'/nologo','/target:exe','/out:'+str(dll),*['/r:'+str(x)for x in refs[-1].glob('*.dll')],str(p)],capture_output=True,text=True,timeout=60);assert cp.returncode==0,cp.stdout+cp.stderr
    (tmp_path/'Probe.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm=refs[-1].name,framework=dict(name='Microsoft.NETCore.App',version=runtimes[-1].name)))))
    rp=subprocess.run([str(sdk/'dotnet'),str(dll)],capture_output=True,text=True,timeout=30);assert rp.returncode==0,rp.stdout+rp.stderr


def test_definition_web_recheck_is_complete_lowering_and_rejects_unknown_calls():
    from grea.recovery.code.wasm.wasm_state_ir import lower
    from recovery.code.wasm.test_wasm_state_methods import field
    result=dict(identity='int',storage='int',type='int')
    # Original i32 local is now a reference to this; the load uses the bound field.
    r=lower(bytes.fromhex('01017f2000210220022802080b'),{8:field('int','int','Count','int')},[],result,object_abi=True,force_definition_webs=True)
    assert r['stateIR']['definitionWebRetry']and '.@Count'in r['source']and '= this;'in r['source']and 'GreaGap'not in r['source']
    with pytest.raises(ValueError):lower(bytes.fromhex('00410010090b'),{},[],result,object_abi=True,force_definition_webs=True)
    with pytest.raises(ValueError,match='complete object'):lower(bytes.fromhex('0041000b'),{},[],result,object_abi=True,force_definition_webs=True,diagnostic=True)


def test_loop_receiver_type_learned_after_first_use_is_replayed_without_gaps():
    from grea.recovery.code.wasm.wasm_state_ir import lower
    from recovery.code.wasm.test_wasm_state_methods import field
    body=bytes.fromhex('01017f03402002044020022802081a0b200021020c000b0b')
    fields={8:field('int','int','Count','int')};result=dict(identity='void',storage='void',type='void')
    options=dict(object_abi=True,owner_type='Example.Node',owner_index=0)
    diagnostic=lower(body,fields,[],result,diagnostic=True,**options)
    assert not diagnostic['blockers']and diagnostic['definitionWebTypes']
    complete=lower(body,fields,[],result,force_definition_webs=True,definition_web_types=diagnostic['definitionWebTypes'],**options)
    assert complete['stateIR']['definitionWebRetry']and '.@Count'in complete['source']and 'GreaGap'not in complete['source']
def test_closed_reference_definition_requires_the_same_registered_class_and_complete_arguments():
    from types import SimpleNamespace
    from grea.recovery.code.wasm.wasm_generic_facts import closed_reference_definition
    parameter=dict(typeKind=30,genericParameterIndex=21,name='T')
    word=dict(typeKind=8,name='int')
    td=dict(definition=dict(typeKind=18,typeDefinitionIndex=7),arguments=[word])
    resolver=SimpleNamespace(name=lambda n:'Group`1',type=lambda p:td)
    desc=dict(storage='reference',type='Group<int>',genericDefinitionIndex=7,genericArguments=99)
    assert closed_reference_definition(desc,resolver,lambda _:False)==7
    assert closed_reference_definition(dict(desc,genericArguments=[word]),resolver,lambda _:False)==7
    for other in (dict(desc,genericDefinitionIndex=9),dict(desc,type='Group<long>'),dict(desc,storage='struct'),
                  dict(desc,genericArguments=[parameter])):
        assert closed_reference_definition(other,resolver,lambda _:False) is None
    assert closed_reference_definition(desc,resolver,lambda _:True) is None


def test_protected_generic_field_uses_legal_base_and_keeps_hidden_field_distinct(tmp_path):
    from grea.recovery.code.wasm.wasm_state_ir import lower
    from recovery.code.wasm.test_erased_receiver import run_managed
    integer=dict(identity='int',storage='int',type='int')
    field=dict(integer,target='count',fieldReceiverType='Base<int>',closedGenericField=dict(offset=8),
               protectedQualifier=dict(base=True,receiver=False))
    code=bytes.fromhex('0020002802080b')
    body=lower(code,{8:field},[],integer,object_abi=True,owner_index=4,owner_type='Child')
    assert any(op.get('protectedQualifier')=='base' for op in body['stateIR']['operations'])
    source='''class Base<T> { protected int count=5; }
    class Child : Base<int> { private new int count=17;
        public int Read(){ BODY }
        public static int Main(){ var c=new Child(); return c.Read()==5 && c.count==17 ? 0 : 1; }
    }'''.replace('BODY',body['source'])
    run_managed(tmp_path,source)
    with pytest.raises(ValueError,match='hidden'):
        lower(code,{8:dict(field,protectedQualifier=dict(base=False,receiver=False))},[],integer,
              object_abi=True,owner_index=4,owner_type='Child')
