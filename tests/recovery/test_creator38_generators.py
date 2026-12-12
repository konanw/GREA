import json
import os
import subprocess

import pytest

from grea.recovery.io import sha
from grea.recovery.pipeline import creator38_generators
from grea.recovery.pipeline.package import convert_package
from .test_cocos38 import fixture38


def test_creator38_generator_without_provider_remains_pending(tmp_path,monkeypatch):
    source=tmp_path/'source';fixture38(source)
    engine=source/'cocos-js/engine.js';engine.parent.mkdir()
    engine.write_text('System.register("engine",[],function(e){return {execute:function(){}};});')
    (source/'entry.js').write_text('System.register("entry",[],function(out){return {execute:function(){var f=function*(){yield 1;};out("value",f().next().value);}};});System.import("entry");')
    monkeypatch.setenv('GREA_BABEL_MODULES',str(tmp_path/'missing'))
    report=convert_package(source,'unity6',tmp_path/'out');startup=report['sourceStartup']
    records=json.loads((tmp_path/'out/UnityProject'/startup['evidence']).read_bytes())
    assert startup['entries']==[] and startup['compiledModules']==0
    assert records['modules'][0]['generatorCount']==1
    assert any(p.get('module')=='entry' and 'Babel' in p['reason'] for p in records['pending'])


def test_creator38_generator_lowering_keeps_source_map_and_runtime_licenses(tmp_path,monkeypatch):
    if os.name == 'nt' and not os.environ.get('GREA_BABEL_MODULES'):
        pytest.skip('The default Babel provider is inside the macOS Creator app; set GREA_BABEL_MODULES on Windows')
    if creator38_generators.provider() is None:
        pytest.skip('Babel provider is not installed')
    source=tmp_path/'source';fixture38(source)
    engine=source/'cocos-js/engine.js';engine.parent.mkdir()
    engine.write_text('System.register("engine",[],function(e){return {execute:function(){}};});')
    (source/'entry.js').write_text('System.register("entry",[],function(out){return {execute:function(){var f=function*(){yield 1;};out("value",f().next().value);}};});System.import("entry");')
    report=convert_package(source,'unity6',tmp_path/'out');startup=report['sourceStartup'];project=tmp_path/'out/UnityProject'
    records=json.loads((project/startup['evidence']).read_bytes());lowering=records['generatorLowering'];unit,=lowering['units']
    assert startup['entries']==['entry'] and unit['status']=='compiled'
    origin,=unit['sources'];span=origin['factory'];raw=(source/'entry.js').read_bytes()
    assert origin['sourceSha256']==sha(raw) and span['sha256']==sha(raw[span['start']:span['end']])
    assert sha((project/unit['input']).read_bytes())==unit['inputSha256']
    assert sha((project/unit['transformed']).read_bytes())==unit['outputSha256']
    assert sha((project/unit['sourceMap']).read_bytes())==unit['sourceMapSha256']
    assert (project/'Licenses/Babel-MIT.txt').is_file() and (project/'Licenses/Regenerator-MIT.txt').is_file()
    runtime=project/'Assets/Game/Scripts/SourcePackage/Engine/Creator38/GeneratorRuntime'
    assert len([p for p in runtime.iterdir() if p.is_dir()])==2


def test_generator_transform_preserves_throw_delegate_and_finally(tmp_path,monkeypatch):
    if os.name == 'nt' and not os.environ.get('GREA_BABEL_MODULES'):
        pytest.skip('The default Babel provider is inside the macOS Creator app; set GREA_BABEL_MODULES on Windows')
    provider=creator38_generators.provider()
    if provider is None:
        pytest.skip('Babel provider is not installed')
    raw=b'''define("entry",function(require,module,exports){module.exports=function(){var events=[];
function* run(n){try{var x=yield n+1;yield* [x,x+1];}catch(e){events.push(e.name);}finally{events.push("done");}}
var it=run(4),a=it.next(),b=it.next(7),c=it.next(),d=it.throw(new Error("failure"));
return [a.value,b.value,c.value,d.done,events.join(",")];};});'''
    transformed,mapping=creator38_generators.lower(raw,provider)
    source=tmp_path/'source.js';source.write_bytes(raw)
    target=tmp_path/'target.js';target.write_bytes(transformed)
    script=tmp_path/'compare.cjs';script.write_text('''const fs=require("node:fs"),vm=require("node:vm"),assert=require("node:assert/strict");
function run(file){let factory;const sandbox={define:(id,fn)=>factory=fn};vm.runInNewContext(fs.readFileSync(file,"utf8"),sandbox);
const m={exports:{}},req=id=>{if(id==="grea/runtime/babel/regenerator.js")return require(process.argv[4]);throw Error(id);};factory(req,m,m.exports);return JSON.stringify(m.exports());}
assert.equal(run(process.argv[2]),run(process.argv[3]));''')
    runtime=provider['root']/provider['paths']['runtimeSource']
    subprocess.run(['node',str(script),str(source),str(target),str(runtime)],check=True)
    assert mapping['version']==3 and mapping['sources']==['input.js']
