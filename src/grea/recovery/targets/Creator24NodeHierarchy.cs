using System;
using System.Linq;
using UnityEngine;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;

namespace Grea
{
    public static partial class SourceEngineNodes
    {
        const string ComponentEventPath = "cc.Component.EventHandler";
        static bool PoolMethodsEnumerable => true;
        static void DetachForPool(object node) => V.InvokeMember(node, "removeFromParent", new object[]{false});
        static void ReuseFromPool(object handler, object[] args) => V.InvokeMember(handler, "reuse", args);

        static void InstallNodeParentPrototype() {
            V.DeclareHostPath("cc.Object");
            var baseNode = V.DeclaredConstructor("cc._BaseNode");
            V.BindHostPath("cc._BaseNode",baseNode);
            var proto=(Record)baseNode.ReadProperty("prototype");
            proto.Prototype=Key(EngineClass("Object"),"prototype");
            nodePrototype.Prototype=proto;
        }
        static bool ModernEvents => false;
        static readonly string[] PointerNames={"touchstart","touchmove","touchend","touchcancel","mousedown","mousemove","mouseenter","mouseleave","mouseup","mousewheel"};
        static readonly string[] PersistentOwners = {"cc.game"};
        static bool MatchPersistentScene(string original, string incoming) => true;
        const int ParentArity = 1, AddArity = 3, RemoveArity = 2;
        sealed partial class NativeReference { internal int? Z; internal object SortListener; internal bool Dirty; }
        public static Func<GameObject,int> ImportedZ;
        static int Z(object r) => Reference(r).Z ?? ImportedZ?.Invoke(NativeNode(r)) ?? 0;
        static int SiblingIndex(object r) => Parent(r) is object p ? Children(p).IndexOf(r) : 0;
        static object ResolveIndex(object index, int count) => V.StrictEqual(index,-1) ? (object)(count-1) : index;
        static bool KeepWorld(object unused) => false;

        static partial void RestoreSourceParentSpace(Transform node, Vector3 localPosition)
        {
            if (!(node is RectTransform rect)) return;
            if (rect.parent is RectTransform parent)
            {
                var min = rect.anchorMin;
                var max = rect.anchorMax;
                var pivot = parent.pivot;
                // Point anchors follow the new parent's Cocos origin. Preserve
                // stretched axes and the source parent-relative translation.
                if (min.x == max.x) min.x = max.x = pivot.x;
                if (min.y == max.y) min.y = max.y = pivot.y;
                rect.anchorMin = min;
                rect.anchorMax = max;
            }
            rect.localPosition = localPosition;
        }

        static void ChildArguments(object child, object[] args)
        {
            if (!V.IsUndefined(Arg(args,1))) SetZ(child,args[1]);
            if (!V.IsUndefined(Arg(args,2))) NativeNode(child).name = V.ToStringValue(args[2]);
        }
        static void Reparented(object child, object old, object parent)
        {
            if (parent != null) { Children(parent).Add(child); Emit(parent,"child-added",child); }
            if (old != null) { Children(old).Remove(child); Emit(old,"child-removed",child); }
            Emit(child,"sibling-order-changed");
            if (parent != null) SiblingsChanged(parent);
        }

        static object Director => (object)V.Index((object)V.GlobalValue("cc"),"director");
        static void SiblingsChanged(object parent)
        {
            var state = Reference(parent);
            if (state.Dirty) return;
            state.Dirty = true;
            if (state.SortListener == null) state.SortListener = V.HostFunction(0,(r,a) => {
                if (state.Object) Sort(parent);
                return V.Undefined;
            });
            V.InvokeMember(Director,"once",new object[]{"director_after_update",state.SortListener,parent});
        }

        static void SetZ(object r, object value)
        {
            double n = Math.Max(short.MinValue,Math.Min(short.MaxValue,V.ToNumber(value)));
            if ((n == short.MinValue || n == short.MaxValue) ? Z(r) == n : V.StrictEqual(Z(r),value)) return;
            Reference(r).Z = (int)V.UInt32(n);
            Emit(r,"sibling-order-changed");
            if (Parent(r) is object parent) SiblingsChanged(parent);
        }

