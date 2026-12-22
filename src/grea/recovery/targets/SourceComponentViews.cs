using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.CompilerServices;
using TMPro;
using UnityEngine;
using UnityEngine.UI;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using Values = @@NAMESPACE@@.@@ADAPTER@@Array;
using Entry = Grea.SourceSceneLifecycle.Entry;
using Binding = Grea.RecoveredSourceNode.Binding;
using Object = UnityEngine.Object;

namespace Grea
{
    internal static class SourceComponentViews
    {
        static readonly ConditionalWeakTable<Object,Record> assets = new ConditionalWeakTable<Object,Record>();
        sealed class NativeAsset { internal Object value; internal int references; }
        static readonly HashSet<Record> retainedAssets = new HashSet<Record>();
        static readonly ConditionalWeakTable<Record,NativeAsset> nativeAssets = new ConditionalWeakTable<Record,NativeAsset>();
        static readonly ConditionalWeakTable<Record,Record> transformSizes = new ConditionalWeakTable<Record,Record>();
        static readonly ConditionalWeakTable<Record,Record> transformAnchors = new ConditionalWeakTable<Record,Record>();
        static readonly ConditionalWeakTable<Record,Record> rendererColors = new ConditionalWeakTable<Record,Record>();
        static object CC => (object)V.GlobalValue("cc");
        static object Arg(object[] args, int i = 0) => i < args.Length ? args[i] : (object)V.Undefined;
        static float Number(object n) => (float)V.ToNumber(n);
        internal static object Factory(string method, params object[] args) => V.InvokeMember(CC, method, args);
        internal static object ColorValue(Color32 c) => Factory("color", (int)c.r, (int)c.g, (int)c.b, (int)c.a);
        static object Class(string path)
        {
            V.DeclareHostPath(path);
            var parts = path.Split('.');
            object current = V.GlobalValue(parts[0]);
            for (int i = 1; i < parts.Length; i++) current = V.Index(current, parts[i]);
            return current;
        }
        static Record Prototype(string path) => (Record)V.Index(Class(path), "prototype");
        internal static Record Create(string path) => new Record(Prototype(path));
        static Entry EntryOf(object r) => SourceSceneLifecycle.Lookup(r) ?? throw V.ThrowError("TypeError", "Expected a source component instance");
        static bool IsDestroyed(object r) => r is Record && (V.UInt32((object)V.Index(r,"_objFlags")) & 1) != 0;
        static GameObject Node(object r) => SourceEngineNodes.NativeNode(r);
        static void Method(string path, int arity, Func<object,object[],object> method) =>
            V.BindHostPath(path, V.HostFunction(arity, method));
        static void Property(string path, string name, Func<object,object> get, Action<object,object> set = null) =>
            SourceEngineNodes.Property(Prototype(path), name, get, set);

