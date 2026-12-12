import json
from pathlib import Path
import struct
import subprocess
from types import SimpleNamespace

import pytest

from grea.host.provider_tools import node_executable
from grea.recovery.code.wasm import host_imports
from grea.recovery.code.wasm.source_signatures import return_spelling
from grea.recovery.code.wasm.wasm_code_sources import _scan_wasm
from recovery.code.wasm.test_erased_receiver import run_managed
from recovery.code.wasm.test_host_imports import pin
from recovery.test_wasm_code_sources import fixture_metadata, section

EFFECT = 'World.Driver.store(a,b),World.Driver.commit()'
SOURCE = '''define("engine",function(require,module,exports){function engine(){
    function UTF8ToString(p,n){return p?UTF8ArrayToString(HEAPU8,p,n):""}
    var codec={read:function(p){return UTF8ToString(p)}};
    function bridge(x,y){var a=codec.read(x),b=codec.read(y);EFFECT}
    var entries={f:bridge};function run(){var imports={host:entries};Module.instantiateWasm(imports,null)}run()
}engine()});'''.replace('EFFECT',EFFECT)
BODY = bytes.fromhex('00 2000 1002 2100 2001 1002 2101 2000 2001 1000 2000 1003 2001 1003 0b')


def fixture(tmp, script=SOURCE, body=BODY, external=False):
    md=bytearray(fixture_metadata().replace(b'op_Addition',b'PublishPair'))
    at,=struct.unpack_from('<I',md,8+5*8)
    struct.pack_into('<HHHH',md,at+24,0x2016,0x80,65535,2)
    bodies=[body,bytes.fromhex('0020000b'),bytes.fromhex('000b')]
    wasm=(b'\0asm\x01\0\0\0'+section(1,bytes.fromhex('04 60027f7f00 60037f7f7f00 60017f017f 60017f00'))+
          section(2,b'\x01\x04host\x01f\x00\x00')+section(3,bytes.fromhex('03010203'))+
          section(4,bytes.fromhex('01700004'))+section(9,bytes.fromhex('010041030b0101'))+
          section(10,b'\x03'+b''.join(bytes([len(b)])+b for b in bodies)))
    imports={}
    native=_scan_wasm(wasm,function_imports=imports)[0]
    segment=pin(tmp/'module.wasm',wasm)
    signature='public static extern void PublishPair(string key, string value) { }'
    assert return_spelling(signature,'PublishPair')=='void'
    source=dict(metadata=pin(tmp/'metadata',md),segments=[segment],dump=pin(tmp/'dump.cs',(
        '// Namespace: SampleCore\npublic class FP // TypeDefIndex: 0\n{\n// RVA: 0x3\n'+signature+'\n}\n').encode()))
    row=dict(metadataMethodIndex=0,type='SampleCore.FP',externalCalls=dict(slot=3,wrapperFunctionIndex=1,
             directImports=[dict(imports[0],instruction=8)]),sourceBody=dict(sha256=native[0]['sha256'],
             segmentSha256=segment['sha256'],bytes=len(body)))
    helpers=[dict(role=role,sha256=b['sha256'],functionIndex=b['functionIndex'],segmentSha256=segment['sha256'])
             for role,b in zip(('stringToUtf8','freeUtf8'),native[1:])]
    link=dict(frameworkModule='engine',importTable='entries')
    if not external:
        link.update(receiver='World.Driver',stringDecoder='codec.read')
    req=dict(schemaVersion=1,script=pin(tmp/'game.js',script.encode()),methods=[0],marshalHelpers=helpers,linkage=link,
             target=dict(platform='source-import-contract' if external else 'unity-required-host-calls'),
             fragments=pin(tmp/'fragments.json',json.dumps(dict(source=source,blockedMethods=[row])).encode()))
    manifest=pin(tmp/'host.json',json.dumps(req).encode())
    return SimpleNamespace(manifest=manifest['path'],expected_manifest=manifest['sha256'],output=str(tmp/'out'))


