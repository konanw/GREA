using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Globalization;
using Grea;
using UnityEditor;
using UnityEngine;
using UnityEngine.UI;
using Binding = Grea.RecoveredSourceNode.Binding;
using Object = UnityEngine.Object;

// Materialize on an exported candidate. Verify in a second Editor process to read saved GUIDs and file IDs.
public static class NativeAssetAdoption
{
    const string Plan = "Analysis/Mappings/authored-asset-slots.json";
    const string Index = CreatorAssetIndex.Root + CreatorAssetIndex.IndexFile;
    const string Output = "Analysis/Readback/";
    [Serializable] public class Slot { public string graph,component,target,assetId,status; public string[] field; }
    [Serializable] public class Mapping { public Slot[] slots; }
    [Serializable] public class Row {
        public string graph,prefab,component,field,source,sourcePath,consumer,assetPath,guid,status;
        public long fileId;
    }
    [Serializable] public class ClearResult {
        public string consumer,component,originalGuid,afterClear,afterReopen,afterActivation,defaultFontGuid;
        public long originalFileId,defaultFontFileId;
    }
    [Serializable] public class Receipt {
        public List<Row> slots = new List<Row>();
        public List<string> inspectorClearReadback = new List<string>();
        public List<ClearResult> inspectorClearResults = new List<ClearResult>();
        public int prefabs,adopted,unresolved,preservedEdits,playerTablePrefabs;
    }
    [Serializable] public class PrefabObject {
        public string key;
        public long fileId;
    }
    [Serializable] public class PrefabIdentity {
        public string path,guid;
        public List<PrefabObject> objects=new List<PrefabObject>();
    }
    [Serializable] public class PrefabReadback {
        public List<PrefabIdentity> prefabs=new List<PrefabIdentity>();
    }
    static Dictionary<string,CreatorLoadEntry> Graphs() =>
        JsonUtility.FromJson<CreatorAssetIndex.Document>(File.ReadAllText(Index)).entries
            .Where(e => !String.IsNullOrEmpty(e.graph)).ToDictionary(e => e.graph);
    static Dictionary<string,Binding> Bindings(params GameObject[] roots) =>
        roots.SelectMany(go => go.GetComponentsInChildren<RecoveredSourceNode>(true)).SelectMany(n => n.components)
            .GroupBy(b => b.id).ToDictionary(g => g.Key,g => g.Count()==1 ? g.First() : null);
    static bool IsScene(string path) => path!=null && path.EndsWith(".unity",StringComparison.Ordinal);
    // A native scene the full import saved; already open scenes are used as they are and left open.
    static UnityEngine.SceneManagement.Scene OpenScene(string path,out bool opened)
    {
        var scene=UnityEngine.SceneManagement.SceneManager.GetSceneByPath(path);
        opened=!scene.isLoaded;
        return opened ? UnityEditor.SceneManagement.EditorSceneManager.OpenScene(path,UnityEditor.SceneManagement.OpenSceneMode.Additive) : scene;
    }

    static string OwnedGuid(string ownership) => Hash128.Compute("native-field-adoption/v1/"+ownership).ToString();

    static PrefabIdentity ReadPrefabIdentity(GameObject prefab)
    {
        string path=AssetDatabase.GetAssetPath(prefab);
        var result=new PrefabIdentity {path=path,guid=AssetDatabase.AssetPathToGUID(path)};
        void Add(Object value,string key) {
            if (!value || !AssetDatabase.TryGetGUIDAndLocalFileIdentifier(value,out string guid,out long id) ||
                guid!=result.guid || id==0) throw new InvalidDataException("Missing native object identity: "+path+" "+key);
            result.objects.Add(new PrefabObject {key=key,fileId=id});
        }
        void Visit(Transform t,string hierarchy) {
            var node=t.GetComponent<RecoveredSourceNode>();
            string key=node && !String.IsNullOrEmpty(node.sourceId) ? "source/"+node.sourceId : hierarchy;
            Add(t.gameObject,key+"/gameObject");
            var counts=new Dictionary<Type,int>();
            foreach (var component in t.GetComponents<Component>()) {
                if (!component) throw new InvalidDataException("Missing script in "+path+" "+key);
                var type=component.GetType();
                counts.TryGetValue(type,out int occurrence); counts[type]=occurrence+1;
                Add(component,key+"/component/"+type.FullName+"/"+occurrence.ToString(CultureInfo.InvariantCulture));
            }
            for (int i=0;i<t.childCount;i++) Visit(t.GetChild(i),key+"/child/"+i.ToString(CultureInfo.InvariantCulture));
        }
        Visit(prefab.transform,"root");
        result.objects.Sort((a,b)=>StringComparer.Ordinal.Compare(a.key,b.key));
        return result;
    }

