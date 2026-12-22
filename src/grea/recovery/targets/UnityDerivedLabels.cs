using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Security.Cryptography;
using UnityEditor;
using UnityEngine;
using UnityEngine.UI;

namespace Grea.NativeEditor
{
    // A custom script can retain its serialized fields and own a native base renderer on the same object.
    public sealed class UnityDerivedLabels
    {
        public const string Manifest="Assets/Game/Editor/Conversion/derived-labels.json";
        public const string ReportPath="Analysis/Readback/derived-labels.json";

        [Serializable] sealed class Library { public string contract; public int instances; public View[] prefabs; }
        [Serializable] sealed class View { public string path,sourceId; public Row[] labels; }
        [Serializable] sealed class Row {
            public string sourceId,nodeId,path,font,value,outline,languageKey;
            public int[] indices,rgba;
            public int size,outlineWidth,horizontal,vertical;public bool enabled,wrap,autoWidth,reserveOutline,reserveWidth;
        }
        [Serializable] sealed class Targets {public TargetPath[] items;}
        [Serializable] sealed class TargetPath {public string sourceId,path,guid;}
        [Serializable] sealed class Receipt {public string manifest,mode;public int prefabs,instances,alreadyRendered,localized,readBack;}
        readonly Dictionary<string,View> views;
        readonly Dictionary<string,Font> fonts=new Dictionary<string,Font>();
        readonly Receipt receipt;
        readonly int expected;

        UnityDerivedLabels(string mode) {
            byte[] raw=File.ReadAllBytes(Manifest);
            var input=JsonUtility.FromJson<Library>(System.Text.Encoding.UTF8.GetString(raw));
            if(input.contract!="grea-derived-labels/1" || input.instances<1)throw new InvalidDataException(Manifest);
            views=input.prefabs.ToDictionary(v=>v.sourceId);
            expected=input.instances;
            using var hash=SHA256.Create();
            receipt=new Receipt{manifest=BitConverter.ToString(hash.ComputeHash(raw)).Replace("-","").ToLowerInvariant(),mode=mode};
        }
        public static UnityDerivedLabels Open() => File.Exists(Manifest)?new UnityDerivedLabels("native-import"):null;

        Font FontFor(Row row) {
            if(!fonts.TryGetValue(row.font,out var font)) {
                font=AssetDatabase.LoadAssetAtPath<Font>(row.font);
                if(!font) throw new InvalidDataException(row.sourceId+" missing original font "+row.font);
                fonts.Add(row.font,font);
            }
            return font;
        }
        bool Write(Transform target,Row row) {
            var font=FontFor(row);receipt.instances++;
            if(!string.IsNullOrEmpty(row.languageKey))receipt.localized++;
            if(Fits(target.GetComponent<Text>(),row,font)){receipt.alreadyRendered++;return false;}
            Bind(target,row,font);return true;
        }
        void Verify(Transform target,Row row) {
            if(!Fits(target.GetComponent<Text>(),row,FontFor(row)))throw new InvalidDataException(row.sourceId+" saved renderer differs");
            receipt.readBack++;
        }
        // Native prefab instantiation pairs components on the staged node with its saved template.
        // Allocate the derived base renderer before any template is instantiated.
        public void PrepareNodes(Dictionary<string,GameObject> nodes) {
            foreach(var view in views.Values)
                foreach(var row in view.labels)Bind(nodes[row.nodeId].transform,row,FontFor(row));
        }
        public void ApplyPrefab(string sourceId,Dictionary<string,GameObject> nodes) {
            if(!views.TryGetValue(sourceId,out var view))return;
            receipt.prefabs++;
            foreach(var row in view.labels)Write(nodes[row.nodeId].transform,row);
        }
        public void VerifyPrefab(string sourceId,Dictionary<string,RectTransform> nodes) {
            if(!views.TryGetValue(sourceId,out var view))return;
            foreach(var row in view.labels)Verify(nodes[row.nodeId],row);
        }
        public void Finish() {
            if(receipt.instances!=expected || receipt.readBack!=expected || receipt.prefabs!=views.Count)
                throw new InvalidDataException("Incomplete derived label readback: "+receipt.readBack+"/"+expected);
            Directory.CreateDirectory(Path.GetDirectoryName(ReportPath));
            File.WriteAllText(ReportPath,JsonUtility.ToJson(receipt,true));
        }

