// Editor-only batch readback. The ordinary Player contains no verification code.
using System;
using System.Collections.Generic;
using System.IO;
using System.Security.Cryptography;
using UnityEditor;
using UnityEngine;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using JsFunction = @@NAMESPACE@@.@@ADAPTER@@Function;

namespace Grea.Editor
{
    public static class CreatorMemberVerification
    {
        const string Armed = "GreaRecovery.CreatorMemberVerification";
        const string InventoryPath = "Analysis/Code/Creator/package-members.json";
        const string Baseline = "@@BASELINE@@";

        [Serializable] class Declaration { public string status; public string[] ids; public int sourceSites, mappedPathSites; }
        [Serializable] class Assessment { public Declaration officialDeclaration; }
        [Serializable] class Member { public string path, resolvedMember; public Assessment bindingAssessment; }
        [Serializable] class Inventory { public Member[] members; }
        [Serializable] class Check {
            public Declaration officialDeclaration;
            public string lookupState, lookupScope, path, testedMember, csharpCallable = "not_run", unityBehavior = "not_run", diagnostic;
        }
        [Serializable] class Receipt {
            public int schemaVersion = 2;
            public string baselineId = Baseline, unityVersion = Application.unityVersion, environment = "Editor Play Mode";
            public string inventorySha256, assemblySha256, declarationsPath, status;
            public int probesRun;
            public List<Check> members = new List<Check>();
        }

        [InitializeOnLoadMethod]
        static void OnReload() {
            EditorApplication.update -= WaitForHost;
            if (SessionState.GetBool(Armed, false)) EditorApplication.update += WaitForHost;
        }

        // Run in a dedicated batch Editor without -quit. SessionState survives the play-mode domain reload.
        public static void Run() {
            if (!Application.isBatchMode || EditorApplication.isPlayingOrWillChangePlaymode)
                throw new InvalidOperationException("Expected a dedicated batch Editor in edit mode");
            SessionState.SetFloat(Armed + ".started", (float)EditorApplication.timeSinceStartup);
            SessionState.SetBool(Armed, true);
            OnReload();
            EditorApplication.EnterPlaymode();
        }

        static void WaitForHost() {
            if (EditorApplication.isPlaying && !EditorApplication.isCompiling && Time.frameCount > 0) {
                SessionState.EraseBool(Armed);
                EditorApplication.update -= WaitForHost;
                Verify();
            } else if (EditorApplication.timeSinceStartup - SessionState.GetFloat(Armed + ".started", 0) > 120) {
                SessionState.EraseBool(Armed);
                Debug.LogError("Creator member verification timed out entering Play Mode");
                EditorApplication.Exit(1);
            }
        }
        static string Target(Member member) => string.IsNullOrEmpty(member.resolvedMember) ? member.path : member.resolvedMember;

        static string Digest(byte[] bytes) {
            using (var algorithm = SHA256.Create())
                return BitConverter.ToString(algorithm.ComputeHash(bytes)).Replace("-", "").ToLowerInvariant();
        }

        sealed class Lookup {
            public string state, scope;
            public object value;
            public Lookup(string state, string scope, object value = null) {
                this.state = state; this.scope = scope; this.value = value;
            }
        }

        // Read source property descriptors without running source getters or arbitrary game methods.
        static Lookup Property(object receiver, string key, string scope, object objectClass) {
            for (object owner = receiver; !V.IsNullish(owner); owner = V.InvokeMember(objectClass, "getPrototypeOf", new[]{owner})) {
                object descriptor = V.InvokeMember(objectClass, "getOwnPropertyDescriptor", new[]{owner, key});
                if (V.IsUndefined(descriptor)) continue;
                if (!V.HasOwn(descriptor, "value")) return new Lookup("accessor", scope);
                object value = V.Index(descriptor, "value");
                string state = V.IsCallable(value) ? "callable" : V.IsUndefined(value) ? "undefined_value" : "data";
                return new Lookup(state, scope, value);
            }
            return new Lookup("absent", scope);
        }

        static Lookup LookupMember(string path, IDictionary<string, Lookup> known, object objectClass) {
            if (known.TryGetValue(path, out var cached)) return cached;
            int dot = path.LastIndexOf('.');
            if (dot < 1 || path.IndexOfAny(new[]{'(', ')', '[', ']', '*'}) >= 0)
                return known[path] = new Lookup("dynamic_path", "unresolved_receiver");
            var parent = LookupMember(path.Substring(0, dot), known, objectClass);
            if (parent.value == null || V.IsUndefined(parent.value))
                return known[path] = new Lookup("receiver_unavailable", parent.scope);
            string name = path.Substring(dot + 1);
            string scope = name == "prototype" ? "class_prototype" : parent.scope;
            try { return known[path] = Property(parent.value, name, scope, objectClass); }
            catch (Exception) { return known[path] = new Lookup("unsupported_receiver", scope); }
        }

