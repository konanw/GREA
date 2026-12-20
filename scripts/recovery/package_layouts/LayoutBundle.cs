// Put one object of every script class of the named assemblies in an AssetBundle; its TypeTrees are the layouts.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;

public static class LayoutBundle
{
    public static void Run()
    {
        var assemblies = new[] { "UnityEngine.UI", "Unity.TextMeshPro" };
        Directory.CreateDirectory("Assets/Layouts");
        var paths = new List<string>();
        var types = AppDomain.CurrentDomain.GetAssemblies().Where(a => assemblies.Contains(a.GetName().Name)).SelectMany(a => a.GetTypes())
            .Where(t => !t.IsAbstract && !t.IsGenericType && typeof(UnityEngine.Object).IsAssignableFrom(t)).OrderBy(t => t.FullName);
        foreach (var type in types)
        {
            var path = $"Assets/Layouts/{paths.Count}" + (typeof(MonoBehaviour).IsAssignableFrom(type) ? ".prefab" : ".asset");
            if (typeof(MonoBehaviour).IsAssignableFrom(type))
            {
                var owner = new GameObject("layout");
                owner.SetActive(false);
                var added = owner.AddComponent(type) != null;
                if (added) PrefabUtility.SaveAsPrefabAsset(owner, path);
                UnityEngine.Object.DestroyImmediate(owner);
                if (!added) continue;
            }
            else
            {
                var asset = ScriptableObject.CreateInstance(type);
                if (asset == null || MonoScript.FromScriptableObject(asset) == null) continue;
                AssetDatabase.CreateAsset(asset, path);
            }
            paths.Add(path);
        }
        AssetDatabase.SaveAssets();
        Directory.CreateDirectory("Out");
        var build = new AssetBundleBuild { assetBundleName = "layouts", assetNames = paths.ToArray() };
        if (BuildPipeline.BuildAssetBundles("Out", new[] { build }, BuildAssetBundleOptions.ForceRebuildAssetBundle,
                EditorUserBuildSettings.activeBuildTarget) == null)
            throw new InvalidOperationException("The layout bundle was not built");
    }
}
