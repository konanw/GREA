// Editor-only: shows source components that have no exact static counterpart, in projects without the compatibility
// code. The plan decides the substitute and its limits (targets/substitutes.py); nothing here guesses a source value.
using System;
using System.Collections.Generic;
using System.Linq;
using Grea;
using UnityEditor;
using UnityEngine;
using UnityEngine.UI;

public static partial class GreaRecoveryImporter
{
    [Serializable] public class SubstituteSpec {
        public string kind, markup, shape, sprite, fit;
        public float[] color, offset;
        public int segments = 64; public float depth;
        public GreaNativeControls.Spec control;
        public string[] limits;
    }
    // The compatibility code shows these components itself; SourceComponentImporter implements the hook there.
    static partial void HasSourceRuntime(ref bool present);
    static bool SourceRuntimePresent() {bool present=false;HasSourceRuntime(ref present);return present;}
    static bool HasSubstitute(ComponentSpec c)=>c!=null&&!c.convertible&&c.substitute!=null&&!String.IsNullOrEmpty(c.substitute.kind)&&!SourceRuntimePresent();

    static void CreateSubstitutes(Plan plan,Dictionary<string,GameObject> nodes,Dictionary<string,NodeSpec> specs,
        Dictionary<string,Sprite> sprites,List<string> diagnostics)
    {
        // A label before the effects that draw around it.
        var order=new[]{"text","richText","spine","mask","outline","shadow"};
        foreach(var c in plan.components.Where(HasSubstitute).OrderBy(c=>Array.IndexOf(order,c.substitute.kind))) {
            if(c.substitute.kind=="canvas")continue; // Saving its scene makes it.
            Component made=null;
            if(nodes.TryGetValue(c.node,out var node))made=CreateSubstitute(c,node,specs[c.node],nodes,sprites,diagnostics);
            if(made==null)diagnostics.Add("COMPONENT_NOT_IMPORTED: "+c.sourceId+" "+c.type);
        }
    }

    static Component CreateSubstitute(ComponentSpec c,GameObject node,NodeSpec spec,Dictionary<string,GameObject> nodes,
        Dictionary<string,Sprite> sprites,List<string> diagnostics)
    {
        var plan=c.substitute;
        var ink=new Color(spec.color[0]/255f,spec.color[1]/255f,spec.color[2]/255f,spec.color[3]/255f);
        switch(plan.kind) {
            case "text":case "richText": {
                if(node.GetComponent<Graphic>())return null; // A node draws one Graphic.
                var text=node.AddComponent<CreatorText>();
                bool rich=plan.kind=="richText";
                text.font=Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf");
                text.text=(rich?plan.markup:c.text)??"";
                text.supportRichText=rich;text.raycastTarget=false;text.color=ink;
                text.fontSize=Mathf.Max(1,Mathf.RoundToInt(c.fontSize));
                text.fontStyle=(FontStyle)((c.bold?1:0)|(c.italic?2:0));
                text.alignment=(TextAnchor)(Mathf.Clamp(c.verticalAlign,0,2)*3+Mathf.Clamp(c.horizontalAlign,0,2));
                CreatorTextLayout.SetLineHeight(text,c.lineHeight>0?c.lineHeight:c.fontSize);
                // The node keeps the size the source saved for it; only the text inside wraps or shrinks.
                bool wraps=rich||c.overflow==3||c.overflow!=0&&c.wrap;
                text.horizontalOverflow=wraps?HorizontalWrapMode.Wrap:HorizontalWrapMode.Overflow;
                text.verticalOverflow=c.overflow==1||c.overflow==2?VerticalWrapMode.Truncate:VerticalWrapMode.Overflow;
                if(c.overflow==2){text.resizeTextForBestFit=true;text.resizeTextMinSize=1;text.resizeTextMaxSize=text.fontSize;}
                text.enabled=c.enabled;
                return text;
            }
            case "outline": {
                var label=LabelOn(node);
                if(!label||c.outlineColor==null||c.outlineColor.Length!=4)return null;
                var outline=node.AddComponent<CreatorLabelOutline>();
                outline.Configure(label,c.width,new Color32((byte)c.outlineColor[0],(byte)c.outlineColor[1],(byte)c.outlineColor[2],(byte)c.outlineColor[3]));
                outline.enabled=c.enabled;
                return outline;
            }
            case "shadow": {
                if(!LabelOn(node)||plan.color==null||plan.color.Length!=4||plan.offset==null||plan.offset.Length!=2)return null;
                var shadow=node.AddComponent<Shadow>();
                shadow.effectColor=new Color(plan.color[0]/255f,plan.color[1]/255f,plan.color[2]/255f,plan.color[3]/255f);
                shadow.effectDistance=new Vector2(plan.offset[0],plan.offset[1]);
                shadow.enabled=c.enabled;
                return shadow;
            }
            case "mask": {
                if(node.GetComponent<Graphic>()||node.GetComponent<RectMask2D>())return null;
                Graphic writer;
                if(plan.shape=="ellipse"){var ellipse=node.AddComponent<Grea.StaticMaskSort.NativeStaticEllipseMaskGraphic>();ellipse.segments=Mathf.Max(3,plan.segments);writer=ellipse;}
                else if(plan.shape=="around")writer=node.AddComponent<Grea.StaticMaskSort.NativeStaticInvertedMaskGraphic>();
                else {
                    var image=node.AddComponent<Image>();
                    if(plan.shape=="image") {
                        if(!sprites.TryGetValue(plan.sprite??"",out var sprite)||!sprite){UnityEngine.Object.DestroyImmediate(image);return null;}
                        image.sprite=sprite;
                    }
                    writer=image;
                }
                writer.raycastTarget=false;
                var mask=node.AddComponent<Mask>();
                mask.showMaskGraphic=false;mask.enabled=c.enabled;writer.enabled=c.enabled;
                return mask;
            }
            case "camera": {
                var camera=node.AddComponent<Camera>();
                camera.orthographic=true;camera.depth=plan.depth;camera.clearFlags=CameraClearFlags.SolidColor;
                camera.backgroundColor=Color.black;camera.enabled=c.enabled;
                return camera;
            }
            case "spine":
                return GreaNativeControls.Apply(plan.control,c.enabled,node,nodes,sprites,diagnostics,c.sourceId);
            default:return null;
        }
    }

