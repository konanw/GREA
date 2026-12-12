from grea.recovery.pipeline.handoff_package import enrich
from grea.recovery.pipeline import handoff_package
from grea.recovery.layout.standard import find_analysis
import json
import pytest


def test_handoff_accounts_for_every_normalized_attachment(tmp_path, monkeypatch):
    modules = [dict(sourceId=region, entryType='module_candidate', rf=[{'identity': value} for value in identities])
               for region, identities in [('a', ['unique', 'shared']), ('b', ['shared']), ('c', [None])]]
    components = [dict(sourceId=f'page#{i}', type=kind, node='page#parent')
                  for i, kind in enumerate(['unique', 'shared', 'cc.Label', None])]
    ir = dict(components=components, spriteFrames=[], assets=[], nodes=[])
    monkeypatch.setattr(handoff_package, '_structured', lambda out: (ir, None))
    enrich(tmp_path, tmp_path, [], modules, [])
    report = json.loads(find_analysis(tmp_path, 'component-code-bindings.json').read_bytes())
    assert report['componentCount'] == 4
    assert [x['sourceComponent'] for x in report['bindings']] == ['page#0']
    assert [(x['sourceComponent'], x['reason'], x['candidates']) for x in report['unmatched']] == [
        ('page#1', 'ambiguous_registration', ['a', 'b']),
        ('page#2', 'no_literal_registration', []), ('page#3', 'no_literal_registration', [])]
    assert handoff_package.bound_pages(tmp_path, modules) == {'a': {'page'}}
    assert modules[0]['targetBindings'] == report['bindings']
    assert handoff_package.component_bindings(None, modules)['componentCount'] is None
    with pytest.raises(ValueError, match='Duplicate normalized component'):
        handoff_package.component_bindings({'components': components * 2}, modules)
