using System;
using System.Collections.Generic;

namespace Grea.Game.Contracts
{
    // Repeating and one-shot timers keyed by owner and key, advanced by the caller's frame time (seconds). As engine
    // component timers do: a new timer waits one Advance before it counts; it fires once its delay, then each
    // interval, has elapsed; `repeat` extra firings follow the first (NaN or infinity: forever). Scheduling an
    // existing owner and key again only changes its interval. Owners that are not enabled do not advance.
    public sealed class Timers<TOwner> where TOwner : class
    {
        sealed class Timer
        {
            public TOwner Owner;
            public object Key;
            public Action<double> Fire;
            public double Elapsed = -1, Interval, Remaining, Delay;
            public bool Cancelled;
        }

        readonly List<Timer> timers = new List<Timer>();

        public int Count => timers.Count;

        public bool Has(TOwner owner, object key) => timers.Exists(t => t.Owner == owner && Same(t.Key, key));

        public void Schedule(TOwner owner, object key, Action<double> fire, double interval, double repeat = double.PositiveInfinity, double delay = 0)
        {
            if (owner == null) throw new ArgumentNullException(nameof(owner));
            if (fire == null) throw new ArgumentNullException(nameof(fire));
            if (interval < 0) throw new ArgumentOutOfRangeException(nameof(interval));
            if (double.IsNaN(interval)) interval = 0;
            var previous = timers.Find(t => t.Owner == owner && Same(t.Key, key));
            if (previous != null) { previous.Interval = interval; return; }
            timers.Add(new Timer {
                Owner = owner, Key = key, Fire = fire, Interval = interval,
                Remaining = double.IsNaN(repeat) || double.IsInfinity(repeat) ? double.PositiveInfinity : Math.Max(0, repeat) + 1,
                Delay = delay > 0 ? delay : 0
            });
        }

        public void Once(TOwner owner, object key, Action<double> fire, double delay) => Schedule(owner, key, fire, 0, 0, delay);

        // A null key cancels every timer of the owner.
        public void Cancel(TOwner owner, object key = null)
        {
            timers.RemoveAll(t =>
            {
                if (t.Owner != owner || key != null && !Same(t.Key, key)) return false;
                t.Cancelled = true;
                return true;
            });
        }

        // Identity for objects (a source function is its own key); value equality for strings, numbers and delegates.
        static bool Same(object a, object b) =>
            ReferenceEquals(a, b) || (a is string || a is ValueType || a is Delegate) && Equals(a, b);

        public void Clear()
        {
            foreach (var t in timers) t.Cancelled = true;
            timers.Clear();
        }

        // A timer cancelled by an earlier one in the same Advance does not fire. A failing timer goes to onError and
        // keeps its schedule.
        public void Advance(double delta, Func<TOwner, bool> enabled = null, Action<TOwner, Exception> onError = null)
        {
            if (timers.Count == 0) return;
            foreach (var t in timers.ToArray())
            {
                if (t.Cancelled || enabled != null && !enabled(t.Owner)) continue;
                if (t.Elapsed < 0) { t.Elapsed = 0; continue; }
                t.Elapsed += delta;
                if (t.Elapsed < (t.Delay > 0 ? t.Delay : t.Interval)) continue;
                try { t.Fire(t.Elapsed); }
                catch (Exception error)
                {
                    if (onError == null) throw;
                    onError(t.Owner, error);
                }
                t.Elapsed = t.Delay > 0 ? t.Elapsed - t.Delay : 0;
                t.Delay = 0;
                if (--t.Remaining <= 0) { t.Cancelled = true; timers.Remove(t); }
            }
        }
    }
}
