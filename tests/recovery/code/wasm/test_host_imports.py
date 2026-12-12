import json
import os
from pathlib import Path
import struct
import subprocess
from types import SimpleNamespace

import pytest

from grea.host.provider_tools import acorn_file, node_executable
from grea.kernel.io import sha
from grea.recovery.code.wasm import host_imports
from grea.recovery.code.wasm.wasm_code_sources import _scan_wasm
from recovery.test_wasm_code_sources import fixture_metadata, section

# The host, source object name, timing, payload and callback handles all come from this fixture.
SOURCE = '''
define("sdk.js", function(require,module,exports){
    var delegate;
    var api = {
        flag: function(){return Runtime.enabled},
        register: function(id){delegate=id},
        run: function(text){
            if(text==="missing"){ Module.SendMessage("Absent","Ready","x"); return; }
            var timer=setTimeout(function(){
                Module.SendMessage("Receiver","Ready",text);
                dynCall_vi(delegate,text.length);
            },1);
            if(text==="cancel")clearTimeout(timer);
        }
    };
    Runtime.API=api;
});
define("engine.js", function(require,module,exports){
    function engine(){
        function flag(){return Shell.API.flag()}
        function register(id){Shell.API.register(id)}
        function start(p){Shell.API.run(UTF8ToString(p))}
        var entries={f:flag,d:register,s:start};
        function boot(){var imports={host:entries}; Module.instantiateWasm(imports, null)}
        function send(obj,method,txt){Module.ccall("SendMessageString",null,["string","string","string"],[obj,method,txt])}
        Module.SendMessage=send;
        boot();
    }
    engine();
});
'''
LINK = dict(sdkModule='sdk.js', frameworkModule='engine.js', sdkNamespace='Runtime.API', sdkReceiver='Shell.API',
            importTable='entries', frameworkHelpers=[], targetBindings=['Module','Shell','Runtime','setTimeout',
                                                                        'clearTimeout','dynCall_vi','UTF8ToString'])
TARGET = dict(platform='macos-mono', globalAliases=['Runtime','Shell'], properties={}, indirectCalls=['vi'])


def test_two_string_import_checks_argument_lifetime_and_result():
    helpers = dict(stringToUtf8=10,utf8ToString=11,freeUtf8=12)
    imported = dict(functionIndex=7,signature=dict(params=[127,127],results=[127]))
    ops = [(32,0),(16,10),(33,0),(32,1),(16,10),(33,1),(32,0),(32,1),(16,7),(33,2),
           (32,2),(16,11),(33,3),(32,2),(16,12),(32,0),(16,12),(32,1),(16,12),(32,3),(15,),(11,)]
    sig = 'private static extern string Call(string , System.String name) { }'
    assert host_imports.shape(ops,imported,helpers,sig,set())==('StringPair',['greaArg0','name'])
    for changed in (ops[:7]+[(32,0)]+ops[8:],ops[:13]+ops[15:],ops[:-3]+[(32,2),(15,),(11,)]):
        with pytest.raises(ValueError):
            host_imports.shape(changed,imported,helpers,sig,set())


def test_import_contract_binds_original_table_without_a_target(tmp_path):
    spec = dict(frameworkModule='engine.js',importTable='entries')
    build,_ = extern_fixture(tmp_path,bytes.fromhex('0010004100470f0b'),b'bool',SOURCE,spec,dict(platform='source-import-contract'))
    result = host_imports.prepare(build('bound'))
    assert result['status']=='bound_source_import' and result['targetImplemented'] is False
    report = json.loads(Path(result['report']).read_bytes())
    wrapper=(tmp_path/'bound'/report['wrappers']['path']).read_bytes()
    assert b'function flag(){return Shell.API.flag()}' in wrapper and sha(wrapper)==report['wrappers']['sha256']
    assert not (tmp_path/'bound/host-reviews.json').exists()


