"""A recognized global event emitter: its subscriptions move into the framework's EventBus (F1)."""
import json
import subprocess
from pathlib import Path

from grea.host.provider_tools import node_executable
from grea.recovery.code.js import native_methods
from grea.recovery.code.js.code_drafts import prepare
from recovery.code.js.test_code_draft_environment import compile_check

ROOT = Path(__file__).resolve().parents[4]
GAME = ROOT / 'tools/unity/framework/packages/com.grea.framework/Runtime/Game/Contracts'

# The emitter class, as a Creator client compiles it (on/off/offByContext/emit/once/clear and their helpers).
EMITTER = 'function(){function e(){}return e.on=function(e,t,i,n){var o=this.events.get(e)||[];-1==this.findCallback(o,t,i)&&(this.insertSort(o,t,i,n),this.events.set(e,o));},e.off=function(e,t,i){if(t){var n=this.events.get(e);if(n){var o=this.findCallback(n,t,i);o>=0&&(n.splice(o,1),n.length<=0&&this.events.delete(e));}}else this.events.delete(e);},e.offByContext=function(e){var t=this;e&&this.events.forEach(function(i,n){for(var o=i.length;o--;)i[o].ctx===e&&i.splice(o,1);0===i.length&&t.events.delete(n);});},e.emit=function(e,t){var i=Array.from(this.events.get(e)||[]);i&&(i.sort(function(e,t){var i,n,o=null===(i=null==e?void 0:e.ctx)||void 0===i?void 0:i.node,r=null===(n=null==t?void 0:t.ctx)||void 0===n?void 0:n.node;return o&&r?o.uuid.localeCompare(r.uuid):o?1:r?-1:0;}),i.forEach(function(e,i){var n,o,r;try{e&&e.fn&&e.fn.call(e.ctx,t);}catch(t){v.error(t),v.error("--> "+i+"# failed: "+(null===(o=null===(n=null==e?void 0:e.ctx)||void 0===n?void 0:n.node)||void 0===o?void 0:o.name)+\' : "\'+(null===(r=null==e?void 0:e.fn)||void 0===r?void 0:r.name)+\'"\');}}));},e.once=function(e,t,i){var n=this,o=function o(r){n.off(e,o,i),t.call(i,r);};this.on(e,o,i);},e.clear=function(){this.events.clear();},e.getContextName=function(e){if(!e)return"";try{var t=e.name;if(t)return t;}catch(e){}var i=Object.getPrototypeOf(e);return(null==i?void 0:i.__markClassName)||"";},e.insertSort=function(e,t,i,n){for(var o=this.getContextName(i),r=0;r<e.length;r++){var a=this.getContextName(e[r].ctx);if(o.localeCompare(a)<0)return void e.splice(r,0,{fn:t,ctx:i,methodName:n});}e.push({fn:t,ctx:i,methodName:n});},e.findCallback=function(e,t,i){for(var n=e.length,o=0;o<n;o++){var r=e[o];if(r.fn===t&&r.ctx===i)return o;}return-1;},e.events=new Map(),e;}()'


def source(extra=''):
    return ('!function(){var v={error:function(){}};var w=' + EMITTER + ';'
            'var c=function(){function i(){}'
            'i.prototype.fire=function(e){w.emit(1,e);};'
            'i.prototype.listen=function(){w.on("x",this.hear,this);w.off("x",this.hear,this);w.offByContext(this);};'
            'i.prototype.hear=function(e){return e;};'
            'return i}();' + extra + '}();')


def convert(tmp_path, text, names=('fire', 'listen')):
    path = tmp_path / 'game.js'
    path.write_text(text, encoding='utf-8')
    data = text.encode()
    methods = [dict(key='View.' + n, start=len(data[:data.index(('i.prototype.' + n + '=').encode()) + len('i.prototype.' + n + '=')]),
                    kind='method', name=n) for n in names]
    proc = subprocess.run([node_executable(), str(native_methods.CONVERTER), str(path)], capture_output=True, check=True,
                          input=json.dumps(dict(methods=methods, fields={m['key']: {} for m in methods})).encode())
    return {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}


