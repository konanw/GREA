"""Local array element identities come from TypeInfo, independent of batch order."""
import hashlib,json,struct
from pathlib import Path
import pytest
from grea.recovery.code.wasm.method_fragments import prepare
from recovery.code.wasm.test_state_fragments import fixture
from recovery.test_wasm_code_sources import section, uleb


@pytest.mark.parametrize('selection',[[2],[0,2],[2,0]])
@pytest.mark.parametrize('wrong_element',[False,True])
def test_array_typeinfo_binds_elements_without_a_field_or_parameter(tmp_path,selection,wrong_element):
    spec,args=fixture(tmp_path)
    from grea.recovery.code.wasm.wasm_code_sources import _u32
    p=tmp_path/'module';raw=p.read_bytes();memory=bytearray(raw[-512:])
    struct.pack_into('<I',memory,32+24,5);struct.pack_into('<I',memory,144,288)
    struct.pack_into('<II',memory,288,280 if wrong_element else 256,29<<16|6)
    struct.pack_into('<I',memory,480,0x20000009)
    bodies=[bytes.fromhex(v)for v in ['0020002802080b','00200020013602080b','01017f41e00328020041021003210220022000360210200020023602080b','0020000b']]
    result=bytearray(raw[:8]);cursor=8
    while cursor<len(raw):
        kind=raw[cursor];size,at=_u32(raw,cursor+1,len(raw));end=at+size;payload=raw[at:end]
        if kind==1:payload=b'\4'+payload[1:]+bytes.fromhex('60027f7f017f')
        if kind==3:payload=bytes([4,0,1,2,3])
        if kind==10:payload=b'\4'+b''.join(uleb(len(b))+b for b in bodies)
        if kind==11:payload=b'\1\0\x41\0\x0b'+uleb(len(memory))+memory
        result.extend(section(kind,payload));cursor=end
    p.write_bytes(result);spec['segments'][0]['sha256']=hashlib.sha256(result).hexdigest();segment=spec['segments'][0]['sha256']
    review=tmp_path/'array-review';review.write_text('Synthetic array helper; pinned ABI and bytes, no original game execution.')
    spec['allocatorBindings']=[dict(kind='array',moduleSha256=segment,dispatch=dict(kind='direct',index=3,typeIndex=0),sourceHelper=dict(segmentSha256=segment,functionIndex=3,sha256=hashlib.sha256(bodies[3]).hexdigest()),reviewedEvidence=dict(path=str(review),sha256=hashlib.sha256(review.read_bytes()).hexdigest()))]
    spec['methods']=selection;report=json.loads(Path(prepare(args())['report']).read_text());method=next((m for m in report['methods']if m['metadataMethodIndex']==2),None)
    if wrong_element:assert method is None
    else:
        assert method and not report['blockedMethods']
        assert 'new Example.Node['in method['source']and '[0] = this;'in method['source']
        assert any(o['kind']=='array-allocation'and o['type']=='Example.Node[]'for o in method['stateIR']['operations'])
