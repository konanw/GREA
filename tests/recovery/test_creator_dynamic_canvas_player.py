"""Opt-in Unity Player regression for dynamic source Canvas input context."""
import json
from pathlib import Path

from grea.recovery.io import write_json
from grea.recovery.pipeline.package import convert_package
from recovery.creator_player import build_player, requires_player, run_player, startup_value_type
from recovery.test_cocos38 import fixture38

HERE = Path(__file__).resolve().parent


@requires_player
def test_dynamic_creator_canvas_receives_source_button_raycasts(tmp_path):
    source = tmp_path / 'source'
    config = fixture38(source)
    data = json.loads(config.read_text())
    data['engineVersion'] = '3.4.1'
    data['hasPreloadScript'] = False
    write_json(config, data)
    write_json(source / 'settings.test.json', {'CocosEngine': '3.4.1'})
    engine = source / 'cocos-js/engine.js'
    engine.parent.mkdir()
    engine.write_text('System.register("engine",[],function(e){return {execute:function(){}};});')
    (source / 'entry.js').write_bytes((HERE / 'creator38_dynamic_canvas_scenario.js').read_bytes())
    inputs = tmp_path / 'inputs.json'
    write_json(inputs, dict(schemaVersion=1, sourceProfile='cocos-3.4.1-bundle',
                            inputs=[dict(id='source', path=str(source))]))
    report = convert_package(None, 'unity6', tmp_path / 'candidate', input_set_path=inputs, offline=True)
    assert report['sourceStartup']['status'] == 'installed'
    project = tmp_path / 'candidate/UnityProject'
    value = startup_value_type(project)
    (project / 'Assets/CreatorDynamicCanvasPlayer.cs').write_text(
        (HERE / 'native/CreatorDynamicCanvasPlayer.cs').read_text().replace('@@VALUE@@', value))
    run_player(build_player(project, tmp_path), tmp_path, 'CREATOR_DYNAMIC_CANVAS_RAYCAST_PASS')
