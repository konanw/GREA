using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;

public static partial class GreaRecoveryImporter
{
    [Serializable] sealed class PrefabIdentitySeed
    {
        public int schemaVersion;
        public string baselineManifestSha256, importPlanSha256;
        public PrefabSeed[] prefabs;
    }

    [Serializable] sealed class PrefabSeed
    {
        public int slot;
        public string sourceId, path, guid, prefabSha256, metaSha256, prefabType;
        public SeedNode[] nodes;
        public SeedRelationship[] relations;
    }

    [Serializable] sealed class SeedRelationship
    {
        public string root, templateGuid;
        public long templateRootFileId;
    }

    [Serializable] sealed class SeedNode
    {
        public string sourceId;
        public int[] indices;
        public long transformId;
    }

    [Serializable] sealed class ReplayedPrefab
    {
        public string sourceId, path, guid, prefabSha256, metaSha256;
        public int preservedNodes, preservedObjects;
    }

    [Serializable] sealed class PrefabIdentityReplay
    {
        public int schemaVersion = 1;
        public string baselineManifestSha256, seedSha256, importPlanSha256;
        public ReplayedPrefab[] prefabs;
    }

    const string SeedEnvironment = "GREA_RECOVERY_PREFAB_IDENTITY_SEED_SHA256";
    const string SeedDirectory = "../IdentitySeed/";
    const string ReplayReceipt = "Analysis/Readback/prefab-identity-replay.json";

    static PrefabIdentitySeed ReadPrefabIdentitySeed(Plan plan)
    {
        string expected = Environment.GetEnvironmentVariable(SeedEnvironment);
        if (String.IsNullOrEmpty(expected)) return null;
        string path = SeedDirectory + "seed.json";
        if (!Application.isBatchMode || launchOnly || Hash(path) != expected)
            throw new InvalidOperationException("Prefab identity seed requires the pinned isolated batch import");
        var seed = JsonUtility.FromJson<PrefabIdentitySeed>(File.ReadAllText(path));
        var planned = (plan.sourcePrefabs ?? Array.Empty<SourcePrefabSpec>()).ToDictionary(spec => spec.sourceId);
        if (seed == null || seed.schemaVersion != 1 || seed.importPlanSha256 != Hash(ActiveImportPlan)
            || String.IsNullOrEmpty(seed.baselineManifestSha256) || seed.prefabs == null || seed.prefabs.Length == 0
            || seed.prefabs.Select(entry => entry.sourceId).Distinct().Count() != seed.prefabs.Length)
            throw new InvalidOperationException("Prefab identity seed does not match the import plan");
        for (int index = 0; index < seed.prefabs.Length; index++)
        {
            var entry = seed.prefabs[index];
            if (entry.slot != index || !planned.TryGetValue(entry.sourceId, out var spec) || entry.path != spec.path
                || entry.nodes == null || entry.nodes.Length == 0 || entry.nodes.Select(node => node.sourceId).Distinct().Count() != entry.nodes.Length
                || entry.nodes.Any(node => !spec.nodes.Contains(node.sourceId) || node.indices == null || node.transformId == 0))
                throw new InvalidOperationException("Invalid Prefab identity seed entry: " + entry.sourceId);
            var instances = (plan.prefabInstances ?? Array.Empty<PrefabInstanceSpec>()).Where(row => row.owner == spec.sourceId);
            var relations = entry.relations ?? Array.Empty<SeedRelationship>();
            string expectedType = instances.Any(row => row.root == spec.root) ? "Variant" : "Regular";
            if ((entry.prefabType ?? "Regular") != expectedType || relations.Length != instances.Count()
                || !new HashSet<string>(relations.Select(row => row.root)).SetEquals(instances.Select(row => row.root))
                || relations.Any(row => String.IsNullOrEmpty(row.templateGuid) || row.templateRootFileId == 0))
                throw new InvalidOperationException("Invalid Prefab instance identity seed: " + entry.sourceId);
        }
        return seed;
    }

    static GameObject SaveIdentityPrefab(GameObject root, string path)
    {
        var asset = PrefabUtility.SaveAsPrefabAsset(root, path, out bool saved);
        if (!saved || !asset) throw new InvalidOperationException("Source Prefab save failed: " + path);
        return asset;
    }

