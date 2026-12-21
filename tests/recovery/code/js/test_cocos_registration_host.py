"""Compile the public candidate and enter its source-named package factories."""
import hashlib
import json
from pathlib import Path

from grea.recovery.code.js.code_drafts import prepare
from recovery.code.js.test_code_draft_environment import compile_check


PROFILE = 'cocos-2.4-registration'


def test_tween_steps_capture_source_properties_and_share_the_frame_clock(tmp_path):
    source = tmp_path / 'tween.js'
    source.write_text('''define("tween.js",function(require,module,exports){
        var make=cc.tween, writes=[], a={_x:2,get x(){return this._x;},set x(v){this._x=v;writes.push(v);}};
        var b={x:0}, tween=make(a).to(1,{x:10});
        exports.first=function(){var identity=tween.start()===tween; a._x=4;
            return [identity,tween instanceof cc.Tween,new cc.Tween(b) instanceof cc.Tween,writes.length];};
        exports.value=function(){return [a.x,b.x];};
        exports.restart=function(){tween.start();new cc.Tween(b).to(0.5,{x:2}).to(0.5,{x:6}).start();};
        exports.cancel=function(){cc.Tween.stopAllByTarget(a);tween.target(b).to(1,{x:20});return writes.slice();};
        exports.zero=function(){var z=make(b).to(0,{x:9});z.start();return z;};
        exports.overlap=function(){
            var stopped=make(b).to(1,{x:50}).start();
            var last=make().target(b).to(1,{x:13}).start();
            return stopped.stop()===stopped && last!==stopped;
        };
        exports.options=function(){
            var target={x:0,y:4,point:{x:0,y:2}}, seen=-1;
            make(target).to(1,{x:10,y:{value:12,easing:"linear"},point:{x:8,y:10}},{
                easing:"quadIn",
                onUpdate:function(o,t){if(o===target)seen=t;}
            }).by(.5,{x:4},{progress:function(a,b,c,t){return a+(b-a)*t*t;}}).set({y:20}).start();
            return function(){return [target.x,target.y,target.point.x,target.point.y,seen];};
        };
        exports.destroyedTargets=function(){
            var manager=cc.director.getActionManager(), dead={x:0}, paused={x:0}, live={x:0}, calls=0;
            make(dead).to(.25,{x:2}).call(function(){calls++;}).start();
            make(paused).to(.25,{x:4}).start();
            manager.pauseTarget(paused);
            make(live).to(.25,{x:8}).start();
            return [dead,paused,function(){
                return [dead.x,paused.x,live.x,calls,manager.getNumberOfRunningActionsInTarget(paused)];
            }];
        };
    });''')
    draft = prepare(source, host_profile=PROFILE)
    host = draft['report']['hostProfile']
    assert {'cc.tween', 'cc.Tween.prototype.to', 'cc.Tween.stopAllByTarget'} <= set(host['boundPaths'])
    cs = f'''using {host['namespace']};
    using V = {host['namespace']}.{host['valueAdapter']};
    public static class TweenCheck {{
        public static object Run() {{
            var host = {host['targetClass']}.InstallForSource();
            V.DefineModule("tween.js", {host['rootFactories'][0]['targetClass']}.Create());
            object api = V.RequireModule("tween.js", null);
            object Call(string name) => V.InvokeMember(api, name, new object[0]);
            var samples = new System.Collections.Generic.List<object>();
            samples.Add(Call("first"));
            host.AdvanceTweens(.25); samples.Add(Call("value"));
            host.AdvanceTweens(.5); samples.Add(Call("value"));
            Call("restart"); host.AdvanceTweens(.25); host.AdvanceTweens(.75);
            samples.Add(Call("value")); samples.Add(Call("cancel"));
            host.AdvanceTweens(.5); samples.Add(Call("value"));
            Call("zero"); host.AdvanceTweens(.25); samples.Add(Call("value"));
            host.AdvanceTweens(.01); samples.Add(Call("value"));
            samples.Add(Call("overlap")); host.AdvanceTweens(.2); host.AdvanceTweens(.5);
            samples.Add(Call("value"));
            object options = Call("options");
            host.AdvanceTweens(0); host.AdvanceTweens(.5);
            samples.Add(V.CallFunction(options,V.Undefined));
            host.AdvanceTweens(.75);
            samples.Add(V.CallFunction(options,V.Undefined));
            host.AdvanceTweens(.25);
            samples.Add(V.CallFunction(options,V.Undefined));
            object destroyed = Call("destroyedTargets");
            object dead = V.Index(destroyed, 0), paused = V.Index(destroyed, 1);
            host.AdvanceTweens(0, target => object.ReferenceEquals(target, dead) || object.ReferenceEquals(target, paused));
            host.AdvanceTweens(.3);
            samples.Add(V.CallFunction((object)V.Index(destroyed, 2), V.Undefined));
            return samples.ToArray();
        }}
    }}'''
    result = compile_check(tmp_path, {**draft['files'], 'TweenCheck.cs': cs.encode()},
                           host['namespace'], 'TweenCheck.Run()')
    assert result == [[True, True, True, 0], [2, 0], [6, 0], [9, 4],
                      [2, 6, 6, 9], [9, 6], [9, 6], [9, 9], True, [9, 11],
                      [2.5, 8, 2, 4, .5], [11, 12, 8, 10, 1], [14, 20, 8, 10, 1], [0, 0, 8, 0, 0]]


