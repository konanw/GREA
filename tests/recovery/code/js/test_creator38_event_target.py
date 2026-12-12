"""Exercise Creator 3 EventTarget through the source JS-to-C# runtime."""
import json
from pathlib import Path

from grea.recovery.code.js.code_drafts import prepare
from recovery.code.js.test_code_draft_environment import compile_check


ROOT = Path(__file__).resolve().parents[4]
TARGET = ROOT / 'src/grea/recovery/targets/Creator38EventTarget.js'
SCENARIO = ROOT / 'tests/recovery/creator38_event_target_scenario.js'


def test_event_target_dispatch_in_compiled_source_runtime(tmp_path):
    source = tmp_path / 'events.js'
    source.write_text(TARGET.read_text() + '''
    define("events.js",function(require,module) {
    ''' + SCENARIO.read_text() + '''
        module.exports=function(){var cc={};require("grea/creator38/event-target")(cc);return scenario(cc.EventTarget);};
    });''')
    draft = prepare(source, host_profile='cocos-2.4-registration')
    host = draft['report']['hostProfile']
    register = '\n'.join(f'V.DefineModule({json.dumps(row["packageId"])}, {row["targetClass"]}.Create());'
                         for row in host['rootFactories'])
    cs = f'''using {host['namespace']}; using V = {host['namespace']}.{host['valueAdapter']};
    public static class EventCheck {{ public static object Run() {{
        {host['targetClass']}.InstallForSource();
        {register}
        return V.CallFunction((object)V.RequireModule("events.js",null),V.Undefined);
    }} }}'''
    actual = compile_check(tmp_path, {**draft['files'], 'EventCheck.cs': cs.encode()},
                           host['namespace'], 'EventCheck.Run()')
    assert actual == [True, 'function', True, True, True, False, False, False, 1,
                      ['receiver:1:2', 'once:1', 'receiver:3:4', 'first', 'first', 'late', 'nested']]
