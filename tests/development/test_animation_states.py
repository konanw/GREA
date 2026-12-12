"""The native animation playback (CreatorAnimationStates.cs) against the source runtime's JS playback.

Each scenario runs in both: the C# state machine built with dotnet, and the recovery JS modules
(CreatorAnimationPlayback.js with the 2.4 or 3.8 component methods) under node with a stand-in engine. The poses,
events, enabled switches and state snapshots after every operation must match.
"""
import json
import shutil
import subprocess
import tempfile
import unittest
from importlib.resources import files
from pathlib import Path

TARGETS = Path(__file__).resolve().parents[2] / 'src/grea/recovery/targets'

CLIPS = [dict(name='a', duration=1.0, wrapMode=1), dict(name='b', duration=0.5, wrapMode=2),
         dict(name='c', duration=2.0, wrapMode=22), dict(name='d', duration=0.8, wrapMode=1, speed=2.0)]

SCENARIOS = [
    dict(family='24', initialClips=3, defaultClip=0, ops=[
        ['start', True], ['tick', 0.016], ['tick', 0.5], ['tick', 0.6], ['play', 'b'], ['tick', 0.3], ['tick', 0.3],
        ['tick', 0.3], ['playAdditive', 'c'], ['tick', 1.5], ['tick', 1.0], ['pause'], ['tick', 0.2], ['resume'],
        ['tick', 0.2], ['stop', 'b'], ['setCurrentTime', 0.25, 'c'], ['sample'], ['wrap', 'c', 36], ['play', 'c'],
        ['tick', 0.5], ['delay', 'a', 0.3], ['play', 'a'], ['tick', 0.2], ['tick', 0.2], ['tick', 0.2],
        ['speed', 'a', -1.0], ['play', 'a', 0.5], ['tick', 0.2], ['tick', 0.5], ['play', 'missing'],
        ['play', 'c'], ['pause', 'c'], ['tick', 0.1], ['step', 'c'], ['tick', 0.25], ['tick', 0.25],
        ['resume', 'c'], ['suspend', True], ['tick', 0.1], ['suspend', False], ['tick', 0.1],
        ['addClip', 3, 'dd'], ['play', 'dd'], ['tick', 0.3], ['removeClip', 3], ['removeClip', 3, True],
        ['addClip', 1, 'a'], ['play', 'a'], ['tick', 0.7], ['setCurrentTime', 0.1], ['wrap', 'c', 54],
        ['play', 'c'], ['tick', 2.5], ['tick', 1.7], ['repeat', 'c', 2.5], ['tick', 3.0], ['destroy'], ['tick', 0.1]]),
    dict(family='24', initialClips=2, defaultClip=3, ops=[
        ['tick', 0.1], ['start', True], ['tick', 0.1], ['start', True], ['tick', 0.45], ['removeClip', 3],
        ['stop'], ['removeClip', 3], ['play'], ['sample', 'a']]),
    dict(family='38', initialClips=3, defaultClip=0, ops=[
        ['start', True], ['tick', 0.016], ['tick', 0.2], ['crossFade', 'b', 0.4], ['tick', 0.1], ['tick', 0.1],
        ['pause'], ['tick', 0.1], ['resume'], ['tick', 0.1], ['tick', 0.1], ['tick', 0.1], ['play', 'c'],
        ['tick', 0.3], ['crossFade', 'a'], ['tick', 0.15], ['tick', 0.15], ['crossFade', 'c', 0.2], ['tick', 0.1],
        ['range', 'b', 0.1, 0.3], ['crossFade', 'b', 0], ['tick', 0.05], ['tick', 0.3], ['tick', 0.3],
        ['repeat', 'a', 3], ['play', 'a'], ['tick', 0.9], ['tick', 0.9], ['tick', 0.9], ['tick', 0.9],
        ['suspend', True], ['tick', 0.1], ['suspend', False], ['stop'], ['addClip', 3, 'dd'], ['play', 'dd'],
        ['tick', 0.2], ['removeClip', 3], ['removeClip', 3, True], ['start', True], ['delay', 'b', 0.25],
        ['play', 'b'], ['tick', 0.1], ['tick', 0.2], ['tick', 0.2], ['destroy'], ['tick', 0.1]]),
    dict(family='24', initialClips=3, defaultClip=0, prime=True, ops=[
        ['start', True], ['tick', 0.02], ['tick', 0.02], ['play', 'b', 0.15], ['tick', 0.02],
        ['delay', 'c', 0.1], ['playAdditive', 'c'], ['tick', 0.05], ['tick', 0.05], ['tick', 0.02],
        ['stop'], ['play', 'missing'], ['tick', 0.02]]),
]

