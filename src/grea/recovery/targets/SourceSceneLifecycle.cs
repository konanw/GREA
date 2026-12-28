using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using UnityEngine;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using SourceFunction = @@NAMESPACE@@.@@ADAPTER@@Function;
using Values = @@NAMESPACE@@.@@ADAPTER@@Array;
using Profile = @@NAMESPACE@@.@@PROFILE@@;
using Binding = Grea.RecoveredSourceNode.Binding;

namespace Grea
{
    public static partial class SourceSceneLifecycle
    {
        // Implemented by the generated native field owners when source classes own their fields in components.
        static partial void InstallNativeFields(Profile profile);
        // Before the source package runs: what converted code needs without registered classes (its services and
        // plain-class forwards), since module code may call a plain class's methods while it loads.
        static partial void PrepareNativeFields();
        static partial void AttachNativeFields(Entry entry);
        // A lifecycle method converted to C#: called on its component directly, not through the host function.
        static partial void NativeLifecycle(object function, object self, object[] args, ref bool handled, ref object value);
        // A source class whose members all moved to its component: the lifecycle method that component owns.
        static partial void OwnLifecycle(Entry entry, string method, ref Func<Component, object[], object> call);
        internal sealed class Entry
        {
            internal RecoveredSourceNode Owner;
            internal Binding Spec;
            internal Profile.Script Script;
            internal string NativeKind;
            internal UnityEngine.Object ScriptStorage;
            internal Record Value;
            internal int Order;
            internal bool Preloaded, Loaded, Enabled, Started, DestroyQueued, Destroyed;
            internal int Activation;
            internal HashSet<string> Errors;
            internal bool Active => !Destroyed && !DestroyQueued && Owner && Owner.gameObject.activeInHierarchy;
        }

        static readonly Dictionary<RecoveredSourceNode,List<Entry>> byNode = new Dictionary<RecoveredSourceNode,List<Entry>>();
        static readonly System.Runtime.CompilerServices.ConditionalWeakTable<GameObject,Values> componentLists =
            new System.Runtime.CompilerServices.ConditionalWeakTable<GameObject,Values>();
        internal static Values ComponentList(GameObject go) => componentLists.GetOrCreateValue(go);
        static readonly Dictionary<Record,Entry> byValue = new Dictionary<Record,Entry>();
        // Unity copies Binding.type when cloning a node. Keep transient constructor identities
        // for this source runtime so cloned components resolve the same JS class.
        static readonly Dictionary<string,Profile.Script> runtimeClasses = new Dictionary<string,Profile.Script>();
        // Source code can extend a native prototype after its instances were allocated.
        static readonly List<Entry> lifecycle = new List<Entry>();
        static readonly List<Entry> canvases = new List<Entry>();
        static readonly List<Entry> destroying = new List<Entry>();
        static readonly object[] empty = Array.Empty<object>();
        static bool activating, dirty;
        static int sequence;
        internal static GameObject Scene { get; private set; }
        public static event Action<string,string,string> Callback;
        internal static Action<Entry> CollisionAttached;
        internal static Entry Lookup(object value) => value is Record r && byValue.TryGetValue(r, out var e) ? e : null;

        // The source component bound to a Unity component, or null when its node has none (yet).
        internal static object ComponentValue(Component native)
        {
            // A label renders on an unmarked child of its source node (`Text` under the label node): the entry is the
            // nearest marked ancestor's.
            var node = native ? native.GetComponentInParent<RecoveredSourceNode>(true) : null;
            if (node && byNode.TryGetValue(node, out var entries))
            {
                foreach (var entry in entries)
                    if (!entry.Destroyed && ReferenceEquals(entry.Spec?.native, native)) return entry.Value;
                // A node holds at most one label renderer; a reference to one of its graphics names that label, as the
                // import resolves label references by their node.
                if (native is UnityEngine.UI.Graphic && node.gameObject == native.gameObject)
                    foreach (var entry in entries)
                        if (!entry.Destroyed && CreatorComponentState.IsLabel(entry.NativeKind)) return entry.Value;
            }
            return null;
        }

        internal static void TintLabels(RecoveredSourceNode node, Color32 color)
        {
            if (!byNode.TryGetValue(node,out var entries)) return;
            foreach (var entry in entries)
                if (CreatorComponentState.IsLabel(entry.NativeKind) && entry.Spec.native is UnityEngine.UI.Graphic label && label)
                    label.color = color;
        }

