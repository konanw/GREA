using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using SourceFunction = @@NAMESPACE@@.@@ADAPTER@@Function;
using V = @@NAMESPACE@@.@@ADAPTER@@;

namespace Grea
{
    // cc.director.getScheduler() of Creator 2.4. Timers of a component and of a plain object live in the same
    // SourceComponentTimers, so pausing, cancelling or changing the time scale here also reaches component timers.
    public static class Creator24Scheduler
    {
        sealed class Update { public object Target; public double Priority; public bool Removed; }

        static readonly List<Update> updates = new List<Update>();
        static int nextId;

        public static void Open()
        {
            updates.Clear(); nextId = 0;
            var prototype = new Record();
            void Method(string name, int length, Func<object[], object> body) =>
                prototype.Add(name, V.HostFunction(length, (receiver, args) => body(args)));

            Method("enableForTarget", 1, a => { Identify(Arg(a, 0)); return V.Undefined; });
            Method("getTimeScale", 0, a => SourceComponentTimers.TimeScale);
            Method("setTimeScale", 1, a => { SourceComponentTimers.TimeScale = V.ToNumber(Arg(a, 0)); return V.Undefined; });
            Method("schedule", 6, a => { Schedule(a); return V.Undefined; });
            Method("unschedule", 2, a => {
                if (V.Truth(Arg(a, 0)) && V.Truth(Arg(a, 1))) SourceComponentTimers.Cancel(Owner(Arg(a, 1)), Arg(a, 0));
                return V.Undefined;
            });
            Method("isScheduled", 2, a => V.Truth(Arg(a, 1)) && SourceComponentTimers.Has(Owner(Arg(a, 1)), Arg(a, 0)));
            Method("scheduleUpdate", 3, a => { ScheduleUpdate(Arg(a, 0), Arg(a, 1), V.Truth(Arg(a, 2))); return V.Undefined; });
            Method("unscheduleUpdate", 1, a => { UnscheduleUpdate(Arg(a, 0)); return V.Undefined; });
            Method("unscheduleAllForTarget", 1, a => {
                if (V.Truth(Arg(a, 0))) { SourceComponentTimers.Cancel(Owner(Arg(a, 0))); UnscheduleUpdate(Arg(a, 0)); }
                return V.Undefined;
            });
            Method("unscheduleAll", 0, a => {
                SourceComponentTimers.Clear();
                foreach (var update in updates) update.Removed = true;
                updates.Clear();
                return V.Undefined;
            });
            Method("pauseTarget", 1, a => { SetPaused(Arg(a, 0), true); return V.Undefined; });
            Method("resumeTarget", 1, a => { SetPaused(Arg(a, 0), false); return V.Undefined; });
            Method("isTargetPaused", 1, a => V.Truth(Arg(a, 0)) && SourceComponentTimers.IsPaused(Owner(Arg(a, 0))));

            var scheduler = new Record(prototype);
            V.BindHostPath("cc.director.getScheduler", V.HostFunction(0, (receiver, args) => scheduler));
        }

        static object Arg(object[] args, int index) => index < args.Length ? args[index] : V.Undefined;

        // A component keeps its timers under its lifecycle entry, where the engine's own schedule() put them.
        static object Owner(object target) => (object)SourceSceneLifecycle.Lookup(target) ?? target;

        static void Identify(object target)
        {
            if (!V.IsObject(target)) throw V.ThrowError("TypeError", "The scheduler target must be an object");
            if (!V.Truth((object)V.Index(target, "_id")))
                V.WriteProperty(target, "_id", "Scheduler." + ++nextId);
        }

        static void Schedule(object[] a)
        {
            object callback = Arg(a, 0), target = Arg(a, 1);
            if (!V.IsCallable(callback)) (callback, target) = (target, callback);
            // schedule(callback, target, interval, paused) repeats forever.
            bool brief = a.Length == 4 || a.Length == 5;
            bool paused = V.Truth(Arg(a, brief ? 3 : 5));
            double interval = V.ToNumber(Arg(a, 2)), repeat = brief ? double.NaN : V.ToNumber(Arg(a, 3));
            if (!V.IsCallable(callback)) throw V.ThrowError("TypeError", "The scheduler needs a callback function");
            Identify(target);
            object owner = Owner(target);
            var binding = new SourceFunction.CallbackBinding(callback);
            SourceComponentTimers.Schedule(owner, callback, elapsed => binding.Invoke(target, elapsed),
                interval < 0 ? 0 : interval, repeat, brief ? 0 : V.ToNumber(Arg(a, 4)));
            if (paused) SourceComponentTimers.SetPaused(owner, true);
        }

        static void SetPaused(object target, bool paused)
        {
            if (V.Truth(target)) SourceComponentTimers.SetPaused(Owner(target), paused);
        }

        static void ScheduleUpdate(object target, object priority, bool paused)
        {
            Identify(target);
            UnscheduleUpdate(target);
            double order = V.ToNumber(priority);
            if (double.IsNaN(order)) order = 0;
            int index = updates.FindIndex(update => update.Priority > order);
            updates.Insert(index < 0 ? updates.Count : index, new Update { Target = target, Priority = order });
            SourceComponentTimers.SetPaused(Owner(target), paused);
        }

        static void UnscheduleUpdate(object target)
        {
            updates.RemoveAll(update => ReferenceEquals(update.Target, target) && (update.Removed = true));
        }

        // Before the timers, as the engine's scheduler does. Returns the scaled time that drives everything it schedules.
        public static float Advance(float delta)
        {
            float scaled = (float)(delta * SourceComponentTimers.TimeScale);
            foreach (var update in updates.ToArray()) {
                if (update.Removed || SourceComponentTimers.IsPaused(Owner(update.Target))) continue;
                try { V.InvokeMember(update.Target, "update", new object[] { (double)scaled }); }
                catch (Exception error) { Debug.LogError("GREA source lifecycle scheduler.update " + error.GetBaseException().Message); }
            }
            return scaled;
        }
    }
}
