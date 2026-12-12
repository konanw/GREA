"""A recognized source label manager: converted getLabel calls read the framework's localization (F2)."""
import json
import subprocess
from pathlib import Path

from grea.host.provider_tools import node_executable
from grea.recovery.code.js import native_methods
from grea.recovery.code.js.code_drafts import prepare
from recovery.code.js.test_code_draft_environment import compile_check

ROOT = Path(__file__).resolve().parents[4]
GAME = ROOT / 'tools/unity/framework/packages/com.grea.framework/Runtime/Game/Contracts'

SUBSTITUTE = (r'var xe=function(){function e(){}return e.substitute=function(e){for(var t=[],i=1;i<arguments.length;i++)'
              r't[i-1]=arguments[i];if(null==e||""==e)return"";var n,o=0,r=0;switch(_typeof2(t[0])){case"number":case"boolean":'
              r'case"string":for(o=t.length,n=t,r=0;r<o;r++)e=e.replace(new RegExp("\\{"+r+"\\}","gm"),n[r]);break;case"object":'
              r'if(t[0]instanceof Array)for(o=(n=t[0]).length,r=0;r<o;r++)e=e.replace(new RegExp("\\{"+r+"\\}","gm"),n[r]);'
              r'else{var a,s=t[0].color;for(var l in t[0]){a=new RegExp("{"+l+"}","ig");var c=t[0][l];'
              r's&&(c=" <color="+s+">"+c+"</c>"),e=e.replace(a,c);}}}return e;},e;}();')
MANAGER = (r'var Me=function(){function e(){}return e.initialize=function(){if(!this.language)this.started=(this.started||0)+1;},'
           r'e.getLabel=function(e){for(var t=[],i=1;i<arguments.length;i++)t[i-1]=arguments[i];this.initialize();'
           r'var n=this.labelData[e];return n?n=xe.substitute(n,t):null;},e.language="",e.labelData={},e;}();')


def source(extra=''):
    return ('!function(){var _typeof2=function(e){return typeof e;};' + SUBSTITUTE + MANAGER +
            'var c=function(){function i(){}'
            'i.prototype.title=function(e){return Me.getLabel("title",e,2);};'
            'i.prototype.mixed=function(){return Me.getLabel("a",this.count());};'
            'i.prototype.count=function(){return 1;};'
            'return i}();' + extra + '}();')


def convert(tmp_path, text, names=('title', 'mixed')):
    path = tmp_path / 'game.js'
    path.write_text(text)
    methods = [dict(key='View.' + n, start=len(text[:text.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()),
                    kind='method', name=n) for n in names]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {} for m in methods})).encode())
    return {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}


def test_recognized_getLabel_calls_go_to_the_framework_labels(tmp_path):
    rows = convert(tmp_path, source())
    title = rows['View.title']
    me = native_methods.binding_name('Me', len(source()[:source().index('Me=')].encode()))
    assert title['ok'] and title['uses']['labels'] is True
    names, reason = native_methods.settle_uses(title['uses'])
    assert reason is None
    body = native_methods.fill(title['body'], names)
    # The method is looked up before the arguments run; initialize() is part of the recognized shape.
    assert f'SourceLabels.Get(SourceLabels.Look(SourceServices.Current.Get_{me}(), true), new object[] {{ "title", e, 2.0 }})' in body
    # Arguments that run source code keep their order after the lookup.
    assert 'SourceLabels.Get(SourceLabels.Look(' in native_methods.fill(rows['View.mixed']['body'], native_methods.settle_uses(rows['View.mixed']['uses'])[0])


def test_a_manager_the_source_changes_or_a_different_substitute_keeps_source_calls(tmp_path):
    variants = {
        'getLabel replaced': source('Me.getLabel=function(){return "x";};'),
        'written into': source('Me.labelData.title="t";'),
        'two substitutes': source('var q={};q.substitute=function(){};'),
        'manager reassigned': source('Me=null;'),
        'other substitute': source().replace('if(t[0]instanceof Array)', 'if(t[0]instanceof Object)'),
    }
    for reason, text in variants.items():
        title = convert(tmp_path, text)['View.title']
        assert title['ok'] and not title['uses']['labels'], reason
        assert 'SourceLabels' not in title['body'], reason