def test_tagged_tweens_and_source_actions_share_target_state(tmp_path):
    source = tmp_path / 'actions.js'
    source.write_text('''define("actions.js", function(require, module) {
        module.exports = function() {
            var manager = cc.director.getActionManager(), target = {}, count = 0, samples = [];
            var timer = cc.tween(target).tag(9).delay(0.25).call(function(t) {
                if (t === target) count++;
            }).start();
            var second = cc.tween(target).tag(9).delay(0.5).call(function() { count += 10; }).start();
            var action = manager.getActionByTag(9, target);
            samples.push(action.getOriginalTarget() === target, action.getTag(), manager.getNumberOfRunningActionsInTarget(target));
            manager.pauseTarget(target);
            manager.update(1);
            samples.push(count);
            manager.resumeTarget(target);
            manager.update(0);
            manager.update(0.3);
            samples.push(count);
            cc.Tween.stopAllByTag(9, target);
            manager.update(1);
            samples.push(count, manager.getActionByTag(9, target) === null);
            var raw = {steps: 0, stops: 0, getTag: function() { return 11; },
                startWithTarget: function(t) { this.target = t; },
                step: function() { this.steps++; }, isDone: function() { return this.steps === 2; },
                stop: function() { this.stops++; }};
            manager.addAction(raw, target, false);
            manager.update(0.1);
            samples.push(manager.getActionByTag(11, target) === raw);
            manager.update(0.1);
            samples.push(raw.steps, raw.stops, raw.target === target, manager.getNumberOfRunningActionsInTarget(target));
            return samples;
        };
    });''')
    draft = prepare(source, host_profile=PROFILE)
    host = draft['report']['hostProfile']
    cs = f'''using {host['namespace']};
    using V = {host['namespace']}.{host['valueAdapter']};
    public static class ActionCheck {{
        public static object Run() {{
            {host['targetClass']}.InstallForSource();
            V.DefineModule("actions.js", {host['rootFactories'][0]['targetClass']}.Create());
            return V.CallFunction((object)V.RequireModule("actions.js", null), V.Undefined);
        }}
    }}'''
    assert compile_check(tmp_path, {**draft['files'], 'ActionCheck.cs': cs.encode()},
                         host['namespace'], 'ActionCheck.Run()') == [True, 9, 2, 0, 1, 1, True, True, 2, 1, True, 0]


