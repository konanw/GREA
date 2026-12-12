using System;
using System.Collections;
using System.Runtime.CompilerServices;
using UnityEngine;
using @@NAMESPACE@@;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using Function = @@NAMESPACE@@.@@ADAPTER@@Function;
using Object = UnityEngine.Object;

namespace Grea
{
    public static partial class SourceEngineNodes
    {
        sealed partial class NativeReference
        {
            internal GameObject Object;
            internal bool Prefab;
            internal GameObject PrefabRoot, OwnedPrefabRoot;
            internal bool HasPrefabRoot;
            internal bool DestroyRequested;
            internal int Flags;
            internal string ExplicitId;
            internal readonly string Id = Guid.NewGuid().ToString();
            internal @@ADAPTER@@Array Children;
            internal bool Scene, ClonedId;
        }

        static readonly ConditionalWeakTable<GameObject, Record> nodes = new ConditionalWeakTable<GameObject, Record>();
        static readonly ConditionalWeakTable<GameObject, Record> prefabs = new ConditionalWeakTable<GameObject, Record>();
        static Record nodePrototype, prefabPrototype;
        static GameObject detached;

        public static Action<GameObject> Cloned, Destroying;
        public static Action<GameObject, GameObject> AttachClonedComponents;
        static Record nodeUIPropertiesPrototype;

        public static void InstallNodeUIProperties()
        {
            nodeUIPropertiesPrototype = new Record();
            Property(nodeUIPropertiesPrototype,"uiTransformComp",r=>{
                object value=V.Index(r,"_uiTransformComp");
                if (!V.Truth(value)) {
                    value=V.InvokeMember((object)V.Index(r,"_node"),"getComponent",new object[]{"cc.UITransform"});
                    V.WriteProperty(r,"_uiTransformComp",value);
                }
                return value;
            },(r,v)=>V.WriteProperty(r,"_uiTransformComp",v));
            Property(nodeUIPropertiesPrototype,"uiComp",r=>V.Index(r,"_uiComp"),(r,v)=>{
                if (V.Truth((object)V.Index(r,"_uiComp")) && V.Truth(v)) {
                    Debug.LogWarning("Creator NodeUIProperties already has a UI renderer (12002)");
                    return;
                }
                V.WriteProperty(r,"_uiComp",v);
            });
            Property(nodeUIPropertiesPrototype,"opacity",r=>V.Index(r,"_opacity"));
            Property(nodeUIPropertiesPrototype,"localOpacity",r=>V.Index(r,"_localOpacity"),(r,v)=>{
                V.WriteProperty(r,"_localOpacity",v);V.WriteProperty(r,"colorDirty",true);
            });
            nodeUIPropertiesPrototype.Add("applyOpacity",V.HostFunction(1,(r,a)=>{
                V.WriteProperty(r,"_opacity",(object)V.Multiply((object)V.Index(r,"_localOpacity"),Arg(a,0)));
                return V.Undefined;
            }));
        }

        static void InitializeNodeProperties(Record node)
        {
            if (nodeUIPropertiesPrototype == null) return;
            node.Add("_uiProps",new Record(nodeUIPropertiesPrototype) {
                {"_uiComp",null}, {"_opacity",1}, {"_localOpacity",1}, {"colorDirty",true},
                {"_uiTransformComp",null}, {"_node",node}
            });
        }

        static Transform Detached
        {
            get
            {
                if (!detached)
                {
                    detached = new GameObject("Detached source nodes");
                    detached.SetActive(false);
                    detached.hideFlags = HideFlags.HideInHierarchy;
                    Object.DontDestroyOnLoad(detached);
                }
                return detached.transform;
            }
        }

        static object Arg(object[] args, int index) => index < args.Length ? args[index] : (object)V.Undefined;
        static NativeReference Reference(object value) => (value as Record)?.Slot as NativeReference;

        public static ArraySegment<byte> VertexBytes(object value)
        {
            if (!(value is @@NAMESPACE@@.@@ADAPTER@@TypedArray view)) throw new ArgumentException("Expected a typed vertex buffer");
            return new ArraySegment<byte>(view.Bytes,view.Offset,view.Length*view.Size);
        }