        static RectTransform UIRect(object component) => EntryOf(component).Owner.transform as RectTransform
            ?? throw V.ThrowError("Error","Source UITransform has no Unity RectTransform");
        static void UISize(object component,float width,float height,bool notify)
        {
            var rect=UIRect(component);if(rect.rect.width==width && rect.rect.height==height)return;
            rect.SetSizeWithCurrentAnchors(RectTransform.Axis.Horizontal,width);
            rect.SetSizeWithCurrentAnchors(RectTransform.Axis.Vertical,height);
            if(notify)V.InvokeMember(SourceEngineNodes.BindNode(rect.gameObject),"emit",new object[]{"size-changed"});
        }
        static void UIAnchor(object component,float x,float y,bool notify)
        {
            var rect=UIRect(component);if(rect.pivot.x==x && rect.pivot.y==y)return;
            rect.pivot=new Vector2(x,y);
            if(notify)V.InvokeMember(SourceEngineNodes.BindNode(rect.gameObject),"emit",new object[]{"anchor-changed",UIAnchorValue(component)});
        }
        static Record UISizeValue(object component) => transformSizes.GetValue((Record)component, _ => {
            var value=(Record)Factory("size",0,0);
            SourceEngineNodes.Property(value,"width",r=>(double)UIRect(component).rect.width,(r,v)=>UISize(component,Number(v),UIRect(component).rect.height,false));
            SourceEngineNodes.Property(value,"height",r=>(double)UIRect(component).rect.height,(r,v)=>UISize(component,UIRect(component).rect.width,Number(v),false));
            return value;
        });
        static Record UIAnchorValue(object component) => transformAnchors.GetValue((Record)component, _ => {
            var value=(Record)Factory("v2",0,0);
            SourceEngineNodes.Property(value,"x",r=>(double)UIRect(component).pivot.x,(r,v)=>UIAnchor(component,Number(v),UIRect(component).pivot.y,false));
            SourceEngineNodes.Property(value,"y",r=>(double)UIRect(component).pivot.y,(r,v)=>UIAnchor(component,UIRect(component).pivot.x,Number(v),false));
            return value;
        });
        static void InstallUITransform()
        {
            const string path="cc.UITransform";
            void BindToNode(object component, object value) {
                object node=V.Index(component,"node");
                V.WriteProperty((object)V.Index(node,"_uiProps"),"uiTransformComp",value);
            }
            Method(path+".prototype.__preload",0,(r,a)=>{BindToNode(r,r);return V.Undefined;});
            Method(path+".prototype.onDestroy",0,(r,a)=>{BindToNode(r,null);return V.Undefined;});
            Property(path,"width",r=>(double)UIRect(r).rect.width,(r,v)=>UISize(r,Number(v),UIRect(r).rect.height,true));
            Property(path,"height",r=>(double)UIRect(r).rect.height,(r,v)=>UISize(r,UIRect(r).rect.width,Number(v),true));
            Property(path,"anchorX",r=>(double)UIRect(r).pivot.x,(r,v)=>UIAnchor(r,Number(v),UIRect(r).pivot.y,true));
            Property(path,"anchorY",r=>(double)UIRect(r).pivot.y,(r,v)=>UIAnchor(r,UIRect(r).pivot.x,Number(v),true));
            Property(path,"contentSize",UISizeValue,(r,v)=>UISize(r,Number(V.Index(v,"width")),Number(V.Index(v,"height")),true));
            Property(path,"anchorPoint",UIAnchorValue,(r,v)=>UIAnchor(r,Number(V.Index(v,"x")),Number(V.Index(v,"y")),true));
            Method(path+".prototype.setContentSize",2,(r,a)=>{
                var first=Arg(a);bool pair=!V.IsUndefined(Arg(a,1));
                UISize(r,Number(pair?first:V.Index(first,"width")),Number(pair?Arg(a,1):V.Index(first,"height")),true);return V.Undefined;
            });
            Method(path+".prototype.setAnchorPoint",2,(r,a)=>{
                var first=Arg(a);bool pair=!V.IsUndefined(Arg(a,1));
                UIAnchor(r,Number(pair?first:V.Index(first,"x")),Number(pair?Arg(a,1):V.Index(first,"y")),true);return V.Undefined;
            });
            foreach(bool toWorld in new[]{false,true})
                Method(path+".prototype."+(toWorld?"convertToWorldSpaceAR":"convertToNodeSpaceAR"),2,
                    (r,a)=>SourceEngineNodes.ConvertUITransformPoint(UIRect(r).gameObject,Arg(a),Arg(a,1),toWorld));
        }

        static Record RendererColor(object component) => rendererColors.GetValue((Record)component, _ => {
            var native=EntryOf(component).Spec.native as Graphic;
            return (Record)ColorValue(native ? (Color32)native.color : new Color32(255,255,255,255));
        });
        static void SetRendererColor(object component,object value)
        {
            var color=RendererColor(component);
            foreach(string name in new[]{"r","g","b","a"}) V.WriteProperty(color,name,(object)V.Index(value,name));
            byte Channel(string name) => (byte)Mathf.Clamp(Number((object)V.Index(color,name)),0,255);
            var tint=new Color32(Channel("r"),Channel("g"),Channel("b"),Channel("a"));
            var native=EntryOf(component).Spec.native;
            if (native is Graphic graphic && graphic) graphic.color=tint;
            if (native is CreatorSpinePlayback spine && spine) spine.SetTint(tint);
        }

        internal static object NativeFieldReference(Object asset,Binding binding)
        {
            var value=Reference(asset,binding);
            CreatorAssetPackages.RegisterNativeView(value,asset);
            return value;
        }