def test_misc_math_keeps_source_comparisons_and_unclamped_interpolation(tmp_path):
    source = tmp_path / 'math.js'
    source.write_text('''define("math.js",function(require,module,exports){
        var clamp=cc.misc.clampf, lerp=cc.misc.lerp;
        var value={valueOf:function(){return 5;}}, upper={valueOf:function(){return 5;}};
        module.exports=[
            [clamp.length,lerp.length,cc.propertyIsEnumerable("misc"),cc.misc.propertyIsEnumerable("lerp")],
            [clamp(-1,0,10),clamp(4.5,10,0),clamp(12,10,0),clamp(NaN,0,10),clamp("11","2","9")],
            [clamp(value,0,10)===value,clamp(value,0,upper)===upper,typeof clamp(1)],
            [lerp(10,20,-0.5),lerp(10,20,1.5),lerp(20,10,0.25),lerp("2",6,0.5),Number.isNaN(lerp(1,2))]
        ];
    });''')
    draft = prepare(source, host_profile=PROFILE)
    host = draft['report']['hostProfile']
    assert {'cc.misc.clampf', 'cc.misc.lerp'} <= set(host['boundPaths'])
    cs = f'''using {host['namespace']};
    public static class MathCheck {{
        public static object Run() {{
            {host['targetClass']}.InstallForSource();
            {host['valueAdapter']}.DefineModule("math.js", {host['rootFactories'][0]['targetClass']}.Create());
            return {host['valueAdapter']}.RequireModule("math.js",null);
        }}
    }}'''
    result = compile_check(tmp_path, {**draft['files'], 'MathCheck.cs': cs.encode()},
                           host['namespace'], 'MathCheck.Run()')
    assert result == [[3, 3, True, True], [0, 4.5, 10, 10, '2'], [True, True, 'undefined'],
                      [5, 25, 17.5, '22', True]]


def test_source_storage_methods_preserve_types_across_a_reopen(tmp_path):
    source = tmp_path/'storage.js'
    source.write_text('''define("pkg/storage.js",function(require,module,exports){
        exports.write=function(){cc.sys.localStorage.setItem("../item",false);
            window.localStorage.setItem("nested",{score:7}); GameGlobal.localStorage.setItem("../item",0);};
        exports.read=function(){var s=localStorage; return [s.getItem("missing"),s.length,
            s.key(0),s.getItem("../item"),s.getItem("nested").score,typeof s.key(9),
            s===window.localStorage, s===cc.sys.localStorage, s===GameGlobal.localStorage];};
        exports.remove=function(){window.localStorage.removeItem("../item"); GameGlobal.localStorage.clear();
            return cc.sys.localStorage.length;};
    });''')
    draft = prepare(source, host_profile=PROFILE)
    report = draft['report']
    host = report['hostProfile']
    factory = host['rootFactories'][0]['targetClass']
    runtime = host['targetClass'].removesuffix('Cocos24Registration')
    path = json.dumps(str(tmp_path/'save'))
    acceptance = f'''using {report['namespace']};
    public class SavedStorage {{public static object Run() {{
        var p={host['targetClass']}.InstallForSource();
        p.OpenMiniGameStorage({path}, "");
        {runtime}.DefineModule("pkg/storage.js",{factory}.Create());
        object m={runtime}.RequireModule("pkg/storage.js",null);
        {runtime}.InvokeMember(m,"write",new object[0]);
        p.OpenMiniGameStorage({path}, "");
        object values={runtime}.InvokeMember(m,"read",new object[0]);
        object size={runtime}.InvokeMember(m,"remove",new object[0]);
        return new object[]{{values,size}};
    }} }}'''
    files = {**draft['files'], 'SavedStorage.cs': acceptance.encode()}
    assert compile_check(tmp_path, files, report['namespace'], 'SavedStorage.Run()') == [
        ['', 2, '../item', 0, 7, 'undefined', True, True, True], 0]
    assert not (tmp_path/'item').exists()
