using System;
using System.Collections.Generic;
using System.Threading;

namespace Grea.Recovery.Threading
{
    // Target-side adapter, not a reconstruction of a source game's dispatcher.
    // Construct and drain on the owning Unity thread; producers may be workers.
    internal sealed class GreaMainThreadQueue<T> : IDisposable
    {
        private readonly object gate = new object();
        private readonly Queue<T> pending = new Queue<T>();
        private readonly int ownerThread = Thread.CurrentThread.ManagedThreadId;
        private bool disposed;
        public bool IsOwnerThread => Thread.CurrentThread.ManagedThreadId == ownerThread;

        public bool Enqueue(T value)
        {
            lock (gate)
            {
                if (disposed) return false;
                pending.Enqueue(value);
                return true;
            }
        }

        public int DrainSnapshot(Action<T> consume)
        {
            if (consume == null) throw new ArgumentNullException(nameof(consume));
            if (!IsOwnerThread) throw new InvalidOperationException("Drain on the owning thread.");
            int count;
            lock (gate) count = pending.Count;
            int drained = 0;
            // Reentrant producers are deferred to the next drain, avoiding an
            // unbounded same-frame loop. Do not invoke consumer code under lock.
            for (int i = 0; i < count; i++)
            {
                T value;
                lock (gate)
                {
                    if (disposed || pending.Count == 0) break;
                    value = pending.Dequeue();
                }
                consume(value);
                drained++;
            }
            return drained;
        }

        public void Dispose()
        {
            lock (gate)
            {
                disposed = true;
                pending.Clear();
            }
        }
    }
}
