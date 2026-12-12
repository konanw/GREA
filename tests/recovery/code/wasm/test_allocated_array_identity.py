"""Local array element identities come from TypeInfo, independent of batch order."""
import hashlib,json,struct
from pathlib import Path
import pytest
from grea.recovery.code.wasm.method_fragments import prepare
from recovery.code.wasm.test_state_fragments import fixture
from recovery.test_wasm_code_sources import section, uleb


def test_reference_vector_covariance_preserves_the_array_and_its_store_checks(tmp_path):
    from grea.recovery.code.wasm.wasm_state_ir import lower
    from recovery.code.wasm.test_erased_receiver import run_managed
    result = dict(type='object[]', storage='reference', identity='array:object[]')
    def convert(name, storage, identity):
        element = dict(type=name, storage=storage, identity=identity)
        vector = dict(type=name+'[]', storage='reference', identity='array:'+name+'[]', name='values')
        return lower(bytes.fromhex('0020000b'), {}, [vector], result, static=True, object_abi=True,
                     array_element=lambda requested: element if requested==vector['type'] else None)
    source = convert('string', 'reference', 'string')['source']
    run_managed(tmp_path, '''class Test {
        static object[] Convert(string[] values) { BODY }
        public static int Main() {
            var input = new string[] { "value" };
            var output = Convert(input);
            if (!object.ReferenceEquals(input, output)) return 1;
            try { output[0] = new object(); return 2; }
            catch (System.ArrayTypeMismatchException) { return input[0]=="value" ? 0 : 3; }
        }
    }'''.replace('BODY',source))
    for name, storage, identity in [('int','int','int'), ('T','reference','class-var:1:0')]:
        with pytest.raises(ValueError):
            convert(name,storage,identity)


def test_array_instance_call_requires_proven_core_base():
    from grea.recovery.code.wasm.wasm_state_ir import lower
    word = dict(storage='int',identity='int',type='int')
    vector = dict(storage='reference',identity='array:byte[]',type='byte[]',name='values')
    def render(owner, proven):
        method = dict(metadataMethodIndex=17,name='GetLength',owner=owner,static=False,
                      parameters=[word],result=word,evidence={},receiverTypeIndex=3,receiverIdentity='18:3')
        return lower(bytes.fromhex('0020004100410010000b'),{},[vector],word,static=True,object_abi=True,
                     calls={('direct',0,0):method}, reference_assignable=lambda actual,target:
                     proven and actual['type']=='byte[]' and target['typeDefinitionIndex']==3)
    assert 'System.Array' in render('System.Array',True)['source']
    for owner, proven in [('System.Array',False), ('Other.Array',True)]:
        with pytest.raises(ValueError):
            render(owner,proven)


