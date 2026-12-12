"""Creator 3 enum, primitive type and color exports used by source modules."""
import json
from pathlib import Path

from grea.recovery.code.js.code_drafts import prepare
from recovery.code.js.test_code_draft_environment import compile_check


ROOT = Path(__file__).resolve().parents[4]
TARGETS = ROOT / 'src/grea/recovery/targets'


def test_source_values_through_compiled_runtime(tmp_path):
    source = tmp_path / 'values.js'
    source.write_text((TARGETS / 'Creator38Exports.js').read_text() +
                      (TARGETS / 'Creator38ValueExports.js').read_text() + '''
    define("values.js",function(require,module) {
    ''' + (ROOT / 'tests/recovery/creator38_value_exports_scenario.js').read_text() + '''
        module.exports=function(){
            var api=require("grea/creator38/exports")(cc,function(){return 1;},function(){return 1;});
            require("grea/creator38/value-exports")(api,cc);
            var result=scenario(api.Enum,api.color);
            function Item(){}
            api._decorator.type(api.CCInteger)(Item.prototype,"score");
            api._decorator.ccclass("Item")(Item);
            result.push(api.CCInteger===api.Integer,api.CCFloat===api.Float,
                api.CCBoolean===api.Boolean,api.CCString===api.String,
                typeof api._decorator.type(api.CCInteger));
            return result;
        };
    });''')
    draft = prepare(source, host_profile='cocos-2.4-registration')
    host = draft['report']['hostProfile']
    register = '\n'.join(f'V.DefineModule({json.dumps(row["packageId"])}, {row["targetClass"]}.Create());'
                         for row in host['rootFactories'])
    cs = f'''using System.Linq; using {host['namespace']}; using V = {host['namespace']}.{host['valueAdapter']};
    public static class ValueCheck {{ public static object Run() {{
        var profile = {host['targetClass']}.InstallForSource();
        {register}
        var result=V.CallFunction((object)V.RequireModule("values.js",null),V.Undefined);
        var property=profile.Scripts.Single(x=>x.ClassName=="Item").Properties.Single(x=>x.Name=="score");
        return new object[]{{result,property.Type,property.Array}};
    }} }}'''
    actual = compile_check(tmp_path, {**draft['files'], 'ValueCheck.cs': cs.encode()},
                           host['namespace'], 'ValueCheck.Run()')
    assert actual == [[True, True, True, 0, 1, 7, 8, 9, 'FIRST', 'EXPLICIT',
                      ['FIRST:0', 'SECOND:1', 'EXPLICIT:7', 'NEXT:8'],
                      ['FIRST:0', 'SECOND:1', 'EXPLICIT:7', 'NEXT:8', 'FINAL:9'],
                      ['FIRST', 'SECOND', 'EXPLICIT', 'NEXT', 'FINAL'], True,
                      [16, 32, 48, 64], [255, 0, 254, 255], [15, 0, 0, 255],
                      True, True, True, True, 'function'], 'Integer', False]
