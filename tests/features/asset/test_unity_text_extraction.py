import hashlib
import json
from types import SimpleNamespace

import pytest
from grea.features.asset.unity_text import classify, extract


@pytest.mark.parametrize('payload,kind,suffix',[(b'','empty','.bytes'),(b'\xef\xbb\xbf','whitespace','.txt'),
    (b'[]','empty-json','.json'),(b'{"value":1}','json','.json'),(b'hello','utf8-text','.txt'),
    (b'\xff\x00','binary','.bytes')])
def test_classification_does_not_discard_empty_or_binary(payload,kind,suffix):
    assert classify(payload)[:2]==(kind,suffix)


def test_local_addresses_do_not_resolve_preload_dependencies(tmp_path,monkeypatch):
    import UnityPy
    file=tmp_path/'source.ab';file.write_bytes(b'fixed')
    manifest=tmp_path/'manifest.json'
    manifest.write_text(json.dumps(dict(schemaVersion=1,files=[dict(path=str(file),bytes=5,sha256=hashlib.sha256(b'fixed').hexdigest())])))
    serialized=SimpleNamespace(name='CAB-TEST',externals=[])
    pointer=SimpleNamespace(m_FileID=0,path_id=42)
    serialized.container=SimpleNamespace(container=[('assets/config/test.bytes',SimpleNamespace(asset=pointer))])
    item=SimpleNamespace(m_Name='BinaryConfig',m_Script='\udcff\x00')
    obj=SimpleNamespace(type=SimpleNamespace(name='TextAsset'),assets_file=serialized,path_id=42,
        get_raw_data=lambda:b'raw serialized object',read=lambda:item)
    class Environment:
        assets=[serialized]
        objects=[obj]
        @property
        def container(self):
            raise AssertionError('Must not trigger dependency scanning')
    monkeypatch.setattr(UnityPy,'load',lambda raw:Environment())
    result=extract(SimpleNamespace(manifest=str(manifest),expected_manifest=hashlib.sha256(manifest.read_bytes()).hexdigest(),output=str(tmp_path/'out')))
    data=json.loads((tmp_path/'out/text-extraction.json').read_text());row=data['records'][0]
    assert result['exported']==1 and result['failures']==0
    assert row['addresses']==['assets/config/test.bytes']
    assert row['classification']=='binary'
    assert (tmp_path/'out'/row['target']).read_bytes()==b'\xff\x00'
