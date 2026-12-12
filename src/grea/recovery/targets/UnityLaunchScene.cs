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
    static partial void SaveSourceScene(Plan plan, Dictionary<string, GameObject> live, ref SourceSceneResult result)
    {
        var spec = plan.launchScene;
        if (String.IsNullOrEmpty(spec?.sourceId)) return;
        if (String.IsNullOrEmpty(spec.path) || !spec.path.StartsWith("Assets/Game/Scenes/Source/", StringComparison.Ordinal)
            || spec.path.Contains("..") || !spec.path.EndsWith(".unity", StringComparison.Ordinal)
            || File.Exists(spec.path) || File.Exists(spec.path + ".meta"))
            throw new InvalidOperationException("Invalid or occupied launch scene path");
        var byId = plan.nodes.ToDictionary(n => n.sourceId);
        var previous = SceneManager.GetActiveScene();
        EnsureNativeDirectory(Path.GetDirectoryName(spec.path));
        AssetDatabase.Refresh();
        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Additive);
        try
        {
            SceneManager.SetActiveScene(scene);
            var root = UnityEngine.Object.Instantiate(live[spec.root], null, false);
            root.name = live[spec.root].name;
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
                if (!go.GetComponent<GraphicRaycaster>()) go.AddComponent<GraphicRaycaster>();
            }
            bool hasCanvas=spec.canvasNodes?.Length>0;
            if(hasCanvas) new GameObject("Source EventSystem",typeof(EventSystem),typeof(StandaloneInputModule));
            File.WriteAllText(spec.path + ".meta", "fileFormatVersion: 2\nguid: " + spec.guid + "\n");
            if (!EditorSceneManager.SaveScene(scene, spec.path))
                throw new InvalidOperationException("Could not save launch scene " + spec.sourceId);
            AssetDatabase.ImportAsset(spec.path, ImportAssetOptions.ForceSynchronousImport);
            if (!EditorSceneManager.CloseScene(scene, true))
                throw new InvalidOperationException("Could not close saved launch scene");
            scene = EditorSceneManager.OpenScene(spec.path, OpenSceneMode.Additive);
            var roots=scene.GetRootGameObjects();
            var saved=roots.Select(go=>go.GetComponent<RecoveredSourceScene>()).Single(component=>component);
            if (!saved || saved.sourceId != spec.sourceId || saved.rootId != spec.root
                || !spec.nodes.SequenceEqual(saved.nodeIds) || saved.sourceNodes.Length != spec.nodeCount
                || AssetDatabase.AssetPathToGUID(spec.path) != spec.guid)
                throw new InvalidOperationException("Reopened launch scene identity differs from the source graph");
            if(hasCanvas && !roots.Any(go=>go.GetComponent<EventSystem>() && go.GetComponent<StandaloneInputModule>()))
                throw new InvalidOperationException("Reopened launch scene is missing native UI input");
            var reopened = SavedNodeMap(plan.nodes, saved.gameObject, spec, byId);
            var globalIds = new string[spec.nodeCount];
            for (int i = 0; i < spec.nodes.Length; i++)
            {
                var id = spec.nodes[i];
                var node = saved.sourceNodes[i];
                if (!node || node != reopened[id] || node.name != byId[id].name || node.gameObject.scene != scene)
                    throw new InvalidOperationException("Reopened launch scene node differs: " + id);
                var persistentId = GlobalObjectId.GetGlobalObjectIdSlow(node.gameObject);
                if (persistentId.assetGUID.ToString() != spec.guid || persistentId.targetObjectId == 0)
                    throw new InvalidOperationException("No saved scene identity for " + id);
                globalIds[i] = persistentId.ToString();
            }
            var existing = EditorBuildSettings.scenes.Where(s => s.path != spec.path);
            EditorBuildSettings.scenes = new[] {new EditorBuildSettingsScene(spec.path, true)}.Concat(existing).ToArray();
            AssetDatabase.SaveAssets();
            result = new SourceSceneResult {sourceId=spec.sourceId, root=spec.root, path=spec.path, guid=spec.guid,
                sha256=Hash(spec.path), nodeIds=saved.nodeIds, globalObjectIds=globalIds, savedReopened=true,
                buildSettingsSha256=Hash("ProjectSettings/EditorBuildSettings.asset"),
                enabledBuildScenes=EditorBuildSettings.scenes.Where(s => s.enabled).Select(s => s.path).ToArray()};
        }
        finally
        {
            if (previous.IsValid() && previous.isLoaded) SceneManager.SetActiveScene(previous);
            if (scene.IsValid() && scene.isLoaded) EditorSceneManager.CloseScene(scene, true);
        }
    }
}
