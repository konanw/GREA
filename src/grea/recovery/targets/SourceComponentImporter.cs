using System;
using System.Collections.Generic;
using System.Linq;
using Grea;
using UnityEditor;
using UnityEngine;
using UnityEngine.UI;

public static partial class GreaRecoveryImporter
{
    // Creator 3.8 stores an outline in its label, so the node lists no component for it, or one without values. The outline is there before the
    // label is bound, because a label that sizes its node counts the outline on both sides.
    static ComponentSpec PrepareLabelOutline(Plan plan, GameObject go, NodeSpec node)
    {
        var own = plan.ComponentsOn(new[] {node.sourceId}).ToArray();
        // An outline component with values of its own is bound in the source's order, which is often after the label.
        var listed = own.FirstOrDefault(c => c.type == "cc.LabelOutline" && c.enabled && !String.IsNullOrEmpty(c.nativeSourceFields) &&
            (node.components ?? Array.Empty<string>()).Contains(c.sourceId));
        if (listed != null && own.Any(c => c.type == "cc.Label" && !c.bitmapLabel) && !go.GetComponent<CreatorLabelOutline>())
            go.AddComponent<CreatorLabelOutline>().Configure(null, listed.width, Color.black); // Binding sets its colour.
        var spec = own.FirstOrDefault(c => c.type == "cc.LabelOutline" && c.outlineColor != null && c.outlineColor.Length == 4 &&
            (String.IsNullOrEmpty(c.nativeSourceFields) || !(node.components ?? Array.Empty<string>()).Contains(c.sourceId)));
        // Creator draws no outline around a bitmap font.
        if (spec == null || !own.Any(c => c.type == "cc.Label" && !c.bitmapLabel)) return null;
        var outline = go.GetComponent<CreatorLabelOutline>();
        if (!outline) outline = go.AddComponent<CreatorLabelOutline>();
        outline.Configure(null, spec.width, new Color32((byte)spec.outlineColor[0], (byte)spec.outlineColor[1], (byte)spec.outlineColor[2], (byte)spec.outlineColor[3]));
        return spec;
    }

    // A label's text component changes with its font; the outline belongs around the one that is shown.
    static void FinishLabelOutline(ComponentSpec spec, GameObject go, List<RecoveredSourceNode.Binding> bindings)
    {
        if (spec == null) return;
        var outline = go.GetComponent<CreatorLabelOutline>();
        if (bindings.FirstOrDefault(b => b.type == "cc.Label")?.native is Text shown) {
            foreach (var previous in go.GetComponents<NativeStaticTextOutline>()) previous.enabled = false;
            outline.Configure(shown, spec.width, outline.Ink);
            outline.enabled = spec.enabled;
        } else {
            UnityEngine.Object.DestroyImmediate(outline); // The static import already outlined this label.
            foreach (var listed in bindings.Where(b => b.id == spec.sourceId)) listed.native = go.GetComponent<TMPro.TextMeshProUGUI>();
        }
    }

    static partial void HasSourceRuntime(ref bool present) => present = true;

    static partial void IsDeferredSourceRuntimeMarker(Component component,ref bool deferred)
    {
        deferred = component is RecoveredSourceNode;
    }

    static partial void DescribeSourceRuntimeBindings(GameObject node,ref string bindings)
    {
        if (!node.TryGetComponent(out RecoveredSourceNode marker)) return;
        bindings = string.Join(", ",(marker.components ?? Array.Empty<RecoveredSourceNode.Binding>()).Where(b=>b!=null)
            .Select(b=>b.type+"->"+(b.native?b.native.GetType().Name:"none")));
    }

    static partial void FindSourceRuntimeNative(GameObject node,string id,ref UnityEngine.Object native)
    {
        if (!node.TryGetComponent(out RecoveredSourceNode marker)) return;
        native = (marker.components ?? Array.Empty<RecoveredSourceNode.Binding>()).FirstOrDefault(b=>b!=null && b.id==id)?.native;
    }

    static partial void IdentifySourceRuntimePresentation(Transform child,ref bool generated)
    {
        if (!child || child.GetComponent<RecoveredSourceNode>() || !child.parent) return;
        var owner=child.parent.GetComponent<RecoveredSourceNode>();
        if (!owner) return;
        foreach(var binding in owner.components ?? Array.Empty<RecoveredSourceNode.Binding>()) {
            if (binding?.native is Graphic graphic && graphic.transform==child &&
                child.name==(graphic is Text ? nameof(Text) : graphic.GetType().Name)) {
                generated=true;return;
            }
        }
    }

