using System;
using System.Collections.Generic;
using System.Text.RegularExpressions;
using TMPro;
using UnityEngine;
using UnityEngine.UI;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;

namespace Grea
{
    public static partial class CreatorComponentState
    {
        static readonly Dictionary<string,Font> systemLabelFonts = new Dictionary<string,Font>(StringComparer.OrdinalIgnoreCase);
        static readonly Dictionary<string,(int overflow,bool wrap)> legacyLabelLayouts =
            new Dictionary<string,(int,bool)>(StringComparer.Ordinal);

        // Existing built projects can supply source metadata for their serialized legacy prefabs.
        static partial void RegisterArchivedLabelLayouts();

        static void RegisterLegacyLabelLayout(string sourceComponentId,int overflow,bool wrap)
        {
            if (String.IsNullOrEmpty(sourceComponentId) || overflow<0 || overflow>3)
                throw new ArgumentException("Invalid archived Creator label layout");
            legacyLabelLayouts[sourceComponentId]=(overflow,wrap);
        }

        internal static bool IsLabel(string type) => type == "cc.Label" || type == "cc.RichText";

        static T GraphicOn<T>(GameObject node) where T:Graphic
        {
            var current=node.GetComponent<T>();
            if (current) return current;
            var target = node;
            if (node.GetComponent<Graphic>()) {
                var tr=node.transform.Find(typeof(T).Name);
                if (!tr) {
                    tr=new GameObject(typeof(T).Name,typeof(RectTransform)).transform;
                    tr.SetParent(node.transform,false);
                    var rect=(RectTransform)tr;
                    rect.anchorMin=Vector2.zero;rect.anchorMax=Vector2.one;rect.offsetMin=rect.offsetMax=Vector2.zero;
                }
                target = tr.gameObject;
                if (target.TryGetComponent<T>(out current)) return current;
            }
            var graphic = target.AddComponent<T>();
            // Creator registers input on nodes and controls, independently of their display components.
            graphic.raycastTarget = false;
            return graphic;
        }

        /// cc.RichText on a node that also has a cc.Label: Creator draws it with labels of its own.
        public static Component AttachOwnRichText(GameObject go)
        {
            string name = typeof(Text).Name;
            var child = go.transform.Find(name);
            if (!child) {
                child = new GameObject(name,typeof(RectTransform)).transform;
                child.gameObject.layer = go.layer;
                child.SetParent(go.transform,false);
                var rect = (RectTransform)child;
                rect.anchorMin = Vector2.zero; rect.anchorMax = Vector2.one; rect.offsetMin = rect.offsetMax = Vector2.zero;
            }
            return Visual("cc.RichText",child.gameObject,null);
        }

        static Component Visual(string type,GameObject go,Component imported)
        {
            switch (type) {
                case "cc.Sprite":
                    var image=imported as Image ?? GraphicOn<Image>(go);
                    Ensure<CreatorSpriteMesh>(image.gameObject);
                    return image;
                case "cc.Label": case "cc.RichText":
                    if (imported is TMP_Text || imported is Text) return imported;
                    var existing=go.GetComponent<TMP_Text>();
                    if (existing) return existing;
                    var text=GraphicOn<Text>(go);
                    if (!text.font) text.font=Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf");
                    text.raycastTarget=false;
                    return text;
                case "cc.LabelOutline":
                    var outline=Ensure<CreatorLabelOutline>(go);
                    outline.Adopt(imported);
                    outline.Bind(LabelFace(go));
                    return outline;
                case "cc.Graphics": return GraphicOn<CreatorDrawing>(go);
                case "cc.Mask":
                    if (imported is Mask || imported is RectMask2D) return imported;
                    var stencilOnly=go.GetComponent<Graphic>() ? null : GraphicOn<Image>(go);
                    var mask=Ensure<CreatorStencilMask>(go);mask.showMaskGraphic=false;
                    if (stencilOnly) mask.SetStencilGraphic(stencilOnly);
                    return mask;
                case "cc.Camera": return imported is Camera ? imported : Ensure<Camera>(go);
                case "cc.Canvas":
                    // A source Canvas created at runtime does not pass through the
                    // saved-scene importer that normally supplies the UI raycaster.
                    var canvas=imported is Canvas ? imported : Ensure<Canvas>(go);
                    if (!go.GetComponent<GraphicRaycaster>()) go.AddComponent<GraphicRaycaster>();
                    return canvas;
                default:return null;
            }
        }

