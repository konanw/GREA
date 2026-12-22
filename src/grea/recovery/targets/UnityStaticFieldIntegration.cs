using System;
using System.Collections.Generic;
using System.Linq;
using UnityEditor;
using UnityEngine;

public static partial class GreaRecoveryImporter
{
    static bool HasStaticMaskBinding(Plan plan,string sourceId) {
        ValidateStaticMaskContract(plan);
        return HasStaticMasks(plan)&&plan.staticMasks.masks.Any(row=>row!=null&&row.sourceId==sourceId);
    }
    [Serializable] public class StaticReferenceIdentity { public string field,fieldPath,sourceId,guid,recordField; public int recordIndex; public long localFileId; public bool persistent; }
    [Serializable] public class StaticFieldResult { public UnityStaticFields.Readback binding; public string assetGuid; public long localFileId; public StaticReferenceIdentity[] references; }
    static MonoBehaviour StaticComponent(Plan plan, ComponentSpec c, GameObject node) {
        var candidates=node.GetComponents<MonoBehaviour>().Where(x=>x!=null&&x.GetType().FullName==c.staticFieldBinding.typeName).ToArray();
        if(c.staticFieldBinding.nativeOwner) {
            // A native owner carries no hidden identity: it is added in plan order among same-type components on its node.
            var siblings=plan.components.Where(x=>x!=null&&x.node==c.node&&x.staticFieldBinding!=null&&
                                               x.staticFieldBinding.typeName==c.staticFieldBinding.typeName).ToList();
            int index=siblings.IndexOf(c);
            return index>=0&&index<candidates.Length&&siblings.Count==candidates.Length?candidates[index]:null;
        }
        Func<MonoBehaviour,string> identity=x=>(string)x.GetType().GetField("__greaRecoverySourceId").GetValue(x);
        var exact=candidates.SingleOrDefault(x=>identity(x)==c.sourceId);
        if(exact!=null||string.IsNullOrEmpty(c.staticFieldBinding.sourceTemplateId))return exact;
        return candidates.SingleOrDefault(x=>identity(x)==c.staticFieldBinding.sourceTemplateId);
    }
    static void CreateStaticFields(Plan plan, Dictionary<string,GameObject> nodes) {
        foreach(var c in plan.components.Where(x=>x.staticFieldBinding!=null&&!string.IsNullOrEmpty(x.staticFieldBinding.typeName)&&nodes.ContainsKey(x.node)))
            if(StaticComponent(plan,c,nodes[c.node])==null)UnityStaticFields.Create(c.staticFieldBinding,nodes[c.node]);
    }
    static UnityEngine.Object StaticReference(Plan plan, Dictionary<string,GameObject> nodes,string id) {
        if(plan.authoredReferences!=null && plan.authoredReferences.TryGetValue(id,out var authored))return authored;
        if(nodes.TryGetValue(id,out var node))return node;
        var c=plan.FindComponent(id);
        if(c!=null&&nodes.TryGetValue(c.node,out node)) {
            if(c.staticFieldBinding!=null&&!string.IsNullOrEmpty(c.staticFieldBinding.typeName))return StaticComponent(plan,c,node);
            // A planned native control is the component's counterpart; a
            // source-runtime carrier beside it is not.
            if(c.convertible&&c.nativeControl!=null&&!string.IsNullOrEmpty(c.nativeControl.kind)&&c.nativeControl.kind!="richText")return GreaNativeControls.Find(c.nativeControl,node);
            // Without a carrier of its own the component is the one the compatibility code recorded, found further down.
            Component carrier=null;
            if(c.type=="cc.Graphics"&&plan.staticControlBindings!=null)carrier=node.GetComponent<NativeStaticGraphics>();
            if(c.type=="cc.EditBox"&&plan.staticControlBindings!=null)carrier=node.GetComponent<NativeStaticEditBox>();
            if(c.type=="cc.Animation"&&(plan.staticCompletionEnabled||plan.staticAnimationBindingsEnabled))carrier=node.GetComponent<NativeStaticAnimationBinding>();
            if(carrier!=null)return carrier;
            if(c.type=="cc.ProgressBar"&&!c.convertible&&HasStaticProgressBinding(c)&&c.staticProgressBinding.policy=="native-static-progress-v1")return ResolveStaticProgress(plan,nodes,id);
            if(c.type=="cc.Layout"||c.type=="cc.Widget")
            {
                var completed=ResolveStaticLayoutSource(plan,nodes,id);
                if(completed!=null)return completed;
            }
            if(!c.convertible) {
                // Optional native Spine components are created by their pinned
                // stage even when the generic component adapter is unavailable.
                UnityEngine.Object optional=null;ResolveStaticSpineReference(id,nodes,ref optional);
                if(optional==null)optional=SubstituteComponent(c,node);
                // Last, the component the compatibility code recorded for this source component.
                if(optional==null)FindSourceRuntimeNative(node,id,ref optional);
                return optional;
            }
            if(c.behaviorBinding!=null&&!string.IsNullOrEmpty(c.behaviorBinding.typeName))return node.GetComponents<MonoBehaviour>().SingleOrDefault(x=>x!=null&&x.GetType().FullName==c.behaviorBinding.typeName);
            switch(c.type) {
                case "cc.Sprite":return node.GetComponent<UnityEngine.UI.Image>();
                case "cc.Label":case "cc.RichText":case "cc.LabelOutline":return node.GetComponent<TMPro.TextMeshProUGUI>();
                case "cc.Button":return node.GetComponent<UnityEngine.UI.Button>();
                case "cc.Toggle":return node.GetComponent<UnityEngine.UI.Toggle>();
                case "cc.ToggleContainer":return node.GetComponent<UnityEngine.UI.ToggleGroup>();
                case "cc.Widget":return node.GetComponent<NativeRectConstraints>();
                case "cc.Layout":return node.GetComponent<UnityEngine.UI.LayoutGroup>();
                case "cc.ScrollView":return node.GetComponent<UnityEngine.UI.ScrollRect>();
                case "cc.Mask":
                    if(HasStaticMaskBinding(plan,c.sourceId)) {
                        var marker=node.GetComponent<Grea.StaticMaskSort.NativeStaticMaskIdentity>();
                        return marker!=null&&marker.sourceId==c.sourceId&&marker.nativeId==c.nativeId
                            ?node.GetComponent<UnityEngine.UI.Mask>():null;
                    }
                    return node.GetComponent<UnityEngine.UI.RectMask2D>();
                case "cc.ProgressBar":return node.GetComponent<UnityEngine.UI.Slider>();
                case "cc.BlockInputEvents":return node.GetComponent<NativeInputBlocker>();
            }
            UnityEngine.Object spineComponent=null;ResolveStaticSpineReference(id,nodes,ref spineComponent);if(spineComponent==null)ResolveOptionalSpriteOutline(plan,id,nodes,ref spineComponent);return spineComponent;
        }
        UnityEngine.Object spineAsset=null;ResolveStaticSpineReference(id,nodes,ref spineAsset);if(spineAsset==null)ResolveOptionalSpriteOutline(plan,id,nodes,ref spineAsset);if(spineAsset==null)ResolveOptionalStaticTimeMaterial(plan,id,ref spineAsset);if(spineAsset!=null)return spineAsset;
        var retained=plan.staticRetainedAssets;
        if(UnityStaticFields.HasStaticRetainedAsset(retained==null?null:retained.schema,
            retained==null?null:retained.assets,entry=>entry.sourceId,id))return ResolveStaticRetainedAsset(plan,id);
        var animation=(plan.staticAnimationAssetReferences??Array.Empty<StaticAnimationAssetRef>()).SingleOrDefault(x=>x.sourceId==id);
        if(animation!=null)return AssetDatabase.LoadAssetAtPath<AnimationClip>(animation.path);
        // A clip is planned once per component that plays it, as "<asset>@<component>"; any of them is this asset.
        var clip=(plan.animations??Array.Empty<MotionSpec>()).FirstOrDefault(x=>x.convertible&&(x.id==id||x.id.StartsWith(id+"@",StringComparison.Ordinal)));
        if(clip!=null)return AssetDatabase.LoadAssetAtPath<AnimationClip>(clip.path);
        var bitmap=(plan.bitmapFonts??Array.Empty<BitmapSpec>()).FirstOrDefault(x=>x.id==id);
        if(bitmap!=null)return AssetDatabase.LoadAssetAtPath<TMPro.TMP_FontAsset>(bitmap.fontPath);
        var texture=(plan.textures??Array.Empty<TextureSpec>()).FirstOrDefault(x=>x.id==id);
        if(texture!=null)return AssetDatabase.LoadAssetAtPath<Sprite>(texture.path);
        if(plan.materialBinding!=null&&plan.materialBinding.materialSourceId==id)
            return AssetDatabase.LoadAssetAtPath<Material>(plan.materialBinding.materialPath);
        var asset=(plan.assets??Array.Empty<AssetSpec>()).FirstOrDefault(x=>x.id==id);
        if(asset!=null)return AssetDatabase.LoadMainAssetAtPath(asset.path);
        var prefab=(plan.sourcePrefabs??Array.Empty<SourcePrefabSpec>()).FirstOrDefault(x=>x.sourceId==id);
        return prefab!=null?AssetDatabase.LoadAssetAtPath<GameObject>(prefab.path):SkeletonData(id);
    }
    [Serializable] class SkeletonDescriptor { public string sourceId, path; }
    [Serializable] class SkeletonDescriptors { public SkeletonDescriptor[] descriptors; }
    static Dictionary<string,string> skeletonPaths;
    // The Spine stage lists the data asset it made for each source skeleton.
    static UnityEngine.Object SkeletonData(string id) {
        if(skeletonPaths==null) {
            const string index="Assets/Game/Editor/Conversion/spine-descriptors.json";
            skeletonPaths=(System.IO.File.Exists(index)?JsonUtility.FromJson<SkeletonDescriptors>(System.IO.File.ReadAllText(index)).descriptors:null)
                ?.GroupBy(x=>x.sourceId).ToDictionary(x=>x.Key,x=>x.First().path)??new Dictionary<string,string>();
        }
        return id!=null&&skeletonPaths.TryGetValue(id,out var path)?AssetDatabase.LoadMainAssetAtPath(path):null;
    }
    static void AssignStaticFields(Plan plan, Dictionary<string,GameObject> nodes, ComponentSpec[] owners=null) {
        foreach(var c in (owners??plan.components).Where(x=>x.staticFieldBinding!=null&&!string.IsNullOrEmpty(x.staticFieldBinding.typeName)&&nodes.ContainsKey(x.node))) {
            var component=StaticComponent(plan,c,nodes[c.node]);
            if(component!=null)UnityStaticFields.Assign(c.staticFieldBinding,component,id=>StaticReference(plan,nodes,id));
        }
    }
    static bool HasStaticToggles(Plan plan) {
        // Keep legacy plans with source Toggles strict, while ignoring the
        // phantom empty Spec that JsonUtility creates for a JSON null. Native
        // Toggles (native-control mode) are read back as native controls instead.
        return plan.toggleBindingPresent || (plan.components != null &&
            plan.components.Any(c=>(c.type=="cc.Toggle"||c.type=="cc.ToggleContainer")&&
                (c.nativeControl==null||string.IsNullOrEmpty(c.nativeControl.kind))));
    }
    static UnityStaticToggle.Readback ReadStaticToggles(Plan plan,Dictionary<string,GameObject> nodes) {
        if(!HasStaticToggles(plan))return null;
        if(plan.toggleBinding==null||plan.toggleBinding.bindings==null)
            throw new InvalidOperationException("STATIC_TOGGLE_BINDING_FAILED: missing_toggle_spec");
        var spec=new UnityStaticToggle.Spec{bindings=plan.toggleBinding.bindings.Where(x=>nodes.ContainsKey(x.nodeSourceId)).ToArray()};
        var result=UnityStaticToggle.Read(spec,id=>nodes.TryGetValue(id,out var n)?n:null,id=>StaticReference(plan,nodes,id));
        if(result.fields.Any(x=>!x.verified&&!x.nativeBindingBlocked))throw new InvalidOperationException("STATIC_TOGGLE_SAVED_READBACK_FAILED: "+JsonUtility.ToJson(result));
        return result;
    }
    static StaticFieldResult[] ReadStaticFields(Plan plan, Dictionary<string,GameObject> nodes) {
        return plan.ComponentsOn(nodes.Keys).Where(x=>x.staticFieldBinding!=null&&!string.IsNullOrEmpty(x.staticFieldBinding.typeName)).Select(c=> {
            var component=StaticComponent(plan,c,nodes[c.node]);
            var read=UnityStaticFields.Read(c.staticFieldBinding,component,id=>StaticReference(plan,nodes,id));
            string guid=null;long localId=0;
            if(component!=null)GreaSavedObject.TryGetIdentity(component,out guid,out localId);
            var references=new List<StaticReferenceIdentity>();
            if(component!=null)foreach(var f in c.staticFieldBinding.fields??Array.Empty<UnityStaticFields.FieldSpec>()) {
                var field=component.GetType().GetField(f.fieldName);
                if(field==null)continue;
                if(f.storageType=="UnityEngine.Object"&&!f.nullExpected) {
                    AddStaticReference(references,f.sourceFieldName,f.sourceFieldName,f.refValue,field.GetValue(component) as UnityEngine.Object,-1,null);
                } else if(f.storageType=="UnityEngine.Object[]") {
                    var values=field.GetValue(component) as UnityEngine.Object[];var ids=f.refValues??Array.Empty<string>();
                    for(int i=0;i<ids.Length;i++)AddStaticReference(references,f.sourceFieldName,f.sourceFieldName+"["+i+"]",ids[i],values!=null&&i<values.Length?values[i]:null,-1,null);
                } else if(f.elementKind=="record"&&f.recordTypeName!=null) {
                    var values=field.GetValue(component) as Array;var rows=f.recordValues??Array.Empty<UnityStaticFields.RecordValueSpec>();
                    for(int i=0;i<rows.Length;i++) {
                        var instance=values!=null&&i<values.Length?values.GetValue(i):null;
                        foreach(var leaf in rows[i].fields??Array.Empty<UnityStaticFields.RecordFieldValueSpec>()) {
                            if(leaf.storageType!="UnityEngine.Object"||leaf.nullExpected)continue;
                            var leafInfo=instance==null?null:instance.GetType().GetField(leaf.fieldName);
                            AddStaticReference(references,f.sourceFieldName,f.sourceFieldName+"["+i+"]."+leaf.sourceFieldName,leaf.refValue,
                                leafInfo==null?null:leafInfo.GetValue(instance) as UnityEngine.Object,i,leaf.sourceFieldName);
                        }
                    }
                }
            }
            return new StaticFieldResult{binding=read,assetGuid=guid,localFileId=localId,references=references.ToArray()};
        }).ToArray();
    }
    static void AddStaticReference(List<StaticReferenceIdentity> references,string field,string fieldPath,string sourceId,
        UnityEngine.Object value,int recordIndex,string recordField) {
        string guid=null;long localId=0;
        bool persistent=GreaSavedObject.IsSaved(value)&&GreaSavedObject.TryGetIdentity(value,out guid,out localId);
        references.Add(new StaticReferenceIdentity{field=field,fieldPath=fieldPath,sourceId=sourceId,recordIndex=recordIndex,
            recordField=recordField,guid=guid,localFileId=localId,persistent=persistent});
    }
}
