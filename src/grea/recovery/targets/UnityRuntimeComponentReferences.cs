using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;

// Component references whose target exists only as a runtime-bound native component.
//
// A business field that names a source component (a Spine skeleton, an Animation, ...) is assigned with the other
// static fields, before BindAnimationPlayback/BindSourceRuntime attach the native component that stands for it.
// Such a field stays empty although the node later carries the component and RecoveredSourceNode records it as the
// binding's native. LinkRuntimeComponentReferences fills exactly those empty fields from the recorded bindings; it
// runs after the runtime binding at import time and, as a repair, over the saved prefabs and scene of a project.
public static partial class GreaRecoveryImporter
{
    // pass: "references" (default) fills empty runtime-bound references; "layout-scale" applies the source
    // affectedByScale of linear layouts the plan dropped.
    [Serializable] public class RuntimeReferenceRequest { public string schemaVersion, planPath, receiptPath, pass; public bool dryRun; }
    [Serializable] public class RuntimeReferenceLink { public string owner, field, target, nativeType, asset; public int index = -1; }
    [Serializable] public class RuntimeReferenceReceipt
    {
        public string schemaVersion = "grea-recovery-runtime-component-references/1", planPath;
        public bool dryRun;
        public int prefabs, savedPrefabs, linked, unresolved;
        public RuntimeReferenceLink[] links;
        public string[] unresolvedFields, errors, skippedPrefabs;
    }

    const string RuntimeReferenceRequestVariable = "GREA_RUNTIME_REFERENCE_REQUEST";

    // Source runtime markers exist only in package exports; SourceComponentImporter implements the hook there.
    static partial void FindSourceRuntimeNative(GameObject node, string id, ref UnityEngine.Object native);

    static UnityEngine.Object RuntimeBoundNative(Plan plan, Dictionary<string,GameObject> nodes, string id, Type fieldType)
    {
        var target = plan.FindComponent(id);
        if (target == null || !nodes.TryGetValue(target.node, out var node) || !node) return null;
        UnityEngine.Object native = null;
        FindSourceRuntimeNative(node, id, ref native);
        return native && fieldType.IsInstanceOfType(native) ? native : null;
    }

    static IEnumerable<MonoBehaviour> RuntimeReferenceOwners(Plan plan, ComponentSpec c, GameObject node)
    {
        var binding = c.staticFieldBinding;
        var byScript = string.IsNullOrEmpty(binding.scriptGuid) ? Array.Empty<MonoBehaviour>() : node.GetComponents<MonoBehaviour>()
            .Where(x => x != null && MonoScript.FromMonoBehaviour(x) is MonoScript script &&
                        AssetDatabase.TryGetGUIDAndLocalFileIdentifier(script, out string guid, out long _) && guid == binding.scriptGuid).ToArray();
        if (byScript.Length == 0) {
            var owner = StaticComponent(plan, c, node);
            return owner == null ? Array.Empty<MonoBehaviour>() : new[] { owner };
        }
        if (byScript.Length == 1) return byScript;
        // Several components of one script on a node: plan order among its siblings with that script.
        var siblings = plan.components.Where(x => x != null && x.node == c.node && x.staticFieldBinding != null &&
                                                  x.staticFieldBinding.scriptGuid == binding.scriptGuid).ToList();
        int index = siblings.IndexOf(c);
        return index >= 0 && siblings.Count == byScript.Length ? new[] { byScript[index] } : Array.Empty<MonoBehaviour>();
    }