def test_source_contract_checks_nullable_byte_payload_and_preserves_argument_order():
    from grea.recovery.code.wasm.host_optional_calls import wrapper

    abi = dict(params=[127]*4, results=[])
    native = dict(params=[127]*5, results=[])
    imp = dict(functionIndex=7, signature=abi)
    signature = 'public static extern void Submit(int id, byte[] buffer, int start, int end) { }'
    ops = [(0x20,0), (0x20,1), (0x41,16), (0x6a,), (0x41,0), (0x20,1), (0x1b,),
           (0x20,2), (0x20,3), (0x10,7), (0x0b,)]
    contract = wrapper(ops, (), native, imp, {}, signature, buffer_contract=True)
    assert contract['arrayMarshalling'] == [dict(parameter=1, payloadOffset=16, nullPointer=0, elementBytes=1)]
    assert contract['parameters'] == [dict(type=t,name=n) for t,n in
                                      [('int','id'),('byte[]','buffer'),('int','start'),('int','end')]]
    with pytest.raises(ValueError, match='parameter'):
        wrapper(ops, (), native, imp, {}, signature)
    for amended in (
        ops[:2]+[(0x41,12)]+ops[3:],
        ops[:5]+[(0x20,0)]+ops[6:],
        ops[:7]+[(0x20,3),(0x20,2)]+ops[9:],
        ops[:1]+[(0x20,1)]+ops[7:],
    ):
        with pytest.raises(ValueError, match='wrapper instruction'):
            wrapper(amended, (), native, imp, {}, signature, buffer_contract=True)


def pin(path, data):
    path.write_bytes(data)
    return dict(path=str(path), sha256=sha(data))


def project(tmp_path, text=SOURCE):
    script = tmp_path/'source.js'
    script.write_text(text, encoding='utf-8', newline='\n')
    req = tmp_path/'link.json'
    req.write_text(json.dumps(dict(LINK, imports=[dict(module='host',name=n) for n in 'fds'])))
    ret = subprocess.run([node_executable(), str(host_imports.HERE/'host_imports.cjs'), str(script), str(req),
                          str(tmp_path/'projected.js'), str(tmp_path/'map.json')], capture_output=True, text=True,
                         env=dict(os.environ,GREA_ACORN_FILE=acorn_file()))
    return ret


def test_callback_timing_failure_and_original_loader_agree(tmp_path):
    ret = project(tmp_path)
    assert ret.returncode == 0, ret.stderr
    (tmp_path/'target.js').write_text(host_imports.target_source(TARGET))
    runner = tmp_path/'compare.cjs'
    runner.write_text("""
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const read=n=>fs.readFileSync(__dirname+'/'+n,'utf8');
function exercise(full) {
    const messages=[],calls=[],world=vm.createContext({}),root=vm.runInContext('globalThis',world);
    vm.runInContext(read('target.js'),world);
    let time=100;root.Date.now=()=>time;root.__greaFrame=3;
    root.__greaDeliver=(kind,obj,method,value)=>{if(obj==='Absent')throw Error('Missing object');messages.push([kind,obj,method,value]);};
    root.__greaInvoke=(id,...args)=>calls.push([id,...args]);
    root.Module.instantiateWasm=m=>{root.__greaImports=Object.fromEntries(Object.entries(m.host).map(([k,v])=>['host.'+k,v]));};
    if(full){root.define=(n,f)=>f(null,{},{});vm.runInContext(read('source.js'),world);}
    else root.__greaImports=vm.runInContext(read('projected.js'),world);
    const I=root.__greaImports;
    assert.equal(I['host.f']()|0,0);root.enabled=true;assert.equal(I['host.f']()|0,1);
    I['host.d'](41);
    root.__greaWithText('host.s','cancel');
    root.__greaWithText('host.s','hello');
    assert.deepEqual(messages,[]);
    root.__greaTick();assert.deepEqual(calls,[]);
    time++;root.__greaTick();assert.deepEqual(calls,[]);root.__greaFrame++;root.__greaTick();root.__greaTick();
    assert.deepEqual(messages,[['SendMessageString','Receiver','Ready','hello']]);assert.deepEqual(calls,[[41,5]]);
    assert.throws(()=>root.__greaWithText('host.s','missing'),/Missing object/);
    I['host.d'](42);root.__greaWithText('host.s','again');time++;root.__greaFrame++;root.__greaTick();
    assert.deepEqual(calls,[[41,5],[42,5]]);
    assert.throws(()=>root.UTF8ToString(1),/released/);
    return [calls,messages];
}
assert.deepEqual(exercise(true),exercise(false));
""")
    subprocess.run([node_executable(),str(runner)],check=True)
    mapping = json.loads((tmp_path/'map.json').read_bytes())
    for row in mapping['imports']:
        for source in [row['wrapperSource'],row['sdkMembers'][0]['source']]:
            raw = SOURCE.encode()[source['start']:source['end']]
            assert sha(raw) == source['sha256']


