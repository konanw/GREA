namespace Grea.Recovery {
    // Inside the namespace these names win over a class of the game that has no namespace.
    using System;
    using System.Collections.Generic;
    using System.Globalization;
    using System.IO;
    using System.Linq;
    using System.Reflection;
    using UnityEditor;
    using UnityEditor.SceneManagement;
    using UnityEngine;
    using UnityEngine.SceneManagement;
    using UnityEngine.Serialization;
    using Object = UnityEngine.Object;

    public static class SerializedFieldReadback {
        [Serializable] class Request { public string[] assets; public Legacy[] originals; }
        [Serializable] class Legacy {
            public string asset, localId, type, assembly, sourceSha256;
            public GreaOriginalSerializedFields.Member[] members;
        }
        [Serializable] class Identity {
            public string asset, guid, localId, name, type, assembly, hierarchy;
            public int ordinal;
            public bool main;
        }
        [Serializable] class Reference : Identity { public string property; public bool missing; }
        [Serializable] class Alias { public string source, target; }
        [Serializable] class Entry : Identity {
            public string json;
            public Identity owner;
            public bool componentEnabled;
            public Reference[] references;
            public Alias[] aliases;
        }
        [Serializable] class Report {
            public string version, phase, error;
            public List<Entry> objects = new List<Entry>();
            public List<string> saved = new List<string>();
        }

        static void Identify(Object obj, Identity entry) {
            var id = GlobalObjectId.GetGlobalObjectIdSlow(obj);
            entry.localId = unchecked((long)id.targetObjectId).ToString(CultureInfo.InvariantCulture);
            entry.guid = id.assetGUID.ToString();
            entry.asset = AssetDatabase.GUIDToAssetPath(entry.guid);
            entry.name = obj.name;
            entry.type = obj.GetType().FullName;
            entry.assembly = obj.GetType().Assembly.GetName().Name;
            entry.main = AssetDatabase.IsMainAsset(obj);
            var component = obj as Component;
            var transform = component != null ? component.transform : (obj as GameObject)?.transform;
            if (transform == null) return;
            var chain = new List<int>();
            for (var t = transform; t != null; t = t.parent) chain.Add(t.GetSiblingIndex());
            chain.Reverse();
            entry.hierarchy = string.Join("/", chain);
            if (component != null) {
                var peers = component.GetComponents(obj.GetType()).Where(c => c.GetType() == obj.GetType()).ToArray();
                entry.ordinal = Array.IndexOf(peers, component);
            }
        }

        static Entry Observe(Object obj) {
            var entry = new Entry { json = EditorJsonUtility.ToJson(obj) };
            Identify(obj, entry);
            if (obj is MonoBehaviour behaviour) {
                entry.owner = new Identity();
                Identify(behaviour.gameObject, entry.owner);
                entry.componentEnabled = behaviour.enabled;
            }
            var refs = new List<Reference>();
            using (var serialized = new SerializedObject(obj)) {
                var prop = serialized.GetIterator();
                bool children = true;
                while (prop.Next(children)) {
                    children = prop.propertyType != SerializedPropertyType.ObjectReference && prop.propertyType != SerializedPropertyType.String;
                    if (prop.propertyType != SerializedPropertyType.ObjectReference) continue;
                    var target = prop.objectReferenceValue;
                    var row = new Reference {property = prop.propertyPath, missing = target == null && prop.objectReferenceEntityIdValue != EntityId.None};
                    if (target != null) Identify(target, row);
                    refs.Add(row);
                }
            }
            entry.references = refs.ToArray();
            var aliases = new List<Alias>();
            for (Type t = obj.GetType(); t != null; t = t.BaseType)
                foreach (var field in t.GetFields(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly))
                    foreach (FormerlySerializedAsAttribute a in field.GetCustomAttributes(typeof(FormerlySerializedAsAttribute), false))
                        aliases.Add(new Alias {source = a.oldName, target = field.Name});
            entry.aliases = aliases.ToArray();
            return entry;
        }

        static void Preserve(ScriptableObject obj, Entry entry, Legacy source) {
            var removed = new List<GreaOriginalSerializedFields.Member>();
            using (var serialized = new SerializedObject(obj)) {
                foreach (var member in source.members) {
                    var path = member.path;
                    var root = path.Split('.')[0];
                    var alias = entry.aliases.FirstOrDefault(a => a.source == root);
                    if (alias != null && serialized.FindProperty(root) == null)
                        path = alias.target + path.Substring(root.Length);
                    if (serialized.FindProperty(path) != null) continue;
                    // A changed array length or missing parent is a migration gap, not a retired leaf.
                    int dot = path.LastIndexOf('.');
                    if (dot >= 0 && serialized.FindProperty(path.Substring(0, dot)) == null) continue;
                    removed.Add(member);
                }
            }
            if (removed.Count == 0) return;
            var archive = ScriptableObject.CreateInstance<GreaOriginalSerializedFields>();
            archive.name = "Original serialized fields (" + entry.localId + ")";
            archive.owner = obj;
            archive.sourceSha256 = source.sourceSha256;
            archive.members = removed.ToArray();
            AssetDatabase.AddObjectToAsset(archive, obj);
            EditorUtility.SetDirty(archive);
        }

        static void Capture(Report report, bool save) {
            var spec = JsonUtility.FromJson<Request>(File.ReadAllText("field-readback-request.json"));
            foreach (var path in spec.assets) {
                if (path.EndsWith(".unity", StringComparison.Ordinal)) {
                    var scene = EditorSceneManager.OpenScene(path, OpenSceneMode.Single);
                    foreach (var root in scene.GetRootGameObjects())
                        foreach (var obj in root.GetComponentsInChildren<MonoBehaviour>(true))
                            if (obj != null) report.objects.Add(Observe(obj));
                    if (save && !EditorSceneManager.SaveScene(scene, path)) throw new IOException("Scene save failed: " + path);
                } else if (path.EndsWith(".prefab", StringComparison.Ordinal)) {
                    var root = AssetDatabase.LoadAssetAtPath<GameObject>(path);
                    foreach (var obj in root.GetComponentsInChildren<MonoBehaviour>(true))
                        if (obj != null) report.objects.Add(Observe(obj));
                    if (save) {
                        var edit = PrefabUtility.LoadPrefabContents(path);
                        try {
                            PrefabUtility.SaveAsPrefabAsset(edit, path, out bool ok);
                            if (!ok) throw new IOException("Prefab save failed: " + path);
                        } finally { PrefabUtility.UnloadPrefabContents(edit); }
                    }
                } else {
                    foreach (var obj in AssetDatabase.LoadAllAssetsAtPath(path).OfType<ScriptableObject>()) {
                        var entry = Observe(obj);
                        report.objects.Add(entry);
                        if (!save) continue;
                        var source = spec.originals.SingleOrDefault(s => s.asset == path && s.localId == entry.localId &&
                            s.type == entry.type && s.assembly == entry.assembly);
                        if (source != null) Preserve(obj, entry, source);
                        EditorUtility.SetDirty(obj);
                    }
                    if (save) {
                        AssetDatabase.SaveAssets();
                        AssetDatabase.ForceReserializeAssets(new[] {path}, ForceReserializeAssetsOptions.ReserializeAssets);
                    }
                }
                if (save) report.saved.Add(path);
            }
        }

        static void Run(bool save) {
            var report = new Report {version = Application.unityVersion, phase = save ? "save" : "reopen"};
            try { Capture(report, save); }
            catch (Exception e) { report.error = e.ToString(); }
            File.WriteAllText("field-readback-" + report.phase + ".json", JsonUtility.ToJson(report));
            if (!string.IsNullOrEmpty(report.error)) throw new Exception(report.error);
        }
        public static void Save() { Run(true); }
        public static void Reopen() { Run(false); }
    }
}