SOURCE = '''
define("pkg/value.js", function(require, module, exports) {
    exports.kind = require("../@babel/runtime/helpers/typeof")("source");
});
define("pkg/main.js", function(require, module, exports) {
    var kind = require("./value").kind;
    cc._RF.push(module, "component-id", "Gauge");
    var cls = cc.Class({name:"Gauge", extends:cc.Component, properties:{level:{type:cc.Integer,default:2}},
        statics:{add:function(a,b){return a+b;}}});
    cc._decorator.menu("UI/Gauge")(cls);
    cc._RF.pop();
    cc.Assembler.register(cls, cls.add);
    cls.needTexture = function(){return new cc.RenderTexture();};
    cls.boot = [kind, typeof wx, CC_DEV, cc.sys.isBrowser, !!cc.sys.Platform, typeof sp, "x".constructor === String];
    var total = 0;
    cc.game.once(cc.game.EVENT_GAME_INITED, function(value) { total += value; });
    cls.total = function(){return total;};
    cc.log("registered", kind);
    cls.update = function() {
        var other = {value:20};
        var original = {get value(){ref=other; return "2";},set value(v){this.saved=v;}};
        var ref=original; var old=ref.value++;
        return [old, original.saved, other.value];
    };
});
'''


def test_registered_class_is_the_cached_module_export_and_receives_only_delivered_events(tmp_path):
    source = tmp_path / 'source.js'
    source.write_text(SOURCE)
    plain = prepare(source)
    assert 'hostProfile' not in plain['report']
    result = prepare(source, host_profile=PROFILE)
    report, files = result['report'], result['files']
    host = report['hostProfile']
    runtime = Path(report['expressionAdapters'][0]['path']).stem
    roots = {r['packageId']: r['targetClass'] for r in host['rootFactories']}
    assert set(roots) == {'pkg/value.js', 'pkg/main.js'}
    assert hashlib.sha256(files[host['path']]).hexdigest() == host['sha256']
    assert result['owners'][host['path']] == result['owners'][report['expressionAdapters'][0]['path']]
    assert 'cc.game.once' in host['boundPaths'] and 'cc.Node' not in host['boundPaths']
    check = '''
using V = NS.RUNTIME;
using NS;
public static class Acceptance {
    static void Check(bool ok,string label) { if (!ok) throw new System.Exception(label); }
    public static object Run() {
        var p = PROFILE_CLASS.InstallForSource(development:false, isBrowser:false);
        Check(object.ReferenceEquals(p, PROFILE_CLASS.InstallForSource()), "duplicate installation");
        V.DefineModule("pkg/value.js", DEP.Create());
        V.DefineModule("pkg/main.js", MAIN.Create());
        string log = null; V.LogSink = (level, message) => log = level + ":" + message;
        object cls = V.RequireModule("pkg/main", null);
        p.Finish(); p.Finish();
        var s = p.Scripts[0];
        Check(p.Pushes==1 && p.Pops==1 && p.Scripts.Count==1 && object.ReferenceEquals(cls,s.Class), "frame/export");
        Check(s.Uuid=="component-id" && s.Module=="pkg/main.js" && s.Base=="Component" &&
              s.Properties.Count==1 && s.Properties[0].Type=="Integer" && s.Attributes["menu"]=="UI/Gauge", "identity");
        Check(object.ReferenceEquals(cls,V.RequireModule("./main.js","pkg/next.js")) && p.Pushes==1, "reload");
        Check(log=="log:registered string", "source logging");
        Check(object.ReferenceEquals((object)V.Index(cls,"add"),(object)V.Index(cls,"__assembler__")),"assembler identity");
        object texture = V.InvokeMember(cls,"needTexture",new object[0]);
        Check((int)V.InvokeMember(texture,"_getHash",new object[0])==111622000,"atlas default sampler hash");
        try {V.InvokeMember(texture,"initWithSize",new object[]{4,4}); throw new System.Exception("fabricated framebuffer");}
        catch (RUNTIMEThrow e) {Check(V.HostPathOf(e.Value)=="cc.RenderTexture.prototype.initWithSize","unbound renderer");}
        object js = V.Index(V.GlobalValue("cc"),"js");
        V.InvokeMember(js,"setClassName",new object[]{"NamedGauge",cls});
        Check(s.ClassName=="NamedGauge" && object.ReferenceEquals(cls,V.InvokeMember(js,"_getClassById",new object[]{"component-id"})) &&
              object.ReferenceEquals(cls,V.InvokeMember(js,"getClassByName",new object[]{"NamedGauge"})), "rename retains ID");
        object frames = V.Index(V.GlobalValue("cc"),"_RF");
        var explicitExport = V.NewModuleObject("nested");
        V.InvokeMember(frames,"push",new object[]{explicitExport,"Nested"});
        object frame = V.InvokeMember(frames,"peek",new object[0]);
        Check(object.ReferenceEquals(frame,V.InvokeMember(frames,"peek",new object[0])) && (string)V.Index(frame,"uuid")=="", "two-argument frame");
        explicitExport.WriteKey("exports",3);
        V.InvokeMember(frames,"pop",new object[0]);
        Check((int)explicitExport.ReadKey("exports")==3 && V.IsUndefined(V.InvokeMember(frames,"peek",new object[0])), "explicit exports");
        object game = V.Index(V.GlobalValue("cc"),"game");
        Check((int)V.InvokeMember(cls,"total",new object[0])==0, "premature event");
        V.InvokeMember(game,"emit",new object[]{"game_inited",3});
        V.InvokeMember(game,"emit",new object[]{"game_inited",10});
        Check((int)V.InvokeMember(cls,"total",new object[0])==3, "once");
        object missing = V.NewModuleObject("rewrite");
        V.DeclareHostPath("provided.value");
        try { V.Index(V.GlobalValue("provided"),"value"); throw new System.Exception("fabricated value"); }
        catch (RUNTIMEThrow e) { Check(V.HostPathOf(e.Value)=="provided.value","unbound path"); }
        ((RUNTIMEObject)V.GlobalValue("provided")).WriteKey("value",9);
        Check((int)V.Index(V.GlobalValue("provided"),"value")==9, "source assignment");
        int attempts=0;
        V.DefineModule("retry",V.HostFunction(3,(self,a)=>{
            if (++attempts==1) throw new System.Exception("first load");
            Check(object.ReferenceEquals(V.RequireModule("retry",null),a[2]),"in-progress exports");
            ((RUNTIMEObject)a[1]).WriteKey("exports",missing);return V.Undefined;
        }));
        try {V.RequireModule("retry",null);} catch (System.Exception e) {Check(e.Message=="first load","first error");}
        Check(object.ReferenceEquals(V.RequireModule("retry",null),missing) && attempts==2,"retry");
        return new object[]{V.Index(cls,"boot"),V.InvokeMember(cls,"add",new object[]{2,3}),V.InvokeMember(cls,"update",new object[0])};
    }
}
'''
    for token, value in [('PROFILE_CLASS', host['targetClass']), ('RUNTIME', runtime),
                         ('DEP', roots['pkg/value.js']), ('MAIN', roots['pkg/main.js']), ('NS', report['namespace'])]:
        check = check.replace(token, value)
    files = {**files, 'Acceptance.cs': check.encode()}
    assert compile_check(tmp_path, files, report['namespace'], 'Acceptance.Run()') == [
        ['string', 'undefined', False, False, False, 'undefined', True], 5, [2, 3, 20]]


