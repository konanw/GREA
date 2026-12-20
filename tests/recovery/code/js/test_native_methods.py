"""Batch 3: source methods whose every leaf resolves move to the component that owns the class fields."""
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from grea.host.provider_tools import node_executable
from grea.recovery.code.js import native_methods

SOURCE = (
    'var i=function(){};'
    'i.prototype.onLoad=function(){var e=cc.view.getVisibleSize().height,t=cc.view.getVisibleSize().width,'
    'i=this.node.height,n=this.node.width;if(i>=e&&n>=t)this.node.scale=1;else{var o=t/n,r=e/i,a=Math.max(o,r);'
    'this.node.setScale(a);}};'
    'Object.defineProperty(i.prototype,"opacity",{get:function get(){return this.node.opacity;},'
    'set:function set(e){this.node.opacity=e;}});'
    'i.prototype.count=function(){this.total=this.total+1;return this.total;};'
    'i.prototype.play=function(){Vu.fireSfx(xu.Common.ButtonClick);};'
    'i.prototype.label=function(e){return e+"x";};'
    'i.prototype.later=function(){var e=this;setTimeout(function(){e.total=0;});};'
    'i.prototype.idle=function(){};'
)


def byte(text, needle, after=0):
    return len(SOURCE[:SOURCE.index(needle, after)].encode())


def run(tmp_path, methods, fields):
    source = tmp_path / 'game.js'
    source.write_text(SOURCE)
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(source)], capture_output=True,
                          input=json.dumps(dict(methods=methods, fields=fields)).encode(), check=True)
    return {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}


def test_converts_only_methods_whose_leaves_all_resolve(tmp_path):
    onload = byte(SOURCE, 'function(){var e=cc.view')
    get, set_ = byte(SOURCE, 'function get'), byte(SOURCE, 'function set')
    count, play = byte(SOURCE, 'function(){this.total'), byte(SOURCE, 'function(){Vu.')
    label, later = byte(SOURCE, 'function(e){return e+'), byte(SOURCE, 'function(){var e=this')
    idle = byte(SOURCE, 'function(){};')
    keys = dict(onLoad=onload, get=get, set=set_, count=count, play=play, label=label, later=later, idle=idle)
    rows = run(tmp_path, [dict(key=k, start=v, kind='method', name=k) for k, v in keys.items()],
               {k: {'total': 'double'} for k in keys})
    on = rows['onLoad']
    assert on['ok'] and on['returns'] == 'void' and on['params'] == []
    # A prototype method is marked in the drafts at its assignment, an accessor at its function.
    assert on['marker'] == byte(SOURCE, 'i.prototype.onLoad') and rows['get']['marker'] == get
    assert 'SourceNodes.Current.VisibleHeight()' in on['body'] and 'System.Math.Max(o, r)' in on['body']
    assert 'SourceNodes.Current.Set(gameObject, SourceNodeValue.Scale, 1.0);' in on['body']
    assert 'SourceNodes.Current.SetScale(gameObject, a);' in on['body']
    assert rows['get']['ok'] and rows['get']['returns'] == 'double'
    assert rows['set']['ok'] and rows['set']['params'] == [dict(name='e', type='double')]
    assert rows['count']['ok'] and 'this.total = (this.total + 1.0);' in rows['count']['body']
    # Undeclared names are globals of the source runtime.
    assert rows['play']['ok'] and 'SourceServices.Current.Global("Vu"), "fireSfx"' in rows['play']['body']
    # An untyped parameter joined to text is a source value; JavaScript's + makes the string.
    assert rows['label']['ok'] and rows['label']['params'] == [dict(name='e', type='value')]
    assert rows['label']['returns'] == 'string' and 'return ((string)SourceServices.Current.Add(e, (object)"x"));' in rows['label']['body']
    # A global function called with a closure: the alias of `this` stays the component inside it.
    assert rows['later']['ok'] and 'SourceServices.Current.Apply(SourceServices.Current.Global("setTimeout"), ' in rows['later']['body']
    assert 'this.total = 0.0;' in rows['later']['body']
    # An empty method is an empty C# method; the callback lowering skips functions converted here.
    assert rows['idle']['ok'] and rows['idle']['returns'] == 'void' and rows['idle']['body'].strip() == ''


def test_a_branch_that_is_only_null_compiles(tmp_path, monkeypatch):
    # Minified code ends `e ? e.run() : null`; C# cannot infer the type of `_ = null`.
    monkeypatch.setitem(globals(), 'SOURCE', 'var i=function(){};i.prototype.go=function(e){e?e.run():null;};')
    row = run(tmp_path, [dict(key='go', start=byte(SOURCE, 'function(e)'), kind='method', name='go')], {'go': {}})['go']
    assert row['ok'] and '_ = (object)null;' in row['body'] and '_ = null;' not in row['body']


def test_accessors_move_together_and_names_must_be_free():
    entry = dict(className='Fade', script='Fade', nativeMethods=[
        dict(name='opacity', kind='get', returns='double', params=[], body='            return 1.0;'),
        dict(name='alpha', kind='get', returns='double', params=[], body='            return 1.0;')],
        hostMethods=[dict(name='alpha', kind='set', unresolved='x')])
    native_methods.settle_accessors(entry)
    assert [m['name'] for m in entry['nativeMethods']] == ['opacity']
    assert any(m['name'] == 'alpha' and m['unresolved'] == 'property accessors do not move together' for m in entry['hostMethods'])
    assert {'name', 'enabled', 'Start', 'OnEnable'} <= native_methods.UNITY_MEMBERS


def test_draft_bodies_become_forwards_and_missing_bodies_fail():
    draft = ('x = /* source-function:method@40 */ ((dynamic)new HostFunction(0, (dynamic r1, object[] a2, '
             'HostFunction f3) => {\n    var s = "}";\n    if (true) { work(); }\nreturn Undefined;\n}, true));\n')
    owners = [dict(className='Fit', methods=[dict(name='onLoad', kind='method', className='Fit', marker=40,
                                                  returns='void', params=[])])]
    writes = {'Assets/Game/Scripts/SourcePackage/Generated/Modules/M.cs': draft.encode()}
    assert native_methods.lower(writes, owners) == 1
    text = writes['Assets/Game/Scripts/SourcePackage/Generated/Modules/M.cs'].decode()
    assert 'return global::Grea.NativeMethodForwards.Fit_onLoad(r1, a2);' in text and 'work()' not in text
    assert text.endswith('}, true));\n')
    assert 'public static Func<object, object[], dynamic> Fit_onLoad' in writes[native_methods.FORWARDS].decode()
    with pytest.raises(ValueError, match='lack the bodies'):
        native_methods.lower({'Assets/Game/Scripts/SourcePackage/Generated/Modules/M.cs': b'none'}, owners)


def test_glue_converts_arguments_and_returns_as_the_source_runtime_does():
    owners = [dict(className='Fade', methods=[
        dict(name='opacity', kind='get', className='Fade', returns='double', params=[]),
        dict(name='opacity', kind='set', className='Fade', returns='void', params=[dict(name='e', type='double')]),
        dict(name='fit', kind='method', className='Fade', returns='void', params=[])])]
    lines = native_methods.glue(owners, 'Components')
    assert '            NativeMethodForwards.Fade_opacity_get = (self, args) => (object)Native<Components.Fade>(self, "Fade.opacity").opacity;' in lines
    assert any('Fade_opacity_set' in l and 'V.ToNumber(Arg(args, 0))' in l for l in lines)
    assert any('Fade_fit' in l and '.fit(); return V.Undefined;' in l for l in lines)
    # A converted lifecycle method is also registered for the lifecycle to call directly.
    owners = [dict(className='Fit', uuid='fit-uuid', methods=[dict(name='onLoad', kind='method', className='Fit', returns='void', params=[])])]
    assert ('            Lifecycle(host, "fit-uuid", "onLoad", (self, args) => NativeMethodForwards.Fit_onLoad(self, args));'
            in native_methods.glue(owners, 'Components'))