        static Profile host;

        internal static void Install(Profile runtime, bool creator38, bool usesResolutionPolicies)
        {
            host = runtime;
            CollisionAttached = null;
            byNode.Clear(); byValue.Clear(); lifecycle.Clear(); canvases.Clear(); runtimeClasses.Clear();
            Scene = null; activating = dirty = false; sequence = 0; destroying.Clear(); SourceComponentTimers.Clear(); SourceComponentTimers.TimeScale = 1;
            SourceEngineNodes.IsPresentationChild = go =>
                go.TryGetComponent<NativeInputBlockerChild>(out _) ||
                (go.TryGetComponent<NativeInputBlockerSurface>(out var surface) && surface.FollowsControl) ||
                (go.transform.parent && go.transform.parent.GetComponent<RecoveredSourceNode>()
                 && !go.GetComponent<RecoveredSourceNode>() && !SourceEngineNodes.HasBoundNode(go));
            Creator24SortRoot.IsPresentationChild = SourceEngineNodes.IsPresentationChild;
            SourceEngineNodes.ImportedId = go => go.GetComponent<RecoveredSourceNode>()?.nodeUuid;
            SourceEngineNodes.ParentSettled = () => { if (dirty) Reconcile(); };
            SourceEngineNodes.AttachClonedComponents = AttachClone;
            SourceEngineNodes.ReleaseComponents = Release;
            SourceEngineNodes.Destroying = root => {
                foreach (var node in Walk(root.transform))
                    if (byNode.TryGetValue(node, out var entries))
                        foreach (var e in entries.ToArray()) QueueDestroy(e);
            };
            Application.quitting -= Shutdown;
            Application.quitting += Shutdown;
            SourceComponentViews.Install(creator38, usesResolutionPolicies);
            CreatorComponentTypes.CaptureNativeCallbacks();
            InstallDrawEvents();
            PrepareNativeFields();
        }

        sealed class BeforeDraw { }
        sealed class AfterDraw { }

        static void InstallDrawEvents()
        {
            var loop = UnityEngine.LowLevel.PlayerLoop.GetCurrentPlayerLoop();
            int i = Array.FindIndex(loop.subSystemList, phase => phase.type == typeof(UnityEngine.PlayerLoop.PostLateUpdate));
            var phase = loop.subSystemList[i];
            var systems = phase.subSystemList.ToList();
            systems.RemoveAll(system => system.type == typeof(BeforeDraw) || system.type == typeof(AfterDraw));
            int before = systems.FindIndex(system => system.type == typeof(UnityEngine.PlayerLoop.PostLateUpdate.PlayerUpdateCanvases));
            systems.Insert(before, new UnityEngine.LowLevel.PlayerLoopSystem {
                type = typeof(BeforeDraw), updateDelegate = () => { EmitDraw("director_before_draw"); CreatorCustomGraphic.DrawFrame(); }
            });
            int after = systems.FindIndex(system => system.type == typeof(UnityEngine.PlayerLoop.PostLateUpdate.FinishFrameRendering));
            systems.Insert(after + 1, new UnityEngine.LowLevel.PlayerLoopSystem {
                type = typeof(AfterDraw), updateDelegate = () => EmitDraw("director_after_draw")
            });
            phase.subSystemList = systems.ToArray();
            loop.subSystemList[i] = phase;
            UnityEngine.LowLevel.PlayerLoop.SetPlayerLoop(loop);
        }

        static void EmitDraw(string evt)
        {
            if (Scene && host != null) host.EmitDirector(evt, CreatorComponentTypes.Is38 ? V.Undefined : (object)(double)Time.deltaTime);
        }

        static IEnumerable<RecoveredSourceNode> Walk(Transform root)
        {
            var node = root.GetComponent<RecoveredSourceNode>();
            if (node) yield return node;
            foreach (Transform child in root)
                foreach (var nested in Walk(child)) yield return nested;
        }

