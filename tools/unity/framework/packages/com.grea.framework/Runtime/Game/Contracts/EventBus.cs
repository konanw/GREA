using System;
using System.Collections.Generic;

namespace Grea.Game.Contracts
{
    // A subscriber may name itself and the scene node it belongs to, so that one emit calls subscribers in a stable
    // order: by context name when they subscribe, then by node id (subscribers without a node first).
    public interface IEventContext
    {
        string EventContextName { get; }
        // Null when the subscriber has no node.
        string EventNodeId { get; }
    }

    public sealed class EventSubscriber
    {
        internal EventSubscriber(object callback, object context, Action<object> invoke, Func<string> name, Func<string> node)
        {
            Callback = callback;
            Context = context;
            this.invoke = invoke;
            this.name = name;
            this.node = node;
        }

        readonly Action<object> invoke;
        readonly Func<string> name, node;
        // What identifies the subscription with its context: a delegate, a source function or any token.
        public object Callback { get; }
        public object Context { get; }
        public string ContextName => name?.Invoke() ?? string.Empty;
        public string NodeId => node?.Invoke();
        internal void Run(object payload) => invoke(payload);
    }

    // Named events for one game session. A subscription is a callback with its context; subscribing the same pair
    // again changes nothing. Emit runs a snapshot of the subscribers, so subscribing or leaving during an emit takes
    // effect on the next one. A failing subscriber goes to Failed, when set, and the others still run; without it the
    // first failure propagates.
    public sealed class EventBus
    {
        readonly Dictionary<string, List<EventSubscriber>> events = new Dictionary<string, List<EventSubscriber>>(StringComparer.Ordinal);

        // Receives a subscriber's failure with its position in that emit.
        public Action<Exception, int, EventSubscriber> Failed;

        public int CountOf(string name) => name != null && events.TryGetValue(name, out var list) ? list.Count : 0;

        public void On(string name, Action<object> handler, object context = null)
        {
            if (handler == null) throw new ArgumentNullException(nameof(handler));
            Subscribe(name, handler, context, handler);
        }

        public void Off(string name, Action<object> handler, object context = null) => Unsubscribe(name, handler, context);

        // Adds a subscriber unless the same callback and context already listen to this event. Context names and
        // node ids come from the context when it is an IEventContext, else from the functions given.
        public void Subscribe(string name, object callback, object context, Action<object> invoke,
            Func<string> contextName = null, Func<string> nodeId = null)
        {
            if (name == null) throw new ArgumentNullException(nameof(name));
            if (callback == null) throw new ArgumentNullException(nameof(callback));
            if (invoke == null) throw new ArgumentNullException(nameof(invoke));
            if (context is IEventContext named)
            {
                contextName = contextName ?? (() => named.EventContextName);
                nodeId = nodeId ?? (() => named.EventNodeId);
            }
            if (!events.TryGetValue(name, out var list)) events[name] = list = new List<EventSubscriber>();
            if (Find(list, callback, context) >= 0) return;
            var subscriber = new EventSubscriber(callback, context, invoke, contextName, nodeId);
            string own = subscriber.ContextName;
            int at = list.Count;
            for (int i = 0; i < list.Count; i++)
                if (Compare(own, list[i].ContextName) < 0) { at = i; break; }
            list.Insert(at, subscriber);
        }

        // Adds a subscriber at the end, without ordering it and without checking for the same pair: moving the
        // subscriptions of an earlier store in keeps the order they had there.
        public void Append(string name, object callback, object context, Action<object> invoke,
            Func<string> contextName = null, Func<string> nodeId = null)
        {
            if (name == null) throw new ArgumentNullException(nameof(name));
            if (callback == null) throw new ArgumentNullException(nameof(callback));
            if (invoke == null) throw new ArgumentNullException(nameof(invoke));
            if (!events.TryGetValue(name, out var list)) events[name] = list = new List<EventSubscriber>();
            list.Add(new EventSubscriber(callback, context, invoke, contextName, nodeId));
        }

        // The subscribers of an event in their order (a copy).
        public IReadOnlyList<EventSubscriber> SubscribersOf(string name) =>
            name != null && events.TryGetValue(name, out var list) ? list.ToArray() : Array.Empty<EventSubscriber>();

        // A null callback removes every subscriber of the event.
        public void Unsubscribe(string name, object callback, object context)
        {
            if (name == null) return;
            if (callback == null) { events.Remove(name); return; }
            if (!events.TryGetValue(name, out var list)) return;
            int at = Find(list, callback, context);
            if (at < 0) return;
            list.RemoveAt(at);
            if (list.Count == 0) events.Remove(name);
        }

        // Removes every subscription of a context, as when its owner is destroyed.
        public void OffByContext(object context)
        {
            if (context == null) return;
            var emptied = new List<string>();
            foreach (var pair in events)
            {
                pair.Value.RemoveAll(item => Same(item.Context, context));
                if (pair.Value.Count == 0) emptied.Add(pair.Key);
            }
            foreach (var name in emptied) events.Remove(name);
        }

        // The handler runs once; it is removed before it runs.
        public void Once(string name, Action<object> handler, object context = null)
        {
            if (handler == null) throw new ArgumentNullException(nameof(handler));
            var token = new object();
            Subscribe(name, token, context, payload =>
            {
                Unsubscribe(name, token, context);
                handler(payload);
            });
        }

        public void Emit(string name, object payload = null)
        {
            if (name == null || !events.TryGetValue(name, out var list)) return;
            var ordered = new List<EventSubscriber>(list);
            StableSort(ordered);
            for (int i = 0; i < ordered.Count; i++)
            {
                try { ordered[i].Run(payload); }
                catch (Exception error)
                {
                    if (Failed == null) throw;
                    Failed(error, i, ordered[i]);
                }
            }
        }

        public void Clear() => events.Clear();

        static int Find(List<EventSubscriber> list, object callback, object context)
        {
            for (int i = 0; i < list.Count; i++)
                if (Same(list[i].Callback, callback) && Same(list[i].Context, context)) return i;
            return -1;
        }

        // Identity for objects; value equality for strings, numbers and delegates.
        static bool Same(object a, object b) =>
            ReferenceEquals(a, b) || (a is string || a is ValueType || a is Delegate) && Equals(a, b);

        // Culture-invariant ordering, as JavaScript's default string comparison is for the names games use.
        public static int Compare(string a, string b)
        {
            int order = string.Compare(a, b, StringComparison.InvariantCulture);
            return order < 0 ? -1 : order > 0 ? 1 : 0;
        }

        static int ByNode(EventSubscriber a, EventSubscriber b)
        {
            string x = a.NodeId, y = b.NodeId;
            if (x != null && y != null) return Compare(x, y);
            return x != null ? 1 : y != null ? -1 : 0;
        }

        static void StableSort(List<EventSubscriber> items)
        {
            for (int i = 1; i < items.Count; i++)
            {
                var item = items[i];
                int j = i - 1;
                while (j >= 0 && ByNode(items[j], item) > 0) { items[j + 1] = items[j]; j--; }
                items[j + 1] = item;
            }
        }
    }
}