NODE = r'''
const fs=require('fs'),vm=require('vm');
const mods={},cache={};
function define(name,f){mods[name]=f;}
function load(name){if(!(name in cache)){const m={exports:{}};mods[name](load,m);cache[name]=m.exports;}return cache[name];}
const [targets,input,output]=process.argv.slice(2);
for(const f of ['CreatorAnimationPlayback.js','Creator24Animation.js','Creator38Animation.js'])
  vm.runInNewContext(fs.readFileSync(targets+'/'+f,'utf8'),{define,require:()=>{},Object,Array,Math,Number,Set,
    WeakMap,RangeError,Infinity});
const R=v=>Math.floor(v*1e6+0.5)/1e6;
const out=[];
for(const sc of JSON.parse(fs.readFileSync(input,'utf8'))){
  let cur=null;const log=[];
  function Animation(){}
  const cc={Animation,AnimationClip:{}};
  const host={events(){},pose(node,poses){cur.poses.push(poses.map(p=>[p.clip.name,R(p.time),R(p.weight)]));}};
  const api=load('grea/creator-animation')(cc,host,load('grea/creator'+sc.family+'/animation'));
  const clips=sc.clips.map(c=>Object.assign({speed:1},c));
  const c=new Animation();
  c.node={activeInHierarchy:true,isValid:true,getChildByName(){return null;}};
  Object.defineProperty(c,'enabled',{get(){return this._enabled!==false;},set(v){
    cur.enabled.push(v);const was=this._enabled!==false;this._enabled=v;
    if(was&&!v)api.suspend(c,true);if(!was&&v)api.suspend(c,false);}});
  c.emit=function(type,_,state){cur.events.push([type,state.name]);};
  api.attach(c,{clips:clips.slice(0,sc.initialClips),defaultClip:sc.defaultClip>=0?clips[sc.defaultClip]:null,playOnLoad:false});
  // The Unity adapter previews the initial pose using the reference player's explicit sample().
  // Its first normal tick still samples the same timestamp.
  function prime(s){if(sc.prime&&s&&s._firstFrame&&s._delayTime<=0&&c.enabled)s.sample();}
  const state=n=>c._nameToState&&c._nameToState[n];
  for(const o of sc.ops){
    cur={poses:[],events:[],enabled:[]};
    const k=o[0],a=o.slice(1).map(v=>v===undefined?undefined:v);
    switch(k){
      case 'play':prime(c.play(a[0],a[1]));break;
      case 'playAdditive':prime(c.playAdditive(a[0],a[1]));break;
      case 'crossFade':c.crossFade(a[0],a[1]);break;
      case 'stop':c.stop(a[0]);break;
      case 'pause':c.pause(a[0]);break;
      case 'resume':c.resume(a[0]);break;
      case 'tick':api.tick(a[0]);break;
      case 'setCurrentTime':c.setCurrentTime(a[0],a[1]);break;
      case 'sample':c.sample(a[0]);break;
      case 'start':{
        const alreadyPlaying=c._animator&&c._animator.isPlaying;
        c.playOnLoad=a[0];api.start(c);
        if(sc.prime&&!alreadyPlaying&&c.currentClip)prime(c.getAnimationState(c.currentClip.name));
        break;
      }
      case 'suspend':api.suspend(c,a[0]);break;
      case 'wrap':state(a[0]).wrapMode=a[1];break;
      case 'delay':state(a[0]).delay=a[1];break;
      case 'speed':state(a[0]).speed=a[1];break;
      case 'repeat':state(a[0]).repeatCount=a[1];break;
      case 'range':state(a[0]).playbackRange={min:a[1],max:a[2]};break;
      case 'step':state(a[0]).step();break;
      case 'addClip':c.addClip(clips[a[0]],a[1]);break;
      case 'removeClip':c.removeClip(clips[a[0]],!!a[1]);break;
      case 'destroy':api.destroy(c);break;
    }
    cur.states=Object.keys(c._nameToState||{}).map(n=>{const s=c._nameToState[n];
      return [s.name,s.isPlaying,s.isPaused,R(s.time),R(s.weight)];});
    log.push(cur);
  }
  out.push(log);
}
fs.writeFileSync(output,JSON.stringify(out));
'''

