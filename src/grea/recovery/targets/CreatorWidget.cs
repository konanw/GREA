using System;
using System.Runtime.CompilerServices;
using UnityEngine;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;

namespace Grea
{
    using Slot = NativeStaticLayoutCompletion.WidgetSlot;
    // The source object and its Unity controller share the same mutable layout slot.
    internal static class CreatorWidget
    {
        sealed class State {
            internal Slot Layout = new Slot { sourceEnabled=true, targetUsesParentWhenNull=true, alignMode=1,
                absoluteMargins=Vector4.one, centerAbsolute=Vector2.one };
            internal NativeStaticLayoutCompletion Controller;
        }
        static readonly ConditionalWeakTable<Record,State> states = new ConditionalWeakTable<Record,State>();
        static State Of(object value) => states.GetValue((Record)value, _ => new State());
        internal static object Type { get; private set; }
        static bool creator38;
        static readonly string[] sides = {"Left","Bottom","Right","Top","HorizontalCenter","VerticalCenter"};
        static readonly int[] flags = {8,4,32,1,16,2};

        internal static void Install(bool is38)
        {
            creator38=is38;
            NativeStaticLayoutCompletion.SceneWidgetBounds = target => SourceEngineNodes.IsSceneNode(target.gameObject)
                ? CreatorCanvasProjection.SourceViewport : null;
            NativeStaticLayoutCompletion.SourcePositionChanged = SourceEngineNodes.NotifyLayoutPositionChanged;
            var cc=(object)V.GlobalValue("cc");
            object component=V.Index(cc,"Component");
            Type=V.BindDeclaredConstructor("cc.Widget",(r,args)=>V.CallFunction(component,r,args));
            var proto=(Record)V.Index(Type,"prototype");
            V.InvokeMember((object)V.GlobalValue("Object"),"setPrototypeOf",new object[]{proto,(object)V.Index(component,"prototype")});
            if (!is38) {
                V.InvokeMember((object)V.Index(cc,"js"),"setClassName",new object[]{"cc.Widget",Type});
                SourceEngineNodes.Property(proto,"isAlignOnce",r=>Of(r).Layout.alignMode==0,(r,v)=>{
                    var s=Of(r); s.Layout.alignMode=V.Truth(v)?0:2; Dirty(s);
                });
            } else {
                SourceEngineNodes.Property(proto,"alignFlags",r=>Of(r).Layout.alignFlags,(r,v)=>{
                    var s=Of(r); s.Layout.alignFlags=(int)V.ToNumber(v); Dirty(s);
                });
                V.BindHostPath("cc.Widget.prototype.setDirty",V.HostFunction(0,(r,a)=>{Dirty(Of(r));return V.Undefined;}));
            }
            for(int i=0;i<sides.Length;i++) {
                int side=i;
                string name=sides[i];
                string offset=char.ToLowerInvariant(name[0])+name.Substring(1);
                SourceEngineNodes.Property(proto,offset,r=>(double)Offset(Of(r).Layout,side),
                    (r,v)=>{var s=Of(r); SetOffset(s.Layout,side,(float)V.ToNumber(v)); Dirty(s);});
                SourceEngineNodes.Property(proto,"isAbsolute"+name,r=>Absolute(Of(r).Layout,side),
                    (r,v)=>SetUnits(Of(r),side,V.Truth(v)));
                SourceEngineNodes.Property(proto,"isAlign"+name,r=>(Of(r).Layout.alignFlags & flags[side])!=0,
                    (r,v)=>SetAlign(Of(r),side,V.Truth(v)));
            }
            SourceEngineNodes.Property(proto,"isStretchWidth",r=>(Of(r).Layout.alignFlags & 40)==40);
            SourceEngineNodes.Property(proto,"isStretchHeight",r=>(Of(r).Layout.alignFlags & 5)==5);
            SourceEngineNodes.Property(proto,"alignMode",r=>Of(r).Layout.alignMode,(r,v)=>{
                var s=Of(r); s.Layout.alignMode=(int)V.ToNumber(v); Dirty(s);
            });
            SourceEngineNodes.Property(proto,"target",r=>{
                var target=Of(r).Layout.target;
                return target ? SourceEngineNodes.BindNode(target.gameObject) : null;
            },(r,v)=>{
                var s=Of(r);
                s.Layout.target=V.IsNullish(v)?null:SourceEngineNodes.NativeNode(v).transform as RectTransform;
                Dirty(s);
            });
            V.BindHostPath("cc.Widget.prototype.updateAlignment",V.HostFunction(0,(r,a)=>{
                var s=Of(r); if(s.Controller) s.Controller.AlignWidgetNow();
                return V.Undefined;
            }));
            foreach(var field in new[]{"ONCE","ON_WINDOW_RESIZE","ALWAYS"})
                V.BindHostPath("cc.Widget.AlignMode."+field,field=="ONCE"?0:field=="ALWAYS"?2:1);
        }

