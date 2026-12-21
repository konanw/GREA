using System;
using UnityEngine;
using UnityEngine.SceneManagement;
using V = @@NAMESPACE@@.@@ADAPTER@@;

namespace Grea
{
    // cc.director.runSceneImmediate and runScene of Creator 2.4 for scenes saved as Unity scenes. Unity loads the scene
    // in the background; the running source scene stays on screen until the next one takes over the persistent nodes.
    public static class Creator24Director
    {
        static object onUnloaded, onLaunched;
        static bool loading;

        public static void Open()
        {
            onUnloaded = onLaunched = null;
            loading = false;
            foreach (var name in new[] { "runSceneImmediate", "runScene" })
                V.BindHostPath("cc.director." + name, V.HostFunction(3, (receiver, args) => { Run(args); return V.Undefined; }));
        }

        static void Run(object[] args)
        {
            object scene = args.Length > 0 ? args[0] : V.Undefined;
            object inner = V.Truth(scene) ? (object)V.Index(scene, "scene") : V.Undefined;
            if (V.Truth(inner)) scene = inner;
            object path = V.Truth(scene) ? (object)V.Index(scene, "__unityScene") : V.Undefined;
            // A scene that a script builds itself has no Unity scene behind it.
            if (!V.Truth(path)) throw V.HostNotBound("cc.director.runSceneImmediate.dynamicScene");
            if (loading) throw V.ThrowError("Error", "Another scene is still being entered: " + V.ToStringValue(path));
            var load = SceneManager.LoadSceneAsync(V.ToStringValue(path), LoadSceneMode.Single);
            if (load == null) throw V.ThrowError("Error", "Unity scene is not in the build settings: " + V.ToStringValue(path));
            loading = true;
            onUnloaded = args.Length > 1 ? args[1] : V.Undefined;
            onLaunched = args.Length > 2 ? args[2] : V.Undefined;
            SourceEngineNodes.HoldRunningScene();
        }

        // Called while the next scene enters: after the previous one was released, and after the next one is active.
        public static void Released() => Call(ref onUnloaded);

        public static void Launched(object scene)
        {
            loading = false;
            Call(ref onLaunched, null, scene);
        }

        static void Call(ref object callback, params object[] args)
        {
            object target = callback;
            callback = null;
            if (V.IsCallable(target)) V.CallFunction(target, V.Undefined, args);
        }
    }
}
