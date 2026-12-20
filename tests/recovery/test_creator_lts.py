"""Cross-minor Creator inputs use an LTS API family and retain actual source provenance."""
import json

import pytest

from grea.recovery.io import write_json
from grea.recovery.pipeline.package import convert_package
from grea.recovery.sources.bundle import Bundle
from grea.recovery.sources.compiled import ParseError
from grea.recovery.sources.creator_versions import select
from .fixtures import fixture
from .test_cocos38 import fixture38


@pytest.mark.parametrize(('version','baseline','make'), [
    ('2.3.4','2.4',fixture), ('2.4.15','2.4',fixture),
    ('3.7.4','3.8',fixture38), ('3.8.8','3.8',fixture38),
])
def test_whole_export_routing_and_source_readback(tmp_path, version, baseline, make):
    source = tmp_path/'source'
    config = make(source)
    data = json.loads(config.read_bytes())
    data['engineVersion'] = version
    write_json(config, data)
    if baseline == '3.8':
        write_json(source/'settings.test.json', {'CocosEngine': version})
    profile = 'cocos-'+baseline+'-bundle'
    spec = tmp_path/'inputs.json'
    write_json(spec, dict(schemaVersion=1, sourceProfile=profile, inputs=[dict(id='source',path=str(source))]))
    if version.endswith('.4'):
        result = convert_package(None, 'unity6', tmp_path/'out', input_set_path=spec)
    else:
        result = convert_package(source, 'unity6', tmp_path/'out')
    route = result['creatorEngine']
    assert (route['sourceVersion'], route['baseline'], route['baselineId']) == (version, baseline, baseline.replace('.', ''))
    inspected = json.loads((tmp_path/'out/Structured/inspect/source-manifest.json').read_bytes())
    ir = json.loads((tmp_path/'out/Structured/normalize/ir.json').read_bytes())
    assert inspected['sourceVersion'] == version and len(ir['spriteFrames']) == 1
    assert Bundle(config, profile).source_profile == route['serializationProfile']
    assert json.loads((tmp_path/'out/UnityProject/manifest.json').read_bytes())['creatorEngine'] == route


def test_wrong_major_or_conflicting_exact_origin_fails():
    evidence = [dict(kind='cocos-bundle-config',version='3.7.4')]
    with pytest.raises(ParseError, match='PROFILE_CONFLICT'):
        select(evidence, 'cocos-2.4-bundle')
    with pytest.raises(ParseError, match='PROFILE_CONFLICT'):
        select(evidence, 'cocos-3.8.8-bundle')
    assert select([], 'cocos-3.8-bundle')['sourceVersion'] is None


def test_creator38_debug_bundle_keeps_source_uuids_and_hierarchical_subassets(tmp_path):
    from grea.recovery.sources.creator38_debug_config import normalize
    from grea.recovery.sources.compiled import source_asset_key
    source=tmp_path/'source'
    config=fixture38(source)
    data=json.loads(config.read_bytes())
    keys=data['uuids']
    types=data.pop('types')
    data['paths']={keys[int(index)]:[entry[0],types[entry[1]]] for index,entry in data['paths'].items()}
    data['packs']={name:[keys[i] for i in indices] for name,indices in data['packs'].items()}
    data['versions']['import']=[keys[0],'a',keys[2],'a',keys[3],'a','texpack','a']
    data['scenes']={'db://assets/main.scene':keys[3]}
    data.update(debug=True,engineVersion='3.8.8')
    write_json(config,data)
    write_json(source/'settings.test.json',dict(CocosEngine='3.8.8'))
    assert normalize(data)['scenes']['db://assets/main.scene']==3
    assert data['scenes']['db://assets/main.scene']==keys[3]
    report=convert_package(source,'unity6',tmp_path/'out')
    assert report['structuredRecovery']['normalized']['spriteFrames']==1
    key=keys[0]+'@1a2bf'
    assert source_asset_key(key,declared_source_ids=[])==key
    opaque='shared_page@1a2bf'
    assert source_asset_key(opaque,declared_source_ids=[opaque])==opaque
    with pytest.raises(ParseError):
        source_asset_key(opaque,declared_source_ids=[])
