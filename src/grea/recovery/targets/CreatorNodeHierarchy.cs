using System;
using System.Collections.Generic;
using UnityEngine;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using Values = @@NAMESPACE@@.@@ADAPTER@@Array;

namespace Grea
{
    public static partial class SourceEngineNodes
    {
        // The game retains the array returned by children. Keep its identity across mutations.
        public static Func<GameObject, bool> IsPresentationChild;
        public static Func<GameObject, string> ImportedId;
        public static Action ParentSettled;
        // A node was given a parent in a source tree.
        public static Action<GameObject> NodeParented;
        // Ends the source components below a node at once.
        public static Action<GameObject> ReleaseComponents;
        public static bool ChangingParent { get; private set; }
        static readonly List<Record> pendingDestroy = new List<Record>();

        static bool PresentationChild(Transform child) {
            return IsPresentationChild?.Invoke(child.gameObject)==true || (child.parent &&
                child.parent.TryGetComponent<CreatorNodePointer>(out var owner) && owner.Owns(child));
        }
        static Values Children(object receiver)
        {
            var state = Reference(receiver);
            if (state.Children == null) {
                state.Children = new Values();
                foreach (Transform child in NativeNode(receiver).transform)
                    if (!PresentationChild(child)) state.Children.Add(BindNode(child.gameObject));
            }
            return state.Children;
        }

        static string NodeId(object receiver)
        {
            if (Reference(receiver).ExplicitId != null) return Reference(receiver).ExplicitId;
            if (Reference(receiver).ClonedId) return Reference(receiver).Id;
            string id = ImportedId?.Invoke(NativeNode(receiver));
            return String.IsNullOrEmpty(id) ? Reference(receiver).Id : id;
        }
        static void Method(string name, int arity, Func<object,object[],object> fn) =>
            nodePrototype.DefineHidden(name, V.HostFunction(arity,fn));

        static void Emit(object target, string name, params object[] args)
        {
            var values = new object[1 + args.Length];
            values[0] = name;
            Array.Copy(args, 0, values, 1, args.Length);
            V.InvokeMember(target, "emit", values);
        }

        static partial void RestoreSourceParentSpace(Transform node, Vector3 localPosition);

        static void SetParent(object receiver, object parent, bool keepWorld = false)
        {
            var node = NativeNode(receiver);
            var old = Parent(receiver);
            if (V.IsNullish(parent)) parent = null;
            if (ReferenceEquals(old, parent)) return;
            var target = parent == null ? Detached : NativeNode(parent).transform;
            if (target == node.transform || target.IsChildOf(node.transform))
                throw V.ThrowError("Error", "Source node cannot be parented to its descendant");
            if (old != null) Children(old);
            if (parent != null) Children(parent);
            bool outer = ChangingParent;
            ChangingParent = true;
            try {
                var localPosition = node.transform.localPosition;
                node.transform.SetParent(target, keepWorld);
                if (!keepWorld) RestoreSourceParentSpace(node.transform, localPosition);
                if (parent == null || !Reference(parent).Scene) Unpersist(receiver);
                Reparented(receiver, old, parent);
                if (parent != null) NodeParented?.Invoke(node);
            } finally {
                ChangingParent = outer;
                if (!outer) ParentSettled?.Invoke();
            }
        }

        static void SetSibling(object receiver, object index)
        {
            var parent = Parent(receiver);
            if (parent == null) return;
            var siblings = Children(parent);
            int old = siblings.IndexOf(receiver);
            if (old < 0) return;
            object requested = ResolveIndex(index, siblings.Count);
            if (V.StrictEqual(requested, old)) return;
            // Creator removes the item before applying JS splice, including negative starts.
            int last = siblings.Count - 1;
            double n = V.ToNumber(requested);
            double offset = Math.Truncate(n);
            int next = !(n < last) ? last : (int)Math.Max(0, offset < 0 ? last + offset : offset);
            if (next != old) {
                var adjacent = NativeNode((object)siblings[next]).transform;
                NativeNode(receiver).transform.SetSiblingIndex(adjacent.GetSiblingIndex());
                siblings.RemoveAt(old);
                siblings.Insert(next, receiver);
            }
            SiblingsChanged(parent);
        }

        static object FindChild(object receiver, object key, bool byId)
        {
            if (!(key is string name) || name.Length == 0) return null;
            foreach (object child in Children(receiver))
                if ((byId ? NodeId(child) : NativeNode(child).name) == name) return child;
            return null;
        }