        static void InstallVisuals()
        {
            Family("cc.Sprite");
            if (!Modern) Method("_updateMaterial",0,(s,a)=>{
                if (s.Native is Image face && s.Entry!=null)
                    CreatorSpriteMaterial.Bind(face,Index(Index(s.Entry.Value,"_materials"),"0"));
                return Undefined;
            });
            Property("type",()=>0,(s,v)=>s.As<Image>().type=(Image.Type)Mathf.Clamp(I(v),0,3),s=>(int)s.As<Image>().type);
            Property("sizeMode",()=>1,(s,v)=>SizeSprite(s));
            Property("trim",()=>true);
            Property("fillType",()=>0,(s,v)=>s.As<Image>().fillMethod=I(v)==2?Image.FillMethod.Radial360:I(v)==1?Image.FillMethod.Vertical:Image.FillMethod.Horizontal);
            Property("fillStart",()=>0,(s,v)=>FillSprite(s));
            Property("fillRange",()=>0,(s,v)=>FillSprite(s));
            Property("spriteFrame",()=>null,SetSpriteFrame,
                     s=>{var image=s.As<Image>();return s.Values.TryGetValue("spriteFrame",out var v) && v!=null ? v : image.sprite?SourceComponentViews.Reference(image.sprite):null;});
            if (!importing) {
                RegisterArchivedLabelLayouts();
                var modes=new Record();
                var names=new[]{"NONE","CLAMP","SHRINK","RESIZE_HEIGHT"};
                for (int i=0;i<names.Length;i++) {
                    modes.Add(names[i],i);
                    string value=i.ToString(System.Globalization.CultureInfo.InvariantCulture);
                    if (Modern) modes.Add(value,names[i]); else modes.DefineHidden(value,names[i]);
                }
                V.BindHostPath("cc.Label.Overflow",modes);
            }
            foreach(string type in new[]{"cc.Label","cc.RichText"}) {
                Family(type);
                bool rich = type == "cc.RichText";
                void Refit(State s) {
                    if (rich) FitRichText(s);
                    else FitLabel(s);
                }
                Property("string",()=>!rich && Modern?"Label":"",(s,v)=>{
                    var text=V.ToStringValue(v);
                    if(rich) {
                        OutlineRichText(s,text);
                        text=CreatorRichMarkup.ToUnity(text);
                    }
                    if(s.Native is TMP_Text label) label.text=text; else ((Text)s.Native).text=text;
                    Refit(s);
                },s=>{
                    // Source code reads back its original markup.
                    if(rich && s.Values.TryGetValue("string",out var value)) return V.ToStringValue(value);
                    return s.Native is TMP_Text label?label.text:((Text)s.Native).text;
                });
                Property("fontSize",()=>40,(s,v)=>{
                    if(s.Native is TMP_Text t)t.fontSize=F(v);else ((Text)s.Native).fontSize=Mathf.RoundToInt(F(v));
                    Refit(s);
                },
                    s=>s.Native is TMP_Text t?(double)t.fontSize:((Text)s.Native).fontSize);
                Property("lineHeight",()=>40,(s,v)=>{
                    if(!rich && s.Native is Text t)CreatorTextLayout.SetLineHeight(t,F(v));
                    Refit(s);
                });
                if(rich) Property("maxWidth",()=>null,(s,v)=>FitRichText(s),s=>(double)RichTextWidth(s));
                else {
                    // Creator 3 supplies these defaults even when a serialized
                    // subclass omits its inherited Label fields. Legacy saved
                    // components may instead rely on archived layout evidence.
                    Property("overflow",()=>Modern?(object)0:null,(s,v)=>FitLabel(s),s=>LabelOverflow(s)??0);
                    Property("enableWrapText",()=>Modern?(object)true:null,(s,v)=>FitLabel(s),s=>LabelWrap(s));
                }
                Property("horizontalAlign",()=>0,(s,v)=>Align(s));
                Property("verticalAlign",()=>0,(s,v)=>Align(s));
                Property("enableBold",()=>false,(s,v)=>{
                    if(s.Native is TMP_Text t)t.fontStyle=V.Truth(v)?t.fontStyle|FontStyles.Bold:t.fontStyle&~FontStyles.Bold;
                    else ((Text)s.Native).fontStyle=V.Truth(v)?FontStyle.Bold:FontStyle.Normal;
                    Refit(s);
                });
                Property("fontFamily",()=>"Arial", (s,v)=> {
                    if (V.IsNullish(FieldValue(s,"font")) && s.Native is Text text) {
                        text.font=SystemLabelFont(s,V.ToStringValue(v));
                        Refit(s);
                    }
                });
                void ChangeFont(State s,object v) {
                    SetLabelFont(s,v);
                    Refit(s);
                }
                Property("font",()=>null,ChangeFont);
                Property("useSystemFont",()=>true,(s,v)=> {
                    if (!V.Truth(v)) return;
                    s.Values["font"]=null;
                    ChangeFont(s,null);
                });
                if(!Modern && type=="cc.Label") {
                    Method("__preload",0,(s,a)=>RefreshLabel(s));
                    Method("onEnable",0,(s,a)=>EnableLabel(s,true));
                    Method("onDisable",0,(s,a)=>EnableLabel(s,false));
                    Method("onDestroy",0,(s,a)=>EnableLabel(s,false));
                    Method("_forceUpdateRenderData",0,(s,a)=>RefreshLabel(s));
                    Method("_resetAssembler",0,(s,a)=>RefreshLabel(s));
                    Method("setVertsDirty",0,(s,a)=>RefreshLabel(s));
                }
            }
            Family("cc.LabelOutline");
            Property("color", () => SourceComponentViews.ColorValue(Modern ? Color.black : Color.white),
                (s,v) => s.As<CreatorLabelOutline>().Color=ColorOf(v),
                s => {
                    if (!s.Values.TryGetValue("color", out var value))
                        return SourceComponentViews.ColorValue(s.As<CreatorLabelOutline>().Color);
                    if (Index(value, "clone") is @@NAMESPACE@@.@@ADAPTER@@Function)
                        return value;
                    // Serialized RGBA records lack the source Color prototype.
                    var color = SourceComponentViews.ColorValue(ColorOf(value));
                    s.Values["color"] = color;
                    return color;
                });
            Property("width",()=>Modern?2:1,(s,v)=>s.As<CreatorLabelOutline>().Width=F(v));
            Family("cc.Graphics");
            Property("lineWidth",()=>1,(s,v)=>s.As<CreatorDrawing>().lineWidth=F(v));
            Property("strokeColor",()=>RGBA(Color.black),(s,v)=>s.As<CreatorDrawing>().strokeColor=ColorOf(v));
            Property("fillColor",()=>RGBA(Color.white),(s,v)=>s.As<CreatorDrawing>().fillColor=ColorOf(v));
            Method("moveTo",2,(s,a)=>{s.As<CreatorDrawing>().Move(F(a[0]),F(a[1]));return Undefined;});
            Method("lineTo",2,(s,a)=>{s.As<CreatorDrawing>().Line(F(a[0]),F(a[1]));return Undefined;});
            Method("rect",4,(s,a)=>{s.As<CreatorDrawing>().Rectangle(F(a[0]),F(a[1]),F(a[2]),F(a[3]));return Undefined;});
            Method("circle",3,(s,a)=>{s.As<CreatorDrawing>().Ellipse(F(a[0]),F(a[1]),F(a[2]),F(a[2]));return Undefined;});
            Method("ellipse",4,(s,a)=>{s.As<CreatorDrawing>().Ellipse(F(a[0]),F(a[1]),F(a[2]),F(a[3]));return Undefined;});
            Method("quadraticCurveTo",4,(s,a)=>{s.As<CreatorDrawing>().Curve(new Vector2(F(a[0]),F(a[1])),new Vector2(F(a[2]),F(a[3])));return Undefined;});
            Method("bezierCurveTo",6,(s,a)=>{s.As<CreatorDrawing>().Curve(new Vector2(F(a[0]),F(a[1])),new Vector2(F(a[4]),F(a[5])),new Vector2(F(a[2]),F(a[3])));return Undefined;});
            Method("close",0,(s,a)=>{s.As<CreatorDrawing>().Close();return Undefined;});
            Method("clear",0,(s,a)=>{s.As<CreatorDrawing>().Clear();return Undefined;});
            Method("stroke",0,(s,a)=>{s.As<CreatorDrawing>().Draw(false);return Undefined;});
            Method("fill",0,(s,a)=>{s.As<CreatorDrawing>().Draw(true);return Undefined;});
            Family("cc.Mask");
            Property("type",()=>0,(s,v)=>MaskShape(s));
            Property("inverted",()=>false,(s,v)=>MaskShape(s));
            // Creator's own default; a source mask that leaves it unset keeps the saved image-mask material.
            Property("alphaThreshold",()=>0.1,(s,v)=>MaskShape(s));
            Property("segments",()=>64,(s,v)=>MaskShape(s));
            Property("spriteFrame",()=>null,(s,v)=>MaskShape(s));
            Family("cc.Camera");
            if (!Modern) {
                if (!importing) {
                    CreatorCamera24.Install();
                    V.BindHostPath("cc.Camera.ClearFlags",new Record{{"COLOR",1},{"DEPTH",2},{"STENCIL",4}});
                }
                Property("clearFlags",()=>6,(s,v)=>s.As<Camera>().clearFlags=CreatorSubtreeCamera.ClearMode(I(v)));
                Property("backgroundColor",()=>RGBA(Color.black),(s,v)=>s.As<Camera>().backgroundColor=ColorOf(v));
                Method("containsNode",1,(s,a)=>CreatorCamera24.ContainsNode(s.Entry.Value,Arg(a)));
                Method("render",1,(s,a)=>{
                    var root=V.IsNullish(Arg(a)) ? null : SourceEngineNodes.NativeNode(a[0]);
                    CreatorSubtreeCamera.Render(s.As<Camera>(),root,F(FieldValue(s,"zoomRatio")??1),I(FieldValue(s,"clearFlags")??6),
                        ColorOf(FieldValue(s,"backgroundColor")??RGBA(Color.black)));
                    return Undefined;
                });
            }
            Property("targetTexture",()=>null,(s,v)=>s.As<Camera>().targetTexture=CreatorAssetPackages.Native(v) as RenderTexture);
            Property("depth",()=>0,(s,v)=>{
                s.As<Camera>().depth=F(v);
                if (!Modern && s.Entry?.Enabled == true) CreatorCamera24.RefreshMain();
            },s=>(double)s.As<Camera>().depth);
            Property("zoomRatio",()=>1,(s,v)=>{var c=s.As<Camera>();c.orthographic=true;c.orthographicSize=Mathf.Max(.001f,CreatorRenderOutput.Height/(2*Mathf.Max(.001f,F(v))));});
            Property("orthoHeight",()=>10,(s,v)=>s.As<Camera>().orthographicSize=F(v),s=>(double)s.As<Camera>().orthographicSize);
            // In 2.4 the mask names node groups; CreatorCamera24 turns them into layers.
            if (Modern) Property("cullingMask",()=>-1,(s,v)=>s.As<Camera>().cullingMask=unchecked((int)V.UInt32(v)),
                s=>(double)unchecked((uint)s.As<Camera>().cullingMask));
            else Property("cullingMask",()=>(double)uint.MaxValue,(s,v)=>{if (s.Entry?.Enabled == true) CreatorCamera24.RefreshMain();});
            Family("cc.Canvas");
            if (!Modern) {
                if (!importing) V.BindHostPath("cc.Canvas.instance",null);
                Property("designResolution",()=>Size(960,640),(s,v)=>CanvasSettings(s));
                Property("fitWidth",()=>false,(s,v)=>CanvasSettings(s));
                Property("fitHeight",()=>true,(s,v)=>CanvasSettings(s));
                Method("applySettings",0,(s,a)=>{CanvasSettings(s);return Undefined;});
            }
        }

