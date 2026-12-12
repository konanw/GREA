using System;
using UnityEngine;
using V = @@NAMESPACE@@.@@ADAPTER@@;

namespace Grea
{
    public static partial class SourceEngineNodes
    {
        const string ComponentEventPath = "cc.EventHandler";
        static bool PoolMethodsEnumerable => false;
        static void DetachForPool(object node) => V.InvokeMember(node, "removeFromParent", Array.Empty<object>());
        static void ReuseFromPool(object handler, object[] args) =>
            V.InvokeMember(handler, "reuse", new object[]{V.Arguments(args)});

        static void InstallNodeParentPrototype() {
            V.DeclareHostPath("cc.CCObject");
            var baseClass=EngineClass("CCObject");
            V.BindHostPath("cc.Object",baseClass);
            nodePrototype.Prototype=Key(baseClass,"prototype");
        }
        static bool ModernEvents => true;
        static readonly string[] PointerNames={"touch-start","touch-move","touch-end","touch-cancel","mouse-down","mouse-move","mouse-enter","mouse-leave","mouse-up","mouse-wheel"};
        static readonly string[] PersistentOwners = {"cc.game", "cc.director"};
        static bool MatchPersistentScene(string original, string incoming) => original == incoming;
        const int ParentArity = 1, AddArity = 1, RemoveArity = 1;
        sealed partial class NativeReference { internal object CachedIndex; }
        static object SiblingIndex(object r) => Reference(r).CachedIndex ?? (Parent(r) is object p ? Children(p).IndexOf(r) : 0);
        static object ResolveIndex(object index, int count) =>
            V.ToNumber(index) >= 0 ? index : (object)V.Add(count,index);
        static bool KeepWorld(object value) => V.Truth(value);
        static void ChildArguments(object child, object[] args) { }
        static void CleanOnRemoval(object child, object cleanup) { }
        static void CopyVersionState(object source, object copy) { }

        static void Reparented(object child, object old, object parent)
        {
            Reference(child).CachedIndex = 0;
            Emit(child,"parent-changed",old);
            if (old != null) {
                Children(old).Remove(child);
                SiblingsChanged(old);
                Emit(old,"child-removed",child);
            }
            if (parent != null) {
                var children = Children(parent);
                Reference(child).CachedIndex = children.Count;
                children.Add(child);
                Emit(parent,"child-added",child);
            }
        }

        static void SiblingsChanged(object parent)
        {
            var children = Children(parent);
            for (int i=0; i<children.Count; ++i) Reference((object)children[i]).CachedIndex = i;
            Emit(parent,"sibling-order-changed");
        }

        static void InstallVersionHierarchy()
        {
            V.BindHostPath("cc.director.getScene", V.HostFunction(0,(r,a) => runningScene));
            Property(nodePrototype,"id",r=>NodeId(r),(r,v)=>Reference(r).ExplicitId=V.ToStringValue(v));
            Property(nodePrototype,"siblingIndex",SiblingIndex,(r,v) => Reference(r).CachedIndex = v);
            Method("getChildByPath",1,(r,a) => {
                if (!(Arg(a,0) is string path)) throw V.ThrowError("TypeError","Node path must be a string");
                object current = r;
                foreach (var part in path.Split('/')) {
                    if (part.Length != 0) current = FindChild(current,part,false);
                    if (current == null) break;
                }
                return current;
            });
            Method("getPathInHierarchy",0,(r,a) => {
                string path = NativeNode(r).name;
                for (var p = Parent(r); p != null && !Reference(p).Scene; p = Parent(p))
                    path = NativeNode(p).name + "/" + path;
                return path;
            });
            V.BindHostPath("cc.Node.EventType.PARENT_CHANGED","parent-changed");
            V.BindHostPath("cc.Node.EventType.CHILDREN_ORDER_CHANGED","sibling-order-changed");
            V.BindHostPath("cc.NodeEventType",(object)V.Index((object)V.Index((object)V.GlobalValue("cc"),"Node"),"EventType"));
        }
    }
}