        internal static object Reference(Object asset,Binding binding = null)
        {
            if (asset is GameObject go) return go.scene.IsValid() ? SourceEngineNodes.BindNode(go) : SourceEngineNodes.BindPrefab(go);
            if (asset is Transform transform) return SourceEngineNodes.BindNode(transform.gameObject);
            return assets.GetValue(asset, a => {
                string type = a is Sprite ? "cc.SpriteFrame" : a is Texture ? "cc.Texture2D" : a is Material ? "cc.Material" : a is AudioClip ? "cc.AudioClip" : a is Font ? "cc.TTFFont" : a is TMP_FontAsset ? "cc.BitmapFont" : binding?.nativeAssetField==Binding.AssetField.SkeletonData ? "sp.SkeletonData" : "cc.Asset";
                var view = Create(type);
                nativeAssets.Add(view, new NativeAsset { value = a });
                view.Add("name", a.name);
                if (a is Sprite sprite) {
                    view.Add("getRect", V.HostFunction(0,(r,args) => { var area = CreatorAssetIndex.SourceRect(sprite); return new Record {{"x",area.x},{"y",area.y},{"width",area.width},{"height",area.height}}; }));
                    var original = binding?.originalFrameSize ?? Vector2.zero;
                    if (original.x<=0 || original.y<=0) original=CreatorAssetIndex.SourceRect(sprite).size;
                    view.Add("getOriginalSize", V.HostFunction(0,(r,args) => new Record {{"width",original.x},{"height",original.y}}));
                }
                SourceEngineNodes.Property(view, "refCount", r => nativeAssets.GetValue((Record)r, _ => new NativeAsset()).references);
                view.Add("addRef", V.HostFunction(0,(r,args) => {
                    var record = (Record)r;
                    ++nativeAssets.GetValue(record, _ => new NativeAsset()).references;
                    retainedAssets.Add(record);
                    return r;
                }));
                view.Add("decRef", V.HostFunction(1,(r,args) => {
                    var record = (Record)r; var retained = nativeAssets.GetValue(record, _ => new NativeAsset());
                    if (retained.references > 0) --retained.references;
                    if (retained.references == 0 && !Equals(Arg(args), false)) retainedAssets.Remove(record);
                    return r;
                }));
                return view;
            });
        }
        internal static T NativeAssetOf<T>(object value) where T : Object
        {
            if (V.IsNullish(value)) return null;
            if (CreatorAssetPackages.Native(value) is T loadedAsset) return loadedAsset;
            if (value is Record r && nativeAssets.TryGetValue(r, out var a) && a.value is T native) return native;
            throw V.HostNotBound("cc." + typeof(T).Name + ".nativeAsset");
        }
        static object Find(object path, GameObject root, bool global)
        {
            if (!root) return null;
            string name = V.ToStringValue(path);
            if (global && name.StartsWith("/", StringComparison.Ordinal)) { root = SourceSceneLifecycle.Scene; name = name.Substring(1); }
            if (name.Length == 0) return SourceEngineNodes.BindNode(root);
            var found = root.transform.Find(name);
            return found ? SourceEngineNodes.BindNode(found.gameObject) : null;
        }
        internal static RecoveredSourceNode Marker(GameObject go)
        {
            var marker = go.GetComponent<RecoveredSourceNode>();
            return marker ? marker : go.AddComponent<RecoveredSourceNode>();
        }