    static string Property(string key) => key.StartsWith("v_", StringComparison.Ordinal) ? key.Substring(2) : "";
    static string Consumer(Binding binding) => binding.nativeAssetField switch {
        Binding.AssetField.Sprite => "Image.sprite",
        Binding.AssetField.MaskFrame => "Mask.Image.sprite",
        Binding.AssetField.Font => binding.native is TMPro.TMP_Text ? "TMP_Text.font" : "Text.font",
        Binding.AssetField.AudioClip => "AudioSource.clip",
        Binding.AssetField.SkeletonData => "SkeletonGraphic.skeletonDataAsset",
        _ => null
    };
    static bool Identity(Row r,Object asset)
    {
        if (!asset) return false;
        string path = AssetDatabase.GetAssetPath(asset);
        if (String.IsNullOrEmpty(path)) return false;
        if (!AssetDatabase.TryGetGUIDAndLocalFileIdentifier(asset, out string guid, out long fileId) || fileId == 0) return false;
        r.guid=guid; r.fileId=fileId; r.assetPath=path; return true;
    }

    // A source texture may have several SpriteFrames with distinct nine-slice borders.
    static Sprite ExternalSprite(Slot slot,Sprite imported, Vector2 original)
    {
        if (!imported) imported=AssetDatabase.LoadAssetAtPath<Sprite>(slot.target);
        if (!imported) {
            var texture=AssetDatabase.LoadAssetAtPath<Texture2D>(slot.target);
            if (!texture) return null;
            var border=SourceEntry(slot)?.border;
            var size=border?.Length==4 ? new Vector4(border[0],border[1],border[2],border[3]) : Vector4.zero;
            imported=Sprite.Create(texture,new Rect(0,0,texture.width,texture.height),Vector2.one*.5f,100f,0,SpriteMeshType.FullRect,size);
            imported.name=texture.name;
            try {return ExternalSprite(slot,imported,original);}
            finally {Object.DestroyImmediate(imported);}
        }
        if (!imported.texture || AssetDatabase.GetAssetPath(imported.texture)!=slot.target) return null;
        if (AssetDatabase.GetAssetPath(imported)==slot.target) return imported;
        string textureGuid=AssetDatabase.AssetPathToGUID(slot.target);
        string shape=Hash128.Compute(JsonUtility.ToJson(new Frame {rect=imported.rect, pivot=imported.pivot, border=imported.border, pixelsPerUnit=imported.pixelsPerUnit,original=original})).ToString();
        string folder="Assets/Game/Content/Sprites/"+textureGuid;
        string path=folder+"/"+Path.GetFileNameWithoutExtension(slot.target)+"-"+shape+".asset";
        var existing=AssetDatabase.LoadAssetAtPath<Sprite>(path);
        if (existing) return existing;
        GreaRecoveryImporter.EnsureNativeDirectory(folder);
        var sprite=Object.Instantiate(imported);
        sprite.name=imported.name;
        GreaRecoveryImporter.PublishNativeAsset(path,OwnedGuid(textureGuid+"/"+shape),draft=>AssetDatabase.CreateAsset(sprite,draft));
        return AssetDatabase.LoadAssetAtPath<Sprite>(path);
    }
    [Serializable] class Frame {public Rect rect; public Vector2 pivot,original; public Vector4 border; public float pixelsPerUnit;}

