using System;
using UnityEngine;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;

namespace Grea
{
    // The native view starts in framebuffer pixels. Source resolution policies own their
    // configured scale, rotation and viewport if they replace that initial projection.
    public static class SourceEngineInput
    {
        static object view, canvas, resize;
        static int width, height;

        public static void Open(object screenCanvas, bool creator38 = false, Action<float,float,float,float,float,float> projection = null)
        {
            canvas = screenCanvas;
            V.DeclareHostPath("cc.view.getScaleX", true);
            object cc = V.GlobalValue("cc");
            view = V.Index(cc, "view");
            if (!creator38) V.BindHostPath("cc.game.canvas", canvas);
            WindowDimension("innerWidth", () => CreatorRenderOutput.Width);
            WindowDimension("innerHeight", () => CreatorRenderOutput.Height);
            resize = null;
            if (projection != null) {
                @@NAMESPACE@@.@@ADAPTER@@Cocos24Registration.BindNodeEvents((Record)view);
                object service = V.RequireModule("grea/creator-viewport", null);
                object apply = V.HostFunction(6, (r, a) => {
                    float sx=(float)V.ToNumber(a[0]), sy=(float)V.ToNumber(a[1]);
                    float x=(float)V.ToNumber(a[2]), y=(float)V.ToNumber(a[3]);
                    float w=(float)V.ToNumber(a[4]), h=(float)V.ToNumber(a[5]);
                    SourceEngineNodes.SetInputProjection(sx,sy,x,y,w,h);
                    projection(sx,sy,x,y,w,h);
                    return V.Undefined;
                });
                width = CreatorRenderOutput.Width; height = CreatorRenderOutput.Height;
                resize = V.CallFunction(service, V.Undefined, cc, view, creator38, width, height, apply);
                return;
            }
            width = height = 0;
            SyncViewport();
        }

        static void WindowDimension(string name, Func<int> read)
        {
            var descriptor = new Record();
            descriptor.Add("get", V.HostFunction(0, (receiver, args) => read()));
            descriptor.Add("enumerable", true);
            descriptor.Add("configurable", true);
            V.InvokeMember((object)V.GlobalValue("Object"), "defineProperty",
                new object[] { V.GlobalValue("window"), name, descriptor });
        }

        static double Number(object value, string key) => V.ToNumber((object)V.Index(value, key));

        static void ResizeIfDefault(object size, int w, int h)
        {
            if (Number(size, "width") != width || Number(size, "height") != height) return;
            V.WriteProperty(size, "width", w);
            V.WriteProperty(size, "height", h);
        }

        public static void SyncViewport()
        {
            int w = CreatorRenderOutput.Width, h = CreatorRenderOutput.Height;
            if (w == width && h == height) return;
            if (resize != null) {
                V.WriteProperty(canvas, "width", w);
                V.WriteProperty(canvas, "height", h);
                width = w; height = h;
                V.CallFunction(resize, V.Undefined, w, h);
                return;
            }
            ResizeIfDefault(canvas, w, h);
            if (Number(view, "_scaleX") == 1 && Number(view, "_scaleY") == 1 &&
                !V.Truth((object)V.Index(view, "_isRotated"))) {
                object rect = V.Index(view, "_viewportRect");
                if (Number(rect, "x") == 0 && Number(rect, "y") == 0) {
                    ResizeIfDefault(rect, w, h);
                    ResizeIfDefault((object)V.Index(view, "_designResolutionSize"), w, h);
                }
            }
            width = w;
            height = h;
        }
    }
}
