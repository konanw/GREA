import hashlib,json
import pytest
from grea.recovery.code.wasm.source_adapter import expand


def test_reusable_source_adapter_is_pinned_to_ordered_source_and_no_implicit_override(tmp_path):
    source=dict(metadata=dict(path='metadata',sha256='a'*64),dump=dict(path='dump',sha256='b'*64),segments=[dict(path='s1',sha256='c'*64),dict(path='s0',sha256='d'*64)])
    profile=dict(schemaVersion=1,abi='il2cpp-wasm32-v29',source=source,bindings=dict(metadataRegistrationAddress=17));p=tmp_path/'adapter.json';p.write_text(json.dumps(profile));spec=dict(source,sourceAdapter=dict(path='adapter.json',sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
    assert expand(spec,tmp_path)['metadataRegistrationAddress']==17 and 'metadataRegistrationAddress'not in spec
    with pytest.raises(ValueError,match='Conflicting'):expand(dict(spec,metadataRegistrationAddress=99),tmp_path)
    with pytest.raises(ValueError,match='another'):expand(dict(spec,segments=list(reversed(source['segments']))),tmp_path)
    p.write_text('{}')
    with pytest.raises(ValueError,match='fingerprint'):expand(spec,tmp_path)