def test_generated_component_compiles_against_the_node_interface(tmp_path):
    dotnet = shutil.which('dotnet')
    if not dotnet:
        pytest.skip('dotnet SDK unavailable')
    from grea.recovery.prefab.static.prefab_static_carriers import native_component_script
    rows = run(tmp_path, [dict(key='Fit.onLoad', start=byte(SOURCE, 'function(){var e=cc.view'), kind='method', name='onLoad'),
                          dict(key='Fit.count', start=byte(SOURCE, 'function(){this.total'), kind='method', name='count')],
               {'Fit.onLoad': {}, 'Fit.count': {'total': 'double'}})
    entry = dict(script='Fit', className='Fit', fields=[dict(name='total', csName='total', storage='double', initial=0, kind='number')],
                 nativeMethods=[dict(name=n, kind='method', className='Fit', **{k: rows['Fit.' + n][k] for k in ('returns', 'params', 'body')})
                                for n in ('onLoad', 'count')])
    stubs = ('namespace UnityEngine { public class Object {} public class Component : Object { public GameObject gameObject; } '
             'public class Behaviour : Component {} public class MonoBehaviour : Behaviour {} public class GameObject : Object {} }'
             'namespace UnityEngine.UI { public class Graphic : UnityEngine.MonoBehaviour {} }')
    out = Path(tempfile.mkdtemp(dir=tmp_path))
    (out / 'Stubs.cs').write_text(stubs)
    (out / 'Nodes.cs').write_text(native_methods.nodes_script('Grea.Presentation.Components'))
    (out / 'Fit.cs').write_text(native_component_script(entry))
    (out / 'Probe.csproj').write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Library</OutputType>'
                                      '<TargetFramework>net8.0</TargetFramework><Nullable>disable</Nullable></PropertyGroup></Project>')
    (out / 'NuGet.Config').write_text('<configuration><packageSources><clear /></packageSources></configuration>')
    result = subprocess.run([dotnet, 'build', str(out / 'Probe.csproj'), '--property:RestoreConfigFile=' + str(out / 'NuGet.Config')],
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout[-3000:]


def test_members_of_held_nodes_and_labels_resolve_through_the_node_interface(tmp_path):
    source = ('var i=function(){};'
              'i.prototype.show=function(){this.panel.active=true;this.panel.x=this.panel.x+10;this.title.string="ok";};'
              'i.prototype.count=function(){return this.title.string;};'
              'i.prototype.bad=function(){this.title.string=1;};')
    path = tmp_path / 'game.js'
    path.write_text(source)
    starts = {name: len(source[:source.index('i.prototype.' + name + '=') + len('i.prototype.' + name + '=')].encode())
              for name in ('show', 'count', 'bad')}
    refs = {'panel': 'UnityEngine.GameObject', 'title': 'UnityEngine.UI.Graphic'}
    methods = [dict(key='Box.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {} for m in methods},
                                                refs={m['key']: refs for m in methods})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    show = rows['Box.show']['body']
    assert 'SourceNodes.Current.SetActive(this.panel, true);' in show
    assert 'SourceNodes.Current.Set(this.panel, SourceNodeValue.X, (SourceNodes.Current.Get(this.panel, SourceNodeValue.X) + 10.0));' in show
    assert 'SourceNodes.Current.SetText(this.title, "ok");' in show
    assert rows['Box.count']['ok'] and rows['Box.count']['returns'] == 'string'
    # A number for the label text is the source label's own write, which converts it as JavaScript does.
    assert rows['Box.bad']['ok'] and 'SourceServices.Current.Set(SourceNodes.Current.Held(this.title), "string", (object)1.0, false);' in rows['Box.bad']['body']


SERVICES = (
    '!function(){var xu,Ku,Me,TJ,Ip,Vu=new(function(){function e(){}return e.prototype.fireSfx=function(e){},e}());'
    'function ot(e,t){}'
    '!function(e){var t;(t=e.BigDay||(e.BigDay={})).Calendar="BigDay/sfx_Calendar",t.Drop="BigDay/sfx_Drop";'
    '!function(e){e[e.Low=1]="Low"}(e.Level||(e.Level={}));}(xu||(xu={}));'
    '!function(e){e.Hit="Hit"}(Ku||(Ku={}));Ku.Hit="changed";'
    'var c=function(){function i(){}'
    'i.prototype.play=function(){Vu.fireSfx(xu.BigDay.Calendar);};'
    'i.prototype.level=function(){return xu.Level.Low;};'
    'i.prototype.hit=function(){Vu.fireSfx(Ku.Hit);};'
    'i.prototype.title=function(e){return Me.getLabel("k")+"/"+e;};'
    'i.prototype.close=function(){(TJ.isRunning()||this.entering)&&TJ.exit();};'
    'i.prototype.depth=function(){var t;t=Ip.instance.count();return t>2?t-1:0;};'
    'i.prototype.state=function(){if(!TJ.state.ready)return null;};'
    'i.prototype.nested=function(){Vu.fireSfx(Me.getLabel("x"));};'
    'i.prototype.own=function(){return i.count;};'
    'i.prototype.mix=function(e){var n=e*2;ot(e,null);return n;};'
    'i.prototype.stats=function(){var d=Ip.instance.data();d.reset(1);return d.total;};'
    'i.prototype.flags=function(){this.entering=!1;if(!0)this.entering=!this.entering;};'
    'return i}();}();'
)
NAMES = ('play', 'level', 'hit', 'title', 'close', 'depth', 'state', 'nested', 'own', 'mix', 'stats', 'flags')


def services_rows(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(SERVICES)
    starts = {n: len(SERVICES[:SERVICES.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode())
              for n in NAMES}
    methods = [dict(key='Sound.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {'entering': 'bool'} for m in methods})).encode())
    return {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}


def test_constant_namespaces_and_service_calls_resolve_by_lexical_binding(tmp_path):
    rows = services_rows(tmp_path)
    play = rows['Sound.play']
    xu = len(SERVICES[:SERVICES.index('xu,')].encode())
    vu = len(SERVICES[:SERVICES.index('Vu=')].encode())
    assert play['ok'] and play['uses']['constants'] == [dict(start=xu, name='xu', path=['BigDay', 'Calendar'],
                                                                 value='BigDay/sfx_Calendar', type='string')]
    assert play['uses']['services'] == [dict(start=vu, name='Vu', kind='call', path=['fireSfx'], arity=1)]
    assert rows['Sound.level']['ok'] and rows['Sound.level']['returns'] == 'double'  # a numeric enum member
    # A namespace written outside its body is not a constant: its member is read from the source at each call.
    ku = native_methods.binding_name('Ku', len(SERVICES[:SERVICES.index('Ku,')].encode()))
    assert rows['Sound.hit']['ok'] and f'SourceServices.Current.Get_{ku}_Hit()' in filled(rows['Sound.hit'])
    names, reason = native_methods.settle_uses(play['uses'])
    assert reason is None
    body = native_methods.fill(play['body'], names)
    assert body.strip() == ('SourceServices.Current.' + native_methods.binding_name('Vu', vu) + '_fireSfx(Constants.'
                            + native_methods.binding_name('xu', xu) + '.BigDay.Calendar);')
    assert native_methods.slot_field('Vu', vu) == 'Slot_' + native_methods.binding_name('Vu', vu)


def filled(row):
    names, reason = native_methods.settle_uses(row['uses'])
    assert reason is None
    return native_methods.fill(row['body'], names)


def test_service_results_are_source_values_converted_where_javascript_converts(tmp_path):
    rows = services_rows(tmp_path)
    me = native_methods.binding_name('Me', len(SERVICES[:SERVICES.index('Me,')].encode()))
    tj = native_methods.binding_name('TJ', len(SERVICES[:SERVICES.index('TJ,')].encode()))
    ip = native_methods.binding_name('Ip', len(SERVICES[:SERVICES.index('Ip,')].encode()))
    title = rows['Sound.title']
    assert title['ok'] and title['returns'] == 'string' and title['params'] == [dict(name='e', type='value')]
    assert filled(title).strip() == (f'return ((string)SourceServices.Current.Add((object)((string)SourceServices.Current.Add('
                                     f'SourceServices.Current.{me}_getLabel("k"), (object)"/")), e));')
    # A test takes JavaScript truthiness; && and || keep their order.
    close = filled(rows['Sound.close'])
    assert f'if ((SourceServices.Current.Truthy(SourceServices.Current.{tj}_isRunning()) || this.entering)) {{' in close
    assert f'SourceServices.Current.{tj}_exit();' in close
    # `var t;` is undefined until written; numbers come from the value where JavaScript converts it.
    depth = rows['Sound.depth']
    assert depth['ok'] and depth['returns'] == 'double'
    body = filled(depth)
    assert 'object t = SourceServices.Current.Undefined;' in body and f't = SourceServices.Current.{ip}_instance_count();' in body
    assert 'return (SourceServices.Current.Greater(t, (object)2.0) ? (SourceServices.Current.Number(t) - 1.0) : 0.0);' in body
    # A member chain read is a getter; falling off the end returns undefined, so the method returns a value.
    state = rows['Sound.state']
    assert state['ok'] and state['returns'] == 'value'
    assert f'if ((!SourceServices.Current.Truthy(SourceServices.Current.Get_{tj}_state_ready()))) {{' in filled(state)
    assert filled(state).rstrip().endswith('return SourceServices.Current.Undefined;')
    # JavaScript looks a member up before it runs the arguments: with such arguments the method is resolved first.
    vu = native_methods.binding_name('Vu', len(SERVICES[:SERVICES.index('Vu=')].encode()))
    assert (f'SourceServices.Current.Invoke(SourceServices.Current.Method(SourceServices.Current.Get_{vu}(), "fireSfx"), new object[] {{ '
            f'SourceServices.Current.{me}_getLabel("x") }});') in filled(rows['Sound.nested'])
    # The class's own wrapper function is not a module.
    assert not rows['Sound.own']['ok']
    # A parameter used as a number and as a value is a value converted at each numeric use.
    mix = rows['Sound.mix']
    ot = native_methods.binding_name('ot', len(SERVICES[:SERVICES.index('ot(e,t)')].encode()))
    assert mix['ok'] and mix['params'] == [dict(name='e', type='value')]
    assert 'n = (SourceServices.Current.Number(e) * 2.0);' in filled(mix) and f'SourceServices.Current.{ot}(e, null);' in filled(mix)
    # Members of a returned value: the source runtime reads them and calls them with the value as `this`.
    stats = filled(rows['Sound.stats'])
    assert 'SourceServices.Current.Call(d, "reset", new object[] { 1.0 });' in stats
    assert 'return SourceServices.Current.Member(d, "total");' in stats and rows['Sound.stats']['returns'] == 'value'
    # A literal's truthiness is folded: minifiers write false as !1 and true as !0.
    flags = filled(rows['Sound.flags'])
    assert 'this.entering = false;' in flags and 'if (true) {' in flags and 'this.entering = (!this.entering);' in flags
    assert 'Truthy' not in flags


def test_facade_member_names_are_unique_across_methods():
    a = dict(services=[dict(start=1, name='a', kind='call', path=['b_c'], arity=0)])
    b = dict(services=[dict(start=1, name='a', kind='call', path=['b', 'c'], arity=0)])
    taken = {}
    assert native_methods.settle_uses(a, taken)[1] is None
    assert native_methods.settle_uses(b, taken)[1] == 'service member name is used by another member chain'


def test_constants_services_and_host_side_are_generated_together(tmp_path):
    rows = services_rows(tmp_path)
    owners = [dict(className='Sound', methods=[dict(name='play', kind='method', className='Sound', marker=1, returns='void',
                                                     params=[], uses=rows['Sound.play']['uses'])])]
    constants = native_methods.constants_script('Grea.Presentation.Components', owners)
    assert 'public const string Calendar = "BigDay/sfx_Calendar";' in constants and 'Drop' not in constants
    services = native_methods.services_script('Grea.Presentation.Components', owners)
    vu = native_methods.binding_name('Vu', rows['Sound.play']['uses']['services'][0]['start'])
    assert f'object {vu}_fireSfx(object a0);' in services and 'public static ISourceServices Current;' in services
    assert 'bool Truthy(object value);' in services
    field = native_methods.slot_field('Vu', rows['Sound.play']['uses']['services'][0]['start'])
    module = ('namespace Ns.Drafts {\npublic sealed partial class SourceModule_ab12\n{\n    internal dynamic ' + field +
              ' = Undefined;\n    static void Invoke() {\n        var context = new SourceModule_ab12();\n    }\n}\n}\n')
    writes = {'Assets/Game/Scripts/SourcePackage/Generated/Modules/SourceModule_ab12.cs': module.encode(),
              'Assets/Game/Scripts/SourcePackage/GreaRecovery.SourcePackage.asmdef': b'{"name": "GreaRecovery.SourcePackage"}'}
    native_methods.host_services(writes, owners, 'Ns.Values', 'Grea.Presentation.Components')
    edited = writes['Assets/Game/Scripts/SourcePackage/Generated/Modules/SourceModule_ab12.cs'].decode()
    assert 'internal static SourceModule_ab12 Current;' in edited and 'Instances++; Current ??= context;' in edited
    host = writes[native_methods.HOST_SERVICES].decode()
    assert f'Ns.Values.InvokeMember((object)Module(Ns.Drafts.SourceModule_ab12.Instances, Ns.Drafts.SourceModule_ab12.Current).{field}, "fireSfx"' in host
    assert 'public bool Truthy(object value) => Ns.Values.Truth(value);' in host
    assert 'Grea.Presentation.Components' in json.loads(writes['Assets/Game/Scripts/SourcePackage/GreaRecovery.SourcePackage.asmdef'])['references']


VALUES_STUB = (
    'namespace Ns { public static class Values { public static readonly dynamic Undefined = new object();'
    ' public static bool Truth(object v) => v != null; public static double ToNumber(object v) => 0;'
    ' public static dynamic Add(object a, object b) => a; public static bool StrictEqual(object a, object b) => a == b;'
    ' public static bool LooseEqual(object a, object b) => a == b; public static bool Less(object a, object b) => false;'
    ' public static bool LessOrEqual(object a, object b) => false; public static bool Greater(object a, object b) => false;'
    ' public static bool GreaterOrEqual(object a, object b) => false; public static dynamic Index(object v, object k) => v;'
    ' public static dynamic InvokeMember(object v, string n, object[] a) => v; public static dynamic GlobalValue(string n) => null;'
    ' public static System.Collections.Generic.IEnumerable<object> ForInKeys(object v) => new object[0];'
    ' public static object SetNamed(object r, string n, object v, bool s) => v;'
    ' public static object HostFunction(int a, System.Func<object, object[], object> b) => b;'
    ' public static bool InstanceOf(object v, object c) => false; public static dynamic Construct(object v, object[] a) => v;'
    ' public static object CallFunction(object c, object r, params object[] a) => null;'
    ' public static System.Exception Throw(object v) => new System.Exception(); public static dynamic Caught(System.Exception e) => e;'
    ' public readonly struct OperationMember { public object Invoke(object[] a) => null; }'
    ' public static object WriteProperty(object r, object k, object v) => v; public static dynamic InvokeKey(object r, object k, object[] a) => r;'
    ' public static string TypeOf(object v) => ""; public static string TypeOfGlobal(string n) => "";'
    ' public static bool HasProperty(object v, object k) => false; public static bool DeleteProperty(object v, object k) => true; public static dynamic RegExp(string s, string f) => s; public static dynamic Modulo(object a, object b) => a;'
    ' public static dynamic Bitwise(object a, object b, string o) => 0; public static int BitwiseNot(object v) => 0;'
    ' public static OperationMember ResolveOperationMember(object r, string n) => default; }'
    ' public class ValuesArray : System.Collections.Generic.List<object> {}'
    ' public class ValuesObject : System.Collections.Generic.Dictionary<string, object> {} }')


def test_components_facade_and_host_side_compile_together(tmp_path):
    dotnet = shutil.which('dotnet')
    if not dotnet:
        pytest.skip('dotnet SDK unavailable')
    from grea.recovery.prefab.static.prefab_static_carriers import native_component_script
    rows = services_rows(tmp_path)
    methods, taken = [], {}
    for name in NAMES:
        row = rows['Sound.' + name]
        if not row['ok']:
            continue
        names, reason = native_methods.settle_uses(row['uses'], taken)
        assert reason is None
        methods.append(dict(name=name, kind='method', className='Sound', returns=row['returns'], params=row['params'],
                            body=native_methods.fill(row['body'], names), uses=row['uses'], marker=row['marker']))
    assert {m['name'] for m in methods} == {'play', 'level', 'hit', 'title', 'close', 'depth', 'state', 'nested', 'mix', 'stats', 'flags'}
    entry = dict(script='Sound', className='Sound', nativeMethods=methods,
                 fields=[dict(name='entering', csName='entering', storage='bool', initial=False, kind='boolean')])
    owners = [dict(className='Sound', methods=methods)]
    ns = 'Grea.Presentation.Components'
    slots = sorted({native_methods.slot_field(s['name'], s['start']) for s in native_methods.used(owners, 'services')})
    module = ('namespace Ns.Drafts {\npublic sealed partial class SourceModule_ab12\n{\n' +
              ''.join(f'    internal dynamic {slot} = null;\n' for slot in slots) +
              '    static void Invoke() {\n        var context = new SourceModule_ab12();\n    }\n}\n}\n')
    writes = {'Assets/Game/Scripts/SourcePackage/Generated/Modules/SourceModule_ab12.cs': module.encode()}
    native_methods.host_services(writes, owners, 'Ns.Values', ns)
    out = Path(tempfile.mkdtemp(dir=tmp_path))
    (out / 'Stubs.cs').write_text(
        'namespace UnityEngine { public class Object {} public class Component : Object { public GameObject gameObject; } '
        'public class Behaviour : Component {} public class MonoBehaviour : Behaviour {} public class GameObject : Object {} }'
        'namespace UnityEngine.UI { public class Graphic : UnityEngine.MonoBehaviour {} }' + VALUES_STUB)
    (out / 'Nodes.cs').write_text(native_methods.nodes_script(ns))
    (out / 'Constants.cs').write_text(native_methods.constants_script(ns, owners))
    (out / 'Services.cs').write_text(native_methods.services_script(ns, owners))
    (out / 'Sound.cs').write_text(native_component_script(entry))
    (out / 'Module.cs').write_bytes(writes['Assets/Game/Scripts/SourcePackage/Generated/Modules/SourceModule_ab12.cs'])
    (out / 'Host.cs').write_bytes(writes[native_methods.HOST_SERVICES])
    # The export writes the forwards beside the host services; Direct reads their table.
    (out / 'Forwards.cs').write_text(native_methods.forwards_script([]))
    (out / 'Probe.csproj').write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Library</OutputType>'
                                      '<TargetFramework>net8.0</TargetFramework><Nullable>disable</Nullable></PropertyGroup></Project>')
    (out / 'NuGet.Config').write_text('<configuration><packageSources><clear /></packageSources></configuration>')
    result = subprocess.run([dotnet, 'build', str(out / 'Probe.csproj'), '--property:RestoreConfigFile=' + str(out / 'NuGet.Config')],
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout[-3000:]


DATA = (
    '!function(){var Ip,Vu;var c=function(){function i(){}'
    'i.prototype.day=function(){var e=Ip.instance.current();return ""+config.Series.getById(e).orderDay;};'
    'i.prototype.known=function(e){if(config.Series.getById(e))return 1;return 0;};'
    'i.prototype.rate=function(){return config.Settings.config.rate*2;};'
    'i.prototype.leak=function(e){Vu.fireSfx(config.Series.getById(e));};'
    'i.prototype.back=function(e){return config.Series.getById(e);};'
    'i.prototype.other=function(e){return config.Series.getById(e).missing;};'
    'i.prototype.word=function(){return config.Series.getById("a");};'
    'return i}();}();'
)
DATA_NAMES = ('day', 'known', 'rate', 'leak', 'back', 'other', 'word')
DATA_TABLES = [dict(namespace='config', name='Series', kind='keyed', key='id', lookups=['getById'],
                    fields=[dict(name='id', type='double', initial=0), dict(name='orderDay', type='double', initial=0),
                            dict(name='lock', type='string', initial='')]),
               dict(namespace='config', name='Settings', kind='single', fields=[dict(name='rate', type='double', initial=1)])]


def data_rows(tmp_path):
    from grea.recovery.code.js import data_tables
    path = tmp_path / 'game.js'
    path.write_text(DATA)
    starts = {n: len(DATA[:DATA.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in DATA_NAMES}
    methods = [dict(key='View.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {} for m in methods},
                                                tables=data_tables.converter_tables(DATA_TABLES))).encode())
    return {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}


def test_converted_methods_read_csharp_data_tables(tmp_path):
    rows = data_rows(tmp_path)
    day = rows['View.day']
    assert day['ok'] and day['returns'] == 'string' and day['uses']['data'] == [{'global': 'config', 'table': 'Series'}]
    # A key that is a source value finds a record as the source Map would; a declared field keeps its type.
    assert 'SourceData.config.Series.getById((object)e).orderDay' in filled(day)
    # A record as a test is whether the lookup found one.
    assert 'if ((SourceData.config.Series.getById((object)e) != null)) {' in filled(rows['View.known'])
    assert 'return (SourceData.config.Settings.config.rate * 2.0);' in filled(rows['View.rate'])
    # A C# record leaving converted code is the source record it copies; only declared fields exist.
    assert 'SourceServices.Current.SourceRecord(SourceData.config.Series.getById((object)e))' in filled(rows['View.leak'])
    assert rows['View.back']['returns'] == 'value' and 'return SourceServices.Current.SourceRecord(' in filled(rows['View.back'])
    assert not rows['View.other']['ok'] and 'not a declared field' in rows['View.other']['unresolved']
    # A key of another type than the table's key cannot be passed as that type.
    assert not rows['View.word']['ok']


def test_component_reading_data_tables_compiles(tmp_path):
    dotnet = shutil.which('dotnet')
    if not dotnet:
        pytest.skip('dotnet SDK unavailable')
    from grea.recovery.code.js import data_tables
    from grea.recovery.prefab.static.prefab_static_carriers import native_component_script
    rows = data_rows(tmp_path)
    methods = []
    for name in ('day', 'known', 'rate'):
        row = rows['View.' + name]
        methods.append(dict(name=name, kind='method', className='View', returns=row['returns'], params=row['params'],
                            body=filled(row), uses=row['uses']))
    entry = dict(script='View', className='View', fields=[], nativeMethods=methods)
    owners = [dict(className='View', methods=methods)]
    ns = 'Grea.Presentation.Components'
    component = native_component_script(entry)
    assert component.startswith('using UnityEngine;\nusing SourceData = Grea.Gameplay.Data;\n')
    out = Path(tempfile.mkdtemp(dir=tmp_path))
    (out / 'Stubs.cs').write_text(
        'namespace UnityEngine { public class Object {} public class Component : Object { public GameObject gameObject; } '
        'public class Behaviour : Component {} public class MonoBehaviour : Behaviour {} public class GameObject : Object {} }'
        'namespace UnityEngine.UI { public class Graphic : UnityEngine.MonoBehaviour {} }')
    (out / 'Nodes.cs').write_text(native_methods.nodes_script(ns))
    (out / 'Services.cs').write_text(native_methods.services_script(ns, owners))
    (out / 'View.cs').write_text(component)
    for path, data in data_tables.files(DATA_TABLES).items():
        if path.endswith('.cs'):
            (out / Path(path).name).write_bytes(data)
    # The keyed tables keep their records in the framework's KeyedTable.
    framework = Path(__file__).parents[4] / 'tools/unity/framework/packages/com.grea.framework/Runtime/Game/Contracts'
    for name in ('Json.cs', 'ConfigTables.cs'):
        (out / name).write_bytes((framework / name).read_bytes())
    (out / 'Probe.csproj').write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Library</OutputType>'
                                      '<TargetFramework>net8.0</TargetFramework><Nullable>disable</Nullable></PropertyGroup></Project>')
    (out / 'NuGet.Config').write_text('<configuration><packageSources><clear /></packageSources></configuration>')
    result = subprocess.run([dotnet, 'build', str(out / 'Probe.csproj'), '--property:RestoreConfigFile=' + str(out / 'NuGet.Config')],
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout[-3000:]


ENGINE = (
    '!function(){var cC;var c=function(){function i(){}'
    'i.prototype.hide=function(){this.node.removeFromParent();};'
    'i.prototype.halt=function(){this.anim.stop();};'
    'i.prototype.show=function(e){cC.loadIcon(e,this.icon),this.anim.play("Tip");};'
    'i.prototype.top=function(){return this.node.parent;};'
    'i.prototype.has=function(){return this.panel?1:0;};'
    'return i}();}();'
)
ENGINE_NAMES = ('hide', 'halt', 'show', 'top', 'has')


def engine_rows(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(ENGINE)
    starts = {n: len(ENGINE[:ENGINE.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in ENGINE_NAMES}
    methods = [dict(key='Tip.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    refs = {'anim': 'UnityEngine.Component', 'icon': 'UnityEngine.UI.Image', 'panel': 'UnityEngine.GameObject'}
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {} for m in methods},
                                                refs={m['key']: refs for m in methods})).encode())
    return {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}


def test_engine_objects_are_source_values_reached_through_the_node_interface(tmp_path):
    rows = engine_rows(tmp_path)
    assert all(rows['Tip.' + n]['ok'] for n in ENGINE_NAMES), {n: rows['Tip.' + n].get('unresolved') for n in ENGINE_NAMES}
    assert filled(rows['Tip.hide']).strip() == \
        'SourceServices.Current.Call(SourceNodes.Current.SourceNode(gameObject), "removeFromParent", new object[] {  });'
    assert 'SourceServices.Current.Call(SourceNodes.Current.Held(this.anim), "stop", new object[] {  });' in filled(rows['Tip.halt'])
    # A held component passed to a service is the source component the field reads.
    show = filled(rows['Tip.show'])
    assert 'SourceNodes.Current.Held(this.icon));' in show and '"play", new object[] { "Tip" });' in show
    assert 'return SourceServices.Current.Member(SourceNodes.Current.SourceNode(gameObject), "parent");' in filled(rows['Tip.top'])
    assert 'SourceServices.Current.Truthy(SourceNodes.Current.Held(this.panel))' in filled(rows['Tip.has'])


def test_component_calling_engine_objects_compiles(tmp_path):
    dotnet = shutil.which('dotnet')
    if not dotnet:
        pytest.skip('dotnet SDK unavailable')
    from grea.recovery.prefab.static.prefab_static_carriers import native_component_script
    rows = engine_rows(tmp_path)
    methods = [dict(name=n, kind='method', className='Tip', returns=rows['Tip.' + n]['returns'], params=rows['Tip.' + n]['params'],
                    body=filled(rows['Tip.' + n]), uses=rows['Tip.' + n]['uses']) for n in ENGINE_NAMES]
    entry = dict(script='Tip', className='Tip', nativeMethods=methods, fields=[
        dict(name='anim', csName='anim', storage='UnityEngine.Component', initial=None, kind='component'),
        dict(name='icon', csName='icon', storage='UnityEngine.UI.Image', initial=None, kind='component'),
        dict(name='panel', csName='panel', storage='UnityEngine.GameObject', initial=None, kind='node')])
    ns = 'Grea.Presentation.Components'
    out = Path(tempfile.mkdtemp(dir=tmp_path))
    (out / 'Stubs.cs').write_text(
        'namespace UnityEngine { public class Object {} public class Component : Object { public GameObject gameObject; } '
        'public class Behaviour : Component {} public class MonoBehaviour : Behaviour {} public class GameObject : Object {} }'
        'namespace UnityEngine.UI { public class Graphic : UnityEngine.MonoBehaviour {} public class Image : Graphic {} }')
    (out / 'Nodes.cs').write_text(native_methods.nodes_script(ns))
    (out / 'Services.cs').write_text(native_methods.services_script(ns, [dict(className='Tip', methods=methods)]))
    (out / 'Tip.cs').write_text(native_component_script(entry))
    (out / 'Probe.csproj').write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Library</OutputType>'
                                      '<TargetFramework>net8.0</TargetFramework><Nullable>disable</Nullable></PropertyGroup></Project>')
    (out / 'NuGet.Config').write_text('<configuration><packageSources><clear /></packageSources></configuration>')
    result = subprocess.run([dotnet, 'build', str(out / 'Probe.csproj'), '--property:RestoreConfigFile=' + str(out / 'NuGet.Config')],
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout[-3000:]


def test_logical_operands_assignments_and_return_sequences(tmp_path):
    source = ('!function(){var Ip;var c=function(){function i(){}'
              'i.prototype.pick=function(e){return e||Ip.instance.fallback();};'
              'i.prototype.both=function(e){return e&&e.ready;};'
              'i.prototype.keep=function(){var t;return null===(t=Ip.instance.data())?0:1;};'
              'i.prototype.seq=function(){return Ip.instance.reset(),2;};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    names = ('pick', 'both', 'keep', 'seq')
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in names}
    methods = [dict(key='L.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {} for m in methods})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    assert all(rows['L.' + n]['ok'] for n in names), {n: rows['L.' + n].get('unresolved') for n in names}
    ip = native_methods.binding_name('Ip', len(source[:source.index('Ip;')].encode()))
    # The right operand runs only when JavaScript would run it.
    assert f'return SourceServices.Current.Or(e, () => SourceServices.Current.{ip}_instance_fallback());' in filled(rows['L.pick'])
    assert 'return SourceServices.Current.And(e, () => SourceServices.Current.Member(e, "ready"));' in filled(rows['L.both'])
    assert f'SourceServices.Current.Same(null, (t = SourceServices.Current.{ip}_instance_data()))' in filled(rows['L.keep'])
    seq = filled(rows['L.seq'])
    assert f'SourceServices.Current.{ip}_instance_reset();\n' in seq and seq.rstrip().endswith('return 2.0;')


def test_free_names_are_source_runtime_globals(tmp_path):
    source = ('!function(){var c=function(){function i(){}'
              'i.prototype.anim=function(){return this.node.getComponent(cc.Animation);};'
              'i.prototype.local=function(){var cc=1;return cc;};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in ('anim', 'local')}
    methods = [dict(key='G.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {} for m in methods})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    # Reading `cc.Animation` may run a getter, so the method is resolved before the argument is read.
    assert ('SourceServices.Current.Invoke(SourceServices.Current.Method(SourceNodes.Current.SourceNode(gameObject), "getComponent"), '
            'new object[] { SourceServices.Current.Member(SourceServices.Current.Global("cc"), "Animation") });') in filled(rows['G.anim'])
    # A declared name is never a global.
    assert rows['G.local']['ok'] and 'Global' not in filled(rows['G.local'])


def test_self_values_member_writes_and_strictness(tmp_path):
    source = ('!function(){"use strict";var Ip;var c=function(){function i(){}'
              'i.prototype.share=function(){Ip.instance.register(this);};'
              'i.prototype.again=function(){this.refresh(1);};'
              'i.prototype.mark=function(){var t=Ip.instance.data();t.angle=this.total;};'
              'i.prototype.wrong=function(){this.total="x";};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    names = ('share', 'again', 'mark', 'wrong')
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in names}
    methods = [dict(key='S.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {'total': 'double'} for m in methods})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    # `this` as a value is the component's source object; a method that stays in the host runs there.
    assert 'SourceNodes.Current.Self(this)' in filled(rows['S.share'])
    assert 'SourceServices.Current.Call(SourceNodes.Current.Self(this), "refresh", new object[] { 1.0 });' in filled(rows['S.again'])
    # A write to a source value is the source runtime's, strict as the enclosing "use strict" makes it.
    assert 'SourceServices.Current.Set(t, "angle", (object)this.total, true);' in filled(rows['S.mark'])
    # A typed field written with another type would leave converted code reading a stale component value.
    assert not rows['S.wrong']['ok']


CLOSURES = (
    '!function(){var Vu,xu;var c=function(){function i(){}'
    'i.prototype.listen=function(){var e=this;this.node.on("touch-end",function(){e.sound&&"click"==e.sound&&Vu.fireSfx("Click");});};'
    'i.prototype.each=function(){var e,t=this;e=this.node.children;e.forEach(function(e){t.count=t.count+1;e.opacity=0;});};'
    'i.prototype.later=function(){var e=this;Vu.after(function(){return this.ready;},function(){e=null;});};'
    'i.prototype.arrow=function(){Vu.after(()=>this.count);};'
    'i.prototype.alias=function(){var t=this;Vu.after(function(){t.refresh(1);t.panel.active=!1;});};'
    'i.prototype.alert=function(){Vu.alert({title:"t",count:this.count,list:[1,"a"]});};'
    'return i}();}();'
)
CLOSURE_NAMES = ('listen', 'each', 'later', 'arrow', 'alias', 'alert')


def closure_rows(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(CLOSURES)
    starts = {n: len(CLOSURES[:CLOSURES.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in CLOSURE_NAMES}
    methods = [dict(key='C.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {'sound': 'string', 'count': 'double'} for m in methods})).encode())
    return {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}


def test_closures_are_source_functions_with_the_component_as_their_alias(tmp_path):
    rows = closure_rows(tmp_path)
    assert all(rows['C.' + n]['ok'] for n in CLOSURE_NAMES), {n: rows['C.' + n].get('unresolved') for n in CLOSURE_NAMES}
    listen = filled(rows['C.listen'])
    # `var e = this` is the component: its typed fields stay typed inside the callback.
    assert 'SourceServices.Current.Function(0, (__self1, __args1) =>' in listen and '/*<closure>*/' not in listen
    assert 'if ((SourceServices.Current.Truthy((object)this.sound) && ("click" == this.sound))) {' in listen
    assert 'return SourceServices.Current.Undefined;' in listen
    each = filled(rows['C.each'])
    # The callback's parameter shadows the method's local under a C# name of its own.
    assert 'object e_1 = SourceServices.Current.Arg(__args1, 0);' in each
    assert 'this.count = (this.count + 1.0);' in each and 'SourceServices.Current.Set(e_1, "opacity", (object)0.0, false);' in each
    # Inside a plain function `this` is the receiver; a written alias is an ordinary local.
    later = filled(rows['C.later'])
    assert 'return SourceServices.Current.Member(__self1, "ready");' in later and 'e = null;' in later
    assert 'e = SourceNodes.Current.Self(this);' in later
    # An arrow function keeps the component as `this`.
    assert 'return (object)this.count;' in filled(rows['C.arrow'])
    # An alias is never a module binding: its methods are the component's, and its members are the component's.
    alias = filled(rows['C.alias'])
    assert 'SourceServices.Current.Call(SourceNodes.Current.Self(this), "refresh", new object[] { 1.0 });' in alias
    assert 'SourceServices.Current.Set(SourceServices.Current.Member(SourceNodes.Current.Self(this), "panel"), "active", (object)false, false);' in alias
    # Literals are new source objects and arrays, as the drafts build them.
    assert ('SourceServices.Current.Object(new string[] { "title", "count", "list" }, new object[] { (object)"t", (object)this.count, '
            'SourceServices.Current.Array(new object[] { (object)1.0, (object)"a" }) })') in filled(rows['C.alert'])


def test_component_with_closures_compiles(tmp_path):
    dotnet = shutil.which('dotnet')
    if not dotnet:
        pytest.skip('dotnet SDK unavailable')
    from grea.recovery.prefab.static.prefab_static_carriers import native_component_script
    rows = closure_rows(tmp_path)
    methods = [dict(name=n, kind='method', className='C', returns=rows['C.' + n]['returns'], params=rows['C.' + n]['params'],
                    body=filled(rows['C.' + n]), uses=rows['C.' + n]['uses']) for n in CLOSURE_NAMES]
    entry = dict(script='C', className='C', nativeMethods=methods, fields=[
        dict(name='sound', csName='sound', storage='string', initial='', kind='string'),
        dict(name='count', csName='count', storage='double', initial=0, kind='number')])
    ns = 'Grea.Presentation.Components'
    out = Path(tempfile.mkdtemp(dir=tmp_path))
    (out / 'Stubs.cs').write_text(
        'namespace UnityEngine { public class Object {} public class Component : Object { public GameObject gameObject; } '
        'public class Behaviour : Component {} public class MonoBehaviour : Behaviour {} public class GameObject : Object {} }'
        'namespace UnityEngine.UI { public class Graphic : UnityEngine.MonoBehaviour {} }')
    (out / 'Nodes.cs').write_text(native_methods.nodes_script(ns))
    (out / 'Services.cs').write_text(native_methods.services_script(ns, [dict(className='C', methods=methods)]))
    (out / 'C.cs').write_text(native_component_script(entry))
    (out / 'Probe.csproj').write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Library</OutputType>'
                                      '<TargetFramework>net8.0</TargetFramework><Nullable>disable</Nullable></PropertyGroup></Project>')
    (out / 'NuGet.Config').write_text('<configuration><packageSources><clear /></packageSources></configuration>')
    result = subprocess.run([dotnet, 'build', str(out / 'Probe.csproj'), '--property:RestoreConfigFile=' + str(out / 'NuGet.Config')],
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout[-3000:]


def test_compiled_async_helpers_are_recognized_by_shape(tmp_path):
    source = ('!function(){function o(e,t,i,n){return new(i||(i=Promise))(function(o,r){function a(e){try{l(n.next(e));}'
              'catch(e){r(e);}}function s(e){try{l(n.throw(e));}catch(e){r(e);}}function l(e){}l((n=n.apply(e,t||[])).next());});}'
              'function r(e,t){var i,n,o,r,a={label:0,sent:function sent(){return o[1];},trys:[],ops:[]};return r;}'
              'var c=function(){function i(){}'
              'i.prototype.load=function(){return o(this,void 0,void 0,function(){return r(this,function(e){return[2];});});};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    start = len(source[:source.index('i.prototype.load=') + len('i.prototype.load=')].encode())
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=[dict(key='A.load', start=start, kind='method', name='load')],
                                                fields={'A.load': {}})).encode())
    row = json.loads(proc.stdout.decode().splitlines()[0])
    # The whole pattern is an async body; only a call to a helper outside that shape stays in the host.
    assert row['ok'] and 'SourceServices.Current.Async(async () =>' in row['body']


ASYNC = (
    '!function(){"use strict";function o(e,t,i,n){return new(i||(i=Promise))(function(o,r){function a(e){try{l(n.next(e));}'
    'catch(e){r(e);}}function s(e){try{l(n.throw(e));}catch(e){r(e);}}function l(e){}l((n=n.apply(e,t||[])).next());});}'
    'function r(e,t){var i,n,o,r,a={label:0,sent:function sent(){return o[1];},trys:[],ops:[]};return r;}var Ip,kW;'
    'var c=function(){function i(){}'
    'i.prototype.plain=function(){return o(this,void 0,void 0,function(){return r(this,function(e){return this.count=1,[2];});});};'
    'i.prototype.click=function(){return o(this,void 0,void 0,function(){return r(this,function(e){switch(e.label){case 0:return[4,this.ask()];'
    'case 1:return e.sent()?(kW.go(""),[2]):[2];}});});};'
    'i.prototype.maybe=function(){return o(this,void 0,void 0,function(){return r(this,function(e){switch(e.label){case 0:'
    'return this.count>0?[4,Ip.wait(1)]:[3,2];case 1:e.sent(),e.label=2;case 2:return[2,this.count];}});});};'
    'i.prototype.guard=function(){return o(this,void 0,void 0,function(){var n;return r(this,function(e){switch(e.label){case 0:'
    'n=null,e.label=1;case 1:return e.trys.push([1,3,,4]),[4,Ip.wait(1)];case 2:return e.sent(),[3,4];'
    'case 3:return e.sent(),n=Ip.fail(),[3,4];case 4:return[2,n];}});});};'
    'i.prototype.final=function(){return o(this,void 0,void 0,function(){return r(this,function(e){switch(e.label){case 0:'
    'return e.trys.push([0,,1,2]),[4,Ip.wait(1)];case 1:return[7];case 2:return[2];}});});};'
    # A catch region that rethrows what it caught ends in a throw: it falls into no other case.
    'i.prototype.rethrow=function(){return o(this,void 0,void 0,function(){var n;return r(this,function(e){switch(e.label){case 0:'
    'return e.trys.push([0,2,,3]),[4,Ip.wait(1)];case 1:return e.sent(),[3,3];case 2:throw n=e.sent(),this.count=0,n;case 3:return[2];}});});};'
    # A switch of the source inside one state of the machine: its break leaves it, its return ends the async function.
    'i.prototype.pick=function(t){return o(this,void 0,void 0,function(){return r(this,function(e){switch(e.label){case 0:'
    'switch(t){case 1:this.count=2;break;case 2:return[2,this.count];default:this.count=0;}return[4,Ip.wait(1)];'
    'case 1:return e.sent(),[2];}});});};'
    'return i}();}();'
)
ASYNC_NAMES = ('plain', 'click', 'maybe', 'guard', 'final', 'rethrow', 'pick')


def async_rows(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(ASYNC)
    starts = {n: len(ASYNC[:ASYNC.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in ASYNC_NAMES}
    methods = [dict(key='A.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {'count': 'double'} for m in methods})).encode())
    return {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}


def test_compiled_async_functions_become_csharp_async_bodies(tmp_path):
    rows = async_rows(tmp_path)
    for name in ('plain', 'click', 'maybe'):
        assert rows['A.' + name]['ok'] and rows['A.' + name]['returns'] == 'value', rows['A.' + name]
    plain = filled(rows['A.plain'])
    assert plain.lstrip().startswith('return SourceServices.Current.Async(async () =>') and 'this.count = 1.0;' in plain
    click = filled(rows['A.click'])
    # Each await resumes at the next case; a jump to the very next line is a fall-through and leaves no label.
    assert '__sent1 = await SourceServices.Current.Await(SourceServices.Current.Call(SourceNodes.Current.Self(this), "ask", new object[] {  }));' in click
    assert 'goto' not in click and 'if (SourceServices.Current.Truthy(__sent1)) {' in click
    maybe = filled(rows['A.maybe'])
    # A jump past an await keeps its label; reaching case 2 by falling through needs none.
    assert 'goto L1_2;' in maybe and 'L1_2: ;' in maybe and 'return (object)this.count;' in maybe
    # `e.sent(), e.label = 2` falling into case 2: the discarded value leaves no statement and the jump folds away.
    assert 'L1_1: ;\n' in maybe and '__sent1;' not in maybe
    # A try region of the state machine is a C# try block; its catch starts with the error as the await result.
    guard = filled(rows['A.guard'])
    assert rows['A.guard']['ok'] and 'try {' in guard and '} catch (System.Exception __error1) {' in guard
    assert '__sent1 = SourceServices.Current.Caught(__error1);' in guard and 'return n;' in guard
    # A finally region is a C# finally block: resuming at its start leaves the try, and C# runs it on the way out.
    final = filled(rows['A.final'])
    assert rows['A.final']['ok'] and 'try {' in final and '} finally {' in final and 'goto L1_2;' in final
    assert final.index('} finally {') < final.index('L1_2: ;')
    rethrow = filled(rows['A.rethrow'])
    assert rows['A.rethrow']['ok'], rows['A.rethrow']
    catch = rethrow.index('} catch (System.Exception __error1) {')
    assert rethrow.index('throw SourceServices.Current.Throw(', catch) < rethrow.index('L1_3: ;') and '(this.count = 0.0)' in rethrow
    pick = filled(rows['A.pick'])
    assert rows['A.pick']['ok'], rows['A.pick']
    assert 'switch (__case' in pick and 'goto case 1;' in pick and 'return (object)this.count;' in pick and 'break;' in pick


def test_component_with_async_bodies_compiles(tmp_path):
    dotnet = shutil.which('dotnet')
    if not dotnet:
        pytest.skip('dotnet SDK unavailable')
    from grea.recovery.prefab.static.prefab_static_carriers import native_component_script
    rows = async_rows(tmp_path)
    methods = []
    for name in ASYNC_NAMES:
        names, reason = native_methods.settle_uses(rows['A.' + name]['uses'])
        methods.append(dict(name=name, kind='method', className='A', returns=rows['A.' + name]['returns'], params=rows['A.' + name]['params'],
                            body=native_methods.fill(rows['A.' + name]['body'], names), uses=rows['A.' + name]['uses']))
    entry = dict(script='A', className='A', nativeMethods=methods,
                 fields=[dict(name='count', csName='count', storage='double', initial=0, kind='number')])
    ns = 'Grea.Presentation.Components'
    owners = [dict(className='A', methods=methods)]
    slots = sorted({native_methods.slot_field(s['name'], s['start']) for s in native_methods.used(owners, 'services')})
    module = ('namespace Ns.Drafts {\npublic sealed partial class SourceModule_ab12\n{\n' +
              ''.join(f'    internal dynamic {slot} = null;\n' for slot in slots) +
              '    static void Invoke() {\n        var context = new SourceModule_ab12();\n    }\n}\n}\n')
    writes = {'Assets/Game/Scripts/SourcePackage/Generated/Modules/SourceModule_ab12.cs': module.encode()}
    native_methods.host_services(writes, owners, 'Ns.Values', ns)
    out = Path(tempfile.mkdtemp(dir=tmp_path))
    (out / 'Stubs.cs').write_text(
        'namespace UnityEngine { public class Object {} public class Component : Object { public GameObject gameObject; } '
        'public class Behaviour : Component {} public class MonoBehaviour : Behaviour {} public class GameObject : Object {} }'
        'namespace UnityEngine.UI { public class Graphic : UnityEngine.MonoBehaviour {} }' + VALUES_STUB)
    (out / 'Nodes.cs').write_text(native_methods.nodes_script(ns))
    (out / 'Services.cs').write_text(native_methods.services_script(ns, owners))
    (out / 'A.cs').write_text(native_component_script(entry))
    (out / 'Module.cs').write_bytes(writes['Assets/Game/Scripts/SourcePackage/Generated/Modules/SourceModule_ab12.cs'])
    (out / 'Host.cs').write_bytes(writes[native_methods.HOST_SERVICES])
    # The export writes the forwards beside the host services; Direct reads their table.
    (out / 'Forwards.cs').write_text(native_methods.forwards_script([]))
    (out / 'Probe.csproj').write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Library</OutputType>'
                                      '<TargetFramework>net8.0</TargetFramework><Nullable>disable</Nullable></PropertyGroup></Project>')
    (out / 'NuGet.Config').write_text('<configuration><packageSources><clear /></packageSources></configuration>')
    result = subprocess.run([dotnet, 'build', str(out / 'Probe.csproj'), '--property:RestoreConfigFile=' + str(out / 'NuGet.Config')],
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout[-3000:]


def test_ordered_calls_updates_sequences_new_and_try(tmp_path):
    source = ('!function(){var ot,Me;var c=function(){function i(){}'
              'i.prototype.icon=function(e){ot(this.icon,"Texture/lv"+e.lv);};'
              'i.prototype.label=function(e){this.title.setText(Me.getLabel("k",e.minutes));};'
              'i.prototype.next=function(){return ++this.version;};'
              'i.prototype.add=function(){this.version+=2;this.version++;};'
              'i.prototype.seq=function(e){return(this.mark(e),e.ready);};'
              'i.prototype.run=function(t){t();};'
              'i.prototype.make=function(){return new cc.Color(1,2,3);};'
              'i.prototype.safe=function(){try{Me.load();}catch(e){Me.report(e);}finally{this.version=0;}};'
              'i.prototype.fail=function(){throw new Error("x");};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    names = ('icon', 'label', 'next', 'add', 'seq', 'run', 'make', 'safe', 'fail')
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in names}
    methods = [dict(key='O.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {'version': 'double'} for m in methods},
                                                refs={m['key']: {'icon': 'UnityEngine.UI.Image', 'title': 'UnityEngine.Component'} for m in methods})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    assert all(rows['O.' + n]['ok'] for n in names), {n: rows['O.' + n].get('unresolved') for n in names}
    ot = native_methods.binding_name('ot', len(source[:source.index('ot,')].encode()))
    # Arguments that run source code (here `+` on a source value) come after the function is read, as in JavaScript.
    assert f'SourceServices.Current.Apply(SourceServices.Current.Get_{ot}(), new object[] {{ ' in filled(rows['O.icon'])
    assert ('SourceServices.Current.Invoke(SourceServices.Current.Method(SourceNodes.Current.Held(this.title), "setText"), new object[] { '
            in filled(rows['O.label']))
    assert 'return (++this.version);' in filled(rows['O.next'])
    assert 'this.version += 2.0;' in filled(rows['O.add']) and 'this.version++;' in filled(rows['O.add'])
    # `return (a, b)` runs a as a statement; a sequence inside an expression keeps its order through Seq.
    assert filled(rows['O.seq']).strip().split('\n')[1].strip() == 'return SourceServices.Current.Member(e, "ready");'
    assert 'SourceServices.Current.Apply(t, new object[] {  });' in filled(rows['O.run'])
    assert 'SourceServices.Current.New(SourceServices.Current.Member(SourceServices.Current.Global("cc"), "Color"), new object[] { 1.0, 2.0, 3.0 })' in filled(rows['O.make'])
    safe = filled(rows['O.safe'])
    assert '} catch (System.Exception __error1) {' in safe and 'object e = SourceServices.Current.Caught(__error1);' in safe and '} finally {' in safe
    assert 'throw SourceServices.Current.Throw(SourceServices.Current.New(SourceServices.Current.Global("Error"), new object[] { "x" }));' in filled(rows['O.fail'])


def test_runtime_value_fields_and_keyword_fields(tmp_path):
    source = ('!function(){var c=function(){function i(){}'
              'i.prototype.keep=function(e){this.cache=e;return this.cache;};'
              'i.prototype.flag=function(){this.lock=this.lock+1;};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in ('keep', 'flag')}
    methods = [dict(key='V.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {'cache': 'value', 'lock': 'double'} for m in methods})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    # A runtime field holds any source value; a field named like a C# keyword is its verbatim member.
    assert 'this.cache = e;' in rows['V.keep']['body'] and 'return this.cache;' in rows['V.keep']['body']
    assert 'this.@lock = (this.@lock + 1.0);' in rows['V.flag']['body']


def test_loops_parameter_writes_and_module_values(tmp_path):
    source = ('!function(){var Ip,o;var c=function(){function i(){}'
              'i.prototype.sum=function(e){for(var t=0,n=0;n<e;n++){if(n==3)continue;if(n>8)break;t+=n;}return t;};'
              'i.prototype.wait=function(){var e=0;while(e<3)e++;do{e--;}while(e>0);return e;};'
              'i.prototype.def=function(e){void 0===e&&(e=!1);return e;};'
              'i.prototype.keep=function(e){o.instance=e;Ip.register(o);};'
              'i.prototype.chain=function(e){var t=(e.ready=!0);return this.last=t;};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    names = ('sum', 'wait', 'def', 'keep', 'chain')
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in names}
    methods = [dict(key='L.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {'last': 'value'} for m in methods})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    assert all(rows['L.' + n]['ok'] for n in names), {n: rows['L.' + n].get('unresolved') for n in names}
    total = filled(rows['L.sum'])
    # The for loop's update runs at the end of each pass and before each continue.
    assert 'for (; (n < e); ) {' in total and 'n++;\n' in total and total.count('n++;') == 2 and 'break;' in total
    assert 'while ((e < 3.0)) {' in filled(rows['L.wait']) and '} while ((e > 0.0));' in filled(rows['L.wait'])
    # The default-parameter idiom writes the parameter, which is then a source value.
    assert rows['L.def']['params'] == [dict(name='e', type='value')] and 'e = (object)false;' in filled(rows['L.def'])
    # An assignment used as a value is its right-hand side.
    chain = filled(rows['L.chain'])
    assert 't = SourceServices.Current.Assign(e, "ready", (object)true, false);' in chain and 'return (this.last = t);' in chain
    compile_component(tmp_path, 'L', rows, names, fields=[dict(name='last', csName='last', storage='object', initial=None, kind='value')])
    o = native_methods.binding_name('o', len(source[:source.index('o;')].encode()))
    keep = filled(rows['L.keep'])
    assert f'SourceServices.Current.Set(SourceServices.Current.Get_{o}(), "instance", e, false);' in keep
    assert f'SourceServices.Current.Get_{o}()' in keep.split('\n')[-1]


def compile_component(tmp_path, cls, rows, names, fields=()):
    """Build one generated component with the node interface, the facade and its host side."""
    dotnet = shutil.which('dotnet')
    if not dotnet:
        return
    from grea.recovery.prefab.static.prefab_static_carriers import native_component_script
    methods = []
    for name in names:
        row = rows[cls + '.' + name]
        names_, _ = native_methods.settle_uses(row['uses'])
        methods.append(dict(name=name, kind='method', className=cls, returns=row['returns'], params=row['params'],
                            body=native_methods.fill(row['body'], names_), uses=row['uses']))
    ns = 'Grea.Presentation.Components'
    owners = [dict(className=cls, methods=methods)]
    slots = sorted({native_methods.slot_field(s['name'], s['start']) for s in native_methods.used(owners, 'services')})
    module = ('namespace Ns.Drafts {\npublic sealed partial class SourceModule_ab12\n{\n' +
              ''.join(f'    internal dynamic {slot} = null;\n' for slot in slots) +
              '    static void Invoke() {\n        var context = new SourceModule_ab12();\n    }\n}\n}\n')
    writes = {'Assets/Game/Scripts/SourcePackage/Generated/Modules/SourceModule_ab12.cs': module.encode()}
    native_methods.host_services(writes, owners, 'Ns.Values', ns)
    out = Path(tempfile.mkdtemp(dir=tmp_path))
    (out / 'Stubs.cs').write_text(
        'namespace UnityEngine { public class Object {} public class Component : Object { public GameObject gameObject; } '
        'public class Behaviour : Component {} public class MonoBehaviour : Behaviour {} public class GameObject : Object {} }'
        'namespace UnityEngine.UI { public class Graphic : UnityEngine.MonoBehaviour {} }' + VALUES_STUB)
    (out / 'Nodes.cs').write_text(native_methods.nodes_script(ns))
    (out / 'Services.cs').write_text(native_methods.services_script(ns, owners))
    (out / 'C.cs').write_text(native_component_script(dict(script=cls, className=cls, nativeMethods=methods, fields=list(fields))))
    (out / 'Module.cs').write_bytes(writes['Assets/Game/Scripts/SourcePackage/Generated/Modules/SourceModule_ab12.cs'])
    (out / 'Host.cs').write_bytes(writes[native_methods.HOST_SERVICES])
    # The export writes the forwards beside the host services; Direct reads their table.
    (out / 'Forwards.cs').write_text(native_methods.forwards_script([]))
    (out / 'Probe.csproj').write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Library</OutputType>'
                                      '<TargetFramework>net8.0</TargetFramework><Nullable>disable</Nullable></PropertyGroup></Project>')
    (out / 'NuGet.Config').write_text('<configuration><packageSources><clear /></packageSources></configuration>')
    result = subprocess.run([dotnet, 'build', str(out / 'Probe.csproj'), '--property:RestoreConfigFile=' + str(out / 'NuGet.Config')],
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout[-3000:]


def test_computed_members_operators_and_global_calls(tmp_path):
    source = ('!function(){var c=function(){function i(){}'
              'i.prototype.at=function(e,t){e[t]=e[t+1];return e[0];};'
              'i.prototype.call=function(e){return e["go"](1);};'
              'i.prototype.kind=function(e){return typeof e=="number"&&typeof wx!="undefined";};'
              'i.prototype.isa=function(e){return e instanceof cc.Node&&"x" in e;};'
              'i.prototype.rest=function(e){return this.total%3+e%2;};'
              'i.prototype.num=function(e){var t=parseInt(e);return isNaN(t)?0:t;};'
              'i.prototype.skip=function(e){return void e.close();};'
              'i.prototype.tick=function(){this.total=1;};'
              'i.prototype.wrap=function(){return this.tick();};'
              'i.prototype.bits=function(e){return(e|0)+~e+(this.total>>>1);};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    names = ('at', 'call', 'kind', 'isa', 'rest', 'num', 'skip', 'tick', 'wrap', 'bits')
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in names}
    methods = [dict(key='K.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    known = {'K': {'tick': dict(returns='void', params=[])}}
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {'total': 'double'} for m in methods}, known=known)).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    assert all(rows['K.' + n]['ok'] for n in names), {n: rows['K.' + n].get('unresolved') for n in names}
    at = filled(rows['K.at'])
    assert 'SourceServices.Current.SetKey(e, t, SourceServices.Current.Index(e, SourceServices.Current.Add(t, (object)1.0)));' in at
    assert 'SourceServices.Current.InvokeKey(e, (object)"go", new object[] { 1.0 })' in filled(rows['K.call'])
    kind = filled(rows['K.kind'])
    # An undeclared global's typeof does not throw, as in JavaScript.
    assert 'SourceServices.Current.TypeOfGlobal("wx")' in kind and 'SourceServices.Current.TypeOf(e)' in kind
    assert 'SourceServices.Current.InstanceOf(e, ' in filled(rows['K.isa']) and 'SourceServices.Current.Has(e, (object)"x")' in filled(rows['K.isa'])
    # A parameter used only as a number is converted once on entry, so its remainder is native too.
    assert filled(rows['K.rest']).strip() == 'return ((this.total % 3.0) + (e % 2.0));'
    assert 'SourceServices.Current.Apply(SourceServices.Current.Global("parseInt"), new object[] { e })' in filled(rows['K.num'])
    assert 'SourceServices.Current.Seq(SourceServices.Current.Call(e, "close", new object[] {  }), SourceServices.Current.Undefined)' in filled(rows['K.skip'])
    assert 'return SourceServices.Current.Void(() => this.tick());' in filled(rows['K.wrap'])
    bits = filled(rows['K.bits'])
    assert 'SourceServices.Current.Bitwise(e, (object)0.0, "|")' in bits and 'SourceServices.Current.BitwiseNot(e)' in bits
    assert 'SourceServices.Current.Bitwise((object)this.total, (object)1.0, ">>>")' in bits
    compile_component(tmp_path, 'K', rows, names, fields=[dict(name='total', csName='total', storage='double', initial=0, kind='number')])


def test_javascript_names_become_csharp_identifiers(tmp_path):
    source = ('!function(){var c=function(){function i(){}'
              'i.prototype.d=function($t){var $=$t,lock=1;return $+lock;};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    start = len(source[:source.index('i.prototype.d=') + len('i.prototype.d=')].encode())
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=[dict(key='D.d', start=start, kind='method', name='d')], fields={'D.d': {}})).encode())
    row = json.loads(proc.stdout.decode().splitlines()[0])
    assert row['ok'] and row['params'] == [dict(name='_St', type='value')]
    assert 'object _S = SourceServices.Current.Undefined;' in row['body'] and 'double @lock = default;' in row['body'] and '_S = _St;' in row['body']
    compile_component(tmp_path, 'D', {'D.d': row}, ['d'])


def test_catch_parameter_is_scoped_to_its_block(tmp_path):
    source = ('!function(){var Me;var c=function(){function i(){}'
              'i.prototype.load=function(){var e=1;try{Me.load();}catch(e){Me.report(e);}return e;};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    start = len(source[:source.index('i.prototype.load=') + len('i.prototype.load=')].encode())
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=[dict(key='T.load', start=start, kind='method', name='load')], fields={'T.load': {}})).encode())
    row = json.loads(proc.stdout.decode().splitlines()[0])
    body = filled(row)
    # After the catch block `e` is the method's own local again.
    assert 'object e_1 = SourceServices.Current.Caught(__error1);' in body and body.rstrip().endswith('return e;')
    compile_component(tmp_path, 'T', {'T.load': row}, ['load'])


CTOR = ('var B=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.size=3,t.rows=new Map(),'
        't.tags=[1,"a"],t.count=0,t.ready=!1,t}return i}(cc.Component);'
        'var C=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.size=4,t}return i}(cc.Component);'
        'var D=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.rows=Ip.make(),t}return i}(cc.Component);'
        'var E=function(e){function i(){return null!==e&&e.apply(this,arguments)||this;}return i}(cc.Component);'
        'var F=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.rows=cc.v2(0,t.count),t.size=3,t}return i}(cc.Component);')


def test_constructors_of_field_initializers_move_to_the_component(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(CTOR)
    starts = [len(CTOR[:m.start()].encode()) for m in __import__('re').finditer(r'function i\(\)', CTOR)]
    spec = dict(fields=dict(size=dict(storage='double', serialized=True, initial=3), rows=dict(storage='object', serialized=False, initial=None),
                            tags=dict(storage='object', serialized=False, initial=None), count=dict(storage='double', serialized=False, initial=0),
                            ready=dict(storage='bool', serialized=False, initial=False)))
    methods = [dict(key=k + '.constructor', start=s, kind='constructor', name='__construct') for k, s in zip('BCDEF', starts)]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {'count': 'double', 'rows': 'value'} for m in methods},
                                                ctors={m['key']: spec for m in methods})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    b = filled(rows['B.constructor'])
    # A serialized field keeps the component's initializer; runtime fields are written as the constructor writes them.
    assert 'size' not in b and 'this.rows = SourceServices.Current.New(SourceServices.Current.Global("Map"), new object[] {  });' in b
    assert 'this.tags = SourceServices.Current.Array(new object[] { (object)1.0, (object)"a" });' in b
    assert 'this.count = 0.0;' in b and 'this.ready = false;' in b
    # A serialized default the component does not have keeps the constructor in the host.
    assert not rows['C.constructor']['ok'] and 'serialized default' in rows['C.constructor']['unresolved']
    # A value that calls source code converts too and runs at attach, right after the source object is constructed.
    assert rows['D.constructor']['ok'] and '"make"' in filled(rows['D.constructor'])
    # A constructor that only calls its base writes nothing on the component.
    assert rows['E.constructor']['ok'] and rows['E.constructor']['body'].strip() == ''
    # Values that run source code go through the method converter; they run at attach, right after construction.
    f = filled(rows['F.constructor'])
    assert rows['F.constructor']['ok'] and 'this.rows = SourceServices.Current.' in f and '"v2"' in f and 'size' not in f
    ctor = rows['B.constructor']
    dotnet = shutil.which('dotnet')
    if dotnet:
        from grea.recovery.prefab.static.prefab_static_carriers import native_component_script
        method = dict(name='__construct', kind='constructor', className='B', returns='void', params=[], body=filled(ctor), uses=ctor['uses'])
        fields = [dict(name='size', csName='size', storage='double', initial=3, kind='number'),
                  dict(name='count', csName='count', storage='double', initial=0, kind='number'),
                  dict(name='ready', csName='ready', storage='bool', initial=False, kind='bool'),
                  *(dict(name=n, csName=n, storage='object', initial=None, kind='value') for n in ('rows', 'tags'))]
        script = native_component_script(dict(script='B', className='B', nativeMethods=[method], fields=fields))
        assert 'public void __construct()' in script
        compile_component(tmp_path, 'B', {'B.__construct': dict(ctor, returns='void', params=[])}, ['__construct'], fields=fields)
    # The host constructor keeps the base call and forwards with its function, whose prototype is the base.
    draft = ('i = /* source-function:function@40 */ ((dynamic)new HostFunction(0, (dynamic r1, object[] a2, HostFunction f3) => {\n'
             '    var t = base();\nreturn t;\n}, true));\n')
    owners = [dict(className='B', methods=[dict(name='__construct', kind='constructor', className='B', marker=40, returns='void', params=[])])]
    writes = {'Assets/Game/Scripts/SourcePackage/Generated/Modules/M.cs': draft.encode()}
    native_methods.lower(writes, owners)
    assert 'return global::Grea.NativeMethodForwards.B_constructor(r1, a2, f3);' in writes['Assets/Game/Scripts/SourcePackage/Generated/Modules/M.cs'].decode()
    assert 'public static Func<object, object[], object, object> B_constructor' in writes[native_methods.FORWARDS].decode()
    glue = native_methods.glue(owners, 'Components')
    assert glue == ['            NativeMethodForwards.B_constructor = (self, args, function) => Construct(self, args, function, c => ((Components.B)c).__construct());']


def test_default_parameters_in_tests_and_aliases_inside_async_wrappers(tmp_path):
    source = ('!function(){"use strict";function o(e,t,i,n){return new(i||(i=Promise))(function(o,r){function a(e){try{l(n.next(e));}'
              'catch(e){r(e);}}function s(e){try{l(n.throw(e));}catch(e){r(e);}}function l(e){}l((n=n.apply(e,t||[])).next());});}'
              'function r(e,t){var i,n,o,r,a={label:0,sent:function sent(){return o[1];},trys:[],ops:[]};return r;}var Ip;'
              'var c=function(){function i(){}'
              'i.prototype.near=function(e,t){if(void 0===t&&(t=0),0===e.count)return null;return t;};'
              'i.prototype.opt=function(e){return void 0===e&&(e=1),o(this,void 0,void 0,function(){return r(this,function(t){return[2,e];});});};'
              'i.prototype.wait=function(){return o(this,void 0,void 0,function(){var e=this;return r(this,function(t){'
              'return Ip.after(function(){return o(e,void 0,void 0,function(){return r(this,function(n){return this.count=1,[2];});});}),[2];});});};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    names = ('near', 'wait', 'opt')
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in names}
    methods = [dict(key='W.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {'count': 'double'} for m in methods})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    assert all(rows['W.' + n]['ok'] for n in names), {n: rows['W.' + n].get('unresolved') for n in names}
    near = filled(rows['W.near'])
    # `if (a, b)` runs a as a statement, then tests b; the default writes the parameter.
    assert 'if (SourceServices.Current.Same(SourceServices.Current.Undefined, t)) {' in near and 't = (object)0.0;' in near
    # An alias of `this` declared inside the async wrapper is the component in nested async closures too.
    assert 'this.count = 1.0;' in filled(rows['W.wait'])
    # Defaults written in the same return as the async call run before the async body starts.
    opt = filled(rows['W.opt'])
    assert opt.index('e = (object)1.0;') < opt.index('SourceServices.Current.Async(')
    compile_component(tmp_path, 'W', rows, names, fields=[dict(name='count', csName='count', storage='double', initial=0, kind='number')])


def test_locals_given_values_of_different_types_hold_source_values(tmp_path):
    source = ('!function(){var Ip;var c=function(){function i(){}'
              'i.prototype.pick=function(){var t=0;t=Ip.instance.best();return t+1;};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    start = len(source[:source.index('i.prototype.pick=') + len('i.prototype.pick=')].encode())
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=[dict(key='P.pick', start=start, kind='method', name='pick')], fields={'P.pick': {}})).encode())
    row = json.loads(proc.stdout.decode().splitlines()[0])
    body = filled(row)
    # The local starts as a number and is later given a source value: it holds source values throughout.
    assert row['ok'] and 'object t = SourceServices.Current.Undefined;' in body and 't = (object)0.0;' in body
    assert 'return SourceServices.Current.Add(t, (object)1.0);' in body


def test_discarded_reads_immediate_calls_and_value_increments(tmp_path):
    source = ('!function(){var Ip;var c=function(){function i(){}'
              'i.prototype.touch=function(){this.anim.playOnLoad;};'
              'i.prototype.once=function(){return function(e){return e+1;}(2);};'
              'i.prototype.bump=function(){var n=Ip.count();n++;var t=++n;Ip.state.hits++;return t;};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    names = ('touch', 'once', 'bump')
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in names}
    methods = [dict(key='U.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {} for m in methods},
                                                refs={m['key']: {'anim': 'UnityEngine.Component'} for m in methods})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    assert all(rows['U.' + n]['ok'] for n in names), {n: rows['U.' + n].get('unresolved') for n in names}
    # A read alone still runs its getter; C# discards the value.
    assert '_ = SourceServices.Current.Member(SourceNodes.Current.Held(this.anim), "playOnLoad");' in filled(rows['U.touch'])
    assert 'SourceServices.Current.Apply(SourceServices.Current.Function(1, ' in filled(rows['U.once'])
    bump = filled(rows['U.bump'])
    # ++ on a source value converts it to a number once and stores the number.
    assert 'SourceServices.Current.PostIncrement(ref n, 1.0);' in bump and 'SourceServices.Current.PreIncrement(ref n, 1.0)' in bump
    assert 'SourceServices.Current.IncrementMember(' in bump and '"hits", 1.0, false, false)' in bump
    compile_component(tmp_path, 'U', rows, names, fields=[dict(name='anim', csName='anim', storage='UnityEngine.Component', initial=None, kind='component')])


def test_class_statics_and_missing_own_arguments(tmp_path):
    source = ('var c=function(e){function i(){return null!==e&&e.apply(this,arguments)||this}var a;'
              'return i.prototype.reg=function(){a.instance=this;return i.count;},'
              'i.prototype.go=function(t){this.step();},'
              'i.prototype.step=function(n){return n;},'
              'a=i=Dec([cls],i),i}(cc.Component);')
    path = tmp_path / 'game.js'
    path.write_text(source)
    names = ('reg', 'go', 'step')
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in names}
    methods = [dict(key='S.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    known = {'S': {'step': dict(returns='value', params=[dict(name='n', type='value')])}}
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {} for m in methods}, known=known,
                                                ancestry={'S': dict(uuid='s-uuid', base=None)})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    reg = filled(rows['S.reg'])
    # The class's own binding, and a var only ever assigned (a decoration of) it, are the registered class.
    assert 'SourceServices.Current.Set(SourceNodes.Current.Class("s-uuid"), "instance", SourceNodes.Current.Self(this), false);' in reg
    assert 'return SourceServices.Current.Member(SourceNodes.Current.Class("s-uuid"), "count");' in reg
    # A missing argument is undefined, as JavaScript passes it.
    assert filled(rows['S.go']).strip() == 'this.step(SourceServices.Current.Undefined);'
    # A wrapper that returns its decoration chain: every name on the chain is the class.
    chain = ('var c=function(e){function i(){return null!==e&&e.apply(this,arguments)||this}var a;'
             'return i.prototype.reg=function(){a.instance=this;},i=a=Dec([cls],i)}(cc.Component);')
    path.write_text(chain)
    start = len(chain[:chain.index('i.prototype.reg=') + len('i.prototype.reg=')].encode())
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=[dict(key='S.reg', start=start, kind='method', name='reg')], fields={'S.reg': {}},
                                                ancestry={'S': dict(uuid='s-uuid', base=None)})).encode())
    row = json.loads(proc.stdout.decode().splitlines()[0])
    assert row['ok'] and 'SourceNodes.Current.Class("s-uuid")' in row['body']


def test_compound_assignment_on_source_values(tmp_path):
    source = ('!function(){var Ip;var c=function(){function i(){}'
              'i.prototype.tick=function(e){this.elapsed+=e;var t=Ip.next();t*=2;var s=Ip.state;s.count|=1;};'
              'i.prototype.deep=function(){Ip.state.count|=1;};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in ('tick', 'deep')}
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=[dict(key='T.' + n, start=s, kind='method', name=n) for n, s in starts.items()],
                                                fields={'T.tick': {'elapsed': 'value'}, 'T.deep': {}})).encode())
    rows = {r['key']: r for r in map(json.loads, proc.stdout.decode().splitlines())}
    row = rows['T.tick']
    # Ip.state is read once, into a temporary, as JavaScript reads it; count is then read and written on it.
    deep = filled(rows['T.deep'])
    assert rows['T.deep']['ok'] and deep.count('_state()') == 1 and deep.strip().startswith('{ object __target1 = ')
    assert 'SourceServices.Current.Member(__target1, "count")' in deep and '(__target1, "count", ' in deep
    body = filled(row)
    # `a op= b` on a source value is `a = a op b`, with JavaScript's operator.
    assert row['ok'] and 'this.elapsed = SourceServices.Current.Add(this.elapsed, e);' in body
    assert 't = (object)(SourceServices.Current.Number(t) * 2.0);' in body
    assert '"count", (object)SourceServices.Current.Bitwise(' in body


EXITS = ('cc._RF.push(e,"u1","Quiet");var Q=function(e){function i(){return null!==e&&e.apply(this,arguments)||this;}'
         'i.prototype.onLoad=function(){this.helper();};i.prototype.helper=function(){};return i}(cc.Component);o.default=Q;'
         'cc._RF.pop();'
         'cc._RF.push(e,"u2","Loud");var L=function(e){function i(){return null!==e&&e.apply(this,arguments)||this;}'
         'i.prototype.ring=function(){};return i}(cc.Component);x.ring();x.tone=1;cc._RF.pop();'
         'cc._RF.push(e,"u3","Named");var N=function(e){function i(){return null!==e&&e.apply(this,arguments)||this;}'
         'i.prototype.onLoad=function(){};return i}(cc.Component);cc._RF.pop();y.getComponent("Named");'
         'cc._RF.push(e,"u4","Used");var U=function(e){function i(){return null!==e&&e.apply(this,arguments)||this;}'
         'i.prototype.onLoad=function(){};return i}(cc.Component);z.getComponent(U);cc._RF.pop();'
         'var U2=function(){};U2.prototype.make=function(){return U;};')


def test_classes_nothing_outside_reaches_leave_the_host(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(EXITS)
    frames, by_id, entries = [], {}, []
    for script, binding in (('Quiet', 'Q'), ('Loud', 'L'), ('Named', 'N'), ('Used', 'U'), ('Tap', None), ('Own', None),
                            ('Key', None), ('Still', None), ('Static', None), ('Valued', None), ('Back', None)):
        if script in ('Tap', 'Own', 'Key', 'Still', 'Static', 'Valued', 'Back'):
            start = end = 0
        else:
            begin = len(EXITS[:EXITS.index(f'"{script}");')].encode())
            start = len(EXITS[:EXITS.index(f'var {binding}=')].encode()) + len(f'var {binding}=')
            end = len(EXITS[:EXITS.index('(cc.Component)', start)].encode()) + len('(cc.Component)')
            frames.append(dict(script=script, begin=begin, end=len(EXITS[:EXITS.index('cc._RF.pop()', start)].encode())))
        statics = {'Static': [dict(name='make', kind='static_method')],
                   'Valued': [dict(name='SIZE', kind='static_value', value=dict(kind='number', value=3)),
                              dict(name='instance', kind='static_value', value=dict(kind='null'))]}.get(script, [])
        by_id[script] = dict(start=start, end=end, binding=binding, statics=statics, frame=dict(script=script, begin=start),
                             methods=[dict(name='onLoad', kind='method', start=start)] +
                                     ([dict(name='render', kind='method', start=start)] if script == 'Back' else []))
        methods = [dict(name='onLoad', kind='method', body='')]
        if script == 'Quiet':
            methods.append(dict(name='helper', kind='method', body=''))
        if script == 'Loud':
            methods = [dict(name='ring', kind='method', body=''), dict(name='tone', kind='set', body='')]
        if script == 'Tap':
            methods.append(dict(name='tap', kind='method', body=''))
        if script == 'Own':
            methods = [dict(name='onLoad', kind='method', body='Invoke(Method(SourceNodes.Current.Self(this), "onLoad"));')]
        if script == 'Back':
            # Its own method handed out as a callback through the source object.
            methods = [dict(name='onLoad', kind='method', body='Use(Member(SourceNodes.Current.Self(this), "render"));'),
                       dict(name='render', kind='method', body='')]
        if script == 'Key':
            methods = [dict(name='onLoad', kind='method', body='SourceServices.Current.Index(SourceNodes.Current.Self(this), k);')]
        if script == 'Still':
            # The source object as a value and its engine members: it stays, with them, after the class leaves.
            methods = [dict(name='onLoad', kind='method', body='Invoke(Method(SourceNodes.Current.Self(this), "scheduleOnce"), '
                            'new object[] { f, SourceNodes.Current.Self(this) }); Member(SourceNodes.Current.Class("u"), "SIZE");')]
        entries.append(dict(classId=script, className=script, nativeMethods=methods, hostMethods=[]))
    for frame in frames:
        by_id[frame['script']]['frame']['begin'] = frame['begin']
    native_methods.mark_exits(path, entries, by_id, set(), frames, frozenset({'tap'}))
    state = {e['className']: e.get('exitBlocked') or e['exit'] for e in entries}
    # The export and the registration name the class without reaching its members.
    assert state['Quiet'] is True
    # Code outside calls ring by name on a receiver it cannot prove: the shared function on the prototype answers it.
    loud = next(e for e in entries if e['className'] == 'Loud')
    assert state['Loud'] is True and loud['dispatched'] == ['ring'] and loud['calledByName'] == ['ring']
    # A property written by name from outside: its accessor stays on the prototype and forwards to the component.
    assert loud['sharedAccessors'] == ['tone']
    # Found by its name (`getComponent("Named")`): every method and property stays shared on the prototype; Named
    # has only its lifecycle, which the lifecycle calls.
    assert state['Named'] is True
    assert state['Used'] == 'referenced outside the class: U'
    # Serialized data calls tap by name: the glue puts its shared function on the prototype.
    assert state['Tap'] is True and next(e for e in entries if e['className'] == 'Tap')['dispatched'] == ['tap']
    # The lifecycle's own method reached through the source object is not shared: the class stays.
    assert state['Own'] == 'a converted body reaches its own methods through the source object: onLoad'
    assert state['Key'] == 'a converted body reads a computed member of the source object'
    assert state['Still'] is True
    # Static values stay on the class shell; a static method is a host function body.
    assert state['Static'] == 'static methods live on the host class'
    assert state['Valued'] is True
    # The shared function on the prototype answers the read once the class leaves.
    back = next(e for e in entries if e['className'] == 'Back')
    assert state['Back'] is True and back['dispatched'] == ['render'] and back['selfReached'] == ['render']


def test_classes_that_left_the_host_keep_only_their_shell():
    draft = ('{ dynamic d1 = (((i).prototype).onLoad = /* source-function:method@40 */ ((dynamic)new HostFunction(0, '
             '(dynamic r1, object[] a2, HostFunction f3) => {\nreturn work("}");\n}, true))); '
             'dynamic d2 = (((i).prototype).helper = /* source-function:method@90 */ ((dynamic)new HostFunction(0, '
             '(dynamic r4, object[] a5, HostFunction f6) => {\nreturn Undefined;\n}, true))); }\n'
             'i = /* source-function:function@20 */ ((dynamic)new HostFunction(0, (dynamic r7, object[] a8, HostFunction f9) => {\n'
             '    var t = base(); t.size = 3;\nreturn t;\n}, true));\n')
    methods = [dict(name='onLoad', kind='method', className='Quiet', marker=40, returns='void', params=[]),
               dict(name='helper', kind='method', className='Quiet', marker=90, returns='void', params=[]),
               dict(name='__construct', kind='constructor', className='Quiet', marker=20, returns='void', params=[])]
    owners = [dict(className='Quiet', uuid='q-uuid', exit=True, methods=methods)]
    path = 'Assets/Game/Scripts/SourcePackage/Generated/Modules/M.cs'
    writes = {path: draft.encode()}
    assert native_methods.lower(writes, owners) == 3
    text = writes[path].decode()
    # The prototype assignments are gone with their bodies; the constructor keeps only the shared base call.
    assert '{ dynamic d1 = ((dynamic)Host.Undefined); dynamic d2 = ((dynamic)Host.Undefined); }' in text
    assert 'work(' not in text and 'size' not in text
    assert 'return global::Grea.NativeMethodForwards.Base(r7, a8, f9);' in text
    forwards = writes[native_methods.FORWARDS].decode()
    assert 'Base = (self, args, function)' in forwards and 'Quiet_' not in forwards
    glue = native_methods.glue(owners, 'Components')
    assert glue == ['            NativeMethodForwards.Base = (self, args, function) => Construct(self, args, function, null);',
                    '            Own(host, "q-uuid", "onLoad", (c, args) => { ((Components.Quiet)c).onLoad(); return V.Undefined; });',
                    '            OwnConstructor(host, "q-uuid", c => ((Components.Quiet)c).__construct());']
    with pytest.raises(ValueError, match='Unexpected prototype method'):
        native_methods.lower({path: draft.replace('(((i).prototype).helper = ', '(((i).prototype).helper + ').encode()}, owners)


CALLS = ('cc._RF.push(e,"u1","Bell");var B=function(e){function i(){return null!==e&&e.apply(this,arguments)||this;}'
         'return t(i,e),i.prototype.ring=function(n){},i}(cc.Component);cc._RF.pop();'
         'cc._RF.push(e,"u2","Ringer");var R=function(e){function i(){var n=null!==e&&e.apply(this,arguments)||this;'
         'return n.ring=null,n;}return t(i,e),i.prototype.go=function(){var n;this.node.getComponent(B).ring(1);'
         'null===(n=this.node.getComponent(B))||void 0===n||n.ring(2);this.ring();this.node.getComponent(cc.Sprite).ring();},'
         'i.prototype.ring=function(){},i}(cc.Component);cc._RF.pop();')


def bell_exit(tmp_path, text):
    from grea.recovery.code.js.class_shapes import scan
    path = tmp_path / 'game.js'
    path.write_text(text)
    frames, rows = scan(path)
    by_id = {row['frame']['script']: row for row in rows}
    entry = dict(classId='Bell', className='Bell', nativeMethods=[dict(name='ring', kind='method', body='')], hostMethods=[])
    native_methods.mark_exits(path, [entry], by_id, set(), frames)
    return entry


def test_calls_on_receivers_proven_another_class_do_not_keep_a_class_in_the_host(tmp_path):
    entry = bell_exit(tmp_path, CALLS)
    # Ringer's own ring (through `this` and the constructor's instance), an engine component's ring: not Bell's.
    # The two calls on `getComponent(B)` are Bell's; the drafts make them on the component.
    assert entry['exit'] is True and 'exitBlocked' not in entry
    at = [len(CALLS[:i].encode()) for i in (CALLS.index('ring(1)'), CALLS.index('ring(2)'))]
    assert entry['directCalls'] == [dict(at=at[0], name='ring'), dict(at=at[1], name='ring')]
    # A receiver nothing types may be a Bell: the class still leaves, with ring's shared function on the prototype.
    untyped = bell_exit(tmp_path, CALLS + 'q.ring();')
    assert untyped['exit'] is True and untyped['dispatched'] == ['ring'] and untyped['calledByName'] == ['ring']
    # Naming the class itself outside: whatever finds it by name may call any member, which all stay shared.
    named = bell_exit(tmp_path, CALLS + 'q.ring();var k="Bell";')
    assert named['exit'] is True and named['dispatched'] == ['ring']
    # A TypeScript enum with a member of the same name only maps a number to the name: not a reference to the class.
    enum = bell_exit(tmp_path, CALLS + '!function(e){e[e.Bell=1078]="Bell",e[e.Neg=-1]="Neg";}(W||(W={}));')
    assert enum['exit'] is True
    # The same string anywhere else still counts.
    held = bell_exit(tmp_path, CALLS + '!function(e){e[e.Other=3]="Bell";}(W||(W={}));')
    assert held['exit'] is True and held['dispatched'] == ['ring']
    # The class's binding outside (code that may change its prototype) still keeps it in the host.
    own = CALLS.index('cc._RF.pop();')
    bound = bell_exit(tmp_path, CALLS[:own] + 'var K=B;' + CALLS[own:])
    assert bound['exit'] is False and bound['exitBlocked'] == 'referenced outside the class: B'


def test_typed_calls_on_a_class_that_left_the_host_call_its_component():
    draft = ('{ dynamic d1 = (((i).prototype).ring = /* source-function:method@40 */ ((dynamic)new HostFunction(1, '
             '(dynamic r1, object[] a2, HostFunction f3) => {\nreturn Undefined;\n}, true))); }\n'
             'dynamic v = (/* source-call:u1.ring@381 */Host.InvokeMember((object)((n).getComponent(B)), "ring", '
             'new object[] {f(")"), 1})).then(x);\n'
             'dynamic w = /* source-call:u1.ring@441 */Host.InvokeMember((object)(/* source-call:u1.ring@500 */'
             'Host.InvokeMember((object)(m), "ring", System.Array.Empty<object>())), "ring", new object[] {2});\n'
             'dynamic z = /* source-call:u2.ring@454 */Host.InvokeMember((object)(this), "ring", System.Array.Empty<object>());\n')
    methods = [dict(name='ring', kind='method', className='Bell', marker=40, returns='void', params=[dict(name='n', type='double')])]
    owners = [dict(className='Bell', uuid='u1', exit=True, methods=methods,
                   directCalls=[dict(at=381, name='ring'), dict(at=441, name='ring'), dict(at=500, name='ring')])]
    path = 'Assets/Game/Scripts/SourcePackage/Generated/Modules/M.cs'
    writes = {path: draft.encode()}
    assert native_methods.lower(writes, owners) == 4
    text = writes[path].decode()
    # The receiver's component runs the method; a call on another class keeps its JavaScript member call.
    assert ('dynamic v = (global::Grea.NativeMethodForwards.Bell_ring((object)((n).getComponent(B)), '
            'new object[] {f(")"), 1})).then(x);') in text
    assert ('dynamic w = global::Grea.NativeMethodForwards.Bell_ring((object)(global::Grea.'
            'NativeMethodForwards.Bell_ring((object)(m), System.Array.Empty<object>())), new object[] {2});') in text
    assert '/* source-call:u2.ring@454 */Host.InvokeMember((object)(this), "ring"' in text
    forwards = writes[native_methods.FORWARDS].decode()
    assert 'Func<object, object[], dynamic> Bell_ring = (self, args)' in forwards
    glue = native_methods.glue(owners, 'Components')
    assert ('            NativeMethodForwards.Bell_ring = (self, args) => { Native<Components.Bell>(self, "Bell.ring")'
            '.ring(V.ToNumber(Arg(args, 0))); return V.Undefined; };') in glue
    # A counted call the drafts lack would find no method on the prototype.
    with pytest.raises(ValueError, match='lack calls on components that left the host at: 441'):
        native_methods.lower({path: draft.replace('source-call:u1.ring@441', 'other').encode()}, owners)


def test_own_methods_read_as_values_are_the_shared_method_functions(tmp_path):
    source = ('!function(){var c=function(){function i(){}'
              'i.prototype.hook=function(){this.node.on("x",this.tick,this);this.unschedule(this.tick.bind(this));};'
              'i.prototype.tick=function(){};return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    start = len(source[:source.index('i.prototype.hook=') + len('i.prototype.hook=')].encode())
    request = dict(methods=[dict(key='S.hook', start=start, kind='method', name='hook')], fields={'S.hook': {}},
                   ancestry=dict(S=dict(uuid='s-u')), methodValues=dict(S=['tick']))
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(request).encode())
    row = next(map(json.loads, proc.stdout.decode().splitlines()))
    body = filled(row)
    # The prototype's function before the class leaves the host, the function shared for it after: one identity.
    assert row['ok'] and body.count('SourceNodes.Current.Method("s-u", "tick")') == 2
    assert 'Self(this), "tick"' not in body
    entry = dict(className='S', uuid='s-u', exit=True, methodValues=['tick'],
                 methods=[dict(name='tick', kind='method', className='S', marker=9, returns='void', params=[])])
    assert native_methods.glue([entry], 'Components') == [
        '            NativeMethodForwards.Base = (self, args, function) => Construct(self, args, function, null);',
        '            NativeMethodForwards.S_tick = (self, args) => { Native<Components.S>(self, "S.tick").tick(); return V.Undefined; };',
        '            MethodValue("s-u", "tick", 0, (self, args) => NativeMethodForwards.S_tick(self, args));',
        '            Dispatched("s-u", "tick");']
    tap = dict(entry, methodValues=[], dispatched=['tick'])
    assert native_methods.glue([tap], 'Components')[-2:] == [
        '            MethodValue("s-u", "tick", 0, (self, args) => NativeMethodForwards.S_tick(self, args));',
        '            Dispatched("s-u", "tick");']


def test_converted_properties_are_the_components_own(tmp_path):
    source = ('!function(){var c=function(){function i(){}'
              'i.prototype.bump=function(){this.level=this.level+1;this.name=this.level;};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    start = len(source[:source.index('i.prototype.bump=') + len('i.prototype.bump=')].encode())
    request = dict(methods=[dict(key='S.bump', start=start, kind='method', name='bump')], fields={'S.bump': {}},
                   accessors=dict(S=dict(level='double')))
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(request).encode())
    row = next(map(json.loads, proc.stdout.decode().splitlines()))
    body = filled(row)
    # A property whose get and set both converted is the component's; another one stays a member of the source object.
    assert row['ok'] and 'this.level = (this.level + 1.0);' in body
    assert 'SourceServices.Current.Set(SourceNodes.Current.Self(this), "name", (object)this.level' in body


def test_accessors_of_a_class_that_left_the_host_lose_their_functions():
    draft = ('dynamic d = (Host.ObjectConstructor).defineProperty((i).prototype, "star", ((dynamic)new HostObject { { "set", '
             '(object)(/* source-function:function@70 */ ((dynamic)new HostFunction(1, (dynamic r1, object[] a2, HostFunction f3) => {\n'
             'return work();\n}, true))) }, { "enumerable", (object)(false) } }));\n')
    methods = [dict(name='star', kind='set', className='Star', marker=70, returns='void', params=[dict(name='e', type='double')])]
    path = 'Assets/Game/Scripts/SourcePackage/Generated/Modules/M.cs'
    writes = {path: draft.encode()}
    assert native_methods.lower(writes, [dict(className='Star', uuid='s', exit=True, methods=methods)]) == 1
    # The property stays on the prototype the shell keeps, without a function in the host.
    assert '{ { "set", (object)(((dynamic)Host.Undefined)) }, { "enumerable", (object)(false) } }' in writes[path].decode()


HELD = ('var n=function(e,t,i,o){return t},s=cc._decorator.property;'
        'cc._RF.push(e,"u1","Bell");var B=function(e){function i(){return null!==e&&e.apply(this,arguments)||this;}'
        'return t(i,e),i.prototype.ring=function(n){},i}(cc.Component);cc._RF.pop();'
        'cc._RF.push(e,"u2","Ringer");var R=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;'
        'return t.bell=null,t.other=null,t}return t(i,e),i.prototype.go=function(){this.bell.ring(1);this.other.ring(2);},'
        'n([s(B)],i.prototype,"bell",void 0),i}(cc.Component);cc._RF.pop();')


def test_converted_code_calls_proven_receivers_through_the_facade(tmp_path):
    from grea.recovery.code.js.class_shapes import receiver_rows, scan
    path = tmp_path / 'game.js'
    path.write_text(HELD)
    _, rows = scan(path)
    start = next(m['start'] for r in rows for m in r['methods'] if m['name'] == 'go')
    held = {'bell': 'UnityEngine.Component', 'other': 'UnityEngine.Component'}
    request = dict(methods=[dict(key='Ringer.go', start=start, kind='method', name='go')], fields={'Ringer.go': {}},
                   refs={'Ringer.go': held}, rows=receiver_rows(rows))
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(request).encode())
    row = next(map(json.loads, proc.stdout.decode().splitlines()))
    body = filled(row)
    # Bell's component once Bell has left the host, its prototype method before: the facade decides at run time.
    assert row['ok'] and body.count('SourceServices.Current.Direct("u1", "ring", ') == 1, row
    assert 'SourceServices.Current.Direct("u1", "ring", SourceNodes.Current.Held(this.bell), new object[] { 1.0 })' in body
    # A receiver nothing types stays a JavaScript member call.
    assert 'SourceServices.Current.Call(SourceNodes.Current.Held(this.other), "ring", new object[] { 2.0 })' in body
    owners = [dict(className='Bell', uuid='u1', exit=True, methods=[dict(name='ring', kind='method', className='Bell', marker=40,
                                                                        returns='void', params=[])],
                   directCalls=[dict(at=9, name='ring', converted=True)])]
    assert '            NativeMethodForwards.Directs["u1.ring"] = (self, args) => NativeMethodForwards.Bell_ring(self, args);' in \
        native_methods.glue(owners, 'Components')
    draft = ('{ dynamic d1 = (((i).prototype).ring = /* source-function:method@40 */ ((dynamic)new HostFunction(0, '
             '(dynamic r1, object[] a2, HostFunction f3) => {\nreturn Undefined;\n}, true))); }\n')
    writes = {'Assets/Game/Scripts/SourcePackage/Generated/Modules/M.cs': draft.encode()}
    # The converted call is not in the drafts; nothing is missing.
    assert native_methods.lower(writes, owners) == 1
    assert 'Directs =' in writes[native_methods.FORWARDS].decode()


def test_a_sequence_ending_in_null_keeps_a_typed_value(tmp_path):
    source = '!function(){var c=function(){function i(){}i.prototype.drop=function(e){return e?e:(this.log.push(e),null);};return i}();}();'
    path = tmp_path / 'game.js'
    path.write_text(source)
    start = len(source[:source.index('i.prototype.drop=') + len('i.prototype.drop=')].encode())
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=[dict(key='S.drop', start=start, kind='method', name='drop')], fields={'S.drop': {}})).encode())
    row = next(map(json.loads, proc.stdout.decode().splitlines()))
    # Seq<T> cannot infer T from a bare null (CS0411).
    assert row['ok'] and ', (object)null)' in filled(row) and ', null)' not in filled(row)


def test_switch_tests_cases_in_order_and_falls_through(tmp_path):
    source = ('!function(){var c=function(){function i(){}i.prototype.pick=function(e){var t=0;switch(e){case 1:t=t+1;'
              'case 2:t=t+2;break;default:t=-1;case 3:t=t+3}return t};return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    start = len(source[:source.index('i.prototype.pick=') + len('i.prototype.pick=')].encode())
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=[dict(key='S.pick', start=start, kind='method', name='pick')], fields={'S.pick': {}})).encode())
    row = next(map(json.loads, proc.stdout.decode().splitlines()))
    body = filled(row)
    # Default is chosen only when no case matches, wherever it stands; each case falls through to the next.
    assert row['ok'] and 'int __case1 = 2;' in body
    assert 'if (SourceServices.Current.Same(__switch1, (object)1.0)) __case1 = 0;' in body
    assert 'else if (SourceServices.Current.Same(__switch1, (object)3.0)) __case1 = 3;' in body
    assert '} goto case 1;' in body and body.count('break;') == 2
    # In C#, as in JavaScript: 1 -> 3, 2 -> 2, 3 -> 3, anything else -> -1 + 3.


def test_compound_assignments_as_values_assign_then_yield(tmp_path):
    source = ('!function(){var c=function(){function i(){}i.prototype.spend=function(e){return!(this.gold<e||(this.gold-=e,0))};'
              'i.prototype.scale=function(e,t){e.x*=t;return e.y*=t};return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in ('spend', 'scale')}
    methods = [dict(key='S.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={'S.spend': {'gold': 'double'}, 'S.scale': {}})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    assert rows['S.spend']['ok'] and '(this.gold = (this.gold - ' in filled(rows['S.spend'])
    scale = filled(rows['S.scale'])
    assert rows['S.scale']['ok'] and 'SourceServices.Current.Assign(e, "y", ' in scale
    assert 'SourceServices.Current.Set(e, "x", ' in scale


def test_babel_typeof_helper_is_the_typeof_operator(tmp_path):
    source = ('var _typeof2=require("../../@babel/runtime/helpers/typeof");!function(){var c=function(){function i(){}'
              'i.prototype.kind=function(e){return"object"===_typeof2(e)?1:2};return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    start = len(source[:source.index('i.prototype.kind=') + len('i.prototype.kind=')].encode())
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=[dict(key='S.kind', start=start, kind='method', name='kind')], fields={'S.kind': {}})).encode())
    row = next(map(json.loads, proc.stdout.decode().splitlines()))
    # No module slot holds a top-level require; the helper is the operator itself.
    assert row['ok'] and 'SourceServices.Current.TypeOf(e)' in filled(row) and not row['uses']['services']


def test_only_module_function_declarations_are_module_bindings(tmp_path):
    source = ('!function(){var Ip={a:1};!function(){var U=Uint8Array;var c=function(){function i(){}'
              'i.prototype.mod=function(){return Ip.a};i.prototype.inner=function(){return U.of(1)};return i}();}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in ('mod', 'inner')}
    module = len(source[:source.index('function(){var Ip')].encode())
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=[dict(key='S.' + n, start=s, kind='method', name=n) for n, s in starts.items()],
                                                fields={'S.mod': {}, 'S.inner': {}}, moduleScopes=[module])).encode())
    rows = {r['key']: r for r in map(json.loads, proc.stdout.decode().splitlines())}
    # The module function's own declarations have module slots; a nested function's do not.
    assert rows['S.mod']['ok'] and rows['S.mod']['uses']['services']
    assert rows['S.inner'] == dict(key='S.inner', ok=False, unresolved='outer binding without a module slot')


def test_methods_of_primitive_values_run_on_the_source_runtime(tmp_path):
    source = ('!function(){var c=function(){function i(){}i.prototype.say=function(e){return"over seq: ".concat(e)+"\\t".repeat(2)};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    start = len(source[:source.index('i.prototype.say=') + len('i.prototype.say=')].encode())
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=[dict(key='S.say', start=start, kind='method', name='say')], fields={'S.say': {}})).encode())
    row = next(map(json.loads, proc.stdout.decode().splitlines()))
    body = filled(row)
    # A template literal compiled to "...".concat(x): the string's own method, with JavaScript's conversions.
    assert row['ok'] and 'SourceServices.Current.Call((object)"over seq: ", "concat", new object[] { e })' in body
    assert 'SourceServices.Current.Call((object)"\\t", "repeat", new object[] { 2.0 })' in body


def test_for_in_assigns_each_enumerated_key_before_the_body(tmp_path):
    source = ('!function(){var c=function(){function i(){}i.prototype.count=function(e){var t=0;for(var n in e){if(n==="x")continue;t=t+1}return t};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    start = len(source[:source.index('i.prototype.count=') + len('i.prototype.count=')].encode())
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=[dict(key='S.count', start=start, kind='method', name='count')], fields={'S.count': {}})).encode())
    row = next(map(json.loads, proc.stdout.decode().splitlines()))
    body = filled(row)
    assert row['ok'] and 'foreach (object __key1 in SourceServices.Current.ForInKeys(e)) {' in body
    assert 'n = __key1;' in body and 'continue;' in body


def test_a_local_named_underscore_does_not_take_the_discard(tmp_path):
    source = ('!function(){var c=function(){function i(){}i.prototype.walk=function(e){for(var _=0;_<3;_++){}e.x,Math.max(0,_);return _};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    start = len(source[:source.index('i.prototype.walk=') + len('i.prototype.walk=')].encode())
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=[dict(key='S.walk', start=start, kind='method', name='walk')], fields={'S.walk': {}})).encode())
    row = next(map(json.loads, proc.stdout.decode().splitlines()))
    body = filled(row)
    # The JavaScript local is not C#'s `_`, so the dropped value still goes to the discard.
    assert row['ok'] and 'double __underscore = default;' in body and '_ = SourceServices.Current.Member(e, "x");' in body


def test_a_setter_that_returns_a_value_keeps_its_property_in_the_host():
    entry = dict(hostMethods=[], nativeMethods=[
        dict(name='prefab', kind='get', returns='value', params=[], body=''),
        dict(name='prefab', kind='set', returns='value', params=[dict(name='e', type='value')], body='return x;')])
    native_methods.settle_accessors(entry)
    # JavaScript ignores the value; a C# set accessor cannot return one.
    assert not entry['nativeMethods']
    assert {h['unresolved'] for h in entry['hostMethods']} == {'property accessors do not move together'}


def test_typescript_rest_parameters_take_the_further_arguments(tmp_path):
    source = ('!function(){var c=function(){function i(){}'
              'i.prototype.log=function(){for(var e=[],t=0;t<arguments.length;t++)e[t]=arguments[t];return e.length+t};'
              'i.prototype.tag=function(e){for(var t,i=[],n=1;n<arguments.length;n++)i[n-1]=arguments[n];t=i.join(e);return t};'
              'i.prototype.go=function(){this.log(1,"a");this.log();return this.tag(",",2,3)};'
              'i.prototype.odd=function(){for(var e=[],t=1;t<arguments.length;t++)e[t-1]=arguments[t];return e};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    names = ('log', 'tag', 'go', 'odd')
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in names}
    methods = [dict(key='S.' + n, start=s, kind='method', name=n) for n, s in starts.items()]

    def convert(known):
        proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                              input=json.dumps(dict(methods=methods, fields={m['key']: {} for m in methods}, known=known)).encode())
        return {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    rows = convert({})
    log, tag = rows['S.log'], rows['S.tag']
    # The rest array is the source array of the further arguments; the index ends at their count past the declared ones.
    assert log['ok'] and log['params'] == [dict(name='__rest', type='rest')]
    assert 'e = SourceServices.Current.Array(__rest);' in filled(log) and 't = (double)(0 + __rest.Length);' in filled(log)
    assert tag['ok'] and tag['params'] == [dict(name='e', type='value'), dict(name='__rest', type='rest')]
    assert 'i = SourceServices.Current.Array(__rest);' in filled(tag) and 'n = (double)(1 + __rest.Length);' in filled(tag)
    # A loop that does not start at the declared parameter count is not a rest parameter: the method takes the call's
    # own arguments instead.
    assert rows['S.odd']['ok'] and rows['S.odd']['params'][-1] == dict(name='__arguments', type='arguments')
    known = {'S': {n: dict(returns=rows['S.' + n]['returns'], params=rows['S.' + n]['params']) for n in ('log', 'tag')}}
    go = filled(convert(known)['S.go'])
    # Calls to the class's own rest methods pass the further arguments as an array, possibly empty.
    assert 'this.log(new object[] { (object)1.0, (object)"a" });' in go and 'this.log(new object[] {  });' in go
    assert 'this.tag((object)",", new object[] { (object)2.0, (object)3.0 })' in go
    assert native_methods.argument(dict(name='__rest', type='rest'), 1) == 'Rest(args, 1)'
    compile_component(tmp_path, 'S', convert(known), ('log', 'tag', 'go'))


def test_async_functions_started_inside_a_method_are_source_promises(tmp_path):
    started = ASYNC.replace('return i}();}();',
                            'i.prototype.fire=function(){this.count=2,o(this,void 0,void 0,function(){return r(this,function(e){return this.count=3,[2];});});};'
                            'i.prototype.later=function(){var t=this;setTimeout(function(){return o(t,void 0,void 0,function(){return r(this,function(e){return[2];});});});};'
                            'i.prototype.arrow=function(){var t=this;return[1].map(()=>o(this,void 0,void 0,function(){return r(this,function(e){return this.count=4,[2];});}))};'
                            'i.prototype.all=function(e){return o(this,void 0,void 0,function(){var t=this;return r(this,function(n){switch(n.label){case 0:'
                            'return[4,Promise.all(e.map(function(e){return o(t,void 0,void 0,function(){return r(this,function(i){switch(i.label){'
                            'case 0:return e?[3,2]:[4,Ip.wait(1)];case 1:i.sent(),i.label=2;case 2:return[2];}});});}))];case 1:return n.sent(),[2];}});});};'
                            'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(started)
    names = ('fire', 'later', 'arrow', 'all')
    starts = {n: len(started[:started.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in names}
    methods = [dict(key='A.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {'count': 'double'} for m in methods})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    # Started and not awaited: the method goes on with the Promise discarded, as the source does.
    fire = filled(rows['A.fire'])
    assert rows['A.fire']['ok'] and rows['A.fire']['returns'] == 'void'
    assert fire.index('this.count = 2.0;') < fire.index('SourceServices.Current.Async(async () =>') and 'this.count = 3.0;' in fire
    # Inside an arrow function the receiver is still the component.
    arrow = filled(rows['A.arrow'])
    assert rows['A.arrow']['ok'] and 'SourceServices.Current.Async(async () =>' in arrow and 'this.count = 4.0;' in arrow
    # An async body started inside another one keeps its own jumps and labels.
    nested = filled(rows['A.all'])
    assert rows['A.all']['ok'] and 'goto L3_2;' in nested and 'L3_2: ;' in nested and '/*<async>*/' not in nested
    # Inside a plain function, started with an alias of the component as the receiver.
    later = filled(rows['A.later'])
    assert rows['A.later']['ok'] and later.index('SourceServices.Current.Function(') < later.index('SourceServices.Current.Async(async () =>')


def test_bare_var_declarations_hold_undefined_from_the_start_of_their_function(tmp_path):
    source = ('!function(){var c=function(){function i(){}'
              'i.prototype.walk=function(e){var t=0;if(e)for(var n=e.next();!n.done;n=e.next())(o=n.value)&&(t=t+1);'
              'if(t){var o;}return o};'
              'i.prototype.inner=function(e){return e.map(function(t){return(r=t)&&r.x;var r;})};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    names = ('walk', 'inner')
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in names}
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=[dict(key='S.' + n, start=s, kind='method', name=n) for n, s in starts.items()],
                                                fields={'S.' + n: {} for n in names})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    walk = filled(rows['S.walk'])
    # Assigned as a value before its `var o;` line: one local for the whole method, declared once, holding undefined.
    assert rows['S.walk']['ok'] and walk.count('object o = SourceServices.Current.Undefined;') == 1 and '(o = ' in walk
    inner = filled(rows['S.inner'])
    assert rows['S.inner']['ok'] and inner.count('object r = SourceServices.Current.Undefined;') == 1


CTOR_SOURCE = ('var G=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.stars=[],t.count=0,'
               't.mode="a",t}return i}(cc.Component);'
               'var H=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.stars=Ip.make(),t}return i}(cc.Component);'
               'var K=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.other=1,t}return i}(cc.Component);'
               'var J=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.stars=Ip.make(t.mode),t}return i}(cc.Component);')


def test_constructor_writes_to_fields_the_source_object_keeps_go_there(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(CTOR_SOURCE)
    starts = [len(CTOR_SOURCE[:m.start()].encode()) for m in __import__('re').finditer(r'function i\(\)', CTOR_SOURCE)]
    spec = dict(fields=dict(count=dict(storage='double', serialized=False, initial=0)), source=['mode', 'stars'])
    methods = [dict(key=k + '.constructor', start=s, kind='constructor', name='__construct') for k, s in zip('GHKJ', starts)]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {'count': 'double'} for m in methods},
                                                ctors={m['key']: spec for m in methods})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    g = filled(rows['G.constructor'])
    names, _ = native_methods.settle_uses(rows['G.constructor']['uses'])
    source = native_methods.fill(rows['G.constructor']['sourceBody'], names)
    # Written on the source object as it is constructed, attached or not: a prefab template never attaches, and
    # its clones copy what it holds. A serialized value restored later still wins.
    assert rows['G.constructor']['ok']
    assert 'SourceServices.Current.Set(__source, "stars", SourceServices.Current.Array(new object[] {  }), true);' in source
    assert 'SourceServices.Current.Set(__source, "mode", (object)"a", true);' in source
    assert 'this.count = 0.0;' in g and '"mode"' not in g and 'this.count' not in source
    # A value that runs source code without the object being built is converted on its own and made at
    # construction too; one that reads the object (`t.size`) keeps the constructor in the host.
    names, _ = native_methods.settle_uses(rows['H.constructor']['uses'])
    h = native_methods.fill(rows['H.constructor']['sourceBody'], names)
    assert rows['H.constructor']['ok'] and 'SourceServices.Current.Set(__source, "stars", ' in h and '"make"' in h, rows['H.constructor']
    assert not rows['J.constructor']['ok'] and 'source object keeps' in rows['J.constructor']['unresolved']
    # A field neither the component nor the source object is known to keep still keeps the constructor in the host.
    assert not rows['K.constructor']['ok'] and 'constructor writes other' in rows['K.constructor']['unresolved']


def test_methods_named_like_csharp_keywords_are_verbatim_members(tmp_path):
    source = ('!function(){var c=function(){function i(){}'
              'i.prototype.lock=function(){this.total=1;};'
              'i.prototype.run=function(){this.lock();return this.total;};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in ('lock', 'run')}
    methods = [dict(key='K.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {'total': 'double'} for m in methods},
                                                known={'K': {'lock': dict(returns='void', params=[])}})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    assert rows['K.run']['ok'] and 'this.@lock();' in filled(rows['K.run'])
    # The component declares it, and the glue calls it, as a verbatim identifier.
    declared = native_methods.members(dict(script='K', nativeMethods=[dict(name='lock', kind='method', returns='void', params=[], body='')]))
    assert '        public void @lock()' in declared
    entry = dict(className='K', methods=[dict(name='lock', kind='method', className='K', returns='void', params=[])])
    assert native_methods.forward_line(entry, entry['methods'][0], 'C.K').endswith('Native<C.K>(self, "K.lock").@lock(); return V.Undefined; };')
    # A Unity member of the same name stays in the host: the engine would call it or the member would be hidden.
    assert {'Reset', 'print', 'tag'} <= native_methods.UNITY_MEMBERS and 'lock' not in native_methods.UNITY_MEMBERS


def test_a_property_whose_accessors_differ_only_by_a_source_value_moves_as_a_source_value():
    def accessor(name, kind, returns, param=None, body=''):
        return dict(name=name, kind=kind, className='P', returns=returns, params=[dict(name='e', type=param)] if param else [], body=body)
    entry = dict(script='P', className='P', hostMethods=[], nativeMethods=[
        # A number field read back, a source value written: the source setter clamps whatever it is given.
        accessor('progress', 'get', 'double', body='return this._progress;'),
        accessor('progress', 'set', 'void', 'value', body='work(e);'),
        # A source value read, a number written.
        accessor('level', 'get', 'value', body='return x;'),
        accessor('level', 'set', 'void', 'double', body='use(e);'),
        # Two typed kinds cannot meet.
        accessor('mode', 'get', 'string', body='return "a";'),
        accessor('mode', 'set', 'void', 'double', body=''),
    ])
    native_methods.settle_accessors(entry)
    assert {(m['name'], m['kind'], m['propertyType']) for m in entry['nativeMethods']} == {
        ('progress', 'get', 'value'), ('progress', 'set', 'value'), ('level', 'get', 'value'), ('level', 'set', 'value')}
    assert [(m['name'], m['unresolved']) for m in entry['hostMethods']] == [('mode', 'property accessors do not move together')] * 2
    text = '\n'.join(native_methods.members(entry))
    assert 'public object progress' in text and 'object e = value;' in text
    # The number setter converts its value once on entry.
    assert 'public object level' in text and 'double e = SourceServices.Current.Number(value);' in text
    # The forward hands the setter the source value as it is.
    setter = next(m for m in entry['nativeMethods'] if m['name'] == 'level' and m['kind'] == 'set')
    line = native_methods.forward_line(dict(className='P'), setter, 'C.P')
    assert '.level = Arg(args, 0);' in line
    assert native_methods.property_type({'double'}) == 'double' and native_methods.property_type({'bool', 'value'}) == 'value'
    assert native_methods.property_type({'double', 'string'}) is None and native_methods.property_type({'void'}) is None


def test_delete_removes_a_property_of_a_source_value(tmp_path):
    source = ('!function(){var Ip;var c=function(){function i(){}'
              'i.prototype.drop=function(e,t){delete e.cache;var n=delete e[t];Ip.note(n);return n;};'
              'i.prototype.own=function(){delete this.cache;};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in ('drop', 'own')}
    methods = [dict(key='D.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {} for m in methods})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    drop = filled(rows['D.drop'])
    assert rows['D.drop']['ok'] and rows['D.drop']['returns'] == 'bool'
    assert '_ = (object)SourceServices.Current.Delete(e, (object)"cache");' in drop and 'n = SourceServices.Current.Delete(e, t);' in drop
    assert 'bool n = default;' in drop
    # The component's own members are C# fields: deleting one keeps the method in the host.
    assert not rows['D.own']['ok'] and rows['D.own']['unresolved'] == 'operator delete'
    compile_component(tmp_path, 'D', rows, ['drop'])


def test_a_bare_return_beside_a_return_with_a_value_returns_source_values(tmp_path):
    source = ('!function(){var Ip;var c=function(){function i(){}'
              'i.prototype.find=function(e){if(!e)return;Ip.note(e);return 3;};'
              'i.prototype.late=function(e){if(e)return 1;return;};'
              'i.prototype.none=function(e){if(e)return;Ip.note(e);};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    names = ('find', 'late', 'none')
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in names}
    methods = [dict(key='R.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {} for m in methods})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    assert all(rows['R.' + n]['ok'] for n in names), {n: rows['R.' + n].get('unresolved') for n in names}
    # The bare return gives undefined, as in JavaScript; the method returns source values.
    for name in ('find', 'late'):
        body = filled(rows['R.' + name])
        assert rows['R.' + name]['returns'] == 'value' and 'return SourceServices.Current.Undefined;' in body
    assert 'return (object)3.0;' in filled(rows['R.find']) and 'return (object)1.0;' in filled(rows['R.late'])
    # Only bare returns: still a void method.
    assert rows['R.none']['returns'] == 'void' and 'return;' in filled(rows['R.none'])
    compile_component(tmp_path, 'R', rows, list(names))


def test_constant_keys_that_are_not_csharp_identifiers_get_csharp_names(tmp_path):
    assert [native_methods.cs_key(k) for k in ('default', '$skin', '2x', 'a-b', 'ok')] == ['@default', '_x24_skin', '_2x', 'a_x2D_b', 'ok']
    constants = [dict(name='Gs', start=7, path=['default'], type='double', value=1),
                 dict(name='Gs', start=7, path=['$skin', '2x'], type='string', value='s'),
                 dict(name='Gs', start=7, path=['ok'], type='bool', value=True)]
    owners = [dict(className='C', methods=[dict(name='m', kind='method', className='C', uses=dict(constants=constants, services=[]))])]
    names, reason = native_methods.settle_uses(dict(constants=constants, services=[]))
    assert reason is None
    owner = native_methods.binding_name('Gs', 7)
    assert names[('CONST', 7, 'default')] == f'Constants.{owner}.@default'
    assert names[('CONST', 7, '$skin.2x')] == f'Constants.{owner}._x24_skin._2x'
    script = native_methods.constants_script('Ns', owners)
    assert 'public const double @default = 1.0;' in script and 'public static class _x24_skin' in script
    assert 'public const string _2x = "s";' in script
    dotnet = shutil.which('dotnet')
    if not dotnet:
        return
    out = Path(tempfile.mkdtemp(dir=tmp_path))
    (out / 'Constants.cs').write_text(script)
    (out / 'Use.cs').write_text('namespace Ns { static class Use { static object[] All => new object[] { '
                                + ', '.join(names.values()) + ' }; } }')
    (out / 'P.csproj').write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Library</OutputType>'
                                  '<TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>')
    (out / 'NuGet.Config').write_text('<configuration><packageSources><clear /></packageSources></configuration>')
    result = subprocess.run([dotnet, 'build', str(out / 'P.csproj'), '--property:RestoreConfigFile=' + str(out / 'NuGet.Config')],
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout[-2000:]


def test_a_constant_namespace_indexed_by_a_runtime_key_is_read_from_its_module_slot(tmp_path):
    source = SERVICES.replace('return i}();}();', 'i.prototype.pick=function(e){return xu[e];};'
                                                    'i.prototype.level2=function(e){return xu.Level[e];};return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in ('pick', 'level2', 'level')}
    methods = [dict(key='Sound.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {} for m in methods})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    xu = native_methods.binding_name('xu', len(source[:source.index('xu,')].encode()))
    # The namespace object comes from its module slot; the key is looked up as JavaScript would.
    assert rows['Sound.pick']['ok'], rows['Sound.pick']
    assert f'SourceServices.Current.Index(SourceServices.Current.Get_{xu}(), e)' in filled(rows['Sound.pick'])
    assert rows['Sound.level2']['ok'], rows['Sound.level2']
    # A fixed path still becomes a C# constant.
    assert rows['Sound.level']['ok'] and 'Constants.' in filled(rows['Sound.level'])


def test_a_property_with_only_a_getter_is_read_on_the_component_and_never_written(tmp_path):
    source = ('!function(){var c=function(){function i(){}'
              'i.prototype.read=function(){return this.title+"!";};'
              'i.prototype.write=function(){this.title="x";};'
              'i.prototype.bump=function(){this.count++;};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    names = ('read', 'write', 'bump')
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in names}
    methods = [dict(key='T.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {} for m in methods},
                                                accessors={'T': {'title': 'string', 'count': 'double'}},
                                                readonly={'T': ['count', 'title']})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    assert rows['T.read']['ok'] and 'this.title' in filled(rows['T.read']) and 'SourceNodes.Current.Self' not in filled(rows['T.read'])
    assert not rows['T.write']['ok'] and rows['T.write']['unresolved'] == 'write to the getter-only property title'
    # An update goes through the source object, which throws as strict JavaScript does; reaching its own accessor
    # through the source object then keeps the class in the host.
    assert rows['T.bump']['ok'] and 'SourceNodes.Current.Self(this), "count"' in filled(rows['T.bump'])


def test_a_plain_class_names_itself_through_the_module_binding_it_is_stored_in(tmp_path):
    source = ('!function(){var Q=function(){function e(){}e.prototype.copy=function(){return new e();};'
              'e.prototype.total=function(){return e.count+1;};e.count=0;return e;}();'
              'var R=function(){function e(){}e.prototype.copy=function(){return new e();};return e;}();R=null;}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    marks = [m.start() + len('e.prototype.copy=') for m in __import__('re').finditer(r'e\.prototype\.copy=', source)]
    total = source.index('e.prototype.total=') + len('e.prototype.total=')
    methods = [dict(key='Q.copy', start=marks[0], kind='method', name='copy'), dict(key='Q.total', start=total, kind='method', name='total'),
               dict(key='R.copy', start=marks[1], kind='method', name='copy')]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {} for m in methods}, records=['Q', 'R'])).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    q = native_methods.binding_name('Q', len(source[:source.index('Q=')].encode()))
    assert rows['Q.copy']['ok'], rows['Q.copy']
    assert f'SourceServices.Current.New(SourceServices.Current.Get_{q}(), new object[] {{  }})' in filled(rows['Q.copy'])
    assert rows['Q.total']['ok'] and f'SourceServices.Current.Get_{q}()' in filled(rows['Q.total'])
    # A module binding written again may no longer hold the class: the method stays in the host.
    assert not rows['R.copy']['ok'] and rows['R.copy']['unresolved'] == 'class of a plain class'


def test_converted_spans_cover_static_methods_and_plain_constructors():
    row = dict(methods=[dict(name='run', kind='method', start=10, end=20)], statics=[dict(name='make', kind='static_method', start=30, end=40)],
               constructor=dict(start=50, end=60))
    entry = dict(classId='P', nativeMethods=[dict(name='run', kind='method', start=10), dict(name='make', kind='static', start=30),
                                             dict(name='__construct', kind='init', start=50)])
    spans = native_methods.converted_spans([entry], {'P': row})
    assert spans == [(10, 20), (30, 40), (50, 60)]
    # A call inside any of them is converted code's own.
    assert native_methods.inside(spans, 35) and native_methods.inside(spans, 55) and not native_methods.inside(spans, 45)


def test_a_method_reading_arguments_takes_the_call_arguments(tmp_path):
    source = ('!function(){var Ip;var c=function(){function i(){}'
              'i.prototype.pick=function(e){return arguments.length>1?arguments[1]:e;};'
              'i.prototype.relay=function(){return Ip.send.apply(Ip,arguments);};'
              'i.prototype.use=function(){return this.pick(1,2);};'
              'i.prototype.inner=function(){return function(){return arguments.length;};};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    names = ('pick', 'relay', 'use', 'inner')
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in names}
    methods = [dict(key='G.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    known = {'G': {'pick': dict(returns='value', params=[dict(name='e', type='value'), dict(name='__arguments', type='arguments')])}}
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {} for m in methods}, known=known)).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    pick = rows['G.pick']
    assert pick['ok'] and pick['params'] == [dict(name='e', type='value'), dict(name='__arguments', type='arguments')]
    body = filled(pick)
    assert '((double)__arguments.Length > 1.0)' in body and 'SourceServices.Current.Index(SourceServices.Current.Array(__arguments), (object)1.0)' in body
    assert rows['G.relay']['ok'] and 'SourceServices.Current.Array(__arguments)' in filled(rows['G.relay'])
    # A call to it from converted code goes through the source runtime, whose forward passes the arguments.
    assert rows['G.use']['ok'] and '"pick"' in filled(rows['G.use'])
    # A function inside the method has its own arguments: still the host's.
    assert not rows['G.inner']['ok']
    assert native_methods.argument(dict(type='arguments'), 1) == 'args'
    compile_component(tmp_path, 'G', rows, ['pick', 'relay'])


def test_a_plain_subclass_constructor_calls_its_base_with_the_call_arguments(tmp_path):
    source = ('!function(){var t=function(a,b){};var A=function(){function e(n){this.v=n}return e}();'
              'var B=function(e){function i(){var n=null!==e&&e.apply(this,arguments)||this;return n.w=2,n}return t(i,e),i}(A);}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    start = len(source[:source.index('function i(){var n')].encode())
    methods = [dict(key='B.constructor:init', start=start, kind='init', name='__construct')]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {} for m in methods}, records=['A', 'B'])).encode())
    row = json.loads(proc.stdout.decode().splitlines()[0])
    assert row['ok'], row
    body = filled(row)
    a = native_methods.binding_name('A', len(source[:source.index('A=')].encode()))
    # The base is the module binding the wrapper was called with; it runs with the same source object and arguments.
    assert (f'SourceServices.Current.Call(SourceServices.Current.Get_{a}(), "apply", new object[] {{ __source, '
            'SourceServices.Current.Array(__arguments) })') in body
    assert 'SourceServices.Current.Set(n, "w", (object)2.0, ' in body and row['params'] == [dict(name='__arguments', type='arguments')]


def test_functions_a_module_declares_convert_with_the_modules_bindings_as_slots(tmp_path):
    from grea.recovery.code.js import class_shapes
    source = ('!function(e,t){var Ip={};function twice(n){return n*2}var add=function(n,o){return twice(n)+o+Ip.base};'
              'function self(){return this}var k=1;k=2;}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    rows, entries = class_shapes.module_plan(path, {1})
    (row,), (entry,) = rows, entries
    assert entry['className'] == 'Module_1' and entry['record'] and entry['module']
    assert [m['name'] for m in row['methods']] == ['twice', 'add', 'self']
    methods = [dict(key='Module_1.' + m['name'], start=m['start'], kind='method', name=m['name']) for m in row['methods']]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {} for m in methods}, records=['Module_1'],
                                                modules=['Module_1'], moduleScopes=[1])).encode())
    out = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    assert all(out['Module_1.' + n]['ok'] for n in ('twice', 'add', 'self')), out
    add = filled(out['Module_1.add'])
    # Another function of the module is called, and a value of it read, through its slot when the call runs.
    twice = native_methods.binding_name('twice', len(source[:source.index('function twice')].encode()) + len('function '))
    assert f'SourceServices.Current.{twice}(n)' in add and 'SourceServices.Current.Get_Ip_' in add
    # `this` is the receiver the function is called with.
    assert 'return __source;' in filled(out['Module_1.self'])
    # A compiled helper of the module stays as the host has it.
    helper = ('!function(){var o=function(e,t,i,n){return new(i||(i=Promise))(function(o,r){function a(e){try{l(n.next(e))}catch(e){r(e)}}'
              'function s(e){try{l(n.throw(e))}catch(e){r(e)}}function l(e){}l((n=n.apply(e,t||[])).next())})};}();')
    path.write_text(helper)
    rows, _ = class_shapes.module_plan(path, {1})
    m = rows[0]['methods'][0]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=[dict(key='Module_1.o', start=m['start'], kind='method', name='o')],
                                                fields={'Module_1.o': {}}, records=['Module_1'], modules=['Module_1'])).encode())
    row = json.loads(proc.stdout.decode().splitlines()[0])
    assert not row['ok'] and row['unresolved'] == 'compiled helper'


def test_inherited_names_are_never_entries_of_the_converters_tables(tmp_path):
    source = ('!function(){var c=function(){function i(){}'
              'i.prototype.id=function(){return Math.random().toString(36).slice(2,8);};'
              'i.prototype.top=function(e){return Math.max(e,1);};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in ('id', 'top')}
    methods = [dict(key='T.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {} for m in methods})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    body = filled(rows['T.id'])
    # toString of a number is the source runtime's, not an entry Math's table inherits.
    assert '[native code]' not in body and '"toString"' in body
    assert 'System.Math.Max(' in filled(rows['T.top'])


def test_object_literal_members_and_namespace_functions_of_a_module_convert(tmp_path):
    from grea.recovery.code.js import class_shapes
    source = ('!function(){var Mgr={count:0,add:function(n){this.count+=n;return this.count}},ns;'
              '!function(e){e.size=function(){return e.items.length},e.items=[]}(ns||(ns={}));}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    rows, entries = class_shapes.module_plan(path, {1})
    names = [m['name'] for m in rows[0]['methods']]
    assert names == ['Mgr_add', 'ns_size']
    methods = [dict(key='Module_1.' + m['name'], start=m['start'], kind='method', name=m['name']) for m in rows[0]['methods']]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {} for m in methods}, records=['Module_1'],
                                                modules=['Module_1'], moduleScopes=[1])).encode())
    out = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    assert all(r['ok'] for r in out.values()), out
    # An object literal's method runs on the object it is called on.
    assert 'SourceServices.Current.Member(__source, "count")' in filled(out['Module_1.Mgr_add'])
    # The namespace block's parameter is the namespace, read from the binding the block was given.
    ns = native_methods.binding_name('ns', len(source[:source.index(',ns;') + 1].encode()))
    assert f'SourceServices.Current.Get_{ns}()' in filled(out['Module_1.ns_size'])


def test_the_frame_time_of_update_is_a_number(tmp_path):
    source = ('!function(){var c=function(){function i(){}'
              'i.prototype.update=function(e){this.elapsed+=e;this.elapsed>1&&(this.elapsed=0);};'
              'i.prototype.tick=function(e){this.elapsed+=e;};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in ('update', 'tick')}
    methods = [dict(key='U.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {'elapsed': 'double'} for m in methods})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    # The engine passes update a number: the frame time adds to a number field natively.
    assert rows['U.update']['ok'] and rows['U.update']['params'] == [dict(name='e', type='double')]
    assert 'this.elapsed += e;' in filled(rows['U.update']) or '(this.elapsed + e)' in filled(rows['U.update'])
    # Another method given a source value still may get a string: it stays in the host.
    assert not rows['U.tick']['ok'] and rows['U.tick']['unresolved'] == 'this.elapsed = value'


def test_source_held_constructor_writes_run_as_the_source_object_is_constructed():
    method = dict(name='__construct', kind='constructor', className='G', marker=7, returns='void', params=[],
                  body='            this.count = 0.0;', sourceBody='            SourceServices.Current.Set(__source, "mode", (object)"a", true);',
                  sourceConstruct=True)
    declared = native_methods.members(dict(script='G', nativeMethods=[method]))
    assert '        public static void __constructSource(object __source)' in declared
    # Both a class in the host and one that left it register the writes by their script, apart from the component.
    entry = dict(className='G', uuid='u-1', methods=[dict(method)])
    hosted = native_methods.glue([entry], 'C')
    left = native_methods.glue([dict(entry, exit=True)], 'C')
    for lines in (hosted, left):
        assert '            SourceConstructor(host, "u-1", s => C.G.__constructSource(s));' in lines
    # Construct makes them right after the base call, before the component's writes wait for it to attach.
    from grea.recovery.code.js import native_fields
    runtime = Path(native_fields.__file__).read_text()
    base, write, attach = (runtime.index(t) for t in ('V.InvokeMember(@base, "apply"', 'sourceConstructs.TryGetValue((object)V.Index(function, "prototype")',
                                                       'if (construct == null) return instance;'))
    assert base < write < attach


def test_a_class_with_method_decorators_leaves_the_host_keeping_what_they_wrap():
    # `n([on(Evt.Open)], i.prototype, "onOpen", null)`: the decorator may replace onOpen and wraps onEnable.
    row = dict(methods=[dict(name=n, kind='method') for n in ('onEnable', 'onOpen', 'draw')],
               decorated=[dict(name='onOpen', method=True)], statics=[])
    entry = dict(classId='W', className='W', hostMethods=[], replaced=['onEnable', 'onOpen'],
                 nativeMethods=[dict(name=n, kind='method', body='') for n in ('onEnable', 'onOpen', 'draw')])
    assert native_methods.exit_blocker(entry, row, set()) is None
    accessor = dict(entry, nativeMethods=entry['nativeMethods'] + [dict(name='onOpen', kind='get', body='')])
    assert native_methods.exit_blocker(accessor, row, set()) == 'a method decorator wraps an accessor'
    methods = [dict(name=n, kind='method', className='W', marker=m, returns='void', params=[])
               for n, m in (('onEnable', 40), ('onOpen', 90), ('draw', 140))]
    owner = dict(className='W', uuid='w', exit=True, replaced=['onEnable', 'onOpen'], methods=methods, dispatched=['draw'])
    lines = native_methods.own_lines(owner, 'C.W')
    # The lifecycle calls the prototype for onEnable, where the decorator's wrapper calls the forward.
    assert not any('Own(host, "w", "onEnable"' in line for line in lines)
    assert any(line.startswith('            NativeMethodForwards.W_onEnable = ') for line in lines)
    assert any(line.startswith('            NativeMethodForwards.W_onOpen = ') for line in lines)
    assert native_methods.direct_methods(dict(owner, directCalls=[dict(name='onOpen', at=1)])) == [methods[2]]
    draft = ''.join(f'dynamic d{m} = (((i).prototype).{n} = /* source-function:method@{m} */ ((dynamic)new HostFunction(0, '
                    f'(dynamic r{m}, object[] a{m}, HostFunction f{m}) => {{\nreturn Undefined;\n}}, true))); '
                    for n, m in (('onEnable', 40), ('onOpen', 90), ('draw', 140)))
    path = 'Assets/Game/Scripts/SourcePackage/Generated/Modules/M.cs'
    writes = {path: ('{ ' + draft + '}\n').encode()}
    native_methods.lower(writes, [owner])
    text = writes[path].decode()
    # Their draft functions stay and forward, so the decorators wrap them; draw leaves the prototype.
    assert 'return global::Grea.NativeMethodForwards.W_onEnable(r40, a40);' in text
    assert 'return global::Grea.NativeMethodForwards.W_onOpen(r90, a90);' in text
    assert '.draw = ' not in text
    forwards = writes[native_methods.FORWARDS].decode()
    assert 'W_onEnable' in forwards and 'W_onOpen' in forwards


def test_a_regular_expression_literal_is_a_fresh_pattern_object(tmp_path):
    source = '!function(){var c=function(){function i(){}i.prototype.area=function(e){return /Area(\\d+)$/gi.exec(e)};return i}();}();'
    path = tmp_path / 'game.js'
    path.write_text(source)
    start = len(source[:source.index('i.prototype.area=') + len('i.prototype.area=')].encode())
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=[dict(key='S.area', start=start, kind='method', name='area')], fields={'S.area': {}})).encode())
    row = next(map(json.loads, proc.stdout.decode().splitlines()))
    # Made by the value adapter as the drafts make it: a new object each evaluation, lastIndex starting at 0.
    assert row['ok'] and 'SourceServices.Current.RegExp("Area(\\\\d+)$", "gi")' in filled(row), row


def test_a_property_other_code_reaches_by_name_keeps_its_accessor_once_the_class_leaves():
    methods = [dict(name='tone', kind='get', className='Bell', marker=40, returns='double', params=[]),
               dict(name='tone', kind='set', className='Bell', marker=90, returns='void', params=[dict(name='e', type='double')]),
               dict(name='pitch', kind='get', className='Bell', marker=140, returns='double', params=[])]
    owner = dict(className='Bell', uuid='b', exit=True, sharedAccessors=['tone'], methods=methods)
    lines = native_methods.own_lines(owner, 'C.Bell')
    assert any(line.startswith('            NativeMethodForwards.Bell_tone_get = ') for line in lines), lines
    assert any(line.startswith('            NativeMethodForwards.Bell_tone_set = ') for line in lines)
    assert not any('pitch' in line for line in lines)
    def prop(name, pairs):
        inner = ', '.join(f'{{ "{k}", (object)(/* source-function:function@{m} */ ((dynamic)new HostFunction({n}, '
                          f'(dynamic r{m}, object[] a{m}, HostFunction f{m}) => {{\nreturn work();\n}}, true))) }}' for k, m, n in pairs)
        return (f'dynamic d{name} = (Host.ObjectConstructor).defineProperty((i).prototype, "{name}", ((dynamic)new HostObject {{ '
                f'{inner}, {{ "enumerable", (object)(false) }} }}));\n')
    draft = prop('tone', (('get', 40, 0), ('set', 90, 1))) + prop('pitch', (('get', 140, 0),))
    path = 'Assets/Game/Scripts/SourcePackage/Generated/Modules/M.cs'
    writes = {path: draft.encode()}
    native_methods.lower(writes, [owner])
    text = writes[path].decode()
    assert 'NativeMethodForwards.Bell_tone_get(r40, a40)' in text and 'NativeMethodForwards.Bell_tone_set(r90, a90)' in text
    # A property nothing outside reaches loses its function, as before.
    assert '(object)(((dynamic)Host.Undefined))' in text and 'r140' not in text


def test_a_computed_member_assignment_used_as_a_value_writes_then_yields_the_value(tmp_path):
    source = ('!function(){var c=function(){function i(){}i.prototype.copy=function(e){var t={};Object.keys(e).forEach(function(i){return t[i]=e[i];});'
              'return t},i.prototype.list=function(e){var o=this.rows;return (o[e]||(o[e]=[])).length+(this.count=2)+(o.size=1)};return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in ('copy', 'list')}
    methods = [dict(key='S.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {'count': 'double'} for m in methods})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    assert rows['S.copy']['ok'] and rows['S.list']['ok'], rows
    copy, listing = filled(rows['S.copy']), filled(rows['S.list'])
    # Target, key, then value, as JavaScript evaluates them; the expression is the value it assigned.
    assert 'return SourceServices.Current.AssignKey(t, i, SourceServices.Current.Index(e, i));' in copy
    assert 'SourceServices.Current.AssignKey(o, e, SourceServices.Current.Array(new object[] {  }))' in listing
    assert '(this.count = 2.0)' in listing and 'SourceServices.Current.Assign(o, "size", (object)1.0, ' in listing


def test_a_var_read_where_its_declaration_may_not_have_run_holds_undefined(tmp_path):
    source = ('!function(){var c=function(){function i(){}i.prototype.a=function(e){if(e){var x=1}return x};'
              'i.prototype.b=function(e){switch(e){case 1:var y=2;break;case 2:return y}return 0};'
              'i.prototype.c=function(e){var z=1;if(e){var w=2;z=w+1}return z};return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in 'abc'}
    methods = [dict(key='S.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {} for m in methods})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    assert all(row['ok'] for row in rows.values()), rows
    # `a(false)` and `b(2)` read a var whose declaration never ran: undefined in JavaScript, so a source value here.
    assert 'object x = SourceServices.Current.Undefined;' in filled(rows['S.a'])
    # A `var` in a switch case is declared at the top; read from another case, it is undefined until assigned.
    assert 'object y = SourceServices.Current.Undefined;' in filled(rows['S.b']) and 'y = (object)2.0;' in filled(rows['S.b'])
    # Every use after its declaration in the same block: it keeps its C# type.
    c = filled(rows['S.c'])
    assert 'double z = default;' in c and 'double w = default;' in c


def test_a_call_with_more_arguments_than_its_own_method_takes_goes_through_the_source_object(tmp_path):
    source = ('!function(){var c=function(){function i(){}i.prototype.note=function(e){return e};'
              'i.prototype.run=function(){this.note("a");return this.note("b",1)};return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in ('note', 'run')}
    methods = [dict(key='S.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {} for m in methods},
                                                known={'S': {'note': dict(returns='value', params=[dict(name='e', type='value')])}})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    run = filled(rows['S.run'])
    # The call that fits stays a C# call; the other one is a JavaScript call, which its forward answers.
    assert rows['S.run']['ok'] and 'this.note((object)"a");' in run, run
    assert 'SourceServices.Current.Call(SourceNodes.Current.Self(this), "note", new object[] { "b", 1.0 })' in run


def test_an_element_increment_converts_the_element_once(tmp_path):
    source = '!function(){var c=function(){function i(){}i.prototype.bump=function(e){this.rows[e]++;return ++this.rows[e+1]};return i}();}();'
    path = tmp_path / 'game.js'
    path.write_text(source)
    start = len(source[:source.index('i.prototype.bump=') + len('i.prototype.bump=')].encode())
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=[dict(key='S.bump', start=start, kind='method', name='bump')], fields={'S.bump': {}})).encode())
    row = next(map(json.loads, proc.stdout.decode().splitlines()))
    body = filled(row)
    # The array and the index are evaluated once; the result is the old number, or the new one before it.
    assert row['ok'] and 'SourceServices.Current.IncrementKey(SourceServices.Current.Member(SourceNodes.Current.Self(this), "rows"), e, 1.0, false);' in body, body
    assert 'IncrementKey(SourceServices.Current.Member(SourceNodes.Current.Self(this), "rows"), SourceServices.Current.Add(e, (object)1.0), 1.0, true)' in body


def test_an_element_compound_assignment_evaluates_the_array_and_key_once(tmp_path):
    source = '!function(){var c=function(){function i(){}i.prototype.add=function(e,t){this.rows[e]+=t};return i}();}();'
    path = tmp_path / 'game.js'
    path.write_text(source)
    start = len(source[:source.index('i.prototype.add=') + len('i.prototype.add=')].encode())
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=[dict(key='S.add', start=start, kind='method', name='add')], fields={'S.add': {}})).encode())
    row = next(map(json.loads, proc.stdout.decode().splitlines()))
    body = filled(row)
    assert row['ok'], row
    assert 'object __target1 = SourceServices.Current.Member(SourceNodes.Current.Self(this), "rows"); object __key1 = e;' in body, body
    assert 'SourceServices.Current.SetKey(__target1, __key1, SourceServices.Current.Add(SourceServices.Current.Index(__target1, __key1), t));' in body


def test_a_closure_in_an_initializer_sees_the_local_being_declared(tmp_path):
    source = ('!function(){var c=function(){function i(){}i.prototype.track=function(e){var t=this,o=e.then(function(){'
              't.task===o&&(t.task=null)});return this.task=o,o};return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    start = len(source[:source.index('i.prototype.track=') + len('i.prototype.track=')].encode())
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=[dict(key='S.track', start=start, kind='method', name='track')], fields={'S.track': {}})).encode())
    row = next(map(json.loads, proc.stdout.decode().splitlines()))
    body = filled(row)
    # The closure runs later and reads o, which the method has stored by then; o exists, undefined, until then.
    assert row['ok'] and 'object o = SourceServices.Current.Undefined;' in body, row
    assert 'SourceServices.Current.Same(SourceServices.Current.Member(SourceNodes.Current.Self(this), "task"), o)' in body


def test_a_named_function_expression_using_its_own_name(tmp_path):
    source = ('!function(){var c=function(){function i(){}i.prototype.walk=function(e){if(!e)e=[];return function e(t,n){return n>=t.length?0:1+e(t,n+1)}(e,0)};'
              'i.prototype.once=function(){var t=this,a=function a(){t.unschedule(a)};this.schedule(a)};return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    starts = {n: len(source[:source.index('i.prototype.' + n + '=') + len('i.prototype.' + n + '=')].encode()) for n in ('walk', 'once')}
    methods = [dict(key='S.' + n, start=s, kind='method', name=n) for n, s in starts.items()]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {} for m in methods})).encode())
    rows = {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}
    # Inside `function e`, e is the function, not the parameter e of walk: the method stays in the host.
    assert not rows['S.walk']['ok'] and rows['S.walk']['unresolved'] == 'function expression name e'
    # `var a = function a(){...}` never written again: inside, a is the local holding the function.
    once = filled(rows['S.once'])
    assert rows['S.once']['ok'] and 'object a = SourceServices.Current.Undefined;' in once, rows['S.once']
    assert '"unschedule", new object[] { a }' in once


def test_unity_member_names_are_free_outside_a_component():
    # A plain class is a static class, and a component's statics live in a nested static class: no Unity members.
    assert native_methods.free_member('print', 'method', set(), record=True)
    assert native_methods.free_member('Reset', 'static', set(), record=True)
    assert not native_methods.free_member('Reset', 'method', set())
    assert not native_methods.free_member('ToString', 'method', set(), record=True)


def test_a_module_function_writes_a_module_binding_through_its_slot(tmp_path):
    from grea.recovery.code.js import class_shapes
    source = '!function(e,t){var busy=!1;function enter(){if(busy)return 0;busy=!0;return (busy=2)+1}}();'
    path = tmp_path / 'game.js'
    path.write_text(source)
    rows, _ = class_shapes.module_plan(path, {1})
    m = rows[0]['methods'][0]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=[dict(key='Module_1.enter', start=m['start'], kind='method', name='enter')],
                                                fields={'Module_1.enter': {}}, records=['Module_1'], modules=['Module_1'], moduleScopes=[1])).encode())
    row = json.loads(proc.stdout.decode().splitlines()[0])
    body = filled(row)
    busy = native_methods.binding_name('busy', len(source[:source.index('busy')].encode()))
    # The slot the drafts read holds the new value; as a value, the assignment is the value assigned.
    assert row['ok'] and f'SourceServices.Current.Set_{busy}((object)true);' in body, row
    assert f'SourceServices.Current.Set_{busy}((object)2.0)' in body
    service = next(s for s in row['uses']['services'] if s['kind'] == 'set')
    assert native_methods.service_member(service) == 'Set_' + busy


def test_a_plain_class_calls_a_base_member_the_host_keeps_through_the_base_prototype(tmp_path):
    source = ('!function(){var B=function(){function e(){}return e.prototype.hit=function(){delete this.k},e}();'
              'var S=function(e){function i(){return null!==e&&e.apply(this,arguments)||this}'
              'return i.prototype.go=function(){e.prototype.hit.call(this)},i}(B);}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    from grea.recovery.code.js import class_shapes
    _, rows = class_shapes.scan(path)
    sub = next(r for r in rows if r.get('binding') == 'S')
    start = next(m['start'] for m in sub['methods'] if m['name'] == 'go')
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=[dict(key='Plain_S.go', start=start, kind='method', name='go')], fields={'Plain_S.go': {}},
                                                records=['Plain_S'], extra=None, moduleScopes=[1],
                                                ancestry={'Plain_S': {'base': 'Plain_B'}})).encode())
    row = json.loads(proc.stdout.decode().splitlines()[0])
    body = filled(row)
    # B's hit stays in the host: the call reads it from B's prototype, B read from the module binding S's wrapper got.
    assert row['ok'] and 'Member(SourceServices.Current.Get_B_' in body and '"prototype"), "hit"), "call"), new object[] { __source });' in body, row


def test_a_member_the_typed_decisions_made_native_keeps_the_class_free_to_leave():
    row = dict(methods=[dict(name=n, kind='method') for n in ('onLoad', 'pick')], statics=[])
    entry = dict(classId='P', className='P', nativeMethods=[dict(name='onLoad', kind='method', body='Call(SourceNodes.Current.Self(this), "pick");')],
                 hostMethods=[dict(name='pick', kind='method', unresolved='lowered as a typed decision')])
    # Its function stays on the prototype: calls through the source object, and the lifecycle, find it there.
    assert native_methods.exit_blocker(entry, row, set()) is None
    other = dict(entry, hostMethods=entry['hostMethods'] + [dict(name='x', kind='method', unresolved='computed member')])
    assert native_methods.exit_blocker(other, row, set()) == 'members remain in the host'


def test_a_compound_assignment_on_another_object_used_as_a_value(tmp_path):
    source = ('!function(){var c=function(){function i(){}i.prototype.add=function(e,n){return e.get(1)?(e.get(1).value+=n+",",!0):(e.rows[n]-=1,!1)};'
              'return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    start = len(source[:source.index('i.prototype.add=') + len('i.prototype.add=')].encode())
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=[dict(key='S.add', start=start, kind='method', name='add')], fields={'S.add': {}})).encode())
    row = next(map(json.loads, proc.stdout.decode().splitlines()))
    body = filled(row)
    # The object once, the member read, then the right side evaluated and combined with it, the result stored.
    assert row['ok'] and 'SourceServices.Current.UpdateMember(SourceServices.Current.Call(e, "get", new object[] { 1.0 }), "value", ' in body, row
    assert '(System.Func<object, object>)(__old1 => (object)((string)SourceServices.Current.Add(__old1, ' in body
    assert 'SourceServices.Current.UpdateKey(SourceServices.Current.Member(e, "rows"), n, ' in body


def test_a_for_in_loop_inside_one_state_of_a_compiled_async_function(tmp_path):
    source = ASYNC.replace('return i}();}();', 'i.prototype.keys=function(t){return o(this,void 0,void 0,function(){var n,a;return r(this,function(e){switch(e.label){'
                           'case 0:a=0;for(n in t)a+=1;return[4,Ip.wait(a)];case 1:return e.sent(),[2,a];}});});};return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    start = len(source[:source.index('i.prototype.keys=') + len('i.prototype.keys=')].encode())
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=[dict(key='A.keys', start=start, kind='method', name='keys')], fields={'A.keys': {}})).encode())
    row = next(map(json.loads, proc.stdout.decode().splitlines()))
    assert row['ok'] and 'foreach (object __key' in filled(row), row