    static void CheckIdentityTree(GameObject root, int expectedNodes, string path, bool linked)
    {
        var transforms = root.GetComponentsInChildren<Transform>(true);
        if (transforms.Length != expectedNodes || transforms.Any(node => (!linked && PrefabUtility.IsAnyPrefabInstanceRoot(node.gameObject))
            || node.GetComponents<Component>().Any(component => !component)))
            throw new InvalidOperationException("Prefab identity replay requires an exact hierarchy without generated children or missing scripts: " + path);
    }

    static Transform AtIndices(Transform node, int[] indices)
    {
        foreach (int index in indices) node = node.GetChild(index);
        return node;
    }

    static long PersistentId(UnityEngine.Object value, string expectedGuid)
    {
        if (!AssetDatabase.TryGetGUIDAndLocalFileIdentifier(value, out string guid, out long localId)
            || guid != expectedGuid || localId == 0)
            throw new InvalidOperationException("Prefab object has no persistent identity in its owned asset");
        return localId;
    }

    static Dictionary<Type, Component> UniqueComponents(Transform node)
    {
        var result = new Dictionary<Type, Component>();
        foreach (var component in node.GetComponents<Component>())
            if (!component || !result.TryAdd(component.GetType(), component))
                throw new InvalidOperationException("Prefab identity replay cannot match missing or repeated component types: " + node.name);
        return result;
    }

    static Dictionary<Type, long> ObjectIds(Transform node, string guid)
    {
        var ids = UniqueComponents(node).ToDictionary(entry => entry.Key, entry => PersistentId(entry.Value, guid));
        ids.Add(typeof(GameObject), PersistentId(node.gameObject, guid));
        return ids;
    }

    static void EditIdentityContents(string path, Action<GameObject> edit)
    {
        var root = PrefabUtility.LoadPrefabContents(path);
        try
        {
            edit(root);
            SaveIdentityPrefab(root, path);
        }
        finally { PrefabUtility.UnloadPrefabContents(root); }
    }

    static void CopyOwnedIdentityNode(RectTransform from, RectTransform to)
    {
        var source = from.gameObject;
        var destination = to.gameObject;
        destination.name = source.name;
        destination.layer = source.layer;
        destination.tag = source.tag;
        destination.SetActive(source.activeSelf);
        GameObjectUtility.SetStaticEditorFlags(destination, GameObjectUtility.GetStaticEditorFlags(source));
        to.anchorMin = from.anchorMin;
        to.anchorMax = from.anchorMax;
        to.pivot = from.pivot;
        to.sizeDelta = from.sizeDelta;
        to.anchoredPosition3D = from.anchoredPosition3D;
        to.localRotation = from.localRotation;
        to.localScale = from.localScale;
    }

    static void CheckLinkedIdentitySources(Plan plan, SourcePrefabSpec spec, PrefabSeed seed,
        Dictionary<string, RectTransform> nodes)
    {
        var actual = ReadNativeInstances(plan, nodes, spec.sourceId).ToDictionary(row => row.root);
        foreach (var expected in seed.relations)
            if (!actual.TryGetValue(expected.root, out var row) || row.templateGuid != expected.templateGuid
                || row.templateRootFileId != expected.templateRootFileId)
                throw new InvalidOperationException("Baseline Prefab template identity differs: " + expected.root);
    }

    static UnityEngine.Object RemapIdentityOverride(UnityEngine.Object value,
        Dictionary<UnityEngine.Object, UnityEngine.Object> replacements)
    {
        if (!value || EditorUtility.IsPersistent(value)) return value;
        if (replacements.TryGetValue(value, out var destination)) return destination;
        throw new InvalidOperationException("Linked Prefab override references an object outside its owner");
    }

