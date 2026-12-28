using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.EventSystems;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using Values = @@NAMESPACE@@.@@ADAPTER@@Array;

namespace Grea
{
    public static partial class SourceEngineNodes
    {
        static Rect inputViewport;
        static Vector2 inputScale;
        static Vector2 InputPoint(Vector2 pixels) => inputScale.x > 0 ? (pixels - inputViewport.position) / inputScale : pixels;
        static float InputHeight => inputScale.y > 0 ? inputViewport.height / inputScale.y : CreatorRenderOutput.Height;

        internal static Rect ToSourceSafeArea(Rect pixels)
        {
            if (inputScale.x <= 0) return pixels;
            var lower = InputPoint(Vector2.Max(pixels.min, inputViewport.min));
            var upper = InputPoint(Vector2.Min(pixels.max, inputViewport.max));
            return new Rect(lower, Vector2.Max(Vector2.zero, upper - lower));
        }

        internal static void SetInputProjection(float sx,float sy,float x,float y,float width,float height)
        {
            if(sx<=0 || sy<=0 || width<=0 || height<=0)return;
            inputScale=new Vector2(sx,sy);
            inputViewport=new Rect(x,y,width,height);
        }

        // Engine modules can publish their source constructor after native startup. Use the
        // public type at dispatch time so source instanceof checks see the same identity.
        static object InputEventClass(string name) => ModernEvents ? EngineClass(name) : Key(EngineClass("Event"),name);
        static readonly Dictionary<int,object> activeTouches = new Dictionary<int,object>();

        static void InputMethod(Record prototype, string name, int arity, Func<object,object[],object> implementation)
        {
            prototype.DefineHidden(name,V.HostFunction(arity,(r,a)=>implementation((object)r,a)));
        }

        static void InputSetter(Record prototype, string name, int arity, Action<object,object[]> apply)
        {
            InputMethod(prototype,name,arity,(r,a)=>{apply(r,a); return V.Undefined;});
        }

        static Vector2 Point(object value) => V.IsNullish(value) ? Vector2.zero : new Vector2(Field(value,"x"),Field(value,"y"));
        static object Vec2(Vector2 value,object output=null) => VectorValue(value,output,true);
        static Vector2 XY(object[] args,int offset=0) => new Vector2(ArgNumber(args,offset),ArgNumber(args,offset+1));
        static float ArgNumber(object[] args,int index) => V.Truth(Arg(args,index)) ? Num(args[index]) : 0;
        static void SavePoint(object owner,string name,Vector2 point) => V.WriteProperty(owner,name,Vec2(point));
        static void TouchInfo(object touch,object id,Vector2 point)
        {
            object previous=Key(touch,"_point");
            V.WriteProperty(touch,"_prevPoint",previous);
            SavePoint(touch,"_point",point);
            V.WriteProperty(touch,"_id",id);
            if (!V.Truth(Key(touch,"_startPointCaptured"))) {
                SavePoint(touch,"_startPoint",ModernEvents ? point : InputPoint(point));
                V.WriteProperty(touch,"_startPointCaptured",true);
            }
        }

