import json
import pytest
from grea.recovery.code.js.code_drafts import emit
from grea.recovery.code.js.code_draft_audit import audit
from grea.recovery.io import sha
from grea.recovery.sources.compiled import ParseError
from recovery.code.js.test_code_draft_scope import fixture


def candidate_request(tmp_path):
    source, scope, _ = fixture(tmp_path)
    root = tmp_path / 'candidate'
    emit(source, root, scope_manifest=scope)
    request = tmp_path / 'request.json'
    request.write_text(json.dumps(dict(schemaVersion=1, candidates=[dict(
        path=str(root), manifestSha256=sha((root/'manifest.json').read_bytes()))])))
    return root, request


def test_audit_closes_full_source_denominator_and_never_claims_adoption(tmp_path):
    root, request = candidate_request(tmp_path)
    result = audit(request, sha(request.read_bytes()), tmp_path/'audit')
    report = json.loads((tmp_path/'audit/draft-audit.json').read_text())
    assert result['totals']['indexedMethodsInSource'] == 2
    assert result['totals']['indexedMethodsExported'] == 1
    assert result['totals']['indexedMethodsExcluded'] == 1
    assert result['totals']['csharpFiles'] == len(list(root.rglob('*.cs')))
    assert report['validation']['nativeAdoptedMethods'] == 0
    assert report['compiler'] is None


@pytest.mark.parametrize('kind', ['request', 'candidate', 'source', 'duplicate'])
def test_audit_rejects_drift_and_duplicate_source(tmp_path, kind):
    root, request = candidate_request(tmp_path)
    expected = sha(request.read_bytes())
    if kind == 'request': expected = '0'*64
    if kind == 'candidate': (root/'manifest.json').write_text('{}')
    if kind == 'source':
        path = next(root.rglob('*.cs')); path.write_text(path.read_text()+'// drift')
    if kind == 'duplicate':
        spec = json.loads(request.read_text()); spec['candidates'] *= 2
        request.write_text(json.dumps(spec)); expected = sha(request.read_bytes())
    with pytest.raises(ParseError): audit(request, expected, tmp_path/'audit')
    assert not (tmp_path/'audit').exists()


def test_repeated_diagnostics_count_one_affected_method(tmp_path):
    source=tmp_path/'source.js'
    source.write_text('var A=(function(){function e(){} e.run=function(x){if(x)foo();if(x)bar();return x;};return e;})();')
    root=tmp_path/'candidate';emit(source,root)
    request=tmp_path/'request.json';request.write_text(json.dumps(dict(schemaVersion=1,candidates=[dict(path=str(root),manifestSha256=sha((root/'manifest.json').read_bytes()))])))
    audit(request,sha(request.read_bytes()),tmp_path/'audit')
    report=json.loads((tmp_path/'audit/draft-audit.json').read_text())
    issue=next(r for r in report['issues'] if r['code']=='source_truthiness_adapter')
    assert issue['affectedIndexedMethods']==1


def test_profile_switch_rejects_non_boolean_before_output(tmp_path):
    root,request=candidate_request(tmp_path)
    spec=json.loads(request.read_text());spec['compiler']={'profile':'true'}
    request.write_text(json.dumps(spec))
    with pytest.raises(ParseError):audit(request,sha(request.read_bytes()),tmp_path/'audit')
    assert not (tmp_path/'audit').exists()


@pytest.mark.parametrize('constructor,expected_repeated', [('x',0),('...args',1)])
def test_profile_joins_all_source_definitions_without_hiding_unsupported_forms(tmp_path, constructor, expected_repeated):
    from .test_code_draft_compile import toolchain
    _, refs = toolchain()
    source=tmp_path/'source.js'
    source.write_text('function check(){function C('+constructor+'){return 1;}C.prototype.read=function(){return 2;};return C;}')
    root=tmp_path/'candidate';emit(source,root)
    request=tmp_path/'request.json'
    request.write_text(json.dumps(dict(schemaVersion=1,candidates=[dict(path=str(root),manifestSha256=sha((root/'manifest.json').read_bytes()))],
        compiler=dict(profile=True,references=[dict(path=p,sha256=sha(__import__('pathlib').Path(p).read_bytes())) for p in refs]))))
    from grea.development.csharp import run_semantic
    audit(request,sha(request.read_bytes()),tmp_path/'audit',compile_runner=run_semantic)
    report=json.loads((tmp_path/'audit/draft-audit.json').read_text())
    emitted=report['compiler']['sourceEmission']
    assert emitted['sourceFunctions']==3
    assert emitted['repeatedFunctions']==expected_repeated
    assert emitted['extraDefinitions']==expected_repeated
    assert emitted['missingDefinitions']==[] and emitted['unknownMarkers']==[]
    assert emitted['uniqueAndComplete'] is (expected_repeated==0)
    assert report['validation']['nativeAdoptedMethods']==0