    // Fills empty component references from runtime bindings. Returns the links made (or that would be made).
    static List<RuntimeReferenceLink> LinkRuntimeComponentReferences(Plan plan, Dictionary<string,GameObject> nodes,
        IEnumerable<ComponentSpec> owners, List<string> unresolved, bool dryRun = false)
    {
        var links = new List<RuntimeReferenceLink>();
        foreach (var c in owners.Where(x => x?.staticFieldBinding != null && x.staticFieldBinding.fields != null && nodes.ContainsKey(x.node))) {
            var references = c.staticFieldBinding.fields.Where(f => f != null && !f.nullExpected && !string.IsNullOrEmpty(f.fieldName) &&
                (f.kind == "component_ref" && !string.IsNullOrEmpty(f.refValue) ||
                 f.elementKind == "component_ref" && f.refValues != null && f.refValues.Length > 0)).ToArray();
            if (references.Length == 0) continue;
            foreach (var component in RuntimeReferenceOwners(plan, c, nodes[c.node])) {
                var serialized = new SerializedObject(component);
                bool changed = false;
                foreach (var field in references) {
                    var info = component.GetType().GetField(field.fieldName.TrimStart('@'),
                        System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.NonPublic);
                    var property = serialized.FindProperty(field.fieldName.TrimStart('@'));
                    if (info == null || property == null) continue;
                    if (field.kind == "component_ref") {
                        if (property.propertyType != SerializedPropertyType.ObjectReference || property.objectReferenceValue) continue;
                        var native = RuntimeBoundNative(plan, nodes, field.refValue, info.FieldType);
                        if (native == null) { unresolved?.Add(c.sourceId + "." + field.sourceFieldName + " -> " + field.refValue); continue; }
                        links.Add(Link(c, field, field.refValue, native, -1));
                        if (!dryRun) { property.objectReferenceValue = native; changed = true; }
                        continue;
                    }
                    if (!property.isArray || info.FieldType.GetElementType() == null) continue;
                    // One target that did not exist yet left the whole array unassigned: give it its length and every target.
                    bool unassigned = property.arraySize == 0, filled = false;
                    if (unassigned) property.arraySize = field.refValues.Length;
                    for (int i = 0; i < field.refValues.Length && i < property.arraySize; i++) {
                        var element = property.GetArrayElementAtIndex(i);
                        if (string.IsNullOrEmpty(field.refValues[i]) || element.propertyType != SerializedPropertyType.ObjectReference ||
                            element.objectReferenceValue) continue;
                        var elementType = info.FieldType.GetElementType();
                        var native = RuntimeBoundNative(plan, nodes, field.refValues[i], elementType);
                        if (native == null && unassigned && StaticReference(plan, nodes, field.refValues[i]) is UnityEngine.Object known &&
                            known && elementType.IsInstanceOfType(known)) native = known;
                        if (native == null) { unresolved?.Add(c.sourceId + "." + field.sourceFieldName + "[" + i + "] -> " + field.refValues[i]); continue; }
                        links.Add(Link(c, field, field.refValues[i], native, i));
                        filled = true;
                        if (!dryRun) { element.objectReferenceValue = native; changed = true; }
                    }
                    if (unassigned && !filled) property.arraySize = 0;
                }
                if (changed) serialized.ApplyModifiedPropertiesWithoutUndo();
            }
        }
        return links;
    }

    static RuntimeReferenceLink Link(ComponentSpec owner, UnityStaticFields.FieldSpec field, string target, UnityEngine.Object native, int index) =>
        new RuntimeReferenceLink { owner = owner.sourceId, field = field.fieldName, target = target, index = index, nativeType = native.GetType().FullName };

    // Layouts whose source serialized affectedByScale as _N$affectedByScale were planned without it, so their native
    // group lays scaled-out children (scale 0) out at full size. The source value is kept in nativeSourceFields.
    static bool SourceAffectedByScale(ComponentSpec c)
    {
        if (c == null || c.type != "cc.Layout" || string.IsNullOrEmpty(c.nativeSourceFields)) return false;
        var fields = c.nativeSourceFields;
        return fields.Contains("\"has_affectedByScale\":true") && fields.Contains("\"v_affectedByScale\":true");
    }