        internal static void Install(bool creator38, bool usesResolutionPolicies)
        {
            retainedAssets.Clear();
            double clockStart = Time.realtimeSinceStartupAsDouble;
            int frameStart = Time.frameCount;
            Method("cc.director.getTotalTime", 0, (r,a) => (Time.realtimeSinceStartupAsDouble - clockStart) * 1000.0);
            Method("cc.director.getDeltaTime", 0, (r,a) => (double)Time.deltaTime);
            Method("cc.director.getTotalFrames", 0, (r,a) => Time.frameCount - frameStart);
            CreatorComponentTypes.Install(creator38);
            if (creator38) {
                InstallUITransform();
                Property("cc.UIRenderer","color",RendererColor,SetRendererColor);
            }
            CreatorWidget.Install(creator38);
            if (creator38) {
                double rate=60, frameTime=1000.0/60;
                void SetFrameRate(object value) {
                    double next = V.TypeOf(value)=="number" ? V.ToNumber(value)
                        : V.ToNumber(V.CallFunction((object)V.GlobalValue("parseInt"),V.Undefined,value,10));
                    if (V.TypeOf(value)!="number" && double.IsNaN(next)) next=60;
                    rate=next;frameTime=1000.0/next;
                    if (!double.IsNaN(next) && !double.IsInfinity(next) && next>0)
                        Application.targetFrameRate=Math.Max(1,(int)Math.Min(next,Int32.MaxValue));
                }
                var game=(Record)V.Index(CC,"game");
                SourceEngineNodes.Property(game,"frameRate",r=>rate,(r,value)=>SetFrameRate(value));
                SourceEngineNodes.Property(game,"frameTime",r=>frameTime,(r,value)=>frameTime=V.ToNumber(value));
                Method("cc.game.setFrameRate",1,(r,a)=>{SetFrameRate(Arg(a));return V.Undefined;});
                Method("cc.game.getFrameRate",0,(r,a)=>rate);
            } else {
                Method("cc.game.setFrameRate", 1, (r,a) => { Application.targetFrameRate = (int)Number(Arg(a)); return V.Undefined; });
                Method("cc.game.end", 0, (r,a) => { Application.Quit(); return V.Undefined; });
            }
            if (!usesResolutionPolicies) {
                Method("cc.view.getDesignResolutionSize", 0, (r,a) => {
                    var size = (object)V.Index(r,"_designResolutionSize");
                    return Factory("size", (object)V.Index(size,"width"), (object)V.Index(size,"height"));
                });
                Method("cc.view.getVisibleSize", 0, (r,a) => {
                    object rect = V.Index(r,"_viewportRect");
                    return Factory("size", Number((object)V.Index(rect,"width")) / Number((object)V.Index(r,"_scaleX")),
                        Number((object)V.Index(rect,"height")) / Number((object)V.Index(r,"_scaleY")));
                });
                Method("cc.view.getScaleX", 0, (r,a) => V.Index(r, "_scaleX"));
                Method("cc.view.getScaleY", 0, (r,a) => V.Index(r, "_scaleY"));
            }
            if (creator38) Method("cc.Node.prototype.stopAllActions", 0, (r,a) =>
                V.InvokeMember((object)V.Index(CC,"Tween"),"stopAllByTarget",new object[]{r}));
            Method("cc.find", 2, (r,a) => Find(Arg(a), V.IsNullish(Arg(a,1)) ? SourceSceneLifecycle.Scene : Node(a[1]), true));
            if (creator38) {
                Property("cc.Node","layer",r=>(double)Marker(Node(r)).sourceLayer,(r,v)=>{
                    var marker=Marker(Node(r));long value=V.UInt32(v);
                    if(marker.sourceLayer==value)return;
                    marker.sourceLayer=value;V.InvokeMember(r,"emit",new object[]{"layer-changed",(double)value});
                });
                V.BindHostPath("cc.Node.EventType.LAYER_CHANGED","layer-changed");
            } else {
                Property("cc.Node","_cullingMask",r=>{
                    for(object p=r;p!=null;p=(object)V.Index(p,"parent")){
                        var m=Node(p).GetComponent<RecoveredSourceNode>();
                        if(m && m.sourceGroupIndex!=0)return 1 << m.sourceGroupIndex;
                    }
                    return 1;
                });
                Property("cc.Node","is3DNode",r=>Marker(Node(r)).sourceIs3D,(r,v)=>Marker(Node(r)).sourceIs3D=V.Truth(v));
                Property("cc.Node","groupIndex",r=>Marker(Node(r)).sourceGroupIndex,(r,v)=>{
                    Marker(Node(r)).sourceGroupIndex=(int)V.UInt32(v);CreatorCamera24.Queue(Node(r));V.InvokeMember(r,"emit",new object[]{"group-changed",r});
                });
                object game=(object)V.Index((object)V.GlobalValue("cc"),"game");
                Property("cc.Node","group",r=>{
                    var groups=(object)V.Index(game,"groupList") as System.Collections.IList;int i=Marker(Node(r)).sourceGroupIndex;
                    return groups!=null && i>=0 && i<groups.Count ? groups[i] : "";
                },(r,v)=>{
                    var groups=(object)V.Index(game,"groupList") as System.Collections.IList;
                    V.WriteProperty(r,"groupIndex",groups?.IndexOf(v) ?? -1);
                });
                V.BindHostPath("cc.Node.EventType.GROUP_CHANGED","group-changed");
            }
            Property("cc.Node", "opacity", r => (int)Marker(Node(r)).sourceOpacity, (r,v) => {
                var node = Marker(Node(r)); var opacity = (byte)Mathf.Clamp(Number(v), 0, 255);
                var group = node.GetComponent<CanvasGroup>();
                if (!group) group = node.gameObject.AddComponent<CanvasGroup>();
                group.alpha = opacity / 255f; node.sourceOpacity = opacity;
            });
            Property("cc.Node", "color", r => ColorValue(Marker(Node(r)).sourceColor), (r,v) => {
                byte Channel(string k) => (byte)Mathf.Clamp(Number((object)V.Index(v,k)), 0, 255);
                var color = new Color32(Channel("r"), Channel("g"), Channel("b"), Channel("a"));
                var node = Marker(Node(r)); node.sourceColor = color;
                var graphic = node.GetComponent<Graphic>(); if (graphic) graphic.color = color;
                SourceSceneLifecycle.TintLabels(node,color);
            });
            Property("cc.Node", creator38 ? "components" : "_components", r => SourceSceneLifecycle.ComponentList(Node(r)));
            Method("cc.Node.prototype.removeComponent", 1, (r,a) => {
                object value = Arg(a);
                var entry = SourceSceneLifecycle.Lookup(value);
                if (entry == null && V.Truth(value)) entry = SourceSceneLifecycle.Lookup(SourceSceneLifecycle.Components(Node(r),value,false,false));
                if (entry != null) V.InvokeMember(entry.Value, "destroy", Array.Empty<object>());
                return V.Undefined;
            });
            foreach (var path in new[]{"cc.Node", "cc.Component"}) {
                bool component = path == "cc.Component";
                GameObject Target(object r) => component ? EntryOf(r).Owner.gameObject : Node(r);
                foreach (var name in new[]{"getComponent","getComponents","getComponentInChildren","getComponentsInChildren"}) {
                    bool children = name.EndsWith("InChildren", StringComparison.Ordinal), all = name.StartsWith("getComponents", StringComparison.Ordinal);
                    Method(path + ".prototype." + name, 1, (r,a) => SourceSceneLifecycle.Components(Target(r), Arg(a), children, all));
                }
                Method(path + ".prototype.addComponent", 1, (r,a) => SourceSceneLifecycle.Add(Target(r), Arg(a)));
            }
            Method("cc.Component.prototype.schedule", 4, (r,a) => {
                SourceSceneLifecycle.Schedule(EntryOf(r),Arg(a),V.ToNumber(Arg(a,1)),V.ToNumber(Arg(a,2)),V.ToNumber(Arg(a,3)));
                return V.Undefined;
            });
            Method("cc.Component.prototype.scheduleOnce", 2, (r,a) => {
                SourceSceneLifecycle.Schedule(EntryOf(r),Arg(a),0,0,V.ToNumber(Arg(a,1)));
                return V.Undefined;
            });
            Method("cc.Component.prototype.unschedule", 1, (r,a) => {
                SourceSceneLifecycle.Unschedule(EntryOf(r),Arg(a)); return V.Undefined;
            });
            Method("cc.Component.prototype.unscheduleAllCallbacks", 0, (r,a) => {
                SourceSceneLifecycle.Unschedule(EntryOf(r)); return V.Undefined;
            });
            Method("cc.Component.prototype.destroy", 0, (r,a) => {
                // The source can retain a component after its owning node has
                // completed deferred destruction and released the live entry.
                bool queued = !IsDestroyed(r) && SourceSceneLifecycle.QueueDestroy(EntryOf(r));
                return creator38 ? (object)queued : V.Undefined;
            });
            Property("cc.Component", "name", r => {
                object explicitName = V.Index(r, "_name");
                if (V.Truth(explicitName)) return explicitName;
                object js = V.Index(CC, "js");
                string qualifiedName = V.ToStringValue((object)V.InvokeMember(js, "getClassName", new[] { r }));
                string className = qualifiedName.Substring(qualifiedName.LastIndexOf('.') + 1);
                object node = V.Index(r, "node");
                if (creator38 && V.IsNullish(node)) return className;
                return V.ToStringValue((object)V.Index(node, "name")) + "<" + className + ">";
            }, (r,v) => V.WriteProperty(r, "_name", v));
            Property("cc.Component", "isValid", r => !IsDestroyed(r));
            Property("cc.Component", "uuid", r => V.Index(r,"_id"));
            Property("cc.Component", "_isOnLoadCalled", r => V.UInt32((object)V.Index(r,"_objFlags")) & 16384);
            Property("cc.Component", "enabled", r => V.Index(r, "_enabled"), (r,v) => {
                var entry = SourceSceneLifecycle.Lookup(r);
                if (entry == null) V.WriteProperty(r,"_enabled",V.Truth(v));
                else SourceSceneLifecycle.SetEnabled(entry, V.Truth(v));
            });
            Property("cc.Component", "enabledInHierarchy", r => EntryOf(r).Active && V.Truth((object)V.Index(r,"_enabled")));
            CreatorCustomGraphic.Open(creator38);
            CreatorComponentState.Install();

        }

