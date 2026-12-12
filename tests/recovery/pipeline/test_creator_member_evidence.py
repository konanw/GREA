import hashlib
import json
from pathlib import Path

import pytest

from grea.recovery.io import encoded
from grea.recovery.pipeline import creator_member_evidence as evidence
from grea.recovery.pipeline.creator_package_surface import analyze


def check(source, baseline):
    raw = source.encode()
    digest = hashlib.sha256(raw).hexdigest()
    doc = analyze('cocos-member-scan.cjs', raw)
    rows = [dict(path=p, uses=len(sites), bindingAssessment={}) for p, sites in doc['members'].items()]
    files = {'map': encoded(doc)}
    summary = evidence.attach(baseline, rows, [dict(sha256=digest, sourceMap='map')], files, lambda key: raw)
    return {r['path']:r['bindingAssessment'] for r in rows}, json.loads(files[summary['path']]), digest


@pytest.mark.parametrize('baseline', ['24', '38'])
def test_declaration_locations_aliases_receivers_and_independent_runtime_gates(tmp_path, monkeypatch, baseline):
    definitions = "class Node { setSiblingIndex(index:number):void; missingInHost():void; }"
    sdk = tmp_path / ('creator.d.ts' if baseline == '24' else 'cc.d.ts')
    sdk.write_text('/* 字😀 */\n' + ('declare namespace cc {' if baseline=='24' else 'declare module "cc" {export ') + definitions + '}')
    monkeypatch.setenv('GREA_CREATOR'+baseline+'_DECLARATIONS', str(sdk))
    if evidence.provider(baseline)[0]['status'] == 'compiler_unavailable':
        pytest.skip('Install the pinned TypeScript dependency with npm ci --prefix tools/cocos')
    code = '''/* 字😀 */ function Local(){} Local.prototype.work=function(){};
Local.prototype.go=function(){this.work()};\n'''
    body = 'var node=new api.Node();node.setSiblingIndex(2);node.missingInHost();node.notDeclared();'
    code += ('var api=cc;'+body if baseline=='24' else
             'System.register(["cc"],function(){var api;return {setters:[function(c){api=c;}],execute:function(){'+body+'}};});')
    rows, facts, digest = check(code, baseline)
    member = rows['cc.Node.prototype.setSiblingIndex']
    official = member['officialDeclaration']
    assert official['status'] == 'resolved'
    assert official['sourceSites'] + official['mappedPathSites'] == 1
    record, = [facts['declarations'][i] for i in official['ids']]
    assert sdk.read_bytes()[record['startByte']:record['endByte']] == b'setSiblingIndex(index:number):void;'
    assert record['line'] == 2 and 'index: number' in record['signature']
    assert rows['cc.Node.prototype.notDeclared']['officialDeclaration']['status'] == 'unresolved'
    assert rows['cc.Node.prototype.missingInHost']['unityBehavior'] == member['csharpCallable'] == 'not_run'
    calls = facts['sources'][digest]['sourceInstanceCalls']
    method, = calls['methods'].values()
    a, b = method['declarationBytes']
    assert method['name'] == 'work' and code.encode()[a:b] == b'Local.prototype.work'
    assert calls['resolved'] == 1


def test_missing_sdk_keeps_unverified_members(tmp_path, monkeypatch):
    monkeypatch.setenv('GREA_CREATOR24_DECLARATIONS', str(tmp_path/'absent.d.ts'))
    rows, doc, _ = check('cc.Node.unknown();','24')
    assert doc['provider']['status'] == rows['cc.Node.unknown']['officialDeclaration']['status'] == 'sdk_unavailable'
    assert not doc['declarations'] and rows['cc.Node.unknown']['unityBehavior'] == 'not_run'
