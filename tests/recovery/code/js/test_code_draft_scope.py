import json
from pathlib import Path
import pytest
from grea.recovery.code.js.code_drafts import prepare
from grea.recovery.code.js.code_draft_scope import DraftScope
from grea.recovery.io import sha
from grea.recovery.sources.compiled import ParseError


def fixture(tmp_path):
    excluded=b'var Engine=(function(){function e(){} e.step=function(x){return x+1;};return e;})();'
    raw=excluded+b'\nvar Game=(function(){function g(){} g.play=function(x){return x*2;};return g;})();'
    source=tmp_path/'source.js';source.write_bytes(raw)
    spec=dict(schemaVersion=1,sourceSha256=sha(raw),excludedSpans=[dict(sourceBytes=dict(start=0,end=len(excluded)),sha256=sha(excluded),reason='verified_standard_engine')])
    path=tmp_path/'scope.json';path.write_text(json.dumps(spec))
    return source,path,spec


def test_scoped_full_export_keeps_excluded_denominator_and_original_source(tmp_path):
    source,path,spec=fixture(tmp_path)
    result=prepare(source,scope_manifest=path);report=result['report'];c=report['coverage']
    assert c['indexedMethodsInSource']==2 and c['indexedMethodsInScope']==1
    assert c['indexedMethodFunctionsEmitted']==1 and c['indexedMethodsExcluded']==1
    assert any(r['name']=='step' for r in report['scope']['excludedFunctions'])
    generated='\n'.join(v.decode() for k,v in result['files'].items() if k.endswith('.cs'))
    assert 'step(' not in generated.lower() and 'play(' in generated.lower()
    assert result['files'][result['sourcePath']]==source.read_bytes()


def test_all_excluded_source_retains_evidence_without_placeholder_code(tmp_path):
    source,path,spec=fixture(tmp_path)
    raw=source.read_bytes()
    spec['excludedSpans']=[dict(sourceBytes=dict(start=0,end=len(raw)),sha256=sha(raw),reason='verified_platform_bundle')]
    path.write_text(json.dumps(spec))
    result=prepare(source,scope_manifest=path)
    coverage=result['report']['coverage']
    assert coverage['indexedMethodsInSource']==coverage['indexedMethodsExcluded']==2
    assert coverage['indexedMethodFunctionsEmitted']==0
    assert not any(k.endswith('.cs') for k in result['files'])
    assert result['files'][result['sourcePath']]==raw


@pytest.mark.parametrize('failure',['source','span','overlap','crossing'])
def test_scope_rejects_drift_and_partial_declaration_exclusion(tmp_path,failure):
    source,path,spec=fixture(tmp_path)
    if failure=='source':spec['sourceSha256']='0'*64
    if failure=='span':spec['excludedSpans'][0]['sha256']='0'*64
    if failure=='overlap':spec['excludedSpans']*=2
    if failure=='crossing':
        row=spec['excludedSpans'][0];row['sourceBytes']['end']=8;row['sha256']=sha(source.read_bytes()[:8])
    path.write_text(json.dumps(spec))
    with pytest.raises(ParseError):
        if failure=='crossing':DraftScope(source.read_bytes(),path).reason(dict(id='x',sourceBytes=dict(start=4,end=30)))
        else:prepare(source,scope_manifest=path)
