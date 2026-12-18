import hashlib
import json
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest
from grea.features.asset import prepare_audio, verify_audio
from grea.recovery.layout import LayoutPlanner


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def preparation(tmp_path):
    source=tmp_path/'source';source.mkdir()
    payload=source/'sound.m4a';payload.write_bytes(b'encoded audio')
    receipt=tmp_path/'receipt.json'
    receipt.write_text(json.dumps(dict(records=[dict(identity='cab:1',name='voice_hello',target='sound.m4a',
        sha256=digest(payload),channels=2,frequency=48000,length=1)],failures=[])))
    decoder=tmp_path/'ffmpeg';decoder.write_bytes(b'fixed decoder')
    return SimpleNamespace(source=str(source),receipt=str(receipt),expected_receipt=digest(receipt),
        ffmpeg=str(decoder),expected_ffmpeg=digest(decoder),editor_version='6000.7.1f1',output=str(tmp_path/'out'))


def test_preparation_preserves_source_and_checks_pcm_format(tmp_path,monkeypatch):
    args=preparation(tmp_path)
    def run(cmd,**kwargs):
        assert cmd[cmd.index('-c:a')+1]=='pcm_s16le'
        with wave.open(cmd[-1],'wb') as w:
            w.setnchannels(2);w.setsampwidth(2);w.setframerate(48000);w.writeframes(b'\0'*192000)
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(prepare_audio.subprocess,'run',run)
    result=prepare_audio.prepare(args)
    plan=json.loads(Path(result['report']).read_text())
    row=plan['records'][0]
    assert row['samples']==48000 and row['decodedLength']==1
    assert row['target']=='Assets/Game/Content/Audio/Voice/Common/voice_hello.wav'
    assert Path(args.source,'sound.m4a').read_bytes()==b'encoded audio'
    assert row['sourcePayloadSha256']!=row['sha256']


def test_changed_payload_stops_before_creating_candidate(tmp_path):
    args=preparation(tmp_path)
    Path(args.source,'sound.m4a').write_bytes(b'changed')
    with pytest.raises(ValueError,match='changed audio'):
        prepare_audio.prepare(args)
    assert not Path(args.output).exists()


def test_wrong_decoded_channel_count_is_not_success(tmp_path,monkeypatch):
    args=preparation(tmp_path)
    def run(cmd,**kwargs):
        with wave.open(cmd[-1],'wb') as w:
            w.setnchannels(1);w.setsampwidth(2);w.setframerate(48000);w.writeframes(b'\0'*96000)
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(prepare_audio.subprocess,'run',run)
    with pytest.raises(ValueError,match='PCM format differs'):
        prepare_audio.prepare(args)
    assert not Path(args.output,'audio-plan.json').exists()


def native_args(tmp_path):
    p=tmp_path/'Unity';(p/'ProjectSettings').mkdir(parents=True)
    (p/'ProjectSettings/ProjectVersion.txt').write_text('m_EditorVersion: 6000.7.1f1')
    (p/'Assets').mkdir();audio=p/'Assets/test.wav';audio.write_bytes(b'wave')
    plan=tmp_path/'plan.json';plan.write_text(json.dumps(dict(records=[dict(target='Assets/test.wav',sha256=digest(audio))])))
    editor=tmp_path/'UnityEditor';editor.write_text('editor')
    return SimpleNamespace(project=str(p),unity_editor=str(editor),plan=str(plan),expected_plan=digest(plan),
        budget_seconds=60,phase='cold',mixer=None,output=str(tmp_path/'native'))


def test_native_failure_keeps_log_and_removes_owned_probe(tmp_path,monkeypatch):
    args=native_args(tmp_path)
    def run(cmd,**kwargs):
        kwargs['stdout'].write(b'failed native process')
        return SimpleNamespace(returncode=1)
    monkeypatch.setattr(verify_audio.subprocess,'run',run)
    with pytest.raises(ValueError,match='Unity exited 1'):
        verify_audio.verify(args)
    assert Path(args.output,'process.log').read_bytes()==b'failed native process'
    assert not Path(args.project,'Assets/Game').exists()
    assert Path(args.project,'Assets/test.wav').read_bytes()==b'wave'


def test_native_rejects_incomplete_success_report(tmp_path,monkeypatch):
    args=native_args(tmp_path)
    def run(cmd,**kwargs):
        Path(kwargs['env']['GREA_AUDIO_OUT'],'audio-native.json').write_text(json.dumps(dict(rows=[],failures=0)))
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(verify_audio.subprocess,'run',run)
    with pytest.raises(ValueError,match='Empty or failing'):
        verify_audio.verify(args)


def test_mixer_has_standard_audio_path():
    assert LayoutPlanner('unity').path('source:1','AudioMixer','.mixer',metadata={'sourceName':'AudioMix'})=='Assets/Game/Content/Audio/Mixers/Common/AudioMix.mixer'
