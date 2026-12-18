import argparse,hashlib,json,subprocess
from pathlib import Path
import pytest
from grea.features.code import native_validation as mod
from grea.kernel.unity_version import PROJECT_VERSION_TEXT


def request(tmp_path):
    project=tmp_path/'Unity';(project/'ProjectSettings').mkdir(parents=True);(project/'ProjectSettings/ProjectVersion.txt').write_text(PROJECT_VERSION_TEXT);(project/'Assets/Game/Editor').mkdir(parents=True);(project/'Assets/Game/Scripts').mkdir();(project/'Assets/Game/Scripts/Owner.cs').write_text('class Owner {}');editor=tmp_path/'UnityEditor';editor.write_text('fake');fixture=tmp_path/'Probe.cs';fixture.write_text('class Probe {}');pin=lambda p:dict(path=str(p),sha256=hashlib.sha256(p.read_bytes()).hexdigest());spec=dict(schemaVersion=1,editor=pin(editor),executeMethod='Probe.Run',fixtures=[dict(source=pin(fixture),asset='Assets/Game/Editor/Probe.cs')],expectedResult=dict(passed=True,playMode=True));p=tmp_path/'request.json';p.write_text(json.dumps(spec));return project,spec,p


def arguments(tmp_path,project,p):return argparse.Namespace(project=str(project),manifest=str(p),expected_manifest=hashlib.sha256(p.read_bytes()).hexdigest(),output=str(tmp_path/'result'))


@pytest.mark.parametrize('outcome',['success','timeout','source-drift','new-source','bad-result','failed-result'])
def test_run_waits_for_exit_freezes_fixture_and_never_counts_compile_only(tmp_path,monkeypatch,outcome):
    project,spec,p=request(tmp_path);events=[]
    class Process:
        def __init__(self,command,env,**kwargs):
            self.done=False;self.killed=False;self.out=Path(env['GREA_VALIDATION_OUTPUT']);assert(project/'Assets/Game/Editor/Probe.cs').exists();events.append('start')
        def wait(self,timeout=None):
            assert(project/'Assets/Game/Editor/Probe.cs').exists();events.append('wait')
            if outcome=='timeout'and not self.killed:raise subprocess.TimeoutExpired('Unity',timeout)
            if outcome=='source-drift':(project/'Assets/Game/Scripts/Owner.cs').write_text('changed')
            if outcome=='new-source':(project/'Assets/Game/Scripts/Unexpected.cs').write_text('changed')
            (self.out/'result.json').write_text('invalid'if outcome=='bad-result'else json.dumps(dict(passed=outcome!='failed-result',playMode=True)));self.done=True;return -9 if self.killed else 0
        def poll(self):return 0 if self.done else None
        def kill(self):self.killed=True;events.append('kill')
    monkeypatch.setattr(mod.subprocess,'Popen',Process);monkeypatch.setattr(mod,'native_lock',lambda p:None)
    result=mod.run(arguments(tmp_path,project,p));assert result['passed']==(outcome=='success');assert result['process']['processExited'];assert not(project/'Assets/Game/Editor/Probe.cs').exists();assert(tmp_path/'result/fixtures/00-Probe.cs').read_bytes()==(tmp_path/'Probe.cs').read_bytes()
    if outcome=='timeout':assert events==['start','wait','kill','wait']


@pytest.mark.parametrize('invalid',['occupied','pin','input-traversal','protected-traversal'])
def test_refuse_invalid_fixture_before_launch(tmp_path,monkeypatch,invalid):
    project,spec,p=request(tmp_path)
    if invalid=='occupied':(project/'Assets/Game/Editor/Probe.cs').write_text('existing')
    elif invalid=='pin':spec['fixtures'][0]['source']['sha256']='0'*64
    elif invalid=='input-traversal':spec['inputs']=[dict(name='../escape',source=spec['editor'])]
    else:spec['protectedFiles']=[dict(asset='../escape',sha256='0'*64)]
    p.write_text(json.dumps(spec));monkeypatch.setattr(mod.subprocess,'Popen',lambda *a,**kw:pytest.fail('must not launch'))
    with pytest.raises(ValueError):mod.run(arguments(tmp_path,project,p))
    assert not(tmp_path/'result').exists()
