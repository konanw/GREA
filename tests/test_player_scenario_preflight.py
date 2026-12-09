"""Preflight rejects bad manifests before any native process is launched."""
import importlib.util
from pathlib import Path
import pytest

PATH = Path(__file__).resolve().parents[1] / 'plugin/skills/grea-develop/assets/unity-ui-scenarios/validate_scenario.py'
spec = importlib.util.spec_from_file_location('scenario_preflight', PATH)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def manifest(step):
    return dict(schemaVersion=1, id='feature-loop', steps=[step])


@pytest.mark.parametrize("action", ["assert", "check"])
def test_preserves_case_and_allows_empty_string_expectation(action):
    step = dict(id='queue-source', action=action, condition='queue.source', equals='boardArea:106')
    assert module.validate(manifest(step))['status'] == 'valid'
    assert step['equals'] == 'boardArea:106'
    step['equals'] = ''
    module.validate(manifest(step))


@pytest.mark.parametrize('step', [
    dict(id='mainline.revision', action='capture'),
    dict(id='../capture', action='capture'),
    dict(id='wait', action='wait', condition='ready', equals='true', timeoutSeconds=float('nan')),
    dict(id='drag', action='drag', target='list', destination='anchor', dragSeconds=5, endHoldSeconds=5, timeoutSeconds=10),
    dict(id='loop', action='clickUntil', target='button', condition='done', equals='true', maxActions=True),
    dict(id='click', action='click', target='button', stableSeconds=1),
    dict(id='wait', action='wait', condition='ready', equals=True),
    dict(id='check', action='check', condition='ready'),
])
def test_rejects_unsafe_or_ambiguous_manifest(step):
    with pytest.raises(ValueError):
        module.validate(manifest(step))


def test_duplicate_ids_fail_and_timed_scroll_succeeds():
    step = dict(id='scroll', action='drag', target='viewport', destination='anchor', dragSeconds=1, endHoldSeconds=.8, timeoutSeconds=10)
    data = manifest(step)
    module.validate(data)
    data['steps'].append(dict(step))
    with pytest.raises(ValueError):
        module.validate(data)

def test_reveal_requires_viewport_and_finite_gesture_budget():
    step = dict(id='find', action='reveal', target='reward.row', destination='reward.viewport', maxActions=8)
    assert module.validate(manifest(step))['status'] == 'valid'
    for invalid in [dict(destination=''), dict(maxActions=0), dict(maxActions=101), dict(maxActions=True)]:
        with pytest.raises(ValueError):
            module.validate(manifest({**step, **invalid}))


def branch(ident='optional', children=None):
    return dict(id=ident, action='if', condition='ui.optional', equals='true',
                steps=children if children is not None else [dict(id='tap', action='click', target='ui.button')])


def test_conditional_tree_has_global_ids_counts_and_depth():
    data = manifest(branch())
    result = module.validate(data)
    assert result['steps'] == 2 and result['conditionalDepth'] == 1
    data['steps'][0]['steps'][0]['id'] = 'optional'
    with pytest.raises(ValueError):
        module.validate(data)
    rows = [dict(id=f'n{i}', action='capture') for i in range(499)]
    assert module.validate(manifest(branch(children=rows)))['steps'] == 500
    with pytest.raises(ValueError):
        module.validate(manifest(branch(children=rows + [dict(id='overflow', action='capture')])))
    tree = dict(id='leaf', action='capture')
    for depth in range(3):
        tree = branch(f'depth{depth}', [tree])
    assert module.validate(manifest(tree))['conditionalDepth'] == 3
    with pytest.raises(ValueError):
        module.validate(manifest(branch('overflow', [tree])))


@pytest.mark.parametrize('changes', [
    dict(steps=[]), dict(steps=None), dict(steps={}), dict(condition=''),
    dict(equals=None), dict(action='capture'),
    dict(steps=[dict(id='child', action='invoke', target='arbitrary.method')]),
])
def test_conditionals_cannot_hide_invalid_or_executable_children(changes):
    with pytest.raises(ValueError):
        module.validate(manifest({**branch(), **changes}))