def test_unallocated_render_texture_hash_tracks_its_own_sampler_state(tmp_path):
    path = tmp_path / 'source.js'
    path.write_text('''
define("textures.js", function(require, module, exports) {
    var t = new cc.RenderTexture(), other = new cc.RenderTexture();
    var state = [t instanceof cc.RenderTexture, t instanceof cc.Texture2D, t.getId() !== other.getId(),
                 t.width, t.height, t.loaded, t._texture, t._framebuffer, t._hash, t._hashDirty];
    var initial = t._getHash();
    t._wrapS = 10497;
    var cached = t._getHash();
    var options = {width: 32, height: 24, minFilter: cc.RenderTexture.Filter.NEAREST,
                   magFilter: cc.Texture2D.Filter.LINEAR, format: 1026, wrapS: cc.Texture2D.WrapMode.REPEAT,
                   wrapT: cc.Texture2D.WrapMode.MIRRORED_REPEAT, genMipmaps: true, premultiplyAlpha: true, flipY: true};
    t.update(options);
    var dirty = t._hashDirty, changed = t._getHash();
    var settled = t._hashDirty, direct = cc.RenderTexture.prototype._getHash === cc.Texture2D.prototype._getHash;
    var packable = t.packable, mipmaps = t.genMipmaps;
    t.packable = false; t.genMipmaps = false;
    var uploadError;
    try { t.update({width: 900, image: {}}); } catch (e) { uploadError = e.hostPath; }
    module.exports = [state, initial, cached, dirty, changed, settled, other._getHash(),
                      options.minFilter, options.magFilter, t.width, t.height, t.loaded, direct,
                      packable, mipmaps, t.packable, t.genMipmaps, t._getHash(), uploadError];
});''')
    draft = prepare(path, host_profile=PROFILE)
    report = draft['report']
    host = report['hostProfile']
    assert 'cc.Texture2D.prototype._getHash' in host['boundPaths']
    assert 'cc.RenderTexture.prototype.initWithSize' not in host['boundPaths']
    factory = host['rootFactories'][0]['targetClass']
    runtime = Path(report['expressionAdapters'][0]['path']).stem
    run = f'''public static class SamplerCheck {{
        public static object Run() {{
            {host['targetClass']}.InstallForSource();
            {runtime}.DefineModule("textures.js", {factory}.Create());
            return {runtime}.RequireModule("textures.js", null);
        }}
    }}'''
    files = {**draft['files'], 'SamplerCheck.cs': ('using ' + report['namespace'] + ';\n' + run).encode()}
    assert compile_check(tmp_path, files, report['namespace'], 'SamplerCheck.Run()') == [
        [True, True, True, 0, 0, False, None, None, 0, True], 111622000, 111622000, True,
        21102613111, False, 111622000, 0, 1, 32, 24, False, True, True, True,
        False, False, 21102613011, 'cc.Texture2D.prototype._upload']


