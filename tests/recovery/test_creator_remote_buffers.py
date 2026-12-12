import json
from pathlib import Path

import pytest

from grea.recovery.assets import json_frame
from grea.recovery.inputs import input_set
from grea.recovery.io import sha
from grea.recovery.pipeline.package import convert_package
from grea.recovery.sources.compiled import ParseError
from .test_cocos38 import fixture38


URL = 'https://example.invalid/config/guide.bin?v=1'


def remote_fixture(root):
    source = root/'source'; fixture38(source)
    engine=source/'cocos-js/engine.js';engine.parent.mkdir()
    engine.write_text('System.register("engine",[],function(e){return {execute:function(){}};});')
    script=source/'entry.js'
    script.write_text('System.register("entry",[],function(e){return {execute:function(){}};});System.import("entry");')
    remote=root/'remote';remote.mkdir()
    frame=dict(codec=json_frame.CODEC,mask=17,trailerHex='00',bundle='main',additionalBundles=['remote'],logicalPrefix='config/',
               evidence=[dict(path='source/entry.js',sha256=sha(script.read_bytes()))])
    raw=json_frame.encode(b'{"1":{"step":2}}',frame)
    (remote/'guide.bin').write_bytes(raw)
    item=dict(url=URL,sourcePath='remote/guide.bin',sha256=sha(raw),kind='cc.BufferAsset',logicalKey='config/guide')
    data=dict(schemaVersion=1,sourceProfile='cocos-3.8.7-bundle',inputs=[dict(id='source',path=str(source)),dict(id='remote',path=str(remote))],
              configJsonFrame=frame,remoteAssets=[item])
    path=root/'inputs.json';path.write_text(json.dumps(data))
    return path,data,raw


def test_remote_buffer_identity_is_pinned_and_rejects_unsafe_or_changed_input(tmp_path):
    path,data,raw=remote_fixture(tmp_path)
    result=input_set(path)
    assert result['remoteAssets'][0]['sha256']==sha(raw)
    original=data['remoteAssets'][0]
    for changed in [dict(original,url='https://user:' + 'secret@example.invalid/a.bin'),
                    dict(original,sourcePath='remote/../guide.bin'),dict(original,sha256='0'*64),
                    dict(original,url='https://example.invalid/config/a.png')]:
        path.write_text(json.dumps(dict(data,remoteAssets=[changed])))
        with pytest.raises(ParseError):input_set(path)
    path.write_text(json.dumps(dict(data,remoteAssets=[original,original])))
    with pytest.raises(ParseError,match='INPUT_REMOTE_DUPLICATE'):input_set(path)
    path.write_text(json.dumps(data));(tmp_path/'remote/guide.bin').write_bytes(raw+b'changed')
    with pytest.raises(ParseError,match='INPUT_REMOTE_CHANGED'):input_set(path)


def test_explicit_remote_buffer_exports_source_config_and_runtime_catalog(tmp_path):
    path,data,raw=remote_fixture(tmp_path)
    out=tmp_path/'candidate';result=convert_package(None,'unity6',out,input_set_path=path,offline=True)
    assert result['completed']
    project=out/'UnityProject';mapping=json.loads((project/'Analysis/Mappings/config.json').read_bytes())
    pack,=(p for p in mapping['packs'] if p['sourceId']=='remote:guide.bin')
    assert pack['status']=='json_exported' and pack['byteExactRoundtrip']
    assert json.loads((project/pack['tables'][0]['path']).read_bytes())=={'1':{'step':2}}
    catalog=json.loads((project/'Assets/Game/Content/Config/ResourcePackages/PackageSettings.json').read_bytes())
    resource='Assets/Game/Content/Data/Remote/guide.bin.bytes'
    assert catalog['remoteBuffers']=={URL:resource}
    assert (project/resource).read_bytes()==raw
    report=json.loads((project/'Analysis/Code/Creator/bundle-cache.json').read_bytes())
    assert report['remoteBufferSources']==[dict(url=URL,sourcePath='remote/guide.bin',sha256=sha(raw),kind='cc.BufferAsset')]
    ledger=json.loads((project/'Analysis/Ledger/resource-ledger.json').read_bytes())
    entry,=(r for r in ledger['files'] if r['path']=='remote/guide.bin')
    assert entry['disposition']=='structured_candidate' and entry['configurationExports']==[pack['tables'][0]['path']]


def test_additional_acquisition_preserves_prior_remote_identity_and_config_frame(tmp_path,monkeypatch):
    import io
    from grea.recovery.pipeline import acquisition

    path,data,_=remote_fixture(tmp_path);selection=input_set(path)
    manifest=tmp_path/'downloads.json';manifest.write_text(json.dumps([dict(url='https://example.invalid/other',path='other.bin')]))
    class Response(io.BytesIO):
        status=200
    class Opener:
        def open(self,request,timeout):return Response(b'additional source bytes')
    monkeypatch.setattr(acquisition,'build_opener',lambda *args,**kwargs:Opener())
    result=acquisition.acquire(acquisition.prepare(manifest,tmp_path/'acquired',selection))
    derived=input_set(result['inputSet'])
    assert derived['configJsonFrame']==data['configJsonFrame']
    assert derived['remoteAssets']==selection['remoteAssets']