    static Object Adopt(Slot slot,Binding b)
    {
        switch (slot.field[0]) {
            case "v_spriteFrame" when b.native is Image image && b.authored is CreatorAuthored.SpriteValues sprite:
                var dimensions=OriginalSize(slot);
                var external=ExternalSprite(slot,sprite.v_spriteFrame?.native as Sprite,dimensions);
                if (!external) return null;
                image.sprite=external; b.originalFrameSize=dimensions;
                sprite.has_spriteFrame=false; sprite.v_spriteFrame=null;
                b.nativeAssetField=Binding.AssetField.Sprite;
                return external;
            case "v_font" when b.native is Graphic graphic && b.authored is CreatorAuthored.LabelValues label:
                if (label.has_useSystemFont && label.v_useSystemFont) return null;
                Object font=AssetDatabase.LoadMainAssetAtPath(slot.target);
                if (font is Font dynamicFont && graphic is Text text) text.font=dynamicFont;
                else if (font is TMPro.TMP_FontAsset bitmap) {
                    var owner=graphic.GetComponentInParent<RecoveredSourceNode>(true);
                    if (!owner) return null;
                    label.has_font=true;
                    label.v_font=new CreatorAuthored.Reference {native=bitmap};
                    var face=CreatorComponentState.ApplyImported("cc.Label",owner.gameObject,graphic,label);
                    if (!(face is TMPro.TMP_Text tmp) || tmp.font!=bitmap)
                        throw new InvalidDataException("Could not assign bitmap font to "+slot.component);
                    b.native=face;
                } else return null;
                label.has_font=false;label.v_font=null;
                b.nativeAssetField=Binding.AssetField.Font;
                return font;
            case "v_spriteFrame" when b.native is Component mask && b.authored is CreatorAuthored.MaskValues maskValues:
                var imageMask=mask.GetComponent<Image>();
                if (!imageMask) return null;
                var maskSprite=ExternalSprite(slot,maskValues.v_spriteFrame?.native as Sprite,OriginalSize(slot));
                if (!maskSprite) return null;
                var shape=mask.GetComponent<CreatorMaskShape>();
                if (shape) {
                    var serialized=new SerializedObject(shape);
                    serialized.FindProperty("frame").objectReferenceValue=null;
                    serialized.FindProperty("usesImageFrame").boolValue=true;
                    serialized.ApplyModifiedPropertiesWithoutUndo();
                }
                imageMask.sprite=maskSprite;
                maskValues.has_spriteFrame=false;maskValues.v_spriteFrame=null;
                b.originalFrameSize=OriginalSize(slot);
                b.nativeAssetField=Binding.AssetField.MaskFrame;
                return maskSprite;
            case "v_clip" when b.native is AudioSource audio && b.authored is CreatorAuthored.AudioSourceValues values:
                var clip=AssetDatabase.LoadAssetAtPath<AudioClip>(slot.target);
                if (!clip) return null;
                audio.clip=clip;
                values.has_clip=false; values.v_clip=null;
                b.nativeAssetField=Binding.AssetField.AudioClip;
                return clip;
            case "v_skeletonData" when b.native is CreatorSpinePlayback spine && b.authored is CreatorAuthored.SkeletonValues skeleton:
                var data=AssetDatabase.LoadMainAssetAtPath(slot.target);
                if (!data || data is DefaultAsset || AssetDatabase.GetAssetPath(data)!=slot.target) return null;
                if (!spine.AdoptRendererAsset(data)) return null;
                skeleton.has_skeletonData=false; skeleton.v_skeletonData=null;
                b.nativeAssetField=Binding.AssetField.SkeletonData;
                return data;
            default: return null;
        }
    }
    static CreatorLoadEntry SourceEntry(Slot slot)
    {
        int split=slot.assetId.IndexOf(':');
        return CreatorAssetIndex.Serialized(slot.assetId.Substring(0,split),slot.assetId.Substring(split+1));
    }

    static Vector2 OriginalSize(Slot slot)
    {
        var entry=SourceEntry(slot);
        return entry?.original?.Length==2 ? new Vector2(entry.original[0],entry.original[1]) : Vector2.zero;
    }