    static Graphic LabelOn(GameObject node) {
        var text=node.GetComponent<Text>();
        return text?(Graphic)text:node.GetComponent<TMPro.TextMeshProUGUI>();
    }

    // The substitute this component has on its node, or null when it is not there.
    static UnityEngine.Object SubstituteComponent(ComponentSpec c,GameObject node) {
        if(!HasSubstitute(c))return null;
        switch(c.substitute.kind) {
            case "text":case "richText":return node.GetComponent<Text>();
            case "outline":return node.GetComponent<CreatorLabelOutline>();
            case "shadow":return node.GetComponents<Shadow>().SingleOrDefault(x=>x.GetType()==typeof(Shadow));
            case "mask":return node.GetComponent<Mask>();
            case "canvas":return node.GetComponent<Canvas>();
            case "camera":return node.GetComponent<Camera>();
            case "spine":return GreaNativeControls.Find(c.substitute.control,node);
            default:return null;
        }
    }

    // What the saved substitute lacks of the planned content; null when nothing is missing.
    static string SubstituteGap(Plan plan,ComponentSpec c,Component component) {
        if(component==null)return null;
        var spec=c.substitute;
        switch(spec.kind) {
            case "text":case "richText":
                return component is Text text&&text.font&&text.text==((spec.kind=="richText"?spec.markup:c.text)??"")?null:"text-differs";
            case "outline":
                return component is CreatorLabelOutline outline&&outline.Target&&Mathf.Abs(outline.Width-c.width)<.0001f?null:"outline-differs";
            case "shadow":
                return component is Shadow shadow&&spec.offset!=null&&spec.offset.Length==2&&
                    (shadow.effectDistance-new Vector2(spec.offset[0],spec.offset[1])).sqrMagnitude<1e-8f?null:"shadow-differs";
            case "mask":
                var writer=component.GetComponent<Graphic>();
                return !writer||spec.shape=="image"&&!(writer is Image image&&image.sprite&&
                    image.sprite==(AssetOf(plan,spec.sprite) as Sprite))?"mask-shape-missing":null;
            case "spine":
                if(!String.IsNullOrEmpty(spec.control.skeleton)&&!SpineHasData(component))return "spine-data-missing";
                // The Spine files are part of the project only with the Spine package, so this one is known by its name.
                return component.GetComponents<MonoBehaviour>().Any(x=>x&&x.GetType().FullName=="Grea.CreatorSkeletonMesh")?null:"spine-shows-a-box";
            case "canvas":
                var scaler=component.GetComponent<CanvasScaler>();
                return scaler&&scaler.uiScaleMode==CanvasScaler.ScaleMode.ScaleWithScreenSize&&scaler.screenMatchMode==FitMode(spec.fit)&&
                    scaler.matchWidthOrHeight==(spec.fit=="height"?1:0)?null:"canvas-fit-differs";
            default:return null;
        }
    }
    // Also used where scenes are saved; a project without scenes does not have that file.
    static CanvasScaler.ScreenMatchMode FitMode(string fit)=>fit=="all"?CanvasScaler.ScreenMatchMode.Expand:
        fit=="cover"?CanvasScaler.ScreenMatchMode.Shrink:CanvasScaler.ScreenMatchMode.MatchWidthOrHeight;
    static bool SpineHasData(Component component) {
        using(var saved=new SerializedObject(component)) {
            var data=saved.FindProperty("skeletonDataAsset");
            return data!=null&&data.propertyType==SerializedPropertyType.ObjectReference&&data.objectReferenceValue!=null;
        }
    }
    static UnityEngine.Object AssetOf(Plan plan,string id) {
        var texture=(plan.textures??Array.Empty<TextureSpec>()).FirstOrDefault(x=>x.id==id);
        return texture==null?null:AssetDatabase.LoadAssetAtPath<Sprite>(texture.path);
    }
}
