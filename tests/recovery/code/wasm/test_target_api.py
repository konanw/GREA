import copy,hashlib,struct
from types import SimpleNamespace
import pytest
from grea.recovery.code.wasm.target_api import load
from grea.recovery.code.wasm.wasm_state_ir import lower


def fixture(tmp_path):
    proof=tmp_path/'review';proof.write_text('Pinned target API review and artifact identity')
    pins=[dict(path='review',sha256=hashlib.sha256(proof.read_bytes()).hexdigest())]
    raw=bytearray(280);struct.pack_into('<II',raw,8+10*8,256,24)
    struct.pack_into('<i',raw,264,1);struct.pack_into('<i',raw,276,2)
    md=dict(types=[dict(fieldStart=0,fieldCount=1)],fields=[dict(name='oldField',typeIndex=1)],methods=[dict(declaringType=0,name='Legacy',genericContainerIndex=-1,parameterStart=0,parameterCount=2,returnTypeIndex=1,flags=6)])
    resolver=SimpleNamespace(registered_type=lambda i:dict(name={1:'int',2:'bool'}[i]))
    method=dict(metadataMethodIndex=0,declaringTypeIndex=0,name='Legacy',parameters=['int','bool'],result='int',expression='{receiver}.Current({arg0})',evidence=pins)
    field=dict(metadataFieldIndex=0,declaringTypeIndex=0,name='oldField',type='int',targetMember='CurrentField',evidence=pins)
    return raw,md,resolver,dict(targetApiBindings=dict(methods=[method],fields=[field]))


def test_reviewed_target_adapter_preserves_source_call_accounting(tmp_path):
    raw,md,resolver,spec=fixture(tmp_path);call,fields=load(spec,tmp_path,raw,md,resolver)
    assert fields[0]['targetMember']=='CurrentField'and fields[0]['proof']['compatibilityOnly']
    integer=dict(identity='int',storage='int',type='int');boolean=dict(identity='bool',storage='bool',type='bool')
    target=dict(metadataMethodIndex=0,name='Legacy',owner='Owner',static=False,parameters=[integer,boolean],result=integer,evidence={})
    result=lower(bytes.fromhex('00200041054101410010070b'),{},[],integer,calls={('direct',7,0):target},target_api=call)
    assert '(this).Current((unchecked((int)(5))))'in result['source']
    assert result['dependenciesNotClaimedRestored']==[0]and 'target-api-call'in str(result['stateIR'])


@pytest.mark.parametrize('change',['source-name','signature','expression','repeated','reorder','selected','field','pin'])
def test_target_adapter_refuses_ambiguous_or_changed_contracts(tmp_path,change):
    raw,md,resolver,spec=fixture(tmp_path);spec=copy.deepcopy(spec);m=spec['targetApiBindings']['methods'][0]
    if change=='source-name':m['name']='Other'
    if change=='signature':m['parameters']=['long','bool']
    if change=='expression':m['expression']='{receiver}.Current({unknown})'
    if change=='repeated':m['expression']='{receiver}.Current({arg0}+{arg0})'
    if change=='reorder':m['expression']='{receiver}.Current({arg1},{arg0})'
    if change=='selected':spec['methods']=[0]
    if change=='field':spec['targetApiBindings']['fields'][0]['type']='float'
    if change=='pin':(tmp_path/'review').write_text('changed')
    with pytest.raises(ValueError):load(spec,tmp_path,raw,md,resolver)


def test_a_call_to_a_member_the_target_lacks_is_refused_at_the_call(tmp_path):
    integer=dict(identity='int',storage='int',type='int');boolean=dict(identity='bool',storage='bool',type='bool')
    target=dict(metadataMethodIndex=0,name='Legacy',owner='Owner',static=False,parameters=[integer,boolean],result=integer,evidence={})
    body=bytes.fromhex('00200041054101410010070b');reason='Target source for Vendor.Owner does not declare method Legacy'
    lacking=lambda index:reason if index==0 else None
    assert lower(body,{},[],integer,calls={('direct',7,0):target},target_unavailable=lambda index:None)['dependenciesNotClaimedRestored']==[0]
    with pytest.raises(ValueError,match=reason):lower(body,{},[],integer,calls={('direct',7,0):target},target_unavailable=lacking)
    diagnosed=lower(body,{},[],integer,calls={('direct',7,0):target},target_unavailable=lacking,diagnostic=True)
    assert [b['reason']for b in diagnosed['blockers']]==[reason]and diagnosed['blockers'][0]['instruction']is not None
