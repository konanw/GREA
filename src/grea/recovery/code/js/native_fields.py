"""Make generated components the live owners of their source classes' fields.

The Unity plan stage writes one readable component per selected source class and records it in
``Analysis/Code/native-class-owners.json``. This module emits the lifecycle glue that installs an accessor
for each field on the source class prototype, so constructor writes, method writes and reads all go to the
component. A value the component cannot hold (for example ``null`` in a number field) stays on the source
object and is reported, which keeps JavaScript behavior exact.
"""
import json

from grea.recovery.prefab.static.prefab_static_carriers import NATIVE_NAMESPACE, NATIVE_OWNERS

# Beside the lifecycle template: a partial class has to compile into the same assembly (Assembly-CSharp).
GLUE = 'Assets/Game/Scripts/Bootstrap/Lifecycle/NativeFieldOwners.cs'
SLOTS = {'double': 'Number', 'bool': 'Flag', 'string': 'Text', 'UnityEngine.GameObject': 'Node', 'object': 'Value'}

TEMPLATE = '''using System;
using System.Collections.Generic;
using System.Runtime.CompilerServices;
using UnityEngine;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using Profile = @@NAMESPACE@@.@@PROFILE@@;
using Components = @@COMPONENTS@@;

namespace Grea
{
    public static partial class SourceSceneLifecycle
    {
        static bool nativeFieldsInstalled;

        static partial void InstallNativeFields(Profile profile)
        {
            if (nativeFieldsInstalled || profile == null) return;
            nativeFieldsInstalled = true;
            NativeFieldOwners.Install(profile);
        }

        static partial void PrepareNativeFields() => NativeFieldOwners.Prepare();

        static partial void NativeLifecycle(object function, object self, object[] args, ref bool handled, ref object value) =>
            handled = NativeFieldOwners.Lifecycle(function, self, args, out value);

        static partial void OwnLifecycle(Entry entry, string method, ref Func<Component, object[], object> call) =>
            call = NativeFieldOwners.Owned(entry.Script, method);

        static partial void AttachNativeFields(Entry entry)
        {
            var serialized = new HashSet<string>(StringComparer.Ordinal);
            foreach (var field in entry.Spec?.fields ?? Array.Empty<RecoveredSourceNode.Field>()) serialized.Add(field.name);
            var native = NativeFieldOwners.Attach(entry.Value, entry.Script, entry.Owner ? entry.Owner.gameObject : null,
                                                  entry.Spec?.native as Component, serialized);
            if (native == null) return;
            entry.Spec.native = native;
            entry.ScriptStorage = native;
        }
    }

    // Source classes whose fields live in a generated component; the source object keeps no copy.
    public static class NativeFieldOwners
    {
        sealed class Owner
        {
            internal Component Native;
            internal bool Attached;
            internal readonly Dictionary<string, object> Pending = new Dictionary<string, object>(StringComparer.Ordinal);
            internal readonly Dictionary<string, object> Detached = new Dictionary<string, object>(StringComparer.Ordinal);
            internal readonly Dictionary<string, object> Last = new Dictionary<string, object>(StringComparer.Ordinal);
            internal readonly HashSet<string> Assigned = new HashSet<string>(StringComparer.Ordinal);
            // A converted constructor's field writes, made on the component once it attaches.
            internal Action<Component> Construct;
        }

        sealed class Slot
        {
            internal Func<Component, object> Read;
            internal Func<Component, object, bool> Write;
            // Sets the field to what the source object holds before its constructor runs.
            internal Action<Component> Reset;
        }

        sealed class Kind
        {
            internal string Name;
            internal Type Type;
            internal Func<GameObject, Component> Create;
            internal readonly Dictionary<string, Slot> Slots = new Dictionary<string, Slot>(StringComparer.Ordinal);
            // A class that left the host: the lifecycle methods its component owns, and its constructor's writes.
            internal Dictionary<string, Func<Component, object[], object>> Own;
            internal Action<Component> Construct;
        }

        static readonly ConditionalWeakTable<Record, Owner> owners = new ConditionalWeakTable<Record, Owner>();
        // Each installed class's prototype by its script UUID.
        static readonly Dictionary<string, object> prototypes = new Dictionary<string, object>(StringComparer.Ordinal);
        // Converted lifecycle methods by the prototype function the source class defines for them.
        static readonly Dictionary<object, Func<object, object[], object>> lifecycle =
            new Dictionary<object, Func<object, object[], object>>(new Identity());

        sealed class Identity : IEqualityComparer<object>
        {
            public new bool Equals(object a, object b) => ReferenceEquals(a, b);
            public int GetHashCode(object value) => RuntimeHelpers.GetHashCode(value);
        }

        // Registers a converted lifecycle method: when the lifecycle finds exactly this prototype function, the
        // component's method runs directly. An instance or subclass that replaces the function keeps the host call.
        static void Lifecycle(Profile host, string uuid, string method, Func<object, object[], object> call)
        {
            var script = host.ComponentScript(uuid);
            if (script == null) return;
            object function = V.Index(V.Index(script.Class, "prototype"), method);
            if (V.IsCallable(function)) lifecycle[function] = call;
        }

        // A class that left the host has no prototype methods: the lifecycle calls its component by method name.
        static void Own(Profile host, string uuid, string method, Func<Component, object[], object> call)
        {
            var kind = OwnKind(host, uuid);
            if (kind == null) return;
            (kind.Own ?? (kind.Own = new Dictionary<string, Func<Component, object[], object>>(StringComparer.Ordinal)))[method] = call;
        }

        static void OwnConstructor(Profile host, string uuid, Action<Component> construct)
        {
            var kind = OwnKind(host, uuid);
            if (kind != null) kind.Construct = construct;
        }

        // Constructor writes on fields the source object keeps, by the class's prototype. They are made as the object
        // is constructed, attached or not: a prefab template is never attached, and its clones copy what it holds.
        static readonly Dictionary<object, Action<object>> sourceConstructs = new Dictionary<object, Action<object>>(new Identity());

        static void SourceConstructor(Profile host, string uuid, Action<object> write)
        {
            var script = host.ComponentScript(uuid);
            if (script == null) { Debug.LogError("GREA native constructor: source class missing " + uuid); return; }
            sourceConstructs[(object)V.Index(script.Class, "prototype")] = write;
        }

        static Kind OwnKind(Profile host, string uuid)
        {
            var script = host.ComponentScript(uuid);
            if (script != null && kinds.TryGetValue(script, out var kind)) return kind;
            Debug.LogError("GREA native component without its class: " + uuid + " has no installed field owner");
            return null;
        }

        internal static Func<Component, object[], object> Owned(object script, string method) =>
            script != null && kinds.TryGetValue(script, out var kind) && kind.Own != null && kind.Own.TryGetValue(method, out var call) ? call : null;

        internal static bool Lifecycle(object function, object self, object[] args, out object value)
        {
            value = null;
            if (function == null || !lifecycle.TryGetValue(function, out var call)) return false;
            value = call(self, args);
            return true;
        }
        // The source object a component owns the fields of: `this` of a converted method, seen from the source.
        static readonly ConditionalWeakTable<Component, Record> sources = new ConditionalWeakTable<Component, Record>();
        static readonly Dictionary<object, Kind> kinds = new Dictionary<object, Kind>();
        static readonly HashSet<string> reported = new HashSet<string>(StringComparer.Ordinal);

        // Classes whose accessors are installed, and fields a value of another type had to leave on the source object.
        public static readonly List<string> Installed = new List<string>();
        public static readonly List<string> Detachments = new List<string>();

        static Owner Of(Record record) => owners.GetValue(record, _ => new Owner());

        static object Arg(object[] args, int index) => index < args.Length ? args[index] : V.Undefined;
        // The arguments from index on: a rest parameter's elements.
        static object[] Rest(object[] args, int index) => index < args.Length ? args[index..] : System.Array.Empty<object>();

        // Prototype methods of classes that left the host, as the shared functions their code reads ("uuid.name").
        static readonly Dictionary<string, object> methodValues = new Dictionary<string, object>();
        static void MethodValue(string uuid, string name, int length, Func<object, object[], object> call) =>
            methodValues[uuid + "." + name] = V.HostFunction(length, (self, args) => call(self, args));
        // A method serialized data calls by name (a button handler, an animation event) on a class that left the
        // host: its shared function on the prototype, where the engine looks it up.
        static void Dispatched(string uuid, string name)
        {
            // A missing entry is reported, not thrown: Install goes on to wire every other class.
            if (!methodValues.TryGetValue(uuid + "." + name, out var shared)) Debug.LogError("GREA native shared function missing: " + uuid + "." + name);
            else if (prototypes.TryGetValue(uuid, out var prototype)) V.WriteProperty(prototype, name, shared);
            else Debug.LogError("GREA native class missing for a serialized call: " + uuid + "." + name);
        }

        // The component a forwarded method runs on: the one that owns the receiver's fields.
        static T Native<T>(object self, string method) where T : Component
        {
            if (self is Record record && owners.TryGetValue(record, out var owner) && owner.Native is T native) return native;
            // A member of null or undefined throws before any method is found, as the source call does.
            if (V.IsNullish(self))
                throw V.ThrowError("TypeError", "Cannot read properties of " + V.ToStringValue(self) + " (reading '" + method.Substring(method.LastIndexOf('.') + 1) + "')");
            throw new InvalidOperationException("GREA native method " + method + " has no component for its receiver");
        }

        static bool prepared;

        // The services and plain-class forwards, set before the source package runs.
        internal static void Prepare()
        {
            if (prepared) return;
            prepared = true;
@@PREPARE@@
        }

        internal static void Install(Profile host)
        {
            Prepare();
@@INSTALL@@
        }
@@NODES@@
        static void Class<T>(Profile host, string uuid, string name, Action<Kind> fields) where T : Component
        {
            var script = host.ComponentScript(uuid);
            if (script == null) { Debug.LogError("GREA native field owner: source class missing " + name + " " + uuid); return; }
            var kind = new Kind { Name = name, Type = typeof(T), Create = go => go.AddComponent<T>() };
            fields(kind);
            try
            {
                var prototype = (Record)V.Index(script.Class, "prototype");
                prototypes[uuid] = prototype;
                foreach (var pair in kind.Slots) Define(prototype, pair.Key, pair.Value);
            }
            catch (Exception error)
            {
                // The class keeps its fields on the source object; the component is then a load-time copy.
                Debug.LogError("GREA native field owner: " + name + " kept its own fields: " + error.GetBaseException().Message);
                return;
            }
            kinds[script] = kind;
            Installed.Add(name);
        }

        static void Number<T>(Kind kind, string name, Func<T, double> read, Action<T, double> write) where T : Component =>
            kind.Slots[name] = new Slot {
                Read = c => read((T)c),
                Write = (c, v) => { if (!AsNumber(v, out var d)) return false; write((T)c, d); return true; } };

        // A runtime field the source class never serializes holds any source value; it starts undefined.
        static void Value<T>(Kind kind, string name, Func<T, object> read, Action<T, object> write) where T : Component =>
            kind.Slots[name] = new Slot {
                Read = c => read((T)c),
                Write = (c, v) => { write((T)c, v); return true; },
                Reset = c => write((T)c, V.Undefined) };

        static void Flag<T>(Kind kind, string name, Func<T, bool> read, Action<T, bool> write) where T : Component =>
            kind.Slots[name] = new Slot {
                Read = c => read((T)c),
                Write = (c, v) => { if (!(v is bool b)) return false; write((T)c, b); return true; } };

        static void Text<T>(Kind kind, string name, Func<T, string> read, Action<T, string> write) where T : Component =>
            kind.Slots[name] = new Slot {
                Read = c => read((T)c),
                Write = (c, v) => { if (!(v is string s)) return false; write((T)c, s); return true; } };

        // A node field holds the node's GameObject; the source object reads and writes the source node.
        static void Node<T>(Kind kind, string name, Func<T, GameObject> read, Action<T, GameObject> write) where T : Component =>
            kind.Slots[name] = new Slot {
                Read = c => { var node = read((T)c); return node ? SourceComponentViews.Reference(node) : null; },
                Write = (c, v) => {
                    if (V.IsNullish(v)) { write((T)c, null); return true; }
                    GameObject node;
                    try { node = SourceEngineNodes.NativeNode(v); } catch (Exception) { return false; }
                    write((T)c, node); return true; } };

        // A component field holds the Unity component bound to the source component it names.
        static void Reference<T, R>(Kind kind, string name, Func<T, R> read, Action<T, R> write) where T : Component where R : Component =>
            kind.Slots[name] = new Slot {
                Read = c => { var native = read((T)c); return native ? SourceSceneLifecycle.ComponentValue(native) : null; },
                Write = (c, v) => {
                    if (V.IsNullish(v)) { write((T)c, null); return true; }
                    if (SourceSceneLifecycle.Lookup(v)?.Spec?.native is R native) { write((T)c, native); return true; }
                    return false; } };

        static bool AsNumber(object value, out double number)
        {
            switch (value)
            {
                case double d: number = d; return true;
                case int i: number = i; return true;
                case long l: number = l; return true;
                case float f: number = f; return true;
                case short s: number = s; return true;
                case uint u: number = u; return true;
                default: number = 0; return false;
            }
        }

        static void Define(Record prototype, string name, Slot slot)
        {
            var descriptor = new Record();
            descriptor.Add("get", V.HostFunction(0, (self, args) => Get(self, name, slot)));
            descriptor.Add("set", V.HostFunction(1, (self, args) => { Set(self, name, slot, args.Length > 0 ? args[0] : V.Undefined); return V.Undefined; }));
            descriptor.Add("configurable", true);
            V.InvokeMember((object)V.GlobalValue("Object"), "defineProperty", new object[] { prototype, name, descriptor });
        }

        static object Get(object self, string name, Slot slot)
        {
            if (!(self is Record record)) return V.Undefined;
            var owner = Of(record);
            if (owner.Detached.TryGetValue(name, out var detached)) return detached;
            if (owner.Attached && owner.Assigned.Contains(name))
            {
                // A destroyed component answers with the last value the source object saw.
                if (!owner.Native) return owner.Last.TryGetValue(name, out var last) ? last : V.Undefined;
                var value = slot.Read(owner.Native);
                owner.Last[name] = value;
                return value;
            }
            return owner.Pending.TryGetValue(name, out var pending) ? pending : V.Undefined;
        }

        static void Set(object self, string name, Slot slot, object value)
        {
            if (!(self is Record record)) return;
            var owner = Of(record);
            if (!owner.Attached) { owner.Pending[name] = value; return; }
            owner.Pending.Remove(name);
            if (owner.Native && slot.Write(owner.Native, value))
            {
                owner.Detached.Remove(name);
                owner.Assigned.Add(name);
                owner.Last[name] = value;
                return;
            }
            owner.Detached[name] = value;
            string key = (owner.Native ? owner.Native.GetType().Name : "destroyed") + "." + name;
            if (reported.Add(key))
            {
                Detachments.Add(key);
                Debug.LogWarning("GREA native field owner: " + key + " received a value the component cannot hold; the source object keeps it");
            }
        }

        // Binds a constructed source object to its component, creating one for objects added at runtime.
        internal static Component Attach(Record value, object script, GameObject node, Component stored, HashSet<string> serialized)
        {
            if (value == null || script == null || !kinds.TryGetValue(script, out var kind)) return null;
            Component native = stored != null && kind.Type.IsInstanceOfType(stored) ? stored : node ? kind.Create(node) : null;
            if (native == null) return null;
            var owner = Of(value);
            owner.Native = native;
            owner.Attached = true;
            sources.AddOrUpdate(native, value);
            foreach (var slot in kind.Slots.Values) slot.Reset?.Invoke(native);
            // Serialized fields are restored from the component next; constructor values cover the rest.
            foreach (var pair in new List<KeyValuePair<string, object>>(owner.Pending))
                if (!serialized.Contains(pair.Key) && kind.Slots.TryGetValue(pair.Key, out var slot))
                    Set(value, pair.Key, slot, pair.Value);
            // Base constructors wrote first (the pending values above); the class's own constructor writes follow.
            var construct = owner.Construct;
            owner.Construct = null;
            construct?.Invoke(native);
            kind.Construct?.Invoke(native);
            // From here the component holds every field, including those converted C# writes directly.
            foreach (var name in kind.Slots.Keys) owner.Assigned.Add(name);
            return native;
        }

        // A converted constructor: the base call exactly as compiled, `null !== e && e.apply(this, arguments) || this`
        // with e the base __extends made the constructor's prototype; then the writes on fields the source object keeps;
        // then the component's writes once it attaches.
        static object Construct(object self, object[] args, object function, Action<Component> construct)
        {
            object @base = V.CallFunction(V.Index((object)V.GlobalValue("Object"), "getPrototypeOf"), V.Undefined, function);
            object instance = self;
            if (@base != null)
            {
                object result = V.InvokeMember(@base, "apply", new object[] { self, V.Arguments(args) });
                if (V.Truth(result)) instance = result;
            }
            if (!(instance is Record record)) throw new InvalidOperationException("GREA native constructor produced no source object");
            if (sourceConstructs.Count > 0 && sourceConstructs.TryGetValue((object)V.Index(function, "prototype"), out Action<object> write)) write(record);
            if (construct == null) return instance;
            var owner = Of(record);
            if (owner.Attached && owner.Native) construct(owner.Native);
            else owner.Construct += construct;
            return instance;
        }
    }
}
'''