def test_package_factory_evidence_excludes_shadowed_nested_or_dynamic_define(tmp_path):
    path = tmp_path / 'source.js'
    path.write_text('function local(define){define("inner.js",function(){});}\n'
                    'define(getName(),function(){});\n' +
                    '\n'.join(f'define("{i}.js",function(require,module,exports){{exports.i={i};}});' for i in range(17)))
    result = prepare(path, host_profile=PROFILE)
    roots = result['report']['hostProfile']['rootFactories']
    assert [r['packageId'] for r in roots] == [f'{i}.js' for i in range(17)]
    assert len({r['sourceId'] for r in roots}) == 17


def test_package_entry_requires_a_single_unshadowed_terminal_call(tmp_path):
    path = tmp_path/'entry.js'
    root = 'define("pkg.js",function(require,module,exports){module.exports={};});'
    for suffix in ('', 'function require(x){};require("pkg.js");', 'require("other");require("pkg.js");',
                   'if(ready)require("pkg.js");', 'require("pkg.js");after();'):
        path.write_text(root + suffix)
        assert prepare(path, host_profile=PROFILE)['report']['hostProfile']['entry'] is None


def test_director_dispatches_the_incoming_scene_before_installing_it(tmp_path):
    source = tmp_path/'director.js'
    source.write_text('''define("director.js",function(require,module,exports){
        var event=cc.Director.EVENT_BEFORE_SCENE_LAUNCH, seen=[], target={};
        cc.game.on(event,function(){seen.push("game");});
        cc.director.once(event,function(s){seen.push([s.name,s.uuid,s instanceof cc.Scene,
            cc.director.getScene()===null,this===target]);},target);
        cc.director.on(event,function(s){seen.push(s._name);},target);
        cc.game.on("named",function(){seen.push("named");});cc.game.on("kept",function(){seen.push("kept");});
        cc.game.targetOff("named");cc.game.targetOff();cc.game.emit("named");cc.game.emit("kept");
        exports.read=function(){return [event,seen,cc.director.getScene().uuid,cc.director instanceof cc.Director];};
        exports.clear=function(){cc.director.targetOff(target);};
    });require("director.js");''')
    draft = prepare(source, host_profile=PROFILE)
    h = draft['report']['hostProfile']
    cs = f'''using {h['namespace']};
    public static class DirectorCheck {{
        public static object Run() {{
            var host={h['targetClass']}.InstallForSource();
            {h['valueAdapter']}.DefineModule("director.js",(object){h['rootFactories'][0]['targetClass']}.Create());
            object module={h['valueAdapter']}.RequireModule("director.js",null);
            int first=host.BeforeSceneLaunch("Home","one"), second=host.BeforeSceneLaunch("Town","two");
            {h['valueAdapter']}.InvokeMember(module,"clear",new object[0]);
            int third=host.BeforeSceneLaunch("Last","three");
            return new object[]{{first,second,third,{h['valueAdapter']}.InvokeMember(module,"read",new object[0])}};
        }}
    }}'''
    assert compile_check(tmp_path, {**draft['files'], 'DirectorCheck.cs': cs.encode()}, h['namespace'],
                         'DirectorCheck.Run()') == [2, 1, 0, ['director_before_scene_launch',
                             ['kept', ['Home','one',True,True,True], 'Home', 'Town'], 'three', True]]


