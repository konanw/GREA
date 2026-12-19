"""Opt-in Unity Player check for omitted source Label defaults and explicit clamp."""
import json
from pathlib import Path

from grea.recovery.io import write_json
from grea.recovery.pipeline.package import convert_package
from recovery.creator_player import build_player, record, requires_player, run_player, startup_value_type
from recovery.test_cocos38 import fixture38

HERE=Path(__file__).resolve().parent


@requires_player
def test_creator_label_omitted_overflow_resizes_and_explicit_clamp_remains(tmp_path):
    source=tmp_path/'source';config=fixture38(source);data=json.loads(config.read_bytes())
    data['engineVersion']='3.4.1';data['hasPreloadScript']=False;write_json(config,data)
    write_json(source/'settings.test.json',{'CocosEngine':'3.4.1'})
    engine=source/'cocos-js/engine.js';engine.parent.mkdir()
    engine.write_text('System.register("engine",[],function(e){return {execute:function(){}};});')
    (source/'entry.js').write_text('System.register("entry",[],function(e){return {execute:function(){}};});System.import("entry");')
    inputs=tmp_path/'inputs.json';write_json(inputs,dict(schemaVersion=1,sourceProfile='cocos-3.4.1-bundle',inputs=[dict(id='source',path=str(source))]))
    report=convert_package(None,'unity6',tmp_path/'candidate',input_set_path=inputs,offline=True)
    assert report['sourceStartup']['status']=='installed'
    project=tmp_path/'candidate/UnityProject'
    value=startup_value_type(project)
    (project/'Assets/CreatorLabelDefaultsPlayer.cs').write_text((HERE/'native/CreatorLabelDefaultsPlayer.cs').read_text().replace('@@VALUE@@',value))
    results=run_player(build_player(project,tmp_path),tmp_path,'CREATOR_LABEL_TEST_DISPLAY ')
    assert all('CREATOR_LABEL_DEFAULTS_PASS' in row['text'] for row in results),results[-1]['text'][-6000:]
    write_json(tmp_path/'verification.json',dict(requestedScreen=[750,1334],runs=record(results),passed=True))