        // Existing development projects may retain a prefab under a different path.
        // Map only the original prefab identity to its already adopted Unity GUID.
        public static void ApplySaved() {
            var importer=new UnityDerivedLabels("existing-project");
            var mapPath=Environment.GetEnvironmentVariable("GREA_DERIVED_LABEL_TARGETS");
            var targets=string.IsNullOrEmpty(mapPath)?null:JsonUtility.FromJson<Targets>(File.ReadAllText(mapPath)).items.ToDictionary(t=>t.sourceId);
            foreach(var view in importer.views.Values) {
                string path=view.path;
                if(targets!=null) {
                    var target=targets[view.sourceId];
                    if(string.IsNullOrEmpty(target.guid) || AssetDatabase.AssetPathToGUID(target.path)!=target.guid)
                        throw new InvalidDataException("Adopted prefab differs: "+view.sourceId);
                    path=target.path;
                }
                var root=PrefabUtility.LoadPrefabContents(path);
                try{
                    var markers=Markers(root);bool dirty=false;
                    foreach(var row in view.labels)dirty|=importer.Write(Target(root.transform,markers,row),row);
                    if(dirty) {
                        PrefabUtility.SaveAsPrefabAsset(root,path,out var saved);
                        if(!saved)throw new IOException(path);
                    }
                } finally{PrefabUtility.UnloadPrefabContents(root);}
                var asset=AssetDatabase.LoadAssetAtPath<GameObject>(path);
                var savedMarkers=Markers(asset);
                foreach(var row in view.labels)importer.Verify(Target(asset.transform,savedMarkers,row),row);
                importer.receipt.prefabs++;
            }
            AssetDatabase.SaveAssets();importer.Finish();
        }
        static ILookup<string,Transform> Markers(GameObject root) {
            var result=new List<KeyValuePair<string,Transform>>();
            foreach(var m in root.GetComponentsInChildren<MonoBehaviour>(true)){
                if(!m) continue;
                var field=m.GetType().GetField("__greaRecoverySourceId",BindingFlags.Instance|BindingFlags.Public);
                if(field?.GetValue(m) is string id && !string.IsNullOrEmpty(id))
                    result.Add(new KeyValuePair<string,Transform>(id,m.transform));
            }
            return result.ToLookup(pair=>pair.Key,pair=>pair.Value);
        }
        static Transform Target(Transform root,ILookup<string,Transform> markers,Row row) {
            var direct=markers[row.sourceId].ToArray();
            if(direct.Length==1)return direct[0];
            // Nested Creator prefab instances may carry their original asset's component ID.
            var chain=root;
            foreach(int ordinal in row.indices) {
                if(ordinal<0||ordinal>=chain.childCount) throw new InvalidDataException(row.sourceId);
                chain=chain.GetChild(ordinal);
            }
            var path=AnimationUtility.CalculateTransformPath(chain,root);
            bool matched=direct.Contains(chain) || (row.sourceId.Contains("/instance/") &&
                markers.Any(group=>row.sourceId.EndsWith("/"+group.Key,StringComparison.Ordinal) && group.Contains(chain)));
            if(path!=row.path || !matched)
                throw new InvalidDataException(row.sourceId+" at "+path);
            return chain;
        }
        static Color32 Ink(Row r) => new Color32((byte)r.rgba[0],(byte)r.rgba[1],(byte)r.rgba[2],(byte)r.rgba[3]);
        static bool Fits(Text text,Row r,Font font) {
            if(!text || text.font!=font || text.text!=r.value || text.fontSize!=r.size ||
                !((Color32)text.color).Equals(Ink(r)) || text.enabled!=r.enabled || text.raycastTarget ||
                text.alignment!=(TextAnchor)(Mathf.Clamp(r.vertical,0,2)*3+Mathf.Clamp(r.horizontal,0,2)) ||
                text.horizontalOverflow!=(r.wrap?HorizontalWrapMode.Wrap:HorizontalWrapMode.Overflow) ||
                text.verticalOverflow!=VerticalWrapMode.Overflow) return false;
            var fit=text.GetComponent<ContentSizeFitter>();
            if(r.autoWidth && (!fit || !fit.enabled || fit.horizontalFit!=ContentSizeFitter.FitMode.PreferredSize)) return false;
            if(r.reserveWidth && (!fit || fit.horizontalFit!=ContentSizeFitter.FitMode.Unconstrained)) return false;
            var outline=text.GetComponent<Outline>();
            if(r.reserveOutline && !outline)return false;
            if(r.outlineWidth<=0) return !outline || !outline.enabled;
            return outline && outline.enabled && ColorUtility.TryParseHtmlString("#"+r.outline,out var color) &&
                ((Color32)outline.effectColor).Equals((Color32)color) && outline.effectDistance==new Vector2(r.outlineWidth,-r.outlineWidth);
        }
        static void Bind(Transform target,Row r,Font font) {
            var text=target.GetComponent<Text>() ?? target.gameObject.AddComponent<CreatorText>();
            text.font=font;text.text=r.value;text.fontSize=r.size;text.color=Ink(r);text.enabled=r.enabled;text.raycastTarget=false;
            text.alignment=(TextAnchor)(Mathf.Clamp(r.vertical,0,2)*3+Mathf.Clamp(r.horizontal,0,2));
            text.horizontalOverflow=r.wrap?HorizontalWrapMode.Wrap:HorizontalWrapMode.Overflow;text.verticalOverflow=VerticalWrapMode.Overflow;
            if(r.autoWidth || r.reserveWidth) {
                var fit=target.GetComponent<ContentSizeFitter>() ?? target.gameObject.AddComponent<ContentSizeFitter>();
                fit.horizontalFit=r.autoWidth?ContentSizeFitter.FitMode.PreferredSize:ContentSizeFitter.FitMode.Unconstrained;
                if(r.autoWidth)fit.enabled=true;
            }
            var outline=target.GetComponent<Outline>();
            if(r.reserveOutline && !outline)outline=target.gameObject.AddComponent<Outline>();
            if(r.outlineWidth<=0) {if(outline) outline.enabled=false;return;}
            if(!ColorUtility.TryParseHtmlString("#"+r.outline,out var color))throw new InvalidDataException(r.sourceId);
            if(!outline)outline=target.gameObject.AddComponent<Outline>();
            outline.enabled=true;outline.effectColor=color;outline.effectDistance=new Vector2(r.outlineWidth,-r.outlineWidth);
        }
    }
}
