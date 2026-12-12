using System;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;

namespace Grea
{
    public static class CreatorLaunchLocation
    {
        // Standalone mini-game adapters may publish a relative document, such as game.js.
        // Preserve that identity when Unity supplies no launch URL.
        public static void Open(string launchUrl, string entry)
        {
            string href = String.IsNullOrEmpty(launchUrl) ? entry : launchUrl;
            var location = new Record();
            void Navigate(string value)
            {
                if (Uri.TryCreate(href, UriKind.Absolute, out var current) &&
                    Uri.TryCreate(current, value, out var next)) href = next.AbsoluteUri;
                else href = value;
            }
            void Property(Record obj, string name, Func<object> read, Action<string> write = null)
            {
                var descriptor = new Record {{"get", V.HostFunction(0, (r,a) => read())}, {"enumerable", true}, {"configurable", true}};
                if (write != null) descriptor.Add("set", V.HostFunction(1, (r,a) => {
                    write(V.ToStringValue(a.Length == 0 ? (object)V.Undefined : a[0])); return V.Undefined;
                }));
                V.InvokeMember((object)V.GlobalValue("Object"), "defineProperty", new object[]{obj,name,descriptor});
            }
            string Fragment() { int i = href.IndexOf('#'); return i < 0 ? "" : href.Substring(i); }
            string WithoutFragment() { return href.Substring(0, href.Length - Fragment().Length); }
            string Query() { var doc = WithoutFragment(); int i = doc.IndexOf('?'); return i < 0 ? "" : doc.Substring(i); }
            string Prefix(string value, char mark) => value.Length == 0 || value[0] == mark ? value : mark + value;
            Property(location, "href", () => href, Navigate);
            Property(location, "search", () => Query().Length > 1 ? Query() : "", value =>
                href = WithoutFragment().Split('?')[0] + Prefix(value.Replace("#", "%23"), '?') + Fragment());
            Property(location, "hash", () => Fragment().Length > 1 ? Fragment() : "", value =>
                href = WithoutFragment() + Prefix(value, '#'));
            location.Add("toString", V.HostFunction(0, (r,a) => href));
            // The published mini-game adapter's reload does not navigate the native Player.
            location.Add("reload", V.HostFunction(0, (r,a) => V.Undefined));
            Property((Record)V.GlobalValue("window"), "location", () => location, Navigate);
            Property((Record)V.GlobalValue("document"), "location", () => location, Navigate);
        }
    }
}
