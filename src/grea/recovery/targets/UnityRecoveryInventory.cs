// Editor-only inventory; never explicitly saves assets or enters Play Mode.
// Unity/importer callbacks may still dirty caches: callers must audit and restore exact input bytes.
using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Reflection;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

public static class UnityRecoveryInventory
{
    static bool HasMissingReference(SerializedProperty property)
    {
        if (property.propertyType != SerializedPropertyType.ObjectReference || property.objectReferenceValue != null)
            return false;
#if UNITY_6000_6_OR_NEWER
        return property.objectReferenceEntityIdValue != EntityId.None;
#else
        return property.objectReferenceInstanceIDValue != 0;
#endif
    }
    [Serializable] public class Request { public string[] prefabs, scenes, resources; public bool inspectContent; }
    [Serializable] public class ScriptRow { public string path, guid, type; public string[] methods; }
    [Serializable] public class PrefabRow { public string path, guid; public int nodes, missingScripts; public string[] missingReferences; public string error; }
    [Serializable] public class ConfigReference { public string owner, ownerType, property, config; }
    [Serializable] public class ResourceRow { public string path,key,guid,loadedGuid,type,error; }
    [Serializable] public class ContentRow { public string path, guid, type; public string[] dependencies; }
    [Serializable] public class Report { public string unityVersion; public ScriptRow[] scripts; public PrefabRow[] prefabs, scenes; public ResourceRow[] resources; public ContentRow[] content; public ConfigReference[] configReferences; public string gameplay = "not_run"; }
    static void ConfigLink(string owner, UnityEngine.Object value, SerializedProperty property, List<ConfigReference> links)
    {
        if(property.propertyType != SerializedPropertyType.ObjectReference || !(property.objectReferenceValue is TextAsset)) return;
        var path=AssetDatabase.GetAssetPath(property.objectReferenceValue);
        if(path.StartsWith("Assets/Game/Content/Config/",StringComparison.Ordinal))
            links.Add(new ConfigReference {owner=owner,ownerType=value.GetType().FullName,property=property.propertyPath,config=path});
    }
    static void InspectRoots(GameObject[] roots, PrefabRow row, List<ConfigReference> configLinks)
    {
                var nodes=roots.SelectMany(root=>root.GetComponentsInChildren<Transform>(true)).ToArray();row.nodes=nodes.Length;
                var missing=new List<string>();
                foreach(var node in nodes)
                {
                    row.missingScripts+=GameObjectUtility.GetMonoBehavioursWithMissingScriptCount(node.gameObject);
                    foreach(var component in node.GetComponents<Component>())
                    {
                        if(component==null) continue;
                        using(var so=new SerializedObject(component))
                        {
                            var prop=so.GetIterator();
                            while(prop.Next(true)) {
                                if(HasMissingReference(prop))
                                    missing.Add(node.name+":"+component.GetType().FullName+":"+prop.propertyPath);
                                ConfigLink(row.path,component,prop,configLinks);
                            }
                        }
                    }
                }
                row.missingReferences=missing.ToArray();
    }
    public static void Run()
    {
        var input = Environment.GetEnvironmentVariable("GREA_RECOVERY_INVENTORY_REQUEST");
        var output = Environment.GetEnvironmentVariable("GREA_RECOVERY_INVENTORY_OUTPUT");
        if (string.IsNullOrEmpty(input) || string.IsNullOrEmpty(output) || File.Exists(output))
            throw new InvalidOperationException("Explicit request and new output required");
        var request = JsonUtility.FromJson<Request>(File.ReadAllText(input));
        var configLinks = new List<ConfigReference>();
        var scripts = new List<ScriptRow>();
        foreach (var guid in AssetDatabase.FindAssets("t:MonoScript", new[] {"Assets/Game"}).OrderBy(x=>x))
        {
            var path = AssetDatabase.GUIDToAssetPath(guid);
            var script = AssetDatabase.LoadAssetAtPath<MonoScript>(path);
            var type = script == null ? null : script.GetClass();
            scripts.Add(new ScriptRow {path=path, guid=guid, type=type==null?"":type.FullName,
                methods=type==null?new string[0]:type.GetMethods(BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.Static|BindingFlags.Instance|BindingFlags.DeclaredOnly)
                    .Select(m=>m.ToString()).OrderBy(x=>x).ToArray()});
        }
        var prefabs = new List<PrefabRow>();
        foreach (var path in request.prefabs??new string[0])
        {
            if (!path.StartsWith("Assets/",StringComparison.Ordinal) || !path.EndsWith(".prefab",StringComparison.Ordinal) || path.Split('/').Contains(".."))
                throw new InvalidOperationException("Invalid asset path");
            var row = new PrefabRow {path=path,guid=AssetDatabase.AssetPathToGUID(path)};
            GameObject root=null;
            try
            {
                root=PrefabUtility.LoadPrefabContents(path);
                InspectRoots(new[]{root},row,configLinks);
            }
            catch(Exception e) {row.error=e.ToString();}
            finally {if(root!=null)PrefabUtility.UnloadPrefabContents(root);}
            prefabs.Add(row);
        }
        var scenes=new List<PrefabRow>();
        foreach(var path in request.scenes??new string[0]) {
            if(!path.StartsWith("Assets/",StringComparison.Ordinal)||!path.EndsWith(".unity",StringComparison.Ordinal)||path.Split('/').Contains(".."))
                throw new InvalidOperationException("Invalid scene path");
            var row=new PrefabRow {path=path,guid=AssetDatabase.AssetPathToGUID(path)};
            var scene=default(UnityEngine.SceneManagement.Scene);
            try {
                scene=EditorSceneManager.OpenScene(path,OpenSceneMode.Additive);
                InspectRoots(scene.GetRootGameObjects(),row,configLinks);
            } catch(Exception e) {row.error=e.ToString();}
            finally {if(scene.IsValid())EditorSceneManager.CloseScene(scene,true);}
            scenes.Add(row);
        }
        var resources=new List<ResourceRow>();
        foreach(var path in request.resources??new string[0]) {
            if(!path.StartsWith("Assets/",StringComparison.Ordinal)||!path.Contains("/Resources/")||path.Split('/').Contains(".."))
                throw new InvalidOperationException("Invalid Resources path");
            var row=new ResourceRow {path=path,guid=AssetDatabase.AssetPathToGUID(path)};
            try {
                var type=AssetDatabase.GetMainAssetTypeAtPath(path);row.type=type.FullName;
                var key=path.Substring(path.LastIndexOf("/Resources/",StringComparison.Ordinal)+11);
                row.key=key.Substring(0,key.Length-Path.GetExtension(key).Length);
                var value=Resources.Load(row.key,type);
                row.loadedGuid=value==null?"":AssetDatabase.AssetPathToGUID(AssetDatabase.GetAssetPath(value));
                if(row.loadedGuid!=row.guid)row.error="Resources key/type resolves to a different asset";
            } catch(Exception e) {row.error=e.ToString();}
            resources.Add(row);
        }
        var content = new List<ContentRow>();
        if(request.inspectContent)
        foreach(var guid in AssetDatabase.FindAssets("t:ScriptableObject",new[]{"Assets/Game/Content"}).OrderBy(x=>x))
        {
            var path=AssetDatabase.GUIDToAssetPath(guid);var value=AssetDatabase.LoadMainAssetAtPath(path);
            if(value==null)continue;
            content.Add(new ContentRow {path=path,guid=guid,type=value.GetType().FullName,dependencies=AssetDatabase.GetDependencies(path,false).Where(p=>p!=path).OrderBy(p=>p).ToArray()});
            // Font glyph tables do not consume gameplay configuration and can be very large.
            if(value.GetType().FullName=="TMPro.TMP_FontAsset")continue;
            using(var so=new SerializedObject(value)) {
                var property=so.GetIterator();while(property.Next(true))ConfigLink(path,value,property,configLinks);
            }
        }
        Directory.CreateDirectory(Path.GetDirectoryName(output));
        File.WriteAllText(output,JsonUtility.ToJson(new Report {unityVersion=Application.unityVersion,scripts=scripts.ToArray(),prefabs=prefabs.ToArray(),scenes=scenes.ToArray(),resources=resources.ToArray(),content=content.ToArray(),configReferences=configLinks.ToArray()},true));
    }
}
