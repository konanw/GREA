"""Player regression for Creator 3 default Canvas projection and legacy clipping."""
import json
from pathlib import Path

from grea.recovery.io import write_json
from grea.recovery.pipeline.package import convert_package
from recovery.creator_player import build_player, record, requires_player, run_player, startup_value_type
from recovery.test_cocos38 import fixture38

HERE = Path(__file__).resolve().parent


@requires_player
def test_creator3_canvas_uses_window_and_legacy_viewport_stays_clipped(tmp_path):
    source = tmp_path / 'source'
    config = fixture38(source)
    data = json.loads(config.read_bytes())
    data['engineVersion'] = '3.4.1'
    data['hasPreloadScript'] = False
    write_json(config, data)
    write_json(source / 'settings.test.json', {'CocosEngine': '3.4.1'})
    engine = source / 'cocos-js/engine.js'
    engine.parent.mkdir()
    engine.write_text('System.register("engine",[],function(e){return {execute:function(){}};});')
    (source / 'entry.js').write_text('System.register("entry",[],function(e){return {execute:function(){}};});System.import("entry");')
    inputs = tmp_path / 'inputs.json'
    write_json(inputs, dict(schemaVersion=1, sourceProfile='cocos-3.4.1-bundle', inputs=[dict(id='source', path=str(source))]))
    report = convert_package(None, 'unity6', tmp_path / 'candidate', input_set_path=inputs, offline=True)
    assert report['sourceStartup']['status'] == 'installed'
    project = tmp_path / 'candidate/UnityProject'
    value = startup_value_type(project)
    (project / 'Assets/Creator38CanvasProjectionPlayer.cs').write_text(
        (HERE / 'native/Creator38CanvasProjectionPlayer.cs').read_text().replace('@@VALUE@@', value))
    results = run_player(build_player(project, tmp_path), tmp_path, 'CREATOR38_CANVAS_PROJECTION_PASS ')
    write_json(tmp_path / 'verification.json', dict(requestedScreen=[750,1334], requestedRenderTarget=[240,520],
               expectedDesignSize=[240,400], runs=record(results), passed=True))