PROGRAM = r'''
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using Grea;

static class Program
{
    static double R(double v) => Math.Floor(v * 1e6 + 0.5) / 1e6;
    static string Name(CreatorAnimationEvent e) => e == CreatorAnimationEvent.LastFrame ? "lastframe" : e.ToString().ToLowerInvariant();

    static int Main(string[] args)
    {
        var results = new List<object>();
        foreach (var sc in JsonDocument.Parse(File.ReadAllText(args[0])).RootElement.EnumerateArray())
        {
            var clips = sc.GetProperty("clips").EnumerateArray().Select(c => new CreatorAnimationClip {
                Name = c.GetProperty("name").GetString(), Duration = c.GetProperty("duration").GetDouble(),
                Speed = c.TryGetProperty("speed", out var sp) ? sp.GetDouble() : 1,
                WrapMode = c.GetProperty("wrapMode").GetInt32() }).ToList();
            int defaultIndex = sc.GetProperty("defaultClip").GetInt32();
            var log = new List<object>();
            Dictionary<string, List<object>> cur = null;
            bool enabled = true;
            bool prime = sc.TryGetProperty("prime", out var primeValue) && primeValue.GetBoolean();
            CreatorAnimationStates st = null;
            st = new CreatorAnimationStates(sc.GetProperty("family").GetString() == "38",
                clips.Take(sc.GetProperty("initialClips").GetInt32()), defaultIndex >= 0 ? clips[defaultIndex] : null,
                poses => cur["poses"].Add(poses.Select(p => new object[] { p.State.Clip.Name, R(p.Time), R(p.Weight) }).ToArray()),
                v => { cur["enabled"].Add(v); bool was = enabled; enabled = v;
                       if (was && !v) st.Suspend(true); if (!was && v) st.Suspend(false); },
                () => prime && enabled);
            st.Events += (e, s) => cur["events"].Add(new object[] { Name(e), s.Name });
            foreach (var op in sc.GetProperty("ops").EnumerateArray())
            {
                cur = new Dictionary<string, List<object>> { ["poses"] = new List<object>(), ["events"] = new List<object>(),
                                                             ["enabled"] = new List<object>() };
                var o = op.EnumerateArray().ToArray();
                string S(int i) => o.Length > i && o[i].ValueKind == JsonValueKind.String ? o[i].GetString() : null;
                double? D(int i) => o.Length > i && o[i].ValueKind == JsonValueKind.Number ? o[i].GetDouble() : (double?)null;
                bool B(int i) => o.Length > i && o[i].ValueKind == JsonValueKind.True;
                switch (o[0].GetString())
                {
                    case "play": st.Play(S(1), D(2)); break;
                    case "playAdditive": st.PlayAdditive(S(1), D(2)); break;
                    case "crossFade": st.CrossFade(S(1), D(2)); break;
                    case "stop": st.Stop(S(1)); break;
                    case "pause": st.Pause(S(1)); break;
                    case "resume": st.Resume(S(1)); break;
                    case "tick": if (enabled) st.Tick(D(1).Value); else st.Flush(); break;
                    case "setCurrentTime": st.SetCurrentTime(D(1).Value, S(2)); break;
                    case "sample": st.Sample(S(1)); break;
                    case "start": st.Start(B(1)); break;
                    case "suspend": st.Suspend(B(1)); break;
                    case "wrap": st.GetAnimationState(S(1)).WrapMode = (int)D(2).Value; break;
                    case "delay": st.GetAnimationState(S(1)).Delay = D(2).Value; break;
                    case "speed": st.GetAnimationState(S(1)).Speed = D(2).Value; break;
                    case "repeat": st.GetAnimationState(S(1)).RepeatCount = D(2).Value; break;
                    case "range": st.GetAnimationState(S(1)).SetPlaybackRange(D(2).Value, D(3).Value); break;
                    case "step": st.GetAnimationState(S(1)).Step(); break;
                    case "addClip": st.AddClip(clips[(int)D(1).Value], S(2)); break;
                    case "removeClip": st.RemoveClip(clips[(int)D(1).Value], B(2)); break;
                    case "destroy": st.Destroy(); break;
                }
                var entry = new Dictionary<string, object>();
                foreach (var kv in cur) entry[kv.Key] = kv.Value;
                entry["states"] = st.Registered.Select(s => new object[] { s.Name, s.IsPlaying, s.IsPaused, R(s.Time), R(s.Weight) }).ToArray();
                log.Add(entry);
            }
            results.Add(log);
        }
        File.WriteAllText(args[1], JsonSerializer.Serialize(results));
        return 0;
    }
}
'''


