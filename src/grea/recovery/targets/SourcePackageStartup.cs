using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.CompilerServices;
using UnityEngine;
using UnityEngine.LowLevel;
using UnityEngine.UI;
using @@NAMESPACE@@;
using V = @@NAMESPACE@@.@@ADAPTER@@;

namespace Grea
{
    public static class SourcePackageStartup
    {
        internal const bool UsesResolutionPolicies = @@DESIGN_RESOLUTION@@;
        public const string PackageId = @@PACKAGE@@;
        public const string SourceHash = @@SOURCE_HASH@@;
        public const string LaunchScenePath = @@SCENE_PATH@@;
        public static @@PROFILE@@ Host { get; private set; }
        private static readonly ConditionalWeakTable<Image, @@ADAPTER@@Object> spriteViews =
            new ConditionalWeakTable<Image, @@ADAPTER@@Object>();

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.BeforeSceneLoad)]
        static void Start()
        {
            RecoveredSourceScene.BeforeActivation -= PublishScene;
            RecoveredSourceScene.BeforeActivation += PublishScene;
            try
            {
                Host = @@PROFILE@@.InstallForSource(development: false, debug: false, isBrowser: false, includeSpine: true, installNative: SourceEngineNodes.Install, enableComponentInstances: true);
                var store = Path.Combine(Application.persistentDataPath, "SourceStorage", @@STORAGE@@);
                // The framework key-value store (com.grea.framework), with the earlier single-file store moved in once.
                Host.OpenMiniGameStorage(CreatorLocalStorage.Open(store), "");
                Host.OpenMiniGameCanvas(CreatorRenderOutput.Width, CreatorRenderOutput.Height);
                CreatorLaunchLocation.Open(Application.absoluteURL, @@LAUNCH_DOCUMENT@@);
                CreatorHttpRequests.Open(Application.absoluteURL);
                Application.quitting -= CreatorHttpRequests.Close;
                Application.quitting += CreatorHttpRequests.Close;
                CreatorWebSockets.Open(Application.absoluteURL);
                Application.quitting -= CreatorWebSockets.Close;
                Application.quitting += CreatorWebSockets.Close;
                Creator24System.Open();
@@ENGINE_API@@
                V.BindHostPath("cc.loader.getXMLHttpRequest", V.HostFunction(0, (r, a) =>
                    V.Construct((object)V.GlobalValue("XMLHttpRequest"), Array.Empty<object>())));
@@ASSETS@@
                CreatorAssetPackages.OpenTexture24();
                Creator24AudioEngine.Open();
@@ANIMATION@@
@@INPUT_VIEW@@
                SourceEngineNodes.Is3DNode = go => go.GetComponent<RecoveredSourceNode>()?.sourceIs3D ?? false;
                SourceEngineNodes.ImportedSkew = go => {
                    var marker=go.GetComponent<RecoveredSourceNode>();
                    return marker ? new Vector2(marker.sourceSkewX,marker.sourceSkewY) : Vector2.zero;
                };
                SourceEngineNodes.ImportedZ = go => go.GetComponent<RecoveredSourceNode>()?.zIndex ?? 0;
                SourceSceneLifecycle.Install(Host, false, UsesResolutionPolicies);
                Creator24CollisionManager.Open();
                V.CallFunction((object)V.RequireModule("grea/creator24/button", null), V.Undefined, (object)V.GlobalValue("cc"));
                Creator24Scheduler.Open();
                Creator24Director.Open();
                InstallFrameUpdate();
                Debug.Log("GREA source package start " + PackageId + " sha256=" + SourceHash + " store=" + store);
@@REGISTER@@
                V.RequireModule(PackageId, null);
                Host.Finish();
                Debug.Log("GREA source package returned " + PackageId + " registered=" + Host.Scripts.Count);
            }
            catch (Exception ex)
            {
                Debug.LogError("GREA source package stopped " + PackageId + " registered=" + (Host?.Scripts.Count ?? 0)
                    + " " + ex.GetBaseException().Message);
                // Where the load stopped: the generated draft or converted method that threw.
                Debug.LogError("GREA source package stack " + PackageId + "\n" + ex.GetBaseException().StackTrace);
            }
            NotifyLoadedBindings("BeforeSceneLoad");
            UnityEngine.SceneManagement.SceneManager.sceneLoaded -= SceneLoaded;
            UnityEngine.SceneManagement.SceneManager.sceneLoaded += SceneLoaded;
        }

        static void SceneLoaded(UnityEngine.SceneManagement.Scene scene, UnityEngine.SceneManagement.LoadSceneMode mode)
        {
            NotifyLoadedBindings("sceneLoaded");
        }

        static void NotifyLoadedBindings(string phase)
        {
            foreach (var binding in UnityEngine.Object.FindObjectsByType<RecoveredSourceScene>(FindObjectsInactive.Include, FindObjectsSortMode.None))
                if (binding.gameObject.scene.IsValid() && binding.gameObject.scene.isLoaded) binding.NotifyBeforeActivation(phase);
        }

        // Creator advances actions after component update and before component lateUpdate.
        static void InstallFrameUpdate()
        {
            var loop = PlayerLoop.GetCurrentPlayerLoop();
            var phase = Array.FindIndex(loop.subSystemList, s => s.type == typeof(UnityEngine.PlayerLoop.Update));
            if (phase < 0) throw new InvalidOperationException("Unity Update phase missing for source tweens");
            var update = loop.subSystemList[phase];
            var systems = new List<PlayerLoopSystem>(update.subSystemList);
            systems.RemoveAll(s => s.type == typeof(SourcePackageStartup));
            int scripts = systems.FindIndex(s => s.type == typeof(UnityEngine.PlayerLoop.Update.ScriptRunBehaviourUpdate));
            if (scripts < 0) throw new InvalidOperationException("Unity script update missing for source tweens");
            systems.Insert(scripts + 1, new PlayerLoopSystem {
                type = typeof(SourcePackageStartup), updateDelegate = AdvanceFrame
            });
            update.subSystemList = systems.ToArray();
            loop.subSystemList[phase] = update;
            PlayerLoop.SetPlayerLoop(loop);
        }

        static void AdvanceFrame()
        {
@@INPUT_RESIZE@@
            CreatorHttpRequests.Advance();
            CreatorWebSockets.Advance();
            Creator24AudioEngine.Advance();
            SourceEngineNodes.AdvanceSystemInput(Time.unscaledDeltaTime);
            SourceSceneLifecycle.Frame(Time.deltaTime, frame => {
                float dt = Creator24Scheduler.Advance(frame);
                Host.AdvanceTweens(dt, SourceEngineNodes.IsDestroyedNode);
                CreatorAnimationPlayback.Advance(dt);
                Creator24CollisionManager.Advance();
            });
            CreatorCamera24.Advance();
        }

        public static @@ADAPTER@@Object BindFilledSprite(Image image)
        {
            if (!image || image.type != Image.Type.Filled) throw new ArgumentException("Expected a filled sprite Image", nameof(image));
            bool radial = image.fillMethod == Image.FillMethod.Radial360 && image.fillOrigin == (int)Image.Origin360.Top;
            bool linear = (image.fillMethod == Image.FillMethod.Horizontal || image.fillMethod == Image.FillMethod.Vertical)
                && image.fillOrigin == 0;
            if (!linear && !radial) throw new NotSupportedException("Unsupported source sprite fill origin");
            return spriteViews.GetValue(image, CreateSpriteView);
        }

        static @@ADAPTER@@Object CreateSpriteView(Image image)
        {
            var cc = (object)V.GlobalValue("cc");
            var misc = (object)V.Index(cc, "misc");
            var sprite = (object)V.Index(cc, "Sprite");
            var view = new @@ADAPTER@@Object((object)V.Index(sprite, "prototype"));
            float NativeRange() => image.fillMethod == Image.FillMethod.Radial360 && image.fillClockwise
                ? -image.fillAmount : image.fillAmount;
            float projected = NativeRange();
            object range = (double)projected;
            var descriptor = new @@ADAPTER@@Object();
            descriptor.Add("get", V.HostFunction(0, (receiver, args) => {
                float current = NativeRange();
                if (current != projected) { projected = current; range = (double)current; }
                return range;
            }));
            descriptor.Add("set", V.HostFunction(1, (receiver, args) => {
                range = V.InvokeMember(misc, "clampf", new object[] {args.Length == 0 ? (object)V.Undefined : args[0], -1, 1});
                float amount = (float)V.ToNumber(range);
                if (image.fillMethod == Image.FillMethod.Radial360) {
                    image.fillClockwise = amount < 0;
                    image.fillAmount = Mathf.Abs(amount);
                }
                else image.fillAmount = Mathf.Clamp01(amount);
                projected = NativeRange();
                return V.Undefined;
            }));
            descriptor.Add("enumerable", true);
            descriptor.Add("configurable", true);
            V.InvokeMember((object)V.GlobalValue("Object"), "defineProperty", new object[] {view, "fillRange", descriptor});
            return view;
        }

        static void PublishScene(RecoveredSourceScene binding, string phase)
        {
            if (Host == null) return;
            try
            {
                var id = binding.sourceId;
                var uuid = id.Substring(id.IndexOf(':') + 1);
                var scene = SourceEngineNodes.BindScene(binding.gameObject);
                SourceEngineNodes.EnterSourceScene(scene, uuid);
                Creator24Director.Released();
                SourceSceneLifecycle.Prepare(binding);
                int called = Host.BeforeSceneLaunch(binding.gameObject.name, uuid, scene);
                Debug.Log("GREA source scene event=" + @@PROFILE@@.BeforeLaunchEvent + " phase=" + phase
                    + " scene=" + binding.gameObject.scene.path + " source=" + id + " nodes=" + binding.sourceNodes.Length
                    + " callbacks=" + called);
                SourceSceneLifecycle.Activate(binding);
                Creator24Director.Launched(scene);
                Host.EmitDirector("director_after_scene_launch", scene);
                V.RunJobs();
            }
            catch (Exception ex)
            {
                Debug.LogError("GREA source scene launch stopped " + binding.sourceId + " " + ex);
            }
        }

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
        static void RecordLaunchScene()
        {
            var scene = UnityEngine.SceneManagement.SceneManager.GetActiveScene();
            Debug.Log("GREA source Player scene=" + scene.path + " index=" + scene.buildIndex
                + " graphics=" + SystemInfo.graphicsDeviceType + " build=" + Application.buildGUID);
        }

    }
}
