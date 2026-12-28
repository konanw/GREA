"""cc.director.getScheduler() of Creator 2.4: a game times its own objects with it and slows everything down with it."""
from pathlib import Path

from grea.recovery.code.js.code_drafts import prepare
from recovery.code.js.test_code_draft_environment import compile_check

ROOT = Path(__file__).resolve().parents[2]
TARGETS = ROOT / 'src/grea/recovery/targets'
TIMERS = ROOT / 'tools/unity/framework/packages/com.grea.framework/Runtime/Game/Contracts/Timers.cs'

GAME = '''define("game.js",function(r,m){
    var log=[], frame=0, s=cc.director.getScheduler();
    function every(dt){log.push(frame+" every "+this.name+" "+dt);}
    function once(){log.push(frame+" once "+this.name);}
    var plain={name:"plain"}, other={name:"other"}, part={name:"component"}, mover={name:"mover",update:function(dt){log.push(frame+" update "+dt);}};
    s.enableForTarget(plain); s.enableForTarget(other);
    s.schedule(every,plain,0.5,4294967295,0,false);
    s.schedule(once,other,1,0,0.25,false);
    s.schedule(every,part,0.25,false);           // short form: repeats forever, not paused
    s.scheduleUpdate(mover,0,false);
    var identified=typeof plain._id==="string" && plain._id!==other._id;
    m.exports={component:part,step:function(n){frame=n;
        if(n===4)s.pauseTarget(plain);
        if(n===6)s.resumeTarget(plain);
        if(n===5)s.unscheduleUpdate(mover);
        if(n===7)s.setTimeScale(2);
        if(n===9){s.unscheduleAllForTarget(part);s.unschedule(every,plain);}
    },report:function(){return [identified,s===cc.director.getScheduler(),s.getTimeScale(),s.isScheduled(every,plain),s.isTargetPaused(plain)].concat(log);}};
});require("game.js");'''


def test_the_source_scheduler_shares_the_component_timers(tmp_path):
    game = tmp_path / 'game.js'
    game.write_text(GAME)
    draft = prepare(game, host_profile='cocos-2.4-registration')
    host = draft['report']['hostProfile']
    files = dict(draft['files'])
    for name in ('SourceComponentTimers', 'Creator24Scheduler'):
        text = (TARGETS / (name + '.cs')).read_text()
        for key, value in (('NAMESPACE', host['namespace']), ('ADAPTER', host['valueAdapter'])):
            text = text.replace('@@' + key + '@@', value)
        files[name + '.cs'] = text.encode()
    files['Timers.cs'] = TIMERS.read_bytes()
    files['Probe.cs'] = f'''using System; using System.Collections.Generic; using {host['namespace']}; using V={host['namespace']}.{host['valueAdapter']};
        namespace UnityEngine {{ public static class Debug {{ public static void LogError(object text) {{ throw new Exception((string)text); }} }} }}
        namespace Grea {{ public static class SourceSceneLifecycle {{
            // The component keeps its timers under its lifecycle entry, so disabling it stops them.
            public static readonly object Entry = new object(); public static object Component;
            public static object Lookup(object value) {{ return Component != null && ReferenceEquals(value, Component) ? Entry : null; }} }} }}
        public static class Probe {{ public static object Run() {{
            {host['targetClass']}.InstallForSource(); Grea.Creator24Scheduler.Open();
            V.DefineModule("game.js", {host['rootFactories'][0]['targetClass']}.Create());
            object game = V.RequireModule("game.js", null);
            for (int n = 0; n < 12; n++) {{
                V.InvokeMember(game, "step", new object[] {{ (double)n }});
                Grea.Creator24Scheduler.Advance(0.25f);
                Grea.SourceComponentTimers.Advance(0.25, owner => true, (owner, error) => throw error);
            }}
            return V.InvokeMember(game, "report", new object[0]);
        }} }}'''.encode()
    result = compile_check(tmp_path, files, host['namespace'], 'Probe.Run()')
    assert result[:5] == [True, True, 2, False, False]
    log = result[5:]
    # A new timer waits one frame. Paused in frames 4 and 5; from frame 7 a frame counts double.
    assert [line for line in log if ' every plain ' in line] == [f'{n} every plain 0.5' for n in (2, 6, 7, 8)]
    assert [line for line in log if ' once ' in line] == ['1 once other']
    assert [line for line in log if ' every component ' in line] == [
        *(f'{n} every component 0.25' for n in range(1, 7)), '7 every component 0.5', '8 every component 0.5']
    assert [line for line in log if ' update ' in line] == [f'{n} update 0.25' for n in range(5)]