        static void Sort(object parent)
        {
            var state = Reference(parent);
            if (!state.Dirty) return;
            state.Dirty = false;
            V.InvokeMember(Director,"off",new object[]{"director_after_update",state.SortListener,parent});
            var children = Children(parent);
            foreach (object c in children.ToArray()) Emit(c,"sibling-order-changed");
            if (children.Count < 2) return;
            var sorted = children.Cast<object>().OrderBy(Z).ToArray();
            for (int i = 0; i < sorted.Length; ++i) {
                int from = children.IndexOf(sorted[i]);
                if (from == i) continue;
                int slot = NativeNode((object)children[i]).transform.GetSiblingIndex();
                NativeNode(sorted[i]).transform.SetSiblingIndex(slot);
                children.RemoveAt(from);
                children.Insert(i,sorted[i]);
            }
            Emit(parent,"child-reorder",parent);
        }

        static void CleanOnRemoval(object child, object cleanup)
        {
            if (V.IsUndefined(cleanup) || V.Truth(cleanup)) Cleanup(child);
        }
        static void Cleanup(object child)
        {
            V.InvokeMember(child,"stopAllActions",Array.Empty<object>());
            // The SDK removes EventManager system listeners; custom EventTarget listeners survive.
            foreach (var key in new[]{"touchstart","touchmove","touchend","touchcancel","mousedown","mousemove",
                                       "mouseup","mouseenter","mouseleave","mousewheel"})
                V.InvokeMember(child,"off",new object[]{key});
            foreach (object nested in Children(child).ToArray()) Cleanup(nested);
        }
        static void CopyVersionState(object source, object copy) { Reference(copy).Z=Z(source); Reference(copy).Skew=Skew(source); }

        static void InstallVersionHierarchy()
        {
            Property(nodePrototype,"_touchListener",r=>Reference(r).TouchListener);
            Property(nodePrototype,"childrenCount",r => Children(r).Count);
            Property(nodePrototype,"zIndex",r => Z(r),SetZ);
            Method("getChildren",0,(r,a) => Children(r));
            Method("getChildrenCount",0,(r,a) => Children(r).Count);
            Method("getName",0,(r,a) => NativeNode(r).name);
            Method("setName",1,(r,a) => { NativeNode(r).name = V.ToStringValue(Arg(a,0)); return V.Undefined; });
            Method("sortAllChildren",0,(r,a) => { Sort(r); return V.Undefined; });
            object manager=(object)V.InvokeMember(Director,"getActionManager",Array.Empty<object>());
            Method("runAction",1,(r,a)=>{
                if(!NativeNode(r).activeSelf)return V.Undefined;
                object action=Arg(a,0);
                V.InvokeMember(manager,"addAction",new[]{action,r,(object)false});
                return action;
            });
            Setter("pauseAllActions",0,(r,a)=>V.InvokeMember(manager,"pauseTarget",new[]{r}));
            Setter("resumeAllActions",0,(r,a)=>V.InvokeMember(manager,"resumeTarget",new[]{r}));
            Setter("stopAllActions",0,(r,a)=>V.InvokeMember(manager,"removeAllActionsFromTarget",new[]{r}));
            Setter("stopAction",1,(r,a)=>V.InvokeMember(manager,"removeAction",new[]{Arg(a,0)}));
            Setter("stopActionByTag",1,(r,a)=>{
                if(!V.StrictEqual(Arg(a,0),-1))V.InvokeMember(manager,"removeActionByTag",new[]{Arg(a,0),r});
            });
            Method("getActionByTag",1,(r,a)=>V.StrictEqual(Arg(a,0),-1) ? null : (object)V.InvokeMember(manager,"getActionByTag",new[]{Arg(a,0),r}));
            Method("getNumberOfRunningActions",0,(r,a)=>(object)V.InvokeMember(manager,"getNumberOfRunningActionsInTarget",new[]{r}));
            Method("cleanup",0,(r,a) => { Cleanup(r); return V.Undefined; });
            V.BindHostPath("cc.Node.EventType.CHILD_REORDER","child-reorder");
        }
    }
}
