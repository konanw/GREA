using System;
using System.Collections.Generic;
using System.Linq;

namespace Grea.Game.Platform
{
    // Unity's linker keeps members marked with an attribute of this name, whatever assembly declares it.
    [AttributeUsage(AttributeTargets.Class | AttributeTargets.Method | AttributeTargets.Property)]
    sealed class PreserveAttribute : Attribute { }

    // Where the "platform" sections of a QA scenario meet the SimulatedPlatform of a running Player. The composition root
    // calls Use with the platform it made. The step runner (GreaStepRunner), which does not depend on this package, finds
    // this class by name and calls Check, Begin and Apply; sections that arrive before Use wait for it.
    [Preserve]
    public static class PlatformSimulation
    {
        static readonly List<Action<SimulatedPlatform>> waiting = new List<Action<SimulatedPlatform>>();
        static int reported;

        [Preserve] public static SimulatedPlatform Current { get; private set; }

        // Null lets go of the platform and of the sections still waiting (the Editor keeps statics between play sessions).
        public static void Use(SimulatedPlatform platform)
        {
            Current = platform;
            reported = 0;
            if (platform != null)
                foreach (var change in waiting) change(platform);
            waiting.Clear();
        }

        // Throws FormatException for a section that cannot be applied.
        [Preserve] public static void Check(string json) => PlatformScript.FromJson(json);

        // A scenario or case starts: outcomes left over are dropped, the network is back, then the section applies. The
        // privacy state stays as the player left it unless the section names it. json may be null.
        [Preserve] public static void Begin(string json)
        {
            var script = json == null ? new PlatformScript() : PlatformScript.FromJson(json);
            Change(platform =>
            {
                platform.ClearScripts();
                platform.Online = true;
                platform.Apply(script);
            });
        }

        // From a step on: the operations the section names lose the outcomes still waiting, the others keep theirs.
        [Preserve] public static void Apply(string json)
        {
            var script = PlatformScript.FromJson(json);
            Change(platform => platform.Replace(script));
        }

        static void Change(Action<SimulatedPlatform> change)
        {
            if (Current == null) waiting.Add(change);
            else change(Current);
        }

        // The calls since the last time, as "operation status/error".
        [Preserve] public static string[] TakeCalls()
        {
            if (Current == null) return new string[0];
            var calls = Current.Calls.Skip(reported).Select(c => c.ToString()).ToArray();
            reported += calls.Length;
            return calls;
        }

        // Scripted outcomes nothing asked for, as "operation count".
        [Preserve] public static string[] Unused() =>
            Current == null ? new string[0]
                : SimulatedPlatform.Operations.Where(o => Current.Remaining(o) > 0).Select(o => o + " " + Current.Remaining(o)).ToArray();
    }
}