        static Entry Allocate(RecoveredSourceNode node, Binding spec)
        {
            if (!runtimeClasses.TryGetValue(spec.type, out var script))
                script = host.ComponentScript(spec.type);
            var entry = new Entry { Owner = node, Spec = spec, Script = script };
            if (script == null && !spec.type.Contains(".")) {
                Debug.LogError("GREA source component class missing " + spec.id + " uuid=" + spec.type);
                return null;
            }
            var cls = script?.Class;
            Record value;
            if (cls != null) {
                InstallNativeFields(host);
                value = (Record)V.Construct(cls, empty);
                if (script != null && script.Attributes.TryGetValue("executionOrder", out var order))
                    int.TryParse(order, out entry.Order);
            } else {
                var name = CreatorComponentTypes.Name(spec.type);
                value = name != null ? CreatorComponentTypes.Construct(name) : SourceComponentViews.Create(spec.type);
            }
            entry.NativeKind=cls!=null ? CreatorComponentTypes.NativeBase(cls) : CreatorComponentTypes.Name(spec.type);
            entry.ScriptStorage=spec.native;
            entry.Value = value;
            if (cls != null) AttachNativeFields(entry);
            byValue.Add(value, entry);
            byNode[node].Add(entry);
            ComponentList(node.gameObject).Add(value);
            V.WriteProperty(value, "node", SourceEngineNodes.BindNode(node.gameObject));
            V.WriteProperty(value, "_enabled", spec.enabled);
            if (entry.NativeKind=="cc.Canvas") canvases.Add(entry);
            if (cls != null || entry.NativeKind != null) lifecycle.Add(entry);
            if (entry.NativeKind != null && !CreatorComponentTypes.Is38) CreatorCamera24.Queue(node.gameObject);
            return entry;
        }

        internal static void Prepare(RecoveredSourceScene scene)
        {
            Scene = scene.gameObject;
            CreatorCanvasProjection.Attach(scene.transform);
            Attach(scene.gameObject);
        }

        internal static void Attach38(GameObject root)
        {
            var sourceScene = root.GetComponent<RecoveredSourceScene>();
            if (sourceScene) {
                Scene = root;
                var id = sourceScene.sourceId ?? "";
                SourceEngineNodes.EnterSourceScene(SourceEngineNodes.BindScene(root), id.Substring(id.IndexOf(':') + 1));
            } else if (!Scene) Scene = root;
            Attach(root);
            Reconcile();
        }

        internal static void PrepareDynamic38(GameObject root)
        {
            CreatorCanvasProjection.Attach(root.transform);
            Attach(root);
        }

        internal static void ActivateDynamic38(GameObject root)
        {
            Scene = root;
            Reconcile();
        }

        internal static void FlushDestroyedComponents()
        {
            var pending = destroying.ToArray();
            destroying.Clear();
            foreach (var e in pending) Destroy(e);
        }

        internal static void Activate(RecoveredSourceScene scene)
        {
            activating = true;
            try { scene.gameObject.SetActive(true); }
            finally { activating = false; }
            Reconcile();
            var instances = lifecycle.Where(e => e.Owner && e.Owner.gameObject.scene == scene.gameObject.scene).ToArray();
            Debug.Log("GREA source components scene=" + scene.sourceId + " instances=" + instances.Length
                + " loaded=" + instances.Count(e => e.Loaded) + " enabled=" + instances.Count(e => e.Enabled));
        }

        static void AttachClone(GameObject source,GameObject copy)
        {
            if (!source) { Attach(copy); return; }
            var origins=new Dictionary<RecoveredSourceNode,RecoveredSourceNode>();
            void Pair(Transform from,Transform to) {
                var original=from.GetComponent<RecoveredSourceNode>();
                var clone=to.GetComponent<RecoveredSourceNode>();
                if (original && clone) origins.Add(clone,original);
                for (int i=0;i<from.childCount;i++) Pair(from.GetChild(i),to.GetChild(i));
            }
            Pair(source.transform,copy.transform);
            Attach(copy,origins);
        }

        internal static void Attach(GameObject root) => Attach(root,null);