        static Font SystemLabelFont(State state,string family)
        {
            if (String.IsNullOrWhiteSpace(family)) family="Arial";
            if (state.ImportOwner) return Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf");
            if (systemLabelFonts.TryGetValue(family,out var existing) && existing) return existing;
            var font = Array.Exists(Font.GetOSInstalledFontNames(),name=>String.Equals(name,family,StringComparison.OrdinalIgnoreCase))
                ? Font.CreateDynamicFontFromOSFont(family,14) : Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf");
            if (!font) font=Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf");
            systemLabelFonts[family]=font;
            return font;
        }

        static void SetLabelFont(State s,object value)
        {
            var asset=SourceComponentViews.NativeAssetOf<UnityEngine.Object>(value);
            if (!s.ImportOwner || !s.Values.ContainsKey("useSystemFont")) s.Values["useSystemFont"]=!asset;
            var previous=(Graphic)s.Native;
            Graphic next;
            if (asset is TMP_FontAsset bitmap) {
                var text=previous as TMP_Text ?? GraphicOn<TextMeshProUGUI>(s.Owner);
                text.font=bitmap;
                s.BitmapLabel=true;
                next=text;
            } else {
                if (!asset && previous is TMP_Text && !s.BitmapLabel) return;
                var text=previous as Text ?? GraphicOn<Text>(s.Owner);
                var family=FieldValue(s,"fontFamily");
                text.font=asset as Font ?? SystemLabelFont(s,V.IsNullish(family)?"Arial":V.ToStringValue(family));
                s.BitmapLabel=false;
                next=text;
            }
            if (next == previous) {
                BindLabelOutline(s);
                return;
            }

            // Font mode may change on a live label. Retain its text, layout and hit surface.
            if (next is TMP_Text tmp && previous is Text legacy) {
                tmp.text=legacy.text;
                tmp.fontSize=legacy.fontSize;
                tmp.fontStyle=(FontStyles)legacy.fontStyle;
                tmp.richText=legacy.supportRichText;
            } else if (next is Text plain && previous is TMP_Text styled) {
                plain.text=styled.text;
                plain.fontSize=Mathf.RoundToInt(styled.fontSize);
                plain.fontStyle=(FontStyle)((int)styled.fontStyle & 3);
                plain.supportRichText=styled.richText;
                if (FieldValue(s,"lineHeight") is object lineHeight)
                    CreatorTextLayout.SetLineHeight(plain,F(lineHeight));
            }
            next.color=previous.color;
            next.raycastTarget=previous.raycastTarget;
            next.enabled=previous.enabled;
            previous.enabled=false;
            // The static import sized the node from its own text, which no longer measures anything. FitLabel sizes it now.
            if (s.Owner.TryGetComponent<ContentSizeFitter>(out var fitter) && !s.Owner.GetComponent<LayoutGroup>()) fitter.enabled=false;
            if (s.ImportOwner) s.ImportNative=next; else s.Entry.Spec.native=next;
            Align(s);
            BindLabelOutline(s);
        }