    public static void Materialize() => GreaRecoveryImporter.BeginAssetPreparation(plan => {
        var fonts=plan.bitmapFonts ?? Array.Empty<GreaRecoveryImporter.BitmapSpec>();
        foreach (var font in fonts) GreaRecoveryImporter.EnsureNativeDirectory(Path.GetDirectoryName(font.fontPath).Replace('\\','/'));
        GreaRecoveryImporter.ImportBitmapFonts(fonts,new Dictionary<string,TMPro.TMP_FontAsset>(),0,fonts.Length);
        ApplyToPrefabs();
    });

    internal static void ApplyToPrefabs()
    {
        var entries=Graphs();
        var slots=JsonUtility.FromJson<Mapping>(File.ReadAllText(Plan)).slots;
        var receipt=new Receipt();
        foreach (var group in slots.GroupBy(s => s.graph)) {
            if (!entries.TryGetValue(group.Key,out var entry)) throw new InvalidDataException(group.Key);
            // Fixed assets are written only into the native prefab or scene the full import made. A source tree without
            // one (the graph is a conversion input outside Assets) is reported, never materialized from the graph.
            string path=entry.path!=null && (entry.path.EndsWith(".prefab",StringComparison.Ordinal) || IsScene(entry.path)) &&
                File.Exists(entry.path) ? entry.path : null;
            if (path==null) {
                foreach (var slot in group) {
                    receipt.slots.Add(new Row {graph=group.Key, prefab=entry.path, component=slot.component, source=slot.assetId,
                        sourcePath=slot.target, field=String.Join(".",slot.field), status="native_prefab_missing"});
                    receipt.unresolved++;
                }
                continue;
            }
            bool changed=false, scene=IsScene(path), opened=false;
            GameObject root=null;
            UnityEngine.SceneManagement.Scene native=default;
            Dictionary<string,Binding> bindings=null;
            try {
                foreach (var slot in group) {
                    var row=new Row {graph=group.Key, prefab=path, component=slot.component, source=slot.assetId, sourcePath=slot.target, field=String.Join(".",slot.field), status=slot.status};
                    receipt.slots.Add(row);
                    bool generatedFont=slot.field.Length==1 && slot.field[0]=="v_font" &&
                        slot.target?.EndsWith(".asset",StringComparison.Ordinal)==true && File.Exists(slot.target);
                    if ((slot.status!="import_planned" && !generatedFont) || slot.field.Length!=1) {receipt.unresolved++;continue;}
                    if (bindings==null) {
                        if (scene) {native=OpenScene(path,out opened);bindings=Bindings(native.GetRootGameObjects());}
                        else {root=PrefabUtility.LoadPrefabContents(path);bindings=Bindings(root);}
                    }
                    if (!bindings.TryGetValue(slot.component,out var b)) {row.status="missing_consumer";receipt.unresolved++;continue;}
                    if (b==null) {row.status="ambiguous_consumer";receipt.unresolved++;continue;}
                    if (b.ReadNativeAsset(Property(row.field),out var current)) {
                        row.consumer=Consumer(b);
                        row.status=Identity(row,current)?"adopted":"preserved_inspector_edit";
                        if (row.status=="adopted") receipt.adopted++; else receipt.preservedEdits++;
                        continue;
                    }
                    var asset=Adopt(slot,b);
                    if (!Identity(row,asset)) {row.status="unresolved_native_field";receipt.unresolved++;continue;}
                    row.consumer=Consumer(b);
                    row.status="adopted"; changed=true; receipt.adopted++;
                }
                if (changed && scene) {
                    UnityEditor.SceneManagement.EditorSceneManager.MarkSceneDirty(native);
                    if (!UnityEditor.SceneManagement.EditorSceneManager.SaveScene(native)) throw new IOException("Could not save "+path);
                } else if (changed && !PrefabUtility.SaveAsPrefabAsset(root,path)) throw new IOException("Could not save "+path);
                receipt.prefabs++;
            } finally {
                if (root) PrefabUtility.UnloadPrefabContents(root);
                if (opened) UnityEditor.SceneManagement.EditorSceneManager.CloseScene(native,true);
            }
        }
        Write("native-asset-materialization.json",receipt);
        Debug.Log($"Native fixed assets: {receipt.adopted} fields, {receipt.prefabs} prefabs, {receipt.unresolved} pending");
    }

