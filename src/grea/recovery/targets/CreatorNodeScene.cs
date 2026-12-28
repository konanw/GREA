using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.SceneManagement;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using Function = @@NAMESPACE@@.@@ADAPTER@@Function;

namespace Grea
{
    public static partial class SourceEngineNodes
    {
        static Function nodeClass, sceneClass;
        static Record runningScene;
        static readonly Dictionary<string, Record> persistent = new Dictionary<string, Record>();
        static Scene originalUnityScene;
        static bool holdingScene;
        sealed partial class NativeReference { internal bool Persistent; internal string OriginalSceneId; }

        static Record CreateNode(object receiver, object name, bool scene)
        {
            var view = receiver as Record ?? new Record(scene ? sceneClass.ReadProperty("prototype") : nodePrototype);
            var go = new GameObject(V.IsUndefined(name) ? (scene ? "" : "New Node") : V.ToStringValue(name), typeof(RectTransform));
            var rect = (RectTransform)go.transform;
            rect.SetParent(Detached, false);
            rect.sizeDelta = Vector2.zero;
            view.Slot = new NativeReference { Object = go, Scene = scene };
            nodes.Add(go, view);
            InitializeNodeProperties(view);
            return view;
        }

        static bool IsNode(object obj) => nodeClass.HasInstance(obj)
            && (ReferenceEquals((object)V.Index(obj, "constructor"), nodeClass) || !sceneClass.HasInstance(obj));

        public static bool IsSceneNode(GameObject node) =>
            nodes.TryGetValue(node, out var view) && Reference(view).Scene;

        static void InstallNodeClasses()
        {
            nodeClass = new Function(1, (r,a,self) => CreateNode((object)r, Arg(a,0), false));
            nodeClass.Properties.DefineData("name", "Node", false, false, true);
            V.BindHostPath("cc.Node", nodeClass);
            nodePrototype = (Record)nodeClass.ReadProperty("prototype");
            InstallNodeParentPrototype();
            sceneClass = new Function(1, (r,a,self) => CreateNode((object)r, Arg(a,0), true));
            sceneClass.Properties.DefineData("name", "Scene", false, false, true);
            ((Record)sceneClass.ReadProperty("prototype")).Prototype = nodePrototype;
            V.BindHostPath("cc.Scene", sceneClass);
            V.BindHostPath("cc.Node.isNode", V.HostFunction(1,(r,a) => IsNode(Arg(a,0))));
        }

        static void SyncUnityScene()
        {
            if (runningScene == null || !Reference(runningScene).Object) return;
            var go = NativeNode(runningScene);
            if (go.transform.parent || !Application.isPlaying) return;
            if (persistent.Count > 0 && !holdingScene) {
                originalUnityScene = go.scene;
                UnityEngine.Object.DontDestroyOnLoad(go);
                holdingScene = true;
            } else if (persistent.Count == 0 && holdingScene && originalUnityScene.isLoaded) {
                SceneManager.MoveGameObjectToScene(go, originalUnityScene);
                holdingScene = false;
            }
        }

        static void Persist(object value)
        {
            if (!IsNode(value) || !(value is Record node) || Reference(node)?.Object == null) return;
            string id = NodeId(node);
            if (persistent.ContainsKey(id)) return;
            if (runningScene != null && Reference(runningScene).Object) {
                var parent = Parent(node);
                if (parent == null) SetParent(node, runningScene);
                else if (!ReferenceEquals(parent, runningScene)) return;
                Reference(node).OriginalSceneId = SceneId(runningScene);
            }
            Reference(node).Persistent = true;
            persistent.Add(id, node);
            SyncUnityScene();
        }

        static void Unpersist(object value)
        {
            if (!(value is Record node) || Reference(node)?.Persistent != true) return;
            string id = NodeId(node);
            if (persistent.TryGetValue(id, out var stored) && ReferenceEquals(stored, node)) {
                persistent.Remove(id);
                Reference(node).Persistent = false;
                Reference(node).OriginalSceneId = null;
                SyncUnityScene();
            }
        }

        // Keeps the running source scene while Unity replaces the scene it was loaded from.
        public static void HoldRunningScene()
        {
            if (runningScene == null || holdingScene || !Reference(runningScene).Object) return;
            var go = NativeNode(runningScene);
            if (go.transform.parent) return;
            originalUnityScene = go.scene;
            UnityEngine.Object.DontDestroyOnLoad(go);
            holdingScene = true;
        }

        static string SceneId(Record scene) => V.ToStringValue((object)V.Index(scene, "uuid"));

        // The source scene owns its Unity hierarchy until the incoming scene can adopt persistent children.
        public static void EnterSourceScene(Record incoming, string uuid)
        {
            if (ReferenceEquals(incoming, runningScene)) return;
            if (!String.IsNullOrEmpty(uuid)) incoming.DefineHidden("uuid", uuid);
            var previous = runningScene;
            bool release = holdingScene;
            holdingScene = false;
            runningScene = incoming;
            foreach (var node in new List<Record>(persistent.Values)) {
                if (!Reference(node).Object) continue;
                object duplicate = MatchPersistentScene(Reference(node).OriginalSceneId, SceneId(incoming))
                    ? FindChild(incoming, NodeId(node), true) : null;
                if (ReferenceEquals(duplicate, node)) continue;
                int index = duplicate == null ? -1 : Children(incoming).IndexOf(duplicate);
                if (duplicate != null) {
                    DestroyNode(duplicate);
                    SetParent(duplicate, null);
                }
                SetParent(node, incoming);
                if (index >= 0) SetSibling(node, index);
            }
            // Through the source lifecycle: components of the previous scene still get onDisable and onDestroy, and as in the
            // engine all of them before the first onLoad of the next scene.
            if (release && previous != null && Reference(previous).Object) {
                ReleaseComponents?.Invoke(NativeNode(previous));
                DestroyNode(previous);
            }
            SyncUnityScene();
        }

        // A graph-backed source scene shares one Unity scene with the host. Move
        // persistent roots first, then release the previous source hierarchy.
        public static void BeginSourceScene(Record incoming, string uuid)
        {
            var previous = runningScene;
            EnterSourceScene(incoming, uuid);
            if (previous != null && !ReferenceEquals(previous, incoming) && Reference(previous)?.Object) {
                DestroyNode(previous);
                FlushDestroyedNodes();
            }
            runningScene = null;
        }

        public static void ActivateSourceScene(Record incoming)
        {
            var go = NativeNode(incoming);
            go.transform.SetParent(null, false);
            var scene = SceneManager.GetActiveScene();
            if (scene.IsValid() && scene.isLoaded && go.scene != scene)
                SceneManager.MoveGameObjectToScene(go, scene);
            runningScene = incoming;
            SyncUnityScene();
        }

        static void InstallPersistentRoots()
        {
            Property(nodePrototype, "_persistNode", r => Reference(r)?.Persistent == true);
            foreach (var owner in PersistentOwners) {
                V.BindHostPath(owner + ".addPersistRootNode", V.HostFunction(1,(r,a) => { Persist(Arg(a,0)); return V.Undefined; }));
                V.BindHostPath(owner + ".removePersistRootNode", V.HostFunction(1,(r,a) => { Unpersist(Arg(a,0)); return V.Undefined; }));
                V.BindHostPath(owner + ".isPersistRootNode", V.HostFunction(1,(r,a) => {
                    return Reference(Arg(a,0))?.Persistent == true;
                }));
            }
        }
    }
}