        static Graphic LabelFace(GameObject owner)
        {
            var sdf=owner.GetComponent<TMP_Text>() ?? owner.transform.Find(nameof(TextMeshProUGUI))?.GetComponent<TMP_Text>();
            var legacy=owner.GetComponent<Text>() ?? owner.transform.Find(nameof(Text))?.GetComponent<Text>();
            return sdf && (sdf.enabled || !legacy) ? (Graphic)sdf : legacy;
        }

        static void BindLabelOutline(State state)
        {
            if (state.Native is Graphic label && state.Owner.TryGetComponent<CreatorLabelOutline>(out var outline))
                outline.Bind(label);
        }

        static object EnableLabel(State s,bool visible)
        {
            if(s.Native is UnityEngine.UI.Graphic graphic) graphic.enabled=visible;
            return visible?RefreshLabel(s):Undefined;
        }

        static object RefreshLabel(State s)
        {
            if(s.Native is UnityEngine.UI.Graphic graphic) graphic.SetAllDirty();
            return Undefined;
        }

        static void MaskShape(State s)
        {
            int kind=I(FieldValue(s,"type")??0);
            if (Modern && kind>=2) kind=kind==3?2:3;
            bool inverse=V.Truth(FieldValue(s,"inverted")??false);
            // Creator's default when the source leaves it unset (an import reads authored fields only).
            float threshold=F(FieldValue(s,"alphaThreshold")??0.1);
            int segments=I(FieldValue(s,"segments")??64);
            var go=s.Owner;
            var modifier=go.GetComponent<CreatorMaskShape>();
            var original=go.GetComponent<StaticMaskSort.NativeStaticMaskIdentity>();
            object frame=FieldValue(s,"spriteFrame");
            var sprite=CreatorAssetPackages.Native(frame) as Sprite;
            if (!sprite && frame is Record) sprite=SourceComponentViews.NativeAssetOf<Sprite>(frame);
            if (!modifier && original && original.sourceMaskType==kind && original.sourceInverted==inverse &&
                Mathf.Approximately(original.sourceAlphaThreshold,threshold) && segments==64 &&
                (!sprite || go.GetComponent<Image>()?.sprite==sprite)) return;
            if (!modifier && !original && kind==0 && !inverse) return;
            if (s.Native is RectMask2D rect) {
                var stencilOnly=go.GetComponent<Graphic>() ? null : GraphicOn<Image>(go);
                bool wasEnabled=rect.enabled;
                rect.enabled=false;
                var stencil=Ensure<CreatorStencilMask>(go);stencil.showMaskGraphic=false;
                if (stencilOnly) stencil.SetStencilGraphic(stencilOnly);
                stencil.SetClippingEnabled(s.Entry?.Spec.enabled??wasEnabled);
                if(s.ImportOwner) s.ImportNative=stencil;
                else if(s.Entry!=null)s.Entry.Spec.native=stencil;
            }
            if (go.TryGetComponent<CreatorStencilMask>(out var inputMask)) inputMask.SetHitShape(kind,inverse);
            if (!modifier) modifier=go.AddComponent<CreatorMaskShape>();
            modifier.Configure(kind,inverse,threshold,sprite,segments);
        }