        static float Offset(Slot s,int side) => side<4?s.margins[side]:s.center[side-4];
        static bool Absolute(Slot s,int side) => (side<4?s.absoluteMargins[side]:s.centerAbsolute[side-4])!=0;
        static void SetOffset(Slot s,int side,float value) {
            if(side<4) s.margins[side]=value; else s.center[side-4]=value;
        }
        static void Dirty(State state) { if(state.Controller) state.Controller.InvalidateWidget(); }
        static void SetUnits(State state,int side,bool absolute) {
            var slot=state.Layout;
            if(Absolute(slot,side)==absolute) return;
            if(side<4) slot.absoluteMargins[side]=absolute?1:0;
            else slot.centerAbsolute[side-4]=absolute?1:0;
            if(creator38 && state.Controller && (slot.alignFlags & flags[side])!=0) {
                var parent=state.Controller.transform.parent as RectTransform;
                if(parent) {
                    float size=parent.rect.size[side%2];
                    float value=Offset(slot,side);
                    SetOffset(slot,side,absolute && side!=5?value*size:value/size);
                }
            }
            Dirty(state);
        }
        static void SetAlign(State state,int side,bool align) {
            var s=state.Layout;
            int flag=flags[side];
            if(((s.alignFlags & flag)!=0)==align) return;
            int axis=side%2, edges=axis==0?40:5, center=axis==0?16:2;
            bool stretched=(s.alignFlags & edges)==edges;
            if(align) s.alignFlags=(s.alignFlags & ~(side>=4?edges:center)) | flag;
            else s.alignFlags &= ~flag;
            bool nowStretched=(s.alignFlags & edges)==edges;
            if(state.Controller && stretched!=nowStretched) {
                var rect=(RectTransform)state.Controller.transform;
                if(nowStretched) s.sourceOriginalSize[axis]=rect.rect.size[axis];
                else rect.SetSizeWithCurrentAnchors((RectTransform.Axis)axis,s.sourceOriginalSize[axis]);
            }
            Dirty(state);
        }

        static Slot ImportedSlot(NativeRectConstraints c) {
            int Bits(NativeRectConstraints.Edge edge,int min,int center,int max) {
                switch(edge) {
                    case NativeRectConstraints.Edge.Minimum:return min;
                    case NativeRectConstraints.Edge.Center:return center;
                    case NativeRectConstraints.Edge.Maximum:return max;
                    case NativeRectConstraints.Edge.Stretch:return min|max;
                    default:return 0;
                }
            }
            var slot=new Slot { sourceEnabled=c.enabled,
                alignFlags=Bits(c.Horizontal,8,16,32)|Bits(c.Vertical,4,2,1), alignMode=(int)c.Policy, targetUsesParentWhenNull=true };
            for(int axis=0;axis<2;axis++) {
                bool low=c.SourceAbsolute?.Length==4?c.SourceAbsolute[axis]:c.MinimumFraction[axis]==0;
                bool high=c.SourceAbsolute?.Length==4?c.SourceAbsolute[axis+2]:c.MaximumFraction[axis]==0;
                bool center=c.SourceCenterAbsolute?.Length==2?c.SourceCenterAbsolute[axis]:c.CenterFraction[axis]==0;
                slot.margins[axis]=low?c.Minimum[axis]:c.MinimumFraction[axis];
                slot.margins[axis+2]=high?c.Maximum[axis]:c.MaximumFraction[axis];
                slot.center[axis]=center?c.Center[axis]:c.CenterFraction[axis];
                slot.absoluteMargins[axis]=low?1:0;slot.absoluteMargins[axis+2]=high?1:0;slot.centerAbsolute[axis]=center?1:0;
            }
            return slot;
        }
        internal static bool Matches(object type) => ReferenceEquals(type,Type) || Equals(type,"cc.Widget") || Equals(type,"Widget");
        internal static Record Construct() => (Record)V.Construct(Type,Array.Empty<object>());

        internal static bool HasWidget(NativeStaticLayoutCompletion controller) {
            // Unity serializes inline null classes as empty objects on some saved components.
            var slot=controller ? controller.widget : null;
            return slot!=null && (slot.targetUsesParentWhenNull || slot.target || !String.IsNullOrEmpty(slot.sourceComponentId));
        }

        internal static void Detach(Record source) {
            var s=Of(source);
            if(s.Controller && ReferenceEquals(s.Controller.widget,s.Layout)) {
                s.Controller.widget=null;
                s.Controller.InvalidateWidget();
            }
            s.Controller=null;
        }

        internal static NativeStaticLayoutCompletion Attach(GameObject go,Record source,bool enabled,Slot imported=null,bool restoreConstraints=false)
        {
            var s=Of(source);
            var controller=go.GetComponent<NativeStaticLayoutCompletion>() ?? go.AddComponent<NativeStaticLayoutCompletion>();
            var constraints=go.GetComponent<NativeRectConstraints>();
            if(HasWidget(controller)) s.Layout=controller.widget;
            else if(!String.IsNullOrEmpty(imported?.sourceComponentId)) s.Layout=imported;
            else if(constraints && restoreConstraints) s.Layout=ImportedSlot(constraints);
            if(constraints) constraints.enabled=false;
            s.Layout.sourceEnabled=enabled;
            controller.widget=s.Layout;
            controller.sourceContractConfigured=true;
            s.Controller=controller;
            controller.InvalidateWidget();
            return controller;
        }

        internal static void Enable(Record source,bool enabled) {
            var s=Of(source); s.Layout.sourceEnabled=enabled; Dirty(s);
        }
    }
}
