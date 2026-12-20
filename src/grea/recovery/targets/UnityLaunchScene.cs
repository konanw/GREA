using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Grea;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.SceneManagement;
using UnityEngine.UI;

public static partial class GreaRecoveryImporter
{
    // Every scene of the source becomes a Unity scene of its own. The launch scene, when the source names one, comes
    // first in the build; a game that loads the others by name finds them there too.
    static partial void SaveSourceScenes(Plan plan, Dictionary<string, GameObject> live,
        Func<Dictionary<string, RectTransform>, Dictionary<string, RectTransform>, string[]> referenceFailures,
        ref SourceSceneResult launch, List<SourcePrefabResult> saved)
    {
        var specs = plan.sourceScenes ?? Array.Empty<SourceSceneSpec>();
        if (specs.Length == 0) return;
        var byId = plan.nodes.ToDictionary(n => n.sourceId);
        var results = new Dictionary<string, SourceSceneResult>();
        for (int i = 0; i < specs.Length; i++) {
            NativeCheckpoint("source-scenes", i, specs.Length);
            results.Add(specs[i].sourceId, SaveSourceScene(plan, specs[i], live, byId, referenceFailures, saved));
        }
        var ordered = specs.OrderByDescending(s => s.launch).Select(s => s.path).ToArray();
        var others = EditorBuildSettings.scenes.Where(s => !ordered.Contains(s.path)).ToArray();
        var own = ordered.Select(path => new EditorBuildSettingsScene(path, true)).ToArray();
        EditorBuildSettings.scenes = specs.Any(s => s.launch) ? own.Concat(others).ToArray() : others.Concat(own).ToArray();
        AssetDatabase.SaveAssets();
        if (String.IsNullOrEmpty(plan.launchScene?.sourceId) || !results.TryGetValue(plan.launchScene.sourceId, out launch)) return;
        launch.buildSettingsSha256 = Hash("ProjectSettings/EditorBuildSettings.asset");
        launch.enabledBuildScenes = EditorBuildSettings.scenes.Where(s => s.enabled).Select(s => s.path).ToArray();
    }