        static void Attach(GameObject root, Dictionary<RecoveredSourceNode,RecoveredSourceNode> origins)
        {
            var local = new Dictionary<string,object>(StringComparer.Ordinal);
            var added = new List<Entry>();
            var counterparts = origins == null ? null : new Dictionary<Entry,Entry>();
            var copies = origins == null ? null : new Dictionary<object,object>();
            foreach (var node in Walk(root.transform)) {
                // Unity saves a Prefab root under its asset filename. Restore the
                // source node name before allocating source components, but do
                // not overwrite names changed on an already-live cloned node.
                if (!byNode.ContainsKey(node) && node.sourceNameKnown && (origins == null || !origins.ContainsKey(node)))
                    node.gameObject.name = node.sourceName ?? "";
                if (!String.IsNullOrEmpty(node.sourceId)) local[node.sourceId] = SourceEngineNodes.BindNode(node.gameObject);
                if (!byNode.TryGetValue(node, out var components)) {
                    byNode.Add(node, components = new List<Entry>());
                    foreach (var spec in node.components) {
                        try {
                            var entry = Allocate(node, spec);
                            if (entry != null) added.Add(entry);
                        } catch (Exception ex) { Debug.LogError("GREA source component construct " + spec.id + " " + ex.GetBaseException().Message); }
                    }
                }
                foreach (var e in components) local[e.Spec.id] = e.Value;
                if (origins != null && origins.TryGetValue(node,out var original)) {
                    copies[SourceEngineNodes.BindNode(original.gameObject)] = SourceEngineNodes.BindNode(node.gameObject);
                    if (byNode.TryGetValue(original,out var entries)) foreach (var e in components) {
                        var live=entries.Find(item=>item.Spec.id==e.Spec.id);
                        if (live==null) continue;
                        counterparts[e]=live;
                        copies[live.Value]=e.Value;
                    }
                }
            }
            foreach (var e in added) {
                try {
                    Entry live=null;
                    if (counterparts!=null && counterparts.TryGetValue(e,out live)) {
                        e.Spec.enabled=V.Truth((object)V.Index(live.Value,"_enabled"));
                        V.WriteProperty(e.Value,"_enabled",e.Spec.enabled);
                    }
                    if (e.Script == null || e.NativeKind!=null) SourceComponentViews.Initialize(e, local);
                    if (live!=null) CreatorComponentState.CloneFields(live,e,copies);
                    if (e.Script != null) foreach (var field in e.Spec.fields ?? Array.Empty<RecoveredSourceNode.Field>()) {
                        try {
                            object restored;
                            if (live==null) restored=Restore(field,ReadField(e.ScriptStorage,field.storage),local);
                            else {
                                string property=CreatorAuthored.InheritedProperty(live.NativeKind,field.name) ?? field.name;
                                restored=SourceEngineNodes.CloneSerializedValue((object)V.Index(live.Value,property),copies);
                            }
                            V.WriteProperty(e.Value, field.name, restored);
                            CreatorComponentState.RestoreInherited(e,field.name,restored);
                        } catch (Exception ex) { Error(e, "deserialize." + field.name, ex); }
                    }
                } catch (Exception ex) { Error(e, "deserialize", ex); }
            }
        }

        static object ReadField(object target, string name)
        {
            var field = target?.GetType().GetField(name, BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
            if (field == null) throw new MissingFieldException(target?.GetType().Name, name);
            return field.GetValue(target);
        }

        static object Restore(RecoveredSourceNode.Field field, object saved, Dictionary<string,object> local)
        {
            if (field.mode == "snapshot-json" && saved is string json)
                return CreatorFieldSnapshots.Restore(field.kind, json, (kind, id) => Scalar(kind, id, null, local), host);
            if (field.kind != "array") return Scalar(field.kind, field.reference, saved, local);
            var result = new Values();
            var array=saved as Array;
            // A Unity object field can be absent when its UUID is provided by the runtime asset index.
            int count=Math.Max(array?.Length ?? 0,field.references?.Length ?? 0);
            for (int i = 0; i < count; ++i) {
                var item = array!=null && i<array.Length ? array.GetValue(i) : null;
                if (field.elementKind == "record" && item != null) {
                    var record = new Record();
                    foreach (var leaf in field.leaves.Where(leaf => leaf.index == i))
                        record.Add(leaf.name, Scalar(leaf.kind, leaf.reference, ReadField(item, leaf.storage), local));
                    result.Add(record);
                } else {
                    var id = field.references != null && i < field.references.Length ? field.references[i] : null;
                    result.Add(Scalar(field.elementKind, id, item, local));
                }
            }
            return result;
        }

