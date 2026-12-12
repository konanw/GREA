import json
import struct
import subprocess
from copy import deepcopy
from pathlib import Path

import msgpack
import pytest

from grea.recovery.io import sha
from grea.recovery.pipeline import creator38_animation_clips, creator_animation_playback, creator_loadable_assets


def test_source_state_events_and_version_specific_controls(tmp_path):
    target=Path(creator_animation_playback.__file__).parents[1]/'targets'
    probe=tmp_path/'animation.cjs'
    probe.write_text("""
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const modules={},context={define:(name,f)=>{const m={};f(null,m);modules[name]=m.exports;},require:()=>{}};
for(const file of ['CreatorAnimationPlayback','Creator24Animation','Creator38Animation'])
    vm.runInNewContext(fs.readFileSync(process.argv[2]+'/'+file+'.js','utf8'),context);
for(const version of ['24','38']){
    const cc={Animation:function(){},AnimationClip:function(){}}, node={activeInHierarchy:true,isValid:true};
    const visual={tone:.4, legacy:7}, child={getComponent:type=>type==='Visual'?visual:null};
    node.getChildByName=name=>name==='child'?child:null;
    const events=[],poses=[],host={events:c=>{c.emit=(type,event,state)=>events.push([type,event,state]);},pose:(n,states)=>{assert.equal(n,node);poses.push(states);}};
    const runtime=modules['grea/creator-animation'](cc,host,modules['grea/creator'+version+'/animation']);
    const c=new cc.Animation(),a={name:'a',duration:1,wrapMode:1},b={name:'b',duration:2,wrapMode:2};c.node=node;
    a.curveData={paths:{child:{comps:{Visual:{
        tone:[{frame:.25,value:.5},{frame:.75,value:1}],
        legacy:[{frame:0,value:9,curve:'unknown'},{frame:1,value:10}],
    }}}, missing:{comps:{Visual:{tone:[{frame:0,value:9}]}}}}};
    runtime.attach(c,{clips:[a,b],defaultClip:a,playOnLoad:false});
    c.play();const first=c[version==='24'?'getAnimationState':'getState']('a');
    runtime.tick(0);assert.equal(events[0][2],first);assert.equal(events[0][0],'play');assert.equal(first.isPlaying,true);
    assert.equal(visual.tone,version==='24'?.5:.4);
    runtime.tick(.5);assert.equal(poses.at(-1)[0].time,.5);
    assert.equal(visual.tone,version==='24'?.75:.4);
    assert.equal(visual.legacy,7);
    if(version==='24'){
        c._init();const native=c._animator;assert.equal(native.target,node);
        c.setCurrentTime(.75,'a');assert.equal(poses.at(-1)[0].time,.75);
        assert.equal(visual.tone,1);
        const other=c.playAdditive('b',.75);assert.equal(other.time,.75);assert.equal(first.isPlaying,true);
        assert.equal(c.play('a'),first);assert.equal(other.isPlaying,false);assert.equal(c._animator,native);
        c.pause('a');runtime.tick(.2);assert.equal(first.isPaused,true);c.resume('a');
        assert.equal(c.hasAnimationState('none'),false);
    } else {
        const second=c.getState('b');c.crossFade('b',1);runtime.tick(.5);
        assert.equal(first.weight,.5);assert.equal(second.weight,.5);c.pause();runtime.tick(.4);
        assert.equal(second.weight,.5);c.resume();runtime.tick(.5);assert.equal(first.isPlaying,false);assert.equal(second.weight,1);
        c.removeState('b');assert.equal(c.getState('b'),null);c.addClip(b);c.play('a');
    }
    runtime.tick(0);runtime.tick(1.1);
    assert.equal(first.isPlaying,false);
    assert.ok(events.some(([name,event,s])=>name==='finished'&&name===event&&s===first));
    const range=version==='38';
    first.delay=.4;if(range)first.playbackRange={min:.25,max:.75};
    first.play();const before=poses.length;
    runtime.tick(.2);assert.equal(poses.length,before);runtime.tick(.2);
    assert.equal(first.time,range?.25:0);
    runtime.tick(.15);assert.equal(poses.at(-1)[0].time,range?.4:.15);
    first.wrapMode=22;first.setTime(range?1:1.25);
    const info=first.sample();assert.equal(info.direction,-1);assert.equal(info.time,range?.5:.75);
    if(range){assert.equal(first.length,1);assert.equal(first.current,.5);first.pause();assert.equal(first.isMotionless,true);}
    runtime.destroy(c);
}
""")
    subprocess.run(['node',str(probe),str(target)],check=True)


