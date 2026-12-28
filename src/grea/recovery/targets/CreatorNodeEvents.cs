using System;
using System.Collections;
using System.Collections.Generic;
using UnityEngine;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using CallbackBinding = @@NAMESPACE@@.@@ADAPTER@@Function.CallbackBinding;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;

namespace Grea
{
    public static partial class SourceEngineNodes
    {
        sealed class NodeListener {
            internal string Type;
            internal CallbackBinding Callback;
            internal object Target;
            internal bool Capture, Once;
        }

        sealed partial class NativeReference {
            internal List<NodeListener> Listeners;
            internal bool SystemPaused;
            internal Record TouchListener;
            internal bool SwallowTouches = true;
        }

        static bool IsTouch(string type) { int index=Array.IndexOf(PointerNames,type); return index>=0 && index<4; }
        static bool IsPointer(string type) => Array.IndexOf(PointerNames,type)>=0;
        static List<NodeListener> Listeners(object node) {
            var state=Reference(node);
            if (state==null) throw V.ThrowError("TypeError","Expected a source Node");
            return state.Listeners ?? (state.Listeners=new List<NodeListener>());
        }
        static void TrackEventTarget(object node,object target,bool add) {
            if (!V.IsObject(target)) return;
            var targets=Key(target,"__eventTargets") as IList;
            if(targets==null)return;
            if(add)targets.Add(node);else targets.Remove(node);
        }

        static bool Capture(string type, object[] args, ref object target) {
            if (!ModernEvents && !IsPointer(type)) return false;
            if (!ModernEvents && target is bool capture) { target=V.Undefined; return capture; }
            return V.Truth(Arg(args,3));
        }

        static object Listen(object node,object[] args,bool once) {
            string type=V.ToStringValue(Arg(args,0));
            object callback=Arg(args,1), target=Arg(args,2);
            if (!V.IsCallable(callback)) throw V.ThrowError("TypeError","Expected an event callback");
            bool capture=Capture(type,args,ref target);
            var list=Listeners(node);
            if (!list.Exists(l=>l.Type==type && l.Capture==capture && V.StrictEqual(l.Callback.Identity,callback) && V.StrictEqual(l.Target,target))) {
                list.Add(new NodeListener{Type=type,Callback=new CallbackBinding(callback),Target=target,Capture=capture,Once=once});
                TrackEventTarget(node,target,true);
                if(IsPointer(type)) UpdatePointer(node);
            }
            return once && !ModernEvents ? (object)V.Undefined : callback;
        }

        static void Forget(object node,NodeListener listener) {
            Listeners(node).Remove(listener);
            TrackEventTarget(node,listener.Target,false);
        }
        static void UpdatePointer(object node) {
            var state=Reference(node);
            if (!state.Object) return;
            var go=state.Object;
            if (!ModernEvents) {
                bool hasTouch=state.Listeners!=null && state.Listeners.Exists(l=>IsTouch(l.Type));
                if(!hasTouch)state.TouchListener=null;
                else if(state.TouchListener==null){
                    state.SwallowTouches=true;
                    var view=new Record();
                    view.Add("setSwallowTouches",V.HostFunction(1,(r,a)=>{state.SwallowTouches=V.Truth(Arg(a,0));return V.Undefined;}));
                    view.Add("isSwallowTouches",V.HostFunction(0,(r,a)=>state.SwallowTouches));
                    state.TouchListener=view;
                }
            }
            var bridge=go.GetComponent<CreatorNodePointer>();
            bool listen=!state.SystemPaused && state.Listeners!=null && state.Listeners.Exists(l=>IsPointer(l.Type));
            if (!bridge && listen) bridge=go.AddComponent<CreatorNodePointer>();
            if (bridge) bridge.SetListening(listen);
        }