        static void Walk(object root, object before, object after)
        {
            var stack = new Stack<(object current, int next)>();
            stack.Push((root, -1));
            while (stack.Count != 0) {
                var (current, next) = stack.Pop();
                if (next < 0) {
                    if (V.Truth(before)) V.CallFunction(before, V.Undefined, current);
                    next = 0;
                }
                var children = Children(current);
                if (next < children.Count) {
                    stack.Push((current, next + 1));
                    stack.Push(((object)children[next], -1));
                } else if (V.Truth(after)) V.CallFunction(after, V.Undefined, current);
            }
        }

        static void RemoveChild(object parent, object child, object cleanup)
        {
            if (Children(parent).Contains(child)) {
                CleanOnRemoval(child, cleanup);
                SetParent(child, null);
            }
        }

        // Unity destroys the GameObject at the end of the frame. Notify its source parent
        // after source lateUpdate, while the child and its listeners can still be inspected.
        public static void FlushDestroyedNodes()
        {
            var batch = pendingDestroy.ToArray();
            pendingDestroy.Clear();
            foreach (var view in batch) {
                if (!Reference(view).Object) continue;
                Unpersist(view);
                SetParent(view, null);
                UnityEngine.Object.Destroy(NativeNode(view));
            }
        }

        static void InstallHierarchy()
        {
            Property(nodePrototype, "parent", Parent, (r,v) => SetParent(r,v));
            Property(nodePrototype, "children", r => Children(r));
            Property(nodePrototype, "uuid", r => NodeId(r));
            Property(nodePrototype, "_id", r => NodeId(r), (r,v) => Reference(r).ExplicitId = V.ToStringValue(v));
            Property(nodePrototype, "_name", r => NativeNode(r).name, (r,v) => NativeNode(r).name = V.ToStringValue(v));
            Property(nodePrototype, "_parent", Parent);
            Property(nodePrototype, "_children", r => Children(r));
            Property(nodePrototype, "_objFlags", r => {
                var s=Reference(r);
                return s.Flags | (s.Persistent ? 64 : 0) | (!s.Object ? 1 : s.DestroyRequested ? 4 : 0);
            }, (r,v) => Reference(r).Flags = (int)V.UInt32(v));
            Method("attr", 1, (r,a) => {
                object values = Arg(a,0);
                foreach (object k in V.EnumerableKeys(values)) V.WriteProperty(r,k,(object)V.Index(values,k));
                return V.Undefined;
            });
            Method("getParent", 0, (r,a) => Parent(r));
            Method("setParent", ParentArity, (r,a) => { SetParent(r, Arg(a,0), KeepWorld(Arg(a,1))); return V.Undefined; });
            Method("addChild", AddArity, (r,a) => {
                object child = Arg(a,0);
                SetParent(child,r);
                ChildArguments(child,a);
                return V.Undefined;
            });
            Method("insertChild", 2, (r,a) => { var c = Arg(a,0); SetParent(c,r); SetSibling(c,Arg(a,1)); return V.Undefined; });
            Method("getSiblingIndex", 0, (r,a) => SiblingIndex(r));
            Method("setSiblingIndex", 1, (r,a) => { SetSibling(r,Arg(a,0)); return V.Undefined; });
            Method("getChildByUuid", 1, (r,a) => FindChild(r,Arg(a,0),true));
            Method("getChildByName", 1, (r,a) => FindChild(r,Arg(a,0),false));
            Method("isChildOf", 1, (r,a) => {
                for (object current = r; current != null; current = Parent(current))
                    if (ReferenceEquals(current,Arg(a,0))) return true;
                return false;
            });
            Method("walk", 2, (r,a) => { Walk(r,Arg(a,0),Arg(a,1)); return V.Undefined; });
            Method("removeChild", RemoveArity, (r,a) => { RemoveChild(r,Arg(a,0),Arg(a,1)); return V.Undefined; });
            Method("removeFromParent", RemoveArity-1, (r,a) => {
                var parent = Parent(r);
                if (parent != null) RemoveChild(parent,r,Arg(a,0));
                return V.Undefined;
            });
            Method("removeAllChildren", RemoveArity-1, (r,a) => {
                var children = Children(r).ToArray();
                for (int i = children.Length-1; i >= 0; --i) RemoveChild(r,(object)children[i],Arg(a,0));
                return V.Undefined;
            });
            Method("destroyAllChildren", 0, (r,a) => {
                foreach (object child in Children(r).ToArray()) DestroyNode(child);
                return V.Undefined;
            });
            V.BindHostPath("cc.Node.EventType.CHILD_ADDED", "child-added");
            V.BindHostPath("cc.Node.EventType.CHILD_REMOVED", "child-removed");
            V.BindHostPath("cc.Node.EventType.SIBLING_ORDER_CHANGED", "sibling-order-changed");
            InstallVersionHierarchy();
        }
    }
}
