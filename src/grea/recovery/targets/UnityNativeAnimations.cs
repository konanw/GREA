// Editor-only native cc.Animation: an Animator whose controller holds one state per source clip.
// Clip assets come from the 3.x clip importer (.creatorclip); their paths are read from the clip index the
// package step writes. Identity paths come from the frozen plan.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Animations;
using UnityEngine;

public static partial class GreaRecoveryImporter
{
    const string NativeClipIndex = "Assets/Game/Editor/Conversion/creator38-clips.json";

    [Serializable] sealed class NativeClipRow { public string sourceId, path; }
    [Serializable] sealed class NativeClipIndexFile { public NativeClipRow[] clips; }

    static Dictionary<string, string> nativeClipPaths;

    static Dictionary<string, string> NativeClipPaths()
    {
        if (nativeClipPaths != null) return nativeClipPaths;
        nativeClipPaths = new Dictionary<string, string>(StringComparer.Ordinal);
        if (File.Exists(NativeClipIndex))
            foreach (var row in JsonUtility.FromJson<NativeClipIndexFile>(File.ReadAllText(NativeClipIndex)).clips ?? Array.Empty<NativeClipRow>())
                nativeClipPaths[row.sourceId] = row.path;
        return nativeClipPaths;
    }

    /// <summary>
    /// Creator 3.x cc.Animation as an Animator. Each clip is a state named after the clip; the default state is
    /// the default clip when playOnLoad is set and an empty state otherwise, matching Creator, which plays
    /// nothing until code asks. A clip's source speed becomes its state speed.
    /// </summary>
    static Animator ConfigureNativeAnimation(GameObject go, ComponentSpec spec, List<string> diagnostics)
    {
        var control = spec.nativeControl;
        if (string.IsNullOrEmpty(spec.controllerPath) || !spec.controllerPath.StartsWith("Assets/", StringComparison.Ordinal) || spec.controllerPath.Contains(".."))
            throw new InvalidOperationException("Unsafe native animation controller path: " + spec.sourceId);
        var clips = new List<(string id, AnimationClip clip, float speed)>();
        foreach (var id in control.clips ?? Array.Empty<string>())
        {
            if (!NativeClipPaths().TryGetValue(id, out var path))
            {
                diagnostics.Add("NATIVE_ANIMATION_CLIP_MISSING: " + spec.sourceId + " " + id);
                continue;
            }
            var clip = AssetDatabase.LoadAssetAtPath<AnimationClip>(path);
            if (clip == null)
            {
                diagnostics.Add("NATIVE_ANIMATION_CLIP_MISSING: " + spec.sourceId + " " + id);
                continue;
            }
            var motion = JsonUtility.FromJson<MotionSpec>(File.ReadAllText(path));
            clips.Add((id, clip, motion != null && motion.speedKnown ? motion.speed : 1f));
        }
        PublishNativeAsset(spec.controllerPath, GeneratedAssetGuid("animation-controller", spec.controllerPath), draft =>
        {
            var controller = AnimatorController.CreateAnimatorControllerAtPath(draft);
            var machine = controller.layers[0].stateMachine;
            var idle = machine.AddState("None");
            machine.defaultState = idle;
            var names = new HashSet<string>(StringComparer.Ordinal) { "None" };
            foreach (var (id, clip, speed) in clips)
            {
                var name = clip.name;
                for (var n = 2; !names.Add(name); n++) name = clip.name + " " + n;
                var state = machine.AddState(name);
                state.motion = clip;
                state.speed = speed;
                if (control.playOnLoad && id == control.defaultClip) machine.defaultState = state;
            }
            EditorUtility.SetDirty(controller); AssetDatabase.SaveAssetIfDirty(controller);
        });
        // Editor GetComponent returns a fake-null object for a missing component, so ?? never adds it.
        if (!go.TryGetComponent(out Animator animator)) animator = go.AddComponent<Animator>();
        if (!animator)
        {
            diagnostics.Add("NATIVE_ANIMATION_ANIMATOR_REFUSED: " + spec.sourceId);
            return null;
        }
        animator.runtimeAnimatorController = AssetDatabase.LoadAssetAtPath<AnimatorController>(spec.controllerPath);
        animator.enabled = spec.enabled;
        return animator;
    }
}
