import copy
import pytest
from grea.recovery.code.wasm.method_declarations import validate


def source():
    sig='public abstract int Read();'
    md=dict(types=[dict(index=0,methodStart=0,methodCount=1)],qualifiedNames={0:'N.I'},methods=[dict(index=0,name='Read',flags=0x446,token='0x06000001')])
    dump='// Namespace: N\npublic interface I // TypeDefIndex: 0\n{\n// RVA: -1 Offset: -1\n'+sig+'\n}\n'
    row=dict(type='N.I',typeIndex=0,abstractDeclarations=[dict(metadataMethodIndex=0,token='0x06000001',signature=sig)])
    return md,dump,row


def test_bodyless_contract_joins_source_identity_and_never_accepts_concrete_body():
    md,dump,row=source();validate(md,dump,row)
    for patch in [dict(token='0x06000002'),dict(signature='public abstract bool Read();'),dict(metadataMethodIndex=1),dict(type='N.Other')]:
        bad=copy.deepcopy(row);bad['abstractDeclarations'][0].update(patch)
        with pytest.raises(ValueError):validate(md,dump,bad)
    md['methods'][0]['flags']=6
    with pytest.raises(ValueError,match='identity differs'):validate(md,dump,row)


def test_duplicate_or_wrong_source_owner_is_rejected():
    md,dump,row=source();bad=copy.deepcopy(row);bad['abstractDeclarations']*=2
    with pytest.raises(ValueError,match='Distinct bounded'):validate(md,dump,bad)
    with pytest.raises(ValueError,match='owner differs'):validate(md,dump,dict(row,type='N.Other'))
