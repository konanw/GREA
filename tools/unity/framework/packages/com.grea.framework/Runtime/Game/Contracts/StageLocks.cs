using System;
using System.Collections.Generic;

namespace Grea.Game.Contracts
{
    // How long a stage lock holds: until it is unlocked; while no window is open; or while a given window is on top.
    // An unknown kind holds like Always.
    public static class StageLockKinds
    {
        public const string Always = "always", NoWindow = "windowCount0", TopWindow = "topWindow";
    }

    // What the locks need from the game: how targets and contexts are keyed and compared, the window state the
    // contexts refer to, and the modals that block input while a lock is held.
    public interface IStageLockHost
    {
        // A node is keyed by its identity in the scene; any other target by its value.
        object LockKey(object target);
        object NodeKey(object node);
        string ContextKind(object context);
        object ContextWindowId(object context);
        string DescribeContext(object context);
        object DefaultContext();
        bool SameValue(object a, object b);
        string KeyText(object key);
        void WindowState(out int windowCount, out object topWindowId);

        // The stage modal blocks input over the scene while any lock is held; null when it cannot be made.
        object CreateModal();
        bool HasParent(object modal);
        void ShowStageModal(object modal);
        void RemoveFromParent(object modal);
        string ModalState(object modal);
        // A node lock puts a modal of its own on top of the node's children.
        void AddOnTop(object node, object modal);
        void Log(string message);
    }

    // Stage locks by key, in the order they were taken; taking a key again replaces its context. A lock whose
    // window context does not hold is not taken, and RefreshLocks drops locks whose context stopped holding. The
    // stage modal shows while any lock is held.
    public sealed class StageLocks
    {
        sealed class Lock
        {
            internal object Key, Context;
        }

        readonly IStageLockHost host;
        readonly List<Lock> locks = new List<Lock>();
        readonly List<KeyValuePair<object, object>> nodeModals = new List<KeyValuePair<object, object>>();
        readonly HashSet<string> kept;

        // keptOnUnlockAll: string keys UnlockAll leaves held (a screen-change lock, say).
        public StageLocks(IStageLockHost host, params string[] keptOnUnlockAll)
        {
            this.host = host ?? throw new ArgumentNullException(nameof(host));
            kept = new HashSet<string>(keptOnUnlockAll ?? Array.Empty<string>(), StringComparer.Ordinal);
        }

        // Writes what each lock and unlock did through IStageLockHost.Log.
        public bool DebugLog { get; set; }

        public object StageModal { get; private set; }
        public bool IsLocked => locks.Count > 0;

        public IReadOnlyList<object> LockIds()
        {
            var ids = new List<object>();
            foreach (var entry in locks) ids.Add(entry.Key);
            return ids;
        }

        int IndexOf(object key) => locks.FindIndex(l => host.SameValue(l.Key, key));

        void Set(object key, object context)
        {
            int at = IndexOf(key);
            if (at >= 0) locks[at].Context = context;
            else locks.Add(new Lock { Key = key, Context = context });
        }

        bool Delete(object key)
        {
            int at = IndexOf(key);
            if (at < 0) return false;
            locks.RemoveAt(at);
            return true;
        }

        string IdList() => string.Join(", ", locks.ConvertAll(l => host.KeyText(l.Key)));

        void Log(string message)
        {
            if (DebugLog) host.Log(message);
        }

        bool Invalid(object context, int windowCount, object topWindowId)
        {
            string kind = host.ContextKind(context);
            return kind == StageLockKinds.NoWindow && windowCount > 0 ||
                   kind == StageLockKinds.TopWindow && !host.SameValue(topWindowId, host.ContextWindowId(context));
        }

        public void LockStage(object target, object context = null)
        {
            context ??= host.DefaultContext();
            object key = host.LockKey(target);
            if (StageModal == null) StageModal = host.CreateModal();
            Set(key, context);
            if (host.ContextKind(context) != StageLockKinds.Always)
            {
                host.WindowState(out int count, out object top);
                if (Invalid(context, count, top))
                {
                    Delete(key);
                    Log("Stage lock not taken, its context does not hold: " + host.KeyText(key) + " (windows " + count + ", top " + host.KeyText(top) + ")");
                    return;
                }
            }
            if (StageModal != null && !host.HasParent(StageModal)) host.ShowStageModal(StageModal);
            Log("Stage locked: " + host.KeyText(key) + ", context " + host.DescribeContext(context) + ", " + locks.Count +
                " lock(s) [" + IdList() + "], modal " + (StageModal == null ? "none" : host.ModalState(StageModal)));
        }

        public void UnlockStage(object target)
        {
            object key = host.LockKey(target);
            Delete(key);
            UpdateStageModalVisibility();
            Log("Stage unlocked: " + host.KeyText(key) + ", " + locks.Count + " lock(s) left [" + IdList() + "]");
        }

        // A screen change releases every lock except the kept keys.
        public void UnlockAll()
        {
            foreach (var entry in locks.ToArray())
                if (!(entry.Key is string name && kept.Contains(name))) UnlockStage(entry.Key);
        }

        // After windows change: drops locks whose window context no longer holds.
        public void RefreshLocks()
        {
            host.WindowState(out int count, out object top);
            var stale = new List<object>();
            foreach (var entry in locks)
                if (host.ContextKind(entry.Context) != StageLockKinds.Always && Invalid(entry.Context, count, top)) stale.Add(entry.Key);
            foreach (var key in stale)
            {
                Delete(key);
                Log("Stage lock dropped, its context stopped holding: " + host.KeyText(key) + " (windows " + count + ", top " + host.KeyText(top) + ")");
            }
            UpdateStageModalVisibility();
        }

        public void UpdateStageModalVisibility()
        {
            if (StageModal == null) return;
            if (locks.Count == 0) host.RemoveFromParent(StageModal);
            else if (!host.HasParent(StageModal)) host.ShowStageModal(StageModal);
        }

        int NodeIndex(object key) => nodeModals.FindIndex(p => host.SameValue(p.Key, key));

        public void LockNode(object node)
        {
            if (node == null) return;
            object key = host.NodeKey(node);
            int at = NodeIndex(key);
            object modal = at >= 0 ? nodeModals[at].Value : null;
            if (modal == null)
            {
                // A modal that cannot be made leaves an empty entry that the next lock retries.
                modal = host.CreateModal();
                if (at >= 0) nodeModals[at] = new KeyValuePair<object, object>(key, modal);
                else nodeModals.Add(new KeyValuePair<object, object>(key, modal));
            }
            if (modal != null && !host.HasParent(modal)) host.AddOnTop(node, modal);
        }

        public void UnlockNode(object node)
        {
            if (node == null) return;
            int at = NodeIndex(host.NodeKey(node));
            if (at < 0 || nodeModals[at].Value == null) return;
            host.RemoveFromParent(nodeModals[at].Value);
            nodeModals.RemoveAt(at);
        }

        public bool IsLockNode(object node) => node != null && NodeIndex(host.NodeKey(node)) >= 0;
    }
}