def test_unary_plus_and_number_keys_of_object_literals(tmp_path):
    source = '!function(){var c=function(){function i(){}i.prototype.size=function(e){var t={1:3,2.5:e};return +e+t[1]};return i}();}();'
    path = tmp_path / 'game.js'
    path.write_text(source)
    start = len(source[:source.index('i.prototype.size=') + len('i.prototype.size=')].encode())
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=[dict(key='S.size', start=start, kind='method', name='size')], fields={'S.size': {}})).encode())
    row = next(map(json.loads, proc.stdout.decode().splitlines()))
    body = filled(row)
    assert row['ok'] and 'new string[] { "1", "2.5" }' in body and 'SourceServices.Current.Number(e)' in body, row


def test_a_component_member_named_like_a_unity_member_it_may_hide():
    assert native_methods.free_member('tag', 'get', set()) and native_methods.free_member('print', 'method', set())
    # Unity calls its messages, and converted code uses gameObject itself.
    assert not native_methods.free_member('Reset', 'method', set()) and not native_methods.free_member('gameObject', 'get', set())
    entry = dict(script='Tags', nativeMethods=[dict(name='print', kind='method', returns='void', params=[], body=''),
                                               dict(name='tag', kind='get', returns='value', params=[], body='return null;')])
    declared = '\n'.join(native_methods.members(entry))
    assert 'public new void print()' in declared and 'public new object tag' in declared


