from pathlib import Path

from grea.recovery.code.js.code_drafts import prepare
from grea.recovery.pipeline.creator_runtime_module import launch_document
from recovery.code.js.test_code_draft_environment import compile_check


def test_launch_document_and_location_aliases(tmp_path):
    assert launch_document([{'localPath': 'game.js'}]) == 'game.js'
    assert launch_document([{'localPath': 'index.html'}]) == 'index.html'
    assert launch_document([{'localPath': 'bundle/game.js'}]) == 'about:blank'
    js = tmp_path/'location.js'
    js.write_text('''define("location.js",function(require,module){
        module.exports=function(){
            var old=window.location, before=[location.href,location.search,location.hash];
            window.location.search="channel=next";
            location.hash="screen";
            var url=String(old);
            location.href="other?q=2#three";
            return [old===location,old===document.location,before,url,old.href,
                    old.search,old.hash,old.reload()===undefined];
        };
    });require("location.js");''')
    draft=prepare(js,host_profile='cocos-2.4-registration')
    host=draft['report']['hostProfile']
    target=(Path(__file__).resolve().parents[2]/'src/grea/recovery/targets/CreatorLaunchLocation.cs').read_text()
    target=target.replace('@@NAMESPACE@@',host['namespace']).replace('@@ADAPTER@@',host['valueAdapter'])
    cs=f'''using {host['namespace']};
    using V={host['namespace']}.{host['valueAdapter']};
    public static class Observe {{
        public static object Run() {{
            var host={host['targetClass']}.InstallForSource();
            host.OpenMiniGameCanvas(10,10);
            V.DefineModule("location.js",(object){host['rootFactories'][0]['targetClass']}.Create());
            object run=V.RequireModule("location.js",null);
            Grea.CreatorLaunchLocation.Open("", "game.js");
            object offline=V.CallFunction(run,V.Undefined);
            Grea.CreatorLaunchLocation.Open("https://example.test/p/start?channel=a%20b#lang","game.js");
            return new object[]{{offline,V.CallFunction(run,V.Undefined)}};
        }}
    }}'''
    result=compile_check(tmp_path,{**draft['files'],'CreatorLaunchLocation.cs':target.encode(),
                                   'Observe.cs':cs.encode()},host['namespace'],'Observe.Run()')
    assert result == [
        [True,True,['game.js','',''],'game.js?channel=next#screen','other?q=2#three','?q=2','#three',True],
        [True,True,['https://example.test/p/start?channel=a%20b#lang','?channel=a%20b','#lang'],
         'https://example.test/p/start?channel=next#screen','https://example.test/p/other?q=2#three','?q=2','#three',True],
    ]
