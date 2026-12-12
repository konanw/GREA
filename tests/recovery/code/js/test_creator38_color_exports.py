"""Creator 3 module consumers use the same Color constructor as the host profile."""
import json
from pathlib import Path

from grea.recovery.code.js.code_drafts import prepare
from recovery.code.js.test_code_draft_environment import compile_check


TARGETS = Path(__file__).resolve().parents[4] / 'src/grea/recovery/targets'


def test_system_module_can_construct_and_clone_exported_color(tmp_path):
    source = tmp_path / 'colors.js'
    source.write_text((TARGETS / 'Creator38Exports.js').read_text() +
                      (TARGETS / 'Creator38Modules.js').read_text() + '''
    define("colors.js",function(require,module) {
        module.exports=function() {
            var api=require("grea/creator38/exports")(cc,function(){return 1;},function(){return 1;});
            var modules=require("grea/creator38/modules")(api);
            modules.add("source/colors",["cc"],["cc"],function(publish){
                var Color;
                return {setters:[function(ns){Color=ns.Color;}],execute:function(){
                    var color=new Color(127,128,129,130), copy=color.clone();
                    publish("value",[color.r,color.g,color.b,color.a,copy.r,copy.a,
                        color instanceof Color, copy instanceof Color, copy!==color,
                        Color===cc.Color, api.cclegacy.Color===Color, Color.WHITE.a]);
                }};
            });
            return modules.run("source/colors").value;
        };
    });''')
    draft = prepare(source, host_profile='cocos-2.4-registration')
    host = draft['report']['hostProfile']
    register = '\n'.join(f'V.DefineModule({json.dumps(row["packageId"])}, {row["targetClass"]}.Create());'
                         for row in host['rootFactories'])
    cs = f'''using {host['namespace']}; using V = {host['namespace']}.{host['valueAdapter']};
    public static class ColorCheck {{ public static object Run() {{
        {host['targetClass']}.InstallForSource();
        {register}
        return V.CallFunction((object)V.RequireModule("colors.js",null),V.Undefined);
    }} }}'''
    actual = compile_check(tmp_path, {**draft['files'], 'ColorCheck.cs': cs.encode()},
                           host['namespace'], 'ColorCheck.Run()')
    assert actual == [127, 128, 129, 130, 127, 130, True, True, True, True, True, 255]
