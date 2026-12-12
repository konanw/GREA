using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

namespace Grea.Recovery {
    public static class RuntimeBindings {
        [Serializable] class Script { public string path, type, assembly; public string[] methods; }
        [Serializable] class Job { public Script[] scripts; public RuntimeDependencies.Root[] roots; public string[] assemblies; }
        [Serializable] class Binding { public string path, type, assembly, guid; public long localId; public string[] methods; }
        [Serializable] class SceneRow { public string guid, path; public bool enabled; }
        [Serializable] class Field { public string path, type, value; }
        [Serializable] class Instance { public string scene, identity, script; public Field[] fields; }
        [Serializable] class Report { public string version; public SceneRow[] scenes; public Binding[] scripts; public Instance[] instances; }

        static string Identity(UnityEngine.Object obj) => GlobalObjectId.GetGlobalObjectIdSlow(obj).ToString();
        static Field[] Fields(MonoBehaviour component) {
            var values = new List<Field>();
            using (var so = new SerializedObject(component)) {
                var p = so.GetIterator();
                bool descend = true;
                while (p.Next(descend)) {
                    // PPtr children expose process-local instance IDs. The reference itself has a stable GlobalObjectId.
                    descend = p.propertyType != SerializedPropertyType.ObjectReference && p.propertyType != SerializedPropertyType.String;
                    string value;
                    if (p.propertyType == SerializedPropertyType.ObjectReference)
                        value = p.objectReferenceValue ? Identity(p.objectReferenceValue) : "null";
                    else if (p.propertyType == SerializedPropertyType.Generic)
                        value = p.isArray ? p.arraySize.ToString() : "";
                    else value = p.contentHash.ToString();
                    values.Add(new Field {path=p.propertyPath, type=p.type, value=value});
                }
            }
            return values.ToArray();
        }
        public static void Observe() {
            var job = JsonUtility.FromJson<Job>(File.ReadAllText("runtime-job.json"));
            var report = new Report {version=Application.unityVersion, scenes=EditorBuildSettings.scenes.Select(s =>
                new SceneRow {guid=s.guid.ToString(), path=AssetDatabase.GUIDToAssetPath(s.guid), enabled=s.enabled}).ToArray()};
            var bindings = new List<Binding>();
            var types = new Dictionary<Type, string>();
            foreach (var item in job.scripts) {
                var script = AssetDatabase.LoadAssetAtPath<MonoScript>(item.path);
                Type t = script ? script.GetClass() : null;
                if (t == null || t.FullName != item.type || t.Assembly.GetName().Name != item.assembly ||
                    !AssetDatabase.TryGetGUIDAndLocalFileIdentifier(script, out string guid, out long localId))
                    throw new InvalidDataException("MonoScript identity differs: " + item.path);
                types.Add(t, item.path);
                bindings.Add(new Binding {path=item.path, type=t.FullName, assembly=t.Assembly.GetName().Name, guid=guid,
                    localId=localId, methods=t.GetMethods(BindingFlags.DeclaredOnly | BindingFlags.Instance |
                        BindingFlags.Static | BindingFlags.NonPublic | BindingFlags.Public).Select(m=>m.Name).Distinct().OrderBy(n=>n).ToArray()});
            }
            var instances = new List<Instance>();
            foreach (var s in report.scenes.Where(s=>s.enabled)) {
                var scene = EditorSceneManager.OpenScene(s.path, OpenSceneMode.Single);
                foreach (var component in scene.GetRootGameObjects().SelectMany(root=>root.GetComponentsInChildren<MonoBehaviour>(true))) {
                    if (!component || !types.TryGetValue(component.GetType(), out string path)) continue;
                    instances.Add(new Instance {scene=s.guid, identity=Identity(component), script=path, fields=Fields(component)});
                }
            }
            report.scripts=bindings.ToArray(); report.instances=instances.ToArray();
            File.WriteAllText("runtime-bindings.json", JsonUtility.ToJson(report, true));
            if (job.roots != null && job.roots.Length != 0) {
                var dependencies = RuntimeDependencies.Inspect(job.roots, job.assemblies);
                File.WriteAllText("runtime-dependencies.json", JsonUtility.ToJson(dependencies, true));
            }
        }
    }
}