def test_required_callbacks_observe_order_receiver_replacement_and_exceptions(tmp_path):
    out=Path(host_imports.prepare(fixture(tmp_path))['report']).parent
    reviews=json.loads((out/'host-reviews.json').read_bytes())
    source=out/reviews['supportSources'][0]['path']
    cls='Grea.Recovery.'+source.stem
    run_managed(tmp_path,source.read_text()+r'''
class Program {
    static int Main() {
        try { Host.Call0("x","y"); return 1; } catch(System.NullReferenceException){}
        string observed=null;
        Host.Current=new Host.Callbacks();
        Host.Current.On_store=(a,b)=>{
            if(a!="猫🌟" || b!="")throw new System.Exception();
            Host.Current=new Host.Callbacks{On_commit=()=>observed="committed"};
        };
        Host.Call0("猫🌟\0tail",null);
        if(observed!="committed")return 2;
        bool later=false;
        Host.Current.On_store=(a,b)=>throw new System.ArgumentException();
        Host.Current.On_commit=()=>later=true;
        try { Host.Call0("x","y");return 3; }catch(System.ArgumentException){}
        return later?4:0;
    }
}'''.replace('Host.',cls+'.'))
    driver=r'''
const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const root=vm.createContext({}),run=s=>vm.runInContext(s,root);
run('var World={}, HEAPU8={}, trace=[], UTF8ArrayToString=(h,p)=>{trace.push(p);return "猫🌟"}, UTF8ToString=p=>p?UTF8ArrayToString(HEAPU8,p):"", Module={instantiateWasm:i=>{globalThis.orig=i.host.f}}, define=(i,f)=>f(null,{},{})');
run(fs.readFileSync(process.argv[1],'utf8'));
const projected=run(fs.readFileSync(process.argv[2],'utf8'))['host.f'];
run('var LibraryManager={library:{}},mergeInto=Object.assign');run(fs.readFileSync(process.argv[3],'utf8'));
for(const f of [root.orig,projected,Object.values(root.LibraryManager.library)[0]]) {
    root.trace.length=0;
    root.World.Driver=null;assert.throws(()=>f(1,2));assert.deepEqual(Array.from(root.trace.splice(0)),[1,2]);
    let result=[];const second={commit(){assert.equal(this,second);result.push('commit')}};
    root.World.Driver={store(a,b){assert.deepEqual([a,b],['猫🌟','']);result.push('store');root.World={Driver:second}}};
    f(3,0);assert.deepEqual(result,['store','commit']);
    root.World.Driver={store(){throw Error('first')},commit(){result.push('late')}};
    assert.throws(()=>f(1,2),/first/);assert.equal(result.length,2);
    root.World.Driver={store(){result.push('last')}};assert.throws(()=>f(1,2));assert.equal(result.pop(),'last');
}'''
    subprocess.run([node_executable(),'-e',driver,tmp_path/'game.js',out/'host.js',out/reviews['targetAssets'][0]['path']],check=True)


@pytest.mark.parametrize('script',[SOURCE.replace(EFFECT,'if(World.Driver){'+EFFECT+'}'),
    SOURCE.replace('store(a,b)','store(a,y)'), SOURCE.replace('b=codec.read(y)','b=codec.read(x)'),
    SOURCE.replace('Driver.commit()','Other.commit()'), SOURCE.replace('store(a,b)','constructor(a,b)'),
    SOURCE.replace('Driver.commit()','Driver[method]()')])
def test_unproved_call_sequences_do_not_produce_reviews(tmp_path,script):
    with pytest.raises(ValueError,match='Cannot bind source JavaScript'):
        host_imports.prepare(fixture(tmp_path,script))
    assert not (tmp_path/'out').exists()


def test_required_wrapper_checks_both_pointer_releases(tmp_path):
    # Releasing the first pointer twice leaves the actual second allocation live.
    with pytest.raises(ValueError,match='lifetime differs'):
        host_imports.prepare(fixture(tmp_path,body=BODY[:-5]+bytes.fromhex('200010030b')))


def test_raw_contract_has_no_target_implementation(tmp_path):
    assert host_imports.prepare(fixture(tmp_path,external=True))['targetImplemented'] is False