        static object Scalar(string kind, string id, object saved, Dictionary<string,object> local)
        {
            if (!String.IsNullOrEmpty(id) && local.TryGetValue(id, out var instance)) return instance;
            if (!String.IsNullOrEmpty(id) && id.IndexOf('#')<0) {
                int colon=id.IndexOf(':');
                if(colon>0) {
                    var resolved=CreatorAssetPackages.SerializedAsset(id.Substring(0,colon),id.Substring(colon+1));
                    if(resolved!=null)return resolved;
                }
            }
            if (saved is UnityEngine.Object asset && asset) return SourceComponentViews.Reference(asset);
            if (saved is UnityEngine.Object) return null;
            if (saved is Color32 color) return SourceComponentViews.ColorValue(color);
            if (saved is Color rgba) return SourceComponentViews.ColorValue(rgba);
            if (saved is Vector2 xy) return SourceComponentViews.Factory("v2", xy.x, xy.y);
            if (saved is Vector3 xyz) return SourceComponentViews.Factory("v3", xyz.x, xyz.y, xyz.z);
            if (saved is float number) return (double)number;
            return saved;
        }

        internal static object Components(GameObject go, object type, bool children, bool all)
        {
            var found = new Values();
            var nativeType = type is string ? CreatorComponentTypes.Name(type) : null;
            object queriedClass = nativeType == null ? null : CreatorComponentTypes.Class(nativeType);
            var own = go.GetComponent<RecoveredSourceNode>();
            var nodes = children ? Walk(go.transform) : own ? new[] {own} : Array.Empty<RecoveredSourceNode>();
            foreach (var node in nodes) {
                if (children && !all && node.gameObject == go) continue;
                if (!componentLists.TryGetValue(node.gameObject, out var components)) continue;
                // Creator searches the live node array. A script can detach a
                // queued component from it before its deferred destruction.
                foreach (object value in components) {
                    var e = Lookup(value);
                    if (e == null || e.Destroyed) continue;
                    bool match = type is string s ? s == e.Spec.type || s == e.Script?.ClassName || "cc." + s == e.Spec.type || (queriedClass!=null && V.InstanceOf(e.Value,queriedClass))
                        : V.IsCallable(type) && V.InstanceOf(e.Value, type);
                    if (!match) continue;
                    if (!all) return e.Value;
                    found.Add(e.Value);
                }
            }
            return all ? (object)found : null;
        }

        internal static object Add(GameObject go, object type)
        {
            var script = host.Scripts.FirstOrDefault(s => s.Uuid != null &&
                (ReferenceEquals(s.Class,type) || type is string name && (name == s.ClassName || name == s.Uuid)));
            var spec = SourceComponentViews.DynamicBinding(go, type, script);
            if (spec == null) {
                object cls = type is string ? V.InvokeMember((object)V.Index((object)V.GlobalValue("cc"),"js"),"getClassByName",new[]{type}) : type;
                object component = V.Index((object)V.GlobalValue("cc"),"Component");
                if (!V.IsCallable(cls) || !V.InstanceOf((object)V.Index(cls,"prototype"),component)) return null;
                string key = runtimeClasses.FirstOrDefault(pair => ReferenceEquals(pair.Value.Class,cls)).Key;
                if (key == null) {
                    key = "runtime-class:" + runtimeClasses.Count;
                    runtimeClasses.Add(key, host.Scripts.FirstOrDefault(item => ReferenceEquals(item.Class,cls))
                        ?? new Profile.Script { Class=cls, ClassName=host.ClassNameOf(cls) });
                }
                spec = new Binding { type=key, enabled=true, fields=Array.Empty<RecoveredSourceNode.Field>() };
            }
            var node = SourceComponentViews.Marker(go);
            if (!byNode.ContainsKey(node)) byNode.Add(node, new List<Entry>());
            spec.id = "runtime:" + (++sequence);
            var entry = Allocate(node, spec);
            var list = new List<Binding>(node.components) { spec };
            node.components = list.ToArray();
            if (entry.Script == null || entry.NativeKind!=null) SourceComponentViews.Initialize(entry, new Dictionary<string,object>());
            Reconcile();
            return entry.Value;
        }

        // Where in the converted code it happened: a C# failure such as a null reference says nothing by itself.
        static string Place(Exception error)
        {
            var lines = (error.StackTrace ?? "").Split('\n').Select(line => line.Trim())
                .Where(line => line.StartsWith("at ", StringComparison.Ordinal) && !line.Contains("System.") && !line.Contains("CallSite"))
                .Take(3).Select(line => line.Substring(3).Split(new[] { " (at ", " [0x" }, StringSplitOptions.None)[0]);
            return string.Join(" < ", lines);
        }

