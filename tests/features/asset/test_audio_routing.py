import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from grea.features.asset import audio_routing as routing


def fixture(tmp_path):
    p=tmp_path/'source';p.mkdir()
    def write(name,data):
        f=p/name;f.parent.mkdir(parents=True,exist_ok=True);f.write_text(data, newline="\n");return f
    clip=write('Assets/Game/Content/Audio/Sfx/clip.wav','pcm');write(clip.relative_to(p).as_posix()+'.meta','guid: '+'1'*32)
    mixer=write('Assets/Game/Content/Audio/Mixers/Main.mixer','native mixer');write(mixer.relative_to(p).as_posix()+'.meta','guid: '+'2'*32)
    write('ProjectSettings/ProjectVersion.txt','m_EditorVersion: 6000.7.1f1\n')
    audio=write('audio.json',json.dumps({'records':[dict(identity='cab:1',target=clip.relative_to(p).as_posix(),sha256=routing.digest(clip))]}))
    mix=write('mixer.json',json.dumps(dict(target=mixer.relative_to(p).as_posix(),sha256=routing.digest(mixer),verified=dict(groups=[dict(groupId='master',name='Master',fileId=1,children=['music']),dict(groupId='music',name='Music',fileId=2,children=[])]))))
    evidence=write('evidence.json','source evidence')
    setting=dict(key='music',Volume=dict(x=1,y=1),MiniGameVolume=dict(x=1,y=1),Pitch=dict(x=1,y=1),PlayMode=0,ClipPaths=[dict(Path='Media/music',Weight=1,Volume=1),dict(Path='',Weight=0,Volume=0)],MixerGroup=2,EndPauseTime=0,MaxPlayNumOnce=1,FadeOutTime=0,FadeInTime=0,AudioLevel=0)
    spec=write('spec.json',json.dumps(dict(schemaVersion=1,clips=[dict(key='Media/music',identity='cab:1')],routes=[{'enum':2,'path':'Music'}],settings=[setting],evidence=[dict(path='evidence.json',sha256=routing.digest(evidence))])))
    return SimpleNamespace(project=str(p),audio_plan=str(audio),expected_audio_plan=routing.digest(audio),mixer_plan=str(mix),expected_mixer_plan=routing.digest(mix),spec=str(spec),expected_spec=routing.digest(spec),output=str(tmp_path/'out'))


def test_keys_empty_slots_and_original_json_values_survive(tmp_path):
    args=fixture(tmp_path);result=routing.prepare(args)
    assert result['settings']==1 and result['emptySlots']==[dict(key='music',index=1)]
    out=Path(result['project']);plan=json.loads(Path(result['report']).read_text())
    assert plan['routes'][0]['fileId']==2 and plan['routes'][0]['fullPath']=='Master/Music'
    spec=json.loads(Path(args.spec).read_text())
    assert json.loads((out/routing.CONFIG).read_text())['settings']==spec['settings']
    # Independent copied assets must not change when the source changes.
    Path(args.project,plan['clips'][0]['target']).write_text('new pcm')
    assert (out/plan['clips'][0]['target']).read_text()=='pcm'
    assert 'BindSelected' in (out/routing.SERVICE).read_text()


@pytest.mark.parametrize('change',['missing-clip','missing-route','evidence-drift','duplicate-key','inverted-range'])
def test_bad_binding_rejected_before_output(tmp_path,change):
    args=fixture(tmp_path);spec=Path(args.spec);d=json.loads(spec.read_text())
    if change=='missing-clip':d['settings'][0]['ClipPaths'][0]['Path']='missing'
    if change=='missing-route':d['settings'][0]['MixerGroup']=77
    if change=='evidence-drift':Path(args.project,'evidence.json').write_text('changed')
    if change=='duplicate-key':d['clips'].append(d['clips'][0])
    if change=='inverted-range':d['settings'][0]['Pitch']={'x':2,'y':1}
    spec.write_text(json.dumps(d));args.expected_spec=routing.digest(spec)
    with pytest.raises(ValueError):routing.prepare(args)
    assert not Path(args.output).exists()


def test_cyclic_and_duplicate_mixer_routes_rejected():
    with pytest.raises(ValueError,match='Cyclic'):
        routing.group_paths([dict(groupId='a',name='A',children=['b']),dict(groupId='b',name='B',children=['a'])])


def test_failed_native_run_removes_only_owned_probe(tmp_path,monkeypatch):
    prepared=routing.prepare(fixture(tmp_path));project=Path(prepared['project'])
    editor=tmp_path/'Editor';editor.write_text('controlled test executable')
    args=SimpleNamespace(project=str(project),unity_editor=str(editor),plan=prepared['report'],
        expected_plan=routing.digest(Path(prepared['report'])),output=str(tmp_path/'native'),phase='import',budget_seconds=30)
    def run(command,**kwargs):
        assert '-batchmode' in command and '-nographics' not in command
        assert (project/'Assets/Game/Editor/Validators/AudioRoutingReadback.cs').exists()
        return SimpleNamespace(returncode=1)
    monkeypatch.setattr(routing.subprocess,'run',run)
    with pytest.raises(ValueError,match='Native routing verification failed'):routing.verify(args)
    assert not (project/'Assets/Game/Editor').exists()
    assert (project/routing.CONFIG).exists()
    assert Path(args.output,'plan.json').exists()