# Engine node operations for converted methods, carried out on the source node so its events and state stay exact.
HOST_NODES = '''
        sealed class HostNodes : Components.ISourceNodes
        {
            static readonly string[] names = { "width", "height", "scale", "opacity", "x", "y", "angle" };
            static object Node(GameObject node) => SourceEngineNodes.BindNode(node);
            public double Get(GameObject node, Components.SourceNodeValue value) => V.ToNumber(V.Index(Node(node), names[(int)value]));
            public void Set(GameObject node, Components.SourceNodeValue value, double number) => V.WriteProperty(Node(node), names[(int)value], number);
            public void SetScale(GameObject node, double scale) => V.InvokeMember(Node(node), "setScale", new object[] { scale });
            public void SetScale(GameObject node, double x, double y) => V.InvokeMember(Node(node), "setScale", new object[] { x, y });
            public void SetSize(GameObject node, double width, double height) => V.InvokeMember(Node(node), "setContentSize", new object[] { width, height });
            public bool Active(GameObject node) => V.Truth(V.Index(Node(node), "active"));
            public void SetActive(GameObject node, bool active) => V.WriteProperty(Node(node), "active", active);
            static object Label(UnityEngine.UI.Graphic label) =>
                SourceSceneLifecycle.ComponentValue(label) ?? throw V.ThrowError("TypeError", "Label has no source component");
            public string Text(UnityEngine.UI.Graphic label) => V.ToStringValue(V.Index(Label(label), "string"));
            public void SetText(UnityEngine.UI.Graphic label, string text) => V.WriteProperty(Label(label), "string", text);
            static object View => V.Index((object)V.GlobalValue("cc"), "view");
            static object Visible => V.InvokeMember(View, "getVisibleSize", Array.Empty<object>());
            public double VisibleWidth() => V.ToNumber(V.Index(Visible, "width"));
            public double VisibleHeight() => V.ToNumber(V.Index(Visible, "height"));
            public object SourceNode(GameObject node) => Node(node);
            public object Class(string uuid) => prototypes.TryGetValue(uuid, out var prototype)
                ? (object)V.Index(prototype, "constructor") : throw new InvalidOperationException("GREA native class not installed: " + uuid);
            public object BasePrototype(string uuid) => prototypes.TryGetValue(uuid, out var prototype)
                ? V.CallFunction(V.Index((object)V.GlobalValue("Object"), "getPrototypeOf"), V.Undefined, prototype)
                : throw new InvalidOperationException("GREA native class not installed: " + uuid);
            public object Method(string uuid, string name) => methodValues.TryGetValue(uuid + "." + name, out var shared) ? shared
                : prototypes.TryGetValue(uuid, out var prototype) ? (object)V.Index(prototype, name)
                : throw new InvalidOperationException("GREA native class not installed: " + uuid);
            public object Self(Component component) => component && sources.TryGetValue(component, out var record) ? record
                : throw new InvalidOperationException("GREA native component has no source object: " + component);
            // What the source class reads from a reference field holding this Unity object (see Node and Reference).
            public object Held(UnityEngine.Object target) => target is GameObject node ? (node ? SourceComponentViews.Reference(node) : null)
                : target is Component component ? (component ? SourceSceneLifecycle.ComponentValue(component) : null) : null;
        }
'''