def test_canvas_constructor_identity_and_independent_rgba_bitmaps(tmp_path):
    source = tmp_path/'canvas.js'
    source.write_text('''define("canvas.js",function(require,module,exports){
        var screen=GameGlobal.screencanvas, a=document.createElement("canvas"), b=document.createElement("canvas");
        var tag={getContext:1};Object.setPrototypeOf(tag,HTMLCanvasElement.prototype);
        var brand=false;try { HTMLCanvasElement.prototype.getContext.call(tag,"2d"); } catch(e){brand=e.name==="TypeError";}
        var result=[screen===window.canvas,screen.constructor===HTMLCanvasElement,screen.width,screen.height,
            a!==screen,a!==b,a instanceof HTMLCanvasElement,tag instanceof HTMLCanvasElement,({}) instanceof HTMLCanvasElement,
            tag.getContext,brand,a.width,a.height];
        a.width=3;a.height=2;var ctx=a.getContext("2d"), data=ctx.createImageData(2,1);
        data.data.set([10,20,30,255,80,90,100,128]);ctx.putImageData(data,0,0);
        ctx.putImageData(data,1,1,1,0,1,1);
        var pixels=ctx.getImageData(2,1,-3,1),last=ctx.getImageData(2,1,1,1);
        result.push(ctx===a.getContext("2d"),ctx.canvas===a,a.getContext("webgl")===null,
            pixels.data instanceof Uint8ClampedArray,Array.from(ctx.getImageData(0,0,2,1).data),
            Array.from(pixels.data),Array.from(last.data),b.getContext("2d").getImageData(0,0,1,1).data[3]);
        ctx.clearRect(0,0,1,1);result.push(ctx.getImageData(0,0,2,1).data[3]);
        a.width=3;result.push(ctx===a.getContext("2d"),ctx.getImageData(1,0,1,1).data[3]);
        module.exports=result;
    });require("canvas.js");''')
    draft = prepare(source, host_profile=PROFILE)
    h = draft['report']['hostProfile']
    cs = f'''using {h['namespace']};
    public static class CanvasCheck {{ public static object Run() {{
        var host={h['targetClass']}.InstallForSource(); host.OpenMiniGameCanvas(750,1334);
        {h['valueAdapter']}.DefineModule("canvas.js",(object){h['rootFactories'][0]['targetClass']}.Create());
        return {h['valueAdapter']}.RequireModule("canvas.js",null);
    }} }}'''
    result = compile_check(tmp_path, {**draft['files'], 'CanvasCheck.cs': cs.encode()}, h['namespace'], 'CanvasCheck.Run()')
    assert result == [True,True,750,1334,True,True,True,True,False,1,True,300,150,True,True,True,True,
                      [10,20,30,255,80,90,100,128],[0]*12,[80,90,100,128],0,0,True,0]