@unittest.skipUnless(shutil.which('dotnet') and shutil.which('node'), '.NET SDK and node required')
class AnimationStatesTests(unittest.TestCase):
    def test_native_playback_matches_the_source_runtime(self):
        scenarios = [dict(sc, clips=CLIPS) for sc in SCENARIOS]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'in.json').write_text(json.dumps(scenarios), encoding='utf-8')
            (root / 'harness.js').write_text(NODE, encoding='utf-8')
            subprocess.run(['node', str(root / 'harness.js'), str(TARGETS), str(root / 'in.json'),
                            str(root / 'js.json')], check=True)
            cs = root / 'cs'
            cs.mkdir()
            (cs / 'CreatorAnimationStates.cs').write_text(
                files('grea.development').joinpath('targets', 'CreatorAnimationStates.cs').read_text(encoding='utf-8'),
                encoding='utf-8')
            (cs / 'Program.cs').write_text(PROGRAM, encoding='utf-8')
            (cs / 'States.csproj').write_text(
                '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
                '<TargetFramework>net8.0</TargetFramework><LangVersion>9.0</LangVersion>'
                '<ImplicitUsings>disable</ImplicitUsings><Nullable>disable</Nullable></PropertyGroup></Project>',
                encoding='utf-8')
            built = subprocess.run(['dotnet', 'build', '-nologo', '-v', 'q', '-o', str(cs / 'out')], cwd=cs,
                                   capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, built.stdout[-3000:] + built.stderr[-2000:])
            subprocess.run(['dotnet', str(cs / 'out/States.dll'), str(root / 'in.json'), str(root / 'cs.json')],
                           check=True)
            expected = json.loads((root / 'js.json').read_text(encoding='utf-8'))
            actual = json.loads((root / 'cs.json').read_text(encoding='utf-8'))
            self.assertEqual([len(log) for log in actual], [len(sc['ops']) for sc in SCENARIOS])
            self.assertEqual([len(log) for log in expected], [len(sc['ops']) for sc in SCENARIOS])
            for index, (want, got) in enumerate(zip(expected, actual)):
                for step, (w, g) in enumerate(zip(want, got)):
                    op = SCENARIOS[index]['ops'][step]
                    self.assertEqual(g, w, f'scenario {index} step {step} {op}')
            # the scenarios exercise what they are meant to
            events = {e[0] for log in expected for entry in log for e in entry['events']}
            self.assertEqual(events, {'play', 'stop', 'pause', 'resume', 'lastframe', 'finished'})
            self.assertGreater(sum(len(entry['poses']) for log in expected for entry in log), 40)
            weights = {p[2] for entry in expected[2] for poses in entry['poses'] for p in poses}
            self.assertTrue(any(0 < w < 1 for w in weights))
            self.assertEqual(actual[3][0]['poses'], [[['a', 0, 1]]])
            self.assertEqual(actual[3][1]['poses'], [[['a', 0, 1]]])
            self.assertEqual(actual[3][3]['poses'], [[['b', 0.15, 1]]])
            self.assertFalse(actual[3][5]['poses'])  # Delayed additive play.


if __name__ == '__main__':
    unittest.main()