def test_a_class_found_by_its_name_shares_all_its_members_once_it_leaves(tmp_path):
    source = ('cc._RF.push(e,"u9","Shown");var W=function(e){function i(){return null!==e&&e.apply(this,arguments)||this;}'
              'i.prototype.show=function(){};i.prototype.hide=function(){};return i}(cc.Component);cc._RF.pop();'
              'y.getComponent("Shown").show();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    begin = len(source[:source.index('"Shown");')].encode())
    start = len(source[:source.index('var W=')].encode()) + len('var W=')
    end = len(source[:source.index('(cc.Component)')].encode()) + len('(cc.Component)')
    frames = [dict(script='Shown', begin=begin, end=len(source[:source.index('cc._RF.pop()')].encode()))]
    by_id = {'Shown': dict(start=start, end=end, binding='W', statics=[], frame=dict(script='Shown', begin=begin),
                           methods=[dict(name='show', kind='method', start=start), dict(name='hide', kind='method', start=start)])}
    entries = [dict(classId='Shown', className='Shown', hostMethods=[],
                    nativeMethods=[dict(name='show', kind='method', body=''), dict(name='hide', kind='method', body='')])]
    native_methods.mark_exits(path, entries, by_id, set(), frames, frozenset())
    entry = entries[0]
    # Whatever finds it by name may call any method: all stay shared on the prototype.
    assert entry['exit'] is True and entry['dispatched'] == ['hide', 'show'], entry


