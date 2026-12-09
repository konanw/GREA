// Editor-only, explicitly pinned repair of missing Sprite references.
using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Security.Cryptography;
using UnityEditor;
using UnityEngine;

public static class UnityRecoveryReferenceRepair
{
    [Serializable] public class Fix { public string prefab, prefabSha256, property, sprite, spriteSha256, metaSha256; public long componentId; public int width, height; }
    [Serializable] public class Request { public Fix[] fixes; }
    [Serializable] public class Change { public string prefab, property, sprite; public long componentId; }
    [Serializable] public class Report { public string status; public Change[] changes; }
    static string Hash(string path) { using(var sha=SHA256.Create()) return BitConverter.ToString(sha.ComputeHash(File.ReadAllBytes(path))).Replace("-", "").ToLowerInvariant(); }
    static bool Missing(SerializedProperty property) {
        if(property.propertyType!=SerializedPropertyType.ObjectReference || property.objectReferenceValue!=null)return false;
#if UNITY_6000_6_OR_NEWER
        return property.objectReferenceEntityIdValue!=EntityId.None;
#else
        return property.objectReferenceInstanceIDValue!=0;
#endif
    }
    static void AssetPath(string path) {
        if(string.IsNullOrEmpty(path)||!path.StartsWith("Assets/Game/",StringComparison.Ordinal)||path.Contains("\\")||path.Split('/').Contains(".."))throw new Exception("Invalid asset path: "+path);
    }
    public static void Run() {
        var input=Environment.GetEnvironmentVariable("GREA_REFERENCE_REPAIR_REQUEST");
        var expected=Environment.GetEnvironmentVariable("GREA_REFERENCE_REPAIR_SHA256");
        var output=Environment.GetEnvironmentVariable("GREA_REFERENCE_REPAIR_OUTPUT");
        if(string.IsNullOrEmpty(input)||string.IsNullOrEmpty(output)||Directory.Exists(output)||Hash(input)!=expected)throw new Exception("Pinned request and new output required");
        var request=JsonUtility.FromJson<Request>(File.ReadAllText(input));
        if(request.fixes==null||request.fixes.Length==0)throw new Exception("Explicit fixes required");
        var work=new List<Tuple<Fix,Component,Sprite,GameObject>>();var keys=new HashSet<string>();
        // Validate the entire transaction before changing any object.
        foreach(var fix in request.fixes) {
            AssetPath(fix.prefab);AssetPath(fix.sprite);
            if(!fix.prefab.EndsWith(".prefab",StringComparison.Ordinal)||fix.property!="m_Sprite"||!keys.Add(fix.prefab+":"+fix.componentId+":"+fix.property))throw new Exception("Invalid or duplicate repair");
            if(Hash(fix.prefab)!=fix.prefabSha256||Hash(fix.sprite)!=fix.spriteSha256||Hash(fix.sprite+".meta")!=fix.metaSha256)throw new Exception("Asset changed before repair");
            var root=AssetDatabase.LoadAssetAtPath<GameObject>(fix.prefab);
            if(root==null)throw new Exception("Missing prefab");
            var found=root.GetComponentsInChildren<Component>(true).Where(c=>{string guid;long id;return c!=null&&AssetDatabase.TryGetGUIDAndLocalFileIdentifier(c,out guid,out id)&&id==fix.componentId;}).ToArray();
            if(found.Length!=1)throw new Exception("Component identity unresolved: "+fix.prefab+":"+fix.componentId);
            var component=found[0];
            if(!(component is UnityEngine.UI.Image))throw new Exception("Repair is limited to Image sprites");
            using(var so=new SerializedObject(component)){var property=so.FindProperty(fix.property);if(property==null||!Missing(property))throw new Exception("Expected missing reference");}
            var sprites=AssetDatabase.LoadAllAssetsAtPath(fix.sprite).OfType<Sprite>().ToArray();
            if(sprites.Length!=1)throw new Exception("Ambiguous Sprite subasset");
            var sprite=sprites[0];
            if(sprite.rect.width!=fix.width||sprite.rect.height!=fix.height||sprite.rect.x!=0||sprite.rect.y!=0||sprite.border!=Vector4.zero||sprite.pivot!=new Vector2(fix.width*0.5f,fix.height*0.5f)||sprite.pixelsPerUnit!=100f)throw new Exception("Sprite geometry differs from untrimmed source: "+fix.sprite);
            work.Add(Tuple.Create(fix,component,sprite,root));
        }
        Directory.CreateDirectory(output);var changes=new List<Change>();
        foreach(var group in work.GroupBy(x=>x.Item1.prefab)){
            var path=group.Key;var backup=Path.Combine(output,"before",path);Directory.CreateDirectory(Path.GetDirectoryName(backup));File.Copy(path,backup);File.Copy(path+".meta",backup+".meta");
        }
        // Saving a nested prefab can reimport its parents. Reacquire each group's
        // objects after the previous save, instead of mutating cached parents.
        foreach(var group in work.GroupBy(x=>x.Item1.prefab)){
            var root=AssetDatabase.LoadAssetAtPath<GameObject>(group.Key);
            foreach(var row in group){
                var fix=row.Item1;
                var component=root.GetComponentsInChildren<Component>(true).Single(c=>{string guid;long id;return c!=null&&AssetDatabase.TryGetGUIDAndLocalFileIdentifier(c,out guid,out id)&&id==fix.componentId;});
                using(var so=new SerializedObject(component)){
                    var property=so.FindProperty(fix.property);
                    if(!Missing(property))throw new Exception("Reference changed during repair; backup retained");
                    property.objectReferenceValue=AssetDatabase.LoadAllAssetsAtPath(fix.sprite).OfType<Sprite>().Single();
                    so.ApplyModifiedPropertiesWithoutUndo();
                }
                changes.Add(new Change{prefab=fix.prefab,property=fix.property,componentId=fix.componentId,sprite=fix.sprite});
            }
            bool ok;PrefabUtility.SavePrefabAsset(root,out ok);if(!ok)throw new Exception("Prefab save failed; backup retained");
        }
        File.WriteAllText(Path.Combine(output,"repair.json"),JsonUtility.ToJson(new Report{status="saved_requires_cold_readback",changes=changes.ToArray()},true));
    }
}