        static void InstallTouch()
        {
            var touchClass=V.BindDeclaredConstructor("cc.Touch",(r,a)=>{
                V.WriteProperty(r,"_startPointCaptured",false);
                SavePoint(r,"_point",Vector2.zero);
                V.WriteProperty(r,"_lastModified",0);
                TouchInfo(r,ModernEvents && V.IsUndefined(Arg(a,2)) ? (object)0 : Arg(a,2),XY(a));
                return V.Undefined;
            });
            var prototype=(Record)Key(touchClass,"prototype");
            InputSetter(prototype,"setTouchInfo",3,(r,a)=>TouchInfo(r,Arg(a,0),XY(a,1)));
            InputMethod(prototype,"getID",0,(r,a)=>Key(r,"_id"));
            foreach(var pair in new[]{("_setPoint","_point"),("_setPrevPoint","_prevPoint")})
                InputSetter(prototype,pair.Item1,2,(r,a)=>SavePoint(r,pair.Item2,V.IsObject(Arg(a,0)) ? Point(a[0]) : XY(a)));
            foreach(var pair in new[]{("Location","_point"),("PreviousLocation","_prevPoint"),("StartLocation","_startPoint")}) {
                InputMethod(prototype,"get"+pair.Item1,1,(r,a)=>Vec2(Point(Key(r,pair.Item2)),Arg(a,0)));
                InputMethod(prototype,"get"+pair.Item1+"InView",1,(r,a)=>{
                    var p=Point(Key(r,pair.Item2));
                    return Vec2(new Vector2(p.x,InputHeight-p.y),Arg(a,0));
                });
                if(ModernEvents) InputMethod(prototype,"getUI"+pair.Item1,1,(r,a)=>
                    Vec2(InputPoint(Point(Key(r,pair.Item2))),Arg(a,0)));
            }
            InputMethod(prototype,"getLocationX",0,(r,a)=>Field(Key(r,"_point"),"x"));
            InputMethod(prototype,"getLocationY",0,(r,a)=>Field(Key(r,"_point"),"y"));
            InputMethod(prototype,"getDelta",1,(r,a)=>Vec2(Point(Key(r,"_point"))-Point(Key(r,"_prevPoint")),Arg(a,0)));
            if(ModernEvents) {
                InputMethod(prototype,"getUILocationX",0,(r,a)=>InputPoint(Point(Key(r,"_point"))).x);
                InputMethod(prototype,"getUILocationY",0,(r,a)=>InputPoint(Point(Key(r,"_point"))).y);
                InputMethod(prototype,"getUIDelta",1,(r,a)=>Vec2(InputPoint(Point(Key(r,"_point")))
                    -InputPoint(Point(Key(r,"_prevPoint"))),Arg(a,0)));
            }
        }

        static void InstallInputEvents(object eventClass, Record eventProto)
        {
            InstallTouch();
            if(!ModernEvents){V.WriteProperty(eventClass,"TOUCH","touch");V.WriteProperty(eventClass,"MOUSE","mouse");}
            string prefix=ModernEvents ? "cc." : "cc.Event.";
            var touchEventClass=V.BindDeclaredConstructor(prefix+"EventTouch",(r,a)=>{
                object code=ModernEvents ? Arg(a,2) : (object)0;
                EventInit(r,new[]{ModernEvents ? code : "touch",Arg(a,1)});
                V.WriteProperty(r,"_eventCode",code);
                V.WriteProperty(r,"_touches",V.IsNullish(Arg(a,0)) ? new Values() : a[0]);
                V.WriteProperty(r,"touch",null);
                if(ModernEvents) {
                    V.WriteProperty(r,"_allTouches",V.IsUndefined(Arg(a,3)) ? new Values() : a[3]);
                    V.WriteProperty(r,"simulate",false);V.WriteProperty(r,"preventSwallow",false);V.WriteProperty(r,"windowId",0);
                } else V.WriteProperty(r,"currentTouch",null);
                return V.Undefined;
            });
            var proto=(Record)Key(touchEventClass,"prototype");
            proto.Prototype=eventProto;
            V.WriteProperty(touchEventClass,"MAX_TOUCHES",5);
            InputMethod(proto,"getEventCode",0,(r,a)=>Key(r,"_eventCode"));
            InputMethod(proto,"getTouches",0,(r,a)=>Key(r,"_touches"));
            if(ModernEvents) InputMethod(proto,"getAllTouches",0,(r,a)=>Key(r,"_allTouches"));
            else {
                string[] codes={"BEGAN","MOVED","ENDED","CANCELED"};
                for(int i=0;i<codes.Length;i++)V.WriteProperty(touchEventClass,codes[i],i);
                InputSetter(proto,"_setEventCode",1,(r,a)=>V.WriteProperty(r,"_eventCode",Arg(a,0)));
                InputSetter(proto,"_setTouches",1,(r,a)=>V.WriteProperty(r,"_touches",Arg(a,0)));
            }
            InputSetter(proto,"setLocation",2,(r,a)=>{
                object t=Key(r,"touch");
                if(!V.IsNullish(t))V.InvokeMember(t,"setTouchInfo",new[]{(object)V.InvokeMember(t,"getID",Array.Empty<object>()),Arg(a,0),Arg(a,1)});
            });
            foreach(string member in new[]{"getLocation","getLocationInView","getPreviousLocation","getStartLocation","getDelta","getID","getLocationX","getLocationY",
                                           "getUILocation","getUIStartLocation","getUIDelta"}) {
                if(!ModernEvents && member.StartsWith("getUI",StringComparison.Ordinal))continue;
                InputMethod(proto,member,1,(r,a)=>{
                    object t=Key(r,"touch");
                    if(!V.IsNullish(t))return (object)V.InvokeMember(t,member,a);
                    if(member=="getID")return null;
                    if(member=="getLocationX"||member=="getLocationY")return 0;
                    return Vec2(Vector2.zero);
                });
            }
            foreach(string axis in new[]{"x","y"}) InputMethod(proto,"getDelta"+axis.ToUpperInvariant(),0,
                (r,a)=>Field((object)V.InvokeMember(r,"getDelta",Array.Empty<object>()),axis));
            InstallMouseEvent(prefix,eventProto);
        }

