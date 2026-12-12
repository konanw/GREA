import json
from collections import Counter

from grea.recovery.code.js import typed_decisions as typed
from grea.recovery.pipeline.package_modules import prepare_drafts
from grea.recovery.targets.unity_namespaces import apply_generated_root


def test_real_draft_callers_keep_effects_and_dispatch_without_coercion(tmp_path):
    raw = """// 漢字
define("game.js",function(require,module,exports) {
 module.exports={
    ready:function(){return true;},
    selected:function(item){return item.tag !== "off";},
    dispatch:function(item){switch(item.kind){case "one": item.run(); case "two":return 2; default:return 9;}},
    step:function(frame){switch(frame.label){case 0:return "a";case 3:return "b";default:return "";}},
    unknown:function(value){switch(value){case 1:return 5;case "1":return 8;}}
 };
});require("game.js");""".encode()
    source = tmp_path / 'game.js'
    source.write_bytes(raw)
    item, = prepare_drafts([(source, source.name)])
    report = item['report']
    prefix = report['draftRoot'] + '/'
    assembly = typed.MODULES.removesuffix('Generated/') + 'GreaRecovery.SourcePackage.asmdef'
    writes = {typed.MODULES + path[len(prefix):]:body for path,body in item['files'].items()
              if path.startswith(prefix) and path.endswith('.cs')}
    writes[assembly] = b'{"name":"GreaRecovery.SourcePackage"}'
    result = typed.lower(writes, raw, source.name, report, [])
    counts = Counter(row['kind'] for row in result['callSites'])
    assert counts == {'predicate':1, 'state_machine_switch':1, 'constant_return':1, 'switch':1}
    assert json.loads(writes[assembly])['references'] == [typed.ASSEMBLY]
    for row in result['callSites']:
        caller = writes[row['caller']].decode()
        if row['kind'] == 'state_machine_switch':
            assert 'case 3: goto __sourceCase' in caller
        else:
            assert ('global::Grea.Domain.Decisions.' + row['type'] + '.' + row['method'] + '(') in caller
        if row['kind']=='switch':
            assert raw[row['sourceOffset']:].startswith(b'switch(item.kind)')
            assert ' as string' in caller
            assert '"run"' in caller or '.run(' in caller
    generated = writes[typed.NATIVE + 'PackageDecisions.cs'].decode()
    assert 'value != "off"' in generated
    assert 'case "two": return 1;' in generated
    assert 'dynamic' not in generated


def test_namespace_keeps_global_directives_and_does_not_rewrap(tmp_path):
    path = tmp_path/'Assets/Game/Editor/Probe.cs'
    path.parent.mkdir(parents=True)
    path.write_text('#define FEATURE\n#if FEATURE\npublic class Probe {}\n#endif\n', newline="\n")
    apply_generated_root(tmp_path)
    first = path.read_bytes()
    assert first.startswith(b'#define FEATURE\nnamespace Grea')
    apply_generated_root(tmp_path)
    assert path.read_bytes()==first