@pytest.mark.parametrize('selection',[[2],[0,2],[2,0]])
@pytest.mark.parametrize('wrong_element',[False,True])
def test_array_typeinfo_binds_elements_without_a_field_or_parameter(tmp_path,selection,wrong_element):
    spec,args=fixture(tmp_path)
    from grea.recovery.code.wasm.wasm_code_sources import _u32
    p=tmp_path/'module';raw=p.read_bytes();memory=bytearray(raw[-512:])
    struct.pack_into('<I',memory,32+24,5);struct.pack_into('<I',memory,144,288)
    struct.pack_into('<II',memory,288,280 if wrong_element else 256,29<<16|6)
    struct.pack_into('<I',memory,480,0x20000009)
    bodies=[bytes.fromhex(v)for v in ['0020002802080b','00200020013602080b','01017f41e00328020041021003210220022000360210200020023602080b','0020000b']]
    result=bytearray(raw[:8]);cursor=8
    while cursor<len(raw):
        kind=raw[cursor];size,at=_u32(raw,cursor+1,len(raw));end=at+size;payload=raw[at:end]
        if kind==1:payload=b'\4'+payload[1:]+bytes.fromhex('60027f7f017f')
        if kind==3:payload=bytes([4,0,1,2,3])
        if kind==10:payload=b'\4'+b''.join(uleb(len(b))+b for b in bodies)
        if kind==11:payload=b'\1\0\x41\0\x0b'+uleb(len(memory))+memory
        result.extend(section(kind,payload));cursor=end
    p.write_bytes(result);spec['segments'][0]['sha256']=hashlib.sha256(result).hexdigest();segment=spec['segments'][0]['sha256']
    review=tmp_path/'array-review';review.write_text('Synthetic array helper; pinned ABI and bytes, no original game execution.')
    spec['allocatorBindings']=[dict(kind='array',moduleSha256=segment,dispatch=dict(kind='direct',index=3,typeIndex=0),sourceHelper=dict(segmentSha256=segment,functionIndex=3,sha256=hashlib.sha256(bodies[3]).hexdigest()),reviewedEvidence=dict(path=str(review),sha256=hashlib.sha256(review.read_bytes()).hexdigest()))]
    spec['methods']=selection;report=json.loads(Path(prepare(args())['report']).read_text());method=next((m for m in report['methods']if m['metadataMethodIndex']==2),None)
    if wrong_element:assert method is None
    else:
        assert method and not report['blockedMethods']
        assert 'new Example.Node['in method['source']and '[0] = this;'in method['source']
        assert any(o['kind']=='array-allocation'and o['type']=='Example.Node[]'for o in method['stateIR']['operations'])


@pytest.mark.parametrize('kind,spelling', [(29, 'byte[]'), (20, 'byte[,]')])
@pytest.mark.parametrize('assembly,expected', [('mscorlib.dll', True), ('Other.dll', False)])
def test_array_upcast_needs_original_core_base(tmp_path, kind, spelling, assembly, expected):
    spec, args = fixture(tmp_path, parameter_type=3, kind3=kind)
    metadata = tmp_path / 'metadata'
    raw = bytearray(metadata.read_bytes())
    names, size = struct.unpack_from('<II', raw, 8+2*8)
    name = raw.index(b'Object\0', names, names+size)
    raw[name:name+7] = b'Array\0\0'
    types = struct.unpack_from('<I', raw, 8+19*8)[0]
    struct.pack_into('<i', raw, types+16, -1)
    metadata.write_bytes(raw)
    spec['metadata']['sha256'] = hashlib.sha256(raw).hexdigest()

    module = tmp_path / 'module'
    wasm = bytearray(module.read_bytes())
    memory = len(wasm)-512
    struct.pack_into('<II', wasm, memory+264, 1, 18<<16 | 6)  # field declared as System.Array
    struct.pack_into('<II', wasm, memory+280, 288 if kind==29 else 304, kind<<16 | 6)
    struct.pack_into('<II', wasm, memory+288, 0, 5<<16)       # byte element
    struct.pack_into('<IIII', wasm, memory+304, 288, 2, 0, 0)
    module.write_bytes(wasm)
    spec['segments'][0]['sha256'] = hashlib.sha256(wasm).hexdigest()
    dump = tmp_path / 'dump'
    text = dump.read_text().replace('class Object', 'class Array').replace('object', 'System.Array')
    dump.write_text(f'// Image 0: App.dll - 0\n// Image 1: {assembly} - 1\n'
                    + text.replace('set_Value(System.Array value)', f'set_Value({spelling} value)'), newline="\n")
    spec['dump']['sha256'] = hashlib.sha256(dump.read_bytes()).hexdigest()
    spec['methods'] = [1]
    report = json.loads(Path(prepare(args())['report']).read_bytes())
    if expected:
        method, = report['methods']
        assert 'this.@backing = @value;' in method['source']
        assert any(op.get('fromType')==spelling and op.get('toType')=='System.Array'
                   for op in method['stateIR']['operations'])
    else:
        assert not report['methods'] and len(report['blockedMethods']) == 1