@pytest.mark.parametrize('version', (1, 2))
def test_published_clip_curve_and_chunk_bounds(version):
    encode = (lambda doc: json.dumps(doc).encode()) if version == 1 else msgpack.packb
    data = struct.pack('<BBIffIfIfB', 1, 1, 2, 0, 3, 0, 2, 2, 10, 1)
    empty = {'__type__': 'cc.animation.Channel', '_curve': {'__type__': 'cc.RealCurve', '_times': [], '_values': []}}
    curve = {'__type__': 'cc.RealCurve', 'bytes': {'ctor': 'Uint8Array', 'offset': 2, 'length': len(data)}}
    doc = [
        {'__type__': 'cc.AnimationClip', '_name': 'walk', '_duration': 3, '_tracks': [{'__id__': 1}]},
        {'__type__': 'cc.animation.VectorTrack', '_nComponents': 3, '_binding': {'path': {'_paths': [
            {'__type__': 'cc.animation.HierarchyPath', 'path': 'child'}, 'position']}},
         '_channels': [{'_curve': {'__id__': 2}}, empty, empty]}, curve,
    ]
    raw = encode(doc)
    body = raw + bytes((-len(raw)) % 8) + struct.pack('<I', len(data)+2) + b'xx' + data
    packed = struct.pack('<4sIII', b'CCON', version, len(body)+16, len(raw)) + body
    document, chunks = creator38_animation_clips.ccon(packed)
    track, = creator38_animation_clips.decode(document, chunks)['tracks']
    assert (track['path'], track['nativeProperty']) == ('child', 'm_LocalPosition.x')
    assert [(key['value'],key['interpolation']) for key in track['keys']] == [(2,'linear'),(10,'step')]
    with pytest.raises(ValueError, match='CCON header'):
        creator38_animation_clips.ccon(packed[:-1])
    document[2]['bytes']['length'] += 1
    with pytest.raises(ValueError, match='byte range'):
        creator38_animation_clips.decode(document, chunks)
    document[2] = {'__type__': 'cc.RealCurve','_times': [0], '_values': [{'__id__': 3}]}
    document.append({'value': 7, 'interpolationMode': 2})
    with pytest.raises(ValueError, match='unsupported RealCurve key'):
        creator38_animation_clips.decode(document, [])


def test_creator34_split_clip_uses_pinned_chunk_and_ignores_linear_tangent_weights(tmp_path):
    project=tmp_path/'UnityProject';(project/'Assets/Game/Scripts/SourcePackage/Unity').mkdir(parents=True)
    (project/'Assets/Game/Editor/Conversion').mkdir(parents=True)
    spool=tmp_path/'InputCache';spool.mkdir()
    # Creator stores both weights here even though linear interpolation ignores them.
    raw=struct.pack('<BBIffIfffIfff',1,1,2,0,1,0x50,2,1,1,0x50,6,1,1)
    digest=sha(raw);(spool/digest).write_bytes(raw)
    chunk_path='bundle/main/import/ab/clip.bin';document_path='bundle/main/import/ab/clip.json'
    row=dict(inputRoot='bundle',localPath='main/import/ab/clip.bin',path=chunk_path,sha256=digest)
    document_row=dict(inputRoot='bundle',localPath='main/import/ab/clip.json',path=document_path,sha256='a'*64)
    empty={'__type__':'cc.animation.Channel','_curve':{'__type__':'cc.RealCurve','_times':[],'_values':[]}}
    document=[
        {'__type__':'cc.AnimationClip','_name':'move','_duration':1,'sample':60,'speed':1,'wrapMode':1,'_tracks':[{'__id__':1}]},
        {'__type__':'cc.animation.VectorTrack','_nComponents':3,'_binding':{'path':{'_paths':['position']}},
         '_channels':[{'_curve':{'__id__':2}},empty,empty]},
        {'__type__':'cc.RealCurve','bytes':{'ctor':'Uint8Array','offset':0,'length':len(raw)}},
    ]
    payload=dict(chunk=dict(path=chunk_path,sha256=digest,bytes=len(raw)),
                 references=[dict(offset=0,length=len(raw),sha256=digest)])
    def asset(identity,body):
        return dict(kind='cc.AnimationClip',sourceId='main:'+identity,bundle='main',key=identity,
                    importPath=document_path,ccon=payload,document=dict(root=0,instances=body))
    slow=deepcopy(document);slow[0]['speed']=0.5
    invalid=deepcopy(document);invalid[0]['speed']=0
    source=dict(bundle='main',sourceRoots={'main':str(tmp_path/'InputTree')},sourceProfile='cocos-3.4.1-bundle',
                conversionBaseline='3.8',assets=[asset('clip',document),asset('slow',slow),asset('invalid',invalid)])
    report=creator_loadable_assets.install(project,source,[row,document_row],spool,[])
    entries=json.loads((project/report['index']).read_bytes())['entries'];entry,=(e for e in entries if e['uuid']=='clip')
    assert (entry['uuid'],entry['kind'],entry['storage'])==('clip','cc.AnimationClip','native')
    slower,=(e for e in entries if e['uuid']=='slow')
    assert slower['clipSpeedKnown'] is True and slower['clipSpeed']==0.5
    motion=json.loads((project/entry['path']).read_bytes());track,=motion['tracks']
    assert motion['sourceSha256']==digest and motion['sourceDocumentSha256']=='a'*64
    assert [(k['time'],k['value'],k['interpolation']) for k in track['keys']]==[(0,2,'linear'),(1,6,'linear')]
    assert report['pending']['cc.AnimationClip']==1
    assert 'playback timing' in report['animationClips38']['pending']['main:invalid']
    (spool/digest).write_bytes(raw+b'changed')
    with pytest.raises(ValueError,match='source clip chunk changed'):
        creator_loadable_assets.install(project,source,[row,document_row],spool,[])