    static void UpdateLinkedIdentity(Plan plan, SourcePrefabSpec spec, PrefabSeed seed, Dictionary<string, GameObject> live)
    {
        var instances = plan.prefabInstances.Where(row => row.owner == spec.sourceId && row.outermost).ToArray();
        var templatePaths = plan.sourcePrefabs.ToDictionary(row => row.sourceId, row => row.path);
        var inherited = instances.SelectMany(row => row.nodes.Select(edge => (edge.instanceObject, path: templatePaths[row.template])))
            .ToDictionary(edge => edge.instanceObject, edge => edge.path);
        var mountedComponents = instances.SelectMany(row => row.mountedComponents ?? Array.Empty<PrefabMountedComponent>())
            .Select(mount => (mount.node, type: MountedNativeComponentType(mount.sourceType, plan, mount.node))).ToHashSet();
        EditIdentityContents(spec.path, contents => {
            var nodes = seed.nodes.ToDictionary(node => node.sourceId, node => (RectTransform)AtIndices(contents.transform, node.indices));
            CheckLinkedIdentitySources(plan, spec, seed, nodes);
            var replacements = new Dictionary<UnityEngine.Object, UnityEngine.Object>();
            var ownedComponents = new List<KeyValuePair<Component, Component>>();
            foreach (var pair in nodes)
            {
                var source = live[pair.Key];
                var destination = pair.Value;
                var from = UniqueComponents(source.transform);
                var to = UniqueComponents(destination);
                if (!new HashSet<Type>(from.Keys).SetEquals(to.Keys))
                    throw new InvalidOperationException("Linked Prefab component structure changed: " + pair.Key);
                bool isInherited = inherited.TryGetValue(pair.Key, out string templatePath);
                if (!isInherited) CopyOwnedIdentityNode((RectTransform)source.transform, destination);
                replacements.Add(source, destination.gameObject);
                foreach (var component in from)
                {
                    var target = to[component.Key];
                    replacements.Add(component.Value, target);
                    if (isInherited)
                    {
                        var template = PrefabUtility.GetCorrespondingObjectFromSourceAtPath(component.Value, templatePath);
                        var previous = PrefabUtility.GetCorrespondingObjectFromSourceAtPath(target, templatePath);
                        if (mountedComponents.Contains((pair.Key, component.Key)))
                        {
                            if (template || previous || !PrefabUtility.IsAddedComponentOverride(component.Value)
                                || !PrefabUtility.IsAddedComponentOverride(target))
                                throw new InvalidOperationException("Linked Prefab mounted component ownership changed: " + pair.Key);
                            ownedComponents.Add(new KeyValuePair<Component, Component>(component.Value, target));
                        }
                        else if (!template || template != previous)
                            throw new InvalidOperationException("Linked Prefab component has no shared template identity: " + pair.Key);
                    }
                    else if (!(target is Transform)) ownedComponents.Add(new KeyValuePair<Component, Component>(component.Value, target));
                }
            }
            foreach (var pair in ownedComponents)
            {
                CopyNativeProperties(pair.Key, pair.Value);
                RemapNativeReferences(pair.Value, replacements, rejectUnmappedTransient: true);
            }
            foreach (var instance in instances)
            {
                var source = live[instance.root];
                var destination = nodes[instance.root].gameObject;
                if (PrefabUtility.GetOutermostPrefabInstanceRoot(source) != source
                    || PrefabUtility.GetOutermostPrefabInstanceRoot(destination) != destination)
                    throw new InvalidOperationException("Linked Prefab instance scope changed: " + instance.root);
                var modifications = PrefabUtility.GetPropertyModifications(source) ?? Array.Empty<PropertyModification>();
                PrefabUtility.SetPropertyModifications(destination, modifications.Select(mod => new PropertyModification {
                    target = mod.target, propertyPath = mod.propertyPath, value = mod.value,
                    objectReference = RemapIdentityOverride(mod.objectReference, replacements)
                }).ToArray());
            }
        });
    }

