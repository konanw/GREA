using System;
using System.Collections.Generic;
using System.Threading.Tasks;

namespace Grea.Game.Contracts
{
    // A queued task: popups, guides, rewards and other work that must run one at a time. Priority, readiness and
    // abort state are read each time the queue picks.
    public interface IQueuedTask
    {
        string Name { get; }
        double Priority { get; }
        bool IsAborted { get; }
        // Whether the task can start now.
        bool Check();
        void OnUpdate();
        Task Execute();
    }

    public interface ITaskQueueHost
    {
        // Milliseconds, from the host's clock.
        long Now { get; }
        // Runs after the current synchronous work (the next frame or a promise reaction).
        void Enqueue(Action job);
        void Unhandled(Exception error);
        // A task has kept the others waiting too long.
        void Blocked(IQueuedTask current, long runningMs, IQueuedTask topWaiting);
    }

    // Runs one task at a time: among the waiting tasks whose Check passes, the one with the highest priority (the
    // earliest added on a tie). The next task is picked when the current one finishes, on Execute, or when a task is
    // added to an idle queue. Aborted tasks leave the queue when it next picks. A task running longer than
    // BlockedAfterMs while others wait is reported, at most once per BlockedEveryMs.
    public sealed class TaskQueue
    {
        public long BlockedAfterMs = 30000, BlockedEveryMs = 60000;

        readonly ITaskQueueHost host;
        readonly List<IQueuedTask> tasks = new List<IQueuedTask>();
        bool running, reported;
        long startedAt, reportedAt;

        public TaskQueue(ITaskQueueHost host) { this.host = host ?? throw new ArgumentNullException(nameof(host)); }

        public bool IsRunning => running || tasks.Count > 0;
        public IQueuedTask Current { get; private set; }
        public int Count => tasks.Count;

        public bool Has(string name)
        {
            if (Current != null && Current.Name == name) return true;
            foreach (var task in tasks) if (task.Name == name) return true;
            return false;
        }

        public void Add(IQueuedTask task)
        {
            if (task == null) throw new ArgumentNullException(nameof(task));
            tasks.Add(task);
            if (!running) Next();
        }

        public void Execute() => Next();

        public void Update()
        {
            if (Current == null) return;
            Current.OnUpdate();
            ReportBlocked();
        }

        void Next()
        {
            if (running || tasks.Count == 0) return;
            IQueuedTask chosen = null;
            for (int i = 0; i < tasks.Count; i++)
            {
                var task = tasks[i];
                if (task.IsAborted) { tasks.RemoveAt(i--); continue; }
                if (task.Check() && (chosen == null || task.Priority > chosen.Priority)) chosen = task;
            }
            if (chosen == null) return;
            tasks.Remove(chosen);
            running = true;
            Current = chosen;
            startedAt = host.Now;
            reported = false;
            Task execution;
            try { execution = chosen.Execute() ?? Task.CompletedTask; }
            catch (Exception error) { execution = Task.FromException(error); }
            execution.ContinueWith(done => host.Enqueue(() =>
            {
                Current = null;
                running = false;
                reported = false;
                if (done.IsFaulted) host.Unhandled(done.Exception.GetBaseException());
                Next();
            }), TaskContinuationOptions.ExecuteSynchronously);
        }

        void ReportBlocked()
        {
            if (Current == null || tasks.Count == 0) { reported = false; return; }
            long now = host.Now, runningMs = now - startedAt;
            if (runningMs < BlockedAfterMs || reported && now - reportedAt < BlockedEveryMs) return;
            reported = true;
            reportedAt = now;
            IQueuedTask top = null;
            foreach (var task in tasks) if (top == null || task.Priority > top.Priority) top = task;
            host.Blocked(Current, runningMs, top);
        }
    }
}
