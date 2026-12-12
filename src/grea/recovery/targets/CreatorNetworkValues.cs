using System;
using System.Collections.Generic;
using System.Linq;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using TypedArray = @@NAMESPACE@@.@@ADAPTER@@TypedArray;
using V = @@NAMESPACE@@.@@ADAPTER@@;

namespace Grea
{
    internal sealed class CreatorNetworkEvents
    {
        sealed class Listener
        {
            internal string Name;
            internal object Callback;
            internal bool Handler, Capture, Once;
        }

        readonly Record target;
        readonly List<Listener> listeners = new List<Listener>();

        internal CreatorNetworkEvents(Record target) { this.target = target; }

        internal static object Arg(object[] args, int index) => index < args.Length ? args[index] : (object)V.Undefined;

        internal static byte[] CopyBufferSource(object value)
        {
            var record = value as Record;
            var view = value as TypedArray;
            if (record?.PrimitiveTag == "DataView") view = (TypedArray)record.Slot;
            if (view == null)
                return record?.PrimitiveTag == "ArrayBuffer" ? (byte[])((byte[])record.Slot).Clone() : null;
            var bytes = new byte[view.Length * view.Size];
            Buffer.BlockCopy(view.Bytes, view.Offset, bytes, 0, bytes.Length);
            return bytes;
        }

        internal object Handler(string name) => listeners.Find(l => l.Handler && l.Name == name)?.Callback;

        internal void SetHandler(string name, object callback)
        {
            var existing = listeners.Find(l => l.Handler && l.Name == name);
            if (!V.IsCallable(callback)) { if (existing != null) listeners.Remove(existing); }
            else if (existing != null) existing.Callback = callback;
            else listeners.Add(new Listener { Name = name, Callback = callback, Handler = true });
        }

        static bool Option(object options, string key) =>
            options is bool flag ? key == "capture" && flag : !V.IsNullish(options) && V.Truth((object)V.Index(options, key));

        internal void Add(object[] args)
        {
            string name = V.ToStringValue(Arg(args, 0));
            object callback = Arg(args, 1), options = Arg(args, 2);
            if (V.IsNullish(callback)) return;
            bool capture = Option(options, "capture");
            if (Find(name, callback, capture) == null)
                listeners.Add(new Listener { Name = name, Callback = callback, Capture = capture, Once = Option(options, "once") });
        }

        internal void Remove(object[] args)
        {
            var listener = Find(V.ToStringValue(Arg(args, 0)), Arg(args, 1), Option(Arg(args, 2), "capture"));
            if (listener != null) listeners.Remove(listener);
        }

        Listener Find(string name, object callback, bool capture) => listeners.Find(l =>
            !l.Handler && l.Name == name && l.Capture == capture && ReferenceEquals(l.Callback, callback));

        internal void Fire(string name, Record evt = null)
        {
            var entries = listeners.Where(l => l.Name == name).ToArray();
            if (entries.Length == 0) return;
            evt ??= new Record();
            evt.Add("type", name);
            evt.Add("target", target);
            evt.Add("currentTarget", target);
            foreach (var listener in entries)
            {
                if (!listeners.Contains(listener)) continue;
                if (listener.Once) listeners.Remove(listener);
                try {
                    object callback = listener.Callback;
                    if (V.IsCallable(callback)) V.CallFunction(callback, target, evt);
                    else if (V.IsCallable((object)V.Index(callback, "handleEvent")))
                        V.InvokeMember(callback, "handleEvent", new object[]{evt});
                } catch (Exception error) { V.LogSink("error", V.DescribeThrown((object)V.Caught(error))); }
            }
        }
    }
}