def test_creator34_opacity_track_is_mapped_only_for_ui_opacity():
    curve={'__type__':'cc.RealCurve','_times':[0,1], '_values':[{'value':0},{'value':255}]}
    binding={'path':{'_paths':[{'__type__':'cc.animation.HierarchyPath','path':'child'},
                              {'__type__':'cc.animation.ComponentPath','component':'cc.UIOpacity'},'opacity']}}
    doc=[{'__type__':'cc.AnimationClip','_name':'fade','_duration':1,'speed':0.5,'_tracks':[{'__id__':1}]},
         {'__type__':'cc.animation.RealTrack','_binding':binding,'_channel':{'_curve':curve}}]
    motion=creator38_animation_clips.decode(doc,[]);track,=motion['tracks']
    assert motion['speedKnown'] and motion['speed']==0.5
    assert (track['path'],track['nativeType'],track['nativeProperty'])==('child','CanvasGroup','m_Alpha')
    assert [key['value'] for key in track['keys']]==[0,1]
    binding['path']['_paths'][1]['component']='cc.Sprite'
    with pytest.raises(ValueError,match='unsupported animation'):
        creator38_animation_clips.decode(doc,[])


def test_creator34_euler_animation_preserves_three_source_axes():
    def channel(first,last):
        return {'_curve':{'__type__':'cc.RealCurve','_times':[0,1],
                          '_values':[{'value':first},{'value':last}]}}
    doc=[{'__type__':'cc.AnimationClip','_name':'turn','_duration':1,'_tracks':[{'__id__':1}]},
         {'__type__':'cc.animation.VectorTrack','_nComponents':3,
          '_binding':{'path':{'_paths':[{'__type__':'cc.animation.HierarchyPath','path':'pivot'},'eulerAngles']}},
          '_channels':[channel(10,20),channel(30,40),channel(0,-360)]}]
    tracks=creator38_animation_clips.decode(doc,[])['tracks']
    assert [(t['path'],t['nativeType'],t['nativeProperty']) for t in tracks]==[
        ('pivot','NativeEulerAnimation','angles.x'),('pivot','NativeEulerAnimation','angles.y'),
        ('pivot','NativeEulerAnimation','angles.z')]
    assert [k['value'] for k in tracks[2]['keys']]==[0,-360]
    doc[1]['_channels'][0]['_curve']['_times']=[]
    doc[1]['_channels'][0]['_curve']['_values']=[]
    with pytest.raises(ValueError,match='incomplete animated Euler vector'):
        creator38_animation_clips.decode(doc,[])