        static void Error(Entry e, string method, Exception error)
        {
            error = error.GetBaseException();
            string message = error.Message;
            if (e.Errors != null && e.Errors.Contains(method + " " + message)) return;
            Error(e, method, message, Place(error));
        }

        static void Error(Entry e, string method, string message, string place = "")
        {
            if (e.Errors == null) e.Errors = new HashSet<string>();
            if (e.Errors.Add(method + " " + message))
                Debug.LogError("GREA source lifecycle " + e.Spec.id + " " + (e.Script?.ClassName ?? e.Spec.type) + "." + method + " " + message + (place.Length > 0 ? " | " + place : ""));
        }

        enum Phase { Preload, Load, Enable, Start, Update, LateUpdate, Disable, Destroy }

        static void Dispatch(Entry entry, Phase phase, object[] arguments)
        {
            string method = phase switch {
                Phase.Preload => "__preload", Phase.Load => "onLoad", Phase.Enable => "onEnable",
                Phase.Start => "start", Phase.Update => "update", Phase.LateUpdate => "lateUpdate",
                Phase.Disable => "onDisable", Phase.Destroy => "onDestroy",
                _ => throw new ArgumentOutOfRangeException(nameof(phase))
            };
            Call(entry, method, arguments);
        }

        static void Call(Entry e, string method, object[] args)
        {
            try {
                Func<Component, object[], object> own = null;
                OwnLifecycle(e, method, ref own);
                var component = own != null ? e.Spec?.native as Component : null;
                object fn = own != null ? null : V.Index(e.Value, method);
                if (own != null && !component) { Error(e, method, "GREA native component missing for a class that left the host"); return; }
                if (own == null && !V.IsCallable(fn)) return;
                if (e.Script == null && e.NativeKind != null && CreatorComponentTypes.UsesNativeCallback(e.NativeKind,method,fn)) return;
                Callback?.Invoke(e.Spec.id, e.Script?.ClassName ?? e.Spec.type, method);
                bool handled = own != null;
                object value = handled ? own(component, args) : null;
                if (!handled) NativeLifecycle(fn, e.Value, args, ref handled, ref value);
                if (!handled) value = new SourceFunction.CallbackBinding(fn).Invoke(e.Value, args);
                if (value is Record promise && V.InstanceOf(promise, (object)V.GlobalValue("Promise"))) {
                    V.PromiseThen(promise, V.Undefined, V.HostFunction(1, (r,a) => {
                        Error(e, method, V.DescribeThrown(a[0])); return V.Undefined;
                    }));
                }
            } catch (Exception ex) { Error(e, method, ex); }
        }

        internal static void SetEnabled(Entry e, bool enabled)
        {
            e.Spec.enabled = enabled;
            V.WriteProperty(e.Value, "_enabled", enabled);
            if (e.Script == null || e.NativeKind!=null) SourceComponentViews.SetNativeEnabled(e, enabled);
            if (e.Script!=null || e.NativeKind!=null) Reconcile();
        }

        internal static void DispatchCollision(RecoveredSourceNode owner, string name, Record other, Record self)
        {
            if (!owner || !byNode.TryGetValue(owner, out var entries)) return;
            var args = new object[] {other, self};
            foreach (var entry in entries.ToArray())
                if (entry.Active) Call(entry, name, args);
        }

        public static void HierarchyChanged(RecoveredSourceNode node)
        {
            if (!byNode.ContainsKey(node)) return;
            if (SourceEngineNodes.ChangingParent) dirty = true;
            else Reconcile();
        }

        static void Flags(Entry e, uint set, uint clear = 0)
        {
            uint flags = V.UInt32((object)V.Index(e.Value, "_objFlags"));
            V.WriteProperty(e.Value, "_objFlags", (flags | set) & ~clear);
        }

        static void ChangeActivation(Entry e,bool enabled)
        {
            e.Enabled = enabled;
            ++e.Activation;
            if (!CreatorComponentTypes.Is38 && e.NativeKind == "cc.Camera")
                CreatorCamera24.SetEnabled(e.Value,enabled);
        }