        static void InstallMouseEvent(string prefix,Record eventProto)
        {
            var mouseEventClass=V.BindDeclaredConstructor(prefix+"EventMouse",(r,a)=>{
                EventInit(r,new[]{ModernEvents ? Arg(a,0) : "mouse",Arg(a,1)});
                V.WriteProperty(r,"_eventType",Arg(a,0));
                V.WriteProperty(r,"_button",ModernEvents ? -1 : 0);
                var previous=ModernEvents ? Point(Arg(a,2)) : Vector2.zero;
                V.WriteProperty(r,"_prevX",previous.x);V.WriteProperty(r,"_prevY",previous.y);
                foreach(string field in new[]{"_x","_y","_scrollX","_scrollY"})V.WriteProperty(r,field,0);
                if(ModernEvents){V.WriteProperty(r,"windowId",V.IsNullish(Arg(a,3)) ? (object)0 : a[3]);V.WriteProperty(r,"preventSwallow",false);}
                return V.Undefined;
            });
            var proto=(Record)Key(mouseEventClass,"prototype");
            proto.Prototype=eventProto;
            string[] buttons={"BUTTON_LEFT","BUTTON_MIDDLE","BUTTON_RIGHT","BUTTON_4","BUTTON_5","BUTTON_6","BUTTON_7","BUTTON_8"};
            for(int i=0;i<buttons.Length;i++)V.WriteProperty(mouseEventClass,buttons[i],i);
            if(ModernEvents)V.WriteProperty(mouseEventClass,"BUTTON_MISSING",-1);
            else {
                string[] codes={"NONE","DOWN","UP","MOVE","SCROLL"};
                for(int i=0;i<codes.Length;i++)V.WriteProperty(mouseEventClass,codes[i],i);
            }
            InputSetter(proto,"setButton",1,(r,a)=>V.WriteProperty(r,"_button",Arg(a,0)));
            foreach(var member in new[]{("getButton","_button"),("getScrollX","_scrollX"),("getScrollY","_scrollY"),
                                       ("getLocationX","_x"),("getLocationY","_y")})
                InputMethod(proto,member.Item1,0,(r,a)=>Key(r,member.Item2));
            foreach(var member in new[]{("setLocation","_x","_y"),("_setPrevCursor","_prevX","_prevY"),("setScrollData","_scrollX","_scrollY")})
                InputSetter(proto,member.Item1,2,(r,a)=>{V.WriteProperty(r,member.Item2,Arg(a,0));V.WriteProperty(r,member.Item3,Arg(a,1));});
            Vector2 Position(object r) => new Vector2(Field(r,"_x"),Field(r,"_y"));
            Vector2 Previous(object r) => new Vector2(Field(r,"_prevX"),Field(r,"_prevY"));
            InputMethod(proto,"getLocation",1,(r,a)=>Vec2(Position(r),Arg(a,0)));
            InputMethod(proto,"getPreviousLocation",1,(r,a)=>Vec2(Previous(r),Arg(a,0)));
            InputMethod(proto,"getLocationInView",1,(r,a)=>Vec2(new Vector2(Field(r,"_x"),InputHeight-Field(r,"_y")),Arg(a,0)));
            InputMethod(proto,"getDelta",1,(r,a)=>Vec2(Position(r)-Previous(r),Arg(a,0)));
            InputMethod(proto,"getDeltaX",0,(r,a)=>Position(r).x-Previous(r).x);
            InputMethod(proto,"getDeltaY",0,(r,a)=>Position(r).y-Previous(r).y);
            if(ModernEvents) {
                InputMethod(proto,"getUILocation",1,(r,a)=>Vec2(InputPoint(Position(r)),Arg(a,0)));
                InputMethod(proto,"getUIPreviousLocation",1,(r,a)=>Vec2(InputPoint(Previous(r)),Arg(a,0)));
                InputMethod(proto,"getUIDelta",1,(r,a)=>Vec2(InputPoint(Position(r))-InputPoint(Previous(r)),Arg(a,0)));
                foreach(string member in new[]{"getUIDelta","getUILocation"})
                    foreach(string axis in new[]{"x","y"}) InputMethod(proto,member+axis.ToUpperInvariant(),0,
                        (r,a)=>Field((object)V.InvokeMember(r,member,Array.Empty<object>()),axis));
            }
        }