        static void CanvasSettings(State s)
        {
            if (s.Entry==null || !s.Values.TryGetValue("designResolution",out var size) || !s.Values.ContainsKey("fitWidth") || !s.Values.ContainsKey("fitHeight")) return;
            if (!ReferenceEquals((object)V.Index(CreatorComponentTypes.Class("cc.Canvas"),"instance"),s.Entry.Value)) return;
            bool w=V.Truth(s.Values["fitWidth"]), h=V.Truth(s.Values["fitHeight"]);
            var view=Index(V.GlobalValue("cc"),"view");var set=Index(view,"setDesignResolutionSize");
            if (V.IsCallable(set)) V.CallFunction(set,view,Axis(size,"width"),Axis(size,"height"),w?(h?2:4):(h?3:1));
        }

        internal static void ActivateCanvas(SourceSceneLifecycle.Entry e)
        {
            if (CreatorComponentTypes.Is38 || e.Spec.type!="cc.Canvas" || !e.Active) return;
            var cls=CreatorComponentTypes.Class("cc.Canvas");
            if (!V.IsNullish((object)V.Index(cls,"instance"))) return;
            V.WriteProperty(cls,"instance",e.Value);
            CanvasSettings(Of(e.Value));
        }
        internal static void RemoveCanvas(SourceSceneLifecycle.Entry e)
        {
            if (!CreatorComponentTypes.Is38 && e.Spec.type=="cc.Canvas" &&
                ReferenceEquals((object)V.Index(CreatorComponentTypes.Class("cc.Canvas"),"instance"),e.Value))
                V.WriteProperty(CreatorComponentTypes.Class("cc.Canvas"),"instance",null);
        }
        static void SetSpriteFrame(State state, object value)
        {
            var image = state.As<Image>();
            var frame=CreatorAssetPackages.Frame(value);
            if (frame!=null || CreatorFrameImage.Of(image)) CreatorFrameImage.Bind(image,frame);
            image.sprite = frame == null ? SourceComponentViews.NativeAssetOf<Sprite>(value) : null;
            if (state.Entry != null) {
                SourceComponentViews.SetNativeEnabled(state.Entry, state.Entry.Spec.enabled);
            }
            SizeSprite(state);
        }