        static void Reconcile()
        {
            dirty = true;
            if (activating) return;
            activating = true;
            try {
                do {
                    dirty = false;
                    var ordered = lifecycle.OrderBy(e => e.Order).ToArray();
                    var traversal = lifecycle.ToArray();
                    foreach (var canvas in canvases.ToArray()) CreatorComponentState.ActivateCanvas(canvas);
                    foreach (var e in traversal) {
                        if (e.Enabled && (!e.Active || !V.Truth((object)V.Index(e.Value, "_enabled")))) {
                            ChangeActivation(e,false); Dispatch(e, Phase.Disable, empty); Flags(e, 0, 2048);
                        }
                    }
                    foreach (var e in traversal.Where(e => !e.Preloaded && e.Active)) {
                        e.Preloaded = true; Flags(e, 8192); Dispatch(e, Phase.Preload, empty);
                    }
                    foreach (var e in ordered.Where(e => e.Preloaded && !e.Loaded && e.Active)) {
                        e.Loaded = true; Flags(e, 32768); Dispatch(e, Phase.Load, empty); Flags(e, 16384);
                    }
                    foreach (var e in ordered.Where(e => e.Loaded && e.Active && !e.Enabled)) {
                        if (!V.Truth((object)V.Index(e.Value, "_enabled"))) continue;
                        ChangeActivation(e,true); Dispatch(e, Phase.Enable, empty); Flags(e, 2048);
                    }
                } while (dirty);
            } finally { activating = false; }
        }

        internal static void Schedule(Entry owner, object callback, double interval, double repeat, double delay)
        {
            if (!V.IsCallable(callback) || interval < 0) throw V.ThrowError("TypeError", "Invalid component timer");
            // The framework's timers (com.grea.framework): an existing timer of this callback only changes its interval.
            var binding = new SourceFunction.CallbackBinding(callback);
            SourceComponentTimers.Schedule(owner, callback, elapsed => binding.Invoke(owner.Value, elapsed), interval, repeat, delay);
        }

        internal static void Unschedule(Entry owner, object callback = null)
        {
            SourceComponentTimers.Cancel(owner, callback);
        }

        static void AdvanceTimers(double dt)
        {
            // An owner that is not a component was scheduled through the source scheduler and has no enabled state.
            SourceComponentTimers.Advance(dt, owner => !(owner is Entry e) || e.Enabled, (owner, ex) => {
                if (owner is Entry e) Error(e, "schedule", ex);
                else Debug.LogError("GREA source lifecycle scheduler.schedule " + ex.GetBaseException().Message);
            });
        }

        static void StartReady()
        {
            foreach (var e in lifecycle.Where(e => e.Enabled && !e.Started).OrderBy(e => e.Order).ToArray()) {
                if (!e.Enabled || e.Started) continue;
                e.Started = true; Dispatch(e, Phase.Start, empty); Flags(e, 65536);
            }
        }

        internal static void Frame(float delta, Action<float> actions)
        {
            var dt = new object[] { (double)delta };
            host.EmitDirector("director_before_update", dt[0]);
            StartReady();
            StartReady(); // Creator drains components enabled by another component's start.
            var active = lifecycle.Where(e => e.Enabled && e.Started).OrderBy(e => e.Order)
                .Select(e => (entry: e, activation: e.Activation)).ToArray();
            foreach (var item in active)
                if (item.entry.Enabled && item.entry.Activation == item.activation) Dispatch(item.entry, Phase.Update, dt);
            actions(delta);
            AdvanceTimers(delta);
            foreach (var item in active)
                if (item.entry.Enabled && item.entry.Activation == item.activation) Dispatch(item.entry, Phase.LateUpdate, dt);
            StartReady(); // Components first enabled during update start after lateUpdate.
            host.EmitDirector("director_after_update", dt[0]);
            FlushDestroyedComponents();
            SourceEngineNodes.FlushDestroyedNodes();
            V.Tick(Time.unscaledDeltaTime * 1000.0);
            CreatorAssetPackages.AdvanceCompletions();
        }

        internal static bool QueueDestroy(Entry e)
        {
            if (e.DestroyQueued || e.Destroyed) return false;
            e.DestroyQueued = true; Flags(e, 4);
            destroying.Add(e);
            Reconcile();
            return true;
        }