def test_a_setter_whose_getter_the_typed_decisions_made_native_moves_alone():
    setter = dict(name='level', kind='set', className='Lv', marker=90, returns='void', params=[dict(name='e', type='double')],
                  body='            SourceServices.Current.Set(SourceNodes.Current.Self(this), "_level", (object)e, true);')
    entry = dict(script='Lv', nativeMethods=[setter],
                 hostMethods=[dict(name='level', kind='get', unresolved='lowered as a typed decision')])
    native_methods.settle_accessors(entry)
    assert entry['nativeMethods'] == [setter] and setter['setterOnly']
    # A component method the descriptor's set forwards to; the getter stays in the host's descriptor.
    assert '        public void __set_level(double e)' in native_methods.members(entry)
    owner = dict(className='Lv', uuid='lv', exit=True, methods=[setter])
    line = native_methods.forward_line(owner, setter, 'C.Lv')
    assert line.endswith('Native<C.Lv>(self, "Lv.level").__set_level(V.ToNumber(Arg(args, 0))); return V.Undefined; };'), line
    # Once the class leaves the host, its descriptor keeps the set function.
    assert native_methods.prototype_kept(owner) == {'level'}


def test_a_closures_typescript_rest_parameter_takes_its_own_further_arguments(tmp_path):
    source = ('!function(){var c=function(){function i(){}i.prototype.hook=function(e){e.on=function(t){for(var n=[],a=1;a<arguments.length;a++)n[a-1]=arguments[a];'
              'return n.length+a};};return i}();}();')
    path = tmp_path / 'game.js'
    path.write_text(source)
    start = len(source[:source.index('i.prototype.hook=') + len('i.prototype.hook=')].encode())
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=[dict(key='S.hook', start=start, kind='method', name='hook')], fields={'S.hook': {}})).encode())
    row = next(map(json.loads, proc.stdout.decode().splitlines()))
    body = filled(row)
    assert row['ok'], row
    assert 'n = SourceServices.Current.Array((__args1.Length > 1 ? new System.ArraySegment<object>(__args1, 1, __args1.Length - 1).ToArray() : new object[0]));' in body
    assert 'a = (double)System.Math.Max(1, __args1.Length);' in body