        static void SizeSprite(State s)
        {
            var image=s.As<Image>(); if (!s.Values.TryGetValue("sizeMode",out var mode) || I(mode)==0) return;
            var value=s.Values.TryGetValue("spriteFrame",out var frame)?frame:null;
            var runtime=CreatorAssetPackages.Frame(value);
            if (!image.sprite && runtime==null) return;
            var area=runtime!=null ? runtime.Region : image.sprite.rect;
            if (value is Record && I(mode)==2 && V.IsCallable(Index(value,"getOriginalSize"))) {
                var size=(object)V.InvokeMember(value,"getOriginalSize",Array.Empty<object>());area.size=new Vector2(Axis(size,"width"),Axis(size,"height"));
            }
            var rect=image.rectTransform;rect.SetSizeWithCurrentAnchors(RectTransform.Axis.Horizontal,area.width);
            rect.SetSizeWithCurrentAnchors(RectTransform.Axis.Vertical,area.height);
        }
        static void FillSprite(State s)
        {
            var image=s.As<Image>();float range=s.Values.TryGetValue("fillRange",out var r)?F(r):0;
            image.fillClockwise=range<0;image.fillAmount=Mathf.Clamp01(Mathf.Abs(range));
        }
        static (int overflow,bool wrap)? LegacyLayout(State state)
        {
            string id=state.Entry?.Spec.id;
            return id!=null && legacyLabelLayouts.TryGetValue(id,out var layout) ? layout : ((int,bool)?)null;
        }