    static bool RetainsSource(CreatorAuthored.Reference reference) => reference!=null &&
        (!String.IsNullOrEmpty(reference.assetId) || !String.IsNullOrEmpty(reference.objectId) || reference.native);

    static bool HasReplay(Binding b) => b.nativeAssetField switch {
        Binding.AssetField.Sprite => !(b.authored is CreatorAuthored.SpriteValues s) || s.has_spriteFrame ||
            RetainsSource(s.v_spriteFrame),
        Binding.AssetField.MaskFrame => !(b.authored is CreatorAuthored.MaskValues m) || m.has_spriteFrame || RetainsSource(m.v_spriteFrame),
        Binding.AssetField.Font => !(b.authored is CreatorAuthored.LabelValues l) || l.has_font || RetainsSource(l.v_font),
        Binding.AssetField.AudioClip => !(b.authored is CreatorAuthored.AudioSourceValues a) || a.has_clip || RetainsSource(a.v_clip),
        Binding.AssetField.SkeletonData => !(b.authored is CreatorAuthored.SkeletonValues sk) || sk.has_skeletonData ||
            RetainsSource(sk.v_skeletonData) || !((CreatorSpinePlayback)b.native).UsesRendererData,
        _ => true
    };

    public static void Verify()
    {
        var prior=JsonUtility.FromJson<Receipt>(File.ReadAllText(Output+"native-asset-materialization.json"));
        var entries=Graphs(); var verified=new Receipt();
        var sampled=new HashSet<string>();
        var prefabIdentities=new PrefabReadback();
        foreach (var group in prior.slots.Where(s=>s.status=="adopted").GroupBy(s=>s.graph)) {
            var entry=entries[group.Key];
            if (IsScene(entry.path)) {
                // A scene ships in the Player build itself; its fixed fields are read back from the saved scene.
                var native=OpenScene(entry.path,out bool opened);
                try {
                    var sceneBindings=Bindings(native.GetRootGameObjects());
                    foreach (var row in group) {
                        var actual=new Row();
                        if (row.prefab!=entry.path || !sceneBindings.TryGetValue(row.component,out var b) || b==null ||
                            !b.ReadNativeAsset(Property(row.field),out var asset) || HasReplay(b) || !Identity(actual,asset) ||
                            actual.guid!=row.guid || actual.fileId!=row.fileId || actual.assetPath!=row.assetPath || row.consumer!=Consumer(b))
                            throw new InvalidDataException("Serialized scene reference differs: "+row.graph+" "+row.component+" "+row.field);
                        verified.slots.Add(row); verified.adopted++;
                    }
                } finally {
                    if (opened) UnityEditor.SceneManagement.EditorSceneManager.CloseScene(native,true);
                }
                verified.prefabs++;
                continue;
            }
            var prefab=CreatorAssetIndex.Imported(entry) as GameObject;
            string path=AssetDatabase.GetAssetPath(prefab);
            if (path!=group.First().prefab || !path.EndsWith(".prefab")) throw new InvalidDataException("Runtime prefab route: "+group.Key);
            // The Player loads this prefab from the content package by the same asset path.
            if (!CreatorAssetBuild.IsCollected(path))
                throw new InvalidDataException("Prefab outside the Player content package: "+group.Key);
            verified.playerTablePrefabs++;
            prefabIdentities.prefabs.Add(ReadPrefabIdentity(prefab));
            var bindings=Bindings(prefab);
            foreach (var row in group) {
                var actual=new Row();
                if (!bindings.TryGetValue(row.component,out var b) || b==null || !b.ReadNativeAsset(Property(row.field),out var asset) ||
                    HasReplay(b) || !Identity(actual,asset) || actual.guid!=row.guid || actual.fileId!=row.fileId || actual.assetPath!=row.assetPath)
                    throw new InvalidDataException("Serialized reference differs: "+row.graph+" "+row.component+" "+row.field);
                if (row.consumer!=Consumer(b) || (asset is Sprite sprite && !sprite.texture))
                    throw new InvalidDataException("Native consumer or sprite texture missing: "+row.component);
                verified.slots.Add(row); verified.adopted++;
                if (sampled.Add(row.consumer)) VerifyClear(path,row,verified);
            }
            verified.prefabs++;
        }
        if (verified.adopted!=prior.adopted) throw new InvalidDataException("Readback count differs");
        verified.unresolved=prior.unresolved; verified.preservedEdits=prior.preservedEdits;
        Write("native-asset-readback.json",verified);
        File.WriteAllText(Output+"native-prefab-identities.json",JsonUtility.ToJson(prefabIdentities));
        Debug.Log($"Native fixed asset readback: {verified.adopted} fields, {verified.prefabs} prefabs");
    }