    static List<RuntimeReferenceLink> ApplySourceLayoutScale(Plan plan, Dictionary<string,GameObject> nodes, IEnumerable<ComponentSpec> owners, bool dryRun)
    {
        var changed = new List<RuntimeReferenceLink>();
        foreach (var c in owners.Where(SourceAffectedByScale)) {
            if (!nodes.TryGetValue(c.node, out var node) || !node) continue;
            foreach (var group in node.GetComponents<MonoBehaviour>().Where(x => x != null)) {
                var serialized = new SerializedObject(group);
                var flag = serialized.FindProperty("IncludeScale");
                if (flag == null || flag.propertyType != SerializedPropertyType.Boolean || flag.boolValue) continue;
                changed.Add(new RuntimeReferenceLink { owner = c.sourceId, field = "IncludeScale", target = c.node, nativeType = group.GetType().FullName });
                if (!dryRun) { flag.boolValue = true; serialized.ApplyModifiedPropertiesWithoutUndo(); }
            }
        }
        return changed;
    }

    // Repair over a saved project: every source prefab and the launch scene of the plan.
    // Request (env GREA_RUNTIME_REFERENCE_REQUEST): {schemaVersion, planPath, receiptPath, dryRun}.
    public static void LinkRuntimeComponentReferencesInProject()
    {
        var receipt = new RuntimeReferenceReceipt();
        var errors = new List<string>(); var unresolved = new List<string>(); var links = new List<RuntimeReferenceLink>();
        var skipped = new List<string>();
        RuntimeReferenceRequest request = null;
        try {
            var requestPath = Environment.GetEnvironmentVariable(RuntimeReferenceRequestVariable);
            request = JsonUtility.FromJson<RuntimeReferenceRequest>(File.ReadAllText(requestPath));
            if (request.schemaVersion != "grea-recovery-runtime-component-references-request/1") throw new InvalidOperationException("RUNTIME_REFERENCE_REQUEST_SCHEMA");
            receipt.planPath = request.planPath; receipt.dryRun = request.dryRun;
            var plan = JsonUtility.FromJson<Plan>(File.ReadAllText(request.planPath));
            var byId = plan.nodes.ToDictionary(n => n.sourceId);
            foreach (var prefab in plan.sourcePrefabs ?? Array.Empty<SourcePrefabSpec>()) {
                if (!File.Exists(prefab.path)) continue;
                receipt.prefabs++;
                var root = PrefabUtility.LoadPrefabContents(prefab.path);
                try {
                    var nodes = SavedNodeMap(plan.nodes, root, prefab, byId).ToDictionary(x => x.Key, x => x.Value.gameObject);
                    var owned = plan.ComponentsFor(prefab);
                    var made = request.pass == "layout-scale" ? ApplySourceLayoutScale(plan, nodes, owned, request.dryRun)
                        : LinkRuntimeComponentReferences(plan, nodes, owned, unresolved, request.dryRun);
                    foreach (var link in made) link.asset = prefab.path;
                    links.AddRange(made);
                    if (made.Count > 0 && !request.dryRun) { PrefabUtility.SaveAsPrefabAsset(root, prefab.path); receipt.savedPrefabs++; }
                } catch (Exception e) when (e.Message.Contains("boundary differs")) {
                    // The saved prefab's node tree no longer matches the plan (edited after import): leave it alone.
                    skipped.Add(prefab.path + ": " + e.Message);
                } catch (Exception e) { errors.Add(prefab.path + ": " + e.Message); }
                finally { PrefabUtility.UnloadPrefabContents(root); }
            }
        } catch (Exception e) { errors.Add(e.ToString()); }
        receipt.links = links.ToArray(); receipt.linked = links.Count;
        receipt.unresolvedFields = unresolved.Distinct().ToArray(); receipt.unresolved = receipt.unresolvedFields.Length;
        receipt.errors = errors.ToArray(); receipt.skippedPrefabs = skipped.ToArray();
        if (request != null && !string.IsNullOrEmpty(request.receiptPath)) File.WriteAllText(request.receiptPath, JsonUtility.ToJson(receipt, true));
        AssetDatabase.SaveAssets();
        EditorApplication.Exit(errors.Count == 0 ? 0 : 1);
    }
}