        static int? LabelOverflow(State state)
        {
            if (FieldValue(state,"overflow") is object value) return I(value);
            var archived=LegacyLayout(state);
            if (archived.HasValue) return archived.Value.overflow;
            // CCLabel's NONE overflow is used even when its serialized field was omitted.
            return 0;
        }

        static bool LabelWrap(State state)
            => FieldValue(state,"enableWrapText") is object value ? V.Truth(value) : LegacyLayout(state)?.wrap ?? true;

        static void FitLabel(State state)
        {
            var mode=LabelOverflow(state);
            if (!mode.HasValue || !state.Owner || !(state.Owner.transform is RectTransform rect)) return;
            bool wrap=mode==3 || (mode!=0 && LabelWrap(state));
            bool intrinsicHeight=mode==0 || mode==3;
            float width,height;
            if (state.Native is Text text && text.font) {
                text.horizontalOverflow=wrap?HorizontalWrapMode.Wrap:HorizontalWrapMode.Overflow;
                text.verticalOverflow=intrinsicHeight?VerticalWrapMode.Overflow:VerticalWrapMode.Truncate;
                text.resizeTextForBestFit=mode==2;
                if (mode==2) {text.resizeTextMinSize=1;text.resizeTextMaxSize=text.fontSize;}
                if (!intrinsicHeight) return;
                width=text.preferredWidth;
                // Creator sizes the node from its own line height, not from the font's.
                float lineHeight=F(FieldValue(state,"lineHeight")??40);
                CreatorTextLayout.SetLineHeight(text,lineHeight);
                int lines=CreatorTextLayout.Lines(text,mode==0?0:rect.rect.width);
                height=lines>0 && lineHeight>0?CreatorTextLayout.Height(lines,lineHeight):text.preferredHeight;
            } else if (state.Native is TMP_Text label && label.font) {
                label.textWrappingMode=wrap?TextWrappingModes.Normal:TextWrappingModes.NoWrap;
                label.overflowMode=intrinsicHeight?TextOverflowModes.Overflow:TextOverflowModes.Truncate;
                label.enableAutoSizing=mode==2;
                if (mode==2) {label.fontSizeMin=.1f;label.fontSizeMax=label.fontSize;}
                if (!intrinsicHeight) return;
                var preferred=label.GetPreferredValues(label.text,mode==0?Mathf.Infinity:rect.rect.width,Mathf.Infinity);
                width=preferred.x;height=preferred.y;
            } else return;
            float edge=state.Owner.TryGetComponent<CreatorLabelOutline>(out var outline)?outline.Width*2f:0f;
            if (mode==0 && !Mathf.Approximately(rect.rect.width,width+edge))
                rect.SetSizeWithCurrentAnchors(RectTransform.Axis.Horizontal,width+edge);
            if (!Mathf.Approximately(rect.rect.height,height+edge))
                rect.SetSizeWithCurrentAnchors(RectTransform.Axis.Vertical,height+edge);
        }

