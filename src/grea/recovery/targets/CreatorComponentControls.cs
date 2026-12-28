using System;
using System.Collections;
using System.Linq;
using UnityEngine;
using UnityEngine.UI;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using Values = @@NAMESPACE@@.@@ADAPTER@@Array;

namespace Grea
{
    public static partial class CreatorComponentState
    {
        static Component Control(string type,GameObject go,Component imported)
        {
            switch(type) {
                case "cc.Button":return imported is Button?imported:Ensure<Button>(go);
                case "cc.Toggle":return imported is Toggle?imported:Ensure<Toggle>(go);
                case "cc.ToggleContainer":return Ensure<ToggleGroup>(go);
                case "cc.ScrollView":return Ensure<ScrollRect>(go);
                case "cc.Slider":return Ensure<Slider>(go);
                case "cc.EditBox":return Ensure<InputField>(go);
                case "cc.ProgressBar":return imported is Slider?imported:Ensure<Slider>(go);
                case "cc.BlockInputEvents":
                    var blocker=go.GetComponent<NativeInputBlocker>();
                    if(!blocker){blocker=go.AddComponent<NativeInputBlocker>();blocker.Configure(go.GetComponent<Graphic>());}
                    return blocker;
                case "cc.Layout":
                    var controller=Ensure<NativeStaticLayoutCompletion>(go);
                    if(controller.layouts==null || controller.layouts.Length==0)
                        controller.layouts=new[]{new NativeStaticLayoutCompletion.LayoutSlot{
                            sourceEnabled=true,verticalDirection=1,cellSize=new Vector2(40,40)}};
                    controller.layouts[0].Creator38Grid=Modern;
                    controller.sourceContractConfigured=true;
                    return controller;
                default:return null;
            }
        }

        static object FieldValue(State s,string key) => s.Values.TryGetValue(key,out var v)?v:null;
        static RectTransform Target(object v)
        {
            if(V.IsNullish(v))return null;
            if (v is GameObject go) return go.transform as RectTransform;
            if (v is Component component) return component.transform as RectTransform;
            var e=SourceSceneLifecycle.Lookup(v);
            return e!=null?(RectTransform)e.Owner.transform:SourceEngineNodes.NativeNode(v).transform as RectTransform;
        }
        static void Emit(State s,string name,string list,object argument)
        {
            if(FieldValue(s,list) is IList handlers) SourceEngineNodes.EmitControlEvents(handlers,argument);
            var node=SourceEngineNodes.BindNode(s.Owner);
            V.InvokeMember(node,"emit",new[]{(object)name,argument});
        }

        static void EmitToggleContainer(State toggleState, Toggle toggle)
        {
            var group = toggle.group;
            if (!group || !group.isActiveAndEnabled) return;
            var container = SourceSceneLifecycle.Components(group.gameObject, CreatorComponentTypes.Class("cc.ToggleContainer"), false, false);
            if (container != null && FieldValue(Of(container), "checkEvents") is IList handlers)
                SourceEngineNodes.EmitControlEvents(handlers, toggleState.Entry.Value);
        }

        static void AttachToggleContainer(State state)
        {
            var group = state.As<ToggleGroup>();
            foreach (Transform child in group.transform)
                if (child.TryGetComponent<Toggle>(out var toggle)) toggle.group = group;

            object node = SourceEngineNodes.BindNode(state.Owner);
            object refresh = V.HostFunction(1, (receiver,args) => {
                var child = SourceEngineNodes.NativeNode(Arg(args));
                if (group && child && child.TryGetComponent<Toggle>(out var toggle)) {
                    if (child.transform.parent == group.transform) toggle.group = group;
                    else if (toggle.group == group) toggle.group = null;
                }
                return Undefined;
            });
            V.InvokeMember(node,"on",new[]{"child-added",refresh});
            V.InvokeMember(node,"on",new[]{"child-removed",refresh});
        }