        static Check Probe(string path, Func<object> receiver, string method, Func<object[]> args, Func<object, bool> observe) {
            var check = new Check { path = path, testedMember = path };
            try {
                object instance = receiver();
                if (!((object)V.Index(instance, method) is JsFunction)) {
                    check.csharpCallable = "not_callable";
                    return check;
                }
                object[] arguments = args();
                check.csharpCallable = "threw";
                object returned = V.InvokeMember(instance, method, arguments);
                check.csharpCallable = "invoked";
                check.unityBehavior = observe(returned) ? "passed" : "failed";
            } catch (Exception error) {
                check.diagnostic = error.GetBaseException().Message;
                if (check.csharpCallable == "invoked") check.unityBehavior = "failed";
            }
            return check;
        }

        static void Verify() {
            int exit = 1;
            GameObject root = null;
            try {
                string project = Directory.GetParent(Application.dataPath).FullName;
                byte[] inventory = File.ReadAllBytes(Path.Combine(project, InventoryPath));
                if (Digest(inventory) != "@@INVENTORY_SHA@@") throw new InvalidDataException("The member inventory differs from this export");
                var members = JsonUtility.FromJson<Inventory>(System.Text.Encoding.UTF8.GetString(inventory)).members;
                var receipt = new Receipt { inventorySha256 = Digest(inventory),
                    declarationsPath = "Analysis/Code/Creator/creator" + Baseline + "-declarations.json",
                    assemblySha256 = Digest(File.ReadAllBytes(typeof(V).Assembly.Location)) };
                var paths = new HashSet<string>();
                foreach (var member in members) paths.Add(Target(member));
                root = new GameObject("Creator member verification", typeof(RectTransform));
                var first = new GameObject("first", typeof(RectTransform));
                var second = new GameObject("second", typeof(RectTransform));
                first.transform.SetParent(root.transform, false);
                second.transform.SetParent(root.transform, false);
                object node = SourceEngineNodes.BindNode(second), cc = V.GlobalValue("cc");
                object objectClass = V.GlobalValue("Object");
                var known = new Dictionary<string, Lookup> { ["cc"] = new Lookup("data", "namespace", cc) };
                var instances = new Dictionary<string, Lookup> { ["cc.Node.prototype"] = new Lookup("data", "node_instance", node) };
                var checks = new Dictionary<string, Check>();
                void Test(string path, Func<object> receiver, string method, Func<object[]> args, Func<object,bool> observe) {
                    if (paths.Contains(path)) checks[path] = Probe(path, receiver, method, args, observe);
                }
                Test("cc.Node.prototype.setSiblingIndex", () => node, "setSiblingIndex", () => new object[]{0},
                    result => second.transform.GetSiblingIndex() == 0 && first.transform.GetSiblingIndex() == 1);
                Test("cc.Node.prototype.addComponent", () => node, "addComponent", () => new object[]{(object)V.Index(cc, "Widget")},
                    result => {
                        if (V.IsNullish(result) || second.GetComponent<NativeStaticLayoutCompletion>()?.widget == null) return false;
                        instances["cc.Widget.prototype"] = new Lookup("data", "component_instance", result);
                        return true;
                    });
                Test("cc.view.setDesignResolutionSize", () => (object)V.Index(cc, "view"), "setDesignResolutionSize",
                    () => new object[]{397, 619, 0}, result => {
                        var size = CreatorCanvasProjection.SourceViewport.size;
                        return Mathf.Abs(size.x - 397) < .01f && Mathf.Abs(size.y - 619) < .01f;
                    });
                bool passed = true;
                foreach (var member in members) {
                    var row = new Check {path = member.path, officialDeclaration = member.bindingAssessment.officialDeclaration};
                    string target = Target(member);
                    int marker = target.IndexOf(".prototype.", StringComparison.Ordinal);
                    bool sample = marker >= 0 && instances.ContainsKey(target.Substring(0, marker + ".prototype".Length));
                    var lookup = LookupMember(target, sample ? instances : known, objectClass);
                    row.lookupScope = lookup.scope;
                    row.lookupState = lookup.state;
                    if (checks.TryGetValue(target, out var check)) {
                        row.testedMember = check.testedMember;
                        row.csharpCallable = check.csharpCallable;
                        row.unityBehavior = check.unityBehavior;
                        row.diagnostic = check.diagnostic;
                        passed &= row.unityBehavior == "passed";
                    }
                    receipt.members.Add(row);
                }
                receipt.probesRun = checks.Count;
                receipt.status = checks.Count == 0 ? "no_applicable_members" : passed ? "passed" : "failed";
                var output = Path.Combine(project, "Analysis/Readback/creator" + Baseline + "-member-verification.json");
                Directory.CreateDirectory(Path.GetDirectoryName(output));
                File.WriteAllText(output + ".tmp", JsonUtility.ToJson(receipt, true));
                if (File.Exists(output)) File.Replace(output + ".tmp", output, null);
                else File.Move(output + ".tmp", output);
                Debug.Log("Creator member verification ran " + checks.Count + " probes. " + output);
                exit = passed ? 0 : 1;
            } catch (Exception error) { Debug.LogException(error); }
            finally {
                if (root) UnityEngine.Object.DestroyImmediate(root);
                EditorApplication.Exit(exit);
            }
        }
    }
}