RUNTIME = ('define("pkg/labels.js",function(require,module,exports){var _typeof2=function(e){return typeof e;};' + SUBSTITUTE + MANAGER +
           r'exports.Me=Me;exports.load=function(lang,table){Me.language=lang;Me.labelData=table;};'
           r'exports.call=function(k,a){return Me.getLabel.apply(Me,[k].concat(a));};'
           r'exports.patch=function(){Me.getLabel=function(){return "patched";};};'
           r'exports.started=function(){return Me.started||0;};'
           r'exports.table=function(){return {a:"A {0} and {1} {0}",b:"",c:"$$ $& $` $\' $1 {0}",chain:"{0}-{1}",num:5,'
           r'"7":"seven",zh:"甲{0}"};};});')


def test_framework_labels_answer_as_the_source_method_does(tmp_path):
    js = tmp_path / 'labels.js'
    js.write_text(RUNTIME)
    draft = prepare(js, host_profile='cocos-2.4-registration')
    report = draft['report']
    host = report['hostProfile']
    factory = host['rootFactories'][0]['targetClass']
    runtime = host['targetClass'].removesuffix('Cocos24Registration')
    adapter = report['namespace'] + '.' + host['valueAdapter']
    components = 'Tests.Components'
    service = dict(start=1, name='Me', kind='get', path=[], arity=0)
    owners = [dict(className='View', methods=[dict(name='title', uses=dict(services=[service], labels=True, values=True))])]
    slot = native_methods.slot_field('Me', 1)
    module = ('namespace Tests.Modules {\npublic sealed partial class SourceModule_ab12\n{\n'
              f'    internal dynamic {slot} = null;\n'
              '    internal static SourceModule_ab12 Open(object manager) {\n        var context = new SourceModule_ab12();\n'
              f'        context.{slot} = manager;\n        return context;\n    }}\n}}\n}}\n')
    writes = {'Assets/Game/Scripts/SourcePackage/Generated/Modules/SourceModule_ab12.cs': module.encode()}
    native_methods.host_services(writes, owners, adapter, components)
    me = native_methods.service_member(service)
    harness = f'''using System; using System.Collections.Generic; using {components}; using {report['namespace']};
    public class Labels {{
        static object Js(object m, string k, object[] a) {{
            try {{ return {runtime}.InvokeMember(m, "call", new object[]{{ k, Arr(a) }}); }} catch (Exception e) {{ return "throws " + e.GetBaseException().GetType().Name; }}
        }}
        static object Cs(string k, object[] a) {{
            var args = new List<object>{{ k }}; args.AddRange(a);
            try {{ return SourceLabels.Get(SourceLabels.Look(SourceServices.Current.{me}(), true), args.ToArray()); }}
            catch (Exception e) {{ return "throws " + e.GetBaseException().GetType().Name; }}
        }}
        static object Arr(object[] a) {{ var r = new {adapter}Array(); foreach (var x in a) r.Add(x); return r; }}
        static string Show(object v) => v == null ? "null" : ReferenceEquals(v, {adapter}.Undefined) ? "undefined" : v is string s ? "s:" + s : {adapter}.TypeOf(v) + ":" + {adapter}.ToStringValue(v);
        public static object Run() {{
            {host['targetClass']}.InstallForSource();
            {runtime}.DefineModule("pkg/labels.js",{factory}.Create());
            object m={runtime}.RequireModule("pkg/labels.js",null);
            object manager={runtime}.Index(m, "Me");
            Tests.Modules.SourceModule_ab12.Open(manager);
            SourceServices.Current = new Grea.SourceHostServices();
            var rows = new List<object>();
            var cases = new List<KeyValuePair<string, object[]>> {{
                new KeyValuePair<string, object[]>("a", new object[]{{ 1.0, "x" }}),
                new KeyValuePair<string, object[]>("a", new object[]{{ 0.1 + 0.2, true }}),
                new KeyValuePair<string, object[]>("a", new object[]{{ null, {adapter}.Undefined }}),
                new KeyValuePair<string, object[]>("a", new object[]{{ -0.0, 1e21 }}),
                new KeyValuePair<string, object[]>("a", new object[]{{ }}),
                new KeyValuePair<string, object[]>("chain", new object[]{{ "{{1}}", "y" }}),
                new KeyValuePair<string, object[]>("b", new object[]{{ "x" }}),
                new KeyValuePair<string, object[]>("c", new object[]{{ "[$&] x-[$`] y-[$'] $$-$1" }}),
                new KeyValuePair<string, object[]>("num", new object[]{{ }}),
                new KeyValuePair<string, object[]>("num", new object[]{{ 1.0 }}),
                new KeyValuePair<string, object[]>("missing", new object[]{{ }}),
                new KeyValuePair<string, object[]>("constructor", new object[]{{ }}),
                new KeyValuePair<string, object[]>("7", new object[]{{ }}),
                new KeyValuePair<string, object[]>("a", new object[]{{ new {adapter}Object(), "x" }}),
            }};
            // Before a language is chosen: initialize() runs on every call, as the source does.
            rows.Add(new object[]{{ Show(Cs("a", new object[0])), Show(Js(m, "a", new object[0])), {runtime}.InvokeMember(m, "started", new object[0]) }});
            {runtime}.InvokeMember(m, "load", new object[]{{ "en", {runtime}.InvokeMember(m, "table", new object[0]) }});
            int before = SourceLabels.Answered;
            foreach (var c in cases) rows.Add(new object[]{{ c.Key, Show(Cs(c.Key, c.Value)), Show(Js(m, c.Key, c.Value)) }});
            int answered = SourceLabels.Answered - before;
            // A table assigned later reaches the mirror; a replaced getLabel is the source's again.
            var reload = {runtime}.GlobalValue("JSON");
            {runtime}.InvokeMember(m, "load", new object[]{{ "zh", {runtime}.InvokeMember(reload, "parse", new object[]{{ "{{\\"a\\":\\"甲{{0}}\\"}}" }}) }});
            rows.Add(new object[]{{ Show(Cs("a", new object[]{{ 3.0 }})), Show(Cs("chain", new object[]{{ "q" }})) }});
            {runtime}.InvokeMember(m, "patch", new object[0]);
            int beforePatch = SourceLabels.Answered;
            rows.Add(new object[]{{ Show(Cs("a", new object[]{{ 3.0 }})), SourceLabels.Answered - beforePatch }});
            return new object[]{{ rows, answered }};
        }}
    }}'''
    labels = native_methods.LABELS.replace('@@NAMESPACE@@', components)
    services = native_methods.services_script(components, owners)
    files = {**draft['files'], 'Labels.cs': harness.encode(), 'SourceLabels.cs': labels.encode(), 'Services.cs': services.encode(),
             'Module.cs': writes['Assets/Game/Scripts/SourcePackage/Generated/Modules/SourceModule_ab12.cs'],
             'Host.cs': writes[native_methods.HOST_SERVICES], 'Forwards.cs': native_methods.forwards_script([]).encode(),
             'Debug.cs': b'namespace UnityEngine { public static class Debug { public static void LogWarning(object m) {} } }',
             **{name: (GAME / name).read_bytes() for name in ('LabelTable.cs', 'LabelTemplate.cs', 'Localization.cs')}}
    rows, answered = compile_check(tmp_path, files, report['namespace'], 'Labels.Run()')
    first, *same, after_reload, after_patch = rows
    assert first == ['null', 'null', 2], 'initialize() ran on both calls before a language was chosen'
    for key, cs, js in same:
        assert cs == js, key
    # Strings, numbers, booleans, null and undefined answer from the framework; empty texts give null there too.
    by_key = {(k, i): cs for i, (k, cs, js) in enumerate(same)}
    assert by_key[('a', 0)] == 's:A 1 and x 1' and by_key[('chain', 5)] == 's:y-y' and by_key[('b', 6)] == 'null'
    # $ patterns in an argument follow String.replace: $& is the placeholder, $` and $' the text around it.
    assert by_key[('c', 7)] == "s:$$ $& $` $' $1 [{0}] x-[$$ $& $` $' $1 ] y-[] $-$1"
    assert answered == 9, 'a five times, chain, b, c and "7" from the framework; num twice, missing, constructor and an object argument from the source'
    assert after_reload == ['s:甲3', 'null']
    assert after_patch == ['s:patched', 0]
