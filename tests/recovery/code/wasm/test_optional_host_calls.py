import json
from pathlib import Path
import subprocess

import pytest

from grea.host.provider_tools import node_executable
from grea.recovery.code.wasm import host_imports
from grea.recovery.code.wasm.host_optional_calls import wrapper
from recovery.code.wasm.test_erased_receiver import run_managed
from recovery.code.wasm.test_host_imports import extern_fixture


SOURCE = '''define("engine",function(require,module,exports){function engine(){
    function bridge(){var r=World.Driver;r&&r.tick&&r.tick()}
    var entries={f:bridge};function run(){var imports={host:entries};Module.instantiateWasm(imports,null)}run()
}engine()});'''
LINK = dict(frameworkModule='engine',importTable='entries',receiver='World.Driver')
TARGET = dict(platform='unity-optional-host-calls')


def test_source_guard_and_receiver_survive_both_target_projections(tmp_path):
    build,_=extern_fixture(tmp_path,bytes.fromhex('0010000f0b'),b'int',SOURCE,LINK,TARGET)
    out=Path(host_imports.prepare(build('result'))['report']).parent
    report=json.loads((out/'host-reviews.json').read_bytes())
    support=out/report['supportSources'][0]['path']
    cls='Grea.Recovery.'+support.stem
    run_managed(tmp_path,support.read_text()+'''
class Program {
    static int Main() {
        if (Host.Call0()!=0) return 1;
        Host.Current=new Host.Callbacks();
        if (Host.Call0()!=0) return 2;
        int calls=0;
        Host.Current.On_tick=()=>calls++;
        if (Host.Call0()!=0 || calls!=1) return 3;
        Host.Current.On_tick=()=>throw new System.ArgumentException();
        try { Host.Call0(); return 4; } catch(System.ArgumentException) {return 0;}
    }
}'''.replace('Host.',cls+'.'))
    driver='''
const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const env=vm.createContext({}),run=v=>vm.runInContext(v,env);
run('var World={}, original, Module={instantiateWasm:i=>{original=i.host.f}}, define=(i,f)=>f(null,{},{})');
run(fs.readFileSync(process.argv[1],'utf8'));
const project=run(fs.readFileSync(process.argv[2],'utf8'))['host.f'];
run('var LibraryManager={library:{}},mergeInto=Object.assign');run(fs.readFileSync(process.argv[3],'utf8'));
const target=Object.values(env.LibraryManager.library)[0];
for(const f of [env.original,project,target]){
    env.World.Driver=null;assert.equal(f()|0,0);env.World.Driver={};assert.equal(f()|0,0);
    const receiver={calls:0,tick(){assert.equal(this,receiver);this.calls++;return 93;}};
    env.World.Driver=receiver;assert.equal(f()|0,0);assert.equal(receiver.calls,1);
    receiver.tick=()=>{throw Error('callback')};assert.throws(f,/callback/);
}
'''
    subprocess.run([node_executable(),'-e',driver,tmp_path/'game.js',out/'host.js',
                    out/report['targetAssets'][0]['path']],check=True)


@pytest.mark.parametrize('replacement',['r&&r.other&&r.tick()', 'r&&r.tick&&r.tick(3)',
                                       'r&&r.tick&&r.tick();changed()', 'return r&&r.tick&&r.tick()'])
def test_changed_dispatch_is_not_an_optional_source_binding(tmp_path,replacement):
    build,_=extern_fixture(tmp_path,bytes.fromhex('0010000f0b'),b'int',SOURCE.replace('r&&r.tick&&r.tick()',replacement),LINK,TARGET)
    with pytest.raises(ValueError,match='Cannot bind source JavaScript'):
        host_imports.prepare(build('reject'))


def test_string_wrapper_tracks_local_reuse_position_and_release():
    abi=dict(params=[127,127],results=[])
    native=dict(abi,params=[127,127,127])
    imp=dict(signature=abi,functionIndex=8)
    helpers=dict(stringToUtf8=4,freeUtf8=5)
    ops=[(32,0),(33,2),(32,1),(16,4),(33,0),(32,2),(32,0),(16,8),(32,0),(16,5),(11,)]
    source='private static extern void Notify(int kind, string message) { }'
    checked=lambda rows:wrapper(rows,(),native,imp,helpers,source)
    assert checked(ops)==dict(result='void',parameters=[dict(type='int',name='kind'),dict(type='string',name='message')])
    for altered in (ops[:5]+[ops[6],ops[5]]+ops[7:],ops[:-3]+[(11,)],
                    ops[:-3]+[(32,2),(16,5),(11,)],[(32,2),(26,)]+ops,
                    ops[:7]+[(16,7)]+ops[8:]):
        with pytest.raises(ValueError):
            checked(altered)


VALUE_SOURCE = SOURCE.replace('r&&r.tick&&r.tick()', 'return!!r&&r.ready')
FLAG_BODY = bytes.fromhex('0010004100470f0b')


