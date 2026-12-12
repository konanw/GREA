using System;
using System.Globalization;
using System.Text.RegularExpressions;
using UnityEngine;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using V = @@NAMESPACE@@.@@ADAPTER@@;

namespace Grea
{
    internal static class CreatorSystem
    {
        static readonly Regex VersionNumber = new Regex(@"\d+(?:\.\d+)*");

        internal static void Open(string platform, string os, bool creator38)
        {
            var origin = (double)DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();
            var clock = System.Diagnostics.Stopwatch.StartNew();
            var performance = new Record { {"now", V.HostFunction(0, (r,a) => clock.Elapsed.TotalMilliseconds)} };
            performance.DefineAccessor("timeOrigin", V.HostFunction(0, (r,a) => origin));
            V.DefineGlobal("performance", performance);

            var sys = (Record)V.Index((object)V.GlobalValue("cc"), "sys");
            var network = new Record { {"NONE", 0}, {"LAN", 1}, {"WWAN", 2} };
            if (creator38) {
                network.Add("0", "NONE");
                network.Add("1", "LAN");
                network.Add("2", "WWAN");
            }
            var locale = CultureInfo.CurrentUICulture;
            string code = locale.Name.ToLowerInvariant();
            string version = VersionNumber.Match(SystemInfo.operatingSystem).Value;
            int.TryParse(version.Split('.')[0], out int major);
            bool touches = Application.isMobilePlatform || Input.touchSupported;
            var capabilities = new Record {
                {"canvas", true}, {"opengl", SystemInfo.graphicsDeviceType != UnityEngine.Rendering.GraphicsDeviceType.Null},
                {"touches", touches}, {"mouse", Input.mousePresent}, {"keyboard", !Application.isMobilePlatform},
                {"accelerometer", SystemInfo.supportsAccelerometer}, {"webp", false}, {"imageBitmap", false}
            };
            Bind("isNative", true);
            Bind("isBrowser", false);
            Bind("isMobile", Application.isMobilePlatform);
            Bind("isLittleEndian", BitConverter.IsLittleEndian);
            Bind("platform", creator38 ? platform : (object)V.Index(sys, platform));
            Bind("os", os);
            Bind("osVersion", version);
            Bind("osMainVersion", major);
            Bind("language", code.Length == 0 ? "unknown" : locale.TwoLetterISOLanguageName);
            Bind("languageCode", code.Length == 0 ? "unknown" : code);
            Bind("browserType", creator38 ? "unknown" : null);
            Bind("browserVersion", "");
            Bind("capabilities", capabilities);
            Bind("NetworkType", network);
            sys.DefineAccessor("windowPixelResolution", V.HostFunction(0, (r,a) =>
                new Record { {"width", CreatorRenderOutput.Width}, {"height", CreatorRenderOutput.Height} }));
            Method("getNetworkType", 0, a => NetworkType());
            Method("getBatteryLevel", 0, a => SystemInfo.batteryLevel < 0 ? 1f : SystemInfo.batteryLevel);
            Method("now", 0, a => (double)DateTimeOffset.UtcNow.ToUnixTimeMilliseconds());
            Method("getSafeAreaRect", creator38 ? 1 : 0, a => SafeArea(creator38 && (a.Length == 0 || V.IsUndefined(a[0]) || V.Truth(a[0]))));
            Method("isObjectValid", 1, a => {
                object value = Arg(a);
                return !V.IsNullish(value) && (creator38 || V.Truth(value)) &&
                    V.Truth((object)V.InvokeMember((object)V.GlobalValue("cc"), "isValid", new [] { value }));
            });
            Method("garbageCollect", 0, a => { GC.Collect(); return V.Undefined; });
            Method("openURL", 1, a => {
                if (Uri.TryCreate(V.ToStringValue(Arg(a)), UriKind.Absolute, out var url) &&
                    (url.Scheme == Uri.UriSchemeHttps || url.Scheme == Uri.UriSchemeHttp))
                {
                    // Automated runs (batch mode, or GREA_OPEN_URL=log) record the link instead of opening the
                    // desktop browser: probes call button handlers that open shop and filing pages.
                    if (Application.isBatchMode || Environment.GetEnvironmentVariable("GREA_OPEN_URL") == "log")
                        Debug.Log("GREA openURL not opened in an automated run: " + url.AbsoluteUri);
                    else
                        Application.OpenURL(url.AbsoluteUri);
                }
                return V.Undefined;
            });
            Method("dump", 0, a => {
                Debug.Log($"Creator sys platform={V.Index(sys, "platform")} os={os} version={version} language={code} network={Application.internetReachability}");
                return V.Undefined;
            });
            if (creator38) {
                var features = new Record {
                    {"INPUT_TOUCH", touches}, {"SAFE_AREA", Application.isMobilePlatform},
                    {"EVENT_MOUSE", Input.mousePresent}, {"EVENT_KEYBOARD", !Application.isMobilePlatform},
                    {"EVENT_ACCELEROMETER", SystemInfo.supportsAccelerometer}
                };
                Method("hasFeature", 1, a => V.Truth((object)V.Index(features, V.ToStringValue(Arg(a)))));
            }
        }

        internal static void Bind(string name, object value) => V.BindHostPath("cc.sys." + name, value);
        static void Method(string name, int arity, Func<object[],object> body) =>
            Bind(name, V.HostFunction(arity, (r,a) => body(a)));
        static object Arg(object[] args) => args.Length == 0 ? (object)V.Undefined : args[0];

        static int NetworkType()
        {
            switch (Application.internetReachability) {
                case NetworkReachability.NotReachable: return 0;
                case NetworkReachability.ReachableViaCarrierDataNetwork: return 2;
                default: return 1;
            }
        }

        static object SafeArea(bool symmetric)
        {
            Rect safe = CreatorRenderOutput.SafeArea;
            if (safe.width <= 0 || safe.height <= 0) safe = new Rect(0, 0, CreatorRenderOutput.Width, CreatorRenderOutput.Height);
            if (symmetric && CreatorRenderOutput.Width >= CreatorRenderOutput.Height) {
                float edge = Mathf.Max(safe.xMin, CreatorRenderOutput.Width - safe.xMax);
                safe = Rect.MinMaxRect(edge, safe.yMin, CreatorRenderOutput.Width - edge, safe.yMax);
            } else if (symmetric) {
                float edge = Mathf.Max(safe.yMin, CreatorRenderOutput.Height - safe.yMax);
                safe = Rect.MinMaxRect(safe.xMin, edge, safe.xMax, CreatorRenderOutput.Height - edge);
            }
            var area = SourceEngineNodes.ToSourceSafeArea(safe);
            var constructor = (object)V.Index((object)V.GlobalValue("cc"), "Rect");
            return V.Construct(constructor, new object[] { area.x, area.y, area.width, area.height });
        }
    }
}