def test_calls_on_the_recognized_emitter_go_to_the_framework_bus(tmp_path):
    rows = convert(tmp_path, source())
    fire, listen = rows['View.fire'], rows['View.listen']
    assert fire['ok'] and fire['uses']['events'] is True
    body = native_methods.fill(fire['body'], native_methods.settle_uses(fire['uses'])[0])
    assert 'SourceEvents.Run(SourceEvents.Look(SourceServices.Current.Get_' in body and '"emit"), new object[] { 1.0, e })' in body
    listened = native_methods.fill(listen['body'], native_methods.settle_uses(listen['uses'])[0])
    assert listened.count('SourceEvents.Run(SourceEvents.Look(') == 3 and '"offByContext"' in listened


def test_an_emitter_the_source_reaches_into_keeps_source_calls(tmp_path):
    variants = {
        'events read outside': source('w.events.get(1);'),
        'method replaced': source('w.emit=function(){};'),
        'computed access': source('w["on"]("x",function(){});'),
        'binding reassigned': source('w=null;'),
        'other shape': source().replace('this.findCallback(o,t,i)', 'this.findCallback(o,t,null)'),
    }
    for reason, text in variants.items():
        fire = convert(tmp_path, text)['View.fire']
        assert fire['ok'] and not fire['uses']['events'], reason


RUNTIME = ('define("pkg/events.js",function(require,module,exports){var v={error:function(){}};'
           'exports.make=function(){return ' + EMITTER + ';};'
           r"""
var log=[];
function ctx(name,uuid){return {name:name,node:uuid?{uuid:uuid,name:name}:null};}
var a=ctx("b-ctx","n2"),b=ctx("a-ctx","n1"),c=ctx("",null),d=ctx("c-ctx","n0");
function h(tag){return function(p){log.push(tag+":"+(this&&this.name)+":"+p);};}
var ha=h("A"),hb=h("B"),hc=h("C"),hd=h("D"),bad=function(){throw new Error("bad");};
exports.log=function(){return log;};
exports.before=function(w){
  w.on("x",ha,a);w.on("x",hb,b);w.on("x",ha,a);w.on("x",hc,c);w.on(1,hd,d);w.on("1",hb,a);
  w.on("x",bad,d);w.once("x",hc,b);
};
exports.after=function(w){
  w.emit("x",1);w.emit(1,2);w.emit("1",3);
  w.off("x",ha,b);w.emit("x",4);
  w.off("x",ha,a);w.emit("x",5);
  w.offByContext(d);w.emit(1,6);w.emit("x",7);
  w.on("x",function(p){log.push("E:"+p);w.off("x",hb,b);},a);w.emit("x",8);w.emit("x",9);
  w.off("1");w.emit("1",10);
  w.offByContext(null);w.on("y",undefined,a);w.emit("y",11);
};
exports.direct=function(w){w.on("z",hd,b);};
exports.last=function(w){w.emit("z",12);w.clear();w.emit("x",13);};
});""")


