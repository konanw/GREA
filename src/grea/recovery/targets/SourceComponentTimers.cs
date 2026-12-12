using System;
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

        public static void Clear() => timers.Clear();

        public static void Advance(double delta, Func<object, bool> enabled, Action<object, Exception> onError) =>
            timers.Advance(delta, enabled, onError);
    }
}
