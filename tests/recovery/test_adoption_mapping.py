import hashlib
from grea.recovery.adoption_mapping import reconcile


def test_guid_relocation_drift_and_ambiguity(tmp_path):
    assets=tmp_path/'Assets';assets.mkdir()
    a=assets/'Moved.asset';a.write_bytes(b'same');(assets/'Moved.asset.meta').write_text('guid: '+'1'*32+'\n')
    rows=[dict(sourceId='bundle:one',guid='1'*32,sha256=hashlib.sha256(b'same').hexdigest(),path='Old.asset'),
          dict(sourceId='bundle:two',guid='2'*32,sha256='0'*64)]
    r=reconcile(tmp_path,rows)['mappings'];assert [x['status']for x in r]==['same_bytes','missing_guid']
    assert r[0]['currentPaths']==['Assets/Moved.asset']
    a.write_bytes(b'changed');assert reconcile(tmp_path,rows)['mappings'][0]['status']=='changed_bytes'
    (assets/'Duplicate.asset').write_bytes(b'same');(assets/'Duplicate.asset.meta').write_text('guid: '+'1'*32+'\n')
    assert reconcile(tmp_path,rows)['mappings'][0]['status']=='ambiguous_guid'


def test_method_owner_never_uses_previous_registration():
    from grea.recovery.adoption_mapping import method_owners
    raw=b'first methodsecond method';h=lambda b:hashlib.sha256(b).hexdigest()
    methods=[dict(id='m1',name='a',sourceBytes=dict(start=0,end=12),sourceSha256=h(raw[:12])),
             dict(id='m2',name='b',sourceBytes=dict(start=12,end=len(raw)),sourceSha256=h(raw[12:]))]
    graph=dict(source=dict(sha256=h(raw)),methods=methods)
    modules=[dict(name='First',sourceId='module:first',source_bytes=dict(start=0,end=12),sha256=h(raw[:12]))]
    rows=method_owners(raw,graph,modules,{'First':['Current.cs']})
    assert rows[0]['targetTypeCandidates']==['Current.cs']
    assert rows[1]['ownership']=='outside_registered_modules'
    assert rows[1]['targetTypeCandidates']==[]


def test_untrimmed_replacement_requires_source_and_identical_bytes():
    from grea.recovery.adoption_mapping import untrimmed_replacements
    old=dict(sourceId='bundle:frame@original',guid='1'*32,sha256='a'*64,status='missing_guid',currentPaths=[])
    target=dict(sourceId='bundle:frame',guid='2'*32,currentSha256='a'*64,status='same_bytes',currentPaths=['Assets/a.png'])
    assert len(untrimmed_replacements([old,target],['1'*32]))==1
    assert untrimmed_replacements([old,dict(target,currentSha256='b'*64)],['1'*32])==[]
    assert untrimmed_replacements([old,dict(target,sourceId='bundle:other')],['1'*32])==[]
    assert untrimmed_replacements([old,target,target],['1'*32])==[]


def test_catalog_keeps_unmapped_and_separates_texture_derivatives():
    from grea.recovery.adoption_mapping import catalog_links
    catalog=[dict(sourceId=s)for s in ['local:frame','remote:frame','texture','unknown']]
    rows=catalog_links(catalog,[dict(sourceId='remote:frame',currentPaths=['Assets/frame.png'])],
                       {'local:frame':'remote:frame'},[dict(sourceId='local:frame',textureRef='texture')])
    assert len(rows)==4
    assert rows[0]['currentPaths']==['Assets/frame.png']
    assert rows[2]['status']=='derived_sprites_only' and rows[2]['currentPaths']==[]
    assert rows[3]['status']=='unmapped'
    import pytest
    with pytest.raises(ValueError,match='cycle'):
        catalog_links(catalog,[],{'local:frame':'remote:frame','remote:frame':'local:frame'},[])
