using UnityEngine;

namespace Grea
{
    internal static class Creator38ComponentLifecycle
    {
        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterAssembliesLoaded)]
        static void Register()
        {
            Creator38Startup.InstallComponents = host => SourceSceneLifecycle.Install(host, true, true);
            Creator38Startup.AttachComponents = SourceSceneLifecycle.Attach38;
            Creator38Startup.TickComponents = SourceSceneLifecycle.Frame;
            Creator38Startup.PrepareDynamicScene = SourceSceneLifecycle.PrepareDynamic38;
            Creator38Startup.ActivateDynamicScene = SourceSceneLifecycle.ActivateDynamic38;
            Creator38Startup.FlushComponentDestruction = SourceSceneLifecycle.FlushDestroyedComponents;
        }
    }
}