        internal static void Initialize(Entry e, Dictionary<string,object> local)
        {
            var go = e.Owner.gameObject;
            switch (e.NativeKind ?? e.Spec.type) {
                case "cc.UITransform":
                    var rect=go.transform as RectTransform;
                    if (!rect) throw V.ThrowError("Error","Source UITransform has no Unity RectTransform");
                    if (e.Spec.id.StartsWith("runtime:",StringComparison.Ordinal)) {
                        rect.SetSizeWithCurrentAnchors(RectTransform.Axis.Horizontal,100);
                        rect.SetSizeWithCurrentAnchors(RectTransform.Axis.Vertical,100);
                        rect.pivot=new Vector2(.5f,.5f);
                    }
                    e.Spec.native=rect;break;
                case "cc.RenderComponent":
                case "cc.UIRenderer":
                    var graphic=go.GetComponent<CreatorCustomGraphic>() ?? go.AddComponent<CreatorCustomGraphic>();
                    e.Spec.native=graphic;graphic.Attach(e.Value);break;
                case "cc.Widget":
                    e.Spec.native=CreatorWidget.Attach(go,e.Value,e.Spec.enabled,e.Spec.widget,e.Spec.native is NativeRectConstraints);
                    break;
                case "cc.Animation":
                    var animation=go.GetComponent<CreatorAnimationPlayback>();
                    if (!animation) animation=go.AddComponent<CreatorAnimationPlayback>();
                    e.Spec.native=animation;animation.Attach(e.Value);animation.enabled=e.Spec.enabled;
                    break;
            }
            CreatorComponentState.Attach(e,local);
            CreatorComponentState.AfterAttach(e);
            if (e.Spec.type=="cc.Canvas") CreatorComponentState.ActivateCanvas(e);
        }

