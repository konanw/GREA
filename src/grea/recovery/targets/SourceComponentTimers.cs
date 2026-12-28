using System;
using System.Collections.Generic;
using Grea.Game.Contracts;

namespace Grea
{
    // The engine's component timers (schedule, scheduleOnce, unschedule) kept in the framework's Timers. Owners and
    // keys are plain objects, so the scene lifecycle uses them without referencing the framework assembly.
    public static class SourceComponentTimers
    {
        static readonly Timers<object> timers = new Timers<object>();

        public static int Count => timers.Count;

        // As the engine does: NaN repeats forever; any negative repeat, -Infinity included, fires once.
        public static void Schedule(object owner, object callback, Action<double> fire, double interval, double repeat, double delay) =>
            timers.Schedule(owner, callback, fire, interval, double.IsNegativeInfinity(repeat) ? -1 : repeat, delay);

        // A null callback cancels every timer of the owner.
        public static void Cancel(object owner, object callback = null) => timers.Cancel(owner, callback);

        public static bool Has(object owner, object callback) => timers.Has(owner, callback);

        // Set by the source scheduler (cc.director.getScheduler()); 1 when the game never touches it.
        public static double TimeScale = 1;
        static readonly HashSet<object> paused = new HashSet<object>();

        public static bool IsPaused(object owner) => paused.Contains(owner);

        public static void SetPaused(object owner, bool value) { if (value) paused.Add(owner); else paused.Remove(owner); }

        public static void Clear() { timers.Clear(); paused.Clear(); }

        public static void Advance(double delta, Func<object, bool> enabled, Action<object, Exception> onError) =>
            timers.Advance(delta * TimeScale, owner => !paused.Contains(owner) && enabled(owner), onError);
    }
}
