import hashlib
import json
import struct
from pathlib import Path
import pytest
from grea.recovery.code.wasm.method_fragments import prepare
from grea.recovery.code.wasm.wasm_state_ir import lower
from recovery.code.wasm.test_state_fragments import fixture
from recovery.test_wasm_code_sources import section


def test_direct_call_uses_original_base_when_derived_class_hides_member():
    target=dict(name='Refresh',owner='Parent',static=False,parameters=[],result=dict(identity='void',storage='void'),
                metadataMethodIndex=13,receiverIdentity='owner',receiverTypeIndex=1,directBaseMember=True,evidence={})
    result=lower(bytes.fromhex('002000410010030b'),{},[],target['result'],object_abi=True,owner_index=2,
                 calls={('direct',3,0):target},receiver_compatible=lambda derived,base:(derived,base)==(2,1))
    assert result['source']=='base.@Refresh();'
    assert any(op['kind']=='direct-base-member' for op in result['stateIR']['operations'])


@pytest.mark.parametrize('external',[True,False])
def test_only_pinvoke_gaps_report_the_actual_qualified_import_and_abi(tmp_path,external):
    spec,args=fixture(tmp_path,setter_body='0020002001200210000b')
    source=tmp_path/'module'
    # One memory import and one function import. Only the latter increases the function index.
    imports=b'\x02\x01h\x01m\x02\x00\x01\x01h\x01x\x00\x01'
    data=source.read_bytes().replace(section(3,b'\3\0\1\2'),section(2,imports)+section(3,b'\3\0\1\2'))
    data=data.replace(section(5,b'\1\0\1'),b'')
    data=data.replace(section(9,bytes.fromhex('010041000b03000102')),section(9,bytes.fromhex('010041000b03010203')))
    source.write_bytes(data);spec['segments'][0]['sha256']=hashlib.sha256(data).hexdigest()
    if external:
        metadata=tmp_path/'metadata';raw=bytearray(metadata.read_bytes())
        start=struct.unpack_from('<I',raw,8+5*8)[0]
        struct.pack_into('<H',raw,start+32+24,0x2006)
        metadata.write_bytes(raw);spec['metadata']['sha256']=hashlib.sha256(raw).hexdigest()
    spec['methods']=[1]
    report=json.loads(Path(prepare(args())['report']).read_text())
    [row]=report['blockedMethods']
    assert row['metadataMethodIndex']==1 and not report['methods']
    if external:
        assert row['reason']=='External wrapper requires a source-bound host implementation'
        assert row['externalCalls']==dict(wrapperFunctionIndex=2,slot=1,directImports=[
            dict(module='h',name='x',functionIndex=0,typeIndex=1,signature=dict(params=[127]*3,results=[]),instruction=3)])
    else:
        assert 'externalCalls' not in row