        static void Destroy(Entry e)
        {
            if (e.Destroyed) return;
            e.Destroyed = true;
            if (canvases.Remove(e)) CreatorComponentState.RemoveCanvas(e);
            if (e.Enabled) { ChangeActivation(e,false); Dispatch(e, Phase.Disable, empty); Flags(e, 0, 2048); }
            Unschedule(e);
            var targets = (object)V.Index(e.Value, "__eventTargets") as System.Collections.IList;
            if (targets != null) foreach (object target in targets.Cast<object>().ToArray())
                if (V.IsCallable((object)V.Index(target, "targetOff"))) V.InvokeMember(target, "targetOff", new object[]{e.Value});
            if (e.Loaded) Dispatch(e, Phase.Destroy, empty);
            if (e.NativeKind == "cc.Widget" && e.Spec.native) CreatorWidget.Detach(e.Value);
            Flags(e, 1);
            lifecycle.Remove(e); byValue.Remove(e.Value);
            // As in the engine, a script that still holds a destroyed component finds no node on it.
            V.WriteProperty(e.Value, "node", null);
            if (byNode.TryGetValue(e.Owner, out var entries)) entries.Remove(e);
            if (e.Owner) {
                ComponentList(e.Owner.gameObject).Remove(e.Value);
                e.Owner.components = Array.FindAll(e.Owner.components, spec => !ReferenceEquals(spec, e.Spec));
                if (e.DestroyQueued && e.Spec.native is Component native && native.gameObject == e.Owner.gameObject) {
                    if (e.NativeKind == "cc.LabelOutline" && native is TMPro.TMP_Text)
                        native = native.GetComponent<NativeStaticTextOutline>();
                    if (native && !(native is Transform) && !(native is RecoveredSourceNode)
                        && !Array.Exists(e.Owner.components, spec => spec.native == native)) {
                        // Unity keeps a component another one requires.
                        if (native is UnityEngine.UI.Image && native.TryGetComponent<CreatorSpriteMesh>(out var mesh)) UnityEngine.Object.Destroy(mesh);
                        UnityEngine.Object.Destroy(native);
                    }
                }
            }
        }

        static void DestroyTogether(IEnumerable<Entry> entries)
        {
            // Source onDestroy callbacks can still read native components on nodes being torn down.
            foreach (var e in entries.OrderBy(e => e.Script == null).ToArray()) Destroy(e);
        }

        static void Shutdown()
        {
            // Unity may otherwise destroy the detached node pool before the owning source component.
            foreach (var e in lifecycle.ToArray()) e.DestroyQueued = true;
            Reconcile();
            DestroyTogether(lifecycle);
#if ENABLE_MONO && !UNITY_EDITOR
            // Roslyn's static call sites keep compiled DLR rules alive across an ordinary collection.
            // Release the recovered program after the source onDestroy callbacks, while Mono can still drain them.
            int sites=ReleaseCallSites(typeof(V).Assembly,typeof(V).Namespace);
            sites+=ReleaseCallSites(typeof(SourceSceneLifecycle).Assembly,typeof(SourceSceneLifecycle).Namespace);
            GC.Collect();
            GC.WaitForPendingFinalizers();
            GC.Collect();
            GC.WaitForPendingFinalizers();
            Debug.Log("GREA source shutdown released "+sites+" dynamic call sites");
#endif
        }

#if ENABLE_MONO && !UNITY_EDITOR
        static int ReleaseCallSites(Assembly assembly,string sourceNamespace)
        {
            int released=0;
            foreach (var holder in assembly.GetTypes()) {
                if (!holder.IsNested || holder.ContainsGenericParameters ||
                    !holder.Name.StartsWith("<>o__",StringComparison.Ordinal) ||
                    !(holder.Namespace==sourceNamespace || (holder.Namespace ?? "").StartsWith(sourceNamespace+".",StringComparison.Ordinal)) ||
                    !holder.IsDefined(typeof(System.Runtime.CompilerServices.CompilerGeneratedAttribute),false)) continue;
                foreach (var field in holder.GetFields(BindingFlags.Static|BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.DeclaredOnly)) {
                    if (field.IsInitOnly || !typeof(System.Runtime.CompilerServices.CallSite).IsAssignableFrom(field.FieldType) ||
                        field.GetValue(null)==null) continue;
                    field.SetValue(null,null);
                    released++;
                }
            }
            return released;
        }
#endif

        /// Ends every source component below a node now, not when Unity destroys its objects at the end of the frame.
        public static void Release(GameObject root)
        {
            DestroyTogether(lifecycle.Where(e => e.Owner && e.Owner.transform.IsChildOf(root.transform)).ToArray());
        }

        public static void Remove(RecoveredSourceNode node)
        {
            if (!byNode.TryGetValue(node, out var entries)) return;
            DestroyTogether(entries);
            byNode.Remove(node);
        }
    }
}
