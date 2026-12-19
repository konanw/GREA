"""Opt-in Player check for independently compiled, lazily required source CommonJS."""
import json
from pathlib import Path
import subprocess

import pytest

from grea.recovery.io import write_json
from grea.recovery.pipeline.package import convert_package
from recovery.creator_player import build_player, record, requires_player, run_player, startup_value_type
from recovery.test_cocos38 import fixture38

HERE=Path(__file__).resolve().parent


@requires_player
@pytest.mark.parametrize('with_system_entry',[True,False])
def test_creator_commonjs_sources_are_compiled_without_eager_execution(tmp_path,with_system_entry):
    source=tmp_path/'source';config=fixture38(source);data=json.loads(config.read_bytes())
    data['engineVersion']='3.4.1';data['hasPreloadScript']=False;write_json(config,data)
    write_json(source/'settings.test.json',{'CocosEngine':'3.4.1'})
    engine=source/'cocos-js/engine.js';engine.parent.mkdir()
    engine.write_text('System.register("engine",[],function(e){return {execute:function(){}};});')
    primitive = '''
define("fixture/primitive.js",function(require,module,exports){
 var text="abc",split="".split,indirect=text.split,upper="a".toUpperCase;
 var number=(255).toString,boolean=true.valueOf,record={split:7},custom={n:3,split:function(v){return this.n+v;}};
 module.exports=[split===String.prototype.split,split===indirect,split.call("a-b","-").join("/"),
  text.split("b").join("/"),upper.call("hi"),number.call(255,16),boolean.call(false),record.split,custom.split(4),
  "x".absent===undefined,globalThis.fixtureHost.split].join("|");
});
'''
    node = subprocess.run(['node','-e','var factory;function define(id,f){factory=f;}globalThis.fixtureHost={split:"host"};'
        +primitive+'var module={exports:null};factory(null,module,{});console.log(module.exports);'],
        check=True,capture_output=True,text=True)
    expected_primitive=node.stdout.strip()
    (source/'entry.js').write_text('''
define("fixture/dependency",function(require,module,exports){module.exports={value:41};});
define("fixture/lazy.js",function(require,module,exports){globalThis.fixtureLazyCount=1;module.exports={value:require("./dependency").value+1};});
define("fixture/dynamic.js",function(require,module,exports){var name="fixture/not-supplied";module.exports=require(name);});
''' + primitive + ('System.register("entry",[],function(e){return {execute:function(){}};});System.import("entry");' if with_system_entry else ''))
    inputs=tmp_path/'inputs.json';write_json(inputs,dict(schemaVersion=1,sourceProfile='cocos-3.4.1-bundle',inputs=[dict(id='source',path=str(source))]))
    report=convert_package(None,'unity6',tmp_path/'candidate',input_set_path=inputs,offline=True)
    startup=report['sourceStartup'];assert startup['compiledContainers']==4
    project=tmp_path/'candidate/UnityProject';evidence=json.loads((project/startup['evidence']).read_bytes())
    assert {r['id'] for r in evidence['containers'] if r.get('compilation')=='compiled'}=={'fixture/dependency','fixture/lazy.js','fixture/dynamic.js','fixture/primitive.js'}
    dynamic=next(row for row in evidence['containers'] if row['id']=='fixture/dynamic.js')
    assert dynamic['dynamicRequires'] and dynamic['dependencyValidation']=='not_run'
    if not with_system_entry:
        assert startup['modules']==0 and startup['status']=='modules_installed_entry_pending'
        scene=project/'Assets/Game/Scenes/Creator38Entry.unity';scene.parent.mkdir(parents=True,exist_ok=True)
        scene.write_text('%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n--- !u!1660057539 &9223372036854775807\nSceneRoots:\n  m_ObjectHideFlags: 0\n  m_Roots: []\n')
    value=startup_value_type(project)
    (project/'Assets/CreatorCommonJsCoveragePlayer.cs').write_text((HERE/'native/CreatorCommonJsCoveragePlayer.cs').read_text().replace('@@VALUE@@',value))
    results=run_player(build_player(project,tmp_path),tmp_path,'CREATOR_COMMONJS_COVERAGE_PASS ')
    assert all('CREATOR_COMMONJS_PRIMITIVE '+expected_primitive in row['text'] for row in results),results[-1]['text'][-6000:]
    write_json(tmp_path/'verification.json',dict(requestedScreen=[750,1334],sourcePrimitiveResult=expected_primitive,runs=record(results),passed=True))