@pytest.mark.parametrize(('replace','reason'), [
    (('Module.instantiateWasm(imports','Module.instantiateWasm(other'), 'Unbound WASM instantiation'),
    (('return Runtime.enabled','return orphan.enabled'), 'Unbound lexical dependency'),
    (('Runtime.API=api;', 'delegate=seed(); Runtime.API=api;'), 'additional initialization'),
    (('register: function(id)', 'flag: function(){},register: function(id)'), 'Exported SDK method'),
])
def test_unproved_links_fail(tmp_path, replace, reason):
    result = project(tmp_path, SOURCE.replace(*replace))
    assert result.returncode and reason in result.stderr
    assert not (tmp_path/'projected.js').exists()


def extern_fixture(tmp_path, body, result_type, script, linkage, target):
    # Metadata, table entry, import types, IL2CPP wrapper and raw instructions are independent of the fragment receipt.
    md = bytearray(fixture_metadata().replace(b'op_Addition', b'IsAvailable'))
    at, _ = struct.unpack_from('<II', md, 8 + 5 * 8)
    struct.pack_into('<HHHH', md, at+24, 0x2016, 0x80, 65535, 0)
    module = (b'\0asm\x01\0\0\0' + section(1,bytes.fromhex('026000017f60017f017f')) +
              section(2,b'\x01\x04host\x01f\x00\x00') + section(3,b'\x01\x01') +
              section(4,bytes.fromhex('01700004')) + section(9,bytes.fromhex('010041030b0101')) +
              section(10,bytes([1,len(body)]) + body))
    imports = {}
    b = _scan_wasm(module,function_imports=imports)[0][0]
    segment = pin(tmp_path/'module.wasm',module)
    source = dict(metadata=pin(tmp_path/'metadata',md),segments=[segment],
                  dump=pin(tmp_path/'dump.cs',b'// Namespace: SampleCore\npublic class FP // TypeDefIndex: 0\n{\n// RVA: 0x3\npublic static extern '+result_type+b' IsAvailable() { }\n}\n'))
    for p in [source['metadata'],source['dump'],segment]:
        p['path'] = Path(p['path']).name
    source_request = pin(tmp_path/'source.json', json.dumps(source).encode())
    reports = tmp_path/'receipts'
    reports.mkdir()
    external = dict(wrapperFunctionIndex=1,slot=3,directImports=[dict(imports[0],instruction=0)])
    row = dict(metadataMethodIndex=0,type='SampleCore.FP',externalCalls=external,
               sourceBody=dict(sha256=b['sha256'],segmentSha256=segment['sha256'],bytes=len(body)))
    def request(name):
        fragments=pin(reports/'fragments.json',json.dumps(dict(source=source,blockedMethods=[row])).encode())
        req = dict(schemaVersion=1,script=pin(tmp_path/'game.js',script.encode()),methods=[0],
                   fragments=fragments,sourceRequest=source_request,marshalHelpers=[],linkage=linkage,target=target)
        f=pin(tmp_path/'host.json',json.dumps(req).encode())
        return SimpleNamespace(manifest=f['path'],expected_manifest=f['sha256'],output=str(tmp_path/name))
    return request, external


