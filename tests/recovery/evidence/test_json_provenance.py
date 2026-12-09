from grea.recovery.evidence.json_provenance import link_tables, resolve
import pytest


def test_pointer_requires_matching_pack_and_resolves_source_id():
    table=dict(sourceId='pack',table='Rewards',packSha256='source',value={'1':{'amount':4}})
    documents=[dict(path='Config.json',value=dict(sourceSha256='source',rows=[
        dict(sourcePointer='/Rewards/1'),dict(sourcePointer='/Rewards/2')]))]
    result=link_tables([table],documents)[0]
    assert len(result['declaredRows'])==1 and len(result['invalidDeclarations'])==1
    documents[0]['value']['sourceSha256']='another-source'
    assert link_tables([table],documents)[0]['declaredRows']==[]


def test_exact_table_match_retains_structure_and_empty_is_not_adoption():
    tables=[dict(sourceId='p',table='x',value={'a':1}),dict(sourceId='p',table='empty',value={})]
    rows=link_tables(tables,[dict(path='Config.json',value={'tables':{'x':{'a':1}},'empty':{}})])
    assert rows[0]['exactSubtrees']==[dict(path='Config.json',pointer='/tables/x')]
    assert rows[1]['exactSubtrees']==[]
    assert resolve({'a/b':{'~x':[9]}},'/a~1b/~0x/0')==9
    with pytest.raises(ValueError):resolve({'a':[1]},'/a/01')