    static GameObject ReplayPrefabIdentity(Plan plan, SourcePrefabSpec spec, PrefabSeed seed,
        Dictionary<string, GameObject> live, Dictionary<string, NodeSpec> nodeSpecs, List<ReplayedPrefab> receipts)
    {
        string path = spec.path;
        var root = live[spec.root];
        bool linked = seed.relations != null && seed.relations.Length > 0;
        CheckIdentityTree(root, spec.nodeCount, path, linked);
        string from = SeedDirectory + seed.slot + ".prefab";
        if (Hash(from) != seed.prefabSha256 || Hash(from + ".meta") != seed.metaSha256 || File.Exists(path + ".meta")
            || !String.IsNullOrEmpty(AssetDatabase.GUIDToAssetPath(seed.guid)))
            throw new InvalidOperationException("Staged Prefab identity differs or is already occupied: " + path);
        File.Copy(from, path);
        File.Copy(from + ".meta", path + ".meta");
        AssetDatabase.ImportAsset(path, ImportAssetOptions.ForceSynchronousImport);
        VerifyNativeGuid(path, seed.guid);
        var baseline = AssetDatabase.LoadAssetAtPath<GameObject>(path);
        if (!baseline || PrefabUtility.GetPrefabAssetType(baseline).ToString() != (seed.prefabType ?? "Regular"))
            throw new InvalidOperationException("Prefab identity baseline type differs: " + path);
        CheckIdentityTree(baseline, seed.nodes.Length, path, linked);

        var before = new Dictionary<string, Dictionary<Type, long>>();
        foreach (var node in seed.nodes)
        {
            var oldNode = AtIndices(baseline.transform, node.indices);
            var oldIds = ObjectIds(oldNode, seed.guid);
            var next = UniqueComponents(live[node.sourceId].transform);
            if (PersistentId(oldNode, seed.guid) != node.transformId || oldIds.Keys.Any(type => type != typeof(GameObject) && !next.ContainsKey(type)))
                throw new InvalidOperationException("Baseline node identity or component declaration differs: " + node.sourceId);
            before.Add(node.sourceId, oldIds);
        }

        if (linked) UpdateLinkedIdentity(plan, spec, seed, live);
        else ReplaceRegularIdentity(plan, spec, seed, live, nodeSpecs);

        var saved = AssetDatabase.LoadAssetAtPath<GameObject>(path);
        VerifyNativeGuid(path, seed.guid);
        var savedNodes = SavedNodeMap(plan.nodes, saved, spec, nodeSpecs);
        if (linked) CheckLinkedIdentitySources(plan, spec, seed, savedNodes);
        foreach (var pair in before)
        {
            var after = ObjectIds(savedNodes[pair.Key], seed.guid);
            if (pair.Value.Any(expected => !after.TryGetValue(expected.Key, out long actual) || expected.Value != actual))
                throw new InvalidOperationException("Unity changed an existing Prefab object local ID: " + pair.Key);
        }
        receipts.Add(new ReplayedPrefab {sourceId = spec.sourceId, path = path, guid = seed.guid,
            prefabSha256 = Hash(path), metaSha256 = Hash(path + ".meta"), preservedNodes = before.Count,
            preservedObjects = before.Values.Sum(ids => ids.Count)});
        return saved;
    }

    static void ReplaceRegularIdentity(Plan plan, SourcePrefabSpec spec, PrefabSeed seed,
        Dictionary<string, GameObject> live, Dictionary<string, NodeSpec> nodeSpecs)
    {
        var names = spec.nodes.ToDictionary(id => id, id => live[id].name);
        var keys = spec.nodes.Select((id, index) => (id, name: "__GreaIdentity_" + index)).ToDictionary(item => item.id, item => item.name);
        // Unity matches replacements by name. Give every matched source node
        // a unique name until the replacement and order have been verified.
        EditIdentityContents(spec.path, contents => {
            foreach (var node in seed.nodes) AtIndices(contents.transform, node.indices).name = keys[node.sourceId];
        });
        try
        {
            foreach (var pair in keys) live[pair.Key].name = pair.Value;
            SaveIdentityPrefab(live[spec.root], spec.path);
        }
        finally
        {
            foreach (var pair in names) live[pair.Key].name = pair.Value;
        }
        EditIdentityContents(spec.path, contents => {
            var map = SavedNodeMap(plan.nodes, contents, spec, nodeSpecs);
            foreach (var pair in map)
            {
                if (pair.Key != spec.root && pair.Value.name != keys[pair.Key])
                    throw new InvalidOperationException("Native save changed the source-node order: " + pair.Key);
                pair.Value.name = names[pair.Key];
            }
        });
    }

    static void WritePrefabIdentityReplay(PrefabIdentitySeed seed, List<ReplayedPrefab> rows)
    {
        if (seed == null) return;
        if (rows.Count != seed.prefabs.Length) throw new InvalidOperationException("Not every seeded Prefab was saved and verified");
        File.WriteAllText(ReplayReceipt, JsonUtility.ToJson(new PrefabIdentityReplay {
            baselineManifestSha256 = seed.baselineManifestSha256, importPlanSha256 = seed.importPlanSha256,
            seedSha256 = Environment.GetEnvironmentVariable(SeedEnvironment), prefabs = rows.ToArray()
        }, true));
    }
}