    // Native-control mode: the source runtime drives a native progress bar through its own Slider carrier,
    // which binding adds beside the NativeProgressBar.
    static bool IsBindingAttached(Component component) =>
        component is Creator24SortOrder || component is Creator24SortRoot || component is CreatorLabelOutline ||
        component is CreatorAnimationPlayback || (component is Slider && component.GetComponent<NativeProgressBar>() != null);

    static partial void IsDeferredSourceRuntimeComponent(Component component,Plan plan,NodeSpec source,GameObject previous,ref bool deferred)
    {
        if (!component || plan == null || source == null) return;
        var marker=component.GetComponent<RecoveredSourceNode>();
        if (!marker) return;
        if (component is Graphic writer && component.GetComponent<CreatorStencilMask>() is CreatorStencilMask stencil && stencil.IsStencilOnly(writer)) {
            // Binding added this graphic for a mask without a picture, such as a circle; it follows the mask.
            IsDeferredSourceRuntimeComponent(stencil,plan,source,previous,ref deferred);
            return;
        }
        if (component is CreatorLabelOutline around && plan.ComponentsOn(new[] {source.sourceId}).Any(c => c.type == "cc.LabelOutline" &&
                (String.IsNullOrEmpty(c.nativeSourceFields) || !(source.components ?? Array.Empty<string>()).Contains(c.sourceId)) && Mathf.Approximately(c.width, around.Width))) {
            // Drawn for an outline the label itself stores. The instance draws its own when its label is bound.
            deferred=true;
            return;
        }
        if (component is CreatorSpriteMesh spriteMesh && spriteMesh.GetComponent<Image>() is Image sprite) {
            IsDeferredSourceRuntimeComponent(sprite,plan,source,previous,ref deferred);
            return;
        }
        if ((component.GetType().Namespace == "Spine.Unity" || component.GetType().FullName == "Grea.CreatorSkeletonMesh") && component.GetComponent<CreatorSpinePlayback>() is CreatorSpinePlayback playback && playback) {
            // The playback adds the Spine package's renderer and animation to its node; both follow it.
            IsDeferredSourceRuntimeComponent(playback,plan,source,previous,ref deferred);
            return;
        }
        if (component is CanvasRenderer renderer) {
            // Unity adds this alongside a runtime Graphic. Defer it only when
            // that exact Graphic is itself bound to a matching source component.
            var graphic=component.GetComponent<Graphic>();
            if (graphic && graphic.canvasRenderer==renderer) {
                bool graphicDeferred=false;
                IsDeferredSourceRuntimeComponent(graphic,plan,source,previous,ref graphicDeferred);
                if (graphicDeferred) {deferred=true;return;}
            }
        }
        if (component is ParticleSystemRenderer) {
            // Unity adds this with every ParticleSystem; it follows its particle system.
            var particles=component.GetComponent<ParticleSystem>();
            if (particles) {
                bool particlesDeferred=false;
                IsDeferredSourceRuntimeComponent(particles,plan,source,previous,ref particlesDeferred);
                if (particlesDeferred) {deferred=true;return;}
            }
        }
        var bindings=marker.components ?? Array.Empty<RecoveredSourceNode.Binding>();
        var sourceComponents=(source.components ?? Array.Empty<string>()).Select(plan.FindComponent).Where(c=>c!=null).ToArray();
        foreach(var binding in bindings.Where(b=>b!=null && b.native==component && !String.IsNullOrEmpty(b.type))) {
            var matching=sourceComponents.Where(c=>c.type==binding.type).ToArray();
            int expected=bindings.Count(b=>b!=null && b.type==binding.type && b.native is Component native && native.GetType()==component.GetType());
            // An ordinary missing-native projection may be rebound only for the
            // same source family and count on the instance.
            if (expected>0 && matching.Length==expected && matching.All(c=>!c.convertible)) {deferred=true;return;}
            // Binding attaches these to the saved template; the instance's construction node gets them only when
            // its own binding runs. Rebind them for the same source family and count.
            if (expected>0 && matching.Length==expected && IsBindingAttached(component)) {deferred=true;return;}
            // A converted Layout has both a Unity LayoutGroup and a separate
            // runtime carrier. The carrier exists only after template binding;
            // keep it for rebinding when the native groups match exactly.
            if (binding.type=="cc.Layout" && component is NativeStaticLayoutCompletion && expected==1 && matching.Length==1 && matching[0].convertible &&
                bindings.Count(b=>b!=null && b.native==component)==1 && previous) {
                var instanceLayout=previous.GetComponent<LayoutGroup>();
                var templateLayout=component.GetComponent<LayoutGroup>();
                if (instanceLayout && templateLayout && instanceLayout.GetType()==templateLayout.GetType()) {deferred=true;return;}
            }
        }
    }