        public static GameObject NativeNode(object value)
        {
            var reference = Reference(value);
            if (reference == null || reference.Prefab) throw V.ThrowError("TypeError", "Expected a source Node");
            if (!reference.Object) throw V.ThrowError("TypeError", "Source Node has been destroyed");
            return reference.Object;
        }

        public static bool HasBoundNode(GameObject go) => nodes.TryGetValue(go, out _);

        public static bool IsDestroyedNode(object value) =>
            Reference(value) is NativeReference reference && !reference.Prefab && !reference.Object;

        public static Record BindNode(GameObject instance)
        {
            if (!instance || !instance.scene.IsValid()) throw new ArgumentException("Expected a scene instance", nameof(instance));
            return nodes.GetValue(instance, go => {
                var view = new Record(nodePrototype) { Slot = new NativeReference { Object = go } };
                InitializeNodeProperties(view);
                return view;
            });
        }

        public static Record BindScene(GameObject instance)
        {
            var scene = BindNode(instance);
            scene.Prototype = (Record)sceneClass.ReadProperty("prototype");
            // Creator 24 assigns the private name when Bundle.loadScene completes.
            Property(scene, "_name", r => NativeNode(r).name, (r,v) => NativeNode(r).name = V.ToStringValue(v));
            Reference(scene).Scene = true;
            return scene;
        }

        public static Record BindPrefab(GameObject asset)
        {
            if (!asset || asset.scene.IsValid()) throw new ArgumentException("Expected a prefab asset", nameof(asset));
            return prefabs.GetValue(asset, NewPrefabReference);
        }

        public static Record NewPrefabReference(GameObject asset)
        {
            var view = new Record(prefabPrototype) { Slot = new NativeReference { Object = asset, Prefab = true } };
            Property(view, "_objFlags", r => Reference(r).Flags, SetPrefabFlags);
            return view;
        }

        static object GetPrefabRoot(object receiver)
        {
            var value = Reference(receiver);
            if (value == null || !value.Prefab || (value.Flags & 1) != 0) return null;
            if (!value.HasPrefabRoot && value.Object)
            {
                // The template has real component instances, but stays outside the active scene.
                var root = CopyTree(value.Object);
                value.PrefabRoot = value.OwnedPrefabRoot = root;
                value.HasPrefabRoot = true;
                AttachClonedComponents?.Invoke(null, root);
            }
            return value.PrefabRoot ? BindNode(value.PrefabRoot) : null;
        }

        static void SetPrefabRoot(object receiver, object root)
        {
            var value = Reference(receiver);
            if (value == null || !value.Prefab) throw V.ThrowError("TypeError", "Expected a source Prefab");
            value.PrefabRoot = V.IsNullish(root) ? null : NativeNode(root);
            value.HasPrefabRoot = true;
        }

        static void SetPrefabFlags(object receiver, object flags)
        {
            var value = Reference(receiver);
            value.Flags = unchecked((int)V.UInt32(flags));
            if ((value.Flags & 1) == 0 || !value.OwnedPrefabRoot) return;
            DestroyNode(BindNode(value.OwnedPrefabRoot));
            value.OwnedPrefabRoot = null;
        }

        public static Record NewSceneInstance(GameObject template)
        {
            var instance=Object.Instantiate(template,Detached,false);
            instance.name=template.name;
            return BindScene(instance);
        }

        static object Instantiate(object source)
        {
            var value = Reference(source);
            if (value == null)
            {
                if (V.IsNullish(source) || V.TypeOf(source) != "object" || source is IList) return null;
                throw V.HostNotBound("cc.instantiate.sourceType");
            }
            if (value.Prefab && (value.Flags & 1) != 0) return null;
            var template = value.Prefab && value.HasPrefabRoot ? value.PrefabRoot : value.Object;
            if (!template) return null;
            var copy = CopyTree(template);
            AttachClonedComponents?.Invoke(value.Prefab && !value.HasPrefabRoot ? null : template, copy);
            Cloned?.Invoke(copy);
            return BindNode(copy);
        }