    static SourceSceneResult SaveSourceScene(Plan plan, SourceSceneSpec spec, Dictionary<string, GameObject> live, Dictionary<string, NodeSpec> byId,
        Func<Dictionary<string, RectTransform>, Dictionary<string, RectTransform>, string[]> referenceFailures, List<SourcePrefabResult> results)
    {
        if (String.IsNullOrEmpty(spec.path) || !spec.path.StartsWith("Assets/Game/Scenes/Source/", StringComparison.Ordinal)
            || spec.path.Contains("..") || !spec.path.EndsWith(".unity", StringComparison.Ordinal)
            || File.Exists(spec.path) || File.Exists(spec.path + ".meta"))
            throw new InvalidOperationException("Invalid or occupied source scene path");
        var previous = SceneManager.GetActiveScene();
        EnsureNativeDirectory(Path.GetDirectoryName(spec.path));
        AssetDatabase.Refresh();
        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Additive);
        try
        {
            SceneManager.SetActiveScene(scene);
            var root = UnityEngine.Object.Instantiate(live[spec.root], null, false);
            root.name = live[spec.root].name;
            // Creator switches a scene on when it runs it. The compatibility code does that itself; without it, the
            // scene has to be on as soon as Unity opens it.
            if (!SourceRuntimePresent()) root.SetActive(true);
            if (root.scene != scene) SceneManager.MoveGameObjectToScene(root, scene);
            var nodes = SavedNodeMap(plan.nodes, root, spec, byId);
            var binding = root.AddComponent<RecoveredSourceScene>();
            binding.sourceId = spec.sourceId;
            binding.rootId = spec.root;
            binding.nodeIds = spec.nodes;
            binding.sourceNodes = spec.nodes.Select(id => (Transform)nodes[id]).ToArray();
            foreach (var id in spec.canvasNodes ?? Array.Empty<string>())
            {
                var go = nodes[id].gameObject;
                var canvas = go.GetComponent<Canvas>();
                if (!canvas) canvas = go.AddComponent<Canvas>();
                canvas.renderMode = RenderMode.ScreenSpaceOverlay;
                var scaler = go.GetComponent<CanvasScaler>();
                if (!scaler) scaler = go.AddComponent<CanvasScaler>();
                scaler.uiScaleMode = CanvasScaler.ScaleMode.ScaleWithScreenSize;
                var size = byId[id].size;
                scaler.referenceResolution = size[0] > 0 && size[1] > 0
                    ? new Vector2(size[0], size[1]) : new Vector2(plan.designSize[0], plan.designSize[1]);
                // The compatibility code applies the source's fit itself when the game starts.
                var fit = SourceRuntimePresent() ? null : plan.ComponentsOn(new[] {id}).FirstOrDefault(c => c.type == "cc.Canvas")?.substitute?.fit;
                scaler.screenMatchMode = FitMode(fit);
                scaler.matchWidthOrHeight = fit == "height" ? 1 : 0;
                if (!go.GetComponent<GraphicRaycaster>()) go.AddComponent<GraphicRaycaster>();
            }
            bool hasCanvas=spec.canvasNodes?.Length>0;
            if(hasCanvas) new GameObject("Source EventSystem",typeof(EventSystem),typeof(StandaloneInputModule));
            File.WriteAllText(spec.path + ".meta", "fileFormatVersion: 2\nguid: " + spec.guid + "\n");
            if (!EditorSceneManager.SaveScene(scene, spec.path))
                throw new InvalidOperationException("Could not save source scene " + spec.sourceId);
            AssetDatabase.ImportAsset(spec.path, ImportAssetOptions.ForceSynchronousImport);
            if (!EditorSceneManager.CloseScene(scene, true))
                throw new InvalidOperationException("Could not close saved source scene");
            scene = EditorSceneManager.OpenScene(spec.path, OpenSceneMode.Additive);
            var roots=scene.GetRootGameObjects();
            var saved=roots.Select(go=>go.GetComponent<RecoveredSourceScene>()).Single(component=>component);
            if (!saved || saved.sourceId != spec.sourceId || saved.rootId != spec.root
                || !spec.nodes.SequenceEqual(saved.nodeIds) || saved.sourceNodes.Length != spec.nodeCount
                || AssetDatabase.AssetPathToGUID(spec.path) != spec.guid)
                throw new InvalidOperationException("Reopened source scene identity differs from the source graph");
            if(hasCanvas && !roots.Any(go=>go.GetComponent<EventSystem>() && go.GetComponent<StandaloneInputModule>()))
                throw new InvalidOperationException("Reopened source scene is missing native UI input");
            var reopened = SavedNodeMap(plan.nodes, saved.gameObject, spec, byId);
            var globalIds = new string[spec.nodeCount];
            for (int i = 0; i < spec.nodes.Length; i++)
            {
                var id = spec.nodes[i];
                var node = saved.sourceNodes[i];
                if (!node || node != reopened[id] || node.name != byId[id].name || node.gameObject.scene != scene)
                    throw new InvalidOperationException("Reopened source scene node differs: " + id);
                var persistentId = GlobalObjectId.GetGlobalObjectIdSlow(node.gameObject);
                if (persistentId.assetGUID.ToString() != spec.guid || persistentId.targetObjectId == 0)
                    throw new InvalidOperationException("No saved scene identity for " + id);
                globalIds[i] = persistentId.ToString();
            }
            results.Add(ReadSourceScene(plan, spec, scene, reopened, byId, referenceFailures));
            return new SourceSceneResult {sourceId=spec.sourceId, root=spec.root, path=spec.path, guid=spec.guid,
                sha256=Hash(spec.path), nodeIds=saved.nodeIds, globalObjectIds=globalIds, savedReopened=true};
        }
        finally
        {
            GreaSavedObject.Finished();
            if (previous.IsValid() && previous.isLoaded) SceneManager.SetActiveScene(previous);
            if (scene.IsValid() && scene.isLoaded) EditorSceneManager.CloseScene(scene, true);
        }
    }
    // The same readings as a source Prefab, taken from the reopened scene. Its Canvas sizes itself to the screen, so node
    // geometry is compared in the preview scene, which keeps the design size, and not here.
    static SourcePrefabResult ReadSourceScene(Plan plan, SourceSceneSpec spec, Scene scene, Dictionary<string, RectTransform> nodes,
        Dictionary<string, NodeSpec> byId, Func<Dictionary<string, RectTransform>, Dictionary<string, RectTransform>, string[]> referenceFailures)
    {
        GreaSavedObject.Reading(scene);
        var objects = nodes.ToDictionary(x => x.Key, x => x.Value.gameObject);
        var failures = referenceFailures(nodes, nodes);
        var components = ReadSourceComponentCoverage(plan, objects, new HashSet<string>(failures));
        var owned = plan.ComponentsFor(spec);
        var result = new SourcePrefabResult {
            sourceId=spec.sourceId, path=spec.path, guid=AssetDatabase.AssetPathToGUID(spec.path), nodeCount=nodes.Count,
            importPlanSha256=nativeProgress.planSha256, sourceManifestSha256=plan.sourceManifestSha256, prefabSha256=Hash(spec.path),
            savedReloaded=true, geometryPhase="canvas-sized-by-screen",
            missingScripts=objects.Values.Sum(GameObjectUtility.GetMonoBehavioursWithMissingScriptCount),
            components=components, staticFieldBindings=ReadStaticFields(plan, objects),
            staticProgressFields=ReadStaticProgress(plan, objects), toggleFields=ReadStaticToggles(plan, objects),
            staticLayoutFields=ReadStaticLayoutCompletion(plan, objects),
            behaviorBindings=owned.Where(c => c.convertible && !String.IsNullOrEmpty(c.behaviorBinding?.typeName))
                .Select(c => GreaRecoveryBehaviorBindings.ReadPersistent(c.behaviorBinding, objects[c.node], c.sourceId, c.enabled)).ToArray(),
            staticControlFields=plan.staticControlBindings==null ? null
                : ReadStaticControls(plan.staticControlBindings.Where(x => objects.ContainsKey(x.node)).ToArray(), objects),
            nodes=spec.nodes.Select(id => DescribeNode(byId[id], nodes[id], components, objects[id], true)).ToArray(),
            referencesVerified=failures.Length==0, referenceFailures=failures
        };
        BindPhysicalNodeComponents(result.nodes, components);
        return result;
    }
}
