from hashlib import sha256
import json

import pytest

from grea.recovery.prefab.derived_labels import _instance_components, compile_profile, renderer_inventory, verify_readback


def test_native_derived_label_projection_uses_registered_identity_and_original_language(tmp_path):
    module = tmp_path/'registered.js'
    module.write_text('original registration evidence')
    profile = dict(contract='grea-derived-label-profile/1', planSha256='a'*64,
        sources=[dict(path=module.name, sha256=sha256(module.read_bytes()).hexdigest())],
        components=[dict(componentType='custom', baseType='cc.Label', fontSourceId='font',
            languageField='locale', strings={'1':'确定'}, styleField='variant', defaultStyle=0,
            styles={'0':dict(size=19, color=[240,220,200])},
            defaults=dict(size=20, horizontal=1, vertical=1, wrap=False, overflow=0))])
    request = tmp_path/'profile.json'
    request.write_text(json.dumps(profile))
    nodes = [dict(sourceId=n, name='same', children=['b','c'] if n=='a' else [],
                  components=[n+'-label'], size=[0,40]) for n in 'abc']
    components = [dict(sourceId=n+'-label', node=n, type='custom' if n!='c' else 'unidentified', enabled=n!='a',
                       sourceData=dict(_string='placeholder', _fontSize=12, locale=1 if n=='a' else 3)) for n in 'abc']
    plan = dict(nodes=nodes, components=components, assets=[dict(id='font',kind='cc.TTFFont',path='Assets/Font.ttf')],
                sourcePrefabs=[dict(sourceId='prefab',path='Assets/View.prefab',root='a')])
    data = compile_profile(plan,'a'*64,request)
    a,b = data['prefabs'][0]['labels']
    assert a['value']=='确定' and not a['enabled'] and a['autoWidth'] and a['rgba']==[240,220,200,255]
    assert b['value']=='' and b['indices']==[0] and data['missingLanguageKeys']==['3']
    assert data['instances']==2 and a['size']==19
    assert renderer_inventory(plan, data)==[
        dict(type='custom',serializedText=2,declaredBase='cc.Label'),
        dict(type='unidentified',serializedText=1,declaredBase=None)]
    with pytest.raises(ValueError,match='source plan'):
        compile_profile(plan,'b'*64,request)
    module.write_text('different bytes')
    with pytest.raises(ValueError,match='evidence changed'):
        compile_profile(plan,'a'*64,request)


def test_nested_variants_reserve_width_and_outline_components_across_instance_chain():
    rows = [dict(nodeId=name, outlineWidth=width, autoWidth=fit) for name, width, fit in
            [('template', 0, True), ('instance', 2, False), ('nested', 0, False), ('other', 0, False)]]
    pairs = [dict(instanceObject='instance', templateObject='template'),
             dict(instanceObject='nested', templateObject='instance')]
    _instance_components([dict(labels=rows)], [dict(nodes=pairs)])
    assert [r['nodeId'] for r in rows if r.get('reserveOutline')] == ['template', 'nested']
    assert [r['nodeId'] for r in rows if r.get('reserveWidth')] == ['instance', 'nested']


@pytest.mark.parametrize('resize, widget_flags, overflow, language, fit', [
    (0, None, 0, 1, True),
    (1, None, 0, 1, True),
    (2, None, 0, 1, False),
    (0, 8 | 32, 0, 1, False),
    (0, None, 2, 1, False),
    (0, None, 0, 2, False),
    (1, None, 0, 0, True),
    (2, None, 0, 0, False),
])
def test_derived_label_width_in_content_driven_row(tmp_path, resize, widget_flags, overflow, language, fit):
    module = tmp_path / 'registration.js'
    module.write_text('registered label evidence')
    profile = tmp_path / 'profile.json'
    profile.write_text(json.dumps(dict(
        contract='grea-derived-label-profile/1', planSha256='source-plan',
        sources=[dict(path=module.name, sha256=sha256(module.read_bytes()).hexdigest())],
        components=[dict(componentType='derived', baseType='cc.Label', fontSourceId='font',
                         languageField='key', strings={'1': 'Translated text', '2': ''},
                         defaults=dict(size=24, horizontal=1, vertical=1, wrap=False, overflow=0))])))
    label_components = ['label']
    components = [
        dict(sourceId='layout', type='cc.Layout', node='row', enabled=True, convertible=True,
             layoutType=1, resize=resize),
        dict(sourceId='label', type='derived', node='caption', enabled=True,
             sourceData=dict(_string='', _overflow=overflow, key=language)),
    ]
    if widget_flags is not None:
        label_components.append('widget')
        components.append(dict(sourceId='widget', type='cc.Widget', node='caption', enabled=True,
                               convertible=True, flags=widget_flags))
    plan = dict(nodes=[
        dict(sourceId='row', name='Row', children=['caption'], components=['layout'], size=[160, 30]),
        dict(sourceId='caption', name='Caption', children=[], components=label_components, size=[4, 30]),
    ], components=components, assets=[dict(id='font', kind='cc.TTFFont', path='Assets/Font.ttf')],
        sourcePrefabs=[dict(sourceId='prefab', path='Assets/Row.prefab', root='row')])
    result = compile_profile(plan, 'source-plan', profile)
    caption, = result['prefabs'][0]['labels']
    assert caption['autoWidth'] is fit
    assert result['autoWidth'] == int(fit)


def test_readback_requires_the_full_saved_population(tmp_path):
    manifest = dict(derivedLabels=dict(prefabs=2,instances=3,sha256='pinned'))
    assert verify_readback({},tmp_path)==[]
    assert verify_readback(manifest,tmp_path)
    path=tmp_path/'Analysis/Readback/derived-labels.json'
    path.parent.mkdir(parents=True)
    receipt=dict(prefabs=2,instances=3,manifest='pinned',readBack=3,mode='native-import')
    path.write_text(json.dumps(receipt))
    assert verify_readback(manifest,tmp_path)==[]
    path.write_text(json.dumps(dict(receipt, readBack=2)))
    assert verify_readback(manifest,tmp_path)
