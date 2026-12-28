"""Cocos Creator 2.4 script-registration host profile for generated JavaScript drafts.

What a compiled Creator 2.4 script package needs while its module body runs:
script frames (``cc._RF``), class decorators (``cc._decorator``), ``cc.Class``,
``cc.Enum``, a few ``cc.js`` class-table helpers and the math value types used
as constants (``cc.Vec2``, ``cc.Vec3``, ``cc.Color``, ``cc.Size``, ``cc.Mat4``).
Engine classes such as ``cc.Node`` or ``cc.Component`` stay declared: they can
be named, extended and decorated, but constructing one raises HostNotBound.

The profile records every registered script: frame identity (the compressed
script id that serialized scenes and prefabs use as a component type), class
name, base class, decorated properties and class attributes. It implements
registration and pre-allocation render-texture state, without a graphics device.
"""

import json
from . import code_host_canvas, code_host_storage, code_host_tween, code_host_tween24


PROFILE_NAME = 'cocos-2.4-registration'
# Numeric platform and OS constants from the Creator 2.4 cc.sys contract.
SYS_CONSTANTS = {
    'UNKNOWN': -1, 'WIN32': 0, 'LINUX': 1, 'MACOS': 2, 'ANDROID': 3, 'IPHONE': 4,
    'IPAD': 5, 'BLACKBERRY': 6, 'NACL': 7, 'EMSCRIPTEN': 8, 'TIZEN': 9,
    'WINRT': 10, 'WP8': 11, 'OPENHARMONY': 12, 'MOBILE_BROWSER': 100, 'DESKTOP_BROWSER': 101,
    'EDITOR_PAGE': 102, 'EDITOR_CORE': 103, 'WECHAT_GAME': 104, 'QQ_PLAY': 105,
    'FB_PLAYABLE_ADS': 106, 'BAIDU_GAME': 107, 'VIVO_GAME': 108, 'OPPO_GAME': 109,
    'HUAWEI_GAME': 110, 'XIAOMI_GAME': 111, 'JKW_GAME': 112, 'ALIPAY_GAME': 113,
    'WECHAT_GAME_SUB': 114, 'BAIDU_GAME_SUB': 115, 'QTT_GAME': 116, 'BYTEDANCE_GAME': 117,
    'BYTEDANCE_GAME_SUB': 118, 'LINKSURE': 119, 'TAOBAO': 120, 'TAOBAO_MINIGAME': 121,
    'OS_IOS': 'iOS', 'OS_ANDROID': 'Android', 'OS_WINDOWS': 'Windows', 'OS_MARMALADE': 'Marmalade',
    'OS_LINUX': 'Linux', 'OS_BADA': 'Bada', 'OS_BLACKBERRY': 'Blackberry', 'OS_OSX': 'OS X',
    'OS_WP8': 'WP8', 'OS_WINRT': 'WINRT', 'OS_OPENHARMONY': 'OpenHarmony', 'OS_UNKNOWN': 'Unknown',
}
BOUND_PATHS = (
    'cc._RF', 'cc._RF.push', 'cc._RF.pop', 'cc._RF.peek', 'cc._decorator', 'cc._decorator.ccclass',
    'cc._decorator.property', 'cc._decorator.menu', 'cc._decorator.requireComponent', 'cc._decorator.executeInEditMode',
    'cc._decorator.executionOrder', 'cc._decorator.disallowMultiple', 'cc._decorator.playOnFocus',
    'cc._decorator.inspector', 'cc._decorator.help', 'cc._decorator.mixins', 'cc.Class', 'cc.Enum', 'cc.js',
    'cc.js.getClassName', 'cc.js.setClassName', 'cc.js.getClassByName', 'cc.js._getClassById', 'cc.js._getClassId', 'cc.js.getSuper',
    'cc.js.isChildClassOf', 'cc.js.mixin', 'cc.Vec2', 'cc.Vec3', 'cc.Color', 'cc.Size', 'cc.Mat4', 'cc.v2', 'cc.v3',
    'cc.Quat', 'cc.Rect', 'cc.quat', 'cc.rect', 'cc.mat4', 'cc.color', 'cc.size', 'cc.Color.WHITE', 'cc.Color.BLACK', 'cc.Color.TRANSPARENT', 'cc.Color.RED', 'cc.Color.GREEN',
    'cc.Color.BLUE', 'cc.Color.YELLOW', 'cc.Vec2.ZERO', 'cc.Vec2.ONE', 'cc.Vec3.ZERO', 'cc.Vec3.ONE',
    'cc.Integer', 'cc.Float', 'cc.Boolean', 'cc.String', 'cc.log', 'cc.warn', 'cc.error', 'cc.Assembler.register',
    'cc.misc', 'cc.misc.clampf', 'cc.misc.lerp',
    'cc.game.on', 'cc.game.once', 'cc.game.off', 'cc.game.emit', 'cc.game.hasEventListener', 'cc.game.targetOff',
    'cc.game.EVENT_SHOW', 'cc.game.EVENT_HIDE', 'cc.game.EVENT_RESTART', 'cc.game.EVENT_GAME_INITED',
    'cc.game.EVENT_ENGINE_INITED', 'cc.game.EVENT_RENDERER_INITED',
    'cc.Director.EVENT_BEFORE_SCENE_LAUNCH', 'cc.director.on', 'cc.director.once', 'cc.director.off',
    'cc.director.targetOff', 'cc.director.emit', 'cc.director.hasEventListener', 'cc.director.getScene',
    'cc.RenderTexture', 'cc.Texture2D.prototype._getHash', 'cc.Texture2D.prototype.getId',
    'cc.Texture2D.prototype.update', 'cc.Texture2D.prototype.genMipmaps', 'cc.Texture2D.prototype.packable',
    'cc.Texture2D.Filter.LINEAR', 'cc.Texture2D.Filter.NEAREST',
    'cc.Texture2D.WrapMode.REPEAT', 'cc.Texture2D.WrapMode.CLAMP_TO_EDGE', 'cc.Texture2D.WrapMode.MIRRORED_REPEAT',
) + tuple('cc.sys.' + name for name in SYS_CONSTANTS) + code_host_tween.PATHS + code_host_tween24.PATHS


def source(namespace, runtime, surface):
    """Emit only observed engine declarations. Platform and application globals belong to the caller."""
    groups = {'cc': [], 'spine': []}
    for root in surface['globals']:
        if root['name'] not in ('cc', 'sp', 'spine'):
            continue
        for member in root['members']:
            name = member['path']
            # Cross-version packages probe 3.x's cc.sys.Platform and alternate platform enum names.
            # Creating a 2.4 value here would change the source's feature-detection branch.
            if name.split('.')[:3] in (['cc', 'sys', 'Platform'], ['cc', 'sys', 'BYTEDANCE_MINI_GAME']):
                continue
            path = json.dumps(name, ensure_ascii=True)
            callable_only = 'true' if set(member['kinds']) == {'call'} else 'false'
            groups['cc' if root['name'] == 'cc' else 'spine'].append((path, callable_only))
    methods, calls = [], []
    for group, members in groups.items():
        members.sort()
        for start in range(0, len(members), 128):
            name = f'Declare_{group}_{start}'
            lines = [f'        {runtime}.DeclareHostPath({path}, {callable_only});' for path, callable_only in members[start:start + 128]]
            methods.append(f'    private static void {name}() {{\n' + '\n'.join(lines) + '\n    }')
            calls.append('        ' + ('if (includeSpine) ' if group == 'spine' else '') + name + '();')
    body = TEMPLATE.replace('CANVAS_METHODS', code_host_canvas.TEMPLATE).replace('STORAGE_METHODS', code_host_storage.TEMPLATE)
    body = body.replace('TWEEN_METHODS', code_host_tween.TEMPLATE).replace('PROFILE_NAME', PROFILE_NAME).replace('CLASSNAME', runtime)
    body = body.replace('CANVAS_PATHS', ', '.join(map(json.dumps, code_host_canvas.PATHS)))
    body = body.replace('STORAGE_PATHS', ', '.join(map(json.dumps, code_host_storage.PATHS)))
    body = body.replace('SYS_CONSTANTS', '\n'.join(
        f'        sys.DefineHidden({json.dumps(k)}, {json.dumps(v)});' for k, v in SYS_CONSTANTS.items()))
    curves24 = code_host_tween24.PATHS
    body = body.replace('BOUND_PATHS', ', '.join(json.dumps(p) for p in BOUND_PATHS if p not in curves24))
    body = body.replace('TWEEN24_PATHS', ', '.join(map(json.dumps, curves24)))
    body = body.replace('SOURCE_DECLARATIONS', '\n'.join(methods)).replace('DECLARE_SOURCE_PATHS', '\n'.join(calls))
    return ('namespace ' + namespace + ' {\n' + body + '\n}\n').encode('utf-8')


