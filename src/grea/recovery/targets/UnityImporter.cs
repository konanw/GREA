// Conversion-only native Editor adapter. No source graph is loaded by the Player.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Globalization;
using System.Text.RegularExpressions;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;

public static partial class GreaRecoveryImporter
{
    static partial void ImportNamedSpriteAtlases();
    [Serializable] public class Plan {
        [NonSerialized] Dictionary<string,ComponentSpec> componentsById;
        [NonSerialized] ILookup<string,ComponentSpec> componentsByNode;
        public ComponentSpec[] ComponentsFor(SourcePrefabSpec prefab) {
            if(componentsByNode==null)componentsByNode=components.ToLookup(c=>c.node);
            return prefab.nodes.SelectMany(id=>componentsByNode[id]).ToArray();
        }
        [NonSerialized] Dictionary<string,NodeSpec> nodesById;
        public NodeSpec FindNode(string sourceId) {
            if(nodesById==null)nodesById=nodes.ToDictionary(n=>n.sourceId);
            return sourceId!=null&&nodesById.TryGetValue(sourceId,out var n)?n:null;
        }
        public IEnumerable<ComponentSpec> ComponentsOn(IEnumerable<string> nodeIds) {
            if(componentsByNode==null)componentsByNode=components.ToLookup(c=>c.node);
            return nodeIds.SelectMany(id=>componentsByNode[id]);
        }
        public ComponentSpec FindComponent(string sourceId) {
            if(componentsById==null)componentsById=components.ToDictionary(c=>c.sourceId);
            return sourceId!=null&&componentsById.TryGetValue(sourceId,out var c)?c:null;
        }
        public UnityStaticToggle.Spec toggleBinding;
        public bool toggleBindingPresent, staticMasksPresent, declaredMasks;
        public SourceSceneSpec launchScene; public SourceSceneSpec[] sourceScenes;
        public string wholeImportPlanSha256;
        public StaticLayoutCompletionContract layoutCompletion; public StaticMaskContract staticMasks; public Grea.StaticSortQueueProxy.ProxyQueueSpec[] staticSortQueue;
        public BitmapMissingGlyphContract bitmapMissingGlyphs;
        public string spriteOutlineBindingJson;
        public string staticTimeMaterialsJson,sourceManifestSha256,staticTextContinuationJson;
        public UnityPreviewState.Spec previewState; public UnityPreviewState.Spec[] previewStates;
        public GreaRecoveryUnityMaterialBindings.Spec materialBinding;
        public UnitySystemFonts.BindingSet systemFontBinding;
        public string staticFontReceiptPath,staticFontReceiptSha256;
        public int uiStateProbeVersion; public string[] uiProbeSources;
        public float[] designSize; public float pixelsPerUnit; public string uiGeometryReadback, sourceProfile;
        [NonSerialized] public Dictionary<string,UnityEngine.Object> authoredReferences;
        public TextureSpec[] textures; public AssetSpec[] assets; public BitmapSpec[] bitmapFonts; public int sourceDiagnosticCount;
        public UnityStaticRetainedAssets.Contract staticRetainedAssets; public string staticSpineContinuationJson,staticSpineRenderingJson; public StaticControlSpec[] staticControlBindings; public bool staticCompletionEnabled,staticAnimationBindingsEnabled; public StaticAnimationEvidenceSpec[] staticAnimationEvidence; public StaticAnimationComponentOrigin[] staticAnimationComponentOrigins; public StaticAnimationAssetRef[] staticAnimationAssetReferences;
        public NodeSpec[] nodes; public ComponentSpec[] components; public MotionSpec[] animations; public bool galleryOnly; public SourcePrefabSpec[] sourcePrefabs; public PrefabInstanceSpec[] prefabInstances; public TmpResourceSpec tmpResources;
    }
    [Serializable] public class StaticAnimationAssetRef {public string sourceId,animationId,path;}
    [Serializable] public class TmpResourceSpec { public string packageName,packageVersion,resource,importMode; }
    [Serializable] public class TmpResourceResult {
        public int schemaVersion=1;public string status,packageName,packageVersion,source,resource,archiveSha256;
        public string bitmapGuid,distanceGuid,mobileGuid,settingsGuid,completionProof;
    }
    static Shader tmpBitmapShader,tmpDistanceShader;
    static TmpResourceResult tmpResourceResult;
    [Serializable] public class SourcePrefabSpec { public string sourceId,root,path,guid; public string[] nodes; public int nodeCount; }
    [Serializable] public class SourceSceneSpec : SourcePrefabSpec { public string sourceUrl; public string[] canvasNodes; public bool launch; }
    [Serializable] public class SourceSceneResult {
        public string sourceId,root,path,guid,sha256,buildSettingsSha256;
        public string[] nodeIds,globalObjectIds,enabledBuildScenes;
        public bool savedReopened;
    }
    static partial void BindSourceRuntime(Plan plan, Dictionary<string,GameObject> nodes, Dictionary<string,NodeSpec> specs, string[] ids);
    static partial void BindAnimationPlayback(Plan plan, Dictionary<string,GameObject> nodes, Dictionary<string,NodeSpec> specs, string[] ids);
    static partial void SaveSourceScenes(Plan plan,Dictionary<string,GameObject> live,Func<Dictionary<string,RectTransform>,Dictionary<string,RectTransform>,string[]> referenceFailures,
        ref SourceSceneResult launch,List<SourcePrefabResult> saved);
    [Serializable] public class SourcePrefabResult {
        public string importPlanSha256,sourceManifestSha256,prefabSha256,prefabMetaSha256;
        public long prepareMilliseconds,layoutMilliseconds,saveMilliseconds,readbackMilliseconds;
        public SourceComponentCoverage[] components;
        public PrefabInstanceResult[] prefabInstances;
        public StaticSortPrefabReadback staticSortFields; public int generatedSortNodeCount; public StaticLayoutProbeResult staticLayoutProbe; public StaticLayoutNodeReadback[] staticLayoutFields; public Grea.StaticMaskSort.MaskReadback[] staticMaskFields;
        public NativeBitmapMissingGlyphs.Readback[] bitmapMissingGlyphFields;
        public GreaRecoveryNumericCode.Result[] numericCodeBindings;
        public GreaRecoveryBehaviorBindings.Result[] behaviorBindings; public StaticControlReadback[] staticControlFields; public StaticAnimationReadback[] staticAnimationFields; public StaticProgressResult[] staticProgressFields; public StaticFieldResult[] staticFieldBindings; public UnityStaticToggle.Readback toggleFields;
        public string sourceId,path,guid,geometryPhase,nativePrefabType,isolatedPreviewPath,isolatedPreviewSha256,isolatedPreviewError,isolatedPreviewScope; public int nodeCount,generatedTextSubmeshCount,generatedSpineSubmeshCount,generatedTextStrokeCount,missingScripts,layoutSettlePasses;
        public string framedPreviewPath,framedPreviewSha256;
        public bool savedReloaded,referencesVerified; public NodeResult[] nodes,nativeInitialNodes; public string[] referenceFailures;
    }
    [Serializable] public class MotionKey { public float time,value; public string interpolation; }
    [Serializable] public class MotionProbe { public float time,value; }
    [Serializable] public class MotionTrack { public string node,path,templatePath,nativeType,nativeProperty; public bool anchorOffset,sizeOffset; public MotionKey[] keys; public MotionProbe[] probes; }
    [Serializable] public class MotionSpec { public string id,name,root,path,wrap; public float duration,sample,speed; public bool convertible,assetOnly,speedKnown; public MotionTrack[] tracks; }
    [Serializable] public class MotionTrackResult { public string path,property,nativeType; public float offset; public float[] times,values,probeTimes,probeValues; public string[] interpolations; }
    [Serializable] public class MotionResult { public string id,path,guid,wrap; public float duration; public int eventCount,curveCount; public MotionTrackResult[] tracks; }
    [Serializable] public class TextureSpec {
        public string id, path, guid; public float[] border, size, originalSize, offset;
    }
    [Serializable] public class AssetSpec { public string id, kind, path, fontAssetPath; }
    [Serializable] public class NodeSpec {
        public string sourceId, name, parent,sourceGeometryProfile, sourceUITransformComponent, nodeUuid; public int zIndex, sourceGroupIndex; public long sourceLayer = 1L << 30; public float sourceSkewX, sourceSkewY; public bool sceneRoot, sourceIs3D, verifyUiColor, sourceUITransformEnabled = true; public string[] children, components, sourceComponentOrder;
        public float[] position, rotation, scale, size, anchor, color;
        public float opacity; public bool active;
    }
    [Serializable] public class NumericMethodsSpec { public string setter,getter; }
    [Serializable] public class ComponentSpec {
        public string[] materials; public string untrimmedGeometryPolicy, nativeSourceFields, spriteMaterialPath;
        public string[] clips; public string defaultClip,animationTemplateComponentId; public bool defaultClipKnown,playOnLoad;
        public StaticButtonColors staticButtonBinding; public StaticProgressSpec staticProgressBinding;
        public string nativeStaticTimeMaterialSourceId,nativeStaticTimeSourceComponentId;
        public GreaRecoveryBehaviorBindings.Spec behaviorBinding; public UnityStaticFields.Spec staticFieldBinding; public UnityStaticRichText.Spec staticRichText;
        public SubstituteSpec substitute; public GreaNativeControls.Spec nativeControl; public GreaNativeControls.Call[] persistentCalls;
        public string codeClassName,codeNamespace,codeScriptGuid,sourceScriptIdentity; public NumericMethodsSpec numericMethods;
        public string sourceId, type, node, spriteFrame, font, text, nativeType, nativeLayoutMode,staticPresentationPolicy;
        public string bitmapMissingGlyphPolicy,bitmapMissingGlyphDisplayText;
        public string barNode,barSprite; public float progress,totalLength;
        public float[] nativeCellSize;
        public int mode, sizeMode, fillType, horizontalAlign, verticalAlign, overflow; public float fontSize,lineHeight,fillRange;
        public bool enabled, convertible, trim, wrap, bold, italic, underline, sourceBold, bitmapLabel,staticBitmapOutline; public float spacing; public BitmapProbe bitmapProbe;
        public string target,content,nativeId,controllerPath,materialPath,normalClipPath,pressedClipPath; public int flags,maskType,layoutType,resize,horizontalDirection,verticalDirection,startAxis,constraint,constraintCount,transition;
        public bool inverted,horizontal,vertical,interactable; public float zoomScale,duration,width;
        public float[] margins,spacingXY,padding,effectiveCellSize,cellSize,outlineColor;
        public bool crossAxisScale; public float crossAxisAlignment; public bool[] absolute,centerAbsolute; public float[] center; public int alignMode; public bool affectedByScale,alignCross;
    }
    static partial void PrepareOptionalSpriteOutline(string json,Plan plan,Dictionary<string,GameObject> nodes,Dictionary<string,Sprite> frames);
    static partial void ResolveOptionalSpriteOutline(Plan plan,string id,Dictionary<string,GameObject> nodes,ref UnityEngine.Object value);
    static partial void ReadSavedOptionalSpriteOutline(Dictionary<string,GameObject> nodes,string prefabId);
    static partial void PrepareOptionalStaticTimeMaterials(string json,Plan plan,Dictionary<string,GameObject> nodes,Dictionary<string,Sprite> frames);
    static partial void ReadSavedOptionalStaticTimeMaterials(Dictionary<string,GameObject> nodes,string prefabId);
    static partial void ResolveOptionalStaticTimeMaterial(Plan plan,string id,ref UnityEngine.Object value);
    static partial void IdentifyOptionalGeneratedSpineChild(Transform child,ref bool generated);
    static partial void InitializeSavedStaticSpine(GameObject root);
    static partial void MaterializeNativeAssetFields();
    static partial void FinalizePreviewSpineMeshes(Canvas canvas);
    static partial void RefreshOptionalStaticMasksForPrefab(Plan plan,SourcePrefabSpec prefab,Dictionary<string,GameObject> nodes,Dictionary<string,Sprite> sprites);
    static partial void BindOptionalStaticSpineControlledCanvasContext(GameObject context,Plan plan);
    static partial void ForgetOptionalStaticSpineControlledCanvasContext(GameObject context);
    static partial void BindOptionalStaticSpineReadbackOwnerContext(Plan plan,string prefabId,Dictionary<string,GameObject> persistentNodes,Dictionary<string,GameObject> loadedNodes,GameObject controlledHost);
    static partial void ForgetOptionalStaticSpineReadbackOwnerContext(GameObject controlledHost);
    static partial void RebindOptionalStaticSpineNativeInstanceContext(Plan plan,PrefabInstanceSpec instance,Dictionary<string,GameObject> nodes,Dictionary<UnityEngine.Object,UnityEngine.Object> replacements);
    static partial void WriteOptionalStaticSpineOwnerContextLifecycleEvidence();
    static partial void SkipOptionalSpineDerivedProperty(Component component,string propertyPath,ref bool skip);
    static partial void IdentifyOptionalSpineDerivedComponent(Component component,ref bool generated);
    static partial void PrepareStaticSpine(Plan plan, Dictionary<string,GameObject> nodes);
    static partial void PrepareStaticSpineRendering(Plan plan, Dictionary<string,GameObject> nodes);
    static partial void ObserveStaticSpineRenderingUnitMapping(Plan plan,Dictionary<string,GameObject> nodes);
    static partial void ResolveStaticSpineReference(string id, Dictionary<string,GameObject> nodes, ref UnityEngine.Object value);
    static partial void ReadSavedStaticSpine(Dictionary<string,GameObject> nodes,string prefabId);
    static partial void ReadSavedStaticSpineRendering(Plan plan,Dictionary<string,GameObject> persistentNodes,Dictionary<string,GameObject> loadedNodes,string prefabId);
    static partial void ReadSavedStaticTextMetrics(Plan plan,Dictionary<string,GameObject> persistentNodes,Dictionary<string,GameObject> loadedNodes,string sourcePrefabId);
    static partial void ConfigureStaticTextLabel(Plan plan,ComponentSpec source,TMPro.TextMeshProUGUI label);
    static string SourceOutlineLabel(Plan plan,string nodeId) {
        for(int depth=0;depth<64;depth++) {
            var labels=plan.components.Where(c=>c.node==nodeId&&(c.type=="cc.Label"||c.type=="cc.RichText")).ToArray();
            if(labels.Length!=1)throw new InvalidOperationException("OUTLINE_LABEL_IDENTITY_AMBIGUOUS: "+nodeId);
            var sourceId=labels[0].sourceId;
            if(plan.systemFontBinding.labelBindings.Any(b=>b.sourceLabelId==sourceId))return sourceId;
            var original=(plan.prefabInstances??Array.Empty<PrefabInstanceSpec>()).SelectMany(i=>i.nodes)
                .Where(pair=>pair.instanceObject==nodeId).Select(pair=>pair.templateObject).Distinct().ToArray();
            if(original.Length==0)return null;
            if(original.Length!=1)throw new InvalidOperationException("OUTLINE_FONT_BINDING_AMBIGUOUS: "+nodeId);
            nodeId=original[0];
        }
        throw new InvalidOperationException("OUTLINE_FONT_BINDING_CYCLE");
    }
    [Serializable] public class StaticButtonColors {public float[] normalColor,hoverColor,pressedColor,disabledColor;public bool renderReady,sourceEnabled;}
    static TMPro.FontStyles SourceFontStyles(ComponentSpec spec) {
        if(spec.bitmapLabel)return TMPro.FontStyles.Normal;
        return (spec.bold?TMPro.FontStyles.Bold:TMPro.FontStyles.Normal) | (spec.italic?TMPro.FontStyles.Italic:TMPro.FontStyles.Normal) | (spec.underline?TMPro.FontStyles.Underline:TMPro.FontStyles.Normal);
    }
    static Color ButtonColor(float[] value){if(value==null||value.Length!=4)throw new InvalidOperationException("STATIC_BUTTON_COLOR_MISSING");return new Color(value[0]/255f,value[1]/255f,value[2]/255f,value[3]/255f);}
    static partial void ApplyButtonMaterialProjection(Plan plan);
    static partial void StampButtonMaterialProjection(Readback readback);
    static partial void CheckProjectedButton(ComponentSpec spec, UnityEngine.UI.Button button, GameObject target);
    static bool StaticButtonMatches(ComponentSpec spec,UnityEngine.UI.Button button,GameObject target) {
        CheckProjectedButton(spec, button, target);
        var graphic=target?target.GetComponent<UnityEngine.UI.Graphic>():null;
        if(button==null||button.enabled||button.targetGraphic!=graphic||button.interactable!=spec.interactable||button.transition!=(spec.transition==1?UnityEngine.UI.Selectable.Transition.ColorTint:UnityEngine.UI.Selectable.Transition.None))return false;
        var retained=button.GetComponent<NativeStaticButtonTarget>();
        if(retained==null||retained.enabled||retained.Target!=target||retained.SourceEnabled!=spec.staticButtonBinding.sourceEnabled||retained.SourceTransition!=spec.transition||Mathf.Abs(retained.SourceZoomScale-spec.zoomScale)>.0001f||Mathf.Abs(retained.SourceDuration-spec.duration)>.0001f)return false;
        var c=button.colors;var s=spec.staticButtonBinding;
        return c.normalColor==ButtonColor(s.normalColor)&&c.highlightedColor==ButtonColor(s.hoverColor)&&c.pressedColor==ButtonColor(s.pressedColor)&&c.disabledColor==ButtonColor(s.disabledColor)&&Mathf.Abs(c.fadeDuration-spec.duration)<.0001f;
    }
    [Serializable] public class BitmapProbe { public float advance,inkRight; }
    [Serializable] public class BitmapSpec {
        public string id, path, fontPath, atlasGuid; public float pointSize, lineHeight, ascent, descent;
        public int[] atlasSize; public GlyphSpec[] glyphs; public KerningSpec[] kernings;
    }
    [Serializable] public class GlyphSpec { public uint unicode, index; public int[] rect; public float[] metrics; }
    [Serializable] public class KerningSpec { public uint first, second; public float advance; }
    [Serializable] public class FontResult { public string id, guid, atlasGuid, materialAtlasGuid; public int glyphCount, characterCount; public float pointSize, lineHeight; }
    [Serializable] public class LabelResult { public string sourceId, text, fontGuid, geometryProbe; public bool autoSizeReadback,autoSizing; public float fontSizeMin,fontSizeMax; public float fontSize,lineBoxHeight,lineBoxLineHeight,lineBoxExtra; public string bitmapMissingGlyphPolicy,bitmapDisplayText; public bool bitmapMissingGlyphProofVerified; public int characterCount,lineCount; public bool lineBoxPresent,lineBoxActive; public bool allCharactersPresent; public GlyphBounds[] glyphBounds; }
    [Serializable] public class GlyphBounds { public uint unicode; public float left,top,width,height,quadPadding; }
    [Serializable] public class Readback {
        public SourceSceneResult launchScene; public SourcePrefabResult[] sourceScenes;
        public string buttonMaterialProjectionSha256;
        public SourceComponentCoverage[] components,sceneComponents;
        public string sceneComponentContract,sceneComponentPhase;
        public SourcePresentationCoverage staticPresentationValidation;
        public StaticPreviewResult staticPreview; public StaticPreviewResult[] staticPreviews;
        public GreaRecoveryUnityMaterialBindings.Readback materialBinding;
        public PrefabInstanceResult[] prefabInstances;
        public PrefabInstanceResult[] candidatePrefabInstances;
        public string nativeScope,sourceGraphVerification; public GalleryResult[] gallery;
        public GreaRecoveryNumericCode.Result[] numericCodeBindings,numericCodeExercise;
        public string status, unityVersion, prefabGuid, sceneGuid,importPlanSha256,sourceManifestSha256;
        public int spriteCount, nodeCount, missingScripts; public bool editableRoundtrip,sceneReopened; public string previewPath,previewSha256,previewError,colorSpace;
        public UnityStaticRetainedAssets.Result[] staticRetainedAssetReadback; public DynamicUiResult[] dynamicUiProbes; public MotionResult[] animations; public string[] diagnostics; public NodeResult[] nodes,nativeInitialNodes; public SpriteResult[] sprites; public FileResult[] nativeFiles,staticSpineReadbackFiles,staticTextReadbackFiles,staticMaskReadbackFiles; public FontResult[] fonts; public LabelResult[] labels; public ViewReference[] viewReferences; public JsonResult[] jsonAssets; public SourcePrefabResult[] sourcePrefabs; public TmpResourceResult tmpResources;
    }
    [Serializable] public class GalleryResult { public string id,spriteGuid; public bool geometryVerified; }
    [Serializable] public class JsonResult { public string id,guid,textSha256; }
    [Serializable] public class ViewReference { public string sourceId,field; public int index; public long prefabFileId; public bool bound; }
    [Serializable] public class FileResult { public string path, sha256; }
    [Serializable] public class NodeResult {
        public string sourceId, hierarchy, nativeParentName; public int nativeSiblingIndex; public float[] anchoredPosition, anchorMin, anchorMax; public float[] size, pivot, position,scale,rotation,color; public float opacity;
        public bool active; public string[] componentTypes;
        public string physicalInventoryContract,physicalInventoryPhase,physicalObservationScope; public PhysicalComponentObservation[] physicalComponents;
    }
    [Serializable] public class SpriteResult {
        public string id, guid,alphaSource; public float[] size, border;
        public long fileId;
    }
    // Editor-only typed output locations. Original game source and text are never rewritten.
    [Serializable] public class OutputPaths {
        // the 2.x project layout defaults (Docs/PROJECT-STRUCTURE.md of a converted project); candidates declare their own copy in output-paths.json.
        public string plan="Assets/Game/Editor/Conversion/import-plan.json";
        public string prefab="Assets/Game/Scenes/Preview/ContentPreview.prefab",scene="Assets/Game/Scenes/Preview/ContentPreview.unity",bootstrap="Assets/Game/Scenes/Boot.unity";
        public string artRoot="Assets/Game/Content",controllersRoot="Assets/Game/Content/Animations",materialsRoot="Assets/Game/Content/Materials",animationsRoot="Assets/Game/Content",sourcePrefabsRoot="Assets/Game/Content";
        public string editableProbe="Assets/Game/Scenes/Preview/EditableProbe.prefab";
        public string[] nativeRoots={"Assets/Game/Content","Assets/Game/Scenes","Assets/Game/Scripts/Presentation","Assets/Game/Scripts/Domain","Assets/TextMesh Pro"},metaRoots={"Assets/Game/Editor/Conversion"};
    }
    // Analysis receipts are grouped by purpose (the 2.x project layout); an older candidate may still hold the flat file.
    internal static string AnalysisFile(string group,string name) {
        var current="Analysis/"+group+"/"+name;var legacy="Analysis/"+name;
        return File.Exists(current)||!File.Exists(legacy)?current:legacy;
    }
    static OutputPaths outputPaths;
    static OutputPaths Paths {
        get {
            if(outputPaths!=null)return outputPaths;
            // Current layout keeps the host locations beside the importer; older formatted candidates kept them in Analysis.
            var config=new[]{"Assets/Game/Editor/Conversion/output-paths.json","Analysis/output-paths.json"}.FirstOrDefault(File.Exists);
            var data=config!=null?JsonUtility.FromJson<OutputPaths>(File.ReadAllText(config)):new OutputPaths();
            if(data==null||data.nativeRoots==null||data.metaRoots==null||data.nativeRoots.Length<1||data.nativeRoots.Length>8||data.metaRoots.Length<1||data.metaRoots.Length>8)throw new InvalidOperationException("Invalid typed output roots");
            foreach(var path in new[]{data.plan,data.prefab,data.scene,data.bootstrap,data.artRoot,data.controllersRoot,data.materialsRoot,data.animationsRoot,data.sourcePrefabsRoot,data.editableProbe}.Concat(data.nativeRoots))
                if(string.IsNullOrEmpty(path)||!path.StartsWith("Assets/",StringComparison.Ordinal)||path.Contains("..")||path.Contains("\\")||path.Contains(":")||path.Contains("\0"))throw new InvalidOperationException("Unsafe typed output location");
            foreach(var path in data.metaRoots)
                if(path!="Assets"&&(string.IsNullOrEmpty(path)||!path.StartsWith("Assets/",StringComparison.Ordinal)||path.Contains("..")||path.Contains("\\")||path.Contains(":")||path.Contains("\0")))throw new InvalidOperationException("Unsafe metadata root");
            outputPaths=data;return data;
        }
    }
    static string PrefabPath {get{return Paths.prefab;}}
    static string ScenePath {get{return Paths.scene;}}
    static string BootstrapPath {get{return Paths.bootstrap;}}

