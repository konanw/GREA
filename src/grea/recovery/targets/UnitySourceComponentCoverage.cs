// Editor-only inventory of every planned source component, including gaps.
using System;
using System.Collections.Generic;
using System.Linq;
using UnityEditor;
using UnityEngine;

// A Prefab object is identified by its asset. An object of a saved source scene has no asset of its own: its identity
// is the scene's GUID and the object's local file ID, and only while that saved scene is the one being read.
public static class GreaSavedObject
{
    static UnityEngine.SceneManagement.Scene reading;
    public static void Reading(UnityEngine.SceneManagement.Scene scene)=>reading=scene;
    public static void Finished()=>reading=default(UnityEngine.SceneManagement.Scene);
    static bool InSourceScene(UnityEngine.Object value) {
        if(!reading.IsValid()||reading.isDirty||String.IsNullOrEmpty(reading.path))return false;
        var owner=value is Component component?component.gameObject:value as GameObject;
        return owner!=null&&owner.scene==reading;
    }
    public static bool IsSaved(UnityEngine.Object value)=>value!=null&&(EditorUtility.IsPersistent(value)||InSourceScene(value));
    public static bool TryGetIdentity(UnityEngine.Object value,out string guid,out long local) {
        guid=null;local=0;
        if(value==null)return false;
        if(!InSourceScene(value))return AssetDatabase.TryGetGUIDAndLocalFileIdentifier(value,out guid,out local);
        var id=GlobalObjectId.GetGlobalObjectIdSlow(value);
        // 2 is a scene object. One inside a nested Prefab instance has no file ID of its own.
        if(id.identifierType!=2||id.targetPrefabId!=0||id.targetObjectId==0)return false;
        guid=id.assetGUID.ToString();local=unchecked((long)id.targetObjectId);
        return guid==AssetDatabase.AssetPathToGUID(reading.path);
    }
}