def test_the_bus_answers_as_the_source_emitter_does(tmp_path):
    js = tmp_path / 'events.js'
    js.write_text(RUNTIME, encoding='utf-8')
    draft = prepare(js, host_profile='cocos-2.4-registration')
    report = draft['report']
    host = report['hostProfile']
    factory = host['rootFactories'][0]['targetClass']
    runtime = host['targetClass'].removesuffix('Cocos24Registration')
    adapter = report['namespace'] + '.' + host['valueAdapter']
    components = 'Tests.Components'
    service = dict(start=1, name='w', kind='get', path=[], arity=0)
    owners = [dict(className='View', methods=[dict(name='fire', uses=dict(services=[service], events=True, values=True))])]
    slot = native_methods.slot_field('w', 1)
    module = ('namespace Tests.Modules {\npublic sealed partial class SourceModule_ab12\n{\n'
              f'    internal dynamic {slot} = null;\n'
              '    internal static SourceModule_ab12 Open(object emitter) {\n        var context = new SourceModule_ab12();\n'
              f'        context.{slot} = emitter;\n        return context;\n    }}\n}}\n}}\n')
    writes = {'Assets/Game/Scripts/SourcePackage/Generated/Modules/SourceModule_ab12.cs': module.encode()}
    native_methods.host_services(writes, owners, adapter, components)
    me = native_methods.service_member(service)
    harness = f"""using System; using System.Collections.Generic; using {components}; using {report['namespace']};
    public class Events {{
        static object Log(object m) {{ var list = new List<object>(); object log = {runtime}.InvokeMember(m, "log", new object[0]);
            int n = (int){adapter}.ToNumber({adapter}.Length(log)); for (int i = 0; i < n; i++) list.Add({adapter}.ToStringValue({adapter}.Index(log, i)));
            {runtime}.InvokeMember(log, "splice", new object[] {{ 0.0, (double)n }}); return list; }}
        static void Js(object m, string step, object w) => {runtime}.InvokeMember(m, step, new object[] {{ w }});
        static void Cs(string name, object[] args) => SourceEvents.Run(SourceEvents.Look(SourceServices.Current.{me}(), name), args);
        public static object Run() {{
            {host['targetClass']}.InstallForSource();
            {runtime}.DefineModule("pkg/events.js",{factory}.Create());
            object m={runtime}.RequireModule("pkg/events.js",null);
            object plain={runtime}.InvokeMember(m, "make", new object[0]), bridged={runtime}.InvokeMember(m, "make", new object[0]);
            Tests.Modules.SourceModule_ab12.Open(bridged);
            SourceServices.Current = new Grea.SourceHostServices();
            Js(m, "before", plain); Js(m, "after", plain); Js(m, "direct", plain); Js(m, "last", plain);
            var source = Log(m);
            Js(m, "before", bridged);
            int answered = SourceEvents.Answered;
            // Converted code calls first: the bridge moves the subscriptions in, then source code calls the bridge.
            Cs("emit", new object[] {{ "unused", 0.0 }});
            Log(m);
            Js(m, "after", bridged);
            // A subscription without a callback, then removing the whole event, on an event nothing emits.
            Cs("on", new object[] {{ "q", null, null }});
            Cs("off", new object[] {{ "q", null }});
            Js(m, "direct", bridged);
            Cs("emit", new object[] {{ "z", 12.0 }});
            Cs("clear", new object[0]);
            Cs("emit", new object[] {{ "x", 13.0 }});
            var bridgedLog = Log(m);
            return new object[] {{ source, bridgedLog, SourceEvents.Answered - answered, {adapter}.TypeOf({adapter}.Index(bridged, "emit")) }};
        }}
    }}"""
    files = {**draft['files'], 'Events.cs': harness.encode(), 'SourceEvents.cs': native_methods.EVENTS.replace('@@NAMESPACE@@', components).encode(),
             'Services.cs': native_methods.services_script(components, owners).encode(),
             'Module.cs': writes['Assets/Game/Scripts/SourcePackage/Generated/Modules/SourceModule_ab12.cs'],
             'Host.cs': writes[native_methods.HOST_SERVICES], 'Forwards.cs': native_methods.forwards_script([]).encode(),
             'Debug.cs': b'namespace UnityEngine { public static class Debug { public static void LogWarning(object m) {} } }',
             'EventBus.cs': (GAME / 'EventBus.cs').read_bytes()}
    plain, bridged, answered, kind = compile_check(tmp_path, files, report['namespace'], 'Events.Run()')
    assert plain == bridged, 'the bridged emitter calls its subscribers as the source emitter does'
    assert answered == 6 and kind == 'function'
    # The scenario reaches ordering by node and context name, duplicates, once, failures, removal during an emit,
    # number and string keys, and clear.
    assert 'D:c-ctx:2' in plain and 'B:b-ctx:3' in plain and plain.count('C:a-ctx:1') == 1 and 'E:8' in plain