    [MenuItem("Tools/GreaRecovery/Import Candidate")]
    public static void ImportCandidate() { BeginAsync(Application.isBatchMode); }
    // Explicit fresh-candidate desktop entry point; never close an existing user's scene.
    public static void ImportNewCandidateVisible() {
        if(Application.isBatchMode)throw new InvalidOperationException("VISIBLE_CANDIDATE_REQUIRES_DESKTOP");
        var scene=SceneManager.GetActiveScene();
        var plan=JsonUtility.FromJson<Plan>(File.ReadAllText(Paths.plan));
        if(SceneManager.sceneCount!=1 || scene.isDirty || !string.IsNullOrEmpty(scene.path)
            || AssetDatabase.FindAssets("t:Scene",new[]{"Assets/Game"}).Length!=0
            || plan.sourcePrefabs.Any(x=>File.Exists(x.path)))
            throw new InvalidOperationException("VISIBLE_IMPORT_REQUIRES_FRESH_UNIMPORTED_CANDIDATE");
        EnsureNativeDirectory("Assets/Game/Preview");
        if(!EditorSceneManager.SaveScene(scene,"Assets/Game/Preview/ImportContext.unity"))
            throw new InvalidOperationException("VISIBLE_IMPORT_CONTEXT_SAVE_FAILED");
        ImportCandidate();
    }
    public static void ImportBatch() { ExecuteImport(); }
    public static void ImportBatchAsync() { BeginAsync(true); }
    // Use the saved source scene as the default Player entry while retaining the whole package asset library.
    public static void ImportLaunchSceneBatch() { BeginAsync(true, true); }
    static bool launchOnly;
    static string ActiveImportPlan => launchOnly ? "Analysis/Launch/source-scene-plan.json" : Paths.plan;

    [Serializable] public class NativeProgress {
        public int schemaVersion=1,processed,total;
        public string status,phase,planSha256; public double elapsedSeconds;
        public bool nativeResumeSupported=false;
    }
    static System.Diagnostics.Stopwatch nativeClock;
    static NativeProgress nativeProgress;
    static DateTime nativeDeadline=DateTime.MaxValue;
    static double nativeBudget=0;
    static Scene ownedScene;
    static Scene priorScene;
    static string firstEngineError;
    static bool handlingFailure;
    [Serializable] public class EngineErrorResult {public int schemaVersion=1;public string planSha256,phase,logType,errorSha256;}
    // Unity joins the curves of one vector and asserts when two keys are closer than about two microseconds, as at a jump
    // of the source easing. Every key is still saved, which WriteMotionCurves reads back.
    static bool writingCurves;
    static void CaptureEngineError(string condition,string stack,LogType type) {
        if(writingCurves&&type==LogType.Assert&&condition.StartsWith("Key index (",StringComparison.Ordinal))return;
        if(handlingFailure || firstEngineError!=null || (type!=LogType.Error && type!=LogType.Exception && type!=LogType.Assert))return;
        using(var hash=System.Security.Cryptography.SHA256.Create())
            firstEngineError=BitConverter.ToString(hash.ComputeHash(System.Text.Encoding.UTF8.GetBytes(condition+"\n"+stack))).Replace("-","").ToLowerInvariant();
        // Keep messages/stack in the private Editor log, never copy authentication or user text into telemetry.
        try {
            Directory.CreateDirectory("Analysis/Readback");
            File.WriteAllText("Analysis/Readback/native-engine-error.json",JsonUtility.ToJson(new EngineErrorResult {
                planSha256=nativeProgress.planSha256,phase=nativeProgress.phase,logType=type.ToString(),errorSha256=firstEngineError},true));
        } catch { /* The captured flag still stops work if telemetry cannot be written. */ }
    }
    static void CheckEngineErrors() {
        if(firstEngineError!=null)throw new InvalidOperationException("NATIVE_ENGINE_ERROR_RECORDED: inspect the private Editor log and Analysis/Readback/native-engine-error.json");
    }

    static bool asyncRunning,asyncBatch,packagePending,tmpImportCompleted;
    static double nextAsyncTick;
    static void InitializeImport() {
        Application.logMessageReceived-=CaptureEngineError;firstEngineError=null;handlingFailure=false;
        ownedScene=default(Scene);priorScene=default(Scene);nativeProgress=null;
        nativeClock=System.Diagnostics.Stopwatch.StartNew();
        nativeProgress=new NativeProgress {status="running",phase="preflight",planSha256=Hash(ActiveImportPlan)};
        nativeDeadline=DateTime.MaxValue;nativeBudget=0;ownedScene=default(Scene);priorScene=default(Scene);tmpBitmapShader=null;tmpDistanceShader=null;tmpResourceResult=null;
            var budget=Environment.GetEnvironmentVariable("GREA_RECOVERY_NATIVE_BUDGET_SECONDS");
            if(!string.IsNullOrEmpty(budget) && (!double.TryParse(budget,System.Globalization.NumberStyles.Float,System.Globalization.CultureInfo.InvariantCulture,out nativeBudget) || double.IsNaN(nativeBudget) || double.IsInfinity(nativeBudget) || nativeBudget<1 || nativeBudget>3600))
                throw new InvalidOperationException("Native budget must be 1..3600 seconds");
            var deadline=Environment.GetEnvironmentVariable("GREA_RECOVERY_NATIVE_DEADLINE_UTC");
            if(!string.IsNullOrEmpty(deadline) && !DateTime.TryParse(deadline,System.Globalization.CultureInfo.InvariantCulture,System.Globalization.DateTimeStyles.AssumeUniversal|System.Globalization.DateTimeStyles.AdjustToUniversal,out nativeDeadline))
                throw new InvalidOperationException("Invalid native deadline");
        Application.logMessageReceived+=CaptureEngineError;

    }
    static void ExecuteImport() {
        if(asyncRunning)throw new InvalidOperationException("An import is already pending in this Editor");
        tmpImportCompleted=false;
        try {InitializeImport();NativeCheckpoint("preflight",0,1);Run();}
        catch(OperationCanceledException) {WriteNativeProgress("budget_exhausted");CloseOwnedScene();}
        catch {if(nativeProgress!=null)WriteNativeProgress("failed");CloseOwnedScene();throw;}
        finally {Application.logMessageReceived-=CaptureEngineError;}
    }
    static Action<Plan> assetContinuation;
    static Plan assetPlan;
    internal static void BeginAssetPreparation(Action<Plan> continuation) => BeginAsync(true, false, continuation);
    static void BeginAsync(bool batch, bool sourceSceneOnly=false, Action<Plan> prepareAssets=null) {
        if(asyncRunning)throw new InvalidOperationException("An import is already pending in this Editor");
        assetContinuation=prepareAssets;assetPlan=null;
        launchOnly=sourceSceneOnly;asyncRunning=true;asyncBatch=batch;packagePending=false;tmpImportCompleted=false;continuationStarted=false;nextAsyncTick=0;
        try {
            InitializeImport();ValidateEditorContext(createScene:prepareAssets==null);
            if(batch && (!Application.isBatchMode || Environment.GetCommandLineArgs().Any(a=>a.StartsWith("-",StringComparison.Ordinal) && a.TrimStart('-').Split('=')[0].Equals("quit",StringComparison.OrdinalIgnoreCase))))
                throw new InvalidOperationException("ASYNC_ENTRYPOINT_REQUIRES_BATCH_WITHOUT_QUIT: use grea-recovery native-import");
            NativeCheckpoint("preflight",0,1);
            EditorApplication.update+=CheckAsyncBudget;
            var plan=JsonUtility.FromJson<Plan>(File.ReadAllText(ActiveImportPlan));
            if(launchOnly && (String.IsNullOrEmpty(plan.launchScene?.sourceId) || plan.wholeImportPlanSha256!=Hash(Paths.plan)))
                throw new InvalidOperationException("Launch scene instruction differs from the whole package");
            if (prepareAssets!=null) assetPlan=plan;
            bool needsTmp=prepareAssets!=null ? plan.bitmapFonts?.Length>0 : NeedsTmp(plan);
            if(needsTmp && !TmpFilesPresent()) {
                NativeCheckpoint("tmp-resources",0,1);
                var archive=ResolveTmpArchive(plan.tmpResources);
                tmpResourceResult.status="import_pending";WriteTmpResourceResult();packagePending=true;
                AssetDatabase.importPackageCompleted+=TmpPackageCompleted;
                AssetDatabase.importPackageFailed+=TmpPackageFailed;
                AssetDatabase.importPackageCancelled+=TmpPackageCancelled;
                UnityEditor.AssetPackage.Package.Import(archive,false);
                return; // Return to the Editor event loop; no -quit, busy wait or sleeping on the main thread.
            }
            EditorApplication.delayCall+=ContinueAsync;
        } catch(Exception error) {FailAsync(error);}
    }
    static void DetachPackageCallbacks() {
        AssetDatabase.importPackageCompleted-=TmpPackageCompleted;
        AssetDatabase.importPackageFailed-=TmpPackageFailed;
        AssetDatabase.importPackageCancelled-=TmpPackageCancelled;
    }
    static void TmpPackageCompleted(string name) {
        if(!asyncRunning || !packagePending || name!="TMP Essential Resources")return;
        try {
            packagePending=false;tmpImportCompleted=true;DetachPackageCallbacks();
            tmpResourceResult.status="import_completed";WriteTmpResourceResult();
            EditorApplication.delayCall+=ContinueAsync;
        } catch(Exception error) {FailAsync(error);}
    }
    static void TmpPackageFailed(string name,string message) {
        if(asyncRunning && packagePending && name=="TMP Essential Resources") {
            try {tmpResourceResult.status="import_failed";WriteTmpResourceResult();}
            finally {FailAsync(new InvalidOperationException("TMP_ESSENTIAL_IMPORT_FAILED: package completion failed"));}
        }
    }
    static void TmpPackageCancelled(string name) {
        if(asyncRunning && packagePending && name=="TMP Essential Resources") {
            try {tmpResourceResult.status="import_cancelled";WriteTmpResourceResult();}
            finally {FailAsync(new InvalidOperationException("TMP_ESSENTIAL_IMPORT_CANCELLED: package import cancelled"));}
        }
    }
    static bool continuationStarted;
    static void CheckAsyncBudget() {
        if(!asyncRunning || nativeClock.Elapsed.TotalSeconds<nextAsyncTick)return;
        nextAsyncTick=nativeClock.Elapsed.TotalSeconds+1;
        try {
            if(nativeProgress!=null)NativeCheckpoint(nativeProgress.phase,nativeProgress.processed,nativeProgress.total);
            // Package import can consume a delayCall while refreshing assets.
            // Re-enter only after its completion event, from an idle editor tick.
            if(!packagePending && !continuationStarted && !EditorApplication.isCompiling && !EditorApplication.isUpdating)
                ContinueAsync();
        }
        catch(Exception error) {FailAsync(error);}
    }
    static void ContinueAsync() {
        if(!asyncRunning || packagePending || continuationStarted)return;
        continuationStarted=true;
        try {
            NativeCheckpoint("tmp-resources",tmpImportCompleted?1:0,1);
            if(Hash(ActiveImportPlan)!=nativeProgress.planSha256)
                throw new InvalidOperationException("IMPORT_PLAN_CHANGED_WHILE_PENDING");
            if (assetContinuation==null) Run();
            else {
                if (assetPlan.bitmapFonts?.Length>0) EnsureTmpResources(assetPlan.tmpResources);
                assetContinuation(assetPlan);
                WriteNativeProgress("completed");
            }
            FinishAsync(0);
        } catch(Exception error) {FailAsync(error);}
    }
    static void FailAsync(Exception error) {
        if(!asyncRunning)return;
        handlingFailure=true;
        try {WriteOptionalStaticSpineOwnerContextLifecycleEvidence();}
        catch(Exception evidenceError) {Debug.LogWarning("STATIC_SPINE_OWNER_LIFECYCLE_EVIDENCE_WRITE_FAILED: "+evidenceError.Message);}
        try {if(nativeProgress!=null)WriteNativeProgress(error is OperationCanceledException?"budget_exhausted":"failed");}
        finally {try {CloseOwnedScene();} finally {Debug.LogException(error);FinishAsync(error is OperationCanceledException?3:1);}}
    }
    static void FinishAsync(int exitCode) {
        assetContinuation=null;assetPlan=null;
        bool ownsBatch=asyncBatch;launchOnly=false;asyncRunning=false;packagePending=false;
        DetachPackageCallbacks();EditorApplication.update-=CheckAsyncBudget;EditorApplication.delayCall-=ContinueAsync;
        Application.logMessageReceived-=CaptureEngineError;
        if(ownsBatch && Application.isBatchMode)EditorApplication.Exit(exitCode);
    }
    static void CloseOwnedScene() {
        if(priorScene.IsValid() && priorScene.isLoaded)SceneManager.SetActiveScene(priorScene);
        if(ownedScene.IsValid() && ownedScene.isLoaded) {
            if(SceneManager.sceneCount>1)EditorSceneManager.CloseScene(ownedScene,true);
            else EditorSceneManager.NewScene(NewSceneSetup.EmptyScene,NewSceneMode.Single);
        }
    }
    static void WriteNativeProgress(string status) {
        nativeProgress.status=status;nativeProgress.elapsedSeconds=nativeClock.Elapsed.TotalSeconds;
        Directory.CreateDirectory("Analysis/Readback");
        const string path="Analysis/Readback/native-progress.json";const string temporary=path+".tmp";
        File.WriteAllText(temporary,JsonUtility.ToJson(nativeProgress,true));
        if(File.Exists(path))File.Replace(temporary,path,null);else File.Move(temporary,path);
    }
    static void NativeCheckpoint(string phase,int processed,int total) {
        CheckEngineErrors();
        nativeProgress.phase=phase;nativeProgress.processed=processed;nativeProgress.total=total;
        if((nativeBudget>0 && nativeClock.Elapsed.TotalSeconds>=nativeBudget) || DateTime.UtcNow>=nativeDeadline) {
            WriteNativeProgress("budget_exhausted");throw new OperationCanceledException("Native import time budget exhausted");
        }
        WriteNativeProgress("running");
    }
    // Without a graphics device, as an import runs, Unity cannot create a texture with a side above this. It scales a larger
    // picture down and lowers its pixels per unit by the same factor, so it keeps its size on screen.
    const int LargestPicture=8192;
    internal static bool PictureSizeMatches(Sprite sprite,float width,float height) {
        float scale=Mathf.Min(1f,LargestPicture/Mathf.Max(width,height)),tolerance=scale<1f?1f:.01f;
        return Mathf.Abs(sprite.rect.width-width*scale)<=tolerance&&Mathf.Abs(sprite.rect.height-height*scale)<=tolerance;
    }
    static Dictionary<string,Sprite> ImportTextures(Plan plan) {
        var sprites=new Dictionary<string,Sprite>();
        const int batchSize=128;
        NativeCheckpoint("textures",0,plan.textures.Length);
        for(int start=0;start<plan.textures.Length;start+=batchSize) {
            NativeCheckpoint("texture-settings",start,plan.textures.Length);
            var batch=plan.textures.Skip(start).Take(batchSize).ToArray();
            // Resolve existing importers before pausing imports; never load unfinished assets inside a batch.
            var importers=new Dictionary<string,TextureImporter>();
            foreach(var item in batch) {
                var importer=AssetImporter.GetAtPath(item.path) as TextureImporter;
                if(importer==null) {
                    AssetDatabase.ImportAsset(item.path,ImportAssetOptions.ForceUpdate|ImportAssetOptions.ForceSynchronousImport);
                    importer=AssetImporter.GetAtPath(item.path) as TextureImporter;
                }
                if(importer==null)throw new InvalidOperationException("Missing texture importer: "+item.path);
                importers.Add(item.id,importer);
            }
            AssetDatabase.StartAssetEditing();
            try {
                foreach(var item in batch) {
                    var importer=importers[item.id];
            importer.textureType = TextureImporterType.Sprite;
            importer.textureShape = TextureImporterShape.Texture2D;
            importer.spriteImportMode = SpriteImportMode.Single;
            importer.spritePixelsPerUnit = plan.pixelsPerUnit;
            importer.spritePivot = new Vector2(.5f,.5f);
            importer.spriteBorder = new Vector4(item.border[0],item.border[1],item.border[2],item.border[3]);
            var settings = new TextureImporterSettings();
            importer.ReadTextureSettings(settings);
            settings.spriteMeshType = SpriteMeshType.FullRect;
            importer.SetTextureSettings(settings);
            importer.mipmapEnabled = false;
            importer.alphaSource = TextureImporterAlphaSource.FromInput;
            importer.alphaIsTransparency = true;
            importer.npotScale = TextureImporterNPOTScale.None;
            importer.textureCompression = TextureImporterCompression.Uncompressed;
            importer.maxTextureSize = LargestPicture;
            // Color space / alpha origin remains unknown in Analysis, never asserted as matched.

                    AssetDatabase.WriteImportSettingsIfDirty(item.path);
                    AssetDatabase.ImportAsset(item.path,ImportAssetOptions.ForceUpdate);
                }
            } finally {AssetDatabase.StopAssetEditing();}
            AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
            foreach(var item in batch) {
                var sprite=AssetDatabase.LoadAssetAtPath<Sprite>(item.path);
                if(sprite==null)throw new InvalidOperationException("Sprite import failed: "+item.path);
                sprites.Add(item.id,sprite);
            }
            NativeCheckpoint("textures",Math.Min(start+batchSize,plan.textures.Length),plan.textures.Length);
        }
        return sprites;
    }

