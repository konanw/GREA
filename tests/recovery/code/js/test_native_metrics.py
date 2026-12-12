import json

from grea.recovery.code.js import native_metrics


def write(root, path, value):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')


def test_only_concrete_whole_function_rules_count_as_native(tmp_path):
    calls = [dict(operation='begin', sourceOffset=0, script='Shelf', uuid='u1'), dict(operation='end', sourceOffset=500),
             dict(operation='begin', sourceOffset=600, script='Empty', uuid='u2'), dict(operation='end', sourceOffset=700)]
    write(tmp_path, native_metrics.CALLBACKS, dict(sourceSha256='s', sourceFunctions=7, registration=dict(calls=calls),
          functions=[dict(start=10, status='typed_body_emitted'), dict(start=20, status='typed_operation_emitted'),
                     dict(start=30, status='delegate_skeleton_withheld',
                          operationLeaves=[dict(kind='read', member='count', receiver='this')]),
                     dict(start=900, status='requires_contract')]))
    write(tmp_path, native_metrics.DECISIONS, dict(callSites=[
        dict(kind='constant_return', owner=40, sourceOffset=40, type='ShelfDecisions', method='Url'),
        dict(kind='predicate', owner=50, sourceOffset=50, type='ShelfDecisions', method='Pick'),
        dict(kind='state_machine_switch', owner=650, sourceOffset=660, type=None, method=None)]))
    write(tmp_path, 'Assets/Game/Scripts/Domain/Shelf/Rules/ShelfDecisions.cs',
          'namespace Grea.Domain.Decisions\n{\n    public static class ShelfDecisions\n    {\n'
          '        public static string Url() => "a";\n'
          '        public static T Pick<T>(T a, System.Func<T, bool> ok) => a;\n    }\n}\n')
    write(tmp_path, 'Assets/Game/Scripts/SourcePackage/Host.cs', 'dynamic a; dynamic b;\n')
    write(tmp_path, native_metrics.BINDINGS, dict(componentCount=4, bindings=[dict(nativeComponent='not_implemented')],
          unmatched=[dict(sourceType='cc.Label'), dict(sourceType='3c940nKwDhO1YCbS0QS6oAx')]))
    result = native_metrics.measure(tmp_path)
    assert json.loads((tmp_path / native_metrics.REPORT).read_bytes()) == result
    assert result['methods'] == dict(sourceFunctions=7, nativeStateful=0, nativeStateless=1, conversionRate=0.142857,
                                     forwardsToHost=1, forwardsFromHost=0, lifecycleDirect=0, delegateSkeletonsEmitted=1, delegateSkeletonsWithheld=1,
                                     hostPartiallyLowered=2, hostOwned=1, classShells=0, unaccounted=0)
    assert result['classes']['registeredScripts'] == 2 and result['classes']['exitedHost'] == 0
    assert result['instances']['sourceScriptInstances'] == 2 and result['instances']['onNativeComponents'] == 0
    assert result['sourcePackage'] == dict(files=1, lines=1, dynamicOccurrences=2)
    assert result['delegateOrGenericMethodsInLayers'] == {'Assembly-CSharp': 1}
    assert result['leafInventory']['topOwnMembers'] == [dict(script='Shelf', member='count', functions=1)]
    assert result['leafInventory']['functionsOutsideRegistrationFrames'] == 1


def test_a_class_without_host_forwards_has_exited_the_host(tmp_path):
    calls = [dict(operation='begin', sourceOffset=0, script='Fit', uuid='u1'), dict(operation='end', sourceOffset=100),
             dict(operation='begin', sourceOffset=200, script='Bar', uuid='u2'), dict(operation='end', sourceOffset=300)]
    write(tmp_path, native_metrics.CALLBACKS, dict(sourceSha256='s', sourceFunctions=5, registration=dict(calls=calls),
          functions=[dict(start=5, status='requires_contract'), dict(start=10, status='host_owned'),
                     dict(start=40, status='requires_contract'),
                     dict(start=205, status='requires_contract'), dict(start=210, status='host_owned')]))
    write(tmp_path, native_metrics.CLASS_OWNERS, dict(classes=[
        dict(script='Fit', state='native', exit=True, classSpan=[5, 90], methods=[dict(name='onLoad', kind='method', start=10)]),
        dict(script='Bar', state='native', exit=False, classSpan=[205, 290], methods=[dict(name='onLoad', kind='method', start=210)])]))
    result = native_metrics.measure(tmp_path)
    # Both are native; only Fit, whose prototype methods left the drafts, has no forward the host still calls.
    assert result['classes']['methodsNativeScripts'] == ['Bar', 'Fit']
    assert result['classes']['exitedHostScripts'] == ['Fit'] and result['methods']['forwardsFromHost'] == 1
    # Each class wrapper is its shell; in Fit, which left the host, so is a decorator option function (40).
    assert result['methods']['classShells'] == 3 and result['methods']['unaccounted'] == 0
