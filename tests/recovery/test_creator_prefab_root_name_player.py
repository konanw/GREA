"""Opt-in real Unity import and background Player check for source Prefab names."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from grea.recovery.io import write_json
from grea.recovery.pipeline.package import convert_package
from recovery.creator_player import EDITOR, build_player, record, requires_player, run_player, startup_value_type
from recovery.test_cocos38 import fixture38

HERE = Path(__file__).resolve().parent


@requires_player
def test_creator_prefab_instantiation_uses_serialized_root_name(tmp_path):
    source = tmp_path / 'source'
    config = fixture38(source)
    data = json.loads(config.read_bytes())
    data.update(engineVersion='3.4.1', hasPreloadScript=False)
    write_json(config, data)
    write_json(source / 'settings.test.json', {'CocosEngine': '3.4.1'})
    engine = source / 'cocos-js/engine.js'
    engine.parent.mkdir()
    engine.write_text('System.register("engine",[],function(e){return {execute:function(){}};});')
    (source / 'entry.js').write_text('System.register("entry",[],function(e){return {execute:function(){}};});System.import("entry");')
    inputs = tmp_path / 'inputs.json'
    write_json(inputs, dict(schemaVersion=1, sourceProfile='cocos-3.4.1-bundle', inputs=[dict(id='source', path=str(source))]))
    convert_package(None, 'unity6', tmp_path / 'candidate', input_set_path=inputs, offline=True)
    candidate = tmp_path / 'candidate/UnityProject'
    raw_manifest = (candidate / 'manifest.json').read_bytes()
    plan = json.loads((candidate / 'Assets/Game/Editor/Conversion/import-plan.json').read_bytes())
    prefab, = plan['sourcePrefabs']
    source_root, = (row for row in plan['nodes'] if row['sourceId'] == prefab['root'])
    source_name = source_root['name']
    assert source_name != Path(prefab['path']).stem
    now = datetime.now(timezone.utc)
    stamp = lambda minutes: (now + timedelta(minutes=minutes)).strftime('%Y-%m-%dT%H:%M:%SZ')
    native = tmp_path / 'native'
    cmd = [str(Path(sys.executable).parent / 'grea'), 'project', 'native-import', '--candidate', str(candidate),
           '--expected-manifest', hashlib.sha256(raw_manifest).hexdigest(), '--output', str(native),
           '--editor-path', EDITOR, '--budget-seconds', '600', '--deadline-utc', stamp(11),
           '--window-end-utc', stamp(12), '--execute']
    with (tmp_path / 'native-cli.log').open('w') as log:
        run = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, timeout=720)
    execution = json.loads((native / 'execution-result.json').read_bytes())
    assert run.returncode in (0, 1) and execution['processExitCode'] == 0, execution
    project = native / 'UnityProject'
    value = startup_value_type(project)
    body = (HERE / 'native/CreatorPrefabRootNamePlayer.cs').read_text()
    for key, replacement in [('VALUE', value), ('UUID', json.dumps(prefab['sourceId'].split(':', 1)[1])),
                             ('EXPECTED', json.dumps(source_name))]:
        body = body.replace('@@' + key + '@@', replacement)
    (project / 'Assets/CreatorPrefabRootNamePlayer.cs').write_text(body)
    results = run_player(build_player(project, tmp_path), tmp_path, 'CREATOR_PREFAB_ROOT_NAME_PASS ')
    write_json(tmp_path / 'verification.json', dict(sourceRootName=source_name, nativePrefabName=Path(prefab['path']).stem,
               requestedScreen=[750, 1334], runs=record(results), passed=True))