    static void VerifyClear(string path,Row row,Receipt result)
    {
        // Work only on a disposable copy; never change an editable project asset during verification.
        string copy=AssetDatabase.GenerateUniqueAssetPath("Assets/NativeAssetClearProbe.prefab");
        if (!AssetDatabase.CopyAsset(path,copy)) throw new IOException(copy);
        var observation=new ClearResult {consumer=row.consumer,component=row.component,
            originalGuid=row.guid, originalFileId=row.fileId};
        string Observe(Binding b)
        {
            if (HasReplay(b) || !b.ReadNativeAsset(Property(row.field),out var current))
                throw new InvalidDataException("Cleared field retains its source binding: "+row.component);
            if (!current) return "null";
            // TMP itself applies its project default when its public font property is cleared.
            if (b.native is TMPro.TMP_Text && current==TMPro.TMP_Settings.defaultFontAsset &&
                AssetDatabase.TryGetGUIDAndLocalFileIdentifier(current,out string guid,out long fileId) &&
                (guid!=row.guid || fileId!=row.fileId)) {
                observation.defaultFontGuid=guid;observation.defaultFontFileId=fileId;
                return "unity_default_font";
            }
            throw new InvalidDataException("Cleared field acquired an unexpected asset: "+row.consumer+" "+row.component);
        }
        try {
            var root=PrefabUtility.LoadPrefabContents(copy);
            try {
                var b=Bindings(root)[row.component];
                if (b.native is Image image) image.sprite=null;
                else if (b.native is AudioSource audio) audio.clip=null;
                else if (b.native is CreatorSpinePlayback spine) spine.SetData(null);
                else if (b.native is Text text) text.font=null;
                else if (b.native is TMPro.TMP_Text tmp) tmp.font=null;
                else ((Component)b.native).GetComponent<Image>().sprite=null;
                observation.afterClear=Observe(b);
                if (!PrefabUtility.SaveAsPrefabAsset(root,copy)) throw new IOException(copy);
            } finally {PrefabUtility.UnloadPrefabContents(root);}
            var reopened=PrefabUtility.LoadPrefabContents(copy);
            try {
                var b=Bindings(reopened)[row.component];
                observation.afterReopen=Observe(b);
                var instance=Object.Instantiate(reopened);
                try {
                    instance.SetActive(false);instance.SetActive(true);
                    var live=Bindings(instance)[row.component];
                    observation.afterActivation=Observe(live);
                } finally {Object.DestroyImmediate(instance);}
                result.inspectorClearReadback.Add(row.consumer+" "+row.component);
                result.inspectorClearResults.Add(observation);
            } finally {PrefabUtility.UnloadPrefabContents(reopened);}
        } finally {AssetDatabase.DeleteAsset(copy);}
    }
    static void Write(string name,Receipt receipt)
    {
        Directory.CreateDirectory(Output);
        File.WriteAllText(Output+name,JsonUtility.ToJson(receipt,true));
    }
}


public static partial class GreaRecoveryImporter
{
    static partial void MaterializeNativeAssetFields() => NativeAssetAdoption.ApplyToPrefabs();
}