        static GameObject CopyTree(GameObject source)
        {
            var copy = Object.Instantiate(source, Detached, false);
            copy.name = source.name;
            CopyNodeState(source.transform, copy.transform);
            return copy;
        }

        static void CopyNodeState(Transform source, Transform copy)
        {
            var view = BindNode(copy.gameObject);
            Reference(view).ClonedId = true;
            if (copy.TryGetComponent<CreatorNodePointer>(out var pointer)) pointer.SetListening(false);
            if (nodes.TryGetValue(source.gameObject, out var original)) CopyVersionState(original, view);
            for (int i = 0; i < source.childCount; i++) {
                var child = source.GetChild(i);
                if (!PresentationChild(child)) CopyNodeState(child, copy.GetChild(i));
            }
        }

        static object IsValid(object value, bool strict)
        {
            var reference = Reference(value);
            if (reference != null) return (bool)reference.Object && (reference.Flags & (strict ? 5 : 1)) == 0 && !(strict && reference.DestroyRequested)
                && (!reference.Prefab || (V.UInt32((object)V.Index(value, "_objFlags")) & 1)==0);
            if (V.TypeOf(value) != "object") return !V.IsUndefined(value);
            if (value == null) return false;
            var flags = V.UInt32((object)V.Index(value, "_objFlags"));
            return (flags & (strict ? 5 : 1)) == 0;
        }

        static object Parent(object receiver)
        {
            var parent = NativeNode(receiver).transform.parent;
            return !parent || (detached && parent.gameObject == detached) ? null : BindNode(parent.gameObject);
        }

        static object DestroyNode(object receiver)
        {
            var reference = Reference(receiver);
            if (reference == null || reference.Prefab) throw V.ThrowError("TypeError", "Expected a source Node");
            if (!reference.Object || reference.DestroyRequested) return false;
            reference.DestroyRequested = true;
            Destroying?.Invoke(reference.Object);
            pendingDestroy.Add((Record)receiver);
            return true;
        }

        public static void Property(Record prototype, string name, Func<object, object> get, Action<object, object> set = null)
        {
            var descriptor = new Record();
            descriptor.Add("get", V.HostFunction(0, (r,a) => get(r)));
            if (set != null) descriptor.Add("set", V.HostFunction(1, (r,a) => { set(r, Arg(a,0)); return V.Undefined; }));
            descriptor.Add("configurable", true);
            V.InvokeMember((object)V.GlobalValue("Object"), "defineProperty", new object[] { prototype, name, descriptor });
        }

        public static void Install()
        {
            if (nodePrototype != null) return;
            InstallNodeClasses();
            InstallNodePool();
            InstallComponentEvents();
            InstallPersistentRoots();
            V.DeclareHostPath("cc.Prefab");
            prefabPrototype = (Record)V.Index((object)V.Index((object)V.GlobalValue("cc"), "Prefab"), "prototype");
            Property(prefabPrototype, "name", r => Reference(r).Object.name);
            Property(prefabPrototype, "data", GetPrefabRoot, SetPrefabRoot);
            Property(nodePrototype, "name", r => NativeNode(r).name, (r,v) => NativeNode(r).name = V.ToStringValue(v));
            Property(nodePrototype, "active", r => NativeNode(r).activeSelf, (r,v) => NativeNode(r).SetActive(V.Truth(v)));
            Property(nodePrototype, "activeInHierarchy", r => NativeNode(r).activeInHierarchy);
            Property(nodePrototype, "isValid", r => IsValid(r,false));
            InstallHierarchy();
            InstallTransforms();
            InstallVectorMath();
            InstallNodeEvents();
            InstallSystemInput();
            nodePrototype.DefineHidden("destroy", V.HostFunction(0,(r,a) => DestroyNode(r)));
            V.BindHostPath("cc.instantiate", V.HostFunction(2,(r,a) => Instantiate(Arg(a,0))));
            V.BindHostPath("cc.isValid", V.HostFunction(2,(r,a) => IsValid(Arg(a,0),V.Truth(Arg(a,1)))));
        }
    }
}