        static void ControlsAttached(string type,State s)
        {
            if(type=="cc.Button") {
                var button=s.As<Button>();
                // A 2.4 script class that extends cc.Button handles its own touches (Creator24Button.js); the Unity control
                // only keeps whether it is interactable.
                if (!Modern && s.Entry.Script!=null) { button.transition=Selectable.Transition.None; return; }
                BindControlSurface(button);
                button.onClick.AddListener(()=>Emit(s,"click","clickEvents",s.Entry.Value));
            }
            if(type=="cc.Toggle") {
                var toggle=s.As<Toggle>();
                var parent=toggle.transform.parent;
                toggle.group=parent ? parent.GetComponent<ToggleGroup>() : null;
                BindControlSurface(toggle);
                toggle.onValueChanged.AddListener(value=>{
                    s.Values["isChecked"] = value;
                    if (value) EmitToggleContainer(s, toggle);
                    Emit(s,"toggle","checkEvents",s.Entry.Value);
                });
            }
            if(type=="cc.ToggleContainer") AttachToggleContainer(s);
            if(type=="cc.ScrollView") BindScrollSurface(s.Owner);
            if(type=="cc.Slider") {
                BindControlSurface(s.As<Slider>());
                s.As<Slider>().onValueChanged.AddListener(v=>Emit(s,"slide","slideEvents",s.Entry.Value));
            }
            if(type=="cc.EditBox") {
                var input=s.As<InputField>();
                if (!input.textComponent) {
                    var child=new GameObject("Text",typeof(RectTransform));child.transform.SetParent(s.Owner.transform,false);
                    var rect=(RectTransform)child.transform;rect.anchorMin=Vector2.zero;rect.anchorMax=Vector2.one;rect.offsetMin=rect.offsetMax=Vector2.zero;
                    var label=child.AddComponent<Text>();label.font=Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf");label.supportRichText=false;
                    input.textComponent=label;
                }
                input.onValueChanged.AddListener(v=>Emit(s,"text-changed","textChanged",v));
                input.onEndEdit.AddListener(v=>Emit(s,"editing-did-ended","editingDidEnded",s.Entry.Value));
            }
        }

        // Creator hears a touch anywhere on the node of a scroll view, also between its items.
        static void BindScrollSurface(GameObject view)
        {
            const string name = "Source scroll area";
            var area = view.transform.Find(name)?.gameObject ?? new GameObject(name, typeof(RectTransform), typeof(NativeInputBlockerSurface), typeof(LayoutElement));
            area.hideFlags = HideFlags.DontSave;
            area.layer = view.layer;
            area.GetComponent<LayoutElement>().ignoreLayout = true;
            var rect = (RectTransform)area.transform;
            rect.SetParent(view.transform, false);
            rect.SetAsFirstSibling();
            rect.anchorMin = Vector2.zero;
            rect.anchorMax = Vector2.one;
            rect.offsetMin = rect.offsetMax = Vector2.zero;
            area.GetComponent<NativeInputBlockerSurface>().canvasRenderer.cullTransparentMesh = false;
        }

        static void BindControlSurface(Selectable button)
        {
            // Creator's hit area is the control node, even when its transition targets a child.
            foreach (Transform child in button.transform) {
                if (!child.TryGetComponent<NativeInputBlockerSurface>(out var surface) || !surface.FollowsControl) continue;
                surface.FollowControl(button);
                return;
            }
            var area = new GameObject("Source button hit area", typeof(RectTransform), typeof(NativeInputBlockerSurface),
                typeof(LayoutElement));
            area.hideFlags = HideFlags.DontSave;
            area.layer = button.gameObject.layer;
            area.GetComponent<LayoutElement>().ignoreLayout = true;
            var rect = (RectTransform)area.transform;
            rect.SetParent(button.transform, false);
            rect.SetAsFirstSibling();
            rect.anchorMin = Vector2.zero;
            rect.anchorMax = Vector2.one;
            rect.offsetMin = rect.offsetMax = Vector2.zero;
            area.GetComponent<NativeInputBlockerSurface>().FollowControl(button);
        }

