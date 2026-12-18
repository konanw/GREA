"""Opt-in Player check for independently compiled, lazily required source CommonJS."""
import hashlib
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import time

import pytest

from grea.recovery.io import write_json
from grea.recovery.pipeline.package import convert_package
from recovery.test_cocos38 import fixture38
from recovery.test_creator_dynamic_canvas_player import _foreground_pid

HERE=Path(__file__).resolve().parent
EDITOR=os.environ.get('GREA_UNITY_EDITOR','/Applications/Unity/Hub/Editor/6000.7.1f1/Unity.app/Contents/MacOS/Unity')


@pytest.mark.skipif(os.environ.get('GREA_RUN_UNITY_PLAYER_TESTS')!='1' or sys.platform!='darwin',
                    reason='set GREA_RUN_UNITY_PLAYER_TESTS=1 on macOS with Unity installed')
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
    host=(project/'Assets/Game/Scripts/SourcePackage/Unity/Creator38Startup.cs').read_text()
    value=next(line[len('using V = '):-1] for line in host.splitlines() if line.startswith('using V = '))
    (project/'Assets/CreatorCommonJsCoveragePlayer.cs').write_text((HERE/'native/CreatorCommonJsCoveragePlayer.cs').read_text().replace('@@VALUE@@',value))
    editor=project/'Assets/Editor';editor.mkdir(parents=True,exist_ok=True)
    (editor/'CreatorCommonJsCoverageBuild.cs').write_text('''using System;using UnityEditor;using UnityEditor.Build.Reporting;
public static class CreatorCommonJsCoverageBuild {public static void Build(){var result=BuildPipeline.BuildPlayer(
new[]{"Assets/Game/Scenes/Creator38Entry.unity"},Environment.GetEnvironmentVariable("GREA_COMMONJS_TEST_OUTPUT"),
BuildTarget.StandaloneOSX,BuildOptions.None);if(result.summary.result!=BuildResult.Succeeded)throw new Exception("build failed");}}''')
    app=tmp_path/'Probe.app';build_log=tmp_path/'build.log'
    build=subprocess.run([EDITOR,'-batchmode','-nographics','-quit','-projectPath',str(project),
                          '-executeMethod','CreatorCommonJsCoverageBuild.Build','-logFile',str(build_log)],
                         env={**os.environ,'GREA_COMMONJS_TEST_OUTPUT':str(app)},capture_output=True,text=True,timeout=600)
    assert build.returncode==0 and app.exists(),build.stdout+build.stderr+build_log.read_text(errors='replace')[-6000:]
    info_path=app/'Contents/Info.plist';info=plistlib.loads(info_path.read_bytes());info['LSBackgroundOnly']=True
    info_path.write_bytes(plistlib.dumps(info));subprocess.run(['codesign','--force','--sign','-',str(app)],check=True,capture_output=True)
    executable=app/'Contents/MacOS'/info['CFBundleExecutable'];foreground=_foreground_pid();runs=[]
    for run in range(2):
        log=tmp_path/f'player-{run}.log'
        with subprocess.Popen([str(executable),'-batchmode','-force-metal','-screen-fullscreen','0',
                               '-screen-width','750','-screen-height','1334','-logFile',str(log)],
                              stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) as player:
            deadline=time.monotonic()+90;samples=0;became_foreground=False
            while player.poll() is None and time.monotonic()<deadline:
                samples+=1;became_foreground|=foreground()==player.pid;time.sleep(.04)
            if player.poll() is None:
                player.terminate();player.wait(timeout=15);pytest.fail('Player timed out')
        text=log.read_text(errors='replace');assert player.returncode==0 and samples and not became_foreground,text[-6000:]
        marker=next(line for line in text.splitlines() if line.startswith('CREATOR_COMMONJS_COVERAGE_PASS '))
        assert 'CREATOR_COMMONJS_PRIMITIVE '+expected_primitive in text, text[-6000:]
        runs.append(dict(exitCode=player.returncode,foregroundSamples=samples,becameForeground=became_foreground,
                         display=marker,logSha256=hashlib.sha256(log.read_bytes()).hexdigest()))
    write_json(tmp_path/'verification.json',dict(requestedScreen=[750,1334],sourcePrimitiveResult=expected_primitive,runs=runs,passed=True))
