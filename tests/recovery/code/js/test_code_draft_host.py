"""Host surface: which outside names generated code expects, counted from authored source."""
import json

import pytest

from grea.recovery.code.js.code_draft_host import surface, summary
from grea.recovery.code.js.code_drafts import prepare

SOURCE = '''var local=1;
function run(a){var n=new engine.Node("x");engine.director.getScene().addChild(n);
 platform.showToast({title:JSON.stringify(a),engine:1});engine.audio.volume=0.5;engine.audio.volume++;
 if(typeof sdk!=="undefined"){sdk.report(local);}
 label:for(;;){break label;}
 var alias=engine;alias.hidden.call();engine["computed"].skipped();
 return Math.max(a.engine,parseInt("3"))+window.innerWidth+window.engine.version+a.b.c.d.e.f;}
function deep(){return engine.a.b.c.d.e;}'''


def test_undeclared_names_are_counted_by_member_path_and_usage(tmp_path):
    source = tmp_path/'input.js';source.write_text(SOURCE)
    prepared = prepare(source)
    report = prepared['report']['hostSurface']
    full = json.loads(prepared['files'][report['path']])
    names = {row['name']: row for row in full['globals']}
    # Declared bindings, property names, object keys and labels are not host names.
    assert set(names) == {'engine', 'platform', 'sdk', 'innerWidth', 'JSON', 'Math', 'parseInt'}
    assert [row['name'] for row in full['globals'] if not row['languageLibrary']] == ['engine', 'sdk', 'innerWidth', 'platform']
    engine = {m['path']: m['kinds'] for m in names['engine']['members']}
    assert engine == {'engine.Node': {'new': 1}, 'engine.director.getScene': {'call': 1}, 'engine.audio.volume': {'write': 2},
                      'engine': {'read': 2}, 'engine.version': {'read': 1}, 'engine.a.b.c': {'read': 1}}
    assert names['engine']['kinds'] == {'call': 1, 'new': 1, 'read': 4, 'write': 2} and names['engine']['distinctPaths'] == 6
    assert {m['path']: m['kinds'] for m in names['sdk']['members']} == {'sdk': {'typeof': 1}, 'sdk.report': {'call': 1}}
    # A member of the global object is the global of that name.
    assert names['innerWidth']['kinds'] == {'read': 1} and 'window' not in names
    assert names['JSON']['languageLibrary'] and names['Math']['members'][0]['path'] == 'Math.max'
    assert report['totals'] == full['totals'] and report['totals']['hostNames'] == 4 and report['totals']['hostReferences'] == 12
    assert report['hostGlobals'][0]['name'] == 'engine' and report['sha256']
    assert prepared['owners'][report['path']] == prepared['owners'][prepared['report']['reportPath']]


def test_excluded_ranges_are_skipped_and_invalid_rows_rejected():
    rows = [[5, 'engine.Node', 'new'], [20, 'engine.Node', 'call'], [40, 'vendor.api', 'call'], [41, 'Promise.all', 'call']]
    full = surface(rows, [dict(sourceBytes=dict(start=10, end=41))])
    assert full['totals'] == dict(references=2, names=2, excludedReferences=2, hostNames=1, hostReferences=1, hostPaths=1,
                                  languageLibraryNames=1, languageLibraryReferences=1)
    assert full['globals'][0] == dict(name='engine', languageLibrary=False, references=1, kinds={'new': 1}, distinctPaths=1,
                                      members=[dict(path='engine.Node', references=1, kinds={'new': 1})])
    assert summary(full)['hostGlobals'] == [dict(name='engine', references=1, kinds={'new': 1}, distinctPaths=1,
                                                 topMembers=[dict(path='engine.Node', references=1)])]
    assert surface(None)['totals']['references'] == 0
    for invalid in ([['x', 'a', 'read']], [[1, 'a', 'unknown']], [[1, 'a']], ['row']):
        with pytest.raises(ValueError):
            surface(invalid)