        internal static void SetNativeEnabled(Entry e, bool enabled)
        {
            if (e.Spec.type == "cc.Widget") { CreatorWidget.Enable(e.Value,enabled); return; }
            if (e.NativeKind == "cc.Sprite" && e.Spec.native is Image image) {
                var surface=CreatorFrameImage.Of(image);
                if (surface) surface.enabled=enabled && surface.HasFrame;
                image.enabled = enabled;
                return;
            }
            if (e.NativeKind == "cc.Layout") {
                // The layout the importer set up for this node rests with its source component.
                foreach (var group in e.Owner.GetComponents<NativeChildLayoutGroup>()) {
                    group.enabled=enabled;
                    if (group.TryGetComponent<ContentSizeFitter>(out var fitter)) fitter.enabled=enabled;
                }
            }
            if (e.Spec.native is CreatorStencilMask mask) { mask.SetClippingEnabled(enabled); return; }
            if (e.Spec.native is Renderer renderer) { renderer.enabled=enabled;return; }
            if (e.Spec.native is Rigidbody2D body) { body.simulated=enabled;return; }
            if (e.Spec.native is ParticleSystem particles) { if(enabled)particles.Play(false);else particles.Stop(false);return; }
            if (e.NativeKind == "cc.LabelOutline" && e.Spec.native is TMP_Text face) {
                var outline=face.GetComponent<NativeStaticTextOutline>(); if(outline)outline.enabled=enabled;
                return;
            }
            if (e.Spec.native is Behaviour behaviour && !(behaviour is UnityStaticProgress)) behaviour.enabled = enabled;
        }
        internal static Binding DynamicBinding(GameObject go, object type, @@NAMESPACE@@.@@PROFILE@@.Script script)
        {
            if (script != null) return new Binding { type=script.Uuid, enabled=true, fields=Array.Empty<RecoveredSourceNode.Field>() };
            string name = CreatorComponentTypes.Name(type);
            return name == null ? null : new Binding { type=name, enabled=true, fields=Array.Empty<RecoveredSourceNode.Field>() };
        }
    }
}