def test_a_class_that_left_the_host_loses_a_method_named_like_a_csharp_keyword():
    draft = ('{ dynamic d1 = (((i).prototype).@lock = /* source-function:method@40 */ ((dynamic)new HostFunction(0, '
             '(dynamic r1, object[] a2, HostFunction f3) => {\nreturn Undefined;\n}, true))); }\n')
    methods = [dict(name='lock', kind='method', className='Door', marker=40, returns='void', params=[])]
    path = 'Assets/Game/Scripts/SourcePackage/Generated/Modules/M.cs'
    writes = {path: draft.encode()}
    # The draft writes the member verbatim (`@lock`); its assignment leaves the prototype like any other.
    assert native_methods.lower(writes, [dict(className='Door', uuid='d', exit=True, methods=methods)]) == 1
    assert '@lock' not in writes[path].decode()


def test_a_forwarded_method_is_also_on_the_prototype_for_unproven_receivers():
    # `(d = view.getComponent(Hand)).showMerge()` is a call the conversion does not prove; JavaScript finds the
    # method on the prototype, so the shared function goes there too.
    methods = [dict(name='showMerge', kind='method', className='Hand', marker=40, returns='object', params=[dict(name='a', type='object')])]
    owner = dict(className='Hand', uuid='g', exit=True, methods=methods,
                 directCalls=[dict(name='showMerge', at=7)])
    lines = native_methods.own_lines(owner, 'C.Hand')
    assert '            MethodValue("g", "showMerge", 1, (self, args) => NativeMethodForwards.Hand_showMerge(self, args));' in lines
    assert '            Dispatched("g", "showMerge");' in lines


def test_a_class_found_by_name_shares_nothing_its_prototype_already_keeps():
    methods = [dict(name=n, kind='method', className='Hud', marker=m, returns='void', params=[])
               for n, m in (('onBuild', 40), ('render', 90))]
    # onBuild is decorated: its draft function stays on the prototype; only render gets a shared function.
    owner = dict(className='Hud', uuid='h', exit=True, replaced=['onBuild'], methods=methods, dispatched=['onBuild', 'render'])
    lines = native_methods.own_lines(owner, 'C.Hud')
    assert not any('Dispatched(' in l and '"onBuild"' in l for l in lines)
    assert any('Dispatched("h", "render")' in l for l in lines) and any('MethodValue("h", "render"' in l for l in lines)