public static partial class GreaRecoveryImporter
{
    // Actual component inventory on mapped saved nodes. Source IDs are joined
    // only after the independent logical component observations are available.
    [Serializable] public sealed class PhysicalComponentObservation {
        public string nativeType,componentUuid,guid,role,identityOrigin,auxiliaryKind,auxiliaryOwnerComponentUuid;
        public long localFileId;
        public bool persistent,enabledKnown,enabled;
        public string[] nativeBaseTypes,sourceComponentIds,identityPath;
    }
    static string PhysicalComponentUuid(UnityEngine.Object target,out string guid,out long local) {
        guid=null;local=0;
        return target!=null&&GreaSavedObject.TryGetIdentity(target,out guid,out local)&&
            !String.IsNullOrEmpty(guid)&&local!=0?guid+":"+local:null;
    }
    static UnityEngine.Object SavedPhysicalComponentIdentity(Component component,SourceComponentCoverage[] sources,
        out string[] observedPath) {
        var expected=new HashSet<string>((sources??Array.Empty<SourceComponentCoverage>()).Where(row=>row!=null&&
            !String.IsNullOrEmpty(row.componentUuid)).Select(row=>row.componentUuid),StringComparer.Ordinal);
        var path=new List<string>();var seen=new HashSet<UnityEngine.Object>();UnityEngine.Object fallback=component;
        UnityEngine.Object current=component;
        for(int depth=0;current!=null&&depth<32&&seen.Add(current);depth++) {
            var uuid=PhysicalComponentUuid(current,out string ignoredGuid,out long ignoredLocal);
            if(!String.IsNullOrEmpty(uuid)) {
                path.Add(uuid);
                if(GreaSavedObject.IsSaved(current)) {
                    if(!GreaSavedObject.IsSaved(fallback))fallback=current;
                    if(expected.Contains(uuid)){observedPath=path.ToArray();return current;}
                }
            }
            current=PrefabUtility.GetCorrespondingObjectFromSource(current);
        }
        observedPath=path.ToArray();return fallback;
    }
    static bool SwitchedOn(Component component,out bool known) {
        known=component&&(component is Behaviour||component is Renderer);
        if(!known)return true;
        return component is Behaviour behaviour?behaviour.enabled:!(component is Renderer renderer)||renderer.enabled;
    }
    static PhysicalComponentObservation[] ReadPhysicalNodeComponents(GameObject node,SourceComponentCoverage[] sources) {
        return PresentedComponents(node).Select(component=>{
            if(component==null)return new PhysicalComponentObservation{nativeType="<missing-script>",role="unmapped",
                nativeBaseTypes=Array.Empty<string>(),sourceComponentIds=Array.Empty<string>(),identityPath=Array.Empty<string>()};
            var target=SavedPhysicalComponentIdentity(component,sources,out var path);
            var uuid=PhysicalComponentUuid(target,out string guid,out long local);
            var chain=new List<string>();for(var type=component.GetType();type!=null;type=type.BaseType)chain.Add(type.FullName);
            bool switchedOn=SwitchedOn(component,out bool hasSwitch);
            var row=new PhysicalComponentObservation{nativeType=component.GetType().FullName,componentUuid=uuid,
                guid=guid,localFileId=local,persistent=GreaSavedObject.IsSaved(target)&&!String.IsNullOrEmpty(uuid),
                enabledKnown=hasSwitch,enabled=switchedOn,nativeBaseTypes=chain.ToArray(),
                sourceComponentIds=Array.Empty<string>(),role="unmapped",identityPath=path,
                identityOrigin=target==component?"direct-observation":"corresponding-prefab-source"};
            // This is an observed engine reference, not an exemption by class
            // name. The consumer still verifies the owner Mask/source contract.
            var graphic=component as UnityEngine.UI.Graphic;
            if(graphic!=null) {
                var masks=node.GetComponents<UnityEngine.UI.Mask>().Where(mask=>mask!=null&&mask.graphic==graphic).ToArray();
                if(masks.Length==1) {
                    var owner=SavedPhysicalComponentIdentity(masks[0],sources,out var ownerPath);
                    row.auxiliaryKind="mask-stencil-graphic";
                    row.auxiliaryOwnerComponentUuid=PhysicalComponentUuid(owner,out string ownerGuid,out long ownerLocal);
                } else {
                    var owner=SupportingGraphicOwner(node,graphic,out string kind);
                    if(owner!=null) {
                        row.auxiliaryKind=kind;
                        row.auxiliaryOwnerComponentUuid=PhysicalComponentUuid(SavedPhysicalComponentIdentity(owner,sources,out var ownerPath),out string ownerGuid,out long ownerLocal);
                    }
                }
            }
            return row;
        }).ToArray();
    }
    // The node's own components, then those of the child that carries a second Graphic of the same source node.
    static Component[] PresentedComponents(GameObject node)=>node.GetComponents<Component>().Concat(
        Enumerable.Range(0,node.transform.childCount).Select(node.transform.GetChild).Where(IsSourceRuntimePresentation)
            .SelectMany(child=>child.GetComponents<Component>())).ToArray();
    // A Graphic that shows no source picture of its own, with the component it serves. Both are read from the saved
    // objects; the verifier still requires that owner to be a verified source component of the same node.
    static Component SupportingGraphicOwner(GameObject node,UnityEngine.UI.Graphic graphic,out string kind) {
        kind=null;
        if(node.GetComponent<NativeInputBlocker>() is NativeInputBlocker blocker&&blocker&&blocker.Surface==graphic) {
            kind="input-blocker-surface";return blocker;
        }
        if(node.GetComponent<Grea.CreatorStencilMask>() is Grea.CreatorStencilMask stencil&&stencil&&stencil.IsStencilOnly(graphic)) {
            kind="stencil-only-graphic";return stencil;
        }
        // The compatibility code plays a skeleton through its own component and draws it with the Spine package's one.
        // Not every project contains that code, so it is known by its name.
        var playback=node.GetComponents<MonoBehaviour>().FirstOrDefault(script=>script&&script.GetType().FullName=="Grea.CreatorSpinePlayback");
        if(playback&&SerializedReference(playback,"skeletonRenderer",graphic)) {
            // Cached playback shows recorded frames only: until an animation is played the saved renderer is off.
            kind=!graphic.enabled&&SerializedNumber(playback,"cacheMode")!=0?"cached-spine-graphic":"spine-graphic";return playback;
        }
        if(graphic is TMPro.TMP_Text&&!graphic.enabled) {
            // The label moved to another text component because of its font; the first one stays switched off.
            var current=PresentedComponents(node).OfType<UnityEngine.UI.Text>().Where(text=>text.enabled).ToArray();
            if(current.Length==1){kind="replaced-label";return current[0];}
        }
        return null;
    }
    static void BindPhysicalNodeComponents(NodeResult[] nodes,SourceComponentCoverage[] components) {
        foreach(var node in nodes??Array.Empty<NodeResult>()) {
            foreach(var physical in node.physicalComponents??Array.Empty<PhysicalComponentObservation>()) {
                physical.sourceComponentIds=(components??Array.Empty<SourceComponentCoverage>()).Where(source=>source!=null&&
                    source.node==node.sourceId&&!String.IsNullOrEmpty(physical.componentUuid)&&source.componentUuid==physical.componentUuid)
                    .Select(source=>source.sourceId).Distinct(StringComparer.Ordinal).OrderBy(id=>id,StringComparer.Ordinal).ToArray();
                physical.role=physical.sourceComponentIds.Length>0?"source-components":
                    !String.IsNullOrEmpty(physical.auxiliaryKind)&&!String.IsNullOrEmpty(physical.auxiliaryOwnerComponentUuid)?"engine-auxiliary":"unmapped";
            }
        }
    }
    [Serializable] public sealed class SavedScrollStaticObservation {
        public int schemaVersion=1;
        public string contract="grea-recovery-unity-saved-scroll-static/1",phase="persistent-saved-prefab";
        public string sourceId,node,guid,contentNode,viewportNode,contentGuid,viewportGuid;
        public long localFileId,contentLocalFileId,viewportLocalFileId;
        public bool horizontal,vertical,contentPersistent,viewportPersistent;
    }
    static SavedScrollStaticObservation ReadSavedScrollStaticFields(Plan plan,ComponentSpec source,
        UnityEngine.UI.ScrollRect scroll,Dictionary<string,GameObject> nodes,bool savedSceneScope=false) {
        if(source.type!="cc.ScrollView"||scroll==null)return null;
        var scrollIdentity=savedSceneScope?SavedPhysicalComponentIdentity(scroll,null,out var scrollPath):scroll;
        PhysicalComponentUuid(scrollIdentity,out string guid,out long local);
        var content=scroll.content;var viewport=scroll.viewport;
        var contentIdentity=savedSceneScope?SavedPhysicalComponentIdentity(content,null,out var contentPath):content;
        var viewportIdentity=savedSceneScope?SavedPhysicalComponentIdentity(viewport,null,out var viewportPath):viewport;
        var contentUuid=PhysicalComponentUuid(contentIdentity,out string contentGuid,out long contentLocal);
        var viewportUuid=PhysicalComponentUuid(viewportIdentity,out string viewportGuid,out long viewportLocal);
        var contentIds=nodes.Where(pair=>pair.Value!=null&&pair.Value.transform==content).Select(pair=>pair.Key).ToArray();
        var viewportIds=nodes.Where(pair=>pair.Value!=null&&pair.Value.transform==viewport).Select(pair=>pair.Key).ToArray();
        return new SavedScrollStaticObservation{sourceId=source.sourceId,node=source.node,guid=guid,localFileId=local,
            phase=GreaSavedObject.IsSaved(scrollIdentity)?(savedSceneScope?"saved-scene-correspondence":"persistent-saved-prefab"):"unverified-transient-object",
            horizontal=scroll.horizontal,vertical=scroll.vertical,
            contentNode=contentIds.Length==1?contentIds[0]:null,viewportNode=viewportIds.Length==1?viewportIds[0]:null,
            contentGuid=contentGuid,contentLocalFileId=contentLocal,viewportGuid=viewportGuid,viewportLocalFileId=viewportLocal,
            contentPersistent=GreaSavedObject.IsSaved(contentIdentity)&&!String.IsNullOrEmpty(contentUuid),
            viewportPersistent=GreaSavedObject.IsSaved(viewportIdentity)&&!String.IsNullOrEmpty(viewportUuid)};
    }
    [Serializable] public sealed class SourceComponentCoverage {
        public string sourceId,node,type,nativeType,componentUuid,status,representation,guid,disabledReason,nativeSlotId,evidenceGap;
        public string observationScope,identityOrigin; public string[] identityPath;
        public long localFileId;
        public string[] nativeBaseTypes;
        public bool sourceIdentityVerified,persistent,sourceEnabled,nativeEnabled,sourceVisible,nativeStaticFieldsVerified;
        public SavedScrollStaticObservation staticScrollFields;
    }
    [Serializable] public sealed class SourceComponentPresentation {
        public string sourceId,reason;public bool sourceVisible,verified,rendered;
    }
    [Serializable] public sealed class SourcePresentationCoverage {
        public string status;public SourceComponentPresentation[] components;
    }
    static readonly HashSet<string> SourceVisualComponentTypes=new HashSet<string>{
        "cc.Sprite","cc.Label","cc.RichText","cc.LabelOutline","sp.Skeleton","cc.Graphics","cc.ParticleSystem","cc.MotionStreak","cc.TiledMap"};
    static readonly HashSet<string> SourceNonVisualComponentTypes=new HashSet<string>{
        "cc.Widget","cc.Layout","cc.Button","cc.Toggle","cc.ToggleContainer","cc.ScrollView","cc.Mask",
        "cc.LabelOutline","cc.LabelShadow","cc.SortRoot","cc.SortOrder","cc.Animation","cc.BlockInputEvents",
        "cc.ProgressBar","cc.EditBox","cc.Canvas"};
    static bool SourceOutlineOwnerLabelDisabled(Plan plan,ComponentSpec component) {
        if(component.type!="cc.LabelOutline")return false;
        var labels=plan.ComponentsOn(new[]{component.node}).Where(source=>source.type=="cc.Label").ToArray();
        return labels.Length==1&&!labels[0].enabled;
    }
    static bool SourceNodeVisible(Plan plan,ComponentSpec component) {
        var id=component.node;var seen=new HashSet<string>();
        if(!component.enabled)return false;
        if(SourceOutlineOwnerLabelDisabled(plan,component))return false;
        while(!String.IsNullOrEmpty(id)) {
            var node=plan.FindNode(id);
            if(!seen.Add(id)||node==null)throw new InvalidOperationException("SOURCE_VISIBILITY_NODE_INVALID: "+id);
            if(!node.active&&!node.sceneRoot||node.opacity<=0)return false;
            id=node.parent;
        }
        return true;
    }
    static bool HasToggleBinding(Plan plan,string id)=>plan.toggleBinding?.bindings!=null&&plan.toggleBinding.bindings.Any(b=>
        b!=null&&b.sourceId==id);
    // The compatibility code records on each node which native component stands for a source component. That saved
    // record is used where the static import has no enabled counterpart of its own.
    static bool ResolveSourceRuntimeTarget(ComponentSpec source,GameObject node,ref UnityEngine.Object target) {
        // A script keeps its own saved carrier.
        if(source.staticFieldBinding!=null&&!String.IsNullOrEmpty(source.staticFieldBinding.typeName))return false;
        if(target!=null&&source.convertible&&!(target is Behaviour own&&!own.enabled&&source.enabled))return false;
        UnityEngine.Object native=null;FindSourceRuntimeNative(node,source.sourceId,ref native);
        // Creator 3.8 keeps the outline in the label itself, so its node records no component of that type.
        if(native==null&&source.type=="cc.LabelOutline"&&SourceRuntimePresent())native=node.GetComponent<Grea.CreatorLabelOutline>();
        if(native==null)return false;
        target=native;return true;
    }
    // What a compatibility component lacks of the source's visible content; null when nothing is missing.
    static string RuntimeEvidenceGap(ComponentSpec source,Component component) {
        if(component==null)return null;
        switch(source.type) {
            case "cc.Sprite":
                var image=component as UnityEngine.UI.Image;
                if(String.IsNullOrEmpty(source.spriteFrame))return null;
                return image!=null&&image.sprite!=null?null:"sprite-missing";
            case "cc.Label":
                var shown=component is TMPro.TMP_Text tmp?tmp.text:(component as UnityEngine.UI.Text)?.text;
                return shown==(source.text??"")||String.IsNullOrEmpty(shown)&&String.IsNullOrEmpty(source.text)?null:"text-differs";
            case "sp.Skeleton":
                return SourceFieldAbsent(source,"skeletonData")||SerializedReference(component,"skeletonData")||
                    SerializedReference(component,"skeletonRenderer")?null:"spine-data-missing";
            default:return null;
        }
    }
    static bool SerializedReference(Component component,string name,UnityEngine.Object expected=null) {
        using(var saved=new SerializedObject(component)) {
            var value=saved.FindProperty(name);
            return value!=null&&value.propertyType==SerializedPropertyType.ObjectReference&&value.objectReferenceValue!=null&&
                (expected==null||value.objectReferenceValue==expected);
        }
    }
    static int SerializedNumber(Component component,string name) {
        using(var saved=new SerializedObject(component)) {
            var value=saved.FindProperty(name);
            return value!=null&&value.propertyType==SerializedPropertyType.Integer?value.intValue:0;
        }
    }
    static bool SourceFieldAbsent(ComponentSpec source,string field)=>String.IsNullOrEmpty(source.nativeSourceFields)||
        !source.nativeSourceFields.Contains("\"has_"+field+"\":true");
    static partial void ResolveSavedSceneSpineCoverage(Plan plan, ComponentSpec source, GameObject node,
        ref UnityEngine.Object target, ref bool rendererObserved, ref bool fieldsVerified);
    static SourceComponentCoverage[] ReadSourceComponentCoverage(Plan plan,Dictionary<string,GameObject> nodes,ISet<string> referenceFailures,bool savedSceneScope=false) {
        var completedLayoutSources=new HashSet<string>(ReadStaticLayoutCompletion(plan,nodes)
            .SelectMany(node=>(node.layouts??Array.Empty<StaticLayoutComponentReadback>()).Select(slot=>slot.sourceComponentId)
                .Concat((node.widgets??Array.Empty<StaticWidgetComponentReadback>()).Select(slot=>slot.sourceComponentId))),StringComparer.Ordinal);
        return plan.ComponentsOn(nodes.Keys).Select(source=>{
            var target=StaticReference(plan,nodes,source.sourceId);
            bool spineRendererObserved=false,spineFieldsVerified=false;
            bool runtimeBound=ResolveSourceRuntimeTarget(source,nodes[source.node],ref target);
            bool substitute=!runtimeBound&&target!=null&&HasSubstitute(source);
            string evidenceGap=runtimeBound?RuntimeEvidenceGap(source,target as Component):substitute?SubstituteGap(plan,source,target as Component):null;
            if(savedSceneScope)ResolveSavedSceneSpineCoverage(plan,source,nodes[source.node],ref target,ref spineRendererObserved,ref spineFieldsVerified);
            var component=target as Component;
            string[] identityPath=Array.Empty<string>();
            var identity=savedSceneScope&&component!=null?SavedPhysicalComponentIdentity(component,null,out identityPath):target;
            string guid=null;long local=0;bool persistent=GreaSavedObject.IsSaved(identity)&&GreaSavedObject.TryGetIdentity(identity,out guid,out local)&&!String.IsNullOrEmpty(guid)&&local!=0;
            if(!savedSceneScope&&persistent)identityPath=new[]{guid+":"+local};
            bool enabled=SwitchedOn(component,out _);
            bool completedLayout=completedLayoutSources.Contains(source.sourceId)&&target is NativeStaticLayoutCompletion;
            if(completedLayout)enabled=enabled&&source.enabled;
            var chain=new List<string>();for(var current=target==null?null:target.GetType();current!=null;current=current.BaseType)chain.Add(current.FullName);
            bool retained=!runtimeBound&&!substitute&&((source.type=="cc.Graphics"||source.type=="cc.EditBox")&&plan.staticControlBindings!=null&&
                plan.staticControlBindings.Any(binding=>binding.sourceId==source.sourceId)||source.staticFieldBinding!=null&&!String.IsNullOrEmpty(source.staticFieldBinding.typeName)||
                source.type=="cc.ProgressBar"&&HasStaticProgressBinding(source)&&!source.convertible||
                source.type=="cc.Animation"&&(plan.staticAnimationBindingsEnabled||plan.staticCompletionEnabled)||
                source.type=="sp.Skeleton"&&!spineRendererObserved&&!String.IsNullOrEmpty(plan.staticSpineContinuationJson));
            string status=target==null?(source.convertible?"missing":"unsupported"):retained?"retained":!enabled?"disabled":"native";
            bool emptySprite=source.type=="cc.Sprite"&&String.IsNullOrEmpty(source.spriteFrame)&&target is UnityEngine.UI.Image image&&image.sprite==null;
            string disabledReason=enabled?null:!source.enabled?"source-disabled":SourceOutlineOwnerLabelDisabled(plan,source)?"owning-label-disabled":emptySprite?"source-empty-sprite":source.type=="cc.Button"&&source.staticButtonBinding!=null&&source.staticButtonBinding.renderReady?"static-button-business-safety":
                (source.type=="cc.Toggle"||source.type=="cc.ToggleContainer")&&HasToggleBinding(plan,source.sourceId)?"static-toggle-business-safety":"unproven-native-disabled";
            return new SourceComponentCoverage{sourceId=source.sourceId,node=source.node,type=source.type,nativeType=target==null?null:target.GetType().FullName,
                nativeSlotId=completedLayout?source.sourceId:null,
                componentUuid=persistent?guid+":"+local:null,nativeBaseTypes=chain.ToArray(),guid=guid,localFileId=local,persistent=persistent,sourceIdentityVerified=persistent,
                observationScope=savedSceneScope?"saved-scene-correspondence":EditorUtility.IsPersistent(nodes[source.node])?"saved-source-prefab":"saved-source-scene",identityPath=identityPath,
                identityOrigin=identity==target?"direct-observation":"corresponding-prefab-source",
                staticScrollFields=ReadSavedScrollStaticFields(plan,source,target as UnityEngine.UI.ScrollRect,nodes,savedSceneScope),
                sourceEnabled=source.enabled,nativeEnabled=target!=null&&enabled,sourceVisible=SourceVisualComponentTypes.Contains(source.type)&&SourceNodeVisible(plan,source)&&!emptySprite,status=status,
                disabledReason=disabledReason,nativeStaticFieldsVerified=persistent&&(runtimeBound||substitute?evidenceGap==null:
                    (source.convertible||completedLayout||spineFieldsVerified)&&referenceFailures!=null&&!referenceFailures.Contains(source.sourceId)),
                evidenceGap=evidenceGap,
                representation=runtimeBound?"source-runtime-component":substitute?"substitute-component":retained?"disabled-source-data-carrier":target==null?"no-verified-native-counterpart":completedLayout?"native-component-slot":"native-component"};
        }).ToArray();
    }
    static SourcePresentationCoverage ReadSourcePresentationCoverage(Plan plan,SourceComponentCoverage[] rows) {
        var components=rows.Select(row=>{
            bool visual=SourceVisualComponentTypes.Contains(row.type),known=visual||SourceNonVisualComponentTypes.Contains(row.type);
            bool visible=visual&&row.sourceVisible;
            // A retained visual source is never reported as rendered. Unknown
            // custom behavior remains unproven rather than inferred nonvisual.
            bool rendered=visual&&row.status=="native"&&row.nativeEnabled&&row.persistent;
            bool verified=known&&row.sourceIdentityVerified&&row.status!="unsupported"&&row.status!="missing"&&(!visible||rendered);
            return new SourceComponentPresentation{sourceId=row.sourceId,sourceVisible=visible,rendered=rendered,verified=verified,
                reason=!known?"source-static-role-unproven":visible&&!rendered?"visible-source-not-rendered":"native-presence-only;field-and-visual-checks-separate"};
        }).ToArray();
        return new SourcePresentationCoverage{status=components.All(x=>x.verified)?"pass":"partial",components=components};
    }
}