def test_player_component_instances_use_registered_constructor_and_real_scene(tmp_path):
    source = tmp_path/'components.js'
    source.write_text('''define("components.js",function(require,module,exports){
        cc._RF.push({exports:{}},"source-id","Example");
        var Example=cc.Class({name:"Example",extends:cc.Component,
            ctor:function(){this.count=4;},onLoad:function(){return ++this.count;}});
        cc._RF.pop();
        exports.read=function(obj){return [obj instanceof Example,obj instanceof cc.Component,
            obj.node,obj._enabled,obj.__eventTargets.length,obj.onLoad()];};
    });require("components.js");''')
    draft = prepare(source, host_profile=PROFILE)
    h = draft['report']['hostProfile']
    r = h['valueAdapter']
    cs = f'''using {h['namespace']};
    public static class ComponentCheck {{
        public static object Run() {{
            var host={h['targetClass']}.InstallForSource(enableComponentInstances:true);
            {r}.DefineModule("components.js",(object){h['rootFactories'][0]['targetClass']}.Create());
            object module={r}.RequireModule("components.js",null);
            host.Finish();
            var script=host.ComponentScript("source-id");
            object a={r}.Construct(script.Class,new object[0]), b={r}.Construct(script.Class,new object[0]);
            var scene=new {r}Object();
            host.BeforeSceneLaunch("Level","scene-id",scene);
            object director={r}.Index((object){r}.GlobalValue("cc"),"director");
            return new object[]{{script.ClassName,{r}.InvokeMember(module,"read",new[]{{a}}),
                {r}.InvokeMember(module,"read",new[]{{b}}),
                !Equals((object){r}.Index(a,"_id"),(object){r}.Index(b,"_id")),
                ReferenceEquals(scene,(object){r}.InvokeMember(director,"getScene",new object[0]))}};
        }}
    }}'''
    assert compile_check(tmp_path, {**draft['files'], 'ComponentCheck.cs': cs.encode()}, h['namespace'],
                         'ComponentCheck.Run()') == ['Example', [True, True, None, True, 0, 5],
                                                     [True, True, None, True, 0, 5], True, True]


def test_partial_class_can_gain_constructor_without_replacing_source_aliases(tmp_path):
    source = tmp_path / 'classes.js'
    source.write_text('''define("classes.js",function(r,m){
        var C=cc.Example, proto=C.prototype;
        m.exports=function(){var a=new C(7),b=new C(3);
            return [C===cc.Example,proto===C.prototype,a instanceof C,a.x,b.x,C.FLAG,a.read()];};
    });''')
    draft = prepare(source, host_profile=PROFILE)
    host = draft['report']['hostProfile']
    cs = f'''using {host['namespace']};using V={host['namespace']}.{host['valueAdapter']};
    public static class ClassCheck {{public static object Run(){{
        {host['targetClass']}.InstallForSource();
        V.DeclareHostPath("cc.Example");
        V.BindHostPath("cc.Example.FLAG", 9);
        V.BindHostPath("cc.Example.prototype.read",V.HostFunction(0,(r,a)=>V.Index(r,"x")));
        V.DefineModule("classes.js",{host['rootFactories'][0]['targetClass']}.Create());
        object run=V.RequireModule("classes.js",null);
        V.BindDeclaredConstructor("cc.Example",(r,a)=>{{V.WriteProperty(r,"x",a[0]);return V.Undefined;}});
        return V.CallFunction(run,V.Undefined);
    }} }}'''
    assert compile_check(tmp_path, {**draft['files'], 'ClassCheck.cs': cs.encode()},
                         host['namespace'], 'ClassCheck.Run()') == [True, True, True, 7, 3, 9, 7]