    const string bitmap="Assets/TextMesh Pro/Shaders/TMP_Bitmap-Custom-Atlas.shader";
    const string distance="Assets/TextMesh Pro/Shaders/TMP_SDF.shader";
    const string mobile="Assets/TextMesh Pro/Shaders/TMP_SDF-Mobile.shader";
    const string settings="Assets/TextMesh Pro/Resources/TMP Settings.asset";
    static bool NeedsTmp(Plan plan) {
        return plan.bitmapFonts.Length>0 || plan.assets.Any(a=>a.path.EndsWith(".ttf",StringComparison.OrdinalIgnoreCase)) ||
            plan.launchScene != null || plan.components.Any(c=>c.type=="cc.LabelOutline") ||
            (plan.systemFontBinding!=null && plan.systemFontBinding.status=="prepared");
    }
    static bool TmpFilesPresent() {return File.Exists(bitmap) && File.Exists(distance) && File.Exists(mobile) && File.Exists(settings);}
    static string ResolveTmpArchive(TmpResourceSpec spec) {
        if(spec==null || spec.importMode!="package-completion-callback" || spec.packageName!="com.unity.ugui" || spec.packageVersion!="2.7.0" || spec.resource!="Package Resources/TMP Essential Resources.unitypackage")
            throw new InvalidOperationException("TMP_RESOURCE_CONTRACT_MISMATCH: regenerate the supported candidate");
        var package=UnityEditor.PackageManager.PackageInfo.FindForAssetPath("Packages/com.unity.ugui/package.json");
        if(package==null || string.IsNullOrEmpty(package.resolvedPath))
            throw new InvalidOperationException("TMP_PACKAGE_UNRESOLVED: com.unity.ugui");
        if(package.name!=spec.packageName || package.version!=spec.packageVersion)
            throw new InvalidOperationException("TMP_PACKAGE_VERSION_MISMATCH: "+package.name+" "+package.version);
        var archive=Path.Combine(package.resolvedPath,spec.resource);
        if(!File.Exists(archive))throw new InvalidOperationException("TMP_ESSENTIAL_ARCHIVE_MISSING: "+spec.resource);
        tmpResourceResult=new TmpResourceResult {status="resolved",packageName=package.name,packageVersion=package.version,
            source=package.source.ToString(),resource=spec.resource,archiveSha256=Hash(archive),completionProof=tmpImportCompleted?"package-completed-event":"preexisting-files"};
        WriteTmpResourceResult();

        return archive;
    }
    static void EnsureTmpResources(TmpResourceSpec spec) {
        NativeCheckpoint("tmp-resources",0,1);ResolveTmpArchive(spec);
        if(!TmpFilesPresent()) {
            tmpResourceResult.status=asyncRunning?"import_incomplete":"async_entrypoint_required";WriteTmpResourceResult();
            throw new InvalidOperationException(asyncRunning?"TMP_ESSENTIAL_IMPORT_INCOMPLETE: completion event received but required files are absent":"TMP_RESOURCES_REQUIRE_ASYNC_ENTRYPOINT: use grea-recovery native-import; unity run always adds -quit");
        }
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
        tmpBitmapShader=AssetDatabase.LoadAssetAtPath<Shader>(bitmap);
        tmpDistanceShader=AssetDatabase.LoadAssetAtPath<Shader>(distance);
        var mobileShader=AssetDatabase.LoadAssetAtPath<Shader>(mobile);
        var settingsAsset=AssetDatabase.LoadAssetAtPath<TMPro.TMP_Settings>(settings);
        if(tmpBitmapShader==null || tmpDistanceShader==null || mobileShader==null || settingsAsset==null) {
            tmpResourceResult.status="assets_not_ready";WriteTmpResourceResult();
            throw new InvalidOperationException("TMP_ESSENTIAL_ASSETS_NOT_READY: required files exist but native assets did not load");
        }
        if(tmpBitmapShader.name!="TextMeshPro/Bitmap Custom Atlas" || tmpDistanceShader.name!="TextMeshPro/Distance Field" || mobileShader.name!="TextMeshPro/Mobile/Distance Field") {
            tmpResourceResult.status="shader_name_mismatch";WriteTmpResourceResult();
            throw new InvalidOperationException("TMP_SHADER_NAME_MISMATCH: no shader substitution permitted");
        }
        tmpResourceResult.bitmapGuid=AssetDatabase.AssetPathToGUID(bitmap);tmpResourceResult.distanceGuid=AssetDatabase.AssetPathToGUID(distance);
        tmpResourceResult.mobileGuid=AssetDatabase.AssetPathToGUID(mobile);tmpResourceResult.settingsGuid=AssetDatabase.AssetPathToGUID(settings);
        tmpResourceResult.status="ready";WriteTmpResourceResult();NativeCheckpoint("tmp-resources",1,1);
    }
    static void WriteTmpResourceResult() {
        Directory.CreateDirectory("Analysis/Readback");File.WriteAllText("Analysis/Readback/tmp-resources.json",JsonUtility.ToJson(tmpResourceResult,true));
    }

    static void ValidateEditorContext(bool createScene=true) {
        if (Application.unityVersion != "6000.7.1f1")
            throw new InvalidOperationException("Candidate requires Unity 6000.7.1f1; no automatic version migration");
        if (EditorApplication.isPlayingOrWillChangePlaymode || EditorApplication.isCompiling)
            throw new InvalidOperationException("Editor must be idle");
        if (createScene && (File.Exists(PrefabPath) || File.Exists(ScenePath) || File.Exists(BootstrapPath)))
            throw new InvalidOperationException("Create-only import: Prefab/Scene already exists. Use a new candidate.");
        for(int i=0;i<SceneManager.sceneCount;i++) {
            var open=SceneManager.GetSceneAt(i);
            if(open.isDirty)throw new InvalidOperationException("Open scene has unsaved work; import refused");
            if(string.IsNullOrEmpty(open.path) && !(Application.isBatchMode && SceneManager.sceneCount==1))
                throw new InvalidOperationException("UNTITLED_SCENE_CONTEXT: save or close the user's untitled scene before menu import");
        }
    }

    internal static void EnsureNativeDirectory(string path)
    {
        path=path.Replace('\\','/');
        if (!path.StartsWith("Assets/",StringComparison.Ordinal) && path!="Assets") {
            Directory.CreateDirectory(path);
            return;
        }
        if (AssetDatabase.IsValidFolder(path)) return;
        string parent = Path.GetDirectoryName(path).Replace('\\','/');
        EnsureNativeDirectory(parent);
        string guid=Hash128.Compute("native-field-adoption/v1/folder/"+path).ToString();
        if (Directory.Exists(path) || File.Exists(path+".meta"))
            throw new IOException("Unregistered native resource directory: "+path);
        Directory.CreateDirectory(path);
        File.WriteAllText(path+".meta","fileFormatVersion: 2\nguid: "+guid+"\nfolderAsset: yes\nDefaultImporter:\n  externalObjects: {}\n");
        AssetDatabase.ImportAsset(path,ImportAssetOptions.ForceSynchronousImport);
        if (AssetDatabase.AssetPathToGUID(path)!=guid) throw new IOException("Could not register directory: "+path);
    }
    static string GeneratedAssetGuid(string role,string identity) => Hash128.Compute("native-import/v1/"+role+"/"+identity).ToString();