        static object InputEvent(int index,PointerEventData data)
        {
            string type=PointerNames[index];
            Vector2 Coordinates(Vector2 pixels) => ModernEvents ? pixels : InputPoint(pixels);
            var point=Coordinates(data.position);
            var previous=Coordinates(data.position-data.delta);
            object evt;
            if(index<4) {
                int id=data.pointerId<0 ? 0 : data.pointerId;
                if(index==0 || !activeTouches.TryGetValue(id,out var touch)) {
                    touch=(object)V.Construct(EngineClass("Touch"),new object[]{point.x,point.y,id});
                    SavePoint(touch,"_startPoint",Coordinates(index==0 ? data.position : data.pressPosition));
                    activeTouches[id]=touch;
                }
                SavePoint(touch,"_prevPoint",previous);SavePoint(touch,"_point",point);
                if(index>=2)activeTouches.Remove(id);
                evt=(object)V.Construct(InputEventClass("EventTouch"),new object[]{new Values{touch},true,type,new Values(activeTouches.Values)});
                V.WriteProperty(evt,"touch",touch);
                if(!ModernEvents) {V.WriteProperty(evt,"currentTouch",touch);V.WriteProperty(evt,"_eventCode",index);}
            } else {
                object code=ModernEvents ? (object)type : index==4 ? 1 : index==8 ? 2 : index==9 ? 4 : 3;
                evt=(object)V.Construct(InputEventClass("EventMouse"),new object[]{code,true});
                V.WriteProperty(evt,"_x",point.x);V.WriteProperty(evt,"_y",point.y);
                V.WriteProperty(evt,"_prevX",previous.x);V.WriteProperty(evt,"_prevY",previous.y);
                int button=data.button==PointerEventData.InputButton.Right ? 2 : data.button==PointerEventData.InputButton.Middle ? 1 : 0;
                V.WriteProperty(evt,"_button",button);
                V.WriteProperty(evt,"_scrollX",data.scrollDelta.x);V.WriteProperty(evt,"_scrollY",data.scrollDelta.y);
            }
            V.WriteProperty(evt,"type",type);
            return evt;
        }

        static readonly Dictionary<int,List<GameObject>> claimedTouches = new Dictionary<int,List<GameObject>>();
        internal static void ReleaseInput(GameObject go)
        {
            foreach(int id in new List<int>(claimedTouches.Keys)) {
                var claims=claimedTouches[id];
                claims.Remove(go);
                if(claims.Count==0){claimedTouches.Remove(id);activeTouches.Remove(id);}
            }
        }