        static void InstallControls()
        {
            Family("cc.Button");
            Property("interactable",()=>true,(s,v)=>s.As<Selectable>().interactable=V.Truth(v),s=>s.As<Selectable>().interactable);
            Property("transition",()=>0,(s,v)=>s.As<Selectable>().transition=!Modern && s.Entry?.Script!=null?Selectable.Transition.None:I(v)==2?Selectable.Transition.SpriteSwap:I(v)==1?Selectable.Transition.ColorTint:Selectable.Transition.None);
            Property("target",()=>null,(s,v)=>{var target=Target(v);if(target)s.As<Selectable>().targetGraphic=target.GetComponent<Graphic>();});
            Property("clickEvents",()=>new Values());
            Family("cc.Toggle");
            Property("isChecked",()=>true,(s,v)=>{
                var toggle = s.As<Toggle>();
                bool wasChecked = toggle.isOn;
                toggle.SetIsOnWithoutNotify(V.Truth(v));
                if (!wasChecked && toggle.isOn && s.Entry?.Loaded == true) EmitToggleContainer(s, toggle);
            },s=>s.As<Toggle>().isOn);
            Property("checkMark",()=>null,(s,v)=>{var target=Target(v);if(target)s.As<Toggle>().graphic=target.GetComponent<Graphic>();});
            Property("checkEvents",()=>new Values());
            Family("cc.ToggleContainer");
            Property("allowSwitchOff",()=>false,(s,v)=>s.As<ToggleGroup>().allowSwitchOff=V.Truth(v),s=>s.As<ToggleGroup>().allowSwitchOff);
            Property("checkEvents",()=>new Values());
            Property("toggleItems",()=>new Values(),null,s=>{
                var toggles = new Values();
                object type = CreatorComponentTypes.Class("cc.Toggle");
                foreach (Transform child in s.Owner.transform) {
                    object toggle = SourceSceneLifecycle.Components(child.gameObject, type, false, false);
                    if (toggle != null && (!Modern || V.Truth(Index(toggle,"enabled")))) toggles.Add(toggle);
                }
                return toggles;
            });
            Family("cc.Slider");
            Property("progress",()=>.1,(s,v)=>s.As<Slider>().SetValueWithoutNotify(Mathf.Clamp01(F(v))),s=>(double)s.As<Slider>().normalizedValue);
            Property("direction",()=>0,(s,v)=>s.As<Slider>().direction=I(v)==0?Slider.Direction.LeftToRight:Slider.Direction.BottomToTop);
            Property("handle",()=>null,(s,v)=>{
                // Unity moves the handle as soon as it knows it: a saved Prefab keeps the authored place.
                if(!Application.isPlaying)return;
                var handle=Target(v);var slider=s.As<Slider>();
                if(!handle || slider.handleRect==handle){slider.handleRect=handle;return;}
                // Unity stretches the handle across the slider and keeps its authored offset; in Creator the node keeps its
                // size and sits on the slider's axis.
                var size=handle.rect.size;
                slider.handleRect=handle;
                handle.SetSizeWithCurrentAnchors(RectTransform.Axis.Horizontal,size.x);
                handle.SetSizeWithCurrentAnchors(RectTransform.Axis.Vertical,size.y);
                handle.anchoredPosition=Vector2.zero;
            });
            Property("slideEvents",()=>new Values());
            Family("cc.EditBox");
            Property("string",()=>"", (s,v)=>s.As<InputField>().SetTextWithoutNotify(V.ToStringValue(v)),s=>s.As<InputField>().text);
            Property("placeholder",()=>"", (s,v)=>{if(s.As<InputField>().placeholder is Text text)text.text=V.ToStringValue(v);});
            Property("maxLength",()=>20,(s,v)=>s.As<InputField>().characterLimit=Math.Max(0,I(v)));
            Property("textChanged",()=>new Values());Property("editingDidEnded",()=>new Values());
            Method("focus",0,(s,a)=>{s.As<InputField>().ActivateInputField();return Undefined;});
            Method("blur",0,(s,a)=>{s.As<InputField>().DeactivateInputField();return Undefined;});
            Method("isFocused",0,(s,a)=>s.As<InputField>().isFocused);
            Family("cc.Layout");
            NativeStaticLayoutCompletion.LayoutSlot Slot(State s)=>s.As<NativeStaticLayoutCompletion>().layouts[0];
            Property("type",()=>0,(s,v)=>Slot(s).layoutType=I(v));
            Property("resizeMode",()=>0,(s,v)=>Slot(s).resize=I(v));
            Property("spacingX",()=>0,(s,v)=>Slot(s).spacingXY.x=F(v));
            Property("spacingY",()=>0,(s,v)=>Slot(s).spacingXY.y=F(v));
            Property("startAxis",()=>0,(s,v)=>Slot(s).startAxis=I(v));
            Property("horizontalDirection",()=>0,(s,v)=>Slot(s).horizontalDirection=I(v));
            Property("verticalDirection",()=>1,(s,v)=>Slot(s).verticalDirection=I(v));
            Property("constraint",()=>0,(s,v)=>Slot(s).Constraint=I(v));
            Property("constraintNum",()=>2,(s,v)=>Slot(s).ConstraintNum=I(v));
            Property("affectedByScale",()=>false,(s,v)=>Slot(s).affectedByScale=V.Truth(v));
            Property("cellSize",()=>Size(40,40),(s,v)=>Slot(s).cellSize=new Vector2(Axis(v,"width"),Axis(v,"height")));
            Property("paddingLeft",()=>0,(s,v)=>Slot(s).padding.x=F(v));Property("paddingRight",()=>0,(s,v)=>Slot(s).padding.z=F(v));
            Property("paddingTop",()=>0,(s,v)=>Slot(s).padding.w=F(v));Property("paddingBottom",()=>0,(s,v)=>Slot(s).padding.y=F(v));
            Method("updateLayout",0,(s,a)=>{s.As<NativeStaticLayoutCompletion>().ApplyNow();return Undefined;});
            Family("cc.ScrollView");
            Property("content",()=>null,(s,v)=>{var rect=Target(v);var scroll=s.As<ScrollRect>();scroll.content=rect;if(rect)scroll.viewport=rect.parent as RectTransform;});
            Property("horizontal",()=>true,(s,v)=>s.As<ScrollRect>().horizontal=V.Truth(v));
            Property("vertical",()=>true,(s,v)=>s.As<ScrollRect>().vertical=V.Truth(v));
            Property("inertia",()=>true,(s,v)=>s.As<ScrollRect>().inertia=V.Truth(v));
            Property("elastic",()=>true,(s,v)=>s.As<ScrollRect>().movementType=V.Truth(v)?ScrollRect.MovementType.Elastic:ScrollRect.MovementType.Clamped);
            foreach(var endpoint in new[]{"Top","Bottom","Left","Right","TopLeft","TopRight","BottomLeft","BottomRight"}) {
                string edge=endpoint;
                Method("scrollTo"+edge,2,(s,a)=>{var t=s.As<ScrollRect>();
                    var position=t.normalizedPosition;
                    if(edge.Contains("Top"))position.y=1;if(edge.Contains("Bottom"))position.y=0;
                    if(edge.Contains("Left"))position.x=0;if(edge.Contains("Right"))position.x=1;
                    ScrollTo(s,position,a,0);return Undefined;});
            }
            Vector2 MaxScroll(ScrollRect t)=>t.content && t.viewport?Vector2.Max(Vector2.zero,t.content.rect.size-t.viewport.rect.size):Vector2.zero;
            Method("getMaxScrollOffset",0,(s,a)=>{var max=MaxScroll(s.As<ScrollRect>());return Vector(max.x,max.y);});
            Method("getScrollOffset",0,(s,a)=>{var t=s.As<ScrollRect>();var max=MaxScroll(t);return Vector(-t.horizontalNormalizedPosition*max.x,(1-t.verticalNormalizedPosition)*max.y);});
            Method("scrollToOffset",3,(s,a)=>{var t=s.As<ScrollRect>();var max=MaxScroll(t);ScrollTo(s,new Vector2(max.x>0?Axis(a[0],"x")/max.x:0,max.y>0?1-Axis(a[0],"y")/max.y:1),a,1);return Undefined;});
            Method("stopAutoScroll",0,(s,a)=>{StopScroll(s);return Undefined;});
            Family("cc.ProgressBar");
            Property("barSprite",()=>null,(s,v)=>RefreshBar(s));
            Property("mode",()=>0,(s,v)=>RefreshBar(s));
            Property("totalLength",()=>1,(s,v)=>RefreshBar(s));
            Property("reverse",()=>false,(s,v)=>RefreshBar(s));
            Property("progress", () => 1, (s,v) => {
                var slider = s.As<Slider>();
                if (slider) slider.SetValueWithoutNotify(Mathf.Clamp01(F(v)));
                RefreshBar(s);
            }, s => {
                var slider = s.As<Slider>();
                // Source scripts can derive from ProgressBar and keep the fill sprite
                // even when their native component is a script carrier.
                return slider ? (double)slider.normalizedValue : Mathf.Clamp01(F(FieldValue(s,"progress") ?? 1));
            });
            Family("cc.BlockInputEvents");
            Method("onEnable",0,(s,a)=>{s.As<NativeInputBlocker>().enabled=true;return Undefined;});
            Method("onDisable",0,(s,a)=>{s.As<NativeInputBlocker>().enabled=false;return Undefined;});
        }
        static void StopScroll(State state)
        {
            var view=state.As<ScrollRect>();
            if(state.AutoScroll!=null) {view.StopCoroutine(state.AutoScroll);state.AutoScroll=null;}
            view.StopMovement();
        }
        static void ScrollTo(State state,Vector2 target,object[] arguments,int timeIndex)
        {
            var view=state.As<ScrollRect>();
            if(!view.content)return;
            float duration=arguments.Length>timeIndex?F(arguments[timeIndex]):0;
            bool attenuated=arguments.Length<=timeIndex+1 || V.Truth(arguments[timeIndex+1]);
            StopScroll(state);
            target=new Vector2(Mathf.Clamp01(target.x),Mathf.Clamp01(target.y));
            if(duration<=0 || !view.isActiveAndEnabled) {view.normalizedPosition=target;return;}
            IEnumerator Animate() {
                var start=view.normalizedPosition;
                for(float elapsed=0;elapsed<duration;elapsed+=Time.deltaTime) {
                    float t=elapsed/duration;
                    if(attenuated)t=1-Mathf.Pow(1-t,5);
                    view.normalizedPosition=Vector2.LerpUnclamped(start,target,t);
                    yield return null;
                }
                view.normalizedPosition=target;state.AutoScroll=null;
            }
            state.AutoScroll=view.StartCoroutine(Animate());
        }
        static void RefreshBar(State s)
        {
            var target=SourceSceneLifecycle.Lookup(FieldValue(s,"barSprite"));
            var image=FieldValue(s,"barSprite") as Image ?? target?.Spec.native as Image;
            if(!image || !s.Values.ContainsKey("progress"))return;
            float v=Mathf.Clamp01(F(s.Values["progress"]));int mode=I(FieldValue(s,"mode"));
            if(mode==2)image.fillAmount=v;
            else image.rectTransform.SetSizeWithCurrentAnchors(mode==1?RectTransform.Axis.Vertical:RectTransform.Axis.Horizontal,v*F(FieldValue(s,"totalLength")));
        }
    }
}
