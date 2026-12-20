// Conversion-only Editor adapter: native-mode sp.Skeleton as spine-unity 4.3 SkeletonGraphic + SkeletonAnimation.
// Installed with the Spine 4.3 runtime (pipeline/creator_spine43.py); GreaNativeControls finds it by name, so
// projects without the runtime still compile.
using System;
using System.Collections.Generic;
using System.IO;
using Spine.Unity;
using UnityEditor;
using UnityEngine;
using UnityEngine.UI;

public static class NativeSpineControls
{
    const string DescriptorIndex = "Assets/Game/Editor/Conversion/spine-descriptors.json";
    const string PmaMaterial = "Packages/com.esotericsoftware.spine.spine-unity/Runtime/spine-unity/Materials/UI-PMATexture/SkeletonGraphicDefault.mat";
    const string StraightMaterial = "Packages/com.esotericsoftware.spine.spine-unity/Runtime/spine-unity/Materials/UI-StraightAlphaTex/SkeletonGraphicDefault-Straight.mat";

    [Serializable] sealed class Row { public string sourceId, path; }
    [Serializable] sealed class Index { public Row[] descriptors; }
    static Dictionary<string, string> descriptors;

    static string Descriptor(string sourceId)
    {
        if (descriptors == null)
        {
            descriptors = new Dictionary<string, string>(StringComparer.Ordinal);
            if (File.Exists(DescriptorIndex))
                foreach (var row in JsonUtility.FromJson<Index>(File.ReadAllText(DescriptorIndex)).descriptors ?? Array.Empty<Row>())
                    descriptors[row.sourceId] = row.path;
        }
        return descriptors.TryGetValue(sourceId ?? "", out var path) ? path : null;
    }

    /// <summary>The planned skeleton on its node (or on a child when the node already draws a Graphic).</summary>
    public static Component Apply(GreaNativeControls.Spec spec, bool enabled, GameObject go, List<string> diagnostics, string sourceId)
    {
        var target = go;
        if (go.GetComponent<Graphic>() && !go.GetComponent<SkeletonGraphic>())
        {
            // uGUI permits one Graphic per node: draw the skeleton ahead of the node's children, as Creator does.
            target = new GameObject("SkeletonGraphic", typeof(RectTransform), typeof(LayoutElement));
            var rect = (RectTransform)target.transform;
            rect.SetParent(go.transform, false); rect.SetAsFirstSibling();
            rect.anchorMin = Vector2.zero; rect.anchorMax = Vector2.one;
            if (go.transform is RectTransform parent) rect.pivot = parent.pivot;
            rect.offsetMin = rect.offsetMax = Vector2.zero;
            target.GetComponent<LayoutElement>().ignoreLayout = true;
        }
        if (!target.TryGetComponent(out SkeletonGraphic graphic)) graphic = target.AddComponent<SkeletonGraphic>();
        if (!target.TryGetComponent(out SkeletonAnimation animation)) animation = target.AddComponent<SkeletonAnimation>();
        if (!target.GetComponent<Grea.CreatorSkeletonMesh>()) target.AddComponent<Grea.CreatorSkeletonMesh>();
        graphic.raycastTarget = false;
        graphic.material = AssetDatabase.LoadAssetAtPath<Material>(spec.premultipliedAlpha ? PmaMaterial : StraightMaterial);
        var settings = graphic.MeshSettings; settings.pmaVertexColors = spec.premultipliedAlpha; graphic.MeshSettings = settings;
        if (!string.IsNullOrEmpty(spec.skeleton))
        {
            var path = Descriptor(spec.skeleton);
            var data = path == null ? null : AssetDatabase.LoadAssetAtPath<SkeletonDataAsset>(path);
            if (data == null) diagnostics.Add("NATIVE_SPINE_DATA_MISSING: " + sourceId + " " + spec.skeleton);
            graphic.skeletonDataAsset = data;
        }
        graphic.initialSkinName = string.IsNullOrEmpty(spec.skin) ? "" : spec.skin;
        animation.AnimationName = spec.animation ?? "";
        animation.loop = spec.loop;
        animation.timeScale = spec.timeScale;
        if (graphic.skeletonDataAsset != null) graphic.Initialize(true);
        graphic.enabled = enabled; animation.enabled = enabled;
        return graphic;
    }

    /// <summary>The skeleton renderer a plan placed on the node or its first child.</summary>
    public static Behaviour Find(GameObject go)
    {
        var graphic = go.GetComponent<SkeletonGraphic>();
        if (graphic == null && go.transform.childCount > 0) graphic = go.transform.GetChild(0).GetComponent<SkeletonGraphic>();
        return graphic;
    }
}