        static void OutlineRichText(State state, string markup)
        {
            if (!(state.Native is Text label)) return;
            label.TryGetComponent<CreatorOutlineText>(out var stroke);
            if (CreatorRichMarkup.Outline(markup, out var name, out float width) && ColorUtility.TryParseHtmlString(name, out var ink)) {
                if (!stroke) stroke = label.gameObject.AddComponent<CreatorOutlineText>();
                stroke.Configure(width, ink);
            } else if (stroke) stroke.Configure(0, UnityEngine.Color.black);
        }

        static float RichTextWidth(State state)
        {
            if (!state.Values.TryGetValue("maxWidth", out var stored) || V.IsNullish(stored)) {
                // Earlier exports retained the authored width on the RectTransform.
                bool added = state.Entry?.Spec.id.StartsWith("runtime:", StringComparison.Ordinal) == true;
                var rect = !added && state.Owner ? state.Owner.transform as RectTransform : null;
                stored = rect == null ? 0d : (double)rect.rect.width;
                state.Values["maxWidth"] = stored;
            }
            return Mathf.Max(0f, F(stored));
        }

        static void FitRichText(State state)
        {
            if (!state.Owner || !(state.Owner.transform is RectTransform rect)) return;
            float limit = RichTextWidth(state);
            float lineHeight = F(FieldValue(state,"lineHeight") ?? 40);
            if (lineHeight <= 0) return;
            int lines;
            float width = limit;
            if (state.Native is Text text && text.font && text.fontSize > 0) {
                text.horizontalOverflow = limit > 0 ? HorizontalWrapMode.Wrap : HorizontalWrapMode.Overflow;
                text.verticalOverflow = VerticalWrapMode.Overflow;
                CreatorTextLayout.SetLineHeight(text, lineHeight);
                if (limit == 0) width = text.preferredWidth;
                var generator = text.cachedTextGeneratorForLayout;
                if (!generator.Populate(text.text, text.GetGenerationSettings(new Vector2(width, 0)))) return;
                lines = generator.lineCount;
            } else if (state.Native is TMP_Text label && label.font && label.fontSize > 0) {
                // A label in a Prefab being built has not run Awake and has no mesh; GetTextInfo would
                // dereference it. Keep the authored size; the label refits once it is enabled.
                if (label.mesh == null) return;
                label.textWrappingMode = limit > 0 ? TextWrappingModes.Normal : TextWrappingModes.NoWrap;
                var face = label.font.faceInfo;
                if (face.pointSize > 0)
                    label.lineSpacing = (lineHeight - face.lineHeight * label.fontSize / face.pointSize) * 100f / label.fontSize;
                if (limit == 0) width = label.GetPreferredValues(label.text).x;
                if (!Mathf.Approximately(rect.rect.width, width))
                    rect.SetSizeWithCurrentAnchors(RectTransform.Axis.Horizontal, width);
                lines = label.GetTextInfo(label.text).lineCount;
            } else return;
            // Both Creator engines size the node from the rendered line count and baseline allowance.
            float height = CreatorTextLayout.Height(lines, lineHeight);
            if (!Mathf.Approximately(rect.rect.width, width))
                rect.SetSizeWithCurrentAnchors(RectTransform.Axis.Horizontal, width);
            if (!Mathf.Approximately(rect.rect.height, height))
                rect.SetSizeWithCurrentAnchors(RectTransform.Axis.Vertical, height);
        }

        static void Align(State s)
        {
            int h=s.Values.TryGetValue("horizontalAlign",out var x)?Mathf.Clamp(I(x),0,2):0;
            int v=s.Values.TryGetValue("verticalAlign",out var y)?Mathf.Clamp(I(y),0,2):0;
            if (s.Native is TMP_Text t) {
                t.horizontalAlignment=new[]{HorizontalAlignmentOptions.Left,HorizontalAlignmentOptions.Center,HorizontalAlignmentOptions.Right}[h];
                t.verticalAlignment=new[]{VerticalAlignmentOptions.Top,VerticalAlignmentOptions.Middle,VerticalAlignmentOptions.Bottom}[v];
            } else ((Text)s.Native).alignment=(TextAnchor)(v*3+h);
        }
    }
}