def test_reviewed_fragment_rechecks_source_scope_and_call_instruction(tmp_path):
    request, external = extern_fixture(tmp_path, bytes.fromhex('0010004100470f0b'), b'bool', SOURCE, LINK, TARGET)
    result = host_imports.prepare(request('first'))
    review = json.loads(Path(result['report']).read_bytes())
    assert result['imports'] == result['methods'] == 1
    assert (tmp_path/'first/0.cs.txt').read_text().endswith('.Flag("host.f");')
    for item in review['reviewedMethods'][0]['evidence']:
        assert sha((tmp_path/'first'/item['path']).read_bytes()) == item['sha256']
    external['directImports'][0]['instruction']=1
    with pytest.raises(ValueError,match='instruction differs'):
        host_imports.prepare(request('bad'))
    assert not (tmp_path/'bad').exists()
    external['directImports'][0]['instruction']=0
    external['directImports'][0]['name']='s'
    with pytest.raises(ValueError,match='Import evidence differs'):
        host_imports.prepare(request('wrong'))


def test_extra_wasm_calls_and_unbound_helper_are_rejected():
    helper=dict(stringToUtf8=17, freeUtf8=19)
    ops=[(0x20,0),(0x10,17),(0x21,0),(0x20,0),(0x10,4),(0x20,0),(0x10,19),(11,)]
    imp=dict(functionIndex=4,signature=dict(params=[127],results=[]))
    signature='private static extern void Send(string ) { }'
    assert host_imports.shape(ops,imp,helper,signature,set()) == ('Text','greaArg0')
    for code, roles in [(ops,{}),(ops[:-1]+[(0x10,20),(11,)],helper)]:
        with pytest.raises(ValueError,match='instruction sequence'):
            host_imports.shape(code,imp,roles,signature,set())

def test_portable_callback_slots_preserve_storage_and_refuse_other_effects(tmp_path):
    def project_slots(setter, store='var state={left:null,right:0};'):
        source = SOURCE.replace('function flag(){return Shell.API.flag()}', store+' function flag(i){state.right=i}')
        source = source.replace('function register(id){Shell.API.register(id)}', 'function register(id){'+setter+'}')
        req = dict(frameworkModule='engine.js', importTable='entries', projection='callback-slots',
                   imports=[dict(module='host', name=n) for n in ('d','f')])
        (tmp_path/'input.js').write_text(source)
        (tmp_path/'link.json').write_text(json.dumps(req))
        return subprocess.run([node_executable(),str(host_imports.HERE/'host_imports.cjs'),
                               *map(str,(tmp_path/n for n in ('input.js','link.json','slots.js','map.json')))],
                              env=dict(os.environ,GREA_ACORN_FILE=acorn_file()),capture_output=True,text=True)
    assert project_slots('state.left=id').returncode==0
    mapping=json.loads((tmp_path/'map.json').read_bytes())
    assert [r['storage']['property'] for r in mapping['imports']]==['left','right']
    program=(tmp_path/'slots.js').read_text()
    subprocess.run([node_executable(),'-e','const api='+program+
                    '; const a=require("assert/strict"), s=api.storage.state, f=api.imports;'
                    'a.equal(s.left,null);a.equal(s.right,0);f["host.d"](7);f["host.f"](5);'
                    'f["host.d"](11);a.equal(s.left,11);a.equal(s.right,5);f["host.f"](0);a.equal(s.right,0);'],check=True)
    for setter,storage in [('state.left=id;start(id)','var state={left:null,right:0};'),
                           ('state[id]=id','var state={left:null,right:0};'),
                           ('state.left=id','var state={get left(){return null},right:0};'),
                           ('state.left=id','var state={left:null,right:0};function reset(){state={};}'),
                           ('state.left=id','var state={left:null,right:0};function decorate(){Object.defineProperty(state,"left",{});}'),
                           ('state.left=id','var state={left:null,left:null,right:0};')]:
        assert project_slots(setter,storage).returncode!=0
