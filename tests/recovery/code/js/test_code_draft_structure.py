import json
from collections import defaultdict

from grea.recovery.code.js.code_drafts import prepare
from grea.recovery.code.js.code_draft_structure import _components


def plan_for(tmp_path, text, scope_manifest=None):
    source = tmp_path / 'input.js'
    source.write_text(text)
    result = prepare(source, scope_manifest=scope_manifest)
    reference = result['report']['moduleRecoveryPlan']
    return result, json.loads(result['files'][reference['path']])


def test_roles_captures_factories_and_emission_are_source_bound(tmp_path):
    result, plan = plan_for(tmp_path, '''var order=[];
function decorate(c){order.push("decorate");return c;}
var Host=(function(){function C(x){this.value=x;}
C.prototype.read=function(){return this.value;};
order.push("factory");return C=decorate(C);})();
function make(){var shared=1;return function(){shared+=1;return shared;};}
throw new Error("source must never execute");''')
    assert plan['sourceExecuted'] is False
    assert plan['summary']['mappedFunctionRecords'] == len(result['report']['functions'])
    roles = plan['summary']['roles']
    assert roles['constructor'] == 1 and roles['prototype_member'] == 1
    assert roles['constructor_factory_candidate'] == 1
    assert any(e['name'] == 'shared' and e['mutable'] for e in plan['environments'])
    factory = next(r for r in plan['functions'] if r['role'] == 'constructor_factory_candidate')
    assert factory['returnedConstructorBindingId']
    # The retained lexical factory owns its prototype body exactly once.
    method = next(r for r in plan['functions'] if r['role'] == 'prototype_member')
    assert method['emission']['status'] == 'single_definition'
    assert method['emission']['copies'] == 1
    assert any(i['kind'] == 'ThrowStatement' and i['lowering'] == 'unplanned' for i in plan['initializations'])
    for module in plan['modules']:
        initialization = [i for i in plan['initializations'] if i['moduleId'] == module['id']]
        assert [i['order'] for i in initialization] == list(range(len(initialization)))


def test_unresolved_constructor_form_does_not_claim_unique_lexical_lowering(tmp_path):
    _, plan = plan_for(tmp_path, '''function check(){function C(...args){this.value=args[0];}
C.prototype.read=function(){return this.value;};return C;}''')
    method = next(r for r in plan['functions'] if r['role'] == 'prototype_member')
    assert method['emission']['status'] == 'duplicate_body'
    assert method['emission']['copies'] == 2


def test_shadowed_helpers_and_mutual_recursion_use_binding_ids(tmp_path):
    _, plan = plan_for(tmp_path, '''function a(x){return x?b(x-1):0;}
function b(x){return x?a(x-1):1;}
function other(){function a(x){return x+2;} return a(2);}
function use(){return a(2);}''')
    rows = plan['functions']
    group = next(g for g in plan['dependencyGroups'] if len(g['functionIds']) == 2)
    assert set(group['functionIds']) == {rows[0]['id'], rows[1]['id']}
    other = rows[2]
    assert rows[3]['id'] in other['functionDependencies']
    assert rows[0]['id'] not in other['functionDependencies']
    assert rows[0]['id'] in rows[4]['functionDependencies']


def test_dependency_components_handle_deep_chains_without_recursion():
    edges = defaultdict(set)
    nodes = [str(i) for i in range(12000)]
    for i in range(11999):
        edges[nodes[i]].add(nodes[i+1])
    assert len(_components(nodes, edges)) == 12000
    edges[nodes[-1]].add(nodes[0])
    assert len(_components(nodes, edges)) == 1


def test_object_member_has_one_body_with_original_capture_and_initialization(tmp_path):
    result, plan = plan_for(tmp_path, '''function check(){var state={value:2};var extra=0;
state.add=function(x){extra+=x;this.value+=extra;return this.value;};return state.add(3);}''')
    row = next(r for r in plan['functions'] if r['role'] == 'object_member')
    assert row['emission']['copies'] == 1
    assert row['emission']['status'] == 'single_definition'
    mapping = next(r for r in result['report']['functions'] if r['methodId'] == row['id'])
    assert mapping['status'] == 'embedded_in_owner' and mapping['kind'] == 'indexed_method'
    assert result['report']['coverage']['indexedObjectMembersEmbedded'] == 1
    text = result['files'][mapping['targetPath']].decode()
    assert text.count('/* source-function:'+row['id']+' */') == 1
    assert '= 0;' in text and '{ "value", (object)(2) }' in text


def test_open_constructor_never_gets_an_implicit_empty_native_constructor(tmp_path):
    result, _ = plan_for(tmp_path, '''var Rules=(function(){function C(x){this.value=x;return {other:x};}
C.prototype.read=function(){return this.value;};return C;})();''')
    contract = result['report']['constructors'][0]
    assert contract['status'] == 'blocked_constructor_contract'
    assert set(contract['sourceContract']['blockers']) == {'argument_contract_pending','returned_object_or_unknown'}
    text = result['files'][contract['targetPath']].decode()
    assert 'private Rules()' in text and 'Source constructor contract is unresolved' in text


def test_constructor_embedded_in_unresolved_factory_does_not_allow_empty_native_new(tmp_path):
    result, _ = plan_for(tmp_path, '''function decorate(c){return c;}
var Rules=(function(){function C(){this.value=3;}
C.prototype.read=function(){return this.value;};return decorate(C);})();''')
    constructor = next(r for r in result['report']['constructors'] if r['sourceContract']['lowering'] == 'zero_argument_native_forwarder')
    assert constructor['status'] == 'blocked_constructor_contract'
    row = next(r for r in result['report']['functions'] if r['methodId'] == constructor['sourceMethodId'])
    assert row['status'] == 'embedded_in_owner'
    assert row['targetPath'] != constructor['targetPath']
    native_host = result['files'][constructor['targetPath']].decode()
    assert 'private '+constructor['targetClass']+'()' in native_host
