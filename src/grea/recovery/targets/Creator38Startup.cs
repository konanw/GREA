using System;
using System.IO;
using UnityEngine;
using UnityEngine.SceneManagement;
using @@NAMESPACE@@;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;

namespace Grea
{
    public sealed class Creator38Startup : MonoBehaviour
    {
        public static object Exports { get; private set; }
        public static Action<@@PROFILE@@> InstallComponents;
        public static Action<GameObject> AttachComponents;
        public static Action<float,Action<float>> TickComponents;
        public static Action<GameObject> PrepareDynamicScene, ActivateDynamicScene;
        public static Action FlushComponentDestruction;
        public static object Modules { get; private set; }
        static @@PROFILE@@ host;

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.BeforeSceneLoad)]
        static void StartSource()
        {
            try {
                host = @@PROFILE@@.InstallForSource(development: false, debug: false, enableComponentInstances: true);
                host.UseModernTweenOptions();
                host.OpenMiniGameStorage(CreatorLocalStorage.Open(Path.Combine(Application.persistentDataPath, "SourceStorage", "creator38")), null);
                host.OpenMiniGameCanvas(CreatorRenderOutput.Width, CreatorRenderOutput.Height);
                CreatorLaunchLocation.Open(Application.absoluteURL, @@LAUNCH_DOCUMENT@@);
                CreatorHttpRequests.Open(Application.absoluteURL);
                Application.quitting -= CreatorHttpRequests.Close;
                Application.quitting += CreatorHttpRequests.Close;
                CreatorWebSockets.Open(Application.absoluteURL);
                Application.quitting -= CreatorWebSockets.Close;
                Application.quitting += CreatorWebSockets.Close;
@@REGISTER@@
                object create = V.RequireModule("grea/creator38/exports", null);
                object registration = V.GlobalValue("cc");
                Exports = V.CallFunction(create, V.Undefined, registration,
                    (object)V.HostFunction(0, (r,a) => CreatorRenderOutput.Width), (object)V.HostFunction(0, (r,a) => CreatorRenderOutput.Height));
                V.CallFunction((object)V.RequireModule("grea/creator38/value-exports", null), V.Undefined, Exports, registration);
                V.BindHostPath("cc", Exports);
                // Source classes can be extended during module registration. Their
                // buffer allocation and rendering remain unbound until a native adapter exists.
                V.DeclareHostPath("cc.MeshRenderData");
                V.DeclareHostPath("cc.MeshRenderData.prototype.uploadBuffers", true);
                V.DeclareHostPath("cc.MeshRenderData.prototype.clear", true);
                V.DeclareHostPath("cc.RenderData");
                V.DeclareHostPath("cc.RenderData.add", true);
                V.DeclareHostPath("cc.RenderData.remove", true);
                V.DeclareHostPath("cc.RenderData.prototype.resize", true);
                V.DeclareHostPath("cc.RenderData.prototype.updateHash", true);
                V.DeclareHostPath("cc.RenderData.prototype.clear", true);
                SourceEngineNodes.InstallNodeUIProperties();
                SourceEngineNodes.Install();
                Creator38System.Open();
                SourceEngineInput.Open(host.ScreenCanvas, true, CreatorCanvasProjection.ApplyCreator3);
@@RESOLUTION@@
@@ENGINE@@
                V.CallFunction((object)V.RequireModule("grea/creator38/scheduler", null), V.Undefined, Exports);
                V.CallFunction((object)V.RequireModule("grea/creator38/event-target", null), V.Undefined, Exports);
                Modules = V.CallFunction((object)V.RequireModule("grea/creator38/modules", null), V.Undefined, Exports);
@@MODULES@@
                CreatorAssetPackages.Open("38", host, id => (object)V.InvokeMember(Modules, "run", new object[]{id}));
                V.InvokeMember((object)V.RequireModule("grea/creator38/assets", null), "linkServices", new object[]{Exports});
                CreatorAssetPackages.OpenTexture38();
                CreatorAnimationPlayback.Open("38");
                InstallComponents(host);
                V.BindHostPath("cc.Director.EVENT_BEFORE_SCENE_LOADING", "director_before_scene_loading");
                V.CallFunction((object)V.RequireModule("grea/creator38/director", null), V.Undefined, Exports,
                    (object)V.HostFunction(2, (r,a) => EnterScene(a)));
                var go = new GameObject("Creator38 source host");
                go.hideFlags = HideFlags.HideAndDontSave;
                DontDestroyOnLoad(go);
                go.AddComponent<Creator38Startup>();
                SceneManager.sceneLoaded -= Attach;
                SceneManager.sceneLoaded += Attach;
@@ENTRY@@
                V.RunJobs();
            } catch (Exception error) { Debug.LogException(error); Debug.LogError("GREA Creator38 source stopped " + error.GetBaseException().Message); }
        }

        static object EnterScene(object[] args)
        {
            var scene = args.Length > 0 ? args[0] as Record : null;
            if (scene == null) throw V.ThrowError("TypeError", "Expected a source Scene");
            var root = SourceEngineNodes.NativeNode(scene);
            if (!SourceEngineNodes.IsSceneNode(root)) throw V.ThrowError("TypeError", "Expected a source Scene");
            string uuid = V.ToStringValue((object)V.Index(scene, "uuid"));
            PrepareDynamicScene(root);
            SourceEngineNodes.BeginSourceScene(scene, uuid);
            FlushComponentDestruction();
            object onUnloaded = args.Length > 1 ? args[1] : V.Undefined;
            if (V.IsCallable(onUnloaded)) V.CallFunction(onUnloaded, V.Undefined);
            host.BeforeSceneLaunch(root.name, uuid, scene);
            SourceEngineNodes.ActivateSourceScene(scene);
            ActivateDynamicScene(root);
            return scene;
        }

        static void Attach(Scene scene, LoadSceneMode mode)
        {
            foreach (var root in scene.GetRootGameObjects()) {
                CreatorCanvasProjection.Attach(root.transform);
                AttachComponents(root);
            }
        }

        static void Run(string entry)
        {
            object result = V.InvokeMember(Modules, "run", new object[] {entry});
            if (V.Truth((object)V.Index(result, "then"))) {
                V.InvokeMember(result, "then", new object[] {
                    V.HostFunction(1, (r,a) => { Debug.Log("GREA Creator38 source returned " + entry); return V.Undefined; }),
                    V.HostFunction(1, (r,a) => { Debug.LogError("GREA Creator38 source rejected " + entry + " " + V.ToStringValue(a[0])); return V.Undefined; })
                });
            } else Debug.Log("GREA Creator38 source returned " + entry);
        }

        void LateUpdate() { SourceEngineNodes.FlushDestroyedNodes(); SourceEngineNodes.EndTransformFrame(); }

        void Update()
        {
            CreatorHttpRequests.Advance();
            CreatorWebSockets.Advance();
            SourceEngineNodes.AdvanceSystemInput(Time.unscaledDeltaTime);
            SourceEngineInput.SyncViewport();
            TickComponents(Time.deltaTime, dt => {
                object director = V.Index(Exports, "director");
                object scheduler = V.InvokeMember(director, "getScheduler", Array.Empty<object>());
                V.InvokeMember(scheduler, "update", new object[] { (double)dt });
                host.AdvanceTweens(dt); CreatorAnimationPlayback.Advance(dt);
            });
        }
    }
}