    internal static void StageNativeGuid(string path, string guid)
    {
        // Legacy instructions may omit the GUID. New imports claim a fresh meta;
        // Unity serializes the Prefab or Scene and is responsible for object IDs.
        if (String.IsNullOrEmpty(guid)) return;
        if (guid.Length != 32 || guid.Any(c => !((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f')))
            || guid.All(c => c == '0'))
            throw new InvalidOperationException("Invalid planned Unity asset GUID: " + path);
        if (File.Exists(path) || !String.IsNullOrEmpty(AssetDatabase.GUIDToAssetPath(guid)))
            throw new InvalidOperationException("Planned Unity asset path or GUID is already occupied: " + path);
        using (var stream = new FileStream(path + ".meta", FileMode.CreateNew, FileAccess.Write))
        using (var writer = new StreamWriter(stream))
            writer.Write("fileFormatVersion: 2\nguid: " + guid + "\n");
    }

    // Remap only native YAML document anchors and complete, local PPtr fields.
    // External GUID/fileID pairs, managed reference IDs and quoted strings keep their values.
    static readonly Regex NativeYamlId=new Regex(
        @"(?m)^(?<anchor>--- !u!\d+ &)(?<id>-?\d+)(?=[ \t]*\r?$)|^(?<pointer>[ \t]*(?:-[ \t]+)?(?:[\w.]+:[ \t]+)?\{fileID: )(?<id>-?\d+)(?=\}[ \t]*\r?$)");

    internal static void RemapLocalFileIds(string draft, Dictionary<long,long> ids)
    {
        var anchors=new HashSet<long>();
        string yaml=NativeYamlId.Replace(File.ReadAllText(draft),match => {
            bool anchor=match.Groups["anchor"].Success;
            long before=Int64.Parse(match.Groups["id"].Value,CultureInfo.InvariantCulture);
            if (!anchor && before==0) return match.Value;
            if (!ids.TryGetValue(before,out long after) || (anchor && !anchors.Add(before)))
                throw new InvalidDataException("Unknown native object "+before+" in "+draft);
            return match.Groups[anchor?"anchor":"pointer"].Value+after.ToString(CultureInfo.InvariantCulture);
        });
        if (anchors.Count!=ids.Count) throw new InvalidDataException("Incomplete text serialization: "+draft);
        File.WriteAllText(draft,yaml);
    }

    static void VerifyNativeGuid(string path, string guid)
    {
        if (!String.IsNullOrEmpty(guid) && AssetDatabase.AssetPathToGUID(path) != guid)
            throw new InvalidOperationException("Saved Unity asset GUID differs: " + path);
    }

    // CreateAsset overwrites an unregistered .meta. Serialize the complete object first,
    // then import the final asset and its owned GUID together, before publishing references.
    static string nativeDraftDirectory;

    internal static void PublishNativeAsset(string path, string guid, Action<string> write)
    {
        if (nativeDraftDirectory == null) {
            nativeDraftDirectory = AssetDatabase.GenerateUniqueAssetPath("Assets/GreaSerializationDraft");
            AssetDatabase.CreateFolder("Assets", Path.GetFileName(nativeDraftDirectory));
            string directory = nativeDraftDirectory;
            EditorApplication.quitting += () => { if (AssetDatabase.IsValidFolder(directory)) AssetDatabase.DeleteAsset(directory); };
        }
        string scratch = nativeDraftDirectory + "/" + Path.GetFileName(path);
        if (File.Exists(scratch)) throw new IOException("Serialization draft is occupied: " + scratch);
        bool stagedMeta = false, stagedFile = false;
        try {
            write(scratch);
            StageNativeGuid(path, guid);
            stagedMeta = true;
            File.Copy(scratch, path);
            stagedFile = true;
            AssetDatabase.ImportAsset(path, ImportAssetOptions.ForceSynchronousImport);
            VerifyNativeGuid(path, guid);
        } catch {
            if (stagedFile) File.Delete(path);
            if (stagedMeta) File.Delete(path + ".meta");
            throw;
        } finally {
            if (File.Exists(scratch)) AssetDatabase.DeleteAsset(scratch);
        }
    }

    internal static void ImportBitmapFonts(BitmapSpec[] specs, Dictionary<string,TMPro.TMP_FontAsset> fonts,
                                  int fontProgress, int fontTotal)
    {
        foreach (var spec in specs) {
            NativeCheckpoint("fonts",fontProgress++,fontTotal);
            var existing=AssetDatabase.LoadAssetAtPath<TMPro.TMP_FontAsset>(spec.fontPath);
            if (existing) {
                if (!existing.material || existing.atlasTextures.Length!=1 || !existing.atlasTextures[0] ||
                    AssetDatabase.AssetPathToGUID(AssetDatabase.GetAssetPath(existing.atlasTextures[0]))!=spec.atlasGuid ||
                    existing.material.mainTexture!=existing.atlasTextures[0])
                    throw new InvalidOperationException("Existing bitmap font has a different atlas: "+spec.fontPath);
                fonts[spec.id]=existing;continue;
            }
            var atlasImporter = AssetImporter.GetAtPath(spec.path) as TextureImporter;
            if (atlasImporter == null) throw new InvalidOperationException("Bitmap atlas missing: " + spec.id);
            atlasImporter.textureType = TextureImporterType.Default;
            atlasImporter.textureShape = TextureImporterShape.Texture2D;
            atlasImporter.mipmapEnabled = false; atlasImporter.npotScale = TextureImporterNPOTScale.None;
            atlasImporter.textureCompression = TextureImporterCompression.Uncompressed; atlasImporter.maxTextureSize = 16384;
            atlasImporter.SaveAndReimport();
            AssetDatabase.ImportAsset(spec.path,ImportAssetOptions.ForceSynchronousImport);
            var atlas = AssetDatabase.LoadAssetAtPath<Texture2D>(spec.path);
            if(atlas==null || AssetDatabase.AssetPathToGUID(AssetDatabase.GetAssetPath(atlas))!=spec.atlasGuid)
                throw new InvalidOperationException("Original bitmap atlas did not import: "+spec.id+" expected="+spec.atlasGuid+" file="+AssetDatabase.AssetPathToGUID(spec.path)+" type="+AssetDatabase.GetMainAssetTypeAtPath(spec.path));
            var shader = tmpBitmapShader;
            if (shader == null) throw new InvalidOperationException("Native TMP bitmap shader unavailable after resource import");
            var font = ScriptableObject.CreateInstance<TMPro.TMP_FontAsset>();
            // Custom Atlas shader samples RGBA, retaining the source font's colored outline.
            var material = new Material(shader); material.name=Path.GetFileNameWithoutExtension(spec.fontPath)+" Material";
            material.mainTexture=atlas; material.SetColor("_FaceColor",Color.white);
            font.name = Path.GetFileNameWithoutExtension(spec.fontPath);
            font.faceInfo = new UnityEngine.TextCore.FaceInfo {
                familyName=font.name,styleName="Original",pointSize=(int)spec.pointSize,scale=1,
                lineHeight=spec.lineHeight,ascentLine=spec.ascent,descentLine=spec.descent,
                capLine=spec.ascent,meanLine=spec.ascent*.5f,baseline=0
            };
            font.atlasPopulationMode = TMPro.AtlasPopulationMode.Static;
            font.atlasTextures = new[] { atlas };
            font.fallbackFontAssetTable = new List<TMPro.TMP_FontAsset>();

            var serialized = new SerializedObject(font);
            serialized.FindProperty("m_Version").stringValue = "1.1.0";
            serialized.FindProperty("m_Material").objectReferenceValue=material;
            var atlasReferences=serialized.FindProperty("m_AtlasTextures");atlasReferences.arraySize=1;
            atlasReferences.GetArrayElementAtIndex(0).objectReferenceValue=atlas;
            serialized.FindProperty("m_AtlasWidth").intValue = spec.atlasSize[0];
            serialized.FindProperty("m_AtlasHeight").intValue = spec.atlasSize[1];
            serialized.FindProperty("m_AtlasPadding").intValue = 0;
            serialized.FindProperty("m_AtlasRenderMode").intValue=(int)UnityEngine.TextCore.LowLevel.GlyphRenderMode.RASTER;
            serialized.ApplyModifiedPropertiesWithoutUndo();CheckEngineErrors();
            font.atlasTextures=new[]{atlas};font.material=material;material.SetTexture("_MainTex",atlas);
            foreach (var g in spec.glyphs) {
                var glyph = new UnityEngine.TextCore.Glyph(g.index,
                    new UnityEngine.TextCore.GlyphMetrics(g.metrics[0],g.metrics[1],g.metrics[2],g.metrics[3],g.metrics[4]),
                    new UnityEngine.TextCore.GlyphRect(g.rect[0],g.rect[1],g.rect[2],g.rect[3]),1,0);
                font.glyphTable.Add(glyph);font.characterTable.Add(new TMPro.TMP_Character(g.unicode,font,glyph));
            }
            font.fontFeatureTable.glyphPairAdjustmentRecords = new List<UnityEngine.TextCore.LowLevel.GlyphPairAdjustmentRecord>();
            foreach (var k in spec.kernings) {
                font.fontFeatureTable.glyphPairAdjustmentRecords.Add(new UnityEngine.TextCore.LowLevel.GlyphPairAdjustmentRecord {
                    firstAdjustmentRecord=new UnityEngine.TextCore.LowLevel.GlyphAdjustmentRecord(k.first,new UnityEngine.TextCore.LowLevel.GlyphValueRecord(0,0,k.advance,0)),
                    secondAdjustmentRecord=new UnityEngine.TextCore.LowLevel.GlyphAdjustmentRecord(k.second,new UnityEngine.TextCore.LowLevel.GlyphValueRecord(0,0,0,0))
                });
            }
            string fontGuid=Hash128.Compute("native-bitmap-font/v1/"+spec.id).ToString();
            PublishNativeAsset(spec.fontPath,fontGuid,draft => {
                AssetDatabase.CreateAsset(font,draft);AssetDatabase.AddObjectToAsset(material,font);
                font.ReadFontAssetDefinition();EditorUtility.SetDirty(material);EditorUtility.SetDirty(font);AssetDatabase.SaveAssetIfDirty(font);
                if (!AssetDatabase.TryGetGUIDAndLocalFileIdentifier(font,out _,out long fontId) ||
                    !AssetDatabase.TryGetGUIDAndLocalFileIdentifier(material,out _,out long materialId))
                    throw new InvalidDataException("Missing serialized TMP font or material: "+spec.id);
                RemapLocalFileIds(draft,new Dictionary<long,long> {{fontId,fontId},{materialId,2100000L}});
            });
            var persisted=AssetDatabase.LoadAssetAtPath<TMPro.TMP_FontAsset>(spec.fontPath);
            if(persisted==null || persisted.atlasTextures.Length!=1 || persisted.atlasTextures[0]==null || persisted.material==null || persisted.material.mainTexture==null ||
                AssetDatabase.AssetPathToGUID(AssetDatabase.GetAssetPath(persisted.atlasTextures[0]))!=spec.atlasGuid ||
                AssetDatabase.AssetPathToGUID(AssetDatabase.GetAssetPath(persisted.material.mainTexture))!=spec.atlasGuid)
                throw new InvalidOperationException("Saved bitmap atlas/material binding differs: "+spec.id);
            fonts[spec.id]=persisted;
        }
    }

    static void Run()
    {
        ValidateEditorContext();
        var plan = JsonUtility.FromJson<Plan>(File.ReadAllText(ActiveImportPlan));
        var identitySeed = ReadPrefabIdentitySeed(plan);
        var identitySeeds = identitySeed?.prefabs.ToDictionary(entry => entry.sourceId);
        var identityReceipts = new List<ReplayedPrefab>();
        ApplyButtonMaterialProjection(plan);
        var diagnostics = new List<string>();
        foreach(var directory in new[]{Path.GetDirectoryName(PrefabPath),Path.GetDirectoryName(ScenePath),Path.GetDirectoryName(BootstrapPath),Path.GetDirectoryName(Paths.editableProbe),Paths.artRoot,Paths.controllersRoot,Paths.materialsRoot,"Analysis/Readback"})
            EnsureNativeDirectory(directory);
        foreach(var font in plan.bitmapFonts)EnsureNativeDirectory(Path.GetDirectoryName(font.fontPath));
        foreach(var animation in plan.animations.Where(a=>a.convertible))EnsureNativeDirectory(Path.GetDirectoryName(animation.path));
        foreach(var planned in plan.components.SelectMany(c=>new[]{c.controllerPath,c.materialPath,c.normalClipPath,c.pressedClipPath}).Where(v=>!string.IsNullOrEmpty(v))) {
            if(!planned.StartsWith("Assets/",StringComparison.Ordinal)||planned.Contains("..")||planned.Contains("\\"))throw new InvalidOperationException("Unsafe planned native asset path");
            EnsureNativeDirectory(Path.GetDirectoryName(planned));
        }
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
        if (plan.sourceDiagnosticCount > 0) diagnostics.Add("SOURCE_GAPS: " + plan.sourceDiagnosticCount);
        if(NeedsTmp(plan))EnsureTmpResources(plan.tmpResources);
        var spriteMap = ImportTextures(plan);
        ImportNamedSpriteAtlases();
        GreaRecoveryUnityMaterialBindings.CreatedMaterial recoveredMaterial=null;
        if(plan.materialBinding!=null&&!string.IsNullOrEmpty(plan.materialBinding.profile))
            recoveredMaterial=GreaRecoveryUnityMaterialBindings.CreateSaveReadback(plan.materialBinding);
        NativeCheckpoint("fonts",0,plan.bitmapFonts.Length+plan.assets.Count(a=>a.path.EndsWith(".ttf",StringComparison.OrdinalIgnoreCase)));
        var fonts = new Dictionary<string, TMPro.TMP_FontAsset>();
        if(plan.systemFontBinding!=null&&plan.systemFontBinding.status=="prepared") {
            var systemFontReadback=UnitySystemFonts.Import(plan.systemFontBinding,plan.staticFontReceiptPath,plan.staticFontReceiptSha256);
            File.WriteAllText("Analysis/Readback/system-fonts.json",JsonUtility.ToJson(systemFontReadback,true));
            foreach(var fontSpec in plan.systemFontBinding.systemFonts.fonts) {
                var font=AssetDatabase.LoadAssetAtPath<TMPro.TMP_FontAsset>(fontSpec.assetPath);
                if(font==null)throw new InvalidOperationException("SYSTEM_FONT_NATIVE_ASSET_MISSING: "+fontSpec.assetId);
                fonts.Add(fontSpec.assetId,font);
            }
        }
        int fontProgress=0;int fontTotal=plan.bitmapFonts.Length+plan.assets.Count(a=>a.path.EndsWith(".ttf",StringComparison.OrdinalIgnoreCase));
        foreach (var item in plan.assets.Where(a => a.path.EndsWith(".ttf", StringComparison.OrdinalIgnoreCase)))
        {
            NativeCheckpoint("fonts",fontProgress++,fontTotal);
            var source = AssetDatabase.LoadAssetAtPath<Font>(item.path);
            if (source == null) { diagnostics.Add("FONT_IMPORT_FAILED: " + item.id); continue; }
            if (tmpDistanceShader == null) {
                diagnostics.Add("TMP_SHADER_RESOURCES_MISSING: " + item.id); continue;
            }
            var needed = string.Concat(plan.components.Where(c=>c.type=="cc.Label" && c.convertible && c.font==item.id).Select(c=>c.text));
            // Reserve bounded atlas space for the complete declared text set. A
            // 1024 atlas can overflow even when every glyph exists in the TTF.
            // 128 pixels conservatively covers the fixed 90 point / 16 padding
            // import cell; TryAddCharacters remains the strict capacity proof.
            var cellCount = needed.Where(c=>!char.IsControl(c)).Distinct().Count();
            int atlasSize=1024;
            while(atlasSize<4096 && (atlasSize/128)*(atlasSize/128)<cellCount)atlasSize*=2;
            var font = TMPro.TMP_FontAsset.CreateFontAsset(source,90,16,UnityEngine.TextCore.LowLevel.GlyphRenderMode.SDFAA,atlasSize,atlasSize,TMPro.AtlasPopulationMode.Dynamic,false);
            CheckEngineErrors();
            if (font == null) { diagnostics.Add("TMP_FONT_CREATION_FAILED: " + item.id); continue; }
            // An unused original font has no requested glyphs. TMP returns false for
            // an empty request; retain a native dynamic asset backed by that source.
            if (!string.IsNullOrEmpty(needed) && !font.TryAddCharacters(needed,out string missing)) {diagnostics.Add("TTF_GLYPHS_MISSING: " + missing);UnityEngine.Object.DestroyImmediate(font);continue;}
            font.atlasPopulationMode=string.IsNullOrEmpty(needed)?TMPro.AtlasPopulationMode.Dynamic:TMPro.AtlasPopulationMode.Static;
            font.fallbackFontAssetTable=new List<TMPro.TMP_FontAsset>();
            var path = !string.IsNullOrEmpty(item.fontAssetPath)?item.fontAssetPath:item.path.Substring(0,item.path.Length-4) + ".asset";
            if (File.Exists(path)) throw new InvalidOperationException("Font target exists: " + path);
            PublishNativeAsset(path,GeneratedAssetGuid("typeface",item.id),draft => {
                AssetDatabase.CreateAsset(font,draft);
                if (font.material != null) AssetDatabase.AddObjectToAsset(font.material,font);
                foreach (var atlas in font.atlasTextures)
                    if (atlas != null) AssetDatabase.AddObjectToAsset(atlas,font);
                EditorUtility.SetDirty(font);
                AssetDatabase.SaveAssetIfDirty(font);
            });
            fonts[item.id]=AssetDatabase.LoadAssetAtPath<TMPro.TMP_FontAsset>(path);
        }
        ImportBitmapFonts(plan.bitmapFonts,fonts,fontProgress,fontTotal);
        var fontFiles=fonts.Where(x=>x.Value).ToDictionary(x=>x.Key,x=>AssetDatabase.GetAssetPath(x.Value));
        // Additive preview scene preserves any previously open scene.
        NativeCheckpoint("hierarchy",0,plan.nodes.Length);
        var previous = SceneManager.GetActiveScene();priorScene=previous;
        bool ownedBatchUntitled=Application.isBatchMode && SceneManager.sceneCount==1 && string.IsNullOrEmpty(previous.path) && !previous.isDirty;
        // Only replace the clean startup scene of our dedicated batch process. Never save a user's scene.
        if(ownedBatchUntitled) {previous=default(Scene);priorScene=default(Scene);}
        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene,ownedBatchUntitled?NewSceneMode.Single:NewSceneMode.Additive);ownedScene=scene;
        string bootstrapGuid=GeneratedAssetGuid("bootstrap",BootstrapPath);
        StageNativeGuid(BootstrapPath,bootstrapGuid);
        if(!EditorSceneManager.SaveScene(scene,BootstrapPath))throw new InvalidOperationException("Isolated bootstrap scene save failed");
        VerifyNativeGuid(BootstrapPath,bootstrapGuid);
        var canvas = new GameObject("GreaRecoveryCandidate",typeof(RectTransform),typeof(Canvas),
            typeof(UnityEngine.UI.CanvasScaler),typeof(UnityEngine.UI.GraphicRaycaster));
        SceneManager.MoveGameObjectToScene(canvas,scene);
        canvas.layer=5;
        var cr = (RectTransform)canvas.transform;
        cr.pivot = Vector2.zero;
        canvas.GetComponent<Canvas>().renderMode = RenderMode.ScreenSpaceOverlay;
        var scaler = canvas.GetComponent<UnityEngine.UI.CanvasScaler>();
        scaler.uiScaleMode = UnityEngine.UI.CanvasScaler.ScaleMode.ScaleWithScreenSize;
        scaler.referenceResolution = new Vector2(plan.designSize[0],plan.designSize[1]);
        scaler.matchWidthOrHeight = .5f;
        var designRoot = new GameObject("DesignRoot",typeof(RectTransform));
        designRoot.transform.SetParent(canvas.transform,false);
        var designRect=(RectTransform)designRoot.transform;
        designRect.anchorMin=designRect.anchorMax=new Vector2(.5f,.5f);designRect.pivot=Vector2.zero;
        designRect.sizeDelta=new Vector2(plan.designSize[0],plan.designSize[1]);
        designRect.anchoredPosition=-designRect.sizeDelta*.5f;
        var nodeMap = new Dictionary<string, GameObject>();
        foreach (var node in plan.nodes)
            nodeMap.Add(node.sourceId,new GameObject(node.name,typeof(RectTransform)) {layer=5});
        var nodeSpecs = plan.nodes.ToDictionary(n=>n.sourceId);
        foreach (var node in plan.nodes)
        {
            var go = nodeMap[node.sourceId];
            var parent = node.parent != null && nodeMap.ContainsKey(node.parent) ? nodeMap[node.parent].transform : designRoot.transform;
            var rect = (RectTransform)go.transform;
            rect.SetParent(parent,false);
            var pr = parent as RectTransform;
            // Parent source data is authoritative even when that node is configured later.
            rect.anchorMin = rect.anchorMax = !string.IsNullOrEmpty(node.parent) && nodeSpecs.ContainsKey(node.parent)?
                new Vector2(nodeSpecs[node.parent].anchor[0],nodeSpecs[node.parent].anchor[1]):pr != null ? pr.pivot : Vector2.zero;
            rect.pivot = new Vector2(node.anchor[0],node.anchor[1]);
            rect.sizeDelta = new Vector2(node.size[0],node.size[1]);
            rect.anchoredPosition3D = new Vector3(node.position[0],node.position[1],node.position[2]);
            rect.localRotation = new Quaternion(node.rotation[0],node.rotation[1],node.rotation[2],node.rotation[3]);
            rect.localScale = new Vector3(node.scale[0],node.scale[1],node.scale[2]);
            go.SetActive(node.active);
            if (node.opacity != 255) {
                var opacity = go.AddComponent<CanvasGroup>();
                opacity.alpha = node.opacity / 255f;
            }
        }
        foreach (var node in plan.nodes)
            for (var i=0;i<node.children.Length;i++)
                if (nodeMap.ContainsKey(node.children[i])) nodeMap[node.children[i]].transform.SetSiblingIndex(i);
        ObserveStaticSpineRenderingUnitMapping(plan,nodeMap);
        int componentProgress=0;
        foreach (var spec in plan.components)
        {
            if(componentProgress++%128==0)NativeCheckpoint("components",componentProgress-1,plan.components.Length);
            if (!spec.convertible || !nodeMap.ContainsKey(spec.node)) {
                if (!HasSubstitute(spec)) diagnostics.Add("COMPONENT_NOT_IMPORTED: " + spec.sourceId + " " + spec.type); continue;
            }
            var go = nodeMap[spec.node]; var node = nodeSpecs[spec.node];
            var color = new Color(node.color[0]/255f,node.color[1]/255f,node.color[2]/255f,node.color[3]/255f);
            if (spec.type == "cc.Sprite")
            {
                var key = SpriteKey(spec);
                if (!string.IsNullOrEmpty(spec.spriteFrame) && !spriteMap.ContainsKey(key)) { diagnostics.Add("SPRITE_MISSING: " + spec.sourceId); continue; }
                if (go.GetComponent<UnityEngine.UI.Graphic>() != null) {
                    diagnostics.Add("MULTIPLE_GRAPHICS_ON_NODE: " + spec.sourceId); continue;
                }
                var image = go.AddComponent<UnityEngine.UI.Image>();
                go.AddComponent<Grea.CreatorSpriteMesh>();
                image.sprite = string.IsNullOrEmpty(spec.spriteFrame)?null:spriteMap[key]; image.color = color; image.raycastTarget = false;
                image.type = spec.mode == 1 ? UnityEngine.UI.Image.Type.Sliced : spec.mode==2 ? UnityEngine.UI.Image.Type.Tiled : UnityEngine.UI.Image.Type.Simple;
                if (spec.mode == 3) {
                    image.type = UnityEngine.UI.Image.Type.Filled;
                    if (spec.fillType == 2) {
                        image.fillMethod = UnityEngine.UI.Image.FillMethod.Radial360;
                        image.fillOrigin = (int)UnityEngine.UI.Image.Origin360.Top;
                        image.fillClockwise = spec.fillRange < 0;
                        image.fillAmount = Mathf.Abs(spec.fillRange);
                    } else {
                        image.fillMethod = spec.fillType == 1 ? UnityEngine.UI.Image.FillMethod.Vertical : UnityEngine.UI.Image.FillMethod.Horizontal;
                        image.fillOrigin = spec.fillType == 1 ? (int)UnityEngine.UI.Image.OriginVertical.Bottom : (int)UnityEngine.UI.Image.OriginHorizontal.Left;
                        image.fillAmount = spec.fillRange;
                    }
                }
                if (!string.IsNullOrEmpty(spec.spriteMaterialPath)) {
                    // A translated 2D effect; a shader this Unity version refuses leaves the default UI material.
                    var effect = AssetDatabase.LoadAssetAtPath<Material>(spec.spriteMaterialPath);
                    if (effect != null && effect.shader != null && !ShaderUtil.ShaderHasError(effect.shader)) image.material = effect;
                    else diagnostics.Add("SPRITE_EFFECT_UNAVAILABLE: " + spec.sourceId + " " + spec.spriteMaterialPath);
                }
                image.enabled = spec.enabled;
            }
            else if(spec.type=="cc.RichText") {
                if(!fonts.ContainsKey(spec.font))throw new InvalidOperationException("RICHTEXT_FONT_MISSING");
                var label=go.AddComponent<TMPro.TextMeshProUGUI>();label.font=fonts[spec.font];label.color=color;
                UnityStaticRichText.Apply(label,spec.staticRichText);
            }
            else if (spec.type == "cc.Label")
            {
                if (spec.font == null || !fonts.ContainsKey(spec.font)) {
                    diagnostics.Add("MATCHING_FONT_MISSING: " + spec.sourceId); continue;
                }
                if (go.GetComponent<UnityEngine.UI.Graphic>() != null) {
                    diagnostics.Add("MULTIPLE_GRAPHICS_ON_NODE: " + spec.sourceId); continue;
                }
                var label = go.AddComponent<TMPro.TextMeshProUGUI>();
                label.font = fonts[spec.font]; label.text = spec.text; label.fontSize = spec.fontSize;
                label.margin=spec.bitmapProbe==null?Vector4.zero:new Vector4(0,0,spec.bitmapProbe.inkRight-spec.bitmapProbe.advance,0);
                label.fontStyle = SourceFontStyles(spec);
                if(spec.bitmapLabel&&(spec.sourceBold||spec.italic||spec.underline)) {
                    var style=go.AddComponent<NativeStaticLabelStyle>();style.Target=label;
                    style.SourceBold=spec.sourceBold;style.SourceItalic=spec.italic;style.SourceUnderline=spec.underline;style.enabled=false;
                }
                label.characterSpacing=spec.fontSize>0?spec.spacing*100f/spec.fontSize:0;
                label.lineSpacing=spec.fontSize>0?(spec.lineHeight-fonts[spec.font].faceInfo.lineHeight*spec.fontSize/fonts[spec.font].faceInfo.pointSize)*100f/spec.fontSize:0;
                label.enableAutoSizing = false; label.richText = false; label.color = color;
                label.raycastTarget = false; label.enabled = spec.enabled;
                // Cocos RESIZE_HEIGHT always wraps to the node width, even when enableWrapText is false.
                label.textWrappingMode = spec.overflow == 3 || (spec.overflow != 0 && spec.wrap) ? TMPro.TextWrappingModes.Normal : TMPro.TextWrappingModes.NoWrap;
                var horizontal = new [] { TMPro.HorizontalAlignmentOptions.Left, TMPro.HorizontalAlignmentOptions.Center, TMPro.HorizontalAlignmentOptions.Right };
                var vertical = new [] { TMPro.VerticalAlignmentOptions.Top, TMPro.VerticalAlignmentOptions.Middle, TMPro.VerticalAlignmentOptions.Bottom };
                label.horizontalAlignment = horizontal[Mathf.Clamp(spec.horizontalAlign,0,2)];
                label.verticalAlignment = vertical[Mathf.Clamp(spec.verticalAlign,0,2)];
                ConfigureLabel(go,label,spec,plan.bitmapFonts.Any(f=>f.id==spec.font));
                ConfigureStaticTextLabel(plan,spec,label);
                if(!string.IsNullOrEmpty(spec.codeClassName))GreaRecoveryNumericCode.Bind(spec,label);
                diagnostics.Add("LABEL_LINE_METRICS_REQUIRE_REFERENCE: " + spec.sourceId);
            }
        }
        if(recoveredMaterial!=null) {
            var materialComponents=plan.materialBinding.spriteBindings.ToDictionary(b=>b.sourceId,b=> {
                var c=plan.components.Single(x=>x.sourceId==b.sourceId&&x.convertible);
                return (Component)nodeMap[c.node].GetComponent<UnityEngine.UI.Image>();
            });
            GreaRecoveryUnityMaterialBindings.Bind(plan.materialBinding,recoveredMaterial.asset,materialComponents);
        }
        var nativeControls=new Dictionary<string,Component>();
        foreach(var spec in plan.components.Where(c=>c.convertible)) {
            var go=nodeMap[spec.node];var rect=(RectTransform)go.transform;
            if(IsNativeControl(spec)) {
                // Native mode: the plan decided the UGUI/TMP component; see targets/native_controls.py.
                if(spec.nativeControl.kind=="animation") {
                    var nativeAnimator=ConfigureNativeAnimation(go,spec,diagnostics);if(nativeAnimator)nativeControls[spec.sourceId]=nativeAnimator;
                    continue;
                }
                var control=GreaNativeControls.Apply(spec.nativeControl,spec.enabled,go,nodeMap,spriteMap,diagnostics,spec.sourceId);
                if(control is UnityEngine.UI.Selectable scaled&&spec.nativeControl.transition==3&&!GreaNativeControls.ConfigureScaleTarget(spec.nativeControl,go,nodeMap,diagnostics,spec.sourceId))ConfigureScaleButton(go,scaled,spec);
                if(control!=null)nativeControls[spec.sourceId]=control;
                continue;
            }
            if(spec.behaviorBinding!=null&&!string.IsNullOrEmpty(spec.behaviorBinding.typeName))GreaRecoveryBehaviorBindings.Bind(spec.behaviorBinding,go,spec.enabled);
            else if(spec.type=="cc.Widget")ConfigureWidget(go,spec);
            else if(spec.type=="cc.BlockInputEvents") {
                var blocker=go.AddComponent<NativeInputBlocker>();
                blocker.enabled=spec.enabled;
            }
            else if(spec.type=="cc.Mask") {
                if(!HasStaticMaskBinding(plan,spec.sourceId)) {
                    var mask=go.AddComponent<UnityEngine.UI.RectMask2D>();mask.enabled=spec.enabled;
                }
            }
            else if(spec.type=="cc.Layout") {
                if(go.GetComponent<UnityEngine.UI.LayoutGroup>()!=null || go.GetComponent<UnityEngine.UI.ContentSizeFitter>()!=null)
                    throw new InvalidOperationException("Native layout conflict: "+spec.sourceId);
                if(spec.layoutType==1||spec.layoutType==2){ConfigureLinearLayout(go,spec);continue;}
                ConfigureNativeGrid(go,spec);
            }
            else if(spec.type=="cc.ScrollView") {
                var scroll=go.AddComponent<UnityEngine.UI.ScrollRect>();scroll.enabled=spec.enabled;
                scroll.content=(RectTransform)nodeMap[spec.content].transform;scroll.viewport=(RectTransform)scroll.content.parent;
                scroll.horizontal=spec.horizontal;scroll.vertical=spec.vertical;scroll.inertia=false;
            }
            else if(spec.type=="cc.ProgressBar") {
                var fill=(RectTransform)nodeMap[spec.barNode].transform;
                var image=fill.GetComponent<UnityEngine.UI.Image>();
                if(image==null || image.sprite==null || image.type!=UnityEngine.UI.Image.Type.Tiled || fill.parent!=rect ||
                    go.GetComponent<UnityEngine.UI.Selectable>()!=null ||
                    Mathf.Abs(fill.rect.width-spec.totalLength*spec.progress)>.01f)
                    throw new InvalidOperationException("Progress source geometry/component conflict: "+spec.sourceId);
                var slider=go.AddComponent<UnityEngine.UI.Slider>();
                slider.transition=UnityEngine.UI.Selectable.Transition.None;
                slider.navigation=new UnityEngine.UI.Navigation {mode=UnityEngine.UI.Navigation.Mode.None};
                slider.interactable=false;slider.fillRect=null;slider.handleRect=null;
                slider.minValue=0;slider.maxValue=1;slider.wholeNumbers=false;slider.normalizedValue=spec.progress;
                var driver=go.AddComponent<NativeHorizontalProgressFill>();
                driver.Configure(slider,fill,spec.totalLength);
                driver.enabled=spec.enabled;slider.enabled=spec.enabled;
            }
            else if(spec.type=="cc.Button") {
                var button=go.AddComponent<UnityEngine.UI.Button>();button.enabled=(spec.staticButtonBinding==null||!spec.staticButtonBinding.renderReady)&&spec.enabled;button.interactable=spec.interactable;
                button.targetGraphic=go.GetComponent<UnityEngine.UI.Graphic>();
                if(button.targetGraphic!=null)button.targetGraphic.raycastTarget=true;
                button.transition=UnityEngine.UI.Selectable.Transition.None;
                if(spec.transition==3&&spec.staticButtonBinding==null)ConfigureScaleButton(go,button,spec);
                // No callback stubs: actual source handlers remain in the handoff.
            }
            else if(spec.type=="cc.LabelOutline") {
                var label=go.GetComponent<TMPro.TextMeshProUGUI>();
                if(label==null) {diagnostics.Add("OUTLINE_LABEL_MISSING: "+spec.sourceId);continue;}
                if(spec.staticBitmapOutline) {
                    var style=go.GetComponent<NativeStaticLabelStyle>()??go.AddComponent<NativeStaticLabelStyle>();style.Target=label;
                    style.SourceOutlinePresent=true;style.SourceOutlineEnabled=spec.enabled;style.SourceOutlineWidth=spec.width;
                    style.SourceOutlineColor=new Color(spec.outlineColor[0]/255f,spec.outlineColor[1]/255f,spec.outlineColor[2]/255f,spec.outlineColor[3]/255f);
                    style.SourceOutlineComponentId=spec.sourceId;style.enabled=false;continue;
                }
                if(!spec.enabled) {
                    var retainedOutline=go.GetComponent<NativeStaticTextOutline>()??go.AddComponent<NativeStaticTextOutline>();
                    retainedOutline.enabled=false;
                    retainedOutline.ConfigurePaired(label,spec.width,new Color(spec.outlineColor[0]/255f,spec.outlineColor[1]/255f,spec.outlineColor[2]/255f,spec.outlineColor[3]/255f),spec.sourceId);
                    continue;
                }
                if(plan.bitmapFonts.Any(f=>fonts.ContainsKey(f.id) && fonts[f.id]==label.font))continue;
                if(plan.systemFontBinding!=null&&plan.systemFontBinding.labelBindings!=null&&plan.systemFontBinding.labelBindings.Length>0) {
                    var outlineColor=new Color(spec.outlineColor[0]/255f,spec.outlineColor[1]/255f,spec.outlineColor[2]/255f,spec.outlineColor[3]/255f);
                    var systemLabelId=SourceOutlineLabel(plan,spec.node);
                    if(systemLabelId!=null)UnitySystemFonts.ApplySourceOutline(label,plan.systemFontBinding,systemLabelId,spec.width,outlineColor);
                    else {
                        var sourceLabel=plan.components.Single(c=>c.node==spec.node&&(c.type=="cc.Label"||c.type=="cc.RichText"));
                        if(string.IsNullOrEmpty(sourceLabel.font)||!fonts.ContainsKey(sourceLabel.font)||label.font!=fonts[sourceLabel.font])
                            throw new InvalidOperationException("OUTLINE_EXPLICIT_FONT_IDENTITY_MISMATCH: "+spec.sourceId);
                        var outline=go.GetComponent<NativeStaticTextOutline>()??go.AddComponent<NativeStaticTextOutline>();
                        outline.ConfigurePaired(label,spec.width,outlineColor,sourceLabel.sourceId);
                    }
                    continue;
                }
                var nativeOutline=go.GetComponent<NativeStaticTextOutline>()??go.AddComponent<NativeStaticTextOutline>();
                nativeOutline.ConfigurePaired(label,spec.width,new Color(spec.outlineColor[0]/255f,spec.outlineColor[1]/255f,spec.outlineColor[2]/255f,spec.outlineColor[3]/255f),spec.sourceId);
            }
        }
        GreaNativeControls.JoinGroups(plan.components.Where(c=>c.convertible&&IsNativeControl(c)&&c.nativeControl.kind=="toggle")
            .Select(c=>new KeyValuePair<string,GreaNativeControls.Spec>(c.sourceId,c.nativeControl)),nativeControls);
        GreaNativeControls.JoinIndicators(plan.components.Where(c=>c.convertible&&IsNativeControl(c)&&c.nativeControl.kind=="pageView")
            .Select(c=>new KeyValuePair<string,GreaNativeControls.Spec>(c.sourceId,c.nativeControl)),nativeControls,nodeMap,diagnostics);
        foreach(var spec in plan.components.Where(c=>c.convertible&&IsNativeControl(c)&&c.persistentCalls!=null&&c.persistentCalls.Length>0))
            GreaNativeControls.BindPersistentCalls(nativeControls.TryGetValue(spec.sourceId,out var owner)?owner:null,spec.persistentCalls,nodeMap,diagnostics,spec.sourceId);
        foreach(var spec in plan.components.Where(c=>c.convertible&&c.type=="cc.Button"&&c.staticButtonBinding!=null&&c.staticButtonBinding.renderReady)) {
            var button=nodeMap[spec.node].GetComponent<UnityEngine.UI.Button>();
            var target=string.IsNullOrEmpty(spec.target)?nodeMap[spec.node]:nodeMap[spec.target];
            button.targetGraphic=target.GetComponent<UnityEngine.UI.Graphic>();
            CheckProjectedButton(spec, button, target);
            var retained=button.gameObject.AddComponent<NativeStaticButtonTarget>();
            retained.Target=target;retained.SourceEnabled=spec.staticButtonBinding.sourceEnabled;retained.SourceTransition=spec.transition;retained.SourceZoomScale=spec.zoomScale;retained.SourceDuration=spec.duration;retained.enabled=false;
            if(spec.transition==1&&button.targetGraphic==null&&plan.components.Any(c=>c.node==spec.target&&(c.type=="cc.Sprite"||c.type=="cc.Label"||c.type=="cc.RichText")))
                throw new InvalidOperationException("STATIC_BUTTON_TARGET_GRAPHIC_MISSING: "+spec.sourceId);
            var colors=button.colors;var s=spec.staticButtonBinding;
            colors.normalColor=ButtonColor(s.normalColor);colors.highlightedColor=ButtonColor(s.hoverColor);colors.selectedColor=colors.normalColor;
            colors.pressedColor=ButtonColor(s.pressedColor);colors.disabledColor=ButtonColor(s.disabledColor);colors.fadeDuration=spec.duration;colors.colorMultiplier=1;
            button.colors=colors;button.transition=spec.transition==1?UnityEngine.UI.Selectable.Transition.ColorTint:UnityEngine.UI.Selectable.Transition.None;
        }
        if(HasStaticToggles(plan)){
            var gaps=UnityStaticToggle.Create(plan.toggleBinding,id=>nodeMap.TryGetValue(id,out var n)?n:null,id=>StaticReference(plan,nodeMap,id));
            if(gaps.Length>0)throw new InvalidOperationException("STATIC_TOGGLE_BINDING_FAILED: "+string.Join(",",gaps));
        }
        if(plan.staticControlBindings!=null)CreateStaticControls(plan.staticControlBindings,nodeMap);
        if(plan.staticRetainedAssets!=null&&plan.staticRetainedAssets.schema=="grea-recovery-prefab-static-retained-assets/1")CreateStaticRetainedAssets(plan);
        CreateStaticProgress(plan,nodeMap);
        CreateStaticLayoutCompletion(plan,nodeMap);
        CreateStaticMasks(plan,nodeMap,spriteMap);
        CreateStaticSortIdentities(plan,nodeMap);
        CreateBitmapMissingGlyphs(plan,nodeMap,fonts);
        CreateStaticFields(plan,nodeMap);
        CreateSubstitutes(plan,nodeMap,nodeSpecs,spriteMap,diagnostics);
        PrepareStaticSpine(plan,nodeMap);
        PrepareStaticSpineRendering(plan,nodeMap);
        // A transparent input surface also occupies the node's single Graphic slot.
        // Choose it only after Mask and Spine have installed their real renderers.
        foreach(var spec in plan.components.Where(c=>c.convertible&&c.type=="cc.BlockInputEvents")) {
            var owner=nodeMap[spec.node];
            owner.GetComponent<NativeInputBlocker>().Configure(owner.GetComponent<UnityEngine.UI.Graphic>());
        }
        // Optional native renderers are created after the ordinary UI pass.
        foreach(var spec in plan.components.Where(c=>c.convertible&&c.type=="cc.Button"&&c.staticButtonBinding!=null&&c.staticButtonBinding.renderReady)) {
            var target=string.IsNullOrEmpty(spec.target)?nodeMap[spec.node]:nodeMap[spec.target];
            nodeMap[spec.node].GetComponent<UnityEngine.UI.Button>().targetGraphic=target.GetComponent<UnityEngine.UI.Graphic>();
        }
        PrepareOptionalSpriteOutline(plan.spriteOutlineBindingJson,plan,nodeMap,spriteMap);
        PrepareOptionalStaticTimeMaterials(plan.staticTimeMaterialsJson,plan,nodeMap,spriteMap);
        WarmNativeUiShaderVariants();
        var derivedLabels=Grea.NativeEditor.UnityDerivedLabels.Open();
        derivedLabels?.PrepareNodes(nodeMap);
        NativeCheckpoint("static-field-references",0,plan.components.Length);
        AssignStaticFields(plan,nodeMap);
        SettleNativeLayout(canvas);
        if (plan.galleryOnly)
        {
            var i=0;
            foreach (var item in plan.textures.Where(t=>!t.id.EndsWith("@original"))) {
                var go=new GameObject("AssetPreview_"+i,typeof(RectTransform),typeof(UnityEngine.UI.Image));
                var rect=(RectTransform)go.transform;rect.SetParent(designRoot.transform,false);
                rect.anchorMin=rect.anchorMax=Vector2.zero; rect.pivot=new Vector2(.5f,.5f);
                rect.anchoredPosition=new Vector2(120+(i%3)*230,1130-(i/3)*230);
                rect.sizeDelta=new Vector2(180,180);
                var image=go.GetComponent<UnityEngine.UI.Image>();image.sprite=spriteMap[item.id];
                image.type=item.border.Any(v=>v>0)?UnityEngine.UI.Image.Type.Sliced:UnityEngine.UI.Image.Type.Simple;
                image.preserveAspect=image.type==UnityEngine.UI.Image.Type.Simple;image.raycastTarget=false;i++;
            }
        }
        var numericCodeExercise=GreaRecoveryNumericCode.Exercise(plan.components,nodeMap);
        NativeCheckpoint("animations",0,plan.animations.Length);
        var motionReadback=BuildMotions(plan,nodeMap);
        if(plan.staticCompletionEnabled||plan.staticAnimationBindingsEnabled)AttachStaticAnimationBindings(plan,nodeMap,motionReadback,plan.staticAnimationEvidence,plan.staticAnimationComponentOrigins);
        var events=new GameObject("EventSystem",typeof(UnityEngine.EventSystems.EventSystem),typeof(UnityEngine.EventSystems.StandaloneInputModule));
        SceneManager.MoveGameObjectToScene(events,scene);
        var sourcePrefabResults=new List<SourcePrefabResult>();
        sourcePrefabReceipts.Clear();sourcePrefabReceiptAssets.Clear();
        prefabTemplateHashes=new Dictionary<string,string>();
        foreach(var spec in plan.sourcePrefabs ?? new SourcePrefabSpec[0]) {
            if(string.IsNullOrEmpty(spec.path) || !spec.path.StartsWith(Paths.sourcePrefabsRoot+"/",StringComparison.Ordinal) || spec.path.Contains(".."))
                throw new InvalidOperationException("Invalid source prefab path");
            EnsureNativeDirectory(Path.GetDirectoryName(spec.path));
        }
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
        // An import step can import a texture or font again, and what was loaded before is then another object for the same
        // file. What counts is the file that the saved reference names.
        var texturePaths=new Dictionary<string,string>();
        foreach(var texture in plan.textures)texturePaths[texture.id]=texture.path;
        bool ShowsTexture(Sprite shown,string id)=>shown&&AssetDatabase.GetAssetPath(shown)==texturePaths[id];
        bool ShowsFont(TMPro.TMP_FontAsset shown,string id)=>shown&&fontFiles.TryGetValue(id,out var file)&&file!=""&&AssetDatabase.GetAssetPath(shown)==file;
        // Reads each converted component back from its saved owner, a Prefab or a source scene.
        string[] ReadReferenceFailures(Dictionary<string,RectTransform> mapped,Dictionary<string,RectTransform> persistentMap,IEnumerable<ComponentSpec> owned) {
            var referenceFailures=new List<string>();
            foreach(var c in owned.Where(c=>c.convertible&&mapped.ContainsKey(c.node))) {
                var go=mapped[c.node].gameObject;bool valid=true;
                if(c.behaviorBinding!=null&&!string.IsNullOrEmpty(c.behaviorBinding.typeName))valid=GreaRecoveryBehaviorBindings.Read(c.behaviorBinding,go,c.enabled);
                else if(c.type=="cc.Sprite") {
                    var image=go.GetComponent<UnityEngine.UI.Image>();
                    valid=image!=null && image.TryGetComponent<Grea.CreatorSpriteMesh>(out _) && image.enabled==c.enabled &&
                        (string.IsNullOrEmpty(c.spriteFrame)?image.sprite==null:ShowsTexture(image.sprite,SpriteKey(c)));
                    if(recoveredMaterial!=null&&plan.materialBinding.spriteBindings.Any(b=>b.sourceId==c.sourceId))
                        valid=valid&&GreaRecoveryUnityMaterialBindings.ReadBound(plan.materialBinding,recoveredMaterial.asset,image);
                } else if(c.type=="cc.Label" || c.type=="cc.LabelOutline" || c.type=="cc.RichText") {
                    var label=go.GetComponent<TMPro.TextMeshProUGUI>();
                    valid=label!=null && (c.type=="cc.LabelOutline" || (ShowsFont(label.font,c.font)&&label.text==(c.type=="cc.RichText"&&c.staticRichText!=null?c.staticRichText.unityMarkup:c.text)));
                    if(c.type=="cc.LabelOutline"&&c.staticPresentationPolicy=="source-evidenced-native-renderer-v1") {
                        var expectedColor=new Color(c.outlineColor[0]/255f,c.outlineColor[1]/255f,c.outlineColor[2]/255f,c.outlineColor[3]/255f);
                        if(c.staticBitmapOutline) {
                            var style=go.GetComponent<NativeStaticLabelStyle>();
                            valid=valid&&style!=null&&!style.enabled&&style.Target==label&&style.SourceOutlinePresent&&style.SourceOutlineEnabled==c.enabled&&style.SourceOutlineComponentId==c.sourceId
                                &&Mathf.Abs(style.SourceOutlineWidth-c.width)<0.00001f&&style.SourceOutlineColor==expectedColor;
                        } else {
                            var outline=go.GetComponent<NativeStaticTextOutline>();
                            valid=valid&&outline!=null&&outline.Target==label&&outline.enabled==c.enabled&&Mathf.Abs(outline.SourceOutlineWidth-c.width)<0.00001f&&outline.SourceOutlineColor==expectedColor;
                        }
                    }
                    if(c.type=="cc.Label") {
                        valid=valid&&label.fontStyle==SourceFontStyles(c);
                        if(c.bitmapLabel&&(c.sourceBold||c.italic||c.underline)) {
                            var style=go.GetComponent<NativeStaticLabelStyle>();
                            valid=valid&&style!=null&&!style.enabled&&style.Target==label&&style.SourceBold==c.sourceBold&&style.SourceItalic==c.italic&&style.SourceUnderline==c.underline&&style.Policy=="cocos24-bitmap-styles-not-rendered-v1";
                        }
                    }
                } else if(IsNativeControl(c))valid=GreaNativeControls.Readback(c.nativeControl,go,c.enabled);
                else if(c.type=="cc.Button") {
                    var button=go.GetComponent<UnityEngine.UI.Button>();
                    if(c.staticButtonBinding!=null&&c.staticButtonBinding.renderReady) {
                        // Selectable.Awake fills a null targetGraphic from its
                        // own node, even when disabled. Check the authored
                        // null target on the saved asset plus its exact source
                        // target marker; no transition behavior is claimed.
                        var savedNode=persistentMap[c.node].gameObject;
                        valid=StaticButtonMatches(c,savedNode.GetComponent<UnityEngine.UI.Button>(),string.IsNullOrEmpty(c.target)?savedNode:persistentMap[c.target].gameObject)&&button!=null&&!button.enabled;
                    } else valid=button!=null&&button.targetGraphic==go.GetComponent<UnityEngine.UI.Graphic>();
                } else if(c.type=="cc.ScrollView") {
                    var scroll=go.GetComponent<UnityEngine.UI.ScrollRect>();
                    var contentSpec=plan.nodes.SingleOrDefault(node=>node.sourceId==c.content);
                    valid=scroll!=null&&scroll.enabled==c.enabled&&scroll.horizontal==c.horizontal&&scroll.vertical==c.vertical&&
                        mapped.ContainsKey(c.content)&&scroll.content==mapped[c.content]&&contentSpec!=null&&
                        !String.IsNullOrEmpty(contentSpec.parent)&&mapped.TryGetValue(contentSpec.parent,out var expectedViewport)&&scroll.viewport==expectedViewport;
                } else if(c.type=="cc.ProgressBar") {
                    var slider=go.GetComponent<UnityEngine.UI.Slider>();
                    var driver=go.GetComponent<NativeHorizontalProgressFill>();
                    valid=slider!=null&&driver!=null&&driver.Progress==slider&&mapped.ContainsKey(c.barNode)&&
                        driver.Fill==mapped[c.barNode]&&Mathf.Abs(driver.FullLength-c.totalLength)<.001f&&
                        Mathf.Abs(slider.normalizedValue-c.progress)<.0001f&&slider.fillRect==null&&slider.handleRect==null&&!slider.interactable;
                } else if(c.type=="cc.BlockInputEvents")valid=go.GetComponent<NativeInputBlocker>()!=null && go.GetComponent<NativeInputBlocker>().Surface!=null;
                else if(c.type=="cc.Mask") {
                    if(HasStaticMaskBinding(plan,c.sourceId)) {
                        var identity=go.GetComponent<Grea.StaticMaskSort.NativeStaticMaskIdentity>();
                        valid=go.GetComponent<UnityEngine.UI.Mask>()!=null&&identity!=null&&
                            identity.sourceId==c.sourceId&&identity.nativeId==c.nativeId;
                    } else valid=go.GetComponent<UnityEngine.UI.RectMask2D>()!=null;
                }
                else if(c.type=="cc.Layout")valid=go.GetComponent<UnityEngine.UI.LayoutGroup>()!=null;
                if(!valid)referenceFailures.Add(c.sourceId);
            }
            return referenceFailures.ToArray();
        }
        var savedPrefabs=new Dictionary<string,SavedPrefab>();
        foreach(var spec in plan.sourcePrefabs ?? new SourcePrefabSpec[0]) {
            var timer=System.Diagnostics.Stopwatch.StartNew();
            var owned=plan.ComponentsFor(spec);
            NativeCheckpoint("source-prefabs",savedPrefabs.Count,plan.sourcePrefabs.Length);
            if(!spec.path.StartsWith(Paths.sourcePrefabsRoot+"/",StringComparison.Ordinal) || spec.path.Contains("..") || File.Exists(spec.path))
                throw new InvalidOperationException("Invalid or existing source prefab path: "+spec.path);
            PrepareNativeInstances(plan,spec.sourceId,nodeMap,nodeSpecs);
            RefreshOptionalStaticMasksForPrefab(plan,spec,nodeMap,spriteMap);
            // Native instances copy template identities. Configure their exact
            // instance Animation bindings before assigning business references.
            if((plan.staticCompletionEnabled||plan.staticAnimationBindingsEnabled)&&owned.Any(c=>c.type=="cc.Animation"))
                AttachStaticAnimationBindings(plan,nodeMap,motionReadback,plan.staticAnimationEvidence,plan.staticAnimationComponentOrigins,owned);
            // The assignment owners are local, but reference resolution still sees the live global map.
            AssignStaticFields(plan,nodeMap,owned);
            BindAnimationPlayback(plan,nodeMap,nodeSpecs,spec.nodes);
            BindSourceRuntime(plan,nodeMap,nodeSpecs,spec.nodes);
            // References to components that exist only after the runtime binding (Spine, Animation).
            LinkRuntimeComponentReferences(plan,nodeMap,owned,null);
            long prepared=timer.ElapsedMilliseconds;
            derivedLabels?.ApplyPrefab(spec.sourceId,nodeMap);
            var liveRoot=nodeMap[spec.root];
            // Direct siblings under the fixed DesignRoot have no common layout controller.
            SettleNativeLayout(liveRoot.transform.parent==designRoot.transform?liveRoot:canvas);
            long settled=timer.ElapsedMilliseconds;
            if(plan.staticSortQueue!=null && plan.staticSortQueue.Length>0)CreateStaticSortForPrefab(plan,spec,nodeMap);
            var initialPrefabNodes=spec.nodes.Select(id=>DescribeNode(nodeSpecs[id],(RectTransform)nodeMap[id].transform)).ToArray();
            // SaveAsPrefabAsset serializes this subtree without modifying it.
            // A managed active Instantiate can run layout lifecycle callbacks
            // while the cloned hierarchy is still initializing.
            var sourcePrefab = SaveWithPrefabRootAnchor(plan.sourceProfile, (RectTransform)liveRoot.transform, () => {
                if (identitySeeds != null && identitySeeds.TryGetValue(spec.sourceId, out var seed))
                    return ReplayPrefabIdentity(plan, spec, seed, nodeMap, nodeSpecs, identityReceipts);
                StageNativeGuid(spec.path, spec.guid);
                var saved = SaveIdentityPrefab(liveRoot, spec.path);
                VerifyNativeGuid(spec.path, spec.guid);
                return saved;
            });
            var nativePrefabType=PrefabUtility.GetPrefabAssetType(sourcePrefab);
            bool rootVariant=(plan.prefabInstances??new PrefabInstanceSpec[0]).Any(p=>p.owner==spec.sourceId&&p.root==spec.root);
            if(nativePrefabType!=(rootVariant?PrefabAssetType.Variant:PrefabAssetType.Regular))throw new InvalidOperationException("Native Prefab/Variant type differs from source relationship");
            prefabTemplateHashes.Add(spec.sourceId,Hash(spec.path));
            savedPrefabs.Add(spec.sourceId,new SavedPrefab{type=nativePrefabType,initialNodes=initialPrefabNodes,
                prepared=prepared,settled=settled,savedAt=timer.ElapsedMilliseconds});
        }
        // A field can name a Prefab that is saved after its own, or one that names it back. All of them exist now.
        LinkSavedPrefabReferences(plan,nodeSpecs);
        foreach(var spec in plan.sourcePrefabs ?? new SourcePrefabSpec[0]) {
            var timer=System.Diagnostics.Stopwatch.StartNew();
            NativeCheckpoint("source-prefab-readback",sourcePrefabResults.Count,plan.sourcePrefabs.Length);
            var savedPrefab=savedPrefabs[spec.sourceId];
            var sourcePrefab=AssetDatabase.LoadAssetAtPath<GameObject>(spec.path);
            var contents=PrefabUtility.LoadPrefabContents(spec.path);GameObject uiContext=null;
            try {
                // A UI Prefab has no Canvas in LoadPrefabContents. Supply the
                // same declared preview context before measuring wrapped TMP
                // lines, without saving or changing the shared asset.
                uiContext=CreatePrefabUiContext(contents,plan);
                InitializeSavedStaticSpine(contents);
                int passes=SettleNativeLayout(contents);
                var transforms=contents.GetComponentsInChildren<Transform>(true);
                int missing=transforms.Sum(t=>GameObjectUtility.GetMonoBehavioursWithMissingScriptCount(t.gameObject));
                int generatedSortNodeCount=transforms.Count(IsWithinGeneratedSortProxy);
                int generatedTextSubmeshCount=transforms.Count(t=>!IsWithinGeneratedSortProxy(t)&&IsGeneratedTextSubmesh(t));
                int generatedSpineSubmeshCount=transforms.Count(t=>!IsWithinGeneratedSortProxy(t)&&IsGeneratedSpineSubmesh(t));
                int generatedTextStrokeCount=transforms.Count(t=>!IsWithinGeneratedSortProxy(t)&&NativeStaticTextOutline.IsGeneratedStroke(t));
                int generatedSourcePresentationCount=transforms.Count(t=>!IsWithinGeneratedSortProxy(t) && !IsGeneratedTextSubmesh(t) &&
                    !IsGeneratedSpineSubmesh(t) && !NativeStaticTextOutline.IsGeneratedStroke(t) && IsWithinSourceRuntimePresentation(t));
                int reopenedSourceNodeCount=transforms.Length-generatedTextSubmeshCount-generatedSpineSubmeshCount-generatedSortNodeCount-generatedTextStrokeCount-generatedSourcePresentationCount;
                if(reopenedSourceNodeCount!=spec.nodeCount || missing!=0) {
                    var treeDiagnostic=DescribeSourcePrefabReopenMismatch(spec,nodeSpecs,contents.transform,transforms);
                    throw new InvalidOperationException("Source prefab reopen mismatch: "+spec.sourceId+
                        ";transforms="+transforms.Length+";expectedSourceNodes="+spec.nodeCount+
                        ";observedSourceNodes="+reopenedSourceNodeCount+";generatedTextSubmesh="+generatedTextSubmeshCount+
                        ";generatedSpineSubmesh="+generatedSpineSubmeshCount+";generatedSort="+generatedSortNodeCount+";generatedTextStroke="+generatedTextStrokeCount+
                        ";generatedSourcePresentation="+generatedSourcePresentationCount+
                        ";missingScripts="+missing+";unclassifiedOrMissing="+treeDiagnostic);
                }
                var mapped=SavedNodeMap(plan.nodes,contents,spec,nodeSpecs);
                var persistentMap=SavedNodeMap(plan.nodes,sourcePrefab,spec,nodeSpecs);
                derivedLabels?.VerifyPrefab(spec.sourceId,persistentMap);
                BindOptionalStaticSpineReadbackOwnerContext(plan,spec.sourceId,
                    persistentMap.ToDictionary(x=>x.Key,x=>x.Value.gameObject),
                    mapped.ToDictionary(x=>x.Key,x=>x.Value.gameObject),uiContext);
                var referenceFailures=ReadReferenceFailures(mapped,persistentMap,plan.ComponentsFor(spec));
                ReadSavedStaticSpine(persistentMap.ToDictionary(x=>x.Key,x=>x.Value.gameObject),spec.sourceId);
                ReadSavedStaticTextMetrics(plan,persistentMap.ToDictionary(x=>x.Key,x=>x.Value.gameObject),mapped.ToDictionary(x=>x.Key,x=>x.Value.gameObject),spec.sourceId);
                ReadSavedStaticSpineRendering(plan,persistentMap.ToDictionary(x=>x.Key,x=>x.Value.gameObject),mapped.ToDictionary(x=>x.Key,x=>x.Value.gameObject),spec.sourceId);
                ReadSavedOptionalSpriteOutline(persistentMap.ToDictionary(x=>x.Key,x=>x.Value.gameObject),spec.sourceId);
                ReadSavedOptionalStaticTimeMaterials(persistentMap.ToDictionary(x=>x.Key,x=>x.Value.gameObject),spec.sourceId);
                var numericBindings=plan.ComponentsFor(spec).Where(c=>c.convertible&&!string.IsNullOrEmpty(c.codeClassName)&&persistentMap.ContainsKey(c.node)).Select(c=>GreaRecoveryNumericCode.Read(c,persistentMap[c.node].gameObject)).ToArray();
                var behaviorBindings=plan.ComponentsFor(spec).Where(c=>c.convertible&&c.behaviorBinding!=null&&!string.IsNullOrEmpty(c.behaviorBinding.typeName)&&persistentMap.ContainsKey(c.node)).Select(c=>GreaRecoveryBehaviorBindings.ReadPersistent(c.behaviorBinding,persistentMap[c.node].gameObject,c.sourceId,c.enabled)).ToArray();
                var sourceComponentRows=ReadSourceComponentCoverage(plan,persistentMap.ToDictionary(x=>x.Key,x=>x.Value.gameObject),new HashSet<string>(referenceFailures));
                sourcePrefabResults.Add(new SourcePrefabResult {components=sourceComponentRows,generatedSortNodeCount=generatedSortNodeCount,staticSortFields=plan.staticSortQueue==null||plan.staticSortQueue.Length==0?null:ReadStaticSortForPrefab(plan,spec,persistentMap.ToDictionary(x=>x.Key,x=>x.Value.gameObject),mapped.ToDictionary(x=>x.Key,x=>x.Value.gameObject)),bitmapMissingGlyphFields=ReadBitmapMissingGlyphs(plan,persistentMap.ToDictionary(x=>x.Key,x=>x.Value.gameObject),mapped.ToDictionary(x=>x.Key,x=>x.Value.gameObject),fonts),staticLayoutProbe=RunStaticLayoutPrefabProbe(plan,spec,contents),staticMaskFields=ReadStaticMasks(plan,mapped.ToDictionary(x=>x.Key,x=>x.Value.gameObject),persistentMap.ToDictionary(x=>x.Key,x=>x.Value.gameObject),spriteMap),staticLayoutFields=ReadStaticLayoutCompletion(plan,persistentMap.ToDictionary(x=>x.Key,x=>x.Value.gameObject)),toggleFields=ReadStaticToggles(plan,persistentMap.ToDictionary(x=>x.Key,x=>x.Value.gameObject)),prefabInstances=ReadNativeInstances(plan,mapped,spec.sourceId),numericCodeBindings=numericBindings,behaviorBindings=behaviorBindings,staticControlFields=plan.staticControlBindings==null?null:ReadStaticControls(plan.staticControlBindings.Where(x=>persistentMap.ContainsKey(x.node)).ToArray(),persistentMap.ToDictionary(x=>x.Key,x=>x.Value.gameObject)),staticAnimationFields=!(plan.staticCompletionEnabled||plan.staticAnimationBindingsEnabled)?null:ReadSavedStaticAnimationBindings(plan,persistentMap.ToDictionary(x=>x.Key,x=>x.Value.gameObject),motionReadback,plan.staticAnimationEvidence,plan.staticAnimationComponentOrigins),staticProgressFields=ReadStaticProgress(plan,persistentMap.ToDictionary(x=>x.Key,x=>x.Value.gameObject)),staticFieldBindings=ReadStaticFields(plan,persistentMap.ToDictionary(x=>x.Key,x=>x.Value.gameObject)),sourceId=spec.sourceId,path=spec.path,
                    nativePrefabType=savedPrefab.type.ToString(),nativeInitialNodes=savedPrefab.initialNodes,
                    guid=AssetDatabase.AssetPathToGUID(spec.path),nodeCount=reopenedSourceNodeCount,generatedTextStrokeCount=generatedTextStrokeCount,generatedTextSubmeshCount=generatedTextSubmeshCount,generatedSpineSubmeshCount=generatedSpineSubmeshCount,missingScripts=missing,
                    savedReloaded=true,geometryPhase="native-layout-settled-v1",layoutSettlePasses=passes,
                    nodes=spec.nodes.Select(id=>DescribeNode(nodeSpecs[id],mapped[id],sourceComponentRows,persistentMap[id].gameObject,true)).ToArray(),
                    referencesVerified=referenceFailures.Length==0,referenceFailures=referenceFailures});
                BindPhysicalNodeComponents(sourcePrefabResults[sourcePrefabResults.Count-1].nodes,sourceComponentRows);
                CaptureSourcePrefabPreview(sourcePrefab,spec,plan,sourcePrefabResults[sourcePrefabResults.Count-1]);
                // Preserve actual per-Prefab readback even if a later Prefab fails.
                // This is a partial receipt, never the final aggregate verdict.
                var measured=sourcePrefabResults[sourcePrefabResults.Count-1];
                measured.importPlanSha256=nativeProgress.planSha256;
                measured.sourceManifestSha256=plan.sourceManifestSha256;
                measured.prefabSha256=prefabTemplateHashes[spec.sourceId];
                measured.prefabMetaSha256=Hash(spec.path+".meta");
                measured.prepareMilliseconds=savedPrefab.prepared;
                measured.layoutMilliseconds=savedPrefab.settled-savedPrefab.prepared;
                measured.saveMilliseconds=savedPrefab.savedAt-savedPrefab.settled;
                measured.readbackMilliseconds=timer.ElapsedMilliseconds;
                var receiptPath="Analysis/Readback/Prefabs/"+AssetDatabase.AssetPathToGUID(spec.path)+".json";
                Directory.CreateDirectory(Path.GetDirectoryName(receiptPath));
                var pendingReceipt=receiptPath+".tmp";
                using(var receipt=new StreamWriter(new FileStream(pendingReceipt,FileMode.CreateNew,FileAccess.Write)))
                    receipt.Write(JsonUtility.ToJson(measured,true));
                File.Move(pendingReceipt,receiptPath);
                sourcePrefabReceipts.Add(receiptPath);
                sourcePrefabReceiptAssets.Add(spec.path);
            } finally {
                if(uiContext!=null){ReleasePrefabUiContext(uiContext);contents.transform.SetParent(null,false);UnityEngine.Object.DestroyImmediate(uiContext);}
                PrefabUtility.UnloadPrefabContents(contents);
            }
        }
        foreach(var owner in (plan.prefabInstances??new PrefabInstanceSpec[0]).Select(p=>p.owner).Distinct().Where(s=>!prefabTemplateHashes.ContainsKey(s)))
            PrepareNativeInstances(plan,owner,nodeMap,nodeSpecs);
        // Rebind all owners against the final node map after every template replacement.
        if(plan.staticCompletionEnabled||plan.staticAnimationBindingsEnabled)AttachStaticAnimationBindings(plan,nodeMap,motionReadback,plan.staticAnimationEvidence,plan.staticAnimationComponentOrigins);
        AssignStaticFields(plan,nodeMap);
        var view = canvas.AddComponent<ContentPreviewView>();
        SourceSceneResult launchScene=null;
        foreach(var sourceScene in plan.sourceScenes??Array.Empty<SourceSceneSpec>()) {
            BindAnimationPlayback(plan,nodeMap,nodeSpecs,sourceScene.nodes);
            BindSourceRuntime(plan,nodeMap,nodeSpecs,sourceScene.nodes);
            LinkRuntimeComponentReferences(plan,nodeMap,plan.ComponentsFor(sourceScene),null);
        }
        var sourceSceneResults=new List<SourcePrefabResult>();
        SaveSourceScenes(plan,nodeMap,(mapped,persistent)=>ReadReferenceFailures(mapped,persistent,plan.ComponentsOn(mapped.Keys)),ref launchScene,sourceSceneResults);
        if(!String.IsNullOrEmpty(plan.launchScene?.sourceId)&&launchScene==null)
            throw new InvalidOperationException("Source launch scene adapter missing");
        if(launchOnly) {
            if(launchScene==null)throw new InvalidOperationException("Configured launch scene is missing");
            NativeCheckpoint("source-scene",1,1);
            File.WriteAllText("Analysis/Readback/launch-scene-readback.json",JsonUtility.ToJson(launchScene,true));
            CloseOwnedScene();
            WriteNativeProgress("completed");
            return;
        }
        view.Images = canvas.GetComponentsInChildren<UnityEngine.UI.Image>(true);
        view.Labels = canvas.GetComponentsInChildren<TMPro.TextMeshProUGUI>(true).Where(label=>!NativeStaticTextOutline.IsGeneratedStroke(label.transform)).ToArray();
        view.Buttons = canvas.GetComponentsInChildren<UnityEngine.UI.Button>(true);
        SettleNativeLayout(canvas);
        var initialSceneNodes=plan.nodes.Select(n=>DescribeNode(n,(RectTransform)nodeMap[n.sourceId].transform)).ToArray();
        NativeCheckpoint("candidate-save",0,1);
        var prefab = PrefabUtility.SaveAsPrefabAsset(canvas,PrefabPath,out var success);
        if (!success || prefab == null) throw new InvalidOperationException("Native Prefab save failed");
        var candidatePrefabProofs=new PrefabInstanceResult[0];
        if((plan.prefabInstances??new PrefabInstanceSpec[0]).Any(p=>(p.mountedChildren??new PrefabMountedChildren[0]).Length>0||(p.mountedComponents??new PrefabMountedComponent[0]).Length>0)) {
            var candidateContents=PrefabUtility.LoadPrefabContents(PrefabPath);
            try {candidatePrefabProofs=ReadNativeInstances(plan,SavedNodeMap(plan.nodes,candidateContents),null,PrefabPath,true);}
            finally {PrefabUtility.UnloadPrefabContents(candidateContents);}
        }
        UnityEngine.Object.DestroyImmediate(canvas);
        var instance=(GameObject)PrefabUtility.InstantiatePrefab(prefab,scene);
        if (!EditorSceneManager.SaveScene(scene,ScenePath)) throw new InvalidOperationException("Native scene save failed");
        NativeCheckpoint("scene-reopen",0,1);
        if(ownedBatchUntitled) {
            // Opening the saved scene in Single mode normally closes/reloads the only owned scene.
            scene=EditorSceneManager.OpenScene(ScenePath,OpenSceneMode.Single);
        } else {
            if(!EditorSceneManager.CloseScene(scene,true))throw new InvalidOperationException("Owned scene close failed");
            scene=EditorSceneManager.OpenScene(ScenePath,OpenSceneMode.Additive);
        }
        ownedScene=scene;
        if(!scene.IsValid() || !scene.isLoaded)throw new InvalidOperationException("Saved scene reopen failed");
        instance=scene.GetRootGameObjects().FirstOrDefault(go=>go.GetComponent<ContentPreviewView>()!=null);
        if(instance==null)throw new InvalidOperationException("Reopened scene has no serialized candidate view");
        InitializeSavedStaticSpine(instance);
        SettleNativeLayout(instance);
        if(!EditorSceneManager.SaveScene(scene,ScenePath))throw new InvalidOperationException("Settled native scene save failed");
        NativeCheckpoint("scene-reopen",1,1);
        NativeCheckpoint("native-readback",0,1);
        var gallery=plan.galleryOnly?ReadSavedGallery(plan,instance):new GalleryResult[0];
        var savedNodeMap=plan.galleryOnly?new Dictionary<string,RectTransform>():SavedNodeMap(plan.nodes,instance);
        foreach(var result in sourcePrefabResults)BindPhysicalNodeComponents(result.nodes,result.components);
        var sourceComponents=sourcePrefabResults.Concat(sourceSceneResults).SelectMany(x=>x.components??Array.Empty<SourceComponentCoverage>()).ToArray();
        // The independently saved source Prefabs and aggregate Candidate asset
        // are separate clones. Observe scene logical roles independently; do
        // not invent an asset correspondence between those two save operations.
        var sceneComponents=ReadSourceComponentCoverage(plan,savedNodeMap.ToDictionary(x=>x.Key,x=>x.Value.gameObject),new HashSet<string>(),true);
        var readback = new Readback {
            launchScene=launchScene,sourceScenes=sourceSceneResults.ToArray(),
            components=sourceComponents,staticPresentationValidation=ReadSourcePresentationCoverage(plan,sourceComponents),
            sceneComponents=sceneComponents,sceneComponentContract="grea-recovery-unity-saved-scene-components/1",sceneComponentPhase="saved-scene-reopened",
            importPlanSha256=Hash(Paths.plan),sourceManifestSha256=plan.sourceManifestSha256,
            materialBinding=recoveredMaterial==null?null:recoveredMaterial.readback,
            prefabInstances=ReadNativeInstances(plan,savedNodeMap,null,PrefabPath),candidatePrefabInstances=candidatePrefabProofs,
            nativeScope=plan.galleryOnly?"resources-and-gallery-only":"source-node-subset",sourceGraphVerification=plan.galleryOnly?"not_run":"saved-source-node-subset",gallery=gallery,
            numericCodeExercise=numericCodeExercise,numericCodeBindings=plan.components.Where(c=>c.convertible&&!string.IsNullOrEmpty(c.codeClassName)).Select(c=>GreaRecoveryNumericCode.Read(c,savedNodeMap[c.node].gameObject)).ToArray(),
            sourcePrefabs=sourcePrefabResults.ToArray(),tmpResources=tmpResourceResult,sceneReopened=true,
            jsonAssets=plan.assets.Where(a=>a.kind=="cc.JsonAsset").Select(a=> {
                var text=AssetDatabase.LoadAssetAtPath<TextAsset>(a.path);
                if(text==null)throw new InvalidOperationException("JsonAsset TextAsset import failed: "+a.id);
                using(var hash=System.Security.Cryptography.SHA256.Create())return new JsonResult {id=a.id,guid=AssetDatabase.AssetPathToGUID(a.path),
                    textSha256=BitConverter.ToString(hash.ComputeHash(System.Text.Encoding.UTF8.GetBytes(text.text))).Replace("-","").ToLowerInvariant()};
            }).ToArray(),
            dynamicUiProbes=ProbeDynamicUi(plan,instance),nativeInitialNodes=initialSceneNodes,status=diagnostics.Count==0?"imported":"partial",unityVersion=Application.unityVersion,
            prefabGuid=AssetDatabase.AssetPathToGUID(PrefabPath),sceneGuid=AssetDatabase.AssetPathToGUID(ScenePath),
            staticRetainedAssetReadback=plan.staticRetainedAssets==null||plan.staticRetainedAssets.schema!="grea-recovery-prefab-static-retained-assets/1"?null:ReadStaticRetainedAssets(plan),animations=motionReadback,spriteCount=spriteMap.Count,nodeCount=nodeMap.Count,
            missingScripts=instance.GetComponentsInChildren<Transform>(true).Sum(t=>GameObjectUtility.GetMonoBehavioursWithMissingScriptCount(t.gameObject)),
            diagnostics=diagnostics.ToArray(),
            nodes=plan.nodes.Select(n=>{
                // Resolve the reloaded scene once by sibling-index paths, independent of names.
                var target=savedNodeMap[n.sourceId];
                return DescribeNode(n,target,sceneComponents,null,true);
            }).ToArray(),
            fonts=fonts.Select(pair=>new FontResult { id=pair.Key,guid=AssetDatabase.AssetPathToGUID(AssetDatabase.GetAssetPath(pair.Value)),
                atlasGuid=pair.Value.atlasTextures.Length>0 && pair.Value.atlasTextures[0]!=null?AssetDatabase.AssetPathToGUID(AssetDatabase.GetAssetPath(pair.Value.atlasTextures[0])):"",
                materialAtlasGuid=pair.Value.material!=null && pair.Value.material.mainTexture!=null?AssetDatabase.AssetPathToGUID(AssetDatabase.GetAssetPath(pair.Value.material.mainTexture)):"",
                glyphCount=pair.Value.glyphTable.Count,characterCount=pair.Value.characterTable.Count,
                pointSize=pair.Value.faceInfo.pointSize,lineHeight=pair.Value.faceInfo.lineHeight }).ToArray(),
            labels=plan.components.Where(c=>c.convertible && c.type=="cc.Label").Select(c=>
                ReadSavedLabel(c,savedNodeMap[c.node],plan.bitmapFonts.Any(f=>f.id==c.font))).ToArray(),
            sprites=plan.textures.Select(t=>{
                var s=spriteMap[t.id];AssetDatabase.TryGetGUIDAndLocalFileIdentifier(s,out string g,out long id);
                var textureImporter=AssetImporter.GetAtPath(t.path) as TextureImporter;
                if(textureImporter==null||textureImporter.alphaSource!=TextureImporterAlphaSource.FromInput)throw new InvalidOperationException("SOURCE_TEXTURE_ALPHA_NOT_PRESERVED: "+t.id);
                return new SpriteResult {id=t.id,guid=g,fileId=id,alphaSource=textureImporter.alphaSource.ToString(),size=new[]{s.rect.width,s.rect.height},
                    border=new[]{s.border.x,s.border.y,s.border.z,s.border.w}};
            }).ToArray()
        };
        BindPhysicalNodeComponents(readback.nodes,sceneComponents);
        var savedView=instance.GetComponent<ContentPreviewView>();
        readback.viewReferences=plan.components.Where(c=>c.convertible && new[]{"cc.Sprite","cc.Label","cc.Button"}.Contains(c.type)).Select(c=> {
            var node=savedNodeMap[c.node];
            Component component=null;string field;int index;
            if(c.type=="cc.Sprite") {component=node.GetComponent<UnityEngine.UI.Image>();field="Images";index=Array.IndexOf(savedView.Images,component as UnityEngine.UI.Image);}
            else if(c.type=="cc.Label") {component=node.GetComponent<TMPro.TextMeshProUGUI>();field="Labels";index=Array.IndexOf(savedView.Labels,component as TMPro.TextMeshProUGUI);}
            else {component=node.GetComponent<UnityEngine.UI.Button>();field="Buttons";index=Array.IndexOf(savedView.Buttons,component as UnityEngine.UI.Button);}
            var source=component!=null?PrefabUtility.GetCorrespondingObjectFromSource(component):null;
            long fileId=0;if(source!=null)AssetDatabase.TryGetGUIDAndLocalFileIdentifier(source,out string ignoredGuid,out fileId);
            return new ViewReference {sourceId=c.sourceId,field=field,index=index,prefabFileId=fileId,bound=component!=null && index>=0};
        }).ToArray();
        readback.editableRoundtrip=CheckEditableClone();
        WritePrefabIdentityReplay(identitySeed, identityReceipts);
        readback.colorSpace=QualitySettings.activeColorSpace.ToString();
        try {
            var preview="Analysis/Readback/native-page.png";
            Capture(instance.GetComponent<Canvas>(),scene,(int)plan.designSize[0],(int)plan.designSize[1],preview);
            readback.previewPath=preview;readback.previewSha256=Hash(preview);
        }
        catch(Exception exception) {readback.previewError=exception.Message;}
        if (!EditorSceneManager.SaveScene(scene,ScenePath)) throw new InvalidOperationException("Scene save after native preview failed");
        Directory.CreateDirectory("Analysis/Readback");
        WriteAggregateReadback("Analysis/Readback/source-prefabs-readback.json",readback);
        readback.staticPreviews=BuildStaticPreviews(plan);
        readback.staticPreview=readback.staticPreviews.LastOrDefault();
        WriteOptionalStaticSpineOwnerContextLifecycleEvidence();
        derivedLabels?.Finish();
        MaterializeNativeAssetFields();
        // The files are listed as the import leaves them, after its last step that saves a Prefab.
        readback.nativeFiles = Paths.nativeRoots.Where(Directory.Exists).SelectMany(folder=>Directory.GetFiles(folder,"*",SearchOption.AllDirectories))
            .Concat(Paths.metaRoots.Where(Directory.Exists).SelectMany(folder=>Directory.GetFiles(folder,"*.meta",SearchOption.AllDirectories)))
            .Distinct(StringComparer.Ordinal)
            .OrderBy(path=>path,StringComparer.Ordinal).Select(path=>new FileResult {
                path=path.Replace('\\','/'), sha256=Hash(path)
            }).ToArray();
        Directory.CreateDirectory("Analysis/Readback");
        var spineAuxiliaryFiles=new List<string>();
        if(File.Exists("Analysis/Readback/spine-static-continuation.json"))spineAuxiliaryFiles.Add("Analysis/Readback/spine-static-continuation.json");
        if(Directory.Exists("Analysis/Readback/SpineRendering"))spineAuxiliaryFiles.AddRange(Directory.GetFiles("Analysis/Readback/SpineRendering","*.json").Where(path=>Path.GetFileName(path)!="prepare.json"));
        readback.staticSpineReadbackFiles=spineAuxiliaryFiles.OrderBy(path=>path,StringComparer.Ordinal).Select(path=>new FileResult{path=path.Replace('\\','/'),sha256=Hash(path)}).ToArray();
        readback.staticTextReadbackFiles=Directory.Exists("Analysis/Readback/TextMetrics")?Directory.GetFiles("Analysis/Readback/TextMetrics","*.json").OrderBy(path=>path,StringComparer.Ordinal).Select(path=>new FileResult{path=path.Replace('\\','/'),sha256=Hash(path)}).ToArray():new FileResult[0];
        readback.staticMaskReadbackFiles=Directory.Exists("Analysis/Readback/MaskClipping")?Directory.GetFiles("Analysis/Readback/MaskClipping").Where(path=>path.EndsWith(".json",StringComparison.Ordinal)||path.EndsWith(".png",StringComparison.Ordinal)).OrderBy(path=>path,StringComparer.Ordinal).Select(path=>new FileResult{path=path.Replace('\\','/'),sha256=Hash(path)}).ToArray():new FileResult[0];
        StampButtonMaterialProjection(readback);
        RefreshPrefabReceiptHashes();
        // The same step saves the source scenes once more.
        foreach(var saved in readback.sourceScenes??Array.Empty<SourcePrefabResult>())saved.prefabSha256=Hash(saved.path);
        if(!String.IsNullOrEmpty(readback.launchScene?.path))readback.launchScene.sha256=Hash(readback.launchScene.path);
        WriteAggregateReadback("Analysis/Readback/editor-readback.json",readback);
        nativeProgress.phase="complete";nativeProgress.processed=1;nativeProgress.total=1;WriteNativeProgress(readback.status=="imported"?"completed":"completed_partial");
        Debug.Log("GreaRecovery native import: "+readback.status+"; readback Analysis/Readback/editor-readback.json");
        if (previous.IsValid()) SceneManager.SetActiveScene(previous);
        if(!Application.isBatchMode&&plan.previewState!=null&&!string.IsNullOrEmpty(plan.previewState.stateSha256))EditorApplication.delayCall+=OpenStaticPreview;
        // Keep the candidate scene open for editing; no global SaveAssets, no other scenes saved.
    }
    // Saved Prefab receipts, in import order; the aggregate embeds them instead of serializing the rows again.
    static readonly List<string> sourcePrefabReceipts=new List<string>();
    static readonly List<string> sourcePrefabReceiptAssets=new List<string>();
    // Fixed-asset adoption saves Prefabs after their receipts; the receipt pins the Prefab as it is left.
    static void RefreshPrefabReceiptHashes() {
        for(int i=0;i<sourcePrefabReceipts.Count;i++) {
            var receiptPath=sourcePrefabReceipts[i];var text=File.ReadAllText(receiptPath);
            var pinned=Regex.Match(text,"\"prefabSha256\": \"([0-9a-f]{64})\"");
            if(!pinned.Success)throw new InvalidOperationException("Prefab receipt has no Prefab hash: "+receiptPath);
            var current=Hash(sourcePrefabReceiptAssets[i]);
            if(pinned.Groups[1].Value==current)continue;
            var pending=receiptPath+".tmp";
            File.WriteAllText(pending,text.Substring(0,pinned.Groups[1].Index)+current+text.Substring(pinned.Groups[1].Index+64));
            File.Delete(receiptPath);File.Move(pending,receiptPath);
        }
    }
    // A whole-package aggregate can exceed the largest string .NET can hold, so it is written as a stream: the
    // other fields as JsonUtility writes them, and each Prefab row copied from its receipt with the same indentation.
    static void WriteAggregateReadback(string path,Readback readback) {
        var rows=readback.sourcePrefabs;
        if(rows!=null&&rows.Length!=sourcePrefabReceipts.Count)throw new InvalidOperationException("Prefab receipts and readback rows differ");
        string json;
        readback.sourcePrefabs=new SourcePrefabResult[0];
        try {json=JsonUtility.ToJson(readback,true);} finally {readback.sourcePrefabs=rows;}
        const string empty="\"sourcePrefabs\": []";
        int at=json.IndexOf(empty,StringComparison.Ordinal);
        if(at<0||json.IndexOf(empty,at+1,StringComparison.Ordinal)>=0)throw new InvalidOperationException("Aggregate readback layout changed");
        var pending=path+".tmp";
        using(var writer=new StreamWriter(pending,false,new System.Text.UTF8Encoding(false))) {
            writer.Write(json.Substring(0,at));
            if(rows==null||rows.Length==0) writer.Write(empty);
            else {
                writer.Write("\"sourcePrefabs\": [");
                for(int i=0;i<sourcePrefabReceipts.Count;i++) {
                    writer.Write(i==0?"\n        ":",\n        ");
                    writer.Write(File.ReadAllText(sourcePrefabReceipts[i]).Replace("\n","\n        "));
                }
                writer.Write("\n    ]");
            }
            writer.Write(json.Substring(at+empty.Length));
        }
        if(File.Exists(path))File.Delete(path);
        File.Move(pending,path);
    }
    sealed class SavedPrefab { public PrefabAssetType type; public NodeResult[] initialNodes; public long prepared,settled,savedAt; }
    // Assign again, on the saved Prefabs, the fields that name another source Prefab, and save what changed.
    static void LinkSavedPrefabReferences(Plan plan,Dictionary<string,NodeSpec> nodeSpecs) {
        var targets=new HashSet<string>((plan.sourcePrefabs??Array.Empty<SourcePrefabSpec>()).Select(x=>x.sourceId));
        bool Names(UnityStaticFields.FieldSpec field)=>field.refValue!=null&&targets.Contains(field.refValue)||
            (field.refValues??Array.Empty<string>()).Any(targets.Contains)||
            (field.recordValues??Array.Empty<UnityStaticFields.RecordValueSpec>()).Any(row=>
                (row.fields??Array.Empty<UnityStaticFields.RecordFieldValueSpec>()).Any(leaf=>leaf.refValue!=null&&targets.Contains(leaf.refValue)));
        foreach(var spec in plan.sourcePrefabs??Array.Empty<SourcePrefabSpec>()) {
            var owners=plan.ComponentsFor(spec).Where(c=>c.staticFieldBinding?.fields!=null&&!String.IsNullOrEmpty(c.staticFieldBinding.typeName)&&
                c.staticFieldBinding.fields.Any(f=>f!=null&&Names(f))).ToArray();
            if(owners.Length==0)continue;
            var root=AssetDatabase.LoadAssetAtPath<GameObject>(spec.path);
            var nodes=SavedNodeMap(plan.nodes,root,spec,nodeSpecs).ToDictionary(x=>x.Key,x=>x.Value.gameObject);
            bool changed=false;
            foreach(var c in owners) {
                var component=StaticComponent(plan,c,nodes[c.node]);
                if(component==null)continue;
                var before=EditorJsonUtility.ToJson(component);
                UnityStaticFields.Assign(c.staticFieldBinding,component,id=>StaticReference(plan,nodes,id));
                if(EditorJsonUtility.ToJson(component)==before)continue;
                EditorUtility.SetDirty(component);changed=true;
            }
            if(!changed)continue;
            PrefabUtility.SavePrefabAsset(root,out bool saved);
            if(!saved)throw new InvalidOperationException("Source prefab references could not be saved: "+spec.path);
            prefabTemplateHashes[spec.sourceId]=Hash(spec.path);
        }
    }
    static bool CheckEditableClone() {
        var path=Paths.editableProbe;
        if(!AssetDatabase.CopyAsset(PrefabPath,path))throw new InvalidOperationException("Native editable probe copy failed");
        var contents=PrefabUtility.LoadPrefabContents(path);var original=contents.transform.GetChild(0).name;
        try {
            contents.transform.GetChild(0).name=original+"__EditProbe";
            PrefabUtility.SaveAsPrefabAsset(contents,path,out bool saved);
            if(!saved)throw new InvalidOperationException("Native edit/save probe failed");
        }
        finally {PrefabUtility.UnloadPrefabContents(contents);}
        contents=PrefabUtility.LoadPrefabContents(path);
        try {
            bool persisted=contents.transform.GetChild(0).name==original+"__EditProbe";
            contents.transform.GetChild(0).name=original;
            PrefabUtility.SaveAsPrefabAsset(contents,path,out bool saved);
            return persisted && saved && contents.GetComponent<ContentPreviewView>()!=null;
        }
        finally {PrefabUtility.UnloadPrefabContents(contents);}
    }
    static string SpriteKey(ComponentSpec spec) {
        return spec.spriteFrame + (spec.trim || spec.untrimmedGeometryPolicy == "creator24-packed-frame-insets" ? "" : "@original");
    }
    static GameObject SaveWithPrefabRootAnchor(string sourceProfile, RectTransform root, Func<GameObject> save) {
        if (!IsCreator24Ui(sourceProfile)) return save();
        var anchorMin = root.anchorMin;
        var anchorMax = root.anchorMax;
        var position = root.anchoredPosition3D;
        // Creator 2.4 CCNode stores parent-relative translation in _trs.
        // DesignRoot's corner is a build context. A standalone asset has no
        // parent, so use the default Creator parent pivot for its fixed anchors.
        // Stretched axes follow the parent's size, not its origin: keep them.
        var min = anchorMin; var max = anchorMax;
        if (min.x == max.x) min.x = max.x = .5f;
        if (min.y == max.y) min.y = max.y = .5f;
        SetPrefabRootAnchor(root, min, max, position);
        try { return save(); }
        finally { SetPrefabRootAnchor(root, anchorMin, anchorMax, position); }
    }
    static bool IsCreator24Ui(string sourceProfile) {
        return sourceProfile == "cocos-2.4.15-bundle" || sourceProfile == "cocos-2.4.15-project";
    }
    static void SetPrefabRootAnchor(RectTransform root, Vector2 min, Vector2 max, Vector3 position) {
        root.anchorMin = min;
        root.anchorMax = max;
        root.anchoredPosition3D = position;
        if (PrefabUtility.IsPartOfPrefabInstance(root)) PrefabUtility.RecordPrefabInstancePropertyModifications(root);
    }

    static void CaptureSourcePrefabPreview(GameObject prefab,SourcePrefabSpec spec,Plan plan,SourcePrefabResult result) {
        // A separate throwaway scene prevents other windows from covering this
        // diagnostic image. Only root visibility is overridden and disclosed;
        // no source child state, transform, script or asset is repaired here.
        Scene probe=default(Scene);
        result.isolatedPreviewScope="isolated-clone-root-active-source-child-state-no-business-execution";
        try {
            probe=EditorSceneManager.NewPreviewScene();
            var context=new GameObject("OwnedIsolatedPrefabPreview",typeof(RectTransform),typeof(Canvas));
            SceneManager.MoveGameObjectToScene(context,probe);
            var canvas=context.GetComponent<Canvas>();canvas.renderMode=RenderMode.WorldSpace;
            ((RectTransform)context.transform).sizeDelta=new Vector2(plan.designSize[0],plan.designSize[1]);
            var clone=UnityEngine.Object.Instantiate(prefab,context.transform,false);
            clone.SetActive(true);InitializeSavedStaticSpine(clone);SettleNativeLayout(context);
            var path="Analysis/Readback/Prefabs/"+AssetDatabase.AssetPathToGUID(spec.path)+".png";
            Capture(canvas,probe,(int)plan.designSize[0],(int)plan.designSize[1],path);
            result.isolatedPreviewPath=path;result.isolatedPreviewSha256=Hash(path);
            // Keep the authored viewport as evidence. Fit a second camera to
            // rendered geometry for fragments normally positioned by a host.
            SettleNativeLayout(context);
            Bounds? visible=null;
            foreach(var graphic in clone.GetComponentsInChildren<UnityEngine.UI.Graphic>()) {
                if(!graphic.isActiveAndEnabled || graphic.canvasRenderer.GetInheritedAlpha()<=0 || graphic.color.a<=0)continue;
                var mesh=graphic.canvasRenderer.GetMesh();
                if(mesh==null || mesh.vertexCount==0)continue;
                var bounds=mesh.bounds;
                foreach(var x in new[]{bounds.min.x,bounds.max.x})
                    foreach(var y in new[]{bounds.min.y,bounds.max.y}) {
                        var point=graphic.transform.TransformPoint(new Vector3(x,y,bounds.center.z));
                        var total=visible??new Bounds(point,Vector3.zero);total.Encapsulate(point);visible=total;
                    }
            }
            if(visible.HasValue && visible.Value.size.sqrMagnitude>0) {
                var framed=Path.ChangeExtension(path,null)+"-framed.png";
                Capture(canvas,probe,(int)plan.designSize[0],(int)plan.designSize[1],framed,false,visible);
                result.framedPreviewPath=framed;result.framedPreviewSha256=Hash(framed);
            }
        } catch(Exception error) {result.isolatedPreviewError=error.Message;}
        finally {if(probe.IsValid())EditorSceneManager.ClosePreviewScene(probe);}
    }
    static void Capture(Canvas canvas,Scene scene,int width,int height,string output,bool preserveWorldSpace=false,Bounds? framing=null) {
        if(SystemInfo.graphicsDeviceType==UnityEngine.Rendering.GraphicsDeviceType.Null)
            throw new InvalidOperationException("Native preview unavailable: Null graphics device; rerun native-import with --render-preview");
        var cameraObject=new GameObject("GreaRecoveryPreviewCamera",typeof(Camera));SceneManager.MoveGameObjectToScene(cameraObject,scene);
        var camera=cameraObject.GetComponent<Camera>();camera.scene=scene;camera.enabled=false;camera.orthographic=true;camera.orthographicSize=height*.5f;
        camera.cullingMask=1<<5;camera.clearFlags=CameraClearFlags.SolidColor;camera.backgroundColor=new Color(.1f,.11f,.13f,1);
        camera.transform.position=new Vector3(0,0,-10);camera.nearClipPlane=.1f;camera.farClipPlane=100;
        var target=new RenderTexture(width,height,24,RenderTextureFormat.ARGB32);target.Create();camera.targetTexture=target;
        var previousMode=canvas.renderMode;var previousCamera=canvas.worldCamera;var previousDistance=canvas.planeDistance;
        var previousActive=RenderTexture.active;Texture2D image=null;
        try {
            foreach(var transform in canvas.GetComponentsInChildren<Transform>(true))transform.gameObject.layer=5;
            if(framing.HasValue) {
                var bounds=framing.Value;
                camera.orthographicSize=Mathf.Max(.01f,Mathf.Max(bounds.extents.y,bounds.extents.x*height/width)*1.08f);
                camera.transform.position=new Vector3(bounds.center.x,bounds.center.y,bounds.min.z-10);
                camera.farClipPlane=Mathf.Max(100,bounds.size.z+20);
            } else if(preserveWorldSpace) {
                if(previousMode!=RenderMode.WorldSpace||previousCamera==null)throw new InvalidOperationException("STATIC_PREVIEW_CAMERA_CONTEXT_MISSING");
                camera.transform.position=previousCamera.transform.position;
            } else {canvas.renderMode=RenderMode.ScreenSpaceCamera;canvas.planeDistance=1;}
            canvas.worldCamera=camera;
            Canvas.ForceUpdateCanvases();
            // Canvas rebuild may replace SDK RawImage meshes in a normal saved
            // scene as well as a preview scene. Preserve the initialized pose.
            FinalizePreviewSpineMeshes(canvas);
            camera.Render();RenderTexture.active=target;
            image=new Texture2D(width,height,TextureFormat.RGBA32,false);
            image.ReadPixels(new Rect(0,0,width,height),0,0);image.Apply();
            Directory.CreateDirectory(Path.GetDirectoryName(output));File.WriteAllBytes(output,image.EncodeToPNG());
        }
        finally {
            canvas.renderMode=previousMode;canvas.worldCamera=previousCamera;canvas.planeDistance=previousDistance;
            RenderTexture.active=previousActive;camera.targetTexture=null;
            target.Release();UnityEngine.Object.DestroyImmediate(target);UnityEngine.Object.DestroyImmediate(cameraObject);
            if(image!=null)UnityEngine.Object.DestroyImmediate(image);
            Canvas.ForceUpdateCanvases();
        }
    }
    // JsonUtility fills absent serializable fields with empty instances, so the kind marks a native-mode control.
    static bool IsNativeControl(ComponentSpec spec)=>spec.nativeControl!=null&&!string.IsNullOrEmpty(spec.nativeControl.kind)&&spec.nativeControl.kind!="richText";
    static void ConfigureScaleButton(GameObject go,UnityEngine.UI.Selectable button,ComponentSpec spec) {
        var planned=!string.IsNullOrEmpty(spec.controllerPath);
        var path=planned?spec.controllerPath.Substring(0,spec.controllerPath.Length-".controller".Length):Paths.controllersRoot+"/"+spec.nativeId;
        var separator=planned?"_":"-";
        var normalPath=string.IsNullOrEmpty(spec.normalClipPath)?path+separator+"normal.anim":spec.normalClipPath;
        var pressedPath=string.IsNullOrEmpty(spec.pressedClipPath)?path+separator+"pressed.anim":spec.pressedClipPath;
        var controller=CreateScaleButtonController(path+".controller",normalPath,pressedPath,go.transform.localScale,spec.zoomScale,spec.duration);
        var animator=go.AddComponent<Animator>();animator.runtimeAnimatorController=controller;
        button.transition=UnityEngine.UI.Selectable.Transition.Animation;
    }
    static NodeResult DescribeNode(NodeSpec source,RectTransform rect,SourceComponentCoverage[] identitySources=null,GameObject physicalNode=null,bool savedReadback=false) {
        float opacity=255f;float[] color=null;
        if(!string.IsNullOrEmpty(source.sourceGeometryProfile)) {
            var group=rect.GetComponent<CanvasGroup>();opacity=(group!=null&&group.enabled?group.alpha:1f)*255f;
            if(Math.Abs(opacity-source.opacity)>.001f)throw new InvalidOperationException("Source UI opacity differs: "+source.sourceId);
            if(source.verifyUiColor) {
                var graphic=rect.GetComponent<UnityEngine.UI.Graphic>();
                if(graphic==null)throw new InvalidOperationException("Source UI renderer missing");
                var c=graphic.color;color=new[]{c.r*255f,c.g*255f,c.b*255f,c.a*255f};
                if(color.Where((value,index)=>Math.Abs(value-source.color[index])>.001f).Any())throw new InvalidOperationException("Source UI renderer color differs: "+source.sourceId);
            }
        }
        return new NodeResult {sourceId=source.sourceId,hierarchy=rect.name,nativeParentName=rect.parent==null?null:rect.parent.name,nativeSiblingIndex=rect.GetSiblingIndex(),
            anchoredPosition=new[]{rect.anchoredPosition.x,rect.anchoredPosition.y},anchorMin=new[]{rect.anchorMin.x,rect.anchorMin.y},anchorMax=new[]{rect.anchorMax.x,rect.anchorMax.y},size=new[]{rect.rect.width,rect.rect.height},
            pivot=new[]{rect.pivot.x,rect.pivot.y},position=new[]{rect.localPosition.x,rect.localPosition.y,rect.localPosition.z},
            scale=new[]{rect.localScale.x,rect.localScale.y,rect.localScale.z},
            rotation=new[]{rect.localRotation.x,rect.localRotation.y,rect.localRotation.z,rect.localRotation.w},
            color=color,opacity=opacity,active=rect.gameObject.activeSelf,componentTypes=PresentedComponents(rect.gameObject).Select(c=>c==null?"<missing-script>":c.GetType().FullName).ToArray(),
            physicalInventoryContract="grea-recovery-unity-node-physical-components/1",physicalInventoryPhase=savedReadback?"persistent-saved-reopened-node":"intermediate-node-observation",
            physicalObservationScope=!savedReadback?"intermediate-node-observation":EditorUtility.IsPersistent(physicalNode??rect.gameObject)?"saved-source-prefab":GreaSavedObject.IsSaved(physicalNode??rect.gameObject)?"saved-source-scene":"saved-scene-correspondence",
            physicalComponents=ReadPhysicalNodeComponents(physicalNode??rect.gameObject,(identitySources??Array.Empty<SourceComponentCoverage>()).Where(row=>row.node==source.sourceId).ToArray())};
    }
    static void WarmNativeUiShaderVariants() {
        const string folder="Assets/Game/Content/Shaders";
        if(!AssetDatabase.IsValidFolder(folder))return;
        var variants=new ShaderVariantCollection();
        try {
            foreach(var guid in AssetDatabase.FindAssets("t:Shader",new[]{folder})) {
                var shader=AssetDatabase.LoadAssetAtPath<Shader>(AssetDatabase.GUIDToAssetPath(guid));
                if(shader==null||!shader.keywordSpace.FindKeyword("UNITY_UI_CLIP_RECT").isValid)continue;
                variants.Add(new ShaderVariantCollection.ShaderVariant(shader,UnityEngine.Rendering.PassType.Normal,new[]{"UNITY_UI_CLIP_RECT"}));
                if(shader.keywordSpace.FindKeyword("UNITY_UI_ALPHACLIP").isValid)
                    variants.Add(new ShaderVariantCollection.ShaderVariant(shader,UnityEngine.Rendering.PassType.Normal,new[]{"UNITY_UI_CLIP_RECT","UNITY_UI_ALPHACLIP"}));
            }
            variants.WarmUp();CheckEngineErrors();
        } finally {UnityEngine.Object.DestroyImmediate(variants);}
    }
    static int SettleNativeLayout(GameObject root) {
        // Refresh glyph presentation outside serialization/OnValidate callbacks.
        foreach(var outline in root.GetComponentsInChildren<NativeStaticTextOutline>(true).Where(o=>o.enabled)) {
            var outlineState=outline.RefreshNow();
            if(outlineState==null||outlineState.status=="failed")throw new InvalidOperationException("NATIVE_TEXT_OUTLINE_REFRESH_FAILED: "+outline.name+":"+String.Join(",",outlineState?.diagnostics??Array.Empty<string>()));
        }
        var groups=root.GetComponentsInChildren<UnityEngine.UI.LayoutGroup>(true).Where(g=>g.isActiveAndEnabled).Reverse().ToArray();
        var fitters=root.GetComponentsInChildren<UnityEngine.UI.ContentSizeFitter>(true).Where(f=>f.isActiveAndEnabled).ToArray();
        var constraints=root.GetComponentsInChildren<NativeRectConstraints>(true).Where(f=>f.isActiveAndEnabled).ToArray();
        if(groups.Length==0&&fitters.Length==0&&constraints.Length==0)return 0;
        var controllers=groups.Select(g=>(RectTransform)g.transform).Concat(fitters.Select(f=>(RectTransform)f.transform)).Distinct().ToArray();
        var rects=root.GetComponentsInChildren<RectTransform>(true);
        Func<RectTransform,Vector4> value=r=>new Vector4(r.rect.width,r.rect.height,r.localPosition.x,r.localPosition.y);
        for(int pass=0;pass<8;pass++) {
            if(nativeProgress!=null)NativeCheckpoint(nativeProgress.phase,nativeProgress.processed,nativeProgress.total);
            var before=rects.Select(value).ToArray();
            // DesignRoot is not an ILayoutController: forcing only that root is
            // a no-op. Resolve actual native groups, children before parents.
            foreach(var constraint in constraints)constraint.Refresh();
            foreach(var label in root.GetComponentsInChildren<TMPro.TextMeshProUGUI>(true).Where(l=>l.isActiveAndEnabled))label.ForceMeshUpdate();
            foreach(var controller in controllers)UnityEngine.UI.LayoutRebuilder.ForceRebuildLayoutImmediate(controller);
            Canvas.ForceUpdateCanvases();
            if(rects.Select((r,i)=>(value(r)-before[i]).sqrMagnitude).All(d=>d<1e-10f))return pass+1;
        }
        throw new InvalidOperationException("NATIVE_LAYOUT_DID_NOT_SETTLE");
    }
    static GalleryResult[] ReadSavedGallery(Plan plan,GameObject instance) {
        if(plan.nodes.Length!=0 || plan.components.Length!=0 || plan.sourcePrefabs.Length!=0)throw new InvalidOperationException("Gallery cannot stand in for a source graph");
        var expected=plan.textures.Where(t=>!t.id.EndsWith("@original")).ToArray();var design=instance.transform.Find("DesignRoot");
        if(design==null || design.childCount!=expected.Length)throw new InvalidOperationException("Saved gallery boundary differs");
        var result=new GalleryResult[expected.Length];
        for(int i=0;i<expected.Length;i++) {
            var rect=design.GetChild(i)as RectTransform;var image=rect!=null?rect.GetComponent<UnityEngine.UI.Image>():null;var spec=expected[i];
            var type=spec.border.Any(v=>v>0)?UnityEngine.UI.Image.Type.Sliced:UnityEngine.UI.Image.Type.Simple;
            if(rect==null || rect.name!="AssetPreview_"+i || rect.childCount!=0 || image==null || image.sprite==null || image.type!=type || image.raycastTarget || image.preserveAspect!=(type==UnityEngine.UI.Image.Type.Simple) ||
               AssetDatabase.AssetPathToGUID(AssetDatabase.GetAssetPath(image.sprite))!=spec.guid ||
               (rect.anchorMin-Vector2.zero).sqrMagnitude>1e-10f || (rect.anchorMax-Vector2.zero).sqrMagnitude>1e-10f ||
               (rect.pivot-new Vector2(.5f,.5f)).sqrMagnitude>1e-10f || (rect.sizeDelta-new Vector2(180,180)).sqrMagnitude>1e-10f ||
               (rect.anchoredPosition-new Vector2(120+(i%3)*230,1130-(i/3)*230)).sqrMagnitude>1e-10f)
                throw new InvalidOperationException("Saved gallery sprite/rect differs: "+spec.id);
            result[i]=new GalleryResult{id=spec.id,spriteGuid=spec.guid,geometryVerified=true};
        }
        return result;
    }
    // TMP adds nonpersistent fallback-font renderers as first siblings during
    // mesh generation. Exclude only verified native render children from the
    // source hierarchy; arbitrary additional nodes still fail the boundary.
    static bool IsGeneratedTextSubmesh(Transform child) {
        if(child==null || child.parent==null || child.childCount!=0)return false;
        var sub=child.GetComponent<TMPro.TMP_SubMeshUI>();
        var owner=child.parent.GetComponent<TMPro.TextMeshProUGUI>();
        var layout=child.GetComponent<UnityEngine.UI.LayoutElement>();
        if(sub==null || owner==null || sub.textComponent!=owner || sub.fontAsset==null ||
           layout==null || !layout.ignoreLayout ||
           (child.gameObject.hideFlags&HideFlags.DontSave)!=HideFlags.DontSave)return false;
        return child.GetComponents<Component>().All(c=>c is RectTransform || c is CanvasRenderer ||
            c is TMPro.TMP_SubMeshUI || c is UnityEngine.UI.LayoutElement);
    }
    static bool IsGeneratedSpineSubmesh(Transform child) {
        // spine-unity draws a skeleton with several atlas pages through one child for each page. The runtime is optional, so its
        // types are known by name only.
        if(child!=null && child.parent!=null && child.childCount==0 && child.GetComponent("SkeletonSubmeshGraphic")!=null &&
           child.parent.GetComponent("SkeletonGraphic")!=null)return true;
        bool generated=false;IdentifyOptionalGeneratedSpineChild(child,ref generated);return generated;
    }
    static partial void IdentifySourceRuntimePresentation(Transform child,ref bool generated);
    static bool IsSourceRuntimePresentation(Transform child) {
        bool generated=false;IdentifySourceRuntimePresentation(child,ref generated);return generated;
    }
    static bool IsWithinSourceRuntimePresentation(Transform child) {
        for(var current=child;current!=null;current=current.parent)if(IsSourceRuntimePresentation(current))return true;
        return false;
    }
    static bool IsWithinGeneratedSortProxy(Transform child) { for(var current=child;current!=null;current=current.parent)if(Grea.StaticSortQueueProxy.UnityStaticSortQueueProxy.IsGeneratedSortProxyRoot(current))return true;return false; }
    public static bool IsGeneratedNativePresentationChild(Transform child) => NativeStaticTextOutline.IsGeneratedStroke(child)||IsGeneratedTextSubmesh(child)||IsGeneratedSpineSubmesh(child)||Grea.StaticSortQueueProxy.UnityStaticSortQueueProxy.IsGeneratedSortProxyRoot(child)||IsSourceRuntimePresentation(child);
    static string SourcePrefabTransformPath(Transform node,Transform root) {
        if(node==null||root==null)return "<null>";
        var names=new Stack<string>();var current=node;
        while(current!=null) { names.Push(current.name);if(current==root)break;current=current.parent; }
        if(current!=root)return "<outside-source-root>/"+string.Join("/",names.ToArray());
        return string.Join("/",names.ToArray());
    }
    static string DescribeSourcePrefabReopenMismatch(SourcePrefabSpec spec,Dictionary<string,NodeSpec> nodeSpecs,
        Transform sourceRoot,Transform[] transforms) {
        var expectedPathCounts=new Dictionary<string,int>(StringComparer.Ordinal);var planIssues=new List<string>();
        foreach(var id in spec.nodes??Array.Empty<string>()) {
            if(!nodeSpecs.TryGetValue(id,out var row)||row==null) {planIssues.Add("missing-plan-node:"+id);continue;}
            var segments=new Stack<string>();var current=row;var visited=new HashSet<string>(StringComparer.Ordinal);var reachedRoot=false;
            while(current!=null) {
                if(!visited.Add(current.sourceId)) {planIssues.Add("plan-parent-cycle:"+id);break;}
                segments.Push(current.name??"<null-name>");
                if(current.sourceId==spec.root) {reachedRoot=true;break;}
                if(string.IsNullOrEmpty(current.parent)||!nodeSpecs.TryGetValue(current.parent,out current))break;
            }
            if(!reachedRoot) {planIssues.Add("plan-path-does-not-reach-root:"+id);continue;}
            var path=string.Join("/",segments.ToArray());
            expectedPathCounts[path]=expectedPathCounts.TryGetValue(path,out var count)?count+1:1;
        }
        var unknown=new List<string>();
        foreach(var transform in transforms??Array.Empty<Transform>()) {
            if(transform==null||IsWithinGeneratedSortProxy(transform)||IsWithinSourceRuntimePresentation(transform)||IsGeneratedNativePresentationChild(transform))continue;
            var path=SourcePrefabTransformPath(transform,sourceRoot);
            if(expectedPathCounts.TryGetValue(path,out var remaining)&&remaining>0) {expectedPathCounts[path]=remaining-1;continue;}
            var kinds=transform.GetComponents<Component>().Select(component=>component==null?"<missing-script>":component.GetType().FullName).ToArray();
            unknown.Add(path+" ["+string.Join(",",kinds)+"]");
        }
        var missingPlanPaths=expectedPathCounts.Where(pair=>pair.Value>0).Select(pair=>pair.Key+" x"+pair.Value).ToArray();
        var missingScriptRows=(transforms??Array.Empty<Transform>()).Where(transform=>transform!=null)
            .Select(transform=>new {transform,count=GameObjectUtility.GetMonoBehavioursWithMissingScriptCount(transform.gameObject)})
            .Where(row=>row.count>0).Select(row=>SourcePrefabTransformPath(row.transform,sourceRoot)+" [missingScripts="+row.count+"]").ToArray();
        string Bounded(IEnumerable<string> values,int limit) {
            var rows=values.Take(limit).ToArray();var suffix=values.Skip(limit).Any()?";more=true":"";
            return string.Join(" | ",rows)+suffix;
        }
        return "unknown="+Bounded(unknown,12)+";missingPlanPaths="+Bounded(missingPlanPaths,12)+
            ";missingScriptNodes="+Bounded(missingScriptRows,12)+";planIssues="+Bounded(planIssues,8);
    }
    static Transform[] SourceChildren(Transform parent) {
        return Enumerable.Range(0,parent.childCount).Select(parent.GetChild).Where(c=>!IsGeneratedNativePresentationChild(c)).ToArray();
    }
    static Dictionary<string,RectTransform> SavedNodeMap(NodeSpec[] nodes,GameObject instance,SourcePrefabSpec prefab=null,Dictionary<string,NodeSpec> byId=null) {
        byId=byId??nodes.ToDictionary(n=>n.sourceId);
        var mapped=new Dictionary<string,RectTransform>();
        var pending=new Stack<KeyValuePair<NodeSpec,Transform>>();
        if(prefab!=null)pending.Push(new KeyValuePair<NodeSpec,Transform>(byId[prefab.root],instance.transform));
        else {
            var roots=nodes.Where(n=>string.IsNullOrEmpty(n.parent) || !byId.ContainsKey(n.parent)).ToArray();
            var design=instance.transform.Find("DesignRoot");
            var sourceRoots=design==null?Array.Empty<Transform>():SourceChildren(design);
            if(design==null || sourceRoots.Length!=roots.Length)throw new InvalidOperationException("Saved source root boundary differs: expected="+roots.Length+" observed="+sourceRoots.Length+" children="+(design==null?"<missing>":String.Join("|",Enumerable.Range(0,design.childCount).Select(i=>design.GetChild(i).name+":"+design.GetChild(i).gameObject.hideFlags+":"+IsGeneratedNativePresentationChild(design.GetChild(i))))));
            for(int i=roots.Length-1;i>=0;i--)pending.Push(new KeyValuePair<NodeSpec,Transform>(roots[i],sourceRoots[i]));
        }
        while(pending.Count>0) {
            var pair=pending.Pop();var source=pair.Key;var target=pair.Value as RectTransform;
            var children=target==null?new Transform[0]:SourceChildren(target);
            if(target==null || children.Length!=source.children.Length)throw new InvalidOperationException("Saved source node boundary differs: "+source.sourceId);
            mapped.Add(source.sourceId,target);
            for(int i=source.children.Length-1;i>=0;i--)pending.Push(new KeyValuePair<NodeSpec,Transform>(byId[source.children[i]],children[i]));
        }
        if(mapped.Count!=(prefab==null?nodes.Length:prefab.nodeCount))throw new InvalidOperationException("Saved source node count differs");
        return mapped;
    }
    static LabelResult ReadSavedLabel(ComponentSpec spec,RectTransform saved,bool bitmap) {
        var label=saved.GetComponent<TMPro.TextMeshProUGUI>();
        if(label==null)return new LabelResult {sourceId=spec.sourceId,allCharactersPresent=false};
        GameObject probeCanvas=null;var measured=label;string geometryProbe="saved-node";
        try {
            var sourceGlyphFilter=label.GetComponent<NativeBitmapMissingGlyphs>();
            if(sourceGlyphFilter!=null&&!sourceGlyphFilter.InstallDerivedRenderer())throw new InvalidOperationException("BITMAP_GLYPH_FILTER_READ_FAILED");
            label.ForceMeshUpdate(true,true);
            if(!label.gameObject.activeInHierarchy || !label.enabled || (!string.IsNullOrEmpty(label.text) && label.textInfo.characterCount==0)) {
                // An active clone measures hidden text without activating or changing the saved scene tree.
                probeCanvas=new GameObject("GreaRecoveryTextGeometryProbe",typeof(RectTransform),typeof(Canvas));
                SceneManager.MoveGameObjectToScene(probeCanvas,label.gameObject.scene);
                probeCanvas.GetComponent<Canvas>().renderMode=RenderMode.WorldSpace;
                var clone=UnityEngine.Object.Instantiate(label.gameObject,probeCanvas.transform,false);
                measured=clone.GetComponent<TMPro.TextMeshProUGUI>();
                foreach(var behaviour in clone.GetComponentsInChildren<Behaviour>(true))if(behaviour!=measured)behaviour.enabled=false;
                var rect=(RectTransform)clone.transform;rect.anchorMin=rect.anchorMax=new Vector2(.5f,.5f);
                rect.pivot=saved.pivot;rect.sizeDelta=saved.rect.size;rect.anchoredPosition3D=Vector3.zero;
                clone.SetActive(true);measured.enabled=true;geometryProbe="isolated-active-clone";
                var clonedGlyphFilter=measured.GetComponent<NativeBitmapMissingGlyphs>();
                if(clonedGlyphFilter!=null&&!clonedGlyphFilter.InstallDerivedRenderer())throw new InvalidOperationException("BITMAP_GLYPH_FILTER_CLONE_READ_FAILED");
                measured.ForceMeshUpdate(true,true);
            }
            float padding=bitmap?TMPro.ShaderUtilities.GetPadding(measured.fontSharedMaterial,measured.extraPadding,(measured.fontStyle&TMPro.FontStyles.Bold)!=0):0;
            var lineBox=label.GetComponent<NativeTextLineBox>();
            return new LabelResult {bitmapMissingGlyphPolicy=sourceGlyphFilter?.Policy,bitmapDisplayText=sourceGlyphFilter?.GetDisplayText(),bitmapMissingGlyphProofVerified=sourceGlyphFilter!=null&&sourceGlyphFilter.IsContractIntact(label)&&sourceGlyphFilter.SourceComponentId==spec.sourceId&&sourceGlyphFilter.SourceFontId==spec.font,lineBoxPresent=lineBox!=null,lineBoxActive=lineBox!=null&&lineBox.isActiveAndEnabled,
                lineBoxHeight=lineBox!=null?lineBox.preferredHeight:0,lineBoxLineHeight=lineBox!=null?lineBox.LineHeight:0,lineBoxExtra=lineBox!=null?lineBox.ExtraLineFraction:0,
                lineCount=measured.textInfo.lineCount,sourceId=spec.sourceId,text=measured.text,fontGuid=AssetDatabase.AssetPathToGUID(AssetDatabase.GetAssetPath(measured.font)),
                autoSizeReadback=true,autoSizing=label.enableAutoSizing,fontSizeMin=label.fontSizeMin,fontSizeMax=label.fontSizeMax,
                fontSize=measured.fontSize,characterCount=measured.textInfo.characterCount,geometryProbe=geometryProbe,
                glyphBounds=measured.textInfo.characterInfo.Take(measured.textInfo.characterCount).Where(info=>info.isVisible).Select(info=>new GlyphBounds {
                    unicode=info.character,left=info.bottomLeft.x,top=info.topLeft.y,width=info.topRight.x-info.topLeft.x,height=info.topLeft.y-info.bottomLeft.y,
                    quadPadding=padding*info.scale
                }).ToArray(),allCharactersPresent=measured.text.Where(ch=>!char.IsWhiteSpace(ch)).All(ch=>measured.font.HasCharacter(ch))};
        } finally {if(probeCanvas!=null)UnityEngine.Object.DestroyImmediate(probeCanvas);}
    }
    static string Hash(string path) {
        using (var algorithm = System.Security.Cryptography.SHA256.Create())
        using (var input = File.OpenRead(path))
            return BitConverter.ToString(algorithm.ComputeHash(input)).Replace("-","").ToLowerInvariant();
    }

    static Type MotionType(MotionTrack track) => track.nativeType switch {
        "CanvasGroup" => typeof(CanvasGroup),
        "Image" => typeof(UnityEngine.UI.Image),
        "TextMeshProUGUI" => typeof(TMPro.TextMeshProUGUI),
        "NativeEulerAnimation" => TypeCache.GetTypesDerivedFrom<MonoBehaviour>().FirstOrDefault(t=>t.FullName=="Grea.NativeEulerAnimation")
            ?? throw new InvalidOperationException("SOURCE_EULER_ANIMATION_RUNTIME_MISSING"),
        "RectTransform" => typeof(RectTransform),
        "GameObject" => typeof(GameObject),
        _ => typeof(Transform)
    };

    static EditorCurveBinding MotionBinding(MotionTrack track) => track.nativeType=="GameObject"
        ? EditorCurveBinding.DiscreteCurve(track.path,typeof(GameObject),track.nativeProperty)
        : EditorCurveBinding.FloatCurve(track.path,MotionType(track),track.nativeProperty);

    // Creator positions are relative to the parent pivot. A Widget/Layout node
    // keeps its converted anchors, so its anchored position differs by a
    // constant that the imported RectTransform defines.
    public static float MotionOffset(MotionTrack track,Func<MotionTrack,Transform> target) {
        if(!track.anchorOffset&&!track.sizeOffset)return 0;
        var rect=target?.Invoke(track) as RectTransform;
        if(!rect)throw new InvalidOperationException("ANIMATION_RECT_OFFSET_TARGET_MISSING: "+track.path);
        var axis=track.nativeProperty.EndsWith(".x",StringComparison.Ordinal)?0:1;
        if(track.sizeOffset)return rect.sizeDelta[axis]-rect.rect.size[axis];
        return rect.anchoredPosition[axis]-rect.localPosition[axis];
    }

    static void PrepareMotionTarget(MotionTrack track,Transform target) {
        var type=MotionType(track);
        if(type==typeof(CanvasGroup) && !target.GetComponent<CanvasGroup>())
            target.gameObject.AddComponent<CanvasGroup>();
        if(type!=typeof(GameObject) && !target.GetComponent(type))
            throw new InvalidOperationException("ANIMATION_BINDING_COMPONENT_MISSING: "+track.path+" "+type.Name);
    }

    public static AnimationClip CreateMotionClip(MotionSpec spec,Func<MotionTrack,Transform> target=null) {
        var clip=new AnimationClip {name=spec.name,frameRate=spec.sample};
        writingCurves=true;
        try{WriteMotionCurves(clip,spec,target);}finally{writingCurves=false;}
        foreach(var track in spec.tracks) {
            var saved=AnimationUtility.GetEditorCurve(clip,MotionBinding(track));
            if(saved==null||saved.length!=track.keys.Length)
                throw new InvalidOperationException("ANIMATION_KEYS_NOT_SAVED: "+spec.name+" "+track.path+" "+track.nativeProperty);
        }
        var settings=AnimationUtility.GetAnimationClipSettings(clip);settings.loopTime=spec.wrap=="loop";settings.stopTime=spec.duration;
        AnimationUtility.SetAnimationClipSettings(clip,settings);AnimationUtility.SetAnimationEvents(clip,Array.Empty<AnimationEvent>());
        return clip;
    }

    static void WriteMotionCurves(AnimationClip clip,MotionSpec spec,Func<MotionTrack,Transform> target) {
        foreach(var track in spec.tracks) {
            var offset=MotionOffset(track,target);
            var curve=new AnimationCurve(track.keys.Select(k=>new Keyframe(k.time,k.value+offset)).ToArray());
            curve.preWrapMode=curve.postWrapMode=WrapMode.ClampForever;
            for(var i=0;i<track.keys.Length;i++) {
                AnimationUtility.SetKeyBroken(curve,i,true);
                AnimationUtility.SetKeyLeftTangentMode(curve,i,AnimationUtility.TangentMode.Linear);
                AnimationUtility.SetKeyRightTangentMode(curve,i,track.keys[i].interpolation=="step"?AnimationUtility.TangentMode.Constant:AnimationUtility.TangentMode.Linear);
            }
            for(var i=1;i<track.keys.Length;i++)AnimationUtility.SetKeyLeftTangentMode(curve,i,track.keys[i-1].interpolation=="step"?AnimationUtility.TangentMode.Constant:AnimationUtility.TangentMode.Linear);
            AnimationUtility.SetEditorCurve(clip,MotionBinding(track),curve);
        }
    }

    static MotionResult[] BuildMotions(Plan plan,Dictionary<string,GameObject> nodes) {
        var results=new List<MotionResult>();
        foreach(var spec in plan.animations ?? Array.Empty<MotionSpec>()) {
            if(!spec.convertible)continue;
            if(!spec.path.StartsWith(Paths.animationsRoot+"/",StringComparison.Ordinal) || spec.path.Contains("..") || File.Exists(spec.path))
                throw new InvalidOperationException("Unsafe/existing animation output: "+spec.path);
            EnsureNativeDirectory(Paths.animationsRoot);
            Transform Target(MotionTrack track) => string.IsNullOrEmpty(track.node) ? null : nodes[track.node].transform;
            foreach(var track in spec.tracks) {
                var targetNode=Target(track);
                if(!targetNode && spec.assetOnly)continue;
                var expectedPath=string.IsNullOrEmpty(track.templatePath)?track.path:track.templatePath;
                if(!targetNode || AnimationUtility.CalculateTransformPath(targetNode,nodes[spec.root].transform)!=expectedPath)
                    throw new InvalidOperationException("Animation hierarchy mismatch");
                PrepareMotionTarget(track,targetNode);
            }
            Func<MotionTrack,Transform> target=Target;
            var clip=CreateMotionClip(spec,target);
            PublishNativeAsset(spec.path,GeneratedAssetGuid("motion",spec.id),draft => {
                AssetDatabase.CreateAsset(clip,draft);EditorUtility.SetDirty(clip);AssetDatabase.SaveAssetIfDirty(clip);
            });
            AssetDatabase.ImportAsset(spec.path,ImportAssetOptions.ForceUpdate);
            var saved=AssetDatabase.LoadAssetAtPath<AnimationClip>(spec.path);
            results.Add(new MotionResult {id=spec.id,path=spec.path,guid=AssetDatabase.AssetPathToGUID(spec.path),duration=AnimationUtility.GetAnimationClipSettings(saved).stopTime,
                wrap=AnimationUtility.GetAnimationClipSettings(saved).loopTime?"loop":"normal",eventCount=AnimationUtility.GetAnimationEvents(saved).Length,curveCount=AnimationUtility.GetCurveBindings(saved).Length,
                tracks=spec.tracks.Select(track=>{
                    var binding=MotionBinding(track);
                    var curve=AnimationUtility.GetEditorCurve(saved,binding);
                    return new MotionTrackResult {path=track.path,property=track.nativeProperty,nativeType=binding.type.Name,offset=MotionOffset(track,target),
                        times=curve.keys.Select(k=>k.time).ToArray(),values=curve.keys.Select(k=>k.value).ToArray(),
                        interpolations=Enumerable.Range(0,curve.length).Select(i=>AnimationUtility.GetKeyRightTangentMode(curve,i)==AnimationUtility.TangentMode.Constant?"step":AnimationUtility.GetKeyRightTangentMode(curve,i)==AnimationUtility.TangentMode.Linear?"linear":"unsupported").ToArray(),
                        probeTimes=track.probes.Select(p=>p.time).ToArray(),probeValues=track.probes.Select(p=>curve.Evaluate(p.time)).ToArray()};
                }).ToArray()});
        }
        return results.ToArray();
    }

}