        static bool Stopped(object evt,bool immediate) {
            string key=immediate?"propagationImmediateStopped":"propagationStopped";
            return V.Truth(Key(evt,ModernEvents?key:"_"+key));
        }
        static void Deliver(object node,string type,bool capture,object[] args,object evt=null) {
            var listeners=Reference(node)?.Listeners;
            if(listeners==null)return;
            foreach(var l in listeners.ToArray()) {
                if(l.Type!=type || l.Capture!=capture || !listeners.Contains(l))continue;
                if(l.Once)Forget(node,l);
                l.Callback.Invoke(V.Truth(l.Target)?l.Target:(object)V.Undefined,args);
                if(evt!=null && Stopped(evt,true))break;
            }
            if(IsPointer(type))UpdatePointer(node);
        }
        static void Dispatch(object node,object evt) {
            string type=V.ToStringValue(Key(evt,"type"));
            V.WriteProperty(evt,"target",node);
            var ancestors=new List<object>();
            for(var p=Parent(node);p!=null;p=Parent(p))ancestors.Add(p);
            var args=new[]{evt};
            void Phase(object target,int phase,bool capture) {
                V.WriteProperty(evt,"currentTarget",target);
                V.WriteProperty(evt,"eventPhase",phase);
                Deliver(target,type,capture,args,evt);
            }
            for(int i=ancestors.Count-1;i>=0;i--){
                Phase(ancestors[i],1,true);
                if(Stopped(evt,false)||Stopped(evt,true))return;
            }
            Phase(node,2,true);
            if(!Stopped(evt,true))Phase(node,2,false);
            if(!V.Truth(Key(evt,"bubbles")))return;
            for(var p=Parent(node);p!=null;p=Parent(p)) {
                if(Stopped(evt,false)||Stopped(evt,true))return;
                Phase(p,3,false);
            }
        }
        static object EventInit(object r,object[] a) {
            V.WriteProperty(r,"type",Arg(a,0));V.WriteProperty(r,"bubbles",V.Truth(Arg(a,1)));
            V.WriteProperty(r,"target",null);V.WriteProperty(r,"currentTarget",null);V.WriteProperty(r,"eventPhase",0);
            V.WriteProperty(r,ModernEvents?"propagationStopped":"_propagationStopped",false);
            V.WriteProperty(r,ModernEvents?"propagationImmediateStopped":"_propagationImmediateStopped",false);
            return V.Undefined;
        }
        static void PauseInput(object node,bool paused,bool recursive) {
            Reference(node).SystemPaused=paused; UpdatePointer(node);
            if(recursive)foreach(object child in Children(node))PauseInput(child,paused,true);
        }
        static void InstallNodeEvents() {
            var eventClass=V.BindDeclaredConstructor("cc.Event",EventInit);
            var proto=(Record)Key(eventClass,"prototype");
            foreach(var pair in new[]{("NONE",0),("CAPTURING_PHASE",1),("AT_TARGET",2),("BUBBLING_PHASE",3)})
                V.WriteProperty(eventClass,pair.Item1,pair.Item2);
            proto.DefineHidden("stopPropagation",V.HostFunction(0,(r,a)=>{
                V.WriteProperty(r,ModernEvents?"propagationStopped":"_propagationStopped",true);return V.Undefined;
            }));
            proto.DefineHidden("stopPropagationImmediate",V.HostFunction(0,(r,a)=>{
                V.WriteProperty(r,ModernEvents?"propagationImmediateStopped":"_propagationImmediateStopped",true);return V.Undefined;
            }));
            proto.DefineHidden("isStopped",V.HostFunction(0,(r,a)=>Stopped(r,false)||Stopped(r,true)));
            proto.DefineHidden("getType",V.HostFunction(0,(r,a)=>Key(r,"type")));
            proto.DefineHidden("getCurrentTarget",V.HostFunction(0,(r,a)=>Key(r,"currentTarget")));
            InstallInputEvents(eventClass,proto);
            Method("on",4,(r,a)=>Listen(r,a,false)); Method("once",4,(r,a)=>Listen(r,a,true));
            Setter("off",4,(r,a)=>{
                var type=V.ToStringValue(Arg(a,0));object fn=Arg(a,1), target=Arg(a,2);
                bool capture=V.Truth(Arg(a,3)) && (ModernEvents || IsPointer(type));
                foreach(var l in Listeners(r).ToArray())
                    if(l.Type==type && l.Capture==capture && (!V.Truth(fn) || V.StrictEqual(fn,l.Callback.Identity)&&V.StrictEqual(target,l.Target)))Forget(r,l);
                if(IsPointer(type))UpdatePointer(r);
            });
            Setter("targetOff",1,(r,a)=>{
                // The engine takes the name of an event as well: all its listeners go. Nothing given removes nothing.
                object given=Arg(a,0);
                if(!V.Truth(given))return;
                foreach(var l in Listeners(r).ToArray())if(given is string name?l.Type==name:V.StrictEqual(l.Target,given))Forget(r,l);
                UpdatePointer(r);
            });
            Method("hasEventListener",ModernEvents?3:1,(r,a)=>Listeners(r).Exists(l=>l.Type==V.ToStringValue(Arg(a,0)) &&
                (!ModernEvents || !V.Truth(Arg(a,1)) || V.StrictEqual(l.Callback.Identity,a[1]) && V.StrictEqual(l.Target,Arg(a,2)))));
            Setter("emit",6,(r,a)=>{
                var args=new object[Math.Max(0,a.Length-1)];if(args.Length>0)Array.Copy(a,1,args,0,args.Length);
                Deliver(r,V.ToStringValue(Arg(a,0)),false,args);
            });
            Setter("dispatchEvent",1,(r,a)=>Dispatch(r,Arg(a,0)));
            Setter("pauseSystemEvents",1,(r,a)=>PauseInput(r,true,V.Truth(Arg(a,0))));
            Setter("resumeSystemEvents",1,(r,a)=>PauseInput(r,false,V.Truth(Arg(a,0))));
            for(int i=0;i<PointerKeys.Length;i++)V.BindHostPath("cc.Node.EventType."+PointerKeys[i],PointerNames[i]);
        }
        static readonly string[] PointerKeys={"TOUCH_START","TOUCH_MOVE","TOUCH_END","TOUCH_CANCEL","MOUSE_DOWN","MOUSE_MOVE","MOUSE_ENTER","MOUSE_LEAVE","MOUSE_UP","MOUSE_WHEEL"};
    }
}
