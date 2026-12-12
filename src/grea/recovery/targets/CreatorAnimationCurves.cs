using System;
using System.Collections.Generic;
using UnityEngine;

namespace Grea
{
    // One keyframe of a source animation curve. `kind` says which fields hold the value:
    // number (numbers[0]), bool (flag), array (numbers), vector (valueType + numbers), asset (uuid), null, or
    // json (any other shape, kept as JSON text). `easing` or `bezier` hold the source `curve` when hasCurve.
    [Serializable] public sealed class CreatorCurveKeyframe
    {
        public double frame;
        public string kind;
        public double[] numbers;
        public bool flag;
        public string uuid;
        public int valueType;
        public string json;
        public bool hasCurve;
        public string easing;
        public double[] bezier;
        public string motionPath;
    }

    // The keyframes of one animated property. `path` is the node path inside the clip ("" for the clip's own
    // root); `component` is the component name for component properties ("" for node properties).
    [Serializable] public sealed class CreatorCurveTrack
    {
        public string path;
        public string component;
        public string property;
        public CreatorCurveKeyframe[] keyframes;
    }

    // The source curves of one animation clip. `source` is the clip's original curve data as JSON text, kept for
    // legacy code that reads `clip.curveData`; rewritten code reads `tracks`.
    [Serializable] public sealed class CreatorClipCurves
    {
        public string sourceId;
        public string source;
        public CreatorCurveTrack[] tracks;

        public CreatorCurveTrack Track(string path, string property, string component = "")
        {
            foreach (var track in tracks ?? Array.Empty<CreatorCurveTrack>())
                if (track.path == (path ?? "") && track.property == property && track.component == (component ?? ""))
                    return track;
            return null;
        }
    }

    // The source animation curves of an export: a data asset in the content package's configuration, so it loads
    // on every platform through the same content system as the asset index.
    public static class CreatorAnimationCurves
    {
        public const string File = "AnimationCurves.json";
        [Serializable] sealed class Document { public CreatorClipCurves[] clips; }
        static Dictionary<string, CreatorClipCurves> clips;

        public static CreatorClipCurves Find(string sourceId)
        {
            if (clips == null) {
                clips = new Dictionary<string, CreatorClipCurves>();
                var asset = CreatorContent.Load<TextAsset>(CreatorContent.PackageConfig + File);
                if (asset)
                    foreach (var clip in JsonUtility.FromJson<Document>(asset.text).clips ?? Array.Empty<CreatorClipCurves>())
                        clips[clip.sourceId] = clip;
            }
            return sourceId != null && clips.TryGetValue(sourceId, out var found) ? found : null;
        }
    }
}