def source_owners(project, source=None, span=None):
    """The native owners the plan stage produced, or None. ``source`` keeps those of one script: the host runs only the
    start-up script, and a byte offset names a function of its own script alone. ``span`` narrows a file that packs
    that script together with the engine to the script's own bytes."""
    receipt = project / NATIVE_OWNERS
    if not receipt.is_file():
        return None
    owners = json.loads(receipt.read_bytes())
    def runs(entry):
        return ((source is None or entry.get('sourceSha256') in (None, source))
                and (span is None or all(span[0] <= m['marker'] < span[1] for m in entry.get('methods', []))))
    return dict(owners, classes=[entry for entry in owners['classes'] if runs(entry)])


def emit(writes, project, host, source=None, span=None):
    """Write the glue for the native owners of one script; returns their receipt or None."""
    owners = source_owners(project, source, span)
    if owners is None:
        return None
    install = []
    for entry in owners['classes']:
        if entry.get('kind') == 'record':
            # A plain class has no component; only its method forwards are installed.
            continue
        component = 'Components.' + entry['className']
        lines = []
        for field in entry['fields']:
            if field['storage'] == 'source':
                # The source object keeps it: no slot on the prototype.
                continue
            member = field['csName']
            slot = SLOTS.get(field['storage'])
            generic = f'{slot}<{component}>' if slot else f'Reference<{component}, {field["storage"]}>'
            lines.append(f'                {generic}(k, {json.dumps(field["name"])}, '
                         f'c => c.{member}, (c, v) => c.{member} = v);')
        install.append(f'            Class<{component}>(host, {json.dumps(entry["uuid"])}, {json.dumps(entry["script"])}, k =>\n'
                       '            {\n' + '\n'.join(lines) + '\n            });')
    from .native_methods import glue
    records = []
    forwards = glue(owners['classes'], 'Components', records)
    nodes, prepare = '', []
    if forwards or records:
        prepare.append('            Components.SourceNodes.Current = new HostNodes();')
        from .native_methods import uses_services
        if uses_services(owners['classes']):
            prepare.append('            Components.SourceServices.Current = new global::Grea.SourceHostServices();')
        prepare += records
        install += forwards
        nodes = HOST_NODES
    body = TEMPLATE
    for key, value in (('NODES', nodes), ('NAMESPACE', host['namespace']), ('ADAPTER', host['valueAdapter']),
                       ('PROFILE', host['targetClass']), ('COMPONENTS', NATIVE_NAMESPACE),
                       ('PREPARE', '\n'.join(prepare)), ('INSTALL', '\n'.join(install))):
        body = body.replace('@@' + key + '@@', value)
    writes[GLUE] = body.encode()
    return owners