TEMPLATE = r'''
// Reference identity for source values used as dictionary keys (available on every Unity profile).
internal sealed class CLASSNAMEIdentity : System.Collections.Generic.IEqualityComparer<object> {
    internal static readonly CLASSNAMEIdentity Instance = new CLASSNAMEIdentity();
    public new bool Equals(object left, object right) { return object.ReferenceEquals(left, right); }
    public int GetHashCode(object value) { return System.Runtime.CompilerServices.RuntimeHelpers.GetHashCode(value); }
}
// Cocos Creator 2.4 script registration and pre-allocation texture state.
public sealed class CLASSNAMECocos24Registration : ICLASSNAMEHostProfile {
    public sealed class Property { public string Name; public string Type; public bool Array; public System.Collections.Generic.List<string> Options = new System.Collections.Generic.List<string>(); }
    public sealed class Script {
        public string Uuid, ScriptName, ClassName, Base, Module;
        public object Class;
        public readonly System.Collections.Generic.List<Property> Properties = new System.Collections.Generic.List<Property>();
        public readonly System.Collections.Generic.SortedDictionary<string, string> Attributes = new System.Collections.Generic.SortedDictionary<string, string>(System.StringComparer.Ordinal);
    }
    private sealed class Frame { internal object Module; internal string Uuid, Name; internal CLASSNAMEObject Info; internal bool HasComponent; }
    public string Name { get { return "PROFILE_NAME"; } }
    public System.Collections.Generic.IEnumerable<string> BoundPaths { get {
        foreach (var path in new[] { BOUND_PATHS }) yield return path;
        if (!modernTweenOptions) foreach (var path in new[] { TWEEN24_PATHS }) yield return path;
        if (ScreenCanvas != null) foreach (var path in new[] { CANVAS_PATHS }) yield return path;
        if (localStorageBound) foreach (var path in new[] { STORAGE_PATHS }) yield return path;
    } }
STORAGE_METHODS
CANVAS_METHODS
TWEEN_METHODS
    // Build flags come from the source bootstrap or the caller's target configuration.
    public static CLASSNAMECocos24Registration InstallForSource(bool? development = null, bool? debug = null, bool? isBrowser = null, bool includeSpine = false, System.Action installNative = null, bool enableComponentInstances = false) {
        var profile = (CLASSNAMECocos24Registration)CLASSNAME.InstallHostProfile(new CLASSNAMECocos24Registration { componentInstances = enableComponentInstances });
        if (development.HasValue) CLASSNAME.DefineGlobal("CC_DEV", development.Value);
        if (debug.HasValue) CLASSNAME.DefineGlobal("CC_DEBUG", debug.Value);
        if (isBrowser.HasValue) CLASSNAME.BindHostPath("cc.sys.isBrowser", isBrowser.Value);
        if (installNative != null) installNative();
DECLARE_SOURCE_PATHS
        return profile;
    }
SOURCE_DECLARATIONS
    public readonly System.Collections.Generic.List<Script> Scripts = new System.Collections.Generic.List<Script>();
    public int Pushes { get; private set; }
    public int Pops { get; private set; }
    static CLASSNAMECocos24Registration currentRegistration;
    private CLASSNAMEFunction framePush, framePop;
    public int NativeFrameBegins { get; private set; }
    public int NativeFrameEnds { get; private set; }
    public readonly struct FrameDispatch {
        readonly CLASSNAMECocos24Registration owner;
        readonly object receiver, method;
        internal FrameDispatch(object receiver, string key) {
            this.receiver = receiver;
            method = CLASSNAME.ReadProperty(receiver, key);
            owner = currentRegistration;
        }
        public object Begin(object module, string uuid, string scriptName) {
            if (owner != null && object.ReferenceEquals(method, owner.framePush)) {
                owner.NativeFrameBegins++;
                return owner.BeginFrame(module, uuid, scriptName);
            }
            return CLASSNAME.CallFunction(method, receiver, module, uuid, scriptName);
        }
        public object End() {
            if (owner != null && object.ReferenceEquals(method, owner.framePop)) {
                owner.NativeFrameEnds++;
                return owner.EndFrame();
            }
            return CLASSNAME.CallFunction(method, receiver);
        }
    }
    public static FrameDispatch ResolveFramePush(object receiver) => new FrameDispatch(receiver, "push");
    public static FrameDispatch ResolveFramePop(object receiver) => new FrameDispatch(receiver, "pop");
    object BeginFrame(object module, object uuid, object name) {
        var info = new CLASSNAMEObject();
        info.Add("uuid", uuid); info.Add("script", name); info.Add("module", module);
        info.Add("exports", CLASSNAME.ReadProperty(module, "exports")); info.Add("beh", null);
        frames.Add(new Frame { Module = module, Uuid = uuid as string, Name = name as string, Info = info });
        Pushes++;
        return CLASSNAME.Undefined;
    }
    object EndFrame() {
        if (frames.Count == 0) throw CLASSNAME.ThrowError("Error", "cc._RF.pop without a matching push");
        var frame = frames[frames.Count - 1]; frames.RemoveAt(frames.Count - 1); Pops++;
        object exports = CLASSNAME.ReadProperty(frame.Module, "exports");
        if (CLASSNAME.StrictEqual(exports, frame.Info.ReadKey("exports")) && CLASSNAME.EnumerableKeys(exports).Count == 0)
            CLASSNAME.WriteProperty(frame.Module, "exports", frame.Info.ReadKey("cls"));
        return CLASSNAME.Undefined;
    }
    private readonly System.Collections.Generic.List<Frame> frames = new System.Collections.Generic.List<Frame>();
    private readonly System.Collections.Generic.Dictionary<object, Script> byClass = new System.Collections.Generic.Dictionary<object, Script>(CLASSNAMEIdentity.Instance);
    private readonly System.Collections.Generic.Dictionary<object, System.Collections.Generic.List<Property>> pendingProperties = new System.Collections.Generic.Dictionary<object, System.Collections.Generic.List<Property>>(CLASSNAMEIdentity.Instance);
    private readonly System.Collections.Generic.Dictionary<object, System.Collections.Generic.SortedDictionary<string, string>> pendingAttributes = new System.Collections.Generic.Dictionary<object, System.Collections.Generic.SortedDictionary<string, string>>(CLASSNAMEIdentity.Instance);
    private readonly System.Collections.Generic.Dictionary<string, object> classesByName = new System.Collections.Generic.Dictionary<string, object>(System.StringComparer.Ordinal);
    private readonly System.Collections.Generic.Dictionary<string, object> classesById = new System.Collections.Generic.Dictionary<string, object>(System.StringComparer.Ordinal);
    private CLASSNAMEFunction component;
    private bool componentInstances;
    private int componentSerial;
    public Script ComponentScript(string id) {
        object cls; Script script;
        return id != null && classesById.TryGetValue(id, out cls) && byClass.TryGetValue(cls, out script) ? script : null;
    }

    private static object Arg(object[] args, int index) { return args.Length > index ? args[index] : (object)CLASSNAME.Undefined; }
    private static CLASSNAMEFunction Fn(int arity, System.Func<object, object[], object> body) { return CLASSNAME.HostFunction(arity, body); }
    private static CLASSNAMEObject Namespace(CLASSNAMEObject owner, string name, bool enumerable = false) {
        var own = owner.Own(name);
        if (own != null && !own.Accessor && own.Value is CLASSNAMEObject) return (CLASSNAMEObject)own.Value;
        var created = new CLASSNAMEObject(); owner.DefineData(name, created, true, enumerable, true); return created;
    }
    private static string TypeName(object type) {
        var list = type as System.Collections.IList;
        if (list != null) return list.Count == 1 ? TypeName(list[0]) : "array";
        var fn = type as CLASSNAMEFunction;
        if (fn != null) {
            object marker = CLASSNAME.ReadProperty(fn, "__cocosPrimitive");
            if (marker is string) return (string)marker;
            object name = CLASSNAME.ReadProperty(fn, "name");
            return name is string && ((string)name).Length > 0 ? (string)name : "function";
        }
        if (CLASSNAME.IsUndefined(type)) return null;
        return CLASSNAME.TypeOf(type);
    }
    public string ClassNameOf(object cls) {
        Script script; if (cls != null && byClass.TryGetValue(cls, out script)) return script.ClassName;
        var fn = cls as CLASSNAMEFunction; if (fn == null) return null;
        object prototype = fn.ReadProperty("prototype");
        if (prototype is CLASSNAMEObject) {
            var stored = ((CLASSNAMEObject)prototype).Own("__classname__");
            if (stored != null && stored.Value is string) return (string)stored.Value;
        }
        object name = CLASSNAME.ReadProperty(fn, "name"); return name as string;
    }
    private static bool IsClass(object value) { return value is CLASSNAMEFunction && CLASSNAME.IsObject(CLASSNAME.ReadProperty(value, "prototype")); }
    private static object SuperOf(object cls) {
        var fn = cls as CLASSNAMEFunction; if (fn == null) return null;
        object parent = CLASSNAME.PrototypeOf(fn);
        return object.ReferenceEquals(parent, CLASSNAME.FunctionPrototype) ? null : parent;
    }
    private bool IsComponent(object cls) {
        for (object current = cls; current != null; current = SuperOf(current)) if (object.ReferenceEquals(current, component)) return true;
        return false;
    }
    private System.Collections.Generic.SortedDictionary<string, string> AttributesOf(object target) {
        System.Collections.Generic.SortedDictionary<string, string> attributes;
        if (!pendingAttributes.TryGetValue(target, out attributes)) pendingAttributes[target] = attributes = new System.Collections.Generic.SortedDictionary<string, string>(System.StringComparer.Ordinal);
        return attributes;
    }
    // A class decorator usable both bare (@deco) and with arguments (@deco(value)).
    private CLASSNAMEFunction ClassAttribute(string name, bool bareAllowed) {
        return Fn(1, (receiver, args) => {
            object first = Arg(args, 0);
            if (bareAllowed && IsClass(first) && args.Length == 1) { AttributesOf(first)[name] = "true"; return first; }
            string value = args.Length == 0 ? "true" : string.Join(",", System.Array.ConvertAll(args, a => IsClass(a) ? (ClassNameOf(a) ?? "class") : CLASSNAME.ToStringValue(a)));
            return Fn(1, (r, a) => { object target = Arg(a, 0); AttributesOf(target)[name] = value; return target; });
        });
    }

    public void Install() {
        var global = CLASSNAME.GlobalObject;
        var cc = Namespace(global, "cc");
        foreach (string level in new[] { "log", "warn", "error" })
            cc.DefineHidden(level, Fn(0, (r, args) => { CLASSNAME.Report(level, args); return CLASSNAME.Undefined; }));
        var sys = Namespace(cc, "sys");
SYS_CONSTANTS
        var misc = Namespace(cc, "misc", enumerable: true);
        misc.Add("clampf", new CLASSNAMEFunction(3, (receiver, args, self) => {
            object value = Arg(args, 0), lower = Arg(args, 1), upper = Arg(args, 2);
            if (CLASSNAME.Greater(lower, upper)) {
                object swap = lower;
                lower = upper;
                upper = swap;
            }
            if (CLASSNAME.Less(value, lower)) return lower;
            return CLASSNAME.Less(value, upper) ? value : upper;
        }));
        misc.Add("lerp", new CLASSNAMEFunction(3, (receiver, args, self) => {
            object start = Arg(args, 0);
            object difference = CLASSNAME.Subtract(Arg(args, 1), start);
            object offset = CLASSNAME.Multiply(difference, Arg(args, 2));
            return CLASSNAME.Add(start, offset);
        }));
        var game = Namespace(cc, "game");
        InstallTweens(cc);
        InstallEventTarget(game);
        game.DefineHidden("EVENT_SHOW", "game_on_show"); game.DefineHidden("EVENT_HIDE", "game_on_hide");
        game.DefineHidden("EVENT_RESTART", "game_on_restart"); game.DefineHidden("EVENT_GAME_INITED", "game_inited");
        game.DefineHidden("EVENT_ENGINE_INITED", "engine_inited"); game.DefineHidden("EVENT_RENDERER_INITED", "engine_inited");
        CLASSNAME.DeclareHostPath("cc.Director");
        CLASSNAME.BindHostPath("cc.Director.EVENT_BEFORE_SCENE_LAUNCH", BeforeLaunchEvent);
        if (componentInstances) {
            CLASSNAME.BindHostPath("cc.Director.EVENT_AFTER_SCENE_LAUNCH", "director_after_scene_launch");
            CLASSNAME.BindHostPath("cc.Director.EVENT_BEFORE_UPDATE", "director_before_update");
            CLASSNAME.BindHostPath("cc.Director.EVENT_AFTER_UPDATE", "director_after_update");
        }
        var directorClass = (CLASSNAMEFunction)cc.ReadKey("Director");
        director = new CLASSNAMEObject(directorClass.ReadProperty("prototype"));
        cc.DefineHidden("director", director);
        InstallActionManager(director);
        emitDirector = InstallEventTarget(director);
        director.DefineHidden("getScene", Fn(0, (r, a) => currentScene));
        CLASSNAME.DeclareHostPath("cc.Scene");
        scenePrototype = ((CLASSNAMEFunction)cc.ReadKey("Scene")).ReadProperty("prototype");
        var rf = Namespace(cc, "_RF");
        currentRegistration = this;
        framePush = Fn(3, (receiver, args) => {
            object id = Arg(args, 1), name = Arg(args, 2);
            return CLASSNAME.IsUndefined(name) ? BeginFrame(Arg(args, 0), "", id) : BeginFrame(Arg(args, 0), id, name);
        });
        framePop = Fn(0, (receiver, args) => EndFrame());
        rf.DefineHidden("push", framePush);
        rf.DefineHidden("pop", framePop);
        rf.DefineHidden("peek", Fn(0, (receiver, args) => {
            if (frames.Count == 0) return CLASSNAME.Undefined;
            return frames[frames.Count - 1].Info;
        }));

        component = CLASSNAME.DeclaredConstructor("cc.Component");
        var existing = cc.Own("Component");
        if (componentInstances) {
            component = new CLASSNAMEFunction(0, (receiver, args, self) => {
                object target = receiver;
                CLASSNAME.WriteProperty(target, "_id", "Component." + (++componentSerial));
                CLASSNAME.WriteProperty(target, "_objFlags", 0);
                CLASSNAME.WriteProperty(target, "_enabled", true);
                CLASSNAME.WriteProperty(target, "node", null);
                CLASSNAME.WriteProperty(target, "__eventTargets", new CLASSNAMEArray());
                return CLASSNAME.Undefined;
            });
            component.Properties.DefineData("name", "Component", false, false, true);
            cc.DefineData("Component", component, true, false, true);
        } else if (existing != null && !existing.Accessor && existing.Value is CLASSNAMEFunction) component = (CLASSNAMEFunction)existing.Value;
        else cc.DefineData("Component", component, true, false, true);
        CLASSNAME.DeclareHostPath("cc.Assembler");
        CLASSNAME.BindHostPath("cc.Assembler.register", Fn(2, (r, args) => {
            CLASSNAME.WriteProperty(Arg(args, 0), "__assembler__", Arg(args, 1)); return CLASSNAME.Undefined;
        }));
        DeclareEngineAccessor("Sprite", "spriteFrame");
        DeclareEngineAccessor("Label", "string");
        CLASSNAME.DeclareHostPath("cc.assetManager._releaseManager.tryRelease", true);
        CLASSNAME.DeclareHostPath("cc.assetManager.packManager.load", true);

        // Primitive property types are identity markers, as in the engine.
        foreach (var primitive in new[] { "Integer", "Float", "Boolean", "String" }) {
            var marker = Fn(0, (r, a) => CLASSNAME.Undefined); marker.Properties.DefineHidden("__cocosPrimitive", primitive);
            cc.DefineData(primitive, marker, true, false, true);
        }

        var decorator = Namespace(cc, "_decorator");
        decorator.DefineHidden("ccclass", Fn(1, (receiver, args) => {
            object first = Arg(args, 0);
            if (IsClass(first)) return Register(first, null);
            string explicitName = CLASSNAME.IsUndefined(first) ? null : CLASSNAME.ToStringValue(first);
            return Fn(1, (r, a) => Register(Arg(a, 0), explicitName));
        }));
        decorator.DefineHidden("property", Fn(1, (receiver, args) => {
            // Bare: property(prototype, key[, descriptor]). With options: property(type) or property({ type, ... }).
            if (args.Length >= 2 && CLASSNAME.IsObject(args[0]) && args[1] is string) { AddProperty(args[0], (string)args[1], CLASSNAME.Undefined); return CLASSNAME.Undefined; }
            object options = Arg(args, 0);
            return Fn(3, (r, a) => { AddProperty(Arg(a, 0), CLASSNAME.ToStringValue(Arg(a, 1)), options); return CLASSNAME.Undefined; });
        }));
        decorator.DefineHidden("menu", ClassAttribute("menu", false));
        decorator.DefineHidden("requireComponent", ClassAttribute("requireComponent", false));
        decorator.DefineHidden("executionOrder", ClassAttribute("executionOrder", false));
        decorator.DefineHidden("inspector", ClassAttribute("inspector", false));
        decorator.DefineHidden("help", ClassAttribute("help", false));
        decorator.DefineHidden("mixins", ClassAttribute("mixins", false));
        decorator.DefineHidden("executeInEditMode", ClassAttribute("executeInEditMode", true));
        decorator.DefineHidden("disallowMultiple", ClassAttribute("disallowMultiple", true));
        decorator.DefineHidden("playOnFocus", ClassAttribute("playOnFocus", true));

        cc.DefineHidden("Class", Fn(1, (receiver, args) => DefineClass(Arg(args, 0))));
        cc.DefineHidden("Enum", Fn(1, (receiver, args) => DefineEnum(Arg(args, 0))));

        var js = Namespace(cc, "js");
        js.DefineHidden("getClassName", Fn(1, (receiver, args) => {
            object value = Arg(args, 0); object cls = IsClass(value) ? value : (CLASSNAME.IsObject(value) ? CLASSNAME.ReadProperty(value, "constructor") : null);
            return ClassNameOf(cls) ?? "";
        }));
        js.DefineHidden("setClassName", Fn(2, (receiver, args) => {
            string name = CLASSNAME.ToStringValue(Arg(args, 0)); object cls = Arg(args, 1);
            if (!IsClass(cls)) throw CLASSNAME.ThrowError("TypeError", "cc.js.setClassName requires a constructor");
            string previous = ClassNameOf(cls); object existingClass;
            if (previous != null && classesByName.TryGetValue(previous, out existingClass) && object.ReferenceEquals(existingClass, cls))
                classesByName.Remove(previous);
            ((CLASSNAMEObject)CLASSNAME.ReadProperty(cls, "prototype")).DefineHidden("__classname__", name);
            Script script; if (byClass.TryGetValue(cls, out script)) script.ClassName = name;
            if (name.Length != 0) classesByName[name] = cls;
            return CLASSNAME.Undefined;
        }));
        js.DefineHidden("getClassByName", Fn(1, (receiver, args) => { object cls; return classesByName.TryGetValue(CLASSNAME.ToStringValue(Arg(args, 0)), out cls) ? cls : null; }));
        object ClassId(object value) {
            object cls = IsClass(value) ? value : CLASSNAME.IsObject(value) ? CLASSNAME.ReadProperty(value, "constructor") : null;
            if (cls == null || !IsClass(cls)) return "";
            if (byClass.TryGetValue(cls, out var script) && !string.IsNullOrEmpty(script.Uuid)) return script.Uuid;
            var proto = CLASSNAME.ReadProperty(cls, "prototype") as CLASSNAMEObject;
            if (proto != null && proto.Own("__cid__") != null) return proto.ReadKey("__cid__");
            var name = ClassNameOf(cls);
            return name != null && classesByName.TryGetValue(name,out var known) && object.ReferenceEquals(cls,known) ? name : "";
        }
        js.DefineHidden("_getClassId", Fn(2, (receiver, args) => {
            object id = ClassId(Arg(args,0));
            if (args.Length>1 && !CLASSNAME.Truth(args[1]) && id is string text && text.StartsWith("TmpCId.", System.StringComparison.Ordinal)) return "";
            return id;
        }));
        js.DefineHidden("_getClassById", Fn(1, (receiver,args) => {
            string id = CLASSNAME.ToStringValue(Arg(args,0));
            if(classesById.TryGetValue(id,out var cls)) return cls;
            return classesByName.TryGetValue(id,out cls) && object.Equals(ClassId(cls),id) ? cls : null;
        }));
        js.DefineHidden("getSuper", Fn(1, (receiver, args) => SuperOf(Arg(args, 0))));
        js.DefineHidden("isChildClassOf", Fn(2, (receiver, args) => {
            for (object current = Arg(args, 0); current != null; current = SuperOf(current)) if (object.ReferenceEquals(current, Arg(args, 1))) return true;
            return false;
        }));
        js.DefineHidden("mixin", Fn(2, (receiver, args) => {
            object target = Arg(args, 0);
            for (int i = 1; i < args.Length; i++) if (CLASSNAME.IsObject(args[i])) foreach (object key in CLASSNAME.OwnKeys(args[i])) CLASSNAME.WriteProperty(target, key, CLASSNAME.ReadProperty(args[i], key));
            return target;
        }));
        InstallValueTypes(cc);
        InstallRenderTexture(cc);
    }

    private const int LinearFilter = 9729, NearestFilter = 9728, RepeatWrap = 10497, ClampWrap = 33071;

    private static void InstallRenderTexture(CLASSNAMEObject cc) {
        // A caller may supply its own graphics implementation before installing this profile.
        if (cc.Own("RenderTexture") != null || cc.Own("Texture2D") != null) return;
        CLASSNAME.DeclareHostPath("cc.Texture2D");
        var texture = (CLASSNAMEFunction)cc.ReadKey("Texture2D");
        var prototype = (CLASSNAMEObject)texture.ReadProperty("prototype");
        texture.Properties.DefineHidden("Filter", DefineEnum(new CLASSNAMEObject { { "LINEAR", LinearFilter }, { "NEAREST", NearestFilter } }));
        texture.Properties.DefineHidden("WrapMode", DefineEnum(new CLASSNAMEObject {
            { "REPEAT", RepeatWrap }, { "CLAMP_TO_EDGE", ClampWrap }, { "MIRRORED_REPEAT", 33648 }
        }));
        prototype.DefineHidden("_getHash", Fn(0, (self, args) => TextureHash(self)));
        prototype.DefineHidden("update", Fn(1, (self, args) => UpdateTextureOptions(self, Arg(args, 0))));
        prototype.DefineHidden("getId", Fn(0, (self, args) => CLASSNAME.ReadProperty(self, "_id")));
        prototype.Add(CLASSNAMEMember.Get, "packable", Fn(0, (self, args) => CLASSNAME.ReadProperty(self, "_packable")));
        prototype.Add(CLASSNAMEMember.Set, "packable", Fn(1, (self, args) => CLASSNAME.WriteProperty(self, "_packable", Arg(args, 0))));
        prototype.Add(CLASSNAMEMember.Get, "genMipmaps", Fn(0, (self, args) => CLASSNAME.ReadProperty(self, "_genMipmaps")));
        prototype.Add(CLASSNAMEMember.Set, "genMipmaps", Fn(1, (self, args) => {
            object value = Arg(args, 0);
            if (!CLASSNAME.StrictEqual(value, CLASSNAME.ReadProperty(self, "_genMipmaps")))
                CLASSNAME.InvokeMember(self, "update", new object[] { new CLASSNAMEObject { { "genMipmaps", value } } });
            return CLASSNAME.Undefined;
        }));
        foreach (string method in new[] { "getImpl", "initWithData", "initWithElement", "handleLoadedTexture" })
            prototype.DefineHidden(method, CLASSNAME.DeclaredMethod("cc.Texture2D.prototype." + method));

        int? lastId = null;
        var renderTexture = new CLASSNAMEFunction(0, (self, args, fn) => {
            if (!lastId.HasValue) {
                object random = CLASSNAME.InvokeMember(CLASSNAME.GlobalValue("Math"), "random", new object[0]);
                lastId = (int)(998 * CLASSNAME.ToNumber(random));
            }
            lastId++;
            CLASSNAME.WriteProperty(self, "_id", "Tex." + lastId.Value.ToString(System.Globalization.CultureInfo.InvariantCulture));
            foreach (string key in new[] { "width", "height", "_hash" }) CLASSNAME.WriteProperty(self, key, 0);
            foreach (string key in new[] { "loaded", "_genMipmaps", "_premultiplyAlpha", "_flipY", "_isAlphaAtlas" }) CLASSNAME.WriteProperty(self, key, false);
            foreach (string key in new[] { "_minFilter", "_magFilter", "_mipFilter" }) CLASSNAME.WriteProperty(self, key, LinearFilter);
            CLASSNAME.WriteProperty(self, "_format", 16); // RGBA8888
            CLASSNAME.WriteProperty(self, "_wrapS", ClampWrap);
            CLASSNAME.WriteProperty(self, "_wrapT", ClampWrap);
            CLASSNAME.WriteProperty(self, "_hashDirty", true);
            CLASSNAME.WriteProperty(self, "_packable", true);
            CLASSNAME.WriteProperty(self, "_texture", null);
            CLASSNAME.WriteProperty(self, "_framebuffer", null);
            return CLASSNAME.Undefined;
        }, true);
        renderTexture.Properties.DefineData("name", "RenderTexture", false, false, true);
        CLASSNAME.CallFunction(CLASSNAME.ReadProperty(CLASSNAME.ObjectConstructor, "setPrototypeOf"), CLASSNAME.Undefined, renderTexture, texture);
        var renderPrototype = (CLASSNAMEObject)renderTexture.ReadProperty("prototype");
        renderPrototype.Prototype = prototype;
        foreach (string method in new[] { "initWithSize", "updateSize", "drawTextureAt", "readPixels" })
            renderPrototype.DefineHidden(method, CLASSNAME.DeclaredMethod("cc.RenderTexture.prototype." + method));
        cc.DefineHidden("RenderTexture", renderTexture);
    }

    // Before upload, update changes sampler state and normalizes filter indices in the caller's options.
    private static object UpdateTextureOptions(object self, object options) {
        if (!CLASSNAME.Truth(options)) return CLASSNAME.Undefined;
        object images = CLASSNAME.ReadProperty(options, "images");
        if (CLASSNAME.Truth(CLASSNAME.ReadProperty(self, "_texture")) || CLASSNAME.Truth(CLASSNAME.ReadProperty(self, "_image")) ||
            !CLASSNAME.IsUndefined(CLASSNAME.ReadProperty(options, "image")) ||
            (CLASSNAME.Truth(images) && CLASSNAME.ToNumber(CLASSNAME.ReadProperty(images, "length")) > 0))
            throw CLASSNAME.HostNotBound("cc.Texture2D.prototype._upload");
        foreach (string key in new[] { "width", "height", "minFilter", "magFilter", "mipFilter", "wrapS", "wrapT", "format", "flipY", "premultiplyAlpha", "genMipmaps" }) {
            object value = CLASSNAME.ReadProperty(options, key);
            if (CLASSNAME.IsUndefined(value)) continue;
            CLASSNAME.WriteProperty(self, key == "width" || key == "height" ? key : "_" + key, value);
            if (key == "minFilter" || key == "magFilter" || key == "mipFilter") {
                string index = CLASSNAME.ToStringValue(value);
                object filterIndex = CLASSNAME.Undefined;
                if (index == "9729") filterIndex = 1;
                if (index == "9728") filterIndex = 0;
                CLASSNAME.WriteProperty(options, key, filterIndex);
            }
        }
        CLASSNAME.WriteProperty(self, "_hashDirty", true);
        return CLASSNAME.Undefined;
    }

    private static string WrapDigit(object wrap) {
        if (CLASSNAME.StrictEqual(wrap, RepeatWrap)) return "1";
        return CLASSNAME.StrictEqual(wrap, ClampWrap) ? "2" : "3";
    }

    private static object TextureHash(object self) {
        if (!CLASSNAME.Truth(CLASSNAME.ReadProperty(self, "_hashDirty"))) return CLASSNAME.ReadProperty(self, "_hash");
        string mipmaps = CLASSNAME.Truth(CLASSNAME.ReadProperty(self, "_genMipmaps")) ? "1" : "0";
        string alpha = CLASSNAME.Truth(CLASSNAME.ReadProperty(self, "_premultiplyAlpha")) ? "1" : "0";
        string flip = CLASSNAME.Truth(CLASSNAME.ReadProperty(self, "_flipY")) ? "1" : "0";
        string min = CLASSNAME.StrictEqual(CLASSNAME.ReadProperty(self, "_minFilter"), LinearFilter) ? "1" : "2";
        string mag = CLASSNAME.StrictEqual(CLASSNAME.ReadProperty(self, "_magFilter"), LinearFilter) ? "1" : "2";
        string wrapS = WrapDigit(CLASSNAME.ReadProperty(self, "_wrapS")), wrapT = WrapDigit(CLASSNAME.ReadProperty(self, "_wrapT"));
        object format = CLASSNAME.ReadProperty(self, "_format");
        if (CLASSNAME.Truth(CLASSNAME.ReadProperty(self, "_image"))) throw CLASSNAME.HostNotBound("cc.Texture2D.prototype._getHash");
        // Creator concatenates decimal fields; pixel formats can occupy more than one digit.
        string digits = min + mag + CLASSNAME.ToStringValue(CLASSNAME.ToPrimitive(format, "default")) + wrapS + wrapT + mipmaps + alpha + flip;
        object hash = CLASSNAME.NormalizeNumber(CLASSNAME.ToNumber(digits));
        CLASSNAME.WriteProperty(self, "_hash", hash);
        CLASSNAME.WriteProperty(self, "_hashDirty", false);
        return hash;
    }

    // Script listeners are kept until the host actually delivers an event.
    private sealed class Listener { internal string Key; internal CLASSNAMEFunction.CallbackBinding Callback; internal object Target; internal bool Once; }
    public const string BeforeLaunchEvent = "director_before_scene_launch";
    private CLASSNAMEObject director;
    private object scenePrototype, currentScene;
    private System.Func<string, object[], int> emitDirector;

    public int BeforeSceneLaunch(string name, string uuid, CLASSNAMEObject incoming = null) {
        var scene = incoming ?? new CLASSNAMEObject(scenePrototype);
        if (incoming == null) scene.DefineHidden("name", name);
        scene.DefineHidden("_name", name);
        scene.DefineHidden("uuid", uuid); scene.DefineHidden("_id", uuid);
        // runSceneImmediate releases the previous scene, emits, then installs and activates the incoming one.
        currentScene = null;
        director.DefineHidden("_scene", null);
        int called = emitDirector(BeforeLaunchEvent, new object[]{scene, CLASSNAME.Undefined, CLASSNAME.Undefined, CLASSNAME.Undefined, CLASSNAME.Undefined});
        currentScene = scene;
        director.DefineHidden("_scene", scene);
        return called;
    }

    public int EmitDirector(string evt, object value) {
        return emitDirector(evt, new object[]{value, CLASSNAME.Undefined, CLASSNAME.Undefined, CLASSNAME.Undefined, CLASSNAME.Undefined});
    }

    public static void BindNodeEvents(CLASSNAMEObject node) { InstallEventTarget(node); }

    private static System.Func<string, object[], int> InstallEventTarget(CLASSNAMEObject owner) {
        var listeners = new System.Collections.Generic.List<Listener>();
        System.Func<object[], bool, object> add = (args, once) => {
            string key = CLASSNAME.ToStringValue(Arg(args, 0));
            object fn = Arg(args, 1), target = Arg(args, 2);
            if (!CLASSNAME.IsCallable(fn)) throw CLASSNAME.ThrowError("TypeError", "Event listener must be callable");
            if (!listeners.Exists(l => l.Key == key && CLASSNAME.StrictEqual(l.Callback.Identity, fn) && CLASSNAME.StrictEqual(l.Target, target))) {
                listeners.Add(new Listener { Key = key, Callback = new CLASSNAMEFunction.CallbackBinding(fn), Target = target, Once = once });
                var targets = CLASSNAME.IsObject(target) ? CLASSNAME.ReadProperty(target, "__eventTargets") as System.Collections.IList : null;
                if (targets != null) targets.Add(owner);
            }
            return fn;
        };
        System.Action<Listener> remove = l => {
            listeners.Remove(l);
            var targets = CLASSNAME.IsObject(l.Target) ? CLASSNAME.ReadProperty(l.Target, "__eventTargets") as System.Collections.IList : null;
            if (targets != null) targets.Remove(owner);
        };
        owner.DefineHidden("on", Fn(4, (r, a) => add(a, CLASSNAME.Truth(Arg(a, 3)))));
        owner.DefineHidden("once", Fn(3, (r, a) => { add(a, true); return CLASSNAME.Undefined; }));
        owner.DefineHidden("hasEventListener", Fn(3, (r, a) => {
            string key = CLASSNAME.ToStringValue(Arg(a, 0)); object fn = Arg(a, 1), target = Arg(a, 2);
            return listeners.Exists(l => l.Key == key && (!CLASSNAME.Truth(fn) || (CLASSNAME.StrictEqual(l.Callback.Identity, fn) && CLASSNAME.StrictEqual(l.Target, target))));
        }));
        owner.DefineHidden("off", Fn(3, (r, a) => {
            string key = CLASSNAME.ToStringValue(Arg(a, 0)); object fn = Arg(a, 1), target = Arg(a, 2);
            foreach (var l in listeners.ToArray())
                if (l.Key == key && (!CLASSNAME.Truth(fn) || (CLASSNAME.StrictEqual(l.Callback.Identity, fn) && CLASSNAME.StrictEqual(l.Target, target)))) remove(l);
            return CLASSNAME.Undefined;
        }));
        owner.DefineHidden("targetOff", Fn(1, (r, a) => {
            object given = Arg(a, 0);
            if (!CLASSNAME.Truth(given)) return CLASSNAME.Undefined;
            foreach (var l in listeners.ToArray()) if (given is string ? l.Key == (string)given : CLASSNAME.StrictEqual(l.Target, given)) remove(l);
            return CLASSNAME.Undefined;
        }));
        System.Func<string, object[], int> deliver = (key, data) => {
            int called = 0;
            foreach (var l in listeners.ToArray()) {
                if (l.Key != key || !listeners.Contains(l)) continue;
                if (l.Once) remove(l);
                l.Callback.Invoke(CLASSNAME.Truth(l.Target) ? l.Target : (object)CLASSNAME.Undefined, data);
                called++;
            }
            return called;
        };
        owner.DefineHidden("emit", Fn(6, (r, a) => {
            var data = new object[5]; for (int i = 0; i < data.Length; i++) data[i] = Arg(a, i + 1);
            deliver(CLASSNAME.ToStringValue(Arg(a, 0)), data);
            return CLASSNAME.Undefined;
        }));
        return deliver;
    }

    // Source modules can wrap an engine property at load time. Invoking the original
    // accessor still requires a real renderer binding.
    private static void DeclareEngineAccessor(string type, string member) {
        string path = "cc." + type;
        CLASSNAME.DeclareHostPath(path);
        var cls = CLASSNAME.ReadProperty(CLASSNAME.GlobalValue("cc"), type) as CLASSNAMEFunction;
        if (cls == null) return;
        var proto = cls.ReadProperty("prototype") as CLASSNAMEObject;
        if (proto == null || proto.Own(member) != null) return;
        path += ".prototype." + member;
        proto.Add(CLASSNAMEMember.Get, member, CLASSNAME.DeclaredMethod(path + ".get"));
        proto.Add(CLASSNAMEMember.Set, member, CLASSNAME.DeclaredMethod(path + ".set"));
    }

    private void AddProperty(object prototype, string name, object options) {
        object target = CLASSNAME.ReadProperty(prototype, "constructor");
        if (!IsClass(target)) target = prototype;
        System.Collections.Generic.List<Property> list;
        if (!pendingProperties.TryGetValue(target, out list)) pendingProperties[target] = list = new System.Collections.Generic.List<Property>();
        var property = new Property { Name = name };
        object type = options;
        if (CLASSNAME.IsObject(options) && !(options is CLASSNAMEFunction) && !(options is System.Collections.IList)) {
            type = CLASSNAME.ReadProperty(options, "type");
            foreach (object key in CLASSNAME.OwnKeys(options)) { string k = CLASSNAME.ToStringValue(key); if (k != "type") property.Options.Add(k); }
        }
        property.Array = type is System.Collections.IList;
        property.Type = TypeName(type);
        list.RemoveAll(p => p.Name == name);
        list.Add(property);
    }

    private object Register(object cls, string explicitName) {
        if (!IsClass(cls)) throw CLASSNAME.ThrowError("TypeError", "ccclass requires a class constructor");
        Frame frame = frames.Count > 0 ? frames[frames.Count - 1] : null;
        var script = new Script { Class = cls, ClassName = explicitName ?? (frame != null ? frame.Name : ClassNameOf(cls)), Base = ClassNameOf(SuperOf(cls)) };
        if (frame != null) {
            script.ScriptName = frame.Name;
            script.Module = CLASSNAME.ReadProperty(frame.Module, "id") as string;
            bool isComponent = IsComponent(cls);
            if (isComponent || !frame.HasComponent) frame.Info.WriteKey("cls", cls);
            if (isComponent) {
                frame.HasComponent = true;
                if (!string.IsNullOrEmpty(frame.Uuid)) { script.Uuid = frame.Uuid; classesById[frame.Uuid] = cls; }
            }
        }
        System.Collections.Generic.List<Property> properties;
        if (pendingProperties.TryGetValue(cls, out properties)) { script.Properties.AddRange(properties); pendingProperties.Remove(cls); }
        System.Collections.Generic.SortedDictionary<string, string> attributes;
        if (pendingAttributes.TryGetValue(cls, out attributes)) { foreach (var pair in attributes) script.Attributes[pair.Key] = pair.Value; pendingAttributes.Remove(cls); }
        if (script.ClassName != null) classesByName[script.ClassName] = cls;
        byClass[cls] = script;
        Scripts.Add(script);
        return cls;
    }
    // Attributes applied after ccclass (decorators listed above it) still belong to the class.
    public void Finish() {
        foreach (var script in Scripts) {
            System.Collections.Generic.SortedDictionary<string, string> attributes;
            if (pendingAttributes.TryGetValue(script.Class, out attributes)) {
                foreach (var a in attributes) script.Attributes[a.Key] = a.Value;
                pendingAttributes.Remove(script.Class);
            }
            System.Collections.Generic.List<Property> properties;
            if (pendingProperties.TryGetValue(script.Class, out properties)) {
                foreach (var p in properties) {
                    script.Properties.RemoveAll(previous => previous.Name == p.Name);
                    script.Properties.Add(p);
                }
                pendingProperties.Remove(script.Class);
            }
        }
    }

    // cc.Class: name, extends, ctor, properties (defaults and accessors), statics and methods.
    private object DefineClass(object options) {
        if (!CLASSNAME.IsObject(options)) throw CLASSNAME.ThrowError("TypeError", "cc.Class requires an options object");
        object baseClass = CLASSNAME.ReadProperty(options, "extends");
        object ctor = CLASSNAME.ReadProperty(options, "ctor");
        object properties = CLASSNAME.ReadProperty(options, "properties");
        if (CLASSNAME.IsCallable(properties)) properties = CLASSNAME.CallFunction(properties, CLASSNAME.Undefined);
        CLASSNAMEFunction cls = null;
        cls = new CLASSNAMEFunction(0, (receiver, args, self) => {
            if (IsClass(baseClass)) CLASSNAME.CallFunction(baseClass, receiver, args);
            if (CLASSNAME.IsObject(properties))
                foreach (object key in CLASSNAME.OwnKeys(properties)) {
                    object spec = CLASSNAME.ReadProperty(properties, key);
                    bool described = CLASSNAME.IsObject(spec) && !(spec is System.Collections.IList) && !(spec is CLASSNAMEFunction);
                    if (described && (CLASSNAME.HasProperty(spec, "get") || CLASSNAME.HasProperty(spec, "set"))) continue;
                    object value = described ? CLASSNAME.ReadProperty(spec, "default") : spec;
                    if (described && CLASSNAME.IsCallable(value)) value = CLASSNAME.CallFunction(value, receiver);
                    else if (value is System.Collections.IList) value = new CLASSNAMEArray((System.Collections.IList)value);
                    CLASSNAME.WriteProperty(receiver, key, value);
                }
            if (CLASSNAME.IsCallable(ctor)) CLASSNAME.CallFunction(ctor, receiver, args);
            return CLASSNAME.Undefined;
        }, true);
        if (IsClass(baseClass)) {
            CLASSNAME.CallFunction(CLASSNAME.ReadProperty(CLASSNAME.ObjectConstructor, "setPrototypeOf"), CLASSNAME.Undefined, cls, baseClass);
            object prototype = CLASSNAME.CallFunction(CLASSNAME.ReadProperty(CLASSNAME.ObjectConstructor, "create"), CLASSNAME.Undefined, CLASSNAME.ReadProperty(baseClass, "prototype"));
            ((CLASSNAMEObject)prototype).DefineHidden("constructor", cls);
            cls.Properties.DefineData("prototype", prototype, true, false, false);
        }
        object proto = cls.ReadProperty("prototype");
        foreach (object key in CLASSNAME.OwnKeys(options)) {
            string member = CLASSNAME.ToStringValue(key);
            if (member == "name" || member == "extends" || member == "ctor" || member == "properties" || member == "statics" || member == "mixins" || member == "editor") continue;
            CLASSNAME.WriteProperty(proto, member, CLASSNAME.ReadProperty(options, key));
        }
        if (CLASSNAME.IsObject(properties))
            foreach (object key in CLASSNAME.OwnKeys(properties)) {
                object spec = CLASSNAME.ReadProperty(properties, key);
                if (!CLASSNAME.IsObject(spec) || spec is CLASSNAMEFunction || spec is System.Collections.IList) continue;
                if (!CLASSNAME.HasProperty(spec, "get") && !CLASSNAME.HasProperty(spec, "set")) continue;
                var descriptor = new CLASSNAMEObject();
                if (CLASSNAME.HasProperty(spec, "get")) descriptor.Add("get", CLASSNAME.ReadProperty(spec, "get"));
                if (CLASSNAME.HasProperty(spec, "set")) descriptor.Add("set", CLASSNAME.ReadProperty(spec, "set"));
                descriptor.Add("configurable", true);
                CLASSNAME.CallFunction(CLASSNAME.ReadProperty(CLASSNAME.ObjectConstructor, "defineProperty"), CLASSNAME.Undefined, proto, key, descriptor);
            }
        object statics = CLASSNAME.ReadProperty(options, "statics");
        if (CLASSNAME.IsObject(statics)) foreach (object key in CLASSNAME.OwnKeys(statics)) cls.WriteProperty(CLASSNAME.ToStringValue(key), CLASSNAME.ReadProperty(statics, key));
        object name = CLASSNAME.ReadProperty(options, "name");
        cls.Properties.DefineData("name", name is string ? name : "", false, false, true);
        if (properties is CLASSNAMEObject)
            foreach (object key in CLASSNAME.OwnKeys(properties)) AddProperty(proto, CLASSNAME.ToStringValue(key), CLASSNAME.ReadProperty(properties, key));
        return Register(cls, name as string);
    }

    // cc.Enum: -1 values continue from the previous value; numeric values map back to their names.
    private static object DefineEnum(object obj) {
        if (!CLASSNAME.IsObject(obj)) throw CLASSNAME.ThrowError("TypeError", "cc.Enum requires an object");
        double last = -1;
        foreach (object key in new System.Collections.ArrayList(CLASSNAME.OwnKeys(obj))) {
            object value = CLASSNAME.ReadProperty(obj, key);
            if (CLASSNAME.TypeOf(value) == "number") {
                double number = System.Convert.ToDouble(value);
                if (number == -1) { number = last + 1; CLASSNAME.WriteProperty(obj, key, CLASSNAME.NormalizeNumber(number)); }
                last = number;
                string reverse = CLASSNAME.ToStringValue(CLASSNAME.NormalizeNumber(number));
                if (!CLASSNAME.HasOwn(obj, reverse)) CLASSNAME.PropertyStore(obj).DefineData(reverse, key, true, false, true);
            }
        }
        return obj;
    }

    private static CLASSNAMEFunction ValueType(CLASSNAMEObject cc, string name, string[] fields, double[] defaults) {
        CLASSNAMEFunction type = null;
        type = new CLASSNAMEFunction(fields.Length, (receiver, args, self) => {
            object first = Arg(args, 0);
            bool copy = args.Length == 1 && CLASSNAME.IsObject(first);
            for (int i = 0; i < fields.Length; i++) {
                object value = copy ? CLASSNAME.ReadProperty(first, fields[i]) : Arg(args, i);
                CLASSNAME.WriteProperty(receiver, fields[i], CLASSNAME.IsUndefined(value) ? CLASSNAME.NormalizeNumber(defaults[i]) : CLASSNAME.NormalizeNumber(CLASSNAME.ToNumber(value)));
            }
            return CLASSNAME.Undefined;
        }, true);
        type.Properties.DefineData("name", name, false, false, true);
        var prototype = (CLASSNAMEObject)type.ReadProperty("prototype");
        prototype.DefineHidden("clone", Fn(0, (receiver, args) => {
            var values = new object[fields.Length]; for (int i = 0; i < fields.Length; i++) values[i] = CLASSNAME.ReadProperty(receiver, fields[i]);
            return CLASSNAME.Construct(type, values);
        }));
        prototype.DefineHidden("set", Fn(1, (receiver, args) => { foreach (string f in fields) CLASSNAME.WriteProperty(receiver, f, CLASSNAME.ReadProperty(Arg(args, 0), f)); return receiver; }));
        prototype.DefineHidden("equals", Fn(1, (receiver, args) => {
            object other = Arg(args, 0); if (!CLASSNAME.IsObject(other)) return false;
            foreach (string f in fields) if (!CLASSNAME.StrictEqual(CLASSNAME.ReadProperty(receiver, f), CLASSNAME.ReadProperty(other, f))) return false;
            return true;
        }));
        cc.DefineData(name, type, true, false, true);
        return type;
    }
    private static object Make(CLASSNAMEFunction type, params double[] values) {
        var args = new object[values.Length]; for (int i = 0; i < values.Length; i++) args[i] = CLASSNAME.NormalizeNumber(values[i]);
        return CLASSNAME.Construct(type, args);
    }
    private static void InstallValueTypes(CLASSNAMEObject cc) {
        var vec2 = ValueType(cc, "Vec2", new[] { "x", "y" }, new[] { 0.0, 0.0 });
        var vec3 = ValueType(cc, "Vec3", new[] { "x", "y", "z" }, new[] { 0.0, 0.0, 0.0 });
        var quat = ValueType(cc, "Quat", new[] { "x", "y", "z", "w" }, new[] { 0.0, 0.0, 0.0, 1.0 });
        var rect = ValueType(cc, "Rect", new[] { "x", "y", "width", "height" }, new[] { 0.0, 0.0, 0.0, 0.0 });
        var color = ValueType(cc, "Color", new[] { "r", "g", "b", "a" }, new[] { 0.0, 0.0, 0.0, 255.0 });
        var size = ValueType(cc, "Size", new[] { "width", "height" }, new[] { 0.0, 0.0 });
        vec2.WriteProperty("ZERO", Make(vec2, 0, 0)); vec2.WriteProperty("ONE", Make(vec2, 1, 1));
        vec3.WriteProperty("ZERO", Make(vec3, 0, 0, 0)); vec3.WriteProperty("ONE", Make(vec3, 1, 1, 1));
        color.WriteProperty("WHITE", Make(color, 255, 255, 255, 255)); color.WriteProperty("BLACK", Make(color, 0, 0, 0, 255));
        color.WriteProperty("TRANSPARENT", Make(color, 0, 0, 0, 0)); color.WriteProperty("RED", Make(color, 255, 0, 0, 255));
        color.WriteProperty("GREEN", Make(color, 0, 255, 0, 255)); color.WriteProperty("BLUE", Make(color, 0, 0, 255, 255));
        color.WriteProperty("YELLOW", Make(color, 255, 255, 0, 255));
        // Creator 24 stores matrix entries in a shared typed array. The existing named
        // accessors use the same storage so a source write through either form is visible.
        var mat4 = new CLASSNAMEFunction(16, (receiver, args, self) => {
            var supplied = Arg(args,0) as CLASSNAMETypedArray;
            if (supplied != null && supplied.Kind == "Float64") {
                CLASSNAME.WriteProperty(receiver, "m", supplied);
                return CLASSNAME.Undefined;
            }
            var buffer = (CLASSNAMETypedArray)CLASSNAME.Construct((object)CLASSNAME.GlobalValue("Float64Array"), new object[]{16});
            for (int i = 0; i < 16; i++) {
                object value = Arg(args,i);
                buffer[i] = CLASSNAME.IsUndefined(value) ? (object)(i % 5 == 0 ? 1 : 0) : value;
            }
            CLASSNAME.WriteProperty(receiver, "m", buffer);
            return CLASSNAME.Undefined;
        }, true);
        mat4.Properties.DefineData("name", "Mat4", false, false, true);
        var matrixPrototype = (CLASSNAMEObject)mat4.ReadProperty("prototype");
        for (int i=0; i<16; i++) {
            int index=i;
            var descriptor=new CLASSNAMEObject();
            descriptor.Add("configurable",true);
            descriptor.Add("get",Fn(0,(r,a)=>CLASSNAME.Index((object)CLASSNAME.Index(r,"m"),index)));
            descriptor.Add("set",Fn(1,(r,a)=>CLASSNAME.WriteProperty((object)CLASSNAME.Index(r,"m"),index,Arg(a,0))));
            CLASSNAME.InvokeMember((object)CLASSNAME.GlobalValue("Object"),"defineProperty",new object[]{
                matrixPrototype, "m"+i.ToString("00",System.Globalization.CultureInfo.InvariantCulture), descriptor});
        }
        cc.DefineData("Mat4", mat4, true, false, true);
        cc.DefineHidden("v2", Fn(2, (receiver, args) => CLASSNAME.Construct(vec2, args)));
        cc.DefineHidden("v3", Fn(3, (receiver, args) => CLASSNAME.Construct(vec3, args)));
        cc.DefineHidden("quat", Fn(4, (receiver, args) => CLASSNAME.Construct(quat, args)));
        cc.DefineHidden("rect", Fn(4, (receiver, args) => CLASSNAME.Construct(rect, args)));
        cc.DefineHidden("mat4", Fn(16, (receiver, args) => CLASSNAME.Construct(mat4, args)));
        cc.DefineHidden("size", Fn(2, (receiver, args) => CLASSNAME.Construct(size, args)));
        // cc.color(r, g, b, a) defaults alpha to 255; a single object argument is copied.
        cc.DefineHidden("color", Fn(4, (receiver, args) => CLASSNAME.Construct(color, args)));
    }
}
'''