    static partial void BindSourceRuntime(Plan plan, Dictionary<string,GameObject> nodes, Dictionary<string,NodeSpec> specs, string[] ids)
    {
        foreach (var id in ids) {
            var go = nodes[id];
            var node = specs[id];
            var marker = go.GetComponent<RecoveredSourceNode>();
            if (!marker) marker = go.AddComponent<RecoveredSourceNode>();
            marker.sourceId = id;
            marker.nodeUuid = node.nodeUuid;
            marker.sourceName = node.name;
            marker.sourceNameKnown = true;
            marker.zIndex = node.zIndex;
            marker.sourceGroupIndex = node.sourceGroupIndex; marker.sourceLayer = node.sourceLayer;
            marker.sourceSkewX = node.sourceSkewX; marker.sourceSkewY = node.sourceSkewY;
            marker.sourceIs3D = node.sourceIs3D;
            marker.sourceChildren = (node.children ?? Array.Empty<string>()).Select(child => nodes[child].transform).ToArray();
            var rgba = node.color;
            if (rgba != null && rgba.Length == 4) marker.sourceColor = new Color32((byte)rgba[0], (byte)rgba[1], (byte)rgba[2], (byte)rgba[3]);
            marker.sourceOpacity = (byte)Mathf.Clamp(node.opacity, 0, 255);
            var outlined = PrepareLabelOutline(plan, go, node);
            var bindings = (node.components ?? Array.Empty<string>()).Select(key => {
                var c = plan.FindComponent(key);
                var fields = c.staticFieldBinding?.fields ?? Array.Empty<UnityStaticFields.FieldSpec>();
                var progress = c.staticProgressBinding;
                var native=StaticReference(plan,nodes,key);
                // A sprite that keeps the transparent margin shows the untrimmed picture, which its source frame does not name.
                var untrimmed = c.type == "cc.Sprite" && c.convertible && !c.trim && native is Image converted ? converted.sprite : null;
                // Beside a label it is drawn by a text of its own.
                bool besideLabel = c.type == "cc.RichText" && node.components.Any(other => plan.FindComponent(other).type == "cc.Label");
                var runtimeComponent=besideLabel ? CreatorComponentState.AttachOwnRichText(go) : CreatorComponentState.AttachNative(c.type,go,native as Component);
                var authored=CreatorAuthored.Import(c.type,c.nativeSourceFields,id=>StaticReference(plan,nodes,id));
                if (c.type == "cc.Label")
                {
                    // Older graphs normalized these settings before storing typed source fields.
                    var labelLayout = authored as CreatorAuthored.LabelValues ?? new CreatorAuthored.LabelValues();
                    if (!labelLayout.has_fontSize) {
                        labelLayout.has_fontSize = true;
                        labelLayout.v_fontSize = c.fontSize > 0 ? c.fontSize : 40; // CCLabel.js, Creator 2.4.
                    }
                    if (!labelLayout.has_overflow) {
                        labelLayout.has_overflow = true;
                        labelLayout.v_overflow = c.overflow;
                    }
                    if (!labelLayout.has_enableWrapText) {
                        labelLayout.has_enableWrapText = true;
                        labelLayout.v_enableWrapText = c.wrap;
                    }
                    authored = labelLayout;
                }
                if ((c.type=="cc.Label" || c.type=="cc.RichText") && runtimeComponent is UnityEngine.UI.Graphic label)
                    label.color=marker.sourceColor;
                runtimeComponent=CreatorComponentState.ApplyImported(c.type,go,runtimeComponent,authored);
                if (untrimmed && runtimeComponent is Image picture) picture.sprite = untrimmed;
                if (runtimeComponent is Creator24SortOrder || runtimeComponent is Creator24SortRoot || runtimeComponent is CreatorLabelOutline)
                    ((Behaviour)runtimeComponent).enabled = c.enabled;
                // Switched off in the source: it is saved that way, and switched on when a script switches the source on.
                if (!c.enabled && (runtimeComponent is Graphic || runtimeComponent is Selectable || runtimeComponent is ScrollRect)) ((Behaviour)runtimeComponent).enabled = false;
                var binding = new RecoveredSourceNode.Binding {
                    id = c.sourceId, type = c.type, enabled = c.enabled, nativeDefaults=true,
                    authored=authored, native = runtimeComponent ? runtimeComponent : native,
                    barSprite = c.barSprite, progress = c.progress, totalLength = c.totalLength,
                    progressMode = progress != null ? progress.mode : c.mode, reverse = progress != null && progress.reverse,
                    text = c.text, fontSize = c.fontSize, bold = c.bold, horizontalAlign = c.horizontalAlign, verticalAlign = c.verticalAlign,
                    alignMode = c.alignMode, top = c.margins != null && c.margins.Length == 4 ? c.margins[3] : 0,
                    widget = c.type == "cc.Widget" ? new NativeStaticLayoutCompletion.WidgetSlot {
                        sourceComponentId=c.sourceId, sourceEnabled=c.enabled, targetUsesParentWhenNull=true,
                        target=c.target!=null && nodes.TryGetValue(c.target,out var target) ? target.transform as RectTransform : null,
                        alignFlags=c.flags, alignMode=c.alignMode, margins=StaticLayoutVec4(c.margins),
                        center=StaticLayoutVec2(c.center), absoluteMargins=new Vector4(StaticLayoutAt(c.absolute,0,true)?1:0,StaticLayoutAt(c.absolute,1,true)?1:0,
                            StaticLayoutAt(c.absolute,2,true)?1:0,StaticLayoutAt(c.absolute,3,true)?1:0),
                        centerAbsolute=new Vector2(StaticLayoutAt(c.centerAbsolute,0,true)?1:0,StaticLayoutAt(c.centerAbsolute,1,true)?1:0)
                    } : null,
                    fields = fields.Select(f => new RecoveredSourceNode.Field {
                        name = f.sourceFieldName, storage = f.fieldName, kind = f.kind, elementKind = f.elementKind,
                        mode = f.mode, reference = f.refValue, references = f.refValues,
                        leaves = (f.recordValues ?? Array.Empty<UnityStaticFields.RecordValueSpec>()).SelectMany(row =>
                            (row.fields ?? Array.Empty<UnityStaticFields.RecordFieldValueSpec>()).Select(leaf => new RecoveredSourceNode.FieldLeaf {
                                index = row.index, name = leaf.sourceFieldName, storage = leaf.fieldName, kind = leaf.kind, reference = leaf.refValue
                            })).ToArray()
                    }).ToArray()
                };
                if (binding.widget!=null && runtimeComponent is NativeStaticLayoutCompletion completion && completion.widget==null) {
                    completion.widget=binding.widget;
                    completion.sourceContractConfigured=true;
                }
                if (plan.authoredReferences != null && binding.native)
                    plan.authoredReferences[binding.id] = binding.native;
                return binding;
            }).ToList();
            FinishLabelOutline(outlined, go, bindings);
            if (!String.IsNullOrEmpty(node.sourceUITransformComponent)) {
                if (!(go.transform is RectTransform) || node.sourceComponentOrder == null ||
                    !node.sourceComponentOrder.Contains(node.sourceUITransformComponent) ||
                    bindings.Any(binding => binding.id == node.sourceUITransformComponent))
                    throw new InvalidOperationException("Source UITransform identity or order is unavailable: " + id);
                var transform = new RecoveredSourceNode.Binding {
                    id = node.sourceUITransformComponent, type = "cc.UITransform", enabled = node.sourceUITransformEnabled,
                    nativeDefaults = true, native = go.transform, fields = Array.Empty<RecoveredSourceNode.Field>()
                };
                var byId = bindings.Concat(new[] { transform }).ToDictionary(binding => binding.id, StringComparer.Ordinal);
                var ordered = new List<RecoveredSourceNode.Binding>();
                foreach (string componentId in node.sourceComponentOrder)
                    if (byId.TryGetValue(componentId, out var binding) && !ordered.Contains(binding)) ordered.Add(binding);
                foreach (var binding in bindings)
                    if (!ordered.Contains(binding)) ordered.Add(binding);
                marker.components = ordered.ToArray();
            } else marker.components = bindings.ToArray();
            if (PrefabUtility.IsPartOfPrefabInstance(marker))
                PrefabUtility.RecordPrefabInstancePropertyModifications(marker);
        }
        // A button whose picture the static import could not make gets it here, after every node has its components.
        foreach (var id in ids)
            if (nodes[id].TryGetComponent(out NativeStaticButtonTarget bound) && bound.Target && nodes[id].TryGetComponent(out Button button) &&
                !button.targetGraphic && bound.Target.TryGetComponent(out Graphic shown)) {
                button.targetGraphic = shown;
                if (PrefabUtility.IsPartOfPrefabInstance(button)) PrefabUtility.RecordPrefabInstancePropertyModifications(button);
            }
    }
}