def test_a_value_read_on_the_optional_receiver_is_false_without_it_on_both_targets(tmp_path):
    build,_=extern_fixture(tmp_path,FLAG_BODY,b'bool',VALUE_SOURCE,LINK,TARGET)
    out=Path(host_imports.prepare(build('value'))['report']).parent
    report=json.loads((out/'host-reviews.json').read_bytes())
    assert (out/'0.cs.txt').read_text().startswith('return global::Grea.Recovery.SourceHostCalls')
    linkage=json.loads((out/'host-linkage.json').read_bytes())
    assert linkage['imports'][0]['optionalValue']=='ready' and linkage['methods'][0]['parameter']==dict(parameters=[],result='bool')
    support=out/report['supportSources'][0]['path']
    cls='Grea.Recovery.'+support.stem
    run_managed(tmp_path,support.read_text()+'''
class Program {
    static int Main() {
        if (Host.Call0()) return 1;
        Host.Current=new Host.Callbacks();
        if (Host.Call0()) return 2;
        bool ready=false;
        Host.Current.Read_ready=()=>ready;
        if (Host.Call0()) return 3;
        ready=true;
        if (!Host.Call0()) return 4;
        Host.Current.Read_ready=()=>throw new System.ArgumentException();
        try { Host.Call0(); return 5; } catch(System.ArgumentException) {return 0;}
    }
}'''.replace('Host.',cls+'.'))
    driver='''
const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const env=vm.createContext({}),run=v=>vm.runInContext(v,env);
run('var World={}, original, Module={instantiateWasm:i=>{original=i.host.f}}, define=(i,f)=>f(null,{},{})');
run(fs.readFileSync(process.argv[1],'utf8'));
const project=run(fs.readFileSync(process.argv[2],'utf8'))['host.f'];
run('var LibraryManager={library:{}},mergeInto=Object.assign');run(fs.readFileSync(process.argv[3],'utf8'));
const target=Object.values(env.LibraryManager.library)[0];
for(const f of [env.original,project,target]){
    for(const [driver,expected] of [[null,0],[undefined,0],[{},0],[{ready:false},0],[{ready:true},1],[{ready:1},1],[{ready:'yes'},0]]){
        env.World.Driver=driver;assert.equal(f()|0,expected);
    }
    env.World.Driver={get ready(){throw Error('getter')}};assert.throws(f,/getter/);
}
run('World=undefined;var Driver={ready:true}');assert.equal(project(),1);assert.equal(target(),1);
'''
    subprocess.run([node_executable(),'-e',driver,tmp_path/'game.js',out/'host.js',
                    out/report['targetAssets'][0]['path']],check=True)


@pytest.mark.parametrize('replacement',['return r&&r.ready', 'return!!r&&r.ready()', 'return!!r&&r.other&&r.ready',
                                       'return!!r&&World.ready', 'return!r&&r.ready', 'return!!r&&r.ready;changed()',
                                       'return!!r||r.ready', 'return!!r&&r[ready]'])
def test_a_changed_value_read_is_not_bound(tmp_path,replacement):
    build,_=extern_fixture(tmp_path,FLAG_BODY,b'bool',SOURCE.replace('r&&r.tick&&r.tick()',replacement),LINK,TARGET)
    with pytest.raises(ValueError,match='Cannot bind source JavaScript'):
        host_imports.prepare(build('reject'))


def test_a_value_wrapper_is_the_exact_flag_conversion_and_only_for_optional_receivers(tmp_path):
    abi=dict(params=[],results=[127])
    imp=dict(signature=abi,functionIndex=3)
    ops=[(16,3),(65,0),(71,),(15,),(11,)]
    source='public static extern bool IsAvailable() { }'
    assert wrapper(ops,(),abi,imp,{},source,values=True)==dict(parameters=[],result='bool')
    assert wrapper(ops,(),dict(abi,params=[127]),imp,{},source,values=True)==dict(parameters=[],result='bool')
    for changed in (dict(ops=[(16,3),(15,),(11,)]),dict(ops=[(16,4),(65,0),(71,),(15,),(11,)]),dict(local_types=(127,)),
                    dict(native=dict(params=[127,127],results=[127])),dict(values=False),
                    dict(declaration='public static extern bool IsAvailable(int kind) { }')):
        arguments=dict(ops=ops,local_types=(),native=abi,imported=imp,helpers={},declaration=source,values=True)
        arguments.update(changed)
        with pytest.raises(ValueError):
            wrapper(**arguments)
    # A required receiver has no absent case to answer with false.
    build,_=extern_fixture(tmp_path,FLAG_BODY,b'bool',VALUE_SOURCE,LINK,dict(platform='unity-required-host-calls'))
    with pytest.raises(ValueError):
        host_imports.prepare(build('required'))
