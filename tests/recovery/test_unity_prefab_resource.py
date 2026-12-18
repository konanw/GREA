import copy

from grea.recovery.unity.unity_resource_prefab import matching_graph


def test_prefab_compares_source_fields_slot_order_and_resolved_external_contents():
    source=dict(schemaVersion=1,objects=[
        dict(slot='0',type='GameObject',fields=dict(name='Root',components=[{'$ref':'0#0'}])),
        dict(slot='0#0',type='MonoBehaviour',fields=dict(image={'$ref':dict(type='Sprite',name='Badge',pixels='one')}))])
    target=copy.deepcopy(source)
    target['objects'][1]['fields']['newVersionField']=0
    assert matching_graph(source,target)
    for mutate in (lambda g:g['objects'].reverse(),
                   lambda g:g['objects'][0]['fields']['components'].append({'$ref':'0#1'}),
                   lambda g:g['objects'][1]['fields']['image']['$ref'].update(pixels='two'),
                   lambda g:g['objects'][1]['fields'].pop('image')):
        different=copy.deepcopy(target)
        mutate(different)
        assert not matching_graph(source,different)