        static List<GameObject> HitNodes(GameObject first,PointerEventData data)
        {
            var targets=new List<GameObject>{first};
            if(!EventSystem.current)return targets;
            var hits=new List<RaycastResult>();
            EventSystem.current.RaycastAll(data,hits);
            bool found=false;
            foreach(var hit in hits) {
                if(!hit.gameObject)continue;
                var bridge=hit.gameObject.GetComponentInParent<CreatorNodePointer>();
                if(!bridge || !bridge.isActiveAndEnabled)continue;
                if(bridge.gameObject==first)found=true;
                else if(found && !targets.Contains(bridge.gameObject))targets.Add(bridge.gameObject);
            }
            return targets;
        }

        // The touches held by nodes below ``inside`` end as cancelled.
        internal static void CancelTouches(Transform inside,PointerEventData data)
        {
            int id=data.pointerId<0 ? 0 : data.pointerId;
            if(!claimedTouches.TryGetValue(id,out var claims))return;
            foreach(var go in claims.ToArray()) {
                if(!go || go.transform==inside || !go.transform.IsChildOf(inside))continue;
                claims.Remove(go);
                var evt=InputEvent(1,data);
                V.WriteProperty(evt,"type",PointerNames[3]);
                if(!ModernEvents)V.WriteProperty(evt,"_eventCode",3);
                Dispatch(BindNode(go),evt);
            }
        }

        internal static bool PassesTouch(GameObject go)
        {
            var state=Reference(BindNode(go));
            return !ModernEvents && (state.SystemPaused || !state.SwallowTouches ||
                state.Listeners==null || !state.Listeners.Exists(l=>IsPointer(l.Type) && IsTouch(l.Type)));
        }

        internal static void Pointer(GameObject first,int index,PointerEventData data)
        {
            int id=data.pointerId<0 ? 0 : data.pointerId;
            bool touch=index<4, press=index==0, release=index==2 || index==3;
            List<GameObject> targets;
            var hits=HitNodes(first,data);
            if(touch && !press) {
                if(!claimedTouches.TryGetValue(id,out var claims))return;
                targets=new List<GameObject>(claims);
                if(release)claimedTouches.Remove(id);
            } else targets=hits;
            if(press)claimedTouches[id]=new List<GameObject>();
            object evt=InputEvent(index,data);
            // The top Unity handler receives the pointer. Source listeners can allow it to continue
            // through the raycast stack. Keep press ownership until the same finger moves or ends.
            foreach(var go in targets) {
                if(!go || !go.activeInHierarchy)continue;
                var node=BindNode(go);
                var state=Reference(node);
                if(state.SystemPaused || state.Listeners==null ||
                   !state.Listeners.Exists(l=>IsPointer(l.Type) && IsTouch(l.Type)==touch))continue;
                int kind=index;
                if(release && go!=first)kind=hits.Contains(go) && index==2 ? 2 : 3;
                V.WriteProperty(evt,"type",PointerNames[kind]);
                if(!ModernEvents && touch)V.WriteProperty(evt,"_eventCode",kind);
                V.WriteProperty(evt,ModernEvents ? "propagationStopped" : "_propagationStopped",false);
                V.WriteProperty(evt,ModernEvents ? "propagationImmediateStopped" : "_propagationImmediateStopped",false);
                if(ModernEvents)V.WriteProperty(evt,"preventSwallow",false);
                if(press && claimedTouches.TryGetValue(id,out var owners))owners.Add(go);
                Dispatch(node,evt);
                if(ModernEvents ? !V.Truth(Key(evt,"preventSwallow")) : !touch || state.SwallowTouches)break;
            }
            if(press && claimedTouches.TryGetValue(id,out var remaining) && remaining.Count==0) {
                claimedTouches.Remove(id);activeTouches.Remove(id);
            }
        }
    }
}
