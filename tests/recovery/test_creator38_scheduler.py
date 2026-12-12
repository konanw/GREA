import json
import subprocess
from pathlib import Path

from grea.recovery.pipeline.creator38_package import TARGETS


def test_scheduler_update_order_timers_pause_and_self_removal(tmp_path):
    scenario = Path(__file__).with_name('creator38_scheduler_scenario.cjs')
    runner = tmp_path/'scheduler.cjs'
    runner.write_text('''
const fs=require('node:fs'),vm=require('node:vm');let install;
vm.runInNewContext(fs.readFileSync(process.argv[2],'utf8'),{define:(id,f)=>{const m={};f(null,m);install=m.exports;},require:()=>{}});
const cc={director:{},Director:{}};install(cc);
if(cc.Director.instance!==cc.director || cc.director.getScheduler()!==cc.director.getScheduler())throw Error('director identity');
const run=require(process.argv[3]);process.stdout.write(JSON.stringify(run(cc.Scheduler,cc.macro.REPEAT_FOREVER)));
''')
    result = subprocess.run(['node',str(runner),str(TARGETS/'Creator38Scheduler.js'),str(scenario)],check=True,capture_output=True,text=True)
    assert json.loads(result.stdout) == [
        'negative:1','zero:1','positive:1','paused:true',
        'negative:1','zero:1','positive:1','first:1','resumed:false',
        'negative:1','zero:1','positive:1','repeat:2:other','second:1',
        'negative:1','zero:1','positive:1',
        'negative:1','zero:1','positive:1','delayed:3:timer','repeat:2:other',
        'negative:1','zero:1','positive:1',
        'negative:1','zero:1','positive:1','delayed:2:timer','repeat:2:other',
        'delayedScheduled:false','zero:1','positive:1','repeatScheduled:false',
    ]
